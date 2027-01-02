// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtRemote/Rpc.h"

enum { FREE, PREPARED, SENT, ANSWERED };
enum {
    KERNEL = 1,                 // target for calls of a kernel, which belong to no process
    WORDS = 10,                 // of a request
    ANSWER = 12, LONG_ANSWER = 24,
    EARLY = 1, HINT = 2         // the call goes on after such an answer
};

static void put(uint8_t *to, uint32_t at, uint64_t value, uint32_t bytes)
{
    for (uint32_t i = 0; i < bytes; ++i) to[at + i] = (uint8_t)(value >> 8*i);
}

static uint32_t up(uint32_t value, uint32_t unit)
{
    return (value + unit - 1) / unit * unit;
}

static bool usable(const struct ArtRpcMemory *m)
{
    return m->data && m->address && m->bytes && !((uintptr_t)m->data % 8) && !(m->address % ART_RPC_PAGE) &&
           !(m->bytes % ART_RPC_PAGE) && m->bytes - 1 <= UINT32_MAX - (uint32_t)m->address;
}

bool art_rpc_open(struct ArtRpc *r, struct ArtGlink *link, uint32_t channel, void *message, uint32_t bytes,
                  const struct ArtRpcMemory memory[ART_RPC_CALLS], enum ArtRpcProgram program)
{
    if (!r) return false;
    r->open = false;
    r->strays = 0;
    if (!memory || program > ART_RPC_SENSORS || (uintptr_t)message % 4) return false;
    for (uint32_t i = 0; i < ART_RPC_CALLS; ++i) {
        if (!usable(&memory[i])) return false;
        for (uint32_t j = 0; j < i; ++j)
            if (memory[i].address - memory[j].address < memory[j].bytes ||
                memory[j].address - memory[i].address < memory[i].bytes) return false;
        r->calls[i].memory.data = memory[i].data;
        r->calls[i].memory.address = memory[i].address;
        r->calls[i].memory.bytes = memory[i].bytes;
        r->calls[i].state = FREE;
    }
    r->program = program;
    return art_messages_open(&r->messages, link, channel, message, bytes);
}

// The answer has the number of the call, what the method returned, and in its long form the
// kind of answer. The number is never used again, so a late answer fits no other call.
static void take(struct ArtRpc *r, uint32_t length)
{
    const uint32_t *const in = (const uint32_t *)(const void *)r->messages.in;
    if (length >= LONG_ANSWER && (in[3] == EARLY || in[3] == HINT)) return;
    for (uint32_t i = 0; length >= ANSWER && i < ART_RPC_CALLS; ++i) {
        if (r->calls[i].state != SENT || in[0] != (r->calls[i].sequence << 16 | (i + 1) << 8 | r->program) ||
            in[1] != r->calls[i].sequence >> 16) continue;
        r->calls[i].state = ANSWERED;
        r->calls[i].result = (int32_t)in[2];
        return;
    }
    ++r->strays;
}

bool art_rpc_feed(struct ArtRpc *r, enum ArtGlinkEvent event, uint32_t bytes)
{
    if (!r) return false;
    if (event == ART_GLINK_RECORD) {
        uint32_t buffer = 0, length = 0;
        if (!r->open || !art_messages_take(&r->messages, bytes, &buffer, &length)) return false;
        if (!buffer) return true;
        take(r, length);
        art_messages_done(&r->messages, buffer);
    } else if (event == ART_GLINK_NOTHING) {
        if (r->open) art_messages_flush(&r->messages);
    } else {
        // The buffers of both sides are void, and no call gets an answer any more.
        art_messages_reset(&r->messages);
        r->open = event == ART_GLINK_OPENED;
    }
    return true;
}

// The memory begins with three lists: place and length of each part, which entry of the third
// list belongs to it, and the pages that it lies in. Then there is room for the ADSP.
bool art_rpc_prepare(struct ArtRpc *r, uint32_t call, const struct ArtRpcCall *what, uint8_t *parts[ART_RPC_PARTS])
{
    if (!r || !r->open || call >= ART_RPC_CALLS || !what || !parts || what->method > 31 || what->in > ART_RPC_PARTS ||
        what->out > ART_RPC_PARTS - what->in || r->calls[call].state == SENT) return false;
    const struct ArtRpcMemory *const m = &r->calls[call].memory;
    const uint32_t count = what->in + what->out;
    uint8_t *const to = m->data;
    uint32_t end = ART_RPC_HEAD;
    for (uint32_t i = 0; i < count; ++i) {
        const uint32_t place = up(end, ART_RPC_UNIT);
        if (place > m->bytes || what->bytes[i] > m->bytes - place) return false;
        end = place + what->bytes[i];
        parts[i] = to + place;
    }
    for (uint32_t i = 0; i < ART_RPC_HEAD; ++i) to[i] = 0;
    for (uint32_t i = 0; i < count; ++i) {
        const uint32_t bytes = what->bytes[i], place = (uint32_t)(parts[i] - to), first = place / ART_RPC_PAGE;
        for (uint32_t j = 0; i >= what->in && j < bytes; ++j) parts[i][j] = 0;
        put(to, 16*count + 8*i + 4, i, 4);
        if (!bytes) continue;
        put(to, 16*i, (uint32_t)m->address + place, 8);
        put(to, 16*i + 8, bytes, 8);
        put(to, 16*count + 8*i, 1, 4);
        put(to, 24*count + 16*i, m->address + first*ART_RPC_PAGE, 8);
        put(to, 24*count + 16*i + 8, up(place + bytes, ART_RPC_PAGE) - first*ART_RPC_PAGE, 8);
    }
    r->calls[call].target = what->target;
    r->calls[call].scalars = what->method << 24 | what->in << 16 | what->out << 8;
    r->calls[call].bytes = up(end, ART_RPC_PAGE);
    r->calls[call].sequence = ++r->sequence;
    r->calls[call].state = PREPARED;
    return true;
}

enum ArtSent art_rpc_send(struct ArtRpc *r, uint32_t call)
{
    if (!r || !r->open || call >= ART_RPC_CALLS || r->calls[call].state != PREPARED) return ART_SENT_NEVER;
    const struct ArtRpcMemory *const m = &r->calls[call].memory;
    const uint32_t sequence = r->calls[call].sequence;
    const struct { uint32_t words[WORDS]; } request = {{
        r->calls[call].target == KERNEL ? 0 : ART_RPC_PROCESS, ART_RPC_PROCESS + call,
        sequence << 16 | (call + 1) << 8 | r->program, sequence >> 16, r->calls[call].target, r->calls[call].scalars,
        (uint32_t)m->address, (uint32_t)(m->address >> 32), r->calls[call].bytes, 0}};
    const enum ArtSent sent = art_messages_send(&r->messages, 0, 0, request.words, 4*WORDS);
    if (sent == ART_SENT) r->calls[call].state = SENT;
    return sent;
}

bool art_rpc_answer(struct ArtRpc *r, uint32_t call, int32_t *result)
{
    if (!r || call >= ART_RPC_CALLS || !result || r->calls[call].state != ANSWERED) return false;
    *result = r->calls[call].result;
    r->calls[call].state = FREE;
    return true;
}
