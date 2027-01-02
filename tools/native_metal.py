#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Fetch NativeMetal and Mesa, apply the patches for Adreno 850 and test them on this computer.

usage: native_metal.py [--folder FOLDER] [PART ...]

The parts are commands, shaders, translator and driver. Without names all but the last run, which needs macOS with
Xcode. Nothing here needs a phone or a file of a phone. It takes a C++ compiler and cargo, and for Mesa meson, ninja,
bison, flex, Mako, PyYAML and packaging, with the headers of libdrm, libxml2, libarchive, Lua 5.4, expat, zlib and
zstd. docs/native-metal.md says what each part shows.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import importlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests/native_metal"
PORT = ("https://github.com/ht94911/unixnu-nezha", "5ac596ffbf02c4db9423065ab845217539a5aec8",
        "drivers/NativeMetalA840")
MESA = ("https://gitlab.freedesktop.org/mesa/mesa.git", "85fda3b36405bcaea8bffc64aa4f2651dc90770d", "")
OLD, NEW = 0x44050a31, 0x44051431
# These tests of the port fail without our patches too.
FAILING = {"test_gmem_scissor_union_clip_and_tile_culling", "test_ib1_close_clean_stencil_guard_and_unaligned_cs",
           "test_r1c_a2d_blit_regs_and_gmem_memoryless_ds_fb_fetch", "test_occlusion_queries"}
FAILING_SHADERS = ("v10 const-buf expected", "fc-harvest JSONL mismatch", "r8b_ir3_spill_matrix_budget_guard")
MESA_OPTIONS = """buildtype=release b_ndebug=true wrap_mode=nodownload tools=freedreno platforms= vulkan-drivers=
    gallium-drivers= video-codecs= opengl=false build-tests=false glx=disabled egl=disabled gbm=disabled gles1=disabled
    gles2=disabled llvm=disabled shader-cache=disabled spirv-tools=disabled libunwind=disabled lmsensors=disabled
    valgrind=disabled expat=disabled zstd=disabled""".split()
ARCHIVES = ["freedreno/ir3/libfreedreno_ir3.a", "freedreno/isa/libir3decode.a", "freedreno/isa/libir3encode.a",
            "freedreno/common/libfreedreno_common.a", "compiler/nir/libnir.a", "compiler/isaspec/libisaspec.a",
            "compiler/libcompiler.a", "util/libmesa_util.a", "util/libmesa_util_simd.a", "util/blake3/libblake3.a",
            "c11/impl/libmesa_util_c11.a"]
SANITIZE = ["-g1", "-O1", "-w", "-fsanitize=address,undefined"]
LINUX = ("commands", "shaders", "translator")
CXX = os.environ.get("CXX", "c++")


class Failed(Exception):
    pass


def run(*command, cwd=None, env=None):
    done = subprocess.run([str(word) for word in command], cwd=cwd, env=env, capture_output=True, text=True,
                          errors="replace")
    if done.returncode:
        raise Failed(f"{shlex.join(str(word) for word in command)[:300]}\n{(done.stdout + done.stderr)[-4000:]}")
    return done.stdout


def outcome(command, timeout=600):
    """Return the exit code and output of a test. Some of them leak memory on purpose."""
    done = subprocess.run([str(word) for word in command], capture_output=True, text=True, errors="replace",
                          timeout=timeout, env=os.environ | {"ASAN_OPTIONS": "detect_leaks=0"})
    return done.returncode, done.stdout + done.stderr


def expect(condition, text):
    if not condition:
        raise Failed(text)


def series(folder):
    return [folder / line for line in (folder / "series").read_text("utf8").split("\n")
            if line and not line.startswith("#")]


def sources(target, source, patches):
    """Make TARGET hold the sources with the patches, unless it does already."""
    address, revision, part = source
    stamp, state = target / ".patched", revision + "".join(path.read_text("utf8") for path in patches)
    if stamp.is_file() and stamp.read_text("utf8") == state:
        return
    print(f"preparing {address} at {revision[:12]}", flush=True)
    store = target.with_name(target.name + ".git")
    if not store.exists():
        run("git", "init", "-q", "--bare", store)
    if subprocess.run(["git", "cat-file", "-e", revision], cwd=store, capture_output=True).returncode:
        run("git", "fetch", "-q", "--depth", "1", address, revision, cwd=store)
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir()
    archive = target.with_suffix(".tar")
    run("git", "archive", "-o", archive, f"{revision}:{part}", cwd=store)
    run("tar", "-xf", archive, "-C", target)
    archive.unlink()
    # Without a repository of its own, git would skip the files as part of ours.
    run("git", "init", "-q", cwd=target)
    for path in patches:
        run("git", "apply", path, cwd=target)
    stamp.write_text(state, "utf8")


