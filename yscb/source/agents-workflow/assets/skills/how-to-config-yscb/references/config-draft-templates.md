# YSCB 2.0 組態草案範本與雙層分流速查 (Config Draft Templates)

本手冊供 @{skill}("how-to-config-yscb") 於 Step 2 產出「本體空間對齊草案」與雙層組態修復建議時按需載入。

---

## 1. 雙層組態寫入邊界與 `.gitignore` 檢核

| 組態性質 | 建議寫入位置 | 典型設定鍵 | 版本控管 |
| :--- | :--- | :--- | :---: |
| **團隊共享組態** | `config://<module>/config.project.json` | `paths.{plans,archived,roadmap,docs}`、`skill_prefix`、`skill_postfix` 等模組團隊參數 | 納入 Git |
| **專案工作流擴充** | `config://agents-workflow/contribute.json` + `snippets/*.md` | `inserts`（`PROJECT_ROLE_AND_BOUNDARIES` 等）、專案自訂 `skills` | 納入 Git |
| **個人本機偏好** | `config.local/`（經 `@{task}("agents-workflow.target_set")` / `@{task}("core.config.set") ... --local` 寫入，不手改） | `release_targets`（個人慣用 IDE/CLI）、本機埠號與密鑰 | **嚴禁入版控** |

> **`.gitignore` 必含項目**：`config.local/`、`storage.local/`、`*.local.json`。

---

## 2. 專案角色與空間邊界草案範本 (`project_role.md`)

存放路徑：`config://agents-workflow/snippets/project_role.md`（建議維持 80–120 Tokens 精簡三要素）：

```markdown
- **① 專案角色與核心使命**：你是 `[專案名稱]` 的核心協作人員，本專案核心目標為 `[一句話核心目的]`。
- **② 本體業務空間 (`First-Party Scope`)**：本體工作空間為 `[第一方核心目錄與文檔路徑清單]`；日常執行、驗證與問題排查 **100% 聚焦於此**。
- **③ 外部工具包與黑盒依賴 (`External Toolkits`)**：
  - **運行與第三方黑盒**：`module://`（已安裝模組僅讀隨包 `README.md`）、`config.local/`、`storage.local/`、`.venv/`、`node_modules/`、`vendor/` 預設視為穩定黑盒，嚴禁主動深讀實作或直接修改。
  - **工作流二層物化唯讀空間**：依各開發者本機執行 `@{task}("agents-workflow.target_list")` 對應之宿主入口檔受託管區塊與技能投影目錄屬編譯產物，嚴禁手動修改（亦勿將個人本機宿主目錄硬編碼入版控）；所有客製化一律走第一層 `config://agents-workflow/` 並經 `@{task}("agents-workflow.compile_cmd")` 與 `@{task}("agents-workflow.release_cmd")` 同步。
```

---

## 3. Core 2.0 `contribute.json` 最小增量註冊範本

存放路徑：`config://agents-workflow/contribute.json`（若已存在則保留原有鍵值，僅以最小增量合併 `inserts`）：

```json
{
  "inserts": [
    {
      "token": "PROJECT_ROLE_AND_BOUNDARIES",
      "mode": "below",
      "uri": "config://agents-workflow/snippets/project_role.md"
    }
  ]
}
```

> 若同時安裝領域模組（如特定領域工作流或語意檢索模組），可於同輪草案一併對齊該模組所宣告之插槽（透過 `@{task}("agents-workflow.list_cmd") slots` 確認實際 Token 名稱）與第一方檢索空間路徑，達成「本體空間一次對齊」。
