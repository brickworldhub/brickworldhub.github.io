#!/usr/bin/env python3
"""
BrickDust - a playable granular synth for the TrimUI Brick and the Anbernic RG40XXV (KNULLI).

Load a sample, set its ROOT note, and play it from a MIDI keyboard: each note gets its own cloud of
grains, in tune with the key, with its own envelope. Chords and progressions work. Grains come free
(grains per second) or locked to the tempo (1/4 ... 1/32) from MIDI clock or the internal tempo; MIDI Start
resets the grid. HOLD keeps a chord going as a drone. On PLAY the D-pad (or the RG40XXV stick) moves the
grains through the sample (X = position, Y = density) and A B X Y play a chord.
The app finds the console by itself (devices/*.json: screen and buttons); BDUST_DEVICE=brick|rg40xxv
forces one for desktop tests, --size W H sets the window size.

The audio path is native C (native/bdust.c, one real-time ALSA thread). This file is only the screen,
buttons, samples and MIDI. Same look and controls as the other BrickWorld apps.

  pip install pygame numpy
  python3 brickdust.py        # desktop test

Copyright (C) 2026 Alessandro Pietrosanti - BrickWorld (https://brickworldhub.com)
This program is free software: you can redistribute it and/or modify it under the terms of the
GNU General Public License version 3 (see LICENSE). It comes with ABSOLUTELY NO WARRANTY.
"""
import os, sys, time, json, glob, math, argparse, select, threading, faulthandler, struct, re, subprocess, shutil, wave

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
        for i, line in enumerate(["BrickDust can't start", ""] + [msg[j:j + 60] for j in range(0, len(msg), 60)]
                                 + ["", "Details in brickdust/log.txt. Closing in 10 s."]):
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

APP_NAME = "BRICKDUST"
VERSION = "0.4.1"
BETA = "BETA 5"                   # e.g. "BETA 1" for a test version, "" for a final release
SR = 48000
BLOCK = 128                     # native processing block: 2.7 ms
SCREEN_W, SCREEN_H = 1024, 768
SWAP_AB = False
ON_DEVICE = os.path.isdir("/userdata/roms")
HERE = os.path.dirname(os.path.abspath(__file__))
PORTS = os.path.dirname(HERE)   # sample paths are kept relative to this (the ports folder)
DEVICES_DIR = os.path.join(HERE, "devices")
MAX_SAMPLE_S = 120              # longer samples are cut to 2 minutes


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
    BDUST_DEVICE=<name> forces one (desktop tests). The joystick name is checked again once pygame is up.
    The Brick's model is "sun50iw10" (nothing to match): on a console it is found by exclusion."""
    forced = os.environ.get("BDUST_DEVICE", "").strip().lower()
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
PRESETS_FILE = os.path.join(HERE, "presets.json")
NSLOTS = 16
BRICK_OUT = "plughw:0,0"


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


# ----------------------------------------------------------------------------- parameters

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def note_name(n):
    n = int(round(n))
    return f"{NOTE_NAMES[n % 12]}{n // 12 - 1}"


def f_pct(v): return f"{v * 100:.0f}%"
def f_cents(v): return f"{v:+.0f} ct"
def f_time(v): return f"{v * 1000:.0f} ms" if v < 1 else f"{v:.2f} s"
def f_size(v):
    ms = 5 * 100 ** v
    return f"{ms:.0f} ms" if ms < 995 else f"{ms / 1000:.2f} s"
def f_dens(v): return f"{100 ** v:.1f}/s" if 100 ** v < 10 else f"{100 ** v:.0f}/s"
def f_semi(v): return "Off" if v <= 0.001 else f"+-{v:.1f} st"


class Param:
    def __init__(self, key, label, kind, lo=0.0, hi=1.0, step=0.01, fmt=f_pct, opts=None, scope="patch"):
        self.key, self.label, self.kind, self.lo, self.hi = key, label, kind, lo, hi
        self.step, self.fmt, self.opts, self.scope = step, fmt, opts, scope


OCTAVES = [("-2 oct", -24), ("-1 oct", -12), ("0", 0), ("+1 oct", 12), ("+2 oct", 24)]
SYNC_NAMES = ["Free", "1/4", "1/8", "1/8T", "1/16", "1/16T", "1/32"]
WINDOW_NAMES = ["Soft", "Flat", "Triangle", "Pluck"]
JUMP_RATES = ["1/16", "1/8", "1/4", "1/2", "1 bar", "2 bars", "4 bars", "0.1 s", "0.25 s", "0.5 s", "1 s", "2 s", "4 s"]
CHORDS = [("Major", [0, 4, 7, 12]), ("Minor", [0, 3, 7, 12]), ("Sus4", [0, 5, 7, 12]),
          ("Fifths", [0, 7, 12, 19]), ("Octaves", [-12, 0, 12, 24])]

# GRAIN page: where the grains come from and what they are like
P_SAMPLE = Param("sample", "Sample", "sample")
P_ROOT = Param("root", "Root note", "root", 0, 127, 1, note_name)
P_POS = Param("pos", "Position", "lin", 0, 1, 0.01)
P_SPRAY = Param("spray", "Spray", "lin", 0, 1, 0.01,
                lambda v: "Off" if v < 0.005 else f"{v ** 1.5 * 2000:.0f} ms")      # +- how far grains scatter
P_SIZE = Param("size", "Size", "lin", 0, 1.30103, 0.01, f_size)          # 5 ms .. 2 s
P_DENS = Param("dens", "Density", "lin", 0, 1, 0.01, f_dens)
P_GPITCH = Param("gpitch", "Pitch", "lin", -24, 12, 1, lambda v: "0 st" if abs(v) < 0.5 else f"{v:+.0f} st")
P_DMODE = Param("dmode", "Density by", "enum", opts=["Per second", "Overlap"])
P_SMOOTH = Param("smooth", "Smooth", "lin", 0, 1, 0.05)        # 0..100%: the share of grains in phase
P_SYNC = Param("sync", "Sync", "enum", opts=SYNC_NAMES)
P_PRAND = Param("prand", "Pitch rnd", "lin", 0, 12, 0.1, f_semi)
P_REV = Param("rev", "Reverse", "lin")
P_GATT = Param("gatt", "Grain attack", "lin")
P_GREL = Param("grel", "Grain release", "lin")
P_SPREAD = Param("spread", "Stereo", "lin")
P_DRIFT = Param("drift", "Drift", "lin")
P_JUMP = Param("jump", "Jump", "lin", 0, 1, 0.01, lambda v: "Off" if v <= 0.001 else f_pct(v))
P_JRATE = Param("jrate", "Jump rate", "enum", opts=JUMP_RATES)
GRAIN_PARAMS = [P_SAMPLE, P_ROOT, P_POS, P_SPRAY, P_SIZE, P_DENS, P_DMODE, P_SMOOTH, P_SYNC, P_JUMP, P_JRATE, P_PRAND, P_REV, P_GATT, P_GREL, P_DRIFT]

# VOICE page: each note's envelope and how the keyboard plays it
P_ATT = Param("att", "Attack", "time", 0.001, 8.0, 0.01, f_time)
P_DEC = Param("dec", "Decay", "time", 0.005, 8.0, 0.01, f_time)
P_SUS = Param("sus", "Sustain", "lin")
P_REL = Param("rel", "Release", "time", 0.005, 12.0, 0.01, f_time)
P_OCT = Param("oct", "Octave", "octave")
P_FINE = Param("fine", "Fine", "lin", -100, 100, 1, f_cents)
P_VLEVEL = Param("vlevel", "Vel > level", "lin")
P_VDENS = Param("vdens", "Vel > density", "lin")
P_WSPRAY = Param("wspray", "Wheel > spray", "lin")
P_LEVEL = Param("level", "Level", "lin", 0, 2, 0.02)
VOICE_PARAMS = [P_ATT, P_DEC, P_SUS, P_REL, P_OCT, P_FINE, P_SPREAD, P_VLEVEL, P_VDENS, P_WSPRAY, P_LEVEL]

LATENCY_NAMES = ["Low", "Mid", "Safe"]
LATENCY_FRAMES = [384, 768, 1536]          # output buffer: 8 / 16 / 32 ms
P_OUTPUT = Param("output", "Output", "output", scope="ui")
P_LATENCY = Param("latency", "Latency", "enum", opts=LATENCY_NAMES, scope="ui")
P_CLOCK = Param("clock", "Clock", "enum", opts=["MIDI / int", "Internal"], scope="ui")
P_BPM = Param("bpm", "Tempo", "lin", 40, 240, 1, lambda v: f"{v:.0f} BPM", scope="ui")
P_MIDICH = Param("midich", "MIDI channel", "enum", opts=["All"] + [str(i) for i in range(1, 17)], scope="ui")
P_TUNE = Param("tune", "Master tune", "lin", -50, 50, 1, f_cents, scope="ui")
P_BEND = Param("bendrange", "Bend range", "lin", 0, 12, 1, lambda v: f"{v:.0f} st", scope="ui")
P_CHORD = Param("chord", "Pad chord", "enum", opts=[c for c, _ in CHORDS], scope="ui")
P_RESTORE = Param("restore", "Restore", "action", scope="ui")

ENGINE_KEYS = ["pos", "spray", "size", "dens", "sync", "prand", "rev", "gatt", "spread", "drift", "root",
               "att", "dec", "sus", "rel", "oct", "fine", "vlevel", "vdens", "wspray", "level",
               "tune", "bend", "volume", "hold", "sustain", "wheel", "bpm", "clock", "jump", "jrate", "grel",
               "root_b", "root_c", "root_d", "vx", "vy", "scan", "stime",
               "l1shape", "l1rate", "l1sync", "l1depth", "l1tgt", "l2shape", "l2rate", "l2sync", "l2depth", "l2tgt",
               "ftype", "cut", "res", "fxon", "gmax", "live", "freeze", "lfb", "lmix", "lback", "dmode", "smooth", "gpitch", "mon", "vmute", "lgb", "lgc", "lgd"]
STATUS_KEYS = ["out_pk", "load", "underruns", "play_open", "rt", "voices", "grains", "bpm", "ext", "clock_run",
               "beat", "play_buffer", "play_period", "sample_len", "pos_eff",
               "lfo1", "lfo2", "vx_eff", "vy_eff", "cut_eff", "len_b", "len_c", "len_d", "fx_running",
               "live_in", "live_len", "live_fifo_ms"]
PATCH_KEYS = ["pos", "spray", "size", "dens", "sync", "prand", "rev", "gatt", "grel", "spread", "drift", "root",
              "att", "dec", "sus", "rel", "oct", "fine", "vlevel", "vdens", "wspray", "level", "jump", "jrate",
              "root_b", "root_c", "root_d", "vx", "vy", "scan", "stime",
              "l1shape", "l1rate", "l1sync", "l1depth", "l1tgt", "l2shape", "l2rate", "l2sync", "l2depth", "l2tgt",
              "ftype", "cut", "res", "dmode", "smooth", "gpitch", "lgb", "lgc", "lgd"]

INIT_PATCH = dict(name="INIT", sample="brickdust/samples/factory/dust_pad_C3.wav", root=48, pos=0.5, spray=0.1,
                  size=0.6, dens=0.55, sync=0, prand=0.0, rev=0.0, gatt=0.5, grel=0.5, spread=0.5, drift=0.0, att=0.08,
                  dec=0.4, sus=1.0, rel=0.8, oct=0, fine=0, vlevel=0.5, vdens=0.0, wspray=0.5, level=0.8,
                  jump=0.0, jrate=2, dmode=0, smooth=0, gpitch=0,
                  sample_b="", root_b=60, sample_c="", root_c=60, sample_d="", root_d=60, vx=0.0, vy=0.0, stick=0,
                  scan=0, stime=9, l1shape=0, l1rate=0.5, l1sync=0, l1depth=0.0, l1tgt=0,
                  l2shape=6, l2rate=0.2, l2sync=0, l2depth=0.0, l2tgt=0, ftype=0, cut=20000.0, res=0.2,
                  rev_type=0, rev_decay=0.7, rev_pre=0.03, rev_damp=0.45, rev_locut=120.0, rev_mod=0.4, rev_color=0.8,
                  rev_mix=0.35, rev_shift=12, gl_on=0, gl_rate=4.0, gl_sync=11, gl_chance=0.5, gl_int=0.5, gl_mix=0.6,
                  gl_trig=0, gl_events=-1, lgb=1.0, lgc=1.0, lgd=1.0,
                  eq_on=0, eq_lcut=20.0, eq_low=0.0, eq_lmid=0.0, eq_lmidf=800.0, eq_high=0.0, eq_hcut=20000.0,
                  mod_type=0, mod_rate=0.5, mod_sync=0, mod_depth=0.5, mod_color=0.5, mod_mix=0.5,
                  dly_type=0, dly_time=0.48, dly_sync=0, dly_fb=0.4, dly_mix=0.3, dly_mode=1)


WIN_FADES = {0: (0.5, 0.5), 1: (0.25, 0.25), 2: (0.5, 0.5), 3: (0.02, 0.98)}   # beta 1-2 Window -> fades


def win_to_fades(d):
    """Sounds saved by beta 1-2 had a Window (Soft / Flat / Triangle / Pluck): turn it into grain attack / release."""
    if "win" in d and "gatt" not in d:
        a, r = WIN_FADES.get(int(d["win"]), (0.5, 0.5))
        return {"gatt": a, "grel": r}
    return {}


def load_factory():
    """Factory sounds from presets.json; empty slots get INIT."""
    out = []
    try:
        with open(PRESETS_FILE) as f:
            for d in json.load(f).get("patches", []):
                p = dict(INIT_PATCH)
                p.update({k: d[k] for k in d if k in INIT_PATCH})
                p.update(win_to_fades(d))
                out.append(p)
    except Exception as e:
        print("presets.json not read:", e, flush=True)
    return out[:16]                                   # presets 0-15 are the factory ones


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


# ----------------------------------------------------------------------------- samples

def resample_linear(x, src, dst):
    n_out = max(1, int(len(x) * dst / src))
    t = np.arange(n_out) * (src / dst)
    return np.interp(t, np.arange(len(x)), x).astype(np.float32)


def load_wav(path):
    """PCM 8/16/24/32-bit and float WAV -> (left, right) float32 at SR (mono files: the same array twice).
    Returns (L, R, cut) where cut is True if the file was longer than MAX_SAMPLE_S."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("not a WAV file")
    pos, fmt, raw = 12, None, None
    while pos + 8 <= len(data):
        cid = data[pos:pos + 4]
        size = struct.unpack("<I", data[pos + 4:pos + 8])[0]
        body = data[pos + 8:pos + 8 + size]
        if cid == b"fmt ":
            tag, ch, rate, _, _, bits = struct.unpack("<HHIIHH", body[:16])
            if tag == 0xFFFE and len(body) >= 26:
                tag = struct.unpack("<H", body[24:26])[0]
            fmt = (tag, ch, rate, bits)
        elif cid == b"data":
            raw = body
        pos += 8 + size + (size & 1)
    if fmt is None or raw is None:
        raise ValueError("missing fmt or data chunk")
    tag, ch, rate, bits = fmt
    width = bits // 8
    n = len(raw) // (width * ch)
    cut = n > MAX_SAMPLE_S * rate
    n = min(n, MAX_SAMPLE_S * rate)
    raw = raw[:n * width * ch]
    if tag == 1:
        if bits == 8:
            x = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128.0) / 128.0
        elif bits == 16:
            x = np.frombuffer(raw, "<i2").astype(np.float32) / 32768.0
        elif bits == 24:
            b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
            v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
            v = np.where(v & 0x800000, v - 0x1000000, v)
            x = v.astype(np.float32) / 8388608.0
        elif bits == 32:
            x = (np.frombuffer(raw, "<i4").astype(np.float64) / 2147483648.0).astype(np.float32)
        else:
            raise ValueError(f"unsupported bit depth {bits}")
    elif tag == 3:
        x = np.frombuffer(raw, "<f4" if bits == 32 else "<f8").astype(np.float32)
    else:
        raise ValueError(f"unsupported WAV format {tag}")
    x = x.reshape(-1, ch)
    L = x[:, 0]
    R = x[:, 1] if ch > 1 else L
    if rate != SR:
        L = resample_linear(L, rate, SR)
        R = resample_linear(R, rate, SR) if ch > 1 else L
    if len(L) < 256:
        raise ValueError("sample too short")
    return np.ascontiguousarray(L, np.float32), np.ascontiguousarray(R, np.float32), cut


def root_from_name(path):
    """A note in the file name, e.g. pad_C3.wav or 'Choir A#2' -> MIDI note; None if there is none."""
    base = os.path.splitext(os.path.basename(path))[0]
    m = re.findall(r"(?:^|[^A-Za-z])([A-Ga-g])([#b]?)(-?\d)(?![\d])", base)
    if not m:
        return None
    letter, acc, octv = m[-1]
    n = NOTE_NAMES.index(letter.upper()) + (1 if acc == "#" else -1 if acc == "b" else 0)
    return int(clamp((int(octv) + 1) * 12 + n, 0, 127))


def detect_root(x):
    """Pitch of a sample (YIN on up to 1 s from its loudest part) -> nearest MIDI note, or None."""
    x = np.asarray(x, np.float64)
    if len(x) < 4096:
        return None
    hop = 2048
    e = np.array([np.mean(x[i:i + hop] ** 2) for i in range(0, len(x) - hop, hop)])
    c = int(np.argmax(e)) * hop
    seg = x[max(0, c - 12000):c + 36000]
    seg = seg - seg.mean()
    W, tmin, tmax = 2048, int(SR / 1500), int(SR / 40)
    if len(seg) < W + tmax + 1:
        return None
    votes = []
    for s in range(0, len(seg) - W - tmax, 4096):
        a = seg[s:s + W]
        d = np.array([np.sum((a - seg[s + t:s + t + W]) ** 2) for t in range(1, tmax)])
        cm = d * np.arange(1, tmax) / np.maximum(np.cumsum(d), 1e-12)
        cand = np.flatnonzero(cm[tmin:] < 0.15)
        if not len(cand):
            continue
        t = tmin + cand[0]
        while t + 1 < len(cm) and cm[t + 1] < cm[t]:
            t += 1
        votes.append(69 + 12 * math.log2(SR / (t + 1) / 440.0))
    if not votes:
        return None
    return int(round(float(np.median(votes))))


def list_samples():
    """WAV files the browser shows: BrickDust's own samples, then BrickSampler's (recordings included)."""
    out = []
    for folder, tag in (("brickdust/samples", "DUST"), ("bricksampler/samples", "SAMPLER")):
        base = os.path.join(PORTS, folder)
        if not os.path.isdir(base):
            continue
        found = []
        for root, _, files in os.walk(base):
            for f in files:
                if f.lower().endswith(".wav") and not f.startswith("."):
                    full = os.path.join(root, f)
                    found.append(os.path.relpath(full, PORTS))
        for rel in sorted(found, key=str.lower):
            sub = os.path.relpath(os.path.join(PORTS, rel), base)
            out.append((f"{tag}/{os.path.splitext(sub)[0]}", rel))
    return out


# ----------------------------------------------------------------------------- native engine

def load_lib():
    import ctypes as C
    import platform
    m = platform.machine().lower()
    name = {"aarch64": "libbdust_aarch64.so", "arm64": "libbdust_aarch64.so", "x86_64": "libbdust_x86_64.so",
            "amd64": "libbdust_x86_64.so"}.get(m)
    if not name or not sys.platform.startswith("linux"):
        _fatal(f"no native engine for {sys.platform}/{m} (BrickDust needs Linux: the Brick or a Linux PC)")
    lib = C.CDLL(os.path.join(HERE, "native", name))
    vp, ci, cs = C.c_void_p, C.c_int, C.c_char_p
    lib.eng_create.restype, lib.eng_create.argtypes = vp, [ci, ci]
    for fn, args in (("eng_set_params", [vp, vp]), ("eng_process", [vp, vp, vp, ci]), ("eng_set_buffer", [vp, ci]),
                     ("eng_note_on", [vp, ci, ci]), ("eng_note_off", [vp, ci]), ("eng_all_off", [vp]),
                     ("eng_release_latched", [vp]), ("eng_midi_rt", [vp, ci]),
                     ("eng_set_sample", [vp, vp, vp, ci]), ("eng_set_output", [vp, cs]),
                     ("eng_set_layer", [vp, ci, vp, vp, ci]), ("eng_set_fx", [vp, vp, vp]), ("eng_set_fx2", [vp, vp]),
                     ("eng_preview", [vp, vp, ci]), ("eng_live_push", [vp, vp, ci]), ("eng_live_voice", [vp, ci])):
        f = getattr(lib, fn)
        f.restype, f.argtypes = None, args
    for fn, args in (("eng_status", [vp, vp, ci]), ("eng_grains", [vp, vp, ci]), ("eng_voices", [vp, vp]),
                     ("eng_start", [vp, cs, ci]), ("eng_pause", [vp, ci]), ("eng_preview_pos", [vp]),
                     ("eng_live_view", [vp, vp, ci])):
        f = getattr(lib, fn)
        f.restype, f.argtypes = ci, args
    for fn in ("eng_device", "eng_error"):
        getattr(lib, fn).restype, getattr(lib, fn).argtypes = cs, [vp]
    print(f"dsp: native {name} (version {lib.bdust_version()})", flush=True)
    return lib


class Engine:
    def __init__(self, lib):
        self.lib = lib
        self.h = lib.eng_create(SR, BLOCK)
        self.pbuf = np.zeros(len(ENGINE_KEYS), np.float32)
        self.sent = None
        self.st = np.zeros(len(STATUS_KEYS), np.float32)
        self.s = dict.fromkeys(STATUS_KEYS, 0.0)
        self.gbuf = np.zeros(512, np.float32)
        self.vbuf = np.zeros(24, np.float32)
        self.threaded = False
        self.lock = threading.Lock()            # params are pushed from the UI and the MIDI thread

    def push(self, values):
        t = tuple(float(values[k]) for k in ENGINE_KEYS)
        with self.lock:
            if t != self.sent:
                self.pbuf[:] = t
                self.lib.eng_set_params(self.h, self.pbuf.ctypes.data)
                self.sent = t

    def note_on(self, n, vel=100):
        self.lib.eng_note_on(self.h, int(clamp(n, 0, 127)), int(vel))

    def note_off(self, n):
        self.lib.eng_note_off(self.h, int(clamp(n, 0, 127)))

    def set_sample(self, L, R):
        self.set_layer(0, L, R)

    def set_layer(self, layer, L, R):
        """Layer 0-3 (A-D); L None empties it. A mono file (R is L) uses half the work in the engine."""
        if L is None:
            self.lib.eng_set_layer(self.h, layer, None, None, 0)
        else:
            self.lib.eng_set_layer(self.h, layer, L.ctypes.data, None if R is L else R.ctypes.data, len(L))

    def live_push(self, x):
        """LIVE: input frames (mono 1-D or N x 2) from the capture thread into the engine."""
        if x.ndim == 1:
            x = np.repeat(x, 2)
        buf = np.ascontiguousarray(x, np.float32).reshape(-1)
        self.lib.eng_live_push(self.h, buf.ctypes.data, len(buf) // 2)

    def live_view(self, cols):
        buf = np.zeros(cols, np.float32)
        self.lib.eng_live_view(self.h, buf.ctypes.data, cols)
        return buf

    def preview(self, x):
        if x is None or not len(x):
            self.lib.eng_preview(self.h, None, 0)
        else:
            x = np.ascontiguousarray(x, np.float32)
            self.lib.eng_preview(self.h, x.ctypes.data, len(x))

    def refresh(self):
        self.lib.eng_status(self.h, self.st.ctypes.data, len(self.st))
        self.s = dict(zip(STATUS_KEYS, self.st.tolist()))
        return self.s

    def grains(self):
        n = self.lib.eng_grains(self.h, self.gbuf.ctypes.data, 128)
        return self.gbuf[:4 * n].reshape(-1, 4)

    def voices(self):
        self.lib.eng_voices(self.h, self.vbuf.ctypes.data)
        return self.vbuf.reshape(-1, 3)

    @staticmethod
    def dev_list(dev):
        """The chosen output first, the Brick as the fallback (e.g. when the USB card is unplugged)."""
        devs = [dev] if dev else []
        if BRICK_OUT not in devs:
            devs.append(BRICK_OUT)
        if ALSA_DEVICE not in ("default", "auto") and ALSA_DEVICE not in devs:
            devs.insert(0, ALSA_DEVICE)
        return "\n".join(devs)

    def start_alsa(self, dev, frames):
        ok = self.lib.eng_start(self.h, self.dev_list(dev).encode(), frames)
        self.threaded = bool(ok)
        return ok

    def set_output(self, dev):
        if self.threaded:
            self.lib.eng_set_output(self.h, self.dev_list(dev).encode())

    def text(self, fn):
        return getattr(self.lib, fn)(self.h).decode(errors="replace")


# ----------------------------------------------------------------------------- effects: BrickAmbientFX's engine
# The reverb and the glitch are BrickAmbientFX's own (native/bafx.c, the same code): its engine runs inside
# BrickDust's audio thread on the grains, with every other block switched off.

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
MOD_GLITCH = 8
GLITCH_NAMES = ["", "REPEAT", "REVERSE", "OCTAVE", "STOP", "DROP",
                "SHUFFLE", "RATCHET UP", "RATCHET DOWN", "PACKET LOSS", "CRUSH", "COMB",
                "MOSAIC", "GRAIN SCATTER", "BIT FLIP", "FFT FREEZE", "FFT BLUR"]
GLITCH_HELP = ["", "REPEATS THE SLICE BEFORE (STUTTER)", "PLAYS IT BACKWARDS", "ONE OCTAVE UP", "SLOWS DOWN TO A STOP",
               "SILENCE", "AN OLDER SLICE, UP TO 2.7 S BACK", "REPEATS GETTING FASTER", "REPEATS GETTING SLOWER",
               "BITS GO MISSING, LIKE A BAD STREAM", "LOWER RATE AND BITS, JUMPING", "METALLIC RING ON A NOTE",
               "TINY LOOPS, SPREAD LEFT AND RIGHT", "SHORT GRAINS, THE PITCH WANDERS", "LOW BITS GO BAD, DIGITAL GRIT",
               "HOLDS THE SOUND AS A SHIMMERING PAD", "SMEARS THE SOUND INTO A WASH"]
NUM_GLITCH = len(GLITCH_NAMES) - 1
GL_ALL = (1 << NUM_GLITCH) - 1
EV_COLS = 5
# note values: (label, length in quarter notes), as in BrickAmbientFX
NOTE_SYNC = [("Off", 0), ("1/1", 4), ("1/2", 2), ("1/2.", 3), ("1/2T", 4 / 3), ("1/4", 1), ("1/4.", 1.5),
             ("1/4T", 2 / 3), ("1/8", 0.5), ("1/8.", 0.75), ("1/8T", 1 / 3), ("1/16", 0.25), ("1/16.", 0.375),
             ("1/16T", 1 / 6), ("1/32", 0.125)]
GL_RATE_LO, GL_RATE_HI = SR / 65472.0, 40.0


def glitch_mask(p):
    m = int(p.get("gl_events", -1))
    return GL_ALL if m < 0 else m & GL_ALL


def glitch_rate_hz(p, bpm):
    s = int(p["gl_sync"])
    hz = float(p["gl_rate"]) if s <= 0 or s >= len(NOTE_SYNC) else bpm / 60.0 / NOTE_SYNC[s][1]
    return clamp(hz, GL_RATE_LO, GL_RATE_HI)


class FxEngine:
    """BrickAmbientFX's engine (libbafx), used only for its REVERB and the glitch (its MOD block)."""

    def __init__(self, engine):
        import ctypes as C
        import platform
        m = platform.machine().lower()
        name = "libbafx_aarch64.so" if m in ("aarch64", "arm64") else "libbafx_x86_64.so"
        self.ok = False
        self.sent = None
        self.pbuf = np.zeros(len(BAFX_KEYS), np.float32)
        try:
            lib = C.CDLL(os.path.join(HERE, "native", name))
            vp, ci = C.c_void_p, C.c_int
            lib.eng_create.restype, lib.eng_create.argtypes = vp, [ci, ci]
            lib.eng_set_params.restype, lib.eng_set_params.argtypes = None, [vp, vp]
            lib.eng_status.restype, lib.eng_status.argtypes = ci, [vp, vp, ci]
            self.lib = lib
            self.h = lib.eng_create(SR, BLOCK)
            self.h2 = lib.eng_create(SR, BLOCK)          # a second one, first in the chain: EQ, MOD, DELAY
            self.pbuf2 = np.zeros(len(BAFX_KEYS), np.float32)
            self.sent2 = None
            fn = C.cast(lib.eng_process, C.c_void_p).value
            engine.lib.eng_set_fx(engine.h, fn, self.h)
            engine.lib.eng_set_fx2(engine.h, self.h2)
            self.ok = True
            print(f"fx: BrickAmbientFX engine {name} (version {lib.bafx_version()}) for reverb and glitch", flush=True)
        except Exception as e:
            print("fx: effects engine not loaded:", e, flush=True)

    def push(self, p, bpm):
        if not self.ok:
            return
        v = dict(BAFX_BASE)
        for k in ("rev_type", "rev_decay", "rev_pre", "rev_damp", "rev_locut", "rev_mod", "rev_color", "rev_mix",
                  "rev_shift", "gl_trig"):
            v[k] = p[k]
        if p["gl_on"]:
            v.update(mod_type=MOD_GLITCH, mod_rate=glitch_rate_hz(p, bpm), mod_depth=p["gl_chance"],
                     mod_color=p["gl_int"], mod_mix=p["gl_mix"], gl_events=glitch_mask(p))
        t = tuple(float(v[k]) for k in BAFX_KEYS)
        if t != self.sent:
            self.pbuf[:] = t
            self.lib.eng_set_params(self.h, self.pbuf.ctypes.data)
            self.sent = t
        # the second chain: EQ -> MOD -> DELAY (the delay and the mod can follow the tempo)
        v = dict(BAFX_BASE)
        if p["eq_on"]:
            v.update(eq_type=1, eq_lcut=p["eq_lcut"], eq_low=p["eq_low"], eq_lmid=p["eq_lmid"], eq_lmidf=p["eq_lmidf"],
                     eq_high=p["eq_high"], eq_hcut=p["eq_hcut"])
        if p["mod_type"]:
            ms = NOTE_SYNC[int(p["mod_sync"])][1]
            rate = (bpm / 60.0) / ms if ms else p["mod_rate"]
            v.update(mod_type=int(p["mod_type"]), mod_rate=rate, mod_depth=p["mod_depth"], mod_color=p["mod_color"],
                     mod_mix=p["mod_mix"])
        if p["dly_type"]:
            ds = NOTE_SYNC[int(p["dly_sync"])][1]
            tm = min(4.0, 60.0 / bpm * ds) if ds else p["dly_time"]
            v.update(dly_type=int(p["dly_type"]), dly_time=tm, dly_fb=p["dly_fb"], dly_mix=p["dly_mix"],
                     dly_mode=int(p["dly_mode"]))
        t = tuple(float(v[k]) for k in BAFX_KEYS)
        if t != self.sent2:
            self.pbuf2[:] = t
            self.lib.eng_set_params(self.h2, self.pbuf2.ctypes.data)
            self.sent2 = t

    def status(self):
        """(glitch event playing now, 0 = none)"""
        if not self.ok:
            return 0
        buf = np.zeros(64, np.float32)
        n = self.lib.eng_status(self.h, buf.ctypes.data, 64)
        return int(buf[32]) if n > 32 else 0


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


