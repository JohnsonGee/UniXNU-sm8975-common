// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include "line.h"
#include "ArtLinks/Pcie.h"

// Where the simulated device sees each block. A sleep is a write to its own address.
static uint32_t bases[3] = {0x1c00000, 0x1c06000, 0x40000000};
enum { SLEEP = 0x1000 };

static uint32_t read_block(void *context, uint32_t offset)
{
    return read32(&cookie, *(uint32_t *)context + offset);
}

static void write_block(void *context, uint32_t offset, uint32_t value)
{
    write32(&cookie, *(uint32_t *)context + offset, value);
}

static void pause_block(void *context)
{
    require((uint32_t *)context >= bases && (uint32_t *)context < bases + 3);
    pause_once(&cookie);
}

static void sleep_us(void *context, uint32_t us)
{
    require(context == bases);
    write32(&cookie, SLEEP, us);
}

static struct ArtPcieAccess access(uint32_t polls)
{
    return (struct ArtPcieAccess){{&bases[0], read_block, write_block, pause_block, polls},
                                     {&bases[1], read_block, write_block, pause_block, polls},
                                     {&bases[2], read_block, write_block, pause_block, polls}, bases, sleep_us};
}

static void arguments(void)
{
    struct ArtPcie pcie = {0};
    const struct ArtPcieAccess good = access(1);
    struct ArtPcieLink link;
    const struct ArtPcieStream stream = {0, 0};
    uint32_t value;
    require(!art_pcie_open(0, &good) && !art_pcie_open(&pcie, 0));
    require(!art_pcie_prepare(0) && !art_pcie_phy_load(0) && !art_pcie_phy_start(0) && !art_pcie_port(0) &&
            !art_pcie_train(0, 3, &link) && !art_pcie_route(0, &stream, 1) && !art_pcie_link(0, &link) &&
            !art_pcie_window(0, 0x40300000, 0x100000) && !art_pcie_dma(0, true) &&
            !art_pcie_msi_open(0, 0x1000, 1) && !art_pcie_msi_take(0, &value) && !art_pcie_turn_off(0) &&
            !art_pcie_stop(0) &&
            art_pcie_read(0, 0x100, 0, &value) == ART_PCIE_CLOSED &&
            art_pcie_write(0, 0x100, 0, 0) == ART_PCIE_CLOSED);
    for (unsigned i = 0; i < 13; ++i) {
        struct ArtPcieAccess bad = access(1);
        struct ArtIo *const io[3] = {&bad.parf, &bad.phy, &bad.port};
        if (i < 12) *io[i / 4] = incomplete(i % 4);
        else bad.sleep_us = 0;
        // An instance that is open closes.
        require(art_pcie_open(&pcie, &good) && !art_pcie_open(&pcie, &bad));
        require(!art_pcie_prepare(&pcie) && !art_pcie_stop(&pcie));
    }
}

int main(void)
{
    arguments();
    // The second one is a copy to which a test can return.
    struct ArtPcie pcie = {0}, kept = {0};
    struct ArtSource sources[2];
    art_pcie_msi_source(&sources[0], &pcie);
    art_pcie_event_source(&sources[1], &pcie);
    char op;
    while (scanf(" %c", &op) == 1) {
        if (op == 'J') {
            line_command(sources);
            continue;
        }
        uint32_t result, more[3] = {0};
        unsigned count = 0;
        if (op == 'o') {
            const struct ArtPcieAccess all = access(number());
            result = art_pcie_open(&pcie, &all);
        } else if (op == 'O') {
            result = art_pcie_open(&pcie, &pcie.on);   // the access that it already has
        } else if (op == 'K') {
            kept = pcie;
            result = 1;
        } else if (op == 'B') {
            pcie = kept;
            result = 1;
        } else if (op == 'p') {
            result = art_pcie_prepare(&pcie);
        } else if (op == 'l') {
            result = art_pcie_phy_load(&pcie);
        } else if (op == 's') {
            result = art_pcie_phy_start(&pcie);
        } else if (op == 'b') {
            result = art_pcie_port(&pcie);
        } else if (op == 't' || op == 'i') {
            struct ArtPcieLink link = {0xee, 0xee, 0xee};
            const uint32_t speed = op == 't' ? number() : 0, wanted = op == 't' ? number() : 1;
            result = op == 't' ? art_pcie_train(&pcie, (uint8_t)speed, wanted ? &link : 0)
                               : art_pcie_link(&pcie, &link);
            more[0] = link.speed;
            more[1] = link.lanes;
            more[2] = link.state;
            count = 3;
        } else if (op == 'r') {
            // A block of the exact size exposes any access outside it.
            const uint32_t n = number(), given = number();
            struct ArtPcieStream *streams = given ? malloc(given * sizeof(*streams)) : 0;
            for (uint32_t i = 0; i < given; ++i) {
                streams[i].device = (uint16_t)number();
                streams[i].stream = (uint8_t)number();
            }
            result = art_pcie_route(&pcie, streams, n);
            free(streams);
        } else if (op == 'R') {
            const uint32_t device = number(), at = number(), wanted = number();
            more[0] = 0x5ca1ab1e;
            result = art_pcie_read(&pcie, (uint16_t)device, at, wanted ? more : 0);
            count = 1;
        } else if (op == 'W') {
            const uint32_t device = number(), at = number();
            result = art_pcie_write(&pcie, (uint16_t)device, at, number());
        } else if (op == 'w') {
            const uint32_t address = number();
            result = art_pcie_window(&pcie, address, number());
        } else if (op == 'd') {
            result = art_pcie_dma(&pcie, number());
        } else if (op == 'm') {
            const uint64_t high = number(), low = number();
            result = art_pcie_msi_open(&pcie, high << 32 | low, number());
        } else if (op == 'k') {
            more[0] = 0x5ca1ab1e;
            result = art_pcie_msi_take(&pcie, number() ? more : 0);
            count = 1;
        } else if (op == 'x') {
            result = art_pcie_turn_off(&pcie);
        } else {
            require(op == 'q');
            result = art_pcie_stop(&pcie);
        }
        printf("= %x", result);
        for (unsigned i = 0; i < count; ++i) printf(" %x", more[i]);
        putchar('\n');
        fflush(stdout);
    }
    return 0;
}
