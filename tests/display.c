// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include <string.h>
#include "ArtDisplay/Dcp.h"
#include "ArtDisplay/Display.h"

// All blocks belong to one simulated device, each at an offset of its own.
#define BLOCK(name, base) \
    static uint32_t read_##name(void *context, uint32_t offset) { return read32(context, (base) + offset); } \
    static void write_##name(void *context, uint32_t offset, uint32_t value) \
    { \
        write32(context, (base) + offset, value); \
    } \
    static struct ArtIo name(uint32_t polls) \
    { \
        return (struct ArtIo){&cookie, read_##name, write_##name, pause_once, polls}; \
    }
BLOCK(locks, 0x1000000)
BLOCK(controller, 0x2000000)
BLOCK(rings, 0x6000000)
BLOCK(registers, 0x8000000)
BLOCK(commands0, 0x7000000)
BLOCK(commands1, 0x7100000)

enum {
    SECURE = 0x4000000, OWNER = 0x5000000, ARRIVED = OWNER, VOTE = OWNER + 0x100, SUPPLY = OWNER + 0x200,
    LOAD = OWNER + 0x300
};

static void monitor_call(void *context, uint64_t x[8])
{
    for (uint32_t i = 0; i < 16; ++i) write32(context, SECURE + 4*i, (uint32_t)(x[i / 2] >> 32*(i % 2)));
    for (uint32_t i = 0; i < 8; ++i) {
        x[i] = read32(context, SECURE + 8*i);
        x[i] |= (uint64_t)read32(context, SECURE + 8*i + 4) << 32;
    }
}

static bool arrived(void *context, uint32_t signal) { return read32(context, ARRIVED + 4*signal); }

static bool vote(void *context, enum ArtDisplayVote index, uint64_t value)
{
    write32(context, VOTE, index);
    write32(context, VOTE + 4, (uint32_t)value);
    write32(context, VOTE + 8, (uint32_t)(value >> 32));
    return read32(context, VOTE);
}

static bool supply(void *context, uint32_t screen, uint32_t supplies, bool on)
{
    write32(context, SUPPLY, screen);
    write32(context, SUPPLY + 4, supplies);
    write32(context, SUPPLY + 8, on);
    return read32(context, SUPPLY);
}

static bool load(void *context, uint32_t part, uint32_t index, const struct ArtSegment *s)
{
    const uint32_t words[] = {part, index, s->from, s->to, s->bytes, s->total};
    for (uint32_t i = 0; i < 6; ++i) write32(context, LOAD + 4*i, words[i]);
    return read32(context, LOAD);
}

static struct ArtLinkOwner link_owner(uint32_t address)
{
    return (struct ArtLinkOwner){rings(1), address, registers(1), controller(1), &cookie, arrived};
}

static void link_arguments(void)
{
    const struct ArtLinkOwner good = link_owner(0x84000000);
    struct ArtLink link;
    uint32_t at, bytes;
    require(!art_link_open(0, &good));
    for (unsigned i = 0; i < 17; ++i) {
        struct ArtLinkOwner bad = good;
        if (i < 4) bad.memory = incomplete(i);
        else if (i < 8) bad.registers = incomplete(i - 4);
        else if (i < 12) bad.ipcc = incomplete(i - 8);
        if (i == 12) bad.arrived = 0;
        if (i == 13) bad.address = 0;
        if (i == 14) bad.address += 0x800;
        if (i == 15) bad.address = UINT32_C(0) - 0x1000;
        link.state = ART_LINK_AWAKE;
        require(!art_link_open(&link, i < 16 ? &bad : 0) && link.state == ART_LINK_CLOSED);
    }
    for (unsigned i = 0; i < 3; ++i) {
        struct ArtLink *const l = i ? &link : 0;
        if (i == 2) require(art_link_open(&link, &good) && link.state == ART_LINK_OPEN);
        require(!art_link_rest(l) && !art_link_wake(l) && !art_link_buffer(l, &at) && !art_link_send(l, 0, 32));
        require(!art_link_take(l, &at, &bytes) && (i == 2 || !art_link_connect(l)));
    }
}

static void hfi_arguments(void)
{
    // A message that does not fit writes nothing behind its end, which the bridge would show.
    const struct ArtIo io = rings(1);
    struct ArtHfiOut out;
    art_hfi_begin(&out, &io, 0, 0, ART_HFI_DISPLAY, 1, 1);
    require(out.wrong);
    art_hfi_packet(&out, 1, ART_HFI_WORDS, 0, 1, 2);
    art_hfi_list(&out);
    art_hfi_one(&out, 1, 1);
    require(!art_hfi_end(&out));
}

static void display_arguments(void)
{
    struct ArtDisplays d;
    struct ArtLink link = {0};
    const struct ArtDisplayOwner owner = {&cookie, vote, supply}, bad[] = {{&cookie, 0, supply}, {&cookie, vote, 0}};
    const struct ArtPicture picture = {0x80000000, 4832, ART_PICTURE_BGRX8888};
    uint32_t frame;
    require(art_displays_open(0, &link, &owner) == ART_DISPLAY_NOT_SENT);
    for (unsigned i = 0; i < 5; ++i) {
        memset(&d, 1, sizeof(d));
        link.state = i == 1 ? ART_LINK_RESTING : ART_LINK_AWAKE;
        const struct ArtDisplayOwner *const some = i == 2 ? 0 : i > 2 ? &bad[i - 3] : &owner;
        require(art_displays_open(&d, i ? &link : 0, some) == ART_DISPLAY_NOT_SENT && !d.link);
    }
    for (unsigned i = 0; i < 2; ++i) {
        struct ArtDisplays *const some = i ? &d : 0;
        require(art_display_describe(some, 0, 0, 0) == ART_DISPLAY_NOT_SENT);
        require(art_display_on(some, 0, 0) == ART_DISPLAY_NOT_SENT && art_display_off(some, 0) == ART_DISPLAY_NOT_SENT);
        require(art_display_show(some, 0, &picture, &frame) == ART_DISPLAY_NOT_SENT);
        require(!art_display_wait(some, 0, 1, 1) && !art_displays_poll(some));
    }
}

static void dcp_arguments(void)
{
    const struct ArtIo io = controller(1);
    struct ArtScm scm = {0};
    struct ArtSmem closed = {0};
    struct ArtDcp dcp;
    const struct ArtDcpOwner owner = {&cookie, load}, bad = {&cookie, 0};
    const struct ArtDcpPart parts[ART_DCP_PARTS] = {{0}};
    require(!art_dcp_open(0, &scm, &closed, &io, &owner));
    for (unsigned i = 0; i < 4; ++i) {
        memset(&dcp, 1, sizeof(dcp));
        require(!art_dcp_open(&dcp, i ? &scm : 0, &closed, &io, i == 1 ? 0 : i == 2 ? &bad : &owner) && !dcp.scm);
    }
    for (unsigned i = 0; i < 2; ++i) {
        struct ArtDcp *const d = i ? &dcp : 0;
        art_dcp_watchdog(d);
        require(art_dcp_poll(d) == ART_DCP_OFF && !art_dcp_ping(d) && !art_dcp_stop(d) && !art_dcp_start(d, parts));
    }
}

// Everything on the heap, so that reading past an end is noticed.
struct Panel {
    struct ArtPanel panel;
    uint8_t *timings;
    uint32_t *quantization;
    struct ArtPanelMode *modes;
};

static struct ArtPanelSync sync(void)
{
    const uint16_t front = (uint16_t)number(), pulse = (uint16_t)number();
    return (struct ArtPanelSync){front, pulse, (uint16_t)number()};
}

static void forget(struct Panel *p)
{
    for (uint32_t i = 0; p->modes && i < p->panel.count; ++i) {
        for (uint32_t j = 0; j < p->modes[i].count; ++j) free((void *)(uintptr_t)p->modes[i].sequences[j].commands);
        free((void *)(uintptr_t)p->modes[i].sequences);
    }
    free(p->modes);
    free(p->timings);
    free(p->quantization);
    memset(p, 0, sizeof(*p));
}

static void read_panel(struct Panel *p)
{
    forget(p);
    struct ArtPanel *const t = &p->panel;
    t->width = (uint16_t)number();
    t->height = (uint16_t)number();
    t->across = sync();
    t->down = sync();
    t->lane_hz = number();
    t->transfer_us = number();
    t->controller = (uint8_t)number();
    t->lanes = (uint8_t)number();
    t->refresh_pin = (uint8_t)number();
    t->mixers = (uint8_t)number();
    t->encoders = (uint8_t)number();
    t->dsc_version = (uint8_t)number();
    t->slices = (uint8_t)number();
    t->slice_width = (uint16_t)number();
    t->slice_height = (uint16_t)number();
    t->jitter[0] = (uint16_t)number();
    t->jitter[1] = (uint16_t)number();
    t->send_line = (uint16_t)number();
    t->send_lines = (uint16_t)number();
    t->dimmest = (uint16_t)number();
    t->brightest = (uint16_t)number();
    t->peak = number();
    t->timings = p->timings = malloc(ART_PANEL_TIMINGS);
    for (uint32_t i = 0; i < ART_PANEL_TIMINGS; ++i) p->timings[i] = (uint8_t)number();
    if (number()) {
        t->quantization = p->quantization = malloc(4*ART_PANEL_QUANTIZATION);
        for (uint32_t i = 0; i < ART_PANEL_QUANTIZATION; ++i) p->quantization[i] = number();
    }
    t->count = (uint8_t)number();
    t->modes = p->modes = calloc(t->count ? t->count : 1, sizeof(*p->modes));
    for (uint32_t i = 0; i < t->count; ++i) {
        p->modes[i].hz = (uint8_t)number();
        p->modes[i].count = (uint8_t)number();
        struct ArtPanelSequence *const s = calloc(p->modes[i].count + 1u, sizeof(*s));
        p->modes[i].sequences = s;
        for (uint32_t j = 0; j < p->modes[i].count; ++j) {
            s[j].when = (uint8_t)number();
            s[j].fast = number();
            s[j].bytes = number();
            uint8_t *const bytes = malloc(s[j].bytes ? s[j].bytes : 1);
            for (uint32_t k = 0; k < s[j].bytes; ++k) bytes[k] = (uint8_t)number();
            s[j].commands = bytes;
        }
    }
}

static void print_screens(const struct ArtDisplays *d)
{
    printf("= %x %x %x %x %x", d->hardware, d->firmware, d->failures, d->damaged, d->errors);
    for (uint32_t i = 0; i < ART_SCREENS; ++i) {
        const struct ArtScreen *const s = &d->screens[i];
        printf(" %x %x %x %x", s->state, s->id, s->layer, s->inherited);
        printf(" %x %x %x %x", s->sent, s->started, s->finished, s->dead);
    }
    puts("");
    fflush(stdout);
}

int main(void)
{
    link_arguments();
    hfi_arguments();
    display_arguments();
    dcp_arguments();
    const struct ArtIo ipcc = controller(1);
    const struct ArtMonitor monitor = {&cookie, monitor_call, pause_once};
    const struct ArtDisplayOwner owner = {&cookie, vote, supply};
    struct ArtScm scm = {0};
    struct ArtSmem smem = {0};
    struct ArtDcp dcp = {0};
    struct ArtLink link = {0};
    struct ArtDisplays displays = {0};
    struct Panel panels[ART_SCREENS] = {{{0}, 0, 0, 0}};
    struct ArtImage images[ART_DCP_PARTS] = {{0}};
    struct ArtDcpPart parts[ART_DCP_PARTS] = {{&images[0], 0, 0}, {&images[1], 0, 0}};
    uint8_t *files[ART_DCP_PARTS] = {0};
    char op;
    while (scanf(" %c", &op) == 1) {
        uint32_t results[4] = {0};
        unsigned count = 1;
        if (op == 'L') {
            const struct ArtLinkOwner some = link_owner(number());
            memset(&link, 1, sizeof(link));
            results[0] = art_link_open(&link, &some);
        } else if (op == 'C' || op == 'R' || op == 'W') {
            results[0] = op == 'C' ? art_link_connect(&link) : op == 'R' ? art_link_rest(&link) : art_link_wake(&link);
            results[1] = link.state;
            count = 2;
        } else if (op == 'B') {
            results[0] = art_link_buffer(&link, &results[1]);
            count = 2;
        } else if (op == 'S') {
            const uint32_t at = number();
            results[0] = art_link_send(&link, at, number());
        } else if (op == 'T') {
            results[0] = art_link_take(&link, &results[1], &results[2]);
            results[3] = link.state;
            count = 4;
        } else if (op == 'O') {
            memset(&displays, 1, sizeof(displays));
            results[0] = art_displays_open(&displays, &link, &owner);
        } else if (op == 'm') {
            const uint32_t screen = number();
            require(screen < ART_SCREENS);
            read_panel(&panels[screen]);
            count = 0;
        } else if (op == 'd') {
            const uint32_t screen = number(), panel = number();
            struct ArtPanelMemory memory = {screen % 2 ? commands1(1) : commands0(1), number(), 0, 0};
            memory.display = number();
            memory.dcp = number();
            require(panel < ART_SCREENS);
            results[0] = art_display_describe(&displays, screen, &panels[panel].panel, &memory);
        } else if (op == 'n') {
            const uint32_t screen = number();
            results[0] = art_display_on(&displays, screen, number());
        } else if (op == 'f') {
            results[0] = art_display_off(&displays, number());
        } else if (op == 's') {
            const uint32_t screen = number(), address = number(), stride = number();
            const struct ArtPicture picture = {address, stride, number()};
            require(art_display_show(&displays, screen, &picture, 0) == ART_DISPLAY_NOT_SENT);
            results[0] = art_display_show(&displays, screen, &picture, &results[1]);
            count = 2;
        } else if (op == 'w') {
            const uint32_t screen = number(), frame = number();
            results[0] = art_display_wait(&displays, screen, frame, number());
        } else if (op == 'p') {
            results[0] = art_displays_poll(&displays);
        } else if (op == 'i') {
            print_screens(&displays);
            continue;
        } else if (op == 'A') {
            // As if this many messages had gone through each ring before
            const uint16_t old = (uint16_t)number();
            link.out.head = (uint16_t)(link.out.head + old);
            link.out.tail = (uint16_t)(link.out.tail + old);
            for (uint32_t i = 0; i < ART_LINK_QUEUES; ++i) {
                link.in[i].head = (uint16_t)(link.in[i].head + old);
                link.in[i].tail = (uint16_t)(link.in[i].tail + old);
            }
            count = 0;
        } else if (op == 'N') {
            // As if this many frames had been shown before
            displays.screens[0].sent = displays.screens[0].started = displays.screens[0].finished = number();
            count = 0;
        } else if (op == 'D') {
            const struct ArtDcpOwner loader = {&cookie, load};
            const struct ArtIo io = bridge(5), lock = locks(5);
            memset(&dcp, 1, sizeof(dcp));
            results[0] = art_smem_open(&smem, &io, number(), &lock) && art_ipcc_open(&ipcc) &&
                         art_scm_open(&scm, &monitor) && art_dcp_open(&dcp, &scm, &smem, &ipcc, &loader);
            results[1] = dcp.state;
            count = 2;
        } else if (op == 'I') {
            // Part, pages of its metadata and its memory, then the file.
            const uint32_t part = number(), room = 0x40000;
            require(part < ART_DCP_PARTS);
            parts[part].metadata = (uint64_t)number() << 12;
            parts[part].memory = (uint64_t)number() << 12;
            const uint32_t bytes = number();
            free(files[part]);
            files[part] = malloc(bytes);
            for (uint32_t i = 0; i < bytes; ++i) files[part][i] = (uint8_t)number();
            results[0] = art_image_open(&images[part], files[part], bytes, parts[part].memory, room);
        } else if (op == 'P' || op == 'b') {
            if (op == 'b') art_dcp_watchdog(&dcp);
            results[0] = art_dcp_poll(&dcp);
        } else if (op == 'g') {
            results[0] = art_dcp_ping(&dcp);
        } else if (op == 'x' || op == 'G') {
            // A missing image is refused without any access.
            const struct ArtDcpPart some[ART_DCP_PARTS] = {parts[0], {0, parts[1].metadata, parts[1].memory}};
            if (op == 'G') require(!art_dcp_start(&dcp, 0) && !art_dcp_start(&dcp, some));
            results[0] = op == 'x' ? art_dcp_stop(&dcp) : art_dcp_start(&dcp, parts);
            results[1] = dcp.state;
            count = 2;
        } else {
            abort();
        }
        printf("=");
        for (unsigned i = 0; i < count; ++i) printf(" %x", results[i]);
        puts("");
        fflush(stdout);
    }
    for (uint32_t i = 0; i < ART_SCREENS; ++i) forget(&panels[i]);
    for (uint32_t i = 0; i < ART_DCP_PARTS; ++i) free(files[i]);
    return 0;
}
