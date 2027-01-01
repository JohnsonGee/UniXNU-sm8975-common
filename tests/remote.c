// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include <string.h>
#include "ArtRemote/Adsp.h"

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
BLOCK(channel, 0x3000000)

enum { SECURE = 0x4000000, OWNER = 0x5000000 };

static void monitor_call(void *context, uint64_t x[8])
{
    for (uint32_t i = 0; i < 16; ++i) write32(context, SECURE + 4*i, (uint32_t)(x[i / 2] >> 32*(i % 2)));
    for (uint32_t i = 0; i < 8; ++i) {
        x[i] = read32(context, SECURE + 8*i);
        x[i] |= (uint64_t)read32(context, SECURE + 8*i + 4) << 32;
    }
}

static bool power(void *context, bool on)
{
    write32(context, OWNER, on);
    return read32(context, OWNER);
}

static bool load(void *context, uint32_t part, uint32_t index, const struct ArtSegment *s)
{
    const uint32_t words[] = {part, index, s->from, s->to, s->bytes, s->total};
    for (uint32_t i = 0; i < 6; ++i) write32(context, OWNER + 4 + 4*i, words[i]);
    return read32(context, OWNER + 4);
}

static struct ArtSignal signal(void)
{
    const uint16_t client = (uint16_t)number();
    return (struct ArtSignal){client, (uint16_t)number()};
}
static void memory_arguments(void)
{
    const struct ArtIo io = bridge(1);
    struct ArtSmem smem = {0};
    struct ArtSmemItem item;
    require(!art_smem_open(0, &io, 0x10000, &io) && !art_smem_open(&smem, 0, 0x10000, &io));
    require(!art_smem_open(&smem, &io, 0x10000, 0));
    for (unsigned i = 0; i < 4; ++i) {
        const struct ArtIo bad = incomplete(i);
        smem.table = 0x1000;
        require(!art_smem_open(&smem, &bad, 0x10000, &io) && !smem.table);
        require(!art_smem_open(&smem, &io, 0x10000, &bad) && !smem.table);
    }
    for (unsigned i = 0; i < 2; ++i) {
        const struct ArtSmem *const s = i ? &smem : 0;
        require(!art_smem_find(s, 2, 100, &item) && !art_smem_claim(s, 2, 100, 4, &item));
        require(!art_smem_unlock_for(s, 2));
    }
}

static void link_arguments(void)
{
    static const struct ArtSmp2pPeer peer = {2, 443, 429, {3, 2}};
    const struct ArtIo io = bridge(1);
    struct ArtAoss aoss = {0};
    struct ArtSmp2p link = {0};
    struct ArtSmem closed = {0};
    require(!art_ipcc_open(0) && !art_aoss_open(0, &io, &io) && !art_smp2p_open(0, &closed, &io, &peer));
    for (unsigned i = 0; i < 5; ++i) {
        const struct ArtIo bad = incomplete(i);
        aoss.mailbox = 0x100;
        link.smem = &closed;
        require(!art_aoss_open(&aoss, i < 4 ? &bad : 0, &io) && !aoss.mailbox);
        aoss.mailbox = 0x100;
        require(!art_aoss_open(&aoss, &io, i < 4 ? &bad : 0) && !aoss.mailbox);
        require(!art_smp2p_open(&link, &closed, i < 4 ? &bad : 0, &peer) && !link.smem);
        require(i == 4 || !art_ipcc_open(&bad));
    }
    require(!art_smp2p_open(&link, 0, &io, &peer) && !art_smp2p_open(&link, &closed, &io, 0));
    require(!art_smp2p_open(&link, &closed, &io, &peer));
    require(!art_aoss_send(0, "x") && !art_aoss_send(&aoss, "x"));
    for (unsigned i = 0; i < 2; ++i) {
        require(!art_smp2p_set(i ? &link : 0, 0, 1, 1) && !art_smp2p_poll(i ? &link : 0));
    }
}

static void adsp_arguments(void)
{
    const struct ArtIo io = bridge(1);
    struct ArtScm scm = {0};
    struct ArtAoss aoss = {0};
    struct ArtSmem smem = {0};
    struct ArtAdsp adsp;
    const struct ArtAdspOwner owner = {&cookie, power, load}, bad[] = {{&cookie, 0, load}, {&cookie, power, 0}};
    const struct ArtAdspPart parts[ART_ADSP_PARTS] = {{0}};
    char text[4] = "abc";
    require(!art_adsp_open(0, &scm, &aoss, &smem, &io, &owner));
    for (unsigned i = 0; i < 6; ++i) {
        memset(&adsp, 0x01, sizeof(adsp));
        require(!art_adsp_open(&adsp, i ? &scm : 0, i == 1 ? 0 : &aoss, &smem, &io,
                                  i == 2 ? 0 : i == 3 ? &bad[0] : i == 4 ? &bad[1] : &owner) && !adsp.scm);
    }
    for (unsigned i = 0; i < 2; ++i) {
        struct ArtAdsp *const a = i ? &adsp : 0;
        require(!art_adsp_start(a, parts) && !art_adsp_stop(a) && art_adsp_poll(a) == ART_ADSP_OFF);
        text[0] = 'a';
        require(!art_adsp_reason(a, text, sizeof(text)) && !text[0]);
        text[0] = 'a';
        require(!art_adsp_reason(a, text, 0) && text[0] == 'a' && !art_adsp_reason(a, 0, 4));
    }
}

