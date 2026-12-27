# 需求規格書 (Requirements Specification)

> **建立日期**：2026-12-26  
> **上游討論**：無（依已定案之《`vscode-support 2.0` 子模組架構設計規格》與前置拍板決策 `[P01:DR-01]`~`[P01:DR-03]` 轉譯）  
> **計畫帳本**：[plan.md](./plan.md)  

> **追溯契約**：本規格書宣告之所有活躍 `FR-XX`、`EC-XX`、`NFR-XX` 編號將於 `code.p04` 與 `code.p06` 接受 `python yscb.py aw plan check` 自動化 1:1 需求追溯核驗；已廢棄條目請以刪除線 `~~FR-XX~~` 標記而非直接刪號重編。

> **階段拍板決策**：
> - `[P01:DR-01]` **分支與交付邊界**：於已合併 `perf/sub04-v2-full-audit` 之 `core_v2` 開工；`sub_01` 聚焦 `CORE-ADD-01/02` 與 `vscode-support 2.0` 完整本體（路線 A 本地擴充 3 內建視圖、Config GUI、`ViewProtocol v1` 擴充點底座與模擬測試），各業務模組實戰 `contributes/vscode-support.json` 與本倉專案適配留待 `sub_02+`。
> - `[P01:DR-02]` **純 2.0 接管**：`.vscode/settings.json` 僅依 2.0 六託管頂層鍵契約操作，不實作 1.x `_yscb_managed` 遷移相容邏輯。
> - `[P01:DR-03]` **現行 Core 2.0 對齊**：模組路徑 `yscb/source/vscode-support/`；範例與測試對齊現行 `aw.*` / `kdb.docs://` 協定；`contributes/core.json` 採 `"spaces": {"gitignore": ...}`；`VscodeProjectionReport` 繼承 `HumanRenderable`；符合現行 46 條 `dev check`（含 `README.md`、`assets/{usage_guide,config_guide}.md`）與 `docs/vscode-support/` 7 類 `coding.*` 體系。

---

