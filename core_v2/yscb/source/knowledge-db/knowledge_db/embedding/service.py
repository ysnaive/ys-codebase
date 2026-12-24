"""Offline-probe-first FastEmbed ONNX embedding wrapper with negative cache and L2 normalization."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
import math
import re
import threading
from types import MappingProxyType
from typing import Final, Mapping, Optional, Protocol
import warnings

from core.surface.sdk import ErrorCode, ScopedVfs, YscbError

from ..config import DEFAULT_EMBEDDING_MODEL
from ..store.models import decode_vector_blob, encode_float16_blob

DEFAULT_MODEL_CACHE_URI: Final[str] = "storage.local://@/models"

MODEL_SHORT_NAME_ALIASES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "bge-small-zh-v1.5": "BAAI/bge-small-zh-v1.5",
        "bge-small-en-v1.5": "BAAI/bge-small-en-v1.5",
        "bge-base-zh-v1.5": "BAAI/bge-base-zh-v1.5",
        "bge-base-en-v1.5": "BAAI/bge-base-en-v1.5",
        "all-minilm-l6-v2": "sentence-transformers/all-MiniLM-L6-v2",
    }
)

_CAMEL_RE_1: Final[re.Pattern[str]] = re.compile(r"([A-Z]+)([A-Z][a-z])")
_CAMEL_RE_2: Final[re.Pattern[str]] = re.compile(r"([a-z0-9])([A-Z])")
_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[_.\\/:]+")
_MULTI_SPACE_RE: Final[re.Pattern[str]] = re.compile(r"\s+")


class _FastEmbedModelLike(Protocol):
    def embed(self, documents: Iterable[str]) -> Iterable[Sequence[float]]: ...


@dataclass(frozen=True, slots=True)
class EmbeddingProbeResult:
    """Offline probe summary for the configured ONNX embedding model."""

    model_name: str
    cache_uri: str
    cache_physical_path: str
    downloaded: bool
    dimension: int
    onnx_uri: str = ""
    error_message: str = ""


def canonicalize_model_name(raw_name: str) -> str:
    """Normalize short model aliases to canonical HuggingFace/FastEmbed model IDs."""
    cleaned = raw_name.strip()
    if not cleaned:
        return DEFAULT_EMBEDDING_MODEL
    return MODEL_SHORT_NAME_ALIASES.get(cleaned.lower(), cleaned)


def preprocess_embedding_text(text: str) -> str:
    """Split CamelCase/acronyms and separators to prevent uncased BERT [UNK] degradation."""
    if not text:
        return ""
    s = _CAMEL_RE_1.sub(r"\1 \2", text)
    s = _CAMEL_RE_2.sub(r"\1 \2", s)
    s = _SEP_RE.sub(" ", s)
    return _MULTI_SPACE_RE.sub(" ", s).strip().lower()


def build_symbol_embedding_text(kind: str, fqn: str, signature: str, docstring: str) -> str:
    """Build preprocessed symbol embedding text capping only docstring at 400 chars."""
    raw = f"{kind} {fqn}\n{signature}\n{docstring[:400]}"
    return preprocess_embedding_text(raw)


def _l2_normalize(vec: Sequence[float]) -> tuple[float, ...]:
    norm_sq = sum(float(x) * float(x) for x in vec)
    if norm_sq <= 0.0:
        return ()
    inv = 1.0 / math.sqrt(norm_sq)
    return tuple(float(x) * inv for x in vec)


def build_normalized_matrix(blobs: Sequence[bytes], dim: int) -> object:
    """Build contiguous L2-normalized float32 (N, dim) matrix from float16 and/or legacy float32 BLOBs."""
    if not blobs or dim <= 0:
        return ()
    f16_bytes = dim * 2
    f32_bytes = dim * 4
    try:
        import numpy as np

        n = len(blobs)
        if all(len(b) == f16_bytes for b in blobs):
            raw = b"".join(blobs)
            mat = np.frombuffer(raw, dtype="<f2").reshape(n, dim).astype(np.float32, copy=True)
        elif all(len(b) == f32_bytes for b in blobs):
            raw = b"".join(blobs)
            mat = np.frombuffer(raw, dtype="<f4").reshape(n, dim).astype(np.float32, copy=True)
        else:
            mat = np.zeros((n, dim), dtype=np.float32)
            for idx, b in enumerate(blobs):
                blen = len(b)
                if blen == f16_bytes:
                    mat[idx] = np.frombuffer(b, dtype="<f2").astype(np.float32, copy=False)
                elif blen == f32_bytes:
                    mat[idx] = np.frombuffer(b, dtype="<f4")
        mat = np.where(np.isfinite(mat), mat, 0.0)
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        safe_norms = np.where(np.isfinite(norms) & (norms > 0.0), norms, 1.0)
        mat /= safe_norms
        return mat
    except ImportError:
        rows_py: list[tuple[float, ...]] = []
        for b in blobs:
            vals = decode_vector_blob(b, dim)
            unit = _l2_normalize(vals) if vals else ()
            rows_py.append(unit if unit else vals)
        return tuple(rows_py)


def patch_normalized_matrix(
    old_matrix: object,
    keep_mask: Sequence[bool],
    new_blobs: Sequence[bytes],
    dim: int,
) -> object:
    """Incrementally drop replaced file rows via keep_mask and append newly L2-normalized rows."""
    if dim <= 0:
        return ()
    new_mat = build_normalized_matrix(new_blobs, dim) if new_blobs else None
    try:
        import numpy as np

        if isinstance(old_matrix, np.ndarray):
            mask_arr = np.asarray(keep_mask, dtype=np.bool_)
            kept = old_matrix[mask_arr]
            if new_mat is None:
                return kept if kept.shape[0] > 0 else ()
            if isinstance(new_mat, np.ndarray):
                if kept.shape[0] == 0:
                    return new_mat
                return np.vstack((kept, new_mat))
    except ImportError:
        pass
    kept_py = [row for row, keep in zip(old_matrix, keep_mask) if keep] if isinstance(old_matrix, tuple) else []
    if isinstance(new_mat, tuple):
        kept_py.extend(new_mat)
    return tuple(kept_py)


def rank_normalized_matrix(
    query_vec: Sequence[float],
    symbol_ids: Sequence[str],
    matrix_f32: object,
    *,
    top_k: int,
    mask: Optional[Sequence[bool]] = None,
) -> tuple[tuple[str, float], ...]:
    """Rank pre-L2-normalized float32 matrix via np.dot + O(N) np.argpartition (pure-Python fallback)."""
    n = len(symbol_ids)
    if not query_vec or n == 0 or top_k <= 0:
        return ()
    try:
        import numpy as np

        if isinstance(matrix_f32, np.ndarray):
            if matrix_f32.ndim != 2 or matrix_f32.shape[0] != n or matrix_f32.shape[1] != len(query_vec):
                return ()
            q_arr = np.asarray(query_vec, dtype=np.float32)
            q_norm = float(np.linalg.norm(q_arr))
            if q_norm <= 0.0:
                return ()
            q_arr = q_arr / q_norm
            idx_source: Optional[np.ndarray] = None
            if mask is not None:
                mask_arr = (
                    mask
                    if (isinstance(mask, np.ndarray) and mask.dtype == np.bool_)
                    else np.asarray(mask, dtype=np.bool_)
                )
                if mask_arr.shape != (n,):
                    return ()
                active_idx = np.flatnonzero(mask_arr)
                active_count = int(active_idx.size)
                if active_count == 0:
                    return ()
                if active_count < (n >> 2):
                    dots = matrix_f32[active_idx] @ q_arr
                    idx_source = active_idx
                else:
                    dots = np.where(mask_arr, matrix_f32 @ q_arr, -2.0)
            else:
                active_count = n
                dots = matrix_f32 @ q_arr

            k = min(top_k, active_count)
            total_dots = int(dots.shape[0])
            if k < total_dots:
                part = np.argpartition(-dots, k - 1)[:k]
                min_top = float(dots[part].min())
                if int(np.count_nonzero(dots == min_top)) > 1:
                    cand = np.flatnonzero(dots >= min_top)
                else:
                    cand = part
            else:
                cand = np.arange(total_dots, dtype=np.intp)
            if idx_source is not None:
                scored = [(symbol_ids[int(idx_source[int(i)])], float(dots[int(i)])) for i in cand]
            else:
                scored = [(symbol_ids[int(i)], float(dots[int(i)])) for i in cand]
            scored.sort(key=lambda pair: (-pair[1], pair[0]))
            return tuple(scored[:k])
    except ImportError:
        pass

    q_unit = _l2_normalize(query_vec)
    if not q_unit or not isinstance(matrix_f32, Sequence):
        return ()
    scored_py: list[tuple[str, float]] = []
    for idx in range(n):
        if mask is not None and not mask[idx]:
            continue
        row_obj = matrix_f32[idx]
        if not isinstance(row_obj, Sequence) or len(row_obj) != len(q_unit):
            continue
        dot = sum(a * float(b) for a, b in zip(q_unit, row_obj))
        scored_py.append((symbol_ids[idx], dot))
    scored_py.sort(key=lambda pair: (-pair[1], pair[0]))
    return tuple(scored_py[:top_k])


def cosine_similarity_batch(
    query_vec: Sequence[float],
    candidates: Sequence[tuple[str, int, bytes]],
) -> tuple[tuple[str, float], ...]:
    """Compute exact L2 cosine similarities against candidate float16 or legacy float32 BLOBs."""
    if not query_vec or not candidates:
        return ()
    q_dim = len(query_vec)
    f16_bytes = q_dim * 2
    f32_bytes = q_dim * 4
    try:
        import numpy as np

        q_arr = np.asarray(query_vec, dtype=np.float32)
        q_norm = float(np.linalg.norm(q_arr))
        if q_norm <= 0.0:
            return ()
        q_arr = q_arr / q_norm
        valid_ids: list[str] = []
        rows_list: list[np.ndarray] = []
        for sid, dim, blob in candidates:
            if dim != q_dim:
                continue
            blen = len(blob)
            if blen == f16_bytes:
                valid_ids.append(sid)
                rows_list.append(np.frombuffer(blob, dtype="<f2").astype(np.float32, copy=False))
            elif blen == f32_bytes:
                valid_ids.append(sid)
                rows_list.append(np.frombuffer(blob, dtype="<f4"))
        if not rows_list:
            return ()
        mat = np.vstack(rows_list)
        norms = np.linalg.norm(mat, axis=1)
        safe_norms = np.where(norms > 0.0, norms, 1.0)
        dots = (mat @ q_arr) / safe_norms
        scored = [
            (valid_ids[idx], float(dots[idx]))
            for idx in range(len(valid_ids))
            if norms[idx] > 0.0
        ]
        scored.sort(key=lambda pair: (-pair[1], pair[0]))
        return tuple(scored)
    except ImportError:
        q_unit = _l2_normalize(query_vec)
        if not q_unit:
            return ()
        scored_py: list[tuple[str, float]] = []
        for sid, dim, blob in candidates:
            if dim != q_dim or len(blob) not in (f16_bytes, f32_bytes):
                continue
            vals = decode_vector_blob(blob, q_dim)
            c_unit = _l2_normalize(vals)
            if not c_unit:
                continue
            dot = sum(a * b for a, b in zip(q_unit, c_unit))
            scored_py.append((sid, dot))
        scored_py.sort(key=lambda pair: (-pair[1], pair[0]))
        return tuple(scored_py)


def _model_match_tokens(model_name: str) -> tuple[str, str]:
    short = model_name.rsplit("/", 1)[-1].lower()
    clean = model_name.replace("/", "--").lower()
    return (short, clean)


class EmbeddingService:
    """Managed FastEmbed ONNX lifecycle with <1ms offline probe and corrupt-file negative cache."""

    __slots__ = (
        "_vfs",
        "_model_name",
        "_threads",
        "_cache_uri",
        "_model",
        "_dim",
        "_verified_onnx_uri",
        "_neg_probe_sig",
        "_custom_embedder",
        "_load_inflight",
    )

    def __init__(
        self,
        vfs: ScopedVfs,
        *,
        model_name: str,
        threads: int = 2,
        cache_uri: str = DEFAULT_MODEL_CACHE_URI,
        custom_embedder: Optional[_FastEmbedModelLike] = None,
    ) -> None:
        self._vfs = vfs
        self._model_name = canonicalize_model_name(model_name)
        self._threads = max(1, threads)
        self._cache_uri = cache_uri
        self._model: Optional[_FastEmbedModelLike] = custom_embedder
        self._dim: int = 0
        self._verified_onnx_uri: str = ""
        self._neg_probe_sig: Optional[tuple[str, int, int]] = None
        self._custom_embedder = custom_embedder
        self._load_inflight: dict[str, threading.Event] = {}

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def is_model_loaded(self) -> bool:
        """Return whether the ONNX model instance is already initialized in memory."""
        return self._model is not None

    def _find_local_onnx(self) -> tuple[str, int, int]:
        if not self._vfs.exists(self._cache_uri):
            return ("", 0, 0)
        short_tok, clean_tok = _model_match_tokens(self._model_name)
        for uri in self._vfs.glob(self._cache_uri, "**/*.onnx"):
            uri_str = str(uri)
            uri_low = uri_str.lower()
            if short_tok not in uri_low and clean_tok not in uri_low:
                continue
            try:
                st = self._vfs.stat(uri)
            except YscbError:
                continue
            if st.size_bytes > 0:
                return (uri_str, st.mtime_ns, st.size_bytes)
        return ("", 0, 0)

    def has_local_model(self) -> bool:
        """Fast <1ms offline check verifying local non-empty ONNX model weights exist."""
        if self._custom_embedder is not None:
            return True
        if self._verified_onnx_uri and self._vfs.exists(self._verified_onnx_uri):
            return True
        self._verified_onnx_uri = ""
        onnx_uri, mtime_ns, size = self._find_local_onnx()
        if not onnx_uri:
            return False
        if self._neg_probe_sig == (onnx_uri, mtime_ns, size):
            return False
        self._verified_onnx_uri = onnx_uri
        return True

    def probe_status(self) -> EmbeddingProbeResult:
        """Inspect local ONNX model cache readiness and resolved embedding dimension."""
        hp = self._vfs.try_get_physical_path(self._cache_uri)
        phys = str(hp) if hp is not None else ""
        if self._custom_embedder is not None:
            dim = self._resolve_or_probe_dim()
            return EmbeddingProbeResult(
                model_name=self._model_name,
                cache_uri=self._cache_uri,
                cache_physical_path=phys,
                downloaded=True,
                dimension=dim,
            )
        onnx_uri, mtime_ns, size = self._find_local_onnx()
        if not onnx_uri:
            return EmbeddingProbeResult(
                model_name=self._model_name,
                cache_uri=self._cache_uri,
                cache_physical_path=phys,
                downloaded=False,
                dimension=0,
            )
        if self._neg_probe_sig == (onnx_uri, mtime_ns, size):
            return EmbeddingProbeResult(
                model_name=self._model_name,
                cache_uri=self._cache_uri,
                cache_physical_path=phys,
                downloaded=False,
                dimension=0,
                onnx_uri=onnx_uri,
                error_message="Cached ONNX file failed initialization; re-download with 'yscb kdb model download -f'.",
            )
        return EmbeddingProbeResult(
            model_name=self._model_name,
            cache_uri=self._cache_uri,
            cache_physical_path=phys,
            downloaded=True,
            dimension=self._dim,
            onnx_uri=onnx_uri,
        )

    def _init_fastembed(self, *, local_only: bool) -> _FastEmbedModelLike:
        self._vfs.mkdir(self._cache_uri, parents=True)
        hp = self._vfs.try_get_physical_path(self._cache_uri)
        if hp is None:
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"Model cache URI '{self._cache_uri}' has no backing host filesystem path.",
            )
        cache_dir = str(hp)
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", category=UserWarning)
            warnings.filterwarnings("ignore", category=FutureWarning)
            try:
                from huggingface_hub.utils import disable_progress_bars

                disable_progress_bars()
            except ImportError:
                pass
            from fastembed import TextEmbedding

            try:
                return TextEmbedding(
                    model_name=self._model_name,
                    cache_dir=cache_dir,
                    threads=self._threads,
                    local_files_only=local_only,
                )
            except TypeError:
                if local_only and not self.has_local_model():
                    raise YscbError(
                        ErrorCode.BUSINESS_FAILURE,
                        f"Local ONNX weights missing for '{self._model_name}' and offline guard prevented download.",
                    )
                try:
                    return TextEmbedding(
                        model_name=self._model_name,
                        cache_dir=cache_dir,
                        threads=self._threads,
                    )
                except TypeError:
                    return TextEmbedding(model_name=self._model_name, cache_dir=cache_dir)

    def download_model(self, *, force: bool = False) -> EmbeddingProbeResult:
        """Explicitly download ONNX weights in COLD_ONLY mode and verify embedding dimensionality."""
        if self._custom_embedder is not None:
            return self.probe_status()
        if force:
            old_onnx, _, _ = self._find_local_onnx()
            if old_onnx and self._vfs.exists(old_onnx):
                try:
                    self._vfs.delete(old_onnx)
                except YscbError:
                    pass
            self._model = None
            self._verified_onnx_uri = ""
            self._neg_probe_sig = None
        model = self._init_fastembed(local_only=False)
        self._model = model
        dim = self._resolve_or_probe_dim()
        onnx_uri, _, _ = self._find_local_onnx()
        self._verified_onnx_uri = onnx_uri
        hp = self._vfs.try_get_physical_path(self._cache_uri)
        return EmbeddingProbeResult(
            model_name=self._model_name,
            cache_uri=self._cache_uri,
            cache_physical_path=str(hp) if hp is not None else "",
            downloaded=True,
            dimension=dim,
            onnx_uri=onnx_uri,
        )

    def _ensure_loaded_offline(self) -> Optional[_FastEmbedModelLike]:
        if self._model is not None:
            return self._model
        if not self.has_local_model():
            return None
        ev = threading.Event()
        winner = self._load_inflight.setdefault("load", ev)
        if winner is not ev:
            winner.wait()
            return self._model
        onnx_uri, mtime_ns, size = self._find_local_onnx()
        try:
            loaded = self._init_fastembed(local_only=True)
            self._model = loaded
            self._resolve_or_probe_dim()
            return self._model
        except Exception:
            if onnx_uri:
                self._neg_probe_sig = (onnx_uri, mtime_ns, size)
                self._verified_onnx_uri = ""
            self._model = None
            return None
        finally:
            ev.set()
            self._load_inflight.pop("load", None)

    def _resolve_or_probe_dim(self) -> int:
        if self._dim > 0:
            return self._dim
        if self._model is None:
            return 0
        for vec in self._model.embed(["probe"]):
            self._dim = len(tuple(vec))
            return self._dim
        return 0

    def embed_texts(self, texts: Sequence[str]) -> tuple[tuple[int, bytes], ...]:
        """Embed texts offline into canonical L2-normalized float16 BLOBs; returns empty tuple on unavailability."""
        if not texts:
            return ()
        model = self._ensure_loaded_offline()
        if model is None:
            return ()
        try:
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", category=UserWarning)
                raw_vecs = list(model.embed(texts))
        except Exception:
            return ()
        if len(raw_vecs) != len(texts):
            return ()
        try:
            import numpy as np

            mat = np.asarray(raw_vecs, dtype=np.float32)
            if mat.ndim != 2 or mat.shape[0] != len(texts) or mat.shape[1] == 0:
                return ()
            if not bool(np.all(np.isfinite(mat))):
                return ()
            norms = np.linalg.norm(mat, axis=1, keepdims=True)
            if not bool(np.all(np.isfinite(norms) & (norms > 0.0))):
                return ()
            unit_mat = np.ascontiguousarray(mat / norms, dtype="<f2")
            dim = int(unit_mat.shape[1])
            self._dim = dim
            return tuple((dim, unit_mat[idx].tobytes()) for idx in range(len(texts)))
        except ImportError:
            out: list[tuple[int, bytes]] = []
            for raw_vec in raw_vecs:
                unit = _l2_normalize(tuple(float(v) for v in raw_vec))
                if not unit:
                    return ()
                dim = len(unit)
                self._dim = dim
                out.append((dim, encode_float16_blob(unit)))
            return tuple(out)
        except Exception:
            return ()

    def embed_query(self, raw_query: str) -> tuple[float, ...]:
        """Preprocess and embed a search query into a unit L2 vector; returns empty tuple if unavailable."""
        batch = self.embed_queries((raw_query,))
        return batch[0] if batch else ()

    def embed_queries(self, raw_queries: Sequence[str]) -> tuple[tuple[float, ...], ...]:
        """Batch-embed multiple search queries into unit L2 vectors in one ONNX call."""
        if not raw_queries:
            return ()
        cleaned_list = [preprocess_embedding_text(q) for q in raw_queries]
        non_empty_indices = [idx for idx, txt in enumerate(cleaned_list) if txt]
        if not non_empty_indices:
            return tuple(() for _ in raw_queries)
        model = self._ensure_loaded_offline()
        if model is None:
            return ()
        try:
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", category=UserWarning)
                raw_vecs = list(model.embed([cleaned_list[idx] for idx in non_empty_indices]))
        except Exception:
            return ()
        if len(raw_vecs) != len(non_empty_indices):
            return ()
        out: list[tuple[float, ...]] = [() for _ in raw_queries]
        for idx, raw_vec in zip(non_empty_indices, raw_vecs):
            unit = _l2_normalize(tuple(float(v) for v in raw_vec))
            if unit:
                self._dim = len(unit)
            out[idx] = unit
        return tuple(out)
