"""AJP5 pairs each word with its pronunciation, preserving the AJP4 prefix rules."""
import _hermetic
import lzma
import struct
import unittest

from agentj import wake


class InterleavedDictionary(unittest.TestCase):
    def decode(self, records, *, word_bytes=6):
        header = struct.pack('>4sIIB', b'AJP5', 3, word_bytes, 2)
        return wake.decode_dictionary(lzma.compress(header + b'AA\0B\0' + records))

    def test_previous_and_earlier_rows(self):
        records = b'\x80A\x84\x01\x81B\x84\x02\x81C\x89\x02'
        self.assertEqual(self.decode(records), b'A AA\nAB B\nAC AA B\n')

    def test_word_size_and_pair_count_are_exact(self):
        records = b'\x80A\x84\x01\x81B\x84\x02\x81C\x89'
        for size, data in ((5, records), (7, records), (6, records[:-1]), (6, records + b'\x80D')):
            with self.subTest(size=size, records=data), self.assertRaises(ValueError):
                self.decode(data, word_bytes=size)

    def test_unavailable_reference_and_invalid_phone_are_rejected(self):
        for last in (b'\x8a', b'\x8d', b'\x84\x03'):
            with self.subTest(last=last), self.assertRaises(ValueError):
                self.decode(b'\x80A\x84\x01\x81B\x84\x02\x81C' + last)
