from __future__ import annotations

import base64
import struct
import unittest
import zlib

from hls_engine.png_itxt import PngItxtDecodeError, decode_png_itxt_segment


def png_chunk(kind: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(kind)
    crc = zlib.crc32(payload, crc) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)


def itxt_payload(index: int, text: bytes, *, compressed: bool = True) -> bytes:
    value = zlib.compress(text) if compressed else text
    return (
        f"payload-{index}".encode("ascii") + b"\x00"
        + bytes((1 if compressed else 0, 0))
        + b"\x00\x00" + value
    )


def make_png(ts: bytes, *, compressed: bool = True, split: int = 0) -> bytes:
    encoded = base64.b64encode(ts)
    pieces = [encoded] if not split else [encoded[:split], encoded[split:]]
    chunks = [
        png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)),
        png_chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00")),
    ]
    chunks.extend(
        png_chunk(b"iTXt", itxt_payload(i, piece, compressed=compressed))
        for i, piece in enumerate(pieces, 1)
    )
    chunks.append(png_chunk(b"IEND", b""))
    return b"\x89PNG\r\n\x1a\n" + b"".join(chunks)


class PngItxtDecoderTests(unittest.TestCase):
    def setUp(self) -> None:
        packet = bytearray(b"\xff" * 188)
        packet[0] = 0x47
        self.ts = bytes(packet) * 3

    def test_decodes_compressed_payload(self) -> None:
        self.assertEqual(decode_png_itxt_segment(make_png(self.ts)), self.ts)

    def test_decodes_uncompressed_payload(self) -> None:
        self.assertEqual(decode_png_itxt_segment(make_png(self.ts, compressed=False)), self.ts)

    def test_concatenates_ordered_payload_chunks(self) -> None:
        encoded = base64.b64encode(self.ts)
        split = len(encoded) // 2
        self.assertEqual(
            decode_png_itxt_segment(make_png(self.ts, split=split)),
            self.ts,
        )

    def test_rejects_crc_corruption(self) -> None:
        raw = bytearray(make_png(self.ts))
        raw[40] ^= 0x01
        with self.assertRaisesRegex(PngItxtDecodeError, "crc"):
            decode_png_itxt_segment(raw)

    def test_rejects_missing_png_signature(self) -> None:
        with self.assertRaisesRegex(PngItxtDecodeError, "signature"):
            decode_png_itxt_segment(b"not-png")

    def test_rejects_non_aligned_ts(self) -> None:
        with self.assertRaisesRegex(PngItxtDecodeError, "188-byte"):
            decode_png_itxt_segment(make_png(self.ts + b"x"))

    def test_rejects_invalid_ts_sync(self) -> None:
        bad = bytearray(self.ts)
        bad[188] = 0x00
        with self.assertRaisesRegex(PngItxtDecodeError, "sync"):
            decode_png_itxt_segment(make_png(bytes(bad)))

    def test_rejects_payload_index_gap(self) -> None:
        encoded = base64.b64encode(self.ts)
        png = (
            b"\x89PNG\r\n\x1a\n"
            + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + png_chunk(b"iTXt", itxt_payload(1, encoded[:len(encoded)//2]))
            + png_chunk(b"iTXt", itxt_payload(3, encoded[len(encoded)//2:]))
            + png_chunk(b"IEND", b"")
        )
        with self.assertRaisesRegex(PngItxtDecodeError, "index-gap"):
            decode_png_itxt_segment(png)


if __name__ == "__main__":
    unittest.main()
