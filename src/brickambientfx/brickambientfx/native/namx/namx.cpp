// libnamx - neural amp models for BrickAmbientFX 1.4.0 (TrimUI Brick / Anbernic RG40XXV, KNULLI)
// NAM (.nam, NeuralAmpModelerCore, MIT) and AIDA-X (.json, RTNeural, BSD-3), behind a small C API for ctypes:
//
//   void *namx_load(const char *path, char *info, int len, float max_cost)
//       Loads a model, measures what it costs on this CPU (% of one core at 48 kHz) and refuses it if it costs
//       more than max_cost. A slimmable file (NAM A2: Full + Lite in one file) that is too heavy at full size
//       is tried again at its smallest size. info gets "key=value;..." (ok, kind, size, cost, norm, rate, error).
//       Returns NULL when refused or broken (info says why).
//   void namx_process(void *h, const float *in, float *out, int n)   mono, n <= 1024, called by the audio thread
//   void namx_free(void *h)
//
// GPL-3.0-or-later (BrickAmbientFX); the libraries keep their own licences.

#include <algorithm>
#include <chrono>
#include <time.h>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <memory>
#include <string>
#include <vector>

#include "json.hpp"
#include "NAM/activations.h"
#include "NAM/dsp.h"
#include "NAM/get_dsp.h"
#include "NAM/slimmable.h"
#include "namx_aida.h"

#define API extern "C" __attribute__((visibility("default")))

namespace
{
const double SR = 48000.0;
const int BLOCK = 128;

struct Model
{
  std::unique_ptr<nam::DSP> nam;
  std::unique_ptr<AidaDSP> aida;
};

std::string nam_size(const nlohmann::json& j)
{
  std::string arch = j.value("architecture", "?");
  if (arch == "SlimmableContainer")
    return "A2";
  if (arch == "WaveNet")
  {
    auto& L = j["config"]["layers"];
    int ch0 = L[0].value("channels", 0);
    bool a2 = L[0].contains("kernel_sizes") || L[0].contains("head");
    if (a2)
      return ch0 >= 8 ? "A2 FULL" : (ch0 <= 3 ? "A2 LITE" : "A2");
    return ch0 == 16 ? "STANDARD" : ch0 == 12 ? "LITE" : ch0 == 8 ? "FEATHER" : ch0 == 4 ? "NANO" : "WAVENET";
  }
  if (arch == "LSTM")
    return "LSTM";
  for (auto& c : arch)
    c = (char)toupper(c);
  return arch;
}

// loudness of the model's output for the trainer's standard input (dB), if the file says
bool nam_loudness(const nlohmann::json& j, double& out)
{
  auto get = [&](const nlohmann::json& m) {
    if (m.contains("metadata") && m["metadata"].is_object() && m["metadata"].contains("loudness") &&
        m["metadata"]["loudness"].is_number())
    {
      out = m["metadata"]["loudness"].get<double>();
      return true;
    }
    return false;
  };
  if (get(j))
    return true;
  if (j.value("architecture", "") == "SlimmableContainer")
    for (auto& s : j["config"]["submodels"])
      if (s.contains("model") && get(s["model"]))
        return true;
  return false;
}

// CPU time of this thread: the app loads models in a background thread that the scheduler may pause; wall-clock time
// would count those pauses as model cost (1.4.0 beta 1 measured A2 Lite at 19-29% instead of about 9%)
double now()
{
  timespec t;
  clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t);
  return t.tv_sec + t.tv_nsec * 1e-9;
}

// % of one core: 0.3 s of a plucked-string-like test signal, block 128
double measure(Model* m)
{
  const int n = (int)(SR * 0.3);
  std::vector<float> in(BLOCK), out(BLOCK);
  uint32_t r = 1;
  double t = 1e9;
  for (int pass = 0; pass < 3; pass++) // pass 0 warms the caches; the faster of passes 1 and 2 counts
  {
    double t0 = now();
    for (int b = 0; b < n / BLOCK; b++)
    {
      for (int i = 0; i < BLOCK; i++)
      {
        int k = b * BLOCK + i;
        r = r * 1664525u + 1013904223u;
        in[i] = 0.2f * std::exp(-(k % 24000) / 9000.0f) * std::sin(k * 0.0115f) + ((r >> 9) / 8388608.0f - 1.0f) * 0.001f;
      }
      if (m->nam)
      {
        float* ip = in.data();
        float* op = out.data();
        m->nam->process(&ip, &op, BLOCK);
      }
      else
        m->aida->process(in.data(), out.data(), BLOCK);
    }
    if (pass > 0)
      t = std::min(t, now() - t0);
  }
  return 100.0 * t / ((n / BLOCK) * BLOCK / SR);
}

