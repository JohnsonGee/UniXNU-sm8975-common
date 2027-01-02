// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtAudio/Audio.h"
#include "ArtAudio/Codes.h"

// Each step is one command. The steps before RUN happen in this order.
enum { FREE, MAP, CLOCK, OPEN, SHAPE, FORMAT, PREPARE, START, RUN, STOP, CLOSE, CLOCK_OFF, UNMAP, OVER };
enum { OURS, SHOWN, GIVEN, THEIRS };  // states of a period
enum {
    ANSWER_MS = 5000,  // that a command may take
    SILENT_MS = 5000,  // without a period coming back
    AGAIN_MS = 1000, TRIES = 60,  // asking whether the services are ready
    NOBODY = ART_AUDIO_STREAMS    // the question for that is not from a stream
};
#define STREAM_PORTS UINT32_C(0x10000000)
enum { PERIOD_BITS = 4 };  // of a token, the rest is the number of the run

static uint32_t frame_bytes(const struct ArtFormat *f)
{
    return (f->bits == 16 ? 2 : 4)*(uint32_t)f->channels;
}

static uint32_t period_bytes(const struct ArtStream *p)
{
    return p->frames*frame_bytes(&p->format);
}

static uint32_t pages(const struct ArtStream *p)
{
    return (p->periods*period_bytes(p) + ART_AUDIO_PAGE - 1) / ART_AUDIO_PAGE*ART_AUDIO_PAGE;
}

static uint32_t ones(uint32_t mask)
{
    uint32_t count = 0;
    for (; mask; mask &= mask - 1) ++count;
    return count;
}

static bool format_fits(const struct ArtFormat *f)
{
    return f->rate >= 8000 && f->rate <= 384000 && (f->bits == 16 || f->bits == 24 || f->bits == 32) &&
           art_audio_places(f->channels);
}

static bool endpoint_fits(const struct ArtEndpoint *e)
{
    if (!format_fits(&e->format) || !e->lines || !e->clock != !e->hertz) return false;
    switch (e->kind) {
    case ART_ENDPOINT_I2S: return e->lines <= 4 && e->format.channels <= 2;
    case ART_ENDPOINT_CODEC: return ones(e->lines) == e->format.channels;
    case ART_ENDPOINT_SLOTS:
        return e->count && e->count <= 32 && e->slots && !((uint64_t)e->slots >> e->count) &&
               e->width >= e->format.bits && e->width <= 32 && e->mode <= 2 && e->sync <= 2 && e->delay <= 2 &&
               ones(e->slots)*ones(e->lines) == e->format.channels;
    default: return false;
    }
}

static bool plan_fits(const struct ArtStream *p)
{
    return format_fits(&p->format) && endpoint_fits(&p->endpoint) && p->samples && !((uintptr_t)p->samples % 4) &&
           p->address && !(p->address % ART_AUDIO_PAGE) && p->frames && p->frames <= p->format.rate &&
           p->periods >= 2 && p->periods <= ART_AUDIO_PERIODS && p->address + pages(p) > p->address;
}

static bool used(const struct ArtAudio *a, uint32_t stream)
{
    return a->streams[stream].step != FREE && a->streams[stream].step != OVER;
}

bool art_audio_holds(const struct ArtAudio *a)
{
    for (uint32_t i = 0; a && i < ART_AUDIO_STREAMS; ++i) if (used(a, i)) return true;
    return false;
}

bool art_audio_open(struct ArtAudio *a, struct ArtGlink *link, uint32_t channel, void *message, uint32_t bytes)
{
    if (!a) return false;
    for (uint32_t i = 0; i < ART_AUDIO_STREAMS; ++i) if (a->streams[i].step != FREE) return false;
    a->ready = a->busy = a->broken = a->told = false;
    a->strays = a->silent = a->tries = 0;
    a->limit = 0;
    return art_gpr_open(&a->gpr, link, channel, message, bytes);
}

// Nobody answers any more. Without a stream this is only the end of a connection.
static void lose(struct ArtAudio *a)
{
    a->ready = a->busy = false;
    a->tries = 0;
    a->limit = 0;
    if (art_audio_holds(a)) a->broken = true;
}

