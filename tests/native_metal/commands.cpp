// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// One pass with one draw: which draws Adreno 850 refuses, and the layout of its tiles
#include <cstddef>
#include <cstdio>
#include <cstring>
#include <vector>

#include "native_metal/command_batch.h"
#include "native_metal/resource_contract.h"
#include "pm4_a740/gmem_a740.h"
#include "pm4_a740/ib_writer.hpp"
#include "pm4_a740/pm4_a740_cabi.h"

static int failures;
#define CHECK(x) ((x) ? (void)0 : (void)(std::printf("line %d: %s\n", __LINE__, #x), failures++))

struct Pipeline {
    NmRenderPipelinePayload base;
    NmRenderPipelineMrtExtPayload targets;
    NmRenderPipelineLinkageExtPayload linkage;
    NmRenderPipelineExt2Payload more;
};
static_assert(sizeof(Pipeline) == 664);

struct Batch {
    NmCommandBatchHeader header;
    NmCommandRecord commands[4];
    NmRenderPassBeginPayload pass;
    Pipeline pipeline;
};

// PARAMETERS is the number of words that the vertex shader reads of the draw: base vertex, base instance and so on.
static NmEmitStatus draw(uint32_t chip, uint16_t opcode, uint32_t parameters) {
    Batch b{};
    b.header.magic = NM_COMMAND_BATCH_MAGIC;
    b.header.abi_major = NM_COMMAND_BATCH_ABI_MAJOR;
    b.header.abi_minor = NM_COMMAND_BATCH_ABI_MINOR;
    b.header.header_bytes = sizeof(b.header);
    b.header.feature_bits = 1;
    b.header.backend_kind = NM_BACKEND_XNU_ADRENO;
    b.header.flags = NM_BATCH_FLAG_RELEASE_NO_SAMPLING;
    b.header.address_space_generation = 1;
    b.header.batch_id = 1;
    b.header.command_count = 4;
    b.header.commands_offset = offsetof(Batch, commands);
    b.header.commands_bytes = sizeof(b.commands);
    b.header.payload_offset = offsetof(Batch, pass);
    b.header.resources_offset = b.header.relocs_offset = b.header.fences_offset = b.header.payload_offset;
    b.header.payload_bytes = sizeof(b.pass) + sizeof(b.pipeline);
    b.header.total_bytes = sizeof(b);

    b.pass.render_width = b.pass.render_height = 256;
    b.pass.sample_count = b.pass.color_count = 1;
    b.pass.render_mode = NM_RENDER_MODE_SYSMEM;
    NmRenderPassAttachmentDesc &target = b.pass.colors[0];
    target.va = 0x50000000;
    target.width = target.height = 256;
    target.stride_bytes = 1024;
    target.size_bytes = 1024 * 256;
    target.pixel_format = NM_FMT_BGRA8_UNORM;
    target.load_action = NM_LOAD_ACTION_CLEAR;
    target.store_action = NM_STORE_ACTION_STORE;

    NmRenderPipelinePayload &p = b.pipeline.base;
    p.vs_va = 0x51000000;
    p.fs_va = 0x51001000;
    p.vs_constlen_vec4s = p.fs_constlen_vec4s = 4;
    p.vs_instrlen = p.fs_instrlen = 1;
    p.vs_full_regs = p.fs_full_regs = 1;
    p.vpc_stride = 4;
    p.psize_loc = 255;
    p.vs_out_count = p.sample_count = 1;
    p.vfd_vertex_regid = p.vfd_instance_regid = p.ps_ij_persp_pixel_regid = 0xfc;
    p.ps_output_regid = 0;
    p.color_write_mask = 15;
    p.mrt0_format = NM_FMT_BGRA8_UNORM;
    b.pipeline.targets.mrt_count = 1;
    b.pipeline.targets.fs_depth_regid = b.pipeline.targets.fs_smask_regid = 0xfc;
    b.pipeline.targets.mrts[0].pixel_format = NM_FMT_BGRA8_UNORM;
    b.pipeline.targets.mrts[0].color_write_mask = 15;
    NmRenderPipelineLinkageExtPayload &l = b.pipeline.linkage;
    l.layer_loc = l.viewport_loc = l.primid_loc = l.viewid_loc = 255;
    l.fs_face_regid = l.fs_sample_id_regid = l.fs_sample_mask_in_regid = l.fs_coord_xy_regid = l.fs_coord_zw_regid =
        l.fs_stencilref_regid = 0xfc;
    for (uint32_t &reg : l.fs_ij_regid) reg = 0xfc;
    b.pipeline.more.vs_driver_param_dwords = parameters;
    b.pipeline.more.clip_dist_03_loc = b.pipeline.more.clip_dist_47_loc = 255;

    b.commands[0].opcode = NM_CMD_BEGIN_PASS;
    b.commands[0].payload_bytes = sizeof(b.pass);
    b.commands[1].opcode = NM_CMD_BIND_RENDER_PIPELINE;
    b.commands[1].payload_offset = sizeof(b.pass);
    b.commands[1].payload_bytes = sizeof(b.pipeline);
    NmCommandRecord &d = b.commands[2];
    d.opcode = opcode;
    if (opcode == NM_CMD_DRAW_PRIMITIVES) {
        d.inline_args[0] = NM_PRIM_TRIANGLE_LIST;
        d.inline_args[1] = UINT64_C(3) << 32;
        d.inline_args[2] = 1;
    } else if (opcode == NM_CMD_DRAW_PRIMITIVES_INDIRECT) {
        d.inline_args[0] = 0x52000000;
        d.inline_args[1] = NM_PRIM_TRIANGLE_LIST | UINT64_C(1) << 32;
        d.inline_args[2] = 16;
    } else {
        d.inline_args[0] = 0x52001000;
        d.inline_args[1] = 0x52000000;
        d.inline_args[2] = NM_PRIM_TRIANGLE_LIST | (uint64_t)NM_INDEX_TYPE_UINT16 << 32;
        d.inline_args[3] = 64 | UINT64_C(1) << 32;
        d.inline_args[4] = 20;
    }
    b.commands[3].opcode = NM_CMD_END_PASS;
    for (NmCommandRecord &c : b.commands) c.pass_id = 1;
    b.commands[0].inline_args[0] = b.commands[3].inline_args[0] = 1;

    std::vector<uint8_t> bytes(sizeof(b));
    std::memcpy(bytes.data(), &b, sizeof(b));
    uint32_t sum = nm_command_batch_compute_checksum(bytes.data(), bytes.size());
    std::memcpy(bytes.data() + offsetof(NmCommandBatchHeader, checksum), &sum, sizeof(sum));
    nm::pm4::IbLimits limits;
    limits.chip_id = chip;
    nm::pm4::SegmentedBatch out;
    NmEmitStatus status = nm::pm4::emit_command_batch(bytes.data(), bytes.size(), 1, limits, out);
    if (status != NM_EMIT_OK && status != NM_EMIT_ERR_UNSUPPORTED_FEATURE) {
        char site[128] = "";
        uint32_t command = 0, kind = 0;
        nm_pm4_a740_take_last_failure(site, sizeof(site), &command, &kind);
        std::printf("status %d at %s, command %u\n", (int)status, site, command);
    }
    return status;
}