int main(void)
{
    memory_arguments();
    link_arguments();
    adsp_arguments();
    struct ArtSmem smem = {0};
    struct ArtAoss aoss = {0};
    struct ArtSmp2p link = {0};
    const struct ArtIo ipcc = controller(1);
    const struct ArtMonitor monitor = {&cookie, monitor_call, pause_once};
    struct ArtScm scm = {0};
    struct ArtAdsp adsp = {0};
    struct ArtImage images[ART_ADSP_PARTS] = {{0}};
    struct ArtAdspPart parts[ART_ADSP_PARTS] = {{&images[0], 0, 0}, {&images[1], 0, 0}};
    uint8_t *files[ART_ADSP_PARTS] = {0};
    char op;
    while (scanf(" %c", &op) == 1) {
        uint32_t results[8];
        unsigned count = 1;
        struct ArtSmemItem item = {0};
        if (op == 'o') {
            const uint32_t polls = number();
            const struct ArtIo io = bridge(polls), lock = locks(polls);
            results[0] = art_smem_open(&smem, &io, number(), &lock);
        } else if (op == 'f' || op == 'c') {
            const uint32_t host = number(), name = number(), bytes = op == 'c' ? number() : 0;
            // Without a place for the result nothing is found.
            require(op == 'c' ? !art_smem_claim(&smem, host, name, bytes, 0) :
                                !art_smem_find(&smem, host, name, 0));
            results[0] = op == 'c' ? art_smem_claim(&smem, host, name, bytes, &item) :
                                     art_smem_find(&smem, host, name, &item);
            results[1] = item.offset;
            results[2] = item.bytes;
            count = 3;
        } else if (op == 'u') {
            results[0] = art_smem_unlock_for(&smem, number());
        } else if (op == 'I') {
            results[0] = art_ipcc_open(&ipcc);
        } else if (op == 's') {
            art_ipcc_send(&ipcc, signal());
            count = 0;
        } else if (op == 'l') {
            const struct ArtSignal s = signal();
            art_ipcc_listen(&ipcc, s, number());
            count = 0;
        } else if (op == 't') {
            struct ArtSignal s = {0};
            results[0] = art_ipcc_take(&ipcc, &s);
            results[1] = s.client;
            results[2] = s.number;
            count = 3;
        } else if (op == 'A') {
            const struct ArtIo io = channel(number());
            results[0] = art_aoss_open(&aoss, &io, &ipcc);
        } else if (op == 'm') {
            // On the heap, so that reading past the end is noticed.
            const uint32_t length = number();
            char *const message = malloc(length + 1);
            for (uint32_t i = 0; i < length; ++i) message[i] = (char)number();
            message[length] = 0;
            require(!art_aoss_send(&aoss, 0));
            results[0] = art_aoss_send(&aoss, message);
            free(message);
        } else if (op == 'L') {
            struct ArtSmp2pPeer peer = {number(), 0, 0, {0, 0}};
            peer.theirs = number();
            peer.ours = number();
            peer.signal = signal();
            results[0] = art_smp2p_open(&link, &smem, &ipcc, &peer);
        } else if (op == 'S') {
            const uint32_t entry = number(), mask = number();
            results[0] = art_smp2p_set(&link, entry, mask, number());
        } else if (op == 'p') {
            results[0] = art_smp2p_poll(&link);
        } else if (op == 'O') {
            const struct ArtAdspOwner owner = {&cookie, power, load};
            require(art_scm_open(&scm, &monitor));
            // Nobody has to clear it before.
            memset(&adsp, 0x01, sizeof(adsp));
            results[0] = art_adsp_open(&adsp, &scm, &aoss, &smem, &ipcc, &owner);
        } else if (op == 'i') {
            // Part, pages of its metadata and its memory, then the file.
            const uint32_t part = number(), room = 0x40000;
            require(part < ART_ADSP_PARTS);
            parts[part].metadata = (uint64_t)number() << 12;
            parts[part].memory = (uint64_t)number() << 12;
            const uint32_t bytes = number();
            free(files[part]);
            files[part] = malloc(bytes);
            for (uint32_t i = 0; i < bytes; ++i) files[part][i] = (uint8_t)number();
            results[0] = art_image_open(&images[part], files[part], bytes, parts[part].memory, room);
        } else if (op == 'G') {
            // A missing image is refused without any access.
            struct ArtAdspPart some[ART_ADSP_PARTS] = {parts[0], {0, parts[1].metadata, parts[1].memory}};
            const uint32_t missing = number();
            if (missing) results[0] = art_adsp_start(&adsp, missing == 1 ? 0 : some);
            else results[0] = art_adsp_start(&adsp, parts);
            results[1] = adsp.state;
            count = 2;
        } else if (op == 'P') {
            results[0] = art_adsp_poll(&adsp);
        } else if (op == 'X') {
            results[0] = art_adsp_stop(&adsp);
            results[1] = adsp.state;
            count = 2;
        } else if (op == 'R') {
            const uint32_t bytes = number();
            char *const text = malloc(bytes);
            results[0] = art_adsp_reason(&adsp, text, bytes);
            printf("= %x", results[0]);
            for (const char *c = text; *c; ++c) printf(" %x", (uint8_t)*c);
            puts("");
            fflush(stdout);
            free(text);
            continue;
        } else {
            abort();
        }
        putchar('=');
        for (unsigned i = 0; i < count; ++i) printf(" %x", results[i]);
        puts("");
        fflush(stdout);
    }
    for (unsigned i = 0; i < ART_ADSP_PARTS; ++i) free(files[i]);
    return 0;
}
