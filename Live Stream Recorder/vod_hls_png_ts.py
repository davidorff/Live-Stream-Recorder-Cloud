from __future__ import annotations

"""Strict PNG/iTXt transport decoder for native HLS VOD MPEG-TS fragments.

Only the observed payload-NNNN + compressed-zlib + Base64 carrier profile is
accepted. The returned MPEG-TS bytes are not rewritten in any way.
"""

import base64
import binascii
import hashlib
import re
import struct
import zlib
from pathlib import Path

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
TS_PACKET_SIZE = 188
PAYLOAD_TEXT_CHUNK_BYTES = 32768
MAX_PNG_FILE_BYTES = 64 * 1024 * 1024
MAX_PNG_CHUNKS = 8192
MAX_ITXT_CHUNKS = 4096
MAX_PAYLOAD_TEXT_BYTES = 64 * 1024 * 1024
MAX_TS_BYTES = 48 * 1024 * 1024
_PAYLOAD_KEYWORD = re.compile(rb"payload-([0-9]{4})\Z")


class PngItxtTsError(ValueError):
    """The PNG/iTXt carrier or its restored MPEG-TS payload is invalid."""


def _read_cstring(data: bytes, offset: int, reason: str) -> tuple[bytes, int]:
    end = data.find(b"\x00", offset)
    if end < 0:
        raise PngItxtTsError(reason)
    return data[offset:end], end + 1


def _decode_payload_itxt(chunk_data: bytes) -> tuple[int, bytes]:
    keyword, offset = _read_cstring(
        chunk_data, 0, "png-itxt-keyword-terminator-missing"
    )
    match = _PAYLOAD_KEYWORD.fullmatch(keyword)
    if not match:
        raise PngItxtTsError("png-itxt-non-payload-keyword")

    if offset + 2 > len(chunk_data):
        raise PngItxtTsError("png-itxt-compression-header-truncated")
    compression_flag = chunk_data[offset]
    compression_method = chunk_data[offset + 1]
    offset += 2
    if compression_flag != 1:
        raise PngItxtTsError("png-itxt-compression-flag-must-be-one")
    if compression_method != 0:
        raise PngItxtTsError("png-itxt-compression-method-unsupported")

    _language, offset = _read_cstring(
        chunk_data, offset, "png-itxt-language-terminator-missing"
    )
    _translated, offset = _read_cstring(
        chunk_data, offset, "png-itxt-translated-keyword-terminator-missing"
    )
    compressed_text = chunk_data[offset:]
    if not compressed_text:
        raise PngItxtTsError("png-itxt-compressed-payload-empty")

    try:
        inflater = zlib.decompressobj()
        text = inflater.decompress(compressed_text, MAX_PAYLOAD_TEXT_BYTES + 1)
    except zlib.error as exc:
        raise PngItxtTsError("png-itxt-zlib-invalid") from exc
    if len(text) > MAX_PAYLOAD_TEXT_BYTES or inflater.unconsumed_tail:
        raise PngItxtTsError("png-itxt-inflated-payload-exceeds-limit")
    if not inflater.eof or inflater.unused_data:
        raise PngItxtTsError("png-itxt-zlib-stream-incomplete-or-trailing-data")
    if not text:
        raise PngItxtTsError("png-itxt-inflated-payload-empty")
    if not text.isascii():
        raise PngItxtTsError("png-itxt-payload-is-not-ascii-base64")
    return int(match.group(1)), text


