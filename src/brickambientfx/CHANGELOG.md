# BrickAmbientFX (Sarta Edition) - changes

## 1.4.0 - 2026-12-02
- Same as 1.4.0 beta 4 (tested on the TrimUI Brick), now in the normal brickambientfx folder.
- New AMP type **Neural**: plays amp models made with Neural Amp Modeler (.nam) or AIDA-X (.json), for example the
  thousands on tone3000.com. Copy them into brickambientfx/models, then AMP page > Type: Neural, Model: left / right.
- Input (-18 to +18 dB) sets how hard you hit the model. Bass, Middle, Treble, Cabinet and Level work after it.
- When it loads a model the app measures what it costs and refuses it if it is too heavy for the console (above 45%
  of one core). On the TrimUI Brick: NAM A2 (it plays the small Lite model inside the file), NAM Nano and AIDA-X work
  well; Feather works but is heavy; Lite and Standard are too heavy.
- Every model plays at about the same level: from the file's loudness, or measured at load when the file has none.
- A on the Model row shows the model's type, size, CPU and level.
- Changing model while you play has no click: the old model plays until the new one is ready, then they crossfade.
- 4 free models included (NAM A2 example, 3 AIDA-X Egnater Tweaker 40 by deer ink studios), see models/LICENCES.txt.
- Your 1.3 presets sound the same.

## 1.4.0 beta 1-4 - 2026-11-30 / 12-01 (test versions, folder brickambientfx14)
- Neural amp (see 1.4.0). Beta 2: fair CPU measure. Beta 3: limit back to 45%. Beta 4: same level for every model,
  settings and presets copied from the stable app.

## 1.3.0 - 2026-12-01
- Same as 1.3.0 beta 1 (tested on the TrimUI Brick: PLAY page, release without clicks, keyboard joystick, tuner).
- New **PLAY page**, the first page (L1 / R1). Play the effects live with the arrows:
  - Up / down: a filter after the whole chain (down = low-pass, up = high-pass).
  - Left / right: moves the effect you choose with A (CMP, AMP, MOD, DLY or REV), for example more or less
    delay feedback, or a longer reverb.
  - Hold an arrow: the move goes to the end in about 1 second. Let go: back to the preset in 0.35 seconds.
    The preset never changes.
  - A stereo scope shows the sound (left on top, right below).
- **Tuner** on the PLAY page (X): for guitar, bass or synth. Note, cents, IN TUNE, Ref A 430-450 Hz (left / right).
  A mutes the sound while you tune. X again goes back.
- **MIDI pedals:** B, then an arrow or X, then press the pedal: it now does that move (or opens the tuner).
  A footswitch works like holding the arrow; an expression pedal follows your foot.
- **Keyboard joystick** (for example Akai MPK mini): B, then A, move the joystick left / right, then up / down.
  The joystick then moves the filter and the effect. Pitch bend works too.
- The moves are made in the audio engine, so letting go of an arrow is smooth (no click), also while the screen
  draws the scope.
- MIDI learn shows what arrives ("GOT CC2 = 70...") or NO MIDI DEVICE FOUND. log.txt lists the MIDI devices.
- L2 / R2 change preset on every page, also on PLAY. The page tabs are a bit narrower to make room for PLAY.

## 1.3.0 beta 1 - 2026-11-29 / 30 (test version)
- PLAY page, tuner, MIDI pedals and keyboard joystick (see 1.3.0).

## 1.2.0 - 2026-11-28
- Presets you can keep (tested as 1.2.0 beta 1 and beta 2). 128 presets, numbered 0-127 like MIDI program change.
  0-15 are the factory presets and are never overwritten. 16-127 are your slots: they start as INIT (all effects off).
- Change any preset as you like: the changes stay until you save them. P16* (with a star) = changed, not saved.
- START (or SET > Save as): choose a slot from 16 to 127, give it a name, save. Saving on a different slot that
  already has a preset asks before it overwrites it.
- Changing preset with L2/R2 when the preset has changes asks: save first, don't save, or cancel.
  MIDI program change changes at once (no question while you play).
- SET > Clear slot: puts a user slot back to INIT (asks twice). SET > Reset is gone (factory presets stay as they are).
- Your saved presets are in brickambientfx/user_presets.json, so an update never overwrites them.
- From 1.1 or older: presets you had changed are copied to slots 16 and up, with their names
  (the old presets.json is kept as presets_old.json).