# ----------------------------------------------------------------------------- MIDI in

class Midi:
    """Raw ALSA MIDI devices (/dev/snd/midiC*D*). Notes and clock go straight to the engine from this
    thread (no wait for the screen). Channel filter from SET > MIDI channel. Rescans every 2 s."""

    def __init__(self, app):
        self.app = app
        self.devices = []
        self.activity = 0.0
        self.clock_t = 0.0
        self.bend = 0.0                 # -1 .. +1
        self.wheel = 0.0                # mod wheel 0..1
        self.touch = 0.0                # channel aftertouch 0..1
        threading.Thread(target=self._run, daemon=True).start()

    def _feed(self, st, data):
        for b in data:
            if b >= 0xF8:                            # real time: clock, start, continue, stop
                if b in (0xF8, 0xFA, 0xFB, 0xFC):
                    self.app.engine.lib.eng_midi_rt(self.app.engine.h, b)
                    self.clock_t = time.time()
                    if b == 0xFA:
                        self.app.clock_started()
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
                st["data"] = []              # running status: keep the status byte
                ch = self.app.ui["midich"]
                if ch and (st["status"] & 0x0F) != ch - 1:
                    continue
                self.activity = time.time()
                if hi == 0x90 and d[1] > 0:
                    self.app.midi_note(d[0], True, d[1])
                elif hi == 0x80 or (hi == 0x90 and d[1] == 0):
                    self.app.midi_note(d[0], False)
                elif hi == 0xE0:
                    self.bend = ((d[1] << 7 | d[0]) - 8192) / 8192.0
                elif hi == 0xD0:
                    self.touch = d[0] / 127.0
                elif hi == 0xC0:
                    self.app.pending_pc = d[0]
                elif hi == 0xB0:
                    cc = d[0]
                    if cc in (120, 123):
                        self.app.midi_all_off()
                    elif self.app.learn and cc not in (1, 64):
                        self.app.learned = cc
                    elif str(cc) in self.app.ui["ccmap"]:
                        self.app.cc_in[self.app.ui["ccmap"][str(cc)]] = d[1]
                    elif cc == 1:
                        self.wheel = d[1] / 127.0
                    elif cc == 64:
                        self.app.set_sustain(d[1] >= 64)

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




# ----------------------------------------------------------------------------- recording (from BrickSampler 2.1)
# Same recorder as BrickSampler: the Brick's internal mic (only while recording, with the output paused when it
# plays on the console) or any USB card that can record (stays open: live meter, sound keeps playing).
# BrickDust adds a Stereo channel for USB sources and always saves 48 kHz 24-bit WAV.

ASOUND_CARDS = "/proc/asound/cards"
REC_CHANNELS = ["1", "2", "1+2", "Stereo"]
REC_DIR_REL = "brickdust/samples/recordings"
NAME_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
NAME_MAX = 20
KB_ROWS = [list("ABCDEFGHIJKLM"), list("NOPQRSTUVWXYZ"), list("0123456789-_")]
CAPTURE_FORMATS = {"S16_LE": 2, "S24_3LE": 3, "S24_LE": 4, "S32_LE": 4}
ALSA_CAPTURE = "default"


def clean_name(s):
    """Names for takes: A-Z, 0-9, - and _, at most NAME_MAX characters."""
    return "".join(c for c in str(s).upper().replace(" ", "_") if c in NAME_CHARS)[:NAME_MAX]


def use_alsa_tools():
    return ON_DEVICE or AUDIO_BACKEND == "alsa"


def internal_mic_available():
    """True if the console's own sound chip (card 0) can record: the Brick yes, the RG40XXV no."""
    if not ON_DEVICE:
        return DEVICE != "rg40xxv"            # desktop tests behave like the console being simulated
    return bool(glob.glob(os.path.join(os.path.dirname(ASOUND_CARDS), "card0", "pcm*c")))


def capture_cards():
    """[(card id, name)] of the extra sound cards that can record (USB interfaces, USB mics, synths with
    USB audio). Card 0 is the console's own codec: that one is the internal mic."""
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
                m = re.match(r"\s*(\d+)\s+\[(\S+)\s*\]:", ln)
                if m and m.group(2) == cid:
                    return int(m.group(1))
    except OSError:
        pass
    return None


def capture_devices(cid):
    """Capture device numbers of a card (a USB adapter can have more than one, e.g. mic in and line in)."""
    n = card_number(cid)
    if n is None:
        return []
    base = os.path.join(os.path.dirname(ASOUND_CARDS), f"card{n}")
    out = []
    for d in glob.glob(os.path.join(base, "pcm*c")):
        m = re.match(r"pcm(\d+)c$", os.path.basename(d))
        if m:
            out.append(int(m.group(1)))
    return sorted(out)


def capture_info(cid, dev):
    """Formats, channel counts and rates of a USB capture device, from /proc/asound/cardN/streamX."""
    n = card_number(cid)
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
    rates, ranges = info.get("rates", []), info.get("ranges", [])
    if 48000 in rates or any(a <= 48000 <= b for a, b in ranges):
        return 48000
    if rates:
        return rates[0]
    if ranges:
        return ranges[0][1]
    return SR


def pick_format(info):
    """The device's own best capture format (some USB inputs only send real audio in their 24-bit mode)."""
    fm = info.get("formats", [])
    for f in ("S24_3LE", "S32_LE", "S24_LE", "S16_LE"):
        if f in fm:
            return f
    return "S16_LE"


def decode_pcm(data, fmt):
    if fmt == "S16_LE":
        return np.frombuffer(data, "<i2").astype(np.float32) / 32768.0
    if fmt == "S24_3LE":
        b = np.frombuffer(data, np.uint8).reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        v = np.where(v & 0x800000, v - 0x1000000, v)
        return v.astype(np.float32) / 8388608.0
    if fmt == "S24_LE":
        v = np.frombuffer(data, "<i4") & 0xFFFFFF
        v = np.where(v & 0x800000, v - 0x1000000, v)
        return v.astype(np.float32) / 8388608.0
    return np.frombuffer(data, "<i4").astype(np.float32) / 2147483648.0


def usb_mixer_setup(cid):
    """Log the USB card's mixer and switch on any capture switch that is off, or a capture volume left at 0.
    (A computer often does this by itself; on the console nothing does, and the input then sends silence.)"""
    exe = shutil.which("amixer")
    n = card_number(cid)
    if not exe or n is None:
        return
    try:
        out = subprocess.run([exe, "-c", str(n), "scontents"], capture_output=True, text=True, timeout=3).stdout
    except Exception as e:
        print(f"rec: amixer -c {n}: {e}", flush=True)
        return
    for blk in re.split(r"(?m)^Simple mixer control ", out)[1:]:
        lines = blk.splitlines()
        m = re.match(r"'(.+)',(\d+)", lines[0])
        if not m:
            continue
        name = f"{m.group(1)},{m.group(2)}"
        caps = next((ln.split(":", 1)[1].split() for ln in lines if "Capabilities:" in ln), [])
        vals = [ln.strip() for ln in lines if "Capture" in ln and "[" in ln and "Limits" not in ln]
        print(f"rec: mixer card {n} '{name}' [{' '.join(caps)}]" + (f" capture: {' | '.join(vals)}" if vals else ""),
              flush=True)
        todo = []
        if "cswitch" in caps and any("[off]" in v for v in vals):
            todo.append(["cap"])
        if any(c.startswith("cvolume") for c in caps) and vals and all("[0%]" in v for v in vals):
            todo.append(["capture", "0dB"] if any("dB]" in v for v in vals) else ["capture", "80%"])
        for args in todo:
            r = subprocess.run([exe, "-c", str(n), "-q", "sset", name] + args, capture_output=True, text=True, timeout=3)
            if r.returncode != 0 and args[-1] == "0dB":
                args = ["capture", "80%"]
                r = subprocess.run([exe, "-c", str(n), "-q", "sset", name] + args, capture_output=True, text=True,
                                   timeout=3)
            print(f"rec: mixer card {n} '{name}' {' '.join(args)}: " + ("ok" if r.returncode == 0 else r.stderr.strip()),
                  flush=True)


class Resampler:
    """Linear rate conversion for a running stream (only when the device can't do 48 kHz)."""

    def __init__(self, src, dst):
        self.step = src / dst
        self.pos = 0.0
        self.prev = None

    def __call__(self, x):
        if not len(x):
            return x
        buf = x if self.prev is None else np.concatenate(([self.prev], x))
        n = len(buf)
        idx = np.arange(self.pos, n - 1, self.step)
        self.prev = buf[-1]
        if not len(idx):
            self.pos -= n - 1
            return np.zeros(0, np.float32)
        self.pos = idx[-1] + self.step - (n - 1)
        return np.interp(idx, np.arange(n), buf).astype(np.float32)


def save_wav(path, x):
    """48 kHz 24-bit WAV, mono (1-D) or stereo (N x 2)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    x = np.clip(np.asarray(x, np.float64), -1, 1)
    ch = 1 if x.ndim == 1 else x.shape[1]
    v = np.clip(np.round(x.reshape(-1) * 8388607), -8388608, 8388607).astype("<i4")
    raw = v.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()
    tmp = path + ".tmp"
    with wave.open(tmp, "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(3)
        w.setframerate(SR)
        w.writeframes(raw)
    os.replace(tmp, path)


class EngineOut:
    """What the recorder pauses while the internal mic records (the console can't play and record at once)."""

    def __init__(self, engine):
        self.engine = engine

    def suspend(self):
        ok = self.engine.lib.eng_pause(self.engine.h, 1)
        print("audio: output paused" + ("" if ok else " (timeout)"), flush=True)

    def resume(self):
        self.engine.lib.eng_pause(self.engine.h, 0)
        print("audio: output resumed", flush=True)


class Recorder:
    def __init__(self, app):
        self.app = app
        self.dev = None
        self.recording = False
        self.chunks = []
        self.peaks = []
        self.frames = 0
        self.level = 0.0
        self.error = None
        self.device_name = None
        self.out = None              # EngineOut while the output is the console itself (half duplex)
        self.half_duplex = False
        self.starting = False
        self.start_failed = False
        self.source = "internal"     # or the ALSA card id of a USB interface / mic / synth
        self.channel = 2             # USB: 1, 2, 1+2 (mixed) or Stereo (index into REC_CHANNELS)
        self.input_dev = 0
        self.open_dev = None
        self.rate = SR
        self.mixer_done = set()
        self.max_frames = MAX_SAMPLE_S * SR

    @property
    def usb(self):
        return self.source != "internal"

    @property
    def stereo(self):
        return self.usb and self.channel == 3

    def set_source(self, source, channel, dev=0):
        self.channel = channel
        if source == self.source and (dev == self.input_dev or not self.usb):
            self.input_dev = dev
            return
        proc, self.dev = self.dev, None
        if proc is not None and hasattr(proc, "terminate"):
            self._kill(proc)
        self.source, self.input_dev, self.half_duplex, self.error, self.level = source, dev, False, None, 0.0
        self.open_dev = None
        print(f"rec: source -> {source}" + (f", input device {dev}" if source != "internal" else ""), flush=True)

    def usb_device(self):
        devs = capture_devices(self.source)
        if not devs or self.input_dev in devs:
            return self.input_dev
        print(f"rec: input device {self.input_dev} not on {self.source} (has {devs}), using {devs[0]}", flush=True)
        return devs[0]

    def open_async(self):
        if self.starting:
            return
        self.starting = True

        def run():
            try:
                self.open()
            finally:
                self.starting = False
        threading.Thread(target=run, daemon=True).start()

    def _open_sdl(self):
        try:
            from pygame._sdl2 import audio as sdl_audio
            names = sdl_audio.get_audio_device_names(True)
            if not names:
                raise RuntimeError("no input device")
            self.device_name = names[0]
            self.dev = sdl_audio.AudioDevice(devicename=names[0], iscapture=True, frequency=SR,
                                             audioformat=sdl_audio.AUDIO_F32, numchannels=1,
                                             chunksize=512, allowed_changes=0, callback=self._cb)
            self.dev.pause(0)
            self.error = None
            return True
        except Exception as e:
            self.error = str(e)
            self.dev = None
            return False

    def _capture_candidates(self):
        """(device, channels, format) to try. hw:0,0 mono is the Brick's built-in mic (as GrainBrick does)."""
        if self.usb:
            dev = self.usb_device()
            info = capture_info(self.source, dev)
            self.open_dev, self.rate = dev, pick_rate(info)
            if info:
                print(f"rec: {self.source} device {dev} can do {' '.join(info['formats'])}, "
                      f"{'/'.join(map(str, sorted(set(info['channels']))))} ch, rates "
                      f"{info['rates'] or info['ranges']} -> opening at {self.rate}", flush=True)
            usb_mixer_setup(self.source)          # every time: after a USB reset the card comes back muted
            d = f"CARD={self.source},DEV={dev}"
            fmt = pick_format(info)
            c = [(f"plughw:{d}", 2, fmt), (f"plughw:{d}", 1, fmt)]
            if fmt != "S16_LE":
                c += [(f"plughw:{d}", 2, "S16_LE"), (f"plughw:{d}", 1, "S16_LE")]
            return c + [(f"hw:{d}", 2, fmt)]
        self.rate = SR
        c = [("hw:0,0", 1, "S16_LE"), ("plughw:0,0", 1, "S16_LE"), ("hw:0,0", 2, "S16_LE")]
        if ALSA_CAPTURE not in ("default", "hw:0,0", "plughw:0,0"):
            c.insert(0, (ALSA_CAPTURE, 1, "S16_LE"))
        return c

    def _try_arecord(self, dev, ch, wait=1.0, fmt="S16_LE"):
        """Start arecord on one device. Returns the process if audio arrives within `wait` s, else None."""
        exe = shutil.which("arecord")
        rate = self.rate
        cmd = [exe, "-q", "-v", "-D", dev, "-t", "raw", "-f", fmt, "-c", str(ch), "-r", str(rate)]
        if self.usb:                         # small periods: LIVE needs the input quickly (the buffer stays safe)
            cmd += ["--period-time=5000", "--buffer-time=100000"]
        print("mic:", " ".join(cmd), flush=True)
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        except Exception as e:
            print("mic:", e, flush=True)
            return None
        got = threading.Event()
        frame = CAPTURE_FORMATS.get(fmt, 2) * ch
        convs = [Resampler(rate, SR), Resampler(rate, SR)] if rate != SR else None
        meter = {"t0": None, "peak": np.zeros(ch), "n": 0, "done": False}
        fade = [int(0.02 * SR)]          # short fade-in after (re)opening: a new input never starts with a click
        hw = {}

        def params():
            for raw in iter(proc.stderr.readline, b""):
                ln = raw.decode("utf-8", "replace").strip()
                m = re.match(r"(format|channels|rate|period_size|buffer_size)\s*:\s*(\S+)", ln)
                if m:
                    hw[m.group(1)] = m.group(2)
                elif ln and "Recording" not in ln and any(w in ln.lower() for w in ("error", "cannot", "unable", "busy", "invalid")):
                    print("mic: arecord:", ln, flush=True)
        threading.Thread(target=params, daemon=True).start()

        def reader():
            rest = b""
            while True:
                data = proc.stdout.read(2048)
                if not data:
                    if self.dev is proc:
                        self.error = f"input stopped (arecord exit {proc.poll()})"
                        print(self.error, flush=True)
                        self.dev = None
                    got.set()
                    return
                if not got.is_set():
                    print(f"mic: audio arriving from {dev} ({ch} ch)", flush=True)
                    got.set()

                    def summary():
                        time.sleep(0.3)
                        card = self.source if self.usb else "internal (card 0)"
                        print(f"rec: opened card {card}, device {self.open_dev if self.usb else dev} ({dev}): format "
                              f"{hw.get('format', '?')}, {hw.get('channels', ch)} ch, {hw.get('rate', rate)} Hz, period "
                              f"{hw.get('period_size', '?')}, buffer {hw.get('buffer_size', '?')} frames"
                              + (f", converted to {SR} Hz" if convs else ""), flush=True)
                    threading.Thread(target=summary, daemon=True).start()
                data = rest + data
                usable = len(data) - len(data) % frame
                rest = data[usable:]
                if not usable:
                    continue
                x = decode_pcm(data[:usable], fmt)
                if not meter["done"]:
                    if meter["t0"] is None:
                        meter["t0"] = time.time()
                    meter["peak"] = np.maximum(meter["peak"], np.abs(x.reshape(-1, ch)).max(axis=0))
                    meter["n"] += len(x) // ch
                    if time.time() - meter["t0"] > 2.0:
                        meter["done"] = True
                        pk = ", ".join(f"ch{i + 1} {20 * np.log10(v):.0f} dBFS" if v > 0 else f"ch{i + 1} silent (all 0)"
                                       for i, v in enumerate(meter["peak"]))
                        print(f"rec: input level, first 2 s from {dev} ({fmt}, {meter['n']} frames): {pk}", flush=True)
                x2 = x.reshape(-1, ch)
                c = self.channel if self.usb else 2
                if ch == 2 and c == 3:
                    cols = [x2[:, 0], x2[:, 1]]                  # stereo: both channels kept
                elif ch == 2:
                    cols = [x2[:, c] if c < 2 else x2.mean(axis=1)]
                else:
                    cols = [x2[:, 0]] * (2 if c == 3 else 1)     # a mono device in Stereo: the same on both sides
                if convs:
                    cols = [convs[i](col) for i, col in enumerate(cols)]
                    n = min(len(col) for col in cols)
                    cols = [col[:n] for col in cols]
                x = np.stack(cols, axis=1) if len(cols) == 2 else cols[0]
                if fade[0] > 0 and len(x):
                    n0 = int(0.02 * SR)
                    k = min(fade[0], len(x))
                    start = n0 - fade[0]
                    x = x.copy()
                    ramp = np.arange(start, start + k, dtype=np.float32) / n0
                    x[:k] *= ramp[:, None] if x.ndim == 2 else ramp
                    fade[0] -= k
                self._process(x)

        self.dev = proc
        threading.Thread(target=reader, daemon=True).start()
        if got.wait(wait) and proc.poll() is None:
            return proc
        self.dev = None
        self._kill(proc)
        print(f"mic: {dev} ({ch} ch): " + ("no audio" if proc.returncode in (None, -9, -15) else f"exit {proc.returncode}"),
              flush=True)
        return None

    @staticmethod
    def _kill(proc):
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=2)
            except Exception:
                pass

    def _open_arecord(self, wait=1.0):
        if not shutil.which("arecord"):
            self.error = "arecord not found"
            return False
        for dev, ch, fmt in self._capture_candidates():
            proc = self._try_arecord(dev, ch, wait, fmt)
            if proc:
                self.dev, self.device_name, self.error = proc, f"{dev} {ch}ch", None
                return True
        return False

    def open(self):
        if self.dev is not None or self.half_duplex:
            return True
        if use_alsa_tools():
            if not shutil.which("arecord"):
                self.error = "arecord not found"
                return False
            if self.usb:
                self.half_duplex = False
                if self.source not in [c for c, _ in capture_cards()]:
                    self.error = "CONNECT A USB AUDIO DEVICE" if self.source == "none" else "USB INPUT NOT CONNECTED"
                    return False
                if self._open_arecord(wait=2.5):
                    return True
                self.error = self.error or "NO AUDIO FROM USB (SEE LOG.TXT)"
                return False
            # internal mic: only open while recording; if the sound plays on the console, it pauses meanwhile
            self.half_duplex = True
            self.error = None
            return True
        return self._open_sdl()

    @staticmethod
    def configure_builtin_mic():
        """Switch on the Brick's internal mic path (same baseline as GrainBrick; capture controls only)."""
        exe = shutil.which("amixer")
        if not exe:
            return
        for control, value in (("ADCL Input MIC1 Boost", "on"), ("MIC1 gain volume", "31"), ("ADC volume", "160,160")):
            try:
                r = subprocess.run([exe, "-c", "0", "sset", control, value], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.PIPE, text=True, timeout=3)
                print(f"mic: amixer '{control}' {value}: " + ("ok" if r.returncode == 0 else r.stderr.strip()), flush=True)
            except Exception as e:
                print(f"mic: amixer '{control}' failed: {e}", flush=True)

    @staticmethod
    def free_capture():
        """Stop any arecord still holding a capture device (e.g. a dsnoop helper left over)."""
        if not sys.platform.startswith("linux"):
            return
        me = os.getpid()
        for pid in os.listdir("/proc"):
            if not pid.isdigit() or int(pid) == me:
                continue
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    cmd = f.read().split(b"\0")[0]
                if not cmd.endswith(b"arecord"):
                    continue
                if any(os.readlink(f"/proc/{pid}/fd/{fd}").startswith("/dev/snd/pcmC") for fd in os.listdir(f"/proc/{pid}/fd")):
                    print(f"mic: stopping leftover arecord (pid {pid}) that holds the sound card", flush=True)
                    os.kill(int(pid), 9)
            except Exception:
                pass
        time.sleep(0.1)

    def _cb(self, _dev, mv):
        self._process(np.frombuffer(bytes(mv), dtype=np.float32))

    def _process(self, x):
        x = x * self.app.ui["rec_gain"]
        pk = float(np.abs(x).max()) if len(x) else 0.0
        self.level = max(self.level * 0.85, pk)
        if (self.app.ui.get("live") or self.app.monitor_on()) and self.usb and len(x):   # LIVE, or the REC monitor
            self.app.engine.live_push(x)
        if self.recording:
            self.chunks.append(x)
            self.peaks.append(pk)
            self.frames += len(x)
            if self.frames >= self.max_frames:
                self.recording = False
                self.app.rec_full = True

    def start(self):
        if not self.open():
            return False
        self.chunks, self.peaks, self.frames = [], [], 0
        if self.half_duplex:
            if self.out is not None:
                self.out.suspend()
            self.free_capture()
            self.configure_builtin_mic()
            if not self._open_arecord(wait=2.5):
                self.free_capture()
                if self.out is not None:
                    self.out.resume()
                self.error = "NO AUDIO FROM THE MIC (SEE LOG.TXT)"
                return False
        self.recording = True
        return True

    def start_async(self):
        """Start recording in the background so the screen doesn't freeze while the input opens."""
        if self.starting or self.recording:
            return
        self.starting, self.start_failed = True, False

        def run():
            ok = False
            try:
                ok = self.start()
            except Exception as e:
                self.error = str(e)
            self.start_failed = not ok
            self.starting = False
        threading.Thread(target=run, daemon=True).start()

    def stop(self):
        self.recording = False
        if self.half_duplex:
            proc, self.dev = self.dev, None
            if proc:
                self._kill(proc)
            self.free_capture()
            if self.out is not None:
                self.out.resume()
        if not self.chunks:
            return None
        if self.stereo:
            x = np.concatenate([c if c.ndim == 2 else np.stack([c, c], 1) for c in self.chunks]).astype(np.float32)
        else:
            x = np.concatenate([c if c.ndim == 1 else c.mean(axis=1) for c in self.chunks]).astype(np.float32)
        self.chunks = []
        if self.app.ui["rec_norm"]:
            pk = float(np.abs(x).max())
            if pk > 1e-4:
                x = x / pk * 0.89
        return x

    def close(self):
        proc, self.dev = self.dev, None
        if proc is not None and hasattr(proc, "terminate"):
            self._kill(proc)

