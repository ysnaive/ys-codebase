# `agents-workflow-coding` (`aw-coding 2.0`) — 軟體研發工作流、雙模門禁與正交技能包架構規格書

> **所屬模組**：`module:agents-workflow-coding` (`Tier 0` 純標準庫代碼與資產模組，零第三方 `pip_dependencies`，無獨立頂層 CLI 指令)
> **核心依賴**：`core >= 2.0.0.0`、`agents-workflow >= 2.0.0.0`（僅匯入 `yscb.agents_workflow.sdk` 公開契約並調用 `AW_VERIFY_MARKDOWN_REF`；不直接依賴 `ast`）
> **協同下游**：`knowledge-db`（選配，透過 `wires` 向 `code.full` 尾端掛載 `kdb.docs` 符號與雙層文檔對齊守門，並向 `documentation` 注入 `source_paths` 規範）
> **狀態**：`v1.0 定案版 — 二元研發分流 (aw.revision + code.full) + P{XX}-{YY}_auto 一般化雙模載體 + code.research 差量插隊 + 純四態產物簽核門禁`

## 1. 模組定位、正交解耦原則與組態契約 (`AwCodingConfig`)

### 1.1 第一性原理定位與四大正交設計決策

`agents-workflow-coding` 是建構於 `agents-workflow` (`aw 2.0`) 通用微內核之上的官方軟體工程領域擴充包，嚴格依循四條正交架構邊界，將軟體研發規範無縫嫁接至通用工作流基座：

1. **基座零領域偏見，領域規則按插槽注入（Zero Base Coupling & Conditional Slot Injection）**：
   - 基座 `agents-workflow` 僅提供跨領域通用的 **`workflow-sop`**、生命週期控制骨架（`/new-plan`、`/auto`、`/discuss`、`/research`、`/pause`、`/continue`、`/roadmap`、`/todo`、`/queue`）、通用知識庫治理骨架（`documentation`）與無條件常駐之盲眼子代理工具（`/blind-subagent`）。
   - `agents-workflow-coding` **維持 `workflow-sop` 單一被動工作流入口**（避免多重 SOP 爭奪自然語言路由），將 `code.full` 選型列與 7 份單階段工程契約（`code_p01`～`code_p07`）跨模組掛載至 `workflow-sop`，並以「條件式領域前綴（*當本次任務涉及生產源碼、測試或軟體架構變更時…*）」向基座預留插槽注入軟體工程探針與紅線，確保同一專案內「寫程式碼」與「純改文檔／企劃」零互卡。
2. **「`aw.revision` 單步快速迭代 vs. `code.full` 標準研發」清晰二元分流**：
   - 基座 `aw.revision` 重定義為跨領域通用的「大幅省去前置儀式之單步快速迭代推進（`@REV-01..0N`）」。`agents-workflow-coding` 直接向 `revision.md` 的 `WORKFLOW_REVISION_GUIDES` 插槽注入原 1.x `Fast Track` 的四門禁精髓（限單步可控且原則 `<= 100 LOC`、Public API 簽名 0 新增／0 破壞、0 跨模組新依賴、100% 子系統回歸測試留證；一旦越界強制熔斷升級 `plan add code.full`）。
   - 以清晰的二元邊界涵蓋全量研發尺度：百行內零 Public API 變更走單步 `aw.revision` 快速閉環；任何涉及新增或修改 Public API、跨模組依賴或中大型實作的任務一律走 `code.full`（並在安裝 `knowledge-db` 時自動接受尾端 `kdb.docs` 守門）。
3. **「階段工程契約（What）」與「推進節奏（Pacing）」解耦，一般化 `P{XX}-{YY}_auto.md` 雙模載體**：
   - 7 份階段參考檔（`code_p01`～`code_p07`）僅定義純粹的產物品質契約與工程防退化護欄，不再硬寫死單步 `End Turn` 樣板；推進節奏全權交由「預設逐項確認」與「`/auto` 連續推進」控制，根除 1.x 分步手冊與 `auto/SKILL.md` 的雙重抄寫。
   - **逐項推進產出獨立 `P{NN}_*.md` 分檔，連續推進（`01 <= XX < YY <= 05`）產出單一區段合併檔 `P{XX}-{YY}_auto.md`**：原生涵蓋全程直衝實作的 `P01-05_auto.md`、前期分檔審完架構後半衝刺的 `P03-05_auto.md`，以及「先把規格一次連續開到 `P04` 停下來審閱、點頭後再寫 `P05`」的 `P01-04_auto.md` → `P05_task.md`。
4. **繼承基座 5 步調研骨架差量插隊（`code.research`），並以純四態 `IN_PROGRESS` 取代死常數人工鎖**：
   - `code.research` 不平行重造通用調研步驟，而是以 `chain: ["aw.research"]` 直接繼承基座 5 步認知骨架（定錨判準 → 現況取證 → 剖析權衡 → 反方風險拷問 → 結論與出口裁決，統一輸出 `R{NN}_{topic}.md`），僅透過 `wires` 差量插入 **`code.r_verify_api`（內外部實際 API 與源碼基線核實）**與 **`code.r_impact`（架構相容性與呼叫端衝擊預檢）**。
   - 全系統統一採純四態門禁狀態機（`PASS / IN_PROGRESS / NOT_STARTED / FAIL`）：`code.P06` 人工驗收由 `P06_test_plan.md` `§3` 二元簽核欄（未勾選 `- [ ]` 回傳 `IN_PROGRESS` 平穩停駐；獲開發者單案回覆或母傘 `sub_01..1X` 批次免測預授權後勾選 `- [x] [測試通過]` 或 `- [x] [跳過/免測]`，經標準 `SAFE` `plan check` 驗過轉 `PASS`）自然驅動，確保日常驗收無須動用 `GATED` `plan override --skip`。

