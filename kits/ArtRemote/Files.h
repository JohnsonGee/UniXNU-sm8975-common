// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Gives a program of the ADSP the files that it asks for. It has no file system of its own and
// sends its requests as the answers to a call that we keep open (ArtRemote/Rpc.h). Only two
// things can be reached: a list of files that can only be read, and one folder in memory.
//
//     do {
//         art_files_run(&files, now_ms);
//         found = art_glink_next(&link, &channel, &bytes);
//         if (found == ART_GLINK_NOTHING || found == ART_GLINK_FAILED || channel == ours)
//             art_files_feed(&files, found, bytes);
//     } while (found != ART_GLINK_NOTHING && found != ART_GLINK_FAILED);
//     art_files_run(&files, now_ms);
//
// Repeat this after each signal of the ADSP and at least every second.
#pragma once
#include "ArtRemote/Folder.h"
#include "ArtRemote/Rpc.h"

#ifdef __cplusplus
extern "C" {
#endif

enum {
    ART_FILES_OPEN = 8,        // at the same time
    ART_FILES_NAME = 128,      // of a name that is kept for a log, with the zero at the end
    ART_FILES_REQUEST = 0x1100,  // longest request, which can bring a page to write
    // Least memory for the two calls. What the second one has above that is the most that the
    // ADSP can read at once, with 32 bytes that belong to the answer.
    ART_FILES_CONTROL = 0x1000, ART_FILES_LISTEN = 0x2000
};

struct ArtFile {
    const char *name;  // as the ADSP asks for it, usually from the root
    const void *data;
    uint32_t bytes;
    uint32_t date;     // of the last change, in seconds since 1970, or 0
};

enum ArtFilesStep {
    ART_FILES_ATTACH,    // connect with the program
    ART_FILES_BEGIN,     // say that we will take requests
    ART_FILES_FIND,      // look for the part that we report to
    ART_FILES_REPORT,
    ART_FILES_READY      // the program knows that we are here
};

struct ArtFiles {
    // For a log
    enum ArtFilesStep step;       // what the ADSP has to confirm next
    int32_t error;                // the last one that it has answered with, tried again each second
    uint32_t requests;            // that were answered, also those with an error
    uint32_t opened, missing;     // files that were found, and names that were not
    uint32_t refused;             // requests to change something else than the folder, or that we do not know
    char last[ART_FILES_NAME];    // the last missing name. A long one is cut at the end.

    // Private
    struct ArtRpc rpc;
    const struct ArtFile *list;
    uint32_t count;
    struct ArtFolder *folder;
    struct {
        const struct ArtFile *file;  // one of the list
        uint32_t entry;              // otherwise one of the folder, from 1. Both are 0 if nothing is open.
        uint32_t at;
        bool end, reads, writes, appends;
    } open[ART_FILES_OPEN];
    struct { uint32_t state; uint64_t again; } calls[ART_RPC_CALLS];
    uint8_t *parts[ART_RPC_CALLS][ART_RPC_PARTS];
    uint32_t target;                // the part that we report to
    uint32_t context;               // of the request that is answered
    int32_t result;
    uint32_t message[(ART_RPC_RECEIVE + 3) / 4];
    uint32_t request[ART_FILES_REQUEST / 4];
};

// Start with zeros and never move it. Call this after each art_glink_open, when the ADSP cannot
// use the memory any more. The list and its files stay in place and do not change. folder keeps
// what the program writes, also for its next start. Without one nothing can be written.
bool art_files_open(struct ArtFiles *files, struct ArtGlink *link, uint32_t channel, enum ArtRpcProgram program,
                    const struct ArtRpcMemory memory[ART_RPC_CALLS], const struct ArtFile *list, uint32_t count,
                    struct ArtFolder *folder);

// Pass on an event of the link for this channel. False if the link failed.
bool art_files_feed(struct ArtFiles *files, enum ArtGlinkEvent event, uint32_t bytes);

// Do what is due.
void art_files_run(struct ArtFiles *files, uint64_t now_ms);

#ifdef __cplusplus
}
#endif
