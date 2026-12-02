# BrickAmbientFX v1.4.0 - Sarta Edition

An ambient stereo multi-effect for the TrimUI Brick and the Anbernic RG40XXV (KNULLI). It is built on BrickFX 0.2.2 and takes its idea
from the Zoom Neurig: compressor, amp and cabinet, modulation, delay and reverb, serial or split routing, stereo out
and presets. For ambient music the delay, reverb and modulation go much further than in BrickFX.

    USB audio device (synth, audio interface...) --USB--> Brick --headphone jack--> audio interface

Same screen, same buttons and same audio engine (USB input, drift resampler, low latency output) as BrickFX.

## The chain

    COMP > AMP + CAB > MOD > DELAY > REVERB                 Routing: Serial
    COMP > AMP + CAB > MOD -+-> DELAY  -+-> out              Routing: Split
                            +-> REVERB -+

Every section has a Type. Off means it does nothing and costs no CPU.

| Section | Types | Settings |
|---|---|---|
| COMP | Studio, Opto, Limiter, Swell | Threshold, Ratio, Attack, Release, Makeup, Mix (parallel compression). Swell: each new note fades in over the Swell time, Reset = how long the signal must stay quiet before the next swell |
| AMP | Clean, Crunch, Lead, Fuzz, Lo-fi, Neural | Gain (Lo-fi: Crush; Neural: Input), Bass, Middle, Treble (+-12 dB), Cabinet (Off, 1x12, 2x12, 4x12, Radio), Level. Neural: Model |
| MOD | Chorus, Ensemble, Flanger, Phaser, Tremolo, Auto-pan, Vibrato, Glitch | Rate or Sync (note value at the tempo), Depth, Color, Mix |
| DELAY | Digital, Tape, Analog, Dual, Reverse, Shimmer | Time or Sync, Feedback, Mix, Mode (Stereo, Ping-pong, Mono), Width, Hi cut, Lo cut, Mod depth and rate, Color. Up to 4 s |
| REVERB | Room, Plate, Hall, Cloud, Shimmer, Bloom | Decay, Pre-delay, Mix, Damping, Lo cut, Mod, Color |

**Color** changes with the type:

- MOD: Chorus and Ensemble = stereo Spread, Flanger and Phaser = Feedback, Tremolo and Auto-pan = Shape (sine to square),
  Vibrato = Drift (random warble, like worn tape), Glitch = Variety.
- DELAY: Digital and Reverse = Diffuse (each repeat gets softer, into a wash), Tape and Analog = Age (more wow, flutter,
  saturation, darker), Dual = R ratio (right side time: 7/8, 3/4, 2/3, 1/2, 3/8, 1/3, 1/4), Shimmer = Octave (how much
  of each repeat goes an octave up).
- REVERB: Room, Plate, Hall and Cloud = Diffuse, Shimmer = Shimmer (octave up inside the tail), Bloom = Bloom (how slowly
  the reverb builds).

**Glitch** cuts the sound into slices (Rate = slices per second, or a note value with Sync). At each slice a dice roll
(Chance) can replace it with the slice before: repeated, reversed, an octave up, slowed to a stop or dropped. Variety
opens up more kinds of event. The MOD page shows each event as it happens.

## Switching without clicks

Changing a type, turning a section on or off, changing the cabinet, the delay mode or the routing: the section fades
out, changes over while silent and fades back in (COMP and AMP 10 ms, MOD 25 ms, DELAY 30 ms, REVERB 80 ms, routing
30 ms). Turning DELAY or REVERB off only closes its input: the echoes and the tail ring out on their own (TAIL on the
FX page) and the dry sound is back at full level at once. Turn it on again during the tail and it carries on.

## USB input (I/O page)

- **Source**: Auto takes the first USB audio device; with two devices choose USB 1 or USB 2.
- **USB input**: some USB adapters have more than one input on the same card (for example a mic input and a line
  input). Choose Input 1, 2, 3... (only the inputs the card really has are listed; with one input it stays on 1).
  The change fades out and back in, no restart needed. Every card remembers its own input; if the saved one is
  gone, the app takes the first and says so in log.txt.
