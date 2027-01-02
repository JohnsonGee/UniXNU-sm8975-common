// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtDisplay/Display.h"

enum {
    WAIT_MS = 2000, SETTLE_MS = 20, UNFINISHED = 2, MAX_LAYERS = 32,
    // Commands for the device
    INIT = 0x01000001, VOTE = 0x01000009,
    // Commands for a screen
    SET = 0x02000001, SHOW = 0x02000003, REGISTER, DEREGISTER, ENABLE, AFTER_ENABLE, DISABLE, AFTER_DISABLE,
    SET_MODE, SUPPLY = 0x0200000c, SUPPLY_REGISTER,
    // Events of a screen
    STARTED = 0x04000002, FINISHED, PANEL_DEAD = 0x04000008
};
// Properties
enum {
    HARDWARE = 0x10001, FIRMWARE = 0x10003, LAYERS = 0x10005, SCREENS = 0x1000a, FIRST_VOTE = 0x10010,
    LAYERS_ON = 0x1001c,
    DRAM_PEAK = 0x20011, DRAM_AVERAGE, LLCC_PEAK, LLCC_AVERAGE, CORE_PEAK, CORE_AVERAGE, CORE_CLOCK, ATTACH, DETACH,
    FRAME_NUMBER, REFRESH_BY_ITSELF,
    BLEND = 0x30002, ALPHA, ORDER, FROM, TO, ADDRESS = 0x3000a, FORMAT, STRIDES, ROTATION = 0x30016, PROTECTION,
    CACHE = 0x30024
};
static const uint32_t events[] = {STARTED, FINISHED, PANEL_DEAD};
enum { EVENTS = sizeof(events) / sizeof(events[0]) };

static void wait_once(const struct ArtDisplays *d)
{
    d->link->owner.memory.pause(d->link->owner.memory.context);
}

// Zero never names anything.
static uint32_t next(uint32_t *number)
{
    if (!++*number) ++*number;
    return *number;
}

static bool not_before(uint32_t frame, uint32_t other)
{
    return (int32_t)(frame - other) >= 0;
}

// Lists begin with their length.
static void read_capability(struct ArtDisplays *d, const struct ArtHfiIn *in, const struct ArtHfiPacket *packet,
                            const struct ArtHfiProperty *p)
{
    const uint32_t first = art_hfi_get(in, packet, p->value);
    if (p->property == HARDWARE) d->hardware = first;
    if (p->property == FIRMWARE) d->firmware = first;
    for (uint32_t i = 0; i < first && i + 1 < p->words; ++i) {
        const uint32_t at = p->value + 1 + i, value = art_hfi_get(in, packet, at);
        // A number with upper bits means the second half of a layer.
        if (p->property == LAYERS && value < MAX_LAYERS) d->layers |= 1u << value;
        if (p->property == SCREENS && i < ART_SCREENS) {
            d->screens[i].id = value & 0xffff;
            d->screens[i].state = ART_SCREEN_KNOWN;
        }
        if (p->property == LAYERS_ON && i < ART_SCREENS && 2*i + 2 < p->words) {
            d->inherited[i].id = art_hfi_get(in, packet, at + i);
            d->inherited[i].layers = art_hfi_get(in, packet, at + i + 1);
        }
    }
}

static void vote(struct ArtDisplays *d, const struct ArtHfiIn *in, const struct ArtHfiPacket *packet)
{
    struct ArtHfiProperty p = {0, 0, 0, 0, 0};
    while (art_hfi_property_next(in, packet, &p)) {
        const uint32_t index = p.property - FIRST_VOTE;
        if (index >= ART_VOTES || !p.words) continue;
        uint64_t value = art_hfi_get(in, packet, p.value);
        if (p.words > 1) value |= (uint64_t)art_hfi_get(in, packet, p.value + 1) << 32;
        if (!d->owner.vote(d->owner.context, (enum ArtDisplayVote)index, value)) ++d->failures;
    }
}

