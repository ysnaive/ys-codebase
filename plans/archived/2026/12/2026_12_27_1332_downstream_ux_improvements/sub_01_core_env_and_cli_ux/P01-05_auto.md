# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-27  
> **上游討論**：[../discuss_downstream_ux_spec.md](../discuss_downstream_ux_spec.md)｜[../downstream_ux_spec.md](../downstream_ux_spec.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | `core.restore_default` 內建白名單 | 於 `yscb/source/core/contributes/core.json` 宣告 `gated_allow_rules.core.restore_default`（`^restore(?: --offline)?$`），使標準 `restore` / `restore --offline` 在健康工作區自動降級視同 `CONDITIONAL`；`--ignore-sha256`、`--provider`、`--force` 與損毀 Fail-Closed 維持 `GATED`。 | DR-04 | P0 |
| **FR-02** | `yscb.py` 雙觸發懶驗證與自動還原 | 以 `yscb/.cache/core/env_verify_stamp.json` 實作快路徑 3-stat 印記檢查（`yscb.config.json` `(mtime_ns, size)`、`.modules/` `mtime_ns`、`config/core/config.*.json` `mtime_ns`、`py_tag` 與 `env_verify_interval_sec=21600`）；異動／換機／換 Python 即時核驗、滿 6 小時週期本地核驗；非豁免指令偵測缺漏／版本漂移／缺 `.venv` 且 `auto_restore_on_drift=True` 時，輸出進度至 `stderr` 委派 `core restore` 自癒並接續執行原指令；`core` 套件／環境交易後主動失效印記。 | DR-05 | P0 |
| **FR-03** | 未知頂層指令早退漂移補檢與退出碼對齊 | `_raise_unknown_command_error` 改拋 `ErrorCode.TASK_NOT_FOUND`（退出碼 `3`，對齊 `docs/core/spec.md` §1.3）；CLI 路由遇未知頂層指令早退時補檢 `installed_modules`，若該指令對應未物化模組，於 `remediation` 明示 `Run 'python yscb.py restore' to sync.`。 | DR-01 | P0 |
| **FR-04** | 人類終端診斷、`status` 黑箱補齊與進度／補救提示 | `_render_human_outcome` 於 `stderr` 精簡印出 `event_diagnostics` / `teardown_diagnostics`（零污染 `stdout` 與 `--json`）；`yscb status` 揭露 Tier 1 `.venv` 健康摘要（`healthy/broken`）、`spawn_probe` 沙盒熔斷與 `degraded_modules`；`daemon status` 揭露 `spawn_probe` 熔斷；`yscb.py` 自癒與 `_ensure_tier1_envs` 補進度輸出；控制面逾時／`TRANSPORT_LOST` 補 `remediation`。 | DR-01 | P0 |
| **FR-05** | Daemon 開機離線漂移補追（零領域偏見） | Core Daemon 於 `yscb/.cache/daemon/offline_sync_fp.json` 持久化 `config_watch_roots` 與 `.modules/*/manifest.json` 合併雜湊；`startup_catchup` 僅於無快取檔（首次開機）或偵測到真實離線漂移時發射 `CONFIG_CHANGED_EVENT`（於 `config_watch_roots` 非空時啟用），在線重載後同步刷新基線。 | DR-06, DR-08 | P1 |
| **EC-01** | 安全組態損毀與離線還原失敗邊界 | 安全組態損毀或 `allow_contributed_gated_rules=false` 時，自動還原委派 `core restore` 必由 Core Fail-Closed 阻斷，絕不繞過；離線且無鏡像時回報明確 `remediation`，絕不以舊碼靜默續跑；`--json` 模式下自動還原訊息限輸出 `stderr`。 | DR-04, DR-05 | P0 |
| **NFR-01** | 熱路徑、六域 DAG 與零領域偏見 | 印記快路徑 `<1ms`（純本地 stat、零第三方匯入）；`core` 嚴守六域單向 DAG 與全模組零領域偏見；`.vscode/settings.json` 維持未暫存、`yscb.config.json` 維持乾淨。 | DR-05, DR-08 | P0 |

- **既有踩坑與限制備忘**：遵循 `dev-mod-core` — `yscb.py` 禁頂層匯入 `core` 或第三方；`yscb/source/core/manifest.json` 唯讀鎖禁手改；禁於 `yscb/source/core/` 殘留自動生成契約檔；`spawn_probe` 新增純唯讀檢視函式不可誤遞增 `reaped_count`；`virtiofs` 測試加 `-j 2`。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：
  1. **啟動層 (`yscb.py`)**：`_ensure_deterministic_core_present` 後執行 `_maybe_lazy_verify_and_auto_restore`（讀取 `.cache/core/env_verify_stamp.json` $\to$ 3-stat 快路徑放行，或本地深度核驗 `.modules/*/manifest.json` 與 `.venv/*/.yscb_env_meta.json` $\to$ 必要時重定向 `stdout` 至 `stderr` 委派 `core restore` 並更新印記）。
  2. **CLI 表面層 (`core.surface.cli`)**：`parser.py` 未知指令改拋 `TASK_NOT_FOUND`（退出碼 `3`）；`entrypoint.py` 未知頂層指令早退補檢 `installed_modules` 寫入 `remediation`，人類模式於 `stderr` 印出事件／清理診斷；`fast_session.py` 補齊 `TRANSPORT_LOST` 補救提示。
  3. **啟動與套件編排層 (`core.surface.bootstrap` / `core.packaging`)**：`contributes/core.json` 宣告 `core.restore_default`；`system_pkg_ops.py` 與 `system_render.py` 補齊 `.venv` 健康摘要、`spawn_probe` 熔斷態、`degraded_modules`、交易後刷新印記、控制面 `remediation` 與 `.venv` 建置進度回調。
  4. **守護進程層 (`core.execution.daemon`)**：`spawn_probe.py` 增唯讀 `inspect_spawn_probe`；`service.py` 新增 `.cache/daemon/offline_sync_fp.json` 計算與開機離線漂移補追（複用 `_run_async_config_notifications`）。
- **測試策略歸類**：既有業務功能擴充 + Bug 修正 → 於既有子系統測試檔 `yscb/source/core/tests/_cli_e2e_suite.py`、`yscb/source/core/tests/_runtime_daemon_suite.py`、`yscb/source/core/tests/test_surface_cli_e2e_core_b.py` 與 `yscb/source/core/tests/test_yscb_launcher_e2e.py`（核對既有 launcher 測試檔名）補寫正負向案例並執行 `dev test core --all-scopes -j 2` 全量回歸。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/contributes/core.json` | New | 內建 `gated_allow_rules.core.restore_default`（`^restore(?: --offline)?$`）。 |
| `yscb/source/core/configurable/config.project.json.tmpl` | Modify | 補充預設 `env_verify_interval_sec: 21600`、`auto_restore_on_drift: true`（可選；維持相容）。 |
| `yscb.py` | Modify | 新增雙觸發懶驗證印記快路徑與自動還原委派、`core` 自癒進度輸出、`init` 已初始化但缺模組提示。 |
| `yscb/source/core/core/surface/cli/parser.py` | Modify | `_raise_unknown_command_error` 改拋 `ErrorCode.TASK_NOT_FOUND`。 |
| `yscb/source/core/core/surface/cli/entrypoint.py` | Modify | 未知頂層指令早退補檢 `installed_modules` 漂移寫入 `remediation`；`_render_human_outcome` 印出 `event_diagnostics`/`teardown_diagnostics`。 |
| `yscb/source/core/core/surface/cli/fast_session.py` | Modify | `TRANSPORT_LOST` 補齊 `remediation`。 |
| `yscb/source/core/core/execution/daemon/spawn_probe.py` | Modify | 新增純唯讀 `inspect_spawn_probe(cache_dir)` 回傳 `(reaping_paused, reaped_count)`。 |
| `yscb/source/core/core/execution/daemon/service.py` | Modify | 新增 `.cache/daemon/offline_sync_fp.json` 離線漂移偵測與開機補追、在線重載後更新雜湊。 |
| `yscb/source/core/core/packaging/installer/engine.py` | Modify | `_ensure_tier1_envs` 支援選配 `progress_cb` 匯報 `.venv` 建置進度。 |
| `yscb/source/core/core/surface/bootstrap/system_pkg_ops.py` | Modify | `workspace_status` / `daemon_status` 補齊 `.venv` 健康、`spawn_probe`、`degraded_modules`；交易後失效印記；控制面逾時補 `remediation`；接線 `.venv` 進度回調。 |
| `yscb/source/core/core/surface/bootstrap/system_render.py` | Modify | 渲染 `.venv` 異常摘要、`spawn_probe` 沙盒熔斷態與 `degraded_modules`。 |

- **ADR-01**：將懶驗證印記閘門置於 `yscb.py` 並委派 `core restore` 而非於 `entrypoint.py` 重造還原器，兼顧 `<0.5ms` 零匯入快路徑、純標準庫極簡性與 Core 原生 Fail-Closed 安全守門。

---

## 3. 介面與例外契約規格 (P03)

```python
# core/execution/daemon/spawn_probe.py
def inspect_spawn_probe(cache_dir: HostPath) -> tuple[bool, int]: ...

# core/packaging/installer/engine.py (OfflinePackageEngine._ensure_tier1_envs)
def _ensure_tier1_envs(
    self,
    all_manifests: Sequence[ModuleManifest],
    *,
    offline: bool,
    cancel_token: Optional[CancellationToken],
    progress_cb: Optional[Callable[[str, int, int], None]] = None,
) -> Mapping[ModuleId, EnvSpec]: ...

# yscb.py (internal pure-stdlib helpers)
def _maybe_lazy_verify_and_auto_restore(
    args: Sequence[str],
    host_dir: Path,
    base_cfg: Mapping[str, object],
    local_cfg: Optional[Mapping[str, object]],
    yscb_root: Path,
    caller_cwd: Path,
    script_path: Path,
    *,
    cli_offline: bool,
    json_mode: bool,
    boot_start_ns: int,
) -> Optional[int]: ...
```

- **錯誤與例外契約**：未知指令拋 `ErrorCode.TASK_NOT_FOUND`（退出碼 `3`）；控制面逾時與 `TRANSPORT_LOST` 攜帶非空 `remediation`；自動還原受安全組態損毀或 `allow_contributed_gated_rules=false` 阻斷時回傳 `security_gated`（退出碼 `4`）。
- **Bottom-Up 實作順序**：`contributes/core.json` → `spawn_probe.py` / `daemon/service.py` → `engine.py` → `parser.py` / `fast_session.py` / `entrypoint.py` → `system_pkg_ops.py` / `system_render.py` → `yscb.py` → 測試補寫與全量回歸。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：若在單元測試（`YSCB_TEST_SANDBOX=1` 或無 `config_watch_roots`）中意外觸發開機補追或自動還原，可能干擾既有隔離測試斷言。解法：① Daemon 離線補追僅在 `config_watch_roots` 非空時啟用；② `yscb.py` 自動還原於 `auto_restore_on_drift=False`、豁免指令或 Fail-Closed 狀態安全退讓，並於交易完成後自動刷新印記。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/core/spec.md`, `docs/core/reference.md`, `docs/core/guide.md` | Modify | 記錄 `core.restore_default`、懶驗證印記參數、未知指令退出碼 `3` 與 Daemon 離線補追契約。 |
| **隨包 (`README.md`)** | `yscb/source/core/README.md` | Modify | 補充下游 `restore` 零審批常規化、`env_verify_interval_sec` / `auto_restore_on_drift` 與 `status` 異常摘要說明。 |
| **微觀 (Docstrings)** | 上述異動 `.py` 檔案 | Modify | 維持單行精簡 Docstring 與 Why-Driven 註解，零工單編號殘留。 |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：新增 `core/contributes/core.json`（`core.restore_default`）與補齊 `config.project.json.tmpl` 預設鍵。
- [x] **TASK-02**：實作 `spawn_probe.inspect_spawn_probe`、`daemon/service.py` 離線漂移開機補追，與 `engine.py` `.venv` 建置進度回調。
- [x] **TASK-03**：更新 `parser.py`（`TASK_NOT_FOUND` 退出碼 `3`）、`fast_session.py`（`TRANSPORT_LOST` 補救）、`entrypoint.py`（未知指令漂移補檢與人類模式診斷輸出）、`system_pkg_ops.py` & `system_render.py`（`status`/`daemon status` 黑箱補齊、印記失效與控制面補救）。
- [x] **TASK-04**：實作 `yscb.py` 雙觸發懶驗證印記與自動還原委派、`core` 自癒進度輸出與 `init` 缺模組提示。
- [x] **TASK-05**：補寫並通過 `core` 全量回歸測試與 `dev check core --strict`，完成 `@build` 熱部署。
- [x] **TASK-DOC**：同步更新異動公開介面 Docstrings、Why-Driven 註解與雙層文檔。

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Minor | `DaemonWatcherConfig` 新增 `enable_offline_boot_catchup: bool = False`（於 `build_daemon_impl` 固定設 `True`），兼顧實機開機離線補追與極簡合成單元測試零意外事件 | 實作完成並通過 171/171 全量回歸 |
| TASK-02 | Minor | `engine.py` 改以 `contextvars.ContextVar` 取代 `threading.local` + `getattr`，零反射符合嚴格靜態檢查 | 實作完成並通過 `dev check core --strict` |
