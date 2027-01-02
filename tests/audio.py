# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""A simulated ADSP with the services for audio (AudioReach) on the channel "adsp_apps".

It reads the description of a graph from the numbers alone, refuses nothing by itself
and raises Violation for everything that the public interface does not allow. Time
passes only in advance(), where samples move between memory and the simulated wires."""
from collections import namedtuple
import struct

from bridge import Violation
from test_qrtr import Router

ADSP, US, SERVICE, CLOCKS = 2, 3, 1, 2
(OPEN, PREPARE, START, STOP, CLOSE), SET = range(0x01001000, 0x01001005), 0x01001006
MAP, UNMAP, CLOCK_ON, CLOCK_OFF, STATE = 0x0100100c, 0x0100100d, 0x0100100f, 0x01001010, 0x01001021
WRITE, READ = 0x0400100a, 0x0400100b
MAPPED, CLOCKED_ON, CLOCKED_OFF, RESULT, STATE_IS = 0x02001001, 0x02001002, 0x02001003, 0x02001005, 0x02001007
WRITTEN, FILLED = 0x05001004, 0x05001005

Format = namedtuple("Format", "rate bits places")
Setting = namedtuple("Setting", "name words")
# Modules: name, most inputs and outputs
KINDS = {0x07001000: ("memory in", 0, 1), 0x07001001: ("memory out", 1, 0), 0x07001004: ("encoder", 1, 1),
         0x07001005: ("decoder", 1, 1), 0x07001015: ("converter", 1, 1),
         0x0700100a: ("i2s", 1, 0), 0x0700100b: ("i2s", 0, 1), 0x07001023: ("codec", 1, 0), 0x07001024: ("codec", 0, 1),
         0x0700117c: ("slots", 1, 0), 0x0700117d: ("slots", 0, 1)}
CODERS, INTERFACES = 2, 3        # what a container can do
# What can be set, and for which modules
SETTINGS = {0x08001008: ("coder", ("encoder", "decoder")), 0x0800100c: ("memory", ("memory in",)),
            0x08001017: ("wire", ("i2s", "codec", "slots")), 0x08001018: ("factor", ("i2s", "codec")),
            0x08001019: ("interface", ("i2s",)), 0x08001024: ("converter", ("converter",)),
            0x08001063: ("interface", ("codec",)), 0x08001176: ("power", ("codec",)),
            0x08001b11: ("interface", ("slots",)), 0x08001b2f: ("time", ("slots",))}
PLACES = {1: (3,), 2: (1, 2), 3: (1, 2, 3), 4: (1, 2, 4, 5), 5: (1, 2, 3, 4, 5), 6: (1, 2, 6, 3, 4, 5),
          8: (1, 2, 6, 3, 4, 5, 8, 9)}


def need(right, what):
    if not right:
        raise Violation(what)


def packet(source, target, token, opcode, *words, header=(0, 6), size=None, domains=(US, ADSP)):
    version, length = header
    count = 24 + 4*len(words) if size is None else size
    return struct.pack(f"<6I{len(words)}I", version | length << 4 | count << 8, domains[0] | domains[1] << 8, source,
                       target, token, opcode, *words)


class Words:
    """Numbers that are taken one after the other."""

    def __init__(self, data):
        self.data = data
        self.at = 0

    def take(self, layout="I"):
        values = struct.unpack_from("<" + layout, self.data, self.at)
        self.at += struct.calcsize("<" + layout)
        return values if len(values) > 1 else values[0]

    def end(self):
        rest = self.data[self.at:]
        need(len(rest) < 8 and not any(rest), f"{rest.hex()} after a value")


class Graph:
    def __init__(self, number, direction):
        self.number, self.direction = number, direction
        self.state = "open"
        self.modules = {}        # number: name, container
        self.settings = {}       # module, name: value
        self.links = {}          # module: next module
        self.buffers = []        # from us: token, port, handle, address, bytes
        self.chain = []
        self.current = None      # contents of the buffer that is played
        self.source = []         # its samples that are left
        self.frames = []         # converted samples that wait
        self.rates = None

    def setting(self, index, name):
        value = self.settings.get((self.chain[index], name))
        need(value is not None, f"{name} was never set")
        return value


def whole(value, bits):
    """One sample as if it had 32 bits."""
    return value << (32 - bits)


def convert(frame, source, target):
    """Another set of channels. Missing ones are made from the center or are silent."""
    if source == target:
        return frame
    by_place = dict(zip(source, frame))
    if 3 not in by_place:
        by_place[3] = (by_place[1] + by_place[2]) // 2
    by_place.setdefault(1, by_place[3])
    by_place.setdefault(2, by_place[3])
    return tuple(by_place.get(place, 0) for place in target)


class Rates:
    """Frames at another rate, on straight lines between those that come in."""

    def __init__(self, source, target):
        self.source, self.target, self.place = source, target, target
        self.last = None

    def push(self, frame):
        made, last = [], self.last or frame
        while self.place <= self.target:
            made.append(tuple(a + (b - a)*self.place // self.target for a, b in zip(last, frame)))
            self.place += self.source
        self.place -= self.target
        self.last = frame
        return made


class AudioService(Router):
    """ram has read(address, bytes) and write(address, data) for the addresses of the ADSP."""

    def __init__(self, device, size, ram):
        super().__init__(device, size)
        self.ram = ram
        self.restart()

    def restart(self):
        self.clear()
        self.ready = 0               # questions until the services are ready
        self.maps, self.graphs, self.clocks = {}, {}, {}
        self.handles = 0
        self.refuse, self.mute = {}, set()
        self.slow, self.held = set(), []  # opcodes that wait for resume(), and the commands
        self.log = []                # opcodes of the commands
        self.waiting = []            # packets without a free buffer of ours
        self.late = None             # a list keeps the returned buffers back
        self.keep = False            # closing a graph does not return its buffers
        self.now = 0
        self.wires = {}              # interface: samples that were played in the last millisecond
        self.sources = {}            # interface: function that makes the sample of a channel
        self.heard = {}              # interface: everything that was played

    # Packets

    def arrive(self, number, size, left, data):
        buffer = self.lent.get(number)
        need(buffer and not buffer[1] and size <= buffer[0] and not left, f"{size} bytes for buffer {number}")
        first, domains, source, target, token, opcode = struct.unpack("<6I", data[:24])
        need(first == 6 << 4 | size << 8 and len(data) == size and domains == (ADSP | US << 8), f"header {data[:24].hex()}")
        self.say(14, self.number, number)
        self.obey(source, target, token, opcode, data[24:])

    def read(self):
        super().read()
        self.flush()

    def push(self, *words, **options):
        self.waiting.append(packet(*words, **options))
        self.flush()

    def flush(self):
        while self.waiting and self.credits:
            self.send(self.waiting.pop(0))

    def obey(self, source, target, token, opcode, data):
        self.log.append(opcode)
        answer = target, source, token
        if opcode in self.mute:
            return
        if opcode in self.slow:
            self.held.append((source, target, token, opcode, data))
            return
        if opcode in self.refuse:
            self.push(*answer, RESULT, opcode, self.refuse[opcode])
            return
        if opcode in (WRITE, READ):
            self.take_buffer(answer, opcode, Words(data))
        elif opcode in (MAP, UNMAP):
            self.memory(answer, opcode, Words(data))
        else:
            need(struct.unpack("<4I", data[:16]) == (0, 0, 0, len(data) - 16), "place of the data")
            self.command(answer, opcode, self.blocks(data[16:]))

    @staticmethod
    def blocks(data):
        found = []
        while data:
            module, what, size, error = struct.unpack("<4I", data[:16])
            need(size and not size % 8 and not error and len(data) >= 16 + size, f"block {what:#x}")
            found.append((module, what, data[16:16 + size]))
            data = data[16 + size:]
        return found

    def command(self, answer, opcode, blocks):
        target, source, _ = answer
        if opcode in (CLOCK_ON, CLOCK_OFF):
            need((target, source) == (CLOCKS, CLOCKS), "ports of the clocks")
            ((module, what, data),) = blocks
            need((module, what) == (CLOCKS, 0x0800102c), "what the clocks get")
            words = Words(data)
            count, clock, *rest = words.take("5I" if opcode == CLOCK_ON else "2I")
            words.end()
            need(count == 1 and (clock in self.clocks) == (opcode == CLOCK_OFF), f"clock {clock}")
            if opcode == CLOCK_ON:
                need(rest[1:] == [1, 0], "kind of the clock")
                self.clocks[clock] = rest[0]
            else:
                del self.clocks[clock]
            self.push(*answer, CLOCKED_ON if opcode == CLOCK_ON else CLOCKED_OFF, 0, 0)
            return
        if opcode == SET and target != SERVICE:
            need(all(module == target for module, _, _ in blocks) and source >= 0x10000000, "set at another module")
        else:
            need((target, source) == (SERVICE, SERVICE), "ports of the graphs")
        if opcode == STATE:
            need(not blocks, "data of a question")
            self.ready -= self.ready > 0
            self.push(*answer, STATE_IS, int(not self.ready))
            return
        need(not self.ready, "the services are not ready")
        if opcode == OPEN:
            self.open(blocks)
        elif opcode == SET:
            need(blocks, "nothing to set")
            for module, what, data in blocks:
                self.set(module, what, Words(data))
        else:
            ((module, what, data),) = blocks
            words = Words(data)
            need((module, what, words.take()) == (SERVICE, 0x08001005, 1), "list of graphs")
            graph = self.graphs.get(words.take())
            words.end()
            need(graph, "graph is not open")
            {PREPARE: self.prepare, START: self.begin, STOP: self.halt, CLOSE: self.close}.get(opcode, self.unknown)(graph)
        self.push(*answer, RESULT, opcode, 0)

    def resume(self):
        self.slow, held, self.held = set(), self.held, []
        for command in held:
            self.log.pop(self.log.index(command[3]))
            self.obey(*command)

    def unknown(self, _):
        raise Violation("unknown command")

    # Graphs

    def open(self, blocks):
        need(all(module == SERVICE for module, _, _ in blocks), "description for somebody else")
        parts = {what: Words(data) for _, what, data in blocks}
        need(sorted(parts) == list(range(0x08001000, 0x08001005)) and len(blocks) == 5, "parts of the description")

        words = parts[0x08001001]
        need(words.take() == 1, "sub graphs")
        number, values = words.take(), self.properties(words)
        need(0x4000 <= number < 0x5000 and number not in self.graphs, f"sub graph {number:#x}")
        need(set(values) == {0x0800100e, 0x0800100f, 0x08001010} and values[0x0800100e] in (1, 2), "properties")
        need((values[0x0800100f], values[0x08001010]) in ((1, 2), (2, 1)), "direction and purpose")
        graph = Graph(number, "play" if values[0x0800100f] == 2 else "record")
        words.end()

        used = {module for other in self.graphs.values() for module in other.modules}
        boxes = {box for other in self.graphs.values() for _, box in other.modules.values()}
        words, containers = parts[0x08001000], {}
        for _ in range(words.take()):
            number, values = words.take(), self.properties(words)
            need(0x5000 <= number < 0x6000 and number not in boxes and number not in containers, f"container {number:#x}")
            need(set(values) == {0x08001011, 0x08001012, 0x08001013, 0x08001014} and values[0x08001014] == ADSP and
                 1024 <= values[0x08001013] <= 65536, "properties of a container")
            containers[number] = values[0x08001011], values[0x08001012]
        words.end()

        words = parts[0x08001002]
        for _ in range(words.take()):
            part, box, count = words.take("3I")
            need(part == graph.number and box in containers and count, "place of modules")
            for _ in range(count):
                kind, number = words.take("2I")
                need(kind in KINDS and 0x6000 <= number < 0x7000 and number not in used and number not in graph.modules,
                     f"module {number:#x}")
                graph.modules[number] = KINDS[kind][0], box
                device = KINDS[kind][0] in ("i2s", "codec", "slots")
                need(containers[box] == ((INTERFACES, 4) if device else (CODERS, 1)), "a module in the wrong container")
                graph.settings[number, "ports"] = KINDS[kind][1:]
        words.end()
        need({box for _, box in graph.modules.values()} == set(containers), "a container without modules")

        words, seen = parts[0x08001003], set()
        for _ in range(words.take()):
            number, *rest = words.take("6I")
            need(number in graph.modules and number not in seen, "ports of a module")
            need(rest == [1, 0x08001015, 8, *graph.settings[number, "ports"]], f"ports of {graph.modules[number]}")
            seen.add(number)
        words.end()
        need(seen == set(graph.modules), "a module without ports")

        words = parts[0x08001004]
        for _ in range(words.take()):
            source, out, target, into = words.take("4I")
            need(source in graph.modules and target in graph.modules and (out, into) == (1, 2), "connection")
            need(source not in graph.links and target not in graph.links.values(), "connected twice")
            graph.links[source] = target
        words.end()
        graph.chain = [(set(graph.modules) - set(graph.links.values())).pop()]
        while graph.chain[-1] in graph.links:
            graph.chain.append(graph.links[graph.chain[-1]])
        names = [graph.modules[number][0] for number in graph.chain]
        middle = ["decoder", "converter"] if graph.direction == "play" else ["converter", "encoder"]
        need(names[1:-1] == middle and len(names) == len(graph.modules), f"order {names}")
        need(names[0 if graph.direction == "play" else -1].startswith("memory"), f"ends {names}")
        self.graphs[graph.number] = graph

    @staticmethod
    def properties(words):
        found = {}
        for _ in range(words.take()):
            what, size = words.take("2I")
            if what == 0x08001011:
                need(size == 8 and words.take() == 1, "abilities")
            else:
                need(size == 4, "size of a property")
            need(what not in found, "property twice")
            found[what] = words.take()
        return found

    def set(self, module, what, words):
        graph = next((g for g in self.graphs.values() if module in g.modules), None)
        need(graph and graph.state == "open", f"module {module:#x} cannot be set")
        kind = graph.modules[module][0]
        name, kinds = SETTINGS.get(what, ("", ()))
        need(kind in kinds, f"{what:#x} for a {kind}")
        if name in ("coder", "memory"):
            need(words.take("2I") == (1, 0x09001000), "samples are not plain")
            size, rate = words.take(), words.take() if name == "memory" else None
            bits, low, width, point, order = words.take("5H")
            between = words.take("2H")[0] if name == "coder" else 1
            count = words.take("H")
            need((low, width, point, order) == (1, 16 if bits == 16 else 32, bits - 1, 1), "layout of a sample")
            need(size == 16 + count and bits in (16, 24, 32), "size of a format")
            places = words.take(f"{count}B") if count > 1 else (words.take("B"),)
            value = Format(rate, bits, places), between
        elif name == "converter":
            rate, bits, count = words.take("I2H")
            value = Format(rate, bits, words.take(f"{count}H") if count > 1 else (words.take("H"),))
        elif name == "wire":
            rate, bits, count, kind = words.take("I2HI")
            need(kind == 1, "samples are not plain")
            value = rate, bits, count
        else:
            value = {("interface", "i2s"): "2I2H", ("interface", "codec"): "3I", ("interface", "slots"): "4HI2H2I5H2B",
                     ("time", "slots"): "4I"}.get((name, kind), "I")
            value = words.take(value)
        words.end()
        graph.settings[module, name] = value

    def prepare(self, graph):
        need(graph.state == "open", f"prepared while {graph.state}")
        play = graph.direction == "play"
        device, converter, coder, memory = (3, 2, 1, 0) if play else (0, 1, 2, 3)
        kind = graph.modules[graph.chain[device]][0]
        rate, bits, count = graph.setting(device, "wire")
        place = graph.setting(device, "interface")
        if kind == "i2s":
            group, index, line, source = place
            need(1 <= line <= 4 and count <= 2 and source in (0, 1) and graph.setting(device, "factor") == 1, "I2S")
        elif kind == "codec":
            group, index, mask = place
            need(mask.bit_count() == count and graph.setting(device, "factor") == 1, "channels of a codec")
            need(graph.setting(device, "power") == 0, "power mode")
        else:
            (group, index, mode, shared, slots, total, width, lines, sync_rate, sync_source, sync, inverted, delay, bit_clock,
             *swapped) = place
            need(sync_rate == rate and slots.bit_count()*lines.bit_count() == count and not slots >> total and
                 bits <= width <= 32 and max(mode, sync, delay) <= 2 and max(shared, sync_source, inverted) <= 1 and
                 bit_clock == 1 - sync_source and swapped == [0, 0], "frames of the interface")
            need(graph.setting(device, "time") == (1000, 0, 1, 100000), "time of a frame")
        graph.interface = kind, group, index
        graph.wire = Format(rate, bits, PLACES[count])
        between = graph.setting(converter, "converter")
        coded, order = graph.setting(coder, "coder")
        if play:
            graph.memory, alternating = graph.setting(memory, "memory")
            need(alternating == 1 and order == 3, "order of the channels")
            need(between == graph.wire, f"{between} on a wire with {graph.wire}")
        else:
            graph.memory = between
            need(order == 1, "order of the channels")
        need(coded[1:] == graph.memory[1:] and graph.memory.places == PLACES.get(len(graph.memory.places)),
             f"{coded} in memory with {graph.memory}")
        need(all(other is graph or (other.interface, other.direction) != (graph.interface, graph.direction)
                 for other in self.graphs.values() if other.state != "open"), "interface is in use")
        rates = graph.memory.rate, graph.wire.rate
        graph.rates = Rates(*rates if play else rates[::-1])
        graph.width = (2 if graph.memory.bits == 16 else 4)*len(graph.memory.places)
        graph.state = "prepared"

    def begin(self, graph):
        need(graph.state == "prepared", f"started while {graph.state}")
        graph.state = "started"

    def halt(self, graph):
        need(graph.state == "started", f"stopped while {graph.state}")
        graph.state = "stopped"

    def close(self, graph):
        need(graph.state != "started", "closed while it runs")
        del self.graphs[graph.number]
        for buffer in graph.buffers:
            if not self.keep:
                self.give_back(graph, buffer, 0)

    # Memory

    def memory(self, answer, opcode, words):
        need(answer[:2] == (SERVICE, SERVICE), "ports of the memory")
        if opcode == UNMAP:
            handle = words.take()
            words.end()
            need(handle in self.maps, f"handle {handle}")
            need(not any(handle == buffer[2] for g in self.graphs.values() for buffer in g.buffers), "memory is in use")
            del self.maps[handle]
            self.push(*answer, RESULT, UNMAP, 0)
            return
        need(words.take("2HI") == (3, 1, 0), "kind of memory")
        low, high, size = words.take("3I")
        words.end()
        address = low | high << 32
        need(size and not (address | size) & 0xfff, f"{size:#x} bytes at {address:#x}")
        need(all(address + size <= at or at + length <= address for at, length in self.maps.values()), "mapped twice")
        self.handles += 0x11
        self.maps[self.handles] = address, size
        self.push(*answer, MAPPED, self.handles)

    def take_buffer(self, answer, opcode, words):
        target, source, token = answer
        graph = next((g for g in self.graphs.values() if target in g.modules), None)
        need(graph and graph.state == "started", "a buffer for a graph that does not run")
        end = 0 if graph.direction == "play" else 3
        need(target == graph.chain[end] and opcode == (READ if end else WRITE) and source >= 0x10000000, "kind of buffer")
        low, high, handle, size = words.take("4I")
        address = low | high << 32
        if opcode == WRITE:
            need(words.take("3I") == (0, 0, 0xff00), "time of a buffer")
        need(words.take("4I") == (0, 0, 0, 0), "data about the data")
        words.end()
        need(handle in self.maps, f"handle {handle}")
        at, length = self.maps[handle]
        need(at <= address and address + size <= at + length and size and not size % graph.width, "place of a buffer")
        need(all(address + size <= b[3] or b[3] + b[4] <= address for b in graph.buffers), "a buffer is used twice")
        graph.buffers.append((token, source, handle, address, size))

    def give_back(self, graph, buffer, filled):
        token, port, handle, address, _ = buffer
        place = address & 0xffffffff, address >> 32, handle
        module = graph.chain[0 if graph.direction == "play" else 3]
        if graph.direction == "play":
            words = module, port, token, WRITTEN, *place, 0, 0, 0, 0, 0
        else:
            words = module, port, token, FILLED, 0, *place, filled, 0, 0, 0, 0, 1, *[0]*5
        if self.late is None:
            self.push(*words)
        else:
            self.late.append(words)

    # Time

    def advance(self, ms=1):
        for _ in range(ms):
            self.wires = {}
            graphs = [g for g in self.graphs.values() if g.state == "started"]
            for graph in graphs:
                if graph.direction == "play":
                    frames = [self.play(graph) for _ in range(self.count(graph.wire.rate))]
                    self.wires[graph.interface] = frames
                    self.heard.setdefault(graph.interface, []).extend(frames)
            for graph in graphs:
                if graph.direction == "record":
                    self.record(graph)
            self.now += 1

    def count(self, rate):
        """Frames in this millisecond"""
        return (self.now + 1)*rate // 1000 - self.now*rate // 1000

    def samples(self, graph, data):
        bits, count = graph.memory.bits, len(graph.memory.places)
        values = struct.unpack(f"<{len(data)*count // graph.width}{'h' if bits == 16 else 'i'}", data)
        need(bits != 24 or all(-1 << 23 <= v < 1 << 23 for v in values), "more than 24 bits")
        return [tuple(whole(v, bits) for v in values[i:i + count]) for i in range(0, len(values), count)]

    def pull(self, graph):
        """The next frame from memory. Nothing means that no buffer is there."""
        if not graph.source:
            if not graph.buffers:
                return None
            graph.current = self.ram.read(*graph.buffers[0][3:])
            graph.source = self.samples(graph, graph.current)
        frame = graph.source.pop(0)
        if not graph.source:
            buffer = graph.buffers.pop(0)
            need(self.ram.read(*buffer[3:]) == graph.current, "a buffer was changed while it was played")
            self.give_back(graph, buffer, 0)
        return frame

    def play(self, graph):
        """One frame for the wire"""
        while not graph.frames:
            frame = self.pull(graph)
            if frame is None:
                return (0,)*len(graph.wire.places)
            graph.frames += graph.rates.push(convert(frame, graph.memory.places, graph.wire.places))
        return tuple(v >> (32 - graph.wire.bits) for v in graph.frames.pop(0))

    def record(self, graph):
        wire, memory = graph.wire, graph.memory
        source, played = self.sources.get(graph.interface), self.wires.get(graph.interface)
        first = self.now*wire.rate // 1000
        for i in range(self.count(wire.rate)):
            if source:
                frame = tuple(source(channel, first + i) for channel in range(len(wire.places)))
            else:
                frame = played[i] if played else (0,)*len(wire.places)
            frame = convert(tuple(whole(v, wire.bits) for v in frame), wire.places, memory.places)
            graph.frames += graph.rates.push(frame)
        while graph.buffers and len(graph.frames) >= graph.buffers[0][4] // graph.width:
            buffer = graph.buffers.pop(0)
            count = buffer[4] // graph.width
            frames, graph.frames = graph.frames[:count], graph.frames[count:]
            values = [v >> (32 - memory.bits) for frame in frames for v in frame]
            self.ram.write(buffer[3], struct.pack(f"<{len(values)}{'h' if memory.bits == 16 else 'i'}", *values))
            self.give_back(graph, buffer, buffer[4])
        # Without a buffer the oldest samples are lost.
        del graph.frames[:-memory.rate // 20]
