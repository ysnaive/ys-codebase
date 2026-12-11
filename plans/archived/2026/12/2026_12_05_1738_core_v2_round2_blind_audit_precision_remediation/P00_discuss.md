# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core 2.0 第二輪盲審實證缺陷精準修復、契約對齊與假綠測試純化  
> 建立日期：2026-12-05  
> 所屬主計畫：無（獨立標準軌計畫，承接第二輪全倉九維度零錨定盲審與父代理實機複驗結論）  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Bug Fix  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：「請針對第二輪盲審經父代理實證確認的 P0-01、新揭露 P1 核心邊界缺陷與 2 項假綠測試規劃並執行精準修復與雙模驗證（明確排除 OR-01～OR-03 過度細化項與已延後的 S4/S5 效能重構）。」並拍板確認三項邊界契約：`A1 = 方案 1A`（細化 `gitignore.py` 子目錄與擁有者邊界，對齊 1.x 母倉行為）、`A2 = 修訂 env.md §2.1 規格將 venv_group=None 統一改為 mod_<id> 前綴命名`、`A3 = 方案 3A`（於 `_RxAnalyzer` 模擬 `re.search` 隱式 `[\s\S]*` 前綴進行純靜態攔截）。
- **核心目標**：
  1. **單層區段萬用字元線性化與未錨定 `re.search` 靜態防回溯（`P0-01` + `P1-02` / 方案 `3A`）**：將 `foundation/primitives.py` 內 `compile_posix_glob_matcher` 的單層區段匹配由多星號回溯正則改為權杖化線性萬用字元匹配演算法（嚴格 $O(|P| \cdot |S|)$ 且保留 `[z-a]` 反向字元區間拋 `ValueError`）；為 `metadata/config/matrix.py` 之 `has_regex_redos_risk` 擴充選配關鍵字參數 `unanchored_search: bool = False`，於 `re.search` 驗證點模擬未錨定分支之隱式前綴 `_RX_ALL_SYMS`，零魔術字數上限徹底根除 $O(N^2)$ 滑動回溯。
  2. **Windows 不可信 JSON `HostPath` 詞法 UNC 守門、SQLite UNC 四斜線唯讀 URI、純大小寫更名監看與快照嚴格回滾（`P1-01` + `P1-03` + `P1-04` + `P1-05` + `P2-05`）**：在 `ConfigStore` 與 `ContributesAggregator` / `validator.py` 對磁碟 JSON 執行 `"x-yscb-vo": "HostPath"` 驗證與強型別解碼前，執行零系統呼叫詞法同源檢查（本機工作區拒絕一切 UNC，NAS 工作區僅允許同 `\\server\share`）；將 `ModuleDatabase` 唯讀連線對 Windows UNC / WSL 路徑正規化為四斜線空 Authority `file:////<server>/<share>/...?mode=ro`；補齊 `PollingDirectoryWatcher` 對 Windows 純大小寫更名之事件偵測與 `SpaceScanner._patch_paths_locked` 之 `actual_abs` 正名儲存；將 `SnapshotVault.restore_snapshot` 移除舊宿主組態之 `silent_unlink` 改為嚴格刪除以確保失敗時觸發完整逆序回滾。
  3. **共置環境移除物化與單模組預設 `venv_group=None -> mod_<id>` 全鏈路對齊（`P1-06` + `P1-07` / 方案 `A2`）**：修訂 `sub_module_design/packaging/env.md` §1 與 §2.1、`packaging/env/spec.py` 及 `surface/sdk/client.py`，令 `venv_group is None` 時無條件採用單射映射 `f"mod_{manifest.id.value}"`（與 `manifest.py` 禁 `mod_` 共享群組及 `worker_pool.py` `tier1_group_key_for` 100% 合一）；並於 `OfflinePackageEngine.remove` 交易內補呼叫 `_ensure_tier1_envs` 物化存活兄弟模組之縮減版共置環境。
  4. **執行期脫鉤閘門協調、鎖外模組載入、真實子行程管道緩衝排空、母倉 `.gitignore` 對齊與假綠測試純化（`P1-08` + `P1-09` + `P1-10` / 方案 `1A` + `P1-11` + `P1-12` + `P2-01` + `P2-02`）**：將 `StepHostRunner._run_tier0_bounded` 納入 `Tier0HostExitCoordinator`、冷會話 `retain=True` 與三層呼叫 TLS 傳播；將 `WorkspaceKernel._resolve_tier0_disk_output_type` 改為鎖外載入外部 Tier 0 模組防跨執行緒死鎖；於 CLI 與 `yscb.py` 攔截管道關閉（含 Windows `EINVAL`）時以 `os.dup2(devnull, fd)` 排空 `BufferedWriter` 緩衝消除 `Py_FinalizeEx` 退出碼 `120`；依方案 `1A` 細化 `gitignore.py` 允許 `"project"` 宿主對 `yscb_root/release/**` 發出正向忽略規則；於 `yscb.py:_handle_init` 排他鎖內重驗覆寫審批閘門與雙根鎖定；修復 `test_runtime_daemon.py`、`test_metadata_packaging.py`、`test_surface_cli_e2e.py` 與 `test_gate0.py` 之假綠斷言。