def decode_png_itxt_ts_bytes(png_bytes: bytes) -> bytes:
    """Restore one PNG-wrapped TS fragment and validate strict carrier framing."""
    raw = bytes(png_bytes)
    if not raw or len(raw) > MAX_PNG_FILE_BYTES:
        raise PngItxtTsError("png-file-size-out-of-range")
    if not raw.startswith(PNG_SIGNATURE):
        raise PngItxtTsError("png-signature-invalid")

    offset = len(PNG_SIGNATURE)
    chunk_count = 0
    itxt_count = 0
    saw_ihdr = False
    saw_idat = False
    idat_ended = False
    saw_plte = False
    saw_iend = False
    payload_texts: list[bytes] = []

    while offset < len(raw):
        if saw_iend:
            raise PngItxtTsError("png-trailing-data-after-iend")
        if len(raw) - offset < 12:
            raise PngItxtTsError("png-chunk-header-or-crc-truncated")

        chunk_count += 1
        if chunk_count > MAX_PNG_CHUNKS:
            raise PngItxtTsError("png-chunk-count-exceeds-limit")

        length = struct.unpack_from(">I", raw, offset)[0]
        kind = raw[offset + 4:offset + 8]
        if len(kind) != 4 or any(
            not (65 <= value <= 90 or 97 <= value <= 122) for value in kind
        ):
            raise PngItxtTsError("png-chunk-type-invalid")
        data_start = offset + 8
        data_end = data_start + length
        chunk_end = data_end + 4
        if length > MAX_PNG_FILE_BYTES or chunk_end > len(raw):
            raise PngItxtTsError("png-chunk-length-out-of-bounds")

        chunk_data = raw[data_start:data_end]
        expected_crc = struct.unpack_from(">I", raw, data_end)[0]
        actual_crc = zlib.crc32(kind)
        actual_crc = zlib.crc32(chunk_data, actual_crc) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise PngItxtTsError("png-chunk-crc-mismatch")

        if chunk_count == 1 and kind != b"IHDR":
            raise PngItxtTsError("png-ihdr-not-first")
        if kind == b"IHDR":
            if saw_ihdr or chunk_count != 1 or length != 13:
                raise PngItxtTsError("png-ihdr-invalid")
            width, height, bit_depth, color_type, compression, filtering, interlace = (
                struct.unpack(">IIBBBBB", chunk_data)
            )
            valid_depths = {
                0: {1, 2, 4, 8, 16},
                2: {8, 16},
                3: {1, 2, 4, 8},
                4: {8, 16},
                6: {8, 16},
            }
            if (
                width < 1 or height < 1
                or bit_depth not in valid_depths.get(color_type, set())
                or compression != 0 or filtering != 0 or interlace not in (0, 1)
            ):
                raise PngItxtTsError("png-ihdr-fields-invalid")
            saw_ihdr = True
        elif kind == b"PLTE":
            if saw_plte or saw_idat or not length or length > 768 or length % 3:
                raise PngItxtTsError("png-plte-invalid")
            saw_plte = True
        elif kind == b"IDAT":
            if idat_ended:
                raise PngItxtTsError("png-idat-chunks-not-contiguous")
            if not length:
                raise PngItxtTsError("png-idat-empty")
            saw_idat = True
        else:
            if saw_idat:
                idat_ended = True
            if kind == b"iTXt":
                itxt_count += 1
                if itxt_count > MAX_ITXT_CHUNKS:
                    raise PngItxtTsError("png-itxt-count-exceeds-limit")
                index, text = _decode_payload_itxt(chunk_data)
                expected_index = len(payload_texts) + 1
                if index != expected_index:
                    if index in range(1, expected_index):
                        raise PngItxtTsError("png-itxt-payload-index-duplicate")
                    if index < expected_index:
                        raise PngItxtTsError("png-itxt-payload-index-out-of-order")
                    raise PngItxtTsError("png-itxt-payload-index-gap")
                if payload_texts and len(payload_texts[-1]) != PAYLOAD_TEXT_CHUNK_BYTES:
                    raise PngItxtTsError("png-itxt-nonfinal-payload-size-invalid")
                if len(text) > PAYLOAD_TEXT_CHUNK_BYTES:
                    raise PngItxtTsError("png-itxt-payload-text-chunk-too-large")
                payload_texts.append(text)
            elif kind == b"IEND":
                if length != 0:
                    raise PngItxtTsError("png-iend-not-empty")
                if not saw_idat:
                    raise PngItxtTsError("png-idat-missing")
                saw_iend = True
                offset = chunk_end
                if offset != len(raw):
                    raise PngItxtTsError("png-trailing-data-after-iend")
                break
            elif (kind[0] & 0x20) == 0 and kind != b"IHDR":
                raise PngItxtTsError("png-unknown-critical-chunk")
        offset = chunk_end

    if not saw_ihdr or not saw_idat or not saw_iend:
        raise PngItxtTsError("png-required-ihdr-idat-iend-missing")
    if not payload_texts:
        raise PngItxtTsError("png-itxt-payloads-missing")
    if not 1 <= len(payload_texts[-1]) <= PAYLOAD_TEXT_CHUNK_BYTES:
        raise PngItxtTsError("png-itxt-final-payload-size-invalid")

    encoded = b"".join(payload_texts)
    if not encoded or len(encoded) > MAX_PAYLOAD_TEXT_BYTES or len(encoded) % 4:
        raise PngItxtTsError("png-itxt-base64-size-invalid")
    try:
        ts_bytes = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise PngItxtTsError("png-itxt-base64-invalid") from exc

    if not ts_bytes or len(ts_bytes) > MAX_TS_BYTES:
        raise PngItxtTsError("png-itxt-restored-ts-size-out-of-range")
    if len(ts_bytes) < TS_PACKET_SIZE * 5 or len(ts_bytes) % TS_PACKET_SIZE:
        raise PngItxtTsError("png-itxt-restored-ts-not-188-byte-aligned")
    if any(ts_bytes[index] != 0x47 for index in range(0, len(ts_bytes), TS_PACKET_SIZE)):
        raise PngItxtTsError("png-itxt-restored-ts-sync-byte-invalid")
    return ts_bytes


