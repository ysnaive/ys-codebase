# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-28  
> **上游討論**：[../discuss_init.md](../discuss_init.md)（批次藍圖：[../batch_blueprint.md](../batch_blueprint.md)）  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | `agents-workflow` 冷眼精修與單焦點討論強化 | 精修 17 支 Skills、13 份 `references/`、6 份 `standards/`、10 份 `templates/en/*.tmpl.md` 與 `contributes/agents-workflow.json`：砍贅詞與中式翻譯腔、壓縮常駐 frontmatter `description`、落實漸進式揭露去重，並於 `AgentsStandards.md`、`discuss/SKILL.md`、`plan/references/discuss.md` 強化單焦點逐項討論規則，同時完整保留 `@{lang}("directive")`/`@{lang}()` 與 `@{num}()` | DR-02, DR-03, DR-05 | P0 |
| **FR-02** | `agents-workflow-coding` 冷眼精修與雙開關零滲漏 | 精修 7 支 Skills、4 份 skill `references/`、14 份 `assets/references/**`、`CodeQualityStandards.md`、13 份 `templates/en/*.tmpl.md` 與 `contributes/agents-workflow.json`：優化 frontmatter `description` 與指令語氣，完整保留 `subagents` 三態與 `testing` 雙態條件編譯、`dev test` 預設軌道紀律與雙語門禁標記，確認 `subagents="off"` 零滲漏 | DR-02, DR-03, DR-05 | P0 |
| **FR-03** | 生態標準模組與 `manual-yscb-dev` 冷眼精修 | 精修 `dev`（`manual-yscb-dev` 1 Hub + 4 `references/` 與 `*_guide.md`）、`knowledge-db`（`manual-kdb`/`standards-docs`/refs/guides）、`gdrive-workspace`、`ast`、`vscode-support`、`gcp-support` 之 Agent 資產與 `contributes/agents-workflow.json`；同步檢查並視需要更新繁中 `docs/dev/` 對 `manual-yscb-dev` 結構之描述 | DR-04, DR-05 | P0 |
| **FR-04** | 母倉專案組態常駐資產高 ROI 精修 | 精修 `yscb/config/agents-workflow/` 8 支專案 Skills（`dev-mod-{ast,aw,aw-coding,core,dev,kdb,vscode-support}`、`release-modules`）與 5 份 `snippets/`（尤以每輪常駐載入之 `dev_mod_routing.md`、`project_role.md`、`engineering_standards.md` 與 8 支 frontmatter `description` 為壓縮核心），100% 保留所有路徑、正則、旗標、鎖／快取規則與紅線 | DR-02, DR-05 | P0 |
| **EC-01** | 巨集語法、插槽格式與雙語模板相容性 | 保留所有 `@{num}()`、`@{literal.begin}()...@{literal.end}()`、`@{if.begin}(...)`、`@{task}`、`@{skill}`、`@{path}`、`@{locale}`、`@{lang}` 巨集與精確判定字串；`AGENTS_SKILL_ROUTING` 維持純單行兩欄 GFM 列零空行；雙語模板（`en` / `zh-TW`）與 `markdown_verifier` / `gates.py` 標題與核對標記零破壞 | DR-02, DR-03 | P0 |
| **EC-02** | 選配隔離與無孤兒參考 | `agents-workflow` 零 `knowledge-db` 硬依賴、`standards-docs` 領域無關純度、`manual-yscb-dev` 保留 `has_skill="standards-docs"` 守門且不含字面 `'yscb dev '`；全倉 `aw compile && aw release` 0 errors / 0 warnings / 0 orphan references | DR-04, DR-05 | P0 |
| **NFR-01** | 零規則流失、可量化減重與排除邊界 | 四切片精修皆達實質位元組／行數縮減且零護欄流失；編譯後英文技能零殘留 CJK（`AGENTS.md` 繁中互動語系聲明除外）；全部資產零工單編號（`FR-XX`/`EC-XX`/`DR-XX`/`TASK-XX`）；`templates/zh-TW/`、模組 `README.md` 與既有 `docs/` 維持繁中 | DR-02, DR-05 | P0 |

