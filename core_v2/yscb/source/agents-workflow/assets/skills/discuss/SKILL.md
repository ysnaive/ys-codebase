---
name: discuss
description: 執行需求邊界釐清、5-Whys 根因分析與候選方案討論卡。觸發情境：顯式呼叫、連續 2 次修復失敗、或修改觸及未授權邊界與契約衝突時。
---

# 決策討論與 5-Whys 根因歸因 (Discuss)

## 1. 執行流程

1. 確認當前計畫是否已有活躍 `aw.discuss` 步階；若為途中遇阻插隊，執行 `yscb aw plan insert aw.discuss@<topic>`。
2. 依 [workflow-sop/references/discuss.md](@{path}("skill://workflow-sop/references/discuss.md")) 執行客觀事實驗證與 5-Whys 根因拆解。
3. 呈遞精簡候選方案對比表（附推薦方案與取捨理由），等待開發者拍板後寫入 `DR-XX` 並執行 `yscb aw plan check`。
