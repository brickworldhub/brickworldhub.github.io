# BrickPHY 0.3.1 beta 1 (test)

A physical modelling synth for the TrimUI Brick and Anbernic RG40XXV (KNULLI), in the spirit of the 90s physical modelling synths.

Every sound has an **Instrument**:

- **ELEMENTS** - one voice of Mutable Instruments Elements: something sets a body ringing. You choose how it is played (bow, blow, strike) and what kind of body rings (a string, a bar, a plate, a bell).
- **TRUMPET, BRASS, FLUTE, RECORDER, OBOE** (new in 0.3) - real wind instruments: a tube with a mouthpiece (lips, an air jet, or a double reed) that you blow. They are monophonic and legato, like the real thing: play a new note while the last one is still held and it slides across without a new attack.

Play it from a MIDI keyboard, from the console's own buttons, or (on the Brick) blow into the mic (Breath).

## Pages

With a wind instrument the first two pages are **BLOW** and **BODY**:

- **BLOW** - how you blow it.
  - Instrument (left/right or A to change it; a wind instrument starts from its own settings).
  - Pressure: how hard it is blown. More pressure = a brighter, harder sound (a flute blown too hard jumps up, like a real one).
  - Attack: how fast the air builds up. Tongue: the accent at the start of a note. Breath noise: the air you hear.
  - Vibrato, Vib speed, Vib delay (vibrato that comes in after the note starts). Release: how the note ends.
- **BODY** - the instrument itself.
  - Lips / Jet / Reed (the mouthpiece: lip tension, jet length or reed stiffness), Bore width (narrow = brighter, wide = rounder), Bell (closed = dark and muted, open = bright), Brightness.
  - Octave, Glide (the slide between legato notes), Fine, Level.
  - The right side draws the instrument, and the air moving in it while it plays.

With ELEMENTS:

- **EXCITE** - how the sound is played.
  - Contour: short strike, swell, long or hold.
  - Bow and Bow timbre.
  - Blow, Blow flow and Blow timbre.
  - Strike, Mallet and Strike timbre.
- **RESON** - the body that rings.
  - Geometry (from string to bar, plate and bell), Brightness, Damping (how long it rings), Position (where it is played), Space (stereo width and reverb).
  - Octave, Glide, Fine, Level.
- **SET** - Output (internal or USB audio card), Breath, Mic gain, Threshold, Range (these four only on the Brick), latency, master tune, bend range, velocity, display colour, Restore (the factory version of this sound).

16 sounds: Trumpet, Soft Trumpet, Horn, Brass Low, Flute, Breathy Flute, Recorder, Alto Recorder, Oboe, Soft Oboe, then six Elements sounds: Wind Pipe, Breath Drone, Cello Dust, Bowed Metal, Pluck, Glass Bell. When you update from 0.1 or 0.2, the sounds are replaced by this new set (your settings stay). Your changes are saved by themselves. B puts a value back to the factory value, SET > Restore puts back the whole sound.

## Output

SET > Output: **INTERNAL** (the console's headphone jack / speaker) or **USB 1** (a USB audio card, if one is connected). It changes at once, without restarting. If the USB card is unplugged, the sound goes back to the internal output.

## Breath (new in 0.2, TrimUI Brick only)

Blow into the Brick's microphone to play. The RG40XXV has no built-in microphone, so there Breath and its settings are hidden. Soft = a slow, soft start; harder = a stronger sound. The air from the mic also goes into the sound itself, so it really breathes.

- Turn it on in **SET > Breath**. It only works when **Output is a USB audio card** (USB 1): the Brick's speaker is right next to the mic, so on the Brick it would feed back. With Output on INTERNAL, Breath stays off and SET shows "On, USB only".
- The note comes from your MIDI keyboard, from play mode, or from the last note played (Y = HOLD is not needed: the breath opens and closes the note).
- **Mic gain**: start at 8. If hard blowing sounds broken, go lower.
- **Threshold**: how loud the breath must be to start a note (start at -45 dB). If notes start by themselves, raise it.
- **Range**: how much harder you must blow to reach full strength (40 dB).
- SET shows a BREATH meter: mic level with the threshold mark, and the breath strength. The header shows AIR (lit while you blow); on EXCITE a fourth bar, AIR, shows the breath.
- With the wind instruments, the breath is the player's lungs: it opens the note, it sets the pressure all the time (soft, loud, swells, accents), and the real air from the mic is mixed into the breath noise. Hold the note on the keyboard (or with play mode) and play the phrase with your breath. With a flute, a soft breath gives mostly air; blow a bit more and the note speaks.
- On the BLOW page the AIR bar shows the air going in.
- Elements sounds to try with breath: WIND PIPE, BREATH DRONE, CELLO DUST. Struck sounds play one note at every puff.

## Play mode (no MIDI needed)

Press **X**. The D-pad and A B X Y play 8 notes of a scale. L1/R1 octave, L2/R2 scale (minor, major, pentatonic, chromatic). START or SELECT exits.

## Controls

| | |
|---|---|
| Up / down | select |
| Left / right | change value |
| A | step a setting |
| B | back to the factory value |
| X | play mode |
| Y | hold: the last note keeps playing (good for bow and blow sounds) |
| L1 / R1 | page |
| L2 / R2 | sound 1-16 |
| START | save (it also saves by itself) |
| SELECT + START | quit |
| hold SELECT | show the controls |
| volume buttons | output volume |

On the RG40XXV the stick works like the D-pad. If a button does nothing, start "BrickPHY (debug input)" once: it shows the number of every button you press. You can then add your own map in brickphy/controls.json ("joy_buttons"); your map wins over the console's.

## MIDI

Any MIDI keyboard on USB, any channel. Notes with velocity, pitch bend.

## Consoles

One zip works on both consoles: BrickPHY finds the console by itself and uses its screen and buttons.

- **TrimUI Brick**: 1024x768 screen. Breath with the built-in mic (USB output only).
- **Anbernic RG40XXV**: 640x480 screen (the same display, drawn at a smaller size). No built-in mic, so no Breath. USB audio and MIDI work through the USB-C port. It is the only port, so to use a USB audio card and a MIDI keyboard together you need a USB hub, and the console can't charge while they are plugged in (unless the hub is powered). Charge it first.
- brickphy/log.txt says which console was found, the screen size and the dot size.

## Licence and thanks

TrimUI, Brick, Anbernic and RG40XXV are trademarks of their owners. BrickWorld is not affiliated with TrimUI or Anbernic.


BrickPHY: GPL-3.0, Alessandro Pietrosanti - BrickWorld (https://brickworldhub.com).
The Elements voice is the DSP code of Mutable Instruments Elements by Emilie Gillet (MIT License), in native/third_party.
The wind instruments (native/winds.c) are our own digital waveguide models (GPL-3.0), built on the classic designs of the Synthesis ToolKit by Perry Cook and Gary Scavone, and tuned note by note.
