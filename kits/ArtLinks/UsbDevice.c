// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtLinks/UsbDevice.h"

// Registers of the controller
enum {
    FIFO = 0xc300, EVENT_LOW = 0xc400, EVENT_HIGH = 0xc404, EVENT_SIZE = 0xc408, EVENT_COUNT = 0xc40c,
    PARAMS0 = 0xc140, PARAMS3 = 0xc14c, PARAMS6 = 0xc158,
    CONFIG = 0xc700, CONTROL = 0xc704, REPORTS = 0xc708, STATUS = 0xc70c, ENABLED = 0xc720, COMMANDS = 0xc800,
    COUNT = 0xfffc,
    SPEED = 7, ADDRESS = 0x7f << 3, SLEEPS = 1 << 22,                  // configuration
    KEEP_CONNECTED = 1 << 19, SLEEP_LINKS = 0xf << 9, LINK_REQUEST = 0xf << 5, TEST_MODE = 0xf << 1,   // control
    LINK_DETECT = 5 << 5, HALTED = 1 << 22,
    FULL = 1, HIGH = 0, SUPER = 4,                                     // speeds
    OLDEST = 0x250a                                                    // earlier releases need workarounds
};
static const uint32_t MASKED = 1u << 31, RUN = 1u << 31, LANES = 3u << 30;

// Commands of an endpoint
enum {
    CONFIGURE = 1, RESOURCE = 2, STALL = 4, CLEAR_STALL = 5, BEGIN = 6, UPDATE = 7, END = 8, NEW_CONFIG = 9,
    REPORT = 1 << 8, ACTIVE_COMMAND = 1 << 10, PARAMETER = 16,
    PACKET = 3, FIFO_NUMBER = 17, BURST = 22,                          // first parameter
    ON_COMPLETE = 1 << 8, ON_PROGRESS = 1 << 9, ON_NOT_READY = 1 << 10, INTERVAL = 16, NUMBER = 25,   // second
    LONGEST_INTERVAL = 13
};
static const uint32_t MODIFY = 2u << 30;

// What the controller reports. The first bit tells events of the device from those of an endpoint.
enum {
    DISCONNECT = 0, RESET = 1, CONNECTED = 2, WAKEUP = 4, SUSPEND = 6, OVERFLOW = 11,
    COMPLETE = 1, PROGRESS = 2, NOT_READY = 3, COMMAND_DONE = 7,
    BUS_ERROR = 1, WANTS_DATA = 1, WANTS_STATUS = 2, LINK_SUSPENDED = 3
};
enum { DEVICE_EVENTS = 1 << DISCONNECT | 1 << RESET | 1 << CONNECTED | 1 << WAKEUP | 1 << SUSPEND | 1 << OVERFLOW };

// A transfer block has the address in two words, the bytes that are left and the flags.
enum {
    BLOCK = 16, LEFT = 0xffffff, RESULT = 28, HOST_GAVE_UP = 2,
    OWNED = 1 << 0, LAST = 1 << 1, CHAINED = 1 << 2, GO_ON = 1 << 3, SHORT_TOO = 1 << 10, TELL = 1 << 11,
    NORMAL = 1 << 4, SETUP = 2 << 4, STATUS2 = 3 << 4, STATUS3 = 4 << 4, DATA = 5 << 4, LINK = 8 << 4
};

// The shared memory. Each endpoint has a page of 256 bytes for its blocks, the last one links to
// the first. One of the others always stays empty, so that the controller never meets a block that
// it already has. Control transfers use the two pages before them.
enum {
    EVENTS = 0, EVENT_BYTES = 0x1000, BLOCKS = 0x1000, BLOCKS_BYTES = 0x100, PACKET_BYTES = 0x40, SPARE = 0x3000
};

enum { CONTROL_OUT, CONTROL_IN, FIRST_PIPE };   // the two halves of endpoint 0, then the others
enum { BULK = 2, INTERRUPT = 3, MOST_PACKET = 1024, CONTROL_PACKET = 512, CONTROL_PACKET_USB2 = 64, SET_ADDRESS = 5 };
enum { SETTLE_MS = 20, HALT_MS = 200 };

enum State { OFF, RUNS, BROKEN, STOPS, STOPPED };
// ENDING: the controller was told to end the transfer. DRAINS: it has, and the requests go back.
enum Pipe { CLOSED, IDLE, ACTIVE, ENDING, DRAINS };
// Of a control transfer. WAITS: for the host. TURN: of the owner, with the request. ARRIVED: again,
// with the data. AGREED: the status stage may come. GIVEN_UP: by the host. CUT: its data must end first.
enum Stage { WAITS, TURN, MOVES, ARRIVED, AGREED, ENDS, GIVEN_UP, CUT };

static const struct ArtIo *core(const struct ArtUsbDevice *d) { return &d->usb->io[ART_USB_CORE]; }

