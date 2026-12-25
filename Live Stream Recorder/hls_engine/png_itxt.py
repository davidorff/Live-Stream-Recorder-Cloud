"""Bounded PNG/iTXt payload decoder for SoccerFull-style HLS media segments.

The decoded result is the original MPEG-TS byte stream. No timestamps or media
samples are synthesized or rewritten here.
"""
from __future__ import annotations

import base64
import binascii
import re
import struct
import zlib

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
TS_PACKET_SIZE = 188
MAX_PNG_BYTES = 64 * 1024 * 1024
MAX_PNG_CHUNKS = 8192
MAX_ITXT_CHUNKS = 4096
MAX_BASE64_BYTES = 96 * 1024 * 1024
MAX_TS_BYTES = 64 * 1024 * 1024
_PAYLOAD_KEY = re.compile(rb"payload-([0-9]{1,9})\Z")


class PngItxtDecodeError(ValueError):
    """The PNG/iTXt container or its recovered MPEG-TS payload is invalid."""


def _split_nul(data: bytes, start: int) -> tuple[bytes, int]:
    end = data.find(b"\x00", start)
    if end < 0:
        raise PngItxtDecodeError("itxt-null-terminator-missing")
    return data[start:end], end + 1


def _decode_itxt_chunk(data: bytes) -> tuple[bytes, bytes] | None:
    keyword, pos = _split_nul(data, 0)
    if pos + 2 > len(data):
        raise PngItxtDecodeError("itxt-header-truncated")
    compressed_flag = data[pos]
    compression_method = data[pos + 1]
    pos += 2
    if compressed_flag not in (0, 1):
        raise PngItxtDecodeError("itxt-compression-flag-invalid")
    if compression_method != 0:
        raise PngItxtDecodeError("itxt-compression-method-unsupported")
    _language, pos = _split_nul(data, pos)
    _translated_keyword, pos = _split_nul(data, pos)
    text = data[pos:]
    match = _PAYLOAD_KEY.fullmatch(keyword)
    if not match:
        return None
    if compressed_flag:
        try:
            inflater = zlib.decompressobj()
            decoded = inflater.decompress(text, MAX_BASE64_BYTES + 1)
            if len(decoded) > MAX_BASE64_BYTES or inflater.unconsumed_tail:
                raise PngItxtDecodeError("itxt-inflated-payload-exceeds-limit")
            tail = inflater.flush(MAX_BASE64_BYTES + 1 - len(decoded))
            decoded += tail
            if len(decoded) > MAX_BASE64_BYTES:
                raise PngItxtDecodeError("itxt-inflated-payload-exceeds-limit")
            if not inflater.eof or inflater.unused_data:
                raise PngItxtDecodeError("itxt-deflate-stream-incomplete-or-trailing-data")
            text = decoded
        except zlib.error as exc:
            raise PngItxtDecodeError("itxt-deflate-invalid") from exc
    try:
        text.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise PngItxtDecodeError("itxt-payload-not-valid-utf8") from exc
    return match.group(1), text


def decode_png_itxt_segment(png_bytes: bytes) -> bytes:
    """Decode one PNG/iTXt HLS segment and validate MPEG-TS packet framing."""
    raw = bytes(png_bytes)
    if not raw or len(raw) > MAX_PNG_BYTES:
        raise PngItxtDecodeError("png-size-out-of-range")
    if not raw.startswith(PNG_SIGNATURE):
        raise PngItxtDecodeError("png-signature-invalid")

    pos = len(PNG_SIGNATURE)
    chunk_count = 0
    itxt_count = 0
    saw_ihdr = False
    saw_iend = False
    payloads: dict[int, bytes] = {}

    while pos < len(raw):
        if len(raw) - pos < 12:
            raise PngItxtDecodeError("png-chunk-header-or-crc-truncated")
        chunk_count += 1
        if chunk_count > MAX_PNG_CHUNKS:
            raise PngItxtDecodeError("png-chunk-count-exceeds-limit")
        length = struct.unpack_from(">I", raw, pos)[0]
        chunk_type = raw[pos + 4:pos + 8]
        data_start = pos + 8
        data_end = data_start + length
        chunk_end = data_end + 4
        if length > MAX_PNG_BYTES or chunk_end > len(raw):
            raise PngItxtDecodeError("png-chunk-length-out-of-bounds")
        chunk_data = raw[data_start:data_end]
        expected_crc = struct.unpack_from(">I", raw, data_end)[0]
        actual_crc = zlib.crc32(chunk_type)
        actual_crc = zlib.crc32(chunk_data, actual_crc) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise PngItxtDecodeError("png-chunk-crc-mismatch")

        if chunk_count == 1 and chunk_type != b"IHDR":
            raise PngItxtDecodeError("png-ihdr-not-first")
        if chunk_type == b"IHDR":
            if saw_ihdr or chunk_count != 1 or length != 13:
                raise PngItxtDecodeError("png-ihdr-invalid")
            saw_ihdr = True
        elif chunk_type == b"iTXt":
            itxt_count += 1
            if itxt_count > MAX_ITXT_CHUNKS:
                raise PngItxtDecodeError("png-itxt-count-exceeds-limit")
            item = _decode_itxt_chunk(chunk_data)
            if item is not None:
                index_raw, payload = item
                index = int(index_raw)
                if index < 1 or index in payloads:
                    raise PngItxtDecodeError("itxt-payload-index-invalid-or-duplicate")
                payloads[index] = payload
        elif chunk_type == b"IEND":
            if length != 0:
                raise PngItxtDecodeError("png-iend-not-empty")
            saw_iend = True
            pos = chunk_end
            if pos != len(raw):
                raise PngItxtDecodeError("png-trailing-bytes-after-iend")
            break
        pos = chunk_end

    if not saw_ihdr or not saw_iend:
        raise PngItxtDecodeError("png-required-chunk-missing")
    if not payloads:
        raise PngItxtDecodeError("png-itxt-payloads-missing")
    indices = sorted(payloads)
    if indices != list(range(indices[0], indices[-1] + 1)):
        raise PngItxtDecodeError("itxt-payload-index-gap")
    if indices[0] != 1:
        raise PngItxtDecodeError("itxt-payload-index-must-start-at-one")

    encoded = b"".join(payloads[index] for index in indices)
    if not encoded or len(encoded) > MAX_BASE64_BYTES:
        raise PngItxtDecodeError("itxt-base64-size-out-of-range")
    try:
        ts_bytes = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise PngItxtDecodeError("itxt-base64-invalid") from exc
    if not ts_bytes or len(ts_bytes) > MAX_TS_BYTES:
        raise PngItxtDecodeError("decoded-ts-size-out-of-range")
    if len(ts_bytes) % TS_PACKET_SIZE:
        raise PngItxtDecodeError("decoded-ts-not-188-byte-aligned")
    if any(ts_bytes[offset] != 0x47 for offset in range(0, len(ts_bytes), TS_PACKET_SIZE)):
        raise PngItxtDecodeError("decoded-ts-sync-byte-invalid")
    return ts_bytes
