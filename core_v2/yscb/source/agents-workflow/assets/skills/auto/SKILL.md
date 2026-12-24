---
name: auto
description: 針對決策已確認之計畫自動連續巡航多個步階與子計畫直至機器停靠門禁或計畫完結。僅於顯式輸入 @{skill}("auto") 時觸發，嚴禁主動觸發。
---

# 自動連續巡航引擎 (Auto Continuous Cruiser)

本技能用於核心決策已拍板之任務，在單一授權回合內沿 `plan.md` 時間軸（及授權之 `aw.sub-plan` 子計畫序列）連續推進步階，直至抵達機器停靠門禁或完結狀態；所有帳本、模板與門禁一律嚴格遵循 @{skill}("plan")。

## 1. 適用情境與進場模式引導表 (Entry & Mode Routing)

- **啟動鐵律**：僅於開發者顯式呼叫 @{skill}("auto")，且核心需求與排除邊界已確認時啟動；若核心目標仍待釐清，先依 @{skill}("discuss") 收斂並 End Turn。
- **`--auto` 旗標紀律**：處於 @{skill}("auto") 巡航期間，所有 `plan new`／`plan add`／`plan insert`／`plan check` **一律附加 `--auto`**，將自動模式上下文透傳予步階參考文獻與下游門禁（未獲顯式授權時嚴禁附加）。若僅需恢復中斷現場或消費 `handoff.md`，改用 @{skill}("continue")。

| 當前進場狀態 | 首步動作（皆附加 `--auto`） | 後續巡航模式與停靠邊界 |
| :--- | :--- | :--- |
| **① 尚無對應活躍計畫**<br>*(明確需求首輪，或純對話剛獲拍板)* | 依 @{skill}("plan") 執行 `plan new <slug> -s <workflow> --auto --model "<Model>"`（直接掛目標交付流，將已拍板共識固化為 `DR-01..NN`） | 依 CLI 回報之 `Output`／`Guide`／`Skills` 與 §4 領域手冊連續推進至停靠門禁 |
| **② 停駐於前置決策步階**<br>*(如 `aw.discuss` `[WAITING_APPROVAL]`)* | 已拍板則回填 `DR-XX`、勾選 `[x]`、跑 `plan check --auto` 過站，再 `plan add <workflow> --auto`；**未拍板嚴禁啟動** | 接續新掛載之交付流連續推進至停靠門禁 |
| **③ 已於交付流中繼步階**<br>*(例：已完成 P01/P02 改切 `/auto`)* | 執行 `plan check --auto` 鎖定當前前沿與既有分檔 | 保留既有已過站分檔，未完成之相鄰步階依 §4 領域手冊續推 |
| **④ `aw.batch` 批量多子計畫**<br>*(已簽核 `batch_blueprint.md`)* | 確認藍圖已過站，依序切入各 `aw.sub-plan` 並以 `--auto` 掛載與推進 | 中繼子計畫適用 §2 規則 4 豁免，異常分流 Blocking／Non-Blocking，收斂至 `aw.batch-review` |
| **⑤ 單步／通用調研工作流**<br>*(如 `aw.revision`、`aw.research`)* | `plan new`/`plan add` 掛載並附 `--auto`，按步階 `Guide:` 連續落檔 | `aw.research` 推進至結論報告後停靠；`aw.close` 未獲明確結案指令不預掛 |

## 2. 四大熔斷與零偽停靠鐵律 (Circuit Breakers)

連續巡航中遇以下任一條件須立即停手（避免基於錯誤假設連鎖返工或跳過人工把關）：