static bool usable(const struct ArtUsbDevice *d) { return d && d->state == RUNS && art_usb_claimed(d->usb); }

static void fail(struct ArtUsbDevice *d)
{
    if (d->state == RUNS) d->state = BROKEN;
}

static uint32_t blocks(unsigned pipe) { return BLOCKS + BLOCKS_BYTES * pipe; }

// Commands

static uint32_t command_at(unsigned pipe) { return COMMANDS + 0x10 * pipe; }

static bool idle_command(const struct ArtUsbDevice *d, unsigned pipe)
{
    return art_reaches(core(d), command_at(pipe) + 12, ACTIVE_COMMAND, 0);
}

static void send(const struct ArtUsbDevice *d, unsigned pipe, uint32_t command, uint32_t first, uint32_t second)
{
    const uint32_t at = command_at(pipe);
    art_put(core(d), at, 0);
    art_put(core(d), at + 4, second);
    art_put(core(d), at + 8, first);
    art_put(core(d), at + 12, command | ACTIVE_COMMAND);
}

// Run a command to its end. The result is its register, or all ones after a failure.
static uint32_t run(struct ArtUsbDevice *d, unsigned pipe, uint32_t command, uint32_t first, uint32_t second)
{
    if (idle_command(d, pipe)) {
        send(d, pipe, command, first, second);
        if (idle_command(d, pipe)) {
            const uint32_t result = art_get(core(d), command_at(pipe) + 12);
            if (result != UINT32_MAX && !(result >> 12 & 15)) return result;
        }
    }
    fail(d);
    return UINT32_MAX;
}

static bool order(struct ArtUsbDevice *d, unsigned pipe, uint32_t command, uint32_t first, uint32_t second)
{
    return run(d, pipe, command, first, second) != UINT32_MAX;
}

static bool begin(struct ArtUsbDevice *d, unsigned pipe, uint32_t at)
{
    const uint64_t address = d->address + at;
    const uint32_t result = run(d, pipe, BEGIN, (uint32_t)(address >> 32), (uint32_t)address);
    if (result == UINT32_MAX) return false;
    d->pipes[pipe].resource = result >> PARAMETER & 0x7f;
    d->pipes[pipe].state = ACTIVE;
    return true;
}

// Let the controller have what is queued, unless the bus sleeps or the endpoint is halted.
static void begin_queue(struct ArtUsbDevice *d, unsigned pipe)
{
    const struct ArtUsbPipe *p = &d->pipes[pipe];
    if (p->state == IDLE && p->count && !d->suspended && !p->halted) begin(d, pipe, blocks(pipe) + BLOCK * p->first);
}

// The controller reports the end of this command, and a late setup packet can hold it up. So
// nobody waits for it here.
static void end(struct ArtUsbDevice *d, unsigned pipe)
{
    struct ArtUsbPipe *p = &d->pipes[pipe];
    if (!idle_command(d, pipe)) {
        fail(d);
        return;
    }
    send(d, pipe, END | REPORT | (uint32_t)p->resource << PARAMETER, 0, 0);
    p->state = ENDING;
    p->leaving = p->over = false;
}

// Blocks

// The flags make a block valid, so they come last.
static void fill(const struct ArtUsbDevice *d, uint32_t at, uint64_t address, uint32_t bytes, uint32_t flags)
{
    art_put(&d->memory, at, (uint32_t)address);
    art_put(&d->memory, at + 4, (uint32_t)(address >> 32));
    art_put(&d->memory, at + 8, bytes);
    art_put(&d->memory, at + 12, flags | OWNED);
}

static bool owned(const struct ArtUsbDevice *d, uint32_t at) { return art_get(&d->memory, at + 12) & OWNED; }

// How much of a request has moved. A block that the controller still had moved nothing.
static uint32_t moved(const struct ArtUsbDevice *d, uint32_t at, uint32_t bytes)
{
    const uint32_t left = art_get(&d->memory, at + 8) & LEFT;
    return owned(d, at) || left > bytes ? 0 : bytes - left;
}

static void clear_blocks(struct ArtUsbDevice *d, unsigned pipe)
{
    const uint32_t at = blocks(pipe);
    for (unsigned i = 0; i < ART_USB_SLOTS; ++i) art_put(&d->memory, at + BLOCK * i + 12, 0);
    fill(d, at + BLOCK * ART_USB_SLOTS, d->address + at, 0, LINK);
    d->pipes[pipe].first = d->pipes[pipe].count = 0;
    d->pipes[pipe].ready = d->pipes[pipe].damaged = false;
}

// Control transfers

// While the host waits for data or the status, an unread setup packet could hold up the end of
// other transfers. So they end before or after that.
static void send_ends(struct ArtUsbDevice *d)
{
    if (d->stage != WAITS && d->stage != TURN && d->stage != ARRIVED) return;
    for (unsigned i = FIRST_PIPE; i < ART_USB_PIPES; ++i)
        if (d->pipes[i].leaving && d->pipes[i].state == ACTIVE) end(d, i);
}

