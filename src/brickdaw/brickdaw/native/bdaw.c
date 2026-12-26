/* BrickDAW engine: FluidSynth + a small sequencer, one real-time ALSA thread (or eng_process on the desktop).
 *
 *  - 8 tracks. Each track has two synth channels: t plays the song, t + 8 plays what you play live, so a live
 *    note never cuts a recorded one. Both go to the same audio group (track meter).
 *  - Song: notes and controllers sorted by tick (480 per quarter), swapped in under the lock while it plays.
 *  - Recording: live notes are stamped with the song position you were hearing (output latency removed).
 *  - The samples of the SF2 are mapped from the SD card (fluidsynth-brickdaw.patch); eng_prefault reads a
 *    sound's samples ahead of time, outside the audio thread.
 *  - Effects: BrickAmbientFX's own engine (bafx.c, unchanged), three of them as sends: MOD, DELAY, REVERB.
 *    Every track sends its sound (after volume and pan) to each one; the delay can feed the reverb too.
 *  - Export: a second synth renders the same song faster than real time to WAV or MP3 (LAME).
 *  - sf3_unpack: the SF3 (Ogg Vorbis) library becomes a plain SF2 once, at the first start.
 *
 * Copyright (C) 2026 Alessandro Pietrosanti - BrickWorld. GPL-3.0.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <math.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include "fluidsynth.h"
#include "fluid_defsfont.h"
#include "fluid_sfont.h"
#include "fluid_voice.h"
#include "lame.h"
#define STB_VORBIS_NO_PUSHDATA_API
#define STB_VORBIS_NO_STDIO
#include "stb_vorbis.c"
#undef L
#undef C
#undef R

#define API __attribute__((visibility("default")))
#define NT 8
#define PPQ 480
#define SUB 64                       /* FluidSynth's own block: the sequencer runs at this step (1.3 ms) */
#define EXPORT_GAIN 0.97f            /* exports are always at full level: the volume keys don't change them */
#define NACT 256
#define NREC 2048
#define NQ 512

typedef struct { int tick, len, track, pitch, vel, skip; } Note;       /* skip: don't play in this pass */
typedef struct { int tick, track, type, val; } Ctl;                    /* type 1 = mod wheel, 128 = bend */
typedef struct { int bank, prog, vol, pan, mod, dly, rev, audible; } Trk;
typedef struct { int track, pitch; double end; } Act;
typedef struct { double tick; int track, type, a, b, pass; } Rec;      /* type 0 note off, 1 on, 2 ctl */
typedef struct { int kind, a, b, c; } Cmd;

/* BrickAmbientFX (bafx.c) */
void *bfx_create(int sr, int block);
void bfx_set_params(void *h, const float *p);
void bfx_process(void *h, const float *in, float *out, int n);
void bfx_clear(void *h);
#define NFX 3                        /* 0 MOD, 1 DELAY, 2 REVERB */
#define NBP 80                       /* room for bafx's settings */

typedef struct {
    void *h[NFX];
    float p[NFX][NBP]; int on[NFX]; float d2r;       /* what the song asks for */
    float g[NFX][NT], d2r_s;                         /* send levels now (they glide) */
    long idle[NFX]; float pk[NFX];
} Fx;

typedef struct {
    fluid_synth_t *s; int sf;
    double pos;
    int ni, ci;
    Act act[NACT]; int nact;
    Trk now[NT];
} Play;

typedef struct {
    int sr, block;
    char path[1024];
    fluid_settings_t *set;
    Play P;
    pthread_mutex_t lock, qlock;
    Note *notes; int nn;
    Ctl *ctls; int nc;
    Trk trk[NT];
    double bpm; int beats;                       /* beats per bar */
    int loop, l0, l1, song_end;
    int playing, recording, pass, looped, stop_at_end;
    double count_in;                             /* ticks left before the start (metronome only) */
    int metro;                                   /* 0 off, 1 when recording, 2 always */
    double metro_beat;
    float ck_ph, ck_env, ck_f;
    Cmd q[NQ]; volatile int qh, qt;
    Rec rec[NREC]; volatile int rh, rt_;
    int rec_track;
    /* mix */
    float tl[NT][SUB], tr[NT][SUB];
    Fx F, XF;                                    /* playing, export */
    float dl[SUB], dr[SUB]; float gain;
    float master, vol_s, tpk[NT], out_pk;
    int click_on;
    /* clock */
    int ext_on, ext; double tick_t, tick_per; long ticks;
    /* output thread */
    pthread_t pth; volatile int run; int rt, play_open, reopen, paused, closed;
    void *pcm; short *buf16; float *bl, *br;
    char devs[512], next_devs[512], dev[128], err[256];
    int want_frames, opened_frames, buffer, period, underruns;
    float load, load_pk; int voices;
    float fade, fade_to;
    /* desktop feeder */
    float hl[SUB], hr[SUB]; int have;
    /* export */
    pthread_t xth; volatile int xrun, xcancel; volatile float xprog; char xerr[160]; int xfmt, xq, xsolo, xtail;
    char xpath[1024]; int xa, xb;
} Eng;

static double now_s(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }
static double cpu_now(void) { struct timespec t; clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t); return t.tv_sec + t.tv_nsec * 1e-9; }
static float clampf(float v, float lo, float hi) { return v < lo ? lo : v > hi ? hi : v; }
static void ftz(void) {
#if defined(__aarch64__)
    uint64_t f; __asm__ volatile("mrs %0, fpcr" : "=r"(f)); f |= 1 << 24; __asm__ volatile("msr fpcr, %0" : : "r"(f));
#elif defined(__x86_64__)
    unsigned m = __builtin_ia32_stmxcsr(); __builtin_ia32_ldmxcsr(m | 0x8040);
#endif
}

/* ------------------------------------------------------------------ synth */
static fluid_settings_t *mk_settings(int sr, int poly) {
    fluid_settings_t *t = new_fluid_settings();
    fluid_settings_setnum(t, "synth.sample-rate", sr);
    fluid_settings_setint(t, "synth.midi-channels", 16);
    fluid_settings_setint(t, "synth.audio-channels", NT);
    fluid_settings_setint(t, "synth.audio-groups", NT);
    fluid_settings_setint(t, "synth.polyphony", poly);
    fluid_settings_setint(t, "synth.lock-memory", 0);
    fluid_settings_setnum(t, "synth.gain", 0.7);
    fluid_settings_setint(t, "synth.reverb.active", 0);          /* the effects are BrickAmbientFX's */
    fluid_settings_setint(t, "synth.chorus.active", 0);
    return t;
}