- When a card is opened, the app switches on its record controls if they are off (some cards start with the line
  input off and at 0% on the Brick, so they send only silence). Other mixer settings are not touched.
- The input opens in the device's own best format (24 or 32 bit if it has it) and rate (48 kHz if it has it,
  otherwise its own rate, converted in the engine).
- STATUS > DEVICE shows which one is open, as "USB n IN m". log.txt has the full details and, 2 s after opening,
  the real input level of each channel.

## PLAY page

The first page (the play sign in the top bar, L1 from I/O). Play the effects with the D-pad while you play your
instrument. The moves never change your preset: when you let go, everything glides back.

- A big oscilloscope of the output, left and right.
- **Hold Up**: cuts the lows (a filter after the whole chain). **Hold Down**: cuts the highs.
  The longer you hold, the further it goes (about 1 second to the end).
- **Hold Left / Right**: plays the effect shown at the top right. **A** chooses it:
  - CMP: less / more compression
  - AMP: less / more gain
  - MOD: slower / faster and deeper
  - DLY: less / more feedback (right goes to the edge of self-oscillation)
  - REV: less mix / bloom (longer tail and more mix)
- **X**: tuner. Note, needle (-50 to +50 cents) and Hz. Left / Right change Ref A (430-450 Hz, 440 to start),
  A mutes the output while you tune. X again goes back.
- **Pedals (MIDI)**: on the PLAY page press B, then an arrow (or X for the tuner), then press or move the pedal.
  A footswitch (127 pressed, 0 let go) works like holding the arrow; an expression pedal sets the move directly,
  like a wah. Pedals work on every page. The Brick and the RG40XXV have one USB-C port: for an audio interface
  and a USB MIDI pedalboard together use a powered USB hub, or an audio interface with a MIDI input.
- **MIDI joystick** (for example the joystick of a small MIDI keyboard): on the PLAY page press B, then A, move the
  joystick left and right, then up and down. Each axis needs one CC with the centre at 64 (pitch bend works too).
  The sound follows the joystick; at the centre nothing moves. While learning, the screen shows what arrives.
- Arrow-key pedals (page turners) should work too: they work like the D-pad.

## FX page (routing)

- **Routing**: Serial (delay into reverb) or Split (delay and reverb side by side, both fed by the same signal).
- **Balance** (Split): more delay or more reverb.
- **Spread** (Split): delay to the left, reverb to the right. At 100% they are fully apart.
- **Width**: stereo width of the whole output, 0% mono, 100% as is, 200% extra wide.
- **Freeze**: delay and reverb hold what they have, for ever, and new sound goes over them dry.
- **Tempo**: for synced delay and modulation (or follows MIDI clock).

## Controls

| Button | Action |
|---|---|
| Up / Down | choose a setting |
| Left / Right | change it (hold Y for fine steps) |
| A | step through a setting with options |
| X | on / bypass (with Trails the tails keep ringing); tuner on the PLAY page |
| tap SELECT | FREEZE on / off |
| hold SELECT | show the controls |
| tap Y | tap tempo |
| B | MIDI learn on the selected setting (PLAY page: B, then an arrow or X) |
| L1 / R1 | page |
| L2 / R2 | preset |
| START | save the preset to a user slot (16-127) |
| SELECT + START | quit |
| volume buttons | output volume |

Keyboard (desktop test): arrows, Z/Enter = A, X/Esc = B, Space = bypass, F = freeze, T = tap, [ ] = page, , . = preset,
Tab = help, Ctrl+S save as, Ctrl+Q quit.

## Presets

128 slots, numbered 0-127 like MIDI program change. 0-15 are the factory presets and never change. 16-127 are yours: empty slots are INIT (all effects off).
Change any preset as you like: the changes stay until you save. P16* (with a star) = changed, not saved.
START (or SET > Save as) saves to a slot from 16 to 127, with a name. L2 / R2 on a changed preset asks first:
save, don't save or cancel. SET > Clear slot puts a user slot back to INIT (asks twice).
Your presets are in user_presets.json, so an update never overwrites them.
MIDI program change 0-127 picks preset 0-127 (at once, no question). A MIDI CC can move any setting (MIDI learn
works on the effect pages; Freeze included).

