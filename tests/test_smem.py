# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the shared memory kit against a memory that other processors use as well."""
import random
import unittest

from remote import ADSP, ANY, LINE, MODEM, PAGE, PARTITION, US, Memory, RemoteBridge, align

POLLS = 5


class SmemTest(RemoteBridge):
    def attach(self, *arguments, opened=1, **options):
        device = self.start(Memory(*arguments, **options))
        self.assertEqual(self.call("o", POLLS, device.size), [opened])
        return device

    def find(self, host, item):
        ok, *found = self.call("f", host, item)
        return tuple(found) if ok else None

    def claim(self, host, item, size):
        ok, *found = self.call("c", host, item, size)
        return tuple(found) if ok else None

    def test_open(self):
        device = self.attach()
        for offset, value in ((0x5c, 11 << 16), (0x5c, 13 << 16), (0xc0, 0), (0xc0, 2), (0xcc, 1),
                              (device.table, 0), (device.table + 4, 0), (device.table + 4, 2)):
            old = device.get(offset)
            device.set(offset, value)
            self.assertEqual((self.call("o", POLLS, device.size), self.find(ADSP, 100)), ([0], None))
            device.set(offset, old)
        for size in (0, PAGE, device.size - 4, device.size - PAGE):
            self.assertEqual(self.call("o", POLLS, size), [0])
        self.assertEqual(self.call("o", POLLS, device.size), [1])
        self.assertEqual(device.writes, 0)

    def test_smallest(self):
        """The header and the table may share the first two pages."""
        class Tiny(Memory):
            size = 2*PAGE
        device = self.start(Tiny(hosts=()))
        self.assertEqual(self.call("o", POLLS, device.size), [1])
        self.assertEqual((self.find(ADSP, 100), self.find(ANY, 100)), (None, None))

    def test_full_table(self):
        device = self.attach(items=None)
        # The last entry for which the number of items still fits into the page.
        for count, opened in ((84, 1), (85, 0), (86, 0), (1 << 31, 0)):
            device.set(device.table + 8, count)
            self.assertEqual(self.call("o", POLLS, device.size), [opened])
        last = device.entry(83)
        for offset in range(0, 0x30, 4):
            device.set(last + offset, device.get(device.entry(1) + offset))
        device.set(device.entry(1), 0)
        device.set(device.table + 8, 84)
        place = device.allocate(ADSP, 100, 8)
        self.assertEqual((self.call("o", POLLS, device.size), self.find(ADSP, 100)), ([1], (place, 8)))

    def test_item_numbers(self):
        for given, items in ((480, 480), (None, 512), (0x50000 | 300, 300)):
            device = self.attach(items=given)
            for item in (items - 1, items):
                device.allocate(ADSP, item, 16)
            self.assertIsNotNone(self.find(ADSP, items - 1))
            self.assertIsNone(self.find(ADSP, items))
            self.assertIsNone(self.claim(ADSP, items, 16))
        # The low ones are fixed and never in a partition.
        device.allocate(ADSP, 7, 16)
        device.allocate(ADSP, 8, 16)
        self.assertEqual((self.find(ADSP, 7), self.find(ADSP, 8) is None, self.claim(ADSP, 7, 16)), (None, False, None))

    def test_find(self):
        device = self.attach()
        want = {}
        generator = random.Random(1)
        for item in range(20, 60):
            host, size = generator.choice((ADSP, MODEM, ANY)), generator.randrange(1, 60)
            want[host, item] = device.allocate(host, item, size, generator.random() < 0.5), size
        for item in range(19, 61):
            for host in (ADSP, MODEM, ANY):
                self.assertEqual(self.find(host, item), want.get((host, item)))
        self.assertEqual(device.writes, 0)

    def test_hosts(self):
        """A processor without a partition of its own uses the shared one."""
        device = self.attach(hosts=((ANY, ANY), (0, MODEM), (ADSP, 5), (29, 0)))
        places = {host: (device.allocate(host, 100, 8), 8) for host in (ANY, MODEM, 29)}
        for host in (ADSP, 5, 28, ANY):
            self.assertEqual(self.find(host, 100), places[ANY])
        self.assertEqual((self.find(MODEM, 100), self.find(29, 100)), (places[MODEM], places[29]))
        for host in (0, 30, 31, 0xfffd, 0xffff, 0x10001):
            self.assertIsNone(self.find(host, 100))
        device = self.attach(hosts=((0, MODEM),))
        device.allocate(MODEM, 100, 8)
        self.assertEqual((self.find(ADSP, 100), self.find(ANY, 100)), (None, None))

    def test_two_partitions(self):
        for second, lost, unused in (((0, ADSP), (ADSP,), 2), ((ANY, ANY), (ADSP, ANY), 1)):
            device = self.attach(hosts=((ADSP, 0), (ANY, ANY), second))
            for host in (ADSP, ANY):
                device.allocate(host, 100, 8)
                self.assertEqual(self.find(host, 100) is None, host in lost)
            # An entry without an address or a size does not count.
            for offset in (0, 4):
                old = device.get(device.entry(unused) + offset)
                device.set(device.entry(unused) + offset, 0)
                self.assertEqual((self.find(ADSP, 100) is None, self.find(ANY, 100) is None), (False, False))
                device.set(device.entry(unused) + offset, old)

    def test_damaged_partition(self):
        device = self.attach()
        device.allocate(ADSP, 100, 8)
        at, entry = device.places[ADSP, 0]
        size = device.extent
        good = self.find(ADSP, 100)
        for changes in ({at: PARTITION + 1}, {at + 4: ADSP << 16}, {at + 4: ADSP | 1 << 16}, {at + 8: size - 8},
                        {at + 0xc: 0x1c}, {at + 0xc: 0x3c}, {at + 0xc: size + 8}, {at + 0xc: size, at + 0x10: size - 8},
                        {at + 0x10: size + 8}, {entry: at + 8}, {entry: device.table + 8}, {entry: 0xfffffff8},
                        {entry + 4: size + 8}, {entry + 4: 0x18, at + 8: 0x18},
                        {entry + 4: device.table - at + 8, at + 8: device.table - at + 8},
                        {entry + 4: 0xfffffff8, at + 8: 0xfffffff8}):
            old = {offset: device.get(offset) for offset in changes}
            for offset, value in changes.items():
                device.set(offset, value)
            self.assertIsNone(self.find(ADSP, 100), changes)
            self.assertIsNone(self.claim(ADSP, 101, 8), changes)
            for offset, value in old.items():
                device.set(offset, value)
        self.assertEqual((self.find(ADSP, 100), device.owner, device.writes), (good, 0, 0))
        # One that reaches up to the table is whole.
        device.set(entry + 4, device.table - at)
        device.set(at + 8, device.table - at)
        device.set(at + 0x10, device.table - at)
        self.assertEqual(self.find(ADSP, 100), good)

    def test_unaligned_partition(self):
        device = self.attach()
        at, entry = device.places[ADSP, 0]
        device.allocate(ADSP, 100, 8)
        old = device.data[at:at + 0x400]
        for shift, found in ((4, False), (8, True), (12, False)):
            device.data[at + shift:at + shift + 0x400] = old
            device.set(entry, at + shift)
            self.assertEqual(self.find(ADSP, 100) is not None, found)

    def test_no_cached_items(self):
        device = self.attach()
        device.set(device.places[ADSP, 0][1] + 0x10, 0)
        self.assertIsNotNone(self.claim(ADSP, 100, 8))

    def test_empty_items(self):
        for cached in (False, True):
            device = self.attach()
            device.allocate(ADSP, 100, 0, cached)
            self.assertEqual((self.find(ADSP, 100), self.claim(ADSP, 100, 8)), (None, None))
            self.assertIsNotNone(self.claim(ADSP, 101, 8))

    def test_empty_partition(self):
        device = self.attach()
        at, entry = device.places[ADSP, 0]
        for size in (0x20, 0x28, 0x30):
            for offset in (entry + 4, at + 8, at + 0x10):
                device.set(offset, size)
            self.assertEqual((self.find(ADSP, 100), self.claim(ADSP, 100, 1), device.writes), (None, None, 0))

    def test_damaged_items(self):
        device = self.attach()
        at = device.place(ADSP)
        first, second = device.allocate(ADSP, 100, 24) - 0x10, device.allocate(ADSP, 101, 5) - 0x10
        good = self.find(ADSP, 101)
        self.assertEqual(good, (second + 0x10, 5))
        for offset, value, other in (
                (first, 100 << 16 | 0xa5a4, None), (first + 4, 28, None), (first + 4, 0x1000, None),
                (first + 4, 0xfffffff8, None), (first + 4, 56, None), (first + 8, 4 << 16, None),
                (first + 8, 0xfff8 << 16, None), (first + 8, 56 << 16, None),
                # The first one is still good here.
                (second, 101 << 16 | 0xa4a5, (first + 0x10, 24)), (second + 4, 16, (first + 0x10, 24)),
                (second + 4, 0, (first + 0x10, 24)), (second + 8, 8, (first + 0x10, 24)),
                (second + 8, 0xffff, (first + 0x10, 24)), (at + 0xc, second - at + 8, (first + 0x10, 24)),
                (at + 0xc, second - at + 0x10, (first + 0x10, 24))):
            old = device.get(offset)
            device.set(offset, value)
            self.assertEqual((self.find(ADSP, 100), self.find(ADSP, 101)), (other, None), (offset - at, value))
            self.assertIsNone(self.claim(ADSP, 101, 5))
            device.set(offset, old)
        self.assertEqual((self.find(ADSP, 101), device.owner, device.writes), (good, 0, 0))

    def test_padded_header(self):
        """The data may start later than the header ends."""
        device = self.attach()
        data = device.allocate(ADSP, 100, 32)
        device.allocate(ADSP, 101, 8)
        device.set(data - 0x10 + 4, 24)
        device.set(data - 0x10 + 8, 8 << 16 | 3)
        self.assertEqual((self.find(ADSP, 100), self.find(ADSP, 101)), ((data + 8, 21), (data + 48, 8)))

    def test_damaged_cached_items(self):
        device = self.attach()
        at, entry = device.places[ADSP, 0]
        first = device.allocate(ADSP, 100, 0x80, True)
        second = device.allocate(ADSP, 101, 0x7d, True)
        self.assertEqual((first, second), (at + 0x1000 - 2*LINE, at + 0x1000 - 4*LINE))
        good = self.find(ADSP, 100), self.find(ADSP, 101)
        self.assertEqual(good, ((first, 0x80), (second, 0x7d)))
        for offset, value, other in (
                (first + 0x80, 100 << 16 | 0xa5a4, None), (first + 0x84, 0x7c, None), (first + 0x84, 0xfffffff8, None),
                (first + 0x84, 0x188, None), (entry + 0x10, 0, None), (entry + 0x10, 0x84, None),
                (entry + 0x10, 0x1008, None), (entry + 0x10, 0xfffffff8, None),
                (at + 0x10, second + 8 - at, good[0]), (at + 0x10, second + 0x88 - at, good[0]),
                (second + 0x88, 0x80, good[0]), (second + 0x88, 0xffff, good[0])):
            old = device.get(offset)
            device.set(offset, value)
            self.assertEqual((self.find(ADSP, 100), self.find(ADSP, 101)), (other, None), (offset - at, value))
            device.set(offset, old)
        self.assertEqual((self.find(ADSP, 100), self.find(ADSP, 101)), good)

    def test_cache_lines(self):
        """A header takes whole lines, even if they are shorter than the header."""
        for line, header in ((8, 16), (16, 16), (24, 24), (64, 64), (0x1000, 0x1000)):
            class Lines(Memory):
                extent = 0x2000
            device = self.start(Lines(hosts=((ADSP, 0),)))
            at, entry = device.places[ADSP, 0]
            self.assertEqual(self.call("o", POLLS, device.size), [1])
            device.set(entry + 0x10, line)
            end = at + 0x2000 - header
            for i, word in enumerate((0xa5a5 | 100 << 16, 32, 2)):
                device.set(end + 4*i, word)
            device.set(at + 0x10, end - 32 - at)
            self.assertEqual(self.find(ADSP, 100), (end - 32, 30))

    def test_claim(self):
        device = self.attach()
        device.allocate(ADSP, 100, 12)
        at = device.place(ADSP)
        for item, size in ((200, 1), (201, 8), (202, 340), (203, 13)):
            free = device.get(at + 0xc)
            place = at + free + 0x10
            self.assertIsNone(self.find(ADSP, item))
            self.assertEqual(self.claim(ADSP, item, size), (place, size))
            self.assertEqual((self.find(ADSP, item), device.owner), ((place, size), 0))
            self.assertEqual([device.get(place - 0x10 + 4*i) for i in range(4)],
                             [item << 16 | 0xa5a5, align(size), align(size) - size, 0])
            # Once there it is only read, and no other size will do.
            writes = device.writes
            self.assertEqual(self.claim(ADSP, item, size), (place, size))
            self.assertEqual((self.claim(ADSP, item, size + 1), device.writes), (None, writes))
        self.assertEqual(self.claim(MODEM, 200, 4), (device.place(MODEM) + 0x30, 4))
        self.assertEqual(device.time, 0)

    def test_claim_cached(self):
        """An item that the other processor put at the end is not added again."""
        device = self.attach()
        place = device.allocate(ADSP, 200, 64, True)
        self.assertEqual((self.claim(ADSP, 200, 64), device.writes), ((place, 64), 0))

    def test_claim_until_full(self):
        device = self.attach()
        device.allocate(ADSP, 99, 0x100, True)
        at = device.place(ADSP)
        room = device.get(at + 0x10) - device.get(at + 0xc)
        for size in (0, room, room - 15, device.size - PAGE, device.size - PAGE + 1, 0xffffffff, 0xfffffff9):
            self.assertIsNone(self.claim(ADSP, 100, size))
        self.assertEqual(device.writes, 0)
        self.assertEqual(self.claim(ADSP, 100, room - 0x28 - 7), (at + 0x30, room - 0x2f))
        self.assertIsNone(self.claim(ADSP, 101, 9))
        self.assertIsNotNone(self.claim(ADSP, 102, 8))
        self.assertEqual(device.get(at + 0xc), device.get(at + 0x10))
        self.assertEqual((self.claim(ADSP, 103, 1), device.owner), (None, 0))

    def test_lock(self):
        for delay, done in ((1, True), (POLLS, True), (POLLS + 1, False), (None, False)):
            device = self.attach()
            device.owner, device.release = ADSP + 1, delay
            self.assertEqual(self.claim(ADSP, 200, 8) is not None, done)
            self.assertEqual(device.time, delay if done else POLLS)
            self.assertEqual(device.writes == 0, not done)
        device = self.attach()
        device.stuck = True
        self.assertEqual((self.claim(ADSP, 200, 8), device.owner), (None, US))

    def test_claim_race(self):
        """The other processor adds the item while we wait for the lock."""
        device = self.attach()
        device.owner, device.release = ADSP + 1, 2
        tick = device.tick
        place = []
        device.tick = lambda: (tick(), place or place.append(device.allocate(ADSP, 200, 8)))
        self.assertEqual((self.claim(ADSP, 200, 8), device.writes, device.owner), ((place[0], 8), 0, 0))

    def test_unlock(self):
        device = self.attach()
        for host in (ADSP, MODEM, 29):
            device.owner, device.dead = host + 1, {host}
            self.assertEqual((self.call("u", ADSP if host != ADSP else MODEM), device.owner), ([1], host + 1))
            self.assertEqual((self.call("u", host), device.owner), ([1], 0))
        device.owner, device.dead, device.stuck = ADSP + 1, {ADSP}, True
        self.assertEqual(self.call("u", ADSP), [0])
        for host in (0, 30, ANY):
            device.owner = host + 1 & 0xffffffff
            self.assertEqual(self.call("u", host), [0])
        self.assertEqual(device.writes, 0)


if __name__ == "__main__":
    unittest.main()
