# BrickDust 0.4.1 beta 3

A granular synth you can play, for the TrimUI Brick (KNULLI). Out on 25 December 2026.
This is a beta: it works well, but keep a copy of your sounds and tell us what you find.

BrickDust takes a sample and cuts it into tiny grains. Every note you play on a MIDI keyboard gets
its own cloud of grains, in tune with the key. So you can play your own chords and progressions
with a granular sound, and keep it in time with the rest of your gear over MIDI clock.
With LIVE, the grains play on the sound coming in from a USB audio card, in real time.

## What you need
- A TrimUI Brick with KNULLI (it runs on other KNULLI consoles too, like the Anbernic RG40XXV).
- A USB MIDI keyboard (optional: you can also play a chord on the console's buttons).
- A USB audio card (optional: the console's jack works too as output; LIVE needs a USB input).

## The pages
- **GRAIN**: the sample and the grains, in two columns: SOUND and WHERE on the left, GRAIN and AMOUNT on
  the right. The first row is LIVE (see below).
  - Sample: A opens the browser, LEFT / RIGHT steps to the next file.
  - Root note: the note of the sample. When you play this key you hear the sample at its own pitch.
    BrickDust reads it from the file name (e.g. `pad_C3.wav`) or finds it by itself. A = detect again.
  - Position: where in the sample the grains come from.
  - Scan / Scan time: the position travels through the sample by itself (forward, backward, there and
    back), in bars on the tempo or in seconds.
  - Spray: how far around that point they can jump (in ms, + or -).
  - Pitch: the grains from -24 to +12 semitones (adds to Octave on VOICE).
  - Size: how long each grain is (5 ms - 2 s).
  - Density: how many grains. Density by = Per second (1-100 a second) or Overlap (x1-x24 grains at
    the same time: with a longer Size the sound stays full by itself).
  - Smooth (0-100%): how close each grain starts to the same point of the wave. More = the grains add up
    instead of cancelling: smoother pads on pitched sounds (it needs the right root note).
  - Sync: Free, or one grain on every 1/4, 1/8, 1/8T, 1/16, 1/16T or 1/32 of the tempo.
  - Jump: the position jumps to a random place (0 = off, 100% = anywhere). Jump rate: 1/16 to 4 bars
    on the tempo, or 0.1 to 4 seconds.
  - Pitch rnd, Reverse (the chance that a grain plays backwards), Drift (the position wanders slowly).
  - Grain attack / Grain release: how each grain comes in and goes out (0 = sharp, 100% = slow fade).
  - The waveform: solid line = where the grains come from, top bar = size, bottom bracket = spray,
    short lines = the grains playing now.
- **VOICE**: the envelope of each note, drawn on the right, the output filter, (Attack, Decay, Sustain, Release), Octave, Fine, Stereo, how velocity
  changes level and density, how much the mod wheel (or aftertouch) adds to Spray, Level.
- **LAYER**: up to four samples. Layer A is the sample on GRAIN; B, C and D are optional, each with its root
  note and level. Vector X / Y mixes them grain by grain (A top-left, B top-right, C bottom-left, D bottom-right).
  PLAY XY = Vector: the D-pad / stick in PLAY moves the vector point.
- **MOVE**: two LFOs (shape, rate or sync, depth, target).
- **FX2**: the reverb and the glitch of BrickAmbientFX (left column REVERB, right column GLITCH; A on
  Events opens the grid of the 16 glitch events).
- **FX1**: EQ (low cut, low, mid, high, high cut), MOD (chorus, ensemble, flanger, phaser, tremolo,
  auto-pan, vibrato) and DELAY (digital, tape, analog, dual, reverse, shimmer; free or in time with
  the tempo). They come before FX2 (glitch, then reverb): the sound goes grains -> filter -> FX1 -> FX2.
- **REC**: record your own sample. Source: the internal mic (Brick) or a USB card; USB input,
  Channel (1, 2, 1+2 or Stereo), Input gain, Normalize. A on Record starts, A again stops; then give the take
  a name (first the TRIM editor: move S and E to cut the silence, Y = auto, X = listen). It is saved to `samples/recordings`, loads into this sound and its root note is found by ear.
  With the internal mic the sound stops while recording (the console can't do both); on a USB card it keeps going.
  Monitor (USB only): you hear the input while on REC or recording; while recording, BrickDust's
  own notes are silent. Source and Input here are also the input for LIVE.
- **LIVE** (first row of GRAIN, needs a USB source chosen on REC): the grains play on what comes in, in
  real time, from the last 16 seconds of it. GRAIN then shows Root note, Back in time (Now = right away),
  Dry / wet and Freeze (also Y) in place of Sample and Position; Reverse and the LAYER page are hidden.
  Turning LIVE on sets a ready live sound (root C3 = your instrument as it is, spray 140 ms, size 50 ms,
  density x5.6 overlap, smooth on); turning it off brings back the sound you had.
  A long Size, Spray or Jump means more delay. Save with LIVE on = a LIVE preset: loading it turns LIVE on
  with its own settings. If the USB card drops out, BrickDust opens it again when it is back.
- **SET**: preset, save as, clear slot, MIDI map, output, latency, clock, tempo, MIDI channel, tune, bend range, the chord for PLAY, colour.

## PLAY (X)
- D-pad (or the RG40XXV stick) moves the point: left / right = position in the sample,
  up / down = density (size when Sync is on).
- A B X Y play a chord on the root note. L1 / R1 octave, L2 / R2 one semitone.
- START = HOLD. SELECT (tap) leaves PLAY.

## HOLD and sustain
- Y (or START in PLAY) turns HOLD on: the notes keep playing when you let go, so a chord becomes a drone.
  Play a new chord and it replaces the old one. HOLD off lets them fade out.
- The sustain pedal (CC 64) works too.

## Pads
For a smooth pad: SIZE long (500 ms - 2 s), DENSITY BY = Overlap (x6 - x12), SMOOTH = On,
grain attack / release 50%, SPRAY low, Pitch rnd 0, SYNC off. Start from P08 SMOOTH PAD.

## Presets
- 128 presets: 0-15 factory, 16-127 yours (in `user_presets.json`). L2 / R2 to change, START to save
  (choose the slot, then the name). A * means the sound is changed and not saved.
- MIDI Program Change 0-127 loads the preset with that number.

## MIDI
- MIDI learn: B on a value, then move a knob on your controller. SET > MIDI map clears them.
- Notes, velocity, pitch bend, mod wheel (CC 1), aftertouch, sustain (CC 64), all notes off.
- MIDI clock: with Clock = MIDI / int, BrickDust follows the clock when it comes and uses its own
  tempo when it doesn't. Start puts the grid back to the first beat. Clock = Internal ignores it.

## Samples
- BrickDust shows the WAV files in `brickdust/samples` and in BrickSampler's `bricksampler/samples`
  (your recordings too). Put your own files in `brickdust/samples/user`.
- Y in the sample list: rename or delete one of your own samples.
- Mono or stereo, any rate (it becomes 48 kHz), up to 2 minutes.
- The two factory samples were made from scratch for BrickDust.

## Buttons
UP / DOWN select, LEFT / RIGHT change, A step a setting, B MIDI learn, X PLAY, Y HOLD (LIVE: freeze),
L1 / R1 page, L2 / R2 preset, START save as, hold SELECT for help, SELECT + START quit.

## Licence
GNU GPL version 3 (see LICENSE). Made by Alessandro Pietrosanti - BrickWorld, https://brickworldhub.com
TrimUI, Brick, Anbernic and RG40XXV are trademarks of their owners. BrickWorld is not affiliated with TrimUI or Anbernic.
