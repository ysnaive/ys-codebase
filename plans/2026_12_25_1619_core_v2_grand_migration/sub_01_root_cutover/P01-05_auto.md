# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_01_root_cutover  
> 建立日期：2026-12-25  
> 所屬主計畫：2026_12_25_1619_core_v2_grand_migration  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | 根目錄 2.0 目錄與入口扶正 | 停止殘留 Daemon 後，將 `core_v2/{yscb,yscb.py,yscb.config.json,_meta}` 上移至倉庫根目錄，徹底清空 1.x `ys_codebase/`、1.x `docs/`、1.x `.agents/` 與 `core_v2/`；`yscb.config.json` 維持 `"yscb_root": "./yscb"` | P0 | [P00:DR-01], [P00:DR-02], [P00:DR-03] |
| **FR-02** | 過渡 `_meta/` 與 2.0 組態路徑歸零 | 更新 `_meta/{verify_repo_meta.py,bootstrap_cabin.py}` 及 `yscb/config/agents-workflow/snippets/{project_role.md,testing_guide.md}` 去除 `core_v2/` 前綴，使根目錄 `python3 -O -B -W error::ResourceWarning _meta/verify_repo_meta.py` 全綠 | P0 | [P00:DR-02] |
| **FR-03** | 2.0 `AGENTS.md` 工程規範、Devcontainer Snippet 與 `release-modules` 技能 | 將原根目錄 `AGENTS.md §4`（單次寫檔 ≤ 150 行、`Honest-but-Buggy`）與改寫版 2.0 `devcontainer` 指引移入 `yscb/config/agents-workflow/snippets/` 並注入對應插槽；退役 `§5`；於 `yscb/config/agents-workflow/skills/release-modules/SKILL.md` 建立 2.0 專案發布技能並完成 `aw compile && aw release --force`（0 Error / 0 Warning） | P0 | [P00:DR-06] |
| **FR-04** | `.gitignore` 2.0 同步與發布產物排除 | 執行 `python3 yscb.py gitignore sync` 重建根目錄 `.gitignore`，補齊 `yscb/release/**/*.zip` 與 `yscb/release/yscb.py{,.sha256}` 防誤提交規則，確保 `git status` 無任何受忽略運行時目錄外洩 | P0 | [P00:DR-04] |
| **FR-05** | `CHANGELOG.md`、`README.md` 與 `plans/roadmap/` 盤整 | `CHANGELOG.md` 以 2.0 全新開篇並於底部保留 1.x 封版概觀；`README.md` 頂部加 2.0 遷移過渡橫幅；完整保留 `plans/archived/`；清理 `plans/roadmap/TODO.md`（保留 `01/19/20/32`）與 `plans/roadmap/*.md`（移除 2 份已落地藍圖並新增 `agents_workflow_session_audit.md`） | P1 | [P00:DR-05], [P00:DR-07], [P00:DR-08] |
| **FR-06** | 傘計畫原地接軌 2.0 `plan.md` | 於根目錄 2.0 工具鏈驗證全綠後，於 `plans/2026_12_25_1619_core_v2_grand_migration/` 建立 2.0 `plan.md` 主帳本（記錄 `sub_01` 完成並排入 `sub_02`、`sub_03` 待辦 `aw.sub-plan` 步階），使 `python3 yscb.py aw plan status` 與 `aw plan check` 正常辨識 | P0 | [P00:DR-05] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 搬移目錄前仍有 1.x 或 2.0 Daemon 運行 | 切換前先以 `core_v2/yscb.py stop`（及必要時 `yscb.py server stop`）停止背景行程，避免刪除 `core_v2/` 後殘留孤兒 Daemon 與 WAL 鎖 |
| **EC-02** | 1.x `.agents/` 與 2.0 `.agents/` 殘留混雜 | 執行根目錄 `aw release --force` 前強制先刪除舊 `.agents/` 與舊 `AGENTS.md`（再以 2.0 `aw release --force` 重建乾淨受託管區塊），確保零 1.x 技能殘留 |
| **EC-03** | 1.x `docs/` 清空後 `kdb` / `aw` 檢查異常 | 驗證 `kdb`（掛載 `project/module_source`）與 `aw compile` / `aw plan status` 於 `docs/` 暫缺狀態皆不報錯 |
| **EC-04** | `.vscode/settings.json` 本機未提交改動與 `legacy/1.x` / `main` 保護 | 嚴禁修改或暫存 `.vscode/settings.json`，不切換或改動 `main` / `legacy/1.x`，不執行 `git push` |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 靜態與元數據守門 | 根目錄 `dev check --all --strict` 6/6 PASS（0 FAIL / 0 WARN）、`_meta/verify_repo_meta.py` PASS、`aw compile` 0 Error / 0 Warning |
| **NFR-02** | 沙盒與自舉完整性 | `python3 _meta/bootstrap_cabin.py` 與六大核心模組靶向/全量 `dev test <mod> --all-scopes -j 2` 零回歸（排除已知 Linux `virtiofs` symlink 權限限制） |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** Linux 容器 `/workspace` 為 Windows 宿主 `virtiofs`，`dev test` 統一加 `-j 2` 避開併發 stat/WAL 競態；`os.symlink` 測試受限屬已知環境邊界。
- **`[!NOTE]`** `core_v2/yscb/source/core/tests/{_paths.py,_boot.py}` 以相對深度向上尋找 `yscb.py`（`yscb/source/core` 上溯 3 層即倉庫根目錄，與切換前深度一致）。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
[1.x Root + core_v2/ Cabin]
   │ 1. Stop daemons (core_v2/yscb.py stop; 1.x server stop if running)
   │ 2. Remove 1.x ys_codebase/, docs/, .agents/, yscb.py, yscb.config.json, AGENTS.md
   │ 3. Move core_v2/{yscb, yscb.py, yscb.config.json, _meta} -> Repo Root & remove core_v2/
   ▼
