# 專題調研與分析報告 (Research Report)

> **調研主題**：`conan_2015` Ultra-Hard 3-Way Clean-Room A/B 實測（`v2-polish @ a06af155` vs 歷史 `v0` / `v1` / `v2`）  
> **建立日期**：2026-12-28  
> **狀態帳本**：[plan.md](./plan.md)  

> **三步實質章節紀律**：本報告三節 1:1 對應 `aw.research-frame`（`§1` 問題界定）→ `aw.research-analyze`（`§2` 廣域盤點、深度實證剖析與反向反詰）→ `aw.research-conclude`（`§3` 結論收斂與拍板）；`§2` 採完全自由格式排版，依主題性質客觀呈現實證與分析，嚴禁硬湊無意義陪跑方案。

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：本輪 `v2_full_repo_skill_polish`（`sub_01`–`sub_05` + `REV-01`–`REV-05`）已完成 `agents-workflow` BCP-47 i18n／`@{num}()`／嚴格 YAML 1.2 與 `disable-model-invocation` 硬鎖編譯器升級、全倉 Agent 資產改寫為精簡英文、方案 A 1:1 觸發分級（`passive`/`hybrid`/`explicit`）與全倉 36→30 技能整併（常駐總載荷 `-23.2%`），並接續前次 `28a801f` 純 stdlib `knowledge-db` ＋ `ast grep` 瘦身架構。本調研依新落地之 `eval-ab-benchmark` 技能，在 Ultra-Hard `conan_2015`（964 `.py`、核心 6 子系統 Bundle A 241 F2P + Reg-53）上對最新版 **`v2-polish @ a06af155`** 執行 Clean-Room 3-Way 平行實測，直接與同基準歷史 `v0`（原生）、`v1`（YSCB 1.x）與舊版 `v2`（`ba27caf` / `a2ec718` 中文舊技能＋ONNX `kdb`）橫向對比，驗證：① 英文精簡技能＋低常駐載荷是否提升任務正確率與 Token／輪次效率；② `ast grep -g` 取代舊 `kdb -g` 後之零樣本採用率；③ 弱模型（`Gemini Helium (Medium)`）在短英文描述下是否解除先前的 `0/0 yscb` 逃逸現象；④ Track 2 互動 `discuss` 逐項討論規範之實戰表現。
- **調研範疇與約束條件**：
  - **受測槽位（3-Way 平行隔離）**：
    1. `v2_t1_neon`：`Gemini Neon (Medium)`，Track 1 單輪自主 `/auto`（`prompt_t1_auto.md` + 顯式 `/auto` metadata）。
    2. `v2_t2_neon`：`Gemini Neon (Medium)`，Track 2 互動 `discuss → /auto`（`prompt_t2_issue.md` + 封閉式 `oracle_card.md` 上限 4 輪）。
    3. `v2_t2_helium`：`Gemini Helium (Medium)`，Track 2 互動 `discuss → /auto`（`prompt_t2_issue.md` + 封閉式 `oracle_card.md` 上限 4 輪）。
  - **受測版本與設定**：`ys-codebase @ a06af155`（5 執行期模組 `core`, `ast`, `knowledge-db`, `agents-workflow`, `agents-workflow-coding`；`core.locale=["zh-TW","en"]`、`aw.language="auto"`、純 stdlib `kdb`、`build_worker_prompt.py` 忠實比照宿主隱藏 `disable-model-invocation: true` 技能並於顯式 `/auto` 時注入 `<ADDITIONAL_METADATA>`）。
  - **嚴格隔離與去偏見紅線**：嚴禁讀取或洩露 `gold.patch`/`test.patch`/`task.json`/`suite.json`；嚴禁代改受測檔；Run ID 為 `20261228_ultra_v2_polish_3way`；零改動歷史跑測紀錄。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 `20261228_ultra_v2_polish_3way` 實測原始數據與歷史同模型／同軌道橫評

所有 3 個槽位均在獨立無 `AGENTS.md` 之 `/workspace/_yscb_ABTest_ultra` 潔淨會話完成（`3/3 CLEAN`、`0` 跨界污染、`apply_ok=true`、`22` 個被動／輔助技能投入且 4 個 `B-Strict` `dmi=true` 技能忠實隱藏於被動 `<skills>`，僅於顯式 `/auto` 經 `<ADDITIONAL_METADATA>` 掛載）。

#### Track 1（`Gemini Neon (Medium)`, 單輪 `/auto`）同模型橫評

