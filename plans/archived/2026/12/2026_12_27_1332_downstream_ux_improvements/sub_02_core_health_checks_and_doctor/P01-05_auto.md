# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-27  
> **上游討論**：[../discuss_downstream_ux_spec.md](../discuss_downstream_ux_spec.md)｜[../downstream_ux_spec.md](../downstream_ux_spec.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | Core 第 5 內建擴充點 `health_checks` | 於 Domain 1（`core.foundation`）新增不可變 DTO `HealthCheckItem`、`HealthCheckResult`、`HealthCheckInput` 並自 `core.surface.sdk` 匯出（維持與 `sdk.advanced` 嚴格互斥）；於 Domain 3（`workspace_builtins.py`、`aggregator.py`）宣告 `health_checks`（`BUCKET_BY_DONOR`、`CoreHealthCheckContribution`），驗證同模組歸屬（`TaskId(task_id).module_id == donor_module`）、合法 `timeout_sec`（`0.1..60.0`）與布林旗標。 | DR-07, DR-08 | P0 |
| **FR-02** | 兩階段統一健康檢查 `python yscb.py doctor` | 實作 `core.doctor`（`cli="doctor"`, `SAFE`, `HYBRID`, 支援 `--json`/`--remote`/`--strict`，加入 `_DRIFT_NOTICE_SUPPRESSED_TASKS` 與 `_READONLY_CORE_RPC_TASKS`）：Phase 1 零 Worker 靜態體檢（模組漂移、Tier 1 `.venv` 快篩、`uri`、`contributes`、`spawn_probe`、Daemon `degraded_modules`/`background_error_count`、`UpdateChecker` 本地快取或 `--remote`）；Phase 2 僅對 Phase 1 健康且非降級模組核驗目標任務 `SAFE` + 非互動 + 無突變 + 同模組歸屬後執行探針，彙整總狀態與去重 `Recommended Fixes`；退出碼：預設僅 `error` 回 `1`，`--strict` 任一非 `ok` 回 `1`。 | DR-07, DR-08 | P0 |
| **FR-03** | `dev check` 驗證 `manifest.json:onboarding` 指令真實性 | 新增規則 `INVALID_ONBOARDING_COMMAND`（`KNOWN_RULE_IDS` 46→47），於非 `--static-only` 階段直接消費 `CompileContractsOutput.tasks_index`，解析 `yscb` / `python yscb.py` 前綴、模組正式名或別名並比對最長 `command_path`/`aliases` 前綴（略過 `<佔位符>` 與旗標）；同步修正 `gcp-support/manifest.json` 既有損毀範例確保全倉零紅燈。 | DR-01 | P0 |
| **FR-04** | `dev` 選配 `health_checks` 探針 | 於 `yscb/source/dev/` 新增純唯讀 `SAFE` 任務 `dev.health_check`（檢查 `module.source://` 殘留自動契約檔）並宣告於 `dev/contributes/core.json`。 | DR-07, DR-08 | P1 |
| **EC-01** | 安全隔離與壞環境防雪崩邊界 | 壞 `.venv`、漂移缺失或降級模組於 Phase 2 必標記 `skipped` 絕不觸發雪崩；非 `SAFE`、互動、具突變或跨模組越權 `health_checks` 條目於 Phase 2 硬拒並記 `error`；跨工作區調用脫敏實體路徑。 | DR-07, DR-08 | P0 |
| **NFR-01** | 六域單向 DAG 與全模組零領域偏見 | `HealthCheck*` DTO 置於 Domain 1，Domain 3 禁匯入上層域；`core.doctor` 與 `dev.checker` 均零硬編碼模組名稱；`core.surface.sdk.__all__` 與 `advanced.__all__` 嚴格互斥排序。 | DR-08 | P0 |

- **既有踩坑與限制備忘**：遵循 `dev-mod-core` 與 `dev-mod-dev` — 更新 `_cli_e2e_suite.py:2166` 擴充點集合斷言（4→5）與 `dev/tests/test_checker.py:814` `KNOWN_RULE_IDS` 計數（46→47）；修改 `gcp-support/manifest.json` 經 `python yscb.py dev manifest set` 遵守唯讀鎖；禁殘留三契約檔。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：Domain 1（`foundation/health.py`）定義純 DTO → Domain 3（`metadata/contributes/{workspace_builtins,aggregator}.py`）宣告與校驗 `health_checks` 擴充點 → Domain 6（`surface/sdk/__init__.py`、`surface/bootstrap/{system_contracts,system_pkg_ops,system_render}.py`、`surface/cli/entrypoint.py`、`daemon/service.py`）實作兩階段 `core.doctor` → `dev`（`dev/checker.py`、`module_entry.py`、`contributes/core.json`）加入 `INVALID_ONBOARDING_COMMAND` 與 `dev.health_check`。
- **測試策略歸類**：既有業務功能擴充 → 於 `yscb/source/core/tests/test_surface_cli_e2e_core_b.py`、`yscb/source/core/tests/_cli_e2e_suite.py` 與 `yscb/source/dev/tests/test_checker.py` 補寫正負向案例並跑 `core` 與 `dev` 全量回歸。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/foundation/health.py` | New | 純標準庫凍結 DTO：`HealthCheckItem`、`HealthCheckResult`、`HealthCheckInput`。 |
| `yscb/source/core/core/foundation/__init__.py` | Modify | 匯出 `HealthCheckItem`、`HealthCheckResult`、`HealthCheckInput`。 |
| `yscb/source/core/core/surface/sdk/__init__.py` | Modify | 於主 SDK 門面匯出 `HealthCheckItem`、`HealthCheckResult`、`HealthCheckInput`。 |
| `yscb/source/core/core/metadata/contributes/workspace_builtins.py` | Modify | 新增 `CoreHealthCheckContribution` 與第 5 內建擴充點 `health_checks`。 |
| `yscb/source/core/core/metadata/contributes/aggregator.py` | Modify | 校驗 `health_checks` 條目欄位、同模組 `task_id` 歸屬與逾時界線。 |
| `yscb/source/core/core/surface/bootstrap/system_contracts.py` | Modify | 新增 `DoctorInput(remote: bool = False, strict: bool = False)`。 |
| `yscb/source/core/core/surface/bootstrap/system_pkg_ops.py` | Modify | 實作 `PackageTaskGroup.doctor` 兩階段體檢、權限守門與去重修復清單。 |
| `yscb/source/core/core/surface/bootstrap/system_render.py` | Modify | 新增 `_render_doctor_report` 人讀分級渲染器。 |
| `yscb/source/core/core/surface/cli/entrypoint.py`、`daemon/service.py` | Modify | 登記 `"core.doctor"` 至 `_DRIFT_NOTICE_SUPPRESSED_TASKS` 與 `_READONLY_CORE_RPC_TASKS`。 |
| `yscb/source/dev/dev/checker.py`、`module_entry.py`、`contributes/core.json` | Modify | 新增 `INVALID_ONBOARDING_COMMAND` 規則與 `dev.health_check` 探針。 |
| `yscb/source/gcp-support/manifest.json` | Modify | 透過 `dev manifest set` 修復損毀 `onboarding`（`yscb gcp-support status` → `yscb gcp auth status`）。 |

- **ADR-01**：`health_checks` 採 Contributes 2.0 `BUCKET_BY_DONOR` 宣告式拉取（由 `core.doctor` 同步收集結構化 `HealthCheckResult`），而非 fire-and-forget EventBus，確保探針具可驗證回傳值、逾時隔離與零領域偏見。

---

## 3. 介面與例外契約規格 (P03)

```python
@dataclass(frozen=True, slots=True)
class HealthCheckItem:
    code: str
    severity: str  # "ok" | "warn" | "action_required" | "error"
    message: str
    remediation_cmd: Optional[str] = None

@dataclass(frozen=True, slots=True)
class HealthCheckResult:
    status: str  # "ok" | "warn" | "action_required" | "error"
    summary: str
    items: tuple[HealthCheckItem, ...] = ()

@dataclass(frozen=True, slots=True)
class HealthCheckInput:
    remote: bool = False
```

- **錯誤與例外契約**：`core.doctor` 絕不因單一模組探針崩潰或逾時中斷總報表（捕捉異常轉記該模組 `error` 項）；越權或非 `SAFE` 探針直接拒跑並報 `error`；退出碼 `0` 或 `1`。
- **Bottom-Up 實作順序**：`foundation/health.py` → `foundation/__init__.py` & `sdk/__init__.py` → `workspace_builtins.py` & `aggregator.py` → `system_contracts.py` / `system_pkg_ops.py` / `system_render.py` / `entrypoint.py` / `daemon/service.py` → `dev` 規則與探針 → `gcp-support/manifest.json` 修復 → 測試與熱部署。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：若某模組 `contributes/core.json` 將 `health_checks` 指向 `CONDITIONAL` 或跨模組任務，可能造成權限逃逸。解法：Aggregator 靜態校驗 `TaskId.module_id == donor_module`，`core.doctor` 執行前再雙重核對已編譯 `tasks_index` 確認 `security_tier == SAFE`、`interactive_tty == False`、`mutation_scope == NONE`。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/core/{spec,reference,metadata,guide}.md`, `docs/dev/{spec,reference}.md` | Modify | 補齊第 5 擴充點 `health_checks`、`yscb doctor` 契約、`INVALID_ONBOARDING_COMMAND`（47 條規則）。 |
| **隨包 (`README.md`)** | `yscb/source/core/README.md`, `yscb/source/dev/README.md` | Modify | 補充 `yscb doctor`、`HealthCheck*` SDK 符號與 `onboarding` 檢核說明。 |
| **微觀 (Docstrings)** | 上述異動源碼檔 | Modify | 維持單行精簡 Docstring 與 Why-Driven 註解。 |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：新增 Domain 1 `HealthCheck*` DTO 並自 `core.foundation` 與 `core.surface.sdk` 匯出。
- [x] **TASK-02**：於 Domain 3 新增並校驗第 5 內建擴充點 `health_checks`。
- [x] **TASK-03**：實作兩階段 `python yscb.py doctor`（Phase 1 靜態體檢 + Phase 2 受控並發探針 + 人讀渲染器與退出碼）。
- [x] **TASK-04**：於 `dev` 新增 `INVALID_ONBOARDING_COMMAND` 規則與 `dev.health_check` 探針，並透過 `dev manifest set --onboarding` 修復 `gcp-support/manifest.json` 損毀 `onboarding`。
- [x] **TASK-05**：補寫測試並通過 `core` 與 `dev` 全量回歸、熱部署 `core@build` 與 `dev@build`。
- [x] **TASK-DOC**：同步更新雙層文檔並通過 `kdb docs check --strict`。

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-04 | Minor | 同步為 `dev manifest set` 新增可重複 `--onboarding` 旗標（`sdk.py` + `releaser.py`），使全倉模組可循唯讀穿隧合規更新 `onboarding` 而無需動用 `file-lock unlock` | 已實作並通過 `dev` 82/82 回歸與 `docs/dev/spec.md` 同步 |
