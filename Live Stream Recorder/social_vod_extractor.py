"""Safe public Facebook/Vimeo VOD page normalization for yt-dlp extraction.

This module intentionally strips unknown query parameters (including private-video
hashes and signed tokens) before a page URL is persisted or passed to a downloader.
"""
from __future__ import annotations

import math
import re
from urllib.parse import parse_qsl, urlsplit, urlunsplit


_VIMEO_ID_AND_OPTIONAL_HASH = re.compile(r"/(?:video/)?(\d{5,15})(?:/([A-Za-z0-9_-]{6,128}))?\Z")
_VIMEO_PRIVATE_HASH = re.compile(r"[A-Za-z0-9_-]{6,128}\Z")


def extract_vimeo_private_hash(value: object) -> str:
    """Extract only Vimeo's unlisted-video hash; never return arbitrary query tokens."""
    try:
        parts = urlsplit(str(value or "").strip())
        host = (parts.hostname or "").lower().rstrip(".")
        if parts.scheme.lower() != "https" or host not in {
            "vimeo.com", "www.vimeo.com", "player.vimeo.com"
        }:
            return ""
        path_match = _VIMEO_ID_AND_OPTIONAL_HASH.fullmatch(
            (parts.path or "/").rstrip("/") or "/"
        )
        if not path_match:
            return ""
        path_hash = path_match.group(2) or ""
        query_hashes = [
            item_value for key, item_value in parse_qsl(parts.query, keep_blank_values=True)
            if key.lower() == "h"
        ]
        if len(query_hashes) > 1:
            return ""
        query_hash = query_hashes[0] if query_hashes else ""
        if path_hash and query_hash and path_hash != query_hash:
            return ""
        candidate = query_hash or path_hash
        return candidate if _VIMEO_PRIVATE_HASH.fullmatch(candidate) else ""
    except (TypeError, ValueError, UnicodeError):
        return ""


def build_social_vod_extractor_url(value: object, private_hash: object = None) -> str:
    """Build a minimal extraction URL; never propagate unrelated query parameters."""
    canonical = normalize_social_vod_page_url(value)
    if not canonical:
        return ""
    parts = urlsplit(canonical)
    if (parts.hostname or "").lower() != "vimeo.com":
        return canonical
    if private_hash is None:
        private_hash = extract_vimeo_private_hash(value)
    candidate = str(private_hash or "")
    embed_url = f"https://player.vimeo.com/video/{parts.path.strip('/')}"
    if _VIMEO_PRIVATE_HASH.fullmatch(candidate):
        return embed_url + "?h=" + candidate
    return embed_url


def normalize_social_vod_page_url(value: object):
    """Return a canonical public Facebook/Vimeo VOD page URL, or an empty string."""
    try:
        raw = str(value or "").strip()
        if len(raw) > 4096:
            return ""
        parts = urlsplit(raw)
        if parts.scheme.lower() != "https" or not parts.hostname:
            return ""
        if parts.username is not None or parts.password is not None:
            return ""
        host = parts.hostname.lower().rstrip(".")
        path = (parts.path or "/").rstrip("/") or "/"

        facebook_hosts = {"facebook.com", "www.facebook.com", "m.facebook.com"}
        if host in facebook_hosts:
            if path == "/watch":
                values = [v for k, v in parse_qsl(parts.query, keep_blank_values=True) if k.lower() == "v"]
                if len(values) != 1 or not re.fullmatch(r"\d{5,30}", values[0]):
                    return ""
                return "https://www.facebook.com/watch?v=" + values[0]
            if re.fullmatch(r"/(?:videos|reel|reels)/\d{5,30}", path):
                return urlunsplit(("https", "www.facebook.com", path, "", ""))
            if re.fullmatch(r"/[A-Za-z0-9.]+/videos/\d{5,30}", path):
                return urlunsplit(("https", "www.facebook.com", path, "", ""))
            return ""

        if host == "fb.watch":
            if not re.fullmatch(r"/[A-Za-z0-9_-]{4,80}", path):
                return ""
            return urlunsplit(("https", "fb.watch", path, "", ""))

        if host in {"vimeo.com", "www.vimeo.com", "player.vimeo.com"}:
            match = _VIMEO_ID_AND_OPTIONAL_HASH.fullmatch(path)
            if not match:
                return ""
            # Row identity is the numeric video ID. The unlisted hash is extracted
            # separately and supplied only in a transient player-embed URL.
            return "https://vimeo.com/" + match.group(1)
        return ""
    except (TypeError, ValueError, UnicodeError):
        return ""


def sanitize_social_vod_diagnostic_text(value: object, limit: int = 360) -> str:
    """Retain useful extractor failure codes while redacting URLs and credentials."""
    try:
        text = str(value or "")
        text = re.sub(r"(?i)https?://[^\s\"'<>]+", "[URL]", text)
        text = re.sub(
            r"(?i)\b(authorization|proxy-authorization)\s*[:=]\s*"
            r"(?:(?:bearer|basic)\s+)?[^\s,;]+",
            lambda match: f"{match.group(1)}=[REDACTED]",
            text,
        )
        text = re.sub(
            r"(?i)\b(cookie|set-cookie|x-api-key|access[_-]?token|"
            r"refresh[_-]?token|token|signature|sig|secret|password|api[_-]?key)"
            r"\s*[:=]\s*[^\s,;]+",
            r"\1=[REDACTED]",
            text,
        )
        text = re.sub(r"[\r\n\t]+", " ", text)
        text = re.sub(r"\s{2,}", " ", text).strip()
        return text[-max(80, min(int(limit), 600)):]
    except Exception:
        return ""


