/*
 * SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Alessandro Pietrosanti (BrickWorld, brickworldhub.com)
 *
 * states.h - BrickElements: AIR, EARTH, and the six states two elements make together. Included by elements.h.
 *
 * A mix is not one sound on top of the other. The closer two elements are to 50 / 50, the more both step back and
 * something new takes their place:
 *   water + fire STEAM   a soft cloud of your notes, no attacks, it swells and hangs
 *   water + air  FOG     thin, cold, far away
 *   water + earth MUD    smeared attacks, notes that sink
 *   fire + air  WILDFIRE gusts that set the sound on fire
 *   fire + earth LAVA    dense and slow, it boils down low
 *   air + earth DUST     dry grains carried by the wind
 */
#define CN 4096                     /* cloud: FFT size (85 ms), hop CN / 4 */
#define CH (CN / 4)
#define CB 1024                     /* bins used: up to 12 kHz */
#define LY_N (1 << 19)              /* layers: 10.9 s */
#define LY_M (LY_N - 1)
#define EL_N (1 << 15)              /* short echoes: 0.68 s */
#define EL_M (EL_N - 1)
#define ER_N (1 << 16)              /* what was played: 1.4 s */
#define ER_M (ER_N - 1)
#define NGR 28
typedef struct { float s1, s2; } Svf1;
typedef struct { int on, wait, t, len, dust; float pos, inc, dinc, gl, gr, lp; } Gr;

typedef struct {
    unsigned rnd;
    /* air */
    float gust, gtgt, gwait, dir, dtgt, dwait;
    float bp, wp, hp, wgain, bn[2], bh[2], hs[2], hn[2], wfc;
    Svf1 wl[2]; float hg1[2], hg2[2], hcoef, wmix;
    float up[2][EL_N], uh[2], ulp[2]; Pitch ups[2]; float upg;
    /* earth */
    float sed, mp, wtp, sagc, lagc, renv, xenv, satk, knock, subp, sub1, sub2, mfade; int mat;
    float ra[6][2], rg[6], rk[6], ry[2][6][2];
    Pitch sub; float lay[2][LY_N]; unsigned lw; float llp[2][2], lyp, lph[2];
    Gr gr[NGR]; float gnorm; int slides, grains; float drate;
    /* cloud: steam, fog */
    float cre[CN], cim[CN], cwin[CN], ccos[CN / 2], csin[CN / 2]; short crev[CN]; int cready;
    float ml[CB], mr[CB], pl[CB], pr[CB], ipl[CB], adv[CB], ola[2][CN + CH]; int cpos, crun, chave;
    float cp1, cp2, puff, chn[2], cout;
    /* lava, mud */
    Pitch lps[2], mps[2]; float lsl, lpx[2], ldc[2], lcp, lenv; Svf1 l1[2], l2[2];
    float bt[2], be[2], bph[2], bf[2], blen[2];
    float ap[2][4][4096]; unsigned aw; float sink; Svf1 m1[2], m2[2]; float mcp, mo, lo, dusto;
    float wn[2];
} Ex;

