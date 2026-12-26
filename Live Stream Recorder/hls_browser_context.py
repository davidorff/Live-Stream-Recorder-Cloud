from __future__ import annotations

"""Short-lived, page/frame-bound browser evidence for HLS VOD requests.

Cookie/request context stays in process memory; this module has no persistence API.
"""
import hashlib
import re
import threading
import time
import uuid
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

_ALLOWED_HEADERS = {
    "accept", "accept-language", "sec-fetch-site", "sec-fetch-mode",
    "sec-fetch-dest", "cache-control", "pragma",
    "authorization", "x-api-key", "x-auth-token", "x-access-token",
    "x-amz-security-token", "x-csrf-token", "x-xsrf-token",
}


def _safe_headers(value):
    if not isinstance(value, dict):
        return {}
    result = {}
    for raw_name, raw_value in value.items():
        if not isinstance(raw_name, str) or not isinstance(raw_value, str):
            continue
        name, item = raw_name.strip().lower(), raw_value.strip()
        if name not in _ALLOWED_HEADERS or not item or len(item) > 2048:
            continue
        if any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in item):
            continue
        result[name] = item
    return result


def _web_url(value, limit):
    raw = str(value or "").strip()
    if not raw or len(raw) > limit or any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in raw):
        return ""
    try:
        parts = urlsplit(raw)
        if parts.scheme.lower() in ("http", "https") and parts.hostname:
            return raw
    except (TypeError, ValueError):
        pass
    return ""


def _resource(raw_url):
    if not isinstance(raw_url, str) or not raw_url or len(raw_url) > 8192:
        raise ValueError("invalid-resource-url")
    parts = urlsplit(raw_url)
    host, path = (parts.hostname or "").lower().rstrip("."), parts.path or "/"
    if parts.scheme.lower() not in ("http", "https") or not host or parts.username or parts.password:
        raise ValueError("invalid-resource-url")
    if len(host) > 253 or any(ord(ch) < 0x21 or ord(ch) > 0x7e for ch in host):
        raise ValueError("invalid-resource-host")
    if not path.startswith("/") or "\\" in path or any(ord(ch) < 0x20 for ch in path):
        raise ValueError("invalid-resource-path")
    if any(part in (".", "..") for part in path.split("/")):
        raise ValueError("invalid-resource-path")
    directory = path[:path.rfind("/") + 1] or "/"
    return host, path, directory, parts.scheme.lower() == "https"


def _stable_page_identity(value):
    """Normalize a browser frame URL while discarding volatile auth/tracking query keys."""
    raw = _web_url(value, 4096)
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
        host = (parts.hostname or "").lower().rstrip(".")
        if not host:
            return ""
        port = parts.port
        if port is not None and not ((parts.scheme.lower() == "http" and port == 80)
                                     or (parts.scheme.lower() == "https" and port == 443)):
            host += f":{port}"
        path = "/" + "/".join(part for part in (parts.path or "/").split("/") if part)
        if parts.path.endswith("/") and path != "/":
            path += "/"
        ignored = {
            "fbclid", "gclid", "dclid", "msclkid", "yclid", "mc_cid", "mc_eid",
            "ref", "ref_src", "source", "campaign", "_", "cachebuster",
            "token", "access_token", "auth", "signature", "sig", "expires", "exp", "nonce",
        }
        kept = [(key, item) for key, item in parse_qsl(parts.query, keep_blank_values=True)
                if key.lower() not in ignored and not key.lower().startswith("utm_")]
        query = urlencode(sorted(kept)) if kept else ""
        return urlunsplit((parts.scheme.lower(), host, path or "/", query, ""))
    except (TypeError, ValueError):
        return ""


def _player_identity(frame_url, parent_frame_url):
    """Return a stable player-frame identity, never a document/frame instance ID."""
    frame = _stable_page_identity(frame_url)
    if not frame:
        return ""
    parent = _stable_page_identity(parent_frame_url)
    return parent + "\\n" + frame

def browser_cookie_scope_allows_url(context, target_url, *, allow_denied_exact=False):
    """Return whether an observed Cookie may be sent to this host/directory URL.

    HTTP 403 remains unusable by default. The narrowly scoped override is only for
    a Cookie-only retry of the exact selected AES-128 key URL, never a key response.
    """
    if not isinstance(context, dict):
        return False
    try:
        host, _path, directory, target_secure = _resource(target_url)
    except (TypeError, ValueError):
        return False
    context_host = str(context.get("host") or "").strip().lower().rstrip(".")
    cookie_host = str(context.get("cookie_host") or "").strip().lower().rstrip(".")
    context_directory = str(context.get("directory") or "")
    if not host or host != context_host or host != cookie_host:
        return False
    if not directory or directory != context_directory:
        return False
    try:
        status = int(context.get("browser_status", 0) or 0)
    except (TypeError, ValueError, OverflowError):
        return False
    if status not in (200, 206):
        # Cookie matching follows RFC cookie scope, not URL query values.
        # For a denied response, require the same document-selected resource path
        # and identical scheme/host/effective port; never treat the 403 as success.
        try:
            target_parts = urlsplit(str(target_url))
            target_port = target_parts.port or (443 if target_parts.scheme.lower() == "https" else 80)
            context_port = int(context.get("port", 0) or 0)
        except (TypeError, ValueError, OverflowError):
            return False
        exact_denied_path = bool(
            allow_denied_exact and status == 403
            and target_parts.scheme.lower() == str(context.get("scheme") or "").lower()
            and host == context_host
            and target_port == context_port
            and target_parts.path == str(context.get("path") or "")
        )
        if not exact_denied_path:
            return False
    if not str(context.get("cookie") or ""):
        return False
    # The browser's raw Cookie request header does not expose each cookie's
    # individual Secure flag, so an HTTPS-observed Cookie is treated as Secure.
    if bool(context.get("secure")) and not target_secure:
        return False
    return True


def browser_cookie_redirect_allowed(cookie_host, cookie_directory, cookie_secure, target_url):
    """Keep a forwarded Cookie on the observed host and directory; never downgrade Secure."""
    expected_host = str(cookie_host or "").strip().lower().rstrip(".")
    if not expected_host:
        return False
    try:
        target_host, _path, target_directory, target_secure = _resource(target_url)
    except (TypeError, ValueError):
        return False
    if target_host != expected_host:
        return False
    expected_directory = str(cookie_directory or "")
    if expected_directory and target_directory != expected_directory:
        return False
    if bool(cookie_secure) and not target_secure:
        return False
    return True