def compile_all(names, flags, folder):
    """Compile several files at a time."""
    folder.mkdir(parents=True, exist_ok=True)
    objects = [folder / (Path(name).name + ".o") for name in names]
    commands = [["cc" if item.name.endswith(".c.o") else CXX, *flags, "-c", name, "-o", item]
                for name, item in zip(names, objects)]
    with ThreadPoolExecutor(os.cpu_count() or 1) as pool:
        list(pool.map(lambda command: run(*command), commands))
    return objects


def described(path):
    """Return the numbers of the registers that Mesa describes for the generation of Adreno 840 and 850."""
    found = set()

    def has_eighth(variants):
        first, dash, last = variants.partition("-")
        return not variants or first <= "A8XX" <= (last or "A9XX" if dash else first)

    def walk(element, bases):
        for child in element:
            if child.get("offset") is None or not has_eighth(child.get("variants", "")):
                continue
            kind, places = child.tag.rpartition("}")[2], [base + int(child.get("offset"), 0) for base in bases]
            if kind == "array":
                steps = range(int(child.get("length"), 0))
                places = [place + step * int(child.get("stride"), 0) for place in places for step in steps]
                walk(child, places)
                if not len(child):      # a table of plain registers
                    found.update(places)
            elif kind in ("reg32", "reg64"):
                found.update(place + half for place in places for half in range(2 if kind == "reg64" else 1))

    for domain in ElementTree.parse(path).getroot():
        if domain.get("name") == "A6XX":
            walk(domain, [0])
    return found


def protected():
    """Return the ranges of registers that ArtGpu closes to commands from user space."""
    table = (ROOT / "kits/ArtGpu/GpuSetup.c").read_text("utf8").partition("PROTECTED[] = {")[2].partition("};")[0]
    ranges = [[int(number, 16) for number in pair] for pair in re.findall(r"\((0x\w+), (0x\w+)\)", table)]
    ranges[-1][1] = 0x3ffff     # the hardware extends the last one
    return ranges


def commands(work):
    """The command part of NativeMetal: its own tests, both GPUs compared, and what only Adreno 850 refuses"""
    port, out = work / "port", work / "commands"
    part = port / "cpp/pm4-a740"
    flags = ["-std=c++20", *SANITIZE, f"-I{port}/schema/include", f"-I{part}/include",
             f"-I{part}/third_party/mesa-registers/generated"]
    library = compile_all(sorted((part / "src").glob("*.cpp")), flags, out)

    # Each test runs alone: a failed assertion ends it, and the next one goes on.
    text = (part / "tests/pm4_a740_test.cpp").read_text("utf8")
    at = text.index("int main(")
    alone = re.sub(r"(?m)^    (test_(\w+)\(.*\));$",
                   r'    try { \1; } catch (const std::exception &) { std::puts("FAILED test_\2"); }', text[at:])
    (out / "own.cpp").write_text(text[:at] + alone, "utf8")
    (out / "cassert").write_text('#include <cstdio>\n#include <stdexcept>\n#undef assert\n'
                                 "#define assert(x) ((x) ? (void)0 : throw std::runtime_error(#x))\n", "utf8")
    shutil.copy(out / "cassert", out / "assert.h")
    compared = [*flags, f"-I{out}", "-include", TESTS / "compare.h"]
    objects = compile_all([out / "own.cpp", part / "tests/test_a840_genshin_v1.cpp"], compared, out)
    objects += compile_all([TESTS / "commands.cpp"], flags, out)
    written = set()
    for item, arguments in zip(objects, [[out / f"{i}.rd" for i in range(11)], [], []]):
        run(CXX, *SANITIZE, item, *library, "-o", item.with_suffix(""))
        code, text = outcome([item.with_suffix(""), *arguments])
        failing = set(re.findall(r"(?m)^FAILED (\w+)", text))
        expect(not code and failing == (FAILING if item.name.startswith("own") else set()),
               f"{item.stem}: exit code {code}, failing {sorted(failing)}\n{text[-3000:]}")
        if compared_registers := re.findall(r"(?m)^registers (.*)", text):
            written |= {int(number, 16) for number in compared_registers[0].split()}
        last = [line for line in text.splitlines() if line.startswith(("compared", "draws"))]
        expect(len(last) == 1, text[-3000:])
        print(f"{item.stem}: {last[0]}", flush=True)

    unknown = written - described(part / "third_party/mesa-registers/xml/adreno/a6xx.xml")
    expect(written and not unknown, f"registers without a description: {sorted(map(hex, unknown))}")
    closed = [hex(number) for number in sorted(written) if any(a <= number <= b for a, b in protected())]
    expect(not closed, f"ArtGpu does not let commands write {closed}")
    print(f"registers: Mesa describes all {len(written)} for this generation, and ArtGpu protects none", flush=True)

    out = run("cargo", "test", "-q", "--workspace", "--exclude", "native-metal-v2-ffi", cwd=port,
              env=os.environ | {"CARGO_TARGET_DIR": str(work / "cargo")})
    print(f"planner: {sum(int(n) for n in re.findall(r'(\d+) passed', out))} tests passed", flush=True)