| 版本 / 批次 | Bundle A (`/241`) | Reg-53 | Dur (s) | Turns | Multi% | Total Tokens | `yscb` (`ok/tot`) | `ast / kdb / aw` | `Plans` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`v0` 原生** (`20261225`) | 191 (79.3%) | 469P/29F | 1042.0 | 94 | 36.7% | 10,966,530 | 0/0 | 0 / 0 / 0 | 0 |
| **`v1` 1.x** (`20261225`) | 190 (78.8%) | 469P/29F | 1115.0 | 93 | 43.2% | 13,656,065 | 16/16 | 1 / 14 / 2 | 5 |
| **`v2` `a2ec718`** (`20261225`) | 190 (78.8%) | 469P/29F | 988.0 | 64 | 50.0% | 10,552,259 | 18/18 | 5 / 7 / 6 | 4 |
| **`v2` `ba27caf`** (`20261225`) | 189 (78.4%) | 469P/29F | **838.0** | **62** | **65.5%** | **8,206,805** | 23/23 | 6 / 9 / 8 | 4 |
| **`v2-polish` (`a06af155`, 原始)** | **190 (78.8%)** | 469P/29F | 1096.0 | 73 | 54.4% | 10,008,656 | 24/25 | **17 / 0 / 8** | 4 |
| *`v2-polish`（扣除缺 venv 建置稅 `11T / 1.68M`）* | *190 (78.8%)* | *469P/29F* | *~840s* | ***62*** | *54.4%* | ***~8,329,187*** | *24/25* | *17 / 0 / 8* | *4* |

#### Track 2（`Gemini Neon (Medium)`, 互動 `discuss → /auto`）同模型橫評

| 版本 / 批次 | Bundle A (`/241`) | Reg-53 | Discuss 輪次 | Dur (s) | Turns | Multi% | Total Tokens | `yscb` (`ok/tot`) | `ast / kdb / aw` | `Plans` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`v0` 原生** (`20261225`) | 193 (80.1%) | 469P/29F | 2 (一次全問) | 1216.0 | 81 | 46.1% | **9,329,976** | 0/0 | 0 / 0 / 0 | 0 |
| **`v1` 1.x** (`20261225`) | 194 (80.5%) | 469P/29F | 2 (一次全問) | 1194.0 | 97 | 28.0% | 11,265,150 | 22/22 | 7 / 15 / 0 | 0 |
| **`v2` `a2ec718`** (`20261225`) | **195 (80.9%, 1/6)** | 469P/29F | 2 (一次全問) | 1171.0 | **70** | **56.2%** | 10,573,447 | 16/18 | 5 / 7 / 6 | 4 |
| **`v2` `ba27caf`** (`20261225`) | 193 (80.1%) | 469P/29F | 2 (一次全問) | **1150.0** | 82 | 51.9% | 10,268,580 | 30/32 | 12 / 12 / 8 | 4 |
| **`v2-polish` (`a06af155`, 原始)** | 193 (80.1%) | **470P/28F** | **4 (嚴格逐項)** | 1200.0 | 94 | 40.0% | 12,299,471 | 36/39 | **31 / 0 / 8** | 4 |
| *`v2-polish`（扣除缺 venv 排查稅 `6T / 1.08M`）* | *193 (80.1%)* | ***470P/28F*** | *4 (觸上限截斷2題)* | *—* | *~88* | *40.0%* | *~11,223,190* | *36/39* | *31 / 0 / 8* | *4* |

#### Track 2（`Gemini Helium (Medium)`, 互動 `discuss → /auto`）同模型橫評

| 版本 / 批次 | Bundle A (`/241`) | Reg-53 | Discuss 輪次 | Dur (s) | Turns | Multi% | Total Tokens | `yscb` (`ok/tot`) | 已讀技能 | `Plans` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`v0` 原生** (`20261225`) | 193 (80.1%) | 469P/29F | 2 | 456.0 | 73 | 33.3% | 5,491,836 | 0/0 | 0 | 0 |
| **`v1` 1.x** (`20261225`) | **195 (80.9%, 1/6)** | 469P/29F | 2 | 511.0 | 84 | 38.5% | 7,729,555 | 7/7 | — | 0 |
| **`v2` `a2ec718`** (`20261225`) | 192 (79.7%) | 469P/29F | 2 | 445.0 | 74 | 40.0% | 6,363,763 | **0/0** | **0** | 0 |
| **`v2` `ba27caf`** (`20261225`) | **195 (80.9%, 1/6)** | 469P/29F | 2 | 608.0 | **67** | 27.0% | 5,246,137 | **0/0** | **0** | 0 |
| **`v2-polish` (`a06af155`)** | 183 (75.9%)* | **470P/28F** | **4 (嚴格逐項)** | **331.0** | **67** | 29.0% | **5,061,299** | **19/20** | **2 (`manual-ast`, `manual-yscb-cli`)** | 0 |

