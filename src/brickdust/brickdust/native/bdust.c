/*
 * bdust - native audio engine for BrickDust (a playable granular synth on the TrimUI Brick).
 *
 *   sample (mono or stereo, 48 kHz) -> grain clouds, one per MIDI note (8 voices) -> ALSA out
 *
 * Each voice plays its own cloud of grains taken from the sample, pitched to the key played (ROOT note
 * of the sample = no transposition), shaped by its own ADSR. Grains come free (grains per second) or
 * locked to the tempo (1/4 ... 1/32, from MIDI clock or the internal tempo). MIDI Start resets the grid.
 * One real-time writer thread renders and writes to ALSA; Python only sends parameters, notes and MIDI
 * clock, and reads a status array. Same writer as BrickPHY (output switch with a short fade).
 *
 * Build: see build.sh (zig cross-compiles for the Brick and Linux x86_64).
 *
 * Copyright (C) 2026 Alessandro Pietrosanti - BrickWorld (https://brickworldhub.com)
 * Free software under the GNU General Public License version 3 (see LICENSE). NO WARRANTY.
 */
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <stdint.h>
#include <pthread.h>
#include <dlfcn.h>
#include <sched.h>
#include <time.h>
#include <unistd.h>

#define API __attribute__((visibility("default")))
#define MAXBLOCK 1024
#define NVOICE 8
#define NGRAIN 128
#define NLAYER 4
#define WLEN 512
#define PAD 4                                     /* samples kept before and after each layer (wrap) */
#define LIVE_N (48000 * 16)                       /* LIVE: the last 16 s of the input */
#define SIZE_MAX_V 1.30103f                       /* SIZE: 5 ms .. 2 s (100^1.301 = 400) */
#define LIVE_L NLAYER                             /* the live buffer is "layer" 4 */
#define FIFO_N (1 << 15)                          /* input from the capture thread: 0.68 s */
#define FIFO_M (FIFO_N - 1)
#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

/* Parameter order: ENGINE_KEYS in brickdust.py */
enum { P_POS, P_SPRAY, P_SIZE, P_DENS, P_SYNC, P_PRAND, P_REV, P_GATT, P_SPREAD, P_DRIFT, P_ROOT,
       P_ATT, P_DEC, P_SUS, P_REL, P_OCT, P_FINE, P_VLEVEL, P_VDENS, P_WSPRAY, P_LEVEL,
       P_TUNE, P_BEND, P_VOLUME, P_HOLD, P_SUSTAIN, P_WHEEL, P_BPM, P_CLOCK, P_JUMP, P_JRATE, P_GREL,
       /* 0.2: layers, scan, LFOs, filter; 0.25: effects; grain cap */
       P_ROOTB, P_ROOTC, P_ROOTD, P_VX, P_VY, P_SCAN, P_STIME,
       P_L1SHAPE, P_L1RATE, P_L1SYNC, P_L1DEPTH, P_L1TGT, P_L2SHAPE, P_L2RATE, P_L2SYNC, P_L2DEPTH, P_L2TGT,
       P_FTYPE, P_CUT, P_RES, P_FXON, P_GMAX,
       P_LIVE, P_FREEZE, P_LFB, P_LMIX, P_LBACK, P_DMODE, P_SMOOTH, P_GPITCH, P_MON, P_VMUTE, P_LGB, P_LGC, P_LGD, P_COUNT };   /* LG*: level of layers B, C, D */   /* GPITCH: grain pitch (semitones); MON: input to the output; VMUTE: voices silent (recording) */   /* DMODE: density per second / overlap; SMOOTH: phase-aligned grains */   /* P_LBACK: how far back the live grains read (0 = now) */       /* 0.4 LIVE: on, freeze, feedback, dry / wet */

/* Jump rate: 0-6 in beats (1/16 .. 4 bars), 7-12 in seconds */
static const float JUMP_RATE[13] = {0.25f, 0.5f, 1.0f, 2.0f, 4.0f, 8.0f, 16.0f, 0.1f, 0.25f, 0.5f, 1.0f, 2.0f, 4.0f};
static const float SYNC_BEATS[7] = {0.0f, 1.0f, 0.5f, 1.0f / 3, 0.25f, 1.0f / 6, 0.125f};
/* Scan time (once through the sample): 0-5 in bars (1 .. 32), 6-13 in seconds */
static const float SCAN_TIME[14] = {4, 8, 16, 32, 64, 128, 1, 2, 4, 8, 15, 30, 60, 120};
/* LFO sync: 0 = free (Hz), then note values in beats */
static const float LFO_BEATS[13] = {0, 32, 16, 8, 4, 2, 1, 0.5f, 0.25f, 2.0f / 3, 1.0f / 3, 1.0f / 6, 0.125f};
enum { T_OFF, T_POS, T_SPRAY, T_SIZE, T_DENS, T_PITCH, T_CUT, T_LEVEL, T_VX, T_VY, T_REV, T_SPREAD, T_COUNT };

typedef struct {
    int note, key_down, latched, active, stage;   /* stage 0 idle, 1 attack, 2 decay/sustain, 3 release */
    float vel, env, drift, drift_v;
    long age;
    int next;                                     /* samples to the next free-running grain */
    long grid;                                    /* last tempo step a grain was made on */
    int fire;                                     /* make a grain right away (note on) */
    int pinned;                                   /* LIVE: the always-on voice (no key, no HOLD) */
    double cyc;                                   /* SMOOTH: the voice's waveform phase (cycles, 0..1) */
    unsigned long long tl;                        /* SMOOTH: when cyc was last brought up to date */
} Voice;

typedef struct {
    int on, voice, layer, len, age, na, nr, orphan, delay;   /* na / nr: fade in / out in samples */
    int ip, iinc;                                 /* read position: whole sample + fraction */
    float fr, finc, ka, kr;                       /* ka / kr: window table steps for the fades */
    float gl, gr, amp, oenv;
} Grain;

typedef struct {
    float *bl, *br;                               /* allocations (with PAD before and after) */
    float *L, *R;                                 /* = bl + PAD */
    int n, mono;
} Smp;

typedef struct { double ph; float val, a, b; unsigned long long step; } Lfo;

typedef void (*FxFn)(void *h, const float *in, float *out, int n);

typedef struct {
    int sr, block;
    float p[P_COUNT];
    Smp smp[NLAYER + 1], pending[NLAYER], grave[NLAYER];
    int has_pending[NLAYER], any_pending;
    float sfade, sfade_to;
    Voice v[NVOICE];
    Grain gr[NGRAIN];
    float hc[WLEN + 2];                           /* half cosine 0..1: the grain fades */
    float envb[NVOICE][MAXBLOCK];
    long vclock;
    unsigned rng;
    /* tempo */
    double beat;                                  /* beat position (quarter notes) */
    volatile long ticks;                          /* MIDI clock ticks since Start */
    volatile double tick_t, tick_per;             /* last tick time, smoothed tick period (s) */
    volatile int clock_run, start_req;
    float bpm_now;
    unsigned long long t;                         /* frames rendered (SMOOTH keeps the grains in phase with it) */
    float dens_v[NVOICE];
    float jofs, pos_eff, jback;                   /* jback: LIVE jump, seconds back in time */                          /* Jump: where the position jumped to (offset, 0..1) */
    long jgrid;
    double jtime, scan_t;
    float scan_ofs;
    int ext;
    /* modulation (per block) */
    Lfo lfo[2];
    float mod[T_COUNT];
    float vx_eff, vy_eff, cut_eff;
    /* filter */
    float ic1[2], ic2[2], fg_s, wl, wb, wh, wd, cut_log_s;
    /* effects (BrickAmbientFX engine) */
    FxFn fxfn; void *fxh; void *fxh2;             /* fxh2: a second BrickAmbientFX for EQ, MOD, DELAY (runs first) */
    long fx_hold;
    float fxbuf[MAXBLOCK * 2];
    /* LIVE: input FIFO (written by the capture thread), the rolling buffer the grains read, dry path */
    float *fifo;                                   /* interleaved stereo */
    volatile unsigned long long fw;                /* frames written into the FIFO (capture side) */
    double fr_pos;                                 /* where the audio thread reads the FIFO (frames, fractional) */
    float *lbuf_l, *lbuf_r;
    long lw;                                       /* next write index in the live buffer */
    long lfill;                                    /* frames written so far (until the buffer is full once) */
    float live_in_pk, live_g, live_on_s, prevL[MAXBLOCK], prevR[MAXBLOCK], inL[MAXBLOCK], inR[MAXBLOCK];
    float mon_s, vmute_s;                         /* monitor / voice-mute gains, gliding */
    int live_primed;
    float fill_avg;
    /* preview (REC editor) */
    float *pv; int pv_n, pv_pos, pv_stop; float pv_g;
    /* output */
    float level_s, vol_s, fade, fade_to;
    float bufL[MAXBLOCK], bufR[MAXBLOCK];
    short pcm[MAXBLOCK * 2];
    float out_pk, load;
    int underruns, blocks, reopen, ngrains;
    pthread_mutex_t lock;
    pthread_t pth;
    volatile int run, paused, closed, play_open, rt_play, want_frames, opened_frames, play_buffer, play_period;
    void *ph_pcm;
    char play_devs[512], next_devs[512], play_dev[96], err[200];
} Eng;

