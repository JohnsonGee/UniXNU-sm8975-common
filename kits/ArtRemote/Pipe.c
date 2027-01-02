// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtRemote/Pipe.h"

enum {
    CURSORS = 478, OUT = 479, IN = 480, CURSORS_BYTES = 32, OUT_BYTES = 0x4000,
    OUT_TAIL = 0, OUT_HEAD = 4, IN_TAIL = 8, IN_HEAD = 0xc,
    UNIT = 8, SMALLEST = 64,
    RESERVE = 16  // the vendor driver never fills these
};

static uint32_t load(const struct ArtPipe *p, uint32_t offset)
{
    return art_get(&p->smem->memory, offset);
}

static void store(const struct ArtPipe *p, uint32_t offset, uint32_t value)
{
    art_put(&p->smem->memory, offset, value);
}

// Bytes between the tail and the head of a ring.
static uint32_t used(const struct ArtPipe *p, uint32_t tail_at, uint32_t size)
{
    const uint32_t tail = load(p, p->cursors + tail_at), head = load(p, p->cursors + tail_at + 4);
    if (tail >= size || head >= size || (tail | head) % UNIT) return ART_PIPE_DAMAGED;
    return head >= tail ? head - tail : size - tail + head;
}

static uint32_t wrap(uint32_t offset, uint32_t size)
{
    return offset < size ? offset : offset - size;
}

bool art_pipe_open(struct ArtPipe *p, const struct ArtSmem *smem, const struct ArtIo *ipcc,
                      uint32_t host, struct ArtSignal signal, bool running)
{
    struct ArtSmemItem cursors, out;
    if (!p) return false;
    p->smem = 0;
    if (!art_io_bind(&p->ipcc, ipcc) || !art_smem_claim(smem, host, CURSORS, CURSORS_BYTES, &cursors) ||
        !art_smem_claim(smem, host, OUT, OUT_BYTES, &out)) return false;
    p->signal = signal;
    p->host = host;
    p->cursors = cursors.offset;
    p->out = out.offset;
    p->out_bytes = OUT_BYTES;
    p->in = p->in_bytes = 0;
    p->smem = smem;
    store(p, p->cursors + OUT_HEAD, 0);
    store(p, p->cursors + IN_TAIL, 0);
    if (running) return true;
    store(p, p->cursors + OUT_TAIL, 0);
    store(p, p->cursors + IN_HEAD, 0);
    return true;
}

uint32_t art_pipe_readable(struct ArtPipe *p)
{
    struct ArtSmemItem item;
    if (!p || !p->smem) return 0;
    if (!p->in) {
        if (!art_smem_find(p->smem, p->host, IN, &item) || item.bytes < SMALLEST || item.bytes % UNIT) return 0;
        p->in = item.offset;
        p->in_bytes = item.bytes;
    }
    return used(p, IN_TAIL, p->in_bytes);
}

bool art_pipe_settled(struct ArtPipe *p)
{
    return p && p->smem && !art_pipe_readable(p) && !used(p, OUT_TAIL, p->out_bytes);
}

bool art_pipe_peek(struct ArtPipe *p, uint32_t at, void *to, uint32_t bytes)
{
    const uint32_t ready = art_pipe_readable(p);
    if (ready == ART_PIPE_DAMAGED || at > ready || bytes > ready - at || !to) return false;
    // Volatile keeps the compiler from calling memcpy.
    volatile uint8_t *const out = to;
    uint32_t from = load(p, p->cursors + IN_TAIL) + at, word = 0;
    for (uint32_t i = 0; i < bytes; ++i, ++from) {
        from = wrap(from, p->in_bytes);
        if (!i || from % 4 == 0) word = load(p, p->in + from / 4 * 4);
        out[i] = (uint8_t)(word >> 8*(from % 4));
    }
    return true;
}

bool art_pipe_skip(struct ArtPipe *p, uint32_t bytes)
{
    const uint32_t ready = art_pipe_readable(p);
    if (ready == ART_PIPE_DAMAGED || bytes > ready || bytes % UNIT) return false;
    if (bytes) store(p, p->cursors + IN_TAIL, wrap(load(p, p->cursors + IN_TAIL) + bytes, p->in_bytes));
    return true;
}

uint32_t art_pipe_writable(const struct ArtPipe *p)
{
    if (!p || !p->smem) return 0;
    const uint32_t busy = used(p, OUT_TAIL, p->out_bytes);
    if (busy == ART_PIPE_DAMAGED) return busy;
    return busy < p->out_bytes - RESERVE ? p->out_bytes - RESERVE - busy : 0;
}

bool art_pipe_send_both(const struct ArtPipe *p, uint32_t first, uint32_t second, const void *head,
                           uint32_t head_bytes, const void *data, uint32_t bytes)
{
    const uint32_t room = art_pipe_writable(p);
    const uint8_t *const parts[] = {head, data};
    if (room == ART_PIPE_DAMAGED || room < UNIT || head_bytes > room - UNIT ||
        bytes > room - UNIT - head_bytes || (head_bytes && !head) || (bytes && !data)) return false;
    const uint32_t total = head_bytes + bytes;
    uint32_t to = load(p, p->cursors + OUT_HEAD);
    store(p, p->out + to, first);
    store(p, p->out + to + 4, second);
    to = wrap(to + UNIT, p->out_bytes);
    for (uint32_t at = 0; at < total; to = wrap(to + UNIT, p->out_bytes))
        for (uint32_t half = 0; half < UNIT; half += 4) {
            uint32_t word = 0;
            for (uint32_t i = 0; i < 4 && at < total; ++i, ++at)
                word |= (uint32_t)(at < head_bytes ? parts[0][at] : parts[1][at - head_bytes]) << 8*i;
            store(p, p->out + to + half, word);
        }
    // The head makes the record visible.
    store(p, p->cursors + OUT_HEAD, to);
    art_ipcc_send(&p->ipcc, p->signal);
    return true;
}

bool art_pipe_send(const struct ArtPipe *p, uint32_t first, uint32_t second, const void *data, uint32_t bytes)
{
    return art_pipe_send_both(p, first, second, 0, 0, data, bytes);
}
