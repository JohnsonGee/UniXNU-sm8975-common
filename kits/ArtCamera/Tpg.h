// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Test generator 13, which replaces a camera in front of the receiver.
#pragma once
#include "ArtCamera/Csi.h"

#ifdef __cplusplus
extern "C" {
#endif

// Read the version register. Offsets are relative to 0x93fd000 and reach 0x1f8.
// The expected value is not known. False means that the block does not answer.
bool art_generator_identify(const struct ArtIo *io, uint32_t *version);

// Send images of RAW8, RAW10 or RAW12. The clocks run and the receiver has
// started with the same stream, whose source is ART_CSI_GENERATOR. frames is
// a count, or zero for images without an end, which is not verified. Blanking is
// counted in clocks and lines. 300 and 100 are examples and not vendor values,
// and less than 10 clocks is refused. The image shows colour bars. Their layout
// and values are not known, so only the size and the arrival can be checked. The
// interrupt of the block must stay disabled at the interrupt controller. True
// means that the settings read back. Only a frame at the receiver shows that
// the generator runs. After a failure call stop, or start again.
bool art_generator_start(const struct ArtIo *io, const struct ArtCsiStream *stream, uint16_t frames,
                            uint16_t clocks, uint16_t lines);

// Stop after the current image and reset the block. The limit of io must allow
// a whole image with its blanking. True means that the generator reported its
// end, or that it was not started since its last reset. Without that report the
// block is reset all the same, so that the next call succeeds. The receiver may
// be stopped in any case.
bool art_generator_stop(const struct ArtIo *io);

#ifdef __cplusplus
}
#endif
