// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// The commands that describe a stream to the services for audio (AudioReach). Each
// stream is a chain of four modules in the ADSP:
//
//     playing    shared memory - PCM decoder - converter - interface
//     recording  interface - converter - PCM encoder - shared memory
//
// The functions only write words and never fail. Audio.h checks the values first.
#pragma once
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum { ART_AUDIO_CHANNELS = 8, ART_AUDIO_WORDS = 128 };

// Samples are signed and little-endian, and the channels alternate. 24 bits are the
// lower ones of a word with 32.
struct ArtFormat {
    uint32_t rate;      // frames per second
    uint16_t bits;      // 16, 24 or 32
    uint16_t channels;  // 1 to 6 or 8: see art_audio_places for their order
};

enum ArtEndpointKind {
    ART_ENDPOINT_I2S = 1,
    ART_ENDPOINT_CODEC,  // the codec blocks of the chip, for analog and digital microphones
    ART_ENDPOINT_SLOTS   // a serial interface with slots (QAIF)
};

// Where the sound leaves or enters the chip. The numbers belong to the board.
struct ArtEndpoint {
    enum ArtEndpointKind kind;
    uint16_t group, index;     // type of the block and interface in it
    uint32_t lines;            // I2S: data line from 1 to 4. Otherwise a mask of channels or lines.
    struct ArtFormat format;   // on the interface
    bool follows;              // the clocks come from the other chip
    uint32_t clock, hertz;     // that the ADSP has to turn on, zero for none
    // Only for ART_ENDPOINT_SLOTS
    uint32_t slots;            // mask of those that are used
    uint16_t count, width;     // slots in a frame, bits in a slot
    uint16_t mode, sync, delay;  // 0 TDM, 1 PCM, 2 I2S; 0 short, 1 one slot, 2 long; 0 to 2 bits
    bool inverted, shared;     // frame signal, data line that others drive too
};

// What one stream looks like to the ADSP. number is its own.
struct ArtGraph {
    uint32_t number;
    bool record;
    const struct ArtFormat *format;      // in memory
    const struct ArtEndpoint *endpoint;
};

struct ArtAudioCommand {
    uint32_t to, opcode, count;
    uint32_t words[ART_AUDIO_WORDS];
};

// Places of the channels: 1 front left, 2 front right, 3 center, 4 and 5 surround,
// 6 low frequencies, 8 and 9 back. Zero for a number of channels that is not supported.
uint64_t art_audio_places(uint32_t channels);

// Number of the module that exchanges buffers with us.
uint32_t art_graph_memory(const struct ArtGraph *graph);

void art_command_state(struct ArtAudioCommand *command);   // are the services ready
void art_command_open(struct ArtAudioCommand *command, const struct ArtGraph *graph);
void art_command_shape(struct ArtAudioCommand *command, const struct ArtGraph *graph);  // all formats but one
void art_command_format(struct ArtAudioCommand *command, const struct ArtGraph *graph);  // of the memory, to play
void art_command_graph(struct ArtAudioCommand *command, const struct ArtGraph *graph, uint32_t opcode);  // of Codes.h
void art_command_clock(struct ArtAudioCommand *command, const struct ArtEndpoint *endpoint, bool on);
void art_command_map(struct ArtAudioCommand *command, uint64_t address, uint32_t bytes);
void art_command_unmap(struct ArtAudioCommand *command, uint32_t handle);
// Give a buffer with samples or ask for one
void art_command_buffer(struct ArtAudioCommand *command, const struct ArtGraph *graph, uint32_t handle, uint64_t address,
                        uint32_t bytes);

#ifdef __cplusplus
}
#endif
