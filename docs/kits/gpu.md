# ArtGpu

Adreno 850 v2 and its power processor. It is built on ArtCore and ArtPower.

| File | Content |
| --- | --- |
| `GmuImage.c` | firmware file of the GMU |
| `GmuPower.c` | voltage and bandwidth tables |
| `Gmu.c` | start and stop of the GMU |
| `GpuSmmu.c` | reset of the GPU's SMMU |
| `GpuSetup.c` | registers before the start |
| `Gpu.c` | command processor |

## Power processor

`kits/ArtGpu` starts and stops the GMU of Adreno 850 v2. This small processor turns the GX domain of the GPU on and off and votes for its clock, voltage and bandwidth. The next section covers the GPU itself. `Gmu.h` states the order of the calls and what the board does between them.

- `GmuImage.c` reads `gen81100_gmu.bin` and reports the memory that the board has to map. A record that is not understood, incomplete, overlapping or outside of that memory refuses the whole file. The kit does not authenticate the file.
- `GmuPower.c` builds the clock and bandwidth tables from the command database and from the clocks of one speed bin. Each clock gets the lowest listed voltage level that suffices. A level above the list is refused.
- `Gmu.c` loads the firmware, reads all of it back, starts the processor, hands over the tables and votes. The board sends the messages through a callback, for which the [Adreno HFI queues of UniXNU](https://github.com/UniXNU/AdrenoFirmware) are meant. An unknown result ends in a stop.
- An orderly stop lets the GMU drop its votes first. If any part of it fails, the processor is put into reset and its bus is halted. Memory may be unmapped only after the stop has been confirmed. If the GX domain is still on, as after a hang, the board turns it off with `art_gx_off` of ArtPower and stops again.
- The firmware keeps its state in memory from one start to the next. The kit clears that memory only before the first one.
- The protections BCL, CLX, ACD and TDCVS, which the vendor driver hands over to the GMU, are not covered. High levels are not safe without them. IFPC, which sleeps between frames, hardware scheduling and MALU are not covered either.
- The board also needs the SMMU contexts of the GMU and a call into the secure world before the first load. The vendor driver passes request `0xf` to `qcom_scm_kgsl_init_regs`, which is SCM service `0x28`, command `1` with this one value, and goes on if the secure world does not know the call.

The registers, waits, messages and vote formulas were compared with the `msm_kgsl` module of Madrid `OS4.0.37.0.XEOCNXM`, function by function and a second time independently. Its GMU firmware is the same as in `OS4.0.31.0.XEOCNXM` and passes the reader. The tables were also built from two sets of voltage and bandwidth records in the AOP image of that release, for all four speed bins of the Madrid device tree, and agreed with the Python model. Only a simulated GMU was used, and the real firmware has never run with this kit. Besides the parts that are not covered, the kit differs from the module in these points:

- It refuses a GMU that is not held in reset, reads back the firmware, confirms the reset and wakes the RSCC also after a sleep that was not confirmed.
- It takes the non-scheduling start of the module, which Linux and the A840 port of UniXNU also use. The module itself prefers hardware scheduling on this GPU.
- It never sends the average bandwidth to the GMU. The module first asks whether the firmware supports that, and its answer would end a session of the UniXNU queues, which take the value for an error. Without that support the module leaves the average to the CPU, and so does the kit.
- It casts one first vote with level and rate where the module casts two. It keeps the last level while it stops, where the module changes to its default.
- It is stricter about the bus and GX. Both halts must be acknowledged, and GX is checked while it is held and after an orderly stop.
- It leaves out the timer synchronization, the optional memory for the register bank of the GMU and the CX host interrupt. The bus timeout detection starts later, with the setup of the GPU.

## Start and commands

The same kit resets the SMMU of Adreno 850 v2, sets up the GPU and runs commands that a user space driver has built. It does not build commands itself, [NativeMetal](../native-metal.md) does. `Gpu.h` states the order of the calls and what the board does between them. The board supplies the two firmware files `gen81100_sqe.fw` and `gen81100_aqe.fw`, the memory and its address space, and has the secure world start `gen81100_zap.mbn`.

- `GpuSmmu.c` lets every stream fault, turns off all contexts and drops all translations. [ArmSmmu4K of UniXNU](https://github.com/UniXNU/ArmSmmu4K) expects this before it programs a context. It is needed each time after the `GPU_CX` domain was turned on.
- `GpuSetup.c` writes memory ranges, work arounds, clock gating and the 57 ranges of registers that commands from user space cannot reach, and reads the ranges back. It reads at run time which of the up to four slices exist and whether LPAC works.
- `Gpu.c` starts the command processor, leaves the secure mode and hands over commands in one ring. Every submission starts from a clean state and gets a number. Up to 16 can wait. Space in the ring is used again only after both threads of the command processor have read it.
- A hang, an error called GPC and the use of a missing part end everything until the next start. Errors of single commands are only recorded, as in the vendor driver. `art_gpu_inspect` collects the registers that tell why.
- All commands run in one address space. Page tables per process, preemption, LPAC, protected video, hardware scheduling and sleep between frames are not covered.

With slice masks of 1 to 15 and with and without LPAC, the setup makes the same register writes in the same order as the instructions of the `msm_kgsl` module of Madrid `OS4.0.37.0.XEOCNXM`, which were interpreted for this comparison. It also stores the same list of registers for the command processor. The packets were compared with the module word by word. The command processor in the tests is simulated, with two threads that run independently. The real firmware has never run with this kit, and neither the GPU nor its SMMU was ever used. The kit differs from the module in these points:

- It follows the start without the GMU scheduler, which is complete in the module but not used on this GPU. It sets the address of the second firmware file like the start with the scheduler, and like the A840 port of UniXNU, because the first one may need it.
- No addresses are set aside for protected video. The module reserves 4 GiB from `0xf0000000`, where NativeMetal places its buffers. Linux and the A840 port reserve nothing either.
- A clean state comes with every submission, where the module sends it only when the context changes. Like Linux and the A840 port, the kit first waits for the work before.
- The counter of the current limiter BCL, the system cache, performance counters and tracing are left out.
- It frees the ring by finished submissions. The module looks only at the position of one thread, but never has more than 15 submissions in the ring.
- The SMMU reset follows the rules of ArmSmmu4K, which refuses two bits that the vendor driver sets in `sCR2`.

Not verified are the values of the slices and of LPAC on this phone, whether the secure world keeps the zap shader while GX is off, whether the first firmware file needs the second one, and whether masked interrupts show up in the status.
