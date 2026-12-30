/*
 * SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Alessandro Pietrosanti (BrickWorld, brickworldhub.com)
 *
 * bafx - native audio engine for BrickAmbientFX (Sarta Edition), an ambient stereo multi-effect for the TrimUI Brick.
 * Built on the BrickFX 0.2.2 engine (bfx.c): same USB capture, drift resampler and ALSA writer.
 *
 *   USB audio in (capture thread) -> ring buffer -> adaptive resampler -> FX chain -> ALSA out (writer thread)
 *
 *   FX chain:  COMP -> AMP (+CAB) -> MOD -> DELAY -> REVERB            (routing SERIAL)
 *              COMP -> AMP (+CAB) -> MOD -+-> DELAY  -+-> out         (routing PARALLEL: split into two paths,
 *                                         +-> REVERB -+                 balance and stereo spread between them)
 *              then output width (mid/side) and FREEZE on delay + reverb.
 *              PLAY page (1.3.0): gestures on the settings of one effect, a filter after the chain, scope, tuner.
 *
 * Python only sends parameters and reads a status array; the audio threads never touch Python.
 * Build: see build.sh (zig cc cross-compiles for the Brick and Linux x86_64).
 */
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <pthread.h>
#include <dlfcn.h>
#include <sched.h>
#include <time.h>
#include <unistd.h>
#include <stdint.h>

#define API __attribute__((visibility("default")))

#define RB (1 << 14)               /* input ring: 16384 frames (0.34 s) */
#define RBM (RB - 1)
#define DSIZE (1 << 18)            /* delay line: 262144 frames (5.4 s at 48 kHz) */
#define DMASK (DSIZE - 1)
#define CSIZE 4096                 /* chorus / flanger / vibrato line: 85 ms */
#define TSIZE 4096                 /* 1.10.0: TAPE line, 85 ms (it reads 10 ms behind, +/- the wow) */
#define CMASK (CSIZE - 1)
#define GSIZE (1 << 17)            /* glitch buffer: 2.7 s */
#define GMASK (GSIZE - 1)
#define PSIZE 16384                /* reverb pre-delay: 0.34 s */
#define PSSIZE 8192                /* pitch shifter line */
#define PSMASK (PSSIZE - 1)
#define MAXBLOCK 1024
#define NTARGET 5                  /* PLAY targets: CMP, AMP, MOD, DLY, REV */
#define SCOPE 4096                 /* scope: output frames kept for the app */
#define TUNE_N 4096                /* tuner: 4096 samples at 12 kHz = 0.34 s */
#define TWO_PI 6.283185307179586
#define PI_F 3.14159265f

/* Parameter order: ENGINE_KEYS in brickambientfx.py */
enum { P_ON, P_INGAIN, P_OUTGAIN, P_ROUTE, P_TRAILS, P_FREEZE, P_ROUTING, P_BALANCE, P_SPREAD, P_WIDTH_OUT,
       P_CMP_TYPE, P_CMP_THR, P_CMP_RATIO, P_CMP_ATK, P_CMP_REL, P_CMP_MAKEUP, P_CMP_MIX, P_CMP_SWELL,
       P_AMP_TYPE, P_AMP_GAIN, P_AMP_BASS, P_AMP_MID, P_AMP_TREBLE, P_AMP_CAB, P_AMP_LEVEL,
       P_MOD_TYPE, P_MOD_RATE, P_MOD_DEPTH, P_MOD_COLOR, P_MOD_MIX,
       P_DLY_TYPE, P_DLY_TIME, P_DLY_FB, P_DLY_MIX, P_DLY_MODE, P_DLY_WIDTH, P_DLY_HICUT, P_DLY_LOCUT,
       P_DLY_MODDEPTH, P_DLY_MODRATE, P_DLY_COLOR,
       P_REV_TYPE, P_REV_DECAY, P_REV_PRE, P_REV_DAMP, P_REV_LOCUT, P_REV_MOD, P_REV_COLOR, P_REV_MIX,
       P_AMP_MODEL,               /* 1.4.0: serial of the neural model the app wants (0 = none) */
       P_GL_EVENTS, P_GL_TRIG,    /* 1.5.0: glitch events switched on (bit n = event n+1), trigger clock/attack/both */
       P_AMP_IR,                  /* 1.6.0: serial of the cabinet IR the app wants (0 = none), with Cabinet = IR */
       P_EQ_TYPE, P_EQ_LCUT, P_EQ_LOW, P_EQ_LOWF, P_EQ_LMID, P_EQ_LMIDF, P_EQ_HMID, P_EQ_HMIDF,   /* 1.7.0: EQ */
       P_EQ_HIGH, P_EQ_HIGHF, P_EQ_HCUT, P_EQ_Q,
       P_ORDER,                   /* 1.7.0: chain order, 6 digits base 6 (0 = the usual order) */
       P_REV_SHIFT,               /* 1.8.0: shimmer reverb interval in semitones (12 = octave up) */
       P_EF_THR, P_EF_ATK, P_EF_REL, P_EF_FLOOR, P_EF_MODE,   /* 1.9.0: FILTER block (envelope filter) */
       P_FLT_TYPE, P_EF_RANGE, P_EF_RES, P_EF_MIX,
       P_FLT_POS,                 /* 1.9.0: where the FILTER sits in the chain: before block n of the order (0 = first) */
       P_TP_TYPE, P_TP_DRIVE, P_TP_WOW, P_TP_FLUT, P_TP_AGE, P_TP_HISS, P_TP_DROP, P_TP_MIX,   /* 1.10.0: TAPE block */
       P_TP_POS,                  /* 1.10.0: where the TAPE sits in the chain of seven (FILTER included); 7 = last */
       P_TP_SPEED,                /* 1.10.0 beta 2: tape speed, x0.25 .. x2 of the machine's own */
       P_COUNT };
enum { FLT_OFF, FLT_ENV };
enum { TAPE_OFF, TAPE_STUDIO, TAPE_CASSETTE, TAPE_WORN };
enum { MODE_STEREO, MODE_PINGPONG, MODE_MONO };
enum { ROUTE_STEREO, ROUTE_L, ROUTE_R, ROUTE_SUM };
enum { ROUTING_SERIAL, ROUTING_PARALLEL, ROUTING_SPLIT_LR };   /* split L/R: 1.7.0 */
enum { B_CMP, B_EQ, B_AMP, B_MOD, B_DLY, B_REV, NBLOCK, B_FLT = NBLOCK, B_TAPE };   /* chain blocks (1.7.0); FILTER 1.9.0, TAPE 1.10.0 */
enum { CMP_OFF, CMP_STUDIO, CMP_OPTO, CMP_LIMIT, CMP_SWELL };
enum { AMP_OFF, AMP_CLEAN, AMP_CRUNCH, AMP_LEAD, AMP_FUZZ, AMP_LOFI, AMP_NEURAL };
enum { CAB_OFF, CAB_1X12, CAB_2X12, CAB_4X12, CAB_RADIO, CAB_IR };
enum { MOD_OFF, MOD_CHORUS, MOD_ENSEMBLE, MOD_FLANGER, MOD_PHASER, MOD_TREMOLO, MOD_PAN, MOD_VIBRATO, MOD_GLITCH };
enum { DLY_OFF, DLY_DIGITAL, DLY_TAPE, DLY_ANALOG, DLY_DUAL, DLY_REVERSE, DLY_SHIMMER };
enum { REV_OFF, REV_ROOM, REV_PLATE, REV_HALL, REV_CLOUD, REV_SHIMMER, REV_BLOOM };
enum { GL_NONE, GL_REPEAT, GL_REVERSE, GL_OCTAVE, GL_STOP, GL_DROP,
       GL_SHUFFLE, GL_RAT_UP, GL_RAT_DOWN, GL_PACKET, GL_CRUSH, GL_COMB,   /* 1.5.0: six more */
       GL_MOSAIC, GL_GRAIN, GL_BITFLIP,                                   /* 1.5.0 phase B: three more */
       GL_SFREEZE, GL_SBLUR, GL_COUNT };                                  /* 1.5.0 phase C: spectral */
enum { TRIG_CLOCK, TRIG_ATTACK, TRIG_BOTH };
#define COMB_N 2048                /* glitch comb: up to 42 ms */
#define MOS_N 4                    /* glitch mosaic: read heads */
#define GR_N 16                    /* glitch grain scatter: grains */
#define SP_N 2048                  /* glitch spectral: FFT size (43 ms), hop SP_N / 4 */
#define SP_H (SP_N / 4)
#define SP_B (SP_N / 2 + 1)
#define IR_B 128                   /* cabinet IR (1.6.0): partition = block, FFT of twice that */
#define IR_F (2 * IR_B)
#define IR_P 32                    /* up to 32 partitions: 4096 samples, 85 ms */
typedef struct { float re[IR_P][IR_F], im[IR_P][IR_F]; int np, serial; } IrSlot;

enum { BQ_LP, BQ_HP, BQ_PEAK, BQ_LSHELF, BQ_HSHELF };
typedef struct { float b0, b1, b2, a1, a2, z1[2], z2[2]; float key[4]; int on; } Biquad;

/* delay line with its own length; all reverb lines share one write counter */
typedef struct { float *buf; unsigned mask; int len; } Line;

/* section crossfade: `cur` is the key now running (type, or type*8 + mode / cab), pos 0..1 its fade */
typedef struct { int cur; float pos; } XF;
/* delay / reverb: crossfade for type changes, plus an input gate for spillover when switched off */
typedef struct { XF xf; float pin, tg; int quiet, tail_n, kill; } Spill;
/* 1.4.0 neural amp: a model loaded by the app from libnamx (NAM / AIDA-X), called through a function pointer */
typedef void (*NxFn)(void *h, const float *in, float *out, int n);
typedef struct { NxFn fn; void *h; float norm; int serial; } NxSlot;

/* granular pitch shifter (two crossfaded heads), mono */
typedef struct { float buf[PSSIZE]; unsigned w; float d; } Pitch;

#define NTANK 8
typedef struct {
    Line pre, in[4], bloom[4], tank[NTANK];
    unsigned w;
    float bw, lp[2], hp[2], lastL, lastR, precur, shim_hp, shim_lp;
    float tank_pk; int tank_clip;
    float tcomp;                   /* smoothed input gain into the tank (longer decay -> less in) */
    double lph;
    float size;
    int type;
    int taps[14];
    Pitch ps;
} Reverb;
/* 1.8.0: delay and reverb each have two instances, so a new type can start while the old one's tail rings out */
typedef struct {
    float *dl, *dr;
    unsigned dw;
    float dcur[2];                  /* current delay (samples), glides toward the target: tape-like, no clicks */
    double mph, flut, wow;          /* delay modulation LFO, tape flutter and wow */
    float mdepth;
    float dry_s, wet_s;
    float tone_z[2];
    float rc;                       /* reverse: phase in the window */
    float rc2, rT1, rT2;            /* 1.8.1: second head's phase; each head keeps its window length until it starts again */
    Line dif[2][3];
    unsigned difw;
    Pitch dps[2];
    int dly_prev;
    Biquad lp, hp;
} Dly;
typedef struct { Reverb rv; float rdry_s, rwet_s; int rev_prev; } RevI;

typedef struct {
    int sr, block;
    float p[P_COUNT];
    float on_s;                     /* smoothed chain on/off (0 bypass .. 1 on) */
    float ps[P_COUNT]; int ps_init;
    float amp_lvl_prev, amp_comp_prev, cmp_mk_prev;   /* 1.8.1: gains glide sample by sample inside a block */  /* 1.8.1: the app's settings, smoothed (about 20 ms), so no setting ever jumps */
    float in_s, out_s;              /* smoothed input / output gains */
    int cleared;
    float FRZ[MAXBLOCK], frz_s;     /* smoothed freeze, per sample */
    /* routing */
    float pdry_s, bal_a_s, bal_b_s, spread_s, width_s;
    float AL[MAXBLOCK], AR[MAXBLOCK], BL[MAXBLOCK], BR[MAXBLOCK];
    /* compressor */
    float cmp_env, cmp_gr, cmp_rms, cmp_swell_g, cmp_mix_s, cmp_gr_show;
    int cmp_armed, cmp_below, cmp_prev;
    /* amp */
    Biquad amp_pre, amp_bass, amp_mid, amp_treb, cab[4];
    float amp_hp[2], amp_lp1[2], amp_hp2[2], amp_dc[2], amp_hold[2];
    int amp_cnt;
    /* mod */
    float *cl, *cr;
    unsigned cw;
    double mod_ph, mod_ph2;
    float ph_x[2][6], ph_y[2][6], ph_fb[2], ph_a[2];
    float mod_mix_s, mod_depth_s, fl_fb[2], drift, drift_t;
    float ef_pk, ef_amt, ef_lvl, ef_s1[2], ef_s2[2], ef_g, ef_lf, ef_hpm, ef_mix_s;   /* FILTER block (1.9.0) */
    /* TAPE block (1.10.0) */
    float *tpl, *tpr; unsigned tpw;
    double tp_wph, tp_fph;
    float tp_drift, tp_drift_t, tp_drift_n, tp_dprev, tp_speed, tp_fl, tp_pk, tp_vu, tp_mix_s;
    float tp_dc_x[2], tp_dc_y[2], tp_dark[2], tp_denv, tp_ddepth, tp_drop; int tp_dleft;
    Biquad tp_bump, tp_lp; unsigned tp_rng; int tp_type_cur;
    float tp_wd_s, tp_fd_s; int tp_gate_n; float tp_gate;   /* depth glides; the gate after a chain order change */
    Pitch tp_ps[2]; float tp_pw, tp_spd_s;                            /* beta 3: Speed changes the pitch too */
    float ch_d[2][3], ch_inc[2][3];   /* chorus voice delays (samples) and their per-sample glide */
    int drift_cnt, mod_prev;
    /* glitch */
    float *gl, *gr;
    unsigned gw;
    int gcnt, gS, gev, gsub, gstart;
    float grp, genv;
    /* 1.5.0 glitch events */
    float gseg_len; int gseg_pos, gseg_base;          /* ratchets */
    int gpk_len, gpk_pos, gpk_mode, gpk_src, gpk_last, gpk_last_len;   /* packet loss */
    int gcr_hold, gcr_cnt, gcr_jit; float gcr_q, gcr_l, gcr_r;       /* S&H crush */
    float gcomb[2][COMB_N]; int gcd; float gcfb;      /* comb */
    int gsh_off, gsh_rev;                             /* shuffle */
    int gfill;                                        /* samples in the glitch buffer since it started */
    float gmo_pos[MOS_N], gmo_spd[MOS_N], gmo_pl[MOS_N], gmo_pr[MOS_N], gmo_gain;   /* mosaic */
    int gmo_base[MOS_N], gmo_len[MOS_N], gmo_n;
    float ggr_pos[GR_N], ggr_inc[GR_N], ggr_pl[GR_N], ggr_pr[GR_N], ggr_drift, ggr_gain;   /* grain scatter */
    int ggr_len[GR_N], ggr_age[GR_N], ggr_base[GR_N], ggr_next, ggr_n;
    int gbf_old, gbf_new, gbf_t, gbf_hold; float gbf_env;                   /* bit-flip */
    /* spectral freeze / blur (1.5.0 phase C): one complex FFT carries left (real) and right (imaginary) */
    float sp_re[SP_N], sp_im[SP_N], sp_win[SP_N], sp_cos[SP_N / 2], sp_sin[SP_N / 2];
    short sp_brv[SP_N]; int sp_ready;
    float sp_ml[SP_B], sp_mr[SP_B], sp_pl[SP_B], sp_pr[SP_B];
    float sp_ola[2][2 * SP_N]; int sp_op, sp_hc; float sp_jit, sp_tsm, sp_gain; int sp_fsm;
    float sp_al[SP_B], sp_ar[SP_B];   /* freeze: each bin's real frequency, as phase per hop */
    int sp_nf, sp_t, sp_first; float sp_nl[SP_B], sp_nr[SP_B];        /* frames so far, samples since the first (the live sound fades out as they fill in) */
    float gen_f, gen_s; int gcool, gpend, gpend_ev;   /* attack trigger */
    unsigned rnd;
    /* delay: two instances (1.8.0), D = the one the code below works on */
    Dly dx[2]; Dly *D; int dly_a;
    /* switching: each section fades out, changes over while silent, fades back in (S-curve).
     * Delay and reverb switched off only close their input: echoes and tail ring out (spillover). */
    XF xf_cmp, xf_amp, xf_mod, xf_route, xf_eq, xf_flt, xf_tape;
    Biquad eq[6];                          /* 1.7.0: low cut, low shelf, two peaks, high shelf, high cut */
    int ord_cur; float ord_pos;            /* 1.7.0: chain order now playing, and its fade */
    int ord_prev;                          /* 1.10.1: the order before it (for the fade back in) */
    Spill sp_dly[2], sp_rev[2];
    float XG[MAXBLOCK], XI[MAXBLOCK], TL[MAXBLOCK], TR[MAXBLOCK];
    /* reverb: two instances (1.8.0), RI = the one the code below works on */
    RevI rx[2]; RevI *RI; int rev_a;
    /* input ring (written by the capture thread) */
    float *rb;
    volatile unsigned long long wpos;
    double rpos, ratio, fill_avg, integ;
    int priming, target;
    /* buffers */
    float L[MAXBLOCK], R[MAXBLOCK], DL[MAXBLOCK], DR[MAXBLOCK], ON[MAXBLOCK];
    short pcm[MAXBLOCK * 2];
    /* status */
    float in_pk[2], out_pk[2], load;
    int underruns, cap_xruns, rs_under, rs_over, blocks, nan_resets, glitch_count;
    pthread_mutex_t lock;
    /* threads */
    pthread_t pth, cth;
    volatile int run, cap_run, play_open, cap_open, rt_play, rt_cap, want_frames, opened_frames;
    volatile int cap_change, cap_period, cap_channels, play_buffer, play_period, cap_rate, cap_buffer, cap_opens;
    /* changing the USB input without clicks: fade the input out, switch, fade back in once the new one plays */
    char cap_pend[512];
    volatile int cap_req, cap_wait, cap_wait_opens;
    float cfade, cfade_t;
    /* capture format and rate chosen by the app from what the device supports (ALSA format codes) */
    volatile int cap_fmt_req, cap_rate_req, pend_fmt, pend_rate, cap_fmt_open;
    float cap_max[2];                       /* raw peak per channel since the device opened (0 = all zeros) */
    double rbase;                           /* capture rate / engine rate: the resampler also converts the rate */
    volatile double cap_frames, cap_reads;
    volatile float cap_raw_pk;
    void *ph, *ch;
    char play_devs[256], cap_devs[512], play_dev[96], cap_dev[96], err[160], cap_err[160];
    unsigned char cbytes[MAXBLOCK * 16];   /* raw capture period: up to 1024 frames x 2 ch x 4 bytes */
    /* PLAY page (1.3.0): the app sends gestures; the engine adds them to the stored settings (never to the preset) */
    float pu[P_COUNT];                      /* settings as sent by the app; p = pu + gestures, every block */
    volatile float perf_x_t[NTARGET], perf_y_t;   /* gesture targets -1..1 (x per effect, y = filter) */
    float perf_x[NTARGET], perf_y;          /* smoothed, so steps from the app are never heard */
    /* the moves themselves run here (every block), not in the app: the app's loop is too slow and uneven on
     * the console (it also draws the screen), and its steps were heard as a click at the end of a move */
    volatile float pw_want[4];              /* up, down, left, right: 0..1 */
    volatile int pw_direct[4], pw_target, pw_on;  /* direct = pedal / joystick position (follow, 15 ms) */
    float pw_amt[4];
    float pw_rise, pw_fall;
    float pf_ic1[2][2], pf_ic2[2][2];       /* performance filter state: [0] low-pass, [1] high-pass, per channel */
    int pf_on;
    float pf_mix;                           /* 0 = filter out of the path .. 1 = in: crossfade, so going in or out never clicks */
    /* scope: the last SCOPE frames of the output */
    float scope[SCOPE * 2];
    volatile unsigned scope_w;
    /* tuner: input (after gain and channels), low-passed and decimated by 4 */
    volatile int tun_on, tun_mute;
    /* neural amp (1.4.0): `pend` is set by the app (under nx_lock); the audio thread takes it as `act` when
     * the AMP section changes over to that model's serial (key), so a model change is a 10 ms crossfade */
    NxSlot nx_act, nx_pend;
    pthread_mutex_t nx_lock;
    /* cabinet IR (1.6.0): two slots; the app writes the one the audio thread is not using (under ir_lock).
     * Left and right go through one complex FFT (left real, right imaginary): the IR is real, so one product does both */
    IrSlot ir[2]; int ir_use, ir_run; pthread_mutex_t ir_lock;
    float ir_xr[IR_P][IR_F], ir_xi[IR_P][IR_F];       /* spectra of the last IR_P input blocks */
    float ir_inl[IR_F], ir_inr[IR_F], ir_outl[IR_B], ir_outr[IR_B];
    float ir_fr[IR_F], ir_fi[IR_F], ir_cos[IR_F / 2], ir_sin[IR_F / 2]; short ir_rev[IR_F];
    int ir_pos, ir_head, ir_ready;
    float nx_in[MAXBLOCK], nx_out[MAXBLOCK], nx_load;
    int nx_bad;
    float tun_buf[TUNE_N];
    volatile unsigned tun_w;
    Biquad tun_lp[2];
    int tun_ph;
    float tun_pk, mute_s;
} Eng;

static float clampf(float v, float lo, float hi) { return v < lo ? lo : v > hi ? hi : v; }

static inline float softclip(float x, float knee) {
    float ax = fabsf(x);
    if (ax <= knee) return x;
    float r = 1.0f - knee;
    return copysignf(knee + r * tanhf((ax - knee) / r), x);
}

/* 4-point Hermite (Catmull-Rom) interpolation */
static inline float herm(float y0, float y1, float y2, float y3, float t) {
    float c1 = 0.5f * (y2 - y0);
    float c2 = y0 - 2.5f * y1 + 2.0f * y2 - 0.5f * y3;
    float c3 = 0.5f * (y3 - y0) + 1.5f * (y1 - y2);
    return ((c3 * t + c2) * t + c1) * t + y1;
}
/* fractional read d samples behind write position w on a power-of-two buffer */
static inline float rd_herm(const float *b, unsigned mask, unsigned w, float d) {
    float rp = (float)w - d;
    int i0 = (int)floorf(rp);
    float f = rp - i0;
    return herm(b[(i0 - 1) & mask], b[i0 & mask], b[(i0 + 1) & mask], b[(i0 + 2) & mask], f);
}

/* one-pole low-pass coefficient for a cutoff (y += c * (x - y)) */
static inline float op_coef(float fc, float sr) { return 1.0f - expf(-6.2831853f * fc / sr); }

static inline unsigned xrand(unsigned *s) { unsigned x = *s; x ^= x << 13; x ^= x >> 17; x ^= x << 5; return *s = x; }
static inline float rnd01(unsigned *s) { return (xrand(s) >> 8) * (1.0f / 16777216.0f); }

/* ---------------------------------------------------------------- biquads (RBJ cookbook) */
static void bq_design(Biquad *b, int type, float fc, float q, float db, float sr) {
    if (b->key[0] == type && b->key[1] == fc && b->key[2] == q && b->key[3] == db) return;
    b->key[0] = (float)type; b->key[1] = fc; b->key[2] = q; b->key[3] = db;
    fc = clampf(fc, 10.0f, sr * 0.45f);
    float w0 = 2.0f * PI_F * fc / sr, c = cosf(w0), s = sinf(w0), al = s / (2 * q);
    float A = powf(10.0f, db / 40.0f), b0, b1, b2, a0, a1, a2;
    switch (type) {
    case BQ_HP: b0 = (1 + c) / 2; b1 = -(1 + c); b2 = b0; a0 = 1 + al; a1 = -2 * c; a2 = 1 - al; break;
    case BQ_PEAK: b0 = 1 + al * A; b1 = -2 * c; b2 = 1 - al * A; a0 = 1 + al / A; a1 = -2 * c; a2 = 1 - al / A; break;
    case BQ_LSHELF: {
        float sq = 2 * sqrtf(A) * al;
        b0 = A * ((A + 1) - (A - 1) * c + sq); b1 = 2 * A * ((A - 1) - (A + 1) * c); b2 = A * ((A + 1) - (A - 1) * c - sq);
        a0 = (A + 1) + (A - 1) * c + sq; a1 = -2 * ((A - 1) + (A + 1) * c); a2 = (A + 1) + (A - 1) * c - sq; break; }
    case BQ_HSHELF: {
        float sq = 2 * sqrtf(A) * al;
        b0 = A * ((A + 1) + (A - 1) * c + sq); b1 = -2 * A * ((A - 1) + (A + 1) * c); b2 = A * ((A + 1) + (A - 1) * c - sq);
        a0 = (A + 1) - (A - 1) * c + sq; a1 = 2 * ((A - 1) - (A + 1) * c); a2 = (A + 1) - (A - 1) * c - sq; break; }
    default: b0 = (1 - c) / 2; b1 = 1 - c; b2 = b0; a0 = 1 + al; a1 = -2 * c; a2 = 1 - al; break;
    }
    b->b0 = b0 / a0; b->b1 = b1 / a0; b->b2 = b2 / a0; b->a1 = a1 / a0; b->a2 = a2 / a0;
}
static inline float bq_run(Biquad *b, int c, float x) {
    float y = b->b0 * x + b->z1[c];
    b->z1[c] = b->b1 * x - b->a1 * y + b->z2[c];
    b->z2[c] = b->b2 * x - b->a2 * y;
    return y;
}
static void bq_reset(Biquad *b) { memset(b->z1, 0, sizeof(b->z1)); memset(b->z2, 0, sizeof(b->z2)); }