static void screen_packet(struct ArtDisplays *d, const struct ArtHfiIn *in, const struct ArtHfiPacket *p)
{
    uint32_t index = 0;
    while (index < ART_SCREENS && !(d->screens[index].state && d->screens[index].id == p->display)) ++index;
    if (index == ART_SCREENS) {
        ++d->damaged;
        return;
    }
    struct ArtScreen *const s = &d->screens[index];
    const uint32_t frame = art_hfi_get(in, p, 2);
    const bool known = frame && not_before(s->sent, frame);
    if (p->command == SUPPLY && p->words > 1) {
        const uint32_t supplies = art_hfi_get(in, p, 0), on = art_hfi_get(in, p, 1);
        if (!d->owner.supply(d->owner.context, index, supplies, on & 1)) ++d->failures;
    }
    if (p->command == PANEL_DEAD) s->dead = true;
    if ((p->command == STARTED || p->command == FINISHED) && known && not_before(frame, s->started)) s->started = frame;
    if (p->command == FINISHED && known && not_before(frame, s->finished)) s->finished = frame;
}

static void handle(struct ArtDisplays *d, uint32_t at, uint32_t bytes)
{
    struct ArtHfiIn in;
    struct ArtHfiPacket p;
    if (art_hfi_open(&in, &d->link->owner.memory, at, bytes)) {
        const bool answers = in.id == d->request.message;
        while (art_hfi_next(&in, &p)) {
            const bool accepted = art_hfi_accepted(p.flags);
            if (answers && p.id == d->request.packet && p.command == d->request.command) {
                d->request.answered = true;
                d->request.accepted = accepted;
            } else if (!accepted) ++d->errors;
            struct ArtHfiProperty property = {0, 0, 0, 0, 0};
            // The answer to INIT has packets with all that the firmware can do.
            if (p.command == VOTE) vote(d, &in, &p);
            else if (answers && d->request.command == INIT)
                while (art_hfi_property_next(&in, &p, &property)) read_capability(d, &in, &p, &property);
            else if (p.command == SUPPLY || p.command >> 24 == 4) screen_packet(d, &in, &p);
        }
    }
    if (in.wrong) ++d->damaged;
}

bool art_displays_poll(struct ArtDisplays *d)
{
    uint32_t at, bytes;
    if (!d || !d->link) return false;
    while (art_link_take(d->link, &at, &bytes)) handle(d, at, bytes);
    if (d->link->state != ART_LINK_LOST) return true;
    for (uint32_t i = 0; i < ART_SCREENS; ++i)
        if (d->screens[i].state) d->screens[i].state = ART_SCREEN_LOST;
    return false;
}

static bool begin(struct ArtDisplays *d, struct ArtHfiOut *out, uint32_t about, uint32_t display)
{
    uint32_t at;
    if (!art_link_buffer(d->link, &at)) return false;
    art_hfi_begin(out, &d->link->owner.memory, at, ART_MESSAGE_BYTES, about, display, next(&d->ids));
    return true;
}

static bool finish(struct ArtDisplays *d, struct ArtHfiOut *out)
{
    const uint32_t bytes = art_hfi_end(out);
    return bytes && art_link_send(d->link, out->begin, bytes);
}

// Send one command and wait for the answer. mode is only for SET_MODE.
static enum ArtDisplayResult ask(struct ArtDisplays *d, const struct ArtScreen *s, uint32_t command, uint32_t mode)
{
    struct ArtHfiOut out;
    const uint32_t display = s ? s->id : 0;
    if (!begin(d, &out, s ? ART_HFI_DISPLAY : ART_HFI_DEVICE, display)) return ART_DISPLAY_NOT_SENT;
    d->request.message = d->ids;
    d->request.packet = next(&d->ids);
    d->request.command = command;
    d->request.answered = false;
    art_hfi_packet(&out, command, command == SET_MODE ? ART_HFI_WORDS : ART_HFI_EMPTY,
                   ART_HFI_WANTS_ANSWER | ART_HFI_KEEP, display, d->request.packet);
    if (command == SET_MODE) art_panel_choose_mode(&out, s->panel, mode);
    enum ArtDisplayResult result = ART_DISPLAY_NOT_SENT;
    if (finish(d, &out)) {
        for (uint32_t i = 0; art_displays_poll(d) && !d->request.answered && i < WAIT_MS; ++i) wait_once(d);
        const bool answered = d->request.answered && d->link->state != ART_LINK_LOST;
        result = !answered ? ART_DISPLAY_UNKNOWN : d->request.accepted ? ART_DISPLAY_DONE : ART_DISPLAY_REFUSED;
    }
    // An answer that comes later belongs to nobody.
    d->request.message = d->request.packet = d->request.command = 0;
    return result;
}