def browser_context_observed_host(contexts, target_host):
    """Whether a usable browser segment sample exists for this exact media host."""
    expected_host = str(target_host or "").strip().lower().rstrip(".")
    if not expected_host:
        return False
    for context in contexts or ():
        if not isinstance(context, dict):
            continue
        context_host = str(context.get("host") or "").strip().lower().rstrip(".")
        try:
            status = int(context.get("browser_status", 0) or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        if context_host == expected_host and context.get("context_usable") and status in (200, 206):
            return True
    return False


class HlsBrowserContextCache:
    def __init__(self, ttl_seconds=300.0):
        self.ttl_seconds = max(30.0, min(900.0, float(ttl_seconds)))
        self._lock = threading.RLock()
        self._sessions = {}

    def clear(self):
        with self._lock:
            self._sessions.clear()

    def _expire(self, now):
        for key, session in list(self._sessions.items()):
            rows = [
                row for row in session.get("entries", [])
                if now - float(row.get("last_seen", 0.0) or 0.0) <= self.ttl_seconds
            ]
            if rows:
                session["entries"] = rows
                session["updated_at"] = max(float(row["last_seen"]) for row in rows)
            else:
                self._sessions.pop(key, None)

    def store(
        self, *, raw_url, browser_status, tab_id, frame_id, page_identity,
        cookie="", cookie_host="", referer="", origin="", user_agent="",
        request_headers=None, resource_type="", response_mime="", response_size=0,
        frame_url="", parent_frame_url="", frame_document_id="",
        cookie_source="none", partition_key_available=False, partitioned_cookie_count=0,
        unpartitioned_cookie_count=0, now=None,
    ):
        try:
            host, path, directory, secure = _resource(raw_url)
            status, tab, frame = int(browser_status), int(tab_id), int(frame_id)
        except (TypeError, ValueError, OverflowError):
            return False
        page = str(page_identity or "").strip()[:2048]
        if not (100 <= status <= 599) or tab < 0 or frame < 0 or not page:
            return False

        raw_cookie = str(cookie or "")
        safe_cookie_host = str(cookie_host or "").strip().lower().rstrip(".")
        if (
            not raw_cookie or safe_cookie_host != host or len(raw_cookie) > 16384
            or any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in raw_cookie)
        ):
            raw_cookie, safe_cookie_host = "", ""

        safe_origin = ""
        if origin:
            try:
                parts = urlsplit(str(origin))
                if (
                    parts.scheme.lower() in ("http", "https") and parts.hostname
                    and not parts.path.strip("/") and not parts.query and not parts.fragment
                    and len(str(origin)) <= 1024
                    and not any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in str(origin))
                ):
                    safe_origin = str(origin)
            except (TypeError, ValueError):
                pass

        ua = str(user_agent or "").strip()
        if len(ua) > 1024 or any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in ua):
            ua = ""
        safe_frame_url = _web_url(frame_url, 4096)
        safe_parent_frame_url = _web_url(parent_frame_url, 4096)
        safe_document_id = str(frame_document_id or "").strip()[:256]
        if any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in safe_document_id):
            safe_document_id = ""
        safe_resource_type = re.sub(r"[^a-z0-9_-]", "", str(resource_type or "").lower())[:32]
        safe_response_mime = re.sub(
            r"[^a-z0-9.+/-]", "", str(response_mime or "").split(";", 1)[0].lower()
        )[:128]
        try:
            safe_response_size = int(response_size or 0)
        except (TypeError, ValueError, OverflowError):
            safe_response_size = 0
        if safe_response_size < 0 or safe_response_size > (1 << 40):
            safe_response_size = 0
        player_identity = _player_identity(safe_frame_url, safe_parent_frame_url)
        safe_cookie_source = re.sub(r"[^a-z0-9-]", "", str(cookie_source or "none").lower())[:40]
        if safe_cookie_source not in {"none", "request-header", "unpartitioned-cookie-store", "partitioned-cookie-store", "combined-cookie-stores"}:
            safe_cookie_source = "none"
        safe_partitioned_cookie_count = max(0, min(1000, int(partitioned_cookie_count or 0)))
        safe_unpartitioned_cookie_count = max(0, min(1000, int(unpartitioned_cookie_count or 0)))
        current = time.time() if now is None else float(now)
        url_signature = _aes128_request_signature(raw_url)
        row = {
            **url_signature,
            "host": host, "path": path, "directory": directory, "secure": secure,
            "browser_status": status, "cookie": raw_cookie, "cookie_host": safe_cookie_host,
            "referer": _web_url(referer, 4096), "origin": safe_origin, "user_agent": ua,
            "request_headers": _safe_headers(request_headers),
            "resource_type": safe_resource_type, "response_mime": safe_response_mime,
            "response_size": safe_response_size,
            "frame_url": safe_frame_url, "parent_frame_url": safe_parent_frame_url,
            "frame_document_id": safe_document_id, "player_identity": player_identity,
            "cookie_source": safe_cookie_source,
            "partition_key_available": bool(partition_key_available),
            "partitioned_cookie_count": safe_partitioned_cookie_count,
            "unpartitioned_cookie_count": safe_unpartitioned_cookie_count,
            "last_seen": current,
        }
        key = (tab, frame, page)
        with self._lock:
            self._expire(current)
            session = self._sessions.setdefault(key, {"updated_at": current, "entries": []})
            rows = [item for item in session["entries"] if item.get("url_sha256") != row["url_sha256"]]
            rows.append(row)
            rows.sort(key=lambda item: float(item.get("last_seen", 0.0) or 0.0), reverse=True)
            session["entries"] = rows[:64]
            session["updated_at"] = current
            if len(self._sessions) > 128:
                ordered = sorted(self._sessions.items(), key=lambda pair: pair[1].get("updated_at", 0))
                for old_key, _ in ordered[:len(self._sessions) - 128]:
                    self._sessions.pop(old_key, None)
        return True

    def touch(
        self, *, raw_url, browser_status, tab_id, frame_id, page_identity,
        frame_document_id, resource_type, response_size, now=None,
    ):
        """Refresh an existing exact request row without replacing credentials."""
        try:
            signature = _aes128_request_signature(raw_url)
            status, tab, frame = int(browser_status), int(tab_id), int(frame_id)
            document = str(frame_document_id or "").strip()[:256]
            size = int(response_size)
            current = time.time() if now is None else float(now)
        except (TypeError, ValueError, OverflowError, UnicodeError):
            return False
        page = str(page_identity or "").strip()[:2048]
        resource = re.sub(r"[^a-z0-9_-]", "", str(resource_type or "").lower())[:32]
        fingerprint = str(signature.get("url_sha256") or "")
        if (status not in (200, 206) or tab < 0 or frame < 0 or not document
            or any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in document)
            or not page or resource != "xmlhttprequest" or size < 16384 or size > 67108864
            or not re.fullmatch(r"[0-9a-f]{64}", fingerprint)):
            return False
        key = (tab, frame, page)
        with self._lock:
            self._expire(current)
            session = self._sessions.get(key)
            if not isinstance(session, dict):
                return False
            for row in session.get("entries", []):
                try:
                    exact = (row.get("url_sha256") == fingerprint
                        and str(row.get("frame_document_id") or "").strip() == document
                        and int(row.get("browser_status", 0) or 0) == status
                        and int(row.get("response_size", 0) or 0) == size
                        and str(row.get("resource_type") or "").lower() == resource)
                except (TypeError, ValueError, OverflowError):
                    exact = False
                if exact:
                    row["last_seen"] = max(current, float(row.get("last_seen", 0.0) or 0.0))
                    session["updated_at"] = row["last_seen"]
                    return True
        return False

    def match_worker_response(
        self, *, tab_id, frame_id, document_id, response_size,
        now=None, max_age_seconds=30.0,
    ):
        """Correlate a Worker decrypt input with one exact-document successful XHR response.

        This is metadata-only: returned values never include raw URLs, query values,
        cookies, request headers, or response bodies. Ambiguous matches fail closed.
        """
        try:
            tab, frame = int(tab_id), int(frame_id)
            size = int(response_size)
            document = str(document_id or "").strip()[:256]
            age_limit = max(0.0, min(120.0, float(max_age_seconds)))
            current = time.time() if now is None else float(now)
        except (TypeError, ValueError, OverflowError):
            return {"status": "invalid", "match_count": 0}
        if (tab < 0 or frame < 0 or not document or
                any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in document) or
                size <= 0 or size > (1 << 40)):
            return {"status": "invalid", "match_count": 0}
        with self._lock:
            self._expire(current)
            candidates = []
            for key, session in self._sessions.items():
                if key[0] != tab or key[1] != frame:
                    continue
                for row in session.get("entries", []):
                    try:
                        seen_at = float(row.get("last_seen", 0.0) or 0.0)
                        row_size = int(row.get("response_size", 0) or 0)
                        status = int(row.get("browser_status", 0) or 0)
                    except (TypeError, ValueError, OverflowError):
                        continue
                    age = current - seen_at
                    if (str(row.get("frame_document_id") or "").strip() != document
                            or row_size != size or status not in (200, 206)
                            or str(row.get("resource_type") or "").lower() != "xmlhttprequest"
                            or age < 0 or age > age_limit):
                        continue
                    candidates.append((row, age))
            # Identical URL hashes represent one browser request retained in one
            # or more page buckets; count distinct resources, not cache references.
            distinct = {}
            for row, age in candidates:
                fingerprint = str(row.get("url_sha256") or "")
                if not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
                    continue
                previous = distinct.get(fingerprint)
                if previous is None or age < previous[1]:
                    distinct[fingerprint] = (row, age)
            if not distinct:
                return {"status": "none", "match_count": 0, "response_size": size}
            if len(distinct) != 1:
                return {"status": "ambiguous", "match_count": len(distinct), "response_size": size}
            row, age = next(iter(distinct.values()))
            return {
                "status": "unique",
                "match_count": 1,
                "host": str(row.get("host") or "")[:253],
                "response_mime": str(row.get("response_mime") or "")[:128],
                "resource_type": "xmlhttprequest",
                "browser_status": int(row.get("browser_status", 0) or 0),
                "response_size": size,
                "url_fingerprint": str(row.get("url_sha256") or "")[:16],
                "age_ms": max(0, min(120000, int(age * 1000))),
            }

    def match_worker_response_v356(
        self, *, tab_id, frame_id, document_id, response_size, page_identity,
        frame_url="", parent_frame_url="", now=None, max_age_seconds=30.0,
    ):
        """Correlate a Worker decrypt input to a unique same-page/frame XHR response.

        Exact document IDs are preferred. A missing document ID may use a narrowly
        scoped fallback only when page identity, frame identity, stable player
        identity, response size, status, transport, freshness and URL uniqueness
        all agree. A different non-empty document ID is never overridden.
        This returns metadata only; no URL, query, cookie, header, or body is exposed.
        """
        try:
            tab, frame = int(tab_id), int(frame_id)
            size = int(response_size)
            document = str(document_id or "").strip()[:256]
            page = str(page_identity or "").strip()[:2048]
            age_limit = max(0.0, min(60.0, float(max_age_seconds)))
            current = time.time() if now is None else float(now)
        except (TypeError, ValueError, OverflowError):
            return {"status": "invalid", "match_count": 0}
        if (
            tab < 0 or frame < 0 or not document or not page
            or any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in document)
            or size <= 0 or size > 67108864
        ):
            return {"status": "invalid", "match_count": 0}
        target_player = _player_identity(frame_url, parent_frame_url)
        if not target_player:
            return {"status": "invalid-player-identity", "match_count": 0}

        exact_candidates = []
        missing_document_candidates = []
        mismatched_document_count = 0
        with self._lock:
            self._expire(current)
            for key, session in self._sessions.items():
                if key != (tab, frame, page):
                    continue
                for row in session.get("entries", []):
                    try:
                        seen_at = float(row.get("last_seen", 0.0) or 0.0)
                        row_size = int(row.get("response_size", 0) or 0)
                        status = int(row.get("browser_status", 0) or 0)
                    except (TypeError, ValueError, OverflowError):
                        continue
                    age = current - seen_at
                    if (
                        row_size != size or status not in (200, 206)
                        or str(row.get("resource_type") or "").lower() != "xmlhttprequest"
                        or age < 0 or age > age_limit
                        or str(row.get("player_identity") or "") != target_player
                    ):
                        continue
                    row_document = str(row.get("frame_document_id") or "").strip()
                    if row_document == document:
                        exact_candidates.append((row, age))
                    elif not row_document:
                        missing_document_candidates.append((row, age))
                    else:
                        mismatched_document_count += 1

        def distinct_rows(items):
            distinct = {}
            for row, age in items:
                fingerprint = str(row.get("url_sha256") or "")
                if not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
                    continue
                previous = distinct.get(fingerprint)
                if previous is None or age < previous[1]:
                    distinct[fingerprint] = (row, age)
            return list(distinct.values())

        exact = distinct_rows(exact_candidates)
        if len(exact) == 1:
            row, age = exact[0]
            return {
                "version": "V356", "status": "unique-exact-document",
                "match_basis": "exact-page-frame-document-size",
                "match_count": 1, "identity_confirmed": True,
                "host": str(row.get("host") or "")[:253],
                "response_mime": str(row.get("response_mime") or "")[:128],
                "resource_type": "xmlhttprequest",
                "browser_status": int(row.get("browser_status", 0) or 0),
                "response_size": size,
                "url_fingerprint": str(row.get("url_sha256") or "")[:16],
                "age_ms": max(0, min(60000, int(age * 1000))),
                "missing_document_candidates": len(distinct_rows(missing_document_candidates)),
                "mismatched_document_candidates": mismatched_document_count,
            }
        if len(exact) > 1:
            return {
                "version": "V356", "status": "ambiguous-exact-document",
                "match_basis": "exact-page-frame-document-size",
                "match_count": len(exact), "identity_confirmed": False,
                "missing_document_candidates": len(distinct_rows(missing_document_candidates)),
                "mismatched_document_candidates": mismatched_document_count,
            }

        missing = distinct_rows(missing_document_candidates)
        if len(missing) == 1:
            row, age = missing[0]
            return {
                "version": "V356", "status": "unique-page-frame-missing-document",
                "match_basis": "same-page-frame-player-size-unique-document-absent",
                "match_count": 1, "identity_confirmed": False,
                "host": str(row.get("host") or "")[:253],
                "response_mime": str(row.get("response_mime") or "")[:128],
                "resource_type": "xmlhttprequest",
                "browser_status": int(row.get("browser_status", 0) or 0),
                "response_size": size,
                "url_fingerprint": str(row.get("url_sha256") or "")[:16],
                "age_ms": max(0, min(60000, int(age * 1000))),
                "missing_document_candidates": 1,
                "mismatched_document_candidates": mismatched_document_count,
            }
        if len(missing) > 1:
            return {
                "version": "V356", "status": "ambiguous-page-frame",
                "match_basis": "same-page-frame-player-size-unique-document-absent",
                "match_count": len(missing), "identity_confirmed": False,
                "missing_document_candidates": len(missing),
                "mismatched_document_candidates": mismatched_document_count,
            }
        if mismatched_document_count:
            return {
                "version": "V356", "status": "document-mismatch",
                "match_count": 0, "identity_confirmed": False,
                "missing_document_candidates": 0,
                "mismatched_document_candidates": mismatched_document_count,
            }
        return {
            "version": "V356", "status": "none",
            "match_count": 0, "identity_confirmed": False,
            "missing_document_candidates": 0,
            "mismatched_document_candidates": 0,
        }

    def get(
        self, *, stream, fragment_url, page_identities, now=None,
        allowed_resource_url_hashes=None, allowed_resource_paths=None,
        max_age_seconds=None, minimum_seen_at=None,
        allow_denied_exact_cookie=False, allow_exact_denied_headers=False,
    ):
        if not isinstance(stream, dict):
            return None
        try:
            tab, frame = int(stream.get("tab_id", -1)), int(stream.get("frame_id", -1))
            host, _path, directory, _secure = _resource(fragment_url)
        except (TypeError, ValueError, OverflowError):
            return None
        pages = {str(value).strip()[:2048] for value in page_identities if str(value).strip()}
        page_locations = {value.split("?", 1)[0] for value in pages}
        if tab < 0 or not pages:
            return None
        current = time.time() if now is None else float(now)
        max_age = None
        if max_age_seconds is not None:
            try:
                max_age = max(0.0, min(3600.0, float(max_age_seconds)))
            except (TypeError, ValueError, OverflowError):
                return None
        min_seen = None
        if minimum_seen_at is not None:
            try:
                min_seen = float(minimum_seen_at)
            except (TypeError, ValueError, OverflowError):
                return None
        target_signature = _aes128_request_signature(fragment_url)
        exact_hash = target_signature["url_sha256"]
        allowed_hashes = None
        if allowed_resource_url_hashes is not None:
            allowed_hashes = {
                str(value).strip().lower()
                for value in allowed_resource_url_hashes
                if re.fullmatch(r"[0-9a-fA-F]{64}", str(value).strip())
            }
            # An explicitly supplied but empty allowlist means no browser sample
            # is proven to belong to the selected HLS playlist.
            if not allowed_hashes:
                return None
        allowed_paths = None
        if allowed_resource_paths is not None:
            allowed_paths = set()
            for value in allowed_resource_paths:
                if isinstance(value, (tuple, list)) and len(value) == 2:
                    allowed_host = str(value[0] or "").strip().lower().rstrip(".")
                    allowed_path = str(value[1] or "").strip()
                    if re.fullmatch(r"[a-z0-9.-]{1,253}", allowed_host) and allowed_path.startswith("/") and not any(
                        part in (".", "..") for part in allowed_path.split("/")
                    ):
                        allowed_paths.add((allowed_host, allowed_path))
            # Empty explicit path allowlists are fail-closed.
            if not allowed_paths:
                return None
        target_player = _player_identity(stream.get("frame_url"), stream.get("parent_frame_url"))
        target_document = str(stream.get("frame_document_id") or "").strip()
        with self._lock:
            self._expire(current)
            candidates = []
            for key, session in self._sessions.items():
                if key[0] != tab:
                    continue
                session_entries = session.get("entries", [])
                same_document_session = bool(
                    frame >= 0 and target_document and key[1] == frame
                    and key[2].split("?", 1)[0] in page_locations
                    and any(
                        str(row.get("frame_document_id") or "").strip() == target_document
                        for row in session_entries
                    )
                )
                if key[2] not in pages and not same_document_session:
                    continue
                relevant = [
                    row for row in session.get("entries", [])
                    if (max_age is None or current - float(row.get("last_seen", 0.0) or 0.0) <= max_age)
                    and (min_seen is None or float(row.get("last_seen", 0.0) or 0.0) >= min_seen)
                    and (
                        (allowed_hashes is None and allowed_paths is None)
                        or (allowed_hashes is not None and row.get("url_sha256") in allowed_hashes)
                        or (allowed_paths is not None and (row.get("host"), row.get("path")) in allowed_paths)
                        or (
                            allow_denied_exact_cookie
                            and row.get("browser_status") in (200, 206, 403)
                            and row.get("scheme") == target_signature.get("scheme")
                            and row.get("host") == host
                            and row.get("port") == target_signature.get("port")
                            and row.get("path") == target_signature.get("path")
                            and bool(row.get("cookie"))
                            and browser_cookie_scope_allows_url(
                                row, fragment_url,
                                allow_denied_exact=bool(row.get("browser_status") == 403),
                            )
                        )
                    )
                    and (
                        row.get("url_sha256") == exact_hash
                        or (
                            allowed_paths is not None
                            and (row.get("host"), row.get("path")) in allowed_paths
                            and row.get("browser_status") in (200, 206)
                        )
                        or (
                            row.get("host") == host
                            and row.get("directory") == directory
                            and bool(row.get("cookie"))
                            and browser_cookie_scope_allows_url(
                                row, fragment_url,
                                allow_denied_exact=bool(
                                    allow_denied_exact_cookie
                                    and row.get("browser_status") == 403
                                    and row.get("scheme") == target_signature.get("scheme")
                                    and row.get("port") == target_signature.get("port")
                                    and row.get("path") == target_signature.get("path")
                                ),
                            )
                        )
                    )
                ]
                if relevant:
                    candidates.append((key, relevant))
            if not candidates:
                return None

            # Prefer the exact frame, but reject it when its known player identity
            # proves that the iframe has been replaced by another player.
            exact_frames = [item for item in candidates if frame >= 0 and item[0][1] == frame]
            selected = []
            scope = ""
            if exact_frames:
                compatible_exact = [
                    item for item in exact_frames
                    if (not target_player or all(
                        (not row.get("player_identity") or row.get("player_identity") == target_player)
                        and (not target_document or not row.get("frame_document_id")
                             or row.get("frame_document_id") == target_document)
                        for row in item[1]
                    ))
                ]
                if compatible_exact:
                    selected = compatible_exact
                    scope = "exact-frame-stable-player" if target_player else "exact-frame"
                elif target_player and target_document:
                    # Same frame ID with a different document ID is navigation,
                    # not an iframe-ID rotation. Never borrow another document browser Cookie
                    # merely because the frame URL happens to match.
                    return None

            if not selected and target_player:
                stable_matches = [
                    item for item in candidates
                    if item[0][1] != frame and any(
                        row.get("player_identity") == target_player for row in item[1]
                    )
                ]
                if stable_matches:
                    # A frame recreation can leave a short-lived sample under both
                    # old and new frame IDs. The newest matching player session wins.
                    stable_matches.sort(
                        key=lambda item: max(float(row.get("last_seen", 0.0) or 0.0)
                                             for row in item[1] if row.get("player_identity") == target_player),
                        reverse=True,
                    )
                    selected = [stable_matches[0]]
                    scope = "same-tab-page-stable-player-frame-recreated"

            if not selected and not target_player:
                if len(candidates) == 1 and all(
                    not row.get("player_identity")
                    for _key, rows in candidates for row in rows
                ):
                    selected = candidates
                    scope = "same-tab-page-unique-frame-fallback"
                else:
                    # Missing player identity must not borrow a browser sample
                    # that is now known to belong to a specific iframe/player.
                    return None
            if not selected:
                return None

            selected_rows = [row for _key, rows in selected for row in rows]
            exact_rows = [row for row in selected_rows if row.get("url_sha256") == exact_hash]
            if exact_rows:
                chosen, exact = max(exact_rows, key=lambda row: row["last_seen"]), True
            else:
                good_rows = [
                    row for row in selected_rows
                    if (
                        row.get("browser_status") in (200, 206)
                        or (
                            allow_denied_exact_cookie
                            and row.get("browser_status") in (200, 206, 403)
                            and row.get("scheme") == target_signature.get("scheme")
                            and row.get("host") == host
                            and row.get("port") == target_signature.get("port")
                            and row.get("path") == target_signature.get("path")
                            and bool(row.get("cookie"))
                            and browser_cookie_scope_allows_url(
                                row, fragment_url, allow_denied_exact=True
                            )
                        )
                    )
                    and (
                        (
                            allowed_paths is not None
                            and (row.get("host"), row.get("path")) in allowed_paths
                        )
                        or (
                            row.get("host") == host and row.get("directory") == directory
                            and bool(row.get("cookie"))
                            and browser_cookie_scope_allows_url(
                                row, fragment_url,
                                allow_denied_exact=bool(allow_denied_exact_cookie and row.get("browser_status") == 403)
                            )
                        )
                    )
                    and (not target_player or row.get("player_identity") in ("", target_player))
                ]
                if not good_rows:
                    return None
                chosen, exact = max(good_rows, key=lambda row: row["last_seen"]), False

            result = dict(chosen)
            result["request_headers"] = dict(chosen.get("request_headers") or {})
            result["match_scope"] = (
                "exact-url" if exact else
                "same-host-same-selected-playlist-path" if (
                    allowed_paths is not None and (result.get("host"), result.get("path")) in allowed_paths
                ) else scope + "-same-host-same-directory-cookie"
            )
            result.update({
                "url_exact": bool(exact),
                "scheme_equal": result.get("scheme") == target_signature.get("scheme"),
                "host_equal": result.get("host") == target_signature.get("host"),
                "effective_port_equal": result.get("port") == target_signature.get("port"),
                "path_equal": result.get("path") == target_signature.get("path"),
                "query_present_equal": result.get("query_present") == target_signature.get("query_present"),
                "query_pair_count_equal": result.get("query_pair_count") == target_signature.get("query_pair_count"),
                "query_key_set_equal": result.get("query_key_sha256") == target_signature.get("query_key_sha256"),
                "query_value_equal": result.get("query_sha256") == target_signature.get("query_sha256"),
            })
            result["context_frame_id"] = int(selected[0][0][1])
            result["context_usable"] = int(chosen.get("browser_status", 0)) in (200, 206)
            path_exact_cookie_scope = bool(
                result.get("scheme_equal") and result.get("host_equal")
                and result.get("effective_port_equal") and result.get("path_equal")
            )
            result["cookie_usable"] = browser_cookie_scope_allows_url(
                result, fragment_url,
                allow_denied_exact=bool(allow_denied_exact_cookie and (exact or path_exact_cookie_scope)),
            )
            chosen_status = int(chosen.get("browser_status", 0) or 0)
            chosen_mime = str(chosen.get("response_mime") or "").split(";", 1)[0].strip().lower()
            chosen_size = int(chosen.get("response_size", 0) or 0)
            non_key_response = bool(
                chosen_status == 403
                or chosen_mime in {
                    "application/json", "text/json", "application/xml", "text/xml",
                    "text/html", "application/xhtml+xml", "application/javascript",
                    "text/javascript",
                }
                or chosen_mime.endswith(("+json", "+xml"))
                or chosen_size != 16
            )
            result["cookie_only_usable"] = bool(
                allow_denied_exact_cookie
                and chosen_status in (200, 206, 403)
                and non_key_response
                and path_exact_cookie_scope
                and result["cookie_usable"] and str(result.get("cookie") or "")
                and str(result.get("cookie_host") or "").lower() == host
            )
            safe_request_headers = dict(result.get("request_headers") or {})
            same_exact_document = bool(
                exact and target_document
                and frame >= 0 and int(result.get("context_frame_id", -1)) == frame
                and str(result.get("frame_document_id") or "") == target_document
            )
            request_header_evidence = bool(
                safe_request_headers
                or str(result.get("referer") or "")
                or str(result.get("origin") or "")
                or str(result.get("user_agent") or "")
            )
            result["request_header_only_usable"] = bool(
                allow_exact_denied_headers
                and not result["cookie_only_usable"]
                and exact and chosen_status == 403
                and result.get("resource_type") == "xmlhttprequest"
                and same_exact_document
                and path_exact_cookie_scope
                and request_header_evidence
            )
            if not result["context_usable"] and not result["cookie_only_usable"] and not result["request_header_only_usable"]:
                result["cookie"] = ""
                result["cookie_host"] = ""
                result["request_headers"] = {}
                result["reason"] = "exact-browser-resource-response-was-not-readable"
            elif result["request_header_only_usable"]:
                result["cookie"] = ""
                result["cookie_host"] = ""
                result["cookie_usable"] = False
                result["reason"] = "exact-key-http-403-request-headers-only"
            elif result["cookie_only_usable"]:
                result["reason"] = (
                    "exact-key-http-403-cookie-context-only"
                    if exact and chosen_status == 403
                    else "same-document-key-path-non-key-response-cookie-context-only"
                )
            return result


