"""職責:CLI多層安全策略快照、點分組態展開與Fail-Closed損毀偵測;不管路由與輸出渲染。
信任:磁碟JSON組態與環境變數皆不可信,任一層型別或正則損毀立即收緊為Fail-Closed。
並發:純唯讀無狀態查詢函式與凍結/slots快照物件。
"""

from __future__ import annotations

import os
import re
from typing import Final, Mapping, Optional

from core.execution.runtime import CORE_MODULE_ID, MODULES_DIRNAME
from core.filesystem.fs import read_json_dict, try_resolve_contained_subpath
from core.foundation import HostPath, JsonObject, JsonValue, ModuleId, MutableJsonObject, YscbError
import core.metadata.config as _cfg
import core.metadata.contributes as _ctb

TRUTHY_ENV_VALUES: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})
_SECURITY_BOOL_KEYS: Final[tuple[str, ...]] = (
    "allow_noninteractive_approve",
    "ci_approve_gated",
    "allow_contributed_gated_rules",
)


def lookup_env_case_insensitive(env_map: Mapping[str, str], key: str) -> str:
    """入環境映射與目標鍵名 -> 先精確查找再不分大小寫掃描並修剪首尾空白（無I/O） -> 回字串或空字串。"""
    direct = env_map.get(key)
    if direct is not None:
        return direct.strip()
    upper_target = key.upper()
    for k, v in env_map.items():
        if k.upper() == upper_target:
            return v.strip()
    return ""


class CliSecurityPolicySnapshot:
    """CLI安全閘門組態快照；封裝擴充Agent環境前綴、非互動審批開關、CI閘控、正則白名單、損毀旗標與已載入core/host組態字典。"""

    __slots__ = (
        "agent_env_prefixes",
        "allow_contributed_gated_rules",
        "allow_noninteractive_approve",
        "ci_approve_gated",
        "corrupt_security_config",
        "core_doc",
        "gated_allow_patterns",
        "host_doc",
        "hloc_doc",
        "host_corrupt",
    )

    def __init__(
        self,
        agent_env_prefixes: tuple[str, ...] = (),
        allow_noninteractive_approve: bool = True,
        ci_approve_gated: bool = False,
        corrupt_security_config: bool = False,
        core_doc: Optional[Mapping[str, JsonValue]] = None,
        allow_contributed_gated_rules: bool = True,
        gated_allow_patterns: tuple[str, ...] = (),
        host_doc: Optional[Mapping[str, JsonValue]] = None,
        hloc_doc: Optional[Mapping[str, JsonValue]] = None,
        host_corrupt: bool = False,
    ) -> None:
        """入擴充前綴元組、安全布林旗標、白名單正則元組與預載core/host組態 -> 保存CLI安全策略欄位供呼叫者偵測、漂移檢查與4x3閘門複用 -> 回None。"""
        self.agent_env_prefixes = agent_env_prefixes
        self.allow_noninteractive_approve = allow_noninteractive_approve
        self.ci_approve_gated = ci_approve_gated
        self.corrupt_security_config = corrupt_security_config
        self.core_doc = core_doc
        self.allow_contributed_gated_rules = allow_contributed_gated_rules
        self.gated_allow_patterns = gated_allow_patterns
        self.host_doc = host_doc
        self.hloc_doc = hloc_doc
        self.host_corrupt = host_corrupt


class CoreDocLocaleView:
    """提供 parse_locale_chain_tokens 唯讀查值介面之輕量 core 組態視圖，避免觸發 ConfigStore 載入。"""

    __slots__ = ("_doc",)

    def __init__(self, core_doc: Mapping[str, JsonValue]) -> None:
        self._doc = core_doc

    def get_module_value(self, _mod_id: ModuleId, key: str, default: JsonValue = None) -> JsonValue:
        """入模組ID、鍵與預設值 -> 依點分鍵查 core_doc -> 回對應值或預設值。"""
        return lookup_dotted_config_key(self._doc, key, default)


