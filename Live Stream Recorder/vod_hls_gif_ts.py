from __future__ import annotations

"""Strict TIKTIKGF GIF-carried MPEG-TS fragment decoder.

The supported profile is a single-frame GIF whose palette red-channel values
are an escaped byte stream containing TIKTIKGF + a big-endian gzip length +
a gzip-compressed MPEG-TS fragment. Ordinary GIFs are rejected.
"""

import hashlib
import os
import struct
import zlib
from pathlib import Path

GIF_SIGNATURES = (b"GIF87a", b"GIF89a")
TIKTIKGF_MARKER = b"TIKTIKGF"
MAX_GIF_FILE_BYTES = 64 * 1024 * 1024
MAX_GIF_PIXEL_BYTES = 64 * 1024 * 1024
MAX_GIF_COMPRESSED_BYTES = 64 * 1024 * 1024
MAX_TS_BYTES = 48 * 1024 * 1024
TS_PACKET_SIZE = 188


class TiktikGifTsError(ValueError):
    """A GIF is not a valid, bounded TIKTIKGF MPEG-TS carrier."""


def _read_sub_blocks(data: bytes, offset: int, *, limit: int) -> tuple[bytes, int]:
    parts: list[bytes] = []
    total = 0
    while True:
        if offset >= len(data):
            raise TiktikGifTsError("gif-sub-block-terminator-missing")
        size = data[offset]
        offset += 1
        if size == 0:
            break
        end = offset + size
        if end > len(data):
            raise TiktikGifTsError("gif-sub-block-truncated")
        total += size
        if total > limit:
            raise TiktikGifTsError("gif-sub-block-data-exceeds-limit")
        parts.append(data[offset:end])
        offset = end
    return b"".join(parts), offset


def _decode_gif_lzw(data: bytes, minimum_code_size: int, expected_bytes: int) -> bytes:
    if minimum_code_size < 2 or minimum_code_size > 8:
        raise TiktikGifTsError("gif-lzw-minimum-code-size-invalid")
    if expected_bytes <= 0 or expected_bytes > MAX_GIF_PIXEL_BYTES:
        raise TiktikGifTsError("gif-image-pixel-size-out-of-range")

    clear_code = 1 << minimum_code_size
    end_code = clear_code + 1
    bit_offset = 0
    output = bytearray()

    def reset_table():
        table = [bytes((value,)) for value in range(clear_code)]
        table.extend((None, None))
        return table, end_code + 1, minimum_code_size + 1

    table, next_code, code_size = reset_table()
    previous = None
    saw_clear = False
    saw_end = False

    while bit_offset + code_size <= len(data) * 8:
        byte_offset = bit_offset >> 3
        shift = bit_offset & 7
        window = int.from_bytes(data[byte_offset:byte_offset + 3], "little")
        code = (window >> shift) & ((1 << code_size) - 1)
        bit_offset += code_size

        if code == clear_code:
            table, next_code, code_size = reset_table()
            previous = None
            saw_clear = True
            continue
        if code == end_code:
            saw_end = True
            break
        if not saw_clear:
            raise TiktikGifTsError("gif-lzw-stream-missing-clear-code")

        if code < next_code and code < len(table) and table[code] is not None:
            entry = table[code]
        elif code == next_code and previous is not None:
            entry = previous + previous[:1]
        else:
            raise TiktikGifTsError("gif-lzw-code-invalid")

        output.extend(entry)
        if len(output) > expected_bytes:
            raise TiktikGifTsError("gif-lzw-output-exceeds-image-size")

        if previous is not None and next_code < 4096:
            if next_code == len(table):
                table.append(previous + entry[:1])
            elif next_code < len(table):
                table[next_code] = previous + entry[:1]
            else:
                raise TiktikGifTsError("gif-lzw-dictionary-index-invalid")
            next_code += 1
            if next_code == (1 << code_size) and code_size < 12:
                code_size += 1

        previous = entry

    if not saw_end:
        raise TiktikGifTsError("gif-lzw-end-code-missing")
    if len(output) != expected_bytes:
        raise TiktikGifTsError("gif-lzw-image-byte-count-mismatch")
    return bytes(output)