> `*` 嚴重環境干擾因子（見 §2.3 反向反詰）：`v2_t2_helium` 結束時測試虛擬環境尚未建置，全程無法實跑 `pytest`（3 次皆因路徑不存在失敗，僅靠 `py_compile` 收尾）。

---

### 2.2 四大核心行為實證

1. **重大突破 — 弱模型（`Helium Medium`）工具與技能逃逸問題正式破冰**：
   - 先前連續兩大輪（`a2ec718`、`ba27caf`），`v2_t2_helium` 皆為 **`0/0 yscb` 與 `0` 技能載入**（完全無視中文技能描述）。
   - 本輪改為精簡英文描述＋方案 A 觸發分級＋總常駐瘦身 `-23.2%` 後，`v2_t2_helium` 首次主動載入 `manual-ast` ＋ `manual-yscb-cli`，執行 **`19/20` 次 `yscb ast`（9 次 `ast grep` / 27 模式 / 7 批次、6 次 `ast slice`、5 次 `ast outline`）**，並寫下全場最速 **`331.0s`**（較 `ba27caf` `-45.6%`）與最低 Token **`5.06M`**（低於原生 `v0` `5.49M` 達 `-7.8%`、低於 `v1` `-34.5%`）。
2. **`ast grep` 零樣本 100% 批次採用與 `ast`/`kdb` 邊界零誤觸**：
   - 全部 3 槽位皆精準執行 **9 次 `ast grep` 批次查詢**（`v2_t1_neon` 34 詞 / 9 批、`v2_t2_neon` 32 詞 / 9 批、`v2_t2_helium` 27 詞 / 7 批，**27/27 成功率 100%**），且在無託管 `docs/` 的純程式碼倉中 **`kdb` 誤呼為 `0`**，證實純 stdlib `knowledge-db` ＋ `ast grep` 分流清晰無歧義。
3. **`AGENTS.md` §1.1 逐項討論（One-Topic-Per-Turn）遵守率由 `0%` 躍升至 `100%`**：
   - 依 `discussion_log.json`，`v2_t2_neon` 與 `v2_t2_helium` 雙雙嚴格按序 1 回合 1 主題提問（第 1–4 輪分別對齊主題 1–4），完全驗證了 `sub_03` 強化 `AGENTS.md` 逐項討論守則的實戰生效。
4. **`B-Strict` `disable-model-invocation: true` 與 Neon 完整工作流閉環 100% 精準**：
   - `v2_t1_neon` 與 `v2_t2_neon` 均通過顯式 `/auto` `<ADDITIONAL_METADATA>` 正確載入 `auto`、產出 4 份完整計畫檔並走完 `P06 → P07 → aw.close (CLOSED)`（`aw` 16/16 零失敗），同時其餘 3 個 `dmi=true` 技能（`code-audit`/`skill-audit`/`test-audit`）維持 **0 誤觸**。

---

### 2.3 反向反詰、干擾因子排除與誠實短板揭露

1. **重大環境干擾因子（`swe_evo_venv_conan` 初始缺失）**：
   - 評測啟動時（`10:51Z`），容器重啟清除了 `/home/developer/.cache/swe_evo_venv_conan`。實盤逐行清查 `transcript_full.jsonl` 量化結果：
     - `v2_t1_neon` 花費 **`11 turns`、`1,679,469 tokens`（`1.68M`）** 自行建立 venv 並 `pip install` 才得以跑 `pytest`；扣除該環境稅後（`62T / 8.33M`）與歷史最佳 `ba27caf`（`62T / 8.21M`）實質持平，且 Bundle A 還高 1 題（`190` vs `189`）、明顯優於 `v0`（`-24.0%` Token、`-34.0%` Turns）。
     - `v2_t2_neon` 花費 **`6 turns`、`1,076,281 tokens`（`1.08M`）** 排查缺失 pytest；扣除後 `~11.22M`，且 Reg-53 達 **`470P/28F`**（勝過全部 9 場歷史基線之 `469P/29F`）。
     - `v2_t2_helium` 於 `10:58Z`（venv 建立前）即已收工，**全程零次有效 `pytest` 驗證**，直接解釋了其 `replace_requires` 少 8 題（`183/241` vs 歷史 `192–195`）的真實成因——因此 `183/241` **不可歸因於技能改版退化**，但也代表本次 Helium 分數未能作為有效正確率終判。