[2.0 Root Workspace (./yscb/ + yscb.py + _meta/)]
   │ 4. Update _meta/* & yscb/config/agents-workflow/{contribute.json,snippets/*,skills/release-modules/*}
   │ 5. Sync .gitignore (yscb.py gitignore sync + release zip guard) & aw compile + aw release --force
   │ 6. Rewrite CHANGELOG.md, add README.md banner, prune plans/roadmap/*
   ▼
[Root Self-Hosting Verified -> Convert umbrella to 2.0 plan.md]
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `ys_codebase/**`, `docs/**`, `.agents/**`, `core_v2/**` | Delete / Move | 退役 1.x 目錄；`core_v2/{yscb,yscb.py,yscb.config.json,_meta}` 上移至根目錄 |
| `_meta/verify_repo_meta.py`, `_meta/bootstrap_cabin.py` | Modify | 去除 `core_v2/` 註解與路徑引用（`META_ROOT.parent` 已自然指向根目錄） |
| `yscb/config/agents-workflow/contribute.json` | Modify | 註冊 `engineering_standards.md`、`devcontainer_guardrails.md` 與 `release-modules` 技能 |
| `yscb/config/agents-workflow/snippets/{project_role,testing_guide,engineering_standards,devcontainer_guardrails}.md` | Modify / New | 去除 `core_v2/` 前綴並遷入 §4 工程規範與 2.0 devcontainer 指南 |
| `yscb/config/agents-workflow/skills/release-modules/SKILL.md` | New | 改寫自 1.x `bump-revision` 之 2.0 專案批次發布技能 |
| `yscb/config/core/contribute.json` / `.gitignore` | Modify | 經 `gitignore sync` 生成 2.0 託管區並確保 `/yscb/release/**/*.zip` 等不入版控 |
| `AGENTS.md`, `.agents/**` | Regenerate | 由根目錄 2.0 `aw release --force` 全新物化生成 |
| `CHANGELOG.md`, `README.md` | Modify | 2.0 全新開篇日誌（含 1.x 概觀）與 `README.md` 頂部 2.0 遷移橫幅 |
| `plans/roadmap/TODO.md`, `plans/roadmap/*.md` | Modify / Delete / New | 盤整 TODO 與藍圖，新增 `agents_workflow_session_audit.md` |
| `plans/2026_12_25_1619_core_v2_grand_migration/plan.md` | New | 原地接軌為 2.0 `plan.md` 主帳本 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** 保持 6 大核心模組業務源碼零改動，所有專案特化規則與發布流程一律透過第一層 `yscb/config/agents-workflow/` 宣告注入，徹底落實 2.0 零手工改物化產物原則。
- **[P02:DR-02]** `yscb/release/**/*.zip` 等母倉專屬忽略規則優先檢查 2.0 `core` `gitignore` 擴充點（若支援則宣告於 `yscb/config/core/contribute.json`，否則置於 `.gitignore` 非託管區塊），確保多次 `gitignore sync` 冪等不流失。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# 本子計畫屬倉庫拓撲與 2.0 第一層組態遷移，零變更六大核心模組 Public Python API。
# 關鍵 CLI 與元檢核外部契約：
# - python3 yscb.py status
# - python3 yscb.py gitignore sync
# - python3 -O -B yscb.py dev check --all --strict
# - python3 -O -B -W error::ResourceWarning _meta/verify_repo_meta.py
# - python3 -O -B yscb.py aw compile && python3 -O -B yscb.py aw release --force
# - python3 -O -B yscb.py aw plan status
```