def is_png_itxt_ts_file(path: Path) -> bool:
    """Return whether the file starts with the exact PNG signature."""
    try:
        with Path(path).open("rb") as stream:
            return stream.read(len(PNG_SIGNATURE)) == PNG_SIGNATURE
    except OSError:
        return False


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_png_file_limited(source: Path) -> bytes:
    """Read a PNG carrier only after stat and bounded-read checks."""
    source = Path(source)
    try:
        size = source.stat().st_size
    except OSError as exc:
        raise PngItxtTsError("png-file-stat-failed") from exc
    if size <= 0 or size > MAX_PNG_FILE_BYTES:
        raise PngItxtTsError("png-file-size-out-of-range")
    try:
        with source.open("rb") as stream:
            raw = stream.read(MAX_PNG_FILE_BYTES + 1)
    except OSError as exc:
        raise PngItxtTsError("png-file-read-failed") from exc
    if len(raw) != size or len(raw) > MAX_PNG_FILE_BYTES:
        raise PngItxtTsError("png-file-size-changed-or-exceeds-limit")
    return raw


def png_itxt_structure_diagnostics(source: Path) -> dict:
    """Return bounded PNG/iTXt metadata without exposing or interpreting payload bytes."""
    try:
        raw = _read_png_file_limited(Path(source))
    except (OSError, PngItxtTsError) as exc:
        return {"readable": False, "reason": type(exc).__name__}
    if not raw.startswith(PNG_SIGNATURE):
        return {"readable": True, "png_signature": False, "reason": "png-signature-invalid"}
    offset = len(PNG_SIGNATURE)
    chunk_count = 0
    chunk_types: dict[str, int] = {}
    itxt_count = payload_keyword_count = other_itxt_count = 0
    itxt_flags: set[int] = set()
    itxt_methods: set[int] = set()
    crc_valid, saw_iend, reason = True, False, "ok"
    while offset < len(raw):
        if chunk_count >= MAX_PNG_CHUNKS or len(raw) - offset < 12:
            reason = "chunk-limit-or-header-truncated"
            break
        length = struct.unpack_from(">I", raw, offset)[0]
        kind = raw[offset + 4:offset + 8]
        data_start, data_end = offset + 8, offset + 8 + length
        chunk_end = data_end + 4
        if length > MAX_PNG_FILE_BYTES or chunk_end > len(raw):
            reason = "chunk-length-out-of-bounds"
            break
        chunk_count += 1
        kind_name = kind.decode("ascii", "replace")
        chunk_types[kind_name] = chunk_types.get(kind_name, 0) + 1
        payload = raw[data_start:data_end]
        expected_crc = struct.unpack_from(">I", raw, data_end)[0]
        actual_crc = zlib.crc32(kind)
        actual_crc = zlib.crc32(payload, actual_crc) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            crc_valid = False
        if kind == b"iTXt":
            itxt_count += 1
            nul = payload.find(b"\x00")
            keyword = payload[:nul] if nul >= 0 else b""
            if _PAYLOAD_KEYWORD.fullmatch(keyword):
                payload_keyword_count += 1
            else:
                other_itxt_count += 1
            if nul >= 0 and nul + 3 <= len(payload):
                itxt_flags.add(int(payload[nul + 1]))
                itxt_methods.add(int(payload[nul + 2]))
        if kind == b"IEND":
            saw_iend = length == 0 and chunk_end == len(raw)
            offset = chunk_end
            break
        offset = chunk_end
    return {
        "readable": True, "png_signature": True, "chunk_count": chunk_count,
        "chunk_types": {key: chunk_types[key] for key in sorted(chunk_types)},
        "itxt_count": itxt_count, "payload_keyword_count": payload_keyword_count,
        "other_itxt_count": other_itxt_count,
        "itxt_compression_flags": sorted(itxt_flags),
        "itxt_compression_methods": sorted(itxt_methods),
        "crc_valid": crc_valid, "iend_valid": saw_iend, "reason": reason,
    }


