// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Plays and records samples through the ADSP (AudioReach). One struct serves one
// ADSP and its channel "adsp_apps". Nothing here waits: every call does what it can
// and returns.
//
//     do {
//         while ((event = art_audio_next(&audio, now_ms, &item)) != ART_AUDIO_NOTHING) ...
//         found = art_glink_next(&link, &channel, &bytes);
//         if (found == ART_GLINK_NOTHING || found == ART_GLINK_FAILED || channel == ours)
//             art_audio_feed(&audio, found, bytes);
//     } while (found != ART_GLINK_NOTHING && found != ART_GLINK_FAILED);
//     while ((event = art_audio_next(&audio, now_ms, &item)) != ART_AUDIO_NOTHING) ...
//
// Repeat this after each signal of the ADSP and at least every 100 ms for the time limits.
#pragma once
#include "ArtAudio/Gpr.h"
#include "ArtAudio/Graph.h"

#ifdef __cplusplus
extern "C" {
#endif

enum { ART_AUDIO_STREAMS = 4, ART_AUDIO_PERIODS = 8, ART_AUDIO_PAGE = 0x1000 };

// What to play or record. It stays in place and unchanged until ART_AUDIO_ENDED.
struct ArtStream {
    bool record;
    struct ArtFormat format;  // of the samples in memory
    struct ArtEndpoint endpoint;
    // Contiguous memory for all periods in whole pages, with nothing else in them. The
    // mapping is not cacheable. address is what the ADSP uses, which may have the
    // number of its stream at the IOMMU in the upper half.
    void *samples;
    uint64_t address;
    uint32_t frames, periods;  // in a period at most a second, 2 to ART_AUDIO_PERIODS
};

enum ArtAudioEvent {
    ART_AUDIO_NOTHING,
    ART_AUDIO_STARTED,  // the stream runs
    ART_AUDIO_PERIOD,   // samples to fill or to use, until art_audio_give
    ART_AUDIO_ENDED,    // the memory of the stream is free, and nothing else comes from it
    ART_AUDIO_BROKEN    // the ADSP may use memory but does not answer: turn it off, then art_audio_off
};

struct ArtAudioItem {
    uint32_t stream;
    void *samples;
    uint32_t frames;
    bool failed;  // ended by an error and not only because of art_audio_stop
};

// The owner may read the first two lines, and the rest is private. Start with zeros.
struct ArtAudio {
    bool ready;     // for streams
    uint32_t strays, silent;  // answers that nobody waited for, frames that were missing
    struct ArtGpr gpr;
    struct {
        const struct ArtStream *plan;
        uint32_t step, run, handle;
        bool mapped, clocked, opened, started;  // in the ADSP
        bool stopping, failed, told;
        uint64_t heard;              // time of the last sign of life
        uint32_t show, give, send;   // next period of each kind
        struct { uint32_t state, from, bytes; } periods[ART_AUDIO_PERIODS];
    } streams[ART_AUDIO_STREAMS];
    struct ArtAudioCommand command;
    // The one command that waits for its answer
    uint32_t to, opcode, token, turn;
    bool busy, sent;
    uint64_t limit;
    uint32_t runs, tries;
    bool broken, told;
};

// Call this after each art_glink_open and while no stream is in use. channel is the
// index of "adsp_apps", message is aligned to 4 bytes and as large as its buffers.
bool art_audio_open(struct ArtAudio *audio, struct ArtGlink *link, uint32_t channel, void *message, uint32_t bytes);

// Pass on an event of the link for this channel. False if the record stays in the
// pipe, because art_audio_next has to be called first or the link failed.
bool art_audio_feed(struct ArtAudio *audio, enum ArtGlinkEvent event, uint32_t bytes);

// The ADSP is off, whether that was planned or not. All streams end now.
void art_audio_off(struct ArtAudio *audio);

// What has happened, each thing once. now only grows.
enum ArtAudioEvent art_audio_next(struct ArtAudio *audio, uint64_t now_ms, struct ArtAudioItem *item);

// Start a stream whose number is free. False if the services are not ready, a value
// makes no sense or another stream uses the interface. The memory belongs to the kit
// from now on if this returns true.
bool art_audio_start(struct ArtAudio *audio, uint32_t stream, const struct ArtStream *plan);

// End a stream. Nothing but ART_AUDIO_ENDED comes from it any more.
void art_audio_stop(struct ArtAudio *audio, uint32_t stream);

// Return the period that was reported first. frames is how many are filled, and the
// rest of it becomes silence. For a recording it is of no importance. False if there
// is no such period, for example because the stream is about to end.
bool art_audio_give(struct ArtAudio *audio, uint32_t stream, uint32_t frames);

// The ADSP may still use the memory of a stream.
bool art_audio_holds(const struct ArtAudio *audio);

#ifdef __cplusplus
}
#endif