static float clampf(float v, float lo, float hi) { return v < lo ? lo : v > hi ? hi : v; }

static float softclip(float x) {
    float a = fabsf(x);
    if (a <= 0.7f) return x;
    float y = 0.7f + 0.3f * tanhf((a - 0.7f) / 0.3f);
    return x < 0 ? -y : y;
}

static void ftz(void) {
#if defined(__aarch64__)
    uint64_t f; __asm__ volatile("mrs %0, fpcr" : "=r"(f)); f |= (1ull << 24); __asm__ volatile("msr fpcr, %0" :: "r"(f));
#elif defined(__x86_64__)
    unsigned m; __asm__ volatile("stmxcsr %0" : "=m"(m)); m |= 0x8040; __asm__ volatile("ldmxcsr %0" :: "m"(m));
#endif
}

static double now_s(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec * 1e-9;
}

static float frand(Eng *g) {                      /* 0..1 */
    g->rng = g->rng * 1664525u + 1013904223u;
    return (float)(g->rng >> 8) * (1.0f / 16777216.0f);
}

/* ---------------------------------------------------------------- notes (8 voices) */
static void voice_release(Voice *v) { if (v->stage && v->stage != 3) v->stage = 3; v->latched = 0; }

static int keys_down(Eng *g) {
    int k = 0;
    for (int i = 0; i < NVOICE; i++) k += g->v[i].key_down && g->v[i].stage && g->v[i].stage != 3;
    return k;
}

API void eng_note_on(Eng *g, int note, int vel) {
    pthread_mutex_lock(&g->lock);
    /* HOLD: a new chord (no key down) replaces the notes kept from before */
    if (g->p[P_HOLD] > 0.5f && !keys_down(g))
        for (int i = 0; i < NVOICE; i++) if (g->v[i].latched && !g->v[i].pinned) voice_release(&g->v[i]);
    int pick = -1;
    for (int i = 0; i < NVOICE; i++) if (g->v[i].stage && g->v[i].note == note && !g->v[i].pinned) { pick = i; break; }
    if (pick < 0) for (int i = 0; i < NVOICE; i++) if (!g->v[i].stage) { pick = i; break; }
    if (pick < 0) {                               /* steal: oldest released voice, else the oldest */
        long best = -1;
        for (int i = 0; i < NVOICE; i++) if (g->v[i].stage == 3 && !g->v[i].pinned && (best < 0 || g->v[i].age < best)) { best = g->v[i].age; pick = i; }
        if (pick < 0) for (int i = 0; i < NVOICE; i++) if (!g->v[i].pinned && (pick < 0 || g->v[i].age < g->v[pick].age)) pick = i;
        if (pick < 0) pick = 0;
    }
    Voice *v = &g->v[pick];
    int fresh = !v->stage || v->note != note;
    if (fresh)                                     /* grains of a stolen voice fade out by themselves */
        for (int k = 0; k < NGRAIN; k++)
            if (g->gr[k].on && !g->gr[k].orphan && g->gr[k].voice == pick) { g->gr[k].orphan = 1; g->gr[k].oenv = v->env; }
    if (fresh) { v->env = 0.0f; v->drift = 0.0f; v->drift_v = 0.0f; }
    v->note = note; v->vel = clampf(vel / 127.0f, 0.0f, 1.0f);
    v->key_down = 1; v->latched = 0; v->stage = 1; v->active = 1;
    v->age = ++g->vclock; v->next = 0; v->fire = 1; v->grid = -1;
    pthread_mutex_unlock(&g->lock);
}

API void eng_note_off(Eng *g, int note) {
    pthread_mutex_lock(&g->lock);
    for (int i = 0; i < NVOICE; i++) {
        Voice *v = &g->v[i];
        if (!v->stage || v->stage == 3 || v->note != note || !v->key_down || v->pinned) continue;
        v->key_down = 0;
        if (g->p[P_HOLD] > 0.5f || g->p[P_SUSTAIN] > 0.5f) v->latched = 1;
        else voice_release(v);
    }
    pthread_mutex_unlock(&g->lock);
}

/* HOLD or the sustain pedal let go: release what is no longer held by a key */
API void eng_release_latched(Eng *g) {
    pthread_mutex_lock(&g->lock);
    if (g->p[P_HOLD] < 0.5f && g->p[P_SUSTAIN] < 0.5f)
        for (int i = 0; i < NVOICE; i++) if (g->v[i].latched && !g->v[i].key_down && !g->v[i].pinned) voice_release(&g->v[i]);
    pthread_mutex_unlock(&g->lock);
}

/* LIVE: one voice that always plays (at the root note, so the input keeps its own pitch); on = 0 lets it go */
API void eng_live_voice(Eng *g, int on) {
    pthread_mutex_lock(&g->lock);
    int have = -1;
    for (int i = 0; i < NVOICE; i++) if (g->v[i].pinned) have = i;
    if (on && have < 0) {
        int pick = -1;
        for (int i = 0; i < NVOICE; i++) if (!g->v[i].stage) { pick = i; break; }
        if (pick < 0) pick = NVOICE - 1;
        Voice *v = &g->v[pick];
        v->note = (int)(g->p[P_ROOT] + 0.5f); v->vel = 0.8f; v->key_down = 1; v->latched = 0; v->stage = 1;
        v->active = 1; v->age = ++g->vclock; v->next = 0; v->fire = 1; v->grid = -1; v->pinned = 1;
        v->env = 0; v->drift = v->drift_v = 0;
    } else if (!on && have >= 0) {
        g->v[have].pinned = 0; g->v[have].key_down = 0; voice_release(&g->v[have]);
    }
    pthread_mutex_unlock(&g->lock);
}

API void eng_all_off(Eng *g) {
    pthread_mutex_lock(&g->lock);
    for (int i = 0; i < NVOICE; i++) if (!g->v[i].pinned) { g->v[i].key_down = 0; voice_release(&g->v[i]); }
    pthread_mutex_unlock(&g->lock);
}

/* MIDI real-time bytes, straight from the MIDI thread: F8 clock, FA start, FB continue, FC stop */
API void eng_midi_rt(Eng *g, int b) {
    double t = now_s();
    if (b == 0xF8) {
        double d = t - g->tick_t;
        if (d > 0.004 && d < 0.1) g->tick_per = g->tick_per > 0 ? g->tick_per * 0.92 + d * 0.08 : d;
        g->tick_t = t;
        g->ticks = g->ticks + 1;
    } else if (b == 0xFA) {
        g->ticks = 0; g->tick_t = t; g->clock_run = 1; g->start_req = 1;
    } else if (b == 0xFB) {
        g->clock_run = 1;
    } else if (b == 0xFC) {
        g->clock_run = 0;
    }
}

/* ---------------------------------------------------------------- samples (4 layers) */
static void smp_free(Smp *s) { free(s->bl); free(s->br); s->bl = s->br = s->L = s->R = NULL; s->n = 0; }

/* layer 0..3; n = 0 empties it. R may be NULL (mono) */
API void eng_set_layer(Eng *g, int layer, const float *L, const float *R, int n) {
    if (layer < 0 || layer >= NLAYER) return;
    Smp s;
    memset(&s, 0, sizeof(s));
    if (n >= 64) {
        s.n = n;
        s.bl = (float *)malloc(sizeof(float) * (n + 2 * PAD));
        s.mono = R == NULL || R == L;
        s.br = s.mono ? NULL : (float *)malloc(sizeof(float) * (n + 2 * PAD));
        s.L = s.bl + PAD;
        memcpy(s.L, L, sizeof(float) * n);
        for (int i = 0; i < PAD; i++) { s.L[n + i] = s.L[i % n]; s.L[-1 - i] = s.L[n - 1 - (i % n)]; }
        if (s.mono) s.R = s.L;
        else {
            s.R = s.br + PAD;
            memcpy(s.R, R, sizeof(float) * n);
            for (int i = 0; i < PAD; i++) { s.R[n + i] = s.R[i % n]; s.R[-1 - i] = s.R[n - 1 - (i % n)]; }
        }
    }
    pthread_mutex_lock(&g->lock);
    if (g->grave[layer].bl) smp_free(&g->grave[layer]);
    if (g->has_pending[layer]) smp_free(&g->pending[layer]);
    g->pending[layer] = s; g->has_pending[layer] = 1; g->any_pending = 1;
    int empty = 1;
    for (int k = 0; k < NLAYER; k++) if (g->smp[k].n) empty = 0;
    if (empty) g->sfade = 0.0f;                    /* nothing playing yet: swap at once */
    pthread_mutex_unlock(&g->lock);
}

