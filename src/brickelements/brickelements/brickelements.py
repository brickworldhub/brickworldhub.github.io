#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Alessandro Pietrosanti (BrickWorld, brickworldhub.com)
"""
BrickElements - your sound as a material, shaped live by the elements. For the TrimUI Brick (KNULLI).
WATER, FIRE, AIR and EARTH: up to two at a time, and every pair becomes something new (steam, fog, mud, wildfire,
lava, dust). Built on the BrickAmbientFX 1.9.0 engine.

  USB audio device (synth, audio interface...) --USB--> Brick --headphone jack--> audio interface

The audio is native C (native/belem.c + native/elements.h). This file is only the screen and the buttons.

  pip install pygame numpy
  python3 brickelements.py      # desktop test: a built-in test sound plays through the elements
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
        for i, line in enumerate(["BrickElements can't start", ""] + [msg[j:j + 60] for j in range(0, len(msg), 60)]
                                 + ["", "Details in brickelements/log.txt. Closing in 10 s."]):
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

NAME_MAX = 14
KB_ROWS = [list("ABCDEFGHIJKLM"), list("NOPQRSTUVWXYZ"), list("0123456789-_")]
NAME_CHARS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_ ")


def clean_name(s):
    """Preset names: A-Z, 0-9, - _ and space, at most NAME_MAX characters."""
    return " ".join("".join(c for c in str(s).upper() if c in NAME_CHARS).split())[:NAME_MAX]


APP_NAME = "BRICKELEMENTS"
VERSION = "0.4.0"
BETA = "BETA 1"                # shown at start and on the SET page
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
    BELEM_DEVICE=<name> forces one (desktop tests). The joystick name is checked again once pygame is up."""
    forced = os.environ.get("BELEM_DEVICE", "").strip().lower()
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
USER_FILE = os.path.join(HERE, "user_presets.json")
ASOUND_CARDS = "/proc/asound/cards"


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def f_pct(v): return f"{v * 100:.0f}%"
def f_time(v): return f"{v * 1000:.0f} ms" if v < 1 else f"{v:.2f} s"
def f_gain(v): return "-inf dB" if v <= 0.0001 else f"{20 * math.log10(v):+.1f} dB"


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
ROUTES = ["1+2 Stereo", "1 to both", "2 to both", "Mono sum"]
LATENCY_NAMES = ["Low", "Mid", "Safe"]
LATENCY_FRAMES = [384, 768, 1536]          # output buffer: 8 / 16 / 32 ms
PRESET_DEFAULTS = dict(on=1, tempo=90.0, routing=0, balance=0.5, spread=0.0, owidth=1.0, freeze=0,
                       cmp_type=0, cmp_thr=-24.0, cmp_ratio=3.0, cmp_atk=0.01, cmp_rel=0.25, cmp_makeup=3.0,
                       cmp_mix=1.0, cmp_swell=0.6,
                       amp_type=0, amp_gain=0.3, amp_bass=0.5, amp_mid=0.5, amp_treble=0.5, amp_cab=0, amp_level=1.0, amp_model="", amp_ir="",
                       eq_type=0, eq_lcut=20.0, eq_low=0.0, eq_lowf=120.0, eq_lmid=0.0, eq_lmidf=500.0, eq_hmid=0.0,
                       eq_hmidf=2500.0, eq_high=0.0, eq_highf=6000.0, eq_hcut=20000.0, eq_q=0.8, order=0,
                       rev_shift=12, dly_modsync=0,
                       ef_thr=-40.0, ef_atk=0.03, ef_rel=0.6, ef_floor=300.0, ef_mode=0,
                       flt_type=0, ef_range=0.6, ef_res=0.3, ef_mix=1.0, flt_pos=0,
                       mod_type=0, mod_rate=0.5, mod_sync=0, mod_depth=0.5, mod_color=0.5, mod_mix=0.5,
                       dly_type=1, dly_time=0.48, dly_sync=0, dly_fb=0.45, dly_mix=0.3, dly_mode=1, dly_width=1.0,
                       dly_hicut=6000.0, dly_locut=120.0, dly_moddepth=0.2, dly_modrate=0.5, dly_color=0.3,
                       rev_type=3, rev_decay=0.7, rev_pre=0.03, rev_damp=0.45, rev_locut=120.0, rev_mod=0.4,
                       rev_color=0.8, rev_mix=0.35, gl_events=-1, gl_trig=0)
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
               "flt_type", "ef_range", "ef_res", "ef_mix", "flt_pos"]
STATUS_KEYS = ["in_l", "in_r", "out_l", "out_r", "load", "underruns", "cap_xruns", "rs_under", "fill", "ppm",
               "cap_open", "play_open", "rt", "cap_period", "play_buffer", "cur_time", "blocks", "cap_rate",
               "target", "priming", "cap_ch", "rs_over", "play_period", "rt_cap", "cap_frames", "cap_reads", "cap_raw",
               "cap_buffer", "cap_opens", "wpos", "nan_resets", "gr", "glitch_ev", "glitch_count", "frz", "tank_pk",
               "tank_clip", "dly_tail", "rev_tail", "cap_fmt", "cap_max_l", "cap_max_r",
               "tun_pk", "perf_y", "perf_x", "nx_load", "ef_amt", "ef_lvl"]
ELEMENT_KEYS = ["el_water", "el_depth", "el_current", "el_drops", "el_fire", "el_heat", "el_flame", "el_sparks", "el_ash",
                "el_air", "el_breath", "el_wind", "el_height", "el_earth", "el_matter", "el_weight", "el_slide", "el_layers"]
ENGINE_KEYS += ELEMENT_KEYS
STATUS_KEYS += ["wave", "heat", "surf", "drops", "sparks", "mix", "gust", "sed", "slides", "grains"]

ELEMENTS = ["el_water", "el_earth", "el_air", "el_fire"]    # also their order on screen, left to right
NAMES = {"el_water": "WATER", "el_fire": "FIRE", "el_air": "AIR", "el_earth": "EARTH"}
BUTTONS = {"y": "el_water", "a": "el_fire", "x": "el_air", "b": "el_earth"}
MIXES = {frozenset(("el_water", "el_fire")): "STEAM", frozenset(("el_water", "el_air")): "FOG",
         frozenset(("el_water", "el_earth")): "MUD", frozenset(("el_fire", "el_air")): "WILDFIRE",
         frozenset(("el_fire", "el_earth")): "LAVA", frozenset(("el_air", "el_earth")): "DUST"}


def _pc(key, label):
    return Param(key, label, "lin", 0, 1, 0.02)


WATER_PARAMS = [_pc("el_depth", "Depth"), _pc("el_current", "Current"), _pc("el_drops", "Drops")]
FIRE_PARAMS = [_pc("el_heat", "Heat"), _pc("el_flame", "Flame"), _pc("el_sparks", "Sparks"), _pc("el_ash", "Ash")]
AIR_PARAMS = [_pc("el_wind", "Wind"), _pc("el_height", "Height")]
EARTH_PARAMS = [Param("el_matter", "Matter", "enum", opts=["Stone", "Wood", "Metal", "Clay"]), _pc("el_weight", "Weight"),
                _pc("el_slide", "Landslide"), _pc("el_layers", "Layers")]
REV_TYPES = ["Off", "Room", "Plate", "Hall", "Cloud", "Shimmer", "Bloom"]
SPACE_PARAMS = [Param("rev_type", "Type", "enum", opts=REV_TYPES), Param("rev_mix", "Mix", "lin", 0, 1, 0.02),
                Param("rev_decay", "Decay", "lin", 0, 1, 0.02), Param("rev_damp", "Damping", "lin", 0, 1, 0.02)]
P_SOURCE = Param("source", "Source", "source", scope="ui")
P_USBIN = Param("usbin", "Input", "usbin", scope="ui")
P_ROUTE = Param("route", "Channels", "enum", opts=ROUTES, scope="ui")
P_INGAIN = Param("ingain", "In gain", "lin", 0, 4, 0.05, f_gain, scope="ui")
P_LEVEL = Param("outgain", "Level", "lin", 0, 1.5, 0.02, f_gain, scope="ui")
P_LATENCY = Param("latency", "Latency", "enum", opts=LATENCY_NAMES, scope="ui")

STATE_KEYS = [k for k in ELEMENT_KEYS if k not in ELEMENTS and k != "el_breath"] + ["rev_type", "rev_mix", "rev_decay", "rev_damp"]
BASE = dict(PRESET_DEFAULTS, cmp_type=0, amp_type=0, mod_type=0, dly_type=0, rev_type=4, rev_mix=0.25, rev_decay=0.6,
            el_water=0.0, el_depth=0.75, el_current=0.45, el_drops=0.5,
            el_fire=0.0, el_heat=0.5, el_flame=0.5, el_sparks=0.5, el_ash=0.4,
            el_air=0.0, el_breath=0.0, el_wind=0.5, el_height=0.35,
            el_earth=0.0, el_matter=0, el_weight=0.45, el_slide=0.5, el_layers=0.5)


def _st(name, **kw):
    return name, {k: v for k, v in dict(BASE, **kw).items() if k in STATE_KEYS or k in ELEMENTS}


