---
name: auto
description: 針對決策已確認之計畫自動連續巡航多個步階與子計畫直至機器停靠門禁或計畫完結。僅於顯式輸入 @{skill}("auto") 時觸發，嚴禁主動觸發。
---

# 自動連續巡航引擎 (`auto`)

用於核心決策已拍板之任務，在單一授權回合內沿 `plan.md`（及授權之 `aw.sub-plan`）連續推進步階直至機器停靠門禁或完結；帳本與門禁一律遵循 @{skill}("plan")。

## 1. 進場模式引導表與 `--auto` 旗標紀律

- **啟動前提**：僅於開發者顯式呼叫 @{skill}("auto") 且需求與排除邊界已確認時啟動（未釐清先依 @{skill}("discuss") 收斂並 End Turn；僅恢復中斷現場改用 @{skill}("continue")）。
- **`--auto` 與多計畫隔離紀律**：巡航期間所有 `plan new/add/insert/check` **一律附加 `--auto`**，未獲顯式授權嚴禁附加。若工作區並存多計畫或平行推進非主計畫，新建必附 `--no-active` 且全程顯式帶 `-p <plan_rel>`（含 `aw.sub-plan` 切入），嚴禁擅跑 `plan set-active` 搶奪其他對話焦點。

| 當前進場狀態 | 首步動作（皆附加 `--auto`） | 後續巡航與停靠邊界 |
| :--- | :--- | :--- |
| **① 尚無對應活躍計畫**<br>*(明確需求首輪，或純對話剛拍板)* | 依 @{skill}("plan") 跑 `plan new <slug> -s <workflow> --auto --model "<Model>"`（直接掛目標交付流，將共識固化為 `DR-01..NN`） | 依 CLI 回報之 `Output`/`Guide`/`Skills` 與 §4 領域手冊連推至停靠門禁 |
| **② 停駐於前置決策步階**<br>*(如 `aw.discuss` `[WAITING_APPROVAL]`)* | 已拍板則回填 `DR-XX`、勾 `[x]`、`plan check --auto` 過站，再 `plan add <workflow> --auto`（未拍板嚴禁啟動） | 接續交付流連推至停靠門禁 |
| **③ 已於交付流中繼步階**<br>*(中途改切 @{skill}("auto"))* | 跑 `plan check --auto` 鎖定前沿與既有產物 | 保留已完成產物，後續相鄰步階依 CLI `Guide:` 與 §4 領域手冊續推 |
| **④ `aw.batch` 已簽核藍圖** | 確認 `batch_blueprint.md` 已過站，依序切入 `aw.sub-plan` 並帶 `--auto` 推進 | 中繼子計畫適用 §2 規則 4 豁免，統一收斂至 `aw.batch-review` |
| **⑤ 單步／通用調研**<br>*(如 `aw.revision`、`aw.research`)* | `plan new`/`add` 掛載並附 `--auto`，按 `Guide:` 連續落檔 | `aw.research` 推進至結論報告後停靠；未獲明確結案指令不預掛 `aw.close` |

## 2. 四大熔斷與零偽停靠鐵律

1. **零臆測熔斷**：規格歧義或邊界未定義時不腦補，即刻提問確認。
2. **雙擊與越界熔斷（Two-Strike → @{skill}("discuss")）**：同一檢查／實作／驗證連敗 2 次或觸及未授權契約／範疇時，轉入 @{skill}("discuss") 模式 B 歸因。
3. **零偽停靠與人工簽核紅線**：僅當 `@{task}("agents-workflow.plan_check")`（附 `--auto`）回報 `[WAITING_APPROVAL]`/`[PAUSED]`/`IDLE`/`CLOSED` 始得宣告停靠並 End Turn；嚴禁自創假停靠、擅跑 `@{task}("agents-workflow.plan_archive")` 或未獲授權代勾人工簽核框（唯有規則 4 之已簽核 `aw.batch` 藍圖預授權中繼子計畫，或開發者明示豁免人工驗收時，方可依 §4 領域手冊標註豁免核准態並續推）。
4. **跨 `aw.sub-plan` 硬停與 `aw.batch` 例外**：巡航多子計畫預設任一觸及 `[WAITING_APPROVAL]` 即硬停；唯有 `aw.batch` 且 `batch_blueprint.md` 已簽核授權時，中繼子計畫可豁免逐站人工簽核停靠（仍須 100% 跑通自身交付、門禁與實機驗證），異常按 Blocking（轉 @{skill}("discuss")）與 Non-Blocking（記 `deferred_issues.md` `DI-XX` 續推）分流（詳見 `@{path}("skill://plan/references/batch_plan.md")`）。

## 3. 連續巡航檢核表

```markdown
auto 巡航檢核表：
- [ ] 1. 跑 `@{task}("agents-workflow.plan_status")` 對應 §1 進場狀態執行首步（皆附 `--auto`），再讀 §4 領域手冊
- [ ] 2. 每進前沿先讀 CLI（`--auto`）回報之 `Guide:` 與 `Skills:`（若 §4 領域手冊另定義合併推進軌道則依其辦理），確實落地產物與實機驗證
- [ ] 3. 遇 `aw.sub-plan` 時勿重跑 `plan new --parent`（引擎已 JIT 建空 `IDLE` 子帳本但不切 `active_plan`），改以 `plan set-active <parent>/sub_<NN>_<slug>`（或 `-p`）切入並 `plan add <workflow> --auto`，子計畫 `aw.close` 後切回父計畫過站
- [ ] 4. 收尾跑 `@{task}("agents-workflow.plan_check", detail="usage")`（帶 `--auto` 與 `--model`）確認機器停靠態，輸出 §5 狀態卡並 End Turn
```

## 4. 領域連續推進規則

@{slot}("AUTO_DOMAIN_RULES")

## 5. 抵達守門點狀態卡（強制 End Turn）

```markdown
### [AUTO] 連續巡航已抵達停靠守門點
- **活躍計畫**：`<plan_rel>`（`plan.md`）
- **已過站步階**：[列出經 `plan check --auto` 通過之步階]
- **當前停靠狀態**：[`[WAITING_APPROVAL]` / `[PAUSED]` / `IDLE` / `CLOSED` + 前沿步階與產出路徑]
- **待確認事項**：請確認驗收裁定（依領域手冊標定通過／豁免／退回）以及後續是否直接 `aw.close` 結案（或維持 `IDLE` 延續迭代）？
```

## 常見踩坑指南 (Gotchas)

- **中場拍板切勿跳過立項直接改檔**：純對話收斂獲准 @{skill}("auto") 後，首步仍是依 §1 狀態 ① 建立 `plans/` 容器（帶 `--auto`）再動手。
- **逐站推進勿略過增量 `plan check`**（僅 §4 領域手冊明文授權之合併推進軌道除外）。