API void eng_set_sample(Eng *g, const float *L, const float *R, int n) { eng_set_layer(g, 0, L, R, n); }

/* ---------------------------------------------------------------- effects and preview */
/* fn: BrickAmbientFX's eng_process (interleaved stereo in / out), h: its engine. NULL = none */
API void eng_set_fx2(Eng *g, void *h) {
    pthread_mutex_lock(&g->lock);
    g->fxh2 = h;
    pthread_mutex_unlock(&g->lock);
}

API void eng_set_fx(Eng *g, void *fn, void *h) {
    pthread_mutex_lock(&g->lock);
    g->fxfn = (FxFn)fn; g->fxh = h;
    pthread_mutex_unlock(&g->lock);
}

/* REC editor: play a mono buffer once (n = 0 stops it, with a short fade) */
API void eng_preview(Eng *g, const float *x, int n) {
    float *b = n > 0 ? (float *)malloc(sizeof(float) * n) : NULL;
    if (b) memcpy(b, x, sizeof(float) * n);
    pthread_mutex_lock(&g->lock);
    if (!b) { g->pv_stop = 1; pthread_mutex_unlock(&g->lock); return; }
    float *old = g->pv;
    g->pv = b; g->pv_n = n; g->pv_pos = 0; g->pv_stop = 0; g->pv_g = 0.0f;
    pthread_mutex_unlock(&g->lock);
    free(old);
}

API int eng_preview_pos(Eng *g) { return g->pv && !g->pv_stop && g->pv_pos < g->pv_n ? g->pv_pos : -1; }

/* ---------------------------------------------------------------- synthesis */
static void make_windows(Eng *g) {
    for (int i = 0; i <= WLEN + 1; i++) g->hc[i] = i >= WLEN ? 1.0f : 0.5f - 0.5f * cosf((float)M_PI * i / WLEN);
}

#define MIN_FADE 48                               /* 1 ms: never a hard edge, so never a click */

static inline float grain_win(const Eng *g, const Grain *gr, int age) {
    if (age < gr->na) return g->hc[(int)(age * gr->ka)];
    if (age >= gr->len - gr->nr) { int r = gr->len - age; return g->hc[(int)(r * gr->kr)]; }
    return 1.0f;
}

static float tempo(Eng *g) {
    return g->ext && g->tick_per > 0 ? clampf((float)(60.0 / (g->tick_per * 24.0)), 20.0f, 300.0f) : clampf(g->p[P_BPM], 20.0f, 300.0f);
}

static float layer_root(const Eng *g, int l) {
    return (l == 0 || l == LIVE_L) ? g->p[P_ROOT] : l == 1 ? g->p[P_ROOTB] : l == 2 ? g->p[P_ROOTC] : g->p[P_ROOTD];
}

/* which layer the next grain reads: the vector point gives each corner a weight (A top-left, B top-right,
   C bottom-left, D bottom-right); empty layers drop out */
static int pick_layer(Eng *g) {
    if (g->p[P_LIVE] > 0.5f) return g->smp[LIVE_L].n ? LIVE_L : -1;
    float x = g->vx_eff, y = g->vy_eff;
    float w[NLAYER] = {(1 - x) * (1 - y), x * (1 - y), (1 - x) * y, x * y};
    float tot = 0;
    for (int l = 0; l < NLAYER; l++) { if (g->smp[l].n < 64) w[l] = 0; tot += w[l]; }
    if (tot <= 1e-6f) {
        for (int l = 0; l < NLAYER; l++) if (g->smp[l].n >= 64) return l;
        return -1;
    }
    float r = frand(g) * tot;
    for (int l = 0; l < NLAYER; l++) { if (r < w[l]) return l; r -= w[l]; }
    for (int l = NLAYER - 1; l >= 0; l--) if (w[l] > 0) return l;
    return -1;
}

static void spawn(Eng *g, int vi, float dens_eff, int at) {
    const float *p = g->p;
    const float *m = g->mod;
    Voice *v = &g->v[vi];
    int lay = pick_layer(g);
    if (lay < 0) return;
    int n = g->smp[lay].n;
    int cap = (int)clampf(p[P_GMAX], 16, NGRAIN);
    int k = -1;
    for (int i = 0; i < cap; i++) if (!g->gr[i].on) { k = i; break; }
    if (k < 0) return;
    Grain *gr = &g->gr[k];
    float size_s = 0.005f * powf(100.0f, clampf(p[P_SIZE] + m[T_SIZE] * 0.5f, 0, SIZE_MAX_V));
    float spray = clampf(p[P_SPRAY] + p[P_WHEEL] * p[P_WSPRAY] + m[T_SPRAY], 0.0f, 1.0f);
    float pos = g->pos_eff + v->drift;
    double c;
    if (lay == LIVE_L) {                          /* LIVE: position = how far back in time (0 = now) */
        double maxback = (double)(g->lfill < n ? g->lfill : n) - 2.0 * g->sr;
        if (maxback < g->sr * 0.05) maxback = g->sr * 0.05;
        /* LIVE has its own TIME BACK (0 = as close to now as a grain allows): POSITION is for samples.
           Scan / LFO / drift / jump on the position still move it, as an offset. */
        float lb = clampf(p[P_LBACK] + (pos - p[P_POS]), 0.0f, 1.0f);
        double back = (double)(lb * lb) * maxback + (double)g->jback * g->sr + 0.005 * g->sr;
        if (back > maxback + 0.005 * g->sr) back = maxback + 0.005 * g->sr;
        c = (double)g->lw - back + (frand(g) * 2 - 1) * powf(spray, 1.5f) * 2.0f * g->sr;
    } else c = (double)pos * n + (frand(g) * 2 - 1) * powf(spray, 1.5f) * 2.0f * g->sr;
    float semi0 = (float)(v->note - layer_root(g, lay)) + p[P_OCT] + p[P_GPITCH] + (p[P_FINE] + p[P_TUNE]) / 100.0f + p[P_BEND]
               + m[T_PITCH] * 12.0f;
    float semi = semi0 + (frand(g) * 2 - 1) * p[P_PRAND];
    double inc = pow(2.0, semi / 12.0);
    if (inc > 16.0) inc = 16.0;
    if (frand(g) < clampf(p[P_REV] + m[T_REV], 0, 1)) inc = -inc;
    gr->len = (int)(size_s * g->sr);
    if (gr->len < 16) gr->len = 16;
    c -= inc * gr->len * 0.5;                     /* start so the grain's middle sits on the chosen position */
    if (p[P_SMOOTH] > 0.001f && inc > 0) {       /* SMOOTH 0..100%: how close to the common phase each grain starts */
        /* SMOOTH: every grain of this voice starts on the same point of the waveform, as if one long tone
           went on under all of them. So overlapping grains add up instead of cancelling (no "frying"):
           the source position is put on a whole period of the sample's root, plus the voice's phase. */
        double froot = 440.0 * pow(2.0, (layer_root(g, lay) - 69.0) / 12.0);
        double P = g->sr / froot;                 /* one period of the root, in sample frames */
        double fout = froot * pow(2.0, semi0 / 12.0);
        unsigned long long T = g->t + (unsigned long long)at;
        if (T > v->tl) v->cyc += (double)(T - v->tl) * fout / g->sr;
        v->tl = T;
        v->cyc -= floor(v->cyc);
        if (P > 2.0 && P < n / 4) {
            double d = floor(c / P) * P + v->cyc * P - c;     /* to the nearest start in phase */
            d -= floor(d / P + 0.5) * P;
            c += d * clampf(p[P_SMOOTH], 0, 1);
        }
    }
    if (lay == LIVE_L) {                          /* never read where the input hasn't been written yet */
        double head = (double)g->lw - 64;
        double end = c + inc * gr->len;
        if (inc > 0 && end > head) c -= end - head;
        if (c > head) c = head;
        double oldest = (double)g->lw - (double)(g->lfill < n ? g->lfill : n) + g->sr;
        if (c < oldest && inc < 0) c = oldest - inc * gr->len;
    }
    c = fmod(c, (double)n); if (c < 0) c += n;
    gr->ip = (int)c; gr->fr = (float)(c - gr->ip);
    if (gr->ip >= n) gr->ip = n - 1;
    double fl = floor(inc);
    gr->iinc = (int)fl; gr->finc = (float)(inc - fl);
    gr->age = 0; gr->voice = vi; gr->layer = lay; gr->orphan = 0; gr->oenv = 0; gr->delay = at;
    {                                             /* grain attack / release, as parts of the grain */
        int na = (int)(clampf(p[P_GATT], 0, 1) * gr->len), nr = (int)(clampf(p[P_GREL], 0, 1) * gr->len);
        if (na < MIN_FADE) na = MIN_FADE;
        if (nr < MIN_FADE) nr = MIN_FADE;
        if (na + nr > gr->len) { float kk = (float)gr->len / (na + nr); na = (int)(na * kk); nr = gr->len - na; }
        if (na < 1) na = 1;
        if (nr < 1) nr = 1;
        gr->na = na; gr->nr = nr;
        gr->ka = (float)WLEN / na; gr->kr = (float)WLEN / nr;
    }
    float pan = clampf(0.5f + (frand(g) - 0.5f) * clampf(p[P_SPREAD] + m[T_SPREAD], 0, 1), 0, 1);
    gr->gl = cosf(pan * (float)M_PI * 0.5f) * 1.4142f;
    gr->gr = sinf(pan * (float)M_PI * 0.5f) * 1.4142f;
    float overlap = dens_eff * size_s;
    float vamp = 1.0f - p[P_VLEVEL] + p[P_VLEVEL] * v->vel;
    float avgw = 1.0f - 0.5f * (float)(gr->na + gr->nr) / gr->len;   /* 0.5 for a soft grain, ~1 for a hard one */
    gr->amp = 0.6f * vamp / sqrtf(overlap > 1.0f ? overlap : 1.0f) * sqrtf(0.5f / fmaxf(avgw, 0.5f));
    if (lay >= 1 && lay <= 3) gr->amp *= clampf(p[P_LGB + lay - 1], 0, 2);   /* LAYER page: level of B, C, D */
    gr->on = 1;
}

