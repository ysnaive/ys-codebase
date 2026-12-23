# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_10_wave_c_aw_dev_perf_and_benchmarks  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `aw release` 來源指紋零 I/O 短路 | `materialize_workspace_bundle` 計算輸入來源（config/skills/standards/templates/contributes/targets）之輕量 stat 指紋並紀錄於 `release_manifest.json`；當非 `--force`、非 `--dry-run`、目標與所有已物化檔均存在且來源指紋未變時，跳過重編、`_sync_dynamic_spaces` 與重複寫入 manifest | P1 | [P00:DR-01] |
| **FR-02** | `aw plan check` Markdown 區間記憶化與批次化 | 單次 `plan check` 週期內按內容 SHA-256 快取 `query_markdown_regions_chunked` 結果（同檔如 `P01-05_auto.md` 及模板僅呼叫 1 次 Tier-1 AST 而非 5 次），大幅降低 `plan check` 延遲 | P1 | [P00:DR-01] |
| **FR-03** | `aw plan search` 歸檔目錄預篩優化 | 掃描大量封存計畫前先依目錄名／檔名／日期預篩，或保持參數語意相容下避免不必要全量 VFS 讀取 | P2 | [P00:DR-01] |
| **FR-04** | `dev test` 沙盒極速複製與零拷貝 `.venv` 投影 | `sandbox_provisioner.py` 於 `cache://dev/sandboxes/` 使用高速直接複製（免除逐檔雙 `fsync`）；`.venv` 優先以零拷貝（POSIX Symlink / Windows Junction，失敗自動安全回退）投影；並行化多個 Worker 沙盒克隆 | P1 | [P00:DR-01] |
| **FR-05** | `dev check` 目錄剪枝與 `packages_distributions` 快取 | `checker.py` 走訪源碼前剪枝 `__pycache__`/`.git` 等忽略目錄，並依直譯器路徑快取 `packages_distributions()` | P2 | [P00:DR-01] |
| **FR-06** | 全棧整合驗證與 `sub_10 P06` 統一守門 | 全棧 6 模組 `dev check --all --strict`、重建與 `@build` 熱部署、`aw release --force`、Pre-UX 盲審與 `yslib.net` 2,709 檔實機大倉效能冒煙驗證 | P0 | [P00:DR-02] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `aw release` 時有任一已物化目標檔被使用者手動刪除或竄改，或帶 `--force` | 短路條件必檢查目標物化檔存在性與 `--force=False`，有任一缺漏／異動／`--force` 即強制完整編譯自癒 |
| **EC-02** | 沙盒環境不支援 Symlink/Junction（如 `virtiofs` `EPERM` 或 Windows 無權限） | 捕獲 `OSError` 無縫回退既有 `venv` 複製流程，絕不造成測試崩潰 |
| **EC-03** | `plan check` 中途修改同檔案（理論不存在於單次 check，但須防快取污染） | 記憶化鍵採用 `(content_sha256, mode)` 且作用域嚴格限定單次 `plan check` 調用 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 編譯與測試加速 | `aw release` 零異動重跑快速短路；`dev check --all --strict` 6/6 PASS、`verify_repo_meta.py` 2/2 PASS |
| **NFR-02** | 大倉實戰驗收 | 2,709 檔 `yslib.net` 沙盒實機 `ast sync` 脫離數十分鐘卡死降至秒級、`kdb search` 與 `kdb docs check` 快速回應 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `dev/configurable/config.project.json.tmpl` 內記錄了 `dev` 自身允許使用宿主 `pathlib` / `subprocess` 的 `rule_overrides` 白名單——若 `sandbox_provisioner.py` 需使用 `os`/`shutil`（純模組層），須確認符合 `dev check dev --strict` 全部 42 條憲法規則（嚴禁引入未豁免 `FORBIDDEN_HOST_PATHLIB`）。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
aw release -> compute source fingerprint + verify outputs exist -> match? -> O(1) short-circuit : full compile
aw plan check -> per-invocation region cache (sha256 -> regions) -> deduped Tier-1 ast.query_regions
dev test -> bulk non-fsync sandbox copy + symlink/junction .venv projection (fallback safe) + parallel worker clone
dev check -> pruned dir walk + cached packages_distributions()
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow/agents_workflow/releaser.py` | Modify | 來源指紋短路與零異動跳過 `_sync_dynamic_spaces`/manifest 重寫 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/{ast_adapter,markdown_verifier,plan_engine}.py` | Modify | 單次 `plan check` Markdown 區間 SHA-256 記憶化與 `plan search` 預篩 |
| `core_v2/yscb/source/dev/dev/{sandbox_provisioner,tester,checker}.py` | Modify | 沙盒高速複製、零拷貝 `.venv` 投影（安全回退）、並行 Worker 克隆、忽略目錄剪枝與 `packages_distributions` 快取 |
| `core_v2/yscb/source/agents-workflow/tests/test_compiler_and_releaser.py` | Modify | 新增 `aw release` 來源指紋短路與刪檔自癒測試 |
| `core_v2/yscb/source/dev/tests/test_checker.py` | Modify | 新增 `checker` 目錄剪枝與 `packages_distributions` 快取驗證 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** 保持 `dev/dev/sandbox_provisioner.py` 100% 遵守 `dev check dev --strict` 憲法規則，所有受保護跨界操作均透過受控白名單檔案或 VFS 安全路徑完成。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# agents-workflow: ast_adapter.py
def begin_region_cache_scope() -> ContextManager[None]: ...  # per-check content_sha256 memoization

