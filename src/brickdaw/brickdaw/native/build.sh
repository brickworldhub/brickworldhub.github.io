#!/bin/sh
# Builds libbdaw for the consoles (aarch64) and Linux x86_64 with zig (pip install ziglang).
# Needs, next to this folder:
#   fluidsynth/   https://github.com/FluidSynth/fluidsynth  commit e007fbf1b7d6db09c827a1cc1fb9039d3a2783a7
#                 with fluidsynth-brickdaw.patch applied (git apply)
#   lame-3.100/   https://lame.sourceforge.io
set -e
cd "$(dirname "$0")"; N=$PWD; F=$N/../fluidsynth; M=$N/../lame-3.100; W=$N/../build; mkdir -p $W/tc
for A in aarch64 x86_64; do
  CPU=""; [ $A = aarch64 ] && CPU="-mcpu=cortex_a53"
  for t in cc c++; do printf '#!/bin/sh\nexec python3 -m ziglang %s -target %s-linux-gnu.2.17 %s "$@"\n' $t $A "$CPU" > $W/tc/$A-$t; done
  for t in ar ranlib; do printf '#!/bin/sh\nexec python3 -m ziglang %s "$@"\n' $t > $W/tc/$t; done
  chmod +x $W/tc/*
  OFF=""; for o in alsa dbus jack ladspa libsndfile midishare network oss sdl3 pulseaudio pipewire readline openmp native-dls signalsmith systemd aufile ipv6; do OFF="$OFF -Denable-$o=off"; done
  mkdir -p $W/fs_$A $W/lame_$A
  ( cd $W/fs_$A && cmake $F -DCMAKE_SYSTEM_NAME=Linux -DCMAKE_SYSTEM_PROCESSOR=$A -DCMAKE_C_COMPILER=$W/tc/$A-cc -DCMAKE_CXX_COMPILER=$W/tc/$A-c++ \
      -DCMAKE_AR=$W/tc/ar -DCMAKE_RANLIB=$W/tc/ranlib -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_FLAGS_RELEASE="-O3 -DNDEBUG -fno-math-errno -ffp-contract=fast" \
      -DCMAKE_POSITION_INDEPENDENT_CODE=ON -DBUILD_SHARED_LIBS=off -Dosal=cpp11 -Denable-floats=on $OFF && make -j4 libfluidsynth )
  ( cd $W/lame_$A && CC=$W/tc/$A-cc AR=$W/tc/ar RANLIB=$W/tc/ranlib CFLAGS="-O3 -fPIC -fno-math-errno" $M/configure --host=$A-linux-gnu \
      --disable-shared --enable-static --disable-frontend --disable-decoder --disable-analyzer-hooks --disable-gtktest && make -j4 )
  I="-I$W/fs_$A/include -I$W/fs_$A -I$W/fs_$A/src -I$F/include -I$F/src -I$F/src/utils -I$F/src/synth -I$F/src/rvoice -I$F/src/sfloader -I$F/src/midi -I$F/src/bindings -I$F/src/drivers -I$M/include"
  $W/tc/$A-cc -O3 -fPIC -fno-math-errno -ffp-contract=fast -fvisibility=hidden -w $I -c bdaw.c -o $W/bdaw_$A.o
  $W/tc/$A-cc -O3 -fPIC -fno-math-errno -ffp-contract=fast -fvisibility=hidden -w -include bafx_names.h -c bafx.c -o $W/bafx_$A.o     # BrickAmbientFX's effects
  $W/tc/$A-c++ -shared -s -fPIC -o libbdaw_$A.so $W/bdaw_$A.o $W/bafx_$A.o $W/fs_$A/src/libfluidsynth.a $W/lame_$A/libmp3lame/.libs/libmp3lame.a -lm -lpthread -ldl
done
