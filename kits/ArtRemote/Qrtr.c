// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtRemote/Qrtr.h"

// Types of packets. A control packet starts with its type once more, and then
// has up to four words.
enum {
    DATA = 1, HELLO = 2, BYE = 3, NEW_SERVICE = 4, NO_SERVICE = 5, NO_CLIENT = 6, RESUME = 7,
    NO_NODE = 13  // from a neighbor of a processor that is gone
};
enum {
    OLD = 1, NEW = 3,      // versions of the header
    NEW_HEADER = 16,
    ASK = 5, LIMIT = 10    // messages to a port until a confirmation is wanted and needed
};
#define EVERYBODY UINT32_MAX

struct words {
    uint32_t a, b, c, d;
};

struct packet {
    uint32_t type, node, port, confirm, bytes, to_node, to, at;
};

static uint32_t half_at(const struct ArtQrtr *q, uint32_t at)
{
    return (uint32_t)q->messages.in[at] | (uint32_t)q->messages.in[at + 1] << 8;
}

static uint32_t word_at(const struct ArtQrtr *q, uint32_t at)
{
    return half_at(q, at) | half_at(q, at + 2) << 16;
}

// Words that follow the type in a control packet, or zero for an unknown one.
static uint32_t words_of(uint32_t type)
{
    if (type == NEW_SERVICE || type == NO_SERVICE) return 4;
    return type == NO_CLIENT || type == RESUME || type == NO_NODE ? 2 : 0;
}

static bool parse(const struct ArtQrtr *q, struct packet *p)
{
    if (q->length < NEW_HEADER || q->length % 4) return false;
    const uint8_t *const in = q->messages.in;
    if (in[0] == OLD) {
        if (q->length < ART_QRTR_HEADER) return false;
        p->at = ART_QRTR_HEADER;
        p->type = word_at(q, 4);
        p->node = word_at(q, 8);
        p->port = word_at(q, 12);
        p->confirm = word_at(q, 16);
        p->bytes = word_at(q, 20);
        p->to_node = word_at(q, 24);
        p->to = word_at(q, 28);
    } else if (in[0] == NEW) {
        p->at = NEW_HEADER + in[3];
        p->type = in[1];
        p->confirm = in[2] & 1;
        p->bytes = word_at(q, 4);
        p->node = half_at(q, 8);
        p->port = half_at(q, 10);
        p->to_node = half_at(q, 12);
        p->to = half_at(q, 14);
        if (p->port == (ART_QRTR_CONTROL & UINT16_MAX)) p->port = ART_QRTR_CONTROL;
        if (p->to == (ART_QRTR_CONTROL & UINT16_MAX)) p->to = ART_QRTR_CONTROL;
    } else return false;
    if (p->to == UINT16_MAX) p->to = ART_QRTR_CONTROL;  // what old firmware uses
    if (!p->bytes || p->bytes > q->length || p->at + (p->bytes + 3) / 4 * 4 != q->length) return false;
    // Packets are not passed on to other processors, and nobody speaks for us.
    if (p->node == ART_QRTR_US || p->node == EVERYBODY) return false;
    if ((p->type == DATA || p->type == RESUME) && p->to_node != ART_QRTR_US) return false;
    if (p->type == DATA) return p->to && p->to != ART_QRTR_CONTROL;
    return (p->to == ART_QRTR_CONTROL || p->type == RESUME) && p->bytes >= 4 + 4*words_of(p->type) &&
           word_at(q, p->at) == p->type;
}

static enum ArtSent say(struct ArtQrtr *q, uint32_t type, uint32_t from, uint32_t node, uint32_t to,
                           bool confirm, const void *data, uint32_t bytes)
{
    const struct { uint32_t words[ART_QRTR_HEADER / 4]; } head = {
        {OLD, type, ART_QRTR_US, from, confirm, bytes, node, to}};
    return art_messages_send(&q->messages, head.words, ART_QRTR_HEADER / 4, data, bytes);
}

