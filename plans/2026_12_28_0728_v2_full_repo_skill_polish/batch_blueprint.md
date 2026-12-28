# 批次子計畫藍圖與授權契約 (Batch Blueprint)

> **建立日期**：2026-12-28  
> **狀態帳本**：[plan.md](./plan.md)  

> **批次自治紀律**：本藍圖獲開發者簽核後，須**先執行 `python yscb.py aw plan check` 過站推前沿至 `aw.batch-review`**，再透過 `python yscb.py aw plan insert aw.sub-plan@<s1> ...` 插隊執行並由中繼子計畫各自自治選用合適工作流；各中繼子計畫仍須通過自身全套必要驗證與門禁，僅豁免中繼人工簽核停靠，最終統一收斂至 `aw.batch-review` 總驗收。

---

## 1. 批次總目標與範圍邊界 (Batch Goal & Scope)

- **批次總目標與驗收準則**：於 2.0 正式發版前完成三階段閉環交付：① 補齊 `agents-workflow` 專案雙層語系組態（`language="auto"` + BCP-47 回退、`assets/templates/{lang}/*.tmpl.md` `en` 保底、`AGENTS.md` 互動語言自動注入）與 `@{num}()` 類 LaTeX 自動編號巨集；② 將全倉純 Agent 資產（全模組 `skills/`、`standards/`、`assets/references/`、`config_guide.md`/`usage_guide.md`、`contributes/agents-workflow.json` inline inserts 及母倉 `yscb/config/agents-workflow/{skills,snippets}/`）統一忠實重構為英文並接入 `@{num}()`，同時補齊 `agents-workflow` 與 `agents-workflow-coding` 之雙語模板（`en/` + `zh-TW/`）及全新擴編 `manual-yscb-dev`（1 Hub + 4 `references/`）；③ 進行獨立冷眼精修（砍贅詞、除中式長句、壓 token、強化 `MUST/NEVER` 觸發語氣與補強 `AGENTS.md` + `discuss` 單焦點逐項討論原則）。最終驗收：`dev check --all --strict` 100% 通過、相關模組預設軌道 `dev test <mod> -j 2` 全綠、全倉 `aw compile && aw release` 零告警且投影產物驗證無誤、`kdb docs check --strict` 零誤警。
- **既有資產查重與復用**：複用 `core` 之 `locale` BCP-47 語系鏈與 `LocaleCatalog`、`agents-workflow` 現行雙階段巨集編譯器（Stage 1 `slot`/`include`/`ignore` → Stage 2 `if`/語意替換）與四宿主投影引擎，以及 `main:ys_codebase/source/dev/assets/skills/yscb-module-dev/` 作為 `manual-yscb-dev` 結構對標參考。
- **明確排除邊界 (Out-of-Scope)**：
  - `docs/` 系統知識庫（僅依 `kdb.sync-docs` 更新因 `aw` 新機制變動之設計文檔，維持繁中不翻譯）、各模組隨包 `README.md`、既有 `plans/` 與歸檔文件均維持現狀繁中。
  - 類 LaTeX 文內交叉引用（`\label`/`\ref`）明確不做。
  - 2.0 網域申請、GCS `dl.<domain>/yscb/` 建置與雙段式 CI 發布已歸戶於暫停計畫 `2026_12_28_0727_v2_release_infra_and_launch`，不混入本批次。

---

## 2. 子計畫拆解與依賴拓撲 (Sub-Plans & Dependency Topology)

