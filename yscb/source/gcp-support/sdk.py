"""Public SDK facade for gcp-support 2.0 (DTOs, TaskRefs, exceptions, and stateless GcpTransport)."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import PurePosixPath
import random
import ssl
import time
from types import MappingProxyType
from typing import BinaryIO, Callable, Final, Iterator, Literal, Mapping, Optional, Protocol
import urllib.error
import urllib.parse
import urllib.request
import uuid

from core.surface.sdk import (
    ErrorCode,
    SemanticUri,
    TaskContext,
    TaskOutcome,
    TaskRef,
    YscbError,
)
from core.surface.sdk.advanced import JsonObject, JsonValue

_RESUMABLE_CHUNK_ALIGN_BYTES: Final[int] = 256 * 1024
_AUTO_RESUMABLE_THRESHOLD_BYTES: Final[int] = 5 * 1024 * 1024
_TOKEN_PREEMPTIVE_REFRESH_MS: Final[int] = 60_000
_DOWNLOAD_CHUNK_BYTES: Final[int] = 256 * 1024
_DEFAULT_HTTP_TIMEOUT_SEC: Final[float] = 30.0
_MAX_RETRY_ATTEMPTS: Final[int] = 4
_IDEMPOTENT_HTTP_METHODS: Final[frozenset[str]] = frozenset({"GET", "HEAD", "PUT", "DELETE"})
_RETRYABLE_STATUS_CODES: Final[frozenset[int]] = frozenset({429, 500, 502, 503, 504})


class _HttpResponseLike(Protocol):
    """Minimal readable HTTP response contract compatible with urllib HTTPResponse and test doubles."""

    status: int
    headers: Mapping[str, str]

    def read(self, amt: Optional[int] = None) -> bytes: ...

    def close(self) -> None: ...

    def __enter__(self) -> _HttpResponseLike: ...

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None: ...


HttpOpener = Callable[[urllib.request.Request, float], _HttpResponseLike]


class GcpResumableSessionExpiredError(YscbError):
    """Raised when an existing resumable upload session URI returns HTTP 404 or 410 Gone."""

    def __init__(self, status_code: int, message: str = "Resumable upload session expired.") -> None:
        super().__init__(ErrorCode.TRANSPORT_LOST, f"{message} (HTTP {status_code})")
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class EnsureTokenInput:
    """Single-flight access token request; failed_access_token deduplicates concurrent 401 refreshes."""

    required_scopes: tuple[str, ...] = ()
    failed_access_token: Optional[str] = None
    force_refresh: bool = False


@dataclass(frozen=True, slots=True)
class GcpAccessGrant:
    """Short-lived access token and effective quota project grant (never includes refresh_token)."""

    access_token: str
    effective_quota_project_id: str
    expires_at_ms: int
    granted_scopes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GcpRestRequest:
    """Typed JSON REST request contract for Google Cloud and Workspace APIs."""

    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    url: str
    params: Mapping[str, str] = field(default_factory=dict)
    headers: Mapping[str, str] = field(default_factory=dict)
    body: Optional[JsonValue] = None
    if_match_etag: Optional[str] = None
    include_quota_project: bool = False
    idempotent: Optional[bool] = None
    required_scopes: tuple[str, ...] = ()
    timeout_sec: Optional[float] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "params", MappingProxyType(dict(self.params)))
        object.__setattr__(self, "headers", MappingProxyType(dict(self.headers)))


@dataclass(frozen=True, slots=True)
class GcpRestResponse:
    """Normalized JSON REST response envelope."""

    status_code: int
    headers: Mapping[str, str]
    body: JsonValue
    etag: Optional[str] = None


@dataclass(frozen=True, slots=True)
class GcpPollOperationRequest:
    """AIP-151 long-running operation polling request (defaults include_quota_project=True)."""

    operation_url: str
    include_quota_project: bool = True
    required_scopes: tuple[str, ...] = ()
    poll_interval_sec: float = 2.0
    max_poll_interval_sec: float = 15.0
    timeout_sec: float = 1800.0


@dataclass(frozen=True, slots=True)
class GcpOperationResult:
    """Completed AIP-151 operation result (done=True without error; response may be None)."""

    name: str
    metadata: Optional[JsonObject]
    response: Optional[JsonObject]


GCP_ENSURE_TOKEN_REF: Final[TaskRef[EnsureTokenInput, GcpAccessGrant]] = TaskRef(
    "gcp-support.ensure_token", EnsureTokenInput, GcpAccessGrant
)
GCP_REST_CALL_REF: Final[TaskRef[GcpRestRequest, GcpRestResponse]] = TaskRef(
    "gcp-support.rest_call", GcpRestRequest, GcpRestResponse
)
GCP_POLL_OPERATION_REF: Final[TaskRef[GcpPollOperationRequest, GcpOperationResult]] = TaskRef(
    "gcp-support.poll_operation", GcpPollOperationRequest, GcpOperationResult
)


def _default_urlopen(req: urllib.request.Request, timeout_sec: float) -> _HttpResponseLike:
    ctx = ssl.create_default_context()
    return urllib.request.urlopen(req, timeout=timeout_sec, context=ctx)


def _normalize_headers(raw_headers: Mapping[str, str]) -> Mapping[str, str]:
    out: dict[str, str] = {}
    for k, v in raw_headers.items():
        out[str(k).lower()] = str(v)
    return MappingProxyType(out)


def _append_query_params(url: str, params: Mapping[str, str]) -> str:
    if not params:
        return url
    parts = urllib.parse.urlsplit(url)
    existing = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    for k, v in params.items():
        existing.append((k, v))
    new_query = urllib.parse.urlencode(existing)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, new_query, parts.fragment))


def _decode_json_body(raw_bytes: bytes) -> JsonValue:
    if not raw_bytes:
        return None
    try:
        return json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return raw_bytes.decode("utf-8", errors="replace")


def _extract_http_error_summary(exc: urllib.error.HTTPError) -> tuple[int, str, Mapping[str, str]]:
    try:
        code = int(exc.code)
        hdrs = _normalize_headers(dict(exc.headers.items())) if exc.headers is not None else MappingProxyType({})
        try:
            body_bytes = exc.read()
        except OSError:
            body_bytes = b""
    finally:
        exc.close()
    detail = body_bytes.decode("utf-8", errors="replace").strip()
    if len(detail) > 512:
        detail = detail[:512] + "..."
    return code, detail, hdrs


def _map_http_status_error(status: int, detail: str, url: str) -> YscbError:
    if status in (401, 403):
        return YscbError(ErrorCode.ACCESS_DENIED, f"Google API HTTP {status} for {url}: {detail}")
    if status in (408, 504):
        return YscbError(ErrorCode.TASK_TIMEOUT, f"Google API HTTP {status} timeout for {url}: {detail}")
    if status >= 500 or status == 429:
        return YscbError(ErrorCode.TRANSPORT_LOST, f"Google API HTTP {status} for {url}: {detail}")
    return YscbError(ErrorCode.BUSINESS_FAILURE, f"Google API HTTP {status} for {url}: {detail}")


def _unwrap_token_outcome(out: TaskOutcome[GcpAccessGrant]) -> GcpAccessGrant:
    if not out.ok:
        if out.error is not None:
            out.error.raise_as_exception()
        raise YscbError(ErrorCode.ACCESS_DENIED, "Failed to obtain GCP access grant.")
    if not isinstance(out.value, GcpAccessGrant):
        raise YscbError(ErrorCode.BUSINESS_FAILURE, "Unexpected payload type from gcp-support.ensure_token.")
    return out.value


def _is_idempotent_request(req: GcpRestRequest) -> bool:
    if req.idempotent is not None:
        return req.idempotent
    if req.method in _IDEMPOTENT_HTTP_METHODS:
        return True
    if req.if_match_etag:
        return True
    for k in req.headers:
        low = k.lower()
        if low in ("if-match", "if-generation-match"):
            return True
    return False


def _sleep_backoff(ctx: TaskContext, attempt: int, retry_after_header: Optional[str]) -> None:
    delay = min(16.0, (0.5 * (2**attempt)) + random.uniform(0.0, 0.25))
    if retry_after_header:
        try:
            parsed = float(retry_after_header.strip())
            if parsed > 0.0:
                delay = min(30.0, parsed)
        except ValueError:
            pass
    deadline = time.monotonic() + delay
    while True:
        ctx.cancel_token.raise_if_cancelled()
        rem = deadline - time.monotonic()
        if rem <= 0.0:
            return
        time.sleep(min(0.2, rem))


def _parse_range_last_byte(range_header: Optional[str]) -> int:
    if not range_header:
        return -1
    clean = range_header.strip().lower()
    if not clean.startswith("bytes="):
        return -1
    span = clean[len("bytes=") :].split(",", 1)[0].strip()
    if "-" not in span:
        return -1
    _, end_s = span.split("-", 1)
    try:
        return int(end_s.strip())
    except ValueError:
        return -1


def _thaw_json(value: object) -> object:
    """Recursively convert frozen MappingProxyType / sequence trees into stdlib JSON-serializable objects."""
    if isinstance(value, Mapping):
        return {str(k): _thaw_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_thaw_json(item) for item in value]
    return value


def _encode_json_compact(value: object) -> bytes:
    """Serialize any JSON value (including DataclassCodec-frozen MappingProxyType) to compact UTF-8 bytes."""
    return json.dumps(_thaw_json(value), separators=(",", ":")).encode("utf-8")


def _read_exact_chunk(stream: BinaryIO, expected_len: int, *, offset: int, total_bytes: int) -> bytes:
    """Read exactly expected_len bytes from stream or fail fast on premature EOF / file truncation."""
    parts: list[bytes] = []
    remaining = expected_len
    while remaining > 0:
        part = stream.read(remaining)
        if not part:
            break
        parts.append(part)
        remaining -= len(part)
    chunk = b"".join(parts)
    if len(chunk) != expected_len:
        raise YscbError(
            ErrorCode.TRANSPORT_LOST,
            f"Upload source truncated during resumable transfer at offset {offset}: "
            f"expected {expected_len} bytes, read {len(chunk)} bytes (total {total_bytes}).",
        )
    return chunk


def _build_multipart_payload(
    metadata: JsonObject,
    content_type: str,
    file_bytes: bytes,
) -> tuple[str, bytes]:
    boundary = f"yscb_gcp_{uuid.uuid4().hex}"
    meta_bytes = _encode_json_compact(metadata)
    parts = [
        f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode("utf-8"),
        meta_bytes,
        f"\r\n--{boundary}\r\nContent-Type: {content_type}\r\n\r\n".encode("utf-8"),
        file_bytes,
        f"\r\n--{boundary}--\r\n".encode("utf-8"),
    ]
    return f"multipart/related; boundary={boundary}", b"".join(parts)


class GcpTransport:
    """Stateless pure-stdlib Google API transport executing inside the caller's TaskContext and ScopedVfs."""

    def __init__(
        self,
        *,
        opener: HttpOpener = _default_urlopen,
        default_timeout_sec: float = _DEFAULT_HTTP_TIMEOUT_SEC,
    ) -> None:
        self._opener = opener
        self._default_timeout_sec = default_timeout_sec
        self._cached_grant: Optional[GcpAccessGrant] = None

    def _ensure_grant(
        self,
        ctx: TaskContext,
        required_scopes: tuple[str, ...],
        *,
        failed_access_token: Optional[str] = None,
    ) -> GcpAccessGrant:
        now_ms = int(time.time() * 1000)
        cached = self._cached_grant
        if (
            cached is not None
            and (failed_access_token is None or cached.access_token != failed_access_token)
            and (cached.expires_at_ms - now_ms) >= _TOKEN_PREEMPTIVE_REFRESH_MS
            and set(required_scopes).issubset(set(cached.granted_scopes))
        ):
            return cached
        outcome = ctx.call(
            GCP_ENSURE_TOKEN_REF,
            EnsureTokenInput(
                required_scopes=required_scopes,
                failed_access_token=failed_access_token,
            ),
        )
        grant = _unwrap_token_outcome(outcome)
        latest = self._cached_grant
        if (
            latest is None
            or latest.access_token == failed_access_token
            or grant.expires_at_ms >= latest.expires_at_ms
            or not set(required_scopes).issubset(set(latest.granted_scopes))
        ):
            self._cached_grant = grant
        return grant

    def _build_auth_headers(
        self,
        grant: GcpAccessGrant,
        *,
        include_quota_project: bool,
        extra_headers: Mapping[str, str] = MappingProxyType({}),
    ) -> dict[str, str]:
        hdrs: dict[str, str] = {str(k): str(v) for k, v in extra_headers.items()}
        hdrs["Authorization"] = f"Bearer {grant.access_token}"
        if include_quota_project and grant.effective_quota_project_id:
            hdrs["X-Goog-User-Project"] = grant.effective_quota_project_id
        return hdrs

    def request_json(self, ctx: TaskContext, req: GcpRestRequest) -> GcpRestResponse:
        """Execute a typed JSON REST call with automatic token refresh and idempotent-only retries."""
        can_retry = _is_idempotent_request(req)
        timeout = req.timeout_sec if req.timeout_sec is not None else self._default_timeout_sec
        full_url = _append_query_params(req.url, req.params)
        payload_bytes: Optional[bytes] = None
        base_headers: dict[str, str] = {str(k): str(v) for k, v in req.headers.items()}
        if req.if_match_etag:
            base_headers["If-Match"] = req.if_match_etag
        if req.body is not None:
            payload_bytes = _encode_json_compact(req.body)
            base_headers.setdefault("Content-Type", "application/json; charset=UTF-8")
        base_headers.setdefault("Accept", "application/json")

        grant = self._ensure_grant(ctx, req.required_scopes)
        retried_401 = False
        attempt = 0
        while True:
            ctx.cancel_token.raise_if_cancelled()
            headers = self._build_auth_headers(
                grant,
                include_quota_project=req.include_quota_project,
                extra_headers=base_headers,
            )
            http_req = urllib.request.Request(full_url, data=payload_bytes, headers=headers, method=req.method)
            try:
                with self._opener(http_req, timeout) as resp:
                    status = int(resp.status)
                    resp_hdrs = _normalize_headers(dict(resp.headers.items()))
                    raw_body = resp.read()
                return GcpRestResponse(
                    status_code=status,
                    headers=resp_hdrs,
                    body=_decode_json_body(raw_body),
                    etag=resp_hdrs.get("etag"),
                )
            except urllib.error.HTTPError as exc:
                status, detail, err_hdrs = _extract_http_error_summary(exc)
                if status == 401 and not retried_401:
                    retried_401 = True
                    grant = self._ensure_grant(ctx, req.required_scopes, failed_access_token=grant.access_token)
                    continue
                if can_retry and status in _RETRYABLE_STATUS_CODES and attempt < _MAX_RETRY_ATTEMPTS:
                    _sleep_backoff(ctx, attempt, err_hdrs.get("retry-after"))
                    attempt += 1
                    continue
                raise _map_http_status_error(status, detail, full_url) from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                if can_retry and attempt < _MAX_RETRY_ATTEMPTS:
                    _sleep_backoff(ctx, attempt, None)
                    attempt += 1
                    continue
                raise YscbError(ErrorCode.TRANSPORT_LOST, f"Network error calling {full_url}: {exc}") from exc

    def _upload_resumable(
        self,
        ctx: TaskContext,
        *,
        method: Literal["POST", "PUT", "PATCH"],
        url: str,
        stream: BinaryIO,
        total_bytes: int,
        content_type: str,
        metadata: Optional[JsonObject],
        chunk_bytes: int,
        resume_session_uri: Optional[str],
        on_session_created: Optional[Callable[[str], None]],
        on_chunk_acked: Optional[Callable[[int, int], None]],
        include_quota_project: bool,
        required_scopes: tuple[str, ...],
        timeout: float,
    ) -> GcpRestResponse:
        grant = self._ensure_grant(ctx, required_scopes)
        session_uri = resume_session_uri
        offset = 0

        if session_uri:
            probe_retried_401 = False
            while True:
                ctx.cancel_token.raise_if_cancelled()
                probe_hdrs = self._build_auth_headers(
                    grant,
                    include_quota_project=include_quota_project,
                    extra_headers={"Content-Length": "0", "Content-Range": f"bytes */{total_bytes}"},
                )
                probe_req = urllib.request.Request(session_uri, data=b"", headers=probe_hdrs, method="PUT")
                try:
                    with self._opener(probe_req, timeout) as resp:
                        status = int(resp.status)
                        resp_hdrs = _normalize_headers(dict(resp.headers.items()))
                        raw_body = resp.read()
                    if status in (200, 201):
                        return GcpRestResponse(status, resp_hdrs, _decode_json_body(raw_body), resp_hdrs.get("etag"))
                    if status == 308:
                        last = _parse_range_last_byte(resp_hdrs.get("range"))
                        offset = (last + 1) if last >= 0 else 0
                    break
                except urllib.error.HTTPError as exc:
                    status, detail, err_hdrs = _extract_http_error_summary(exc)
                    if status == 308:
                        last = _parse_range_last_byte(err_hdrs.get("range"))
                        offset = (last + 1) if last >= 0 else 0
                        break
                    if status == 401 and not probe_retried_401:
                        probe_retried_401 = True
                        grant = self._ensure_grant(ctx, required_scopes, failed_access_token=grant.access_token)
                        continue
                    if status in (404, 410):
                        raise GcpResumableSessionExpiredError(status, detail or "Resumable session expired.") from exc
                    raise _map_http_status_error(status, detail, session_uri) from exc
                except (urllib.error.URLError, TimeoutError, OSError) as exc:
                    raise YscbError(ErrorCode.TRANSPORT_LOST, f"Resumable probe failed for {session_uri}: {exc}") from exc
            if offset > total_bytes:
                raise YscbError(
                    ErrorCode.TRANSPORT_LOST,
                    f"Resumable upload server offset {offset} exceeds total_bytes {total_bytes}.",
                )
        else:
            init_url = _append_query_params(url, {"uploadType": "resumable"})
            init_body = _encode_json_compact(metadata) if metadata is not None else b""
            init_extra: dict[str, str] = {
                "X-Upload-Content-Type": content_type,
                "X-Upload-Content-Length": str(total_bytes),
            }
            if metadata is not None:
                init_extra["Content-Type"] = "application/json; charset=UTF-8"
            init_retried_401 = False
            while True:
                ctx.cancel_token.raise_if_cancelled()
                init_hdrs = self._build_auth_headers(grant, include_quota_project=include_quota_project, extra_headers=init_extra)
                init_req = urllib.request.Request(init_url, data=init_body, headers=init_hdrs, method=method)
                try:
                    with self._opener(init_req, timeout) as resp:
                        resp_hdrs = _normalize_headers(dict(resp.headers.items()))
                        _ = resp.read()
                    session_uri = resp_hdrs.get("location")
                    break
                except urllib.error.HTTPError as exc:
                    status, detail, _ = _extract_http_error_summary(exc)
                    if status == 401 and not init_retried_401:
                        init_retried_401 = True
                        grant = self._ensure_grant(ctx, required_scopes, failed_access_token=grant.access_token)
                        continue
                    raise _map_http_status_error(status, detail, init_url) from exc
                except (urllib.error.URLError, TimeoutError, OSError) as exc:
                    raise YscbError(ErrorCode.TRANSPORT_LOST, f"Resumable initiation failed for {init_url}: {exc}") from exc
            if not session_uri:
                raise YscbError(ErrorCode.TRANSPORT_LOST, f"Resumable upload initiation omitted Location header: {init_url}")
            if on_session_created is not None:
                on_session_created(session_uri)

        if offset > 0:
            stream.seek(offset)

        while True:
            ctx.cancel_token.raise_if_cancelled()
            grant = self._ensure_grant(ctx, required_scopes)
            if total_bytes > 0:
                if offset >= total_bytes:
                    raise YscbError(
                        ErrorCode.TRANSPORT_LOST,
                        f"Resumable upload offset {offset} reached total_bytes {total_bytes} without completion.",
                    )
                expected_len = min(chunk_bytes, total_bytes - offset)
                chunk = _read_exact_chunk(stream, expected_len, offset=offset, total_bytes=total_bytes)
                content_range = f"bytes {offset}-{offset + len(chunk) - 1}/{total_bytes}"
            else:
                chunk = b""
                content_range = "bytes */0"

            chunk_extra = {
                "Content-Type": content_type,
                "Content-Length": str(len(chunk)),
                "Content-Range": content_range,
            }
            chunk_retried_401 = False
            attempt = 0
            while True:
                ctx.cancel_token.raise_if_cancelled()
                chunk_hdrs = self._build_auth_headers(
                    grant,
                    include_quota_project=include_quota_project,
                    extra_headers=chunk_extra,
                )
                put_req = urllib.request.Request(session_uri, data=chunk, headers=chunk_hdrs, method="PUT")
                try:
                    with self._opener(put_req, timeout) as resp:
                        status = int(resp.status)
                        resp_hdrs = _normalize_headers(dict(resp.headers.items()))
                        raw_body = resp.read()
                    break
                except urllib.error.HTTPError as exc:
                    status, detail, resp_hdrs = _extract_http_error_summary(exc)
                    if status == 308:
                        raw_body = b""
                        break
                    if status in (404, 410):
                        raise GcpResumableSessionExpiredError(
                            status, detail or "Resumable session expired during chunk upload."
                        ) from exc
                    if status == 401 and not chunk_retried_401:
                        chunk_retried_401 = True
                        grant = self._ensure_grant(ctx, required_scopes, failed_access_token=grant.access_token)
                        continue
                    if status in _RETRYABLE_STATUS_CODES and attempt < _MAX_RETRY_ATTEMPTS:
                        _sleep_backoff(ctx, attempt, resp_hdrs.get("retry-after"))
                        attempt += 1
                        continue
                    raise _map_http_status_error(status, detail, session_uri) from exc
                except (urllib.error.URLError, TimeoutError, OSError) as exc:
                    raise YscbError(ErrorCode.TRANSPORT_LOST, f"Resumable chunk upload failed for {session_uri}: {exc}") from exc

            if status in (200, 201):
                if on_chunk_acked is not None:
                    on_chunk_acked(total_bytes, total_bytes)
                return GcpRestResponse(status, resp_hdrs, _decode_json_body(raw_body), resp_hdrs.get("etag"))
            if status == 308:
                if total_bytes == 0:
                    raise YscbError(
                        ErrorCode.TRANSPORT_LOST,
                        f"Resumable upload returned HTTP 308 for 0-byte payload: {session_uri}",
                    )
                last = _parse_range_last_byte(resp_hdrs.get("range"))
                if last < 0:
                    raise YscbError(
                        ErrorCode.TRANSPORT_LOST,
                        f"Resumable upload HTTP 308 missing valid Range header: {session_uri}",
                    )
                new_offset = last + 1
                if new_offset <= offset or new_offset > total_bytes:
                    raise YscbError(
                        ErrorCode.TRANSPORT_LOST,
                        f"Resumable upload HTTP 308 did not advance offset cleanly ({offset} -> {new_offset}/{total_bytes}).",
                    )
                offset = new_offset
                stream.seek(offset)
                if on_chunk_acked is not None:
                    on_chunk_acked(offset, total_bytes)
                continue
            raise _map_http_status_error(status, f"Unexpected status {status} during resumable upload.", session_uri)

    def upload_stream(
        self,
        ctx: TaskContext,
        *,
        method: Literal["POST", "PUT", "PATCH"],
        url: str,
        src_uri: SemanticUri | str,
        content_type: str = "application/octet-stream",
        metadata: Optional[JsonObject] = None,
        mode: Literal["auto", "media", "multipart", "resumable"] = "auto",
        chunk_bytes: int = 4 * 1024 * 1024,
        resume_session_uri: Optional[str] = None,
        on_session_created: Optional[Callable[[str], None]] = None,
        on_chunk_acked: Optional[Callable[[int, int], None]] = None,
        include_quota_project: bool = False,
        required_scopes: tuple[str, ...] = (),
        timeout_sec: Optional[float] = None,
    ) -> GcpRestResponse:
        """Stream-upload a VFS file using media, multipart, or 256 KiB-aligned resumable upload."""
        if chunk_bytes <= 0 or (chunk_bytes % _RESUMABLE_CHUNK_ALIGN_BYTES) != 0:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"chunk_bytes must be a positive multiple of {_RESUMABLE_CHUNK_ALIGN_BYTES}, got {chunk_bytes}.",
            )
        st = ctx.vfs.stat(src_uri)
        if not st.exists or st.is_dir:
            raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Upload source does not exist or is a directory: {src_uri}")
        total_bytes = int(st.size_bytes)
        timeout = timeout_sec if timeout_sec is not None else self._default_timeout_sec
        eff_mode = mode
        if eff_mode == "auto":
            if resume_session_uri or total_bytes > _AUTO_RESUMABLE_THRESHOLD_BYTES:
                eff_mode = "resumable"
            elif metadata is not None:
                eff_mode = "multipart"
            else:
                eff_mode = "media"

        with ctx.vfs.open_read(src_uri) as stream:
            if eff_mode == "resumable":
                return self._upload_resumable(
                    ctx,
                    method=method,
                    url=url,
                    stream=stream,
                    total_bytes=total_bytes,
                    content_type=content_type,
                    metadata=metadata,
                    chunk_bytes=chunk_bytes,
                    resume_session_uri=resume_session_uri,
                    on_session_created=on_session_created,
                    on_chunk_acked=on_chunk_acked,
                    include_quota_project=include_quota_project,
                    required_scopes=required_scopes,
                    timeout=timeout,
                )
            file_bytes = stream.read()

        grant = self._ensure_grant(ctx, required_scopes)
        if eff_mode == "multipart":
            if metadata is None:
                raise YscbError(ErrorCode.CONFIG_INVALID, "multipart upload requires metadata.")
            mp_ct, body_bytes = _build_multipart_payload(metadata, content_type, file_bytes)
            full_url = _append_query_params(url, {"uploadType": "multipart"})
            extra = {"Content-Type": mp_ct, "Content-Length": str(len(body_bytes))}
        else:
            body_bytes = file_bytes
            full_url = _append_query_params(url, {"uploadType": "media"})
            extra = {"Content-Type": content_type, "Content-Length": str(len(body_bytes))}
        retried_401 = False
        while True:
            ctx.cancel_token.raise_if_cancelled()
            headers = self._build_auth_headers(grant, include_quota_project=include_quota_project, extra_headers=extra)
            http_req = urllib.request.Request(full_url, data=body_bytes, headers=headers, method=method)
            try:
                with self._opener(http_req, timeout) as resp:
                    status = int(resp.status)
                    resp_hdrs = _normalize_headers(dict(resp.headers.items()))
                    raw_body = resp.read()
                return GcpRestResponse(status, resp_hdrs, _decode_json_body(raw_body), resp_hdrs.get("etag"))
            except urllib.error.HTTPError as exc:
                status, detail, _ = _extract_http_error_summary(exc)
                if status == 401 and not retried_401:
                    retried_401 = True
                    grant = self._ensure_grant(ctx, required_scopes, failed_access_token=grant.access_token)
                    continue
                raise _map_http_status_error(status, detail, full_url) from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise YscbError(ErrorCode.TRANSPORT_LOST, f"Upload failed for {full_url}: {exc}") from exc

    def download_to_vfs(
        self,
        ctx: TaskContext,
        *,
        url: str,
        dst_uri: SemanticUri | str,
        params: Mapping[str, str] = MappingProxyType({}),
        expected_sha256: Optional[str] = None,
        include_quota_project: bool = False,
        required_scopes: tuple[str, ...] = (),
        timeout_sec: Optional[float] = None,
    ) -> str:
        """Stream-download into caller storage.local staging via ScopedVfs.write_stream, verify SHA-256, and atomically move."""
        timeout = timeout_sec if timeout_sec is not None else self._default_timeout_sec
        full_url = _append_query_params(url, params)
        staging_uri = f"storage.local://@/staging/{uuid.uuid4().hex}.part"
        dst_parsed = dst_uri if isinstance(dst_uri, SemanticUri) else SemanticUri.parse(str(dst_uri))
        grant = self._ensure_grant(ctx, required_scopes)
        retried_401 = False
        moved = False
        try:
            while True:
                ctx.cancel_token.raise_if_cancelled()
                headers = self._build_auth_headers(grant, include_quota_project=include_quota_project)
                http_req = urllib.request.Request(full_url, headers=headers, method="GET")
                hasher = hashlib.sha256()
                try:
                    with self._opener(http_req, timeout) as resp:
                        def _iter_chunks() -> Iterator[bytes]:
                            while True:
                                ctx.cancel_token.raise_if_cancelled()
                                block = resp.read(_DOWNLOAD_CHUNK_BYTES)
                                if not block:
                                    break
                                hasher.update(block)
                                yield block
                        ctx.vfs.write_stream(staging_uri, _iter_chunks())
                    break
                except urllib.error.HTTPError as exc:
                    status, detail, _ = _extract_http_error_summary(exc)
                    if status == 401 and not retried_401:
                        retried_401 = True
                        grant = self._ensure_grant(ctx, required_scopes, failed_access_token=grant.access_token)
                        continue
                    raise _map_http_status_error(status, detail, full_url) from exc
                except (urllib.error.URLError, TimeoutError, OSError) as exc:
                    raise YscbError(ErrorCode.TRANSPORT_LOST, f"Download failed for {full_url}: {exc}") from exc

            actual_sha = hasher.hexdigest()
            if expected_sha256 is not None and actual_sha.lower() != expected_sha256.lower():
                raise YscbError(
                    ErrorCode.STORAGE_CORRUPT,
                    f"Downloaded SHA-256 mismatch for {dst_parsed}: expected {expected_sha256}, got {actual_sha}.",
                )
            parent_rel = PurePosixPath(dst_parsed.rel_path).parent
            if str(parent_rel) not in ("", "."):
                ctx.vfs.mkdir(SemanticUri(dst_parsed.scheme, parent_rel.as_posix()), parents=True)
            ctx.vfs.move(staging_uri, dst_parsed)
            moved = True
            return actual_sha
        finally:
            if not moved and ctx.vfs.stat(staging_uri).exists:
                ctx.vfs.delete(staging_uri)

    def poll_operation(self, ctx: TaskContext, req: GcpPollOperationRequest) -> GcpOperationResult:
        """Poll an AIP-151 long-running operation URL until done=True or timeout/cancellation."""
        deadline = time.monotonic() + req.timeout_sec
        interval = max(0.1, req.poll_interval_sec)
        max_interval = max(interval, req.max_poll_interval_sec)
        while True:
            ctx.cancel_token.raise_if_cancelled()
            resp = self.request_json(
                ctx,
                GcpRestRequest(
                    method="GET",
                    url=req.operation_url,
                    include_quota_project=req.include_quota_project,
                    idempotent=True,
                    required_scopes=req.required_scopes,
                ),
            )
            if not isinstance(resp.body, Mapping):
                raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Invalid AIP-151 operation response from {req.operation_url}.")
            if resp.body.get("done") is True:
                err_obj = resp.body.get("error")
                if isinstance(err_obj, Mapping):
                    msg = str(err_obj.get("message") or err_obj)
                    raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Google operation failed ({req.operation_url}): {msg}")
                op_name = str(resp.body.get("name") or req.operation_url)
                meta = resp.body.get("metadata")
                result_obj = resp.body.get("response")
                return GcpOperationResult(
                    name=op_name,
                    metadata=meta if isinstance(meta, Mapping) else None,
                    response=result_obj if isinstance(result_obj, Mapping) else None,
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                raise YscbError(ErrorCode.TASK_TIMEOUT, f"Timed out polling Google operation: {req.operation_url}")
            sleep_for = min(interval, remaining)
            wait_end = time.monotonic() + sleep_for
            while time.monotonic() < wait_end:
                ctx.cancel_token.raise_if_cancelled()
                time.sleep(min(0.2, max(0.0, wait_end - time.monotonic())))
            interval = min(max_interval, interval * 1.5)