### 1.2 強型別組態契約與子代理職責正交分層 (`AwCodingConfig`)

基座 `agents-workflow` 無條件常駐提供 `SubagentStandards.md`、`BlindSubagentStandards.md` 與手動召喚技能 `/blind-subagent`；而 `agents-workflow-coding` 自身的 `AwCodingConfig` 則**專責控制軟體研發 SOP 與專項重構流程內部是否自動啟用子代理委派條文**：

```python
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class AwCodingConfig:
    """config://agents-workflow-coding 軟體研發流程組態契約（支援 config.local.json 個人配額覆寫）。"""

    subagents: Literal["off", "manual", "auto"] = "auto"
```

| `agents-workflow-coding:subagents` 設定值 | 研發階段指引（`code_p04~07`、`code.research`）與 `/code-optimizer`、`/test-optimizer` 編譯行為 | 基座 `/blind-subagent` 狀態 |
| :---: | :--- | :---: |
| **`"auto"`**（預設） | 全新功能／新建模組或跨模組、跨類別正交職責變更時，SOP 主動要求依規範派發唯讀盲審（`Pre-Code` / `Pre-UX`）或知情實作 Subagent；局部單一職責修復維持主代理 Inline 執行 | 常駐可用 |
| **`"manual"`** | SOP 預設由主代理於當前視窗完成結構化內聯自檢，並提示高風險變更可由開發者按需顯式呼叫 `/blind-subagent` | 常駐可用 |
| **`"off"`** | SOP 內所有子代理委派段落於 Stage 2 短路剔除，100% 編譯為純單視窗主代理內聯自檢條文（極致節省低配額環境 Token） | 常駐可用（零反向耦合） |

## 2. Plan 工作流節點與拓撲接線貢獻 (`actions` & `composites`)

### 2.1 貢獻之 9 顆原子功能節點與 2 條複合工作流 (`contributes/agents-workflow.json` 工作流區段)

`code.P01`～`code.P07` 均不掛載 `prepare` 預建檔鉤子（遵循延遲落盤，絕不在 `plan add code.full` 時預先倒出 7 個空殼檔案）；`code.research` 透過 `Composite@{param}` 參數向下廣播機制（如 `code.research@ipc_overhead`）與基座 `aw.research_frame`～`aw.research_conclude` 共享同一個 `@topic` 實例參數與 `R{NN}_{topic}.md` 報告載體：

