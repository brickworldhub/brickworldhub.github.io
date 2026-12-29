#!/usr/bin/env python3
"""
BrickDAW - a notepad for musical ideas on the TrimUI Brick and the Anbernic RG40XXV (KNULLI).

8 tracks on one timeline, a General MIDI library that is always there, played from a MIDI keyboard or
from the console's own buttons. Record on the fly, fix the notes, mix, export WAV / MP3 / MIDI.

The audio path is native C (native/bdaw.c: FluidSynth + sequencer, one real-time ALSA thread).
This file is the screen, the buttons, the song and MIDI. Same look and controls as the other BrickWorld apps.

  pip install pygame numpy
  python3 brickdaw.py        # desktop test

Copyright (C) 2026 Alessandro Pietrosanti - BrickWorld (https://brickworldhub.com)
This program is free software: you can redistribute it and/or modify it under the terms of the
GNU General Public License version 3 (see LICENSE). It comes with ABSOLUTELY NO WARRANTY.
"""
import os, sys, time, json, glob, math, argparse, select, threading, faulthandler, copy, ctypes, shutil, queue
for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_v, "1")


def _fatal(msg):
    """Show a startup error on screen (instead of a black screen), log it, and quit."""
    print("FATAL:", msg, flush=True)
    try:
        import pygame as pg
        pg.display.init()
        pg.font.init()
        scr = pg.display.set_mode((0, 0) if os.path.isdir("/userdata/roms") else (1024, 768),
                                  pg.FULLSCREEN if os.path.isdir("/userdata/roms") else 0)
        scr.fill((30, 10, 2))
        k = max(0.5, scr.get_width() / 1024)              # 640x480 on the RG40XXV
        f = pg.font.Font(None, int(40 * k))
        for i, line in enumerate(["BrickDAW can't start", ""] + [msg[j:j + 60] for j in range(0, len(msg), 60)]
                                 + ["", "Details in brickdaw/log.txt. Closing in 10 s."]):
            scr.blit(f.render(line, True, (255, 138, 36)), (int(60 * k), int((120 + i * 44) * k)))
        pg.display.flip()
        time.sleep(10)
    except Exception:
        pass
    os._exit(1)


try:
    import numpy as np
except ImportError:
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
    try:
        import numpy as np
    except Exception as e:
        _fatal(f"NumPy could not be loaded: {e}")

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import pygame

APP_NAME = "BRICKDAW"
VERSION = "0.1.0"
BETA = "BETA 5"                  # "" for a final release
SR = 48000
BLOCK = 128
SCREEN_W, SCREEN_H = 1024, 768
SWAP_AB = False
ON_DEVICE = os.path.isdir("/userdata/roms")
HERE = os.path.dirname(os.path.abspath(__file__))
DEVICES_DIR = os.path.join(HERE, "devices")
def _read_model():
    for f in ("/proc/device-tree/model", "/sys/firmware/devicetree/base/model"):
        try:
            with open(f) as fh:
                return fh.read().strip("\x00\n ")
        except OSError:
            pass
    return ""


def detect_device():
    """Which console we run on: a profile name from devices/ ("brick", "rg40xxv") or "" for anything else.
    BDAW_DEVICE=<name> forces one (desktop tests). The joystick name is checked again once pygame is up.
    The Brick's model is "sun50iw10" (nothing to match): on a console it is found by exclusion."""
    forced = os.environ.get("BDAW_DEVICE", "").strip().lower()
    if forced:
        return forced
    model = _read_model().lower().replace("-", "").replace(" ", "")
    if "rg40xxv" in model:
        return "rg40xxv"
    if "brick" in model or "trimui" in model:
        return "brick"
    return "brick" if ON_DEVICE else ""


DEVICE = detect_device()
DEVICE_NAME = ""
DEVICE_SCREEN = None             # (w, h) from the device profile
CONFIG_FILE = os.path.join(HERE, "controls.json")
SETTINGS_FILE = os.path.join(HERE, "settings.json")
DATA = os.environ.get("BDAW_DATA", HERE)                 # tests keep their projects elsewhere
PROJECTS_DIR = os.path.join(DATA, "projects")
EXPORTS_DIR = os.path.join(DATA, "exports")
CURRENT_FILE = os.path.join(PROJECTS_DIR, "current.json")
SF3_FILE = os.path.join(HERE, "sounds", "MuseScore_General_Lite.sf3")
SF2_FILE = os.environ.get("BDAW_SF2", os.path.join(HERE, "sounds", "library.sf2"))
BRICK_OUT = "plughw:0,0"
NT, PPQ, BEATS = 8, 480, 4
BAR = PPQ * BEATS
MAX_BARS = 200
NSLOT = 100
POLY = 96


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
def note_name(n): return f"{NOTE_NAMES[n % 12]}{n // 12 - 1}"


NAME_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
NAME_CHARS_P = NAME_CHARS + " "
NAME_MAX = 14
KB_ROWS = [list("ABCDEFGHIJKLM"), list("NOPQRSTUVWXYZ"), list("0123456789-_")]
LATENCY_NAMES = ["Low", "Mid", "Safe"]
LATENCY_FRAMES = [384, 768, 1536]                         # 8 / 16 / 32 ms
FAMILIES = ["PIANO", "CHROM PERC", "ORGAN", "GUITAR", "BASS", "STRINGS", "ENSEMBLE", "BRASS", "REED", "PIPE",
            "SYNTH LEAD", "SYNTH PAD", "SYNTH FX", "ETHNIC", "PERCUSSIVE", "SOUND FX", "DRUM KITS"]
SCALES = [("MAJOR", [0, 2, 4, 5, 7, 9, 11]), ("MINOR", [0, 2, 3, 5, 7, 8, 10]), ("DORIAN", [0, 2, 3, 5, 7, 9, 10]),
          ("PHRYGIAN", [0, 1, 3, 5, 7, 8, 10]), ("LYDIAN", [0, 2, 4, 6, 7, 9, 11]), ("MIXOLYDIAN", [0, 2, 4, 5, 7, 9, 10]),
          ("HARM MINOR", [0, 2, 3, 5, 7, 8, 11]), ("PENTA MAJ", [0, 2, 4, 7, 9]), ("PENTA MIN", [0, 3, 5, 7, 10]),
          ("BLUES", [0, 3, 5, 6, 7, 10]), ("CHROMATIC", list(range(12)))]
QUANTS = [("OFF", 0), ("1/4", 480), ("1/8", 240), ("1/8T", 160), ("1/16", 120), ("1/16T", 80), ("1/32", 60)]
GRIDS = QUANTS[1:]
METROS = ["OFF", "REC ONLY", "ALWAYS"]
VELS = ["NORMAL", "SOFT", "HARD", "FIXED 100"]
PADS = ("left", "up", "right", "down", "y", "x", "a", "b")     # clockwise on both hands: 8 steps of the scale
DRUM_BANKS = [[(42, "CL HH"), (38, "SNARE"), (46, "OP HH"), (36, "KICK"), (39, "CLAP"), (51, "RIDE"), (49, "CRASH"), (45, "TOM")],
              [(44, "PD HH"), (37, "RIM"), (54, "TAMB"), (35, "KICK2"), (70, "SHAKE"), (56, "COWB"), (50, "TOM H"), (41, "TOM L")]]
DRUM3 = {35: "KK2", 36: "KIK", 37: "RIM", 38: "SNR", 39: "CLP", 40: "SN2", 41: "TL", 42: "CHH", 43: "TL2", 44: "PHH", 45: "TM",
         46: "OHH", 47: "TM2", 48: "TH2", 49: "CRS", 50: "TH", 51: "RID", 52: "CHN", 53: "BEL", 54: "TMB", 55: "SPL", 56: "COW",
         57: "CR2", 58: "VIB", 59: "RD2", 60: "BGH", 61: "BGL", 62: "CGM", 63: "CGH", 64: "CGL", 65: "TBH", 66: "TBL", 67: "AGH",
         68: "AGL", 69: "CAB", 70: "MAR", 71: "WH1", 72: "WH2", 73: "GU1", 74: "GU2", 75: "CLV", 76: "WBH", 77: "WBL", 78: "CU1",
         79: "CU2", 80: "TR1", 81: "TR2"}
CHORDS = {(0, 4, 7): "MAJOR", (0, 3, 7): "MINOR", (0, 3, 6): "DIM", (0, 4, 8): "AUG", (0, 5, 7): "SUS4", (0, 2, 7): "SUS2",
          (0, 4, 7, 11): "MAJ7", (0, 3, 7, 10): "MIN7", (0, 4, 7, 10): "7", (0, 3, 6, 10): "M7B5", (0, 4, 7, 9): "6",
          (0, 2, 4, 7): "ADD9", (0, 2, 3, 7): "MIN ADD9"}
START_SOUNDS = [(128, 0), (0, 38), (0, 89), (0, 4), (0, 81), (0, 49), (0, 52), (0, 0)]
SHORT = {"SYNTH": "SYN", "ELECTRIC": "EL", "STRINGS": "STR", "GUITAR": "GTR", "PIANO": "PNO", "ACOUSTIC": "AC", "GRAND": "GRD",
         "FINGERED": "FING", "DISTORTION": "DIST", "OVERDRIVE": "OVDR", "PERCUSSIVE": "PERC", "SECTION": "SEC", "ORCHESTRA": "ORCH"}


# ----------------------------------------------------------------------------- effects (BrickAmbientFX's engine)
BAFX_KEYS = ["on", "ingain", "outgain", "route", "trails", "freeze", "routing", "balance", "spread", "owidth",
             "cmp_type", "cmp_thr", "cmp_ratio", "cmp_atk", "cmp_rel", "cmp_makeup", "cmp_mix", "cmp_swell",
             "amp_type", "amp_gain", "amp_bass", "amp_mid", "amp_treble", "amp_cab", "amp_level",
             "mod_type", "mod_rate", "mod_depth", "mod_color", "mod_mix",
             "dly_type", "dly_time", "dly_fb", "dly_mix", "dly_mode", "dly_width", "dly_hicut", "dly_locut",
             "dly_moddepth", "dly_modrate", "dly_color",
             "rev_type", "rev_decay", "rev_pre", "rev_damp", "rev_locut", "rev_mod", "rev_color", "rev_mix",
             "amp_model", "gl_events", "gl_trig", "amp_ir",
             "eq_type", "eq_lcut", "eq_low", "eq_lowf", "eq_lmid", "eq_lmidf", "eq_hmid", "eq_hmidf", "eq_high",
             "eq_highf", "eq_hcut", "eq_q", "order", "rev_shift",
             "ef_thr", "ef_atk", "ef_rel", "ef_floor", "ef_mode", "flt_type", "ef_range", "ef_res", "ef_mix", "flt_pos"]
BAFX_BASE = dict(on=1, ingain=1.0, outgain=1.0, route=0, trails=1, freeze=0, routing=0, balance=0.5, spread=0.0,
                 owidth=1.0, cmp_type=0, cmp_thr=-24.0, cmp_ratio=3.0, cmp_atk=0.01, cmp_rel=0.25, cmp_makeup=3.0,
                 cmp_mix=1.0, cmp_swell=0.6, amp_type=0, amp_gain=0.3, amp_bass=0.5, amp_mid=0.5, amp_treble=0.5,
                 amp_cab=0, amp_level=1.0, mod_type=0, mod_rate=1.0, mod_depth=0.5, mod_color=0.5, mod_mix=0.5,
                 dly_type=0, dly_time=0.48, dly_fb=0.45, dly_mix=0.3, dly_mode=1, dly_width=1.0, dly_hicut=6000.0,
                 dly_locut=120.0, dly_moddepth=0.2, dly_modrate=0.5, dly_color=0.3, rev_type=0, rev_decay=0.7,
                 rev_pre=0.03, rev_damp=0.45, rev_locut=120.0, rev_mod=0.4, rev_color=0.8, rev_mix=0.35, amp_model=0,
                 gl_events=0, gl_trig=0, amp_ir=0, eq_type=0, eq_lcut=20.0, eq_low=0.0, eq_lowf=120.0, eq_lmid=0.0,
                 eq_lmidf=500.0, eq_hmid=0.0, eq_hmidf=2500.0, eq_high=0.0, eq_highf=6000.0, eq_hcut=20000.0, eq_q=0.8,
                 order=0, rev_shift=12, ef_thr=-40.0, ef_atk=0.03, ef_rel=0.6, ef_floor=300.0, ef_mode=0, flt_type=0,
                 ef_range=0.6, ef_res=0.3, ef_mix=1.0, flt_pos=0)
SYNCS = [("1/1", 4), ("1/2", 2), ("1/2T", 4 / 3), ("1/4.", 1.5), ("1/4", 1), ("1/4T", 2 / 3), ("1/8.", 0.75), ("1/8", 0.5),
         ("1/8T", 1 / 3), ("1/16", 0.25), ("1/32", 0.125)]
MOD_TYPES = ["OFF", "CHORUS", "ENSEMBLE", "FLANGER", "PHASER"]
DLY_TYPES = ["OFF", "DIGITAL", "TAPE", "ANALOG", "DUAL", "REVERSE", "SHIMMER"]
DLY_MODES = ["STEREO", "PING-PONG", "MONO"]
REV_TYPES = ["OFF", "ROOM", "PLATE", "HALL", "CLOUD", "SHIMMER", "BLOOM"]
SHIFTS = [(12, "OCTAVE UP"), (7, "FIFTH UP"), (5, "FOURTH UP"), (19, "OCT + FIFTH"), (24, "2 OCTAVES"), (-12, "OCTAVE DOWN"), (-5, "FOURTH DOWN")]
FX_DEFAULTS = dict(mod_type=1, mod_rate=0.5, mod_depth=0.5, mod_color=0.6,
                   dly_type=2, dly_sync=6, dly_fb=0.4, dly_mode=1, dly_color=0.3, dly_hicut=5000.0, dly_rev=0.25,
                   rev_type=3, rev_decay=0.6, rev_pre=0.02, rev_damp=0.45, rev_locut=180.0, rev_color=0.7, rev_shift=0)
FX_LIMITS = dict(mod_type=(0, 4), mod_rate=(0.05, 10), mod_depth=(0, 1), mod_color=(0, 1), dly_type=(0, 6), dly_sync=(0, len(SYNCS) - 1),
                 dly_fb=(0, 1), dly_mode=(0, 2), dly_color=(0, 1), dly_hicut=(1000, 20000), dly_rev=(0, 1), rev_type=(0, 6),
                 rev_decay=(0, 1), rev_pre=(0, 0.3), rev_damp=(0, 1), rev_locut=(20, 800), rev_color=(0, 1), rev_shift=(0, len(SHIFTS) - 1))


def fx_arrays(f, bpm):
    """The three engines' settings: each one runs a single effect, 100% wet."""
    m = dict(BAFX_BASE, mod_type=f["mod_type"], mod_rate=f["mod_rate"], mod_depth=f["mod_depth"], mod_color=f["mod_color"], mod_mix=1.0)
    d = dict(BAFX_BASE, dly_type=f["dly_type"], dly_time=min(4.0, 60.0 / bpm * SYNCS[f["dly_sync"]][1]), dly_fb=f["dly_fb"], dly_mix=1.0,
             dly_mode=f["dly_mode"], dly_color=f["dly_color"], dly_hicut=f["dly_hicut"])
    r = dict(BAFX_BASE, rev_type=f["rev_type"], rev_decay=f["rev_decay"], rev_pre=f["rev_pre"], rev_damp=f["rev_damp"],
             rev_locut=f["rev_locut"], rev_color=f["rev_color"], rev_shift=SHIFTS[f["rev_shift"]][0], rev_mix=1.0)
    return [[float(x[k]) for k in BAFX_KEYS] for x in (m, d, r)], [int(f[k] > 0) for k in ("mod_type", "dly_type", "rev_type")]


def new_track(bank, prog):
    return dict(bank=bank, prog=prog, vol=100, pan=64, mod=0, dly=0, rev=16 if bank >= 128 else 45, mute=0, solo=0, notes=[], ctl=[])


def new_song():
    return dict(name="NEW IDEA", bpm=100, key=9, scale=1, fx=dict(FX_DEFAULTS), loop=[0, 0, 4], score=[], tracks=[new_track(*s) for s in START_SOUNDS])


def check_song(s):
    """A song from a file: every field there, every number in range (an old or damaged file must not stop the app)."""
    d = new_song()
    out = {k: s.get(k, d[k]) for k in d}
    out["name"] = str(out["name"])[:NAME_MAX] or "SONG"
    out["bpm"] = int(clamp(float(out["bpm"]), 40, 240))
    out["key"], out["scale"] = int(out["key"]) % 12, int(out["scale"]) % len(SCALES)
    fx = dict(FX_DEFAULTS)
    if "fx" in s:
        for k, (lo, hi) in FX_LIMITS.items():
            fx[k] = type(fx[k])(clamp(s["fx"].get(k, fx[k]), lo, hi))
    elif "reverb" in s:                                         # songs from beta 1: off, room, hall, plate
        fx["rev_type"] = (0, 1, 3, 2)[int(s["reverb"]) % 4]
    out["fx"] = fx
    on, a, b = (int(v) for v in out["loop"])
    a = clamp(a, 0, MAX_BARS - 1)
    out["loop"] = [1 if on else 0, a, clamp(b, a + 1, MAX_BARS)]
    sc = out["score"] if isinstance(out["score"], list) else []
    out["score"] = [int(clamp(int(v), 0, 3)) for v in (sc + [0] * NT)[:NT]] if sc else []         # [] = not chosen yet
    tr = []
    for i in range(NT):
        t = dict(new_track(*START_SOUNDS[i]))
        if i < len(s.get("tracks", [])):
            t.update({k: v for k, v in s["tracks"][i].items() if k in t})
            if "cho" in s["tracks"][i]:                         # beta 1
                t["mod"] = s["tracks"][i]["cho"]
        for k in ("bank", "prog", "vol", "pan", "mod", "dly", "rev"):
            t[k] = int(clamp(int(t[k]), 0, 128 if k == "bank" else 127))
        end = MAX_BARS * BAR
        t["notes"] = sorted([int(n[0]), max(1, int(n[1])), int(clamp(int(n[2]), 0, 127)), int(clamp(int(n[3]), 1, 127)), 0]
                            for n in t["notes"] if 0 <= int(n[0]) < end)
        t["ctl"] = sorted([int(c[0]), int(c[1]), int(c[2])] for c in t["ctl"] if 0 <= int(c[0]) < end and int(c[1]) in (1, 128))
        tr.append(t)
    out["tracks"] = tr
    return out


def song_json(s):
    d = {k: v for k, v in s.items() if k != "tracks"}
    d["tracks"] = [dict(t, notes=[n[:4] for n in t["notes"]]) for t in s["tracks"]]
    return d


