"""`core` 內建擴充點安全政策驗證器（`uri_schemes`、`spaces`、`readonly` 閉包、`gated_allow_rules`、`health_checks`、`locales`）。

職責邊界：
- 負責：保留 URI Scheme 攔截、跨模組私有區與 `readonly` 閉包邊界審計，以及 `core` 內建擴充點語義附加檢核。
- 不負責：通用五大合併策略（歸屬 `merger.py`）與快取聚合協調（歸屬 `aggregator.py`）。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import os
import re
from typing import Final, Optional, Sequence

from core.filesystem.fs import is_symlink_or_reparse, try_resolve_contained_subpath
from core.foundation.json_strict import JsonValue, MutableJsonObject
from core.foundation.primitives import (
    HostPath,
    ModuleId,
    SemanticUri,
    SpaceId,
    TaskId,
)
from core.metadata.config import CORE_MODULE_ID
from core.metadata.contributes.locale_validator import validate_locale_bundle
from core.metadata.contributes.provenance import ctb_join_pointer
from core.metadata.contributes.validator import ValidationIssue, ValidationSeverity

_CORE_TARGET_ID: Final[ModuleId] = CORE_MODULE_ID

# Why: 嚴禁非 core 組態覆寫內建 14 組標準掛載與控制面保留 URI Scheme，亦禁止經由 spaces 或 readonly compose 越權掛載受保護子樹。
CTB_RESERVED_BUILTIN_URI_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "yscb",
        "yscb.host",
        "project",
        "module",
        "module.source",
        "module.build",
        "module.mirror",
        "config",
        "config.local",
        "cache",
        "storage",
        "storage.local",
        "snapshot",
        "yscb.venv",
        "yscb.mirror",
        "yscb.snapshots",
        "temp",
    }
)
_FORBIDDEN_NONCORE_TARGET_URI_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "yscb.host",
        "module",
        "module.source",
        "module.build",
        "module.mirror",
        "snapshot",
        "yscb.venv",
        "yscb.mirror",
        "yscb.snapshots",
        "temp",
    }
)
_RESERVED_YSCB_TARGET_FIRST_SEGS: Final[frozenset[str]] = frozenset(
    {
        ".modules",
        ".build",
        ".mirror",
        ".snapshots",
        ".temp",
        ".venv",
        ".git",
        ".cache",
        "config",
        "config.local",
        "storage",
        "storage.local",
        "source",
        "yscb.config.json",
        "yscb.config.local.json",
        "yscb.py",
        ".gitignore",
        ".yscbignore",
    }
)
_ISOLATED_MODULE_TARGET_URI_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "config",
        "config.local",
        "cache",
        "storage",
        "storage.local",
    }
)
_FORBIDDEN_PROJECT_SPACE_ENTRY_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "yscb",
        "yscb.host",
        "yscb.venv",
        "yscb.mirror",
        "yscb.snapshots",
        "snapshot",
        "module",
        "module.build",
        "module.mirror",
        "config",
        "config.local",
        "storage",
        "storage.local",
        "cache",
        "temp",
    }
)
_KERNEL_ONLY_SPACE_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "yscb",
        "module.mirror",
        "snapshot",
        "yscb.venv",
        "yscb.mirror",
        "yscb.snapshots",
        "temp",
    }
)
_RULE_WILDCARD_CHARS: Final[frozenset[str]] = frozenset({"*", "?", "["})


@dataclass(frozen=True, slots=True)
class CtbSpaceClosureNode:
    """空間閉包檢查節點。Post-init Invariants：frozen 不可變，供 readonly 遞迴審計 compose 與 presets。"""

    entries: tuple[SemanticUri, ...]
    include: tuple[str, ...]
    exclude: tuple[str, ...]
    presets: tuple[str, ...]
    compose: tuple[str, ...]


def ctb_extract_embedded_space_rule_uri(raw_pattern: str) -> Optional[SemanticUri]:
    """輸入 include/exclude 規則字串 -> 剝除註解與 '!' 並擷取萬用字元前靜態基底 URI 交 SemanticUri.parse（無鎖無 I/O） -> 回傳 SemanticUri 或 None，語法錯誤拋 ValueError。"""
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
        if ch in _RULE_WILDCARD_CHARS:
            wildcard_idx = idx
            break
    if wildcard_idx == -1:
        base_rel = rest_clean
    else:
        static_prefix = rest_clean[:wildcard_idx]
        base_rel = static_prefix.rsplit("/", 1)[0] if "/" in static_prefix else ""
    raw_uri_str = f"{scheme_clean}://{base_rel}" if base_rel else f"{scheme_clean}://"
    return SemanticUri.parse(raw_uri_str)


def ctb_check_contributed_target_uri(target_uri: SemanticUri, owner: str) -> Optional[str]:
    """輸入 uri_schemes 目標 SemanticUri 與擁有者 -> 攔截控制面禁區、專案級 '@/' 與跨模組私有區越權（無鎖無 I/O） -> 合法回 None，違規回錯誤訊息。"""
    if owner == "core":
        return None
    if owner == "project" and target_uri.uses_module_placeholder:
        return f"Project URI scheme cannot use '@/' module placeholder in '{target_uri}'."
    bound = target_uri
    if owner != "project" and target_uri.uses_module_placeholder:
        try:
            bound = target_uri.bind_module(ModuleId(owner))
        except ValueError as exc:
            return str(exc)
    if bound.scheme == "yscb":
        if not bound.rel_path:
            return f"URI scheme owner '{owner}' cannot alias bare 'yscb://' workspace root."
        segs = [s.casefold() for s in bound.rel_path.split("/") if s]
        if not segs or any(s == ".git" for s in segs):
            return f"URI scheme owner '{owner}' cannot alias protected yscb subtree '{target_uri}'."
        first_seg = segs[0]
        if first_seg in _RESERVED_YSCB_TARGET_FIRST_SEGS or first_seg.startswith((".staging_", ".tmp_")):
            return f"URI scheme owner '{owner}' cannot alias protected yscb subtree '{target_uri}'."
        return None
    if bound.scheme in _FORBIDDEN_NONCORE_TARGET_URI_SCHEMES:
        return f"URI scheme owner '{owner}' cannot alias protected scheme '{bound.scheme}://'."
    if owner == "project":
        if bound.scheme in _ISOLATED_MODULE_TARGET_URI_SCHEMES:
            return f"Project URI scheme cannot alias module-scoped scheme '{bound.scheme}://'."
        return None
    if bound.scheme in _ISOLATED_MODULE_TARGET_URI_SCHEMES:
        first_seg = bound.rel_path.split("/", 1)[0] if bound.rel_path else ""
        if first_seg != owner:
            return f"Module '{owner}' URI scheme cannot alias foreign '{bound.scheme}://' target '{target_uri}'."
    return None


def ctb_check_space_uri_boundary(
    uri: SemanticUri,
    owner: str,
    *,
    is_readonly_space: bool = False,
    authorized_schemes: frozenset[str] = frozenset(),
) -> Optional[str]:
    """輸入 spaces 內 SemanticUri、擁有者、唯讀旗標與授權 Scheme 集合 -> 對齊 SpaceRegistry 攔截核心保留區、'@/' 誤用、跨模組私有區與未授權 readonly 鎖定（無 I/O） -> 合法回 None，違規回錯誤訊息。"""
    if owner == "core":
        return None
    scheme = uri.scheme
    if scheme in _KERNEL_ONLY_SPACE_SCHEMES:
        return f"Space owner '{owner or 'project'}' cannot reference kernel-reserved scheme '{scheme}://'."
    if owner in ("", "project"):
        if uri.uses_module_placeholder:
            return f"Project space override cannot use '@/' module placeholder in '{uri}'."
        if scheme in _FORBIDDEN_PROJECT_SPACE_ENTRY_SCHEMES or (is_readonly_space and scheme == "module.source"):
            return f"Project space override cannot reference protected or module-scoped scheme '{scheme}://'."
        return None
    if is_readonly_space and scheme in authorized_schemes:
        return None
    if is_readonly_space and scheme in ("module", "config", "yscb.host"):
        return f"Module readonly space '{owner}/readonly' cannot lock '{scheme}://'."
    bound = uri
    if uri.uses_module_placeholder:
        try:
            bound = uri.bind_module(ModuleId(owner))
        except ValueError as exc:
            return str(exc)
    first_seg = bound.rel_path.split("/", 1)[0] if bound.rel_path else ""
    if is_readonly_space and scheme in ("config.local", "cache", "storage.local", "storage", "module.source", "module.build"):
        if first_seg != owner:
            return f"Module readonly space '{owner}/readonly' cannot lock foreign '{scheme}://' URI '{uri}'."
    if scheme in ("module", "config.local", "cache", "storage.local", "config") and first_seg != owner:
        return f"Module space owner '{owner}' cannot reference foreign '{scheme}://' URI '{uri}'."
    return None


def ctb_audit_readonly_closure_nodes(
    owner: str,
    owner_nodes: Mapping[str, CtbSpaceClosureNode],
    *,
    authorized_schemes: frozenset[str] = frozenset(),
) -> Optional[str]:
    """輸入非 core 擁有者、空間節點映射與授權 Scheme -> 遞迴審計 readonly 之正向 compose 與 presets 閉包是否含環、越界擁有者或唯讀禁鎖 URI（無 I/O） -> 合法回 None，違規回原因字串。"""
    if owner == "core" or "readonly" not in owner_nodes:
        return None
    visited: set[str] = set()

    def _dfs(sp_short: str, path_stack: tuple[str, ...]) -> Optional[str]:
        if sp_short in path_stack:
            return f"Circular compose/preset reference in readonly space '{owner}/readonly': {' -> '.join((*path_stack, sp_short))}"
        if sp_short in visited:
            return None
        node = owner_nodes.get(sp_short)
        if node is None:
            return f"Readonly space '{owner}/readonly' references undefined space '{owner}/{sp_short}'."
        for ent_u in node.entries:
            err_u = ctb_check_space_uri_boundary(
                ent_u, owner, is_readonly_space=True, authorized_schemes=authorized_schemes
            )
            if err_u is not None:
                return err_u
        for raw_rule in (*node.include, *node.exclude):
            try:
                emb_u = ctb_extract_embedded_space_rule_uri(raw_rule)
            except ValueError as exc:
                return f"Invalid embedded URI in '{owner}/{sp_short}': {exc}"
            if emb_u is not None:
                err_ru = ctb_check_space_uri_boundary(
                    emb_u, owner, is_readonly_space=True, authorized_schemes=authorized_schemes
                )
                if err_ru is not None:
                    return err_ru
        next_stack = (*path_stack, sp_short)
        for raw_pre in node.presets:
            pre_s = raw_pre.strip()
            if not pre_s or pre_s.startswith("!"):
                continue
            if "/" in pre_s:
                try:
                    pre_sid = SpaceId.parse(pre_s)
                except ValueError as exc:
                    return f"Invalid preset SpaceId '{pre_s}' in '{owner}/{sp_short}': {exc}"
                if pre_sid.owner == "core":
                    continue
                if pre_sid.owner != owner or pre_sid.name not in owner_nodes:
                    return f"Readonly space '{owner}/readonly' cannot inherit foreign or missing preset '{pre_s}'."
                sub_err = _dfs(pre_sid.name, next_stack)
                if sub_err is not None:
                    return sub_err
            elif pre_s in owner_nodes:
                sub_err = _dfs(pre_s, next_stack)
                if sub_err is not None:
                    return sub_err
            elif pre_s not in ("workspace", "gitignore"):
                return f"Readonly space '{owner}/readonly' references unknown preset '{pre_s}'."
        for raw_comp in node.compose:
            comp_s = raw_comp.strip()
            if not comp_s:
                continue
            is_neg = comp_s.startswith("!")
            comp_body = comp_s[1:].strip() if is_neg else comp_s
            if is_neg:
                if "/" in comp_body:
                    try:
                        neg_sid = SpaceId.parse(comp_body)
                    except ValueError as exc:
                        return f"Invalid negated compose SpaceId '{comp_body}': {exc}"
                    if neg_sid.owner == owner and neg_sid.name not in owner_nodes:
                        return f"Readonly space '{owner}/readonly' negates undefined space '{comp_body}'."
                continue
            if "/" not in comp_body:
                return f"Non-core readonly space '{owner}/readonly' cannot compose union space '{comp_body}'."
            try:
                comp_sid = SpaceId.parse(comp_body)
            except ValueError as exc:
                return f"Invalid compose SpaceId '{comp_body}' in '{owner}/{sp_short}': {exc}"
            if comp_sid.owner != owner or comp_sid.name not in owner_nodes:
                return f"Non-core readonly space '{owner}/readonly' cannot compose foreign or missing space '{comp_body}'."
            sub_err = _dfs(comp_sid.name, next_stack)
            if sub_err is not None:
                return sub_err
        visited.add(sp_short)
        return None

    return _dfs("readonly", ())


def _ctb_build_closure_node_from_raw(sp_val: Mapping[str, JsonValue]) -> Optional[CtbSpaceClosureNode]:
    """輸入原始 space 字典 -> 解析 entries/include/exclude/presets/compose 為 CtbSpaceClosureNode（無 I/O） -> 合法回節點，型別不符回 None。"""
    raw_ents = sp_val.get("entries", [])
    raw_inc = sp_val.get("include", [])
    raw_exc = sp_val.get("exclude", [])
    raw_pre = sp_val.get("presets", [])
    raw_comp = sp_val.get("compose", [])
    for seq in (raw_ents, raw_inc, raw_exc, raw_pre, raw_comp):
        if not isinstance(seq, Sequence) or isinstance(seq, (str, bytes)) or not all(type(x) is str for x in seq):
            return None
    try:
        ents = tuple(SemanticUri.parse(str(u)) for u in raw_ents)
    except ValueError:
        return None
    return CtbSpaceClosureNode(
        entries=ents,
        include=tuple(str(x) for x in raw_inc),
        exclude=tuple(str(x) for x in raw_exc),
        presets=tuple(str(x) for x in raw_pre),
        compose=tuple(str(x) for x in raw_comp),
    )


def _ctb_validate_owner_space_spec_entry(
    sp_name: str,
    sp_val: JsonValue,
    base_ptr: str,
    *,
    owner: str,
    forbid_readonly: bool,
    severity: ValidationSeverity,
    source_label: str,
    issues: list[ValidationIssue],
    authorized_schemes: frozenset[str] = frozenset(),
) -> bool:
    """輸入單一 space 鍵值、指標、擁有者與 forbid_readonly -> 驗 SpaceId 歸屬、entries 與含萬用字元之 include/exclude 內嵌 URI 邊界（無 I/O） -> 合法回 True，違規記診斷回 False。"""
    if not isinstance(sp_val, Mapping):
        return True
    try:
        sid = SpaceId.parse(sp_name) if "/" in sp_name else SpaceId(owner, sp_name)
    except ValueError as exc:
        issues.append(
            ValidationIssue(
                severity=severity,
                source_label=source_label,
                json_pointer=base_ptr,
                message=f"Invalid SpaceId '{sp_name}': {exc}",
            )
        )
        return False
    if sid.owner != owner:
        issues.append(
            ValidationIssue(
                severity=severity,
                source_label=source_label,
                json_pointer=base_ptr,
                message=f"Space '{sp_name}' owner '{sid.owner}' does not match '{owner}'.",
            )
        )
        return False
    clean_sp = sid.name
    if forbid_readonly and clean_sp == "readonly":
        issues.append(
            ValidationIssue(
                severity=severity,
                source_label=source_label,
                json_pointer=base_ptr,
                message="Project override cannot define or modify donor 'readonly' protection space.",
            )
        )
        return False
    is_ro = clean_sp == "readonly"
    raw_ents = sp_val.get("entries")
    if isinstance(raw_ents, Sequence) and not isinstance(raw_ents, (str, bytes)):
        for idx_e, ent_item in enumerate(raw_ents):
            if type(ent_item) is str:
                try:
                    parsed_u = SemanticUri.parse(ent_item)
                except ValueError as exc:
                    u_err: Optional[str] = f"Invalid SemanticUri {ent_item!r}: {exc}"
                else:
                    u_err = ctb_check_space_uri_boundary(
                        parsed_u,
                        owner,
                        is_readonly_space=is_ro,
                        authorized_schemes=authorized_schemes if is_ro else frozenset(),
                    )
                if u_err is not None:
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer(ctb_join_pointer(base_ptr, "entries"), str(idx_e)),
                            message=u_err,
                        )
                    )
                    return False
    for rule_field in ("include", "exclude"):
        raw_rules = sp_val.get(rule_field)
        if isinstance(raw_rules, Sequence) and not isinstance(raw_rules, (str, bytes)):
            for idx_r, r_item in enumerate(raw_rules):
                if type(r_item) is str and "://" in r_item:
                    try:
                        emb_u = ctb_extract_embedded_space_rule_uri(r_item)
                    except ValueError as exc:
                        r_err: Optional[str] = f"Invalid embedded URI in rule {r_item!r}: {exc}"
                    else:
                        r_err = (
                            ctb_check_space_uri_boundary(
                                emb_u,
                                owner,
                                is_readonly_space=is_ro,
                                authorized_schemes=authorized_schemes if is_ro else frozenset(),
                            )
                            if emb_u is not None
                            else None
                        )
                    if r_err is not None:
                        issues.append(
                            ValidationIssue(
                                severity=severity,
                                source_label=source_label,
                                json_pointer=ctb_join_pointer(ctb_join_pointer(base_ptr, rule_field), str(idx_r)),
                                message=r_err,
                            )
                        )
                        return False
    return True


def _ctb_filter_owner_spaces_point(
    out_points: MutableJsonObject,
    *,
    owner: str,
    severity: ValidationSeverity,
    source_label: str,
    issues: list[ValidationIssue],
    strict: bool,
    authorized_schemes: frozenset[str] = frozenset(),
    initial_closure_source: Optional[Mapping[str, JsonValue]] = None,
) -> None:
    """入out_points與owner->校驗spaces條目與readonly閉包並依strict過濾->回None"""
    spaces_raw = out_points.get("spaces")
    if not isinstance(spaces_raw, Mapping):
        return
    kept_sp: dict[str, JsonValue] = {}
    closure_nodes: dict[str, CtbSpaceClosureNode] = {}
    if isinstance(initial_closure_source, Mapping):
        for ex_k, ex_v in initial_closure_source.items():
            if type(ex_k) is str and isinstance(ex_v, Mapping):
                ex_node = _ctb_build_closure_node_from_raw(ex_v)
                if ex_node is not None:
                    closure_nodes[ex_k.split("/", 1)[-1] if "/" in ex_k else ex_k] = ex_node
    ro_key: Optional[str] = None
    dropped_sp = False
    for sp_k, sp_v in spaces_raw.items():
        if type(sp_k) is not str:
            continue
        if _ctb_validate_owner_space_spec_entry(
            sp_k,
            sp_v,
            ctb_join_pointer("/spaces", sp_k),
            owner=owner,
            forbid_readonly=False,
            severity=severity,
            source_label=source_label,
            issues=issues,
            authorized_schemes=authorized_schemes,
        ):
            kept_sp[sp_k] = sp_v
            if isinstance(sp_v, Mapping):
                c_node = _ctb_build_closure_node_from_raw(sp_v)
                short_k = sp_k.split("/", 1)[-1] if "/" in sp_k else sp_k
                if c_node is not None:
                    closure_nodes[short_k] = c_node
                if short_k == "readonly":
                    ro_key = sp_k
        else:
            dropped_sp = True
    if ro_key is not None:
        ro_err = ctb_audit_readonly_closure_nodes(owner, closure_nodes, authorized_schemes=authorized_schemes)
        if ro_err is not None:
            issues.append(
                ValidationIssue(
                    severity=severity,
                    source_label=source_label,
                    json_pointer=ctb_join_pointer("/spaces", ro_key),
                    message=ro_err,
                )
            )
            kept_sp.pop(ro_key, None)
            dropped_sp = True
    if dropped_sp:
        if strict:
            out_points.pop("spaces", None)
        elif kept_sp:
            out_points["spaces"] = kept_sp
        else:
            out_points.pop("spaces", None)


def _ctb_validate_core_uri_schemes_point(
    out_points: MutableJsonObject,
    *,
    donor_module: Optional[ModuleId],
    is_project_override: bool,
    existing_merged: Optional[Mapping[str, JsonValue]],
    severity: ValidationSeverity,
    source_label: str,
    issues: list[ValidationIssue],
) -> None:
    """校驗 `core` 目標之 `uri_schemes` 條目：保留前綴、互斥欄位、擁有者邊界與 `target_uri` 安全區。"""
    raw_schemes = out_points.get("uri_schemes")
    if not isinstance(raw_schemes, Mapping):
        return
    filtered_schemes: dict[str, JsonValue] = {}
    changed_schemes = False
    is_noncore_scheme_donor = is_project_override or (donor_module is not None and donor_module != _CORE_TARGET_ID)
    eff_scheme_owner = (
        "project"
        if is_project_override
        else (donor_module.value if donor_module is not None else "core")
    )
    for scheme_key, spec_val in raw_schemes.items():
        if isinstance(spec_val, Mapping):
            sc_ptr = ctb_join_pointer("/uri_schemes", scheme_key)
            if is_noncore_scheme_donor and scheme_key in CTB_RESERVED_BUILTIN_URI_SCHEMES:
                changed_schemes = True
                issues.append(
                    ValidationIssue(
                        severity=severity,
                        source_label=source_label,
                        json_pointer=sc_ptr,
                        message=f"URI scheme '{scheme_key}' is reserved by core and cannot be defined or overridden.",
                    )
                )
                continue
            tok_val = spec_val.get("token")
            if tok_val is not None and tok_val != scheme_key:
                changed_schemes = True
                issues.append(
                    ValidationIssue(
                        severity=severity,
                        source_label=source_label,
                        json_pointer=ctb_join_pointer(sc_ptr, "token"),
                        message=f"URI scheme token {tok_val!r} must match outer mapping key {scheme_key!r}.",
                    )
                )
                continue
            t_u = spec_val.get("target_uri")
            c_b = spec_val.get("config_binding")
            p_m = spec_val.get("provider_module")
            ex_schemes_map = existing_merged.get("uri_schemes") if isinstance(existing_merged, Mapping) else None
            has_existing_scheme = (
                is_project_override and isinstance(ex_schemes_map, Mapping) and scheme_key in ex_schemes_map
            )
            if ((t_u is None and c_b is None) and not has_existing_scheme) or (t_u is not None and c_b is not None):
                changed_schemes = True
                issues.append(
                    ValidationIssue(
                        severity=severity,
                        source_label=source_label,
                        json_pointer=sc_ptr,
                        message=f"URI scheme '{scheme_key}' must specify exactly one of 'target_uri' or 'config_binding'.",
                    )
                )
                continue
            if t_u is not None:
                if type(t_u) is not str or not t_u.strip():
                    tu_err_msg: Optional[str] = f"URI scheme '{scheme_key}' target_uri must be a non-empty string."
                else:
                    try:
                        parsed_tu = SemanticUri.parse(t_u.strip())
                    except ValueError as exc:
                        tu_err_msg = f"Invalid target_uri {t_u!r} for URI scheme '{scheme_key}': {exc}"
                    else:
                        tu_err_msg = ctb_check_contributed_target_uri(parsed_tu, eff_scheme_owner)
                if tu_err_msg is not None:
                    changed_schemes = True
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer(sc_ptr, "target_uri"),
                            message=tu_err_msg,
                        )
                    )
                    continue
            if donor_module is not None and donor_module != _CORE_TARGET_ID:
                if p_m is not None and p_m != donor_module.value:
                    changed_schemes = True
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer(sc_ptr, "provider_module"),
                            message=f"Module '{donor_module}' cannot set foreign provider_module {p_m!r}.",
                        )
                    )
                    continue
                if type(c_b) is str and (not c_b.startswith(f"{donor_module.value}.")):
                    changed_schemes = True
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer(sc_ptr, "config_binding"),
                            message=f"Module '{donor_module}' config_binding {c_b!r} must start with '{donor_module.value}.'.",
                        )
                    )
                    continue
            elif is_project_override:
                if c_b is not None or p_m is not None:
                    changed_schemes = True
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=sc_ptr,
                            message=f"Project-level URI scheme '{scheme_key}' cannot declare config_binding or provider_module.",
                        )
                    )
                    continue
        filtered_schemes[scheme_key] = spec_val
    if changed_schemes:
        out_points["uri_schemes"] = filtered_schemes


def _ctb_validate_core_gated_rules_point(
    out_points: MutableJsonObject,
    *,
    is_project_override: bool,
    existing_merged: Optional[Mapping[str, JsonValue]],
    severity: ValidationSeverity,
    source_label: str,
    issues: list[ValidationIssue],
) -> None:
    """校驗 `core` 目標之 `gated_allow_rules` 正則表達式與布林旗標。"""
    raw_gated_rules = out_points.get("gated_allow_rules")
    if not isinstance(raw_gated_rules, Mapping):
        return
    filtered_gated_rules: dict[str, JsonValue] = {}
    changed_gated_rules = False
    ex_gated_map = existing_merged.get("gated_allow_rules") if isinstance(existing_merged, Mapping) else None
    for rule_key, rule_val in raw_gated_rules.items():
        if isinstance(rule_val, Mapping):
            rule_ptr = ctb_join_pointer("/gated_allow_rules", rule_key)
            has_existing_rule = (
                is_project_override and isinstance(ex_gated_map, Mapping) and rule_key in ex_gated_map
            )
            pat_val = rule_val.get("pattern")
            if pat_val is None:
                if not has_existing_rule:
                    changed_gated_rules = True
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=rule_ptr,
                            message=f"gated_allow_rules entry '{rule_key}' must specify a non-empty 'pattern' regex.",
                        )
                    )
                    continue
            else:
                if type(pat_val) is not str or not pat_val.strip():
                    changed_gated_rules = True
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer(rule_ptr, "pattern"),
                            message=f"gated_allow_rules entry '{rule_key}' pattern must be a non-empty string.",
                        )
                    )
                    continue
                try:
                    _ = re.compile(pat_val)
                except re.error as exc:
                    changed_gated_rules = True
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer(rule_ptr, "pattern"),
                            message=f"Invalid regex pattern in gated_allow_rules '{rule_key}': {exc}",
                        )
                    )
                    continue
            en_val = rule_val.get("enabled")
            if en_val is not None and type(en_val) is not bool:
                changed_gated_rules = True
                issues.append(
                    ValidationIssue(
                        severity=severity,
                        source_label=source_label,
                        json_pointer=ctb_join_pointer(rule_ptr, "enabled"),
                        message=f"gated_allow_rules entry '{rule_key}' enabled must be a boolean.",
                    )
                )
                continue
        filtered_gated_rules[rule_key] = rule_val
    if changed_gated_rules:
        out_points["gated_allow_rules"] = filtered_gated_rules


def _ctb_validate_core_health_checks_point(
    out_points: MutableJsonObject,
    *,
    donor_module: Optional[ModuleId],
    severity: ValidationSeverity,
    source_label: str,
    issues: list[ValidationIssue],
) -> None:
    """校驗 `core` 目標之 `health_checks` 條目所屬模組、布林與逾時區間。"""
    raw_health_checks = out_points.get("health_checks")
    if not isinstance(raw_health_checks, Mapping):
        return
    filtered_hc: dict[str, JsonValue] = {}
    changed_hc = False
    for hc_key, hc_val in raw_health_checks.items():
        if isinstance(hc_val, Mapping):
            hc_ptr = ctb_join_pointer("/health_checks", hc_key)
            tid_val = hc_val.get("task_id")
            if type(tid_val) is not str or not tid_val.strip():
                changed_hc = True
                issues.append(
                    ValidationIssue(
                        severity=severity,
                        source_label=source_label,
                        json_pointer=ctb_join_pointer(hc_ptr, "task_id"),
                        message=f"health_checks entry '{hc_key}' must specify a non-empty 'task_id'.",
                    )
                )
                continue
            try:
                parsed_tid = TaskId(tid_val.strip())
            except ValueError as exc:
                changed_hc = True
                issues.append(
                    ValidationIssue(
                        severity=severity,
                        source_label=source_label,
                        json_pointer=ctb_join_pointer(hc_ptr, "task_id"),
                        message=f"Invalid task_id in health_checks '{hc_key}': {exc}",
                    )
                )
                continue
            if donor_module is not None and parsed_tid.module_id != donor_module:
                changed_hc = True
                issues.append(
                    ValidationIssue(
                        severity=severity,
                        source_label=source_label,
                        json_pointer=ctb_join_pointer(hc_ptr, "task_id"),
                        message=(
                            f"health_checks entry '{hc_key}' task_id '{parsed_tid.value}' "
                            f"must belong to donor module '{donor_module.value}'."
                        ),
                    )
                )
                continue
            sr_val = hc_val.get("supports_remote")
            if sr_val is not None and type(sr_val) is not bool:
                changed_hc = True
                issues.append(
                    ValidationIssue(
                        severity=severity,
                        source_label=source_label,
                        json_pointer=ctb_join_pointer(hc_ptr, "supports_remote"),
                        message=f"health_checks entry '{hc_key}' supports_remote must be a boolean.",
                    )
                )
                continue
            en_hc = hc_val.get("enabled")
            if en_hc is not None and type(en_hc) is not bool:
                changed_hc = True
                issues.append(
                    ValidationIssue(
                        severity=severity,
                        source_label=source_label,
                        json_pointer=ctb_join_pointer(hc_ptr, "enabled"),
                        message=f"health_checks entry '{hc_key}' enabled must be a boolean.",
                    )
                )
                continue
            to_val = hc_val.get("timeout_sec")
            if to_val is not None and (
                isinstance(to_val, bool)
                or not isinstance(to_val, (int, float))
                or not (0.1 <= float(to_val) <= 60.0)
            ):
                changed_hc = True
                issues.append(
                    ValidationIssue(
                        severity=severity,
                        source_label=source_label,
                        json_pointer=ctb_join_pointer(hc_ptr, "timeout_sec"),
                        message=f"health_checks entry '{hc_key}' timeout_sec must be between 0.1 and 60.0.",
                    )
                )
                continue
        filtered_hc[hc_key] = hc_val
    if changed_hc:
        out_points["health_checks"] = filtered_hc


def _ctb_validate_core_project_overrides(
    out_points: MutableJsonObject,
    clean_bucket_ov: dict[str, dict[str, MutableJsonObject]],
    *,
    yscb_root: HostPath,
    existing_merged: Optional[Mapping[str, JsonValue]],
    severity: ValidationSeverity,
    source_label: str,
    strict: bool,
    issues: list[ValidationIssue],
) -> None:
    """校驗專案級覆寫對 `core` 之 `locales` 與 `spaces` 邊界與分桶覆寫。"""
    if "locales" in out_points:
        issues.append(
            ValidationIssue(
                severity=severity,
                source_label=source_label,
                json_pointer="/locales",
                message="Project-level 'locales' override must target an installed donor module ID.",
            )
        )
        if strict:
            out_points.pop("locales", None)
    loc_bucket_ov = clean_bucket_ov.get("locales")
    if loc_bucket_ov:
        ex_locs_raw = existing_merged.get("locales") if isinstance(existing_merged, Mapping) else None
        ex_locs_map: Mapping[str, JsonValue] = ex_locs_raw if isinstance(ex_locs_raw, Mapping) else {}
        valid_loc_ov: dict[str, MutableJsonObject] = {}
        for tgt_d_str, ov_map in loc_bucket_ov.items():
            tgt_ptr_base = ctb_join_pointer("/locales", tgt_d_str)
            try:
                tgt_mid = ModuleId(tgt_d_str)
            except ValueError:
                issues.append(
                    ValidationIssue(
                        severity=severity,
                        source_label=source_label,
                        json_pointer=tgt_ptr_base,
                        message=f"Invalid donor module ID '{tgt_d_str}' in project 'locales' override.",
                    )
                )
                if not strict:
                    valid_loc_ov[tgt_d_str] = ov_map
                continue
            donor_root = try_resolve_contained_subpath(yscb_root, ".modules", tgt_mid.value)
            if donor_root is None or not os.path.isdir(str(donor_root)) or is_symlink_or_reparse(str(donor_root)):
                issues.append(
                    ValidationIssue(
                        severity=severity,
                        source_label=source_label,
                        json_pointer=tgt_ptr_base,
                        message=f"Donor module directory missing or unsafe for '{tgt_mid.value}'.",
                    )
                )
                if not strict:
                    valid_loc_ov[tgt_d_str] = ov_map
                continue
            base_entry = ex_locs_map.get(tgt_d_str)
            merged_loc_ptrs: dict[str, str] = {}
            if isinstance(base_entry, Mapping):
                for bk, bv in base_entry.items():
                    if type(bk) is str and type(bv) is str:
                        merged_loc_ptrs[bk] = bv
            for ok, ov in ov_map.items():
                if type(ok) is str and type(ov) is str:
                    merged_loc_ptrs[ok] = ov
            loc_issues = validate_locale_bundle(tgt_mid, donor_root, merged_loc_ptrs)
            has_err = False
            for li in loc_issues:
                sub_tail = li.json_pointer[len("/locales") :] if li.json_pointer.startswith("/locales") else ""
                mapped_ptr = f"{tgt_ptr_base}{sub_tail}"
                eff_sev = li.severity if strict else ValidationSeverity.WARNING
                if eff_sev == ValidationSeverity.ERROR:
                    has_err = True
                issues.append(
                    ValidationIssue(
                        severity=eff_sev,
                        source_label=source_label,
                        json_pointer=mapped_ptr,
                        message=li.message,
                        suggestion=li.suggestion,
                    )
                )
            if not (strict and has_err):
                valid_loc_ov[tgt_d_str] = ov_map
        if valid_loc_ov:
            clean_bucket_ov["locales"] = valid_loc_ov
        else:
            clean_bucket_ov.pop("locales", None)

    ex_sp_bucket = existing_merged.get("spaces") if isinstance(existing_merged, Mapping) else None
    ex_proj_map = ex_sp_bucket.get("project") if isinstance(ex_sp_bucket, Mapping) else None
    _ctb_filter_owner_spaces_point(
        out_points,
        owner="project",
        severity=severity,
        source_label=source_label,
        issues=issues,
        strict=strict,
        initial_closure_source=ex_proj_map if isinstance(ex_proj_map, Mapping) else None,
    )

    sp_bucket_ov = clean_bucket_ov.get("spaces")
    if sp_bucket_ov:
        valid_sp_ov: dict[str, MutableJsonObject] = {}
        dropped_any_sp_ov = False
        for tgt_d_sp, sp_map in sp_bucket_ov.items():
            if tgt_d_sp == "core":
                issues.append(
                    ValidationIssue(
                        severity=severity,
                        source_label=source_label,
                        json_pointer=ctb_join_pointer("/spaces", tgt_d_sp),
                        message="Project override cannot define or modify 'core/*' spaces.",
                    )
                )
                dropped_any_sp_ov = True
                continue
            kept_d_sp: MutableJsonObject = {}
            for sp_k, sp_v in sp_map.items():
                sp_ptr = ctb_join_pointer(ctb_join_pointer("/spaces", tgt_d_sp), sp_k)
                sp_sub_name = sp_k.split("/", 1)[-1] if "/" in sp_k else sp_k
                if "/" in sp_k and sp_k.split("/", 1)[0] != tgt_d_sp:
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=sp_ptr,
                            message=f"Space key '{sp_k}' does not match bucket owner '{tgt_d_sp}'.",
                        )
                    )
                    dropped_any_sp_ov = True
                    continue
                if _ctb_validate_owner_space_spec_entry(
                    sp_sub_name, sp_v, sp_ptr, owner="project", forbid_readonly=True,
                    severity=severity, source_label=source_label, issues=issues,
                ):
                    kept_d_sp[sp_k] = sp_v
                else:
                    dropped_any_sp_ov = True
            if kept_d_sp:
                valid_sp_ov[tgt_d_sp] = kept_d_sp
        if strict and dropped_any_sp_ov:
            clean_bucket_ov.pop("spaces", None)
        elif valid_sp_ov:
            clean_bucket_ov["spaces"] = valid_sp_ov
        else:
            clean_bucket_ov.pop("spaces", None)


@dataclass(frozen=True, slots=True)
class CtbCorePolicyCtx:
    """封裝 core 內建擴充點附加政策校驗之共享上下文（frozen/slots 不可變）。"""

    yscb_root: HostPath
    target_module: ModuleId
    donor_module: Optional[ModuleId]
    source_label: str
    strict: bool
    is_project_override: bool = False
    existing_merged: Optional[Mapping[str, JsonValue]] = None
    donor_root_override: Optional[HostPath] = None
    authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None


def ctb_validate_core_builtin_extras(
    ctx: CtbCorePolicyCtx,
    *,
    sanitized_points: Mapping[str, JsonValue],
    issues: list[ValidationIssue],
    donor_bucket_overrides: Optional[Mapping[str, Mapping[str, MutableJsonObject]]] = None,
) -> tuple[Mapping[str, JsonValue], Mapping[str, Mapping[str, MutableJsonObject]]]:
    """輸入策略上下文、初驗擴充點與桶覆寫 -> 對 core 校驗 uri_schemes、讀檔驗 locales 及攔截越權 spaces -> 回傳過濾後雙映射並記診斷。"""
    clean_bucket_ov: dict[str, dict[str, MutableJsonObject]] = (
        {pt: {dk: dict(dv) for dk, dv in dm.items()} for pt, dm in donor_bucket_overrides.items()}
        if donor_bucket_overrides
        else {}
    )
    if ctx.target_module != _CORE_TARGET_ID or (not sanitized_points and not clean_bucket_ov):
        return (sanitized_points, clean_bucket_ov)

    severity = ValidationSeverity.ERROR if ctx.strict else ValidationSeverity.WARNING
    out_points: dict[str, JsonValue] = dict(sanitized_points)

    _ctb_validate_core_uri_schemes_point(
        out_points,
        donor_module=ctx.donor_module,
        is_project_override=ctx.is_project_override,
        existing_merged=ctx.existing_merged,
        severity=severity,
        source_label=ctx.source_label,
        issues=issues,
    )
    _ctb_validate_core_gated_rules_point(
        out_points,
        is_project_override=ctx.is_project_override,
        existing_merged=ctx.existing_merged,
        severity=severity,
        source_label=ctx.source_label,
        issues=issues,
    )
    _ctb_validate_core_health_checks_point(
        out_points,
        donor_module=ctx.donor_module,
        severity=severity,
        source_label=ctx.source_label,
        issues=issues,
    )

    if ctx.donor_module is not None and "locales" in out_points:
        raw_loc_ptrs = out_points["locales"]
        if isinstance(raw_loc_ptrs, Mapping):
            str_ptrs = {k: v for k, v in raw_loc_ptrs.items() if type(k) is str and type(v) is str}
            donor_root = (
                ctx.donor_root_override
                if ctx.donor_root_override is not None
                else try_resolve_contained_subpath(ctx.yscb_root, ".modules", ctx.donor_module.value)
            )
            if donor_root is None:
                issues.append(
                    ValidationIssue(
                        severity=severity,
                        source_label=ctx.source_label,
                        json_pointer="/locales",
                        message=f"Donor module directory missing or unsafe for '{ctx.donor_module.value}'.",
                    )
                )
                if ctx.strict:
                    out_points.pop("locales", None)
            else:
                loc_issues = validate_locale_bundle(ctx.donor_module, donor_root, str_ptrs)
                if ctx.strict:
                    issues.extend(loc_issues)
                    if any(li.severity == ValidationSeverity.ERROR for li in loc_issues):
                        out_points.pop("locales", None)
                else:
                    for li in loc_issues:
                        issues.append(
                            ValidationIssue(
                                severity=ValidationSeverity.WARNING,
                                source_label=li.source_label,
                                json_pointer=li.json_pointer,
                                message=li.message,
                                suggestion=li.suggestion,
                            )
                        )
    if ctx.donor_module is not None and ctx.donor_module != _CORE_TARGET_ID and "spaces" in out_points:
        donor_auth_schemes = (
            ctx.authorized_readonly_schemes.get(ctx.donor_module.value, frozenset())
            if ctx.authorized_readonly_schemes is not None
            else frozenset()
        )
        _ctb_filter_owner_spaces_point(
            out_points,
            owner=ctx.donor_module.value,
            severity=severity,
            source_label=ctx.source_label,
            issues=issues,
            strict=ctx.strict,
            authorized_schemes=donor_auth_schemes,
        )
    elif ctx.is_project_override:
        _ctb_validate_core_project_overrides(
            out_points,
            clean_bucket_ov,
            yscb_root=ctx.yscb_root,
            existing_merged=ctx.existing_merged,
            severity=severity,
            source_label=ctx.source_label,
            strict=ctx.strict,
            issues=issues,
        )

    return (out_points, clean_bucket_ov)