```json
{
  "actions": {
    "code.P01": {
      "title": "需求規格轉譯",
      "refs": {
        "docs": ["skill://workflow-sop/references/code_p01_requirements.md"]
      },
      "outputs": [
        {
          "path": "P01_requirements_spec.md",
          "template": "template://P01_requirements_spec.tmpl.md",
          "description": "逐項推進寫獨立檔；連續推進寫入 P{XX}-{YY}_auto.md §1"
        }
      ],
      "gates": ["agents-workflow-coding.gate_p01"]
    },
    "code.P02": {
      "title": "架構設計與影響面盤點",
      "refs": {
        "docs": ["skill://workflow-sop/references/code_p02_architecture.md"]
      },
      "outputs": [
        {
          "path": "P02_architecture_plan.md",
          "template": "template://P02_architecture_plan.tmpl.md",
          "description": "逐項推進寫獨立檔並同步預排 P06_test_plan.md 草案；連續推進寫入 P{XX}-{YY}_auto.md §2"
        }
      ],
      "gates": ["agents-workflow-coding.gate_p02"]
    },
    "code.P03": {
      "title": "介面與例外契約規格",
      "refs": {
        "docs": ["skill://workflow-sop/references/code_p03_api_spec.md"]
      },
      "outputs": [
        {
          "path": "P03_api_spec.md",
          "template": "template://P03_api_spec.tmpl.md",
          "description": "逐項推進寫獨立檔；連續推進寫入 P{XX}-{YY}_auto.md §3（嚴守 Signature-Only 禁預貼實作碼）"
        }
      ],
      "gates": ["agents-workflow-coding.gate_p03"]
    },
    "code.P04": {
      "title": "實作步驟與文檔衝擊定稿",
      "refs": {
        "skills": ["testing-sop"],
        "docs": [
          "skill://workflow-sop/references/code_p04_plan.md",
          "standard://CodeQualityStandards.md"
        ]
      },
      "outputs": [
        {
          "path": "P04_implementation_plan.md",
          "template": "template://P04_implementation_plan.tmpl.md",
          "description": "逐項推進寫獨立檔並完成 P06 草案追溯對齊；連續推進寫入 P{XX}-{YY}_auto.md §4"
        }
      ],
      "gates": ["agents-workflow-coding.gate_p04"]
    },
    "code.P05": {
      "title": "任務實作與偏差紀錄",
      "refs": {
        "skills": ["testing-sop"],
        "docs": [
          "skill://workflow-sop/references/code_p05_task.md",
          "standard://CodeQualityStandards.md"
        ]
      },
      "outputs": [
        {
          "path": "P05_task.md",
          "template": "template://P05_task.tmpl.md",
          "description": "逐項推進寫獨立檔；連續推進寫入 P{XX}-{YY}_auto.md §5"
        }
      ],
      "gates": ["agents-workflow-coding.gate_p05"]
    },
    "code.P06": {
      "title": "自動化測試與實機驗收守門",
      "refs": {
        "skills": ["testing-sop"],
        "docs": [
          "skill://workflow-sop/references/code_p06_test.md",
          "standard://CodeQualityStandards.md"
        ]
      },
      "outputs": [
        {
          "path": "P06_test_plan.md",
          "template": "template://P06_test_plan.tmpl.md",
          "description": "獨立測試與驗收報告（§3 簽核欄未勾選時停駐 IN_PROGRESS，勾選 [測試通過] 或 [跳過/免測] 後過關）"
        }
      ],
      "gates": ["agents-workflow-coding.gate_p06"]
    },
    "code.P07": {
      "title": "完工總結與雙層文檔結案",
      "refs": {
        "skills": ["documentation"],
        "docs": ["skill://workflow-sop/references/code_p07_walkthrough.md"]
      },
      "outputs": [
        {
          "path": "P07_walkthrough.md",
          "template": "template://P07_walkthrough.tmpl.md",
          "description": "獨立結案總結報告與雙層文檔（docs/ 與 Docstrings）對齊結案"
        }
      ],
      "gates": ["agents-workflow-coding.gate_p07"]
    },
    "code.r_verify_api": {
      "title": "內外部實際 API 與既有源碼基線核實",
      "refs": {
        "docs": ["skill://research/references/code_research_guides.md"]
      },
      "outputs": [
        {
          "path": "R{NN}_{param}.md",
          "description": "於同主題 R{NN}_{topic}.md §2 補齊內部符號基線與外部真實 API 探測實證"
        }
      ],
      "gates": ["agents-workflow-coding.gate_r_verify_api"]
    },
    "code.r_impact": {
      "title": "架構相容性與呼叫端衝擊預檢",
      "refs": {
        "docs": ["skill://research/references/code_research_guides.md"]
      },
      "outputs": [
        {
          "path": "R{NN}_{param}.md",
          "description": "於同主題 R{NN}_{topic}.md §4 補齊模組依賴 DAG 與 Public API callers 爆炸半徑評估"
        }
      ],
      "gates": ["agents-workflow-coding.gate_r_impact"]
    }
  },
  "composites": {
    "code.full": {
      "title": "標準軟體研發工作流",
      "summary": "適用於涉及 Public API 新增／變更、跨模組新依賴、多類別正交結構設計或超過單步可控範圍之正式軟體研發",
      "chain": [
        "code.P01",
        "code.P02",
        "code.P03",
        "code.P04",
        "code.P05",
        "code.P06",
        "code.P07"
      ]
    },
    "code.research": {
      "title": "軟體技術與架構實證調研工作流",
      "summary": "繼承 aw.research 5 步通用認知骨架，並由頂層 wires 差量織入內外部真實 API 核實與架構呼叫端衝擊預檢",
      "chain": ["aw.research"]
    }
  },
  "wires": [
    {
      "node": "code.r_verify_api",
      "after": ["aw.research_evidence"],
      "before": ["aw.research_analyze"],
      "scope": ["code.research"]
    },
    {
      "node": "code.r_impact",
      "after": ["aw.research_challenge"],
      "before": ["aw.research_conclude"],
      "scope": ["code.research"]
    }
  ]
}
```

### 2.2 `code.research` 攤平後之 7 步認知與實證管線

當開發者或 `/research`、`/code-optimizer`、`/test-optimizer` 執行 `yscb aw plan new <slug> code.research@<topic>`（或 `plan add / insert code.research@<topic>`）時，內核將 `@<topic>` 向下廣播予所有無固定參數之葉節點，攤平為單一 `R{NN}_{topic}.md` 上的 7 個嚴格有序檢核點：

1. `aw.research_frame@{topic}` — `§1` 命題拆解與評估判準定錨（首步 `prepare_research` 自動掃描目錄分配 `R01_{topic}.md`、`R02_{topic}.md`）
2. `aw.research_evidence@{topic}` — `§2` 現況基線與第一手客觀取證（嚴禁在此步下結論）
3. **`code.r_verify_api@{topic}`** — `§2.2` **內外部實際 API 與源碼基線核實**（強制以 `ast / kdb` 核實內部既有符號與可復用資產，並實機探測外部套件／標準庫／OS 原語真實簽名與例外語意；選配沙盒微原型／Benchmark 數據置於 `poc/` 或 `bench_raw/` 等無 `changelog.md` 附件目錄，**調研期間嚴禁塗改生產源碼空間**）
4. `aw.research_analyze@{topic}` — `§3` 核心剖析與方案／模型權衡（對齊 `§1` 判準，禁湊稻草人陪跑方案）
5. `aw.research_challenge@{topic}` — `§4` 反方壓力測試與失效邊界審視（Devil's Advocate 反方拷問極端條件與翻盤閾值）
6. **`code.r_impact@{topic}`** — `§4.2` **架構相容性與呼叫端衝擊預檢**（以 `ast callers` 與依賴拓撲評估落地爆炸半徑，支撐後續選用 `aw.revision`、`code.full` 或拆母傘 `sub_XX` 之客觀判準）
7. `aw.research_conclude@{topic}` — `§5` 結論收斂與三大流轉出口裁決（未勾選出口裁決欄時回傳 `IN_PROGRESS` 停駐等待開發者拍板）

## 3. 9 支純唯讀 Python 門禁 `@task` 與雙模載體檢核契約

### 3.1 跨模組純 SDK 協作邊界（100% 符合 `Dev 2.0` 靜態隔離守門）