def _aes128_request_signature(raw_url):
    """Return comparison-only URL parts without retaining signed query material."""
    parts = urlsplit(str(raw_url or ""))
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower().rstrip(".")
    if scheme not in ("http", "https") or not host or parts.username or parts.password:
        raise ValueError("invalid-aes128-resource-url")
    default_port = 443 if scheme == "https" else 80
    port = parts.port or default_port
    path = parts.path or "/"
    if not path.startswith("/") or "\\" in path or any(ord(ch) < 0x20 for ch in path):
        raise ValueError("invalid-aes128-resource-path")
    pairs = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=False)
    query_keys = sorted(str(key) for key, _value in pairs)
    return {
        "url_sha256": hashlib.sha256(str(raw_url).encode("utf-8", "strict")).hexdigest(),
        "scheme": scheme,
        "host": host,
        "port": int(port),
        "path": path,
        "query_present": bool(parts.query),
        "query_pair_count": len(pairs),
        "query_key_sha256": hashlib.sha256("\n".join(query_keys).encode("utf-8")).hexdigest(),
        "query_sha256": hashlib.sha256(parts.query.encode("utf-8")).hexdigest(),
    }


class HlsBrowserKeyResponseCache:
    """Short-lived, page/document-scoped in-memory AES-128 response bytes.

    Only validated 16-byte response bodies are retained. URL query text and key
    bytes are never serialized or logged; key buffers are overwritten on eviction.
    """

    def __init__(self, ttl_seconds=120.0, max_entries=32):
        self.ttl_seconds = max(15.0, min(300.0, float(ttl_seconds)))
        self.max_entries = max(1, min(64, int(max_entries)))
        self._lock = threading.RLock()
        self._entries = {}

    @staticmethod
    def _wipe(entry):
        body = entry.get("body") if isinstance(entry, dict) else None
        if isinstance(body, bytearray):
            body[:] = b"\x00" * len(body)

    def _expire(self, now):
        for key, entry in list(self._entries.items()):
            if now - float(entry.get("last_seen", 0.0) or 0.0) > self.ttl_seconds:
                self._wipe(entry)
                self._entries.pop(key, None)

    def clear(self):
        with self._lock:
            for entry in self._entries.values():
                self._wipe(entry)
            self._entries.clear()

    def store(
        self, *, raw_url, body, browser_status, method, resource_type,
        response_mime, response_size, tab_id, frame_id, document_id,
        page_identity, now=None,
    ):
        try:
            signature = _aes128_request_signature(raw_url)
            status = int(browser_status)
            tab, frame = int(tab_id), int(frame_id)
            declared_size = int(response_size or 0)
            raw_body = body if isinstance(body, (bytes, bytearray, memoryview)) else b""
            body_buffer = bytearray(raw_body)
        except (TypeError, ValueError, OverflowError, UnicodeError):
            return False
        mime = re.sub(
            r"[^a-z0-9.+/-]", "",
            str(response_mime or "").split(";", 1)[0].strip().lower()
        )[:128]
        method_value = str(method or "").strip().upper()
        resource_type_value = re.sub(r"[^a-z0-9_-]", "", str(resource_type or "").lower())[:32]
        page = str(page_identity or "").strip()[:2048]
        document = str(document_id or "").strip()[:256]
        valid_mime = not (
            mime in {"application/json", "text/json", "application/xml", "text/xml",
                     "text/html", "application/xhtml+xml", "application/javascript",
                     "text/javascript"}
            or mime.endswith("+json") or mime.endswith("+xml")
            or "javascript" in mime or "html" in mime or "xml" in mime
        )
        if (
            status != 200 or method_value != "GET" or resource_type_value not in {"xmlhttprequest", "media", "other"}
            or len(body_buffer) != 16 or (declared_size > 0 and declared_size != 16)
            or declared_size < 0 or not valid_mime or tab < 0 or frame < 0
            or not page or not document
        ):
            body_buffer[:] = b"\x00" * len(body_buffer)
            return False
        current = time.monotonic() if now is None else float(now)
        cache_key = (tab, frame, document, page, signature["url_sha256"])
        entry = {
            **signature,
            "tab_id": tab,
            "frame_id": frame,
            "document_id": document,
            "page_identity": page,
            "browser_status": status,
            "method": method_value,
            "resource_type": resource_type_value,
            "response_mime": mime,
            "response_size": len(body_buffer),
            "body_sha256": hashlib.sha256(body_buffer).hexdigest(),
            "body": body_buffer,
            "evidence_source": "browser-http-response",
            "last_seen": current,
        }
        with self._lock:
            self._expire(current)
            previous = self._entries.pop(cache_key, None)
            if previous:
                self._wipe(previous)
            self._entries[cache_key] = entry
            while len(self._entries) > self.max_entries:
                oldest_key = min(
                    self._entries,
                    key=lambda item: float(self._entries[item].get("last_seen", 0.0) or 0.0)
                )
                self._wipe(self._entries.pop(oldest_key, {}))
        return True

    def store_runtime_key(
        self, *, raw_url, body, tab_id, frame_id, document_id, page_identity,
        evidence_source="cryptojs-aes-decrypt", now=None,
    ):
        """Store a page/Worker AES-128 runtime key under its pending exact key URL."""
        runtime_source = str(evidence_source or "").strip().lower()
        resource_type = {
            "cryptojs-aes-decrypt": "cryptojs-aes128",
            "webcrypto-import-key": "webcrypto-aes128",
        }.get(runtime_source, "")
        body_buffer = bytearray(body if isinstance(body, (bytes, bytearray, memoryview)) else b"")
        try:
            signature = _aes128_request_signature(raw_url)
            tab, frame = int(tab_id), int(frame_id)
            page = str(page_identity or "").strip()[:2048]
            document = str(document_id or "").strip()[:256]
        except (TypeError, ValueError, OverflowError, UnicodeError):
            body_buffer[:] = b"\x00" * len(body_buffer)
            return False
        if (
            len(body_buffer) != 16 or not resource_type or tab < 0 or frame < 0 or not page or not document
            or any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in document)
        ):
            body_buffer[:] = b"\x00" * len(body_buffer)
            return False
        current = time.monotonic() if now is None else float(now)
        cache_key = (tab, frame, document, page, signature["url_sha256"])
        entry = {
            **signature,
            "tab_id": tab,
            "frame_id": frame,
            "document_id": document,
            "page_identity": page,
            "browser_status": 0,
            "method": "RUNTIME",
            "resource_type": resource_type,
            "response_mime": "",
            "response_size": 16,
            "body_sha256": hashlib.sha256(body_buffer).hexdigest(),
            "body": body_buffer,
            "evidence_source": runtime_source,
            "last_seen": current,
        }
        with self._lock:
            self._expire(current)
            previous = self._entries.pop(cache_key, None)
            if previous:
                self._wipe(previous)
            self._entries[cache_key] = entry
            while len(self._entries) > self.max_entries:
                oldest_key = min(
                    self._entries,
                    key=lambda item: float(self._entries[item].get("last_seen", 0.0) or 0.0)
                )
                self._wipe(self._entries.pop(oldest_key, {}))
        return True

    def take_for_resource(
        self, *, stream, key_url, page_identities, key_resource_count,
        now=None, max_age_seconds=120.0,
    ):
        """Consume one unique exact URL sample, or a single-key query variant."""
        if not isinstance(stream, dict):
            return None
        try:
            tab, frame = int(stream.get("tab_id", -1)), int(stream.get("frame_id", -1))
            document = str(stream.get("frame_document_id") or "").strip()[:256]
            target = _aes128_request_signature(key_url)
            key_count = int(key_resource_count)
            max_age = max(0.0, min(300.0, float(max_age_seconds)))
        except (TypeError, ValueError, OverflowError, UnicodeError):
            return None
        pages = {
            str(value).strip()[:2048]
            for value in (page_identities or ())
            if str(value).strip()
        }
        if tab < 0 or frame < 0 or not document or not pages or key_count < 1:
            return None
        current = time.monotonic() if now is None else float(now)
        with self._lock:
            self._expire(current)
            eligible = [
                (cache_key, entry)
                for cache_key, entry in self._entries.items()
                if cache_key[0] == tab and cache_key[1] == frame
                and cache_key[2] == document and cache_key[3] in pages
                and current - float(entry.get("last_seen", 0.0) or 0.0) <= max_age
                and (
                    (
                        entry.get("evidence_source") in {"cryptojs-aes-decrypt", "webcrypto-import-key"}
                        and entry.get("browser_status") == 0
                        and entry.get("method") == "RUNTIME"
                        and entry.get("resource_type") in {"cryptojs-aes128", "webcrypto-aes128"}
                    )
                    or (
                        entry.get("browser_status") == 200
                        and entry.get("method") == "GET"
                        and entry.get("resource_type") in {"xmlhttprequest", "media", "other"}
                    )
                )
                and isinstance(entry.get("body"), bytearray)
                and len(entry["body"]) == 16
            ]
            exact = [
                pair for pair in eligible
                if pair[1].get("url_sha256") == target["url_sha256"]
            ]
            match_scope = "exact-url"
            chosen = exact if exact else []
            if not chosen and key_count == 1:
                variants = [
                    pair for pair in eligible
                    if pair[1].get("evidence_source") not in {"cryptojs-aes-decrypt", "webcrypto-import-key"}
                    and pair[1].get("scheme") == target["scheme"]
                    and pair[1].get("host") == target["host"]
                    and pair[1].get("port") == target["port"]
                    and pair[1].get("path") == target["path"]
                    and pair[1].get("url_sha256") != target["url_sha256"]
                    and pair[1].get("query_sha256") != target["query_sha256"]
                ]
                if len(variants) == 1:
                    chosen = variants
                    match_scope = "same-origin-path-single-key-query-variant"
            if len(chosen) != 1:
                return None
            cache_key, entry = chosen[0]
            body_copy = bytearray(entry["body"])
            metadata = {
                "match_scope": match_scope,
                "url_exact": match_scope == "exact-url",
                "scheme_equal": entry.get("scheme") == target["scheme"],
                "host_equal": entry.get("host") == target["host"],
                "effective_port_equal": entry.get("port") == target["port"],
                "path_equal": entry.get("path") == target["path"],
                "query_present_equal": entry.get("query_present") == target["query_present"],
                "query_pair_count_equal": entry.get("query_pair_count") == target["query_pair_count"],
                "query_key_set_equal": entry.get("query_key_sha256") == target["query_key_sha256"],
                "query_value_equal": entry.get("query_sha256") == target["query_sha256"],
                "browser_status": entry.get("browser_status", 0),
                "method": entry.get("method", ""),
                "resource_type": entry.get("resource_type", ""),
                "response_mime": entry.get("response_mime", ""),
                "response_size": entry.get("response_size", 0),
                "body_sha256": entry.get("body_sha256", ""),
                "evidence_source": entry.get("evidence_source", "browser-http-response"),
                "key_url_sha256": target["url_sha256"],
                "browser_url_sha256": entry.get("url_sha256", ""),
                "query_fingerprints_logged": False,
            }
            self._wipe(entry)
            self._entries.pop(cache_key, None)
            metadata["body"] = body_copy
            return metadata