- **既有組件復用與查重 (Reuse Discovery)**：直接復用 `Tier0HostExitCoordinator`、`active_step_invocation_scope`、`ImmutableVenvPool._ensure_tier1_envs`、`GitignoreMaterializer.render_managed_block` 與 `_RxAnalyzer` 區間代數引擎，零重複造輪子。
- **邊界排除 (Explicitly Excluded)**：明確排除第二輪元審計識別之過度細化項（`OR-01` 純行數拆檔、`OR-02` 常數基數掛載規則微調、`OR-03` 單機審批權杖極端配額）、已證偽之 `FP-R2-01`，以及原訂延後之 `S4`/`S5` 效能與跨層結構重構；零修改 1.x `ys_codebase/source/*` 與 `ys_codebase/config/core/contribute.json`。
- **架構影響範圍**：`core_v2/source/core/core/` 下 `foundation`、`filesystem/{fs,space,storage}`、`metadata/{config,contributes}`、`packaging/{env,installer}`、`execution/runtime`、`surface/{bootstrap,cli,sdk}`、`core_v2/yscb.py`、`core_v2/sub_module_design/{metadata/config.md,packaging/env.md}` 及 6 支測試套件。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 方案 `1A` — 細化 `gitignore.py` 控制面子目錄與 `"project"` 擁有者邊界**：不變更母倉 `ys_codebase/config/core/contribute.json`；於 `filesystem/space/gitignore.py` 細化子目錄型 `yscb_rel` 保留判定，維持嚴禁第三方模組（`owner not in ("core", "project")`）觸碰控制面目錄及嚴禁任何非 `core` 擁有者發出 `!` 反向豁免或忽略根控制檔／`source/core/`，但允許 `"project"` 宿主對 `yscb_root/release` 與 `yscb_root/release/**` 發出正向忽略規則，並於 `test_gate0.py` 實機驗證 `render_managed_block()` 產出包含母倉 3 條發布產物規則。
- **[P00:DR-02] 方案 `A2` — 單模組預設 `venv_group=None` 統一映射為 `mod_<id>` 並補齊 `remove()` 共置環境物化**：修訂 `packaging/env.md` §1 與 §2.1，令 `env_resolve_manifest_specs`（`packaging/env/spec.py`）與 `_resolve_tier1_venv_pythons`（`surface/sdk/client.py`）於 `manifest.venv_group is None` 時無條件採用單射群組名 `f"mod_{manifest.id.value}"`（使 `id="ast"` 轉 `"mod_ast"`、`id="mod_ast"` 轉 `"mod_mod_ast"`，與禁止 `mod_` 開頭之顯式共享群組完全正交）；同時於 `OfflinePackageEngine.remove` 交易保護區內對剩餘 Tier 1 模組呼叫 `_ensure_tier1_envs(offline=True)` 確保存活兄弟環境 100% 就緒。
- **[P00:DR-03] 方案 `3A` — `_RxAnalyzer` 未錨定 `re.search` 隱式前綴靜態攔截與單段 Glob 線性化**：保持 `has_regex_redos_risk(pattern: str, *, unanchored_search: bool = False) -> bool` 預設行為向下相容，當 `unanchored_search=True`（供 `matrix.py` 與 `validator.py` 所有 `re.search` 呼叫點使用）時，對未以非多行 `^` 或 `\A` 起始之分支將初始 `active_tail_var` 設為全字元集 `_RX_ALL_SYMS`，純靜態攔截無錨點無界量詞引發之 $O(N^2)$ 滑動回溯；同時將 `primitives.py` 單段 Glob 匹配改寫為雙指標／一維狀態線性匹配器，根除多星號指數回溯。
- **[P00:DR-04] 詞法 UNC 同源守門、SQLite UNC 四斜線 URI、跨行程管道緩衝排空與執行期鎖／閘門收斂**：於組態與擴充點 JSON 驗證／解碼 `HostPath` 前強制零 I/O 同源 UNC 詞法檢查；`ModuleDatabase` 唯讀 URI 對 UNC 轉四斜線 `file:////`；修正 Windows `PollingDirectoryWatcher` 純大小寫更名、`SpaceScanner` 修補路徑正名與 `SnapshotVault` 嚴格刪檔回滾；將 `_run_tier0_bounded` 納入 `Tier0HostExitCoordinator` 與 TLS 作用域、`_resolve_tier0_disk_output_type` 移至 `_reload_lock` 鎖外、`_handle_init` 鎖內重驗審批閘門、管道關閉執行 `os.dup2(devnull, fd)` 排空緩衝，並修復 `test_runtime_daemon.py` 與 `test_metadata_packaging.py` 假綠測試。

---

## 3. 開放議題與確認紀錄

- 全部架構與規格邊界議題（`A1 = 方案 1A`、`A2 = mod_<id>`、`A3 = 方案 3A`）均已與開發者確認定案，零未決開放議題。
