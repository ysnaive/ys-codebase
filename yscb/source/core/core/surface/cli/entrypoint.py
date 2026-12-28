"""職責邊界：統一負責CLI零匯入靜態路由、4x3安全審批閘門、雙軌JSON/人類可讀輸出、剖析器掛載、3+1飛行日誌寫入與12小時背景更新提示。
信任等級：命令列argv、環境變數與標準流皆視為不可信外部輸入，經HostPath邊界驗證、機密遮罩與組態損毀防降級保護。
並發與I/O：單次CLI調用主執行緒串行協調內核會話，SIGINT交由取消權杖優雅中斷，飛行日誌與更新快取採無連結限額原子I/O。
"""

from __future__ import annotations

from datetime import datetime, timezone
import io
import errno
import stat
import json
import os
import re
import signal
import sys
import threading
import time
from typing import Callable, ClassVar, Final, Mapping, Optional, Sequence

from core.execution.rpc import read_daemon_endpoint_file
from core.execution.runtime import (
    CORE_MODULE_ID,
    CallPropagationContext,
    CallerSurface,
    ClientRoutingPolicy,
    DEFAULT_CACHE_DIRNAME,
    ExitCodeProvider,
    InvokeRequest,
    MODULES_DIRNAME,
    SecurityTier,
    TaskOutcome,
    format_output,
    sanitize_caller_env,
)
from core.filesystem.fs import (
    IGNORED_FS_PREFIXES,
    has_symlink_raw_path,
    is_atomic_staging_filename,
    is_symlink_or_reparse,
    read_json_dict,
    resolve_contained_subpath,
    try_resolve_contained_subpath,
)
import core.foundation as _fnd
from core.foundation import (
    CancellationToken,
    DataclassCodec,
    ErrorCode,
    ErrorDetail,
    HostPath,
    IS_WINDOWS,
    JsonObject,
    JsonValue,
    LogLevel,
    ModuleId,
    MutableJsonObject,
    SemVer4,
    YscbError,
    guard_standard_streams,
    require_pure_bool,
    require_pure_int,
    safe_exception_summary,
)
import core.metadata.config as _cfg
import core.metadata.contributes as _ctb
from core.surface.cli.approval import ApprovalTokenStore, evaluate_security_gate
from core.surface.cli.caller_mode import (
    CallerEnvironment,
    CallerMode,
    CliInputStream,
    CliOutputStream,
    detect_caller_environment,
)
from core.surface.cli.fast_session import (
    CliKernelFactoryFn,
    CliKernelSession,
    FastHotCliSession,
    wrap_fast_hot_cli_factory,
)
from core.surface.cli.help_renderer import HelpRenderer
from core.surface.cli.index import (
    IndexedTaskEntry,
    ModuleTasksIndex,
    WorkspaceTasksIndexCache,
    cli_load_index_for_argv,
)
from core.surface.cli.parser import (
    CliRouteKind,
    build_cli_command_tree,
    extract_contextual_global_flags,
    format_canonical_cli_command,
    resolve_cli_invocation_with_tree,
)
from core.surface.cli.progress import CliProgressRenderer, stream_is_tty

CLI_DEFAULT_PROVIDER_URL: Final[str] = "https://raw.githubusercontent.com/ysnaive/ys-codebase/releases"
CLI_DEFAULT_SELF_UPDATE_URL: Final[str] = "https://raw.githubusercontent.com/ysnaive/ys-codebase/releases/yscb.py"
CORE_BOOTSTRAP_PROTOCOL_VERSION: Final[int] = 2
_TRUTHY_ENV_VALUES: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})
_DRIFT_NOTICE_SUPPRESSED_TASKS: Final[frozenset[str]] = frozenset(
    {"core.restore", "core.reload", "core.rollback", "core.status", "core.doctor"}
)
_UPDATE_CHECK_THROTTLE_SEC: Final[float] = 12 * 3600.0
_CLI_CANCEL_SIGNALS: Final[tuple[int, ...]] = (
    (int(signal.SIGINT), int(signal.SIGTERM), int(signal.SIGBREAK))
    if IS_WINDOWS
    else (int(signal.SIGINT), int(signal.SIGTERM))
)


class _CliKernelRegistry:
    """保存組裝根注入之CLI內核會話工廠與內建任務索引回呼之執行緒安全註冊表；以類別級_LOCK保護。"""

    _LOCK: ClassVar[threading.Lock] = threading.Lock()
    _FACTORY: ClassVar[Optional[CliKernelFactoryFn]] = None
    _BUILTIN_INDICES_FN: ClassVar[Optional[Callable[[], Sequence[ModuleTasksIndex]]]] = None

    @classmethod
    def register(
        cls,
        factory: Optional[CliKernelFactoryFn],
        *,
        builtin_indices_fn: Optional[Callable[[], Sequence[ModuleTasksIndex]]] = None,
    ) -> None:
        """入選配factory與builtin_indices_fn -> 持_LOCK更新或清除全域CLI內核工廠與內建索引提供者 -> 回None。"""
        with cls._LOCK:
            cls._FACTORY = factory
            if builtin_indices_fn is not None or factory is None:
                cls._BUILTIN_INDICES_FN = builtin_indices_fn

    @classmethod
    def get_factory(cls) -> Optional[CliKernelFactoryFn]:
        """入cls -> 持_LOCK讀取目前已註冊之CLI內核會話工廠函式 -> 回CliKernelFactoryFn或None。"""
        with cls._LOCK:
            return cls._FACTORY

    @classmethod
    def get_builtin_indices(cls) -> tuple[ModuleTasksIndex, ...]:
        """入cls -> 持_LOCK呼叫內建索引回呼並凍結為元組，未註冊時回空元組 -> 回ModuleTasksIndex元組。"""
        with cls._LOCK:
            fn = cls._BUILTIN_INDICES_FN
        if fn is None:
            return ()
        return tuple(fn())


def register_cli_kernel_factory(
    factory: Optional[CliKernelFactoryFn],
    *,
    builtin_indices_fn: Optional[Callable[[], Sequence[ModuleTasksIndex]]] = None,
) -> None:
    """入選配factory與builtin_indices_fn -> 寫入_CliKernelRegistry供啟動器接線 -> 回None。"""
    _CliKernelRegistry.register(factory, builtin_indices_fn=builtin_indices_fn)


def _lookup_env_case_insensitive(env_map: Mapping[str, str], key: str) -> str:
    """入環境映射與目標鍵名 -> 先精確查找再不分大小寫掃描並修剪首尾空白（無I/O） -> 回字串或空字串。"""
    direct = env_map.get(key)
    if direct is not None:
        return direct.strip()
    upper_target = key.upper()
    for k, v in env_map.items():
        if k.upper() == upper_target:
            return v.strip()
    return ""


class _CliSecurityPolicySnapshot:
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


class _CoreDocLocaleView:
    """提供 parse_locale_chain_tokens 唯讀查值介面之輕量 core 組態視圖，避免觸發 ConfigStore 載入。"""
    __slots__ = ("_doc",)

    def __init__(self, core_doc: Mapping[str, JsonValue]) -> None:
        self._doc = core_doc

    def get_module_value(self, _mod_id: ModuleId, key: str, default: JsonValue = None) -> JsonValue:
        """入模組ID、鍵與預設值 -> 依點分鍵查 core_doc -> 回對應值或預設值。"""
        return _lookup_dotted_config_key(self._doc, key, default)


def _deep_merge_plain_json_objects(
    base: Mapping[str, JsonValue],
    overlay: Mapping[str, JsonValue],
) -> MutableJsonObject:
    """入基底與覆寫字典 -> 遞迴合併巢狀物件（其餘型別直接覆寫） -> 回新 MutableJsonObject。"""
    out: MutableJsonObject = {k: v for k, v in base.items()}
    for k, v in overlay.items():
        prev = out.get(k)
        if isinstance(prev, Mapping) and isinstance(v, Mapping):
            out[k] = _deep_merge_plain_json_objects(prev, v)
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
                cur[leaf] = _deep_merge_plain_json_objects(existing_leaf, val)
            else:
                cur[leaf] = val
    return out