class HlsPageKeyReplayCommandQueue:
    """One-shot, exact-document commands for selected HLS AES-128 key URLs."""

    def __init__(self, ttl_seconds=20.0, max_entries=64):
        self.ttl_seconds = max(5.0, min(60.0, float(ttl_seconds)))
        self.max_entries = max(1, min(128, int(max_entries)))
        self._lock = threading.RLock()
        self._entries = {}

    def _expire(self, now):
        for request_id, entry in list(self._entries.items()):
            if now - float(entry.get("created_at", 0.0) or 0.0) > self.ttl_seconds:
                self._entries.pop(request_id, None)

    def clear(self):
        with self._lock:
            self._entries.clear()

    def enqueue(self, *, tab_id, frame_id, document_id, page_identities,
                key_url, job_id="", now=None):
        try:
            tab, frame = int(tab_id), int(frame_id)
            document = str(document_id or "").strip()[:256]
            raw_url = str(key_url or "").strip()
            parts = urlsplit(raw_url)
            if (
                tab < 0 or frame < 0 or not document
                or not raw_url or len(raw_url) > 8192
                or parts.scheme.lower() not in ("http", "https")
                or not parts.hostname or parts.username or parts.password or parts.fragment
            ):
                return {"ok": False, "reason": "invalid-owner-or-key-url"}
            pages = {
                str(value or "").strip()[:2048]
                for value in (page_identities or ())
                if str(value or "").strip()
            }
            if not pages:
                return {"ok": False, "reason": "missing-page-identity"}
            safe_job = str(job_id or "").strip()[:64]
        except (TypeError, ValueError, OverflowError):
            return {"ok": False, "reason": "invalid-command-fields"}

        current = time.monotonic() if now is None else float(now)
        url_hash = hashlib.sha256(raw_url.encode("utf-8", "replace")).hexdigest()
        with self._lock:
            self._expire(current)
            for entry in self._entries.values():
                if (
                    entry.get("tab_id") == tab
                    and entry.get("frame_id") == frame
                    and entry.get("document_id") == document
                    and entry.get("url_sha256") == url_hash
                ):
                    return {"ok": False, "reason": "duplicate-pending-command"}
            request_id = uuid.uuid4().hex[:24]
            self._entries[request_id] = {
                "tab_id": tab,
                "frame_id": frame,
                "document_id": document,
                "page_identities": pages,
                "url": raw_url,
                "url_sha256": url_hash,
                "job_id": safe_job,
                "created_at": current,
            }
            while len(self._entries) > self.max_entries:
                oldest = min(
                    self._entries,
                    key=lambda key: float(self._entries[key].get("created_at", 0.0) or 0.0),
                )
                self._entries.pop(oldest, None)
        return {"ok": True, "request_id": request_id}

    def take(self, *, tab_id, frame_id, document_id, page_identity, now=None):
        try:
            tab, frame = int(tab_id), int(frame_id)
            document = str(document_id or "").strip()[:256]
            page = str(page_identity or "").strip()[:2048]
        except (TypeError, ValueError, OverflowError):
            return None
        if tab < 0 or frame < 0 or not document or not page:
            return None
        current = time.monotonic() if now is None else float(now)
        with self._lock:
            self._expire(current)
            matches = [
                (request_id, entry)
                for request_id, entry in self._entries.items()
                if entry.get("tab_id") == tab
                and entry.get("frame_id") == frame
                and entry.get("document_id") == document
                and page in entry.get("page_identities", set())
            ]
            if not matches:
                return None
            request_id, entry = min(
                matches, key=lambda pair: float(pair[1].get("created_at", 0.0) or 0.0)
            )
            self._entries.pop(request_id, None)
            return {
                "request_id": request_id,
                "job_id": str(entry.get("job_id") or ""),
                "url": str(entry.get("url") or ""),
            }



