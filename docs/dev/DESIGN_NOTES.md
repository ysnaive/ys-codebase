---
doc_type: "coding.adr"
status: "active"
source_paths:
  - "yscb/source/dev/sdk.py"
  - "yscb/source/dev/contributes/core.json"
  - "yscb/source/dev/dev/builder.py"
  - "yscb/source/dev/dev/checker.py"
  - "yscb/source/dev/dev/tester.py"
  - "yscb/source/dev/dev/sandbox_provisioner.py"
  - "yscb/source/dev/dev/releaser.py"
  - "yscb/source/dev/dev/testing/sandbox.py"
  - "yscb/source/dev/dev/testing/worker.py"
  - "yscb/source/dev/dev/testing/fixtures.py"
  - "yscb/config/dev/config.project.json"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./toolchain.md"
  - "./reference.md"
  - "../core/README.md"
last_updated: "2026-12-26"
---

# `dev 2.0` 設計備忘與防坑邊界 (`DESIGN_NOTES`)

本文件僅收錄 `dev 2.0` 工具鏈中反直覺的工程取捨、跨平台限制與不可打破之不變量；下游行為契約見 [下游規格書](./spec.md)，內部流程見 [工具鏈內部設計](./toolchain.md)。

---

## DN-01：確定性 Zip 封裝必須強制 `ZipInfo.create_system = 3`

> [!CAUTION]
> 切勿將 `dev/builder.py` 的 `ZipInfo` 建構簡化為 `zf.writestr(arcname, data)` 或移除 `zinfo.create_system = 3`。Python 標準庫 `zipfile` 預設會依執行作業系統寫入不同的 `create_system` 旗標（Windows 為 `0`、POSIX 為 `3`），導致相同源碼在 Windows 與 Linux 打包出不同位元組與不同 SHA-256 雜湊，直接破壞跨平台確定性建置與 `index.json` 完整性校驗。

- **強制不變量**（見 `yscb/source/dev/dev/builder.py`）：
  1. 條目檔名必依 `sorted(archive_files.keys())` 遞增寫入。
  2. 時間戳固定為 `_DETERMINISTIC_ZIP_DATE = (2020, 1, 1, 0, 0, 0)`，壓縮方式固定 `ZIP_DEFLATED`。
  3. 強制覆寫 `zinfo.create_system = 3` 與 `zinfo.external_attr = 0o644 << 16`。
  4. 編譯後三契約透過 `_thaw_json` 解除 `MappingProxyType` 並以 `sort_keys=True`、固定 LF 換行序列化為 UTF-8。

---

## DN-02：`dev/testing/` 宿主橋接層與 `dev/tester.py` 的宣告式豁免覆寫風險

> [!CAUTION]
> 切勿在 `dev/checker.py` 或 `dev/ast_rules.py` 中硬編碼豁免 `dev` 模組；同時，任何專案於 `config://dev` 自訂 `check.rule_overrides["dev"]` 時，**必須完整保留**預設之 6 條規則對應，否則 `dev check dev` 將立即失敗。

- **原因**：`dev/testing/*.py` 專責於隔離測試子行程內建立宿主沙盒、注入 `sys.path`、呼叫受控子行程與攔截環境變數；`dev/tester.py` 則須以 `ThreadPoolExecutor` 並發派發多個 Worker 子行程。為貫徹「引擎零模組特判」原則，這些宿主邊界行為統一宣告於 `sdk.py` 的 `_default_check_rule_overrides()`（並同步反映於母倉 `yscb/config/dev/config.project.json`）：
  - `FORBIDDEN_HOST_PATHLIB`：`dev/testing/{requirements,sandbox,fixtures,contract,worker}.py`
  - `FORBIDDEN_OS_ENVIRON` / `FORBIDDEN_SUBPROCESS`：`dev/testing/sandbox.py`
  - `FORBIDDEN_DYNAMIC_REFLECTION`：`dev/testing/fixtures.py`
  - `FORBIDDEN_SYS_PATH_MUTATION`：`dev/testing/worker.py`
  - `FORBIDDEN_UNMANAGED_THREAD`：`dev/tester.py`、`dev/testing/requirements.py`
- **覆寫陷阱**：Core 組態覆寫會以專案檔之 `check.rule_overrides["dev"]` 取代預設映射；若漏列 `FORBIDDEN_UNMANAGED_THREAD`，將導致 `dev check dev` 誤報。

---

## DN-03：零墓碑 `STALE_CONTRACT_ARTIFACT` 守門與乾淨源碼樹不變量

