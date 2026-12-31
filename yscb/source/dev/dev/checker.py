"""Dev 2.0 統一無特例靜態憲法檢查引擎（純 ScopedVfs + 純 SDK 門面）。

職責邊界：集中管理 KNOWN_RULE_IDS、config://dev 宣告式規則覆寫校驗、Manifest v2 結構驗證、
六大類別（MANIFEST/STRUCTURE/IMPORT/QUALITY/ISOLATION/CONTRACT）靜態掃描、core.compile_contracts
契約驗證與外部 check_validators 掛載；引擎內零模組名硬編碼特判。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import importlib.metadata
import json
import os
from pathlib import PurePosixPath
import re
import stat
import sys
import time
from typing import Callable, Final, Mapping, Optional, Sequence

from core.surface.sdk import Empty, ErrorCode, ProgressEvent, SemanticUri, TaskContext, TaskRef, YscbError
from core.surface.sdk.advanced import (
    JsonValue,
    ModuleId,
    SemVer4,
    VersionConstraint,
    VfsStat,
    is_stat_symlink_or_reparse,
)

from ._prof import prof_scope

from .ast_rules import (
    SourceAuditContext,
    audit_launcher_source,
    audit_python_source,
    audit_test_base_classes,
    check_file_syntax,
    check_file_syntax_only,
    check_py311_fstring_compat,
    may_contain_fstring_backslash,
)
from .discovery import (
    PEP440_CLAUSE_RE,
    PEP440_OP_SPACE_RE,
    VENV_GROUP_RE,
    compile_exclude_patterns,
    discover_source_modules,
    is_atomic_staging_name,
    is_valid_vfs_segment,
    match_posix_glob,
    normalize_pep503_token,
    parse_ignore_patterns,
    thaw_json_value,
    try_resolve_physical_dir,
)
from .models import (
    CORE_COMPILE_CONTRACTS_REF,
    CheckConfig,
    CheckFinding,
    CheckIssue,
    CheckModuleInput,
    CheckModuleOutput,
    CheckSeverity,
    CheckValidatorContribution,
    CheckValidatorInput,
    CheckValidatorOutput,
    CompileContractsRequest,
    DevConfig,
    ModuleCheckReport,
)

KNOWN_RULE_IDS: Final[frozenset[str]] = frozenset(
    {
        "MANIFEST_INVALID",
        "LEGACY_HOOK_FILE",
        "STALE_CONTRACT_ARTIFACT",
        "SCATTERED_CONFIG_FILE",
        "INVALID_CONFIGURABLE_FILE",
        "LEFTOVER_TEMP_FILE",
        "TEST_BASE_CLASS_VIOLATION",
        "MODULE_README_MISSING",
        "DOCS_PATH_POLLUTION",
        "DOCS_INTERNAL_TAG_POLLUTION",
        "CONTRIBUTES_JSON_INVALID",
        "CONTRIBUTES_SCHEMA_VIOLATION",
        "LOCALE_JSON_INVALID",
        "FORBIDDEN_CORE_IMPORT",
        "INVALID_YSCB_SDK_IMPORT",
        "CROSS_MODULE_SOURCE_IMPORT",
        "UNDECLARED_THIRD_PARTY_IMPORT",
        "FORBIDDEN_PICKLE_IMPORT",
        "SDK_PURITY_VIOLATION",
        "SYNTAX_ERROR",
        "PY311_FSTRING_BACKSLASH",
        "SYMTABLE_UNDEFINED",
        "SYMTABLE_UNUSED_LOCAL",
        "UNUSED_OR_DUPLICATE_IMPORT",
        "DUPLICATE_DEF",
        "MUTABLE_DEFAULT_ARG",
        "FORBIDDEN_ANY",
        "FORBIDDEN_TYPE_IGNORE",
        "FORBIDDEN_ASSERT",
        "FORBIDDEN_PRINT",
        "FORBIDDEN_PROCESS_CACHE",
        "FORBIDDEN_DYNAMIC_REFLECTION",
        "FORBIDDEN_IMPLICIT_CWD",
        "FORBIDDEN_SYS_PATH_MUTATION",
        "FORBIDDEN_OS_ENVIRON",
        "FORBIDDEN_RAW_OPEN",
        "FORBIDDEN_OS_PATH",
        "FORBIDDEN_HOST_PATHLIB",
        "FORBIDDEN_SUBPROCESS",
        "FORBIDDEN_THREADING_LOCK",
        "FORBIDDEN_UNMANAGED_THREAD",
        "FORBIDDEN_DAEMON_KILLER",
        "FORBIDDEN_GLOBAL_STMT",
        "LAUNCHER_STATIC_VIOLATION",
        "CONTRACT_COMPILE_FAILED",
        "INVALID_ONBOARDING_COMMAND",
        "EXTERNAL_VALIDATOR_ERROR",
    }
)

RESERVED_NON_MODULE_IDS: Final[frozenset[str]] = frozenset({"locks", "wheels", "daemon", "logs", "project"})
MANIFEST_ALLOWED_KEYS: Final[frozenset[str]] = frozenset(
    {
        "schema_version",
        "id",
        "version",
        "description",
        "entry",
        "dependencies",
        "optional",
        "pip_dependencies",
        "venv_group",
        "eager_warmup",
        "onboarding",
        "release",
    }
)
OPTIONAL_ALLOWED_KEYS: Final[frozenset[str]] = frozenset({"version", "hint"})
_RELEASE_ALLOWED_KEYS: Final[frozenset[str]] = frozenset({"type", "release_type", "urgency", "summary"})
_RELEASE_VALID_URGENCIES: Final[frozenset[str]] = frozenset({"optional", "recommended", "critical"})
_ARCHIVE_SPEC_SUFFIXES: Final[tuple[str, ...]] = (".whl", ".zip", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz", ".tar")
_STALE_CONTRACT_PATHS: Final[frozenset[str]] = frozenset(
    {"tasks.index.json", "config.schema.json", "contributes/_schema.json"}
)
_VALID_SEVERITIES: Final[frozenset[str]] = frozenset(item.value for item in CheckSeverity)
_BUILTIN_SCAN_EXCLUDES: Final[tuple[str, ...]] = (
    "__pycache__",
    "*.pyc",
    "*.pyo",
    ".git",
    ".changes",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "node_modules",
    "*.egg-info",
)
_PKG_DISTS_CACHE: dict[tuple[object, ...], Mapping[str, tuple[str, ...]]] = {}


@dataclass(frozen=True, slots=True)
class _CoreEnvListReply:
    """`core.env.list` 回傳之精簡契約投影（供 Tier-1 pip 套件反查）。"""

    summary: str = ""
    data: Mapping[str, JsonValue] = field(default_factory=dict)
    code: int = 0


_CORE_ENV_LIST_REF: Final[TaskRef[Empty, _CoreEnvListReply]] = TaskRef(
    "core.env.list", Empty, _CoreEnvListReply
)


@dataclass(frozen=True, slots=True)
class _ValidatedCheckPolicy:
    overrides: Mapping[str, Mapping[str, tuple[str, ...]]]
    severities: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class _ParsedManifestInfo:
    declared_dep_pkgs: frozenset[str]
    is_tier0: bool
    declared_pip_pkgs: frozenset[str] = frozenset()
    onboarding: tuple[str, ...] = ()


def has_control_chars(text: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def validate_check_config(cfg: CheckConfig) -> tuple[Mapping[str, Mapping[str, tuple[str, ...]]], Mapping[str, str]]:
    """驗證 config://dev check 宣告式組態；非法模組 ID、未知規則、非法嚴重度或越界樣式拋 CONFIG_INVALID。"""
    clean_overrides: dict[str, dict[str, tuple[str, ...]]] = {}
    for raw_mod, rules_map in cfg.rule_overrides.items():
        try:
            mid = ModuleId(raw_mod)
        except ValueError as exc:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid module ID in dev.check.rule_overrides: {raw_mod!r}") from exc
        if mid.value in RESERVED_NON_MODULE_IDS:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Reserved identifier not allowed in dev.check.rule_overrides: {raw_mod!r}")
        mod_rules: dict[str, tuple[str, ...]] = {}
        for rule_id, patterns in rules_map.items():
            if rule_id not in KNOWN_RULE_IDS:
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Unknown rule ID in dev.check.rule_overrides[{mid.value!r}]: {rule_id!r}")
            clean_pats: list[str] = []
            for pat in patterns:
                stripped = pat.strip()
                if not stripped or "\\" in stripped or ".." in PurePosixPath(stripped).parts or has_control_chars(stripped):
                    raise YscbError(
                        ErrorCode.CONFIG_INVALID,
                        f"Invalid glob pattern in dev.check.rule_overrides[{mid.value!r}][{rule_id!r}]: {pat!r}",
                    )
                clean_pats.append(stripped)
            mod_rules[rule_id] = tuple(clean_pats)
        clean_overrides[mid.value] = mod_rules

    clean_severities: dict[str, str] = {}
    for rule_id, raw_sev in cfg.rule_severities.items():
        if rule_id not in KNOWN_RULE_IDS:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Unknown rule ID in dev.check.rule_severities: {rule_id!r}")
        norm_sev = raw_sev.strip().upper()
        if norm_sev not in _VALID_SEVERITIES:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Invalid severity for rule {rule_id!r}: {raw_sev!r} (expected FAIL, WARN, or OFF)",
            )
        clean_severities[rule_id] = norm_sev
    return (clean_overrides, clean_severities)


def normalize_pip_key(raw_key: object) -> Optional[str]:
    if type(raw_key) is not str or has_control_chars(raw_key):
        return None
    clean_pkg = raw_key.strip()
    if not clean_pkg:
        return None
    if "[" not in clean_pkg and "]" not in clean_pkg:
        return normalize_pep503_token(clean_pkg)
    if not clean_pkg.endswith("]") or clean_pkg.count("[") != 1 or clean_pkg.count("]") != 1:
        return None
    base_part, extras_part = clean_pkg[:-1].split("[", 1)
    canon_base = normalize_pep503_token(base_part)
    if canon_base is None:
        return None
    raw_extras = [item.strip() for item in extras_part.split(",")]
    if not raw_extras or any(not item for item in raw_extras):
        return None
    norm_extras: list[str] = []
    seen_extras: set[str] = set()
    for extra_item in raw_extras:
        canon_extra = normalize_pep503_token(extra_item)
        if canon_extra is None or canon_extra in seen_extras:
            return None
        seen_extras.add(canon_extra)
        norm_extras.append(canon_extra)
    norm_extras.sort()
    return f"{canon_base}[{','.join(norm_extras)}]"


def is_valid_pip_spec(raw_spec: object) -> bool:
    if type(raw_spec) is not str or has_control_chars(raw_spec):
        return False
    clean_spec = raw_spec.strip()
    if clean_spec.startswith("-"):
        return False
    if not clean_spec or clean_spec == "*":
        return True
    parts = [seg.strip() for seg in clean_spec.split(",")]
    if not parts or any(not seg for seg in parts):
        return False
    for seg in parts:
        if seg.lower().endswith(_ARCHIVE_SPEC_SUFFIXES):
            return False
        compact = PEP440_OP_SPACE_RE.sub(r"\1", seg)
        if compact in ("*", "==*"):
            continue
        if PEP440_CLAUSE_RE.fullmatch(compact) is None:
            return False
    return True


def _path_mtime_sig(search_paths: Sequence[str]) -> tuple[tuple[str, int], ...]:
    """收集搜尋目錄之 mtime_ns 指紋，確保套件安裝／修復後快取立即失效。"""
    sig: list[tuple[str, int]] = []
    for raw_p in search_paths:
        if not raw_p:
            continue
        try:
            st = os.stat(raw_p)
            sig.append((raw_p, st.st_mtime_ns))
        except OSError:
            sig.append((raw_p, -1))
    return tuple(sig)


def _scan_distributions_in_paths(search_paths: Sequence[str]) -> Mapping[str, tuple[str, ...]]:
    """自指定外部 site-packages 目錄清單掃描頂層套件與分發名稱對照表。"""
    pkg_to_dists: dict[str, list[str]] = {}
    try:
        dists = importlib.metadata.distributions(path=list(search_paths))
        for dist in dists:
            dist_name = dist.metadata.get("Name") if dist.metadata is not None else None
            if not isinstance(dist_name, str) or not dist_name.strip():
                continue
            top_names: set[str] = set()
            top_txt = dist.read_text("top_level.txt")
            if top_txt:
                for line in top_txt.splitlines():
                    tok = line.strip()
                    if tok:
                        top_names.add(tok)
            if not top_names and dist.files:
                for rel_file in dist.files:
                    parts = rel_file.parts
                    if not parts:
                        continue
                    head = parts[0]
                    if head.endswith(".py"):
                        stem = head[:-3]
                        if stem and stem != "__init__":
                            top_names.add(stem)
                    elif not head.endswith((".dist-info", ".data", ".egg-info")) and "." not in head:
                        top_names.add(head)
            for pkg in top_names:
                bucket = pkg_to_dists.setdefault(pkg, [])
                if dist_name not in bucket:
                    bucket.append(dist_name)
    except (OSError, ValueError):
        return {}
    return {k: tuple(v) for k, v in pkg_to_dists.items()}


def _get_cached_packages_distributions(
    extra_paths: Sequence[str] = (),
) -> Mapping[str, tuple[str, ...]]:
    """依直譯器與搜尋路徑目錄 mtime_ns 指紋快取頂層套件分發對照表（支援額外 Tier-1 .venv 路徑）。"""
    host_paths = tuple(sys.path)
    host_key: tuple[object, ...] = ("host", sys.executable, _path_mtime_sig(host_paths))
    host_map = _PKG_DISTS_CACHE.get(host_key)
    if host_map is None:
        try:
            raw_map = importlib.metadata.packages_distributions()
        except (OSError, ValueError):
            raw_map = {}
        host_map = {str(k): tuple(v) for k, v in raw_map.items()}
        if len(_PKG_DISTS_CACHE) >= 16:
            _PKG_DISTS_CACHE.clear()
        _PKG_DISTS_CACHE[host_key] = host_map

    if not extra_paths:
        return host_map

    host_set = set(host_paths)
    norm_extra = tuple(sorted({p for p in extra_paths if p and p not in host_set}))
    if not norm_extra:
        return host_map

    extra_key: tuple[object, ...] = ("extra", _path_mtime_sig(norm_extra))
    extra_map = _PKG_DISTS_CACHE.get(extra_key)
    if extra_map is None:
        extra_map = _scan_distributions_in_paths(norm_extra)
        if len(_PKG_DISTS_CACHE) >= 16:
            _PKG_DISTS_CACHE.clear()
        _PKG_DISTS_CACHE[extra_key] = extra_map

    if not extra_map:
        return host_map
    merged: dict[str, tuple[str, ...]] = dict(host_map)
    for pkg, dists in extra_map.items():
        prev = merged.get(pkg)
        if prev is None:
            merged[pkg] = dists
        else:
            merged[pkg] = tuple(dict.fromkeys((*prev, *dists)))
    return merged