def _lookup_dotted_config_key(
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


_SECURITY_BOOL_KEYS: Final[tuple[str, ...]] = (
    "allow_noninteractive_approve",
    "ci_approve_gated",
    "allow_contributed_gated_rules",
)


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


def _read_optional_core_layer_doc(yscb_root: Optional[HostPath], *parts: str) -> tuple[bool, Optional[JsonObject]]:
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


def _load_cli_security_policy(
    store: Optional[_cfg.ConfigStore],
    env_map: Mapping[str, str],
    *,
    host_dir: Optional[HostPath] = None,
    yscb_root: Optional[HostPath] = None,
) -> _CliSecurityPolicySnapshot:
    """入選配ConfigStore、環境映射與雙根路徑 -> 合併多層組態與環境覆寫解析安全策略，遇損毀時採Fail-Closed收緊權限 -> 回_CliSecurityPolicySnapshot。"""
    env_ci_approve = _lookup_env_case_insensitive(env_map, "YSCB_CI_APPROVE_GATED").lower() in _TRUTHY_ENV_VALUES
    proj_err, proj_doc = _read_optional_core_layer_doc(yscb_root, "config", "core", "config.project.json")
    loc_err, loc_doc = _read_optional_core_layer_doc(yscb_root, "config.local", "core", "config.local.json")
    proj_bad, proj_pfxs = _extract_layer_security_prefixes(proj_doc)
    loc_bad, loc_pfxs = _extract_layer_security_prefixes(loc_doc)
    fallback_pfxs: tuple[str, ...] = (
        loc_pfxs if loc_pfxs is not None else (proj_pfxs if proj_pfxs is not None else ())
    )
    host_err, host_doc = _read_optional_core_layer_doc(host_dir, "yscb.config.json")
    hloc_err, hloc_doc = _read_optional_core_layer_doc(host_dir, "yscb.config.local.json")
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
            return _CliSecurityPolicySnapshot(
                fallback_pfxs, False, False, True, None, False, (), host_doc, hloc_doc, host_corrupt
            )
        core_doc: Mapping[str, JsonValue] = _deep_merge_plain_json_objects(
            _expand_dotted_core_layer(proj_doc),
            _expand_dotted_core_layer(loc_doc),
        )
    else:
        try:
            eff_store = store if store is not None else _cfg.ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
            core_doc = eff_store.get_module_dict(CORE_MODULE_ID)
        except (OSError, ValueError, YscbError):
            return _CliSecurityPolicySnapshot(
                fallback_pfxs, False, False, True, None, False, (), host_doc, hloc_doc, host_corrupt
            )

    if "security" in core_doc and not isinstance(core_doc["security"], Mapping):
        return _CliSecurityPolicySnapshot(
            fallback_pfxs, False, False, True, core_doc, False, (), host_doc, hloc_doc, host_corrupt
        )
    sec_map = core_doc["security"] if isinstance(core_doc.get("security"), Mapping) else {}
    raw_pfxs = _lookup_dotted_config_key(core_doc, "security.agent_env_prefixes", None)
    raw_allow = _lookup_dotted_config_key(core_doc, "security.allow_noninteractive_approve", True)
    raw_allow_ctb = _lookup_dotted_config_key(core_doc, "security.allow_contributed_gated_rules", True)
    if type(raw_allow) is not bool or type(raw_allow_ctb) is not bool:
        any_layer_corrupt = True
    if not merged_allow_pats:
        core_pat_bad, core_pats = _extract_layer_gated_allow_patterns(core_doc)
        if core_pat_bad:
            any_layer_corrupt = True
        merged_allow_pats.extend(p for p in core_pats if p not in seen_pats)
    has_explicit_ci_cfg = "ci_approve_gated" in sec_map or "security.ci_approve_gated" in core_doc
    raw_ci = _lookup_dotted_config_key(core_doc, "security.ci_approve_gated", None)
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
        return _CliSecurityPolicySnapshot(
            pfxs, False, False, True, core_doc, False, (), host_doc, hloc_doc, host_corrupt
        )
    allow_ni = raw_allow if type(raw_allow) is bool else False
    allow_ctb = raw_allow_ctb if type(raw_allow_ctb) is bool else False
    if has_explicit_ci_cfg or raw_ci is not None:
        ci_ok = True if raw_ci is True else False
    else:
        ci_ok = env_ci_approve
    return _CliSecurityPolicySnapshot(
        pfxs, allow_ni, ci_ok, False, core_doc, allow_ctb, tuple(merged_allow_pats), host_doc, hloc_doc, host_corrupt
    )


def _resolve_effective_gated_allow_patterns(
    yscb_root: HostPath,
    host_dir: HostPath,
    sec_policy: _CliSecurityPolicySnapshot,
) -> tuple[str, ...]:
    """入雙根路徑與安全策略快照 -> 合併config正則與已安裝啟用模組之gated_allow_rules（損毀時Fail-Closed略過） -> 回正則字串元組。"""
    if sec_policy.corrupt_security_config:
        return ()
    patterns: list[str] = list(sec_policy.gated_allow_patterns)
    seen: set[str] = set(patterns)
    if not sec_policy.allow_contributed_gated_rules:
        return tuple(patterns)
    ctb_err, _ = _read_optional_core_layer_doc(yscb_root, "config", "core", "contribute.json")
    if ctb_err:
        return tuple(patterns)
    try:
        host_err_m, host_doc_m = _read_optional_core_layer_doc(host_dir, "yscb.config.json")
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


def _map_error_exit_code(code: ErrorCode) -> int:
    """入ErrorCode -> 將取消映射130、驗證失敗映射2、權限閘控映射4、未找到任務映射3、逾時映射124、其餘映射1（無I/O） -> 回標準CLI退出碼int。"""
    if code == ErrorCode.TASK_CANCELLED:
        return 130
    if code == ErrorCode.CODEC_VALIDATION_FAILED:
        return 2
    if code in (ErrorCode.SECURITY_GATED, ErrorCode.ACCESS_DENIED, ErrorCode.TTY_REQUIRED):
        return 4
    if code == ErrorCode.TASK_NOT_FOUND:
        return 3
    if code == ErrorCode.TASK_TIMEOUT:
        return 124
    return 1


def _is_broken_pipe_os_error(exc: OSError) -> bool:
    """入OSError -> 判定是否屬下游管道關閉引發之BrokenPipeError、EPIPE或Windows EINVAL -> 回bool。"""
    if isinstance(exc, BrokenPipeError):
        return True
    return exc.errno == errno.EPIPE or (os.name == "nt" and exc.errno == errno.EINVAL)


def _silence_closed_pipe_stream(stream: CliOutputStream) -> None:
    """入輸出流物件 -> 若底層fd為真實OS管道則dup2導向devnull並排空Python緩衝區，防Py_FinalizeEx二次崩潰 -> 回None。"""
    if not isinstance(stream, io.IOBase):
        return
    try:
        fd = stream.fileno()
        if type(fd) is not int or fd < 0 or os.isatty(fd):
            return
        if not stat.S_ISFIFO(os.fstat(fd).st_mode):
            return
        devnull_fd = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull_fd, fd)
        finally:
            os.close(devnull_fd)
        stream.flush()
    except (AttributeError, io.UnsupportedOperation, OSError, ValueError):
        return


def _safe_write_cli_stream(stream: CliOutputStream, text: str) -> None:
    """入CLI輸出流與字串 -> 寫入並沖刷緩衝，攔截下游管道關閉錯誤並導向devnull排空殘留緩衝 -> 回None。"""
    if not text:
        return
    try:
        stream.write(text)
        stream.flush()
    except OSError as exc:
        if _is_broken_pipe_os_error(exc):
            _silence_closed_pipe_stream(stream)
            return
        raise


def _write_json_outcome(stdout_stream: CliOutputStream, outcome: TaskOutcome[object]) -> None:
    """入stdout流與TaskOutcome -> 經DataclassCodec編碼並剔除內部展示欄位後安全輸出單行UTF-8 JSON -> 回None。"""
    raw = DataclassCodec.encode_object(outcome)
    encoded = {k: v for k, v in raw.items() if k not in ("rendered_text", "exit_code")}
    _safe_write_cli_stream(stdout_stream, json.dumps(encoded, ensure_ascii=False) + "\n")


def _fallback_decode_output(
    session: CliKernelSession,
    task_entry: IndexedTaskEntry,
    raw_value: JsonValue,
    *,
    render_human: bool,
) -> tuple[Optional[str], Optional[int]]:
    """入會話、任務索引項、原始JSON值與render_human -> 先委派會話展示解析，未命中再回退本地DTO解碼格式化 -> 回(文本或None, 退出碼或None)。"""
    try:
        resolved_txt, resolved_code = session.resolve_task_presentation(
            task_entry,
            raw_value,
            render_human=render_human,
        )
        if resolved_txt is not None or resolved_code is not None:
            return (resolved_txt, resolved_code)
    except (AttributeError, TypeError, ValueError, YscbError):
        pass

    if not render_human and not task_entry.custom_exit_code:
        return (None, 0)
    out_tp = session.resolve_task_output_type(task_entry.task_id)
    if out_tp is not None:
        try:
            typed_val = DataclassCodec.decode(out_tp, raw_value)
            if not render_human:
                code_only = (
                    require_pure_int(typed_val.exit_code(), "ExitCodeProvider.exit_code()", min_val=None, max_val=None)
                    if isinstance(typed_val, ExitCodeProvider)
                    else 0
                )
                return (None, code_only)
            txt, code = format_output(typed_val)
            return (txt, code if isinstance(typed_val, ExitCodeProvider) else 0)
        except (TypeError, ValueError, YscbError):
            pass
    return (None, None)


def _emit_human_outcome_diagnostics(
    outcome: TaskOutcome[JsonValue],
    stderr_stream: CliOutputStream,
) -> None:
    """入TaskOutcome與stderr->精簡輸出事件與清理診斷告警至stderr防靜默失敗->回None"""
    diag_lines: list[str] = []
    for ev in outcome.event_diagnostics:
        if ev.code == ErrorCode.DAEMON_UNAVAILABLE and ev.message.startswith("Deferred background_only subscriber "):
            continue
        src = f"{ev.source_task}: " if ev.source_task else ""
        diag_lines.append(f"[Event Diagnostic] [{ev.code.value}] {src}{ev.message}\n")
        if ev.remediation:
            diag_lines.append(f"  Hint: {ev.remediation}\n")
    for td in outcome.teardown_diagnostics:
        src = f"{td.source_task}: " if td.source_task else ""
        diag_lines.append(f"[Teardown Diagnostic] [{td.code.value}] {src}{td.message}\n")
        if td.remediation:
            diag_lines.append(f"  Hint: {td.remediation}\n")
    if diag_lines:
        for line in diag_lines:
            _safe_write_cli_stream(stderr_stream, line)


