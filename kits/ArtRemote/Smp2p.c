// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtRemote/Smp2p.h"

// Each side writes only its own item. The word at 4 has the version in its
// lowest byte and the features above it.
enum {
    MAGIC = 0x504d5324, FEATURES = 4, HOSTS = 8, COUNTS = 0xc, FLAGS = 0x10, ENTRIES = 0x14,
    ENTRY_BYTES = 20, NAME_BYTES = 16, MAX_ENTRIES = 16, ITEM_BYTES = ENTRIES + MAX_ENTRIES*ENTRY_BYTES,
    ACKNOWLEDGE = 1,                // the only feature
    RESTARTED = 1, SEEN = 2         // flags that change with each restart
};
// Names as little endian words
#define WORD(a, b, c, d) ((uint32_t)(a) | (uint32_t)(b) << 8 | (uint32_t)(c) << 16 | (uint32_t)(d) << 24)
static const uint32_t ours[ART_OUR_ENTRIES][NAME_BYTES / 4] = {
    {WORD('m', 'a', 's', 't'), WORD('e', 'r', '-', 'k'), WORD('e', 'r', 'n', 'e'), WORD('l', 0, 0, 0)},
    {WORD('s', 'l', 'e', 'e'), WORD('p', 's', 't', 'a'), WORD('t', 'e', 0, 0), 0}
};
static const uint32_t theirs[NAME_BYTES / 4] = {
    WORD('s', 'l', 'a', 'v'), WORD('e', '-', 'k', 'e'), WORD('r', 'n', 'e', 'l'), 0
};

static uint32_t load(const struct ArtSmp2p *l, uint32_t offset)
{
    return art_get(&l->smem->memory, offset);
}

static void store(const struct ArtSmp2p *l, uint32_t offset, uint32_t value)
{
    art_put(&l->smem->memory, offset, value);
}

static bool find(struct ArtSmp2p *l)
{
    struct ArtSmemItem item;
    if (!l->theirs && art_smem_find(l->smem, l->host, l->item, &item) && item.bytes >= ITEM_BYTES)
        l->theirs = item.offset;
    return l->theirs && load(l, l->theirs) == MAGIC && load(l, l->theirs + HOSTS) == l->host;
}

bool art_smp2p_open(struct ArtSmp2p *l, const struct ArtSmem *smem, const struct ArtIo *ipcc,
                       const struct ArtSmp2pPeer *peer)
{
    struct ArtSmemItem item;
    if (!l) return false;
    l->smem = 0;
    if (!smem || !peer || !art_io_bind(&l->ipcc, ipcc) ||
        !art_smem_claim(smem, peer->host, peer->ours, ITEM_BYTES, &item)) return false;
    l->smem = smem;
    l->signal = peer->signal;
    l->host = peer->host;
    l->item = peer->theirs;
    l->ours = item.offset;
    l->theirs = l->entry = l->levels = 0;
    l->agreed = l->acknowledges = l->restart = false;
    // The word with the version comes last because it makes the rest valid.
    store(l, l->ours + FEATURES, 0);
    for (uint32_t at = HOSTS; at < ITEM_BYTES; at += 4) store(l, l->ours + at, 0);
    store(l, l->ours, MAGIC);
    store(l, l->ours + HOSTS, l->host << 16);
    store(l, l->ours + COUNTS, ART_OUR_ENTRIES << 16 | MAX_ENTRIES);
    for (uint32_t i = 0; i < ART_OUR_ENTRIES; ++i)
        for (uint32_t word = 0; word < NAME_BYTES / 4; ++word)
            store(l, l->ours + ENTRIES + ENTRY_BYTES*i + 4*word, ours[i][word]);
    // One that already runs decides about the version.
    l->version = find(l) ? load(l, l->theirs + FEATURES) & 0xff : 0;
    if (!l->version) l->version = 1;
    store(l, l->ours + FEATURES, ACKNOWLEDGE << 8 | l->version);
    art_ipcc_send(&l->ipcc, l->signal);
    return true;
}

bool art_smp2p_set(const struct ArtSmp2p *l, uint32_t entry, uint32_t mask, uint32_t value)
{
    if (!l || !l->smem || entry >= ART_OUR_ENTRIES) return false;
    const uint32_t at = l->ours + ENTRIES + ENTRY_BYTES*entry + NAME_BYTES, old = load(l, at);
    const uint32_t new = (old & ~mask) | (value & mask);
    if (new == old) return true;
    store(l, at, new);
    art_ipcc_send(&l->ipcc, l->signal);
    return true;
}

static bool agree(struct ArtSmp2p *l)
{
    if (l->agreed) return true;
    const uint32_t word = load(l, l->theirs + FEATURES);
    if ((word & 0xff) != l->version) return false;
    l->acknowledges = word >> 8 & ACKNOWLEDGE;
    store(l, l->ours + FEATURES, (word >> 8 & ACKNOWLEDGE) << 8 | l->version);
    return l->agreed = true;
}

static bool find_entry(struct ArtSmp2p *l)
{
    const uint32_t count = load(l, l->theirs + COUNTS) >> 16;
    for (uint32_t i = 0; !l->entry && i < count && i < MAX_ENTRIES; ++i) {
        const uint32_t at = l->theirs + ENTRIES + ENTRY_BYTES*i;
        uint32_t word = 0;
        while (word < NAME_BYTES / 4 && load(l, at + 4*word) == theirs[word]) ++word;
        if (word == NAME_BYTES / 4) l->entry = at + NAME_BYTES;
    }
    return l->entry;
}

uint32_t art_smp2p_poll(struct ArtSmp2p *l)
{
    if (!l || !l->smem || !find(l) || !agree(l)) return 0;
    const bool restart = load(l, l->theirs + FLAGS) & RESTARTED;
    const bool restarted = l->acknowledges && restart != l->restart;
    // Version 1 clears its bits itself.
    if (restarted && l->version > 1) l->levels = 0;
    const uint32_t old = l->levels;
    if (find_entry(l)) l->levels = load(l, l->entry);
    if (restarted) {
        l->restart = restart;
        store(l, l->ours + FLAGS, restart ? SEEN : 0);
        art_ipcc_send(&l->ipcc, l->signal);
    }
    return l->levels & ~old;
}