static void listen(struct ArtUsbDevice *d)
{
    const uint32_t at = blocks(CONTROL_OUT);
    d->stage = WAITS;
    d->asks = d->ready = false;
    fill(d, at, d->address + at + PACKET_BYTES, sizeof(d->setup), SETUP | LAST | TELL | SHORT_TOO);
    if (begin(d, CONTROL_OUT, at)) send_ends(d);
}

// The stall ends by itself with the next request.
static void refuse(struct ArtUsbDevice *d)
{
    if (order(d, CONTROL_OUT, STALL, 0, 0)) listen(d);
}

// End a control transfer that the host has left. The next one does not need the pipe that sends,
// so it can begin at once. That also lets the controller go on if a setup packet is in its way.
static void cut(struct ArtUsbDevice *d)
{
    const unsigned pipe = d->pipes[CONTROL_IN].state == ACTIVE ? CONTROL_IN : CONTROL_OUT;
    d->ready = false;
    if (d->stage == WAITS || d->stage == CUT) return;
    if (d->pipes[pipe].state == ACTIVE) end(d, pipe);
    if (pipe == CONTROL_OUT && d->pipes[pipe].state == ENDING) d->stage = CUT;
    else refuse(d);
}

static void give_back(struct ArtUsbDevice *d, enum ArtUsbEventKind kind)
{
    d->moved = moved(d, blocks(d->carrier), d->asked);
    d->back = (uint8_t)kind;
    d->lent = false;
}

static void finish_status(struct ArtUsbDevice *d)
{
    const unsigned pipe = d->three && d->in ? CONTROL_OUT : CONTROL_IN;
    d->stage = ENDS;
    fill(d, blocks(pipe), d->address + blocks(CONTROL_OUT) + PACKET_BYTES, 0,
         (d->three ? STATUS3 : STATUS2) | LAST | TELL | SHORT_TOO);
    begin(d, pipe, blocks(pipe));
}

static void agree(struct ArtUsbDevice *d)
{
    d->stage = AGREED;
    if (d->asks) finish_status(d);
}

static void read_setup(struct ArtUsbDevice *d)
{
    const uint32_t at = blocks(CONTROL_OUT) + PACKET_BYTES;
    for (unsigned i = 0; i < sizeof(d->setup); ++i)
        d->setup[i] = (uint8_t)(art_get(&d->memory, at + (i & ~3u)) >> 8 * (i & 3));
    d->three = d->setup[6] | d->setup[7];
    d->in = d->three && d->setup[0] & 0x80;
    d->asks = false;
    d->ready = true;
    d->stage = TURN;
    send_ends(d);
}

static void finish_data(struct ArtUsbDevice *d)
{
    const bool left = art_get(&d->memory, blocks(d->carrier) + 8) >> RESULT == HOST_GAVE_UP;
    give_back(d, ART_USB_DONE);
    d->asks = false;
    if (left || (d->in && d->moved < d->asked)) {
        d->back = ART_USB_CANCELLED;
        if (left) d->stage = GIVEN_UP;
        else refuse(d);
    } else {
        d->stage = d->in ? AGREED : ARRIVED;
        send_ends(d);
    }
}

static void control_event(struct ArtUsbDevice *d, unsigned pipe, unsigned kind, unsigned status)
{
    struct ArtUsbPipe *p = &d->pipes[pipe];
    if (kind == COMPLETE && p->state == ACTIVE) {
        p->state = IDLE;
        if (d->stage == WAITS) read_setup(d);
        else if (d->stage == MOVES) finish_data(d);
        else if (d->stage == ENDS) listen(d);
    } else if (kind == COMPLETE && p->state == ENDING) {
        p->over = true;   // it was faster than the command, which has nothing to end then
    } else if (kind == COMMAND_DONE && p->state == ENDING) {
        if (status && !p->over) {
            fail(d);
            return;
        }
        p->state = IDLE;
        if (d->lent && d->carrier == pipe) give_back(d, ART_USB_CANCELLED);
        if (d->stage == CUT) refuse(d);
    } else if (kind == NOT_READY && (status & 3) == WANTS_DATA) {
        if ((d->stage == TURN || d->stage == MOVES) && pipe != (d->in ? CONTROL_IN : CONTROL_OUT)) cut(d);
    } else if (kind == NOT_READY && (status & 3) == WANTS_STATUS) {
        if ((d->stage == TURN && !d->three) || d->stage == ARRIVED) d->asks = true;
        else if (d->stage == AGREED) finish_status(d);
        else if (d->stage == GIVEN_UP) refuse(d);
    }
}

// The bus

static bool set_address(struct ArtUsbDevice *d, unsigned address)
{
    const bool ok = art_change(core(d), CONFIG, ADDRESS, address << 3);
    if (!ok) fail(d);
    return ok;
}