def valid_social_vod_playback_duration(value: object) -> float:
    """Accept only a finite, positive duration suitable for a non-live VOD page."""
    try:
        duration = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not math.isfinite(duration) or duration < 0.5 or duration > 86400:
        return 0.0
    return duration


def valid_optional_social_vod_playback_duration(value: object) -> float | None:
    """Return a bounded browser duration hint; zero means the browser did not expose one."""
    try:
        duration = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(duration) or duration < 0 or duration > 86400:
        return None
    return duration

def validate_social_vod_extractor_metadata(info: object) -> dict:
    """Require finite VOD metadata and reject all explicit live/upcoming indicators."""
    if not isinstance(info, dict):
        raise ValueError("social-vod-metadata-json-not-object")
    is_live = info.get("is_live")
    live_status = str(info.get("live_status") or "").strip().lower()
    if is_live is not None and not isinstance(is_live, bool):
        raise ValueError("social-vod-live-flag-invalid")
    if is_live is True or live_status in {"is_live", "is_upcoming", "live"}:
        raise ValueError("social-vod-live-or-upcoming-page-rejected")
    duration = valid_social_vod_playback_duration(info.get("duration"))
    if duration <= 0:
        raise ValueError("social-vod-extractor-duration-missing-or-invalid")
    known_non_live = live_status in {"not_live", "was_live", "post_live"} or is_live is False
    if live_status and not known_non_live:
        raise ValueError("social-vod-live-status-unknown")
    if not known_non_live and not (is_live is None and not live_status and duration > 0):
        raise ValueError("social-vod-live-status-not-explicitly-finite")
    return {
        "duration_seconds": duration,
        "live_status": live_status or "not-reported",
        "is_live": is_live,
        "basis": "explicit-non-live-status" if known_non_live else "finite-duration-with-no-live-flag",
    }

def _sha256_path(path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def publish_validated_file_no_overwrite(
    source, destination, expected_sha256: str, *, diagnostics: dict | None = None,
):
    """Publish validated bytes atomically without replacing an existing user file.

    A same-volume hard link is attempted first. If that is unavailable (for example,
    a cross-volume staging file), bytes are copied to a private temporary file in
    the destination directory, hashed, and linked into place. The source is never
    unlinked until the published destination has the expected SHA-256.
    """
    import os
    import re
    import shutil
    import tempfile
    from pathlib import Path

    source_path = Path(source)
    destination_path = Path(destination)
    expected = str(expected_sha256 or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError("social-vod-expected-sha256-invalid")
    if source_path.is_symlink() or not source_path.is_file():
        raise ValueError("social-vod-source-is-not-a-regular-file")
    if _sha256_path(source_path) != expected:
        raise ValueError("social-vod-source-sha256-changed-before-publish")
    destination_path.parent.mkdir(parents=True, exist_ok=True)

    link_identity_source = source_path
    fallback_temp = None
    published_by_this_call = False
    published_by_hardlink = False
    used_verified_copy_fallback = False
    source_removed = False
    try:
        try:
            os.link(source_path, destination_path)
            published_by_this_call = True
            published_by_hardlink = True
        except FileExistsError:
            raise
        except OSError:
            used_verified_copy_fallback = True
            # Cross-volume links are not possible. Copy only into a unique temporary
            # file on the destination volume, verify it, then create the final name
            # with a no-overwrite hard link.
            fd, temp_name = tempfile.mkstemp(
                prefix=".lsr_social_vod_publish_", suffix=".tmp",
                dir=str(destination_path.parent),
            )
            fallback_temp = Path(temp_name)
            with os.fdopen(fd, "wb") as target, source_path.open("rb") as origin:
                shutil.copyfileobj(origin, target, length=1024 * 1024)
                target.flush()
                os.fsync(target.fileno())
            if _sha256_path(fallback_temp) != expected:
                raise ValueError("social-vod-cross-volume-copy-sha256-mismatch")
            try:
                if os.name == "nt":
                    # Windows os.rename refuses an existing destination, unlike POSIX rename.
                    # Both paths are on the destination volume, so this is an atomic publish.
                    os.rename(fallback_temp, destination_path)
                else:
                    os.link(fallback_temp, destination_path)
                published_by_this_call = True
            except FileExistsError:
                raise
            except OSError as exc:
                raise OSError("social-vod-destination-no-overwrite-publish-unavailable") from exc
            link_identity_source = fallback_temp

        if _sha256_path(destination_path) != expected:
            raise ValueError("social-vod-published-destination-sha256-mismatch")
    except Exception:
        # Never delete a pre-existing destination: cleanup is allowed only after
        # this invocation itself successfully created the destination link/name.
        try:
            if published_by_this_call and os.path.samefile(link_identity_source, destination_path):
                destination_path.unlink()
        except OSError:
            pass
        raise
    finally:
        if fallback_temp is not None:
            try:
                fallback_temp.unlink(missing_ok=True)
            except OSError:
                pass

    # The published bytes are now independently hash-verified. If removing the
    # staging source is blocked, leave it in place for the job-scoped stage cleanup.
    try:
        source_path.unlink()
        source_removed = not source_path.exists()
    except OSError:
        source_removed = False
    if isinstance(diagnostics, dict):
        diagnostics.update({
            "published_by_hardlink": bool(published_by_hardlink),
            "used_verified_copy_fallback": bool(used_verified_copy_fallback),
            "source_removed_after_publish": bool(source_removed),
        })
    return destination_path

