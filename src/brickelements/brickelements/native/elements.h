/*
 * SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Alessandro Pietrosanti (BrickWorld, brickworldhub.com)
 *
 * elements.h - BrickElements: the sound as a material, shaped by the elements. Included by belem.c.
 *
 *   input -> EARTH -> AIR -> FIRE (heat, flame, ash) -> WATER (current, depth) -> + sparks, drops, grains
 *         -> the state two elements make together (steam, fog, mud, wildfire, lava, dust: states.h) -> reverb (SPACE)
 *
 * Each element has a memory that follows how hard you play and changes slowly:
 *   WAVES grow while you play and calm down in a few seconds; HEAT builds up and cools slowly.
 * Control values are worked out every 32 samples or less and glide sample by sample in between.
 */
#include "states.h"
#define EW_N (1 << 12)              /* current: 85 ms */
#define EW_M (EW_N - 1)
#define NDROP 12
#define NSPARK 12
enum { EV_WATER, EV_DEPTH, EV_CURRENT, EV_DROPS, EV_FIRE, EV_HEAT, EV_FLAME, EV_SPARKS, EV_ASH,
       EV_AIR, EV_BREATH, EV_WIND, EV_HEIGHT, EV_EARTH, EV_MATTER, EV_WEIGHT, EV_SLIDE, EV_LAYERS, EV_N };

typedef struct { int on, wait, t, len; float pos, inc, rise, gl, gr; } Drop;
typedef struct { int on, t, len; float pos, inc, gl, gr, nz, ns; } Spark;

typedef struct {
    float v[EV_N];                              /* element settings, smoothed (60 ms) */
    int init, idle;
    unsigned rnd;
    float env, slow, lev; int refr;             /* input level: fast, slow, 0..1 */
    float raw[2][ER_N], soft[ER_N]; unsigned w; float sf1, sf2;
    /* water */
    float wave, wph[4], wmix, dcur[2], wg, wk, surf;
    float cl[2][EW_N];
    Svf1 lp1[2], lp2[2];
    Drop dr[NDROP]; float decho[2][EL_N], dlp[2], dsend;
    int drops;
    /* fire */
    float heat, lx, ly, lz, fg[2], fb[2], drv, bias, comp, px[2], dcx[2], dcy[2], flp[2], fmix, pre[2];
    Spark sp[NSPARK]; float shp[2];
    int sparks;
    float ash[2][EL_N], agate[2], agt[2], alp[2], ahold[2], aout; int aseg[2], acnt;
    float mix[6], mixs[2], mstate;              /* steam, fog, mud, wildfire, lava, dust */
    Ex x;
} Elem;

static void elem_reset(Elem *e) {
    unsigned r = e->rnd ? e->rnd : 0x5EED1234u;
    memset(e, 0, sizeof(*e));
    ex_reset(&e->x, r * 7919u);
    e->rnd = r; e->lx = 1; e->ly = 1; e->lz = 20; e->idle = 1 << 30;
    e->fg[0] = e->fg[1] = 1; e->drv = 1; e->comp = 1; e->wg = 1.5f; e->wk = 1.4f;
    e->fb[0] = e->fb[1] = 0.9f; e->dcur[0] = e->dcur[1] = 2;
}
static inline float e_nz(Elem *e) { return 2.0f * rnd01(&e->rnd) - 1.0f; }