- **既有踩坑與限制備忘**：`aw compile`/`release` 讀取已安裝 `module://` 而非 `yscb/source/`，必先批次 `dev build` + `install <mod>@build --force` 並 `git checkout -- yscb.config.json` 再編譯發布；`manual-yscb-dev/SKILL.md` 不可出現字面 `'yscb dev '`（`test_checker` 不變量）；`dev_mod_routing.md` 嚴禁空行或獨立標題；`docs/dev/` 若異動須維持繁中並更新 `last_updated`。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：
  1. 本子計畫採 4 組全新冷眼英文技術編輯（`/swarm` 互斥寫入邊界，零同檔碰撞）並行精修：Slice 1（`polish-aw`：`yscb/source/agents-workflow/`）、Slice 2（`polish-coding`：`yscb/source/agents-workflow-coding/`）、Slice 3（`polish-eco`：`dev`/`knowledge-db`/`gdrive-workspace`/`ast`/`vscode-support`/`gcp-support` + `docs/dev/` 必要對齊）、Slice 4（`polish-config`：`yscb/config/agents-workflow/` + `sub_03` 計畫文件）。
  2. 單一收尾驗證口 `@gatekeeper` 統一審計 `git diff`（確認零護欄流失、單焦點規則強化、零殘留 CJK 與減重成效），並序列化執行 `dev check --all --strict`、相關模組預設軌道 `dev test -j 2`、批次 `@build` 熱部署與 `yscb.config.json` 還原、`aw compile && aw release` 實測減重統計及 `kdb docs check --strict`。