class HlsPageFragmentProbeCommandQueue:
    """One-shot exact-document commands for a single selected HLS media fragment."""

    def __init__(self, ttl_seconds=60.0, max_entries=32):
        self.ttl_seconds = max(10.0, min(120.0, float(ttl_seconds)))
        self.max_entries = max(1, min(64, int(max_entries)))
        self._lock = threading.RLock()
        self._entries = {}

    def _expire(self, now):
        for request_id, entry in list(self._entries.items()):
            if now - float(entry.get("created_at", 0.0) or 0.0) > self.ttl_seconds:
                self._entries.pop(request_id, None)

    def clear(self):
        with self._lock:
            self._entries.clear()

    def enqueue(
        self, *, tab_id, frame_id, document_id, page_identities,
        fragment_url, fragment_ordinal, job_id="", now=None,
    ):
        try:
            tab, frame = int(tab_id), int(frame_id)
            document = str(document_id or "").strip()[:256]
            raw_url = str(fragment_url or "").strip()
            parts = urlsplit(raw_url)
            ordinal = int(fragment_ordinal)
            pages = {
                str(value or "").strip()[:2048]
                for value in (page_identities or ())
                if str(value or "").strip()
            }
            if (
                tab < 0 or frame < 0 or not document
                or not raw_url or len(raw_url) > 8192
                or parts.scheme.lower() not in ("http", "https")
                or not parts.hostname or parts.username or parts.password or parts.fragment
                or ordinal < 1 or ordinal > 10000000 or not pages
            ):
                return {"ok": False, "reason": "invalid-owner-or-fragment-url"}
            safe_job = str(job_id or "").strip()[:64]
        except (TypeError, ValueError, OverflowError):
            return {"ok": False, "reason": "invalid-command-fields"}

        current = time.monotonic() if now is None else float(now)
        url_hash = hashlib.sha256(raw_url.encode("utf-8", "replace")).hexdigest()
        with self._lock:
            self._expire(current)
            for entry in self._entries.values():
                if (
                    entry.get("tab_id") == tab
                    and entry.get("frame_id") == frame
                    and entry.get("document_id") == document
                    and entry.get("url_sha256") == url_hash
                ):
                    return {"ok": False, "reason": "duplicate-pending-command"}
            request_id = uuid.uuid4().hex[:24]
            self._entries[request_id] = {
                "tab_id": tab, "frame_id": frame, "document_id": document,
                "page_identities": pages, "url": raw_url, "url_sha256": url_hash,
                "fragment_ordinal": ordinal, "job_id": safe_job, "created_at": current,
            }
            while len(self._entries) > self.max_entries:
                oldest = min(
                    self._entries,
                    key=lambda key: float(self._entries[key].get("created_at", 0.0) or 0.0),
                )
                self._entries.pop(oldest, None)
        return {"ok": True, "request_id": request_id}

    def take(self, *, tab_id, frame_id, document_id, page_identity, now=None):
        try:
            tab, frame = int(tab_id), int(frame_id)
            document = str(document_id or "").strip()[:256]
            page = str(page_identity or "").strip()[:2048]
        except (TypeError, ValueError, OverflowError):
            return None
        if tab < 0 or frame < 0 or not document or not page:
            return None
        current = time.monotonic() if now is None else float(now)
        with self._lock:
            self._expire(current)
            matches = [
                (request_id, entry) for request_id, entry in self._entries.items()
                if entry.get("tab_id") == tab and entry.get("frame_id") == frame
                and entry.get("document_id") == document
                and page in entry.get("page_identities", set())
            ]
            if not matches:
                return None
            request_id, entry = min(
                matches, key=lambda pair: float(pair[1].get("created_at", 0.0) or 0.0)
            )
            self._entries.pop(request_id, None)
            return {
                "request_id": request_id, "job_id": str(entry.get("job_id") or ""),
                "url": str(entry.get("url") or ""),
                "fragment_ordinal": int(entry.get("fragment_ordinal", 0) or 0),
            }