bool art_audio_feed(struct ArtAudio *a, enum ArtGlinkEvent event, uint32_t bytes)
{
    if (!a) return false;
    if (event != ART_GLINK_RECORD && event != ART_GLINK_NOTHING) lose(a);
    return art_gpr_feed(&a->gpr, event, bytes);
}

void art_audio_off(struct ArtAudio *a)
{
    if (!a) return;
    (void)art_gpr_feed(&a->gpr, ART_GLINK_CLOSED, 0);
    a->ready = a->busy = a->broken = a->told = false;
    for (uint32_t i = 0; i < ART_AUDIO_STREAMS; ++i) {
        if (!used(a, i)) continue;
        if (!a->streams[i].stopping) a->streams[i].failed = true;
        a->streams[i].step = OVER;
    }
}

// Two streams of one interface in the same direction would mix up its settings. Both
// directions of a serial interface have the same frames, and a clock has one frequency.
static bool clash(const struct ArtStream *a, const struct ArtStream *b)
{
    const struct ArtEndpoint *const x = &a->endpoint, *const y = &b->endpoint;
    if (x->clock && x->clock == y->clock && x->hertz != y->hertz) return true;
    if (x->kind != y->kind || x->group != y->group || x->index != y->index) return false;
    return a->record == b->record || (x->kind != ART_ENDPOINT_CODEC && x->format.rate != y->format.rate);
}

bool art_audio_start(struct ArtAudio *a, uint32_t stream, const struct ArtStream *plan)
{
    if (!a || stream >= ART_AUDIO_STREAMS || !a->ready || a->broken || a->streams[stream].step != FREE || !plan ||
        !plan_fits(plan)) return false;
    for (uint32_t i = 0; i < ART_AUDIO_STREAMS; ++i)
        if (a->streams[i].step != FREE && clash(a->streams[i].plan, plan)) return false;
    a->streams[stream].plan = plan;
    a->streams[stream].step = MAP;
    a->streams[stream].run = a->runs++;
    a->streams[stream].handle = 0;
    a->streams[stream].mapped = a->streams[stream].clocked = a->streams[stream].opened = false;
    a->streams[stream].started = a->streams[stream].stopping = a->streams[stream].failed = false;
    a->streams[stream].told = false;
    return true;
}

// The next step back, or the end if the ADSP has nothing of the stream any more
static void retreat(struct ArtAudio *a, uint32_t i)
{
    a->streams[i].step = a->streams[i].started ? STOP : a->streams[i].opened ? CLOSE :
                         a->streams[i].clocked ? CLOCK_OFF : a->streams[i].mapped ? UNMAP : OVER;
}

static void fail(struct ArtAudio *a, uint32_t i)
{
    a->streams[i].failed = true;
    if (a->streams[i].step == RUN) retreat(a, i);
}

void art_audio_stop(struct ArtAudio *a, uint32_t stream)
{
    if (!a || stream >= ART_AUDIO_STREAMS || !used(a, stream)) return;
    a->streams[stream].stopping = true;
    if (a->streams[stream].step == RUN) retreat(a, stream);
}

bool art_audio_give(struct ArtAudio *a, uint32_t stream, uint32_t frames)
{
    if (!a || stream >= ART_AUDIO_STREAMS || a->streams[stream].step != RUN) return false;
    const struct ArtStream *const p = a->streams[stream].plan;
    const uint32_t period = a->streams[stream].give;
    if (a->streams[stream].periods[period].state != SHOWN) return false;
    if (!p->record) {
        // Without volatile the compiler would call memset.
        if (frames > p->frames) frames = p->frames;
        a->silent += p->frames - frames;
        volatile uint16_t *const half = (volatile uint16_t *)p->samples + period*(period_bytes(p) / 2);
        for (uint32_t i = frames*(frame_bytes(&p->format) / 2); i < period_bytes(p) / 2; ++i) half[i] = 0;
    }
    a->streams[stream].periods[period].state = GIVEN;
    a->streams[stream].give = (period + 1) % p->periods;
    return true;
}

// Commands

static struct ArtGraph graph_of(const struct ArtAudio *a, uint32_t i)
{
    const struct ArtStream *const p = a->streams[i].plan;
    return (struct ArtGraph){i, p->record, &p->format, &p->endpoint};
}

