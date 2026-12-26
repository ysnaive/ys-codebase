---
name: workflow-code-iterate
description: 啟動特別授權高頻迭代工作流（高頻短循環開發與最終測試文檔驗收結案），落檔於 plans/ 並維護 revision_log.md。觸發情境：開發者已顯式授權跳過前置規格並進行多輪高頻源碼迭代修訂時。
---

# 特別授權高頻迭代工作流薄卡 (`code.iterate`)

本薄卡為 `code.iterate`（`code.iterate-dev` → `code.p06` → `code.p07`，含已織入之跨模組門禁）之快速入口；計畫容器決策與 `plan.md` 帳本規則一律遵循 @{skill}("plan")。

## 適用時機與顯式授權前提

- **強制前置授權**：**僅於開發者顯式授權**高頻短循環開發時啟用；豁免 `code.p01`~`p05` 重型前置規格與 `aw.revision` 百行上限。
- **嚴禁代理擅自降級**：未獲開發者明確授權時，**嚴禁自行跳過 `code.full` 而主動套用 `code.iterate`**。

## 核心紅線

1. **多輪 `[REV-XX]` 實證留痕**：每輪循環於 `revision_log.md` `§1` 追加 `### [REV-XX]`（異動檔案、變更摘要、實機驗證結果，零空欄位），並維持 `§2` 為 `- [ ]`（停駐 `[WAITING_APPROVAL]`）供無限輪迭代。
2. **零敷衍與實機驗證**：嚴守 `@{path}("aw.standard://CodeQualityStandards.md")`@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false) 與 @{skill}("standards-testing")，每輪必跑實機測試回歸@{if.else}()，每輪必過建置／靜態檢查與手測留痕@{if.end}()，嚴禁生產碼殘留 `REV-XX` 標籤。
3. **終檢驗收與結案**：獲開發者確認結束迭代後始可勾選 `§2` `- [x]`；進入 `code.p06` @{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)時 `gate_p06` 會強制驗證全部活躍 `REV-XX` 100% 追溯至自動化測試案例@{if.else}()完成建置／手測與開發者 `§3` 簽核@{if.end}()，再走 `code.p07` 雙層文檔結案。

## 啟動與推進方式

1. 依 @{skill}("plan") 判定容器後啟動（單一計畫限掛一組 `code.iterate`）：
   - 新建計畫：`@{task}("agents-workflow.plan_new") <slug> -s code.iterate --model "<Model>"`
   - 既有計畫原地銜接：`@{task}("agents-workflow.plan_add") code.iterate --model "<Model>"`
2. 動手前精讀 `Guide:` `@{path}("skill://plan/references/code_iterate_dev.md")`，每輪結束執行 `@{task}("agents-workflow.plan_check")` 並精簡回報等待下一輪或收官指示。

## 常見踩坑指南 (Gotchas)

- **切勿擅自勾選 `revision_log.md` `§2`**：在開發者明確確認高頻迭代結束前，必須維持 `- [ ]` 以免提前鎖死 `code.iterate-dev`。
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)- **切勿遺漏任何 `REV-XX` 測試追溯**：`code.p06` 會對 `revision_log.md` 中所有活躍 `REV-XX` 執行剛性覆蓋率檢核。
@{if.end}()
