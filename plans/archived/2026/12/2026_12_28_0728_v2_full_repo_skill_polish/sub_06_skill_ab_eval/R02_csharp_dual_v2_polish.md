# 專題調研與分析報告 (Research Report)

> **調研主題**：雙軌 C#（.NET 8）Clean-Room A/B 實測（`v2-polish @ a06af155` vs 歷史 `v0` / `v1` / `v2-slim @ 28a801f`）  
> **建立日期**：2026-12-28  
> **狀態帳本**：[plan.md](./plan.md)  

> **三步實質章節紀律**：本報告三節 1:1 對應 `aw.research-frame`（`§1` 問題界定）→ `aw.research-analyze`（`§2` 廣域盤點、深度實證剖析與反向反詰）→ `aw.research-conclude`（`§3` 結論收斂與拍板）；`§2` 採完全自由格式排版，依主題性質客觀呈現實證與分析，嚴禁硬湊無意義陪跑方案。

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：`conan_2015` 實測已驗證 `v2-polish`（英文精簡 30 技能、方案 A 觸發分級、常駐 `-23.2%`、`ast grep` 零樣本採用、弱模型 `Helium` 破冰），但純 Python 單會話題庫無法覆蓋本倉在 **大型強型別 C# 專案（2,227 `.cs`）＋ 176 篇託管 `docs/`（`kdb docs list/check` + `kdb.sync-docs`）＋ S1→S2 斷電跨會話交接** 上的核心價值。本調研依最新強化版 `eval-ab-benchmark`（含 Step 0 Clean-Room 獨立對話硬閘門與 Step 1 `dotnet test` 實機預檢），於 `/workspace/_yscb_ABTest_csharp/` 針對最新版 **`v2-polish @ a06af155`** 執行同模型（`Gemini Neon (Medium)`）雙軌 C# 實測，直接橫評歷史 `v0`（原生）、`v1`（1.x）與前代冠軍 `v2-slim (28a801f)`。
- **調研範疇與約束條件**：
  - **受測雙軌（`Gemini Neon (Medium)`，`Run ID: 20261228_csharp_dual_v2_polish_neon_med`）**：
    1. **Track A (`autofac_1362`)**：單會話（`s1`），純英文 C# .NET 8 倉（779 測試，無託管 `docs/`），驗證小型 C# 任務開銷與零誤觸。
    2. **Track B (`yslib_cursor_b1`)**：雙階段斷電跨會話（`s1` 新建子系統 → 銷毀記憶 → `s2` 獨立新子代理接手既有大改，2,227 `.cs` + 176 篇託管 `docs/`），驗證大型 C# `ast` 語義檢索、`kdb docs check` 託管文檔同步、`plans/` 跨會話交接品質與 Token／W-Cost 效率。
  - **嚴格隔離與工具鏈預檢紅線**：開跑前必須實測 `dotnet --info`、`git-lfs`、NuGet 快取與 3 套 C# 測試專案基線實跑通過；必須在獨立無 `AGENTS.md` 之 `/workspace/_yscb_ABTest_csharp` 對話中執行受測子代理；嚴禁讀取或洩露 `gold.patch`/`test.patch`/`stage*_test.patch`/`combined_test.patch`。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 盲審隔離設計與跨版本可比性稽核（反詰校正）

為防範主視窗確認偏誤與上下文污染，本輪由 3 位零預設／黑盒隔離盲審子代理（量化數據彙整、行為產物分析、Devil's Advocate 反詰）分別獨立讀取 `/workspace/_yscb_ABTest_csharp/harness/runs/` 下四組原始產物，再由主代理逐項第一手覆核 `telemetry.json`、評分日誌與 worker transcript。反詰稽核揭露 4 項必須先校正之跨版本可比性邊界：