def _discover_tier1_site_packages(
    ctx: TaskContext,
    mod_id: str,
    venv_group: Optional[str],
    shared_envs_cache: Optional[list[Optional[tuple[Mapping[str, JsonValue], ...]]]] = None,
) -> tuple[str, ...]:
    """透過 core.env.list 查詢與目標 Tier-1 模組相符之就緒 .venv site-packages 實體路徑。"""
    env_items: Optional[tuple[Mapping[str, JsonValue], ...]] = (
        shared_envs_cache[0] if (shared_envs_cache is not None and shared_envs_cache) else None
    )
    if env_items is None:
        try:
            outcome = ctx.call(_CORE_ENV_LIST_REF, Empty())
            raw_envs = outcome.value.data.get("environments") if (outcome.ok and outcome.value is not None) else None
            env_items = (
                tuple(item for item in raw_envs if isinstance(item, Mapping))
                if isinstance(raw_envs, (list, tuple))
                else ()
            )
        except (YscbError, AttributeError):
            env_items = ()
        if shared_envs_cache is not None and shared_envs_cache:
            shared_envs_cache[0] = env_items

    if not env_items:
        return ()
    expected_group = venv_group.strip() if (isinstance(venv_group, str) and venv_group.strip()) else f"mod_{mod_id}"
    cur_py_tag = f"py{sys.version_info.major}{sys.version_info.minor}"
    matched_dirs: list[str] = []
    seen_dirs: set[str] = set()
    for item in env_items:
        meta = item.get("metadata")
        if not isinstance(meta, Mapping) or meta.get("complete") is not True:
            continue
        py_tag = meta.get("py_tag")
        if isinstance(py_tag, str) and py_tag and py_tag != cur_py_tag:
            continue
        bound_raw = item.get("bound_modules")
        bound_mods = (
            {str(m) for m in bound_raw if isinstance(m, str)}
            if isinstance(bound_raw, (list, tuple))
            else set()
        )
        if mod_id not in bound_mods and meta.get("group") != expected_group:
            continue
        sp_raw = item.get("site_packages_dirs")
        if not isinstance(sp_raw, (list, tuple)):
            continue
        for sp_dir in sp_raw:
            if isinstance(sp_dir, str) and sp_dir.strip() and sp_dir not in seen_dirs:
                seen_dirs.add(sp_dir)
                matched_dirs.append(sp_dir)
    return tuple(sorted(matched_dirs))


def _resolve_declared_pip_pkgs(
    canon_pip_keys: set[str],
    *,
    extra_site_packages: Sequence[str] = (),
) -> frozenset[str]:
    """將 manifest.pip_dependencies 正規化鍵展開為允許匯入之頂層 Python 套件名集合。"""
    if not canon_pip_keys:
        return frozenset()
    base_dists: set[str] = set()
    allowed: set[str] = set()
    for canon_pk in canon_pip_keys:
        base_dist = canon_pk.split("[", 1)[0]
        if not base_dist:
            continue
        base_dists.add(base_dist)
        allowed.add(base_dist.replace("-", "_"))
    pkg_to_dists = _get_cached_packages_distributions(extra_site_packages)
    for imp_pkg, dist_names in pkg_to_dists.items():
        for dist_name in dist_names:
            norm_dn = normalize_pep503_token(dist_name)
            if norm_dn is not None and norm_dn in base_dists:
                allowed.add(imp_pkg)
                allowed.add(imp_pkg.lower())
    return frozenset(allowed)


_WARM_MANIFEST_MAX_ENTRIES: Final[int] = 256
_WARM_IGNORE_MAX_ENTRIES: Final[int] = 256
_WARM_SCHEMA_MAX_ENTRIES: Final[int] = 128


class DevCheckWarmCache:
    """綁定 ScopedVfs 生命週期之有界無鎖熱檢查快取（強參照防 ABA，VFS 輪換即全數重設）。"""

    __slots__ = ("_vfs_ref", "manifest_memo", "ignore_memo", "schema_memo")

    def __init__(self) -> None:
        self._vfs_ref: Optional[object] = None
        self.manifest_memo: dict[
            tuple[str, str],
            tuple[int, int, int, str, frozenset[str], bool, frozenset[str], Optional[str], tuple[str, ...]],
        ] = {}
        self.ignore_memo: dict[str, tuple[int, int, int, tuple[str, ...]]] = {}
        self.schema_memo: dict[str, tuple[int, int, int, Optional[Mapping[str, object]], str]] = {}

    def bind_vfs(
        self,
        vfs: object,
        py_stat_memo: Optional[dict[tuple[str, str], tuple[int, int, int, str]]] = None,
    ) -> None:
        if self._vfs_ref is not vfs:
            self._vfs_ref = vfs
            self.manifest_memo.clear()
            self.ignore_memo.clear()
            self.schema_memo.clear()
            if py_stat_memo is not None:
                py_stat_memo.clear()


def _split_uri_scheme_rel(uri: str) -> tuple[str, str]:
    if "://" in uri:
        scheme, rel = uri.split("://", 1)
        return (scheme, rel.strip("/"))
    return ("module.source", uri.strip("/"))


def _walk_source_files_pruned_with_stat(
    ctx: TaskContext,
    src_root: str,
    mod_id: str,
    ignore_patterns: Sequence[str],
    *,
    pre_root_entries: Optional[Sequence[tuple[SemanticUri, VfsStat]]] = None,
    phys_root_path: Optional[str] = None,
) -> list[tuple[str, SemanticUri, VfsStat]]:
    """自頂向下掃描模組源碼樹並保留各檔 VfsStat，於遞迴前剪枝忽略目錄。"""
    compiled_excludes = compile_exclude_patterns(ignore_patterns)
    prefix = f"{mod_id}/"
    prefix_len = len(prefix)
    collected: list[tuple[str, SemanticUri, VfsStat]] = []

    raw_root = phys_root_path if phys_root_path is not None else try_resolve_physical_dir(ctx, src_root)
    if raw_root:
        scheme, _ = _split_uri_scheme_rel(src_root)
        pstack: list[tuple[str, str]] = [(raw_root, "")]
        while pstack:
            cur_dir, rel_dir_prefix = pstack.pop()
            try:
                scandir_it = os.scandir(cur_dir)
            except OSError:
                continue
            with scandir_it as it:
                for ent in it:
                    ename = ent.name
                    if is_atomic_staging_name(ename) or not is_valid_vfs_segment(ename):
                        continue
                    rel_posix = f"{rel_dir_prefix}{ename}" if rel_dir_prefix else ename
                    if compiled_excludes.matches(rel_posix):
                        continue
                    try:
                        st = ent.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if ent.is_symlink() or is_stat_symlink_or_reparse(st):
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        if compiled_excludes.matches(f"{rel_posix}/"):
                            continue
                        pstack.append((ent.path, f"{rel_posix}/"))
                        continue
                    if not stat.S_ISREG(st.st_mode):
                        continue
                    vfs_st = VfsStat(
                        exists=True,
                        is_dir=False,
                        is_readonly=False,
                        size_bytes=int(st.st_size),
                        mtime_ns=int(st.st_mtime_ns),
                        ino=int(st.st_ino),
                    )
                    collected.append((rel_posix, SemanticUri(scheme, f"{prefix}{rel_posix}"), vfs_st))
        collected.sort(key=lambda item: item[0])
        return collected

    stack: list[SemanticUri | str] = []
    if pre_root_entries is not None:
        for entry_uri, st in pre_root_entries:
            rel_full = entry_uri.rel_path
            if not rel_full.startswith(prefix):
                continue
            rel_posix = rel_full[prefix_len:]
            if not rel_posix or compiled_excludes.matches(rel_posix):
                continue
            if not st.exists:
                continue
            if st.is_dir:
                if compiled_excludes.matches(f"{rel_posix}/"):
                    continue
                stack.append(entry_uri)
                continue
            collected.append((rel_posix, entry_uri, st))
    else:
        stack.append(src_root)
    while stack:
        cur_dir = stack.pop()
        for entry_uri in ctx.vfs.iter_entries(cur_dir, recursive=False):
            rel_full = entry_uri.rel_path
            if not rel_full.startswith(prefix):
                continue
            rel_posix = rel_full[prefix_len:]
            if not rel_posix or compiled_excludes.matches(rel_posix):
                continue
            st = ctx.vfs.stat(entry_uri)
            if not st.exists:
                continue
            if st.is_dir:
                if compiled_excludes.matches(f"{rel_posix}/"):
                    continue
                stack.append(entry_uri)
                continue
            collected.append((rel_posix, entry_uri, st))
    collected.sort(key=lambda item: item[0])
    return collected


def _walk_source_files_pruned(
    ctx: TaskContext,
    src_root: str,
    mod_id: str,
    ignore_patterns: Sequence[str],
) -> list[tuple[str, SemanticUri]]:
    """自頂向下掃描模組源碼樹並於遞迴前剪枝忽略目錄（如 __pycache__/.git/.changes/node_modules）。"""
    return [
        (rel_posix, entry_uri)
        for rel_posix, entry_uri, _ in _walk_source_files_pruned_with_stat(
            ctx, src_root, mod_id, ignore_patterns
        )
    ]


def _validate_dep_id(raw_key: object, label: str, findings: list[CheckFinding]) -> Optional[str]:
    if type(raw_key) is not str or not raw_key.strip():
        findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"{label} key must be a non-empty string.", 0))
        return None
    try:
        mid = ModuleId(raw_key)
    except ValueError as exc:
        findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"Invalid {label} module ID {raw_key!r}: {exc}", 0))
        return None
    if mid.value in RESERVED_NON_MODULE_IDS:
        findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"{label} cannot use reserved ID {mid.value!r}.", 0))
        return None
    return mid.value