/* tiny numbers in fading tails are very slow to compute: count them as zero */
static inline void x_fast(void) {
#if defined(__aarch64__)
    uint64_t v; __asm__ volatile("mrs %0, fpcr" : "=r"(v)); if (!(v >> 24 & 1)) __asm__ volatile("msr fpcr, %0" : : "r"(v | (1ull << 24)));
#elif defined(__x86_64__)
    unsigned v; __asm__ volatile("stmxcsr %0" : "=m"(v)); if ((v & 0x8040) != 0x8040) { v |= 0x8040; __asm__ volatile("ldmxcsr %0" : : "m"(v)); }
#endif
}
static inline float e_ss(float x) { x = clampf(x, 0, 1); return x * x * (3 - 2 * x); }
static inline float x_nz(Ex *x) { return 2.0f * rnd01(&x->rnd) - 1.0f; }
static inline float e_lin(const float *b, unsigned m, float pos) {
    int i = (int)floorf(pos); float t = pos - i;
    return b[(unsigned)i & m] + (b[(unsigned)(i + 1) & m] - b[(unsigned)i & m]) * t;
}
/* low-pass, zero-delay SVF; g = tan(pi fc / sr), k = 1 / Q */
static inline float e_lp(Svf1 *s, float x, float g, float k) {
    float a1 = 1.0f / (1.0f + g * (g + k)), a2 = g * a1, a3 = g * a2;
    float v3 = x - s->s2, v1 = a1 * s->s1 + a2 * v3, v2 = s->s2 + a2 * s->s1 + a3 * v3;
    s->s1 = 2 * v1 - s->s1; s->s2 = 2 * v2 - s->s2;
    return v2;
}
/* the curve x / sqrt(1 + x^2), averaged between two samples (antialiased exactly, no division by zero) */
static inline float e_sat(float x0, float x1) {
    return (x0 + x1) / (sqrtf(1 + x0 * x0) + sqrtf(1 + x1 * x1));
}
/* a control value that glides from the last block's value to the new one */
static inline float glide(float *prev, float now, int n, float *step) { float a = *prev; *step = (now - a) / n; *prev = now; return a; }

static void ex_reset(Ex *x, unsigned seed) {
    memset(x, 0, sizeof(*x));
    x->rnd = seed | 1u; x->mat = -1; x->wgain = 1; x->hcoef = 0; x->sagc = 1; x->lagc = 1; x->wfc = 1.0f; x->lcp = 0.02f; x->mcp = 0.04f;
    for (int i = 0; i < CN; i++) {
        x->cwin[i] = 0.5f - 0.5f * cosf((float)TWO_PI * i / CN);
        int r = 0; for (int b = 0; b < 12; b++) if (i >> b & 1) r |= 1 << (11 - b);
        x->crev[i] = (short)r;
    }
    for (int i = 0; i < CN / 2; i++) { x->ccos[i] = cosf((float)TWO_PI * i / CN); x->csin[i] = sinf((float)TWO_PI * i / CN); }
    for (int k = 0; k < CB; k++) { x->pl[k] = 6.28f * rnd01(&x->rnd); x->pr[k] = 6.28f * rnd01(&x->rnd); x->adv[k] = PI_F * 0.5f * (k & 3); }
}
/* after a long rest: empty what would come back stale */
static void ex_wake(Ex *x) {
    memset(x->up, 0, sizeof(x->up)); memset(x->gr, 0, sizeof(x->gr)); memset(x->ml, 0, sizeof(x->ml)); memset(x->mr, 0, sizeof(x->mr));
    memset(x->ola, 0, sizeof(x->ola)); memset(x->ap, 0, sizeof(x->ap)); memset(x->ry, 0, sizeof(x->ry));
}

/* ---------------------------------------------------------------- AIR */
static void ex_gusts(Ex *x, float dt, float lev, int attack) {
    if ((x->gwait -= dt) <= 0) {
        x->gwait = 0.4f + 1.9f * rnd01(&x->rnd);
        float r = rnd01(&x->rnd); x->gtgt = r * sqrtf(r) * (0.35f + 0.65f * lev);
    }
    if (attack && rnd01(&x->rnd) < 0.5f) { x->gtgt = 0.6f + 0.4f * lev; x->gwait = 0.5f + 0.6f * rnd01(&x->rnd); }
    if ((x->dwait -= dt) <= 0) { x->dwait = 0.7f + 2.2f * rnd01(&x->rnd); x->dtgt = x_nz(x); }
    x->gust += (x->gtgt - x->gust) * (1 - expf(-dt / (x->gtgt > x->gust ? 0.22f : 0.7f)));
    x->dir += (x->dtgt - x->dir) * (1 - expf(-dt / 0.6f));
}

