/* KTVibes voice dynamics: compressor, de-esser and limiter as LADSPA plugins for PipeWire's filter-chain.
 * MIT licence, like the rest of KTVibes. None of them looks ahead, so none adds latency: each sample leaves in
 * the same audio cycle it arrived in. voice.py compiles this file with the system's C compiler on first use.
 *
 * The LADSPA interface is declared here rather than included, so building needs no extra package; the
 * layout below is the one every LADSPA host (PipeWire included) expects. */
#include <math.h>
#include <stdlib.h>

typedef float Data;
typedef struct Descriptor {
    unsigned long id; const char *label; int properties; const char *name, *maker, *copyright;
    unsigned long port_count; const int *ports; const char *const *port_names; const struct Hint *hints;
    void *data;
    void *(*instantiate)(const struct Descriptor *, unsigned long rate);
    void (*connect_port)(void *, unsigned long port, Data *where);
    void (*activate)(void *);
    void (*run)(void *, unsigned long count);
    void (*run_adding)(void *, unsigned long count);
    void (*set_run_adding_gain)(void *, Data gain);
    void (*deactivate)(void *);
    void (*cleanup)(void *);
} Descriptor;
typedef struct Hint { int hint; Data lower, upper; } Hint;
enum { IN = 1, OUT = 2, CONTROL = 4, AUDIO = 8, HARD_RT = 4, BOUNDED = 3 };

#define DB(x) (20.0f * log10f(x))
#define GAIN(db) powf(10.0f, (db) / 20.0f)
#define TINY 1e-12f  /* keeps levels away from log(0) and denormals */

static float coef(double seconds, double rate) { return (float)(1.0 - exp(-1.0 / (seconds * rate))); }

/* ---- Compressor: RMS level, soft knee, smoothed gain. -------------------------------------------- */
enum { C_IN, C_OUT, C_THRESHOLD, C_RATIO, C_KNEE, C_ATTACK, C_RELEASE, C_MAKEUP, C_REDUCTION, C_PORTS };
typedef struct { Data *p[C_PORTS]; double rate; float power, cut; } Compressor;

static float knee(float over, float ratio, float width) {
    /* Gain reduction in dB for a level `over` dB above the threshold (Giannoulis, Massberg and Reiss, 2012). */
    float slope = 1.0f - 1.0f / ratio;
    if (2.0f * over <= -width) return 0.0f;
    if (2.0f * over >= width) return slope * over;
    float into = over + width / 2.0f;
    return slope * into * into / (2.0f * width);
}

static void compress(void *h, unsigned long count) {
    Compressor *c = h;
    float threshold = *c->p[C_THRESHOLD], ratio = fmaxf(1.0f, *c->p[C_RATIO]), width = fmaxf(0.01f, *c->p[C_KNEE]);
    float rms = coef(0.010, c->rate);  /* 10 ms: follows syllables, ignores single cycles of low notes */
    float attack = coef(*c->p[C_ATTACK] / 1000.0f, c->rate), release = coef(*c->p[C_RELEASE] / 1000.0f, c->rate);
    float makeup = GAIN(*c->p[C_MAKEUP]), most = 0.0f;
    for (unsigned long i = 0; i < count; i++) {
        float x = c->p[C_IN][i];
        c->power += rms * (x * x - c->power) + TINY;
        float want = knee(10.0f * log10f(c->power) - threshold, ratio, width);
        c->cut += (want > c->cut ? attack : release) * (want - c->cut);
        c->p[C_OUT][i] = x * GAIN(-c->cut) * makeup;
        most = fmaxf(most, c->cut);
    }
    if (c->p[C_REDUCTION]) *c->p[C_REDUCTION] = most;
}

/* ---- De-esser: a high shelf that dips only while the hiss outweighs the rest of the voice. ----------
 * Comparing the hiss with the whole voice, instead of with a fixed level, works at any microphone gain.
 * At 0 dB the shelf passes the voice untouched; it is retuned every few samples as the cut moves. */
enum { D_IN, D_OUT, D_FREQ, D_THRESHOLD, D_RANGE, D_ATTACK, D_RELEASE, D_REDUCTION, D_PORTS };
typedef struct { float b0, b1, b2, a1, a2, z1, z2; } Biquad;
typedef struct { Data *p[D_PORTS]; double rate; Biquad shelf, listen; float freq, high, all, cut, tuned; unsigned tick; } Deesser;

