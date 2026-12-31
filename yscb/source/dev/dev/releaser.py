"""Dev 2.0 宣告式變更集、唯讀 manifest 穿隧、純淨發布與 index-patch 引擎。

職責邊界：純 ScopedVfs 與純 SDK 實作（零 git 子行程、零下游發布管線假設），
管理 <mod>/.changes/*.json、穿隧改寫唯讀保護之 manifest.json 與 module.release://<mod>/index.json，
並於發布後依依賴 DAG 拓撲順序發射 DEV_MODULE_RELEASED_EVENT。
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import secrets
from typing import Final, Mapping, Optional, Sequence

from core.surface.sdk import DagCycleError, DagNodeSpec, ErrorCode, ProgressEvent, TaskContext, YscbError, compile_dag
from core.surface.sdk.advanced import ModuleId, SemVer4, VersionConstraint

from .builder import package_module_zip_bytes
from .checker import (
    MANIFEST_ALLOWED_KEYS,
    OPTIONAL_ALLOWED_KEYS,
    RESERVED_NON_MODULE_IDS,
    check_single_module,
    has_control_chars,
    is_valid_pip_spec,
    normalize_pip_key,
    validate_check_config,
)
from .discovery import VENV_GROUP_RE, discover_source_modules
from .models import (
    DEV_MODULE_RELEASED_EVENT,
    ChangeAddInput,
    ChangeAddOutput,
    ChangeClearInput,
    ChangeClearOutput,
    ChangeListInput,
    ChangeListOutput,
    ChangeRecord,
    CheckConfig,
    CheckFinding,
    DevConfig,
    IndexPatchInput,
    IndexPatchOutput,
    ManifestDepInput,
    ManifestPipInput,
    ManifestSetInput,
    ManifestShowInput,
    ManifestShowOutput,
    ManifestUpdateOutput,
    ModuleChangesSummary,
    ModuleReleaseCheckReport,
    ModuleReleasedEventPayload,
    ReleaseCheckInput,
    ReleaseCheckOutput,
    ReleaseModuleInput,
    ReleaseModuleOutput,
    ReleaseRetentionConfig,
    ReleasedModuleRecord,
    TestModuleInput,
)
from .tester import run_tests

_BUMP_RANK: Final[Mapping[str, int]] = {
    "revision": 1,
    "patch": 2,
    "minor": 3,
    "major": 4,
}
_URGENCY_RANK: Final[Mapping[str, int]] = {
    "optional": 1,
    "recommended": 2,
    "critical": 3,
}
_VALID_STATUSES: Final[frozenset[str]] = frozenset({"active", "pruned"})


def _parse_module_id(raw: str) -> ModuleId:
    """驗證並解析 ModuleId（阻擋系統保留非模組名），非法時拋 CODEC_VALIDATION_FAILED。"""
    clean = raw.strip() if isinstance(raw, str) else ""
    try:
        mid = ModuleId(clean)
    except ValueError as exc:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid module ID '{raw}': {exc}") from exc
    if mid.value in RESERVED_NON_MODULE_IDS:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Reserved non-module ID '{mid.value}' is not allowed.")
    return mid


def _parse_semver4(raw: str, *, label: str) -> SemVer4:
    """驗證並解析四段式 SemVer4，非法時拋 CONFIG_INVALID。"""
    try:
        return SemVer4.parse(raw.strip())
    except ValueError as exc:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid SemVer4 in {label} ({raw!r}): {exc}") from exc


def _bump_semver4(ver: SemVer4, level: str) -> SemVer4:
    """依 major/minor/patch/revision 確定性遞增 SemVer4。"""
    if level == "major":
        return SemVer4(ver.major + 1, 0, 0, 0)
    if level == "minor":
        return SemVer4(ver.major, ver.minor + 1, 0, 0)
    if level == "patch":
        return SemVer4(ver.major, ver.minor, ver.patch + 1, 0)
    if level == "revision":
        return SemVer4(ver.major, ver.minor, ver.patch, ver.revision + 1)
    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unsupported bump level: {level!r}")


def _manifest_uri(mod_id: str) -> str:
    return f"module.source://{mod_id}/manifest.json"


def _changes_dir_uri(mod_id: str) -> str:
    return f"module.source://{mod_id}/.changes"


def _release_dir_uri(mod_id: str) -> str:
    return f"module.release://{mod_id}"


def _release_index_uri(mod_id: str) -> str:
    return f"module.release://{mod_id}/index.json"


def _load_manifest_dict(ctx: TaskContext, mod_id: str) -> dict[str, object]:
    """讀取並以 12 鍵閉集驗證 module.source://<mod>/manifest.json 物件。"""
    uri = _manifest_uri(mod_id)
    if not ctx.vfs.exists(uri) or ctx.vfs.stat(uri).is_dir:
        raise YscbError(ErrorCode.BUSINESS_FAILURE, f"manifest.json not found for module '{mod_id}' ({uri}).")
    try:
        raw_obj = json.loads(ctx.vfs.read_text(uri))
    except (OSError, ValueError, YscbError) as exc:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Failed to parse {uri}: {exc}") from exc
    if not isinstance(raw_obj, dict):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Expected JSON object in {uri}.")
    unknown_keys = sorted(str(k) for k in raw_obj.keys() if k not in MANIFEST_ALLOWED_KEYS)
    if unknown_keys:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Unknown key(s) in {uri}: {', '.join(unknown_keys)}.",
        )
    return dict(raw_obj)


def _write_manifest_tunneled(ctx: TaskContext, mod_id: str, doc: Mapping[str, object]) -> str:
    """透過唯讀穿隧原子覆寫 module.source://<mod>/manifest.json 並保留穩定 UTF-8 LF 格式。"""
    uri = _manifest_uri(mod_id)
    rendered = json.dumps(dict(doc), indent=2, ensure_ascii=False) + "\n"
    ctx.vfs.write_text_through_readonly(uri, rendered)
    return uri