def deep_merge_plain_json_objects(
    base: Mapping[str, JsonValue],
    overlay: Mapping[str, JsonValue],
) -> MutableJsonObject:
    """入基底與覆寫字典 -> 遞迴合併巢狀物件（其餘型別直接覆寫） -> 回新 MutableJsonObject。"""
    out: MutableJsonObject = {k: v for k, v in base.items()}
    for k, v in overlay.items():
        prev = out.get(k)
        if isinstance(prev, Mapping) and isinstance(v, Mapping):
            out[k] = deep_merge_plain_json_objects(prev, v)
        else:
            out[k] = v
    return out


def _expand_dotted_core_layer(doc: Optional[Mapping[str, JsonValue]]) -> MutableJsonObject:
    """入單層組態字典 -> 依 ConfigStore 語意先拷貝非點號鍵再展開點號鍵（衝突保留字面鍵） -> 回 MutableJsonObject。"""
    if not doc:
        return {}
    out: MutableJsonObject = {}
    dotted_items: list[tuple[str, tuple[str, ...], JsonValue]] = []
    for k, v in doc.items():
        if "." in k:
            parts = tuple(k.split("."))
            if all(bool(p) for p in parts):
                dotted_items.append((k, parts, v))
                continue
        out[k] = dict(v) if isinstance(v, Mapping) else v
    for raw_k, parts, val in dotted_items:
        cur: MutableJsonObject = out
        conflict = False
        for seg in parts[:-1]:
            existing = cur.get(seg)
            if existing is None and seg not in cur:
                nxt: MutableJsonObject = {}
                cur[seg] = nxt
                cur = nxt
            elif isinstance(existing, dict):
                cur = existing
            else:
                conflict = True
                break
        if conflict:
            out[raw_k] = val
        else:
            leaf = parts[-1]
            existing_leaf = cur.get(leaf)
            if isinstance(existing_leaf, dict) and isinstance(val, Mapping):
                cur[leaf] = deep_merge_plain_json_objects(existing_leaf, val)
            else:
                cur[leaf] = val
    return out


def lookup_dotted_config_key(
    doc: Mapping[str, JsonValue],
    dotted_key: str,
    default: JsonValue = None,
) -> JsonValue:
    """入已合併組態字典與點分鍵 -> 依ConfigStore順序先查巢狀路徑再查字面鍵 -> 回JsonValue或預設值。"""
    parts = dotted_key.split(".")
    if len(parts) > 1:
        cur: JsonValue = doc
        found = True
        for seg in parts:
            if isinstance(cur, Mapping) and seg in cur:
                cur = cur[seg]
            else:
                found = False
                break
        if found:
            return cur
    return doc[dotted_key] if dotted_key in doc else default


def _layer_has_corrupt_security_bools(layer_doc: Optional[Mapping[str, JsonValue]]) -> bool:
    """入選配組態層字典 -> 檢查三項 security 布林鍵（巢狀與字面點分雙查），缺失合法、顯式 null 或非 bool 判損毀 -> 回 bool。"""
    if not isinstance(layer_doc, Mapping):
        return False
    sec_map: Optional[Mapping[str, JsonValue]] = None
    if "security" in layer_doc:
        sec_v = layer_doc["security"]
        if not isinstance(sec_v, Mapping):
            return True
        sec_map = sec_v
    for key in _SECURITY_BOOL_KEYS:
        if sec_map is not None and key in sec_map and type(sec_map[key]) is not bool:
            return True
        dotted_k = f"security.{key}"
        if dotted_k in layer_doc and type(layer_doc[dotted_k]) is not bool:
            return True
    return False