// The host starts over or has gone. Nothing of before may move on.
static void leave(struct ArtUsbDevice *d, enum ArtUsbEventKind why)
{
    d->closing = (uint8_t)why;
    d->attached = d->suspended = d->told = false;
    d->speed = ART_USB_NO_SPEED;
    for (unsigned i = FIRST_PIPE; i < ART_USB_PIPES; ++i) {
        struct ArtUsbPipe *p = &d->pipes[i];
        if (p->state == ACTIVE) p->leaving = true;
        if (p->state == IDLE) p->state = DRAINS;
    }
    cut(d);
    send_ends(d);
}

static bool configure_control(struct ArtUsbDevice *d, uint32_t packet, uint32_t action)
{
    for (uint32_t i = 0; i < FIRST_PIPE; ++i)
        if (!order(d, i, CONFIGURE, packet << PACKET | action, ON_COMPLETE | ON_NOT_READY | i << NUMBER)) return false;
    d->pipes[CONTROL_OUT].packet = d->pipes[CONTROL_IN].packet = (uint16_t)packet;
    return true;
}

static void attach(struct ArtUsbDevice *d)
{
    const uint32_t status = art_get(core(d), STATUS), speed = status & SPEED;
    d->speed = speed == SUPER ? ART_USB_SUPER_SPEED : speed == HIGH ? ART_USB_HIGH_SPEED : ART_USB_FULL_SPEED;
    if (status == UINT32_MAX || (speed != SUPER && speed != HIGH && speed != FULL)) fail(d);
    else d->attached = configure_control(d, speed == SUPER ? CONTROL_PACKET : CONTROL_PACKET_USB2, MODIFY);
}

// The bits for the link are a request, so they must not be written back.
static bool control(const struct ArtUsbDevice *d, uint32_t clear, uint32_t set)
{
    const uint32_t now = art_get(core(d), CONTROL);
    if (now != UINT32_MAX) art_put(core(d), CONTROL, (now & ~(clear | LINK_REQUEST)) | set);
    return now != UINT32_MAX;
}

// A host sleeps only after it has given up its control transfer.
static void resume(struct ArtUsbDevice *d)
{
    if (!d->suspended) return;
    d->suspended = false;
    cut(d);
    for (unsigned i = FIRST_PIPE; i < ART_USB_PIPES; ++i) begin_queue(d, i);
}

static void device_event(struct ArtUsbDevice *d, unsigned kind, unsigned info)
{
    if (kind == DISCONNECT) {
        leave(d, ART_USB_DETACHED);
        if (!control(d, 0, LINK_DETECT)) fail(d);
    } else if (kind == RESET) {
        leave(d, ART_USB_BUS_RESET);
        set_address(d, 0);
    } else if (kind == CONNECTED) {
        attach(d);
    } else if (kind == SUSPEND) {
        d->suspended = d->speed && (info & 15) == LINK_SUSPENDED;
    } else if (kind == WAKEUP) {
        resume(d);
    } else if (kind == OVERFLOW) {
        fail(d);   // some reports are lost
    }
}

static void pipe_event(struct ArtUsbDevice *d, unsigned pipe, unsigned kind, unsigned status)
{
    struct ArtUsbPipe *p = &d->pipes[pipe];
    if (kind == PROGRESS && (p->state == ACTIVE || p->state == ENDING)) {
        p->ready = true;
        p->damaged |= status & BUS_ERROR;
    }
    if (kind == COMMAND_DONE && p->state == ENDING) {
        if (status) fail(d);   // the controller may still have the buffers
        else p->state = DRAINS;
    }
}

// Handle one report of the controller. False means that there is none or that it is broken.
static bool step(struct ArtUsbDevice *d)
{
    const uint32_t count = art_get(core(d), EVENT_COUNT);
    if (count == UINT32_MAX || (count & COUNT) > EVENT_BYTES) {
        fail(d);
        return false;
    }
    if (!(count & COUNT)) return false;
    const uint32_t event = art_get(&d->memory, EVENTS + d->position);
    // No report is zero. Without this one that is counted twice would look like an old one.
    art_put(&d->memory, EVENTS + d->position, 0);
    if (!event) {
        fail(d);
        return false;
    }
    d->position = (d->position + 4) % EVENT_BYTES;
    art_put(core(d), EVENT_COUNT, 4);
    const unsigned pipe = event >> 1 & 31, kind = event >> 6 & 15, status = event >> 12 & 15;
    if (event & 1) {
        if (!(event >> 1 & 0x7f)) device_event(d, event >> 8 & 15, event >> 16);
    } else if (kind == COMMAND_DONE && (event >> 24 & 15) != END) {
        return true;
    } else if (pipe < FIRST_PIPE) {
        control_event(d, pipe, kind, status);
    } else {
        pipe_event(d, pipe, kind, status);
    }
    return true;
}

// Reports to the owner

