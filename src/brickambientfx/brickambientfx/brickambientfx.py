#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Alessandro Pietrosanti (BrickWorld, brickworldhub.com)
"""
BrickAmbientFX (Sarta Edition) - an ambient stereo multi-effect for the TrimUI Brick (KNULLI).
Built on BrickFX 0.2.2. Idea from the Zoom Neurig: compressor, amp + cab, modulation, delay and reverb,
serial or split (parallel) routing with stereo spread, stereo out, presets. Delay, reverb and modulation
go further for ambient: shimmer, cloud and bloom reverbs; reverse, dual, shimmer and diffused delays;
ensemble, flanger and glitch; FREEZE on delay and reverb.

  USB audio device (synth, audio interface...) --USB--> Brick --headphone jack--> audio interface

The audio path is native C (native/bafx.c): a capture thread reads the USB card, a writer thread plays on
the Brick's jack, and an adaptive resampler between them absorbs the clock difference of the two cards.
This file is only the screen, buttons, MIDI and presets. Same look and controls as BrickSampler and BrickFX.

  pip install pygame numpy
  python3 brickambientfx.py     # desktop test: a built-in test sound plays through the chain
"""
import os, sys, time, json, glob, math, argparse, select, threading, re, faulthandler, shutil, subprocess

for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_v, "1")


def _fatal(msg):
    """Show a startup error on screen (instead of a black screen), log it, and quit."""
    print("FATAL:", msg, flush=True)
    try:
        import pygame as pg
        pg.display.init()
        pg.font.init()
        scr = pg.display.set_mode((1024, 768), pg.FULLSCREEN if os.path.isdir("/userdata/roms") else 0)
        scr.fill((30, 10, 2))
        f = pg.font.Font(None, 40)
        for i, line in enumerate(["BrickAmbientFX can't start", ""] + [msg[j:j + 60] for j in range(0, len(msg), 60)]
                                 + ["", "Details in brickambientfx/log.txt. Closing in 10 s."]):
            scr.blit(f.render(line, True, (255, 138, 36)), (60, 120 + i * 44))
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

APP_NAME = "BRICKAMBIENTFX"
EDITION = "SARTA EDITION"
VERSION = "1.10.1"
BETA = ""                         # e.g. "BETA 1" for a test version, "" for a final release
SR = 48000
BLOCK = 128                     # native processing block: 2.7 ms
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
    BAFX_DEVICE=<name> forces one (desktop tests). The joystick name is checked again once pygame is up."""
    forced = os.environ.get("BAFX_DEVICE", "").strip().lower()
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
PRESETS_FILE = os.path.join(HERE, "presets.json")            # up to 1.1: the 16 presets, edited in place
USER_FILE = os.path.join(HERE, "user_presets.json")          # since 1.2: only the user slots 16-127
MODELS_DIR = os.path.join(HERE, "models")                     # since 1.4: neural amp models (.nam, AIDA-X .json)
IRS_DIR = os.path.join(HERE, "irs")                           # since 1.6: cabinet impulse responses (.wav)
NUM_PRESETS = 128                # numbered 0-127 = MIDI program change
NUM_FACTORY = 16                 # 0-15: factory presets, never overwritten
NAME_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_ "
NAME_MAX = 14
KB_ROWS = [list("ABCDEFGHIJKLM"), list("NOPQRSTUVWXYZ"), list("0123456789-_")]
NO_EDIT_KEYS = ("on", "freeze")  # bypass and freeze are playing, not editing: they don't ask to save


def clean_name(s):
    """Preset names: A-Z, 0-9, - _ and space, at most NAME_MAX characters."""
    return " ".join("".join(c for c in str(s).upper() if c in NAME_CHARS).split())[:NAME_MAX]
ASOUND_CARDS = "/proc/asound/cards"


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


# ----------------------------------------------------------------------------- parameters

def f_pct(v): return f"{v * 100:.0f}%"
def f_time(v): return f"{v * 1000:.0f} ms" if v < 1 else f"{v:.2f} s"
def f_ms(v): return f"{v * 1000:.1f} ms" if v < 0.01 else f"{v * 1000:.0f} ms"
def f_gain(v): return "-inf dB" if v <= 0.0001 else f"{20 * math.log10(v):+.1f} dB"
def f_db(v): return f"{v:+.1f} dB" if abs(v) < 10 else f"{v:+.0f} dB"
def f_bpm(v): return f"{v:.0f} BPM"
def f_hicut(v): return "Off" if v >= 19000 else (f"{v:.0f} Hz" if v < 1000 else f"{v / 1000:.1f} kHz")
def f_locut(v): return "Off" if v <= 21 else f"{v:.0f} Hz"
def f_hicut(v): return "Off" if v >= 19900 else (f"{v / 1000:.1f} kHz" if v < 10000 else f"{v / 1000:.0f} kHz")
def f_hz(v): return f"{v:.0f} Hz" if v < 1000 else f"{v / 1000:.1f} kHz" if v < 10000 else f"{v / 1000:.0f} kHz"
def f_q(v): return f"Q {v:.1f}"
def f_rate(v): return f"{v:.2f} Hz"
def f_ratio(v): return f"{v:.1f}:1" if v < 10 else f"{v:.0f}:1"
def f_tone(v): return f"{(v - 0.5) * 24:+.0f} dB"
def f_bal(v): return "Even" if abs(v - 0.5) < 0.01 else (f"Dly +{(0.5 - v) * 200:.0f}%" if v < 0.5 else f"Rev +{(v - 0.5) * 200:.0f}%")


class Param:
    """label: a string, or {type index: label} with the section's type key in `by` (labels that follow the type)."""

    def __init__(self, key, label, kind, lo=0.0, hi=1.0, step=0.01, fmt=f_pct, opts=None, scope="fx", by=None):
        self.key, self.label, self.kind, self.lo, self.hi = key, label, kind, lo, hi
        self.step, self.fmt, self.opts, self.scope, self.by = step, fmt, opts, scope, by

    def lab(self, p=None):
        if isinstance(self.label, dict):
            t = int(p[self.by]) if p is not None and self.by else 0
            return self.label.get(t, self.label.get(0, self.key))
        return self.label


OFFON = ["Off", "On"]
# note values: (label, length in quarter notes)
SYNC = [("Off", 0), ("1/1", 4), ("1/2", 2), ("1/2.", 3), ("1/2T", 4 / 3), ("1/4", 1), ("1/4.", 1.5),
        ("1/4T", 2 / 3), ("1/8", 0.5), ("1/8.", 0.75), ("1/8T", 1 / 3), ("1/16", 0.25), ("1/16.", 0.375),
        ("1/16T", 1 / 6), ("1/32", 0.125)]
MODES = ["Stereo", "Ping-pong", "Mono"]
MAX_TIME = 4.0
REV_MAX_TIME = 2.6              # reverse delay window

P_TEMPO = Param("tempo", "Tempo", "lin", 40, 300, 1, f_bpm)

# ---- COMP
CMP_TYPES = ["Off", "Studio", "Opto", "Limiter", "Swell"]
P_CMP_TYPE = Param("cmp_type", "Type", "enum", opts=CMP_TYPES)
P_CMP_THR = Param("cmp_thr", "Threshold", "lin", -60, 0, 1, lambda v: f"{v:.0f} dB")
P_CMP_RATIO = Param("cmp_ratio", "Ratio", "exp", 1, 20, 0.06, f_ratio)
P_CMP_ATK = Param("cmp_atk", "Attack", "exp", 0.0001, 0.2, 0.08, f_ms)
P_CMP_REL = Param("cmp_rel", {0: "Release", 4: "Reset"}, "exp", 0.02, 3.0, 0.06, f_time, by="cmp_type")
P_CMP_MAKEUP = Param("cmp_makeup", "Makeup", "lin", 0, 24, 0.5, lambda v: f"+{v:.1f} dB")
P_CMP_MIX = Param("cmp_mix", "Mix", "lin", 0, 1, 0.02)
P_CMP_SWELL = Param("cmp_swell", "Swell time", "exp", 0.05, 5.0, 0.06, f_time)
COMP_PARAMS = [P_CMP_TYPE, P_CMP_THR, P_CMP_RATIO, P_CMP_ATK, P_CMP_REL, P_CMP_MAKEUP, P_CMP_MIX, P_CMP_SWELL]

# ---- AMP + CAB
AMP_TYPES = ["Off", "Clean", "Crunch", "Lead", "Fuzz", "Lo-fi", "Neural"]
AMP_NEURAL = 6
CAB_TYPES = ["Off", "1x12", "2x12", "4x12", "Radio", "IR"]
CAB_IR = 5
P_AMP_TYPE = Param("amp_type", "Type", "enum", opts=AMP_TYPES)
P_AMP_GAIN = Param("amp_gain", {0: "Gain", 5: "Crush", 6: "Input"}, "lin", 0, 1, 0.02, by="amp_type")
P_AMP_BASS = Param("amp_bass", "Bass", "lin", 0, 1, 1 / 48, f_tone)
P_AMP_MID = Param("amp_mid", "Middle", "lin", 0, 1, 1 / 48, f_tone)
P_AMP_TREBLE = Param("amp_treble", "Treble", "lin", 0, 1, 1 / 48, f_tone)
P_AMP_CAB = Param("amp_cab", "Cabinet", "enum", opts=CAB_TYPES)
P_AMP_LEVEL = Param("amp_level", "Level", "lin", 0, 1.5, 0.02, f_gain)
AMP_PARAMS = [P_AMP_TYPE, P_AMP_GAIN, P_AMP_BASS, P_AMP_MID, P_AMP_TREBLE, P_AMP_CAB, P_AMP_LEVEL]
# 1.4.0 neural amp: the model file (in models/), stored in the preset by name; not a MIDI target
P_AMP_MODEL = Param("amp_model", "Model", "model")
# 1.6.0 cabinet IR: the .wav file (in irs/), used when Cabinet = IR; stored in the preset by name; not a MIDI target
P_AMP_IR = Param("amp_ir", "IR", "ir")

# ---- MOD
MOD_TYPES = ["Off", "Chorus", "Ensemble", "Flanger", "Phaser", "Tremolo", "Auto-pan", "Vibrato", "Glitch"]
P_MOD_TYPE = Param("mod_type", "Type", "enum", opts=MOD_TYPES)
P_MOD_RATE = Param("mod_rate", {0: "Rate", 8: "Slices"}, "exp", 0.05, 20.0, 0.05, f_rate, by="mod_type")
P_MOD_SYNC = Param("mod_sync", "Sync", "enum", opts=[s for s, _ in SYNC])
P_MOD_DEPTH = Param("mod_depth", {0: "Depth", 8: "Chance"}, "lin", 0, 1, 0.02, by="mod_type")
P_MOD_COLOR = Param("mod_color", {0: "Color", 1: "Spread", 2: "Spread", 3: "Feedback", 4: "Feedback", 5: "Shape",
                                  6: "Shape", 7: "Drift", 8: "Intensity"}, "lin", 0, 1, 0.02, by="mod_type")
P_MOD_MIX = Param("mod_mix", "Mix", "lin", 0, 1, 0.02)
# 1.9.0 FILTER block (envelope filter): louder playing opens it, under the threshold it stays closed (not a wah)
FLT_TYPES = ["Off", "Envelope"]
P_FLT_TYPE = Param("flt_type", "Type", "enum", opts=FLT_TYPES)
P_EF_THR = Param("ef_thr", "Threshold", "lin", -70, -10, 1.0, f_db)
P_EF_ATK = Param("ef_atk", "Attack", "exp", 0.002, 1.0, 0.08, f_ms)
P_EF_REL = Param("ef_rel", "Release", "exp", 0.02, 4.0, 0.08, f_time)
P_EF_FLOOR = Param("ef_floor", "Closed at", "exp", 40, 8000, 0.05, f_hz)
P_EF_MODE = Param("ef_mode", "Mode", "enum", opts=["Low-pass", "High-pass"])
P_EF_RANGE = Param("ef_range", "Range", "lin", 0, 1, 0.02)
P_EF_RES = Param("ef_res", "Resonance", "lin", 0, 1, 0.02)
P_EF_MIX = Param("ef_mix", "Mix", "lin", 0, 1, 0.02)
# 1.10.0 TAPE block: what a tape machine does (saturation, wow and flutter, head bump, top end, hiss, dropouts),
# made to be played with as an effect too
TAPE_TYPES = ["Off", "Studio", "Cassette", "Worn"]
P_TP_TYPE = Param("tp_type", "Type", "enum", opts=TAPE_TYPES)
P_TP_DRIVE = Param("tp_drive", "Drive", "lin", 0, 1, 0.02)
P_TP_WOW = Param("tp_wow", "Wow", "lin", 0, 1, 0.02)
P_TP_FLUT = Param("tp_flut", "Flutter", "lin", 0, 1, 0.02)
P_TP_AGE = Param("tp_age", "Age", "lin", 0, 1, 0.02)
P_TP_HISS = Param("tp_hiss", "Hiss", "lin", 0, 1, 0.02)
P_TP_DROP = Param("tp_drop", "Dropouts", "lin", 0, 1, 0.02)
P_TP_MIX = Param("tp_mix", "Mix", "lin", 0, 1, 0.02)
def f_speed(v):
    st = 12 * math.log2(max(v, 1e-6))
    if abs(st) < 0.05:
        return f"x{v:.2f}"
    return f"x{v:.2f} {st:+.0f} ST" if abs(st - round(st)) < 0.05 else f"x{v:.2f} {st:+.1f} ST"


def speed_step(v, direction, fine):
    """1.10.1: TAPE Speed moves in whole semitones (with Y held: 10 cents), so x1.00 is always reached"""
    q = 0.1 if fine else 1.0
    k = 12 * math.log2(max(v, 1e-6)) / q
    if abs(k - round(k)) < 1e-3:
        k = round(k) + direction
    else:
        k = math.floor(k) + 1 if direction > 0 else math.ceil(k) - 1
    st = clamp(k * q, -24.0, 12.0)
    return 1.0 if abs(st) < 1e-6 else 2 ** (st / 12)


P_TP_SPEED = Param("tp_speed", "Speed", "exp", 0.25, 2.0, 0.04, f_speed)   # 1.10.0 beta 2; beta 3: the pitch follows
TAPE_PARAMS = [P_TP_TYPE, P_TP_SPEED, P_TP_DRIVE, P_TP_WOW, P_TP_FLUT, P_TP_AGE, P_TP_HISS, P_TP_DROP, P_TP_MIX]
FLT_PARAMS = [P_FLT_TYPE, P_EF_THR, P_EF_ATK, P_EF_REL, P_EF_MODE, P_EF_FLOOR, P_EF_RANGE, P_EF_RES, P_EF_MIX]
MOD_PARAMS = [P_MOD_TYPE, P_MOD_RATE, P_MOD_SYNC, P_MOD_DEPTH, P_MOD_COLOR, P_MOD_MIX]
P_GL_EVENTS = Param("gl_events", "Events", "events")                 # glitch only (1.5.0); A opens the grid
P_GL_TRIG = Param("gl_trig", "Trigger", "enum", opts=["Clock", "Attack", "Both"])

# ---- DELAY
DLY_TYPES = ["Off", "Digital", "Tape", "Analog", "Dual", "Reverse", "Shimmer"]
DUAL_RATIOS = ["1/1", "7/8", "3/4", "2/3", "1/2", "3/8", "1/3", "1/4"]
DUAL_RATIO_V = [1.0, 0.875, 0.75, 2 / 3, 0.5, 0.375, 1 / 3, 0.25]
P_DLY_TYPE = Param("dly_type", "Type", "enum", opts=DLY_TYPES)
P_TIME = Param("dly_time", "Time", "exp", 0.02, MAX_TIME, 0.03, f_time)
P_SYNC = Param("dly_sync", "Sync", "enum", opts=[s for s, _ in SYNC])
P_FB = Param("dly_fb", "Feedback", "lin", 0, 1, 0.02)
P_MIX = Param("dly_mix", "Mix", "lin", 0, 1, 0.02)
P_MODE = Param("dly_mode", "Mode", "enum", opts=MODES)
P_WIDTH = Param("dly_width", "Width", "lin", 0, 1, 0.05)
P_HICUT = Param("dly_hicut", "Hi cut", "exp", 1000, 20000, 0.05, f_hicut)
P_LOCUT = Param("dly_locut", "Lo cut", "exp", 20, 1000, 0.06, f_locut)
P_MODD = Param("dly_moddepth", "Mod depth", "lin", 0, 1, 0.05)
P_MODR = Param("dly_modrate", "Mod rate", "modrate", 0.1, 5.0, 0.06, f_rate)   # 1.8: A = sync to the tempo
P_DLY_COLOR = Param("dly_color", {0: "Color", 1: "Diffuse", 2: "Age", 3: "Age", 4: "R ratio", 5: "Diffuse", 6: "Octave"},
                    "lin", 0, 1, 0.02, by="dly_type")
DELAY_PARAMS = [P_DLY_TYPE, P_TIME, P_TEMPO, P_SYNC, P_FB, P_MIX, P_MODE, P_WIDTH, P_HICUT, P_LOCUT, P_MODD, P_MODR,
                P_DLY_COLOR]

# ---- REVERB
REV_TYPES = ["Off", "Room", "Plate", "Hall", "Cloud", "Shimmer", "Bloom"]
REV_SIZE = [1.0, 0.55, 1.0, 1.7, 2.6, 2.0, 2.2]
P_REV_TYPE = Param("rev_type", "Type", "enum", opts=REV_TYPES)
P_REV_DECAY = Param("rev_decay", "Decay", "lin", 0, 1, 0.02)
P_REV_PRE = Param("rev_pre", "Pre-delay", "lin", 0, 0.3, 0.005, f_time)
P_REV_DAMP = Param("rev_damp", "Damping", "lin", 0, 1, 0.02)
P_REV_LOCUT = Param("rev_locut", "Lo cut", "exp", 20, 800, 0.06, f_locut)
P_REV_MOD = Param("rev_mod", "Mod", "lin", 0, 1, 0.05)
P_REV_COLOR = Param("rev_color", {0: "Diffuse", 5: "Shimmer", 6: "Bloom"}, "lin", 0, 1, 0.02, by="rev_type")
P_REV_MIX = Param("rev_mix", "Mix", "lin", 0, 1, 0.02)
# 1.8.0: shimmer interval, stored in semitones
SHIFTS = [(12, "Octave up"), (7, "Fifth up"), (5, "Fourth up"), (19, "Oct + fifth"), (24, "2 octaves"), (-12, "Octave down"),
          (-5, "Fourth down")]
P_REV_SHIFT = Param("rev_shift", "Interval", "shift")
REVERB_PARAMS = [P_REV_TYPE, P_REV_DECAY, P_REV_PRE, P_REV_DAMP, P_REV_LOCUT, P_REV_MOD, P_REV_COLOR, P_REV_MIX]

# ---- routing / global (stored in the preset)
ROUTINGS = ["Serial", "Split", "Split L/R"]     # Split L/R (1.7.0): the left input into the delay, the right into the reverb
P_ROUTING = Param("routing", "Routing", "enum", opts=ROUTINGS)
P_BALANCE = Param("balance", "Balance", "lin", 0, 1, 0.02, f_bal)
P_SPREAD = Param("spread", "Spread", "lin", 0, 1, 0.02)
P_OWIDTH = Param("owidth", "Width", "lin", 0, 2, 0.05)
P_FREEZE = Param("freeze", "Freeze", "enum", opts=OFFON)
GLOBAL_PARAMS = [P_ROUTING, P_BALANCE, P_SPREAD, P_OWIDTH, P_FREEZE, P_TEMPO]

# ---- EQ (1.7.0)
P_EQ_TYPE = Param("eq_type", "Type", "enum", opts=OFFON)
P_EQ_LCUT = Param("eq_lcut", "Low cut", "exp", 20, 1000, 0.06, f_locut)
P_EQ_LOW = Param("eq_low", "Low", "lin", -15, 15, 0.5, f_db)
P_EQ_LOWF = Param("eq_lowf", "Low freq", "exp", 30, 600, 0.06, f_hz)
P_EQ_LMID = Param("eq_lmid", "Low mid", "lin", -15, 15, 0.5, f_db)
P_EQ_LMIDF = Param("eq_lmidf", "Lo-mid freq", "exp", 100, 3000, 0.06, f_hz)
P_EQ_HMID = Param("eq_hmid", "High mid", "lin", -15, 15, 0.5, f_db)
P_EQ_HMIDF = Param("eq_hmidf", "Hi-mid freq", "exp", 500, 10000, 0.06, f_hz)
P_EQ_HIGH = Param("eq_high", "High", "lin", -15, 15, 0.5, f_db)
P_EQ_HIGHF = Param("eq_highf", "High freq", "exp", 1500, 16000, 0.06, f_hz)
P_EQ_HCUT = Param("eq_hcut", "High cut", "exp", 1000, 20000, 0.06, f_hicut)
P_EQ_Q = Param("eq_q", "Mid width", "exp", 0.3, 4.0, 0.08, f_q)
EQ_PARAMS = [P_EQ_TYPE, P_EQ_LCUT, P_EQ_LOW, P_EQ_LOWF, P_EQ_LMID, P_EQ_LMIDF, P_EQ_HMID, P_EQ_HMIDF, P_EQ_HIGH,
             P_EQ_HIGHF, P_EQ_HCUT, P_EQ_Q]

# ---- chain order (1.7.0): the six blocks; the order is stored as 6 digits base 6 (0 = the usual order)
BLOCKS = [("COMP", "cmp_type"), ("EQ", "eq_type"), ("AMP", "amp_type"), ("MOD", "mod_type"), ("DELAY", "dly_type"),
          ("REVERB", "rev_type"), ("FILTER", "flt_type"), ("TAPE", "tp_type")]
B_SHORT = ["CMP", "EQ", "AMP", "MOD", "DLY", "REV", "FLT", "TAP"]
B_FLT = 6                                         # 1.9.0: the FILTER block; its place is stored on its own (flt_pos)
B_TAPE = 7                                        # 1.10.0: the TAPE block; its place is stored on its own (tp_pos)
ORDER_DEFAULT = [0, 2, 1, 3, 4, 5]               # COMP, AMP, EQ, MOD, DELAY, REVERB


def order_decode(code):
    code = int(code)
    out, c = [], code
    for _ in range(6):
        out.append(c % 6)
        c //= 6
    return out if code > 0 and sorted(out) == list(range(6)) else list(ORDER_DEFAULT)


def order_encode(order):
    return 0 if list(order) == ORDER_DEFAULT else sum(b * 6 ** k for k, b in enumerate(order))


ORDER7_DEFAULT = [B_FLT] + ORDER_DEFAULT + [B_TAPE]   # the usual order: FILTER first (1.9.0), TAPE last (1.10.0)


def full_order(p):
    """The eight blocks in playing order: the six of `order`, the FILTER put in at `flt_pos`, then the TAPE at
    `tp_pos` (a place among those seven; 7 = last)."""
    o = order_decode(p["order"])
    o.insert(int(clamp(int(p.get("flt_pos", 0)), 0, 6)), B_FLT)
    o.insert(int(clamp(int(p.get("tp_pos", 7)), 0, 7)), B_TAPE)
    return o


def set_full_order(p, o8):
    p["tp_pos"] = o8.index(B_TAPE)
    o7 = [b for b in o8 if b != B_TAPE]
    p["flt_pos"] = o7.index(B_FLT)
    p["order"] = order_encode([b for b in o7 if b != B_FLT])


P_ORDER = Param("order", "Order", "order")

# the five sections, in signal order: (name, type key, type names)
SECTIONS = [("FILTER", "flt_type", FLT_TYPES), ("COMP", "cmp_type", CMP_TYPES), ("AMP", "amp_type", AMP_TYPES), ("MOD", "mod_type", MOD_TYPES),
            ("DELAY", "dly_type", DLY_TYPES), ("REVERB", "rev_type", REV_TYPES), ("TAPE", "tp_type", TAPE_TYPES)]
CHAIN_PARAMS = [P_ORDER] + [Param(k, n.capitalize(), "enum", opts=o) for n, k, o in SECTIONS]

PRESETS_VERSION = 1
PRESET_DEFAULTS = dict(on=1, tempo=90.0, routing=0, balance=0.5, spread=0.0, owidth=1.0, freeze=0,
                       cmp_type=0, cmp_thr=-24.0, cmp_ratio=3.0, cmp_atk=0.01, cmp_rel=0.25, cmp_makeup=3.0,
                       cmp_mix=1.0, cmp_swell=0.6,
                       amp_type=0, amp_gain=0.3, amp_bass=0.5, amp_mid=0.5, amp_treble=0.5, amp_cab=0, amp_level=1.0, amp_model="", amp_ir="",
                       eq_type=0, eq_lcut=20.0, eq_low=0.0, eq_lowf=120.0, eq_lmid=0.0, eq_lmidf=500.0, eq_hmid=0.0,
                       eq_hmidf=2500.0, eq_high=0.0, eq_highf=6000.0, eq_hcut=20000.0, eq_q=0.8, order=0,
                       rev_shift=12, dly_modsync=0,
                       ef_thr=-40.0, ef_atk=0.03, ef_rel=0.6, ef_floor=300.0, ef_mode=0,
                       flt_type=0, ef_range=0.6, ef_res=0.3, ef_mix=1.0, flt_pos=0,
                       tp_type=0, tp_drive=0.5, tp_wow=0.2, tp_flut=0.2, tp_age=0.3, tp_hiss=0.0, tp_drop=0.0, tp_mix=1.0,
                       tp_pos=7, tp_speed=1.0,
                       mod_type=0, mod_rate=0.5, mod_sync=0, mod_depth=0.5, mod_color=0.5, mod_mix=0.5,
                       dly_type=1, dly_time=0.48, dly_sync=0, dly_fb=0.45, dly_mix=0.3, dly_mode=1, dly_width=1.0,
                       dly_hicut=6000.0, dly_locut=120.0, dly_moddepth=0.2, dly_modrate=0.5, dly_color=0.3,
                       rev_type=3, rev_decay=0.7, rev_pre=0.03, rev_damp=0.45, rev_locut=120.0, rev_mod=0.4,
                       rev_color=0.8, rev_mix=0.35, gl_events=-1, gl_trig=0)


def _pr(**kw):
    return dict(PRESET_DEFAULTS, **kw)


INIT_PRESET = _pr(cmp_type=0, amp_type=0, mod_type=0, dly_type=0, rev_type=0)   # empty user slot: all effects off


