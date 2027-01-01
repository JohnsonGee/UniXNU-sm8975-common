# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Compile the platform description for a minimal board and convert it to the tree that the kernel reads."""
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]
UNIXNU = Path(os.environ.get("UNIXNU_DIR") or ROOT.parent / "UniXNU").resolve()
BOARD = """/dts-v1/;
/include/ "sm8975.dtsi"
/ {
    model = "Board";
    compatible = "example,board", "qcom,sm8975";
    memory@80000000 { device_type = "memory"; reg = <0 0x80000000 0 0x40000000>; };
};
"""


def unpack(blob, at=0):
    """Properties and children of an Apple device tree node, and the offset after it."""
    count, below = struct.unpack_from("<2I", blob, at)
    at += 8
    properties, children = {}, {}
    for _ in range(count):
        name, size = struct.unpack_from("<32sI", blob, at)
        properties[name.rstrip(b"\0").decode()] = blob[at + 36:at + 36 + size]
        at += 36 + (size + 3 & ~3)
    for _ in range(below):
        child, rows, at = unpack(blob, at)
        children[child.pop("name").rstrip(b"\0").decode()] = child, rows
    return properties, children, at


@unittest.skipUnless((UNIXNU / "scripts/unixnu").is_dir(), "set UNIXNU_DIR to a checkout of UniXNU")
class Platform(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.append(str(UNIXNU / "scripts"))
        from unixnu.devicetree import generate
        with tempfile.TemporaryDirectory() as folder:
            source, blob = Path(folder) / "board.dts", Path(folder) / "board.dtb"
            source.write_text(BOARD, "ascii")
            done = subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-i", ROOT / "dts", "-o", blob, source],
                                  capture_output=True, text=True)
            if done.returncode or done.stderr:
                raise AssertionError(done.stderr)
            tree = generate(blob, {})
        cls.root, cls.nodes, end = unpack(tree)
        assert end == len(tree)

    def test_processors(self):
        _, cpus = self.nodes["cpus"]
        self.assertEqual([struct.unpack("<I", cpu["reg"])[0] for cpu, _ in cpus.values()],
                         [0x300, 0x500, 0x700, 0x200, 0x400, 0x600, 0, 0x100])
        # The kernel starts on the first one and wakes the others through PSCI.
        self.assertEqual([cpu["state"] for cpu, _ in cpus.values()], [b"running\0"] + 7 * [b"waiting\0"])
        self.assertEqual({cpu["compatible"] for cpu, _ in cpus.values()}, {b"arm,armv8\0"})
        psci, _ = self.nodes["psci"]
        self.assertEqual((psci["compatible"], psci["method"]), (b"arm,psci-1.0\0", b"smc\0"))

    def test_time(self):
        _, cpus = self.nodes["cpus"]
        self.assertEqual({struct.unpack("<I", cpu["timebase-frequency"])[0] for cpu, _ in cpus.values()}, {19200000})

    def test_interrupts(self):
        """The only device of the platform is its interrupt controller."""
        window, devices = self.nodes["arm-io"]
        self.assertEqual(list(devices), ["intc"])
        base = struct.unpack("<3Q", window["ranges"])[1]
        controller, _ = devices["intc"]
        self.assertEqual(controller["compatible"], b"arm,gic-v3\0")
        distributor, size, redistributors, room = struct.unpack("<4Q", controller["reg"])
        self.assertEqual((base + distributor, size), (0x17000000, 0x10000))
        self.assertEqual(base + redistributors, 0x17080000)
        # One redistributor for each processor
        self.assertEqual(room, 8 * struct.unpack("<Q", controller["redistributor-stride"])[0])

    def test_profile(self):
        profile = tomllib.loads((ROOT / "soc.toml").read_text("utf8"))
        self.assertEqual((profile["schema_version"], profile["soc"]["name"]), (2, "SM8975"))
        known = {row["id"] for row in tomllib.loads((UNIXNU / "components.toml").read_text("utf8"))["component"]}
        self.assertLessEqual(set(profile["components"]["include"]), known)


if __name__ == "__main__":
    unittest.main()
