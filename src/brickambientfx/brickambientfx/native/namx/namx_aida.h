// AIDA-X model player core for nam_bench (RTNeural, xsimd backend, as in aidadsp-lv2)
#pragma once
#include <memory>
#include <string>

struct AidaInfo
{
  std::string type; // "LSTM" / "GRU"
  int hidden = 0;
  bool skip = false;
  size_t weights = 0;
};

struct AidaDSP
{
  virtual ~AidaDSP() = default;
  virtual void reset() = 0;
  virtual void process(const float* in, float* out, int n) = 0;
};

std::unique_ptr<AidaDSP> aida_load(const std::string& path, AidaInfo& info, std::string& err);