static void ex_air(Ex *x, float A, float breath, float wind, float height, float env, float *L, float *R, int n, float sr, unsigned w) {
    float bs, ps, us, gs, b = e_ss(1.8f * A * breath), wd = e_ss(1.4f * A) * wind, hh = A * height;
    float bv = glide(&x->bp, b, n, &bs), pan = glide(&x->wp, 0.85f * wd * x->dir, n, &ps);
    float ug = glide(&x->upg, 0.6f * hh, n, &us), gn = glide(&x->wgain, (1 + 0.12f * e_ss(2 * A) + 2.0f * hh * hh) * (1 - 0.6f * wd * (1 - x->gust)), n, &gs);
    float xs, wx = glide(&x->wmix, clampf(6 * wd, 0, 1), n, &xs);
    if (A < 1e-4f && bv < 1e-4f && ug < 1e-4f) return;
    float nc = op_coef(210, sr), hc = op_coef(130, sr), hic = op_coef(3500, sr), hiss = env * 0.10f;
    float fc = clampf(15000 * exp2f(-4.6f * wd * (1 - x->gust)), 200, 0.42f * sr), g1 = tanf(PI_F * fc / sr), g0 = x->wfc; x->wfc = g1;
    float h1 = op_coef(18 * exp2f(5.8f * hh), sr), h0 = x->hcoef; x->hcoef = h1;
    float uc = op_coef(500, sr), ul = op_coef(5200, sr);
    int dl[2] = {(int)(0.283f * sr), (int)(0.371f * sr)};
    for (int i = 0; i < n; i++) {
        float q = (i + 1.0f) / n, g = g0 + (g1 - g0) * q, h = h0 + (h1 - h0) * q, s[2] = {L[i], R[i]};
        bv += bs; pan += ps; ug += us; gn += gs; wx += xs;
        unsigned k = (w + i) & EL_M;
        for (int c = 0; c < 2; c++) {
            float wn = x_nz(x);
            x->bn[c] += (wn - x->bn[c]) * nc;                 /* the note times slow noise = breath with a pitch */
            float y = s[c] * x->bn[c] * 13.5f; y /= sqrtf(1 + 3 * y * y);
            x->bh[c] += (y - x->bh[c]) * hc; y -= x->bh[c];
            x->hs[c] += (wn - x->hs[c]) * hic; y += (wn - x->hs[c]) * hiss;
            y = s[c] + (y - s[c]) * bv * 0.93f;
            float f = e_lp(&x->wl[c], y, g, 1.1f); y = (y + (f - y) * wx) * gn;   /* always running, mixed in: no jump */
            x->hg1[c] += (y - x->hg1[c]) * h; y -= x->hg1[c];
            x->hg2[c] += (y - x->hg2[c]) * h; y -= x->hg2[c];
            /* the tail climbs an octave each time round, thinner and thinner */
            float t = ps_run(&x->ups[c], x->up[1 - c][(k - (unsigned)dl[c]) & EL_M], 2.0f, 2400);
            x->uh[c] += (t - x->uh[c]) * uc; t -= x->uh[c];
            x->ulp[c] += (t - x->ulp[c]) * ul; t = x->ulp[c];
            x->up[c][k] = y + 0.55f * t;
            s[c] = y + ug * t;
        }
        float pl = pan < 0 ? 1 : 1 - pan, pr = pan > 0 ? 1 : 1 + pan;
        L[i] = s[0] * pl + s[1] * (1 - pr) * 0.6f; R[i] = s[1] * pr + s[0] * (1 - pl) * 0.6f;
    }
}

/* ---------------------------------------------------------------- EARTH */
static const float MAT_F[4][6] = {{410, 873, 1490, 2310, 3270, 4480}, {165, 331, 560, 897, 1320, 2050},
                                  {294, 742, 1180, 1893, 2710, 3960}, {98, 187, 312, 455, 690, 980}};
static const float MAT_T[4][6] = {{.060f, .050f, .040f, .030f, .025f, .020f}, {.110f, .100f, .080f, .060f, .040f, .030f},
                                  {1.0f, .85f, .75f, .60f, .45f, .30f}, {.090f, .080f, .060f, .050f, .035f, .025f}};
static const float MAT_G[4][6] = {{.6f, 1, .9f, .7f, .5f, .35f}, {.9f, 1, .8f, .55f, .35f, .2f}, {.6f, 1, .9f, .8f, .6f, .4f}, {.8f, 1, .8f, .5f, .3f, .2f}};

