// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include "ArtCamera/Csid.h"
#include "ArtCamera/Tpg.h"

// The generator lies behind the receiver in the same simulated device.
enum { GENERATOR = 0x93fd000 - 0x92d3000 };

static uint32_t read_generator(void *context, uint32_t offset) { return read32(context, GENERATOR + offset); }
static void write_generator(void *context, uint32_t offset, uint32_t value)
{
    write32(context, GENERATOR + offset, value);
}

static struct ArtIo generator(uint32_t polls)
{
    return (struct ArtIo){&cookie, read_generator, write_generator, pause_once, polls};
}

static uint64_t wide(void)
{
    const uint64_t high = number();
    return high << 32 | number();
}

static struct ArtCsiStream stream(void)
{
    struct ArtCsiStream s;
    s.link.source = (uint8_t)number();
    s.link.cphy = number();
    s.link.lanes = (uint8_t)number();
    s.link.order = (uint16_t)number();
    s.channel = (uint8_t)number();
    s.type = (uint8_t)number();
    s.bits = (uint8_t)number();
    s.width = (uint16_t)number();
    s.height = (uint16_t)number();
    s.stride = number();
    s.epd = number();
    return s;
}

static void arguments(void)
{
    static const struct ArtCsiStream s = {{ART_CSI_GENERATOR, false, 4, 0x3210}, 0, 0x2b, 10, 64, 4, 80, false};
    static const uint64_t buffers[] = {0x1000, 0x2000};
    struct ArtCapture capture = {0};
    struct ArtCaptureReport report;
    uint32_t versions[2];
    const struct ArtIo io = bridge(1);
    require(art_csi_bytes(&s) == 320 && !art_csi_bytes(0));
    // A closed capture refuses everything.
    require(!art_capture_open(0, &io) && !art_capture_open(&capture, 0));
    for (unsigned i = 0; i < 5; ++i) {
        const struct ArtIo bad = incomplete(i);
        if (i < 4) {
            require(!art_capture_open(&capture, &bad));
            require(!art_generator_identify(&bad, versions) && !art_generator_start(&bad, &s, 0, 300, 100));
            require(!art_generator_stop(&bad));
        }
        require(!art_capture_identify(&capture, versions) && !art_capture_start(&capture, &s, buffers, 2));
        require(art_capture_next(&capture, &report) == ART_CAPTURE_FAILED);
        require(!art_capture_give(&capture, 0x3000) && !art_capture_stop(&capture));
    }
    // An open one that does not run needs no access to refuse or to stop.
    require(art_capture_open(&capture, &io) && art_capture_open(&capture, &io));
    require(!art_capture_identify(0, versions) && !art_capture_identify(&capture, 0));
    require(!art_capture_start(0, &s, buffers, 2) && !art_capture_start(&capture, 0, buffers, 2));
    require(!art_capture_start(&capture, &s, 0, 2) && !art_capture_start(&capture, &s, buffers, 1));
    require(!art_capture_start(&capture, &s, buffers, 0) && !art_capture_start(&capture, &s, buffers, 9));
    require(art_capture_next(&capture, &report) == ART_CAPTURE_FAILED && !report.buffer && !report.started);
    require(art_capture_next(0, &report) == ART_CAPTURE_FAILED);
    require(art_capture_next(&capture, 0) == ART_CAPTURE_FAILED);
    require(!art_capture_give(0, 0x3000) && !art_capture_give(&capture, 0x3000));
    require(!art_capture_stop(0) && art_capture_stop(&capture) && art_capture_stop(&capture));
    require(!art_generator_identify(0, versions) && !art_generator_identify(&io, 0));
    require(!art_generator_start(0, &s, 0, 300, 100) && !art_generator_start(&io, 0, 0, 300, 100));
    require(!art_generator_stop(0));
}

int main(void)
{
    arguments();
    struct ArtCapture capture = {0};
    struct ArtIo source = {0};
    char op;
    while (scanf(" %c", &op) == 1) {
        uint32_t results[32];
        unsigned count = 1;
        if (op == 'o') {
            // Every simulated device meets a new owner.
            const uint32_t polls = number();
            if (number()) capture = (struct ArtCapture){0};
            const struct ArtIo io = bridge(polls);
            source = generator(polls);
            results[0] = art_capture_open(&capture, &io);
        } else if (op == 'i') {
            results[0] = art_capture_identify(&capture, results + 1);
            results[3] = art_generator_identify(&source, results + 4);
            count = 5;
        } else if (op == 'b') {
            const struct ArtCsiStream s = stream();
            results[0] = art_csi_bytes(&s);
        } else if (op == 's') {
            const struct ArtCsiStream s = stream();
            uint64_t buffers[ART_CAPTURE_BUFFERS + 1];
            const unsigned given = number();
            for (unsigned i = 0; i < given; ++i) buffers[i] = wide();
            results[0] = art_capture_start(&capture, &s, buffers, given);
        } else if (op == 'n') {
            struct ArtCaptureReport r;
            results[0] = art_capture_next(&capture, &r);
            results[1] = (uint32_t)(r.buffer >> 32);
            results[2] = (uint32_t)r.buffer;
            results[3] = r.started;
            results[4] = r.ended;
            results[5] = r.lost;
            results[6] = r.address;
            for (unsigned i = 0; i < ART_CAPTURE_ERRORS; ++i) results[7 + i] = r.errors[i];
            count = 7 + ART_CAPTURE_ERRORS;
        } else if (op == 'g') {
            results[0] = art_capture_give(&capture, wide());
        } else if (op == 'x') {
            results[0] = art_capture_stop(&capture);
        } else if (op == 'G') {
            const struct ArtCsiStream s = stream();
            const uint16_t frames = (uint16_t)number(), clocks = (uint16_t)number();
            results[0] = art_generator_start(&source, &s, frames, clocks, (uint16_t)number());
        } else if (op == 'X') {
            results[0] = art_generator_stop(&source);
        } else {
            abort();
        }
        putchar('=');
        for (unsigned i = 0; i < count; ++i) printf(" %x", results[i]);
        puts("");
        fflush(stdout);
    }
    return 0;
}
