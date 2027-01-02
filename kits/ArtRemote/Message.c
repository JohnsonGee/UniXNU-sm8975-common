// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtRemote/Message.h"

enum { UNIT = 8, DATA_HEADER = 16 };

struct head {
    uint32_t command, word;
    uint32_t bytes, left;  // of a part, and what follows in later ones
};

static const struct ArtChannel *channel_of(const struct ArtMessages *m)
{
    return &m->link->channels[m->channel];
}

static uint32_t bit_of(const struct ArtMessages *m, uint32_t buffer)
{
    return buffer && buffer <= channel_of(m)->buffers ? UINT32_C(1) << (buffer - 1) : 0;
}

bool art_messages_open(struct ArtMessages *m, struct ArtGlink *link, uint32_t channel, void *in,
                          uint32_t room)
{
    if (!m) return false;
    m->link = 0;
    if (!link || link->failed || channel >= link->count || !in || room < link->channels[channel].bytes) return false;
    m->link = link;
    m->channel = channel;
    m->in = in;
    m->room = room;
    m->dropped = 0;
    art_messages_reset(m);
    return true;
}

void art_messages_reset(struct ArtMessages *m)
{
    if (!m) return;
    for (uint32_t i = 0; i < ART_MESSAGE_LENT; ++i) {
        m->lent[i].number = m->lent[i].bytes = 0;
        m->lent[i].busy = false;
    }
    m->current = m->filled = 0;
    m->taken = m->spoiled = m->due = 0;
    m->asked = false;
}

// One more buffer of the other side. Without a free place it is not used.
static void lend(struct ArtMessages *m, uint32_t number, uint32_t bytes)
{
    uint32_t place = ART_MESSAGE_LENT;
    for (uint32_t i = 0; i < ART_MESSAGE_LENT; ++i) {
        if (m->lent[i].bytes && m->lent[i].number == number) { place = i; break; }
        if (!m->lent[i].bytes && place == ART_MESSAGE_LENT) place = i;
    }
    m->asked = false;
    if (!bytes || place == ART_MESSAGE_LENT) return;
    m->lent[place].number = number;
    m->lent[place].bytes = bytes;
    m->lent[place].busy = false;
}

static void used(struct ArtMessages *m, uint32_t number, bool keep)
{
    for (uint32_t i = 0; i < ART_MESSAGE_LENT; ++i)
        if (m->lent[i].bytes && m->lent[i].number == number) {
            m->lent[i].busy = false;
            if (!keep) m->lent[i].bytes = 0;
        }
}

static void spoil(struct ArtMessages *m)
{
    m->spoiled |= bit_of(m, m->current);
    m->current = 0;
}

// One part of a message. The parts follow each other, and a message that is
// interrupted by another one is lost. Its buffer still goes back after the last part.
static bool part(struct ArtMessages *m, const struct head *head, uint32_t *buffer, uint32_t *length)
{
    const uint32_t number = head->word, size = head->bytes, bit = bit_of(m, number);
    if ((head->command & UINT16_MAX) == ART_GLINK_DATA) {
        // A buffer that we did not lend, or not again yet
        if (!bit || (m->taken & bit && number != m->current)) { ++m->dropped; return true; }
        if (m->current != number) spoil(m);
        m->taken |= bit;
        m->current = number;
        m->filled = 0;
    }
    if (number && number == m->current) {
        if (size > m->room - m->filled) spoil(m);
        else if (!art_pipe_peek(&m->link->pipe, DATA_HEADER, m->in + m->filled, size)) return false;
        else m->filled += size;
    }
    if (head->left) return true;
    if (m->spoiled & bit) {
        m->spoiled &= ~bit;
        ++m->dropped;
        art_messages_done(m, number);
    } else if (number && number == m->current) {
        m->current = 0;
        *buffer = number;
        *length = m->filled;
    }
    return true;
}