/* ---------------------------------------------------------------- lines and pitch shifter */
static void line_alloc(Line *l, int maxlen) {
    unsigned cap = 64;
    while (cap < (unsigned)maxlen + 64) cap <<= 1;
    l->buf = (float *)calloc(cap, sizeof(float));
    l->mask = cap - 1;
    l->len = maxlen;
}
static void line_clear(Line *l) { memset(l->buf, 0, (l->mask + 1) * sizeof(float)); }
static inline float line_rd(const Line *l, unsigned w, int d) { return l->buf[(w - (unsigned)d) & l->mask]; }
static inline void line_wr(Line *l, unsigned w, float x) { l->buf[w & l->mask] = x; }

/* allpass on a line: v = delayed, u = x + g v written, y = v - g u */
static inline float ap(Line *l, unsigned w, float x, float g) {
    float v = line_rd(l, w, l->len);
    float u = x + g * v;
    line_wr(l, w, u);
    return v - g * u;
}
/* modulated allpass: fractional (linear) read */
static inline float ap_mod(Line *l, unsigned w, float x, float g, float d) {
    int i = (int)d;
    float f = d - i;
    float a = line_rd(l, w, i), b = line_rd(l, w, i + 1);
    float v = a + (b - a) * f;
    float u = x + g * v;
    line_wr(l, w, u);
    return v - g * u;
}

/* Pitch shift by `ratio` (2 = octave up): two read heads sweep a window, crossfaded so the jumps are silent. */
static inline float ps_run(Pitch *s, float x, float ratio, float win) {
    s->buf[s->w & PSMASK] = x;
    s->d -= ratio - 1.0f;
    if (s->d < 0) s->d += win;
    if (s->d >= win) s->d -= win;
    float d2 = s->d + 0.5f * win;
    if (d2 >= win) d2 -= win;
    float y1, y2;
    { float rp = (float)((s->w & PSMASK) + PSSIZE) - s->d - 1.0f; int i = (int)floorf(rp); float f = rp - i;
      float a = s->buf[i & PSMASK], b = s->buf[(i + 1) & PSMASK]; y1 = a + (b - a) * f; }
    { float rp = (float)((s->w & PSMASK) + PSSIZE) - d2 - 1.0f; int i = (int)floorf(rp); float f = rp - i;
      float a = s->buf[i & PSMASK], b = s->buf[(i + 1) & PSMASK]; y2 = a + (b - a) * f; }
    float ph = s->d / win, g = 4.0f * ph * (1.0f - ph);   /* ~sin(pi ph), squared: smooth crossfade */
    g *= g;
    s->w++;
    return y1 * g + y2 * (1.0f - g);
}

/* ---------------------------------------------------------------- compressor / swell */
static void comp_block(Eng *g, float *L, float *R, int n, int type) {
    const float *p = g->p;
    float sr = (float)g->sr;
    if (type == CMP_OFF) { g->cmp_prev = 0; g->cmp_gr_show *= 0.8f; return; }
    /* 1.8.1: the detector keeps its state when the type changes (and runs while the compressor is off, see
     * comp_follow), so a compressor that comes in is already at the right gain: no jump. Swell starts fresh. */
    if (g->cmp_prev != type && (type == CMP_SWELL || g->cmp_prev == CMP_SWELL)) {
        g->cmp_gr = 0; g->cmp_env = 0; g->cmp_rms = 0; g->cmp_swell_g = 1; g->cmp_armed = 0; g->cmp_below = 0;
    }
    g->cmp_prev = type;
    float thr = p[P_CMP_THR], ratio = clampf(p[P_CMP_RATIO], 1.0f, 30.0f);
    float atk_t = clampf(p[P_CMP_ATK], 0.0001f, 0.5f), rel_t = clampf(p[P_CMP_REL], 0.01f, 4.0f);
    float makeup = powf(10.0f, clampf(p[P_CMP_MAKEUP], 0, 30) / 20.0f);
    float mk0 = g->cmp_mk_prev > 0 ? g->cmp_mk_prev : makeup, mkd = n > 0 ? (makeup - mk0) / n : 0;
    g->cmp_mk_prev = makeup;
    float mix_t = clampf(p[P_CMP_MIX], 0, 1);
    float knee = 6.0f;
    if (type == CMP_OPTO) knee = 12.0f;
    if (type == CMP_LIMIT) { ratio = 100.0f; knee = 1.0f; atk_t = fminf(atk_t, 0.002f); }
    float atk = 1.0f - expf(-1.0f / (atk_t * sr)), rel = 1.0f - expf(-1.0f / (rel_t * sr));
    float rms_c = op_coef(1.0f / 0.012f, sr);
    float ramp = 1.0f - expf(-1.0f / (0.02f * sr));
    float slope = 1.0f / ratio - 1.0f;
    float env = g->cmp_env, gr = g->cmp_gr, rms = g->cmp_rms, mix = g->cmp_mix_s, sg = g->cmp_swell_g;
    float most = 0;
    if (type == CMP_SWELL) {
        /* volume swell (slow gear): a new note above the threshold starts a fade-in over the swell time;
         * when the signal stays below threshold - 6 dB for the reset time the volume goes down, ready for the next one */
        float swell = clampf(p[P_CMP_SWELL], 0.02f, 6.0f);
        float up = 1.0f / (swell * sr);
        float ea = op_coef(1.0f / 0.001f, sr), er = op_coef(1.0f / 0.08f, sr);
        float thr_lin = powf(10.0f, thr / 20.0f), low_lin = thr_lin * 0.5f;
        int reset = (int)(rel_t * sr);
        float down = 1.0f - expf(-1.0f / (0.03f * sr));
        int armed = g->cmp_armed, below = g->cmp_below;
        for (int i = 0; i < n; i++) {
            mix += (mix_t - mix) * ramp;
            float lv = fmaxf(fabsf(L[i]), fabsf(R[i]));
            env += (lv > env ? ea : er) * (lv - env);
            if (env < low_lin) { if (below < reset) below++; else armed = 1; } else below = 0;
            if (armed) {
                if (env > thr_lin) { armed = 0; gr = 0; }                /* gr = ramp position 0..1 */
                else sg += (0.0f - sg) * down;
            }
            if (!armed && gr < 1.0f) { gr += up; if (gr > 1.0f) gr = 1.0f; sg = gr * gr; }
            float gn = sg * (mk0 + mkd * (i + 1));
            L[i] = L[i] + (L[i] * gn - L[i]) * mix;
            R[i] = R[i] + (R[i] * gn - R[i]) * mix;
        }
        g->cmp_armed = armed; g->cmp_below = below;
        g->cmp_env = env; g->cmp_gr = gr; g->cmp_mix_s = mix; g->cmp_swell_g = sg;
        g->cmp_gr_show = sg > 1e-4f ? 20.0f * log10f(sg) : -60.0f;
        return;
    }
    for (int i = 0; i < n; i++) {
        mix += (mix_t - mix) * ramp;
        float lv = fmaxf(fabsf(L[i]), fabsf(R[i]));
        float det;
        if (type == CMP_OPTO) { rms += rms_c * (lv * lv - rms); det = sqrtf(rms) * 1.41f; }
        else det = lv;
        float db = 20.0f * log10f(det + 1e-9f);
        float over = db - thr, t;
        if (over <= -knee * 0.5f) t = 0;
        else if (over < knee * 0.5f) { float k = over + knee * 0.5f; t = slope * k * k / (2 * knee); }
        else t = slope * over;
        if (t < gr) gr += (t - gr) * atk;
        else {
            float r = rel;
            if (type == CMP_OPTO) r = rel / (1.0f + 0.25f * -gr);     /* opto: the deeper it went, the slower it lets go */
            gr += (t - gr) * r;
        }
        if (gr < most) most = gr;
        float gn = powf(10.0f, gr * 0.05f) * (mk0 + mkd * (i + 1));
        L[i] = L[i] + (L[i] * gn - L[i]) * mix;
        R[i] = R[i] + (R[i] * gn - R[i]) * mix;
    }
    g->cmp_env = env; g->cmp_gr = gr; g->cmp_rms = rms; g->cmp_mix_s = mix;
    g->cmp_gr_show = fminf(most, g->cmp_gr_show * 0.85f);
}

/* 1.8.1: while the compressor is off, its detector follows the sound (for the type it is set to), output untouched */
static void comp_follow(Eng *g, const float *L, const float *R, int n) {
    const float *p = g->p;
    int type = (int)p[P_CMP_TYPE];
    if (type == CMP_OFF || type == CMP_SWELL) type = CMP_STUDIO;
    float sr = (float)g->sr, thr = p[P_CMP_THR], ratio = clampf(p[P_CMP_RATIO], 1.0f, 30.0f);
    float atk_t = clampf(p[P_CMP_ATK], 0.0001f, 0.5f), rel_t = clampf(p[P_CMP_REL], 0.01f, 4.0f), knee = 6.0f;
    if (type == CMP_OPTO) knee = 12.0f;
    if (type == CMP_LIMIT) { ratio = 100.0f; knee = 1.0f; atk_t = fminf(atk_t, 0.002f); }
    float atk = 1.0f - expf(-1.0f / (atk_t * sr)), rel = 1.0f - expf(-1.0f / (rel_t * sr));
    float rms_c = op_coef(1.0f / 0.012f, sr), slope = 1.0f / ratio - 1.0f;
    float gr = g->cmp_gr, rms = g->cmp_rms;
    for (int i = 0; i < n; i += 4) {                     /* every 4th sample is plenty for a level follower */
        float lv = fmaxf(fabsf(L[i]), fabsf(R[i])), det;
        if (type == CMP_OPTO) { rms += 4.0f * rms_c * (lv * lv - rms); det = sqrtf(fmaxf(rms, 0)) * 1.41f; } else det = lv;
        float over = 20.0f * log10f(det + 1e-9f) - thr, t;
        if (over <= -knee * 0.5f) t = 0;
        else if (over < knee * 0.5f) { float k = over + knee * 0.5f; t = slope * k * k / (2 * knee); }
        else t = slope * over;
        float c = t < gr ? atk : rel;
        gr += (t - gr) * fminf(1.0f, 4.0f * c);
    }
    g->cmp_gr = gr; g->cmp_rms = rms;
}

/* ---------------------------------------------------------------- amp + cabinet */
static const float CAB_TAB[5][4][4] = {     /* type, fc, q, dB for the 4 cabinet filters */
    {{0}},
    {{BQ_HP, 90, 0.7f, 0}, {BQ_PEAK, 2200, 1.0f, 3}, {BQ_LP, 5200, 0.9f, 0}, {BQ_LP, 7500, 0.6f, 0}},
    {{BQ_HP, 80, 0.7f, 0}, {BQ_PEAK, 120, 1.2f, 2.5f}, {BQ_PEAK, 2500, 1.0f, 2}, {BQ_LP, 5500, 0.8f, 0}},
    {{BQ_HP, 70, 0.7f, 0}, {BQ_PEAK, 110, 1.3f, 4}, {BQ_PEAK, 400, 1.0f, -3}, {BQ_LP, 4500, 0.9f, 0}},
    {{BQ_HP, 400, 0.7f, 0}, {BQ_PEAK, 1500, 0.8f, 4}, {BQ_LP, 3000, 0.9f, 0}, {BQ_LP, 3500, 0.7f, 0}},
};

static double cpu_now(void);

/* Neural amp: mono (L+R)/2 x input gain -> model -> loudness normalisation -> tone stack -> cabinet -> level,
 * the same on both sides. No model (none chosen, not found, too heavy): the dry mono signal goes through. */
static void neural_block(Eng *g, float *L, float *R, int n, int cab, int serial) {
    const float *p = g->p;
    if (g->nx_act.serial != serial && pthread_mutex_trylock(&g->nx_lock) == 0) {
        if (g->nx_pend.serial == serial && serial) g->nx_act = g->nx_pend;
        else if (!serial) memset(&g->nx_act, 0, sizeof(g->nx_act));
        pthread_mutex_unlock(&g->nx_lock);
        g->nx_bad = 0;
    }
    float gin = powf(10.0f, (clampf(p[P_AMP_GAIN], 0, 1) - 0.5f) * 36.0f / 20.0f);   /* -18 .. +18 dB, 50% = 0 dB */
    for (int i = 0; i < n; i++) g->nx_in[i] = 0.5f * (L[i] + R[i]) * gin;
    float norm = 1.0f;
    if (g->nx_act.fn && g->nx_act.serial == serial && serial && !g->nx_bad) {
        double t0 = cpu_now();
        g->nx_act.fn(g->nx_act.h, g->nx_in, g->nx_out, n);
        double dt = cpu_now() - t0;
        g->nx_load += ((float)(dt * g->sr / n) - g->nx_load) * 0.05f;
        norm = g->nx_act.norm;
        float chk = 0;
        for (int i = 0; i < n; i++) chk += g->nx_out[i];
        if (!isfinite(chk)) { g->nx_bad = 1; g->nan_resets++; memcpy(g->nx_out, g->nx_in, n * 4); norm = 1.0f; }
    } else {
        memcpy(g->nx_out, g->nx_in, n * 4);
        g->nx_load = 0;
    }
    float sr = (float)g->sr, lvl = p[P_AMP_LEVEL];
    bq_design(&g->amp_bass, BQ_LSHELF, 150, 0.7f, (clampf(p[P_AMP_BASS], 0, 1) - 0.5f) * 24, sr);
    bq_design(&g->amp_mid, BQ_PEAK, 750, 0.7f, (clampf(p[P_AMP_MID], 0, 1) - 0.5f) * 24, sr);
    bq_design(&g->amp_treb, BQ_HSHELF, 3200, 0.7f, (clampf(p[P_AMP_TREBLE], 0, 1) - 0.5f) * 24, sr);
    if (cab) for (int k = 0; k < 4; k++) bq_design(&g->cab[k], (int)CAB_TAB[cab][k][0], CAB_TAB[cab][k][1], CAB_TAB[cab][k][2], CAB_TAB[cab][k][3], sr);
    float lv0 = g->amp_lvl_prev > 0 ? g->amp_lvl_prev : lvl, lvd = (lvl - lv0) / n;
    g->amp_lvl_prev = lvl;
    for (int i = 0; i < n; i++) {
        float y = g->nx_out[i] * norm;
        y = bq_run(&g->amp_bass, 0, y);
        y = bq_run(&g->amp_mid, 0, y);
        y = bq_run(&g->amp_treb, 0, y);
        if (cab) for (int k = 0; k < 4; k++) y = bq_run(&g->cab[k], 0, y);
        L[i] = R[i] = y * (lv0 + lvd * (i + 1));
    }
}

static void amp_block(Eng *g, float *L, float *R, int n, int type, int cab) {
    const float *p = g->p;
    if (type == AMP_OFF) return;
    float sr = (float)g->sr;
    float amt = clampf(p[P_AMP_GAIN], 0, 1), lvl = p[P_AMP_LEVEL];
    bq_design(&g->amp_bass, BQ_LSHELF, 150, 0.7f, (clampf(p[P_AMP_BASS], 0, 1) - 0.5f) * 24, sr);
    bq_design(&g->amp_mid, BQ_PEAK, 750, 0.7f, (clampf(p[P_AMP_MID], 0, 1) - 0.5f) * 24, sr);
    bq_design(&g->amp_treb, BQ_HSHELF, 3200, 0.7f, (clampf(p[P_AMP_TREBLE], 0, 1) - 0.5f) * 24, sr);
    float pre_db = type == AMP_CRUNCH ? 3.0f : type == AMP_LEAD ? 6.0f : 0.0f;
    bq_design(&g->amp_pre, BQ_PEAK, type == AMP_LEAD ? 900.0f : 1200.0f, 0.8f, pre_db, sr);
    if (cab) for (int k = 0; k < 4; k++) bq_design(&g->cab[k], (int)CAB_TAB[cab][k][0], CAB_TAB[cab][k][1], CAB_TAB[cab][k][2], CAB_TAB[cab][k][3], sr);
    float *ch[2] = {L, R};
    if (type == AMP_LOFI) {
        float q = powf(2.0f, 15.0f - amt * 11.0f);              /* 16 bit down to 5 bit */
        int hold = 1 + (int)(amt * amt * 15.0f);
        int cnt = g->amp_cnt;
        for (int i = 0; i < n; i++) {
            if (cnt == 0) { g->amp_hold[0] = roundf(L[i] * q) / q; g->amp_hold[1] = roundf(R[i] * q) / q; }
            L[i] = g->amp_hold[0]; R[i] = g->amp_hold[1];
            if (++cnt >= hold) cnt = 0;
        }
        g->amp_cnt = cnt;
    }
    float gain, comp, bias;
    switch (type) {
    case AMP_CLEAN: gain = 1.0f + 7.0f * amt * amt; bias = 0.05f; break;
    case AMP_CRUNCH: gain = 1.0f + 40.0f * amt * amt; bias = 0.15f; break;
    case AMP_LEAD: gain = 2.0f + 150.0f * amt * amt; bias = 0.2f; break;
    case AMP_FUZZ: gain = 1.0f + 80.0f * amt * amt; bias = 0; break;
    default: gain = 1.0f; bias = 0; break;
    }
    /* loudness stays about level as the gain goes up (for a -10 dB signal) */
    comp = type == AMP_FUZZ ? 0.3f / fminf(1.0f, gain * 0.3f) : 0.3f / tanhf(gain * 0.3f);
    if (type == AMP_CRUNCH) comp *= 0.8f;
    if (type == AMP_LEAD) comp *= 0.6f;
    float hpc = op_coef(type == AMP_CLEAN ? 30.0f : type == AMP_CRUNCH ? 70.0f : type == AMP_LEAD ? 100.0f : 150.0f, sr);
    float lp1c = op_coef(type == AMP_LEAD ? 5500.0f : 6500.0f, sr), hp2c = op_coef(200.0f, sr), dcc = op_coef(8.0f, sr);
    float tb = tanhf(bias);
    /* level and loudness compensation glide sample by sample (1.8.1) */
    float lv0 = g->amp_lvl_prev > 0 ? g->amp_lvl_prev : lvl, cp0 = g->amp_comp_prev > 0 ? g->amp_comp_prev : comp;
    float lvd = (lvl - lv0) / n, cpd = (comp - cp0) / n;
    g->amp_lvl_prev = lvl; g->amp_comp_prev = comp;
    for (int c = 0; c < 2; c++) {
        float *x = ch[c], hp = g->amp_hp[c], lp1 = g->amp_lp1[c], hp2 = g->amp_hp2[c], dc = g->amp_dc[c];
        for (int i = 0; i < n; i++) {
            float v = x[i], y;
            if (type != AMP_LOFI) {
                hp += hpc * (v - hp);
                v -= hp;
                if (pre_db > 0) v = bq_run(&g->amp_pre, c, v);
                if (type == AMP_FUZZ) {
                    float u = v * gain;
                    y = clampf(u, -1.0f, 1.0f);
                    y = 0.85f * y + 0.15f * tanhf(u * 0.5f);
                } else {
                    y = tanhf(v * gain + bias) - tb;                    /* asymmetric: warmer, even harmonics */
                    if (type == AMP_CRUNCH) { lp1 += lp1c * (y - lp1); y = tanhf(1.8f * lp1); }
                    else if (type == AMP_LEAD) {
                        hp2 += hp2c * (y - hp2); y -= hp2;
                        lp1 += lp1c * (y - lp1); y = tanhf(3.0f * lp1 + 0.1f) - 0.0997f;
                    }
                }
                dc += dcc * (y - dc);
                y = (y - dc) * (cp0 + cpd * (i + 1));
            } else y = v;
            y = bq_run(&g->amp_bass, c, y);
            y = bq_run(&g->amp_mid, c, y);
            y = bq_run(&g->amp_treb, c, y);
            if (cab) for (int k = 0; k < 4; k++) y = bq_run(&g->cab[k], c, y);
            x[i] = y * (lv0 + lvd * (i + 1));
        }
        g->amp_hp[c] = hp; g->amp_lp1[c] = lp1; g->amp_hp2[c] = hp2; g->amp_dc[c] = dc;
    }
}

/* ---------------------------------------------------------------- modulation */
static inline float shaped(float s, float shape) {      /* sine -> square */
    if (shape < 0.01f) return s;
    float k = 1.0f + shape * 12.0f;
    return tanhf(k * s) / tanhf(k);
}

static void glitch_block(Eng *g, float *L, float *R, int n);

/* ---------------------------------------------------------------- envelope filter (1.9.0)
 * Louder playing opens the filter, quieter playing closes it; under the threshold it stays closed.
 * A gentle state-variable filter (low resonance on purpose: it should breathe, not quack like a wah).
 * Threshold (dB), Attack and Release (how fast it opens and closes), Closed at (Hz), Range (Depth: how far it
 * opens, up to 7 octaves), Resonance (Color), Mode: low-pass (opens upwards) or high-pass (opens downwards). */
static void envf_block(Eng *g, float *L, float *R, int n, int filter) {
    const float *p = g->p;
    float sr = (float)g->sr;
    float thr = clampf(p[P_EF_THR], -80.0f, 0.0f);
    float atk = 1.0f - expf(-1.0f / (clampf(p[P_EF_ATK], 0.002f, 2.0f) * sr));
    float rel = 1.0f - expf(-1.0f / (clampf(p[P_EF_REL], 0.02f, 8.0f) * sr));
    float floor_hz = clampf(p[P_EF_FLOOR], 30.0f, 12000.0f);
    float oct = 7.0f * clampf(p[P_EF_RANGE], 0, 1);
    float res = clampf(p[P_EF_RES], 0, 1);
    float q = 0.55f + 1.25f * res * sqrtf(res);                  /* Q 0.55 .. 1.8: no wah */
    int hp = (int)p[P_EF_MODE] == 1;
    float atk8 = 1.0f - powf(1.0f - atk, 8.0f), rel8 = 1.0f - powf(1.0f - rel, 8.0f), lfl = log2f(floor_hz);
    float hpm = g->ef_hpm, lf = g->ef_lf;                        /* mode blend and log2 cutoff, both glide */
    float lf_c = 1.0f - expf(-8.0f / (0.025f * sr));             /* cutoff glide 25 ms (per 8-sample step) */
    float mix_t = clampf(p[P_EF_MIX], 0, 1), mix = g->ef_mix_s;
    float ramp = 1.0f - expf(-1.0f / (0.02f * sr));
    float pk_rel = 1.0f - expf(-1.0f / (0.06f * sr));            /* level detector: instant up, 60 ms down */
    float pk = g->ef_pk, amt = g->ef_amt;
    float s1l = g->ef_s1[0], s2l = g->ef_s2[0], s1r = g->ef_s1[1], s2r = g->ef_s2[1];
    float gg = g->ef_g, k = 1.0f / q;
    if (lf <= 0) { lf = log2f(floor_hz); hpm = (float)hp; mix = mix_t; }
    if (gg <= 0) gg = tanf(PI_F * exp2f(lf) / sr);
    if (!filter) {                       /* FILTER off: only follow the level, so it comes in at the right place */
        for (int i = 0; i < n; i++) {
            float a = fmaxf(fabsf(L[i]), fabsf(R[i]));
            pk = a > pk ? a : pk + (a - pk) * pk_rel;
            if ((i & 7) == 0) {
                float t = clampf((20.0f * log10f(pk + 1e-9f) - thr) / 24.0f, 0.0f, 1.0f);
                t = t * t * (3.0f - 2.0f * t);
                amt += (t - amt) * (t > amt ? atk8 : rel8);
                lf = clampf(lfl + (hp ? -amt * oct : amt * oct), 4.33f, log2f(0.45f * sr));
            }
        }
        g->ef_pk = pk; g->ef_amt = amt; g->ef_lf = lf; g->ef_hpm = (float)hp; g->ef_mix_s = mix_t;
        g->ef_g = tanf(PI_F * exp2f(lf) / sr); g->ef_lvl = 20.0f * log10f(pk + 1e-9f);
        memset(g->ef_s1, 0, sizeof(g->ef_s1)); memset(g->ef_s2, 0, sizeof(g->ef_s2));
        return;
    }
    for (int i = 0; i < n; i++) {
        float xl = L[i], xr = R[i];
        float a = fmaxf(fabsf(xl), fabsf(xr));
        pk = a > pk ? a : pk + (a - pk) * pk_rel;
        if ((i & 7) == 0) {                                      /* control rate: every 8 samples */
            float db = 20.0f * log10f(pk + 1e-9f);
            float t = clampf((db - thr) / 24.0f, 0.0f, 1.0f);    /* fully open 24 dB over the threshold */
            t = t * t * (3.0f - 2.0f * t);                       /* soft start and end */
            amt += (t - amt) * (t > amt ? atk8 : rel8);
            float lt = lfl + (hp ? -amt * oct : amt * oct);
            lt = clampf(lt, 4.33f, log2f(0.45f * sr));           /* 20 Hz .. 0.45 sr */
            lf += (lt - lf) * lf_c;
            gg = tanf(PI_F * exp2f(lf) / sr);
        }
        mix += (mix_t - mix) * ramp;
        hpm += ((float)hp - hpm) * ramp;
        float a1 = 1.0f / (1.0f + gg * (gg + k)), a2 = gg * a1, a3 = gg * a2;
        /* TPT state-variable filter, left and right */
        float v3 = xl - s2l, v1 = a1 * s1l + a2 * v3, v2 = s2l + a2 * s1l + a3 * v3;
        s1l = 2 * v1 - s1l; s2l = 2 * v2 - s2l;
        float yl = v2 + (xl - k * v1 - 2 * v2) * hpm;           /* low-pass .. high-pass */
        v3 = xr - s2r; v1 = a1 * s1r + a2 * v3; v2 = s2r + a2 * s1r + a3 * v3;
        s1r = 2 * v1 - s1r; s2r = 2 * v2 - s2r;
        float yr = v2 + (xr - k * v1 - 2 * v2) * hpm;
        L[i] = xl + (yl - xl) * mix;
        R[i] = xr + (yr - xr) * mix;
    }
    g->ef_pk = pk; g->ef_amt = amt; g->ef_g = gg; g->ef_lf = lf; g->ef_hpm = hpm; g->ef_lvl = 20.0f * log10f(pk + 1e-9f);
    g->ef_s1[0] = s1l; g->ef_s2[0] = s2l; g->ef_s1[1] = s1r; g->ef_s2[1] = s2r;
    g->ef_mix_s = mix;
}