def _validate_manifest_v2(
    ctx: TaskContext,
    mod_id: str,
    src_root: str,
    *,
    shared_envs_cache: Optional[list[Optional[tuple[Mapping[str, JsonValue], ...]]]] = None,
    pre_mf_st: Optional[VfsStat] = None,
    root_stat_by_name: Optional[Mapping[str, VfsStat]] = None,
    phys_root_key: str = "",
    now_ns: int = 0,
    warm_cache: Optional[DevCheckWarmCache] = None,
) -> tuple[Optional[_ParsedManifestInfo], list[CheckFinding]]:
    """以純 SDK 原語驗證 manifest.json v2 12 鍵閉集與所有欄位合法性。"""
    findings: list[CheckFinding] = []
    manifest_uri = f"{src_root}/manifest.json"
    mf_st = pre_mf_st if pre_mf_st is not None else ctx.vfs.stat(manifest_uri)
    if not mf_st.exists or mf_st.is_dir:
        findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", "Missing manifest.json file.", 0))
        return (None, findings)

    mf_stat_ok = warm_cache is not None and _mem_stat_eligible(phys_root_key, mf_st, now_ns)
    if mf_stat_ok and warm_cache is not None:
        mf_memo = warm_cache.manifest_memo.get((phys_root_key, mod_id))
        if mf_memo is not None and _stat_sig_matches(mf_memo[0], mf_memo[1], mf_memo[2], mf_st):
            c_entry, c_deps, c_tier0, c_pip_keys, c_vg, c_ob = mf_memo[3:]
            entry_exists = False
            if "/" not in c_entry and root_stat_by_name is not None and c_entry in root_stat_by_name:
                cached_est = root_stat_by_name[c_entry]
                entry_exists = cached_est.exists and not cached_est.is_dir
            else:
                try:
                    entry_st = ctx.vfs.stat(f"{src_root}/{c_entry}")
                    entry_exists = entry_st.exists and not entry_st.is_dir
                except (ValueError, YscbError) as exc:
                    findings.append(
                        CheckFinding(
                            "MANIFEST_INVALID",
                            "MANIFEST",
                            f"manifest.json 'entry' path is invalid ({c_entry!r}): {exc}",
                            0,
                        )
                    )
                    return (None, findings)
            if not entry_exists:
                findings.append(
                    CheckFinding(
                        "MANIFEST_INVALID",
                        "MANIFEST",
                        f"manifest.json 'entry' target does not exist: {c_entry!r}.",
                        0,
                    )
                )
                return (None, findings)
            extra_sp_hit = (
                _discover_tier1_site_packages(
                    ctx,
                    mod_id,
                    c_vg,
                    shared_envs_cache=shared_envs_cache,
                )
                if c_pip_keys
                else ()
            )
            return (
                _ParsedManifestInfo(
                    declared_dep_pkgs=c_deps,
                    is_tier0=c_tier0,
                    declared_pip_pkgs=_resolve_declared_pip_pkgs(set(c_pip_keys), extra_site_packages=extra_sp_hit),
                    onboarding=c_ob,
                ),
                findings,
            )

    try:
        raw_obj = json.loads(ctx.vfs.read_text(manifest_uri))
    except (ValueError, YscbError) as exc:
        findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"Invalid manifest.json UTF-8 JSON: {exc}", 0))
        return (None, findings)
    if not isinstance(raw_obj, dict):
        findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", "manifest.json root must be a JSON object.", 0))
        return (None, findings)

    unknown_keys = sorted(k for k in raw_obj if k not in MANIFEST_ALLOWED_KEYS)
    if unknown_keys:
        findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"Unknown manifest.json keys: {', '.join(unknown_keys)}.", 0))
    raw_sv = raw_obj.get("schema_version", 2)
    if type(raw_sv) is not int or raw_sv != 2:
        findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", "manifest.json 'schema_version' must be integer 2.", 0))

    raw_id = raw_obj.get("id")
    if type(raw_id) is not str or not raw_id.strip():
        findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", "manifest.json 'id' must be a non-empty string.", 0))
    else:
        try:
            parsed_id = ModuleId(raw_id)
            if parsed_id.value in RESERVED_NON_MODULE_IDS:
                findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"manifest.json 'id' uses reserved identifier {parsed_id.value!r}.", 0))
            elif parsed_id.value != mod_id:
                findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"manifest.json 'id' ({parsed_id.value!r}) must match directory name {mod_id!r}.", 0))
        except ValueError as exc:
            findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"Invalid manifest.json 'id': {exc}", 0))

    raw_ver = raw_obj.get("version")
    if type(raw_ver) is not str or not raw_ver.strip():
        findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", "manifest.json 'version' must be a non-empty SemVer4 string.", 0))
    else:
        try:
            SemVer4.parse(raw_ver)
        except ValueError as exc:
            findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"Invalid manifest.json 'version' {raw_ver!r}: {exc}", 0))

    raw_desc = raw_obj.get("description")
    if type(raw_desc) is not str or not raw_desc.strip() or has_control_chars(raw_desc):
        findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", "manifest.json 'description' must be a non-empty clean string.", 0))

    raw_entry = raw_obj.get("entry", "module_entry.py")
    if type(raw_entry) is not str or not raw_entry.strip() or "\\" in raw_entry or raw_entry.startswith("/") or raw_entry.endswith("/") or has_control_chars(raw_entry):
        findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"manifest.json 'entry' must be a normalized POSIX relative path, got {raw_entry!r}.", 0))
    else:
        segs = raw_entry.split("/")
        if any(not s or s in {".", ".."} for s in segs):
            findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"manifest.json 'entry' contains illegal path segment: {raw_entry!r}.", 0))
        else:
            if "/" not in raw_entry and root_stat_by_name is not None and raw_entry in root_stat_by_name:
                cached_ent_st = root_stat_by_name[raw_entry]
                entry_exists = cached_ent_st.exists and not cached_ent_st.is_dir
            else:
                entry_uri = f"{src_root}/{raw_entry}"
                try:
                    entry_st = ctx.vfs.stat(entry_uri)
                    entry_exists = entry_st.exists and not entry_st.is_dir
                except (ValueError, YscbError) as exc:
                    findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"manifest.json 'entry' path is invalid ({raw_entry!r}): {exc}", 0))
                    entry_exists = True
            if not entry_exists:
                findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"manifest.json 'entry' target does not exist: {raw_entry!r}.", 0))

    declared_dep_pkgs: set[str] = set()
    raw_deps = raw_obj.get("dependencies", {})
    if not isinstance(raw_deps, dict):
        findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", "manifest.json 'dependencies' must be an object.", 0))
    else:
        for dk, dv in raw_deps.items():
            valid_k = _validate_dep_id(dk, "dependencies", findings)
            if valid_k is not None:
                declared_dep_pkgs.add(valid_k.replace("-", "_"))
            if type(dv) is not str:
                findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"dependencies[{dk!r}] constraint must be a string.", 0))
            else:
                try:
                    VersionConstraint.parse(dv)
                except ValueError as exc:
                    findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"Invalid dependencies[{dk!r}] constraint {dv!r}: {exc}", 0))

    raw_opt = raw_obj.get("optional", {})
    if not isinstance(raw_opt, dict):
        findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", "manifest.json 'optional' must be an object.", 0))
    else:
        for ok_key, ok_val in raw_opt.items():
            valid_ok = _validate_dep_id(ok_key, "optional", findings)
            if valid_ok is not None:
                declared_dep_pkgs.add(valid_ok.replace("-", "_"))
            if isinstance(ok_val, dict):
                bad_ok_keys = sorted(k for k in ok_val if k not in OPTIONAL_ALLOWED_KEYS)
                if bad_ok_keys or type(ok_val.get("version")) is not str:
                    findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"Invalid optional[{ok_key!r}] object structure.", 0))
                else:
                    try:
                        VersionConstraint.parse(ok_val["version"])
                    except ValueError as exc:
                        findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"Invalid optional[{ok_key!r}].version: {exc}", 0))
                    if "hint" in ok_val and (type(ok_val["hint"]) is not str or has_control_chars(ok_val["hint"])):
                        findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"Invalid optional[{ok_key!r}].hint.", 0))
            else:
                findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"optional[{ok_key!r}] must be an object with 'version' and optional 'hint'.", 0))

    is_tier0 = True
    seen_pip_keys: set[str] = set()
    raw_pip = raw_obj.get("pip_dependencies", {})
    if not isinstance(raw_pip, dict):
        findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", "manifest.json 'pip_dependencies' must be an object.", 0))
    else:
        is_tier0 = len(raw_pip) == 0
        for pk, pv in raw_pip.items():
            canon_pk = normalize_pip_key(pk)
            if canon_pk is None:
                findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"Invalid PEP 503/508 package key in pip_dependencies: {pk!r}.", 0))
            elif canon_pk in seen_pip_keys:
                findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"Duplicate normalized pip_dependencies key: {pk!r}.", 0))
            else:
                seen_pip_keys.add(canon_pk)
            if not is_valid_pip_spec(pv):
                findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"Invalid PEP 440 specifier in pip_dependencies[{pk!r}]: {pv!r}.", 0))

    raw_vg = raw_obj.get("venv_group")
    if raw_vg is not None:
        if (
            type(raw_vg) is not str
            or has_control_chars(raw_vg)
            or VENV_GROUP_RE.fullmatch(raw_vg.strip()) is None
            or raw_vg.strip().lower().startswith("mod_")
        ):
            findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"Invalid manifest.json 'venv_group': {raw_vg!r}.", 0))
    if "eager_warmup" in raw_obj and type(raw_obj["eager_warmup"]) is not bool:
        findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", "manifest.json 'eager_warmup' must be a boolean.", 0))
    onboarding_cmds: tuple[str, ...] = ()
    if "onboarding" in raw_obj:
        raw_ob = raw_obj["onboarding"]
        if not isinstance(raw_ob, list) or any(type(item) is not str or not item.strip() or has_control_chars(item) for item in raw_ob):
            findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", "manifest.json 'onboarding' must be a list of non-empty strings.", 0))
        else:
            onboarding_cmds = tuple(item.strip() for item in raw_ob)
    if "release" in raw_obj and raw_obj["release"] is not None:
        raw_rel = raw_obj["release"]
        if not isinstance(raw_rel, dict) or any(k not in _RELEASE_ALLOWED_KEYS for k in raw_rel):
            findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", "manifest.json 'release' must be an object with allowed fields.", 0))
        else:
            has_type = "type" in raw_rel
            has_rel_type = "release_type" in raw_rel
            if has_type and has_rel_type:
                findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", "manifest.json 'release' must not specify both 'type' and 'release_type'.", 0))
            raw_t = raw_rel["type"] if has_type else raw_rel.get("release_type", "patch")
            if type(raw_t) is not str or not raw_t.strip() or has_control_chars(raw_t):
                findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", "Invalid manifest.json 'release' type.", 0))
            raw_u = raw_rel.get("urgency", "recommended")
            if type(raw_u) is not str or raw_u.strip().lower() not in _RELEASE_VALID_URGENCIES:
                findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", f"Unsupported manifest.json 'release.urgency': {raw_u!r}.", 0))
            raw_sum = raw_rel.get("summary", "")
            if type(raw_sum) is not str or has_control_chars(raw_sum):
                findings.append(CheckFinding("MANIFEST_INVALID", "MANIFEST", "Invalid manifest.json 'release.summary'.", 0))

    if findings:
        if warm_cache is not None and phys_root_key:
            warm_cache.manifest_memo.pop((phys_root_key, mod_id), None)
        return (None, findings)
    dep_pkgs_frozen = frozenset(declared_dep_pkgs)
    pip_keys_frozen = frozenset(seen_pip_keys)
    vg_clean = raw_vg if isinstance(raw_vg, str) else None
    if mf_stat_ok and warm_cache is not None and mf_st.mtime_ns is not None and isinstance(raw_entry, str):
        mf_key = (phys_root_key, mod_id)
        mf_ino = _resolve_memo_ino(mf_st, _join_phys_rel(phys_root_key, "manifest.json"))
        if mf_ino != 0:
            if len(warm_cache.manifest_memo) >= _WARM_MANIFEST_MAX_ENTRIES and mf_key not in warm_cache.manifest_memo:
                warm_cache.manifest_memo.clear()
            warm_cache.manifest_memo[mf_key] = (
                mf_st.mtime_ns,
                mf_st.size_bytes,
                mf_ino,
                raw_entry,
                dep_pkgs_frozen,
                is_tier0,
                pip_keys_frozen,
                vg_clean,
                onboarding_cmds,
            )
        else:
            warm_cache.manifest_memo.pop(mf_key, None)
    extra_sp = (
        _discover_tier1_site_packages(
            ctx,
            mod_id,
            vg_clean,
            shared_envs_cache=shared_envs_cache,
        )
        if seen_pip_keys
        else ()
    )
    return (
        _ParsedManifestInfo(
            declared_dep_pkgs=dep_pkgs_frozen,
            is_tier0=is_tier0,
            declared_pip_pkgs=_resolve_declared_pip_pkgs(seen_pip_keys, extra_site_packages=extra_sp),
            onboarding=onboarding_cmds,
        ),
        findings,
    )


def _validate_onboarding_commands(
    mod_id: str,
    onboarding: tuple[str, ...],
    tasks_index: Mapping[str, JsonValue],
) -> tuple[CheckFinding, ...]:
    """入模組ID、onboarding清單與編譯後tasks_index->核驗指向本模組之CLI指令皆真實存在->回CheckFinding元組"""
    if not onboarding:
        return ()
    raw_aliases = tasks_index.get("module_aliases")
    mod_aliases = (
        tuple(str(a) for a in raw_aliases if type(a) is str and a)
        if isinstance(raw_aliases, (list, tuple))
        else ()
    )
    mod_prefixes: frozenset[str] = frozenset({mod_id, *mod_aliases})
    valid_paths: set[tuple[str, ...]] = set()
    raw_tasks = tasks_index.get("tasks")
    if isinstance(raw_tasks, (list, tuple)):
        for t_obj in raw_tasks:
            if not isinstance(t_obj, Mapping):
                continue
            raw_cp = t_obj.get("command_path")
            if not isinstance(raw_cp, (list, tuple)) or not raw_cp:
                continue
            cp = tuple(str(seg) for seg in raw_cp if type(seg) is str and seg)
            if not cp:
                continue
            valid_paths.add(cp)
            raw_t_al = t_obj.get("aliases")
            if isinstance(raw_t_al, (list, tuple)):
                for al in raw_t_al:
                    if type(al) is str and al:
                        valid_paths.add((*cp[:-1], al))

    findings: list[CheckFinding] = []
    for raw_cmd in onboarding:
        tokens = raw_cmd.split()
        if not tokens:
            continue
        if len(tokens) >= 2 and tokens[0] in ("python", "python3") and tokens[1].endswith("yscb.py"):
            tokens = tokens[2:]
        elif tokens[0] == "yscb":
            tokens = tokens[1:]
        else:
            continue
        if not tokens or tokens[0] not in mod_prefixes:
            continue
        rem = tokens[1:]
        cmd_toks: list[str] = []
        for tok in rem:
            if tok.startswith("-") or tok.startswith("<") or tok.startswith("["):
                break
            cmd_toks.append(tok)
        matched = any(
            len(cmd_toks) >= len(vp) and tuple(cmd_toks[: len(vp)]) == vp
            for vp in valid_paths
        )
        if not matched:
            findings.append(
                CheckFinding(
                    "INVALID_ONBOARDING_COMMAND",
                    "CONTRACT",
                    f"manifest.json onboarding command {raw_cmd!r} does not match any CLI command in module '{mod_id}'.",
                    0,
                )
            )
    return tuple(findings)


def _collect_root_entries(
    ctx: TaskContext,
    src_root: str,
    *,
    phys_root_path: Optional[str] = None,
) -> tuple[tuple[SemanticUri, VfsStat], ...]:
    raw_root = phys_root_path if phys_root_path is not None else try_resolve_physical_dir(ctx, src_root)
    if raw_root:
        scheme, base_rel = _split_uri_scheme_rel(src_root)
        base_prefix = f"{base_rel}/" if base_rel else ""
        fast_out: list[tuple[str, SemanticUri, VfsStat]] = []
        try:
            with os.scandir(raw_root) as it:
                for ent in it:
                    ename = ent.name
                    if is_atomic_staging_name(ename) or not is_valid_vfs_segment(ename):
                        continue
                    try:
                        st = ent.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if ent.is_symlink() or is_stat_symlink_or_reparse(st):
                        continue
                    is_dir = stat.S_ISDIR(st.st_mode)
                    if not is_dir and not stat.S_ISREG(st.st_mode):
                        continue
                    vfs_st = VfsStat(
                        exists=True,
                        is_dir=is_dir,
                        is_readonly=False,
                        size_bytes=0 if is_dir else int(st.st_size),
                        mtime_ns=int(st.st_mtime_ns),
                        ino=int(st.st_ino),
                    )
                    fast_out.append((ename, SemanticUri(scheme, f"{base_prefix}{ename}"), vfs_st))
            fast_out.sort(key=lambda item: item[0])
            return tuple((u, s) for _, u, s in fast_out)
        except OSError:
            pass
    out: list[tuple[SemanticUri, VfsStat]] = []
    for entry_uri in ctx.vfs.iter_entries(src_root, recursive=False):
        st = ctx.vfs.stat(entry_uri)
        if st.exists:
            out.append((entry_uri, st))
    return tuple(out)


def _top_names_from_root_entries(root_entries: Sequence[tuple[SemanticUri, VfsStat]]) -> frozenset[str]:
    names: set[str] = set()
    for entry_uri, st in root_entries:
        if not st.exists:
            continue
        item_name = entry_uri.name
        if not item_name or item_name.startswith(".") or item_name == "__pycache__":
            continue
        if st.is_dir:
            names.add(item_name)
        elif item_name.endswith(".py"):
            names.add(item_name[:-3])
    return frozenset(names)


def _is_overridden(policy: _ValidatedCheckPolicy, mod_id: str, rule_id: str, file_path: str) -> bool:
    patterns = policy.overrides.get(mod_id, {}).get(rule_id, ())
    if not patterns:
        return False
    if not file_path:
        return any(pat in {"*", "**"} for pat in patterns)
    return any(match_posix_glob(file_path, pat) for pat in patterns)


def _emit_finding(
    finding: CheckFinding,
    *,
    mod_id: str,
    file_path: str,
    policy: _ValidatedCheckPolicy,
    issues: list[CheckIssue],
) -> None:
    default_sev = (
        finding.severity
        if finding.severity in (CheckSeverity.FAIL.value, CheckSeverity.WARN.value, CheckSeverity.OFF.value)
        else CheckSeverity.FAIL.value
    )
    sev = policy.severities.get(finding.rule_id, default_sev)
    if sev == CheckSeverity.OFF.value:
        return
    if _is_overridden(policy, mod_id, finding.rule_id, file_path):
        return
    issues.append(
        CheckIssue(
            rule_id=finding.rule_id,
            category=finding.category,
            severity=sev,
            message=finding.message,
            file_path=file_path,
            line=finding.line,
        )
    )