def _gif_palette_pixels(raw: bytes) -> tuple[bytes, int, int]:
    if len(raw) < 13 or raw[:6] not in GIF_SIGNATURES:
        raise TiktikGifTsError("gif-signature-or-header-invalid")

    screen_width, screen_height, screen_flags, _background, _aspect = struct.unpack(
        "<HHBBB", raw[6:13]
    )
    if not screen_width or not screen_height:
        raise TiktikGifTsError("gif-logical-screen-size-invalid")

    offset = 13
    global_palette = None
    if screen_flags & 0x80:
        entries = 1 << ((screen_flags & 0x07) + 1)
        palette_end = offset + entries * 3
        if palette_end > len(raw):
            raise TiktikGifTsError("gif-global-color-table-truncated")
        global_palette = raw[offset:palette_end]
        offset = palette_end

    image_pixels = None
    image_width = image_height = 0
    image_count = 0
    saw_trailer = False

    while offset < len(raw):
        marker = raw[offset]
        offset += 1
        if marker == 0x21:
            if offset >= len(raw):
                raise TiktikGifTsError("gif-extension-label-missing")
            offset += 1
            _ignored, offset = _read_sub_blocks(
                raw, offset, limit=MAX_GIF_COMPRESSED_BYTES
            )
            continue

        if marker == 0x2C:
            image_count += 1
            if image_count != 1:
                raise TiktikGifTsError("gif-multiple-image-frames-unsupported")
            if offset + 9 > len(raw):
                raise TiktikGifTsError("gif-image-descriptor-truncated")
            left, top, image_width, image_height, image_flags = struct.unpack(
                "<HHHHB", raw[offset:offset + 9]
            )
            offset += 9
            if (
                left != 0 or top != 0
                or image_width != screen_width or image_height != screen_height
                or image_width <= 0 or image_height <= 0
                or image_width > 16384 or image_height > 65536
            ):
                raise TiktikGifTsError("gif-image-frame-must-cover-logical-screen")
            expected_bytes = image_width * image_height
            if expected_bytes > MAX_GIF_PIXEL_BYTES:
                raise TiktikGifTsError("gif-image-pixel-size-exceeds-limit")

            palette = global_palette
            if image_flags & 0x80:
                entries = 1 << ((image_flags & 0x07) + 1)
                palette_end = offset + entries * 3
                if palette_end > len(raw):
                    raise TiktikGifTsError("gif-local-color-table-truncated")
                palette = raw[offset:palette_end]
                offset = palette_end
            if palette is None or len(palette) < 6 or len(palette) % 3:
                raise TiktikGifTsError("gif-color-table-missing-or-invalid")

            if offset >= len(raw):
                raise TiktikGifTsError("gif-lzw-code-size-missing")
            minimum_code_size = raw[offset]
            offset += 1
            compressed, offset = _read_sub_blocks(
                raw, offset, limit=MAX_GIF_COMPRESSED_BYTES
            )
            indices = _decode_gif_lzw(
                compressed, minimum_code_size, expected_bytes
            )

            palette_entries = len(palette) // 3
            red = bytearray(expected_bytes)
            for index, color_index in enumerate(indices):
                if color_index >= palette_entries:
                    raise TiktikGifTsError("gif-palette-index-out-of-range")
                red[index] = palette[color_index * 3]

            if image_flags & 0x40:
                reordered = bytearray(expected_bytes)
                source_row = 0
                for start, step in ((0, 8), (4, 8), (2, 4), (1, 2)):
                    for target_row in range(start, image_height, step):
                        source_start = source_row * image_width
                        target_start = target_row * image_width
                        reordered[target_start:target_start + image_width] = red[
                            source_start:source_start + image_width
                        ]
                        source_row += 1
                if source_row != image_height:
                    raise TiktikGifTsError("gif-interlace-row-count-invalid")
                red = reordered
            image_pixels = bytes(red)
            continue

        if marker == 0x3B:
            saw_trailer = True
            if offset != len(raw):
                raise TiktikGifTsError("gif-trailing-bytes-after-trailer")
            break

        raise TiktikGifTsError("gif-block-marker-unsupported")

    if not saw_trailer or image_count != 1 or image_pixels is None:
        raise TiktikGifTsError("gif-complete-single-frame-required")
    return image_pixels, image_width, image_height


