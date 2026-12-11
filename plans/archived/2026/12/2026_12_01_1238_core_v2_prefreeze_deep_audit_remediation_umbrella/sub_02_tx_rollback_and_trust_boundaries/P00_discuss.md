# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：套件交易回滾原子收斂與跨倉/Agent 信任邊界閉環 (sub_02)  
> 建立日期：2026-12-01  
> 所屬主計畫：2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella  
> 狀態：Confirmed  
> 模型：Gemini 3.1 Pro  

> 計畫類型：Refactor  
> 模板版本：v1.2  

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依據 `/yscb-async-deep-audit` 對 [`R01_core_v2_prefreeze_deep_audit_report.md`](../R01_core_v2_prefreeze_deep_audit_report.md) 診斷項目進行遠端全量根因修復。
- **核心目標**：完成「套件交易回滾原子收斂與跨倉/Agent 信任邊界閉環 (sub_02)」涵蓋之所有 `P0/P1/P2/P3` 問題根因收斂並補齊對應回歸測試。
- **既有組件復用與查重 (Reuse Discovery)**：復用 `core_v2` 六大領域既有公開契約與 `verify_execution_live.py` 驗收框架。
- **邊界排除 (Explicitly Excluded)**：不修改 1.x `ys_codebase/source/*` 源碼，不破壞公開 SDK 符號與 CLI 命令列相容性。

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 根因收斂優先於局部補丁**：針對同源病灶採取單一權威原語（SSOT）收斂，並以自動化測試鎖死迴歸邊界。

## 3. 開放議題與確認紀錄

- [x] 子計畫範圍與根因手術方案已確認（`Confirmed`）。
