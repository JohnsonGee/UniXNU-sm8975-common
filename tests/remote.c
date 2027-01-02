// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include <string.h>
#include "line.h"
#include "ArtRemote/Adsp.h"
#include "ArtRemote/Glink.h"
#include "ArtRemote/Qrtr.h"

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

static void glink_arguments(void)
{
    const struct ArtIo io = bridge(1);
    const struct ArtSignal signal = {3, 0};
    struct ArtSmem closed = {0};
    struct ArtPipe pipe = {0};
    struct ArtGlink glink = {0};
    struct ArtChannel good = {"a", 8, 1, 7, 7}, bad[] = {{0, 8, 1, 0, 0}, {"", 8, 1, 0, 0}, {"a", 0, 1, 0, 0},
        {"a", 8, 0, 0, 0}, {"a", 8, 33, 0, 0}, {"12345678901234567890123456789012", 8, 1, 0, 0}};
    uint32_t channel, bytes;
    require(!art_pipe_open(0, &closed, &io, 2, signal, false) && !art_pipe_open(&pipe, 0, &io, 2, signal, false));
    for (unsigned i = 0; i < 5; ++i) {
        const struct ArtIo part = incomplete(i);
        pipe.smem = &closed;
        require(!art_pipe_open(&pipe, &closed, i < 4 ? &part : 0, 2, signal, false) && !pipe.smem);
    }
    for (unsigned i = 0; i < 2; ++i) {
        struct ArtPipe *const p = i ? &pipe : 0;
        require(!art_pipe_readable(p) && !art_pipe_writable(p) && !art_pipe_settled(p));
        require(!art_pipe_peek(p, 0, &bytes, 1) && !art_pipe_skip(p, 8) && !art_pipe_send(p, 0, 0, 0, 0));
    }
    require(!art_glink_open(0, &closed, &io, 2, signal, false, &good, 1));
    for (unsigned i = 0; i < 9; ++i) {
        glink.failed = false;
        glink.pipe.smem = &closed;
        require(!art_glink_open(&glink, &closed, &io, 2, signal, false, i < 6 ? &bad[i] : i == 6 ? 0 : &good,
                                   i == 7 ? 0 : i == 8 ? 0x10000 : 1) && glink.failed);
        require(glink.pipe.smem && good.remote);  // refused before the rings
    }
    glink.failed = false;
    require(!art_glink_open(&glink, &closed, &io, 2, signal, false, &good, 1) && glink.failed && !glink.pipe.smem);
    for (unsigned i = 0; i < 2; ++i) {
        struct ArtGlink *const g = i ? &glink : 0;
        require(!art_glink_start(g) && art_glink_next(g, &channel, &bytes) == ART_GLINK_FAILED);
        require(!art_glink_return(g, 0, 1) && !art_glink_request(g, 0, 1));
    }
    glink.failed = false;
    require(art_glink_next(&glink, 0, &bytes) == ART_GLINK_FAILED);
    require(art_glink_next(&glink, &channel, 0) == ART_GLINK_FAILED);
}

