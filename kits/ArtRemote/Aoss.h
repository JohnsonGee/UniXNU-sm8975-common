// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Messages to the processor that manages the always-on part of the SoC (AOSS).
#pragma once
#include "ArtRemote/Ipcc.h"

#ifdef __cplusplus
extern "C" {
#endif

// Private to the kit.
struct ArtAoss {
    struct ArtIo io, ipcc;
    uint32_t mailbox;  // zero while closed
};

// Set up the channel. io has 0x400 bytes at 0xc300000 and ipcc is an opened
// controller. The polls of io should add up to a second. A channel is opened
// again after a failure, and there is only one for all drivers.
bool art_aoss_open(struct ArtAoss *aoss, const struct ArtIo *io, const struct ArtIo *ipcc);

// Send less than 100 characters, such as "{class: clock, res: qdss, val: 1}",
// and wait until they were read. The answer does not tell what came of it.
bool art_aoss_send(const struct ArtAoss *aoss, const char *message);

#ifdef __cplusplus
}
#endif
