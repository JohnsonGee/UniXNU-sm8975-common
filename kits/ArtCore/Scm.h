// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Calls into the secure world. Most are for its peripheral authentication service
// (PAS), which checks the firmware of another processor and starts it.
#pragma once
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

// Supplied by the kernel. call executes one SMC with x0 to x7 taken from the
// array and stores what they hold afterwards. pause waits for a millisecond.
// The owner serializes every call of the kernel, whichever driver it is from,
// and must be allowed to block in pause.
struct ArtMonitor {
    void *context;
    void (*call)(void *context, uint64_t x[8]);
    void (*pause)(void *context);
};

// Private to the kit, but x0 and x1 of the last call are worth a log.
struct ArtScm {
    struct ArtMonitor monitor;
    uint64_t x[8];
    bool open;
};

// Ask the secure world whether it takes calls in this form. Open it once per
// boot. A call that neither ends nor wakes up closes it, since the secure world
// keeps that call.
bool art_scm_open(struct ArtScm *scm, const struct ArtMonitor *monitor);

// PAS knows each processor by a number. The order of a start is init_image,
// mem_setup for an image that can be moved, the segments into memory, then
// auth_and_reset.
bool art_pas_supported(struct ArtScm *scm, uint32_t processor);

// metadata is the physical address of the ELF headers and the hash segment of an
// image. They need contiguous pages of 4 KiB that hold nothing else and have no
// cacheable mapping, because the secure world locks them. Keep them until the
// processor runs or shutdown was confirmed.
bool art_pas_init_image(struct ArtScm *scm, uint32_t processor, uint64_t metadata);
bool art_pas_mem_setup(struct ArtScm *scm, uint32_t processor, uint64_t address, uint64_t bytes);

// The memory belongs to the processor from here on, also after a failure.
bool art_pas_auth_and_reset(struct ArtScm *scm, uint32_t processor);

// Stop the processor and take its memory back. Call it after every failure of
// the steps above. Until it returns true the memory must not be touched.
bool art_pas_shutdown(struct ArtScm *scm, uint32_t processor);

enum ArtScmResult { ART_SCM_FAILED, ART_SCM_DONE, ART_SCM_UNSUPPORTED };

// Let the secure world set the GPU registers that only it can write. Once per
// boot, with both power domains and the GMU clock on and before the GMU gets its
// firmware. The bits of request depend on the GPU. The vendor driver goes on if
// the secure world does not support this.
enum ArtScmResult art_scm_gpu_registers(struct ArtScm *scm, uint32_t request);

// Let the GPU switch the page table of one context bank of its SMMU by itself.
bool art_scm_gpu_aperture(struct ArtScm *scm, uint32_t context);

#ifdef __cplusplus
}
#endif