# factory presets, 0-15, read-only (a program change picks 0-127; 16-127 are the user's own)
FACTORY = [
    _st("DRY LAND"),
    _st("DEEP SEA", el_water=1.0, el_depth=0.75, el_current=0.7, el_drops=0.3, rev_type=6, rev_mix=0.4, rev_decay=0.75),
    _st("RAIN", el_water=0.6, el_depth=0.15, el_current=0.25, el_drops=1.0, rev_mix=0.35, rev_decay=0.7),
    _st("BLAZE", el_fire=1.0, el_heat=0.85, el_flame=0.8, el_sparks=0.7, el_ash=0.4, rev_type=3, rev_mix=0.2),
    _st("HIGH WIND", el_air=0.9, el_wind=0.8, el_height=0.5, rev_mix=0.35, rev_decay=0.7),
    _st("OLD WOOD", el_earth=0.8, el_matter=1, el_weight=0.4, el_slide=0.3, el_layers=0.6, rev_type=1, rev_mix=0.25),
    _st("CAVE", el_earth=1.0, el_matter=0, el_weight=0.7, el_slide=0.7, el_layers=0.8, rev_mix=0.45, rev_decay=0.8),
    _st("STEAM", el_water=0.5, el_fire=0.5, rev_mix=0.35, rev_decay=0.7),
    _st("FOG", el_water=0.5, el_air=0.5, rev_mix=0.45, rev_decay=0.8),
    _st("MUD", el_water=0.5, el_earth=0.5, rev_type=1, rev_mix=0.2),
    _st("LAVA", el_fire=0.5, el_earth=0.5, el_heat=0.7, rev_type=3, rev_mix=0.25),
    _st("WILDFIRE", el_fire=0.5, el_air=0.5, el_heat=0.7, el_flame=0.8, el_sparks=0.8, el_wind=0.8, rev_mix=0.25),
    _st("DUST", el_air=0.5, el_earth=0.5, el_wind=0.8, rev_mix=0.35),
    _st("HOT SPRING", el_water=0.7, el_fire=0.3, el_depth=0.5, el_drops=0.7, el_heat=0.6, rev_mix=0.35, rev_decay=0.7),
    _st("BLACKSMITH", el_earth=0.7, el_fire=0.3, el_matter=2, el_weight=0.3, el_slide=0.2, el_heat=0.7, el_sparks=0.9, rev_type=3,
        rev_mix=0.25),
    _st("SEA BREEZE", el_water=0.3, el_air=0.7, el_depth=0.4, el_current=0.6, el_wind=0.6, el_height=0.3, rev_type=6, rev_mix=0.4,
        rev_decay=0.75),
]
NUM_FACTORY, NUM_PRESETS = len(FACTORY), 128
LAST = "LAST"                    # the last sound changed and not saved


def clean_state(d, name=""):
    """A preset from a file, made safe: unknown things dropped, values in range, two elements at most, 100% together at most."""
    v = d.get("params", {})
    p = {k: BASE[k] for k in STATE_KEYS + ELEMENTS}
    for k in p:
        x = v.get(k)
        if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x):
            p[k] = int(clamp(x, 0, 6)) if k == "rev_type" else int(clamp(x, 0, 3)) if k == "el_matter" else clamp(float(x), 0.0, 1.0)
    on = [k for k in ELEMENTS if k in d.get("on", [])][:2]
    tot = sum(p[k] for k in on)
    for k in ELEMENTS:
        p[k] = 0.0 if k not in on else p[k] / max(1.0, tot)
    ctl = d.get("ctl")
    return dict(name=clean_name(d.get("name", name)) or name, params=p, on=on, ctl=ctl if ctl in on else on[0] if on else None)


def factory(i):
    name, st = FACTORY[i]
    return clean_state(dict(name=name, params=st, on=[k for k in ELEMENTS if st[k] > 0]))

# ----------------------------------------------------------------------------- native engine

def load_lib():
    import ctypes as C
    import platform
    m = platform.machine().lower()
    name = {"aarch64": "libbelem_aarch64.so", "arm64": "libbelem_aarch64.so", "x86_64": "libbelem_x86_64.so",
            "amd64": "libbelem_x86_64.so"}.get(m)
    if not name or not sys.platform.startswith("linux"):
        _fatal(f"no native engine for {sys.platform}/{m} (BrickElements needs Linux: the Brick or a Linux PC)")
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
    for fn in ("eng_device", "eng_cap_device", "eng_error", "eng_cap_error"):
        getattr(lib, fn).restype, getattr(lib, fn).argtypes = cs, [vp]
    print(f"dsp: native {name} (version {lib.belem_version()})", flush=True)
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

    def text(self, fn):
        return getattr(self.lib, fn)(self.h).decode(errors="replace")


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
PB_CC = 128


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


# ----------------------------------------------------------------------------- dot-matrix LCD (same as the other apps)
LCD_W, LCD_H, DOT = 256, 192, 4       # DOT is set again from the screen size before the LCD is built
LCD_BG = (30, 10, 2)          # glass
LCD_GHOST = (52, 20, 5)       # unlit dots, just visible
LCD_LIT = (255, 138, 36)      # lit dots
LCD_BAR = (235, 127, 33)      # solid selection bars (text inside is punched out)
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


# Each element has its own display colour: (glass, unlit dot, lit dot, selection bar)
ELEMENT_COLOURS = {
    "el_water": ((2, 11, 34), (9, 26, 60), (92, 178, 255), (74, 158, 240)),
    "el_fire": ((32, 3, 2), (58, 9, 5), (255, 56, 30), (238, 46, 24)),
    "el_air": ((14, 18, 22), (32, 40, 46), (226, 244, 255), (204, 226, 240)),
    "el_earth": ((8, 19, 6), (20, 39, 14), (146, 214, 84), (124, 192, 68)),
}


class TintLCD(LCD):
    """The LCD with colours that can change while you play. The dot pattern repeats, so a new colour is a 4 x 4 pixel
    tile copied over the layers (a few fast blits), not a new full-screen picture. The scene on the PLAY page has two
    zones with colours of their own, left and right of `split`."""

    def __init__(self, palette):
        super().__init__(glow=False, palette=palette)
        self.main = self.layers(PALETTES[self.palette])
        self.elem = {k: self.layers(c) for k, c in ELEMENT_COLOURS.items()}
        self.side = [self.main, self.main]
        self.pal = PALETTES[self.palette]
        self.zone = self.zone_prev = None          # (x, y, w, h, split, left element, right element) in dots, or None
        self.repaint = True
        self.tints = 0

    @staticmethod
    def spread(surf, a):
        """Fill surf with a small pixel tile, doubling the copied area each time."""
        surf.blit(LCD._surf(a), (0, 0))
        w, h = surf.get_size()
        n = 4
        while n < w:
            surf.blit(surf, (n, 0), area=(0, 0, min(n, w - n), 4))
            n *= 2
        n = 4
        while n < h:
            surf.blit(surf, (0, n), area=(0, 0, w, min(n, h - n)))
            n *= 2

    def layers(self, pal, into=None):
        size = (LCD_W * DOT, LCD_H * DOT)
        s = into or [pygame.Surface(size, 0, 32) for _ in range(3)] + [None]
        tile = np.array([[0.55, 0.95, 0.55, 0], [0.95, 1, 0.95, 0], [0.55, 0.95, 0.55, 0], [0, 0, 0, 0]], np.float32)[..., None]
        bg, ghost, lit, bar = (np.array(c, np.float32) for c in pal)
        off, on = bg + tile * (ghost - bg), bg + tile * (lit - bg)
        for surf, a in zip(s, (off, on - off, tile * (bar - bg))):
            self.spread(surf, a)
        s[3] = tuple(int(v) for v in pal[3])
        return s

    def tint(self, pal):
        self.pal = pal
        self.layers(pal, self.main)
        self.repaint = True
        self.tints += 1

    def compose(self, dest, full=False):
        barmask = np.zeros((LCD_H, LCD_W), bool)
        for x, y, w, h in self.bars:
            barmask[y:y + h, x:x + w] = True
        state = (self.lit.copy(), self.holes.copy(), barmask)
        if full or self.repaint or self.prev is None or (self.zone and self.zone[5:]) != (self.zone_prev and self.zone_prev[5:]):
            regions = [(0, 0, LCD_W, LCD_H)]
        else:
            diff = (state[0] ^ self.prev[0]) | (state[1] ^ self.prev[1]) | (state[2] ^ self.prev[2])
            if self.zone and self.zone != self.zone_prev:          # the border moved: repaint what changed side
                x, y, w, h, sp = self.zone[:5]
                a, b = sorted((sp, self.zone_prev[4]))
                diff[y:y + h, a:b + 1] = True
            regions = self._regions(diff)
        self.prev, self.zone_prev, self.repaint = state, self.zone, False
        if not regions:
            return []
        white, zero = np.uint32(0xFFFFFF), np.uint32(0)
        pygame.surfarray.blit_array(self.low, np.where(self.lit, white, zero).T)
        has_holes = bool(self.holes.any())
        if has_holes:
            pygame.surfarray.blit_array(self.low_h, np.where(self.holes, white, zero).T)
        rects = []
        for reg in regions:
            for x, y, w, h, lay in self.pieces(*reg):
                off_s, diff_s, hole_s, bar_col = lay
                r = pygame.Rect(x * DOT, y * DOT, w * DOT, h * DOT)
                dest.blit(off_s, r.topleft, area=r)
                part = pygame.transform.scale(self.low.subsurface((x, y, w, h)), r.size)
                part.blit(diff_s, (0, 0), area=r, special_flags=pygame.BLEND_MULT)
                dest.blit(part, r.topleft, special_flags=pygame.BLEND_ADD)
                for bx, by, bw, bh in self.bars:
                    ix, iy = max(bx, x), max(by, y)
                    iw, ih = min(bx + bw, x + w) - ix, min(by + bh, y + h) - iy
                    if iw <= 0 or ih <= 0:
                        continue
                    br = pygame.Rect(ix * DOT, iy * DOT, iw * DOT, ih * DOT)
                    dest.fill(bar_col, br)
                    if has_holes and self.holes[iy:iy + ih, ix:ix + iw].any():
                        hp = pygame.transform.scale(self.low_h.subsurface((ix, iy, iw, ih)), br.size)
                        hp.blit(hole_s, (0, 0), area=br, special_flags=pygame.BLEND_MULT)
                        dest.blit(hp, br.topleft, special_flags=pygame.BLEND_SUB)
            rects.append(pygame.Rect(reg[0] * DOT, reg[1] * DOT, reg[2] * DOT, reg[3] * DOT))
        return rects

    def pieces(self, x, y, w, h):
        """Cut a changed area where the colour changes: above the scene, its left and right side, around and below it."""
        if self.zone is None:
            return [(x, y, w, h, self.main)]
        zx, zy, zw, zh, sp = self.zone[:5]
        self.side = [self.elem.get(k, self.main) for k in self.zone[5:]]
        cuts = [(x, y, w, min(y + h, zy) - y, self.main)]
        ya, yb = max(y, zy), min(y + h, zy + zh)
        for a, b, lay in ((0, zx, self.main), (zx, sp, self.side[0]), (sp, zx + zw, self.side[1]), (zx + zw, LCD_W, self.main)):
            xa, xb = max(x, a), min(x + w, b)
            cuts.append((xa, ya, xb - xa, yb - ya, lay))
        yc = max(y, zy + zh)
        cuts.append((x, yc, w, y + h - yc, self.main))
        return [c for c in cuts if c[2] > 0 and c[3] > 0]


