"""Contributes 2.0 language registry, lazy Tree-sitter grammar loader, and QueryCursor adapter."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import importlib
import inspect
from pathlib import PurePosixPath
from typing import Optional

from core.surface.sdk import ErrorCode, YscbError
from core.surface.sdk.advanced import AggregatedContributes

from .models import AstContributesSpec, LanguageSpec


def normalize_space_id(raw: str) -> str:
    """Normalize a workspace space ID, prefixing bare names with '/' for Core SpaceId parity."""
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("Space ID cannot be empty")
    return cleaned if "/" in cleaned else f"/{cleaned}"


def normalize_space_ids(raw_spaces: Sequence[str], fallback: Sequence[str] = ("ast/source",)) -> tuple[str, ...]:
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
    fallback_spaces: tuple[str, ...] = ("ast/source",),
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
    def from_contributes(cls, spec: AstContributesSpec) -> GrammarRegistry:
        """Construct registry directly from an AstContributesSpec."""
        return cls(spec)

    @classmethod
    def from_aggregated(
        cls,
        aggregated: AggregatedContributes,
        *,
        fallback_spaces: tuple[str, ...] = ("ast/source",),
    ) -> GrammarRegistry:
        """Construct registry from Core 2.0 AggregatedContributes."""
        return cls(extract_contributes_spec(aggregated, fallback_spaces=fallback_spaces))

    @property
    def spaces(self) -> tuple[str, ...]:
        """Return normalized L1 indexed spaces."""
        return normalize_space_ids(self._spec.spaces)

    def all_languages(self) -> tuple[RegisteredLanguage, ...]:
        """Return all registered languages ordered by lang_id."""
        return tuple(self._by_id[k] for k in sorted(self._by_id.keys()))

    def get_language_by_id(self, lang_id: str) -> Optional[RegisteredLanguage]:
        """Look up a registered language or inline-only dialect directly by lang_id."""
        return self._by_id.get(lang_id.strip())

    def match_extension(self, file_path: str, space_id: Optional[str] = None) -> Optional[RegisteredLanguage]:
        """Match a file path to a registered language by lowercase suffix, excluding extensions=() dialects."""
        ext = PurePosixPath(file_path.replace("\\", "/")).suffix.lower()
        if not ext:
            return None
        candidates = self._by_ext.get(ext)
        if not candidates:
            return None
        norm_space = normalize_space_id(space_id) if space_id else None
        if norm_space is not None:
            for cand in candidates:
                if cand.spec.spaces:
                    allowed = {normalize_space_id(s) for s in cand.spec.spaces}
                    if norm_space in allowed:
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
        self._ts_lang_cache[ref] = lang_obj
        return lang_obj

    def probe_grammars(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Probe all registered languages, returning (available_lang_ids, missing_lang_ids)."""
        available: list[str] = []
        missing: list[str] = []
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
            ok = True
            for ref in refs:
                try:
                    self.load_ts_language(ref)
                except YscbError:
                    ok = False
                    break
            if ok:
                available.append(lang_id)
            else:
                missing.append(lang_id)
        return (tuple(available), tuple(missing))


def parse_tree_bytes(ts_language: object, source_bytes: bytes) -> object:
    """Parse UTF-8 source bytes with a loaded tree_sitter.Language and return the CST Tree."""
    import tree_sitter as ts

    if not isinstance(ts_language, ts.Language):
        raise YscbError(ErrorCode.BUSINESS_FAILURE, "Expected a tree_sitter.Language instance.")
    parser = ts.Parser(ts_language)
    return parser.parse(source_bytes)


def run_query_matches(
    ts_language: object,
    query_src: str,
    root_node: object,
) -> tuple[object, list[tuple[int, dict[str, list[object]]]]]:
    """Compile and execute a Tree-sitter query via QueryCursor, returning (Query, matches)."""
    import tree_sitter as ts

    if not isinstance(ts_language, ts.Language):
        raise YscbError(ErrorCode.BUSINESS_FAILURE, "Expected a tree_sitter.Language instance.")
    if not isinstance(root_node, ts.Node):
        raise YscbError(ErrorCode.BUSINESS_FAILURE, "Expected a tree_sitter.Node instance.")
    query = ts.Query(ts_language, query_src)
    cursor = ts.QueryCursor(query)
    raw_matches = cursor.matches(root_node)
    out: list[tuple[int, dict[str, list[object]]]] = []
    for pat_idx, cap_map in raw_matches:
        typed_map: dict[str, list[object]] = {str(k): list(v) for k, v in cap_map.items()}
        out.append((int(pat_idx), typed_map))
    return (query, out)