static bool record(struct ArtMessages *m, uint32_t bytes, uint32_t *buffer, uint32_t *length)
{
    struct ArtPipe *const pipe = &m->link->pipe;
    struct head head = {0, 0, 0, 0};
    if (!art_pipe_peek(pipe, 0, &head, bytes < DATA_HEADER ? bytes : DATA_HEADER)) return false;
    const uint32_t command = head.command & UINT16_MAX, word = head.word;
    if (command == ART_GLINK_BUFFERS) {
        for (uint32_t i = 0; i < word && UNIT*(i + 2) <= bytes; ++i) {
            struct { uint32_t bytes, number; } item;
            if (!art_pipe_peek(pipe, UNIT*(i + 1), &item, sizeof(item))) return false;
            lend(m, item.number, item.bytes);
        }
    } else if (command == ART_GLINK_DONE || command == ART_GLINK_DONE_KEEP)
        used(m, word, command == ART_GLINK_DONE_KEEP);
    else if (command == ART_GLINK_GRANTED) {
        // After a refusal the next message asks again.
        if (!word) m->asked = false;
    } else if (command == ART_GLINK_DATA || command == ART_GLINK_MORE)
        // The other side may have changed the record since it was measured.
        return bytes >= DATA_HEADER && head.bytes <= bytes - DATA_HEADER && part(m, &head, buffer, length);
    return true;
}

bool art_messages_take(struct ArtMessages *m, uint32_t bytes, uint32_t *buffer, uint32_t *length)
{
    if (!m || !m->link || m->link->failed || !buffer || !length) return false;
    *buffer = *length = 0;
    if (record(m, bytes, buffer, length) && art_pipe_skip(&m->link->pipe, bytes)) return true;
    *buffer = 0;
    m->link->failed = true;
    return false;
}

void art_messages_done(struct ArtMessages *m, uint32_t buffer)
{
    if (!m || !m->link) return;
    m->due |= m->taken & bit_of(m, buffer);
    art_messages_flush(m);
}

void art_messages_flush(struct ArtMessages *m)
{
    if (!m || !m->link) return;
    for (uint32_t number = 1; m->due >> (number - 1); ++number) {
        const uint32_t bit = UINT32_C(1) << (number - 1);
        if (!(m->due & bit)) continue;
        if (!art_glink_return(m->link, m->channel, number)) return;
        m->due &= ~bit;
        m->taken &= ~bit;
        if (number == ART_GLINK_MAX_BUFFERS) return;
    }
}

enum ArtSent art_messages_send(struct ArtMessages *m, const uint32_t *head, uint32_t words,
                                  const void *data, uint32_t bytes)
{
    if (!m || !m->link || m->link->failed || !channel_of(m)->remote) return ART_SENT_NEVER;
    if (words > ART_MESSAGE_HEAD || (words && !head) || (bytes && !data) || !(words | bytes) ||
        bytes > ART_MESSAGE_LIMIT - 4*words) return ART_SENT_NEVER;
    if (channel_of(m)->unanswered) return ART_SENT_LATER;
    const uint32_t total = 4*words + (bytes + 3) / 4 * 4;
    uint32_t best = ART_MESSAGE_LENT;
    for (uint32_t i = 0; i < ART_MESSAGE_LENT; ++i)
        if (!m->lent[i].busy && m->lent[i].bytes >= total &&
            (best == ART_MESSAGE_LENT || m->lent[i].bytes < m->lent[best].bytes)) best = i;
    if (best == ART_MESSAGE_LENT) {
        if (!m->asked) m->asked = art_glink_request(m->link, m->channel, total);
        return ART_SENT_LATER;
    }
    struct { uint32_t bytes, left, head[ART_MESSAGE_HEAD]; } start;
    start.bytes = total;
    start.left = 0;
    for (uint32_t i = 0; i < words; ++i) start.head[i] = head[i];
    // A record is filled up with zeros, which are the last bytes of the message.
    if (!art_pipe_send_both(&m->link->pipe, ART_GLINK_DATA | (m->channel + 1) << 16, m->lent[best].number, &start,
                               UNIT + 4*words, data, bytes))
        return art_pipe_writable(&m->link->pipe) == ART_PIPE_DAMAGED ? ART_SENT_NEVER : ART_SENT_LATER;
    m->lent[best].busy = true;
    return ART_SENT;
}