def song_bars(s):
    """Length in whole bars: up to the end of the last note."""
    e = max((n[0] + n[1] for t in s["tracks"] for n in t["notes"]), default=0)
    st = max((n[0] for t in s["tracks"] for n in t["notes"]), default=-1)
    return max(1, st // BAR + 1, int(math.ceil((e - PPQ / 4) / BAR)))


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, separators=(",", ":"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def midi_file(song, a, b, names):
    """The song (ticks a..b) as a type 1 MIDI file: tempo track + one track per used track, GM program changes."""
    def vlq(n):
        out = [n & 127]
        while n > 127:
            n >>= 7
            out.append((n & 127) | 128)
        return bytes(reversed(out))

    def chunk(ev):
        ev.sort(key=lambda e: (e[0], e[1]))
        out, last = b"", 0
        for t, _, d in ev:
            out += vlq(t - last) + d
            last = t
        out += vlq(max(0, b - a - last)) + b"\xff\x2f\x00"
        return b"MTrk" + len(out).to_bytes(4, "big") + out

    def text(kind, s):
        s = s.encode("ascii", "replace")
        return bytes([0xFF, kind]) + vlq(len(s)) + s
    us = int(round(60e6 / song["bpm"]))
    chunks = [chunk([(0, 0, text(3, song["name"])), (0, 1, b"\xff\x51\x03" + us.to_bytes(3, "big")),
                     (0, 2, b"\xff\x58\x04\x04\x02\x18\x08")])]
    free = [c for c in range(16) if c != 9]
    for i, t in enumerate(song["tracks"]):
        if not t["notes"]:
            continue
        ch = 9 if t["bank"] >= 128 else free.pop(0)
        ev = [(0, 0, text(3, names[i]))]
        for cc, v in ((0, 0 if t["bank"] >= 128 else t["bank"]), (32, 0)):
            ev.append((0, 1, bytes([0xB0 | ch, cc, v])))
        ev.append((0, 2, bytes([0xC0 | ch, t["prog"]])))
        for cc, v in ((7, t["vol"]), (10, t["pan"]), (91, t["rev"]), (93, t["mod"]), (94, t["dly"])):
            ev.append((0, 3, bytes([0xB0 | ch, cc, v])))
        for tick, ty, v in t["ctl"]:
            if a <= tick < b:
                ev.append((tick - a, 4, bytes([0xE0 | ch, v & 127, v >> 7]) if ty == 128 else bytes([0xB0 | ch, ty, v])))
        for tick, ln, p, v, *_ in t["notes"]:
            if a <= tick < b:
                e = min(tick + ln, b)
                ev.append((tick - a, 6, bytes([0x90 | ch, p, v])))
                ev.append((max(e - a, tick - a + 1), 5, bytes([0x80 | ch, p, 0])))
        chunks.append(chunk(ev))
    return b"MThd" + (6).to_bytes(4, "big") + (1).to_bytes(2, "big") + len(chunks).to_bytes(2, "big") + PPQ.to_bytes(2, "big") + b"".join(chunks)


# ----------------------------------------------------------------------------- engine
STATUS = ["pos", "playing", "recording", "count", "load", "voices", "underruns", "open", "rt", "buffer", "period",
          "bpm", "ext", "pass", "out", "load_pk"] + [f"t{i}" for i in range(NT)] + ["fx0", "fx1", "fx2"]


class RecEv(ctypes.Structure):
    _fields_ = [("tick", ctypes.c_double), ("track", ctypes.c_int), ("type", ctypes.c_int),
                ("a", ctypes.c_int), ("b", ctypes.c_int), ("pas", ctypes.c_int)]


def load_lib():
    import platform
    arch = {"arm64": "aarch64", "amd64": "x86_64"}.get(platform.machine().lower(), platform.machine().lower())
    path = os.path.join(HERE, "native", f"libbdaw_{arch}.so")
    if not os.path.exists(path):
        _fatal(f"No audio engine for this computer ({platform.system()} {arch}).")
    try:
        lib = ctypes.CDLL(path)
    except OSError as e:
        _fatal(f"The audio engine could not be loaded: {e}")
    C = ctypes
    V, I, D, S = C.c_void_p, C.c_int, C.c_double, C.c_char_p
    for name, res, args in (
            ("eng_create", V, [I, I, S, I]), ("eng_prefault", C.c_long, [V, I, I]), ("eng_presets", I, [V, V, I]),
            ("eng_note", None, [V, I, I, I]), ("eng_ctl", None, [V, I, I, I]), ("eng_live_off", None, [V]),
            ("eng_tracks", None, [V, V]), ("eng_song", None, [V, V, I, V, I, I]),
            ("eng_setup", None, [V, D, I, I, I, I, I, I, D]), ("eng_fx", None, [V, V, I, V, C.c_float]), ("eng_play", None, [V, D, D, I]),
            ("eng_record", None, [V, I]), ("eng_stop", None, [V]), ("eng_rec_poll", I, [V, V, I]),
            ("eng_heard", D, [V]), ("eng_midi_rt", None, [V, I]), ("eng_status", None, [V, V]), ("eng_process", None, [V, V, V, I]),
            ("eng_export", I, [V, S, I, I, I, I, I, I]), ("eng_export_busy", I, [V]), ("eng_export_progress", C.c_float, [V]),
            ("eng_export_error", S, [V]), ("eng_export_cancel", None, [V]), ("eng_start", I, [V, S, I]),
            ("eng_set_output", None, [V, S]), ("eng_set_buffer", None, [V, I]), ("eng_device", S, [V]), ("eng_error", S, [V]),
            ("sf3_unpack", I, [S, S, C.POINTER(C.c_float), I])):
        f = getattr(lib, name)
        f.restype, f.argtypes = res, args
    return lib


class Engine:
    def __init__(self, lib):
        self.lib = lib
        self.h = lib.eng_create(SR, BLOCK, SF2_FILE.encode(), POLY)
        if not self.h:
            try:
                os.remove(SF2_FILE)                    # damaged: it is unpacked again at the next start
            except OSError:
                pass
            _fatal("The sound library could not be opened. Start BrickDAW again to unpack it once more.")
        self.st = np.zeros(len(STATUS), np.float32)
        self.s = dict.fromkeys(STATUS, 0.0)
        self.rec = (RecEv * 256)()
        self.threaded = False

    def note(self, t, p, v): self.lib.eng_note(self.h, t, int(clamp(p, 0, 127)), int(clamp(v, 0, 127)))
    def ctl(self, t, ty, v): self.lib.eng_ctl(self.h, t, ty, int(v))

    def refresh(self):
        self.lib.eng_status(self.h, self.st.ctypes.data)
        self.s = dict(zip(STATUS, self.st.tolist()))
        return self.s

    def poll(self):
        n = self.lib.eng_rec_poll(self.h, self.rec, 256)
        return [(e.tick, e.track, e.type, e.a, e.b, e.pas) for e in self.rec[:n]]

    def presets(self):
        buf = ctypes.create_string_buffer(65536)
        self.lib.eng_presets(self.h, buf, 65536)
        out = []
        for line in buf.value.decode("latin1").splitlines():
            b, p, name = line.split(" ", 2)
            if not name.endswith("Expr.") and name != "Metronome":       # the Expr. ones need a breath controller
                out.append((int(b), int(p), name.strip().upper()))
        return sorted(out)

    @staticmethod
    def dev_list(dev):
        devs = [dev] if dev else []
        if BRICK_OUT not in devs:
            devs.append(BRICK_OUT)
        if ALSA_DEVICE not in ("default", "auto") and ALSA_DEVICE not in devs:
            devs.insert(0, ALSA_DEVICE)
        return "\n".join(devs)

    def start_alsa(self, dev, frames):
        self.threaded = bool(self.lib.eng_start(self.h, self.dev_list(dev).encode(), frames))
        return self.threaded

    def set_output(self, dev):
        if self.threaded:
            self.lib.eng_set_output(self.h, self.dev_list(dev).encode())

    def text(self, fn):
        return getattr(self.lib, fn)(self.h).decode(errors="replace")


class Midi:
    """Raw ALSA MIDI devices (/dev/snd/midiC*D*). Notes go straight to the engine from this thread."""

    def __init__(self, app):
        self.app = app
        self.devices = []
        self.activity = 0.0
        self.fds = {}
        threading.Thread(target=self._run, daemon=True).start()

    def feed(self, st, data):
        app = self.app
        for b in data:
            if b >= 0xF8:
                if b in (0xF8, 0xFA, 0xFB, 0xFC):
                    app.engine.lib.eng_midi_rt(app.engine.h, b)
                    if b != 0xF8 and app.ui["clock"]:
                        app.rt_req = b                         # start / continue / stop -> main loop
                        if b != 0xFC:
                            app.rt_time = time.time()
                continue
            if b >= 0x80:
                st["sysex"] = b == 0xF0
                st["status"] = b if b < 0xF0 else 0
                st["data"] = []
                continue
            if st["sysex"] or not st["status"]:
                continue
            st["data"].append(b)
            hi = st["status"] & 0xF0
            if len(st["data"]) < (1 if hi in (0xC0, 0xD0) else 2):
                continue
            d, st["data"] = st["data"], []
            ch = app.ui["midich"]
            if ch and (st["status"] & 0x0F) != ch - 1:
                continue
            self.activity = time.time()
            if hi == 0x90 and d[1] > 0:
                app.live_note(d[0], app.vel_curve(d[1]))
            elif hi in (0x80, 0x90):
                app.live_note(d[0], 0)
            elif hi == 0xE0:
                app.engine.ctl(app.tr, 128, d[1] << 7 | d[0])
            elif hi == 0xC0:
                app.pending_pc = d[0]
            elif hi == 0xB0:
                if d[0] in (120, 123):
                    app.engine.lib.eng_live_off(app.engine.h)
                    app.live.clear()
                elif d[0] in (1, 64):
                    app.engine.ctl(app.tr, d[0], d[1])

    def _run(self):
        if not (sys.platform.startswith("linux") and os.path.isdir("/dev/snd")):
            return
        fds, states, last_scan = {}, {}, 0.0
        while True:
            now = time.time()
            if now - last_scan > 2:
                last_scan = now
                for path in glob.glob("/dev/snd/midiC*D*"):
                    if path not in fds:
                        try:
                            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                            fds[path] = fd
                            states[fd] = dict(status=0, data=[], sysex=False)
                        except OSError:
                            pass
                self.devices = [os.path.basename(p) for p in fds]
            if not fds:
                time.sleep(0.5)
                continue
            try:
                r, _, _ = select.select(list(fds.values()), [], [], 0.5)
            except (OSError, ValueError):
                r = []
            for fd in r:
                try:
                    data = os.read(fd, 512)
                    if data:
                        self.feed(states[fd], data)
                except BlockingIOError:
                    pass
                except OSError:
                    for p, f in list(fds.items()):
                        if f == fd:
                            del fds[p]
                    states.pop(fd, None)
                    try:
                        os.close(fd)
                    except OSError:
                        pass


def usb_outputs():
    """Playback devices of USB cards, as (label, alsa name). Generic labels, never a brand."""
    outs, n = [], 0
    base = "/proc/asound"
    try:
        cards = sorted(int(d[4:]) for d in os.listdir(base) if d.startswith("card") and d[4:].isdigit())
    except OSError:
        return outs
    for c in cards:
        cdir = f"{base}/card{c}"
        if not os.path.exists(f"{cdir}/usbid"):
            continue
        try:
            cid = open(f"{cdir}/id").read().strip()
            devs = sorted(int(d[3:-1]) for d in os.listdir(cdir) if d.startswith("pcm") and d.endswith("p")
                          and d[3:-1].isdigit())
        except OSError:
            continue
        if not devs:
            continue
        n += 1
        for i, d in enumerate(devs):
            label = f"USB {n}" + (f" OUT {i + 1}" if len(devs) > 1 else "")
            outs.append((label, f"plughw:CARD={cid},DEV={d}"))
    return outs


class DesktopAudio:
    """Desktop test: the engine plays through SDL."""

    def __init__(self, engine):
        self.engine, self.ok = engine, False
        self.bl = np.zeros(4096, np.float32)
        self.br = np.zeros(4096, np.float32)
        try:
            pygame.mixer.pre_init(SR, 32, 2, 512, allowedchanges=0)
            pygame.mixer.init()
            from pygame._sdl2.mixer import set_post_mix
            set_post_mix(self._cb)
            self.ok = True
            print("audio: SDL", pygame.mixer.get_init(), flush=True)
        except Exception as e:
            print("audio: desktop output unavailable:", e, flush=True)

    def _cb(self, _pm, mv):
        a = np.asarray(mv).view(np.float32)
        frames = len(a) // 2
        if frames > len(self.bl):
            self.bl = np.zeros(frames, np.float32)
            self.br = np.zeros(frames, np.float32)
        l, r = self.bl[:frames], self.br[:frames]
        self.engine.lib.eng_process(self.engine.h, l.ctypes.data, r.ctypes.data, frames)
        a[0::2] = l
        a[1::2] = r


LCD_W, LCD_H, DOT = 256, 192, 4
LCD_BG = (30, 10, 2)          # glass
LCD_GHOST = (52, 20, 5)       # unlit dots, just visible
LCD_LIT = (255, 138, 36)      # lit dots
LCD_BAR = (235, 127, 33)      # solid selection bars (text inside is punched out)
# Display colours: (glass, unlit dot, lit dot, selection bar)
PALETTES = {
    "Orange": ((30, 10, 2), (52, 20, 5), (255, 138, 36), (235, 127, 33)),
    "Blue": ((4, 12, 34), (12, 26, 58), (150, 205, 255), (130, 190, 250)),
    "Red": ((28, 3, 4), (50, 8, 9), (255, 52, 46), (235, 44, 40)),
    "Green": ((4, 22, 8), (10, 40, 16), (110, 255, 120), (96, 236, 108)),
}
PALETTE_NAMES = list(PALETTES)

_FONT_SRC = """
A .###. #...# #...# ##### #...# #...# #...#
B ####. #...# #...# ####. #...# #...# ####.
C .###. #...# #.... #.... #.... #...# .###.
D ###.. #..#. #...# #...# #...# #..#. ###..
E ##### #.... #.... ####. #.... #.... #####
F ##### #.... #.... ####. #.... #.... #....
G .###. #...# #.... #.### #...# #...# .####
H #...# #...# #...# ##### #...# #...# #...#
I .###. ..#.. ..#.. ..#.. ..#.. ..#.. .###.
J ..### ...#. ...#. ...#. ...#. #..#. .##..
K #...# #..#. #.#.. ##... #.#.. #..#. #...#
L #.... #.... #.... #.... #.... #.... #####
M #...# ##.## #.#.# #.#.# #...# #...# #...#
N #...# #...# ##..# #.#.# #..## #...# #...#
O .###. #...# #...# #...# #...# #...# .###.
P ####. #...# #...# ####. #.... #.... #....
Q .###. #...# #...# #...# #.#.# #..#. .##.#
R ####. #...# #...# ####. #.#.. #..#. #...#
S .#### #.... #.... .###. ....# ....# ####.
T ##### ..#.. ..#.. ..#.. ..#.. ..#.. ..#..
U #...# #...# #...# #...# #...# #...# .###.
V #...# #...# #...# #...# #...# .#.#. ..#..
W #...# #...# #...# #.#.# #.#.# #.#.# .#.#.
X #...# #...# .#.#. ..#.. .#.#. #...# #...#
Y #...# #...# .#.#. ..#.. ..#.. ..#.. ..#..
Z ##### ....# ...#. ..#.. .#... #.... #####
0 .###. #...# #..## #.#.# ##..# #...# .###.
1 ..#.. .##.. ..#.. ..#.. ..#.. ..#.. .###.
2 .###. #...# ....# ...#. ..#.. .#... #####
3 ##### ...#. ..#.. ...#. ....# #...# .###.
4 ...#. ..##. .#.#. #..#. ##### ...#. ...#.
5 ##### #.... ####. ....# ....# #...# .###.
6 ..##. .#... #.... ####. #...# #...# .###.
7 ##### ....# ...#. ..#.. .#... .#... .#...
8 .###. #...# #...# .###. #...# #...# .###.
9 .###. #...# #...# .#### ....# ...#. .##..
. ..... ..... ..... ..... ..... .##.. .##..
, ..... ..... ..... ..... .##.. ..#.. .#...
; ..... .##.. .##.. ..... .##.. ..#.. .#...
: ..... .##.. .##.. ..... .##.. .##.. .....
- ..... ..... ..... ##### ..... ..... .....
+ ..... ..#.. ..#.. ##### ..#.. ..#.. .....
% ##... ##..# ...#. ..#.. .#... #..## ...##
/ ..... ....# ...#. ..#.. .#... #.... .....
_ ..... ..... ..... ..... ..... ..... #####
> .#... ..#.. ...#. ....# ...#. ..#.. .#...
< ...#. ..#.. .#... #.... .#... ..#.. ...#.
( ...#. ..#.. .#... .#... .#... ..#.. ...#.
) .#... ..#.. ...#. ...#. ...#. ..#.. .#...
[ .###. .#... .#... .#... .#... .#... .###.
] .###. ...#. ...#. ...#. ...#. ...#. .###.
= ..... ..... ##### ..... ##### ..... .....
# .#.#. .#.#. ##### .#.#. ##### .#.#. .#.#.
' ..#.. ..#.. .#... ..... ..... ..... .....
! ..#.. ..#.. ..#.. ..#.. ..#.. ..... ..#..
? .###. #...# ....# ...#. ..#.. ..... ..#..
* ..... ..#.. #.#.# .###. #.#.# ..#.. .....
& .##.. #..#. #.#.. .#... #.#.# #..#. .##.#
"""


def _build_font():
    font = {}
    for line in _FONT_SRC.strip().splitlines():
        ch, *rows = line.split()
        font[ch] = np.array([[c == "#" for c in r] for r in rows], bool)
    font[" "] = np.zeros((7, 5), bool)
    return font


class LCD:
    def __init__(self, glow=False, palette="Orange"):
        self.font = _build_font()
        self._scaled = {}
        self._strings = {}
        self.lit = np.zeros((LCD_H, LCD_W), bool)
        self.holes = np.zeros((LCD_H, LCD_W), bool)
        self.bars = []
        self.glow = glow
        self.palette = palette if palette in PALETTES else "Orange"
        self.bar_col = PALETTES[self.palette][3]
        # what is on screen now, so compose() only redraws what changed
        self.prev = None
        # Pre-rendered full-screen layers: unlit dots, and the extra brightness of a lit dot.
        tile = np.array([[0.55, 0.95, 0.55, 0], [0.95, 1, 0.95, 0], [0.55, 0.95, 0.55, 0], [0, 0, 0, 0]], np.float32)
        if DOT == 2:                                    # 640x480: a 2 px dot has its own pattern
            tile = np.array([[1, 0.6], [0.6, 0.25]], np.float32)
        cells = np.tile(tile, (LCD_H, LCD_W))[..., None]
        bg, ghost, lit, bar = (np.array(c, np.float32) for c in PALETTES[self.palette])
        off = bg + cells * (ghost - bg)
        on = bg + cells * (lit - bg)
        self.off_s = self._surf(off)
        self.diff_s = self._surf(on - off)
        self.hole_s = self._surf(cells * (bar - bg))       # subtracted from a bar where text is punched out
        self.low = pygame.Surface((LCD_W, LCD_H), 0, 32)
        self.low_h = pygame.Surface((LCD_W, LCD_H), 0, 32)
        self.tmp = pygame.Surface((LCD_W * DOT, LCD_H * DOT), 0, 32)
        self.glow_col = np.uint32((40 << 16) | (14 << 8) | 3)

    @staticmethod
    def _surf(a):
        return pygame.surfarray.make_surface(np.clip(a, 0, 255).astype(np.uint8).transpose(1, 0, 2))

    def clear(self):
        self.lit[:] = False
        self.holes[:] = False
        self.bars = []

    # ---- drawing (coordinates in dots)
    def glyph(self, ch, scale):
        key = (ch, scale)
        g = self._scaled.get(key)
        if g is None:
            base = self.font.get(ch)
            if base is None:
                base = self.font["?"]
            g = self._scaled[key] = np.kron(base, np.ones((scale, scale), bool)) if scale > 1 else base
        return g

    @staticmethod
    def width(s, scale=1):
        return max(0, len(s) * 6 * scale - scale)

    def fit(self, s, max_w, scale=1):
        s = s.upper()
        n = (max_w + scale) // (6 * scale)
        return s if len(s) <= n else s[:max(0, n - 1)] + "."

    def string(self, s, scale):
        """Whole string as one dot array, built once and reused (much cheaper than per letter)."""
        key = (s, scale)
        a = self._strings.get(key)
        if a is None:
            if len(self._strings) > 3000:
                self._strings.clear()
            parts = []
            gap = np.zeros((7 * scale, scale), bool)
            for i, ch in enumerate(s):
                if i:
                    parts.append(gap)
                parts.append(self.glyph(ch, scale))
            a = self._strings[key] = np.hstack(parts) if parts else np.zeros((7 * scale, 0), bool)
        return a

    def text(self, x, y, s, inv=False, scale=1):
        s = s.upper()
        g = self.string(s, scale)
        h, w = g.shape
        x0, y0 = max(x, 0), max(y, 0)
        x1, y1 = min(x + w, LCD_W), min(y + h, LCD_H)
        if x1 > x0 and y1 > y0:
            sub = g[y0 - y:y1 - y, x0 - x:x1 - x]
            if inv:
                self.holes[y0:y1, x0:x1] |= sub
                self.lit[y0:y1, x0:x1] &= ~sub
            else:
                self.lit[y0:y1, x0:x1] |= sub
        return self.width(s, scale)

    def rtext(self, xr, y, s, inv=False, scale=1):
        return self.text(xr - self.width(s, scale), y, s, inv, scale)

    def ctext(self, xc, y, s, inv=False, scale=1):
        return self.text(xc - self.width(s, scale) // 2, y, s, inv, scale)

    def fill(self, x, y, w, h, on=True):
        self.lit[max(y, 0):max(y + h, 0), max(x, 0):max(x + w, 0)] = on

    def erase(self, x, y, w, h):
        """Blank an area completely: dots, punched text and the parts of any selection bar inside it."""
        self.lit[y:y + h, x:x + w] = False
        self.holes[y:y + h, x:x + w] = False
        kept = []
        for bx, by, bw, bh in self.bars:
            if bx >= x + w or bx + bw <= x or by >= y + h or by + bh <= y:
                kept.append((bx, by, bw, bh))
                continue
            if by < y:
                kept.append((bx, by, bw, y - by))
            if by + bh > y + h:
                kept.append((bx, y + h, bw, by + bh - (y + h)))
            top, bottom = max(by, y), min(by + bh, y + h)
            if bx < x:
                kept.append((bx, top, x - bx, bottom - top))
            if bx + bw > x + w:
                kept.append((x + w, top, bx + bw - (x + w), bottom - top))
        self.bars = [b for b in kept if b[2] > 0 and b[3] > 0]

    def bar(self, x, y, w, h):
        """Solid selection block; text drawn into it with inv=True is punched out."""
        x, y = max(x, 0), max(y, 0)
        w, h = min(w, LCD_W - x), min(h, LCD_H - y)
        self.lit[y:y + h, x:x + w] = False
        self.bars.append((x, y, w, h))

    def frame(self, x, y, w, h):
        self.lit[y, x:x + w] = True
        self.lit[y + h - 1, x:x + w] = True
        self.lit[y:y + h, x] = True
        self.lit[y:y + h, x + w - 1] = True

    def hline(self, x, y, w, dotted=False):
        self.lit[y, x:x + w:2 if dotted else 1] = True

    def vline(self, x, y, h, dotted=False):
        self.lit[y:y + h:2 if dotted else 1, x] = True

    def line(self, x0, y0, x1, y1):
        n = int(max(abs(x1 - x0), abs(y1 - y0))) + 1
        xs = np.clip(np.rint(np.linspace(x0, x1, n)).astype(int), 0, LCD_W - 1)
        ys = np.clip(np.rint(np.linspace(y0, y1, n)).astype(int), 0, LCD_H - 1)
        self.lit[ys, xs] = True

    def polyline(self, pts):
        for a, b in zip(pts, pts[1:]):
            self.line(a[0], a[1], b[0], b[1])

    def columns(self, x, top, bottom, dotted=False):
        """Vertical runs per column: rows top[i]..bottom[i] lit in column x+i (waveforms, meters)."""
        top, bottom = np.asarray(top), np.asarray(bottom)
        y0, y1 = int(max(top.min(), 0)), int(min(bottom.max() + 1, LCD_H))
        if y1 <= y0:
            return
        ys = np.arange(y0, y1)[:, None]
        m = (ys >= top[None, :]) & (ys <= bottom[None, :])
        if dotted:
            m &= ((ys + np.arange(len(top))[None, :]) % 2 == 0)
        self.lit[y0:y1, x:x + len(top)] |= m

    # ---- compose the dots onto the real screen
    def compose(self, dest, full=False):
        """Turn the dot grid into pixels. Only the bands of the display that changed since the last
        call are redrawn; returns the changed screen rectangles (empty list = nothing to update)."""
        barmask = np.zeros((LCD_H, LCD_W), bool)
        for x, y, w, h in self.bars:
            barmask[y:y + h, x:x + w] = True
        state = (self.lit.copy(), self.holes.copy(), barmask)
        if full or self.glow or self.prev is None:
            regions = [(0, 0, LCD_W, LCD_H)]
        else:
            diff = (state[0] ^ self.prev[0]) | (state[1] ^ self.prev[1]) | (state[2] ^ self.prev[2])
            regions = self._regions(diff)
        self.prev = state
        if not regions:
            return []
        pygame.surfarray.blit_array(self.low, np.where(self.lit, np.uint32(0xFFFFFF), np.uint32(0)).T)
        has_holes = bool(self.holes.any())
        if has_holes:
            pygame.surfarray.blit_array(self.low_h, np.where(self.holes, np.uint32(0xFFFFFF), np.uint32(0)).T)
        rects = []
        for x, y, w, h in regions:
            r = pygame.Rect(x * DOT, y * DOT, w * DOT, h * DOT)
            dest.blit(self.off_s, r.topleft, area=r)
            part = pygame.transform.scale(self.low.subsurface((x, y, w, h)), r.size)
            part.blit(self.diff_s, (0, 0), area=r, special_flags=pygame.BLEND_MULT)
            if self.glow:
                halo = pygame.transform.smoothscale(self.low, (LCD_W * 2, LCD_H * 2))
                halo = pygame.transform.smoothscale(halo, (LCD_W * DOT, LCD_H * DOT))
                halo.fill((40, 14, 3), special_flags=pygame.BLEND_MULT)
                dest.blit(halo, (0, 0), special_flags=pygame.BLEND_ADD)
            dest.blit(part, r.topleft, special_flags=pygame.BLEND_ADD)
            for bx, by, bw, bh in self.bars:
                ix, iy = max(bx, x), max(by, y)
                iw, ih = min(bx + bw, x + w) - ix, min(by + bh, y + h) - iy
                if iw <= 0 or ih <= 0:
                    continue
                br = pygame.Rect(ix * DOT, iy * DOT, iw * DOT, ih * DOT)
                dest.fill(self.bar_col, br)
                if has_holes and self.holes[iy:iy + ih, ix:ix + iw].any():
                    hp = pygame.transform.scale(self.low_h.subsurface((ix, iy, iw, ih)), br.size)
                    hp.blit(self.hole_s, (0, 0), area=br, special_flags=pygame.BLEND_MULT)
                    dest.blit(hp, br.topleft, special_flags=pygame.BLEND_SUB)
            rects.append(r)
        return rects

    @staticmethod
    def _regions(diff):
        """Group changed dots into a few rectangles: runs of changed rows, each with its column span."""
        rows = np.flatnonzero(diff.any(axis=1))
        if not len(rows):
            return []
        out = []
        start = prev = rows[0]
        for r in list(rows[1:]) + [None]:
            if r is not None and r - prev <= 3:
                prev = r
                continue
            band = diff[start:prev + 1]
            cols = np.flatnonzero(band.any(axis=0))
            out.append((int(cols[0]), int(start), int(cols[-1] - cols[0] + 1), int(prev - start + 1)))
            if r is not None:
                start = prev = r
        return out



PAGES = ["SONG", "PLAY", "EDIT", "MIX", "FX", "SET"]
HELP = {
    "SONG": ["D-PAD   TRACK / BAR", "A       EDIT THIS BAR", "B       CHOOSE THE SOUND", "X       COPY PASTE REPEAT UNDO",
             "Y       MUTE", "L2 R2   LOOP START / END"],
    "PLAY": ["D-PAD + A B X Y   PLAY", "L2 R2   OCTAVE / KIT BANK", "KEY AND SCALE ARE ON SET"],
    "EDIT": ["D-PAD   MOVE", "A       ADD / DELETE A NOTE", "B + <>  LENGTH", "B + UP DOWN  VELOCITY",
             "Y + D-PAD  MOVE THE NOTE", "X       GRID QUANTIZE UNDO", "L2 R2   BAR      B  BACK"],
    "MIX": ["<>      TRACK", "UP DOWN PAN MOD DLY REV VOL", "A + <>  CHANGE THE VALUE", "Y       MUTE", "X       SOLO", "L2 R2   VALUE BY 10"],
    "FX": ["UP DOWN CHOOSE", "<>      CHANGE", "L2 R2   CHANGE FASTER", "Y       MOD > DELAY > REVERB", "HOW MUCH OF EACH TRACK: MIX PAGE"],
    "SET": ["UP DOWN CHOOSE", "<>      CHANGE", "A       OPEN / TAP TEMPO", "L2 R2   CHANGE BY 10"]}
SET_LEFT = ["name", "open", "save", "saveas", "new", "export", "bpm", "key", "scale", "quant", "metro", "countin"]
SET_RIGHT = ["midiin", "midich", "clock", "vel", "output", "latency", "volume", "display"]
SET_NAMES = dict(name="NAME", open="OPEN", save="SAVE", saveas="SAVE AS", new="NEW", export="EXPORT", bpm="TEMPO", key="KEY",
                 scale="SCALE", quant="QUANTIZE", metro="METRONOME", countin="COUNT IN", midiin="INPUT", midich="CHANNEL",
                 clock="CLOCK", vel="VELOCITY", output="OUTPUT", latency="LATENCY", volume="VOLUME", display="COLOUR")
UI_DEFAULTS = dict(output=BRICK_OUT, latency=0, display=0, midich=0, clock=0, vel=0, quant=4, metro=1, countin=1, volume=0.85, grid=3,
                   xfmt=0, xq=[0, 1, 0], xwhat=0, xfiles=0, xtail=1, xgrid=1)


class App:
    def __init__(self, args):
        self.args = args
        pygame.display.init()
        pygame.font.init()
        pygame.joystick.init()
        self.controllers, self.joysticks, self.ctrl_mod = [], [], None
        raw = ON_DEVICE if RAW_JOYSTICK is None else RAW_JOYSTICK
        if not raw:
            try:
                from pygame._sdl2 import controller as ctrl_mod
                ctrl_mod.init()
                self.ctrl_mod = ctrl_mod
            except Exception:
                pass
        self._open_pads()
        global DOT
        fullscreen = args.fullscreen or ON_DEVICE
        if args.size:
            self.window = pygame.display.set_mode(tuple(args.size), pygame.FULLSCREEN if fullscreen else 0)
        elif fullscreen:
            self.window = pygame.display.set_mode(DEVICE_SCREEN or (0, 0), pygame.FULLSCREEN)
            if self.window.get_size()[0] < 200:
                self.window = pygame.display.set_mode((SCREEN_W, SCREEN_H), pygame.FULLSCREEN)
        else:
            self.window = pygame.display.set_mode((int(SCREEN_W * args.scale), int(SCREEN_H * args.scale)))
        pygame.display.set_caption("BrickDAW")
        if fullscreen:
            pygame.mouse.set_visible(False)
        ww, wh = self.window.get_size()
        DOT = max(1, min(4, int(min(ww / LCD_W, wh / LCD_H))))
        lw, lh = LCD_W * DOT, LCD_H * DOT
        if (lw, lh) == (ww, wh):
            self.surf, self.view = self.window, None
        else:
            self.surf = pygame.Surface((lw, lh))
            k = min(ww / lw, wh / lh)
            self.view = pygame.Rect(0, 0, int(lw * k), int(lh * k))
            self.view.center = (ww // 2, wh // 2)
        print(f"video: driver {pygame.display.get_driver()}, window {self.window.get_size()}, device {DEVICE or 'unknown'}"
              f"{' (' + DEVICE_NAME + ')' if DEVICE_NAME else ''}, dot {DOT} px", flush=True)
        self._lcds = {}
        self.ui = dict(UI_DEFAULTS)
        self.load_settings()
        self.lcd = self.make_lcd()
        lib = load_lib()
        self.unpack_library(lib)
        self.splash(2, "OPENING THE SOUNDS")
        t0 = time.time()
        self.engine = Engine(lib)
        self.presets = self.engine.presets()
        self.pnames = {(b, p): n for b, p, n in self.presets}
        print(f"sounds: {len(self.presets)} presets in {time.time() - t0:.2f} s", flush=True)
        self.build_families()

        self.outputs = [("INTERNAL", BRICK_OUT)] + usb_outputs()
        self.outputs_t = time.time()
        self.want_output, self.ui["output"] = self.ui["output"], BRICK_OUT      # safe start on the internal output
        self.usb_restore_t = time.time() + 1.5

        self.page, self.tr, self.cbar, self.bar0 = 0, 0, 0, 0
        self.e_tick, self.e_pitch, self.e_len, self.e_vel, self.e_top = 0, 69, 0, 100, 76
        self.mrow, self.srow, self.scol, self.frow = 4, 0, 0, 0
        self.fx_sent = None
        self.octave, self.kbank = 4, 0
        self.live = {}                       # pitch -> track (what you hold now)
        self.pad_notes = {}
        self.open_notes, self.pedal, self.held_off = {}, {}, {}
        self.rec_snap = False
        self.undo = []
        self.clip = None
        self.browser = None
        self.dialog = None
        self.held, self.used = {}, set()
        self.axes = {0: 0.0, 1: 0.0}
        self.toast = ("", 0.0)
        self.taps = []
        self.pending_pc = None
        self.rt_req = None
        self.play = False                    # name used by the shared input code
        self.edited, self.version, self.cur_t, self.save_t = False, 0, 0.0, 0.0
        self.slot = 0
        self.jobs = []
        self.exporting = None
        self.follow = True
        self.dirty, self.running = True, True
        self.last_input = "pad" if ON_DEVICE else "keyboard"
        self.logged_inputs = 0
        self._cache = {}

        # sounds are read from the SD card in the background; a track changes sound when it is ready
        self.loaded, self.shown, self.lq, self.lock = set(), {}, queue.Queue(), threading.Lock()
        self.track_sent = None
        self.load_start()
        self.splash(3, "LOADING THE SONG")
        for t in self.song["tracks"]:
            if t["notes"] or t is self.song["tracks"][0]:
                self.load_sound((t["bank"], t["prog"]))
        threading.Thread(target=self._loader, daemon=True).start()
        self.push_song()
        self.push_setup()
        self.push_tracks()
        self.audio = None
        if ON_DEVICE or AUDIO_BACKEND == "alsa":
            if not self.engine.start_alsa(BRICK_OUT, LATENCY_FRAMES[self.ui["latency"]]):
                print("audio: libasound not usable", flush=True)
        elif not args.no_audio:
            self.audio = DesktopAudio(self.engine)
        self.midi = Midi(self)
        if self.engine.threaded:
            threading.Thread(target=self._audio_log, daemon=True).start()
        self.key_map = {
            pygame.KSCAN_UP: "up", pygame.KSCAN_DOWN: "down", pygame.KSCAN_LEFT: "left", pygame.KSCAN_RIGHT: "right",
            pygame.KSCAN_Z: "a", pygame.KSCAN_RETURN: "a", pygame.KSCAN_X: "b", pygame.KSCAN_ESCAPE: "b",
            pygame.KSCAN_BACKSPACE: "b", pygame.KSCAN_C: "x", pygame.KSCAN_LSHIFT: "y", pygame.KSCAN_RSHIFT: "y",
            pygame.KSCAN_LEFTBRACKET: "l1", pygame.KSCAN_RIGHTBRACKET: "r1", pygame.KSCAN_COMMA: "l2", pygame.KSCAN_PERIOD: "r2",
            pygame.KSCAN_TAB: "select", pygame.KSCAN_SPACE: "start",
        }
        self.show_toast("HOLD SELECT TO SEE THE CONTROLS" if ON_DEVICE else "DESKTOP TEST BUILD", 4)

    # ---------- start
    def splash(self, n, label, frac=0.0):
        print("startup:", label, flush=True) if not frac else None
        L = self.lcd
        L.clear()
        L.frame(14, 22, 228, 104)
        L.frame(16, 24, 224, 100)
        L.ctext(128, 34, "BRICKDAW", scale=2)
        L.ctext(128, 56, "A NOTEPAD FOR MUSICAL IDEAS")
        rng = np.random.default_rng(3)
        for r in range(5):
            y, x = 71 + r * 10, 26
            while x < 226:
                w = int(rng.integers(2, 7)) * 6
                if rng.random() < 0.72:
                    w = min(w, 230 - x)
                    L.frame(x, y, w, 8)
                    L.hline(x + 3, y + 3 + int(rng.integers(0, 3)), max(1, w - 6))
                x += w + 2
        seg = (228 - 8) / 3
        for i in range(3):
            x = 14 + int(i * (seg + 4))
            L.frame(x, 138, int(seg), 9)
            k = 1.0 if i < n - 1 else frac if i == n - 1 and frac else 0.5 if i == n - 1 else 0
            L.fill(x, 138, int(seg * k), 9)
        L.ctext(128, 156, label)
        L.text(2, 183, ((DEVICE_NAME or "CONSOLE").upper() + " / KNULLI") if ON_DEVICE else "DESKTOP TEST BUILD")
        L.rtext(254, 183, f"V{VERSION} {BETA}".strip())
        self.present(full=True)
        pygame.event.pump()

    def unpack_library(self, lib):
        """First start: the compressed library (38 MB) becomes a plain one (216 MB) the engine can read at once."""
        if os.path.exists(SF2_FILE):
            return
        if not os.path.exists(SF3_FILE):
            _fatal("The sound library is missing: copy the whole brickdaw folder again (brickdaw/sounds).")
        for f in glob.glob(SF2_FILE + ".tmp"):
            os.remove(f)
        free = shutil.disk_usage(os.path.dirname(SF2_FILE)).free
        if free < 230e6:
            _fatal(f"Not enough space on the SD card: the sounds need 230 MB, {free / 1e6:.0f} MB are free.")
        prog, res = ctypes.c_float(0.0), []
        tmp, t0 = SF2_FILE + ".tmp", time.time()
        th = threading.Thread(target=lambda: res.append(lib.sf3_unpack(SF3_FILE.encode(), tmp.encode(), ctypes.byref(prog), 4)))
        th.start()
        self.splash(1, "FIRST START: UNPACKING THE SOUNDS")
        while th.is_alive():
            self.splash(1, "FIRST START: UNPACKING THE SOUNDS", max(0.01, prog.value))
            faulthandler.cancel_dump_traceback_later()
            time.sleep(0.15)
        if res != [1]:
            _fatal("The sounds could not be unpacked: " + ("SD card full or not writable." if res == [-1] else "the library file is damaged, copy it again."))
        os.replace(tmp, SF2_FILE)
        print(f"sounds: library unpacked in {time.time() - t0:.1f} s", flush=True)

    def build_families(self):
        """17 lists: the 16 GM families and the drum kits. Each entry: (name, [variations as (bank, prog, name)])."""
        self.fam = []
        for f in range(16):
            rows = []
            for p in range(f * 8, f * 8 + 8):
                v = [(b, q, n) for b, q, n in self.presets if q == p and b < 128]
                if v:
                    rows.append((v[0][2], v))
            self.fam.append(rows)
        self.fam.append([(n, [(b, p, n)]) for b, p, n in self.presets if b == 128])

    def sound_name(self, t):
        return self.pnames.get((t["bank"], t["prog"]), "SOUND")

    def short_name(self, t, n):
        s = self.sound_name(t)
        for a, b in SHORT.items():
            if len(s) > n:
                s = s.replace(a, b)
        return s[:n].strip()

    # ---------- files
    def load_settings(self):
        try:
            with open(SETTINGS_FILE) as f:
                d = json.load(f)
            self.ui.update({k: v for k, v in d.items() if k in self.ui and type(v) is type(self.ui[k])})
        except Exception:
            pass
        lims = dict(latency=3, display=len(PALETTE_NAMES), midich=17, clock=2, vel=4, quant=len(QUANTS), metro=3, countin=3,
                    grid=len(GRIDS), xfmt=4, xwhat=2, xfiles=2, xtail=2, xgrid=2)
        for k, n in lims.items():
            if not 0 <= self.ui[k] < n:
                self.ui[k] = UI_DEFAULTS[k]
        self.ui["volume"] = clamp(self.ui["volume"], 0.0, 1.0)

    def save_settings(self):
        self.save_t = 0.0
        d = dict(self.ui)
        if self.ui["output"] == BRICK_OUT and getattr(self, "keep_output", None):
            d["output"] = self.keep_output
        try:
            write_json(SETTINGS_FILE, d)
        except OSError as e:
            print("settings not saved:", e, flush=True)

    def slot_file(self, i):
        return os.path.join(PROJECTS_DIR, f"P{i:02d}.json")

    def slot_info(self):
        out = {}
        for i in range(NSLOT):
            p = self.slot_file(i)
            if os.path.exists(p):
                try:
                    with open(p) as f:
                        s = json.load(f)["song"]
                    out[i] = (str(s["name"])[:NAME_MAX], self.length_text(song_bars(check_song(s)), int(s["bpm"])))
                except Exception:
                    out[i] = ("(DAMAGED FILE)", "")
        return out

    @staticmethod
    def length_text(bars, bpm):
        s = int(round(bars * 4 * 60 / bpm))
        return f"{s // 60}:{s % 60:02d}"

    def load_start(self):
        """The work as you left it (current.json), or the demo the very first time."""
        os.makedirs(PROJECTS_DIR, exist_ok=True)
        try:
            with open(CURRENT_FILE) as f:
                d = json.load(f)
            self.song, self.slot, self.edited = check_song(d["song"]), int(d["slot"]) % NSLOT, bool(d["edited"])
            return
        except FileNotFoundError:
            pass
        except Exception as e:
            print("current song not readable:", e, flush=True)
        demo = os.path.join(HERE, "demo.json")
        try:
            if not os.path.exists(self.slot_file(0)) and os.path.exists(demo):
                shutil.copyfile(demo, self.slot_file(0))
            with open(self.slot_file(0)) as f:
                self.song = check_song(json.load(f)["song"])
        except Exception as e:
            print("no demo:", e, flush=True)
            self.song = new_song()

    def save_current(self):
        self.cur_t = 0.0
        try:
            write_json(CURRENT_FILE, dict(version=1, slot=self.slot, edited=self.edited, song=song_json(self.song)))
        except OSError as e:
            print("current song not saved:", e, flush=True)
            self.show_toast("SD CARD: CAN'T SAVE", 3)

    def changed(self, notes=False):
        """The song changed: header *, autosave in 3 s, new notes to the engine."""
        self.edited = True
        self.version += 1
        self.cur_t = self.cur_t or time.time() + 3
        self.dirty = True
        if notes:
            self.push_song()

    def ui_changed(self):
        self.save_t = time.time() + 2
        self.dirty = True

    def open_song(self, song, slot, edited=False):
        self.stop()
        self.song, self.slot, self.edited = song, slot, edited
        self.undo, self.open_notes = [], {}
        self.cbar = self.bar0 = self.e_tick = 0
        self.version += 1
        self.push_song()
        self.push_setup()
        self.push_tracks()
        self.save_current()
        self.dirty = True

    def open_slot(self, i):
        try:
            with open(self.slot_file(i)) as f:
                s = check_song(json.load(f)["song"])
        except Exception as e:
            print(f"P{i:02d} not opened:", e, flush=True)
            self.show_toast("THIS PROJECT CAN'T BE OPENED", 3)
            return
        self.open_song(s, i)
        self.show_toast(f"P{i:02d}  {s['name']}")

    def save_slot(self, i, name=None):
        if name:
            self.song["name"] = name
        try:
            write_json(self.slot_file(i), dict(version=1, app=VERSION, song=song_json(self.song)))
        except OSError as e:
            self.show_toast("NOT SAVED: SD CARD FULL?", 3)
            print("save failed:", e, flush=True)
            return False
        self.slot, self.edited = i, False
        self.save_current()
        self.show_toast(f"SAVED TO P{i:02d}  {self.song['name']}")
        return True

    def save_now(self, after=None):
        """SAVE: over the open project; a new song (no file yet) asks for a slot and a name."""
        if os.path.exists(self.slot_file(self.slot)):
            if self.save_slot(self.slot) and after:
                after()
        else:
            self.slots_dialog("save", after)

    def guard(self, go):
        """Changes not saved? Ask first."""
        if not self.edited:
            go()
            return
        self.menu("SONG NOT SAVED", [("SAVE FIRST", lambda: self.save_now(go)), ("DON'T SAVE", go), ("CANCEL", None)])

    def new_project(self):
        used = [i for i in range(NSLOT) if os.path.exists(self.slot_file(i))]
        free = next((i for i in range(NSLOT) if i not in used), 0)
        self.open_song(new_song(), free)
        self.page = 0
        self.show_toast("NEW SONG")

    def slots_dialog(self, mode, after=None):
        info = self.slot_info()
        idx = self.slot
        if mode == "save" and self.slot in info:
            idx = next((i for i in range(NSLOT) if i not in info), self.slot)
        self.dialog = dict(kind="slots", mode=mode, idx=idx, info=info, after=after)
        self.dirty = True

    def slots_button(self, btn):
        d = self.dialog
        if btn in ("up", "down"):
            d["idx"] = (d["idx"] + (1 if btn == "down" else -1)) % NSLOT
        elif btn in ("left", "right", "l2", "r2"):
            d["idx"] = int(clamp(d["idx"] + (10 if btn in ("right", "r2") else -10), 0, NSLOT - 1))
        elif btn == "b":
            self.dialog = None
        elif btn == "x" and d["mode"] == "open" and d["idx"] in d["info"]:
            i = d["idx"]

            def really():
                try:
                    os.remove(self.slot_file(i))
                    if i == self.slot:
                        self.edited = True
                        self.save_current()
                except OSError:
                    self.show_toast("NOT DELETED", 3)
                self.slots_dialog("open")
                self.dialog["idx"] = i
            self.confirm(f"DELETE P{i:02d}?", [d["info"][i][0], "THERE IS NO WAY BACK"], really,
                         on_no=lambda: self.slots_dialog("open"), yes="DELETE")
        elif btn == "a":
            i, after = d["idx"], d["after"]
            if d["mode"] == "open":
                if i in d["info"]:
                    self.dialog = None
                    self.guard(lambda: self.open_slot(i))
                return

            def named(name):
                if self.save_slot(i, name) and after:
                    after()

            def ask():
                self.ask_name("NAME THE SONG", self.song["name"], named, allow_space=True)
            if i in d["info"] and i != self.slot:
                self.confirm(f"OVERWRITE P{i:02d}?", [d["info"][i][0]], ask, on_no=lambda: self.slots_dialog("save", after), yes="OVERWRITE")
            else:
                ask()

    # ---------- to the engine
    def push_song(self):
        rows, ctl = [], []
        for i, t in enumerate(self.song["tracks"]):
            rows += [(n[0], n[1], i, n[2], n[3], n[4]) for n in t["notes"]]
            ctl += [(c[0], i, c[1], c[2]) for c in t["ctl"]]
        rows.sort()
        ctl.sort()
        a = np.array(rows, np.int32).reshape(-1, 6)
        c = np.array(ctl, np.int32).reshape(-1, 4)
        a, c = np.ascontiguousarray(a), np.ascontiguousarray(c)
        self.engine.lib.eng_song(self.engine.h, a.ctypes.data, len(a), c.ctypes.data, len(c), song_bars(self.song) * BAR)

    def push_setup(self):
        s, u = self.song, self.ui
        self.engine.lib.eng_setup(self.engine.h, float(s["bpm"]), BEATS, s["loop"][0], s["loop"][1] * BAR, s["loop"][2] * BAR,
                                  u["metro"], u["clock"], u["volume"] ** 2 * 0.97)
        self.push_fx()

    def push_fx(self):
        """MOD, DELAY and REVERB settings; the delay follows the tempo (also the MIDI clock's)."""
        f = self.song["fx"]
        bpm = round(self.engine.s["bpm"]) if self.engine.s.get("ext") else self.song["bpm"]
        key = (tuple(f.values()), bpm)
        if key == self.fx_sent:
            return
        self.fx_sent = key
        p, on = fx_arrays(f, clamp(bpm, 40, 240))
        a, b = np.array(p, np.float32), np.array(on, np.int32)
        self.engine.lib.eng_fx(self.engine.h, a.ctypes.data, a.shape[1], b.ctypes.data, f["dly_rev"])

    def load_sound(self, key):
        self.engine.lib.eng_prefault(self.engine.h, *key)
        self.loaded.add(key)

    def _loader(self):
        """Background: reads the sounds the tracks need, one at a time."""
        while True:
            key = self.lq.get()
            if key not in self.loaded:
                t0 = time.time()
                n = self.engine.lib.eng_prefault(self.engine.h, *key)
                self.loaded.add(key)
                print(f"sounds: {key} {self.pnames.get(key, '?')} {n / 1e6:.1f} MB in {time.time() - t0:.2f} s", flush=True)
            self.push_tracks()
            self.dirty = True

    def loading(self):
        return any((t["bank"], t["prog"]) not in self.loaded for t in self.song["tracks"])

    def push_tracks(self):
        with self.lock:
            solo = any(t["solo"] for t in self.song["tracks"])
            v = []
            for i, t in enumerate(self.song["tracks"]):
                key = (t["bank"], t["prog"])
                if key in self.loaded:
                    self.shown[i] = key
                else:
                    self.lq.put(key)
                b, p = self.shown.get(i, key)
                v += [b, p, t["vol"], t["pan"], t["mod"], t["dly"], t["rev"], int(bool(t["solo"]) if solo else not t["mute"])]
            if v != self.track_sent:
                self.track_sent = v
                a = np.array(v, np.int32)
                self.engine.lib.eng_tracks(self.engine.h, a.ctypes.data)

    # ---------- transport and recording
    @property
    def playing(self):
        return self.engine.s["playing"] > 0

    @property
    def recording(self):
        return self.engine.s["recording"] > 0

    def start_pos(self):
        on, a, b = self.song["loop"]
        return (self.cbar if not on or a <= self.cbar < b else a) * BAR

    def go(self, rec=False, pos=None):
        count = self.ui["countin"] * BAR if rec else 0
        self.open_notes, self.held_off, self.pedal = {}, {}, {}
        self.rec_snap = False
        self.last_rec = {}
        self.follow = True
        self.push_song()
        pos = self.start_pos() if pos is None else pos
        self.rec_from = pos
        self.engine.lib.eng_play(self.engine.h, float(pos), float(count), int(rec))
        self.engine.refresh()
        self.dirty = True

    def stop(self):
        if self.playing:
            self.drain()
            pos = self.engine.lib.eng_heard(self.engine.h) if hasattr(self.engine.lib, "eng_heard") else self.engine.s["pos"]
            for k in list(self.open_notes):
                self.close_note(k, pos, self.engine.s["pass"])
            self.engine.lib.eng_stop(self.engine.h)
            self.engine.refresh()
            if self.cur_t:
                self.cur_t = time.time()
        self.dirty = True

    def toggle_play(self):
        self.stop() if self.playing else self.go()

    def toggle_rec(self):
        if not self.playing:
            self.go(rec=True)
        elif self.recording:
            self.drain()
            for k in list(self.open_notes):
                self.close_note(k, self.engine.s["pos"], self.engine.s["pass"])
            self.engine.lib.eng_record(self.engine.h, 0)
        else:
            self.rec_snap = False
            self.rec_from = 0
            self.last_rec = {}
            self.engine.lib.eng_record(self.engine.h, 1)
        self.engine.refresh()
        self.dirty = True

    def snap_undo(self):
        """Before a change: remember the notes (20 steps)."""
        self.undo.append([copy.deepcopy(t["notes"]) for t in self.song["tracks"]] + [[copy.deepcopy(t["ctl"]) for t in self.song["tracks"]]])
        del self.undo[:-20]

    def do_undo(self):
        if not self.undo:
            self.show_toast("NOTHING TO UNDO")
            return
        self.open_notes = {}
        u, self.rec_snap = self.undo.pop(), False
        for i, t in enumerate(self.song["tracks"]):
            t["notes"], t["ctl"] = u[i], u[NT][i]
        self.changed(notes=True)
        self.show_toast("UNDONE")

    def take_start(self):
        if not self.rec_snap:
            self.rec_snap = True
            self.snap_undo()

    def drain(self):
        """Notes and controllers recorded by the engine since the last look."""
        got = False
        for tick, tr, ty, a, b, pas in self.engine.poll():
            if tick < self.rec_from:                           # during the count-in: only a note just before the start counts
                if ty == 1 and self.rec_from - tick < PPQ / 2:
                    tick = self.rec_from
                elif ty == 1:
                    continue
                else:
                    tick = max(tick, self.rec_from)
            if ty == 1:
                self.open_notes[(tr, a)] = (tick, b, pas)
                self.held_off.pop((tr, a), None)
            elif ty == 0:
                if self.pedal.get(tr):
                    self.held_off[(tr, a)] = 1                 # pedal down: the note goes on
                else:
                    got |= self.close_note((tr, a), tick, pas)
            elif a == 64:
                self.pedal[tr] = b >= 64
                if b < 64:
                    for k in [k for k in self.held_off if k[0] == tr]:
                        del self.held_off[k]
                        got |= self.close_note(k, tick, pas)
            else:
                self.take_start()
                ctl = self.song["tracks"][tr]["ctl"]
                t = max(0, int(tick))
                last = self.last_rec.get((tr, a))
                lo = last if last is not None and last <= t else t - 1
                ctl[:] = [c for c in ctl if c[1] != a or not lo < c[0] <= t]      # a new move replaces the old one
                ctl.append([t, a, b])
                ctl.sort()
                self.last_rec[(tr, a)] = t
                got = True
        if got:
            self.changed(notes=True)

    def close_note(self, key, tick, pas):
        if key not in self.open_notes:
            return False
        t0, vel, p0 = self.open_notes.pop(key)
        self.take_start()
        on, a, b = self.song["loop"]
        l0, l1 = a * BAR, b * BAR
        if pas != p0 or tick < t0:                              # held over the end of the loop
            tick = l1 if on else t0 + 1
        ln = max(20, int(round(tick - t0)))
        q = QUANTS[self.ui["quant"]][1]
        t = int(round(t0 / q) * q) if q else int(round(t0))
        skip = int(p0)
        if on and l0 <= t0 < l1 and t >= l1:                    # played a little early for the next round
            t = l0
            skip = int(p0) + 1
        t = clamp(t, 0, MAX_BARS * BAR - 1)
        notes = self.song["tracks"][key[0]]["notes"]
        notes[:] = [n for n in notes if not (n[0] == t and n[2] == key[1])]
        notes.append([t, ln, key[1], vel, skip])
        notes.sort()
        self.changed(notes=True)
        return True

    # ---------- live playing
    def vel_curve(self, v):
        c = self.ui["vel"]
        x = v / 127
        return 100 if c == 3 else max(1, int(round(127 * (x ** 0.6 if c == 1 else x ** 1.6 if c == 2 else x))))

    def live_note(self, p, vel):
        """From the MIDI thread, the pads and the editor."""
        if vel > 0:
            if p in self.live:
                self.engine.note(self.live[p], p, 0)
            self.live[p] = self.tr
            self.engine.note(self.tr, p, vel)
        else:
            t = self.live.pop(p, None)
            if t is not None:
                self.engine.note(t, p, 0)
        self.dirty = True

    def audition(self, notes, secs=0.35):
        """A short test note (editor, sound list); never recorded."""
        if self.playing:
            return
        for p in notes:
            self.engine.note(self.tr, p, 100)
            self.jobs.append((time.time() + secs, self.tr, p))

    def is_drum(self, i=None):
        return self.song["tracks"][self.tr if i is None else i]["bank"] >= 128

    def pad_pitch(self, btn):
        k = PADS.index(btn)
        if self.is_drum():
            return DRUM_BANKS[self.kbank][k][0]
        sc = SCALES[self.song["scale"]][1]
        return clamp(12 * (self.octave + k // len(sc)) + self.song["key"] + sc[k % len(sc)], 0, 127)

    def chord_name(self):
        ps = sorted(p for p, t in list(self.live.items()) if t == self.tr)
        if len(ps) < 3:
            return " ".join(note_name(p) for p in ps)
        pcs = sorted({p % 12 for p in ps})
        for root in [ps[0] % 12] + pcs:
            n = CHORDS.get(tuple(sorted((p - root) % 12 for p in pcs)))
            if n:
                return f"{NOTE_NAMES[root]} {n}" + (f"/{NOTE_NAMES[ps[0] % 12]}" if ps[0] % 12 != root else "")
        return " ".join(NOTE_NAMES[p] for p in pcs[:5])

    # ---------- bars
    def bar_range(self):
        on, a, b = self.song["loop"]
        return (a, b) if on else (self.cbar, self.cbar + 1)

    def bars_menu(self):
        a, b = self.bar_range()
        rng = f"BAR {a + 1}" if b == a + 1 else f"BARS {a + 1}-{b}"
        items = [("COPY THIS TRACK", lambda: self.copy_bars(a, b, [self.tr])), ("COPY ALL TRACKS", lambda: self.copy_bars(a, b, range(NT)))]
        if self.clip:
            n = self.clip["bars"]
            items.append((f"PASTE {n} BAR{'S' if n > 1 else ''} AT BAR {self.cbar + 1}", self.paste))
        items += [("REPEAT RIGHT AFTER", lambda: self.repeat_bars(a, b)), ("CLEAR THESE BARS" if b > a + 1 else "CLEAR THIS BAR", lambda: self.clear_bars(a, b, [self.tr])),
                  ("CLEAR WHOLE TRACK", self.clear_track),
                  ("DELETE BARS, ALL TRACKS", lambda: self.delete_bars(a, b)), ("INSERT EMPTY BARS HERE", lambda: self.insert_bars(b - a)),
                  ("LOOP OFF" if self.song["loop"][0] else "LOOP ON", self.toggle_loop), ("UNDO", self.do_undo)]
        self.menu(f"{rng}  T{self.tr + 1} {self.short_name(self.song['tracks'][self.tr], 12)}", items)

    def toggle_loop(self):
        lp = self.song["loop"]
        lp[0] ^= 1
        if lp[0] and not lp[1] <= self.cbar < lp[2]:
            lp[1:] = [self.cbar, self.cbar + 1]
        self.changed()
        self.push_setup()

    def set_loop(self, end):
        """L2 = the loop starts at this bar, R2 = it ends with it. Again on the same bar: loop off."""
        lp, c = self.song["loop"], self.cbar
        if not lp[0]:
            lp[:] = [1, c, c + 1]
        elif end:
            if lp[2] == c + 1:
                lp[0] = 0
            else:
                lp[2] = c + 1
                lp[1] = min(lp[1], c)
        elif lp[1] == c:
            lp[0] = 0
        else:
            lp[1] = c
            lp[2] = max(lp[2], c + 1)
        self.changed()
        self.push_setup()
        self.show_toast(f"LOOP {lp[1] + 1}-{lp[2]}" if lp[0] else "LOOP OFF", 1)

    def cut_range(self, t, a, b):
        """Take the notes that start in ticks a..b out of a track; longer notes from before are cut at a."""
        for n in t["notes"]:
            if n[0] < a < n[0] + n[1]:
                n[1] = a - n[0]
        t["notes"] = [n for n in t["notes"] if not a <= n[0] < b]
        t["ctl"] = [c for c in t["ctl"] if not a <= c[0] < b]

    def copy_bars(self, a, b, tracks):
        a, e = a * BAR, b * BAR
        self.clip = dict(bars=b - a // BAR, tracks={})
        for i in tracks:
            t = self.song["tracks"][i]
            self.clip["tracks"][i] = ([[n[0] - a, min(n[1], e - n[0]), n[2], n[3]] for n in t["notes"] if a <= n[0] < e],
                                      [[c[0] - a, c[1], c[2]] for c in t["ctl"] if a <= c[0] < e])
        self.show_toast("COPIED: MOVE AND PRESS X TO PASTE", 2.5)

    def put_clip(self, clip, bar):
        one = len(clip["tracks"]) == 1                          # one track copied: it goes on the selected track
        e = min(MAX_BARS, bar + clip["bars"]) * BAR
        for i, (notes, ctl) in clip["tracks"].items():
            t = self.song["tracks"][self.tr if one else i]
            self.cut_range(t, bar * BAR, e)
            t["notes"] = sorted(t["notes"] + [[n[0] + bar * BAR, n[1], n[2], n[3], 0] for n in notes if n[0] + bar * BAR < e])
            t["ctl"] = sorted(t["ctl"] + [[c[0] + bar * BAR, c[1], c[2]] for c in ctl if c[0] + bar * BAR < e])

    def paste(self):
        self.snap_undo()
        self.put_clip(self.clip, self.cbar)
        self.cbar = min(MAX_BARS - 1, self.cbar + self.clip["bars"])
        self.changed(notes=True)

    def repeat_bars(self, a, b):
        if b + (b - a) > MAX_BARS:
            return
        keep = self.clip
        self.snap_undo()
        self.copy_bars(a, b, [self.tr])
        self.put_clip(self.clip, b)
        self.clip = keep
        self.cbar = b
        self.changed(notes=True)
        self.show_toast(f"REPEATED AT BAR {b + 1}", 1.5)

    def clear_bars(self, a, b, tracks):
        self.snap_undo()
        for i in tracks:
            self.cut_range(self.song["tracks"][i], a * BAR, b * BAR)
        self.changed(notes=True)

    def clear_track(self):
        """All the notes, bend and mod wheel of the selected track; its sound and its mix stay."""
        t = self.song["tracks"][self.tr]
        if not t["notes"] and not t["ctl"]:
            self.show_toast("THIS TRACK IS EMPTY")
            return
        self.snap_undo()
        t["notes"], t["ctl"] = [], []
        self.changed(notes=True)
        self.show_toast(f"TRACK {self.tr + 1} CLEARED")

    def delete_bars(self, a, b):
        self.snap_undo()
        d = (b - a) * BAR
        for t in self.song["tracks"]:
            self.cut_range(t, a * BAR, b * BAR)
            for x in t["notes"] + t["ctl"]:
                if x[0] >= b * BAR:
                    x[0] -= d
        self.changed(notes=True)

    def insert_bars(self, n):
        c, d = self.cbar * BAR, n * BAR
        self.snap_undo()
        for t in self.song["tracks"]:
            for x in t["notes"]:
                if x[0] < c < x[0] + x[1]:
                    x[1] = c - x[0]
            for x in t["notes"] + t["ctl"]:
                if x[0] >= c:
                    x[0] += d
            t["notes"] = [x for x in t["notes"] if x[0] < MAX_BARS * BAR]
            t["ctl"] = [x for x in t["ctl"] if x[0] < MAX_BARS * BAR]
        self.changed(notes=True)

    # ---------- sound browser
    def open_browser(self):
        t = self.song["tracks"][self.tr]
        fam = 16 if t["bank"] >= 128 else t["prog"] // 8
        idx = next((i for i, (_, v) in enumerate(self.fam[fam]) if any((b, p) == (t["bank"], t["prog"]) for b, p, _ in v)), 0)
        self.browser = dict(fam=fam, idx=idx, back=(t["bank"], t["prog"]), rev=t["rev"])
        self.dirty = True

    def set_sound(self, bank, prog):
        t = self.song["tracks"][self.tr]
        if (bank >= 128) != (t["bank"] >= 128) and t["rev"] in (16, 45):
            t["rev"] = 16 if bank >= 128 else 45
        t["bank"], t["prog"] = bank, prog
        self.changed()
        self.push_tracks()

    def browser_button(self, btn):
        d = self.browser
        rows = self.fam[d["fam"]]
        t = self.song["tracks"][self.tr]
        if btn in ("left", "right"):
            d["fam"] = (d["fam"] + (1 if btn == "right" else -1)) % len(self.fam)
            d["idx"] = 0
        elif btn in ("up", "down"):
            d["idx"] = (d["idx"] + (1 if btn == "down" else -1)) % len(rows)
        elif btn in ("l2", "r2"):
            v = rows[d["idx"]][1]
            k = next((i for i, x in enumerate(v) if x[:2] == (t["bank"], t["prog"])), 0)
            self.set_sound(*v[(k + (1 if btn == "r2" else -1)) % len(v)][:2])
            return
        elif btn in ("x", "y"):
            self.audition([42, 38, 36] if self.is_drum() else [57, 60, 64] if btn == "x" else [45], 0.6)
            return
        elif btn == "a":
            self.browser = None
            self.dirty = True
            return
        elif btn == "b":
            self.browser = None
            self.set_sound(*d["back"])
            t["rev"] = d["rev"]
            self.push_tracks()
            return
        else:
            return
        self.set_sound(*self.fam[d["fam"]][d["idx"]][1][0][:2])

    # ---------- note editor
    def grid(self):
        return GRIDS[self.ui["grid"]][1]

    def note_at(self, tick, pitch):
        for n in self.song["tracks"][self.tr]["notes"]:
            if n[2] == pitch and n[0] <= tick < n[0] + max(n[1], 1):
                return n
        for n in self.song["tracks"][self.tr]["notes"]:          # off the grid but inside this step
            if n[2] == pitch and tick <= n[0] < tick + self.grid():
                return n
        return None

    def edit_open(self):
        self.page = 2
        self.e_tick = self.cbar * BAR
        ps = [n[2] for n in self.song["tracks"][self.tr]["notes"]]
        near = [n[2] for n in self.song["tracks"][self.tr]["notes"] if self.e_tick <= n[0] < self.e_tick + 2 * BAR] or ps
        if near:
            self.e_pitch = sorted(near)[len(near) // 2]
        elif self.is_drum():
            self.e_pitch = 38
        self.e_top = self.e_pitch + 8

    def edit_button(self, btn, repeat):
        g = self.grid()
        notes = self.song["tracks"][self.tr]["notes"]
        arrows = {"left": (-1, 0), "right": (1, 0), "up": (0, 1), "down": (0, -1)}
        if btn in arrows:
            dx, dy = arrows[btn]
            n = self.note_at(self.e_tick, self.e_pitch)
            mod = "b" if "b" in self.held else "y" if "y" in self.held else None
            if mod:
                self.used.add(mod)
                if n is None:
                    return
                if not repeat and not (mod == "b" and dy):
                    self.snap_undo()
                if mod == "b":
                    if dx:
                        n[1] = max(g // 2 if n[1] <= g and dx < 0 else g, n[1] + dx * g)
                        self.e_len = n[1]
                    else:
                        n[3] = self.e_vel = int(clamp(n[3] + dy * 5, 1, 127))
                else:
                    n[0] = int(clamp(n[0] + dx * g, 0, MAX_BARS * BAR - 1))
                    n[2] = int(clamp(n[2] + dy, 0, 127))
                    n[4] = 0
                    self.e_tick = n[0] // g * g
                    self.e_pitch = n[2]
                    notes.sort()
                    if dy:
                        self.audition([n[2]], 0.2)
                self.changed(notes=True)
            else:
                self.e_tick = int(clamp((self.e_tick // g + dx) * g, 0, MAX_BARS * BAR - g))
                self.e_pitch = int(clamp(self.e_pitch + dy, 0, 127))
        elif btn == "a":
            n = self.note_at(self.e_tick, self.e_pitch)
            self.snap_undo()
            if n:
                notes.remove(n)
                self.e_len, self.e_vel = n[1], n[3]
            else:
                notes.append([self.e_tick, max(self.e_len or g, 20), self.e_pitch, self.e_vel, 0])
                notes.sort()
                self.audition([self.e_pitch])
            self.changed(notes=True)
        elif btn in ("l2", "r2"):
            b = self.e_tick // BAR + (1 if btn == "r2" else -1)
            self.e_tick = int(clamp(b, 0, MAX_BARS - 1)) * BAR + self.e_tick % BAR
        elif btn == "x":
            b = self.e_tick // BAR
            items = [(f"GRID {n}" + ("  *" if i == self.ui["grid"] else ""), lambda i=i: self.set_grid(i)) for i, (n, _) in enumerate(GRIDS)]
            self.menu(f"BAR {b + 1}", [(f"QUANTIZE THIS BAR TO {GRIDS[self.ui['grid']][0]}", lambda: self.quantize(b, b + 1)),
                                       ("QUANTIZE THE WHOLE TRACK", lambda: self.quantize(0, MAX_BARS)),
                                       ("CLEAR THIS BAR", lambda: self.clear_bars(b, b + 1, [self.tr])), ("UNDO", self.do_undo)] + items)
        self.dirty = True

    def set_grid(self, i):
        self.ui["grid"] = i
        self.e_tick = self.e_tick // self.grid() * self.grid()
        self.e_len = 0
        self.ui_changed()

    def quantize(self, a, b):
        g = self.grid()
        self.snap_undo()
        for n in self.song["tracks"][self.tr]["notes"]:
            if a * BAR <= n[0] < b * BAR:
                n[0] = min(int(round(n[0] / g) * g), MAX_BARS * BAR - 1)
                n[4] = 0
        self.song["tracks"][self.tr]["notes"].sort()
        self.changed(notes=True)
        self.show_toast(f"QUANTIZED TO {GRIDS[self.ui['grid']][0]}")

    # ---------- MIX and SET
    def mix_button(self, btn):
        t = self.song["tracks"][self.tr]
        key = ("pan", "mod", "dly", "rev", "vol")[self.mrow]
        if btn in ("left", "right") and "a" in self.held:
            t[key] = int(clamp(t[key] + (1 if btn == "right" else -1) * (2 if key != "pan" else 1), 0, 127))
        elif btn in ("l2", "r2"):
            t[key] = int(clamp(t[key] + (10 if btn == "r2" else -10), 0, 127))
        elif btn in ("left", "right"):
            self.tr = (self.tr + (1 if btn == "right" else -1)) % NT
            self.dirty = True
            return
        elif btn in ("up", "down"):
            self.mrow = (self.mrow + (1 if btn == "down" else -1)) % 5
            self.dirty = True
            return
        elif btn == "y":
            t["mute"] ^= 1
        elif btn == "x":
            t["solo"] ^= 1
        else:
            return
        self.changed()
        self.push_tracks()

    def set_key(self):
        return (SET_LEFT, SET_RIGHT)[self.scol][self.srow]

    def set_text(self, k):
        u, s = self.ui, self.song
        if k in ("open", "save", "saveas", "new"):
            return ">"
        return {"name": lambda: s["name"], "export": lambda: ">", "bpm": lambda: "MIDI CLOCK" if self.engine.s["ext"] else f"{s['bpm']} BPM",
                "key": lambda: NOTE_NAMES[s["key"]], "scale": lambda: SCALES[s["scale"]][0], "quant": lambda: QUANTS[u["quant"]][0],
                "metro": lambda: METROS[u["metro"]], "countin": lambda: ["OFF", "1 BAR", "2 BARS"][u["countin"]],
                "midiin": lambda: f"{len(self.midi.devices)} CONNECTED" if self.midi.devices else "NONE",
                "midich": lambda: "ALL" if not u["midich"] else str(u["midich"]), "clock": lambda: ["INTERNAL", "FROM MIDI"][u["clock"]],
                "vel": lambda: VELS[u["vel"]], "output": self.output_label, "latency": lambda: LATENCY_NAMES[u["latency"]],
                "volume": lambda: f"{round(u['volume'] * 100)}%", "display": lambda: PALETTE_NAMES[u["display"]]}[k]()

    def set_change(self, d):
        k, u, s = self.set_key(), self.ui, self.song
        sign = 1 if d > 0 else -1
        if k == "bpm":
            s["bpm"] = int(clamp(s["bpm"] + d, 40, 240))
        elif k == "key":
            s["key"] = (s["key"] + sign) % 12
        elif k == "scale":
            s["scale"] = (s["scale"] + sign) % len(SCALES)
        elif k in ("quant", "metro", "countin", "midich", "clock", "vel", "latency", "display"):
            n = dict(quant=len(QUANTS), metro=3, countin=3, midich=17, clock=2, vel=4, latency=3, display=len(PALETTE_NAMES))[k]
            u[k] = (u[k] + sign) % n
            if k == "latency":
                self.engine.lib.eng_set_buffer(self.engine.h, LATENCY_FRAMES[u[k]])
            elif k == "display":
                self.lcd = self.make_lcd()
        elif k == "volume":
            self.change_volume(sign * (2 if abs(d) > 1 else 1), toast=False)
            return
        elif k == "output":
            devs = [x for _, x in self.outputs]
            i = devs.index(u["output"]) if u["output"] in devs else 0
            u["output"] = devs[(i + sign) % len(devs)]
            self.keep_output = None
            self.engine.set_output(u["output"])
        else:
            return
        if k in ("bpm", "key", "scale"):
            self.changed()
        else:
            self.ui_changed()
        self.push_setup()

    def change_volume(self, steps, toast=True):
        """The console's volume keys, as in the other apps: 5% steps, remembered, not in the exports."""
        self.ui["volume"] = round(clamp(self.ui["volume"] + 0.05 * steps, 0.0, 1.0), 2)
        self.ui_changed()
        self.push_setup()
        if toast:
            self.show_toast(f"VOLUME {round(self.ui['volume'] * 100)}%", 1.2)

    # ---------- FX page
    def fx_rows(self):
        """(section, key, name, value) of the rows shown now: MOD and DELAY on the left, REVERB on the right."""
        f = self.song["fx"]
        pc = lambda v: f"{v * 100:.0f}%"
        rows = [("MOD", "mod_type", "TYPE", MOD_TYPES[f["mod_type"]])]
        if f["mod_type"]:
            rows += [("MOD", "mod_rate", "RATE", f"{f['mod_rate']:.2f} HZ"), ("MOD", "mod_depth", "DEPTH", pc(f["mod_depth"])),
                     ("MOD", "mod_color", "SPREAD" if f["mod_type"] < 3 else "FEEDBACK", pc(f["mod_color"]))]
        rows.append(("DELAY", "dly_type", "TYPE", DLY_TYPES[f["dly_type"]]))
        if f["dly_type"]:
            rows += [("DELAY", "dly_sync", "TIME", SYNCS[f["dly_sync"]][0]), ("DELAY", "dly_fb", "FEEDBACK", pc(f["dly_fb"]))]
            if f["dly_type"] != 4:
                rows.append(("DELAY", "dly_mode", "MODE", DLY_MODES[f["dly_mode"]]))
            h = f["dly_hicut"]
            rows += [("DELAY", "dly_color", ["", "DIFFUSE", "AGE", "AGE", "R RATIO", "DIFFUSE", "OCTAVE"][f["dly_type"]], pc(f["dly_color"])),
                     ("DELAY", "dly_hicut", "HI CUT", "OFF" if h >= 19900 else f"{h / 1000:.1f} KHZ"),
                     ("DELAY", "dly_rev", "TO REVERB", pc(f["dly_rev"]))]
        rows.append(("REVERB", "rev_type", "TYPE", REV_TYPES[f["rev_type"]]))
        if f["rev_type"]:
            lo = f["rev_locut"]
            rows += [("REVERB", "rev_decay", "DECAY", pc(f["rev_decay"])), ("REVERB", "rev_pre", "PRE-DELAY", f"{f['rev_pre'] * 1000:.0f} MS"),
                     ("REVERB", "rev_damp", "DAMPING", pc(f["rev_damp"])), ("REVERB", "rev_locut", "LO CUT", "OFF" if lo <= 21 else f"{lo:.0f} HZ"),
                     ("REVERB", "rev_color", {5: "SHIMMER", 6: "BLOOM"}.get(f["rev_type"], "DIFFUSE"), pc(f["rev_color"]))]
            if f["rev_type"] == 5:
                rows.append(("REVERB", "rev_shift", "INTERVAL", SHIFTS[f["rev_shift"]][1]))
        return rows

    def fx_button(self, btn):
        f, rows = self.song["fx"], self.fx_rows()
        self.frow = min(self.frow, len(rows) - 1)
        if btn in ("up", "down"):
            self.frow = (self.frow + (1 if btn == "down" else -1)) % len(rows)
        elif btn == "y":                                        # next effect
            order = ["MOD", "DELAY", "REVERB"]
            nxt = order[(order.index(rows[self.frow][0]) + 1) % 3]
            self.frow = next(i for i, r in enumerate(rows) if r[0] == nxt)
        elif btn in ("left", "right", "l2", "r2"):
            k, big = rows[self.frow][1], btn in ("l2", "r2")
            s = 1 if btn in ("right", "r2") else -1
            lo, hi = FX_LIMITS[k]
            if isinstance(FX_DEFAULTS[k], int):
                f[k] = (f[k] + s) % (hi + 1) if k != "dly_sync" else clamp(f[k] + s, lo, hi)
            elif k in ("mod_rate", "dly_hicut", "rev_locut"):
                f[k] = round(clamp(f[k] * math.exp(s * (0.25 if big else 0.06)), lo, hi), 3)
            else:
                f[k] = round(clamp(f[k] + s * (0.05 if k == "rev_pre" else 0.1) * (1 if big else 0.1 if k == "rev_pre" else 0.2), lo, hi), 3)
            self.changed()
            self.push_fx()

    def set_action(self):
        k = self.set_key()
        if k == "name":
            def done(n):
                self.song["name"] = n
                self.changed()
            self.ask_name("NAME THE SONG", self.song["name"], done, allow_space=True)
        elif k == "open":
            self.slots_dialog("open")
        elif k == "save":
            self.save_now()
        elif k == "saveas":
            self.slots_dialog("save")
        elif k == "new":
            self.guard(self.new_project)
        elif k == "export":
            self.dialog = dict(kind="export", row=0)
        elif k == "bpm":
            now = time.time()
            self.taps = [t for t in self.taps if now - t < 2.2 * len(self.taps) + 2.2 and now - self.taps[-1] < 2] + [now]
            self.taps = self.taps[-6:]
            if len(self.taps) >= 3:
                self.song["bpm"] = int(clamp(round(60 * (len(self.taps) - 1) / (self.taps[-1] - self.taps[0])), 40, 240))
                self.changed()
                self.push_setup()
            else:
                self.show_toast("TAP A IN TIME", 1)
        self.dirty = True

    # ---------- export
    def export_rows(self):
        u = self.ui
        f = u["xfmt"]
        rows = [("xfmt", "FORMAT", ["WAV", "MP3", "MIDI", "PDF SCORE"][f])]
        if f == 3:
            rows.append(("xtracks", "TRACKS", self.score_text()))
        if f < 2:
            rows.append(("xq", "QUALITY", (["48 KHZ 16 BIT", "48 KHZ 24 BIT"] if f == 0 else ["128 KBIT", "192 KBIT", "320 KBIT"])[u["xq"][f]]))
        a, b = self.song["loop"][1:]
        rows.append(("xwhat", "WHAT", ["WHOLE SONG", f"LOOP {a + 1}-{b}"][u["xwhat"]]))
        if f < 2:
            rows += [("xfiles", "FILES", ["ONE STEREO MIX", "ONE PER TRACK"][u["xfiles"]]), ("xtail", "REVERB TAIL", ["OFF", "ON"][u["xtail"]])]
        if f == 3:
            rows.append(("xgrid", "ROUND NOTES TO", ["1/8", "1/16"][u["xgrid"]]))
        return rows

    # PDF score: what every track puts on the paper (0 off, 1 notes, 2 chords, 3 both); the chords come from one track
    def score_modes(self):
        """The choice saved with the song, without the drum kits. Nothing chosen yet: the notes of the selected track."""
        tr = self.song["tracks"]
        sc = self.song["score"] or [int(i == self.tr) for i in range(NT)]
        return [0 if t["bank"] >= 128 else v for t, v in zip(tr, sc)]

    def score_text(self):
        m = self.score_modes()
        n = " ".join(str(i + 1) for i, v in enumerate(m) if v & 1)
        c = next((i + 1 for i, v in enumerate(m) if v & 2), 0)
        return (n + (f" + CHORDS {c}" if c else "") if n else f"CHORDS {c}" if c else "NONE")

    def score_button(self, btn):
        d = self.dialog
        if btn in ("up", "down"):
            d["trow"] = (d["trow"] + (1 if btn == "down" else -1)) % NT
        elif btn in ("left", "right"):
            i, m = d["trow"], self.score_modes()
            if self.song["tracks"][i]["bank"] >= 128:
                self.show_toast("NO SCORE FOR DRUM KITS")
                return
            m[i] = (m[i] + (1 if btn == "right" else -1)) % 4
            if m[i] & 2:
                m = [v if k == i else v & 1 for k, v in enumerate(m)]
            self.song["score"] = m
            self.changed()
        elif btn in ("a", "b"):
            d["pick"] = False
        elif btn == "start":
            self.export_go()

    def score_go(self, a, b):
        """Writes the PDF at once: even a long song takes about a second."""
        t0 = time.time()
        m = self.score_modes()
        if not any(m):
            self.show_toast("CHOOSE A TRACK FIRST")
            return
        name = self.export_name("pdf")
        try:
            import score
            r = score.make(self.song, m, [self.sound_name(t) for t in self.song["tracks"]], a, b, (240, 120)[self.ui["xgrid"]])
            if r is None:
                self.show_toast("NO NOTES IN THESE TRACKS")
                return
            with open(os.path.join(EXPORTS_DIR, name + ".pdf"), "wb") as f:
                f.write(r[0])
                f.flush()
                os.fsync(f.fileno())
            self.dialog = None
            self.show_toast(f"EXPORTED {name}.PDF, {r[1]} PAGE" + ("S" if r[1] > 1 else ""), 3)
            print(f"score: {name}.pdf, {r[1]} pages, tracks {m}, {time.time() - t0:.2f} s", flush=True)
        except OSError as e:
            self.show_toast("NOT EXPORTED: SD CARD FULL?", 3)
            print("score export:", e, flush=True)
        except Exception:
            import traceback
            self.show_toast("THE SCORE DIDN'T WORK. SEE LOG.TXT", 3)
            traceback.print_exc()
            sys.stderr.flush()

    def export_range(self):
        return tuple(v * BAR for v in self.song["loop"][1:]) if self.ui["xwhat"] else (0, song_bars(self.song) * BAR)

    def export_button(self, btn):
        d, u = self.dialog, self.ui
        rows = self.export_rows()
        if self.exporting:
            if btn == "b":
                self.exporting["cancel"] = True
                self.engine.lib.eng_export_cancel(self.engine.h)
            return
        if d.get("pick"):
            self.score_button(btn)
            return
        if u["xfmt"] == 3 and rows[d["row"]][0] == "xtracks" and btn in ("a", "left", "right"):
            d["pick"], d["trow"] = True, self.tr
        elif btn in ("up", "down"):
            d["row"] = (d["row"] + (1 if btn == "down" else -1)) % len(rows)
        elif btn in ("left", "right"):
            k, s = rows[d["row"]][0], 1 if btn == "right" else -1
            if k == "xq":
                q = list(u["xq"])
                q[u["xfmt"]] = (q[u["xfmt"]] + s) % (2 if u["xfmt"] == 0 else 3)
                u["xq"] = q
            else:
                u[k] = (u[k] + s) % (4 if k == "xfmt" else 2)
            self.ui_changed()
        elif btn == "b":
            self.dialog = None
        elif btn == "a" or btn == "start":
            self.export_go()

    def export_name(self, ext):
        base = "".join(c if c in NAME_CHARS else "_" for c in self.song["name"].strip()) or "SONG"
        k, name = 1, base
        while glob.glob(os.path.join(EXPORTS_DIR, glob.escape(name) + "*." + ext)) and any(
                os.path.basename(f)[:-len(ext) - 1].split("_T", 1)[0] == name for f in glob.glob(os.path.join(EXPORTS_DIR, "*." + ext))):
            k += 1
            name = f"{base}_{k}"
        return name

    def export_go(self):
        u = self.ui
        if not any(t["notes"] for t in self.song["tracks"]):
            self.show_toast("THE SONG IS EMPTY")
            return
        self.stop()
        os.makedirs(EXPORTS_DIR, exist_ok=True)
        a, b = self.export_range()
        if u["xfmt"] == 3:
            self.score_go(a, b)
            return
        ext = ["wav", "mp3", "mid"][u["xfmt"]]
        name = self.export_name(ext)
        if ext == "mid":
            try:
                with open(os.path.join(EXPORTS_DIR, name + ".mid"), "wb") as f:
                    f.write(midi_file(self.song, a, b, [f"T{i + 1} {self.sound_name(t)}" for i, t in enumerate(self.song["tracks"])]))
                    f.flush()
                    os.fsync(f.fileno())
                self.dialog = None
                self.show_toast(f"EXPORTED {name}.MID", 3)
            except OSError as e:
                self.show_toast("NOT EXPORTED: SD CARD FULL?", 3)
                print("midi export:", e, flush=True)
            return
        files = [(f"{name}.{ext}", -1)]
        if u["xfiles"]:
            files = [(f"{name}_T{i + 1}.{ext}", i) for i, t in enumerate(self.song["tracks"]) if any(a <= n[0] < b for n in t["notes"])]
        if not files:
            self.show_toast("NO NOTES IN THE LOOP")
            return
        self.exporting = dict(files=files, i=-1, a=a, b=b, t0=time.time(), cancel=False)
        self.export_step()

    def export_step(self):
        """Called from the main loop: starts the next file, or ends."""
        x, u, e = self.exporting, self.ui, self.engine
        if e.lib.eng_export_busy(e.h):
            return
        err = e.text("eng_export_error") if x["i"] >= 0 else ""
        if err or x["cancel"] or x["i"] + 1 >= len(x["files"]):
            self.exporting, self.dialog = None, None
            dt = time.time() - x["t0"]
            print(f"export: {x['files'][0][0]} ({len(x['files'])} files) in {dt:.1f} s err='{err}' cancel={x['cancel']}", flush=True)
            self.show_toast(err or ("EXPORT CANCELLED" if x["cancel"] else f"EXPORTED {x['files'][0][0].upper()}"
                                    + (f" +{len(x['files']) - 1}" if len(x["files"]) > 1 else "")), 3)
            return
        x["i"] += 1
        fn, solo = x["files"][x["i"]]
        f = u["xfmt"]
        q = (16, 24)[u["xq"][0]] if f == 0 else (128, 192, 320)[u["xq"][1]]
        if not e.lib.eng_export(e.h, os.path.join(EXPORTS_DIR, fn).encode(), f, q, x["a"], x["b"], solo, u["xtail"]):
            x["cancel"] = True

    # ---------- buttons
    def press(self, btn):
        now = time.time()
        for m in self.held:
            self.used.add(m) if m == "select" else None
        self.held[btn] = (now, now + 0.32)
        self.used.discard(btn)
        self.on_button(btn)

    def release_btn(self, btn):
        t0 = self.held.pop(btn, (time.time(), 0))[0]
        self.dirty = True
        if btn in self.pad_notes:
            self.live_note(self.pad_notes.pop(btn), 0)
        if self.dialog is None and btn not in self.used:
            if btn == "select" and time.time() - t0 < 0.45:
                self.toggle_rec()
            elif btn == "b" and self.page == 2 and self.browser is None and getattr(self, "b_down", False):
                self.page = 0
                self.cbar = self.e_tick // BAR
        if btn == "b":
            self.b_down = False
        self.used.discard(btn)

    def repeat_buttons(self):
        play = PAGES[self.page] == "PLAY" and self.dialog is None and self.browser is None
        now = time.time()
        for btn in ("up", "down", "left", "right", "vol_up", "vol_down"):
            if btn in self.held and now >= self.held[btn][1] and not (play and btn in PADS):
                self.held[btn] = (self.held[btn][0], now + 0.055)
                self.on_button(btn, repeat=True)

    def on_button(self, btn, repeat=False):
        self.dirty = True
        if btn in ("vol_up", "vol_down"):
            self.change_volume(1 if btn == "vol_up" else -1)
            return
        if self.dialog is not None:
            self.dialog_button(btn)
            return
        if btn == "select":
            return
        if btn == "start":
            if "select" not in self.held:
                self.toggle_play()
            return
        if btn in ("l1", "r1"):
            self.browser = None
            self.page = (self.page + (1 if btn == "r1" else -1)) % len(PAGES)
            if self.page == 2:
                if self.e_tick // BAR != self.cbar:
                    self.edit_open()
            elif PAGES[self.page] == "SONG" and self.e_tick // BAR != self.cbar and btn == "l1":
                pass
            return
        if self.browser is not None:
            self.browser_button(btn)
            return
        name = PAGES[self.page]
        if name == "PLAY":
            if btn in PADS and not repeat:
                p = self.pad_pitch(btn)
                self.pad_notes[btn] = p
                self.live_note(p, 100)
            elif btn in ("l2", "r2"):
                if self.is_drum():
                    self.kbank ^= 1
                else:
                    self.octave = clamp(self.octave + (1 if btn == "r2" else -1), 1, 7)
        elif name == "SONG":
            if btn in ("up", "down"):
                self.tr = (self.tr + (1 if btn == "down" else -1)) % NT
                t = self.song["tracks"][self.tr]
                if (t["bank"], t["prog"]) not in self.loaded:
                    self.lq.put((t["bank"], t["prog"]))
            elif btn in ("left", "right"):
                self.cbar = clamp(self.cbar + (1 if btn == "right" else -1), 0, MAX_BARS - 1)
                self.follow = False
            elif btn == "a":
                self.edit_open()
            elif btn == "b":
                self.open_browser()
            elif btn == "x":
                self.bars_menu()
            elif btn == "y":
                self.song["tracks"][self.tr]["mute"] ^= 1
                self.changed()
                self.push_tracks()
            elif btn in ("l2", "r2"):
                self.set_loop(btn == "r2")
        elif name == "EDIT":
            if btn == "b":
                self.b_down = True
            else:
                self.edit_button(btn, repeat)
        elif name == "MIX":
            self.mix_button(btn)
        elif name == "FX":
            self.fx_button(btn)
        elif name == "SET":
            col = (SET_LEFT, SET_RIGHT)[self.scol]
            if btn in ("up", "down"):
                k = self.srow + (1 if btn == "down" else -1)
                if not 0 <= k < len(col):                       # past the end: the other column
                    self.scol ^= 1
                    k = 0 if btn == "down" else len((SET_LEFT, SET_RIGHT)[self.scol]) - 1
                self.srow = k
            elif btn in ("left", "right"):
                self.set_change(1 if btn == "right" else -1)
            elif btn in ("l2", "r2"):
                self.set_change(10 if btn == "r2" else -10)
            elif btn == "a":
                self.set_action()

    def dialog_button(self, btn):
        d = self.dialog
        self.dirty = True
        if d["kind"] == "slots":
            self.slots_button(btn)
        elif d["kind"] == "export":
            self.export_button(btn)
        elif d["kind"] == "keyboard":
            rows = self.kb_rows(d)
            if btn in ("up", "down"):
                old = rows[d["row"]]
                d["row"] = (d["row"] + (1 if btn == "down" else -1)) % len(rows)
                new = rows[d["row"]]
                d["col"] = int(round(d["col"] / max(1, len(old) - 1) * (len(new) - 1)))
            elif btn in ("left", "right"):
                d["col"] = (d["col"] + (1 if btn == "right" else -1)) % len(rows[d["row"]])
            elif btn == "b":
                d["text"] = d["text"][:-1]
            elif btn == "start":
                self.keyboard_ok()
            elif btn == "a":
                key = rows[d["row"]][d["col"]]
                if key == "DEL":
                    d["text"] = d["text"][:-1]
                elif key == "CLEAR":
                    d["text"] = ""
                elif key == "OK":
                    self.keyboard_ok()
                elif key == d["cancel_label"]:
                    self._close_dialog_and(d["on_cancel"])
                elif len(d["text"]) < d["max"]:
                    d["text"] += " " if key == "SPACE" else key
        elif d["kind"] == "confirm":
            if btn == "a":
                self._close_dialog_and(d["on_yes"])
            elif btn == "b":
                self._close_dialog_and(d["on_no"])
        elif d["kind"] == "menu":
            if btn in ("up", "down"):
                d["idx"] = (d["idx"] + (1 if btn == "down" else -1)) % len(d["items"])
            elif btn == "a":
                self._close_dialog_and(d["items"][d["idx"]][1])
            elif btn == "b":
                self.dialog = None

    def dialog_key(self, ev):
        """Computer keyboard while a dialog is open: type the name directly."""
        d, k = self.dialog, ev.key
        if d["kind"] == "keyboard" and k not in (pygame.K_UP, pygame.K_DOWN, pygame.K_LEFT, pygame.K_RIGHT):
            if k in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.keyboard_ok()
            elif k == pygame.K_ESCAPE:
                self._close_dialog_and(d["on_cancel"])
            elif k == pygame.K_BACKSPACE:
                d["text"] = d["text"][:-1]
            else:
                ch = (ev.unicode or "").upper()
                if ch and ch in NAME_CHARS_P and len(d["text"]) < d["max"]:
                    d["text"] += ch
        elif ev.scancode in self.key_map:
            self.dialog_button(self.key_map[ev.scancode])
        self.dirty = True

    def present(self, full=False):
        rects = self.lcd.compose(self.surf, full=full)
        if not rects:
            return
        if self.surf is not self.window:
            if self.view.size == self.window.get_size():
                pygame.transform.smoothscale(self.surf, self.view.size, self.window)
            else:
                self.window.fill((0, 0, 0))
                self.window.blit(pygame.transform.smoothscale(self.surf, self.view.size), self.view)
            pygame.display.flip()
        elif full:
            pygame.display.flip()
        else:
            pygame.display.update(rects)

    def _open_pads(self):
        self.controllers, self.joysticks = [], []
        for i in range(pygame.joystick.get_count()):
            try:
                if self.ctrl_mod and self.ctrl_mod.is_controller(i):
                    self.controllers.append(self.ctrl_mod.Controller(i))
                else:
                    j = pygame.joystick.Joystick(i)
                    j.init()
                    self.joysticks.append(j)
            except Exception as e:
                print("pad open failed:", e)
        for j in self.joysticks:
            print(f"input: joystick {j.get_name()!r} buttons={j.get_numbuttons()} axes={j.get_numaxes()}", flush=True)
        names = [j.get_name() for j in self.joysticks] + [c.name for c in self.controllers if hasattr(c, "name")]
        if names:
            match_joystick(names)

    def make_lcd(self):
        name = PALETTE_NAMES[self.ui["display"]]
        if name not in self._lcds:
            self._lcds[name] = LCD(glow=not ON_DEVICE, palette=name)
        lcd = self._lcds[name]
        lcd.prev = None
        return lcd

    def ask_name(self, title, text, on_ok, cancel=("CANCEL", None), allow_space=False, max_len=NAME_MAX):
        t = self.clean(text, allow_space, max_len)
        self.dialog = dict(kind="keyboard", title=title, text=t, on_ok=on_ok, space=allow_space, max=max_len,
                           cancel_label=cancel[0], on_cancel=cancel[1], row=0, col=0)
        self.dirty = True

    @staticmethod
    def clean(s, allow_space=False, max_len=NAME_MAX):
        chars = NAME_CHARS_P if allow_space else NAME_CHARS
        s = str(s).upper()
        if not allow_space:
            s = s.replace(" ", "_")
        return "".join(c for c in s if c in chars)[:max_len]

    def menu(self, title, items):
        self.dialog = dict(kind="menu", title=title, items=items, idx=0)
        self.dirty = True

    def confirm(self, title, lines, on_yes, on_no=None, yes="YES"):
        self.dialog = dict(kind="confirm", title=title, lines=lines, on_yes=on_yes, on_no=on_no, yes=yes)
        self.dirty = True

    def _close_dialog_and(self, fn, *args):
        self.dialog = None
        if fn:
            fn(*args)

    def kb_rows(self, d):
        if d.get("space"):
            return KB_ROWS + [["DEL", "SPACE", d["cancel_label"], "OK"]]
        return KB_ROWS + [["DEL", "CLEAR", d["cancel_label"], "OK"]]

    def keyboard_ok(self):
        d = self.dialog
        name = self.clean(d["text"], d.get("space"), d.get("max", NAME_MAX)).strip()
        if not name:
            self.show_toast("TYPE A NAME FIRST")
            return
        self._close_dialog_and(d["on_ok"], name)

    def draw_overlays(self):
        L = self.lcd
        msg, until = self.toast
        if msg and time.time() < until:
            msg = L.fit(msg, 236)
            w = L.width(msg) + 12
            x, y = (LCD_W - w) // 2, LCD_H - 22
            L.erase(x - 2, y - 2, w + 4, 19)
            L.frame(x, y, w, 15)
            L.frame(x + 1, y + 1, w - 2, 13)
            L.text(x + 6, y + 4, msg)
        if "select" in self.held and time.time() - self.held["select"][0] > 0.45:
            self.draw_help()

    def show_toast(self, msg, secs=2.0):
        self.dirty = True
        self.toast = (msg, time.time() + secs)

    def rescan_outputs(self):
        new = [("INTERNAL", BRICK_OUT)] + usb_outputs()
        if new != self.outputs:
            print("outputs:", ", ".join(f"{a} = {b}" for a, b in new), flush=True)
            self.outputs = new
            if self.ui["output"] not in [d for _, d in new]:
                self.show_toast("USB OUTPUT GONE: INTERNAL", 2.5)
                self.ui["output"] = BRICK_OUT
                self.engine.set_output(BRICK_OUT)
            self.dirty = True

    def output_label(self):
        for label, dev in self.outputs:
            if dev == self.ui["output"]:
                return label
        return "INTERNAL"

    def handle_events(self):
        for ev in pygame.event.get():
            t = ev.type
            if t == pygame.QUIT:
                self.running = False
            elif t == pygame.KEYDOWN:
                self.last_input = "keyboard"
                mods = pygame.key.get_mods()
                if mods & (pygame.KMOD_CTRL | pygame.KMOD_META):
                    if ev.key == pygame.K_q:
                        self.running = False
                    continue
                if self.dialog is not None:
                    self.dialog_key(ev)
                    continue
                sc = ev.scancode
                if sc in self.key_map and self.key_map[sc] not in self.held:
                    self.press(self.key_map[sc])
            elif t == pygame.KEYUP:
                if ev.scancode in self.key_map:
                    self.release_btn(self.key_map[ev.scancode])
            elif t == getattr(pygame, "CONTROLLERBUTTONDOWN", -1):
                self.last_input = "pad"
                btn = self.ctrl_button(ev.button)
                if self.args.debug_input:
                    self.show_toast(f"controller button {ev.button} -> {btn}")
                if btn:
                    self.press(btn)
            elif t == getattr(pygame, "CONTROLLERBUTTONUP", -1):
                btn = self.ctrl_button(ev.button)
                if btn:
                    self.release_btn(btn)
            elif t == getattr(pygame, "CONTROLLERAXISMOTION", -1):
                for axis, btn in ((pygame.CONTROLLER_AXIS_TRIGGERLEFT, "l2"), (pygame.CONTROLLER_AXIS_TRIGGERRIGHT, "r2")):
                    if ev.axis == axis:
                        if ev.value > 16000 and btn not in self.held:
                            self.press(btn)
                        elif ev.value < 8000 and btn in self.held:
                            self.release_btn(btn)
                if ev.axis in (pygame.CONTROLLER_AXIS_LEFTX, pygame.CONTROLLER_AXIS_LEFTY):
                    self.axes[0 if ev.axis == pygame.CONTROLLER_AXIS_LEFTX else 1] = ev.value / 32767.0
            elif t in (pygame.JOYBUTTONDOWN, pygame.JOYBUTTONUP):
                if self.controllers:
                    continue
                btn = JOY_BUTTONS.get(ev.button)
                if t == pygame.JOYBUTTONDOWN and (self.args.debug_input or self.logged_inputs < 40):
                    self.logged_inputs += 1
                    print(f"input: joystick button {ev.button} -> {btn}", flush=True)
                    if self.args.debug_input:
                        self.show_toast(f"joystick button {ev.button} -> {btn}")
                if btn:
                    self.last_input = "pad"
                    if t == pygame.JOYBUTTONDOWN:
                        if btn not in self.held:
                            self.press(btn)
                    else:
                        self.release_btn(btn)
            elif t == pygame.JOYHATMOTION and not self.controllers:
                x, y = ev.value
                for btn, on in (("left", x < 0), ("right", x > 0), ("down", y < 0), ("up", y > 0)):
                    if on and btn not in self.held:
                        self.press(btn)
                    elif not on and btn in self.held:
                        self.release_btn(btn)
            elif t == pygame.JOYAXISMOTION and not self.controllers and ev.axis in (0, 1):
                self.axes[ev.axis] = ev.value
                if False:
                    continue
                neg, pos = ("left", "right") if ev.axis == 0 else ("up", "down")
                for btn, on in ((neg, ev.value < -0.6), (pos, ev.value > 0.6)):
                    if on and btn not in self.held:
                        self.press(btn)
                    elif not on and btn in self.held and -0.3 < ev.value < 0.3:
                        self.release_btn(btn)
            elif t in (getattr(pygame, "CONTROLLERDEVICEADDED", -1), pygame.JOYDEVICEADDED):
                self._open_pads()

    def ctrl_button(self, b):
        m = {
            pygame.CONTROLLER_BUTTON_DPAD_UP: "up", pygame.CONTROLLER_BUTTON_DPAD_DOWN: "down",
            pygame.CONTROLLER_BUTTON_DPAD_LEFT: "left", pygame.CONTROLLER_BUTTON_DPAD_RIGHT: "right",
            pygame.CONTROLLER_BUTTON_A: "b" if SWAP_AB else "a", pygame.CONTROLLER_BUTTON_B: "a" if SWAP_AB else "b",
            pygame.CONTROLLER_BUTTON_X: "y" if SWAP_AB else "x", pygame.CONTROLLER_BUTTON_Y: "x" if SWAP_AB else "y",
            pygame.CONTROLLER_BUTTON_LEFTSHOULDER: "l1", pygame.CONTROLLER_BUTTON_RIGHTSHOULDER: "r1",
            pygame.CONTROLLER_BUTTON_BACK: "select", pygame.CONTROLLER_BUTTON_START: "start",
        }
        return m.get(b)


    # ---------- drawing (dots, 256 x 192)
    def draw_header(self):
        L = self.lcd
        x = 3
        for i, p in enumerate(PAGES):
            w = L.width(p)
            if i == self.page:
                L.bar(x - 2, 1, w + 4, 11)
            L.text(x, 3, p, inv=i == self.page)
            x += w + 7
        tag = f"P{self.slot:02d}" + ("*" if self.edited else "")
        w = L.width(tag)
        L.bar(253 - w - 2, 1, w + 4, 11)
        L.text(253 - w, 3, tag, inv=True)
        xr = 253 - w - 7
        if self.recording:
            on = int(time.time() * 2) % 2 == 0 or self.engine.s["count"] <= 0
            L.rtext(xr - 8, 3, "REC")
            (L.fill if on else L.frame)(xr - 5, 4, 5, 5)
        elif self.loading():
            L.rtext(xr, 3, "LOAD")
        else:
            L.rtext(xr - 8, 3, "PLAY" if self.playing else "MIDI")
            (L.fill if time.time() - self.midi.activity < 0.15 else L.frame)(xr - 5, 4, 5, 5)
        L.hline(0, 14, LCD_W)

    def footer(self, *it):
        L = self.lcd
        L.hline(0, 178, LCD_W, dotted=True)
        tot = sum(L.width(i) for i in it)
        g = (250 - tot) // max(1, len(it) - 1)
        x = 3
        for i in it:
            L.text(x, 183, i)
            x += L.width(i) + g

    def row(self, x, y, w, l, r="", on=False):
        L = self.lcd
        if on:
            L.bar(x, y - 2, w, 11)
        n = L.text(x + 2, y, l, inv=on)
        if r:
            L.rtext(x + w - 2, y, L.fit(r, w - n - 8), inv=on)

    def section(self, x, y, w, t):
        n = self.lcd.text(x, y, t)
        self.lcd.hline(x + n + 2, y + 6, w - n - 2, dotted=True)

    def pos_text(self, tick):
        tick = max(0, int(tick))
        return f"{tick // BAR + 1}.{tick % BAR // PPQ + 1}"

    def play_pos(self):
        return self.engine.s["pos"]

    def count_text(self):
        c = self.engine.s["count"]
        return f"COUNT IN {int(math.ceil(c / PPQ))}" if self.playing and c > 0 else None

    def clips(self, b0, cols, bw, h):
        """The tracks of the visible bars as a dot picture (made again only when the song or the view changes)."""
        key = (self.version, b0)
        if self._cache.get("clips") == key:
            return self._cache["clip_img"]
        img = np.zeros((NT * 16, cols * bw + 1), bool)
        for i, t in enumerate(self.song["tracks"]):
            ns = [n for n in t["notes"] if n[0] < (b0 + cols) * BAR and n[0] + n[1] > b0 * BAR]
            used = {n[0] // BAR for n in ns} | {b for n in ns for b in range(n[0] // BAR, (n[0] + n[1] - PPQ // 4 - 1) // BAR + 1)}
            b = b0
            while b < b0 + cols:                                # boxes of 1-4 bars, cut at every 4 bars
                if b not in used:
                    b += 1
                    continue
                e = b + 1
                while e < b0 + cols and e in used and e % 4:
                    e += 1
                x, w, y = (b - b0) * bw, (e - b) * bw - 1, i * 16 + 1
                img[y, x:x + w] = img[y + h - 1, x:x + w] = True
                img[y:y + h, x] = img[y:y + h, x + w - 1] = True
                b = e
            if ns:
                lo, hi = min(n[2] for n in t["notes"]), max(n[2] for n in t["notes"])
                for n in ns:
                    x0 = (n[0] / BAR - b0) * bw
                    x = max(1, int(x0) + 1)
                    w = 1 if t["bank"] >= 128 else max(1, int(n[1] / BAR * bw))
                    if x0 < 0:
                        w += int(x0)
                    y = i * 16 + 3 + int(round((hi - n[2]) / max(1, hi - lo) * 8)) if hi > lo else i * 16 + 7
                    img[y, x:min(x + w, cols * bw - 1)] = True
        self._cache.update(clips=key, clip_img=img)
        return img

    def draw_song(self):
        L, s = self.lcd, self.song
        X, BW, Y, COLS = 92, 10, 43, 16
        pos = self.play_pos()
        if self.playing and self.follow:
            pb = int(pos // BAR)
            if not self.bar0 <= pb < self.bar0 + COLS:
                self.bar0 = pb // COLS * COLS
        elif self.cbar < self.bar0:
            self.bar0 = self.cbar // 4 * 4
        elif self.cbar >= self.bar0 + COLS:
            self.bar0 = min(MAX_BARS - COLS, (self.cbar // 4 + 1) * 4 - COLS)
        b0 = self.bar0
        L.text(3, 18, L.fit(s["name"], 88))
        L.rtext(253, 18, self.count_text() or f"{int(round(self.engine.s['bpm'] if self.engine.s['ext'] else s['bpm']))} BPM  "
                f"{NOTE_NAMES[s['key']]} {L.fit(SCALES[s['scale']][0], 60)}  {self.pos_text(pos) if self.playing else self.cbar + 1}")
        for i in range(COLS + 1):
            b = b0 + i
            L.vline(X + i * BW, 37 if b % 4 == 0 else 40, 5 if b % 4 == 0 else 2)
            if b % 4 == 0 and i < COLS:
                L.text(X + i * BW + 2, 30, str(b + 1))
        on, a, e = s["loop"]
        if on and e > b0 and a < b0 + COLS:
            x0, x1 = X + max(0, a - b0) * BW, X + min(COLS, e - b0) * BW
            L.fill(x0, 39, x1 - x0 + 1, 3)
        img = self.clips(b0, COLS, BW, 13)
        L.lit[Y:Y + img.shape[0], X:X + img.shape[1]] |= img
        solo = any(t["solo"] for t in s["tracks"])
        for i, t in enumerate(s["tracks"]):
            y = Y + i * 16
            sel = i == self.tr
            if sel:
                L.bar(0, y + 1, 88, 14)
            empty = not t["notes"] and not sel
            L.text(3, y + 5, f"{i + 1} " + ("---" if empty else self.short_name(t, 10)), inv=sel)
            flag = "R" if sel and self.recording else "S" if t["solo"] else "M" if t["mute"] or solo else ""
            L.text(79, y + 5, flag, inv=sel)
            L.hline(X, y + 15, COLS * BW + 1, dotted=True)
        cx = X + (self.cbar - b0) * BW                          # the cell you are on
        if 0 <= self.cbar - b0 < COLS:
            y = Y + self.tr * 16
            L.frame(cx, y, BW + 1, 15)
            L.frame(cx - 1, y - 1, BW + 3, 17)
            L.bar(cx, 37, BW + 1, 2)
        if self.playing and b0 <= pos / BAR < b0 + COLS:
            x = X + int((pos / BAR - b0) * BW)
            L.erase(max(X, x - 1), 37, 3, 134)
            L.vline(x, 30, 141)
        self.footer("A EDIT", "B SOUND", "X BARS", "Y MUTE", "L2/R2 LOOP")

    def draw_cross(self, cx, cy, keys, names, mid):
        L, cw = self.lcd, 38
        for (dx, dy), k, n in zip([(-1, 0), (0, -1), (1, 0), (0, 1)], keys, names):
            x, y = cx - cw // 2 + dx * (cw + 2), cy - 8 + dy * 19
            on = k in self.pad_notes
            (L.bar if on else L.frame)(x, y, cw, 17)
            L.ctext(x + cw // 2 + 1, y + 5, n, inv=on)
        L.ctext(cx + 1, cy - 3, mid)

    def draw_play(self):
        L, t = self.lcd, self.song["tracks"][self.tr]
        drum = self.is_drum()
        L.bar(0, 17, 256, 15)
        L.text(4, 21, L.fit(f"T{self.tr + 1}  {self.sound_name(t)}" + (" KIT" if drum else ""), 195), inv=True)
        L.rtext(252, 21, f"{'DR' if drum else 'GM'} {t['prog']:03d}", inv=True)
        names = [n for _, n in DRUM_BANKS[self.kbank]] if drum else [note_name(self.pad_pitch(b)) for b in PADS]
        self.draw_cross(62, 68, PADS[:4], names[:4], "D-PAD")
        self.draw_cross(194, 68, PADS[4:], names[4:], "ABXY")
        pos = self.play_pos()
        if drum:
            bar = int(pos // BAR) if self.playing else self.cbar
            q = BAR // 16
            hits = {}
            for n in t["notes"]:
                if bar * BAR <= n[0] < (bar + 1) * BAR:
                    hits.setdefault(n[2], set()).add(min(15, int(n[0] % BAR // q)))
            rows = sorted(hits, key=lambda p: (p not in (35, 36, 38, 40, 42, 44, 46), -len(hits[p])))[:4]
            rows += [p for p in (36, 38, 42, 46) if p not in rows][:4 - len(rows)]
            X, W = 30, 13
            for i in range(16):
                if i % 4 == 0:
                    L.text(X + i * W + 3, 106, str(i // 4 + 1))
                else:
                    L.fill(X + i * W + 5, 111, 2, 2)
            for r, p in enumerate(sorted(rows)):
                y = 117 + r * 12
                L.text(3, y + 1, DRUM3.get(p, str(p)))
                for i in range(16):
                    (L.fill if i in hits.get(p, ()) else L.frame)(X + i * W, y, W - 3, 9)
            if self.playing:
                L.vline(X + int(pos % BAR / BAR * 16 * W) - 1, 106, 58)
        else:
            L.text(3, 102, f"OCTAVE {self.octave}")
            L.ctext(140, 102, L.fit(self.chord_name(), 100))
            L.rtext(253, 102, L.fit(f"{NOTE_NAMES[self.song['key']]} {SCALES[self.song['scale']][0]}", 70))
            o, n, kw = clamp(self.octave, 1, 7), 21, 12          # three octaves
            held = {p for p, tr in list(self.live.items()) if tr == self.tr}
            X, Y, H = 2, 113, 34
            L.frame(X, Y, n * kw + 1, H)
            white = [0, 2, 4, 5, 7, 9, 11]
            base = o * 12
            for i in range(n):
                p = base + i // 7 * 12 + white[i % 7]
                if i:
                    L.vline(X + i * kw, Y, H)
                if p in held:
                    L.fill(X + i * kw + 2, Y + H - 11, kw - 3, 9)
            for i in range(n - 1):
                if i % 7 in (0, 1, 3, 4, 5):
                    p, bx = base + i // 7 * 12 + white[i % 7] + 1, X + i * kw + kw - 3
                    L.fill(bx, Y, 7, 20)
                    if p in held:
                        L.fill(bx + 2, Y + 11, 3, 7, False)
            for k in range(3):
                L.text(X + k * 7 * kw + 3, Y + H + 3, f"C{o - 1 + k}")
        c = self.count_text()
        L.text(3, 166, c or ("BAR " + (self.pos_text(pos) if self.playing else str(self.cbar + 1))))
        if not c:
            for i in range(4):
                (L.fill if self.playing and int(pos % BAR // PPQ) == i else L.frame)(64 + i * 8, 166, 6, 6)
            on, a, b = self.song["loop"]
            if on:
                L.text(104, 166, f"LOOP {a + 1}-{b}")
        L.rtext(253, 166, f"QUANT {QUANTS[self.ui['quant']][0]}")
        self.footer("L2/R2 KIT BANK" if drum else "L2/R2 OCTAVE", "SELECT REC", "START STOP" if self.playing else "START PLAY")

    def draw_edit(self):
        L, t = self.lcd, self.song["tracks"][self.tr]
        drum = self.is_drum()
        X, Y, W = 28, 36, 224
        R, N = (8, 14) if drum else (7, 16)
        b0 = self.e_tick // BAR // 2 * 2
        k = W / (2 * BAR)
        if self.e_pitch > self.e_top - 1:
            self.e_top = self.e_pitch + 1
        if self.e_pitch < self.e_top - N + 2:
            self.e_top = self.e_pitch + N - 2
        self.e_top = int(clamp(self.e_top, N - 1, 127))
        top = self.e_top
        cur = self.note_at(self.e_tick, self.e_pitch)
        L.text(3, 18, L.fit(f"T{self.tr + 1} {self.short_name(t, 12)}", 90))
        sub = self.e_tick % PPQ // (PPQ // 4) + 1
        what = f"{DRUM3.get(self.e_pitch, '') if drum else note_name(self.e_pitch)} {self.pos_text(self.e_tick)}.{sub}"
        L.rtext(253, 18, what + (f" L{cur[1] / (PPQ / 4):.3g} V{cur[3]}" if cur else f"  GRID {GRIDS[self.ui['grid']][0]}"))
        for i in range(4):
            L.text(X + i * 56 + 1, 27, f"{b0 + 1 + i // 2}.{i % 2 * 2 + 1}")
        for r in range(N):
            p, y = top - r, Y + r * R
            if p < 0:
                continue
            if drum:
                L.text(4, y, DRUM3.get(p, "")[:3])
            elif p % 12 in (1, 3, 6, 8, 10):
                L.fill(16, y + 1, 9, R - 2)
            if not drum and (p % 12 == 0 or p == self.e_pitch):
                L.erase(0, y, 26, R)
                L.text(1, y, note_name(p))
            if r and (p % 12 in (11, 4) or drum):
                L.lit[y - 1, X:X + W:4 if drum else 2] = True
        L.frame(X - 2, Y - 1, W + 2, N * R + 2)
        for i in range(1, 8):
            L.vline(X + i * 28 - 1, Y, N * R, dotted=i != 4)
        for n in t["notes"]:
            if n[0] + n[1] <= b0 * BAR or n[0] >= (b0 + 2) * BAR:
                continue
            x0, x1 = X + (n[0] - b0 * BAR) * k, X + (n[0] + n[1] - b0 * BAR) * k
            x, x1 = int(max(X, x0)), int(min(X + W, x1))
            w = max(3, x1 - x - 1)
            r = top - n[2]
            if 0 <= r < N:
                y = Y + r * R
                L.erase(x - 1, y, w + 1, R - 1)
                (L.bar if n is cur else L.fill)(x, y + (0 if n is cur else 1), w, R - (1 if n is cur else 3))
            if x0 >= X:
                h = max(1, n[3] * 15 // 127)
                (L.bar if n is cur else L.fill)(x, 169 - h, 3, h)
        cy, cx = Y + (top - self.e_pitch) * R, X + int((self.e_tick - b0 * BAR) * k)
        cw = max(5, int(self.grid() * k))
        if cur is None:
            L.frame(cx - 1, cy - 1, cw + 1, R + 1)
        else:
            L.hline(cx - 1, cy - 1, cw + 1)
            L.hline(cx - 1, cy + R - 1, cw + 1)
        L.text(2, 158, "VEL")
        L.hline(X - 2, 169, W + 2)
        pos = self.play_pos()
        if self.playing and b0 * BAR <= pos < (b0 + 2) * BAR:
            L.vline(X + int((pos - b0 * BAR) * k), Y - 1, N * R + 2)
        self.footer("A ADD/DEL", "B+</> LENGTH", "B+UP/DN VELOCITY")

    @staticmethod
    def pan_text(v):
        return "C" if v == 64 else f"L{64 - v}" if v < 64 else f"R{v - 64}"

    def draw_mix(self):
        L = self.lcd
        X, W = 27, 28
        for y, s in ((34, "PAN"), (45, "MOD"), (56, "DLY"), (67, "REV"), (86, "VOL")):
            L.text(3, y, s)
        for i, t in enumerate(self.song["tracks"]):
            x, on = X + i * W, i == self.tr
            c = x + W // 2
            if i:
                L.vline(x, 18, 157, dotted=True)
            if on:
                L.bar(x + 1, 17, W - 1, 14)
            words = self.sound_name(t).split()
            nm = "---" if not t["notes"] and not on else "KIT" if t["bank"] >= 128 else (words[-1] if words[-1].isalpha() else words[0])
            nm = SHORT.get(nm, nm)[:4]
            L.ctext(c + 1, 21, nm, inv=on)
            for r, (y, txt) in enumerate(((34, self.pan_text(t["pan"])), (45, str(t["mod"])), (56, str(t["dly"])), (67, str(t["rev"])), (144, str(t["vol"])))):
                s = on and r == self.mrow
                if s:
                    L.bar(x + 1, y - 2, W - 1, 11)
                L.ctext(c + 1, y, txt, inv=s)
            y0, h = 80, 58
            L.vline(c - 5, y0, h)
            L.fill(c - 6, y0, 3, 1)
            L.fill(c - 6, y0 + h - 1, 3, 1)
            fy = y0 + h - 1 - t["vol"] * (h - 4) // 127
            L.erase(c - 10, fy - 3, 11, 6)
            L.fill(c - 10, fy - 3, 11, 2)
            L.fill(c - 10, fy + 1, 11, 2)
            pk = self.engine.s[f"t{i}"]
            m = int(clamp((20 * math.log10(max(pk, 1e-5)) + 48) / 48, 0, 1) * h)
            for q in range(0, h, 2):
                (L.fill(c + 4, y0 + h - 1 - q, 6, 1) if q < m else L.fill(c + 6, y0 + h - 1 - q, 1, 1))
            f = "S" if t["solo"] else "M" if t["mute"] else "-"
            if f != "-":
                L.bar(x + 4, 155, W - 8, 11)
            L.ctext(c + 1, 157, f, inv=f != "-")
        self.footer("</> TRACK", "A+</> VALUE", "Y MUTE", "X SOLO")

    def draw_fx(self):
        L, rows = self.lcd, self.fx_rows()
        self.frow = min(self.frow, len(rows) - 1)
        y = {"MOD": 30, "DELAY": 92, "REVERB": 30}
        self.section(3, 18, 120, "MOD")
        self.section(3, 80, 120, "DELAY")
        self.section(132, 18, 121, "REVERB")
        for i, (sec, _, name, val) in enumerate(rows):
            self.row(129 if sec == "REVERB" else 0, y[sec], 126 if sec == "REVERB" else 124, name, val, on=i == self.frow)
            y[sec] += 11
        # what comes in from the selected track, and what each effect gives back
        t = self.song["tracks"][self.tr]
        self.section(132, 113, 121, f"T{self.tr + 1} SENDS / OUT")
        for i, (nm, k) in enumerate((("MOD", "mod"), ("DLY", "dly"), ("REV", "rev"))):
            yy = 126 + i * 16
            L.text(131, yy, nm)
            L.rtext(172, yy, str(t[k]))
            L.frame(178, yy - 1, 75, 9)
            pk = self.engine.s[f"fx{i}"]
            w = int(clamp((20 * math.log10(max(pk, 1e-5)) + 54) / 54, 0, 1) * 71)
            for q in range(0, w, 2):
                L.fill(180 + q, yy + 1, 1, 5)
        self.footer("UP/DN CHOOSE", "</> CHANGE", "Y NEXT EFFECT")

    def draw_browser(self):
        L, d = self.lcd, self.browser
        t = self.song["tracks"][self.tr]
        for i, f in enumerate(FAMILIES):
            y = 19 + i * 9
            if i == d["fam"]:
                L.bar(0, y - 1, 78, 9)
            L.text(3, y, f, inv=i == d["fam"])
        L.vline(80, 17, 159, dotted=True)
        rows = self.fam[d["fam"]]
        L.text(86, 18, f"SOUND FOR T{self.tr + 1}")
        L.rtext(253, 18, f"{d['idx'] + 1}/{len(rows)}")
        vs = rows[d["idx"]][1]
        n = 12 if len(vs) < 2 else 8
        top = int(clamp(d["idx"] - n // 2, 0, max(0, len(rows) - n)))
        for k, (name, v) in enumerate(rows[top:top + n]):
            self.row(84, 33 + k * 12, 171, f"{v[0][1]:03d} {name}", f"+{len(v) - 1}" if len(v) > 1 else "", on=top + k == d["idx"])
        if len(vs) > 1:
            L.hline(84, 130, 170, dotted=True)
            L.text(86, 135, "VARIATIONS")
            L.rtext(253, 135, "L2/R2")
            cur = next((i for i, x in enumerate(vs) if x[:2] == (t["bank"], t["prog"])), 0)
            vt = int(clamp(cur - 1, 0, max(0, len(vs) - 3)))
            for k, (_, _, name) in enumerate(vs[vt:vt + 3]):
                L.text(86, 147 + k * 10, ("> " if vt + k == cur else "  ") + name)
        self.footer("PLAY KEYS OR X TO TRY", "A CHOOSE", "B BACK")

    def draw_set(self):
        L = self.lcd
        self.section(3, 18, 120, "PROJECT")
        self.section(3, 99, 120, "SONG")
        self.section(132, 18, 121, "MIDI")
        self.section(132, 77, 121, "AUDIO")
        self.section(132, 137, 121, "INFO")
        for i, k in enumerate(SET_LEFT):
            self.row(0, 30 + i * 11 if i < 6 else 111 + (i - 6) * 11, 124, SET_NAMES[k], self.set_text(k), on=self.scol == 0 and i == self.srow)
        for i, k in enumerate(SET_RIGHT):
            self.row(129, 30 + i * 11 if i < 4 else 89 + (i - 4) * 11, 126, SET_NAMES[k], self.set_text(k), on=self.scol == 1 and i == self.srow)
        s = self.engine.s
        L.text(131, 149, f"CPU {s['load'] * 100:.0f}% {int(s['voices'])} VOICES")
        L.text(131, 160, f"V{VERSION} {BETA}".strip())
        k = self.set_key()
        a = {"bpm": "A TAP TEMPO"}.get(k, "A OPEN" if k in SET_LEFT[:6] else "L1/R1 PAGE")
        self.footer("UP/DN CHOOSE", "</> CHANGE", a)

    def draw_slots(self):
        L, d = self.lcd, self.dialog
        L.erase(0, 15, LCD_W, LCD_H - 15)
        L.text(2, 19, "OPEN A PROJECT" if d["mode"] == "open" else "SAVE PROJECT")
        L.rtext(254, 19, "P00-P99")
        L.hline(0, 29, LCD_W, dotted=True)
        rows = 12
        top = int(clamp(d["idx"] - rows // 2, 0, NSLOT - rows))
        for i in range(top, top + rows):
            nm, ln = d["info"].get(i, ("- EMPTY -", ""))
            self.row(1, 33 + (i - top) * 12, 254, f"P{i:02d}  {nm}" + ("  (THIS ONE)" if i == self.slot else ""), ln, on=i == d["idx"])
        if d["mode"] == "open":
            self.footer("A OPEN", "X DELETE", "B BACK", "</> 10")
        else:
            self.footer("A NAME AND SAVE", "B CANCEL", "</> 10")

    def draw_score_tracks(self):
        L, d = self.lcd, self.dialog
        L.bar(1, 18, 254, 11)
        L.text(4, 20, "TRACKS ON THE SCORE", inv=True)
        m = self.score_modes()
        for i, t in enumerate(self.song["tracks"]):
            r = "- NO SCORE -" if t["bank"] >= 128 else ("- EMPTY -" if not t["notes"] and not m[i] else ["OFF", "NOTES", "CHORDS", "NOTES+CHORDS"][m[i]])
            self.row(1, 35 + i * 13, 254, f"{i + 1}  {L.fit(self.sound_name(t), 150)}", r, on=i == d["trow"])
        L.hline(2, 142, 252, dotted=True)
        L.text(4, 149, "OFF / NOTES / CHORDS / NOTES+CHORDS")
        L.text(4, 162, "CHORDS COME FROM ONE TRACK ONLY")
        self.footer("</> CHANGE", "START EXPORT", "A DONE")

    def draw_export(self):
        L, d = self.lcd, self.dialog
        L.erase(0, 15, LCD_W, LCD_H - 15)
        if d.get("pick"):
            self.draw_score_tracks()
            return
        L.frame(20, 30, 216, 130)
        L.bar(22, 32, 212, 11)
        L.text(25, 34, "EXPORT", inv=True)
        for i, (_, l, r) in enumerate(self.export_rows()):
            self.row(24, 51 + i * 12, 208, l, r, on=i == d["row"] and not self.exporting)
        L.hline(24, 113, 208, dotted=True)
        u = self.ui
        a, b = self.export_range()
        secs = (b - a) / PPQ * 60 / self.song["bpm"] + (2.5 if u["xtail"] and u["xfmt"] < 2 else 0)
        x = self.exporting
        if x:
            p = (max(x["i"], 0) + self.engine.lib.eng_export_progress(self.engine.h)) / len(x["files"])
            L.text(26, 119, L.fit(x["files"][max(x["i"], 0)][0], 200))
            L.frame(26, 134, 204, 11)
            L.fill(28, 136, int(200 * clamp(p, 0, 1)), 7)
            L.text(26, 149, f"WRITING...  {p * 100:.0f}%")
            self.footer("", "B CANCEL")
            return
        size = secs * SR * 2 * (2 + u["xq"][0]) if u["xfmt"] == 0 else secs * (128, 192, 320)[u["xq"][1]] * 125
        if u["xfmt"] == 3:
            n, k = sum(v & 1 for v in self.score_modes()), (b - a) // BAR
            L.text(26, 119, (f"{n} STA" + ("VES" if n > 1 else "FF") if n else "CHORDS ONLY") + f"   {k} BAR" + ("S" if k > 1 else ""))
        else:
            L.text(26, 119, f"{int(secs) // 60}:{int(secs) % 60:02d}" + (f"   ABOUT {size / 1e6:.1f} MB" if u["xfmt"] < 2 else "   OPENS IN ANY DAW"))
        L.text(26, 134, "THE FILE GOES TO")
        L.text(26, 146, "ROMS/PORTS/BRICKDAW/EXPORTS")
        if u["xfmt"] == 3 and self.export_rows()[d["row"]][0] == "xtracks":
            self.footer("A CHOOSE", "START EXPORT", "B CANCEL")
        else:
            self.footer("</> CHANGE", "A EXPORT", "B CANCEL")

    def draw_dialog(self):
        L, d = self.lcd, self.dialog
        if d["kind"] == "slots":
            self.draw_slots()
        elif d["kind"] == "export":
            self.draw_export()
        else:
            self.draw_box()

    def draw_box(self):
        L, d = self.lcd, self.dialog
        if d["kind"] == "menu":
            w, h = 200, len(d["items"]) * 13 + 26
            x, y = (LCD_W - w) // 2, max(18, (LCD_H - h) // 2)
            L.erase(0, y - 3, LCD_W, h + 6)
            L.frame(x, y, w, h)
            L.frame(x + 1, y + 1, w - 2, h - 2)
            L.ctext(128, y + 6, L.fit(d["title"], w - 10))
            L.hline(x + 4, y + 16, w - 8, dotted=True)
            for i, (label, _) in enumerate(d["items"]):
                yy = y + 22 + i * 13
                if i == d["idx"]:
                    L.bar(x + 4, yy - 2, w - 8, 11)
                    L.text(x + 8, yy, label, inv=True)
                else:
                    L.text(x + 8, yy, label)
            return
        if d["kind"] == "keyboard":
            L.erase(0, 15, LCD_W, LCD_H - 15)
            L.text(2, 19, d["title"])
            L.rtext(254, 19, f"{len(d['text'])}/{d.get('max', NAME_MAX)}")
            L.frame(2, 30, 252, 22)
            w = L.text(6, 34, d["text"], scale=2)
            if int(time.time() * 2) % 2 == 0 and len(d["text"]) < d.get("max", NAME_MAX):
                L.fill(6 + w + (3 if d["text"] else 0), 46, 10, 2)          # blinking cursor
            rows = self.kb_rows(d)
            for r, keys in enumerate(rows):
                y = 60 + r * 19
                action = r == len(rows) - 1
                cw = 252 // len(keys) if action else 19
                for c, key in enumerate(keys):
                    x = 2 + c * cw
                    if r == d["row"] and c == d["col"]:
                        L.bar(x, y - 3, cw - 2, 13)
                        L.ctext(x + (cw - 2) // 2, y, key, inv=True)
                    else:
                        if action:
                            L.frame(x, y - 3, cw - 2, 13)
                        L.ctext(x + (cw - 2) // 2, y, key)
            L.hline(0, 140, LCD_W, dotted=True)
            hints = (["D-PAD MOVE   A TYPE   B DELETE", "START OK"] if self.last_input == "pad"
                     else ["TYPE THE NAME   BACKSPACE DELETE", "ENTER OK   ESC " + d["cancel_label"]])
            for i, h in enumerate(hints):
                L.ctext(128, 147 + i * 12, h)
            return
        lines = [d["title"]] + list(d["lines"])
        w, h = 220, len(lines) * 12 + 30
        x, y = (LCD_W - w) // 2, max(18, (LCD_H - h) // 2)
        L.erase(0, y - 3, LCD_W, h + 6)
        L.frame(x, y, w, h)
        L.frame(x + 1, y + 1, w - 2, h - 2)
        for i, line in enumerate(lines):
            L.ctext(128, y + 6 + i * 12, L.fit(line, w - 10))
        yy = y + h - 15
        L.bar(x + 10, yy - 2, 96, 11)
        L.ctext(x + 58, yy, f"A {d['yes']}", inv=True)
        L.ctext(x + w - 58, yy, "B CANCEL")

    def draw_help(self):
        L = self.lcd
        name = PAGES[self.page]
        rows = HELP[name] + ["", "SELECT  RECORD ON / OFF", "START   PLAY / STOP", "L1 R1   CHANGE PAGE", "SELECT + START  QUIT"]
        L.erase(0, 15, LCD_W, LCD_H - 15)
        L.text(4, 20, f"{name}: CONTROLS")
        L.hline(0, 31, LCD_W, dotted=True)
        for i, r in enumerate(rows):
            L.text(4, 38 + i * 12, r)

    def draw(self):
        self.lcd.clear()
        self.draw_header()
        if self.browser is not None:
            self.draw_browser()
        else:
            (self.draw_song, self.draw_play, self.draw_edit, self.draw_mix, self.draw_fx, self.draw_set)[self.page]()
        if self.dialog is not None:
            self.draw_dialog()
        self.draw_overlays()
        self.present()

    # ---------- main loop
    def _audio_log(self):
        t0, last, n0, peak, vmax = time.time(), None, 0, 0.0, 0
        while True:
            time.sleep(1.0)
            e, now, s = self.engine, time.time(), self.engine.s
            peak, vmax = max(peak, s["load_pk"], self.lpk), max(vmax, int(s["voices"]), self.vpk)
            self.lpk, self.vpk = 0.0, 0
            key = (int(s["open"]), e.text("eng_error"), int(s["underruns"]), e.text("eng_device"), int(s["ext"]))
            n0 += 1
            if key != last or n0 >= (10 if s["playing"] else 60) or now - t0 < 5:
                print(f"audio: out {key[3] or '-'} open={key[0]} buf={int(s['buffer'])} period={int(s['period'])} underruns={key[2]} "
                      f"rt={int(s['rt'])} cpu={s['load'] * 100:.0f}% worst={peak * 100:.0f}% voices={vmax} playing={int(s['playing'])} "
                      f"rec={int(s['recording'])} bpm={s['bpm']:.0f} err='{key[1]}' midi={self.midi.devices}", flush=True)
                last, n0, peak, vmax = key, 0, 0.0, 0
    lpk, vpk = 0.0, 0

    def restore_usb(self):
        """The USB output used last time, if it is there (the app always starts on the internal one)."""
        self.outputs = [("INTERNAL", BRICK_OUT)] + usb_outputs()
        out = self.want_output
        if out == BRICK_OUT:
            return
        if out in [d for _, d in self.outputs]:
            self.ui["output"] = out
            self.engine.set_output(out)
            self.show_toast(f"OUTPUT: {self.output_label()}", 2.5)
        else:
            self.keep_output = out

    def tick(self):
        """Everything that is not input or drawing."""
        now = time.time()
        s = self.engine.refresh()
        self.lpk, self.vpk = max(self.lpk, s["load_pk"]), max(self.vpk, int(s["voices"]))
        self.drain()
        if s["ext"]:
            self.push_fx()
        for j in [j for j in self.jobs if now >= j[0]]:
            self.jobs.remove(j)
            self.engine.note(j[1], j[2], 0)
        if self.rt_req is not None:                             # MIDI start / continue / stop
            b, self.rt_req = self.rt_req, None
            if b == 0xFC:
                self.stop()
            elif not self.playing:
                on, a, _ = self.song["loop"]
                self.go(pos=(a if on else 0) * BAR if b == 0xFA else None)
        if self.pending_pc is not None:                         # program change: the sound of the selected track
            pc, self.pending_pc = self.pending_pc, None
            bank = 128 if self.is_drum() else 0
            if (bank, pc) in self.pnames:
                self.set_sound(bank, pc)
        if self.exporting:
            self.export_step()
            self.dirty = True
        if self.usb_restore_t and now > self.usb_restore_t:
            self.usb_restore_t = 0
            self.restore_usb()
        if now - self.outputs_t > 3 and not self.usb_restore_t:
            self.outputs_t = now
            self.rescan_outputs()
        if self.save_t and now > self.save_t:
            self.save_settings()
        if self.cur_t and now > self.cur_t and not self.playing:
            self.save_current()

    def run(self):
        clock = pygame.time.Clock()
        fps = self.args.fps or (15 if ON_DEVICE else 30)
        last_draw = 0.0
        while self.running:
            self.handle_events()
            self.repeat_buttons()
            self.tick()
            now = time.time()
            if (self.dirty and now - last_draw >= 0.03) or now - last_draw >= 1 / fps:
                self.dirty = False
                self.draw()
                last_draw = now
            if not STARTED.is_set():
                STARTED.set()
                faulthandler.cancel_dump_traceback_later()
                print("startup: first frame drawn", flush=True)
            clock.tick(60)
        self.shutdown()

    def shutdown(self):
        try:
            self.stop()
            self.save_current()
            self.save_settings()
        except Exception as e:
            print("shutdown:", e, flush=True)
        try:
            pygame.display.quit()
        except Exception:
            pass
        sys.stdout.flush()
        os._exit(0)


JOY_BUTTONS = {0: "a", 1: "b", 2: "x", 3: "y", 4: "l1", 5: "r1", 6: "select", 7: "start", 9: "l2", 10: "r2"}
VOLUME_BUTTONS = {0: "vol_down", 1: "vol_up"}
STARTED = threading.Event()
AUDIO_BACKEND = "auto"          # auto: native ALSA thread on the console, SDL elsewhere; "alsa" forces ALSA
ALSA_DEVICE = "default"
RAW_JOYSTICK = None


def load_device_profile(name):
    """Screen and buttons of a known console, from devices/<name>.json. Returns the profile dict ({} if none)."""
    global JOY_BUTTONS, RAW_JOYSTICK, SWAP_AB, DEVICE_NAME, DEVICE_SCREEN
    if not name:
        return {}
    path = os.path.join(DEVICES_DIR, name + ".json")
    try:
        with open(path) as f:
            prof = json.load(f)
    except Exception as e:
        print(f"device: no profile for {name!r} ({e})", flush=True)
        return {}
    DEVICE_NAME = prof.get("name", name)
    scr = prof.get("screen")
    DEVICE_SCREEN = tuple(int(v) for v in scr) if isinstance(scr, list) and len(scr) == 2 else None
    jb = prof.get("joy_buttons")
    if isinstance(jb, dict):
        JOY_BUTTONS = {int(k): v for k, v in jb.items()}
    if "raw_joystick" in prof:
        RAW_JOYSTICK = bool(prof["raw_joystick"])
    SWAP_AB = bool(prof.get("swap_ab", SWAP_AB))
    print(f"device: {name} ({DEVICE_NAME}), buttons from devices/{name}.json, screen {DEVICE_SCREEN}", flush=True)
    return prof


def match_joystick(names):
    """Pick a profile from the joystick name, when the model file said nothing useful."""
    global DEVICE
    if not os.path.isdir(DEVICES_DIR):
        return
    for fn in sorted(os.listdir(DEVICES_DIR)):
        if not fn.endswith(".json"):
            continue
        try:
            with open(os.path.join(DEVICES_DIR, fn)) as f:
                prof = json.load(f)
        except Exception:
            continue
        keys = [k.lower() for k in prof.get("joystick_names", [])]
        if any(k in n.lower() for k in keys for n in names):
            name = fn[:-5]
            if name != DEVICE:
                print(f"device: joystick {names} -> {name} (model said {DEVICE or 'nothing'})", flush=True)
                DEVICE = name
                load_device_profile(name)
                load_config(user_only=True)
            return


def load_config(user_only=False):
    """controls.json: general settings, and joy_buttons only if the user added them (they win over devices/)."""
    global SWAP_AB, JOY_BUTTONS, AUDIO_BACKEND, ALSA_DEVICE, RAW_JOYSTICK
    if not user_only:
        load_device_profile(DEVICE)
    for k, v in VOLUME_BUTTONS.items():                    # Brick: 0 / 1 are the volume buttons
        if k not in JOY_BUTTONS and v not in JOY_BUTTONS.values():
            JOY_BUTTONS[k] = v
    if not os.path.exists(CONFIG_FILE):
        return
    try:
        with open(CONFIG_FILE) as f:
            cfg = json.load(f)
        SWAP_AB = bool(cfg.get("swap_ab", SWAP_AB))
        AUDIO_BACKEND = cfg.get("audio_backend", AUDIO_BACKEND)
        ALSA_DEVICE = cfg.get("alsa_device", ALSA_DEVICE)
        if "raw_joystick" in cfg:
            RAW_JOYSTICK = bool(cfg["raw_joystick"])
        jb = cfg.get("joy_buttons")
        if isinstance(jb, dict):
            JOY_BUTTONS = {int(k): v for k, v in jb.items()}
            for k, v in VOLUME_BUTTONS.items():
                JOY_BUTTONS.setdefault(k, v)
            print("config: joy_buttons from controls.json (your own map wins)", flush=True)
        print("config:", cfg, flush=True)
    except Exception as e:
        print("controls.json ignored:", e, flush=True)


def main():
    print(f"BrickDAW {VERSION}{' ' + BETA if BETA else ''} starting: python {sys.version.split()[0]}, pygame {pygame.version.ver}, "
          f"numpy {np.__version__}, device={ON_DEVICE}", flush=True)
    load_config()
    ap = argparse.ArgumentParser(description="BrickDAW")
    ap.add_argument("--scale", type=float, default=1.0, help="window scale on desktop, e.g. 0.8")
    ap.add_argument("--fps", type=int, default=0)
    ap.add_argument("--fullscreen", action="store_true")
    ap.add_argument("--size", type=int, nargs=2, default=None, help="window size, e.g. 640 480 (desktop tests)")
    ap.add_argument("--no-audio", action="store_true")
    ap.add_argument("--debug-input", action="store_true", help="show button numbers as you press them")
    args = ap.parse_args()
    faulthandler.enable()
    faulthandler.dump_traceback_later(60, exit=True)
    app = App(args)
    import signal
    signal.signal(signal.SIGTERM, lambda *_: setattr(app, "running", False))     # SELECT + START: save, then close
    app.run()


if __name__ == "__main__":
    main()
