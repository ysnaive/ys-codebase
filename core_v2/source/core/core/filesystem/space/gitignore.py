"""職責：由 SpaceRegistry 規則合成並同步 project://.gitignore 受管區塊，不改標記外內容。
信任：視 raw_pattern 為不可信組態，過濾控制字元、偽標記、越權 URI 與保留路徑。
並發：無內部鎖，一致性委派 SpaceRegistry 快照與 KernelVfs 原子寫檔。
I/O：未跳脫 '\\' 轉 '/' 並留合法跳脫，UTF-8 bytes 相等時 Zero-Touch 零寫盤。
"""

from __future__ import annotations

import fnmatch
import re
from typing import Final, Optional

from core.filesystem.space.registry import SpaceRegistry, spc_capture_registry_view
from core.filesystem.space.rules import (
    GitignoreSyncResult,
    SpcControlPlaneRoots,
    SpcRuleItem,
    spc_check_space_uri_owner_boundary,
    spc_compute_rel_str,
    spc_is_control_plane_reserved_path,
    spc_sort_owner_keys,
)
from core.filesystem.vfs import KernelVfs
from core.foundation.errors import YscbError
from core.foundation.primitives import ModuleId, SemanticUri


_GITIGNORE_WILDCARD_CHARS = frozenset({"*", "?", "["})
_RESERVED_GITIGNORE_ROOT_FILES = (
    ".gitignore",
    ".yscbignore",
    "yscb.config.json",
    "yscb.config.local.json",
    "yscb.py",
)


_GITIGNORE_ESCAPABLE_CHARS: Final[frozenset[str]] = frozenset({"#", "!", " ", "?", "*", "[", "]", "\\"})


def _normalize_gitignore_glob_slashes(raw_pat: str) -> str:
    """保留 raw_pat 內 '\\' 後接 '#! ?*[]\\' 跳脫，餘 '\\' 轉 '/'；回傳 str，不拋錯。"""
    out: list[str] = []
    idx = 0
    n = len(raw_pat)
    while idx < n:
        ch = raw_pat[idx]
        if ch == "\\" and idx + 1 < n:
            nxt = raw_pat[idx + 1]
            if nxt in _GITIGNORE_ESCAPABLE_CHARS:
                out.append("\\")
                out.append(nxt)
                idx += 2
                continue
            out.append("/")
            idx += 1
            continue
        if ch == "\\":
            out.append("/")
        else:
            out.append(ch)
        idx += 1
    return "".join(out)


def _to_fnmatch_gitignore_seg(seg: str) -> str:
    """將 seg 內 '\\*\\?\\[' 轉 '[x]'、還原跳脫並把 '[^' 轉 '[!'；回傳 fnmatch 字串。"""
    unescaped: list[str] = []
    i = 0
    n = len(seg)
    while i < n:
        ch = seg[i]
        if ch == "\\" and i + 1 < n:
            nxt = seg[i + 1]
            if nxt in ("*", "?", "["):
                unescaped.append(f"[{nxt}]")
            else:
                unescaped.append(nxt)
            i += 2
            continue
        if ch == "[" and i + 1 < n and seg[i + 1] == "^":
            unescaped.append("[!")
            i += 2
            continue
        unescaped.append(ch)
        i += 1
    return "".join(unescaped)