遵循 `Dev 2.0` 之 `CROSS_MODULE_SOURCE_IMPORT` 與 `SDK_PURITY` 規則，`agents-workflow-coding` **嚴禁直接匯入 `agents_workflow.*` 內部實作包**，一律透過 `yscb.agents_workflow.sdk` 公開門面協作：

- **純零 I/O 契約與純函式**：由 `yscb.agents_workflow.sdk` 匯出 `PlanGateRequest`、`PlanGateResult`、`PlanGateIssue`、`VerifyMarkdownInput`、`VerifyMarkdownOutput`、`AW_VERIFY_MARKDOWN_REF` 以及純標準庫輔助函式 `extract_active_requirement_ids()`（依序剝除 fenced code blocks、HTML 註解、`~~刪除線~~` 已降級項與行內反引號後提取 `FR-XX / EC-XX / NFR-XX`）。
- **Markdown CST 結構與模板對齊檢核服務**：透過 `ctx.call(AW_VERIFY_MARKDOWN_REF, VerifyMarkdownInput(...))` 委由基座以 `ast` 內建 `markdown` L0 解析器與 `template://*.tmpl.md` 比對不可變標頭、殘留 HTML 註解、動態佔位符、防否定詞誤判之章節標題（含 `< 50%` `QUICK_PATCH` vs. `>= 50%` `FULL_REWRITE` 分流提示）與按頂層 H2 章節統計之待辦 `- [ ]` 閉合度（`unchecked_by_section`）。

### 3.2 一般化雙模載體定位器（`P{NN}_*.md` 分檔 vs. `P{XX}-{YY}_auto.md` 區段合併防裂腦）

`code.P01`～`code.P05` 共用純唯讀載體解析邏輯 `_resolve_phase_carrier(ctx, req.plan_dir, phase_num)`（`phase_num` 為 `1..5`）：

1. 透過 `ctx.vfs.iter_entries(req.plan_dir, recursive=False)`（或 `ctx.vfs.glob(req.plan_dir, "*.md")`）掃描目錄下所有 `.md` 檔案，同時匹配兩類候選載體：
   - **獨立分檔**：檔名符合 `^P0{phase_num}_.+\.md$`（且非 `_auto.md` 結尾）；
   - **一般化連續推進合併檔**：檔名符合 `^P0([1-5])-0([2-5])_auto\.md$`，其中起始階段 `start_p = int(g1)`、結束階段 `end_p = int(g2)` 滿足 **`1 <= start_p < end_p <= 5`** 且 **`start_p <= phase_num <= end_p`**（非法反轉區間如 `P04-02_auto.md` 或越界 `P01-06_auto.md` 直接回報 `FAIL`）。
2. **三態載體裁決**：
   - **`len(matches) == 0`**：回傳 `PlanGateResult(status="NOT_STARTED")`（使貪婪推進平穩停駐於尚未動筆之階段，例如寫完 `P01-04_auto.md` 後自動停駐於 `[/] code.P05`）。
   - **`len(matches) >= 2`**：回傳 `PlanGateResult(status="FAIL", issues=(PlanGateIssue(..., category="CONFLICT", ...),))`（攔截同階段同時存在獨立分檔與涵蓋該階段之 `_auto.md`，或兩份重疊區間 `_auto.md` 之裂腦狀態）。
   - **`len(matches) == 1`**：若命中獨立分檔，對照 `template://P0{phase_num}_*.tmpl.md` 全檔章節檢核；若命中 `P0{start_p}-0{end_p}_auto.md`，對照 `template://PXX-YY_auto.tmpl.md` 中屬於 **`## {phase_num}.` 之 H2/H3 子樹**精準檢核（忽略不在 `start_p..end_p` 區間內之章節）。

### 3.3 9 支門禁 `@task` 檢核規則明細與核心實作契約

