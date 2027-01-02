// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Calls into programs of the ADSP (FastRPC), over the channel "fastrpcglink-apps-dsp" of a
// link. What goes in and out lies in memory that both sides reach. Nothing here waits.
#pragma once
#include "ArtRemote/Message.h"

#ifdef __cplusplus
extern "C" {
#endif

enum {
    ART_RPC_RECEIVE = 385,      // size of the channel's buffers
    ART_RPC_CALLS = 2,          // that can wait for an answer at the same time
    ART_RPC_PARTS = 4,          // of a call, in and out together
    ART_RPC_HEAD = 0x280,       // bytes in front of the first part
    ART_RPC_UNIT = 0x80,        // where a part can begin
    ART_RPC_PAGE = 0x1000,
    ART_RPC_PROCESS = 1         // what we call ourselves, because there are no processes here
};

// The program that is called
enum ArtRpcProgram { ART_RPC_ROOT = 0, ART_RPC_USER = 1, ART_RPC_SENSORS = 2 };

// Whole pages with nothing else in them, coherent with the cache or not cacheable. address is
// what the ADSP uses, with the number of its stream at the IOMMU in the upper half.
struct ArtRpcMemory {
    void *data;
    uint64_t address;
    uint32_t bytes;
};

struct ArtRpcCall {
    uint32_t target, method;
    uint32_t in, out;               // how many parts
    uint32_t bytes[ART_RPC_PARTS];  // first those that go in
};

// Private to the kit.
struct ArtRpc {
    struct ArtMessages messages;
    uint32_t program;
    struct {
        struct ArtRpcMemory memory;
        uint32_t state, target, scalars, bytes, sequence;
        int32_t result;
    } calls[ART_RPC_CALLS];
    uint32_t sequence;
    uint32_t strays;            // answers that nobody waited for
    bool open;
};

// Call this after each art_glink_open, when the ADSP cannot use the memory any more. message has
// room for a buffer of the channel.
bool art_rpc_open(struct ArtRpc *rpc, struct ArtGlink *link, uint32_t channel, void *message, uint32_t bytes,
                  const struct ArtRpcMemory memory[ART_RPC_CALLS], enum ArtRpcProgram program);

// Pass on an event of the link for this channel. False if the link failed.
bool art_rpc_feed(struct ArtRpc *rpc, enum ArtGlinkEvent event, uint32_t bytes);

// Begin one of the calls. parts are the places of its parts, which the owner fills before it
// sends the call. Those that come out are zero. False while the ADSP works on the call before,
// or if there is not enough memory.
bool art_rpc_prepare(struct ArtRpc *rpc, uint32_t call, const struct ArtRpcCall *what, uint8_t *parts[ART_RPC_PARTS]);
enum ArtSent art_rpc_send(struct ArtRpc *rpc, uint32_t call);

// True once after the answer. The parts stay until the next art_rpc_prepare.
bool art_rpc_answer(struct ArtRpc *rpc, uint32_t call, int32_t *result);

#ifdef __cplusplus
}
#endif