/* ---------------------------------------------------------------- TAPE (1.10.0)
 * What a tape machine does to a sound, made to be played with as an effect too:
 *  - Drive: how hot it is recorded. Small sounds stay clean, loud ones round off and squeeze (tape saturation).
 *  - Wow (slow) and Flutter (fast): the speed of the tape moves, so the pitch moves. Up to about 1/2 semitone of wow.
 *    A random drift joins the wow, more on worn tape and with Age.
 *  - Head bump (a little lift in the lows) and the top end that goes with the speed and with Age.
 *  - Hiss (off at 0) and Dropouts: now and then the level dips and goes dull for a moment.
 * The tape is read 10 ms behind the input, so the wow can go both ways; Mix blends with the dry sound (no delay). */
typedef struct { float wow_hz, flut_hz, wow_ms, flut_ms, drift, hf, bump_hz, bump_db, hiss_db, drop_rate, asym; } TapeType;
static const TapeType TAPE_T[4] = {
    {0.45f, 7.5f, 7.0f, 0.25f, 0.15f, 1.0f, 0, 0, -120, 0, 0},                                  /* (off) */
    {0.45f, 7.5f, 4.0f, 0.20f, 0.15f, 18000.0f, 90.0f, 2.0f, -66.0f, 0.3f, 0.04f},           /* Studio: open reel */
    {0.70f, 9.0f, 7.0f, 0.35f, 0.35f, 11000.0f, 65.0f, 3.0f, -56.0f, 0.6f, 0.08f},           /* Cassette */
    {0.55f, 11.0f, 9.0f, 0.45f, 0.90f, 6500.0f, 55.0f, 3.5f, -50.0f, 1.0f, 0.14f},           /* Worn cassette */
};
#define TAPE_BASE_MS 10.0f

/* write only (TAPE off): the line keeps the last 85 ms, so switching on fades in on the right sound */
static void tape_follow(Eng *g, const float *L, const float *R, int n) {
    unsigned w = g->tpw;
    for (int i = 0; i < n; i++, w++) {
        g->tpl[w & (TSIZE - 1)] = L[i]; g->tpr[w & (TSIZE - 1)] = R[i];
        /* the shifter hears what the tape would play (10 ms behind), so it joins in without a jump */
        unsigned bw = (w - (unsigned)(TAPE_BASE_MS * 0.001f * g->sr)) & (TSIZE - 1);
        g->tp_ps[0].buf[g->tp_ps[0].w++ & PSMASK] = g->tpl[bw]; g->tp_ps[1].buf[g->tp_ps[1].w++ & PSMASK] = g->tpr[bw];
    }
    g->tpw = w & (TSIZE - 1);
    g->tp_mix_s = clampf(g->p[P_TP_MIX], 0, 1);
    g->tp_speed = 1.0f; g->tp_fl = 0; g->tp_vu = 0; g->tp_drop = 0;
    const TapeType *T = &TAPE_T[(int)g->p[P_TP_TYPE] < 1 || (int)g->p[P_TP_TYPE] > 3 ? 1 : (int)g->p[P_TP_TYPE]];
    float wow = clampf(g->p[P_TP_WOW], 0, 1), flt = clampf(g->p[P_TP_FLUT], 0, 1);
    g->tp_wd_s = T->wow_ms * 0.001f * g->sr * wow * sqrtf(wow);
    g->tp_fd_s = T->flut_ms * 0.001f * g->sr * flt * sqrtf(flt);
    g->tp_gate = 1; g->tp_gate_n = 0;
    g->tp_spd_s = clampf(g->p[P_TP_SPEED], 0.25f, 2.0f);
    g->tp_pw = fabsf(g->tp_spd_s - 1.0f) > 0.01f ? 1.0f : 0.0f;
}

static void tape_block(Eng *g, float *L, float *R, int n, int type) {
    const float *p = g->p;
    float sr = (float)g->sr;
    const TapeType *T = &TAPE_T[type < 1 || type > 3 ? 1 : type];
    float drive = clampf(p[P_TP_DRIVE], 0, 1), wow = clampf(p[P_TP_WOW], 0, 1), flt = clampf(p[P_TP_FLUT], 0, 1);
    float age = clampf(p[P_TP_AGE], 0, 1), hiss = clampf(p[P_TP_HISS], 0, 1), dropp = clampf(p[P_TP_DROP], 0, 1);
    float mix_t = clampf(p[P_TP_MIX], 0, 1), mix = g->tp_mix_s;
    float ramp = 1.0f - expf(-1.0f / (0.02f * sr));
    /* Speed: like playing the tape back faster or slower. The pitch follows (x2 = an octave up, x0.5 = an octave
     * down, x0.25 = two down), done with a two-head pitch shifter so it can go on for ever. A faster tape also has more
     * top end, a higher head bump, less hiss, and its wow and flutter go faster; a slower one the other way round.
     * At x1 the shifter is out of the way (faded out over 30 ms), so the tape sounds as before. */
    float spd_t = clampf(p[P_TP_SPEED], 0.25f, 2.0f);
    if (g->tp_spd_s <= 0) g->tp_spd_s = spd_t;
    /* the motor takes about 80 ms to reach a new speed (per block, in octaves), so a jump slides */
    float spd_x = exp2f(log2f(g->tp_spd_s) + (log2f(spd_t) - log2f(g->tp_spd_s)) * (1.0f - expf(-(float)n / (0.08f * sr))));
    g->tp_spd_s = spd_x;
    float pw = g->tp_pw, pw_t = fabsf(spd_t - 1.0f) > 0.01f || fabsf(spd_x - 1.0f) > 0.01f ? 1.0f : 0.0f, pw_c = 1.0f / (0.03f * sr);
    /* record level: -6 dB .. +18 dB into the tape. The level comes back out so that a sound at -12 dB keeps its level:
     * quieter sounds come up a little, louder ones are squeezed (tape compression) */
    float gin = powf(10.0f, (-6.0f + 24.0f * drive) / 20.0f);
    float asym = T->asym * (0.5f + age);
    float t0 = tanhf(asym), norm = 0.25f / (tanhf(gin * 0.25f + asym) - t0);
    /* tone: head bump and the top end (Age takes it down) */
    if (g->tp_type_cur != type) { bq_reset(&g->tp_bump); bq_reset(&g->tp_lp); g->tp_type_cur = type; }
    bq_design(&g->tp_bump, BQ_PEAK, T->bump_hz * spd_x, 1.0f, T->bump_db * (0.6f + 0.6f * age), sr);
    bq_design(&g->tp_lp, BQ_LP, clampf(T->hf * powf(spd_x, 0.7f) * (1.0f - 0.55f * age), 500.0f, 0.45f * sr), 0.65f, 0, sr);
    float dark_c = op_coef(1800.0f, sr);
    /* speed: wow, flutter and drift in samples around the 10 ms base */
    float base = TAPE_BASE_MS * 0.001f * sr;
    /* the depths glide (150 / 100 ms), so turning Wow or Flutter up fast bends the pitch, it does not chirp */
    float wd_t = T->wow_ms * 0.001f * sr * wow * sqrtf(wow), wd = g->tp_wd_s;
    float fd_t = T->flut_ms * 0.001f * sr * flt * sqrtf(flt), fd = g->tp_fd_s;
    float wd_c = 1.0f - expf(-1.0f / (0.15f * sr)), fd_c = 1.0f - expf(-1.0f / (0.10f * sr));
    int gate_n = g->tp_gate_n; float gate = g->tp_gate, gate_c = 1.0f / (0.008f * sr);
    float drift = clampf(T->drift + 0.6f * age, 0, 1.2f);
    double wi = T->wow_hz * spd_x / sr, fi = T->flut_hz * spd_x / sr;
    float hiss_g = hiss > 0 ? powf(10.0f, (T->hiss_db + 8.0f * hiss) / 20.0f) * hiss / sqrtf(spd_x) : 0.0f;
    float drop_p = T->drop_rate * dropp * sqrtf(dropp) * (0.5f + age) / sr;          /* chance per sample of a dropout */
    float dc_c = 1.0f - 6.2831853f * 10.0f / sr;
    float pk_rel = 1.0f - expf(-1.0f / (0.3f * sr));
    unsigned w = g->tpw, *rs = &g->tp_rng;
    double wph = g->tp_wph, fph = g->tp_fph;
    float dr = g->tp_drift, drt = g->tp_drift_t, drn = g->tp_drift_n, dprev = g->tp_dprev, spd = g->tp_speed;
    float denv = g->tp_denv, ddep = g->tp_ddepth, pk = g->tp_pk, flv = 0;
    int dleft = g->tp_dleft;
    float dslew = 1.0f - expf(-1.0f / (0.25f * sr));
    float datk = 1.0f - expf(-1.0f / (0.008f * sr)), drel = 1.0f - expf(-1.0f / (0.03f * sr));
    if (dprev <= 0) dprev = base;
    for (int i = 0; i < n; i++) {
        float xl = L[i], xr = R[i];
        wd += (wd_t - wd) * wd_c; fd += (fd_t - fd) * fd_c;
        /* record: saturation (a touch of asymmetry, then the DC taken out) */
        float a = fmaxf(fabsf(xl), fabsf(xr)) * gin;
        pk = a > pk ? pk + (a - pk) * 0.05f : pk + (a - pk) * pk_rel;
        float sl = (tanhf(xl * gin + asym) - t0) * norm, sr2 = (tanhf(xr * gin + asym) - t0) * norm;
        float yl = sl - g->tp_dc_x[0] + dc_c * g->tp_dc_y[0]; g->tp_dc_x[0] = sl; g->tp_dc_y[0] = yl;
        float yr = sr2 - g->tp_dc_x[1] + dc_c * g->tp_dc_y[1]; g->tp_dc_x[1] = sr2; g->tp_dc_y[1] = yr;
        g->tpl[w & (TSIZE - 1)] = yl; g->tpr[w & (TSIZE - 1)] = yr;
        /* drift: a new random speed now and then, slewed */
        if (--drn <= 0) { drt = 2.0f * rnd01(rs) - 1.0f; drn = (0.25f + 1.2f * rnd01(rs)) * sr / spd_x; }
        dr += (drt - dr) * dslew;
        float ws = sinf((float)(TWO_PI * wph));
        float m = ws * (1.0f - 0.5f * drift) + dr * drift;               /* -1.5 .. 1.5 */
        float f1 = sinf((float)(TWO_PI * fph)), f2 = sinf((float)(TWO_PI * fph * 2.37 + 1.3));
        float fl = f1 + 0.35f * f2 + 0.3f * age * (2.0f * rnd01(rs) - 1.0f);
        flv = fl;
        float d = clampf(base + wd * m + fd * fl, 2.0f, (float)(TSIZE - 8));
        float dR = clampf(d + fd * 0.25f * (f2 - f1) + 0.3f * age, 2.0f, (float)(TSIZE - 8));   /* the two tracks differ a little */
        wph += wi; if (wph >= 1.0) wph -= 1.0;
        fph += fi; if (fph >= 1.0) fph -= 1.0;
        spd += ((1.0f - (d - dprev)) - spd) * 0.002f; dprev = d;
        /* play: the read point uses the masked counter, so it stays exact however long the app runs */
        float rp = (float)((w & (TSIZE - 1)) + TSIZE) - d;
        int i0 = (int)floorf(rp); float fr = rp - i0;
        float ol = herm(g->tpl[(i0 - 1) & (TSIZE - 1)], g->tpl[i0 & (TSIZE - 1)], g->tpl[(i0 + 1) & (TSIZE - 1)], g->tpl[(i0 + 2) & (TSIZE - 1)], fr);
        rp = (float)((w & (TSIZE - 1)) + TSIZE) - dR;
        i0 = (int)floorf(rp); fr = rp - i0;
        float orr = herm(g->tpr[(i0 - 1) & (TSIZE - 1)], g->tpr[i0 & (TSIZE - 1)], g->tpr[(i0 + 1) & (TSIZE - 1)], g->tpr[(i0 + 2) & (TSIZE - 1)], fr);
        w++;
        /* Speed: the pitch */
        if (pw_t > 0 || pw > 0) {
            float sl2 = ps_run(&g->tp_ps[0], ol, spd_x, 2400.0f), sr3 = ps_run(&g->tp_ps[1], orr, spd_x, 2400.0f);
            pw += pw_t > pw ? pw_c : -pw_c; pw = clampf(pw, 0, 1);
            ol += (sl2 - ol) * pw; orr += (sr3 - orr) * pw;
        } else {
            g->tp_ps[0].buf[g->tp_ps[0].w++ & PSMASK] = ol; g->tp_ps[1].buf[g->tp_ps[1].w++ & PSMASK] = orr;
        }
        /* hiss goes in before the top end, like on the tape */
        if (hiss_g > 0) { ol += hiss_g * (2.0f * rnd01(rs) - 1.0f); orr += hiss_g * (2.0f * rnd01(rs) - 1.0f); }
        ol = bq_run(&g->tp_lp, 0, bq_run(&g->tp_bump, 0, ol));
        orr = bq_run(&g->tp_lp, 1, bq_run(&g->tp_bump, 1, orr));
        /* dropouts: the level dips and the sound goes dull, 40 - 250 ms */
        if (dleft <= 0 && drop_p > 0 && rnd01(rs) < drop_p) {
            dleft = (int)((0.04f + 0.21f * rnd01(rs)) * sr); ddep = (0.3f + 0.6f * rnd01(rs)) * (0.4f + 0.6f * dropp);
        }
        float dt = dleft > 0 ? 1.0f : 0.0f; if (dleft > 0) dleft--;
        denv += (dt - denv) * (dt > denv ? datk : drel);
        float dg = denv * ddep;
        g->tp_dark[0] += (ol - g->tp_dark[0]) * dark_c; g->tp_dark[1] += (orr - g->tp_dark[1]) * dark_c;
        ol = (ol + (g->tp_dark[0] - ol) * dg) * (1.0f - dg);
        orr = (orr + (g->tp_dark[1] - orr) * dg) * (1.0f - dg);
        /* after the chain order changed, the tape holds the old sound for 10 ms: keep it quiet until it has gone by */
        if (gate_n > 0) { gate_n--; gate = 0; } else if (gate < 1) { gate += gate_c; if (gate > 1) gate = 1; }
        ol *= gate; orr *= gate;
        mix += (mix_t - mix) * ramp;
        L[i] = xl + (ol - xl) * mix;
        R[i] = xr + (orr - xr) * mix;
    }
    g->tp_wd_s = wd; g->tp_fd_s = fd; g->tp_gate_n = gate_n; g->tp_gate = gate; g->tp_pw = pw;
    g->tpw = w & (TSIZE - 1);
    g->tp_wph = wph; g->tp_fph = fph; g->tp_drift = dr; g->tp_drift_t = drt; g->tp_drift_n = drn; g->tp_dprev = dprev;
    g->tp_speed = spd; g->tp_denv = denv; g->tp_ddepth = ddep; g->tp_dleft = dleft; g->tp_pk = pk; g->tp_mix_s = mix;
    g->tp_drop = denv * ddep; g->tp_fl = clampf(flv * fd / (0.45f * 0.001f * sr), -1.5f, 1.5f);
    g->tp_vu = clampf((20.0f * log10f(pk / 0.5f + 1e-9f) + 20.0f) / 23.0f, 0.0f, 1.2f);   /* 0 = -20 VU, 0.87 = 0 VU, 1 = +3 */
}

static void mod_block(Eng *g, float *L, float *R, int n, int type) {
    const float *p = g->p;
    float sr = (float)g->sr;
    if (type != MOD_CHORUS && type != MOD_ENSEMBLE && type != MOD_FLANGER && type != MOD_VIBRATO) {
        unsigned w0 = g->cw;
        for (int i = 0; i < n; i++) { g->cl[w0 & CMASK] = L[i]; g->cr[w0 & CMASK] = R[i]; w0 = (w0 + 1) & CMASK; }
        g->cw = w0;
    }
    if (type == MOD_OFF) { g->mod_prev = 0; g->gev = GL_NONE; return; }
    if (g->mod_prev != type) {
        memset(g->ph_x, 0, sizeof(g->ph_x)); memset(g->ph_y, 0, sizeof(g->ph_y));
        g->ph_fb[0] = g->ph_fb[1] = 0; g->fl_fb[0] = g->fl_fb[1] = 0;
        g->gcnt = 0; g->gev = GL_NONE; g->genv = 0; g->gpend = 0; g->gcool = 0; g->gfill = 0;
        memset(g->ch_d, 0, sizeof(g->ch_d)); memset(g->ch_inc, 0, sizeof(g->ch_inc));
        g->mod_prev = type;
    }
    if (type == MOD_GLITCH) { glitch_block(g, L, R, n); return; }
    float rate = clampf(p[P_MOD_RATE], 0.02f, 20.0f);
    double step = rate / sr, step2 = rate * 6.3 / sr;
    float depth_t = clampf(p[P_MOD_DEPTH], 0, 1), mix_t = clampf(p[P_MOD_MIX], 0, 1), color = clampf(p[P_MOD_COLOR], 0, 1);
    float ramp = 1.0f - expf(-1.0f / (0.02f * sr));
    float depth = g->mod_depth_s, mix = g->mod_mix_s;
    double ph = g->mod_ph, ph2 = g->mod_ph2;
    unsigned w = g->cw;
    float spread = 0.5f * color;                                 /* chorus / ensemble: R voices offset (0..180 deg) */
    float drift_c = op_coef(rate * 2.0f + 0.1f, sr);
    int drift_per = (int)(sr / (rate * 4.0f + 0.2f));
    for (int i = 0; i < n; i++) {
        depth += (depth_t - depth) * ramp;
        mix += (mix_t - mix) * ramp;
        ph += step; if (ph >= 1.0) ph -= 1.0;
        float xl = L[i], xr = R[i], yl, yr;
        if (type == MOD_CHORUS || type == MOD_ENSEMBLE) {
            g->cl[w & CMASK] = xl; g->cr[w & CMASK] = xr;
            float base = type == MOD_CHORUS ? 0.008f : 0.006f, sweep = type == MOD_CHORUS ? 0.005f : 0.003f;
            if (type == MOD_ENSEMBLE) { ph2 += step2; if (ph2 >= 1.0) ph2 -= 1.0; }
            if ((i & 15) == 0) {                                /* voice delays at control rate, then glide */
                for (int v = 0; v < 3; v++) {
                    float o = v / 3.0f;
                    double pa = ph + 16 * step, pb = ph2 + 16 * step2;
                    float sl = sinf((float)(TWO_PI * (pa + o))), sr2 = sinf((float)(TWO_PI * (pa + o + spread)));
                    if (type == MOD_ENSEMBLE) {
                        float f1 = sinf((float)(TWO_PI * (pb + o))), f2 = sinf((float)(TWO_PI * (pb + o + spread)));
                        sl = 0.8f * sl + 0.2f * f1; sr2 = 0.8f * sr2 + 0.2f * f2;
                    }
                    float tl = (base + sweep * depth * 0.5f * (1 + sl)) * sr, tr = (base + sweep * depth * 0.5f * (1 + sr2)) * sr;
                    if (g->ch_d[0][v] <= 0) { g->ch_d[0][v] = tl; g->ch_d[1][v] = tr; }
                    g->ch_inc[0][v] = (tl - g->ch_d[0][v]) / 16.0f; g->ch_inc[1][v] = (tr - g->ch_d[1][v]) / 16.0f;
                }
            }
            yl = yr = 0;
            for (int v = 0; v < 3; v++) {
                g->ch_d[0][v] += g->ch_inc[0][v]; g->ch_d[1][v] += g->ch_inc[1][v];
                yl += rd_herm(g->cl, CMASK, w, g->ch_d[0][v]);
                yr += rd_herm(g->cr, CMASK, w, g->ch_d[1][v]);
            }
            yl *= 0.4f; yr *= 0.4f;
            w = (w + 1) & CMASK;
        } else if (type == MOD_FLANGER || type == MOD_VIBRATO) {
            float s = sinf((float)(TWO_PI * ph)), c = cosf((float)(TWO_PI * ph));
            float dlt, drt;
            if (type == MOD_FLANGER) {
                dlt = (0.0005f + 0.006f * depth * 0.5f * (1 + s)) * sr;
                drt = (0.0005f + 0.006f * depth * 0.5f * (1 + c)) * sr;
            } else {
                if (--g->drift_cnt <= 0) { g->drift_cnt = drift_per; g->drift_t = rnd01(&g->rnd) * 2.0f - 1.0f; }
                g->drift += drift_c * (g->drift_t - g->drift);
                float m = (1.0f - color) * s + color * g->drift;        /* drift: random warble, like worn tape */
                dlt = drt = (0.004f + 0.0035f * depth * 0.5f * (1 + m)) * sr;
            }
            float ol = rd_herm(g->cl, CMASK, w, dlt), orr = rd_herm(g->cr, CMASK, w, drt);
            if (type == MOD_FLANGER) {
                float fb = color * 0.92f;
                g->cl[w & CMASK] = softclip(xl + fb * ol, 0.95f); g->cr[w & CMASK] = softclip(xr + fb * orr, 0.95f);
            } else { g->cl[w & CMASK] = xl; g->cr[w & CMASK] = xr; }
            yl = ol; yr = orr;
            w = (w + 1) & CMASK;
        } else if (type == MOD_PHASER) {
            float s = sinf((float)(TWO_PI * ph)), c = cosf((float)(TWO_PI * ph));
            if ((i & 15) == 0) {                                /* coefficients at control rate */
                for (int k = 0; k < 2; k++) {
                    float l = k ? c : s;
                    float fc = 180.0f * powf(2.0f, depth * 4.6f * 0.5f * (1 + l));
                    float t = tanf(PI_F * fminf(fc, sr * 0.45f) / sr);
                    g->ph_a[k] = (t - 1) / (t + 1);
                }
            }
            float in[2] = {xl, xr}, out[2], fb = 0.2f + color * 0.65f;
            for (int k = 0; k < 2; k++) {
                float a = g->ph_a[k], v = in[k] + fb * g->ph_fb[k];
                for (int st = 0; st < 6; st++) {
                    float y = a * v + g->ph_x[k][st] - a * g->ph_y[k][st];
                    g->ph_x[k][st] = v; g->ph_y[k][st] = y;
                    v = y;
                }
                g->ph_fb[k] = v;
                out[k] = v;
            }
            yl = out[0]; yr = out[1];
        } else if (type == MOD_TREMOLO) {
            float s = shaped(sinf((float)(TWO_PI * ph)), color);
            float gn = 1.0f - depth * 0.5f * (1 - s);
            yl = xl * gn; yr = xr * gn;
        } else {                                                 /* auto-pan */
            float s = shaped(sinf((float)(TWO_PI * ph)), color);
            float gl = 1.0f - depth * 0.5f * (1 + s), gr = 1.0f - depth * 0.5f * (1 - s);
            yl = xl * gl; yr = xr * gr;
        }
        L[i] = xl + (yl - xl) * mix;
        R[i] = xr + (yr - xr) * mix;
    }
    g->mod_ph = ph; g->mod_ph2 = ph2; g->cw = w; g->mod_depth_s = depth; g->mod_mix_s = mix;
}

/* raised-cosine edge: 0 at the ends, 1 once `n` samples away from both (a = samples from start, b = to end) */
static inline float edge(int a, int b, int n) {
    int d = a < b ? a : b;
    if (d >= n) return 1.0f;
    if (d <= 0) return 0.0f;
    return 0.5f - 0.5f * cosf(PI_F * (float)d / (float)n);
}

/* Glitch: the input is cut into slices (rate = slices per second, or a note value from the tempo).
 * At each slice a dice roll (Chance) may replace it with an event, picked at random among the events switched
 * on (P_GL_EVENTS): repeat (stutter), reverse, octave up, tape stop, drop out, and since 1.5.0 shuffle (an older
 * slice), ratchet up / down (repeats that speed up / slow down), packet loss, S&H crush, comb. Intensity
 * (Color) sets how hard the new ones are. Phase B adds mosaic (2-4 heads on tiny loops, spread left / right),
 * grain scatter (8-16 short grains of the last second, pitch wandering) and bit-flip (low bits go bad). Trigger: on the clock, on note attacks, or both. Every event fades in
 * from the live sound and is fully out before its slice ends. */
static const float COMB_NOTES[12] = {110.0f, 123.47f, 130.81f, 146.83f, 164.81f, 174.61f, 196.0f, 220.0f,
                                     246.94f, 261.63f, 293.66f, 329.63f};