def _extract_layer_security_prefixes(layer_doc: Optional[Mapping[str, JsonValue]]) -> tuple[bool, Optional[tuple[str, ...]]]:
    """入選配組態層字典 -> 檢查security區段型別並提取非空agent_env_prefixes字串元組 -> 回(是否損毀, 前綴元組或None)。"""
    if not isinstance(layer_doc, Mapping):
        return (False, None)
    has_sec_invalid = False
    cand_val: JsonValue = None
    has_cand = False
    if "security" in layer_doc:
        sec_v = layer_doc["security"]
        if isinstance(sec_v, Mapping):
            if "agent_env_prefixes" in sec_v:
                nested_v = sec_v["agent_env_prefixes"]
                if not isinstance(nested_v, list) or any(type(x) is not str for x in nested_v):
                    has_sec_invalid = True
                cand_val = nested_v
                has_cand = True
        else:
            has_sec_invalid = True
    if "security.agent_env_prefixes" in layer_doc:
        cand_val = layer_doc["security.agent_env_prefixes"]
        has_cand = True
    if not has_cand:
        return (has_sec_invalid, None)
    if not isinstance(cand_val, list) or any(type(x) is not str for x in cand_val):
        return (True, None)
    return (has_sec_invalid, tuple(x.strip() for x in cand_val if x.strip()))


def read_optional_core_layer_doc(yscb_root: Optional[HostPath], *parts: str) -> tuple[bool, Optional[JsonObject]]:
    """入選配yscb_root與子路徑片段 -> 無連結解析並讀取core組態層JSON物件，攔截損毀標記 -> 回(是否損毀, JsonObject或None)。"""
    if yscb_root is None:
        return (False, None)
    hp = try_resolve_contained_subpath(yscb_root, *parts)
    if hp is None:
        return (True, None)
    if not os.path.lexists(str(hp)):
        return (False, None)
    doc = read_json_dict(hp)
    if doc is None:
        return (True, None)
    return (False, doc)


def _extract_layer_gated_allow_patterns(layer_doc: Optional[Mapping[str, JsonValue]]) -> tuple[bool, tuple[str, ...]]:
    """入選配組態層字典 -> 擷取並編譯校驗security.gated_allow_patterns非空正則清單 -> 回(是否損毀, 正則字串元組)。"""
    if not isinstance(layer_doc, Mapping):
        return (False, ())
    raw_cands: list[JsonValue] = []
    if "security" in layer_doc:
        sec_v = layer_doc["security"]
        if isinstance(sec_v, Mapping):
            if "gated_allow_patterns" in sec_v:
                raw_cands.append(sec_v["gated_allow_patterns"])
        else:
            return (True, ())
    if "security.gated_allow_patterns" in layer_doc:
        raw_cands.append(layer_doc["security.gated_allow_patterns"])
    if not raw_cands:
        return (False, ())
    last_cleaned: tuple[str, ...] = ()
    for cand_val in raw_cands:
        if not isinstance(cand_val, list):
            return (True, ())
        cleaned: list[str] = []
        for raw_p in cand_val:
            if type(raw_p) is not str or not raw_p.strip():
                return (True, ())
            pat = raw_p.strip()
            try:
                _ = re.compile(pat)
            except re.error:
                return (True, ())
            cleaned.append(pat)
        last_cleaned = tuple(cleaned)
    return (False, last_cleaned)