FACTORY = [
    # 1 the Sarta sound: gentle opto, slow chorus, diffused echoes into a cloud
    _pr(cmp_type=2, cmp_thr=-26.0, cmp_ratio=2.5, mod_type=1, mod_rate=0.2, mod_depth=0.6, mod_color=0.7, mod_mix=0.45,
        dly_type=1, dly_time=0.52, dly_fb=0.55, dly_mix=0.3, dly_color=0.6, rev_type=4, rev_decay=0.85, rev_mix=0.45),
    # 2 shimmer reverb, dotted 1/8 echoes, ensemble
    _pr(mod_type=2, mod_rate=0.3, mod_depth=0.5, mod_color=0.6, mod_mix=0.4, dly_sync=9, dly_fb=0.45, dly_mix=0.25,
        rev_type=5, rev_decay=0.82, rev_color=0.6, rev_mix=0.5, rev_locut=200.0),
    # 3 worn tape, warbling vibrato, hall
    _pr(amp_type=1, amp_gain=0.25, mod_type=7, mod_rate=0.7, mod_depth=0.35, mod_color=0.55, mod_mix=1.0,
        dly_type=2, dly_time=0.55, dly_fb=0.6, dly_mix=0.35, dly_mode=0, dly_color=0.6, dly_hicut=4500.0,
        rev_type=3, rev_decay=0.7, rev_mix=0.35),
    # 4 volume swells into reverse echoes and a long hall
    _pr(cmp_type=4, cmp_thr=-36.0, cmp_swell=0.9, cmp_rel=0.3, cmp_makeup=0.0, dly_type=5, dly_time=0.8, dly_fb=0.4,
        dly_mix=0.35, dly_color=0.3, rev_type=3, rev_decay=0.85, rev_mix=0.45),
    # 5 reverse rain on a plate
    _pr(dly_type=5, dly_time=0.6, dly_fb=0.45, dly_mix=0.45, dly_mode=0, dly_color=0.0, rev_type=2, rev_decay=0.6,
        rev_mix=0.3),
    # 6 slow blooming pad
    _pr(cmp_type=1, cmp_thr=-24.0, cmp_ratio=3.0, mod_type=2, mod_rate=0.25, mod_depth=0.6, mod_color=0.8, mod_mix=0.5,
        dly_type=0, rev_type=6, rev_decay=0.88, rev_color=0.75, rev_mix=0.55, rev_pre=0.06),
    # 7 glitch garden: 1/16 slices, dual echoes split from a plate
    _pr(tempo=96.0, mod_type=8, mod_sync=11, mod_depth=0.3, mod_color=0.75, mod_mix=1.0, routing=1, spread=0.4,
        dly_type=4, dly_sync=5, dly_fb=0.4, dly_mix=0.4, dly_color=0.3, rev_type=2, rev_decay=0.6, rev_mix=0.35),
    # 8 dual echoes (2/3), split from the hall, spread wide
    _pr(routing=1, spread=0.6, dly_type=4, dly_time=0.45, dly_fb=0.5, dly_mix=0.4, dly_color=0.4, rev_type=3,
        rev_decay=0.75, rev_mix=0.4),
    # 9 slow jet flanger, tape echo, hall
    _pr(mod_type=3, mod_rate=0.12, mod_depth=0.8, mod_color=0.65, mod_mix=0.5, dly_type=2, dly_time=0.42, dly_fb=0.4,
        dly_mix=0.25, rev_type=3, rev_decay=0.6, rev_mix=0.3),
    # 10 tremolo waves into dark analog echoes
    _pr(mod_type=5, mod_rate=3.5, mod_depth=0.6, mod_color=0.25, mod_mix=1.0, dly_type=3, dly_time=0.5, dly_fb=0.55,
        dly_mix=0.35, dly_color=0.4, rev_type=1, rev_decay=0.5, rev_mix=0.25),
    # 11 lo-fi radio, drifting
    _pr(amp_type=5, amp_gain=0.35, amp_cab=4, mod_type=7, mod_rate=0.5, mod_depth=0.5, mod_color=0.8, mod_mix=1.0,
        dly_type=2, dly_time=0.38, dly_fb=0.5, dly_mix=0.35, dly_color=0.85, dly_mode=2, rev_type=1, rev_decay=0.45,
        rev_mix=0.25),
    # 12 crunch amp in a big space
    _pr(cmp_type=1, cmp_thr=-20.0, cmp_ratio=4.0, amp_type=2, amp_gain=0.45, amp_cab=3, amp_treble=0.55,
        dly_type=3, dly_time=0.42, dly_fb=0.4, dly_mix=0.3, rev_type=3, rev_decay=0.7, rev_mix=0.35),
    # 13 lead into climbing octave echoes and a cloud
    _pr(cmp_type=1, amp_type=3, amp_gain=0.4, amp_cab=2, amp_mid=0.6, amp_level=0.7, dly_type=6, dly_sync=5, dly_fb=0.55, dly_mix=0.35,
        dly_color=0.5, rev_type=4, rev_decay=0.8, rev_mix=0.4),
    # 14 slow phaser, diffused echoes, plate
    _pr(mod_type=4, mod_rate=0.12, mod_depth=0.8, mod_color=0.6, mod_mix=0.5, dly_type=1, dly_time=0.6, dly_fb=0.5,
        dly_mix=0.3, dly_color=0.8, rev_type=2, rev_decay=0.65, rev_mix=0.3),
    # 15 split world: ping-pong left, cloud right, auto-pan
    _pr(routing=1, spread=1.0, owidth=1.3, mod_type=6, mod_rate=0.2, mod_depth=0.5, mod_mix=1.0, dly_type=1,
        dly_time=0.36, dly_fb=0.5, dly_mix=0.45, rev_type=4, rev_decay=0.85, rev_mix=0.5),
    # 16 clean amp, chorus, small room
    _pr(cmp_type=1, cmp_thr=-18.0, cmp_ratio=3.0, amp_type=1, amp_gain=0.2, amp_cab=1, mod_type=1, mod_rate=0.6,
        mod_depth=0.4, mod_mix=0.4, dly_type=0, rev_type=1, rev_decay=0.45, rev_mix=0.25),
]
PRESET_NAMES = ["SARTA CLOUD", "SHIMMER SKY", "TAPE DREAMS", "SWELL HALL", "REVERSE RAIN", "BLOOM PAD",
                "GLITCH GARDEN", "DUAL ECHOES", "SLOW JET", "TREMOLO WAVES", "LO-FI RADIO", "CRUNCH SPACE",
                "OCTAVE CLIMB", "PHASE DRIFT", "SPLIT WORLD", "CLEAN ROOM"]

ROUTES = ["1+2 Stereo", "1 to both", "2 to both", "Mono sum"]
LATENCY_NAMES = ["Low", "Mid", "Safe"]
LATENCY_FRAMES = [384, 768, 1536]          # output buffer: 8 / 16 / 32 ms
P_SOURCE = Param("source", "Source", "source", scope="ui")
P_USBIN = Param("usbin", "USB input", "usbin", scope="ui")
P_ROUTE = Param("route", "Channels", "enum", opts=ROUTES, scope="ui")
P_INGAIN = Param("ingain", "Input gain", "lin", 0, 4, 0.05, f_gain, scope="ui")
P_LEVEL = Param("outgain", "Level", "lin", 0, 1.5, 0.02, f_gain, scope="ui")
P_TRAILS = Param("trails", "Trails", "enum", opts=OFFON, scope="ui")
P_LATENCY = Param("latency", "Latency", "enum", opts=LATENCY_NAMES, scope="ui")
P_PRESET = Param("preset", "Preset", "preset", scope="ui")
P_SAVE = Param("save", "Save as", "action", scope="ui")
P_CLEAR = Param("clear", "Clear slot", "action", scope="ui")
P_CLOCK = Param("clock", "MIDI clock", "enum", opts=["Ignore", "Follow"], scope="ui")
P_CCMAP = Param("ccmap", "CC map", "action", scope="ui")
P_CCRESET = Param("ccreset", "Clear map", "action", scope="ui")
P_QUIT = Param("quit", "Quit", "action", scope="ui")           # 1.10.1: every BrickWorld app quits from SET

# What a MIDI CC can move. "on" switches the effect, "tap" is a tap-tempo footswitch, "freeze" holds the tails.
CC_TARGETS = {p.key: p for p in COMP_PARAMS + AMP_PARAMS + EQ_PARAMS + FLT_PARAMS + TAPE_PARAMS + MOD_PARAMS + DELAY_PARAMS + REVERB_PARAMS + GLOBAL_PARAMS}
CC_TARGETS["on"] = Param("on", "On/bypass", "switch")
CC_TARGETS["tap"] = Param("tap", "Tap", "tap")
CC_TARGETS["freeze"] = Param("freeze", "Freeze", "switch")
# PLAY page: a footswitch (127 pressed, 0 let go) = holding the arrow; an expression pedal = the position
PLAY_DIRS = ("up", "down", "left", "right")
for _d in PLAY_DIRS:
    CC_TARGETS["play_" + _d] = Param("play_" + _d, _d.capitalize(), "play")
CC_TARGETS["play_tuner"] = Param("play_tuner", "Tuner", "tuner")
# a joystick axis (centre 64): horizontal = left / right, vertical = up / down (for example a keyboard's joystick)
CC_TARGETS["play_x"] = Param("play_x", "Joystick L/R", "axis")
CC_TARGETS["play_y"] = Param("play_y", "Joystick U/D", "axis")
AXIS_DEAD = 4                           # 60..68 counts as the centre, so a joystick at rest is really at rest
AXIS_LEARN = 24                         # learning an axis needs a clear move (64 +/- 24), so a small wobble is ignored
PLAY_TARGETS = [("CMP", "cmp_type", CMP_TYPES, "LESS COMP", "MORE COMP"),
                ("AMP", "amp_type", AMP_TYPES, "LESS GAIN", "MORE GAIN"),
                ("MOD", "mod_type", MOD_TYPES, "SLOWER", "FASTER"),
                ("DLY", "dly_type", DLY_TYPES, "LESS FEEDBACK", "MORE FEEDBACK"),
                ("REV", "rev_type", REV_TYPES, "LESS MIX", "BLOOM")]
PLAY_RISE, PLAY_FALL = 1.0, 0.35        # seconds to reach the end of the move / to glide back
FIXED_CCS = {120, 121, 123}
PB_CC = 128                             # pitch bend is stored in the CC map as number 128 (shown as PB)


def cc_label(key, p=None):
    prm = CC_TARGETS.get(key)
    if prm is None:
        return key.upper()
    sec = {"cmp": "COMP ", "amp": "AMP ", "mod": "MOD ", "dly": "DELAY ", "rev": "REVERB ",
           "play": "PLAY "}.get(key.split("_")[0], "")
    return sec + prm.lab(p).upper()


# Order of P_* in bafx.c
ENGINE_KEYS = ["on", "ingain", "outgain", "route", "trails", "freeze", "routing", "balance", "spread", "owidth",
               "cmp_type", "cmp_thr", "cmp_ratio", "cmp_atk", "cmp_rel", "cmp_makeup", "cmp_mix", "cmp_swell",
               "amp_type", "amp_gain", "amp_bass", "amp_mid", "amp_treble", "amp_cab", "amp_level",
               "mod_type", "mod_rate", "mod_depth", "mod_color", "mod_mix",
               "dly_type", "dly_time", "dly_fb", "dly_mix", "dly_mode", "dly_width", "dly_hicut", "dly_locut",
               "dly_moddepth", "dly_modrate", "dly_color",
               "rev_type", "rev_decay", "rev_pre", "rev_damp", "rev_locut", "rev_mod", "rev_color", "rev_mix",
               "amp_model",          # amp_model: the engine gets the serial of the loaded model, not the file name
               "gl_events", "gl_trig",
               "amp_ir",             # amp_ir: the engine gets the serial of the loaded IR, not the file name
               "eq_type", "eq_lcut", "eq_low", "eq_lowf", "eq_lmid", "eq_lmidf", "eq_hmid", "eq_hmidf", "eq_high",
               "eq_highf", "eq_hcut", "eq_q", "order",
               "rev_shift",
               "ef_thr", "ef_atk", "ef_rel", "ef_floor", "ef_mode",
               "flt_type", "ef_range", "ef_res", "ef_mix", "flt_pos",
               "tp_type", "tp_drive", "tp_wow", "tp_flut", "tp_age", "tp_hiss", "tp_drop", "tp_mix", "tp_pos", "tp_speed"]
STATUS_KEYS = ["in_l", "in_r", "out_l", "out_r", "load", "underruns", "cap_xruns", "rs_under", "fill", "ppm",
               "cap_open", "play_open", "rt", "cap_period", "play_buffer", "cur_time", "blocks", "cap_rate",
               "target", "priming", "cap_ch", "rs_over", "play_period", "rt_cap", "cap_frames", "cap_reads", "cap_raw",
               "cap_buffer", "cap_opens", "wpos", "nan_resets", "gr", "glitch_ev", "glitch_count", "frz", "tank_pk",
               "tank_clip", "dly_tail", "rev_tail", "cap_fmt", "cap_max_l", "cap_max_r",
               "tun_pk", "perf_y", "perf_x", "nx_load", "ef_amt", "ef_lvl", "tp_vu", "tp_spd_now", "tp_drop_now", "tp_fl"]
GLITCH_NAMES = ["", "REPEAT", "REVERSE", "OCTAVE", "STOP", "DROP",
                "SHUFFLE", "RATCHET UP", "RATCHET DOWN", "PACKET LOSS", "CRUSH", "COMB",
                "MOSAIC", "GRAIN SCATTER", "BIT FLIP", "FFT FREEZE", "FFT BLUR"]
GLITCH_SHORT = ["", "RPT", "REV", "OCT", "STP", "DRP", "SHF", "RT+", "RT-", "PKT", "CRU", "CMB", "MOS", "GRN", "BIT", "SFZ", "BLR"]
GLITCH_TINY = ["", "RP", "RV", "OC", "ST", "DR", "SH", "R+", "R-", "PK", "CR", "CM", "MO", "GR", "BF", "SF", "BL"]   # chain of 13+
GLITCH_HELP = ["", "REPEATS THE SLICE BEFORE (STUTTER)", "PLAYS IT BACKWARDS", "ONE OCTAVE UP", "SLOWS DOWN TO A STOP",
               "SILENCE", "AN OLDER SLICE, UP TO 2.7 S BACK", "REPEATS GETTING FASTER", "REPEATS GETTING SLOWER",
               "BITS GO MISSING, LIKE A BAD STREAM", "LOWER RATE AND BITS, JUMPING", "METALLIC RING ON A NOTE",
               "TINY LOOPS, SPREAD LEFT AND RIGHT", "SHORT GRAINS, THE PITCH WANDERS", "LOW BITS GO BAD, DIGITAL GRIT",
               "HOLDS THE SOUND AS A SHIMMERING PAD", "SMEARS THE SOUND INTO A WASH"]
NUM_GLITCH = len(GLITCH_NAMES) - 1
GL_ALL = (1 << NUM_GLITCH) - 1
EV_COLS = 5                                      # the events grid: 5 x 4


def glitch_mask(p):
    """The glitch events switched on (bit n = event n+1). Presets from before 1.5.0 have -1: their old
    Variety (Color) setting opened the first five events in a fixed order, so they keep sounding the same."""
    m = int(p.get("gl_events", -1))
    if m >= 0:
        return m & GL_ALL
    c = float(p.get("mod_color", 0.5))
    return 1 | (2 if c > 0.2 else 0) | (4 if c > 0.45 else 0) | (8 if c > 0.65 else 0) | (16 if c > 0.85 else 0)


NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def detect_pitch(x, sr, fmin=28.0, fmax=1600.0, thr=0.15):
    """YIN pitch detector (de Cheveigne and Kawahara 2002) on a mono block. Returns (Hz, clarity 0..1) or
    (0, 0) when there is no clear pitch. Difference function with FFTs, so it stays fast in NumPy."""
    x = np.asarray(x, np.float64)
    n = len(x)
    tmax = min(int(sr / fmin) + 2, n // 2)
    tmin = max(2, int(sr / fmax))
    w = n - tmax                                  # integration window
    if w < tmax or tmin >= tmax:
        return 0.0, 0.0
    x = x - x.mean()
    size = 1 << int(np.ceil(np.log2(n + w)))
    fx = np.fft.rfft(x, size)
    fw = np.fft.rfft(x[:w], size)
    corr = np.fft.irfft(fx * np.conj(fw), size)[:tmax]            # sum x[j] x[j+tau], j < w
    cs = np.concatenate(([0.0], np.cumsum(x * x)))
    e0 = cs[w]                                                     # sum x[j]^2, j < w
    et = cs[w:w + tmax] - cs[:tmax]                                # sum x[j+tau]^2, j < w
    d = e0 + et - 2.0 * corr
    d[0] = 0.0
    run = np.cumsum(d[1:])
    cm = np.ones(tmax)
    cm[1:] = d[1:] * np.arange(1, tmax) / np.maximum(run, 1e-12)
    below = np.nonzero(cm[tmin:tmax - 1] < thr)[0]
    if len(below):
        t = int(below[0]) + tmin
        while t + 1 < tmax - 1 and cm[t + 1] < cm[t]:
            t += 1
    else:
        t = int(np.argmin(cm[tmin:tmax - 1])) + tmin
        if cm[t] > 0.35:
            return 0.0, 0.0
    a, b, c = cm[t - 1], cm[t], cm[t + 1]
    den = a - 2 * b + c
    tt = t + (0.5 * (a - c) / den if abs(den) > 1e-12 else 0.0)
    return float(sr / _refine_period(x, tt)), float(max(0.0, 1.0 - b))


def _refine_period(x, tau):
    """Sharpen a period estimate (in samples): upsample (FFT) so the period is at least 400 samples long,
    then fit a parabola to the difference function next to it. Short periods (high notes) need this:
    plain YIN interpolation is off by a few cents there."""
    u = int(min(16, max(1, math.ceil(400.0 / tau))))
    n = len(x)
    if u > 1:
        y = np.fft.irfft(np.fft.rfft(x), n * u) * u
    else:
        y = x
    m = int(0.06 * len(y))                        # skip the ends (FFT upsampling rings at the edges)
    y = y[m:len(y) - m]
    lc = tau * u
    w = len(y) - int(lc) - 3 * u - 2
    if w < lc:
        return tau
    lags = np.arange(max(2, int(lc) - 2 * u), int(lc) + 2 * u + 1)
    a = y[:w]
    d = np.array([np.dot(a - y[L:L + w], a - y[L:L + w]) for L in lags])
    k = int(np.argmin(d))
    if k == 0 or k == len(d) - 1:
        return tau
    p, q, r = d[k - 1], d[k], d[k + 1]
    den = p - 2 * q + r
    best = lags[k] + (0.5 * (p - r) / den if abs(den) > 1e-12 else 0.0)
    return best / u


def note_of(hz, ref=440.0):
    """(note name, octave, cents off -50..50) of a frequency, with A4 = ref."""
    m = 69.0 + 12.0 * math.log2(hz / ref)
    k = int(round(m))
    return NOTE_NAMES[k % 12], k // 12 - 1, (m - k) * 100.0


def delay_seconds(p, bpm=None):
    """Delay time actually used: free time, or the note value at the tempo (preset tempo or MIDI clock)."""
    s = int(p["dly_sync"])
    t = float(p["dly_time"]) if s == 0 else 60.0 / (bpm or p["tempo"]) * SYNC[s][1]
    top = REV_MAX_TIME if int(p["dly_type"]) == 5 else MAX_TIME
    while t > top:                      # too long for the line: drop an octave rather than clip
        t /= 2
    return t


# Glitch slices: the engine keeps 2.7 s of sound, so a slice is at most 65472 samples (1364 ms) and at least
# 25 ms (40 per second). The Slices row stays inside that, so what it shows is what you hear.
GL_RATE_LO, GL_RATE_HI = SR / 65472.0, 40.0


def glitch_slice_ms(p, bpm=None):
    return 1000.0 / clamp(mod_rate_hz(p, bpm), GL_RATE_LO, GL_RATE_HI)


def dly_modrate_hz(p, bpm=None):
    """Delay modulation rate (1.8): free, or one cycle per note value at the tempo."""
    s = int(p.get("dly_modsync", 0))
    if s <= 0 or s >= len(SYNC):
        return float(p["dly_modrate"])
    return (bpm or p["tempo"]) / 60.0 / SYNC[s][1]


def mod_rate_hz(p, bpm=None):
    """Mod LFO rate (glitch: slices per second): free, or one cycle per note value at the tempo."""
    s = int(p["mod_sync"])
    if s == 0:
        return float(p["mod_rate"])
    return (bpm or p["tempo"]) / 60.0 / SYNC[s][1]


def dual_ratio(p):
    return int(clamp(p["dly_color"] * 7.99, 0, 7))


# ---- small RBJ biquad helpers for the AMP page picture (the same formulas as bafx.c)
def _bq(kind, fc, q, db, f):
    w0 = 2 * math.pi * fc / SR
    c, s = math.cos(w0), math.sin(w0)
    al, A = s / (2 * q), 10 ** (db / 40)
    if kind == "hp":
        b, a = [(1 + c) / 2, -(1 + c), (1 + c) / 2], [1 + al, -2 * c, 1 - al]
    elif kind == "lp":
        b, a = [(1 - c) / 2, 1 - c, (1 - c) / 2], [1 + al, -2 * c, 1 - al]
    elif kind == "peak":
        b, a = [1 + al * A, -2 * c, 1 - al * A], [1 + al / A, -2 * c, 1 - al / A]
    elif kind == "ls":
        sq = 2 * math.sqrt(A) * al
        b = [A * ((A + 1) - (A - 1) * c + sq), 2 * A * ((A - 1) - (A + 1) * c), A * ((A + 1) - (A - 1) * c - sq)]
        a = [(A + 1) + (A - 1) * c + sq, -2 * ((A - 1) + (A + 1) * c), (A + 1) + (A - 1) * c - sq]
    else:
        sq = 2 * math.sqrt(A) * al
        b = [A * ((A + 1) + (A - 1) * c + sq), -2 * A * ((A - 1) + (A + 1) * c), A * ((A + 1) + (A - 1) * c - sq)]
        a = [(A + 1) - (A - 1) * c + sq, 2 * ((A - 1) - (A + 1) * c), (A + 1) - (A - 1) * c - sq]
    z = np.exp(-1j * 2 * np.pi * f / SR)
    h = (b[0] + b[1] * z + b[2] * z * z) / (a[0] + a[1] * z + a[2] * z * z)
    return 20 * np.log10(np.maximum(np.abs(h), 1e-6))


CAB_FILTERS = [[], [("hp", 90, .7, 0), ("peak", 2200, 1, 3), ("lp", 5200, .9, 0), ("lp", 7500, .6, 0)],
               [("hp", 80, .7, 0), ("peak", 120, 1.2, 2.5), ("peak", 2500, 1, 2), ("lp", 5500, .8, 0)],
               [("hp", 70, .7, 0), ("peak", 110, 1.3, 4), ("peak", 400, 1, -3), ("lp", 4500, .9, 0)],
               [("hp", 400, .7, 0), ("peak", 1500, .8, 4), ("lp", 3000, .9, 0), ("lp", 3500, .7, 0)], []]


# ----------------------------------------------------------------------------- cabinet IR (1.6.0)
IR_MAX = 4096           # samples the engine uses (85 ms): plenty for a speaker cabinet


def ir_files():
    try:
        return sorted((f for f in os.listdir(IRS_DIR) if f.lower().endswith(".wav") and not f.startswith(".")),
                      key=str.lower)
    except OSError:
        return []


def read_wav(path):
    """(mono float32 samples, rate) from a WAV file: PCM 8/16/24/32 bit or float 32/64, any channels (averaged)."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("NOT A WAV FILE")
    pos, fmt, raw = 12, None, None
    while pos + 8 <= len(data):
        cid, size = data[pos:pos + 4], int.from_bytes(data[pos + 4:pos + 8], "little")
        body = data[pos + 8:pos + 8 + size]
        if cid == b"fmt ":
            tag, ch, rate = int.from_bytes(body[0:2], "little"), int.from_bytes(body[2:4], "little"), int.from_bytes(body[4:8], "little")
            bits = int.from_bytes(body[14:16], "little")
            if tag == 0xFFFE and len(body) >= 26:
                tag = int.from_bytes(body[24:26], "little")
            fmt = (tag, ch, rate, bits)
        elif cid == b"data":
            raw = body
        pos += 8 + size + (size & 1)
    if not fmt or raw is None:
        raise ValueError("BROKEN WAV FILE")
    tag, ch, rate, bits = fmt
    if ch < 1 or rate < 8000:
        raise ValueError("BROKEN WAV FILE")
    if tag == 3 and bits in (32, 64):
        x = np.frombuffer(raw[:len(raw) // (bits // 8) * (bits // 8)], "<f4" if bits == 32 else "<f8").astype(np.float64)
    elif tag == 1 and bits == 8:
        x = (np.frombuffer(raw, np.uint8).astype(np.float64) - 128) / 128
    elif tag == 1 and bits == 16:
        x = np.frombuffer(raw[:len(raw) // 2 * 2], "<i2") / 32768.0
    elif tag == 1 and bits == 24:
        b = np.frombuffer(raw[:len(raw) // 3 * 3], np.uint8).reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        x = np.where(v >= 1 << 23, v - (1 << 24), v) / float(1 << 23)
    elif tag == 1 and bits == 32:
        x = np.frombuffer(raw[:len(raw) // 4 * 4], "<i4") / 2147483648.0
    else:
        raise ValueError("WAV FORMAT NOT SUPPORTED")
    x = x[:len(x) // ch * ch].reshape(-1, ch).mean(axis=1)
    return x, rate


def prepare_ir(x, rate):
    """IR as the engine wants it: at SR, silence at the start cut, IR_MAX long with a short fade out, and levelled so
    the average gain over 100 Hz - 5 kHz is 0 dB (loud and quiet IR files then play at about the same level).
    Returns (samples float32, response in dB at 256 points from 40 Hz to 12 kHz for the screen)."""
    x = np.asarray(x, np.float64)
    if len(x) < 8 or not np.isfinite(x).all() or np.abs(x).max() < 1e-9:
        raise ValueError("EMPTY IR")
    if rate != SR:                                  # resample through the spectrum (fine for a short IR)
        n = len(x)
        m = max(8, int(round(n * SR / rate)))
        X = np.fft.rfft(x)
        Y = np.zeros(m // 2 + 1, complex)
        k = min(len(X), len(Y))
        Y[:k] = X[:k]
        x = np.fft.irfft(Y, m) * (m / n)
    pk = np.abs(x).max()
    first = int(np.argmax(np.abs(x) > pk * 0.001))  # skip silence before the IR starts (less delay)
    x = x[max(0, first - 8):][:IR_MAX]
    nf = min(256, len(x) // 4)
    if nf > 0:
        x[-nf:] *= np.linspace(1, 0, nf)
    H = np.abs(np.fft.rfft(x, 16384))
    fr = np.fft.rfftfreq(16384, 1 / SR)
    band = (fr >= 100) & (fr <= 5000)
    w = 1 / np.maximum(fr[band], 1)                 # every octave counts the same
    g = math.sqrt(float((H[band] ** 2 * w).sum() / w.sum()))
    if g < 1e-9:
        raise ValueError("EMPTY IR")
    x /= g
    f = 40 * (12000 / 40) ** (np.arange(256) / 255)
    resp = 20 * np.log10(np.maximum(np.interp(f, fr, H / g), 1e-6))
    return x.astype(np.float32), resp


class CabIR:
    """Loads the cabinet IR a preset asks for and hands it to the engine with a new serial (1-127)."""

    def __init__(self, engine):
        self.engine = engine
        self.serial, self.name, self.state, self.info = 0, "", "none", {}
        self.resp = None                            # dB at 256 points, 40 Hz .. 12 kHz
        self.want, self.t_want = "", 0.0
        self.next_serial = 1
        self.toast = None
        os.makedirs(IRS_DIR, exist_ok=True)

    def request(self, name):
        if name == self.want:
            return
        self.want, self.t_want = name, time.time()
        if not name:
            self.serial, self.name, self.state, self.resp = 0, "", "none", None
        else:
            self.state = "wait"

    def tick(self):
        if self.state != "wait" or time.time() - self.t_want < 0.25:
            return
        name = self.want
        try:
            x, rate = read_wav(os.path.join(IRS_DIR, name))
            h, resp = prepare_ir(x, rate)
        except FileNotFoundError:
            self.serial, self.name, self.state, self.resp = 0, name, "missing", None
            self.toast = (f"IR {short_model(name, 16)}: NOT FOUND", 4)
            print(f"ir: {name}: not found", flush=True)
            return
        except Exception as e:
            self.serial, self.name, self.state, self.resp = 0, name, "error", None
            msg = str(e).upper() if str(e).isupper() else "CAN'T READ IT"
            self.toast = (f"IR {short_model(name, 14)}: {msg}", 4)
            print(f"ir: {name}: {e}", flush=True)
            return
        sn = self.next_serial
        self.next_serial = sn % 127 + 1
        h = np.ascontiguousarray(h, np.float32)
        self.engine.lib.eng_ir_set(self.engine.h, h.ctypes.data, len(h), sn)
        self.serial, self.name, self.state, self.resp = sn, name, "ok", resp
        self.info = {"rate": rate, "ms": len(x) / rate * 1000}
        print(f"ir: {name}: {len(x)} samples at {rate} Hz ({self.info['ms']:.0f} ms), using {len(h)}", flush=True)
        self.toast = (f"IR {short_model(name, 18)}  {self.info['ms']:.0f} MS", 2.5)

    def engine_serial(self, p):
        if int(p["amp_type"]) == 0 or int(p["amp_cab"]) != CAB_IR:
            return 0
        if self.state == "ok" and self.name == p["amp_ir"]:
            return self.serial
        return self.serial if self.state == "wait" else 0

    def label(self, name):
        if not name:
            return "None (L/R)"
        if name != self.want or self.state == "wait":
            return "Loading..."
        return {"missing": "NOT FOUND", "error": "CAN'T READ"}.get(self.state, short_model(name))



# ----------------------------------------------------------------------------- native engine

def load_lib():
    import ctypes as C
    import platform
    m = platform.machine().lower()
    name = {"aarch64": "libbafx_aarch64.so", "arm64": "libbafx_aarch64.so", "x86_64": "libbafx_x86_64.so",
            "amd64": "libbafx_x86_64.so"}.get(m)
    if not name or not sys.platform.startswith("linux"):
        _fatal(f"no native engine for {sys.platform}/{m} (BrickAmbientFX needs Linux: the Brick or a Linux PC)")
    lib = C.CDLL(os.path.join(HERE, "native", name))
    vp, ci, cs = C.c_void_p, C.c_int, C.c_char_p
    lib.eng_create.restype, lib.eng_create.argtypes = vp, [ci, ci]
    for fn, args in (("eng_set_params", [vp, vp]), ("eng_process", [vp, vp, vp, ci]), ("eng_clear", [vp]),
                     ("eng_set_capture", [vp, cs]), ("eng_set_buffer", [vp, ci])):
        f = getattr(lib, fn)
        f.restype, f.argtypes = None, args
    lib.eng_status.restype, lib.eng_status.argtypes = ci, [vp, vp, ci]
    lib.eng_start.restype, lib.eng_start.argtypes = ci, [vp, cs, cs, ci]
    lib.eng_cap_format.restype, lib.eng_cap_format.argtypes = None, [vp, ci, ci]
    lib.eng_perf.restype, lib.eng_perf.argtypes = None, [vp, ci, C.c_float, C.c_float]
    lib.eng_perf_move.restype, lib.eng_perf_move.argtypes = None, [vp, ci, vp, ci, C.c_float, C.c_float]
    lib.eng_perf_amounts.restype, lib.eng_perf_amounts.argtypes = None, [vp, vp]
    lib.eng_scope.restype, lib.eng_scope.argtypes = ci, [vp, vp, ci]
    lib.eng_tuner.restype, lib.eng_tuner.argtypes = None, [vp, ci, ci]
    lib.eng_tuner_read.restype, lib.eng_tuner_read.argtypes = ci, [vp, vp, ci]
    lib.eng_neural_set.restype, lib.eng_neural_set.argtypes = None, [vp, vp, vp, C.c_float, ci]
    lib.eng_neural_state.restype, lib.eng_neural_state.argtypes = None, [vp, vp]
    lib.eng_ir_set.restype, lib.eng_ir_set.argtypes = None, [vp, vp, ci, ci]
    for fn in ("eng_device", "eng_cap_device", "eng_error", "eng_cap_error"):
        getattr(lib, fn).restype, getattr(lib, fn).argtypes = cs, [vp]
    print(f"dsp: native {name} (version {lib.bafx_version()})", flush=True)
    return lib


class Engine:
    def __init__(self, lib):
        self.lib = lib
        self.h = lib.eng_create(SR, BLOCK)
        self.pbuf = np.zeros(len(ENGINE_KEYS), np.float32)
        self.sent = None
        self.st = np.zeros(len(STATUS_KEYS), np.float32)
        self.s = dict.fromkeys(STATUS_KEYS, 0.0)
        self.threaded = False
        self.lock = threading.Lock()

    def push(self, values):
        t = tuple(float(values[k]) for k in ENGINE_KEYS)
        with self.lock:
            if t != self.sent:
                self.pbuf[:] = t
                self.lib.eng_set_params(self.h, self.pbuf.ctypes.data)
                self.sent = t

    def refresh(self):
        self.lib.eng_status(self.h, self.st.ctypes.data, len(self.st))
        self.s = dict(zip(STATUS_KEYS, self.st.tolist()))
        return self.s

    def start_alsa(self, cap_devs, frames):
        play = ["plughw:0,0", "default"] if ALSA_DEVICE in ("default", "auto") else [ALSA_DEVICE, "plughw:0,0", "default"]
        ok = self.lib.eng_start(self.h, "\n".join(play).encode(), "\n".join(cap_devs).encode(), frames)
        self.threaded = bool(ok)
        return ok

    def set_capture(self, cap_devs):
        self.lib.eng_set_capture(self.h, "\n".join(cap_devs).encode())

    def set_format(self, fmt, rate):
        """Format and rate for the next capture open (the engine falls back to S16_LE by itself)."""
        self.lib.eng_cap_format(self.h, ALSA_FMT.get(fmt, 2), int(rate))

    def perf(self, target, x, y):
        """PLAY page gestures: target 0..4 (CMP, AMP, MOD, DLY, REV), x left/right, y the filter, -1..1."""
        self.lib.eng_perf(self.h, int(target), float(x), float(y))

    def perf_move(self, target, wants, direct_mask, rise, fall):
        """PLAY moves run by the engine: wants 0..1 for up, down, left, right; bit d of direct_mask = follow
        that one directly (pedal / joystick), otherwise ramp in rise / fall seconds."""
        w = np.asarray(wants, np.float32)
        self.lib.eng_perf_move(self.h, int(target), w.ctypes.data, int(direct_mask), float(rise), float(fall))

    def perf_amounts(self):
        a = np.zeros(4, np.float32)
        self.lib.eng_perf_amounts(self.h, a.ctypes.data)
        return a

    def scope(self, n):
        """The last n output frames as an (n, 2) array."""
        buf = np.zeros((n, 2), np.float32)
        self.lib.eng_scope(self.h, buf.ctypes.data, n)
        return buf

    def tuner(self, on, mute=False):
        self.lib.eng_tuner(self.h, 1 if on else 0, 1 if mute else 0)

    def tuner_read(self, n):
        buf = np.zeros(n, np.float32)
        sr = self.lib.eng_tuner_read(self.h, buf.ctypes.data, n)
        return buf, sr

    def text(self, fn):
        return getattr(self.lib, fn)(self.h).decode(errors="replace")


# ---------- neural amp (1.4.0)
NX_MAX_COST = 45.0      # % of one core measured at load: above this the model is refused (the effects need the rest)
NX_WARN_COST = 30.0     # above this it plays, with a warning
NX_EXTS = (".nam", ".json")


def model_files():
    try:
        return sorted((f for f in os.listdir(MODELS_DIR) if f.lower().endswith(NX_EXTS) and not f.startswith(".")),
                      key=str.lower)
    except OSError:
        return []


_MODEL_CHARS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.,-+()&' ")


def short_model(name, n=22):
    """File name as the LCD can show it: no extension, upper case, characters the font lacks become spaces."""
    base = os.path.splitext(name)[0].upper().replace("_", " ")
    base = " ".join("".join(c if c in _MODEL_CHARS else " " for c in base).split()) or "MODEL"
    return base if len(base) <= n else base[:n - 1].rstrip() + "."


class NeuralAmp:
    """Loads neural amp models (libnamx: NAM + AIDA-X) in a thread and hands them to the engine.
    Each load gets a new serial; the engine crossfades to it when P_AMP_MODEL says that serial.
    Models the engine no longer uses are freed here (never while the audio thread may touch them)."""

    def __init__(self, engine):
        self.engine = engine
        self.lib = None
        self.err = ""
        try:
            import ctypes as C
            import platform
            m = platform.machine().lower()
            name = {"aarch64": "libnamx_aarch64.so", "arm64": "libnamx_aarch64.so", "x86_64": "libnamx_x86_64.so",
                    "amd64": "libnamx_x86_64.so"}.get(m, "")
            lib = C.CDLL(os.path.join(HERE, "native", name))
            lib.namx_load.restype, lib.namx_load.argtypes = C.c_void_p, [C.c_char_p, C.c_char_p, C.c_int, C.c_float]
            lib.namx_free.restype, lib.namx_free.argtypes = None, [C.c_void_p]
            self.fn = C.cast(lib.namx_process, C.c_void_p).value
            self.C = C
            self.lib = lib
            print(f"neural: {name} (version {lib.namx_version()}), models in {MODELS_DIR}", flush=True)
            try:
                cf = "/sys/devices/system/cpu/cpu0/cpufreq/"
                rd = lambda n: open(cf + n).read().strip()
                print(f"neural: cpu {int(rd('scaling_cur_freq')) // 1000} MHz (max {int(rd('scaling_max_freq')) // 1000}, "
                      f"governor {rd('scaling_governor')})", flush=True)
            except Exception:
                pass
        except Exception as e:
            self.err = str(e)
            print("neural: library not loaded:", e, flush=True)
        self.serial = 0             # serial of the model that plays for `name` (0 = none)
        self.name = ""              # file the current serial belongs to
        self.state = "none"         # none / wait / loading / ok / missing / heavy / error / nolib
        self.info = {}
        self.want = ""
        self.t_want = 0.0
        self.busy = False
        self.result = None
        self.handles = {}           # serial -> handle
        self.next_serial = 1
        self.t_gc = 0.0
        self.toast = None           # message for the app to show
        self.max_cost, self.warn_cost = NX_MAX_COST, NX_WARN_COST   # set by the app from settings.json
        os.makedirs(MODELS_DIR, exist_ok=True)

    def request(self, name):
        """The preset wants this model ("" = none). Loads after a short pause, so stepping through files is quick."""
        if name == self.want:
            return
        self.want = name
        self.t_want = time.time()
        if not name:
            self.serial, self.name, self.state, self.info = 0, "", "none", {}
        elif self.lib is None:
            self.serial, self.name, self.state = 0, name, "nolib"
        else:
            self.state = "wait"

    def _load(self, name):
        path = os.path.join(MODELS_DIR, name)
        buf = self.C.create_string_buffer(600)
        t0 = time.time()
        h = self.lib.namx_load(path.encode(), buf, 600, self.max_cost)
        info = dict(kv.split("=", 1) for kv in buf.value.decode(errors="replace").split(";") if "=" in kv)
        info["load_ms"] = f"{(time.time() - t0) * 1000:.0f}"
        self.result = (name, h, info)

    def tick(self):
        now = time.time()
        if self.result is not None:
            name, h, info = self.result
            self.result, self.busy = None, False
            print(f"neural: {name}: {info}", flush=True)
            if name != self.want:                       # the user moved on meanwhile
                if h:
                    self.lib.namx_free(h)
            elif h:
                sn = self.next_serial
                self.next_serial = sn % 60000 + 1
                self.handles[sn] = h
                db = float(info.get("norm", 0))
                self.engine.lib.eng_neural_set(self.engine.h, self.fn, h, 10 ** (db / 20), sn)
                self.serial, self.name, self.info = sn, name, info
                cost = float(info.get("cost", 0))
                self.state = "ok"
                tag = f"{info.get('kind', '')} {info.get('size', '')}".strip()
                if cost > self.warn_cost:
                    self.toast = (f"HEAVY MODEL {tag} CPU {cost:.0f}%: MAY CLICK", 4)
                else:
                    self.toast = (f"{short_model(name, 18)}  {tag}  CPU {cost:.0f}%", 2.5)
            else:
                self.serial, self.name, self.info = 0, name, info
                err = info.get("error", "ERROR")
                self.state = ("missing" if "NOT FOUND" in err else "heavy" if "HEAVY" in err else "error")
                extra = f": {info['size']} CPU {float(info['cost']):.0f}%" if "cost" in info and "size" in info else ""
                self.toast = (f"{err}{extra}" if extra else f"{short_model(name, 16)}: {err}", 4)
        if (self.state == "wait" and not self.busy and self.lib is not None and now - self.t_want > 0.35
                and self.want):
            self.busy = True
            self.state = "loading"
            threading.Thread(target=self._load, args=(self.want,), daemon=True).start()
        if now - self.t_gc > 0.5 and self.handles:
            self.t_gc = now
            st = np.zeros(2, np.int32)
            self.engine.lib.eng_neural_state(self.engine.h, st.ctypes.data)
            keep = {int(st[0]), int(st[1]), self.serial}
            for sn in [k for k in self.handles if k not in keep]:
                self.lib.namx_free(self.handles.pop(sn))

    def engine_serial(self, p):
        """What the engine gets in amp_model: the serial of the model of this preset once it is ready. While the
        next one loads, the one before keeps playing (no gap); a model that failed plays nothing (dry)."""
        if int(p["amp_type"]) != AMP_NEURAL:
            return 0
        if self.state == "ok" and self.name == p["amp_model"]:
            return self.serial
        return self.serial if self.state in ("wait", "loading") else 0

    def label(self, name):
        if not name:
            return "None (L/R)"
        if name != self.want or self.state in ("wait", "loading"):
            return "Loading..."
        return short_model(name)            # what went wrong (not found, too heavy...) shows in the graph and a toast

    def status(self, name):
        return {"missing": "NOT FOUND", "heavy": "TOO HEAVY", "error": "ERROR", "nolib": "NO LIBRARY"}.get(
            self.state, "") if name == self.want else ""


def capture_cards():
    """[(card id, name)] of the USB sound cards that can record. Card 0 is the Brick's own codec."""
    out = []
    try:
        with open(ASOUND_CARDS) as f:
            lines = f.read().splitlines()
    except OSError:
        return out
    base = os.path.dirname(ASOUND_CARDS)
    for ln in lines:
        m = re.match(r"\s*(\d+)\s+\[(\S+)\s*\]:\s*(.*)", ln)
        if not m:
            continue
        n, cid, desc = int(m.group(1)), m.group(2), m.group(3)
        if n == 0 or not glob.glob(os.path.join(base, f"card{n}", "pcm*c")):
            continue
        name = desc.split(" - ", 1)[1] if " - " in desc else desc
        out.append((cid, " ".join(name.split()) or cid))
    return out


def card_number(cid):
    try:
        with open(ASOUND_CARDS) as f:
            for ln in f:
                m = re.match(r"\s*(\d+)\s+\[(\S+)\s*\]", ln)
                if m and m.group(2) == cid:
                    return int(m.group(1))
    except OSError:
        pass
    return None


def capture_devices(cid):
    """Record devices of a card (the N of DEV=N), from /proc/asound/cardX/pcmNc. Some USB adapters have more
    than one (for example a mic input and a line input on the same card)."""
    num = card_number(cid) if cid else None
    if num is None:
        return []
    devs = []
    for d in glob.glob(os.path.join(os.path.dirname(ASOUND_CARDS), f"card{num}", "pcm*c")):
        m = re.search(r"pcm(\d+)c$", d)
        if m:
            devs.append(int(m.group(1)))
    return sorted(devs)


def capture_info(cid, dev):
    """Formats, channel counts and rates of a USB capture device, from the "Capture:" block of
    /proc/asound/cardN/streamX (USB audio makes one stream file per PCM device). {} when unknown."""
    n = card_number(cid) if cid else None
    if n is None:
        return {}
    try:
        with open(os.path.join(os.path.dirname(ASOUND_CARDS), f"card{n}", f"stream{dev}")) as f:
            text = f.read()
    except OSError:
        return {}
    i = text.find("Capture:")
    if i < 0:
        return {}
    block = text[i:]
    j = block.find("Playback:")
    if j > 0:
        block = block[:j]
    info = {"formats": [], "channels": [], "rates": [], "ranges": []}
    for ln in block.splitlines():
        ln = ln.strip()
        if ln.startswith("Format:"):
            for fm in ln.split(":", 1)[1].split():
                if fm not in info["formats"]:
                    info["formats"].append(fm)
        elif ln.startswith("Channels:"):
            try:
                info["channels"].append(int(ln.split(":", 1)[1]))
            except ValueError:
                pass
        elif ln.startswith("Rates:"):
            v = ln.split(":", 1)[1]
            rng = re.match(r"\s*(\d+)\s*-\s*(\d+)", v)
            if rng:
                info["ranges"].append((int(rng.group(1)), int(rng.group(2))))
            else:
                for r in re.findall(r"\d+", v):
                    if int(r) not in info["rates"]:
                        info["rates"].append(int(r))
    return info


def pick_rate(info):
    """48000 if the device has it, otherwise the first rate it lists; SR when unknown."""
    rates, ranges = info.get("rates", []), info.get("ranges", [])
    if 48000 in rates or any(a <= 48000 <= b for a, b in ranges):
        return 48000
    if rates:
        return rates[0]
    if ranges:
        return ranges[0][1]
    return SR


ALSA_FMT = {"S16_LE": 2, "S24_LE": 6, "S32_LE": 10, "S24_3LE": 32}       # ALSA format codes for the engine
ALSA_FMT_NAME = {v: k for k, v in ALSA_FMT.items()}


def pick_format(info):
    """The device's own best capture format (some USB inputs only send real audio in their 24-bit mode)."""
    fm = info.get("formats", [])
    for f in ("S24_3LE", "S32_LE", "S24_LE", "S16_LE"):
        if f in fm:
            return f
    return "S16_LE"


def usb_mixer_setup(cid):
    """Log the USB card's mixer and switch on any capture switch that is off, or a capture volume left at 0.
    (A computer often does this by itself; on the Brick nothing does, and the input then sends silence.)
    Other controls are not touched."""
    exe = shutil.which("amixer")
    n = card_number(cid)
    if not exe or n is None:
        if n is not None:
            print(f"audio: mixer card {n}: amixer not found, not checked", flush=True)
        return
    try:
        out = subprocess.run([exe, "-c", str(n), "scontents"], capture_output=True, text=True, timeout=3).stdout
    except Exception as e:
        print(f"audio: amixer -c {n}: {e}", flush=True)
        return
    print(f"audio: mixer card {n} (amixer -c {n} scontents):\n" + "\n".join("  " + ln for ln in out.splitlines()), flush=True)
    blocks = re.split(r"(?m)^Simple mixer control ", out)
    for blk in blocks[1:]:
        lines = blk.splitlines()
        m = re.match(r"'(.+)',(\d+)", lines[0])
        if not m:
            continue
        name = f"{m.group(1)},{m.group(2)}"
        caps = next((ln.split(":", 1)[1].split() for ln in lines if "Capabilities:" in ln), [])
        vals = [ln.strip() for ln in lines if "Capture" in ln and "[" in ln and "Limits" not in ln]
        todo = []
        if "cswitch" in caps and any("[off]" in v for v in vals):
            todo.append(["cap"])
        if any(c.startswith("cvolume") for c in caps) and vals and all("[0%]" in v for v in vals):
            # unity gain (0 dB) when the control has a dB scale: no extra analogue gain, so no extra noise
            todo.append(["capture", "0dB"] if any("dB]" in v for v in vals) else ["capture", "80%"])
        for args in todo:
            r = subprocess.run([exe, "-c", str(n), "-q", "sset", name] + args, capture_output=True, text=True, timeout=3)
            if r.returncode != 0 and args[-1] == "0dB":
                args = ["capture", "80%"]
                r = subprocess.run([exe, "-c", str(n), "-q", "sset", name] + args, capture_output=True, text=True,
                                   timeout=3)
            print(f"audio: mixer card {n} '{name}' {' '.join(args)}: " + ("ok" if r.returncode == 0 else r.stderr.strip()),
                  flush=True)


def device_hw_params(cid, dev):
    """What the hardware really runs at while the device is open (format, channels, rate, period, buffer)."""
    num = card_number(cid) if cid else None
    if num is None:
        return {}
    try:
        with open(os.path.join(os.path.dirname(ASOUND_CARDS), f"card{num}", f"pcm{dev}c", "sub0", "hw_params")) as f:
            return dict(ln.split(":", 1) for ln in f.read().splitlines() if ":" in ln)
    except (OSError, ValueError):
        return {}


def opened_dev(name):
    """DEV number from an ALSA name the engine opened (plughw:CARD=x,DEV=1 or plughw:1,1)."""
    m = re.search(r"DEV=(\d+)", name or "") or re.search(r"hw:\d+,(\d+)", name or "")
    return int(m.group(1)) if m else None


class DesktopAudio:
    """Desktop test: a built-in stereo test phrase goes through the chain and out of SDL."""

    def __init__(self, engine):
        self.engine, self.ok, self.error = engine, False, None
        self.t = 0
        self.inbuf = np.zeros((BLOCK, 2), np.float32)
        self.outbuf = np.zeros((BLOCK, 2), np.float32)
        self.fifo = np.zeros((0, 2), np.float32)
        self.test = self._phrase()
        self.load = 0.0
        try:
            pygame.mixer.pre_init(SR, 32, 2, 512, allowedchanges=0)
            pygame.mixer.init()
            from pygame._sdl2.mixer import set_post_mix
            set_post_mix(self._cb)
            self.ok = True
            print("audio: SDL", pygame.mixer.get_init(), flush=True)
        except Exception as e:
            self.error = str(e)
            print("audio: desktop output unavailable:", e, flush=True)

    @staticmethod
    def _phrase():
        """Two bars of short plucks, left and right, so the echoes are easy to hear."""
        n = int(SR * 4.0)
        x = np.zeros((n, 2), np.float32)
        notes = [(0.0, 220, 0.5), (0.5, 330, 0.5), (1.5, 262, 0.5), (2.0, 196, 0.5)]
        for t0, f, pan in notes:
            i0, ln = int(t0 * SR), int(0.25 * SR)
            tt = np.arange(ln) / SR
            s = (np.sin(2 * np.pi * f * tt) + 0.3 * np.sin(4 * np.pi * f * tt)) * np.exp(-tt * 18) * 0.4
            x[i0:i0 + ln, 0] += s * (1 - pan * 0.6)
            x[i0:i0 + ln, 1] += s * (0.4 + pan * 0.6)
        return x

    def _block(self):
        n = len(self.test)
        idx = (self.t + np.arange(BLOCK)) % n
        self.inbuf[:] = self.test[idx]
        self.t = (self.t + BLOCK) % n
        self.engine.lib.eng_process(self.engine.h, self.inbuf.ctypes.data, self.outbuf.ctypes.data, BLOCK)
        return self.outbuf.copy()

    def _cb(self, _pm, mv):
        a = np.asarray(mv).view(np.float32)
        frames = len(a) // 2
        parts, have = [self.fifo], len(self.fifo)
        while have < frames:
            b = self._block()
            parts.append(b)
            have += len(b)
        buf = np.concatenate(parts)
        a[:] = buf[:frames].reshape(-1)
        self.fifo = buf[frames:]


# ----------------------------------------------------------------------------- MIDI in

class Midi:
    """Raw ALSA MIDI devices (/dev/snd/midiC*D*): CCs (learn, mapped parameters), program change (presets),
    MIDI clock (tempo). Rescans every 2 s, so a USB device can be plugged in at any time."""

    def __init__(self, app):
        self.app = app
        self.devices = []
        self.activity = 0.0
        self.ticks = []                 # times of the last MIDI clock ticks
        self.clock_bpm = None
        self.last_tick = 0.0
        self.events = []                # ("cc", num, val) / ("pc", prog), handled by the UI loop
        self.seen = 0                   # messages so far (the first 40 go to log.txt)
        self.lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True).start()

    def clock_running(self):
        return self.clock_bpm is not None and time.time() - self.last_tick < 0.5

    def _tick(self):
        now = time.time()
        if now - self.last_tick > 0.5:
            self.ticks = []
        self.last_tick = now
        self.ticks.append(now)
        if len(self.ticks) > 49:
            self.ticks = self.ticks[-49:]
        if len(self.ticks) >= 25:
            span = (self.ticks[-1] - self.ticks[0]) / (len(self.ticks) - 1) * 24
            bpm = 60.0 / span
            # round to 0.1 BPM and ignore jitter, so the delay time doesn't wobble
            if self.clock_bpm is None or abs(bpm - self.clock_bpm) > 0.4:
                self.clock_bpm = round(bpm, 1)

    def _feed(self, st, data):
        for b in data:
            if b >= 0xF8:
                if b == 0xF8:
                    self._tick()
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
            need = 1 if hi in (0xC0, 0xD0) else 2
            if len(st["data"]) == need:
                d = st["data"]
                st["data"] = []
                self.activity = time.time()
                with self.lock:
                    if hi == 0xB0:
                        self.events.append(("cc", d[0], d[1]))
                    elif hi == 0xC0:
                        self.events.append(("pc", d[0], 0))
                    elif hi == 0xE0:                # pitch bend: many keyboard joysticks send it left / right
                        self.events.append(("cc", PB_CC, d[1]))   # as a CC number of its own, centre 64
                    self.seen += 1
                    if self.seen <= 40:
                        print(f"midi: {'cc ' + str(d[0]) + ' = ' + str(d[1]) if hi == 0xB0 else 'pitch bend ' + str(d[1]) if hi == 0xE0 else 'program ' + str(d[0]) if hi == 0xC0 else hex(st['status'])}"
                              f" (channel {(st['status'] & 15) + 1})", flush=True)

    def take(self):
        with self.lock:
            ev, self.events = self.events, []
        return ev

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
                devs = [os.path.basename(p) for p in fds]
                if devs != self.devices:
                    print(f"midi: devices {devs or 'none'}", flush=True)
                self.devices = devs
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
                        self._feed(states[fd], data)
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


# ----------------------------------------------------------------------------- dot-matrix LCD (from BrickSampler)
# Dot-matrix LCD look: one orange on a very dark orange glass, 256x192 dots shown 4 px per dot.
# Everything is drawn into a small boolean grid; compose() turns it into dots with a few C-speed blits.
LCD_W, LCD_H, DOT = 256, 192, 4       # DOT is set again from the screen size before the LCD is built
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
▶ #.... ##... ###.. ####. ###.. ##... #....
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