/* ---- spectral glitch: radix-2 FFT, size SP_N */
static void sp_init(Eng *g) {
    if (g->sp_ready) return;
    int bits = 0; while ((1 << bits) < SP_N) bits++;
    for (int i = 0; i < SP_N; i++) {
        int r = 0; for (int b = 0; b < bits; b++) if (i & (1 << b)) r |= 1 << (bits - 1 - b);
        g->sp_brv[i] = (short)r;
        g->sp_win[i] = 0.5f - 0.5f * cosf((float)(TWO_PI * i / SP_N));
    }
    for (int k = 0; k < SP_N / 2; k++) { g->sp_cos[k] = cosf((float)(TWO_PI * k / SP_N)); g->sp_sin[k] = -sinf((float)(TWO_PI * k / SP_N)); }
    g->sp_ready = 1;
}
static void sp_fft(Eng *g, int inverse) {               /* in place on sp_re / sp_im; inverse is not scaled */
    float *re = g->sp_re, *im = g->sp_im;
    for (int i = 0; i < SP_N; i++) { int j = g->sp_brv[i]; if (j > i) { float t = re[i]; re[i] = re[j]; re[j] = t; t = im[i]; im[i] = im[j]; im[j] = t; } }
    float sg = inverse ? -1.0f : 1.0f;
    for (int len = 2; len <= SP_N; len <<= 1) {
        int half = len >> 1, step = SP_N / len;
        for (int i = 0; i < SP_N; i += len)
            for (int k = 0; k < half; k++) {
                float c = g->sp_cos[k * step], sn = sg * g->sp_sin[k * step];
                int a = i + k, b = a + half;
                float tr = re[b] * c - im[b] * sn, ti = re[b] * sn + im[b] * c;
                re[b] = re[a] - tr; im[b] = im[a] - ti; re[a] += tr; im[a] += ti;
            }
    }
}
/* analyse the SP_N samples of the glitch buffer that end at `end`: magnitudes (and phases) of left and right */
static void sp_analyse(Eng *g, unsigned end, float *ml, float *mr, float *pl, float *pr) {
    for (int i = 0; i < SP_N; i++) {
        unsigned idx = (end - SP_N + 1 + (unsigned)i) & GMASK;
        g->sp_re[i] = g->gl[idx] * g->sp_win[i]; g->sp_im[i] = g->gr[idx] * g->sp_win[i];
    }
    sp_fft(g, 0);
    for (int k = 0; k < SP_B; k++) {
        int nk = (SP_N - k) & (SP_N - 1);
        float ar = g->sp_re[k], ai = g->sp_im[k], br = g->sp_re[nk], bi = g->sp_im[nk];
        float lr = 0.5f * (ar + br), li = 0.5f * (ai - bi), rr = 0.5f * (ai + bi), ri = -0.5f * (ar - br);
        ml[k] = sqrtf(lr * lr + li * li); mr[k] = sqrtf(rr * rr + ri * ri);
        if (pl) { pl[k] = atan2f(li, lr); pr[k] = atan2f(ri, rr); }
    }
}
/* build one frame from magnitudes + phases, window it and add it to the output, `skip` samples in */
static void sp_synth(Eng *g, const float *ml, const float *mr, const float *pl, const float *pr, int skip) {
    for (int k = 0; k < SP_B; k++) {
        float lr = ml[k] * cosf(pl[k]), li = ml[k] * sinf(pl[k]), rr = mr[k] * cosf(pr[k]), ri = mr[k] * sinf(pr[k]);
        if (k == 0 || k == SP_N / 2) { g->sp_re[k] = lr; g->sp_im[k] = rr; continue; }
        g->sp_re[k] = lr - ri; g->sp_im[k] = li + rr;
        g->sp_re[SP_N - k] = lr + ri; g->sp_im[SP_N - k] = -li + rr;
    }
    sp_fft(g, 1);
    const float sc = g->sp_gain / ((float)SP_N * 1.5f);  /* Hann x Hann at 4x overlap adds up to 1.5 */
    for (int i = skip; i < SP_N; i++) {
        int o = (g->sp_op + i - skip) & (2 * SP_N - 1);
        g->sp_ola[0][o] += g->sp_re[i] * g->sp_win[i] * sc;
        g->sp_ola[1][o] += g->sp_im[i] * g->sp_win[i] * sc;
    }
}
/* one hop: freeze keeps its magnitudes and lets the phases run on (with some jitter); blur follows the input,
 * smeared in time and across neighbouring frequencies, with its phases scrambled */
static void sp_frame(Eng *g, int ev, int skip) {
    if (ev == GL_SBLUR) {
        static float tl[SP_B], tr[SP_B];                 /* audio thread only */
        const float *nl = g->sp_nl, *nr = g->sp_nr;      /* analysed half a hop before (spreads the CPU) */
        float a = g->sp_first ? 0.0f : g->sp_tsm, el = 0, er = 0;
        g->sp_first = 0;
        for (int k = 0; k < SP_B; k++) {
            g->sp_ml[k] = a * g->sp_ml[k] + (1 - a) * nl[k]; g->sp_mr[k] = a * g->sp_mr[k] + (1 - a) * nr[k];
            el += g->sp_ml[k] * g->sp_ml[k]; er += g->sp_mr[k] * g->sp_mr[k];
        }
        for (int pass = 0; pass < g->sp_fsm; pass++) {
            for (int k = 0; k < SP_B; k++) {
                int k0 = k > 0 ? k - 1 : 0, k1 = k < SP_B - 1 ? k + 1 : k;
                tl[k] = 0.25f * g->sp_ml[k0] + 0.5f * g->sp_ml[k] + 0.25f * g->sp_ml[k1];
                tr[k] = 0.25f * g->sp_mr[k0] + 0.5f * g->sp_mr[k] + 0.25f * g->sp_mr[k1];
            }
            memcpy(g->sp_ml, tl, sizeof(tl)); memcpy(g->sp_mr, tr, sizeof(tr));
        }
        float fl = 0, fr = 0;                            /* smearing across frequencies keeps the energy */
        for (int k = 0; k < SP_B; k++) { fl += g->sp_ml[k] * g->sp_ml[k]; fr += g->sp_mr[k] * g->sp_mr[k]; }
        float gl = fl > 1e-12f ? sqrtf(el / fl) : 1.0f, gr = fr > 1e-12f ? sqrtf(er / fr) : 1.0f;
        for (int k = 0; k < SP_B; k++) { g->sp_ml[k] *= gl; g->sp_mr[k] *= gr; }
    }
    float j = g->sp_jit * PI_F;
    for (int k = 0; k < SP_B; k++) {
        float al = ev == GL_SFREEZE ? g->sp_al[k] : 0.0f, ar = ev == GL_SFREEZE ? g->sp_ar[k] : 0.0f;
        g->sp_pl[k] = fmodf(g->sp_pl[k] + al + j * (2.0f * rnd01(&g->rnd) - 1.0f), 2.0f * PI_F);
        g->sp_pr[k] = fmodf(g->sp_pr[k] + ar + j * (2.0f * rnd01(&g->rnd) - 1.0f), 2.0f * PI_F);
    }
    sp_synth(g, g->sp_ml, g->sp_mr, g->sp_pl, g->sp_pr, skip);
}

/* ---- cabinet IR (1.6.0): uniformly partitioned convolution, overlap-save, 128-sample latency */
static void ir_init(Eng *g) {
    if (g->ir_ready) return;
    int bits = 0; while ((1 << bits) < IR_F) bits++;
    for (int i = 0; i < IR_F; i++) {
        int r = 0; for (int b = 0; b < bits; b++) if (i & (1 << b)) r |= 1 << (bits - 1 - b);
        g->ir_rev[i] = (short)r;
    }
    for (int k = 0; k < IR_F / 2; k++) { g->ir_cos[k] = cosf((float)(TWO_PI * k / IR_F)); g->ir_sin[k] = -sinf((float)(TWO_PI * k / IR_F)); }
    g->ir_ready = 1;
}
static void ir_fft(const Eng *g, float *re, float *im, int inverse) {
    for (int i = 0; i < IR_F; i++) { int j = g->ir_rev[i]; if (j > i) { float t = re[i]; re[i] = re[j]; re[j] = t; t = im[i]; im[i] = im[j]; im[j] = t; } }
    float sg = inverse ? -1.0f : 1.0f;
    for (int len = 2; len <= IR_F; len <<= 1) {
        int half = len >> 1, step = IR_F / len;
        for (int i = 0; i < IR_F; i += len)
            for (int k = 0; k < half; k++) {
                float c = g->ir_cos[k * step], sn = sg * g->ir_sin[k * step];
                int a = i + k, b = a + half;
                float tr = re[b] * c - im[b] * sn, ti = re[b] * sn + im[b] * c;
                re[b] = re[a] - tr; im[b] = im[a] - ti; re[a] += tr; im[a] += ti;
            }
    }
}
static void ir_clear(Eng *g) {
    memset(g->ir_xr, 0, sizeof(g->ir_xr)); memset(g->ir_xi, 0, sizeof(g->ir_xi));
    memset(g->ir_inl, 0, sizeof(g->ir_inl)); memset(g->ir_inr, 0, sizeof(g->ir_inr));
    memset(g->ir_outl, 0, sizeof(g->ir_outl)); memset(g->ir_outr, 0, sizeof(g->ir_outr));
    g->ir_pos = 0; g->ir_head = 0;
}
/* L, R through the IR of `serial` (nothing loaded for it: they go through as they are, 128 samples late) */
static void ir_block(Eng *g, float *L, float *R, int n, int serial) {
    if (g->ir[g->ir_use].serial != serial && pthread_mutex_trylock(&g->ir_lock) == 0) {
        if (g->ir[1 - g->ir_use].serial == serial) g->ir_use = 1 - g->ir_use;
        pthread_mutex_unlock(&g->ir_lock);
    }
    if (g->ir_run != serial) { ir_clear(g); g->ir_run = serial; }
    const IrSlot *s = &g->ir[g->ir_use];
    int ok = s->serial == serial && serial != 0 && s->np > 0;
    for (int i = 0; i < n; i++) {
        int q = g->ir_pos;
        g->ir_inl[IR_B + q] = L[i]; g->ir_inr[IR_B + q] = R[i];
        L[i] = g->ir_outl[q]; R[i] = g->ir_outr[q];
        if (++g->ir_pos < IR_B) continue;
        g->ir_pos = 0;
        int h = g->ir_head = (g->ir_head + IR_P - 1) % IR_P;     /* newest block's spectrum goes here */
        if (ok) {
            memcpy(g->ir_xr[h], g->ir_inl, sizeof(g->ir_inl)); memcpy(g->ir_xi[h], g->ir_inr, sizeof(g->ir_inr));
            ir_fft(g, g->ir_xr[h], g->ir_xi[h], 0);
            float *yr = g->ir_fr, *yi = g->ir_fi;
            memset(yr, 0, sizeof(g->ir_fr)); memset(yi, 0, sizeof(g->ir_fi));
            for (int pp = 0; pp < s->np; pp++) {
                const float *xr = g->ir_xr[(h + pp) % IR_P], *xi = g->ir_xi[(h + pp) % IR_P];
                const float *hr = s->re[pp], *hi = s->im[pp];
                for (int k = 0; k < IR_F; k++) { yr[k] += xr[k] * hr[k] - xi[k] * hi[k]; yi[k] += xr[k] * hi[k] + xi[k] * hr[k]; }
            }
            ir_fft(g, yr, yi, 1);
            for (int k = 0; k < IR_B; k++) { g->ir_outl[k] = yr[IR_B + k] * (1.0f / IR_F); g->ir_outr[k] = yi[IR_B + k] * (1.0f / IR_F); }
        } else {
            memcpy(g->ir_outl, g->ir_inl + IR_B, IR_B * 4); memcpy(g->ir_outr, g->ir_inr + IR_B, IR_B * 4);
        }
        memcpy(g->ir_inl, g->ir_inl + IR_B, IR_B * 4); memcpy(g->ir_inr, g->ir_inr + IR_B, IR_B * 4);
    }
}

static void gl_start(Eng *g, int ev, int S, unsigned w, int attack_sub, float inten) {
    float sr = (float)g->sr;
    g->gev = ev;
    g->gS = S; g->gcnt = S;
    g->gstart = (int)w;
    g->grp = 0;
    g->glitch_count++;
    if (attack_sub > 0) {                                        /* started by a note: stutter the attack itself */
        int div = 1 << (xrand(&g->rnd) % 3);
        g->gsub = attack_sub / div;
    } else {
        int div = 1 << (xrand(&g->rnd) % 3);                     /* repeats: whole, half or quarter slice */
        g->gsub = ev == GL_REPEAT ? S / div : S;
    }
    if (g->gsub < 256) g->gsub = 256;
    switch (ev) {
    case GL_SHUFFLE: {                                           /* an older slice from up to 2.7 s back */
        int maxoff = GSIZE / 2 - 2 * S - 64;
        if (maxoff > g->gfill - S - 64) maxoff = g->gfill - S - 64;   /* only sound that was really recorded */
        int range = (int)((float)(maxoff - S) * (0.15f + 0.85f * inten));
        g->gsh_off = S + (range > 0 ? (int)(rnd01(&g->rnd) * (float)range) : 0);
        g->gsh_rev = rnd01(&g->rnd) < 0.3f;
        break; }
    case GL_RAT_UP: case GL_RAT_DOWN: {
        int L0 = attack_sub > 0 ? attack_sub : S / 2;
        if (L0 < 512) L0 = 512;
        g->gseg_base = (int)w - L0;
        g->gseg_len = ev == GL_RAT_UP ? (float)L0 : fmaxf(240.0f, (float)L0 / 16.0f);
        g->gseg_pos = 0;
        g->gsub = L0;
        break; }
    case GL_PACKET:
        g->gpk_len = 0; g->gpk_pos = 0; g->gpk_mode = 0; g->gpk_last = (int)w - 480; g->gpk_last_len = 480;
        break;
    case GL_CRUSH:
        g->gcr_cnt = 0; g->gcr_jit = 0; g->gcr_hold = 2; g->gcr_q = 256.0f; g->gcr_l = g->gcr_r = 0;
        break;
    case GL_COMB:
        memset(g->gcomb, 0, sizeof(g->gcomb));
        g->gcd = (int)clampf(sr / COMB_NOTES[xrand(&g->rnd) % 12] / (1 << (xrand(&g->rnd) % 2)), 16.0f, (float)(COMB_N - 2));
        g->gcfb = 0.75f + 0.22f * inten;
        break;
    case GL_MOSAIC: {                                            /* 2-4 heads, each looping a tiny bit of the past */
        int nh = 2 + (int)(inten * 2.99f);
        if (g->gfill < (int)(0.03f * sr) * 3 + 256) nh = 0;          /* just started: not enough sound yet */
        g->gmo_n = nh;
        g->gmo_gain = sqrtf(2.0f / (float)nh);
        float spread = 0.3f + 0.7f * inten;
        for (int k = 0; k < nh; k++) {
            int len = (int)((0.025f + rnd01(&g->rnd) * (0.10f - 0.06f * inten)) * sr);
            if (3 * len + 128 > g->gfill) len = (g->gfill - 128) / 3;
            int maxoff = S;
            if (maxoff > g->gfill - 3 * len - 64) maxoff = g->gfill - 3 * len - 64;
            int off = 2 * len + (maxoff > 0 ? (int)(rnd01(&g->rnd) * (float)maxoff) : 0);
            float r = rnd01(&g->rnd);
            g->gmo_spd[k] = r < 0.4f ? 1.0f : r < 0.6f ? 2.0f : r < 0.8f ? -1.0f : 0.5f;
            g->gmo_len[k] = len;
            g->gmo_base[k] = (int)w - off;
            g->gmo_pos[k] = g->gmo_spd[k] < 0 ? (float)(len - 1) : 0.0f;
            float pan = (nh > 1 ? 2.0f * (float)k / (float)(nh - 1) - 1.0f : 0.0f) * spread;
            g->gmo_pl[k] = sqrtf(0.5f * (1.0f - pan)); g->gmo_pr[k] = sqrtf(0.5f * (1.0f + pan));
        }
        break; }
    case GL_GRAIN:
        for (int k = 0; k < GR_N; k++) g->ggr_len[k] = 0;
        g->ggr_n = 8 + (int)(8.0f * inten);
        g->ggr_gain = sqrtf(3.7f / (float)g->ggr_n);
        g->ggr_next = 0; g->ggr_drift = 0;
        break;
    case GL_BITFLIP:
        g->gbf_old = g->gbf_new = 0; g->gbf_t = 0; g->gbf_hold = 0; g->gbf_env = 0;
        break;
    case GL_SFREEZE: case GL_SBLUR: {
        sp_init(g);
        memset(g->sp_ola, 0, sizeof(g->sp_ola)); g->sp_op = 0;
        g->sp_nf = 0; g->sp_t = 0; g->sp_first = 1;
        g->sp_hc = ev == GL_SFREEZE ? 64 : SP_H / 2 + 1;     /* not all the FFTs in the first block (spreads the CPU) */
        if (g->gfill < SP_N + SP_H + 64) { g->gev = GL_NONE; break; }   /* just started: not enough sound yet */
        g->sp_jit = ev == GL_SFREEZE ? 0.03f + 0.25f * inten : 0.3f + 0.7f * inten;
        g->sp_tsm = 0.5f + 0.45f * inten; g->sp_fsm = 1 + (int)(3.0f * inten);
        g->sp_gain = 1.0f + 0.43f * g->sp_jit + 1.2f * g->sp_jit * g->sp_jit * g->sp_jit;   /* scrambled phases add up weaker (measured) */
        if (ev == GL_SFREEZE) {
            /* two frames one hop apart: the phase change gives each bin's real frequency (phase vocoder) */
            static float ml0[SP_B], mr0[SP_B];
            sp_analyse(g, w - SP_H, ml0, mr0, g->sp_al, g->sp_ar);
            sp_analyse(g, w, g->sp_ml, g->sp_mr, g->sp_pl, g->sp_pr);
            for (int k = 0; k < SP_B; k++) {
                float c = (float)(k & 3) * (0.5f * PI_F);       /* bin centre: k * 2pi * hop / N */
                float dl = g->sp_pl[k] - g->sp_al[k] - c, dr = g->sp_pr[k] - g->sp_ar[k] - c;
                dl -= 2.0f * PI_F * roundf(dl / (2.0f * PI_F)); dr -= 2.0f * PI_F * roundf(dr / (2.0f * PI_F));
                g->sp_al[k] = c + dl; g->sp_ar[k] = c + dr;
            }
        }
        break; }
    default: break;
    }
}

static int gl_pick(Eng *g, int mask) {
    int opts[GL_COUNT], k = 0;
    for (int e = GL_REPEAT; e < GL_COUNT; e++) if (mask & (1 << (e - 1))) opts[k++] = e;
    return k ? opts[xrand(&g->rnd) % k] : GL_NONE;
}

static void glitch_block(Eng *g, float *L, float *R, int n) {
    const float *p = g->p;
    float sr = (float)g->sr;
    float rate = clampf(p[P_MOD_RATE], 0.5f, 40.0f);
    int S_t = (int)clampf(sr / rate, 512.0f, (float)(GSIZE / 2 - 64));
    float chance = clampf(p[P_MOD_DEPTH], 0, 1), inten = clampf(p[P_MOD_COLOR], 0, 1), mix_t = clampf(p[P_MOD_MIX], 0, 1);
    int mask = (int)clampf(p[P_GL_EVENTS], 0, (float)((1 << (GL_COUNT - 1)) - 1));
    int trig = (int)clampf(p[P_GL_TRIG], 0, 2);
    float ramp = 1.0f - expf(-1.0f / (0.02f * sr));
    const int FADE = (int)(0.004f * sr), SEAM = (int)(0.0025f * sr);   /* 4 ms in/out, 2.5 ms at repeat seams */
    const float af = 1.0f - expf(-1.0f / (0.001f * sr)), rf = 1.0f - expf(-1.0f / (0.02f * sr));
    const float sf = 1.0f - expf(-1.0f / (0.08f * sr));
    float mix = g->mod_mix_s;
    unsigned w = g->gw;
    for (int i = 0; i < n; i++) {
        mix += (mix_t - mix) * ramp;
        float xl = L[i], xr = R[i];
        g->gl[w & GMASK] = xl; g->gr[w & GMASK] = xr;
        if (g->gfill < GSIZE) g->gfill++;
        /* note attacks: a fast and a slow envelope; a jump of the fast one well above the slow one */
        int onset = 0;
        if (trig != TRIG_CLOCK) {
            float a = 0.5f * (fabsf(xl) + fabsf(xr));
            g->gen_f += (a - g->gen_f) * (a > g->gen_f ? af : rf);
            g->gen_s += (a - g->gen_s) * sf;
            if (g->gcool > 0) g->gcool--;
            else if (g->gen_f > 0.01f && g->gen_f > 2.5f * g->gen_s + 1e-4f) { onset = 1; g->gcool = (int)(0.08f * sr); }
        }
        if (g->gcnt <= 0) {                                      /* slice boundary */
            g->gS = S_t;
            g->gcnt = S_t;
            g->gev = GL_NONE;
            if (trig != TRIG_ATTACK && rnd01(&g->rnd) < chance) {
                int ev = gl_pick(g, mask);
                if (ev != GL_NONE) gl_start(g, ev, S_t, w, 0, inten);
            }
        }
        if (onset && g->gev == GL_NONE && g->gpend <= 0 && rnd01(&g->rnd) < chance) {
            g->gpend_ev = gl_pick(g, mask);
            g->gpend = g->gpend_ev != GL_NONE ? (S_t / 4 > 512 ? S_t / 4 : 512) : 0;   /* let the attack in first */
        }
        if (g->gpend > 0 && --g->gpend == 0 && g->gev == GL_NONE)
            gl_start(g, g->gpend_ev, S_t, w, S_t / 4 > 512 ? S_t / 4 : 512, inten);
        int pos = g->gS - g->gcnt;
        float yl = xl, yr = xr, win = 1.0f;
        unsigned idx;
        switch (g->gev) {
        case GL_REPEAT: {
            int sub = g->gsub, pp = pos % sub;
            idx = (unsigned)(g->gstart - sub + pp);
            yl = g->gl[idx & GMASK]; yr = g->gr[idx & GMASK];
            win = edge(pp, sub - pp, SEAM);
            break; }
        case GL_REVERSE:
            idx = (unsigned)(g->gstart - 1 - pos);
            yl = g->gl[idx & GMASK]; yr = g->gr[idx & GMASK];
            break;
        case GL_OCTAVE: {
            int S = g->gS, pp = (2 * pos) % S;
            idx = (unsigned)(g->gstart - S + pp);
            yl = g->gl[idx & GMASK]; yr = g->gr[idx & GMASK];
            win = edge(pp, S - pp, 2 * SEAM);       /* read at double speed: the same fade in time */
            break; }
        case GL_STOP: {
            float v = 1.0f - (float)pos / g->gS;
            g->grp += v;
            float rp = (float)g->gstart - 64.0f + g->grp;
            int i0 = (int)floorf(rp); float f = rp - i0;
            yl = g->gl[i0 & GMASK] + (g->gl[(i0 + 1) & GMASK] - g->gl[i0 & GMASK]) * f;
            yr = g->gr[i0 & GMASK] + (g->gr[(i0 + 1) & GMASK] - g->gr[i0 & GMASK]) * f;
            win = edge((int)(v * 4.0f * SEAM), SEAM, SEAM);
            break; }
        case GL_DROP: yl = yr = 0; break;
        case GL_SHUFFLE:
            idx = (unsigned)(g->gstart - g->gsh_off + (g->gsh_rev ? g->gS - 1 - pos : pos));
            yl = g->gl[idx & GMASK]; yr = g->gr[idx & GMASK];
            break;
        case GL_RAT_UP: case GL_RAT_DOWN: {
            int len = (int)g->gseg_len;
            if (g->gseg_pos >= len) {                            /* next repeat: shorter (up) or longer (down) */
                float r = 0.80f - 0.25f * inten;
                g->gseg_len = g->gev == GL_RAT_UP ? fmaxf(240.0f, g->gseg_len * r) : fminf((float)g->gsub, g->gseg_len / r);
                g->gseg_pos = 0;
                len = (int)g->gseg_len;
            }
            idx = (unsigned)(g->gseg_base + g->gseg_pos);
            yl = g->gl[idx & GMASK]; yr = g->gr[idx & GMASK];
            int sm = len / 4 < SEAM ? len / 4 : SEAM;
            win = edge(g->gseg_pos, len - g->gseg_pos, sm > 8 ? sm : 8);
            g->gseg_pos++;
            break; }
        case GL_PACKET: {
            if (g->gpk_pos >= g->gpk_len) {                      /* next packet: arrives, is lost, or repeats */
                if (g->gpk_mode == 0 && g->gpk_len > 0) { g->gpk_last = (int)w - g->gpk_len; g->gpk_last_len = g->gpk_len; }
                g->gpk_len = (int)((0.008f + 0.032f * rnd01(&g->rnd)) * sr);
                g->gpk_pos = 0;
                float lost = 0.35f + 0.45f * inten;
                g->gpk_mode = rnd01(&g->rnd) < lost ? (rnd01(&g->rnd) < 0.5f ? 1 : 2) : 0;
            }
            int m = (int)(0.001f * sr);
            float sl = xl, sr2 = xr;                             /* what this packet plays */
            if (g->gpk_mode == 1) { sl = sr2 = 0; }
            else if (g->gpk_mode == 2) {                         /* hold: the last packet that arrived, again */
                int ll = g->gpk_last_len > 2 * m ? g->gpk_last_len : 2 * m, q = g->gpk_pos % ll;
                float lw = edge(q, ll - q, m);                   /* tiny dip where the held packet loops */
                idx = (unsigned)(g->gpk_last + q);
                sl = g->gl[idx & GMASK] * lw; sr2 = g->gr[idx & GMASK] * lw;
            }
            float pw = edge(g->gpk_pos, g->gpk_len - g->gpk_pos, m);   /* every packet fades from / to live */
            yl = xl + (sl - xl) * pw; yr = xr + (sr2 - xr) * pw;
            g->gpk_pos++;
            break; }
        case GL_CRUSH: {
            if (--g->gcr_jit <= 0) {                             /* the rate and the bits jump around */
                g->gcr_jit = (int)((0.01f + 0.02f * rnd01(&g->rnd)) * sr);
                g->gcr_hold = 2 + (int)(rnd01(&g->rnd) * (2.0f + 30.0f * inten));
                float bits = 12.0f - rnd01(&g->rnd) * (4.0f + 6.0f * inten);
                g->gcr_q = exp2f(fmaxf(3.0f, bits));
            }
            if (--g->gcr_cnt <= 0) {
                g->gcr_cnt = g->gcr_hold;
                g->gcr_l = roundf(xl * g->gcr_q) / g->gcr_q;
                g->gcr_r = roundf(xr * g->gcr_q) / g->gcr_q;
            }
            yl = g->gcr_l; yr = g->gcr_r;
            break; }
        case GL_COMB: {
            unsigned cw = (unsigned)pos;
            unsigned rd = (cw + COMB_N - (unsigned)g->gcd) % COMB_N, wr = cw % COMB_N;
            float cl = xl + g->gcfb * g->gcomb[0][rd], cr = xr + g->gcfb * g->gcomb[1][rd];
            cl = clampf(cl, -4.0f, 4.0f); cr = clampf(cr, -4.0f, 4.0f);
            g->gcomb[0][wr] = cl; g->gcomb[1][wr] = cr;
            float k = (1.0f - g->gcfb) * 1.5f;
            yl = cl * k; yr = cr * k;
            break; }
        case GL_MOSAIC: {
            float sl = 0, sr2 = 0;
            int sm0 = SEAM;
            for (int k = 0; k < g->gmo_n; k++) {
                int len = g->gmo_len[k];
                float ps = g->gmo_pos[k];
                int i0 = (int)ps; float f = ps - (float)i0;
                unsigned a = (unsigned)(g->gmo_base[k] + i0), b = a + 1;
                float m = 0.5f * (g->gl[a & GMASK] + g->gr[a & GMASK]);
                m += (0.5f * (g->gl[b & GMASK] + g->gr[b & GMASK]) - m) * f;
                int sm = len / 4 < sm0 ? len / 4 : sm0;
                m *= edge(i0, len - 1 - i0, sm > 8 ? sm : 8);
                sl += m * g->gmo_pl[k]; sr2 += m * g->gmo_pr[k];
                ps += g->gmo_spd[k];
                if (ps >= (float)(len - 1)) ps -= (float)(len - 1);
                else if (ps < 0.0f) ps += (float)(len - 1);
                g->gmo_pos[k] = ps;
            }
            if (g->gmo_n) { yl = sl * g->gmo_gain; yr = sr2 * g->gmo_gain; }
            break; }
        case GL_GRAIN: {
            if (--g->ggr_next <= 0) {                            /* a new grain from somewhere in the last second */
                int k = 0;
                while (k < GR_N && g->ggr_len[k] > 0) k++;
                int len = (int)((0.02f + 0.08f * rnd01(&g->rnd)) * sr);
                if (k < GR_N && g->gfill > 3 * len + 256) {             /* only sound that was really recorded */
                    float lim = 0.5f + 5.5f * inten;               /* the pitch wanders, up to 6 semitones */
                    g->ggr_drift = clampf(g->ggr_drift + (rnd01(&g->rnd) * 2.0f - 1.0f) * (0.3f + inten), -lim, lim);
                    float ratio = exp2f((g->ggr_drift + (rnd01(&g->rnd) - 0.5f) * 0.6f * inten) / 12.0f);
                    int range = (int)((0.5f + 1.0f * inten) * sr);
                    int room = g->gfill - (int)((float)len * (ratio + 1.0f)) - 128;
                    if (range > room) range = room;
                    int off = (int)((float)len * ratio) + 64 + (range > 0 ? (int)(rnd01(&g->rnd) * (float)range) : 0);
                    float pan = (rnd01(&g->rnd) * 2.0f - 1.0f) * (0.3f + 0.7f * inten);
                    g->ggr_len[k] = len; g->ggr_age[k] = 0;
                    g->ggr_base[k] = (int)w - off; g->ggr_pos[k] = 0.0f; g->ggr_inc[k] = ratio;
                    g->ggr_pl[k] = sqrtf(0.5f * (1.0f - pan)); g->ggr_pr[k] = sqrtf(0.5f * (1.0f + pan));
                }
                g->ggr_next = (int)((0.06f * sr / (float)g->ggr_n) * (0.5f + rnd01(&g->rnd)));
                if (g->ggr_next < 16) g->ggr_next = 16;
            }
            float sl = 0, sr2 = 0;
            for (int k = 0; k < GR_N; k++) {
                int len = g->ggr_len[k];
                if (len <= 0) continue;
                float ps = g->ggr_pos[k];
                int j = (int)ps; float f = ps - (float)j;
                unsigned i0 = (unsigned)(g->ggr_base[k] + j);
                float a = g->gl[i0 & GMASK], b = g->gr[i0 & GMASK];
                float vl = a + (g->gl[(i0 + 1) & GMASK] - a) * f, vr = b + (g->gr[(i0 + 1) & GMASK] - b) * f;
                float x = (float)g->ggr_age[k] / (float)len, wn = 4.0f * x * (1.0f - x);
                wn *= wn;                                        /* smooth bell, 0 at both ends */
                float m = 0.5f * (vl + vr) * wn;
                sl += m * g->ggr_pl[k]; sr2 += m * g->ggr_pr[k];
                g->ggr_pos[k] = ps + g->ggr_inc[k];
                if (++g->ggr_age[k] >= len) g->ggr_len[k] = 0;
            }
            yl = sl * g->ggr_gain * 1.2f; yr = sr2 * g->ggr_gain * 1.2f;
            break; }
        case GL_BITFLIP: {
            float a = 0.5f * (fabsf(xl) + fabsf(xr));
            g->gbf_env += (a - g->gbf_env) * (a > g->gbf_env ? 0.01f : 0.0005f);
            if (--g->gbf_hold <= 0) {                            /* new bits go bad every 5-40 ms */
                g->gbf_hold = (int)((0.005f + 0.035f * rnd01(&g->rnd)) * sr);
                int hi = 7 + (int)(5.0f * inten), m = 0;           /* only the low bits: at most bit 12 */
                float pb = 0.3f + 0.3f * inten;
                for (int b = 4; b <= hi; b++) if (rnd01(&g->rnd) < pb) m |= 1 << b;
                g->gbf_old = g->gbf_new; g->gbf_new = m; g->gbf_t = 0;
            }
            int ft = (int)(0.001f * sr);
            float t = g->gbf_t < ft ? (float)g->gbf_t / (float)ft : 1.0f;   /* 1 ms from the old bits to the new */
            g->gbf_t++;
            int il = (int)lrintf(clampf(xl, -1, 1) * 32767.0f), ir = (int)lrintf(clampf(xr, -1, 1) * 32767.0f);
            float el = ((float)(il ^ g->gbf_old) + ((float)(il ^ g->gbf_new) - (float)(il ^ g->gbf_old)) * t) / 32767.0f - xl;
            float er = ((float)(ir ^ g->gbf_old) + ((float)(ir ^ g->gbf_new) - (float)(ir ^ g->gbf_old)) * t) / 32767.0f - xr;
            float gate = fminf(1.0f, g->gbf_env * 4.0f);         /* silence stays silent */
            yl = xl + el * gate; yr = xr + er * gate;
            break; }
        case GL_SFREEZE: case GL_SBLUR: {
            if (--g->sp_hc == SP_H / 2 && g->gev == GL_SBLUR) sp_analyse(g, w, g->sp_nl, g->sp_nr, g->sp_pl, g->sp_pr);
            if (g->sp_hc <= 0) { g->sp_hc = SP_H; sp_frame(g, g->gev, 0); g->sp_nf++; }
            int o = g->sp_op;
            yl = clampf(g->sp_ola[0][o], -4.0f, 4.0f); yr = clampf(g->sp_ola[1][o], -4.0f, 4.0f);
            if (g->sp_nf > 0 && g->sp_t < SP_N) {                /* still filling in: add the live sound that is missing */
                float fill = 0;
                for (int m = 0; m < g->sp_nf && m < 4; m++) {
                    int q = g->sp_t - m * SP_H;
                    if (q >= 0 && q < SP_N) fill += g->sp_win[q] * g->sp_win[q];
                }
                fill = fminf(1.0f, fill / 1.5f);
                yl += xl * (1.0f - fill); yr += xr * (1.0f - fill);
                g->sp_t++;
            } else if (g->sp_nf == 0) { yl = xl; yr = xr; }
            g->sp_ola[0][o] = 0; g->sp_ola[1][o] = 0;
            g->sp_op = (o + 1) & (2 * SP_N - 1);
            break; }
        default: break;
        }
        /* the event fades in from the live sound and back out to it, and is always fully out
         * before the slice ends: the next slice (live or another event) starts from the live sound */
        float e = g->gev != GL_NONE ? edge(pos, g->gcnt - 1, FADE) : 0.0f;
        float ol = xl + (yl * win - xl) * e, orr = xr + (yr * win - xr) * e;
        L[i] = xl + (ol - xl) * mix;
        R[i] = xr + (orr - xr) * mix;
        g->gcnt--;
        w++;
    }
    g->gw = w; g->mod_mix_s = mix;
}