def load_cli_security_policy(
    store: Optional[_cfg.ConfigStore],
    env_map: Mapping[str, str],
    *,
    host_dir: Optional[HostPath] = None,
    yscb_root: Optional[HostPath] = None,
) -> CliSecurityPolicySnapshot:
    """入選配ConfigStore、環境映射與雙根路徑 -> 合併多層組態與環境覆寫解析安全策略，遇損毀時採Fail-Closed收緊權限 -> 回CliSecurityPolicySnapshot。"""
    env_ci_approve = lookup_env_case_insensitive(env_map, "YSCB_CI_APPROVE_GATED").lower() in TRUTHY_ENV_VALUES
    proj_err, proj_doc = read_optional_core_layer_doc(yscb_root, "config", "core", "config.project.json")
    loc_err, loc_doc = read_optional_core_layer_doc(yscb_root, "config.local", "core", "config.local.json")
    proj_bad, proj_pfxs = _extract_layer_security_prefixes(proj_doc)
    loc_bad, loc_pfxs = _extract_layer_security_prefixes(loc_doc)
    fallback_pfxs: tuple[str, ...] = (
        loc_pfxs if loc_pfxs is not None else (proj_pfxs if proj_pfxs is not None else ())
    )
    host_err, host_doc = read_optional_core_layer_doc(host_dir, "yscb.config.json")
    hloc_err, hloc_doc = read_optional_core_layer_doc(host_dir, "yscb.config.local.json")
    host_corrupt = host_err or hloc_err
    any_layer_corrupt = (
        host_corrupt
        or proj_err
        or loc_err
        or proj_bad
        or loc_bad
        or _layer_has_corrupt_security_bools(proj_doc)
        or _layer_has_corrupt_security_bools(loc_doc)
    )

    merged_allow_pats: list[str] = []
    seen_pats: set[str] = set()
    for l_doc in (host_doc, hloc_doc, proj_doc, loc_doc):
        pat_bad, l_pats = _extract_layer_gated_allow_patterns(l_doc)
        if pat_bad:
            any_layer_corrupt = True
        for p_str in l_pats:
            if p_str not in seen_pats:
                seen_pats.add(p_str)
                merged_allow_pats.append(p_str)

    core_schema_hp = (
        try_resolve_contained_subpath(yscb_root, MODULES_DIRNAME, CORE_MODULE_ID.value, "config.schema.json")
        if yscb_root is not None
        else None
    )
    has_core_schema = core_schema_hp is not None and os.path.lexists(str(core_schema_hp))
    if store is None and (not has_core_schema or host_dir is None or yscb_root is None):
        if proj_err or loc_err:
            return CliSecurityPolicySnapshot(
                fallback_pfxs, False, False, True, None, False, (), host_doc, hloc_doc, host_corrupt
            )
        core_doc: Mapping[str, JsonValue] = deep_merge_plain_json_objects(
            _expand_dotted_core_layer(proj_doc),
            _expand_dotted_core_layer(loc_doc),
        )
    else:
        try:
            eff_store = store if store is not None else _cfg.ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
            core_doc = eff_store.get_module_dict(CORE_MODULE_ID)
        except (OSError, ValueError, YscbError):
            return CliSecurityPolicySnapshot(
                fallback_pfxs, False, False, True, None, False, (), host_doc, hloc_doc, host_corrupt
            )

    if "security" in core_doc and not isinstance(core_doc["security"], Mapping):
        return CliSecurityPolicySnapshot(
            fallback_pfxs, False, False, True, core_doc, False, (), host_doc, hloc_doc, host_corrupt
        )
    sec_map = core_doc["security"] if isinstance(core_doc.get("security"), Mapping) else {}
    raw_pfxs = lookup_dotted_config_key(core_doc, "security.agent_env_prefixes", None)
    raw_allow = lookup_dotted_config_key(core_doc, "security.allow_noninteractive_approve", True)
    raw_allow_ctb = lookup_dotted_config_key(core_doc, "security.allow_contributed_gated_rules", True)
    if type(raw_allow) is not bool or type(raw_allow_ctb) is not bool:
        any_layer_corrupt = True
    if not merged_allow_pats:
        core_pat_bad, core_pats = _extract_layer_gated_allow_patterns(core_doc)
        if core_pat_bad:
            any_layer_corrupt = True
        merged_allow_pats.extend(p for p in core_pats if p not in seen_pats)
    has_explicit_ci_cfg = "ci_approve_gated" in sec_map or "security.ci_approve_gated" in core_doc
    raw_ci = lookup_dotted_config_key(core_doc, "security.ci_approve_gated", None)
    if (has_explicit_ci_cfg or raw_ci is not None) and type(raw_ci) is not bool:
        any_layer_corrupt = True

    if isinstance(raw_pfxs, list):
        if any(type(x) is not str for x in raw_pfxs):
            any_layer_corrupt = True
            pfxs = fallback_pfxs
        else:
            pfxs = tuple(x.strip() for x in raw_pfxs if x.strip())
    elif raw_pfxs is None:
        pfxs = fallback_pfxs
    else:
        any_layer_corrupt = True
        pfxs = fallback_pfxs

    if any_layer_corrupt:
        return CliSecurityPolicySnapshot(
            pfxs, False, False, True, core_doc, False, (), host_doc, hloc_doc, host_corrupt
        )
    allow_ni = raw_allow if type(raw_allow) is bool else False
    allow_ctb = raw_allow_ctb if type(raw_allow_ctb) is bool else False
    if has_explicit_ci_cfg or raw_ci is not None:
        ci_ok = True if raw_ci is True else False
    else:
        ci_ok = env_ci_approve
    return CliSecurityPolicySnapshot(
        pfxs, allow_ni, ci_ok, False, core_doc, allow_ctb, tuple(merged_allow_pats), host_doc, hloc_doc, host_corrupt
    )