| 順序 | 子計畫 Slug | 預定工作流 | 交付目標摘要 | 前置依賴 |
| :---: | :--- | :--- | :--- | :--- |
| 01 | `aw_i18n_and_autonum` | `code.full`（單線落地） | 實作 `aw.language="auto"` 繼承 `core.locale` + BCP-47 回退（本倉 `core.locale` 更新為 `["zh-TW", "en"]`）、`assets/templates/{lang}/*.tmpl.md` 語系解析與 `en` 保底 fallback、`AGENTS.md` 自動注入互動語言規則、以及 `@{num}()`（自動感測標題層級 + 選配 `group`/`style`，放 `slot`/`include` 與 `if` 剪枝後執行且各 target 獨立計數）；補齊單元／契約測試、`dev build` + `@build` 熱部署與對應 `docs/agents-workflow/` 同步 | 無 |
| 02 | `en_rewrite_and_dev_manual` | `code.full`（`/swarm` 分 5 組互斥模組目錄平行 + 獨立 Verifier） | 全倉純 Agent 資產忠實重構為英文並接入 `@{num}()`：① `agents-workflow`（17 Skills + 13 refs + 6 standards + `templates/{en,zh-TW}/` 20 檔）；② `agents-workflow-coding`（7 Skills + 4 skill refs + 14 `assets/references/` + 1 standard + `templates/{en,zh-TW}/` 26 檔）；③ `dev`（全新擴編 `manual-yscb-dev` 1 Hub + 4 `references/` 含純 Skill 貢獻包專節，及 `config_guide`/`usage_guide`）；④ 其餘標準模組（`knowledge-db`、`gdrive-workspace`、`ast`、`vscode-support`、`gcp-support` 之 Skills/refs/guides 與各模組 `contributes/agents-workflow.json` inline inserts）；⑤ 母倉 `yscb/config/agents-workflow/`（8 Skills + 5 snippets + `contribute.json`）。統一由收尾口執行 `dev check`、`dev test`、`@build` 與 `aw compile && aw release` 零告警驗證 | `aw_i18n_and_autonum` |
| 03 | `skill_precision_polish` | `code.full`（`/swarm` 分片冷眼精修 + 獨立 Verifier 終驗收） | 以全新冷眼視角對所有英文版 `AGENTS.md`、全模組 Skills/refs/standards 與母倉專案 Skills/snippets 執行用語挑剔與壓縮精修（去贅詞、除中式長句、強化 `MUST/NEVER` 觸發約束、重點補強 `AGENTS.md` + `discuss` 單焦點逐項討論原則、對照 `/skill-audit` 維度檢核漸進式揭露與零跨檔矛盾）；完成全量 `dev check --all --strict`、受影響模組測試、`@build`、`aw compile && aw release`（含驗證 `en` 與 `zh-TW` 雙語系模板切換）與 `kdb docs check --strict` | `en_rewrite_and_dev_manual` |

---

## 3. 批次授權與雙軌熔斷協議 (Batch Waiver & Triage Policy)

- **中繼子計畫停靠授權**：經本藍圖簽核後，授權於連續巡航期間豁免各中繼 `aw.sub-plan` 之逐站人工簽核停靠（各子計畫內部所有必要交付、門禁、測試與編譯驗證不得略過），統一收斂至母計畫 `aw.batch-review` 總驗收。
- **Swarm 平行協作護欄**：`sub_02` 與 `sub_03` 啟用 `/swarm` 時，嚴格按模組目錄劃分 Worker 寫入邊界（零同檔碰撞），所有共享狀態操作（`dev build`、`install @build`、`aw compile`/`aw release`、`aw plan` 帳本操作）統一由協調者或指定單一收尾口序列化執行。
- **阻斷性異常（Blocking）紅線**：
  1. `sub_01` 之語系 fallback 或 `@{num}()` 編譯引擎出現破壞既有多宿主編譯契約、現有門禁（`markdown_verifier` 驗證 `zh-TW`/`en` 模板標題或佔位符失效）或測試基線失敗；
  2. `sub_02` / `sub_03` 重構後造成 `aw compile`/`aw release` 巨集解析錯誤、遺漏既有強制規則或觸發 `dev check --all --strict` 失敗且 2 次嘗試未解（Two-Strike）；
  3. 觸發未授權之 `[GATED]` 動作或跨入排除邊界。遇上述任一情況立即停手轉入 `/discuss` 請示。
- **非阻斷性異常（Non-Blocking）緩決規則**：局部低風險文風爭議、個別非核心 `config_guide.md` 次要範例潤飾、或盤點時順手發現但與本次語系／Skill 打磨無關之既有技術債，登記至母計畫 `deferred_issues.md`（編號 `DI-XX`）後繼續推進，統一留待 `aw.batch-review` 裁決。

---

## 4. 批次藍圖簽核 (Blueprint Approval)

> **嚴禁代理自行簽核**：請先呈現 §1~§3 子計畫清單、依賴順序與雙軌熔斷協議給開發者審閱；獲明確拍板後始可勾選下方核取方塊。

- [x] 確認子計畫拆解清單、依賴拓撲、批次中繼停靠豁免授權與阻斷／非阻斷雙軌熔斷協議