static bool choose_layers(struct ArtDisplays *d)
{
    uint32_t left = d->layers, found = 0;
    for (uint32_t i = 0; i < ART_SCREENS; ++i)
        for (uint32_t j = 0; j < ART_SCREENS; ++j)
            if (d->screens[i].state && d->inherited[j].layers && d->inherited[j].id == d->screens[i].id)
                d->screens[i].inherited = d->inherited[j].layers;
    for (uint32_t i = 0; i < ART_SCREENS; ++i) {
        struct ArtScreen *const s = &d->screens[i];
        // A layer that still shows something on the other screen cannot move here.
        const uint32_t usable = left & ~d->screens[!i].inherited;
        if (!usable) s->state = ART_SCREEN_ABSENT;
        if (!s->state) continue;
        while (!(usable >> s->layer & 1)) ++s->layer;
        left &= ~(1u << s->layer);
        ++found;
    }
    return found;
}

enum ArtDisplayResult art_displays_open(struct ArtDisplays *d, struct ArtLink *link,
                                        const struct ArtDisplayOwner *owner)
{
    if (!d) return ART_DISPLAY_NOT_SENT;
    d->link = 0;
    if (!link || link->state != ART_LINK_AWAKE || !owner || !owner->vote || !owner->supply) return ART_DISPLAY_NOT_SENT;
    d->owner.context = owner->context;
    d->owner.vote = owner->vote;
    d->owner.supply = owner->supply;
    d->hardware = d->firmware = d->failures = d->damaged = d->errors = d->ids = d->layers = 0;
    d->request.message = d->request.packet = d->request.command = 0;
    for (uint32_t i = 0; i < ART_SCREENS; ++i) {
        struct ArtScreen *const s = &d->screens[i];
        s->state = ART_SCREEN_ABSENT;
        s->panel = 0;
        s->id = s->layer = s->inherited = s->mode = s->sent = s->started = s->finished = 0;
        s->dead = false;
        d->inherited[i].id = d->inherited[i].layers = 0;
    }
    d->link = link;
    enum ArtDisplayResult result = ask(d, 0, INIT, 0);
    if (result == ART_DISPLAY_DONE && !choose_layers(d)) result = ART_DISPLAY_REFUSED;
    if (result != ART_DISPLAY_DONE) d->link = 0;
    return result;
}

static struct ArtScreen *screen(struct ArtDisplays *d, uint32_t index)
{
    return d && d->link && index < ART_SCREENS ? &d->screens[index] : 0;
}

// The firmware takes messages quickly, so a buffer is free soon.
static bool begin_soon(struct ArtDisplays *d, struct ArtHfiOut *out, uint32_t display)
{
    for (uint32_t i = 0; !begin(d, out, ART_HFI_DISPLAY, display); ++i) {
        if (i == WAIT_MS || !art_displays_poll(d)) return false;
        wait_once(d);
    }
    return true;
}

static bool describe(struct ArtDisplays *d, struct ArtScreen *s, uint32_t index, const struct ArtPanelMemory *memory,
                     struct ArtPanelPlan *plan)
{
    struct ArtHfiOut out;
    // The firmware asks for supplies under the name of this packet from now on.
    if (!begin_soon(d, &out, s->id)) return false;
    art_hfi_packet(&out, SUPPLY_REGISTER, ART_HFI_EMPTY, ART_HFI_WANTS_ANSWER | ART_HFI_KEEP, s->id, next(&d->ids));
    if (!finish(d, &out) || !begin_soon(d, &out, s->id)) return false;
    const uint32_t ids = next(&d->ids);
    (void)next(&d->ids);
    art_panel_describe(&out, s->panel, index, memory, plan, ids);
    if (!finish(d, &out)) return false;
    for (uint32_t i = 0; i < s->panel->count; ++i) {
        if (!begin_soon(d, &out, s->id)) return false;
        art_panel_describe_mode(&out, s->panel, i, memory, plan, next(&d->ids));
        if (!finish(d, &out)) return false;
    }
    return true;
}

enum ArtDisplayResult art_display_describe(struct ArtDisplays *d, uint32_t index, const struct ArtPanel *panel,
                                           const struct ArtPanelMemory *memory)
{
    struct ArtScreen *const s = screen(d, index);
    struct ArtPanelPlan plan;
    if (!s || s->state != ART_SCREEN_KNOWN || !art_panel_plan(panel, memory, &plan)) return ART_DISPLAY_NOT_SENT;
    s->panel = panel;
    const bool sent = describe(d, s, index, memory, &plan);
    s->state = sent ? ART_SCREEN_OFF : ART_SCREEN_LOST;
    return sent ? ART_DISPLAY_DONE : ART_DISPLAY_UNKNOWN;
}