static void e_drop(Elem *e, float sr, float amp) {
    static const float RAT[6] = {2, 2, 3, 4, 3, 1.5f};
    for (int k = 0; k < NDROP; k++) {
        Drop *d = &e->dr[k];
        if (d->on) continue;
        float ratio = RAT[xrand(&e->rnd) % 6];
        d->len = (int)((0.045f + 0.075f * rnd01(&e->rnd)) * sr);
        d->inc = ratio; d->rise = ratio * 0.22f / d->len;                   /* a drop's pitch goes up as it closes */
        int min = (int)((ratio * 1.25f - 1.0f) * d->len) + 256;             /* never read what isn't played yet */
        d->wait = min + (int)((0.05f + 0.55f * rnd01(&e->rnd)) * sr);
        d->pos = (float)(e->w & ER_M);
        float pan = 0.15f + 0.7f * rnd01(&e->rnd);
        d->gl = amp * sqrtf(1 - pan); d->gr = amp * sqrtf(pan);
        d->t = 0; d->on = 1;
        return;
    }
}
static void e_spark(Elem *e, float sr, float amp) {
    for (int k = 0; k < NSPARK; k++) {
        Spark *s = &e->sp[k];
        if (s->on) continue;
        s->len = (int)((0.002f + 0.016f * rnd01(&e->rnd) * rnd01(&e->rnd)) * sr);
        s->inc = 2.0f + 2.5f * rnd01(&e->rnd);
        s->pos = (float)((e->w - (unsigned)(s->len * s->inc) - 64u - (unsigned)(0.3f * sr * rnd01(&e->rnd))) & ER_M);
        float pan = rnd01(&e->rnd);
        amp *= 0.3f + 0.7f * rnd01(&e->rnd);
        s->gl = amp * sqrtf(1 - pan); s->gr = amp * sqrtf(pan);
        s->nz = 0.05f + 0.12f * rnd01(&e->rnd); s->ns = 0;
        s->t = 0; s->on = 1; e->sparks++;
        return;
    }
}

