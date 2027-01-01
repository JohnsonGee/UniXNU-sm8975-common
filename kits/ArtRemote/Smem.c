// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtRemote/Smem.h"

// Layout version 12. The header is at the start and the table of partitions in
// the last page. Each pair of processors has a partition of its own.
enum {
    VERSION = 0x5c, VERSION_PARTITIONS = 12, READY = 0xc0, RESERVED = 0xcc,
    TABLE_BYTES = 0x1000, TABLE_MAGIC = 0x434f5424, TABLE_VERSION = 4, TABLE_COUNT = 8,
    ENTRIES = 0x20, ENTRY_BYTES = 0x30, ENTRY_SIZE = 4, ENTRY_HOSTS = 0xc, ENTRY_LINE = 0x10,
    INFO_MAGIC = 0x49494953, INFO_ITEMS = 0x10, INFO_BYTES = 0x14, DEFAULT_ITEMS = 512,
    HOSTS = 30
};
// A partition has items from its start up and others from its end down. The
// latter are in cacheable memory of the remote processor.
enum {
    PARTITION_MAGIC = 0x54525024, PARTITION_HOSTS = 4, PARTITION_SIZE = 8, FREE = 0xc, FREE_TOP = 0x10,
    PARTITION_BYTES = 0x20,
    CANARY = 0xa5a5, ITEM_SIZE = 4, ITEM_PADDING = 8, ITEM_RESERVED = 0xc, ITEM_BYTES = 0x10,
    FIRST_ITEM = 8   // lower ones are fixed
};
// Lock 3 holds the number of its owner, which is one more than that of the host.
enum { LOCK = 0x3000, US = 1 };

struct Partition {
    uint32_t at, size, free, top, line;
};

static uint32_t load(const struct ArtSmem *s, uint32_t offset)
{
    return art_get(&s->memory, offset);
}

static void store(const struct ArtSmem *s, uint32_t offset, uint32_t value)
{
    art_put(&s->memory, offset, value);
}

static bool check(const struct ArtSmem *s, uint32_t entry, struct Partition *p)
{
    p->at = load(s, entry);
    p->size = load(s, entry + ENTRY_SIZE);
    p->line = load(s, entry + ENTRY_LINE);
    if (p->at % 8 || p->at > s->table || p->size < PARTITION_BYTES || p->size > s->table - p->at ||
        load(s, p->at) != PARTITION_MAGIC || load(s, p->at + PARTITION_HOSTS) != load(s, entry + ENTRY_HOSTS) ||
        load(s, p->at + PARTITION_SIZE) != p->size) return false;
    p->free = load(s, p->at + FREE);
    p->top = load(s, p->at + FREE_TOP);
    return p->free >= PARTITION_BYTES && p->free % 8 == 0 && p->free <= p->top && p->top <= p->size;
}

// The partition for us and this host, or else the one that all processors share.
// We are host zero.
static bool find_partition(const struct ArtSmem *s, uint32_t host, struct Partition *p)
{
    uint32_t own = 0, shared = 0;
    if (!host || (host >= HOSTS && host != ART_HOST_ANY)) return false;
    for (uint32_t i = 0; i < s->partitions; ++i) {
        const uint32_t entry = s->table + ENTRIES + ENTRY_BYTES*i;
        if (!load(s, entry) || !load(s, entry + ENTRY_SIZE)) continue;
        const uint32_t hosts = load(s, entry + ENTRY_HOSTS);
        uint32_t *const found = hosts == host || hosts == host << 16 ? &own :
                                hosts == ART_HOST_ANY * 0x10001u ? &shared : 0;
        if (!found) continue;
        if (*found) return false;
        *found = entry;
    }
    return own ? check(s, own, p) : shared && check(s, shared, p);
}

enum Search { FOUND, MISSING, DAMAGED };

static enum Search describe(uint32_t size, uint32_t padding, uint32_t offset, struct ArtSmemItem *found)
{
    if (size <= padding) return DAMAGED;
    found->offset = offset;
    found->bytes = size - padding;
    return FOUND;
}