# 1.9.0: I/O is now page 1/2 of the SET tab (one more press of the tab button goes on to 2/2); new FLT tab
PAGES = ["PLAY", "FX", "CMP", "AMP", "EQ", "FLT", "MOD", "DLY", "REV", "TAPE", "I/O", "SET"]   # 1.10.0: TAPE
TABS = ["PLAY", "FX", "CMP", "AMP", "EQ", "FLT", "MOD", "DLY", "REV", "TAPE", "SET"]
TAB_OF = {"I/O": "SET"}
FX_PAGES = ("FX", "CMP", "AMP", "EQ", "FLT", "MOD", "DLY", "REV", "TAPE")
P_DISPLAY = Param("display", "Colour", "enum", opts=PALETTE_NAMES, scope="ui")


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
            size = tuple(args.size)
            self.window = pygame.display.set_mode(size, pygame.FULLSCREEN if fullscreen else 0)
        elif fullscreen:
            # known console: its own screen size (1024x768 Brick, 640x480 RG40XXV); unknown: whatever the screen is
            self.window = pygame.display.set_mode(DEVICE_SCREEN or (0, 0), pygame.FULLSCREEN)
            if self.window.get_size()[0] < 200:          # odd driver answer: fall back to the old fixed size
                self.window = pygame.display.set_mode((SCREEN_W, SCREEN_H), pygame.FULLSCREEN)
        else:
            self.window = pygame.display.set_mode((int(SCREEN_W * args.scale), int(SCREEN_H * args.scale)))
        pygame.display.set_caption("BrickAmbientFX - Sarta Edition")
        if fullscreen:
            pygame.mouse.set_visible(False)
        ww, wh = self.window.get_size()
        # LCD dot size: the biggest whole number of pixels per dot that fits, so every dot stays sharp.
        # 1024x768 -> 4 px (as before). 640x480 -> 2 px (512x384), then scaled up by 1.25 to fill the screen.
        DOT = max(1, min(4, int(min(ww / LCD_W, wh / LCD_H))))
        lw, lh = LCD_W * DOT, LCD_H * DOT
        if (lw, lh) == (ww, wh):
            self.surf, self.view = self.window, None
        else:
            self.surf = pygame.Surface((lw, lh))
            k = min(ww / lw, wh / lh)
            self.view = pygame.Rect(0, 0, int(lw * k), int(lh * k))
            self.view.center = (ww // 2, wh // 2)
        self.scale = 1.0 if self.view is None else self.view.width / lw
        print(f"video: driver {pygame.display.get_driver()}, window {self.window.get_size()}, device {DEVICE or 'unknown'}"
              f"{' (' + DEVICE_NAME + ')' if DEVICE_NAME else ''}, dot {DOT} px, view {self.view.size if self.view else 'direct'}",
              flush=True)

        self._lcds = {}
        self.import_from_stable()
        self.load_settings()
        self.lcd = self.make_lcd()
        self.splash("1/3  Loading presets")
        self.load_presets()
        self.splash("2/3  Starting audio")
        self.engine = Engine(load_lib())
        self.nx = NeuralAmp(self.engine)
        self.ir = CabIR(self.engine)
        self.cur_card = None
        self.cur_dev = 0
        self.mixer_done = set()
        self.audio = None
        self.last_cap_change = time.time()
        if ON_DEVICE or AUDIO_BACKEND == "alsa":
            card = self.resolve_card()
            self.cur_card = card
            for cid, cname in capture_cards():
                print(f"audio: card {cid} ({cname}): record devices {capture_devices(cid)}", flush=True)
            dev = self.want_dev(card)
            self.cur_dev = dev
            self.prepare_input(card, dev)
            print(f"audio: input devices {self.cap_devs(card, dev)}; cards {capture_cards()}", flush=True)
            if not self.engine.start_alsa(self.cap_devs(card, dev), LATENCY_FRAMES[self.ui["latency"]]):
                print("audio: libasound not usable", flush=True)
        else:
            self.audio = DesktopAudio(self.engine)
        self.splash("3/3  Starting MIDI")
        self.midi = Midi(self)
        if self.engine.threaded:
            threading.Thread(target=self._audio_log, daemon=True).start()
        self.push()
        time.sleep(max(0.0, 1.0 - (time.time() - self._splash_t0)))

        self.page = PAGES.index("FX")
        self.sel = [0] * len(PAGES)
        # PLAY page
        self.play_mode = "scope"                # or "tuner"
        self.play_amt = dict.fromkeys(PLAY_DIRS, 0.0)
        self.play_cc = {}                       # direction -> (0..1, direct): from MIDI footswitch / pedal
        self.play_pedal = set()                 # directions moved by an expression pedal (not a footswitch)
        self.play_axis = {"x": 0.0, "y": 0.0}   # MIDI joystick, -1..1, follows the hand directly
        self.stick = {"x": 0.0, "y": 0.0}       # 1.8: the console's analog stick (RG40XXV) on the PLAY page, -1..1
        self.play_src = {}                      # direction -> "pedal" (follows a pedal) or "ramp"
        self.play_sent = None
        self.learn_pick = False                 # PLAY page: B pressed, waiting for the arrow / X to learn
        self.tuner_on = False
        self.tune = dict(hz=0.0, t=0.0, hist=[], next=0.0)
        self.scope_gain = 1.0
        self.last_loop = time.time()
        self.held = {}
        self.toast = ("", 0.0)
        self.select_combo = False
        self.y_used = False
        self.taps = []
        self.tap_flash = 0.0
        self.learn = None
        self.dialog = None
        self.dirty = True
        self.presets_dirty = 0.0
        self.running = True
        self.last_input = "pad" if ON_DEVICE else "keyboard"
        self.last_card_scan = 0.0
        self.logged_inputs = 0
        self.glitch_hist = []
        self.glitch_seen = 0
        self.key_map = {
            pygame.KSCAN_UP: "up", pygame.KSCAN_DOWN: "down", pygame.KSCAN_LEFT: "left", pygame.KSCAN_RIGHT: "right",
            pygame.KSCAN_Z: "a", pygame.KSCAN_RETURN: "a", pygame.KSCAN_X: "b", pygame.KSCAN_ESCAPE: "b",
            pygame.KSCAN_BACKSPACE: "b", pygame.KSCAN_SPACE: "x", pygame.KSCAN_LSHIFT: "y", pygame.KSCAN_RSHIFT: "y",
            pygame.KSCAN_T: "tap", pygame.KSCAN_F: "freeze", pygame.KSCAN_LEFTBRACKET: "l1",
            pygame.KSCAN_RIGHTBRACKET: "r1", pygame.KSCAN_COMMA: "l2", pygame.KSCAN_PERIOD: "r2",
            pygame.KSCAN_TAB: "select", pygame.KSCAN_PAGEUP: "up", pygame.KSCAN_PAGEDOWN: "down",
        }
        if getattr(self, "migrated", 0):
            self.show_toast(f"Your changed presets are now in slots 16+ ({self.migrated})", 6)
        elif self.engine.threaded and self.cur_card is None:
            self.show_toast("Connect a USB audio device", 5)
        else:
            self.show_toast("Hold SELECT to see the controls" if ON_DEVICE else "Desktop test: built-in test sound", 4)

    # ---------- setup
    def splash(self, step):
        print("startup:", step, flush=True)
        if not hasattr(self, "_splash_t0"):
            self._splash_t0 = time.time()
        try:
            n, total = (int(v) for v in step.split()[0].split("/"))
            label = step.split(None, 1)[1]
        except Exception:
            n, total, label = 0, 3, step
        L = self.lcd
        L.clear()
        L.frame(14, 18, 228, 110)
        L.frame(16, 20, 224, 106)
        L.ctext(128, 28, "BRICK", scale=2)
        L.ctext(128, 46, "AMBIENT FX", scale=3)
        L.ctext(128, 72, EDITION)
        # a reverb tail: dense, then thinning out
        rng = np.random.default_rng(3)
        for k in range(48):
            x = 30 + k * 4
            h = int(max(1, 16 * math.exp(-k / 16) * (0.5 + 0.5 * rng.random())))
            L.fill(x, 116 - h, 2, h)
        L.hline(28, 117, 201, dotted=True)
        seg_w = (228 - 4 * (total - 1)) / total
        for i in range(total):
            xs = 14 + int(i * (seg_w + 4))
            (L.fill if i < n else L.frame)(xs, 138, int(seg_w), 9)
        L.ctext(128, 156, label)
        L.text(2, 183, (DEVICE_NAME.upper() + " / KNULLI") if ON_DEVICE else "DESKTOP TEST BUILD")
        L.rtext(254, 183, f"V{VERSION} {BETA}".strip())
        self.present(full=True)
        pygame.event.pump()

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
            print(f"input: joystick {j.get_name()!r} buttons={j.get_numbuttons()}", flush=True)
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

    # ---------- settings and presets
    def import_from_stable(self):
        """The 1.4 betas lived in their own folder (brickambientfx14). When a copy runs from another folder than
        brickambientfx, on its first start it copies your settings (MIDI map,
        tuner, input...) and your presets from the stable app next to it (../brickambientfx), if this folder has none.
        The stable app's files are only read, never changed."""
        src = os.path.join(os.path.dirname(HERE), "brickambientfx")
        if os.path.abspath(src) == os.path.abspath(HERE):
            return
        for fn in ("settings.json", "user_presets.json"):
            dst = os.path.join(HERE, fn)
            if os.path.exists(dst) or not os.path.isfile(os.path.join(src, fn)):
                continue
            try:
                shutil.copyfile(os.path.join(src, fn), dst)
                print(f"import: {fn} copied from ../brickambientfx", flush=True)
            except Exception as e:
                print(f"import: {fn} not copied:", e, flush=True)

    def load_settings(self):
        self.ui = dict(display=0, latency=0, source="auto", route=0, ingain=1.0, outgain=1.0, volume=1.0,
                       trails=1, preset=0, clock=1, ccmap={}, usb_card="", usb_dev=0, usb_devs={},
                       play_target=3, tune_ref=440, tune_mute=0, nx_max_cost=NX_MAX_COST, nx_warn_cost=NX_WARN_COST)
        try:
            with open(SETTINGS_FILE) as f:
                d = json.load(f)
            self.ui.update({k: v for k, v in d.items() if k in self.ui})
        except Exception:
            pass
        u = self.ui
        u["display"] = int(clamp(int(u["display"]), 0, len(PALETTE_NAMES) - 1))
        u["latency"] = int(clamp(int(u["latency"]), 0, len(LATENCY_NAMES) - 1))
        u["route"] = int(clamp(int(u["route"]), 0, len(ROUTES) - 1))
        u["preset"] = int(clamp(int(u["preset"]), 0, NUM_PRESETS - 1))
        try:
            u["play_target"] = int(clamp(int(u["play_target"]), 0, len(PLAY_TARGETS) - 1))
            u["tune_ref"] = int(clamp(int(u["tune_ref"]), 430, 450))
            u["tune_mute"] = 1 if u["tune_mute"] else 0
        except (TypeError, ValueError):
            u["play_target"], u["tune_ref"], u["tune_mute"] = 3, 440, 0
        for k, lo, hi in (("ingain", 0, 4), ("outgain", 0, 1.5), ("volume", 0, 1)):
            u[k] = float(clamp(float(u[k]), lo, hi))
        # neural amp limits (% of one core measured at load): only in settings.json, for tests
        for k, dv in (("nx_max_cost", NX_MAX_COST), ("nx_warn_cost", NX_WARN_COST)):
            try:
                u[k] = float(clamp(float(u[k]), 5, 200))
            except (TypeError, ValueError):
                u[k] = dv
        u["usb_card"] = str(u["usb_card"] or "")
        try:
            u["usb_dev"] = max(0, int(u["usb_dev"]))
        except (TypeError, ValueError):
            u["usb_dev"] = 0
        ud = u["usb_devs"] if isinstance(u["usb_devs"], dict) else {}
        u["usb_devs"] = {str(k): int(v) for k, v in ud.items() if str(v).isdigit()}
        if u["usb_card"] and u["usb_card"] not in u["usb_devs"]:
            u["usb_devs"][u["usb_card"]] = u["usb_dev"]
        cm = u["ccmap"] if isinstance(u["ccmap"], dict) else {}
        u["ccmap"] = {str(int(c)): k for c, k in cm.items() if str(c).isdigit() and k in CC_TARGETS}

    def save_settings(self):
        try:
            with open(SETTINGS_FILE, "w") as f:
                json.dump(self.ui, f, indent=1)
        except Exception as e:
            print("settings not saved:", e, flush=True)

    def load_presets(self):
        """Presets are numbered 0-127, like MIDI program change. Factory 0-15 come from the code, user slots 16-127 from user_presets.json. The preset you play is
        a working copy (self.work): changes stay there until you save them to a user slot."""
        self.user = {}
        try:
            with open(USER_FILE) as f:
                d = json.load(f)
            base = 1 if d.get("version", 3) < 3 else 0       # version 2 (1.2.0 beta 1) counted slots from 1
            for k, v in d.get("slots", {}).items():
                i = int(k) - base
                if NUM_FACTORY <= i < NUM_PRESETS and isinstance(v, dict):
                    prm = v.get("params", {})
                    self.user[i] = {"name": clean_name(v.get("name", "")) or f"USER {i}",
                                    "params": dict(PRESET_DEFAULTS, **{k2: v2 for k2, v2 in prm.items() if k2 in PRESET_DEFAULTS})}
                    for fk in ("amp_model", "amp_ir"):
                        am = self.user[i]["params"][fk]
                        self.user[i]["params"][fk] = os.path.basename(am) if isinstance(am, str) else ""
                    if int(self.user[i]["params"]["amp_cab"]) > CAB_IR:
                        self.user[i]["params"]["amp_cab"] = 0
                    if int(self.user[i]["params"]["amp_type"]) > AMP_NEURAL:
                        self.user[i]["params"]["amp_type"] = 0
                    up = self.user[i]["params"]
                    if int(up["mod_type"]) == 9:              # 1.9.0 beta 1 had the Env filter as a MOD type
                        up.update(flt_type=1, ef_range=up["mod_depth"], ef_res=up["mod_color"], ef_mix=up["mod_mix"],
                                  mod_type=0)
                    elif int(up["mod_type"]) > 8:
                        up["mod_type"] = 0
            print(f"presets: {len(self.user)} user presets", flush=True)
        except FileNotFoundError:
            self.migrate_old_presets()
        except Exception as e:
            print("presets: user_presets.json not read:", e, flush=True)
        self.load_preset(self.ui["preset"], quiet=True)

    def migrate_old_presets(self):
        """Up to 1.1 every edit went straight into the factory preset (presets.json). Keep those edits: each
        changed preset is copied to the next free user slot, under its own name. presets.json is kept as a backup."""
        try:
            with open(PRESETS_FILE) as f:
                d = json.load(f)
        except Exception:
            return
        if d.get("version", 1) < PRESETS_VERSION:
            return
        moved = []
        for i, pr in enumerate(d.get("presets", [])[:NUM_FACTORY]):
            pr = dict(PRESET_DEFAULTS, **{k: v for k, v in pr.items() if k in PRESET_DEFAULTS})
            base = FACTORY[i]
            changed = [k for k in PRESET_DEFAULTS if k not in NO_EDIT_KEYS and not isinstance(base[k], str) and
                       abs(float(pr[k]) - float(base[k])) > 1e-6]
            if not changed:
                continue
            slot = self.first_free()
            if slot is None:
                break
            pr["freeze"] = 0
            self.user[slot] = {"name": PRESET_NAMES[i], "params": pr}
            moved.append(f"{i}->{slot}")
        if moved:
            self.save_user_file()
            print("presets: your edits of the factory presets moved to user slots: " + ", ".join(moved), flush=True)
            self.migrated = len(moved)
        try:
            os.replace(PRESETS_FILE, os.path.join(HERE, "presets_old.json"))
        except OSError:
            pass

    def save_user_file(self):
        try:
            tmp = USER_FILE + ".tmp"
            with open(tmp, "w") as f:
                json.dump({"version": 3, "slots": {str(i): self.user[i] for i in sorted(self.user)}}, f, indent=1)
            os.replace(tmp, USER_FILE)
            return True
        except Exception as e:
            self.show_toast(f"Not saved: {e}", 4)
            print("presets: not saved:", e, flush=True)
            return False

    def save_presets(self, toast=False):
        """Kept for old call sites: nothing is written on its own any more (presets are saved only with Save)."""
        self.presets_dirty = 0.0

    def first_free(self):
        return next((i for i in range(NUM_FACTORY, NUM_PRESETS) if i not in self.user), None)

    def preset_params(self, i):
        if i < NUM_FACTORY:
            return FACTORY[i]
        return self.user[i]["params"] if i in self.user else INIT_PRESET

    def preset_name(self, i=None):
        i = self.ui["preset"] if i is None else i
        if i < NUM_FACTORY:
            return PRESET_NAMES[i]
        return self.user[i]["name"] if i in self.user else "INIT"

    @property
    def p(self):
        return self.work

    def mark_edited(self, key=None):
        if key in NO_EDIT_KEYS:
            return
        self.edited = True
        self.dirty = True

    def load_preset(self, i, quiet=False):
        i = int(i) % NUM_PRESETS
        on = self.work.get("on", 1) if hasattr(self, "work") else 1
        self.work = dict(self.preset_params(i))
        self.work["on"] = on
        self.work["freeze"] = 0
        self.edited = False
        self.ui["preset"] = i
        self.save_settings()
        self.glitch_hist = []
        if not quiet:
            self.show_toast(f"PRESET {i}  {self.preset_name(i)}")

    def set_preset(self, i):
        """Change preset from the buttons: if the one you play has changes, ask first."""
        i = int(i) % NUM_PRESETS
        if i == self.ui["preset"] and not self.edited:
            return
        if self.edited:
            cur = self.ui["preset"]
            self.menu(f"P{cur} {self.preset_name(cur)} HAS CHANGES", [
                ("SAVE FIRST", lambda: self.start_save(then=lambda: self.load_preset(i))),
                ("DON'T SAVE", lambda: self.load_preset(i)),
                ("CANCEL", None)])
            return
        self.load_preset(i)

    def nav_list(self):
        """What L2 / R2 step through: the 16 factory presets, the saved user presets and one empty slot (INIT)."""
        order = list(range(NUM_FACTORY)) + sorted(self.user)
        free = self.first_free()
        if free is not None:
            order.append(free)
        cur = self.ui["preset"]
        if cur not in order:
            order.append(cur)
        return sorted(order)

    def step_preset(self, d):
        order = self.nav_list()
        j = order.index(self.ui["preset"])
        self.set_preset(order[(j + d) % len(order)])

    def open_preset_list(self):
        """1.7: the presets as a list, to jump straight to one (0-15 factory, then the saved ones)."""
        lst = sorted(set(range(NUM_FACTORY)) | set(self.user))
        cur = self.ui["preset"]
        self.dialog = dict(kind="plist", items=lst, idx=lst.index(cur) if cur in lst else 0)

    # ---------- save / clear
    def start_save(self, then=None):
        cur = self.ui["preset"]
        idx = cur if cur >= NUM_FACTORY else (self.first_free() if self.first_free() is not None else NUM_FACTORY)
        self.dialog = dict(kind="slots", title="SAVE TO WHICH SLOT?", idx=idx, then=then)

    def pick_slot(self, slot):
        then = self.dialog.get("then")
        self.dialog = None
        cur = self.ui["preset"]
        name = self.preset_name(cur) if (cur < NUM_FACTORY or cur in self.user) else "MY PRESET"

        def ask():
            self.ask_name(f"NAME FOR SLOT {slot}", name, lambda n: self.do_save(slot, n, then))
        if slot in self.user and slot != cur:
            self.confirm("OVERWRITE?", [f"SLOT {slot}: {self.user[slot]['name']}"], ask, yes="OVERWRITE")
        else:
            ask()

    def do_save(self, slot, name, then=None):
        prm = dict(self.work)
        prm["freeze"] = 0
        prm["on"] = 1
        old = self.user.get(slot)
        self.user[slot] = {"name": name, "params": prm}
        if not self.save_user_file():
            if old is None:
                self.user.pop(slot, None)
            else:
                self.user[slot] = old
            return
        self.ui["preset"] = slot
        self.edited = False
        self.save_settings()
        print(f"presets: saved slot {slot} {name}", flush=True)
        self.show_toast(f"SAVED  {slot} {name}", 2.5)
        if then:
            then()

    def start_clear(self):
        cur = self.ui["preset"]
        if cur not in self.user:
            self.show_toast("Only saved user presets (16-127) can be cleared", 3)
            return
        nm = self.user[cur]["name"]

        def really():
            self.confirm("ARE YOU SURE?", [f"SLOT {cur} {nm}", "THIS CAN'T BE UNDONE"], lambda: self.do_clear(cur),
                         yes="CLEAR")
        self.confirm(f"CLEAR SLOT {cur}?", [nm, "IT GOES BACK TO INIT"], really, yes="CLEAR")

    def do_clear(self, slot):
        old = self.user.pop(slot, None)
        if not self.save_user_file():
            self.user[slot] = old
            return
        print(f"presets: cleared slot {slot}", flush=True)
        if self.ui["preset"] == slot:
            self.load_preset(slot, quiet=True)
        self.show_toast(f"SLOT {slot} CLEARED", 2)

    # ---------- dialogs: on-screen keyboard, yes/no, small menu, slot list (as in BrickSampler)
    def ask_name(self, title, text, on_ok, cancel=("CANCEL", None)):
        self.dialog = dict(kind="keyboard", title=title, text=clean_name(text), on_ok=on_ok,
                           cancel_label=cancel[0], on_cancel=cancel[1], row=0, col=0)

    def confirm(self, title, lines, on_yes, on_no=None, yes="YES"):
        self.dialog = dict(kind="confirm", title=title, lines=lines, on_yes=on_yes, on_no=on_no, yes=yes)

    def menu(self, title, items):
        self.dialog = dict(kind="menu", title=title, items=items, idx=0)

    def open_events(self):
        """The glitch events as a grid of blocks: D-pad moves, A switches one on / off, Y all on / off, B done."""
        self.dialog = dict(kind="events", idx=0)

    def open_order(self):
        """Chain order: left / right moves the cursor, A picks a block up (then left / right carries it) and puts it
        down, Y goes back to the usual order, B done."""
        self.dialog = dict(kind="order", idx=0, held=False)

    def _close_dialog_and(self, fn, *args):
        self.dialog = None
        if fn:
            fn(*args)

    def kb_rows(self, d):
        return KB_ROWS + [["SPACE", "DEL", "CLEAR", d["cancel_label"], "OK"]]

    def dialog_button(self, btn):
        d = self.dialog
        self.dirty = True
        if d["kind"] == "keyboard":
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
                elif len(d["text"]) < NAME_MAX:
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
        elif d["kind"] == "events":
            cols = EV_COLS
            i = d["idx"]
            if btn == "left":
                i = (i - 1) % NUM_GLITCH
            elif btn == "right":
                i = (i + 1) % NUM_GLITCH
            elif btn == "up":
                i = (i - cols) % NUM_GLITCH if i - cols >= 0 else i
            elif btn == "down":
                i = i + cols if i + cols < NUM_GLITCH else i
            elif btn in ("a", "y"):
                m = glitch_mask(self.p)
                m = (m ^ (1 << i)) if btn == "a" else (0 if m == GL_ALL else GL_ALL)
                self.p["gl_events"] = m
                self.mark_edited("gl_events")
            elif btn in ("b", "start"):
                self.dialog = None
                return
            d["idx"] = i
        elif d["kind"] == "order":
            o = full_order(self.p)
            i = d["idx"]
            if btn in ("left", "right"):
                j = clamp(i + (1 if btn == "right" else -1), 0, 7)
                if d["held"] and j != i:
                    o[i], o[j] = o[j], o[i]
                    set_full_order(self.p, o)
                    self.mark_edited("order")
                    self.mark_edited("flt_pos")
                    self.mark_edited("tp_pos")
                d["idx"] = j
            elif btn == "a":
                d["held"] = not d["held"]
            elif btn == "y":
                self.p["order"] = 0
                self.p["flt_pos"] = 0
                self.p["tp_pos"] = 7
                d["held"] = False
                self.mark_edited("order")
                self.mark_edited("flt_pos")
                self.mark_edited("tp_pos")
            elif btn in ("b", "start"):
                self.dialog = None
        elif d["kind"] == "plist":
            n = len(d["items"])
            k = d["idx"]
            if btn in ("up", "down"):
                k = (k + (1 if btn == "down" else -1)) % n
            elif btn in ("left", "right", "l2", "r2"):
                k = clamp(k + (10 if btn in ("right", "r2") else -10), 0, n - 1)
            elif btn == "a":
                self.dialog = None
                self.set_preset(d["items"][k])
                return
            elif btn in ("b", "start"):
                self.dialog = None
                return
            d["idx"] = k
        elif d["kind"] == "slots":
            n = NUM_PRESETS - NUM_FACTORY
            k = d["idx"] - NUM_FACTORY
            if btn in ("up", "down"):
                k = (k + (1 if btn == "down" else -1)) % n
            elif btn in ("left", "right", "l2", "r2"):
                k = clamp(k + (10 if btn in ("right", "r2") else -10), 0, n - 1)
            elif btn == "a":
                self.pick_slot(d["idx"])
                return
            elif btn == "b":
                self.dialog = None
                return
            d["idx"] = NUM_FACTORY + k

    def keyboard_ok(self):
        d = self.dialog
        name = clean_name(d["text"])
        if not name:
            self.show_toast("Type a name first")
            return
        self._close_dialog_and(d["on_ok"], name)

    def dialog_key(self, ev):
        """Computer keyboard while a dialog is open: type the name directly."""
        d = self.dialog
        k = ev.key
        arrows = {pygame.K_UP: "up", pygame.K_DOWN: "down", pygame.K_LEFT: "left", pygame.K_RIGHT: "right"}
        if d["kind"] == "keyboard":
            if k in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.keyboard_ok()
            elif k == pygame.K_ESCAPE:
                self._close_dialog_and(d["on_cancel"])
            elif k == pygame.K_BACKSPACE:
                d["text"] = d["text"][:-1]
            elif k in arrows:
                self.dialog_button(arrows[k])
            else:
                ch = (ev.unicode or "").upper()
                if ch and ch in NAME_CHARS and len(d["text"]) < NAME_MAX:
                    d["text"] += ch
        else:
            if k in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_z):
                self.dialog_button("a")
            elif k in (pygame.K_ESCAPE, pygame.K_x, pygame.K_BACKSPACE):
                self.dialog_button("b")
            elif k in arrows:
                self.dialog_button(arrows[k])
        self.dirty = True

    def draw_dialog(self):
        L = self.lcd
        d = self.dialog
        if d["kind"] == "keyboard":
            L.erase(0, 15, LCD_W, LCD_H - 15)
            L.text(2, 19, d["title"])
            L.rtext(254, 19, f"{len(d['text'])}/{NAME_MAX}")
            L.frame(2, 30, 252, 22)
            w = L.text(6, 34, d["text"], scale=2)
            if int(time.time() * 2) % 2 == 0 and len(d["text"]) < NAME_MAX:
                L.fill(6 + w + (3 if d["text"] else 0), 46, 10, 2)          # blinking cursor
            rows = self.kb_rows(d)
            for r, keys in enumerate(rows):
                y = 60 + r * 19
                action = r == len(rows) - 1
                cw = 252 // len(keys) if action else 19
                for c, key in enumerate(keys):
                    x = 2 + c * cw
                    sel = r == d["row"] and c == d["col"]
                    if sel:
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
        if d["kind"] == "events":
            L.erase(0, 15, LCD_W, LCD_H - 15)
            m = glitch_mask(self.p)
            L.text(2, 19, "GLITCH EVENTS")
            L.rtext(254, 19, f"{bin(m).count('1')} ON")
            L.hline(0, 29, LCD_W, dotted=True)
            cols, bw, bh = EV_COLS, 48, 20
            ev_now = int(self.engine.s.get("glitch_ev", 0))
            for i in range(NUM_GLITCH):
                bx, by = 4 + (i % cols) * (bw + 2), 34 + (i // cols) * (bh + 2)
                on = bool(m & (1 << i))
                if on:
                    L.bar(bx, by, bw, bh)
                else:
                    L.frame(bx, by, bw, bh)
                    if i == d["idx"]:
                        L.frame(bx + 2, by + 2, bw - 4, bh - 4)
                if i == d["idx"] and on:
                    L.erase(bx + 2, by + 2, bw - 4, 1); L.erase(bx + 2, by + bh - 3, bw - 4, 1)
                    L.erase(bx + 2, by + 2, 1, bh - 4); L.erase(bx + bw - 3, by + 2, 1, bh - 4)
                name = GLITCH_NAMES[i + 1]
                words = name.split(" ")
                lines = [name] if L.width(name) <= bw - 6 else words
                for k, ln in enumerate(lines):
                    L.ctext(bx + bw // 2, by + bh // 2 - 3 - (len(lines) - 1) * 4 + k * 8, ln, inv=on)
                if ev_now == i + 1:                     # the one playing now: a small dot
                    if on:
                        L.erase(bx + bw - 7, by + 3, 4, 4)
                    else:
                        L.fill(bx + bw - 7, by + 3, 4, 4)
            L.hline(0, 123, LCD_W, dotted=True)
            L.ctext(128, 128, L.fit(GLITCH_NAMES[d["idx"] + 1] + ": " + GLITCH_HELP[d["idx"] + 1], 252))
            L.ctext(128, 141, "A ON/OFF   Y ALL/NONE   B DONE")
            L.ctext(128, 154, "IT PICKS AT RANDOM AMONG THE ONES ON")
            if not m:
                L.ctext(128, 168, "ALL OFF: THE GLITCH STAYS LIVE")
            return
        if d["kind"] == "order":
            L.erase(0, 15, LCD_W, LCD_H - 15)
            o = full_order(self.p)
            L.text(2, 19, "CHAIN ORDER")
            L.rtext(254, 19, "USUAL" if o == ORDER7_DEFAULT else "YOUR ORDER")
            L.hline(0, 29, LCD_W, dotted=True)
            bw, gap, by, bh = 26, 5, 52, 30
            x0 = (LCD_W - (8 * bw + 7 * gap)) // 2
            for k, b in enumerate(o):
                bx = x0 + k * (bw + gap)
                on = bool(int(self.p[BLOCKS[b][1]]))
                yy = by - (6 if k == d["idx"] and d["held"] else 0)
                if on:
                    L.bar(bx, yy, bw, bh)
                else:
                    L.frame(bx, yy, bw, bh)
                L.ctext(bx + bw // 2, yy + 7, B_SHORT[b], inv=on)
                L.ctext(bx + bw // 2, yy + 18, "ON" if on else "OFF", inv=on)
                if k < 7:
                    L.text(bx + bw, by + bh // 2 - 3, ">")
                if k == d["idx"]:                       # cursor: a bar under the block (a thick one while carried)
                    L.fill(bx + 4, by + bh + 4, bw - 8, 4 if d["held"] else 2)
            split = int(self.p["routing"])
            L.ctext(128, 104, ("SPLIT: DELAY AND REVERB PLAY SIDE BY SIDE, WHERE THE FIRST OF THEM IS" if split
                               else "THE SOUND GOES FROM LEFT TO RIGHT"))
            L.hline(0, 123, LCD_W, dotted=True)
            L.ctext(128, 128, "A PICK UP / PUT DOWN   LEFT RIGHT MOVE")
            L.ctext(128, 141, "Y USUAL ORDER   B DONE")
            L.ctext(128, 154, "USUAL: FLT CMP AMP EQ MOD DLY REV TAPE")
            return
        if d["kind"] == "plist":
            L.erase(0, 15, LCD_W, LCD_H - 15)
            L.text(2, 19, "GO TO PRESET")
            L.rtext(254, 19, f"{len(d['items'])} PRESETS")
            L.hline(0, 29, LCD_W, dotted=True)
            rows, items = 10, d["items"]
            first = clamp(d["idx"] - rows // 2, 0, max(0, len(items) - rows))
            for r in range(min(rows, len(items))):
                k = first + r
                i = items[k]
                y = 34 + r * 12
                label = f"{i:>3} {self.preset_name(i)}" + ("  (NOW)" if i == self.ui["preset"] else "")
                if k == d["idx"]:
                    L.bar(2, y - 2, 252, 11)
                    L.text(6, y, L.fit(label, 244), inv=True)
                else:
                    L.text(6, y, L.fit(label, 244))
            L.hline(0, 157, LCD_W, dotted=True)
            L.ctext(128, 162, L.fit("UP/DOWN  LEFT/RIGHT 10  A GO  B BACK", 252))
            L.ctext(128, 174, "0-15 FACTORY, THEN YOUR SAVED ONES")
            return
        if d["kind"] == "slots":
            L.erase(0, 15, LCD_W, LCD_H - 15)
            L.text(2, 19, d["title"])
            L.rtext(254, 19, "16-127")
            L.hline(0, 29, LCD_W, dotted=True)
            rows = 10
            first = clamp(d["idx"] - rows // 2, NUM_FACTORY, NUM_PRESETS - rows)
            for r in range(rows):
                i = first + r
                y = 34 + r * 12
                label = f"{i:>3} " + (self.user[i]["name"] if i in self.user else "- EMPTY -")
                if i == self.ui["preset"]:
                    label += "  (NOW)"
                if i == d["idx"]:
                    L.bar(2, y - 2, 252, 11)
                    L.text(6, y, label, inv=True)
                else:
                    L.text(6, y, label)
            L.hline(0, 157, LCD_W, dotted=True)
            hint = ("UP/DOWN SLOT  LEFT/RIGHT 10  A SAVE  B BACK" if self.last_input == "pad"
                    else "ARROWS SLOT   ENTER SAVE   ESC BACK")
            L.ctext(128, 162, L.fit(hint, 252))
            L.ctext(128, 174, "FACTORY PRESETS 0-15 STAY AS THEY ARE")
            return
        lines = [d["title"]] + list(d["lines"]) if d["kind"] == "confirm" else [d["title"]]
        w = 220
        h = (len(lines) * 12 + 30) if d["kind"] == "confirm" else (len(d["items"]) * 13 + 26)
        x, y = (LCD_W - w) // 2, max(18, (LCD_H - h) // 2)
        L.erase(0, y - 3, LCD_W, h + 6)
        L.frame(x, y, w, h)
        L.frame(x + 1, y + 1, w - 2, h - 2)
        if d["kind"] == "confirm":
            for i, line in enumerate(lines):
                L.ctext(128, y + 6 + i * 12, L.fit(line, w - 10))
            yy = y + h - 15
            bw = L.width(f"A {d['yes']}") + 12
            L.bar(x + 10, yy - 2, bw, 11)
            L.text(x + 16, yy, f"A {d['yes']}", inv=True)
            L.rtext(x + w - 12, yy, "B CANCEL")
        else:
            L.ctext(128, y + 6, L.fit(d["title"], w - 10))
            L.hline(x + 4, y + 16, w - 8, dotted=True)
            for i, (label, _) in enumerate(d["items"]):
                yy = y + 22 + i * 13
                if i == d["idx"]:
                    L.bar(x + 4, yy - 2, w - 8, 11)
                    L.text(x + 8, yy, label, inv=True)
                else:
                    L.text(x + 8, yy, label)

    def preset_desc(self):
        p = self.p
        on = [opts[int(p[k])].upper() for _, k, opts in SECTIONS if int(p[k])]
        return " + ".join(on) if on else "ALL OFF"

    # ---------- audio
    def resolve_card(self):
        cards = [c for c, _ in capture_cards()]
        src = self.ui["source"]
        if src == "auto":
            return cards[0] if cards else None
        return src if src in cards else None

    def want_dev(self, card, log=True):
        """Record device to open on this card: the one saved for it, else the first. If the saved one is
        gone, back to DEV=0 (written to the log)."""
        devs = capture_devices(card)
        if not devs:
            return 0
        saved = self.ui["usb_devs"].get(card)          # every card keeps its own input
        if saved is None:
            return devs[0]
        if saved in devs:
            return saved
        if log:
            print(f"audio: saved input DEV={saved} not on card {card} (devices {devs}), using DEV={devs[0]}", flush=True)
        return devs[0]

    @staticmethod
    def cap_devs(card, dev=0):
        if card is None:
            return []
        out = []
        num = card_number(card)
        for d in ([dev, 0] if dev else [0]):     # the chosen device, then DEV=0 so the input never stays shut
            out += [f"plughw:CARD={card},DEV={d}", f"hw:CARD={card},DEV={d}"]
            if num is not None:                  # by number too, in case the name doesn't resolve
                out += [f"plughw:{num},{d}", f"hw:{num},{d}"]
        return out

    def prepare_input(self, card, dev):
        """Before opening: switch on the card's capture mixer (once per card) and tell the engine the
        device's own best format and rate."""
        if card is None:
            return
        if card not in self.mixer_done:
            self.mixer_done.add(card)
            usb_mixer_setup(card)
        info = capture_info(card, dev)
        fmt, rate = pick_format(info), pick_rate(info)
        self.engine.set_format(fmt, rate)
        conv = "" if rate == SR else f", converted to {SR} Hz in the engine"
        print(f"audio: input card {card} ({self.card_name(card)}) = {self.src_label(card, True)}, record devices "
              f"{capture_devices(card)}, chosen DEV={dev} = Input {self.in_number(card, dev)}; device formats "
              f"{info.get('formats') or '?'} channels {info.get('channels') or '?'} rates "
              f"{info.get('rates') or info.get('ranges') or '?'}; opening {fmt} {rate} Hz{conv}", flush=True)

    def check_card(self):
        """Hot-plug: follow the USB card as it comes and goes (checked every 2 s)."""
        now = time.time()
        if not self.engine.threaded or now - self.last_card_scan < 2:
            return
        self.last_card_scan = now
        card = self.resolve_card()
        dev = self.want_dev(card, log=card != self.cur_card) if card else 0
        if card != self.cur_card or dev != self.cur_dev:
            print(f"audio: input {self.cur_card}/DEV={self.cur_dev} -> {card}/DEV={dev}  devices {self.cap_devs(card, dev)}",
                  flush=True)
            self.prepare_input(card, dev)
            self.cur_card, self.cur_dev = card, dev
            self.engine.set_capture(self.cap_devs(card, dev))      # the engine fades out, switches, fades in
            self.show_toast(f"Input: {self.src_label(card, True)} IN {self.in_number(card, dev)}" if card
                            else "USB input disconnected", 3)

    def card_name(self, cid):
        if cid is None:
            return "none"
        return dict(capture_cards()).get(cid, cid)

    def src_label(self, cid, numbered=False):
        """How a USB input is shown: USB (USB 1, USB 2... when more than one is connected, or numbered=True).
        Never the brand: the real card name is only written to log.txt."""
        if cid is None:
            return "none"
        ids = [c for c, _ in capture_cards()]
        if cid not in ids:
            return "USB"
        return f"USB {ids.index(cid) + 1}" if numbered or len(ids) > 1 else "USB"

    @staticmethod
    def in_number(card, dev):
        """Input 1, 2, 3... = place of the record device on its card (only devices that exist)."""
        devs = capture_devices(card)
        return devs.index(dev) + 1 if dev in devs else 1

    def bpm(self):
        """MIDI clock tempo when following it and something is synced."""
        if self.ui["clock"] and self.midi.clock_running() and (int(self.p["dly_sync"]) or int(self.p["mod_sync"])):
            return self.midi.clock_bpm
        return None

    def engine_values(self):
        p, u = self.p, self.ui
        v = dict(p)
        b = self.bpm()
        v["dly_time"] = delay_seconds(p, b)
        v["mod_rate"] = mod_rate_hz(p, b)
        v["dly_modrate"] = dly_modrate_hz(p, b)
        v["trails"], v["route"], v["ingain"] = u["trails"], u["route"], u["ingain"]
        v["outgain"] = u["outgain"] * u["volume"] ** 2
        v["amp_model"] = self.nx.engine_serial(p) if hasattr(self, "nx") else 0
        v["amp_ir"] = self.ir.engine_serial(p) if hasattr(self, "ir") else 0
        v["gl_events"] = glitch_mask(p)
        return v

    def push(self):
        self.engine.push(self.engine_values())

    def _audio_log(self):
        """Write what the audio threads are doing to log.txt: every second for the first 20 s, then
        every 5 s when something changed. This is what to read when there is no sound."""
        t0, last, last_frames, last_key = time.time(), 0.0, -1.0, None
        last_opens, level_at = 0, 0.0
        t_nx = 0.0
        while True:
            time.sleep(1.0)
            e, now = self.engine, time.time()
            buf = np.zeros(len(STATUS_KEYS), np.float32)            # own buffer: the UI thread reads too
            e.lib.eng_status(e.h, buf.ctypes.data, len(buf))
            s = dict(zip(STATUS_KEYS, buf.tolist()))
            if int(s["cap_opens"]) != last_opens and s["cap_open"]:
                last_opens = int(s["cap_opens"])
                name = e.text("eng_cap_device")
                card, dev = self.cur_card, opened_dev(name)
                hw = device_hw_params(card, dev) if dev is not None else {}
                hwtxt = ", ".join(f"{k.strip()} {v.strip()}" for k, v in hw.items()
                                  if k.strip() in ("format", "channels", "rate", "period_size", "buffer_size")) or "not readable"
                print(f"audio: input OPEN card {card} ({self.card_name(card)}) device {name} = DEV={dev} "
                      f"(Input {self.in_number(card, dev) if dev is not None else '?'}"
                      f"{', NOT the chosen DEV=' + str(self.cur_dev) if dev is not None and dev != self.cur_dev else ''}); "
                      f"format {ALSA_FMT_NAME.get(int(s['cap_fmt']), int(s['cap_fmt']))} channels {int(s['cap_ch'])} "
                      f"rate {int(s['cap_rate'])} Hz period {int(s['cap_period'])} buffer {int(s['cap_buffer'])}; "
                      f"hardware: {hwtxt}", flush=True)
                level_at = now + 2.0
            if level_at and now >= level_at:
                level_at = 0.0
                lv = [s["cap_max_l"], s["cap_max_r"]]
                txt = "silent (all 0)" if max(lv) <= 0 else \
                    "L " + " / R ".join("silent (all 0)" if v <= 0 else f"{20 * math.log10(v):.1f} dBFS" for v in lv)
                print(f"audio: input level after 2 s (peak per channel): {txt}", flush=True)
            frames = s["cap_frames"]
            if frames != last_frames:
                self.last_cap_change = now
            rate = (frames - last_frames) / (now - last) if last and last_frames >= 0 else 0.0
            last_frames, last = frames, now
            key = (int(s["cap_open"]), int(s["play_open"]), int(s["priming"]), int(s["cap_opens"]),
                   e.text("eng_cap_error"), e.text("eng_error"), int(s["underruns"] + s["rs_under"] + s["cap_xruns"]))
            if now - t0 < 20 or (key != last_key and int(now - t0) % 5 == 0) or int(now - t0) % 60 == 0:
                print(f"audio: in {e.text('eng_cap_device') or '-'} open={key[0]} opens={key[3]} ch={int(s['cap_ch'])} "
                      f"period={int(s['cap_period'])} buf={int(s['cap_buffer'])} reads={int(s['cap_reads'])} "
                      f"frames={int(frames)} ({rate:.0f}/s) usb_peak={20 * math.log10(max(s['cap_raw'], 1e-6)):.0f}dB "
                      f"in_peak={20 * math.log10(max(s['in_l'], s['in_r'], 1e-6)):.0f}dB err='{key[4]}' | "
                      f"ring fill={s['fill']:.0f}/{int(s['target'])} priming={key[2]} drift={s['ppm']:+.0f}ppm "
                      f"under={int(s['rs_under'])} | out {e.text('eng_device') or '-'} open={key[1]} "
                      f"buf={int(s['play_buffer'])} underruns={int(s['underruns'])} out_peak="
                      f"{20 * math.log10(max(s['out_l'], s['out_r'], 1e-6)):.0f}dB err='{key[5]}' cpu={s['load'] * 100:.0f}% "
                      f"nan_resets={int(s['nan_resets'])} rev_tank_peak={s['tank_pk']:.2f} rev_tank_clips={int(s['tank_clip'])}",
                      flush=True)
                last_key = key
            # neural amp: what plays and what it costs, every 5 s (1.4.0 beta 3)
            nx = getattr(self, "nx", None)
            if nx and int(self.p["amp_type"]) == AMP_NEURAL and now - t_nx >= 5:
                t_nx = now
                print(f"neural: playing '{nx.name}' {nx.info.get('size', '')} state={nx.state} model_cpu={s['nx_load'] * 100:.0f}% "
                      f"total_cpu={s['load'] * 100:.0f}% underruns={int(s['underruns'])} in_under={int(s['rs_under'])}",
                      flush=True)

    # ---------- params
    def page_layout(self):
        name = PAGES[self.page]
        p = self.p
        if name == "DLY":
            t = P_TEMPO if int(p["dly_sync"]) else P_TIME
            return [[("DELAY", [P_DLY_TYPE, t, P_SYNC, P_FB, P_MIX, P_MODE])],
                    [("TONE", [P_WIDTH, P_HICUT, P_LOCUT, P_MODD, P_MODR, P_DLY_COLOR])]]
        if name == "FX":
            return [[("CHAIN", CHAIN_PARAMS)], [("ROUTING", GLOBAL_PARAMS)]]
        if name == "TAPE":
            return [[("TAPE", [P_TP_TYPE, P_TP_SPEED, P_TP_DRIVE, P_TP_WOW, P_TP_FLUT])],
                    [("WEAR", [P_TP_AGE, P_TP_HISS, P_TP_DROP, P_TP_MIX])]]
        if name == "FLT":
            return [[("ENVELOPE", [P_FLT_TYPE, P_EF_THR, P_EF_ATK, P_EF_REL])],
                    [("FILTER", [P_EF_MODE, P_EF_FLOOR, P_EF_RANGE, P_EF_RES, P_EF_MIX])]]
        if name == "CMP":
            t = int(p["cmp_type"])
            if t == 4:
                left = [P_CMP_TYPE, P_CMP_THR, P_CMP_SWELL]
            elif t == 3:
                left = [P_CMP_TYPE, P_CMP_THR, P_CMP_ATK]
            else:
                left = [P_CMP_TYPE, P_CMP_THR, P_CMP_RATIO, P_CMP_ATK]
            return [[("COMP", left)], [("OUTPUT", [P_CMP_REL, P_CMP_MAKEUP, P_CMP_MIX])]]
        if name == "AMP":
            cab = [P_AMP_CAB, P_AMP_IR] if int(p["amp_cab"]) == CAB_IR else [P_AMP_CAB]
            mdl = [P_AMP_MODEL] if int(p["amp_type"]) == AMP_NEURAL else []
            return [[("AMP", [P_AMP_TYPE] + mdl + [P_AMP_GAIN] + cab)],
                    [("TONE", [P_AMP_BASS, P_AMP_MID, P_AMP_TREBLE, P_AMP_LEVEL])]]
        if name == "MOD":
            r = P_TEMPO if int(p["mod_sync"]) else P_MOD_RATE
            if int(p["mod_type"]) == 8:
                return [[("MOD", [P_MOD_TYPE, r, P_MOD_SYNC, P_MOD_DEPTH])],
                        [("AMOUNT", [P_MOD_COLOR, P_MOD_MIX]), ("GLITCH", [P_GL_EVENTS, P_GL_TRIG])]]
            return [[("MOD", [P_MOD_TYPE, r, P_MOD_SYNC, P_MOD_DEPTH])], [("AMOUNT", [P_MOD_COLOR, P_MOD_MIX])]]
        if name == "REV":
            tone = [P_REV_DAMP, P_REV_LOCUT, P_REV_MOD, P_REV_COLOR] + ([P_REV_SHIFT] if int(p["rev_type"]) == 5 else [])
            return [[("REVERB", [P_REV_TYPE, P_REV_DECAY, P_REV_PRE, P_REV_MIX])], [("TONE", tone)]]
        if name == "EQ":
            return [[("EQ", [P_EQ_TYPE, P_EQ_LCUT, P_EQ_LOW, P_EQ_LOWF, P_EQ_LMID, P_EQ_LMIDF])],
                    [("HIGH", [P_EQ_HMID, P_EQ_HMIDF, P_EQ_HIGH, P_EQ_HIGHF, P_EQ_HCUT, P_EQ_Q])]]
        if name == "PLAY":
            return [[], []]
        if name == "I/O":
            return [[("INPUT", [P_SOURCE, P_USBIN, P_ROUTE, P_INGAIN]), ("OUTPUT", [P_LEVEL, P_TRAILS, P_LATENCY])], []]
        return [[("PRESET", [P_PRESET, P_SAVE, P_CLEAR]), ("MIDI", [P_CLOCK, P_CCMAP, P_CCRESET]), ("DISPLAY", [P_DISPLAY])],
                [(64, []), ("APP", [P_QUIT])]]

    def page_params(self):
        return [p for col in self.page_layout() for _, ps in col for p in ps]

    def target(self, p):
        return self.ui if p.scope == "ui" else self.p

    def value_text(self, p):
        if p.kind == "source":
            src = self.ui["source"]
            if src == "auto":
                return "Auto  " + (self.src_label(self.cur_card) if self.cur_card else "none")
            return self.src_label(src) if src in dict(capture_cards()) else "USB (off)"
        if p.kind == "usbin":
            if not self.cur_card:
                return "-"
            n = len(capture_devices(self.cur_card))
            return f"Input {self.in_number(self.cur_card, self.cur_dev)}" + (f"/{n}" if n > 1 else "")
        if p.kind == "preset":
            return f"{self.ui['preset']}{'*' if self.edited else ''} {self.preset_name()}"
        if p.kind == "events":
            m = glitch_mask(self.p)
            return f"{bin(m).count('1')} of {NUM_GLITCH}"
        if p.kind == "model":
            if not self.p["amp_model"] and not model_files():
                return "None: add files"
            return self.nx.label(self.p["amp_model"])
        if p.kind == "shift":
            v = int(self.p["rev_shift"])
            return dict(SHIFTS).get(v, f"{v:+d} st")
        if p.kind == "modrate":
            s = int(self.p.get("dly_modsync", 0))
            return f"{SYNC[s][0]} sync" if s > 0 else f_rate(self.p["dly_modrate"])
        if p.kind == "order":
            o = full_order(self.p)
            return "Usual" if o == ORDER7_DEFAULT else "".join(B_SHORT[b][0] for b in o)
        if p.kind == "ir":
            if not self.p["amp_ir"] and not ir_files():
                return "None: add files"
            return self.ir.label(self.p["amp_ir"])
        if p.kind == "action":
            if p.key == "ccmap":
                return f"{len(self.ui['ccmap'])} CC"
            if p.key == "clear" and self.ui["preset"] not in self.user:
                return "-"
            return "Press A"
        if p.key == "latency":
            return f"{p.opts[self.ui['latency']]}  {LATENCY_FRAMES[self.ui['latency']] / SR * 1000:.0f} ms"
        if p.key == "tempo" and self.bpm():
            return f"{self.midi.clock_bpm:.0f} MIDI"
        pr = self.p
        if p.key in ("balance", "spread") and int(pr["routing"]) == 0:
            return "Split only"
        if p.key == "dly_color" and int(pr["dly_type"]) == 4:
            return DUAL_RATIOS[dual_ratio(pr)]
        if p.key == "dly_mode" and int(pr["dly_type"]) == 4:
            return "L / R"
        if p.key == "mod_rate" and int(pr["mod_type"]) == 8:
            return f"{glitch_slice_ms(pr):.0f} ms"
        if p.key == "cmp_ratio" and int(pr["cmp_type"]) == 3:
            return "Limit"
        if p.key == "amp_gain" and int(pr["amp_type"]) == AMP_NEURAL:
            return f"{(pr['amp_gain'] - 0.5) * 36:+.1f} dB"
        v = self.target(p)[p.key]
        if p.kind == "enum":
            return p.opts[int(v)]
        return p.fmt(v)

    def adjust(self, p, direction, fine):
        if p.kind == "source":
            ids = ["auto"] + [c for c, _ in capture_cards()]
            cur = self.ui["source"]
            i = ids.index(cur) if cur in ids else 0
            self.ui["source"] = ids[clamp(i + direction, 0, len(ids) - 1)]
            self.last_card_scan = 0.0
            return
        if p.kind == "usbin":
            devs = capture_devices(self.cur_card) if self.cur_card else []
            if len(devs) > 1:
                i = devs.index(self.cur_dev) if self.cur_dev in devs else 0
                j = clamp(i + direction, 0, len(devs) - 1)
                if j != i:
                    self.ui["usb_card"], self.ui["usb_dev"] = self.cur_card, devs[j]
                    self.ui["usb_devs"][self.cur_card] = devs[j]
                    self.save_settings()
                    self.last_card_scan = 0.0        # check_card switches it now
            return
        if p.kind == "preset":
            self.step_preset(direction)
            return
        if p.kind == "model":
            files = model_files()
            if not files:
                self.show_toast("NO MODELS: COPY .NAM / AIDA-X .JSON FILES TO BRICKAMBIENTFX/MODELS", 4)
                return
            cur = self.p["amp_model"]
            i = files.index(cur) if cur in files else (-1 if direction > 0 else len(files))
            j = clamp(i + direction, 0, len(files) - 1)
            if files[j] != cur:
                self.p["amp_model"] = files[j]
                self.mark_edited(p.key)
            return
        if p.kind == "ir":
            files = ir_files()
            if not files:
                self.show_toast("NO IR FILES: COPY .WAV FILES TO BRICKAMBIENTFX/IRS", 4)
                return
            cur = self.p["amp_ir"]
            i = files.index(cur) if cur in files else (-1 if direction > 0 else len(files))
            j = clamp(i + direction, 0, len(files) - 1)
            if files[j] != cur:
                self.p["amp_ir"] = files[j]
                self.mark_edited(p.key)
            return
        if p.kind == "action":
            return
        if p.kind == "events":
            self.open_events()
            return
        if p.kind == "order":
            self.open_order()
            return
        if p.kind == "shift":
            vals = [v for v, _ in SHIFTS]
            cur = int(self.p["rev_shift"])
            i = vals.index(cur) if cur in vals else 0
            self.p["rev_shift"] = vals[clamp(i + direction, 0, len(vals) - 1)]
            self.mark_edited(p.key)
            return
        if p.kind == "modrate":
            s = int(self.p.get("dly_modsync", 0))
            if s > 0:                                   # synced: steps through the note values (longer = slower)
                self.p["dly_modsync"] = clamp(s - direction, 1, len(SYNC) - 1)
            else:
                self.p["dly_modrate"] = clamp(self.p["dly_modrate"] * (1 + p.step) ** (direction * (0.15 if fine else 1)), p.lo, p.hi)
            self.mark_edited(p.key)
            return
        if p.key == "mod_color" and int(self.p["mod_type"]) == 8 and int(self.p.get("gl_events", -1)) < 0:
            self.p["gl_events"] = glitch_mask(self.p)    # Intensity no longer opens events: keep the old set
        d = self.target(p)
        v = d[p.key]
        if p.kind == "enum":
            v = clamp(int(v) + direction, 0, len(p.opts) - 1)
        elif p.kind == "exp":
            lo, hi = p.lo, p.hi
            if p.key == "mod_rate" and int(self.p["mod_type"]) == 8:
                lo, hi = GL_RATE_LO, GL_RATE_HI     # glitch slices: 25 ms .. 1364 ms (the whole range moves)
                v = clamp(v, lo, hi)
                direction = -direction              # the row shows ms: right = longer slice (lower rate)
            if p.key == "tp_speed":
                v = speed_step(v, direction, fine)
            else:
                v = clamp(v * (1 + p.step) ** (direction * (0.15 if fine else 1)), lo, hi)
        else:
            step = p.step * (0.1 if fine and p.step < 1 else 1)
            v = round(clamp(v + direction * step, p.lo, p.hi), 6)
            if p.step >= 1:
                v = int(v)
        if p.key == "amp_type" and v == AMP_NEURAL and int(d[p.key]) != AMP_NEURAL:
            d["amp_gain"] = 0.5                   # neural input starts at 0 dB (the built-in amps' gain means something else)
        d[p.key] = v
        if p.scope == "ui":
            self.save_settings()
            if p.key == "latency" and self.engine.threaded:
                self.engine.lib.eng_set_buffer(self.engine.h, LATENCY_FRAMES[v])
            elif p.key == "display":
                self.lcd = self.make_lcd()
        else:
            self.mark_edited(p.key)

    def do_action(self, key):
        if key == "save":
            self.start_save()
        elif key == "clear":
            self.start_clear()
        elif key == "ccmap":
            m = self.ui["ccmap"]
            self.show_toast("  ".join(f"CC{c} {cc_label(k)}" for c, k in sorted(m.items(), key=lambda x: int(x[0])))
                            or "No CC mapped. B on a value to learn", 5)
        elif key == "ccreset":
            self.ui["ccmap"] = {}
            self.save_settings()
            self.show_toast("CC map cleared")
        elif key == "quit":                     # 1.10.1: A twice (within 3 s) quits, like SELECT + START
            if time.time() < getattr(self, "quit_armed", 0):
                self.running = False
            else:
                self.quit_armed = time.time() + 3
                self.show_toast("PRESS A AGAIN TO QUIT", 3)

    def show_model_info(self):
        n = len(model_files())
        nx, name = self.nx, self.p["amp_model"]
        if not name:
            self.show_toast(f"{n} MODEL FILES IN BRICKAMBIENTFX/MODELS", 3)
        elif nx.name == name and nx.info:
            i = nx.info
            cost = f"CPU {float(i['cost']):.0f}%" if "cost" in i else ""
            err = i.get("error", "")
            lvl = ""
            if "norm" in i:
                lvl = f"LEVEL {float(i['norm']):+.0f}DB{' AUTO' if i.get('norm_src') == 'auto' else ''}"
            self.show_toast(f"{i.get('kind', '')} {i.get('size', '')} {cost} {lvl} {err}  ({n} FILES)".replace("  ", " ").replace("  ", " "), 4)
        else:
            self.show_toast(f"{nx.label(name)}  ({n} FILES)", 3)

    def update_neural(self):
        """Neural amp: load the model the preset asks for; show what happened."""
        p = self.p
        self.nx.max_cost, self.nx.warn_cost = self.ui["nx_max_cost"], self.ui["nx_warn_cost"]
        if int(p["amp_type"]) == AMP_NEURAL:
            if not p["amp_model"]:
                files = model_files()
                if files:
                    p["amp_model"] = files[0]
            self.nx.request(p["amp_model"])
        self.nx.tick()
        if self.nx.toast:
            if int(p["amp_type"]) == AMP_NEURAL:
                self.show_toast(*self.nx.toast)
            self.nx.toast = None
            self.dirty = True
        # cabinet IR (1.6.0)
        if int(p["amp_cab"]) == CAB_IR and int(p["amp_type"]):
            if not p["amp_ir"]:
                files = ir_files()
                if files:
                    p["amp_ir"] = files[0]
            self.ir.request(p["amp_ir"])
        self.ir.tick()
        if self.ir.toast:
            if int(p["amp_cab"]) == CAB_IR:
                self.show_toast(*self.ir.toast)
            self.ir.toast = None
            self.dirty = True

    def show_toast(self, msg, secs=2.0):
        self.dirty = True
        self.toast = (msg, time.time() + secs)

    def toggle_on(self):
        self.p["on"] = 0 if self.p["on"] else 1
        self.show_toast("ON" if self.p["on"] else "BYPASS", 1.0)

    def tap(self, t=None):
        """Tap tempo: a free delay time follows the tap interval; synced delay / mod get the tapped tempo."""
        t = t or time.time()
        if self.taps and t - self.taps[-1] > 2.0:
            self.taps = []
        self.taps.append(t)
        self.taps = self.taps[-5:]
        self.tap_flash = time.time()
        self.dirty = True
        if len(self.taps) < 2:
            return
        iv = (self.taps[-1] - self.taps[0]) / (len(self.taps) - 1)
        p = self.p
        if int(p["dly_sync"]) or (not int(p["dly_type"]) and int(p["mod_sync"])):
            p["tempo"] = float(clamp(round(60.0 / iv), P_TEMPO.lo, P_TEMPO.hi))
            self.show_toast(f"TAP {p['tempo']:.0f} BPM", 1.2)
        else:
            p["dly_time"] = float(clamp(iv, P_TIME.lo, P_TIME.hi))
            p["tempo"] = float(clamp(round(60.0 / iv), P_TEMPO.lo, P_TEMPO.hi))
            self.show_toast(f"TAP {f_time(p['dly_time']).upper()}", 1.2)
        self.mark_edited("tempo")

    def handle_midi(self):
        for kind, a, b in self.midi.take():
            if kind == "pc":
                self.dialog = None
                self.load_preset(a % NUM_PRESETS)    # MIDI: change at once (no question while you play)
                continue
            if a in FIXED_CCS:
                continue
            if self.learn is not None:
                key = self.learn
                name = "PITCH BEND" if a == PB_CC else f"CC{a}"
                print(f"midi: learn {key}: {name} = {b}", flush=True)
                if key in ("play_x", "play_y"):
                    other = "play_y" if key == "play_x" else "play_x"
                    if self.ui["ccmap"].get(str(a)) == other:
                        continue
                    if abs(b - 64) < AXIS_LEARN:
                        self.show_toast(f"GOT {name} = {b}: MOVE IT FURTHER", 10)
                        continue
                elif a == PB_CC:
                    continue                        # pitch bend only as a joystick axis
                for c in [c for c, k in self.ui["ccmap"].items() if k == key]:
                    del self.ui["ccmap"][c]
                self.ui["ccmap"][str(a)] = key
                self.learn = None
                self.save_settings()
                if key == "play_x":                     # joystick: now the other axis
                    self.learn = "play_y"
                    self.show_toast(f"{name} = LEFT/RIGHT. NOW UP AND DOWN (B CANCELS)", 10)
                elif key == "play_y":
                    self.play_axis = {"x": 0.0, "y": 0.0}
                    self.show_toast(f"{name} = UP/DOWN. JOYSTICK READY", 3)
                else:
                    self.show_toast(f"{name} -> {cc_label(key, self.p)}", 3)
                continue
            key = self.ui["ccmap"].get(str(a))
            p = CC_TARGETS.get(key) if key else None
            if p is None:
                continue
            x = b / 127.0
            if p.kind == "play":
                d = key[5:]
                if 0 < b < 127:                        # in-between values: an expression pedal, follow it directly
                    self.play_pedal.add(d)
                self.play_cc[d] = (x, d in self.play_pedal)
                continue
            if p.kind == "axis":
                v = 0.0 if abs(b - 64) <= AXIS_DEAD else clamp((b - 64) / 63.0, -1.0, 1.0)
                self.play_axis[key[5:]] = v
                continue
            if p.kind == "tuner":
                prev = getattr(self, "_tuner_cc", 0)
                self._tuner_cc = b
                if b >= 64 and prev < 64:
                    self.toggle_tuner(from_pedal=True)
                continue
            if p.kind == "switch":
                self.p[p.key] = 1 if b >= 64 else 0
            elif p.kind == "tap":
                prev = getattr(self, "_tap_cc", 0)
                self._tap_cc = b
                if b >= 64 and prev < 64:
                    self.tap()
                continue
            elif p.kind == "enum":
                self.p[p.key] = min(len(p.opts) - 1, int(x * len(p.opts)))
            elif p.kind in ("exp", "modrate"):
                self.p[p.key] = p.lo * (p.hi / p.lo) ** x
            else:
                v = p.lo + (p.hi - p.lo) * x
                self.p[p.key] = int(round(v)) if p.step >= 1 else v
            self.mark_edited(p.key)
            self.dirty = True

    # ---------- buttons
    def press(self, btn):
        now = time.time()
        self.held[btn] = (now, now + 0.32)
        if btn == "y":
            self.y_used = False
            self.y_down = now
        elif "y" in self.held:
            self.y_used = True         # Y was a modifier (fine adjust), not a tap
        self.on_button(btn)

    def release_btn(self, btn):
        t0 = self.held.pop(btn, (time.time(), 0))[0]
        self.dirty = True
        if btn == "y" and not self.y_used and self.dialog_free() and time.time() - t0 < 0.6:
            self.tap(t0)                # the press time, so the tempo is as you tapped it
        if btn == "select":
            if not self.select_combo and time.time() - t0 < 0.4 and self.dialog_free():
                self.toggle_freeze()    # a short tap on SELECT freezes; holding it shows the controls
            self.select_combo = False

    def dialog_free(self):
        return self.learn is None and self.dialog is None

    def repeat_buttons(self):
        now = time.time()
        for btn in ("up", "down", "left", "right"):
            if btn in self.held:
                t0, tn = self.held[btn]
                if now >= tn:
                    self.held[btn] = (t0, tn + 0.055)
                    self.on_button(btn, repeat=True)

    def on_button(self, btn, repeat=False):
        if btn in ("vol_up", "vol_down"):
            v = round(clamp(self.ui["volume"] + (0.05 if btn == "vol_up" else -0.05), 0.0, 1.0), 2)
            self.ui["volume"] = v
            self.save_settings()
            self.show_toast(f"VOLUME {round(v * 100)}%", 1.2)
            return
        self.dirty = True
        fine = "y" in self.held
        if btn != "a":
            self.quit_armed = 0                 # QUIT asks again after any other button
        if btn == "select":
            return
        if "select" in self.held:
            self.select_combo = True
        if btn == "start" and "select" in self.held:
            self.running = False
            return
        if self.dialog is not None:
            if not repeat or btn in ("up", "down", "left", "right"):
                self.dialog_button(btn)
            return
        if btn == "start":
            self.start_save()
            return
        if btn == "tap":
            self.tap()
            return
        if btn == "freeze":
            if not repeat:
                self.toggle_freeze()
            return
        if (self.learn is not None or self.learn_pick) and btn == "b":
            self.learn = None
            self.learn_pick = False
            self.show_toast("MIDI learn cancelled")
            return
        if PAGES[self.page] == "PLAY" and btn in ("x", "a", "b", "up", "down", "left", "right"):
            self.play_button(btn, repeat)       # X = tuner here; effect on/off stays on X on every other page
            return
        if btn == "x" and not repeat:
            self.toggle_on()
            return
        if btn in ("l2", "r2") and not repeat:
            self.step_preset(1 if btn == "r2" else -1)
            return
        if btn == "l1" and not repeat:
            self.page = (self.page - 1) % len(PAGES)
            return
        if btn == "r1" and not repeat:
            self.page = (self.page + 1) % len(PAGES)
            return
        if PAGES[self.page] == "PLAY":
            self.play_button(btn, repeat)
            return
        params = self.page_params()
        sel = self.sel[self.page] = clamp(self.sel[self.page], 0, len(params) - 1)
        p = params[sel]
        if btn == "up":
            self.sel[self.page] = (sel - 1) % len(params)
        elif btn == "down":
            self.sel[self.page] = (sel + 1) % len(params)
        elif btn in ("left", "right"):
            self.adjust(p, -1 if btn == "left" else 1, fine)
        elif btn == "l1" and not repeat:
            self.page = (self.page - 1) % len(PAGES)
        elif btn == "r1" and not repeat:
            self.page = (self.page + 1) % len(PAGES)
        elif btn == "a":
            if p.kind == "events":
                self.open_events()
            elif p.kind == "order":
                self.open_order()
            elif p.kind == "preset":
                self.open_preset_list()
            elif p.kind == "modrate":                   # A: sync the delay modulation to the tempo, or free again
                s = int(self.p.get("dly_modsync", 0))
                self.p["dly_modsync"] = 0 if s > 0 else 5     # 1/4
                self.mark_edited("dly_modsync")
                self.show_toast("MOD RATE: " + ("FREE" if s > 0 else "SYNCED TO THE TEMPO"), 1.5)
            elif p.kind == "model":
                self.show_model_info()
            elif p.kind == "ir":
                ir, n = self.ir, len(ir_files())
                if ir.state == "ok" and ir.name == self.p["amp_ir"]:
                    self.show_toast(f"IR {ir.info['ms']:.0f} MS AT {ir.info['rate'] / 1000:g} KHZ  ({n} FILES)", 3)
                else:
                    self.show_toast(f"{n} IR FILES IN BRICKAMBIENTFX/IRS", 3)
            elif p.kind == "action":
                self.do_action(p.key)
            elif p.kind == "enum" and (p.scope == "fx" or p.key in ("trails", "clock")):
                d = self.target(p)
                d[p.key] = (int(d[p.key]) + 1) % len(p.opts)
                if p.key == "amp_type" and d[p.key] == AMP_NEURAL:
                    d["amp_gain"] = 0.5
                if p.scope == "ui":
                    self.save_settings()
                else:
                    self.mark_edited(p.key)
        elif btn == "b" and PAGES[self.page] in FX_PAGES and p.key in CC_TARGETS:
            key = p.key
            self.learn = key
            self.show_toast(f"Move a MIDI knob for {cc_label(key, self.p)}  (B cancels)", 8)

    # ---------- events
    def handle_events(self):
        for ev in pygame.event.get():
            t = ev.type
            if t == pygame.QUIT:
                self.running = False
            elif t == pygame.KEYDOWN:
                self.last_input = "keyboard"
                mods = pygame.key.get_mods()
                if mods & (pygame.KMOD_CTRL | pygame.KMOD_META):
                    if ev.key == pygame.K_s and self.dialog is None:
                        self.start_save()
                    elif ev.key == pygame.K_q:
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
                    (self.press if t == pygame.JOYBUTTONDOWN else self.release_btn)(btn)
            elif t == pygame.JOYHATMOTION and not self.controllers:
                x, y = ev.value
                for btn, on in (("left", x < 0), ("right", x > 0), ("down", y < 0), ("up", y > 0)):
                    if on and btn not in self.held:
                        self.press(btn)
                    elif not on and btn in self.held:
                        self.release_btn(btn)
            elif t == pygame.JOYAXISMOTION and not self.controllers and ev.axis in (0, 1):
                v = float(ev.value)
                v = 0.0 if abs(v) < 0.15 else (v - math.copysign(0.15, v)) / 0.85
                self.stick["x" if ev.axis == 0 else "y"] = clamp(v if ev.axis == 0 else -v, -1.0, 1.0)
                if (PAGES[self.page] == "PLAY" and self.dialog is None and self.play_mode == "scope"
                        and not self.learn_pick and self.learn is None):
                    continue                                     # on PLAY the stick is an XY pad, not arrows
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
    def draw_sections(self, y0, row_h=11, title_h=11, gap=2):
        L = self.lcd
        sel = self.sel[self.page]
        col_w = 123
        i = 0
        for c, col in enumerate(self.page_layout()):
            x, y = 2 + c * (col_w + 6), y0
            for title, params in col:
                if isinstance(title, int):                       # 1.10.1: a gap, to start lower (SET: QUIT under ENGINE)
                    y = y0 + title
                    continue
                L.text(x, y, title)
                tw = L.width(title)
                L.hline(x + tw + 2, y + 6, col_w - tw - 2, dotted=True)
                y += title_h
                for p in params:
                    is_sel = i == sel
                    learning = self.learn is not None and self.learn == p.key
                    if is_sel:
                        L.bar(x - 1, y - 2, col_w + 2, 11)
                    lw = L.text(x + 1, y, p.lab(self.p), inv=is_sel)
                    mapped = [c for c, k in self.ui["ccmap"].items() if k == p.key]
                    val = "LEARN..." if learning else self.value_text(p)
                    if mapped and not learning and PAGES[self.page] in FX_PAGES:
                        L.text(x + lw + 4, y, "*", inv=is_sel)          # a MIDI CC moves this one
                    val = L.fit(val, col_w - lw - 14)
                    L.rtext(x + col_w - 2, y, val, inv=is_sel)
                    i += 1
                    y += row_h
                y += gap

    def draw_header(self):
        L = self.lcd
        x = 1
        cur = TAB_OF.get(PAGES[self.page], PAGES[self.page])
        for i, name in enumerate(TABS):
            here = name == cur
            name = "\u25b6" if name == "PLAY" else name        # the PLAY tab is a play sign
            w = L.width(name) + 1                                # 1.10: eleven tabs (TAPE), so tighter still
            if here:
                L.bar(x, 1, w, 11)
                L.text(x + 1, 3, name, inv=True)
            else:
                L.text(x + 1, 3, name)
            x += w + 2
        tabs_end = x
        xr = 254
        on = bool(self.p["on"])
        frz = on and bool(self.p["freeze"])
        tag = "FRZ" if frz else "ON" if on else "BYP"
        w = L.width(tag) + 5
        if on:
            L.bar(xr - w, 1, w, 11)
            L.text(xr - w + 3, 3, tag, inv=True)
        else:
            L.frame(xr - w, 1, w, 11)
            L.text(xr - w + 3, 3, tag)
        xr -= w + 3
        # the preset number; when the tabs leave no room (P100-P127 edited, or freeze on) it loses its P, and then the
        # tempo blink, so nothing ever runs into the tabs
        pre = f"{self.ui['preset']}{'*' if self.edited else ''}"
        blink = True
        if xr - L.width("P" + pre) - 3 - 5 < tabs_end:
            if xr - L.width(pre) - 3 - 5 >= tabs_end:
                pre = pre
            else:
                blink = False
        else:
            pre = "P" + pre
        xr -= L.rtext(xr, 3, pre) + 3
        if not blink:
            L.hline(0, 14, LCD_W)
            return
        # tempo blink: quarter notes when synced, otherwise the delay time
        p = self.p
        bpm = self.bpm() or (p["tempo"] if int(p["dly_sync"]) or int(p["mod_sync"]) else None)
        period = 60.0 / bpm if bpm else max(0.06, delay_seconds(p))
        lit = (time.time() % period) < min(0.12, period / 2) or time.time() - getattr(self, "tap_flash", 0) < 0.1
        (L.fill if lit else L.frame)(xr - 5, 4, 5, 5)
        L.hline(0, 14, LCD_W)

    def draw_meters(self, y):
        """IN and OUT, left and right, as dotted bars (-48 dB .. 0 dB)."""
        L = self.lcd
        s = self.engine.s
        for col, (label, a, b) in enumerate((("IN", "in_l", "in_r"), ("OUT", "out_l", "out_r"))):
            x0 = 2 + col * 129
            L.text(x0, y + 4, label)
            for row, key in enumerate((a, b)):
                yy = y + row * 8
                L.text(x0 + 21, yy, "LR"[row])
                db = 20 * math.log10(max(s.get(key, 0.0), 1e-5))
                n = int(clamp((db + 48) / 48, 0, 1) * 31 + 0.5)
                for k in range(31):
                    bx = x0 + 29 + k * 3
                    if k < n:
                        L.fill(bx, yy, 2, 7)
                    else:
                        L.fill(bx, yy + 3, 2, 1)
                if db > -0.5:
                    L.text(x0 + 29 + 31 * 3, yy, "!")

    def draw_echoes(self, x, y, w, h):
        """The repeats the delay makes: dry hit, then each echo, height = level. Ping-pong: L up, R down.
        Dual: left repeats up, right repeats (at the ratio) down. Reverse: each repeat is a rising ramp."""
        L = self.lcd
        p = self.p
        t_type = int(p["dly_type"])
        if not t_type:
            self.off_box(x, y, w, h, "DELAY")
            return
        L.frame(x, y, w, h)
        t = delay_seconds(p, self.bpm())
        s = int(p["dly_sync"])
        L.text(x + 4, y + 3, f_time(t).upper().replace(" ", ""), scale=2)
        right = SYNC[s][0] + ("  " + (f"{self.bpm():.0f} MIDI" if self.bpm() else f"{p['tempo']:.0f} BPM")) if s else "FREE"
        L.rtext(x + w - 4, y + 3, right)
        extra = {4: "R " + DUAL_RATIOS[dual_ratio(p)], 6: f"OCT {p['dly_color'] * 100:.0f}%"}.get(t_type, MODES[int(p["dly_mode"])].upper())
        L.rtext(x + w - 4, y + 12, DLY_TYPES[t_type].upper() + " " + extra.upper())
        g_top, g_bot = y + 20, y + h - 2
        mid = (g_top + g_bot) // 2
        amp_h = (g_bot - g_top) // 2 - 1
        gx0, gx1 = x + 13, x + w - 8
        L.hline(x + 2, mid, w - 4, dotted=True)
        L.text(x + 3, mid - 10, "L")
        L.text(x + 3, mid + 4, "R")
        mix = p["dly_mix"]
        dry = 1.0 if mix < 0.5 else 2 * (1 - mix)
        wet = 2 * mix if mix < 0.5 else 1.0
        frozen = bool(p["freeze"])
        fb = 1.0 if frozen else p["dly_fb"]
        mode = int(p["dly_mode"])
        width = p["dly_width"]
        loss = 1.0 if frozen else (min(p["dly_hicut"], 12000) / 12000) ** 0.2 * (1 - min(p["dly_locut"], 1000) / 4000)
        floor_db = -36.0

        def height(a):                          # bar height on a dB scale, so the whole tail shows
            db = 20 * math.log10(max(a, 1e-6))
            return int(clamp((db - floor_db) / -floor_db, 0, 1) * amp_h)

        amps, a = [], wet
        for k in range(24):
            if height(a) < 1:
                break
            amps.append(a)
            a *= fb * loss
        n = clamp(len(amps), 4, 12)
        step = (gx1 - gx0) / n
        bypass = not p["on"]
        dh = max(1, height(dry))
        L.columns(gx0, [mid - dh, mid - dh], [mid + dh, mid + dh])          # the dry hit
        if t_type == 4:                         # dual: two trains of repeats at different spacing
            ratio = DUAL_RATIO_V[dual_ratio(p)]
            for side, r in ((0, 1.0), (1, ratio)):
                for k, a in enumerate(amps[:24]):
                    ex = int(gx0 + (k + 1) * step * r)
                    if ex > gx1:
                        break
                    hh = max(1, height(a))
                    top, bot = (mid - hh, mid - 1) if side == 0 else (mid + 1, mid + hh)
                    L.columns(ex - 1, [top] * 3, [bot] * 3, dotted=bypass)
        else:
            for k, a in enumerate(amps[:n]):
                ex = int(gx0 + (k + 1) * step)
                L.vline(ex, mid - 1, 3)                                     # time grid: one tick per repeat
                hh = max(1, height(a))
                if mode == 1:                   # ping-pong: odd repeats left (up), even right (down)
                    side = int(hh * (1 - width))
                    up, down = (hh, side) if k % 2 == 0 else (side, hh)
                else:
                    up = down = hh
                if t_type == 5:                 # reverse: each repeat swells up to its end
                    rw = max(3, int(step * 0.8))
                    xs = np.arange(rw)
                    hu = (up * (xs + 1) / rw).astype(int)
                    hd = (down * (xs + 1) / rw).astype(int)
                    L.columns(ex - rw + 1, mid - hu, mid + hd, dotted=bypass)
                else:
                    L.columns(ex - 1, [mid - up] * 3, [mid + down] * 3, dotted=bypass)
        if frozen:
            self.frozen_tag(x + w - 4, y + 21)

    # ---- section pictures: one box (2, 35, 252 x 62) above the settings, the same on every FX page
    BOX = (2, 35, 252, 62)

    def off_box(self, x, y, w, h, name):
        L = self.lcd
        for xx in range(x, x + w, 2):
            L.lit[y, xx] = L.lit[y + h - 1, xx] = True
        for yy in range(y, y + h, 2):
            L.lit[yy, x] = L.lit[yy, x + w - 1] = True
        L.ctext(x + w // 2, y + h // 2 - 7, f"{name} OFF", scale=2)
        L.ctext(x + w // 2, y + h // 2 + 12, "LEFT / RIGHT ON TYPE SWITCHES IT ON")

    def draw_chain_graph(self, x, y, w, h):
        L = self.lcd
        p = self.p
        bypass = not p["on"]
        par = int(p["routing"]) in (1, 2)
        by, bh = y + 2, 26                                  # 1.10.0: eight blocks, so the boxes are shorter
        L.hline(x, by + bh // 2, w, dotted=True)

        tails = {"dly_type": self.engine.s.get("dly_tail", 0), "rev_type": self.engine.s.get("rev_tail", 0)}

        def box(bx, byy, bw, bhh, name, key, opts, one_line=False):
            t = int(p[key])
            on = t and not bypass
            label = opts[t].upper() if t else ("TAIL" if tails.get(key) else "OFF")
            L.erase(bx, byy, bw, bhh)
            if on:
                L.bar(bx, byy, bw, bhh)
            else:
                (L.frame if t else self._dotted_frame)(bx, byy, bw, bhh)
            if one_line:
                L.ctext(bx + bw // 2, byy + (bhh - 7) // 2, L.fit(f"{name} {label}", bw - 4), inv=on)
            else:
                L.ctext(bx + bw // 2, byy + 4, name, inv=on)
                L.ctext(bx + bw // 2, byy + 15, L.fit(label, bw - 4), inv=on)

        order = full_order(p)
        names = {B_TAPE: ("TAPE", "tp_type", TAPE_TYPES), B_FLT: ("FILTER", "flt_type", FLT_TYPES), 0: ("COMP", "cmp_type", CMP_TYPES), 1: ("EQ", "eq_type", OFFON), 2: ("AMP", "amp_type", AMP_TYPES),
                 3: ("MOD", "mod_type", MOD_TYPES), 4: ("DELAY", "dly_type", DLY_TYPES), 5: ("REVERB", "rev_type", REV_TYPES)}
        items = []
        for b in order:                                   # in Split, delay and reverb are one fork where the first is
            if par and b in (4, 5):
                if "fork" not in items:
                    items.append("fork")
            else:
                items.append(b)
        gap = 6
        fork_w = 58
        nb = len(items) - (1 if "fork" in items else 0)
        bw = (w - (len(items) - 1) * gap - (fork_w if "fork" in items else 0)) // max(1, nb)
        bx = x
        for i, it in enumerate(items):
            if it == "fork":
                L.erase(bx, by, fork_w, bh)
                L.hline(bx, by + bh // 2, 4)
                L.vline(bx + 4, by + 6, bh - 12)
                L.hline(bx + 4, by + 6, 4)
                L.hline(bx + 4, by + bh - 7, 4)
                px, pw = bx + 9, fork_w - 9
                box(px, by, pw, 12, "DLY", "dly_type", DLY_TYPES, one_line=True)
                box(px, by + 14, pw, 12, "REV", "rev_type", REV_TYPES, one_line=True)
                bx += fork_w
            else:
                nm, key, opts = names[it]
                box(bx, by, bw, bh, nm if L.width(nm) <= bw - 6 else B_SHORT[it], key, opts)
                bx += bw
            if i < len(items) - 1:
                L.text(bx + 1, by + bh // 2 - 3, ">")
            bx += gap
        if bypass:
            msg = "BYPASS - DRY SIGNAL"
        elif par:
            msg = f"{'SPLIT L/R' if int(p['routing']) == 2 else 'SPLIT'}  {f_bal(p['balance']).upper()}  SPREAD {p['spread'] * 100:.0f}%"
        else:
            msg = f"P{self.ui['preset']} {self.preset_name()}"
        L.ctext(x + w // 2, y + h - 9, msg + ("   FREEZE ON" if p["freeze"] else ""))

    def _dotted_frame(self, x, y, w, h):
        L = self.lcd
        for xx in range(x, x + w, 2):
            L.lit[y, xx] = L.lit[y + h - 1, xx] = True
        for yy in range(y, y + h, 2):
            L.lit[yy, x] = L.lit[yy, x + w - 1] = True

    def curve(self, x0, ys):
        """A connected line through one y per column, drawn in one go (polyline is far too slow on the Brick)."""
        ys = np.clip(np.rint(np.asarray(ys, float)).astype(int), 0, LCD_H - 1)
        if len(ys) < 2:
            return
        nxt = np.append(ys[1:], ys[-1])
        self.lcd.columns(x0, np.minimum(ys, nxt), np.maximum(ys, nxt))


    def draw_tape(self):
        # the TAPE page has five rows on the left: the graph takes one text line more
        self.draw_meters(18)
        x, y, w, h = self.BOX
        self.draw_tape_graph(x, y, w, h + 11)
        self.draw_sections(111)
        self.footer()

    # ---- TAPE drawing helpers. 1.10.0 beta 2: everything that does not move is drawn once and kept as a mask,
    # and the moving lines are drawn in one numpy step (one LCD.line per segment was far too slow on the Brick)
    def _segs(self, segs, k=48):
        """Many straight lines at once: segs = [(x0, y0, x1, y1), ...]."""
        if not segs:
            return
        a = np.asarray(segs, float)
        t = np.linspace(0.0, 1.0, k)[None, :]
        xs = np.rint(a[:, 0:1] + (a[:, 2:3] - a[:, 0:1]) * t).astype(int).ravel()
        ys = np.rint(a[:, 1:2] + (a[:, 3:4] - a[:, 1:2]) * t).astype(int).ravel()
        ok = (xs >= 0) & (xs < LCD_W) & (ys >= 0) & (ys < LCD_H)
        self.lcd.lit[ys[ok], xs[ok]] = True

    def _circle(self, cx, cy, r):
        a = np.linspace(0, 2 * np.pi, max(24, int(r * 8)), endpoint=False)
        xs = np.rint(cx + r * np.cos(a)).astype(int)
        ys = np.rint(cy + r * np.sin(a)).astype(int)
        self.lcd.lit[np.clip(ys, 0, LCD_H - 1), np.clip(xs, 0, LCD_W - 1)] = True

    def _disc(self, cx, cy, r0, r1):
        """A ring of tape, drawn half-tone (masks kept per size)."""
        cache = self.__dict__.setdefault("_tp_discs", {})
        m = cache.get((r0, r1))
        if m is None:
            yy, xx = np.ogrid[-r1:r1 + 1, -r1:r1 + 1]
            d = xx * xx + yy * yy
            m = cache[(r0, r1)] = (d <= r1 * r1) & (d >= r0 * r0)
        x0, y0 = cx - r1, cy - r1
        if x0 < 0 or y0 < 0 or x0 + m.shape[1] > LCD_W or y0 + m.shape[0] > LCD_H:
            return
        sub = self.lcd.lit[y0:y0 + m.shape[0], x0:x0 + m.shape[1]]
        half = ((np.arange(m.shape[0])[:, None] + y0 + np.arange(m.shape[1])[None, :] + x0) % 2) == 0
        sub |= m & half

    def _tape_geom(self, t, x, y, w, h):
        """Where everything sits, for one machine type."""
        if t == 1:
            return dict(cy=y + 32, r=23, lx=x + 34, rx=x + 124, hy=y + 64, g1=x + 52, g2=x + 106,
                        heads=(x + 67, x + 79, x + 91), vu=(x + 162, y + 7, 84, 58))
        sx, sy, sw, sh = x + 6, y + 13, 144, 56
        wx, wy, ww, wh = sx + 24, sy + 18, sw - 48, 22
        return dict(shell=(sx, sy, sw, sh), win=(wx, wy, ww, wh), cy=wy + wh // 2, lx=sx + 40, rx=sx + sw - 40,
                    ty=sy + sh - 7, vu=(x + 162, y + 7, 84, 58))

    def _tape_static(self, t, x, y, w, h):
        """The parts that never move: frame, reels' rims or the cassette shell, heads, VU scale. Drawn once."""
        key = (t, x, y, w, h)
        cache = self.__dict__.setdefault("_tp_static", {})
        if key not in cache:
            L = self.lcd
            keep = L.lit.copy()
            L.lit[:] = False
            G = self._tape_geom(t, x, y, w, h)
            L.frame(x, y, w, h)
            if t == 1:
                for cx in (G["lx"], G["rx"]):
                    self._circle(cx, G["cy"], G["r"])
                    self._circle(cx, G["cy"], G["r"] - 2)
                    self._circle(cx, G["cy"], 4)
                self._circle(G["g1"], G["hy"], 3)
                self._circle(G["g2"], G["hy"], 3)
                for hx in G["heads"]:
                    L.fill(hx - 4, G["hy"] - 2, 9, 5)            # erase, record, play heads
            else:
                sx, sy, sw, sh = G["shell"]
                L.frame(sx, sy, sw, sh)
                L.frame(sx + 2, sy + 2, sw - 4, sh - 4)
                L.frame(sx + 10, sy + 5, sw - 20, 10)            # label
                L.text(sx + 15, sy + 7, "C-90  SIDE A" if t == 2 else "C-60  OLD MIX")
                L.frame(*G["win"])
                L.frame(sx + sw // 2 - 10, sy + sh - 5, 20, 5)  # head opening
                for k in (sx + 8, sx + sw - 13):
                    L.frame(k, sy + sh - 10, 5, 5)               # screw holes
                for cx in (G["lx"], G["rx"]):
                    self._circle(cx, G["cy"], 4)
                if t == 3:
                    sc = np.random.default_rng(7)               # scratches on the worn shell: always the same ones
                    for _ in range(14):
                        xx, yy = int(sc.integers(sx + 3, sx + sw - 4)), int(sc.integers(sy + 3, sy + sh - 4))
                        L.lit[yy, xx] = not L.lit[yy, xx]
            vx, vy, vw, vh = G["vu"]
            L.frame(vx, vy, vw, vh)
            L.text(vx + 4, vy + 3, "VU")
            cxv, cyv, rv = vx + vw // 2, vy + vh - 7, 34
            seg = []
            for k in range(11):
                a = math.radians(-155 + k * 13)
                r0 = rv - (6 if k >= 8 else 3)
                seg.append((cxv + r0 * math.cos(a), cyv + r0 * math.sin(a), cxv + rv * math.cos(a), cyv + rv * math.sin(a)))
            self._segs(seg, 8)
            arc = np.radians(np.arange(-155, -24, 2))
            L.lit[np.rint(cyv + rv * np.sin(arc)).astype(int), np.rint(cxv + rv * np.cos(arc)).astype(int)] = True
            L.text(vx + 3, vy + vh - 9, "-20")
            L.rtext(vx + vw - 3, vy + vh - 9, "+3")
            L.fill(cxv - 2, cyv - 1, 5, 2)
            cache[key] = L.lit.copy()
            L.lit[:] = keep
        self.lcd.lit |= cache[key]

    def draw_tape_graph(self, x, y, w, h):
        L = self.lcd
        p = self.p
        t = int(p["tp_type"])
        if not t:
            self.off_box(x, y, w, h, "TAPE")
            return
        es = self.engine.s
        now = time.monotonic()
        dt = clamp(now - getattr(self, "_tp_t", now), 0.0, 0.2)
        self._tp_t = now
        running = bool(p["on"])
        sp = float(p["tp_speed"])
        rate = [0, 2.6, 1.6, 1.4][t] * sp                # reel turns per second: the type's speed times Speed
        if running:
            spd = 1.0 + (float(es.get("tp_spd_now", 1.0)) - 1.0) * 15.0      # the wow, made easy to see
            self._tp_ph = getattr(self, "_tp_ph", 0.0) + dt * rate * spd * 2 * math.pi
            self._tp_run = getattr(self, "_tp_run", 0.0) + dt * sp
        ph = getattr(self, "_tp_ph", 0.0)
        fill = (getattr(self, "_tp_run", 0.0) % 240.0) / 240.0   # the tape winds over in 4 minutes, then a new one
        flut = clamp(abs(float(es.get("tp_fl", 0.0))), 0.0, 1.5)
        self._tape_static(t, x, y, w, h)
        G = self._tape_geom(t, x, y, w, h)
        ips = (15.0 if t == 1 else 1.875) * sp
        L.text(x + 4, y + 3, f"{TAPE_TYPES[t].upper() if t < 3 else 'WORN CASSETTE'} {ips:.2g} IPS")
        seg = []
        if t == 1:
            cy, r, lx, rx, hy = G["cy"], G["r"], G["lx"], G["rx"], G["hy"]
            rl, rr = int(6 + (1 - fill) * 14), int(6 + fill * 14)
            for cx, rp in ((lx, rl), (rx, rr)):
                self._disc(cx, cy, 5, rp)
                for k in range(3):
                    a = ph + k * 2 * math.pi / 3
                    ca, sa = math.cos(a), math.sin(a)
                    seg.append((cx + (rp + 1) * ca, cy + (rp + 1) * sa, cx + (r - 2) * ca, cy + (r - 2) * sa))
                    seg.append((cx + 4 * ca, cy + 4 * sa, cx + 6 * ca, cy + 6 * sa))
            seg.append((lx - rl, cy, G["g1"] - 3, hy))
            seg.append((rx + rr, cy, G["g2"] + 3, hy))
            xs = np.arange(G["g1"], G["g2"] + 1)
            self.curve(G["g1"], hy - 4 + 0.9 * flut * np.sin(xs * 1.1 + ph * 9))
        else:
            sx, sy, sw, sh = G["shell"]
            cy, lx, rx, ty = G["cy"], G["lx"], G["rx"], G["ty"]
            rl, rr = int(6 + (1 - fill) * 5), int(6 + fill * 5)
            for cx, rp in ((lx, rl), (rx, rr)):
                self._disc(cx, cy, 5, rp)
                for k in range(6):
                    a = ph * (1.8 if t == 2 else 1.5) + k * math.pi / 3
                    seg.append((cx + 2 * math.cos(a), cy + 2 * math.sin(a), cx + 4 * math.cos(a), cy + 4 * math.sin(a)))
            seg.append((lx, cy + rl, sx + 18, ty))
            seg.append((rx, cy + rr, sx + sw - 18, ty))
            xs = np.arange(sx + 18, sx + sw - 18)
            self.curve(sx + 18, ty + flut * (0.7 if t == 2 else 1.3) * np.sin(xs * 1.1 + ph * 9))
        # VU needle
        vx, vy, vw, vh = G["vu"]
        vu = clamp(float(es.get("tp_vu", 0.0)), 0.0, 1.0) if running else 0.0
        cxv, cyv, rv = vx + vw // 2, vy + vh - 7, 34
        na = math.radians(-155 + vu * 130)
        seg.append((cxv, cyv, cxv + (rv - 2) * math.cos(na), cyv + (rv - 2) * math.sin(na)))
        self._segs(seg)
        L.rtext(vx + vw - 4, vy + 3, "SAT" if vu > 0.87 else f"DRIVE {p['tp_drive'] * 100:.0f}%")
        # hiss: dots along the tape, dropouts: a gap and "DROP"
        hiss = p["tp_hiss"]
        if hiss > 0 and running:
            k = int(hiss * 40)
            rng = np.random.default_rng()
            L.lit[rng.integers(y + h - 22, y + h - 3, k), rng.integers(x + 8, x + 156, k)] = True
        if running and float(es.get("tp_drop_now", 0.0)) > 0.08:
            L.erase(x + 68, y + h - 11, 20, 9)
            L.text(x + 70, y + h - 10, "DROP")

    def draw_flt(self):
        self.fx_page(self.draw_flt_graph)

    def draw_flt_graph(self, x, y, w, h):
        if not int(self.p["flt_type"]):
            self.off_box(x, y, w, h, "FILTER")
            return
        self.lcd.frame(x, y, w, h)
        self.draw_envf_graph(x, y, w, h)

    def draw_envf_graph(self, x, y, w, h):
        """Envelope filter: the filter's curve where it is now, the input level against the threshold, how open."""
        L = self.lcd
        p = self.p
        amt = clamp(float(self.engine.s.get("ef_amt", 0.0)), 0.0, 1.0)
        lvl = float(self.engine.s.get("ef_lvl", -120.0))
        hp = int(p["ef_mode"]) == 1
        L.text(x + 4, y + 3, "ENV FILTER", scale=2)
        L.rtext(x + w - 4, y + 3, f"OPEN {amt * 100:.0f}%")
        L.rtext(x + w - 4, y + 12, "HIGH-PASS" if hp else "LOW-PASS")
        # filter curve, 30 Hz .. 16 kHz, -30 .. +12 dB
        ex0, ex1, top, bot = x + 6, x + w - 34, y + 22, y + h - 5
        n = ex1 - ex0
        f = 30 * (16000 / 30) ** (np.arange(n) / (n - 1))
        oct = 7 * p["ef_range"]
        fc = p["ef_floor"] / 2 ** (amt * oct) if hp else p["ef_floor"] * 2 ** (amt * oct)
        fc = clamp(fc, 20, 20000)
        q = 0.55 + 1.25 * p["ef_res"] ** 1.5
        resp = _bq("hp" if hp else "lp", fc, q, 0, f)
        span = math.log(16000 / 30)
        def fx(hz):
            return ex0 + int(math.log(clamp(hz, 30, 16000) / 30) / span * (n - 1))
        zero = top + int(12 / 42 * (bot - top))
        L.hline(ex0, zero, n, dotted=True)
        self.curve(ex0, zero - np.clip(resp, -30, 12) / 42 * (bot - top))
        far = p["ef_floor"] / 2 ** oct if hp else p["ef_floor"] * 2 ** oct
        L.vline(fx(p["ef_floor"]), bot - 3, 4)                 # closed
        L.vline(fx(far), bot - 3, 4)                            # fully open
        # input level meter with the threshold mark (-80 .. 0 dB)
        mx, mw = x + w - 26, 8
        L.frame(mx, top, mw, bot - top)
        def my(db):
            return bot - int((clamp(db, -80, 0) + 80) / 80 * (bot - top))
        yl = my(lvl)
        if yl < bot - 1:
            L.bar(mx + 2, yl, mw - 4, bot - 1 - yl)
        yt = my(p["ef_thr"])
        L.hline(mx - 3, yt, mw + 6)
        L.text(mx + mw + 2, yt - 3, "T")

    def draw_mod_graph(self, x, y, w, h):
        L = self.lcd
        p = self.p
        t = int(p["mod_type"])
        if not t:
            self.off_box(x, y, w, h, "MOD")
            return
        L.frame(x, y, w, h)
        rate, depth = mod_rate_hz(p, self.bpm()), p["mod_depth"]
        L.text(x + 4, y + 3, MOD_TYPES[t].upper(), scale=2)
        sync = SYNC[int(p["mod_sync"])][0]
        if t == 8:
            L.rtext(x + w - 4, y + 3, f"SLICE {glitch_slice_ms(p):.0f} MS" + (f" {sync}" if int(p["mod_sync"]) else ""))
            trig = ["", " ATTACK", " CLOCK+ATTACK"][int(p.get("gl_trig", 0))]
            L.rtext(x + w - 4, y + 12, f"CHANCE {depth * 100:.0f}%  INT {p['mod_color'] * 100:.0f}%{trig}")
            ev = int(self.engine.s.get("glitch_ev", 0))
            L.ctext(x + w // 2, y + 25, GLITCH_NAMES[ev] if ev else "- LIVE -", scale=2)
            # the chain: the events switched on; the one playing now is lit
            m = glitch_mask(p)
            chain = [e for e in range(1, NUM_GLITCH + 1) if m & (1 << (e - 1))]
            if not chain:
                L.ctext(x + w // 2, y + 48, "NO EVENTS ON: PRESS A ON EVENTS")
            cw = min((w - 8) // max(len(chain), 6), 40) if chain else 0
            boxed = cw >= 26                                 # many events: names only, the one playing lit
            x0 = x + (w - cw * len(chain)) // 2 + 1
            names = GLITCH_TINY if L.width("RPT") > cw - 3 else GLITCH_SHORT   # too many for 3 letters
            for k, e in enumerate(chain):
                bx = x0 + k * cw
                L.erase(bx, y + 44, cw - 1, 14)
                if e == ev:
                    L.bar(bx, y + 44, cw - 1, 14)
                    L.ctext(bx + cw // 2, y + 48, names[e], inv=True)
                else:
                    if boxed:
                        L.frame(bx, y + 44, cw - 2, 14)
                    else:
                        L.hline(bx + 1, y + 57, cw - 3, dotted=True)
                    L.ctext(bx + cw // 2, y + 48, names[e])
            return
        L.rtext(x + w - 4, y + 3, f_rate(rate).upper() + (f" {sync}" if int(p["mod_sync"]) else ""))
        L.rtext(x + w - 4, y + 12, f"DEPTH {depth * 100:.0f}%  {P_MOD_COLOR.lab(p).upper()} {p['mod_color'] * 100:.0f}%")
        # the LFO for left and right, moving in real time
        offset = {5: 0.0, 6: 0.5, 7: 0.0}.get(t, 0.25 if t in (3, 4) else 0.5 * p["mod_color"] + 1 / 6)
        cycles = clamp(rate * 2.0, 0.5, 14)
        gx0, gx1 = x + 12, x + w - 4
        n = gx1 - gx0
        ph0 = (time.time() * rate) % 1.0
        amp = max(1.0, depth * 7.5)
        shape = p["mod_color"] if t in (5, 6) else 0.0
        k = 1 + shape * 12
        for row, (label, off) in enumerate((("L", 0.0), ("R", offset))):
            cy = y + 29 + row * 17
            L.text(x + 3, cy - 3, label)
            L.hline(gx0, cy, n, dotted=True)
            ph = ph0 + off - np.arange(n) / n * cycles
            sw = np.sin(2 * np.pi * ph)
            if shape > 0.01:
                sw = np.tanh(k * sw) / math.tanh(k)
            if t == 7 and p["mod_color"] > 0.01:        # drift: some random wander on the vibrato
                rng = np.random.default_rng(int(time.time() * rate * 2) % 1000)
                wander = np.interp(np.arange(n), np.linspace(0, n, 6), rng.uniform(-1, 1, 6))
                sw = (1 - p["mod_color"]) * sw + p["mod_color"] * wander
            self.curve(gx0, cy - sw * amp)

    def rt60(self, p=None):
        """Rough reverb time: tank loop time and gain (decay applied 4 times per loop), less the damping."""
        p = p or self.p
        size = REV_SIZE[int(p["rev_type"])]
        loop = 21589 * size / 29761
        dec = 0.2 + 0.795 * p["rev_decay"]
        db_loop = -4 * 20 * math.log10(dec)
        return loop * 60 / db_loop * (0.75 - 0.3 * p["rev_damp"])

    def draw_rev_graph(self, x, y, w, h):
        L = self.lcd
        p = self.p
        t = int(p["rev_type"])
        if not t:
            self.off_box(x, y, w, h, "REVERB")
            return
        L.frame(x, y, w, h)
        frozen = bool(p["freeze"])
        rt = self.rt60()
        pre = p["rev_pre"]
        L.text(x + 4, y + 3, REV_TYPES[t].upper(), scale=2)
        L.rtext(x + w - 4, y + 3, "DECAY HELD" if frozen else f"DECAY {rt:.1f} S")
        sub = f"PRE-DELAY {pre * 1000:.0f} MS"
        if t in (5, 6):
            sub = f"{P_REV_COLOR.lab(p).upper()} {p['rev_color'] * 100:.0f}%  PRE {pre * 1000:.0f} MS"
        L.rtext(x + w - 4, y + 12, sub)
        # energy over time: a gap for the pre-delay, dense early part, then the tail (dB scale)
        gx0, gx1, top, bot = x + 4, x + w - 4, y + 21, y + h - 3
        span = clamp(max(rt * 1.15 + pre, 0.6), 0.6, 16.0)
        L.hline(gx0, bot, gx1 - gx0)
        n = gx1 - gx0
        jit = 0.55 + 0.45 * np.random.default_rng(7).random(n)
        tt = np.arange(n) / n * span - pre
        db = np.zeros(n) if frozen else -60 * np.maximum(tt, 0) / max(rt, 0.05)
        rise = 0.02 if t != 6 else 0.15 + 1.2 * p["rev_color"]          # bloom: a slow build
        att = np.minimum(1.0, np.maximum(tt, 0) / rise + (0.2 if t != 6 else 0.0))
        hgt = (np.clip((db + 48) / 48, 0, 1) * (bot - top) * jit * att).astype(int)
        hgt[(tt < 0) | (np.arange(n) % 2 == 1)] = 0                 # a bar every second column
        L.columns(gx0, bot - hgt, np.where(hgt > 0, bot - 1, bot - hgt - 1))
        secs = 1 if span < 4 else 2 if span < 9 else 4
        for k in range(1, int(span / secs) + 1):
            xm = gx0 + int(k * secs / span * (gx1 - gx0))
            if xm < gx1 - 10:
                L.vline(xm, bot + 1, 2)
        if frozen:
            self.frozen_tag(x + w - 4, y + 21)
        else:
            L.rtext(gx1 - 2, top, f"{span:.0f} S" if span >= 2 else f"{span:.1f} S")

    def footer(self):
        L = self.lcd
        L.hline(0, 178, LCD_W, dotted=True)
        hint = "X BYP  Y TAP  SEL FREEZE  L2/R2 PRESET" if self.last_input == "pad" else \
            "SPACE BYP  T TAP  F FREEZE  , . PRESET"
        L.ctext(128, 183, hint)

    def fx_page(self, graph):
        self.draw_meters(18)
        graph(*self.BOX)
        self.draw_sections(100)
        self.footer()

    def draw_chain(self):
        # 1.9.0: seven blocks, so the CHAIN list has one more row: the graph is one text line shorter
        self.draw_meters(18)
        x, y, w, h = self.BOX
        self.draw_chain_graph(x, y, w, h - 22)              # 1.10.0: eight blocks, one more CHAIN row
        self.draw_sections(78)
        self.footer()


    def draw_mod(self):
        self.fx_page(self.draw_mod_graph)

    def draw_dly(self):
        self.fx_page(self.draw_echoes)

    def draw_rev(self):
        self.fx_page(self.draw_rev_graph)

    def draw_io(self):
        L = self.lcd
        self.draw_meters(17)
        L.hline(0, 33, LCD_W, dotted=True)
        self.draw_sections(37)
        s = self.engine.s
        x, w, ey = 131, 123, 37
        L.text(x, ey, "STATUS")
        L.hline(x + L.width("STATUS") + 2, ey + 6, w - L.width("STATUS") - 32, dotted=True)
        L.bar(x + w - 26, ey - 2, 26, 11)                    # 1.9.0: the SET tab has two pages
        L.text(x + w - 24, ey, "1/2", inv=True)
        if self.engine.threaded:
            no_data = s["cap_open"] and time.time() - self.last_cap_change > 1.5
            in_state = ("NO INPUT" if self.cur_card is None else "OPENING" if not s["cap_open"]
                        else "NO DATA" if no_data else "SYNCING" if s["priming"] else "RUNNING")
            usb_db = 20 * math.log10(max(s["cap_raw"], 1e-6))
            rows = [("INPUT", in_state),
                    ("DEVICE", self.device_status()),
                    ("USB LEVEL", f"{usb_db:.0f} DB" if s["cap_open"] and usb_db > -110 else "SILENT" if s["cap_open"] else "-"),
                    ("RATE", f"{SR / 1000:g} KHZ {int(s['cap_ch'])}CH" if s["cap_open"] else "-"),
                    ("DRIFT", f"{s['ppm']:+.0f} PPM"),
                    ("LATENCY", f"{(s['target'] + s['play_buffer'] + s['cap_period']) / SR * 1000:.0f} MS"),
                    ("DROPOUTS", f"{int(s['underruns'] + s['rs_under'] + s['cap_xruns'])}"),
                    ("CPU", f"{s['load'] * 100:.0f}%")]
        else:
            rows = [("INPUT", "TEST SOUND"), ("OUTPUT", "DESKTOP SDL"), ("RATE", f"{SR / 1000:g} KHZ")]
        for i, (k, v) in enumerate(rows):
            yy = ey + 12 + i * 12
            lw = L.text(x + 1, yy, k)
            L.rtext(x + w - 2, yy, L.fit(v, w - lw - 8))
        err = self.engine.text("eng_cap_error") if self.engine.threaded and not s["cap_open"] else ""
        lines = [L.fit("IN: " + err, 250), ""] if err else ["USB AUDIO IN, JACK OUT.", "AUTO TAKES THE FIRST USB CARD"]
        for i, line in enumerate(lines):
            L.text(3, 166 + i * 11, line)

    def device_status(self):
        """USB n IN m of the device the engine really has open (it may have fallen back to DEV=0)."""
        if not self.cur_card:
            return "-"
        d = opened_dev(self.engine.text("eng_cap_device")) if self.engine.s.get("cap_open") else None
        d = self.cur_dev if d is None else d
        return f"{self.src_label(self.cur_card, True)} IN {self.in_number(self.cur_card, d)}"

    def draw_set(self):
        L = self.lcd
        self.draw_sections(18)
        x, w, ey = 131, 123, 18
        L.text(x, ey, "ENGINE")
        L.hline(x + L.width("ENGINE") + 2, ey + 6, w - L.width("ENGINE") - 32, dotted=True)
        L.bar(x + w - 26, ey - 2, 26, 11)                    # 1.9.0: the SET tab has two pages
        L.text(x + w - 24, ey, "2/2", inv=True)
        s = self.engine.s
        rows = [("VERSION", f"{VERSION} {BETA.replace('BETA ', 'B') if BETA else 'SARTA'}"),   # 1.10: room for "1.10.0 B1" ("DSP", "NATIVE C"), ("BLOCK", f"{BLOCK} FR"),
                ("REALTIME", "YES" if s["rt"] else "NO") if self.engine.threaded else ("OUTPUT", "SDL"),
                ("MIDI", ", ".join(self.midi.devices) or "NONE"),
                ("CLOCK", f"{self.midi.clock_bpm:.1f} BPM" if self.midi.clock_running() else "-")]
        for i, (k, v) in enumerate(rows):
            yy = ey + 12 + i * 12
            lw = L.text(x + 1, yy, k)
            L.rtext(x + w - 2, yy, L.fit(v, w - lw - 8))
        for i, line in enumerate(["START: SAVE TO A USER SLOT (16-127).", "B ON AN FX VALUE: MIDI LEARN.",
                                  "PROGRAM CHANGE 0-127 PICKS THE PRESET.", "P16* = CHANGED, NOT SAVED YET."]):
            L.text(3, 139 + i * 11, line)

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

    # ---------- PLAY page
    def play_button(self, btn, repeat):
        u = self.ui
        if self.learn_pick:
            key = {"up": "play_up", "down": "play_down", "left": "play_left", "right": "play_right",
                   "x": "play_tuner", "a": "play_x"}.get(btn)
            if key == "play_x":
                self.learn_pick = False
                self.learn = key
                self.show_toast("MOVE THE JOYSTICK LEFT AND RIGHT  (B CANCELS)" if self.midi.devices
                                else "NO MIDI DEVICE FOUND: CONNECT IT (B CANCELS)", 10)
            elif key:
                self.learn_pick = False
                self.learn = key
                self.show_toast(f"Move a MIDI pedal for {cc_label(key)}  (B cancels)", 8)
            return
        if self.play_mode == "tuner":
            if btn in ("left", "right"):
                u["tune_ref"] = int(clamp(u["tune_ref"] + (1 if btn == "right" else -1), 430, 450))
                self.save_settings()
            elif btn == "a" and not repeat:
                u["tune_mute"] = 0 if u["tune_mute"] else 1
                self.save_settings()
                self.show_toast("OUTPUT MUTED WHILE TUNING" if u["tune_mute"] else "OUTPUT ON WHILE TUNING", 1.5)
            elif btn == "x" and not repeat:
                self.toggle_tuner()
            elif btn == "b" and not repeat:
                self.start_play_learn()
            return
        if btn == "a" and not repeat:
            u["play_target"] = (u["play_target"] + 1) % len(PLAY_TARGETS)
            self.save_settings()
        elif btn == "x" and not repeat:
            self.toggle_tuner()
        elif btn == "b" and not repeat:
            self.start_play_learn()
        # the arrows are read every loop in update_play (held = playing)

    def start_play_learn(self):
        self.learn_pick = True
        self.show_toast("MIDI LEARN: AN ARROW, X TUNER, A JOYSTICK", 8)

    def toggle_tuner(self, from_pedal=False):
        if self.play_mode == "tuner" and PAGES[self.page] == "PLAY":
            self.play_mode = "scope"
        else:
            if from_pedal:
                self.page = PAGES.index("PLAY")
            self.play_mode = "tuner"
            self.tune.update(hz=0.0, t=0.0, hist=[])
        self.dirty = True

    def update_play(self):
        """Every loop: tell the engine what is held (arrows, pedals, joystick); the engine runs the moves
        itself, smoothly. Run the tuner while it is on screen."""
        now = time.time()
        self.last_loop = now
        on_play = PAGES[self.page] == "PLAY" and self.dialog is None
        playing = on_play and self.play_mode == "scope" and not self.learn_pick and self.learn is None
        ax = dict(self.play_axis)
        if playing:                                     # the analog stick: whichever is pushed further wins
            for k in ("x", "y"):
                if abs(self.stick[k]) > abs(ax[k]):
                    ax[k] = self.stick[k]
        from_axis = {"right": max(0.0, ax["x"]), "left": max(0.0, -ax["x"]),
                     "up": max(0.0, ax["y"]), "down": max(0.0, -ax["y"])}
        wants, mask = [], 0
        for i, d in enumerate(PLAY_DIRS):
            want_b = 1.0 if playing and d in self.held else 0.0
            cv, direct = self.play_cc.get(d, (0.0, False))
            if from_axis[d] > 0:                        # joystick: follow the hand
                cv, direct = max(from_axis[d], cv if direct else 0.0), True
            # expression pedal / joystick: the pedal is the position. A pedal resting at 0 does not cut short
            # the glide back of the D-pad: it only takes over once it moves (or if it was the one moving)
            if direct and cv >= want_b and (cv > 0 or self.play_src.get(d) == "pedal"):
                wants.append(cv)
                mask |= 1 << i
                self.play_src[d] = "pedal"
            else:
                wants.append(max(want_b, cv))
                self.play_src[d] = "ramp"
        msg = (self.ui["play_target"], tuple(round(w, 4) for w in wants), mask)
        if msg != self.play_sent:
            self.engine.perf_move(msg[0], msg[1], msg[2], PLAY_RISE, PLAY_FALL)   # the engine runs the moves
            self.play_sent = msg
        am = self.engine.perf_amounts()                 # what the engine is doing now, for the screen
        new = dict(zip(PLAY_DIRS, (float(v) for v in am)))
        if on_play and new != self.play_amt:
            self.dirty = True
        self.play_amt = new
        tun = on_play and self.play_mode == "tuner"
        if tun != self.tuner_on or (tun and getattr(self, "_mute_sent", None) != self.ui["tune_mute"]):
            self.engine.tuner(tun, bool(self.ui["tune_mute"]))
            self.tuner_on = tun
            self._mute_sent = self.ui["tune_mute"]
        if tun and now >= self.tune["next"]:
            self.tune["next"] = now + 0.07
            self.read_pitch(now)

    def read_pitch(self, now):
        t = self.tune
        level = self.engine.s.get("tun_pk", 0.0)
        hz = 0.0
        if level > 0.002:                               # about -54 dB: below that there is no note to read
            buf, sr = self.engine.tuner_read(4096)
            hz, clar = detect_pitch(buf, sr)
            if clar < 0.6:
                hz = 0.0
        if hz:
            h = t["hist"]
            # a new note (more than a semitone away) starts a fresh average; otherwise a short median
            if h and abs(12 * math.log2(hz / h[-1])) > 1.0:
                h.clear()
            h.append(hz)
            del h[:-5]
            t["hz"] = float(np.median(h))
            t["t"] = now
        elif now - t["t"] > 0.6:
            t["hz"] = 0.0
            t["hist"] = []

    def draw_play(self):
        if self.play_mode == "tuner":
            self.draw_tuner()
            return
        L = self.lcd
        name, key, opts, left, right = PLAY_TARGETS[self.ui["play_target"]]
        typ = int(self.p[key])
        L.text(2, 18, "PLAY")
        lab = f"EFFECT {name} {opts[typ].upper() if typ else 'OFF'}"
        lab_w = L.width(lab) + 6
        L.bar(254 - lab_w, 16, lab_w, 11)
        L.text(254 - lab_w + 3, 18, lab, inv=True)
        L.hline(0, 29, LCD_W, dotted=True)
        self.draw_scope(2, 32, 252, 104)
        # the gestures: a small pad with the position, and what each arrow does
        y0 = 140
        L.hline(0, y0, LCD_W, dotted=True)
        px, py, ps = 4, y0 + 4, 33
        L.frame(px, py, ps, ps)
        L.hline(px + 1, py + ps // 2, ps - 2, dotted=True)
        L.vline(px + ps // 2, py + 1, ps - 2, dotted=True)
        m = self.play_amt
        cx = px + ps // 2 + int(round((m["right"] - m["left"]) * (ps // 2 - 3)))
        cy = py + ps // 2 - int(round((m["up"] - m["down"]) * (ps // 2 - 3)))
        L.fill(cx - 2, cy - 2, 5, 5)
        rows = [("UP", "CUT LOWS", "up"), ("DOWN", "CUT HIGHS", "down"),
                ("LEFT", left if typ else "(EFFECT OFF)", "left"), ("RIGHT", right if typ else "(EFFECT OFF)", "right")]
        mapped = {k: c for c, k in self.ui["ccmap"].items()}
        for i, (k, v, d) in enumerate(rows):
            y = y0 + 4 + i * 9
            L.text(44, y, k)
            jm = ("play_x" if d in ("left", "right") else "play_y") in mapped
            L.text(80, y, v + (" *" if "play_" + d in mapped or jm else ""))
            bw = 70
            L.frame(182, y, bw, 7)
            L.fill(183, y + 1, int(round(m[d] * (bw - 2))), 5)
        L.hline(0, 178, LCD_W, dotted=True)
        L.ctext(128, 183, "HOLD ARROWS  A EFFECT  X TUNER  B LEARN")

    def draw_scope(self, x, y, w, h):
        """Oscilloscope of the output, left on top and right below, started on a rising zero crossing
        so a steady note stands still. Each column shows the lowest and highest sample under it."""
        L = self.lcd
        if not self.engine.threaded and not hasattr(self.engine, "lib"):
            return
        n_show = 1536                                    # 32 ms on screen
        buf = self.engine.scope(4096)
        mono = buf[:, 0] + buf[:, 1]
        start = len(buf) - n_show
        seg = mono[len(buf) - n_show - 1024:len(buf) - n_show]
        z = np.nonzero((seg[:-1] <= 0) & (seg[1:] > 0))[0]
        if len(z):
            start = len(buf) - n_show - 1024 + int(z[-1]) + 1
        win = buf[start:start + n_show]
        pk = float(np.abs(win).max()) if len(win) else 0.0
        target = 1.0 / max(pk, 0.02) * 0.9               # auto zoom: quiet sounds still fill the screen
        self.scope_gain = min(target, self.scope_gain * 1.15) if target > self.scope_gain else target
        g = min(self.scope_gain, 30.0)
        ch_h = (h - 2) // 2
        cols = np.array_split(np.arange(len(win)), w)
        for c in range(2):
            top_y = y + c * (ch_h + 2)
            mid = top_y + ch_h // 2
            L.hline(x, mid, w, dotted=True)
            L.text(x, top_y, "LR"[c])
            v = win[:, c] * g
            lo = np.array([v[ix].min() for ix in cols]) if len(win) else np.zeros(w)
            hi = np.array([v[ix].max() for ix in cols]) if len(win) else np.zeros(w)
            half = ch_h // 2 - 1
            t_ = np.clip(np.rint(mid - hi * half), top_y, top_y + ch_h - 1).astype(int)
            b_ = np.clip(np.rint(mid - lo * half), top_y, top_y + ch_h - 1).astype(int)
            L.columns(x, t_, b_)
        if pk < 1e-4:
            L.ctext(x + w // 2, y + h // 2 - 3, "NO SOUND")

    def draw_tuner(self):
        L = self.lcd
        u = self.ui
        L.text(2, 18, "TUNER")
        L.rtext(254, 18, f"REF A {u['tune_ref']} HZ" + ("  MUTED" if u["tune_mute"] else ""))
        L.hline(0, 29, LCD_W, dotted=True)
        hz = self.tune["hz"]
        x0, x1, ny = 28, 228, 112                       # the cents scale, -50 .. +50
        mid = (x0 + x1) // 2
        L.hline(x0, ny, x1 - x0 + 1)
        for c in range(-50, 51, 10):
            xx = mid + int(round(c * (x1 - x0) / 100))
            th = 9 if c == 0 else 5 if c % 50 else 7
            L.vline(xx, ny - th, th)
        L.text(x0 - 6, ny + 5, "-50")
        L.ctext(mid, ny + 5, "0")
        L.rtext(x1 + 7, ny + 5, "+50")
        if not hz:
            L.ctext(128, 52, "-", scale=5)
            L.ctext(128, 140, "PLAY A NOTE")
        else:
            nm, octv, cents = note_of(hz, float(u["tune_ref"]))
            nw = L.width(nm, 6)
            L.text(128 - nw // 2, 38, nm, scale=6)
            L.text(128 + nw // 2 + 4, 66, str(octv), scale=2)
            xx = mid + int(round(clamp(cents, -50, 50) * (x1 - x0) / 100))
            L.fill(xx - 1, ny - 16, 3, 15)
            ok = abs(cents) < 3
            if ok:
                L.bar(mid - 24, 128, 48, 11)
                L.ctext(mid, 130, "IN TUNE", inv=True)
            else:
                L.ctext(mid, 130, ("FLAT  <" if cents < 0 else "SHARP  >") if abs(cents) >= 3 else "")
            cr = int(round(cents))
            L.ctext(128, 146, f"{hz:.1f} HZ   {'0' if cr == 0 else f'{cr:+d}'} CENTS")
        L.hline(0, 178, LCD_W, dotted=True)
        L.ctext(128, 183, "LEFT/RIGHT REF A  A MUTE  X BACK")

    def draw_help(self):
        L = self.lcd
        L.erase(0, 15, LCD_W, LCD_H - 15)
        if PAGES[self.page] == "PLAY":
            title, rows = "PLAY PAGE", [("UP (HOLD)", "CUT THE LOWS"), ("DOWN (HOLD)", "CUT THE HIGHS"),
                                         ("LEFT / RIGHT", "PLAY THE EFFECT"), ("LET GO", "BACK TO THE PRESET"),
                                         ("A", "CHOOSE THE EFFECT"), ("X", "TUNER"),
                                         ("B + ARROW / X", "MIDI LEARN (PEDAL)"), ("B + A", "MIDI LEARN (JOYSTICK)"),
                                         ("TUNER L / R", "REF A 430-450 HZ"), ("TUNER A", "MUTE ON / OFF"),
                                         ("L1 / R1", "PAGE"), ("L2 / R2", "PRESET"), ("TAP SELECT", "FREEZE")]
        elif self.last_input == "pad":
            title, rows = "CONTROLS", [("UP / DOWN", "SELECT"), ("LEFT / RIGHT", "CHANGE VALUE"), ("HOLD Y", "FINE ADJUST"),
                                        ("TAP Y", "TAP TEMPO"), ("X", "ON / BYPASS"), ("TAP SELECT", "FREEZE"),
                                        ("A", "STEP A SETTING"), ("B", "MIDI LEARN"), ("L1 / R1", "PAGE"),
                                        ("L2 / R2", "PRESET"), ("START", "SAVE AS"), ("SELECT+START", "QUIT"),
                                        ("VOLUME", "OUTPUT VOLUME")]
        else:
            title, rows = "KEYBOARD", [("UP / DOWN", "SELECT"), ("LEFT / RIGHT", "VALUE (SHIFT FINE)"), ("T", "TAP TEMPO"),
                                        ("SPACE", "ON / BYPASS"), ("F", "FREEZE"), ("Z / ENTER", "STEP A SETTING"),
                                        ("X / ESC", "MIDI LEARN"), ("[ ]", "PAGE"), (", .", "PRESET"),
                                        ("CTRL+S / Q", "SAVE AS / QUIT")]
        L.text(2, 18, title)
        L.rtext(254, 18, "RELEASE TO CLOSE")
        L.hline(0, 28, LCD_W, dotted=True)
        for i, (k, v) in enumerate(rows):
            y = 32 + i * 11
            L.text(4, y, k)
            L.text(100, y, v)

    def draw(self):
        self.lcd.clear()
        self.draw_header()
        {"PLAY": self.draw_play, "FX": self.draw_chain, "CMP": self.draw_cmp, "AMP": self.draw_amp, "EQ": self.draw_eq, "FLT": self.draw_flt, "TAPE": self.draw_tape, "MOD": self.draw_mod, "DLY": self.draw_dly,
         "REV": self.draw_rev, "I/O": self.draw_io, "SET": self.draw_set}[PAGES[self.page]]()
        if self.dialog is not None:
            self.draw_dialog()
        self.draw_overlays()
        self.present()

    def toggle_freeze(self):
        self.p["freeze"] = 0 if self.p["freeze"] else 1
        self.show_toast("FREEZE" if self.p["freeze"] else "FREEZE OFF", 1.0)

    def frozen_tag(self, xr, y):
        L = self.lcd
        w = L.width("FROZEN") + 6
        L.erase(xr - w - 1, y - 1, w + 2, 13)
        L.bar(xr - w, y, w, 11)
        L.text(xr - w + 3, y + 2, "FROZEN", inv=True)

    def draw_comp_graph(self, x, y, w, h):
        L = self.lcd
        p = self.p
        t = int(p["cmp_type"])
        if not t:
            self.off_box(x, y, w, h, "COMP")
            return
        L.frame(x, y, w, h)
        L.text(x + 4, y + 3, CMP_TYPES[t].upper(), scale=2)
        gr = self.engine.s.get("gr", 0.0)
        gx0, gx1, top, bot = x + 6, x + 150, y + 21, y + h - 4
        if t == 4:                              # swell: the volume rising after each new note
            sw = p["cmp_swell"]
            L.rtext(x + w - 4, y + 3, f"SWELL {f_time(sw).upper()}")
            L.rtext(x + w - 4, y + 12, f"THRESHOLD {p['cmp_thr']:.0f} DB")
            span = max(sw * 1.6, 0.2)
            n = gx1 - gx0
            tt = np.arange(n) / n * span
            ys = np.minimum(1, tt / sw) ** 2
            L.hline(gx0, bot, n, dotted=True)
            self.curve(gx0, bot - ys * (bot - top))
            L.text(gx0, top, "VOLUME")
        else:
            thr, ratio = p["cmp_thr"], (100.0 if t == 3 else p["cmp_ratio"])
            knee = 12.0 if t == 2 else 1.0 if t == 3 else 6.0
            L.rtext(x + w - 4, y + 3, f"{thr:.0f} DB  " + ("LIMIT" if t == 3 else f_ratio(ratio).upper()))
            L.rtext(x + w - 4, y + 12, f"MAKEUP +{p['cmp_makeup']:.0f} DB")
            # static curve: input -60..0 dB left to right, output bottom to top (before makeup)
            n = gx1 - gx0
            xin = np.linspace(-60, 0, n)
            over = xin - thr
            slope = 1 / ratio - 1
            red = np.where(over <= -knee / 2, 0, np.where(over < knee / 2, slope * (over + knee / 2) ** 2 / (2 * knee), slope * over))
            yout = xin + red
            L.hline(gx0, bot, n, dotted=True)
            L.vline(gx0, top, bot - top, dotted=True)
            tx = gx0 + int((thr + 60) / 60 * n)
            L.vline(tx, top, bot - top, dotted=True)
            self.curve(gx0, bot - (yout + 60) / 60 * (bot - top))
            L.text(gx0 + 3, top, "OUT")
            L.rtext(gx1, bot - 8, "IN")
        # live gain reduction meter
        mx = x + 168
        L.text(mx, y + 26, "GR" if t != 4 else "VOL")
        db = clamp(-gr, 0, 24)
        mw = w - (mx - x) - 28
        n = int((24 - db if t == 4 else db) / 24 * (mw // 3))      # swell: the bar is the volume
        for k in range(mw // 3):
            bx = mx + 22 + k * 3
            if k < n:
                L.fill(bx, y + 25, 2, 9)
            else:
                L.fill(bx, y + 29, 2, 1)
        L.text(mx, y + 40, f"-{db:.1f} DB")
        L.text(mx, y + 50, f"MIX {p['cmp_mix'] * 100:.0f}%")

    def draw_amp_graph(self, x, y, w, h):
        L = self.lcd
        p = self.p
        t = int(p["amp_type"])
        if not t:
            self.off_box(x, y, w, h, "AMP")
            return
        L.frame(x, y, w, h)
        amt = p["amp_gain"]
        L.text(x + 4, y + 3, AMP_TYPES[t].upper(), scale=2)
        L.rtext(x + w - 4, y + 3, f"CAB {CAB_TYPES[int(p['amp_cab'])].upper()}")
        gtxt = f"{(amt - 0.5) * 36:+.0f} DB" if t == AMP_NEURAL else f"{amt * 100:.0f}%"
        L.rtext(x + w - 4, y + 12, f"{P_AMP_GAIN.lab(p).upper()} {gtxt}")
        gx0, gx1, top, bot = x + 6, x + 76, y + 22, y + h - 4
        if t == AMP_NEURAL:
            # left: what is loaded and what it costs
            nx, name = self.nx, p["amp_model"]
            i = nx.info if nx.name == name else {}
            lines = []
            if not name:
                lines = ["NO MODEL", "ADD FILES TO", "MODELS/"]
            elif nx.state == "ok" and i:
                live = self.engine.s.get("nx_load", 0.0) * 100
                lines = [i.get("kind", ""), i.get("size", ""), f"CPU {live:.0f}%" if live > 0 else f"CPU {float(i.get('cost', 0)):.0f}%"]
            else:
                lines = [nx.status(name) or nx.label(name).upper()]
                if i.get("size"):
                    lines.append(i["size"])
                if i.get("cost"):
                    lines.append(f"CPU {float(i['cost']):.0f}%")
            for k, ln in enumerate(lines[:4]):
                L.text(gx0, top + 1 + k * 9, L.fit(ln.upper(), gx1 - gx0 + 10))
        else:
            self.draw_amp_curve(gx0, gx1, top, bot, t, amt)
        # right: tone stack + cabinet response, 40 Hz .. 12 kHz, -24 .. +12 dB
        ex0, ex1 = x + 92, x + w - 6
        n = ex1 - ex0
        f = 40 * (12000 / 40) ** (np.arange(n) / (n - 1))
        resp = (_bq("ls", 150, .7, (p["amp_bass"] - .5) * 24, f) + _bq("peak", 750, .7, (p["amp_mid"] - .5) * 24, f)
                + _bq("hs", 3200, .7, (p["amp_treble"] - .5) * 24, f))
        for kind, fc, q, db in CAB_FILTERS[int(p["amp_cab"])]:
            resp = resp + _bq(kind, fc, q, db, f)
        if int(p["amp_cab"]) == CAB_IR and self.ir.resp is not None and self.ir.name == p["amp_ir"]:
            resp = resp + np.interp(np.arange(n) / max(1, n - 1), np.arange(256) / 255, self.ir.resp)
        zero = top + int((bot - top) * 12 / 36)
        L.hline(ex0, zero, n, dotted=True)
        for fm in (100, 1000, 10000):
            L.vline(ex0 + int(math.log(fm / 40) / math.log(300) * (n - 1)), bot - 2, 3)
        self.curve(ex0, zero - np.clip(resp, -24, 12) / 36 * (bot - top))
        L.text(ex0, top, "EQ + CAB")

    def draw_amp_curve(self, gx0, gx1, top, bot, t, amt):
        """Left half of the AMP graph: the built-in amp's transfer curve."""
        L = self.lcd
        mid_x, mid_y = (gx0 + gx1) // 2, (top + bot) // 2
        L.hline(gx0, mid_y, gx1 - gx0, dotted=True)
        L.vline(mid_x, top, bot - top, dotted=True)
        xs = np.linspace(-1, 1, gx1 - gx0)
        if t == 5:
            levels = 2 ** max(1.0, min(6.0, 15 - amt * 11 - 9))
            ys = np.round(xs * levels) / levels
        elif t == 4:
            g = 1 + 80 * amt * amt
            ys = 0.85 * np.clip(xs * g, -1, 1) + 0.15 * np.tanh(xs * g * 0.5)
        else:
            g = {1: 1 + 7 * amt * amt, 2: 1 + 40 * amt * amt, 3: 2 + 150 * amt * amt}[t]
            b = {1: 0.05, 2: 0.15, 3: 0.2}[t]
            ys = np.tanh(xs * g + b) - np.tanh(b)
            if t == 2:
                ys = np.tanh(1.8 * ys)
            elif t == 3:
                ys = np.tanh(3 * ys)
        ys = ys / max(1e-6, np.abs(ys).max())
        self.curve(gx0, mid_y - ys * (bot - top) / 2)

    def track_glitch(self):
        s = self.engine.s
        c = int(s.get("glitch_count", 0))
        if c != self.glitch_seen:
            if int(self.p["mod_type"]) == 8 and int(s.get("glitch_ev", 0)):
                self.glitch_hist = (self.glitch_hist + [int(s["glitch_ev"])])[-14:]
            self.glitch_seen = c

    def draw_cmp(self):
        self.fx_page(self.draw_comp_graph)

    def draw_amp(self):
        self.fx_page(self.draw_amp_graph)

    def draw_eq(self):
        self.fx_page(self.draw_eq_graph)

    def draw_eq_graph(self, x, y, w, h):
        """EQ: its curve from 30 Hz to 16 kHz, -15 .. +15 dB."""
        L = self.lcd
        p = self.p
        if not int(p["eq_type"]):
            self.off_box(x, y, w, h, "EQ")
            return
        L.frame(x, y, w, h)
        ex0, ex1, top, bot = x + 6, x + w - 6, y + 14, y + h - 4
        n = ex1 - ex0
        f = 30 * (16000 / 30) ** (np.arange(n) / (n - 1))
        q = p["eq_q"]
        resp = (_bq("ls", p["eq_lowf"], .7, p["eq_low"], f) + _bq("peak", p["eq_lmidf"], q, p["eq_lmid"], f)
                + _bq("peak", p["eq_hmidf"], q, p["eq_hmid"], f) + _bq("hs", p["eq_highf"], .7, p["eq_high"], f))
        if p["eq_lcut"] > 20.5:
            resp = resp + _bq("hp", p["eq_lcut"], .707, 0, f)
        if p["eq_hcut"] < 19999:
            resp = resp + _bq("lp", p["eq_hcut"], .707, 0, f)
        mid = (top + bot) // 2
        L.hline(ex0, mid, n, dotted=True)
        for fm in (100, 1000, 10000):
            L.vline(ex0 + int(math.log(fm / 30) / math.log(16000 / 30) * (n - 1)), bot - 2, 3)
        self.curve(ex0, mid - np.clip(resp, -15, 15) / 30 * (bot - top))
        o = full_order(p)
        k = o.index(1)
        where = ("FIRST" if k == 0 else "AFTER " + BLOCKS[o[k - 1]][0])
        L.text(x + 4, y + 3, "EQ")
        L.rtext(x + w - 4, y + 3, where)

    # ---------- main loop
    def run(self):
        clock = pygame.time.Clock()
        fps = self.args.fps or (12 if ON_DEVICE else 30)
        fps_play = self.args.fps or (20 if ON_DEVICE else 30)
        last_draw = 0.0
        while self.running:
            n_held = len(self.held)
            self.handle_events()
            self.repeat_buttons()
            self.handle_midi()
            self.check_card()
            self.update_play()
            self.update_neural()
            self.push()
            self.engine.refresh()
            self.track_glitch()
            now = time.time()
            f = fps_play if PAGES[self.page] == "PLAY" else fps
            if self.dirty or n_held != len(self.held) or now - last_draw >= 1 / f:
                self.draw()
                self.dirty = False
                last_draw = now
            if not STARTED.is_set():
                STARTED.set()
                faulthandler.cancel_dump_traceback_later()
                print("startup: first frame drawn", flush=True)
            clock.tick(60)
        self.shutdown()

    def shutdown(self):
        self.save_presets()
        self.save_settings()
        try:
            pygame.display.quit()
        except Exception:
            pass
        sys.stdout.flush()
        os._exit(0)


JOY_BUTTONS = {0: "a", 1: "b", 2: "x", 3: "y", 4: "l1", 5: "r1", 6: "select", 7: "start", 9: "l2", 10: "r2"}
VOLUME_BUTTONS = {0: "vol_down", 1: "vol_up"}
STARTED = threading.Event()
AUDIO_BACKEND = "auto"          # auto: native ALSA threads on the Brick, SDL test sound elsewhere; "alsa" forces ALSA
ALSA_DEVICE = "default"
RAW_JOYSTICK = None


def load_device_profile(name):
    """Buttons of a known console, from devices/<name>.json. Returns the profile dict ({} if none)."""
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
    print(f"device: {name} ({DEVICE_NAME}), buttons from devices/{name}.json", flush=True)
    return prof


def match_joystick(names):
    """Pick a profile from the joystick name when the model file said nothing useful."""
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
    for k, v in VOLUME_BUTTONS.items():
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
    print(f"BrickAmbientFX {VERSION}{' ' + BETA if BETA else ''} ({EDITION}) starting: python {sys.version.split()[0]}, pygame {pygame.version.ver}, "
          f"numpy {np.__version__}, device={ON_DEVICE}", flush=True)
    load_config()
    ap = argparse.ArgumentParser(description="BrickAmbientFX")
    ap.add_argument("--scale", type=float, default=1.0, help="window scale on desktop, e.g. 0.8")
    ap.add_argument("--fps", type=int, default=0)
    ap.add_argument("--fullscreen", action="store_true")
    ap.add_argument("--debug-input", action="store_true", help="show button numbers as you press them")
    ap.add_argument("--size", type=int, nargs=2, default=None, help="window size, e.g. 640 480 (desktop tests)")
    args = ap.parse_args()
    faulthandler.enable()
    faulthandler.dump_traceback_later(30, exit=True)
    App(args).run()


if __name__ == "__main__":
    main()