/* n <= 32. t = the settings (0..1). At 0 / 0 the sound is left exactly as it is. */
static void elem_core(Elem *e, const float *t, float *L, float *R, int n, float sr) {
    float dt = n / sr;
    if (!e->init) { memcpy(e->v, t, sizeof(e->v)); e->init = 1; }
    float a = 1 - expf(-dt / 0.06f);
    for (int k = 0; k < EV_N; k++) { e->v[k] += (t[k] - e->v[k]) * a; if (fabsf(t[k] - e->v[k]) < 1e-5f) e->v[k] = t[k]; }
    const float *v = e->v;
    float W = v[EV_WATER], F = v[EV_FIRE], A = v[EV_AIR], E = v[EV_EARTH];
    Ex *x_ = &e->x;

    /* what is played: level, attacks, and a copy for drops and sparks */
    float pk = 0, sc = op_coef(4500, sr);
    for (int i = 0; i < n; i++) {
        float m = 0.5f * (L[i] + R[i]), am = fmaxf(fabsf(L[i]), fabsf(R[i]));
        if (am > pk) pk = am;
        unsigned k = (e->w + i) & ER_M;
        e->raw[0][k] = L[i]; e->raw[1][k] = R[i];
        e->sf1 += (m - e->sf1) * sc; e->sf2 += (e->sf1 - e->sf2) * sc;
        e->soft[k] = e->sf2;
        x_->lay[0][(x_->lw + i) & LY_M] = L[i]; x_->lay[1][(x_->lw + i) & LY_M] = R[i];
    }
    x_->lw += n;
    e->env = pk > e->env ? pk : e->env + (pk - e->env) * (1 - expf(-dt / 0.15f));
    int attack = 0;
    if (e->refr > 0) e->refr -= n;
    else if (e->env > 0.01f && e->env > 1.7f * e->slow) { attack = 1; e->refr = (int)(0.09f * sr); }
    e->slow += (e->env - e->slow) * (1 - expf(-dt / (e->env > e->slow ? 0.05f : 0.25f)));
    e->lev = e_ss((20 * log10f(e->env + 1e-6f) + 48) / 38);

    /* memory */
    e->wave += (e->lev - e->wave) * (1 - expf(-dt / (e->lev > e->wave ? 0.7f : 3.0f)));
    float hot = v[EV_HEAT], cool = 5.5f - 3.5f * W;                       /* water cools the fire sooner */
    e->heat += (e->lev - e->heat) * (1 - expf(-dt / (e->lev > e->heat ? 2.2f - 1.4f * hot : cool)));
    float T = e->heat;
    x_->sed += (e->lev - x_->sed) * (1 - expf(-dt / (e->lev > x_->sed ? 4.0f : 12.0f)));
    ex_gusts(x_, dt, e->lev, attack);

    if (W + F + A + E < 2e-4f && t[EV_WATER] + t[EV_FIRE] + t[EV_AIR] + t[EV_EARTH] <= 0) { if (e->idle < (1 << 29)) e->idle += n; }
    else {
        if (e->idle > (int)(4 * sr)) {                                    /* waking up: old lines are stale */
            memset(e->decho, 0, sizeof(e->decho)); memset(e->ash, 0, sizeof(e->ash)); memset(e->cl, 0, sizeof(e->cl));
            ex_wake(x_);
            memset(e->dr, 0, sizeof(e->dr)); memset(e->sp, 0, sizeof(e->sp));
        }
        e->idle = 0;
    }
    if (e->idle > (int)(4 * sr)) { e->w += n; return; }

    float DL[32], DR[32];
    for (int i = 0; i < n; i++) { DL[i] = L[i]; DR[i] = R[i]; }
    float in = 1.0f / n;

    /* two elements: near 50 / 50 both step back, and their state takes over */
    float mx_[6] = {e_ss(4.4f * W * F), e_ss(4.4f * W * A), e_ss(4.4f * W * E), e_ss(4.4f * F * A), e_ss(4.4f * F * E), e_ss(4.4f * A * E)};
    e->mstate = 0;
    for (int k = 0; k < 6; k++) if (mx_[k] > e->mstate) e->mstate = mx_[k];
    W *= (1 - 0.9f * mx_[0]) * (1 - 0.8f * mx_[1]) * (1 - 0.75f * mx_[2]);
    F *= (1 - 0.95f * mx_[0]) * (1 - 0.7f * mx_[4]);
    A *= (1 - 0.8f * mx_[1]) * (1 - 0.5f * mx_[5]);
    E *= (1 - 0.75f * mx_[2]) * (1 - 0.7f * mx_[4]) * (1 - 0.6f * mx_[5]);
    float wild = mx_[3], ig = 1;
    if (wild > 0) {                                                       /* wildfire: every gust feeds the flames */
        ig = 0.25f + 1.6f * x_->gust; F = clampf(F * (1 + 1.1f * wild), 0, 1); T = clampf(T * (1 + wild * (ig - 1)), 0, 1);
    }
    ex_earth(x_, E, (int)clampf(t[EV_MATTER] + 0.5f, 0, 3), v[EV_WEIGHT], v[EV_SLIDE], v[EV_LAYERS], e->env, attack, L, R, n, sr, e->w);
    ex_air(x_, A, v[EV_BREATH], v[EV_WIND], v[EV_HEIGHT], e->env, L, R, n, sr, e->w);

    /* ---------------------------------------------------------------- FIRE */
    {
        /* the flame: a Lorenz system, really chaotic, never the same twice; faster when hotter */
        float h = dt * (2.5f + 5.0f * T + 5.0f * wild * x_->gust);
        float x = e->lx, y = e->ly, z = e->lz;
        e->lx = x + h * 10 * (y - x); e->ly = y + h * (x * (28 - z) - y); e->lz = z + h * (x * y - 8.0f / 3 * z);
        float fl[2] = {clampf(e->lx / 18, -1, 1), clampf(e->ly / 24, -1, 1)};
        float amt = F * v[EV_FLAME] * (0.25f + 0.75f * T);
        float drv = 1 + F * hot * (0.06f + 0.94f * T) * 44, bias = 0.35f * F * hot * T;
        float ref = 0.3f * drv, comp = 0.3f / (ref / sqrtf(1 + ref * ref));
        comp *= 1 - 0.62f * e_ss(F * 1.5f) * T * (0.4f + 0.6f * hot);
        float mix = e_ss(F * 4), asend = 0.75f * F * v[EV_ASH], afb = 0.66f + 0.2f * v[EV_ASH];
        float ac = op_coef(4200 - 2200 * v[EV_ASH], sr), gc = 1 - expf(-1 / (0.004f * sr)), dc = op_coef(12, sr), pc = op_coef(900, sr);
        int hold = 1 + (int)(7 * v[EV_ASH]);
        float gt[2], bt[2];
        for (int c = 0; c < 2; c++) {
            float dip = 0.5f - 0.5f * fl[c];
            gt[c] = 1 - 0.85f * amt * dip;
            bt[c] = op_coef(15000 * exp2f(-4.2f * amt * dip - 1.2f * F * hot * T), sr);
            if ((e->aseg[c] -= n) <= 0) {                                 /* ash: pieces go missing, more each time round */
                e->aseg[c] = (int)((0.03f + 0.09f * rnd01(&e->rnd)) * sr);
                e->agt[c] = rnd01(&e->rnd) < 0.2f + 0.3f * v[EV_ASH] ? 0.0f : 1.0f;
            }
        }
        float mix0 = e->fmix, drv0 = e->drv, bias0 = e->bias, comp0 = e->comp, as0 = e->aout;
        int len[2] = {(int)(0.293f * sr), (int)(0.411f * sr)};
        for (int i = 0; i < n; i++) {
            float q = (i + 1) * in, d = drv0 + (drv - drv0) * q, b = bias0 + (bias - bias0) * q, cm = comp0 + (comp - comp0) * q;
            float mx = mix0 + (mix - mix0) * q, as = as0 + (asend - as0) * q;
            float b0 = b / sqrtf(1 + b * b), em = 2.2f * mx;
            float s[2] = {L[i], R[i]};
            int take = ++e->acnt >= hold;
            if (take) e->acnt = 0;
            unsigned k = (e->w + i) & EL_M;
            for (int c = 0; c < 2; c++) {
                e->pre[c] += (s[c] - e->pre[c]) * pc;                       /* the highs catch fire first */
                float u = (s[c] + em * (s[c] - e->pre[c])) * d + b, y = (e_sat(e->px[c], u) - b0) * cm;
                e->px[c] = u;
                e->dcy[c] += (y - e->dcy[c]) * dc; y -= e->dcy[c];
                e->flp[c] += (y - e->flp[c]) * (e->fb[c] + (bt[c] - e->fb[c]) * q);
                y = e->flp[c] * (e->fg[c] + (gt[c] - e->fg[c]) * q);
                y = s[c] + (y - s[c]) * mx;
                /* ash loop (crossed left / right) */
                float r = e->ash[1 - c][(k - (unsigned)len[c]) & EL_M];
                e->alp[c] += (r - e->alp[c]) * ac;
                if (take) e->ahold[c] = e->alp[c];
                e->agate[c] += (e->agt[c] - e->agate[c]) * gc;
                float o = e->alp[c] + (e->ahold[c] - e->alp[c]) * 0.5f * v[EV_ASH];
                o *= e->agate[c];
                e->ash[c][k] = clampf(y * as + o * afb, -1.5f, 1.5f);
                s[c] = y + o;
            }
            L[i] = s[0]; R[i] = s[1];
        }
        e->fmix = mix; e->drv = drv; e->bias = bias; e->comp = comp; e->aout = asend;
        for (int c = 0; c < 2; c++) { e->fg[c] = gt[c]; e->fb[c] = bt[c]; }
    }

    /* ---------------------------------------------------------------- WATER */
    {
        static const float WR[4] = {0.11f, 0.27f, 0.43f, 0.71f};
        float sp = 0.7f + 0.6f * e->wave, sw[2] = {0, 0};
        for (int k = 0; k < 4; k++) {
            e->wph[k] += dt * WR[k] * sp * (1 + 0.6f * e_nz(e));
            if (e->wph[k] >= 1) e->wph[k] -= 1;
            float g = k == 0 ? 0.35f : k == 1 ? 0.3f : k == 2 ? 0.2f : 0.15f;
            sw[0] += g * sinf((float)TWO_PI * e->wph[k]);
            sw[1] += g * sinf((float)TWO_PI * (e->wph[k] + 0.13f + 0.09f * k));
        }
        float rough = 0.25f + 0.75f * e->wave;                            /* calm water still moves a little */
        e->surf = sw[0] * rough;
        float cd = W * v[EV_CURRENT], mix = e_ss(W * 4), dep = (1 - powf(1 - W, 1.65f)) * v[EV_DEPTH];   /* closes early */
        float dtg[2], fc = 18000 * exp2f(-7.6f * dep) * exp2f(0.8f * dep * e->surf);
        fc = clampf(fc, 140, 0.42f * sr);
        float g1 = tanf(PI_F * fc / sr), k1 = 1.4f - 0.6f * dep;
        for (int c = 0; c < 2; c++) dtg[c] = 2 + cd * 0.022f * sr * (0.52f + 0.5f * sw[c] * rough);
        float g0 = e->wg, k0 = e->wk, m0 = e->wmix, dc0[2] = {e->dcur[0], e->dcur[1]};
        /* the wave moves slowly: glide the delay too, so a knob turn bends the pitch instead of clicking */
        float dg = 1 - expf(-dt / 0.05f);
        for (int c = 0; c < 2; c++) e->dcur[c] += (dtg[c] - e->dcur[c]) * dg;
        float mk = 1 + 0.9f * dep;
        for (int i = 0; i < n; i++) {
            float q = (i + 1) * in, g = g0 + (g1 - g0) * q, kk = k0 + (k1 - k0) * q, mx = m0 + (mix - m0) * q;
            float s[2] = {L[i], R[i]};
            unsigned w = e->w + i;
            for (int c = 0; c < 2; c++) {
                e->cl[c][w & EW_M] = s[c];
                float x = rd_herm(e->cl[c], EW_M, (w & EW_M) + EW_N, dc0[c] + (e->dcur[c] - dc0[c]) * q);
                x = e_lp(&e->lp1[c], x, g, 1.4f);
                x = e_lp(&e->lp2[c], x, g, kk) * mk;
                s[c] += (x - s[c]) * mx;
            }
            L[i] = s[0]; R[i] = s[1];
        }
        e->wg = g1; e->wk = k1; e->wmix = mix;
    }

    /* ---------------------------------------------------------------- drops: bits of each attack, tuned, falling back */
    float dam = W * v[EV_DROPS];
    if (dam > 0.01f) {
        if (attack) { int c = 1 + (int)(rnd01(&e->rnd) * (1.5f + 3.5f * v[EV_DROPS])); while (c--) e_drop(e, sr, 1.5f * sqrtf(dam)); }
        if (e->lev > 0.15f && rnd01(&e->rnd) < dt * 2.5f * dam * e->wave) e_drop(e, sr, 0.9f * sqrtf(dam));
    }
    {
        float lpc = op_coef(3800, sr);
        unsigned dlen = (unsigned)(0.237f * sr);
        for (int i = 0; i < n; i++) {
            float ol = 0, or_ = 0;
            for (int k = 0; k < NDROP; k++) {
                Drop *d = &e->dr[k];
                if (!d->on) continue;
                if (d->wait > 0) { if (--d->wait == 0) e->drops++; continue; }
                float x = e_lin(e->soft, ER_M, d->pos), q = (float)d->t / d->len, up = d->t < 72 ? d->t / 72.0f : 1;
                x *= up * (1 - q) * (1 - q) * (1 - q);
                d->pos += d->inc + d->rise * d->t;
                if (d->pos >= ER_N) d->pos -= ER_N;
                ol += x * d->gl; or_ += x * d->gr;
                if (++d->t >= d->len) d->on = 0;
            }
            unsigned k = (e->w + i) & EL_M;
            float el = e->decho[1][(k - dlen) & EL_M], er = e->decho[0][(k - dlen) & EL_M];
            e->dlp[0] += (el - e->dlp[0]) * lpc; e->dlp[1] += (er - e->dlp[1]) * lpc;
            e->decho[0][k] = ol + 0.52f * e->dlp[0]; e->decho[1][k] = or_ + 0.52f * e->dlp[1];
            L[i] += ol + 0.6f * e->dlp[0]; R[i] += or_ + 0.6f * e->dlp[1];
        }
    }

    /* ---------------------------------------------------------------- sparks: tiny high bits of the sound + crackle */
    float sam = F * v[EV_SPARKS] * T * (1 - 0.7f * W) * (1 + 3 * wild * x_->gust);
    if (sam > 0.002f && rnd01(&e->rnd) < dt * 34 * sam) e_spark(e, sr, 0.9f * sqrtf(sam));
    {
        float hc = op_coef(2600, sr);
        for (int i = 0; i < n; i++) {
            float o[2] = {0, 0};
            for (int k = 0; k < NSPARK; k++) {
                Spark *s = &e->sp[k];
                if (!s->on) continue;
                float q = (float)s->t / s->len, env = (1 - q) * (1 - q) * (s->t < 12 ? s->t / 12.0f : 1);
                float nz = e_nz(e) * s->nz * env * env;
                o[0] += (1.6f * e_lin(e->raw[0], ER_M, s->pos) * env + nz) * s->gl;
                o[1] += (1.6f * e_lin(e->raw[1], ER_M, s->pos) * env + nz) * s->gr;
                s->pos += s->inc; if (s->pos >= ER_N) s->pos -= ER_N;
                if (++s->t >= s->len) s->on = 0;
            }
            e->shp[0] += (o[0] - e->shp[0]) * hc; e->shp[1] += (o[1] - e->shp[1]) * hc;
            L[i] += o[0] - e->shp[0]; R[i] += o[1] - e->shp[1];
        }
    }

    /* ---------------------------------------------------------------- the states: they replace the sound, not add to it */
    if (mx_[5] > 0.001f) ex_dust(x_, mx_[5], e->lev, sr, n, e->w + n);
    float OL[32], OR[32];
    for (int j = 0; j < 5; j++) {
        static const int S[5] = {0, 1, 2, 4, 5};
        int k = S[j]; float s0 = e->mix[k], s1 = mx_[k];
        e->mix[k] = s1;
        if (s0 < 1e-4f && s1 < 1e-4f) continue;
        if (k == 1 && mx_[0] >= s1 && mx_[0] > 1e-4f) continue;            /* one cloud at a time */
        if (k == 0 && mx_[1] > s1) continue;
        if (k < 2) ex_cloud(x_, (const float (*)[ER_N])e->raw, e->w + n, k == 1 ? 1.0f : 0.0f, e->heat, e->env, attack, OL, OR, n, sr);
        else if (k == 2) ex_mud(x_, e->lev, attack, DL, DR, OL, OR, n, sr);
        else if (k == 4) ex_lava(x_, e->heat, e->lev, e->env, DL, DR, OL, OR, n, sr);
        else { memset(OL, 0, sizeof(OL)); memset(OR, 0, sizeof(OR)); }     /* dust: the grains come below */
        float full = k == 5 ? 0.72f : 0.97f;
        for (int i = 0; i < n; i++) {
            float g = s0 + (s1 - s0) * (i + 1) * in;
            L[i] = L[i] * (1 - full * g) + OL[i] * g; R[i] = R[i] * (1 - full * g) + OR[i] * g;
        }
    }
    ex_grains(x_, (const float (*)[ER_N])e->raw, e->soft, L, R, n, sr);
    e->w += n;
}

static void elem_block(Elem *e, const float *t, float *L, float *R, int n, float sr) {
    x_fast();
    for (int i = 0; i < n; i += 32) elem_core(e, t, L + i, R + i, n - i < 32 ? n - i : 32, sr);
}