- **錯誤與例外契約 (Error & Exception Contracts)**：任何 `dev check --strict`、`verify_repo_meta.py` 或 `aw compile` 非 0 退出即阻斷切轉，必須修畢再續行。
- **階段決策紀錄**：`[P03:DR-01]` 維持 `yscb.config.json` 之 `"yscb_root": "./yscb"` 與 `"default_provider": "./yscb/release"`，所有模組維持 `2.0.0.build` 狀態不提前觸發 `dev release`。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-06 100% 映射 `[P00:DR-01]`~`[P00:DR-08]`
- [x] **邊界防護**：EC-01 ~ EC-04 已涵蓋停 Daemon、清舊 `.agents/`、`docs/` 暫缺驗證與 `.vscode/settings.json` 隔離
- [x] **依賴純淨**：零跨軌觸碰 `main` / `legacy/1.x`，零新增業務依賴
- **靈魂拷問與防護解法**：切換過程中若舊 1.x `yscb.py` 已被刪除，原本的 1.x `plan verify` 將無法再跑——因此 `sub_01` 之 1.x `P06_test_plan.md` 落盤與帳本接軌須緊密銜接，切換完成後即由 2.0 `aw plan status` / `aw plan check` 承接驗證。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **系統知識庫** | `docs/**` | Delete | 清空 1.x 過時文檔（完整封存於 `legacy/1.x`），由 `sub_02` 重建 2.0 `docs/` |
| **入口說明** | `README.md` | Modify | 頂部新增簡短 2.0 遷移過渡橫幅（完整重寫歸屬 `sub_03`） |
| **發布日誌** | `CHANGELOG.md` | Modify | 2.0 全新開篇 + 底部封版 1.x 概觀 |
| **專案準則** | `AGENTS.md` | Regenerate | 由 2.0 `aw release --force` 自動物化（含遷移之 §4 與 devcontainer snippet） |

- **決策定稿**：**[P04:DR-01]** 採用「停 Daemon → 目錄原子搬移 → 更新組態/技能/腳本 → `gitignore sync` + `aw release` → 清理文檔/Roadmap → 全套驗證 → 帳本原地接軌」七步閉環。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：執行前置檢查（確認 2.0 `core` `gitignore` 擴充點與 `aw` `contribute.json` 專案技能語法）並停止所有 1.x / 2.0 背景 Daemon
- [x] **TASK-02**：執行倉庫根目錄 2.0 原子切換（清空 1.x `ys_codebase/`、`docs/`、`.agents/`、`yscb.py`、`yscb.config.json`、`AGENTS.md`；上移 `core_v2/{yscb,yscb.py,yscb.config.json,_meta}` 至根目錄並刪除 `core_v2/`）
- [x] **TASK-03**：更新 `_meta/{verify_repo_meta.py,bootstrap_cabin.py}`、重寫 `yscb/config/agents-workflow/{contribute.json,snippets/*,skills/release-modules/SKILL.md}` 與 `.gitignore` 發布規則，執行 `yscb.py gitignore sync`、`aw compile` 與 `aw release --force`
- [x] **TASK-04**：重寫 `CHANGELOG.md`（2.0 全新開篇 + 1.x 概觀）、`README.md` 頂部加 2.0 遷移橫幅、盤整 `plans/roadmap/TODO.md` 與 `plans/roadmap/*.md`（移除 2 份已落地藍圖並新增 `agents_workflow_session_audit.md`）
- [x] **TASK-05**：於根目錄執行全套驗證（`dev check --all --strict`、`_meta/verify_repo_meta.py`、`aw compile`、6 大模組 `dev test --all-scopes -j 2`、`kdb`/`ast`/`yscb status` 實機驗證）
- [x] **TASK-06**：於 `plans/2026_12_25_1619_core_v2_grand_migration/` 原地建立 2.0 `plan.md` 主帳本並驗證 `python3 yscb.py aw plan status` / `aw plan check`

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Minor | 偵測到 `ys_codebase/.config.local/gdrive-support/{credentials.json,token.json}` 為使用者本機 OAuth 憑證；另 `/workspace/ys-codebase/ys_codebase/.cache` 為容器 `tmpfs` 掛載點無法於容器內 `rmdir` | 刪除 `ys_codebase/` 前先將憑證無損備份至 gitignored `yscb/config.local/gdrive-support/`；空目錄 `ys_codebase/` 已加入 `.gitignore` 並於 `P06` 提醒容器重建時可改掛至 `yscb/.cache` |
| TASK-03 | Minor | 原 `core_v2/yscb/.venv/ast_*` 含指向已刪 `ys_codebase/.venv/` 之離線 `.pth` 檔，導致 `aw compile` 缺 `tree_sitter` | 清空舊 `yscb/.venv/` 並執行 `dev build ast && install ast@build --force` 於根目錄重建純淨 2.0 `.venv`，10/10 Tree-sitter 語法全數就緒 |