def _targets_reserved_gitignore_control_name(
    norm_pat: str,
    control_roots: Optional[SpcControlPlaneRoots] = None,
    *,
    effective_owner: str = "",
) -> bool:
    """剝 norm_pat 前綴轉小寫，依 control_roots 與擁有者檢測是否觸及保留控制路徑（放行 project 對 yscb_root/release 正向忽略）；回傳 bool。"""
    stripped_bang = norm_pat.lstrip()
    is_negated_pat = stripped_bang.startswith("!")
    raw = _normalize_gitignore_glob_slashes(stripped_bang.lstrip("!").strip())
    if not raw:
        return False
    is_dir_only = raw.endswith("/")
    had_leading_double_star = False
    cur = raw
    while True:
        if cur.startswith("./"):
            cur = cur[2:]
        elif cur.startswith("**/"):
            had_leading_double_star = True
            cur = cur[3:]
        elif cur.startswith("/"):
            cur = cur[1:]
        else:
            break
    cur = cur.rstrip("/").lower()
    if not cur:
        return False
    if cur in ("*", "**"):
        return True
    orig_segs = [seg for seg in cur.split("/") if seg and seg != "."]
    if not orig_segs or ".." in orig_segs:
        return True
    raw_segs = [seg for seg in orig_segs if seg != "**"]
    if not raw_segs:
        return True
    segs = [_to_fnmatch_gitignore_seg(seg) for seg in raw_segs]

    reserved_dirs: set[str] = {".yscb", ".git"}
    skip_seg_indices: set[int] = set()
    if (
        control_roots is not None
        and control_roots.yscb_root is not None
        and control_roots.proj_root is not None
    ):
        yscb_rel = spc_compute_rel_str(control_roots.yscb_root.path, control_roots.proj_root.path)
        if yscb_rel:
            yscb_segs = [s.lower() for s in yscb_rel.split("/") if s]
            # Why: 宿主 project 允許對 <yscb_root>/release 發出正向忽略規則以過濾發布產物，禁止中段 **、.. 穿越、! 豁免及第三方模組觸碰控制面
            if (
                effective_owner == "project"
                and not is_negated_pat
                and not had_leading_double_star
                and yscb_segs
                and len(orig_segs) >= len(yscb_segs) + 1
                and orig_segs[: len(yscb_segs) + 1] == [*yscb_segs, "release"]
                and _find_first_unescaped_gitignore_wildcard("/".join(orig_segs[: len(yscb_segs) + 1])) == -1
            ):
                skip_seg_indices.update(range(len(yscb_segs)))
            else:
                reserved_dirs.add(yscb_segs[0])
        elif control_roots.yscb_root.comparison_key == control_roots.proj_root.comparison_key:
            allow_coloc_release = (
                effective_owner == "project"
                and not is_negated_pat
                and not had_leading_double_star
                and orig_segs[0] == "release"
                and _find_first_unescaped_gitignore_wildcard(orig_segs[0]) == -1
            )
            reserved_dirs.update(
                {
                    ".modules",
                    ".build",
                    ".mirror",
                    ".snapshots",
                    ".temp",
                    ".cache",
                    ".config.local",
                    ".storage.local",
                    ".venv",
                    "config",
                    "storage",
                }
            )
            if not allow_coloc_release:
                reserved_dirs.add("release")
            if fnmatch.fnmatchcase("source", segs[0]) and (
                len(segs) == 1 or fnmatch.fnmatchcase("core", segs[1])
            ):
                return True

    for idx, seg in enumerate(segs):
        if idx in skip_seg_indices:
            continue
        if (idx == 0 or seg != "*") and any(fnmatch.fnmatchcase(ctrl_dir, seg) for ctrl_dir in reserved_dirs):
            return True

    if not is_dir_only:
        leaf_pat = segs[-1]
        if len(segs) == 1 and any(
            fnmatch.fnmatchcase(rf, leaf_pat) or fnmatch.fnmatchcase(leaf_pat, rf)
            for rf in _RESERVED_GITIGNORE_ROOT_FILES
        ):
            return True
        # Why: 阻擋非 core 以 '!' 豁免將 *.local.json 暴露予 Git
        if is_negated_pat and (
            fnmatch.fnmatchcase("x.local.json", leaf_pat)
            or fnmatch.fnmatchcase("a.b.local.json", leaf_pat)
            or fnmatch.fnmatchcase(leaf_pat, "*.local.json")
        ):
            return True
    return False


def _strip_gitignore_rule_preserving_escaped_space(raw: str) -> str:
    """去 raw 左空白，依尾連續 '\\' 奇偶數僅裁未跳脫空白與 Tab；回傳保留 '\\ ' 之 str。"""
    s = raw.lstrip()
    while s and s[-1] in (" ", "\t"):
        bs = 0
        pos = len(s) - 2
        while pos >= 0 and s[pos] == "\\":
            bs += 1
            pos -= 1
        if bs % 2 == 1:
            break
        s = s[:-1]
    return s


