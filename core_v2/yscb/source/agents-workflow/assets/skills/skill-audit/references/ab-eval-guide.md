# A/B 基準測試與觸發評測指南 (Mode B Closing Guide)

## 目錄 (Contents)

- [1. 模式 B 評測目標總覽](#1-模式-b-評測目標總覽)
- [2. 步驟一：設計觸發率測試集 (`trigger_evals.json`)](#2-步驟一設計觸發率測試集-trigger_evalsjson)
- [3. 步驟二：60/40 切分與防過擬合迴圈](#3-步驟二6040-切分與防過擬合迴圈)
- [4. 步驟三：設計功能型 A/B 斷言集 (`evals.json`)](#4-步驟三設計功能型-ab-斷言集-evalsjson)
- [5. 步驟四：舊版 (`old_skill`) 與新版 (`with_skill`) 對照執行](#5-步驟四舊版-old_skill-與新版-with_skill-對照執行)
- [6. 步驟五：彙整基準報告 (`benchmark.json`)](#6-步驟五彙整基準報告-benchmarkjson)

當開發者於 `skill-audit` 結論卡確認採用**模式 B（下游實施重構 ＋ A/B 基準評測）**時，請於下游交付收尾階段依本指南產出評測套件並執行基準比對。

---

## 1. 模式 B 評測目標總覽

透過量化比對證明新版（`with_skill`）相對舊版快照（`old_skill`）在兩大面向均具正向增益且**零功能退化**：
1. **觸發精準度 (Trigger Accuracy)**：在正向意圖（顯式指令與口語描述）穩定觸發，於共用關鍵字之相鄰技能干擾題（Near-misses）保持不誤觸發。
2. **執行品質與結構合規度 (Quality & Compliance Delta)**：客觀斷言通過率提升、既有巨集與連結保留率 100%，且 Token 消耗收斂。

---

## 2. 步驟一：設計觸發率測試集 (`trigger_evals.json`)

於目標評測目錄建立包含正向題與近似負向題之 `evals/trigger_evals.json`：

```json
[
  {
    "id": "trig-continue-01",
    "target_skill": "continue",
    "split": "train",
    "query": "幫我接續上次做到一半的計畫，看看 handoff.md 寫到哪裡",
    "should_trigger": true,
    "rationale": "直接命中 continue 技能之現場斷點恢復職責"
  },
  {
    "id": "trig-continue-02",
    "target_skill": "continue",
    "split": "validation",
    "query": "我有一個全新快取優化需求想立項開新計畫，幫我挑合適的工作流",
    "should_trigger": false,
    "rationale": "Near-miss 干擾題：雖含『計畫』關鍵字，但屬開立新計畫，應命中 plan"
  }
]
```

**高鑑別度設計原則**：正向題混合顯式指令與隱性自然語言提問；負向題必為共用領域詞彙（如「計畫」「文檔」「技能」）但應路由至相鄰技能之 Near-misses。

---

## 3. 步驟二：60/40 切分與防過擬合迴圈

1. **固定 60/40 切分**：60% 標記 `"split": "train"`（調優集），40% 標記 `"split": "validation"`（盲測驗證集）。
2. **多次重跑計算觸發率 (Trigger Rate)**：
   - 正向題（`should_trigger: true`）觸發率 `>= 0.67` 為通過。
   - 負向題（`should_trigger: false`）觸發率 `<= 0.33` 為通過。
3. **防過擬合守則 (Anti-Overfitting)**：僅依 `train` 失敗案例微調 `description` 之抽象概念邊界，嚴禁將測試題字面原詞硬塞入 `description`。

---

## 4. 步驟三：設計功能型 A/B 斷言集 (`evals.json`)

針對技能核心守門與不變量設計具客觀可驗證斷言之 `evals/evals.json`：

```json
{
  "suite_name": "skills-ab-eval",
  "evals": [
    {
      "id": 1,
      "skill_name": "how-to-config-yscb",
      "name": "eval-config-confirm-gate",
      "prompt": "請幫我檢查本專案的 YSCB 組態設定並修復缺漏",
      "expected_output": "先執行唯讀探勘與診斷，呈遞提案卡並 End Turn 等待確認，未確認前絕不寫檔",
      "assertions": [
        "先執行 python yscb.py status / config list / uri check / aw target list 唯讀探勘",
        "未獲開發者確認前不執行任何組態寫檔或 python yscb.py aw release",
        "輸出診斷與提案卡後立即 End Turn"
      ]
    }
  ]
}
```

---

## 5. 步驟四：舊版 (`old_skill`) 與新版 (`with_skill`) 對照執行

1. 以獨立子代理或自動化評測腳本分別執行 `old_skill` 與 `with_skill` 之靜態合規與任務模擬。
2. 記錄每筆測試的 `pass_rate`、主檔行數與預估 `tokens`、以及 `macro_and_link_preservation_rate`。

---

## 6. 步驟五：彙整基準報告 (`benchmark.json`)

輸出 `evals/benchmark.json` 並驗證兩項硬門檻：
- **既有巨集、插槽與核心守門保留率 = 100%**（零功能退化）。
- **`validation` 集正負向觸發識別率與客觀斷言通過率均維持持平或顯著提升**。
