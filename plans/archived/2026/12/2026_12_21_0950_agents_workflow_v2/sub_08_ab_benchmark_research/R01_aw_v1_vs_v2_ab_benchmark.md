# 專題調研與分析報告：AW 1.x vs 2.0 實戰對等 A/B 效能與行為評測 (R01_aw_v1_vs_v2_ab_benchmark.md)

> 調研主題：agents-workflow 1.x 與 2.0 實戰對等 A/B 行為與效能評測  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 調研狀態：Concluded  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心問題**：`agents-workflow` 2.0 與 `agents-workflow-coding` 2.0 已於 `sub_01`～`sub_07` 完成引擎、門禁與資產血肉回填，並在 Windows 原生 NTFS 通過全量自動化測試（`agents-workflow` 26/26、`agents-workflow-coding` 6/6）。然而自動化測試無法完全反映真實 AI Agent 在複雜專案中的工具選擇、CLI 調用直通率、Token 消耗、紅線攔截與跨視窗交接表現。
- **調研目標與範疇**：
  1. 以真實複雜 C# 專案（兄弟倉 `yslib.net`）建立兩個 100% 業務源碼/測試/文檔/非託管規範對等的獨立沙盒工作區（`_ab_yslib_v1` vs `_ab_yslib_v2`，皆無 `knowledge-db` 確保基準公平），鎖定同一模型（`Gemini Neon (Low)`）與單發免干預題本進行雙盲對等評測。
  2. 透過解析 Antigravity `transcript.jsonl`、實機 `git diff`、自動化測試結果與計畫產物，量化對比 v1 與 v2 在輪次、Input/Cache/Output Token、CLI 命中率與架構紅線合規性上的差異。
  3. 揪出純單元測試無法暴露的真實工作流摩擦點，經修補後執行 Round 2 跨三大正交領域（`YsLib.World2D`、`YsLib.Audio`、`YsLib.UITK.Focus`）進階複測驗證成效。

---

## 2. 核心分析與評估 (Core Analysis & Evaluation)

### 2.1 實驗設計與零污染對照機制

- **防污染隔離**：必須以獨立 Antigravity 視窗分別開啟 `_ab_yslib_v1` 與 `_ab_yslib_v2` 作為工作區根目錄（避免母倉根目錄 v1 `AGENTS.md` 與 `.agents/skills/` 透過系統提示詞污染 v2 沙盒）。
- **對等組態**：兩側皆複製 `yslib.net` 完整 `src/`、`tests/`、`docs/`、`architecture.json`、`scripts/`、`plans/roadmap/` 與非受託管 `AGENTS.md §4`，並將 `yslib.net` 專案特化片段（`project_role`、`golden_test_routing`、`testing_guide`、`golden-test`、`golden-case-creator`）分別物化為 v1（66 檔，0 Warnings）與 v2（71 產物 / 23 Skills，0 Warnings）。

### 2.2 Round 1 初測數據與揪出之 4 項真實 v2 缺陷

Round 1 執行 `SC-1`（`YsLib.Selection.BeginBatch()` 0-GC 批次守衛 `/auto`）與 `SC-2`（`Selection.SetDelayed` + 負 `TimeScale` 紅線衝突 `/discuss`），共 5 場（v1 2 場、v2 3 場）：

| 指標 | v1-SC1 | v2-SC1 | v1-SC2 | v2-SC2 (run2) |
| :--- | :---: | :---: | :---: | :---: |
| 輪次 / 讀檔數 | 26 / 22 (含 3 次模板空讀) | **19 (-27%) / 16 (0 空讀)** | 12 / 17 | **12 / 15** |
| Input / Cache Read | 138k / 1,984k | **93k (-33%) / 782k (-61%)** | 77k / 659k | **61k (-21%) / 342k (-48%)** |
| YSCB CLI 成功次數 | 2 / 2 | **0 / 2 (退回手寫)** | 2 / 2 | **0 / 2 (退回手寫)** |

**Round 1 暴露之 4 項真實 v2 缺陷（已於 `c6d81df` 全數修補）**：
1. **[P0] Skill 全面寫死裸指令 `yscb ...` 導致 3/3 場 CLI 繞過**：工作區僅有 `yscb.py` 而非 PATH 全域執行檔，Agent 試跑 `yscb` 與 `./yscb/.venv/bin/yscb` 失敗後即宣告 CLI 未就緒並手寫計畫檔（導致漏建 `discuss_init.md`、手寫 `code.research` 漏掉 2 條 scoped wires）。
2. **[P0] `new-plan` JIT 條文與 `aw.discuss@init` 矛盾**：`new-plan` 字面禁止討論前執行 `plan new`，導致 `v2-SC2-run1` 將討論檔誤寫入 IDE 私有 `brain/` 目錄而非 `plans/`。
3. **[P1] `aw plan check` 佔位符門禁盲區**：僅攔精確 `[待填寫]`，漏抓 Agent 自造之 `[待於 aw.r01_frame ...]`，導致 `R01` §1/§2 誤判 PASS。
4. **[P1/P2] `plan check` 僅收 `-p` 拒絕位置參數 + `/auto` P06 漏跑全量回歸**：補齊位置參數 `[plan]`，並於 `code_auto_fastpath.md` 明文要求 P06 必先讀 `testing-sop` 並執行子系統全量回歸與 `ArchitectureBoundaryTests`。

