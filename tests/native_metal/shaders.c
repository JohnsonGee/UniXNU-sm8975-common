// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Compile small shaders with Mesa for one GPU and print its instructions: shaders CHIP
#include <stdio.h>
#include <stdlib.h>

#include "compiler/nir/nir_builder.h"
#include "ir3/ir3_compiler.h"
#include "ir3/ir3_nir.h"
#include "ir3/ir3_shader.h"

static nir_def *load(nir_builder *b, unsigned components, unsigned offset) {
    return nir_load_ssbo(b, components, 32, nir_imm_int(b, 0), nir_imm_int(b, offset), .align_mul = 16);
}

static void store(nir_builder *b, nir_def *value, unsigned offset) {
    nir_store_ssbo(b, value, nir_imm_int(b, 1), nir_imm_int(b, offset), .align_mul = 16);
}

// Square roots of four numbers, one instruction with a repeat where the GPU has that
static void sfu(nir_builder *b) {
    store(b, nir_frsq(b, load(b, 4, 0)), 0);
}

// An ALU instruction that uses the result of dp4acc, dp2acc on old GPUs
static void dot(nir_builder *b) {
    nir_def *v = load(b, 4, 0);
    nir_def *sum = nir_udot_4x8_uadd(b, nir_channel(b, v, 0), nir_channel(b, v, 1), nir_channel(b, v, 2));
    store(b, nir_iadd(b, sum, nir_channel(b, v, 3)), 0);
}

// An address register that gets the result of an ALU instruction
static void address(nir_builder *b) {
    nir_def *v = load(b, 2, 0);
    nir_def *index = nir_iand_imm(b, nir_iadd(b, nir_channel(b, v, 0), nir_channel(b, v, 1)), 15);
    store(b, nir_load_const_ir3(b, 1, 32, index, .base = 0), 0);
}

// Size, levels and level of detail of a texture, and the position of a sample
static void queries(nir_builder *b) {
    nir_def *place = nir_load_frag_coord(b);
    nir_def *size = nir_build_tex(b, nir_texop_txs, .lod = nir_imm_int(b, 0), .dim = GLSL_SAMPLER_DIM_2D,
                                  .dest_type = nir_type_uint32);
    nir_def *levels = nir_build_tex(b, nir_texop_query_levels, .dim = GLSL_SAMPLER_DIM_2D,
                                    .dest_type = nir_type_uint32);
    nir_def *level = nir_build_tex(b, nir_texop_lod, .coord = nir_channels(b, place, 3), .dim = GLSL_SAMPLER_DIM_2D,
                                   .dest_type = nir_type_float32);
    nir_def *sample = nir_load_sample_pos_from_id(b, 32, nir_load_sample_id(b));
    store(b, size, 0);
    store(b, levels, 16);
    store(b, level, 32);
    store(b, sample, 48);
}

static const struct {
    const char *name;
    mesa_shader_stage stage;
    void (*build)(nir_builder *b);
} shaders[] = {
    {"sfu", MESA_SHADER_COMPUTE, sfu},
    {"dot", MESA_SHADER_COMPUTE, dot},
    {"address", MESA_SHADER_COMPUTE, address},
    {"queries", MESA_SHADER_FRAGMENT, queries},
};

int main(int argc, char **argv) {
    struct fd_dev_id id = {.chip_id = argc > 1 ? strtoul(argv[1], NULL, 0) : 0};
    const struct fd_dev_info *info = id.chip_id ? fd_dev_info_raw(&id) : NULL;
    if (!info) {
        printf("unknown GPU\n");
        return 1;
    }
    printf("gpu chip=%d slices=%u ccu=%u tile_align=%ux%u tile_max=%ux%u\n", info->chip, info->num_slices,
           info->num_ccu, info->tile_align_w, info->tile_align_h, info->tile_max_w, info->tile_max_h);
    glsl_type_singleton_init_or_ref();
    struct ir3_compiler *compiler = ir3_compiler_create(NULL, &id, info, &(struct ir3_compiler_options){
        .disable_cache = true, .push_ubo_with_preamble = true, .bindless_fb_read_descriptor = -1,
        .bindless_fb_read_slot = -1, .storage_16bit = info->props.storage_16bit});
    for (unsigned i = 0; i < ARRAY_SIZE(shaders); i++) {
        nir_builder b = nir_builder_init_simple_shader(shaders[i].stage, ir3_get_compiler_options(compiler), "%s",
                                                       shaders[i].name);
        if (shaders[i].stage == MESA_SHADER_COMPUTE)
            b.shader->info.workgroup_size[0] = b.shader->info.workgroup_size[1] = b.shader->info.workgroup_size[2] = 1;
        b.shader->info.num_ssbos = 2;
        b.shader->num_uniforms = 16;
        shaders[i].build(&b);
        nir_shader_gather_info(b.shader, b.impl);
        ir3_finalize_nir(compiler, &(struct ir3_shader_nir_options){0}, b.shader);
        struct ir3_shader *shader = ir3_shader_from_nir(compiler, b.shader, &(struct ir3_shader_options){
            .api_wavesize = IR3_SINGLE_OR_DOUBLE, .real_wavesize = IR3_SINGLE_OR_DOUBLE});
        struct ir3_shader_variant *v = ir3_shader_get_variant(shader, &(struct ir3_shader_key){0}, false, true, NULL,
                                                              NULL);
        printf("shader %s\n", shaders[i].name);
        if (!v || !v->bin || !v->disasm_info.disasm) return 1;
        puts(v->disasm_info.disasm);
        ir3_shader_destroy(shader);
    }
    return 0;
}