def _load_changes(ctx: TaskContext, mod_id: str) -> tuple[ChangeRecord, ...]:
    """讀取並嚴格校驗 module.source://<mod>/.changes/*.json（依檔名排序）。"""
    c_dir = _changes_dir_uri(mod_id)
    if not ctx.vfs.exists(c_dir) or not ctx.vfs.stat(c_dir).is_dir:
        return ()
    entries = sorted(ctx.vfs.iter_entries(c_dir, recursive=False), key=lambda u: u.rel_path)
    records: list[ChangeRecord] = []
    for ent_uri in entries:
        st = ctx.vfs.stat(ent_uri)
        if not st.exists or st.is_dir:
            continue
        fname = ent_uri.rel_path.rsplit("/", 1)[-1]
        if not fname.endswith(".json"):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Unexpected non-JSON file in '{c_dir}': {fname}",
            )
        try:
            doc = json.loads(ctx.vfs.read_text(ent_uri))
        except (OSError, ValueError, YscbError) as exc:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Malformed change file '{ent_uri}': {exc}") from exc
        if not isinstance(doc, dict):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Change file '{ent_uri}' must be a JSON object.")
        bump = doc.get("bump")
        urgency = doc.get("urgency", "recommended")
        summary = doc.get("summary")
        created_at = doc.get("created_at", "")
        if not isinstance(bump, str) or bump not in _BUMP_RANK:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid 'bump' ({bump!r}) in '{ent_uri}'.")
        if not isinstance(urgency, str) or urgency not in _URGENCY_RANK:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid 'urgency' ({urgency!r}) in '{ent_uri}'.")
        if not isinstance(summary, str) or not summary.strip() or has_control_chars(summary.strip()):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Missing, empty, or invalid control-char 'summary' in '{ent_uri}'.")
        if not isinstance(created_at, str):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid 'created_at' in '{ent_uri}'.")
        records.append(
            ChangeRecord(
                filename=fname,
                bump=bump,
                urgency=urgency,
                summary=summary.strip(),
                created_at=created_at.strip(),
            )
        )
    return tuple(records)


def _fold_changes(current_ver: SemVer4, changes: Sequence[ChangeRecord]) -> tuple[SemVer4, str, str, str]:
    """確定性折疊多筆變更集：取最高升版幅度、最高緊急度與保序去重摘要。"""
    if not changes:
        raise YscbError(ErrorCode.BUSINESS_FAILURE, "No pending changes to fold.")
    best_bump = max((c.bump for c in changes), key=lambda b: _BUMP_RANK[b])
    best_urgency = max((c.urgency for c in changes), key=lambda u: _URGENCY_RANK[u])
    seen_summaries: list[str] = []
    for item in changes:
        if item.summary not in seen_summaries:
            seen_summaries.append(item.summary)
    target_ver = _bump_semver4(current_ver, best_bump)
    return (target_ver, best_bump, best_urgency, "; ".join(seen_summaries))


def add_change(ctx: TaskContext, req: ChangeAddInput) -> ChangeAddOutput:
    """於 module.source://<mod>/.changes/ 寫入一筆獨立開發期變更碎片檔。"""
    mid = _parse_module_id(req.name)
    _ = _load_manifest_dict(ctx, mid.value)
    selected = [
        lvl
        for lvl, flag in (
            ("major", req.major),
            ("minor", req.minor),
            ("patch", req.patch),
            ("revision", req.revision),
        )
        if flag
    ]
    if len(selected) != 1:
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            "Specify exactly one bump level flag: --major, --minor, --patch, or --revision.",
        )
    bump = selected[0]
    urgency = req.urgency.strip().lower()
    if urgency not in _URGENCY_RANK:
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            f"Invalid urgency '{req.urgency}': must be critical, recommended, or optional.",
        )
    summary = req.summary.strip()
    if not summary or has_control_chars(summary):
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            "Change summary (--summary / -m) must be a non-empty single-line string without control characters.",
        )
    now_dt = datetime.now(timezone.utc)
    created_at = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    ts_token = now_dt.strftime("%Y%m%dT%H%M%SZ")
    rand_hex = secrets.token_hex(3)
    filename = f"{ts_token}_{rand_hex}.json"
    c_dir = _changes_dir_uri(mid.value)
    ctx.vfs.mkdir(c_dir, parents=True)
    change_uri = f"{c_dir}/{filename}"
    payload = {
        "bump": bump,
        "urgency": urgency,
        "summary": summary,
        "created_at": created_at,
    }
    ctx.vfs.write_text(change_uri, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return ChangeAddOutput(
        module_id=mid.value,
        filename=filename,
        change_uri=change_uri,
        bump=bump,
        urgency=urgency,
        summary=summary,
        created_at=created_at,
    )


def list_changes(ctx: TaskContext, req: ChangeListInput) -> ChangeListOutput:
    """列出單一或全部具待消費變更集之模組與折疊後目標版號預覽。"""
    targets: list[str]
    if req.name is not None and req.name.strip():
        targets = [_parse_module_id(req.name).value]
    else:
        targets = list(discover_source_modules(ctx))
    summaries: list[ModuleChangesSummary] = []
    explicit_single = req.name is not None and bool(req.name.strip())
    for mod_id in targets:
        changes = _load_changes(ctx, mod_id)
        if not changes and not explicit_single:
            continue
        mf = _load_manifest_dict(ctx, mod_id)
        cur_ver = _parse_semver4(str(mf.get("version", "")), label=f"{mod_id}/manifest.json")
        if changes:
            tgt_ver, bump, urgency, _ = _fold_changes(cur_ver, changes)
            summaries.append(
                ModuleChangesSummary(
                    module_id=mod_id,
                    current_version=str(cur_ver),
                    target_version=str(tgt_ver),
                    bump=bump,
                    urgency=urgency,
                    changes=changes,
                )
            )
        else:
            summaries.append(
                ModuleChangesSummary(
                    module_id=mod_id,
                    current_version=str(cur_ver),
                    changes=(),
                )
            )
    return ChangeListOutput(modules=tuple(summaries))


def clear_changes(ctx: TaskContext, req: ChangeClearInput) -> ChangeClearOutput:
    """清空指定模組 module.source://<mod>/.changes/ 內全部待消費變更碎片檔。"""
    mid = _parse_module_id(req.name)
    _ = _load_manifest_dict(ctx, mid.value)
    c_dir = _changes_dir_uri(mid.value)
    if not ctx.vfs.exists(c_dir) or not ctx.vfs.stat(c_dir).is_dir:
        return ChangeClearOutput(module_id=mid.value, cleared_count=0, cleared_files=())
    cleared: list[str] = []
    for ent_uri in sorted(ctx.vfs.iter_entries(c_dir, recursive=False), key=lambda u: u.rel_path):
        st = ctx.vfs.stat(ent_uri)
        if not st.exists or st.is_dir:
            continue
        cleared.append(ent_uri.rel_path.rsplit("/", 1)[-1])
        ctx.vfs.delete(ent_uri, recursive=False)
    return ChangeClearOutput(module_id=mid.value, cleared_count=len(cleared), cleared_files=tuple(cleared))


def _extract_str_map(raw: object, *, label: str) -> dict[str, str]:
    """將 manifest 內依賴欄位正規化為 dict[str, str]。"""
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Field '{label}' must be a JSON object.")
    out: dict[str, str] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Field '{label}' must map string to string.")
        out[k] = v
    return out


def _extract_optional_map(raw: object) -> dict[str, dict[str, str]]:
    """將 manifest.json v2 之 optional 欄位正規化為 {mod_id: {'version': str[, 'hint': str]}}。"""
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise YscbError(ErrorCode.CONFIG_INVALID, "Field 'optional' must be a JSON object.")
    out: dict[str, dict[str, str]] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not isinstance(v, Mapping):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Field 'optional[{k!r}]' must be a JSON object with 'version' and optional 'hint'.",
            )
        bad_opt_keys = sorted(str(ok) for ok in v.keys() if ok not in OPTIONAL_ALLOWED_KEYS)
        if bad_opt_keys:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Unknown key(s) in optional[{k!r}]: {', '.join(bad_opt_keys)}.",
            )
        ver = v.get("version")
        if not isinstance(ver, str):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Field 'optional[{k!r}].version' must be a string.")
        entry: dict[str, str] = {"version": ver}
        if "hint" in v and v["hint"] is not None:
            hint_val = v["hint"]
            if not isinstance(hint_val, str):
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Field 'optional[{k!r}].hint' must be a string.")
            if hint_val:
                entry["hint"] = hint_val
        out[k] = entry
    return out