static enum ArtDisplayResult turn_off(struct ArtDisplays *d, struct ArtScreen *s)
{
    struct ArtHfiOut out;
    enum ArtDisplayResult result = ask(d, s, DISABLE, 0);
    if (result == ART_DISPLAY_NOT_SENT) return result;
    s->state = ART_SCREEN_LOST;
    if (result != ART_DISPLAY_DONE) return result;
    for (uint32_t i = 0; i < SETTLE_MS; ++i) wait_once(d);
    result = ask(d, s, AFTER_DISABLE, 0);
    if (result != ART_DISPLAY_DONE) return result;
    s->started = s->finished = s->sent;
    s->state = ART_SCREEN_OFF;
    // Nothing depends on these events any more, so this may fail.
    if (begin(d, &out, ART_HFI_DISPLAY, s->id)) {
        for (uint32_t i = 0; i < EVENTS; ++i) {
            art_hfi_packet(&out, DEREGISTER, ART_HFI_WORD, ART_HFI_KEEP, s->id, next(&d->ids));
            art_hfi_put(&out, events[i]);
        }
        (void)finish(d, &out);
    }
    return ART_DISPLAY_DONE;
}

static bool listen(struct ArtDisplays *d, const struct ArtScreen *s)
{
    struct ArtHfiOut out;
    if (!begin_soon(d, &out, s->id)) return false;
    for (uint32_t i = 0; i < EVENTS; ++i) {
        art_hfi_packet(&out, REGISTER, ART_HFI_WORD, ART_HFI_KEEP, s->id, next(&d->ids));
        art_hfi_put(&out, events[i]);
    }
    return finish(d, &out);
}

enum ArtDisplayResult art_display_on(struct ArtDisplays *d, uint32_t index, uint32_t mode)
{
    struct ArtScreen *const s = screen(d, index);
    if (!s || s->state != ART_SCREEN_OFF || mode >= s->panel->count) return ART_DISPLAY_NOT_SENT;
    enum ArtDisplayResult result = ask(d, s, SET_MODE, mode);
    if (result == ART_DISPLAY_UNKNOWN) s->state = ART_SCREEN_LOST;
    if (result != ART_DISPLAY_DONE) return result;
    s->mode = mode;
    s->dead = false;
    s->state = ART_SCREEN_LOST;
    result = ask(d, s, ENABLE, 0);
    if (result == ART_DISPLAY_DONE) result = ask(d, s, AFTER_ENABLE, 0);
    if (result == ART_DISPLAY_DONE && !listen(d, s)) result = ART_DISPLAY_NOT_SENT;
    if (result == ART_DISPLAY_DONE) s->state = ART_SCREEN_ON;
    else if (result != ART_DISPLAY_UNKNOWN && turn_off(d, s) != ART_DISPLAY_DONE) result = ART_DISPLAY_UNKNOWN;
    return result;
}

enum ArtDisplayResult art_display_off(struct ArtDisplays *d, uint32_t index)
{
    struct ArtScreen *const s = screen(d, index);
    if (!s || !s->panel || (s->state != ART_SCREEN_ON && s->state != ART_SCREEN_LOST)) return ART_DISPLAY_NOT_SENT;
    return turn_off(d, s);
}

static bool fits(const struct ArtPanel *panel, const struct ArtPicture *p)
{
    return p && p->address && p->address % 4 == 0 && p->stride % 4 == 0 && p->stride >= 4u*panel->width &&
           (p->format == ART_PICTURE_BGRX8888 || p->format == ART_PICTURE_BGRX1010102) &&
           (uint64_t)p->stride*panel->height <= UINT64_C(0x100000000) - p->address;
}

static void layer_property(struct ArtHfiOut *out, const struct ArtScreen *s, uint32_t property, uint32_t words)
{
    art_hfi_property(out, property, 1 + words);
    art_hfi_put(out, s->layer);
}

// What a layer needs with a first word, and zeros behind it
static void put_first(struct ArtHfiOut *out, const struct ArtScreen *s, uint32_t property, uint32_t words,
                      uint32_t first)
{
    layer_property(out, s, property, words);
    for (uint32_t i = 0; i < words; ++i) art_hfi_put(out, i ? 0 : first);
}