- **測試策略歸類**：純文檔與組態（含巨集編譯、條件裁剪與門禁契約回歸） → 以 `dev check --all --strict`、預設軌道 `dev test {agents-workflow,agents-workflow-coding,dev,knowledge-db} -j 2`、批次 `@build` 熱部署、`aw compile && aw release`（0 warnings + 編譯產物大小對比）及 `kdb docs check --strict` 驗收。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/agents-workflow/{assets/**,contributes/agents-workflow.json}` | Modify | 17 Skills + 13 refs + 6 standards + 10 `templates/en/` + contributes 冷眼精修與單焦點討論規則強化（`polish-aw`） |
| `yscb/source/agents-workflow-coding/{assets/**,contributes/agents-workflow.json}` | Modify | 7 Skills + 4 skill refs + 14 `assets/references/**` + `CodeQualityStandards.md` + 13 `templates/en/` + contributes 冷眼精修（`polish-coding`） |
| `yscb/source/{dev,knowledge-db,gdrive-workspace,ast,vscode-support,gcp-support}/{assets/**,contributes/agents-workflow.json}` | Modify | `manual-yscb-dev`（1 Hub + 4 refs）、`knowledge-db`、`gdrive-workspace`、`ast`、`vscode-support`、`gcp-support` Agent 資產冷眼精修（`polish-eco`） |
| `docs/dev/{README.md,spec.md,reference.md}` | Modify（視需要） | 若存在過時描述則以繁中同步 `manual-yscb-dev` 1 Hub + 4 `references/` 結構並更新 `last_updated`（`polish-eco`） |
| `yscb/config/agents-workflow/{skills/*/SKILL.md,snippets/*.md}` | Modify | 8 支專案 Skills + 5 份 `snippets/`（含每輪常駐 `dev_mod_routing.md` / `project_role.md` / `engineering_standards.md`）冷眼高 ROI 精修（`polish-config`） |

- **ADR-01**：將 Pass 1（`sub_02` 忠實英文重構）與 Pass 2（`sub_03` 獨立冷眼精修）徹底解耦，以全新視角專注優化常駐 token 成本最高之 `AGENTS.md` 注入片段與 36 支 Skill `description` 路由訊號，避免翻譯與壓縮混作導致規則靜默流失；同時維持單一 `@gatekeeper` 序列化所有建置、安裝與編譯發布動作，確保零鎖競爭與 `yscb.config.json` 潔淨。

---

## 3. 介面與例外契約規格 (P03)

> **Signature-Only**：本子計畫為純 Agent 資產精修與必要 `docs/dev/` 繁中對齊，無公開 Python SDK 簽名異動；維持下列編譯與門禁契約不變。

```text
# 常駐系統提示詞與路由表契約
SKILL.md YAML frontmatter:
  name:        ^[a-z0-9]+(?:-[a-z0-9]+)*$  (匹配父目錄名)
  description: < 1024 chars, 無 '<'/'>', 嚴守 Track A / B-Strict / B-Assist 公式

AGENTS_SKILL_ROUTING 插入片段:
  嚴格單行兩欄 GFM 表格列 `| ... | ... |`（零空行、零獨立標題）

條件編譯與巨集不變量:
  - 示範巨集必以 @{literal.begin}()...@{literal.end}() 包覆
  - agents-workflow 提及 kdb.docs:// / standards-docs 必以 @{if.begin}(module="knowledge-db"|has_skill="standards-docs") 守門
  - agents-workflow-coding 維持 subagents 三態 ("auto"/"manual"/"off") 與 testing 雙態 ("on"/"off") 完整分支
  - templates/en/*.tmpl.md 維持與 templates/zh-TW/*.tmpl.md 1:1 H2 結構及門禁判定標記對等
```

- **錯誤與例外契約**：任何未轉義示範巨集、孤兒 `references/*.md`、非法 YAML、`manual-yscb-dev/SKILL.md` 字面 `'yscb dev '`、`subagents="off"` 滲漏或 `docs/` 斷鏈，皆由 `dev check --all --strict`、`dev test`、`aw compile` 或 `kdb docs check --strict` 以非零錯誤／告警 Fail-Closed 攔截（目標 0 errors / 0 warnings）。
- **Bottom-Up 實作順序**：① 4 位冷眼編輯於各自互斥目錄完成精修與位元組／行數自檢 → ② `@gatekeeper` 審計全量 `git diff` 並回報缺陷（若有）→ ③ `@gatekeeper` 序列化執行 `dev check --all --strict`、`dev test`、批次 `@build` 熱部署與還原 `yscb.config.json`、`aw compile && aw release`（量測減重）及 `kdb docs check --strict` → ④ `polish-config` 依實測數據定稿 `P01-05_auto.md`、`P06_test_plan.md`、`P07_walkthrough.md`。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：冷眼大幅刪減贅詞的最大風險是誤刪邊界條件、CLI 旗標、正則、鎖規則或巨集轉義；防護解法為「逐項對照原檔檢核表（零護欄／零巨集流失）+ 獨立 `@gatekeeper` 審查全量 `git diff` + 完整 `dev check`/`dev test`/`aw compile && aw release`/`kdb docs check --strict` 機器驗證」。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/dev/{README.md,spec.md,reference.md}`（視需要） | Modify / 免更 | 僅同步 `manual-yscb-dev` 1 Hub + 4 `references/` 結構並維持繁中，其餘 `docs/` 免更並由 `kdb docs check --strict` 驗證零誤警 |
| **微觀 (隨包與專案資產)** | 各模組 `assets/**`、`contributes/agents-workflow.json`、母倉 `yscb/config/agents-workflow/{skills,snippets}/` | Modify | 全量英文冷眼精修與常駐 token 壓縮，維持零工單編號與零殘留 CJK |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：完成 `agents-workflow` 全資產冷眼精修與單焦點討論原則強化（`polish-aw`）
- [x] **TASK-02**：完成 `agents-workflow-coding` 全資產冷眼精修與雙開關零滲漏確認（`polish-coding`）
- [x] **TASK-03**：完成 6 支生態標準模組（含 `manual-yscb-dev`）冷眼精修與 `docs/dev/` 繁中對齊檢查（`polish-eco`）
- [x] **TASK-04**：完成母倉 `yscb/config/agents-workflow/` 8 Skills + 5 snippets 高 ROI 精修與 `P01-05_auto.md` 落檔（`polish-config`）
- [x] **TASK-05**：由 `@gatekeeper` 完成全量 `git diff` 審計、`dev check --all --strict`、`dev test`、批次 `@build` 熱部署、`aw compile && aw release`（含減重指標量測）與 `kdb docs check --strict` 驗收
- [x] **TASK-DOC**：確認 `docs/dev/`（若異動）與全倉 `kdb docs check --strict` 零誤警，並完成 `P06_test_plan.md` 與 `P07_walkthrough.md` 定稿

> **BACKPROP 鐵律**：凡偏差等級為 `Major` 或 `Critical`，必須同步回寫本檔 §2/§3 並於下表「處置方式與同步狀態」明確標註 **`已回寫`**。

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Minor | `polish-coding` 精修期間發現並修復 `code-audit/SKILL.md` 於 `subagents="off"` 下未守門之分片／子代理用語滲漏，並移除 `code_perf_*` 內層重複之 `testing != off` 守門 | 純防禦修復，6 組 `(subagents × testing)` 矩陣驗證零滲漏 |
| TASK-03 | Minor | `polish-eco` 實讀並同步繁中 `docs/dev/README.md`，補記 `manual-yscb-dev` 1 Hub + 4 `references/` 漸進式揭露結構並更新 `last_updated: "2026-12-28"` | 符合 §2 預留對齊範圍，已通過 `kdb docs check --strict` 零誤警 |
