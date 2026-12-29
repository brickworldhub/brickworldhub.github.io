# BrickElements 0.4.0 beta 1

Put your sound under water. Or set it on fire.

BrickElements is a live effect for the TrimUI Brick (KNULLI). You play a synth, a guitar or anything else into
the Brick over USB, and four elements change the sound: water, fire, air and earth. They react to how hard you
play: the waves calm down when you stop, the fire gets hot and cools slowly, the earth gives back what you played.

This is a beta: tell us what you find at info@brickworldhub.com. MIDI learn and program change are tested on the
computer, not yet with many controllers.

## What you need
- A TrimUI Brick with KNULLI (it can run on other KNULLI consoles too, like the Anbernic RG40XXV: not tested there yet).
- A USB audio device: a synth with USB audio, or an audio interface with your instrument in it.
- Headphones, a mixer or an audio interface on the Brick's headphone jack.

Plug the USB device in after the Brick has started, not before.

## Playing
- **Y water, X air, A fire, B earth.** Press once: the element is on and the D-pad is its own. Press twice, quick: off.
  Two at a time at most. An element always starts from 0.
- **UP / DOWN**: its level. Twice quick = 100% or 0.
- **LEFT / RIGHT**: with two elements on, the border moves that way. That is the mix.
- **START**: calm. START again brings the mix back. Hold START for a second to save the sound.
- **SELECT**: freezes the reverb. Hold it to see the controls.
- **L1 / R1** page, **L2 / R2** preset, **SELECT + START** quit.

Two elements never go over 100% together. Near 50 / 50 they turn into something new:

| | Fire | Air | Earth |
|---|---|---|---|
| **Water** | Steam | Fog | Mud |
| **Fire** | | Wildfire | Lava |
| **Air** | | | Dust |

## The pages
- **PLAY**: how much of each element.
- **WATER, FIRE, AIR, EARTH**: what kind. PLAYING NOW shows how much of each setting you really hear.
  - Water: Depth (darker), Current (the pitch moves with the waves), Drops (attacks become tuned drops).
  - Fire: Heat, Flame (level and tone flicker), Sparks, Ash (a dark tail that crumbles).
  - Air: Wind (gusts move the sound), Height (no lows, and the tail climbs).
  - Earth: Matter (stone, wood, metal, clay), Weight (an octave below), Landslide (attacks break and fall),
    Layers (what you played comes back later).
- **SPACE**: the reverb.
- **SET**: input, level, latency, clear a preset, screen colour.
- **MIDI**: choose a row, press A, move a control. The buttons of the PLAY page, plus LEVEL and MIX for knobs and
  expression pedals. B clears a row. Prog change On / Off.

## Presets
0-15 come with the app. 16-127 are yours, and they match MIDI program change 0-127. A star means the preset was
changed. If you go to another one without saving, your sound waits next to it as LAST.
Your presets are in `brickelements/user_presets.json`: keep a copy.

## Building
The audio engine is C: `native/belem.c` (BrickAmbientFX's engine with the elements in front), `native/elements.h` and
`native/states.h`. `native/build.sh` builds it with zig. The app is `brickelements.py` (Python, Pygame, NumPy).

GPL-3.0-or-later. Copyright (C) 2026 Alessandro Pietrosanti (BrickWorld, brickworldhub.com).
TrimUI, Brick, Anbernic and RG40XXV are trademarks of their owners. BrickWorld is not affiliated with them.
