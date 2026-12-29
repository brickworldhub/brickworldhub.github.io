# BrickDust changelog

## 0.4.1 beta 5 (2026-12-29)
- On the REC page BrickDust's own notes are silent: MIDI doesn't play BrickDust there, so with a synth
  on USB you hear only the synth. Back on the other pages everything plays again (a HOLD chord too).

## 0.4.1 beta 4 (2026-12-27)
- Fix: the Shimmer reverb and the Shimmer delay (FX1 and FX2) got noisy after some minutes of playing. Now
  they stay clean however long BrickDust runs.

## 0.4.1 beta 3 (2026-12-26)
- New page FX1: EQ, MOD and DELAY from BrickAmbientFX, in their own chain before the glitch and the reverb
  (so they work together with the glitch). The old FX page (reverb, glitch) is now FX2: the tabs FX1 FX2
  follow the order of the sound.
  - EQ: on / off, low cut, low, mid (and its frequency), high, high cut.
  - MOD: Chorus, Ensemble, Flanger, Phaser, Tremolo, Auto-pan, Vibrato; rate or sync to the tempo,
    depth, color, mix.
  - DELAY: Digital, Tape, Analog, Dual, Reverse, Shimmer; time or sync to the tempo (1/1 ... 1/32,
    dotted, triplets), feedback, mix, mode (stereo, ping-pong, mono).
- LAYER: a level for layers B, C and D (0-200%).

## 0.4.1 beta 2 (2026-12-26)
- GRAIN page redrawn: the sample (or the LIVE buffer) across the whole screen on top, the rows in two
  columns by group: SOUND and WHERE on the left, GRAIN and AMOUNT on the right (in LIVE: SOUND, LIVE,
  WHERE / GRAIN, AMOUNT). Everything on one screen. UP / DOWN go down the left column, then the right.
  The small lens under the waveform is gone.
- The SIZE bar on the waveform is centred on the position (half before, half after), as the grains play.
- SMOOTH is now 0-100%: how close to the common point of the wave each grain starts. 0% = free grains,
  100% = all in phase (the old On). Sounds that had On are at 100%.

## 0.4.1 beta 1 (2026-12-26)
- PITCH on GRAIN (under Spray): the grains play from -24 to +12 semitones, and the keys stay in tune
  with it. -12 or -24 = slow, dark grains for pads. OCTAVE on VOICE stays as it is (they add up).
- SCAN and SCAN TIME moved from MOVE to GRAIN, under Position: how the position travels through the
  sample (forward, backward, there and back) and in how long. MOVE now has only the two LFOs.
