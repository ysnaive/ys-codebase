"""Contributes 2.0 language registry, lazy Tree-sitter grammar loader, and QueryCursor adapter."""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
import hashlib
import importlib
import importlib.util
import inspect
from pathlib import PurePosixPath
import threading
from types import ModuleType
from typing import Optional

from core.surface.sdk import ErrorCode, YscbError
from core.surface.sdk.advanced import AggregatedContributes

from .models import AstContributesSpec, LanguageSpec


class _ThreadParserStore(threading.local):
    """Per-thread reusable Tree-sitter Parser store."""

    def __init__(self) -> None:
        self.parsers: dict[str, object] = {}
        self.lang_parsers: dict[int, tuple[object, object]] = {}
        self.lang_order: deque[int] = deque()


_THREAD_PARSERS = _ThreadParserStore()
_MAX_THREAD_PARSERS: int = 64
_GLOBAL_QUERY_CACHE: dict[tuple[str, str], tuple[object, object]] = {}
_GLOBAL_QUERY_ORDER: deque[tuple[str, str]] = deque()
_MAX_GLOBAL_QUERY_CACHE: int = 256
_COMBINED_CACHE_MISSING: object = object()
_TS_CACHE: list[ModuleType] = []


def get_ts() -> ModuleType:
    """Lazily import and return the tree_sitter runtime module (thread-safe via import lock)."""
    if not _TS_CACHE:
        import tree_sitter as ts

        if not _TS_CACHE:
            _TS_CACHE.append(ts)
    return _TS_CACHE[0]


def _hash_query_source(query_src: str) -> str:
    return hashlib.blake2b(query_src.encode("utf-8"), digest_size=16).hexdigest()


def normalize_space_id(raw: str) -> str:
    """Normalize a workspace space ID, prefixing bare names with '/' for Core SpaceId parity."""
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("Space ID cannot be empty")
    return cleaned if "/" in cleaned else f"/{cleaned}"


def normalize_space_ids(raw_spaces: Sequence[str], fallback: Sequence[str] = ()) -> tuple[str, ...]:
    """Normalize and deduplicate an ordered sequence of space IDs."""
    source = raw_spaces if raw_spaces else fallback
    seen: set[str] = set()
    out: list[str] = []
    for raw in source:
        norm = normalize_space_id(raw)
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
    return tuple(out)


@dataclass(frozen=True, slots=True)
class RegisteredLanguage:
    """Resolved language entry keyed by lang_id."""

    lang_id: str
    spec: LanguageSpec

    def grammar_ref_for_extension(self, ext: str) -> str:
        """Resolve '<pkg>[:<entry_fn>]' for an extension, honoring grammar_by_extension overrides."""
        norm_ext = ext.lower()
        override = self.spec.grammar_by_extension.get(norm_ext)
        if override:
            return override
        return self.spec.grammar


def extract_contributes_spec(
    aggregated: AggregatedContributes,
    *,
    fallback_spaces: tuple[str, ...] = (),
) -> AstContributesSpec:
    """Build typed AstContributesSpec from Core 2.0 AggregatedContributes flat extension points."""
    spaces_list: list[str] = []
    if aggregated.has_point("spaces"):
        raw_spaces = aggregated.decode_point("spaces", tuple[str, ...])
        for item in raw_spaces:
            if isinstance(item, str) and item.strip():
                spaces_list.append(normalize_space_id(item))
    final_spaces = normalize_space_ids(spaces_list, fallback=fallback_spaces)

    langs: dict[str, LanguageSpec] = {}
    if aggregated.has_point("languages"):
        raw_langs = aggregated.decode_point("languages", dict[str, LanguageSpec])
        for k, v in raw_langs.items():
            if isinstance(k, str) and isinstance(v, LanguageSpec):
                langs[k] = v
    return AstContributesSpec(spaces=final_spaces, languages=langs)


