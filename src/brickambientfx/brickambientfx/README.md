# BrickAmbientFX v1.10.0 - Sarta Edition

An ambient stereo multi-effect for the TrimUI Brick and the Anbernic RG40XXV (KNULLI). It is built on BrickFX 0.2.2 and takes its idea
from the Zoom Neurig: compressor, amp and cabinet, modulation, delay and reverb, serial or split routing, stereo out
and presets. For ambient music the delay, reverb and modulation go much further than in BrickFX.

    USB audio device (synth, audio interface...) --USB--> Brick --headphone jack--> audio interface

Same screen, same buttons and same audio engine (USB input, drift resampler, low latency output) as BrickFX.

## The chain

    FILTER > COMP > AMP + CAB > EQ > MOD > DELAY > REVERB > TAPE             Routing: Serial
    FILTER > COMP > AMP + CAB > EQ > MOD -+-> DELAY  -+-> TAPE > out          Routing: Split
                                          +-> REVERB -+

This is the usual order. Since 1.7.0 you can put the blocks in any order (FX page > Order, see below). The FILTER
(1.9.0) is first by default, so it hears your playing before the compressor evens it out. The TAPE (1.10.0) is last,
as if the whole sound went onto tape.

The tabs in the top bar: play sign (PLAY), FX, CMP, AMP, EQ, FLT, MOD, DLY, REV, TAPE, SET. SET has two pages: 1/2 is
the input and output (it was the I/O tab before 1.9.0), 2/2 the presets, MIDI, display and Quit. Press R1 again on
SET to go from 1/2 to 2/2. SET 2/2 > Quit closes the app: press A, then A again (1.10.1).

Every section has a Type. Off means it does nothing and costs no CPU.

| Section | Types | Settings |
|---|---|---|
| COMP | Studio, Opto, Limiter, Swell | Threshold, Ratio, Attack, Release, Makeup, Mix (parallel compression). Swell: each new note fades in over the Swell time, Reset = how long the signal must stay quiet before the next swell |
| AMP | Clean, Crunch, Lead, Fuzz, Lo-fi, Neural | Gain (Lo-fi: Crush; Neural: Input), Bass, Middle, Treble (+-12 dB), Cabinet (Off, 1x12, 2x12, 4x12, Radio, IR), Level. Neural: Model. Cabinet IR: IR file |
| EQ | On | Low cut, Low (shelf) and its frequency, Low mid and High mid (peaks) and their frequencies, High (shelf) and its frequency, High cut, Mid width. All gains +-15 dB |
| FILTER | Envelope | Threshold, Attack, Release, Mode (Low-pass, High-pass), Closed at, Range, Resonance, Mix (see below) |
| MOD | Chorus, Ensemble, Flanger, Phaser, Tremolo, Auto-pan, Vibrato, Glitch | Rate or Sync (note value at the tempo), Depth, Color, Mix; Glitch also Events and Trigger |
| DELAY | Digital, Tape, Analog, Dual, Reverse, Shimmer | Time or Sync, Feedback, Mix, Mode (Stereo, Ping-pong, Mono), Width, Hi cut, Lo cut, Mod depth and rate (A on Mod rate: sync to the tempo), Color. Up to 4 s |
| REVERB | Room, Plate, Hall, Cloud, Shimmer, Bloom | Decay, Pre-delay, Mix, Damping, Lo cut, Mod, Color. Shimmer: Interval |
| TAPE | Studio, Cassette, Worn | Speed, Drive, Wow, Flutter, Age, Hiss, Dropouts, Mix (see below) |

**Color** changes with the type:

- MOD: Chorus and Ensemble = stereo Spread, Flanger and Phaser = Feedback, Tremolo and Auto-pan = Shape (sine to square),
  Vibrato = Drift (random warble, like worn tape), Glitch = Intensity (how hard the new events hit).
- DELAY: Digital and Reverse = Diffuse (each repeat gets softer, into a wash), Tape and Analog = Age (more wow, flutter,
  saturation, darker), Dual = R ratio (right side time: 7/8, 3/4, 2/3, 1/2, 3/8, 1/3, 1/4), Shimmer = Octave (how much
  of each repeat goes an octave up).