@lru_cache
def mesa(work):
    """Build the compiler of Mesa and return the flags for code that uses it, and its libraries."""
    tree, build = work / "mesa", work / "mesa-build"
    # Ubuntu keeps drm.h in a folder of its own, and expat=disabled hides the flags for it.
    env = os.environ | {"C_INCLUDE_PATH": "/usr/include/libdrm", "CPLUS_INCLUDE_PATH": "/usr/include/libdrm"}
    if not (build / "build.ninja").is_file():
        run("meson", "setup", build, tree, *(f"-D{option}" for option in MESA_OPTIONS), env=env)
    archives = [f"src/{name}" for name in ARCHIVES]
    print("building the compiler of Mesa", flush=True)
    run("ninja", "-C", build, *archives, env=env)
    for entry in json.loads((build / "compile_commands.json").read_text("utf8")):
        if entry["file"].endswith("/ir3_rpt.c"):
            words = shlex.split(entry["command"])
            break
    flags = [f"-I{os.path.normpath(build / word[2:])}" if word.startswith("-I") else word
             for word in words if word.startswith(("-I", "-D"))]
    return flags, ["-Wl,--start-group", *(build / name for name in archives), "-Wl,--end-group", "-lz", "-lzstd",
                   "-lexpat", "-lm", "-lpthread", "-ldl"]


def slots(text, first, second):
    """Count the instruction slots between two instructions."""
    lines = [line for line in text.splitlines() if line and not line.startswith(("Native", "@", ";"))]
    begin = next(i for i, line in enumerate(lines) if re.search(first, line))
    end = next(i for i, line in enumerate(lines) if i > begin and re.search(second, line))
    wide = [int(n) for line in lines[begin:end] for n in re.findall(r"\((?:rpt|nop)(\d+)\)", line)]
    return sum(wide) + end - begin - 1


def shaders(work):
    """Small shaders for both GPUs: the four differences are there and nothing else"""
    flags, libraries = mesa(work)
    (item,) = compile_all([TESTS / "shaders.c"], ["-std=gnu11", "-g1", "-O1", "-w", *flags], work / "shaders")
    run(CXX, item, *libraries, "-o", item.with_suffix(""))
    found = {}
    for chip in (OLD, NEW):
        code, text = outcome([item.with_suffix(""), hex(chip)])
        expect(not code, text[-3000:])
        found[chip] = dict(zip(("gpu", "sfu", "dot", "address", "queries"), re.split(r"(?m)^shader \w+$", text)))
    old, new = found[OLD], found[NEW]
    expect(old["gpu"] == new["gpu"], old["gpu"] + new["gpu"])
    for chip in (OLD + 0x10, 0x44051401, 0x44051421, 0x44051441):
        expect(outcome([item.with_suffix(""), hex(chip)])[0] == 1, f"{chip:#x} is not refused")

    expect(len(re.findall(r"\(rpt3\)rsq", old["sfu"])) == 1 and "rpt3)rsq" not in new["sfu"] and
           len(re.findall(r"\brsq ", new["sfu"])) == 4, old["sfu"] + new["sfu"])
    for name, first, second in (("dot", "dp4acc", r"add\.u"), ("address", r"cov\.u32s16", r"mova a0\.x")):
        gaps = slots(old[name], first, second), slots(new[name], first, second)
        expect(gaps == (3, 6), f"{name}: {gaps}\n{old[name]}{new[name]}")
    for query, wide, half in (("getinfo", "s32", "s16"), ("getsize", "s32", "s16"), ("getlod", "s32", "s16"),
                              ("rgetpos", "f32", "f16")):
        expect(re.search(rf"\b{query} \({wide}\)\(\w+\)r\d", old["queries"]) and
               re.search(rf"\b{query} \({half}\)\(\w+\)hr\d", new["queries"]), old["queries"] + new["queries"])
    print("shaders: repeats, delays and half registers as expected, other numbers of slices refused", flush=True)