def resolve_effective_gated_allow_patterns(
    yscb_root: HostPath,
    host_dir: HostPath,
    sec_policy: CliSecurityPolicySnapshot,
) -> tuple[str, ...]:
    """入雙根路徑與安全策略快照 -> 合併config正則與已安裝啟用模組之gated_allow_rules（損毀時Fail-Closed略過） -> 回正則字串元組。"""
    if sec_policy.corrupt_security_config:
        return ()
    patterns: list[str] = list(sec_policy.gated_allow_patterns)
    seen: set[str] = set(patterns)
    if not sec_policy.allow_contributed_gated_rules:
        return tuple(patterns)
    ctb_err, _ = read_optional_core_layer_doc(yscb_root, "config", "core", "contribute.json")
    if ctb_err:
        return tuple(patterns)
    try:
        host_err_m, host_doc_m = read_optional_core_layer_doc(host_dir, "yscb.config.json")
        if host_err_m:
            return tuple(patterns)
        allowed_mods: Optional[frozenset[str]] = None
        if isinstance(host_doc_m, Mapping):
            raw_im = host_doc_m.get("installed_modules")
            if isinstance(raw_im, Mapping):
                allowed_mods = frozenset(
                    {str(k) for k, v in raw_im.items() if type(k) is str and isinstance(v, Mapping)}
                    | {CORE_MODULE_ID.value}
                )
            else:
                allowed_mods = frozenset({CORE_MODULE_ID.value})
        manifests_map = _ctb.discover_installed_manifests_map(yscb_root)
        if allowed_mods is not None:
            manifests_map = {mid: mf for mid, mf in manifests_map.items() if mid.value in allowed_mods}
        agg = _ctb.ContributesAggregator(
            yscb_root=yscb_root,
            manifests=tuple(manifests_map.values()),
            live_specs={CORE_MODULE_ID: _ctb.core_builtin_extension_points()},
        )
        core_agg = agg.aggregate(CORE_MODULE_ID, strict=False)
    except (OSError, ValueError, YscbError):
        return tuple(patterns)
    raw_rules = core_agg.raw_merged.get("gated_allow_rules")
    if isinstance(raw_rules, Mapping):
        for rule_key in sorted(raw_rules.keys()):
            rule_obj = raw_rules[rule_key]
            if not isinstance(rule_obj, Mapping):
                continue
            if rule_obj.get("enabled", True) is not True:
                continue
            raw_pat = rule_obj.get("pattern")
            if type(raw_pat) is not str or not raw_pat.strip():
                continue
            clean_pat = raw_pat.strip()
            if clean_pat in seen:
                continue
            try:
                _ = re.compile(clean_pat)
            except re.error:
                continue
            seen.add(clean_pat)
            patterns.append(clean_pat)
    return tuple(patterns)