static void ex_grain(Ex *x, float pos, float ratio, float fall, int len, int wait, float amp, float pan, int dust) {
    for (int k = 0; k < NGR; k++) {
        Gr *g = &x->gr[k];
        if (g->on) continue;
        g->pos = pos; g->inc = ratio; g->dinc = -ratio * fall / len; g->len = len; g->wait = wait > 0 ? wait : 1; g->t = 0; g->dust = dust; g->lp = 0;
        pan = clampf(pan, 0, 1); g->gl = amp * sqrtf(1 - pan); g->gr = amp * sqrtf(pan); g->on = 1;
        if (dust) x->grains++;
        return;
    }
}

static void ex_earth(Ex *x, float E, int mat, float weight, float slide, float layers, float env, int attack, float *L, float *R, int n, float sr,
                     unsigned w) {
    float ms, ws, bs, ys, m = 0.96f * e_ss(2.4f * E), wt = E * weight;
    if (mat != x->mat) {                                      /* another material: fade the old ring out first */
        x->mfade -= n / (0.02f * sr);
        if (x->mfade <= 0 || x->mat < 0) {
            x->mfade = 0; x->mat = mat; memset(x->ry, 0, sizeof(x->ry)); x->renv = 0;
            for (int k = 0; k < 6; k++) {
                float r = expf(-1 / (MAT_T[mat][k] * sr)), th = (float)TWO_PI * MAT_F[mat][k] / sr;
                x->ra[k][0] = 2 * r * cosf(th); x->ra[k][1] = -r * r; x->rg[k] = (1 - r) * 2 * sinf(th) * MAT_G[mat][k]; x->rk[k] = sqrtf(1 - r) * 0.55f * sinf(th) * MAT_G[mat][k] * (mat == 2 ? 0.9f : 1.1f);
            }
        }
    } else x->mfade = fminf(1, x->mfade + n / (0.02f * sr));
    float mv = glide(&x->mp, m * x->mfade, n, &ms), sb = glide(&x->subp, 1.3f * wt, n, &bs), lv = glide(&x->lyp, 1.1f * E * layers * e_ss(2 * x->sed), n, &ys);
    x->satk += (env - x->satk) * (1 - expf(-n / sr / (env > x->satk ? 0.004f + 0.22f * wt : 0.03f)));
    float sg = 1 + (clampf(x->satk / (env + 1e-5f), 0, 1) - 1) * e_ss(3 * wt), sv = glide(&x->wtp, sg, n, &ws);
    if (E < 1e-4f && mv < 1e-4f && lv < 1e-4f) { x->wtp = 1; return; }
    if (attack) x->knock = 1.4f * env;                         /* each attack knocks on the material, so you hear what it is */
    float kd = expf(-1 / (0.0045f * sr));
    if (attack && E * slide > 0.01f) {                         /* landslide: the attack breaks up and falls */
        int c = 3 + (int)(E * slide * 11);
        x->slides++;
        for (int k = 0; k < c; k++)
            ex_grain(x, (float)(w & ER_M), 0.95f * exp2f(-0.24f * k), 0.45f, (int)((0.07f + 0.09f * rnd01(&x->rnd)) * sr),
                     (int)((0.09f + k * 0.045f * (1 + rnd01(&x->rnd))) * sr), 1.25f * sqrtf(E * slide) * (1 - 0.05f * k),
                     0.5f + 0.42f * x_nz(x), 0);
    }
    /* layers: what you played comes back up in waves, darker */
    float lc = op_coef(850, sr), tg[2];
    for (int c = 0; c < 2; c++) {
        x->lph[c] += n / sr / (c ? 7.7f : 5.9f); if (x->lph[c] >= 1) x->lph[c] -= 1;
        float s = sinf(PI_F * x->lph[c]); tg[c] = s * s;
    }
    unsigned d0 = (unsigned)(3.9f * sr), d1 = (unsigned)(6.7f * sr), w0 = x->lw - (unsigned)n;
    float sc = op_coef(170, sr), pk = 0, rk = 0, ag = x->sagc;
    float agt = clampf(x->xenv / (x->renv + 1e-4f), 0.3f, 7.0f) * 0.9f, as = (agt - ag) * (1 - expf(-n / sr / 0.15f)) / n;
    for (int i = 0; i < n; i++) {
        float s[2] = {L[i], R[i]}, mono = 0.5f * (s[0] + s[1]);
        mv += ms; sb += bs; lv += ys; sv += ws; ag += as;
        float am = fabsf(mono); if (am > pk) pk = am;
        float kn = x->knock * x_nz(x); x->knock *= kd; if (x->knock < 1e-6f) x->knock = 0;
        float u = ps_run(&x->sub, mono, 0.5f, 3000);
        x->sub1 += (u - x->sub1) * sc; x->sub2 += (x->sub1 - x->sub2) * sc;
        for (int c = 0; c < 2; c++) {
            float o = 0;
            for (int k = 0; k < 6; k++) {
                float *y = x->ry[c][k], v = x->rg[k] * s[c] + x->rk[k] * kn + x->ra[k][0] * y[0] + x->ra[k][1] * y[1];
                y[1] = y[0]; y[0] = v; o += v;
            }
            float ao = fabsf(o); if (ao > rk) rk = ao;
            float y = s[c] * (1 - 0.88f * mv) + o * ag * mv * 1.15f;
            y = y * sv + x->sub2 * sb * 0.95f;
            unsigned k = w0 + (unsigned)i;
            float t = x->lay[c][(k - d0) & LY_M] * tg[0] + x->lay[1 - c][(k - d1) & LY_M] * tg[1];
            x->llp[c][0] += (t - x->llp[c][0]) * lc; x->llp[c][1] += (x->llp[c][0] - x->llp[c][1]) * lc;
            x->lay[c][k & LY_M] += 0.35f * x->llp[c][1] * (lv > 0 ? 1 : 0);
            s[c] = y + x->llp[c][1] * lv * 1.8f;
        }
        L[i] = s[0]; R[i] = s[1];
    }
    x->sagc = ag;
    float ea = 1 - expf(-n / sr / 0.05f), er = 1 - expf(-n / sr / 0.3f);
    x->xenv += (pk - x->xenv) * (pk > x->xenv ? ea : er); x->renv += (rk - x->renv) * (rk > x->renv ? ea : er);
}