static int play_init(Play *p, fluid_settings_t *set, const char *path) {
    memset(p, 0, sizeof(*p));
    p->s = new_fluid_synth(set);
    if (!p->s) return 0;
    p->sf = fluid_synth_sfload(p->s, path, 0);
    if (p->sf < 0) { delete_fluid_synth(p->s); p->s = NULL; return 0; }
    for (int t = 0; t < NT; t++) p->now[t].bank = -1;
    for (int c = 0; c < 16; c++) fluid_synth_pitch_wheel_sens(p->s, c, 2);
    return 1;
}

static void cut_track(Play *p, int t) {                         /* end the notes the song is holding */
    int k = 0;
    for (int i = 0; i < p->nact; i++) {
        if (t < 0 || p->act[i].track == t) fluid_synth_noteoff(p->s, p->act[i].track, p->act[i].pitch);
        else p->act[k++] = p->act[i];
    }
    p->nact = k;
}

static void apply_tracks(Play *p, const Trk *want) {
    for (int t = 0; t < NT; t++) {
        const Trk *w = &want[t]; Trk *n = &p->now[t];
        int all = n->bank < 0;
        if (all || w->bank != n->bank || w->prog != n->prog) {
            if (!all) cut_track(p, t);
            for (int c = t; c < 16; c += NT) {
                fluid_synth_set_channel_type(p->s, c, w->bank >= 128 ? CHANNEL_TYPE_DRUM : CHANNEL_TYPE_MELODIC);
                if (fluid_synth_program_select(p->s, c, p->sf, w->bank, w->prog) != FLUID_OK)
                    fluid_synth_program_select(p->s, c, p->sf, w->bank >= 128 ? 128 : 0, w->bank >= 128 ? 0 : w->prog);
            }
        }
        for (int c = t; c < 16; c += NT) {
            if (all || w->vol != n->vol) fluid_synth_cc(p->s, c, 7, w->vol);
            if (all || w->pan != n->pan) fluid_synth_cc(p->s, c, 10, w->pan);
        }
        if (!all && n->audible && !w->audible) cut_track(p, t);
        *n = *w;
    }
}

/* bend and mod wheel as they are at this position */
static void chase(Play *p, const Ctl *c, int nc, double pos) {
    int b[NT], m[NT];
    for (int t = 0; t < NT; t++) { b[t] = 8192; m[t] = 0; }
    int i = 0;
    for (; i < nc && c[i].tick < pos; i++)
        if (c[i].track >= 0 && c[i].track < NT) { if (c[i].type == 128) b[c[i].track] = c[i].val; else m[c[i].track] = c[i].val; }
    p->ci = i;
    for (int t = 0; t < NT; t++) { fluid_synth_pitch_bend(p->s, t, b[t]); fluid_synth_cc(p->s, t, 1, m[t]); }
}

static int first_note(const Note *n, int nn, double pos) {
    int lo = 0, hi = nn;
    while (lo < hi) { int m = (lo + hi) / 2; if (n[m].tick < pos) lo = m + 1; else hi = m; }
    return lo;
}

static void locate(Play *p, const Note *n, int nn, const Ctl *c, int nc, double pos) {
    cut_track(p, -1);
    p->pos = pos;
    p->ni = first_note(n, nn, pos);
    chase(p, c, nc, pos);
}

/* plays everything between p->pos and p->pos + dt (no loop inside) */
static void advance(Play *p, const Note *n, int nn, const Ctl *c, int nc, const Trk *trk, double dt, int pass) {
    double end = p->pos + dt;
    int k = 0;
    for (int i = 0; i < p->nact; i++) {
        if (p->act[i].end < end) fluid_synth_noteoff(p->s, p->act[i].track, p->act[i].pitch);
        else p->act[k++] = p->act[i];
    }
    p->nact = k;
    while (p->ci < nc && c[p->ci].tick < end) {
        const Ctl *x = &c[p->ci++];
        if (x->type == 128) fluid_synth_pitch_bend(p->s, x->track, x->val);
        else fluid_synth_cc(p->s, x->track, x->type, x->val);
    }
    while (p->ni < nn && n[p->ni].tick < end) {
        const Note *x = &n[p->ni++];
        if (!trk[x->track].audible || (x->skip && x->skip == pass)) continue;
        for (int i = 0; i < p->nact; i++)                        /* same note again: let the old one go */
            if (p->act[i].track == x->track && p->act[i].pitch == x->pitch) {
                fluid_synth_noteoff(p->s, x->track, x->pitch);
                p->act[i] = p->act[--p->nact]; break;
            }
        if (p->nact >= NACT) continue;
        fluid_synth_noteon(p->s, x->track, x->pitch, x->vel);
        Act a = {x->track, x->pitch, (double)x->tick + x->len};
        p->act[p->nact++] = a;
    }
    p->pos = end;
}

/* ------------------------------------------------------------------ live side */
static void rec_push(Eng *g, double tick, int track, int type, int a, int b) {
    int n = (g->rh + 1) % NREC;
    if (n == g->rt_) return;
    Rec r = {tick, track, type, a, b, g->pass};
    g->rec[g->rh] = r; __sync_synchronize(); g->rh = n;
}

static double heard_pos(Eng *g) {                                /* where the song is for the ears */
    double lat = (double)(g->buffer + SUB) / g->sr * g->bpm / 60.0 * PPQ;
    double p = g->P.pos - g->count_in - lat;
    if (g->loop && p < g->l0 && g->P.pos >= g->l0 && g->count_in <= 0 && g->looped) p += g->l1 - g->l0;
    return p;
}

static void run_cmds(Eng *g) {
    while (g->qt != g->qh) {
        Cmd c = g->q[g->qt]; g->qt = (g->qt + 1) % NQ;
        int ch = (c.a & 7) + NT;
        switch (c.kind) {
        case 1: fluid_synth_noteon(g->P.s, ch, c.b, c.c); break;
        case 0: fluid_synth_noteoff(g->P.s, ch, c.b); break;
        case 2: if (c.b == 128) fluid_synth_pitch_bend(g->P.s, ch, c.c); else fluid_synth_cc(g->P.s, ch, c.b, c.c); break;
        case 3: for (int k = NT; k < 16; k++) { fluid_synth_all_notes_off(g->P.s, k); fluid_synth_cc(g->P.s, k, 64, 0); } break;
        }
        if (c.kind <= 2 && g->playing && g->recording)
            rec_push(g, heard_pos(g), c.a & 7, c.kind, c.b, c.c);
    }
}