static void write_command(struct ArtAudio *a)
{
    struct ArtAudioCommand *const c = &a->command;
    const uint32_t i = a->turn;
    if (i == NOBODY) { art_command_state(c); return; }
    const struct ArtGraph g = graph_of(a, i);
    const struct ArtStream *const p = a->streams[i].plan;
    switch (a->streams[i].step) {
    case MAP: art_command_map(c, p->address, pages(p)); return;
    case CLOCK: art_command_clock(c, &p->endpoint, true); return;
    case OPEN: art_command_open(c, &g); return;
    case SHAPE: art_command_shape(c, &g); return;
    case FORMAT: art_command_format(c, &g); return;
    case PREPARE: art_command_graph(c, &g, ART_ASK_PREPARE); return;
    case START: art_command_graph(c, &g, ART_ASK_START); return;
    case STOP: art_command_graph(c, &g, ART_ASK_STOP); return;
    case CLOSE: art_command_graph(c, &g, ART_ASK_CLOSE); return;
    case CLOCK_OFF: art_command_clock(c, &p->endpoint, false); return;
    default: art_command_unmap(c, a->streams[i].handle); return;
    }
}

// Services hear from the same number of ours, and modules from the stream's own.
static uint32_t port_of(uint32_t to, uint32_t stream)
{
    return to <= ART_SERVICE_CLOCKS ? to : STREAM_PORTS + stream;
}

static enum ArtSent send(struct ArtAudio *a, uint32_t stream, uint32_t token)
{
    const struct ArtAudioCommand *const c = &a->command;
    const struct ArtPacket packet = {port_of(c->to, stream), c->to, token, c->opcode, c->words, c->count};
    return art_gpr_send(&a->gpr, &packet);
}

// Somebody else still needs the clock of a stream, or has it already.
static bool clock_shared(const struct ArtAudio *a, uint32_t stream)
{
    for (uint32_t i = 0; i < ART_AUDIO_STREAMS; ++i)
        if (i != stream && used(a, i) && a->streams[i].clocked &&
            a->streams[i].plan->endpoint.clock == a->streams[stream].plan->endpoint.clock) return true;
    return false;
}

static void run(struct ArtAudio *a, uint32_t i, uint64_t now)
{
    a->streams[i].heard = now;
    a->streams[i].show = a->streams[i].give = a->streams[i].send = 0;
    for (uint32_t j = 0; j < ART_AUDIO_PERIODS; ++j)
        a->streams[i].periods[j].state = a->streams[i].plan->record ? GIVEN : OURS;
}

// The command of a stream's step was answered.
static void advance(struct ArtAudio *a, uint32_t i, bool done, uint64_t now)
{
    const uint32_t step = a->streams[i].step;
    if (!done) a->streams[i].failed = true;
    switch (step) {
    case MAP: a->streams[i].mapped = done; break;
    case CLOCK: a->streams[i].clocked = done; break;
    case OPEN: a->streams[i].opened = done; break;
    case START: a->streams[i].started = done; break;
    case STOP: a->streams[i].started = false; break;  // closing ends it in any case
    case CLOCK_OFF: a->streams[i].clocked = false; break;
    // The ADSP still has the memory, and nothing else can take it away.
    case CLOSE: case UNMAP:
        if (!done) { a->broken = true; return; }
        if (step == CLOSE) a->streams[i].opened = false;
        else a->streams[i].mapped = false;
        break;
    default: break;
    }
    if (step > RUN || a->streams[i].failed || a->streams[i].stopping) { retreat(a, i); return; }
    a->streams[i].step = step + 1;
    if (a->streams[i].step == CLOCK && !a->streams[i].plan->endpoint.clock) a->streams[i].step = OPEN;
    if (a->streams[i].step == FORMAT && a->streams[i].plan->record) a->streams[i].step = PREPARE;
    if (a->streams[i].step == RUN) run(a, i, now);
}

static bool waits(const struct ArtAudio *a, uint32_t i)
{
    return used(a, i) && a->streams[i].step != RUN;
}

