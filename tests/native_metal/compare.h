// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Included before the tests of NativeMetal. Every batch that they build is kept and, once they are done, built again
// for Adreno 840 and for Adreno 850. Both have to give the same words, except for the known differences.
#pragma once
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <set>
#include <thread>
#include <vector>

#include "pm4_a740/descriptors_a740.h"
#include "pm4_a740/ib_writer.hpp"
#include "pm4_a740/pm4_a740_cabi.h"

namespace compare {

struct Batch {
    std::vector<uint8_t> bytes;
    uint64_t generation;
    nm::pm4::IbLimits limits;
};
inline std::vector<Batch> batches;

inline void keep(const uint8_t *bytes, size_t length, uint64_t generation, const nm::pm4::IbLimits &limits) {
    if (bytes) batches.push_back({{bytes, bytes + length}, generation, limits});
}

inline void keep(const uint8_t *bytes, size_t length, uint64_t generation, const NmPm4EmitConfig *config,
                 const NmPm4OqConfig *queries) {
    nm::pm4::IbLimits limits;
    if (config) {
        if (config->max_dwords_per_ib) limits.max_dwords_per_ib = config->max_dwords_per_ib;
        if (config->max_bo_refs_per_ib) limits.max_bo_refs_per_ib = config->max_bo_refs_per_ib;
        if (config->max_relocs_per_ib) limits.max_relocs_per_ib = config->max_relocs_per_ib;
        if (config->max_segments) limits.max_segments = config->max_segments;
        limits.enable_gmem_ib2 = config->flags & NM_PM4_EMIT_FLAG_GMEM_IB2;
        limits.lrz_scratch_va = config->lrz_scratch_va;
        limits.lrz_scratch_bytes = config->lrz_scratch_bytes;
        limits.vsc_bo_va = config->vsc_bo_va;
        limits.vsc_bo_bytes = config->vsc_bo_bytes;
    }
    if (queries) {
        limits.oq_scratch_va = queries->scratch_va;
        limits.oq_scratch_bytes = queries->scratch_bytes;
        limits.oq_scratch_token = queries->scratch_token;
    }
    keep(bytes, length, generation, limits);
}

inline NmEmitStatus build(const Batch &batch, uint32_t chip, nm::pm4::SegmentedBatch &out) {
    nm::pm4::IbLimits limits = batch.limits;
    limits.chip_id = chip;
    limits.lrz_tracker = nullptr;   // belonged to the test
    nm_a740_set_descriptor_chip_id(chip);
    return nm::pm4::emit_command_batch(batch.bytes.data(), batch.bytes.size(), batch.generation, limits, out);
}

// Return the number of known differences, or -1 after an unknown one.
inline int differences(const std::vector<uint32_t> &old_words, const std::vector<uint32_t> &new_words) {
    if (old_words.size() != new_words.size()) return -1;
    int known = 0;
    for (size_t i = 0; i < old_words.size(); i++) {
        if (old_words[i] == new_words[i]) continue;
        // A packet that writes one register: PC_UNKNOWN_980B
        bool single = i && old_words[i - 1] == new_words[i - 1] && (old_words[i - 1] & 0xf03fff7fu) == 0x40180b01u;
        if (!single || old_words[i] != 0x00800280u || new_words[i] != 0x00c00280u) {
            std::printf("word %zu: %08x %08x %08x\n", i, i ? old_words[i - 1] : 0, old_words[i], new_words[i]);
            return -1;
        }
        known++;
    }
    return known;
}

// Keep the numbers of the registers that the packets write.
inline std::set<uint32_t> registers;
inline void collect(const std::vector<uint32_t> &words) {
    for (size_t i = 0, next; i < words.size(); i = next) {
        uint32_t head = words[i], kind = head >> 28, first = head >> 8 & 0x3ffff;
        uint32_t count = head & (kind == 4 ? 0x7f : 0x3fff);
        next = i + 1 + (kind == 4 || kind == 7 ? count : 0);
        if (next > words.size()) return;
        if (kind == 4)
            for (uint32_t j = 0; j < count; j++) registers.insert(first + j);
        else if (kind == 7 && (head >> 16 & 0x7f) == CP_CONTEXT_REG_BUNCH)
            for (size_t j = i + 1; j + 1 < next; j += 2) registers.insert(words[j]);
    }
}

template <class T> bool same(const std::vector<T> &a, const std::vector<T> &b) {
    return a.size() == b.size() && (a.empty() || !std::memcmp(a.data(), b.data(), a.size() * sizeof(T)));
}

// Compare all batches that were kept and return whether they agree.
inline bool all() {
    size_t built = 0, refused = 0, words = 0, known = 0, indirect = 0;
    for (const Batch &batch : batches) {
        nm::pm4::SegmentedBatch a, b;
        NmEmitStatus first = build(batch, NM_ADRENO840_CHIP_ID, a), second = build(batch, NM_ADRENO850_CHIP_ID, b);
        if (first == NM_EMIT_OK && second == NM_EMIT_ERR_UNSUPPORTED_FEATURE) {
            indirect++;             // commands.cpp checks which draws are refused
            continue;
        }
        if (first != second) {
            std::printf("statuses %d and %d\n", (int)first, (int)second);
            return false;
        }
        if (first != NM_EMIT_OK) {
            refused++;
            continue;
        }
        int main = differences(a.words, b.words), second_level = differences(a.ib2_words, b.ib2_words);
        if (main < 0 || second_level < 0 || !same(a.segments, b.segments) || !same(a.relocs, b.relocs) ||
            !same(a.bo_refs, b.bo_refs) || !same(a.ib2_patches, b.ib2_patches))
            return false;
        built++;
        collect(b.words);
        collect(b.ib2_words);
        words += a.words.size() + a.ib2_words.size();
        known += main + second_level;
    }
    std::printf("compared %zu batches, %zu words, %zu known differences; refused %zu on both, %zu on Adreno 850 only\n",
                built, words, known, refused, indirect);
    std::printf("registers");
    for (uint32_t number : registers) std::printf(" %x", number);
    std::printf("\n");
    return built && known;
}

// Destroyed after main, when the emitter's variables of that thread are gone. Another thread has its own.
struct AtExit {
    ~AtExit() {
        bool agree = false;
        std::thread([&] { agree = all(); }).join();
        std::fflush(stdout);
        if (!agree) std::_Exit(3);
    }
};
inline AtExit at_exit;

}   // namespace compare

namespace nm::pm4 {
inline NmEmitStatus kept_batch(const uint8_t *bytes, size_t length, uint64_t generation, const IbLimits &limits,
                               SegmentedBatch &out) {
    compare::keep(bytes, length, generation, limits);
    return emit_command_batch(bytes, length, generation, limits, out);
}
}   // namespace nm::pm4

inline NmEmitStatus kept_batch_c(const uint8_t *bytes, size_t length, uint64_t generation,
                                 const NmPm4EmitConfig *config, NmPm4SegmentedResult *out) {
    compare::keep(bytes, length, generation, config, nullptr);
    return nm_pm4_a740_emit_batch(bytes, length, generation, config, out);
}

inline NmEmitStatus kept_batch_queries(const uint8_t *bytes, size_t length, uint64_t generation,
                                       const NmPm4EmitConfig *config, const NmPm4OqConfig *queries,
                                       NmPm4SegmentedResult *out) {
    compare::keep(bytes, length, generation, config, queries);
    return nm_pm4_a740_emit_batch_with_oq(bytes, length, generation, config, queries, out);
}

#define emit_command_batch kept_batch
#define nm_pm4_a740_emit_batch kept_batch_c
#define nm_pm4_a740_emit_batch_with_oq kept_batch_queries