_LEFTOVER_TEMP_SUFFIXES: Final[tuple[str, ...]] = (".tmp", ".bak", ".orig", "~")
_CONFIGURABLE_ALLOWED_SUFFIXES: Final[tuple[str, ...]] = (".json", ".json.tmpl")
_DOCS_POLLUTION_NEEDLES: Final[tuple[str, ...]] = (
    "project://source/",
    "yscb://source/",
    "core_v2/yscb/source/",
    "ys_codebase/source/",
    "_meta/sub_module_design/",
)
_DOWNSTREAM_DOC_PATHS: Final[frozenset[str]] = frozenset(
    {"README.md", "assets/usage_guide.md", "assets/config_guide.md"}
)
_INTERNAL_DOC_TAG_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:FR|EC|NFR|DR|REV|DN)-\d+\b|\[DN-[A-Z0-9-]+\]"
)
_NON_CODE_TOP_DIRS: Final[frozenset[str]] = frozenset(
    {"assets", "configurable", "contributes", "docs", "locales", "scripts", "tests"}
)


def _is_scattered_config_file(parts: tuple[str, ...]) -> bool:
    return len(parts) == 1 and parts[0].startswith("config.") and parts[0].endswith(_CONFIGURABLE_ALLOWED_SUFFIXES)


def _is_valid_configurable_name(parts: tuple[str, ...]) -> bool:
    if len(parts) != 2 or parts[0] != "configurable":
        return False
    fname = parts[1]
    return fname == "_format.json" or (fname.startswith("config.") and fname.endswith(_CONFIGURABLE_ALLOWED_SUFFIXES))


def _check_configurable_file(
    ctx: TaskContext,
    entry_uri: SemanticUri | str,
    parts: tuple[str, ...],
    rel_posix: str,
    *,
    preloaded_bytes: Optional[bytes] = None,
) -> list[CheckFinding]:
    if not _is_valid_configurable_name(parts):
        return [
            CheckFinding(
                "INVALID_CONFIGURABLE_FILE",
                "STRUCTURE",
                f"Non-standard file '{rel_posix}' under configurable/; expected 'config.*.json', 'config.*.json.tmpl', or '_format.json'.",
                0,
            )
        ]
    try:
        raw_text = preloaded_bytes.decode("utf-8") if preloaded_bytes is not None else ctx.vfs.read_text(entry_uri)
        json.loads(raw_text)
    except (UnicodeDecodeError, ValueError, YscbError) as exc:
        return [
            CheckFinding(
                "INVALID_CONFIGURABLE_FILE",
                "STRUCTURE",
                f"Invalid UTF-8 JSON in '{rel_posix}': {exc}",
                0,
            )
        ]
    return []


def _check_docs_pollution(
    ctx: TaskContext,
    entry_uri: SemanticUri | str,
    rel_posix: str,
    *,
    preloaded_text: Optional[str] = None,
    preloaded_bytes: Optional[bytes] = None,
) -> list[CheckFinding]:
    if preloaded_text is not None:
        raw_text = preloaded_text
    elif preloaded_bytes is not None:
        try:
            raw_text = preloaded_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            return [
                CheckFinding(
                    "DOCS_PATH_POLLUTION",
                    "STRUCTURE",
                    f"Unreadable or non-UTF-8 Markdown doc '{rel_posix}': {exc}",
                    0,
                )
            ]
    else:
        try:
            raw_text = ctx.vfs.read_text(entry_uri)
        except (UnicodeDecodeError, ValueError, YscbError) as exc:
            return [
                CheckFinding(
                    "DOCS_PATH_POLLUTION",
                    "STRUCTURE",
                    f"Unreadable or non-UTF-8 Markdown doc '{rel_posix}': {exc}",
                    0,
                )
            ]
    check_paths = any(needle in raw_text for needle in _DOCS_POLLUTION_NEEDLES)
    check_tags = rel_posix in _DOWNSTREAM_DOC_PATHS and (_INTERNAL_DOC_TAG_RE.search(raw_text) is not None)
    if not check_paths and not check_tags:
        return []
    findings: list[CheckFinding] = []
    for lineno, line in enumerate(raw_text.splitlines(), start=1):
        if check_paths:
            for needle in _DOCS_POLLUTION_NEEDLES:
                if needle in line:
                    findings.append(
                        CheckFinding(
                            "DOCS_PATH_POLLUTION",
                            "STRUCTURE",
                            f"Hardcoded '{needle}' path is forbidden in module docs; use 'module://<mod>/' URI instead.",
                            lineno,
                        )
                    )
        if check_tags:
            for match in _INTERNAL_DOC_TAG_RE.finditer(line):
                tag = match.group(0)
                findings.append(
                    CheckFinding(
                        "DOCS_INTERNAL_TAG_POLLUTION",
                        "STRUCTURE",
                        f"Internal process/design tag '{tag}' is forbidden in downstream module doc '{rel_posix}'.",
                        lineno,
                    )
                )
    return findings


def _unwrap_points_schema(raw_obj: object) -> Optional[Mapping[str, object]]:
    if not isinstance(raw_obj, Mapping):
        return None
    inner = raw_obj.get("points_schema")
    if isinstance(inner, Mapping):
        return inner
    return raw_obj


def _resolve_host_contributes_schema(
    ctx: TaskContext,
    target: str,
    *,
    static_only: bool,
    sibling_modules: frozenset[str],
    schema_cache: dict[str, Optional[Mapping[str, object]]],
    schema_sig_cache: Optional[dict[str, str]] = None,
    warm_cache: Optional[DevCheckWarmCache] = None,
    now_ns: int = 0,
) -> Optional[Mapping[str, object]]:
    if target in schema_cache:
        return schema_cache[target]
    schema_uri = f"module://{target}/contributes/_schema.json"
    resolved: Optional[Mapping[str, object]] = None
    try:
        sc_st = ctx.vfs.stat(schema_uri)
        if sc_st.exists and not sc_st.is_dir:
            sc_stat_ok = warm_cache is not None and _mem_stat_eligible(target, sc_st, now_ns)
            if sc_stat_ok and warm_cache is not None:
                sc_memo = warm_cache.schema_memo.get(target)
                if sc_memo is not None and _stat_sig_matches(sc_memo[0], sc_memo[1], sc_memo[2], sc_st):
                    schema_cache[target] = sc_memo[3]
                    if schema_sig_cache is not None:
                        schema_sig_cache[target] = sc_memo[4]
                    return sc_memo[3]
            raw_doc = json.loads(ctx.vfs.read_text(schema_uri))
            resolved = _unwrap_points_schema(raw_doc)
            if sc_stat_ok and warm_cache is not None and sc_st.mtime_ns is not None:
                if sc_st.ino != 0:
                    sig_map = schema_sig_cache if schema_sig_cache is not None else {}
                    sc_sig = _schema_content_sig(resolved, target, sig_map)
                    if len(warm_cache.schema_memo) >= _WARM_SCHEMA_MAX_ENTRIES and target not in warm_cache.schema_memo:
                        warm_cache.schema_memo.clear()
                    warm_cache.schema_memo[target] = (sc_st.mtime_ns, sc_st.size_bytes, sc_st.ino, resolved, sc_sig)
                else:
                    warm_cache.schema_memo.pop(target, None)
        elif warm_cache is not None:
            warm_cache.schema_memo.pop(target, None)
    except (UnicodeDecodeError, ValueError, YscbError):
        resolved = None
    if resolved is None and not static_only and target in sibling_modules:
        sib_root = f"module.source://{target}"
        try:
            outcome = ctx.call(
                CORE_COMPILE_CONTRACTS_REF,
                CompileContractsRequest(module_id=target, source_uri=sib_root),
            )
            if outcome.ok and outcome.value is not None and outcome.value.contributes_schema is not None:
                resolved = _unwrap_points_schema(outcome.value.contributes_schema)
        except (ValueError, YscbError):
            resolved = None
    schema_cache[target] = resolved
    return resolved


def _json_type_matches(value: object, expected_type: str) -> bool:
    if expected_type == "object":
        return isinstance(value, dict)
    if expected_type == "array":
        return isinstance(value, list)
    if expected_type == "string":
        return type(value) is str
    if expected_type == "integer":
        return type(value) is int
    if expected_type == "number":
        return type(value) in (int, float)
    if expected_type == "boolean":
        return type(value) is bool
    if expected_type == "null":
        return value is None
    return True


def _validate_json_schema_value(
    value: object,
    schema: Mapping[str, object],
    defs: Mapping[str, object],
    path: str,
    errors: list[str],
    seen_refs: frozenset[str] = frozenset(),
) -> None:
    raw_ref = schema.get("$ref")
    if isinstance(raw_ref, str) and raw_ref.startswith("#/$defs/"):
        def_name = raw_ref[len("#/$defs/") :]
        if def_name in seen_refs:
            return
        target_def = defs.get(def_name)
        if isinstance(target_def, Mapping):
            _validate_json_schema_value(value, target_def, defs, path, errors, seen_refs | {def_name})
        return
    raw_any_of = schema.get("anyOf")
    if isinstance(raw_any_of, list) and raw_any_of:
        for branch in raw_any_of:
            if not isinstance(branch, Mapping):
                continue
            branch_errs: list[str] = []
            _validate_json_schema_value(value, branch, defs, path, branch_errs, seen_refs)
            if not branch_errs:
                return
        errors.append(f"{path}: value does not match any allowed schema variant.")
        return
    raw_type = schema.get("type")
    if isinstance(raw_type, str):
        if not _json_type_matches(value, raw_type):
            errors.append(f"{path}: expected JSON type '{raw_type}', got '{type(value).__name__}'.")
            return
    elif isinstance(raw_type, list):
        str_types = [t for t in raw_type if isinstance(t, str)]
        if str_types and not any(_json_type_matches(value, t) for t in str_types):
            errors.append(f"{path}: expected one of {str_types}, got '{type(value).__name__}'.")
            return
    raw_enum = schema.get("enum")
    if isinstance(raw_enum, list):
        if not any(type(value) is type(cand) and value == cand for cand in raw_enum):
            errors.append(f"{path}: value {value!r} is not in allowed enum {raw_enum!r}.")
            return
    if isinstance(value, dict):
        raw_req = schema.get("required")
        if isinstance(raw_req, list):
            for req_key in raw_req:
                if isinstance(req_key, str) and req_key not in value:
                    errors.append(f"{path}: missing required field '{req_key}'.")
        raw_props = schema.get("properties")
        props_map: Mapping[str, object] = raw_props if isinstance(raw_props, Mapping) else {}
        add_props = schema.get("additionalProperties", True)
        for key, item_val in value.items():
            if path == "$" and key == "$schema":
                if type(item_val) is not str:
                    errors.append("$.$schema: expected JSON type 'string'.")
                continue
            child_path = f"{path}.{key}"
            if key in props_map:
                prop_schema = props_map[key]
                if isinstance(prop_schema, Mapping):
                    _validate_json_schema_value(item_val, prop_schema, defs, child_path, errors, seen_refs)
            elif add_props is False:
                errors.append(f"{path}: unexpected additional property '{key}'.")
            elif isinstance(add_props, Mapping):
                _validate_json_schema_value(item_val, add_props, defs, child_path, errors, seen_refs)
    elif isinstance(value, list):
        raw_items = schema.get("items")
        if isinstance(raw_items, Mapping):
            for idx, elt in enumerate(value):
                _validate_json_schema_value(elt, raw_items, defs, f"{path}[{idx}]", errors, seen_refs)


def _check_contributes_file(
    ctx: TaskContext,
    entry_uri: SemanticUri | str,
    rel_posix: str,
    target: str,
    *,
    static_only: bool,
    sibling_modules: frozenset[str],
    schema_cache: dict[str, Optional[Mapping[str, object]]],
    preloaded_bytes: Optional[bytes] = None,
) -> list[CheckFinding]:
    try:
        raw_text = preloaded_bytes.decode("utf-8") if preloaded_bytes is not None else ctx.vfs.read_text(entry_uri)
        raw_obj = json.loads(raw_text)
    except (UnicodeDecodeError, ValueError, YscbError) as exc:
        return [
            CheckFinding(
                "CONTRIBUTES_JSON_INVALID",
                "CONTRACT",
                f"Invalid UTF-8 JSON in '{rel_posix}': {exc}",
                0,
            )
        ]
    if not isinstance(raw_obj, dict):
        return [
            CheckFinding(
                "CONTRIBUTES_JSON_INVALID",
                "CONTRACT",
                f"Contributes file '{rel_posix}' root must be a JSON object.",
                0,
            )
        ]
    schema = _resolve_host_contributes_schema(
        ctx,
        target,
        static_only=static_only,
        sibling_modules=sibling_modules,
        schema_cache=schema_cache,
    )
    if schema is None:
        return []
    raw_props = schema.get("properties")
    if not isinstance(raw_props, Mapping):
        return []
    defs_raw = schema.get("$defs")
    defs_map: Mapping[str, object] = defs_raw if isinstance(defs_raw, Mapping) else {}
    errors: list[str] = []
    for top_key in raw_obj:
        if top_key == "$schema":
            continue
        if top_key not in raw_props:
            errors.append(f"$.{top_key}: undeclared extension point for target module '{target}'.")
    eff_schema: dict[str, object] = dict(schema)
    if "additionalProperties" not in eff_schema:
        eff_schema["additionalProperties"] = False
    schema_errs: list[str] = []
    _validate_json_schema_value(raw_obj, eff_schema, defs_map, "$", schema_errs)
    for err in schema_errs:
        if err.startswith("$: unexpected additional property "):
            continue
        errors.append(err)
    return [
        CheckFinding("CONTRIBUTES_SCHEMA_VIOLATION", "CONTRACT", f"'{rel_posix}' {msg}", 0)
        for msg in errors
    ]


def _check_locale_file(
    ctx: TaskContext,
    entry_uri: SemanticUri | str,
    rel_posix: str,
    *,
    preloaded_bytes: Optional[bytes] = None,
) -> list[CheckFinding]:
    try:
        raw_text = preloaded_bytes.decode("utf-8") if preloaded_bytes is not None else ctx.vfs.read_text(entry_uri)
        raw_obj = json.loads(raw_text)
    except (UnicodeDecodeError, ValueError, YscbError) as exc:
        return [
            CheckFinding(
                "LOCALE_JSON_INVALID",
                "STRUCTURE",
                f"Invalid UTF-8 JSON in '{rel_posix}': {exc}",
                0,
            )
        ]
    if not isinstance(raw_obj, dict):
        return [
            CheckFinding(
                "LOCALE_JSON_INVALID",
                "STRUCTURE",
                f"Locale file '{rel_posix}' root must be a JSON object.",
                0,
            )
        ]
    return []