/* ---------------------------------------------------------------- delay */
static const float DIF_MS[2][3] = {{3.1f, 7.7f, 13.3f}, {3.7f, 8.9f, 12.1f}};
static const float DUAL_RATIO[8] = {1.0f, 0.875f, 0.75f, 0.6667f, 0.5f, 0.375f, 0.3333f, 0.25f};

static void delay_block(Eng *g, float *L, float *R, int n, int wet_only, int type, int mode) {
    const float *p = g->p;
    Dly *D = g->D;
    float sr = (float)g->sr;
    if (type == DLY_OFF) { D->dly_prev = 0; return; }
    if (D->dly_prev != type) {                                   /* switched on or another type (while silent): clean line */
        memset(D->dl, 0, DSIZE * sizeof(float)); memset(D->dr, 0, DSIZE * sizeof(float));
        for (int c = 0; c < 2; c++) for (int k = 0; k < 3; k++) line_clear(&D->dif[c][k]);
        bq_reset(&D->lp); bq_reset(&D->hp);                      /* filters must not remember the old echoes */
        D->tone_z[0] = D->tone_z[1] = 0;
        memset(D->dps, 0, sizeof(D->dps));
        D->dcur[0] = D->dcur[1] = -1; D->rc = 0; D->rT1 = 0;
    }
    D->dly_prev = type;
    float hc = p[P_DLY_HICUT], lc = p[P_DLY_LOCUT];
    D->lp.on = hc < 19000.0f;
    D->hp.on = lc > 21.0f;
    if (D->lp.on) bq_design(&D->lp, BQ_LP, hc, 0.7071f, 0, sr);
    if (D->hp.on) bq_design(&D->hp, BQ_HP, lc, 0.7071f, 0, sr);
    float color = clampf(p[P_DLY_COLOR], 0, 1);
    float t = clampf(p[P_DLY_TIME] * sr, 8.0f, (float)(DSIZE - 600));
    float tgt[2] = {t, t};
    if (type == DLY_DUAL) tgt[1] = fmaxf(8.0f, t * DUAL_RATIO[(int)clampf(color * 7.99f, 0, 7)]);
    if (type == DLY_REVERSE) tgt[0] = tgt[1] = fminf(t, (float)(DSIZE / 2 - 1200));
    if (D->dcur[0] < 0) { D->dcur[0] = tgt[0]; D->dcur[1] = tgt[1]; }
    float glide = 1.0f - expf(-1.0f / (0.07f * sr));        /* ~70 ms time constant */
    float fb = clampf(p[P_DLY_FB], 0.0f, 1.0f);
    if (type == DLY_DUAL) mode = MODE_STEREO;
    float mix = clampf(p[P_DLY_MIX], 0, 1);
    float dry_t = wet_only ? 0.0f : mix < 0.5f ? 1.0f : 2.0f * (1.0f - mix);   /* both at unity at 50% */
    float wet_t = mix < 0.5f ? 2.0f * mix : 1.0f;
    float ramp = 1.0f - expf(-1.0f / (0.012f * sr));
    float md_t = clampf(p[P_DLY_MODDEPTH], 0, 1) * 0.003f * sr;  /* up to 3 ms of wow */
    double mstep = clampf(p[P_DLY_MODRATE], 0.05f, 10.0f) / sr;
    double fstep = 5.7 / sr, wstep = 0.63 / sr;
    float width = clampf(p[P_DLY_WIDTH], 0, 1);
    /* character: tape = flutter + wow, saturation, softer top (Age: more of all of it);
     * analog (BBD) = dark repeats, warm clip; digital and reverse can be diffused into a wash */
    float age = (type == DLY_TAPE || type == DLY_ANALOG) ? color : 0.0f;
    float knee = type == DLY_TAPE ? 0.6f - 0.3f * age : type == DLY_ANALOG ? 0.5f - 0.25f * age : 0.85f;
    float flut = type == DLY_TAPE ? (0.00008f + 0.00025f * age) * sr : 0.0f;
    float wowd = type == DLY_TAPE ? 0.0012f * age * sr : 0.0f;
    float tc = type == DLY_TAPE ? op_coef(7500.0f - 4500.0f * age, sr) : type == DLY_ANALOG ? op_coef(3500.0f - 2300.0f * age, sr) : 1.0f;
    float diff = (type == DLY_DIGITAL || type == DLY_REVERSE) ? color : 0.0f;
    float dg = 0.72f * diff;
    int diff_on = type == DLY_DIGITAL || type == DLY_REVERSE;
    float shim = type == DLY_SHIMMER ? color : 0.0f;
    float win = 2048.0f;

    float *bl = D->dl, *br = D->dr;
    unsigned w = D->dw, dfw = D->difw;
    float dry_s = D->dry_s, wet_s = D->wet_s, mdepth = D->mdepth, d0 = D->dcur[0], d1 = D->dcur[1];
    float tz0 = D->tone_z[0], tz1 = D->tone_z[1], rc = D->rc;
    double mph = D->mph, fph = D->flut, wph = D->wow;
    Biquad *lp = &D->lp, *hp = &D->hp;
    float T = tgt[0];
    for (int i = 0; i < n; i++) {
        float frz = g->FRZ[i];
        dry_s += (dry_t - dry_s) * ramp;
        wet_s += (wet_t - wet_s) * ramp;
        mdepth += (md_t - mdepth) * ramp;
        d0 += (tgt[0] - d0) * glide;
        d1 += (tgt[1] - d1) * glide;
        mph += mstep; if (mph >= 1.0) mph -= 1.0;
        fph += fstep; if (fph >= 1.0) fph -= 1.0;
        wph += wstep; if (wph >= 1.0) wph -= 1.0;
        float yl, yr;
        if (type == DLY_REVERSE) {
            /* two heads read backwards, each in a sin^2 window, half a window apart. A head takes a new
             * window length (a new Time) only when it starts its next window: no jumps (1.8.1) */
            if (D->rT1 <= 0) { D->rT1 = D->rT2 = T; rc = 0; D->rc2 = 0.5f * T; }
            rc += 1.0f; if (rc >= D->rT1) { rc -= D->rT1; D->rT1 = T; if (rc >= T) rc = 0; }
            float r2 = D->rc2 + 1.0f; if (r2 >= D->rT2) { r2 -= D->rT2; D->rT2 = T; if (r2 >= T) r2 = 0; }
            D->rc2 = r2;
            float g1 = sinf(PI_F * rc / D->rT1); g1 *= g1;
            float g2 = sinf(PI_F * r2 / D->rT2); g2 *= g2;
            float gs = 1.0f / fmaxf(g1 + g2, 0.5f);
            unsigned a = (w - (unsigned)(2.0f * rc) - 1) & DMASK, b = (w - (unsigned)(2.0f * r2) - 1) & DMASK;
            yl = (g1 * bl[a] + g2 * bl[b]) * gs;
            yr = (g1 * br[a] + g2 * br[b]) * gs;
        } else {
            float ml = 0, mr = 0;
            if (mdepth > 0.01f) {
                float s = sinf((float)(TWO_PI * mph));
                float c = cosf((float)(TWO_PI * mph));
                ml = mdepth * 0.5f * (1 + s);
                mr = mode == MODE_MONO ? ml : mdepth * 0.5f * (1 + c);      /* 90 deg apart: wide repeats */
            }
            if (flut > 0) {
                float fl = flut * sinf((float)(TWO_PI * fph)) + wowd * (1 + sinf((float)(TWO_PI * wph)));
                ml += flut + fl; mr += flut + fl;
            }
            yl = rd_herm(bl, DMASK, w, d0 + ml);
            yr = rd_herm(br, DMASK, w, d1 + mr);
        }
        float keep = 1.0f - frz;                              /* freeze: the loop stops losing anything */
        if (tc < 1.0f) {
            tz0 += tc * (yl - tz0); tz1 += tc * (yr - tz1);
            yl = tz0 + (yl - tz0) * frz; yr = tz1 + (yr - tz1) * frz;
        }
        if (lp->on) { float a = bq_run(lp, 0, yl), b = bq_run(lp, 1, yr); yl = a + (yl - a) * frz; yr = b + (yr - b) * frz; }
        if (hp->on) { float a = bq_run(hp, 0, yl), b = bq_run(hp, 1, yr); yl = a + (yl - a) * frz; yr = b + (yr - b) * frz; }
        if (diff_on) {                                        /* diffusion inside the loop: each repeat gets softer */
            float al = yl, ar = yr;                           /* 1.8.1: always running, blended in, so no click at 0 */
            for (int k = 0; k < 3; k++) { al = ap(&D->dif[0][k], dfw, al, dg); ar = ap(&D->dif[1][k], dfw, ar, dg); }
            dfw++;
            float bl = fminf(1.0f, dg * 10.0f);
            yl += (al - yl) * bl; yr += (ar - yr) * bl;
        }
        if (shim > 0.01f) {                                   /* shimmer: the repeats climb an octave each time */
            float sh = shim * keep;
            float pl = ps_run(&D->dps[0], yl, 2.0f, win), pr = ps_run(&D->dps[1], yr, 2.0f, win);
            yl += (pl - yl) * sh; yr += (pr - yr) * sh;
        }
        float xl = L[i], xr = R[i];
        float il = xl * keep, ir = xr * keep;
        float f = fb + (1.0f - fb) * frz;
        float wl, wr;
        if (mode == MODE_PINGPONG) {
            wl = 0.5f * (il + ir) + f * yr;
            wr = f * yl;
        } else if (mode == MODE_MONO) {
            float m = 0.5f * (yl + yr);
            wl = wr = 0.5f * (il + ir) + f * m;
            yl = yr = m;
        } else {
            wl = il + f * yl;
            wr = ir + f * yr;
        }
        bl[w] = softclip(wl, knee);
        br[w] = softclip(wr, knee);
        w = (w + 1) & DMASK;
        float mid = 0.5f * (yl + yr), side = 0.5f * (yl - yr) * width;
        L[i] = dry_s * xl + wet_s * (mid + side);
        R[i] = dry_s * xr + wet_s * (mid - side);
    }
    D->dw = w; D->difw = dfw; D->dry_s = dry_s; D->wet_s = wet_s; D->mdepth = mdepth; D->dcur[0] = d0; D->dcur[1] = d1;
    D->mph = mph; D->flut = fph; D->wow = wph; D->rc = rc;
    D->tone_z[0] = tz0; D->tone_z[1] = tz1;
}

/* ---------------------------------------------------------------- reverb (Dattorro plate topology, extended) */
static const int DAT_IN[4] = {142, 107, 379, 277};
static const int DAT_TANK[NTANK] = {672, 4453, 1800, 3720, 908, 4217, 2656, 3163};
static const float BLOOM_MS[4] = {35.3f, 53.1f, 79.7f, 113.9f};
/* output taps (Dattorro 1997): line index, offset */
static const int TAP_L[7][2] = {{5, 266}, {5, 2974}, {6, 1913}, {7, 1996}, {1, 1990}, {2, 187}, {3, 1066}};
static const int TAP_R[7][2] = {{1, 353}, {1, 3627}, {2, 1228}, {3, 2673}, {5, 2111}, {6, 335}, {7, 121}};
static const float TAP_SIGN[7] = {1, 1, -1, 1, -1, -1, -1};
static const float REV_SIZES[7] = {1.0f, 0.55f, 1.0f, 1.7f, 2.6f, 2.0f, 2.2f};
#define MAX_SIZE 2.7f
/* output level per type (measured on a long pad: wet about -3 dB from the dry at decay 60%) */
static const float REV_OUT[7] = {0.6f, 0.21f, 0.28f, 0.37f, 0.25f, 0.34f, 0.28f};

static void rv_alloc(Reverb *r, int sr) {
    float k = sr / 29761.0f;
    line_alloc(&r->pre, PSIZE - 64);
    for (int i = 0; i < 4; i++) line_alloc(&r->in[i], (int)(DAT_IN[i] * k) + 4);
    for (int i = 0; i < 4; i++) line_alloc(&r->bloom[i], (int)(BLOOM_MS[i] * 0.001f * sr) + 4);
    for (int i = 0; i < NTANK; i++) line_alloc(&r->tank[i], (int)(DAT_TANK[i] * k * MAX_SIZE) + 80);
    r->type = -1;
}
static void rv_clear(Reverb *r) {
    line_clear(&r->pre);
    for (int i = 0; i < 4; i++) { line_clear(&r->in[i]); line_clear(&r->bloom[i]); }
    for (int i = 0; i < NTANK; i++) line_clear(&r->tank[i]);
    r->bw = r->lp[0] = r->lp[1] = r->hp[0] = r->hp[1] = r->lastL = r->lastR = r->shim_hp = r->shim_lp = 0;
    memset(r->ps.buf, 0, sizeof(r->ps.buf));
}
static void rv_size(Reverb *r, int type, int sr) {
    float k = sr / 29761.0f;
    float size = REV_SIZES[type];
    r->size = size;
    for (int i = 0; i < 4; i++) r->in[i].len = (int)(DAT_IN[i] * k);
    for (int i = 0; i < NTANK; i++) r->tank[i].len = (int)(DAT_TANK[i] * k * size);
    for (int i = 0; i < 7; i++) { r->taps[i] = (int)(TAP_L[i][1] * k * size); r->taps[7 + i] = (int)(TAP_R[i][1] * k * size); }
    r->type = type;
}

static void reverb_block(Eng *g, float *L, float *R, int n, int wet_only, int type) {
    const float *p = g->p;
    RevI *RI = g->RI;
    Reverb *r = &RI->rv;
    float sr = (float)g->sr;
    if (type == REV_OFF) { RI->rev_prev = 0; return; }
    if (RI->rev_prev == 0 || type != r->type) { rv_size(r, type, g->sr); rv_clear(r); r->precur = -1; r->tcomp = 0; }
    RI->rev_prev = type;
    float decay0 = 0.2f + 0.795f * clampf(p[P_REV_DECAY], 0, 1);
    float damp0 = 0.05f + 0.8f * clampf(p[P_REV_DAMP], 0, 1);
    float lc = p[P_REV_LOCUT];
    float hpc0 = lc > 21.0f ? op_coef(lc, sr) : 0.0f;
    float pre_t = clampf(p[P_REV_PRE], 0, 0.3f) * sr + 1;
    if (r->precur < 0) r->precur = pre_t;
    float exc0 = clampf(p[P_REV_MOD], 0, 1) * (type == REV_CLOUD ? 40.0f : 24.0f) * (sr / 29761.0f) * r->size;
    double lstep = (type == REV_CLOUD ? 0.6 : 0.9) / sr;
    float color = clampf(p[P_REV_COLOR], 0, 1);
    /* color: diffusion for room/plate/hall/cloud, octave amount for shimmer, slow build for bloom */
    float diff = (type == REV_SHIMMER || type == REV_BLOOM) ? 0.8f : color;
    float g12 = 0.45f + 0.35f * diff, g34 = 0.35f + 0.33f * diff;
    float shim = type == REV_SHIMMER ? color : 0.0f;
    float bloom_g = type == REV_BLOOM ? 0.45f + 0.4f * color : 0.0f;
    float shp = op_coef(300.0f, sr), slp = op_coef(9000.0f, sr);
    float mix = clampf(p[P_REV_MIX], 0, 1);
    float dry_t = wet_only ? 0.0f : mix < 0.5f ? 1.0f : 2.0f * (1.0f - mix);
    float wet_t = mix < 0.5f ? 2.0f * mix : 1.0f;
    float ramp = 1.0f - expf(-1.0f / (0.012f * sr));
    /* Loudness: the tank keeps adding up energy, about 1 / (1 - decay^8) in power (decay four times per loop).
     * Long tails would get far louder than short ones and run into the limiters (digital distortion), so less
     * goes into the tank as the decay gets longer: about the same loudness as decay 60%, a little louder above.
     * The octave feedback of Shimmer adds energy too. */
    float d2 = decay0 * decay0, d8 = d2 * d2 * d2 * d2;
    float tcomp_t = powf((1.0f - d8) / 0.956f, 0.4f);
    tcomp_t = clampf(tcomp_t, 0.06f, 1.0f) / (1.0f + 0.8f * shim);
    if (r->tcomp <= 0) r->tcomp = tcomp_t;
    float bwc = 0.6f;
    float outg = REV_OUT[type];                 /* wet a few dB under the dry at 100% mix, for every type */
    Line *t = r->tank;
    int l0 = t[0].len, l4 = t[4].len;
    unsigned w = r->w;
    float dry_s = RI->rdry_s, wet_s = RI->rwet_s, lastL = r->lastL, lastR = r->lastR, bw = r->bw;
    float lp0 = r->lp[0], lp1 = r->lp[1], hp0 = r->hp[0], hp1 = r->hp[1], precur = r->precur;
    float shz = r->shim_hp, slz = r->shim_lp;
    float semi = p[P_REV_SHIFT];
    if (semi == 0.0f) semi = 12.0f;                               /* 0: not set, an octave up as before 1.8 */
    float shr = powf(2.0f, clampf(semi, -24.0f, 24.0f) / 12.0f);
    if (semi < 0) shp = op_coef(80.0f, sr);                       /* going down: keep the low notes */
    double lph = r->lph;
    for (int i = 0; i < n; i++) {
        float frz = g->FRZ[i], keep = 1.0f - frz;
        float decay = decay0 + (1.0f - decay0) * frz, damp = damp0 * keep, hpc = hpc0 * keep, exc = exc0 * keep;
        dry_s += (dry_t - dry_s) * ramp;
        wet_s += (wet_t - wet_s) * ramp;
        precur += (pre_t - precur) * 0.0005f;
        lph += lstep; if (lph >= 1.0) lph -= 1.0;
        float s = sinf((float)(TWO_PI * lph)), c = cosf((float)(TWO_PI * lph));
        /* input: mono sum -> pre-delay -> bandwidth -> diffusers (-> bloom) */
        float x = 0.5f * (L[i] + R[i]) * keep;
        line_wr(&r->pre, w, x);
        int pi0 = (int)precur; float pf = precur - pi0;
        float pa = line_rd(&r->pre, w, pi0), pb = line_rd(&r->pre, w, pi0 + 1);
        x = pa + (pb - pa) * pf;
        bw += bwc * (x - bw);
        x = bw;
        x = ap(&r->in[0], w, x, g12);
        x = ap(&r->in[1], w, x, g12);
        x = ap(&r->in[2], w, x, g34);
        x = ap(&r->in[3], w, x, g34);
        if (bloom_g > 0) for (int k = 0; k < 4; k++) x = ap(&r->bloom[k], w, x, bloom_g);
        r->tcomp += (tcomp_t - r->tcomp) * 0.0005f;
        x *= r->tcomp;
        if (shim > 0.01f) {                                     /* the tail, an octave up, back into the tank */
            float y = ps_run(&r->ps, 0.5f * (lastL + lastR), shr, 2400.0f);
            shz += shp * (y - shz); y -= shz;
            slz += slp * (y - slz);
            x += slz * shim * 0.55f * keep;
        }
        /* tank, left half */
        float a = x + decay * lastR;
        a = ap_mod(&t[0], w, a, -0.7f, l0 + exc * (1 + s));
        float d1 = line_rd(&t[1], w, t[1].len); line_wr(&t[1], w, a);
        lp0 += (1 - damp) * (d1 - lp0);
        hp0 += hpc * (lp0 - hp0);
        float b = ap(&t[2], w, (lp0 - hp0) * decay, 0.5f);
        float leftOut = line_rd(&t[3], w, t[3].len); line_wr(&t[3], w, b);
        /* tank, right half */
        float a2 = x + decay * leftOut;
        a2 = ap_mod(&t[4], w, a2, -0.7f, l4 + exc * (1 + c));
        float d2 = line_rd(&t[5], w, t[5].len); line_wr(&t[5], w, a2);
        lp1 += (1 - damp) * (d2 - lp1);
        hp1 += hpc * (lp1 - hp1);
        float b2 = ap(&t[6], w, (lp1 - hp1) * decay, 0.5f);
        float rightOut = line_rd(&t[7], w, t[7].len); line_wr(&t[7], w, b2);
        { float m = fmaxf(fabsf(leftOut), fabsf(rightOut)); if (m > r->tank_pk) r->tank_pk = m; if (m > 0.9f) r->tank_clip++; }
        lastL = softclip(leftOut, 0.9f); lastR = softclip(rightOut, 0.9f);
        /* output taps */
        float yl = 0, yr = 0;
        for (int k = 0; k < 7; k++) {
            yl += TAP_SIGN[k] * line_rd(&t[TAP_L[k][0]], w + 1, r->taps[k]);
            yr += TAP_SIGN[k] * line_rd(&t[TAP_R[k][0]], w + 1, r->taps[7 + k]);
        }
        w++;
        L[i] = dry_s * L[i] + wet_s * outg * yl;
        R[i] = dry_s * R[i] + wet_s * outg * yr;
    }
    r->w = w; r->lastL = lastL; r->lastR = lastR; r->bw = bw; r->lp[0] = lp0; r->lp[1] = lp1; r->hp[0] = hp0; r->hp[1] = hp1;
    r->precur = precur; r->shim_hp = shz; r->shim_lp = slz;
    r->lph = lph; RI->rdry_s = dry_s; RI->rwet_s = wet_s;
}

