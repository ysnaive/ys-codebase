# Skill 重構模式與 Core 2.0 巨集優化範本 (Refactoring Patterns)

## 目錄 (Contents)

- [模式一：重寫雙軌高精準度 `description`（A1 / B-Strict / B-Assist）](#模式一重寫雙軌高精準度-descriptiona1--b-strict--b-assist)
- [模式二：修復 YAML 特殊字元崩潰與保護 2.0 巨集](#模式二修復-yaml-特殊字元崩潰與保護-20-巨集)
- [模式三：剔除模型常識與跨技能重複條文](#模式三剔除模型常識與跨技能重複條文)
- [模式四：漸進式揭露單層拆分與明確載入條件](#模式四漸進式揭露單層拆分與明確載入條件)
- [模式五：以 `locale` 巨集解除宿主硬編碼並附唯讀備援](#模式五以-locale-巨集解除宿主硬編碼並附唯讀備援)
- [模式六：校準控制自由度並補上因果理由 (Explain Why)](#模式六校準控制自由度並補上因果理由-explain-why)
- [模式七：植入進度檢核表與「規劃-驗證-執行」閉環](#模式七植入進度檢核表與規劃-驗證-執行閉環)
- [模式八：收斂 `## 常見踩坑指南 (Gotchas)` 至主檔尾部](#模式八收斂-常見踩坑指南-gotchas-至主檔尾部)
- [模式九：Core 2.0 插槽解耦與條件編譯瘦身](#模式九core-20-插槽解耦與條件編譯瘦身)

於 `skill-audit` 審計獲拍板並轉入下游交付流（如 `aw.revision` 或 `aw.batch`）執行無損重構時，依診斷問題套用下列模式（所有巨集示範均已受 `literal` 保護）：

---

## 模式一：重寫雙軌高精準度 `description`（A1 / B-Strict / B-Assist）

**修改前（缺輸入輸出標的、依賴隱含外部規範且邊界模糊）**：
```yaml
description: 文檔與計畫規範手冊。依循專案規範處理文檔與進度恢復。
```

**修改後（軌跡 A — A1 正向邊界；軌跡 B — B-Strict / B-Assist 分級鎖定）**：
```yaml
# 軌跡 A（被動環境觸發 — 明確標的 + 觸發情境，不點名其他技能）
description: 撰寫、組織與審校專案系統知識庫文檔（docs/ 之全域總覽、主題手冊與 DESIGN_NOTES）。觸發情境：查閱或更新 docs/ 知識庫文檔，或執行結案知識庫對齊審查前。

# 軌跡 B-Strict（高風險/長流程 — 純顯式觸發）
description: 針對既有 Skill 執行五維度靜態診斷與漸進式揭露審計。僅於顯式輸入指令時觸發，嚴禁主動觸發。

# 軌跡 B-Assist（會話/輔助指令 — 顯式或明確委託）
description: 透過盲眼子代理執行無假設探索、冷眼審查與反方查驗。僅於顯式輸入指令或明確要求透過盲眼子代理執行任務時觸發。
```

---

## 模式二：修復 YAML 特殊字元崩潰與保護 2.0 巨集

**修改前（保留字元 `[` 未加引號導致 YAML 解析失敗）**：
```yaml
name: example-skill
description: [!] 授權守門技能，嚴禁主動觸發！
```

**修改後（合法 YAML 字串，且內文所有示範巨集均以 `literal` 保護）**：
```yaml
name: example-skill
description: "授權守門技能（Example）。僅於顯式輸入指令時觸發，嚴禁主動觸發。"
```

---

## 模式三：剔除模型常識與跨技能重複條文

- 刪除基礎語法或常見工具安裝教學，僅留專案專屬慣例與硬約束。
- 刪除重複抄寫的中央標準條文，改以 `@{literal.begin}()@{path}("aw.standard://AgentsStandards.md")@{literal.end}()` 或 `@{literal.begin}()@{skill}("plan")@{literal.end}()` 單點委派。

---

## 模式四：漸進式揭露單層拆分與明確載入條件

將超過 15 行的量表、範本或參數矩陣移至 `./references/<topic>.md`（超過 100 行加 `## 目錄 (Contents)`），於 `SKILL.md` 綁定具體載入條件：

**修改前**：`本技能包含 references/guide.md 供參考。`
**修改後**：`需要撰寫或審校知識庫文檔前，必須先讀取 [author_guide_and_checklist.md](./references/author_guide_and_checklist.md)。`

---

## 模式五：以 `locale` 巨集解除宿主硬編碼並附唯讀備援

**修改前**：`請用 view_file 讀檔，並用 Bash 工具跑狀態查詢 CLI。`
**修改後**：
```markdown
- **預設方式**：透過 `@{literal.begin}()@{locale}("agent_tool.run_command")@{literal.end}()` 執行 `@{literal.begin}()@{task}("agents-workflow.plan_status")@{literal.end}()`。
- **唯讀備援**：若處於純唯讀沙盒，改以 `@{literal.begin}()@{locale}("agent_tool.view_file")@{literal.end}()` 檢視目錄大綱。
```

---

## 模式六：校準控制自由度並補上因果理由 (Explain Why)

以「精確約束 + 1 句技術原因」取代大寫禁令牆：
```markdown
1. **指令單行化**：調用終端工具嚴禁夾帶未轉義換行 `\n`，避免觸發 PTY 次級提示字元導致卡死。
2. **確認先於寫檔**：先輸出提案卡並 End Turn，因為未經核准即改寫組態容易覆蓋本機環境設定。
```

---

## 模式七：植入進度檢核表與「規劃-驗證-執行」閉環

在 3 步以上工作流開頭加入可勾選檢核表，並於寫入與發布前設置確認與靜態校驗卡點：
```markdown
- [ ] Step 1：唯讀探勘與診斷
- [ ] Step 2：呈遞提案卡並 End Turn 等待拍板
- [ ] Step 3：寫檔並執行 `@{literal.begin}()@{task}("agents-workflow.compile_cmd")@{literal.end}()` -> `@{literal.begin}()@{task}("agents-workflow.release_cmd")@{literal.end}()` 驗證
```

---

## 模式八：收斂 `## 常見踩坑指南 (Gotchas)` 至主檔尾部

於 `SKILL.md` 底部保留 2–3 條高價值防坑條目（每條 1–2 句，涵蓋「禁止動作 + 原因 + 正解」），絕不拆至外部檔。

---

## 模式九：Core 2.0 插槽解耦與條件編譯瘦身

1. **跨模組插槽解耦**：將領域專屬條文抽離為 `@{literal.begin}()@{slot}("DOMAIN_TOKEN")@{literal.end}()`，由領域模組透過 `inserts` 注入而非硬編於基座技能。
2. **條件編譯零膨脹**：對選配模組、特定宿主或組態開關才生效之段落，以條件巨集包覆，未啟用時編譯期自動剔除零殘留：

```markdown
@{literal.begin}()@{if.begin}(has_skill="standards-docs")
- 維護專案知識庫文檔前須遵循 @{skill}("standards-docs")。
@{if.end}()@{literal.end}()
```