static uint8_t address_of(unsigned pipe) { return (uint8_t)(pipe >> 1 | (pipe & 1) << 7); }

// Hand back the oldest request of a pipe, or tell that the pipe has ended.
static bool report_pipe(struct ArtUsbDevice *d, unsigned pipe, struct ArtUsbEvent *e)
{
    struct ArtUsbPipe *p = &d->pipes[pipe];
    if (p->state != DRAINS && !p->ready) return false;
    e->endpoint = address_of(pipe);
    if (p->count) {
        const unsigned i = p->first;
        const uint32_t at = blocks(pipe) + BLOCK * i;
        const bool kept = owned(d, at);
        if (kept && p->state != DRAINS) {
            p->ready = false;
            return false;
        }
        const uint32_t bytes = p->bytes[i], word = art_get(&d->memory, at + 8), left = word & LEFT;
        e->bytes = moved(d, at, bytes);
        e->tag = p->tags[i];
        // Only a host that sends may leave something, and nobody can tell why after an end.
        const bool cut_off = left > bytes || (left && (pipe & 1 || p->state == DRAINS));
        e->kind = kept || p->damaged || word >> RESULT || cut_off ? ART_USB_CANCELLED : ART_USB_DONE;
        p->damaged = false;
        p->first = (uint8_t)((i + 1) % ART_USB_SLOTS);
        --p->count;
        return true;
    }
    p->ready = false;
    if (p->state != DRAINS) return false;
    if (d->closing || d->state == STOPPED) {
        p->state = CLOSED;
        return false;
    }
    clear_blocks(d, pipe);
    p->state = IDLE;
    e->kind = ART_USB_ENDED;
    return true;
}

// After a reset of the bus. The controller keeps a stall until it is told otherwise.
static bool report_closing(struct ArtUsbDevice *d, struct ArtUsbEvent *e)
{
    for (unsigned i = FIRST_PIPE; i < ART_USB_PIPES; ++i)
        if (d->pipes[i].state != CLOSED) return false;
    for (unsigned i = FIRST_PIPE; i < ART_USB_PIPES; ++i) {
        if (d->pipes[i].halted && !order(d, i, CLEAR_STALL, 0, 0)) return false;
        d->pipes[i].halted = false;
    }
    if (!art_change(core(d), ENABLED, UINT32_MAX, 1 << CONTROL_OUT | 1 << CONTROL_IN)) {
        fail(d);
        return false;
    }
    e->kind = (enum ArtUsbEventKind)d->closing;
    d->closing = ART_USB_NOTHING;
    return true;
}

static bool report_setup(struct ArtUsbDevice *d, struct ArtUsbEvent *e)
{
    const uint8_t *s = d->setup;
    d->ready = false;
    if (!s[0] && s[1] == SET_ADDRESS) {
        if (s[2] > 127 || s[3] | s[4] | s[5] | s[6] | s[7]) refuse(d);
        else if (set_address(d, s[2])) agree(d);
        return false;
    }
    for (unsigned i = 0; i < sizeof(d->setup); ++i) e->setup[i] = s[i];
    e->kind = ART_USB_SETUP;
    return true;
}

static bool report(struct ArtUsbDevice *d, struct ArtUsbEvent *e)
{
    if (d->back) {
        e->kind = (enum ArtUsbEventKind)d->back;
        e->endpoint = d->carrier == CONTROL_IN ? 0x80 : 0;
        e->bytes = d->moved;
        d->back = ART_USB_NOTHING;
        return true;
    }
    for (unsigned i = FIRST_PIPE; i < ART_USB_PIPES; ++i)
        if (report_pipe(d, i, e)) return true;
    if (d->state != RUNS) return false;
    if (d->closing) return report_closing(d, e);
    if (d->attached) {
        d->attached = false;
        e->kind = ART_USB_ATTACHED;
        e->speed = (enum ArtUsbSpeed)d->speed;
        return true;
    }
    if (d->told != d->suspended) {
        d->told = d->suspended;
        e->kind = d->told ? ART_USB_SUSPENDED : ART_USB_RESUMED;
        return true;
    }
    // The answer may need the pipe that sends.
    return d->ready && !d->suspended && d->pipes[CONTROL_IN].state != ENDING && report_setup(d, e);
}

enum ArtUsbEventKind art_usb_device_take(struct ArtUsbDevice *d, struct ArtUsbEvent *e)
{
    if (!d || !e) return ART_USB_NOTHING;
    *e = (struct ArtUsbEvent){.kind = ART_USB_NOTHING};
    if (d->state == OFF) return ART_USB_NOTHING;
    if (d->state == RUNS && !art_usb_claimed(d->usb)) fail(d);
    for (unsigned i = 0; i <= EVENT_BYTES / 4 && (d->state == RUNS || d->state == STOPPED); ++i) {
        if (report(d, e)) return e->kind;
        if (d->state == STOPPED) d->state = OFF;
        else if (d->state == RUNS && !step(d)) break;
    }
    e->endpoint = 0;
    if (d->state != RUNS && d->state != OFF) e->kind = ART_USB_BROKEN;
    return e->kind;
}