/* grains of the landslide and of the dust, on top of everything */
static void ex_grains(Ex *x, const float (*raw)[ER_N], const float *soft, float *L, float *R, int n, float sr) {
    float hc = op_coef(300, sr);
    int busy = 0;
    for (int k = 0; k < NGR; k++) busy += x->gr[k].on && x->gr[k].dust && x->gr[k].wait <= 0;
    x->gnorm += (1.0f / sqrtf(1 + 0.6f * busy) - x->gnorm) * (1 - expf(-n / sr / 0.03f));      /* many grains: each one softer */
    float nm = x->gnorm;
    for (int k = 0; k < NGR; k++) {
        Gr *g = &x->gr[k];
        if (!g->on) continue;
        for (int i = 0; i < n; i++) {
            if (g->wait > 0) { g->wait--; continue; }
            float q = (float)g->t / g->len, v;
            if (g->dust) {                                    /* round edges, and a filter of its own: no clicks */
                float e = sinf(PI_F * q); e *= e;
                v = 0.5f * (e_lin(raw[0], ER_M, g->pos) + e_lin(raw[1], ER_M, g->pos));
                g->lp += (v - g->lp) * hc; v = (v - 0.75f * g->lp) * e * nm;
            } else { float e = sinf(PI_F * sqrtf(q)); v = e_lin(soft, ER_M, g->pos) * e; }
            L[i] += v * g->gl; R[i] += v * g->gr;
            g->pos += g->inc; g->inc += g->dinc; if (g->pos >= ER_N) g->pos -= ER_N;
            if (++g->t >= g->len) { g->on = 0; break; }
        }
    }
}

