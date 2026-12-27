# BrickDAW

A notepad for musical ideas on the TrimUI Brick. Also runs on the Anbernic RG40XXV.
8 tracks, a General MIDI sound library that is always there, and you play: from a MIDI keyboard or from the console.

## Everywhere
START play / stop - SELECT record on / off - L1 R1 change page - volume keys = volume - hold SELECT for the controls - SELECT + START quit

- **SONG** - D-pad: track and bar. A edits the bar, B chooses the sound, X copy / paste / repeat / undo, Y mute, L2 R2 loop start / end (again on the same bar: loop off).
- **PLAY** - D-pad and A B X Y play 8 notes of the scale (key and scale are on SET) or 8 drum pads. L2 R2 octave or pad bank.
- **EDIT** - A adds or deletes a note. B + left / right length, B + up / down velocity, Y + D-pad moves the note, X grid / quantize / undo, B back.
- **MIX** - left / right track, up / down PAN MOD DLY REV VOL, A + left / right changes the value (L2 R2 by 10), Y mute, X solo.
- **FX** - MOD, DELAY and REVERB from BrickAmbientFX: up / down choose, left / right change (L2 R2 faster), Y next effect. How much of each track goes there: MIX.
- **SET** - project, tempo (A = tap), key, scale, quantize, metronome, MIDI, output, export.

## Recording
SELECT records on the selected track, from the bar you are on, after the count-in. With a loop on, every round adds notes.
Notes are quantized as you play (SET > QUANTIZE, OFF for none). X > UNDO takes the last take away.

## MIDI
Notes, velocity, pitch bend, mod wheel, sustain pedal, program change (sound of the selected track).
SET > CLOCK > FROM MIDI follows the tempo, start and stop of another machine.

## Exports
`brickdaw/exports`: WAV, MP3, a MIDI file to go on in your DAW, or a PDF score (melody and chord names) of the tracks you choose.

## Licences
BrickDAW: GPL-3.0 (LICENSE). Effects: BrickAmbientFX (GPL-3.0). FluidSynth 2.6 (LGPL-2.1, with native/fluidsynth-brickdaw.patch), LAME 3.100 (LGPL), stb_vorbis (public domain).
Sounds: MuseScore General (MIT, parts public domain or CC0), see sounds/MuseScore_General_LICENSE.txt. NumPy (BSD). Music symbols in the PDF score: Bravura by Steinberg (OFL 1.1, LICENSE_Bravura_OFL.txt). Build: native/build.sh.
The music you make with the sounds is yours.

TrimUI, Brick, Anbernic and RG40XXV are trademarks of their owners. BrickWorld is not affiliated with TrimUI or Anbernic.