- REVERB: Room, Plate, Hall and Cloud = Diffuse, Shimmer = Shimmer (octave up inside the tail), Bloom = Bloom (how slowly
  the reverb builds).

**Glitch** cuts the sound into slices (Rate = slices per second, or a note value with Sync). At each slice a dice roll
(Chance) can replace it with an event. You choose which events can play: MOD page > Events, press A, then switch the
blocks on and off (A on / off, Y all / none, B done). The glitch picks at random among the ones that are on:

| Event | What it does |
|---|---|
| Repeat | repeats the slice before (stutter) |
| Reverse | plays it backwards |
| Octave | one octave up |
| Stop | slows down to a stop, like tape |
| Drop | silence |
| Shuffle | an older slice, up to 2.7 s back (sometimes backwards) |
| Ratchet up | repeats that get faster and faster |
| Ratchet down | repeats that get slower |
| Packet loss | bits go missing or repeat, like a bad stream |
| Crush | lower sample rate and bits, jumping around |
| Comb | a metallic ring on a note |
| Mosaic | 2 to 4 tiny loops of the sound before, spread left and right (some backwards, some an octave up) |
| Grain scatter | short grains from the last second, all over the stereo field, with the pitch slowly wandering |
| Bit flip | the low bits of the sound go bad: digital grit |
| FFT freeze | holds the sound of that moment as a shimmering pad, for the whole slice |
| FFT blur | smears the sound into a soft wash (in time and across frequencies) |

Intensity sets how hard the new events hit (how far Shuffle goes back, how fast the Ratchet gets, how many packets
are lost, how rough the Crush is, how long the Comb rings, how many Mosaic loops and grains, how far the grain
pitch wanders, how many bits go bad, how much the FFT freeze shimmers, how soft the FFT blur gets). FFT freeze and
FFT blur need a slice of about 100 ms or more to be heard well: they fade in over about 40 ms. Trigger: Clock (on the slices), Attack (when you play
a note: the event starts just after the attack, so the attack itself gets stuttered) or Both. The MOD page shows the
chain of events that are on and lights the one playing. Presets from before 1.5 keep their old set of events.

## FILTER: envelope filter (FLT tab, new in 1.9.0)

A filter that follows how hard you play. Play louder and it opens, play softer and it closes; under the Threshold
it stays closed. It is not a wah: the resonance is kept low on purpose, so the sound breathes and gets brighter or
darker, it does not quack.

| Setting | What it does |
|---|---|
| Threshold | the level where the filter starts to open. It is fully open about 24 dB above it |
| Attack | how fast it opens when you play louder |
| Release | how fast it closes again when the sound gets quieter (long = a slow fade to dark) |
| Mode | Low-pass: closed = dark, opens upwards. High-pass: closed = thin, opens downwards and lets the lows in |
| Closed at | where the filter sits when it is closed |
| Range | how far it opens, up to 7 octaves |
| Resonance | a small lift at the cutoff (gentle even at 100%) |
| Mix | filtered and dry sound |

The FLT page shows the filter curve where it is now, how open it is, and the input level next to the Threshold
mark (T). It sits first in the chain, so it reacts to how you play. Move it (FX page > Order) after the AMP for a
filter on the distorted sound, or after the DELAY for echoes that get darker as they fade.

## TAPE (TAPE tab, new in 1.10.0)

What a tape machine does to a sound, and you can push it far, so it works as an effect too (a slow, wobbly
vibrato with Wow, a warble with Flutter, a dull old cassette with Age and Dropouts). It is off by default.

| Type | What it is |
|---|---|
| Studio | open reel, fast tape: clean and warm, a little wow |
| Cassette | more wow and flutter, softer top end, more hiss |
| Worn | a tired old cassette: the speed drifts, the top end is gone, dropouts come more often |