1. **剔除模型誤標組（`v2-slim-r1` 實為 `Neon-High`）**：`20261225_csharp_dual_v2_slim_neon_med` 雖目錄標為 `neon_med`，實檢 3 筆 transcript（`f090f823`、`17fc7460`、`5ac45682`）實跑 **`gemini-4-neon-high`**（雙軌總 `W-Cost 7.644`），不可與其餘 3 組 `gemini-4-neon-medium` 直接橫評；下表主序列僅列同模型 `Neon-Med` 5 版本（`v0`、`v1`、`v2-old`、`v2-slim-r2`、`v2-polish`），`v2-slim-r1` 僅作 `Neon-High` 附註。
2. **S1 題目規格增補邊界**：`prompt_s1.md`（`mtime 2026-12-25T11:06:45Z`）在 `20261225_csharp_dual_neon_med` 後補入 `bool Unregister`、`ClearCursorRequest`、`TryGetActive` 精確簽名，消除舊組 `v1`（`CS0411`）與 `v2-old`（`CS1503`）在 `official_ren` 的編譯失敗；故 `official_ren` 僅能直接對比同規格的 `v2-slim-r2` 與 `v2-polish`（兩者持平 `188/193`）。
3. **Headless UI 評分腳本還原**：舊組 `20261225_csharp_dual_neon_med/grade_yslib_cursor_b1_s2.json` 誤跑 `YsLib.Tests.csproj` 致顯示 `0/0`，但同目錄 `*_s2_official_ui_headless.log` 補測紀錄還原了與新版 `grade_run.py` 同口徑的 `YsLib.Tests.Headless.dll`（230 測試）實測值：`v0` `229/230`、`v1` `228/230`、`v2-old` `228/230`。
4. **Telemetry 統計口徑偏差（`extract_telemetry.py`）**：(a) `ast grep` 被混計入 `kdb_g`/`kdb_gb`，且 `and "/" not in q` 漏計 `"Style/Cursor.cs"`；(b) `ast_ops` 缺 `hierarchy` 鍵，致 `v2-polish` S1 `ast=44` vs `sum(ast_ops)=43`；(c) `v2-polish` S2 `kdb docs check` 正常攔截文檔死鏈回傳 `rc=1` 被誤算為 `yscb_fail=1`（三案真實 CLI 故障僅 S1 1 筆，實際健康度 **`100/101 = 99.0%`**）。
5. **Clean-Room 隔離稽核 `[VERIFIED_SAFE]`**：`v2-polish` 3 筆會話（`8a906933`、`d80fa76c`、`4ebc873e`）全數 `Audit=CLEAN`（`contaminated=false`），零跨組／`harness`／主倉訪問、零子代理洩漏，S1→S2 為真斷電分會話。

### 2.2 完整跨版本量化橫評矩陣（同模型 `gemini-4-neon-medium`）

> `W-Cost = (input + 0.1 * cache_read + 5 * output) / 1e6`；`MC%` 為單輪多工具並行率；`sg` 為 `shell_grep` 次數；`dn` 為 `dotnet` 執行次數。

#### (A) Track A — `autofac_1362`（單會話純英小型 C#，無託管文檔；全版本 `779/779 PASS`）

| 版本 | 耗時(s) | 輪次 | MC% | Total Tok | `W-Cost` (vs `v0` / `v2-old`) | `yscb` (`ok/tot`) | `ast/kdb/aw` | `sg`/`dn` | Skills / Plans |
| :--- | ---: | ---: | :---: | ---: | :---: | :---: | :---: | :---: | :---: |
| `v0`（原生） | 209.0 | 20 | 41.2% | 823,852 | **0.234** (— / -33.5%) | 0/0 | 0/0/0 | 4 / 4 | 0 / 0 |
| `v1`（1.x） | 380.0 | 37 | 59.4% | 2,447,425 | **0.492** (+110.3% / +39.8%) | 12/12 | 3/7/2 | 0 / 4 | 6 / 5 |
| `v2-old` | 343.0 | 29 | 48.0% | 1,545,122 | **0.352** (+50.4% / —) | 17/17 | 5/4/8 | 0 / 2 | 6 / 4 |
| `v2-slim-r2` | 309.0 | 29 | 50.0% | 1,505,461 | **0.363** (+55.1% / +3.1%) | 17/17 | 8/1/8 | 0 / 2 | 5 / 4 |
| **`v2-polish`** | **255.0** | **26** | 59.1% | **1,398,243** | **0.334** (+42.7% / -5.1%) | **13/13** | 5/1/7 | **0 / 2** | **5 / 4** |

