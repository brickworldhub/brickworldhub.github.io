#!/bin/sh
# Builds the BrickDust engine (bdust) and BrickAmbientFX's effects engine (bafx, for the reverb and glitch)
# for the TrimUI Brick (aarch64 Linux) and Linux x86_64 with zig (pip install ziglang).
set -e
cd "$(dirname "$0")"
ZIG="python3 -m ziglang"
for A in aarch64 x86_64; do
  TGT="$A-linux-gnu.2.17"; CPU=""; [ $A = aarch64 ] && CPU="-mcpu=cortex_a53"
  $ZIG cc -target $TGT $CPU -O3 -fno-math-errno -ffp-contract=fast -fPIC -fvisibility=hidden -shared -o libbdust_$A.so bdust.c -lm -lpthread -ldl
  $ZIG cc -target $TGT -O3 -fno-math-errno -ffp-contract=fast -fvisibility=hidden -shared -fPIC -o libbafx_$A.so bafx.c -lm -lpthread -ldl
done
ls -la *.so