> [!CAUTION]
> 嚴禁將編譯產物 `tasks.index.json`、`config.schema.json` 或 `contributes/_schema.json` 寫入或提交至 `module.source://<mod>/`。即使曾由舊流程或手動除錯產出，也不可留存空檔或墓碑檔。

- **原因**：三份靜態契約在 2.0 架構中一律於 `dev build` / `dev release` 期間呼叫 `core.compile_contracts` 在記憶體即時編譯並寫入 Zip 封包；源碼目錄若殘留同名檔案，極易與最新 Python 定義漂移並誤導開發者或靜態掃描工具。
- **雙重防線**：
  1. `dev/checker.py` 將 `_STALE_CONTRACT_PATHS` 列為 `STALE_CONTRACT_ARTIFACT`（預設 `FAIL`），直接在源碼掃描期阻斷。
  2. `dev/builder.py` 打包源碼走訪時亦顯式跳過 `_GENERATED_CONTRACT_PATHS`，確保封包內永遠只納入剛編譯之新鮮契約。

---

## DN-04：測試 Worker 強制 `-W error::ResourceWarning`、`gc.collect()` 與 `sys.unraisablehook`

> [!CAUTION]
> 嚴禁拔除 Worker 啟動參數中的 `-W error::ResourceWarning`、移除 `worker.py` 內的 `warnings.simplefilter("error", ResourceWarning)`，或省略測試結束後的 `gc.collect()` 與 `sys.unraisablehook` 攔截。

- **原因**：在 Windows 宿主與長駐 Daemon 運行模式下，任何未關閉的檔案控制代碼、SQLite 連線、子行程管道或未釋放 `YscbClient` 皆會導致檔案鎖定無法刪除或背景資源累積耗盡。單靠 `-W` 往往無法捕捉 `__del__` 期間發生的資源警告，因此 `dev/testing/worker.py` 與 `LogicalTestFixture.tearDown()` 形成三層閉環：
  1. `dev/tester.py` 以 `-X utf8 -B -W error::ResourceWarning` 啟動所有 Discovery 與 Unit Worker。
  2. `_UnitTestResult` 於每個測試個案前後掛載 `sys.unraisablehook` 並在 `stopTest()` 執行 `gc.collect()`；若測試本體 `PASSED` 但回收期捕獲未處理異常／資源警告，強制改判 `error`。
  3. `AutoContractTestCase.test_client_local_load_and_close_clean` 亦顯式記錄 `ResourceWarning`，確保 `YscbClient.local` 生命週期零洩漏。

---

## DN-05：Linux 容器 `virtiofs` 並發測試 `-j 2` 與 Symlink 驗證限制

> [!CAUTION]
> 於 Windows 宿主透過 `virtiofs` 掛載 `/workspace` 的 Linux Dev Container 中執行全量 `dev test` 時，應優先附加 `-j 2`（而非依賴預設自動並發數 `min(cpu_count, 8)`），以避免高並發沙盒複製與 SQLite WAL 造成檔案系統 `stat` 競態或逾時；此外，需真實驗證 `TestRequirement.SYMLINK` 行為時，應在 Windows NTFS（已啟用 Developer Mode）或容器本地 `tmpfs` 環境執行。

- **原因**：`dev/tester.py` 的 `_compute_effective_jobs()` 在 `default_jobs = 0` 時會自動擴展至最多 8 個平行 Worker，每個 `WorkspaceTestFixture` 單元皆會複製模板沙盒並啟動獨立 Python 子行程；在跨宿主虛擬化檔案系統 `virtiofs` 上，高扇出目錄走訪與並行 WAL 寫入延遲會顯著放大。同時 `TestRequirementGate` 會於 `temp_root` 實測 `os.symlink()`，無權限環境下自動轉為 `SKIP`（若併用 `--perf` 則因 0-skip 門禁而失敗）。

---

## DN-06：影子 Tier 1 Venv 邊界與 `safe_rmtree_sandbox` 防誤刪宿主環境

> [!CAUTION]
> 清理測試沙盒（`cache://dev/sandboxes/`）時**絕對不可**直接呼叫一般 `shutil.rmtree` 穿透符號連結或 Windows NTFS Junction；一律透過 `dev/sandbox_provisioner.py` 的 `delete_sandbox_tree()` 委派 `dev/testing/sandbox.py` 之 `safe_rmtree_sandbox()`。