def show_manifest(ctx: TaskContext, req: ManifestShowInput) -> ManifestShowOutput:
    """唯讀檢視指定模組之 manifest.json。"""
    mid = _parse_module_id(req.name)
    mf = _load_manifest_dict(ctx, mid.value)
    raw_onb = mf.get("onboarding", [])
    onboarding: tuple[str, ...] = tuple(str(x) for x in raw_onb) if isinstance(raw_onb, list) else ()
    raw_vg = mf.get("venv_group")
    venv_group = str(raw_vg) if isinstance(raw_vg, str) and raw_vg.strip() else None
    opt_entries = _extract_optional_map(mf.get("optional"))
    opt_display = {
        k: (f"{v['version']} ({v['hint']})" if v.get("hint") else v["version"])
        for k, v in opt_entries.items()
    }
    return ManifestShowOutput(
        module_id=str(mf.get("id", mid.value)),
        version=str(mf.get("version", "")),
        description=str(mf.get("description", "")),
        entry=str(mf.get("entry", "module_entry.py")),
        venv_group=venv_group,
        eager_warmup=bool(mf.get("eager_warmup", False)),
        dependencies=_extract_str_map(mf.get("dependencies"), label="dependencies"),
        optional=opt_display,
        pip_dependencies=_extract_str_map(mf.get("pip_dependencies"), label="pip_dependencies"),
        onboarding=onboarding,
    )


def set_manifest(ctx: TaskContext, req: ManifestSetInput) -> ManifestUpdateOutput:
    """穿隧更新 manifest.json 之非版號受管欄位（嚴禁修改 version）。"""
    mid = _parse_module_id(req.name)
    if req.venv_group is not None and req.clear_venv_group:
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            "Cannot specify both --venv-group and --clear-venv-group.",
        )
    mf = _load_manifest_dict(ctx, mid.value)
    updated: list[str] = []

    if req.description is not None:
        desc = req.description.strip()
        if not desc or has_control_chars(desc):
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, "--description cannot be empty or contain control characters.")
        if mf.get("description") != desc:
            mf["description"] = desc
            updated.append("description")

    if req.entry is not None:
        ent = req.entry.strip().replace("\\", "/")
        if not ent or ent.startswith("/") or any(seg in ("", ".", "..") for seg in ent.split("/")) or has_control_chars(ent):
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid manifest entry path: {req.entry!r}")
        entry_uri = f"module.source://{mid.value}/{ent}"
        if not ctx.vfs.exists(entry_uri) or ctx.vfs.stat(entry_uri).is_dir:
            raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Entry file does not exist: {entry_uri}")
        if mf.get("entry") != ent:
            mf["entry"] = ent
            updated.append("entry")

    if req.clear_venv_group:
        if "venv_group" in mf:
            del mf["venv_group"]
            updated.append("venv_group")
    elif req.venv_group is not None:
        vg = req.venv_group.strip()
        if VENV_GROUP_RE.fullmatch(vg) is None or vg.lower().startswith("mod_"):
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Invalid venv_group {req.venv_group!r}: must match ^[A-Za-z0-9_-]+$ and not start with 'mod_'.",
            )
        if mf.get("venv_group") != vg:
            mf["venv_group"] = vg
            updated.append("venv_group")

    if req.eager_warmup is not None:
        if mf.get("eager_warmup") is not req.eager_warmup:
            mf["eager_warmup"] = req.eager_warmup
            updated.append("eager_warmup")

    if req.onboarding is not None:
        cleaned_ob: list[str] = []
        for raw_item in req.onboarding:
            item_s = raw_item.strip()
            if not item_s or has_control_chars(item_s):
                raise YscbError(
                    ErrorCode.CODEC_VALIDATION_FAILED,
                    "--onboarding entries cannot be empty or contain control characters.",
                )
            cleaned_ob.append(item_s)
        if mf.get("onboarding") != cleaned_ob:
            mf["onboarding"] = cleaned_ob
            updated.append("onboarding")

    uri = _manifest_uri(mid.value)
    if not updated:
        return ManifestUpdateOutput(module_id=mid.value, manifest_uri=uri, changed=False, updated_fields=())
    _write_manifest_tunneled(ctx, mid.value, mf)
    return ManifestUpdateOutput(module_id=mid.value, manifest_uri=uri, changed=True, updated_fields=tuple(updated))


def _require_valid_version_constraint(raw_constraint: object) -> str:
    """驗證非空且合法之 VersionConstraint 字串，失敗拋 CODEC_VALIDATION_FAILED。"""
    raw_c = raw_constraint.strip() if isinstance(raw_constraint, str) else ""
    if not raw_c:
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            "Version constraint is required unless --remove is specified.",
        )
    try:
        _ = VersionConstraint.parse(raw_c)
    except ValueError as exc:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid version constraint {raw_c!r}: {exc}") from exc
    return raw_c


