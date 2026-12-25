from __future__ import annotations

"""Conservative helpers for continuing yt-dlp native HLS VOD after a confirmed HTTP 404.

This module does not download media and is not a replacement HLS engine. It only
parses one selected finite media playlist, creates a suffix playlist for the
existing yt-dlp m3u8:native downloader, and maps its local fragment indices
back to the original playlist.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Iterator
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
import hashlib
import json
import re
import secrets


class VodRecoveryError(ValueError):
    """The selected manifest cannot be continued without changing its semantics."""


@dataclass(frozen=True)
class MediaFragment:
    ordinal: int
    media_sequence: int
    kind: str
    uri: str
    absolute_uri: str
    tags: tuple[str, ...]
    byte_range: tuple[int, int] | None
    active_keys: tuple[str, ...]
    discontinuities_before: int


@dataclass(frozen=True)
class MediaPlaylist:
    source_url: str
    text: str
    header_lines: tuple[str, ...]
    media_sequence_base: int
    discontinuity_sequence_base: int
    map_fragment: MediaFragment | None
    media_fragments: tuple[MediaFragment, ...]
    endlist: bool
    playlist_type_vod: bool
    sha256: str

    @property
    def native_fragment_count(self) -> int:
        return len(self.media_fragments) + (1 if self.map_fragment else 0)

    @property
    def map_count(self) -> int:
        return 1 if self.map_fragment else 0

    def fragment(self, ordinal: int) -> MediaFragment | None:
        if self.map_fragment and self.map_fragment.ordinal == ordinal:
            return self.map_fragment
        for item in self.media_fragments:
            if item.ordinal == ordinal:
                return item
        return None


def _attributes(value: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for match in re.finditer(r'([A-Z0-9-]+)\s*=\s*("(?:[^"\\]|\\.)*"|[^,]*)', value, re.I):
        key = match.group(1).upper()
        raw = match.group(2).strip()
        if len(raw) >= 2 and raw[0] == raw[-1] == '"':
            raw = raw[1:-1]
        result[key] = raw
    return result


def _with_extra_query(uri: str, extra_query) -> str:
    if not extra_query:
        return uri
    if isinstance(extra_query, str):
        pairs = parse_qsl(extra_query.lstrip("?&"), keep_blank_values=True)
    elif isinstance(extra_query, dict):
        pairs = []
        for key, values in extra_query.items():
            if isinstance(values, (list, tuple)):
                pairs.extend((str(key), str(value)) for value in values)
            else:
                pairs.append((str(key), str(values)))
    else:
        raise VodRecoveryError("invalid-extra-segment-query")
    if not pairs:
        return uri
    parts = urlsplit(uri)
    remove = {key for key, _value in pairs}
    kept = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key not in remove]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(kept + pairs), parts.fragment))


def _same_origin(left: str, right: str) -> bool:
    try:
        a, b = urlsplit(left), urlsplit(right)
        default_a = 443 if a.scheme.lower() == "https" else 80
        default_b = 443 if b.scheme.lower() == "https" else 80
        return (
            a.scheme.lower() == b.scheme.lower()
            and (a.hostname or "").lower() == (b.hostname or "").lower()
            and (a.port or default_a) == (b.port or default_b)
        )
    except (TypeError, ValueError):
        return False


def _resolve_uri_with_scoped_query(base_url: str, reference: str, extra_query=None) -> str:
    absolute = urljoin(base_url, reference)
    # A query token belongs to the selected playlist origin. Never forward it
    # to an absolute URI hosted by another origin.
    if extra_query and _same_origin(base_url, absolute):
        absolute = _with_extra_query(absolute, extra_query)
    return absolute


def _absolute_uri_tag(line: str, base_url: str, extra_query=None) -> str:
    match = re.search(r'(?i)(\bURI\s*=\s*")([^"]+)(")', line)
    if not match:
        raise VodRecoveryError("uri-tag-without-quoted-uri")
    absolute = _resolve_uri_with_scoped_query(base_url, match.group(2), extra_query)
    if urlsplit(absolute).scheme.lower() not in {"http", "https"}:
        raise VodRecoveryError("uri-tag-has-unsupported-scheme")
    return line[:match.start(2)] + absolute + line[match.end(2):]


def _key_format(attrs: dict[str, str]) -> str:
    value = str(attrs.get("KEYFORMAT") or "identity").strip().lower()
    if value != "identity":
        raise VodRecoveryError("non-identity-hls-key-format-unsupported")
    return value


def _rewrite_byte_range(line: str, byte_range: tuple[int, int] | None) -> str:
    if byte_range is None:
        return line
    offset, length = byte_range
    return f"#EXT-X-BYTERANGE:{length}@{offset}"


def parse_media_playlist(text: str, source_url: str, *, extra_segment_query=None, extra_key_query=None) -> MediaPlaylist:
    """Parse only finite, single-rendition media playlists with unambiguous semantics."""
    if not isinstance(text, str) or len(text.encode("utf-8")) > 512 * 1024:
        raise VodRecoveryError("media-playlist-missing-or-too-large")
    if urlsplit(str(source_url or "")).scheme.lower() not in {"http", "https"}:
        raise VodRecoveryError("selected-media-playlist-url-invalid")

    raw_lines = [line.strip() for line in text.lstrip("\ufeff").splitlines()]
    lines = [line for line in raw_lines if line]
    if not lines or not any(line == "#EXTM3U" for line in lines[:4]):
        raise VodRecoveryError("invalid-m3u8-header")
    upper = "\n".join(lines).upper()

    forbidden = (
        "#EXT-X-STREAM-INF:", "#EXT-X-I-FRAME-STREAM-INF:", "#EXT-X-MEDIA:",
        "#EXT-X-SESSION-KEY:", "#EXT-X-PART:", "#EXT-X-PRELOAD-HINT:",
        "#EXT-X-RENDITION-REPORT:", "#EXT-X-SKIP:", "#EXT-X-SERVER-CONTROL:",
        "#EXT-X-DEFINE:", "#EXT-X-GAP", "#EXT-X-SESSION-DATA:",
    )
    if any(marker in upper for marker in forbidden):
        raise VodRecoveryError("playlist-contains-unsupported-hls-feature")
    if "#EXT-X-ENDLIST" not in upper and not re.search(
        r"(?im)^\s*#EXT-X-PLAYLIST-TYPE\s*:\s*VOD\s*$", text
    ):
        raise VodRecoveryError("playlist-is-not-finite-vod")

    media_sequence_base = 0
    discontinuity_sequence_base = 0
    sequence_cursor = 0
    map_fragment: MediaFragment | None = None
    media_fragments: list[MediaFragment] = []
    header_lines: list[str] = []
    pending_tags: list[str] = []
    active_keys: dict[str, str] = {}
    discontinuity_count = 0
    byte_range_offset = 0
    pending_byte_range: tuple[int, int] | None = None
    saw_media_uri = False
    saw_extinf = False
    saw_endlist = False
    saw_vod_type = False
    map_seen = False

    def key_snapshot() -> tuple[str, ...]:
        return tuple(active_keys[key] for key in sorted(active_keys))

    def resolve_tag_uri(tag: str, extra_query=None) -> str:
        return _absolute_uri_tag(tag, source_url, extra_query)

    for line in lines:
        if line == "#EXTM3U":
            if not header_lines:
                header_lines.append(line)
            continue

        if line.startswith("#"):
            tag_name = line.split(":", 1)[0].upper()

            if tag_name == "#EXT-X-ENDLIST":
                saw_endlist = True
                continue
            if tag_name == "#EXT-X-PLAYLIST-TYPE":
                saw_vod_type = line.split(":", 1)[1].strip().upper() == "VOD"
                header_lines.append(line)
                continue
            if tag_name == "#EXT-X-MEDIA-SEQUENCE":
                try:
                    media_sequence_base = int(line.split(":", 1)[1].strip())
                except (ValueError, IndexError):
                    raise VodRecoveryError("invalid-media-sequence")
                if media_sequence_base < 0:
                    raise VodRecoveryError("negative-media-sequence")
                sequence_cursor = media_sequence_base
                # yt-dlp HlsFD counts EXT-X-MAP as a fragment and increments
                # its internal media_sequence for it. Keep this exact behavior.
                header_lines.append(line)
                continue
            if tag_name == "#EXT-X-DISCONTINUITY-SEQUENCE":
                try:
                    discontinuity_sequence_base = int(line.split(":", 1)[1].strip())
                except (ValueError, IndexError):
                    raise VodRecoveryError("invalid-discontinuity-sequence")
                if discontinuity_sequence_base < 0:
                    raise VodRecoveryError("negative-discontinuity-sequence")
                header_lines.append(line)
                continue

            if tag_name == "#EXT-X-MAP":
                if saw_media_uri or map_seen:
                    raise VodRecoveryError("map-after-media-or-multiple-map-unsupported")
                attrs = _attributes(line.split(":", 1)[1] if ":" in line else "")
                raw_uri = attrs.get("URI")
                if not raw_uri:
                    raise VodRecoveryError("map-uri-missing")
                absolute_uri = _resolve_uri_with_scoped_query(source_url, raw_uri, extra_segment_query)
                if urlsplit(absolute_uri).scheme.lower() not in {"http", "https"}:
                    raise VodRecoveryError("map-uri-has-unsupported-scheme")
                if attrs.get("BYTERANGE"):
                    raise VodRecoveryError("map-byterange-unsupported")
                map_line = resolve_tag_uri(line, extra_segment_query)
                map_fragment = MediaFragment(
                    ordinal=1,
                    media_sequence=sequence_cursor,
                    kind="map",
                    uri=raw_uri,
                    absolute_uri=absolute_uri,
                    tags=(map_line,),
                    byte_range=None,
                    active_keys=key_snapshot(),
                    discontinuities_before=discontinuity_count,
                )
                map_seen = True
                sequence_cursor += 1
                header_lines.append(map_line)
                continue

            if tag_name == "#EXT-X-KEY":
                attrs = _attributes(line.split(":", 1)[1] if ":" in line else "")
                method = str(attrs.get("METHOD") or "").upper()
                key_format = _key_format(attrs)
                if method == "NONE":
                    active_keys.clear()
                    normalized_line = line
                    active_keys[key_format] = normalized_line
                elif method == "AES-128":
                    if "URI" not in attrs:
                        raise VodRecoveryError("aes128-key-uri-missing")
                    if attrs.get("KEYFORMATVERSIONS") not in (None, "1"):
                        raise VodRecoveryError("aes128-keyformat-version-unsupported")
                    normalized_line = resolve_tag_uri(line, extra_key_query or extra_segment_query)
                    active_keys[key_format] = normalized_line
                else:
                    raise VodRecoveryError("hls-encryption-method-unsupported")
                if saw_media_uri:
                    pending_tags.append(normalized_line)
                else:
                    header_lines.append(normalized_line)
                continue

            if tag_name == "#EXT-X-BYTERANGE":
                payload = line.split(":", 1)[1] if ":" in line else ""
                match = re.fullmatch(r"\s*(\d+)(?:@(\d+))?\s*", payload)
                if not match:
                    raise VodRecoveryError("invalid-segment-byterange")
                length = int(match.group(1))
                offset = int(match.group(2)) if match.group(2) is not None else byte_range_offset
                if length <= 0 or offset < 0:
                    raise VodRecoveryError("invalid-segment-byterange-values")
                pending_byte_range = (offset, length)
                byte_range_offset = offset + length
                pending_tags.append(_rewrite_byte_range(line, pending_byte_range))
                continue

            if tag_name == "#EXTINF":
                if saw_extinf:
                    raise VodRecoveryError("multiple-extinf-before-segment")
                try:
                    duration = float(line.split(":", 1)[1].split(",", 1)[0].strip())
                except (ValueError, IndexError):
                    raise VodRecoveryError("invalid-extinf-duration")
                if duration < 0:
                    raise VodRecoveryError("negative-extinf-duration")
                saw_extinf = True
                pending_tags.append(line)
                continue

            if tag_name == "#EXT-X-DISCONTINUITY":
                discontinuity_count += 1
                pending_tags.append(line)
                continue

            if tag_name == "#EXT-X-PROGRAM-DATE-TIME" or tag_name == "#EXT-X-DATERANGE":
                pending_tags.append(line)
                continue

            if tag_name in {
                "#EXT-X-VERSION", "#EXT-X-TARGETDURATION", "#EXT-X-INDEPENDENT-SEGMENTS",
                "#EXT-X-START", "#EXT-X-ALLOW-CACHE", "#EXT-X-PLAYLIST-TYPE",
            } or tag_name.startswith("#EXT-X-"):
                if not saw_media_uri:
                    header_lines.append(line)
                else:
                    # Unknown extension tags may carry state that changes the
                    # meaning of later segments. Do not silently discard them.
                    raise VodRecoveryError(f"unsupported-hls-tag:{tag_name}")
                continue

            # Comments and non-HLS annotations are safe to retain only before
            # media starts. They are ignored after that point.
            if not saw_media_uri:
                header_lines.append(line)
            continue

        # URI line: yt-dlp HlsFD's fragment_index includes EXT-X-MAP.
        absolute_uri = _resolve_uri_with_scoped_query(source_url, line, extra_segment_query)
        if urlsplit(absolute_uri).scheme.lower() not in {"http", "https"}:
            raise VodRecoveryError("segment-uri-has-unsupported-scheme")
        if not saw_extinf:
            raise VodRecoveryError("segment-without-extinf")
        if len(media_fragments) >= 5000:
            raise VodRecoveryError("too-many-media-fragments")

        ordinal = (1 if map_fragment else 0) + len(media_fragments) + 1
        media_fragments.append(MediaFragment(
            ordinal=ordinal,
            media_sequence=sequence_cursor,
            kind="media",
            uri=line,
            absolute_uri=absolute_uri,
            tags=tuple(pending_tags),
            byte_range=pending_byte_range,
            active_keys=key_snapshot(),
            discontinuities_before=discontinuity_count,
        ))
        sequence_cursor += 1
        saw_media_uri = True
        saw_extinf = False
        pending_tags = []
        pending_byte_range = None

    if not media_fragments:
        raise VodRecoveryError("playlist-has-no-media-fragments")
    if saw_extinf or pending_byte_range is not None:
        raise VodRecoveryError("playlist-ends-with-incomplete-segment-metadata")
    if not saw_endlist and not saw_vod_type:
        raise VodRecoveryError("playlist-is-not-finite-vod")

    if map_fragment and media_fragments[0].ordinal != 2:
        raise VodRecoveryError("map-fragment-ordinal-mismatch")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return MediaPlaylist(
        source_url=source_url,
        text=text,
        header_lines=tuple(header_lines),
        media_sequence_base=media_sequence_base,
        discontinuity_sequence_base=discontinuity_sequence_base,
        map_fragment=map_fragment,
        media_fragments=tuple(media_fragments),
        endlist=saw_endlist,
        playlist_type_vod=saw_vod_type,
        sha256=digest,
    )


def http_status_for_fragment(opener, fragment_url: str, *, headers=None, timeout: float = 5.0,
                             byte_range: tuple[int, int] | None = None) -> int | None:
    """Fetch at most one byte and return the final HTTP status; failures stay unknown."""
    from urllib.request import Request
    from urllib.error import HTTPError

    if urlsplit(str(fragment_url or "")).scheme.lower() not in {"http", "https"}:
        return None
    request_headers = {
        "Accept": "*/*",
        "Accept-Encoding": "identity",
        "Connection": "close",
    }
    for name, value in dict(headers or {}).items():
        if not isinstance(name, str) or not isinstance(value, str):
            continue
        if "\r" in name or "\n" in name or "\r" in value or "\n" in value:
            continue
        request_headers[name] = value
    if byte_range is not None:
        offset, length = byte_range
        if offset < 0 or length <= 0:
            return None
        request_headers["Range"] = f"bytes={offset}-{offset + length - 1}"
    response = None
    try:
        response = opener.open(Request(fragment_url, headers=request_headers, method="GET"),
                               timeout=max(1.0, float(timeout)))
        status = int(response.getcode() or 0)
        try:
            response.read(1)
        except Exception:
            pass
        return status or None
    except HTTPError as exc:
        try:
            exc.close()
        except Exception:
            pass
        return int(exc.code or 0) or None
    except Exception:
        return None
    finally:
        if response is not None:
            try:
                response.close()
            except Exception:
                pass


def extract_hls_aes128_key_resources(document) -> list[dict]:
    """Return in-memory AES-128 key request targets without exposing signed URLs in diagnostics."""
    resources: dict[str, dict] = {}
    fragments = list(getattr(document, "media_fragments", ()) or ())
    map_fragment = getattr(document, "map_fragment", None)
    if map_fragment is not None:
        fragments.insert(0, map_fragment)
    for fragment in fragments:
        for line in tuple(getattr(fragment, "active_keys", ()) or ()):
            if not str(line).upper().startswith("#EXT-X-KEY:"):
                continue
            attrs = _attributes(str(line).split(":", 1)[1])
            if str(attrs.get("METHOD") or "").upper() != "AES-128":
                continue
            uri = str(attrs.get("URI") or "")
            parts = urlsplit(uri)
            if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
                continue
            digest = hashlib.sha256(uri.encode("utf-8", "replace")).hexdigest()
            row = resources.setdefault(digest, {
                "url": uri,
                "host": (parts.hostname or "").lower(),
                "uri_sha256": digest,
                "referenced_fragment_ordinals": [],
            })
            ordinal = int(getattr(fragment, "ordinal", 0) or 0)
            if ordinal and ordinal not in row["referenced_fragment_ordinals"]:
                row["referenced_fragment_ordinals"].append(ordinal)
    return [
        {
            **row,
            "referenced_fragment_ordinals": tuple(sorted(row["referenced_fragment_ordinals"])),
        }
        for _key, row in sorted(resources.items())
    ]


def probe_hls_aes128_key_resource(opener, key_url: str, *, headers=None,
                                  timeout: float = 5.0) -> dict:
    """Probe an AES-128 key endpoint; retain only status and body length, never key bytes."""
    from urllib.request import Request
    from urllib.error import HTTPError

    if urlsplit(str(key_url or "")).scheme.lower() not in {"http", "https"}:
        return {
            "http_status": None, "bytes_read": 0, "valid_16_byte_key": False,
            "reason": "key-url-invalid",
        }
    request_headers = {
        "Accept": "*/*",
        "Accept-Encoding": "identity",
        "Connection": "close",
    }
    for name, value in dict(headers or {}).items():
        if not isinstance(name, str) or not isinstance(value, str):
            continue
        if "\r" in name or "\n" in name or "\r" in value or "\n" in value:
            continue
        request_headers[name] = value
    response = None
    try:
        response = opener.open(
            Request(key_url, headers=request_headers, method="GET"),
            timeout=max(1.0, float(timeout)),
        )
        status = int(response.getcode() or 0)
        if status != 200:
            return {
                "http_status": status or None, "bytes_read": 0,
                "valid_16_byte_key": False, "reason": "unexpected-http-status",
            }
        # A valid HLS AES-128 key is exactly 16 bytes. Read at most 17 bytes
        # so oversized responses are rejected without retaining or logging key data.
        body_sample = response.read(17)
        return {
            "http_status": status,
            "bytes_read": len(body_sample),
            "valid_16_byte_key": len(body_sample) == 16,
            "reason": "ok" if len(body_sample) == 16 else "key-body-length-not-16",
        }
    except HTTPError as exc:
        try:
            exc.close()
        except Exception:
            pass
        return {
            "http_status": int(exc.code or 0) or None, "bytes_read": 0,
            "valid_16_byte_key": False, "reason": "http-error",
        }
    except Exception as exc:
        return {
            "http_status": None, "bytes_read": 0, "valid_16_byte_key": False,
            "reason": type(exc).__name__,
        }
    finally:
        if response is not None:
            try:
                response.close()
            except Exception:
                pass


def infer_next_fragment_ordinal_from_stage(stage_dir) -> dict:
    """Infer the next ordinal only from yt-dlp fragments already committed to the media stream."""
    root = Path(stage_dir)
    report = {
        "accepted": False, "reason": "unvalidated", "next_ordinal": None,
        "completed_prefix": 0, "completed_fragment_count": 0,
        "fragment_group_count": 0, "in_progress_ordinals": (),
        "committed_fragment_index": None, "aggregate_bytes": 0,
    }
    if not root.is_dir():
        report["reason"] = "stage-directory-missing"
        return report
    complete_re = re.compile(r"^download\.(?P<ext>[^.]+)\.part-Frag(?P<n>\d+)$", re.I)
    partial_re = re.compile(r"^download\.(?P<ext>[^.]+)\.part-Frag(?P<n>\d+)\.part$", re.I)
    groups = {}
    try:
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            match = complete_re.fullmatch(path.name)
            partial = False
            if match is None:
                match = partial_re.fullmatch(path.name)
                partial = match is not None
            if match is None:
                continue
            try:
                ordinal, size = int(match.group("n")), int(path.stat().st_size)
                group = (str(path.parent.relative_to(root)), str(match.group("ext")).lower())
            except (OSError, ValueError):
                report["reason"] = "fragment-backup-stat-failed"
                return report
            row = groups.setdefault(group, {"complete": set(), "in_progress": set()})
            (row["in_progress"] if partial or size <= 0 else row["complete"]).add(ordinal)
    except OSError:
        report["reason"] = "fragment-backup-scan-failed"
        return report
    report["fragment_group_count"] = len(groups)
    if len(groups) != 1:
        report["reason"] = "no-fragment-backup-group" if not groups else "multiple-fragment-backup-groups"
        return report

    group_path, extension = next(iter(groups))
    backup_group = next(iter(groups.values()))
    complete, active = backup_group["complete"], backup_group["in_progress"]
    report["completed_fragment_count"] = len(complete)
    report["in_progress_ordinals"] = tuple(sorted(active))
    if any(n < 1 for n in complete | active):
        report["reason"] = "fragment-ordinal-not-one-based"
        return report
    if not complete:
        report["reason"] = "no-complete-fragment-backups"
        return report

    prefix = max(complete)
    report["completed_prefix"] = prefix
    if set(range(1, prefix + 1)) != complete:
        report["reason"] = "non-contiguous-completed-fragment-backups"
        return report

    base_dir = root / group_path
    state_path = base_dir / f"download.{extension}.ytdl"
    aggregate_path = base_dir / f"download.{extension}.part"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
        committed_index = int(state["downloader"]["current_fragment"]["index"])
        aggregate_bytes = int(aggregate_path.stat().st_size) if aggregate_path.is_file() else 0
    except FileNotFoundError:
        report["reason"] = "yt-dlp-commit-state-or-aggregate-missing"
        return report
    except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError, ValueError, OverflowError):
        report["reason"] = "yt-dlp-commit-state-invalid"
        return report
    if committed_index < 0:
        report["reason"] = "yt-dlp-commit-index-invalid"
        return report
    report["committed_fragment_index"] = committed_index
    report["aggregate_bytes"] = aggregate_bytes

    # FragmentFD stores the downloaded ciphertext in FragN before AES decryption.
    # Its .ytdl index and aggregate .part advance only after successful decrypt+append.
    # Therefore backup files beyond this committed boundary must never be treated as
    # completed media fragments or used to guess the failed request ordinal.
    if prefix != committed_index or complete != set(range(1, committed_index + 1)):
        report["reason"] = "backup-prefix-not-ytdl-committed"
        return report
    if committed_index > 0 and aggregate_bytes <= 0:
        report["reason"] = "committed-prefix-has-no-aggregate-media-bytes"
        return report
    if committed_index == 0 and aggregate_bytes > 0:
        report["reason"] = "aggregate-media-bytes-with-zero-committed-fragments"
        return report

    candidate = committed_index + 1
    if any(n != candidate for n in active):
        report["reason"] = "in-progress-fragment-is-not-next-ordinal"
        return report
    report.update({
        "accepted": True,
        "reason": "single-group-ytdl-committed-contiguous-prefix",
        "next_ordinal": candidate,
    })
    return report

def validate_403_manifest_refresh(
    old_document: MediaPlaylist,
    fresh_document: MediaPlaylist,
    failed_ordinal: int,
    *,
    allow_endlist_only: bool = False,
) -> dict:
    """Accept one exact-ordinal URI rotation in an otherwise byte-for-byte stable finite VOD playlist.

    Signed URLs are deliberately excluded from the returned evidence. The caller may
    retry only the same failed media fragment after independently confirming HTTP 200.
    """
    def identity(value: str) -> tuple[str, str, int, str]:
        parts = urlsplit(str(value or ""))
        scheme = parts.scheme.lower()
        host = (parts.hostname or "").lower()
        port = parts.port or (443 if scheme == "https" else 80)
        return scheme, host, port, parts.path

    def metadata(fragment: MediaFragment) -> tuple:
        return (
            int(fragment.ordinal),
            int(fragment.media_sequence),
            str(fragment.kind),
            tuple(fragment.tags),
            fragment.byte_range,
            tuple(fragment.active_keys),
            int(fragment.discontinuities_before),
        )

    def fragment_uri_hash(fragment: MediaFragment | None) -> str:
        if fragment is None:
            return ""
        value = str(fragment.absolute_uri or "")
        return hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()

    result = {
        "accepted": False,
        "reason": "unvalidated",
        "failed_ordinal": int(failed_ordinal),
        "same_manifest_identity": False,
        "playlist_state_preserved": False,
        "segment_state_preserved": False,
        "changed_uri_count": 0,
        "uri_changed": False,
        "old_uri_sha256": "",
        "new_uri_sha256": "",
    }
    if not isinstance(old_document, MediaPlaylist) or not isinstance(fresh_document, MediaPlaylist):
        result["reason"] = "playlist-object-invalid"
        return result
    finite_vod_explicit = bool(
        old_document.playlist_type_vod and fresh_document.playlist_type_vod
    )
    finite_vod_endlist_only = bool(
        allow_endlist_only
        and old_document.endlist and fresh_document.endlist
        and not old_document.playlist_type_vod
        and not fresh_document.playlist_type_vod
    )
    if (
        not old_document.endlist or not fresh_document.endlist
        or not (finite_vod_explicit or finite_vod_endlist_only)
    ):
        result["reason"] = "playlist-not-finite-vod"
        return result
    try:
        old_identity = identity(old_document.source_url)
        new_identity = identity(fresh_document.source_url)
    except ValueError:
        result["reason"] = "manifest-identity-invalid"
        return result
    same_manifest_identity = (
        old_identity == new_identity
        and old_identity[0] in {"http", "https"}
        and bool(old_identity[1])
        and bool(old_identity[3])
    )
    result["same_manifest_identity"] = same_manifest_identity
    if not same_manifest_identity:
        result["reason"] = "manifest-identity-changed"
        return result

    playlist_state_preserved = bool(
        tuple(old_document.header_lines) == tuple(fresh_document.header_lines)
        and int(old_document.media_sequence_base) == int(fresh_document.media_sequence_base)
        and int(old_document.discontinuity_sequence_base) == int(fresh_document.discontinuity_sequence_base)
        and old_document.endlist is True
        and fresh_document.endlist is True
        and old_document.playlist_type_vod is fresh_document.playlist_type_vod
        and len(old_document.media_fragments) == len(fresh_document.media_fragments)
        and old_document.map_count == fresh_document.map_count
    )
    old_map = old_document.map_fragment
    new_map = fresh_document.map_fragment
    if playlist_state_preserved and (old_map is None) != (new_map is None):
        playlist_state_preserved = False
    if playlist_state_preserved and old_map is not None and new_map is not None:
        playlist_state_preserved = bool(
            metadata(old_map) == metadata(new_map)
            and old_map.uri == new_map.uri
            and old_map.absolute_uri == new_map.absolute_uri
        )
    result["playlist_state_preserved"] = playlist_state_preserved
    if not playlist_state_preserved:
        result["reason"] = "playlist-state-changed"
        return result

    changed = []
    segment_state_preserved = True
    for old_segment, new_segment in zip(
        old_document.media_fragments, fresh_document.media_fragments
    ):
        if metadata(old_segment) != metadata(new_segment):
            segment_state_preserved = False
            break
        if (
            old_segment.uri != new_segment.uri
            or old_segment.absolute_uri != new_segment.absolute_uri
        ):
            changed.append((old_segment, new_segment))
    result["segment_state_preserved"] = segment_state_preserved
    result["changed_uri_count"] = len(changed)
    target_old = old_document.fragment(int(failed_ordinal))
    target_new = fresh_document.fragment(int(failed_ordinal))
    if target_old is not None:
        result["old_uri_sha256"] = fragment_uri_hash(target_old)
    if target_new is not None:
        result["new_uri_sha256"] = fragment_uri_hash(target_new)
    result["uri_changed"] = bool(
        target_old is not None and target_new is not None
        and target_old.kind == "media"
        and target_new.kind == "media"
        and target_old.absolute_uri != target_new.absolute_uri
    )

    if not segment_state_preserved:
        result["reason"] = "segment-metadata-changed"
        return result
    if len(changed) != 1:
        result["reason"] = "uri-change-count-not-one"
        return result
    old_changed, new_changed = changed[0]
    if (
        int(old_changed.ordinal) != int(failed_ordinal)
        or int(new_changed.ordinal) != int(failed_ordinal)
        or old_changed.kind != "media"
        or new_changed.kind != "media"
    ):
        result["reason"] = "uri-change-not-at-exact-failed-ordinal"
        return result
    if not result["uri_changed"]:
        result["reason"] = "failed-fragment-absolute-uri-did-not-change"
        return result
    new_parts = urlsplit(str(new_changed.absolute_uri or ""))
    if new_parts.scheme.lower() not in {"http", "https"} or not new_parts.netloc:
        result["reason"] = "replacement-uri-not-http"
        return result

    result["accepted"] = True
    result["reason"] = "exact-failed-ordinal-uri-rotation"
    return result


def validate_403_same_uri_reprobe(
    old_document: MediaPlaylist,
    fresh_document: MediaPlaylist,
    failed_ordinal: int,
    *,
    allow_endlist_only: bool = False,
) -> dict:
    """Probe-only gate for an identical finite-VOD manifest; caller must require HTTP 200/206."""
    result = {"accepted": False, "reason": "unvalidated", "failed_ordinal": int(failed_ordinal),
              "same_manifest_identity": False, "same_manifest_sha256": False,
              "playlist_state_preserved": False, "segment_state_preserved": False,
              "uri_changed": False, "uri_sha256": ""}
    if not isinstance(old_document, MediaPlaylist) or not isinstance(fresh_document, MediaPlaylist):
        result["reason"] = "playlist-object-invalid"; return result
    strict = validate_403_manifest_refresh(
        old_document, fresh_document, failed_ordinal,
        allow_endlist_only=allow_endlist_only,
    )
    result["same_manifest_identity"] = bool(strict["same_manifest_identity"])
    result["playlist_state_preserved"] = bool(strict["playlist_state_preserved"])
    result["segment_state_preserved"] = bool(strict["segment_state_preserved"])
    result["uri_changed"] = bool(strict["uri_changed"])
    result["same_manifest_sha256"] = bool(old_document.sha256 and old_document.sha256 == fresh_document.sha256)
    result["uri_sha256"] = str(strict.get("old_uri_sha256") or "")
    if not result["same_manifest_identity"]: result["reason"] = "manifest-identity-changed"; return result
    if not result["playlist_state_preserved"] or not result["segment_state_preserved"]: result["reason"] = "manifest-state-changed"; return result
    if int(strict.get("changed_uri_count", -1)) != 0 or result["uri_changed"]: result["reason"] = "manifest-contains-uri-change"; return result
    if not result["same_manifest_sha256"]: result["reason"] = "manifest-body-not-identical"; return result
    old_fragment = old_document.fragment(int(failed_ordinal))
    fresh_fragment = fresh_document.fragment(int(failed_ordinal))
    if (old_fragment is None or fresh_fragment is None or old_fragment.kind != "media"
            or fresh_fragment.kind != "media" or old_fragment.absolute_uri != fresh_fragment.absolute_uri):
        result["reason"] = "failed-fragment-not-identical-media-uri"; return result
    result["accepted"] = True
    result["reason"] = "identical-manifest-same-uri-reprobe-required"
    return result



def is_confirmed_fragment_404(http_status: int | None) -> bool:
    """Only an explicit HTTP 404 authorizes suffix continuation."""
    return http_status == 404


def extract_missing_fragment_index(output) -> int | None:
    """Return the last yt-dlp 'fragment N not found' ordinal from one process output."""
    lines = output.splitlines() if isinstance(output, str) else list(output or ())
    pattern = re.compile(r"(?i)\bfragment\s+(\d+)\s+not found\b")
    for line in reversed(lines):
        matches = list(pattern.finditer(str(line)))
        if matches:
            return int(matches[-1].group(1))
    return None


def map_local_fragment_ordinal(after_fragment: int, local_fragment: int, map_count: int) -> int:
    """Map a suffix download's 1-based yt-dlp Fragment index to the original playlist."""
    if after_fragment < 1 or local_fragment < 1 or map_count not in (0, 1):
        raise VodRecoveryError("invalid-fragment-index-map")
    return after_fragment + local_fragment - map_count


