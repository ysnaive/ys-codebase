# 需求規格書 (Requirements Specification)

> **建立日期**：2026-12-28  
> **上游討論**：[../discuss_release_infra.md](../discuss_release_infra.md)（`DR-02`、`DR-04`、`DR-05`、`DR-06`）  
> **計畫帳本**：[plan.md](./plan.md)  

> **追溯契約**：本規格書宣告之所有活躍 `FR-XX`、`EC-XX`、`NFR-XX` 編號將於 `code.p04` 與 `code.p06` 接受 `python yscb.py aw plan check` 自動化 1:1 需求追溯核驗；已廢棄條目請以刪除線 `~~FR-XX~~` 標記而非直接刪號重編。

---

## 1. 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應決策 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | 預設 Provider 與 Self-Update URL 切換至 `dl.ysnaive.com` | `yscb.py`（`DEFAULT_PROVIDER_URL`、`DEFAULT_SELF_UPDATE_URL`）與 `yscb/source/core/core/surface/cli/entrypoint.py`（`CLI_DEFAULT_PROVIDER_URL`、`CLI_DEFAULT_SELF_UPDATE_URL`）一律更新為 `https://dl.ysnaive.com/yscb` 與 `https://dl.ysnaive.com/yscb/yscb.py`；維持兩組常數物理獨立（`DN-02`），且零殘留 `raw.githubusercontent.com/ysnaive/ys-codebase/releases` 預設字串。 | P0 | DR-02 |
| **FR-02** | `dev build --release` 無副作用正式包重現建置 | 於 `BuildModuleInput` 與 `dev build` CLI 擴充 `--release` 旗標（預設 `False` 行為完全不變）；當 `--release=True` 時，呼叫 `package_module_zip_bytes(..., for_release=True)` 依當前 `manifest.json` 版號產出跨平台確定性乾淨包至 `module.release://<mod>/<ver>.zip`（經 `write_bytes_through_readonly`），支援單模組與 `--all` / `--no-check` / `--json`，回傳 `BuiltModuleRecord`（含 `archive_uri`、`sha256`、`version`、`file_count`、`contracts`），且絕不讀取 `.changes/`、不改寫 `manifest.json` / `index.json`、不發射 `DEV_MODULE_RELEASED_EVENT`。 | P0 | DR-04 |
| **FR-03** | 原 `dev release` 更名為 `dev bump`（`[GATED]`） | 移除 `dev release` 子命令與 `dev.release` Task ID，改由 `dev bump`（Task ID `dev.bump`、SDK 常數 `DEV_BUMP_REF`、`SecurityTier.GATED`）承接原升版發布交易：預檢與折疊 `.changes/` → 升版 `manifest.json` → 編譯打包並預設順手寫出 `module.release://<mod>/<ver>.zip` → 寫入 `module.release://<mod>/index.json` → 清 `.changes/` → 發射 `DEV_MODULE_RELEASED_EVENT`（保留 `--all`、`--dry-run`、`--with-tests`、`--all-scopes`、`--sync-launcher` 旗標）；同步保留 `dev release-check` 作為 `[SAFE]` 預檢入口。 | P0 | DR-04 |
| **FR-04** | `contributes/core.json` 嚴格降級放行規則更新 | 將 `yscb/source/dev/contributes/core.json` 中之 `dev.release_dry_run` 更新為 `dev.bump_dry_run`，精確正則鎖定為 `^dev bump(?: [a-z0-9_-]+)?(?: --all)?(?: --all-scopes)? --dry-run(?: --sync-launcher)?(?: --with-tests)?$`（維持 Fail-Closed 零萬用字元原則），確保 `dev bump ... --dry-run` 免 `--approve` 降級放行且任何非 `--dry-run` 呼叫維持 `[GATED]` 阻斷。 | P0 | DR-04 |
| **FR-05** | 模組測試、Skill 資產與兩層文件同步 | 更新 `core` / `dev` 單元與契約測試、`dev` 內建 Skill（`manual-yscb-dev`、`assets/usage_guide.md`）、專案層 Skill（`release-modules`、`dev-mod-guardrails`、`manual-yscb-cli` 若有引用）及模組文件（`yscb/source/dev/README.md`、`docs/dev/*`、`docs/_project/ARCHITECTURE.md`），並完成 `core@build` / `dev@build` 熱部署與 `aw compile && aw release` 同步；本子計畫明確不包含 `.github/workflows/`、`main` 合併或對外發版。 | P1 | DR-06 |