static void do_stop(Eng *g) {
    cut_track(&g->P, -1);
    g->playing = 0; g->recording = 0; g->count_in = 0;
    for (int t = 0; t < NT; t++) { fluid_synth_pitch_bend(g->P.s, t, 8192); fluid_synth_cc(g->P.s, t, 1, 0); }
}

static void click(Eng *g, int first) { g->ck_env = 0.5f; g->ck_ph = 0; g->ck_f = first ? 1760.0f : 1175.0f; }

static void clock_ext(Eng *g) {
    double t = now_s();
    g->ext = g->ext_on && g->tick_per > 0 && t - g->tick_t < 0.3;
    if (!g->ext) return;
    double b = 60.0 / (g->tick_per * 24.0);
    if (b > 30 && b < 300) g->bpm = b;
}

static void sequencer(Eng *g) {
    if (!g->playing) return;
    clock_ext(g);
    double dt = (double)SUB * g->bpm / 60.0 * PPQ / g->sr;
    if (g->ext && g->count_in <= 0) {                             /* stay on the beat of the MIDI clock */
        double since = (now_s() - g->tick_t) / g->tick_per; if (since > 1) since = 1;
        double e = (g->ticks + since) / 24.0 - g->P.pos / PPQ;
        e -= floor(e + 0.5);
        dt += clampf((float)(e * PPQ * 0.02), (float)(-dt * 0.5), (float)(dt * 0.5));
    }
    int mt = g->metro == 2 || (g->metro == 1 && g->recording);
    if (g->count_in > 0) {
        double a = g->count_in, b = a - dt;
        int ka = (int)ceil(a / PPQ - 1e-9), kb = (int)ceil(b / PPQ - 1e-9);
        if (ka != kb || g->metro_beat < 0) { if (ka > 0) click(g, ka % g->beats == 0); g->metro_beat = 0; }
        g->count_in = b;
        if (b > 0) return;
        dt = -b; g->count_in = 0;
        if (dt <= 0) dt = 1e-6;
        if (mt && fmod(g->P.pos, PPQ) < 1e-6) click(g, fmod(g->P.pos, PPQ * g->beats) < 1e-6);
    }
    while (dt > 0) {
        double step = dt, lim = g->loop && g->l1 > g->l0 && g->P.pos < g->l1 ? g->l1 : 1e12;
        if (g->P.pos + step >= lim) step = lim - g->P.pos;
        if (mt) {
            double a = g->P.pos, b = a + step;
            double k = ceil(a / PPQ - 1e-9);
            if (k * PPQ < b) click(g, ((long)k) % g->beats == 0);
        }
        advance(&g->P, g->notes, g->nn, g->ctls, g->nc, g->trk, step, g->pass);
        dt -= step;
        if (g->P.pos >= lim - 1e-9) {
            g->pass++; g->looped = 1;
            locate(&g->P, g->notes, g->nn, g->ctls, g->nc, g->l0);
        }
    }
    if (g->stop_at_end && !g->loop && !g->recording && g->P.pos >= g->song_end) do_stop(g);
}

/* ------------------------------------------------------------------ effects */
static int fx_init(Fx *f, int sr) {
    for (int k = 0; k < NFX; k++) if (!f->h[k] && !(f->h[k] = bfx_create(sr, SUB))) return 0;
    for (int k = 0; k < NFX; k++) f->idle[k] = 1L << 30;
    return 1;
}
static float send_gain(int v) { return v > 0 ? 1.6f * powf(v / 127.0f, 1.4f) : 0.0f; }     /* 64 = -4 dB, 127 = +4 dB */

/* adds the three effects to L / R. A send nobody uses, once its tail is over, costs nothing. */
static void fx_run(Fx *f, const Trk *trk, float tl[NT][SUB], float tr[NT][SUB], float *L, float *R, int sr) {
    float dly[2 * SUB]; int have_dly = 0;
    float d0 = f->d2r_s, d1 = d0 + (f->d2r - d0) * 0.1f; f->d2r_s = d1;
    for (int k = 0; k < NFX; k++) {
        float in[2 * SUB] = {0}, out[2 * SUB], pk = 0;
        for (int t = 0; t < NT; t++) {
            float want = f->on[k] ? send_gain(k == 0 ? trk[t].mod : k == 1 ? trk[t].dly : trk[t].rev) : 0;
            float a = f->g[k][t], b = a + (want - a) * 0.1f;
            if (fabsf(want - b) < 1e-5f) b = want;
            f->g[k][t] = b;
            if (a == 0 && b == 0) continue;
            for (int i = 0; i < SUB; i++) {
                float g = a + (b - a) * (i + 1) / SUB;
                in[2 * i] += tl[t][i] * g; in[2 * i + 1] += tr[t][i] * g;
            }
        }
        if (k == 2 && have_dly && f->on[2])
            for (int i = 0; i < 2 * SUB; i++) in[i] += dly[i] * (d0 + (d1 - d0) * (i / 2 + 1) / SUB);
        for (int i = 0; i < 2 * SUB; i++) pk = fmaxf(pk, fabsf(in[i]));
        if (pk > 1e-6f) f->idle[k] = 0;
        else if (f->idle[k] > 7L * sr) { f->pk[k] = 0; continue; }
        bfx_process(f->h[k], in, out, SUB);
        float o = 0;
        for (int i = 0; i < SUB; i++) {
            L[i] += out[2 * i]; R[i] += out[2 * i + 1];
            o = fmaxf(o, fmaxf(fabsf(out[2 * i]), fabsf(out[2 * i + 1])));
        }
        f->pk[k] = fmaxf(f->pk[k] * 0.985f, o);
        f->idle[k] = o > 1e-5f && f->on[k] ? 0 : f->idle[k] + SUB;       /* 7 s without sound (delay up to 4 s): rest */
        if (k == 1) { memcpy(dly, out, sizeof(dly)); have_dly = 1; }
    }
}