def update_manifest_dep(ctx: TaskContext, req: ManifestDepInput) -> ManifestUpdateOutput:
    """穿隧新增、更新或移除 manifest.json 之 dependencies / optional 項目。"""
    mid = _parse_module_id(req.name)
    dep_mid = _parse_module_id(req.dep_module)
    if dep_mid == mid:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Module '{mid.value}' cannot depend on itself.")
    if req.hint is not None and not req.optional:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, "--hint can only be used together with --optional.")
    field_key = "optional" if req.optional else "dependencies"
    mf = _load_manifest_dict(ctx, mid.value)
    uri = _manifest_uri(mid.value)

    if req.optional:
        opt_deps = _extract_optional_map(mf.get("optional"))
        if req.remove:
            if dep_mid.value not in opt_deps:
                return ManifestUpdateOutput(module_id=mid.value, manifest_uri=uri, changed=False, updated_fields=())
            del opt_deps[dep_mid.value]
            mf["optional"] = dict(sorted(opt_deps.items()))
            _write_manifest_tunneled(ctx, mid.value, mf)
            return ManifestUpdateOutput(module_id=mid.value, manifest_uri=uri, changed=True, updated_fields=("optional",))
        raw_c = _require_valid_version_constraint(req.constraint)
        new_entry: dict[str, str] = {"version": raw_c}
        if req.hint is not None:
            clean_hint = req.hint.strip()
            if has_control_chars(clean_hint):
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, "Optional dependency --hint cannot contain control characters.")
            if clean_hint:
                new_entry["hint"] = clean_hint
        elif dep_mid.value in opt_deps and "hint" in opt_deps[dep_mid.value]:
            new_entry["hint"] = opt_deps[dep_mid.value]["hint"]
        if opt_deps.get(dep_mid.value) == new_entry:
            return ManifestUpdateOutput(module_id=mid.value, manifest_uri=uri, changed=False, updated_fields=())
        opt_deps[dep_mid.value] = new_entry
        mf["optional"] = dict(sorted(opt_deps.items()))
        _write_manifest_tunneled(ctx, mid.value, mf)
        return ManifestUpdateOutput(module_id=mid.value, manifest_uri=uri, changed=True, updated_fields=("optional",))

    deps = _extract_str_map(mf.get(field_key), label=field_key)
    if req.remove:
        if dep_mid.value not in deps:
            return ManifestUpdateOutput(module_id=mid.value, manifest_uri=uri, changed=False, updated_fields=())
        del deps[dep_mid.value]
        mf[field_key] = dict(sorted(deps.items()))
        _write_manifest_tunneled(ctx, mid.value, mf)
        return ManifestUpdateOutput(module_id=mid.value, manifest_uri=uri, changed=True, updated_fields=(field_key,))

    raw_c = _require_valid_version_constraint(req.constraint)
    if deps.get(dep_mid.value) == raw_c:
        return ManifestUpdateOutput(module_id=mid.value, manifest_uri=uri, changed=False, updated_fields=())
    deps[dep_mid.value] = raw_c
    mf[field_key] = dict(sorted(deps.items()))
    _write_manifest_tunneled(ctx, mid.value, mf)
    return ManifestUpdateOutput(module_id=mid.value, manifest_uri=uri, changed=True, updated_fields=(field_key,))


def update_manifest_pip(ctx: TaskContext, req: ManifestPipInput) -> ManifestUpdateOutput:
    """穿隧新增、更新或移除 manifest.json 之 pip_dependencies 項目（對齊 Core 2.0 PEP 503/440 正規化）。"""
    mid = _parse_module_id(req.name)
    canon_pkg = normalize_pip_key(req.package)
    if canon_pkg is None:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid PEP 503 package name: {req.package!r}")
    mf = _load_manifest_dict(ctx, mid.value)
    pips = _extract_str_map(mf.get("pip_dependencies"), label="pip_dependencies")
    uri = _manifest_uri(mid.value)

    matching_keys = [k for k in pips if normalize_pip_key(k) == canon_pkg]
    if req.remove:
        if not matching_keys:
            return ManifestUpdateOutput(module_id=mid.value, manifest_uri=uri, changed=False, updated_fields=())
        for mk in matching_keys:
            del pips[mk]
        mf["pip_dependencies"] = dict(sorted(pips.items()))
        _write_manifest_tunneled(ctx, mid.value, mf)
        return ManifestUpdateOutput(
            module_id=mid.value, manifest_uri=uri, changed=True, updated_fields=("pip_dependencies",)
        )

    spec = req.constraint.strip() if isinstance(req.constraint, str) else ""
    if not is_valid_pip_spec(spec):
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid PEP 440 specifier for '{canon_pkg}': {spec!r}")
    if matching_keys == [canon_pkg] and pips.get(canon_pkg) == spec:
        return ManifestUpdateOutput(module_id=mid.value, manifest_uri=uri, changed=False, updated_fields=())
    for mk in matching_keys:
        del pips[mk]
    pips[canon_pkg] = spec
    mf["pip_dependencies"] = dict(sorted(pips.items()))
    _write_manifest_tunneled(ctx, mid.value, mf)
    return ManifestUpdateOutput(
        module_id=mid.value, manifest_uri=uri, changed=True, updated_fields=("pip_dependencies",)
    )


def _validate_retention_config(cfg: ReleaseRetentionConfig) -> None:
    """驗證 config://dev release.retention 雙軸上限（None 或 >= 1 之純整數）。"""
    for label, val in (
        ("release.retention.max_revisions_per_triplet", cfg.max_revisions_per_triplet),
        ("release.retention.max_triplets", cfg.max_triplets),
    ):
        if val is not None and (isinstance(val, bool) or not isinstance(val, int) or val < 1):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"{label} must be null or integer >= 1, got {val!r}.")


def _read_release_index(ctx: TaskContext, mod_id: str) -> Optional[dict[str, object]]:
    """讀取 module.release://<mod>/index.json；不存在回 None，損毀拋 CONFIG_INVALID。"""
    idx_uri = _release_index_uri(mod_id)
    if not ctx.vfs.exists(idx_uri) or ctx.vfs.stat(idx_uri).is_dir:
        return None
    try:
        raw = json.loads(ctx.vfs.read_text(idx_uri))
    except (OSError, ValueError, YscbError) as exc:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Failed to parse {idx_uri}: {exc}") from exc
    if not isinstance(raw, dict):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Expected JSON object in {idx_uri}.")
    return dict(raw)