1. **零臆測熔斷**：規格歧義或邊界未定義時不腦補，立即提問確認。
2. **雙擊與越界熔斷（Two-Strike → @{skill}("discuss")）**：同一檢查／實作／驗證連敗 2 次，或改動超出授權範疇與外部契約時，轉入 @{skill}("discuss") 模式 B 做 5-Whys 歸因。
3. **零偽停靠鐵律**：僅當 `@{task}("agents-workflow.plan_check")`（附 `--auto`）回報 `[WAITING_APPROVAL]` / `[PAUSED]` / `IDLE` / `CLOSED` 始得宣告抵達停靠並 End Turn；禁止驗證未過即自創假停靠點、禁止擅跑 `@{task}("agents-workflow.plan_archive")`，亦禁止未獲授權代勾人工簽核框（唯有下文規則 4 之 `aw.batch` 已簽核藍圖預授權之中繼子計畫，或開發者明示免測之計畫，方可勾選 `[跳過/免測]` 續推）。
4. **跨 `aw.sub-plan` 硬停與 `aw.batch` 批次例外**：巡航多個 `aw.sub-plan@<slug>#<NN>` 時，預設任一子計畫觸及 `[WAITING_APPROVAL]` 即硬停並 End Turn。唯有採 `aw.batch` 且 `aw.batch-plan`（`batch_blueprint.md`）已獲開發者簽核授權時，中繼子計畫可豁免逐站人工 UX 停靠（但仍須 100% 跑通自身交付、門禁與實機驗證），統一收斂至 `aw.batch-review`；遇異常須先做阻斷評估——**Blocking**（影響後續子計畫契約／依賴／正確性）立即停手轉 @{skill}("discuss")，**Non-Blocking** 登記至母計畫 `deferred_issues.md`（`DI-XX`）後跳過續推（詳見 `@{path}("skill://plan/references/batch_plan.md")`）。

## 3. 連續巡航檢核表

```markdown
auto 巡航檢核表：
- [ ] 1. 先跑 `@{task}("agents-workflow.plan_status")` 判定上表 §1 進場狀態（尚無計畫先依 @{skill}("plan") `plan new ... --auto`；已有計畫跑 `plan check --auto`），再讀取下方 §4 對應之領域手冊
- [ ] 2. 每進前沿步階先讀 CLI（`--auto` 模式）回報之 `Guide:` 與 `Skills:`（採用 §4 合併載體軌道時依該手冊），確實落地產物與實機驗證（不猜指令、不空跑充數）
- [ ] 3. 遇 `aw.sub-plan` 切換至子計畫巡航（預設遇 `[WAITING_APPROVAL]` 硬停；僅簽核後之 `aw.batch` 適用規則 4 豁免），子計畫 `CLOSED` 後回父計畫過站
- [ ] 4. 結束前跑 `@{task}("agents-workflow.plan_check", detail="usage")`（帶 `--auto` 與 `--model`）確認機器停靠態，輸出極簡抵達卡並 End Turn
```

## 4. 領域連續推進規則

@{slot}("AUTO_DOMAIN_RULES")

## 5. 抵達守門點極簡狀態卡（強制 End Turn）

```markdown
### [AUTO] 連續巡航已抵達停靠守門點
- **活躍計畫**：`<plan_rel>`（`plan.md`）
- **已過站步階**：[列出本次經 `plan check --auto` 驗證通過之步階清單]
- **當前停靠狀態**：[`[WAITING_APPROVAL]` / `[PAUSED]` / `IDLE` / `CLOSED` + 前沿步階與產出路徑]
- **待確認事項**：請確認驗收結果或指示後續流轉方向
```

## 常見踩坑指南 (Gotchas)

- **切勿未經顯式呼叫就主動連推多步或附加 `--auto`**：常規互動下每完成關鍵節點應依 @{skill}("plan") End Turn，唯有顯式觸發 @{skill}("auto") 才啟用連續巡航與 `--auto`。
- **中場拍板後切勿跳過計畫立項直接改檔**：純對話收斂獲准 `/auto` 後，第一步仍是依 §1 狀態 ① 建立 `plans/` 容器（帶 `--auto`）再動手。
- **切勿略過增量 `@{task}("agents-workflow.plan_check")` 到最後才一次檢查（除非採用 §4 顯式核准之合併載體單次檢核軌道）**：分檔推進時每過一站立即驗證，提早攔截佔位符與結構違規。
- **切勿未獲授權即自行勾選人工簽核框或採用敷衍修補**：除規則 4 之 `aw.batch` 藍圖預授權／開發者明示免測外，人工簽核框一律保留給開發者；遇連續失敗必轉 @{skill}("discuss") 根因歸因。
