---
doc_type: "coding.overview"
status: "active"
source_paths:
  - "yscb.py"
  - "yscb.config.json"
  - "yscb/config/core/config.project.json"
  - "yscb/config/core/contribute.json"
  - "yscb/config/knowledge-db/contribute.json"
related_docs:
  - "./_project/OVERVIEW.md"
  - "./_project/ARCHITECTURE.md"
  - "./core/README.md"
  - "./dev/README.md"
  - "./ast/README.md"
  - "./knowledge-db/README.md"
  - "./agents-workflow/README.md"
last_updated: "2026-12-26"
---

# YS-Codebase 2.0 系統知識庫 (`docs/`)

本目錄為 **YS-Codebase 2.0 (`ys-codebase`)** 生態系母倉之**現況單一真理（SSOT）內部架構與模組知識庫**，由 `knowledge-db` 2.0 納管（空間 `/docs`）並受 `D1`–`D4` 靜態一致性檢核守護。

> [!IMPORTANT]
> 本知識庫僅記載當前客觀系統事實、架構不變量與模組契約；任務推進紀錄、決策脈絡與歷史稽核留存於 `plans/` 與唯讀歸檔 `plans/archived/`；下游使用者入門手冊維護於各模組隨包 `README.md` 與 `assets/usage_guide.md`。

---

## 1. 全域總覽與跨領域架構 (`_project/`)

| 文檔 | 定位與涵蓋主題 |
| :--- | :--- |
| [生態系總覽 (`OVERVIEW.md`)](./_project/OVERVIEW.md) | 2.0 生態系定位、6 大核心模組依賴 DAG、工作區 `./yscb/` 拓撲，以及 `docs/`（`kdb`）與 `plans/` 之 SSOT 邊界 |
| [系統架構與跨領域不變量 (`ARCHITECTURE.md`)](./_project/ARCHITECTURE.md) | 6 域單向依賴、三層邏輯空間與 Scheme B 語意 VFS、2×2 組態矩陣、Warm Daemon / Cold CLI 派發、四級權限守門（含 `gated_allow_rules`）與 `Honest-but-Buggy` 威脅基準 |

---

## 2. 領域與模組知識庫導覽

| 領域目錄 | 涵蓋模組與核心職責 | 執行分層 |
| :--- | :--- | :--- |
| [`core/`](./core/README.md) | `core` — 純標準庫六大正交功能域微內核（`foundation` / `filesystem` / `metadata` / `packaging` / `execution` / `surface`） | Tier 0 |
| [`dev/`](./dev/README.md) | `dev` — 2.0 模組研發工具鏈（骨架、靜態紅線檢核、契約建置、隔離測試沙盒與變更集發布） | Tier 0 |
| [`ast/`](./ast/README.md) | `ast` — 多語言 L0 Tree-sitter 結構切片與確定性 SQLite WAL L1 符號圖譜、多字面值掃描 | Tier 1 (`venv_group: ast`) |
| [`knowledge-db/`](./knowledge-db/README.md) | `knowledge-db` — 純標準庫 Frontmatter 驅動文檔治理（`D1`–`D4` 檢核）與雙向領域詞典 | Tier 0 |
| [`agents-workflow/`](./agents-workflow/README.md) | `agents-workflow` + `agents-workflow-coding` — 領域無關多代理工作流微內核、編譯發布器、Axiom-0 計畫 DAG 引擎與軟體工程工作流能力包 | Tier 0 |

---

## 3. 知識庫查閱與治理速查

- **盤點託管／未託管清冊**：`python3 -O -B yscb.py kdb docs list docs`
- **執行 `D1`–`D4` 嚴格檢核**：`python3 -O -B yscb.py kdb docs check docs --strict --cold`
- **查詢雙向領域詞典**：`python3 -O -B yscb.py kdb means <term...>`
- **維護規範**：異動既有複雜領域前先查該分類 `DESIGN_NOTES.md`；新增或修訂文檔須遵循 YAML Frontmatter 契約並以相對 POSIX 路徑互連。
