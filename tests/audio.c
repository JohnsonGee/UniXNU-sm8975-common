// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include <string.h>
#include "ArtAudio/Audio.h"

enum { LOCKS = 0x1000000, CONTROLLER = 0x2000000 };

static uint32_t read_lock(void *context, uint32_t offset) { return read32(context, LOCKS + offset); }
static void write_lock(void *context, uint32_t offset, uint32_t value) { write32(context, LOCKS + offset, value); }
static uint32_t read_ipcc(void *context, uint32_t offset) { return read32(context, CONTROLLER + offset); }
static void write_ipcc(void *context, uint32_t offset, uint32_t value)
{
    write32(context, CONTROLLER + offset, value);
}

static struct ArtStream good_plan(void *samples)
{
    return (struct ArtStream){false, {48000, 16, 2}, {.kind = ART_ENDPOINT_SLOTS, .lines = 1, .format = {48000, 32, 4},
        .slots = 15, .count = 8, .width = 32}, samples, 0x1000, 480, 4};
}

// Every value that makes no sense, one at a time
static bool spoil(struct ArtStream *p, unsigned i)
{
    struct ArtEndpoint *const e = &p->endpoint;
    switch (i) {
    case 0: p->format.rate = 7999; break;
    case 1: p->format.rate = 384001; break;
    case 2: p->format.bits = 20; break;
    case 3: p->format.channels = 0; break;
    case 4: p->format.channels = 7; break;
    case 5: p->format.channels = 9; break;
    case 6: e->format.rate = 0; break;
    case 7: e->format.channels = 7; break;
    case 8: e->kind = 0; break;
    case 9: e->kind = ART_ENDPOINT_SLOTS + 1; break;
    case 10: e->lines = 0; break;
    case 11: e->clock = 1; break;
    case 12: e->hertz = 1; break;
    case 13: e->count = 0; break;
    case 14: e->count = 33; break;
    case 15: e->slots = 0; break;
    case 16: e->slots = 0x107; break;   // behind the last one
    case 17: e->slots = 7; break;       // one channel without a slot
    case 18: e->width = 24; break;
    case 19: e->width = 33; break;
    case 20: e->mode = 3; break;
    case 21: e->sync = 3; break;
    case 22: e->delay = 3; break;
    case 23: p->samples = 0; break;
    case 24: p->samples = (uint8_t *)p->samples + 2; break;
    case 25: p->address = 0; break;
    case 26: p->address = 0x1800; break;
    case 27: p->address = UINT64_MAX - 0xfff; break;
    case 28: p->frames = 0; break;
    case 29: p->frames = 48001; break;
    case 30: p->periods = 1; break;
    case 31: p->periods = ART_AUDIO_PERIODS + 1; break;
    case 32: e->kind = ART_ENDPOINT_CODEC; e->lines = 7; break;
    case 33: e->kind = ART_ENDPOINT_I2S; e->lines = 4; break;   // one line has two channels
    case 34: e->kind = ART_ENDPOINT_I2S; e->format.channels = 2; e->lines = 5; break;
    default: return false;
    }
    return true;
}