def _enrich_unknown_command_remediation(
    err_det: ErrorDetail,
    argv_tup: tuple[str, ...],
    host_dir: HostPath,
    yscb_root: HostPath,
) -> ErrorDetail:
    """入未知指令錯誤與雙根路徑->按需比對installed_modules缺失模組並補齊remediation->回ErrorDetail"""
    if err_det.code != ErrorCode.TASK_NOT_FOUND:
        return err_det
    host_err, host_doc = _read_optional_core_layer_doc(host_dir, "yscb.config.json")
    hloc_err, hloc_doc = _read_optional_core_layer_doc(host_dir, "yscb.config.local.json")
    drift = _detect_module_drift_fast(
        yscb_root,
        host_doc,
        hloc_doc,
        host_corrupt=bool(host_err or hloc_err),
    )
    missing = [item for item in drift if item.get("kind") == "missing" and type(item.get("module_id")) is str]
    if not missing:
        return err_det
    dd_idx = argv_tup.index("--") if "--" in argv_tup else len(argv_tup)
    first_cmd = next((tok for tok in argv_tup[:dd_idx] if tok and not tok.startswith("-")), None)
    matched = next((item for item in missing if item.get("module_id") == first_cmd), None)
    if matched is not None:
        mid = str(matched["module_id"])
        exp_v = str(matched.get("expected_version") or "")
        ver_note = f" ({exp_v})" if exp_v else ""
        remed = f"Module '{mid}' is declared in yscb.config.json{ver_note} but not materialized locally. Run 'python yscb.py restore' to sync."
    else:
        names = ", ".join(str(item["module_id"]) for item in missing[:4])
        extra = f" (+{len(missing) - 4} more)" if len(missing) > 4 else ""
        prefix = f"Missing module(s) declared in yscb.config.json: {names}{extra}. Run 'python yscb.py restore' to sync."
        remed = f"{prefix} {err_det.remediation}" if err_det.remediation else prefix
    return ErrorDetail(
        err_det.code,
        err_det.message,
        remediation=remed,
        source_task=err_det.source_task,
    )


def _render_human_outcome(
    outcome: TaskOutcome[JsonValue],
    task_entry: IndexedTaskEntry,
    session: CliKernelSession,
    stdout_stream: CliOutputStream,
    stderr_stream: CliOutputStream,
) -> int:
    """入TaskOutcome、任務項、會話與標準輸出錯誤流 -> 失敗印錯誤與補救建議至stderr，成功格式化人類文本至stdout -> 回最終退出碼int。"""
    _emit_human_outcome_diagnostics(outcome, stderr_stream)
    if not outcome.ok:
        err = outcome.error or ErrorDetail(ErrorCode.BUSINESS_FAILURE, "Task execution failed.")
        stderr_stream.write(f"Error [{err.code.value}]: {err.message}\n")
        if err.remediation:
            stderr_stream.write(f"Hint: {err.remediation}\n")
        stderr_stream.flush()
        return _map_error_exit_code(err.code)

    if outcome.rendered_text is not None:
        if outcome.rendered_text:
            stdout_stream.write(
                outcome.rendered_text if outcome.rendered_text.endswith("\n") else f"{outcome.rendered_text}\n"
            )
            stdout_stream.flush()
        return outcome.exit_code if outcome.exit_code is not None else 0

    if outcome.exit_code is not None:
        if not (task_entry.void_output and outcome.value == {}):
            txt, _unused_rc = format_output(outcome.value)
            if txt:
                stdout_stream.write(txt if txt.endswith("\n") else f"{txt}\n")
                stdout_stream.flush()
        return outcome.exit_code

    custom_txt, custom_code = _fallback_decode_output(
        session,
        task_entry,
        outcome.value,
        render_human=True,
    )
    if custom_txt is not None or custom_code is not None:
        if custom_txt:
            stdout_stream.write(custom_txt if custom_txt.endswith("\n") else f"{custom_txt}\n")
            stdout_stream.flush()
        return custom_code if custom_code is not None else 0

    if task_entry.custom_exit_code:
        stderr_stream.write(
            f"Error [{ErrorCode.BUSINESS_FAILURE.value}]: Task '{task_entry.task_id}' declared custom exit code but returned none.\n"
        )
        stderr_stream.flush()
        return 1

    if task_entry.void_output and outcome.value == {}:
        return 0

    txt, exit_code = format_output(outcome.value)
    if txt:
        stdout_stream.write(txt if txt.endswith("\n") else f"{txt}\n")
        stdout_stream.flush()
    return exit_code


def _now_utc_and_epoch_ms() -> tuple[str, int]:
    """無參 -> 擷取當前UTC ISO8601微秒字串與非負毫秒時間戳（無I/O） -> 回(str, int)元組。"""
    now_dt = datetime.now(timezone.utc)
    return (now_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), max(0, int(now_dt.timestamp() * 1000.0)))


def _is_initialized_workspace(host_dir: HostPath, yscb_root: HostPath) -> bool:
    """入host_dir與yscb_root -> 無連結檢查雙根目錄與yscb.config.json皆存在且非重解析點 -> 已初始化回True，否則回False。"""
    raw_host = str(host_dir)
    raw_root = str(yscb_root)
    if not os.path.isdir(raw_host) or is_symlink_or_reparse(raw_host) or has_symlink_raw_path(raw_host):
        return False
    if not os.path.isdir(raw_root) or is_symlink_or_reparse(raw_root) or has_symlink_raw_path(raw_root):
        return False
    cfg_path = os.path.join(raw_host, "yscb.config.json")
    return os.path.isfile(cfg_path) and not is_symlink_or_reparse(cfg_path)


def _load_cli_flight_log_config(
    host_dir: HostPath,
    yscb_root: HostPath,
    *,
    core_doc: Optional[Mapping[str, JsonValue]] = None,
) -> _fnd.FlightLogConfig:
    """入host_dir、yscb_root與可選預載core_doc -> 讀取core.observability解碼FlightLogConfig，異常回退預設值 -> 回FlightLogConfig。"""
    raw_obs: JsonValue = None
    if core_doc is not None:
        raw_obs = core_doc.get("observability")
    else:
        try:
            store = _cfg.ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
            raw_obs = store.get_module_value(CORE_MODULE_ID, "observability", default=None)
        except (OSError, ValueError, YscbError):
            return _fnd.FlightLogConfig()
    if isinstance(raw_obs, Mapping):
        try:
            return DataclassCodec.decode(_fnd.FlightLogConfig, raw_obs)
        except (ValueError, TypeError, KeyError, YscbError):
            return _fnd.FlightLogConfig()
    return _fnd.FlightLogConfig()


def _open_cli_flight_router(
    host_dir: HostPath,
    yscb_root: HostPath,
    env_map: Mapping[str, str],
    *,
    config: _fnd.FlightLogConfig,
) -> Optional[_fnd.FlightLogRouter]:
    """入雙根、環境映射與FlightLogConfig -> 確認工作區已初始化後建立指向.cache/logs之FlightLogRouter -> 回路由器或None。"""
    if not _is_initialized_workspace(host_dir, yscb_root):
        return None
    try:
        logs_root = resolve_contained_subpath(yscb_root, DEFAULT_CACHE_DIRNAME, "logs")
        return _fnd.FlightLogRouter(logs_root, config=config, env=env_map)
    except (OSError, ValueError, YscbError):
        return None


def _read_live_daemon_boot_id(yscb_root: HostPath) -> str:
    """入yscb_root -> 讀取快取下daemon.json端點檔提取當前存活boot_id，不存在或異常回空字串 -> 回str。"""
    try:
        cache_dir = resolve_contained_subpath(yscb_root, DEFAULT_CACHE_DIRNAME)
        ep = read_daemon_endpoint_file(cache_dir, yscb_root)
        return ep.boot_id if ep is not None else ""
    except (OSError, ValueError, YscbError):
        return ""


_INLINE_APPROVE_FLAG_RE: Final[re.Pattern[str]] = re.compile(r"(?i)(--approve(?:=|\s+))(\S+)")
_INLINE_QUOTED_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"(?i)(\btoken\s+['\"])([^'\"]+)(['\"])")


def _scrub_log_text(text: str, *, raw_approve_token: Optional[str] = None) -> str:
    """入原始字串與選配approve權杖 -> 套用通用機密遮罩並抹除行內--approve與引號權杖明文（無I/O） -> 回脫敏字串。"""
    redacted = _fnd.redact_sensitive_value(text)
    out = redacted if isinstance(redacted, str) else text
    out = _INLINE_APPROVE_FLAG_RE.sub(r"\1[REDACTED]", out)
    out = _INLINE_QUOTED_TOKEN_RE.sub(r"\1[REDACTED]\3", out)
    if isinstance(raw_approve_token, str):
        for cand in dict.fromkeys((raw_approve_token, raw_approve_token.strip(), raw_approve_token.strip().lower())):
            if cand:
                out = out.replace(cand, "[REDACTED]")
    return out


def _redacted_error_detail_dict(
    err: Optional[ErrorDetail],
    *,
    raw_approve_token: Optional[str] = None,
) -> Optional[JsonObject]:
    """入選配ErrorDetail與原始approve權杖 -> 編碼錯誤結構並遞迴遮罩敏感值與審批權杖供飛行日誌落盤 -> 回JsonObject或None。"""
    if err is None:
        return None
    raw = DataclassCodec.encode_object(err)
    redacted = _fnd.redact_sensitive_value(raw)
    if not isinstance(redacted, Mapping):
        return None
    cleaned: dict[str, JsonValue] = dict(redacted)
    for txt_key in ("message", "remediation"):
        val = cleaned.get(txt_key)
        if isinstance(val, str) and val:
            cleaned[txt_key] = _scrub_log_text(val, raw_approve_token=raw_approve_token)
    return cleaned