| Setting | What it does |
|---|---|
| Speed | tape speed, x0.25 to x2 of the machine's own (Studio 15 ips, Cassette 1 7/8 ips), and the pitch goes with it, like playing a tape faster or slower: x2 = an octave up, x0.5 = an octave down, x0.25 = two octaves down (the row shows the semitones). Left / right moves one semitone, so it
always comes back to exactly x1.00; hold Y for steps of 10 cents (1.10.1). A MIDI knob still moves it smoothly. A change slides over about 80 ms, like a motor. Faster also means more top end, less hiss and faster wow and flutter; slower is darker, with more hiss and a slow, lazy wow. At x1 the pitch shifter is out of the way |
| Drive | how hot it goes onto the tape. Quiet sounds stay clean, loud ones round off and get squeezed. A sound at -12 dB keeps its level |
| Wow | slow speed changes, so the pitch goes up and down slowly. At 100% about half a semitone (more on Worn, with its drift) |
| Flutter | fast speed changes: a warble |
| Age | an older tape: less top end, more drift, more head bump, more dropouts |
| Hiss | tape noise; 0 = none |
| Dropouts | now and then the level dips and goes dull for a moment |
| Mix | tape and dry sound. Below 100% the two play together, and as the tape is a little behind (10 ms) it sounds like a chorus |

The page shows the machine: open reels for Studio, a cassette for Cassette and Worn, with the speed at the top. The
reels turn with the speed of the tape (Speed and wow included), the tape shakes with the flutter, "DROP" shows a dropout, the dots are the hiss, and the VU
meter shows how hot it goes onto the tape (SAT = saturating).

Tip: move the TAPE (FX > Order) before the DELAY and the echoes go through the tape too, or first in the chain for a
tape that only colours your playing.

## Switching without clicks

Changing a type, turning a section on or off, changing the cabinet, the delay mode or the routing: the section fades
out, changes over while silent and fades back in (COMP, AMP and EQ 20 ms, MOD 25 ms, routing 30 ms, chain order
10 ms each way). When you move a block in the chain, the sound going into each block that gets a new input fades
too, so no echo or reverb line gets a jump in it, and a block that is off can move with no fade at all (1.10.1). Turning DELAY or REVERB off only closes its input: the echoes and the tail ring out on their own (TAIL on the
FX page) and the dry sound is back at full level at once. Turn it on again during the tail and it carries on.

Since 1.8.0 a new DELAY or REVERB type (or delay mode) starts at once, while the old one's echoes and tail ring out
next to it (spillover). Change again while the old tail still rings and that tail fades out in 20 ms to make room.

## USB input (SET page 1/2)

- **Source**: Auto takes the first USB audio device; with two devices choose USB 1 or USB 2.
- **USB input**: some USB adapters have more than one input on the same card (for example a mic input and a line
  input). Choose Input 1, 2, 3... (only the inputs the card really has are listed; with one input it stays on 1).
  The change fades out and back in, no restart needed. Every card remembers its own input; if the saved one is
  gone, the app takes the first and says so in log.txt.
- When a card is opened, the app switches on its record controls if they are off (some cards start with the line
  input off and at 0% on the Brick, so they send only silence). Other mixer settings are not touched.
- The input opens in the device's own best format (24 or 32 bit if it has it) and rate (48 kHz if it has it,
  otherwise its own rate, converted in the engine).
- **Connect the sound card after the console is on.** With some USB sound cards plugged in at power-on, the console
  can freeze when the app starts (a KNULLI issue, not the app). Plug the card in once you are in the menu, or with the
  app already open: it is found on its own.
- STATUS > DEVICE shows which one is open, as "USB n IN m". log.txt has the full details and, 2 s after opening,
  the real input level of each channel.

## PLAY page

The first page (the play sign in the top bar, L1 from FX). Play the effects with the D-pad while you play your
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
- **Analog stick** (RG40XXV, 1.8.0): on the PLAY page the stick plays the moves directly, like an XY pad: the
  further you push, the further it goes, and it springs back with the stick. On the other pages it works as arrows.

## FX page (routing)