/* ---------------------------------------------------------------- chain */
API Eng *eng_create(int sr, int block) {
    Eng *g = (Eng *)calloc(1, sizeof(Eng));
    if (!g) return NULL;
    if (block > MAXBLOCK) block = MAXBLOCK;
    g->sr = sr; g->block = block;
    for (int k = 0; k < 2; k++) {
        Dly *D = &g->dx[k];
        D->dl = (float *)calloc(DSIZE, sizeof(float));
        D->dr = (float *)calloc(DSIZE, sizeof(float));
        for (int c = 0; c < 2; c++) for (int j = 0; j < 3; j++) line_alloc(&D->dif[c][j], (int)(DIF_MS[c][j] * 0.001f * sr));
        rv_alloc(&g->rx[k].rv, sr);
        D->dcur[0] = D->dcur[1] = -1; D->dry_s = 1; D->wet_s = 0.6f; g->rx[k].rdry_s = 1;
        D->lp.key[0] = D->hp.key[0] = -1;
    }
    g->D = &g->dx[0]; g->RI = &g->rx[0];
    g->tpl = (float *)calloc(TSIZE, sizeof(float));
    g->tpr = (float *)calloc(TSIZE, sizeof(float));
    g->tp_rng = 0x7a9e3c15u; g->tp_speed = 1.0f;
    g->cl = (float *)calloc(CSIZE, sizeof(float));
    g->cr = (float *)calloc(CSIZE, sizeof(float));
    g->gl = (float *)calloc(GSIZE, sizeof(float));
    g->gr = (float *)calloc(GSIZE, sizeof(float));
    g->rb = (float *)calloc(RB * 2, sizeof(float));
    g->p[P_ON] = 1; g->p[P_INGAIN] = 1; g->p[P_OUTGAIN] = 1; g->p[P_TRAILS] = 1; g->p[P_BALANCE] = 0.5f; g->p[P_WIDTH_OUT] = 1;
    g->p[P_CMP_THR] = -20; g->p[P_CMP_RATIO] = 4; g->p[P_CMP_ATK] = 0.01f; g->p[P_CMP_REL] = 0.2f; g->p[P_CMP_MIX] = 1;
    g->p[P_CMP_SWELL] = 0.5f; g->p[P_AMP_BASS] = g->p[P_AMP_MID] = g->p[P_AMP_TREBLE] = 0.5f; g->p[P_AMP_LEVEL] = 1;
    g->p[P_DLY_TIME] = 0.375f; g->p[P_DLY_FB] = 0.4f; g->p[P_DLY_MIX] = 0.3f; g->p[P_DLY_WIDTH] = 1;
    g->p[P_DLY_HICUT] = 8000; g->p[P_DLY_LOCUT] = 80; g->p[P_DLY_MODRATE] = 0.5f; g->p[P_DLY_TYPE] = DLY_DIGITAL;
    g->p[P_REV_LOCUT] = 20; g->p[P_MOD_RATE] = 1;
    g->on_s = 1; g->in_s = 1; g->out_s = 1;
    g->pdry_s = 1; g->bal_a_s = g->bal_b_s = 1; g->width_s = 1; g->cmp_swell_g = 1; g->cmp_mix_s = 1;
    g->rnd = 0x9E3779B9u;
    g->cfade = g->cfade_t = 1.0f;
    g->ratio = 1.0; g->rbase = 1.0; g->priming = 1; g->target = 512;
    g->cap_fmt_req = g->pend_fmt = 2; g->cap_rate_req = g->pend_rate = sr;
    for (int k = 0; k < 4; k++) g->cab[k].key[0] = -1;
    memcpy(g->pu, g->p, sizeof(g->pu));
    g->mute_s = 1.0f;
    for (int c = 0; c < 2; c++) { bq_design(&g->tun_lp[c], BQ_LP, 4000.0f, 0.7071f, 0, (float)sr); }
    g->amp_pre.key[0] = g->amp_bass.key[0] = g->amp_mid.key[0] = g->amp_treb.key[0] = -1;
    pthread_mutex_init(&g->lock, NULL);
    pthread_mutex_init(&g->nx_lock, NULL);
    pthread_mutex_init(&g->ir_lock, NULL);
    ir_init(g);
    g->ord_cur = -1; g->ord_prev = -1;
    for (int k = 0; k < 6; k++) g->eq[k].key[0] = -1;
    return g;
}

API void eng_set_params(Eng *g, const float *p) {
    pthread_mutex_lock(&g->lock);
    memcpy(g->pu, p, sizeof(float) * P_COUNT);
    pthread_mutex_unlock(&g->lock);
}

/* PLAY page: target 0..4 = CMP, AMP, MOD, DLY, REV; x = left/right (-1..1) on that effect, y = up/down
 * (-1..1) on the filter at the end of the chain. Every other target glides back to 0. */
API void eng_perf(Eng *g, int target, float x, float y) {
    g->pw_on = 0;
    for (int k = 0; k < NTARGET; k++) g->perf_x_t[k] = k == target ? clampf(x, -1, 1) : 0.0f;
    g->perf_y_t = clampf(y, -1, 1);
}

/* PLAY page moves, run by the engine: want = 0..1 for up, down, left, right; direct (bit per direction) =
 * follow the value (pedal, joystick), otherwise go there in rise / fall seconds (held arrow / let go). */
API void eng_perf_move(Eng *g, int target, const float *want, int direct, float rise, float fall) {
    for (int d = 0; d < 4; d++) { g->pw_want[d] = clampf(want[d], 0, 1); g->pw_direct[d] = (direct >> d) & 1; }
    g->pw_target = target < 0 ? 0 : target >= NTARGET ? NTARGET - 1 : target;
    g->pw_rise = fmaxf(rise, 0.01f); g->pw_fall = fmaxf(fall, 0.01f);
    g->pw_on = 1;
}

/* the moves as they are now (up, down, left, right), for the screen */
API void eng_perf_amounts(Eng *g, float *out) { for (int d = 0; d < 4; d++) out[d] = g->pw_amt[d]; }

/* the last n output frames, interleaved L R (n <= SCOPE); returns n */
API int eng_scope(Eng *g, float *out, int n) {
    if (n > SCOPE) n = SCOPE;
    unsigned w = g->scope_w;
    for (int i = 0; i < n; i++) {
        unsigned k = (w - (unsigned)n + (unsigned)i) & (SCOPE - 1);
        out[2 * i] = g->scope[2 * k]; out[2 * i + 1] = g->scope[2 * k + 1];
    }
    return n;
}

/* tuner: on = collect the input; mute = silence the output while tuning */
API void eng_tuner(Eng *g, int on, int mute) {
    if (on && !g->tun_on) { memset(g->tun_buf, 0, sizeof(g->tun_buf)); bq_reset(&g->tun_lp[0]); bq_reset(&g->tun_lp[1]); }
    g->tun_mute = on && mute;
    g->tun_on = on;
}

/* the last n tuner samples (12 kHz, mono); returns the sample rate */
API int eng_tuner_read(Eng *g, float *out, int n) {
    if (n > TUNE_N) n = TUNE_N;
    unsigned w = g->tun_w;
    for (int i = 0; i < n; i++) out[i] = g->tun_buf[(w - (unsigned)n + (unsigned)i) & (TUNE_N - 1)];
    return g->sr / 4;
}

static void clear_tails(Eng *g) {
    memset(g->sp_dly, 0, sizeof(g->sp_dly)); memset(g->sp_rev, 0, sizeof(g->sp_rev));
    for (int k = 0; k < 2; k++) {
        Dly *D = &g->dx[k];
        D->dly_prev = 0; g->rx[k].rev_prev = 0;
        memset(D->dl, 0, DSIZE * sizeof(float));
        memset(D->dr, 0, DSIZE * sizeof(float));
        for (int c = 0; c < 2; c++) for (int j = 0; j < 3; j++) line_clear(&D->dif[c][j]);
        memset(D->dps, 0, sizeof(D->dps));
        rv_clear(&g->rx[k].rv);
    }
    memset(g->cl, 0, CSIZE * sizeof(float));
    memset(g->cr, 0, CSIZE * sizeof(float));
}

static void reset_states(Eng *g) {
    memset(g->tpl, 0, TSIZE * sizeof(float)); memset(g->tpr, 0, TSIZE * sizeof(float));
    bq_reset(&g->tp_bump); bq_reset(&g->tp_lp);
    memset(g->tp_ps[0].buf, 0, sizeof(g->tp_ps[0].buf)); memset(g->tp_ps[1].buf, 0, sizeof(g->tp_ps[1].buf));
    memset(g->tp_dc_x, 0, sizeof(g->tp_dc_x)); memset(g->tp_dc_y, 0, sizeof(g->tp_dc_y)); memset(g->tp_dark, 0, sizeof(g->tp_dark));
    g->tp_denv = g->tp_drop = 0; g->tp_dleft = 0;
    memset(g->ef_s1, 0, sizeof(g->ef_s1)); memset(g->ef_s2, 0, sizeof(g->ef_s2)); g->ef_g = 0; g->ef_lf = 0; g->ef_amt = 0; g->ef_pk = 0;
    clear_tails(g);
    Biquad *bs[] = {&g->dx[0].lp, &g->dx[0].hp, &g->dx[1].lp, &g->dx[1].hp, &g->amp_pre, &g->amp_bass, &g->amp_mid, &g->amp_treb, &g->cab[0], &g->cab[1], &g->cab[2], &g->cab[3],
                    &g->eq[0], &g->eq[1], &g->eq[2], &g->eq[3], &g->eq[4], &g->eq[5]};
    for (unsigned k = 0; k < sizeof(bs) / sizeof(bs[0]); k++) bq_reset(bs[k]);
    memset(g->ph_x, 0, sizeof(g->ph_x)); memset(g->ph_y, 0, sizeof(g->ph_y));
    g->ph_fb[0] = g->ph_fb[1] = g->fl_fb[0] = g->fl_fb[1] = 0;
    for (int k = 0; k < 2; k++) { g->dx[k].tone_z[0] = g->dx[k].tone_z[1] = 0; g->dx[k].dcur[0] = g->dx[k].dcur[1] = -1; }
    memset(g->amp_hp, 0, sizeof(g->amp_hp)); memset(g->amp_lp1, 0, sizeof(g->amp_lp1));
    memset(g->amp_hp2, 0, sizeof(g->amp_hp2)); memset(g->amp_dc, 0, sizeof(g->amp_dc));
    g->cmp_gr = g->cmp_env = g->cmp_rms = 0;
    memset(g->gl, 0, GSIZE * sizeof(float)); memset(g->gr, 0, GSIZE * sizeof(float));
}

API void eng_clear(Eng *g) {
    pthread_mutex_lock(&g->lock);
    clear_tails(g);
    pthread_mutex_unlock(&g->lock);
}


/* ---------------------------------------------------------------- switching without clicks */
static inline float scurve(float x) { return x * x * (3.0f - 2.0f * x); }

/* One block of a section's fade. While `cur` differs from `target` the effect fades out; once silent at the
 * end of a block it changes over (the section's own code clears its state as before) and fades in.
 * Fills gs[] with the S-curve gain. Off (key 0) is never processed, so it changes over at once. */
static void xf_run(XF *x, int target, int n, float step, float *gs) {
    if (x->cur == 0) x->pos = 0;
    float pos = x->pos;
    for (int i = 0; i < n; i++) {
        if (x->cur != target) { pos -= step; if (pos < 0) pos = 0; }
        else { pos += step; if (pos > 1) pos = 1; }
        gs[i] = scurve(pos);
    }
    x->pos = pos;
    if (x->cur != target && pos <= 0) x->cur = target;
}
static inline float xf_step(Eng *g, float ms) { return 1.0f / (ms * 0.001f * g->sr); }

/* out = dry + (effect - dry) * gain; skipped when the gain is 1 for the whole block */
static void xf_mix(const float *gs, const float *dl, const float *dr, float *L, float *R, int n) {
    if (gs[0] >= 1.0f && gs[n - 1] >= 1.0f) return;
    for (int i = 0; i < n; i++) { L[i] = dl[i] + (L[i] - dl[i]) * gs[i]; R[i] = dr[i] + (R[i] - dr[i]) * gs[i]; }
}

/* Delay or reverb, with spillover. key: 0 = off, else the type (delay: type*8 + mode).
 * Switched off: the input closes over `in_ms`, the effect keeps running on what it has; it stops when its
 * output has stayed under -90 dB for `hold` samples (a never-ending tail fades out over 1 s after 20 s).
 * On again with the same key: the input opens again, nothing is cleared. Another key: crossfade. */
static void spill_block(Eng *g, Spill *s, int target, float *L, float *R, int n, int wet_only, int is_rev,
                        float in_ms, float x_ms, int hold, const float *gate) {
    int cur = s->xf.cur;
    if (cur == 0 && target == 0) { if (wet_only) { memset(L, 0, n * 4); memset(R, 0, n * 4); } return; }
    int spilling = cur != 0 && target == 0;
    float istep = xf_step(g, in_ms);
    float pin = s->pin;
    if (cur == 0) { s->pin = pin = 0.0f; s->tg = 1.0f; }   /* a new effect also gets its input faded in */
    /* gates: the input (XI) and the crossfade (XG) */
    if (spilling) {
        for (int i = 0; i < n; i++) { pin -= istep; if (pin < 0) pin = 0; g->XI[i] = scurve(pin); g->XG[i] = 1.0f; }
    } else {
        for (int i = 0; i < n; i++) { pin += istep; if (pin > 1) pin = 1; g->XI[i] = scurve(pin); }
        xf_run(&s->xf, target, n, xf_step(g, x_ms), g->XG);
        if (s->xf.cur != cur && s->xf.cur != 0) pin = 0;          /* changed over: open the input from zero */
    }
    s->pin = pin;
    int run = cur;                                               /* this block runs the key it started with */
    if (run == 0) { if (wet_only) { memset(L, 0, n * 4); memset(R, 0, n * 4); } return; }
    memcpy(g->TL, L, n * 4); memcpy(g->TR, R, n * 4);
    if (gate) for (int i = 0; i < n; i++) g->XI[i] *= gate[i];     /* routing change: the input follows the fade too */
    for (int i = 0; i < n; i++) { L[i] *= g->XI[i]; R[i] *= g->XI[i]; }
    if (is_rev) reverb_block(g, L, R, n, wet_only, run);
    else delay_block(g, L, R, n, wet_only, run / 8, run % 8);
    float pk = 0;
    if (spilling && pin <= 0) for (int i = 0; i < n; i++) pk = fmaxf(pk, fmaxf(fabsf(L[i]), fabsf(R[i])));
    /* out = in * (1 - gin) + effect(in * gin), then the crossfade, then the tail fade */
    float tg = s->tg, tstep = 1.0f / g->sr;
    for (int i = 0; i < n; i++) {
        float gi = g->XI[i], gx = g->XG[i];
        if (spilling && s->kill) { tg -= 50.0f * tstep; if (tg < 0) tg = 0; }          /* 20 ms: make room */
        else if (spilling && s->tail_n > 20 * g->sr) { tg -= tstep; if (tg < 0) tg = 0; }
        float dl = wet_only ? 0.0f : g->TL[i], dr = wet_only ? 0.0f : g->TR[i];
        float yl = (wet_only ? 0.0f : g->TL[i] * (1.0f - gi)) + L[i], yr = (wet_only ? 0.0f : g->TR[i] * (1.0f - gi)) + R[i];
        L[i] = dl + (yl - dl) * gx * tg;
        R[i] = dr + (yr - dr) * gx * tg;
    }
    s->tg = tg;
    if (spilling) {
        s->tail_n += n;
        if (pin <= 0) { if (pk < 3.2e-5f) s->quiet += n; else s->quiet = 0; }
        if ((pin <= 0 && s->quiet > hold) || tg <= 0) {       /* the tail is over: really off */
            s->xf.cur = 0; s->xf.pos = 0; s->quiet = 0; s->tail_n = 0; s->tg = 1; s->kill = 0;
            if (is_rev) g->RI->rev_prev = 0; else g->D->dly_prev = 0;
        }
    } else { s->quiet = 0; s->tail_n = 0; s->tg = 1; }
}

static inline float dry_of(float mix) { return mix < 0.5f ? 1.0f : 2.0f * (1.0f - mix); }

/* 1.8.0: delay or reverb with two instances. A new type (or delay mode) starts at once on the free instance,
 * while the old one closes its input and rings out (spillover). If the free one is still ringing from an
 * earlier change, it fades out in 20 ms first (the old type keeps playing meanwhile). */
static void spill_pair(Eng *g, int is_rev, int target, float *L, float *R, int n, int wet_only,
                       float in_ms, float x_ms, int hold, const float *gate) {
    Spill *S = is_rev ? g->sp_rev : g->sp_dly;
    int *ap = is_rev ? &g->rev_a : &g->dly_a;
    int A = *ap, O = 1 - A;
    int cur = S[A].xf.cur;
    if (target != 0 && cur != 0 && target != cur) {
        if (S[O].xf.cur == 0) {                         /* hand over: A rings out, O starts the new type */
            *ap = O; int t = A; A = O; O = t;
        } else {
            S[O].kill = 1;
            target = cur;                               /* wait for O to be free */
        }
    }
    float IL[MAXBLOCK], IR[MAXBLOCK];
    int other = S[O].xf.cur != 0;
    if (other) { memcpy(IL, L, n * 4); memcpy(IR, R, n * 4); }
    if (is_rev) g->RI = &g->rx[A]; else g->D = &g->dx[A];
    spill_block(g, &S[A], target, L, R, n, wet_only, is_rev, in_ms, x_ms, hold, gate);
    if (other) {                                        /* the old one rings out, its input closing */
        if (is_rev) g->RI = &g->rx[O]; else g->D = &g->dx[O];
        float JL[MAXBLOCK], JR[MAXBLOCK];
        if (!wet_only) { memcpy(JL, IL, n * 4); memcpy(JR, IR, n * 4); }
        spill_block(g, &S[O], 0, IL, IR, n, wet_only, is_rev, in_ms, x_ms, hold, gate);
        if (wet_only) for (int i = 0; i < n; i++) { L[i] += IL[i]; R[i] += IR[i]; }
        else      /* old one's whole output (its dry part included) + what the new one adds: no jump at the hand-over */
            for (int i = 0; i < n; i++) { L[i] = IL[i] + (L[i] - JL[i]); R[i] = IR[i] + (R[i] - JR[i]); }
        if (is_rev) g->RI = &g->rx[A]; else g->D = &g->dx[A];
    }
}

/* PLAY gestures on the settings of the target effect. x > 0 = right, x < 0 = left; all moves stay in range. */
static void perf_apply(Eng *g) {
    float *p = g->p;
    float x;
    x = g->perf_x[0];                       /* CMP: more / less compression */
    if (fabsf(x) > 1e-4f) {
        if (x > 0) { p[P_CMP_THR] = clampf(p[P_CMP_THR] - 30.0f * x, -60, 0); p[P_CMP_RATIO] = clampf(p[P_CMP_RATIO] * (1.0f + 4.0f * x), 1, 20); }
        else { float a = -x; p[P_CMP_THR] = p[P_CMP_THR] + (0.0f - p[P_CMP_THR]) * a; p[P_CMP_RATIO] = 1.0f + (p[P_CMP_RATIO] - 1.0f) * (1.0f - a); }
    }
    x = g->perf_x[1];                       /* AMP: more / less gain */
    if (fabsf(x) > 1e-4f) p[P_AMP_GAIN] = x > 0 ? p[P_AMP_GAIN] + (1.0f - p[P_AMP_GAIN]) * x : p[P_AMP_GAIN] * (1.0f + x);
    x = g->perf_x[2];                       /* MOD: faster and deeper / slower */
    if (fabsf(x) > 1e-4f) {
        p[P_MOD_RATE] = clampf(p[P_MOD_RATE] * exp2f(2.0f * x), 0.05f, 20.0f);
        if (x > 0) p[P_MOD_DEPTH] = p[P_MOD_DEPTH] + (1.0f - p[P_MOD_DEPTH]) * 0.6f * x;
    }
    x = g->perf_x[3];                       /* DLY: feedback up (to the edge of self-oscillation) / down */
    if (fabsf(x) > 1e-4f) p[P_DLY_FB] = x > 0 ? p[P_DLY_FB] + (0.99f - p[P_DLY_FB]) * x : p[P_DLY_FB] * (1.0f + x);
    x = g->perf_x[4];                       /* REV: longer tail and more mix (bloom) / less mix */
    if (fabsf(x) > 1e-4f) {
        if (x > 0) { p[P_REV_DECAY] = p[P_REV_DECAY] + (0.97f - p[P_REV_DECAY]) * x; p[P_REV_MIX] = p[P_REV_MIX] + (0.85f - p[P_REV_MIX]) * x * 0.7f; }
        else p[P_REV_MIX] = p[P_REV_MIX] * (1.0f + x);
    }
}

/* performance filter after the whole chain: y < 0 low-pass (20 kHz down to 200 Hz), y > 0 high-pass (20 Hz up to
 * 2 kHz), no resonance. Two zero-delay state-variable filters in series, always both running while the gesture is away from
 * rest (the one not in use sits at its open end, so it is transparent): no switching, no clicks. The cutoffs
 * follow the smoothed gesture every 8 samples. At rest the filters are skipped; on the way back in, the
 * low-pass starts from the current sample, so it does not jump from zero. */
static inline float svf(float *ic1, float *ic2, float x, float a1, float a2, float a3, float k, int hp) {
    float v3 = x - *ic2;
    float v1 = a1 * *ic1 + a2 * v3;
    float v2 = *ic2 + a2 * *ic1 + a3 * v3;
    *ic1 = 2.0f * v1 - *ic1; *ic2 = 2.0f * v2 - *ic2;
    return hp ? x - k * v1 - v2 : v2;
}

