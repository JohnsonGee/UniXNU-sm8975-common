// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Messages in the language of the display firmware, which Qualcomm calls HFI. A
// message has a header and packets, and a packet has one command.
#pragma once
#include "ArtCore/Io.h"

#ifdef __cplusplus
extern "C" {
#endif

enum { ART_HFI_DEVICE = 2, ART_HFI_DISPLAY = 3 };           // what a message is about
enum { ART_HFI_EMPTY, ART_HFI_WORD, ART_HFI_WORDS };        // what a packet carries
enum { ART_HFI_WANTS_ANSWER = 1 << 1, ART_HFI_KEEP = 1 << 2 };  // flags of our packets
enum { ART_HFI_HEADER = 32, ART_HFI_PACKET = 32 };          // bytes of both headers

// Writes one message. Every function may be called after an error, such as a
// message that is too long, and art_hfi_end reports it.
struct ArtHfiOut {
    const struct ArtIo *memory;
    uint32_t begin, at, end;
    uint32_t packet, packets;   // the current one, and how many there are
    uint32_t list, listed, due; // its properties, and where the current one ends
    bool wrong;
};
// id comes back with the answer. display is the number that the firmware gave.
void art_hfi_begin(struct ArtHfiOut *out, const struct ArtIo *memory, uint32_t at, uint32_t bytes, uint32_t about,
                   uint32_t display, uint32_t id);
void art_hfi_packet(struct ArtHfiOut *out, uint32_t command, uint32_t carries, uint32_t flags, uint32_t display,
                    uint32_t id);
void art_hfi_put(struct ArtHfiOut *out, uint32_t word);
// Make the packet a list of properties. Each has as many words as it announces.
void art_hfi_list(struct ArtHfiOut *out);
void art_hfi_property(struct ArtHfiOut *out, uint32_t property, uint32_t words);
void art_hfi_one(struct ArtHfiOut *out, uint32_t property, uint32_t word);
void art_hfi_wide(struct ArtHfiOut *out, uint32_t property, uint64_t value);  // after a word that is reserved
// Returns the bytes of the message, or zero.
uint32_t art_hfi_end(struct ArtHfiOut *out);

// Reads one message. Each word of a header is read once, and nothing outside of
// the message is read, whatever it says.
struct ArtHfiIn {
    const struct ArtIo *memory;
    uint32_t at, end, packets;
    uint32_t id;
    bool wrong;              // a packet was damaged, so the rest was not read
};
struct ArtHfiPacket {
    uint32_t command, flags, display, id;
    uint32_t at, words;      // what it carries
};
bool art_hfi_open(struct ArtHfiIn *in, const struct ArtIo *memory, uint32_t at, uint32_t bytes);
bool art_hfi_next(struct ArtHfiIn *in, struct ArtHfiPacket *packet);

// A word of what the packet carries, or zero behind its end.
uint32_t art_hfi_get(const struct ArtHfiIn *in, const struct ArtHfiPacket *packet, uint32_t index);

// Go through a list of properties. Start with next at zero. value is the index of
// the first word. An incomplete property ends the list.
struct ArtHfiProperty {
    uint32_t next, left;
    uint32_t property, value, words;
};
bool art_hfi_property_next(const struct ArtHfiIn *in, const struct ArtHfiPacket *packet, struct ArtHfiProperty *p);

// What the firmware says about a packet of ours
static inline bool art_hfi_accepted(uint32_t flags)
{
    return !(flags & ~1u);
}

#ifdef __cplusplus
}
#endif
