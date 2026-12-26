"""職責：定義公開不可變 DTO、三座標(uri/rel/name)對稱 glob 編譯與剪枝器及控制面邊界檢查，無磁碟或 DB I/O。
信任：公開 DTO __post_init__ 嚴驗純型別與互斥不變量，內部 Spc*/spc_* 假設 HostPath/SemanticUri 已驗。
並發：全部 DTO 與 SpcCompiledRuleSet 建構後唯讀不可變，跨執行緒零鎖共享。
I/O：純記憶體路徑代數，以 os.path.normcase 與 POSIX '/' 對齊跨平台語意。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import os
from pathlib import Path
from types import MappingProxyType
from typing import Callable, Final, Mapping, Optional, Sequence

from core.foundation.errors import ErrorCode, YscbError
from core.foundation.primitives import (
    HostPath,
    ModuleId,
    SemanticUri,
    SnapshotGen,
    SpaceId,
    SpacePath,
    compile_posix_glob_matcher,
    require_non_none,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
)

SpcUriResolver = Callable[[SemanticUri, str], Optional[HostPath]]

_WILDCARD_CHARS: Final[frozenset[str]] = frozenset({"*", "?", "["})
_UNIVERSAL_GLOBS: Final[frozenset[str]] = frozenset({"*", "**", "**/*"})


class HashPolicy(Enum):
    """空間指紋策略不可變字串列舉(STAT_ONLY/ADAPTIVE/FULL_HASH)。"""

    STAT_ONLY = "stat_only"
    ADAPTIVE = "adaptive"
    FULL_HASH = "full_hash"


@dataclass(frozen=True, slots=True)
class SpaceSpec:
    """邏輯空間或純規則預設集不可變契約。entries 與無控制字元規則序列皆凍結為 tuple。"""

    space_id: SpaceId
    entries: tuple[SemanticUri, ...] = ()
    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    presets: tuple[str, ...] = ()
    compose: tuple[str, ...] = ()
    watch: bool = True
    hash_policy: HashPolicy = HashPolicy.ADAPTIVE
    description: str = ""

    def __post_init__(self) -> None:
        """驗純型別，去空白並攔截規則 \\r/\\n/\\x00 控制字元後轉 tuple；違規拋錯。"""
        if not isinstance(self.space_id, SpaceId):
            raise ValueError(f"SpaceSpec.space_id must be SpaceId, got {self.space_id!r}")
        if not isinstance(self.hash_policy, HashPolicy):
            raise ValueError(f"SpaceSpec.hash_policy must be HashPolicy, got {self.hash_policy!r}")
        require_pure_bool(self.watch, "SpaceSpec.watch")
        require_pure_str(self.description, "SpaceSpec.description")

        norm_entries: list[SemanticUri] = []
        for item in self.entries:
            if not isinstance(item, SemanticUri):
                raise ValueError(f"SpaceSpec.entries requires SemanticUri items, got {item!r}")
            norm_entries.append(item)
        object.__setattr__(self, "entries", tuple(norm_entries))

        for attr_name, raw_seq in (
            ("include", self.include),
            ("exclude", self.exclude),
            ("presets", self.presets),
            ("compose", self.compose),
        ):
            cleaned_items: list[str] = []
            for raw_item in raw_seq:
                require_pure_str(raw_item, f"SpaceSpec.{attr_name} item")
                if any(c in raw_item for c in ("\r", "\n", "\x00")):
                    raise ValueError(f"Control/newline characters forbidden in SpaceSpec.{attr_name} item: {raw_item!r}")
                stripped = raw_item.strip()
                if stripped:
                    cleaned_items.append(stripped)
            object.__setattr__(self, attr_name, tuple(cleaned_items))


@dataclass(frozen=True, slots=True)
class SpaceFileEntry:
    """空間單檔快照值物件。保證 SpacePath/HostPath、非負純 int 大小與 mtime_ns 及純 str 雜湊。"""

    rel_path: SpacePath
    abs_path: HostPath
    size_bytes: int
    mtime_ns: int
    content_hash: str

    def __post_init__(self) -> None:
        """驗 SpacePath、HostPath、非負純 int size_bytes/mtime_ns 與純 str content_hash；違規拋錯。"""
        if not isinstance(self.rel_path, SpacePath):
            raise ValueError(f"SpaceFileEntry.rel_path must be SpacePath, got {self.rel_path!r}")
        if not isinstance(self.abs_path, HostPath):
            raise ValueError(f"SpaceFileEntry.abs_path must be HostPath, got {self.abs_path!r}")
        require_pure_int(self.size_bytes, "SpaceFileEntry.size_bytes", min_val=0)
        require_pure_int(self.mtime_ns, "SpaceFileEntry.mtime_ns", min_val=0)
        require_pure_str(self.content_hash, "SpaceFileEntry.content_hash")


@dataclass(frozen=True, slots=True)
class SpaceMatchExplain:
    """match_path 單點診斷值物件。凍結保存 SpaceId、命中結果與來源空間／規則。"""

    space_id: SpaceId
    matched: bool
    matched_entry: Optional[SemanticUri] = None
    matched_include: Optional[str] = None
    matched_exclude: Optional[str] = None
    source_space: Optional[SpaceId] = None
    reason: str = ""

    def __post_init__(self) -> None:
        """驗 space_id、matched、reason 及可選 SemanticUri/SpaceId/純 str 欄位；違規拋錯。"""
        if not isinstance(self.space_id, SpaceId):
            raise ValueError(f"SpaceMatchExplain.space_id must be SpaceId, got {self.space_id!r}")
        require_pure_bool(self.matched, "SpaceMatchExplain.matched")
        if self.matched_entry is not None and not isinstance(self.matched_entry, SemanticUri):
            raise ValueError(f"SpaceMatchExplain.matched_entry must be SemanticUri or None, got {self.matched_entry!r}")
        if self.matched_include is not None:
            require_pure_str(self.matched_include, "SpaceMatchExplain.matched_include")
        if self.matched_exclude is not None:
            require_pure_str(self.matched_exclude, "SpaceMatchExplain.matched_exclude")
        if self.source_space is not None and not isinstance(self.source_space, SpaceId):
            raise ValueError(f"SpaceMatchExplain.source_space must be SpaceId or None, got {self.source_space!r}")
        require_pure_str(self.reason, "SpaceMatchExplain.reason")


@dataclass(frozen=True, slots=True)
class SpaceDiffBatch:
    """跨世代正交增量變更批次。added/modified/deleted 為兩兩互斥之 SpacePath tuple。"""

    space_id: SpaceId
    from_gen: SnapshotGen
    to_gen: SnapshotGen
    config_hash: str
    merkle_root: str
    added: tuple[SpacePath, ...] = ()
    modified: tuple[SpacePath, ...] = ()
    deleted: tuple[SpacePath, ...] = ()

    def __post_init__(self) -> None:
        """驗 SpaceId、SnapshotGen、雜湊與 SpacePath 序列轉 tuple，強制三集合互斥；重疊或型別錯誤拋錯。"""
        if not isinstance(self.space_id, SpaceId):
            raise ValueError(f"SpaceDiffBatch.space_id must be SpaceId, got {self.space_id!r}")
        if not isinstance(self.from_gen, SnapshotGen) or not isinstance(self.to_gen, SnapshotGen):
            raise ValueError("SpaceDiffBatch.from_gen and to_gen must be SnapshotGen.")
        require_pure_str(self.config_hash, "SpaceDiffBatch.config_hash")
        require_pure_str(self.merkle_root, "SpaceDiffBatch.merkle_root")

        for field_label, seq_val in (
            ("added", self.added),
            ("modified", self.modified),
            ("deleted", self.deleted),
        ):
            out_paths: list[SpacePath] = []
            for sp in seq_val:
                if not isinstance(sp, SpacePath):
                    raise ValueError(f"SpaceDiffBatch.{field_label} requires SpacePath items, got {sp!r}")
                out_paths.append(sp)
            object.__setattr__(self, field_label, tuple(out_paths))

        add_set = set(self.added)
        mod_set = set(self.modified)
        del_set = set(self.deleted)
        if (add_set & mod_set) or (add_set & del_set) or (mod_set & del_set):
            raise ValueError("SpaceDiffBatch added, modified, and deleted sets must be pairwise disjoint.")

    @property
    def has_changes(self) -> bool:
        """檢查 added/modified/deleted 任一非空；有異動回傳 True，否則 False。"""
        return bool(self.added or self.modified or self.deleted)

    @property
    def dirty_files(self) -> tuple[SpacePath, ...]:
        """聯集 added 與 modified 並按字串排序（排除 deleted）；回傳 tuple[SpacePath, ...]。"""
        combined = sorted({*self.added, *self.modified}, key=str)
        return tuple(combined)


@dataclass(frozen=True, slots=True)
class ConsumerCursor:
    """消費者已確認世代游標值物件。保證非空白 consumer_id 並綁定 SpaceId 與 SnapshotGen。"""

    consumer_id: str
    space_id: SpaceId
    acked_gen: SnapshotGen
    config_hash: str
    merkle_root: str

    def __post_init__(self) -> None:
        """驗非空白純 str consumer_id、SpaceId、SnapshotGen 與雜湊純 str；違規拋錯。"""
        require_pure_str(self.consumer_id, "ConsumerCursor.consumer_id")
        if not self.consumer_id.strip():
            raise ValueError("ConsumerCursor.consumer_id must not be empty.")
        if not isinstance(self.space_id, SpaceId):
            raise ValueError(f"ConsumerCursor.space_id must be SpaceId, got {self.space_id!r}")
        if not isinstance(self.acked_gen, SnapshotGen):
            raise ValueError(f"ConsumerCursor.acked_gen must be SnapshotGen, got {self.acked_gen!r}")
        require_pure_str(self.config_hash, "ConsumerCursor.config_hash")
        require_pure_str(self.merkle_root, "ConsumerCursor.merkle_root")


@dataclass(frozen=True, slots=True)
class SpaceStatusSnapshot:
    """空間世代與消費者游標唯讀摘要。保證 file_count >= 0 且 cursors 凍結為 tuple。"""

    space_id: SpaceId
    generation: SnapshotGen
    config_hash: str
    merkle_root: str
    file_count: int
    cursors: tuple[ConsumerCursor, ...] = ()

    def __post_init__(self) -> None:
        """驗 SpaceId、SnapshotGen、雜湊、非負 file_count 與 ConsumerCursor 序列轉 tuple；違規拋錯。"""
        if not isinstance(self.space_id, SpaceId):
            raise ValueError(f"SpaceStatusSnapshot.space_id must be SpaceId, got {self.space_id!r}")
        if not isinstance(self.generation, SnapshotGen):
            raise ValueError(f"SpaceStatusSnapshot.generation must be SnapshotGen, got {self.generation!r}")
        require_pure_str(self.config_hash, "SpaceStatusSnapshot.config_hash")
        require_pure_str(self.merkle_root, "SpaceStatusSnapshot.merkle_root")
        require_pure_int(self.file_count, "SpaceStatusSnapshot.file_count", min_val=0)
        norm_cursors: list[ConsumerCursor] = []
        for cur in self.cursors:
            if not isinstance(cur, ConsumerCursor):
                raise ValueError(f"SpaceStatusSnapshot.cursors requires ConsumerCursor, got {cur!r}")
            norm_cursors.append(cur)
        object.__setattr__(self, "cursors", tuple(norm_cursors))


@dataclass(frozen=True, slots=True)
class GitignoreSyncResult:
    """gitignore 同步結果值物件。groups 驗純字串並封裝為 MappingProxyType。"""

    changed: bool
    target_uri: SemanticUri
    groups: Mapping[str, tuple[str, ...]]

    def __post_init__(self) -> None:
        """驗純 bool changed、SemanticUri 與非空 groups 鍵值純 str 後封裝 MappingProxyType；違規拋錯。"""
        require_pure_bool(self.changed, "GitignoreSyncResult.changed")
        if not isinstance(self.target_uri, SemanticUri):
            raise ValueError(f"GitignoreSyncResult.target_uri must be SemanticUri, got {self.target_uri!r}")
        require_non_none(self.groups, "GitignoreSyncResult.groups")
        frozen_groups: dict[str, tuple[str, ...]] = {}
        for key, vals in self.groups.items():
            require_pure_str(key, "GitignoreSyncResult.groups key")
            clean_vals = tuple(require_pure_str(v, "GitignoreSyncResult.groups pattern") for v in vals)
            frozen_groups[key] = clean_vals
        object.__setattr__(self, "groups", MappingProxyType(frozen_groups))


@dataclass(frozen=True, slots=True)
class SpcRuleItem:
    """內部規則溯源單元。保存 raw_pattern、source_space 與展開入口 entry_uris。"""

    raw_pattern: str
    source_space: SpaceId
    entry_uris: tuple[SemanticUri, ...] = ()


@dataclass(frozen=True, slots=True)
class SpcCandidateCoords:
    """候選路徑三座標結構。保存 normcase POSIX 三座標、區段 parts 與祖先旗標。"""

    norm_abs: str
    project_rel: Optional[str]
    entry_rel: str
    parts: tuple[str, ...]
    is_dir: bool
    is_project_ancestor: bool = False


@dataclass(frozen=True, slots=True)
class _SpcCompiledRule:
    """單條預編譯規則。依 coordinate(all/uri/rel/name) 保存精確值、前綴、副檔名或 matcher。"""

    item: SpcRuleItem
    coordinate: str
    exact_val: Optional[str] = None
    prefix_val: Optional[str] = None
    ext_suffix: Optional[str] = None
    matcher: Optional[Callable[[str], bool]] = None
    dir_only: bool = False
    static_rel_prefix: str = ""


def spc_sort_owner_keys(owners: Sequence[str]) -> tuple[str, ...]:
    """去空與重複，按 'core' 置首、模組字典序居中、'project' 置尾排列 owners；回傳 tuple[str, ...]。"""
    unique = set(owners)
    unique.discard("")
    ordered: list[str] = []
    if "core" in unique:
        ordered.append("core")
        unique.remove("core")
    has_proj = "project" in unique
    if has_proj:
        unique.remove("project")
    ordered.extend(sorted(unique))
    if has_proj:
        ordered.append("project")
    return tuple(ordered)


def spc_normalize_space_id(raw: SpaceId | str) -> Optional[SpaceId]:
    """將 SpaceId 或別名 str 去空白、裸名補 '/' 後交 SpaceId.parse；回傳 SpaceId 或 None，非 str/SpaceId 拋 ValueError。"""
    if isinstance(raw, SpaceId):
        return raw
    if type(raw) is not str:
        raise ValueError(f"space_id must be SpaceId or str, got {raw!r}")
    cleaned = raw.strip()
    if not cleaned:
        return None
    if "/" not in cleaned:
        cleaned = f"/{cleaned}"
    try:
        return SpaceId.parse(cleaned)
    except ValueError:
        return None


def spc_compute_rel_str(target_abs: Path, base_abs: Path) -> Optional[str]:
    """以 POSIX 字串快篩或 Path.relative_to 算無首尾 '/' 之相對路徑；相等回傳 ''，非子路徑回傳 None。"""
    if os.name != "nt":
        t_str = str(target_abs)
        b_str = str(base_abs)
        if t_str == b_str:
            return ""
        if b_str == "/":
            return t_str[1:].strip("/") if t_str.startswith("/") else None
        b_len = len(b_str)
        if len(t_str) > b_len and t_str.startswith(b_str) and t_str[b_len] == "/":
            rel_s = t_str[b_len + 1 :]
            if ".." not in rel_s:
                return rel_s.strip("/")
        elif t_str.startswith("/") and b_str.startswith("/") and ".." not in t_str and ".." not in b_str:
            return None
    try:
        rel = target_abs.relative_to(base_abs).as_posix()
    except ValueError:
        return None
    if rel == ".":
        return ""
    if rel.startswith(".."):
        return None
    return rel.strip("/")


def spc_build_candidate_coords(
    cand_abs: HostPath,
    entry_abs: HostPath,
    proj_root: Optional[HostPath],
    *,
    is_dir: bool,
) -> SpcCandidateCoords:
    """由 HostPath 組裝 normcase POSIX 三座標、去重 parts 與 is_project_ancestor；回傳 SpcCandidateCoords。"""
    norm_abs = os.path.normcase(cand_abs.path.as_posix()).replace("\\", "/").rstrip("/")
    proj_rel_raw = spc_compute_rel_str(cand_abs.path, proj_root.path) if proj_root is not None else None
    proj_rel = os.path.normcase(proj_rel_raw).replace("\\", "/") if proj_rel_raw is not None else None

    ent_rel_raw = spc_compute_rel_str(cand_abs.path, entry_abs.path)
    if ent_rel_raw is None:
        ent_rel = ""
    elif ent_rel_raw == "" and not is_dir:
        ent_rel = os.path.normcase(cand_abs.path.name)
    else:
        ent_rel = os.path.normcase(ent_rel_raw).replace("\\", "/")

    norm_fname = os.path.normcase(cand_abs.path.name)
    dir_segs: list[str] = []
    for rel_src in (ent_rel, proj_rel):
        if not rel_src:
            continue
        raw_parts = [s for s in rel_src.split("/") if s]
        anc_parts = raw_parts if is_dir else raw_parts[:-1]
        for seg in anc_parts:
            if seg not in dir_segs:
                dir_segs.append(seg)
    if is_dir:
        seg_list = list(dir_segs)
    else:
        seg_list = [*dir_segs, norm_fname] if norm_fname else list(dir_segs)
    # Why: 入口在 proj_root 上層時標記祖先，防相對剪枝跳過專案樹
    is_proj_anc = bool(
        is_dir
        and proj_root is not None
        and proj_rel_raw is None
        and spc_compute_rel_str(proj_root.path, cand_abs.path)
    )
    return SpcCandidateCoords(
        norm_abs=norm_abs,
        project_rel=proj_rel,
        entry_rel=ent_rel,
        parts=tuple(seg_list),
        is_dir=is_dir,
        is_project_ancestor=is_proj_anc,
    )


def _normalize_gitignore_caret_classes(pat: str) -> str:
    """掃描 pat 內封閉 '[...]'（留字面 ']'）將首字元 '[^' 轉 POSIX '[!'；回傳 str。"""
    if "[^" not in pat:
        return pat
    out: list[str] = []
    i = 0
    n = len(pat)
    while i < n:
        if pat[i] == "[":
            j = i + 1
            has_caret = j < n and pat[j] == "^"
            if j < n and pat[j] in ("!", "^"):
                j += 1
            if j < n and pat[j] == "]":
                j += 1
            while j < n and pat[j] != "]":
                j += 1
            if j < n:
                if has_caret:
                    out.append("[!" + pat[i + 2 : j + 1])
                else:
                    out.append(pat[i : j + 1])
                i = j + 1
                continue
        out.append(pat[i])
        i += 1
    return "".join(out)


def _compile_glob_matcher(
    norm_pat: str,
    *,
    allow_dir_prefix: bool,
    preserve_leading_slash: bool = False,
) -> Callable[[str], bool]:
    """轉 norm_pat 內 '[^...]' 後委派 compile_posix_glob_matcher；回傳閉包，非法拋 YscbError(CONFIG_INVALID)。"""
    try:
        return compile_posix_glob_matcher(
            _normalize_gitignore_caret_classes(norm_pat),
            allow_dir_prefix=allow_dir_prefix,
            preserve_leading_slash=preserve_leading_slash,
            require_trailing_descendant=False,
        )
    except ValueError as exc:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid glob pattern {norm_pat!r}: {exc}") from exc


def _extract_static_rel_prefix(norm_pat: str) -> str:
    """擷取 norm_pat 首個萬用字元區段前靜態前綴(純字面多段取父目錄)；回傳 str 或 ''。"""
    segs = [s for s in norm_pat.split("/") if s]
    static_segs: list[str] = []
    for seg in segs:
        if any(ch in _WILDCARD_CHARS for ch in seg):
            break
        static_segs.append(seg)
    if not static_segs:
        return ""
    if len(static_segs) == len(segs):
        return "/".join(static_segs[:-1]) + "/" if len(static_segs) > 1 else ""
    return "/".join(static_segs) + "/"


def _compile_uri_coordinate_rule(
    item: SpcRuleItem,
    norm_raw: str,
    dir_only: bool,
    owner: str,
    uri_resolver: SpcUriResolver,
) -> Optional[_SpcCompiledRule]:
    """解析 norm_raw 靜態基底 URI 為物理路徑建立 uri 座標規則；回傳 _SpcCompiledRule 或 None，非法 glob 拋 YscbError。"""
    scheme_part, rest_part = norm_raw.split("://", 1)
    scheme_clean = scheme_part.strip()
    rest_stripped = rest_part.strip("/")
    if not scheme_clean:
        return None
    eff_dir_only = dir_only or (rest_stripped == "**") or rest_stripped.endswith("/**")

    wildcard_idx = -1
    for idx, ch in enumerate(rest_stripped):
        if ch in _WILDCARD_CHARS:
            wildcard_idx = idx
            break

    if wildcard_idx == -1:
        raw_uri = f"{scheme_clean}://{rest_stripped}" if rest_stripped else f"{scheme_clean}://"
        try:
            parsed_uri = SemanticUri.parse(raw_uri)
        except ValueError:
            return None
        eff_owner = item.source_space.owner or owner
        resolved_hp = uri_resolver(parsed_uri, eff_owner)
        if resolved_hp is None:
            return None
        norm_base = os.path.normcase(resolved_hp.path.as_posix()).replace("\\", "/").rstrip("/")
        return _SpcCompiledRule(
            item=item,
            coordinate="uri",
            exact_val=norm_base,
            prefix_val=f"{norm_base}/",
            dir_only=eff_dir_only,
        )

    static_prefix = rest_stripped[:wildcard_idx]
    if "/" in static_prefix:
        static_dir, _ = static_prefix.rsplit("/", 1)
        glob_tail = rest_stripped[len(static_dir) + 1 :]
        raw_base = f"{scheme_clean}://{static_dir}"
    else:
        glob_tail = rest_stripped
        raw_base = f"{scheme_clean}://"

    try:
        base_uri = SemanticUri.parse(raw_base)
    except ValueError:
        return None
    eff_owner = item.source_space.owner or owner
    resolved_base = uri_resolver(base_uri, eff_owner)
    if resolved_base is None:
        return None
    base_posix = os.path.normcase(resolved_base.path.as_posix()).replace("\\", "/").rstrip("/")
    if glob_tail == "**":
        return _SpcCompiledRule(
            item=item,
            coordinate="uri",
            exact_val=base_posix,
            prefix_val=f"{base_posix}/",
            dir_only=True,
        )
    full_glob = os.path.normcase(f"{base_posix}/{glob_tail}" if glob_tail else base_posix).replace("\\", "/")
    return _SpcCompiledRule(
        item=item,
        coordinate="uri",
        prefix_val=f"{base_posix}/",
        matcher=_compile_glob_matcher(full_glob, allow_dir_prefix=True, preserve_leading_slash=True),
        dir_only=eff_dir_only,
    )


def _compile_single_spc_rule(
    item: SpcRuleItem,
    owner: str,
    uri_resolver: SpcUriResolver,
) -> Optional[_SpcCompiledRule]:
    """略空白與 '#'，依結構編譯為 uri/all/rel/name 規則；回傳 _SpcCompiledRule 或 None，非法 glob 拋 YscbError。"""
    raw = item.raw_pattern.strip()
    if not raw or raw.startswith("#"):
        return None
    norm_raw = raw.replace("\\", "/")
    dir_only = norm_raw.endswith("/") and norm_raw != "/"

    if "://" in norm_raw:
        return _compile_uri_coordinate_rule(item, norm_raw, dir_only, owner, uri_resolver)

    had_path_slash = "/" in norm_raw.rstrip("/")
    clean_pat = norm_raw.strip("/")
    if not clean_pat:
        return None
    if clean_pat in _UNIVERSAL_GLOBS and not norm_raw.startswith("/"):
        return _SpcCompiledRule(item=item, coordinate="all", dir_only=dir_only)

    if clean_pat.endswith("/**"):
        dir_only = True

    has_wildcard = any(ch in _WILDCARD_CHARS for ch in clean_pat)
    norm_pat = os.path.normcase(clean_pat).replace("\\", "/")

    if "/" in norm_pat or had_path_slash:
        if norm_pat.endswith("/**") and not any(ch in _WILDCARD_CHARS for ch in norm_pat[:-3]):
            base_seg = norm_pat[:-3].strip("/")
            return _SpcCompiledRule(
                item=item,
                coordinate="rel",
                exact_val=base_seg,
                prefix_val=f"{base_seg}/",
                dir_only=True,
                static_rel_prefix=f"{base_seg}/",
            )
        if not has_wildcard:
            return _SpcCompiledRule(
                item=item,
                coordinate="rel",
                exact_val=norm_pat,
                prefix_val=f"{norm_pat}/",
                dir_only=dir_only,
                static_rel_prefix=_extract_static_rel_prefix(norm_pat),
            )
        return _SpcCompiledRule(
            item=item,
            coordinate="rel",
            matcher=_compile_glob_matcher(norm_pat, allow_dir_prefix=True),
            dir_only=dir_only,
            static_rel_prefix=_extract_static_rel_prefix(norm_pat),
        )

    if not has_wildcard:
        return _SpcCompiledRule(item=item, coordinate="name", exact_val=norm_pat, dir_only=dir_only)
    if norm_pat.startswith("*.") and not any(ch in _WILDCARD_CHARS for ch in norm_pat[1:]):
        return _SpcCompiledRule(item=item, coordinate="name", ext_suffix=norm_pat[1:], dir_only=dir_only)
    return _SpcCompiledRule(
        item=item,
        coordinate="name",
        matcher=_compile_glob_matcher(norm_pat, allow_dir_prefix=False),
        dir_only=dir_only,
    )


def _rule_matches_coords(comp: _SpcCompiledRule, coords: SpcCandidateCoords) -> bool:
    """對稱評估 comp 對 coords 命中(目錄前綴/區段名/dir_only父目錄)；回傳 bool。"""
    # Why: 尾隨 '/' 目錄規則命中父目錄時，後代常規檔對稱命中
    if comp.dir_only and not coords.is_dir:
        dir_segs = coords.parts[:-1]
        if comp.coordinate == "all":
            return bool(dir_segs)
        if comp.coordinate == "name":
            if comp.exact_val is not None:
                return comp.exact_val in dir_segs
            if comp.ext_suffix is not None:
                return any(seg.endswith(comp.ext_suffix) for seg in dir_segs)
            if comp.matcher is not None:
                return any(comp.matcher(seg) for seg in dir_segs)
            return False
        if comp.coordinate == "rel":
            rels = [r for r in (coords.project_rel, coords.entry_rel) if r]
            for rel_v in rels:
                if comp.prefix_val is not None and rel_v.startswith(comp.prefix_val):
                    return True
                if comp.matcher is not None and "/" in rel_v:
                    parent_rel = rel_v.rsplit("/", 1)[0]
                    if comp.matcher(parent_rel):
                        return True
            return False
        if comp.coordinate == "uri":
            if comp.prefix_val is not None and coords.norm_abs.startswith(comp.prefix_val):
                if comp.matcher is None:
                    return True
                if "/" in coords.norm_abs:
                    parent_abs = coords.norm_abs.rsplit("/", 1)[0]
                    base_dir = comp.prefix_val[:-1]
                    if (parent_abs == base_dir or parent_abs.startswith(comp.prefix_val)) and comp.matcher(parent_abs):
                        return True
            return False
        return False

    if comp.coordinate == "all":
        return bool(coords.parts) if comp.dir_only else True

    if comp.coordinate == "uri":
        if comp.exact_val is not None:
            if coords.norm_abs == comp.exact_val:
                return True
            return bool(comp.prefix_val is not None and coords.norm_abs.startswith(comp.prefix_val))
        if (
            comp.prefix_val is not None
            and coords.norm_abs != comp.prefix_val[:-1]
            and not coords.norm_abs.startswith(comp.prefix_val)
        ):
            return False
        return bool(comp.matcher is not None and comp.matcher(coords.norm_abs))

    if comp.coordinate == "rel":
        rels = [r for r in (coords.project_rel, coords.entry_rel) if r]
        for rel_v in rels:
            if comp.exact_val is not None:
                if rel_v == comp.exact_val:
                    return True
                if comp.prefix_val is not None and rel_v.startswith(comp.prefix_val):
                    return True
            elif comp.matcher is not None and comp.matcher(rel_v):
                return True
        return False

    if comp.coordinate == "name":
        if comp.exact_val is not None:
            return comp.exact_val in coords.parts
        if comp.ext_suffix is not None:
            return any(seg.endswith(comp.ext_suffix) for seg in coords.parts)
        if comp.matcher is not None:
            return any(comp.matcher(seg) for seg in coords.parts)
    return False


@dataclass(frozen=True, slots=True)
class SpcLeafRuleView:
    """單層葉節點快速比對檢視：僅於無 _fallback 與無目錄前綴規則時啟用，免為每檔配置 SpcCandidateCoords。"""

    eligible: bool
    has_all: bool
    exact_names: frozenset[str]
    ext_suffixes: tuple[str, ...]
    rel_exact: frozenset[str]
    uri_exact: frozenset[str]


class SpcCompiledRuleSet:
    """對稱預編譯規則集與剪枝器。拆分為 O(1) 集合／前後綴快篩表與 _fallback tuple，唯讀無鎖。"""

    def __init__(
        self,
        rules: Sequence[SpcRuleItem],
        *,
        owner: str,
        uri_resolver: SpcUriResolver,
    ) -> None:
        """編譯 rules，非 dir_only 精確／前後綴入快篩表，餘入 _fallback；非法 glob 拋 YscbError(CONFIG_INVALID)。"""
        self._rules: tuple[SpcRuleItem, ...] = tuple(rules)
        compiled_items: list[_SpcCompiledRule] = []
        fallback_items: list[_SpcCompiledRule] = []
        exact_names: set[str] = set()
        dir_only_exact_names: set[str] = set()
        ext_suffixes: list[str] = []
        rel_exact: set[str] = set()
        dir_only_rel_exact: set[str] = set()
        rel_prefixes: list[str] = []
        uri_exact: set[str] = set()
        dir_only_uri_exact: set[str] = set()
        uri_prefixes: list[str] = []
        has_all = False

        for r_item in self._rules:
            eff_owner = r_item.source_space.owner or owner
            comp = _compile_single_spc_rule(r_item, eff_owner, uri_resolver)
            if comp is None:
                continue
            compiled_items.append(comp)
            covered = False
            if comp.coordinate == "all" and not comp.dir_only:
                has_all = True
                covered = True
            elif comp.coordinate == "name":
                if not comp.dir_only:
                    if comp.exact_val is not None:
                        exact_names.add(comp.exact_val)
                        covered = True
                    elif comp.ext_suffix is not None:
                        ext_suffixes.append(comp.ext_suffix)
                        covered = True
                elif comp.exact_val is not None:
                    dir_only_exact_names.add(comp.exact_val)
                    covered = True
            elif comp.coordinate == "rel" and comp.matcher is None:
                if comp.exact_val is not None:
                    if comp.dir_only:
                        dir_only_rel_exact.add(comp.exact_val)
                    else:
                        rel_exact.add(comp.exact_val)
                    covered = True
                if comp.prefix_val is not None:
                    rel_prefixes.append(comp.prefix_val)
                    if comp.exact_val is None and not comp.dir_only:
                        covered = True
                    elif comp.exact_val is None and comp.dir_only:
                        covered = True
            elif comp.coordinate == "uri" and comp.matcher is None:
                if comp.exact_val is not None:
                    if comp.dir_only:
                        dir_only_uri_exact.add(comp.exact_val)
                    else:
                        uri_exact.add(comp.exact_val)
                    covered = True
                if comp.prefix_val is not None:
                    uri_prefixes.append(comp.prefix_val)
                    if comp.exact_val is None:
                        covered = True
            if not covered:
                fallback_items.append(comp)

        self._compiled: tuple[_SpcCompiledRule, ...] = tuple(compiled_items)
        self._fallback: tuple[_SpcCompiledRule, ...] = tuple(fallback_items)
        self._has_all = has_all
        self._exact_names: frozenset[str] = frozenset(exact_names)
        self._dir_only_exact_names: frozenset[str] = frozenset(dir_only_exact_names)
        self._ext_suffixes: tuple[str, ...] = tuple(ext_suffixes)
        self._rel_exact: frozenset[str] = frozenset(rel_exact)
        self._dir_only_rel_exact: frozenset[str] = frozenset(dir_only_rel_exact)
        self._rel_prefixes: tuple[str, ...] = tuple(rel_prefixes)
        self._uri_exact: frozenset[str] = frozenset(uri_exact)
        self._dir_only_uri_exact: frozenset[str] = frozenset(dir_only_uri_exact)
        self._uri_prefixes: tuple[str, ...] = tuple(uri_prefixes)
        self._leaf_view = SpcLeafRuleView(
            eligible=(not self._fallback and not self._rel_prefixes and not self._uri_prefixes),
            has_all=self._has_all,
            exact_names=self._exact_names,
            ext_suffixes=self._ext_suffixes,
            rel_exact=self._rel_exact,
            uri_exact=self._uri_exact,
        )

    def leaf_fast_view(self) -> SpcLeafRuleView:
        """回傳預建置之唯讀葉節點快篩檢視 SpcLeafRuleView，無 I/O 無鎖。"""
        return self._leaf_view

    @property
    def items(self) -> tuple[SpcRuleItem, ...]:
        """回傳原始規則元組 _rules；回傳 tuple[SpcRuleItem, ...]，不拋錯。"""
        return self._rules

    def find_match(self, coords: SpcCandidateCoords) -> Optional[SpcRuleItem]:
        """按宣告順序走訪 _compiled 找首條命中供診斷溯源；回傳 SpcRuleItem 或 None。"""
        for comp in self._compiled:
            if _rule_matches_coords(comp, coords):
                return comp.item
        return None

    def matches_fast(self, coords: SpcCandidateCoords) -> bool:
        """先查 _has_all、frozenset 精確表與前後綴快篩，未中再測 _fallback；回傳 bool。"""
        if self._has_all:
            return True
        parts = coords.parts
        exact_names = self._exact_names
        if exact_names:
            for seg in parts:
                if seg in exact_names:
                    return True
        dir_only_names = self._dir_only_exact_names
        if dir_only_names:
            dir_segs = parts if coords.is_dir else parts[:-1]
            for seg in dir_segs:
                if seg in dir_only_names:
                    return True
        ext_sufs = self._ext_suffixes
        if ext_sufs:
            for seg in reversed(parts):
                if seg.endswith(ext_sufs):
                    return True
        if self._rel_exact:
            if (coords.project_rel and coords.project_rel in self._rel_exact) or (
                coords.entry_rel and coords.entry_rel in self._rel_exact
            ):
                return True
        if coords.is_dir and self._dir_only_rel_exact:
            if (coords.project_rel and coords.project_rel in self._dir_only_rel_exact) or (
                coords.entry_rel and coords.entry_rel in self._dir_only_rel_exact
            ):
                return True
        if self._rel_prefixes:
            if (coords.project_rel and coords.project_rel.startswith(self._rel_prefixes)) or (
                coords.entry_rel and coords.entry_rel.startswith(self._rel_prefixes)
            ):
                return True
        if self._uri_exact and coords.norm_abs in self._uri_exact:
            return True
        if coords.is_dir and self._dir_only_uri_exact and coords.norm_abs in self._dir_only_uri_exact:
            return True
        if self._uri_prefixes and coords.norm_abs.startswith(self._uri_prefixes):
            return True
        for comp in self._fallback:
            if _rule_matches_coords(comp, coords):
                return True
        return False

    def has_potential_descendant_match(self, dir_coords: SpcCandidateCoords) -> bool:
        """保守判定 dir_coords 子樹是否有後代可能命中（驗 all/name、前綴與 is_project_ancestor）；回傳 bool。"""
        if not self._compiled:
            return False
        dir_abs_prefix = f"{dir_coords.norm_abs.rstrip('/')}/"
        has_root_rel = (
            (dir_coords.project_rel == "")
            or (dir_coords.entry_rel == "")
            or dir_coords.is_project_ancestor
        )
        rels = [r.strip("/") for r in (dir_coords.project_rel, dir_coords.entry_rel) if r]
        rel_prefixes = [f"{r}/" for r in rels if r]

        for comp in self._compiled:
            if comp.coordinate in ("all", "name"):
                return True
            if comp.coordinate == "uri":
                if comp.exact_val is not None and comp.exact_val.startswith(dir_abs_prefix):
                    return True
                if comp.prefix_val is not None and (
                    comp.prefix_val.startswith(dir_abs_prefix) or dir_abs_prefix.startswith(comp.prefix_val)
                ):
                    return True
                continue
            if comp.coordinate == "rel":
                # Why: 根或專案祖先座標下任何 rel 規則皆可能命中後代，禁剪枝
                if has_root_rel or not rel_prefixes:
                    return True
                if comp.matcher is not None:
                    if not comp.static_rel_prefix:
                        return True
                    if any(
                        comp.static_rel_prefix.startswith(rp) or rp.startswith(comp.static_rel_prefix)
                        for rp in rel_prefixes
                    ):
                        return True
                    continue
                for rp in rel_prefixes:
                    if comp.exact_val is not None and comp.exact_val.startswith(rp):
                        return True
                    if comp.prefix_val is not None and (
                        comp.prefix_val.startswith(rp) or rp.startswith(comp.prefix_val)
                    ):
                        return True
                for r_val in rels:
                    if comp.exact_val is not None and f"/{r_val}/".endswith(f"/{comp.exact_val.split('/', 1)[0]}/"):
                        return True
                    if comp.prefix_val is not None and f"/{r_val}/".endswith(f"/{comp.prefix_val.split('/', 1)[0]}/"):
                        return True
        return False


_SPC_KERNEL_ONLY_SCHEMES: frozenset[str] = frozenset(
    {"yscb", "module", "module.mirror", "snapshot", "yscb.venv"}
)
_SPC_PRIVATE_MODULE_SCHEMES: frozenset[str] = frozenset(
    {"config.local", "cache", "storage.local"}
)
_SPC_HOST_ROOT_CONTROL_FILENAMES: frozenset[str] = frozenset(
    {"yscb.config.json", "yscb.config.local.json", "yscb.py", ".gitignore", ".yscbignore"}
)
_EMPTY_AUTH_SCHEMES: Final[Mapping[str, frozenset[str]]] = MappingProxyType({})


def _empty_auth_schemes_map() -> Mapping[str, frozenset[str]]:
    """回傳唯讀空授權 Scheme 映射（無可變預設）。"""
    return _EMPTY_AUTH_SCHEMES


@dataclass(frozen=True, slots=True)
class SpcControlPlaneRoots:
    """控制面物理根值物件。保存可選 yscb_root/host_dir/proj_root 與唯讀授權表供邊界檢查參照。"""

    yscb_root: Optional[HostPath] = None
    host_dir: Optional[HostPath] = None
    proj_root: Optional[HostPath] = None
    authorized_readonly_schemes: Mapping[str, frozenset[str]] = field(default_factory=_empty_auth_schemes_map)


def spc_check_space_uri_owner_boundary(
    uri: SemanticUri,
    owner: str,
    *,
    is_readonly_space: bool = False,
    authorized_schemes: frozenset[str] = frozenset(),
) -> Optional[str]:
    """'core' 放行，餘攔截核心 scheme、'@/' 誤用、他模組私有區與未授權唯讀鎖定；合法回傳 None，違規回傳原因 str。"""
    if owner == "core":
        return None
    scheme = uri.scheme
    if scheme in _SPC_KERNEL_ONLY_SCHEMES:
        return f"Non-core space owner '{owner or 'project'}' cannot reference kernel-reserved scheme '{scheme}://'."
    if is_readonly_space and owner not in ("", "project") and scheme in authorized_schemes:
        return None
    if is_readonly_space and scheme in ("config", "yscb.host"):
        return f"Non-core readonly space '{owner}/readonly' cannot lock '{scheme}://'."
    bound = uri
    if uri.uses_module_placeholder:
        if not owner or owner == "project":
            return f"Space owner '{owner or 'project'}' cannot use '@/' module placeholder in '{uri}'."
        try:
            bound = uri.bind_module(ModuleId(owner))
        except ValueError as exc:
            return str(exc)
    first_seg = bound.rel_path.split("/", 1)[0] if bound.rel_path else ""
    if owner in ("", "project") and scheme in ("config.local", "storage.local"):
        return f"Non-core space owner '{owner or 'project'}' cannot reference module-private scheme '{scheme}://'."
    if is_readonly_space:
        if owner in ("", "project") and scheme in (*_SPC_PRIVATE_MODULE_SCHEMES, "storage", "module.source", "module.build"):
            return f"Non-core readonly space '{owner or 'project'}/readonly' cannot lock '{scheme}://'."
        if owner not in ("", "project") and scheme in ("storage", "module.source", "module.build") and first_seg != owner:
            return f"Module readonly space '{owner}/readonly' cannot lock foreign '{scheme}://' URI '{uri}'."
    if owner and owner != "project":
        if scheme in _SPC_PRIVATE_MODULE_SCHEMES and first_seg != owner:
            return f"Module space owner '{owner}' cannot reference foreign module-isolated URI '{uri}'."
        if scheme == "config" and first_seg != owner:
            return f"Module space owner '{owner}' cannot reference foreign config URI '{uri}'."
    return None


def spc_extract_embedded_rule_uri(raw_pattern: str) -> Optional[SemanticUri]:
    """剝空白／註解／'!'，擷取 '://' 後萬用字元前靜態基底交 SemanticUri.parse；回傳 SemanticUri 或 None，非法拋 ValueError。"""
    cleaned = raw_pattern.strip()
    if not cleaned or cleaned.startswith("#"):
        return None
    if cleaned.startswith("!"):
        cleaned = cleaned[1:].strip()
    if "://" not in cleaned:
        return None
    scheme_part, rest_part = cleaned.split("://", 1)
    scheme_clean = scheme_part.strip()
    rest_clean = rest_part.strip().lstrip("/\\").replace("\\", "/").rstrip("/")
    wildcard_idx = -1
    for idx, ch in enumerate(rest_clean):
        if ch in _WILDCARD_CHARS:
            wildcard_idx = idx
            break
    if wildcard_idx == -1:
        base_rel = rest_clean
    else:
        static_prefix = rest_clean[:wildcard_idx]
        base_rel = static_prefix.rsplit("/", 1)[0] if "/" in static_prefix else ""
    raw_uri_str = f"{scheme_clean}://{base_rel}" if base_rel else f"{scheme_clean}://"
    return SemanticUri.parse(raw_uri_str)


_SPC_YSCB_PROTECTED_SUBTREES: tuple[str, ...] = (
    ".modules",
    ".build",
    ".mirror",
    ".snapshots",
    ".temp",
    ".venv",
    "config/core",
    "config.local/core",
    "storage/core",
    "storage.local/core",
    ".cache/core",
    ".cache/locks",
    ".cache/daemon",
    ".cache/wheels",
    "source/core",
    ".yscbignore",
    "yscb.config.json",
    "yscb.config.local.json",
)


def spc_is_foreign_yscb_subtree(
    rel_yscb: str,
    owner: str,
    *,
    is_readonly_space: bool,
    authorized_schemes: frozenset[str] = frozenset(),
) -> bool:
    """判定非 'core' 於 rel_yscb 是否觸及他模組私有區或唯讀禁鎖子樹；越界回傳 True。"""
    if owner == "core":
        return False
    parts = [p for p in rel_yscb.split("/") if p]
    if not parts:
        return True
    area = parts[0].lower()
    sub_owner = parts[1] if len(parts) >= 2 else ""
    if area in ("config.local", "storage.local"):
        if owner in ("", "project") or not sub_owner or sub_owner != owner:
            return True
    elif area == ".cache":
        if is_readonly_space and owner in ("", "project"):
            return True
        if owner not in ("", "project") and (not sub_owner or sub_owner != owner):
            return True
    elif area == "config":
        if is_readonly_space:
            return True
        if owner not in ("", "project") and (not sub_owner or sub_owner != owner):
            return True
    elif area == "storage":
        if is_readonly_space and (owner in ("", "project") or not sub_owner or sub_owner != owner):
            return True
    elif area == "source":
        if is_readonly_space and ("module.source" not in authorized_schemes) and (
            owner in ("", "project") or not sub_owner or sub_owner != owner
        ):
            return True
    return False


def spc_is_control_plane_reserved_path(
    cand_hp: HostPath,
    roots: SpcControlPlaneRoots,
    *,
    entry_hp: Optional[HostPath] = None,
    owner: Optional[str] = None,
    is_readonly_space: bool = False,
    allow_source_core_read: bool = False,
) -> bool:
    """檢查 cand_hp 是否落於受保護 yscb 子樹、暫存項、他模組區、控制檔、proj_root/.gitignore 或 .git；回傳 bool。"""
    cand_p = cand_hp.path
    owner_auth: frozenset[str] = (
        roots.authorized_readonly_schemes.get(owner, frozenset())
        if (is_readonly_space and owner and owner not in ("core", "project"))
        else frozenset()
    )
    if roots.yscb_root is not None:
        rel_yscb = spc_compute_rel_str(cand_p, roots.yscb_root.path)
        if rel_yscb is not None:
            is_flat_or_sub_proj = (
                roots.proj_root is not None
                and spc_compute_rel_str(roots.proj_root.path, roots.yscb_root.path) is not None
                and spc_compute_rel_str(cand_p, roots.proj_root.path) is not None
            )
            if not is_flat_or_sub_proj and (
                entry_hp is None or spc_compute_rel_str(entry_hp.path, roots.yscb_root.path) is None
            ):
                return True
            norm_rel = rel_yscb.lower()
            norm_first = norm_rel.split("/", 1)[0]
            allow_source_core = (is_readonly_space and ("module.source" in owner_auth)) or (
                allow_source_core_read and not is_readonly_space
            )
            if norm_first.startswith((".staging_", ".tmp_")) or any(
                (not (allow_source_core and pfx == "source/core"))
                and (norm_rel == pfx or norm_rel.startswith(f"{pfx}/"))
                for pfx in _SPC_YSCB_PROTECTED_SUBTREES
            ):
                return True
            if norm_rel == "":
                if not is_flat_or_sub_proj:
                    return True
            elif owner is not None and spc_is_foreign_yscb_subtree(
                rel_yscb,
                owner,
                is_readonly_space=is_readonly_space,
                authorized_schemes=owner_auth,
            ):
                return True
    if roots.host_dir is not None and cand_p.parent == roots.host_dir.path:
        if os.path.normcase(cand_p.name) in _SPC_HOST_ROOT_CONTROL_FILENAMES:
            return True
    if roots.proj_root is not None and cand_p.parent == roots.proj_root.path:
        if os.path.normcase(cand_p.name) == ".gitignore":
            return True
    for base_hp in (roots.proj_root, roots.host_dir):
        if base_hp is None:
            continue
        rel = spc_compute_rel_str(cand_p, base_hp.path)
        if rel:
            if any(os.path.normcase(seg) == ".git" for seg in rel.split("/") if seg):
                return True
    return False