class GrammarRegistry:
    """Instance-scoped registry indexing languages by lang_id and extension with lazy grammar loading."""

    def __init__(self, spec: AstContributesSpec) -> None:
        """Initialize registry maps from aggregated Contributes spec without eager Tree-sitter imports."""
        self._spec = spec
        self._by_id: dict[str, RegisteredLanguage] = {}
        self._by_ext: dict[str, list[RegisteredLanguage]] = {}
        self._ts_lang_cache: dict[str, object] = {}
        self._ts_query_cache: dict[tuple[str, str], object] = {}
        self._combined_query_cache: dict[
            tuple[str, str, tuple[str, ...]],
            Optional[tuple[object, int, int, int]],
        ] = {}
        self._thread_parsers = _ThreadParserStore()
        self._probe_cache: Optional[tuple[tuple[str, ...], tuple[str, ...]]] = None

        for lang_id in sorted(spec.languages.keys()):
            lang_spec = spec.languages[lang_id]
            reg = RegisteredLanguage(lang_id=lang_id, spec=lang_spec)
            self._by_id[lang_id] = reg
            for raw_ext in lang_spec.extensions:
                ext = raw_ext.strip().lower()
                if not ext:
                    continue
                if not ext.startswith("."):
                    ext = f".{ext}"
                self._by_ext.setdefault(ext, []).append(reg)

    @classmethod
    def from_aggregated(
        cls,
        aggregated: AggregatedContributes,
        *,
        fallback_spaces: tuple[str, ...] = (),
    ) -> GrammarRegistry:
        """Construct registry from Core 2.0 AggregatedContributes."""
        return cls(extract_contributes_spec(aggregated, fallback_spaces=fallback_spaces))

    @property
    def spaces(self) -> tuple[str, ...]:
        """Return normalized L1 indexed spaces."""
        return normalize_space_ids(self._spec.spaces, fallback=())

    def all_languages(self) -> tuple[RegisteredLanguage, ...]:
        """Return all registered languages ordered by lang_id."""
        return tuple(self._by_id[k] for k in sorted(self._by_id.keys()))

    def get_language_by_id(self, lang_id: str) -> Optional[RegisteredLanguage]:
        """Look up a registered language or inline-only dialect directly by lang_id."""
        return self._by_id.get(lang_id.strip())

    def has_space_scoped_language(self, file_path: str) -> bool:
        """Return True when any registered language for file_path's suffix declares explicit spaces."""
        ext = PurePosixPath(file_path.replace("\\", "/")).suffix.lower()
        if not ext:
            return False
        return any(bool(cand.spec.spaces) for cand in self._by_ext.get(ext, ()))

    def match_extension(
        self,
        file_path: str,
        space_id: Optional[str] = None,
        *,
        space_ids: Sequence[str] = (),
    ) -> Optional[RegisteredLanguage]:
        """Match a file path to a registered language by lowercase suffix, excluding extensions=() dialects."""
        ext = PurePosixPath(file_path.replace("\\", "/")).suffix.lower()
        if not ext:
            return None
        candidates = self._by_ext.get(ext)
        if not candidates:
            return None
        exact_spaces: set[str] = set()
        union_spaces: set[str] = set()
        raw_spaces: list[str] = []
        if space_id:
            raw_spaces.append(space_id)
        for sp in space_ids:
            if sp and sp.strip():
                raw_spaces.append(sp)
        for sp in raw_spaces:
            norm = normalize_space_id(sp)
            exact_spaces.add(norm)
            if "/" in norm and not norm.startswith("/"):
                union_spaces.add(f"/{norm.split('/', 1)[1]}")
        if exact_spaces:
            for cand in candidates:
                if cand.spec.spaces:
                    allowed = {normalize_space_id(s) for s in cand.spec.spaces}
                    if allowed & exact_spaces:
                        return cand
        if union_spaces:
            for cand in candidates:
                if cand.spec.spaces:
                    allowed = {normalize_space_id(s) for s in cand.spec.spaces}
                    if allowed & union_spaces:
                        return cand
        for cand in candidates:
            if not cand.spec.spaces:
                return cand
        return None

    def indexed_extensions(self) -> frozenset[str]:
        """Return all lowercase file extensions eligible for L1 SpaceScanner indexing."""
        return frozenset(self._by_ext.keys())

    def all_barrel_filenames(self) -> frozenset[str]:
        """Return aggregated package barrel filenames across all registered languages."""
        out: set[str] = set()
        for reg in self._by_id.values():
            for fname in reg.spec.barrel_filenames:
                if fname.strip():
                    out.add(fname.strip())
        return frozenset(out)

    def load_ts_language(self, grammar_ref: str) -> object:
        """Lazily load and cache a Tree-sitter Language object via importlib and inspect.getattr_static."""
        ref = grammar_ref.strip()
        if not ref:
            raise YscbError(ErrorCode.BUSINESS_FAILURE, "Empty Tree-sitter grammar reference.")
        cached = self._ts_lang_cache.get(ref)
        if cached is not None:
            return cached
        if ":" in ref:
            pkg_name, fn_name = ref.split(":", 1)
        else:
            pkg_name, fn_name = ref, "language"
        pkg_name = pkg_name.strip()
        fn_name = fn_name.strip()
        if not pkg_name or not fn_name:
            raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Malformed grammar reference: {grammar_ref!r}")
        try:
            import tree_sitter as ts
        except ImportError as exc:
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"tree-sitter runtime package is unavailable: {exc}",
            ) from exc
        try:
            mod = importlib.import_module(pkg_name)
        except ImportError as exc:
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"Grammar package '{pkg_name}' is not installed: {exc}",
            ) from exc
        try:
            entry_fn = inspect.getattr_static(mod, fn_name)
        except AttributeError as exc:
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"Grammar package '{pkg_name}' has no entrypoint '{fn_name}'.",
            ) from exc
        if not callable(entry_fn):
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"Grammar entrypoint '{pkg_name}:{fn_name}' is not callable.",
            )
        lang_obj = ts.Language(entry_fn())
        return self._ts_lang_cache.setdefault(ref, lang_obj)

    def get_compiled_query(self, grammar_ref: str, query_src: str) -> object:
        """Compile and atomically cache a tree_sitter.Query keyed by (grammar_ref, query_text_hash)."""
        ts = get_ts()
        ref = grammar_ref.strip()
        key = (ref, _hash_query_source(query_src))
        cached = self._ts_query_cache.get(key)
        if cached is not None:
            return cached
        ts_lang = self.load_ts_language(ref)
        if not isinstance(ts_lang, ts.Language):
            raise YscbError(ErrorCode.BUSINESS_FAILURE, "Expected a tree_sitter.Language instance.")
        compiled = ts.Query(ts_lang, query_src)
        return self._ts_query_cache.setdefault(key, compiled)

    def get_combined_query_bundle(
        self,
        grammar_ref: str,
        ts_lang: object,
        query_src: str,
        span_spec: tuple[tuple[str, ...], int, int],
    ) -> Optional[tuple[object, int, int, int]]:
        """Compile and persist a combined base+span Tree-sitter query bundle across L0 calls."""
        ref = grammar_ref.strip()
        patterns, n_ign, n_str = span_spec
        key = (ref, _hash_query_source(query_src), patterns)
        cached = self._combined_query_cache.get(key, _COMBINED_CACHE_MISSING)
        if cached is None:
            return None
        if isinstance(cached, tuple):
            return cached
        ts = get_ts()
        base_q = self.get_compiled_query(ref, query_src)
        if not isinstance(base_q, ts.Query) or not isinstance(ts_lang, ts.Language):
            return self._combined_query_cache.setdefault(key, None)
        base_pat_cnt = base_q.pattern_count
        combined_src = f"{query_src}\n" + "\n".join(patterns)
        try:
            comb_q = ts.Query(ts_lang, combined_src)
        except Exception:
            comb_q = None
        if comb_q is None or comb_q.pattern_count != base_pat_cnt + len(patterns):
            return self._combined_query_cache.setdefault(key, None)
        bundle = (comb_q, base_pat_cnt, base_pat_cnt + n_ign, base_pat_cnt + n_ign + n_str)
        return self._combined_query_cache.setdefault(key, bundle)

    def get_parser(self, grammar_ref: str) -> object:
        """Return a thread-local reusable tree_sitter.Parser bound to grammar_ref."""
        ts = get_ts()
        ref = grammar_ref.strip()
        cached = self._thread_parsers.parsers.get(ref)
        if isinstance(cached, ts.Parser):
            return cached
        ts_lang = self.load_ts_language(ref)
        if not isinstance(ts_lang, ts.Language):
            raise YscbError(ErrorCode.BUSINESS_FAILURE, "Expected a tree_sitter.Language instance.")
        parser = ts.Parser(ts_lang)
        self._thread_parsers.parsers[ref] = parser
        return parser

    def probe_grammars(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Probe all registered languages via find_spec without eager native .so/.dll loading."""
        if self._probe_cache is not None:
            return self._probe_cache
        available: list[str] = []
        missing: list[str] = []
        try:
            has_ts_runtime = importlib.util.find_spec("tree_sitter") is not None
        except (ImportError, ValueError):
            has_ts_runtime = False
        pkg_spec_cache: dict[str, bool] = {}

        for lang_id in sorted(self._by_id.keys()):
            reg = self._by_id[lang_id]
            refs: list[str] = []
            if reg.spec.grammar:
                refs.append(reg.spec.grammar)
            for ext_ref in reg.spec.grammar_by_extension.values():
                if ext_ref and ext_ref not in refs:
                    refs.append(ext_ref)
            if reg.spec.inline is not None and reg.spec.inline.grammar:
                if reg.spec.inline.grammar not in refs:
                    refs.append(reg.spec.inline.grammar)
            if not refs:
                available.append(lang_id)
                continue
            if not has_ts_runtime:
                missing.append(lang_id)
                continue
            ok = True
            for ref in refs:
                clean_ref = ref.strip()
                if clean_ref in self._ts_lang_cache:
                    continue
                if ":" in clean_ref:
                    pkg_name, fn_name = clean_ref.split(":", 1)
                else:
                    pkg_name, fn_name = clean_ref, "language"
                pkg_name = pkg_name.strip()
                fn_name = fn_name.strip()
                if not pkg_name or not fn_name:
                    ok = False
                    break
                found = pkg_spec_cache.get(pkg_name)
                if found is None:
                    try:
                        found = importlib.util.find_spec(pkg_name) is not None
                    except (ImportError, ValueError):
                        found = False
                    pkg_spec_cache[pkg_name] = found
                if not found:
                    ok = False
                    break
            if ok:
                available.append(lang_id)
            else:
                missing.append(lang_id)
        result = (tuple(available), tuple(missing))
        self._probe_cache = result
        return result


def parse_tree_bytes(ts_language: object, source_bytes: bytes, *, parser: Optional[object] = None) -> object:
    """Parse UTF-8 source bytes with a loaded tree_sitter.Language (reusing thread-local Parser) and return CST Tree."""
    ts = get_ts()
    if isinstance(parser, ts.Parser):
        return parser.parse(source_bytes)
    if not isinstance(ts_language, ts.Language):
        raise YscbError(ErrorCode.BUSINESS_FAILURE, "Expected a tree_sitter.Language instance.")
    lang_id = id(ts_language)
    entry = _THREAD_PARSERS.lang_parsers.get(lang_id)
    if entry is not None and entry[0] is ts_language and isinstance(entry[1], ts.Parser):
        cached_parser = entry[1]
    else:
        cached_parser = ts.Parser(ts_language)
        is_new = lang_id not in _THREAD_PARSERS.lang_parsers
        _THREAD_PARSERS.lang_parsers[lang_id] = (ts_language, cached_parser)
        if is_new:
            _THREAD_PARSERS.lang_order.append(lang_id)
        while len(_THREAD_PARSERS.lang_parsers) > _MAX_THREAD_PARSERS:
            try:
                old_id = _THREAD_PARSERS.lang_order.popleft()
            except IndexError:
                break
            if old_id != lang_id:
                _THREAD_PARSERS.lang_parsers.pop(old_id, None)
    return cached_parser.parse(source_bytes)


def run_query_matches(
    ts_language: object,
    query_src: str,
    root_node: object,
    *,
    compiled_query: Optional[object] = None,
    grammar_ref: str = "",
) -> tuple[object, list[tuple[int, dict[str, list[object]]]]]:
    """Execute a cached Tree-sitter query via QueryCursor, returning (Query, matches)."""
    ts = get_ts()
    if not isinstance(root_node, ts.Node):
        raise YscbError(ErrorCode.BUSINESS_FAILURE, "Expected a tree_sitter.Node instance.")
    if isinstance(compiled_query, ts.Query):
        query = compiled_query
    else:
        if not isinstance(ts_language, ts.Language):
            raise YscbError(ErrorCode.BUSINESS_FAILURE, "Expected a tree_sitter.Language instance.")
        q_key = (grammar_ref.strip() or f"lang:{id(ts_language)}", _hash_query_source(query_src))
        cached_entry = _GLOBAL_QUERY_CACHE.get(q_key)
        if cached_entry is not None and cached_entry[0] is ts_language and isinstance(cached_entry[1], ts.Query):
            query = cached_entry[1]
        else:
            compiled = ts.Query(ts_language, query_src)
            is_new = q_key not in _GLOBAL_QUERY_CACHE
            _GLOBAL_QUERY_CACHE[q_key] = (ts_language, compiled)
            if is_new:
                _GLOBAL_QUERY_ORDER.append(q_key)
            while len(_GLOBAL_QUERY_CACHE) > _MAX_GLOBAL_QUERY_CACHE:
                try:
                    evict_key = _GLOBAL_QUERY_ORDER.popleft()
                except IndexError:
                    break
                if evict_key != q_key:
                    _GLOBAL_QUERY_CACHE.pop(evict_key, None)
            query = compiled
    cursor = ts.QueryCursor(query)
    raw_matches = cursor.matches(root_node)
    return (query, raw_matches)