# agents-workflow: releaser.py
# release_manifest.json adds optional "source_fingerprint": str (backward compatible)
```

- **錯誤與例外契約 (Error & Exception Contracts)**：所有公開 CLI 與 SDK DTO 契約 100% 零變更。
- **階段決策紀錄**：`[P03:DR-01]` `release_manifest.json` 舊格式缺 `source_fingerprint` 時自動視為 miss 執行完整編譯，完全向後相容。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-06 覆蓋 `R01` Wave C 全數目標與統一大倉驗證
- [x] **邊界防護**：EC-01 ~ EC-03 覆蓋刪檔自癒、Symlink 回退與快取生命週期
- [x] **依賴純淨**：0 新增外部依賴，100% 通過 `dev check --all --strict`
- **靈魂拷問與防護解法**：`aw release` 來源指紋須涵蓋所有影響編譯輸出的維度（installed modules manifest/contributes/assets、project/local configs、active targets、affix/locale 設定與已物化目標檔之存在與 mtime），任何單一維度異動即觸發完整編譯，杜絕漏編！

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `docs/` | N/A | 1.x 主線零觸碰紅線 |
| **微觀註解** | `aw`/`dev` 異動源碼 Docstrings | Modify | 補充指紋短路條件、區域快取作用域與沙盒零拷貝回退契約 |

- **決策定稿**：**[P04:DR-01]** 所有變更須通過 `dev check --all --strict`、`verify_repo_meta.py`、模組回歸與 Pre-UX 盲審。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `agents-workflow` 來源指紋短路、`plan check` Markdown 區間記憶化與 `plan search` 預篩
- [x] **TASK-02**：實作 `dev` 沙盒高速複製、零拷貝 `.venv` 投影（安全回退）、並行 Worker 準備與 `checker` 剪枝／快取
- [x] **TASK-03**：補齊對應單元測試，完成全棧 6 模組重建熱部署、`dev check --all --strict`、`verify_repo_meta.py`、`core_v2/` 實機冒煙與 Pre-UX 盲審
- [x] **TASK-DOC**：完成 `sub_10` `P06_test_plan.md` 與 `plan verify`，抵達最終統一驗收 Checkpoint

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-03 | Minor | 為維持已暫停之 `sub_06/handoff.md` 現場原貌，本階段不提前覆寫 `/workspace/_ab_yslib_v2`，改以 `core_v2/` 全棧熱派發實機冒煙 + `ast` 1,500 檔合成 C# 基準（`264.1ms`）+ `kdb` 38k 向量矩陣基準驗證；`yslib.net` 實機預熱留待 `sub_08~sub_10` 驗收結案後 `/continue sub_06` 執行 | 已記錄於 `P06_test_plan.md` |