def _run_external_check_validators(
    ctx: TaskContext,
    mod_id: str,
    src_root: str,
    contributes_targets: frozenset[str],
    policy: _ValidatedCheckPolicy,
    issues: list[CheckIssue],
    *,
    preloaded_validators: Optional[tuple[CheckValidatorContribution, ...]] = None,
    precompiled_tasks_index: Optional[Mapping[str, JsonValue]] = None,
) -> None:
    if preloaded_validators is not None:
        validators = preloaded_validators
    else:
        try:
            agg = ctx.load_contributes()
            validators = (
                agg.decode_point("check_validators", tuple[CheckValidatorContribution, ...])
                if agg.has_point("check_validators")
                else ()
            )
        except YscbError as exc:
            _emit_finding(
                CheckFinding(
                    "EXTERNAL_VALIDATOR_ERROR",
                    "CONTRACT",
                    f"Failed to load check_validators contributes: {exc.detail.message}",
                    0,
                ),
                mod_id=mod_id,
                file_path="",
                policy=policy,
                issues=issues,
            )
            return
    sorted_targets = tuple(sorted(contributes_targets))
    for validator in validators:
        triggers = frozenset(t.strip() for t in validator.trigger_contributes_targets if t.strip())
        if triggers and not (triggers & contributes_targets):
            continue
        try:
            val_ref = TaskRef(validator.task_id, CheckValidatorInput, CheckValidatorOutput)
            val_req = CheckValidatorInput(
                module_id=mod_id,
                source_root_uri=src_root,
                contributes_targets=sorted_targets,
                tasks_index=precompiled_tasks_index,
            )
            val_outcome = ctx.call(val_ref, val_req)
        except (ValueError, YscbError) as exc:
            _emit_finding(
                CheckFinding(
                    "EXTERNAL_VALIDATOR_ERROR",
                    "CONTRACT",
                    f"External validator '{validator.task_id}' invocation failed: {exc}",
                    0,
                ),
                mod_id=mod_id,
                file_path="",
                policy=policy,
                issues=issues,
            )
            continue
        if not val_outcome.ok or val_outcome.value is None:
            err_msg = (
                val_outcome.error.message
                if val_outcome.error is not None
                else f"External validator '{validator.task_id}' returned failure."
            )
            _emit_finding(
                CheckFinding("EXTERNAL_VALIDATOR_ERROR", "CONTRACT", err_msg, 0),
                mod_id=mod_id,
                file_path="",
                policy=policy,
                issues=issues,
            )
            continue
        for ext_finding in val_outcome.value.findings:
            _emit_finding(
                ext_finding,
                mod_id=mod_id,
                file_path=ext_finding.file_path,
                policy=policy,
                issues=issues,
            )


def _load_validated_policy(ctx: TaskContext, check_config: Optional[CheckConfig]) -> _ValidatedCheckPolicy:
    effective_cfg = check_config if check_config is not None else ctx.load_config(DevConfig).check
    overrides, severities = validate_check_config(effective_cfg)
    return _ValidatedCheckPolicy(overrides=overrides, severities=severities)


_PY_AUDIT_CACHE_MAX_ENTRIES: Final[int] = 2048
_PY_STAT_MEMO_MAX_ENTRIES: Final[int] = 2048
_RACY_CLEAN_WINDOW_NS: Final[int] = 2_000_000_000
_PY_AUDIT_DISK_CACHE_URI: Final[str] = "cache://dev/py_audit_cache.json"
_PY_AUDIT_DISK_CACHE_VERSION: Final[int] = 1
_PY_AUDIT_ENGINE_URIS: Final[tuple[str, ...]] = (
    "module://dev/dev/ast_rules.py",
    "module://dev/dev/checker.py",
    "module://dev/dev/discovery.py",
)


def _compute_py_audit_engine_fp(ctx: TaskContext) -> Optional[str]:
    """雜湊 dev 靜態規則引擎源碼與 Python 次版本以作為磁碟快取版本戳；不支援時回傳 None。"""
    h = hashlib.blake2b(digest_size=16)
    h.update(f"py:{sys.version_info[0]}.{sys.version_info[1]}\n".encode("utf-8"))
    h.update(f"rules:{len(KNOWN_RULE_IDS)}\n".encode("utf-8"))
    for uri in _PY_AUDIT_ENGINE_URIS:
        try:
            raw = ctx.vfs.read_bytes(uri)
        except (OSError, YscbError):
            return None
        h.update(uri.encode("utf-8"))
        h.update(b"\x00")
        h.update(raw)
        h.update(b"\x00")
    return h.hexdigest()


def _py_audit_disk_key(
    cache_key: tuple[object, ...],
    pre_norm: Optional[Sequence[object]] = None,
) -> str:
    """將記憶體快取元組正規化為穩定短雜湊鍵。"""
    if pre_norm is not None:
        raw = json.dumps(pre_norm, separators=(",", ":"), ensure_ascii=False)
        return hashlib.blake2b(raw.encode("utf-8"), digest_size=16).hexdigest()
    norm: list[object] = []
    for item in cache_key:
        if isinstance(item, (frozenset, set)):
            norm.append(sorted(str(x) for x in item))
        else:
            norm.append(item)
    raw = json.dumps(norm, separators=(",", ":"), ensure_ascii=False)
    return hashlib.blake2b(raw.encode("utf-8"), digest_size=16).hexdigest()


class _LazyPyAuditDiskCache:
    """延遲載入 cache://dev/py_audit_cache.json，僅於記憶體快取首次未命中時讀檔並於 dirty 時寫回。"""

    __slots__ = ("_loaded", "engine_fp", "entries", "dirty")

    def __init__(self) -> None:
        self._loaded: bool = False
        self.engine_fp: Optional[str] = None
        self.entries: Optional[dict[str, tuple[CheckFinding, ...]]] = None
        self.dirty: bool = False

    def ensure_loaded(self, ctx: TaskContext) -> Optional[dict[str, tuple[CheckFinding, ...]]]:
        if not self._loaded:
            self._loaded = True
            self.engine_fp = _compute_py_audit_engine_fp(ctx)
            if self.engine_fp is not None:
                self.entries = _load_py_audit_disk_cache(ctx, self.engine_fp)
        return self.entries

    def flush(self, ctx: TaskContext) -> None:
        if self.dirty and self.entries is not None and self.engine_fp is not None:
            _save_py_audit_disk_cache(ctx, self.engine_fp, self.entries)
            self.dirty = False


def _load_py_audit_disk_cache(
    ctx: TaskContext,
    engine_fp: Optional[str],
) -> dict[str, tuple[CheckFinding, ...]]:
    """從 cache://dev/py_audit_cache.json 讀取同版本規則引擎之靜態檢查快取。"""
    if not engine_fp:
        return {}
    try:
        raw_txt = ctx.vfs.read_text(_PY_AUDIT_DISK_CACHE_URI)
    except (OSError, YscbError):
        return {}
    try:
        doc = json.loads(raw_txt)
    except ValueError:
        return {}
    if (
        not isinstance(doc, Mapping)
        or doc.get("schema_version") != _PY_AUDIT_DISK_CACHE_VERSION
        or doc.get("engine_fp") != engine_fp
    ):
        return {}
    raw_entries = doc.get("entries")
    if not isinstance(raw_entries, Mapping):
        return {}
    loaded: dict[str, tuple[CheckFinding, ...]] = {}
    for k, v in raw_entries.items():
        if not isinstance(k, str) or not isinstance(v, list):
            continue
        items: list[CheckFinding] = []
        valid = True
        for row in v:
            if (
                isinstance(row, list)
                and len(row) == 4
                and isinstance(row[0], str)
                and isinstance(row[1], str)
                and isinstance(row[2], str)
                and isinstance(row[3], int)
                and not isinstance(row[3], bool)
            ):
                items.append(CheckFinding(row[0], row[1], row[2], row[3]))
            else:
                valid = False
                break
        if valid:
            loaded[k] = tuple(items)
    return loaded


def _save_py_audit_disk_cache(
    ctx: TaskContext,
    engine_fp: Optional[str],
    entries: Mapping[str, tuple[CheckFinding, ...]],
) -> None:
    """將有界靜態檢查快取原子寫回 cache://dev/py_audit_cache.json（失敗靜默容忍）。"""
    if not engine_fp:
        return
    trimmed_keys = list(entries.keys())[-_PY_AUDIT_CACHE_MAX_ENTRIES:]
    payload = {
        "schema_version": _PY_AUDIT_DISK_CACHE_VERSION,
        "engine_fp": engine_fp,
        "entries": {
            k: [[f.rule_id, f.category, f.message, f.line] for f in entries[k]]
            for k in trimmed_keys
        },
    }
    try:
        ctx.vfs.write_text(
            _PY_AUDIT_DISK_CACHE_URI,
            json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
        )
    except (OSError, YscbError):
        pass


def _lookup_py_audit_cache(
    ctx: TaskContext,
    cache_key: tuple[object, ...],
    py_audit_cache: Optional[dict[tuple[object, ...], tuple[CheckFinding, ...]]],
    *,
    lazy_disk_cache: Optional[_LazyPyAuditDiskCache] = None,
    pre_norm: Optional[Sequence[object]] = None,
) -> tuple[Optional[tuple[CheckFinding, ...]], Optional[str]]:
    """依序查詢記憶體與磁碟 Python AST 稽核快取，命中磁碟時回填記憶體並回傳 (findings, disk_key)。"""
    cached = py_audit_cache.get(cache_key) if py_audit_cache is not None else None
    disk_key: Optional[str] = None
    if cached is None:
        eff_disk = lazy_disk_cache.ensure_loaded(ctx) if lazy_disk_cache is not None else None
        if eff_disk is not None:
            disk_key = _py_audit_disk_key(cache_key, pre_norm=pre_norm)
            cached = eff_disk.get(disk_key)
            if cached is not None and py_audit_cache is not None:
                if len(py_audit_cache) >= _PY_AUDIT_CACHE_MAX_ENTRIES:
                    py_audit_cache.clear()
                py_audit_cache[cache_key] = cached
    return (cached, disk_key)


def _store_py_audit_cache(
    ctx: TaskContext,
    cache_key: tuple[object, ...],
    disk_key: Optional[str],
    findings_tuple: tuple[CheckFinding, ...],
    py_audit_cache: Optional[dict[tuple[object, ...], tuple[CheckFinding, ...]]],
    *,
    lazy_disk_cache: Optional[_LazyPyAuditDiskCache] = None,
    pre_norm: Optional[Sequence[object]] = None,
) -> None:
    """寫回記憶體與磁碟 Python AST 稽核快取並在異動時標記 dirty。"""
    if py_audit_cache is not None:
        if len(py_audit_cache) >= _PY_AUDIT_CACHE_MAX_ENTRIES:
            py_audit_cache.clear()
        py_audit_cache[cache_key] = findings_tuple
    eff_disk = lazy_disk_cache.ensure_loaded(ctx) if lazy_disk_cache is not None else None
    if eff_disk is not None:
        eff_disk_key = disk_key if disk_key is not None else _py_audit_disk_key(cache_key, pre_norm=pre_norm)
        if eff_disk.get(eff_disk_key) != findings_tuple:
            eff_disk[eff_disk_key] = findings_tuple
            if lazy_disk_cache is not None:
                lazy_disk_cache.dirty = True


def _mem_stat_eligible(phys_root_key: str, entry_st: VfsStat, now_ns: int) -> bool:
    return (
        bool(phys_root_key)
        and entry_st.exists
        and not entry_st.is_dir
        and entry_st.mtime_ns is not None
        and entry_st.mtime_ns > 0
        and (now_ns - entry_st.mtime_ns) >= _RACY_CLEAN_WINDOW_NS
    )


def _store_mem_only_audit_cache(
    py_audit_cache: Optional[dict[tuple[object, ...], tuple[CheckFinding, ...]]],
    cache_key: tuple[object, ...],
    findings: tuple[CheckFinding, ...],
) -> None:
    if py_audit_cache is None:
        return
    if len(py_audit_cache) >= _PY_AUDIT_CACHE_MAX_ENTRIES and cache_key not in py_audit_cache:
        py_audit_cache.clear()
    py_audit_cache[cache_key] = findings


def _join_phys_rel(phys_root_key: str, rel_posix: str) -> str:
    if not phys_root_key or not rel_posix:
        return ""
    rel_os = rel_posix.replace("/", os.sep) if "/" in rel_posix else rel_posix
    return f"{phys_root_key}{os.sep}{rel_os}"


def _resolve_memo_ino(entry_st: VfsStat, phys_file_path: str) -> int:
    """回傳寫入快取之非零 inode；Win32 DirEntry.stat() 回傳 0 時僅於冷路徑補查一次 os.lstat。"""
    if entry_st.ino != 0:
        return entry_st.ino
    if not phys_file_path:
        return 0
    try:
        lst = os.lstat(phys_file_path)
    except OSError:
        return 0
    if is_stat_symlink_or_reparse(lst) or not stat.S_ISREG(lst.st_mode):
        return 0
    if int(lst.st_mtime_ns) != entry_st.mtime_ns or int(lst.st_size) != entry_st.size_bytes:
        return 0
    return int(lst.st_ino)


def _stat_sig_matches(
    memo_mtime_ns: int,
    memo_size: int,
    memo_ino: int,
    entry_st: VfsStat,
) -> bool:
    """比對快取 stat 指紋與最新 VfsStat；容納 Win32 DirEntry.stat() 回傳 st_ino == 0 且拒收零 inode 快取。"""
    if memo_mtime_ns != entry_st.mtime_ns or memo_size != entry_st.size_bytes:
        return False
    if memo_ino == 0:
        return False
    return entry_st.ino == 0 or memo_ino == entry_st.ino


def _store_stat_memo_entry(
    py_stat_memo: Optional[dict[tuple[str, str], tuple[int, int, int, str]]],
    memo_key: tuple[str, str],
    entry_st: VfsStat,
    content_sig: str,
    *,
    phys_file_path: str = "",
) -> None:
    if py_stat_memo is None or entry_st.mtime_ns is None or not content_sig:
        return
    resolved_ino = entry_st.ino
    if resolved_ino == 0:
        existing = py_stat_memo.get(memo_key)
        if (
            existing is not None
            and existing[0] == entry_st.mtime_ns
            and existing[1] == entry_st.size_bytes
            and existing[2] != 0
        ):
            resolved_ino = existing[2]
        else:
            eff_path = phys_file_path or (
                memo_key[1] if memo_key[0] == "__workspace_launcher__" else _join_phys_rel(memo_key[0], memo_key[1])
            )
            resolved_ino = _resolve_memo_ino(entry_st, eff_path)
    if resolved_ino == 0:
        py_stat_memo.pop(memo_key, None)
        return
    if len(py_stat_memo) >= _PY_STAT_MEMO_MAX_ENTRIES and memo_key not in py_stat_memo:
        py_stat_memo.clear()
    py_stat_memo[memo_key] = (entry_st.mtime_ns, entry_st.size_bytes, resolved_ino, content_sig)