PAGES = ["PLAY", "WATER", "FIRE", "AIR", "EARTH", "SPACE", "SET", "MIDI"]
P_DISPLAY = Param("display", "Base", "enum", opts=PALETTE_NAMES, scope="ui")
P_TINT = Param("tint", "Follow", "enum", opts=["Off", "Elements"], scope="ui")
P_CLEAR = Param("clear_preset", "Clear preset", "action", scope="ui")
P_PROGCH = Param("progch", "Prog change", "enum", opts=OFFON, scope="ui")
P_ON = Param("on", "Effect", "enum", opts=["Bypass", "On"])
# Y X A B choose the element (press = on and in control, twice quickly = off), at most two at a time.
# The D-pad belongs to the element in control: up / down its level, left / right the mix of the two.
SAVE_HOLD = 1.0                  # START held this long = save the sound
DOUBLE = 0.32                    # two presses within this time = a double press
# how much each element steps back when a mix is complete (as in elements.h)
STEP_BACK = {("STEAM", "el_water"): 0.9, ("STEAM", "el_fire"): 0.95, ("FOG", "el_water"): 0.8, ("FOG", "el_air"): 0.8,
             ("MUD", "el_water"): 0.75, ("MUD", "el_earth"): 0.75, ("LAVA", "el_fire"): 0.7, ("LAVA", "el_earth"): 0.7,
             ("DUST", "el_air"): 0.5, ("DUST", "el_earth"): 0.6}
HOLD = 0.28                      # holding longer than this moves the level continuously
STEP = 0.05                      # one press
RISE = 1.8                       # seconds from 0 to 100% while held
FADE = 0.45                      # seconds from 100% to 0 for switching off and double presses
CALM_FADE = 1.6
BAYER = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]], np.float32) / 16 + 1 / 32