static void voices_block(Eng *g, int n) {
    const float *p = g->p;
    float att = fmaxf(p[P_ATT], 0.001f), dec = fmaxf(p[P_DEC], 0.005f), rel = fmaxf(p[P_REL], 0.005f);
    float sus = clampf(p[P_SUS], 0, 1);
    float ainc = 1.0f / (att * g->sr);
    float dk = 1.0f - expf(-1.0f / (dec * 0.3f * g->sr)), rk = 1.0f - expf(-1.0f / (rel * 0.3f * g->sr));
    float bpm = tempo(g);
    double dbeat = bpm / 60.0 / g->sr;
    int sync = (int)clampf(p[P_SYNC] + 0.5f, 0, 6);
    float step = SYNC_BEATS[sync];
    {   /* density of each voice; when the notes together would need more grains than Max grains,
           all of them get fewer but evenly spaced grains (no holes from grains that can't be made) */
        float size_s = 0.005f * powf(100.0f, clampf(p[P_SIZE] + g->mod[T_SIZE] * 0.5f, 0, SIZE_MAX_V));
        float d = clampf(p[P_DENS] + g->mod[T_DENS] * 0.5f, 0, 1);
        float base = p[P_DMODE] > 0.5f ? powf(24.0f, d) / size_s : powf(100.0f, d);   /* overlap 1..24 */
        float need = 0;
        for (int vi = 0; vi < NVOICE; vi++) {
            Voice *v = &g->v[vi];
            g->dens_v[vi] = base * fmaxf(0.25f, 1.0f - p[P_VDENS] + p[P_VDENS] * 2.0f * v->vel);
            if (v->stage) need += g->dens_v[vi] * size_s;
        }
        float budget = clampf(p[P_GMAX], 16, NGRAIN) * 0.8f;
        if (need > budget) for (int vi = 0; vi < NVOICE; vi++) g->dens_v[vi] *= budget / need;
    }
    for (int vi = 0; vi < NVOICE; vi++) {
        Voice *v = &g->v[vi];
        float *eb = g->envb[vi];
        if (!v->stage) { memset(eb, 0, n * sizeof(float)); continue; }
        if (v->pinned) v->note = (int)(p[P_ROOT] + 0.5f);
        /* drift: a slow random walk of the position, pulled back to the centre */
        float dr = clampf(p[P_DRIFT], 0, 1);
        v->drift_v += (frand(g) - 0.5f) * dr * 0.004f - v->drift_v * 0.02f;
        v->drift += v->drift_v * dr - v->drift * 0.001f;
        v->drift = clampf(v->drift, -0.5f, 0.5f);
        float dens_eff = g->dens_v[vi];
        if (sync) dens_eff = (float)(1.0 / (step * 60.0 / bpm));
        double b = g->beat;
        for (int i = 0; i < n; i++) {
            if (v->stage == 1) { v->env += ainc; if (v->env >= 1.0f) { v->env = 1.0f; v->stage = 2; } }
            else if (v->stage == 2) v->env += (sus - v->env) * dk;
            else if (v->stage == 3) { v->env -= v->env * rk; if (v->env < 0.0005f) { v->env = 0; v->stage = 0; } }
            eb[i] = v->env;
            if (!v->stage) continue;
            if (v->stage != 3 || v->env > 0.002f) {
                if (v->fire) { v->fire = 0; spawn(g, vi, dens_eff, i); v->next = (int)(g->sr / dens_eff * (0.75f + 0.5f * frand(g))); }
                if (sync) {
                    long gidx = (long)floor(b / step);
                    if (v->grid < 0) v->grid = gidx;
                    else if (gidx != v->grid) { v->grid = gidx; spawn(g, vi, dens_eff, i); }
                } else if (--v->next <= 0) {
                    spawn(g, vi, dens_eff, i);
                    v->next = (int)(g->sr / dens_eff * (0.75f + 0.5f * frand(g)));
                    if (v->next < 1) v->next = 1;
                }
            }
            b += dbeat;
        }
        if (!v->stage) v->active = 0;
    }
}

/* The grain loop: the hot part. Integer + fraction read position, table fades, and one channel of work for
   mono layers. */
static void grains_block(Eng *g, float *L, float *R, int n) {
    int count = 0;
    float ok = 1.0f - expf(-1.0f / (0.006f * g->sr));
    for (int k = 0; k < NGRAIN; k++) {
        Grain *gr = &g->gr[k];
        if (!gr->on) continue;
        const Smp *s = &g->smp[gr->layer];
        int sn = s->n;
        if (sn < 64) { gr->on = 0; continue; }
        count++;
        const float *sl = s->L, *sr = s->R;
        const float *eb = g->envb[gr->voice];
        int ip = gr->ip, iinc = gr->iinc, age = gr->age, len = gr->len;
        float fr = gr->fr, finc = gr->finc, gl = gr->gl * gr->amp, grr = gr->gr * gr->amp;
        int orphan = gr->orphan;
        float oenv = gr->oenv;
        int i = gr->delay; gr->delay = 0;            /* made part-way through this block */
        if (s->mono) {
            for (; i < n && age < len; i++, age++) {
                float e;
                if (orphan) { oenv -= oenv * ok; e = oenv; } else e = eb[i];
                float a = grain_win(g, gr, age) * e;
                float f = fr;
                float x0 = sl[ip - 1], x1 = sl[ip], x2 = sl[ip + 1], x3 = sl[ip + 2];
                float x = x1 + 0.5f * f * (x2 - x0 + f * (2.0f * x0 - 5.0f * x1 + 4.0f * x2 - x3 + f * (3.0f * (x1 - x2) + x3 - x0)));
                x *= a;
                L[i] += x * gl;
                R[i] += x * grr;
                fr += finc; ip += iinc;
                if (fr >= 1.0f) { fr -= 1.0f; ip++; }
                if (ip >= sn) ip -= sn; else if (ip < 0) ip += sn;
            }
        } else {
            for (; i < n && age < len; i++, age++) {
                float e;
                if (orphan) { oenv -= oenv * ok; e = oenv; } else e = eb[i];
                float a = grain_win(g, gr, age) * e;
                float f = fr;
                float l0 = sl[ip - 1], l1 = sl[ip], l2 = sl[ip + 1], l3 = sl[ip + 2];
                float r0 = sr[ip - 1], r1 = sr[ip], r2 = sr[ip + 1], r3 = sr[ip + 2];
                float xl = l1 + 0.5f * f * (l2 - l0 + f * (2.0f * l0 - 5.0f * l1 + 4.0f * l2 - l3 + f * (3.0f * (l1 - l2) + l3 - l0)));
                float xr = r1 + 0.5f * f * (r2 - r0 + f * (2.0f * r0 - 5.0f * r1 + 4.0f * r2 - r3 + f * (3.0f * (r1 - r2) + r3 - r0)));
                L[i] += xl * a * gl;
                R[i] += xr * a * grr;
                fr += finc; ip += iinc;
                if (fr >= 1.0f) { fr -= 1.0f; ip++; }
                if (ip >= sn) ip -= sn; else if (ip < 0) ip += sn;
            }
        }
        gr->ip = ip; gr->fr = fr; gr->age = age; gr->oenv = oenv;
        if (age >= len || (orphan && oenv < 1e-4f)) gr->on = 0;
    }
    g->ngrains = count;
}

