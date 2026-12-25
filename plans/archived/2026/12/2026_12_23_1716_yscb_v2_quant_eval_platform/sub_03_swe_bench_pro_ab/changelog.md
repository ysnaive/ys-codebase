# 計畫變更紀錄 (Changelog)

> 功能名稱：sub_03_swe_bench_pro_ab  
> 建立日期：2026-12-24  
> 所屬主計畫：2026_12_23_1716_yscb_v2_quant_eval_platform  
> 狀態：In Progress  
> 模型：Unknown  

> 模板版本：v1.1  

---

> 按時間倒序排列。每條記錄包含日期時間、類型標籤、模型、摘要；「模型」欄記錄該事件當輪平台宣告之模型（原樣照抄，無法確認填 `Unknown`）。

## 變更紀錄

| 日期時間 | 類型 | 模型 | 摘要 |
| :--- | :---: | :--- | :--- |
| 2026-12-25 14:22 | `REVISION` | Gemini Carbon (Medium) | [REV-10] 純 stdlib knowledge-db 與 ast grep 架構同模型對照奪冠，Fast-Forward 併回 core_v2 (28a801f) 並完成 sub_03 結案 |
| 2026-12-25 10:34 | `REVISION` | Gemini Carbon (High) | 回填 REV-09 (雙軌 C# 9-Run 實測、三正交盲審結論與 P-01~P-07 待議優化清單暫存)，維持 In Progress |
| 2026-12-25 06:50 | `REVISION` | Unknown | 回填 REV-08 (快取瘦身 ba27caf/0d8289a 3-Way 實測 T1 Neon -25.2% tok、盲眼建構效度審計與 brood-keeper/yslib.net 實戰分析、切換雙軌 C# 基準規劃) |
| 2026-12-25 05:11 | `REVISION` | Unknown | 回填 REV-07 (core_v2 a2ec718 5大優化與3輪全倉盲審、conan_2015 擴樣 9-Run 累計 24-Run N=8、雙盲眼量化與文檔品質審計)，維持 In Progress |
| 2026-12-24 17:14 | `REVISION` | Unknown | 回填 REV-06 (pydantic_271 auto、python.scm 74a24c8、conan_2015 15-Run 雙軌數據、--auto 與 discuss 升級 e0e2636、42-run 盲眼靜態統計稽核)，維持 In Progress |
| 2026-12-24 11:34 | `IMPL` | Unknown | 回填 REV-02~REV-05（pyfakefs、xarray+langextract、SWE-EVO pydantic_271 R1~R3 共 29 runs 實測數據與 core_v2 d2fbee3/ebfb282/c74668a/5b8df29 修復）；維持 In Progress 不結案 |
| 2026-12-24 03:26 | `PHASE` | Unknown | 開立 sub_03_swe_bench_pro_ab 計畫，啟動 ScaleAI/SWE-bench_Pro (ansible/ansible) T1/T2 x v0/v1/v2 x Neon(Low)/Helium(Low) 獨立沙盒建置與預熱 |