static void arguments(void)
{
    static uint32_t samples[2];
    const struct ArtIo io = bridge(1);
    uint32_t message[4] = {0};
    struct ArtChannel channel = {"a", 16, 2, 0, 0};
    struct ArtGlink link = {.channels = &channel, .count = 1};
    struct ArtAudio audio = {0};
    struct ArtAudioItem item;
    struct ArtStream plan = good_plan(samples);
    struct ArtGpr gpr = {0};
    struct ArtPacket packet = {0};
    link.pipe.ipcc = io;
    require(!art_gpr_open(0, &link, 0, message, 16) && !art_gpr_open(&gpr, &link, 0, (uint8_t *)message + 2, 16));
    require(!art_gpr_open(&gpr, &link, 0, message, 15) && !art_gpr_open(&gpr, 0, 0, message, 16));
    for (unsigned i = 0; i < 3; ++i) {
        struct ArtGpr *const g = i ? &gpr : 0;
        if (i == 2) require(art_gpr_open(&gpr, &link, 0, message, 16));
        require(!art_gpr_feed(g, ART_GLINK_RECORD, 8) && !art_gpr_next(g, &packet) && !art_gpr_next(g, 0));
        require(art_gpr_send(g, &packet) == ART_SENT_NEVER && art_gpr_send(g, 0) == ART_SENT_NEVER);
        art_gpr_done(g);
    }
    gpr.open = true;
    packet.words = ART_GPR_LIMIT / 4 + 1;
    require(art_gpr_send(&gpr, &packet) == ART_SENT_NEVER);

    require(!art_audio_open(0, &link, 0, message, 16) && !art_audio_holds(0));
    require(!art_audio_feed(0, ART_GLINK_OPENED, 0) && art_audio_next(0, 0, &item) == ART_AUDIO_NOTHING);
    require(!art_audio_start(0, 0, &plan) && !art_audio_give(0, 0, 0));
    art_audio_stop(0, 0);
    art_audio_off(0);
    require(art_audio_open(&audio, &link, 0, message, 16) && !art_audio_start(&audio, 0, &plan));
    require(art_audio_next(&audio, 0, 0) == ART_AUDIO_NOTHING);
    audio.ready = true;
    for (unsigned i = 0;; ++i) {
        struct ArtStream bad = good_plan(samples);
        if (!spoil(&bad, i)) break;
        require(!art_audio_start(&audio, 0, &bad) && !art_audio_holds(&audio));
    }
    require(!art_audio_start(&audio, 0, 0) && !art_audio_start(&audio, ART_AUDIO_STREAMS, &plan));
    audio.broken = true;
    require(!art_audio_start(&audio, 0, &plan));
    audio.broken = false;
    require(art_audio_start(&audio, 0, &plan) && !art_audio_start(&audio, 0, &plan) && art_audio_holds(&audio));
    // The same place again, its other direction with other frames, one clock with two frequencies
    struct ArtStream other = plan;
    require(!art_audio_start(&audio, 1, &other));
    other.record = true;
    other.endpoint.format.rate = 96000;
    require(!art_audio_start(&audio, 1, &other));
    other.endpoint.format.rate = 48000;
    other.endpoint.clock = other.endpoint.hertz = 5;
    require(art_audio_start(&audio, 1, &other));
    struct ArtStream third = plan;
    third.endpoint.index = 1;
    third.endpoint.clock = 5;
    third.endpoint.hertz = 6;
    require(!art_audio_start(&audio, 2, &third));
    third.endpoint.hertz = 5;
    require(art_audio_start(&audio, 2, &third));
    require(!art_audio_give(&audio, 0, 1) && !art_audio_give(&audio, ART_AUDIO_STREAMS, 1));
    art_audio_stop(&audio, ART_AUDIO_STREAMS);
    art_audio_stop(&audio, 1);
    // Not while streams are in use
    require(!art_audio_open(&audio, &link, 0, message, 16));
    art_audio_off(&audio);
    require(!art_audio_holds(&audio) && !audio.ready && !art_audio_open(&audio, &link, 0, message, 16));
    for (unsigned i = 0; i < 3; ++i) {
        require(art_audio_next(&audio, 0, &item) == ART_AUDIO_ENDED && item.stream == i && item.failed == (i != 1));
    }
    require(art_audio_next(&audio, 0, &item) == ART_AUDIO_NOTHING && art_audio_open(&audio, &link, 0, message, 16));
    require(!art_audio_places(0) && !art_audio_places(7) && !art_audio_places(9));
}

