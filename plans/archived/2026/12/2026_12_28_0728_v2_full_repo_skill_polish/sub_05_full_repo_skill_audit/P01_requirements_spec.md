# 需求規格書 (Requirements Specification)

> **建立日期**：2026-12-28  
> **上游討論**：[R01_skill-audit.md](./R01_skill-audit.md)  
> **計畫帳本**：[plan.md](./plan.md)  

> **追溯契約**：本規格書宣告之所有活躍 `FR-XX`、`EC-XX`、`NFR-XX` 編號將於 `code.p04` 與 `code.p06` 接受 `python yscb.py aw plan check` 自動化 1:1 需求追溯核驗；已廢棄條目請以刪除線 `~~FR-XX~~` 標記而非直接刪號重編。

---

## 1. 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應決策 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | 編譯器嚴格 YAML 與 `description` 決定性閘門 | Stage 2 解析／驗證已展開 `SKILL.md` Frontmatter 時，對未加引號之純量內含 `: ` 或尾端 `:`、以及 `description` 含 `<`／`>` 或字元數 `> 1,024` 拋出決定性編譯錯誤（不影響合法已加引號之純量與 Stage 1 `@{if}` 區塊）。 | P0 | R01 `C-01`, `C-02` |
| **FR-02** | 觸發分級 1:1 映射與 `description` 預算合規 | 採方案 A 確立 `passive`（Track A, `≤ 300c`）／`hybrid`（僅 B-Assist, `≤ 180c`）／`explicit`（B-Strict, `≤ 100c`）1:1 映射；將 8 個日常雙入口工作流改標 `passive`；更新標準文件；全倉 30 個技能 `description` 100% 通過嚴格 YAML 1.2 解析、無 `<`/`>` 且符合對應分級字元上限（4 個 B-Strict 補齊標準防誤觸公式）。 | P0 | R01 `C-01`, `C-02`, `W-01`, `W-02`, 方案 A |
| **FR-03** | 7 個 `dev-mod-*` 整併為 `dev-mod-guardrails` 樞紐 | 將 `yscb/config/agents-workflow/skills/dev-mod-{ast,aw,aw-coding,core,dev,kdb,vscode-support}` 整併為單一樞紐 `dev-mod-guardrails`（`SKILL.md` 含條件路由表）＋ 7 份單層 `./references/<mod>.md`；保留全數高價值模組領域不變量、消除重複樣板與相對 Markdown 連結、補齊 `core`/`vscode-support` 底部 `## Common Gotchas`，並將 `AGENTS.md` 路由表縮減為 1 列。 | P0 | R01 `W-04`, `S-02`, `S-03` |
| **FR-04** | 跨模組槽位修復、`how-to-*` 下沉與可攜性校正 | 修正 `gcp-support`/`gdrive-workspace`/`vscode-support` `config_guide.md` 扁平清單（消除 `###` 劫持）；將 `HOW_TO_YSCB_MODULES` 與 `HOW_TO_CONFIG_MODULES` 下沉至 `references/` 使兩者主體 `≤ 120L`；全倉硬編碼 CLI／斜線／宿主參數改用 `@{task}`／`@{skill}`／中立措辭；對齊 `project_role.md`（9 模組）與 `release-modules` 動態同步規則。 | P0 | R01 `W-03`, `W-05`, `W-06`, `W-11`, `S-03` |
| **FR-05** | 工具契約修復、防過探護欄、高風險確認卡與去重消融 | 修正 `code-audit` 跨倉搜尋改用 `@{task}("ast.grep")` 並消除 `CODE_AUDIT_STANDARDS` 外洩；`context-init` 條件讀取 `AGENTS.md`、`discuss` 補子代理內聯降級；`gdrive-workspace`（`--delete` 繞過隔離區／`--rebind`/`clean`）與 `manual-yscb-dev` Track B 補確認卡＋End Turn；落地 `code-audit`／`manual-yscb-dev`／`doc-governance-guide`／核心工作流消融與 `S-01`–`S-06` 維護性微調。 | P1 | R01 `W-07`–`W-10`, `S-01`–`S-06` |

---

## 2. 邊界與異常情況 (Edge Cases & Failure Modes)

> **防禦原則**：逐條界定非法輸入、空值、併發／中斷或外部依賴失效之確定性錯誤碼與恢復行為，嚴禁以靜默回傳空值掩蓋異常。

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 未加引號之純量含 `: `／尾端 `:`，或已加單／雙引號內含 `: `、`@{skill}("...")` | 未加引號者於 Stage 2 決定性失敗並回報精確鍵名與修正提示；合法單／雙引號包覆之純量（含內嵌 `: `）MUST 正常解析通過。 |
| **EC-02** | `description` 含 `<` 或 `>`，或展開後字元數 `> 1,024` | Stage 2 驗證決定性失敗並回報明確診斷訊息，阻斷生成破版之多宿主輸出。 |
| **EC-03** | Stage 1 原始檔含檔頭 `@{if.begin}(...)` 或尚未展開巨集之 Frontmatter | 嚴格 YAML 純量與 `description` 驗證僅於 Stage 2 展開後執行，絕不於 Stage 1 誤擋合法條件巨集。 |
| **EC-04** | 無 `knowledge-db` 模組或無子代理能力環境下編譯與執行 | `agents-workflow` 資產對 `kdb` 引用持續以 `@{if.begin}(module="knowledge-db")` 防護；`discuss` Mode B 與 `manual-ast` 具備無子代理／非受管空間降級路徑；`doc-governance-guide.md` 保留檔案殼以維持 `kdb.sync-docs` 掛載。 |

---

## 3. 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 常駐 Context 經濟與精準投影 | 編譯後全倉技能數 `36 → 30`；全倉總常駐載荷（`AGENTS.md` ＋ 30 技能 `description`）較基線 `15,418 B` 淨降 `≥ 2,500 B`；`AGENTS.md ≤ 150L` 且 `≤ 12 KB`；全部 `SKILL.md ≤ 120L`；`30/30` 技能通過嚴格 YAML 1.2 解析、`0` 孤兒／斷鏈、DMI 硬鎖 `30/30` 精準投影。 |
| **NFR-02** | 回歸穩定性與純淨構建 | `dev test agents-workflow -j 2`、`dev test agents-workflow-coding -j 2`、`dev check --all --strict`、`aw compile && aw release`（0 warnings）與 `kdb docs check --strict` 全綠；`@build` 熱部署後 `yscb.config.json` 保持潔淨無未預期殘留。 |

- **既有知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)**：已核對 `dev-mod-aw`（嚴禁於 Stage 2 前嚴格驗證 Frontmatter、修改 Python 編譯器後須依序 `dev check` → `dev test` → `dev build` → `install @build --force` 後始可 `aw compile && aw release`、`AGENTS_SKILL_ROUTING` 單行二欄無空行規則、零 `kdb` 硬依賴）及 `docs/README.md`、`docs/_project/GUIDE.md` 舊 `dev-mod-*` 引用點。