def _collect_known_versions(ctx: TaskContext, mod_id: str) -> set[SemVer4]:
    """收集 index.json（versions + releases 含 pruned/yanked）與現有 .zip 之全部已知已發布版本。"""
    known: set[SemVer4] = set()
    idx_doc = _read_release_index(ctx, mod_id)
    if idx_doc is not None:
        raw_vers = idx_doc.get("versions")
        if isinstance(raw_vers, list):
            for item in raw_vers:
                if isinstance(item, str) and item.strip():
                    known.add(_parse_semver4(item, label=f"{mod_id}/index.json:versions"))
        raw_rels = idx_doc.get("releases")
        if isinstance(raw_rels, dict):
            for key in raw_rels.keys():
                if isinstance(key, str) and key.strip():
                    known.add(_parse_semver4(key, label=f"{mod_id}/index.json:releases"))
    rel_dir = _release_dir_uri(mod_id)
    if ctx.vfs.exists(rel_dir) and ctx.vfs.stat(rel_dir).is_dir:
        for ent_uri in ctx.vfs.iter_entries(rel_dir, recursive=False):
            st = ctx.vfs.stat(ent_uri)
            if not st.exists or st.is_dir:
                continue
            fname = ent_uri.rel_path.rsplit("/", 1)[-1]
            if fname.endswith(".zip"):
                stem = fname[:-4]
                try:
                    known.add(SemVer4.parse(stem))
                except ValueError:
                    pass
    return known


def _topological_sort_modules(ctx: TaskContext, target_mods: Sequence[str]) -> tuple[str, ...]:
    """依 manifest.json 硬依賴 dependencies 委派 compile_dag 將目標模組正序排序（遇環拋 BUSINESS_FAILURE；雙向 optional 軟貢獻不視為硬環）。"""
    target_set = set(target_mods)
    dag_nodes: list[DagNodeSpec[str]] = []
    for mod_id in sorted(target_set):
        mf = _load_manifest_dict(ctx, mod_id)
        deps: list[str] = []
        raw_d = mf.get("dependencies")
        if isinstance(raw_d, Mapping):
            for dk in raw_d.keys():
                if isinstance(dk, str) and dk in target_set and dk != mod_id and dk not in deps:
                    deps.append(dk)
        dag_nodes.append(DagNodeSpec(id=mod_id, after=tuple(sorted(deps))))
    try:
        return compile_dag(dag_nodes, missing_target="error", on_cycle="error").order
    except DagCycleError as exc:
        cycle = " -> ".join(exc.cycle)
        raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Cyclic module dependency detected: {cycle}") from exc


def _evaluate_single_release_check(
    ctx: TaskContext,
    mod_id: str,
    *,
    sibling_modules: frozenset[str],
    check_config: CheckConfig,
    with_tests: bool,
    all_scopes: bool,
    py_audit_cache: Optional[dict[tuple[object, ...], tuple[CheckFinding, ...]]] = None,
    py_stat_memo: Optional[dict[tuple[str, str], tuple[int, int, int, str]]] = None,
) -> tuple[ModuleReleaseCheckReport, Optional[SemVer4], str, str, str, tuple[ChangeRecord, ...]]:
    """執行單一模組發布預檢（Gate 1 靜態合規、Gate 2 變更集、Gate 3 版號單調性、選配測試）。"""
    errors: list[str] = []
    try:
        mf = _load_manifest_dict(ctx, mod_id)
        cur_ver = _parse_semver4(str(mf.get("version", "")), label=f"{mod_id}/manifest.json")
    except YscbError as exc:
        return (
            ModuleReleaseCheckReport(module_id=mod_id, ok=False, errors=(exc.detail.message,)),
            None,
            "",
            "",
            "",
            (),
        )

    chk = check_single_module(
        ctx,
        mod_id,
        static_only=False,
        strict=False,
        sibling_modules=sibling_modules,
        check_config=check_config,
        py_audit_cache=py_audit_cache,
        py_stat_memo=py_stat_memo,
    )
    if not chk.ok:
        first_msg = chk.issues[0].message if chk.issues else "static check failed"
        errors.append(f"Gate 1 (Static Check): {chk.fail_count} fail(s), first: {first_msg}")

    changes: tuple[ChangeRecord, ...] = ()
    target_ver: Optional[SemVer4] = None
    bump = ""
    urgency = ""
    summary = ""
    try:
        changes = _load_changes(ctx, mod_id)
        if not changes:
            errors.append(
                f"Gate 2 (Changeset): No pending changes under module.source://{mod_id}/.changes/. "
                f"Run 'yscb dev change add {mod_id} --patch -m \"...\"' first."
            )
        else:
            target_ver, bump, urgency, summary = _fold_changes(cur_ver, changes)
    except YscbError as exc:
        errors.append(f"Gate 2 (Changeset): {exc.detail.message}")

    if target_ver is not None:
        try:
            known = _collect_known_versions(ctx, mod_id)
            if target_ver in known:
                errors.append(f"Gate 3 (Immutability): Target version '{target_ver}' already exists in release ledger.")
            elif known:
                highest = max(known)
                if target_ver <= highest:
                    errors.append(
                        f"Gate 3 (Monotonicity): Target version '{target_ver}' must be strictly greater than "
                        f"highest released version '{highest}'."
                    )
        except YscbError as exc:
            errors.append(f"Gate 3 (Ledger): {exc.detail.message}")

    if with_tests and not errors:
        t_out = run_tests(ctx, TestModuleInput(name=mod_id, all_scopes=all_scopes, no_check=True))
        if not t_out.all_ok:
            errors.append(f"Gate 4 (Tests): dev test failed for '{mod_id}'.")

    rep = ModuleReleaseCheckReport(
        module_id=mod_id,
        ok=not errors,
        current_version=str(cur_ver),
        target_version=str(target_ver) if target_ver is not None else "",
        bump=bump,
        urgency=urgency,
        change_count=len(changes),
        errors=tuple(errors),
    )
    return (rep, target_ver, bump, urgency, summary, changes)


def _resolve_release_targets(
    ctx: TaskContext,
    raw_name: Optional[str],
    all_flag: bool,
    *,
    cmd_hint: str,
    allow_empty: bool = False,
) -> tuple[tuple[str, ...], frozenset[str]]:
    """解析單一模組或 --all（篩選具待消費 .changes/ 之模組並依 DAG 排序）。"""
    clean_name = raw_name.strip() if isinstance(raw_name, str) else ""
    if bool(clean_name) == bool(all_flag):
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            "Specify either a module name or --all, but not both.",
            remediation=f"Run 'yscb dev {cmd_hint} <module>' or 'yscb dev {cmd_hint} --all'.",
        )
    discovered = discover_source_modules(ctx)
    sibling_set = frozenset(discovered)
    if all_flag:
        pending = [mod_id for mod_id in discovered if _load_changes(ctx, mod_id)]
        if not pending:
            if allow_empty:
                return ((), sibling_set)
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                "No modules with pending changes found under module.source://<mod>/.changes/.",
            )
        return (_topological_sort_modules(ctx, pending), sibling_set)
    mid = _parse_module_id(clean_name)
    return ((mid.value,), sibling_set)