/* the two LFOs, once per block; results in g->mod[target] (-1..1 scaled by depth) */
static float lfo_shape(Eng *g, Lfo *o, int shape, double ph, int wrapped) {
    float x = (float)(ph - floor(ph));
    switch (shape) {
        case 0: return sinf(2.0f * (float)M_PI * x);
        case 1: return x < 0.5f ? 4.0f * x - 1.0f : 3.0f - 4.0f * x;
        case 2: return 2.0f * x - 1.0f;
        case 3: return 1.0f - 2.0f * x;
        case 4: return x < 0.5f ? 1.0f : -1.0f;
        case 5: if (wrapped) o->a = frand(g) * 2 - 1; return o->a;
        default:                                  /* smooth random: glides from one random value to the next */
            if (wrapped) { o->b = o->a; o->a = frand(g) * 2 - 1; }
            { float t = x * x * (3 - 2 * x); return o->b + (o->a - o->b) * t; }
    }
}

static void mod_block(Eng *g, int n) {
    const float *p = g->p;
    for (int t = 0; t < T_COUNT; t++) g->mod[t] = 0;
    for (int k = 0; k < 2; k++) {
        Lfo *o = &g->lfo[k];
        int b = k ? P_L2SHAPE : P_L1SHAPE;
        int shape = (int)clampf(p[b] + 0.5f, 0, 6);
        int sync = (int)clampf(p[b + 2] + 0.5f, 0, 12);
        float depth = clampf(p[b + 3], -1, 1);
        int tgt = (int)clampf(p[b + 4] + 0.5f, 0, T_COUNT - 1);
        double ph;
        if (sync) ph = g->beat / LFO_BEATS[sync];
        else { o->ph += clampf(p[b + 1], 0.01f, 40.0f) * n / g->sr; ph = o->ph; }
        unsigned long long st = (unsigned long long)floor(ph < 0 ? 0 : ph);
        int wrapped = st != o->step;
        o->step = st;
        o->val = lfo_shape(g, o, shape, ph, wrapped);
        if (tgt) g->mod[tgt] += o->val * depth;
    }
    g->vx_eff = clampf(p[P_VX] + g->mod[T_VX], 0, 1);
    g->vy_eff = clampf(p[P_VY] + g->mod[T_VY], 0, 1);
}

static void clock_block(Eng *g, int n) {
    double t = now_s();
    int clk = (int)(g->p[P_CLOCK] + 0.5f);        /* 0 auto (MIDI clock when it comes), 1 internal */
    g->ext = clk == 0 && g->tick_per > 0 && t - g->tick_t < 0.3;
    if (g->start_req) {
        g->start_req = 0;
        g->beat = 0;
        for (int i = 0; i < NVOICE; i++) { g->v[i].grid = -1; g->v[i].drift = g->v[i].drift_v = 0; }
        g->jofs = 0; g->jgrid = -1; g->jtime = 0; g->scan_t = 0;
        for (int k = 0; k < 2; k++) { g->lfo[k].ph = 0; g->lfo[k].step = 0; }
    }
    float bpm = tempo(g);
    if (g->ext) {                                 /* follow the clock: where the beat should be now */
        double per = g->tick_per;
        double since = t - g->tick_t;
        if (since > per) since = per;
        double target = (g->ticks + since / per) / 24.0;
        double e = target - g->beat;
        if (fabs(e) > 0.5) g->beat = target;
        else g->beat += e * 0.1;
    }
    g->bpm_now = bpm;
    /* Jump: the position jumps to a random place, as far as JUMP allows, on the tempo or every few seconds */
    float jump = clampf(g->p[P_JUMP], 0, 1);
    int jr = (int)clampf(g->p[P_JRATE] + 0.5f, 0, 12);
    int live = g->p[P_LIVE] > 0.5f;
    if (jump <= 0.0005f) { g->jofs = 0; g->jback = 0; g->jgrid = -1; g->jtime = 0; }
    else {
        int go = 0;
        if (jr < 7) {
            long gi = (long)floor(g->beat / JUMP_RATE[jr]);
            if (gi != g->jgrid) { go = g->jgrid >= 0 || g->jofs == 0; g->jgrid = gi; }
        } else {
            g->jtime += (double)n / g->sr;
            if (g->jtime >= JUMP_RATE[jr]) { g->jtime = 0; go = 1; }
        }
        if (go && !live) { g->jofs = (frand(g) * 2 - 1) * jump; g->jback = 0; }
        else if (go) {
            /* LIVE: jumps only go back in time (the future isn't there yet), up to jump^2 * 14 s.
               On the tempo (not frozen) they go back by whole steps of the jump rate, so the
               repeat falls in time with what you play: a granular beat repeat. */
            float jmax = jump * jump * 14.0f;
            g->jofs = 0;
            if (jr < 7 && g->p[P_FREEZE] < 0.5f) {
                float step = JUMP_RATE[jr] * 60.0f / (bpm > 1 ? bpm : 120.0f);
                int kmax = (int)(jmax / step);
                if (kmax < 1) kmax = 1;
                if (step > 14.0f) step = 14.0f;
                g->jback = step * (1 + (int)(frand(g) * kmax * 0.9999f));
            } else g->jback = frand(g) * jmax;
        }
        if (!live) g->jback = 0;
    }
    /* Scan: the position travels through the sample by itself (forward, backward or there and back) */
    int scan = (int)clampf(g->p[P_SCAN] + 0.5f, 0, 3);
    int st = (int)clampf(g->p[P_STIME] + 0.5f, 0, 13);
    if (!scan) g->scan_ofs = 0;
    else {
        double ph;
        if (st < 6) ph = g->beat / SCAN_TIME[st];            /* in bars: locked to the tempo */
        else { g->scan_t += (double)n / g->sr; ph = g->scan_t / SCAN_TIME[st]; }
        float x = (float)(ph - floor(ph));
        g->scan_ofs = scan == 1 ? x : scan == 2 ? 1.0f - x : (x < 0.5f ? 2 * x : 2 - 2 * x);
    }
    mod_block(g, n);
    float pe = clampf(g->p[P_POS], 0, 1) + g->jofs + g->scan_ofs + g->mod[T_POS] * 0.5f;
    pe -= floorf(pe);                                 /* wraps round the sample */
    g->pos_eff = pe;
}

/* Output filter (state-variable, TPT): low, band and high outputs are mixed with weights that glide, so
   switching type or turning it on / off never clicks; the cutoff glides too. */
