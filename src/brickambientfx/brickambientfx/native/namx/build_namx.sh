#!/bin/bash
# Builds libnamx (neural amp models) for aarch64 (Brick / RG40XXV) and x86_64 Linux with zig (pip install ziglang).
# Needs, next to this folder or set below:
#   NeuralAmpModelerCore  https://github.com/sdatkinson/NeuralAmpModelerCore  (MIT)  commit d3189ed
#     with Eigen at the submodule commit bc3b398 (Dependencies/eigen)
#   RTNeural              https://github.com/jatinchowdhury18/RTNeural        (BSD-3) commit 59b6c54 + modules/xsimd
# NAM is built with -ffast-math; RTNeural is NOT (xsimd NEON math gives NaN / wrong output with it under clang).
set -e
cd "$(dirname "$0")"
C=${NAM_CORE:-/home/claude/NeuralAmpModelerCore}
R=${RTNEURAL:-/home/claude/RTNeural}
ZIG="python3 -m ziglang c++"
for T in aarch64 x86_64; do
  if [ $T = aarch64 ]; then TGT="-target aarch64-linux-gnu.2.17 -mcpu=cortex_a53"; else TGT="-target x86_64-linux-gnu.2.17"; fi
  COMMON="$TGT -std=c++20 -O3 -fPIC -fvisibility=hidden -DNDEBUG"
  NAMF="$COMMON -ffast-math -DNAM_SAMPLE_FLOAT -DNAM_ENABLE_A2_FAST -I$C -I$C/Dependencies/eigen -I$C/Dependencies/nlohmann -I$C/NAM"
  O=obj/$T; mkdir -p $O
  for f in $C/NAM/*.cpp $C/NAM/*/*.cpp; do
    o=$O/$(echo ${f#$C/NAM/} | tr / _).o
    [ -f $o ] || echo "$ZIG $NAMF -w -c $f -o $o"
  done | xargs -P 2 -I{} sh -c '{}'
  $ZIG $NAMF -c namx.cpp -o $O/namx.o
  $ZIG $COMMON -fno-math-errno -DRTNEURAL_USE_XSIMD=1 -DRTNEURAL_DEFAULT_ALIGNMENT=16 -I$R -I$R/modules/xsimd/include \
    -I$R/modules/json -w -c namx_aida.cpp -o $O/namx_aida.o
  $ZIG $TGT -shared -fPIC $O/*.o -o ../libnamx_$T.so -s
done
ls -la ../libnamx_*.so