- **原因**：為免於每次測試重跑 `pip install`，`materialize_shadow_venvs()` 會在沙盒 `.venv/` 建立輕量影子環境（POSIX 使用直譯器符號連結、Windows 複製執行檔與 DLL，並以 `_yscb_host_venv.pth` 指向宿主 `site-packages`）。`safe_rmtree_sandbox()` 採後序迭代與 `os.lstat` / `FILE_ATTRIBUTE_REPARSE_POINT` 檢查，遇符號連結或 Junction 僅解除連結本身而不遞迴進入目標，同時自動解除唯讀位以清理受保護的沙盒 `manifest.json`。

---

## DN-07：發布交易提交點與 `yanked` 版本在二維留存視窗中的互動

> [!CAUTION]
> 不可將 `.changes/` 清理或 `DEV_MODULE_RELEASED_EVENT` 發射移入預提交回滾區段，也不可在套用 `ReleaseRetentionConfig` 滑動視窗前先過濾掉 `yanked: true` 版本。

- **提交點不變量**（見 `dev/releaser.py` `_release_single_module`）：`manifest.json` 穿隧升版、`<ver>.zip` 打包寫入與 `index.json` 穿隧更新三者皆完成後即進入不可逆提交點（`committed = True`）。提交前任一步驟失敗，於 `finally` 刪除半成品 `.zip` 並還原 `manifest.json` 原文，同時完整保留 `.changes/*.json`；提交後才清理 `.changes/`、移除超窗舊 `.zip` 並發射事件，絕不回滾已落帳之正式發布。
- **`yanked` 與淘汰視窗互動**（見 `_update_release_index_tunneled`）：`versions` 陣列僅收錄 `status == "active"` 且 `yanked == false` 之升冪版本；但計算 `max_triplets` × `max_revisions_per_triplet` 淘汰視窗時必須先納入所有 `status == "active"`（含 `yanked: true`）版本，確保已撤回版本的實體 `.zip` 仍能正常超窗轉為 `pruned` 並回收磁碟空間，裁剪後再由 `versions` 剔除 `yanked: true`。

---

## DN-08：工作區級啟動器靜態守門必須掛於 `dev check --all` 且禁止硬編碼模組名

> [!CAUTION]
> 切勿在 `dev/checker.py` 中以 `if mod_id == "core":` 綁定 `yscb.py` 或 `scripts/bootstrap_cabin.py` 的靜態稽核，也不可使用裸 `pathlib.Path` 讀取工作區根目錄。

- **原因**：根啟動器 `yscb.py` 位於宿主工作區 `yscb.host://yscb.py`（並非任何單一 `module.source://<mod>/` 內部檔案）。`check_workspace_launcher()` 透過 `ScopedVfs` 探測 `yscb.host://yscb.py` 與 `project://scripts/bootstrap_cabin.py`，僅於檔案存在時在 `dev check --all` 產出獨立的 `workspace-launcher` 報告（使用 `LAUNCHER_STATIC_VIOLATION` 與 `PY311_FSTRING_BACKSLASH`），同時維持 DN-02 零模組特判原則，並允許下游工作區透過 `config://dev` 宣告式調整嚴重度或豁免。

---

## DN-09：`gated_allow_rules` Fail-Closed 正則邊界與稽核磁碟快取引擎指紋

> [!CAUTION]
> 修改 `contributes/core.json` 中之 `dev.install_local_build` 或 `dev.release_dry_run` 正則時，嚴禁以寬鬆萬用匹配（如 `.*`）放行任意旗標，否則可能意外繞過 `--provider`、`--ignore-sha256`、遠端安裝或正式 `dev release` 之 `[GATED]` 授權守門；同樣，變更靜態規則邏輯若未納入 `_PY_AUDIT_ENGINE_URIS` 指紋，可能導致 `cache://dev/py_audit_cache.json` 重播過時快取結果。

- **Fail-Closed 正則邊界**：
  - `dev.install_local_build`：`^install(?: [a-z0-9_-]+@build)+(?: --force)?(?: --offline)?$`（僅允許純 `@build` 規格與選配 `--force` / `--offline`）。
  - `dev.release_dry_run`：`^dev release(?: [a-z0-9_-]+)?(?: --all)?(?: --all-scopes)? --dry-run(?: --sync-launcher)?(?: --with-tests)?$`（必含 `--dry-run` 且嚴格限制旗標集合與順序）。
- **引擎指紋不變量**：`_compute_py_audit_engine_fp()` 針對 `KNOWN_RULE_IDS` 數量與 `module://dev/dev/{ast_rules,checker,discovery}.py` 位元組雜湊產生 `engine_fp`；若未來將規則邏輯拆分至新檔案，必須同步加入 `_PY_AUDIT_ENGINE_URIS`。