// Output level (dB RMS) for a fixed guitar-like test: six plucked notes, E2 to E4, peak 0.25. Used when a file has
// no "loudness" metadata (AIDA-X files never have it): the app then brings that level to -18 dB like the others.
// PROBE_OFFSET lines this figure up with the trainer's "loudness" (measured on models that have both).
double probe_loud(Model* m)
{
  const double f[6] = {82.4, 110.0, 146.8, 196.0, 246.9, 329.6};
  const int note = (int)(SR * 0.25), n = note * 6;
  std::vector<float> in(BLOCK), out(BLOCK);
  double acc = 0;
  long cnt = 0;
  for (int b = 0; b < n / BLOCK; b++)
  {
    for (int i = 0; i < BLOCK; i++)
    {
      int k = b * BLOCK + i, t = k % note;
      in[i] = 0.25f * (float)(std::exp(-t / (SR * 0.12)) * std::sin(2 * M_PI * f[k / note] * t / SR));
    }
    if (m->nam)
    {
      float* ip = in.data();
      float* op = out.data();
      m->nam->process(&ip, &op, BLOCK);
    }
    else
      m->aida->process(in.data(), out.data(), BLOCK);
    if (b * BLOCK >= note / 2) // skip the start, while the model settles
      for (int i = 0; i < BLOCK; i++)
      {
        acc += (double)out[i] * out[i];
        cnt++;
      }
  }
  double rms = std::sqrt(acc / std::max(cnt, 1L));
  return 20 * std::log10(std::max(rms, 1e-9));
}

const double PROBE_OFFSET = -3.0; // Tone3000 A1 Nano and A2 files: loudness = probe - 0.4 to 4.6 dB

void reset(Model* m)
{
  if (m->nam)
    m->nam->Reset(SR, 1024); // also prewarms
  else
  {
    m->aida->reset();
    std::vector<float> z(BLOCK), o(BLOCK);
    for (int k = 0; k < 40; k++)
      m->aida->process(z.data(), o.data(), BLOCK);
  }
}

void put(char* info, int len, const std::string& s)
{
  if (info && len > 0)
    snprintf(info, (size_t)len, "%s", s.c_str());
}

std::string fmt(double v)
{
  char b[32];
  snprintf(b, sizeof b, "%.1f", v);
  return b;
}
} // namespace

API int namx_version(void)
{
  return 1;
}

