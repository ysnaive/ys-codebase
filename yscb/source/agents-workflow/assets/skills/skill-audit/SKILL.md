---
name: skill-audit
description: 針對既有 Skill（單支快審或全倉多面向審計）執行五維度靜態診斷與漸進式揭露審查。僅於顯式輸入 @{skill}("skill-audit") 時觸發，嚴禁主動觸發。
---

# AI Agent 技能多面向審計預設 (`skill-audit`)

本技能依據 `@{path}("aw.standard://SkillDesignStandards.md")` 與 [audit-rubric.md](./references/audit-rubric.md)，針對既有 Skill（`SKILL.md` 及附屬 `references/`、`scripts/`）執行五維度純唯讀診斷。**本技能聚焦審計與分級報告，不自帶硬綁定重構流程**；獲開發者確認後，單支可直接微調或走 `aw.revision`，多支／全倉建議串接 `aw.batch` 並按需引用 [refactoring-patterns.md](./references/refactoring-patterns.md) 與 [ab-eval-guide.md](./references/ab-eval-guide.md)。

## 1. 觸發邊界與雙軌審計模式

- **純顯式觸發（B-Strict）**：僅於開發者顯式呼叫 @{skill}("skill-audit") 時啟動，嚴禁主動觸發；新建 Skill 請改用 @{skill}("skill-creator")。
- **雙軌審計分流**（未明確指定目標範圍時先詢問鎖定）：
  - **軌道 A（單支 Skill 輕量快審 — 免建 `plans/`）**：僅審計單一目標 Skill 時，直接於對話中完成五維度診斷、假陽性反詰與分級審查報告卡並 End Turn，免立項建檔。
  - **軌道 B（多支／全倉多面向審計 — 走 `aw.research`）**：審計 2 支以上或全倉技能組合時，以 `@{task}("agents-workflow.plan_new") <slug> -s aw.research@skill-audit --model "<Model>"`（或原地 `plan add aw.research@skill-audit`）依 @{skill}("workflow-research") 三步調研流推進，於 `R{NN}_skill-audit.md` 落檔。

## 2. 五維度審計與反詰流程

**強制前置閱讀**：讀取 `@{path}("aw.standard://SkillDesignStandards.md")` 與 [audit-rubric.md](./references/audit-rubric.md)。

```markdown
skill-audit 審計檢核表：
- [ ] frame（§1）：確認目標 Skill(s) 與分流軌道（單支免立項快審 vs. 多支 aw.research@skill-audit）
- [ ] analyze（§2）：盤點檔案／行數預算與跨技能重疊 → 逐維度審查 ① Metadata 與觸發、② 上下文經濟與漸進式揭露、③ 控制自由度與跨宿主巨集可攜性、④ 檢核閉環、⑤ 資安防護 → 反向反詰保留守門條件、巨集（@{literal.begin}()@{slot}/@{path}/@{locale}/@{skill}@{literal.end}()）與相對連結且無過擬合
- [ ] conclude（§3）：輸出 Critical / Warning / Suggestion 分級審查報告卡並立即 End Turn 等待後續指示
```

### 輸出格式：分級審查報告卡（強制 End Turn）

```markdown
## Skill 分級審查報告：[skill-name / 全倉 N 支]
- **行數與健康評級**：[X 行 | 通過 / 建議重構 / 發現嚴重風險]
- **核心瓶頸**：[1–2 句摘要]
### 1. Critical（必須修正：YAML 崩潰、觸發失效、孤兒／死鏈、巨集誤用或資安風險）
### 2. Warning（建議修正：主體膨脹、硬編碼宿主工具、跨技能重複或缺乏驗證閉環）
### 3. Suggestion（進階打磨：自由度校準、檢核表、長檔目錄或 Gotchas 補強）
- **後續建議**：[單支直接微調／`aw.revision`，多支串接 `aw.batch`；實施期按需讀取 `refactoring-patterns.md` 與 `ab-eval-guide.md`，收尾依序跑 `@{task}("agents-workflow.compile_cmd")`@{if.begin}(module="dev") → `@{task}("dev.check") <mod> --strict`（模組）@{if.end}() → `@{task}("agents-workflow.release_cmd")`]
- **待確認**：請確認欲採納項目、驗證深度（純靜態驗證 vs. 附 A/B 評測 `ab-eval-guide.md`）與後續執行方式？
```

@{slot}("SKILL_AUDIT_STANDARDS")

## 常見踩坑指南 (Gotchas)

- **切勿在審查報告獲拍板前直接改寫受審 Skill**：本技能為純唯讀審計，寫檔一律待確認後執行。
- **切勿建議為失敗案例硬塞原句造成過擬合，或誤刪既有巨集與 `## 常見踩坑指南 (Gotchas)`**：`description` 應提煉通用意圖邊界，防坑守則保留於 `SKILL.md` 主檔尾部。