## 1. 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應決策 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `CORE-ADD-01` Daemon 遙測快照增補 | 於 `DaemonStatusSnapshot` 尾部向後相容新增 5 具預設值欄位：`daemon_rss_mb: float = 0.0`（複用 `read_process_rss_kb()/1024.0`）、`total_in_flight_tasks: int = 0`（截斷前總筆數）、`active_background_turns: int = 0`、`queued_background_events: int = 0`、`periodic_schedules: tuple[JsonObject, ...] = ()`（按 `task_id ASC` 排序凍結）；`snapshot_status()` 如實填充並通過欄位校驗與既有關聯測試。 | P0 | P01:DR-01 |
| **FR-02** | `CORE-ADD-02` `core.config.inspect` 雙層溯源 | 於 `config_inspect` 依 `resolve_active_caller_module()` 與 `is_active_cross_workspace_call()` 隔離：本機頂層 CLI/RPC 或查詢自身時額外回傳 `project_layer`、`local_layer`（剔除所有 `secret_field` 鍵，無明文亦無偽字串）與按字典序排序之 `configured_local_secrets: list[str]`；跨倉或其他模組查詢他模組時一律不回傳 `local_layer` 與 `configured_local_secrets`。 | P0 | P01:DR-01 |
| **FR-03** | `vscode-support 2.0` 骨架、`sdk.py` 與 5 份 `contributes` | 建立 `yscb/source/vscode-support/` 含 `manifest.json`（Tier 0，必選 `core`，選配 `dev`/`agents-workflow`/`knowledge-db`，`pip_dependencies = {}`）、`.yscbignore`、`configurable/config.project.json.tmpl`、`sdk.py`（`VscodeSupportConfig`、`CONTRIB_ID_PATTERN`、`ViewProtocol v1` 全套強型別 DTO、`VSCODE_EXTENSION_POINTS` 4 擴充點、`VscodeProjectionReport(HumanRenderable)` 與 3 支 `TaskRef`）及 `contributes/{core,dev,vscode-support,knowledge-db,agents-workflow}.json`。 | P0 | P01:DR-01, P01:DR-03 |
| **FR-04** | 防 `yscb.py` 遮蔽之雙形態 SDK 型別橋接 | `stub_bridge.py` 於 `cache://@/typings/yscb/` 與 `<pkg>/` 強制建立空 `__init__.py` 形成 Regular Package，鏡像各活躍模組（`module.source://` 優先於 `module://`）之單檔 `sdk.py` 或子套件 `sdk/**/*.py` 並清除切換殘留與孤兒包；組裝 `python.analysis.stubPath`（遇非受管 `stubPath` 或 `pyrightconfig.json`/`pyproject.toml` 衝突則不覆寫並回報 `warnings`）與 `python.analysis.extraPaths`（含 `core.env.check(deep=False)` 回傳之啟用 Tier 1 venv `site-packages`）。 | P0 | P01:DR-01 |
| **FR-05** | 宣告式 JSON Schema 物化與孤兒清理 | `schema_projector.py` 消費 `core.schema.inspect`（config + contributes schema）與 `vscode-support.json_schemas` 擴充點，原子物化 `.vscode/schemas/` 下單檔 Schema、更新 `json.schemas` 映射並清理已移除模組或已解綁之孤兒 Schema 檔。 | P0 | P01:DR-01 |
| **FR-06** | Token-Preserving 頂層 JSONC 無損修補 | `jsonc.py` 僅局部修補 6 個託管頂層鍵（`python.analysis.stubPath`、`python.analysis.extraPaths`、`files.watcherExclude`、`search.exclude`、`json.schemas`、`_yscb_managed`），100% 保留其餘頂層鍵與所有行內／塊狀註解；新增末鍵必於原末項 `value_end`（註解前）補單一 `,`，刪除末鍵同步剝除新末項殘留 `,`，寫前通過託管零尾逗號斷言與 `normalize_jsonc_for_validation` + `json.loads` 驗證。 | P0 | P01:DR-02 |
| **FR-07** | 路線 A 本地擴充四步原子合成與反向清理 | `ext_synthesizer.py` 以 `yscb-activity.svg` → `dist/extension.js` → `yscb-workspace.json`（含 `uri_mounts`、`host_dir_rel`、`yscb_root_rel`、`yscb_entry_rel`、`python_executable_hint`、`agent_env_prefixes`、`status_poll_ms` 與兩份 SHA-256）→ 確定性 `package.json`（含 `"extensionKind": ["workspace"]`、小寫容器 `yscb-explorer`、3 內建視圖、動態貢獻視圖與 `view/title` / `view/item/context` 按鈕）順序 Zero-Touch 落盤；當 `sync_local_extension=False` 或 `sync_pylance_stubs=False` 時反向清除對應受管目錄。 | P0 | P01:DR-01, P01:DR-03 |
| **FR-08** | CLI 3 子命令、事件路由與 `dev check` 驗證器 | `module_entry.py` 實作 `vscode status`（`SAFE` 無鎖唯讀）、`vscode sync [--dry-run]`（`CONDITIONAL`、`lock="vscode:sync"` `SERIALIZE`）、`vscode revert`（`CONDITIONAL`、`lock="vscode:sync"` `SERIALIZE`）；訂閱 `WORKSPACE_RELOADED_EVENT` / `CONFIG_CHANGED_EVENT`（`auto_sync=True` 時對帳）與 `MODULE_REMOVING_EVENT`（僅自身被移除時觸發 `revert`）；提供 `vscode-support.validate_contributes_and_bundle` 驗證識別碼白名單與 `bundle_manifest.json` 源文件 SHA-256。 | P0 | P01:DR-01 |
| **FR-09** | TS 四態連線機與零 Idle TTL 污染 RPC | `rpcClient.ts` 實作 `SLEEPING`/`CONNECTING`/`ONLINE`/`STOPPING` 四態機與單調 `connectionEpoch`；建連前校驗 `daemon.json.workspace_root` 與 `realYscbRoot` 同端一致；以 `stream_id=0` 傳送 `HELLO` 與 `CONTROL_{STATUS,RELOAD,STOP}`；業務呼叫分配正奇數 `stream_id`，觀測查詢固定 `priority="background"` 與 `allow_conditional=false`（0 次 Idle TTL 刷新）。 | P0 | P01:DR-01 |
| **FR-10** | TS 內建視圖、貢獻視圖與位元組安全離線讀取 | `viewCoordinator.ts` 與 `offlineStore.ts` 實作 3 個內建視圖（`yscb.daemonRuntime`、`yscb.modulesConfig`、`yscb.tasksAndSpaces`）、貢獻視圖／狀態列／Problems 診斷投影、休眠期 `offline_snapshot_uri` 讀取（回退 `workspaceState`）與短句柄讀取 `.cache/logs/**/*.jsonl`（合併在線 `profiler_summary` 依 `turn_id` 去重）。 | P0 | P01:DR-01 |
| **FR-11** | TS Nonce CSP 雙層 Config GUI 與機密保護 | `configWebview.ts` 以 `default-src 'none'; script-src 'nonce-<r>'; style-src 'nonce-<r>'` CSP 呈現 `Project / Local` 雙層表單；在線走 `core.config.inspect` RPC，休眠零進程直讀 `.vscode/schemas/config/<mod>.schema.json` 與 `config/<mod>/config.project.json`（手動載入 Local 走 `--cold --json`）；`config.set` 值強制 `JSON.stringify(typedValue)` 且全域旗標置於 `--` 前；`writeOnly: true` 機密鎖定 Local 層並實作留空略過 / 本機 TCP RPC 覆寫 / `unset --local` 清除三態。 | P0 | P01:DR-01 |
| **FR-12** | TS 兩階段沙盒、`pythonExe` 四階探針與免 Shell 執行器 | `safetyRouter.ts` 實作兩階段 `SemanticUri` `realpathSync.native` 沙盒（`normComparePath` + `isWithinRoot`）；`pythonExe` 四階實跑驗證（Python >= 3.11）與記憶體快取；`buildSanitizedBaseEnv()`（`execFile` 無頭冷指令）與 `buildSanitizedHumanPtyEnvDelta()`（28 鍵 `null`-Overlay + `agent_env_prefixes` + `TERM` 補正，`createTerminal({ shellPath, shellArgs, env })` 真實 PTY 互動執行），全程零 Shell 拼接與零 `sendText()`。 | P0 | P01:DR-01 |