static enum ArtSent control(struct ArtQrtr *q, uint32_t type, uint32_t from, uint32_t node, uint32_t to,
                               struct words words)
{
    const struct { uint32_t type; struct words words; } body = {type, words};
    return say(q, type, from, node, to, false, &body, sizeof(body));
}

// Forget who waits for whom at a port of a node, or at all of them for port zero.
static void forget(struct ArtQrtr *q, uint32_t node, uint32_t port)
{
    for (uint32_t i = 0; i < ART_QRTR_FLOWS; ++i)
        if (q->flows[i].node == node && (!port || q->flows[i].port == port)) q->flows[i].port = 0;
    for (uint32_t i = 0; i < ART_GLINK_MAX_BUFFERS; ++i)
        if (q->confirm[i].port && q->confirm[i].node == node && (!port || q->confirm[i].port == port)) {
            q->confirm[i].port = 0;
            art_messages_done(&q->messages, i + 1);
        }
}

// The connection is over. art_qrtr_next reports the rest.
static void end(struct ArtQrtr *q)
{
    for (uint32_t i = 0; i < ART_QRTR_FLOWS; ++i) q->flows[i].port = 0;
    for (uint32_t i = 0; i < ART_GLINK_MAX_BUFFERS; ++i)
        if (q->confirm[i].port) {
            q->confirm[i].port = 0;
            art_messages_done(&q->messages, i + 1);
        }
    for (uint32_t i = 0; i < q->memory.offered; ++i) q->memory.offers[i].told = false;
    q->ending = true;
}

bool art_qrtr_open(struct ArtQrtr *q, struct ArtGlink *link, uint32_t channel,
                      const struct ArtQrtrMemory *m)
{
    if (!q) return false;
    q->memory.services = 0;
    if (!m || !m->services || !m->places || (m->offered && !m->offers)) return false;
    for (uint32_t i = 0; i < m->offered; ++i) {
        struct ArtQrtrOffer *const o = &m->offers[i];
        if (!o->service || !o->port || o->port == ART_QRTR_CONTROL) return false;
        for (uint32_t j = 0; j < i; ++j) if (m->offers[j].port == o->port) return false;
    }
    if (!art_messages_open(&q->messages, link, channel, m->message, m->bytes)) return false;
    for (uint32_t i = 0; i < m->offered; ++i) m->offers[i].shown = m->offers[i].told = false;
    for (uint32_t i = 0; i < m->places; ++i) m->services[i].port = 0;
    for (uint32_t i = 0; i < ART_QRTR_FLOWS; ++i) q->flows[i].port = 0;
    for (uint32_t i = 0; i < ART_GLINK_MAX_BUFFERS; ++i) q->confirm[i].port = 0;
    q->buffer = q->length = q->node = q->refused = q->missed = 0;
    q->up = q->open = q->said = q->left = q->ending = q->shown = false;
    q->memory.offers = m->offers;
    q->memory.offered = m->offered;
    q->memory.places = m->places;
    q->memory.services = m->services;
    return true;
}

bool art_qrtr_feed(struct ArtQrtr *q, enum ArtGlinkEvent event, uint32_t bytes)
{
    if (!q || !q->memory.services) return false;
    if (event == ART_GLINK_RECORD)
        return q->open && !q->ending && !q->buffer &&
               art_messages_take(&q->messages, bytes, &q->buffer, &q->length);
    if (event == ART_GLINK_NOTHING) return true;
    // The buffers of both sides are void, so nothing may go back.
    art_messages_reset(&q->messages);
    end(q);
    q->open = event == ART_GLINK_OPENED;
    q->said = q->left = q->shown = false;
    q->buffer = 0;
    return true;
}

static void finish(struct ArtQrtr *q)
{
    art_messages_done(&q->messages, q->buffer);
    q->buffer = 0;
    q->shown = false;
}