| `@task` 名稱 | 檢核標的與載體 | 通過（`PASS`）、停駐（`IN_PROGRESS` / `NOT_STARTED`）與阻斷（`FAIL`）判定準則 |
| :--- | :--- | :--- |
| **`gate_p01`** | `P01_*.md` 或 `P{XX}-{YY}_auto.md` `§1` | 檔案不存在回 `NOT_STARTED`；結構／佔位符違規或**提取不出任何有效 `FR-XX / EC-XX / NFR-XX` 需求 ID** 回 `FAIL`（`ID_MATRIX`）；合規回 `PASS` 並綁定 `files=(carrier_name,)`（供下游 `gate_p04 / gate_p06` 由 `ledger_steps` 跨形態溯源） |
| **`gate_p02`** | `P02_*.md`（+ 條件伴隨 `P06_test_plan.md`）或 `P{XX}-{YY}_auto.md` `§2` | 檢核架構與異動檔案表；**無旗標分步／連續自動適應**：若載體為**獨立分檔 `P02_*.md`**（代表開發者正逐項審查架構），強制要求目錄內已同步建立 `P06_test_plan.md` 測試草案（缺檔回 `FAIL [COMPANION]`，存在則回 `PASS` 並回報雙產物 `files=("P02_...", "P06_test_plan.md")`）；若載體為 **`P{XX}-{YY}_auto.md`**，免除預建空白 `P06` |
| **`gate_p03`** | `P03_*.md` 或 `P{XX}-{YY}_auto.md` `§3` | 檢核介面清單、方法型別簽名與錯誤／例外契約章節完整性與零佔位符 |
| **`gate_p04`** | `P04_*.md`（+ 條件對帳 `P06`）或 `P{XX}-{YY}_auto.md` `§4` | 檢核實作規劃、交叉驗證勾選與知識庫文檔衝擊表；若載體為**獨立分檔 `P04_*.md`**，同步左移執行 `P01 <-> P06_test_plan.md` 需求 ID 差集檢核（確保動刀前零孤兒需求） |
| **`gate_p05`** | `P05_*.md` 或 `P{XX}-{YY}_auto.md` `§5` | ① 若實作任務清單（`§1` 或 `_auto.md` `§5.1`）仍有未勾選 `- [ ]` → 回傳 **`IN_PROGRESS`**；② 全數 `- [x]` 後執行 **`BACKPROP` 偏差反向同步檢查**：分檔與合併模式統一採顯式結構化欄位校驗——偏差紀錄表凡含 `Major` 或 `Critical` 列，該列須明確標註 `已回寫`（例如 `已回寫 P02/P03` 或 `已回寫 §2/§3`），未標註即回 **`FAIL [BACKPROP]`** |
| **`gate_p06`** | `P06_test_plan.md`（對帳 `code.P01` 帳本綁定檔） | ① 缺檔回 `NOT_STARTED`；② 結構／佔位符違規、缺少 `FT-XX / ET-XX / RT-XX` 案例編號、`§2` 自動化測試結果為空或含未解決 `Failed`/`FAIL`、`§1`/`§2` 有未勾選項、或**對 `code.P01` 綁定檔存在未映射之孤兒 `FR/EC/NFR` ID（`TRACEABILITY`）** → 回傳 **`FAIL`**；③ 僅 `§3` 開發者實機／UX 驗收欄尚有未勾選 `- [ ]` → 回傳 **`IN_PROGRESS`**（`summary="自動化測試與追溯通過，待開發者驗收簽核"`）；④ `§3` 已勾選 `- [x]` 行明確記載 **`[測試通過]`** 或 **`[跳過/免測]`**（僅掃 `§3` 已勾選行，避開模板說明文誤判）→ 回傳 **`PASS`** |
| **`gate_p07`** | `P07_walkthrough.md` | 缺檔回 `NOT_STARTED`；檢核標準章節、佔位符清零與雙層文檔（`docs/` + Docstrings）交付檢核表全數 `- [x]` 閉合後回傳 `PASS`（不檢查根目錄 `CHANGELOG.md`） |
| **`gate_r_verify_api`** | 同 `@topic` 首步綁定之 `R{NN}_{topic}.md` `§2` | 由 `ledger_steps` 讀取 `aw.research_frame@{param}` 綁定之 `R{NN}_{topic}.md`；若 `§2` 尚未建立「內外部實際 API 與源碼基線核實」子節回 `NOT_STARTED`／`FAIL`，含實證內容且無佔位符回 `PASS` |
| **`gate_r_impact`** | 同 `@topic` 首步綁定之 `R{NN}_{topic}.md` `§4` | 由 `ledger_steps` 讀取同 `@param` 之 `R{NN}_{topic}.md`；若 `§4` 尚未建立「架構相容性與呼叫端衝擊預檢」子節回 `NOT_STARTED`／`FAIL`，含衝擊評估且無佔位符回 `PASS` |