def map_continuation_missing_fragment(
    document: MediaPlaylist, after_fragment: int, local_fragment: int
) -> int:
    """Resolve a suffix-local missing ordinal to a strictly later original media fragment."""
    original_fragment = map_local_fragment_ordinal(
        int(after_fragment), int(local_fragment), int(document.map_count)
    )
    if original_fragment <= int(after_fragment):
        raise VodRecoveryError("continuation-missing-fragment-did-not-advance")
    fragment = document.fragment(original_fragment)
    if fragment is None or fragment.kind != "media":
        raise VodRecoveryError("continuation-missing-fragment-is-not-media")
    return original_fragment


def build_suffix_manifest(document: MediaPlaylist, after_fragment: int) -> tuple[str, dict]:
    """Create a local suffix playlist while retaining original media sequence/key state."""
    if after_fragment < 1 or after_fragment >= document.native_fragment_count:
        raise VodRecoveryError("missing-fragment-has-no-later-segment")
    missing = document.fragment(after_fragment)
    if missing is None:
        raise VodRecoveryError("missing-fragment-index-not-in-selected-playlist")
    if missing.kind == "map":
        raise VodRecoveryError("initialization-fragment-missing-cannot-continue")

    remaining = [item for item in document.media_fragments if item.ordinal > after_fragment]
    if not remaining:
        raise VodRecoveryError("no-later-media-fragments-after-missing-fragment")

    first = remaining[0]
    lines = list(document.header_lines)
    new_header: list[str] = []
    saw_media_sequence = False
    saw_discontinuity_sequence = False
    first_segment_discontinuities = sum(
        1 for tag in first.tags if tag.upper() == "#EXT-X-DISCONTINUITY"
    )
    for line in lines:
        upper = line.upper()
        if upper.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            if not saw_media_sequence:
                new_header.append(f"#EXT-X-MEDIA-SEQUENCE:{first.media_sequence - document.map_count}")
                saw_media_sequence = True
            continue
        if upper.startswith("#EXT-X-DISCONTINUITY-SEQUENCE:"):
            if not saw_discontinuity_sequence:
                new_value = (
                    document.discontinuity_sequence_base
                    + first.discontinuities_before
                    - first_segment_discontinuities
                )
                new_header.append(f"#EXT-X-DISCONTINUITY-SEQUENCE:{new_value}")
                saw_discontinuity_sequence = True
            continue
        new_header.append(line)

    if not saw_media_sequence:
        new_header.append(f"#EXT-X-MEDIA-SEQUENCE:{first.media_sequence - document.map_count}")
    if first.discontinuities_before and not saw_discontinuity_sequence:
        new_value = (
            document.discontinuity_sequence_base
            + first.discontinuities_before
            - first_segment_discontinuities
        )
        new_header.append(f"#EXT-X-DISCONTINUITY-SEQUENCE:{new_value}")

    for key_line in first.active_keys:
        if key_line not in new_header:
            new_header.append(key_line)

    output = new_header
    for fragment in remaining:
        for tag in fragment.tags:
            output.append(tag)
        output.append(fragment.absolute_uri)
    if document.endlist:
        output.append("#EXT-X-ENDLIST")

    suffix_text = "\n".join(output) + "\n"
    info = {
        "after_fragment": after_fragment,
        "first_original_fragment": first.ordinal,
        "last_original_fragment": remaining[-1].ordinal,
        "map_count": document.map_count,
        "local_media_sequence_base": first.media_sequence - document.map_count,
        "fragment_count": len(remaining),
        "playlist_sha256": hashlib.sha256(suffix_text.encode("utf-8")).hexdigest(),
        "source_playlist_sha256": document.sha256,
    }
    return suffix_text, info