/* mixes the 8 groups + the effects; the limiter looks one step (64 samples) ahead */
static float mix_sub(Play *p, Fx *f, int sr, float tl[NT][SUB], float tr[NT][SUB],
                     float *dl, float *dr, float *gain, float *L, float *R, float *tpk) {
    float *a[NT], *b[NT];
    for (int t = 0; t < NT; t++) { a[t] = tl[t]; b[t] = tr[t]; }
    fluid_synth_nwrite_float(p->s, SUB, a, b, NULL, NULL);
    float nl[SUB] = {0}, nr[SUB] = {0}, pk = 0;
    for (int t = 0; t < NT; t++) {
        float m = 0;
        for (int i = 0; i < SUB; i++) {
            float l = tl[t][i], r = tr[t][i];
            nl[i] += l; nr[i] += r;
            m = fmaxf(m, fmaxf(fabsf(l), fabsf(r)));
        }
        if (tpk) tpk[t] = fmaxf(tpk[t] * 0.985f, m);
    }
    fx_run(f, p->now, tl, tr, nl, nr, sr);
    for (int i = 0; i < SUB; i++) pk = fmaxf(pk, fmaxf(fabsf(nl[i]), fabsf(nr[i])));
    float want = pk > 0.95f ? 0.95f / pk : 1.0f;
    float g0 = *gain, g1 = want < g0 ? want : g0 + (want - g0) * 0.012f;
    for (int i = 0; i < SUB; i++) {
        float k = g0 + (g1 - g0) * (i + 1) / SUB;
        L[i] = dl[i] * k; R[i] = dr[i] * k;
    }
    *gain = g1;
    memcpy(dl, nl, sizeof(nl)); memcpy(dr, nr, sizeof(nr));
    return pk;
}

static void render_sub(Eng *g, float *L, float *R) {
    run_cmds(g);
    sequencer(g);
    mix_sub(&g->P, &g->F, g->sr, g->tl, g->tr, g->dl, g->dr, &g->gain, L, R, g->tpk);
    for (int i = 0; i < SUB; i++) {
        float k = g->vol_s += (g->master - g->vol_s) * 0.002f;       /* the volume keys glide */
        if (g->fade != g->fade_to) g->fade += clampf(g->fade_to - g->fade, -0.003f, 0.003f);
        float c = 0;
        if (g->ck_env > 0.0005f) {
            c = sinf(g->ck_ph) * g->ck_env; g->ck_ph += 6.2831853f * g->ck_f / g->sr; g->ck_env *= 0.9985f;
        }
        L[i] = (L[i] + c * 0.6f) * k * g->fade; R[i] = (R[i] + c * 0.6f) * k * g->fade;
    }
}

static void render(Eng *g, float *L, float *R, int n) {          /* n a multiple of 64 */
    pthread_mutex_lock(&g->lock);
    for (int i = 0; i < n; i += SUB) render_sub(g, L + i, R + i);
    g->voices = fluid_synth_get_active_voice_count(g->P.s);
    pthread_mutex_unlock(&g->lock);
}

API void eng_process(Eng *g, float *L, float *R, int n) {        /* desktop: any size */
    ftz();
    double c0 = cpu_now();
    int m = n;
    while (n > 0) {
        if (!g->have) { render(g, g->hl, g->hr, SUB); g->have = SUB; }
        int k = n < g->have ? n : g->have;
        memcpy(L, g->hl + SUB - g->have, k * sizeof(float)); memcpy(R, g->hr + SUB - g->have, k * sizeof(float));
        L += k; R += k; n -= k; g->have -= k;
    }
    g->load = g->load * 0.95f + 0.05f * (float)((cpu_now() - c0) * g->sr / m);
}

/* ------------------------------------------------------------------ API */
API Eng *eng_create(int sr, int block, const char *sf2, int poly) {
    fluid_set_log_function(FLUID_INFO, NULL, NULL);
    if (!getenv("BDAW_LOG")) fluid_set_log_function(FLUID_WARN, NULL, NULL);
    Eng *g = calloc(1, sizeof(Eng));
    g->sr = sr; g->block = block / SUB * SUB; if (g->block < SUB) g->block = SUB;
    strncpy(g->path, sf2, sizeof(g->path) - 1);
    g->set = mk_settings(sr, poly);
    if (!play_init(&g->P, g->set, sf2) || !fx_init(&g->F, sr)) { free(g); return NULL; }
    pthread_mutexattr_t at; pthread_mutexattr_init(&at); pthread_mutexattr_setprotocol(&at, PTHREAD_PRIO_INHERIT);
    pthread_mutex_init(&g->lock, &at); pthread_mutex_init(&g->qlock, NULL);
    g->bpm = 120; g->beats = 4; g->master = 0.9f; g->gain = 1; g->fade = 0; g->fade_to = 1; g->song_end = 4 * PPQ;
    g->bl = calloc(4096, 4); g->br = calloc(4096, 4); g->buf16 = calloc(8192, 2);
    return g;
}

static fluid_defpreset_t *find_preset(Eng *g, int bank, int prog) {
    fluid_sfont_t *sf = fluid_synth_get_sfont_by_id(g->P.s, g->P.sf);
    fluid_preset_t *p = sf ? fluid_sfont_get_preset(sf, bank, prog) : NULL;
    return p ? (fluid_defpreset_t *)fluid_preset_get_data(p) : NULL;
}

/* read a sound's samples from the SD card into memory (page cache). Returns the bytes, 0 if there is no such sound */
API long eng_prefault(Eng *g, int bank, int prog) {
    fluid_defpreset_t *dp = find_preset(g, bank, prog);
    long total = 0; volatile char sink = 0;
    if (!dp) return 0;
    long pg = sysconf(_SC_PAGESIZE);
    fluid_sample_t *seen[1024]; int ns = 0;
    for (int go = 0; go < 2; go++)                               /* first ask for all of it, then touch it */
        for (fluid_preset_zone_t *z = dp->zone; z; z = z->next) {
            if (!z->inst) continue;
            for (fluid_inst_zone_t *iz = z->inst->zone; iz; iz = iz->next) {
                fluid_sample_t *s = iz->sample;
                if (!s || s->end <= s->start) continue;
                if (go) {                                        /* zones share samples: each one once */
                    int k = 0; while (k < ns && seen[k] != s) k++;
                    if (k < ns) continue;
                    if (ns < 1024) seen[ns++] = s;
                }
                char *a = (char *)(s->data + s->start), *b = (char *)(s->data + s->end);
                char *a0 = (char *)((uintptr_t)a / pg * pg);
                if (!go) madvise(a0, b - a0, MADV_WILLNEED);
                else {
                    for (char *q = a; q < b; q += pg) sink ^= *q;
                    total += b - a;
                    fluid_voice_optimize_sample(s);
                }
            }
        }
    return total;
}

/* the list of sounds: "bank prog name\n" */
API int eng_presets(Eng *g, char *out, int max) {
    fluid_sfont_t *sf = fluid_synth_get_sfont_by_id(g->P.s, g->P.sf);
    fluid_preset_t *p; int n = 0;
    fluid_sfont_iteration_start(sf);
    while ((p = fluid_sfont_iteration_next(sf)) && n < max - 64)
        n += snprintf(out + n, max - n, "%d %d %s\n", fluid_preset_get_banknum(p), fluid_preset_get_num(p), fluid_preset_get_name(p));
    return n;
}