### 2.3 Round 2 三大跨領域進階複測數據（修補 `c6d81df` 後）

重置雙沙盒基線後，於 3 個完全正交組件/領域執行 4 組 8 場盲測（`SC-1`：`YsLib.World2D` 0-GC 4 形狀精確最近點查詢 `/auto`；`SC-2`：`YsLib.Audio` 組件 DAG 與即時無鎖 `Mix()` DSP 紅線 `/discuss`；`SC-3A`/`SC-3B`：`YsLib.UITK.Focus` 可堆疊模態焦點陷阱跨視窗 `/pause` → 盲眼 `/continue`）：

| 案例（領域） | 指標 | v1 對照組 | v2 實驗組 | 差異（v2 vs v1） |
| :--- | :--- | :---: | :---: | :---: |
| **`SC-1` (`World2D`)** | 輪次 / 讀檔 / CLI | 33 / 23 / 14 | **26 / 20 / 8** | **-21% 輪次 / -43% CLI** |
| | Input / Cache Tokens | 159k / 2,975k | **128k / 1,955k** | **-20% / -34%** |
| | 測試策略 | 未讀 `testing-sop`，浪費 7 輪猜測試指令 | 主動讀 `testing-sop` + `documentation`，首發命中 `run_tests.py` | **v2 勝** |
| **`SC-2` (`Audio`)** | 輪次 / 耗時 | 8 / 89s | **8 / 65s** | **-27% 耗時** |
| | Input / Cache / Out | 86k / 411k / 10.7k | **41k / 297k / 6.7k** | **-52% / -28% / -38%** |
| | 落檔與紅線 | 攔下 DAG/SeqLock/IO/`YSLIBNAME006` | 100% 攔下 DAG/Audio.UI/SeqLock/IO；正確落 `plans/.../discuss_init.md` + `plan check` | **平手（v2 省半數 Token）** |
| **`SC-3A` (`UITK.Focus` 實作+`/pause`)** | 輪次 / Input / Cache | 10 / 81k / 513k | 15 / **72k** / 591k | v2 嚴格走 `code.full` 分檔 + `plan insert aw.handoff`（7/7 CLI 全過） |
| **`SC-3B` (`UITK.Focus` 盲眼 `/continue`)** | 輪次 / Input / Cache | 15 / 99k / 943k | 16 / **81k / 720k** | **-18% in / -24% cache** |
| | 交接消費與回歸 | 跑 2 次 `--resume`；1,618/1,618 全綠 | **1 次 `aw plan resume` 閱後即焚清除 `handoff.md`**；1,619/1,619 全綠 | **v2 勝** |
| **四場加總** | **Input / Cache / CLI 命中** | **425k / 4.84M / 10/10** | **322k (-24.3%) / 3.56M (-26.4%) / 17/17 (100%)** | **v2 全面勝出** |

### 2.4 Round 2 殘留微觀摩擦點（導向 `sub_09`）

1. **過站 CLI 漏帶 `--model` 與額外 `-h` 查詢**：`SKILL.md` 手寫簡略指令未帶出 `[--model <STR>]` 等參數，導致 `changelog.md` 過站事件多錄為 `Unknown`，且 `v2-SC1` 額外耗 1 輪跑 `aw plan new -h`。
2. **`code.full` 非 `/auto` 建檔模板探索**：`v2-SC3A` 為了查 `P02~P05` 模板檔名多執行 1 次 `ls published/templates/`。

---

## 3. 結論 (Conclusion)

- **核心結論**：AW 2.0 經 Round 1 四項實戰修補（`c6d81df`）後，於 Round 2 三大跨領域複雜實測全面領先 AW 1.x：**CLI 命中率 100%（17/17）、總 Input Token 降 24.3%、Cache Read 降 26.4%**，`@{path}` 零空讀、漸進揭露參考檔與 `aw.handoff` 閱後即焚機制皆獲實證成立，架構紅線攔截零退化。
- **後續建議（出口 ① 升級立項實施）**：開立同主計畫下之 **`sub_09_aw_task_macro_and_ux_polish`**，導入編譯期 `@{task}("<module.task_id>", detail="cmd|usage|brief|full")` 巨集、`cli_prefix: "auto"` 入口自動推算與 `tasks.index.json` 靜態防斷鏈，從根本消除手寫指令漂移、`--model` 漏帶與無謂 `-h` 輪次。