HLS_PAGE_FRAGMENT_PROBE_COMMAND_QUEUE = HlsPageFragmentProbeCommandQueue()


HLS_PAGE_KEY_REPLAY_COMMAND_QUEUE = HlsPageKeyReplayCommandQueue()


HLS_BROWSER_KEY_RESPONSE_CACHE = HlsBrowserKeyResponseCache()


HLS_BROWSER_CONTEXT_CACHE = HlsBrowserContextCache()

class BrowserPlayerWorkerSourceCacheV356:
    """Short-lived exact-document XHR response metadata used to correlate Worker inputs.

    The player network observer already knows the exact registered frame document.
    Keep only host/MIME/status/size and a one-way URL fingerprint in RAM; never keep
    URLs, document IDs, request headers, cookies, or bodies in diagnostics or files.
    """

    def __init__(self, ttl_seconds=120.0, max_entries=4096):
        self.ttl_seconds = max(15.0, min(300.0, float(ttl_seconds)))
        self.max_entries = max(128, min(8192, int(max_entries)))
        self._lock = threading.RLock()
        self._entries = {}

    def clear(self):
        with self._lock:
            self._entries.clear()

    def _expire(self, now):
        for key, rows in list(self._entries.items()):
            kept = [
                row for row in rows
                if 0 <= now - float(row.get("last_seen", 0.0) or 0.0) <= self.ttl_seconds
            ]
            if kept:
                self._entries[key] = kept
            else:
                self._entries.pop(key, None)

    def store(
        self, *, event, tab_id, frame_id, document_id, url_fingerprint,
        page_host, frame_host, resource_host, method, resource_type,
        browser_status, response_mime, response_size,
        document_id_present, document_id_match, request_start_observed,
        now=None,
    ):
        try:
            tab, frame = int(tab_id), int(frame_id)
            status, size = int(browser_status), int(response_size)
            document = str(document_id or "").strip()[:256]
            fingerprint = str(url_fingerprint or "").strip().lower()
            current = time.time() if now is None else float(now)
        except (TypeError, ValueError, OverflowError):
            return False
        safe_host = lambda value: (
            str(value or "").strip().lower().rstrip(".")
        )
        page = safe_host(page_host)
        player = safe_host(frame_host)
        host = safe_host(resource_host)
        mime = str(response_mime or "").split(";", 1)[0].strip().lower()[:128]
        verb = str(method or "").strip().upper()
        kind = str(resource_type or "").strip().lower()
        if (
            str(event or "").strip().lower() not in {"response-headers", "response-complete"}
            or tab < 0 or frame < 0 or not document
            or any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in document)
            or not re.fullmatch(r"[0-9a-f]{64}", fingerprint)
            or not re.fullmatch(r"[a-z0-9.-]{1,253}", page) or ".." in page
            or not re.fullmatch(r"[a-z0-9.-]{1,253}", player) or ".." in player
            or not re.fullmatch(r"[a-z0-9.-]{1,253}", host) or ".." in host
            or verb != "GET" or kind != "xmlhttprequest"
            or status not in (200, 206)
            or not 1 <= size <= 67108864
            or not re.fullmatch(r"[a-z0-9.+-]{1,64}/[a-z0-9.+-]{1,64}", mime)
            or document_id_present is not True or document_id_match is not True
            or request_start_observed is not True
        ):
            return False
        key = (tab, frame, document)
        row = {
            "url_fingerprint": fingerprint,
            "page_host": page,
            "frame_host": player,
            "host": host,
            "response_mime": mime,
            "browser_status": status,
            "response_size": size,
            "resource_type": kind,
            "method": verb,
            "last_seen": current,
        }
        with self._lock:
            self._expire(current)
            rows = [item for item in self._entries.get(key, []) if item.get("url_fingerprint") != fingerprint]
            rows.append(row)
            rows.sort(key=lambda item: float(item.get("last_seen", 0.0) or 0.0), reverse=True)
            self._entries[key] = rows[:256]
            while sum(len(items) for items in self._entries.values()) > self.max_entries:
                oldest_key = min(
                    self._entries,
                    key=lambda candidate: max(
                        float(item.get("last_seen", 0.0) or 0.0)
                        for item in self._entries[candidate]
                    ) if self._entries[candidate] else 0.0,
                )
                self._entries.pop(oldest_key, None)
        return True

    def match(
        self, *, tab_id, frame_id, document_id, response_size,
        page_host="", frame_host="", now=None, max_age_seconds=45.0,
    ):
        """Return a unique response-size candidate from the exact active document."""
        try:
            tab, frame = int(tab_id), int(frame_id)
            size = int(response_size)
            document = str(document_id or "").strip()[:256]
            current = time.time() if now is None else float(now)
            age_limit = max(0.0, min(120.0, float(max_age_seconds)))
        except (TypeError, ValueError, OverflowError):
            return {"version": "V356", "status": "invalid", "match_count": 0}
        if (
            tab < 0 or frame < 0 or not document
            or any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in document)
            or not 1 <= size <= 67108864
        ):
            return {"version": "V356", "status": "invalid", "match_count": 0}
        expected_page = str(page_host or "").strip().lower().rstrip(".")
        expected_frame = str(frame_host or "").strip().lower().rstrip(".")
        key = (tab, frame, document)
        with self._lock:
            self._expire(current)
            candidates = []
            for row in self._entries.get(key, []):
                try:
                    seen = float(row.get("last_seen", 0.0) or 0.0)
                    row_size = int(row.get("response_size", 0) or 0)
                    status = int(row.get("browser_status", 0) or 0)
                except (TypeError, ValueError, OverflowError):
                    continue
                age = current - seen
                if (
                    row_size != size or status not in (200, 206)
                    or row.get("resource_type") != "xmlhttprequest"
                    or row.get("method") != "GET"
                    or age < 0 or age > age_limit
                    or (expected_page and row.get("page_host") != expected_page)
                    or (expected_frame and row.get("frame_host") != expected_frame)
                ):
                    continue
                candidates.append((row, age))
        distinct = {}
        for row, age in candidates:
            fingerprint = str(row.get("url_fingerprint") or "")
            if not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
                continue
            previous = distinct.get(fingerprint)
            if previous is None or age < previous[1]:
                distinct[fingerprint] = (row, age)
        if len(distinct) != 1:
            return {
                "version": "V356",
                "status": "ambiguous-exact-document" if len(distinct) > 1 else "none",
                "match_basis": "exact-tab-frame-document-xhr-response-size",
                "match_count": len(distinct),
                "document_scope_confirmed": True,
                "body_identity_match": False,
            }
        row, age = next(iter(distinct.values()))
        return {
            "version": "V356",
            "status": "unique-exact-document-size-candidate",
            "match_basis": "exact-tab-frame-document-xhr-response-size",
            "candidate_source": "browser-player-network-response-headers-or-complete",
            "match_count": 1,
            "document_scope_confirmed": True,
            "body_identity_match": False,
            "host": str(row.get("host") or "")[:253],
            "response_mime": str(row.get("response_mime") or "")[:128],
            "resource_type": "xmlhttprequest",
            "browser_status": int(row.get("browser_status", 0) or 0),
            "response_size": size,
            "url_fingerprint": str(row.get("url_fingerprint") or "")[:16],
            "age_ms": max(0, min(120000, int(age * 1000))),
        }