// Choose the next command. There is only one at a time, and the streams take turns.
static bool choose(struct ArtAudio *a, uint64_t now)
{
    if (!a->ready) {
        if (a->tries == TRIES || now < a->limit) return false;
        ++a->tries;
        a->turn = NOBODY;
        return true;
    }
    const uint32_t last = a->turn;
    for (uint32_t n = 1; n <= ART_AUDIO_STREAMS; ++n) {
        const uint32_t i = (last + n) % ART_AUDIO_STREAMS;
        // A clock that is already on needs no command, and neither does one that stays on.
        while (waits(a, i) && (a->streams[i].step == CLOCK || a->streams[i].step == CLOCK_OFF) && clock_shared(a, i))
            advance(a, i, true, now);
        if (!waits(a, i)) continue;
        a->turn = i;
        return true;
    }
    return false;
}

static void work(struct ArtAudio *a, uint64_t now)
{
    if (a->broken || !a->gpr.open) return;
    if (!a->busy) {
        if (!choose(a, now)) return;
        a->busy = true;
        a->sent = false;
        a->limit = now + ANSWER_MS;
        if (!++a->token) ++a->token;
    }
    if (!a->sent) {
        write_command(a);
        a->to = a->command.to;
        a->opcode = a->command.opcode;
        a->sent = send(a, a->turn, a->token) == ART_SENT;
    }
    if (now < a->limit) return;
    a->busy = false;
    if (a->turn != NOBODY) a->broken = true;
}

// Answers

static void answer(struct ArtAudio *a, bool done, uint64_t now)
{
    a->busy = false;
    if (a->turn != NOBODY) { advance(a, a->turn, done, now); return; }
    a->ready = done;
    a->limit = now + AGAIN_MS;
}

// Every command has one kind of answer, and all of them may be refused.
static bool settle(struct ArtAudio *a, const struct ArtPacket *p, uint64_t now)
{
    const uint32_t asked = a->opcode;
    if (!a->busy || !a->sent || p->token != a->token || p->from != a->to || p->to != port_of(a->to, a->turn) ||
        !p->words) return false;
    const uint32_t first = p->data[0], second = p->words > 1 ? p->data[1] : UINT32_MAX;
    if (p->opcode == ART_ANSWER) {
        if (first != asked || p->words < 2) return false;
        // These have an answer of their own unless they are refused.
        if (!second && (asked == ART_ASK_STATE || asked == ART_ASK_MAP || asked == ART_ASK_CLOCK_ON ||
                        asked == ART_ASK_CLOCK_OFF)) return false;
        answer(a, !second, now);
        return true;
    }
    switch (asked) {
    case ART_ASK_STATE:
        if (p->opcode != ART_ANSWER_STATE) return false;
        answer(a, first == 1, now);
        return true;
    case ART_ASK_MAP:
        if (p->opcode != ART_ANSWER_MAP) return false;
        // Without a number the memory could never be taken back.
        if (!first) { a->busy = false; a->broken = true; return true; }
        a->streams[a->turn].handle = first;
        answer(a, true, now);
        return true;
    case ART_ASK_CLOCK_ON: case ART_ASK_CLOCK_OFF:
        if (p->opcode != (asked == ART_ASK_CLOCK_ON ? ART_ANSWER_CLOCK_ON : ART_ANSWER_CLOCK_OFF) ||
            p->words < 2) return false;
        answer(a, !second, now);
        return true;
    default: return false;
    }
}

// A period comes back. What belongs to an earlier run is for nobody.
static bool returned(struct ArtAudio *a, const struct ArtPacket *p, uint64_t now)
{
    const uint32_t i = p->to - STREAM_PORTS, period = p->token & ((1u << PERIOD_BITS) - 1);
    if (i >= ART_AUDIO_STREAMS) return false;
    if (a->streams[i].step != RUN || p->token >> PERIOD_BITS != a->streams[i].run << PERIOD_BITS >> PERIOD_BITS)
        return p->opcode == ART_ANSWER_WRITE || p->opcode == ART_ANSWER_READ;
    const struct ArtStream *const plan = a->streams[i].plan;
    const struct ArtGraph g = graph_of(a, i);
    if (p->from != art_graph_memory(&g) || period >= plan->periods || a->streams[i].periods[period].state != THEIRS)
        return false;
    const uint32_t all = period_bytes(plan), frame = frame_bytes(&plan->format);
    const uint32_t *const d = p->data;
    if (p->opcode == ART_ANSWER) {
        // Only a refusal: a buffer that was taken comes back later.
        if (p->words < 2 || !d[1]) return false;
        fail(a, i);
        return true;
    }
    if (p->opcode != (plan->record ? ART_ANSWER_READ : ART_ANSWER_WRITE) || p->words < (plan->record ? 6 : 4))
        return false;
    const uint64_t address = plan->address + period*all;
    const uint32_t *const place = plan->record ? d + 1 : d;
    const uint32_t status = plan->record ? d[0] : d[3], bytes = plan->record ? d[4] : all, from = plan->record ? d[5] : 0;
    if (status || place[0] != (uint32_t)address || place[1] != (uint32_t)(address >> 32) ||
        place[2] != a->streams[i].handle || bytes > all || from > all - bytes || bytes % frame || from % frame) {
        fail(a, i);
        return true;
    }
    a->streams[i].heard = now;
    a->streams[i].periods[period].from = from;
    a->streams[i].periods[period].bytes = bytes;
    a->streams[i].periods[period].state = OURS;
    return true;
}

