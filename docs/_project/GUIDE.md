---
doc_type: "coding.guide"
status: "active"
source_paths:
  - "scripts/bootstrap_cabin.py"
  - "yscb.config.json"
  - "yscb/config/core/config.project.json"
  - "yscb/config/agents-workflow/contribute.json"
related_docs:
  - "../README.md"
  - "./OVERVIEW.md"
  - "./ARCHITECTURE.md"
  - "./CLI_SPECIFICATION.md"
last_updated: "2026-12-31"
---

# YS-Codebase 2.0 母倉研發與維運操作指南 (`GUIDE`)

本手冊面向 **YS-Codebase 2.0 母倉開發者與 AI Agent 操作者**，統整 Day-0 冷自舉、Track A 本機開發熱部署、多宿主工作流編譯發布、知識庫靜態治理與常見故障排錯之標準操作流程（各模組進階細節見對應模組 `README.md` 與 `spec.md`）。

---

## 1. Day-0 母倉冷自舉 (Bootstrap)

全新 Clone 本倉庫且 `yscb/.modules/` 尚未初始化時，透過 `scripts/bootstrap_cabin.py` 執行兩階段冷自舉：Phase 1 隔離自舉 `core` + `dev` 並編譯完整契約包，Phase 2 依拓撲順序預先為 `yscb.config.json` 中其餘 `yscb/source/` 模組編譯對應正式包（`dev build <mod> --release`）或開發包（`dev build <mod>`）並透過 `yscb restore` 完整物化（確保所有模組皆具完整契約且嚴格通過 SHA-256 校驗）：

```bash
# 1. 冷種子 core + dev（已存在有效安裝時自動略過並回傳 0）
python scripts/bootstrap_cabin.py

# 2. 驗證工作區、模組、URI 掛載與邏輯空間健康狀態
python yscb.py doctor
python yscb.py status
python yscb.py uri check
python yscb.py fs status
```

> [!NOTE]
> `yscb/.modules/`、`yscb/.venv/`、`yscb/.cache/`、`yscb/.build/` 與 `yscb/storage.local/` 均屬非版控運行態目錄，嚴禁手動直接修改；所有模組異動一律於 `yscb/source/<mod>/`（`module.source://`）進行。本節 `scripts/bootstrap_cabin.py` 僅供母倉冷自舉；下游專案改採 `python yscb.py init`（預設 Provider `https://dl.ysnaive.com/yscb`，自更新通道 `https://dl.ysnaive.com/yscb/yscb.py`）。

---

## 2. 日常模組開發與 `@build` 熱部署閉環 (Track A)

修改任一 `yscb/source/<mod>/` 原始碼後，依下列順序完成靜態檢查、隔離沙盒測試、本地打包與熱部署：

```bash
# 1. 靜態紅線與契約檢查（嚴格模式須 0 fails / 0 warns）
python yscb.py dev check <mod> --strict --cold

# 2. 執行模組兩層隔離測試沙盒（預設 Logical + Contract；於 virtiofs 建議加 -j 2；日常禁 --all-scopes，僅大幅跨模組核心變動時靶向定點使用）
python yscb.py dev test <mod> -j 2 --cold

# 3. 確定性打包至 module.build:// 並熱部署至本機運行態
python yscb.py dev build <mod> --cold
python yscb.py install <mod>@build --force --cold
```

- **順序守門**：修改 `agents-workflow`、`agents-workflow-coding`、`knowledge-db` 或 `dev` 所貢獻之技能／模板／組態契約後，**必須先完成 `dev build` + `install <mod>@build --force`**，再執行 `aw compile` / `aw release`，否則編譯器讀到的仍是舊版 `module://` 產物。
- **`gated_allow_rules` 直通**：本機 `install <mod>@build` 命中 `dev` 貢獻之白名單規則 `dev.install_local_build`，自動降級為 `[CONDITIONAL]` 直通，無需額外 `--approve` 權杖。
- **正式發布（Track B `[GATED]`）**：變更集與正式升版流程採 `dev change add` → `dev release-check` → `dev bump [--dry-run]`（其中 `dev bump --dry-run` 命中 `dev.bump_dry_run` 白名單免審批，正式升版須開發者顯式授權；純重現當前版本發布包而不異動 `manifest.json` / `index.json` 則走 `[CONDITIONAL]` 指令 `dev build <mod> --release`）。