int main() {
    // The firmware of Adreno 850 does not write these words for an indirect draw.
    for (uint32_t parameters : {0u, 8u}) {
        for (uint16_t opcode : {NM_CMD_DRAW_PRIMITIVES, NM_CMD_DRAW_PRIMITIVES_INDIRECT,
                                NM_CMD_DRAW_INDEXED_PRIMITIVES_INDIRECT}) {
            CHECK(draw(NM_ADRENO840_CHIP_ID, opcode, parameters) == NM_EMIT_OK);
            bool refused = parameters && opcode != NM_CMD_DRAW_PRIMITIVES;
            CHECK(draw(NM_ADRENO850_CHIP_ID, opcode, parameters) ==
                  (refused ? NM_EMIT_ERR_UNSUPPORTED_FEATURE : NM_EMIT_OK));
        }
    }

    // The model number has the number of slices in it. Only three of them have a known layout.
    CHECK(NM_ADRENO850_CHIP_ID == 0x44051431);
    for (uint32_t slices : {0, 1, 2, 4}) CHECK(!NM_IS_ADRENO_GEN8(0x44051401 | slices << 4));

    NmRenderPassBeginPayload pass{};
    pass.render_width = pass.colors[0].width = 1320;
    pass.render_height = pass.colors[0].height = 2868;
    pass.sample_count = pass.color_count = 1;
    pass.colors[0].pixel_format = NM_FMT_BGRA8_UNORM;
    pass.colors[0].va = 0x50000000;
    pass.colors[0].stride_bytes = 5632;
    pass.colors[0].size_bytes = 5632 * 2880;
    pass.colors[0].load_action = NM_LOAD_ACTION_CLEAR;
    pass.colors[0].store_action = NM_STORE_ACTION_STORE;
    NmA740GmemTilePlan old_plan{}, new_plan{};
    CHECK(nm_a740_plan_gmem_tiles_mrt_for_chip(NM_ADRENO840_CHIP_ID, &pass, nullptr, 0, &old_plan) == NM_EMIT_OK);
    CHECK(nm_a740_plan_gmem_tiles_mrt_for_chip(NM_ADRENO850_CHIP_ID, &pass, nullptr, 0, &new_plan) == NM_EMIT_OK);
    CHECK(!std::memcmp(&old_plan, &new_plan, sizeof(old_plan)) && new_plan.total_tiles);
    std::printf("draws and tiles: %d failures, %u tiles\n", failures, new_plan.total_tiles);
    return failures != 0;
}