// Start and stop

static bool identify(struct ArtUsbDevice *d)
{
    const struct ArtUsb *u = d->usb;
    const uint32_t bus = art_get(core(d), PARAMS0), pipes = art_get(core(d), PARAMS3), wide = art_get(core(d), PARAMS6);
    if (bus == UINT32_MAX || pipes == UINT32_MAX || wide == UINT32_MAX) return false;
    d->width = (uint16_t)((bus >> 8 & 0xff) / 8 + (u->core == 0x3332 ? (wide >> 8 & 3) * 32 : 0));
    d->ins = pipes >> 18 & 31;
    d->outs = (uint8_t)((pipes >> 12 & 63) - d->ins);
    return d->width && d->ins && d->outs && d->outs <= ART_USB_PIPES / 2 && d->ins <= ART_USB_PIPES / 2 &&
           (u->core != 0x5533 || (u->version & 0xffff) >= OLDEST);
}

static bool prepare(struct ArtUsbDevice *d)
{
    const struct ArtIo *io = core(d);
    const uint32_t lanes = d->usb->core == 0x3332 ? LANES : 0;
    if (!art_set(io, EVENT_LOW, (uint32_t)d->address) || !art_set(io, EVENT_HIGH, (uint32_t)(d->address >> 32)) ||
        !art_set(io, EVENT_SIZE, EVENT_BYTES | MASKED)) return false;
    const uint32_t stale = art_get(io, EVENT_COUNT);
    if (stale == UINT32_MAX) return false;
    art_put(io, EVENT_COUNT, stale & COUNT);
    return art_change(io, CONFIG, SPEED | ADDRESS | SLEEPS | lanes, d->usb->super_speed ? SUPER : HIGH) &&
           order(d, CONTROL_OUT, NEW_CONFIG, 0, 0) && configure_control(d, CONTROL_PACKET, 0) &&
           order(d, CONTROL_OUT, RESOURCE, 1, 0) && order(d, CONTROL_IN, RESOURCE, 1, 0) &&
           art_set(io, ENABLED, 1 << CONTROL_OUT | 1 << CONTROL_IN);
}

bool art_usb_device_start(struct ArtUsbDevice *d, struct ArtUsb *usb, const struct ArtIo *memory, uint64_t address)
{
    if (!d || d->state != OFF || !memory || address % EVENT_BYTES || address > UINT64_MAX - ART_USB_DEVICE_MEMORY ||
        !art_io_bind(&d->memory, memory) || !art_usb_claim(usb)) return false;
    d->usb = usb;
    d->address = address;
    d->position = d->resources = 0;
    d->closing = d->back = ART_USB_NOTHING;
    d->speed = ART_USB_NO_SPEED;
    d->lent = d->attached = d->suspended = d->told = d->ready = false;
    for (unsigned i = 0; i < EVENT_BYTES; i += 4) art_put(&d->memory, EVENTS + i, 0);
    for (unsigned i = 0; i < ART_USB_PIPES; ++i) {
        d->pipes[i].state = i < FIRST_PIPE ? IDLE : CLOSED;
        d->pipes[i].leaving = d->pipes[i].halted = d->pipes[i].ready = false;
    }
    d->state = RUNS;
    if (identify(d) && prepare(d)) listen(d);
    else fail(d);
    if (d->state == RUNS && (!art_set(core(d), REPORTS, DEVICE_EVENTS) ||
                             !control(d, KEEP_CONNECTED | SLEEP_LINKS | TEST_MODE, RUN) ||
                             !art_reaches(core(d), STATUS, HALTED, 0))) fail(d);
    return d->state == RUNS;
}

bool art_usb_device_interrupt(struct ArtUsbDevice *d, bool on)
{
    return usable(d) && art_change(core(d), EVENT_SIZE, MASKED, on ? 0 : MASKED);
}

static void sleep_ms(const struct ArtUsbDevice *d) { d->usb->sleep_us(core(d)->context, 1000); }

static bool settled(const struct ArtUsbDevice *d)
{
    for (unsigned i = 0; i < ART_USB_PIPES; ++i)
        if (d->pipes[i].state == ENDING || (i >= FIRST_PIPE && d->pipes[i].state == ACTIVE)) return false;
    return true;
}

// The controller asks for the end of all transfers first. It halts without that as well, so this
// does not have to succeed.
static void settle(struct ArtUsbDevice *d)
{
    leave(d, ART_USB_NOTHING);
    for (unsigned ms = 0; ms < SETTLE_MS && d->state == RUNS; ++ms) {
        for (unsigned i = 0; i <= EVENT_BYTES / 4 && step(d); ++i) {}
        if (settled(d)) return;
        sleep_ms(d);
    }
}

