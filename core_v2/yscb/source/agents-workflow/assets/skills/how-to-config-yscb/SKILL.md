---
name: how-to-config-yscb
description: 盤點與診斷專案內 YSCB 各模組組態、空間映射及多宿主物化設定，並於確認後協助修正。僅於顯式要求檢查與設定工具包組態時觸發。
---

# YSCB 2.0 組態盤點與健檢指南 (How To Config YSCB)

## 1. 基座組態檢核項目 (`config://agents-workflow`)

- `release_targets`：核對活躍宿主清單（內建 `antigravity`、`claude`、`opencode`、`codex`），個人偏好寫入 `config.local.json`。
- `skill_prefix` / `skill_postfix`：確認受管技能前後綴命名是否符合團隊慣例且無碰撞。
- `paths.{plans,archived,roadmap,docs}`：確認四大工作流目錄之語意 URI 指向正確專案位置。
- 執行 `yscb aw compile` 確認 9 大靜態門禁 0 錯 0 警告。

## 2. 擴充模組組態健檢項目

@{slot}("HOW_TO_CONFIG_MODULES")
