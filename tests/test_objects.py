# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Build every kit for the kernel. The kits depend on nothing but themselves, not even on memset."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from bridge import KIT

WARNINGS = ["-Wall", "-Wextra", "-Werror", f"-I{KIT}"]


class Objects(unittest.TestCase):
    def test_symbols(self):
        sources = sorted(KIT.glob("*/*.c"))
        with tempfile.TemporaryDirectory() as folder:
            def symbols(source):
                target = Path(folder) / f"{source.parent.name}-{source.stem}.o"
                subprocess.run(["clang", "-target", "arm64e-apple-ios27.0", "-std=c11", "-Oz", "-mkernel", "-ffreestanding",
                                "-mgeneral-regs-only", "-fno-common", *WARNINGS, "-c", source, "-o", target], check=True)
                listing = subprocess.run(["llvm-nm", "-g", target], capture_output=True, text=True, check=True).stdout
                return [line.split()[-2:] for line in listing.splitlines()]
            with ThreadPoolExecutor(os.cpu_count()) as pool:
                found = dict(zip((source.name for source in sources), pool.map(symbols, sources)))
        defined = [name for rows in found.values() for kind, name in rows if kind != "U"]
        self.assertEqual(len(defined), len(set(defined)), "a name is defined twice")
        self.assertEqual({name for name in defined if not name.startswith("_art_")}, set())
        missing = {source: rest for source, rows in found.items()
                   if (rest := {name for kind, name in rows if kind == "U"} - set(defined))}
        self.assertEqual(missing, {})

    def test_headers(self):
        """Each header works on its own, in C and in C++."""
        for header in sorted(KIT.glob("*/*.h")):
            for language, standard in (("c", "c11"), ("c++", "c++17")):
                with self.subTest(header.name, language=language):
                    subprocess.run(["clang", f"-std={standard}", *WARNINGS, "-fsyntax-only", "-x", language, "-"], check=True,
                                   input=f'#include "{header.relative_to(KIT).as_posix()}"\n', text=True)

    def test_all_headers(self):
        """Board code may use any of the kits in one file, so no name of a type or constant is there twice."""
        every = "".join(f'#include "{header.relative_to(KIT).as_posix()}"\n' for header in sorted(KIT.glob("*/*.h")))
        subprocess.run(["clang", "-std=c11", *WARNINGS, "-fsyntax-only", "-x", "c", "-"], check=True, input=every, text=True)


if __name__ == "__main__":
    unittest.main()
