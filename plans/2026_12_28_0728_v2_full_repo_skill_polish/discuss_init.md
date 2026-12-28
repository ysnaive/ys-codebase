# 目標對齊與決策討論 (Discussion & Decisions)

> **建立日期**：2026-12-28  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與問題定義 (Context & Problem Statement)

- **原始需求與核心目標**：於 2.0 正式發版前完成全倉 Agent 資產（`AGENTS.md`、全模組 `skills/`、`standards/`、`templates/` 與母倉 `config/agents-workflow/`）之英文統一重構與精準度打磨，同時補齊兩項 v2 規劃遺漏的 `agents-workflow` 編譯引擎能力（雙層語系組態與模板 fallback、`@{num}()` 類 LaTeX 自動編號巨集），以及比照 v1 標準補齊下游 v2 模組開發手冊（`manual-yscb-dev`）。
- **既有資產復用與查重 (Reuse Discovery)**：
  - `yscb/config/core/config.project.json` 已有 `locale` BCP-47 語系鏈；`core` 已內建 `parse_locale_chain_tokens` 與 `LocaleCatalog`。
  - `yscb/source/agents-workflow/` 已有 `aw_config.language`、`eval_macro_locale`、雙階段巨集編譯管線（Stage 1 `slot`/`include`/`ignore` → Stage 2 `if`/語意替換）與四宿主目標投影引擎。
  - v1 `main:ys_codebase/source/dev/assets/skills/yscb-module-dev/`（1 Hub + 4 `references/`）可作為結構完整度對照基準，以 100% Core 2.0 契約全新撰寫。
- **明確排除邊界 (Explicitly Excluded)**：
  - 系統知識庫 `docs/`（除因本次變更 `agents-workflow` 新機制而需同步的少量設計文檔更新外，維持繁體中文不翻譯）、各模組隨包 `README.md`、既有 `plans/` 與歸檔均維持現狀繁中。
  - 類 LaTeX 文內交叉引用（`\label`/`\ref`）明確不做，跨文件以原生 Markdown 連結處理。
  - 2.0 網域申請、GCS `dl.<domain>/yscb/` 建置與雙段式 CI 發布已獨立歸戶於暫停中之 `2026_12_28_0727_v2_release_infra_and_launch`，不混入本計畫。
- **影響範圍與依賴邊界**：
  - 上游引擎：`yscb/source/agents-workflow/`（`config`、雙層語系與模板 fallback、互動語言巨集、`@{num}()` 自動編號巨集與測試）。
  - 全倉 Agent 資產：`yscb/source/{agents-workflow,agents-workflow-coding,dev,ast,knowledge-db,gdrive-workspace,vscode-support,gcp-support}/assets/`（含 `manual-yscb-dev` 1 Hub + 4 `references/`）及 `yscb/config/agents-workflow/{skills,snippets}/`。
  - 雙語模板：`agents-workflow` 與 `agents-workflow-coding` 之 `assets/templates/{en,zh-TW}/*.tmpl.md`。
  - 本倉組態：`yscb/config/core/config.project.json`（`locale` 更新為 `["zh-TW", "en"]`）與 `yscb/config/agents-workflow/config.project.json`（`language` 更新為 `"auto"`）。

---

## 2. 決策紀錄與確認清單 (Decision Records)

- **DR-01（專案語系來源與 BCP-47 回退）**：`aw.language` 預設改為 `"auto"`（自動繼承 `core.locale` 語系鏈優先序，必要時才於 `aw` 單獨覆寫），完整支援標準 BCP-47 細分回退（如 `zh-TW` → `zh` → `en`）。
- **DR-02（雙層語言治理架構）**：純 Agent 閱讀文件（`AGENTS.md` 底板、全模組 `skills/` 與 `standards/`、母倉 `config/agents-workflow/{skills,snippets}/`）統一使用 `"en"`（兼顧跨歐美／中國模型之 token 節約與剛性約束精準度）；會產出給人類閱讀之落檔模板改採 `assets/templates/{lang}/*.tmpl.md`（以 `en/` 為保底 fallback，2.0 內建維護 `en` + `zh-TW` 兩套）；`AGENTS.md` 由編譯器依有效語系自動注入互動語言與落檔語言約束（如 `zh-TW` 鎖定 Traditional Chinese 且避免混入簡體）。
- **DR-03（`@{num}()` 類 LaTeX 自動編號巨集）**：新增編譯期巨集 `@{num}()`，於 Stage 1（`slot`/`include`）與 Stage 2 `@{if}` 剪枝完成後按最終存活文件順序計算（各 target 獨立計數，永不斷號）。自動感測 Markdown 標題行前導 `#` 階層並於上層進位時自動歸零下層；支援選配具名群組（`group`）與編號樣式（`arabic`/`alpha`/`ALPHA`/`roman`/`ROMAN`/`greek`/`GREEK`/`circled`）。明確不做文內 `\ref` 交叉引用。
- **DR-04（下游 v2 模組開發手冊擴編）**：比照 v1 標準，於 `yscb/source/dev/assets/skills/manual-yscb-dev/` 撰寫 1 Hub `SKILL.md` + 4 份按需 `references/`（`sdk_and_cli_contract.md`、`contributes_and_skill_packs.md` 含純 `agents-workflow` Skill 貢獻包專節、`testing_and_sandbox.md`、`acceptance_and_release.md`），直接以英文撰寫。
- **DR-05（兩階段英文重構與冷眼精修）**：先完成全倉忠實英文重構（零資訊遺失、接入 `@{num}()` 與語系巨集、全倉編譯零告警），再獨立執行冷眼精修階段（用語挑剔、刪無意義贅詞與中式長句、強化約束觸發率，並重點補強 `AGENTS.md` 與 `discuss` 的單焦點逐項討論原則）。
- **DR-06（批次子計畫拆分與執行模式）**：採 `aw.batch` 拆分為 3 個子計畫依序推進：`sub_01_aw_i18n_and_autonum`（單線先立引擎地基）→ `sub_02_en_rewrite_and_dev_manual`（適合 `/swarm` 分模組平行 + 獨立 Verifier）→ `sub_03_skill_precision_polish`（適合 `/swarm` 分片冷眼精修 + 終驗收）。
- **開放議題與待確認項**：無（核心目標與切分已拍板，轉入 `aw.batch-plan` 產出藍圖待簽核）。

- [x] 確認核心目標、驗收準則與排除邊界皆已與開發者對齊
