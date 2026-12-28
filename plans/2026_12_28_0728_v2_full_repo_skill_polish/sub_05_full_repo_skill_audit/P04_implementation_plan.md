# 實作步驟與文檔衝擊規劃 (Implementation Plan)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

> **左移追溯守門**：於獨立拆分模式執行 `code.p04` 時，`python yscb.py aw plan check` 將強制核驗 `P01_requirements_spec.md` 之活躍 `FR/EC/NFR` 皆已映射至 `P06_test_plan.md`；請於動刀前完成測試追溯左移與雙層文檔衝擊盤點。

---

## 1. 實作依賴拓撲與分步規劃 (Implementation Steps)

- **TASK-01（`fix-compiler-aw`）**：實作 `frontmatter.py` 未引號 `: `／尾端 `:` 攔截與 `compiler.py` `<`/`>`、`>1024c` 閘門，補齊 `agents-workflow` 單元測試；更新 `SkillDesignStandards.md`、`YscbSkillDesignToolStandards.md`、`AgentsStandards.md` 與 `agents-workflow` 17 技能（方案 A 重標 6 技能為 `passive`、加引號、`auto`/B-Assist 預算壓縮、`how-to-*` 槽位下沉至 `references/`、`context-init`/`discuss` 護欄與消融）。
- **TASK-02（`fix-coding`）**：更新 `agents-workflow-coding` 7 技能與 `references/`（`C-01`/`C-02` 引號與移除 `>`、方案 A 重標 2 技能、`code-audit`/`test-audit` B-Strict 公式與 `ast.grep`/槽位外洩/四重重複消融、`workflow-code-iterate` 壓至 `≤ 180c`、`manual-ast` Gotchas/退路與統一 `## Common Gotchas`）。
- **TASK-03（`fix-eco`）**：更新 `dev`（`manual-yscb-dev` 引號/預算/消融/Track B 確認卡/2 份參考 TOC/移除冗餘 `references` 宣告）、`gdrive-workspace`（扁平 `config_guide`、`@{task}`、`--delete`/`--rebind`/`clean` 確認卡＋Gotchas）、`vscode-support` 與 `gcp-support`（扁平 `config_guide`、`@{task}`）、`knowledge-db`（`doc-governance-guide` 瘦身留殼、`standards-docs` 動詞前置與參考去重）。
- **TASK-04（`fix-project`）**：將 7 個 `dev-mod-*` 整併為 `yscb/config/agents-workflow/skills/dev-mod-guardrails/`（`SKILL.md` ＋ 7 份 `./references/<mod>.md`），移除舊 7 目錄並更新 `contribute.json` 與 `snippets/dev_mod_routing.md`；修復 `release-modules`（B-Strict `≤ 100c`、`@{skill}`、動態同步規則）與 `project_role.md`/`engineering_standards.md`/`devcontainer_guardrails.md`。
- **TASK-05（`verifier-gate`）**：依序執行 `dev test agents-workflow -j 2`、`dev test agents-workflow-coding -j 2`、`dev check --all --strict` → 對所有異動模組 `dev build` + `install @build --force` + `git checkout -- yscb.config.json` → `aw compile && aw release`（0 warnings）→ 全倉 30 技能嚴格 YAML 1.2／分級預算／常駐載荷量化復測。
- **架構靈魂拷問 — 尖銳問題**：在 `frontmatter._parse_scalar` 收緊未引號 `: ` 規則後，是否會誤傷既有 `agents-workflow` 單元測試假資料、或破壞含單／雙引號內嵌 `@{skill}("...")` 與 Stage 1 `@{if.begin}` 的檔案？且 7 個 `dev-mod-*` 刪除後，舊 `.agents/skills/dev-mod-*` 是否會殘留？
- **架構靈魂拷問 — 防護解法**：`frontmatter._parse_scalar` 僅於剝除 ` #` 註解後的**未加引號純量**檢查 `: `／尾端 `:`，且僅於 Stage 2 展開後呼叫（不觸及 Stage 1）；測試夾具若原含未引號 `: ` 同步補引號並新增正反向單測；`aw release` 具受管清單清理機制，驗證階段實測 `.agents/skills/` 精確剩 30 目錄且 0 殘留舊 `dev-mod-*`。

---

## 2. 雙層文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | `docs/agents-workflow/{compiler.md,reference.md}`、`docs/README.md`、`docs/_project/GUIDE.md` | Modify | 補充 Stage 2 嚴格 YAML 純量與 `description` 硬閘門、`passive`/`hybrid`/`explicit` 1:1 映射、以及母倉 `dev-mod-guardrails` 樞紐架構 |
| **中觀 (`DESIGN_NOTES.md`)** | 免更 | 免更 | 本次屬標準強化與資產整併，無新增反直覺架構妥協 |
| **微觀 (Docstrings)** | `yscb/source/agents-workflow/agents_workflow/{frontmatter.py,compiler.py}` | Modify | 同步更新 `_parse_scalar` 與 Stage 2 Frontmatter 驗證不變量註解 |

---

## 3. 動刀前合規檢核 (Pre-Code Analyze Gate)

- [x] 需求對齊與排除邊界 100% 鎖定（`FR-XX`/`EC-XX`/`NFR-XX` 皆有對應契約與 `P06` 測試追溯）
- [x] 已查重既有組件不重造輪子，且設計符合 `CodeQualityStandards.md`（無過度設計、無循環依賴、零工單編號註解）
- [x] 雙層文檔衝擊清單與實作拓撲步驟已盤點完成