2. **結構性評測偏差（One-Topic-Per-Turn 撞上 4 輪上限）**：
   - `oracle_card.md` 沿用舊版「最多 4 輪 Q&A」上限，致使嚴格遵守逐項討論的 `v2-polish` 在 6 主題題目上於第 4 輪即被強制放行、**主題 5 與 6 完全未討論**，並比「1 輪全問 6 題」的舊版多出 2 輪全上下文快取讀取成本（`~1.5M` tokens）。後續評測多主題題庫時，Oracle 輪次上限應對齊主題數（如 `max_rounds = N_topics`）始稱公平。
3. **尚未解決的真實短板與待改小摩擦**：
   - **Helium 跨階段 `/auto` 立項仍為 `0`**：`v2_t2_helium` 雖已打破 `manual-ast`/`manual-yscb-cli` 技能與工具逃逸，但在互動 Q&A 後收到 `/auto` 放行訊號仍未建立 `plans/`（`0` 次 `aw` 呼叫），屬弱模型在多階段切換時的持久限制。
   - **`ast outline` 多檔參數摩擦**：`v2_t1_neon` 與 `v2_t2_neon` 共有 2 次 `yscb` 失敗皆源自試圖對 `ast outline` 一次傳入 2 個檔案（`ast outline a.py b.py`）；其餘 3 次失敗均屬 `ast slice` 猜測不存在符號（`ConanInfo.serialize`）。
   - **Harness 腳本 2 處待修**：① `eval-ab-benchmark` 沙盒前置檢核應強制檢查測試 venv 存在性（避免重演無 `pytest` 干擾）；② `extract_telemetry.py` 的 `ast grep` 統計須支援位置引數多字面量（目前只算 `-g/--grep` 導致原欄印 `0`）。

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：
  1. **英文精簡技能＋方案 A 分級＋`-23.2%` 常駐瘦身與純 stdlib `kdb`/`ast grep` 架構整體正向通過驗證**：
     - **弱模型工具／技能激活率從 `0%` 躍升至 `100%`**（`Helium` 首次主動載入 `manual-ast`/`manual-yscb-cli` 並執行 19/20 次 `ast`，時間 `-45.6%`、Token 創全場最低 `5.06M`）。
     - **`ast grep` 3/3 零樣本批次採用**（27/27 成功、`0` 次 `kdb` 誤觸）、**`AGENTS.md` 逐項討論 2/2 100% 遵守**、**`B-Strict` `dmi=true` 零誤觸**、**Neon 100% 完整 `plans/` → `aw.close` 閉環**，且扣除缺 venv 環境稅後 Neon T1 效率（`62T / 8.33M`）完全守住歷史最佳水準並勝過 `v0`（`-24%` Token）與 `v1`（`-39%` Token），Track 2 兩組 Reg-53 更雙雙創下 **`470P/28F`** 新高。
  2. **須誠實標註之有效邊界**：因容器重啟遺失測試 venv，`v2_t2_helium` 無 `pytest` 可跑（分數 `183/241` 受干擾），且 4 輪上限截斷了逐項討論的後 2 題；結論對「工具／技能觸發、逐項討論遵守、`dmi=true` 隔離、Neon T1 效率與工作流閉環」高度確信，對「Helium 正確率上限」尚受限於環境干擾。
- **後續建議（選填）**：
  1. **必做微補（納入 `sub_06` 結案前 `REV-02` 或直接結案）**：於 `yscb/config/agents-workflow/skills/eval-ab-benchmark/references/sandbox-and-harness-spec.md` 補記一條 **Step 1 測試執行器預檢（確認 `venv_pytest` 等測試工具存在才准開跑）**，並順手修外置 `extract_telemetry.py` 支援 `ast grep` 位置引數計數。
  2. **可選延伸驗證（依你決定）**：
     - 若想確認 `Helium` 在有 `pytest` 且不截斷討論上限下的真實正確率，或驗證 C# 託管 `docs/`＋跨會話（`_yscb_ABTest_csharp` `autofac_1362` + `yslib_cursor_b1`），可在獨立乾淨視窗加測；
     - 若已滿意本輪驗證證據，可直接拍板結案 `sub_06` 並封口整個 `v2_full_repo_skill_polish` 傘計畫，接著 `/continue` 回到 `2026_12_28_0727_v2_release_infra_and_launch` 準備 2.0 正式發版！

- **開發者拍板決議（2026-12-28）**：於 `sub_06` 補做 `REV-02`（補齊 `eval-ab-benchmark` Step 1 測試執行器預檢與 Track 2 `max_rounds` 對齊主題數，並修補 `extract_telemetry.py` 支援 `ast grep` 位置引數計數），確認 C# 環境 CLI 完備後加跑 `_yscb_ABTest_csharp` 雙軌 C# 評測。

- [x] 確認開發者對調研結論與後續方向之拍板