def _collect_dispatched_tasks_from_tree(
    primary_task_id: str,
    snap: Optional[_fnd.ProfilerNodeSnapshot],
) -> tuple[str, ...]:
    """入主任務ID與選配ProfilerNodeSnapshot -> 深度優先掃描剖析樹提取所有實際派發之子任務名稱保序去重 -> 回任務名元組。"""
    seen: list[str] = [primary_task_id]
    if snap is None:
        return tuple(seen)
    stack: list[tuple[Optional[str], _fnd.ProfilerNodeSnapshot]] = [(None, snap)]
    while stack:
        parent_name, node = stack.pop()
        if parent_name in ("Task", "WorkerStep") and "." in node.name and node.name not in seen:
            seen.append(node.name)
        for child in reversed(node.children):
            stack.append((node.name, child))
    return tuple(seen)


def _emit_pre_dispatch_error(
    host_dir: HostPath,
    yscb_root: HostPath,
    env_map: Mapping[str, str],
    *,
    eff_out: object,
    eff_err: object,
    json_mode: bool,
    task_id_str: str,
    argv_tuple: tuple[str, ...],
    caller_mode_str: str,
    caller_cwd: HostPath,
    exit_code: int,
    cli_entry_ns: int,
    err_det: ErrorDetail,
    human_text: str,
    raw_approve_token: Optional[str] = None,
) -> int:
    """入錯誤詳情與輸出串流 -> 雙軌輸出並登錄派發前飛行日誌失敗紀錄 -> 回exit_code。"""
    if json_mode:
        _write_json_outcome(eff_out, TaskOutcome(ok=False, error=err_det))
    else:
        _safe_write_cli_stream(eff_err, human_text)
    _record_pre_dispatch_failure(
        host_dir,
        yscb_root,
        env_map,
        task_id_str=task_id_str,
        argv_tuple=argv_tuple,
        caller_mode_str=caller_mode_str,
        caller_cwd=caller_cwd,
        exit_code=exit_code,
        cli_entry_ns=cli_entry_ns,
        err_det=err_det,
        raw_approve_token=raw_approve_token,
    )
    return exit_code


def _record_pre_dispatch_failure(
    host_dir: HostPath,
    yscb_root: HostPath,
    env_map: Mapping[str, str],
    *,
    task_id_str: str,
    argv_tuple: tuple[str, ...],
    caller_mode_str: str,
    caller_cwd: HostPath,
    exit_code: int,
    cli_entry_ns: int,
    err_det: ErrorDetail,
    raw_approve_token: Optional[str] = None,
) -> None:
    """入雙根、環境、參數、錯誤詳情與耗時 -> 於未進派發器即攔截失敗時獨立寫入脫敏之3+1飛行日誌紀錄 -> 回None。"""
    fl_cfg = _load_cli_flight_log_config(host_dir, yscb_root)
    router = _open_cli_flight_router(host_dir, yscb_root, env_map, config=fl_cfg)
    if router is None:
        return
    try:
        if not router.enabled:
            return
        trace_id = os.urandom(16).hex()
        ts_utc, epoch_ms = _now_utc_and_epoch_ms()
        dur_ms = round(max(0.0, (time.perf_counter_ns() - cli_entry_ns) / 1_000_000.0), 4)
        mod_name = task_id_str.split(".", 1)[0] if "." in task_id_str else "core"
        pid = os.getpid()
        router.record_daily(
            _fnd.DailyEventRecord(
                ts_utc=ts_utc,
                epoch_ms=epoch_ms,
                kind="IN",
                trace_id=trace_id,
                daemon_boot_id="",
                pid=pid,
                exec_mode="cold",
                module=mod_name,
                task_id=task_id_str,
                level=LogLevel.INFO,
                message=f"cli_start:{task_id_str}",
            )
        )
        router.record_daily(
            _fnd.DailyEventRecord(
                ts_utc=ts_utc,
                epoch_ms=epoch_ms,
                kind="OUT",
                trace_id=trace_id,
                daemon_boot_id="",
                pid=pid,
                exec_mode="cold",
                module=mod_name,
                task_id=task_id_str,
                level=LogLevel.ERROR,
                ok=False,
                duration_ms=dur_ms,
                exit_code=exit_code,
                message=_scrub_log_text(err_det.message, raw_approve_token=raw_approve_token),
            )
        )
        router.record_perf(
            _fnd.ExecutionTraceRecord(
                ts_utc=ts_utc,
                epoch_ms=epoch_ms,
                trace_id=trace_id,
                daemon_boot_id="",
                pid=pid,
                task_id=task_id_str,
                args=_fnd.redact_cli_args(argv_tuple),
                caller_mode=caller_mode_str,
                caller_cwd=str(caller_cwd),
                executed_hot=False,
                exit_code=exit_code,
                ok=False,
                duration_ms=dur_ms,
                rss_kb=_fnd.read_process_rss_kb(),
                rss_delta_kb=0,
                mem_tracked=False,
                dispatched_tasks=(task_id_str,),
                profiler_tree=None,
                error_code=err_det.code.value,
                error_detail=_redacted_error_detail_dict(err_det, raw_approve_token=raw_approve_token),
                runtime_snapshot={"caller_mode": caller_mode_str, "phase": "pre_dispatch", "exit_code": exit_code},
            )
        )
    finally:
        router.close()


def _derive_self_update_url(host_dir: HostPath, host_cfg: _cfg.HostConfig) -> str:
    """入host_dir與HostConfig -> 依local.default_provider > installed.core.provider > base.default_provider推導伴隨yscb.py更新來源 -> 回URL或路徑字串。"""
    local_prov = ""
    local_cfg_hp = try_resolve_contained_subpath(host_dir, "yscb.config.local.json")
    if local_cfg_hp is not None and not is_symlink_or_reparse(str(local_cfg_hp)):
        local_doc = read_json_dict(local_cfg_hp)
        if local_doc is not None and type(local_doc.get("default_provider")) is str:
            local_prov = str(local_doc["default_provider"]).strip()
    core_rec = host_cfg.installed_modules.get(CORE_MODULE_ID)
    core_prov = core_rec.provider.strip() if core_rec is not None else ""
    base_prov = host_cfg.default_provider.strip()
    prov = local_prov or core_prov or base_prov
    if not prov:
        return CLI_DEFAULT_SELF_UPDATE_URL
    if prov.lower().startswith(("http://", "https://", "file://")):
        trimmed = prov.rstrip("/\\")
        return f"{trimmed}/yscb.py"
    return os.path.join(prov, "yscb.py")


def _maybe_emit_update_notice(
    host_dir: HostPath,
    yscb_root: HostPath,
    env_map: Mapping[str, str],
    stderr_stream: CliOutputStream,
    *,
    suppress: bool,
) -> None:
    """入雙根、環境映射、stderr流與抑制旗標 -> 非抑制且工作區就緒時按12小時週期檢查更新並輸出提示至stderr -> 回None。"""
    if suppress or _fnd.is_test_sandbox_active(env_map):
        return
    if _lookup_env_case_insensitive(env_map, "YSCB_OFFLINE").lower() in _TRUTHY_ENV_VALUES:
        return
    if _lookup_env_case_insensitive(env_map, "YSCB_NO_UPDATE_CHECK").lower() in _TRUTHY_ENV_VALUES:
        return
    # Why: 12 小時內已檢查且無候選更新或宿主漂移時直接返回，避免每次熱 CLI 尾端載入 packaging.installer。
    state_hp = try_resolve_contained_subpath(yscb_root, DEFAULT_CACHE_DIRNAME, "core", "update_check.json")
    if state_hp is not None and not is_symlink_or_reparse(str(state_hp)):
        cached_upd = read_json_dict(state_hp)
        if cached_upd is not None:
            raw_last = cached_upd.get("last_checked_at")
            raw_drift = cached_upd.get("yscb_host_drift")
            raw_cands = cached_upd.get("candidates")
            if (
                type(raw_last) in (int, float)
                and float(raw_last) > 0.0
                and 0.0 <= (time.time() - float(raw_last)) < _UPDATE_CHECK_THROTTLE_SEC
                and raw_drift is False
                and isinstance(raw_cands, list)
                and not raw_cands
            ):
                return
    try:
        from core.packaging.installer import ProviderClient, UpdateChecker

        cfg_store = _cfg.ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
        host_cfg = cfg_store.load_host_config()
        prov_url = host_cfg.default_provider.strip() or CLI_DEFAULT_PROVIDER_URL
        provider = ProviderClient(yscb_root=yscb_root, default_provider=prov_url, host_dir=host_dir)
        checker = UpdateChecker(
            host_dir=host_dir,
            yscb_root=yscb_root,
            config_store=cfg_store,
            provider=provider,
            self_update_url=_derive_self_update_url(host_dir, host_cfg),
        )
        report = checker.check_if_due(force=False, offline=False)
        if report.candidates:
            mods_str = ", ".join(
                f"{c.module_id.value} ({c.current_version} -> {c.latest_version})"
                for c in report.candidates
            )
            has_critical = any(c.max_urgency == _cfg.ReleaseUrgency.CRITICAL for c in report.candidates)
            if has_critical:
                notice_lines: list[str] = [
                    f"[CRITICAL UPDATE] {mods_str}. Run 'yscb update' to upgrade."
                ]
                for cand in report.candidates:
                    if not cand.summaries:
                        continue
                    shown_sums = cand.summaries[:2]
                    extra_s = f" (+{len(cand.summaries) - 2} more)" if len(cand.summaries) > 2 else ""
                    notice_lines.append(f"  - {cand.module_id.value}: {'; '.join(shown_sums)}{extra_s}")
                _safe_write_cli_stream(stderr_stream, "\n".join(notice_lines) + "\n")
            else:
                _safe_write_cli_stream(
                    stderr_stream,
                    f"[Update Available] {mods_str}. Run 'yscb update' to upgrade.\n",
                )
        if report.yscb_host_drift:
            _safe_write_cli_stream(
                stderr_stream,
                "[Launcher Update] Newer yscb.py detected. Run 'yscb self-update' to sync.\n",
            )
    except (OSError, ValueError, YscbError):
        pass