```python
from __future__ import annotations

import re
from typing import Final

from core.surface.sdk import Module, SemanticUri, TaskContext, task
from yscb.agents_workflow.sdk import (
    AW_VERIFY_MARKDOWN_REF,
    PlanGateIssue,
    PlanGateRequest,
    PlanGateResult,
    VerifyMarkdownInput,
    extract_active_requirement_ids,
)

_TEST_CASE_ID_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:FT|ET|RT)-\d{2,}\b")
_SEC2_FAILED_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:Failed|FAIL)\b")
_CHECKED_UX_VERDICT_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*[-*]\s+\[[xX]\].*\[(?:測試通過|跳過/免測)\]",
    re.MULTILINE,
)


class AgentsWorkflowCodingModule(Module):
    """agents-workflow-coding 2.0 軟體研發節點門禁提供模組。"""

    id = "agents-workflow-coding"
    config_type = AwCodingConfig

    @task(name="gate_p06", summary="Verify P06 test matrix, 1:1 requirement traceability, and explicit UX sign-off.")
    def gate_p06(self, ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
        test_uri = req.plan_dir.join("P06_test_plan.md")
        if not ctx.vfs.exists(test_uri):
            return PlanGateResult(status="NOT_STARTED")

        md_outcome = ctx.call(
            AW_VERIFY_MARKDOWN_REF,
            VerifyMarkdownInput(
                file_uri=test_uri,
                template_uri=SemanticUri("template", "P06_test_plan.tmpl.md"),
                is_sub_plan=req.plan_dir.rel_path.rsplit("/", 1)[-1].startswith("sub_"),
            ),
        )
        if not md_outcome.ok or md_outcome.value is None:
            err_msg = md_outcome.error.message if md_outcome.error else "Markdown verification failed."
            return PlanGateResult(
                status="FAIL",
                files=("P06_test_plan.md",),
                issues=(PlanGateIssue(file="P06_test_plan.md", category="VERIFY_ERROR", message=err_msg, fix_hint="請檢查模板與檔案格式。"),),
            )
        md_out = md_outcome.value
        if md_out.issues:
            return PlanGateResult(status="FAIL", files=("P06_test_plan.md",), issues=md_out.issues)

        test_text = ctx.vfs.read_text(test_uri)
        if not _TEST_CASE_ID_RE.search(test_text):
            return PlanGateResult(
                status="FAIL",
                files=("P06_test_plan.md",),
                issues=(
                    PlanGateIssue(
                        file="P06_test_plan.md",
                        category="ID_MATRIX",
                        message="測試計畫缺少具備 'FT-XX'、'ET-XX' 或 'RT-XX' 編號之自動化測試案例。",
                        fix_hint="請於 'P06_test_plan.md' §1 補齊對應需求之 FT/ET/RT 測試案例列。",
                    ),
                ),
            )

        sec2_text = md_out.section_bodies.get("2", "").strip()
        if not sec2_text or _SEC2_FAILED_RE.search(sec2_text):
            return PlanGateResult(
                status="FAIL",
                files=("P06_test_plan.md",),
                issues=(
                    PlanGateIssue(
                        file="P06_test_plan.md",
                        category="TEST_EXECUTION",
                        message="§2 自動化測試實測紀錄為空或包含未解決之 Failed/FAIL 結果。",
                        fix_hint="請於 'P06_test_plan.md' §2 補齊全綠自動化測試實測紀錄。",
                    ),
                ),
            )

        p01_files = next((s.files for s in req.ledger_steps if s.action_id == "code.P01"), ())
        if p01_files:
            p01_text = ctx.vfs.read_text(req.plan_dir.join(p01_files[0]))
            missing_ids = sorted(extract_active_requirement_ids(p01_text) - extract_active_requirement_ids(test_text))
            if missing_ids:
                joined = ", ".join(missing_ids)
                return PlanGateResult(
                    status="FAIL",
                    files=("P06_test_plan.md",),
                    issues=(
                        PlanGateIssue(
                            file="P06_test_plan.md",
                            category="TRACEABILITY",
                            message=f"需求規格 '{p01_files[0]}' 中之需求 ID 未於測試計畫映射：{joined}。",
                            fix_hint=f"請於 'P06_test_plan.md' §1 補齊涵蓋 {joined} 之測試案例。",
                        ),
                    ),
                )

        non_s3_unchecked = sum(cnt for sec_k, cnt in md_out.unchecked_by_section.items() if sec_k != "3")
        if non_s3_unchecked > 0:
            return PlanGateResult(
                status="FAIL",
                files=("P06_test_plan.md",),
                issues=(
                    PlanGateIssue(
                        file="P06_test_plan.md",
                        category="UNCHECKED_ITEM",
                        message=f"§1/§2 尚有 {non_s3_unchecked} 筆未勾選之測試核對項。",
                        fix_hint="請先完成並勾選 'P06_test_plan.md' §1 與 §2 全部測試項。",
                    ),
                ),
            )

        if md_out.unchecked_by_section.get("3", 0) > 0:
            return PlanGateResult(
                status="IN_PROGRESS",
                summary="自動化測試與追溯通過，待開發者驗收簽核",
                files=("P06_test_plan.md",),
            )

        sec3_text = md_out.section_bodies.get("3", "")
        if not _CHECKED_UX_VERDICT_RE.search(sec3_text):
            return PlanGateResult(
                status="FAIL",
                files=("P06_test_plan.md",),
                issues=(
                    PlanGateIssue(
                        file="P06_test_plan.md",
                        category="UX_VERDICT",
                        message="§3 開發者驗收簽核已勾選，但未於已勾選行明確標註 '[測試通過]' 或 '[跳過/免測]' 二元結果。",
                        fix_hint="請於 'P06_test_plan.md' §3 已勾選行明確填寫 '[測試通過]' 或 '[跳過/免測]'，嚴禁籠統標記。",
                    ),
                ),
            )

        return PlanGateResult(
            status="PASS",
            summary="自動化測試與實機驗收守門",
            files=("P06_test_plan.md",),
        )
```

## 4. 技能、中央規範、模板與跨模組插槽注入全景契約 (`Packaging Contributions`)

### 4.1 自有技能組（3 顆高純度軟體技能：1 被動 + 2 對稱 `B-Strict` 主動重構）

1. **`testing-sop`（軌跡 A 輕量被動環境攔截技能，控制在 ~60 行）**：
   - **正向觸發邊界**：於 `tests/` 撰寫或修改自動化測試代碼、規劃測試歸戶與執行 `code.P06` 回歸守門前自動攔截（即便未開立計畫、單純修改測試檔亦自動生效）。
   - **核心內容**：專注「六大自動化測試鐵律」（① 子系統 1:1 歸戶 `test_<subsystem>.*`，嚴禁以單次計畫名或 Bug ID 新建碎片測試檔；② 實質副作用與正負雙向異常攔截斷言，禁 Mock 待測本體與空殼斷言；③ 呼叫真實管線產出驗證取代靜態 grep Markdown 文檔；④ 零歷史墓碑斷言與棄用測試同步清理；⑤ 100% 沙盒狀態隔離與 `tearDown / try...finally` 零工作區殘留；⑥ 零跨層反向耦合上層選配業務模組）＋ `P06` 四項衛生自檢清單 ＋ `@{slot}("TESTING_SOP_STANDARDS")` 宿主專案測試指令注入錨點。
2. **`/code-optimizer`（軌跡 `B-Strict` 純斜線鎖定技能）**：
   - **核心流程**：專門針對既有業務生產源碼執行「步驟 1 前置三維度定錨（包含式範圍 `File / Module / Project` × 生命週期 `Mode A 收斂期 / Mode B 維護期` × 代理執行軌道，軌道選項依 `agents-workflow-coding:subagents` 條件編譯）→ 步驟 2 原生立項執行 **`code.research`** 產出 `R01_code_optimization_audit.md`（遵循 `CodeQualityStandards.md` `D1~D5` 診斷與死代碼 `callers + search` 雙重查證）→ 步驟 3 停駐於 `aw.research_conclude` 呈遞三大流轉出口裁決卡 → 步驟 4 拍板出口 ① 後原地 `plan add aw.revision`（單步百行內無 API 變更）或 `plan add code.full`（或開母傘 `sub_XX`）執行 `S1~S6` 行為無損重構、回歸驗證與 Before/After 量化對照」（尾部預留 `@{slot}("CODE_OPTIMIZER_STANDARDS")`）。
