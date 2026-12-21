---
name: skill-optimizer
description: 針對既有 Skill 執行五維度靜態診斷、漸進式揭露無損重構與 A/B 基準評測生成。僅於顯式輸入指令時觸發，嚴禁主動觸發。
---

# AI Agent 技能審查與漸進式揭露優化器 (Skill Optimizer)

本技能依據 `@{path}("standard://SkillDesignStandards.md")` 與資安最佳實踐，針對**既有 Skill（`SKILL.md` 及附屬 `references/`、`scripts/`）**執行五維度診斷、無損重構與可選 A/B 評測。

---

## 適用情境與排除邊界 (`B-Strict`)

- **觸發邊界**：**100% 純顯式觸發（B-Strict）**，嚴禁於一般對話主動觸發。
- **排除情境**：從零建立新 Skill 或插槽注入請改用 @{skill}("skill-creator")；日常業務開發請走 @{skill}("new-plan")。

---

## 三大核心護欄 (Core Guardrails)

1. **功能等價與零語意流失 (Functional Equivalence)**：僅優化觸發精準度、結構清晰度與 Token 效率，嚴禁刪減既有守門條件、熔斷規則、驗證命令或狀態卡核心欄位。
2. **巨集與連結完整性保護 (Macro & Link Integrity)**：受審 Skill 內既有之 `@{literal.begin}()@{slot}@{literal.end}()`、`@{literal.begin}()@{path}@{literal.end}()`、`@{literal.begin}()@{locale}@{literal.end}()`、`@{literal.begin}()@{skill}@{literal.end}()` 與相對連結必須 **100% 原樣保留**，嚴禁誤刪或破壞。
3. **強制討論卡點 (Mandatory Discussion Gate)**：動手修改前必先提交「分級審查報告卡」並確認收尾模式（模式 A 或模式 B），獲拍板後方可寫檔。

---

## 執行步驟（四階段優化檢核表）

```markdown
skill-optimizer 四階段進度檢核表：
- [ ] 階段一：盤點目標 Skill 目錄檔案，確認收尾模式（模式 A 純靜態重構 vs. 模式 B 附加 A/B 評測）
- [ ] 階段二：精讀 SkillDesignStandards.md 與 audit-rubric.md，輸出「分級審查報告卡」並 End Turn
- [ ] 階段三：獲確認後依 refactoring-patterns.md 執行無損重構，通過編譯驗證守門
- [ ] 階段四：依選定模式收尾（模式 A 最終合規核對 / 模式 B 依 ab-eval-guide.md 產出評測套件）
```

### 階段一：盤點與模式選擇 (Mode A vs. Mode B)

透過 `@{locale}("agent_tool.view_file")` 讀取目標 Skill 目錄全貌，並確認收尾模式：
- **模式 A（純靜態重構交付）**：產出重構後之 `SKILL.md`、`references/` 與精簡變更摘要。
- **模式 B（靜態重構 + A/B 基準評測）**：額外依 [ab-eval-guide.md](./references/ab-eval-guide.md) 產出觸發測試集（`trigger_evals.json`）、功能斷言集（`evals.json`）與 `benchmark.json`。

### 階段二：五維度靜態審查與分級報告卡（強制 End Turn）

**[!] 強制前置讀取**：先讀取 `@{path}("standard://SkillDesignStandards.md")` 與 [audit-rubric.md](./references/audit-rubric.md)，逐項掃描：① Metadata 與觸發精準度、② 上下文經濟與漸進式揭露、③ 控制自由度與跨宿主巨集可攜性、④ 工作流檢核與狀態卡閉環、⑤ 資安與供應鏈防護。完成後輸出以下報告卡並**立即 End Turn**：

```markdown
## Skill 分級審查報告：[skill-name]
- **行數與健康評級**：[X 行 | 通過 / 建議重構 / 發現嚴重風險]
- **核心瓶頸**：[1–2 句摘要]

### 1. Critical（必須修正：YAML 崩潰、觸發失效、孤兒/死鏈、巨集誤用或資安風險）
- **[維度] 問題標題**（位置）：診斷與修復方案
### 2. Warning（建議修正：主體膨脹、硬編碼宿主工具、跨技能重複或缺乏驗證閉環）
- **[維度] 問題標題**（位置）：診斷與修復方案
### 3. Suggestion（進階打磨：自由度校準、檢核表、長檔目錄或 Gotchas 補強）
- **[維度] 問題標題**（位置）：診斷與修復方案

- **待確認**：是否採納上述修改，並選擇收尾模式為 **[模式 A]** 或 **[模式 B]**？
```

### 階段三：無損重構與編譯驗證

獲確認後讀取 [refactoring-patterns.md](./references/refactoring-patterns.md)（若屬 YSCB 託管技能，一併載入 `@{path}("standard://YscbSkillDesignToolStandards.md")`）執行重構：重寫雙軌 `description`、下沉長表至單層 `references/`、替換硬編碼工具名與路徑巨集、保護所有 `@{literal.begin}()@{slot}(...)@{literal.end}()`；完成後透過 `@{locale}("agent_tool.run_command")` 執行 `@{task}("agents-workflow.compile_cmd")` 與 `@{task}("agents-workflow.release_cmd") --dry-run` 確認 0 Error / 0 Warning。

### 階段四：分流收尾

- **模式 A**：核對最終清單（`name` / `description` 合規、`SKILL.md` ≤ 115 行、零孤兒參考檔、既有巨集與規則 100% 無損保留）後交付變更摘要。
- **模式 B**：讀取 [ab-eval-guide.md](./references/ab-eval-guide.md)，建置 `evals/{trigger_evals.json,evals.json,benchmark.json}` 驗證觸發與品質正向增益。

@{slot}("SKILL_OPTIMIZER_STANDARDS")

---

## 常見踩坑指南 (Gotchas)

- **切勿針對失敗測試題硬塞字眼造成過擬合 (Overfitting)**：優化 `description` 應提煉通用任務意圖邊界，嚴禁把單一失敗測試句原文貼入描述。
- **切勿將 `## 常見踩坑指南 (Gotchas)` 拆分至外部參考檔**：Agent 踩坑前不會預知去翻外部手冊，核心防坑規則必須留在 `SKILL.md` 主檔尾部。
