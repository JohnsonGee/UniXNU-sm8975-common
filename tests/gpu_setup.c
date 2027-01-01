// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include <string.h>
#include "bridge.h"
#include "ArtGpu/GpuSetup.h"

int main(void)
{
    static uint32_t list[ART_GPU_POWER_UP_WORDS + 1];
    struct ArtGpuParts parts = {7, 1, true};
    const struct ArtIo good = bridge(1);
    const struct ArtGpuParts none = {0, 0, false};
    require(!art_gpu_configure(0, &parts) && !art_gpu_configure(&good, 0));
    require(!art_gpu_record(0, &parts, list) && !art_gpu_record(&good, 0, list));
    require(!art_gpu_record(&good, &parts, 0) && !art_gpu_record(&good, &none, list));
    for (unsigned i = 0; i < 4; ++i) {
        const struct ArtIo bad = incomplete(i);
        require(!art_gpu_configure(&bad, &parts) && !art_gpu_record(&bad, &parts, list));
    }
    char op;
    while (scanf(" %c", &op) == 1) {
        if (op == 'c') {
            const struct ArtIo io = bridge(number());
            struct ArtGpuParts before;
            memset(&parts, 0xa5, sizeof(parts));
            memcpy(&before, &parts, sizeof(parts));
            const bool ok = art_gpu_configure(&io, &parts);
            require(ok || !memcmp(&before, &parts, sizeof(parts)));
            printf("= %x", ok);
            if (ok) printf(" %x %x %x", parts.slices, parts.tile_memory, parts.lpac);
        } else if (op == 'l') {
            memset(list, 0xa5, sizeof(list));
            printf("= %x", art_gpu_record(&good, &parts, list));
            require(list[ART_GPU_POWER_UP_WORDS] == 0xa5a5a5a5);
            for (unsigned i = 0; i < ART_GPU_POWER_UP_WORDS; ++i) printf(" %x", list[i]);
        } else {
            abort();
        }
        putchar('\n');
        fflush(stdout);
    }
    return 0;
}