3. **`/test-optimizer`（新增拆分，軌跡 `B-Strict` 純斜線鎖定技能）**：
   - **核心流程**：與 `/code-optimizer` 1:1 對稱，承接原 1.x `test_suite_audit_and_purification.md` 之重型專項手術——針對既有 `tests/` 目錄執行「步驟 1 範圍與執行軌道定錨 → 步驟 2 原生立項執行 **`code.research`** 掃描六大測試病灶（`T-01` 空殼寬容斷言、`T-02` 計畫名碎片檔與重複 Setup、`T-03` 歷史墓碑、`T-04` 跨層反向耦合與靜態文檔 grep、`T-05` 工作區狀態污染、`T-06` 負向邊界漏測）並產出 `R01_test_suite_purification_audit.md`（含**現有測試檔 → 目標 `test_<subsystem>.*` 1:1 歸戶映射表**）→ 步驟 3 停駐於 `aw.research_conclude` 等待開發者確認歸戶與刪除清單 → 步驟 4 原地升級執行檔案級歸戶＋同 API 方法級內聚整併、刪除碎片檔與全綠零殘留回歸」（尾部預留 `@{slot}("TEST_OPTIMIZER_STANDARDS")`）。

### 4.2 中央規範（1 份）與研發模板（8 份）

- **`standard://CodeQualityStandards.md`**：無損保留防過度設計四大紅線（100% 行為與錯誤語意等價、禁教條設計模式、禁碎紙機奈米函式與行數湊數拆檔、自我解釋優先且**嚴禁於生產代碼註解或 Docstring 留存 `FR/EC/DR/REV/D1/S1` 等計畫／審計工單編號**）、`D1~D5` 品質維度與 `S1~S6` 無損重構法則（含 `S2` 零殘留 1 行轉發殼、`S3` 20% 邊界不變量保護與 `S6` 三大免拆守門）。
- **8 份 `template://*.tmpl.md` 模板（全面遵循第零公理，頂部僅留不可變元資料與 `> 狀態帳本：[changelog.md](./changelog.md)`）**：
  1. `P01_requirements_spec.tmpl.md`
  2. `P02_architecture_plan.tmpl.md`
  3. `P03_api_spec.tmpl.md`
  4. `P04_implementation_plan.tmpl.md`
  5. `P05_task.tmpl.md`
  6. `P06_test_plan.tmpl.md`（`§3` 內建 `- [ ] 開發者驗收簽核：[Pending — 待確認為 [測試通過] 或 [跳過/免測]]`）
  7. `P07_walkthrough.tmpl.md`
  8. **`PXX-YY_auto.tmpl.md`**（一般化區段合併模板，涵蓋 `## 1. (P01)`～`## 5. (P05)`，供連續推進區間 `XX..YY` 按需擷取對應章節落盤）

### 4.3 跨模組掛載之 7 份單階段工程契約（`workflow-sop/references/code_p01..07_*.md`）

7 份參考檔透過 `skills["workflow-sop"].references` 掛載，各檔移除 1.x 可變標頭教學與單步強制 `End Turn` 樣板（控制在 45～75 行純乾貨），並各預留 `CODE_P01_GUIDES`～`CODE_P07_GUIDES` 供宿主專案精準注入階段特化規範：

1. **`code_p01_requirements.md`**：1:1 轉譯已確認之 `DR-XX` 決策（嚴禁私自夾帶未授權功能 Scope Creep），編列具備客觀驗收條件之 `FR-XX`、異常與並發防禦之 `EC-XX` 及量化約束之 `NFR-XX`。
2. **`code_p02_architecture.md`**：單向 DAG 組件邊界設計、**破壞性公開簽名變更強制執行 `ast callers <Symbol>` 全空間靜態盤點守門**、Mermaid 括號引號防呆；於逐項分步模式下同步依據 `P01` ID 初始化 `P06_test_plan.md` 測試案例草案。
3. **`code_p03_api_spec.md`**：公開介面完整型別簽名、Pre/Post-conditions 與顯式例外契約（禁吞錯）、Bottom-Up 實作依賴拓撲，以及 **`Signature-Only` 鐵律（嚴禁於規格檔預先貼入函式內部實作程式碼消耗雙倍 Token）**。
4. **`code_p04_plan.md`**：逐檔異動規劃、雙層文檔衝擊盤點（`docs/<Category>/` 與 Public API Docstrings）、分步模式下 `P06` 測試案例左移對齊，以及**動刀前跨產物與憲法合規分析守門（`Pre-Code Constitutional Analyze Gate`：核對 `[DR-XX]` 零漏接、排除邊界零偷渡、既有組件零重造輪子、符合 `AGENTS.md` 與 `CodeQualityStandards.md`；依 `agents-workflow-coding:subagents` 自動分流盲審子代理或主代理內聯自檢）**。
5. **`code_p05_task.md`**：源碼空間唯一 SSOT、Public API Docstring 保護與 Why-Driven 動機註解、遵循 `CodeQualityStandards.md` 與 `testing-sop`、依正交職責影響範圍啟動知情實作 Subagent（`subagents="auto"` 時，禁設死板行數門檻），以及**實作偏差三級處置矩陣**（`Critical` 強制停手 `plan insert aw.discuss@{topic}`；`Major` 當輪請示確認並同步反向回寫前置規格；`Minor` 登記偏差表）。
6. **`code_p06_test.md`**：子系統全量回歸全綠守門、增量 `git diff` 微觀無損收斂（消除新增 `S2` 1 行轉發殼、`S3` 重複、`S4` 深層巢狀與工單編號註解）、連續 2 次修復失敗強制停手轉 `/discuss` 5-Whys 歸因、**呈交人類前 `Pillar 3 Pre-UX` 唯讀冷眼盲審**（僅抓敷衍修補／測試反模式／結構紅線、需求契約遺漏、Docstring 遺漏三類硬傷），以及 `§3` 二元驗收簽核（單案預設留 `- [ ] Pending` 停駐；母傘顯式批次免測預授權時合法標記 `- [x] [跳過/免測]` 直通；若反饋轉向單步小微調則引導先 `P07` 結案再 `plan add aw.revision`）。
7. **`code_p07_walkthrough.md`**：對照 `P04` 文檔衝擊盤點完成雙層文檔交付（中觀 `docs/` 優先更新 `README / [topic].md` 並嚴守 `DESIGN_NOTES.md` 防膨脹公理 ＋ 微觀 Public API Docstrings；不內建全域 `project://CHANGELOG.md` 強制同步，外部專案若需發版日誌可透過 `CODE_P07_GUIDES` 插槽自訂），若 `P06` 驗收期間曾跨模組／跨類別改碼則觸發條件式二度盲審，最後產出 `P07_walkthrough.md` 與推薦 Conventional Commit 訊息（嚴禁未獲指示擅自執行升版發布或 `plan archive`）。