# ----------------------------------------------------------------------------- dot-matrix LCD (from BrickSampler)
# Dot-matrix LCD look: one orange on a very dark orange glass, 256x192 dots shown 4 px per dot.
# Everything is drawn into a small boolean grid; compose() turns it into dots with a few C-speed blits.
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



P_DISPLAY = Param("display", "Colour", "enum", opts=PALETTE_NAMES, scope="ui")
GMAX_OPTS = [32, 64, 96, 128]
P_GMAX = Param("gmax", "Max grains", "enum", opts=[str(v) for v in GMAX_OPTS], scope="ui")
P_PRESET = Param("preset", "Preset", "preset", scope="ui")
P_SAVEAS = Param("saveas", "Save as", "action", scope="ui")
P_CLEAR = Param("clear", "Clear slot", "action", scope="ui")
P_CCMAP = Param("ccmap", "MIDI map", "action", scope="ui")
SET_PARAMS = [P_PRESET, P_SAVEAS, P_CLEAR, P_OUTPUT, P_LATENCY, P_CLOCK, P_BPM, P_MIDICH, P_TUNE, P_BEND, P_CHORD,
              P_GMAX, P_CCMAP, P_DISPLAY]


def f_hz(v): return f"{v:.0f} Hz" if v < 1000 else f"{v / 1000:.1f} kHz" if v < 10000 else f"{v / 1000:.0f} kHz"
def f_cut(v): return "Open" if v >= 19900 else f_hz(v)
def f_locut(v): return "Off" if v <= 21 else f"{v:.0f} Hz"
def f_lrate(v): return f"{v:.2f} Hz" if v < 10 else f"{v:.1f} Hz"
def f_depth(v): return "0" if abs(v) < 0.005 else f"{v * 100:+.0f}%"
def f_slices(v): return f"{v:.1f}/s" if v < 10 else f"{v:.0f}/s"


# VOICE: + output filter (0.2)
P_FTYPE = Param("ftype", "Filter", "enum", opts=["Off", "Low-pass", "High-pass", "Band-pass"])
P_CUT = Param("cut", "Cutoff", "freq", 20, 20000, 0.06, f_cut)
P_RES = Param("res", "Resonance", "lin")
VOICE_PARAMS = VOICE_PARAMS + [P_FTYPE, P_CUT, P_RES]

# LAYER (0.2): up to four samples; the vector point mixes them grain by grain
LAYER_KEYS = ["sample", "sample_b", "sample_c", "sample_d"]
ROOT_KEYS = ["root", "root_b", "root_c", "root_d"]
P_SAMPLE_B = Param("sample_b", "Layer B", "sample")
P_ROOT_B = Param("root_b", "B root", "root", 0, 127, 1, note_name)
P_SAMPLE_C = Param("sample_c", "Layer C", "sample")
P_ROOT_C = Param("root_c", "C root", "root", 0, 127, 1, note_name)
P_SAMPLE_D = Param("sample_d", "Layer D", "sample")
P_ROOT_D = Param("root_d", "D root", "root", 0, 127, 1, note_name)
P_VX = Param("vx", "Vector X", "lin")
P_VY = Param("vy", "Vector Y", "lin")
P_STICK = Param("stick", "PLAY XY", "enum", opts=["Grains", "Vector"])
P_LGB = Param("lgb", "B level", "lin", 0, 2, 0.02)
P_LGC = Param("lgc", "C level", "lin", 0, 2, 0.02)
P_LGD = Param("lgd", "D level", "lin", 0, 2, 0.02)
LAYER_PARAMS = [P_SAMPLE_B, P_ROOT_B, P_LGB, P_SAMPLE_C, P_ROOT_C, P_LGC, P_SAMPLE_D, P_ROOT_D, P_LGD, P_VX, P_VY, P_STICK]

# MOVE (0.2): scan and two LFOs
SCAN_NAMES = ["Off", "Forward", "Backward", "There & back"]
SCAN_TIMES = ["1 bar", "2 bars", "4 bars", "8 bars", "16 bars", "32 bars", "1 s", "2 s", "4 s", "8 s", "15 s", "30 s",
              "1 min", "2 min"]
LFO_SHAPES = ["Sine", "Triangle", "Saw up", "Saw down", "Square", "S&H", "Smooth rnd"]
LFO_SYNCS = ["Free", "8 bars", "4 bars", "2 bars", "1 bar", "1/2", "1/4", "1/8", "1/16", "1/4T", "1/8T", "1/16T", "1/32"]
LFO_TARGETS = ["Off", "Position", "Spray", "Size", "Density", "Pitch", "Cutoff", "Level", "Vector X", "Vector Y",
               "Reverse", "Stereo"]
P_SCAN = Param("scan", "Scan", "enum", opts=SCAN_NAMES)
P_STIME = Param("stime", "Scan time", "enum", opts=SCAN_TIMES)


def lfo_params(n):
    k = f"l{n}"
    return [Param(k + "shape", f"LFO{n} shape", "enum", opts=LFO_SHAPES),
            Param(k + "rate", f"LFO{n} rate", "freq", 0.01, 40.0, 0.06, f_lrate),
            Param(k + "sync", f"LFO{n} sync", "enum", opts=LFO_SYNCS),
            Param(k + "depth", f"LFO{n} depth", "lin", -1, 1, 0.02, f_depth),
            Param(k + "tgt", f"LFO{n} to", "enum", opts=LFO_TARGETS)]


def lfo_order(n):
    sh, rate, sync, depth, tgt = lfo_params(n)
    sync = Param(sync.key, sync.label, "syncsw", opts=LFO_SYNCS)          # the SYNC switch: free / to the tempo
    return [tgt, sh, rate, depth, sync]


MOVE_PARAMS = lfo_params(1) + lfo_params(2)              # Scan moved to GRAIN (user, 2026-12-26)
# MOVE_GRAPHIC: the knobs version (draw_move_graphic, lfo_order) is kept for later; on the Brick it was too slow
MOVE_GRAPHIC = False

# FX (0.25): BrickAmbientFX's reverb and glitch
REV_TYPES = ["Off", "Room", "Plate", "Hall", "Cloud", "Shimmer", "Bloom"]
SHIFTS = [(12, "Octave up"), (7, "Fifth up"), (5, "Fourth up"), (19, "Oct + fifth"), (24, "2 octaves"),
          (-12, "Octave down"), (-5, "Fourth down")]
REV_PARAMS = [Param("rev_type", "Reverb", "enum", opts=REV_TYPES),
              Param("rev_decay", "Decay", "lin", 0, 1, 0.02),
              Param("rev_pre", "Pre-delay", "lin", 0, 0.3, 0.005, f_time),
              Param("rev_damp", "Damping", "lin", 0, 1, 0.02),
              Param("rev_locut", "Lo cut", "freq", 20, 800, 0.06, f_locut),
              Param("rev_mod", "Mod", "lin", 0, 1, 0.05),
              Param("rev_color", "Diffuse", "lin", 0, 1, 0.02),
              Param("rev_shift", "Interval", "shift"),
              Param("rev_mix", "Mix", "lin", 0, 1, 0.02)]
GL_PARAMS = [Param("gl_on", "Glitch", "enum", opts=["Off", "On"]),
             Param("gl_rate", "Slices", "freq", GL_RATE_LO, GL_RATE_HI, 0.05, f_slices),
             Param("gl_sync", "Sync", "enum", opts=[n for n, _ in NOTE_SYNC]),
             Param("gl_chance", "Chance", "lin", 0, 1, 0.02),
             Param("gl_int", "Intensity", "lin", 0, 1, 0.02),
             Param("gl_mix", "Mix", "lin", 0, 1, 0.02),
             Param("gl_trig", "Trigger", "enum", opts=["Clock", "Attack", "Both"]),
             Param("gl_events", "Events", "events")]
FX_PARAMS = REV_PARAMS + GL_PARAMS
# FX2 (0.4.1): EQ, MOD and DELAY from BrickAmbientFX, in a second chain before the glitch and the reverb
def _fdb(v): return f"{v:+.1f} dB" if abs(v) < 10 else f"{v:+.0f} dB"
def _flo(v): return "Off" if v <= 21 else f"{v:.0f} Hz"
def _fhi(v): return "Off" if v >= 19900 else (f"{v / 1000:.1f} kHz" if v < 10000 else f"{v / 1000:.0f} kHz")
MOD2_TYPES = ["Off", "Chorus", "Ensemble", "Flanger", "Phaser", "Tremolo", "Auto-pan", "Vibrato"]
DLY_TYPES = ["Off", "Digital", "Tape", "Analog", "Dual", "Reverse", "Shimmer"]
EQ_PARAMS = [Param("eq_on", "EQ", "enum", opts=["Off", "On"]),
             Param("eq_lcut", "Low cut", "freq", 20, 1000, 0.06, _flo),
             Param("eq_low", "Low", "lin", -15, 15, 0.5, _fdb),
             Param("eq_lmid", "Mid", "lin", -15, 15, 0.5, _fdb),
             Param("eq_lmidf", "Mid freq", "freq", 100, 5000, 0.06, f_hz),
             Param("eq_high", "High", "lin", -15, 15, 0.5, _fdb),
             Param("eq_hcut", "High cut", "freq", 1000, 20000, 0.06, _fhi)]
MOD2_PARAMS = [Param("mod_type", "Mod", "enum", opts=MOD2_TYPES),
               Param("mod_rate", "Rate", "freq", 0.05, 20.0, 0.05, lambda v: f"{v:.2f} Hz"),
               Param("mod_sync", "Sync", "enum", opts=[n for n, _ in NOTE_SYNC]),
               Param("mod_depth", "Depth", "lin", 0, 1, 0.02),
               Param("mod_color", "Color", "lin", 0, 1, 0.02),
               Param("mod_mix", "Mix", "lin", 0, 1, 0.02)]
DLY_PARAMS = [Param("dly_type", "Delay", "enum", opts=DLY_TYPES),
              Param("dly_time", "Time", "freq", 0.02, 4.0, 0.03, lambda v: f"{v * 1000:.0f} ms" if v < 1 else f"{v:.2f} s"),
              Param("dly_sync", "Sync", "enum", opts=[n for n, _ in NOTE_SYNC]),
              Param("dly_fb", "Feedback", "lin", 0, 1, 0.02),
              Param("dly_mix", "Mix", "lin", 0, 1, 0.02),
              Param("dly_mode", "Mode", "enum", opts=["Stereo", "Ping-pong", "Mono"])]
FX2_COLS = [[("EQ", EQ_PARAMS), ("DELAY", DLY_PARAMS)], [("MOD", MOD2_PARAMS)]]
FX2_PARAMS = EQ_PARAMS + DLY_PARAMS + MOD2_PARAMS
P_RECORD = Param("record", "Record", "action", scope="ui")
P_SOURCE = Param("rec_source", "Source", "source", scope="ui")
P_INPUT = Param("rec_input", "USB input", "usbinput", scope="ui")
P_CHANNEL = Param("rec_channel", "Channel", "enum", opts=REC_CHANNELS, scope="ui")
P_RGAIN = Param("rec_gain", "Input gain", "lin", 0, 4, 0.05,
                lambda v: "Off" if v <= 0 else f"{20 * math.log10(v):+.1f} dB", scope="ui")
P_RNORM = Param("rec_norm", "Normalize", "enum", opts=["Off", "On"], scope="ui")
P_LIVE = Param("live", "LIVE", "enum", opts=["Off", "On"], scope="ui")
P_FREEZE = Param("freeze", "Freeze", "enum", opts=["Off", "On"], scope="ui")
P_LFB = Param("lfb", "Feedback", "lin", 0, 0.95, 0.01, scope="ui")
P_LMIX = Param("lmix", "Dry / wet", "lin", 0, 1, 0.02, lambda v: f"{v * 100:.0f}% wet", scope="ui")
P_LBACK = Param("lback", "Back in time", "lin", 0, 1, 0.02,
                lambda v: "Now" if v < 0.005 else f"{v * v * 14:.2f} s", scope="ui")
P_MON = Param("monitor", "Monitor", "enum", opts=["Off", "On"], scope="ui")
REC_PARAMS = [P_RECORD, P_SOURCE, P_INPUT, P_CHANNEL, P_RGAIN, P_RNORM, P_MON]
# GRAIN starts with LIVE. Off: the sample rows. On: no Sample / Position; Back in time, Dry / wet, Freeze instead.
def _grain_rows():
    out = []
    for q in GRAIN_PARAMS:
        out.append(q)
        if q.key == "pos":
            out += [P_SCAN, P_STIME]              # how the position moves, right under it
        elif q.key == "spray":
            out.append(P_GPITCH)                  # grain pitch, -24 .. +12
    return out


GRAIN_SAMPLE = [P_LIVE] + _grain_rows()
_GP = {q.key: q for q in GRAIN_SAMPLE + [P_LBACK, P_LMIX, P_FREEZE]}
# GRAIN in two columns with one-word groups (user, 2026-12-26); UP / DOWN go down the left column, then the right
GRAIN_COLS_SAMPLE = [[("SOUND", ["live", "sample", "root"]),
                      ("WHERE", ["pos", "scan", "stime", "spray", "jump", "jrate", "drift"])],
                     [("GRAIN", ["size", "gpitch", "prand", "rev", "gatt", "grel", "smooth"]),
                      ("AMOUNT", ["dens", "dmode", "sync"])]]
GRAIN_COLS_LIVE = [[("SOUND", ["live", "root"]), ("LIVE", ["lback", "lmix", "freeze"]),
                    ("WHERE", ["spray", "jump", "jrate", "drift"])],
                   [("GRAIN", ["size", "gpitch", "prand", "gatt", "grel", "smooth"]),
                    ("AMOUNT", ["dens", "dmode", "sync"])]]


def _flat(cols):
    return [_GP[k] for col in cols for _, keys in col for k in keys]
GRAIN_LIVE = [P_LIVE, P_ROOT, P_LBACK, P_LMIX, P_FREEZE] + [q for q in _grain_rows()
                                                             if q.key not in ("sample", "root", "pos", "rev", "scan", "stime")]
# what LIVE puts in the sound when it goes on (the sound you had comes back when it goes off) - user, 2026-12-17
LIVE_DEFAULTS = dict(root=48, spray=0.1699, size=0.5, dens=0.5421, dmode=1, smooth=1, sync=0, jump=0.11, jrate=7,
                     prand=0.0, rev=0.0, gatt=0.75, grel=0.70, drift=0.0)
# root C3, spray 140 ms, size 50 ms, density x5.6 overlap, smooth on, sync free, jump 11% every 0.1 s, pitch rnd off,
# reverse 0 (hidden in LIVE), grain attack 75%, release 70%, drift 0; Back in time Now, 100% wet, Freeze off
LIVE_UI_DEFAULTS = dict(lback=0.0, lmix=1.0, freeze=0)
PAGES = ["GRAIN", "VOICE", "LAYER", "MOVE", "FX1", "FX2", "REC", "SET"]   # FX1 then FX2 = the order of the chain
PAGE_PARAMS = {"GRAIN": GRAIN_SAMPLE, "VOICE": VOICE_PARAMS, "LAYER": LAYER_PARAMS, "MOVE": MOVE_PARAMS,
               "FX1": FX2_PARAMS, "FX2": FX_PARAMS, "REC": REC_PARAMS, "SET": SET_PARAMS}
PAGE_TITLES = {"GRAIN": "GRAINS", "VOICE": "VOICE", "LAYER": "LAYERS", "MOVE": "MOVEMENT", "FX1": "EQ MOD DELAY", "FX2": "REVERB",
               "REC": "RECORD", "SET": "SETTINGS"}
USER_FILE = os.path.join(HERE, "user_presets.json")
NPRESET, FIRST_USER = 128, 16
LEARN_KINDS = ("lin", "freq", "time", "enum", "octave", "root", "syncsw")
ALL_PARAMS = {}
for _ps in (GRAIN_LIVE, GRAIN_SAMPLE, VOICE_PARAMS, LAYER_PARAMS, MOVE_PARAMS, FX_PARAMS, FX2_PARAMS, REC_PARAMS):
    for _p in _ps:
        ALL_PARAMS.setdefault(_p.key, _p)