def fragment_payload_sha256(path: Path) -> str:
    """Hash the normalized payload for duplicate detection without modifying inputs."""
    source = Path(path)
    if is_png_itxt_ts_file(source):
        return _sha256_bytes(decode_png_transport_ts_bytes(_read_png_file_limited(source)))
    digest = hashlib.sha256()
    with source.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def restore_png_itxt_ts_file(source: Path, destination: Path) -> dict:
    """Write a no-overwrite TS restoration beside the preserved PNG source."""
    source = Path(source)
    destination = Path(destination)
    png_bytes = _read_png_file_limited(source)
    ts_bytes = decode_png_itxt_ts_bytes(png_bytes)
    source_sha256 = _sha256_bytes(png_bytes)
    restored_sha256 = _sha256_bytes(ts_bytes)

    destination.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation prevents overwriting any earlier recovery evidence.
    with destination.open("xb") as output:
        output.write(ts_bytes)
        output.flush()
        import os
        os.fsync(output.fileno())

    verified = hashlib.sha256()
    with destination.open("rb") as restored:
        for block in iter(lambda: restored.read(1024 * 1024), b""):
            verified.update(block)
    if verified.hexdigest() != restored_sha256:
        # Keep the restoration artifact for diagnosis; never silently replace it.
        raise PngItxtTsError("png-itxt-restored-ts-sha256-mismatch")
    return {
        "source_path": str(source),
        "source_sha256": source_sha256,
        "restored_path": str(destination),
        "restored_sha256": restored_sha256,
        "restored_bytes": len(ts_bytes),
    }


# TIKTIKPX PNG-pixel carrier profile observed in finite HLS media responses.
_TIKTIKPX_MARKER = b"TIKTIKPX"
_MAX_PNG_PIXEL_BYTES = 64 * 1024 * 1024