_CLI_HOST_LOCAL_ALLOWED_KEYS: Final[frozenset[str]] = frozenset({"yscb_root", "default_provider"})
_CLI_RESERVED_NON_MODULE_IDS: Final[frozenset[str]] = frozenset(
    {"locks", "wheels", "daemon", "logs", "project", "config.local", "storage.local"}
)


def _detect_module_drift_fast(
    yscb_root: HostPath,
    host_doc: Optional[Mapping[str, JsonValue]],
    hloc_doc: Optional[Mapping[str, JsonValue]],
    *,
    host_corrupt: bool,
) -> tuple[MutableJsonObject, ...]:
    """入 yscb_root 與預讀宿主雙層字典 -> 零 ConfigStore 載入執行與 ConfigStore.detect_installed_module_drift 等價之漂移比對 -> 回排序元組。"""
    if host_corrupt or not isinstance(host_doc, Mapping):
        return ()
    if hloc_doc is not None:
        if not isinstance(hloc_doc, Mapping) or any(k not in _CLI_HOST_LOCAL_ALLOWED_KEYS for k in hloc_doc):
            return ()
        eff_host: Mapping[str, JsonValue] = _deep_merge_plain_json_objects(host_doc, hloc_doc)
    else:
        eff_host = host_doc
    for req_k in ("yscb_root", "default_provider"):
        rv = eff_host.get(req_k)
        if type(rv) is not str or not rv.strip():
            return ()
    raw_mods = eff_host.get("installed_modules")
    if not isinstance(raw_mods, Mapping):
        return ()
    expected_mods: dict[ModuleId, SemVer4] = {}
    for raw_mid, raw_rec in raw_mods.items():
        if type(raw_mid) is not str or raw_mid in _CLI_RESERVED_NON_MODULE_IDS or not isinstance(raw_rec, Mapping):
            return ()
        try:
            mid = ModuleId(raw_mid)
        except ValueError:
            return ()
        ver_s = raw_rec.get("version")
        inst_at = raw_rec.get("installed_at")
        prov_s = raw_rec.get("provider")
        if (
            type(ver_s) is not str
            or type(inst_at) is not str
            or not inst_at.strip()
            or type(prov_s) is not str
            or not prov_s.strip()
        ):
            return ()
        try:
            expected_mods[mid] = SemVer4.parse(ver_s)
        except ValueError:
            return ()

    disk_versions: dict[ModuleId, Optional[SemVer4]] = {}
    disk_has_manifest: set[ModuleId] = set()
    modules_dir = try_resolve_contained_subpath(yscb_root, MODULES_DIRNAME)
    if (
        modules_dir is not None
        and os.path.isdir(str(modules_dir))
        and not is_symlink_or_reparse(str(modules_dir))
    ):
        try:
            with os.scandir(str(modules_dir)) as it:
                entries = list(it)
        except OSError:
            entries = []
        for ent in entries:
            if (
                ent.name.startswith(".")
                or ent.name.startswith(IGNORED_FS_PREFIXES)
                or is_atomic_staging_filename(ent.name)
                or ent.name in _CLI_RESERVED_NON_MODULE_IDS
                or ent.is_symlink()
                or is_symlink_or_reparse(ent.path)
                or not ent.is_dir(follow_symlinks=False)
            ):
                continue
            try:
                mod_id = ModuleId(ent.name)
            except ValueError:
                continue
            mf_hp = try_resolve_contained_subpath(modules_dir, mod_id.value, "manifest.json")
            if mf_hp is None or not os.path.lexists(str(mf_hp)):
                continue
            disk_has_manifest.add(mod_id)
            parsed_ver: Optional[SemVer4] = None
            if not is_symlink_or_reparse(str(mf_hp)):
                mf_doc = read_json_dict(mf_hp)
                if mf_doc is not None and type(mf_doc.get("version")) is str:
                    try:
                        parsed_ver = SemVer4.parse(str(mf_doc["version"]))
                    except ValueError:
                        parsed_ver = None
            disk_versions[mod_id] = parsed_ver

    drifts: list[tuple[tuple[int, str], MutableJsonObject]] = []
    for mod_id, exp_ver in expected_mods.items():
        sort_key = (0 if mod_id == CORE_MODULE_ID else 1, mod_id.value)
        disk_ver = disk_versions.get(mod_id)
        if mod_id not in disk_has_manifest or disk_ver is None:
            drifts.append(
                (sort_key, {"module_id": mod_id.value, "kind": "missing", "expected_version": str(exp_ver), "disk_version": None})
            )
            continue
        ver_ok = (disk_ver.triple() == exp_ver.triple()) if exp_ver.is_build else (disk_ver == exp_ver)
        if not ver_ok:
            drifts.append(
                (sort_key, {"module_id": mod_id.value, "kind": "version_mismatch", "expected_version": str(exp_ver), "disk_version": str(disk_ver)})
            )
    for mod_id in disk_has_manifest:
        if mod_id not in expected_mods and mod_id != CORE_MODULE_ID:
            d_ver = disk_versions.get(mod_id)
            drifts.append(
                ((1, mod_id.value), {"module_id": mod_id.value, "kind": "untracked_on_disk", "expected_version": None, "disk_version": str(d_ver) if d_ver is not None else None})
            )
    drifts.sort(key=lambda pair: pair[0])
    return tuple(item for _k, item in drifts)


def _maybe_emit_module_drift_notice(
    host_dir: HostPath,
    yscb_root: HostPath,
    stderr_stream: CliOutputStream,
    *,
    suppress: bool,
    cfg_store: Optional[_cfg.ConfigStore] = None,
    host_doc: Optional[Mapping[str, JsonValue]] = None,
    hloc_doc: Optional[Mapping[str, JsonValue]] = None,
    host_corrupt: bool = False,
) -> None:
    """入雙根、stderr流、抑制旗標與可選ConfigStore或預讀宿主組態 -> 純本地唯讀檢查組態與磁碟模組漂移並輸出單行提示 -> 回None。"""
    if suppress:
        return
    try:
        if cfg_store is not None:
            drift = cfg_store.detect_installed_module_drift()
        elif host_doc is not None or host_corrupt:
            drift = _detect_module_drift_fast(yscb_root, host_doc, hloc_doc, host_corrupt=host_corrupt)
        else:
            drift = _cfg.ConfigStore(host_dir=host_dir, yscb_root=yscb_root).detect_installed_module_drift()
        if not drift:
            return
        items: list[str] = []
        for item in drift[:4]:
            mid = str(item.get("module_id", ""))
            kind = str(item.get("kind", ""))
            if kind == "version_mismatch":
                items.append(f"{mid} ({item.get('disk_version')} != {item.get('expected_version')})")
            else:
                items.append(f"{mid} ({kind})")
        extra = f" (+{len(drift) - 4} more)" if len(drift) > 4 else ""
        _safe_write_cli_stream(
            stderr_stream,
            f"[Workspace Drift] {', '.join(items)}{extra}. Run 'yscb restore' to sync.\n",
        )
    except (OSError, ValueError, YscbError):
        pass


