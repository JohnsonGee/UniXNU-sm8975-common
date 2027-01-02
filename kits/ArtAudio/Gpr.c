// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtAudio/Gpr.h"

enum { ADSP = 2, US = 3 };          // the two processors
enum { HEADER = ART_GPR_HEADER / 4 };  // in words

bool art_gpr_open(struct ArtGpr *g, struct ArtGlink *link, uint32_t channel, void *message, uint32_t bytes)
{
    if (!g) return false;
    g->open = false;
    g->buffer = g->length = g->refused = 0;
    return !((uintptr_t)message % 4) && art_messages_open(&g->messages, link, channel, message, bytes);
}

bool art_gpr_feed(struct ArtGpr *g, enum ArtGlinkEvent event, uint32_t bytes)
{
    if (!g) return false;
    if (event == ART_GLINK_RECORD)
        return g->open && !g->buffer && art_messages_take(&g->messages, bytes, &g->buffer, &g->length);
    if (event == ART_GLINK_NOTHING) return true;
    // The buffers of both sides are void, so nothing may go back.
    art_messages_reset(&g->messages);
    g->buffer = 0;
    g->open = event == ART_GLINK_OPENED;
    return true;
}

// The first word has the version, the size of the header in words and the size of
// everything in bytes. A longer header is skipped.
static bool parse(const struct ArtGpr *g, struct ArtPacket *p)
{
    const uint32_t *const in = (const uint32_t *)(const void *)g->messages.in;
    if (g->length < ART_GPR_HEADER || g->length % 4) return false;
    const uint32_t version = in[0] & 15, words = in[0] >> 4 & 15, bytes = in[0] >> 8;
    if (version > 1 || words < HEADER || bytes > g->length || g->length - bytes > 3 || 4*words > bytes) return false;
    if ((in[1] & UINT16_MAX) != (US | ADSP << 8)) return false;
    p->from = in[2];
    p->to = in[3];
    p->token = in[4];
    p->opcode = in[5];
    p->data = in + words;
    p->words = bytes / 4 - words;
    return true;
}

bool art_gpr_next(struct ArtGpr *g, struct ArtPacket *packet)
{
    if (!g || !packet) return false;
    if (g->open) art_messages_flush(&g->messages);
    if (!g->buffer) return false;
    if (parse(g, packet)) return true;
    ++g->refused;
    art_gpr_done(g);
    return false;
}

void art_gpr_done(struct ArtGpr *g)
{
    if (!g || !g->buffer) return;
    art_messages_done(&g->messages, g->buffer);
    g->buffer = 0;
}

enum ArtSent art_gpr_send(struct ArtGpr *g, const struct ArtPacket *p)
{
    if (!g || !p || !g->open || p->words > ART_GPR_LIMIT / 4) return ART_SENT_NEVER;
    const struct { uint32_t words[HEADER]; } head = {
        {HEADER << 4 | (ART_GPR_HEADER + 4*p->words) << 8, ADSP | US << 8, p->from, p->to, p->token, p->opcode}};
    return art_messages_send(&g->messages, head.words, HEADER, p->data, 4*p->words);
}