static void qrtr_arguments(void)
{
    const struct ArtIo io = bridge(1);
    uint32_t message[4] = {0}, buffer, length;
    struct ArtChannel channel = {"a", 16, 32, 0, 0};
    struct ArtGlink link = {.channels = &channel, .count = 1};
    struct ArtMessages m = {0};
    struct ArtQrtr q = {0};
    struct ArtQrtrItem item;
    struct ArtQrtrService place;
    link.pipe.ipcc = io;
    for (unsigned i = 0; i < 6; ++i) {
        m.link = &link;
        link.failed = i == 1;
        require(!art_messages_open(i ? &m : 0, i == 2 ? 0 : &link, i == 3, i == 4 ? 0 : message, i == 5 ? 15 : 16));
        require(!i == !!m.link);
    }
    link.failed = false;
    for (unsigned i = 0; i < 2; ++i) {
        struct ArtMessages *const some = i ? &m : 0;
        art_messages_done(some, 1);
        art_messages_flush(some);
        require(!art_messages_take(some, 8, &buffer, &length) && !art_messages_send(some, 0, 0, message, 4));
    }
    art_messages_reset(0);
    require(art_messages_open(&m, &link, 0, message, 16));
    require(!art_messages_take(&m, 8, 0, &length) && !art_messages_take(&m, 8, &buffer, 0) && !link.failed);
    // Its last buffer has the highest bit.
    m.taken = UINT32_MAX;
    art_messages_done(&m, 33);
    art_messages_done(&m, 0);
    require(!m.due);
    art_messages_done(&m, 32);
    require(m.due == UINT32_C(1) << 31 && m.taken == UINT32_MAX);

    struct ArtQrtrOffer offers[][2] = {{{1, 0, 1, 0, 0}, {1, 0, 2, 1, 1}}, {{1, 0, 1, 0, 0}, {0, 0, 2, 0, 0}},
        {{1, 0, 1, 0, 0}, {1, 0, 0, 0, 0}}, {{1, 0, 1, 0, 0}, {2, 0, 1, 0, 0}},
        {{1, 0, 1, 0, 0}, {1, 0, ART_QRTR_CONTROL, 0, 0}}};
    const struct ArtQrtrMemory good = {message, 16, &place, 1, offers[0], 2};
    for (unsigned i = 0; i < 9; ++i) {
        struct ArtQrtrMemory bad = good;
        if (i == 1) bad.services = 0;
        if (i == 2) bad.places = 0;
        if (i == 3) bad.offers = 0;
        if (i >= 4 && i < 8) bad.offers = offers[i - 3];
        if (i == 8) bad.bytes = 15;
        q.memory.services = &place;
        require(!art_qrtr_open(&q, &link, 0, i ? &bad : 0) && !q.memory.services);
    }
    require(!art_qrtr_open(0, &link, 0, &good));
    for (unsigned i = 0; i < 3; ++i) {
        struct ArtQrtr *const some = i ? &q : 0;
        // The last time it is open, but its channel is not.
        if (i == 2) require(art_qrtr_open(&q, &link, 0, &good) && !offers[0][1].shown && !offers[0][1].told);
        require(!art_qrtr_feed(some, ART_GLINK_RECORD, 8) && !art_qrtr_done(some) && !art_qrtr_find(some, 1, 0));
        require(art_qrtr_next(some, &item) == ART_QRTR_NOTHING && art_qrtr_next(some, 0) == ART_QRTR_NOTHING);
        require(art_qrtr_send(some, 9, 5, 9, message, 4) == ART_SENT_NEVER);
        require(art_qrtr_leave(some, 9) == ART_SENT_NEVER && art_qrtr_offer(some, 0, true) == (i == 2));
        require(!art_qrtr_offer(some, 2, true) && art_qrtr_feed(some, ART_GLINK_NOTHING, 0) == (i == 2));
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
        art_adsp_watchdog(a);
        require(!i || a->state != ART_ADSP_CRASHED);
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
    glink_arguments();
    qrtr_arguments();
    adsp_arguments();
    struct ArtSmem smem = {0};
    struct ArtAoss aoss = {0};
    struct ArtSmp2p link = {0};
    const struct ArtIo ipcc = controller(1);
    struct ArtSource source;
    art_ipcc_source(&source, &ipcc);
    const struct ArtMonitor monitor = {&cookie, monitor_call, pause_once};
    struct ArtScm scm = {0};
    struct ArtAdsp adsp = {0};
    struct ArtGlink glink = {0};
    struct ArtPipe *const pipe = &glink.pipe;
    struct ArtChannel *channels = 0;
    char names[3][ART_GLINK_MAX_NAME + 1];
    struct ArtQrtr qrtr = {0};
    struct ArtQrtrMemory memory = {0};
    struct ArtImage images[ART_ADSP_PARTS] = {{0}};
    struct ArtAdspPart parts[ART_ADSP_PARTS] = {{&images[0], 0, 0}, {&images[1], 0, 0}};
    uint8_t *files[ART_ADSP_PARTS] = {0};
    char op;
    while (scanf(" %c", &op) == 1) {
        uint32_t results[8] = {0};
        unsigned count = 1;
        struct ArtSmemItem item = {0};
        if (op == 'J') {
            line_command(&source);
            continue;
        }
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
        } else if (op == 'W') {
            art_adsp_watchdog(&adsp);
            results[0] = adsp.state;
        } else if (op == 'X') {
            results[0] = art_adsp_stop(&adsp);
            results[1] = adsp.state;
            count = 2;
        } else if (op == 'H') {
            const uint32_t host = number();
            const struct ArtSignal s = signal();
            const bool running = number();
            const uint32_t total = number();
            require(total && total <= 3);
            free(channels);
            channels = malloc(total*sizeof(*channels));
            memset(channels, 0x5a, total*sizeof(*channels));
            for (uint32_t i = 0; i < total; ++i) {
                channels[i].bytes = number();
                channels[i].buffers = number();
                channels[i].name = names[i];
                const uint32_t length = number();
                require(length <= ART_GLINK_MAX_NAME);
                for (uint32_t j = 0; j < length; ++j) names[i][j] = (char)number();
                names[i][length] = 0;
            }
            memset(&glink, 0x01, sizeof(glink));
            glink.keeps = false;
            results[0] = art_glink_open(&glink, &smem, &ipcc, host, s, running, channels, total);
        } else if (op == 'h') {
            results[0] = art_glink_start(&glink);
        } else if (op == 'n') {
            results[1] = results[2] = 0x5a;
            results[0] = art_glink_next(&glink, &results[1], &results[2]);
            count = 3;
        } else if (op == 'y') {
            const uint32_t channel = number();
            results[0] = art_glink_return(&glink, channel, number());
        } else if (op == 'q') {
            const uint32_t channel = number();
            results[0] = art_glink_request(&glink, channel, number());
        } else if (op == 'v') {
            results[0] = art_pipe_readable(pipe);
            results[1] = art_pipe_writable(pipe);
            require(art_pipe_settled(pipe) == (pipe->smem && !results[0] && results[1] == pipe->out_bytes - 16));
            count = 2;
        } else if (op == 'd') {
            results[0] = art_pipe_skip(pipe, number());
        } else if (op == 'w') {
            const uint32_t first = number(), second = number(), bytes = number();
            uint8_t *const data = malloc(bytes ? bytes : 1);
            for (uint32_t i = 0; i < bytes; ++i) data[i] = (uint8_t)number();
            require(!bytes || !art_pipe_send(pipe, first, second, 0, bytes));
            results[0] = art_pipe_send(pipe, first, second, data, bytes);
            free(data);
        } else if (op == 'k') {
            const uint32_t at = number(), bytes = number();
            uint8_t *const data = malloc(bytes ? bytes : 1);
            require(!art_pipe_peek(pipe, at, 0, bytes));
            results[0] = art_pipe_peek(pipe, at, data, bytes);
            printf("= %x", results[0]);
            for (uint32_t i = 0; results[0] && i < bytes; ++i) printf(" %x", data[i]);
            puts("");
            fflush(stdout);
            free(data);
            continue;
        } else if (op == 'Q') {
            const uint32_t index = number();
            free(memory.message);
            free(memory.services);
            free(memory.offers);
            memory.bytes = number();
            memory.places = number();
            memory.offered = number();
            memory.message = malloc(memory.bytes);
            memory.services = malloc(memory.places*sizeof(*memory.services));
            memory.offers = malloc((memory.offered + 1)*sizeof(*memory.offers));
            memset(memory.services, 0x5a, memory.places*sizeof(*memory.services));
            for (uint32_t i = 0; i < memory.offered; ++i) {
                memory.offers[i].service = number();
                memory.offers[i].instance = number();
                memory.offers[i].port = number();
            }
            memset(&qrtr, 0x01, sizeof(qrtr));
            results[0] = art_qrtr_open(&qrtr, &glink, index, &memory);
        } else if (op == 'g') {
            // The next event of the link, for the channel with this index
            const uint32_t index = number();
            results[0] = art_glink_next(&glink, &results[1], &results[2]);
            if (!results[0] || results[0] == ART_GLINK_FAILED || results[1] == index)
                results[3] = art_qrtr_feed(&qrtr, results[0], results[2]);
            count = 4;
        } else if (op == 'C') {
            results[0] = art_qrtr_feed(&qrtr, ART_GLINK_CLOSED, 0);
        } else if (op == 'z') {
            results[0] = art_qrtr_done(&qrtr);
        } else if (op == 'T') {
            const uint32_t from = number(), node = number(), port = number(), bytes = number();
            uint8_t *const data = malloc(bytes ? bytes : 1);
            for (uint32_t i = 0; i < bytes; ++i) data[i] = (uint8_t)number();
            require(art_qrtr_send(&qrtr, from, node, port, 0, bytes) == ART_SENT_NEVER);
            results[0] = art_qrtr_send(&qrtr, from, node, port, data, bytes);
            free(data);
        } else if (op == 'F') {
            const uint32_t index = number();
            results[0] = art_qrtr_offer(&qrtr, index, number());
        } else if (op == 'E') {
            results[0] = art_qrtr_leave(&qrtr, number());
        } else if (op == 'D') {
            const uint32_t service = number();
            const struct ArtQrtrService *const s = art_qrtr_find(&qrtr, service, number());
            if (s) {
                results[0] = s->instance;
                results[1] = s->node;
                results[2] = s->port;
                count = 3;
            } else count = 0;
        } else if (op == 'j') {
            results[0] = qrtr.refused;
            results[1] = qrtr.missed;
            results[2] = qrtr.messages.dropped;
            results[3] = qrtr.up;
            count = 4;
        } else if (op == 'x') {
            struct ArtQrtrItem item;
            memset(&item, 0x5a, sizeof(item));
            const enum ArtQrtrEvent event = art_qrtr_next(&qrtr, &item);
            printf("= %x", event);
            if (event) printf(" %x %x %x %x %x", item.service, item.instance, item.node, item.port, item.to);
            for (uint32_t i = 0; event && i < item.bytes; ++i) printf(" %x", ((const uint8_t *)item.data)[i]);
            puts("");
            fflush(stdout);
            continue;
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
    free(channels);
    free(memory.message);
    free(memory.services);
    free(memory.offers);
    return 0;
}