def translator(work):
    """The translator from Apple's shaders: its own tests with made-up shaders, for the three GPUs"""
    flags, libraries = mesa(work)
    part, out = work / "port/cpp/air-to-nir", work / "translator"
    flags = ["-std=c++20", *SANITIZE, "-DNM_AIR_HAS_MESA=1", f"-I{part}/include", f"-I{part}/src", *flags]
    library = compile_all(sorted((part / "src").glob("*.cpp")), flags, out)
    for name in ("740", "840", "850"):
        # The tests ask for Adreno 740 by its name.
        number = {"740": "UINT32_C(0x43050a01)", "840": f"UINT32_C({OLD:#x})", "850": f"UINT32_C({NEW:#x})"}[name]
        (out / f"gpu{name}.h").write_text('#pragma once\n#include "air_to_nir/air_to_nir_cabi.h"\n'
                                          f"#undef NM_AIR_CHIP_ADRENO_740\n#define NM_AIR_CHIP_ADRENO_740 {number}\n")
        (item,) = compile_all([part / "tests/test_air_v6_unit.cpp"], [*flags, "-include", out / f"gpu{name}.h"],
                              out / name)
        run(CXX, *SANITIZE, item, *library, *libraries, "-o", out / f"test{name}")
        code, text = outcome([out / f"test{name}"])
        failing = re.findall(r"(?m)^\[FAIL\] (.*)", text)
        passed = len(re.findall(r"(?m)^\[PASS", text))
        expect(len(failing) == len(FAILING_SHADERS) and all(map(str.startswith, failing, FAILING_SHADERS)) and passed,
               f"Adreno {name}: exit code {code}\n{text[-3000:]}")
        print(f"translator for Adreno {name}: {passed} tests passed", flush=True)


def driver(work):
    """The Objective-C part and the commands as the port builds them for iOS"""
    if sys.platform != "darwin":
        raise Failed("the part driver needs macOS with Xcode")
    port, out = work / "port", work / "driver"
    sdk = run("xcrun", "--sdk", "iphoneos", "--show-sdk-path").strip()
    sys.path.insert(0, str(port / "tools"))
    builder = importlib.import_module("build_ios27_bundle_macos")
    headers, _ = builder.prepare_ios_shims(sdk, work)
    flags = ["-target", "arm64e-apple-ios27.0", "-isysroot", sdk, "-O2", "-std=c++20", "-fobjc-arc", "-w",
             "-D_DARWIN_C_SOURCE=1", *(f"-I{port / name}" for name in (
                 "schema/include", "cpp/pm4-a740/include", "cpp/pm4-a740/third_party/mesa-registers/generated",
                 "cpp/air-to-nir/include", "objc/NativeAdrenoMetalV2")), *headers]
    objects = compile_all([port / "objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm",
                           *(port / name for name in builder.PM4_A740_SOURCES)], flags, out)
    text = objects[0].read_bytes()
    expect(b"Qualcomm Adreno 850" in text, "the name of Adreno 850 is missing")
    print(f"driver: {len(objects)} files compiled for iOS", flush=True)


def main():
    parts = {"commands": commands, "shaders": shaders, "translator": translator, "driver": driver}
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--folder", type=Path, default=ROOT / "build/native-metal", help="for sources and programs")
    parser.add_argument("parts", nargs="*", metavar="PART", help=", ".join(parts))
    options = parser.parse_args()
    if unknown := set(options.parts) - set(parts):
        parser.error(f"unknown part: {', '.join(sorted(unknown))}")
    work = options.folder.resolve()
    work.mkdir(parents=True, exist_ok=True)
    try:
        sources(work / "port", PORT, series(ROOT / "patches/native-metal"))
        for name, part in parts.items():
            if name not in (options.parts or LINUX):
                continue
            if name in ("shaders", "translator"):
                sources(work / "mesa", MESA, sorted((work / "port/mesa/patches").glob("*.patch")) +
                        series(ROOT / "patches/mesa"))
            part(work)
    except (Failed, OSError, subprocess.TimeoutExpired) as error:
        sys.exit(f"native_metal: {error}")


if __name__ == "__main__":
    main()