static void filter_block(Eng *g, float *L, float *R, int n) {
    const float *p = g->p;
    int type = (int)clampf(p[P_FTYPE] + 0.5f, 0, 3);
    float tl = type == 1, tb = type == 3, th = type == 2, td = type == 0;
    float cl = log2f(clampf(p[P_CUT], 20, 20000)) + g->mod[T_CUT] * 4.0f;
    cl = clampf(cl, 4.33f, 14.2f);
    g->cut_eff = exp2f(cl);
    if (td > 0.5f && g->wd > 0.9995f) {               /* off and settled: nothing to do */
        g->wl = g->wb = g->wh = 0; g->wd = 1; g->cut_log_s = cl;
        g->ic1[0] = g->ic1[1] = g->ic2[0] = g->ic2[1] = 0;
        return;
    }
    float res = clampf(p[P_RES], 0, 1);
    float kq = 2.0f - 1.94f * res;
    float wk = 1.0f - expf(-1.0f / (0.01f * g->sr));
    float c0 = g->cut_log_s, c1 = cl;
    float g0 = tanf((float)M_PI * clampf(exp2f(c0), 20, 20000) / g->sr);
    float g1 = tanf((float)M_PI * clampf(exp2f(c0 + (c1 - c0) * 0.25f), 20, 20000) / g->sr);
    for (int i = 0; i < n; i++) {
        float gg = g0 + (g1 - g0) * ((float)i / n);
        float a1 = 1.0f / (1.0f + gg * (gg + kq)), a2 = gg * a1, a3 = gg * a2;
        g->wl += (tl - g->wl) * wk; g->wb += (tb - g->wb) * wk; g->wh += (th - g->wh) * wk; g->wd += (td - g->wd) * wk;
        float bmk = (1.0f - 0.5f * res);              /* band output kept level with low / high */
        for (int c = 0; c < 2; c++) {
            float v0 = c ? R[i] : L[i];
            float v3 = v0 - g->ic2[c];
            float v1 = a1 * g->ic1[c] + a2 * v3;
            float v2 = g->ic2[c] + a2 * g->ic1[c] + a3 * v3;
            g->ic1[c] = 2 * v1 - g->ic1[c];
            g->ic2[c] = 2 * v2 - g->ic2[c];
            float hi = v0 - kq * v1 - v2;
            float y = v2 * g->wl + v1 * kq * bmk * g->wb + hi * g->wh + v0 * g->wd;
            if (c) R[i] = y; else L[i] = y;
        }
    }
    g->cut_log_s = c0 + (c1 - c0) * 0.25f;
}

/* ---------------------------------------------------------------- LIVE */
/* Capture thread: append n interleaved stereo frames (any time; the audio thread never waits for it). */
API void eng_live_push(Eng *g, const float *x, int n) {
    if (!g->fifo) return;
    unsigned long long w = g->fw;
    for (int i = 0; i < n; i++) {
        unsigned k = (unsigned)((w + i) & FIFO_M) * 2;
        g->fifo[k] = x[2 * i]; g->fifo[k + 1] = x[2 * i + 1];
    }
    __sync_synchronize();
    g->fw = w + n;
}

static void live_alloc(Eng *g) {
    if (g->lbuf_l) return;
    g->fifo = (float *)calloc(FIFO_N * 2, sizeof(float));
    g->lbuf_l = (float *)calloc(LIVE_N + 2 * PAD, sizeof(float));
    g->lbuf_r = (float *)calloc(LIVE_N + 2 * PAD, sizeof(float));
}

/* The input for this block, from the FIFO, read with a tiny speed correction so the FIFO stays ~15 ms full
   (the USB input and the console output run on different clocks). Then into the live buffer (+ feedback),
   unless FREEZE holds it. */
static void live_in(Eng *g, int n) {
    int on = (g->p[P_LIVE] > 0.5f || g->p[P_MON] > 0.5f) && g->fifo;   /* LIVE, or the REC monitor */
    if (!on) {
        g->live_primed = 0;
        for (int i = 0; i < n; i++) g->inL[i] = g->inR[i] = 0;
        return;
    }
    if (!g->smp[LIVE_L].n) {
        Smp *s = &g->smp[LIVE_L];
        s->bl = g->lbuf_l; s->br = g->lbuf_r; s->L = g->lbuf_l + PAD; s->R = g->lbuf_r + PAD; s->n = LIVE_N; s->mono = 0;
    }
    unsigned long long w = g->fw;
    double target = 0.015 * g->sr + n;
    double fill = (double)w - g->fr_pos;
    if (!g->live_primed || fill < 0 || fill > FIFO_N - 2048) {   /* start, or way off: jump to the target */
        if (fill < target) { for (int i = 0; i < n; i++) g->inL[i] = g->inR[i] = 0; return; }
        g->fr_pos = (double)w - target;
        g->live_primed = 1;
        g->fill_avg = (float)target;
        fill = target;
    }
    g->fill_avg += 0.01f * ((float)fill - g->fill_avg);
    double ratio = 1.0 + clampf((g->fill_avg - (float)target) / (float)g->sr * 0.5f, -0.002f, 0.002f);
    float pk = 0;
    for (int i = 0; i < n; i++) {
        double rp = g->fr_pos;
        if (rp + 2 > (double)w) { g->inL[i] = g->inR[i] = 0; continue; }     /* ran dry: silence */
        unsigned long long i0 = (unsigned long long)rp;
        float f = (float)(rp - (double)i0);
        unsigned a = (unsigned)(i0 & FIFO_M) * 2, b = (unsigned)((i0 + 1) & FIFO_M) * 2;
        g->inL[i] = g->fifo[a] + (g->fifo[b] - g->fifo[a]) * f;
        g->inR[i] = g->fifo[a + 1] + (g->fifo[b + 1] - g->fifo[a + 1]) * f;
        g->fr_pos = rp + ratio;
        pk = fmaxf(pk, fmaxf(fabsf(g->inL[i]), fabsf(g->inR[i])));
    }
    g->live_in_pk = fmaxf(g->live_in_pk * 0.9f, pk);
    if (g->p[P_LIVE] <= 0.5f) return;            /* monitor only: nothing goes into the grain buffer */
    if (g->p[P_FREEZE] > 0.5f) return;            /* FREEZE: the buffer stays as it is */
    float fb = clampf(g->p[P_LFB], 0, 0.95f);
    float *L = g->lbuf_l + PAD, *R = g->lbuf_r + PAD;
    for (int i = 0; i < n; i++) {
        long k = g->lw;
        float l = g->inL[i] + fb * g->prevL[i], r = g->inR[i] + fb * g->prevR[i];
        l = softclip(l); r = softclip(r);
        L[k] = l; R[k] = r;
        if (k < PAD) { L[LIVE_N + k] = l; R[LIVE_N + k] = r; }                 /* wrap copies for the reads */
        if (k >= LIVE_N - PAD) { L[k - LIVE_N] = l; R[k - LIVE_N] = r; }
        g->lw = k + 1 == LIVE_N ? 0 : k + 1;
        if (g->lfill < LIVE_N) g->lfill++;
    }
}

/* dry / wet: MIX 0 = only the input, 1 = only the grains (gliding, no clicks); remembers the grains for feedback */
static void live_mix(Eng *g, float *L, float *R, int n) {
    float on = g->p[P_LIVE] > 0.5f ? 1.0f : 0.0f;
    float k = 1.0f - expf(-1.0f / (0.01f * g->sr));
    float mix = clampf(g->p[P_LMIX], 0, 1);
    for (int i = 0; i < n; i++) {
        g->live_on_s += (on - g->live_on_s) * k;
        g->live_g += (mix - g->live_g) * k;
        g->prevL[i] = L[i]; g->prevR[i] = R[i];
        if (g->live_on_s > 1e-4f) {
            float wet = 1.0f - g->live_on_s * (1.0f - g->live_g);       /* only in LIVE: grains * mix + input * (1-mix) */
            float dry = g->live_on_s * (1.0f - g->live_g);
            L[i] = L[i] * wet + g->inL[i] * dry;
            R[i] = R[i] * wet + g->inR[i] * dry;
        }
    }
}

/* the live buffer for the screen: peak per column from the oldest (left) to now (right); returns columns */
API int eng_live_view(Eng *g, float *o, int cols) {
    if (!g->lbuf_l || cols <= 0) return 0;
    long have = g->lfill < LIVE_N ? g->lfill : LIVE_N;
    const float *L = g->lbuf_l + PAD, *R = g->lbuf_r + PAD;
    long span = LIVE_N, w = g->lw;
    for (int c = 0; c < cols; c++) {
        long a = (long)((double)c / cols * span), b = (long)((double)(c + 1) / cols * span);
        float pk = 0;
        for (long t = a; t < b; t += 8) {
            long back = span - t;                  /* frames before now */
            if (back > have) continue;
            long k = w - back; if (k < 0) k += LIVE_N;
            pk = fmaxf(pk, fmaxf(fabsf(L[k]), fabsf(R[k])));
        }
        o[c] = pk;
    }
    return cols;
}

