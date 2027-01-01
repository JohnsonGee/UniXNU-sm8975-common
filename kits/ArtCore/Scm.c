// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtCore/Scm.h"

// Function identifiers of the SMC calling convention, with 64-bit arguments and
// owned by the SoC vendor. Bits 15:8 are the service.
enum {
    OWNER = 0x02000000, CALL = 0x40000000 | OWNER,
    INIT_IMAGE = 0x201, MEM_SETUP = 0x202, AUTH_AND_RESET = 0x205, SHUTDOWN = 0x206, SUPPORTED = 0x207,
    AVAILABLE = 0x601, GPU_APERTURE = 0xc1b, GPU_REGISTERS = 0x2801,
    WOKEN = 0x2401, RESUME = 0x2402, EVENT = 0x2403
};
// x1 counts the arguments, which follow from x2, and has two bits for each of
// them from bit 4 up. Zero is a value and 2 a buffer that both sides write.
enum { SECOND_IS_BUFFER = 2 << 6 };
// Answers in x0. Zero is success and other values are errors.
enum { INTERRUPTED = 1, SLEEP = 2, WAKE = 3, UNSUPPORTED = -4, BUSY = -12 };
enum { BUSY_RETRIES = 21, BUSY_MS = 30, SLEEP_MS = 5000, TURNS = 64, PAGE = 0x1000 };

// An interrupt for the kernel makes a call return early. It goes on from the
// session in x6 when the same arguments are sent again. There is no limit, since
// every return serves an interrupt and the call cannot be given up.
static void enter(struct ArtScm *s, uint32_t function, uint32_t kinds, uint64_t a, uint64_t b, uint64_t c,
                  uint64_t d)
{
    uint64_t *const x = s->x;
    x[0] = CALL | function;
    x[6] = 0;
    do {
        x[1] = kinds;
        x[2] = a;
        x[3] = b;
        x[4] = c;
        x[5] = d;
        x[7] = 0;
        s->monitor.call(s->monitor.context, x);
    } while (x[0] == INTERRUPTED);
}

static void rest(const struct ArtScm *s, unsigned ms)
{
    while (ms--) s->monitor.pause(s->monitor.context);
}

// A call that waits for something in the secure world returns and names a queue.
// An interrupt can announce the end of the wait. This asks without it.
static bool woken(struct ArtScm *s, uint64_t queue)
{
    for (unsigned waited = 0;; ++waited) {
        enter(s, EVENT, 0, 0, 0, 0, 0);
        // One or all calls of the queue
        if (!s->x[0] && s->x[1] == queue && (s->x[2] == 1 || s->x[2] == 2)) return true;
        if (waited == SLEEP_MS) return false;
        rest(s, 1);
    }
}

static bool call(struct ArtScm *s, uint32_t function, uint32_t kinds, uint64_t a, uint64_t b, uint64_t c,
                 uint64_t d)
{
    if (!s || !s->open) return false;
    for (unsigned tries = 0;; ++tries) {
        enter(s, function, kinds, a, b, c, d);
        for (unsigned turns = 0; s->x[0] == SLEEP || s->x[0] == WAKE; ++turns) {
            const uint64_t state = s->x[0], queue = s->x[1], number = s->x[2];
            if (turns == TURNS || (state == SLEEP && !woken(s, queue))) {
                s->x[0] = state;
                s->x[1] = queue;
                return s->open = false;
            }
            // A wake is meant for another sleeping call, and there is none.
            enter(s, state == SLEEP ? RESUME : WOKEN, 1, number, 0, 0, 0);
        }
        if ((int32_t)s->x[0] != BUSY || tries == BUSY_RETRIES) return !s->x[0];
        rest(s, BUSY_MS);
    }
}

bool art_scm_open(struct ArtScm *s, const struct ArtMonitor *monitor)
{
    if (!s) return false;
    s->open = false;
    s->x[0] = s->x[1] = 0;
    if (!monitor || !monitor->call || !monitor->pause) return false;
    s->monitor.context = monitor->context;
    s->monitor.call = monitor->call;
    s->monitor.pause = monitor->pause;
    s->open = true;
    return s->open = call(s, AVAILABLE, 1, OWNER | AVAILABLE, 0, 0, 0) && s->x[1] == 1;
}

// These report an error of their own in x1.
static bool pas(struct ArtScm *s, uint32_t function, uint32_t kinds, uint32_t processor, uint64_t a, uint64_t b)
{
    return call(s, function, kinds, processor, a, b, 0) && !s->x[1];
}

bool art_pas_supported(struct ArtScm *s, uint32_t processor)
{
    return call(s, AVAILABLE, 1, OWNER | SUPPORTED, 0, 0, 0) && s->x[1] &&
           call(s, SUPPORTED, 1, processor, 0, 0, 0) && s->x[1];
}

bool art_pas_init_image(struct ArtScm *s, uint32_t processor, uint64_t metadata)
{
    return metadata && !(metadata % PAGE) && pas(s, INIT_IMAGE, 2 | SECOND_IS_BUFFER, processor, metadata, 0);
}

bool art_pas_mem_setup(struct ArtScm *s, uint32_t processor, uint64_t address, uint64_t bytes)
{
    return address && !(address % PAGE) && bytes && bytes <= UINT64_MAX - address &&
           pas(s, MEM_SETUP, 3, processor, address, bytes);
}

bool art_pas_auth_and_reset(struct ArtScm *s, uint32_t processor)
{
    return pas(s, AUTH_AND_RESET, 1, processor, 0, 0);
}

bool art_pas_shutdown(struct ArtScm *s, uint32_t processor)
{
    return pas(s, SHUTDOWN, 1, processor, 0, 0);
}

enum ArtScmResult art_scm_gpu_registers(struct ArtScm *s, uint32_t request)
{
    if (!s || !s->open) return ART_SCM_FAILED;
    if (call(s, GPU_REGISTERS, 1, request, 0, 0, 0)) return ART_SCM_DONE;
    return (int32_t)s->x[0] == UNSUPPORTED ? ART_SCM_UNSUPPORTED : ART_SCM_FAILED;
}

static bool aperture(struct ArtScm *s, uint32_t context)
{
    return call(s, GPU_APERTURE, 4, 0xffff0000 | context, UINT32_MAX, UINT32_MAX, UINT32_MAX);
}

bool art_scm_gpu_aperture(struct ArtScm *s, uint32_t context)
{
    if (!s || !s->open || context > UINT8_MAX) return false;
    return aperture(s, context) || ((int32_t)s->x[0] == BUSY && aperture(s, context));
}