API void* namx_load(const char* path, char* info, int len, float max_cost)
{
  std::string ext = std::filesystem::path(path).extension().string();
  for (auto& c : ext)
    c = (char)tolower(c);
  auto m = std::make_unique<Model>();
  std::string kind, size, extra, lite_loud;
  double norm = 1.0, rate = SR;
  bool have_loud = false;
  try
  {
    nlohmann::json j;
    {
      std::ifstream f(path);
      if (!f)
      {
        put(info, len, "ok=0;error=FILE NOT FOUND");
        return nullptr;
      }
      j = nlohmann::json::parse(f);
    }
    bool is_aida = j.contains("layers") && j.contains("in_shape") && !j.contains("architecture");
    if (is_aida)
    {
      AidaInfo ai;
      std::string err;
      m->aida = aida_load(path, ai, err);
      kind = "AIDA-X";
      size = ai.type + "-" + std::to_string(ai.hidden);
      if (!m->aida)
      {
        put(info, len, "ok=0;kind=AIDA-X;size=" + size + ";error=" + (err.empty() ? "NOT SUPPORTED" : err));
        return nullptr;
      }
      if (j.contains("metadata") && j["metadata"].is_object() && j["metadata"].contains("samplerate"))
      {
        auto& sr = j["metadata"]["samplerate"];
        rate = sr.is_number() ? sr.get<double>() : sr.is_string() ? atof(sr.get<std::string>().c_str()) : SR;
      }
    }
    else if (j.contains("architecture"))
    {
      kind = "NAM";
      size = nam_size(j);
      double loud;
      if (nam_loudness(j, loud))
      {
        norm = std::pow(10.0, (-18.0 - loud) / 20.0); // like the NAM plugin: output normalised to -18 dB
        have_loud = true;
      }
      if (j.value("architecture", "") == "SlimmableContainer") // loudness of the smallest submodel, for A2 Lite
      {
        double best = 1e9;
        for (auto& sm : j["config"]["submodels"])
        {
          double mv = sm.value("max_value", 1.0), l2;
          if (mv < best && sm.contains("model") && nam_loudness(sm["model"], l2))
          {
            best = mv;
            lite_loud = std::to_string(l2);
          }
        }
      }
      if (j.contains("sample_rate") && j["sample_rate"].is_number())
        rate = j["sample_rate"].get<double>();
      nam::activations::Activation::enable_fast_tanh();
      m->nam = nam::get_dsp(std::filesystem::path(path));
      if (!m->nam)
      {
        put(info, len, "ok=0;kind=NAM;size=" + size + ";error=NOT SUPPORTED");
        return nullptr;
      }
      double er = m->nam->GetExpectedSampleRate();
      if (er > 0)
        rate = er;
    }
    else
    {
      put(info, len, "ok=0;error=NOT A MODEL FILE");
      return nullptr;
    }
  }
  catch (std::exception& e)
  {
    std::string w = e.what();
    for (auto& c : w)
      if (c == ';' || c == '\n')
        c = ' ';
    put(info, len, "ok=0;kind=" + kind + ";error=CANNOT READ: " + w.substr(0, 120));
    return nullptr;
  }
  norm = std::fmin(std::fmax(norm, 0.05), 20.0);
  if (std::fabs(rate - SR) > 1.0)
  {
    put(info, len, "ok=0;kind=" + kind + ";size=" + size + ";rate=" + fmt(rate) + ";error=NOT 48 KHZ");
    return nullptr;
  }
  reset(m.get());
  double cost = measure(m.get());
  auto* sl = m->nam ? dynamic_cast<nam::SlimmableModel*>(m->nam.get()) : nullptr;
  if (sl && cost > max_cost)
  {
    extra = ";full_cost=" + fmt(cost);
    sl->SetSlimmableSize(0.0); // smallest submodel (A2 Lite)
    if (!lite_loud.empty())
      norm = std::fmin(std::fmax(std::pow(10.0, (-18.0 - std::stod(lite_loud)) / 20.0), 0.05), 20.0);
    reset(m.get());
    cost = measure(m.get());
    size = "A2 LITE";
  }
  else if (sl)
    size = "A2 FULL";
  if (cost > max_cost)
  {
    put(info, len, "ok=0;kind=" + kind + ";size=" + size + ";cost=" + fmt(cost) + extra + ";error=TOO HEAVY");
    return nullptr;
  }
  reset(m.get());
  double probe = probe_loud(m.get());
  std::string src = "file";
  if (!have_loud || (sl && size == "A2 LITE" && lite_loud.empty()))
  {
    norm = std::fmin(std::fmax(std::pow(10.0, (-18.0 - (probe + PROBE_OFFSET)) / 20.0), 0.05), 20.0);
    src = "auto";
  }
  reset(m.get());
  put(info, len, "ok=1;kind=" + kind + ";size=" + size + ";cost=" + fmt(cost) + ";norm=" + fmt(20 * std::log10(norm)) +
                   ";norm_src=" + src + ";probe=" + fmt(probe) + ";rate=" + fmt(rate) + extra);
  return m.release();
}

API void namx_process(void* h, const float* in, float* out, int n)
{
  auto* m = (Model*)h;
  if (m->nam)
  {
    float* ip = (float*)in;
    float* op = out;
    m->nam->process(&ip, &op, n);
  }
  else
    m->aida->process(in, out, n);
}

API void namx_free(void* h)
{
  delete (Model*)h;
}