@contextmanager
def serve_memory_hls_playlist_with_keys(
    playlist_text: str,
    source_url: str,
    key_bodies: dict[str, bytearray],
    *,
    extra_key_query=None,
) -> Iterator[str]:
    """Serve a VOD playlist and validated AES-128 keys from loopback memory only.

    Only key URI attributes are redirected. Media/map URIs are made absolute so
    they continue to use the original CDN URLs. Timeline and segment tags stay
    in their original order. The caller transfers ownership of key bytearrays;
    every supplied buffer is overwritten when this context exits.
    """
    owned: dict[str, bytearray] = {}
    for raw_url, raw_body in dict(key_bodies or {}).items():
        digest = hashlib.sha256(str(raw_url).encode("utf-8", "strict")).hexdigest()
        body = raw_body if isinstance(raw_body, bytearray) else bytearray(raw_body)
        if len(body) != 16:
            body[:] = b"\x00" * len(body)
            for previous in owned.values():
                previous[:] = b"\x00" * len(previous)
            raise VodRecoveryError("browser-key-body-not-exactly-16-bytes")
        if digest in owned:
            body[:] = b"\x00" * len(body)
            for previous in owned.values():
                previous[:] = b"\x00" * len(previous)
            raise VodRecoveryError("duplicate-browser-key-uri")
        owned[digest] = body

    server = None
    thread = None
    try:
        document = parse_media_playlist(
            playlist_text, source_url,
            extra_segment_query=None,
            extra_key_query=extra_key_query,
        )
        resources = extract_hls_aes128_key_resources(document)
        resource_by_digest = {
            hashlib.sha256(str(item["url"]).encode("utf-8", "strict")).hexdigest(): item
            for item in resources
        }
        if not resources or set(owned) != set(resource_by_digest):
            raise VodRecoveryError("browser-key-set-does-not-match-selected-playlist")
        for body in owned.values():
            if len(body) != 16:
                raise VodRecoveryError("browser-key-body-not-exactly-16-bytes")

        route_by_digest = {
            digest: secrets.token_urlsafe(18)
            for digest in resource_by_digest
        }
        raw_lines = str(playlist_text).lstrip("\ufeff").splitlines()
        rewritten = []
        for line in raw_lines:
            stripped = line.strip()
            if not stripped:
                rewritten.append(line)
                continue
            if stripped.upper().startswith("#EXT-X-KEY:"):
                attrs = _attributes(stripped.split(":", 1)[1])
                if str(attrs.get("METHOD") or "").upper() == "AES-128":
                    match = re.search(r'(?i)(\bURI\s*=\s*")([^"]+)(")', line)
                    if not match:
                        raise VodRecoveryError("aes128-key-tag-uri-missing")
                    resolved = _resolve_uri_with_scoped_query(
                        source_url, match.group(2), extra_key_query
                    )
                    digest = hashlib.sha256(resolved.encode("utf-8", "strict")).hexdigest()
                    token = route_by_digest.get(digest)
                    if not token:
                        raise VodRecoveryError("aes128-key-tag-not-in-selected-key-set")
                    local_uri = "__LSR_LOCAL_KEY_URI__/" + token
                    rewritten.append(line[:match.start(2)] + local_uri + line[match.end(2):])
                    continue
            if stripped.upper().startswith("#EXT-X-MAP:"):
                match = re.search(r'(?i)(\bURI\s*=\s*")([^"]+)(")', line)
                if match:
                    absolute = urljoin(source_url, match.group(2))
                    rewritten.append(line[:match.start(2)] + absolute + line[match.end(2):])
                    continue
            if not stripped.startswith("#"):
                rewritten.append(urljoin(source_url, stripped))
            else:
                rewritten.append(line)
        manifest_placeholder = "\n".join(rewritten)
        if str(playlist_text).endswith(("\n", "\r")):
            manifest_placeholder += "\n"

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                path_value = self.path.split("?", 1)[0]
                if path_value == "/playlist.m3u8":
                    body = manifest_body
                    self.send_response(200)
                    self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    try:
                        self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    return
                prefix = "/key/"
                if path_value.startswith(prefix):
                    token = path_value[len(prefix):]
                    digest = token_to_digest.get(token)
                    body = owned.get(digest) if digest else None
                    if body is None or len(body) != 16:
                        self.send_error(404)
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", "16")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    try:
                        self.wfile.write(memoryview(body))
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    return
                self.send_error(404)

            def log_message(self, _format, *_args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        host, port = server.server_address[:2]
        local_origin = f"http://{host}:{port}"
        token_to_digest = {token: digest for digest, token in route_by_digest.items()}
        manifest_body = manifest_placeholder.replace(
            "__LSR_LOCAL_KEY_URI__", local_origin + "/key"
        ).encode("utf-8")
        thread = Thread(target=server.serve_forever, name="LSR-AES128-Memory-Key", daemon=True)
        thread.start()
        yield f"{local_origin}/playlist.m3u8"
    finally:
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
        if thread is not None:
            try:
                thread.join(timeout=3.0)
            except Exception:
                pass
        for body in owned.values():
            body[:] = b"\x00" * len(body)


@contextmanager
def serve_memory_manifest(text: str) -> Iterator[str]:
    """Serve one sensitive suffix manifest over loopback without writing signed URLs to disk."""
    payload = text.encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/continuation.m3u8":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.apple.mpegurl")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, _format, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = Thread(target=server.serve_forever, name="LSR-VOD-Manifest", daemon=True)
    thread.start()
    try:
        host, port = server.server_address[:2]
        yield f"http://{host}:{port}/continuation.m3u8"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3.0)
