# AI Agent 技能設計準則 (Skill Design Standards)

本規範定義 YSCB 生態系中所有 `SKILL.md` 與隨附 `references/*.md` 的結構、精簡度與維護紀律。

## 1. 漸進式揭露 (Progressive Disclosure)

- `SKILL.md` 主體應保持精實（原則 `<= 120` 行），僅保留觸發條件、核心工作流骨架與必要紅線；長篇清單、評分標準與細部規則拆至 `./references/*.md` 並於主體內以標準相對連結引導按需載入。
- 每份 `references/*.md` 必須在所屬 `SKILL.md` 中至少被引用一次，杜絕無人可達的孤兒參考檔。

## 2. Frontmatter 與觸發邊界

- 頂部 YAML Frontmatter 僅允許 `name`、`description` 與可選宿主專屬欄位（如 `context`）。
- **軌跡 A（被動攔截技能）**：`description` 須精確寫明觸發情境與工具攔截點。
- **軌跡 B-Strict（主動顯式技能）**：`description` 明確標示「僅於顯式輸入對應指令時觸發，嚴禁主動觸發」。

## 3. 零領域污染與可攜性

- 嚴禁硬編碼特定本機絕對路徑或單一宿主專屬工具名稱，統一透過 `@{literal.begin}()@{locale}(...)@{literal.end}()` 與 `@{literal.begin}()@{path}(...)@{literal.end}()` 編譯期解析。
