// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include "ArtLinks/Ufs.h"

// The host follows the PHY in the address map. A sleep is a write above both.
enum { HOST = 0x4000, SLEEP = 0x10000 };
static int host_cookie, sleep_cookie;

static uint32_t read_host(void *context, uint32_t offset)
{
    require(context == &host_cookie);
    return read32(&cookie, HOST + offset);
}

static void write_host(void *context, uint32_t offset, uint32_t value)
{
    require(context == &host_cookie);
    write32(&cookie, HOST + offset, value);
}

static void pause_host(void *context)
{
    require(context == &host_cookie);
    pause_once(&cookie);
}

static void sleep_us(void *context, uint32_t us)
{
    require(context == &sleep_cookie);
    write32(&cookie, SLEEP, us);
}

static uint32_t no_read(void *context, uint32_t offset)
{
    (void)context, (void)offset;
    abort();
}

static void no_write(void *context, uint32_t offset, uint32_t value)
{
    (void)context, (void)offset, (void)value;
    abort();
}

static void refuses(struct ArtUfs *ufs, struct ArtUfsLink *link)
{
    require(!art_ufs_adopt(ufs, 0x4000, link) && !art_ufs_save(ufs) && !art_ufs_phy_start(ufs) &&
            !art_ufs_link(ufs, 0x4000, link) && !art_ufs_gear(ufs, 1) && !art_ufs_stop(ufs) &&
            art_ufs_submit(ufs, 0, 1) == ART_UFS_REFUSED);
}

static void arguments(void)
{
    struct ArtUfsLink link;
    struct ArtUfs ufs = {0};
    struct ArtIo io = bridge(1);
    io.read32 = no_read;
    io.write32 = no_write;
    refuses(0, &link);
    refuses(&ufs, &link);
    require(!art_ufs_open(0, &io, &io, sleep_us, 0) && !art_ufs_open(&ufs, 0, &io, sleep_us, 0) &&
            !art_ufs_open(&ufs, &io, 0, sleep_us, 0) && !art_ufs_open(&ufs, &io, &io, 0, 0));
    for (unsigned i = 0; i < 4; ++i) {
        const struct ArtIo bad = incomplete(i);
        require(!art_ufs_open(&ufs, &bad, &io, sleep_us, 0) && !art_ufs_open(&ufs, &io, &bad, sleep_us, 0));
        refuses(&ufs, &link);
    }
    require(art_ufs_open(&ufs, &io, &io, sleep_us, 0) && !art_ufs_open(&ufs, &io, &io, sleep_us, 0));
    static const uint64_t lists[] = {0, 0x200, 0x4001, UINT64_C(1) << 32 | 0x3ff};
    for (unsigned i = 0; i < sizeof(lists) / sizeof(*lists); ++i) require(!art_ufs_adopt(&ufs, lists[i], &link));
    require(!art_ufs_adopt(&ufs, 0x4000, 0));
}

int main(void)
{
    arguments();
    static struct ArtUfs ufs, closed;
    char op;
    while (scanf(" %c", &op) == 1) {
        struct ArtUfsLink link = {1, 9, 9, 9};
        uint32_t result;
        if (op == 'o') {  // a new instance
            ufs = closed;
            const struct ArtIo phy = bridge(number());
            const struct ArtIo host = {&host_cookie, read_host, write_host, pause_host, number()};
            result = art_ufs_open(&ufs, &phy, &host, sleep_us, &sleep_cookie);
        } else if (op == 'a' || op == 'l') {
            const uint64_t high = number(), requests = high << 32 | number();
            result = op == 'a' ? art_ufs_adopt(&ufs, requests, &link) : art_ufs_link(&ufs, requests, &link);
        } else if (op == 's') {
            result = art_ufs_save(&ufs);
        } else if (op == 'p') {
            result = art_ufs_phy_start(&ufs);
        } else if (op == 'g') {
            result = art_ufs_gear(&ufs, number());
        } else if (op == 'd') {
            const uint32_t slot = number();
            result = art_ufs_submit(&ufs, slot, number());
        } else if (op == 'x') {
            result = art_ufs_stop(&ufs);
        } else {
            abort();
        }
        printf("= %x %x %x %x %x\n", result, link.version, link.lanes, link.gear, link.rate);
        fflush(stdout);
    }
    return 0;
}