/* ---------------------------------------------------------------- cloud: STEAM and FOG */
static void c_fft(Ex *x, int inv) {
    float *re = x->cre, *im = x->cim;
    for (int i = 0; i < CN; i++) { int j = x->crev[i]; if (j > i) { float t = re[i]; re[i] = re[j]; re[j] = t; t = im[i]; im[i] = im[j]; im[j] = t; } }
    for (int m = 1, st = CN / 2; m < CN; m <<= 1, st >>= 1)
        for (int j = 0; j < m; j++) {
            float c = x->ccos[j * st], s = inv ? x->csin[j * st] : -x->csin[j * st];
            for (int i = j; i < CN; i += 2 * m) {
                int k = i + m;
                float tr = re[k] * c - im[k] * s, ti = re[k] * s + im[k] * c;
                re[k] = re[i] - tr; im[k] = im[i] - ti; re[i] += tr; im[i] += ti;
            }
        }
}
/* look at the last 85 ms: every bin remembers how loud it was and its exact pitch, rises softly and lets go slowly */
static void cloud_listen(Ex *x, const float (*raw)[ER_N], unsigned w, float fog, float sr) {
    for (int i = 0; i < CN; i++) { unsigned k = (w - CN + i) & ER_M; x->cre[i] = raw[0][k] * x->cwin[i]; x->cim[i] = raw[1][k] * x->cwin[i]; }
    c_fft(x, 0);
    float up = 0.24f - 0.12f * fog, hop = CH / sr;
    for (int k = 1; k < CB; k++) {
        float a = x->cre[k], b = x->cim[k], c = x->cre[CN - k], d = x->cim[CN - k];
        float lr = 0.5f * (a + c), li = 0.5f * (b - d), rr = 0.5f * (b + d), ri = 0.5f * (c - a);
        float ml = sqrtf(lr * lr + li * li), mr = sqrtf(rr * rr + ri * ri);
        float ph = atan2f(li + ri, lr + rr), dv = ph - x->ipl[k] - PI_F * 0.5f * (k & 3);
        dv -= (float)TWO_PI * roundf(dv / (float)TWO_PI); x->ipl[k] = ph;
        if (x->chave && ml + mr > 0.4f * (x->ml[k] + x->mr[k])) x->adv[k] = PI_F * 0.5f * (k & 3) + dv;   /* its real pitch */
        /* steam: the lows go first, so the cloud climbs and thins out. fog: hangs longer, everywhere */
        float tau = (0.7f + 1.3f * (k < 200 ? k / 200.0f : 1)) * (1 - fog) + 3.2f * fog, dn = 1 - expf(-hop / tau);
        x->ml[k] += (ml - x->ml[k]) * (ml > x->ml[k] ? up : dn);
        x->mr[k] += (mr - x->mr[k]) * (mr > x->mr[k] ? up : dn);
    }
    x->chave = 1;
}
static void cloud_make(Ex *x, float fog, float sr) {
    memset(x->cre, 0, sizeof(x->cre)); memset(x->cim, 0, sizeof(x->cim));
    x->cp1 += 0.021f * (1 + 0.8f * (1 - fog)); x->cp2 += 0.013f;
    if (x->cp1 > 628.3185f) x->cp1 -= 628.3185f;
    if (x->cp2 > 628.3185f) x->cp2 -= 628.3185f;
    for (int k = 2; k < CB - 2; k++) {
        float a = 0.25f * (x->ml[k - 1] + 2 * x->ml[k] + x->ml[k + 1]), b = 0.25f * (x->mr[k - 1] + 2 * x->mr[k] + x->mr[k + 1]);
        /* curtains of vapour moving through the spectrum, the other way round on the right */
        float cu = 0.5f * sinf(k * 0.05f + x->cp1) + 0.3f * sinf(k * 0.017f - x->cp2 * 1.7f);
        float lo = k < 12 ? k / 12.0f : 1, st = lo * (1 + fminf(k / 110.0f, 2.6f));
        float hp = k < 40 ? k / 40.0f : 1, avg = 0.25f * (x->ml[k - 2] + x->ml[k + 2] + x->mr[k - 2] + x->mr[k + 2]);
        float thin = clampf((a + b) / (avg + 1e-6f) - 0.7f, 0, 1), fg = 1.7f * hp * hp * thin / (1 + (k / 330.0f) * (k / 330.0f));
        float g = st * (1 - fog) + fg * fog;
        a = (0.75f * a + 0.25f * b) * g * (1 + cu); b = (0.75f * b + 0.25f * a) * g * (1 - cu);
        float jit = PI_F * ((0.42f + 0.5f * fminf(k / 260.0f, 1)) * (1 - fog) + 0.13f * fog);
        x->pl[k] += x->adv[k] + jit * x_nz(x); x->pr[k] += x->adv[k] + jit * x_nz(x);
        if (x->pl[k] > 3.0e3f || x->pl[k] < -3.0e3f) x->pl[k] = fmodf(x->pl[k], (float)TWO_PI);
        if (x->pr[k] > 3.0e3f || x->pr[k] < -3.0e3f) x->pr[k] = fmodf(x->pr[k], (float)TWO_PI);
        float lr = a * cosf(x->pl[k]), li = a * sinf(x->pl[k]), rr = b * cosf(x->pr[k]), ri = b * sinf(x->pr[k]);
        x->cre[k] = lr - ri; x->cim[k] = li + rr; x->cre[CN - k] = lr + ri; x->cim[CN - k] = rr - li;
    }
    c_fft(x, 1);
    for (int c = 0; c < 2; c++) {
        float *o = x->ola[c], *s = c ? x->cim : x->cre;
        memmove(o, o + CH, CN * sizeof(float)); memset(o + CN, 0, CH * sizeof(float));
        for (int i = 0; i < CN; i++) o[i] += s[i] * x->cwin[i] * (1.0f / (1.5f * CN));
    }
}
/* n samples of the cloud into OL / OR. The two halves of the work fall in different blocks. */
static void ex_cloud(Ex *x, const float (*raw)[ER_N], unsigned w, float fog, float heat, float env, int attack, float *OL, float *OR, int n, float sr) {
    if (attack) x->puff = 1;
    x->puff *= expf(-n / sr / 0.7f);
    float hc = op_coef(3000, sr), hs = (1 - fog) * 0.5f * env * x->puff * (0.4f + 0.6f * heat), sw = (1 + 0.5f * x->puff * (1 - fog)) * (0.88f + 0.27f * fog);
    for (int i = 0; i < n; i++) {
        if (x->cpos == CH / 2) cloud_listen(x, raw, w, fog, sr);
        if (x->cpos == 0) cloud_make(x, fog, sr);
        for (int c = 0; c < 2; c++) {
            float wn = x_nz(x); x->chn[c] += (wn - x->chn[c]) * hc;       /* a little puff of air on each attack */
            (c ? OR : OL)[i] = x->ola[c][x->cpos] * sw + (wn - x->chn[c]) * hs * 0.25f;
        }
        if (++x->cpos >= CH) x->cpos = 0;
    }
}