static void perf_filter(Eng *g, float *L, float *R, int n, float y0, float y1) {
    int rest = fabsf(y0) < 0.001f && fabsf(y1) < 0.001f;
    if (rest && g->pf_mix <= 0.0f) { g->pf_on = 0; return; }
    if (!g->pf_on) {
        memset(g->pf_ic1, 0, sizeof(g->pf_ic1)); memset(g->pf_ic2, 0, sizeof(g->pf_ic2));
        g->pf_ic2[0][0] = L[0]; g->pf_ic2[0][1] = R[0];
        g->pf_on = 1;
    }
    const float k = 1.4142f;                /* no resonance (Q 0.707): a resonant peak sweeping back gave a small bump */
    float sr = (float)g->sr;
    float la1 = 1, la2 = 0, la3 = 0, ha1 = 1, ha2 = 0, ha3 = 0;
    /* even at rest the two filters shift the phase a little (most near 20 kHz): taking them out of the path at
     * once would jump. So the filtered sound and the plain sound crossfade over 20 ms, both ways. */
    float mix = g->pf_mix, mstep = 1.0f / (0.020f * sr), mt = rest ? 0.0f : 1.0f;
    for (int i = 0; i < n; i++) {
        if ((i & 7) == 0) {
            float y = y0 + (y1 - y0) * (float)i / (float)n;
            float fl = y < 0 ? 20000.0f * powf(0.01f, -y) : 20000.0f;
            float fh = y > 0 ? 20.0f * powf(100.0f, y) : 20.0f;
            fl = clampf(fl, 20.0f, 0.45f * sr);
            float gl = tanf(PI_F * fl / sr), gh = tanf(PI_F * fh / sr);
            la1 = 1.0f / (1.0f + gl * (gl + k)); la2 = gl * la1; la3 = gl * la2;
            ha1 = 1.0f / (1.0f + gh * (gh + k)); ha2 = gh * ha1; ha3 = gh * ha2;
        }
        float l = svf(&g->pf_ic1[0][0], &g->pf_ic2[0][0], L[i], la1, la2, la3, k, 0);
        float r = svf(&g->pf_ic1[0][1], &g->pf_ic2[0][1], R[i], la1, la2, la3, k, 0);
        l = svf(&g->pf_ic1[1][0], &g->pf_ic2[1][0], l, ha1, ha2, ha3, k, 1);
        r = svf(&g->pf_ic1[1][1], &g->pf_ic2[1][1], r, ha1, ha2, ha3, k, 1);
        if (mix < mt) { mix += mstep; if (mix > mt) mix = mt; } else if (mix > mt) { mix -= mstep; if (mix < mt) mix = mt; }
        float w = mix * mix * (3.0f - 2.0f * mix);
        L[i] += (l - L[i]) * w; R[i] += (r - R[i]) * w;
    }
    g->pf_mix = mix;
}

/* ---------------------------------------------------------------- EQ (1.7.0) */
static void eq_block(Eng *g, float *L, float *R, int n) {
    const float *p = g->p;
    float sr = (float)g->sr, q = clampf(p[P_EQ_Q], 0.3f, 4.0f);
    float lc = clampf(p[P_EQ_LCUT], 20, 1000), hc = clampf(p[P_EQ_HCUT], 1000, 20000);
    int use_lc = lc > 20.5f, use_hc = hc < 19999.0f;
    bq_design(&g->eq[0], BQ_HP, lc, 0.707f, 0, sr);
    bq_design(&g->eq[1], BQ_LSHELF, clampf(p[P_EQ_LOWF], 30, 600), 0.7f, clampf(p[P_EQ_LOW], -15, 15), sr);
    bq_design(&g->eq[2], BQ_PEAK, clampf(p[P_EQ_LMIDF], 100, 3000), q, clampf(p[P_EQ_LMID], -15, 15), sr);
    bq_design(&g->eq[3], BQ_PEAK, clampf(p[P_EQ_HMIDF], 500, 10000), q, clampf(p[P_EQ_HMID], -15, 15), sr);
    bq_design(&g->eq[4], BQ_HSHELF, clampf(p[P_EQ_HIGHF], 1500, 16000), 0.7f, clampf(p[P_EQ_HIGH], -15, 15), sr);
    bq_design(&g->eq[5], BQ_LP, hc, 0.707f, 0, sr);
    float *ch[2] = {L, R};
    for (int c = 0; c < 2; c++) {
        float *x = ch[c];
        for (int i = 0; i < n; i++) {
            float y = x[i];
            if (use_lc) y = bq_run(&g->eq[0], c, y);
            for (int k = 1; k < 5; k++) y = bq_run(&g->eq[k], c, y);
            if (use_hc) y = bq_run(&g->eq[5], c, y);
            x[i] = y;
        }
    }
}

/* chain order (1.7.0): 6 digits base 6, first block in the lowest digit; 0 or anything that is not a
 * full order = the usual one: COMP, AMP, EQ, MOD, DELAY, REVERB */
static void order_decode(int code, int *ord) {
    static const int def[NBLOCK] = {B_CMP, B_AMP, B_EQ, B_MOD, B_DLY, B_REV};
    int seen = 0, c = code;
    for (int k = 0; k < NBLOCK; k++) { ord[k] = c % NBLOCK; c /= NBLOCK; seen |= 1 << ord[k]; }
    if (code <= 0 || seen != (1 << NBLOCK) - 1) memcpy(ord, def, sizeof(def));
}

/* 1.10.1: the full chain from an order key (6 blocks, then FILTER and TAPE put in their places) */
static void order_full(int key, int *ord) {
    int ord6[NBLOCK], ord7[NBLOCK + 1];
    order_decode(key / 9 / 8, ord6);
    for (int k = 0, j = 0; k <= NBLOCK; k++) ord7[k] = k == (key / 9) % 8 ? B_FLT : ord6[j++];
    for (int k = 0, j = 0; k <= NBLOCK + 1; k++) ord[k] = k == key % 9 ? B_TAPE : ord7[j++];
}

/* 1.10.1: for each block, what plays before it: only the blocks that are on count, and delay + reverb
 * are one unit when they run side by side. Two orders with the same value for a block feed it the same. */
static long long order_sigs(int key, const int *act, int side, long long *sig) {
    int ord[NBLOCK + 2]; order_full(key, ord);
    long long v = 0; int space = -1;
    for (int oi = 0; oi <= NBLOCK + 1; oi++) {
        int b = ord[oi], sp = side && (b == B_DLY || b == B_REV);
        if (sp && space >= 0) { sig[b] = sig[space]; continue; }
        sig[b] = v;
        int on = sp ? (act[B_DLY] || act[B_REV]) : act[b];
        if (sp) space = b;
        if (on) v = v * 10 + (sp ? B_DLY : b) + 1;
    }
    return v;
}

/* 1.8.1: settings that are a choice (types, modes, order, files) change at once (their blocks crossfade);
 * every other setting glides to its new value (time constant 7 ms: about 20 ms to get there) */
static int param_is_choice(int k) {
    switch (k) {
    case P_ON: case P_ROUTE: case P_TRAILS: case P_FREEZE: case P_ROUTING: case P_CMP_TYPE: case P_AMP_TYPE:
    case P_AMP_CAB: case P_MOD_TYPE: case P_DLY_TYPE: case P_DLY_MODE: case P_REV_TYPE: case P_AMP_MODEL:
    case P_GL_EVENTS: case P_GL_TRIG: case P_AMP_IR: case P_EQ_TYPE: case P_ORDER: case P_REV_SHIFT: case P_EF_MODE: case P_FLT_TYPE: case P_FLT_POS: case P_TP_TYPE: case P_TP_POS:
        return 1;
    default: return 0;
    }
}
static int params_moving(const Eng *g) {
    if (!g->ps_init) return 0;
    for (int k = 0; k < P_COUNT; k++)
        if (!param_is_choice(k) && fabsf(g->pu[k] - g->ps[k]) > 1e-4f * (1.0f + fabsf(g->pu[k]))) return 1;
    return 0;
}
static void params_smooth(Eng *g, int n) {
    if (!g->ps_init) { memcpy(g->ps, g->pu, sizeof(g->ps)); g->ps_init = 1; return; }
    float a = 1.0f - expf(-(float)n / (0.007f * (float)g->sr));
    for (int k = 0; k < P_COUNT; k++) {
        float t = g->pu[k];
        if (param_is_choice(k)) g->ps[k] = t;
        else { float v = g->ps[k] + (t - g->ps[k]) * a; g->ps[k] = fabsf(t - v) <= 1e-5f * (1.0f + fabsf(t)) ? t : v; }
    }
}

static void fx_core(Eng *g, float *L, float *R, int n);
/* while settings glide, the block is cut into pieces of 32 samples, so each step is tiny */
static void fx_block(Eng *g, float *L, float *R, int n) {
    if (n <= 32 || !params_moving(g)) { fx_core(g, L, R, n); return; }
    for (int i = 0; i < n; i += 32) fx_core(g, L + i, R + i, n - i < 32 ? n - i : 32);
}

static void fx_core(Eng *g, float *L, float *R, int n) {
    /* PLAY moves: ramps here, every block; the shape is an S-curve, so a move starts and ends softly */
    if (g->pw_on) {
        float dt = (float)n / (float)g->sr, fol = 1.0f - expf(-dt / 0.015f);
        float sh[4];
        for (int d = 0; d < 4; d++) {
            float w = g->pw_want[d], a = g->pw_amt[d];
            if (g->pw_direct[d]) a += (w - a) * fol;
            else if (w > a) { a += dt / g->pw_rise; if (a > w) a = w; }
            else { a -= dt / g->pw_fall; if (a < w) a = w; }
            if (fabsf(a) < 1e-6f) a = 0.0f;
            g->pw_amt[d] = a;
            sh[d] = g->pw_direct[d] ? a : a * a * (3.0f - 2.0f * a);
        }
        float x = sh[3] - sh[2], y = sh[0] - sh[1];
        for (int k = 0; k < NTARGET; k++) g->perf_x_t[k] = k == g->pw_target ? x : 0.0f;
        g->perf_y_t = y;
    }
    /* settings for this block = the app's settings + the PLAY gestures (lightly smoothed: target changes
     * and pedal steps; the moves above are already smooth) */
    float pc = 1.0f - expf(-(float)n / (0.012f * (float)g->sr));
    for (int k = 0; k < NTARGET; k++) {
        g->perf_x[k] += (g->perf_x_t[k] - g->perf_x[k]) * pc;
        if (fabsf(g->perf_x[k]) < 1e-5f && g->perf_x_t[k] == 0.0f) g->perf_x[k] = 0.0f;
    }
    float pf_y0 = g->perf_y;
    g->perf_y += (g->perf_y_t - g->perf_y) * pc;
    if (fabsf(g->perf_y) < 1e-5f && g->perf_y_t == 0.0f) g->perf_y = 0.0f;
    params_smooth(g, n);
    memcpy(g->p, g->ps, sizeof(g->p));
    perf_apply(g);
    const float *p = g->p;
    float sr = (float)g->sr;
    /* input routing and gain */
    int route = (int)p[P_ROUTE];
    float gi0 = g->in_s, gi1 = p[P_INGAIN];
    g->in_s = gi1;
    float pk0 = 0, pk1 = 0;
    float cf = g->cfade, cf_t = g->cfade_t;                    /* fade position 0..1, gain = S-curve */
    float cf_step = 1.0f / ((cf_t < cf ? 0.015f : 0.020f) * sr);   /* 15 ms out, 20 ms in */
    for (int i = 0; i < n; i++) {
        if (cf < cf_t) { cf += cf_step; if (cf > cf_t) cf = cf_t; }
        else if (cf > cf_t) { cf -= cf_step; if (cf < cf_t) cf = cf_t; }
        float gi = (gi0 + (gi1 - gi0) * (i + 1) / n) * (cf * cf * (3.0f - 2.0f * cf));
        float l = L[i], r = R[i];
        if (route == ROUTE_L) r = l; else if (route == ROUTE_R) l = r;
        else if (route == ROUTE_SUM) { l = r = 0.5f * (l + r); }
        l *= gi; r *= gi;
        L[i] = l; R[i] = r;
        float al = fabsf(l), ar = fabsf(r);
        if (al > pk0) pk0 = al;
        if (ar > pk1) pk1 = ar;
    }
    g->cfade = cf;
    if (g->tun_on) {                        /* tuner: mono input, low-pass 4 kHz (4th order), every 4th sample */
        unsigned w = g->tun_w;
        float tpk = g->tun_pk * 0.95f;
        for (int i = 0; i < n; i++) {
            float m = 0.5f * (L[i] + R[i]);
            m = bq_run(&g->tun_lp[1], 0, bq_run(&g->tun_lp[0], 0, m));
            if (++g->tun_ph >= 4) {
                g->tun_ph = 0;
                g->tun_buf[w & (TUNE_N - 1)] = m; w++;
                if (fabsf(m) > tpk) tpk = fabsf(m);
            }
        }
        g->tun_w = w; g->tun_pk = tpk;
    }
    g->in_pk[0] = fmaxf(g->in_pk[0] * 0.9f, pk0);
    g->in_pk[1] = fmaxf(g->in_pk[1] * 0.9f, pk1);

    /* chain on/off: the input to the chain fades out, the dry signal fades in.
     * With trails the delay and reverb tails keep playing after bypass. */
    float on_t = p[P_ON] > 0.5f ? 1.0f : 0.0f;
    float ramp = 1.0f - expf(-1.0f / (0.012f * sr));
    float fr_t = p[P_FREEZE] > 0.5f ? 1.0f : 0.0f, fr_ramp = 1.0f - expf(-1.0f / (0.03f * sr));
    float on_s = g->on_s, frz = g->frz_s;
    for (int i = 0; i < n; i++) {
        on_s += (on_t - on_s) * ramp;
        frz += (fr_t - frz) * fr_ramp;
        g->FRZ[i] = frz > 0.999f ? 1.0f : frz;
        g->ON[i] = on_s;
        g->DL[i] = L[i]; g->DR[i] = R[i];
        L[i] *= on_s; R[i] *= on_s;
    }
    g->on_s = on_s; g->frz_s = frz;
    int trails = p[P_TRAILS] > 0.5f;
    if (!trails && on_s < 1e-4f && on_t < 0.5f) {
        if (!g->cleared) { clear_tails(g); g->cleared = 1; }
        for (int i = 0; i < n; i++) { L[i] = R[i] = 0; }
    } else {
        g->cleared = 0;
        /* COMP, AMP (type and cabinet), MOD: crossfade on any change of type */
        int k_cmp = (int)p[P_CMP_TYPE], k_amp = (int)p[P_AMP_TYPE], k_mod = (int)p[P_MOD_TYPE];
        if (k_amp) k_amp = k_amp * 8 + (int)clampf(p[P_AMP_CAB], 0, 5);
        if (k_amp / 8 == AMP_NEURAL) k_amp |= ((int)clampf(p[P_AMP_MODEL], 0, 65535)) << 8;   /* new model = crossfade */
        if (k_amp && k_amp % 8 == CAB_IR) k_amp |= ((int)clampf(p[P_AMP_IR], 0, 127)) << 24;  /* new IR = crossfade */
        int k_dly = (int)p[P_DLY_TYPE], k_rev = (int)p[P_REV_TYPE];
        if (k_dly) k_dly = k_dly * 8 + (k_dly == DLY_DUAL ? 0 : (int)clampf(p[P_DLY_MODE], 0, 2));
        int k_eq = p[P_EQ_TYPE] > 0.5f ? 1 : 0;
        /* chain order (1.7.0): a change fades the chain to the dry sound and back.
         * 1.10.1: 10 ms each way; the fade is also put at the input of every block that is on and now gets a
         * different signal, so when the order changes over no block (no delay, reverb, chorus or tape line) gets
         * a jump at its input: no click then, and none later when an echo plays back that moment. A new order that
         * changes nothing for the blocks that are on (a block that is off moved) is taken at once, with no fade. */
        int fpos = (int)clampf(p[P_FLT_POS], 0, NBLOCK);
        int tpos = (int)clampf(p[P_TP_POS], 0, NBLOCK + 1);
        int ord_t = ((int)clampf(p[P_ORDER], 0, 46655) * 8 + fpos) * 9 + tpos;   /* 1.9.0 FILTER and 1.10.0 TAPE positions */
        if (g->ord_cur < 0) { g->ord_cur = ord_t; g->ord_pos = 1; }
        int k_flt = (int)p[P_FLT_TYPE] == FLT_ENV ? 1 : 0;
        int k_tape = (int)clampf(p[P_TP_TYPE], 0, 3);
        int act[NBLOCK + 2];                       /* 1.10.1: blocks that are on (or still fading out) */
        act[B_CMP] = k_cmp || g->xf_cmp.cur; act[B_EQ] = k_eq || g->xf_eq.cur; act[B_AMP] = k_amp || g->xf_amp.cur;
        act[B_MOD] = k_mod || g->xf_mod.cur; act[B_FLT] = k_flt || g->xf_flt.cur; act[B_TAPE] = k_tape || g->xf_tape.cur;
        act[B_DLY] = k_dly || g->sp_dly[0].xf.cur || g->sp_dly[1].xf.cur;
        act[B_REV] = k_rev || g->sp_rev[0].xf.cur || g->sp_rev[1].xf.cur;
        int side = g->xf_route.cur > 1 || (int)p[P_ROUTING] != ROUTING_SERIAL;
        long long sg_cur[NBLOCK + 2], sg_oth[NBLOCK + 2];
        if (side) { int a = act[B_DLY] || act[B_REV]; act[B_DLY] = act[B_REV] = a; }
        int fz[NBLOCK + 2] = {0};                  /* blocks whose input fades: only blocks that are on and fed differently */
        int fany = 0;
        if (g->ord_cur != ord_t) {                 /* a new order that feeds every block the same: take it at once */
            fany = order_sigs(g->ord_cur, act, side, sg_cur) != order_sigs(ord_t, act, side, sg_oth);
            for (int b = 0; b < NBLOCK + 2; b++) fany |= act[b] && sg_cur[b] != sg_oth[b];
            if (!fany) { if (g->ord_pos >= 1) g->ord_prev = ord_t; g->ord_cur = ord_t; }
        }
        float og[MAXBLOCK], CL[MAXBLOCK], CR[MAXBLOCK];
        {
            /* 1.10.1: the order changes over only at the start of a buffer that the fade has fully closed
             * (it used to change in the buffer where the fade reached zero, part of which was still open: a click) */
            if (g->ord_cur != ord_t && g->ord_pos <= 0) { g->ord_prev = g->ord_cur; g->ord_cur = ord_t; }
            float pos = g->ord_pos, st = xf_step(g, 10.0f);          /* 1.10.1: 10 ms each way (was 15) */
            for (int i = 0; i < n; i++) {
                if (g->ord_cur != ord_t) { pos -= st; if (pos < 0) pos = 0; } else { pos += st; if (pos > 1) pos = 1; }
                og[i] = scurve(pos);
            }
            g->ord_pos = pos;
        }
        int ordc = !(og[0] >= 1.0f && og[n - 1] >= 1.0f);
        if (ordc) {
            int oth = g->ord_cur != ord_t ? ord_t : g->ord_prev;
            if (oth < 0) oth = g->ord_cur;
            fany = order_sigs(g->ord_cur, act, side, sg_cur) != order_sigs(oth, act, side, sg_oth);
            for (int b = 0; b < NBLOCK + 2; b++) { fz[b] = act[b] && sg_cur[b] != sg_oth[b]; fany |= fz[b]; }
            if (!fany) ordc = 0;
        }
        if (ordc) { memcpy(CL, L, n * 4); memcpy(CR, R, n * 4); }
        int ord[NBLOCK + 2];
        order_full(g->ord_cur, ord);
        /* routing change: delay + reverb fade out, the routing changes over, they fade back in */
        int rt = (int)p[P_ROUTING];
        int route_t = rt == ROUTING_PARALLEL ? 2 : rt == ROUTING_SPLIT_LR ? 3 : 1;
        if (g->xf_route.cur == 0) { g->xf_route.cur = route_t; g->xf_route.pos = 1; }
        int route = g->xf_route.cur;
        float rg[MAXBLOCK];
        {
            float pos = g->xf_route.pos, st = xf_step(g, 30.0f);
            for (int i = 0; i < n; i++) {
                if (route != route_t) { pos -= st; if (pos < 0) pos = 0; } else { pos += st; if (pos > 1) pos = 1; }
                rg[i] = scurve(pos);
            }
            g->xf_route.pos = pos;
            if (route != route_t && pos <= 0) g->xf_route.cur = route_t;
        }
        float ML[MAXBLOCK], MR[MAXBLOCK];
        int dhold = (int)((clampf(p[P_DLY_TIME], 0, 5) + 0.3f) * sr);
        int rhold = (int)((clampf(p[P_REV_PRE], 0, 0.3f) + 0.4f) * sr);
        int space_done = 0;
        for (int oi = 0; oi <= NBLOCK + 1; oi++) {
          int b = ord[oi];
          if (ordc && fz[b] && !(space_done && (b == B_DLY || b == B_REV)))   /* 1.10.1: the block's input fades */
              for (int i = 0; i < n; i++) { L[i] *= og[i]; R[i] *= og[i]; }
          if (b == B_TAPE) {                                /* 1.10.0: TAPE, on / off and type changes fade over 20 ms */
            int run = g->xf_tape.cur;
            xf_run(&g->xf_tape, k_tape, n, xf_step(g, 20.0f), g->XG);
            if (run == 0) { tape_follow(g, L, R, n); continue; }
            memcpy(g->TL, L, n * 4); memcpy(g->TR, R, n * 4);
            tape_block(g, L, R, n, run);
            xf_mix(g->XG, g->TL, g->TR, L, R, n);
            continue;
          }
          if (b == B_FLT) {                                 /* 1.9.0: FILTER, on / off fades over 20 ms */
            int run = g->xf_flt.cur;
            xf_run(&g->xf_flt, k_flt, n, xf_step(g, 20.0f), g->XG);
            if (run == 0) { envf_block(g, L, R, n, 0); continue; }
            memcpy(g->TL, L, n * 4); memcpy(g->TR, R, n * 4);
            envf_block(g, L, R, n, 1);
            xf_mix(g->XG, g->TL, g->TR, L, R, n);
            continue;
          }
          if (b == B_CMP || b == B_AMP || b == B_MOD || b == B_EQ) {
            int sct = b == B_CMP ? 0 : b == B_AMP ? 1 : b == B_MOD ? 2 : 3;
            XF *xs[4] = {&g->xf_cmp, &g->xf_amp, &g->xf_mod, &g->xf_eq};
            int ks[4] = {k_cmp, k_amp, k_mod, k_eq};
            float ms[4] = {20.0f, 20.0f, 25.0f, 20.0f};        /* 1.8.1: COMP, AMP, EQ 20 ms (was 10) */
            XF *x = xs[sct];
            int run = x->cur;
            xf_run(x, ks[sct], n, xf_step(g, ms[sct]), g->XG);
            if (run == 0) {
                if (sct == 2) mod_block(g, L, R, n, 0);
                if (sct == 0) { comp_block(g, L, R, 0, 0); comp_follow(g, L, R, n); }
                continue;
            }
            memcpy(g->TL, L, n * 4); memcpy(g->TR, R, n * 4);
            if (sct == 0) comp_block(g, L, R, n, run);
            else if (sct == 1) {
                int cab = run % 8, bcab = cab == CAB_IR ? 0 : cab;
                if ((run & 255) / 8 == AMP_NEURAL) neural_block(g, L, R, n, bcab, (run >> 8) & 0xFFFF);
                else amp_block(g, L, R, n, (run & 255) / 8, bcab);
                if (cab == CAB_IR) ir_block(g, L, R, n, (run >> 24) & 127);
            }
            else if (sct == 2) mod_block(g, L, R, n, run);
            else eq_block(g, L, R, n);
            xf_mix(g->XG, g->TL, g->TR, L, R, n);
            continue;
          }
          /* delay / reverb */
          if (space_done) continue;
          memcpy(ML, L, n * 4); memcpy(MR, R, n * 4);
          if (route == 1) {
            if (b == B_DLY) spill_pair(g, 0, k_dly, L, R, n, 0, 30.0f, 30.0f, dhold, rg);
            else spill_pair(g, 1, k_rev, L, R, n, 0, 80.0f, 80.0f, rhold, rg);
          } else {
            space_done = 1;
            /* split: delay and reverb each get the same signal (split L/R: delay the left input, reverb the right),
             * wet only; then balance and spread between them */
            if (route == 3) {
                memcpy(g->AL, L, n * sizeof(float)); memcpy(g->AR, L, n * sizeof(float));
                memcpy(g->BL, R, n * sizeof(float)); memcpy(g->BR, R, n * sizeof(float));
            } else {
                memcpy(g->AL, L, n * sizeof(float)); memcpy(g->AR, R, n * sizeof(float));
                memcpy(g->BL, L, n * sizeof(float)); memcpy(g->BR, R, n * sizeof(float));
            }
            spill_pair(g, 0, k_dly, g->AL, g->AR, n, 1, 30.0f, 30.0f, dhold, rg);
            spill_pair(g, 1, k_rev, g->BL, g->BR, n, 1, 80.0f, 80.0f, rhold, rg);
            float dry_t = fminf(k_dly ? dry_of(p[P_DLY_MIX]) : 1.0f, k_rev ? dry_of(p[P_REV_MIX]) : 1.0f);
            float b = clampf(p[P_BALANCE], 0, 1);
            float ga_t = fminf(1.0f, 2.0f * (1.0f - b)), gb_t = fminf(1.0f, 2.0f * b);
            float sp_t = clampf(p[P_SPREAD], 0, 1);
            float pd = g->pdry_s, ga = g->bal_a_s, gb = g->bal_b_s, sp = g->spread_s;
            for (int i = 0; i < n; i++) {
                pd += (dry_t - pd) * ramp; ga += (ga_t - ga) * ramp; gb += (gb_t - gb) * ramp; sp += (sp_t - sp) * ramp;
                /* spread: delay to the left, reverb to the right */
                float al = g->AL[i] + g->AR[i] * sp, ar = g->AR[i] * (1.0f - sp);
                float bl = g->BL[i] * (1.0f - sp), br = g->BR[i] + g->BL[i] * sp;
                L[i] = pd * L[i] + ga * al + gb * bl;
                R[i] = pd * R[i] + ga * ar + gb * br;
            }
            g->pdry_s = pd; g->bal_a_s = ga; g->bal_b_s = gb; g->spread_s = sp;
          }
          if (!(rg[0] >= 1.0f && rg[n - 1] >= 1.0f))
            for (int i = 0; i < n; i++) { L[i] = ML[i] + (L[i] - ML[i]) * rg[i]; R[i] = MR[i] + (R[i] - MR[i]) * rg[i]; }
        }
        if (ordc)
            for (int i = 0; i < n; i++) { L[i] = CL[i] + (L[i] - CL[i]) * og[i]; R[i] = CR[i] + (R[i] - CR[i]) * og[i]; }
        float chk = 0;
        for (int i = 0; i < n; i++) chk += L[i] + R[i];
        if (!isfinite(chk)) {                       /* never let a bad number stick in the lines */
            reset_states(g);
            g->nan_resets++;
            for (int i = 0; i < n; i++) { L[i] = R[i] = 0; }
        }
    }
    perf_filter(g, L, R, n, pf_y0, g->perf_y);
    float og0 = g->out_s, og1 = p[P_OUTGAIN];
    float mt = g->tun_mute ? 0.0f : 1.0f, ms = g->mute_s;
    g->out_s = og1;
    float wd_t = clampf(p[P_WIDTH_OUT], 0, 2), wd = g->width_s;
    float opk0 = 0, opk1 = 0;
    for (int i = 0; i < n; i++) {
        float on = g->ON[i], wg = trails ? 1.0f : on;
        ms += (mt - ms) * ramp;
        float og = (og0 + (og1 - og0) * (i + 1) / n) * ms;
        wd += (wd_t - wd) * ramp;
        float l = L[i] * wg, r = R[i] * wg;
        float m = 0.5f * (l + r), s = 0.5f * (l - r) * wd;        /* output width: 0 mono, 1 as is, 2 extra wide */
        l = m + s; r = m - s;
        float ol = softclip((l + g->DL[i] * (1.0f - on)) * og, 0.9f);
        float orr = softclip((r + g->DR[i] * (1.0f - on)) * og, 0.9f);
        L[i] = ol; R[i] = orr;
        float al = fabsf(ol), ar = fabsf(orr);
        if (al > opk0) opk0 = al;
        if (ar > opk1) opk1 = ar;
    }
    g->width_s = wd; g->mute_s = ms;
    {
        unsigned w = g->scope_w;
        for (int i = 0; i < n; i++) { unsigned k = (w + (unsigned)i) & (SCOPE - 1); g->scope[2 * k] = L[i]; g->scope[2 * k + 1] = R[i]; }
        g->scope_w = w + (unsigned)n;
    }
    g->out_pk[0] = fmaxf(g->out_pk[0] * 0.9f, opk0);
    g->out_pk[1] = fmaxf(g->out_pk[1] * 0.9f, opk1);
}