---

## 2. 邊界與異常情況 (Edge Cases & Failure Modes)

> **防禦原則**：逐條界定非法輸入、空值、併發／中斷或外部依賴失效之確定性錯誤碼與恢復行為，嚴禁以靜默回傳空值掩蓋異常。

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `.vscode/settings.json` 非頂層物件、括號／字串未閉合，或含既有非託管尾逗號（如 `[80, 120,]`）與行尾註解 | 結構損毀一律拋 `ErrorCode.CONFIG_INVALID` 拒絕覆寫；合法非託管尾逗號與註解 100% 保留，本模組寫入／刪除後自身 6 鍵與受影響頂層末項絕不殘留尾逗號。 |
| **EC-02** | 貢獻項 `view_id` / `status_bar_id` / `schema_id` / `diag_id` 或 `ViewActionSpec.id` 含 `-`/`.`/`/`/`||`/空白或同視圖動作 ID 重複 | 於 `sdk.py` `__post_init__`、`validate_contributes_and_bundle`（`dev check`）與 `ext_synthesizer.py` 三處同步拒絕並拋出明確驗證錯誤。 |
| **EC-03** | Dev Container / Bind Mount 出現宿主机異端 `daemon.json.workspace_root`（含 `--network=host`）或跨 OS 不可執行 `pythonExe`（`ENOEXEC`） | `rpcClient` 判定路徑異端或 `ENOENT` 後執行 `0` 次 TCP 建連維持 `SLEEPING`；`pythonExe` 四階實跑探針自動跳過 `ENOEXEC`/懸空連結，無縫降級至當前容器內可用 Python 3.11+。 |
| **EC-04** | Daemon 停機、`SIGKILL` 殘留死檔，或執行中重啟換代（新 `boot_id`） | 斷線重讀 `daemon.json` 若檔案消失、異端或 `(port, boot_id)` 未變即轉 `SLEEPING` 執行 `0` 次盲目重試；出現同端新 `boot_id` 時遞增 `connectionEpoch`、銷毀舊 Socket 並以 `DAEMON_RESTARTED` 拒絕舊在途 Promise 後單飛重連。 |
| **EC-05** | 休眠態寫入 `writeOnly: true` 機密明文，或 RPC 逾時／斷線／冷指令失敗 | 嚴禁機密進入 CLI `argv`（`safetyRouter` 強制攔截）；前端鎖定送出並顯示狀態提示，以 `10000 ms` 上限無參喚醒 Daemon 握手後走 `127.0.0.1` TCP RPC 寫入；錯誤日誌嚴禁輸出 `auth_token`、`CALL_START` `payload` 或 `err.cmd`/`err.spawnargs`。 |
| **EC-06** | `SemanticUri` 含 `..`、`:`、控制字元、未綁定 `@/`、禁止協定（`config.local://`/`yscb.venv://`）、同前綴兄弟目錄 `/proj2`、懸空／越界 Symlink、機密黑名單，或目標檔尚不存在 | 前述越界／黑名單一律攔截 `ACCESS_DENIED`；目標檔不存在時 `Problems` 允許掛載 `vscode.Uri.file`，`open_file`/`open_diff` 顯示友善提示而不拋 `ENOENT`。 |
| **EC-07** | `.jsonl` 讀取 `offset > 0` 切於多位元組 UTF-8 中間、單行超過 `64 KiB`（`indexOf(0x0A) === -1`）或日誌輪替 `stat.size < byte_offset` | 輪替時歸零；`offset > 0` 先於原始 `Buffer` 搜尋 `0x0A`，`-1` 丟棄整塊避免亂碼，否則自 `nlIdx + 1` 解碼 UTF-8 並逐行容錯 `JSON.parse()`；`finally` 必關檔案句柄。 |
| **EC-08** | `watch_globs` 短時間觸發大量檔案事件（如 1,000 筆）或視圖處於折疊隱藏態 | 硬排除 `.git/**`/`node_modules/**`/`.venv/**`/`__pycache__/**`/未顯式指定之 `.cache/**`；隱藏態僅標 `stale=true` 不發 RPC；經 `350 ms` trailing debounce、Single-Flight `dirty` 合併與 `MAX_CONCURRENT_BG_VIEWS = 4` 防雪崩。 |
| **EC-09** | 移除其他模組（非 `vscode-support`），或於無 `extension_src/` 之已發布封包環境執行 `validate_contributes_and_bundle` | `MODULE_REMOVING_EVENT` mapper 精確比對 `"vscode-support" in p.modules`，他模組移除不觸發 `revert` 而交由 `WORKSPACE_RELOADED_EVENT` 增量清理；無 `extension_src/` 時 validator 自動略過源碼雜湊比對不誤報 `FAIL`。 |
| **EC-10** | Windows 下寫入 `.vscode/settings.json` 遇 `PermissionError`，或啟動後偵測 `yscb-workspace.json` 雜湊異動 | Python 寫入層對 `PermissionError` 執行最多 3 次（`50/100/150 ms`）短退避重試；Extension 偵測 `package_json_sha256` / `extension_bundle_sha256` 異動僅寫 Output 警告與非阻斷 `[Reload Window]` 提示，不鎖死視圖。 |