/* ---------------------------------------------------------------- LAVA: an octave down, burning, slow; it boils */
static void ex_lava(Ex *x, float heat, float lev, float env, const float *L, const float *R, float *OL, float *OR, int n, float sr) {
    float dt = n / sr, fc[2], gb[2];
    x->lsl += (env - x->lsl) * (1 - expf(-dt / (env > x->lsl ? 0.16f : 0.25f)));
    float slow = clampf(x->lsl / (env + 1e-5f), 0, 1.5f), d = 5 + 14 * heat;
    for (int c = 0; c < 2; c++) {
        if (x->bt[c] <= 0) {
            if (rnd01(&x->rnd) < dt * (0.8f + 5 * heat) * (0.2f + lev)) { x->blen[c] = 0.12f + 0.22f * rnd01(&x->rnd); x->bt[c] = x->blen[c]; x->bf[c] = 48 + 50 * rnd01(&x->rnd); x->bph[c] = 0; }
            x->be[c] *= expf(-dt / 0.02f);
        } else { x->bt[c] -= dt; float q = 1 - x->bt[c] / x->blen[c]; x->be[c] += (sinf(PI_F * clampf(q, 0, 1)) - x->be[c]) * (1 - expf(-dt / 0.006f)); }
        fc[c] = tanf(PI_F * clampf(210 * exp2f(1.1f * lev + 2.4f * x->be[c]), 80, 5000) / sr);
        gb[c] = 0.75f + 0.6f * x->be[c];
    }
    float dc = op_coef(18, sr);
    for (int i = 0; i < n; i++)
        for (int c = 0; c < 2; c++) {
            float in = c ? R[i] : L[i], u = (ps_run(&x->lps[c], in, 0.5f, 2900) * 1.1f + 0.45f * in) * slow * d + 0.25f, y = e_sat(x->lpx[c], u);
            x->lpx[c] = u; x->ldc[c] += (y - x->ldc[c]) * dc; y -= x->ldc[c];
            y = e_lp(&x->l1[c], y, fc[c], 0.75f); y = e_lp(&x->l2[c], y, fc[c], 1.3f);
            float q = x->be[c];                                   /* the bubble itself: a low blip going up */
            x->bph[c] += (x->bf[c] * (1 + 1.6f * (1 - x->bt[c] / (x->blen[c] + 1e-3f)))) / sr; if (x->bph[c] >= 1) x->bph[c] -= 1;
            y = y * gb[c] * (0.30f + 0.9f * fminf(x->lsl, 0.5f)) + 0.55f * q * q * sinf((float)TWO_PI * x->bph[c]) * fminf(env + 0.08f * heat, 0.3f);
            (c ? OR : OL)[i] = y * 0.36f;
        }
}