// Say what the other side does not know yet. What finds no room is said later.
static void flush(struct ArtQrtr *q)
{
    if (!q->open || q->ending) return;
    if (!q->said && !q->left)
        q->said = control(q, HELLO, ART_QRTR_CONTROL, q->up ? q->node : EVERYBODY, ART_QRTR_CONTROL,
                          (struct words){0, 0, 0, 0}) == ART_SENT;
    // The buffer of a message goes back after its confirmation, so the other side
    // cannot send more messages than there are places for confirmations.
    for (uint32_t i = 0; q->said && i < ART_GLINK_MAX_BUFFERS; ++i) {
        if (!q->confirm[i].port) continue;
        const struct words ours = {ART_QRTR_US, q->confirm[i].to, 0, 0};
        if (control(q, RESUME, q->confirm[i].to, q->confirm[i].node, q->confirm[i].port, ours) != ART_SENT) break;
        q->confirm[i].port = 0;
        art_messages_done(&q->messages, i + 1);
    }
    art_messages_flush(&q->messages);
    for (uint32_t i = 0; q->up && q->said && i < q->memory.offered; ++i) {
        struct ArtQrtrOffer *const o = &q->memory.offers[i];
        if (o->shown == o->told) continue;
        const struct words place = {o->service, o->instance, ART_QRTR_US, o->port};
        if (control(q, o->shown ? NEW_SERVICE : NO_SERVICE, ART_QRTR_CONTROL, q->node, ART_QRTR_CONTROL,
                    place) != ART_SENT) break;
        o->told = o->shown;
    }
}

static struct ArtQrtrService *at_port(const struct ArtQrtr *q, uint32_t node, uint32_t port)
{
    for (uint32_t i = 0; i < q->memory.places; ++i) {
        struct ArtQrtrService *const s = &q->memory.services[i];
        if (s->port && s->node == node && (!port || s->port == port)) return s;
    }
    return 0;
}

static enum ArtQrtrEvent report(struct ArtQrtrItem *item, enum ArtQrtrEvent event, uint32_t node,
                                   uint32_t port)
{
    item->service = item->instance = item->to = item->bytes = 0;
    item->data = 0;
    item->node = node;
    item->port = port;
    return event;
}

static enum ArtQrtrEvent service(struct ArtQrtrItem *item, enum ArtQrtrEvent event,
                                    const struct ArtQrtrService *s)
{
    report(item, event, s->node, s->port);
    item->service = s->service;
    item->instance = s->instance;
    return event;
}

static enum ArtQrtrEvent lose(struct ArtQrtr *q, struct ArtQrtrItem *item, struct ArtQrtrService *s)
{
    service(item, ART_QRTR_LOST, s);
    s->port = 0;
    forget(q, item->node, item->port);
    return ART_QRTR_LOST;
}

static enum ArtQrtrEvent refuse(struct ArtQrtr *q)
{
    ++q->refused;
    finish(q);
    return ART_QRTR_NOTHING;
}

// A new service takes the place of the one that was at its port. That one is
// reported first, and the packet is read again at the next call.
static enum ArtQrtrEvent found(struct ArtQrtr *q, struct ArtQrtrItem *item, const struct words *words)
{
    const uint32_t node = words->c, port = words->d;
    if (!words->a || !port || port == ART_QRTR_CONTROL || node == ART_QRTR_US || node == EVERYBODY) return refuse(q);
    struct ArtQrtrService *s = at_port(q, node, port);
    const bool same = s && s->service == words->a && s->instance == words->b;
    if (s && !same) return lose(q, item, s);
    finish(q);
    if (same) return ART_QRTR_NOTHING;
    for (uint32_t i = 0; i < q->memory.places; ++i) {
        s = &q->memory.services[i];
        if (s->port) continue;
        s->service = words->a;
        s->instance = words->b;
        s->node = node;
        s->port = port;
        return service(item, ART_QRTR_FOUND, s);
    }
    ++q->missed;
    return ART_QRTR_NOTHING;
}