BROWSER_PLAYER_WORKER_SOURCE_CACHE_V356 = BrowserPlayerWorkerSourceCacheV356()



def collect_cookie_backed_browser_contexts(
    cache, *, stream, fragment_urls, page_identities, now=None, max_contexts=32,
    max_age_seconds=None, minimum_seen_at=None, extra_resource_urls=(),
):
    """Return Cookie-backed contexts only from exact resources authorized by the selected playlist."""
    result, seen = [], set()
    try:
        limit = max(1, min(32, int(max_contexts)))
    except (TypeError, ValueError, OverflowError):
        limit = 32
    normalized_urls = []
    seen_urls = set()
    for raw_url in tuple(fragment_urls or ()) + tuple(extra_resource_urls or ()):
        value = str(raw_url or "").strip()
        if value and value not in seen_urls:
            seen_urls.add(value)
            normalized_urls.append(value)
    # A same-host/directory Cookie may be reused only when its source response
    # URL is explicitly parsed from the selected playlist: media/map fragments
    # or an AES-128 key URI. Unrelated page/ad traffic is never authorization.
    allowed_hashes = {
        hashlib.sha256(raw_url.encode("utf-8", "replace")).hexdigest()
        for raw_url in normalized_urls
    }
    for fragment_url in normalized_urls:
        context = cache.get(
            stream=stream, fragment_url=fragment_url,
            page_identities=page_identities, now=now,
            allowed_resource_url_hashes=allowed_hashes,
            max_age_seconds=max_age_seconds, minimum_seen_at=minimum_seen_at,
        )
        if not isinstance(context, dict) or not context.get("context_usable"):
            continue
        try:
            status = int(context.get("browser_status", 0) or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        if status not in (200, 206) or not context.get("cookie_usable") or not str(context.get("cookie") or ""):
            continue
        if not browser_cookie_scope_allows_url(context, fragment_url):
            continue
        key=(str(context.get("host") or "").lower(),str(context.get("directory") or ""))
        if not key[0] or key in seen:
            continue
        seen.add(key); result.append(context)
        if len(result)>=limit: break
    return result


def sanitize_worker_source_v355(value, *, worker_input_bytes=0):
    """Validate Worker-local ArrayBuffer provenance without retaining URLs or payloads."""
    try:
        expected_input = int(worker_input_bytes)
    except (TypeError, ValueError, OverflowError):
        expected_input = 0

    def empty(status):
        return {
            "version": "V355",
            "status": status,
            "transport": "",
            "host": "",
            "browser_http_status": 0,
            "response_mime": "",
            "response_bytes": 0,
            "input_bytes": max(0, min(67108864, expected_input)),
            "age_ms": 0,
            "body_identity_match": False,
        }

    if not isinstance(value, dict):
        return empty("not-observed")
    status = str(value.get("status") or "")
    if status == "not-observed":
        return empty("not-observed")
    if status not in {"exact-buffer", "same-buffer-view"} or value.get("version") != "V355":
        return empty("invalid")
    transport = str(value.get("transport") or "").lower()
    host = str(value.get("host") or "").lower().rstrip(".")
    mime = str(value.get("response_mime") or "").split(";", 1)[0].strip().lower()
    try:
        http_status = int(value.get("browser_http_status", 0))
        response_bytes = int(value.get("response_bytes", 0))
        input_bytes = int(value.get("input_bytes", 0))
        age_ms = int(value.get("age_ms", -1))
    except (TypeError, ValueError, OverflowError):
        return empty("invalid")
    if (
        transport not in {"fetch", "xmlhttprequest"}
        or not re.fullmatch(r"[a-z0-9.-]{1,253}", host)
        or ".." in host
        or not re.fullmatch(r"[a-z0-9.+-]{1,64}/[a-z0-9.+-]{1,64}", mime)
        or http_status not in (200, 206)
        or not 1 <= response_bytes <= 67108864
        or not 1 <= input_bytes <= 67108864
        or input_bytes != expected_input
        or not 0 <= age_ms <= 120000
        or value.get("body_identity_match") is not True
    ):
        return empty("invalid")
    if status == "exact-buffer" and response_bytes != input_bytes:
        return empty("invalid")
    if status == "same-buffer-view" and response_bytes < input_bytes:
        return empty("invalid")
    return {
        "version": "V355",
        "status": status,
        "transport": transport,
        "host": host,
        "browser_http_status": http_status,
        "response_mime": mime,
        "response_bytes": response_bytes,
        "input_bytes": input_bytes,
        "age_ms": age_ms,
        "body_identity_match": True,
    }

class BrowserPlayerWorkerSourceUrlCacheV363:
    """Twenty-second raw URL cache for a unique exact-document Worker input candidate.

    The URL exists only in process memory for a short, bounded interval so the
    recorder can issue a one-byte direct-access probe. It is never returned by
    diagnostics, serialized, or written to disk. A response-size match is
    explicitly a candidate, not body-identity proof.
    """

    def __init__(self, ttl_seconds=20.0, max_entries=256):
        self.ttl_seconds = max(1.0, min(30.0, float(ttl_seconds)))
        self.max_entries = max(32, min(512, int(max_entries)))
        self._lock = threading.RLock()
        self._entries = {}

    def _expire(self, now):
        for key, row in list(self._entries.items()):
            if not 0 <= now - float(row.get("seen_at", 0.0) or 0.0) <= self.ttl_seconds:
                self._entries.pop(key, None)

    def clear(self):
        with self._lock:
            self._entries.clear()

    def store(
        self, *, raw_url, url_fingerprint, tab_id, frame_id, document_id,
        page_host, frame_host, method, resource_type, browser_status,
        response_mime, response_size, document_id_present,
        document_id_match, request_start_observed, now=None,
    ):
        try:
            url = str(raw_url or "")
            signature = _aes128_request_signature(url)
            fingerprint = str(url_fingerprint or "").strip().lower()
            tab, frame = int(tab_id), int(frame_id)
            document = str(document_id or "").strip()[:256]
            status, size = int(browser_status), int(response_size)
            current = time.monotonic() if now is None else float(now)
        except (TypeError, ValueError, OverflowError, UnicodeError):
            return False
        page = str(page_host or "").strip().lower().rstrip(".")
        player = str(frame_host or "").strip().lower().rstrip(".")
        mime = re.sub(r"[^a-z0-9.+/-]", "", str(response_mime or "").split(";", 1)[0].lower())[:128]
        if (
            len(url) > 8192 or not re.fullmatch(r"[0-9a-f]{64}", fingerprint)
            or signature["url_sha256"] != fingerprint
            or tab < 0 or frame < 0 or not document
            or any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in document)
            or not re.fullmatch(r"[a-z0-9.-]{1,253}", page) or ".." in page
            or not re.fullmatch(r"[a-z0-9.-]{1,253}", player) or ".." in player
            or str(method or "").strip().upper() != "GET"
            or str(resource_type or "").strip().lower() != "xmlhttprequest"
            or status not in (200, 206)
            or not 16384 <= size <= 67108864
            or size % 16 != 0
            or not re.fullmatch(r"[a-z0-9.+-]{1,64}/[a-z0-9.+-]{1,64}", mime)
            or document_id_present is not True
            or document_id_match is not True
            or request_start_observed is not True
        ):
            return False
        key = (tab, frame, document, fingerprint)
        row = {
            "url": url, "url_fingerprint": fingerprint, "tab_id": tab,
            "frame_id": frame, "document_id": document, "page_host": page,
            "frame_host": player, "browser_status": status,
            "response_size": size, "response_mime": mime,
            "resource_type": "xmlhttprequest", "method": "GET",
            "seen_at": current,
        }
        with self._lock:
            self._expire(current)
            self._entries[key] = row
            while len(self._entries) > self.max_entries:
                oldest = min(self._entries, key=lambda item: self._entries[item]["seen_at"])
                self._entries.pop(oldest, None)
        return True

    def match(
        self, *, tab_id, frame_id, document_id, response_size,
        page_host="", frame_host="", now=None, max_age_seconds=20.0,
    ):
        try:
            tab, frame = int(tab_id), int(frame_id)
            size = int(response_size)
            document = str(document_id or "").strip()[:256]
            current = time.monotonic() if now is None else float(now)
            age_limit = max(0.0, min(self.ttl_seconds, float(max_age_seconds)))
        except (TypeError, ValueError, OverflowError):
            return {"status": "invalid", "match_count": 0}
        if tab < 0 or frame < 0 or not document or not 16384 <= size <= 67108864:
            return {"status": "invalid", "match_count": 0}
        expected_page = str(page_host or "").strip().lower().rstrip(".")
        expected_frame = str(frame_host or "").strip().lower().rstrip(".")
        with self._lock:
            self._expire(current)
            candidates = []
            for key, row in self._entries.items():
                if key[:3] != (tab, frame, document):
                    continue
                age = current - float(row.get("seen_at", 0.0) or 0.0)
                if (
                    int(row.get("response_size", 0) or 0) != size
                    or int(row.get("browser_status", 0) or 0) not in (200, 206)
                    or age < 0 or age > age_limit
                    or (expected_page and row.get("page_host") != expected_page)
                    or (expected_frame and row.get("frame_host") != expected_frame)
                ):
                    continue
                candidates.append((row, age))
        distinct = {}
        for row, age in candidates:
            fingerprint = str(row.get("url_fingerprint") or "")
            previous = distinct.get(fingerprint)
            if previous is None or age < previous[1]:
                distinct[fingerprint] = (row, age)
        if len(distinct) != 1:
            return {
                "status": "ambiguous" if len(distinct) > 1 else "none",
                "match_count": len(distinct), "response_size": size,
            }
        row, age = next(iter(distinct.values()))
        return {
            "status": "unique-exact-document-response-size",
            "match_count": 1, "source_url": str(row.get("url") or ""),
            "host": str(row.get("frame_host") or "")[:253],
            "resource_host": str(row.get("page_host") or "")[:253],
            "response_mime": str(row.get("response_mime") or "")[:128],
            "browser_status": int(row.get("browser_status", 0) or 0),
            "response_size": size,
            "url_fingerprint": str(row.get("url_fingerprint") or "")[:16],
            "age_ms": max(0, min(10000, int(age * 1000))),
            "body_identity_match": False,
        }


BROWSER_PLAYER_WORKER_SOURCE_URL_CACHE_V363 = BrowserPlayerWorkerSourceUrlCacheV363()

