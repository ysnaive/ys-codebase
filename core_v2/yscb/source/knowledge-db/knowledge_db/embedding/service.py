"""Offline-probe-first FastEmbed ONNX embedding wrapper with negative cache and L2 normalization."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
import math
import re
from types import MappingProxyType
from typing import Final, Mapping, Optional, Protocol
import warnings

from core.surface.sdk import ErrorCode, ScopedVfs, YscbError

from ..config import DEFAULT_EMBEDDING_MODEL
from ..store.models import decode_float32_blob, encode_float32_blob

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


def cosine_similarity_batch(
    query_vec: Sequence[float],
    candidates: Sequence[tuple[str, int, bytes]],
) -> tuple[tuple[str, float], ...]:
    """Compute exact L2 cosine similarities against candidate float32 BLOBs."""
    if not query_vec or not candidates:
        return ()
    q_dim = len(query_vec)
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
            if dim != q_dim or len(blob) != q_dim * 4:
                continue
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
            if dim != q_dim or len(blob) != q_dim * 4:
                continue
            vals = decode_float32_blob(blob)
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

    @property
    def model_name(self) -> str:
        return self._model_name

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
        onnx_uri, mtime_ns, size = self._find_local_onnx()
        try:
            self._model = self._init_fastembed(local_only=True)
            self._resolve_or_probe_dim()
            return self._model
        except Exception:
            if onnx_uri:
                self._neg_probe_sig = (onnx_uri, mtime_ns, size)
                self._verified_onnx_uri = ""
            self._model = None
            return None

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
        """Embed texts offline into canonical L2-normalized float32 BLOBs; returns empty tuple on unavailability."""
        if not texts:
            return ()
        model = self._ensure_loaded_offline()
        if model is None:
            return ()
        out: list[tuple[int, bytes]] = []
        try:
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", category=UserWarning)
                for raw_vec in model.embed(texts):
                    unit = _l2_normalize(tuple(float(v) for v in raw_vec))
                    if not unit:
                        return ()
                    dim = len(unit)
                    self._dim = dim
                    out.append((dim, encode_float32_blob(unit)))
        except Exception:
            return ()
        if len(out) != len(texts):
            return ()
        return tuple(out)

    def embed_query(self, raw_query: str) -> tuple[float, ...]:
        """Preprocess and embed a search query into a unit L2 vector; returns empty tuple if unavailable."""
        cleaned = preprocess_embedding_text(raw_query)
        if not cleaned:
            return ()
        model = self._ensure_loaded_offline()
        if model is None:
            return ()
        try:
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", category=UserWarning)
                for raw_vec in model.embed([cleaned]):
                    unit = _l2_normalize(tuple(float(v) for v in raw_vec))
                    if unit:
                        self._dim = len(unit)
                    return unit
        except Exception:
            return ()
        return ()