0 Sarta Cloud, 1 Shimmer Sky, 2 Tape Dreams, 3 Swell Hall, 4 Reverse Rain, 5 Bloom Pad, 6 Glitch Garden,
7 Dual Echoes, 8 Slow Jet, 9 Tremolo Waves, 10 Lo-fi Radio, 11 Crunch Space, 12 Octave Climb, 13 Phase Drift,
14 Split World, 15 Clean Room.

## Neural amp (new in 1.4.0)

AMP type **Neural** plays an amp model made with Neural Amp Modeler (NAM, `.nam` files) or AIDA-X (`.json` files).
You can find NAM models on TONE3000 (tone3000.com). They are made by many people and each one has its own licence,
so the app includes only four models you are free to share (see `models/LICENCES.txt`): download the ones you like
and copy them into `brickambientfx/models/`.

If you tried the 1.4 beta, its models are in `brickambientfx14/models/`: move them to `brickambientfx/models/`. Then you
can delete `brickambientfx14` and `BrickAmbientFX 1.4 beta.sh`.

- AMP page > Type: Neural. Model: left / right picks a file from the models folder. A shows the model's size and CPU.
- Input: how hard you hit the model (-18 to +18 dB, 0 dB = as the model was made). Bass, Middle, Treble, Cabinet and
  Level work after the model, as on the other amp types. The model is mono: left and right are mixed before it.
- The Brick's CPU is small. When it loads a model the app measures what it costs and refuses it above 45% of the CPU.
  - **NAM A2**: works. A2 files hold a big (Full) and a small (Lite) model: the Brick plays the Lite one.
  - **NAM Nano**: works. **Feather**: often works, may click next to heavy effects. **Lite / Standard**: too heavy.
  - **AIDA-X**: all sizes up to LSTM-20 work and are very light.
  - Only 48 kHz models.
- For tests the limits can be changed in `settings.json`: `"nx_max_cost"` (refuse above, default 45) and
  `"nx_warn_cost"` (warning above, default 30), in % of one core.
- Every model plays at about the same level (-18 dB, like the NAM plugin). NAM files usually say how loud they are;
  for files that don't (and for AIDA-X files) the app measures the level when it loads the model. A shows it:
  LEVEL +11DB AUTO means measured, without AUTO it comes from the file.
- The preset keeps the model's file name. If the file is not in the folder, the amp plays the dry sound and shows
  NOT FOUND.

## Engine

Native C (`native/bafx.c`), 48 kHz, 128-frame blocks, its own real-time threads. Python (`brickambientfx.py`) only draws
the screen and handles buttons, MIDI and presets. Build the libraries with `native/build.sh` (zig).
The neural amp is in a separate library, `native/libnamx_*.so` (`native/namx/`, build with `native/namx/build_namx.sh`):
NeuralAmpModelerCore (MIT, with Eigen, MPL-2.0, and nlohmann/json, MIT) and RTNeural (BSD-3, with xsimd, BSD-3),
loaded by the engine through a function pointer.

On a PC (Linux) the app plays a built-in test sound through the chain: `python3 brickambientfx.py`.

Licence: GPL-3.0-or-later (see LICENSE). Made by Alessandro Pietrosanti, part of BrickWorld (brickworldhub.com).
Bundled NumPy (vendor_numpy.zip) is under its own BSD licence (inside the zip).

TrimUI, Brick, Anbernic and RG40XXV are trademarks of their owners. BrickWorld is not affiliated with TrimUI or Anbernic.

## Consoles
The app finds the console by itself and loads its buttons from devices/<console>.json
(brick.json: TrimUI Brick, 1024x768; rg40xxv.json: Anbernic RG40XXV, 640x480).
To use your own button numbers, add "joy_buttons" to controls.json: it wins over devices/.
The "debug input" launcher shows the number of every button you press.