def _find_first_unescaped_gitignore_wildcard(s: str) -> int:
    """跳過 s 內 '\\' 雙字元跳脫，找首個未跳脫 '*'/'?'/'['；回傳索引 int，無則 -1。"""
    idx = 0
    n = len(s)
    while idx < n:
        ch = s[idx]
        if ch == "\\" and idx + 1 < n:
            idx += 2
            continue
        if ch in _GITIGNORE_WILDCARD_CHARS:
            return idx
        idx += 1
    return -1


def _unescape_gitignore_literal_segment(s: str) -> str:
    """移除無萬用字元靜態區段 s 之跳脫 '\\' 供 URI 解析；回傳字面 str。"""
    out: list[str] = []
    idx = 0
    n = len(s)
    while idx < n:
        if s[idx] == "\\" and idx + 1 < n:
            out.append(s[idx + 1])
            idx += 2
            continue
        out.append(s[idx])
        idx += 1
    return "".join(out)


def _escape_gitignore_literal_rel(rel_str: str, *, escape_trailing_space: bool) -> str:
    """對 rel_str 內 '\\[]*?' 前置 '\\' 並依旗標跳脫尾空白；回傳安全路徑 str。"""
    out: list[str] = []
    for ch in rel_str:
        if ch in ("\\", "[", "]", "*", "?"):
            out.append("\\")
        out.append(ch)
    escaped = "".join(out)
    if escape_trailing_space and escaped.endswith(" "):
        escaped = f"{escaped[:-1]}\\ "
    return escaped


def _ends_with_unescaped_dir_sep(s: str) -> bool:
    """檢查去尾空白規則 s 是否以 '/' 或奇數連續 '\\' 結尾；屬目錄規則回傳 True。"""
    if not s:
        return False
    if s.endswith("/"):
        return True
    if not s.endswith("\\"):
        return False
    bs = 0
    pos = len(s) - 1
    while pos >= 0 and s[pos] == "\\":
        bs += 1
        pos -= 1
    return bs % 2 == 1


def _resolve_rule_effective_owner(fallback_owner: str, source_owner: Optional[str]) -> str:
    """輸入目標區塊 fallback_owner 與規則來源 source_owner -> 按 core > project > 模組取最小權限交集防組合提權 -> 回傳有效擁有者字串。"""
    if not source_owner or source_owner == fallback_owner:
        return fallback_owner
    if fallback_owner == "core":
        return source_owner
    if fallback_owner == "project":
        return "project" if source_owner == "core" else source_owner
    return fallback_owner