NAME_CHARS_P = NAME_CHARS + " "
# play mode: the face buttons are a chord (diamond: Y left, X top, A right, B bottom)
PAD_TONES = {"y": 0, "x": 1, "a": 2, "b": 3}
COL_W = 123
XY_SPEED = 0.55                  # PLAY: how fast the D-pad / stick moves the point (whole range in ~2 s)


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
        pygame.display.set_caption("BrickDust")
        if fullscreen:
            pygame.mouse.set_visible(False)
        ww, wh = self.window.get_size()
        # LCD dot size: the biggest whole number of pixels per dot that fits (1024x768 -> 4, 640x480 -> 2 scaled)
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
              f"{' (' + DEVICE_NAME + ')' if DEVICE_NAME else ''}, dot {DOT} px, view {self.view.size if self.view else 'direct'}",
              flush=True)

        self._lcds = {}
        self.factory = load_factory()
        self.load_settings()
        self.lcd = self.make_lcd()
        self.splash("1/3  Starting audio")
        self.engine = Engine(load_lib())
        self.audio = None
        self.hold = 0
        self.sustain = 0
        self.outputs = [("INTERNAL", BRICK_OUT)] + usb_outputs()
        self.outputs_t = time.time()
        names = [d for _, d in self.outputs]
        print("outputs:", ", ".join(f"{a} = {b}" for a, b in self.outputs), flush=True)
        # safe start (user, 2026-12-26): audio always starts on the internal in / out; the saved USB card
        # comes back right after the start, if it is there (restore_usb)
        self.want_output, self.want_source = self.ui["output"], self.ui["rec_source"]
        self.usb_restore_t = time.time() + 0.8
        self.fx = FxEngine(self.engine)
        self.cache = {}                 # sample path -> (L, R, overview) ; a few kept
        self.cur_sample = None
        self.cur_layers = [None] * 4
        self.overviews = [None] * 4
        self.sample_err = ""
        self.overview = None
        self.splash("2/3  Loading the sample")
        self.load_patch_sample()
        if ON_DEVICE or AUDIO_BACKEND == "alsa":
            if not self.engine.start_alsa(BRICK_OUT, LATENCY_FRAMES[self.ui["latency"]]):
                print("audio: libasound not usable", flush=True)
        elif not args.no_audio:
            self.audio = DesktopAudio(self.engine)
        self.sync_last = {}
        self.col_top = {}
        self.live_lost = False
        self.live_retry = 0.0
        self.live_backup = None
        self.learn = None               # MIDI learn: the key waiting for a CC
        self.learned = None             # (cc) from the MIDI thread
        self.cc_in = {}                 # key -> latest CC value 0..127 (MIDI thread -> main loop)
        self.pending_pc = None          # MIDI program change -> main loop
        self.recorder = Recorder(self)
        self.rec_full = False
        self.dialog = None
        self.last_take_peaks = None
        self.recorder.set_source("internal" if internal_mic_available() else "none",
                                 self.ui["rec_channel"], self.ui["rec_input"])
        self.splash("3/3  Starting MIDI")
        self.midi = Midi(self)
        if self.engine.threaded:
            threading.Thread(target=self._audio_log, daemon=True).start()
        self.push()
        time.sleep(max(0.0, 0.8 - (time.time() - self._splash_t0)))

        self.page = 0
        self.sel = [0] * len(PAGES)
        self.held = {}
        self.axes = {0: 0.0, 1: 0.0}
        self.toast = ("", 0.0)
        self.play = False
        self.pad_notes = {}             # button -> note it started (released with the same note)
        self.select_used = False
        self.browser = None             # sample browser: dict(items, sel) while open
        self.dirty = True
        self.save_t = 0.0
        self.running = True
        self.last_input = "pad" if ON_DEVICE else "keyboard"
        self.logged_inputs = 0
        self.frame_t = time.time()
        self.key_map = {
            pygame.KSCAN_UP: "up", pygame.KSCAN_DOWN: "down", pygame.KSCAN_LEFT: "left", pygame.KSCAN_RIGHT: "right",
            pygame.KSCAN_Z: "a", pygame.KSCAN_RETURN: "a", pygame.KSCAN_X: "b", pygame.KSCAN_ESCAPE: "b",
            pygame.KSCAN_BACKSPACE: "b", pygame.KSCAN_SPACE: "x", pygame.KSCAN_LSHIFT: "y", pygame.KSCAN_RSHIFT: "y",
            pygame.KSCAN_LEFTBRACKET: "l1", pygame.KSCAN_RIGHTBRACKET: "r1",
            pygame.KSCAN_COMMA: "l2", pygame.KSCAN_PERIOD: "r2", pygame.KSCAN_TAB: "select", pygame.KSCAN_S: "start",
        }
        self.show_toast("Hold SELECT to see the controls" if ON_DEVICE else "Desktop test build", 4)
        if args.page:
            self.page = clamp(args.page, 0, len(PAGES) - 1)
        if args.slot:
            self.load_preset(args.slot - 1)
        if args.play:
            self.set_play(True)
        if args.browser:
            self.open_browser()
        for n in args.demo_notes:
            self.engine.note_on(n, 100)
        if args.demo_notes:
            self.toast = ("", 0.0)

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
        L.frame(14, 22, 228, 104)
        L.frame(16, 24, 224, 100)
        L.ctext(128, 36, "BRICKDUST", scale=2)
        L.ctext(128, 58, "PLAYABLE GRANULAR SYNTH")
        rng = np.random.default_rng(5)                     # a cloud of dust, thicker in the middle
        xs = np.clip(rng.normal(128, 38, 260), 24, 231).astype(int)
        ys = np.clip(rng.normal(92, 8, 260), 72, 113).astype(int)
        L.lit[ys, xs] = True
        L.hline(28, 116, 201, dotted=True)
        seg_w = (228 - 4 * (total - 1)) / total
        for i in range(total):
            xs_ = 14 + int(i * (seg_w + 4))
            (L.fill if i < n else L.frame)(xs_, 138, int(seg_w), 9)
        L.ctext(128, 156, label)
        L.text(2, 183, ((DEVICE_NAME or "CONSOLE").upper() + " / KNULLI") if ON_DEVICE else "DESKTOP TEST BUILD")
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

    # ---------- settings and presets (as in BrickAmbientFX: 0-15 factory, 16-127 yours, MIDI program change)
    def load_settings(self):
        self.ui = dict(display=0, latency=0, tune=0, volume=0.85, bendrange=2, output=BRICK_OUT, clock=0, bpm=120,
                       midich=0, chord=0, play_root=48, preset=0, rec_source="internal", rec_channel=2, rec_input=0,
                       rec_inputs={}, rec_gain=1.0, rec_norm=1, gmax=2, ccmap={}, live=0, freeze=0, lfb=0.0, lmix=1.0, lback=0.0, monitor=1)
        self.user = {}
        try:
            with open(USER_FILE) as f:
                for k, v in json.load(f).get("slots", {}).items():
                    i = int(k)
                    if FIRST_USER <= i < NPRESET and isinstance(v, dict) and isinstance(v.get("params"), dict):
                        self.user[i] = dict(name=str(v.get("name", f"USER {i}"))[:16], params=v["params"])
        except FileNotFoundError:
            pass
        except Exception as e:
            print("user_presets.json not read:", e, flush=True)
        d = {}
        try:
            with open(SETTINGS_FILE) as f:
                d = json.load(f)
            self.ui.update({k: v for k, v in d.get("ui", {}).items() if k in self.ui})
        except Exception:
            pass
        u = self.ui
        if "patches" in d and "slot" in d.get("ui", {}):           # up to 0.2.5: 16 sounds in settings.json
            self.migrate_sounds(d["patches"], int(d["ui"].get("slot", 0)))
        u["display"] = int(clamp(int(u["display"]), 0, len(PALETTE_NAMES) - 1))
        u["latency"] = int(clamp(int(u["latency"]), 0, len(LATENCY_NAMES) - 1))
        u["clock"] = int(clamp(int(u["clock"]), 0, 1))
        u["bpm"] = int(clamp(int(u["bpm"]), 40, 240))
        u["midich"] = int(clamp(int(u["midich"]), 0, 16))
        u["chord"] = int(clamp(int(u["chord"]), 0, len(CHORDS) - 1))
        u["play_root"] = int(clamp(int(u["play_root"]), 24, 96))
        u["preset"] = int(clamp(int(u["preset"]), 0, NPRESET - 1))
        u["volume"] = float(clamp(float(u["volume"]), 0, 1))
        u["output"] = str(u["output"])
        u["rec_source"] = str(u["rec_source"])
        u["rec_channel"] = int(clamp(int(u["rec_channel"]), 0, len(REC_CHANNELS) - 1))
        u["rec_input"] = int(u["rec_input"]) if str(u["rec_input"]).isdigit() else 0
        ri = u.get("rec_inputs")
        u["rec_inputs"] = {str(k): int(v) for k, v in ri.items() if str(v).isdigit()} if isinstance(ri, dict) else {}
        u["rec_gain"] = float(clamp(float(u["rec_gain"]), 0, 4))
        u["rec_norm"] = int(clamp(int(u["rec_norm"]), 0, 1))
        u["gmax"] = int(clamp(int(u["gmax"]), 0, len(GMAX_OPTS) - 1))
        cm = u.get("ccmap")
        u["ccmap"] = {str(k): str(v) for k, v in cm.items() if str(v) in ALL_PARAMS} if isinstance(cm, dict) else {}
        u["live"] = 0                         # LIVE starts off: it needs the USB input open first
        u["freeze"] = 0
        u["lfb"] = 0.0                        # Feedback removed from the pages (user, 2026-12-17)
        u["lmix"] = float(clamp(float(u["lmix"]), 0, 1))
        u["lback"] = float(clamp(float(u["lback"]), 0, 1))
        u["monitor"] = int(clamp(int(u["monitor"]), 0, 1))
        base = self.preset_params(u["preset"])
        self.base = self.make_patch(base, u["preset"])
        self.work = dict(self.base)
        w = d.get("work")
        if isinstance(w, dict) and "patches" not in d:            # your unsaved changes come back after a restart
            self.work.update({k: v for k, v in w.items() if k in INIT_PATCH})
            self.work.update(win_to_fades(w))

    def make_patch(self, params, i):
        p = dict(INIT_PATCH)
        if params:
            p.update({k: v for k, v in params.items() if k in INIT_PATCH})
            p.update(win_to_fades(params))
        else:
            p["name"] = "INIT"
        return p

    def migrate_sounds(self, patches, slot):
        """0.2.5 and older kept 16 editable sounds: the ones you changed become user presets (16 and up)."""
        moved = {}
        for i, old in enumerate(patches[:16]):
            if not isinstance(old, dict):
                continue
            ref = self.make_patch(self.factory[i] if i < len(self.factory) else None, i)
            new = dict(ref)
            new.update({k: v for k, v in old.items() if k in INIT_PATCH})
            new.update(win_to_fades(old))
            renamed = new.get("name") != ref.get("name") and not str(new.get("name", "")).startswith("INIT")
            if any(new.get(k) != ref.get(k) for k in INIT_PATCH if k != "name") or renamed:
                j = self.first_free()
                if j is None:
                    break
                self.user[j] = dict(name=str(new.get("name", f"SOUND {i + 1}"))[:16], params=new)
                moved[i] = j
        if moved:
            self.write_user()
            print(f"presets: your changed sounds moved to user presets: {moved}", flush=True)
        self.ui["preset"] = moved.get(slot, slot if slot < len(self.factory) else 0)

    def first_free(self):
        for j in range(FIRST_USER, NPRESET):
            if j not in self.user:
                return j
        return None

    def preset_params(self, i):
        if i < len(self.factory):
            return self.factory[i]
        if i in self.user:
            return self.user[i]["params"]
        return None

    def preset_name(self, i=None):
        i = self.ui["preset"] if i is None else i
        if i < len(self.factory):
            return self.factory[i]["name"]
        if i in self.user:
            return self.user[i]["name"]
        return "(EMPTY)" if i >= FIRST_USER else "-"

    @property
    def patch(self):
        return self.work

    @property
    def edited(self):
        return any(self.work.get(k) != self.base.get(k) for k in INIT_PATCH if k != "name")

    def nav_list(self):
        """What L2 / R2 step through: the factory sounds, your saved ones, and the first empty slot (INIT)."""
        out = list(range(len(self.factory))) + sorted(self.user)
        j = self.first_free()
        if j is not None:
            out.append(j)
        if self.ui["preset"] not in out:
            out.append(self.ui["preset"])
        return sorted(out)

    def load_preset(self, i, toast=True):
        i = int(clamp(i, 0, NPRESET - 1))
        self.live_backup = None
        self.ui["preset"] = i
        raw = self.preset_params(i) or {}
        self.base = self.make_patch(raw, i)
        self.work = dict(self.base)
        self.load_patch_sample()
        was_live = bool(self.ui.get("live"))
        if int(raw.get("live", 0)):                                   # a LIVE preset: LIVE on with its own values
            self.ui["lback"] = float(clamp(float(raw.get("lback", 0.0)), 0, 1))
            self.ui["lmix"] = float(clamp(float(raw.get("lmix", 1.0)), 0, 1))
            self.ui["live"] = 1
            self.ui["freeze"] = 0
            self.apply_live(defaults=False)
            toast = toast and bool(self.ui["live"])                   # keep the "needs a USB input" message
        elif was_live:                                                # a sample preset: LIVE off
            self.ui["live"] = 0
            self.apply_live()
        self.save_t = self.save_t or time.time()
        if toast:
            self.show_toast(f"P{i:02d}  {self.preset_name(i)}", 1.5)
        self.dirty = True

    def set_preset(self, i):
        """From the buttons: with unsaved changes it asks first (MIDI program change never asks)."""
        if i == self.ui["preset"]:
            return
        if not self.edited:
            self.load_preset(i)
            return
        self.menu("SOUND CHANGED, NOT SAVED", [("SAVE FIRST", lambda: self.save_flow(after=lambda: self.load_preset(i))),
                                               ("DON'T SAVE", lambda: self.load_preset(i)),
                                               ("CANCEL", None)])

    def step_preset(self, direction):
        nav = self.nav_list()
        cur = self.ui["preset"]
        idx = nav.index(cur) if cur in nav else 0
        self.set_preset(nav[(idx + direction) % len(nav)])

    def save_flow(self, after=None):
        """START: choose a user slot (16-127), then the name."""
        cur = self.ui["preset"]
        start = cur if cur >= FIRST_USER else (self.first_free() or FIRST_USER)
        self.dialog = dict(kind="slots", idx=start - FIRST_USER, after=after)
        self.dirty = True

    def slots_button(self, btn):
        d = self.dialog
        n = NPRESET - FIRST_USER
        if btn in ("up", "down"):
            d["idx"] = (d["idx"] + (1 if btn == "down" else -1)) % n
        elif btn in ("left", "right", "l2", "r2"):
            d["idx"] = int(clamp(d["idx"] + (10 if btn in ("right", "r2") else -10), 0, n - 1))
        elif btn == "b":
            self.dialog = None
        elif btn in ("a", "start"):
            i = FIRST_USER + d["idx"]
            after = d.get("after")
            default = self.work.get("name", "MY SOUND")
            if default in ("INIT",) or (self.ui["preset"] < len(self.factory) and i not in self.user):
                default = default if default != "INIT" else "MY SOUND"

            def named(name):
                self.save_to(i, name)
                if after:
                    after()

            def ask():
                self.ask_name("NAME THE SOUND", default, named, allow_space=True, max_len=14)
            if i in self.user and i != self.ui["preset"]:
                self.confirm(f"OVERWRITE P{i:02d}?", [self.user[i]["name"]], ask, on_no=lambda: self.save_flow(after),
                             yes="OVERWRITE")
            else:
                ask()

    def draw_slots(self):
        L = self.lcd
        d = self.dialog
        L.erase(0, 15, LCD_W, LCD_H - 15)
        L.text(2, 19, "SAVE TO A USER SLOT")
        L.rtext(254, 19, "16-127")
        L.hline(0, 29, LCD_W, dotted=True)
        rows, top_y = 12, 33
        n = NPRESET - FIRST_USER
        top = int(clamp(d["idx"] - rows // 2, 0, n - rows))
        for k in range(top, min(n, top + rows)):
            i = FIRST_USER + k
            y = top_y + (k - top) * 12
            label = f"P{i:02d}  " + (self.user[i]["name"] if i in self.user else "(EMPTY)")
            if i == self.ui["preset"]:
                label += "  (THIS ONE)"
            if k == d["idx"]:
                L.bar(1, y - 2, 254, 11)
                L.text(4, y, label, inv=True)
            else:
                L.text(4, y, label)
        L.hline(0, 178, LCD_W, dotted=True)
        L.ctext(128, 183, "A SAVE HERE   B BACK   LEFT/RIGHT 10")

    def save_to(self, i, name):
        params = dict(self.work)
        params["name"] = name
        if self.ui.get("live"):                                        # a LIVE preset (Freeze is not saved)
            params.update(live=1, lback=self.ui["lback"], lmix=self.ui["lmix"])
        self.user[i] = dict(name=name, params=params)
        self.write_user()
        self.ui["preset"] = i
        self.work = dict(params)
        self.base = dict(params)
        self.save_settings()
        self.show_toast(f"SAVED TO P{i:02d}  {name}", 2)

    def write_user(self):
        try:
            tmp = USER_FILE + ".tmp"
            with open(tmp, "w") as f:
                json.dump({"version": 1, "slots": {str(k): v for k, v in sorted(self.user.items())}}, f, indent=1)
            os.replace(tmp, USER_FILE)
        except Exception as e:
            print("user presets not saved:", e, flush=True)
            self.show_toast(f"NOT SAVED: {e}", 3)

    def clear_slot(self):
        i = self.ui["preset"]
        if i not in self.user:
            self.show_toast("ONLY YOUR OWN PRESETS (16-127)" if i < FIRST_USER else "THIS SLOT IS EMPTY", 2)
            return

        def really():
            del self.user[i]
            self.write_user()
            self.load_preset(i, toast=False)
            self.show_toast(f"P{i:02d} CLEARED", 2)
        self.confirm(f"CLEAR P{i:02d}?", [self.user[i]["name"]],
                     lambda: self.confirm("SURE? IT CAN'T BE UNDONE", [f"P{i:02d} {self.user[i]['name']}"], really,
                                          yes="CLEAR"), yes="CLEAR")

    def save_settings(self):
        try:
            tmp = SETTINGS_FILE + ".tmp"
            with open(tmp, "w") as f:
                work = dict(self.work)
                if self.live_backup:                                   # LIVE starts off next time
                    work.update(self.live_backup)
                ui = dict(self.ui)
                if getattr(self, "keep_output", None):              # a USB card that wasn't there this time:
                    ui["output"] = self.keep_output                 # remembered for the next start
                if getattr(self, "keep_source", None):
                    ui["rec_source"] = self.keep_source
                json.dump({"version": VERSION, "ui": ui, "work": work}, f, indent=1)
            os.replace(tmp, SETTINGS_FILE)
        except Exception as e:
            print("settings not saved:", e, flush=True)
        self.save_t = 0.0

    def changed(self):
        self.save_t = self.save_t or time.time()
        self.dirty = True

    # ---------- samples
    def read_sample(self, rel):
        """(L, R, overview, cut) for a sample path relative to the ports folder; cached."""
        if rel in self.cache:
            return self.cache[rel]
        L, R, cut = load_wav(os.path.join(PORTS, rel))
        m = np.maximum(np.abs(L), np.abs(R))
        cols = np.array_split(m, COL_W - 4)
        ov = np.array([c.max() if len(c) else 0.0 for c in cols], np.float32)
        ov = ov / max(float(ov.max()), 1e-6)
        if len(self.cache) >= 4:
            self.cache.pop(next(iter(self.cache)))
        self.cache[rel] = (L, R, ov, cut)
        return self.cache[rel]

    def load_patch_sample(self, force=False):
        """Load the sound's layers (A = the main sample, B-D optional) into the engine, when they changed."""
        for li, key in enumerate(LAYER_KEYS):
            rel = self.patch.get(key, "") or ""
            if rel == self.cur_layers[li] and not force:
                continue
            self.cur_layers[li] = rel
            if not rel:
                self.engine.set_layer(li, None, None)
                self.overviews[li] = None
                continue
            t0 = time.time()
            try:
                L, R, ov, cut = self.read_sample(rel)
                self.engine.set_layer(li, L, R)
                self.overviews[li] = ov
                if li == 0:
                    self.sample_err = ""
                print(f"sample: layer {'ABCD'[li]} {rel} {len(L) / SR:.2f} s {'mono' if R is L else 'stereo'}"
                      f"{' (cut to 2 min)' if cut else ''} in {time.time() - t0:.2f} s", flush=True)
                if cut and hasattr(self, "toast"):
                    self.show_toast("SAMPLE CUT TO 2 MINUTES", 2.5)
            except Exception as e:
                print(f"sample: layer {'ABCD'[li]} {rel} not loaded: {e}", flush=True)
                if li == 0:
                    z = np.zeros(256, np.float32)
                    self.engine.set_layer(0, z, z)
                    self.sample_err = "NOT FOUND" if isinstance(e, FileNotFoundError) else "CAN'T READ"
                else:
                    self.engine.set_layer(li, None, None)
                self.overviews[li] = None
                if hasattr(self, "toast"):
                    self.show_toast(f"LAYER {'ABCD'[li]}: SAMPLE NOT FOUND: {os.path.basename(rel)}", 3)
        self.cur_sample = self.patch["sample"]
        self.overview = self.overviews[0]

    def open_browser(self, layer=0):
        items = list_samples()
        if layer:
            items = [("(NO SAMPLE: LAYER OFF)", "")] + items
        cur = self.patch[LAYER_KEYS[layer]]
        sel = next((i for i, (_, rel) in enumerate(items) if rel == cur), 0)
        self.browser = dict(items=items, sel=sel, layer=layer)
        self.dirty = True

    def browser_button(self, btn):
        b = self.browser
        n = len(b["items"])
        if btn == "b":
            self.browser = None
            return
        if not n:
            if btn == "a":
                self.browser = None
            return
        if btn in ("up", "down"):
            b["sel"] = (b["sel"] + (1 if btn == "down" else -1)) % n
        elif btn in ("l1", "r1"):
            b["sel"] = int(clamp(b["sel"] + (12 if btn == "r1" else -12), 0, n - 1))
        elif btn == "a":
            label, rel = b["items"][b["sel"]]
            self.browser = None
            self.choose_sample(rel, b.get("layer", 0))
        elif btn == "y":
            self.sample_menu(b["items"][b["sel"]][1])

    def own_sample(self, rel):
        return bool(rel) and (rel.startswith("brickdust/samples/user/") or rel.startswith("brickdust/samples/recordings/"))

    def refresh_browser(self, select=None):
        b = self.browser
        if b is None:
            return
        layer = b.get("layer", 0)
        items = list_samples()
        if layer:
            items = [("(NO SAMPLE: LAYER OFF)", "")] + items
        b["items"] = items
        idx = next((i for i, (_, r) in enumerate(items) if r == select), b["sel"])
        b["sel"] = int(clamp(idx, 0, max(0, len(items) - 1)))

    def sample_menu(self, rel):
        """Y in the browser: rename or delete one of your own samples (samples/user, your takes)."""
        if not self.own_sample(rel):
            self.show_toast("ONLY YOUR OWN: SAMPLES/USER AND TAKES", 2.5)
            return
        stem = os.path.splitext(os.path.basename(rel))[0]

        def rename():
            def done(new):
                d = os.path.dirname(rel)
                target = os.path.join(d, new + ".wav")
                n = 2
                while os.path.exists(os.path.join(PORTS, target)):
                    target = os.path.join(d, f"{new}_{n}.wav")
                    n += 1
                try:
                    os.rename(os.path.join(PORTS, rel), os.path.join(PORTS, target))
                except Exception as e:
                    self.show_toast(f"NOT RENAMED: {e}", 3)
                    return
                for k in LAYER_KEYS:                          # this sound and your presets follow the new name
                    if self.work.get(k) == rel:
                        self.work[k] = target
                    if self.base.get(k) == rel:
                        self.base[k] = target
                touched = False
                for u in self.user.values():
                    for k in LAYER_KEYS:
                        if u["params"].get(k) == rel:
                            u["params"][k] = target
                            touched = True
                if touched:
                    self.write_user()
                self.cache.pop(rel, None)
                self.cur_layers = [target if c == rel else c for c in self.cur_layers]
                self.cur_sample = self.work["sample"]
                self.changed()
                self.refresh_browser(target)
                self.show_toast(f"RENAMED TO {os.path.basename(target)}", 2)
            self.ask_name("RENAME SAMPLE", stem, done)

        def delete():
            def really():
                try:
                    os.remove(os.path.join(PORTS, rel))
                except Exception as e:
                    self.show_toast(f"NOT DELETED: {e}", 3)
                    return
                self.cache.pop(rel, None)
                self.refresh_browser()
                self.show_toast(f"DELETED {os.path.basename(rel)}", 2)
            self.confirm(f"DELETE {stem}?", ["THE FILE IS REMOVED FROM THE SD CARD."],
                         lambda: self.confirm("SURE? IT CAN'T BE UNDONE", [stem], really, yes="DELETE"), yes="DELETE")
        self.menu(stem, [("RENAME", rename), ("DELETE", delete), ("CANCEL", None)])

    def choose_sample(self, rel, layer=0):
        """A new sample for a layer of this sound: load it and find its ROOT (file name first, then by ear)."""
        p = self.patch
        p[LAYER_KEYS[layer]] = rel
        self.load_patch_sample()
        self.changed()
        if not rel:
            self.show_toast(f"LAYER {'ABCD'[layer]} OFF", 1.5)
            return
        if self.overviews[layer] is None:
            return
        root = root_from_name(rel)
        how = "FROM NAME"
        if root is None:
            root = detect_root(self.cache[rel][0])
            how = "DETECTED"
        if root is None:
            root, how = 60, "NOT FOUND, C4"
        p[ROOT_KEYS[layer]] = root
        tag = f"{'ABCD'[layer]}: " if layer else ""
        self.show_toast(f"{tag}{os.path.splitext(os.path.basename(rel))[0]}  ROOT {note_name(root)} {how}", 3)

    def detect_now(self, layer=0):
        rel = self.patch[LAYER_KEYS[layer]]
        if not rel or rel not in self.cache:
            self.show_toast("NO SAMPLE", 1.5)
            return
        r = detect_root(self.cache[rel][0])
        if r is None:
            self.show_toast("NO CLEAR PITCH: SET ROOT BY HAND", 2.5)
            return
        self.patch[ROOT_KEYS[layer]] = r
        self.changed()
        self.show_toast(f"ROOT DETECTED: {note_name(r)}", 2)

    # ---------- engine
    def engine_values(self):
        p, u = self.patch, self.ui
        v = {k: p[k] for k in PATCH_KEYS}
        m = getattr(self, "midi", None)
        v.update(tune=u["tune"], bend=m.bend * u["bendrange"] if m else 0.0, volume=u["volume"] ** 2,
                 hold=self.hold, sustain=self.sustain, wheel=max(m.wheel, m.touch) if m else 0.0,
                 bpm=u["bpm"], clock=u["clock"], gmax=GMAX_OPTS[u["gmax"]],
                 fxon=1 if (p["rev_type"] or p["gl_on"] or p["eq_on"] or p["mod_type"] or p["dly_type"]) else 0,
                 live=u["live"], freeze=u["freeze"], lfb=u["lfb"], lmix=u["lmix"], lback=u["lback"],
                 mon=1 if self.monitor_on() else 0, vmute=1 if self.rec_mute() else 0)
        return v

    def push(self):
        self.engine.push(self.engine_values())
        if hasattr(self, "fx"):
            self.fx.push(self.patch, self.engine.s.get("bpm") or self.ui["bpm"])

    def midi_note(self, n, on, vel=100):
        if on:
            self.engine.note_on(n, vel)
        else:
            self.engine.note_off(n)
        self.dirty = True

    def midi_all_off(self):
        self.engine.lib.eng_all_off(self.engine.h)

    def set_sustain(self, on):
        on = 1 if on else 0
        if on == self.sustain:
            return
        self.sustain = on
        self.push()
        if not on:
            self.engine.lib.eng_release_latched(self.engine.h)

    def set_hold(self, on):
        self.hold = 1 if on else 0
        self.push()
        if not self.hold:
            self.engine.lib.eng_release_latched(self.engine.h)
        self.show_toast("HOLD ON: NOTES KEEP PLAYING, A NEW CHORD REPLACES THEM" if self.hold else "HOLD OFF", 2.5)

    def clock_started(self):
        self.dirty = True

    def _audio_log(self):
        t0, last_key = time.time(), None
        while True:
            time.sleep(1.0)
            e, now = self.engine, time.time()
            buf = np.zeros(len(STATUS_KEYS), np.float32)
            e.lib.eng_status(e.h, buf.ctypes.data, len(buf))
            s = dict(zip(STATUS_KEYS, buf.tolist()))
            key = (int(s["play_open"]), e.text("eng_error"), int(s["underruns"]), e.text("eng_device"), int(s["ext"]))
            if now - t0 < 10 or key != last_key or int(now - t0) % 60 == 0:
                print(f"audio: out {key[3] or '-'} open={key[0]} buf={int(s['play_buffer'])} "
                      f"period={int(s['play_period'])} underruns={key[2]} rt={int(s['rt'])} "
                      f"peak={20 * math.log10(max(s['out_pk'], 1e-6)):.0f}dB cpu={s['load'] * 100:.0f}% "
                      f"voices={int(s['voices'])} grains={int(s['grains'])} bpm={s['bpm']:.1f} "
                      f"clock={'midi' if s['ext'] else 'int'} err='{key[1]}' midi={self.midi.devices}", flush=True)
                last_key = key

    # ---------- outputs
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

    def output_now(self):
        dev = self.engine.text("eng_device") if self.engine.threaded else ""
        for label, d in self.outputs:
            if d == dev:
                return label
        return "SDL" if not self.engine.threaded else ("-" if not dev else dev)

    # ---------- params
    def target(self, p):
        return self.ui if p.scope == "ui" else self.patch

    def sample_label(self):
        if self.ui.get("live"):
            return "LIVE INPUT"
        rel = self.patch["sample"]
        name = os.path.splitext(os.path.basename(rel))[0]
        return f"{name} ({self.sample_err})" if self.sample_err else name

    def value_text(self, p):
        if p.key == "dens" and int(self.patch.get("dmode", 0)) and not self.patch.get("sync"):
            return f"x{24 ** self.patch['dens']:.1f}"
        if p.key in ("dly_time", "mod_rate") and int(self.patch[p.key[:4] + "sync"]):
            q = NOTE_SYNC[int(self.patch[p.key[:4] + "sync"])][1]          # synced: what the tempo gives now
            bpm = self.engine.s.get("bpm") or self.ui["bpm"]
            return f"{60000 / bpm * q:.0f} ms" if p.key == "dly_time" else f"{bpm / 60 / q:.2f} Hz"
        if p.key == "monitor" and not (self.recorder.usb and self.recorder.source != "none"):
            return "USB only"
        if p.kind == "preset":
            i = self.ui["preset"]
            return f"P{i:02d}{'*' if self.edited else ''} {self.preset_name(i)}"
        if p.kind == "syncsw":
            return "On" if int(self.patch[p.key]) else "Off"
        if p.kind == "action" and p.key == "ccmap":
            return f"{len(self.ui['ccmap'])} CC" if self.ui["ccmap"] else "None"
        if p.kind == "action":
            if p.key == "record":
                r = self.recorder
                return "STOP (A)" if r.recording else "STARTING" if r.starting else "Press A"
            return "Press A"
        if p.kind == "source":
            return self.source_label(self.ui["rec_source"])
        if p.kind == "usbinput":
            return f"Input {self.input_number()}" if self.ui["rec_source"] not in ("internal", "none") else "-"
        if p.key == "rec_channel" and self.ui["rec_source"] == "internal":
            return "Mono"
        if p.kind == "output":
            return self.output_label()
        if p.kind == "sample":
            if p.key == "sample":
                return self.sample_label()
            rel = self.patch.get(p.key, "")
            if not rel:
                return "Off"
            li = LAYER_KEYS.index(p.key)
            return os.path.splitext(os.path.basename(rel))[0] + ("" if self.overviews[li] is not None else " (?)")
        if p.kind == "root" and p.key != "root" and not self.patch.get(LAYER_KEYS[ROOT_KEYS.index(p.key)]):
            return "-"
        if p.kind == "shift":
            return dict(SHIFTS).get(int(self.patch["rev_shift"]), f"{int(self.patch['rev_shift']):+d} st")
        if p.kind == "events":
            return f"{bin(glitch_mask(self.patch)).count('1')} of {NUM_GLITCH}"
        if p.key == "gl_rate" and int(self.patch["gl_sync"]):
            return f"{NOTE_SYNC[int(self.patch['gl_sync'])][0]} sync"
        if p.kind == "freq" and p.key.startswith("l") and p.key.endswith("rate") and int(self.patch[p.key[:2] + "sync"]):
            return "Synced"
        v = self.target(p)[p.key]
        if p.kind == "enum":
            return p.opts[int(v)]
        if p.kind == "octave":
            for name, semis in OCTAVES:
                if semis == int(v):
                    return name
            return f"{int(v):+d} st"
        if p.key == "latency":
            return f"{p.opts[v]}  {LATENCY_FRAMES[v] / SR * 1000:.0f} ms"
        return p.fmt(v)

    def adjust(self, p, direction, fine):
        if p.kind == "action":
            return
        if p.kind == "preset":
            self.step_preset(direction)
            return
        if p.kind == "syncsw":
            d = self.patch
            cur = int(d[p.key])
            if direction > 0 and not cur:
                d[p.key] = self.sync_last.get(p.key, 4)
            elif direction < 0 and cur:
                self.sync_last[p.key] = cur
                d[p.key] = 0
            self.changed()
            return
        if p.kind == "source":
            self.keep_source = None                                  # you chose: that is what is saved
            ids = (["internal"] if internal_mic_available() else []) + [c for c, _ in capture_cards()]
            if not ids or self.recorder.recording:
                return
            cur = self.ui["rec_source"]
            i = ids.index(cur) if cur in ids else 0
            new = ids[clamp(i + direction, 0, len(ids) - 1)]
            if new != cur:
                self.ui["rec_source"] = new
                devs = capture_devices(new) if new != "internal" else []
                last = self.ui["rec_inputs"].get(new)                  # each card keeps its last input
                self.ui["rec_input"] = last if last in devs else (devs[0] if devs else 0)
                self.apply_rec_source()
                self.changed()
            return
        if p.kind == "usbinput":
            src = self.ui["rec_source"]
            devs = capture_devices(src) if src != "internal" else []
            if len(devs) > 1 and not self.recorder.recording:
                cur = self.ui["rec_input"]
                i = devs.index(cur) if cur in devs else 0
                self.ui["rec_input"] = devs[clamp(i + direction, 0, len(devs) - 1)]
                self.ui["rec_inputs"][src] = self.ui["rec_input"]
                self.apply_rec_source()
                self.changed()
            return
        if p.kind == "sample":
            li = LAYER_KEYS.index(p.key)
            rels = ([""] if li else []) + [r for _, r in list_samples()]
            if not rels:
                return
            cur = self.patch[p.key]
            i = rels.index(cur) if cur in rels else -1
            i = int(clamp(i + direction, 0, len(rels) - 1))
            if rels[i] != cur:
                self.choose_sample(rels[i], li)
            return
        if p.kind == "shift":
            vals = [v for v, _ in SHIFTS]
            cur = int(self.patch["rev_shift"])
            i = vals.index(cur) if cur in vals else 0
            self.patch["rev_shift"] = vals[clamp(i + direction, 0, len(vals) - 1)]
            self.changed()
            return
        if p.kind == "events":
            return
        if p.kind == "freq":
            d = self.patch
            if p.key == "gl_rate" and int(d["gl_sync"]):
                d["gl_sync"] = int(clamp(int(d["gl_sync"]) - direction, 1, len(NOTE_SYNC) - 1))
            elif p.key.endswith("rate") and p.key.startswith("l") and int(d[p.key[:2] + "sync"]):
                k = p.key[:2] + "sync"
                d[k] = int(clamp(int(d[k]) + direction, 1, len(LFO_SYNCS) - 1))
            else:
                d[p.key] = float(clamp(d[p.key] * (1 + p.step) ** (direction * (0.25 if fine else 1)), p.lo, p.hi))
            self.changed()
            return
        if p.kind == "output":
            self.keep_output = None
            names = [d for _, d in self.outputs]
            i = names.index(self.ui["output"]) if self.ui["output"] in names else 0
            i = clamp(i + direction, 0, len(names) - 1)
            if names[i] != self.ui["output"]:
                self.ui["output"] = names[i]
                self.engine.set_output(names[i])
                print(f"output: {self.outputs[i][0]} = {names[i]}", flush=True)
                self.changed()
            return
        d = self.target(p)
        v = d[p.key]
        if p.kind == "enum":
            v = clamp(int(v) + direction, 0, len(p.opts) - 1)
        elif p.kind == "octave":
            steps = [s for _, s in OCTAVES]
            i = steps.index(int(v)) if int(v) in steps else 2
            v = steps[clamp(i + direction, 0, len(steps) - 1)]
        elif p.kind == "root":
            v = int(clamp(int(v) + direction, p.lo, p.hi))
        elif p.kind == "time":
            v = v * 1.12 ** (direction * (0.3 if fine else 1))
            v = round(clamp(v, p.lo, p.hi), 4)
        else:
            step = p.step * (0.1 if fine and p.step < 1 else 1)
            v = round(clamp(v + direction * step, p.lo, p.hi), 6)
            if p.step >= 1:
                v = int(v)
        d[p.key] = v
        if p.key == "latency" and self.engine.threaded:
            self.engine.lib.eng_set_buffer(self.engine.h, LATENCY_FRAMES[v])
        elif p.key == "display":
            self.lcd = self.make_lcd()
        elif p.key == "rec_channel":
            self.recorder.channel = int(v)
        elif p.key == "live":
            self.apply_live()
        elif p.key == "freeze":
            self.push()
        self.changed()

    def start_learn(self, p):
        """B on a value: MIDI learn. The next knob or slider you move on the MIDI controller turns it."""
        if self.learn == p.key:
            self.learn = None
            self.show_toast("MIDI LEARN CANCELLED", 1.5)
            return
        if p.kind not in LEARN_KINDS:
            self.show_toast("NO MIDI LEARN HERE", 1.5)
            return
        self.learn = p.key
        self.show_toast(f"LEARN {p.label.upper()}: MOVE A KNOB (B = CANCEL)", 30)

    def cc_set(self, key, v):
        """A learned CC (0..1) sets the value, over the whole range of the row."""
        p = ALL_PARAMS.get(key)
        if p is None:
            return
        d = self.target(p)
        if p.kind == "lin":
            x = p.lo + (p.hi - p.lo) * v
        elif p.kind in ("freq", "time"):
            x = p.lo * (p.hi / p.lo) ** v
        elif p.kind in ("enum", "syncsw"):
            x = int(round(v * (len(p.opts) - 1)))
        elif p.kind == "octave":
            x = [s_ for _, s_ in OCTAVES][int(round(v * (len(OCTAVES) - 1)))]
        elif p.kind == "root":
            x = int(round(v * 127))
        else:
            return
        d[key] = x
        if key in ("live",):
            self.apply_live()
        elif key == "freeze":
            self.push()
        self.changed()

    def ccmap_menu(self):
        n = len(self.ui["ccmap"])
        if not n:
            self.show_toast("NO MIDI CC LEARNED YET (B ON A VALUE)", 2.5)
            return
        lines = [", ".join(f"CC{c}" for c in sorted(self.ui["ccmap"], key=int)[:6])]

        def clear():
            self.ui["ccmap"] = {}
            self.changed()
            self.show_toast("MIDI MAP CLEARED", 1.5)
        self.confirm(f"CLEAR ALL {n} MIDI CC?", lines, clear, yes="CLEAR")

    def do_action(self, key):
        if key == "record":
            self.toggle_record()
        elif key == "saveas":
            self.save_flow()
        elif key == "clear":
            self.clear_slot()
        elif key == "ccmap":
            self.ccmap_menu()

    # ---------- recording (BrickSampler's recorder): every take gets a name, then loads into this sound
    def source_label(self, cid):
        """A USB source is just "USB" on screen (numbered when there are several); the card name is in log.txt."""
        if cid == "internal":
            return "Internal mic"
        if cid == "none":
            return "No input"
        ids = [c for c, _ in capture_cards()]
        if cid not in ids:
            return "USB (off)"
        return "USB" if len(ids) == 1 else f"USB {ids.index(cid) + 1}"

    def input_number(self):
        src = self.ui["rec_source"]
        devs = capture_devices(src) if src != "internal" else []
        cur = self.ui["rec_input"]
        return devs.index(cur) + 1 if cur in devs else 1

    def apply_rec_source(self):
        self.recorder.set_source(self.ui["rec_source"], self.ui["rec_channel"], self.ui["rec_input"])
        if self.ui["live"] and not self.recorder.usb:
            self.ui["live"] = 0
            self.apply_live()
        elif self.ui["live"] and use_alsa_tools():
            self.recorder.open_async()
        if PAGES[self.page] == "REC":
            self.page_opened()

    def page_opened(self):
        """REC page: a USB input opens at once (live meter); a USB card plugged in since replaces 'No input'."""
        if PAGES[self.page] != "REC":
            return
        if self.ui["rec_source"] == "none":
            cards = capture_cards()
            if cards:
                self.ui["rec_source"] = cards[0][0]
                devs = capture_devices(cards[0][0])
                last = self.ui["rec_inputs"].get(cards[0][0])
                self.ui["rec_input"] = last if last in devs else (devs[0] if devs else 0)
                self.recorder.set_source(self.ui["rec_source"], self.ui["rec_channel"], self.ui["rec_input"])
        r = self.recorder
        if r.dev is None and not r.recording:
            if r.source == "none":
                r.error = "CONNECT A USB AUDIO DEVICE"
            elif r.usb and use_alsa_tools():
                r.open_async()
            elif not r.usb:
                r.open()

    def restore_usb(self):
        """After the start: the USB output and input you used last time, if they are connected."""
        names = []
        try:
            self.outputs = [("INTERNAL", BRICK_OUT)] + usb_outputs()
            self.outputs_t = time.time()
        except Exception as e:
            print("usb check:", e, flush=True)
        found = []
        out = self.want_output
        if out != BRICK_OUT and out in [d for _, d in self.outputs]:
            self.engine.set_output(out)
            self.ui["output"] = out
            found.append(next(l for l, d in self.outputs if d == out))
            print(f"output: back on {out}", flush=True)
        else:
            if out != BRICK_OUT:
                print(f"output: saved {out} not found, staying on the internal output", flush=True)
                self.keep_output = out
            self.ui["output"] = BRICK_OUT
        src = self.want_source
        cards = capture_cards() if src not in ("internal", "none") or not internal_mic_available() else []
        ids = [c for c, _ in cards]
        if src not in ("internal", "none") and src in ids:
            pass
        elif src == "internal" and internal_mic_available():
            pass
        else:
            if src not in ("internal", "none"):
                print(f"rec: saved source {src} not found", flush=True)
                self.keep_source = src
            src = "internal" if internal_mic_available() else (ids[0] if ids else "none")
        self.ui["rec_source"] = src
        if src not in ("internal", "none"):
            found.append("IN " + dict(cards).get(src, src).upper()[:12])
        self.apply_rec_source()
        if found:
            self.show_toast("USB: " + ", ".join(found), 2.5)

    def monitor_on(self):
        """REC monitor: the USB input goes to the output while on REC or recording (not in LIVE, not the internal mic)."""
        r = getattr(self, "recorder", None)
        if r is None or not self.ui.get("monitor") or self.ui.get("live") or not r.usb or r.source == "none":
            return False
        return PAGES[getattr(self, "page", 0)] == "REC" or r.recording or r.starting

    def rec_mute(self):
        """On the REC page (and while recording) BrickDust's own notes are silent: you hear only the source
        you record (user, 2026-12-29). The trim preview is not affected."""
        r = getattr(self, "recorder", None)
        if r is None:
            return False
        return PAGES[getattr(self, "page", 0)] == "REC" or bool(r.recording or r.starting)

    def shown_pages(self):
        """LAYER is hidden in LIVE (user, 2026-12-17)."""
        if self.ui.get("live"):
            return [i for i, n in enumerate(PAGES) if n != "LAYER"]
        return list(range(len(PAGES)))

    def page_params(self, name):
        if name == "GRAIN":
            return _flat(GRAIN_COLS_LIVE if self.ui.get("live") else GRAIN_COLS_SAMPLE)
        return PAGE_PARAMS[name]

    def apply_live(self, defaults=True):
        """LIVE on: the grains play on the USB input (needs a USB source). Off: back to the samples.
        Turned on by hand it sets the LIVE defaults; from a LIVE preset (defaults=False) the preset's own values stay."""
        r = self.recorder
        if self.ui["live"]:
            if not r.usb or r.source == "none" or use_alsa_tools() and r.source not in [c for c, _ in capture_cards()]:
                self.ui["live"] = 0
                self.show_toast("LIVE NEEDS A USB INPUT: SET SOURCE FIRST", 3)
                return
            self.push()
            if r.dev is None and not r.recording:
                try:
                    r.open_async() if use_alsa_tools() else r.open()
                except Exception as e:
                    r.error = f"INPUT: {e}"[:60]
            if defaults:
                self.live_backup = {k: self.work.get(k) for k in LIVE_DEFAULTS}
                self.work.update(LIVE_DEFAULTS)
                self.ui.update(LIVE_UI_DEFAULTS)
            self.push()
            if PAGES[self.page] == "LAYER":
                self.page = 0
            self.engine.lib.eng_live_voice(self.engine.h, 0)          # the always-on voice takes the new root
            self.engine.lib.eng_live_voice(self.engine.h, 1)
            self.sel[0] = 0
            self.show_toast("LIVE: THE GRAINS PLAY ON THE INPUT", 2)
        else:
            self.ui["freeze"] = 0
            if self.live_backup:                                       # the sound you had before LIVE
                self.work.update(self.live_backup)
                self.live_backup = None
            self.push()
            self.engine.lib.eng_live_voice(self.engine.h, 0)
            self.sel[0] = 0
            self.show_toast("LIVE OFF: BACK TO THE SAMPLES", 2)

    def live_watch(self):
        """LIVE: if the USB input stops (the card resets or is unplugged), open it again when it is back."""
        r = self.recorder
        if not self.ui.get("live") or r.recording or r.starting or not use_alsa_tools():
            self.live_lost = False
            return
        if r.dev is not None:
            if self.live_lost:
                self.live_lost = False
                self.show_toast("USB INPUT BACK", 2)
            return
        now = time.time()
        if not self.live_lost:
            self.live_lost = True
            self.live_retry = 0.0
            self.show_toast("USB INPUT LOST: RECONNECTING...", 3)
        if now - self.live_retry > 1.5:
            self.live_retry = now
            if r.source in [c for c, _ in capture_cards()]:
                r.open_async()

    def live_x(self, pos):
        """Where the live grains read in the buffer picture (0 = oldest on the left, 1 = now on the right)."""
        have = max(0.05, min(16.0, self.engine.s.get("live_len", 0.0)) - 2.0)
        lb = clamp(self.ui["lback"] + pos - self.patch["pos"], 0, 1)
        return clamp(1.0 - (lb * lb * have + 0.005) / 16.0, 0, 1)

    def output_is_console(self):
        dev = self.engine.text("eng_device") if self.engine.threaded else ""
        return self.engine.threaded and (dev in ("", BRICK_OUT) or dev.startswith("hw:0") or dev.startswith("plughw:0"))

    def toggle_record(self):
        r = self.recorder
        if r.starting:
            return
        if r.recording:
            x = r.stop()
            self.rec_full = False
            if x is None or len(x) < SR * 0.05:
                self.show_toast(("NO AUDIO: " + r.error) if r.error else "NO AUDIO" if x is None else "RECORDING TOO SHORT", 4)
                return
            self.finish_take(x, list(r.peaks))
            return
        if r.source == "none":
            self.show_toast("CONNECT A USB AUDIO DEVICE", 3)
            return
        r.out = EngineOut(self.engine) if (not r.usb and self.output_is_console()) else None
        r.max_frames = MAX_SAMPLE_S * SR
        r.start_async()

    def rec_dir(self):
        return os.path.join(PORTS, REC_DIR_REL)

    def next_name(self, prefix, existing):
        nums = [int(m.group(1)) for n in existing for m in [re.match(rf"{prefix}_(\d+)$", n)] if m]
        return f"{prefix}_{(max(nums) + 1) if nums else 1:03d}"

    def finish_take(self, x, peaks):
        """After a take: the TRIM editor first (cut the silence at the start and the end), then the name."""
        self.last_take_peaks = list(peaks)
        mono = x if x.ndim == 1 else x.mean(axis=1)
        env = np.abs(mono)
        cols = 248
        ov = np.array([c.max() if len(c) else 0.0 for c in np.array_split(env, cols)], np.float32)
        ov = ov / max(float(ov.max()), 1e-6)
        self.dialog = dict(kind="trim", x=x, mono=np.ascontiguousarray(mono, np.float32), ov=ov, st=0.0, en=1.0, m=0)
        self.dirty = True

    def trim_cut(self, d):
        """The kept part, with 5 ms fades at the cuts so they never click."""
        n = len(d["x"])
        a, b = int(d["st"] * n), int(d["en"] * n)
        y = np.array(d["x"][a:b], np.float32, copy=True)
        f = min(int(0.005 * SR), len(y) // 2)
        if f > 1:
            ramp = np.linspace(0, 1, f, dtype=np.float32)
            if y.ndim == 2:
                y[:f] *= ramp[:, None]
                y[-f:] *= ramp[::-1, None]
            else:
                y[:f] *= ramp
                y[-f:] *= ramp[::-1]
        return y

    def trim_auto(self, d):
        """Y: find the sound: from the first to the last 5 ms above -36 dB of the loudest part (RMS, so room
        noise stays out), with a 10 ms margin."""
        m = d["mono"]
        hop = 240
        nh = len(m) // hop
        if nh < 2:
            return
        env = np.sqrt((m[:nh * hop].reshape(nh, hop).astype(np.float64) ** 2).mean(axis=1))
        if env.max() <= 0:
            return
        on = np.flatnonzero(env > env.max() * 0.016)
        if not len(on):
            return
        n = len(m)
        d["st"] = clamp((on[0] * hop - 0.01 * SR) / n, 0, 1)
        d["en"] = clamp(((on[-1] + 1) * hop + 0.01 * SR) / n, 0, 1)
        self.show_toast("TRIMMED TO THE SOUND", 1.5)

    def trim_next(self, d):
        self.engine.preview(None)
        y = self.trim_cut(d)
        if len(y) < SR * 0.05:
            self.show_toast("TOO SHORT: MOVE THE MARKERS", 2)
            return
        existing = [os.path.splitext(os.path.basename(p))[0] for p in glob.glob(os.path.join(self.rec_dir(), "*.wav"))]
        default = self.next_name("DUST", existing)
        back_to = dict(d)

        def discard():
            def back():
                self.ask_name("NAME THE TAKE", default, lambda n: self.save_take(y, n), cancel=("DISCARD", discard))
            self.confirm("DISCARD THIS TAKE?", ["THE RECORDING IS LOST."], lambda: self.show_toast("TAKE DISCARDED"),
                         on_no=back, yes="DISCARD")
        self.ask_name("NAME THE TAKE", default, lambda n: self.save_take(y, n), cancel=("DISCARD", discard))
        self.dialog["back"] = back_to

    def trim_button(self, btn):
        d = self.dialog
        n = len(d["mono"])
        if btn in ("left", "right"):
            held = time.time() - self.held.get(btn, (time.time(), 0))[0]
            step = max(0.001, 0.0005 * SR / max(n, 1) * 10) if held < 0.6 else 0.01   # ~5 ms, then 1% steps
            step = max(step, 1.0 / max(n, 1))
            k = "st" if d["m"] == 0 else "en"
            v = d[k] + (step if btn == "right" else -step)
            gap = 0.05 * SR / max(n, 1)
            d[k] = clamp(v, 0, d["en"] - gap) if k == "st" else clamp(v, d["st"] + gap, 1)
        elif btn in ("up", "down", "l1", "r1"):
            d["m"] = 1 - d["m"]
        elif btn == "y":
            self.trim_auto(d)
        elif btn == "x":
            if self.engine.lib.eng_preview_pos(self.engine.h) >= 0:
                self.engine.preview(None)
            else:
                a = int(d["st"] * n)
                d["pv_from"] = a
                self.engine.preview(self.trim_cut(dict(d, x=d["mono"])))
        elif btn in ("a", "start"):
            self.trim_next(d)
        elif btn == "b":
            self.engine.preview(None)
            keep = dict(d)

            def back():
                self.dialog = keep
            self.confirm("DISCARD THIS TAKE?", ["THE RECORDING IS LOST."], lambda: self.show_toast("TAKE DISCARDED"),
                         on_no=back, yes="DISCARD")

    def draw_trim(self):
        L = self.lcd
        d = self.dialog
        n = len(d["mono"])
        L.erase(0, 15, LCD_W, LCD_H - 15)
        L.text(2, 19, "TRIM THE TAKE")
        L.rtext(254, 19, f"{(d['en'] - d['st']) * n / SR:.2f} S KEPT")
        bx, by, bw, bh = 2, 41, 252, 66
        L.frame(bx, by, bw, bh)
        iw, cy = bw - 4, by + bh // 2
        ov = d["ov"]
        cols = np.interp(np.linspace(0, len(ov) - 1, iw), np.arange(len(ov)), ov)
        hh = np.rint(cols * (bh // 2 - 4)).astype(int)
        xs, xe = bx + 2 + int(d["st"] * (iw - 1)), bx + 2 + int(d["en"] * (iw - 1))
        for i in range(iw):                                   # kept part solid, cut part dotted
            x = bx + 2 + i
            if xs <= x <= xe:
                L.lit[cy - hh[i]:cy + hh[i] + 1, x] = True
            else:
                L.lit[cy - hh[i]:cy + hh[i] + 1:2, x] = True
        L.hline(bx + 2, cy, iw, dotted=True)
        for k, (mx, tag) in enumerate(((xs, "S"), (xe, "E"))):   # markers: a gap each side so they show on sound
            act = d["m"] == k
            L.erase(mx - 1, by + 1, 3 + (1 if act else 0), bh - 2)
            L.vline(mx, by + 1, bh - 2)
            if act:
                L.vline(mx + (1 if k == 0 else -1), by + 1, bh - 2)
            fx = clamp(mx - 4, 0, LCD_W - 9)
            (L.bar if act else L.frame)(fx, 30, 9, 10)
            L.text(fx + 2, 32, tag, inv=act)
            L.vline(mx, 40, 1)
        pp = self.engine.lib.eng_preview_pos(self.engine.h)
        if pp >= 0:                                           # the preview playing
            px = bx + 2 + int((d.get("pv_from", 0) + pp) / max(n, 1) * (iw - 1))
            L.vline(px, by + 1, bh - 2, dotted=True)
        # lens: half a second around the marker you move
        ly, lh = 110, 30
        L.frame(bx, ly, bw, lh)
        mpos = d["st"] if d["m"] == 0 else d["en"]
        c = int(mpos * n)
        span = int(0.5 * SR)
        a = int(clamp(c - span // 2, 0, max(0, n - span)))
        seg = np.abs(d["mono"][a:a + span])
        if len(seg) >= iw:
            k2 = len(seg) // iw
            v = seg[:k2 * iw].reshape(iw, k2).max(axis=1)
            v = v / max(float(np.abs(d["mono"]).max()), 1e-6)
            h2 = np.rint(np.clip(v, 0, 1) * (lh // 2 - 3)).astype(int)
            L.columns(bx + 2, ly + lh // 2 - h2, ly + lh // 2 + h2)
            L.vline(bx + 2 + int((c - a) / span * (iw - 1)), ly + 1, lh - 2)
        L.text(4, 144, f"START {d['st'] * n / SR:.2f} S")
        L.rtext(252, 144, f"END {d['en'] * n / SR:.2f} S")
        L.hline(0, 155, LCD_W, dotted=True)
        if self.last_input == "pad":
            hints = ["L/R MOVE  UP/DOWN START/END  Y AUTO", "X LISTEN   A NEXT (NAME)   B DISCARD"]
        else:
            hints = ["ARROWS MOVE/SWITCH   SHIFT AUTO", "SPACE LISTEN   ENTER NEXT   ESC DISCARD"]
        for i, h in enumerate(hints):
            L.ctext(128, 160 + i * 11, h)

    def events_button(self, btn):
        d = self.dialog
        i = d["idx"]
        if btn == "left":
            d["idx"] = (i - 1) % NUM_GLITCH
        elif btn == "right":
            d["idx"] = (i + 1) % NUM_GLITCH
        elif btn == "up":
            d["idx"] = i - EV_COLS if i - EV_COLS >= 0 else i
        elif btn == "down":
            d["idx"] = i + EV_COLS if i + EV_COLS < NUM_GLITCH else i
        elif btn == "a":
            self.patch["gl_events"] = glitch_mask(self.patch) ^ (1 << i)
            self.changed()
        elif btn == "y":
            self.patch["gl_events"] = 0 if glitch_mask(self.patch) == GL_ALL else GL_ALL
            self.changed()
        elif btn in ("b", "start"):
            self.dialog = None

    def draw_events(self):
        L = self.lcd
        d = self.dialog
        L.erase(0, 15, LCD_W, LCD_H - 15)
        m = glitch_mask(self.patch)
        L.text(2, 19, "GLITCH EVENTS")
        L.rtext(254, 19, f"{bin(m).count('1')} ON")
        L.hline(0, 29, LCD_W, dotted=True)
        bw, bh = 48, 20
        ev_now = self.fx.status()
        for i in range(NUM_GLITCH):
            bx, by = 4 + (i % EV_COLS) * (bw + 2), 34 + (i // EV_COLS) * (bh + 2)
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
            lines = [name] if L.width(name) <= bw - 6 else name.split(" ")
            for k, ln in enumerate(lines):
                L.ctext(bx + bw // 2, by + bh // 2 - 3 - (len(lines) - 1) * 4 + k * 8, ln, inv=on)
            if ev_now == i + 1:
                (L.erase if on else L.fill)(bx + bw - 7, by + 3, 4, 4)
        L.hline(0, 123, LCD_W, dotted=True)
        L.ctext(128, 128, L.fit(GLITCH_NAMES[d["idx"] + 1] + ": " + GLITCH_HELP[d["idx"] + 1], 252))
        L.ctext(128, 141, "A ON/OFF   Y ALL/NONE   B DONE")
        L.ctext(128, 154, "IT PICKS AT RANDOM AMONG THE ONES ON")
        if not m:
            L.ctext(128, 168, "ALL OFF: THE GLITCH STAYS LIVE")

    def save_take(self, x, name):
        d = self.rec_dir()
        path, n = os.path.join(d, name + ".wav"), 2
        while os.path.exists(path):
            path = os.path.join(d, f"{name}_{n}.wav")
            n += 1
        try:
            save_wav(path, x)
        except Exception as e:
            print("take not saved:", e, flush=True)
            self.show_toast(f"NOT SAVED: {e}", 4)
            return
        print(f"rec: saved {path} ({len(x) / SR:.2f} s, {'stereo' if x.ndim == 2 else 'mono'})", flush=True)
        self.choose_sample(os.path.relpath(path, PORTS))           # loads it here and finds its root note

    # ---------- dialogs: on-screen keyboard and yes / no (as in BrickSampler)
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

    def dialog_button(self, btn):
        d = self.dialog
        self.dirty = True
        if d["kind"] == "trim":
            self.trim_button(btn)
            return
        if d["kind"] == "events":
            self.events_button(btn)
            return
        if d["kind"] == "slots":
            self.slots_button(btn)
            return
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
                elif key == "SPACE":
                    if len(d["text"]) < d.get("max", NAME_MAX):
                        d["text"] += " "
                elif key == "OK":
                    self.keyboard_ok()
                elif key == d["cancel_label"]:
                    self._close_dialog_and(d["on_cancel"])
                elif len(d["text"]) < d.get("max", NAME_MAX):
                    d["text"] += key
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

    def keyboard_ok(self):
        d = self.dialog
        name = self.clean(d["text"], d.get("space"), d.get("max", NAME_MAX)).strip()
        if not name:
            self.show_toast("TYPE A NAME FIRST")
            return
        self._close_dialog_and(d["on_ok"], name)

    def dialog_key(self, ev):
        """Computer keyboard while a dialog is open: type the name directly."""
        d = self.dialog
        k = ev.key
        if d["kind"] == "keyboard":
            if k in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.keyboard_ok()
            elif k == pygame.K_ESCAPE:
                self._close_dialog_and(d["on_cancel"])
            elif k == pygame.K_BACKSPACE:
                d["text"] = d["text"][:-1]
            elif k in (pygame.K_UP, pygame.K_DOWN, pygame.K_LEFT, pygame.K_RIGHT):
                self.dialog_button({pygame.K_UP: "up", pygame.K_DOWN: "down", pygame.K_LEFT: "left",
                                    pygame.K_RIGHT: "right"}[k])
            else:
                ch = (ev.unicode or "").upper()
                if not d.get("space"):
                    ch = ch.replace(" ", "_")
                if ch and ch in (NAME_CHARS_P if d.get("space") else NAME_CHARS) and len(d["text"]) < d.get("max", NAME_MAX):
                    d["text"] += ch
        elif d["kind"] in ("trim", "events", "slots", "menu"):
            m = {pygame.K_LEFT: "left", pygame.K_RIGHT: "right", pygame.K_UP: "up", pygame.K_DOWN: "down",
                 pygame.K_s: "start",
                 pygame.K_RETURN: "a", pygame.K_KP_ENTER: "a", pygame.K_z: "a", pygame.K_ESCAPE: "b",
                 pygame.K_x: "b", pygame.K_SPACE: "x", pygame.K_LSHIFT: "y", pygame.K_RSHIFT: "y"}
            if k in m:
                self.dialog_button(m[k])
        else:
            if k in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_z):
                self.dialog_button("a")
            elif k in (pygame.K_ESCAPE, pygame.K_x, pygame.K_BACKSPACE):
                self.dialog_button("b")
        self.dirty = True

    def draw_dialog(self):
        L = self.lcd
        d = self.dialog
        if d["kind"] == "trim":
            self.draw_trim()
            return
        if d["kind"] == "events":
            self.draw_events()
            return
        if d["kind"] == "slots":
            self.draw_slots()
            return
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

    def draw_rec_panel(self):
        """REC: status, where it records from, the input level, the take, and where takes go."""
        L = self.lcd
        r = self.recorder
        x, w = 131, COL_W
        L.text(x, 18, "RECORDER")
        L.hline(x + L.width("RECORDER") + 2, 24, w - L.width("RECORDER") - 2, dotted=True)
        L.frame(x, 29, w, 22)
        if r.recording:
            if int(time.time() * 2) % 2 == 0:
                L.fill(x + 4, 35, 10, 10)
            else:
                L.frame(x + 4, 35, 10, 10)
            L.text(x + 19, 37, f"REC {r.frames / SR:5.1f} S")
        else:
            status = ("CONNECTING..." if r.starting and r.usb else "STARTING MIC..." if r.starting
                      else "READY" if (r.dev is not None or r.half_duplex)
                      else (r.error or "INPUT UNAVAILABLE") if r.error else "PRESS A TO OPEN")
            L.frame(x + 4, 35, 10, 10)
            L.text(x + 19, 37, L.fit(status, w - 22))
        if self.ui.get("live") and not r.recording:
            L.erase(x + 1, 30, w - 2, 20)
            L.bar(x + 4, 35, 10, 10)
            L.text(x + 19, 37, L.fit("LIVE" + (" - FREEZE" if self.ui.get("freeze") else "") if r.dev is not None or not use_alsa_tools()
                                     else (r.error or "OPENING THE INPUT..."), w - 22))
        src = self.source_label(r.source)
        if r.usb and r.source != "none":
            src += f" IN {self.input_number()} " + ("STEREO" if r.channel == 3 else "CH " + REC_CHANNELS[r.channel])
        L.text(x, 55, L.fit("FROM " + src, w))
        db_ = 20 * math.log10(max(r.level, 1e-5))                    # input level
        fr = clamp((db_ + 60) / 60, 0, 1)
        L.frame(x, 66, w, 7)
        L.fill(x + 2, 68, int((w - 4) * fr), 3)
        peaks = r.peaks if r.recording else self.last_take_peaks     # the take (now or the last one)
        wy, wh, ww = 77, 42, w
        L.frame(x, wy, ww, wh)
        mid = wy + wh // 2
        L.hline(x + 2, mid, ww - 4, dotted=True)
        if peaks:
            arr = np.array(peaks)
            iw = ww - 4
            total = max(len(arr), int(4 * SR / 512)) if r.recording else len(arr)
            pad = np.zeros(max(total, iw))
            pad[:len(arr)] = arr
            vals = np.maximum.reduceat(pad, np.linspace(0, len(pad), iw + 1).astype(int)[:-1])
            if not r.recording:
                vals = vals / max(1e-4, float(arr.max()))
            a = np.rint(np.minimum(vals, 1.0) * (wh // 2 - 3)).astype(int)
            L.columns(x + 2, mid - a, mid + a)
        if not r.usb and r.source != "none" and self.output_is_console():
            info = ["THE SOUND STOPS", "WHILE THE MIC", "RECORDS: THE CONSOLE", "CAN'T DO BOTH."]
        else:
            info = ["TAKES GO TO SAMPLES/", "RECORDINGS AND LOAD", "HERE; THE ROOT IS", "FOUND. MAX 2 MIN."]
        for i, line in enumerate(info):
            L.text(x, 125 + i * 11, L.fit(line, w))

    def show_toast(self, msg, secs=2.0):
        self.dirty = True
        self.toast = (msg, time.time() + secs)

    # ---------- buttons
    def press(self, btn):
        now = time.time()
        self.held[btn] = (now, now + 0.32)
        if btn == "select":
            self.select_used = False
        elif "select" in self.held:
            self.select_used = True
        self.on_button(btn)

    def release_btn(self, btn):
        t0 = self.held.pop(btn, (time.time(), 0))[0]
        self.dirty = True
        if btn in self.pad_notes:
            self.engine.note_off(self.pad_notes.pop(btn))
        if btn == "select":
            if not self.select_used and time.time() - t0 < 0.45 and self.play:
                self.set_play(False)
            self.select_used = False

    def repeat_buttons(self):
        if self.play and self.dialog is None:
            return
        now = time.time()
        for btn in ("up", "down", "left", "right"):
            if btn in self.held:
                t0, tn = self.held[btn]
                if now >= tn:
                    self.held[btn] = (t0, tn + 0.055)
                    self.on_button(btn, repeat=True)

    def move_xy(self, dt):
        """PLAY: D-pad held or the stick moves the point. X = position, Y = density (size when synced)."""
        dx = (1 if "right" in self.held else 0) - (1 if "left" in self.held else 0)
        dy = (1 if "up" in self.held else 0) - (1 if "down" in self.held else 0)
        ax, ay = self.axes.get(0, 0.0), self.axes.get(1, 0.0)
        if abs(ax) > 0.15:
            dx += ax
        if abs(ay) > 0.15:
            dy -= ay
        if not dx and not dy:
            return
        dt = min(dt, 0.1)
        p = self.patch
        if p.get("stick"):                                   # LAYER > PLAY XY = Vector: the stick mixes the layers
            p["vx"] = round(clamp(p["vx"] + dx * XY_SPEED * dt, 0, 1), 4)
            p["vy"] = round(clamp(p["vy"] - dy * XY_SPEED * dt, 0, 1), 4)
        else:
            ykey = "size" if p["sync"] else "dens"
            p["pos"] = round(clamp(p["pos"] + dx * XY_SPEED * dt, 0, 1), 4)
            p[ykey] = round(clamp(p[ykey] + dy * XY_SPEED * dt, 0, 1), 4)
        self.changed()
        self.dirty = True

    def set_play(self, on):
        self.play = on
        for b, n in list(self.pad_notes.items()):
            self.engine.note_off(n)
        self.pad_notes = {}

    def pad_note(self, btn):
        tones = CHORDS[self.ui["chord"]][1]
        return self.ui["play_root"] + tones[PAD_TONES[btn]]

    def on_button(self, btn, repeat=False):
        if btn in ("vol_up", "vol_down"):
            v = round(clamp(self.ui["volume"] + (0.05 if btn == "vol_up" else -0.05), 0.0, 1.0), 2)
            self.ui["volume"] = v
            self.changed()
            self.show_toast(f"VOLUME {round(v * 100)}%", 1.2)
            return
        self.dirty = True
        if btn == "start" and "select" in self.held:
            self.running = False
            return
        if self.dialog is not None:
            self.dialog_button(btn)
            return
        if self.browser is not None:
            if btn != "start":
                self.browser_button(btn)
            return
        if btn == "start":
            if self.play:
                self.set_hold(not self.hold)
            else:
                self.save_flow()
            return
        if self.play:                                       # the face buttons are a chord
            if btn in PAD_TONES and not repeat:
                n = self.pad_note(btn)
                self.pad_notes[btn] = n
                self.engine.note_on(n, 100)
            elif btn in ("l1", "r1"):
                self.ui["play_root"] = int(clamp(self.ui["play_root"] + (12 if btn == "r1" else -12), 24, 96))
                self.changed()
            elif btn in ("l2", "r2"):
                self.ui["play_root"] = int(clamp(self.ui["play_root"] + (1 if btn == "r2" else -1), 24, 96))
                self.changed()
            return
        if btn == "x" and not repeat:
            self.set_play(True)
            return
        if btn == "y" and not repeat:
            if self.ui["live"]:
                self.ui["freeze"] = 0 if self.ui["freeze"] else 1
                self.push()
                self.show_toast("FREEZE ON: THE BUFFER STAYS AS IT IS" if self.ui["freeze"] else "FREEZE OFF", 2)
            else:
                self.set_hold(not self.hold)
            return
        if btn in ("l2", "r2") and not repeat:
            self.step_preset(1 if btn == "r2" else -1)
            return
        if btn in ("l1", "r1") and not repeat:
            shown = self.shown_pages()
            k = shown.index(self.page) if self.page in shown else 0
            self.page = shown[(k + (1 if btn == "r1" else -1)) % len(shown)]
            self.page_opened()
            return
        params = self.page_params(PAGES[self.page])
        sel = self.sel[self.page] = clamp(self.sel[self.page], 0, len(params) - 1)
        p = params[sel]
        if btn == "up":
            self.sel[self.page] = (sel - 1) % len(params)
        elif btn == "down":
            self.sel[self.page] = (sel + 1) % len(params)
        elif btn in ("left", "right"):
            self.adjust(p, -1 if btn == "left" else 1, False)
        elif btn == "a" and not repeat:
            if p.kind == "action":
                self.do_action(p.key)
            elif p.kind == "sample":
                self.open_browser(LAYER_KEYS.index(p.key))
            elif p.kind == "root":
                self.detect_now(ROOT_KEYS.index(p.key))
            elif p.kind == "events":
                self.dialog = dict(kind="events", idx=0)
            elif p.kind == "shift":
                self.adjust(p, 1, False)
            elif p.kind == "preset":
                i = self.ui["preset"]
                if self.edited:
                    self.confirm(f"RELOAD P{i:02d}?", ["YOUR CHANGES ARE LOST."], lambda: self.load_preset(i), yes="RELOAD")
                else:
                    self.load_preset(i)
            elif p.kind == "syncsw":
                self.adjust(p, -1 if int(self.patch[p.key]) else 1, False)
            elif p.kind == "enum":
                d = self.target(p)
                d[p.key] = (int(d[p.key]) + 1) % len(p.opts)
                if p.key == "display":
                    self.lcd = self.make_lcd()
                elif p.key == "latency" and self.engine.threaded:
                    self.engine.lib.eng_set_buffer(self.engine.h, LATENCY_FRAMES[d[p.key]])
                elif p.key == "live":
                    self.apply_live()
                elif p.key == "freeze":
                    self.push()
                self.changed()
            elif p.kind in ("octave", "output"):
                self.adjust(p, 1, False)
        elif btn == "b" and not repeat:
            self.start_learn(p)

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
                if self.play and self.browser is None:      # PLAY: the stick moves the point (see move_xy)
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
        x = 1
        if self.play:
            w = L.width("PLAY") + 6
            L.bar(x, 1, w, 11)
            L.text(x + 3, 3, "PLAY", inv=True)
            x += w + 4
            L.text(x, 3, PAGES[self.page])
        else:
            for i, name in enumerate(PAGES):
                if i not in self.shown_pages():
                    continue
                w = L.width(name) + 4
                if i == self.page:
                    L.bar(x, 1, w, 11)
                    L.text(x + 2, 3, name, inv=True)
                else:
                    L.text(x + 2, 3, name)
                x += w + 1
        xr = 254
        tag = f"P{self.ui['preset']:02d}" + ("*" if self.edited else "")
        w = L.width(tag) + 4
        L.bar(xr - w, 1, w, 11)
        L.text(xr - w + 2, 3, tag, inv=True)
        xr -= w + 3
        lit = time.time() - self.midi.activity < 0.15                 # MIDI in
        (L.fill if lit else L.frame)(xr - 5, 4, 5, 5)
        xr -= 8
        if self.engine.s.get("ext"):                                    # MIDI clock: the beat
            beat_on = (self.engine.s.get("beat", 0) % 1.0) < 0.25
            L.frame(xr - 7, 3, 7, 7)
            if beat_on:
                L.fill(xr - 5, 5, 3, 3)
            xr -= 10
        for flag, on in (("H", self.hold and not self.ui.get("live")), ("L", self.ui.get("live")),
                         ("F", self.ui.get("live") and self.ui.get("freeze"))):
            if on:
                w = L.width(flag) + 4
                L.bar(xr - w, 1, w, 11)
                L.text(xr - w + 2, 3, flag, inv=True)
                xr -= w + 2
        L.hline(0, 14, LCD_W)

    def draw_column(self, x, y, title, params, sel):
        L = self.lcd
        L.text(x, y, title)
        tw = L.width(title)
        L.hline(x + tw + 2, y + 6, COL_W - tw - 2, dotted=True)
        y += 11
        rh = 10 if len(params) > 13 else 11                  # long pages: a little tighter
        rows = (176 - y) // rh                               # what fits above the footer
        top = 0
        if len(params) > rows:                               # too many rows: the list scrolls with the cursor
            top = self.col_top.get(title, 0)
            if sel < top:
                top = sel
            elif sel >= top + rows:
                top = sel - rows + 1
            top = int(clamp(top, 0, len(params) - rows))
            self.col_top[title] = top
            if top > 0:                                      # small arrows: more rows above / below
                L.fill(x + COL_W - 5, y - 9, 1, 1)
                L.fill(x + COL_W - 6, y - 8, 3, 1)
                L.fill(x + COL_W - 7, y - 7, 5, 1)
            if top + rows < len(params):
                L.fill(x + COL_W // 2 - 2, y + rows * rh - 1, 5, 1)
                L.fill(x + COL_W // 2 - 1, y + rows * rh, 3, 1)
                L.fill(x + COL_W // 2, y + rows * rh + 1, 1, 1)
        for i, p in enumerate(params):
            if i < top or i >= top + rows:
                continue
            is_sel = i == sel
            if is_sel:
                L.bar(x - 1, y - 2, COL_W + 2, rh)
            label = p.label
            if p.key == "dens" and self.patch["sync"]:
                label = "Density (sync)"
            lw = L.text(x + 1, y, label, inv=is_sel)
            L.rtext(x + COL_W - 2, y, L.fit(self.value_text(p), COL_W - lw - 8), inv=is_sel)
            y += rh
        return y

    def draw_sample_box(self, x, y, w, h, grains=True):
        """The sample as a waveform; solid line = position, bracket = spray, dots = the grains playing now."""
        L = self.lcd
        p = self.patch
        for xx in range(x, x + w, 2):
            L.lit[y, xx] = L.lit[y + h - 1, xx] = True
        for yy in range(y, y + h, 2):
            L.lit[yy, x] = L.lit[yy, x + w - 1] = True
        cy, amp = y + h // 2, h // 2 - 3
        iw = w - 4
        if self.ui.get("live"):                               # LIVE: the input buffer, now on the right
            self.draw_live_box(x, y, w, h, grains)
            return
        if self.overview is not None:
            ov = np.interp(np.linspace(0, len(self.overview) - 1, iw), np.arange(len(self.overview)), self.overview)
            hh = np.rint(ov * amp).astype(int)               # outline only, so the grains show inside
            nt = np.append(hh[1:], hh[-1])
            L.columns(x + 2, cy - np.maximum(hh, nt), cy - np.minimum(hh, nt))
            L.columns(x + 2, cy + np.minimum(hh, nt), cy + np.maximum(hh, nt))
        else:
            L.ctext(x + w // 2, cy - 3, "NO SAMPLE")
        # where the grains come from now (Jump moves it): solid line; the set position: small marks top and bottom
        pe = self.engine.s.get("pos_eff", p["pos"])
        px = x + 2 + int(pe * (iw - 1))
        L.vline(px, y + 1, h - 2)
        if abs(pe - p["pos"]) > 0.004:
            ps = x + 2 + int(p["pos"] * (iw - 1))
            L.vline(ps, y + 1, 3)
            L.vline(ps, y + h - 4, 3)
        slen = max(self.engine.s.get("sample_len", 0) or 1, 1)
        scale = (iw - 1) / slen
        # spray (bottom): how far around the position a grain can start
        spray = clamp(p["spray"] + (max(self.midi.wheel, self.midi.touch) * p["wspray"]), 0, 1)
        half = spray ** 1.5 * 2.0 * SR * scale
        if half >= 1:
            a, b = int(max(x + 2, px - half)), int(min(x + w - 3, px + half))
            L.hline(a, y + h - 3, b - a + 1)
            L.vline(a, y + h - 5, 3)
            L.vline(b, y + h - 5, 3)
        # size (top): how long one grain is, centred on the position (half before, half after, as it plays)
        sw = max(2, int(round(5 * 100 ** p["size"] / 1000 * SR * scale)))
        a, b = max(x + 2, px - sw // 2), min(x + w - 3, px + sw - sw // 2)
        L.hline(a, y + 2, b - a + 1)
        L.hline(a, y + 3, b - a + 1)
        L.vline(a, y + 2, 4)
        L.vline(b, y + 2, 4)
        if grains:
            # each grain: a short line where it is reading now; taller = louder (it grows and fades with its window)
            gs = self.engine.grains()
            gs = gs[gs[:, 3] == 0] if len(gs) else gs
            if len(gs):
                gx = np.clip(x + 2 + (gs[:, 0] * (iw - 1)).astype(int), x + 1, x + w - 2)
                lvl = np.clip(gs[:, 1] * 2.5, 0, 1)
                hh = np.rint(lvl * (amp - 2)).astype(int)
                for gxx, h1 in zip(gx.tolist(), hh.tolist()):
                    if h1 >= 1:
                        L.lit[cy - h1:cy + h1 + 1, gxx] = True

    ZOOM_S = 4.0                      # the lens shows 4 s of the sample around the position

    def draw_live_box(self, x, y, w, h, grains=True):
        L = self.lcd
        p = self.patch
        iw, cy, amp = w - 4, y + h // 2, h // 2 - 3
        v = self.engine.live_view(iw)
        top = max(0.05, float(v.max()))
        hh = np.rint(np.clip(v / top, 0, 1) * amp).astype(int)
        nt = np.append(hh[1:], hh[-1])
        L.columns(x + 2, cy - np.maximum(hh, nt), cy - np.minimum(hh, nt))
        L.columns(x + 2, cy + np.minimum(hh, nt), cy + np.maximum(hh, nt))
        L.vline(x + w - 3, y + 1, h - 2)                     # now: the write head
        L.text(x + w - 22, y + 2, "NOW")
        pe = self.engine.s.get("pos_eff", p["pos"])
        px = x + 2 + int(self.live_x(pe) * (iw - 1))
        L.vline(px, y + 1, h - 2, dotted=True)
        if self.ui.get("freeze"):
            L.bar(x + 2, y + 2, L.width("FREEZE") + 4, 9)
            L.text(x + 4, y + 3, "FREEZE", inv=True)
        if grains:
            for gp, lv, _, lay in self.engine.grains().tolist():
                if int(lay) != 4:
                    continue
                gx = x + 2 + int(gp * (iw - 1))
                h1 = int(round(min(1.0, lv * 2.5) * (amp - 2)))
                if h1 >= 1 and x + 1 <= gx <= x + w - 2:
                    L.lit[cy - h1:cy + h1 + 1, gx] = True

    def draw_zoom(self, x, y, w, h):
        """A lens on the sample: 4 s around where the grains come from. Size (top bar), spray (bottom bracket)
        and the grains (lines, taller = louder) are big enough to see here."""
        L = self.lcd
        p = self.patch
        for xx in range(x, x + w, 2):
            L.lit[y, xx] = L.lit[y + h - 1, xx] = True
        for yy in range(y, y + h, 2):
            L.lit[yy, x] = L.lit[yy, x + w - 1] = True
        if self.ui.get("live"):                               # LIVE: input level and buffer
            s = self.engine.s
            db_ = 20 * math.log10(max(s.get("live_in", 0.0), 1e-5))
            L.text(x + 3, y + 3, "INPUT")
            L.frame(x + 34, y + 3, w - 38, 7)
            L.fill(x + 36, y + 5, int((w - 42) * clamp((db_ + 60) / 60, 0, 1)), 3)
            L.text(x + 3, y + 14, f"BUFFER {min(16.0, s.get('live_len', 0.0)):.1f} S")
            L.text(x + 3, y + 23, "FREEZE ON" if self.ui.get("freeze") else f"WET {self.ui['lmix'] * 100:.0f}% FB {self.ui['lfb'] * 100:.0f}%")
            return
        c = self.cache.get(self.cur_sample)
        if not c or self.sample_err:
            return
        S = c[0]
        n = len(S)
        iw, cy, amp = w - 4, y + h // 2, h // 2 - 3
        span = int(min(n, self.ZOOM_S * SR))
        pe = self.engine.s.get("pos_eff", p["pos"])
        centre = int(pe * n)
        a = int(clamp(centre - span // 2, 0, n - span))
        seg = np.abs(S[a:a + span])
        k = max(1, span // iw)
        cols = seg[:k * iw].reshape(iw, k).max(axis=1) if span >= iw else np.interp(np.linspace(0, span - 1, iw), np.arange(span), seg)
        top = float(max(np.abs(S).max(), 1e-6))
        hh = np.rint(np.clip(cols / top, 0, 1) * amp).astype(int)     # outline only, so the grains show
        nt = np.append(hh[1:], hh[-1])
        L.columns(x + 2, cy - np.maximum(hh, nt), cy - np.minimum(hh, nt))
        L.columns(x + 2, cy + np.minimum(hh, nt), cy + np.maximum(hh, nt))
        per = (iw - 1) / span                                       # dots per sample
        px = x + 2 + int((centre - a) * per)
        L.vline(px, y + 1, h - 2)
        spray = clamp(p["spray"] + (max(self.midi.wheel, self.midi.touch) * p["wspray"]), 0, 1)
        half = spray ** 1.5 * 2.0 * SR * per
        if half >= 1:
            l0, l1 = int(max(x + 2, px - half)), int(min(x + w - 3, px + half))
            L.hline(l0, y + h - 3, l1 - l0 + 1)
            L.vline(l0, y + h - 5, 3)
            L.vline(l1, y + h - 5, 3)
        sw = max(2, int(round(5 * 100 ** p["size"] / 1000 * SR * per)))
        b = min(x + w - 3, px + sw)
        if b - px >= 8:                                      # wide enough: one grain's shape (attack / release)
            self.draw_grain_shape(px, y + 1, b - px + 1, 7)
        else:
            L.hline(px, y + 2, b - px + 1)
            L.hline(px, y + 3, b - px + 1)
            L.vline(b, y + 2, 4)
        gs = self.engine.grains()
        for gp, lv, _, lay in gs.tolist():
            if int(lay) != 0:
                continue
            gx = x + 2 + int((gp * n - a) * per)
            if x + 1 <= gx <= x + w - 2:
                h1 = int(round(min(1.0, lv * 2.5) * (amp - 1)))
                if h1 >= 1:
                    L.lit[cy - h1:cy + h1 + 1, gx] = True

    def grain_fades(self, w):
        """The grain's fade in / out in dots for a grain drawn w dots wide (as the engine does it)."""
        p = self.patch
        a, r = clamp(p["gatt"], 0, 1), clamp(p["grel"], 0, 1)
        if a + r > 1:
            a, r = a / (a + r), r / (a + r)
        return a * (w - 1), r * (w - 1)

    def draw_grain_shape(self, x, y, w, h):
        """One grain: rises over Grain attack, flat, falls over Grain release (half-cosine, as in the engine)."""
        na, nr = self.grain_fades(w)
        pts = []
        for i in range(w):
            if i < na:
                v = 0.5 - 0.5 * math.cos(math.pi * i / max(na, 1e-6))
            elif i > w - 1 - nr:
                v = 0.5 - 0.5 * math.cos(math.pi * (w - 1 - i) / max(nr, 1e-6))
            else:
                v = 1.0
            pts.append((x + i, y + h - 1 - int(round(v * (h - 1)))))
        self.lcd.polyline(pts)

    def draw_adsr(self, x, y, w, h):
        """VOICE: the note envelope as a picture. Times are drawn on a square-root scale so short and long both
        show; the dots on the right are the notes playing now (their level)."""
        L = self.lcd
        p = self.patch
        for xx in range(x, x + w, 2):
            L.lit[y, xx] = L.lit[y + h - 1, xx] = True
        for yy in range(y, y + h, 2):
            L.lit[yy, x] = L.lit[yy, x + w - 1] = True
        ix, iy, iw, ih = x + 3, y + 4, w - 12, h - 15
        sus_w = 18
        ta, td, tr = (math.sqrt(max(p[k], 0.001)) for k in ("att", "dec", "rel"))
        k = (iw - sus_w) / (ta + td + tr)
        wa, wd, wr = (max(2, int(round(t * k))) for t in (ta, td, tr))
        top, base = iy, iy + ih
        sy = base - int(round(clamp(p["sus"], 0, 1) * ih))
        x0, x1, x2, x3, x4 = ix, ix + wa, ix + wa + wd, ix + wa + wd + sus_w, ix + wa + wd + sus_w + wr
        x4 = min(x4, ix + iw)
        pts = [(x0, base)]
        for i in range(1, wa + 1):                           # attack: straight up (as the engine)
            pts.append((x0 + i, base - int(round(ih * i / wa))))
        for i in range(1, wd + 1):                           # decay: curves down to sustain
            v = 1 - (1 - p["sus"]) * (1 - math.exp(-3.3 * i / wd))
            pts.append((x1 + i, base - int(round(ih * v))))
        pts.append((x3, sy))
        for i in range(1, x4 - x3 + 1):                      # release: curves down to zero
            v = p["sus"] * math.exp(-3.3 * i / max(1, x4 - x3))
            pts.append((x3 + i, base - int(round(ih * v))))
        L.polyline(pts)
        for xx in (x1, x2, x3):
            L.vline(xx, top, ih + 1, dotted=True)
        L.hline(ix, base, iw, dotted=True)
        ly = base + 3
        for label, a, b in (("A", x0, x1), ("D", x1, x2), ("S", x2, x3), ("R", x3, x4)):
            if b - a >= 6:
                L.ctext((a + b) // 2, ly, label)
        mx = x + w - 6                                       # live: one dot per playing note, at its level
        for note, env, _ in self.engine.voices():
            if note >= 0:
                yy = base - int(round(clamp(env, 0, 1) * ih))
                L.fill(mx, yy - 1, 3, 3)

    def draw_meter(self, x, y, w):
        L = self.lcd
        db = 20 * math.log10(max(self.engine.s["out_pk"], 1e-5))
        L.text(x, y, "OUT")
        L.rtext(x + w, y, L.fit(self.output_now(), w - 30))
        nb = (w + 1) // 3
        n = int(clamp((db + 48) / 48, 0, 1) * nb + 0.5)
        for k in range(nb):
            if k < n:
                L.fill(x + k * 3, y + 10, 2, 6)
            else:
                L.fill(x + k * 3, y + 13, 2, 1)

    def tempo_text(self):
        s = self.engine.s
        src = "MIDI" if s.get("ext") else "INT"
        return f"{s.get('bpm', self.ui['bpm']):.0f} BPM {src}"

    def draw_voices(self, x, y, w):
        """8 small bars: each voice's envelope, with its note under it when it plays."""
        L = self.lcd
        vs = self.engine.voices()
        cw = w // 8
        for i, (note, env, _) in enumerate(vs):
            bx = x + i * cw + 2
            L.frame(bx, y, cw - 4, 12)
            fh = int(round(clamp(env, 0, 1) * 10))
            if note >= 0 and fh > 0:
                L.fill(bx + 1, y + 11 - fh, cw - 6, fh)

    def draw_groups(self, cols, sel, y0):
        """Rows in two columns, each column in groups with a one-word title (FX2)."""
        L = self.lcd
        i = 0
        for ci, col in enumerate(cols):
            x, y = 2 + ci * 130, y0
            for title, params in col:
                L.text(x, y, title)
                tw = L.width(title)
                L.hline(x + tw + 3, y + 5, COL_W - tw - 3, dotted=True)
                y += 10
                for p in params:
                    is_sel = i == sel
                    if is_sel:
                        L.bar(x - 1, y - 2, COL_W + 2, 10)
                    label = "LEARN: MOVE A KNOB" if self.learn == p.key else p.label.upper()
                    lw = L.text(x + 1, y, label, inv=is_sel)
                    L.rtext(x + COL_W - 2, y, L.fit(self.value_text(p), COL_W - lw - 8), inv=is_sel)
                    y += 10
                    i += 1
        L.vline(128, y0, 176 - y0, dotted=True)

    def draw_grain_page(self, sel):
        """GRAIN: the sample (or the LIVE buffer) across the whole screen, the rows in two columns by group."""
        L = self.lcd
        self.draw_sample_box(1, 16, 254, 38)
        cols = GRAIN_COLS_LIVE if self.ui.get("live") else GRAIN_COLS_SAMPLE
        i = 0
        for ci, col in enumerate(cols):
            x, y = 2 + ci * 130, 58
            for title, keys in col:
                L.text(x, y, title)
                tw = L.width(title)
                L.hline(x + tw + 3, y + 5, COL_W - tw - 3, dotted=True)
                y += 10
                for k in keys:
                    p = _GP[k]
                    is_sel = i == sel
                    if is_sel:
                        L.bar(x - 1, y - 2, COL_W + 2, 10)
                    label = p.label.upper()
                    if self.learn == p.key:
                        label = "LEARN: MOVE A KNOB"
                    lw = L.text(x + 1, y, label, inv=is_sel)
                    L.rtext(x + COL_W - 2, y, L.fit(self.value_text(p), COL_W - lw - 8), inv=is_sel)
                    y += 10
                    i += 1
        L.vline(128, 58, 118, dotted=True)

    def draw_right_panel(self):
        L = self.lcd
        x, w = 131, COL_W
        L.text(x, 18, L.fit(f"P{self.ui['preset']:02d} {self.patch['name']}", w))
        if PAGES[self.page] == "VOICE":
            self.draw_adsr(x, 28, w, 81)
        else:
            self.draw_sample_box(x, 28, w, 46)
            self.draw_zoom(x, 77, w, 32)
        s = self.engine.s
        L.text(x, 113, f"ROOT {note_name(self.patch['root'])}")
        L.rtext(x + w, 113, f"{s.get('sample_len', 0) / SR:.1f} S")
        L.text(x, 124, self.tempo_text())
        beat = s.get("beat", 0.0)
        for k in range(4):                                   # the beat in the bar
            bx = x + w - 4 * 7 + k * 7
            (L.fill if int(beat) % 4 == k else L.frame)(bx, 125, 5, 5)
        self.draw_voices(x, 136, w)
        self.draw_meter(x, 153, w)

    def footer(self, hint=None):
        L = self.lcd
        L.hline(0, 178, LCD_W, dotted=True)
        if hint is None:
            hint = "X PLAY  Y HOLD  L2/R2 PRESET  START SAVE" if self.last_input == "pad" else \
                "SPACE PLAY  SHIFT HOLD  ,. PRESET  S SAVE"
        L.ctext(128, 183, hint)

    def draw_page(self):
        name = PAGES[self.page]
        params = self.page_params(name)
        self.sel[self.page] = clamp(self.sel[self.page], 0, len(params) - 1)
        if name == "FX2":                                    # two columns: REVERB and GLITCH (end of the chain)
            sel = self.sel[self.page]
            nr = len(REV_PARAMS)
            self.draw_column(2, 18, "REVERB", REV_PARAMS, sel if sel < nr else -1)
            self.draw_column(131, 18, "GLITCH", GL_PARAMS, sel - nr if sel >= nr else -1)
            p = params[sel]
            hint = "A OPEN THE EVENTS GRID" if p.kind == "events" else None
            if self.engine.s.get("fx_running"):
                self.lcd.text(131, 120, "FX RUNNING")
            ev = self.fx.status() if self.patch["gl_on"] else 0
            if ev:
                self.lcd.text(131, 131, self.lcd.fit("NOW: " + GLITCH_NAMES[ev], COL_W))
            self.footer(hint)
            return
        if name == "MOVE" and MOVE_GRAPHIC:                  # knobs and switches instead of a list (off for now)
            self.draw_move_graphic(params[self.sel[self.page]].key)
            p = params[self.sel[self.page]]
            self.footer(self.lcd.fit(f"{p.label.upper()}: {self.value_text(p).upper()}"
                                              + ("   B LEARN" if self.last_input == "pad" else ""), 250))
            return
        if name == "GRAIN":
            self.draw_grain_page(self.sel[self.page])
        elif name == "FX1":
            self.draw_groups(FX2_COLS, self.sel[self.page], 18)
        else:
            self.draw_column(2, 18, PAGE_TITLES[name], params, self.sel[self.page])
        if name in ("GRAIN", "FX1"):
            pass
        elif name == "SET":
            self.draw_engine_info()
        elif name == "REC":
            self.draw_rec_panel()
        elif name == "LAYER":
            self.draw_layer_panel()
        elif name == "MOVE":
            self.draw_move_panel()
        else:
            self.draw_right_panel()
        p = params[self.sel[self.page]]
        hint = None
        if p.kind == "sample":
            hint = "A BROWSE  LEFT/RIGHT NEXT"
        elif p.kind == "root":
            hint = "A DETECT PITCH  LEFT/RIGHT BY HAND"
        elif p.key == "record":
            hint = "A STOP: THEN NAME THE TAKE" if self.recorder.recording else "A RECORD   A AGAIN TO STOP"
        self.footer(hint)

    def draw_mini_wave(self, x, y, w, h, li, label):
        """One layer as a small waveform, with its grains (lines) and where they come from."""
        L = self.lcd
        for xx in range(x, x + w, 2):
            L.lit[y, xx] = L.lit[y + h - 1, xx] = True
        L.text(x + 2, y + (h - 7) // 2, label)
        ix, iw = x + 10, w - 12
        cy, amp = y + h // 2, h // 2 - 2
        ov = self.overviews[li]
        if ov is None:
            L.text(ix + 4, y + (h - 7) // 2, "OFF")
            return
        cols = np.interp(np.linspace(0, len(ov) - 1, iw), np.arange(len(ov)), ov)
        hh = np.rint(cols * amp).astype(int)                        # outline only, so the grains show
        nt = np.append(hh[1:], hh[-1])
        L.columns(ix, cy - np.maximum(hh, nt), cy - np.minimum(hh, nt))
        L.columns(ix, cy + np.minimum(hh, nt), cy + np.maximum(hh, nt))
        pe = self.engine.s.get("pos_eff", self.patch["pos"])
        L.vline(ix + int(pe * (iw - 1)), y + 1, h - 2)
        for gp, lv, _, lay in self.engine.grains().tolist():
            if int(lay) == li:
                gx = ix + int(gp * (iw - 1))
                h1 = int(round(min(1.0, lv * 2.5) * amp))
                if h1 >= 1 and ix <= gx < ix + iw:
                    L.lit[cy - h1:cy + h1 + 1, gx] = True

    def draw_layer_panel(self):
        """LAYER: the four layers with their grains, and the vector point that mixes them."""
        L = self.lcd
        x, w = 131, COL_W
        L.text(x, 18, L.fit(f"P{self.ui['preset']:02d} {self.patch['name']}", w))
        for li in range(4):
            self.draw_mini_wave(x, 28 + li * 19, w, 17, li, "ABCD"[li])
        s = self.engine.s
        sx, sy, sz = x, 106, 42
        L.frame(sx, sy, sz, sz)
        for (cx, cy_, t) in ((sx + 2, sy + 2, "A"), (sx + sz - 7, sy + 2, "B"), (sx + 2, sy + sz - 9, "C"),
                             (sx + sz - 7, sy + sz - 9, "D")):
            L.text(cx, cy_, t)
        vx, vy = s.get("vx_eff", self.patch["vx"]), s.get("vy_eff", self.patch["vy"])
        px, py = sx + 2 + int(vx * (sz - 5)), sy + 2 + int(vy * (sz - 5))
        L.frame(px - 1, py - 1, 3, 3)
        L.hline(sx + 1, py, sz - 2, dotted=True)
        L.vline(px, sy + 1, sz - 2, dotted=True)
        L.text(x + sz + 5, 108, "VECTOR")
        L.text(x + sz + 5, 119, f"X {vx * 100:.0f}%")
        L.text(x + sz + 5, 130, f"Y {vy * 100:.0f}%")
        L.text(x + sz + 5, 141, "STICK" if self.patch.get("stick") else "")
        self.draw_meter(x, 153, w)

    def draw_lfo_box(self, x, y, w, h, n):
        """One LFO: its shape over a cycle, a dotted line where it is now, and its target."""
        L = self.lcd
        p = self.patch
        k = f"l{n}"
        L.frame(x, y, w, h)
        shape = int(p[k + "shape"])
        iw, ih = w - 4, h - 12
        cy = y + 2 + ih // 2
        pts = []
        rnd = np.random.default_rng(7 + n).uniform(-1, 1, 5)
        for i in range(iw):
            t = i / max(iw - 1, 1)
            v = (math.sin(2 * math.pi * t), (4 * t - 1 if t < 0.5 else 3 - 4 * t), 2 * t - 1, 1 - 2 * t,
                 (1 if t < 0.5 else -1), rnd[min(4, int(t * 4))],
                 rnd[min(4, int(t * 4))] + (rnd[min(4, int(t * 4) + 1)] - rnd[min(4, int(t * 4))]) * ((t * 4) % 1))[shape]
            pts.append((x + 2 + i, cy - int(round(v * (ih // 2)))))
        L.polyline(pts)
        val = self.engine.s.get(f"lfo{n}", 0.0)
        L.hline(x + 2, cy - int(round(val * (ih // 2))), iw, dotted=True)
        tgt = ["OFF", "POS", "SPRAY", "SIZE", "DENS", "PITCH", "CUT", "LEVEL", "VEC X", "VEC Y", "REV", "WIDE"][int(p[k + "tgt"])]
        L.text(x + 2, y + h - 9, L.fit(f"{n} {tgt.upper()}" if int(p[k + "tgt"]) and abs(p[k + "depth"]) > 0.004
                                       else f"{n} OFF", w - 4))

    def knob(self, cx, cy, r, v, label="", val="", bip=False):
        """A knob: an arc of dots from 7 to 5 o'clock, lit up to the value, and a pointer."""
        L = self.lcd
        v = clamp(v, 0, 1)
        for k in range(29):
            t = k / 28
            a = math.radians(-135 + 270 * t)
            x, y = cx + int(round(math.sin(a) * r)), cy - int(round(math.cos(a) * r))
            on = (t <= v) if not bip else (0.5 <= t <= v or v <= t <= 0.5)
            if on:
                L.fill(x - 1, y - 1, 2, 2)
            else:
                L.lit[y, x] = True
        a = math.radians(-135 + 270 * v)
        L.line(cx, cy, cx + int(round(math.sin(a) * (r - 4))), cy - int(round(math.cos(a) * (r - 4))))
        L.fill(cx - 1, cy - 1, 3, 3)
        if label:
            L.ctext(cx, cy + r + 3, label)
        if val:
            L.ctext(cx, cy + r + 12, L.fit(val, 2 * r + 30))

    def brackets(self, x0, y0, x1, y1):
        """Focus: corner brackets around a control."""
        L = self.lcd
        x0, y0 = max(0, x0), max(15, y0)
        x1, y1 = min(LCD_W - 1, x1), min(176, y1)
        for (x, y, dx, dy) in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x0, y1, 1, -1), (x1, y1, -1, -1)):
            L.hline(min(x, x + dx * 4), y, 5)
            L.vline(x, min(y, y + dy * 4), 5)

    @staticmethod
    def lfo_shape_value(shape, t, rnd):
        t %= 1.0
        i = min(len(rnd) - 2, int(t * 4))
        return (math.sin(2 * math.pi * t), (4 * t - 1 if t < 0.5 else 3 - 4 * t), 2 * t - 1, 1 - 2 * t,
                (1 if t < 0.5 else -1), rnd[i], rnd[i] + (rnd[i + 1] - rnd[i]) * ((t * 4) % 1))[shape]

    def draw_move_graphic(self, focus):
        """MOVE as a front panel: SCAN buttons + TIME knob + the sample with the moving line, and two LFOs."""
        L = self.lcd
        p = self.patch
        s = self.engine.s
        # ---- SCAN
        L.text(2, 18, "SCAN")
        scan = int(p["scan"])
        for i, m in enumerate(["OFF", ">>", "<<", "<>"]):
            bx, by = 2 + i * 21, 28
            if i == scan:
                L.bar(bx, by, 19, 11)
                L.ctext(bx + 9, by + 2, m, inv=True)
            else:
                L.frame(bx, by, 19, 11)
                L.ctext(bx + 9, by + 2, m)
        if focus == "scan":
            self.brackets(0, 16, 86, 42)
        st = int(p["stime"])
        self.knob(97, 33, 9, st / (len(SCAN_TIMES) - 1))
        L.text(110, 24, "TIME")
        L.text(110, 35, L.fit(SCAN_TIMES[st].upper(), 38))
        if focus == "stime":
            self.brackets(86, 20, 148, 46)
        wx, wy, ww, wh = 150, 18, 104, 34                 # the sample, and where the grains come from now
        self.draw_sample_box(wx, wy, ww, wh, grains=False)
        L.hline(0, 55, LCD_W, dotted=True)
        L.vline(128, 57, 119, dotted=True)
        for n, x0 in ((1, 2), (2, 131)):
            self.draw_lfo_panel(x0, n, focus)

    def draw_lfo_panel(self, x0, n, focus):
        L = self.lcd
        p = self.patch
        k = f"l{n}"
        shape, tgt, sync = int(p[k + "shape"]), int(p[k + "tgt"]), int(p[k + "sync"])
        L.text(x0, 59, f"LFO {n}")
        t = LFO_TARGETS[tgt].upper()
        tw = L.width(t) + 6
        if tgt:
            L.bar(x0 + 124 - tw, 57, tw, 11)
            L.text(x0 + 124 - tw + 3, 59, t, inv=True)
        else:
            L.frame(x0 + 124 - tw, 57, tw, 11)
            L.text(x0 + 124 - tw + 3, 59, t)
        L.text(x0 + 124 - tw - 9, 59, ">")
        if focus == k + "tgt":
            self.brackets(x0 + 124 - tw - 12, 55, x0 + 126, 70)
        rnd = list(np.random.default_rng(7 + n).uniform(-1, 1, 6))
        for sh in range(len(LFO_SHAPES)):                 # the seven shapes as little icons
            bx, by = x0 + sh * 18, 71
            pts = [(bx + 2 + i, by + 6 - int(round(self.lfo_shape_value(sh, i / 12, rnd) * 4))) for i in range(13)]
            if sh == shape:
                L.bar(bx, by, 16, 13)
                for (xx, yy) in pts:
                    L.holes[yy, xx] = True
            else:
                L.polyline(pts)
        if focus == k + "shape":
            self.brackets(x0 - 2, 69, x0 + 126, 86)
        bx, by, bw, bh = x0, 88, 124, 24                  # the wave, two cycles, and where it is now
        L.frame(bx, by, bw, bh)
        iw, amp, cy = bw - 4, (bh - 7) // 2, by + bh // 2
        pts = [(bx + 2 + i, cy - int(round(self.lfo_shape_value(shape, 2 * i / (iw - 1), rnd) * amp))) for i in range(iw)]
        L.polyline(pts)
        val = self.engine.s.get(f"lfo{n}", 0.0)
        L.hline(bx + 2, cy - int(round(clamp(val, -1, 1) * amp)), iw, dotted=True)
        # knobs
        rp = MOVE_PARAMS[[q.key for q in MOVE_PARAMS].index(k + "rate")]
        if sync:
            rate_v = (sync - 1) / (len(LFO_SYNCS) - 2)
            rate_t = LFO_SYNCS[sync].upper()
        else:
            rate_v = math.log(p[k + "rate"] / rp.lo) / math.log(rp.hi / rp.lo)
            rate_t = f_lrate(p[k + "rate"]).upper()
        self.knob(x0 + 22, 131, 11, rate_v, "RATE", rate_t)
        if focus == k + "rate":
            self.brackets(x0 + 2, 116, x0 + 44, 166)
        d = p[k + "depth"]
        self.knob(x0 + 64, 131, 11, (d + 1) / 2, "DEPTH", f_depth(d).upper(), bip=True)
        if focus == k + "depth":
            self.brackets(x0 + 44, 116, x0 + 86, 166)
        sx, sy = x0 + 90, 119                              # SYNC switch
        L.text(sx, sy, "SYNC")
        L.frame(sx + 3, sy + 10, 14, 22)
        L.fill(sx + 5, sy + 12 if sync else sy + 21, 10, 9)
        L.text(sx + 20, sy + 12, "ON")
        L.text(sx + 20, sy + 23, "OFF")
        if focus == k + "sync":
            self.brackets(sx - 2, sy - 3, x0 + 127, sy + 36)

    def draw_move_panel(self):
        """MOVE: where the grains come from now (scan, jump, LFO on position), and the two LFOs."""
        L = self.lcd
        x, w = 131, COL_W
        L.text(x, 18, L.fit(f"P{self.ui['preset']:02d} {self.patch['name']}", w))
        self.draw_sample_box(x, 28, w, 46)
        self.draw_lfo_box(x, 78, 60, 34, 1)
        self.draw_lfo_box(x + 63, 78, 60, 34, 2)
        p = self.patch
        scan = int(p["scan"])
        L.text(x, 116, L.fit("SCAN " + (SCAN_NAMES[scan].upper() + " " + SCAN_TIMES[int(p["stime"])].upper()
                                        if scan else "OFF"), w))
        L.text(x, 127, self.tempo_text())
        beat = self.engine.s.get("beat", 0.0)
        for k in range(4):
            bx = x + w - 4 * 7 + k * 7
            (L.fill if int(beat) % 4 == k else L.frame)(bx, 128, 5, 5)
        L.text(x, 138, f"CUTOFF {f_cut(self.engine.s.get('cut_eff', p['cut']))}" if int(p["ftype"]) else "FILTER OFF")
        self.draw_meter(x, 153, w)

    def draw_engine_info(self):
        L = self.lcd
        x, w, ey = 131, COL_W, 18
        L.text(x, ey, "ENGINE")
        L.hline(x + L.width("ENGINE") + 2, ey + 6, w - L.width("ENGINE") - 2, dotted=True)
        s = self.engine.s
        clk = "MIDI CLOCK" if s.get("ext") else "INTERNAL"
        rows = [("VERSION", f"{VERSION} {BETA}".strip()),
                ("REALTIME", "YES" if s["rt"] else "NO") if self.engine.threaded else ("OUTPUT", "SDL"),
                ("PLAYING ON", self.output_now()),
                ("BUFFER", f"{int(s['play_buffer'])} FR"), ("DROPOUTS", str(int(s["underruns"]))),
                ("CPU", f"{s['load'] * 100:.0f}%"), ("MIDI", ", ".join(self.midi.devices) or "NONE"),
                ("TEMPO", f"{s.get('bpm', 0):.1f}"), ("SYNC FROM", clk),
                ("CONSOLE", (DEVICE_NAME or "DESKTOP").upper().replace("TRIMUI ", "").replace("ANBERNIC ", ""))]
        for i, (k, v) in enumerate(rows):
            yy = ey + 12 + i * 11
            lw = L.text(x + 1, yy, k)
            L.rtext(x + w - 2, yy, L.fit(v, w - lw - 8))
        self.draw_meter(x, 151, w)

    def draw_play(self):
        """PLAY: the point moves through the sample (X = position, Y = density, or size when synced);
        A B X Y play a chord on the root; L1/R1 octave, L2/R2 semitone, START = HOLD."""
        L = self.lcd
        p, u = self.patch, self.ui
        bx, by, bw, bh = 2, 18, 160, 146
        L.frame(bx, by, bw, bh)
        iw, ih = bw - 4, bh - 4
        if self.overview is not None:                       # the sample along the bottom: X is a place in it
            ov = np.interp(np.linspace(0, len(self.overview) - 1, iw), np.arange(len(self.overview)), self.overview)
            hh = np.rint(ov * 14).astype(int)
            L.columns(bx + 2, by + bh - 3 - hh, np.full(iw, by + bh - 3), dotted=True)
        L.hline(bx + 2, by + bh // 2, iw, dotted=True)        # faint cross in the middle
        L.vline(bx + bw // 2, by + 2, ih, dotted=True)
        ykey = "size" if p["sync"] else "dens"
        vec = bool(p.get("stick"))
        pe = self.engine.s.get("pos_eff", p["pos"])
        if abs(pe - p["pos"]) > 0.004 and not vec:           # where scan / jump / LFO move the grains now
            ex = bx + 2 + int(pe * (iw - 1))
            L.vline(ex, by + bh - 20, 17)
        if vec:
            px = bx + 2 + int(p["vx"] * (iw - 1))
            py = by + 2 + int(p["vy"] * (ih - 1))
            for (cx, cy_, t) in ((bx + 4, by + 14, "A"), (bx + bw - 10, by + 14, "B"), (bx + 4, by + bh - 40, "C"),
                                 (bx + bw - 10, by + bh - 40, "D")):
                L.text(cx, cy_, t, scale=1)
        else:
            px = bx + 2 + int(p["pos"] * (iw - 1))
            py = by + 2 + int((1 - p[ykey]) * (ih - 1))
        gs = self.engine.grains()                             # grains as dust around the point, by where they are
        if len(gs):
            gx = np.clip(bx + 2 + (gs[:, 0] * (iw - 1)).astype(int), bx + 1, bx + bw - 2)
            rng = np.random.default_rng(int(time.time() * 15))
            gy = np.clip(py + rng.normal(0, 6, len(gx)).astype(int), by + 1, by + bh - 2)
            keep = gs[:, 1] > 0.005
            L.lit[gy[keep], gx[keep]] = True
        L.hline(px - 6, py, 13)
        L.vline(px, py - 6, 13)
        L.frame(px - 2, py - 2, 5, 5)
        if vec:
            L.text(bx + 3, by + 3, "VECTOR")
            L.rtext(bx + bw - 3, by + 3, f"X {p['vx'] * 100:.0f}% Y {p['vy'] * 100:.0f}%")
        else:
            L.text(bx + 3, by + 3, "DENSITY" if ykey == "dens" else "SIZE")
            L.rtext(bx + bw - 3, by + 3, f_dens(p["dens"]) if ykey == "dens" else f_size(p["size"]))
            L.text(bx + 3, by + bh - 28, "POSITION")
            L.rtext(bx + bw - 3, by + bh - 28, f"{p['pos'] * 100:.0f}%")
        # right: the chord on the face buttons
        x0 = 166
        chord = CHORDS[u["chord"]][0]
        L.text(x0, 18, L.fit(f"{note_name(u['play_root'])} {chord}", 88))
        cells = {"x": (0, -1), "y": (-1, 0), "a": (1, 0), "b": (0, 1)}
        cw, ch = 28, 15
        cx, cyy = 210, 56
        for btn, (dx, dy) in cells.items():
            x1, y1 = cx + dx * (cw - 2) - cw // 2, cyy + dy * (ch + 1) - ch // 2
            name = note_name(self.pad_note(btn))
            if btn in self.pad_notes:
                L.bar(x1, y1, cw, ch)
                L.ctext(x1 + cw // 2, y1 + 4, name, inv=True)
            else:
                L.frame(x1, y1, cw, ch)
                L.ctext(x1 + cw // 2, y1 + 4, name)
        s = self.engine.s
        L.text(x0, 88, self.tempo_text())
        L.text(x0, 99, f"SYNC {SYNC_NAMES[int(p['sync'])]}")
        L.text(x0, 110, f"GRAINS {int(s.get('grains', 0))}")
        L.text(x0, 121, "HOLD ON" if self.hold else "HOLD OFF")
        self.draw_voices(x0, 134, 88)
        self.draw_meter(x0, 151, 88)
        self.footer("DPAD MOVE  ABXY CHORD  L/R KEY  START HOLD" if self.last_input == "pad"
                    else "ARROWS MOVE  Z X SPC SHIFT CHORD  S HOLD")

    def draw_browser(self):
        L = self.lcd
        b = self.browser
        L.erase(0, 15, LCD_W, LCD_H - 15)
        items = b["items"]
        L.text(2, 18, "CHOOSE A SAMPLE")
        L.rtext(254, 18, f"{b['sel'] + 1}/{len(items)}" if items else "")
        L.hline(0, 28, LCD_W, dotted=True)
        if not items:
            L.ctext(128, 80, "NO WAV FILES FOUND")
            L.ctext(128, 94, "PUT WAVS IN BRICKDUST/SAMPLES")
            L.ctext(128, 106, "OR RECORD THEM IN BRICKSAMPLER")
        rows = 12
        top = int(clamp(b["sel"] - rows // 2, 0, max(0, len(items) - rows)))
        for i in range(top, min(len(items), top + rows)):
            y = 32 + (i - top) * 12
            label = L.fit(items[i][0], 248)
            if i == b["sel"]:
                L.bar(1, y - 2, 254, 11)
                L.text(4, y, label, inv=True)
            else:
                L.text(4, y, label)
        self.footer("A LOAD  Y RENAME/DELETE  B BACK  L1/R1 PAGE" if self.last_input == "pad"
                    else "Z LOAD  SHIFT MENU  X BACK  [ ] PAGE")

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

    def draw_help(self):
        L = self.lcd
        L.erase(0, 15, LCD_W, LCD_H - 15)
        if self.last_input == "pad":
            title, rows = "CONTROLS", [("UP / DOWN", "SELECT"), ("LEFT / RIGHT", "CHANGE VALUE"),
                                        ("A", "BROWSE / DETECT / RECORD / GRID"), ("B", "MIDI LEARN"),
                                        ("X", "PLAY (XY + CHORD)"), ("Y", "HOLD (LIVE: FREEZE)"), ("L1 / R1", "PAGE"),
                                        ("L2 / R2", "PRESET"), ("START", "SAVE AS / IN PLAY: HOLD"),
                                        ("SELECT", "TAP: LEAVE PLAY"), ("SELECT+START", "QUIT"),
                                        ("MIDI", "NOTES, CLOCK, SUSTAIN, WHEEL")]
        else:
            title, rows = "KEYBOARD", [("UP / DOWN", "SELECT"), ("LEFT / RIGHT", "CHANGE VALUE"), ("Z / ENTER", "A"),
                                        ("X / ESC", "B"), ("SPACE", "PLAY"), ("SHIFT", "HOLD"),
                                        ("[ ]", "PAGE"), (", .", "SOUND"), ("S", "SAVE"), ("TAB", "SELECT"),
                                        ("CTRL+Q", "QUIT")]
        L.text(2, 18, title)
        L.rtext(254, 18, "RELEASE TO CLOSE")
        L.hline(0, 28, LCD_W, dotted=True)
        for i, (k, v) in enumerate(rows):
            y = 33 + i * 12
            L.text(4, y, k)
            L.text(90, y, L.fit(v, 162))

    def draw(self):
        self.lcd.clear()
        self.draw_header()
        if self.browser is not None:
            self.draw_browser()
        elif self.play:
            self.draw_play()
        else:
            self.draw_page()
        if self.dialog is not None:
            self.draw_dialog()
        self.draw_overlays()
        self.present()

    # ---------- main loop
    def run(self):
        clock = pygame.time.Clock()
        fps = self.args.fps or (15 if ON_DEVICE else 30)
        last_draw = 0.0
        frames = 0
        while self.running:
            self.handle_events()
            self.repeat_buttons()
            now = time.time()
            if self.play and self.browser is None:
                self.move_xy(now - self.frame_t)
            self.frame_t = now
            self.push()
            self.engine.refresh()
            if self.learned is not None:                       # MIDI learn: a CC arrived
                cc, self.learned = self.learned, None
                if self.learn:
                    for k in [k for k, v in self.ui["ccmap"].items() if v == self.learn]:
                        del self.ui["ccmap"][k]
                    self.ui["ccmap"][str(cc)] = self.learn
                    self.show_toast(f"CC{cc} -> {ALL_PARAMS[self.learn].label.upper()}", 2.5)
                    self.learn = None
                    self.changed()
            if self.cc_in:
                items, self.cc_in = self.cc_in, {}
                for k, v in items.items():
                    self.cc_set(k, v / 127.0)
            if self.usb_restore_t and time.time() > self.usb_restore_t:
                self.usb_restore_t = 0
                self.restore_usb()
            self.live_watch()
            mv = (self.monitor_on(), self.rec_mute())               # monitor / mute follow the page and the recording
            if mv != getattr(self, "_mv", None):
                self._mv = mv
                self.push()
            if self.pending_pc is not None:                    # MIDI program change: at once, no question
                pc, self.pending_pc = self.pending_pc, None
                if self.preset_params(pc) is not None or pc >= FIRST_USER:
                    self.load_preset(pc)
            r = self.recorder
            if r.start_failed:
                r.start_failed = False
                self.show_toast("REC: " + (r.error or "INPUT UNAVAILABLE"), 4)
            if self.rec_full and not r.recording:              # 2 minutes reached: stop and name the take
                self.rec_full = False
                r.recording = True
                self.toggle_record()
            if now - self.outputs_t > 3:
                self.outputs_t = now
                self.rescan_outputs()
            if self.save_t and now - self.save_t > 2.0:
                self.save_settings()
            if self.dirty or now - last_draw >= 1 / fps:
                self.draw()
                self.dirty = False
                last_draw = now
                frames += 1
                if self.args.shot and frames >= self.args.shot_frames:
                    pygame.image.save(self.window, self.args.shot)
                    self.running = False
            if not STARTED.is_set():
                STARTED.set()
                faulthandler.cancel_dump_traceback_later()
                print("startup: first frame drawn", flush=True)
            clock.tick(60)
        self.shutdown()

    def shutdown(self):
        try:
            if self.recorder.recording:
                self.recorder.stop()
            self.recorder.close()
        except Exception:
            pass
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
    print(f"BrickDust {VERSION}{' ' + BETA if BETA else ''} starting: python {sys.version.split()[0]}, pygame {pygame.version.ver}, "
          f"numpy {np.__version__}, device={ON_DEVICE}", flush=True)
    load_config()
    ap = argparse.ArgumentParser(description="BrickDust")
    ap.add_argument("--scale", type=float, default=1.0, help="window scale on desktop, e.g. 0.8")
    ap.add_argument("--fps", type=int, default=0)
    ap.add_argument("--fullscreen", action="store_true")
    ap.add_argument("--size", type=int, nargs=2, default=None, help="window size, e.g. 640 480 (desktop tests)")
    ap.add_argument("--no-audio", action="store_true")
    ap.add_argument("--debug-input", action="store_true", help="show button numbers as you press them")
    ap.add_argument("--shot", default="", help="desktop test: save a screenshot after a few frames and quit")
    ap.add_argument("--shot-frames", type=int, default=8)
    ap.add_argument("--page", type=int, default=0, help=argparse.SUPPRESS)
    ap.add_argument("--slot", type=int, default=0, help=argparse.SUPPRESS)
    ap.add_argument("--play", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--browser", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--demo-notes", type=int, nargs="*", default=[], help=argparse.SUPPRESS)
    args = ap.parse_args()
    faulthandler.enable()
    faulthandler.dump_traceback_later(30, exit=True)
    App(args).run()


if __name__ == "__main__":
    main()
