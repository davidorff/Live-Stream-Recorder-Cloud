"""V366 runtime policies for evidence retention and bounded metadata retries.

These helpers are deliberately independent of the recorder UI so their safety and
backoff behavior can be regression-tested without starting Tk, Edge, or yt-dlp.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import stat
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

EVIDENCE_TTL_SECONDS_V366 = 24 * 60 * 60
EVIDENCE_CLEANUP_INTERVAL_SECONDS_V366 = 24 * 60 * 60

_ACCESS_DENIED_PATTERNS = (
    r"private video",
    r"sign[ -]?in",
    r"login required",
    r"members?[ -]?only",
    r"not available in your country",
    r"\b403(?:\s+forbidden)?\b",
)
_PO_TOKEN_PATTERN = re.compile(r"po[ _-]?token|proof.?of.?origin", re.IGNORECASE)
_TRANSIENT_PATTERN = re.compile(
    r"timed?\s*out|timeout|temporary failure|connection (?:reset|refused|aborted)|"
    r"network|dns|name or service not known|http(?: error)? 5\d\d|http(?: error)? 429|"
    r"try again|temporar(?:y|ily)",
    re.IGNORECASE,
)


def youtube_probe_retry_policy_v366(error: object, previous_failures: object = 0) -> dict:
    """Return a bounded retry delay; hard access denials back off 10m/30m/60m."""
    try:
        failures = max(0, min(1_000_000, int(previous_failures or 0)))
    except (TypeError, ValueError, OverflowError):
        failures = 0
    failures += 1
    message = str(error or "")[:4000]

    if _PO_TOKEN_PATTERN.search(message):
        kind = "po_token_required"
        delay = (600, 1800, 3600)[min(failures - 1, 2)]
    elif any(re.search(pattern, message, re.IGNORECASE) for pattern in _ACCESS_DENIED_PATTERNS):
        kind = "access_denied"
        delay = (600, 1800, 3600)[min(failures - 1, 2)]
    else:
        kind = "transient" if _TRANSIENT_PATTERN.search(message) else "probe_failed"
        delay = (30, 60, 120, 300)[min(failures - 1, 3)]

    return {
        "kind": kind,
        "failure_count": failures,
        "delay_seconds": delay,
    }


def dash_source_fingerprint_v366(source_url: object) -> str:
    """Stable digest of DASH origin/path; ignore signed query values and fragments."""
    raw = str(source_url or "")
    try:
        parts = urlsplit(raw)
        scheme = parts.scheme.lower()
        host = (parts.hostname or "").lower()
        port = parts.port
        if port is not None:
            host = f"{host}:{port}"
        identity = f"{scheme}://{host}{parts.path}"
    except Exception:
        identity = raw.split("?", 1)[0].split("#", 1)[0]
    return hashlib.sha256(identity.encode("utf-8", "replace")).hexdigest()[:20]


def _is_reparse_or_symlink_v366(info) -> bool:
    attrs = int(getattr(info, "st_file_attributes", 0) or 0)
    return stat.S_ISLNK(info.st_mode) or bool(attrs & 0x400)


def _is_within_v366(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def cleanup_expired_evidence_v366(
    root: object,
    active_session: object = None,
    *,
    now: float | None = None,
    ttl_seconds: int = EVIDENCE_TTL_SECONDS_V366,
) -> dict:
    """Delete only regular evidence files at least TTL-old; never follow links.

    The current session subtree is always protected. Expired files are re-statted
    immediately before unlink so a file refreshed during traversal is retained.
    Empty stale child directories are removed after their expired contents.
    """
    root_path = Path(os.path.abspath(os.fspath(root)))
    ttl = max(1, int(ttl_seconds))
    clock = float(now if now is not None else time.time())
    cutoff = clock - ttl
    counts = {
        "scanned_files": 0,
        "deleted_files": 0,
        "deleted_bytes": 0,
        "recent_files_preserved": 0,
        "active_items_preserved": 0,
        "skipped_items": 0,
        "empty_child_dirs_removed": 0,
    }

    root_info = root_path.lstat()
    if not stat.S_ISDIR(root_info.st_mode) or _is_reparse_or_symlink_v366(root_info):
        raise OSError("hls-source-evidence-root-is-not-a-plain-directory")

    active_path = None
    if active_session:
        try:
            candidate = Path(os.path.abspath(os.fspath(active_session)))
            if candidate != root_path and _is_within_v366(candidate, root_path):
                active_path = candidate
        except Exception:
            active_path = None

    def scan(directory: Path) -> None:
        try:
            directory_info = directory.lstat()
            if (not stat.S_ISDIR(directory_info.st_mode)
                    or _is_reparse_or_symlink_v366(directory_info)):
                counts["skipped_items"] += 1
                return
            entries = list(directory.iterdir())
        except Exception:
            counts["skipped_items"] += 1
            return

        for child in entries:
            if active_path is not None and _is_within_v366(child, active_path):
                counts["active_items_preserved"] += 1
                continue
            try:
                info = child.lstat()
            except FileNotFoundError:
                continue
            except Exception:
                counts["skipped_items"] += 1
                continue

            if _is_reparse_or_symlink_v366(info):
                counts["skipped_items"] += 1
                continue

            if stat.S_ISDIR(info.st_mode):
                # Evaluate directory age before descending: deleting old files
                # changes the parent mtime, but must not strand empty stale sessions.
                directory_was_expired = float(info.st_mtime) <= cutoff
                scan(child)
                try:
                    refreshed = child.lstat()
                    if (not directory_was_expired
                            or _is_reparse_or_symlink_v366(refreshed)
                            or not stat.S_ISDIR(refreshed.st_mode)):
                        continue
                    child.rmdir()
                    counts["empty_child_dirs_removed"] += 1
                except OSError as exc:
                    if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                        counts["skipped_items"] += 1
                except Exception:
                    counts["skipped_items"] += 1
                continue

            if not stat.S_ISREG(info.st_mode):
                counts["skipped_items"] += 1
                continue

            counts["scanned_files"] += 1
            try:
                modified_at = float(info.st_mtime)
                if modified_at > cutoff:
                    counts["recent_files_preserved"] += 1
                    continue
                refreshed = child.lstat()
                same_file = (
                    getattr(info, "st_dev", None) == getattr(refreshed, "st_dev", None)
                    and getattr(info, "st_ino", None) == getattr(refreshed, "st_ino", None)
                )
                if (_is_reparse_or_symlink_v366(refreshed)
                        or not stat.S_ISREG(refreshed.st_mode)
                        or not same_file
                        or float(refreshed.st_mtime) > cutoff):
                    counts["skipped_items"] += 1
                    continue
                size = max(0, int(refreshed.st_size))
                child.unlink()
                counts["deleted_files"] += 1
                counts["deleted_bytes"] += size
            except FileNotFoundError:
                continue
            except Exception:
                counts["skipped_items"] += 1

    scan(root_path)
    return counts


YOUTUBE_BACKOFF_CACHE_SCHEMA_V366 = 1
YOUTUBE_BACKOFF_CACHE_MAX_ENTRIES_V366 = 2000
YOUTUBE_BACKOFF_CACHE_RETENTION_SECONDS_V366 = 30 * 24 * 60 * 60
_YOUTUBE_VIDEO_ID_RE_V366 = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YOUTUBE_BACKOFF_KINDS_V366 = {
    "po_token_required", "access_denied", "transient", "probe_failed"
}


def load_youtube_probe_backoff_cache_v366(path: object, *, now: float | None = None) -> dict:
    """Load only minimal per-video retry state; never persist URLs or credentials."""
    file_path = Path(path)
    clock = float(now if now is not None else time.time())
    try:
        raw = json.loads(file_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except Exception:
        return {}
    if not isinstance(raw, dict) or raw.get("schema") != YOUTUBE_BACKOFF_CACHE_SCHEMA_V366:
        return {}
    source = raw.get("entries")
    if not isinstance(source, dict):
        return {}
    valid = {}
    oldest_allowed = clock - YOUTUBE_BACKOFF_CACHE_RETENTION_SECONDS_V366
    for video_id, entry in source.items():
        if not isinstance(video_id, str) or not _YOUTUBE_VIDEO_ID_RE_V366.fullmatch(video_id):
            continue
        if not isinstance(entry, dict):
            continue
        kind = str(entry.get("failure_kind") or "")
        if kind not in _YOUTUBE_BACKOFF_KINDS_V366:
            continue
        try:
            count = max(1, min(1_000_000, int(entry.get("failure_count", 1) or 1)))
            retry_after = max(0.0, float(entry.get("retry_after", 0) or 0))
            updated_at = max(0.0, float(entry.get("updated_at", 0) or 0))
        except (TypeError, ValueError, OverflowError):
            continue
        if updated_at < oldest_allowed:
            continue
        valid[video_id] = {
            "failure_kind": kind,
            "failure_count": count,
            "retry_after": retry_after,
            "updated_at": updated_at,
        }
    if len(valid) > YOUTUBE_BACKOFF_CACHE_MAX_ENTRIES_V366:
        valid = dict(sorted(
            valid.items(), key=lambda item: item[1]["updated_at"], reverse=True
        )[:YOUTUBE_BACKOFF_CACHE_MAX_ENTRIES_V366])
    return valid


def save_youtube_probe_backoff_cache_v366(path: object, entries: object) -> bool:
    """Atomically save a bounded cache containing video IDs and retry metadata only."""
    file_path = Path(path)
    source = entries if isinstance(entries, dict) else {}
    clean = {}
    for video_id, entry in source.items():
        if (not isinstance(video_id, str)
                or not _YOUTUBE_VIDEO_ID_RE_V366.fullmatch(video_id)
                or not isinstance(entry, dict)):
            continue
        kind = str(entry.get("failure_kind") or "")
        if kind not in _YOUTUBE_BACKOFF_KINDS_V366:
            continue
        try:
            count = max(1, min(1_000_000, int(entry.get("failure_count", 1) or 1)))
            retry_after = max(0.0, float(entry.get("retry_after", 0) or 0))
            updated_at = max(0.0, float(entry.get("updated_at", time.time()) or time.time()))
        except (TypeError, ValueError, OverflowError):
            continue
        clean[video_id] = {
            "failure_kind": kind,
            "failure_count": count,
            "retry_after": retry_after,
            "updated_at": updated_at,
        }
    if len(clean) > YOUTUBE_BACKOFF_CACHE_MAX_ENTRIES_V366:
        clean = dict(sorted(
            clean.items(), key=lambda item: item[1]["updated_at"], reverse=True
        )[:YOUTUBE_BACKOFF_CACHE_MAX_ENTRIES_V366])
    payload = {
        "schema": YOUTUBE_BACKOFF_CACHE_SCHEMA_V366,
        "entries": clean,
    }
    temporary = None
    try:
        file_path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary_name = tempfile.mkstemp(
            prefix=file_path.name + ".", suffix=".tmp", dir=str(file_path.parent)
        )
        temporary = Path(temporary_name)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, file_path)
        return True
    except Exception:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except Exception:
                pass
        return False