def _anchor_gitignore_pattern(
    rule_item: SpcRuleItem,
    fallback_owner: str,
    control_roots: SpcControlPlaneRoots,
    vfs: KernelVfs,
    *,
    is_exemption: bool,
) -> Optional[str]:
    """過濾 rule_item 控制字元／偽標記／越權 URI，經 vfs 錨定至 proj_root；回傳樣式或被拒 None。"""
    proj_root = control_roots.proj_root
    bind_owner = rule_item.source_space.owner or fallback_owner
    effective_owner = _resolve_rule_effective_owner(fallback_owner, bind_owner)
    if any(c in rule_item.raw_pattern for c in ("\r", "\n", "\x00")):
        return None
    cleaned = _strip_gitignore_rule_preserving_escaped_space(rule_item.raw_pattern)
    if not cleaned or cleaned.startswith("#") or "YSCB MANAGED GITIGNORE" in cleaned.upper():
        return None
    if cleaned.startswith("!"):
        cleaned = _strip_gitignore_rule_preserving_escaped_space(cleaned[1:])
        is_exemption = True
    if not cleaned:
        return None

    trailing_slash = _ends_with_unescaped_dir_sep(cleaned)
    # Why: 解析 URI 靜態基底至 proj_root 並驗掛載邊界，防跨模組越權
    if "://" in cleaned:
        if proj_root is None:
            return None
        scheme_part, rest_part = cleaned.split("://", 1)
        scheme_clean = scheme_part.strip()
        rest_norm = _normalize_gitignore_glob_slashes(_strip_gitignore_rule_preserving_escaped_space(rest_part))
        rest_clean = rest_norm.lstrip("/").rstrip("/")
        if not scheme_clean:
            return None

        wildcard_idx = _find_first_unescaped_gitignore_wildcard(rest_clean)
        if wildcard_idx == -1:
            base_rel = _unescape_gitignore_literal_segment(rest_clean)
            glob_tail = ""
        else:
            static_prefix = rest_clean[:wildcard_idx]
            if "/" in static_prefix:
                raw_base, _ = static_prefix.rsplit("/", 1)
                base_rel = _unescape_gitignore_literal_segment(raw_base)
                glob_tail = rest_clean[len(raw_base) + 1 :]
            else:
                base_rel = ""
                glob_tail = rest_clean

        raw_uri_str = f"{scheme_clean}://{base_rel}" if base_rel else f"{scheme_clean}://"
        try:
            parsed_uri = SemanticUri.parse(raw_uri_str)
            if parsed_uri.uses_module_placeholder:
                if not bind_owner or bind_owner == "project":
                    return None
                parsed_uri = parsed_uri.bind_module(ModuleId(bind_owner))
            if spc_check_space_uri_owner_boundary(parsed_uri, effective_owner, is_readonly_space=False) is not None:
                return None
            if effective_owner != "core":
                term_uri = vfs.resolve_terminal_uri(parsed_uri)
                if spc_check_space_uri_owner_boundary(term_uri, effective_owner, is_readonly_space=False) is not None:
                    return None
            resolved_hp = vfs.try_get_physical_path(parsed_uri)
        except (ValueError, YscbError):
            return None
        if resolved_hp is None:
            return None
        if effective_owner != "core":
            if spc_is_control_plane_reserved_path(resolved_hp, control_roots, entry_hp=resolved_hp, owner=effective_owner):
                return None
            for cov_scheme, cov_uri in vfs.mount_table.iter_covering_mounts(resolved_hp):
                if cov_scheme in ("config.local", "storage.local", "cache", "config", "storage", "module", "module.build"):
                    if spc_check_space_uri_owner_boundary(cov_uri, effective_owner, is_readonly_space=False) is not None:
                        return None
        rel_str = spc_compute_rel_str(resolved_hp.path, proj_root.path)
        if rel_str is None:
            return None
        if rel_str == "":
            if not glob_tail:
                return None
            combined_rel = glob_tail
        else:
            escaped_rel = _escape_gitignore_literal_rel(
                rel_str,
                escape_trailing_space=(not glob_tail and not trailing_slash),
            )
            combined_rel = f"{escaped_rel}/{glob_tail}" if glob_tail else escaped_rel
        anchored = f"/{combined_rel}"
        if trailing_slash and not anchored.endswith("/"):
            anchored = f"{anchored}/"
        if effective_owner != "core" and _targets_reserved_gitignore_control_name(
            anchored,
            control_roots,
            effective_owner=effective_owner,
        ):
            return None
        return f"!{anchored}" if is_exemption else anchored

    norm_glob = _normalize_gitignore_glob_slashes(cleaned)
    probe_pat = f"!{norm_glob}" if is_exemption else norm_glob
    if effective_owner != "core" and _targets_reserved_gitignore_control_name(
        probe_pat,
        control_roots,
        effective_owner=effective_owner,
    ):
        return None
    return probe_pat


