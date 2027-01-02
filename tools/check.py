#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run every check of this repository.

usage: check.py [-j JOBS] [NAME ...]

Without names it checks the source rules and the platform description and runs all tests. With
names, such as "ufs clock", it runs only those test files.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
NOTICE = ("SPDX-License-Identifier: MPL-2.0", "Copyright (c) 20")
# A kit may include the kits that it is built on, and nothing else.
BUILT_ON = {"ArtCore": set(), "ArtPower": {"ArtCore"}, "ArtLinks": {"ArtCore", "ArtPower"},
            "ArtRemote": {"ArtCore"}, "ArtGpu": {"ArtCore", "ArtPower"}, "ArtCamera": {"ArtCore"},
            "ArtDisplay": {"ArtCore", "ArtRemote"}, "ArtAudio": {"ArtCore", "ArtRemote"},
            "ArtSensor": {"ArtRemote"}}


def tracked():
    names = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True,
                           check=True).stdout.splitlines()
    return [name for name in names if (ROOT / name).is_file()]


def source_rules():
    """Return what is wrong with the files of the repository."""
    wrong = []
    for name in tracked():
        path = ROOT / name
        if path.suffix in (".c", ".h", ".py", ".dtsi"):
            head = path.read_text("utf8")[:400]
            if not all(part in head for part in NOTICE):
                wrong.append(f"{name}: no license notice")
        if path.suffix in (".mbn", ".mdt", ".elf", ".img", ".ko", ".dtb", ".fw", ".bin") or path.stat().st_size > 400000:
            wrong.append(f"{name}: firmware and generated files stay outside")
        # Links between the pages and into the code
        if path.suffix == ".md":
            for target in re.findall(r"\]\((?!https?://|#)([^)#\s]+)", path.read_text("utf8")):
                if not path.parent.joinpath(target).exists():
                    wrong.append(f"{name}: there is no {target}")
    for path in sorted((ROOT / "kits").glob("*/*.[ch]")):
        kit, text = path.parent.name, path.read_text("utf8")
        where = path.relative_to(ROOT).as_posix()
        if kit not in BUILT_ON:
            wrong.append(f"{where}: unknown kit")
            continue
        for include in re.findall(r'#include "([^"]+)"', text):
            other = include.split("/")[0]
            if not (ROOT / "kits" / include).is_file() or other not in BUILT_ON[kit] | {kit}:
                wrong.append(f"{where}: includes {include}")
        for include in re.findall(r"#include <([^>]+)>", text):
            if include not in ("stdbool.h", "stddef.h", "stdint.h"):
                wrong.append(f"{where}: includes <{include}>")
    return wrong


def run_test(path):
    begin = time.monotonic()
    done = subprocess.run([sys.executable, path.name], cwd=path.parent, capture_output=True, text=True, errors="replace")
    return path, done.returncode, done.stderr, time.monotonic() - begin


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-j", "--jobs", type=int, default=min(6, os.cpu_count() or 1))
    parser.add_argument("names", nargs="*")
    options = parser.parse_args()
    failed = False
    tests = sorted((ROOT / "tests").glob("test_*.py"))
    if options.names:
        known = {path.stem.removeprefix("test_"): path for path in tests}
        if unknown := set(options.names) - known.keys():
            parser.error(f"no test for {', '.join(sorted(unknown))}")
        tests = [known[name] for name in options.names]
    else:
        for line in source_rules():
            failed = True
            print(line)
        print(f"source rules: {'failed' if failed else 'ok'}", flush=True)
    total = skipped = 0
    with ThreadPoolExecutor(options.jobs) as pool:
        for path, code, log, seconds in pool.map(run_test, tests):
            count = re.search(r"^Ran (\d+) test", log, re.M)
            skips = re.search(r"skipped=(\d+)", log)
            total += int(count[1]) if count else 0
            skipped += int(skips[1]) if skips else 0
            print(f"{path.stem}: {'failed' if code else 'ok'}, {count[1] if count else 0} tests, {seconds:.0f} s",
                  flush=True)
            if code or not count:
                failed = True
                print(log)
    print(f"{total} tests, {skipped} skipped, {'FAILED' if failed else 'all passed'}")
    return failed


if __name__ == "__main__":
    sys.exit(main())