static void cmd(Eng *g, int k, int a, int b, int c) {
    pthread_mutex_lock(&g->qlock);
    int n = (g->qh + 1) % NQ;
    if (n != g->qt) { Cmd x = {k, a, b, c}; g->q[g->qh] = x; __sync_synchronize(); g->qh = n; }
    pthread_mutex_unlock(&g->qlock);
}
API void eng_note(Eng *g, int track, int pitch, int vel) { cmd(g, vel > 0, track, pitch, vel); }
API void eng_ctl(Eng *g, int track, int type, int val) { cmd(g, 2, track, type, val); }
API void eng_live_off(Eng *g) { cmd(g, 3, 0, 0, 0); }

/* v: 8 ints per track: bank prog vol pan mod dly rev audible */
API void eng_tracks(Eng *g, const int *v) {
    pthread_mutex_lock(&g->lock);
    memcpy(g->trk, v, sizeof(g->trk));
    apply_tracks(&g->P, g->trk);
    pthread_mutex_unlock(&g->lock);
}

API void eng_song(Eng *g, const Note *n, int nn, const Ctl *c, int nc, int end) {
    Note *a = malloc((nn + 1) * sizeof(Note)); Ctl *b = malloc((nc + 1) * sizeof(Ctl));
    memcpy(a, n, nn * sizeof(Note)); memcpy(b, c, nc * sizeof(Ctl));
    pthread_mutex_lock(&g->lock);
    Note *oa = g->notes; Ctl *ob = g->ctls;
    g->notes = a; g->nn = nn; g->ctls = b; g->nc = nc; g->song_end = end;
    g->P.ni = first_note(a, nn, g->P.pos);
    g->P.ci = 0; while (g->P.ci < nc && b[g->P.ci].tick < g->P.pos) g->P.ci++;
    pthread_mutex_unlock(&g->lock);
    free(oa); free(ob);
}

API void eng_setup(Eng *g, double bpm, int beats, int loop, int l0, int l1, int metro, int ext, double master) {
    pthread_mutex_lock(&g->lock);
    g->ext_on = ext;
    if (!g->ext) g->bpm = bpm;
    g->beats = beats; g->loop = loop; g->l0 = l0; g->l1 = l1; g->metro = metro; g->master = (float)master;
    pthread_mutex_unlock(&g->lock);
}

/* p: 3 x n settings in bafx's order (MOD, DELAY, REVERB); on: which are not Off; d2r: delay into the reverb */
API void eng_fx(Eng *g, const float *p, int n, const int *on, float d2r) {
    if (n > NBP) n = NBP;
    pthread_mutex_lock(&g->lock);
    for (int k = 0; k < NFX; k++) {
        memcpy(g->F.p[k], p + k * n, n * sizeof(float));
        g->F.on[k] = on[k];
        bfx_set_params(g->F.h[k], g->F.p[k]);
    }
    g->F.d2r = d2r;
    pthread_mutex_unlock(&g->lock);
}

API void eng_play(Eng *g, double pos, double count_in, int rec) {
    pthread_mutex_lock(&g->lock);
    g->rt_ = g->rh; g->pass++; g->looped = 0;
    locate(&g->P, g->notes, g->nn, g->ctls, g->nc, pos);
    g->count_in = count_in; g->metro_beat = -1;
    g->recording = rec; g->playing = 1; g->stop_at_end = pos < g->song_end;
    pthread_mutex_unlock(&g->lock);
}
API void eng_record(Eng *g, int on) { g->recording = on; if (on) g->stop_at_end = 0; }
API void eng_stop(Eng *g) { pthread_mutex_lock(&g->lock); do_stop(g); pthread_mutex_unlock(&g->lock); }
API double eng_heard(Eng *g) { return heard_pos(g); }

API int eng_rec_poll(Eng *g, Rec *out, int max) {
    int n = 0;
    while (g->rt_ != g->rh && n < max) { out[n++] = g->rec[g->rt_]; g->rt_ = (g->rt_ + 1) % NREC; }
    return n;
}

API void eng_midi_rt(Eng *g, int b) {
    double t = now_s();
    if (b == 0xF8) {
        double d = t - g->tick_t;
        if (d > 0.005 && d < 0.1) g->tick_per = g->tick_per > 0 && fabs(d - g->tick_per) < g->tick_per * 0.5 ? g->tick_per * 0.95 + d * 0.05 : d;
        g->tick_t = t; g->ticks++;
    } else if (b == 0xFA) { g->ticks = -1; }
}

/* 0 pos, 1 playing, 2 recording, 3 count-in ticks, 4 load, 5 voices, 6 underruns, 7 open, 8 rt, 9 buffer, 10 period,
 * 11 bpm, 12 ext, 13 pass, 14 out peak, 15 load peak (reset by reading), 16.. track peaks, 24.. effect peaks */
API void eng_status(Eng *g, float *o) {
    float v[27] = {(float)g->P.pos, g->playing, g->recording, (float)g->count_in, g->load, g->voices, g->underruns,
                   g->play_open, g->rt, g->buffer, g->period, (float)g->bpm, g->ext, g->pass, g->out_pk, g->load_pk};
    for (int t = 0; t < NT; t++) v[16 + t] = g->tpk[t];
    for (int k = 0; k < NFX; k++) v[24 + k] = g->F.pk[k];
    g->load_pk = 0;
    memcpy(o, v, sizeof(v));
}

/* ------------------------------------------------------------------ export */
static void put32(unsigned char *p, uint32_t v) { p[0] = v; p[1] = v >> 8; p[2] = v >> 16; p[3] = v >> 24; }
static void wav_head(FILE *f, int sr, int bits, uint32_t bytes) {
    unsigned char h[44] = "RIFF....WAVEfmt ";
    put32(h + 4, bytes + 36); put32(h + 16, 16); h[20] = 1; h[22] = 2; put32(h + 24, sr);
    put32(h + 28, sr * 2 * bits / 8); h[32] = 2 * bits / 8; h[34] = bits;
    memcpy(h + 36, "data", 4); put32(h + 40, bytes);
    fseek(f, 0, SEEK_SET); fwrite(h, 1, 44, f);
}