static enum Search search(const struct ArtSmem *s, const struct Partition *p, uint32_t item,
                          struct ArtSmemItem *found)
{
    for (uint32_t at = PARTITION_BYTES; at < p->free;) {
        const uint32_t name = load(s, p->at + at), size = load(s, p->at + at + ITEM_SIZE);
        const uint32_t padding = load(s, p->at + at + ITEM_PADDING), skip = ITEM_BYTES + (padding >> 16);
        if ((name & UINT16_MAX) != CANARY || size % 8 || skip % 8 || skip > p->free - at ||
            size > p->free - at - skip) return DAMAGED;
        if (name >> 16 == item) return describe(size, padding & UINT16_MAX, p->at + at + skip, found);
        at += skip + size;
    }
    if (p->top == p->size) return MISSING;
    // From the end down each item has its header above its data, in a line of its own.
    if (!p->line || p->line % 8 || p->line > TABLE_BYTES) return DAMAGED;
    const uint32_t header = (ITEM_BYTES + p->line - 1) / p->line * p->line;
    for (uint32_t end = p->size; end > p->top;) {
        if (header > end - p->top) return DAMAGED;
        end -= header;
        const uint32_t name = load(s, p->at + end), size = load(s, p->at + end + ITEM_SIZE);
        if ((name & UINT16_MAX) != CANARY || size % 8 || size > end - p->top) return DAMAGED;
        end -= size;
        if (name >> 16 == item)
            return describe(size, load(s, p->at + end + size + ITEM_PADDING) & UINT16_MAX, p->at + end, found);
    }
    return MISSING;
}

static bool closed(const struct ArtSmem *s, uint32_t item)
{
    return !s || !s->table || item < FIRST_ITEM || item >= s->items;
}

bool art_smem_find(const struct ArtSmem *s, uint32_t host, uint32_t item, struct ArtSmemItem *found)
{
    struct Partition p;
    return !closed(s, item) && found && find_partition(s, host, &p) && search(s, &p, item, found) == FOUND;
}

// A write is ignored while somebody else holds the lock.
static bool lock(const struct ArtSmem *s)
{
    for (uint32_t i = 0;; ++i) {
        art_put(&s->locks, LOCK, US);
        if (art_get(&s->locks, LOCK) == US) return true;
        if (i == s->locks.polls) return false;
        s->locks.pause(s->locks.context);
    }
}

static bool unlock(const struct ArtSmem *s, uint32_t owner)
{
    if (art_get(&s->locks, LOCK) != owner) return true;
    art_put(&s->locks, LOCK, 0);
    return art_get(&s->locks, LOCK) != owner;
}

static void add(const struct ArtSmem *s, uint32_t host, uint32_t item, uint32_t bytes)
{
    struct Partition p;
    struct ArtSmemItem found;
    const uint32_t size = (bytes + 7) / 8 * 8;
    if (!find_partition(s, host, &p) || search(s, &p, item, &found) != MISSING ||
        ITEM_BYTES + size > p.top - p.free) return;
    const uint32_t at = p.at + p.free;
    store(s, at + ITEM_SIZE, size);
    store(s, at + ITEM_PADDING, size - bytes);
    store(s, at + ITEM_RESERVED, 0);
    store(s, at, item << 16 | CANARY);
    // Only this makes it visible.
    store(s, p.at + FREE, p.free + ITEM_BYTES + size);
}

bool art_smem_claim(const struct ArtSmem *s, uint32_t host, uint32_t item, uint32_t bytes,
                       struct ArtSmemItem *found)
{
    if (closed(s, item) || !found || !bytes || bytes > s->table) return false;
    if (!art_smem_find(s, host, item, found)) {
        if (!lock(s)) return false;
        add(s, host, item, bytes);
        if (!unlock(s, US) || !art_smem_find(s, host, item, found)) return false;
    }
    return found->bytes == bytes;
}

bool art_smem_unlock_for(const struct ArtSmem *s, uint32_t host)
{
    return s && s->table && host && host < HOSTS && unlock(s, host + US);
}

bool art_smem_open(struct ArtSmem *s, const struct ArtIo *memory, uint32_t bytes,
                      const struct ArtIo *locks)
{
    if (!s) return false;
    s->table = 0;
    if (!art_io_bind(&s->memory, memory) || !art_io_bind(&s->locks, locks) || bytes < 2*TABLE_BYTES ||
        bytes % TABLE_BYTES) return false;
    const uint32_t table = bytes - TABLE_BYTES;
    if (load(s, READY) != 1 || load(s, RESERVED) || load(s, VERSION) >> 16 != VERSION_PARTITIONS ||
        load(s, table) != TABLE_MAGIC || load(s, table + TABLE_VERSION) != 1) return false;
    s->partitions = load(s, table + TABLE_COUNT);
    if (s->partitions > (TABLE_BYTES - ENTRIES - INFO_BYTES) / ENTRY_BYTES) return false;
    const uint32_t info = table + ENTRIES + ENTRY_BYTES*s->partitions;
    s->items = load(s, info) == INFO_MAGIC ? load(s, info + INFO_ITEMS) & UINT16_MAX : DEFAULT_ITEMS;
    s->table = table;
    return true;
}