static void render(Eng *g, float *outL, float *outR, int n) {
    float sk = 1.0f - expf(-1.0f / (0.004f * g->sr));
    if (g->any_pending) g->sfade_to = 0.0f;
    if (g->any_pending && g->sfade < 0.002f) {    /* faded out: swap the samples, drop the old grains */
        for (int l = 0; l < NLAYER; l++) if (g->has_pending[l]) {
            g->grave[l] = g->smp[l];
            g->smp[l] = g->pending[l]; g->has_pending[l] = 0;
            memset(&g->pending[l], 0, sizeof(Smp));
        }
        g->any_pending = 0;
        for (int k = 0; k < NGRAIN; k++) g->gr[k].on = 0;
        g->sfade_to = 1.0f;
    }
    clock_block(g, n);
    live_in(g, n);
    voices_block(g, n);
    memset(outL, 0, n * sizeof(float));
    memset(outR, 0, n * sizeof(float));
    grains_block(g, outL, outR, n);
    filter_block(g, outL, outR, n);
    {   /* while recording the notes are silent (you hear only what you record); gliding, no clicks */
        float k = 1.0f - expf(-1.0f / (0.01f * g->sr)), t = g->p[P_VMUTE] > 0.5f ? 1.0f : 0.0f;
        for (int i = 0; i < n; i++) {
            g->vmute_s += (t - g->vmute_s) * k;
            outL[i] *= 1.0f - g->vmute_s; outR[i] *= 1.0f - g->vmute_s;
        }
    }
    live_mix(g, outL, outR, n);
    g->beat += (double)g->bpm_now / 60.0 / g->sr * n;
    g->t += (unsigned long long)n;
    float lk = 1.0f - expf(-1.0f / (0.01f * g->sr));
    float fk = 1.0f - expf(-1.0f / (0.004f * g->sr));
    float lvl = clampf(g->p[P_LEVEL] * (1.0f + g->mod[T_LEVEL]), 0, 2);
    for (int i = 0; i < n; i++) {
        g->level_s += (lvl - g->level_s) * lk;
        g->sfade += (g->sfade_to - g->sfade) * sk;
        float k = g->level_s * g->sfade;
        outL[i] *= k; outR[i] *= k;
    }
    /* effects: BrickAmbientFX's reverb and glitch; kept running 15 s after they go off, for the tails */
    if (g->p[P_FXON] > 0.5f) g->fx_hold = 15L * g->sr;
    if (g->fxfn && g->fx_hold > 0) {
        for (int i = 0; i < n; i++) { g->fxbuf[2 * i] = outL[i]; g->fxbuf[2 * i + 1] = outR[i]; }
        if (g->fxh2) g->fxfn(g->fxh2, g->fxbuf, g->fxbuf, n);   /* EQ, MOD, DELAY */
        g->fxfn(g->fxh, g->fxbuf, g->fxbuf, n);                   /* glitch, reverb */
        for (int i = 0; i < n; i++) { outL[i] = g->fxbuf[2 * i]; outR[i] = g->fxbuf[2 * i + 1]; }
        if (g->p[P_FXON] <= 0.5f) g->fx_hold -= n;
    }
    {   /* REC monitor: the USB input to the output, dry (after the effects), not in LIVE */
        float k = 1.0f - expf(-1.0f / (0.01f * g->sr));
        float t = (g->p[P_MON] > 0.5f && g->p[P_LIVE] <= 0.5f) ? 1.0f : 0.0f;
        for (int i = 0; i < n; i++) {
            g->mon_s += (t - g->mon_s) * k;
            if (g->mon_s > 1e-4f) { outL[i] += g->inL[i] * g->mon_s; outR[i] += g->inR[i] * g->mon_s; }
        }
    }
    /* REC editor preview: the take, dry, with 5 ms fades */
    if (g->pv) {
        float pk = 1.0f / (0.005f * g->sr);
        for (int i = 0; i < n && g->pv_pos < g->pv_n; i++) {
            int left = g->pv_n - g->pv_pos;
            float target = (g->pv_stop || left < 0.005f * g->sr) ? 0.0f : 1.0f;
            g->pv_g += target > g->pv_g ? fminf(pk, target - g->pv_g) : -fminf(pk, g->pv_g - target);
            float x = g->pv[g->pv_pos++] * g->pv_g * 0.8f;
            outL[i] += x; outR[i] += x;
            if (g->pv_stop && g->pv_g <= 0.0f) g->pv_pos = g->pv_n;
        }
    }
    for (int i = 0; i < n; i++) {
        g->vol_s += (g->p[P_VOLUME] - g->vol_s) * lk;
        g->fade += (g->fade_to - g->fade) * fk;
        float k = g->vol_s * g->fade;
        outL[i] = softclip(outL[i] * k);
        outR[i] = softclip(outR[i] * k);
    }
}

/* ---------------------------------------------------------------- API */
API Eng *eng_create(int sr, int block) {
    Eng *g = (Eng *)calloc(1, sizeof(Eng));
    g->sr = sr; g->block = block > MAXBLOCK ? MAXBLOCK : block;
    pthread_mutex_init(&g->lock, NULL);
    make_windows(g);
    g->rng = 12345u;
    g->p[P_LEVEL] = 0.8f; g->p[P_VOLUME] = 1.0f; g->p[P_BPM] = 120.0f; g->p[P_ROOT] = 60;
    g->p[P_DENS] = 0.5f; g->p[P_SIZE] = 0.5f; g->p[P_SUS] = 1.0f; g->p[P_ATT] = 0.05f; g->p[P_REL] = 0.5f;
    g->p[P_CUT] = 20000; g->p[P_GMAX] = NGRAIN; g->wd = 1; g->cut_log_s = 14.2f;
    g->fade = g->fade_to = 1.0f; g->sfade = g->sfade_to = 1.0f;
    g->jgrid = -1; g->pos_eff = 0.5f;
    live_alloc(g);
    return g;
}

API void eng_set_params(Eng *g, const float *p) {
    pthread_mutex_lock(&g->lock);
    memcpy(g->p, p, sizeof(g->p));
    pthread_mutex_unlock(&g->lock);
}

/* desktop test / offline: render n stereo frames */
API void eng_process(Eng *g, float *outL, float *outR, int n) {
    ftz();
    pthread_mutex_lock(&g->lock);
    while (n > 0) {
        int k = n > g->block ? g->block : n;
        render(g, outL, outR, k);
        for (int i = 0; i < k; i++) g->out_pk = fmaxf(g->out_pk * 0.9995f, fmaxf(fabsf(outL[i]), fabsf(outR[i])));
        outL += k; outR += k; n -= k;
    }
    pthread_mutex_unlock(&g->lock);
}

/* grains for the screen: read position (0..1 in the sample), level now (window x envelope x gain) and
   direction (+1 forward, -1 reverse), 3 floats each; returns the count */
API int eng_grains(Eng *g, float *o, int max) {
    int c = 0;
    for (int k = 0; k < NGRAIN && c < max; k++) {
        Grain *gr = &g->gr[k];
        if (!gr->on) continue;
        int sn = g->smp[gr->layer].n;
        if (sn < 1) continue;
        float e = gr->orphan ? gr->oenv : g->v[gr->voice].env;
        if (gr->layer == LIVE_L) {
            long back = g->lw - gr->ip; if (back < 0) back += sn;
            o[4 * c] = 1.0f - (float)back / sn;
        } else o[4 * c] = (gr->ip + gr->fr) / sn;
        o[4 * c + 1] = e * gr->amp * grain_win(g, gr, gr->age < gr->len ? gr->age : gr->len - 1);
        o[4 * c + 2] = (gr->iinc < 0) ? -1.0f : 1.0f;
        o[4 * c + 3] = (float)gr->layer;
        c++;
    }
    return c;
}

/* voices for the screen: note, env, drift (3 floats each, note -1 = idle) */
API int eng_voices(Eng *g, float *o) {
    for (int i = 0; i < NVOICE; i++) {
        Voice *v = &g->v[i];
        o[3 * i] = v->stage ? (float)v->note : -1.0f;
        o[3 * i + 1] = v->env;
        o[3 * i + 2] = v->drift;
    }
    return NVOICE;
}

/* status: out_pk, load, underruns, play_open, rt, voices, grains, bpm, ext, clock_run, beat, play_buffer,
   play_period, sample_len, pos_eff, lfo1, lfo2, vx, vy, cutoff, len b, len c, len d, fx running */