- Bypass (X) and freeze don't count as changes.

## 1.2.0 beta 2 - 2026-11-28 (test version)
- Presets are numbered 0-127, the same as MIDI program change. Factory presets: 0-15. Your slots: 16-127.
  Presets saved with beta 1 keep their place (beta 1 counted from 1: they move down by one number).

## 1.2.0 beta 1 - 2026-11-28 (test version)
- Presets you can keep: 128 slots. 0-15 are the factory presets and are never overwritten.
  16-127 are your slots: they start as INIT (all effects off).
- Change any preset as you like: the changes stay until you save them. P16* (with a star) = changed, not saved.
- START (or SET > Save as): choose a slot from 16 to 127, give it a name, save. Saving on a slot that
  already has a preset asks before it overwrites it.
- Changing preset with L2/R2 when the preset has changes asks: save first, don't save, or cancel.
  MIDI program change changes at once (no question while you play).
- SET > Clear slot: puts a user slot back to INIT (asks twice). SET > Reset is gone (factory presets stay as they are).
- MIDI program change 0-127 = presets 0-127.
- Your saved presets are in brickambientfx/user_presets.json, so an update never overwrites them.
- From 1.1 or older: presets you had changed are copied to slots 16 and up, with their names
  (the old presets.json is kept as presets_old.json).
- Bypass (X) and freeze don't count as changes.

## 1.1.0 - 2026-11-28
- Same as 1.1.0 beta 1 (tested on the Brick and the RG40XXV), plus: on test versions the SET page also shows BETA,
  and the Brick is also found by its joystick name.

## 1.1.0 beta 1 - 2026-11-26 (test version)
- Now also runs on the Anbernic RG40XXV (KNULLI). The app finds the console by itself (device tree model,
  then the joystick name) and loads its buttons from brickambientfx/devices/<console>.json.
- Screen: drawn at the console's own size. 640x480: 2 px per LCD dot, scaled to fill the screen. The Brick
  stays exactly as before (1024x768, 4 px per dot).
- controls.json no longer holds the button map. If you add "joy_buttons" to it, your map still wins.
- log.txt: console found, screen size, dot size.

## 1.0.2 - 2026-11-18
- USB cards with the record input switched off (for example a line input that starts [off] at 0% on the Brick):
  when a card is opened, its capture switches are turned on and capture volumes left at 0% are set to 0 dB.
  The full mixer and every change are written to log.txt. Other controls are not touched.
- The input opens in the device's own best format (S24_3LE, S32_LE, S24_LE, then S16_LE) and rate (48000 if it
  has it, otherwise its own, converted in the engine).
- Every USB card remembers its own input (Input 1, 2...).
- log.txt: record devices of every card at start; format, channels, rate, period and buffer at each open; the real
  level of each channel 2 s later (or "silent (all 0)").
- Status shows "USB n IN m".

## 1.0.1 - 2026-11-18
- New setting I/O > USB input: choose the input of the USB card (Input 1, 2...) when an adapter has more than one
  (for example mic in and line in). Only the inputs the card has are listed. Saved with the card; if it is gone at
  the next start, back to Input 1 (written to log.txt). The change fades out and in, no restart.
- STATUS > DEVICE shows "USB n · IN m" (no device names on screen).
- log.txt: card, device opened, format, channels, rate, period and buffer (app side and hardware).

## 1.0.0 - 2026-11-15 (first stable release)
- Input named "USB" everywhere: any class-compliant USB audio device works (a USB synth or an audio interface).
  The real device name is shown on the I/O page, STATUS > CARD.
- Everything from the 0.1 test versions below.

## 0.1.3
- No clicks when you change a type, turn a section on or off, change the cabinet, the delay mode or the routing.
- Delay and reverb switched off ring out on their own (TAIL on the FX page).

## 0.1.2
- Glitch: no more clicks going in and out of an event.

## 0.1.1
- Long reverbs no longer distort; all reverb types at about the same level.

## 0.1
- First version: COMP > AMP + CAB > MOD > DELAY > REVERB, Serial or Split routing, stereo width,
  FREEZE, 16 presets, MIDI learn, MIDI clock, program change.
