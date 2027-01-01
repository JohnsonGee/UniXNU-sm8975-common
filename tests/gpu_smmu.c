// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include "ArtGpu/GpuSmmu.h"

int main(void)
{
    require(!art_gpu_smmu_reset(0));
    for (unsigned i = 0; i < 4; ++i) {
        const struct ArtIo bad = incomplete(i);
        require(!art_gpu_smmu_reset(&bad));
    }
    char op;
    while (scanf(" %c", &op) == 1) {
        require(op == 'r');
        const struct ArtIo io = bridge(number());
        printf("= %x\n", art_gpu_smmu_reset(&io));
        fflush(stdout);
    }
    return 0;
}
