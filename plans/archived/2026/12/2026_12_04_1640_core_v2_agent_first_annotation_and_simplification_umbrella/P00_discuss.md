# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core 2.0 Agent-First 四層繁中意圖標註與拓樸六波次防禦精簡主計畫  
> 建立日期：2026-12-04  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Refactor  
> 模板版本：v1.2  

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：Core 2.0 內核在零外接業務插件狀態下已達 80,663 行高密度執行碼（註解與 Docstring 占比僅約 1%），導致綜覽困難且單模組調整易生多輪震盪；決定按拓樸正序（Wave 1 `foundation` 至 Wave 6 `surface`）執行「Step 1 逐檔區段與 100% 方法概述標註 → Step 2 評估過度設計與冗餘防禦待砍清單供拍板 → Step 3 分批簡化遷移」，並以未來 AI Agent 切片閱讀零歧義與表達完整為最高優先級。
- **核心目標**：消除 AI Agent 局部切片閱讀失明（Slice Blindness），建立全庫 95 個 Python 檔案 100% 模組、類別與方法繁體中文契約標註（最終涵蓋 `4,075` 個符號、`88,632` LOC），並在嚴守公開契約前提下系統性拔除內部重複 `isinstance` 守衛、多餘深拷貝與無效轉發包裝。
- **既有組件復用與查重 (Reuse Discovery)**：復用 `Gate 0`（`tests/test_gate0.py`）嚴格拓樸白名單與噪音註解守門、18 份 Active Living Specs 簽章對齊檢核及 9 大雙模驗證套件（`verify_execution_live.py`）。
- **邊界排除 (Explicitly Excluded)**：嚴禁修改 1.x `ys_codebase/source/*`；Step 1 嚴禁偷渡任何執行邏輯變更；非確定性公開門面調整一律保留現有 `__all__` 與活規格，待全波次完成後由開發者統一審閱。
- **架構影響範圍**：`core_v2/source/core/core/**`（94 檔）、`core_v2/yscb.py`、`core_v2/tests/**` 及經授權之 `core_v2/sub_module_design/**`。

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] Agent-First 四層繁體中文無歧義標註規範**：全庫統一採用「繁體中文（專有名詞、型別與錯誤碼保留英文）」，強制覆蓋四層：① 檔案頂層 Docstring（職責邊界、信任等級、並發與鎖順序模型）；② 類別 Docstring（生命週期角色與建構後成立之 Post-init 不變量）；③ 函式／方法 Docstring（100% 必填，完整陳述輸入前提、核心轉換／副作用、回傳保證與拋錯條件，禁寫無資訊量直譯）；④ 區段與防坑 `#` 註解（標明長方法階段意圖與跨平台／競態保命原因，嚴格避開 `Gate 0` 禁用之工單代號、`TODO`、`# Step N` 與分隔線）。
- **[P00:DR-02] 嚴格拓樸正序六波次推進（Wave 1 → Wave 6）**：依 `Gate 0` 依賴根至依賴末端順序拆分為 `sub_01`（`foundation`）、`sub_02`（`filesystem`）、`sub_03`（`metadata`）、`sub_04`（`packaging`）、`sub_05`（`execution`）、`sub_06`（`surface` + `yscb.py`）。
- **[P00:DR-03] 開發者全域連續收斂授權指令**：於 Wave 1（`FND-C01` 留給開發者、`FND-C02` 連公開 API 一併刪減整併，其餘皆納入）與 Wave 2（保留公開 API 並做內部收斂）拍板後，開發者下達全域授權：「後續皆直接收斂確定性，非確定性皆先以保留門面收斂內部，先把所有模塊都跑一遍」。Wave 3～Wave 6 依此原則端到端完成全量標註與確定性內部瘦身，並將保留門面之契約級調整候選完整彙整於各子計畫 `P00_discuss.md`：
  - **Wave 1 (`sub_01` `foundation`)**：待決保留 `FND-C01`（公開原語細節裁剪）。
  - **Wave 2 (`sub_02` `filesystem`)**：保留門面候選 `FS-C01`～`FS-C05`（詳見 `sub_02/P00_discuss.md`）。
  - **Wave 3 (`sub_03` `metadata`)**：保留門面候選 `META-C01`～`META-C04`（`ConfigLayerRank`、`build_module_config_schema_map`、`RawContributionFragment` 等，詳見 `sub_03/P00_discuss.md`）。
  - **Wave 4 (`sub_04` `packaging`)**：保留門面候選 `PKG-C01`～`PKG-C04`（`ProbeFailureReason`、`EnvAcquireResult.created_new`、`ProviderClient`/`MirrorStore`/`DependencySolver` 子元件重匯出等，詳見 `sub_04/P00_discuss.md`）。
  - **Wave 5 (`sub_05` `execution`)**：保留門面候選 `EXE-C01`～`EXE-C05`（`event` 佇列內部型別、`lifecycle` `TurnEngine`、`rpc` 底層幀／握手原語、`runtime` 同域協作重匯出、`daemon` 內部監控迴圈，詳見 `sub_05/P00_discuss.md`）。
  - **Wave 6 (`sub_06` `surface` + `yscb.py`)**：保留門面候選 `SRF-C01`～`SRF-C05`（`sdk.advanced` 底層符號、`detect_caller_mode`、`parser` 便捷包裝、`ModuleProviderAdapter`/`open_sdk_child_dispatcher_pool`、`system_module` 45 組任務輸入 DTO 匯出，詳見 `sub_06/P00_discuss.md`）。

## 3. 開放議題與確認紀錄

- [x] 標註語言已確認統一為「繁體中文（專有名詞與型別保留英文）」。
- [x] 執行順序已確認採拓樸正序 Wave 1 (`foundation`) → Wave 6 (`surface` + `yscb.py`)。
- [x] 全倉 95 個 Python 檔案已完成 100% 四層繁中標註與確定性內部收斂，所有非確定性契約候選均已保留公開門面並建檔備查。