---

## 3. 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 零執行期依賴與封包體積 | Python `pip_dependencies = {}`（100% stdlib 3.11+）；TS Extension 執行期 npm `dependencies = {}`，預編譯單檔 `assets/extension/dist/extension.js < 200 KiB`；`.yscbignore` 排除 `extension_src/` 與 `node_modules/`。 |
| **NFR-02** | 靜態憲法與防漂移雙閘門 | `yscb dev check vscode-support --strict` 零豁免通過全部 46 條規則（零 `Any` / `pathlib.Path` / `os.path` / `subprocess` / `threading.Lock`）；`tests/test_bundle_sync.py` 與 `contributes/dev.json` 驗證器雙重確保 `extension_src/` 與 `bundle_manifest.json` SHA-256 同步。 |
| **NFR-03** | 零喚醒、零污染與 Zero-Touch | `SLEEPING` 態背景 0 次冷啟動 Python；在線背景觀測 0 次刷新 `IdleTtlMonitor`；Extension 常態持有 0 個磁碟開啟句柄；Python 重複 `sync` 無異動時 0 磁碟寫入（檔案 `mtime_ns` 不變）。 |
| **NFR-04** | 跨平台與 Dev Container 安全隔離 | `package.json` 固定 `"extensionKind": ["workspace"]`；Windows 路徑大小寫與尾點空白正規化；全程無 Shell 拼接；嚴守 `Honest-but-Buggy` 基準，不引入直譯器／底層黑魔法。 |
| **NFR-05** | 併發一致性與完全可逆性 | 所有 `.vscode/` 與 `cache://@/typings/` 變更入口共持 `@task(lock="vscode:sync", concurrency=ConcurrencyMode.SERIALIZE)`；`revert` 與自身卸載 100% 還原託管設定並清除受管目錄。 |
| **NFR-06** | 測試驗證與雙層文檔合規 | `core` 與 `vscode-support` 單元／整合測試及 Node 端 TS 邏輯測試 100% PASS；補齊模組 `README.md`、`assets/{usage_guide,config_guide}.md` 與 `docs/vscode-support/` 系統知識庫並通過 `kdb docs check --strict`。 |

- **既有知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)**：已查閱 [docs/core/DESIGN_NOTES.md](../../../docs/core/DESIGN_NOTES.md)（`DN-01` Honest-but-Buggy、`DN-05` CallerMode 防 Agent PTY 誤判與 Fail-Closed、`DN-06` RPC 收單與唯讀 `daemon.json`、`DN-07` 嚴格鎖序）與 [docs/dev/DESIGN_NOTES.md](../../../docs/dev/DESIGN_NOTES.md)（`DN-01` 確定性 Zip、`DN-03` 零殘留契約、`DN-04` `-W error::ResourceWarning`、`DN-05` Linux `virtiofs` `-j 2` 測試並發提醒）。