int main(void)
{
    arguments();
    struct ArtSmem smem = {0};
    const struct ArtIo memory = bridge(5), lock = {&cookie, read_lock, write_lock, pause_once, 5};
    const struct ArtIo ipcc = {&cookie, read_ipcc, write_ipcc, pause_once, 1};
    struct ArtGlink link = {0};
    struct ArtChannel channels[2] = {{"x", 64, 1, 0, 0}, {"adsp_apps", ART_GPR_RECEIVE, 20, 0, 0}};
    struct ArtAudio audio = {0};
    struct ArtStream plans[ART_AUDIO_STREAMS];
    uint8_t *samples[ART_AUDIO_STREAMS] = {0};
    uint32_t sizes[ART_AUDIO_STREAMS] = {0};
    uint32_t *const message = malloc(ART_GPR_RECEIVE);
    uint64_t now = 0;
    char op;
    while (scanf(" %c", &op) == 1) {
        uint32_t results[8] = {0};
        unsigned count = 1;
        if (op == 'o') {
            results[0] = art_smem_open(&smem, &memory, number(), &lock) && art_ipcc_open(&ipcc);
        } else if (op == 'H') {
            // A new start of the ADSP
            const struct ArtSignal signal = {3, 0};
            results[0] = art_glink_open(&link, &smem, &ipcc, 2, signal, false, channels, 2);
            results[1] = results[0] && art_audio_open(&audio, &link, 1, message, ART_GPR_RECEIVE);
            count = 2;
        } else if (op == 'T') {
            now += number();
            count = 0;
        } else if (op == 'g') {
            uint32_t channel = 0, bytes = 0;
            const enum ArtGlinkEvent event = art_glink_next(&link, &channel, &bytes);
            results[0] = event;
            if (event == ART_GLINK_NOTHING || event == ART_GLINK_FAILED || channel == 1)
                results[1] = art_audio_feed(&audio, event, bytes);
            count = 2;
        } else if (op == 'x') {
            struct ArtAudioItem item = {0};
            results[0] = art_audio_next(&audio, now, &item);
            if (results[0] == ART_AUDIO_PERIOD) {
                results[2] = (uint32_t)((uint8_t *)item.samples - samples[item.stream]);
                results[3] = item.frames;
            }
            // Its memory is free, so nobody may look at it any more.
            if (results[0] == ART_AUDIO_ENDED) { free(samples[item.stream]); samples[item.stream] = 0; }
            results[1] = item.stream;
            results[4] = item.failed;
            count = 5;
        } else if (op == 'S') {
            const uint32_t i = number();
            require(i < ART_AUDIO_STREAMS);
            struct ArtStream *const p = &plans[i];
            struct ArtEndpoint *const e = &p->endpoint;
            uint8_t *const before = samples[i];
            p->record = number();
            p->format.rate = number();
            p->format.bits = (uint16_t)number();
            p->format.channels = (uint16_t)number();
            p->frames = number();
            p->periods = number();
            p->address = number();
            p->address |= (uint64_t)number() << 32;
            e->kind = number();
            e->group = (uint16_t)number();
            e->index = (uint16_t)number();
            e->lines = number();
            e->format.rate = number();
            e->format.bits = (uint16_t)number();
            e->format.channels = (uint16_t)number();
            e->follows = number();
            e->clock = number();
            e->hertz = number();
            e->slots = number();
            e->count = (uint16_t)number();
            e->width = (uint16_t)number();
            e->mode = (uint16_t)number();
            e->sync = (uint16_t)number();
            e->delay = (uint16_t)number();
            e->inverted = number();
            e->shared = number();
            sizes[i] = p->frames*p->periods*p->format.channels*(p->format.bits == 16 ? 2u : 4u);
            p->samples = malloc(sizes[i]);
            memset(p->samples, 0xa5, sizes[i]);
            results[0] = art_audio_start(&audio, i, p);
            if (results[0]) { require(!before); samples[i] = p->samples; }
            else free(p->samples);
        } else if (op == 'E') {
            art_audio_stop(&audio, number());
            count = 0;
        } else if (op == 'V') {
            const uint32_t i = number();
            results[0] = art_audio_give(&audio, i, number());
        } else if (op == 'W') {
            art_audio_off(&audio);
            count = 0;
        } else if (op == 'M' || op == 'N') {
            // Samples as one number in front of which there is a 1
            const uint32_t i = number(), at = number(), bytes = number();
            require(i < ART_AUDIO_STREAMS && samples[i] && at <= sizes[i] && bytes <= sizes[i] - at);
            if (op == 'N') require(scanf(" %c", &op) == 1 && op == '1');
            else printf("= 1");
            for (uint32_t j = 0; j < bytes; ++j) {
                unsigned v = samples[i][at + j];
                if (op == 'M') printf("%02x", v);
                else { require(scanf("%2x", &v) == 1); samples[i][at + j] = (uint8_t)v; }
            }
            if (op == 'M') { puts(""); fflush(stdout); continue; }
            count = 0;
        } else if (op == 'j') {
            results[0] = audio.ready;
            results[1] = audio.strays;
            results[2] = audio.gpr.refused;
            results[3] = audio.silent;
            results[4] = art_audio_holds(&audio);
            count = 5;
        } else abort();
        putchar('=');
        for (unsigned i = 0; i < count; ++i) printf(" %x", results[i]);
        puts("");
        fflush(stdout);
    }
    for (unsigned i = 0; i < ART_AUDIO_STREAMS; ++i) free(samples[i]);
    free(message);
    return 0;
}