def _decode_png_rgb_idat_pixels(png_bytes: bytes) -> tuple[bytes, int, int]:
    """Decode a bounded, non-interlaced 8-bit RGB PNG into its defiltered pixels.

    This deliberately implements only the RGB profile used by the TIKTIKPX
    transport. It verifies every PNG chunk CRC and the complete zlib stream;
    ordinary PNG decoding is never treated as media recovery.
    """
    raw = bytes(png_bytes)
    if not raw or len(raw) > MAX_PNG_FILE_BYTES:
        raise PngItxtTsError("tiktikpx-png-file-size-out-of-range")
    if not raw.startswith(PNG_SIGNATURE):
        raise PngItxtTsError("tiktikpx-png-signature-invalid")

    offset = len(PNG_SIGNATURE)
    chunk_count = 0
    width = height = bit_depth = color_type = None
    idat_parts: list[bytes] = []
    idat_bytes = 0
    saw_ihdr = saw_idat = saw_iend = idat_ended = False

    while offset < len(raw):
        if chunk_count >= MAX_PNG_CHUNKS or len(raw) - offset < 12:
            raise PngItxtTsError("tiktikpx-png-chunk-limit-or-header-truncated")
        chunk_length = struct.unpack_from(">I", raw, offset)[0]
        chunk_type = raw[offset + 4:offset + 8]
        data_start = offset + 8
        data_end = data_start + chunk_length
        chunk_end = data_end + 4
        if chunk_length > MAX_PNG_FILE_BYTES or chunk_end > len(raw):
            raise PngItxtTsError("tiktikpx-png-chunk-length-out-of-bounds")
        chunk_count += 1
        chunk_data = raw[data_start:data_end]
        expected_crc = struct.unpack_from(">I", raw, data_end)[0]
        actual_crc = zlib.crc32(chunk_type)
        actual_crc = zlib.crc32(chunk_data, actual_crc) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise PngItxtTsError("tiktikpx-png-chunk-crc-mismatch")

        if chunk_count == 1 and chunk_type != b"IHDR":
            raise PngItxtTsError("tiktikpx-png-ihdr-not-first")
        if chunk_type == b"IHDR":
            if saw_ihdr or chunk_count != 1 or chunk_length != 13:
                raise PngItxtTsError("tiktikpx-png-ihdr-invalid")
            width, height, bit_depth, color_type, compression, filtering, interlace = (
                struct.unpack(">IIBBBBB", chunk_data)
            )
            if (
                width < 1 or height < 1 or bit_depth != 8 or color_type != 2
                or compression != 0 or filtering != 0 or interlace != 0
            ):
                raise PngItxtTsError("tiktikpx-png-rgb8-noninterlaced-profile-required")
            stride = width * 3
            expected_scanline_bytes = height * (stride + 1)
            if (
                stride <= 0
                or expected_scanline_bytes > _MAX_PNG_PIXEL_BYTES
                or width > 16384
                or height > 65536
            ):
                raise PngItxtTsError("tiktikpx-png-pixel-size-out-of-range")
            saw_ihdr = True
        elif chunk_type == b"IDAT":
            if not saw_ihdr or idat_ended:
                raise PngItxtTsError("tiktikpx-png-idat-order-invalid")
            saw_idat = True
            idat_bytes += chunk_length
            if idat_bytes > MAX_PNG_FILE_BYTES:
                raise PngItxtTsError("tiktikpx-png-idat-size-out-of-range")
            idat_parts.append(chunk_data)
        elif chunk_type == b"IEND":
            if chunk_length != 0 or not saw_idat:
                raise PngItxtTsError("tiktikpx-png-iend-invalid")
            saw_iend = True
            offset = chunk_end
            if offset != len(raw):
                raise PngItxtTsError("tiktikpx-png-trailing-data-after-iend")
            break
        else:
            if saw_idat:
                idat_ended = True
            # The observed transport uses only IHDR, IDAT and IEND. Ancillary
            # metadata before IDAT is tolerated; unknown critical chunks are not.
            if not (chunk_type[0] & 0x20):
                raise PngItxtTsError("tiktikpx-png-unknown-critical-chunk")
        offset = chunk_end

    if not saw_ihdr or not saw_idat or not saw_iend:
        raise PngItxtTsError("tiktikpx-png-required-chunks-missing")
    stride = int(width) * 3
    expected_scanline_bytes = int(height) * (stride + 1)
    try:
        inflater = zlib.decompressobj()
        scanlines = inflater.decompress(b"".join(idat_parts), expected_scanline_bytes + 1)
    except zlib.error as exc:
        raise PngItxtTsError("tiktikpx-png-idat-zlib-invalid") from exc
    if (
        len(scanlines) != expected_scanline_bytes
        or len(scanlines) > _MAX_PNG_PIXEL_BYTES
        or not inflater.eof
        or inflater.unused_data
        or inflater.unconsumed_tail
    ):
        raise PngItxtTsError("tiktikpx-png-idat-inflated-size-or-stream-invalid")

    # TIKTIKPX commonly uses PNG filter None for every row. In that case,
    # copy scanline payloads in C-level slices rather than executing a Python
    # Paeth/Sub/Up operation for every pixel in a multi-gigabyte recording.
    filter_bytes = scanlines[::stride + 1]
    if filter_bytes.count(0) == int(height):
        pixels = bytearray(int(height) * stride)
        for row in range(int(height)):
            source_start = row * (stride + 1) + 1
            output_start = row * stride
            pixels[output_start:output_start + stride] = scanlines[source_start:source_start + stride]
        return bytes(pixels), int(width), int(height)

    pixels = bytearray(int(height) * stride)
    for row in range(int(height)):
        row_start = row * (stride + 1)
        filter_type = scanlines[row_start]
        source_start = row_start + 1
        output_start = row * stride
        previous_start = (row - 1) * stride
        if filter_type > 4:
            raise PngItxtTsError("tiktikpx-png-filter-type-invalid")
        for x in range(stride):
            value = scanlines[source_start + x]
            left = pixels[output_start + x - 3] if x >= 3 else 0
            above = pixels[previous_start + x] if row > 0 else 0
            upper_left = (
                pixels[previous_start + x - 3] if row > 0 and x >= 3 else 0
            )
            if filter_type == 0:
                predictor = 0
            elif filter_type == 1:
                predictor = left
            elif filter_type == 2:
                predictor = above
            elif filter_type == 3:
                predictor = (left + above) // 2
            else:
                estimate = left + above - upper_left
                distance_left = abs(estimate - left)
                distance_above = abs(estimate - above)
                distance_upper_left = abs(estimate - upper_left)
                if (
                    distance_left <= distance_above
                    and distance_left <= distance_upper_left
                ):
                    predictor = left
                elif distance_above <= distance_upper_left:
                    predictor = above
                else:
                    predictor = upper_left
            pixels[output_start + x] = (value + predictor) & 0xFF

    return bytes(pixels), int(width), int(height)