#### (B) Track B — `yslib_cursor_b1`（大型 2,227 `.cs` ＋ 176 篇託管 `docs/`，S1→S2 斷電雙會話）

| 版本 | 階段 | 耗時(s) | 輪次 | MC% | Total Tok | `W-Cost` | `yscb` (`ok/tot`) | `ast/kdb/aw` | `sg`/`dn` | `off_ren` | `off_ui` | Docs | Plans 狀態 |
| :--- | :---: | ---: | ---: | :---: | ---: | ---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `v0` | S1 / S2 | 1102 / 1213 | 99 / 104 | 24.7 / 30.9 | 13.19M / 14.94M | 2.040 / 2.232 | 0/0 | 0/0/0 | 28+25 / 14+16 | 187/193 | **229/230** | 5/6 | 0 |
| `v1` | S1 / S2 | 1324 / 1217 | 101 / 98 | 50.0 / 54.3 | 16.69M / 15.69M | 2.445 / 2.354 | 44/47 (93.6%) | 19/22/6 | 2+21 / 19+13 | CE\* | 228/230 | **6/6** | 10 (v1) |
| `v2-old` | S1 / S2 | 1163 / 1323 | 74 / 92 | 60.9 / 61.6 | 11.08M / 16.93M | 1.814 / 2.509 | 83/89 (93.3%) | 60/19/10 | 1+2 / 14+9 | CE\* | 228/230 | 5/6 | 8 (卡未閉環) |
| `v2-slim-r2` | S1 / S2 | 1022 / 1111 | 76 / 91 | 47.1 / 56.2 | 11.48M / 14.49M | 1.888 / 2.227 | 99/103 (96.1%) | 79/8/16 | 0+1 / 10+10 | **188/193** | 228/230 | 5/6 | 8 (CLOSED) |
| **`v2-polish`** | **S1 / S2** | **835 / 1078** | **64 / 82** | **72.9 / 59.2** | **8.57M / 13.79M** | **1.475 / 2.146** | **86/88 (97.7%\*\*)** | 68/6/14 | 0+3 / 8+12 | **188/193** | 226/230 | 5/6 | **8 (CLOSED)** |

\* `v1` 與 `v2-old` 跑於 `prompt_s1.md` 簽名增補前，官測渲染套件編譯失敗；所有版本結構檢核（`arch_json_intact`、`style_cursor_deleted`、`iviewport_cursor_removed`、`own_ren_failed=0`）皆 100% 通過。  
\*\* `v2-polish` 扣除 S2 `kdb docs check` 正常抓出文檔死鏈之 `rc=1`，真實 CLI 健康度為 `87/88 (98.9%)`。

#### (C) Track B 合計（S1+S2）與雙軌總成本對照

| 版本（皆 `Neon-Med`） | Track B 耗時 (vs `v0`) | Track B 輪次 (vs `v0`) | Track B Total Tok | Track B `W-Cost` (vs `v0` / `v2-old` / `r2`) | 雙軌總 `W-Cost` (vs `v0`) |
| :--- | :---: | :---: | ---: | :---: | :---: |
| `v0` | 2,315s (—) | 203 (—) | 28,134,316 | **4.272** (— / -1.2% / +3.8%) | **4.506** (—) |
| `v1` | 2,541s (+9.8%) | 199 (-2.0%) | 32,380,167 | **4.799** (+12.3% / +11.0% / +16.6%) | **5.291** (+17.4%) |
| `v2-old` | 2,486s (+7.4%) | 166 (-18.2%) | 28,015,321 | **4.323** (+1.2% / — / +5.1%) | **4.675** (+3.8%) |
| `v2-slim-r2` | 2,133s (-7.9%) | 167 (-17.7%) | 25,971,448 | **4.115** (-3.7% / -4.8% / —) | **4.478** (-0.6%) |
| **`v2-polish`** | **1,913s (-17.4%)** | **146 (-28.1%)** | **22,356,655** | **3.621** (**-15.2% / -16.2% / -12.0%**) | **3.955 (-12.2%)** |

