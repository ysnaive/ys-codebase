# 技能漸進式揭露重構模式 (Refactoring Patterns)

- **長表下沉**：將超過 15 行之檢查量表、詳細指令範例或邊界矩陣移至 `./references/<topic>.md`，於主體留一句摘要與相對連結。
- **跨模組插槽解耦**：將特定領域條文抽離為 `@{literal.begin}()@{slot}("TOKEN")@{literal.end}()` 錨點，讓領域模組以 `inserts` 注入而非硬編於基座技能。
- **條件編譯瘦身**：針對特定宿主或選配開關才生效之段落，以 `@{literal.begin}()@{if.begin}(...) ... @{if.end}()@{literal.end}()` 包覆，令停用時編譯自動剔除。
