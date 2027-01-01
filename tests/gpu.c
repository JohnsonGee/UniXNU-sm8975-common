// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include <string.h>
#include "bridge.h"
#include "ArtGpu/Gpu.h"

enum { RING_WORDS = ART_GPU_RING_BYTES / 4, PAGE_WORDS = ART_GPU_PAGE / 4, WRITTEN = 0x807 * 4 };
static _Alignas(ART_GPU_PAGE) uint32_t ring[RING_WORDS + 1], shared[PAGE_WORDS + 1];
static uint32_t old_ring[RING_WORDS], old_shared[PAGE_WORDS];

// Memory lies behind the registers. The device sees what has changed just before
// it hears of new packets, and its own writes arrive with the next read.
enum { RING_COPY = 0x100000, SHARED_COPY = 0x200000, STORE = 0x300000, STORE_VALUE = STORE + 4 };

static void receive(void)
{
    uint32_t at;
    while ((at = read32(&cookie, STORE)) != UINT32_MAX) {
        require(at < PAGE_WORDS);
        shared[at] = old_shared[at] = read32(&cookie, STORE_VALUE);
    }
}

static void send(const uint32_t *now, uint32_t *old, unsigned words, uint32_t to)
{
    for (unsigned i = 0; i < words; ++i) {
        if (now[i] == old[i]) continue;
        write32(&cookie, to + 4 * i, now[i]);
        old[i] = now[i];
    }
}

static uint32_t read_and_receive(void *context, uint32_t offset)
{
    const uint32_t value = read32(context, offset);
    receive();
    return value;
}

static void send_and_write(void *context, uint32_t offset, uint32_t value)
{
    if (offset == WRITTEN) {
        send(shared, old_shared, PAGE_WORDS, SHARED_COPY);
        send(ring, old_ring, RING_WORDS, RING_COPY);
    }
    write32(context, offset, value);
}

static struct ArtIo memory_bridge(uint32_t polls)
{
    return (struct ArtIo){&cookie, read_and_receive, send_and_write, pause_once, polls};
}

static const struct ArtGpuLayout LAYOUT = {
    0x120000000, 0x120030000, {ring, 0x1fffff000}, {shared, 0x1ffff0000}
};

static void refuses_all(struct ArtGpu *gpu)
{
    const struct ArtGpuCommands commands = {0x1000, 1};
    struct ArtGpuReport report, zero;
    memset(&report, 0xa5, sizeof(report));
    memset(&zero, 0, sizeof(zero));
    require(!art_gpu_unlock(gpu) && !art_gpu_submit(gpu, &commands, 1) && !art_gpu_finished(gpu, 1));
    require(!art_gpu_healthy(gpu) && !art_gpu_idle(gpu) && art_gpu_stop(gpu));
    art_gpu_inspect(gpu, &report);
    require(!memcmp(&report, &zero, sizeof(zero)));
    art_gpu_inspect(gpu, 0);
}