def decode_tiktikgf_gif_ts_bytes(gif_bytes: bytes) -> bytes:
    """Decode a single-frame TIKTIKGF GIF into its verified MPEG-TS payload."""
    raw = bytes(gif_bytes)
    if not raw or len(raw) > MAX_GIF_FILE_BYTES:
        raise TiktikGifTsError("gif-file-size-out-of-range")
    pixels, _width, _height = _gif_palette_pixels(raw)

    restored = bytearray()
    position = 0
    while position < len(pixels):
        value = pixels[position]
        if value != 0xFF:
            restored.append(value)
            position += 1
            continue
        if position + 1 >= len(pixels):
            restored.append(0xFF)
            position += 1
            continue
        following = pixels[position + 1]
        restored.append(0xFF if following == 0x01 else (0x31 if following == 0x02 else following))
        position += 2

    if restored.count(TIKTIKGF_MARKER) != 1:
        raise TiktikGifTsError("tiktikgf-marker-count-invalid")
    marker_offset = restored.find(TIKTIKGF_MARKER)
    length_offset = marker_offset + len(TIKTIKGF_MARKER)
    if length_offset + 4 > len(restored):
        raise TiktikGifTsError("tiktikgf-length-field-truncated")
    compressed_length = struct.unpack_from(">I", restored, length_offset)[0]
    payload_start = length_offset + 4
    payload_end = payload_start + compressed_length
    if (
        compressed_length < 18
        or compressed_length > MAX_GIF_COMPRESSED_BYTES
        or payload_end > len(restored)
    ):
        raise TiktikGifTsError("tiktikgf-gzip-length-out-of-range")
    compressed = bytes(restored[payload_start:payload_end])
    if not compressed.startswith(b"\x1f\x8b\x08"):
        raise TiktikGifTsError("tiktikgf-gzip-signature-invalid")
    if any(restored[payload_end:]):
        raise TiktikGifTsError("tiktikgf-pixel-padding-not-zero")

    try:
        inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
        ts_bytes = inflater.decompress(compressed, MAX_TS_BYTES + 1)
    except zlib.error as exc:
        raise TiktikGifTsError("tiktikgf-gzip-payload-invalid") from exc
    if (
        not ts_bytes
        or len(ts_bytes) > MAX_TS_BYTES
        or len(ts_bytes) < TS_PACKET_SIZE * 5
        or len(ts_bytes) % TS_PACKET_SIZE
        or not inflater.eof
        or inflater.unused_data
        or inflater.unconsumed_tail
    ):
        raise TiktikGifTsError("tiktikgf-restored-ts-size-or-gzip-invalid")
    if any(ts_bytes[index] != 0x47 for index in range(0, len(ts_bytes), TS_PACKET_SIZE)):
        raise TiktikGifTsError("tiktikgf-restored-ts-sync-cadence-invalid")
    return bytes(ts_bytes)


def restore_tiktikgf_gif_ts_file(source: Path, destination: Path) -> dict:
    """Write verified TS to a new exclusive path; retain the original GIF unchanged."""
    source = Path(source)
    destination = Path(destination)
    try:
        gif_bytes = source.read_bytes()
    except OSError as exc:
        raise TiktikGifTsError("tiktikgf-source-read-failed") from exc
    ts_bytes = decode_tiktikgf_gif_ts_bytes(gif_bytes)
    source_sha256 = hashlib.sha256(gif_bytes).hexdigest()
    restored_sha256 = hashlib.sha256(ts_bytes).hexdigest()

    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with destination.open("xb") as output:
            output.write(ts_bytes)
            output.flush()
            os.fsync(output.fileno())
    except OSError as exc:
        raise TiktikGifTsError("tiktikgf-restored-file-write-failed") from exc

    verified = hashlib.sha256()
    with destination.open("rb") as restored:
        for block in iter(lambda: restored.read(1024 * 1024), b""):
            verified.update(block)
    if verified.hexdigest() != restored_sha256:
        raise TiktikGifTsError("tiktikgf-restored-ts-sha256-mismatch")
    return {
        "source_path": str(source),
        "source_sha256": source_sha256,
        "restored_path": str(destination),
        "restored_sha256": restored_sha256,
        "restored_bytes": len(ts_bytes),
        "transport_kind": "tiktikgf-gif-palette-gzip",
    }
