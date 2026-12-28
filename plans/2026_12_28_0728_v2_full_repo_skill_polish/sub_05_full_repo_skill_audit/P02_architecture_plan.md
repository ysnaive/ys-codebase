# 架構設計與影響面盤點 (Architecture Plan)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

> **測試策略歸類**（`P02` 先分類、動刀前鎖定測試落點）：功能擴充（編譯器嚴格 YAML／`description` 閘門）＋ 重構與組態優化（全倉 36→30 技能資產與樞紐整併） → 擴充 `yscb/source/agents-workflow/tests/test_foundation_and_markdown.py` 與 `test_compiler_and_releaser.py` 補齊 `FT-01`/`ET-01`/`ET-02` 單元測試，並以 `dev test agents-workflow -j 2`、`dev test agents-workflow-coding -j 2`、`dev check --all --strict`、`aw compile && aw release`、嚴格 YAML 1.2／分級預算腳本與 `kdb docs check --strict` 執行全量回歸。

---

## 1. 模組架構與核心資料流 (Architecture & Data Flow)

```mermaid
flowchart TD
    S1["Stage 1: Layer-1 原始資產 & 條件巨集展開"] --> S2["Stage 2: 巨集展開完成後 SKILL.md 輸出"]
    S2 --> FM["frontmatter.py: parse_frontmatter / _parse_scalar (拒絕未引號 ': ' 與尾端 ':')"]
    FM --> CMP["compiler.py: 驗證 description 非空、無 '<'/'>'、<= 1024c 並投影 DMI"]
    CMP --> REL["releaser.py: 發行至 .agents/skills/ (30 skills) 與 AGENTS.md"]
```

- **核心資料流與時序摘要**：維持兩階段 Frontmatter 契約 — Stage 1 僅做界定符號檢查，不阻擋檔頭 `@{if.begin}(...)`；Stage 2 展開完畢後，由 `frontmatter._parse_scalar` 嚴格攔截未引號純量 `: `／尾端 `:`，再由 `compiler.py` 驗證 `description` 不含 `<`/`>` 且 `≤ 1,024` 字元，最後依 `trigger == "explicit"` 與目標能力投影 `disable-model-invocation: true`。專案層 7 個 `dev-mod-*` 整併為單一樞紐 `dev-mod-guardrails`（1 個 `SKILL.md` ＋ 7 份單層 `./references/<mod>.md`），搭配 `AGENTS.md` 單列路由。
- **跨模組依賴與隔離檢查**：全部修改維持零跨模組逆向依賴；`agents-workflow` 持續零 `knowledge-db` 硬依賴；`dev-mod-guardrails` 留在專案層 `yscb/config/agents-workflow/`，與模組釋出之 `manual-yscb-dev` 權屬分離。

---

## 2. 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/agents-workflow/agents_workflow/{frontmatter.py,compiler.py}` | Modify | 新增未引號 `: `／尾端 `:` 及 `description` `<`/`>`、`>1024c` Stage 2 決定性閘門 |
| `yscb/source/agents-workflow/tests/{test_foundation_and_markdown.py,test_compiler_and_releaser.py}` | Modify | 補齊嚴格 YAML 純量、`<`/`>`、`>1024c` 與合規引號純量單測 |
| `yscb/source/agents-workflow/{contributes/agents-workflow.json,assets/**}` | Modify / New | 方案 A 重標 6 雙入口技能為 `passive`；標準文件更新；17 技能引號／預算／槽位下沉至 `references/`（2 份新參考檔）／防過探與消融 |
| `yscb/source/agents-workflow-coding/{contributes/agents-workflow.json,assets/**}` | Modify | 方案 A 重標 2 雙入口技能；`C-01`/`C-02`/`W-01`/`W-02`/`W-07`/`W-08`/`S-02`/`S-03`/`S-05` 修復與消融 |
| `yscb/source/{dev,gdrive-workspace,knowledge-db,vscode-support,gcp-support}/{contributes/agents-workflow.json,assets/**}` | Modify | 4 生態技能與 5 模組注入片段修復（`C-01`/`W-02`/`W-05`/`W-06`/`W-08`/`W-10`/`S-01`–`S-06`） |
| `yscb/config/agents-workflow/{contribute.json,snippets/*,skills/dev-mod-guardrails/**,skills/release-modules/SKILL.md}` | New / Modify / Delete | 刪除 7 個舊 `dev-mod-*` 並整併為 `dev-mod-guardrails` + 7 份 `references/*.md`；修復 `release-modules` 與 `snippets/` |
| `docs/{README.md,_project/GUIDE.md,agents-workflow/{compiler.md,reference.md}}` | Modify | 同步編譯器新規則、`hybrid`/`passive` 1:1 語意與 `dev-mod-guardrails` 路由說明 |

---

## 3. 架構決策記錄 (Architecture Decision Records)

- **ADR-01（僅攔截通用 Schema 硬錯，不於編譯器硬卡各專案預算）**：`compiler.py` 僅把 `agentskills.io`／YAML 1.2 通用硬規範（未引號 `: `／尾端 `:`、`<`/`>`、`>1024c`）設為決定性編譯錯誤；分級推薦字元上限（`300`/`180`/`100`）留由 `skill-audit` 與本倉驗證腳本把關，避免破壞下游專案相容性。
- **ADR-02（`dev-mod-guardrails` 單層參考樞紐）**：7 個倉內模組護欄整併為單一 `passive` 樞紐技能＋7 份單層 `./references/<mod>.md`，兼顧零多層參考鏈、常駐省 ~2.8–3.0 KB 與未來新模組零常駐膨脹。
