# YSCB 2.0 技能與模板巨集工具規範 (YSCB Skill Design Tool Standards)

@{ignore.begin}()
Maintainer Note: 本規範於編譯期會透過 literal 區間保護所有巨集語法教學範例，確保範例原樣輸出。
@{ignore.end}()

本規範定義 `agents-workflow` 2.0 雙階段巨集編譯器之標準語法與擴充點規範，供模組與專案客製化技能、規範與模板時查閱。

## 1. 統一巨集語法

所有巨集均採 `@{literal.begin}()@{fn}(args...)@{literal.end}()`（單點呼叫）或 `@{literal.begin}()@{fn.begin}(...) ... @{fn.end}()@{literal.end}()`（區間語法），引數僅限純字面量 `str`、`int`、`bool`。

### Stage 1（靜態組裝與預處理）
- `@{literal.begin}()@{ignore.begin}() ... @{ignore.end}()@{literal.end}()`：維護者內部備註，編譯期無痕剝除。
- `@{literal.begin}()@{slot}("TOKEN_NAME")@{literal.end}()`：展開具名插槽之 `inserts`（支援 `below`、`above`、`replace`）。
- `@{literal.begin}()@{include}("module://.../fragment.md")@{literal.end}()`：靜態展開複用片段（內建循環依賴防呆）。

### Stage 2（條件編譯、多宿主並聯與語意解析）
- `@{literal.begin}()@{literal.begin}() ... @{literal.end}()@{literal.end}()`：原樣保護巨集教學文字，支援同種巢狀計數。
- `@{literal.begin}()@{if.begin}(target="claude") ... @{if.elif}(...) ... @{if.else}() ... @{if.end}()@{literal.end}()`：支援 `target`、`module`、`has_skill`、`config="mod:key"` 條件編譯。
- `@{literal.begin}()@{path}("standard://AgentsStandards.md")@{literal.end}()`：解析任意 VFS URI 或 `skill://<id>/...` 為跨平台 POSIX 相對路徑。
- `@{literal.begin}()@{locale}("agent_tool.view_file")@{literal.end}()`：依活躍宿主方言（`antigravity`/`claude`/`opencode`/`codex`）展開對應工具名詞。
- `@{literal.begin}()@{skill}("discuss")@{literal.end}()`：依宿主與前後綴設定輸出觸發語法（如 `/discuss`、`@discuss`、`$discuss`）。

## 2. 靜態驗證守門

編寫完畢後，請執行 `yscb aw compile` 或 `yscb dev check <module> --strict` 驗證 9 大靜態門禁（含未定義巨集、Schema 鍵值、Locale 缺鍵、YAML Frontmatter 與孤兒 `references/*.md`）。