---

## 2. 邊界與異常情況 (Edge Cases & Failure Modes)

> **防禦原則**：逐條界定非法輸入、空值、併發／中斷或外部依賴失效之確定性錯誤碼與恢復行為，嚴禁以靜默回傳空值掩蓋異常。

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `dev build <mod> --release` 執行於已含 `index.json` 與歷史 `<old_ver>.zip` 之 `module.release://<mod>/` 目錄 | `--release` 模式**嚴禁**執行 `module.build://` 的目錄清空（`clean`）邏輯；僅原子寫入目標 `<ver>.zip`，完整保留既有 `index.json` 與所有歷史版本 `.zip`（對齊 DR-05 永久保留不刪舊）。 |
| **EC-02** | `dev build <mod> --release` 產出之 `.zip` 與 `dev bump <mod>` 產出之 `.zip` 位元確定性比對 | 兩者皆呼叫同一 `package_module_zip_bytes(..., for_release=True)`（釘死 `ZipInfo` 時間戳、權限與排除規則），同一源碼狀態下兩者產出之 `sha256` 必須 100% 相同；預檢失敗時不寫入亦不覆蓋既有 `<ver>.zip`。 |
| **EC-03** | 誤傳已移除之 `dev release` 指令或對 `dev bump` 傳遞未授權之非 `--dry-run` / 參數亂序呼叫 | 呼叫 `yscb dev release` 應依標準 CLI 未知子命令報錯；呼叫 `yscb dev bump <mod>`（不含 `--dry-run` 或旗標順序不符 `dev.bump_dry_run` 正則）必須由 `core` Fail-Closed 攔截為 `[GATED]` 拒絕執行。 |

---

## 3. 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 隔離與契約純淨度 | `core` 與 `dev` 維持 Tier 0 純 Python 3.11+ 標準庫零第三方依賴；`yscb/source/dev/sdk.py` 維持單一 DTO 類別身分來源（`dev/models.py` 僅重匯出）且零相對匯入；`dev check --all --strict` 0 Error / 0 Warning，`dev test core` 與 `dev test dev`（`-j 2`）全數通過且 0 `ResourceWarning`。 |
| **NFR-02** | 系統文件與技能編譯完整性 | `core@build` 與 `dev@build` 熱部署後執行 `python yscb.py aw compile`、`python yscb.py aw release` 與 `python yscb.py kdb docs check --strict` 全數 0 Error / 0 Warning，且 `yscb.config.json` 維持乾淨版本控管狀態。 |

- **既有知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)**：
  - `dev/contributes/core.json` 的 `gated_allow_rules` 正則嚴禁放寬為萬用字元，且 `format_canonical_cli_command` 輸出順序須與 `dev.bump_dry_run` 正則精確一致（見 `docs/dev/DESIGN_NOTES.md` 與 `dev-mod-guardrails`）。
  - `dev` 模組 `manual-yscb-dev` 內的 `standards-docs` 條件守衛（`@{if.begin}(has_skill="standards-docs")`）不可破壞，確保無 `knowledge-db` 時 `aw compile` 仍為 0 Error。
  - `yscb.py` 與 `core/surface/cli/entrypoint.py` 之 `DEFAULT_PROVIDER_URL` 與 `DEFAULT_SELF_UPDATE_URL` 須維持實體獨立，且雙邊預設值須同步一致（見 `docs/core/DESIGN_NOTES.md` `DN-02`）。