def _expand_gitignore_rule_patterns(
    rule_item: SpcRuleItem,
    fallback_owner: str,
    control_roots: SpcControlPlaneRoots,
    vfs: KernelVfs,
    *,
    is_exemption: bool,
) -> tuple[str, ...]:
    """含 '://' 或無入口時單條錨定，餘依 entry_uris 經 vfs 展開為 '/<entry>/...' 並濾保留名；回傳去重 tuple。"""
    cleaned_probe = _strip_gitignore_rule_preserving_escaped_space(rule_item.raw_pattern)
    raw_body = _strip_gitignore_rule_preserving_escaped_space(cleaned_probe[1:]) if cleaned_probe.startswith("!") else cleaned_probe
    if "://" in raw_body or not rule_item.entry_uris:
        single = _anchor_gitignore_pattern(
            rule_item,
            fallback_owner,
            control_roots,
            vfs,
            is_exemption=is_exemption,
        )
        return (single,) if single is not None else ()
    proj_root = control_roots.proj_root
    if proj_root is None:
        return ()
    if any(c in rule_item.raw_pattern for c in ("\r", "\n", "\x00")):
        return ()
    if not cleaned_probe or cleaned_probe.startswith("#") or "YSCB MANAGED GITIGNORE" in cleaned_probe.upper():
        return ()
    eff_exempt = is_exemption or cleaned_probe.startswith("!")
    if not raw_body:
        return ()
    trailing_slash = _ends_with_unescaped_dir_sep(raw_body)
    norm_glob = _normalize_gitignore_glob_slashes(raw_body)
    while norm_glob.startswith("./"):
        norm_glob = norm_glob[2:]
    has_leading_slash = norm_glob.startswith("/")
    norm_glob_trimmed = norm_glob.lstrip("/")
    if not norm_glob_trimmed:
        return ()
    has_internal_slash = has_leading_slash or ("/" in norm_glob_trimmed.rstrip("/"))
    bind_owner = rule_item.source_space.owner or fallback_owner
    rule_eff_owner = _resolve_rule_effective_owner(fallback_owner, bind_owner)
    expanded: list[str] = []
    for ent_u in rule_item.entry_uris:
        try:
            bound_ent = ent_u
            if bound_ent.uses_module_placeholder:
                if not bind_owner or bind_owner == "project":
                    continue
                bound_ent = bound_ent.bind_module(ModuleId(bind_owner))
            if spc_check_space_uri_owner_boundary(bound_ent, rule_eff_owner, is_readonly_space=False) is not None:
                continue
            if rule_eff_owner != "core":
                term_ent = vfs.resolve_terminal_uri(bound_ent)
                if spc_check_space_uri_owner_boundary(term_ent, rule_eff_owner, is_readonly_space=False) is not None:
                    continue
            ent_hp = vfs.try_get_physical_path(bound_ent)
        except (ValueError, YscbError):
            continue
        if ent_hp is None:
            continue
        ent_rel = spc_compute_rel_str(ent_hp.path, proj_root.path)
        if ent_rel is None:
            continue
        if ent_rel == "":
            cand_pat = f"!{norm_glob}" if eff_exempt else norm_glob
        else:
            esc_ent = _escape_gitignore_literal_rel(ent_rel, escape_trailing_space=False)
            if has_internal_slash:
                scoped_body = f"/{esc_ent}/{norm_glob_trimmed}"
            else:
                scoped_body = f"/{esc_ent}/**/{norm_glob_trimmed}"
            if trailing_slash and not scoped_body.endswith("/"):
                scoped_body = f"{scoped_body}/"
            cand_pat = f"!{scoped_body}" if eff_exempt else scoped_body
        if rule_eff_owner != "core" and _targets_reserved_gitignore_control_name(
            cand_pat,
            control_roots,
            effective_owner=rule_eff_owner,
        ):
            continue
        if cand_pat not in expanded:
            expanded.append(cand_pat)
    return tuple(expanded)