/* Process a block straight from given input (desktop and tests: no ring, no resampler).
 * in/out: n*2 interleaved floats, n <= MAXBLOCK. */
API void eng_process(Eng *g, const float *in, float *out, int n) {
    if (n > MAXBLOCK) n = MAXBLOCK;
    pthread_mutex_lock(&g->lock);
    for (int i = 0; i < n; i++) { g->L[i] = in[2 * i]; g->R[i] = in[2 * i + 1]; }
    fx_block(g, g->L, g->R, n);
    for (int i = 0; i < n; i++) { out[2 * i] = g->L[i]; out[2 * i + 1] = g->R[i]; }
    g->blocks++;
    pthread_mutex_unlock(&g->lock);
}

/* ---------------------------------------------------------------- input ring + drift resampler */
/* Capture side: append n interleaved stereo frames. */
static void ring_push(Eng *g, const float *x, int n) {
    unsigned long long w = g->wpos;
    for (int i = 0; i < n; i++) {
        unsigned k = (unsigned)((w + i) & RBM) * 2;
        g->rb[k] = x[2 * i]; g->rb[k + 1] = x[2 * i + 1];
    }
    __sync_synchronize();
    g->wpos = w + n;
}

API void eng_push_input(Eng *g, const float *x, int n) { ring_push(g, x, n); }   /* tests */

/* Writer side: n output frames into L/R from the ring. Returns 1 if real input was read. */
static int ring_pull(Eng *g, float *L, float *R, int n) {
    unsigned long long w = g->wpos;
    __sync_synchronize();
    double avail = (double)w - g->rpos;
    int tgt = g->target;
    if (g->priming) {
        if (avail >= tgt + n) {
            g->rpos = (double)w - tgt;
            g->priming = 0;
            g->fill_avg = tgt;
            avail = tgt;
        } else {
            memset(L, 0, n * sizeof(float)); memset(R, 0, n * sizeof(float));
            return 0;
        }
    }
    if (avail > RB - 2 * MAXBLOCK) {                 /* far too full (input came back after a gap) */
        g->rpos = (double)w - tgt; avail = tgt; g->fill_avg = tgt; g->rs_over++;
        g->integ += 0.0005 / (1.0e-5 / 3.0);
    }
    double last = g->rpos + (n - 1) * g->ratio;
    if ((double)((long long)floor(last) + 2) >= (double)w || g->rpos < 1) {   /* would run dry */
        g->priming = 1; g->rs_under++;
        g->integ -= 0.0005 / (1.0e-5 / 3.0);         /* ran dry: the input is slower, read slower (-500 ppm) */
        memset(L, 0, n * sizeof(float)); memset(R, 0, n * sizeof(float));
        return 0;
    }
    const float *rb = g->rb;
    double pos = g->rpos, r = g->ratio;
    for (int k = 0; k < n; k++) {
        double x = pos + k * r;
        long long i0 = (long long)floor(x);
        float t = (float)(x - (double)i0);
        unsigned a = (unsigned)((i0 - 1) & RBM) * 2, b = (unsigned)(i0 & RBM) * 2;
        unsigned c = (unsigned)((i0 + 1) & RBM) * 2, d = (unsigned)((i0 + 2) & RBM) * 2;
        L[k] = herm(rb[a], rb[b], rb[c], rb[d], t);
        R[k] = herm(rb[a + 1], rb[b + 1], rb[c + 1], rb[d + 1], t);
    }
    g->rpos = pos + n * r;
    /* PI controller on the (smoothed) fill level */
    g->fill_avg += (avail - g->fill_avg) * 0.02;
    double err = g->fill_avg - tgt;
    double dt = (double)n / g->sr;
    g->integ += err * dt;
    const double kp = 1.0e-5, ki = kp / 3.0;
    /* Wide limits: a USB synth against the Brick measured +2250 ppm (0.23%), far more than usual crystals */
    if (g->integ * ki > 0.01) g->integ = 0.01 / ki;
    if (g->integ * ki < -0.01) g->integ = -0.01 / ki;
    double ratio = 1.0 + kp * err + ki * g->integ;
    ratio = ratio < 0.988 ? 0.988 : ratio > 1.012 ? 1.012 : ratio;
    g->ratio = ratio * g->rbase;          /* rbase != 1 when the device runs at another rate than the engine */
    return 1;
}

/* Tests: pull + FX one block, as the writer thread does. out: n*2 interleaved. */
API int eng_pull(Eng *g, float *out, int n) {
    if (n > MAXBLOCK) n = MAXBLOCK;
    pthread_mutex_lock(&g->lock);
    int got = ring_pull(g, g->L, g->R, n);
    fx_block(g, g->L, g->R, n);
    for (int i = 0; i < n; i++) { out[2 * i] = g->L[i]; out[2 * i + 1] = g->R[i]; }
    pthread_mutex_unlock(&g->lock);
    return got;
}
API void eng_set_target(Eng *g, int frames) { g->target = frames; }

/* Status: see STATUS_KEYS in brickambientfx.py */
#define NSTATUS 52
API int eng_status(Eng *g, float *o, int max) {
    float s[NSTATUS] = {
        g->in_pk[0], g->in_pk[1], g->out_pk[0], g->out_pk[1], g->load,
        (float)g->underruns, (float)g->cap_xruns, (float)g->rs_under, (float)g->fill_avg,
        (float)((g->ratio / g->rbase - 1.0) * 1e6), (float)g->cap_open, (float)g->play_open, (float)g->rt_play,
        (float)g->cap_period, (float)g->play_buffer, g->dx[g->dly_a].dcur[0] / g->sr, (float)g->blocks, (float)g->cap_rate,
        (float)g->target, (float)g->priming, (float)g->cap_channels, (float)g->rs_over, (float)g->play_period,
        (float)g->rt_cap, (float)g->cap_frames, (float)g->cap_reads, g->cap_raw_pk, (float)g->cap_buffer,
        (float)g->cap_opens, (float)g->wpos, (float)g->nan_resets,
        g->cmp_gr_show, (float)g->gev, (float)g->glitch_count, g->frz_s, g->rx[g->rev_a].rv.tank_pk, (float)g->rx[g->rev_a].rv.tank_clip,
        (float)(g->sp_dly[g->dly_a].xf.cur != 0 && (int)g->p[P_DLY_TYPE] == 0), (float)(g->sp_rev[g->rev_a].xf.cur != 0 && (int)g->p[P_REV_TYPE] == 0),
        (float)g->cap_fmt_open, g->cap_max[0], g->cap_max[1],
        g->tun_pk, g->perf_y, g->perf_x[0] + g->perf_x[1] + g->perf_x[2] + g->perf_x[3] + g->perf_x[4],
        g->nx_load, g->ef_amt, g->ef_lvl, g->tp_vu, g->tp_speed, g->tp_drop, g->tp_fl };
    int n = max < NSTATUS ? max : NSTATUS;
    memcpy(o, s, n * sizeof(float));
    return n;
}

/* ---------------------------------------------------------------- ALSA (libasound loaded at run time) */
typedef int (*f_open)(void **, const char *, int, int);
typedef int (*f_setp)(void *, int, int, unsigned, unsigned, int, unsigned);
typedef int (*f_getp)(void *, unsigned long *, unsigned long *);
typedef long (*f_writei)(void *, const void *, unsigned long);
typedef long (*f_readi)(void *, void *, unsigned long);
typedef int (*f_recover)(void *, int, int);
typedef int (*f_pcm)(void *);
typedef const char *(*f_strerror)(int);
static struct { f_open open; f_setp setp; f_getp getp; f_writei writei; f_readi readi; f_recover recover;
                f_pcm drop, close, start; f_strerror strerror; } A;

static int alsa_load(void) {
    static int done = 0;
    if (done) return done > 0;
    void *h = dlopen("libasound.so.2", RTLD_NOW);
    if (!h) { done = -1; return 0; }
    A.open = (f_open)dlsym(h, "snd_pcm_open");
    A.setp = (f_setp)dlsym(h, "snd_pcm_set_params");
    A.getp = (f_getp)dlsym(h, "snd_pcm_get_params");
    A.writei = (f_writei)dlsym(h, "snd_pcm_writei");
    A.readi = (f_readi)dlsym(h, "snd_pcm_readi");
    A.recover = (f_recover)dlsym(h, "snd_pcm_recover");
    A.drop = (f_pcm)dlsym(h, "snd_pcm_drop");
    A.close = (f_pcm)dlsym(h, "snd_pcm_close");
    A.start = (f_pcm)dlsym(h, "snd_pcm_start");
    A.strerror = (f_strerror)dlsym(h, "snd_strerror");
    done = (A.open && A.setp && A.getp && A.writei && A.readi && A.recover && A.drop && A.close && A.start
            && A.strerror) ? 1 : -1;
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

/* Ring fill target: enough to ride out one capture period plus one output block, with margin. */
static void update_target(Eng *g) {
    int per = g->cap_period > 0 ? g->cap_period : 256;
    int margin = g->want_frames <= 512 ? 64 : g->want_frames <= 1024 ? 192 : 512;
    g->target = per + g->block + margin;
}

/* ---- capture thread: USB card -> ring */
static void c_close(Eng *g) {
    if (g->ch) { A.drop(g->ch); A.close(g->ch); g->ch = NULL; }
    g->cap_open = 0;
}

static int c_open(Eng *g) {
    char list[512];
    pthread_mutex_lock(&g->lock);
    strncpy(list, g->cap_devs, sizeof(list) - 1); list[sizeof(list) - 1] = 0;
    pthread_mutex_unlock(&g->lock);
    int fmts[2] = {g->cap_fmt_req, 2}, nf = g->cap_fmt_req == 2 ? 1 : 2;   /* the device's best format, then S16_LE */
    int rate = g->cap_rate_req > 0 ? g->cap_rate_req : g->sr;
    char *save = NULL;
    for (char *dev = strtok_r(list, "\n", &save); dev; dev = strtok_r(NULL, "\n", &save)) {
        int opened = 0;
        for (int k = 0; k < nf && !opened; k++) {
            for (int chn = 2; chn >= 1; chn--) {
                void *pcm = NULL;
                int err = A.open(&pcm, dev, 1, 0);                     /* capture, blocking */
                if (err < 0) { snprintf(g->cap_err, sizeof(g->cap_err), "%s: %s", dev, A.strerror(err)); k = nf; break; }
                err = A.setp(pcm, fmts[k], 3, (unsigned)chn, (unsigned)rate, 1, 6000);   /* interleaved, 6 ms */
                if (err < 0) {
                    snprintf(g->cap_err, sizeof(g->cap_err), "%s fmt %d %dch %d Hz: %s", dev, fmts[k], chn, rate, A.strerror(err));
                    A.close(pcm);
                    continue;
                }
                unsigned long buf = 0, per = 0;
                A.getp(pcm, &buf, &per);
                if (per == 0 || per > MAXBLOCK) per = 128;
                pthread_mutex_lock(&g->lock);
                double base = (double)rate / g->sr;
                if (base != g->rbase) { g->rbase = base; g->integ = 0; }
                g->ratio = g->rbase;
                pthread_mutex_unlock(&g->lock);
                g->ch = pcm; g->cap_period = (int)per; g->cap_channels = chn; g->cap_rate = rate; g->cap_buffer = (int)buf;
                g->cap_fmt_open = fmts[k];
                g->cap_max[0] = g->cap_max[1] = 0;
                g->cap_opens++;
                strncpy(g->cap_dev, dev, sizeof(g->cap_dev) - 1);
                g->cap_err[0] = 0;
                A.start(pcm);
                opened = 1;
                break;
            }
        }
        if (opened) return 1;
    }
    return 0;
}

/* Raw capture bytes -> float stereo (mono copied to both). fmt: ALSA code (2 S16_LE, 6 S24_LE, 10 S32_LE,
 * 32 S24_3LE). Keeps the raw peak per channel in mx[2]; returns the block peak. */
static float cap_decode(int fmt, int chn, const unsigned char *b, int r, float *out, float *mx) {
    int bps = fmt == 32 ? 3 : (fmt == 6 || fmt == 10) ? 4 : 2;
    float pk = 0, m0 = mx[0], m1 = mx[1];
    for (int i = 0; i < r; i++) {
        float v[2];
        for (int c = 0; c < chn && c < 2; c++) {
            const unsigned char *q = b + ((size_t)i * chn + c) * bps;
            int32_t x;
            if (bps == 2) x = (int32_t)(int16_t)(q[0] | (q[1] << 8)) * 65536;
            else if (bps == 3 || fmt == 6) x = (int32_t)((uint32_t)q[0] << 8 | (uint32_t)q[1] << 16 | (uint32_t)q[2] << 24);
            else x = (int32_t)((uint32_t)q[0] | (uint32_t)q[1] << 8 | (uint32_t)q[2] << 16 | (uint32_t)q[3] << 24);
            v[c] = x * (1.0f / 2147483648.0f);
        }
        if (chn == 1) v[1] = v[0];
        out[2 * i] = v[0]; out[2 * i + 1] = v[1];
        float a0 = fabsf(v[0]), a1 = fabsf(v[1]);
        if (a0 > m0) m0 = a0;
        if (a1 > m1) m1 = a1;
        pk = fmaxf(pk, fmaxf(a0, a1));
    }
    mx[0] = m0; mx[1] = m1;
    return pk;
}

static void *capturer(void *arg) {
    Eng *g = (Eng *)arg;
    g->rt_cap = set_rt(52);
    float fbuf[MAXBLOCK * 2];
    while (g->run) {
        if (g->cap_change) { c_close(g); g->cap_change = 0; }
        if (!g->cap_devs[0]) { usleep(100000); continue; }
        if (!g->ch) {
            if (!c_open(g)) { usleep(1000000); continue; }
            g->cap_open = 1;
            pthread_mutex_lock(&g->lock);
            update_target(g);
            g->priming = 1;
            pthread_mutex_unlock(&g->lock);
        }
        int per = g->cap_period, chn = g->cap_channels;
        long r = A.readi(g->ch, g->cbytes, (unsigned long)per);
        if (r < 0) {
            g->cap_xruns++;
            if (A.recover(g->ch, (int)r, 1) < 0) {
                snprintf(g->cap_err, sizeof(g->cap_err), "read failed: %s", A.strerror((int)r));
                c_close(g);                                           /* unplugged: retry every second */
                usleep(500000);
            } else A.start(g->ch);
            continue;
        }
        g->cap_reads += 1;
        if (r == 0) continue;
        float pk = cap_decode(g->cap_fmt_open, chn, g->cbytes, (int)r, fbuf, (float *)g->cap_max);
        g->cap_raw_pk = fmaxf(g->cap_raw_pk * 0.97f, pk);     /* raw USB level, before Input gain */
        g->cap_frames += (double)r;
        ring_push(g, fbuf, (int)r);
    }
    c_close(g);
    return NULL;
}

/* ---- writer thread: ring -> FX -> Brick output */
static void p_close(Eng *g) {
    if (g->ph) { A.drop(g->ph); A.close(g->ph); g->ph = NULL; }
    g->play_open = 0;
}

static int p_open(Eng *g) {
    char list[256];
    strncpy(list, g->play_devs, sizeof(list) - 1); list[sizeof(list) - 1] = 0;
    unsigned us = (unsigned)((double)g->want_frames * 1e6 / g->sr);
    char *save = NULL;
    for (char *dev = strtok_r(list, "\n", &save); dev; dev = strtok_r(NULL, "\n", &save)) {
        void *pcm = NULL;
        int err = A.open(&pcm, dev, 0, 0);
        if (err < 0) { snprintf(g->err, sizeof(g->err), "%s: %s", dev, A.strerror(err)); continue; }
        err = A.setp(pcm, 2, 3, 2, (unsigned)g->sr, 1, us);
        if (err < 0) { snprintf(g->err, sizeof(g->err), "%s set_params: %s", dev, A.strerror(err)); A.close(pcm); continue; }
        unsigned long buf = 0, per = 0;
        A.getp(pcm, &buf, &per);
        g->ph = pcm; g->play_buffer = (int)buf; g->play_period = (int)per;
        g->opened_frames = g->want_frames;
        strncpy(g->play_dev, dev, sizeof(g->play_dev) - 1);
        g->err[0] = 0;
        g->play_open = 1;
        return 1;
    }
    return 0;
}

static void *writer(void *arg) {
    Eng *g = (Eng *)arg;
    g->rt_play = set_rt(50);
    int n = g->block;
    double period = (double)n / g->sr;
    while (g->run) {
        if (g->ph && g->want_frames != g->opened_frames) {
            p_close(g);
            pthread_mutex_lock(&g->lock); update_target(g); g->priming = 1; pthread_mutex_unlock(&g->lock);
        }
        if (!g->ph && !p_open(g)) { usleep(500000); continue; }
        double c0 = cpu_now();
        pthread_mutex_lock(&g->lock);
        int got = ring_pull(g, g->L, g->R, n);
        if (g->cap_req && g->cfade <= 0.0f) {               /* input faded out: now change the device */
            memcpy(g->cap_devs, g->cap_pend, sizeof(g->cap_devs));
            g->cap_fmt_req = g->pend_fmt; g->cap_rate_req = g->pend_rate;
            g->cap_wait_opens = g->cap_opens;
            g->cap_req = 0; g->cap_wait = 1; g->cap_change = 1;
        }
        if (g->cap_wait && got && !g->priming && g->cap_open && g->cap_opens != g->cap_wait_opens) {
            g->cap_wait = 0; g->cfade_t = 1.0f;              /* the new input is playing: fade it in */
        }
        fx_block(g, g->L, g->R, n);
        g->blocks++;
        pthread_mutex_unlock(&g->lock);
        float pk = 0;
        for (int i = 0; i < n; i++) {
            float l = clampf(g->L[i], -1, 1), r = clampf(g->R[i], -1, 1);
            g->pcm[2 * i] = (short)lrintf(l * 32767.0f); g->pcm[2 * i + 1] = (short)lrintf(r * 32767.0f);
            pk = fmaxf(pk, fmaxf(fabsf(l), fabsf(r)));
        }
        if (pk < 1.0f / 32767.0f)                       /* the Brick's codec pops on true digital silence */
            for (int i = 0; i < n; i++) { short d = (i & 1) ? -1 : 1; g->pcm[2 * i] = d; g->pcm[2 * i + 1] = d; }
        g->load = g->load * 0.95f + 0.05f * (float)((cpu_now() - c0) / period);
        int done = 0;
        while (done < n && g->ph) {
            long wr = A.writei(g->ph, g->pcm + done * 2, (unsigned long)(n - done));
            if (wr < 0) {
                g->underruns++;
                if (A.recover(g->ph, (int)wr, 1) < 0) {
                    snprintf(g->err, sizeof(g->err), "write failed: %s", A.strerror((int)wr));
                    p_close(g);
                }
                continue;
            }
            done += (int)wr;
        }
    }
    p_close(g);
    return NULL;
}

/* play_devs / cap_devs: newline-separated ALSA names to try in order (cap_devs may be empty). */
API int eng_start(Eng *g, const char *play_devs, const char *cap_devs, int frames) {
    if (!alsa_load()) return 0;
    strncpy(g->play_devs, play_devs, sizeof(g->play_devs) - 1);
    strncpy(g->cap_devs, cap_devs ? cap_devs : "", sizeof(g->cap_devs) - 1);
    g->want_frames = frames;
    update_target(g);
    g->run = 1;
    if (pthread_create(&g->pth, NULL, writer, g) != 0) { g->run = 0; return 0; }
    pthread_create(&g->cth, NULL, capturer, g);
    return 1;
}
API void eng_set_capture(Eng *g, const char *cap_devs) {
    pthread_mutex_lock(&g->lock);
    strncpy(g->cap_pend, cap_devs ? cap_devs : "", sizeof(g->cap_pend) - 1);
    g->cap_pend[sizeof(g->cap_pend) - 1] = 0;
    g->cap_wait = 0;
    if (!g->play_open) {                                 /* no output running (nothing to hear): switch now */
        memcpy(g->cap_devs, g->cap_pend, sizeof(g->cap_devs));
        g->cap_fmt_req = g->pend_fmt; g->cap_rate_req = g->pend_rate;
        g->cap_req = 0; g->cap_change = 1; g->cfade = g->cfade_t = 1.0f;
    } else {
        g->cfade_t = 0.0f;                               /* fade the input out first, the writer switches */
        g->cap_req = 1;
    }
    pthread_mutex_unlock(&g->lock);
}
API void eng_set_buffer(Eng *g, int frames) { g->want_frames = frames; }
/* Format (ALSA code: 2 S16_LE, 6 S24_LE, 10 S32_LE, 32 S24_3LE) and rate for the next capture open.
 * Call before eng_start or eng_set_capture. */
API void eng_cap_format(Eng *g, int fmt, int rate) {
    if (fmt != 2 && fmt != 6 && fmt != 10 && fmt != 32) fmt = 2;
    if (rate < 8000 || rate > 192000) rate = g->sr;
    pthread_mutex_lock(&g->lock);
    g->pend_fmt = fmt; g->pend_rate = rate;
    if (!g->run) { g->cap_fmt_req = fmt; g->cap_rate_req = rate; }
    pthread_mutex_unlock(&g->lock);
}
API const char *eng_device(Eng *g) { return g->play_dev; }
API const char *eng_cap_device(Eng *g) { return g->cap_dev; }
API const char *eng_error(Eng *g) { return g->err; }
API const char *eng_cap_error(Eng *g) { return g->cap_err; }
API int bafx_version(void) { return 9; }

/* ---------------------------------------------------------------- cabinet IR (1.6.0) */
/* The app hands over an IR (mono, at the engine's rate, already levelled; up to 4096 samples are used) with a new
 * serial, then puts the serial in P_AMP_IR. The spectra are made here, in the app's thread. */
API void eng_ir_set(Eng *g, const float *h, int n, int serial) {
    pthread_mutex_lock(&g->ir_lock);
    IrSlot *s = &g->ir[1 - g->ir_use];                   /* never the one playing */
    s->serial = 0;
    if (n > IR_P * IR_B) n = IR_P * IR_B;
    s->np = (n + IR_B - 1) / IR_B;
    for (int pp = 0; pp < s->np; pp++) {
        for (int i = 0; i < IR_F; i++) { int j = pp * IR_B + i; s->re[pp][i] = (i < IR_B && j < n) ? h[j] : 0.0f; s->im[pp][i] = 0; }
        ir_fft(g, s->re[pp], s->im[pp], 0);
    }
    s->serial = serial;
    pthread_mutex_unlock(&g->ir_lock);
}
/* serial of the IR in use (for the app's status) */
API int eng_ir_state(Eng *g) { return g->ir[g->ir_use].serial; }

/* ---------------------------------------------------------------- neural amp (1.4.0) */
/* The app loads a model with libnamx in its own thread, then hands it over here with a new serial and puts
 * the same serial in P_AMP_MODEL. A model handed over before but never taken is simply replaced. */
API void eng_neural_set(Eng *g, void *fn, void *h, float norm, int serial) {
    pthread_mutex_lock(&g->nx_lock);
    g->nx_pend.fn = (NxFn)fn; g->nx_pend.h = h; g->nx_pend.norm = norm; g->nx_pend.serial = serial;
    pthread_mutex_unlock(&g->nx_lock);
}
/* serials of the model in use and of the one waiting: the app frees every other model it loaded */
API void eng_neural_state(Eng *g, int *out) {
    pthread_mutex_lock(&g->nx_lock);
    out[0] = g->nx_act.serial; out[1] = g->nx_pend.serial;
    pthread_mutex_unlock(&g->nx_lock);
}