class Scene:
    """The picture on the PLAY page: one or two elements side by side, drawn from what the engine is doing (waves, heat,
    gusts, sediment, drops, sparks, grains). The border follows the mix, and near 50 / 50 the new state covers both."""

    W, H = 252, 104

    def __init__(self):
        self.sp, self.split, self.shown = 0, 126.0, None
        self.t, self.tf, self.ta = 0.0, 0.0, 0.0
        self.rng = np.random.default_rng(5)
        self.bits = []                    # [kind, x, y, vx, vy, age]
        self.seen = {}
        self.dith = np.tile(BAYER, (self.H // 4 + 1, self.W // 4 + 1))[:self.H, :self.W]
        self.xs = np.arange(self.W, dtype=np.float32)
        self.ys = np.arange(self.H, dtype=np.float32)[:, None]
        self.up = self.H - self.ys
        self.strata = np.cumsum(self.rng.integers(6, 15, 14))
        self.dash = self.rng.random((26, 3))
        self.blobs = self.rng.random((9, 3)).astype(np.float32)

    # ---- one element, drawn across the whole picture (only its side is used)
    def water(self, v, s, dt):
        H, W, xs, t = self.H, self.W, self.xs, self.t
        surf = (np.sin(xs * 0.055 + t * 1.7) * 0.5 + np.sin(xs * 0.023 - t * 1.1) * 0.6
                + np.sin(xs * 0.11 + t * 2.9) * 0.22) * (1.0 + 9.0 * s["wave"]) * (0.25 + 0.75 * min(1.0, v * 4))
        top = H - 6 - v * (H - 34) + surf - s["surf"] * 5 * min(1.0, v * 4)
        self.top = top
        d = self.ys - top[None, :]
        sway = (6 * np.sin(np.arange(H) * 0.12 + t * 0.9)).astype(int)
        pat = self.dith[np.arange(H)[:, None], (np.arange(W)[None, :] + sway[:, None]) % W]
        return (d >= 0) & ((d < 1.6) | (np.clip(0.10 + d / H * 0.55, 0, 0.6) > pat))

    def flames(self, v, s, dt):
        H, xs, up = self.H, self.xs[None, :], self.up
        src = v * (0.4 + 0.6 * s["heat"])
        self.tf += dt * (1.6 + 2.4 * s["heat"])
        tf = self.tf
        xx = xs + (up * 0.16) * np.sin(up * 0.075 - tf * 2.1 + xs * 0.02)
        tong = (np.abs(np.sin(xx * 0.083 + tf * 0.5)) * 0.42 + np.abs(np.sin(xx * 0.137 - tf * 0.8 + 1.7)) * 0.33
                + 0.25 * np.sin(xx * 0.041 + tf * 1.3) + 0.12 * np.sin(xx * 0.31 + tf * 3.1))
        hgt = np.maximum(3.0, src * H * (0.28 + 0.95 * tong))
        q = up / hgt                                                                  # 0 ground .. 1 tip
        dens = np.where(q < 1, 1.0 - 0.95 * np.minimum(q, 1) ** 1.3, 0)
        core = (q > 0.12) & (q < 0.42 + 0.1 * np.sin(xx * 0.2 + tf * 2))
        dens = np.where(core, dens * 0.45, dens)
        return (dens > self.dith) | ((q < 1) & (q > 1 - 2.2 / hgt))

    def wind(self, v, s, dt):
        """Long lines of air: more of them with more air, faster and longer with every gust."""
        H, W = self.H, self.W
        img = np.zeros((H, W), bool)
        self.ta += dt * (25 + 190 * s["gust"])
        n = int(2 + v * (len(self.dash) - 2) + 0.5) if v > 0.004 else 2
        for j in range(n):
            a, b, c = self.dash[j]
            y = 4 + ((j * 0.618) % 1.0) * (H - 8)
            yy = y + np.sin(self.xs * (0.018 + 0.02 * b) + self.t * (0.8 + a) + j) * (2 + 6 * c * (0.4 + s["gust"]))
            period, ln = 90 + 90 * b, (14 + 50 * a) * (0.6 + 0.9 * s["gust"])
            on = (self.xs - self.ta * (0.6 + 0.8 * c) + j * 37) % period < ln
            yi = np.clip(yy.astype(int), 0, H - 2)[on]
            xi = np.flatnonzero(on)
            img[yi, xi] = True
            if j % 3 == 0:
                img[yi + 1, xi] = True
        return img

    def ground(self, v, s, dt):
        """Layers of rock. They pile up with what you play, and shake when a piece falls."""
        H, xs = self.H, self.xs[None, :]
        new = int(s["slides"]) - self.seen.get("quake", int(s["slides"]))
        self.seen["quake"] = int(s["slides"])
        self.quake = max(0.0, getattr(self, "quake", 0.0) - dt * 3) if new <= 0 else 1.0
        top = H - 5 - v * (H - 26) - 6 * s["sed"] * min(1.0, v * 4)
        rough = 2.2 * np.sin(xs * 0.071) + 1.6 * np.sin(xs * 0.19 + 1) + 1.2 * np.sign(np.sin(xs * 0.043 + 2))
        shake = self.quake * 1.6 * np.sin(self.t * 60)
        d = self.ys - (top + rough + shake)
        depth = d + 1.8 * np.sin(xs * 0.035 + 0.6) + 1.2 * np.sin(xs * 0.09)
        k = np.searchsorted(self.strata, depth.ravel()).reshape(depth.shape)
        dens = np.array([0.55, 0.16, 0.36, 0.10, 0.46, 0.22, 0.62, 0.14, 0.4, 0.2, 0.5, 0.12, 0.34, 0.2, 0.5], np.float32)[k]
        line = np.zeros_like(d, bool)
        line[1:] = k[1:] != k[:-1]
        crack = np.abs(((xs + 9 * np.sin(self.ys * 0.21) + 60) % 83) - 40) < 0.6
        return (d >= 0) & (((dens > self.dith) & ~crack) | line | (d < 1.5))

    def draw(self, L, x0, y0, s, els, lv, state, dt):
        """els: the elements that are on, left to right; lv: their levels; state: (name, 0..1) of the mix."""
        W, H, rng = self.W, self.H, self.rng
        dt = min(dt, 0.15)
        self.t += dt
        t = self.t
        if len(els) == 2:
            a, b = lv
            want = 44 + (W - 88) * (a / (a + b) if a + b > 0.01 else 0.5)
        else:
            want = W
        if self.shown != tuple(els):
            self.shown, self.split, self.bits = tuple(els), want, []
        self.split += (want - self.split) * min(1.0, dt * 6)
        sp = self.sp = int(clamp(self.split, 0, W))
        fn = {"el_water": self.water, "el_fire": self.flames, "el_air": self.wind, "el_earth": self.ground}
        img = np.zeros((H, W), bool)
        span = {}
        for i, k in enumerate(els):
            xa, xb = (0, sp) if i == 0 else (sp, W)
            span[k] = (xa, xb)
            img[:, xa:xb] = fn[k](lv[i], s, dt)[:, xa:xb]
        name, m = state
        # things that just happened in the engine
        for key, el in (("drops", "el_water"), ("sparks", "el_fire"), ("slides", "el_earth"), ("grains", None)):
            new = int(s[key]) - self.seen.get(key, int(s[key]))
            self.seen[key] = int(s[key])
            if el and el in span:
                xa, xb = span[el]
                for _ in range(min(max(new, 0), 4)):
                    x = rng.uniform(xa + 3, xb - 3)
                    if key == "drops":
                        self.bits.append(["drop", x, 0.0, 0.0, 60.0, 0.0])
                    elif key == "sparks":
                        self.bits.append(["spark", x, H * 0.75, rng.uniform(-30, 30), rng.uniform(-110, -50), 0.0])
                    else:
                        for _ in range(4):
                            self.bits.append(["rock", rng.uniform(xa + 3, xb - 3), 8.0, rng.uniform(-14, 14), 10.0, 0.0])
        if m > 0.02 and name in ("STEAM", "FOG"):
            # a cloud over both: steam climbs from the border, fog lies low and drifts
            xs, ys = self.xs[None, :], self.ys
            if name == "STEAM":
                f = (np.sin(xs * 0.045 + np.sin(ys * 0.05 + t * 0.7) * 1.6 + t * 0.35) + np.sin(ys * 0.10 + t * 1.5 + xs * 0.021)
                     + 0.8 * np.sin((xs - ys) * 0.067 + t * 0.9))
                body = 1.25 - np.abs(xs - sp) / (W * 0.72) - np.maximum(0, ys - H * 0.72) / 28
            else:
                f = (np.sin(xs * 0.028 - t * 0.5) + np.sin(ys * 0.13 + np.sin(xs * 0.03 + t * 0.3) * 1.3)
                     + 0.6 * np.sin(xs * 0.071 - t * 0.8 + ys * 0.04))
                body = 0.75 + 0.35 * np.sin(ys * 0.045 + t * 0.2)
            dens = np.clip((f * 0.24 + 0.42) * body, 0, 1) * m * (0.95 if name == "STEAM" else 0.6)
            img = (dens > self.dith) | (img & (dens < 0.10 + 0.4 * (1 - m)))
        elif m > 0.02 and name in ("LAVA", "MUD"):
            # slow bubbles through both sides
            xs, ys = self.xs[None, :], self.ys
            speed = (9 + 22 * s["heat"]) if name == "LAVA" else 5
            nb = int(2 + 7 * m)
            for j in range(nb):
                bx, by, br = self.blobs[j]
                self.blobs[j, 1] = by = by + dt * speed * (0.6 + br) / H
                if by > 1.15:
                    self.blobs[j] = bx, by, br = rng.random(), -0.1, rng.random()
                rad = (5 + 13 * br) * (0.6 + 0.4 * m) * min(1.0, 0.4 + by)
                cx, cy = 10 + bx * (W - 20), H - by * H * 0.95
                sq = 1.0 if name == "LAVA" else 1.7
                q = ((xs - cx) / sq) ** 2 + (ys - cy) ** 2
                inside = q < rad * rad
                img = np.where(inside, (q > (rad - 1.6) ** 2) | ((q < (rad * 0.55) ** 2) & (self.dith < 0.35)), img)
        elif m > 0.02 and name in ("DUST", "WILDFIRE") and rng.random() < dt * 60 * m * (0.15 + s["gust"]):
            for _ in range(3):
                self.bits.append(["streak", -4.0, rng.uniform(4, H - 8), rng.uniform(120, 320), rng.uniform(-14, 8), 0.0])
        keep = []
        for k, x, y, vx, vy, age in self.bits[-80:]:
            age += dt
            x, y = x + vx * dt, y + vy * dt
            if k == "drop":
                vy += 260 * dt
                xi = int(clamp(x, 0, W - 1))
                if y >= self.top[xi]:
                    k, y, vx, vy, age = "ring", float(self.top[xi]), 0.0, 0.0, 0.0
                else:
                    img[max(0, int(y) - 3):max(0, int(y)) + 1, xi:xi + 2] = True
            elif k == "ring":
                rr, yi = int(2 + age * 34), int(clamp(y, 2, H - 2))
                xa, xb = span.get("el_water", (0, 0))
                for sx in (x - rr, x + rr):
                    if xa <= sx < xb - 2:
                        img[yi - 2:yi, int(sx):int(sx) + 2] = True
                if age > 0.5:
                    continue
            elif k == "spark":
                vy += 60 * dt
                if age > 0.9 or not (0 <= x < W - 1 and 0 <= y < H - 1):
                    continue
                img[int(y):int(y) + 2, int(x):int(x) + 2] = True
            elif k == "rock":
                vy += 190 * dt
                if y > H - 5 or not 1 <= x < W - 4:
                    continue
                img[int(y):int(y) + 3, int(x):int(x) + 3] = True
            else:                                                   # streak: dust or embers on the wind
                if x > W + 6:
                    continue
                xa, xb, yi = int(max(0, x - 5)), int(clamp(x, 0, W)), int(clamp(y, 0, H - 2))
                img[yi:yi + (2 if vx > 220 else 1), xa:xb] = True
            keep.append([k, x, y, vx, vy, age])
        self.bits = keep
        L.lit[y0:y0 + H, x0:x0 + W] |= img


BTN_TARGETS = [("y", "Y  Water"), ("x", "X  Air"), ("a", "A  Fire"), ("b", "B  Earth"), ("up", "Up"), ("down", "Down"),
               ("left", "Left"), ("right", "Right")]
KNOB_TARGETS = [("level", "Level"), ("mix", "Mix")]
MIDI_KINDS = ("cc", "note", "bend", "prog")
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def midi_name(m):
    """How a learned control is shown: CC21 CH1, NOTE C3 CH10, BEND CH1, PROG5 CH1."""
    if not m:
        return "-"
    kind, ch, num = m
    what = {"cc": f"CC{num}", "note": f"{NOTE_NAMES[num % 12]}{num // 12 - 1}", "bend": "BEND", "prog": f"PROG{num}"}[kind]
    return f"{what} CH{ch}"


class ElementsMidi(Midi):
    """The same reader as the other apps, but it hands over every message: (time, kind, channel, number, value)."""

    def _feed(self, st, data):
        for b in data:
            if b >= 0xF8:
                continue                                        # clock and the like
            if b >= 0x80:
                st["sysex"] = b == 0xF0
                st["status"] = b if b < 0xF0 else 0
                st["data"] = []
                continue
            if st["sysex"] or not st["status"]:
                continue
            st["data"].append(b)
            hi, ch = st["status"] & 0xF0, (st["status"] & 15) + 1
            if len(st["data"]) < (1 if hi in (0xC0, 0xD0) else 2):
                continue
            d, st["data"] = st["data"], []
            ev = {0x90: ("note", d[0], d[-1]), 0x80: ("note", d[0], 0), 0xB0: ("cc", d[0], d[-1]),
                  0xE0: ("bend", 0, d[-1]), 0xC0: ("prog", d[0], 127)}.get(hi)
            self.activity = time.time()
            self.seen += 1
            if ev is None or (ev[0] == "cc" and ev[1] >= 120):
                continue
            with self.lock:
                self.events = self.events[-500:] + [(time.time(), ev[0], ch, ev[1], ev[2])]
            if self.seen <= 40:
                print(f"midi: {ev[0]} {ev[1]} = {ev[2]} (channel {ch})", flush=True)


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
        pygame.display.set_caption("BrickElements")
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
        self.load_settings()
        self.lcd = self.make_lcd()
        self.splash("1/2  Starting audio")
        self.engine = Engine(load_lib())
        # MIDI is read from the very start, even if nothing uses it yet: a USB synth that sends MIDI (every note you
        # play) can wait about a second for each note when nobody reads it
        self.midi = ElementsMidi(self)
        self.learn, self.learn_t = None, 0.0               # MIDI page: the row waiting for a control
        self.midi_down = set()                             # learned buttons held down now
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

        if self.engine.threaded:
            threading.Thread(target=self._audio_log, daemon=True).start()
        self.on = []                                       # elements switched on, at most two
        self.ctl = None                                    # the one the D-pad controls
        self.fades = {}                                    # element -> (level it goes to, seconds for 0..100%)
        self.calm = None                                   # START: the mix to go back to
        self.cur = None                                    # None (nothing recalled yet), a preset number or LAST
        self.ref = None                                    # the preset as it was recalled, to see what changed
        self.dialog = None
        self.last_press = {}                               # button -> time, to see a double press
        self.moving = {}                                   # D-pad button -> when it went down (PLAY page)
        self.tint_cur, self.tint_t = None, time.time()
        self.push()
        self.splash("2/2  Ready")
        time.sleep(max(0.0, 1.0 - (time.time() - self._splash_t0)))
        self.scene = Scene()
        self.page = 0
        self.sel = [0] * len(PAGES)
        self.held = {}
        self.toast = ("", 0.0)
        self.select_combo = self.start_combo = False
        self.dirty = self.running = True
        self.last_input = "pad" if ON_DEVICE else "keyboard"
        self.last_card_scan = 0.0
        self.logged_inputs = 0
        self.last_loop = self.last_scene = time.time()
        self.key_map = {
            pygame.KSCAN_UP: "up", pygame.KSCAN_DOWN: "down", pygame.KSCAN_LEFT: "left", pygame.KSCAN_RIGHT: "right",
            pygame.KSCAN_A: "y", pygame.KSCAN_D: "a", pygame.KSCAN_W: "x", pygame.KSCAN_S: "b",
            pygame.KSCAN_LEFTBRACKET: "l1", pygame.KSCAN_RIGHTBRACKET: "r1", pygame.KSCAN_COMMA: "l2",
            pygame.KSCAN_PERIOD: "r2", pygame.KSCAN_TAB: "select", pygame.KSCAN_RETURN: "start",
        }
        if self.engine.threaded and self.cur_card is None:
            self.show_toast("Connect a USB audio device", 5)
        else:
            self.show_toast("Hold SELECT to see the controls" if ON_DEVICE else "Desktop test: built-in test sound", 4)

    # ---------- setup
    def splash(self, step):
        print("startup:", step, flush=True)
        if not hasattr(self, "_splash_t0"):
            self._splash_t0 = time.time()
        L = self.lcd
        L.clear()
        L.frame(14, 18, 228, 110)
        L.frame(16, 20, 224, 106)
        L.ctext(128, 32, "BRICK", scale=2)
        L.ctext(128, 52, "ELEMENTS", scale=4)
        for k in range(50):                                  # waves on the left, flames on the right
            x = 28 + k * 4
            if k < 25:
                L.fill(x, 108 + int(round(3 * math.sin(k * 0.8))), 3, 2)
            else:
                h = 3 + int(12 * abs(math.sin(k * 1.9) * math.cos(k * 0.7)))
                L.fill(x, 116 - h, 2, h)
        n, total = (int(v) for v in step.split()[0].split("/"))
        for i in range(total):
            (L.fill if i < n else L.frame)(14 + i * 116, 138, 112, 9)
        L.ctext(128, 156, step.split(None, 1)[1])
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
            self._lcds[name] = TintLCD(name)
        lcd = self._lcds[name]
        lcd.repaint = True
        return lcd

    def load_settings(self):
        self.ui = dict(display=0, latency=0, source="auto", route=0, ingain=1.0, outgain=1.0, volume=1.0, tint=1, midi={}, preset=0, progch=1,
                       usb_devs={})
        self.p = dict(BASE)                                # no element is on at the start
        self.last, self.last_pos, self.recall_last = None, 0.0, False
        self.load_user()
        try:
            with open(SETTINGS_FILE) as f:
                d = json.load(f)
            for k, v in d.get("ui", {}).items():
                if k in self.ui and isinstance(v, type(self.ui[k])) or (k in self.ui and isinstance(v, (int, float))
                                                                       and isinstance(self.ui[k], (int, float))):
                    self.ui[k] = v
            for k, v in d.get("state", {}).items():
                if k in STATE_KEYS and isinstance(v, (int, float)) and math.isfinite(v):
                    self.p[k] = int(clamp(v, 0, 6)) if k == "rev_type" else int(clamp(v, 0, 3)) if k == "el_matter" else clamp(float(v), 0.0, 1.0)
            if isinstance(d.get("last"), dict):
                self.last = clean_state(d["last"], LAST)
                self.last_pos = float(d["last"].get("pos", 0.5))
                self.recall_last = bool(d["last"].get("recall"))
        except FileNotFoundError:
            pass
        except Exception as e:
            print("settings.json ignored:", e, flush=True)
        self.ui["display"] = int(clamp(self.ui["display"], 0, len(PALETTE_NAMES) - 1))
        self.ui["latency"] = int(clamp(self.ui["latency"], 0, 2))
        self.ui["route"] = int(clamp(self.ui["route"], 0, 3))
        self.ui["tint"] = int(clamp(self.ui["tint"], 0, 1))
        ok = {k for k, _ in BTN_TARGETS + KNOB_TARGETS}
        self.ui["midi"] = {k: [m[0], int(m[1]), int(m[2])] for k, m in self.ui["midi"].items()
                           if k in ok and isinstance(m, list) and len(m) == 3 and m[0] in MIDI_KINDS}
        self.ui["progch"] = int(clamp(self.ui["progch"], 0, 1))
        self.ui["preset"] = int(clamp(self.ui["preset"], 0, NUM_PRESETS - 1))
        if self.preset(self.ui["preset"]) is None:
            self.ui["preset"] = 0
        for k, hi in (("ingain", 4.0), ("outgain", 1.5), ("volume", 1.0)):
            self.ui[k] = clamp(float(self.ui[k]), 0.0, hi)

    def save_settings(self):
        try:
            out = dict(ui=self.ui, state={k: self.p[k] for k in STATE_KEYS})
            last, pos, recall = self.last, self.last_pos, self.cur == LAST or (self.cur is None and self.recall_last)
            if self.edited():                                  # a sound not saved yet is never lost, even without quitting
                last, recall = self.snapshot(), True
                pos = self.last_pos if self.cur == LAST else self.ui["preset"] + 0.5
            if last:
                out["last"] = dict(last, pos=pos, recall=recall)
            tmp = SETTINGS_FILE + ".tmp"
            with open(tmp, "w") as f:
                json.dump(out, f, indent=1)
            os.replace(tmp, SETTINGS_FILE)
        except OSError as e:
            print("settings not saved:", e, flush=True)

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

    def _audio_log(self):
        """Write what the audio threads are doing to log.txt: every second for the first 20 s, then
        every 5 s when something changed. This is what to read when there is no sound."""
        t0, last, last_frames, last_key = time.time(), 0.0, -1.0, None
        last_opens, level_at = 0, 0.0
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
                      f"{20 * math.log10(max(s['out_l'], s['out_r'], 1e-6)):.0f}dB err='{key[5]}' midi={','.join(self.midi.devices) or 'none'}:{self.midi.seen} cpu={s['load'] * 100:.0f}% "
                      f"nan_resets={int(s['nan_resets'])} rev_tank_peak={s['tank_pk']:.2f} rev_tank_clips={int(s['tank_clip'])} mix={'+'.join(f'{NAMES[k]} {self.p[k]:.2f}' for k in self.on) or '-'}",
                      flush=True)
                last_key = key

    def push(self):
        v, u = dict(self.p), self.ui
        v.update(trails=1, route=u["route"], ingain=u["ingain"], outgain=u["outgain"] * u["volume"] ** 2,
                 amp_model=0, amp_ir=0, gl_events=0)
        self.engine.push(v)

    # ---------- settings pages
    def page_layout(self):
        name = PAGES[self.page]
        if name == "WATER":
            return [[("WATER", WATER_PARAMS)]]
        if name == "FIRE":
            return [[("FIRE", FIRE_PARAMS)]]
        if name == "AIR":
            return [[("AIR", AIR_PARAMS)]]
        if name == "EARTH":
            return [[("EARTH", EARTH_PARAMS)]]
        if name == "SPACE":
            return [[("REVERB", SPACE_PARAMS)]]
        if name == "SET":
            return [[("INPUT", [P_SOURCE, P_USBIN, P_ROUTE, P_INGAIN]), ("OUTPUT", [P_ON, P_LEVEL, P_LATENCY, P_CLEAR]),
                     ("SCREEN COLOUR", [P_TINT, P_DISPLAY])]]
        if name == "MIDI":
            return [[("BUTTONS", [Param(k, n, "midi", scope="ui") for k, n in BTN_TARGETS])],
                    [("KNOBS AND PEDALS", [Param(k, n, "midi", scope="ui") for k, n in KNOB_TARGETS]),
                     ("OTHER", [P_PROGCH, Param("midi_clear", "Clear all", "action", scope="ui")])]]
        return []

    def page_params(self):
        return [p for col in self.page_layout() for _, ps in col for p in ps]

    def value_text(self, p):
        if p.kind == "source":
            src = self.ui["source"]
            if src == "auto":
                return "Auto " + (self.src_label(self.cur_card) if self.cur_card else "none")
            return self.src_label(src) if src in dict(capture_cards()) else "USB (off)"
        if p.kind == "usbin":
            return f"Input {self.in_number(self.cur_card, self.cur_dev)}" if self.cur_card else "-"
        if p.kind == "midi":
            return "MOVE IT..." if self.learn == p.key else midi_name(self.ui["midi"].get(p.key))
        if p.key == "clear_preset":
            return f"{self.cur}: PRESS A" if self.cur in self.user else "-"
        if p.kind == "action":
            return "PRESS A"
        v = (self.ui if p.scope == "ui" else self.p)[p.key]
        return p.opts[int(v)] if p.kind == "enum" else p.fmt(v)

    def adjust(self, p, d, mult=1.0):
        self.dirty = True
        if p.kind == "source":
            opts = ["auto"] + [c for c, _ in capture_cards()]
            i = opts.index(self.ui["source"]) if self.ui["source"] in opts else 0
            self.ui["source"] = opts[(i + d) % len(opts)]
            self.last_card_scan = 0.0
            return
        if p.kind == "usbin":
            devs = capture_devices(self.cur_card)
            if len(devs) > 1:
                i = devs.index(self.cur_dev) if self.cur_dev in devs else 0
                self.ui["usb_devs"][self.cur_card] = devs[(i + d) % len(devs)]
                self.last_card_scan = 0.0
            return
        if p.kind in ("midi", "action"):
            return
        t = self.ui if p.scope == "ui" else self.p
        if p.kind == "enum":
            t[p.key] = (int(t[p.key]) + d) % len(p.opts)
            if p.key == "display":
                self.lcd = self.make_lcd()
                self.tint_cur = None
            if p.key == "latency":
                self.engine.lib.eng_set_buffer(self.engine.h, LATENCY_FRAMES[t[p.key]])
            return
        t[p.key] = clamp(round(t[p.key] + d * p.step * mult, 5), p.lo, p.hi)

    # ---------- presets
    def load_user(self):
        self.user = {}
        try:
            with open(USER_FILE) as f:
                d = json.load(f)
            for k, v in d["slots"].items():
                if NUM_FACTORY <= int(k) < NUM_PRESETS and isinstance(v, dict):
                    self.user[int(k)] = clean_state(v, "MY SOUND")
        except FileNotFoundError:
            pass
        except Exception as e:                                 # never write over a file that can't be read
            print("user_presets.json can't be read, kept as user_presets.bad.json:", e, flush=True)
            try:
                os.replace(USER_FILE, USER_FILE.replace(".json", ".bad.json"))
            except OSError:
                pass

    def write_user(self):
        try:
            tmp = USER_FILE + ".tmp"
            with open(tmp, "w") as f:
                json.dump(dict(version=1, slots={str(k): self.user[k] for k in sorted(self.user)}), f, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, USER_FILE)
            return True
        except OSError as e:
            print("presets not saved:", e, flush=True)
            self.show_toast("NOT SAVED: THE CARD CAN'T BE WRITTEN", 3)
            return False

    def preset(self, i):
        return factory(i) if 0 <= i < NUM_FACTORY else self.user.get(i)

    def snapshot(self):
        """The sound as it is, or as it will be when the fades end; during CALM, the mix that waits."""
        lv = {k: 0.0 for k in ELEMENTS}
        for k in self.on:
            lv[k] = self.fades.get(k, (self.p[k],))[0]
        if self.calm and set(self.calm) == set(self.on):
            lv.update(self.calm)
        return dict(name=self.ref["name"] if self.ref else "MY SOUND", params=dict({k: self.p[k] for k in STATE_KEYS}, **lv),
                    on=self.pair(), ctl=self.ctl)

    def edited(self):
        a, b = self.snapshot(), self.ref
        if b is None:
            return bool(self.on)                               # played by hand, never saved
        return set(a["on"]) != set(b["on"]) or any(abs(a["params"][k] - b["params"][k]) > 0.004 for k in b["params"])

    def pos(self):
        return self.last_pos if self.cur == LAST else float(self.ui["preset"])

    def leave(self, step):
        """Going to another preset: a sound not saved is put aside as LAST, right next to where it was."""
        if self.cur == LAST:
            if self.edited():
                self.last = self.snapshot()
        elif self.edited():
            self.last, self.last_pos = self.snapshot(), self.ui["preset"] + (0.5 if step > 0 else -0.5)

    def step_preset(self, step):
        """L2 / R2. The first press after the start brings back the sound of last time."""
        if self.cur is None and not self.on:
            self.load_preset(LAST if self.recall_last and self.last else self.ui["preset"])
            return
        here = self.pos()
        self.leave(step)
        items = [(float(i), i) for i in list(range(NUM_FACTORY)) + sorted(self.user)]
        if self.last:
            items.append((self.last_pos, LAST))
        items.sort(key=lambda t: t[0])
        if self.cur != LAST and self.last and abs(self.last_pos - here) == 0.5 and self.edited():
            items = [t for t in items if t[1] != LAST]         # it was put aside just now: go on, don't stop on it
        after = [t for t in items if t[0] > here] if step > 0 else [t for t in items if t[0] < here][::-1]
        self.load_preset((after or (items if step > 0 else items[::-1]))[0][1])

    def load_preset(self, i):
        st = self.last if i == LAST else self.preset(i)
        if st is None:
            self.show_toast(f"{i} IS EMPTY", 1.2)
            return
        self.cur = i
        if i != LAST:
            self.ui["preset"] = i
        self.ref = clean_state(st, st["name"])
        p = self.ref["params"]
        self.p.update({k: p[k] for k in STATE_KEYS})
        self.on, self.ctl = list(self.ref["on"]), self.ref["ctl"]
        self.fades = {k: (p[k], FADE) for k in ELEMENTS if p[k] != self.p[k]}        # glide to the new mix
        self.calm = None
        self.moving = {}
        self.midi_down = set()
        self.dirty = True
        self.show_toast(self.preset_label(), 1.5)

    def preset_label(self):
        if self.cur is None:
            return "NEW SOUND" if self.on else ""
        star = "*" if self.edited() else ""
        if self.cur == LAST:
            return f"LAST: {self.ref['name']}{star or ' (NOT SAVED)'}"
        return f"{self.cur}{star} {self.ref['name']}"

    def start_save(self):
        self.moving = {}
        self.learn = None
        cur = self.ui["preset"]
        free = next((i for i in range(NUM_FACTORY, NUM_PRESETS) if i not in self.user), NUM_FACTORY)
        self.dialog = dict(kind="slots", idx=cur if self.cur == cur and cur in self.user else free, state=self.snapshot())

    def pick_slot(self, slot, state):
        name = self.user[slot]["name"] if slot in self.user and slot == self.cur else state["name"]
        ask = lambda: self.ask_name(f"NAME FOR {slot}", name, lambda n: self.save_to(slot, n, state))
        if slot in self.user and slot != self.cur:
            self.confirm("OVERWRITE?", [f"{slot} {self.user[slot]['name']}", "WILL BE REPLACED"], ask, self.start_save)
        else:
            ask()

    def save_to(self, slot, name, state):
        old = self.user.get(slot)
        self.user[slot] = clean_state(dict(state, name=name), name)
        if not self.write_user():
            if old is None:
                self.user.pop(slot, None)
            else:
                self.user[slot] = old
            return
        if self.cur == LAST:
            self.last = None                                   # it has a place of its own now
        self.cur, self.ui["preset"] = slot, slot
        self.ref = clean_state(self.user[slot], name)
        self.recall_last = False
        self.save_settings()
        print(f"presets: saved {slot} {name}", flush=True)
        self.show_toast(f"SAVED {slot} {name}", 2)

    def ask_clear(self):
        i = self.cur
        if i not in self.user:
            self.show_toast("ONLY YOUR OWN PRESETS, 16-127", 2)
            return
        self.confirm("CLEAR THIS PRESET?", [f"{i} {self.user[i]['name']}", "IT CAN'T BE UNDONE"], lambda: self.clear_slot(i))

    def clear_slot(self, i):
        old = self.user.pop(i)
        if not self.write_user():
            self.user[i] = old
            return
        self.cur, self.ref = None, None                        # the sound goes on, as a new one
        self.ui["preset"] = max([k for k in self.user if k < i], default=NUM_FACTORY - 1)
        self.show_toast(f"{i} CLEARED", 1.5)

    # ---------- dialogs (as in the other apps)
    def ask_name(self, title, text, on_ok, cancel=("CANCEL", None)):
        self.dialog = dict(kind="keyboard", title=title, text=clean_name(text), on_ok=on_ok,
                           cancel_label=cancel[0], on_cancel=cancel[1], row=0, col=0)

    def confirm(self, title, lines, on_yes, on_no=None, yes="YES"):
        self.dialog = dict(kind="confirm", title=title, lines=lines, on_yes=on_yes, on_no=on_no, yes=yes)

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
        elif d["kind"] == "slots":
            n = NUM_PRESETS - NUM_FACTORY
            k = d["idx"] - NUM_FACTORY
            if btn in ("up", "down"):
                k = (k + (1 if btn == "down" else -1)) % n
            elif btn in ("left", "right", "l2", "r2"):
                k = clamp(k + (10 if btn in ("right", "r2") else -10), 0, n - 1)
            elif btn == "a":
                self.dialog = None
                self.pick_slot(d["idx"], d["state"])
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
        if d["kind"] == "slots":
            L.erase(0, 15, LCD_W, LCD_H - 15)
            L.text(2, 19, "SAVE TO WHICH SLOT?")
            L.rtext(254, 19, "16-127")
            L.hline(0, 29, LCD_W, dotted=True)
            rows = 10
            first = clamp(d["idx"] - rows // 2, NUM_FACTORY, NUM_PRESETS - rows)
            for r in range(rows):
                i = first + r
                y = 34 + r * 12
                label = f"{i:>3} " + (self.user[i]["name"] if i in self.user else "- EMPTY -")
                if i == self.cur:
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
        lines = [d["title"]] + list(d["lines"])
        w, h = 220, len(lines) * 12 + 30
        x, y = (LCD_W - w) // 2, max(18, (LCD_H - h) // 2)
        L.erase(0, y - 3, LCD_W, h + 6)
        L.frame(x, y, w, h)
        L.frame(x + 1, y + 1, w - 2, h - 2)
        for i, line in enumerate(lines):
            L.ctext(128, y + 6 + i * 12, L.fit(line, w - 10))
        yy = y + h - 15
        ok, no = ("A YES", "B NO") if self.last_input == "pad" else ("ENTER YES", "ESC NO")
        L.bar(x + 10, yy - 2, L.width(ok) + 12, 11)
        L.text(x + 16, yy, ok, inv=True)
        L.rtext(x + w - 12, yy, no)

    # ---------- buttons
    def press(self, btn):
        now = time.time()
        self.held[btn] = (now, now + 0.32)
        self.on_button(btn)

    def release_btn(self, btn):
        if btn not in self.held:
            return
        t0 = self.held.pop(btn)[0]
        self.dirty = True
        self.moving.pop(btn, None)
        if btn == "start":
            if not self.start_combo:
                self.calm_or_back()
            self.start_combo = False
        if btn == "select":
            if not self.select_combo and time.time() - t0 < 0.4:
                self.p["freeze"] = 0 if self.p["freeze"] else 1
                self.show_toast("FREEZE ON" if self.p["freeze"] else "FREEZE OFF", 1.0)
            self.select_combo = False

    def other(self, k):
        return next((e for e in self.on if e != k), None)

    def pair(self):
        """The two elements that are on, left to right as on screen."""
        return [k for k in ELEMENTS if k in self.on]

    def choose(self, btn, t=None):
        """Y X A B: one press = on (at 0) and in control of the D-pad; two quick presses = off."""
        k, now = BUTTONS[btn], t or time.time()
        double = now - self.last_press.get(btn, 0) < DOUBLE
        self.last_press[btn] = 0 if double else now
        if double and k in self.on:
            self.on.remove(k)
            self.fades[k] = (0.0, FADE)
            if self.ctl == k:
                self.ctl = self.on[0] if self.on else None
            self.calm = None
            self.show_toast(NAMES[k] + " OFF", 0.8)
        elif k in self.on:
            self.ctl = k
        elif len(self.on) >= 2:
            self.show_toast("TWO ARE ON: PRESS ONE TWICE TO SWITCH IT OFF", 1.8)
        else:
            self.on.append(k)
            self.ctl = k
            self.calm = None
            self.fades[k] = (0.0, FADE)                    # always starts from 0

    def set_level(self, k, v):
        """An element's level. Two elements never go over 100% together: the other one makes room."""
        self.p[k] = v = clamp(v, 0.0, 1.0)
        o = self.other(k)
        if o and self.p[o] > 1.0 - v:
            self.p[o] = max(0.0, 1.0 - v)
            self.fades.pop(o, None)

    def shift_mix(self, d):
        """Left / right with two elements on: the border on screen moves that way, the total stays the same."""
        a, b = self.pair()
        tot = self.p[a] + self.p[b]
        self.p[a] = clamp(self.p[a] + d, 0.0, tot)
        self.p[b] = tot - self.p[a]
        self.fades = {k: f for k, f in self.fades.items() if k not in (a, b)}

    def dpad(self, btn, t=None):
        now = t or time.time()
        double = now - self.last_press.get(btn, 0) < DOUBLE
        self.last_press[btn] = 0 if double else now
        if not self.on:
            return
        self.calm = None
        if btn in ("up", "down"):
            k = self.ctl
            if double:                                     # two quick presses: straight to 100% or to 0
                self.fades[k] = (1.0 if btn == "up" else 0.0, FADE)
                return
            self.fades.pop(k, None)
            self.set_level(k, self.p[k] + (STEP if btn == "up" else -STEP))
            self.moving[btn] = now
        elif len(self.on) == 2:
            if self.p[self.on[0]] + self.p[self.on[1]] < 0.01:
                self.show_toast("PRESS UP FIRST", 1.0)
                return
            self.shift_mix(STEP if btn == "right" else -STEP)
            self.moving[btn] = now

    def handle_midi(self):
        """Learned controls. Buttons follow the same rules as on the console (two quick hits, holding); LEVEL and MIX
        take a position, and get there in a short glide so nothing jumps."""
        for t, kind, ch, num, val in self.midi.take():
            src = [kind, ch, num]
            if self.learn:
                knob = self.learn in dict(KNOB_TARGETS)
                if (knob and kind not in ("cc", "bend")) or (not knob and (kind == "bend" or val < (64 if kind == "cc" else 1))):
                    continue
                self.ui["midi"] = {k: m for k, m in self.ui["midi"].items() if m != src}
                self.ui["midi"][self.learn] = src
                print(f"midi: learned {self.learn} = {midi_name(src)}", flush=True)
                self.show_toast("LEARNED " + midi_name(src), 1.5)
                if not knob:
                    self.midi_down.add(self.learn)               # this press only teaches, it plays nothing
                self.learn = None
                self.save_settings()
                continue
            if kind == "prog" and src not in self.ui["midi"].values():
                if self.ui["progch"] and num != self.cur:       # picks a preset at once, unless this one is learned
                    if self.preset(num) is None:
                        self.show_toast(f"{num} IS EMPTY", 1.2)
                    else:
                        self.leave(1)
                        self.load_preset(num)
                continue
            for key, m in self.ui["midi"].items():
                if m != src:
                    continue
                self.dirty = True
                if key in ("level", "mix"):
                    self.knob(key, val / 127.0)
                    continue
                down = val >= 64 if kind == "cc" else val > 0
                if not down:
                    self.midi_down.discard(key)
                    self.moving.pop("m_" + key, None)
                elif key not in self.midi_down:
                    if kind != "prog":                           # a program change has no release
                        self.midi_down.add(key)
                    if key in BUTTONS:
                        self.choose(key, t)
                    else:
                        self.dpad(key, t)
                        if key in self.moving:
                            t0 = self.moving.pop(key)
                            if kind != "prog":
                                self.moving["m_" + key] = t0
        if self.learn and time.time() - self.learn_t > 15:
            self.learn = None
            self.show_toast("NOTHING LEARNED", 1.5)

    def knob(self, key, v):
        if not self.on:
            return
        self.calm = None
        if key == "level":
            self.fades[self.ctl] = (v, 0.3)
        elif len(self.on) == 2:                                  # the position of the border
            a, b = self.pair()
            tot = min(1.0, sum(self.fades.get(k, (self.p[k],))[0] for k in (a, b)))
            self.fades[a], self.fades[b] = (tot * v, 0.3), (tot * (1 - v), 0.3)

    def calm_or_back(self):
        """START: the elements fade to 0; START again brings the same mix back."""
        cur = {k: self.fades.get(k, (self.p[k],))[0] for k in self.on}
        if cur and max(cur.values()) > 0.01:
            self.calm = cur
            self.fades.update({k: (0.0, CALM_FADE) for k in cur})
            self.show_toast("CALM: START BRINGS IT BACK", 1.5)
        elif self.calm and set(self.calm) == set(self.on):
            self.fades.update({k: (v, CALM_FADE) for k, v in self.calm.items()})
            self.calm = None
            self.show_toast("BACK TO THE MIX", 1.0)

    def repeat_buttons(self):
        now = time.time()
        if "start" in self.held and "select" not in self.held and not self.start_combo and not self.dialog \
                and now - self.held["start"][0] >= SAVE_HOLD:
            self.start_combo = True                            # letting go of START does nothing more
            self.start_save()
        for btn in ("up", "down", "left", "right"):
            if btn in self.held and now >= self.held[btn][1]:
                self.held[btn] = (self.held[btn][0], self.held[btn][1] + 0.055)
                self.on_button(btn, repeat=True)

    def on_button(self, btn, repeat=False):
        self.dirty = True
        if btn in ("vol_up", "vol_down"):
            self.ui["volume"] = clamp(self.ui["volume"] + (0.05 if btn == "vol_up" else -0.05), 0.0, 1.0)
            self.show_toast(f"VOLUME {self.ui['volume'] * 100:.0f}%", 1.0)
            return
        if "select" in self.held and "start" in self.held and btn in ("select", "start"):
            self.start_combo = self.select_combo = True
            self.running = False                           # the only combination: to quit
            return
        if btn != "select" and "select" in self.held:
            self.select_combo = True
        if self.dialog:
            if btn == "start":
                self.start_combo = True
            if btn == "select":
                self.select_combo = True
            elif not repeat or btn in ("up", "down", "left", "right"):
                self.dialog_button(btn)
            return
        if btn in ("l1", "r1"):
            self.moving = {}
            self.learn = None
            self.page = (self.page + (1 if btn == "r1" else -1)) % len(PAGES)
        elif btn in ("l2", "r2"):
            self.step_preset(1 if btn == "r2" else -1)
        elif PAGES[self.page] == "PLAY":
            if repeat:
                return
            if btn in BUTTONS:
                self.choose(btn)
            elif btn in ("up", "down", "left", "right"):
                self.dpad(btn)
        else:
            ps = self.page_params()
            i = self.sel[self.page]
            if btn in ("up", "down"):
                self.learn = None
                self.sel[self.page] = (i + (1 if btn == "down" else -1)) % len(ps)
            elif btn in ("left", "right"):
                # a tap is a fine step; holding goes faster and faster
                long = time.time() - self.held.get(btn, (time.time(),))[0]
                if not repeat or ps[i].kind == "lin" or long > 0.6:
                    self.adjust(ps[i], 1 if btn == "right" else -1, 0.5 if not repeat else 1.0 if long < 1.0 else 2.0)
            elif ps[i].kind == "midi" and btn in ("a", "b"):
                if self.learn or btn == "b":
                    if btn == "b" and not self.learn and self.ui["midi"].pop(ps[i].key, None):
                        self.show_toast("CLEARED", 1.0)
                    self.learn = None
                else:
                    self.learn, self.learn_t = ps[i].key, time.time()
            elif btn == "a" and ps[i].key == "clear_preset":
                self.ask_clear()
            elif btn == "a" and ps[i].key == "midi_clear":
                self.ui["midi"] = {}
                self.midi_down, self.moving = set(), {}
                self.show_toast("ALL CLEARED", 1.0)
            elif btn == "a" and ps[i].kind in ("enum", "source", "usbin"):
                self.adjust(ps[i], 1)

    def update_mix(self):
        """Every loop: a held D-pad button keeps moving its level or the mix; fades go on."""
        now = time.time()
        dt = min(now - self.last_loop, 0.1)
        self.last_loop = now
        for btn, t0 in list(self.moving.items()):
            if now - t0 < HOLD:
                continue
            btn = btn.replace("m_", "")
            if btn in ("up", "down"):
                if self.ctl:
                    self.set_level(self.ctl, self.p[self.ctl] + (dt if btn == "up" else -dt) / RISE)
            elif len(self.on) == 2:
                self.shift_mix((dt if btn == "right" else -dt) / RISE)
        for k, (t, secs) in list(self.fades.items()):
            v = self.p[k]
            v = max(t, v - dt / secs) if v > t else min(t, v + dt / secs)
            rising = v > self.p[k]
            self.p[k] = v
            if v == t:
                self.fades.pop(k, None)
            if rising and k in self.on and not (self.other(k) in self.fades):
                self.set_level(k, v)

    def update_colour(self):
        """The display takes the colour of the element in control and glides there. A new colour is only made when it
        is visibly different from the one on screen, and never more than about 12 times a second."""
        now = time.time()
        dt = min(now - self.tint_t, 0.2)
        target = PALETTES[self.lcd.palette]
        if self.ui["tint"] and self.ctl:
            target = ELEMENT_COLOURS[self.ctl]
        target = np.array(target, np.float32)
        if self.tint_cur is None:
            self.tint_cur = np.array(self.lcd.pal, np.float32)
        if now - self.tint_t < 0.08:
            return
        self.tint_t = now
        shown = np.array(self.lcd.pal, np.float32)
        if np.abs(target - shown).max() < 0.6:
            return
        self.tint_cur += (target - self.tint_cur) * (1 - math.exp(-dt / 0.13))
        if np.abs(target - self.tint_cur).max() < 5:
            self.tint_cur = target.copy()
        elif np.abs(self.tint_cur - shown).max() < 9:
            return
        self.lcd.tint(tuple(tuple(float(v) for v in c) for c in self.tint_cur))
        self.dirty = True

    def show_toast(self, msg, secs=2.0):
        self.dirty = True
        self.toast = (msg, time.time() + secs)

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
                if self.dialog:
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
                L.text(x, y, title)
                tw = L.width(title)
                L.hline(x + tw + 2, y + 6, col_w - tw - 2, dotted=True)
                y += title_h
                for p in params:
                    is_sel = i == sel
                    if is_sel:
                        L.bar(x - 1, y - 2, col_w + 2, 11)
                    lw = L.text(x + 1, y, p.lab(self.p), inv=is_sel)
                    val = self.value_text(p)
                    val = L.fit(val, col_w - lw - 14)
                    L.rtext(x + col_w - 2, y, val, inv=is_sel)
                    i += 1
                    y += row_h
                y += gap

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

    def device_status(self):
        """USB n IN m of the device the engine really has open (it may have fallen back to DEV=0)."""
        if not self.cur_card:
            return "-"
        d = opened_dev(self.engine.text("eng_cap_device")) if self.engine.s.get("cap_open") else None
        d = self.cur_dev if d is None else d
        return f"{self.src_label(self.cur_card, True)} IN {self.in_number(self.cur_card, d)}"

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
        L.zone = None
        pad = self.last_input == "pad"
        rows = [("Y  X  A  B" if pad else "A  W  D  S", "WATER  AIR  FIRE  EARTH"), ("PRESS ONCE", "ON, AND THE D-PAD IS ITS OWN"),
                ("PRESS TWICE", "OFF (TWO AT A TIME AT MOST)"), ("UP / DOWN", "ITS LEVEL. TWICE: 100% / 0"),
                ("LEFT / RIGHT", "MOVE THE BORDER: THE MIX"), ("START" if pad else "ENTER", "CALM / BACK. HOLD: SAVE"),
                ("TAP SELECT" if pad else "TAP TAB", "FREEZE THE REVERB"), ("L1 / R1" if pad else "[ ]", "PAGE"),
                ("L2 / R2" if pad else ", .", "PRESETS"), ("OTHER PAGES", "ARROWS (HOLD = FASTER)"),
                ("SELECT+START" if pad else "CTRL+Q", "QUIT")]
        L.text(2, 18, "CONTROLS")
        L.rtext(254, 18, "RELEASE TO CLOSE")
        L.hline(0, 28, LCD_W, dotted=True)
        for i, (k, v) in enumerate(rows):
            L.text(4, 34 + i * 13, k)
            L.text(84, 34 + i * 13, v)

    def draw_header(self):
        L = self.lcd
        x = 1
        for i, name in enumerate(PAGES):
            w = L.width(name) + 4
            if i == self.page:
                L.bar(x, 1, w, 11)
            L.text(x + 2, 3, name, inv=i == self.page)
            x += w + 1
        tag = "BYP" if not self.p["on"] else "FRZ" if self.p["freeze"] else "ON"
        w = L.width(tag) + 6
        if self.p["on"]:
            L.bar(254 - w, 1, w, 11)
        else:
            L.frame(254 - w, 1, w, 11)
        L.text(257 - w, 3, tag, inv=bool(self.p["on"]))
        L.hline(0, 14, LCD_W)

    def gauge(self, x, y, w, v, label, sel=False):
        L = self.lcd
        if sel:
            L.bar(x - 2, y - 2, L.width(label) + 5, 11)
        L.text(x, y, label, inv=sel)
        L.rtext(x + w, y, f"{v * 100:.0f}%")
        n = int(round(clamp(v, 0, 1) * (w // 4)))
        for k in range(w // 4):
            L.fill(x + k * 4, y + (10 if k < n else 13), 3, 6 if k < n else 1)

    def mix_state(self):
        return MIXES.get(frozenset(self.on), ""), clamp(self.engine.s.get("mix", 0.0), 0.0, 1.0) if len(self.on) == 2 else 0.0

    def draw_play(self):
        L = self.lcd
        now = time.time()
        els = self.pair()
        lv = [self.p[k] for k in els]
        name, m = self.mix_state()
        hint = self.last_input == "pad"
        self.draw_meters(17)
        L.hline(0, 34, LCD_W, dotted=True)
        L.hline(0, 142, LCD_W, dotted=True)
        L.hline(0, 168, LCD_W, dotted=True)
        if els:
            self.scene.draw(L, 2, 36, self.engine.s, els, lv, (name, m), now - self.last_scene)
            if self.ui["tint"]:
                L.zone = (2, 36, Scene.W, Scene.H, 2 + self.scene.sp, els[0], els[-1])
            if name and m > 0.25:                               # the name of what the two have become
                w = L.width(name, 2)
                L.erase(128 - w // 2 - 5, 40, w + 10, 21)
                L.frame(128 - w // 2 - 4, 41, w + 8, 19)
                L.ctext(128, 44, name, scale=2)
            for i, k in enumerate(els):
                self.gauge(4 + 140 * i, 147, 108, self.p[k], NAMES[k], sel=k == self.ctl)
            if len(els) == 2:
                for sx, d in ((120, -1), (135, 1)):             # left / right moves the mix
                    for k in range(4):
                        L.fill(sx - d * (k - 2), 157 - k, 1, 2 * k + 1)
                msg = "UP/DOWN: " + NAMES[self.ctl] + "   LEFT/RIGHT: MIX"
            else:
                L.text(144, 147, "ADD A SECOND")
                L.text(144, 157, "WITH " + (" ".join(b.upper() for b in "yxab" if BUTTONS[b] not in self.on) if hint else "A W D S"))
                msg = "UP/DOWN: " + NAMES[self.ctl] + "   PRESS TWICE: OFF"
        else:
            self.scene.shown = None
            keys = dict(y="Y", x="X", a="A", b="B") if hint else dict(y="A", x="W", a="D", b="S")
            for b, cx, cy in (("x", 128, 50), ("y", 62, 80), ("a", 194, 80), ("b", 128, 110)):
                L.frame(cx - 9, cy - 4, 19, 19)
                L.ctext(cx + 1, cy - 1, keys[b], scale=2)
                L.ctext(cx, cy + 18, NAMES[BUTTONS[b]])
            L.ctext(128, 151, "PRESS TO SWITCH AN ELEMENT ON")
            msg = "HOLD SELECT: CONTROLS" if hint else "HOLD TAB: CONTROLS"
        self.last_scene = now
        L.ctext(128, 173, msg)
        if self.cur is None and not self.on:
            last = self.recall_last and self.last
            L.ctext(128, 183, "L2/R2: " + (f"LAST: {self.last['name']}" if last else f"{self.ui['preset']} {self.preset(self.ui['preset'])['name']}"))
        else:
            L.ctext(128, 183, self.preset_label() + ("   HOLD START: SAVE" if self.edited() else ""))

    HELP = {"el_depth": "HOW FAR DOWN: DARKER", "el_current": "THE PITCH BENDS WITH WAVES",
            "el_drops": "ATTACKS BECOME TUNED DROPS", "el_heat": "BURNS MORE AS YOU PLAY",
            "el_flame": "LEVEL AND TONE FLICKER", "el_sparks": "CRACKLE FROM YOUR SOUND",
            "el_ash": "A DARK TAIL THAT CRUMBLES", "el_wind": "GUSTS MOVE THE SOUND AROUND", "el_height": "NO LOWS, THE TAIL CLIMBS",
            "el_matter": "WHAT THE SOUND KNOCKS ON", "el_weight": "AN OCTAVE BELOW, SLOWER ATTACKS",
            "el_slide": "ATTACKS BREAK AND FALL", "el_layers": "WHAT YOU PLAYED COMES BACK LATER",
            "rev_type": "THE SPACE AROUND IT ALL",
            "clear_preset": "EMPTIES THE SLOT YOU ARE ON", "tint": "THE SCREEN TAKES THE ELEMENT COLOUR", "display": "THE COLOUR WITH NO ELEMENTS"}

    def draw_page(self):
        L = self.lcd
        s = self.engine.s
        self.draw_sections(20)
        name = PAGES[self.page]
        x, w = 131, 123
        ps_, hint = self.page_params(), None
        now = {"WATER": ("WAVES", "wave"), "FIRE": ("TEMPERATURE", "heat"), "AIR": ("GUST", "gust"), "EARTH": ("LAYERS", "sed")}.get(name)
        if now:
            L.text(x, 20, "PLAYING NOW")
            L.hline(x + 68, 26, w - 68, dotted=True)
            el = next(k for k in ELEMENTS if NAMES[k] == name)
            mname, m = self.mix_state()
            if el not in self.on:
                m = 0.0
            live = self.p[el] * (1 - STEP_BACK.get((mname, el), 0.0) * m)       # in a mix the element steps back
            rows = [(p.label.upper(), self.p[p.key] * live) for p in ps_ if p.kind == "lin"] + [now]
            for i, (lab, v) in enumerate(rows):
                self.gauge(x, 33 + i * 21, 120, s[v] if isinstance(v, str) else v, lab)
            if m > 0.25:
                hint = f"{mname} IS TAKING OVER: {m * 100:.0f}%"
            elif el not in self.on:
                hint = name + " IS OFF: SWITCH IT ON IN PLAY"
        elif name == "SET":
            L.text(x, 20, "STATUS")
            L.hline(x + 38, 26, w - 38, dotted=True)
            if self.engine.threaded:
                state = ("NO INPUT" if self.cur_card is None else "OPENING" if not s["cap_open"] else
                         "SYNCING" if s["priming"] else "RUNNING")
                rows = [("INPUT", state), ("DEVICE", self.device_status()),
                        ("LATENCY", f"{(s['target'] + s['play_buffer'] + s['cap_period']) / SR * 1000:.0f} MS"),
                        ("DROPOUTS", f"{int(s['underruns'] + s['rs_under'] + s['cap_xruns'])}"),
                        ("CPU", f"{s['load'] * 100:.0f}%"), ("REALTIME", "YES" if s["rt"] else "NO"),
                        ("MIDI", f"READING {self.midi.seen}" if self.midi.devices else "NONE")]
            else:
                rows = [("INPUT", "TEST SOUND"), ("OUTPUT", "DESKTOP SDL")]
            for i, (k, v) in enumerate(rows + [("VERSION", VERSION), ("BUILD", BETA)]):
                lw = L.text(x + 1, 34 + i * 12, k)
                L.rtext(x + w - 2, 34 + i * 12, L.fit(v, w - lw - 8))
        if name not in ("SET", "MIDI"):
            self.draw_meters(150)
        L.hline(0, 172, LCD_W, dotted=True)
        ps = self.page_params()
        if hint and int(time.time() / 2.5) % 2:
            L.ctext(128, 180, hint)
        elif name == "MIDI":
            on_pc = ps[self.sel[self.page]].key == "progch"
            for i, line in enumerate(["LEVEL: THE ELEMENT", "IN CONTROL", "MIX: THE BORDER", "BETWEEN THE TWO", "TWO QUICK HITS:",
                                      "A DOUBLE PRESS"]):
                L.text(x + 1, 102 + i * 11, line)
            L.text(2, 124, ("IN: " + (", ".join(self.midi.devices) or "NO MIDI DEVICE"))[:20])
            L.text(2, 135, f"MESSAGES: {self.midi.seen}")
            L.ctext(128, 180, "PROGRAM CHANGE 0-127 PICKS A PRESET" if on_pc else "PRESS A AGAIN TO CANCEL" if self.learn else "A: LEARN   B: CLEAR" if self.last_input == "pad" else "D: LEARN   S: CLEAR")
        else:
            L.ctext(128, 180, self.HELP.get(ps[self.sel[self.page]].key, "UP / DOWN: CHOOSE   LEFT / RIGHT: CHANGE"))

    def draw(self):
        self.lcd.clear()
        self.lcd.zone = None
        self.draw_header()
        if PAGES[self.page] == "PLAY":
            self.draw_play()
        else:
            self.draw_page()
        if self.dialog:
            self.lcd.zone = None
            self.draw_dialog()
        self.draw_overlays()
        self.present()

    def run(self):
        clock = pygame.time.Clock()
        fps = self.args.fps or (15 if ON_DEVICE else 30)
        last_draw, last_save = 0.0, time.time()
        while self.running:
            self.handle_events()
            self.repeat_buttons()
            self.update_mix()
            self.update_colour()
            self.handle_midi()
            self.check_card()
            self.push()
            self.engine.refresh()
            now = time.time()
            if (self.dirty and now - last_draw >= 1 / 30) or now - last_draw >= 1 / fps:
                self.dirty = False
                self.draw()
                last_draw = now
            if now - last_save > 20:
                last_save = now
                self.save_settings()
            if not STARTED.is_set():
                STARTED.set()
                faulthandler.cancel_dump_traceback_later()
                print("startup: first frame drawn", flush=True)
            clock.tick(60)
        self.shutdown()

    def shutdown(self):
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
    print(f"BrickElements {VERSION} {BETA} starting: python {sys.version.split()[0]}, pygame {pygame.version.ver}, "
          f"numpy {np.__version__}, device={ON_DEVICE}", flush=True)
    load_config()
    ap = argparse.ArgumentParser(description="BrickElements")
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