- REC: MONITOR (On by default, USB only). What comes in from the USB card goes to the output while you
  are on REC or recording, so you hear your synth. While recording from USB, BrickDust's own notes are
  silent: you hear only what you record. (Not with the internal mic: it can't play and record at once.)
- REC page title is just RECORD.
- Safe start: audio always starts on the console's own output and mic; right after, BrickDust looks for
  the USB card you used last time (output and input) and switches to it if it is connected ("USB: ...").
  If it isn't, it stays on internal and remembers the card for the next start.

## 0.4.0 Xmas beta (25 December 2026)
The first public BrickDust: a granular synth you can play, with MIDI notes, chords and MIDI clock,
your own recordings, four sample layers, Scan and LFOs, filter, BrickAmbientFX reverb and glitch,
128 presets with MIDI Program Change, MIDI learn, smooth pads and LIVE (grains on the USB input).
Same code as 0.4.0 beta 5, tested on the TrimUI Brick. The steps that led here are below.

## 0.4.0 beta 5 (2026-12-17) - LIVE on the GRAIN page
- LIVE is now the first row of GRAIN (Off by default). With LIVE on, GRAIN shows: LIVE, ROOT NOTE,
  BACK IN TIME, DRY / WET, FREEZE, then SPRAY, SIZE and the rest. SAMPLE and POSITION are hidden.
  REC is only for recording again (Source and Input stay there: LIVE uses them).
- LIVE on sets a ready live sound: root C3, Back in time Now, 100% wet, Freeze off, spray 140 ms,
  size 50 ms, density x5.6 overlap, smooth on, sync free, jump 11% every 0.1 s, pitch rnd off,
  grain attack 75%, release 70%, drift 0. LIVE off brings back the sound you had.
- In LIVE, REVERSE and the LAYER page are hidden.
- FEEDBACK removed.
- LIVE: if the USB card resets or is unplugged, BrickDust opens the input again by itself when it is
  back ("USB INPUT LOST: RECONNECTING..." / "USB INPUT BACK"). The card's input is unmuted every time
  it opens (after a reset it came back muted: no sound and no meter).
- LIVE presets: saving with LIVE on keeps LIVE, Back in time and Dry / wet in the preset (not Freeze).
  Loading it (L2 / R2 or MIDI Program Change) turns LIVE on with the preset's own values; a normal
  preset turns LIVE off. LIVE turned on by hand still sets the LIVE defaults.
- SPRAY now shows in milliseconds (how far the grains scatter, + or -).
- Long lists scroll (GRAIN has more rows than the screen).

## 0.4.0 beta 4 (2026-12-17) - PADS
- SIZE now goes up to 2 seconds (was 0.5 s). Your sounds don't change: the old range is the same.
- DENSITY BY (GRAIN page): Per second (as before) or Overlap = how many grains play at the same time
  (x1 .. x24). With Overlap, a longer SIZE keeps the pad full by itself.
- SMOOTH (GRAIN page): every grain starts on the same point of the waveform, so overlapping grains
  add up instead of cancelling. No more "frying" on pitched sounds: on a steady tone the pad is as
  smooth as the original sound (tests: half the wobble of before).
- Chords no longer run out of grains: when all the notes together need more than Max grains, every
  note gets a few less grains, evenly spaced, instead of holes.
- New factory presets: P08 SMOOTH PAD, P09 WIDE STRINGS.

## 0.4.0 beta 3 (2026-12-13)
- LIVE: TIME BACK is now called BACK IN TIME.
- LIVE + JUMP: jumps only go back in time (the future isn't there yet), up to about 14 s with JUMP
  at 100%. With a Jump rate on the tempo they go back by whole steps (1/16, 1/8, 1/4...), so the
  repeat falls in time with what you play: a granular beat repeat. With FREEZE on, or a rate in
  seconds, they land anywhere in that range.

## 0.4.0 beta 2 (2026-12-13)
- LIVE: new TIME BACK (now BACK IN TIME) on REC (Now by default). The live grains now play right away (about one grain
  long behind the input: ~100 ms at the default size, ~30 ms with small grains). Before, they used
  POSITION, so with 40% they waited seconds. Scan / LFO on position still move them.
- MOVE is back to the list (the knobs version was slow on the Brick).

## 0.4.0 beta 1 (2026-12-13)
LIVE (0.4)
- REC page: LIVE On puts the grains on the USB input in real time. The last 16 seconds of the input go
  into a buffer and the grains play from it: POSITION is how far back in time they read (0 = just now).
  The harmony comes from what you play in and from the keys: one voice plays at the root note all the
  time, and MIDI notes and chords add more on top.
- FREEZE (Y while LIVE is on) stops the buffer and keeps what is in it, to play over it.
  FEEDBACK sends the grains back into the buffer, DRY / WET mixes your input with the grains.
- The waveforms show the live buffer, with NOW on the right. Header: L = live, F = freeze.
- LIVE needs a USB source (interface, USB mic, synth with USB audio).

PRESETS AND MIDI (0.3)
- Presets as in BrickAmbientFX: 128 slots, 0-15 factory (read-only), 16-127 yours, saved in
  user_presets.json. MIDI Program Change loads them straight away.
- L2 / R2 go through the factory sounds, yours and the first empty slot. A sound you changed shows a *
  (P03*), and before you leave it BrickDust asks: SAVE FIRST, DON'T SAVE, CANCEL.
- START = Save as: choose a slot (16-127), confirm if it overwrites, then the name (spaces allowed).
- SET: Preset (A reloads it), Save as, Clear slot (asks twice), MIDI map (clear all learned CC).
- MIDI learn: B on any value, then move a knob or slider on your controller. The value follows the CC over
  its whole range. (B no longer resets to the factory value.)
- Sample browser: Y on one of your own samples (samples/user and your takes) to RENAME or DELETE it.
  Presets using it follow the new name.
- The 16 sounds of 0.2.5: the ones you changed move to user presets 16 and up, nothing is lost.

MOVE PAGE, GRAPHIC
- MOVE is now a front panel: SCAN buttons and TIME knob next to the sample, and for each LFO the target,
  the seven shapes as icons, the wave moving, RATE and DEPTH knobs and the SYNC switch.
  UP / DOWN chooses the control, LEFT / RIGHT turns it, the footer shows the name and value.
  With SYNC on, RATE turns through the note values (1 bar, 1/4, 1/8T...).

## 0.2.5 beta 1 (2026-12-13)
- REC: after a take the TRIM editor opens. Move the start (S) and end (E) markers to cut the silence,
  Y finds the sound by itself, X lets you listen to the part you keep, then A to name and save.
  The cuts get a 5 ms fade, so they never click.
- New LAYER page: up to four samples (A = the main one, B, C, D), each with its own root note. The
  VECTOR point (X / Y) mixes them grain by grain: A top-left, B top-right, C bottom-left, D bottom-right.
  PLAY XY = Vector moves the vector point with the D-pad / stick in PLAY.
- New MOVE page: SCAN (forward, backward, there and back; in bars on the tempo or in seconds) and two LFOs
  (sine, triangle, saws, square, S&H, smooth random; free or synced) to position, spray, size, density,
  pitch, cutoff, level, vector X / Y, reverse or stereo. MIDI Start resets them.
- VOICE: output filter (low-pass, high-pass, band-pass) with cutoff and resonance; switching type or
  turning it on and off glides, no clicks.
- New FX page with BrickAmbientFX's own REVERB (Room, Plate, Hall, Cloud, Shimmer with its interval,
  Bloom) and GLITCH (16 events on the grid, slices free or synced, chance, intensity, mix, trigger).
  The tails ring out when you turn them off.
- SET: Max grains (32 / 64 / 96 / 128, 96 by default) to keep CPU free for the effects.
- Lighter grain engine (no divisions in the loop, mono samples need half the work).
- Factory sounds use the new parts (reverbs, a glitch pulse, a slow scan, a two-layer vector sound).

## 0.1.5 beta 1 (2026-12-13)
- New REC page with the recorder of BrickSampler: the Brick's internal mic or any USB card that can
  record (audio interface, USB mic, synth with USB audio). USB input, channel 1, 2, 1+2 or Stereo
  (new in BrickDust), input gain, normalize. The USB input stays open with a live meter.
- With the internal mic and the sound on the console, the sound stops while you record and comes back
  after (with a short fade): the console can't play and record at the same time. With the sound on a
  USB card it keeps playing.
- Every take gets a name on the on-screen keyboard (DUST_001, DUST_002...), is saved to
  samples/recordings (48 kHz, 24-bit, mono or stereo), loads straight into the sound you are on, and
  its root note is found by ear. Up to 2 minutes.

## 0.1.0 beta 3 (2026-12-13)
- GRAIN ATTACK and GRAIN RELEASE (0-100% of the grain) take the place of Window: grains can start sharp or
  fade in, and stop sharp or fade out. Always at least 1 ms of fade, so a sharp grain never clicks.
  Sounds saved with a Window are changed by themselves (Soft / Triangle 50/50, Flat 25/25, Pluck 2/98).
- The lens draws one grain's shape (attack / release) when the grain is wide enough to see.
- VOICE page: the envelope (Attack, Decay, Sustain, Release) as a picture, with a dot for every note
  playing at its level now.
- Checked for clicks: sharp 5 ms grains, fast changes of every grain setting while a chord plays, and
  changing sample while playing.

## 0.1.0 beta 2 (2026-12-13)
- See the grains: every grain is a short line where it is playing now (taller = louder), moving
  forward, or backward when it is reversed.
- Size is drawn on the waveform (bar at the top), next to spray (bracket at the bottom).
- New lens under the waveform: 4 seconds around the position, so size, spray and grains are big enough to see.
- New JUMP (0-100%): the position jumps to a random place, as far as the amount allows. JUMP RATE:
  1/16 to 4 bars (on the tempo, MIDI clock too) or 0.1 to 4 seconds. The waveform shows the jumps.
- Stereo moved to the VOICE page to make room.
- Factory sounds DRONE and BROKEN TAPE use Jump.

## 0.1.0 beta 1 (2026-12-13)
First test version.
- Granular engine in C: 8 voices, up to 128 grains, cubic interpolation, mono or stereo samples.
- Every note has its own grain cloud and envelope, in tune with the key (ROOT note per sound:
  from the file name, or found by ear).
- Grains free (1-100 per second) or synced to the tempo (1/4 to 1/32, triplets), from MIDI clock or the
  internal tempo. MIDI Start resets the grid.
- HOLD (drone, a new chord replaces the old one) and sustain pedal.
- PLAY page: XY point (position / density) on the D-pad or the RG40XXV stick, chord on A B X Y.
- Sample browser: BrickDust's samples and BrickSampler's (recordings included).
- 16 sounds, 8 factory sounds, two factory samples made from scratch.
- TrimUI Brick and Anbernic RG40XXV (one zip).
