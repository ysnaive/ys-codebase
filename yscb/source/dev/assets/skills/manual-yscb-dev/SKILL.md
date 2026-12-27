---
name: manual-yscb-dev
description: 規範 Core 2.0 生態系模組開發全閉環，涵蓋骨架建立（dev create）、標準契約檔、Track A 本地開發熱部署（dev check / dev test / dev build / install @build --force）與 Track B [GATED] 正式發布守門。觸發情境：修改 module.source:// 下模組源碼、配置 manifest/contributes、執行模組沙盒測試、本地 @build 熱部署或查閱模組文檔視角隔離前。
---

# Core 2.0 生態系模組開發與熱部署手冊 (`manual-yscb-dev`)

本手冊定義 `module.source://`（Core 2.0 生態系模組源碼空間）之標準模組結構、雙軌道開發生命週期與文檔視角隔離規範；所有 CLI 指令單行化與 `[GATED]` 授權慣例遵循 @{skill}("manual-yscb-cli")。

```markdown
manual-yscb-dev 本地開發閉環檢核表：
- [ ] Step 1：靜態合規全檢 — @{task}("dev.check") <mod> --strict（或 --all --strict）
- [ ] Step 2：隔離沙盒測試 — @{task}("dev.test") <mod> [-k <pattern>]（預設 `Logical + Contract`，內建同步免先跑 dev build；日常禁 `--all-scopes`，僅大幅跨模組核心邏輯變動時靶向使用）
- [ ] Step 3：本地打包與 @build 熱部署 — @{task}("dev.build") <mod> && @{task}("core.install") <mod>@build --force（裝有 `dev` 時由 `gated_allow_rules` 自動直通免 `--approve`；裝後免重跑 dev test）
- [ ] Step 4：（若異動 agents-workflow 或技能貢獻資產）於 Step 3 裝完 @build 後再跑 @{task}("agents-workflow.compile_cmd") / @{task}("agents-workflow.release_cmd")
```

---

## 1. 2.0 模組骨架與標準契約檔 (`dev create`)

執行 `@{task}("dev.create") <name> [--desc "..."]` 於 `module.source://<name>/` 建立標準 Core 2.0 模組骨架：

- **源碼必備結構**：
  - `manifest.json`：模組中繼資料與依賴宣告（受 `readonly` 鎖保護；異動非版號欄位一律走 `@{task}("dev.manifest.show")` / `@{task}("dev.manifest.set")` / `@{task}("dev.manifest.dep")` / `@{task}("dev.manifest.pip")`，**嚴禁**手改 `version`）。
  - `module_entry.py`：純 SDK 模組入口（僅依賴 `core.surface.sdk`）與選配 `sdk.py`（跨模組唯一公開介面邊界）。
  - `contributes/{core,agents-workflow,...}.json`：宣告式對外貢獻（URI Scheme、唯讀空間、技能、步階、插槽與工作流）。
  - `tests/test_<subsystem>.py`：依子系統 1:1 歸戶之隔離沙盒測試（`Logical` / `Contract` / `E2E`）。
- **編譯期自動生成之三契約檔**（僅由 `dev build` 編譯寫入 `.build.zip`／發布包，**嚴禁**手動建立或殘留於 `module.source://<mod>/`，否則觸發 `STALE_CONTRACT_ARTIFACT` 失敗）：
  - `tasks.index.json`（CLI 與任務索引）、`config.schema.json`（強型別組態 Schema）、`contributes/_schema.json`（擴充點 Schema）。

---

## 2. 雙軌道生命週期 (Dual-Track Lifecycle)

### Track A：本地開發與熱部署（Dogfooding）

1. **靜態與契約合規檢查**：執行 `@{task}("dev.check") <mod> --strict` 或 `@{task}("dev.check") --all --strict`，驗證 Manifest v2、SDK 匯入邊界、宿主隔離、Contributes Schema 與契約可編譯性。
2. **閉包隔離沙盒測試**：日常開發執行預設軌道 `@{task}("dev.test") <mod> [-k <pattern>]`（`Logical + Contract`，強制 `-W error::ResourceWarning` 零洩漏）；**日常開發禁止無差別附加 `--all-scopes`**，僅在大幅跨模組變動且牽涉該模組核心邏輯／業務契約改變時，才對該模組靶向定點補跑 `--all-scopes`。
   - **內建沙盒同步鐵律**：`dev test` 預設已自動完成預檢與 `@build` 沙盒打包同步，**嚴禁在跑 `dev test` 前手動多跑一次 `dev build`**（僅需沿用既有構建時才加 `--no-build`）。
3. **本地打包與 `@build` 熱部署**：測試全綠後單行執行 `@{task}("dev.build") <mod> && @{task}("core.install") <mod>@build --force` 完成本機工作區切換（裝有 `dev` 之工作區已由 `gated_allow_rules` 預放行純本機 `@build` 熱部署與 `dev release --dry-run`；凡混入非 `@build` 規格、`--provider` 或 `--ignore-sha256` 仍退回 `[GATED]` 守門）。
   - **裝後免重測鐵律**：`install <mod>@build --force` 僅將已驗證封包展開至 `.modules/<mod>/`，**安裝完成後嚴禁重複再跑一次 `dev test`**。
   - **工作流與技能資產編譯順序鐵律**：凡修改 `agents-workflow` 或任何貢獻 `contributes/agents-workflow.json`（技能／模板／插槽）之模組資產後，**必須先執行 `@{task}("dev.build") <mod>` + `@{task}("core.install") <mod>@build --force`**，再執行 `@{task}("agents-workflow.compile_cmd")` 或 `@{task}("agents-workflow.release_cmd")`，確保編譯投影讀取到最新資產而非舊版 `.modules/`。

### Track B：正式升版與發布（`[GATED]` 紅線守門）

- **日常準備（非破壞性）**：以 `@{task}("dev.change.add")` 登記變更集碎片、`@{task}("dev.change.list")` 預覽折疊目標版號、`@{task}("dev.release_check")` 執行發布前置檢查。
- **嚴格 `[GATED]` 紅線（Default-Deny）**：正式執行 `@{task}("dev.release")`（不含 `--dry-run`）、`@{task}("dev.change.clear")`、`@{task}("dev.index_patch")`，以及非 `@build` 之 `@{task}("core.install")`、`@{task}("core.remove")`、`@{task}("core.update")` 在 CLI 層均屬 `[GATED]` 高危指令（非 TTY 皆觸發單次 `--approve=<token>` 守門），**嚴禁於未獲開發者當輪明確授權前主動執行**。

---

## 3. 模組文檔視角隔離 (Module Documentation Perspective Isolation)

- **隨包用戶文檔（`module.source://<mod>/README.md` 與 `assets/usage_guide.md`）**：面向**下游使用者與呼叫端**，僅記載公開 CLI、SDK 契約、組態欄位與安裝用法；嚴禁混入內部計畫編號（`FR-XX`／`DR-XX`）或開發期過程流水帳。
- **系統知識庫（`docs/`）**：面向**專案維護者與架構師**@{if.begin}(has_skill="standards-docs")（詳見 @{skill}("standards-docs")）@{if.end}()，記錄跨模組拓撲、生命週期不變量與 `DESIGN_NOTES.md` 防坑取捨，不與隨包 `README.md` 互相複製貼上。