class GitignoreMaterializer:
    """project://.gitignore 受管區塊合成與同步器。綁定已驗證 SpaceRegistry 與 KernelVfs，無鎖無常駐資源。"""

    BEGIN_MARKER: str = "# === YSCB MANAGED GITIGNORE BEGIN ==="
    END_MARKER: str = "# === YSCB MANAGED GITIGNORE END ==="

    def __init__(self, registry: SpaceRegistry, vfs: KernelVfs) -> None:
        """執行 SpaceRegistry 與 KernelVfs isinstance 守門並綁定屬性；型別不符拋 ValueError。"""
        if not isinstance(registry, SpaceRegistry):
            raise ValueError(f"GitignoreMaterializer requires SpaceRegistry, got {registry!r}")
        if not isinstance(vfs, KernelVfs):
            raise ValueError(f"GitignoreMaterializer requires KernelVfs, got {vfs!r}")
        self._registry: SpaceRegistry = registry
        self._vfs: KernelVfs = vfs

    def render_managed_block(self) -> tuple[str, dict[str, tuple[str, ...]]]:
        """經 vfs 取控制面根並按 core(保序)/排序模組/project 展開去重規則；回傳 (區塊文本, 規則組 dict)，未掛載安全降級。"""
        try:
            proj_root = self._vfs.try_get_physical_path(SemanticUri("project", ""))
        except YscbError:
            proj_root = None
        try:
            yscb_root = self._vfs.try_get_physical_path(SemanticUri("yscb", ""))
        except YscbError:
            yscb_root = None
        try:
            host_dir = self._vfs.try_get_physical_path(SemanticUri("yscb.host", ""))
        except YscbError:
            host_dir = None
        control_roots = SpcControlPlaneRoots(
            yscb_root=yscb_root,
            host_dir=host_dir,
            proj_root=proj_root,
        )

        compiled_rules_by_owner = spc_capture_registry_view(self._registry).extract_gitignore_rules()
        ordered_owners = spc_sort_owner_keys(tuple(compiled_rules_by_owner.keys()))
        groups: dict[str, tuple[str, ...]] = {}

        for owner in ordered_owners:
            eff_inc, eff_exc = compiled_rules_by_owner[owner]
            pos_patterns: list[str] = []
            neg_patterns: list[str] = []
            seen: set[str] = set()

            for raw_inc in eff_inc:
                for norm_inc in _expand_gitignore_rule_patterns(
                    raw_inc,
                    owner,
                    control_roots,
                    self._vfs,
                    is_exemption=False,
                ):
                    if norm_inc not in seen:
                        seen.add(norm_inc)
                        if norm_inc.startswith("!"):
                            neg_patterns.append(norm_inc)
                        else:
                            pos_patterns.append(norm_inc)

            for raw_exc in eff_exc:
                for norm_exc in _expand_gitignore_rule_patterns(
                    raw_exc,
                    owner,
                    control_roots,
                    self._vfs,
                    is_exemption=True,
                ):
                    if norm_exc not in seen:
                        seen.add(norm_exc)
                        neg_patterns.append(norm_exc)

            if pos_patterns or neg_patterns:
                if owner == "core":
                    groups[owner] = (*pos_patterns, *neg_patterns)
                else:
                    groups[owner] = (*sorted(pos_patterns), *sorted(neg_patterns))

        lines: list[str] = [
            self.BEGIN_MARKER,
            "# Auto-managed by YSCB core.filesystem.space. Do not edit this block manually.",
        ]
        for owner in ordered_owners:
            pats = groups.get(owner)
            if not pats:
                continue
            lines.append(f"# [{owner}]")
            lines.extend(pats)
        lines.append(self.END_MARKER)
        return ("\n".join(lines), groups)

    def sync(self) -> GitignoreSyncResult:
        """經 vfs 讀 .gitignore，替換或附加區塊並比對 bytes，僅異動時呼叫 write_bytes_through_readonly；回傳 GitignoreSyncResult，I/O 失敗拋錯。"""
        target_uri = SemanticUri("project", ".gitignore")
        has_existing = self._vfs.exists(target_uri)
        existing_bytes = self._vfs.read_bytes(target_uri) if has_existing else b""
        existing_text = existing_bytes.decode("utf-8") if existing_bytes else ""

        block_text, groups = self.render_managed_block()
        managed_re = re.compile(
            rf"^[ \t]*{re.escape(self.BEGIN_MARKER)}[ \t]*\r?\n[\s\S]*?^[ \t]*{re.escape(self.END_MARKER)}[ \t]*(?:\r?\n|$)",
            re.MULTILINE,
        )

        if managed_re.search(existing_text):
            merged_text = managed_re.sub(lambda _m: f"{block_text}\n", existing_text, count=1)
            if not merged_text.endswith("\n"):
                merged_text = f"{merged_text}\n"
        else:
            trimmed = existing_text.rstrip("\r\n")
            if trimmed.strip():
                merged_text = f"{trimmed}\n\n{block_text}\n"
            else:
                merged_text = f"{block_text}\n"

        merged_bytes = merged_text.encode("utf-8")
        # Why: Zero-Touch 防線，bytes 一致時零寫盤免觸發監控
        if has_existing and existing_bytes == merged_bytes:
            return GitignoreSyncResult(changed=False, target_uri=target_uri, groups=groups)

        self._vfs.write_bytes_through_readonly(target_uri, merged_bytes)
        return GitignoreSyncResult(changed=True, target_uri=target_uri, groups=groups)