def check_releases(
    ctx: TaskContext,
    req: ReleaseCheckInput,
    *,
    py_audit_cache: Optional[dict[tuple[object, ...], tuple[CheckFinding, ...]]] = None,
    py_stat_memo: Optional[dict[tuple[str, str], tuple[int, int, int, str]]] = None,
) -> ReleaseCheckOutput:
    """執行單一或全量待發布模組之發布就緒預檢。"""
    dev_cfg = ctx.load_config(DevConfig)
    _ = validate_check_config(dev_cfg.check)
    _validate_retention_config(dev_cfg.release.retention)
    targets, sibling_set = _resolve_release_targets(ctx, req.name, req.all, cmd_hint="release-check")
    total_mods = len(targets)
    reports: list[ModuleReleaseCheckReport] = []
    for idx, mod_id in enumerate(targets):
        ctx.report_progress(
            ProgressEvent(
                phase="validate",
                completed=idx,
                total=total_mods,
                message=f"{mod_id}: validating release gates",
            )
        )
        rep, _, _, _, _, _ = _evaluate_single_release_check(
            ctx,
            mod_id,
            sibling_modules=sibling_set,
            check_config=dev_cfg.check,
            with_tests=req.with_tests,
            all_scopes=req.all_scopes,
            py_audit_cache=py_audit_cache,
            py_stat_memo=py_stat_memo,
        )
        reports.append(rep)
    ctx.report_progress(
        ProgressEvent(
            phase="finalize",
            completed=total_mods,
            total=total_mods,
            message=f"validated {total_mods} module(s)",
        )
    )
    return ReleaseCheckOutput(reports=tuple(reports))


def _apply_retention_window(
    active_vers: Sequence[SemVer4],
    retention: ReleaseRetentionConfig,
) -> tuple[list[SemVer4], list[SemVer4]]:
    """依選配二維滑動視窗計算保留與淘汰清單；預設兩軸皆 None 表示全版本保留不刪檔。"""
    sorted_asc = sorted(set(active_vers))
    if retention.max_revisions_per_triplet is None and retention.max_triplets is None:
        return (sorted_asc, [])
    by_triplet: dict[tuple[int, int, int], list[SemVer4]] = {}
    for ver in sorted_asc:
        by_triplet.setdefault((ver.major, ver.minor, ver.patch), []).append(ver)
    ordered_triplets = sorted(by_triplet.keys(), reverse=True)
    allowed_triplets = (
        set(ordered_triplets[: retention.max_triplets])
        if retention.max_triplets is not None
        else set(ordered_triplets)
    )
    kept: list[SemVer4] = []
    pruned: list[SemVer4] = []
    for trip, items in by_triplet.items():
        desc_items = sorted(items, reverse=True)
        if trip not in allowed_triplets:
            pruned.extend(desc_items)
            continue
        if retention.max_revisions_per_triplet is not None:
            kept.extend(desc_items[: retention.max_revisions_per_triplet])
            pruned.extend(desc_items[retention.max_revisions_per_triplet :])
        else:
            kept.extend(desc_items)
    return (sorted(kept), sorted(pruned))