static void *exporter(void *arg) {
    Eng *g = arg;
    ftz();
    nice(5);
    fluid_settings_t *set = mk_settings(g->sr, 256);
    Play *p = calloc(1, sizeof(Play));
    FILE *f = NULL; lame_t lm = NULL; Note *n = NULL; Ctl *c = NULL;
    float (*tl)[SUB] = calloc(NT, sizeof(*tl)), (*tr)[SUB] = calloc(NT, sizeof(*tr));
    float dl[SUB] = {0}, dr[SUB] = {0}, L[SUB], R[SUB], gain = 1;
    unsigned char *out = malloc(16384);
    char tmp[1100]; snprintf(tmp, sizeof(tmp), "%s.part", g->xpath);
    if (!play_init(p, set, g->path)) { snprintf(g->xerr, sizeof(g->xerr), "SOUND LIBRARY NOT LOADED"); goto done; }
    if (!fx_init(&g->XF, g->sr)) { snprintf(g->xerr, sizeof(g->xerr), "NOT ENOUGH MEMORY"); goto done; }
    pthread_mutex_lock(&g->lock);
    memcpy(g->XF.p, g->F.p, sizeof(g->F.p)); memcpy(g->XF.on, g->F.on, sizeof(g->F.on)); g->XF.d2r = g->XF.d2r_s = g->F.d2r;
    int nn = g->nn, nc = g->nc; double bpm = g->bpm; float master = EXPORT_GAIN; Trk trk[NT]; memcpy(trk, g->trk, sizeof(trk));
    n = malloc((nn + 1) * sizeof(Note)); c = malloc((nc + 1) * sizeof(Ctl));
    memcpy(n, g->notes, nn * sizeof(Note)); memcpy(c, g->ctls, nc * sizeof(Ctl));
    pthread_mutex_unlock(&g->lock);
    if (g->xsolo >= 0) for (int t = 0; t < NT; t++) trk[t].audible = t == g->xsolo;
    f = fopen(tmp, "wb+");
    if (!f) { snprintf(g->xerr, sizeof(g->xerr), "CAN'T WRITE THE FILE"); goto done; }
    if (g->xfmt == 1) {
        lm = lame_init();
        lame_set_in_samplerate(lm, g->sr); lame_set_num_channels(lm, 2); lame_set_brate(lm, g->xq); lame_set_quality(lm, 5);
        lame_set_mode(lm, JOINT_STEREO); lame_set_bWriteVbrTag(lm, 1);
        if (lame_init_params(lm) < 0) { snprintf(g->xerr, sizeof(g->xerr), "MP3 ENCODER ERROR"); goto done; }
    } else wav_head(f, g->sr, g->xq, 0);
    apply_tracks(p, trk);
    for (int k = 0; k < NFX; k++) {                              /* the settings in place and no old tails */
        float z[2 * SUB];
        bfx_set_params(g->XF.h[k], g->XF.p[k]);
        for (int i = 0; i < g->sr / 5 / SUB; i++) { memset(z, 0, sizeof(z)); bfx_process(g->XF.h[k], z, z, SUB); }
        bfx_clear(g->XF.h[k]);
        for (int t = 0; t < NT; t++) g->XF.g[k][t] = g->XF.on[k] ? send_gain(k == 0 ? trk[t].mod : k == 1 ? trk[t].dly : trk[t].rev) : 0;
    }
    locate(p, n, nn, c, nc, g->xa);
    double dt = (double)SUB * bpm / 60.0 * PPQ / g->sr;
    long body = (long)ceil((g->xb - g->xa) / dt), tail = g->xtail ? 12L * g->sr / SUB : 0, quiet = 0; uint32_t bytes = 0;
    for (long i = -1; i < body + tail && !g->xcancel; i++) {     /* -1: the limiter's look-ahead */
        if (i + 1 < body) advance(p, n, nn, c, nc, trk, fmin(dt, g->xb - p->pos), 0);
        else if (i + 1 == body) cut_track(p, -1);
        float pk = mix_sub(p, &g->XF, g->sr, tl, tr, dl, dr, &gain, L, R, NULL);
        if (i < 0) continue;
        for (int k = 0; k < SUB; k++) { L[k] = clampf(L[k] * master, -1, 1); R[k] = clampf(R[k] * master, -1, 1); }
        size_t w = 0;
        if (lm) { int m = lame_encode_buffer_ieee_float(lm, L, R, SUB, out, 16384); if (m > 0) w = fwrite(out, 1, m, f) - m; }
        else {
            int o = 0;
            for (int k = 0; k < SUB; k++) for (int s = 0; s < 2; s++) {
                float x = s ? R[k] : L[k];
                if (g->xq == 24) { int v = (int)lrintf(x * 8388607.0f); out[o++] = v; out[o++] = v >> 8; out[o++] = v >> 16; }
                else { int v = (int)lrintf(x * 32767.0f); out[o++] = v; out[o++] = v >> 8; }
            }
            w = fwrite(out, 1, o, f) - o; bytes += o;
        }
        if (w) { snprintf(g->xerr, sizeof(g->xerr), "SD CARD FULL?"); break; }
        g->xprog = i < body ? (float)i / body * 0.97f : 0.98f;
        if (i >= body) { quiet = pk < 0.0003f ? quiet + 1 : 0; if (quiet > g->sr * 2L / SUB) break; }
    }
    if (lm) {
        int m = lame_encode_flush(lm, out, 16384); if (m > 0) fwrite(out, 1, m, f);
        size_t t = lame_get_lametag_frame(lm, out, 16384);
        if (t > 0 && t < 16384) { fseek(f, 0, SEEK_SET); fwrite(out, 1, t, f); }
    } else wav_head(f, g->sr, g->xq, bytes);
done:
    if (f) { fflush(f); fsync(fileno(f)); fclose(f); if (g->xerr[0] || g->xcancel) unlink(tmp); else rename(tmp, g->xpath); }
    if (lm) lame_close(lm);
    if (p->s) delete_fluid_synth(p->s);
    delete_fluid_settings(set);
    free(p); free(n); free(c); free(tl); free(tr); free(out);
    g->xprog = 1; g->xrun = 0;
    return NULL;
}

/* fmt 0 WAV (q = bits), 1 MP3 (q = kbit/s); solo: track or -1; ticks a..b */
API int eng_export(Eng *g, const char *path, int fmt, int q, int a, int b, int solo, int tail) {
    if (g->xrun || b <= a) return 0;
    strncpy(g->xpath, path, sizeof(g->xpath) - 1);
    g->xfmt = fmt; g->xq = q; g->xa = a; g->xb = b; g->xsolo = solo; g->xtail = tail;
    g->xerr[0] = 0; g->xprog = 0; g->xcancel = 0; g->xrun = 1;
    pthread_attr_t at; pthread_attr_init(&at); pthread_attr_setstacksize(&at, 4 << 20);
    if (pthread_create(&g->xth, &at, exporter, g)) { g->xrun = 0; return 0; }
    pthread_detach(g->xth);
    return 1;
}
API int eng_export_busy(Eng *g) { return g->xrun; }
API float eng_export_progress(Eng *g) { return g->xprog; }
API const char *eng_export_error(Eng *g) { return g->xerr; }
API void eng_export_cancel(Eng *g) { g->xcancel = 1; }