API int eng_status(Eng *g, float *o, int max) {
    int nv = 0;
    for (int i = 0; i < NVOICE; i++) nv += g->v[i].stage != 0;
    float v[27] = {g->out_pk, g->load, (float)g->underruns, (float)g->play_open, (float)g->rt_play, (float)nv,
                   (float)g->ngrains, g->bpm_now > 0 ? g->bpm_now : tempo(g), (float)g->ext, (float)g->clock_run,
                   (float)g->beat, (float)g->play_buffer, (float)g->play_period, (float)g->smp[0].n, g->pos_eff,
                   g->lfo[0].val, g->lfo[1].val, g->vx_eff, g->vy_eff, g->cut_eff,
                   (float)g->smp[1].n, (float)g->smp[2].n, (float)g->smp[3].n, (float)(g->fxfn && g->fx_hold > 0),
                   g->live_in_pk, (float)(g->lfill < LIVE_N ? g->lfill : LIVE_N) / g->sr, g->fill_avg / g->sr * 1000.0f};
    int n = max < 27 ? max : 27;
    memcpy(o, v, n * sizeof(float));
    return n;
}

/* ---------------------------------------------------------------- ALSA (libasound loaded at run time) */
typedef int (*f_open)(void **, const char *, int, int);
typedef int (*f_setp)(void *, int, int, unsigned, unsigned, int, unsigned);
typedef int (*f_getp)(void *, unsigned long *, unsigned long *);
typedef long (*f_writei)(void *, const void *, unsigned long);
typedef int (*f_recover)(void *, int, int);
typedef int (*f_pcm)(void *);
typedef const char *(*f_strerror)(int);
static struct { f_open open; f_setp setp; f_getp getp; f_writei writei; f_recover recover;
                f_pcm drop, close; f_strerror strerror; } A;

static int alsa_load(void) {
    static int done = 0;
    if (done) return done > 0;
    void *h = dlopen("libasound.so.2", RTLD_NOW);
    if (!h) { done = -1; return 0; }
    A.open = (f_open)dlsym(h, "snd_pcm_open");
    A.setp = (f_setp)dlsym(h, "snd_pcm_set_params");
    A.getp = (f_getp)dlsym(h, "snd_pcm_get_params");
    A.writei = (f_writei)dlsym(h, "snd_pcm_writei");
    A.recover = (f_recover)dlsym(h, "snd_pcm_recover");
    A.drop = (f_pcm)dlsym(h, "snd_pcm_drop");
    A.close = (f_pcm)dlsym(h, "snd_pcm_close");
    A.strerror = (f_strerror)dlsym(h, "snd_strerror");
    done = (A.open && A.setp && A.getp && A.writei && A.recover && A.drop && A.close && A.strerror) ? 1 : -1;
    return done > 0;
}

static double cpu_now(void) {
    struct timespec t;
    clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t);
    return t.tv_sec + t.tv_nsec * 1e-9;
}

static int set_rt(int prio) {
    struct sched_param sp;
    sp.sched_priority = prio;
    return pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp) == 0;
}

static void p_close(Eng *g) {
    if (g->ph_pcm) { A.drop(g->ph_pcm); A.close(g->ph_pcm); g->ph_pcm = NULL; }
    g->play_open = 0;
}

static int p_open(Eng *g) {
    char list[512];
    strncpy(list, g->play_devs, sizeof(list) - 1); list[sizeof(list) - 1] = 0;
    unsigned us = (unsigned)((double)g->want_frames * 1e6 / g->sr);
    char *save = NULL;
    for (char *dev = strtok_r(list, "\n", &save); dev; dev = strtok_r(NULL, "\n", &save)) {
        void *pcm = NULL;
        int err = -16;
        for (int t = 0; t < 30 && err == -16; t++) {           /* busy: retry for up to 3 s */
            err = A.open(&pcm, dev, 0, 0);
            if (err == -16) usleep(100000);
        }
        if (err < 0) { snprintf(g->err, sizeof(g->err), "%s: %s", dev, A.strerror(err)); continue; }
        err = A.setp(pcm, 2, 3, 2, (unsigned)g->sr, 1, us);           /* S16_LE, interleaved, stereo */
        if (err < 0) { snprintf(g->err, sizeof(g->err), "%s set_params: %s", dev, A.strerror(err)); A.close(pcm); continue; }
        unsigned long buf = 0, per = 0;
        A.getp(pcm, &buf, &per);
        g->ph_pcm = pcm; g->play_buffer = (int)buf; g->play_period = (int)per;
        g->opened_frames = g->want_frames;
        strncpy(g->play_dev, dev, sizeof(g->play_dev) - 1);
        g->err[0] = 0;
        g->play_open = 1;
        return 1;
    }
    return 0;
}

static void write_block(Eng *g, int n) {
    double period = (double)n / g->sr;
    double c0 = cpu_now();
    pthread_mutex_lock(&g->lock);
    render(g, g->bufL, g->bufR, n);
    g->blocks++;
    pthread_mutex_unlock(&g->lock);
    float pk = 0;
    for (int i = 0; i < n; i++) {
        float l = clampf(g->bufL[i], -1, 1), r = clampf(g->bufR[i], -1, 1);
        g->pcm[2 * i] = (short)lrintf(l * 32767.0f);
        g->pcm[2 * i + 1] = (short)lrintf(r * 32767.0f);
        pk = fmaxf(pk, fmaxf(fabsf(l), fabsf(r)));
    }
    g->out_pk = fmaxf(g->out_pk * 0.97f, pk);
    if (pk < 1.0f / 32767.0f)                       /* the Brick's codec pops on true digital silence */
        for (int i = 0; i < n; i++) { short d = (i & 1) ? -1 : 1; g->pcm[2 * i] = d; g->pcm[2 * i + 1] = d; }
    g->load = g->load * 0.95f + 0.05f * (float)((cpu_now() - c0) / period);
    int done = 0;
    while (done < n && g->ph_pcm) {
        long wr = A.writei(g->ph_pcm, g->pcm + done * 2, (unsigned long)(n - done));
        if (wr < 0) {
            g->underruns++;
            if (A.recover(g->ph_pcm, (int)wr, 1) < 0) {
                snprintf(g->err, sizeof(g->err), "write failed: %s", A.strerror((int)wr));
                p_close(g);
            }
            continue;
        }
        done += (int)wr;
    }
}

static void *writer(void *arg) {
    Eng *g = (Eng *)arg;
    ftz();
    g->rt_play = set_rt(50);
    int n = g->block;
    while (g->run) {
        if (g->paused) {                                /* the internal mic is recording: free the codec */
            if (g->ph_pcm) {
                g->fade_to = 0.0f;
                for (int i = 0; i < 4 && g->ph_pcm; i++) write_block(g, n);
                p_close(g);
            }
            g->closed = 1;
            usleep(10000);
            continue;
        }
        g->closed = 0;
        if (g->reopen && g->ph_pcm) {                   /* output change: fade out on the old device first */
            g->fade_to = 0.0f;
            for (int i = 0; i < 8 && g->ph_pcm; i++) write_block(g, n);
            p_close(g);
        }
        if (g->reopen) {
            pthread_mutex_lock(&g->lock);
            strncpy(g->play_devs, g->next_devs, sizeof(g->play_devs) - 1);
            g->reopen = 0;
            pthread_mutex_unlock(&g->lock);
        }
        if (g->ph_pcm && g->want_frames != g->opened_frames) p_close(g);
        if (!g->ph_pcm) {
            if (!p_open(g)) { usleep(500000); continue; }
            g->fade = 0.0f; g->fade_to = 1.0f;          /* fade in on the new device */
        }
        write_block(g, n);
    }
    p_close(g);
    return NULL;
}

/* play_devs: newline-separated ALSA names to try in order */
API int eng_start(Eng *g, const char *play_devs, int frames) {
    if (!alsa_load()) return 0;
    strncpy(g->play_devs, play_devs, sizeof(g->play_devs) - 1);
    g->want_frames = frames;
    g->run = 1;
    if (pthread_create(&g->pth, NULL, writer, g) != 0) { g->run = 0; return 0; }
    return 1;
}
API void eng_set_output(Eng *g, const char *play_devs) {
    pthread_mutex_lock(&g->lock);
    strncpy(g->next_devs, play_devs, sizeof(g->next_devs) - 1);
    g->reopen = 1;
    pthread_mutex_unlock(&g->lock);
}
API void eng_set_buffer(Eng *g, int frames) { g->want_frames = frames; }
/* on=1: fade out, stop and free the sound card (waits up to 1 s); on=0: play again (fades in) */
API int eng_pause(Eng *g, int on) {
    if (!on) { g->paused = 0; return 1; }
    g->closed = 0;
    g->paused = 1;
    for (int i = 0; i < 100 && !g->closed; i++) usleep(10000);
    return g->closed;
}
API const char *eng_device(Eng *g) { return g->play_dev; }
API const char *eng_error(Eng *g) { return g->err; }
API int bdust_version(void) { return 6; }