static void arguments(void)
{
    static struct ArtGpu gpu;
    const struct ArtIo io = bridge(1);
    refuses_all(0);
    refuses_all(&gpu);
    require(!art_gpu_start(0, &io, &LAYOUT) && !art_gpu_start(&gpu, 0, &LAYOUT) && !art_gpu_start(&gpu, &io, 0));
    for (unsigned i = 0; i < 4; ++i) {
        const struct ArtIo bad = incomplete(i);
        require(!art_gpu_start(&gpu, &bad, &LAYOUT));
    }
    for (unsigned i = 0; i < 12; ++i) {
        struct ArtGpuLayout bad = LAYOUT;
        struct ArtGpuMemory *m = i < 8 ? &bad.ring : &bad.shared;
        if (i == 0) bad.sqe = 0;
        if (i == 1) bad.sqe += 0x800;
        if (i == 2) bad.aqe = 0;
        if (i == 3) bad.aqe += 4;
        if (i % 4 == 0 && i) m->cpu = 0;
        if (i % 4 == 1 && i > 3) m->cpu += 1;
        if (i % 4 == 2 && i > 3) m->address = 0;
        if (i % 4 == 3 && i > 3) m->address += 0x20;
        require(!art_gpu_start(&gpu, &io, &bad));
    }
    refuses_all(&gpu);

    uint8_t file[17];
    uint32_t to[5];
    for (unsigned i = 0; i < sizeof(file); ++i) file[i] = (uint8_t)(0x80 + i);
    memset(to, 0x5a, sizeof(to));
    require(!art_gpu_microcode(0, 16, to, 16) && !art_gpu_microcode(file, 16, 0, 16));
    require(!art_gpu_microcode(file, 0, to, 16) && !art_gpu_microcode(file, 4, to, 16));
    require(!art_gpu_microcode(file, 15, to, 16) && !art_gpu_microcode(file, 16, to, 11) && to[0] == 0x5a5a5a5a);
    // Any alignment of the file
    require(art_gpu_microcode(file + 1, 16, to, 12));
    require(to[0] == 0x88878685 && to[1] == 0x8c8b8a89 && to[2] == 0x908f8e8d && to[3] == 0x5a5a5a5a);
    // What is read back differs.
    require(!art_gpu_microcode((uint8_t *)to, 16, to, 16));
}

static uint32_t submit(struct ArtGpu *gpu)
{
    const unsigned count = number();
    struct ArtGpuCommands *list = malloc((count ? count : 1) * sizeof(*list));
    for (unsigned i = 0; i < count; ++i) {
        list[i].address = (uint64_t)number() << 32;
        list[i].address |= number();
        list[i].words = number();
    }
    receive();
    const uint32_t result = art_gpu_submit(gpu, list, count);
    free(list);
    return result;
}

int main(void)
{
    arguments();
    static struct ArtGpu gpu;
    memset(ring, 0xa5, sizeof(ring));
    memset(shared, 0xa5, sizeof(shared));
    char op;
    while (scanf(" %c", &op) == 1) {
        uint32_t result = 0;
        if (op == 's') {
            const struct ArtIo io = memory_bridge(number());
            result = art_gpu_start(&gpu, &io, &LAYOUT);
        } else if (op == 'u') {
            result = art_gpu_unlock(&gpu);
        } else if (op == 'q') {
            result = submit(&gpu);
        } else if (op == 'n') {
            // As if many commands had been submitted before
            const uint32_t value = number();
            receive();
            gpu.issued = shared[0x203] = old_shared[0x203] = value;
        } else if (op == '0') {
            result = art_gpu_submit(&gpu, 0, 1);
        } else if (op == 'f') {
            const uint32_t value = number();
            receive();
            result = art_gpu_finished(&gpu, value);
        } else if (op == 'h') {
            result = art_gpu_healthy(&gpu);
        } else if (op == 'i') {
            result = art_gpu_idle(&gpu);
        } else if (op == 'x') {
            result = art_gpu_stop(&gpu);
        } else if (op == 'r') {
            struct ArtGpuReport r;
            uint32_t words[sizeof(r) / 4];
            art_gpu_inspect(&gpu, &r);
            memcpy(words, &r, sizeof(r));
            putchar('=');
            for (unsigned i = 0; i < sizeof(r) / 4; ++i) printf(" %x", words[i]);
            putchar('\n');
            fflush(stdout);
            continue;
        } else if (op == 'd') {
            receive();
            putchar('=');
            for (unsigned i = 0; i < PAGE_WORDS; ++i) printf(" %x", shared[i]);
            putchar('\n');
            fflush(stdout);
            continue;
        } else {
            abort();
        }
        require(ring[RING_WORDS] == 0xa5a5a5a5 && shared[PAGE_WORDS] == 0xa5a5a5a5);
        printf("= %x %x %x\n", result, gpu.events, gpu.missing);
        fflush(stdout);
    }
    return 0;
}