/* ------------------------------------------------------------------ ALSA out (libasound loaded at run time) */
typedef int (*f_open)(void **, const char *, int, int);
typedef int (*f_setp)(void *, int, int, unsigned, unsigned, int, unsigned);
typedef int (*f_getp)(void *, unsigned long *, unsigned long *);
typedef long (*f_writei)(void *, const void *, unsigned long);
typedef int (*f_recover)(void *, int, int);
typedef int (*f_pcm)(void *);
typedef const char *(*f_strerror)(int);
static struct { f_open open; f_setp setp; f_getp getp; f_writei writei; f_recover recover; f_pcm drop, close; f_strerror strerror; } A;

static int alsa_load(void) {
    static int done = 0;
    if (done) return done > 0;
    void *h = dlopen("libasound.so.2", RTLD_NOW);
    if (!h) { done = -1; return 0; }
    A.open = (f_open)dlsym(h, "snd_pcm_open"); A.setp = (f_setp)dlsym(h, "snd_pcm_set_params");
    A.getp = (f_getp)dlsym(h, "snd_pcm_get_params"); A.writei = (f_writei)dlsym(h, "snd_pcm_writei");
    A.recover = (f_recover)dlsym(h, "snd_pcm_recover"); A.drop = (f_pcm)dlsym(h, "snd_pcm_drop");
    A.close = (f_pcm)dlsym(h, "snd_pcm_close"); A.strerror = (f_strerror)dlsym(h, "snd_strerror");
    done = (A.open && A.setp && A.getp && A.writei && A.recover && A.drop && A.close && A.strerror) ? 1 : -1;
    return done > 0;
}
static void p_close(Eng *g) { if (g->pcm) { A.drop(g->pcm); A.close(g->pcm); g->pcm = NULL; } g->play_open = 0; }
static int p_open(Eng *g) {
    char list[512]; strncpy(list, g->devs, sizeof(list) - 1); list[511] = 0;
    unsigned us = (unsigned)((double)g->want_frames * 1e6 / g->sr);
    char *save = NULL;
    for (char *dev = strtok_r(list, "\n", &save); dev; dev = strtok_r(NULL, "\n", &save)) {
        void *pcm = NULL; int err = -16;
        for (int t = 0; t < 30 && err == -16; t++) { err = A.open(&pcm, dev, 0, 0); if (err == -16) usleep(100000); }
        if (err < 0) { snprintf(g->err, sizeof(g->err), "%s: %s", dev, A.strerror(err)); continue; }
        err = A.setp(pcm, 2, 3, 2, (unsigned)g->sr, 1, us);
        if (err < 0) { snprintf(g->err, sizeof(g->err), "%s set_params: %s", dev, A.strerror(err)); A.close(pcm); continue; }
        unsigned long b = 0, p = 0; A.getp(pcm, &b, &p);
        g->pcm = pcm; g->buffer = (int)b; g->period = (int)p; g->opened_frames = g->want_frames;
        strncpy(g->dev, dev, sizeof(g->dev) - 1); g->err[0] = 0; g->play_open = 1;
        return 1;
    }
    return 0;
}
static void write_block(Eng *g, int n) {
    double c0 = cpu_now();
    render(g, g->bl, g->br, n);
    float pk = 0;
    for (int i = 0; i < n; i++) {
        float l = clampf(g->bl[i], -1, 1), r = clampf(g->br[i], -1, 1);
        g->buf16[2 * i] = (short)lrintf(l * 32767.0f); g->buf16[2 * i + 1] = (short)lrintf(r * 32767.0f);
        pk = fmaxf(pk, fmaxf(fabsf(l), fabsf(r)));
    }
    g->out_pk = fmaxf(g->out_pk * 0.97f, pk);
    if (pk < 1.0f / 32767.0f)                       /* the Brick's codec pops on true digital silence */
        for (int i = 0; i < n; i++) { short d = (i & 1) ? -1 : 1; g->buf16[2 * i] = d; g->buf16[2 * i + 1] = d; }
    float ld = (float)((cpu_now() - c0) * g->sr / n);
    g->load = g->load * 0.95f + 0.05f * ld; if (ld > g->load_pk) g->load_pk = ld;
    int done = 0;
    while (done < n && g->pcm) {
        long w = A.writei(g->pcm, g->buf16 + done * 2, (unsigned long)(n - done));
        if (w < 0) {
            g->underruns++;
            if (A.recover(g->pcm, (int)w, 1) < 0) { snprintf(g->err, sizeof(g->err), "write failed: %s", A.strerror((int)w)); p_close(g); }
            continue;
        }
        done += (int)w;
    }
}
static void *writer(void *arg) {
    Eng *g = arg;
    ftz();
    struct sched_param sp; sp.sched_priority = 50;
    g->rt = pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp) == 0;
    while (g->run) {
        if (g->reopen) {
            if (g->pcm) { g->fade_to = 0; for (int i = 0; i < 8 && g->pcm; i++) write_block(g, g->block); p_close(g); }
            pthread_mutex_lock(&g->lock); strncpy(g->devs, g->next_devs, sizeof(g->devs) - 1); g->reopen = 0; pthread_mutex_unlock(&g->lock);
        }
        if (g->pcm && g->want_frames != g->opened_frames) p_close(g);
        if (!g->pcm) {
            if (!p_open(g)) { usleep(500000); continue; }
            g->fade = 0; g->fade_to = 1;
        }
        write_block(g, g->block);
    }
    p_close(g);
    return NULL;
}
API int eng_start(Eng *g, const char *devs, int frames) {
    if (!alsa_load()) return 0;
    strncpy(g->devs, devs, sizeof(g->devs) - 1); g->want_frames = frames; g->run = 1;
    if (pthread_create(&g->pth, NULL, writer, g)) { g->run = 0; return 0; }
    return 1;
}
API void eng_set_output(Eng *g, const char *devs) {
    pthread_mutex_lock(&g->lock); strncpy(g->next_devs, devs, sizeof(g->next_devs) - 1); g->reopen = 1; pthread_mutex_unlock(&g->lock);
}
API void eng_set_buffer(Eng *g, int frames) { g->want_frames = frames; }
API const char *eng_device(Eng *g) { return g->dev; }
API const char *eng_error(Eng *g) { return g->err; }
API int bdaw_version(void) { return 2; }