### 4.4 對基座通用擴充插槽（`inserts`）之注入總表

| 目標基座插槽 Token | 宿主檔案位置 | `agents-workflow-coding` 注入之軟體工程片段職責 |
| :--- | :--- | :--- |
| **`WORKFLOW_PLAN_TYPES`** | `workflow-sop/SKILL.md` | 注入 `code.full` 標準軟體研發工作流選型列，以及 `./references/code_p01..07_*.md` 單層階段導航索引（同時通過 `compile` 孤兒 `reference` 守門） |
| **`WORKFLOW_DISCUSS_GUIDES`** | `workflow-sop/references/discuss.md` | 注入條件式**「軟體架構五軸防放水紅隊探針」**（`ast/kdb` 既有組件查重複用、預設值跨期狀態污染、生命週期與 Teardown 冪等性、全局座標／時鐘／ID 不變量、顯式排除邊界）與跨模組根因盲眼探索委派指引 |
| **`WORKFLOW_REVISION_GUIDES`** | `workflow-sop/references/revision.md` | 注入條件式**「軟體快速迭代四門禁與升級熔斷線」**（限單步可控且原則 `<= 100 LOC`、0 Public API 變更、0 跨模組新依賴，越界立即 `plan add code.full`；動碼必守 `CodeQualityStandards.md` 與 `testing-sop` 六大鐵律，並於 `### [REV-0N]` 驗證欄留存回歸測試實測紀錄） |
| **`NEW_PLAN_PREFLIGHT_CHECKS`** | `new-plan/SKILL.md` | 注入立項前 `ast / kdb` 既有符號查重防重造輪子，以及公開 API／跨模組依賴影響預判 |
| **`NEW_PLAN_ROUTING_RULES`** | `new-plan/SKILL.md` | 注入軟體變更二元選軌細則（明確單步百行內無公開契約變更直接 `aw.revision`；涉及公開契約、跨模依賴或多類別設計走 `aw.discuss` → `code.full`） |
| **`AUTO_DOMAIN_RULES`** | `auto/SKILL.md` | 注入跨越 `code.P01~P05` 相鄰區間時之 **`P{XX}-{YY}_auto.md` 區段合併規則**、**兩階段 JIT 讀模板即落盤**（防 Compaction 洗掉結構記憶，同視窗跨 `sub_XX` 免重讀模板快取復用）、動刀前與 Pre-UX 雙盲審，以及母傘批次免測預授權直通 `P07` 協定 |
| **`RESEARCH_TYPES`** | `research/SKILL.md` | 於二級調研路由表注入 **`code.research`**（並附掛 `skill://research/references/code_research_guides.md` 說明 `code.r_verify_api` 與 `code.r_impact` 實證要求），同時劃清存量代碼／測試專項體檢轉介 `/code-optimizer` 與 `/test-optimizer` 之邊界 |
| **`DOCUMENTATION_DOMAIN_GUIDES`** | `documentation/SKILL.md` | 注入微觀層 Public API Docstring 與 Why-Driven 動機註解契約、禁止於 `docs/` 複製貼上大段源碼實作，以及軟體中觀專題手冊 5 大動態機制情境 |
| **`AGENTS_SKILL_ROUTING`** | `AgentsStandards.md` | 注入 `testing-sop`（撰寫或修改 `tests/` 與執行測試回歸守門前強制觸發）條件路由列 |
| **`HOW_TO_YSCB_MODULES`** | `how-to-yscb/SKILL.md` | 注入軟體研發二元選軌（`aw.revision` vs. `code.full` + `/auto`）、`code.research`、`/code-optimizer` 與 `/test-optimizer` 黃金指令組合拳速查卡 |
| **`HOW_TO_CONFIG_MODULES`** | `how-to-config-yscb/SKILL.md` | 注入 `TESTING_SOP_STANDARDS`（`testing_guide.md`）配置檢查與 `agents-workflow-coding:subagents`（`off / manual / auto`）團隊／個人配額分流體檢項 |