static enum ArtQrtrEvent hello(struct ArtQrtr *q, struct ArtQrtrItem *item, uint32_t node)
{
    finish(q);
    if (q->up) return ART_QRTR_NOTHING;
    // It wants to hear us again if it has said goodbye since.
    if (q->left) q->said = q->left = false;
    q->up = true;
    q->node = node;
    return report(item, ART_QRTR_UP, node, 0);
}

static enum ArtQrtrEvent gone(struct ArtQrtr *q, struct ArtQrtrItem *item, uint32_t node)
{
    if (node == ART_QRTR_US) return refuse(q);
    if (q->up && node == q->node) {
        // Nothing behind it can be reached either.
        finish(q);
        end(q);
        q->left = true;
        return ART_QRTR_NOTHING;
    }
    struct ArtQrtrService *const s = at_port(q, node, 0);
    if (s) return lose(q, item, s);
    forget(q, node, 0);
    finish(q);
    return report(item, ART_QRTR_DOWN, node, 0);
}

static enum ArtQrtrEvent handle(struct ArtQrtr *q, struct ArtQrtrItem *item)
{
    struct packet p;
    if (!parse(q, &p)) return refuse(q);
    if (p.type == DATA) {
        report(item, ART_QRTR_MESSAGE, p.node, p.port);
        item->to = p.to;
        item->data = q->messages.in + p.at;
        item->bytes = p.bytes;
        q->shown = true;
        return ART_QRTR_MESSAGE;
    }
    const uint32_t count = words_of(p.type), at = p.at + 4;
    const struct words words = {count ? word_at(q, at) : 0, count ? word_at(q, at + 4) : 0,
                                count > 2 ? word_at(q, at + 8) : 0, count > 2 ? word_at(q, at + 12) : 0};
    if (p.type == HELLO) return hello(q, item, p.node);
    if (p.type == BYE) return gone(q, item, p.node);
    if (p.type == NO_NODE) return gone(q, item, words.b);
    if (p.type == NEW_SERVICE) return found(q, item, &words);
    if (p.type == NO_SERVICE) {
        struct ArtQrtrService *const s = words.d ? at_port(q, words.c, words.d) : 0;
        finish(q);
        return s ? lose(q, item, s) : ART_QRTR_NOTHING;
    }
    if (p.type == NO_CLIENT) {
        // Each processor speaks for its own ports only.
        if (words.a != p.node || !words.b) return refuse(q);
        struct ArtQrtrService *const s = at_port(q, words.a, words.b);
        if (s) return lose(q, item, s);
        forget(q, words.a, words.b);
        finish(q);
        return report(item, ART_QRTR_LEFT, words.a, words.b);
    }
    if (p.type == RESUME)
        for (uint32_t i = 0; i < ART_QRTR_FLOWS; ++i)
            if (q->flows[i].node == words.a && q->flows[i].port == words.b) q->flows[i].port = 0;
    // The rest is not meant for us or asks for nothing.
    finish(q);
    return ART_QRTR_NOTHING;
}

enum ArtQrtrEvent art_qrtr_next(struct ArtQrtr *q, struct ArtQrtrItem *item)
{
    if (!q || !q->memory.services || !item) return ART_QRTR_NOTHING;
    for (;;) {
        if (q->ending) {
            for (uint32_t i = 0; i < q->memory.places; ++i)
                if (q->memory.services[i].port) return lose(q, item, &q->memory.services[i]);
            q->ending = false;
            if (q->up) {
                q->up = false;
                return report(item, ART_QRTR_DOWN, q->node, 0);
            }
        }
        flush(q);
        if (!q->buffer) return ART_QRTR_NOTHING;
        const enum ArtQrtrEvent event = handle(q, item);
        if (event != ART_QRTR_NOTHING) return event;
    }
}