/* ------------------------------------------------------------------ SF3 -> SF2, once */
typedef struct { const unsigned char *d; const unsigned char *shdr; int n; const uint32_t *len, *ofs; uint32_t smpl_in;
                 int fd; off_t smpl_out; volatile int next, fail; volatile float *prog; } Unp;
static uint32_t rd32(const unsigned char *p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }

static void *unp_worker(void *arg) {
    Unp *u = arg;
    for (;;) {
        int i = __sync_fetch_and_add(&u->next, 1);
        if (i >= u->n || u->fail) return NULL;
        const unsigned char *h = u->shdr + i * 46; uint32_t s = rd32(h + 20), e = rd32(h + 24);
        short *pcm = NULL; int ch = 0, sr = 0;
        int m = stb_vorbis_decode_memory(u->d + u->smpl_in + s, (int)(e - s), &ch, &sr, &pcm);
        if (m <= 0 || ch != 1) { u->fail = i + 1; free(pcm); return NULL; }
        size_t want = (size_t)u->len[i] * 2, have = (size_t)m * 2; if (have > want) have = want;
        if (pwrite(u->fd, pcm, have, u->smpl_out + (off_t)u->ofs[i] * 2) != (ssize_t)have) u->fail = -1;
        free(pcm);
        *u->prog = (float)i / u->n;
    }
}

/* 1 ok, 0 not a usable SF3, -1 write error (card full) */
API int sf3_unpack(const char *in, const char *out, volatile float *prog, int threads) {
    int fi = open(in, O_RDONLY); if (fi < 0) return 0;
    off_t size = lseek(fi, 0, SEEK_END);
    unsigned char *d = mmap(NULL, size, PROT_READ, MAP_PRIVATE, fi, 0); close(fi);
    if (d == MAP_FAILED) return 0;
    const unsigned char *info = NULL, *pdta = NULL, *smpl = NULL, *shdr = NULL; uint32_t il = 0, pl = 0, hl = 0;
    if (memcmp(d, "RIFF", 4) || memcmp(d + 8, "sfbk", 4)) { munmap(d, size); return 0; }
    for (off_t p = 12; p + 12 <= size;) {
        uint32_t n = rd32(d + p + 4);
        if (!memcmp(d + p + 8, "INFO", 4)) { info = d + p; il = n + 8; }
        if (!memcmp(d + p + 8, "sdta", 4)) smpl = d + p + 12;
        if (!memcmp(d + p + 8, "pdta", 4)) { pdta = d + p; pl = n + 8; }
        p += 8 + n;                                                /* some SF3 writers leave out the pad byte */
        if ((n & 1) && (p + 4 > size || memcmp(d + p, "LIST", 4))) p++;
    }
    int rc = 0; uint32_t *len = NULL, *ofs = NULL; unsigned char *np = NULL; int fd = -1;
    if (!info || !pdta || !smpl || memcmp(smpl, "smpl", 4)) goto end;
    for (const unsigned char *p = pdta + 12; p + 8 <= pdta + pl;) {
        uint32_t n = rd32(p + 4); if (!memcmp(p, "shdr", 4)) { shdr = p + 8; hl = n; } p += 8 + n + (n & 1);
    }
    if (!shdr) goto end;
    int n = hl / 46 - 1;
    len = malloc(n * 4); ofs = malloc(n * 4);
    uint32_t total = 0;
    for (int i = 0; i < n; i++) {                                 /* the last Ogg page says how long it is */
        const unsigned char *b = smpl + 8 + rd32(shdr + i * 46 + 20), *e = smpl + 8 + rd32(shdr + i * 46 + 24), *q = e - 27;
        while (q > b && memcmp(q, "OggS", 4)) q--;
        if (memcmp(q, "OggS", 4)) goto end;
        len[i] = rd32(q + 6); ofs[i] = total; total += len[i] + 46;
    }
    np = malloc(pl); memcpy(np, pdta, pl);
    unsigned char *nh = np + (shdr - pdta);
    for (int i = 0; i < n; i++) {
        unsigned char *h = nh + i * 46; uint32_t l0 = rd32(h + 28), l1 = rd32(h + 32);
        put32(h + 20, ofs[i]); put32(h + 24, ofs[i] + len[i]); put32(h + 28, ofs[i] + l0); put32(h + 32, ofs[i] + l1);
        h[44] &= ~0x10;
    }
    fd = open(out, O_RDWR | O_CREAT | O_TRUNC, 0644);
    if (fd < 0) { rc = -1; goto end; }
    uint32_t sb = total * 2; unsigned char h[12];
    memcpy(h, "RIFF", 4); put32(h + 4, 4 + il + 20 + sb + pl); memcpy(h + 8, "sfbk", 4);
    off_t o = 0; rc = -1;
    if (pwrite(fd, h, 12, o) != 12) goto end; o += 12;
    if (pwrite(fd, info, il, o) != (ssize_t)il) goto end;
    if (!memcmp(info + 12, "ifil", 4)) { unsigned char v[4] = {2, 0, 1, 0}; if (pwrite(fd, v, 4, o + 20) != 4) goto end; }   /* 2.01 */
    o += il;
    unsigned char s[20]; memcpy(s, "LIST", 4); put32(s + 4, 12 + sb); memcpy(s + 8, "sdtasmpl", 8); put32(s + 16, sb);
    if (pwrite(fd, s, 20, o) != 20) goto end; o += 20;
    if (pwrite(fd, np, pl, o + sb) != (ssize_t)pl) goto end;
    Unp u = {d, shdr, n, len, ofs, (uint32_t)(smpl + 8 - d), fd, o, 0, 0, prog};
    pthread_t th[8]; if (threads > 8) threads = 8;
    pthread_attr_t at; pthread_attr_init(&at); pthread_attr_setstacksize(&at, 4 << 20);
    for (int i = 0; i < threads; i++) pthread_create(&th[i], &at, unp_worker, &u);
    for (int i = 0; i < threads; i++) pthread_join(th[i], NULL);
    rc = u.fail > 0 ? 0 : u.fail < 0 ? -1 : fsync(fd) ? -1 : 1;
end:
    if (fd >= 0) close(fd);
    free(len); free(ofs); free(np); munmap(d, size);
    *prog = 1;
    return rc;
}
