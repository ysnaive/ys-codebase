# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-30  
> **上游討論**：[../R01_code-audit.md](../R01_code-audit.md)、[../R02_test-audit.md](../R02_test-audit.md)、[../batch_blueprint.md](../batch_blueprint.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | `agents-workflow` 10 項實質 P0 缺陷修復 | Tier-0 三層共享快取改為併發安全（遵守 `FORBIDDEN_THREADING_LOCK`，採 C-atomic `dict+deque` 有界 FIFO／不可變快照原子替換）；`_vfs_cache` 命中 `json_cache` 仍記依賴與檢 `root_key`；`_merge_donor_overlay` 依 `provenance` 剝舊資產；`_validation_cache` 以寫入時間計 racy-clean 並雜湊保護非 `module://`；`releaser` `readonly` 寫入包 `try...finally`；修 Windows 盤符／UNC 相對路徑、`donor_uri_remap`、`frontmatter` 單次跳脫與剝 `#`、`splitlines(keepends=True)` 偏移、`archive` 先複製再刪 `handoff.md`。 | R01 §2.5 | P0 |
| **FR-02** | `agents-workflow` 結構收斂、DR-01 與 Mode-A `D2` | 解開三方循環依賴（`plan_engine`/`vscode_providers`/`backlog`）；`compiler.py` 3 正交軸 `S6` 拆檔（守 No-Split Gate 保留 `plan_engine.py`/`markdown_verifier.py`）；依 DR-01 刪除 `VerifyMarkdownInput.is_sub_plan`；於 `sdk.py` 公開單一 CommonMark fence 剝離原語收斂全倉 5 份副本；清理 `locale_dialect_keys`、`run_roadmap_list(status=None)` 與 33+ `_cli_dtos` 殼。 | DR-01, R01 §2.5 | P0 |
| **FR-03** | `agents-workflow-coding` 圍欄簽核繞過與繁中失敗詞修復 | `gates.py` 改用 `yscb.agents_workflow.sdk` 單一 fence 剝離原語修復 `P06 §3`／`iterate §2` 圍欄範例繞過；補繁中失敗詞（`失敗`/`未通過`/`待執行`）並要求 `P06 §2` 全部列均通過；同步移除 DR-01 `is_sub_plan` 傳參與更新 `docs/agents-workflow/coding_pack.md:57`。 | DR-01, R01 §2.5 | P0 |
| **FR-04** | `agents-workflow` & `aw-coding` 測試淨化與 `T-06` 補測 | 移除 `awc/tests` 2 處永久 `sys.modules` 注入（`T-05` P0）；`aw/tests` 補 `ISOLATED_SANDBOX`、修重複 `def read_bytes` 與 `importlib.reload(vscode_dtos)` 分裂、4 支純記憶體測試遷回 `LogicalTestFixture`；補齊圍欄簽核繞過／中文失敗詞、`INVALID_CARRIER`、split `P04`、`plan_override`、`cleanup_on_self_uninstall` 等 `T-06` 測試。 | R02 §2.3 | P0 |
| **NFR-01** | 全量驗證與工作流編譯無退化 | `dev check --all --strict` 10/10 `[PASS]`、`dev test agents-workflow -j 2` 與 `dev test agents-workflow-coding -j 2` 100% 通過、`aw compile && aw release --dry-run` 0 errors、`kdb docs check --strict` 0 errors/0 warns、`doctor` `[OK]`。 | R01 §2.5 | P0 |

- **既有踩坑與限制備忘**：`dev check` 禁止業務模組使用 `threading.Lock`，須改採 C-atomic `dict+deque` 或不可變快照原子替換；更新 `agents-workflow` 資產或源碼後須先 `@build` 熱部署再執行 `aw compile` / `dev test agents-workflow-coding`；`plan_engine.py` 與 `markdown_verifier.py` 依 No-Split Gate 不拆檔。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：抽取獨立狀態／讀取輔助解除 `plan_engine`/`vscode_providers`/`backlog` 三方循環依賴；將 CommonMark fence 剝離邏輯下沉至 `yscb.agents_workflow.sdk` 供 `aw` 與 `aw-coding` 共享；`compiler.py` 拆出正交輔助子模組。
- **測試策略歸類**：Bug 修正 ＋ 結構重構 → 淨化並補強 `yscb/source/agents-workflow/tests/`（5 檔）與 `yscb/source/agents-workflow-coding/tests/`（1 檔）。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/agents-workflow/{sdk.py,module_entry.py,agents_workflow/**}` | New / Modify | 10 項 P0 修復、解三方循環、`compiler.py` `S6` 拆檔、DR-01 刪 `is_sub_plan`、公開 fence SSOT 與 `D2` 清理 |
| `yscb/source/agents-workflow-coding/agents_workflow_coding/gates.py` | Modify | 改用 SDK fence SSOT、補繁中失敗詞與全列通過檢核、移 DR-01 `is_sub_plan` |
| `yscb/source/agents-workflow/tests/**` & `yscb/source/agents-workflow-coding/tests/**` | Modify | 消 `sys.modules`/`reload` 污染與共享沙盒寫入、遷純記憶體測試、補齊 `T-06` |
| `docs/agents-workflow/*.md` | Modify | 同步 `coding_pack.md:57`（DR-01）與拆檔／公開 fence SSOT 說明 |

- **ADR-01**：在 `yscb.agents_workflow.sdk` 公開純函式 `strip_fenced_code_blocks(text: str) -> str`（及逐行掩碼輔助），一次根治 5 份重複 CommonMark fence 狀態機與 `awc/gates.py` 圍欄繞過漏洞。

---

## 3. 介面與例外契約規格 (P03)

> **Signature-Only**：僅列公開／跨模組型別簽名與契約變更。

```python
# yscb.agents_workflow.sdk (DR-01: VerifyMarkdownInput.is_sub_plan removed)
@dataclass(frozen=True, slots=True)
class VerifyMarkdownInput:
    file_uri: SemanticUri
    template_uri: SemanticUri
    section_heading_prefix: Optional[str] = None
    check_portability: bool = True
    ignore_extra_sections: bool = False

def strip_fenced_code_blocks(text: str) -> str: ...
```

- **錯誤與例外契約**：`P06 §3` 與 `iterate §2` 圍欄程式碼塊內的 `- [x]` 一律忽略不得放行；`P06 §2` 含任一失敗／待執行（含繁中）或空白狀態列即判 `FAIL`；`archive` 複製失敗必保留來源 `handoff.md`；`releaser` 失敗必復原 `readonly` 狀態。
- **Bottom-Up 實作順序**：(1) `sub05-aw` 完成 `agents-workflow` 修復、拆檔、公開 fence SSOT 與熱部署 `agents-workflow@build` → (2) `sub05-awc` 完成 `agents-workflow-coding` 修復與熱部署 `agents-workflow-coding@build` → (3) `sub05-verifier` 全量檢核含 `aw compile && aw release --dry-run`。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：刪除 `VerifyMarkdownInput.is_sub_plan` 屬跨模組契約清理，須確保 `agents-workflow@build` 與 `agents-workflow-coding@build` 同步安裝後再跑 `aw plan check` 與 `aw compile`。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/agents-workflow/{coding_pack,architecture,reference,spec}.md` | Modify | 移除 `coding_pack.md:57` `_is_sub_plan_dir` 敘述，同步 `compiler` 拆檔與 fence SSOT |
| **微觀 (Docstrings)** | 新增與異動之 `aw`/`awc` 源碼 | Modify | 補齊 Docstring（零工單編號） |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：完成 `agents-workflow` 10 項 P0 修復、解三方循環、`compiler.py` `S6`、DR-01、fence SSOT、`D2` 清理與 `aw/tests` 淨化
- [x] **TASK-02**：完成 `agents-workflow-coding` `P0-15` 雙修復、DR-01 清理與 `awc/tests` 淨化及 `T-06` 補測
- [x] **TASK-DOC**：同步 `docs/agents-workflow/`，熱部署雙模組 `@build` 並全量通過 `dev check --all --strict`、`dev test`、`aw compile`/`aw release --dry-run`、`kdb docs check --strict`、`doctor`

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | `_validation_cache.py` 將 `_VAL_CACHE_SCHEMA_VERSION` 由 1 升至 2 以相容 `written_at_ns` 與非 `module://` `file_hashes`；打破三方循環抽出 `agents_workflow/plan_queries.py`（206L）；`compiler.py` 拆為 `compiler_state.py` + `compiler_stages.py` + `compiler.py` | 已通過 6/6 全量檢核 |
| TASK-02 | Minor | `sdk.py` 同時提供 `strip_fenced_code_blocks` 與保行號 `mask_fenced_code_lines` 供 `gates.py` 消費 | 已通過 12/12 測試與 `aw compile` |