def _decode_png_rgb_idat_scanlines(png_bytes: bytes) -> tuple[bytes, int, int]:
    """Inflate and validate the bounded RGB8 PNG scanlines without Python defilter loops.

    TIKTIKPX writes its fixed marker at pixel byte offset 98,304 (row 64 of a
    512px RGB image), with that row using PNG filter None. The detector can
    therefore identify the carrier from the C-zlib-inflated scanline bytes;
    full PNG defiltering is reserved for the one actual TS restoration pass.
    """
    raw = bytes(png_bytes)
    if not raw or len(raw) > MAX_PNG_FILE_BYTES or not raw.startswith(PNG_SIGNATURE):
        raise PngItxtTsError("tiktikpx-png-signature-or-size-invalid")

    offset = len(PNG_SIGNATURE)
    chunk_count = 0
    width = height = None
    bit_depth = color_type = None
    idat_parts: list[bytes] = []
    idat_bytes = 0
    saw_ihdr = saw_idat = saw_iend = idat_ended = False

    while offset < len(raw):
        if chunk_count >= MAX_PNG_CHUNKS or len(raw) - offset < 12:
            raise PngItxtTsError("tiktikpx-png-chunk-limit-or-header-truncated")
        chunk_length = struct.unpack_from(">I", raw, offset)[0]
        chunk_type = raw[offset + 4:offset + 8]
        data_start = offset + 8
        data_end = data_start + chunk_length
        chunk_end = data_end + 4
        if chunk_length > MAX_PNG_FILE_BYTES or chunk_end > len(raw):
            raise PngItxtTsError("tiktikpx-png-chunk-length-out-of-bounds")
        chunk_count += 1
        chunk_data = raw[data_start:data_end]
        expected_crc = struct.unpack_from(">I", raw, data_end)[0]
        actual_crc = zlib.crc32(chunk_type)
        actual_crc = zlib.crc32(chunk_data, actual_crc) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise PngItxtTsError("tiktikpx-png-chunk-crc-mismatch")

        if chunk_count == 1 and chunk_type != b"IHDR":
            raise PngItxtTsError("tiktikpx-png-ihdr-not-first")
        if chunk_type == b"IHDR":
            if saw_ihdr or chunk_count != 1 or chunk_length != 13:
                raise PngItxtTsError("tiktikpx-png-ihdr-invalid")
            width, height, bit_depth, color_type, compression, filtering, interlace = (
                struct.unpack(">IIBBBBB", chunk_data)
            )
            if (
                width < 1 or height < 65 or bit_depth != 8 or color_type != 2
                or compression != 0 or filtering != 0 or interlace != 0
            ):
                raise PngItxtTsError("tiktikpx-png-rgb8-noninterlaced-profile-required")
            stride = width * 3
            expected_scanline_bytes = height * (stride + 1)
            if width > 16384 or height > 65536 or expected_scanline_bytes > _MAX_PNG_PIXEL_BYTES:
                raise PngItxtTsError("tiktikpx-png-pixel-size-out-of-range")
            saw_ihdr = True
        elif chunk_type == b"IDAT":
            if not saw_ihdr or idat_ended:
                raise PngItxtTsError("tiktikpx-png-idat-order-invalid")
            saw_idat = True
            idat_bytes += chunk_length
            if idat_bytes > MAX_PNG_FILE_BYTES:
                raise PngItxtTsError("tiktikpx-png-idat-size-out-of-range")
            idat_parts.append(chunk_data)
        elif chunk_type == b"IEND":
            if chunk_length != 0 or not saw_idat:
                raise PngItxtTsError("tiktikpx-png-iend-invalid")
            saw_iend = True
            offset = chunk_end
            if offset != len(raw):
                raise PngItxtTsError("tiktikpx-png-trailing-data-after-iend")
            break
        else:
            if saw_idat:
                idat_ended = True
            if not (chunk_type[0] & 0x20):
                raise PngItxtTsError("tiktikpx-png-unknown-critical-chunk")
        offset = chunk_end

    if not saw_ihdr or not saw_idat or not saw_iend:
        raise PngItxtTsError("tiktikpx-png-required-chunks-missing")
    stride = int(width) * 3
    expected_scanline_bytes = int(height) * (stride + 1)
    try:
        inflater = zlib.decompressobj()
        scanlines = inflater.decompress(b"".join(idat_parts), expected_scanline_bytes + 1)
    except zlib.error as exc:
        raise PngItxtTsError("tiktikpx-png-idat-zlib-invalid") from exc
    if (
        len(scanlines) != expected_scanline_bytes
        or not inflater.eof
        or inflater.unused_data
        or inflater.unconsumed_tail
    ):
        raise PngItxtTsError("tiktikpx-png-idat-inflated-size-or-stream-invalid")
    return bytes(scanlines), int(width), int(height)


