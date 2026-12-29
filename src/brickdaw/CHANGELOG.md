# BrickDAW changelog

## 0.1.0 beta 5 (2026-12-29)
- New in the X menu of SONG: CLEAR WHOLE TRACK takes away all the notes of the track, with or without the loop. The sound
  and the mix stay. UNDO brings the notes back.
- CLEAR THIS TRACK is now called CLEAR THESE BARS (or CLEAR THIS BAR), because that is what it does.
- SET: the text of the EXPORT row was cut. Fixed.

## 0.1.0 beta 4 (2026-12-28)
- Fixed: the Shimmer delay and the Shimmer reverb got noisy after some minutes. Now they stay clean, also in the exports.

## 0.1.0 beta 3 (2026-12-26)
- New export: PDF SCORE. Choose from 1 to 8 tracks and what each one puts on the paper: NOTES (a staff), CHORDS (the
  chord names over the bars) or NOTES+CHORDS. Whole song or loop. The choice is saved with the song.
- ROUND NOTES TO 1/16 or 1/8 makes the score easy to read. It changes the paper only, not your notes.
- One staff is one line of music: when a track plays more notes together, the highest is written. Drum kits have no score,
  and triplets are rounded to the nearest 1/16.

## 0.1.0 beta 2 (2026-12-26)
- The effects are now BrickAmbientFX's own: MOD (chorus, ensemble, flanger, phaser), DELAY (digital, tape, analog,
  dual, reverse, shimmer, in time with the song) and REVERB (room, plate, hall, cloud, shimmer, bloom).
- New FX page for their settings, saved with the song. The delay can go into the reverb too.
- MIX: every track has its own MOD, DLY and REV level.
- The console's volume keys work, as in the other apps: 5% steps, remembered. VOLUME takes the place of MASTER on SET.
  Exports are always at full level.
- Songs from beta 1 open as they are; their chorus level becomes the MOD level.

## 0.1.0 beta 1 (2026-12-26)
First version to try.
- 8 tracks on one timeline (up to 200 bars, 4/4), loop range, overdub, count-in, metronome, input quantize.
- 217 sounds, ready from the start: the General MIDI set, variations and drum kits (MuseScore General).
- Play from a USB MIDI keyboard or from the console: 8 notes of the scale, or 8 drum pads in two banks.
- Records notes, velocity, sustain pedal, pitch bend and mod wheel.
- EDIT: piano roll with length and velocity. MIX: pan, reverb, chorus, volume, mute, solo.
- Projects P00-P99 with names. Your work is also kept by itself, even if you don't save.
- Export WAV (16 / 24 bit), MP3 (128 / 192 / 320) and MIDI; whole song or loop; one mix or one file per track.
