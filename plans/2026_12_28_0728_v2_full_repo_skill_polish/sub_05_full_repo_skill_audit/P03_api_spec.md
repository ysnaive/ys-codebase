# 介面與例外契約規格 (API & Contract Specification)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

> **Signature-Only 鐵律**：本文件僅宣告公開／跨模組介面簽名、DTO 型別、前置／後置不變量與例外契約，**嚴禁預先撰寫完整函式實作體**。

---

## 1. 公開介面與型別簽名 (Public Signatures)

| 介面 / 符號名稱 | 所屬檔案路徑 | 存取層級 | 核心職責 |
| :--- | :--- | :---: | :--- |
| `_parse_scalar` | `yscb/source/agents-workflow/agents_workflow/frontmatter.py` | Internal | 嚴格解析單行 YAML 純量並拒絕未加引號之 `: ` 或尾端 `:` |
| `parse_frontmatter` | `yscb/source/agents-workflow/agents_workflow/frontmatter.py` | Internal | 於 Stage 2 解析頂部 Frontmatter，維持原有 `ParsedFrontmatter` 回傳型別 |
| `_MAX_SKILL_DESCRIPTION_CHARS` | `yscb/source/agents-workflow/agents_workflow/compiler.py` | Internal Constant | `agentskills.io` `description` 硬上限常數（`1024`） |

```python
# frontmatter.py — 現有簽名維持 100% 向後相容，收緊純量驗證不變量
def _parse_scalar(raw: str) -> object: ...
def parse_frontmatter(text: str) -> ParsedFrontmatter: ...

# compiler.py — Stage 2 Post-Expansion Frontmatter 驗證不變量
_MAX_SKILL_DESCRIPTION_CHARS: Final[int] = 1024
# 不變量：
# 1. fm_desc 必須為非空字串；
# 2. "<" not in desc_clean and ">" not in desc_clean；
# 3. len(desc_clean) <= _MAX_SKILL_DESCRIPTION_CHARS；
# 違規時產出 MacroDiagnostic(call_id=f"fm:{sid}", message=...) 阻斷編譯。
```

---

## 2. 錯誤與例外契約 (Error & Exception Contracts)

| 錯誤碼 / 例外型別 | 觸發前提與邊界條件 | 呼叫端預期行為與恢復契約 |
| :--- | :--- | :--- |
| `ValueError` (`frontmatter._parse_scalar`) | 未加單／雙引號之純量內含 `: ` 或以 `:` 結尾（已先剝離 ` #` 註解） | 由 `compiler.py` 捕獲轉為 `MacroDiagnostic(call_id=f"fm:{sid}", ...)` 並令 `aw compile` 回傳非零錯誤，不寫出損毀產物 |
| `MacroDiagnostic` (`fm:<sid>`) | 展開後 `description` 含 `<` 或 `>`，或 `len(desc.strip()) > 1024` | 阻斷該次編譯與發行並印出精確技能 ID 與違規原因，開發者修正 Layer-1 來源後重跑即可 |

- **依賴拓撲與實作順序**：Bottom-Up — 先完成 `frontmatter.py` → `compiler.py` 與單元測試並更新 Layer-1 資產（四條互斥分片並行）→ `dev test` / `dev check` → `dev build` + `install @build --force` → `aw compile && aw release` → 全倉驗證與文件同步。
- **階段契約決策**：維持 `sdk.py` 公開 DTO 零破壞性變更；`contributes/agents-workflow.json` 僅調整現有 `trigger` 欄位值（`hybrid` → `passive`）與移除 `dev` 冗餘 `references` 顯式列舉，無新 Schema 欄位。
