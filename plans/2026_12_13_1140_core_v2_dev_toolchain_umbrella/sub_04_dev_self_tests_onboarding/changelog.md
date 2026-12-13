# 計畫變更紀錄 (Changelog)

> 功能名稱：Dev 2.0 公開 SDK Surface、檔案放置檢查補齊與自身測試自舉上行 (`sub_04_dev_self_tests_onboarding`)  
> 建立日期：2026-12-13  
> 所屬主計畫：`2026_12_13_1140_core_v2_dev_toolchain_umbrella`  
> 狀態：In Progress  
> 模型：Unknown  

> 模板版本：v1.1  

---

> 按時間倒序排列。每條記錄包含日期時間、類型標籤、模型、摘要；「模型」欄記錄該事件當輪平台宣告之模型（原樣照抄，無法確認填 `Unknown`）。

## 變更紀錄

| 日期時間 | 類型 | 模型 | 摘要 |
| :--- | :---: | :--- | :--- |
| 2026-12-13 15:44 | `DECISION` | Unknown | 收斂 [P00:DR-01]/[P00:DR-02]：dev 內部改走 from yscb.dev.sdk import 消除雙載入身分分裂，並於 worker.py 補齊只讀 sys.meta_path SDK shim 與 ast_rules 雙分支放行 yscb.<self>.sdk |
| 2026-12-13 15:42 | `PHASE` | Unknown | 開立 sub_04 子計畫目錄，伴隨建立 P00_discuss.md (Confirmed) 與本變更日誌 |