static void bandpass(Biquad *q, double freq, double rate, double width) {
    double w = 2 * M_PI * freq / rate, a = sin(w) / (2 * width), n = 1 + a;
    q->b0 = a / n, q->b1 = 0, q->b2 = -a / n, q->a1 = -2 * cos(w) / n, q->a2 = (1 - a) / n;
}
static void highshelf(Biquad *q, double freq, double rate, double db) {  /* RBJ cookbook, slope 1: no overshoot */
    double A = pow(10, db / 40), w = 2 * M_PI * freq / rate, c = cos(w), r = 2 * sqrt(A) * sin(w) / 2 * M_SQRT2;
    double n = (A + 1) - (A - 1) * c + r;
    q->b0 = A * ((A + 1) + (A - 1) * c + r) / n, q->b1 = -2 * A * ((A - 1) + (A + 1) * c) / n;
    q->b2 = A * ((A + 1) + (A - 1) * c - r) / n, q->a1 = 2 * ((A - 1) - (A + 1) * c) / n, q->a2 = ((A + 1) - (A - 1) * c - r) / n;
}
static float step(Biquad *q, float x) {  /* transposed direct form II: copes with coefficients that move */
    float y = q->b0 * x + q->z1;
    q->z1 = q->b1 * x - q->a1 * y + q->z2;
    q->z2 = q->b2 * x - q->a2 * y;
    if (fabsf(q->z1) < 1e-20f) q->z1 = 0;  /* after silence the state would decay into slow denormal numbers */
    if (fabsf(q->z2) < 1e-20f) q->z2 = 0;
    return y;
}

static void deess(void *h, unsigned long count) {
    Deesser *d = h;
    float freq = fminf(fmaxf(*d->p[D_FREQ], 2000.0f), (float)d->rate * 0.4f);
    if (freq != d->freq) {
        bandpass(&d->listen, freq * 1.2f, d->rate, 0.8);  /* hears about 4-11 kHz, where an "s" hisses */
        d->freq = freq, d->tuned = -1;
    }
    float threshold = *d->p[D_THRESHOLD], range = fmaxf(0.0f, *d->p[D_RANGE]), level = coef(0.002, d->rate);
    float attack = coef(*d->p[D_ATTACK] / 1000.0f, d->rate), release = coef(*d->p[D_RELEASE] / 1000.0f, d->rate), most = 0.0f;
    for (unsigned long i = 0; i < count; i++) {
        float x = d->p[D_IN][i], hiss = step(&d->listen, x);
        d->high += level * (hiss * hiss - d->high) + TINY;
        d->all += level * (x * x - d->all) + TINY;
        /* Each dB the hiss rises above `threshold` (relative to the whole voice) takes a dB off, up to `range`. */
        float want = fminf(range, fmaxf(0.0f, 10.0f * log10f(d->high / d->all) - threshold));
        d->cut += (want > d->cut ? attack : release) * (want - d->cut);
        if ((d->tick++ & 15) == 0 && fabsf(d->cut - d->tuned) > 0.01f) {  /* 1/3 ms steps: far finer than the attack */
            highshelf(&d->shelf, d->freq, d->rate, -d->cut);
            d->tuned = d->cut;
        }
        d->p[D_OUT][i] = step(&d->shelf, x);
        most = fmaxf(most, d->cut);
    }
    if (d->p[D_REDUCTION]) *d->p[D_REDUCTION] = most;
}

/* ---- Limiter: both channels share one gain, which drops at once and recovers smoothly. ------------
 * Without lookahead the gain changes on the loud sample itself, so it bends the wave a little; it
 * only acts on peaks that would otherwise clip, and caps samples (not the true peak between them). */
enum { L_IN_L, L_IN_R, L_OUT_L, L_OUT_R, L_CEILING, L_RELEASE, L_REDUCTION, L_PORTS };
typedef struct { Data *p[L_PORTS]; double rate; float gain; } Limiter;

