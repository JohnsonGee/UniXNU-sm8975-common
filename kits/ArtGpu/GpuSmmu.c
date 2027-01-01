// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtGpu/GpuSmmu.h"

enum {
    CONTROL = 0x0, LAYOUT = 0x20, BANKS = 0x24, WIDTHS = 0x28, FAULTS = 0x48, DROP_GUESTS = 0x68, DROP_HOST = 0x6c,
    SYNC = 0x70, SYNCING = 0x74, MATCH = 0x800, ROUTE = 0xc00, BANK_CONTROL = 0x0, BANK_FAULTS = 0x58,
    MATCHING = 1 << 27, LONG_STREAMS = 1 << 8, LONG_GUESTS = 1 << 15, KEPT = 0x7f3f03c0, ROUTE_FAULT = 2 << 16,
    // Report faults, let unknown streams fault, keep the TLB entries of guests private
    REPORTING = 0x1c36, LONG_STREAMS_ON = 1 << 3, NOT_SHARED = 3 << 22,
    TRANSLATING = 0x407, TRANSLATES = 0x406, WINDOW = 0x40000
};
static const uint32_t MATCH_VALID = 1u << 31, LONG_GUESTS_ON = 1u << 31;

bool art_gpu_smmu_reset(const struct ArtIo *from)
{
    struct ArtIo io;
    if (!art_io_bind(&io, from)) return false;
    const uint32_t layout = art_get(&io, LAYOUT), size = art_get(&io, BANKS), widths = art_get(&io, WIDTHS);
    if (layout == UINT32_MAX || size == UINT32_MAX || widths == UINT32_MAX) return false;
    const uint32_t groups = layout & 0xff, banks = size & 0xff, page = size >> 31 ? 0x10000 : 0x1000;
    const uint32_t first = page << ((size >> 28 & 7) + 1);   // the banks fill the upper half
    if (!(layout & MATCHING) || !groups || !banks || first > WINDOW / 2 || banks > first / page) return false;

    art_put(&io, FAULTS, art_get(&io, FAULTS));
    for (uint32_t i = 0; i < groups; ++i) {
        art_put(&io, ROUTE + 4 * i, ROUTE_FAULT);
        art_put(&io, MATCH + 4 * i, 0);
    }
    for (uint32_t i = 0; i < banks; ++i) {
        art_put(&io, first + i * page + BANK_CONTROL, 0);
        art_put(&io, first + i * page + BANK_FAULTS, 0x1fe);
    }
    art_put(&io, DROP_HOST, UINT32_MAX);
    art_put(&io, DROP_GUESTS, UINT32_MAX);
    art_put(&io, SYNC, UINT32_MAX);
    if (!art_reaches(&io, SYNCING, 1, 0)) return false;
    art_put(&io, CONTROL, (art_get(&io, CONTROL) & KEPT) | REPORTING | NOT_SHARED |
                             (layout & LONG_STREAMS ? LONG_STREAMS_ON : 0) | (widths & LONG_GUESTS ? LONG_GUESTS_ON : 0));
    if (!art_reaches(&io, CONTROL, TRANSLATING, TRANSLATES) || art_get(&io, FAULTS)) return false;
    for (uint32_t i = 0; i < groups; ++i)
        if (art_get(&io, ROUTE + 4 * i) != ROUTE_FAULT || (art_get(&io, MATCH + 4 * i) & MATCH_VALID)) return false;
    for (uint32_t i = 0; i < banks; ++i)
        if (art_get(&io, first + i * page + BANK_CONTROL) & 1) return false;
    return true;
}