def png_tiktikpx_structure_diagnostics(source: Path) -> dict:
    """Fast carrier preflight using the fixed row-64 TIKTIKPX marker.

    This performs PNG CRC and IDAT/zlib validation but avoids full PNG filter
    reversal. The actual TS restoration still reverses every scanline and checks
    all pixel padding, gzip integrity and TS packet cadence.
    """
    try:
        scanlines, width, height = _decode_png_rgb_idat_scanlines(
            _read_png_file_limited(Path(source))
        )
    except (OSError, PngItxtTsError) as exc:
        return {
            "readable": False,
            "reason": f"{type(exc).__name__}:{str(exc)[:120]}",
            "tiktikpx_marker_count": 0,
        }

    stride = width * 3
    marker_row = 64
    row_header = marker_row * (stride + 1)
    marker_start = row_header + 1
    # The observed profile anchors TIKTIKPX exactly at pixel byte 98,304:
    # 64 rows * (512 RGB pixels * 3 bytes). Its row filter is None.
    if width != 512 or row_header >= len(scanlines) or scanlines[row_header] != 0:
        return {
            "readable": True,
            "reason": "tiktikpx-fixed-marker-row-not-present",
            "tiktikpx_marker_count": 0,
            "width": width,
            "height": height,
        }
    marker_count = scanlines.count(_TIKTIKPX_MARKER)
    if scanlines[marker_start:marker_start + len(_TIKTIKPX_MARKER)] != _TIKTIKPX_MARKER:
        return {
            "readable": True,
            "reason": "tiktikpx-marker-not-found",
            "tiktikpx_marker_count": 0,
            "width": width,
            "height": height,
        }
    if marker_count != 1:
        return {
            "readable": True,
            "reason": "tiktikpx-marker-count-invalid",
            "tiktikpx_marker_count": marker_count,
            "width": width,
            "height": height,
        }

    length_offset = marker_start + len(_TIKTIKPX_MARKER)
    if length_offset + 4 > len(scanlines):
        payload_length = 0
        reason = "tiktikpx-length-field-truncated"
    else:
        payload_length = int.from_bytes(scanlines[length_offset:length_offset + 4], "big")
        payload_start = length_offset + 4
        payload_end_pixels = marker_row * stride + len(_TIKTIKPX_MARKER) + 4 + payload_length
        total_pixels = width * height * 3
        reason = "ok"
        if (
            payload_length < 18
            or payload_end_pixels > total_pixels
            or scanlines[payload_start:payload_start + 3] != b"\x1f\x8b\x08"
        ):
            reason = "tiktikpx-gzip-frame-invalid"
    return {
        "readable": True,
        "reason": reason,
        "tiktikpx_marker_count": marker_count,
        "tiktikpx_marker_offset": marker_row * stride,
        "tiktikpx_payload_bytes": payload_length,
        "tiktikpx_pixel_padding_bytes": (
            max(0, width * height * 3 - (marker_row * stride + 12 + payload_length))
            if payload_length else 0
        ),
        "width": width,
        "height": height,
        "full_pixel_defilter_deferred_to_restore": True,
    }


