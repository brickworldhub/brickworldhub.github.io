# BrickCompanion 0.5.0 beta 1 - TrimUI Brick and Anbernic RG40XXV

A mono sound source for analog synths, on the TrimUI Brick and the Anbernic RG40XXV (KNULLI). The console doesn't play on its own: you patch it into your synth.

```
console headphone jack --mono 3.5 mm cable--> synth external audio input (or mod input)
```

The sound goes out on the **left channel only** (the tip of a mono cable). The right channel stays silent. For listening on headphones, set SET > Output to Left+right.

## Pages

- **MAIN**: the common settings.
  - Target: OSC (the oscillators go into the synth's external audio input) or MOD (one tuned oscillator for the synth's mod input). L2/R2 switch it from any page.
  - Pitch: Notes (MIDI or the console's buttons) or Fixed (always on, at Fixed note: works with no MIDI).
  - Glide. After note: Hold (keeps playing the last note, the synth's envelope does the rest) or Stop.
  - Level (output level for OSC and MOD), Fine.
- **OSC**: three oscillators, like a classic 3-VCO mono synth. This is the sound when Target = OSC (for a plain sub, use OSC 1 alone).
  - Each oscillator: Range (Lo, 32', 16', 8', 4', 2'), Wave, Mix (Off-100%). OSC 2 and OSC 3 also have Freq (-7 to +7 semitones, fine steps).
  - Waves: OSC 1-2 triangle, shark (tri-saw), rev saw, square, wide pulse, narrow pulse, sine; OSC 3 triangle, rev saw, saw, square, wide, narrow, sine.
  - Osc3 keyb Off: OSC 3 stops following the notes (a drone, or a slow wave in Lo).
  - The three are mixed with a soft saturation when pushed.
- **MOD**: the oscillator for the synth's mod input (Target = MOD). Follow the note with a Ratio (1:4 to 7:1) and Fine, or a Fixed Hz. Sine, triangle or square.
- **ARP**: arpeggiator, works with OSC and MOD. Play one key on the synth's keyboard and the console plays an arpeggio into the synth (the notes come in through the synth's MIDI THRU).
  - Arp On/Off. Notes: Held keys (the keys you hold) or a chord built on the last key (Major, Minor, Dom 7, Min 7, Maj 7, Sus 2, Sus 4, Dim, Aug, Power 5th, Root only, Custom).
  - Custom: press A to pick your own notes on a one-octave keyboard (left/right move, A on/off, B or START done).
  - Mode: Up, Down, Up-Down, Down-Up, Random, As played. Octaves 1-4.
  - Rate: 1/2, 1/2T, 1/4., 1/4, 1/4T, 1/8., 1/8, 1/8T, 1/16., 1/16, 1/16T, 1/32, 1/32T.
  - Gate (note length), Swing (50-75%), Latch (keeps playing after you let go; a new chord replaces it), Tempo 40-300 BPM, Clock Internal or MIDI (follows MIDI clock, restarts on MIDI Start), Key sync (a new chord starts from the first note).
  - With Pitch = Fixed and a chord, the arp runs on its own, with no MIDI.
- **SET**: output (left only / left+right), master tune, MIDI bend range, latency, display colour, reset the sound.

The oscilloscope shows the real signal that leaves the console.

## Play mode (no MIDI needed)

Press **X**. The D-pad and A B X Y play 8 notes of a scale. L1/R1 octave, L2/R2 scale (minor, major, pentatonic, chromatic). START or SELECT exits.

## Controls

| | |
|---|---|
| Up / down | select |
| Left / right | change value |
| A | step a setting |
| B | back to default |
| X | play mode |
| Y | A-440 reference tone (tune your synth to it) |
| L1 / R1 | page |
| L2 / R2 | target OSC / MOD |
| START | save (it also saves by itself) |
| SELECT + START | quit |
| Hold SELECT | controls on screen |

## MIDI

Any USB MIDI device the console sees, any channel. Last-note priority, like a mono synth. Pitch bend works (SET > Bend range).

## Consoles

One zip works on both consoles. The app finds the console by itself and uses its screen and buttons (files in `brickcompanion/devices/`).

- **TrimUI Brick**: 1024x768 screen, everything as before.
- **Anbernic RG40XXV**: 640x480 screen (same pages, drawn smaller and scaled to fill the screen). Buttons: D-pad or the stick to move, A B X Y, L1 R1, L2 R2, SELECT, START, volume buttons as on the Brick.
- MIDI: a USB MIDI interface or USB keyboard in the USB-C port. On the RG40XXV the USB-C port is the only port, so the console can't charge while something is plugged in (unless you use a powered hub). Charge it first.
- The console you're on is shown on the SET page (CONSOLE) and on the start screen. If a button does something wrong, start "BrickCompanion (debug input)" once, note the button numbers, and add your own `joy_buttons` in `brickcompanion/controls.json` (yours win over the console file).

## Install

Copy `BrickCompanion.sh`, `BrickCompanion.sh.keys` and the `brickcompanion` folder to `roms/ports` on the SD card. If an older version is there, copy over it (your settings stay). The first start unpacks NumPy (a few seconds). Log: `brickcompanion/log.txt`.

Free software under the GNU GPL v3 (see LICENSE). Alessandro Pietrosanti - BrickWorld (https://brickworldhub.com).

TrimUI, Brick, Anbernic and RG40XXV are trademarks of their owners. BrickWorld is not affiliated with TrimUI or Anbernic.