static void put_rectangle(struct ArtHfiOut *out, const struct ArtScreen *s, uint32_t property)
{
    layer_property(out, s, property, 4);
    art_hfi_put(out, 0);
    art_hfi_put(out, 0);
    art_hfi_put(out, s->panel->width);
    art_hfi_put(out, s->panel->height);
}

static void put_layer(struct ArtHfiOut *out, const struct ArtScreen *s, const struct ArtPicture *picture)
{
    enum { OPAQUE = 1, FULL = 0x3ff, UPRIGHT = 1 };
    put_rectangle(out, s, FROM);
    put_rectangle(out, s, TO);
    art_hfi_one(out, ATTACH, s->layer);
    put_first(out, s, ADDRESS, 12, picture->address);
    put_first(out, s, STRIDES, 4, picture->stride);
    put_first(out, s, FORMAT, 1, picture->format);
    put_first(out, s, ROTATION, 1, UPRIGHT);
    put_first(out, s, CACHE, 2, 0);
    put_first(out, s, ORDER, 1, 0);
    put_first(out, s, ALPHA, 1, FULL);
    put_first(out, s, BLEND, 1, OPAQUE);
    put_first(out, s, PROTECTION, 1, 0);
}

// The firmware adds up what all screens need and asks for it with votes.
static void put_needs(struct ArtHfiOut *out, const struct ArtPanel *p, uint32_t mode)
{
    const uint64_t pixels = (uint64_t)p->width*p->height, bytes = 4*pixels;
    const uint64_t peak = bytes*1000000 / p->transfer_us, average = bytes*p->modes[mode].hz;
    // Five percent more, as the public device trees of Qualcomm have it
    const uint64_t clock = pixels*1050000 / p->transfer_us / p->mixers;
    art_hfi_wide(out, DRAM_PEAK, peak);
    art_hfi_wide(out, DRAM_AVERAGE, average);
    art_hfi_wide(out, LLCC_PEAK, peak);
    art_hfi_wide(out, LLCC_AVERAGE, average);
    art_hfi_wide(out, CORE_PEAK, peak);
    art_hfi_wide(out, CORE_AVERAGE, average);
    art_hfi_wide(out, CORE_CLOCK, clock);
}

enum ArtDisplayResult art_display_show(struct ArtDisplays *d, uint32_t index, const struct ArtPicture *picture,
                                       uint32_t *frame)
{
    enum { COMMIT = 2 };
    struct ArtScreen *const s = screen(d, index);
    struct ArtHfiOut out;
    if (!s || s->state != ART_SCREEN_ON || !frame) return ART_DISPLAY_NOT_SENT;
    if (s->dead || !fits(s->panel, picture)) return ART_DISPLAY_REFUSED;
    uint32_t number = s->sent;
    if (number - s->finished >= UNFINISHED || !begin(d, &out, ART_HFI_DISPLAY, s->id)) return ART_DISPLAY_NOT_SENT;
    (void)next(&number);
    art_hfi_packet(&out, SET, ART_HFI_WORDS, ART_HFI_KEEP, s->id, next(&d->ids));
    art_hfi_list(&out);
    put_layer(&out, s, picture);
    put_needs(&out, s->panel, s->mode);
    if (s->inherited) {
        art_hfi_property(&out, REFRESH_BY_ITSELF, 2);
        art_hfi_put(&out, 0);
        art_hfi_put(&out, 0);
    }
    for (uint32_t i = 0; i < MAX_LAYERS; ++i)
        if (s->inherited >> i & 1 && i != s->layer) art_hfi_one(&out, DETACH, i);
    art_hfi_one(&out, FRAME_NUMBER, number);
    art_hfi_packet(&out, SHOW, ART_HFI_WORD, 0, 0, next(&d->ids));
    art_hfi_put(&out, COMMIT);
    if (!finish(d, &out)) return ART_DISPLAY_NOT_SENT;
    s->inherited = 0;
    *frame = s->sent = number;
    return ART_DISPLAY_DONE;
}

bool art_display_wait(struct ArtDisplays *d, uint32_t index, uint32_t frame, uint32_t milliseconds)
{
    const struct ArtScreen *const s = screen(d, index);
    for (uint32_t i = 0; s && art_displays_poll(d) && s->state == ART_SCREEN_ON; ++i) {
        if (not_before(s->finished, frame)) return true;
        if (s->dead || i == milliseconds) return false;
        wait_once(d);
    }
    return false;
}