/* ---------------------------------------------------------------- MUD: smeared attacks, and every note sinks */
static void ex_mud(Ex *x, float lev, int attack, const float *L, const float *R, float *OL, float *OR, int n, float sr) {
    static const float D[2][4] = {{23.1f, 37.7f, 53.9f, 71.3f}, {26.3f, 34.9f, 58.7f, 67.1f}};
    float dt = n / sr;
    if (attack) x->sink *= 0.15f;
    x->sink += (1 - x->sink) * (1 - expf(-dt / 1.1f));
    float ratio = exp2f(-(4.5f / 12) * x->sink), g = tanf(PI_F * clampf(420 * exp2f(1.9f * lev * (1 - 0.7f * x->sink)), 100, 6000) / sr), g0 = x->mcp;
    x->mcp = g;
    for (int i = 0; i < n; i++, x->aw++)
        for (int c = 0; c < 2; c++) {
            float y = ps_run(&x->mps[c], c ? R[i] : L[i], ratio, 2600), gg = g0 + (g - g0) * (i + 1.0f) / n;
            for (int k = 0; k < 4; k++) {
                float *b = x->ap[c][k]; int d = (int)(D[c][k] * 0.001f * sr); if (d > 4095) d = 4095;
                float z = b[(x->aw - (unsigned)d) & 4095], v = y - 0.62f * z;
                b[x->aw & 4095] = v; y = z + 0.62f * v;
            }
            y = e_lp(&x->m1[c], y, gg, 1.4f); y = e_lp(&x->m2[c], y, gg, 0.55f);
            (c ? OR : OL)[i] = y * 1.35f;
        }
}

/* ---------------------------------------------------------------- DUST: how many grains fly depends on the wind */
static void ex_dust(Ex *x, float amt, float lev, float sr, int n, unsigned w) {
    x->drate += (lev - x->drate) * (1 - expf(-n / sr / (lev > x->drate ? 0.05f : 0.8f)));
    float rate = amt * (30 + 170 * x->gust) * x->drate;
    if (rnd01(&x->rnd) < rate * n / sr) {
        int len = (int)((0.018f + 0.055f * rnd01(&x->rnd)) * sr);
        float r = rnd01(&x->rnd) < 0.15f ? 2.0f : 0.985f + 0.03f * rnd01(&x->rnd);
        ex_grain(x, (float)((w - (unsigned)(len * r) - 128u - (unsigned)(0.55f * sr * rnd01(&x->rnd))) & ER_M), r, 0, len, 1,
                 2.7f * sqrtf(amt) * (0.35f + 0.65f * rnd01(&x->rnd)), 0.5f + 0.4f * x->dir + 0.3f * x_nz(x), 1);
    }
}
