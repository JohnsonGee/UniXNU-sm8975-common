# Guide for agents and maintainers

This repository holds the drivers that every SM8975 board shares. Board facts belong to the device
repository, generic ARM and OS code to [UniXNU](https://github.com/UniXNU/UniXNU).

## Read first

| Task | Read |
| --- | --- |
| Any change | [docs/architecture.md](docs/architecture.md), [CONTRIBUTING.md](CONTRIBUTING.md) |
| A kit | its page in [docs/kits](docs/kits) and its header, which states the order of the calls |
| A test | [docs/testing.md](docs/testing.md) |
| What to do next | [docs/roadmap.md](docs/roadmap.md) |

## Rules

1. A kit includes only the kits that it is built on. `tools/check.py` has the list and refuses others.
2. No pin, rail, voltage, panel or memory address of a phone in `kits/`.
3. No allocation, no globals, no library calls. State lives in a struct of the caller.
4. Return failures. Do not retry what may have taken effect, and never report success that the hardware
   did not confirm.
5. Each register value needs a source: a public document, public kernel source or a comparison with the
   vendor module. Name it in the kit page. Copy no GPL code and no vendor code.
6. Every change of behavior comes with a test that fails without it.
7. Keep simulated and real results apart. Nothing is verified on a device until somebody did it and the
   release, the command and the log are written down.
8. Commit no firmware, no device dump and no decompiled vendor code.

Run `python3 tools/check.py` before every commit.