def decode_png_tiktikpx_ts_bytes(png_bytes: bytes) -> bytes:
    """Restore a TIKTIKPX PNG-pixel/gzip transport to its exact MPEG-TS bytes."""
    pixels, _width, _height = _decode_png_rgb_idat_pixels(bytes(png_bytes))
    marker_offset = pixels.find(_TIKTIKPX_MARKER)
    if marker_offset < 0 or pixels.find(
        _TIKTIKPX_MARKER, marker_offset + 1
    ) >= 0:
        raise PngItxtTsError("tiktikpx-pixel-marker-missing-or-ambiguous")
    frame_start = marker_offset + len(_TIKTIKPX_MARKER)
    if frame_start + 4 > len(pixels):
        raise PngItxtTsError("tiktikpx-payload-length-truncated")
    compressed_length = int.from_bytes(pixels[frame_start:frame_start + 4], "big")
    payload_start = frame_start + 4
    payload_end = payload_start + compressed_length
    if (
        compressed_length < 18
        or payload_end > len(pixels)
        or pixels[payload_start:payload_start + 3] != b"\x1f\x8b\x08"
    ):
        raise PngItxtTsError("tiktikpx-gzip-frame-invalid")
    if any(pixels[payload_end:]):
        raise PngItxtTsError("tiktikpx-pixel-padding-not-zero")

    try:
        inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
        ts_bytes = inflater.decompress(
            pixels[payload_start:payload_end], MAX_TS_BYTES + 1
        )
    except zlib.error as exc:
        raise PngItxtTsError("tiktikpx-gzip-payload-invalid") from exc
    if (
        not ts_bytes
        or len(ts_bytes) > MAX_TS_BYTES
        or len(ts_bytes) < TS_PACKET_SIZE * 5
        or len(ts_bytes) % TS_PACKET_SIZE
        or not inflater.eof
        or inflater.unused_data
        or inflater.unconsumed_tail
    ):
        raise PngItxtTsError("tiktikpx-restored-ts-size-or-gzip-invalid")
    if any(ts_bytes[index] != 0x47 for index in range(0, len(ts_bytes), TS_PACKET_SIZE)):
        raise PngItxtTsError("tiktikpx-restored-ts-sync-cadence-invalid")
    return bytes(ts_bytes)


def decode_png_transport_ts_bytes_with_kind(png_bytes: bytes) -> tuple[bytes, str]:
    """Decode a supported PNG HLS transport and return its verified carrier kind."""
    raw = bytes(png_bytes)
    if not raw.startswith(PNG_SIGNATURE):
        raise PngItxtTsError("png-transport-signature-invalid")
    try:
        return decode_png_itxt_ts_bytes(raw), "png-itxt-base64"
    except PngItxtTsError as itxt_error:
        try:
            return decode_png_tiktikpx_ts_bytes(raw), "tiktikpx-png-idat-gzip"
        except PngItxtTsError as pixel_error:
            raise PngItxtTsError(
                "png-transport-unknown:"
                f"itxt={str(itxt_error)[:100]};"
                f"tiktikpx={str(pixel_error)[:100]}"
            ) from pixel_error


def decode_png_transport_ts_bytes(png_bytes: bytes) -> bytes:
    """Decode either supported PNG HLS transport while failing closed on unknown PNGs."""
    restored, _transport_kind = decode_png_transport_ts_bytes_with_kind(png_bytes)
    return restored


def restore_png_transport_ts_file(source: Path, destination: Path) -> dict:
    """Restore a PNG transport to a separate, exclusive TS file; keep the PNG intact."""
    source = Path(source)
    destination = Path(destination)
    png_bytes = _read_png_file_limited(source)
    try:
        ts_bytes = decode_png_itxt_ts_bytes(png_bytes)
        transport_kind = "png-itxt-base64"
    except PngItxtTsError:
        ts_bytes = decode_png_tiktikpx_ts_bytes(png_bytes)
        transport_kind = "tiktikpx-png-idat-gzip"
    source_sha256 = _sha256_bytes(png_bytes)
    restored_sha256 = _sha256_bytes(ts_bytes)

    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as output:
        output.write(ts_bytes)
        output.flush()
        import os
        os.fsync(output.fileno())

    verified = hashlib.sha256()
    with destination.open("rb") as restored:
        for block in iter(lambda: restored.read(1024 * 1024), b""):
            verified.update(block)
    if verified.hexdigest() != restored_sha256:
        raise PngItxtTsError("png-transport-restored-ts-sha256-mismatch")
    return {
        "source_path": str(source),
        "source_sha256": source_sha256,
        "restored_path": str(destination),
        "restored_sha256": restored_sha256,
        "restored_bytes": len(ts_bytes),
        "transport_kind": transport_kind,
    }
