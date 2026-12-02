// AIDA-X model loading/processing as in aidadsp-lv2 rt-neural-generic (GPL-3.0), reduced to the
// mono-input variants AIDA-X trains (LSTM/GRU, hidden 8..40, 1 input, dense to 1 output).
#include "namx_aida.h"

#include <fstream>


#include <RTNeural/RTNeural.h>

namespace
{
template <int H>
using LSTM = RTNeural::ModelT<float, 1, 1, RTNeural::LSTMLayerT<float, 1, H>, RTNeural::DenseT<float, H, 1>>;
template <int H>
using GRU = RTNeural::ModelT<float, 1, 1, RTNeural::GRULayerT<float, 1, H>, RTNeural::DenseT<float, H, 1>>;


template <typename M>
struct Impl : AidaDSP
{
  M model;
  bool skip = false;
  void reset() override { model.reset(); }
  void process(const float* in, float* out, int n) override
  {
    float x[1];
    for (int i = 0; i < n; i++)
    {
      x[0] = in[i];
      float y = model.forward(x);
      out[i] = skip ? y + in[i] : y;
    }
  }
};

template <typename M>
std::unique_ptr<AidaDSP> make(const nlohmann::json& j, bool skip)
{
  auto p = std::make_unique<Impl<M>>();
  p->model.parseJson(j, false);
  p->skip = skip;
  p->model.reset();
  return p;
}

size_t count(const nlohmann::json& v)
{
  if (v.is_array())
  {
    size_t n = 0;
    for (auto& e : v)
      n += count(e);
    return n;
  }
  return v.is_number() ? 1 : 0;
}
} // namespace

std::unique_ptr<AidaDSP> aida_load(const std::string& path, AidaInfo& info, std::string& err)
{
  try
  {
    std::ifstream f(path);
    nlohmann::json j = nlohmann::json::parse(f);
    auto& L = j.at("layers");
    std::string t = L.at(0).at("type").get<std::string>();
    int h = L.at(0).at("shape").back().get<int>();
    int in = j.at("in_shape").back().get<int>();
    info.type = t == "lstm" ? "LSTM" : t == "gru" ? "GRU" : t;
    info.hidden = h;
    info.skip = j.contains("in_skip") && j["in_skip"].is_number() && j["in_skip"].get<int>() == 1;
    for (auto& l : L)
      info.weights += count(l.at("weights"));
    if (in != 1)
    {
      err = "only 1-input models (no conditioning) in this test";
      return nullptr;
    }
#define TRY(KIND, NAME, H)                                                                                             \
  if (t == KIND && h == H)                                                                                             \
    return make<NAME<H>>(j, info.skip);
    TRY("lstm", LSTM, 8)
    TRY("lstm", LSTM, 12)
    TRY("lstm", LSTM, 16)
    TRY("lstm", LSTM, 20)
    TRY("lstm", LSTM, 24)
    TRY("lstm", LSTM, 32)
    TRY("lstm", LSTM, 40)
    TRY("gru", GRU, 8)
    TRY("gru", GRU, 12)
    TRY("gru", GRU, 16)
    TRY("gru", GRU, 20)
    TRY("gru", GRU, 24)
    TRY("gru", GRU, 32)
    TRY("gru", GRU, 40)
#undef TRY
    err = "unsupported " + t + " size " + std::to_string(h);
  }
  catch (std::exception& e)
  {
    err = e.what();
  }
  return nullptr;
}