- **Order** (1.7.0): A opens the chain. Left / right moves along it, A picks a block up, left / right carries it,
  A puts it down. Y goes back to the usual order, B done. The row shows the order as letters (F filter, C comp,
  A amp, E EQ, M mod, D delay, R reverb, T tape). Some ideas: MOD after REVERB (a chorus on the whole tail), EQ first (shape the sound
  before the amp), REVERB before DELAY (echoes of a reverb). In Split, delay and reverb play side by side where the
  first of them is.
- **Routing**: Serial (delay into reverb), Split (delay and reverb side by side, both fed by the same signal) or
  Split L/R (1.7.0: the left input goes into the delay, the right input into the reverb; for two instruments on
  one stereo audio interface. A Neural amp before them mixes left and right, so put it after them or use another
  amp type).
- **Balance** (Split and Split L/R): more delay or more reverb.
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
| L1 / R1 | page (R1 on SET 1/2 goes on to 2/2) |
| L2 / R2 | preset |
| START | save the preset to a user slot (16-127) |
| SELECT + START | quit (or SET 2/2 > Quit, A twice) |
| volume buttons | output volume |

Keyboard (desktop test): arrows, Z/Enter = A, X/Esc = B, Space = bypass, F = freeze, T = tap, [ ] = page, , . = preset,
Tab = help, Ctrl+S save as, Ctrl+Q quit.

## Presets

128 slots, numbered 0-127 like MIDI program change. 0-15 are the factory presets and never change. 16-127 are yours: empty slots are INIT (all effects off).
Change any preset as you like: the changes stay until you save. P16* (with a star) = changed, not saved.
SET > Preset: left / right steps, A opens the list of all presets to jump straight to one (1.7.0).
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
so the app does not include any: download the ones you like and copy them into `brickambientfx/models/`.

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

## EQ (new in 1.7.0)

The EQ page (between AMP and MOD in the top bar). Type On / Off, then:

- Low cut (Off, 20 Hz to 1 kHz) and High cut (Off, 20 kHz down to 1 kHz): gentle 12 dB per octave filters.
- Low and High: shelves, +-15 dB, with their frequencies (30-600 Hz and 1.5-16 kHz).
- Low mid and High mid: peaks, +-15 dB, with their frequencies (100 Hz-3 kHz and 500 Hz-10 kHz). Mid width sets how
  wide both peaks are (Q 0.3 wide to 4 narrow).
- The graph shows the curve, and where the EQ sits in the chain.

## Delay and reverb extras (new in 1.8.0)

- Spillover on type change: see "Switching without clicks".
- DLY > Mod rate: A syncs the delay's modulation to the tempo (one cycle per note value, 1/4 to start); left / right
  then pick the note value (right = faster). A again = free rate in Hz.
- REV > Interval (Shimmer reverb only): how far the shimmer climbs: octave up (as before), fifth up, fourth up,
  octave + fifth, two octaves, octave down or fourth down.

## Cabinet IR (new in 1.6.0)

Cabinet **IR** plays a speaker cabinet from an impulse response file (`.wav`). It works with every amp type, and it is
the usual partner of a NAM model of an amp head.

- Copy `.wav` IR files into `brickambientfx/irs/`. Any sample rate, mono or stereo (mixed to mono), 16, 24 or 32 bit
  or float. Many free IR packs can be found online: use files you are allowed to use.
- The app comes with three IRs of its own (BrickWorld 1x12 Open, 2x12 Warm, 4x12 Closed), made from filters, free.
- AMP page > Cabinet: IR. The IR row appears below it: left / right picks a file. A shows its length and rate.
- The first 85 ms of the file are used (plenty for a cabinet; long room or reverb IRs get cut). The level is set for
  you, so loud and quiet files play at about the same level. The graph shows the IR's sound with the tone controls.
- The IR adds 2.7 ms of delay (one audio block) and some CPU (about 2-3% on the Brick).
- The preset keeps the IR's file name. If the file is not in the folder, the amp plays without a cabinet and shows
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
