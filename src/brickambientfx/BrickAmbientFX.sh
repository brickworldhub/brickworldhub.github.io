#!/bin/sh
# BrickAmbientFX (Sarta Edition) launcher for KNULLI (TrimUI Brick, Anbernic RG40XXV).
# Lives in /userdata/roms/ports/ next to the brickambientfx/ folder.

DIR="$(dirname "$(readlink -f "$0")")/brickambientfx"
cd "$DIR" || exit 1
LOG="$DIR/log.txt"
[ -f "$LOG" ] && mv -f "$LOG" "$DIR/log_previous.txt"

# Write the log to the SD card every 2 s, so it survives a forced power-off.
( while sleep 2; do sync; done ) &
SYNCER=$!

{
  echo "=== BrickAmbientFX $(date)"
  uname -a
  echo "model: $(tr -d '\0' < /proc/device-tree/model 2>/dev/null)"
  echo "python: $(command -v python3)"
  python3 --version
  echo "aplay: $(command -v aplay)  arecord: $(command -v arecord)"
  echo "sound devices:"; ls /dev/snd 2>/dev/null
  T=""; command -v timeout >/dev/null 2>&1 && T="timeout 3"   # 1.6: never hang here on a stuck USB card
  $T aplay -l 2>&1 | head -20
  $T arecord -l 2>&1 | head -20
  c=/sys/devices/system/cpu/cpu0/cpufreq
  echo "cpu: now $(cat $c/scaling_cur_freq 2>/dev/null) kHz, min $(cat $c/scaling_min_freq 2>/dev/null), max $(cat $c/scaling_max_freq 2>/dev/null), governor $(cat $c/scaling_governor 2>/dev/null)"
} > "$LOG" 2>&1

# First run: unpack the bundled NumPy (KNULLI doesn't ship it).
if [ ! -f "$DIR/vendor/numpy/__init__.py" ] && [ -f "$DIR/vendor_numpy.zip" ]; then
  echo "unpacking NumPy..." >> "$LOG"
  rm -rf "$DIR/vendor"
  python3 -m zipfile -e "$DIR/vendor_numpy.zip" "$DIR/vendor" >> "$LOG" 2>&1 && echo "NumPy unpacked" >> "$LOG"
  sync
fi

export PYTHONUNBUFFERED=1
export PYTHONDONTWRITEBYTECODE=1
export PYTHONFAULTHANDLER=1
export OPENBLAS_NUM_THREADS=1
export OMP_NUM_THREADS=1

python3 brickambientfx.py "$@" >> "$LOG" 2>&1
echo "=== exited with code $? at $(date)" >> "$LOG"
kill $SYNCER 2>/dev/null
sync
