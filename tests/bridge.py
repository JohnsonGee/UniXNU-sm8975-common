# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run a kit in a sanitized process and serve its register accesses from Python."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "kits"
ONES = 0xffffffff
# The C library of Windows warns about scanf.
HOST_FLAGS = ["-D_CRT_SECURE_NO_WARNINGS"] if sys.platform == "win32" else []


class Violation(Exception):
    """The kit broke a rule of the simulated hardware."""


class Bridge(unittest.TestCase):
    source = harness = None
    device = kit = None

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        cls.exe = Path(folder.name) / "kit.exe"
        subprocess.run(["clang", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-fno-omit-frame-pointer",
                        "-fsanitize=address,undefined", "-fno-sanitize-recover=all", *HOST_FLAGS, f"-I{KIT}",
                        *(KIT / name for name in cls.source.split()), ROOT / "tests" / cls.harness, "-o", cls.exe],
                       check=True)

    def start(self, device):
        self.device = device
        self.kit = subprocess.Popen([self.exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self.stop, self.kit)
        return device

    def stop(self, kit):
        _, errors = kit.communicate()
        self.assertEqual((kit.returncode, errors.decode()), (0, ""))

    def call(self, op, *values):
        """Returns the numbers of the result line."""
        self.kit.stdin.write((op + "".join(f" {v:x}" for v in values) + "\n").encode())
        self.kit.stdin.flush()
        while True:
            words = self.kit.stdout.readline().split()
            if not words:
                self.fail(self.kit.stderr.read().decode())
            numbers = [int(w, 16) for w in words[1:]]
            if words[0] == b"=":
                return numbers
            if words[0] == b"r":
                self.kit.stdin.write(b"%x\n" % self.device.read(*numbers))
                self.kit.stdin.flush()
            elif words[0] == b"w":
                self.device.write(*numbers)
            elif words[0] == b"p":
                self.device.tick()
            else:
                self.notice(words[0], *numbers)
