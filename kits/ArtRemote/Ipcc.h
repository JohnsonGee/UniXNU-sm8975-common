// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Interrupts between processors (IPCC).
#pragma once
#include "ArtCore/Io.h"
#include "ArtCore/Line.h"

#ifdef __cplusplus
extern "C" {
#endif

// Each processor is a client and has signals of its own.
enum { ART_CLIENT_AOSS = 0, ART_CLIENT_MODEM = 2, ART_CLIENT_ADSP = 3, ART_CLIENT_DCP = 13 };

struct ArtSignal {
    uint16_t client, number;
};

// io is our part of the controller, 0x1000 bytes at 0x1106000. Call this once
// before the others.
bool art_ipcc_open(const struct ArtIo *io);

// Interrupt another processor. Nothing tells whether it listens.
void art_ipcc_send(const struct ArtIo *io, struct ArtSignal signal);

// Let a signal raise our interrupt, which stays high until every signal was
// taken. One that is turned off is kept until it is turned on.
void art_ipcc_listen(const struct ArtIo *io, struct ArtSignal signal, bool on);

// Take one signal. Look at what it announces afterwards, because the same signal
// can arrive again from then on.
bool art_ipcc_take(const struct ArtIo *io, struct ArtSignal *signal);

// Our interrupt for ArtCore/Line.h, instead of the two functions above. io must
// outlive the source.
static inline uint32_t art_ipcc_cause(struct ArtSignal signal)
{
    return (uint32_t)signal.client << 16 | signal.number;
}
void art_ipcc_source(struct ArtSource *source, const struct ArtIo *io);

#ifdef __cplusplus
}
#endif