def _schema_content_sig(
    schema: Optional[Mapping[str, object]],
    target: str,
    sig_cache: dict[str, str],
) -> str:
    if target in sig_cache:
        return sig_cache[target]
    if schema is None:
        sig_cache[target] = ""
        return ""
    raw = json.dumps(thaw_json_value(schema), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    sig = hashlib.blake2b(raw, digest_size=16).hexdigest()
    sig_cache[target] = sig
    return sig


@dataclass(slots=True)
class _ModuleAuditContext:
    """單一模組靜態與契約檢查過程之共享階段上下文。"""

    ctx: TaskContext
    mod_id: str
    src_root: str
    phys_root_key: str
    now_ns: int
    policy: _ValidatedCheckPolicy
    issues: list[CheckIssue]
    static_only: bool
    sibling_modules: frozenset[str]
    py_audit_cache: Optional[dict[tuple[object, ...], tuple[CheckFinding, ...]]]
    py_stat_memo: Optional[dict[tuple[str, str], tuple[int, int, int, str]]]
    eff_lazy_disk: Optional[_LazyPyAuditDiskCache]
    warm_cache: Optional[DevCheckWarmCache]
    has_audit_cache: bool
    schema_cache: dict[str, Optional[Mapping[str, object]]]
    schema_sig_cache: dict[str, str]
    own_top_names: frozenset[str] = frozenset()
    sibling_pkgs: frozenset[str] = frozenset()
    declared_dep_pkgs: frozenset[str] = frozenset()
    declared_pip_pkgs: frozenset[str] = frozenset()
    is_tier0: bool = True
    readme_preloaded: Optional[str] = None
    readme_content_sig: str = ""
    src_norm_tail: Optional[list[object]] = None
    contributes_targets: set[str] = field(default_factory=set)


def _emit_findings(
    state: _ModuleAuditContext,
    findings: Sequence[CheckFinding],
    file_path: str,
) -> None:
    for finding in findings:
        _emit_finding(
            finding,
            mod_id=state.mod_id,
            file_path=file_path,
            policy=state.policy,
            issues=state.issues,
        )


def _audit_cached_non_py_entry(
    state: _ModuleAuditContext,
    *,
    rel_posix: str,
    entry_uri: SemanticUri | str,
    entry_st: VfsStat,
    cache_key_prefix: tuple[object, ...],
    audit_fn: Callable[[Optional[bytes]], Optional[Sequence[CheckFinding]]],
    cache_key_suffix: Optional[object] = None,
    force_read_bytes: bool = False,
    skip_read: bool = False,
    preloaded_sig: str = "",
) -> str:
    """透過 stat_memo 與記憶體稽核快取統一處理非 .py 資產，並回傳內容指紋（命中時為空字串）。"""
    py_audit_cache = state.py_audit_cache
    py_stat_memo = state.py_stat_memo
    phys_root_key = state.phys_root_key
    stat_ok = _mem_stat_eligible(phys_root_key, entry_st, state.now_ns)

    if stat_ok and py_stat_memo is not None and py_audit_cache is not None:
        memo_entry = py_stat_memo.get((phys_root_key, rel_posix))
        if memo_entry is not None and _stat_sig_matches(memo_entry[0], memo_entry[1], memo_entry[2], entry_st):
            hit_key = (
                (*cache_key_prefix, memo_entry[3], cache_key_suffix)
                if cache_key_suffix is not None
                else (*cache_key_prefix, memo_entry[3])
            )
            cached = py_audit_cache.get(hit_key)
            if cached is not None:
                if cached:
                    _emit_findings(state, cached, rel_posix)
                return ""

    raw_bytes: Optional[bytes] = None
    if not skip_read and (force_read_bytes or py_audit_cache is not None):
        try:
            raw_bytes = state.ctx.vfs.read_bytes(entry_uri)
        except (ValueError, YscbError):
            raw_bytes = None

    audited = audit_fn(raw_bytes)
    if audited is None:
        return ""
    res_findings = tuple(audited)

    content_sig = preloaded_sig
    if py_audit_cache is not None:
        if not content_sig and raw_bytes is not None:
            content_sig = hashlib.blake2b(raw_bytes, digest_size=16).hexdigest()
        if content_sig:
            store_key = (
                (*cache_key_prefix, content_sig, cache_key_suffix)
                if cache_key_suffix is not None
                else (*cache_key_prefix, content_sig)
            )
            _store_mem_only_audit_cache(py_audit_cache, store_key, res_findings)
            if stat_ok:
                _store_stat_memo_entry(py_stat_memo, (phys_root_key, rel_posix), entry_st, content_sig)

    if res_findings:
        _emit_findings(state, res_findings, rel_posix)
    return content_sig


def _check_root_manifest_and_readme(
    state: _ModuleAuditContext,
    root_stat_by_name: Mapping[str, VfsStat],
    shared_envs_cache: Optional[list[Optional[tuple[Mapping[str, JsonValue], ...]]]],
) -> Optional[_ParsedManifestInfo]:
    """階段 1：校驗 manifest.json 與根目錄 README.md 存在性／非空規則。"""
    with prof_scope(state.ctx, "Dev/CheckManifest"):
        manifest_info, mf_findings = _validate_manifest_v2(
            state.ctx,
            state.mod_id,
            state.src_root,
            shared_envs_cache=shared_envs_cache,
            pre_mf_st=root_stat_by_name.get("manifest.json"),
            root_stat_by_name=root_stat_by_name,
            phys_root_key=state.phys_root_key,
            now_ns=state.now_ns,
            warm_cache=state.warm_cache,
        )
    if mf_findings:
        _emit_findings(state, mf_findings, "manifest.json")

    readme_uri = f"{state.src_root}/README.md"
    readme_st = root_stat_by_name["README.md"] if "README.md" in root_stat_by_name else state.ctx.vfs.stat(readme_uri)
    if not readme_st.exists or readme_st.is_dir:
        _emit_finding(
            CheckFinding(
                "MODULE_README_MISSING",
                "STRUCTURE",
                f"Module '{state.mod_id}' must provide a non-empty root 'README.md'.",
                0,
            ),
            mod_id=state.mod_id,
            file_path="README.md",
            policy=state.policy,
            issues=state.issues,
        )
        return manifest_info

    def _audit_readme_empty(raw_bytes: Optional[bytes]) -> Optional[Sequence[CheckFinding]]:
        if raw_bytes is None:
            return None
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            return None
        state.readme_preloaded = text
        if not text.strip():
            return (
                CheckFinding(
                    "MODULE_README_MISSING",
                    "STRUCTURE",
                    f"Module '{state.mod_id}' root 'README.md' must not be empty.",
                    0,
                ),
            )
        return ()

    state.readme_content_sig = _audit_cached_non_py_entry(
        state,
        rel_posix="README.md",
        entry_uri=readme_uri,
        entry_st=readme_st,
        cache_key_prefix=("readme_empty", state.mod_id),
        audit_fn=_audit_readme_empty,
        force_read_bytes=True,
    )
    return manifest_info


def _load_module_ignore_patterns(
    state: _ModuleAuditContext,
    root_stat_by_name: Mapping[str, VfsStat],
) -> list[str]:
    """載入內建與模組根目錄 .yscbignore 排除規則（含溫熱快取與非一般檔過濾）。"""
    ignore_patterns: list[str] = list(_BUILTIN_SCAN_EXCLUDES)
    ignore_uri = f"{state.src_root}/.yscbignore"
    ignore_st = root_stat_by_name.get(".yscbignore")
    phys_root_key = state.phys_root_key
    warm_cache = state.warm_cache
    if ignore_st is None:
        if phys_root_key:
            try:
                raw_ig_st: Optional[os.stat_result] = os.lstat(f"{phys_root_key}{os.sep}.yscbignore")
            except OSError:
                raw_ig_st = None
            if raw_ig_st is not None and (is_stat_symlink_or_reparse(raw_ig_st) or stat.S_ISREG(raw_ig_st.st_mode)):
                ignore_st = state.ctx.vfs.stat(ignore_uri)
        else:
            ignore_st = state.ctx.vfs.stat(ignore_uri)

    if ignore_st is None or not ignore_st.exists or ignore_st.is_dir:
        if warm_cache is not None and phys_root_key:
            warm_cache.ignore_memo.pop(phys_root_key, None)
        return ignore_patterns

    ig_stat_ok = warm_cache is not None and _mem_stat_eligible(phys_root_key, ignore_st, state.now_ns)
    if ig_stat_ok and warm_cache is not None:
        ig_memo = warm_cache.ignore_memo.get(phys_root_key)
        if ig_memo is not None and _stat_sig_matches(ig_memo[0], ig_memo[1], ig_memo[2], ignore_st):
            ignore_patterns.extend(ig_memo[3])
            return ignore_patterns

    parsed_ig = parse_ignore_patterns(state.ctx.vfs.read_text(ignore_uri))
    if ig_stat_ok and warm_cache is not None and ignore_st.mtime_ns is not None:
        ig_ino = _resolve_memo_ino(ignore_st, _join_phys_rel(phys_root_key, ".yscbignore"))
        if ig_ino != 0:
            if len(warm_cache.ignore_memo) >= _WARM_IGNORE_MAX_ENTRIES and phys_root_key not in warm_cache.ignore_memo:
                warm_cache.ignore_memo.clear()
            warm_cache.ignore_memo[phys_root_key] = (ignore_st.mtime_ns, ignore_st.size_bytes, ig_ino, parsed_ig)
        else:
            warm_cache.ignore_memo.pop(phys_root_key, None)
    ignore_patterns.extend(parsed_ig)
    return ignore_patterns


def _resolve_sibling_pkg_names(
    ctx: TaskContext,
    mod_id: str,
    sibling_modules: frozenset[str],
    own_root_entries: tuple[tuple[SemanticUri, VfsStat], ...],
    top_cache: dict[str, frozenset[str]],
    root_entries_cache: dict[str, tuple[tuple[SemanticUri, VfsStat], ...]],
    phys_root_cache: dict[str, str],
) -> tuple[frozenset[str], frozenset[str]]:
    """計算本模組頂層套件名與兄弟模組頂層套件名集合（供越界匯入稽核使用）。"""
    own_top_names = top_cache.get(mod_id)
    if own_top_names is None:
        own_top_names = _top_names_from_root_entries(own_root_entries)
        top_cache[mod_id] = own_top_names

    sibling_pkg_set: set[str] = set()
    for m in sibling_modules:
        if m == mod_id or m == "core":
            continue
        sibling_pkg_set.add(m.replace("-", "_"))
        sib_tops = top_cache.get(m)
        if sib_tops is None:
            sib_root_entries = root_entries_cache.get(m)
            if sib_root_entries is None:
                sib_root = f"module.source://{m}"
                sib_phys = phys_root_cache.get(m)
                if sib_phys is None:
                    sib_phys = try_resolve_physical_dir(ctx, sib_root) or ""
                    phys_root_cache[m] = sib_phys
                if sib_phys:
                    sib_root_entries = _collect_root_entries(ctx, sib_root, phys_root_path=sib_phys)
                else:
                    sib_st = ctx.vfs.stat(sib_root)
                    sib_root_entries = _collect_root_entries(ctx, sib_root) if (sib_st.exists and sib_st.is_dir) else ()
                root_entries_cache[m] = sib_root_entries
            sib_tops = _top_names_from_root_entries(sib_root_entries)
            top_cache[m] = sib_tops
        for top_nm in sib_tops:
            if top_nm not in _NON_CODE_TOP_DIRS:
                sibling_pkg_set.add(top_nm)
    return own_top_names, frozenset(sibling_pkg_set)


def _audit_non_py_entry(
    state: _ModuleAuditContext,
    rel_posix: str,
    parts: tuple[str, ...],
    entry_uri: SemanticUri,
    entry_st: VfsStat,
) -> bool:
    """階段 2：稽核單一非 .py 資產／結構違規檔案；已處理時回傳 True。"""
    if parts and parts[-1].endswith(_LEFTOVER_TEMP_SUFFIXES):
        _emit_finding(
            CheckFinding("LEFTOVER_TEMP_FILE", "STRUCTURE", f"Leftover temporary/backup file '{rel_posix}' must be removed.", 0),
            mod_id=state.mod_id,
            file_path=rel_posix,
            policy=state.policy,
            issues=state.issues,
        )
        return True
    if _is_scattered_config_file(parts):
        _emit_finding(
            CheckFinding(
                "SCATTERED_CONFIG_FILE",
                "STRUCTURE",
                f"Scattered config template '{rel_posix}' at module root must be placed under 'configurable/'.",
                0,
            ),
            mod_id=state.mod_id,
            file_path=rel_posix,
            policy=state.policy,
            issues=state.issues,
        )
        return True
    if parts and parts[0] == "configurable":
        if not _is_valid_configurable_name(parts):
            _emit_findings(state, _check_configurable_file(state.ctx, entry_uri, parts, rel_posix), rel_posix)
            return True
        _audit_cached_non_py_entry(
            state,
            rel_posix=rel_posix,
            entry_uri=entry_uri,
            entry_st=entry_st,
            cache_key_prefix=("cfg", rel_posix),
            audit_fn=lambda raw: _check_configurable_file(
                state.ctx, entry_uri, parts, rel_posix, preloaded_bytes=raw
            ),
        )
        return True
    if rel_posix == "README.md" or (bool(parts) and parts[0] in {"docs", "assets"} and rel_posix.endswith(".md")):
        if rel_posix == "README.md" and state.readme_preloaded is not None:
            pre_text = state.readme_preloaded
            _audit_cached_non_py_entry(
                state,
                rel_posix=rel_posix,
                entry_uri=entry_uri,
                entry_st=entry_st,
                cache_key_prefix=("doc", rel_posix),
                audit_fn=lambda _raw: _check_docs_pollution(state.ctx, entry_uri, rel_posix, preloaded_text=pre_text),
                skip_read=True,
                preloaded_sig=state.readme_content_sig,
            )
        else:
            _audit_cached_non_py_entry(
                state,
                rel_posix=rel_posix,
                entry_uri=entry_uri,
                entry_st=entry_st,
                cache_key_prefix=("doc", rel_posix),
                audit_fn=lambda raw: _check_docs_pollution(state.ctx, entry_uri, rel_posix, preloaded_bytes=raw),
            )
        return True
    if len(parts) == 2 and parts[0] == "scripts" and parts[1].startswith("hook.") and parts[1].endswith(".py"):
        _emit_finding(
            CheckFinding("LEGACY_HOOK_FILE", "STRUCTURE", f"Legacy 1.x hook script '{rel_posix}' is forbidden in Core 2.0.", 0),
            mod_id=state.mod_id,
            file_path=rel_posix,
            policy=state.policy,
            issues=state.issues,
        )
        return True
    if rel_posix in _STALE_CONTRACT_PATHS:
        _emit_finding(
            CheckFinding("STALE_CONTRACT_ARTIFACT", "STRUCTURE", f"Compiled contract artifact '{rel_posix}' must not live in source/.", 0),
            mod_id=state.mod_id,
            file_path=rel_posix,
            policy=state.policy,
            issues=state.issues,
        )
        return True
    if len(parts) == 2 and parts[0] == "contributes" and parts[1].endswith(".json"):
        target_stem = parts[1][:-5]
        state.contributes_targets.add(target_stem)
        schema_obj = _resolve_host_contributes_schema(
            state.ctx,
            target_stem,
            static_only=state.static_only,
            sibling_modules=state.sibling_modules,
            schema_cache=state.schema_cache,
            schema_sig_cache=state.schema_sig_cache,
            warm_cache=state.warm_cache,
            now_ns=state.now_ns,
        )
        schema_sig = _schema_content_sig(schema_obj, target_stem, state.schema_sig_cache)
        _audit_cached_non_py_entry(
            state,
            rel_posix=rel_posix,
            entry_uri=entry_uri,
            entry_st=entry_st,
            cache_key_prefix=("ctb", rel_posix, target_stem),
            cache_key_suffix=schema_sig,
            audit_fn=lambda raw: _check_contributes_file(
                state.ctx,
                entry_uri,
                rel_posix,
                target_stem,
                static_only=state.static_only,
                sibling_modules=state.sibling_modules,
                schema_cache=state.schema_cache,
                preloaded_bytes=raw,
            ),
        )
        return True
    if len(parts) == 2 and parts[0] == "locales" and parts[1].endswith(".json"):
        _audit_cached_non_py_entry(
            state,
            rel_posix=rel_posix,
            entry_uri=entry_uri,
            entry_st=entry_st,
            cache_key_prefix=("loc", rel_posix),
            audit_fn=lambda raw: _check_locale_file(state.ctx, entry_uri, rel_posix, preloaded_bytes=raw),
        )
        return True
    return False


def _get_src_norm_tail(state: _ModuleAuditContext) -> Optional[list[object]]:
    if not state.has_audit_cache:
        return None
    if state.src_norm_tail is None:
        state.src_norm_tail = [
            state.is_tier0,
            sorted(state.own_top_names),
            sorted(state.declared_dep_pkgs),
            sorted(state.sibling_pkgs),
            sorted(state.declared_pip_pkgs),
        ]
    return state.src_norm_tail


def _build_py_audit_cache_key(
    state: _ModuleAuditContext,
    rel_posix: str,
    is_test_dir: bool,
    is_test_unit: bool,
    sig: str,
) -> tuple[object, ...]:
    if is_test_dir:
        return ("test", rel_posix, is_test_unit, sig)
    return (
        "src",
        state.mod_id,
        rel_posix,
        sig,
        state.is_tier0,
        state.own_top_names,
        state.declared_dep_pkgs,
        state.sibling_pkgs,
        state.declared_pip_pkgs,
    )


def _audit_py_entry(
    state: _ModuleAuditContext,
    rel_posix: str,
    parts: tuple[str, ...],
    entry_uri: SemanticUri,
    entry_st: VfsStat,
) -> None:
    """階段 3：以兩層快取與語法／AST 規則稽核單一 .py 原始碼或測試檔案。"""
    is_test_dir = bool(parts) and parts[0] == "tests"
    is_test_unit = is_test_dir and parts[-1].startswith("test_")
    py_stat_memo = state.py_stat_memo
    py_audit_cache = state.py_audit_cache
    stat_eligible = py_stat_memo is not None and _mem_stat_eligible(state.phys_root_key, entry_st, state.now_ns)

    if stat_eligible and py_stat_memo is not None:
        memo_entry = py_stat_memo.get((state.phys_root_key, rel_posix))
        if memo_entry is not None and _stat_sig_matches(memo_entry[0], memo_entry[1], memo_entry[2], entry_st):
            memo_sig = memo_entry[3]
            memo_key = _build_py_audit_cache_key(state, rel_posix, is_test_dir, is_test_unit, memo_sig)
            cached_findings = py_audit_cache.get(memo_key) if py_audit_cache is not None else None
            if cached_findings is None:
                src_tail = _get_src_norm_tail(state) if not is_test_dir else None
                memo_norm: Optional[list[object]] = (
                    ["src", state.mod_id, rel_posix, memo_sig, *src_tail] if src_tail is not None else None
                )
                cached_findings, _ = _lookup_py_audit_cache(
                    state.ctx, memo_key, py_audit_cache, lazy_disk_cache=state.eff_lazy_disk, pre_norm=memo_norm
                )
            if cached_findings is not None:
                if cached_findings:
                    _emit_findings(state, cached_findings, rel_posix)
                return

    try:
        raw_bytes = state.ctx.vfs.read_bytes(entry_uri)
    except (ValueError, YscbError) as exc:
        _emit_finding(
            CheckFinding("SYNTAX_ERROR", "QUALITY", f"Unreadable or non-UTF-8 Python source file: {exc}", 0),
            mod_id=state.mod_id,
            file_path=rel_posix,
            policy=state.policy,
            issues=state.issues,
        )
        return

    cache_key: Optional[tuple[object, ...]] = None
    pre_norm: Optional[list[object]] = None
    disk_key: Optional[str] = None
    content_sig = ""
    if state.has_audit_cache:
        content_sig = hashlib.blake2b(raw_bytes, digest_size=16).hexdigest()
        cache_key = _build_py_audit_cache_key(state, rel_posix, is_test_dir, is_test_unit, content_sig)
        if not is_test_dir:
            src_tail = _get_src_norm_tail(state)
            if src_tail is not None:
                pre_norm = ["src", state.mod_id, rel_posix, content_sig, *src_tail]
        cached_findings, disk_key = _lookup_py_audit_cache(
            state.ctx, cache_key, py_audit_cache, lazy_disk_cache=state.eff_lazy_disk, pre_norm=pre_norm
        )
        if cached_findings is not None:
            if stat_eligible:
                _store_stat_memo_entry(py_stat_memo, (state.phys_root_key, rel_posix), entry_st, content_sig)
            if cached_findings:
                _emit_findings(state, cached_findings, rel_posix)
            return

    try:
        raw_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        _emit_finding(
            CheckFinding("SYNTAX_ERROR", "QUALITY", f"Unreadable or non-UTF-8 Python source file: {exc}", 0),
            mod_id=state.mod_id,
            file_path=rel_posix,
            policy=state.policy,
            issues=state.issues,
        )
        return

    file_findings = _run_py_ast_audit(state, rel_posix, raw_text, is_test_dir=is_test_dir, is_test_unit=is_test_unit)
    if cache_key is not None:
        _store_py_audit_cache(
            state.ctx,
            cache_key,
            disk_key,
            tuple(file_findings),
            py_audit_cache,
            lazy_disk_cache=state.eff_lazy_disk,
            pre_norm=pre_norm,
        )
        if stat_eligible:
            _store_stat_memo_entry(py_stat_memo, (state.phys_root_key, rel_posix), entry_st, content_sig)
    if file_findings:
        _emit_findings(state, file_findings, rel_posix)


def _run_py_ast_audit(
    state: _ModuleAuditContext,
    rel_posix: str,
    raw_text: str,
    *,
    is_test_dir: bool,
    is_test_unit: bool,
) -> list[CheckFinding]:
    """對已解碼之 Python 原始碼執行語法與 AST 合規規則檢查。"""
    file_findings: list[CheckFinding] = []
    if is_test_dir:
        need_ut = is_test_unit and ("unittest" in raw_text)
        need_fstr = may_contain_fstring_backslash(raw_text)
        if not need_ut and not need_fstr:
            file_findings.extend(check_file_syntax_only(raw_text, rel_posix))
            return file_findings
        tree, syn_findings = check_file_syntax(raw_text, rel_posix)
        file_findings.extend(syn_findings)
        if tree is not None:
            if need_fstr:
                file_findings.extend(check_py311_fstring_compat(raw_text, tree))
            if need_ut:
                file_findings.extend(audit_test_base_classes(tree))
        return file_findings

    tree, syn_findings = check_file_syntax(raw_text, rel_posix)
    file_findings.extend(syn_findings)
    if tree is not None:
        audit_ctx = SourceAuditContext(
            module_id=state.mod_id,
            rel_posix=rel_posix,
            declared_dep_pkgs=state.declared_dep_pkgs,
            is_tier0=state.is_tier0,
            own_top_names=state.own_top_names,
            sibling_pkg_names=state.sibling_pkgs,
            declared_pip_pkgs=state.declared_pip_pkgs,
        )
        file_findings.extend(audit_python_source(raw_text, tree, audit_ctx))
    return file_findings


def _check_contracts_and_validators(
    state: _ModuleAuditContext,
    manifest_info: Optional[_ParsedManifestInfo],
    preloaded_validators: Optional[tuple[CheckValidatorContribution, ...]],
) -> bool:
    """階段 4：執行 core.compile_contracts、onboarding 指令校驗與外部 check_validators。"""
    if state.static_only:
        return False

    contract_checked = False
    compiled_tasks_index: Optional[Mapping[str, JsonValue]] = None
    if manifest_info is not None:
        contract_checked = True
        with prof_scope(state.ctx, "Dev/CheckCompileContracts"):
            outcome = state.ctx.call(
                CORE_COMPILE_CONTRACTS_REF,
                CompileContractsRequest(module_id=state.mod_id, source_uri=state.src_root),
            )
        if not outcome.ok or outcome.value is None:
            err_msg = outcome.error.message if outcome.error is not None else "Contract compilation failed."
            _emit_finding(
                CheckFinding("CONTRACT_COMPILE_FAILED", "CONTRACT", err_msg, 0),
                mod_id=state.mod_id,
                file_path="manifest.json",
                policy=state.policy,
                issues=state.issues,
            )
        else:
            compiled_tasks_index = outcome.value.tasks_index
            ob_findings = _validate_onboarding_commands(state.mod_id, manifest_info.onboarding, compiled_tasks_index)
            if ob_findings:
                _emit_findings(state, ob_findings, "manifest.json")

    with prof_scope(state.ctx, "Dev/CheckExternalValidators"):
        _run_external_check_validators(
            state.ctx,
            state.mod_id,
            state.src_root,
            frozenset(state.contributes_targets),
            state.policy,
            state.issues,
            preloaded_validators=preloaded_validators,
            precompiled_tasks_index=compiled_tasks_index,
        )
    return contract_checked


def check_single_module(
    ctx: TaskContext,
    mod_id: str,
    *,
    static_only: bool = False,
    strict: bool = False,
    sibling_modules: frozenset[str] = frozenset(),
    check_config: Optional[CheckConfig] = None,
    validated_policy: Optional[_ValidatedCheckPolicy] = None,
    shared_top_names_cache: Optional[dict[str, frozenset[str]]] = None,
    shared_root_entries_cache: Optional[dict[str, tuple[tuple[SemanticUri, VfsStat], ...]]] = None,
    shared_schema_cache: Optional[dict[str, Optional[Mapping[str, object]]]] = None,
    shared_schema_sig_cache: Optional[dict[str, str]] = None,
    shared_envs_cache: Optional[list[Optional[tuple[Mapping[str, JsonValue], ...]]]] = None,
    shared_phys_root_cache: Optional[dict[str, str]] = None,
    py_audit_cache: Optional[dict[tuple[object, ...], tuple[CheckFinding, ...]]] = None,
    lazy_disk_cache: Optional[_LazyPyAuditDiskCache] = None,
    py_stat_memo: Optional[dict[tuple[str, str], tuple[int, int, int, str]]] = None,
    warm_cache: Optional[DevCheckWarmCache] = None,
    preloaded_validators: Optional[tuple[CheckValidatorContribution, ...]] = None,
) -> ModuleCheckReport:
    """針對單一源碼模組執行六大類別（MANIFEST/STRUCTURE/IMPORT/QUALITY/ISOLATION/CONTRACT）合規檢查（零對象特判）。"""
    if warm_cache is not None:
        warm_cache.bind_vfs(ctx.vfs, py_stat_memo)
    policy = validated_policy if validated_policy is not None else _load_validated_policy(ctx, check_config)
    src_root = f"module.source://{mod_id}"
    phys_root_cache = shared_phys_root_cache if shared_phys_root_cache is not None else {}
    cached_phys = phys_root_cache.get(mod_id)
    if cached_phys is None:
        cached_phys = try_resolve_physical_dir(ctx, src_root) or ""
        phys_root_cache[mod_id] = cached_phys
    phys_root_key = cached_phys
    if not phys_root_key:
        src_root_st = ctx.vfs.stat(src_root)
        if not src_root_st.exists or not src_root_st.is_dir:
            raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Module source directory not found: {src_root}")

    has_audit_cache = py_audit_cache is not None or lazy_disk_cache is not None
    now_ns = time.time_ns() if (phys_root_key and ((py_stat_memo is not None and has_audit_cache) or warm_cache is not None)) else 0

    top_cache = shared_top_names_cache if shared_top_names_cache is not None else {}
    root_entries_cache = shared_root_entries_cache if shared_root_entries_cache is not None else {}
    own_root_entries = root_entries_cache.get(mod_id)
    if own_root_entries is None:
        own_root_entries = _collect_root_entries(ctx, src_root, phys_root_path=phys_root_key or None)
        root_entries_cache[mod_id] = own_root_entries
    root_stat_by_name: dict[str, VfsStat] = {entry_uri.name: st for entry_uri, st in own_root_entries}

    issues: list[CheckIssue] = []
    schema_cache: dict[str, Optional[Mapping[str, object]]] = (
        shared_schema_cache if shared_schema_cache is not None else {}
    )
    schema_sig_cache: dict[str, str] = shared_schema_sig_cache if shared_schema_sig_cache is not None else {}
    own_lazy_disk: Optional[_LazyPyAuditDiskCache] = (
        _LazyPyAuditDiskCache() if (py_audit_cache is not None and lazy_disk_cache is None) else None
    )
    eff_lazy_disk = lazy_disk_cache if lazy_disk_cache is not None else own_lazy_disk

    state = _ModuleAuditContext(
        ctx=ctx,
        mod_id=mod_id,
        src_root=src_root,
        phys_root_key=phys_root_key,
        now_ns=now_ns,
        policy=policy,
        issues=issues,
        static_only=static_only,
        sibling_modules=sibling_modules,
        py_audit_cache=py_audit_cache,
        py_stat_memo=py_stat_memo,
        eff_lazy_disk=eff_lazy_disk,
        warm_cache=warm_cache,
        has_audit_cache=has_audit_cache,
        schema_cache=schema_cache,
        schema_sig_cache=schema_sig_cache,
    )
    manifest_info = _check_root_manifest_and_readme(state, root_stat_by_name, shared_envs_cache)
    ignore_patterns = _load_module_ignore_patterns(state, root_stat_by_name)

    state.own_top_names, state.sibling_pkgs = _resolve_sibling_pkg_names(
        ctx, mod_id, sibling_modules, own_root_entries, top_cache, root_entries_cache, phys_root_cache
    )
    if manifest_info is not None:
        state.declared_dep_pkgs = manifest_info.declared_dep_pkgs
        state.declared_pip_pkgs = manifest_info.declared_pip_pkgs
        state.is_tier0 = manifest_info.is_tier0

    files_scanned = 0

    with prof_scope(ctx, "Dev/CheckWalkAndAudit"):
        with prof_scope(ctx, "WalkTree"):
            pruned_entries = _walk_source_files_pruned_with_stat(
                ctx,
                src_root,
                mod_id,
                ignore_patterns,
                pre_root_entries=own_root_entries,
                phys_root_path=phys_root_key or None,
            )
        with prof_scope(ctx, "AuditEntries"):
            for rel_posix, entry_uri, entry_st in pruned_entries:
                parts = tuple(rel_posix.split("/")) if rel_posix else ()
                if _audit_non_py_entry(state, rel_posix, parts, entry_uri, entry_st):
                    continue
                if not rel_posix.endswith(".py"):
                    continue

                files_scanned += 1
                _audit_py_entry(state, rel_posix, parts, entry_uri, entry_st)
    if own_lazy_disk is not None:
        own_lazy_disk.flush(ctx)

    contract_checked = _check_contracts_and_validators(state, manifest_info, preloaded_validators)

    fail_count = sum(1 for item in issues if item.severity == CheckSeverity.FAIL.value)
    warn_count = sum(1 for item in issues if item.severity == CheckSeverity.WARN.value)
    is_ok = (fail_count == 0) and (not strict or warn_count == 0)
    return ModuleCheckReport(
        module_id=mod_id,
        ok=is_ok,
        files_scanned=files_scanned,
        contract_checked=contract_checked,
        fail_count=fail_count,
        warn_count=warn_count,
        issues=tuple(issues),
    )


_WORKSPACE_LAUNCHER_REPORT_ID: Final[str] = "workspace-launcher"
_WORKSPACE_LAUNCHER_URI: Final[str] = "yscb.host://yscb.py"
_WORKSPACE_BOOTSTRAP_URI: Final[str] = "project://scripts/bootstrap_cabin.py"


def _vfs_file_stat(ctx: TaskContext, uri: str) -> Optional[VfsStat]:
    try:
        st = ctx.vfs.stat(uri)
    except (ValueError, YscbError):
        return None
    return st if (st.exists and not st.is_dir) else None


def check_workspace_launcher(
    ctx: TaskContext,
    *,
    policy: _ValidatedCheckPolicy,
    strict: bool = False,
    py_audit_cache: Optional[dict[tuple[object, ...], tuple[CheckFinding, ...]]] = None,
    lazy_disk_cache: Optional[_LazyPyAuditDiskCache] = None,
    py_stat_memo: Optional[dict[tuple[str, str], tuple[int, int, int, str]]] = None,
    pre_targets: Optional[Sequence[tuple[str, str, bool, VfsStat]]] = None,
) -> Optional[ModuleCheckReport]:
    """工作區級靜態啟動器守門：純 VFS 檢核 yscb.host://yscb.py 與 project://scripts/bootstrap_cabin.py（零模組名硬編碼）。"""
    if pre_targets is not None:
        targets = list(pre_targets)
    else:
        targets: list[tuple[str, str, bool, VfsStat]] = []
        st_l = _vfs_file_stat(ctx, _WORKSPACE_LAUNCHER_URI)
        if st_l is not None:
            targets.append((_WORKSPACE_LAUNCHER_URI, "yscb.py", True, st_l))
        st_b = _vfs_file_stat(ctx, _WORKSPACE_BOOTSTRAP_URI)
        if st_b is not None:
            targets.append((_WORKSPACE_BOOTSTRAP_URI, "scripts/bootstrap_cabin.py", False, st_b))
    if not targets:
        return None

    has_cache = py_audit_cache is not None or lazy_disk_cache is not None
    now_ns = time.time_ns() if (py_stat_memo is not None and has_cache) else 0
    issues: list[CheckIssue] = []
    files_scanned = 0
    with prof_scope(ctx, "Dev/CheckWorkspaceLauncher"):
        for uri, display_path, full_launcher_audit, target_st in targets:
            files_scanned += 1
            phys_key = ""
            stat_ok = False
            if py_stat_memo is not None and has_cache:
                phys_hp = ctx.vfs.try_get_physical_path(uri)
                if phys_hp is not None:
                    phys_key = str(phys_hp)
                    stat_ok = _mem_stat_eligible(phys_key, target_st, now_ns)
            if stat_ok and py_stat_memo is not None:
                me = py_stat_memo.get(("__workspace_launcher__", phys_key))
                if me is not None and _stat_sig_matches(me[0], me[1], me[2], target_st):
                    memo_key: tuple[object, ...] = ("__workspace_launcher__", display_path, full_launcher_audit, me[3])
                    cached_f = py_audit_cache.get(memo_key) if py_audit_cache is not None else None
                    if cached_f is None:
                        cached_f, _ = _lookup_py_audit_cache(
                            ctx,
                            memo_key,
                            py_audit_cache,
                            lazy_disk_cache=lazy_disk_cache,
                        )
                    if cached_f is not None:
                        for finding in cached_f:
                            _emit_finding(
                                finding,
                                mod_id=_WORKSPACE_LAUNCHER_REPORT_ID,
                                file_path=display_path,
                                policy=policy,
                                issues=issues,
                            )
                        continue
            try:
                raw_bytes = ctx.vfs.read_bytes(uri)
            except (ValueError, YscbError) as exc:
                _emit_finding(
                    CheckFinding("SYNTAX_ERROR", "QUALITY", f"Unreadable or non-UTF-8 workspace script: {exc}", 0),
                    mod_id=_WORKSPACE_LAUNCHER_REPORT_ID,
                    file_path=display_path,
                    policy=policy,
                    issues=issues,
                )
                continue
            cache_key: Optional[tuple[object, ...]] = None
            disk_key: Optional[str] = None
            cached_findings: Optional[tuple[CheckFinding, ...]] = None
            content_digest = ""
            if has_cache:
                content_digest = hashlib.sha256(raw_bytes).hexdigest()
                cache_key = ("__workspace_launcher__", display_path, full_launcher_audit, content_digest)
                cached_findings, disk_key = _lookup_py_audit_cache(
                    ctx,
                    cache_key,
                    py_audit_cache,
                    lazy_disk_cache=lazy_disk_cache,
                )
            if cached_findings is not None:
                file_findings = list(cached_findings)
                if stat_ok and content_digest:
                    _store_stat_memo_entry(py_stat_memo, ("__workspace_launcher__", phys_key), target_st, content_digest)
            else:
                try:
                    raw_text = raw_bytes.decode("utf-8")
                except UnicodeDecodeError as exc:
                    _emit_finding(
                        CheckFinding("SYNTAX_ERROR", "QUALITY", f"Unreadable or non-UTF-8 workspace script: {exc}", 0),
                        mod_id=_WORKSPACE_LAUNCHER_REPORT_ID,
                        file_path=display_path,
                        policy=policy,
                        issues=issues,
                    )
                    continue
                tree, syn_findings = check_file_syntax(raw_text, display_path)
                file_findings = list(syn_findings)
                if tree is not None:
                    if full_launcher_audit:
                        file_findings.extend(audit_launcher_source(raw_text, tree))
                    else:
                        file_findings.extend(check_py311_fstring_compat(raw_text, tree))
                if cache_key is not None:
                    _store_py_audit_cache(
                        ctx,
                        cache_key,
                        disk_key,
                        tuple(file_findings),
                        py_audit_cache,
                        lazy_disk_cache=lazy_disk_cache,
                    )
                if stat_ok and content_digest:
                    _store_stat_memo_entry(py_stat_memo, ("__workspace_launcher__", phys_key), target_st, content_digest)
            for finding in file_findings:
                _emit_finding(
                    finding,
                    mod_id=_WORKSPACE_LAUNCHER_REPORT_ID,
                    file_path=display_path,
                    policy=policy,
                    issues=issues,
                )

    fail_count = sum(1 for item in issues if item.severity == CheckSeverity.FAIL.value)
    warn_count = sum(1 for item in issues if item.severity == CheckSeverity.WARN.value)
    is_ok = (fail_count == 0) and (not strict or warn_count == 0)
    return ModuleCheckReport(
        module_id=_WORKSPACE_LAUNCHER_REPORT_ID,
        ok=is_ok,
        files_scanned=files_scanned,
        contract_checked=False,
        fail_count=fail_count,
        warn_count=warn_count,
        issues=tuple(issues),
    )


def check_modules(
    ctx: TaskContext,
    req: CheckModuleInput,
    *,
    py_audit_cache: Optional[dict[tuple[object, ...], tuple[CheckFinding, ...]]] = None,
    py_stat_memo: Optional[dict[tuple[str, str], tuple[int, int, int, str]]] = None,
    warm_cache: Optional[DevCheckWarmCache] = None,
) -> CheckModuleOutput:
    """入 TaskContext 與 CheckModuleInput -> 單一或全量靜態/契約檢查 -> 回 CheckModuleOutput。"""
    clean_name = req.name.strip() if isinstance(req.name, str) else ""
    if bool(clean_name) == bool(req.all):
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            "Specify either a module name or --all, but not both.",
            remediation="Run 'yscb dev check <module>' or 'yscb dev check --all'.",
        )
    if warm_cache is not None:
        warm_cache.bind_vfs(ctx.vfs, py_stat_memo)
    check_cfg = ctx.load_config(DevConfig).check
    overrides, severities = validate_check_config(check_cfg)
    validated_policy = _ValidatedCheckPolicy(overrides=overrides, severities=severities)
    discovered = discover_source_modules(ctx)
    sibling_set = frozenset(discovered)
    lazy_disk = _LazyPyAuditDiskCache() if py_audit_cache is not None else None

    if req.all:
        if not discovered:
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                "No checkable modules (containing manifest.json) found under module.source://.",
            )
        launcher_targets: list[tuple[str, str, bool, VfsStat]] = []
        st_l = _vfs_file_stat(ctx, _WORKSPACE_LAUNCHER_URI)
        if st_l is not None:
            launcher_targets.append((_WORKSPACE_LAUNCHER_URI, "yscb.py", True, st_l))
        st_b = _vfs_file_stat(ctx, _WORKSPACE_BOOTSTRAP_URI)
        if st_b is not None:
            launcher_targets.append((_WORKSPACE_BOOTSTRAP_URI, "scripts/bootstrap_cabin.py", False, st_b))
        has_launcher = bool(launcher_targets)
        total_targets = len(discovered) + (1 if has_launcher else 0)
        reports: list[ModuleCheckReport] = []
        shared_top_cache: dict[str, frozenset[str]] = {}
        shared_root_cache: dict[str, tuple[tuple[SemanticUri, VfsStat], ...]] = {}
        shared_sc_cache: dict[str, Optional[Mapping[str, object]]] = {}
        shared_sc_sig_cache: dict[str, str] = {}
        shared_envs_cache: list[Optional[tuple[Mapping[str, JsonValue], ...]]] = [None]
        shared_phys_cache: dict[str, str] = {}
        preloaded_vals: Optional[tuple[CheckValidatorContribution, ...]] = None
        if not req.static_only:
            try:
                agg = ctx.load_contributes()
                preloaded_vals = (
                    agg.decode_point("check_validators", tuple[CheckValidatorContribution, ...])
                    if agg.has_point("check_validators")
                    else ()
                )
            except YscbError:
                preloaded_vals = None
        for idx, mod_id in enumerate(discovered):
            ctx.report_progress(
                ProgressEvent(phase="check", completed=idx, total=total_targets, message=f"checking {mod_id}")
            )
            reports.append(
                check_single_module(
                    ctx,
                    mod_id,
                    static_only=req.static_only,
                    strict=req.strict,
                    sibling_modules=sibling_set,
                    check_config=check_cfg,
                    validated_policy=validated_policy,
                    shared_top_names_cache=shared_top_cache,
                    shared_root_entries_cache=shared_root_cache,
                    shared_schema_cache=shared_sc_cache,
                    shared_schema_sig_cache=shared_sc_sig_cache,
                    shared_envs_cache=shared_envs_cache,
                    shared_phys_root_cache=shared_phys_cache,
                    py_audit_cache=py_audit_cache,
                    lazy_disk_cache=lazy_disk,
                    py_stat_memo=py_stat_memo,
                    warm_cache=warm_cache,
                    preloaded_validators=preloaded_vals,
                )
            )
        if has_launcher:
            ctx.report_progress(
                ProgressEvent(
                    phase="check",
                    completed=len(discovered),
                    total=total_targets,
                    message=f"checking {_WORKSPACE_LAUNCHER_REPORT_ID}",
                )
            )
            launcher_rep = check_workspace_launcher(
                ctx,
                policy=validated_policy,
                strict=req.strict,
                py_audit_cache=py_audit_cache,
                lazy_disk_cache=lazy_disk,
                py_stat_memo=py_stat_memo,
                pre_targets=launcher_targets,
            )
            if launcher_rep is not None:
                reports.append(launcher_rep)
        if lazy_disk is not None:
            lazy_disk.flush(ctx)
        ctx.report_progress(
            ProgressEvent(
                phase="check",
                completed=total_targets,
                total=total_targets,
                message=f"checked {total_targets} target(s)",
            )
        )
        return CheckModuleOutput(reports=tuple(reports), strict=req.strict)

    try:
        mid = ModuleId(clean_name)
    except ValueError as exc:
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            f"Invalid module name '{clean_name}': {exc}",
        ) from exc
    rep = check_single_module(
        ctx,
        mid.value,
        static_only=req.static_only,
        strict=req.strict,
        sibling_modules=sibling_set,
        check_config=check_cfg,
        validated_policy=validated_policy,
        py_audit_cache=py_audit_cache,
        lazy_disk_cache=lazy_disk,
        py_stat_memo=py_stat_memo,
        warm_cache=warm_cache,
    )
    if lazy_disk is not None:
        lazy_disk.flush(ctx)
    return CheckModuleOutput(reports=(rep,), strict=req.strict)