---

## 3. 多宿主 AI 工作流與專案客製擴充發布

本倉透過 `yscb/config/agents-workflow/contribute.json` 統一管理專案層插槽片段（`snippets/`）與母倉專屬技能（`skills/`，含單一樞紐被動攔截手冊 `dev-mod-guardrails` ＋ 7 份單層模組 `references/`、發版技能 `release-modules` 與基準評測技能 `eval-ab-benchmark`）：

```bash
# 檢視或切換宿主投影目標（antigravity / claude / opencode / codex）
python yscb.py aw target list
python yscb.py aw target set antigravity

# 兩階段巨集編譯驗證（須 0 errors / 0 warnings）
python yscb.py aw compile --cold

# 物化宿主入口檔（AGENTS.md 等）、二層技能目錄與 published/{standards,templates}
python yscb.py aw release --force --cold
```

> [!CAUTION]
> 切勿直接手改物化後之 `AGENTS.md` 受託管區塊、`.agents/skills/` 或 `yscb/storage.local/agents-workflow/published/`；所有修改必須落於 `yscb/config/agents-workflow/` 或對應 `yscb/source/<mod>/`，再透過 `aw compile` + `aw release` 同步。

---

## 4. 系統知識庫 (`docs/`) 與 7 類文檔治理流程

維護 `kdb.docs://` 系統知識庫時遵循「撰寫對齊 7 類 `coding.*` → 靜態檢核零錯誤零警告」雙步驟：

```bash
# 1. 盤點託管與未託管文檔清單
python yscb.py kdb docs list --scope=managed --full --cold

# 2. 執行 D1-D4（Frontmatter / source_paths / 相對連結與錨點 / AST 符號）與下游 checkers 嚴格檢核
python yscb.py kdb docs check --strict --cold

# 3. 查詢或補錄專案領域詞典
python yscb.py kdb means <term...>
```

- **正式模組必備 `coding.spec`**：凡 `docs/<Category>/README.md` 宣告 `doc_type: "coding.overview"` 且具非空 `source_paths`，必須於同子樹或 `related_docs` 具備至少一份 `coding.spec` 文檔，否則 `check_coding_docs` 於 `--strict` 觸發 `coding.missing_spec` 錯誤。
- **文檔視角隔離**：母倉內部架構、設計與 `DESIGN_NOTES.md`（`DN-XX`）歸屬 `docs/`；下游安裝者入門手冊維護於根 `README.md` 與各模組 `yscb/source/<mod>/README.md`、`assets/*_guide.md`，嚴禁洩漏內部設計編號或過程工單編號。

---

## 5. 常見排錯與維運速查

| 症狀或情境 | 標準處置指令 | 注意事項 |
| :--- | :--- | :--- |
| Warm Daemon 回應陳舊或模組熱部署後狀態不一致 | `python yscb.py daemon reload` 或暫附 `--cold` | `reload` 經由 `QUIESCE` 排空屏障安全重建常駐會話 |
| AST 或知識庫 SQLite 索引疑似異常需重建 | `python yscb.py ast clean --cold` / `python yscb.py kdb clean --cold` | 兩者皆為 `[CONDITIONAL]` + `COLD_ONLY`，僅清本機 `storage.local://` 索引並於下次查詢自動重建 |
| `dev check` 報 `STALE_CONTRACT_ARTIFACT` | 移除 `yscb/source/<mod>/` 內手殘生成之自動契約檔 | `tasks.index.json`、`config.schema.json`、`contributes/_schema.json` 僅於 `dev build` 期動態產出 |
| 模組安裝或組態異動需回退至先前快照 | 人類開發者於互動終端執行 `python yscb.py rollback` | `[CRITICAL]` 紅線，引擎於非 TTY 與 AI Agent 模式硬性阻斷 |