static void limit(void *h, unsigned long count) {
    Limiter *l = h;
    float ceiling = GAIN(*l->p[L_CEILING]), release = coef(*l->p[L_RELEASE] / 1000.0f, l->rate), least = 1.0f;
    for (unsigned long i = 0; i < count; i++) {
        float left = l->p[L_IN_L][i], right = l->p[L_IN_R][i], peak = fmaxf(fabsf(left), fabsf(right));
        float want = peak > ceiling ? ceiling / peak : 1.0f;
        l->gain = want < l->gain ? want : l->gain + release * (want - l->gain);
        l->p[L_OUT_L][i] = left * l->gain;
        l->p[L_OUT_R][i] = right * l->gain;
        least = fminf(least, l->gain);
    }
    if (l->p[L_REDUCTION]) *l->p[L_REDUCTION] = -DB(least);
}

/* ---- Plumbing --------------------------------------------------------------------------------------- */
#define PLUGIN(Type, ports_count, reset)                                                                     \
    static void *new_##Type(const Descriptor *d, unsigned long rate) {                                     \
        Type *t = calloc(1, sizeof(Type));                                                                 \
        (void)d;                                                                                           \
        if (t) t->rate = rate;                                                                             \
        return t;                                                                                          \
    }                                                                                                      \
    static void connect_##Type(void *h, unsigned long port, Data *where) {                                 \
        if (port < ports_count) ((Type *)h)->p[port] = where;                                              \
    }                                                                                                      \
    static void activate_##Type(void *h) { Type *t = h; reset; }

PLUGIN(Compressor, C_PORTS, (t->power = TINY, t->cut = 0))
PLUGIN(Deesser, D_PORTS, (t->freq = 0, t->high = t->all = TINY, t->cut = 0, t->tick = 0, t->shelf = t->listen = (Biquad){1, 0, 0, 0, 0, 0, 0}))
PLUGIN(Limiter, L_PORTS, (t->gain = 1))

#define AIN (IN | AUDIO)
#define AOUT (OUT | AUDIO)
#define CIN (IN | CONTROL)
#define COUT (OUT | CONTROL)
#define R(lo, hi) {BOUNDED, lo, hi}

static const int compressor_ports[] = {AIN, AOUT, CIN, CIN, CIN, CIN, CIN, CIN, COUT};
static const char *const compressor_names[] = {"In", "Out", "Threshold", "Ratio", "Knee", "Attack", "Release", "Makeup", "Reduction"};
static const Hint compressor_hints[] = {{0}, {0}, R(-60, 0), R(1, 20), R(0, 24), R(.1f, 100), R(10, 1000), R(0, 12), {0}};

static const int deesser_ports[] = {AIN, AOUT, CIN, CIN, CIN, CIN, CIN, COUT};
static const char *const deesser_names[] = {"In", "Out", "Frequency", "Threshold", "Range", "Attack", "Release", "Reduction"};
static const Hint deesser_hints[] = {{0}, {0}, R(2000, 12000), R(-30, 10), R(0, 12), R(.1f, 20), R(10, 500), {0}};

static const int limiter_ports[] = {AIN, AIN, AOUT, AOUT, CIN, CIN, COUT};
static const char *const limiter_names[] = {"In L", "In R", "Out L", "Out R", "Ceiling", "Release", "Reduction"};
static const Hint limiter_hints[] = {{0}, {0}, {0}, {0}, R(-12, 0), R(1, 1000), {0}};

static void cleanup(void *h) { free(h); }

#define DESCRIBE(n, label, name, Type, run_it, base)                                                     \
    {n, label, HARD_RT, name, "KTVibes", "MIT", sizeof base##_ports / sizeof(int), base##_ports, base##_names, \
     base##_hints, 0, new_##Type, connect_##Type, activate_##Type, run_it, 0, 0, 0, cleanup}

static const Descriptor plugins[] = {
    DESCRIBE(0x4B540001, "compressor", "KTVibes voice compressor", Compressor, compress, compressor),
    DESCRIBE(0x4B540002, "deesser", "KTVibes de-esser", Deesser, deess, deesser),
    DESCRIBE(0x4B540003, "limiter", "KTVibes stereo limiter", Limiter, limit, limiter),
};

const Descriptor *ladspa_descriptor(unsigned long index) {
    return index < sizeof plugins / sizeof *plugins ? &plugins[index] : 0;
}