def main(
    argv: Sequence[str],
    *,
    host_dir: HostPath,
    yscb_root: HostPath,
    caller_cwd: Optional[HostPath] = None,
    env: Optional[Mapping[str, str]] = None,
    stdin_stream: Optional[CliInputStream] = None,
    stdout_stream: Optional[CliOutputStream] = None,
    stderr_stream: Optional[CliOutputStream] = None,
    kernel_factory: Optional[CliKernelFactoryFn] = None,
    builtin_indices: Optional[Sequence[ModuleTasksIndex]] = None,
    install_signal_guard: bool = True,
    boot_start_ns: Optional[int] = None,
) -> int:
    """入argv、雙根路徑與可選流/環境/工廠覆寫 -> 串聯呼叫端偵測、零匯入路由、4x3審批閘門、內核派發、雙軌輸出與飛行日誌 -> 回進程退出碼int。"""
    cli_entry_ns = time.perf_counter_ns()
    if not isinstance(host_dir, HostPath) or not isinstance(yscb_root, HostPath):
        raise TypeError("cli.main requires explicit HostPath host_dir and yscb_root")
    require_pure_bool(install_signal_guard, "install_signal_guard")
    if boot_start_ns is not None:
        require_pure_int(boot_start_ns, "boot_start_ns", min_val=0)
    for custom_st, std_st in ((stdout_stream, sys.stdout), (stderr_stream, sys.stderr)):
        if custom_st is None and isinstance(std_st, io.TextIOWrapper):
            try:
                std_st.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass

    eff_cwd = caller_cwd if caller_cwd is not None else host_dir
    env_map: Mapping[str, str] = dict(env) if env is not None else dict(os.environ)
    eff_in: CliInputStream = stdin_stream if stdin_stream is not None else sys.stdin
    eff_out: CliOutputStream = stdout_stream if stdout_stream is not None else sys.stdout
    eff_err: CliOutputStream = stderr_stream if stderr_stream is not None else sys.stderr
    argv_tup = tuple(str(a) for a in argv)

    shared_cfg_store: Optional[_cfg.ConfigStore] = None
    t_sec_start = time.perf_counter_ns()
    sec_policy = _load_cli_security_policy(shared_cfg_store, env_map, host_dir=host_dir, yscb_root=yscb_root)
    caller_env: CallerEnvironment = detect_caller_environment(
        env=env_map,
        stdin_stream=eff_in,
        stdout_stream=eff_out,
        extra_agent_env_prefixes=sec_policy.agent_env_prefixes,
    )
    # Why: 安全組態層若發生型別損毀須強制由 HUMAN_TTY 降級為 NON_TTY，防止攻擊者藉損毀組態繞過自動審批限制。
    if sec_policy.corrupt_security_config and caller_env.mode == CallerMode.HUMAN_TTY:
        caller_env = CallerEnvironment(
            CallerMode.NON_TTY,
            caller_env.dialect,
            caller_env.stdin_isatty,
            caller_env.stdout_isatty,
        )
    t_route_start = time.perf_counter_ns()

    dd_stop = argv_tup.index("--") if "--" in argv_tup else len(argv_tup)
    json_mode_requested = "--json" in argv_tup[:dd_stop]
    try:
        fast_resolved = False
        if builtin_indices is None:
            idx_cache = WorkspaceTasksIndexCache(yscb_root, builtin_indices=(), host_dir=host_dir)
            fast_indices = cli_load_index_for_argv(idx_cache, argv_tup)
            if fast_indices is not None:
                try:
                    fast_tree = build_cli_command_tree(fast_indices)
                    fast_flags = extract_contextual_global_flags(argv_tup, fast_indices, prebuilt_root=fast_tree)
                    fast_route = resolve_cli_invocation_with_tree(fast_flags, fast_tree)
                    if fast_route.kind == CliRouteKind.TASK and fast_route.task_entry is not None:
                        indices = fast_indices
                        cmd_tree = fast_tree
                        flags = fast_flags
                        route = fast_route
                        fast_resolved = True
                except YscbError:
                    fast_resolved = False
        if not fast_resolved:
            if builtin_indices is not None:
                indices = WorkspaceTasksIndexCache(
                    yscb_root,
                    builtin_indices=tuple(builtin_indices),
                    host_dir=host_dir,
                ).load_all()
            else:
                indices = WorkspaceTasksIndexCache(yscb_root, builtin_indices=(), host_dir=host_dir).load_all()
                if not any(m.module_id == CORE_MODULE_ID for m in indices):
                    fallback_builtins = _CliKernelRegistry.get_builtin_indices()
                    if fallback_builtins:
                        indices = WorkspaceTasksIndexCache(
                            yscb_root,
                            builtin_indices=fallback_builtins,
                            host_dir=host_dir,
                        ).load_all()
            cmd_tree = build_cli_command_tree(indices)
            flags = extract_contextual_global_flags(argv_tup, indices, prebuilt_root=cmd_tree)
            rem_dd = flags.remaining_args.index("--") if "--" in flags.remaining_args else len(flags.remaining_args)
            pre_dd_rem = flags.remaining_args[:rem_dd]
            json_mode_requested = flags.json_output or (bool(pre_dd_rem) and pre_dd_rem[-1] == "--json")
            route = resolve_cli_invocation_with_tree(flags, cmd_tree)
        json_mode_requested = flags.json_output
        if (route.kind == CliRouteKind.HELP or route.task_entry is None) and flags.approve_token is not None:
            raise YscbError(
                ErrorCode.SECURITY_GATED,
                "Approval token '--approve' requires a concrete target task invocation.",
                remediation="Pass '--approve <token>' together with the exact gated command being approved.",
            )
    except KeyboardInterrupt:
        pre_cancel_err = ErrorDetail(ErrorCode.TASK_CANCELLED, "Interrupted by SIGINT.", source_task="cli.parse")
        return _emit_pre_dispatch_error(
            host_dir, yscb_root, env_map, eff_out=eff_out, eff_err=eff_err,
            json_mode=json_mode_requested, task_id_str="cli.parse", argv_tuple=argv_tup,
            caller_mode_str=caller_env.mode.value, caller_cwd=eff_cwd, exit_code=130,
            cli_entry_ns=cli_entry_ns, err_det=pre_cancel_err, human_text="Interrupted.\n",
        )
    except YscbError as exc:
        err_det = _enrich_unknown_command_remediation(
            exc.detail,
            argv_tup,
            host_dir,
            yscb_root,
        )
        err_msg = f"Error [{err_det.code.value}]: {err_det.message}\n"
        if err_det.remediation:
            err_msg += f"Hint: {err_det.remediation}\n"
        return _emit_pre_dispatch_error(
            host_dir, yscb_root, env_map, eff_out=eff_out, eff_err=eff_err,
            json_mode=json_mode_requested, task_id_str=err_det.source_task or "cli.parse",
            argv_tuple=argv_tup, caller_mode_str=caller_env.mode.value, caller_cwd=eff_cwd,
            exit_code=_map_error_exit_code(err_det.code), cli_entry_ns=cli_entry_ns,
            err_det=err_det, human_text=err_msg,
        )

    if route.kind == CliRouteKind.HELP or route.task_entry is None:
        help_txt = HelpRenderer(caller_env.mode).render_node(route.node)
        if flags.json_output:
            _write_json_outcome(
                eff_out,
                TaskOutcome(
                    ok=True,
                    value={
                        "help": help_txt,
                        "command_path": list(route.node.canonical_path),
                    },
                ),
            )
        else:
            _safe_write_cli_stream(eff_out, help_txt)
        return 0

    task_entry = route.task_entry
    t_gate_start = time.perf_counter_ns()
    reg_factory = _CliKernelRegistry.get_factory()
    eff_factory = (
        kernel_factory
        if kernel_factory is not None
        else (wrap_fast_hot_cli_factory(reg_factory) if reg_factory is not None else None)
    )

    try:
        if task_entry.interactive_tty and (caller_env.mode != CallerMode.HUMAN_TTY or flags.json_output):
            raise YscbError(
                ErrorCode.TTY_REQUIRED,
                f"Task '{task_entry.task_id}' requires an interactive human terminal without '--json'.",
                remediation=f"Run '{' '.join(route.node.canonical_path)}' directly in an interactive terminal without --json.",
                source_task=task_entry.task_id.value,
            )
        if eff_factory is None:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                "No CLI kernel factory is registered; import core.surface.bootstrap or pass kernel_factory.",
                remediation="Import 'core.surface.bootstrap' before invoking core.surface.cli.main(), or pass an explicit kernel_factory.",
                source_task=task_entry.task_id.value,
            )
        cache_dir = resolve_contained_subpath(yscb_root, DEFAULT_CACHE_DIRNAME)
        token_store = ApprovalTokenStore(cache_dir)
        bound_gate_input: dict[str, JsonValue] = dict(route.normalized_input)
        bound_gate_input["__yscb_cli_ctx__"] = {
            "caller_cwd": eff_cwd.comparison_key,
            "force_cold": flags.force_cold,
            "host_dir": host_dir.comparison_key,
        }
        canonical_cmd: Optional[str] = None
        eff_allow_pats: tuple[str, ...] = ()
        if task_entry.security_tier == SecurityTier.GATED:
            canon_task_path = (
                task_entry.command_path
                if task_entry.task_id.module_id == CORE_MODULE_ID
                else (task_entry.task_id.module_id.value, *task_entry.command_path)
            )
            canonical_cmd = format_canonical_cli_command(
                canon_task_path,
                task_entry,
                route.normalized_input,
            )
            eff_allow_pats = _resolve_effective_gated_allow_patterns(yscb_root, host_dir, sec_policy)
        gate_res = evaluate_security_gate(
            task_id=task_entry.task_id,
            security_tier=task_entry.security_tier,
            caller_mode=caller_env.mode,
            normalized_input=bound_gate_input,
            summary=task_entry.summary,
            token_store=token_store,
            approve_token=flags.approve_token,
            allow_noninteractive_approve=sec_policy.allow_noninteractive_approve,
            ci_approve_gated=sec_policy.ci_approve_gated,
            stdin_stream=eff_in,
            stderr_stream=eff_err,
            canonical_command=canonical_cmd,
            gated_allow_patterns=eff_allow_pats,
        )
    except KeyboardInterrupt:
        gate_cancel_err = ErrorDetail(
            ErrorCode.TASK_CANCELLED,
            "Interrupted by SIGINT.",
            source_task=task_entry.task_id.value,
        )
        return _emit_pre_dispatch_error(
            host_dir, yscb_root, env_map, eff_out=eff_out, eff_err=eff_err,
            json_mode=flags.json_output or json_mode_requested, task_id_str=task_entry.task_id.value,
            argv_tuple=argv_tup, caller_mode_str=caller_env.mode.value, caller_cwd=eff_cwd,
            exit_code=130, cli_entry_ns=cli_entry_ns, err_det=gate_cancel_err,
            human_text="Interrupted.\n",
        )
    except YscbError as exc:
        err_det = exc.detail
        gate_msg = f"Error [{err_det.code.value}]: {err_det.message}\n"
        if err_det.remediation:
            gate_msg += f"Hint: {err_det.remediation}\n"
        return _emit_pre_dispatch_error(
            host_dir, yscb_root, env_map, eff_out=eff_out, eff_err=eff_err,
            json_mode=flags.json_output or json_mode_requested, task_id_str=task_entry.task_id.value,
            argv_tuple=argv_tup, caller_mode_str=caller_env.mode.value, caller_cwd=eff_cwd,
            exit_code=_map_error_exit_code(err_det.code), cli_entry_ns=cli_entry_ns,
            err_det=err_det, human_text=gate_msg, raw_approve_token=flags.approve_token,
        )

    t_gate_end = time.perf_counter_ns()
    cancel_token = CancellationToken()

    eff_profile_mem = bool(
        flags.profile_mem
        or _lookup_env_case_insensitive(env_map, "YSCB_PROFILE_MEM").lower() in _TRUTHY_ENV_VALUES
    )
    show_profile_stderr = bool(flags.profile or flags.profile_mem)
    trace_id = os.urandom(16).hex()
    flight_cfg = _load_cli_flight_log_config(host_dir, yscb_root, core_doc=sec_policy.core_doc)
    flight_router = _open_cli_flight_router(host_dir, yscb_root, env_map, config=flight_cfg)
    root_profiler = _fnd.ProfilerSession(root_name=task_entry.task_id.value, track_memory=eff_profile_mem)
    if boot_start_ns is not None:
        launcher_ms = round(max(0.0, (cli_entry_ns - boot_start_ns) / 1_000_000.0), 4)
        root_profiler.merge_subtree(
            _fnd.ProfilerNodeSnapshot(
                name="Launcher",
                self_ms=launcher_ms,
                total_ms=launcher_ms,
                calls=1,
            ),
            mount_path="Bootstrap",
        )
    for pre_name, pre_start, pre_end in (
        ("SecurityPolicy", t_sec_start, t_route_start),
        ("CliIndexAndRoute", t_route_start, t_gate_start),
        ("SecurityGate", t_gate_start, t_gate_end),
    ):
        pre_ms = round(max(0.0, (pre_end - pre_start) / 1_000_000.0), 4)
        root_profiler.merge_subtree(
            _fnd.ProfilerNodeSnapshot(name=pre_name, self_ms=pre_ms, total_ms=pre_ms, calls=1),
            mount_path="Bootstrap",
        )
    flight_enabled = flight_router is not None and flight_router.enabled
    rss_before = _fnd.read_process_rss_kb() if flight_enabled else 0
    initial_boot_id = _read_live_daemon_boot_id(yscb_root) if (flight_enabled and not flags.force_cold) else ""
    if flight_enabled and flight_router is not None:
        in_ts, in_ms = _now_utc_and_epoch_ms()
        flight_router.record_daily(
            _fnd.DailyEventRecord(
                ts_utc=in_ts,
                epoch_ms=in_ms,
                kind="IN",
                trace_id=trace_id,
                daemon_boot_id=initial_boot_id,
                pid=os.getpid(),
                exec_mode="hot" if (not flags.force_cold and bool(initial_boot_id)) else "cold",
                module=task_entry.task_id.module_id.value,
                task_id=task_entry.task_id.value,
                level=LogLevel.INFO,
                message=f"cli_start:{task_entry.task_id.value}",
            )
        )

    outcome: TaskOutcome[JsonValue] = TaskOutcome(
        ok=False,
        error=ErrorDetail(ErrorCode.BUSINESS_FAILURE, "Invocation aborted.", source_task=task_entry.task_id.value),
    )
    exit_code = 1
    post_close_rc: Optional[int] = None
    session: Optional[CliKernelSession] = None
    session_closed = False
    emitted_ready = False
    try:
        with _fnd.MemoryTrackingGuard(eff_profile_mem):
            with root_profiler.scope("Bootstrap/OpenSession"):
                session = eff_factory(host_dir, yscb_root, flags.force_cold)
                if isinstance(session, FastHotCliSession):
                    session.bind_resolved_task_entry(task_entry, core_config_doc=sec_policy.core_doc)
            sanitized_env = dict(sanitize_caller_env(env_map))
            raw_user_loc = _lookup_env_case_insensitive(env_map, "YSCB_LOCALE") or sanitized_env.get("YSCB_LOCALE", "")
            try:
                session.apply_caller_dialect(caller_env.dialect, raw_user_loc)
            except TypeError:
                session.apply_caller_dialect(caller_env.dialect)
            except AttributeError:
                pass
            if isinstance(session, FastHotCliSession) and session.peek_delegate() is None and sec_policy.core_doc is not None:
                eff_chain = _cfg.parse_locale_chain_tokens(
                    raw_user_loc if raw_user_loc else None,
                    _CoreDocLocaleView(sec_policy.core_doc),
                    dialect=caller_env.dialect,
                )
            else:
                sess_cfg = session.config_store
                if sess_cfg is not None:
                    cfg_for_loc = sess_cfg
                else:
                    if shared_cfg_store is None:
                        shared_cfg_store = _cfg.ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
                    cfg_for_loc = shared_cfg_store
                eff_chain = _cfg.parse_locale_chain_tokens(
                    raw_user_loc if raw_user_loc else None,
                    cfg_for_loc,
                    dialect=caller_env.dialect,
                )
            sanitized_env["YSCB_LOCALE"] = ",".join(eff_chain)

            req = InvokeRequest(
                task_id=task_entry.task_id,
                raw_input=route.normalized_input,
                workspace_root=yscb_root,
                caller_cwd=eff_cwd,
                caller_env=sanitized_env,
                caller_surface=CallerSurface.CLI,
                routing_policy=(
                    ClientRoutingPolicy.FORCE_COLD if flags.force_cold else ClientRoutingPolicy.AUTO_SPAWN
                ),
                approval_scope=gate_res.approval_scope,
                allow_conditional=True,
                propagation=CallPropagationContext(
                    call_tree_id=trace_id,
                    profile_mem=eff_profile_mem,
                ),
                profile_mem=eff_profile_mem,
                external_flight_owner=True,
                active_profiler=root_profiler,
                include_presentation=True,
            )
            progress_renderer = CliProgressRenderer(
                eff_err,
                root_task_id=task_entry.task_id.value,
                caller_mode=caller_env.mode,
                is_tty=stream_is_tty(eff_err),
                enabled=not task_entry.interactive_tty,
                persist_final_line=not flags.json_output,
            )
            with guard_standard_streams(allow_interactive_tty=task_entry.interactive_tty):
                progress_renderer.start()
                try:
                    if install_signal_guard and threading.current_thread() is threading.main_thread():
                        sig_guard = _fnd.SignalWakeupGuard(
                            _CLI_CANCEL_SIGNALS,
                            lambda: cancel_token.cancel(reason="Signal interrupt"),
                        )
                        sig_guard.install()
                        try:
                            outcome = session.dispatcher.invoke(
                                req,
                                cancel_token=cancel_token,
                                on_progress=progress_renderer.on_progress,
                            )
                        finally:
                            sig_guard.close()
                    else:
                        outcome = session.dispatcher.invoke(
                            req,
                            cancel_token=cancel_token,
                            on_progress=progress_renderer.on_progress,
                        )
                finally:
                    progress_renderer.close(ok=outcome.ok)

        try:
            deferred_daemon = outcome.ok and session.has_deferred_daemon()
        except AttributeError:
            deferred_daemon = False

        if deferred_daemon:
            if flags.json_output:
                if outcome.exit_code is not None:
                    exit_code = outcome.exit_code
                else:
                    _unused_txt, custom_exit = _fallback_decode_output(
                        session,
                        task_entry,
                        outcome.value,
                        render_human=False,
                    )
                    exit_code = custom_exit if custom_exit is not None else (1 if task_entry.custom_exit_code else 0)
                pre_human_txt = ""
            elif outcome.rendered_text is not None or outcome.exit_code is not None:
                pre_human_txt = outcome.rendered_text or ""
                exit_code = outcome.exit_code if outcome.exit_code is not None else 0
            else:
                custom_txt, custom_exit = _fallback_decode_output(
                    session,
                    task_entry,
                    outcome.value,
                    render_human=True,
                )
                if custom_txt is not None or custom_exit is not None:
                    pre_human_txt = custom_txt or ""
                    exit_code = custom_exit if custom_exit is not None else 0
                elif task_entry.void_output and outcome.value == {}:
                    pre_human_txt = ""
                    exit_code = 0
                else:
                    pre_human_txt, exit_code = format_output(outcome.value)

            session.close()
            session_closed = True

            def _emit_daemon_ready() -> None:
                nonlocal emitted_ready
                emitted_ready = True
                if flags.json_output:
                    # Why: --json 模式嚴格保證 stdout 僅輸出單一 TaskOutcome JSON 物件，所有更新提示均被抑制。
                    _write_json_outcome(eff_out, outcome)
                elif pre_human_txt:
                    _safe_write_cli_stream(
                        eff_out,
                        pre_human_txt if pre_human_txt.endswith("\n") else f"{pre_human_txt}\n",
                    )

            acquired_lock, daemon_rc = session.run_deferred_daemon(on_ready=_emit_daemon_ready)
            post_close_rc = daemon_rc
            if not emitted_ready:
                if not acquired_lock and daemon_rc == 0:
                    contended_val = outcome.value
                    if isinstance(contended_val, Mapping):
                        inner_data = contended_val.get("data")
                        if isinstance(inner_data, Mapping):
                            patched_data = dict(inner_data)
                            patched_data["already_running"] = True
                            patched_data["started"] = False
                            patched_val = dict(contended_val)
                            patched_val["data"] = patched_data
                            patched_val["summary"] = "Daemon is already running."
                            outcome = TaskOutcome(
                                ok=True,
                                value=patched_val,
                                event_diagnostics=outcome.event_diagnostics,
                                teardown_diagnostics=outcome.teardown_diagnostics,
                                executed_hot=outcome.executed_hot,
                            )
                    if flags.json_output:
                        _write_json_outcome(eff_out, outcome)
                    else:
                        _safe_write_cli_stream(eff_out, "Daemon is already running.\n")
                else:
                    fail_rc = daemon_rc if daemon_rc != 0 else 1
                    post_close_rc = fail_rc
                    exit_code = fail_rc
                    boot_err = ErrorDetail(
                        ErrorCode.DAEMON_UNAVAILABLE,
                        f"Foreground daemon exited before ready (code={fail_rc}).",
                        source_task=task_entry.task_id.value,
                    )
                    outcome = TaskOutcome(
                        ok=False,
                        error=boot_err,
                        event_diagnostics=outcome.event_diagnostics,
                        teardown_diagnostics=outcome.teardown_diagnostics,
                        executed_hot=outcome.executed_hot,
                    )
                    if flags.json_output:
                        _write_json_outcome(eff_out, outcome)
                    else:
                        _safe_write_cli_stream(eff_err, f"Error [{boot_err.code.value}]: {boot_err.message}\n")
        else:
            buf_out = io.StringIO()
            buf_err = io.StringIO()
            with root_profiler.scope("Cli/RenderOutput"):
                if flags.json_output:
                    if outcome.ok:
                        if outcome.exit_code is not None:
                            exit_code = outcome.exit_code
                        else:
                            _unused_txt, custom_exit = _fallback_decode_output(
                                session,
                                task_entry,
                                outcome.value,
                                render_human=False,
                            )
                            if custom_exit is not None:
                                exit_code = custom_exit
                            elif task_entry.custom_exit_code:
                                exit_code = 1
                                outcome = TaskOutcome(
                                    ok=False,
                                    error=ErrorDetail(
                                        ErrorCode.BUSINESS_FAILURE,
                                        f"Task '{task_entry.task_id}' declared custom exit code but produced none.",
                                        source_task=task_entry.task_id.value,
                                    ),
                                    event_diagnostics=outcome.event_diagnostics,
                                    teardown_diagnostics=outcome.teardown_diagnostics,
                                    executed_hot=outcome.executed_hot,
                                )
                            else:
                                exit_code = 0
                    else:
                        exit_code = (
                            130
                            if cancel_token.is_cancelled
                            else _map_error_exit_code(
                                outcome.error.code if outcome.error is not None else ErrorCode.BUSINESS_FAILURE
                            )
                        )
                else:
                    exit_code = _render_human_outcome(outcome, task_entry, session, buf_out, buf_err)
                    if not outcome.ok and cancel_token.is_cancelled:
                        exit_code = 130

            with root_profiler.scope("Cli/CloseSession"):
                try:
                    session.close()
                    session_closed = True
                    try:
                        post_close_rc = session.consume_post_close_exit_code()
                    except AttributeError:
                        post_close_rc = None
                except BaseException as close_exc:
                    session_closed = True
                    if outcome.ok or not isinstance(close_exc, Exception):
                        raise

            if flags.json_output:
                _write_json_outcome(eff_out, outcome)
            else:
                _safe_write_cli_stream(eff_out, buf_out.getvalue())
                _safe_write_cli_stream(eff_err, buf_err.getvalue())
    except KeyboardInterrupt:
        exit_code = 130
        cancel_err = ErrorDetail(
            ErrorCode.TASK_CANCELLED,
            "Interrupted by SIGINT.",
            source_task=task_entry.task_id.value,
        )
        outcome = TaskOutcome(ok=False, error=cancel_err)
        if (flags.json_output or json_mode_requested) and not emitted_ready:
            _write_json_outcome(eff_out, outcome)
        else:
            _safe_write_cli_stream(eff_err, "Interrupted.\n")
    except Exception as exc:
        err_det = (
            exc.detail
            if isinstance(exc, YscbError)
            else ErrorDetail(ErrorCode.BUSINESS_FAILURE, safe_exception_summary(exc), source_task=task_entry.task_id.value)
        )
        exit_code = _map_error_exit_code(err_det.code)
        outcome = TaskOutcome(ok=False, error=err_det)
        if (flags.json_output or json_mode_requested) and not emitted_ready:
            _write_json_outcome(eff_out, outcome)
        else:
            exc_msg = f"Error [{err_det.code.value}]: {err_det.message}\n"
            if err_det.remediation:
                exc_msg += f"Hint: {err_det.remediation}\n"
            _safe_write_cli_stream(eff_err, exc_msg)
    finally:
        if session is not None and not session_closed:
            try:
                session.close()
            except (YscbError, OSError):
                pass
            finally:
                if post_close_rc is None:
                    try:
                        post_close_rc = session.consume_post_close_exit_code()
                    except AttributeError:
                        post_close_rc = None

        if post_close_rc is not None and outcome.ok:
            exit_code = int(post_close_rc)

        snap = root_profiler.snapshot()
        duration_ms = round(max(0.0, (time.perf_counter_ns() - cli_entry_ns) / 1_000_000.0), 4)
        rss_after = _fnd.read_process_rss_kb() if flight_enabled else 0
        if not outcome.executed_hot or not flight_enabled:
            eff_boot_id = ""
        elif initial_boot_id and not task_entry.task_id.value.startswith("core.daemon"):
            eff_boot_id = initial_boot_id
        else:
            eff_boot_id = _read_live_daemon_boot_id(yscb_root) or initial_boot_id
        exec_mode_out = "hot" if outcome.executed_hot else "cold"
        dispatched_tasks = _collect_dispatched_tasks_from_tree(task_entry.task_id.value, snap)
        err_obj = outcome.error if not outcome.ok else None
        err_code = err_obj.code.value if err_obj is not None else ""
        attach_diag = (not outcome.ok) or (duration_ms >= flight_cfg.slow_threshold_ms)
        try:
            if flight_router is not None and flight_router.enabled:
                out_ts, out_ms = _now_utc_and_epoch_ms()
                flight_router.record_daily(
                    _fnd.DailyEventRecord(
                        ts_utc=out_ts,
                        epoch_ms=out_ms,
                        kind="OUT",
                        trace_id=trace_id,
                        daemon_boot_id=eff_boot_id,
                        pid=os.getpid(),
                        exec_mode=exec_mode_out,
                        module=task_entry.task_id.module_id.value,
                        task_id=task_entry.task_id.value,
                        level=LogLevel.INFO if outcome.ok else LogLevel.ERROR,
                        ok=outcome.ok,
                        duration_ms=duration_ms,
                        exit_code=exit_code,
                        message=(
                            _scrub_log_text(err_obj.message, raw_approve_token=flags.approve_token)
                            if err_obj is not None
                            else f"cli_done:{task_entry.task_id.value}"
                        ),
                    )
                )
                is_long_lived_daemon_proc = (
                    task_entry.task_id.value == "core.daemon.start"
                    and any(a in ("--supervisor", "--console") for a in argv_tup)
                )
                if not is_long_lived_daemon_proc:
                    flight_router.record_perf(
                        _fnd.ExecutionTraceRecord(
                            ts_utc=out_ts,
                            epoch_ms=out_ms,
                            trace_id=trace_id,
                            daemon_boot_id=eff_boot_id,
                            pid=os.getpid(),
                            task_id=task_entry.task_id.value,
                            args=_fnd.redact_cli_args(argv_tup),
                            caller_mode=caller_env.mode.value,
                            caller_cwd=str(eff_cwd),
                            executed_hot=outcome.executed_hot,
                            exit_code=exit_code,
                            ok=outcome.ok,
                            duration_ms=duration_ms,
                            rss_kb=rss_after,
                            rss_delta_kb=rss_after - rss_before,
                            mem_tracked=eff_profile_mem,
                            dispatched_tasks=dispatched_tasks,
                            profiler_tree=snap,
                            error_code=err_code,
                            error_detail=(
                                _redacted_error_detail_dict(err_obj, raw_approve_token=flags.approve_token)
                                if attach_diag
                                else None
                            ),
                            runtime_snapshot=(
                                {
                                    "caller_mode": caller_env.mode.value,
                                    "executed_hot": outcome.executed_hot,
                                    "exit_code": exit_code,
                                }
                                if attach_diag
                                else None
                            ),
                        )
                    )
        finally:
            if flight_router is not None:
                flight_router.close()
        if show_profile_stderr:
            _safe_write_cli_stream(eff_err, _fnd.render_profiler_tree(snap, include_mem=eff_profile_mem) + "\n")

    scanned_offline: Optional[bool] = None
    for tok in argv_tup[:dd_stop]:
        tok_low = tok.lower()
        if tok_low == "--offline":
            scanned_offline = True
        elif tok_low == "--no-offline":
            scanned_offline = False
        elif tok_low.startswith("--offline="):
            raw_ov = tok.split("=", 1)[1].strip().lower()
            if raw_ov in {"1", "true", "yes", "on"}:
                scanned_offline = True
            elif raw_ov in {"0", "false", "no", "off"}:
                scanned_offline = False
    offline_cli_requested = (
        bool(route.normalized_input["offline"])
        if "offline" in route.normalized_input
        else bool(scanned_offline)
    )
    try:
        _maybe_emit_update_notice(
            host_dir,
            yscb_root,
            env_map,
            eff_err,
            suppress=(
                flags.json_output
                or offline_cli_requested
                or cancel_token.is_cancelled
                or exit_code == 130
                or emitted_ready
            ),
        )
    except (KeyboardInterrupt, BrokenPipeError):
        pass
    try:
        _maybe_emit_module_drift_notice(
            host_dir,
            yscb_root,
            eff_err,
            suppress=(
                flags.json_output
                or cancel_token.is_cancelled
                or exit_code == 130
                or emitted_ready
                or task_entry.task_id.value in _DRIFT_NOTICE_SUPPRESSED_TASKS
            ),
            cfg_store=shared_cfg_store,
            host_doc=sec_policy.host_doc,
            hloc_doc=sec_policy.hloc_doc,
            host_corrupt=sec_policy.host_corrupt,
        )
    except (KeyboardInterrupt, BrokenPipeError):
        pass
    return exit_code