static void receive(struct ArtAudio *a, uint64_t now)
{
    struct ArtPacket packet;
    if (!art_gpr_next(&a->gpr, &packet)) return;
    if (!settle(a, &packet, now) && !returned(a, &packet, now)) ++a->strays;
    art_gpr_done(&a->gpr);
}

// Periods

static void send_periods(struct ArtAudio *a, uint32_t i, uint64_t now)
{
    const struct ArtStream *const p = a->streams[i].plan;
    const struct ArtGraph g = graph_of(a, i);
    bool theirs = false;
    for (uint32_t j = 0; j < p->periods; ++j) theirs = theirs || a->streams[i].periods[j].state == THEIRS;
    while (a->streams[i].periods[a->streams[i].send].state == GIVEN) {
        const uint32_t period = a->streams[i].send, all = period_bytes(p);
        art_command_buffer(&a->command, &g, a->streams[i].handle, p->address + period*all, all);
        if (send(a, i, a->streams[i].run << PERIOD_BITS | period) != ART_SENT) break;
        a->streams[i].periods[period].state = THEIRS;
        a->streams[i].send = (period + 1) % p->periods;
        if (!theirs) a->streams[i].heard = now;
        theirs = true;
    }
    if (!theirs && a->streams[i].periods[a->streams[i].send].state != GIVEN) a->streams[i].heard = now;
    if (now - a->streams[i].heard >= SILENT_MS) fail(a, i);
}

static bool show(struct ArtAudio *a, uint32_t i, struct ArtAudioItem *item)
{
    const struct ArtStream *const p = a->streams[i].plan;
    const uint32_t period = a->streams[i].show;
    if (a->streams[i].periods[period].state != OURS) return false;
    a->streams[i].periods[period].state = SHOWN;
    a->streams[i].show = (period + 1) % p->periods;
    item->samples = (uint8_t *)p->samples + period*period_bytes(p);
    item->frames = p->frames;
    if (p->record) {
        item->samples = (uint8_t *)item->samples + a->streams[i].periods[period].from;
        item->frames = a->streams[i].periods[period].bytes / frame_bytes(&p->format);
    }
    return true;
}

enum ArtAudioEvent art_audio_next(struct ArtAudio *a, uint64_t now, struct ArtAudioItem *item)
{
    if (!a || !item) return ART_AUDIO_NOTHING;
    receive(a, now);
    work(a, now);
    for (uint32_t i = 0; i < ART_AUDIO_STREAMS; ++i) {
        item->stream = i;
        item->samples = 0;
        item->frames = 0;
        item->failed = a->streams[i].failed;
        if (a->streams[i].step == OVER) {
            a->streams[i].step = FREE;
            return ART_AUDIO_ENDED;
        }
        if (a->streams[i].step != RUN || a->broken) continue;
        if (!a->streams[i].told) {
            a->streams[i].told = true;
            return ART_AUDIO_STARTED;
        }
        send_periods(a, i, now);
        if (a->streams[i].step == RUN && show(a, i, item)) return ART_AUDIO_PERIOD;
    }
    if (!a->broken || a->told) return ART_AUDIO_NOTHING;
    a->told = true;
    return ART_AUDIO_BROKEN;
}
