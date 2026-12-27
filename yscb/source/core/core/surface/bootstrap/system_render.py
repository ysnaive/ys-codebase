"""職責：系統任務結果之人讀文字渲染器；純資料格式化無狀態與I/O。
信任：接受已編碼JsonObject或原始回報，對未知欄位採防禦回退JSON輸出。
並發與I/O：完全無狀態純函式，零磁碟與IPC I/O。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping, Optional, Sequence

from core.foundation import (
    DataclassCodec,
    JsonObject,
    JsonValue,
)


def _is_raw_inspect_payload(data: Mapping[str, JsonValue]) -> bool:
    """入JSON映射->判斷是否屬原始檢視結構->回bool"""
    if "effective" in data and "schema" in data:
        return True
    if "config_schema" in data or "contributes_schema" in data:
        return True
    if "modules" in data and isinstance(data.get("modules"), Mapping):
        return True
    return "merged" in data


def _render_modules_list(summary: str, rows: Sequence[JsonValue]) -> str:
    """入摘要與模組列->對齊輸出已安裝模組->回str"""
    dict_rows = [r for r in rows if isinstance(r, Mapping)]
    if not dict_rows:
        return f"{summary}\n  (none)"
    mod_w = max(len(str(r.get("module_id", ""))) for r in dict_rows)
    ver_w = max(len(f"v{r.get('version', '')}") for r in dict_rows)
    lines: list[str] = [summary]
    for r in dict_rows:
        mid = str(r.get("module_id", ""))
        ver = f"v{r.get('version', '')}"
        tier = r.get("tier", 0)
        parts = [f"  {mid:<{mod_w}}  {ver:<{ver_w}}  Tier {tier}"]
        venv_ready = r.get("venv_ready")
        if venv_ready is True:
            parts.append("[venv]")
        elif venv_ready is False:
            parts.append("[venv: broken]")
        raw_remote = r.get("remote_versions")
        if isinstance(raw_remote, list):
            if raw_remote:
                shown = ", ".join(str(v) for v in raw_remote[:5])
                suffix = ", ..." if len(raw_remote) > 5 else ""
                parts.append(f"(remote: {shown}{suffix})")
            else:
                parts.append("(remote: none)")
        upd_cand = r.get("update_candidate")
        if type(upd_cand) is str and upd_cand:
            upd_urg = r.get("update_urgency")
            urg_s = f" [{upd_urg}]" if type(upd_urg) is str and upd_urg else ""
            parts.append(f"-> v{upd_cand}{urg_s}")
        maj_avail = r.get("major_available")
        if type(maj_avail) is str and maj_avail:
            parts.append(f"(major: v{maj_avail})")
        lines.append("  ".join(parts))
    return "\n".join(lines)


def _render_workspace_status(summary: str, data: Mapping[str, JsonValue]) -> str:
    """入摘要與狀態映射->輸出工作區精簡鍵值表->回str"""
    lines: list[str] = [summary]
    host_dir = data.get("host_dir")
    if type(host_dir) is str and host_dir:
        lines.append(f"  Host Dir : {host_dir}")
    yscb_root = data.get("yscb_root")
    if type(yscb_root) is str and yscb_root:
        lines.append(f"  YSCB Root: {yscb_root}")
    online = data.get("daemon_online") is True
    if online:
        daemon_label = "online"
    elif data.get("daemon_enabled") is False:
        daemon_label = "offline (disabled by config, cold CLI only)"
    else:
        daemon_label = "offline (on-demand CLI ready)"
    if data.get("spawn_reaping_paused") is True:
        reap_n = data.get("spawn_reaped_count", 0)
        daemon_label = f"{daemon_label} [auto_spawn paused: sandbox reaped {reap_n}x]"
    lines.append(f"  Daemon   : {daemon_label}")
    lines.append(f"  Modules  : {data.get('installed_module_count', 0)}")
    if "registered_space_count" in data:
        lines.append(f"  Spaces   : {data.get('registered_space_count', 0)}")
    if "venv_count" in data:
        raw_broken = data.get("broken_venvs")
        broken_list = [str(m) for m in raw_broken if type(m) is str and m] if isinstance(raw_broken, list) else []
        if broken_list:
            lines.append(
                f"  Venvs    : {data.get('venv_count', 0)} (BROKEN: {', '.join(broken_list)} — run 'yscb env repair <mod>' or 'yscb restore')"
            )
        else:
            lines.append(f"  Venvs    : {data.get('venv_count', 0)}")
    raw_deg = data.get("degraded_modules")
    deg_list = [str(m) for m in raw_deg if type(m) is str and m] if isinstance(raw_deg, list) else []
    if deg_list:
        lines.append(f"  Degraded : {', '.join(deg_list)}")
    bg_err_n = data.get("background_error_count", 0)
    if type(bg_err_n) is int and bg_err_n > 0:
        lines.append(f"  Bg Errors: {bg_err_n}  [run 'yscb daemon status']")
    raw_snaps = data.get("snapshots")
    if isinstance(raw_snaps, list) and raw_snaps:
        snap_parts: list[str] = []
        for s_item in raw_snaps[:3]:
            if isinstance(s_item, Mapping):
                sid = s_item.get("snapshot_id")
                stag = s_item.get("tag")
                if type(sid) is str and sid:
                    snap_parts.append(f"{sid} ({stag})" if type(stag) is str and stag else sid)
        if snap_parts:
            lines.append(f"  Snapshots: {', '.join(snap_parts)}")
    raw_drift = data.get("module_drift")
    if isinstance(raw_drift, list) and raw_drift:
        drift_parts: list[str] = []
        for d_item in raw_drift:
            if isinstance(d_item, Mapping):
                mid = d_item.get("module_id")
                dkind = d_item.get("kind")
                if type(mid) is str and mid and type(dkind) is str and dkind:
                    if dkind == "version_mismatch":
                        dv = d_item.get("disk_version")
                        ev = d_item.get("expected_version")
                        drift_parts.append(f"{mid} ({dv} != {ev})")
                    else:
                        drift_parts.append(f"{mid} ({dkind})")
        if drift_parts:
            lines.append(f"  Drift    : {', '.join(drift_parts)}  [run 'yscb restore']")
    return "\n".join(lines)


def _render_deployment_report(summary: str, data: Mapping[str, JsonValue]) -> str:
    """入摘要與部署報告->輸出安裝更新移除摘要與導引->回str"""
    lines: list[str] = [summary]
    new_installs: list[str] = []
    updated: list[str] = []
    raw_trans = data.get("transitions")
    if isinstance(raw_trans, list):
        for tr in raw_trans:
            if not isinstance(tr, Mapping):
                continue
            mid = str(tr.get("module_id", ""))
            old_v = tr.get("old_version")
            new_v = tr.get("new_version")
            if old_v is None:
                new_installs.append(f"{mid} v{new_v}")
            else:
                updated.append(f"{mid} v{old_v} -> v{new_v}")
    raw_inst = data.get("installed")
    if new_installs:
        lines.append(f"  Installed : {', '.join(new_installs)}")
    if updated:
        lines.append(f"  Updated   : {', '.join(updated)}")
    if not new_installs and not updated and isinstance(raw_inst, Mapping) and raw_inst:
        inst_items = [f"{k} v{v}" for k, v in raw_inst.items()]
        lines.append(f"  Installed : {', '.join(inst_items)}")
    raw_rem = data.get("removed")
    if isinstance(raw_rem, list) and raw_rem:
        lines.append(f"  Removed   : {', '.join(str(m) for m in raw_rem)}")
    raw_rec = data.get("reconciled_dependencies")
    if isinstance(raw_rec, list) and raw_rec:
        lines.append(f"  Reconciled: {', '.join(str(m) for m in raw_rec)}")
    snap_id = data.get("snapshot_id")
    if type(snap_id) is str and snap_id:
        lines.append(f"  Snapshot  : {snap_id}")
    raw_hints = data.get("onboarding_hints")
    if isinstance(raw_hints, Mapping) and raw_hints:
        lines.append("  Onboarding:")
        for h_mod, h_list in raw_hints.items():
            if isinstance(h_list, list):
                for h_txt in h_list:
                    lines.append(f"    [{h_mod}] {h_txt}")
    return "\n".join(lines)


def _render_daemon_status(summary: str, data: Mapping[str, JsonValue]) -> str:
    """入摘要與Daemon狀態->離線僅摘要在線輸出重點欄位->回str"""
    reaping_paused = data.get("spawn_reaping_paused") is True
    reaped_count = data.get("spawn_reaped_count", 0)
    if data.get("online") is not True:
        if reaping_paused:
            return (
                f"{summary}\n"
                f"  Auto-Spawn        : paused (sandbox reaped {reaped_count}x; set YSCB_FORCE_DAEMON=1 or run 'yscb daemon start')"
            )
        return summary
    raw_st = data.get("status")
    if not isinstance(raw_st, Mapping):
        return summary
    inner_st = raw_st.get("status")
    st: Mapping[str, JsonValue] = inner_st if isinstance(inner_st, Mapping) else raw_st
    lines: list[str] = [summary]
    if reaping_paused:
        lines.append(f"  Auto-Spawn        : paused (sandbox reaped {reaped_count}x)")
    pid_v = st.get("pid")
    if type(pid_v) is int:
        lines.append(f"  PID               : {pid_v}")
    state_v = st.get("state")
    if type(state_v) is str and state_v:
        lines.append(f"  State             : {state_v}")
    boot_v = st.get("boot_id")
    if type(boot_v) is str and boot_v:
        lines.append(f"  Boot ID           : {boot_v}")
    for ep_key in ("endpoint", "pipe_name", "socket_path"):
        ep_v = st.get(ep_key)
        if type(ep_v) is str and ep_v:
            lines.append(f"  Endpoint          : {ep_v}")
            break
    port_v = st.get("port")
    if type(port_v) is int and port_v > 0:
        lines.append(f"  Port              : {port_v}")
    workers = st.get("active_tier1_workers")
    if isinstance(workers, list):
        w_labels: list[str] = []
        for w in workers:
            if isinstance(w, Mapping) and type(w.get("group")) is str:
                w_parts: list[str] = []
                w_pid = w.get("pid")
                if type(w_pid) is int:
                    w_parts.append(f"pid={w_pid}")
                rss_v = w.get("rss_mb")
                if isinstance(rss_v, (int, float)) and type(rss_v) is not bool and rss_v > 0:
                    w_parts.append(f"rss={rss_v:.1f}MB")
                rec_v = w.get("recycle_count")
                if type(rec_v) is int and rec_v > 0:
                    w_parts.append(f"recycled={rec_v}")
                w_labels.append(f"{w['group']}({', '.join(w_parts)})" if w_parts else str(w["group"]))
        w_desc = f"{len(workers)} ({', '.join(w_labels)})" if w_labels else str(len(workers))
        lines.append(f"  Tier 1 Workers    : {w_desc}")
    fg_v = st.get("active_foreground_calls")
    if type(fg_v) is int:
        handled_v = st.get("tasks_handled")
        fg_desc = f"{fg_v} (handled={handled_v})" if type(handled_v) is int else str(fg_v)
        lines.append(f"  Active Turns      : {fg_desc}")
    if "idle_ttl_remaining_sec" in st:
        ttl_v = st.get("idle_ttl_remaining_sec")
        if isinstance(ttl_v, (int, float)) and type(ttl_v) is not bool:
            lines.append(f"  Idle TTL          : {ttl_v:.1f}s")
        elif ttl_v is None:
            lines.append("  Idle TTL          : disabled")
    deg_mods = st.get("degraded_modules")
    if isinstance(deg_mods, list) and deg_mods:
        lines.append(f"  Degraded Modules  : {', '.join(str(m) for m in deg_mods)}")
    bg_cnt = st.get("background_error_count")
    if type(bg_cnt) is int:
        lines.append(f"  Background Errors : {bg_cnt}")
    raw_errs = st.get("recent_background_errors")
    if isinstance(raw_errs, list) and raw_errs:
        for err_item in raw_errs[:10]:
            if isinstance(err_item, Mapping):
                e_msg = err_item.get("message")
                e_code = err_item.get("code")
                e_src = err_item.get("source_task")
                prefix_parts = [str(p) for p in (e_code, e_src) if type(p) is str and p]
                prefix = f"[{' / '.join(prefix_parts)}] " if prefix_parts else ""
                body = str(e_msg) if type(e_msg) is str and e_msg else json.dumps(err_item, ensure_ascii=False)
                lines.append(f"    - {prefix}{body}")
            else:
                lines.append(f"    - {err_item}")
    raw_in_flight = st.get("in_flight_tasks")
    if isinstance(raw_in_flight, list) and raw_in_flight:
        task_items = [t for t in raw_in_flight if isinstance(t, Mapping)]
        if task_items:
            lines.append(f"  In-Flight Tasks   : {len(task_items)}")
            for t_item in task_items[:10]:
                t_prio = str(t_item.get("priority", ""))
                t_stage = str(t_item.get("stage", ""))
                t_id = str(t_item.get("task_id", "")) or "<unknown>"
                t_trace = str(t_item.get("trace_id", ""))
                t_ms = t_item.get("elapsed_ms", 0)
                ms_s = f"{t_ms}ms" if type(t_ms) is int else "0ms"
                lines.append(f"    - [{t_prio}/{t_stage}] {t_id} (trace={t_trace}, {ms_s})")
    raw_locks = st.get("active_locks")
    if isinstance(raw_locks, list) and raw_locks:
        lock_items = [lk for lk in raw_locks if isinstance(lk, Mapping)]
        if lock_items:
            lines.append(f"  Active Locks      : {len(lock_items)}")
            for lk in lock_items[:10]:
                rkey = str(lk.get("resource_key", ""))
                mode = str(lk.get("mode", ""))
                h_task = lk.get("holder_task_id")
                h_turn = lk.get("holder_turn_id")
                holder = (
                    str(h_task)
                    if type(h_task) is str and h_task
                    else (str(h_turn) if type(h_turn) is str and h_turn else "<none>")
                )
                held_ms = lk.get("held_ms", 0)
                held_s = f"{held_ms}ms" if type(held_ms) is int else "0ms"
                fg_w = lk.get("foreground_waiters", 0)
                bg_w = lk.get("background_waiters", 0)
                fg_n = fg_w if type(fg_w) is int else 0
                bg_n = bg_w if type(bg_w) is int else 0
                lines.append(f"    - {rkey} [{mode}] holder={holder} ({held_s}, fg_waiters={fg_n}, bg_waiters={bg_n})")
    raw_q = st.get("quiesce_state")
    if isinstance(raw_q, Mapping):
        q_draining = raw_q.get("draining") is True
        q_quiesced = raw_q.get("quiesced") is True
        q_resuming = raw_q.get("resuming") is True
        q_rel_all = raw_q.get("reloading_all") is True
        raw_rel_mods = raw_q.get("reloading_modules")
        q_rel_mods = [str(m) for m in raw_rel_mods] if isinstance(raw_rel_mods, list) and raw_rel_mods else []
        raw_q_waiters = raw_q.get("quiesce_waiters", 0)
        q_waiters = raw_q_waiters if type(raw_q_waiters) is int else 0
        if q_draining or q_quiesced or q_resuming or q_rel_all or q_rel_mods or q_waiters > 0:
            q_parts: list[str] = []
            if q_quiesced:
                q_parts.append("quiesced")
            if q_draining:
                q_parts.append("draining")
            if q_resuming:
                q_parts.append("resuming")
            if q_rel_all:
                q_parts.append("reloading_all")
            if q_rel_mods:
                q_parts.append(f"reloading=[{', '.join(q_rel_mods)}]")
            q_ep = raw_q.get("epoch")
            if type(q_ep) is int:
                q_parts.append(f"epoch={q_ep}")
            if raw_q.get("leased") is True:
                q_parts.append("leased")
            if q_waiters > 0:
                q_parts.append(f"waiters={q_waiters}")
            lines.append(f"  Quiesce / Reload  : {', '.join(q_parts)}")
    return "\n".join(lines)


def _render_daemon_action(summary: str, data: Mapping[str, JsonValue]) -> Optional[str]:
    """入摘要與Daemon動作結果->輸出精簡啟停重載行->回str或None"""
    if "mode" in data and any(k in data for k in ("online", "started", "exit_code", "already_running")):
        mode = str(data.get("mode", ""))
        tags: list[str] = []
        if data.get("already_running") is True:
            tags.append("already running")
        if data.get("spawned") is True:
            tags.append("spawned")
        if data.get("online") is True:
            tags.append("online")
        elif data.get("online") is False:
            tags.append("offline")
        if data.get("sandbox_restricted") is True:
            tags.append("sandbox restricted")
        ec = data.get("exit_code")
        if type(ec) is int:
            tags.append(f"exit_code={ec}")
        if not tags:
            return f"{summary}\n  Mode: {mode}"
        return f"{summary}\n  Mode: {mode} ({', '.join(tags)})"
    if "stopped" in data:
        if data.get("stopped") is not True:
            return summary
        raw_rep = data.get("reply")
        diags = raw_rep.get("teardown_diagnostics") if isinstance(raw_rep, Mapping) else None
        if isinstance(diags, list) and diags:
            lines = [summary]
            for d_item in diags:
                if isinstance(d_item, Mapping) and type(d_item.get("message")) is str:
                    lines.append(f"  Teardown: {d_item['message']}")
                else:
                    lines.append(f"  Teardown: {d_item}")
            return "\n".join(lines)
        return summary
    if "reloaded" in data and "deferred" in data and "restart_required" in data:
        return summary
    return None


def _render_uri_payload(summary: str, data: Mapping[str, JsonValue]) -> Optional[str]:
    """入摘要與URI負載->輸出協定表或健康檢查列->回str或None"""
    raw_schemes = data.get("schemes")
    if isinstance(raw_schemes, list):
        dict_rows = [r for r in raw_schemes if isinstance(r, Mapping)]
        if not dict_rows:
            return f"{summary}\n  (none)"
        sch_w = max(len(f"{r.get('scheme', '')}://") for r in dict_rows)
        lines = [summary]
        for r in dict_rows:
            sch_s = f"{r.get('scheme', '')}://"
            tgt_p = r.get("target_path")
            tgt_u = r.get("target_uri")
            tgt = str(tgt_p) if type(tgt_p) is str and tgt_p else (str(tgt_u) if type(tgt_u) is str and tgt_u else "(virtual)")
            desc = r.get("description")
            desc_s = f"  ({desc})" if type(desc) is str and desc else ""
            lines.append(f"  {sch_s:<{sch_w}}  ->  {tgt}{desc_s}")
        return "\n".join(lines)
    if len(data) == 2 and "uri" in data and "path" in data:
        return summary
    raw_entries = data.get("entries")
    if "healthy" in data and isinstance(raw_entries, list):
        dict_ents = [e for e in raw_entries if isinstance(e, Mapping)]
        if not dict_ents:
            return summary
        sch_w = max(len(f"{e.get('scheme', '')}://") for e in dict_ents)
        lines = [summary]
        for e in dict_ents:
            tag = "[OK]  " if e.get("healthy") is True else "[FAIL]"
            sch_s = f"{e.get('scheme', '')}://"
            det = str(e.get("detail", ""))
            lines.append(f"  {tag} {sch_s:<{sch_w}}  {det}" if det else f"  {tag} {sch_s}")
        return "\n".join(lines)
    return None


def _render_file_lock_or_ls_files(summary: str, data: Mapping[str, JsonValue]) -> Optional[str]:
    """入摘要與檔案鎖或空間檔表->輸出對齊列->回str或None"""
    if "readonly_locked" in data and "gitignore_modified" in data:
        locked = data.get("readonly_locked", 0)
        already = data.get("readonly_already_locked", 0)
        unlocked = data.get("readonly_unlocked", 0)
        gi_mod = data.get("gitignore_modified", False)
        return (
            f"{summary}\n"
            f"  locked={locked}, already_locked={already}, unlocked={unlocked}, gitignore_modified={gi_mod}"
        )
    if "path" in data and "protected" in data and "os_readonly" in data:
        return summary
    if len(data) == 2 and "path" in data and ("locked" in data or "unlocked" in data):
        return summary
    raw_files = data.get("files")
    if isinstance(raw_files, list):
        dict_files = [f for f in raw_files if isinstance(f, Mapping)]
        if not dict_files:
            return f"{summary}\n  (none)"
        first = dict_files[0]
        if "os_readonly" in first:
            sp_w = max(len(str(f.get("space", ""))) for f in dict_files)
            lines = [summary]
            for f in dict_files:
                tag = "[LOCKED]  " if f.get("os_readonly") is True else "[UNLOCKED]"
                sp_s = str(f.get("space", ""))
                p_s = str(f.get("path", ""))
                lines.append(f"  {tag} {sp_s:<{sp_w}}  {p_s}")
            return "\n".join(lines)
        if "rel_path" in first:
            lines = [summary]
            for f in dict_files:
                rp = str(f.get("rel_path", ""))
                sz = f.get("size_bytes")
                ch = f.get("content_hash")
                sz_s = f"  ({sz} B)" if type(sz) is int else ""
                ch_s = f"  {ch[:12]}" if type(ch) is str and ch else ""
                lines.append(f"  {rp}{sz_s}{ch_s}")
            return "\n".join(lines)
    return None


def _render_env_payload(summary: str, data: Mapping[str, JsonValue]) -> Optional[str]:
    """入摘要與虛擬環境負載->輸出環境清冊修復或GC結果->回str或None"""
    raw_envs = data.get("environments")
    if isinstance(raw_envs, list):
        dict_envs = [e for e in raw_envs if isinstance(e, Mapping)]
        if not dict_envs:
            return f"{summary}\n  (none)"
        lines = [summary]
        for e in dict_envs:
            tag = "[ACTIVE]  " if e.get("active") is True else "[INACTIVE]"
            meta = e.get("metadata")
            label = ""
            if isinstance(meta, Mapping):
                grp = meta.get("group")
                eh = meta.get("env_hash")
                if type(grp) is str and grp:
                    label = f"{grp} ({eh[:12]})" if type(eh) is str and eh else grp
            env_dir = e.get("env_dir")
            if not label and type(env_dir) is str and env_dir:
                label = Path(env_dir).name
            mods = e.get("bound_modules")
            mod_s = f"  modules=[{', '.join(str(m) for m in mods)}]" if isinstance(mods, list) and mods else ""
            dir_s = f"  {env_dir}" if type(env_dir) is str and env_dir else ""
            lines.append(f"  {tag} {label}{mod_s}{dir_s}")
        return "\n".join(lines)
    if "reused" in data and "duration_ms" in data and "env_dir" in data:
        lines = [summary]
        lines.append(f"  Env Dir : {data.get('env_dir')}")
        py_exe = data.get("python_exe")
        if type(py_exe) is str and py_exe:
            lines.append(f"  Python  : {py_exe}")
        lines.append(f"  Reused  : {data.get('reused')} ({data.get('duration_ms')} ms)")
        return "\n".join(lines)
    if "removed_dirs" in data and "skipped_locked_dirs" in data:
        rem = data.get("removed_dirs")
        skip = data.get("skipped_locked_dirs")
        ret = data.get("retained_rollback_dirs")
        stg = data.get("cleaned_staging_dirs")
        rem_n = len(rem) if isinstance(rem, list) else 0
        skip_n = len(skip) if isinstance(skip, list) else 0
        ret_n = len(ret) if isinstance(ret, list) else 0
        stg_n = len(stg) if isinstance(stg, list) else 0
        lines = [
            summary,
            f"  removed={rem_n}, skipped_locked={skip_n}, retained_rollback={ret_n}, cleaned_staging={stg_n}",
        ]
        if isinstance(rem, list) and rem:
            for d_p in rem[:20]:
                lines.append(f"  - {d_p}")
        return "\n".join(lines)
    return None


def _render_validation_reports(summary: str, data: Mapping[str, JsonValue]) -> Optional[str]:
    """入摘要與報告清單->輸出環境或擴充校驗報告->回str或None"""
    raw_reps = data.get("reports")
    if "ok" not in data or not isinstance(raw_reps, list):
        return None
    dict_reps = [r for r in raw_reps if isinstance(r, Mapping)]
    if not dict_reps:
        return summary
    first = dict_reps[0]
    inner_rep = first.get("report")
    if isinstance(inner_rep, Mapping) and "quick_ok" in inner_rep:
        lines = [summary]
        for item in dict_reps:
            mod_s = str(item.get("module", ""))
            rep = item.get("report")
            if not isinstance(rep, Mapping):
                continue
            q_ok = rep.get("quick_ok") is True
            d_ok = rep.get("deep_import_ok")
            ok = q_ok and (d_ok is not False)
            tag = "[OK]  " if ok else "[FAIL]"
            parts = [f"quick={'ok' if q_ok else 'fail'}"]
            if d_ok is not None:
                parts.append(f"deep={'ok' if d_ok is True else 'fail'}")
            lines.append(f"  {tag} {mod_s}  ({', '.join(parts)})")
            issues = rep.get("issues")
            if isinstance(issues, list):
                for iss in issues:
                    lines.append(f"    - {iss}")
        return "\n".join(lines)
    if "target_module" in first and "issues" in first:
        lines = [summary]
        for item in dict_reps:
            tgt = str(item.get("target_module", ""))
            issues = item.get("issues")
            iss_list = issues if isinstance(issues, list) else []
            has_err = any(
                isinstance(i, Mapping) and str(i.get("severity", "")).lower() == "error"
                for i in iss_list
            )
            tag = "[FAIL]" if has_err else "[OK]  "
            lines.append(f"  {tag} {tgt} ({len(iss_list)} issues)")
            for iss in iss_list:
                if isinstance(iss, Mapping):
                    sev = str(iss.get("severity", "issue")).upper()
                    msg = str(iss.get("message", iss))
                    lines.append(f"    - [{sev}] {msg}")
                else:
                    lines.append(f"    - {iss}")
        return "\n".join(lines)
    return None


def _render_space_and_gitignore(summary: str, data: Mapping[str, JsonValue]) -> Optional[str]:
    """入摘要與空間或gitignore負載->輸出人類可讀行->回str或None"""
    if set(data.keys()) == {"groups"} and isinstance(data.get("groups"), Mapping):
        return summary
    if "changed" in data and "target_uri" in data and "groups" in data:
        lines = [summary, f"  Target: {data.get('target_uri')}"]
        raw_grps = data.get("groups")
        if isinstance(raw_grps, Mapping) and raw_grps:
            grp_parts = [f"{k}({len(v) if isinstance(v, list) else 0})" for k, v in raw_grps.items()]
            lines.append(f"  Groups: {', '.join(grp_parts)}")
        return "\n".join(lines)
    if set(data.keys()) == {"removed_rows"}:
        return summary
    if {"space", "consumer", "from_gen", "to_gen", "acked"} <= set(data.keys()):
        return summary
    raw_spaces = data.get("spaces")
    if isinstance(raw_spaces, list):
        dict_sp = [s for s in raw_spaces if isinstance(s, Mapping)]
        if not dict_sp:
            return f"{summary}\n  (none)"
        first = dict_sp[0]
        if "generation" in first and "file_count" in first:
            id_w = max(len(str(s.get("space_id", ""))) for s in dict_sp)
            lines = [summary]
            for s in dict_sp:
                sid = str(s.get("space_id", ""))
                gen = s.get("generation", 0)
                fc = s.get("file_count", 0)
                cur = s.get("cursors")
                cur_n = len(cur) if isinstance(cur, list) else 0
                lines.append(f"  {sid:<{id_w}}  gen={gen}  files={fc}  cursors={cur_n}")
            return "\n".join(lines)
        if "space_id" in first and "entries" in first:
            id_w = max(len(str(s.get("space_id", ""))) for s in dict_sp)
            lines = [summary]
            for s in dict_sp:
                sid = str(s.get("space_id", ""))
                watch_s = "on" if s.get("watch") is True else "off"
                ents = s.get("entries")
                ent_n = len(ents) if isinstance(ents, list) else 0
                desc = s.get("description")
                desc_s = f"  {desc}" if type(desc) is str and desc else ""
                lines.append(f"  {sid:<{id_w}}  watch={watch_s:<3}  entries={ent_n}{desc_s}")
            return "\n".join(lines)
    if "space_id" in data and "generation" in data and "file_count" in data:
        lines = [summary, f"  Files      : {data.get('file_count', 0)}"]
        mk = data.get("merkle_root")
        if type(mk) is str and mk:
            lines.append(f"  Merkle Root: {mk[:16]}")
        ch = data.get("config_hash")
        if type(ch) is str and ch:
            lines.append(f"  Config Hash: {ch[:16]}")
        cur = data.get("cursors")
        if isinstance(cur, list) and cur:
            cur_parts = [
                f"{c.get('consumer_id')}@{c.get('acked_gen')}"
                for c in cur
                if isinstance(c, Mapping)
            ]
            if cur_parts:
                lines.append(f"  Cursors    : {', '.join(cur_parts)}")
        return "\n".join(lines)
    if "space_id" in data and "from_gen" in data and "to_gen" in data and "added" in data:
        added = data.get("added") if isinstance(data.get("added"), list) else []
        mod = data.get("modified") if isinstance(data.get("modified"), list) else []
        deleted = data.get("deleted") if isinstance(data.get("deleted"), list) else []
        lines = [summary, f"  added={len(added)}, modified={len(mod)}, deleted={len(deleted)}"]
        shown_cnt = 0
        for sign, bucket in (("+", added), ("~", mod), ("-", deleted)):
            for p_item in bucket:
                if shown_cnt < 50:
                    lines.append(f"  {sign} {p_item}")
                shown_cnt += 1
        if shown_cnt > 50:
            lines.append(f"  ... ({shown_cnt - 50} more)")
        return "\n".join(lines)
    raw_batches = data.get("batches")
    if isinstance(raw_batches, list):
        dict_b = [b for b in raw_batches if isinstance(b, Mapping)]
        if not dict_b:
            return summary
        id_w = max(len(str(b.get("space_id", ""))) for b in dict_b)
        lines = [summary]
        for b in dict_b:
            sid = str(b.get("space_id", ""))
            fg = b.get("from_gen", 0)
            tg = b.get("to_gen", 0)
            a_n = len(b["added"]) if isinstance(b.get("added"), list) else 0
            m_n = len(b["modified"]) if isinstance(b.get("modified"), list) else 0
            d_n = len(b["deleted"]) if isinstance(b.get("deleted"), list) else 0
            lines.append(f"  {sid:<{id_w}}  gen {fg} -> {tg}  +{a_n} ~{m_n} -{d_n}")
        return "\n".join(lines)
    if "space_id" in data and "matched" in data and "reason" in data:
        lines = [summary]
        for label, key in (("Entry  ", "matched_entry"), ("Include", "matched_include"), ("Exclude", "matched_exclude"), ("Source ", "source_space")):
            val = data.get(key)
            if val is not None and val != "":
                lines.append(f"  {label}: {val}")
        return "\n".join(lines)
    if "rel_path" in data and "content_hash" in data and "size_bytes" in data:
        lines = [summary, f"  Size: {data.get('size_bytes')} B"]
        abs_p = data.get("abs_path")
        if type(abs_p) is str and abs_p:
            lines.append(f"  Path: {abs_p}")
        return "\n".join(lines)
    return None


def _flatten_config_entries(prefix: str, mapping: Mapping[str, JsonValue], out: list[str]) -> None:
    """入前綴、巢狀映射與輸出表->展開點號鍵值行->回None"""
    for k in sorted(mapping.keys()):
        v = mapping[k]
        full_k = f"{prefix}.{k}"
        if isinstance(v, Mapping) and v:
            _flatten_config_entries(full_k, v, out)
        else:
            out.append(f"  {full_k} = {json.dumps(v, ensure_ascii=False)}")


def _render_config_and_contributes(summary: str, data: Mapping[str, JsonValue]) -> Optional[str]:
    """入摘要與組態或擴充清單->輸出精簡行->回str或None"""
    if set(data.keys()) == {"value"}:
        return summary
    if {"module", "key", "value", "local"} <= set(data.keys()):
        layer = "local" if data.get("local") is True else "project"
        val_s = json.dumps(data.get("value"), ensure_ascii=False)
        return f"{summary}\n  {data.get('module')}.{data.get('key')} = {val_s} (layer={layer})"
    if {"module", "key", "removed"} <= set(data.keys()):
        return summary
    if summary == "Extension points:" and all(isinstance(v, list) for v in data.values()):
        lines = [summary]
        for mid_k in sorted(data.keys()):
            pts = data[mid_k]
            if isinstance(pts, list) and pts:
                lines.append(f"  - {mid_k}: {', '.join(str(p) for p in pts)}")
            else:
                lines.append(f"  - {mid_k}: (none)")
        return "\n".join(lines)
    if summary.startswith(("Config for '", "Workspace module configurations:")) and all(
        isinstance(v, Mapping) for v in data.values()
    ):
        lines = [summary]
        for mid_k in sorted(data.keys()):
            mod_cfg = data[mid_k]
            if isinstance(mod_cfg, Mapping) and mod_cfg:
                _flatten_config_entries(mid_k, mod_cfg, lines)
            else:
                lines.append(f"  {mid_k} (empty)")
        return "\n".join(lines)
    return None


def _render_doctor_report(summary: str, data: Mapping[str, JsonValue]) -> Optional[str]:
    """入摘要與doctor報表->依嚴重度分級輸出健康總覽與去重修復指令->回str或None"""
    if "overall_status" not in data or "core_checks" not in data or "module_checks" not in data:
        return None
    overall = str(data.get("overall_status", "ok")).upper()
    lines: list[str] = [f"{summary} [{overall}]"]
    raw_core = data.get("core_checks")
    if isinstance(raw_core, list):
        lines.append("  Core Checks:")
        if not raw_core:
            lines.append("    [OK] All core static checks passed.")
        for item in raw_core:
            if not isinstance(item, Mapping):
                continue
            sev = str(item.get("severity", "ok")).upper()
            code = str(item.get("code", ""))
            msg = str(item.get("message", ""))
            lines.append(f"    [{sev}] {code}: {msg}")
    raw_mods = data.get("module_checks")
    if isinstance(raw_mods, list) and raw_mods:
        lines.append("  Module Health Checks:")
        for mc in raw_mods:
            if not isinstance(mc, Mapping):
                continue
            m_sev = str(mc.get("status", "ok")).upper()
            mod_id = str(mc.get("module", ""))
            lbl = str(mc.get("label") or mc.get("check") or "")
            m_sum = str(mc.get("summary", ""))
            title = f"{mod_id}/{lbl}" if lbl and lbl != mod_id else mod_id
            lines.append(f"    [{m_sev}] {title}: {m_sum}")
            raw_items = mc.get("items")
            if isinstance(raw_items, list):
                for sub in raw_items:
                    if not isinstance(sub, Mapping):
                        continue
                    s_sev = str(sub.get("severity", "ok")).upper()
                    if s_sev == "OK":
                        continue
                    lines.append(f"      - [{s_sev}] {sub.get('code', '')}: {sub.get('message', '')}")
    raw_fixes = data.get("recommended_fixes")
    if isinstance(raw_fixes, list) and raw_fixes:
        lines.append("  Recommended Fixes:")
        for fix_cmd in raw_fixes:
            if type(fix_cmd) is str and fix_cmd:
                lines.append(f"    $ {fix_cmd}")
    return "\n".join(lines)


def format_system_result_text(summary: str, data: JsonObject) -> str:
    """入摘要與資料映射->依結構分派人類可讀格式或回退JSON->回str"""
    if not data:
        return summary
    encoded = DataclassCodec.encode(data)
    if not isinstance(encoded, Mapping):
        return f"{summary}\n{json.dumps(encoded, indent=2, ensure_ascii=False)}"
    if _is_raw_inspect_payload(encoded):
        return f"{summary}\n{json.dumps(encoded, indent=2, ensure_ascii=False)}"
    raw_mods = encoded.get("modules")
    if isinstance(raw_mods, list):
        return _render_modules_list(summary, raw_mods)
    if "daemon_online" in encoded and "installed_module_count" in encoded:
        return _render_workspace_status(summary, encoded)
    if "installed" in encoded and "removed" in encoded and "transitions" in encoded:
        return _render_deployment_report(summary, encoded)
    if "online" in encoded and (
        "status" in encoded or set(encoded.keys()) <= {"online", "spawn_reaping_paused", "spawn_reaped_count"}
    ):
        return _render_daemon_status(summary, encoded)
    for renderer in (
        _render_doctor_report,
        _render_daemon_action,
        _render_uri_payload,
        _render_file_lock_or_ls_files,
        _render_env_payload,
        _render_validation_reports,
        _render_space_and_gitignore,
        _render_config_and_contributes,
    ):
        rendered = renderer(summary, encoded)
        if rendered is not None:
            return rendered
    return f"{summary}\n{json.dumps(encoded, indent=2, ensure_ascii=False)}"