static void free_all(struct ArtUsbDevice *d)
{
    d->closing = ART_USB_NOTHING;
    d->attached = d->ready = false;
    d->suspended = d->told = false;
    if (d->lent) give_back(d, ART_USB_CANCELLED);
    for (unsigned i = FIRST_PIPE; i < ART_USB_PIPES; ++i)
        if (d->pipes[i].state != CLOSED) d->pipes[i].state = DRAINS;
    d->state = STOPPED;
}

bool art_usb_device_release(struct ArtUsbDevice *d)
{
    if (!d || (d->state != OFF && d->state != STOPPED && art_usb_claimed(d->usb))) return false;
    if (d->state != OFF && d->state != STOPPED) free_all(d);
    return true;
}

bool art_usb_device_stop(struct ArtUsbDevice *d)
{
    if (!d) return false;
    if (d->state == OFF || d->state == STOPPED || !art_usb_claimed(d->usb)) return art_usb_device_release(d);
    const struct ArtIo *io = core(d);
    if (d->state == RUNS) settle(d);
    d->state = STOPS;
    if (!control(d, RUN, 0)) return false;
    // The controller halts only after it has got rid of its reports.
    for (unsigned ms = 0;; ++ms) {
        const uint32_t count = art_get(io, EVENT_COUNT), status = art_get(io, STATUS);
        if (count == UINT32_MAX || status == UINT32_MAX) return false;
        if (count & COUNT) art_put(io, EVENT_COUNT, count & COUNT);
        else if (status & HALTED) break;
        if (ms == HALT_MS) return false;
        sleep_ms(d);
    }
    if (!art_set(io, REPORTS, 0) || !art_set(io, EVENT_SIZE, MASKED)) return false;
    free_all(d);
    return true;
}

// Endpoints

static unsigned pipe_of(uint8_t address) { return (unsigned)(address & 15) << 1 | address >> 7; }

// The pipe behind an address, or NULL for endpoint 0 and while nothing can be done.
static struct ArtUsbPipe *find(struct ArtUsbDevice *d, uint8_t address)
{
    const unsigned pipe = pipe_of(address);
    return usable(d) && !(address & 0x70) && pipe >= FIRST_PIPE ? &d->pipes[pipe] : 0;
}

static bool fits(const struct ArtUsbDevice *d, const struct ArtUsbEndpoint *e)
{
    const unsigned number = e->address & 15;
    if ((e->type != BULK && e->type != INTERRUPT) || !e->packet || e->packet > MOST_PACKET || !e->burst ||
        e->burst > (d->speed == ART_USB_SUPER_SPEED ? 16 : 1)) return false;
    if (!(e->address & 0x80)) return number < d->outs;
    if (number >= d->ins) return false;
    const uint32_t fifo = art_get(core(d), FIFO + 4 * number);
    return fifo != UINT32_MAX && (fifo & 0x7fff) * d->width >= e->packet;
}

static bool configure(struct ArtUsbDevice *d, unsigned pipe, const struct ArtUsbEndpoint *e)
{
    bool first = true;
    for (unsigned i = FIRST_PIPE; i < ART_USB_PIPES; ++i) first &= d->pipes[i].state == CLOSED;
    if (first) {   // the others can have their resources again
        if (!order(d, CONTROL_OUT, NEW_CONFIG | FIRST_PIPE << PARAMETER, 0, 0)) return false;
        d->resources = 0;
    }
    const uint32_t wait = !e->interval ? 0 : e->interval > LONGEST_INTERVAL ? LONGEST_INTERVAL : e->interval - 1u;
    const uint32_t fifo = pipe & 1 ? pipe >> 1 : 0;
    if (!order(d, pipe, CONFIGURE, (uint32_t)e->type << 1 | (uint32_t)e->packet << PACKET | fifo << FIFO_NUMBER |
                                   (e->burst - 1u) << BURST,
               ON_PROGRESS | wait << INTERVAL | pipe << NUMBER)) return false;
    if (!(d->resources & 1u << pipe) && !order(d, pipe, RESOURCE, 1, 0)) return false;
    d->resources |= 1u << pipe;
    return true;
}

bool art_usb_endpoint_open(struct ArtUsbDevice *d, const struct ArtUsbEndpoint *e)
{
    struct ArtUsbPipe *p = e ? find(d, e->address) : 0;
    if (!p || p->state != CLOSED || d->closing || !d->speed || !fits(d, e)) return false;
    const unsigned pipe = pipe_of(e->address);
    clear_blocks(d, pipe);
    if (!configure(d, pipe, e)) return false;
    if (!art_change(core(d), ENABLED, 1u << pipe, 1u << pipe)) {
        fail(d);
        return false;
    }
    p->packet = e->packet;
    p->leaving = p->halted = false;
    p->state = IDLE;
    return true;
}