bool art_qrtr_done(struct ArtQrtr *q)
{
    struct packet p;
    if (!q || !q->memory.services || !q->shown || !parse(q, &p)) return false;
    if (p.confirm && p.port) {
        q->confirm[q->buffer - 1].node = p.node;
        q->confirm[q->buffer - 1].port = p.port;
        q->confirm[q->buffer - 1].to = p.to;
        q->buffer = 0;
        q->shown = false;
    } else finish(q);
    flush(q);
    return true;
}

const struct ArtQrtrService *art_qrtr_find(const struct ArtQrtr *q, uint32_t service, uint32_t instance)
{
    if (!q || !q->memory.services || q->ending) return 0;
    for (uint32_t i = 0; i < q->memory.places; ++i) {
        const struct ArtQrtrService *const s = &q->memory.services[i];
        if (s->port && s->service == service && (!instance || s->instance == instance)) return s;
    }
    return 0;
}

// The place that counts the messages to a port. With all places in use one gives
// way that does not wait for a confirmation.
static uint32_t flow_of(const struct ArtQrtr *q, uint32_t node, uint32_t port, uint32_t *sent)
{
    uint32_t place = ART_QRTR_FLOWS, least = ASK;
    *sent = 0;
    for (uint32_t i = 0; i < ART_QRTR_FLOWS; ++i) {
        const uint32_t count = q->flows[i].port ? q->flows[i].sent : 0;
        if (q->flows[i].port == port && q->flows[i].node == node) {
            *sent = count;
            return i;
        }
        if (count < least) {
            least = count;
            place = i;
        }
    }
    return place;
}

enum ArtSent art_qrtr_send(struct ArtQrtr *q, uint32_t from, uint32_t node, uint32_t port,
                              const void *data, uint32_t bytes)
{
    uint32_t sent;
    if (!q || !q->memory.services || !q->open || q->ending || q->left) return ART_SENT_NEVER;
    if (!data || !bytes || bytes > ART_QRTR_LIMIT || !from || from == ART_QRTR_CONTROL || !port ||
        port == ART_QRTR_CONTROL || node == ART_QRTR_US || node == EVERYBODY) return ART_SENT_NEVER;
    if (!q->said) return ART_SENT_LATER;
    const uint32_t flow = flow_of(q, node, port, &sent);
    if (flow == ART_QRTR_FLOWS || sent == LIMIT) return ART_SENT_LATER;
    const enum ArtSent result = say(q, DATA, from, node, port, sent + 1 == ASK, data, bytes);
    if (result != ART_SENT) return result;
    q->flows[flow].node = node;
    q->flows[flow].port = port;
    q->flows[flow].sent = sent + 1;
    return ART_SENT;
}

bool art_qrtr_offer(struct ArtQrtr *q, uint32_t index, bool show)
{
    if (!q || !q->memory.services || index >= q->memory.offered) return false;
    struct ArtQrtrOffer *const o = &q->memory.offers[index];
    // Clients have to see that a service was away in between.
    if (show != o->shown && o->shown != o->told && q->up) return false;
    o->shown = show;
    return true;
}

enum ArtSent art_qrtr_leave(struct ArtQrtr *q, uint32_t port)
{
    if (!q || !q->memory.services || !q->open || q->ending || q->left || !q->up || !port ||
        port == ART_QRTR_CONTROL) return ART_SENT_NEVER;
    for (uint32_t i = 0; i < q->memory.offered; ++i)
        if (q->memory.offers[i].port == port && (q->memory.offers[i].shown || q->memory.offers[i].told))
            return ART_SENT_NEVER;
    if (!q->said) return ART_SENT_LATER;
    return control(q, NO_CLIENT, port, q->node, ART_QRTR_CONTROL, (struct words){ART_QRTR_US, port, 0, 0});
}