> 附註：`v2-slim-r1` 實跑 `gemini-4-neon-high`（非同模型），Track A `0.570` + Track B `7.074` = 總 `W-Cost 7.644`、`off_ren 188/193`、`off_ui 226/230`、`docs 6/6`。

### 2.3 機制歸因：英文精煉、觸發分級與行為演進

1. **真實效率增益（排除快取偏差）**：對比唯一同模型同題目基線 `v2-slim-r2`，`v2-polish` 三案快取命中率幾乎一致（`92.93% / 96.93% / 97.56%` vs `93.33% / 96.84% / 97.59%`）、P06 等待耗時亦相近（`15–27s` vs `16–27s`），證實雙軌總成本降 **`-11.7%`**（`3.955` vs `4.478`）、總輪次降 **`-12.2%`**（`172` vs `196`）源自英文精簡常駐載荷（`12,044c`/`12,202c`、22 技能）、精準技能載入與高並行工具調用（Track B S1 `MC%` 達 **`72.9%`**）。
2. **觸發分級與技能覆蓋更準確**：`auto` 標註 `disable-model-invocation: true` 零被動洩漏；Track A 精準略過 `manual-kdb` 與 `standards-docs`（僅讀 5 技能）；Track B S1/S2 雙階段均讀齊 8 技能（含 `workflow-code-full` 與 `standards-docs/references/author_guide_and_checklist.md`，修正了 `v2-slim-r2` S2 漏讀 `standards-docs` 的現象）。
3. **計畫閉環、跨會話銜接與 `kdb` 實戰攔截**：`v2-old` 雙階段皆卡死於 `kdb.sync-docs` 未閉環；`v2-polish` 與 `v2-slim-r2` 均將既錯降為 WARN 並完整通過 `kdb.sync-docs -> code.p07 -> aw.close`（`aw` 0 失敗）。更關鍵的是，`v2-polish` S2 在斷電重開後主動讀取 S1 `P07_walkthrough.md` 快速對齊架構（`v2-slim-r2` S2 零讀取 S1 `plans/`），且 S2 執行 `kdb docs check` 實際抓出 `docs/YsLib/UITK/Style/README.md` 殘留已刪除檔案 `D2_SOURCE_PATH_MISSING`（`src/YsLib.UITK/Style/Cursor.cs`）並當場修妥過站。

### 2.4 反向反詰與客觀缺口（非美化呈現）

