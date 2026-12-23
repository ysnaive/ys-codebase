---
name: continue
description: 消費既有計畫之 handoff.md 交接快照或萃取確定性恢復膠囊以無縫恢復進度。僅於顯式輸入 @{skill}("continue") 或明確要求接續既有計畫時觸發。
---

# 接續開發計畫與恢復現場 (Continue)

本技能用於從 `@{path}("workflow.plans://")` 中既有的未結案計畫恢復工作現場，支援 `handoff.md` 閱後即焚與無快照確定性恢復膠囊；交接規範見 `@{path}("skill://plan/references/handoff.md")`，後續推進全面遵循 @{skill}("plan")。

## 1. 適用情境與排除邊界

- **適用情境**：`@{path}("workflow.plans://")` 中存在進行中、暫停中或 `IDLE` 之計畫（含父計畫與 `sub_<NN>_<slug>` 子計畫）。
- **排除邊界**：
  - 建立全新任務計畫或排程新步階請改用 @{skill}("plan")。
  - 若目標為授權連續跑完多個後續步階，應先恢復現場確認斷點後再依開發者指令切換 @{skill}("auto")。

## 2. 狀態恢復執行檢核表

```markdown
continue 狀態恢復檢核表：
- [ ] 步驟 1：執行 `@{task}("agents-workflow.plan_status")` 確認活躍焦點，再執行 `@{task}("agents-workflow.plan_resume", detail="usage")` 消費交接快照或取得恢復膠囊
- [ ] 步驟 2：若處於無法執行終端指令之唯讀沙盒，啟動 Fallback 手動定位 `handoff.md`、`plan.md` 前沿與關聯之 `sub_<NN>_<slug>/plan.md`
- [ ] 步驟 3：強制精讀恢復回報指定之前沿參考手冊，輸出極簡接續狀態卡並銜接下一步動作
```

### 步驟 1：CLI 優先確定性恢復 (`CLI-First Resume`)
1. 執行 `@{task}("agents-workflow.plan_status")` 確認當前焦點與進行中計畫清單；若同時存在多個進行中計畫且未鎖定焦點，**嚴禁盲猜**，先向開發者詢問確認目標後執行 `@{task}("agents-workflow.plan_set_active", detail="usage")`。
2. 執行 `@{task}("agents-workflow.plan_resume", detail="usage")`（帶入 `--model`）：
   - **暫停交接消費路徑（閱後即焚）**：若前沿為暫停中之 `aw.handoff`，指令會完整輸出 `handoff.md` 全文、**自動物理刪除 `handoff.md`**、將 `aw.handoff` 標記為 `[x]` 並恢復原中斷前沿步階。
   - **確定性恢復膠囊路徑（無 `handoff.md`）**：若無暫停交接檔，指令自動從 `plan.md`、現有討論／規格檔提取當前前沿、核取方塊進度、關鍵 `DR-XX` 決策、相關檔案與最近審計事件，免除逐檔盲讀。

### 步驟 2：唯讀沙盒 Fallback（僅於無 `@{locale}("agent_tool.run_command")` 權限時）
1. 檢查目標計畫目錄是否存在 `handoff.md`；若存在則優先精讀其斷點與重啟第 1 步，並於具備寫權限後立即刪除該已消費快照。
2. 讀取 `plan.md` `## 1. Timeline` 鎖定唯一 `[/]` 前沿步階與其綁定產物；若前沿為 `aw.sub-plan@<slug>#<NN>`，依其相對連結進入對應之 `sub_<NN>_<slug>/plan.md` 定位子計畫前沿。

### 步驟 3：強制前置手冊補讀與極簡接續狀態卡
- **前置手冊鐵律**：`continue` 僅負責定位與恢復上下文；實際動手修改任何前沿產物前，**強制先精讀** `plan resume` / `plan check` 提示之 `Reference docs` / `Guide:` 與 @{skill}("plan") 對應節點契約。
- 對話僅呈遞以下極簡接續卡（嚴禁傾倒歷史文件全文）：

```markdown
### [CONTINUE] 計畫現場已恢復
- **目標計畫**：`<plan_rel>`（`plan.md`）
- **當前前沿**：[恢復後之 `[/]` 步階與產出檔案]
- **恢復依據**：[已消費並清除 `handoff.md` / 依確定性恢復膠囊重建]
- **下一步動作**：[立即展開之 1 項具體行動（中途暫停可呼叫 @{skill}("pause")）]
```

## 常見踩坑指南 (Gotchas)

- **切勿略過 `@{task}("agents-workflow.plan_resume")` 直接全文掃描專案檔案**：交接快照與恢復膠囊已濃縮關鍵斷點、陷阱與未勾選清單，跳過將導致重複踩坑並浪費大量 Token。
- **切勿在恢復後跳過前沿參考手冊直接開改**：確認斷點後必先補讀該前沿步階之 `Guide:` 契約，確保產物結構一次通過 `@{task}("agents-workflow.plan_check")`。
- **切勿未經確認就在多計畫環境自行切換焦點**：有多個進行中計畫時必須由開發者指定目標，遵守零臆測公理。