def _update_release_index_tunneled(
    ctx: TaskContext,
    mod_id: str,
    *,
    description: str,
    new_version: SemVer4,
    sha256: str,
    dependencies: Mapping[str, str],
    urgency: str,
    summary: str,
    retention: ReleaseRetentionConfig,
) -> tuple[str, tuple[str, ...]]:
    """穿隧更新 module.release://<mod>/index.json 並依選配 retention 修剪超窗 .zip。"""
    existing = _read_release_index(ctx, mod_id) or {}
    raw_rels = existing.get("releases")
    releases_map: dict[str, dict[str, object]] = {}
    if isinstance(raw_rels, dict):
        for k, v in raw_rels.items():
            if isinstance(k, str) and isinstance(v, dict):
                releases_map[k] = dict(v)

    new_ver_s = str(new_version)
    releases_map[new_ver_s] = {
        "version": new_ver_s,
        "sha256": sha256,
        "status": "active",
        "dependencies": dict(sorted(dependencies.items())),
        "urgency": urgency,
        "summary": summary,
        "yanked": False,
        "released_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    active_candidates: list[SemVer4] = []
    for k, entry in releases_map.items():
        if entry.get("status", "active") == "active":
            active_candidates.append(_parse_semver4(k, label=f"{mod_id}/index.json:releases"))

    kept_vers, pruned_vers = _apply_retention_window(active_candidates, retention)
    kept_set = {str(v) for v in kept_vers}
    pruned_strs = tuple(str(v) for v in pruned_vers)
    for pv in pruned_strs:
        if pv in releases_map:
            releases_map[pv]["status"] = "pruned"
    for kv in kept_set:
        if kv in releases_map:
            releases_map[kv]["status"] = "active"

    sorted_rel_keys = sorted(
        releases_map.keys(),
        key=lambda s: _parse_semver4(s, label=f"{mod_id}/index.json:releases"),
    )
    ordered_rels = {k: releases_map[k] for k in sorted_rel_keys}
    visible_versions = [
        str(v)
        for v in kept_vers
        if not bool(releases_map.get(str(v), {}).get("yanked", False))
    ]
    index_doc: dict[str, object] = {
        "module_id": mod_id,
        "description": description or str(existing.get("description", "")) or f"YS-Codebase module {mod_id}",
        "versions": visible_versions,
        "releases": ordered_rels,
    }
    idx_uri = _release_index_uri(mod_id)
    ctx.vfs.write_text_through_readonly(idx_uri, json.dumps(index_doc, indent=2, ensure_ascii=False) + "\n")
    return (idx_uri, pruned_strs)


def _release_single_module(
    ctx: TaskContext,
    mod_id: str,
    *,
    sibling_modules: frozenset[str],
    dev_cfg: DevConfig,
    dry_run: bool,
    with_tests: bool,
    all_scopes: bool,
    mod_idx: int = 0,
    total_mods: int = 1,
    py_audit_cache: Optional[dict[tuple[object, ...], tuple[CheckFinding, ...]]] = None,
    py_stat_memo: Optional[dict[tuple[str, str], tuple[int, int, int, str]]] = None,
) -> ReleasedModuleRecord:
    """單一模組純淨發布交易：預檢 -> 穿隧升版 -> 編譯打包 -> 寫 index.json -> 清 .changes -> 發射事件；失敗原子回滾。"""
    ctx.report_progress(
        ProgressEvent(
            phase="validate",
            completed=mod_idx,
            total=total_mods,
            message=f"{mod_id}: validating release gates",
        )
    )
    rep, target_ver, _bump, urgency, summary, changes = _evaluate_single_release_check(
        ctx,
        mod_id,
        sibling_modules=sibling_modules,
        check_config=dev_cfg.check,
        with_tests=with_tests,
        all_scopes=all_scopes,
        py_audit_cache=py_audit_cache,
        py_stat_memo=py_stat_memo,
    )
    if not rep.ok or target_ver is None:
        return ReleasedModuleRecord(module_id=mod_id, ok=False, error="; ".join(rep.errors))

    zip_uri = f"{_release_dir_uri(mod_id)}/{target_ver}.zip"
    idx_uri = _release_index_uri(mod_id)
    if dry_run:
        return ReleasedModuleRecord(
            module_id=mod_id,
            ok=True,
            old_version=rep.current_version,
            new_version=str(target_ver),
            zip_uri=zip_uri,
            index_uri=idx_uri,
            urgency=urgency,
            summary=summary,
            dry_run=True,
        )

    mf_uri = _manifest_uri(mod_id)
    orig_manifest_text = ctx.vfs.read_text(mf_uri)
    mf_doc = _load_manifest_dict(ctx, mod_id)
    mf_doc["version"] = str(target_ver)
    deps_map = _extract_str_map(mf_doc.get("dependencies"), label="dependencies")
    desc = str(mf_doc.get("description", ""))

    manifest_mutated = False
    zip_written = False
    committed = False
    try:
        _write_manifest_tunneled(ctx, mod_id, mf_doc)
        manifest_mutated = True

        ctx.report_progress(
            ProgressEvent(
                phase="build",
                completed=mod_idx,
                total=total_mods,
                message=f"{mod_id}: building release archive {target_ver}",
            )
        )
        zip_bytes, _compiled, sha256, _contracts, file_count = package_module_zip_bytes(
            ctx,
            mod_id,
            for_release=True,
            run_check=False,
            sibling_modules=sibling_modules,
            check_config=dev_cfg.check,
        )
        ctx.vfs.mkdir(_release_dir_uri(mod_id), parents=True)
        ctx.vfs.write_bytes_through_readonly(zip_uri, zip_bytes)
        zip_written = True

        ctx.report_progress(
            ProgressEvent(
                phase="write_index",
                completed=mod_idx,
                total=total_mods,
                message=f"{mod_id}: updating release index ({target_ver})",
            )
        )
        idx_uri, pruned_versions = _update_release_index_tunneled(
            ctx,
            mod_id,
            description=desc,
            new_version=target_ver,
            sha256=sha256,
            dependencies=deps_map,
            urgency=urgency,
            summary=summary,
            retention=dev_cfg.release.retention,
        )
        # Durable commit point: manifest.json, <ver>.zip, and index.json are all durably written.
        committed = True

        # Post-commit cleanup and event emission (never roll back already-committed ledger/zip).
        c_dir = _changes_dir_uri(mod_id)
        for item in changes:
            c_uri = f"{c_dir}/{item.filename}"
            if ctx.vfs.exists(c_uri):
                ctx.vfs.delete(c_uri, recursive=False)
        for pv in pruned_versions:
            stale_zip = f"{_release_dir_uri(mod_id)}/{pv}.zip"
            if ctx.vfs.exists(stale_zip):
                ctx.vfs.delete_through_readonly(stale_zip, recursive=False)

        ctx.emit(
            DEV_MODULE_RELEASED_EVENT,
            ModuleReleasedEventPayload(
                module_id=mod_id,
                old_version=rep.current_version,
                new_version=str(target_ver),
                zip_uri=zip_uri,
                index_uri=idx_uri,
                sha256=sha256,
                urgency=urgency,
                summary=summary,
                pruned_versions=pruned_versions,
            ),
        )
        return ReleasedModuleRecord(
            module_id=mod_id,
            ok=True,
            old_version=rep.current_version,
            new_version=str(target_ver),
            zip_uri=zip_uri,
            index_uri=idx_uri,
            sha256=sha256,
            file_count=file_count,
            urgency=urgency,
            summary=summary,
            pruned_versions=pruned_versions,
            dry_run=False,
        )
    finally:
        if not committed:
            if zip_written and ctx.vfs.exists(zip_uri):
                ctx.vfs.delete_through_readonly(zip_uri, recursive=False)
            if manifest_mutated:
                ctx.vfs.write_text_through_readonly(mf_uri, orig_manifest_text)


def _declared_dep_ids(ctx: TaskContext, mod_id: str) -> tuple[str, ...]:
    """讀取模組 manifest.json 之必要依賴（dependencies）模組 ID 清單。"""
    try:
        mf = _load_manifest_dict(ctx, mod_id)
    except YscbError:
        return ()
    raw_deps = mf.get("dependencies")
    if not isinstance(raw_deps, Mapping):
        return ()
    return tuple(sorted(k for k in raw_deps.keys() if isinstance(k, str) and k != mod_id))


def release_modules(
    ctx: TaskContext,
    req: ReleaseModuleInput,
    *,
    py_audit_cache: Optional[dict[tuple[object, ...], tuple[CheckFinding, ...]]] = None,
    py_stat_memo: Optional[dict[tuple[str, str], tuple[int, int, int, str]]] = None,
) -> ReleaseModuleOutput:
    """依依賴 DAG 順序發布單一或全量待發布模組至 module.release://，選配同步 yscb.py。"""
    dev_cfg = ctx.load_config(DevConfig)
    _ = validate_check_config(dev_cfg.check)
    _validate_retention_config(dev_cfg.release.retention)
    clean_name = req.name.strip() if isinstance(req.name, str) else ""
    if not clean_name and not req.all and req.sync_launcher:
        targets: tuple[str, ...] = ()
        sibling_set = frozenset(discover_source_modules(ctx))
    else:
        targets, sibling_set = _resolve_release_targets(
            ctx,
            req.name,
            req.all,
            cmd_hint="bump",
            allow_empty=req.sync_launcher,
        )

    total_mods = len(targets)
    failed_modules: set[str] = set()
    results: list[ReleasedModuleRecord] = []
    for mod_idx, mod_id in enumerate(targets):
        if failed_modules:
            failed_deps = [d for d in _declared_dep_ids(ctx, mod_id) if d in failed_modules]
            if failed_deps:
                failed_modules.add(mod_id)
                results.append(
                    ReleasedModuleRecord(
                        module_id=mod_id,
                        ok=False,
                        error=f"Skipped '{mod_id}' because upstream dependency failed: {', '.join(failed_deps)}.",
                    )
                )
                continue
        try:
            rec = _release_single_module(
                ctx,
                mod_id,
                sibling_modules=sibling_set,
                dev_cfg=dev_cfg,
                dry_run=req.dry_run,
                with_tests=req.with_tests,
                all_scopes=req.all_scopes,
                mod_idx=mod_idx,
                total_mods=total_mods,
                py_audit_cache=py_audit_cache,
                py_stat_memo=py_stat_memo,
            )
        except YscbError as exc:
            rec = ReleasedModuleRecord(module_id=mod_id, ok=False, error=exc.detail.message)
        if not rec.ok:
            failed_modules.add(mod_id)
        results.append(rec)

    launcher_synced = False
    launcher_dry_run = False
    launcher_uri = ""
    if req.sync_launcher and all(r.ok for r in results):
        src_launcher = "yscb.host://yscb.py"
        if not ctx.vfs.exists(src_launcher) or ctx.vfs.stat(src_launcher).is_dir:
            raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Host launcher not found at {src_launcher}.")
        launcher_uri = "module.release://yscb.py"
        if req.dry_run:
            launcher_dry_run = True
        else:
            launcher_bytes = ctx.vfs.read_bytes(src_launcher)
            ctx.vfs.write_bytes_through_readonly(launcher_uri, launcher_bytes)
            launcher_sha = hashlib.sha256(launcher_bytes).hexdigest().lower()
            ctx.vfs.write_text_through_readonly("module.release://yscb.py.sha256", f"{launcher_sha}  yscb.py\n")
            launcher_synced = True

    ctx.report_progress(
        ProgressEvent(
            phase="finalize",
            completed=total_mods,
            total=total_mods,
            message=f"released {sum(1 for r in results if r.ok)}/{total_mods} module(s)",
        )
    )
    return ReleaseModuleOutput(
        results=tuple(results),
        launcher_synced=launcher_synced,
        launcher_uri=launcher_uri,
        launcher_dry_run=launcher_dry_run,
    )


def patch_release_index(ctx: TaskContext, req: IndexPatchInput) -> IndexPatchOutput:
    """事後穿隧修補 module.release://<mod>/index.json 單一版本元資料並同步 versions 清單。"""
    mid = _parse_module_id(req.name)
    target_ver = _parse_semver4(req.ver, label="--ver")
    ver_key = str(target_ver)
    idx_doc = _read_release_index(ctx, mid.value)
    if idx_doc is None:
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Release index not found for '{mid.value}' ({_release_index_uri(mid.value)}).",
        )
    raw_rels = idx_doc.get("releases")
    if not isinstance(raw_rels, dict) or ver_key not in raw_rels or not isinstance(raw_rels[ver_key], dict):
        raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Version '{ver_key}' not found in release index for '{mid.value}'.")

    releases_map: dict[str, dict[str, object]] = {
        str(k): dict(v) for k, v in raw_rels.items() if isinstance(k, str) and isinstance(v, dict)
    }
    entry = dict(releases_map[ver_key])

    if req.status is not None:
        st_clean = req.status.strip().lower()
        if st_clean not in _VALID_STATUSES:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid status '{req.status}': must be active or pruned.")
        if st_clean == "active":
            zip_uri = f"{_release_dir_uri(mid.value)}/{ver_key}.zip"
            if not ctx.vfs.exists(zip_uri) or ctx.vfs.stat(zip_uri).is_dir:
                raise YscbError(
                    ErrorCode.BUSINESS_FAILURE,
                    f"Cannot re-activate '{mid.value}@{ver_key}': release archive is missing ({zip_uri}).",
                )
        entry["status"] = st_clean
    if req.yanked is not None:
        entry["yanked"] = req.yanked
    if req.urgency is not None:
        urg_clean = req.urgency.strip().lower()
        if urg_clean not in _URGENCY_RANK:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid urgency '{req.urgency}'.")
        entry["urgency"] = urg_clean
    if req.summary is not None:
        clean_sum = req.summary.strip()
        if has_control_chars(clean_sum):
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, "Index patch --summary cannot contain control characters.")
        entry["summary"] = clean_sum

    deps = _extract_str_map(entry.get("dependencies"), label="dependencies")
    for raw_dep in req.dep:
        if "=" not in raw_dep:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid --dep format '{raw_dep}': expected mod=constraint.")
        dep_k, dep_v = raw_dep.split("=", 1)
        dep_mid = _parse_module_id(dep_k)
        clean_v = dep_v.strip()
        if not clean_v:
            deps.pop(dep_mid.value, None)
        else:
            try:
                _ = VersionConstraint.parse(clean_v)
            except ValueError as exc:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid constraint '{clean_v}': {exc}") from exc
            deps[dep_mid.value] = clean_v
    entry["dependencies"] = dict(sorted(deps.items()))
    releases_map[ver_key] = entry

    active_versions = sorted(
        (
            k
            for k, v in releases_map.items()
            if v.get("status", "active") == "active" and not bool(v.get("yanked", False))
        ),
        key=lambda s: _parse_semver4(s, label=f"{mid.value}/index.json:releases"),
    )
    sorted_rel_keys = sorted(
        releases_map.keys(),
        key=lambda s: _parse_semver4(s, label=f"{mid.value}/index.json:releases"),
    )
    idx_doc["module_id"] = mid.value
    idx_doc["versions"] = active_versions
    idx_doc["releases"] = {k: releases_map[k] for k in sorted_rel_keys}

    idx_uri = _release_index_uri(mid.value)
    ctx.vfs.write_text_through_readonly(idx_uri, json.dumps(idx_doc, indent=2, ensure_ascii=False) + "\n")
    return IndexPatchOutput(
        module_id=mid.value,
        version=ver_key,
        index_uri=idx_uri,
        status=str(entry.get("status", "active")),
        yanked=bool(entry.get("yanked", False)),
        urgency=str(entry.get("urgency", "recommended")),
        summary=str(entry.get("summary", "")),
        dependencies=dict(deps),
    )