bool art_usb_endpoint_close(struct ArtUsbDevice *d, uint8_t address)
{
    struct ArtUsbPipe *p = find(d, address);
    if (!p || p->state != IDLE || p->count || (p->halted && !art_usb_halt(d, address, false))) return false;
    if (!art_change(core(d), ENABLED, 1u << pipe_of(address), 0)) {
        fail(d);
        return false;
    }
    p->state = CLOSED;
    return true;
}

enum ArtUsbQueued art_usb_submit(struct ArtUsbDevice *d, uint8_t address, uint64_t buffer, uint32_t bytes,
                                    uint32_t tag)
{
    struct ArtUsbPipe *p = find(d, address);
    const bool in = address & 0x80;
    if (!p || (p->state != IDLE && p->state != ACTIVE) || p->leaving || bytes > LEFT || buffer > UINT64_MAX - bytes ||
        (!in && (!bytes || bytes % p->packet))) return ART_USB_REFUSED;
    if (p->count == ART_USB_QUEUE) return ART_USB_FULL;
    const unsigned pipe = pipe_of(address), i = (p->first + p->count) % ART_USB_SLOTS;
    const uint32_t at = blocks(pipe) + BLOCK * i;
    fill(d, at, buffer, bytes, NORMAL | TELL | (in ? 0 : GO_ON));
    p->bytes[i] = bytes;
    p->tags[i] = tag;
    ++p->count;
    // A failure here leaves the block to the controller, so the request comes back when that has stopped.
    if (p->state == IDLE) begin_queue(d, pipe);
    else art_put(core(d), command_at(pipe) + 12, UPDATE | (uint32_t)p->resource << PARAMETER);
    return ART_USB_QUEUED;
}

bool art_usb_cancel(struct ArtUsbDevice *d, uint8_t address)
{
    struct ArtUsbPipe *p = find(d, address);
    if (!p || p->state == CLOSED || d->closing) return false;
    if (p->state == IDLE) p->state = DRAINS;
    if (p->state == ACTIVE) {
        p->leaving = true;
        send_ends(d);
    }
    return true;
}

bool art_usb_halt(struct ArtUsbDevice *d, uint8_t address, bool on)
{
    struct ArtUsbPipe *p = find(d, address);
    const unsigned pipe = pipe_of(address);
    if (!p || p->state != IDLE || (on && p->count) || !order(d, pipe, on ? STALL : CLEAR_STALL, 0, 0)) return false;
    p->halted = on;
    begin_queue(d, pipe);
    return true;
}

// Answers of the owner

static bool may_answer(const struct ArtUsbDevice *d, enum Stage stage)
{
    return usable(d) && d->stage == stage && !d->ready && !d->back && !d->closing && !d->suspended;
}

static bool move_data(struct ArtUsbDevice *d, uint64_t buffer, uint32_t bytes)
{
    const unsigned pipe = d->in ? CONTROL_IN : CONTROL_OUT;
    const uint32_t at = blocks(pipe), packet = d->pipes[pipe].packet, over = bytes % packet;
    const uint32_t asked = d->setup[6] | (uint32_t)d->setup[7] << 8;
    // The controller takes whole packets only. The host takes a full last packet for the end only
    // if it got all that it asked for.
    const bool pad = !d->in && over, more = d->in && bytes && !over && bytes < asked;
    d->stage = MOVES;
    d->lent = true;
    d->asked = bytes;
    d->carrier = (uint8_t)pipe;
    if (pad || more)
        fill(d, at + BLOCK, d->address + SPARE, pad ? packet - over : 0, DATA | LAST | TELL | SHORT_TOO);
    fill(d, at, buffer, bytes, DATA | SHORT_TOO | (pad || more ? CHAINED : LAST | TELL));
    begin(d, pipe, at);
    return true;   // a failure shows as an event
}

bool art_usb_control_send(struct ArtUsbDevice *d, uint64_t buffer, uint32_t bytes)
{
    return may_answer(d, TURN) && d->in && bytes <= (d->setup[6] | (uint32_t)d->setup[7] << 8) &&
           buffer <= UINT64_MAX - bytes && move_data(d, buffer, bytes);
}

bool art_usb_control_receive(struct ArtUsbDevice *d, uint64_t buffer, uint32_t bytes)
{
    return may_answer(d, TURN) && d->three && !d->in && bytes == (d->setup[6] | (uint32_t)d->setup[7] << 8) &&
           buffer <= UINT64_MAX - bytes && move_data(d, buffer, bytes);
}

bool art_usb_control_accept(struct ArtUsbDevice *d)
{
    if (!may_answer(d, ARRIVED) && !(may_answer(d, TURN) && !d->three)) return false;
    agree(d);
    return d->state == RUNS;
}

bool art_usb_control_refuse(struct ArtUsbDevice *d)
{
    if (!may_answer(d, ARRIVED) && !may_answer(d, TURN)) return false;
    refuse(d);
    return d->state == RUNS;
}