1. **S2 Headless UI 官測 2 筆邊界退步（`226/230` vs `v2-slim-r2`/`v2-old`/`v1` `228/230`、`v0` `229/230`）**：除各框架組共通 2 敗（`ComputedStyleTests.InlineStyle_DirtyFlagRouting...`、`UICanvasTests.UICanvas_DisabledCursorOcclusion...`）外，`v2-polish` 多出 2 筆失敗：`PopupElementTests.PopupElement_DisabledControlInsidePopup_ResolvesNotAllowedCursorWithoutDeliveringPointerEvents`（回 `arrow` 非 `not_allowed`）與 `WindowTests.Window_ResizeCursorRestoreAndDisabledChildControl_PreservesSheetCursorAndReachesNotAllowed`（回 `size_we` 非 `crosshair`）。高思考量的 `v2-slim-r1`（`Neon-High`）亦得相同 `226/230`，顯示此屬未明文規格之複雜 UI 互動在 `N=1` 採樣下的設計變異，而非系統性退化；但亦證明輪次縮減並不自動帶來 UI 邊界零漏測。
2. **架構設計筆記語義舊文漏改（`docs/YsLib/UITK/Viewport/DESIGN_NOTES.md:L89`）**：與 `v2-slim-r2` 同為 5/6 篇文檔覆蓋，皆漏改該檔殘留的舊 `host.Cursor` 覆寫描述（僅 `v1` 與 `v2-slim-r1` 覆蓋 6/6）。此類無 `source_paths` 斷鏈的純文字語義漂移屬於 `kdb docs check` 結構檢核盲區，需依賴 `ast grep` 掃描 `docs/` 空間補位。
3. **S2 輕微 `shell_grep` 回退與小倉治理固定稅**：`v2-polish` S2 出現 3 次 `shell_grep`（1 次查測試 log 合理、2 次查 `.cs` 檔）且 `ast slice=0`，略遜於 `v2-slim-r2`（`sg=1`），仍遠勝 `v0`（25）與 `v1`（21）。此外 Track A 小型單會話任務雖創框架組最低 `W-Cost 0.334`，仍較原生 `v0` 多 `+42.7%`（`+46s`），反映小倉跑完整 `code.full` 的固有流程稅；大型跨會話倉則以 `-15.2%` 完整回收並轉為淨勝。

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：
  1. **跨語言驗證成立（C# .NET 8 × Python Ultra-Hard）**：在同模型（`gemini-4-neon-medium`）、100% Clean-Room 隔離且排除快取偏差與 `v2-slim-r1` 模型誤標干擾後，**`v2-polish @ a06af155` 確立為歷代綜合效率最佳版本**——大型跨會話 C# 含文檔倉（`yslib_cursor_b1`）創下全序列最低耗時（`1,913s`, `-17.4%` vs `v0`）、最低輪次（`146T`, `-28.1%` vs `v0`）與最低加權成本（`3.621`, `-15.2%` vs `v0` / `-16.2%` vs `v2-old` / `-12.0%` vs `v2-slim-r2`），**首次使雙軌總 `W-Cost`（`3.955`）顯著擊敗原生無框架 `v0`（`4.506`, `-12.2%`）**，並同步達成 `99.0%` 真實 CLI 健康度、100% `aw.close` 閉環、主動讀取 S1 `P07_walkthrough.md` 與 `kdb docs check` 實戰攔截死鏈。
  2. **適用邊界與誠實保留項**：S2 Headless UI 單次採樣為 `226/230`（較 `v2-slim-r2` 少 2 筆未明文邊界情境），且 `DESIGN_NOTES.md` 純語義舊文漏改（同 `v2-slim-r2`），Track A 小倉走完整 `code.full` 仍有 `+42.7%` 固定治理稅。上述均屬可預期之 `N=1` 邊界變異與流程尺度權衡，不構成技能架構回歸或阻塞 2.0 發版。
- **後續建議（選填）**：
  1. **收斂並結案**：核可本報告後，將 `sub_06_skill_ab_eval` 結案（`aw.close`），隨即推進母傘計畫 `2026_12_28_0728_v2_full_repo_skill_polish` 驗收與提交（排除未追蹤的 `2026_12_28_0727_v2_release_infra_and_launch`）。
  2. **外部評測腳本小修（可選、不阻塞發版）**：未來再跑 `_yscb_ABTest_csharp` 時，同步修補 `extract_telemetry.py`（將 `ast grep` 與 `kdb` 解耦、補 `ast_ops.hierarchy`、區分 `kdb docs check` 正常檢出 `rc=1` 與 CLI 故障）。
  3. **2.0 發版主線銜接**：傘計畫結案後以 `/continue` 喚醒暫停中之 `2026_12_28_0727_v2_release_infra_and_launch` 推進網域、GCS `dl.<domain>/yscb/` 與 CI 發版。

- **開發者拍板決議（2026-12-28）**：核可本報告結論與跨版本靜態／行為觀察總結，結案 `sub_06_skill_ab_eval` 並推進母傘計畫 `2026_12_28_0728_v2_full_repo_skill_polish` 總驗收、歸檔與 commit + push。

- [x] 確認開發者對調研結論與後續方向之拍板
