# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Dev 2.0 守門補齊、Tier 1 測試沙盒加固與開發艙純 Day-0 瘦身 (`sub_09_dev_guardrails_and_cabin`)  
> 建立日期：2026-12-21  
> 所屬主計畫：`2026_12_20_1805_ast_v2_engine`  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `core` 豁免與 `dev check --all` 全綠 (`C1`) | 於 `core_v2/yscb/config/dev/config.project.json` 宣告 `core` 規則豁免；移除 `ast_rules.py` 硬編碼 `module_id == "core"` 特判；`dev check core`、`dev check --all`、`dev release-check core` 0 FAIL | P0 | [P00:DR-01] |
| **FR-02** | `contributes/*.json` 驗證 (`C2`) | `dev check` 檢驗每個 `contributes/<target>.json` 的 JSON 語法、物件結構、目標模組 `contributes/_schema.json` 欄位合規性（含未知擴充點與型別檢查） | P0 | [P00:DR-02] |
| **FR-03** | Daemon 安全與跨模組 AST 規則補齊 | 補回未受管執行緒、Daemon 殺手 API、`global`、`sdk.py` 純契約匯入與 Tier 1 未宣告第三方依賴守門；`CROSS_MODULE_SOURCE_IMPORT` 掃描兄弟模組真實頂層包名（如 `ast_engine`）；更新 `DOCS_PATH_POLLUTION` | P1 | [P00:DR-02] |
| **FR-04** | `check_validators` 擴充點與 `releaser` 加固 | `DevModule` 宣告 Contributes 2.0 `check_validators` 擴充點供外部驗證 `@task` 掛載；`release --all` 上游失敗自動跳過下游；`release-check` 執行完整契約檢查（`static_only=False`）；支援獨立 `--sync-launcher` 與 `index-patch --status active` 檢查 `.zip` 存在 | P1 | [P00:DR-03] |
| **FR-05** | Tier 1 測試沙盒與 `TestRequirement.VENV` (`C3`) | 實作 `TestRequirement.VENV` 探針；修復共享 `venv_group` 查表與多 `site_packages_dirs` 掛載並於缺環境時報明確 `yscb env repair` 提示；Tier 1 `run_cli`/`run_yscb` 改用裸宿主 `host_python`；補 `_NoSymlinkEnvBuilder` 與 `configurable/*.tmpl` 沙盒部署 | P0 | [P00:DR-04] |
| **FR-06** | `bootstrap_cabin.py` Day-0 瘦身與 `verify_repo_meta.py` 泛化 | `bootstrap_cabin.py` 僅負責 Day-0 冷種（`.modules/{core,dev}` 缺失時），移除 `--no-check` 與版本覆寫漂移；`verify_repo_meta.py` 自動掃描 `core_v2/yscb/source/` 全模組 Py3.11 相容性並更新過時路徑 | P1 | [P00:DR-04] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `contributes/ast.json` 含壞 JSON 或未知擴充點鍵名 | `dev check` 立即回報 `FAIL` 級錯誤並精準標示檔案路徑 |
| **EC-02** | 共享 `venv_group` 下兩模組並存時執行 `dev test <tier1_mod>` | 透過 `(group, py_tag, platform_tag, complete, bound_modules)` 正確匹配現有環境，不誤退回裸宿主 Python |
| **EC-03** | Tier 1 測試呼叫 `run_cli()` 執行 `yscb.py` | 子進程使用裸宿主 `host_python`（非 `.venv` Python），杜絕 Tier 0 偷渡第三方套件 |
| **EC-04** | `dev release --all` 中上游模組發版失敗 | 自動跳過所有相依下游模組並明確標註跳過原因 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 純淨度 | Dev 2.0 生產碼維持 100% 純 `ScopedVfs` + 純 SDK（0 裸 `open`/`os.path`/`subprocess`），`dev check --all` 0 FAIL / 0 WARN |
| **NFR-02** | 實機狗食 | 直接於 `core_v2/` 完成 `dev build dev` → `install dev@build` → `dev check --all`、`dev test dev --all-scopes`、`dev test ast --all-scopes`、`dev release-check core/dev/ast` 與 `verify_repo_meta.py` |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** 新增 AST 規則後必須確保 `core`（經 `config/dev/config.project.json`）、`dev`（經預設 `rule_overrides`）與 `ast` 全數通過 `dev check --all` 0 FAIL。
- **`[!NOTE]`** Linux 64-bit 禁 symlink 掛載下 `venv.EnvBuilder(symlinks=False)` 仍會嘗試建 `lib64->lib`，`sandbox_provisioner.py` 必須比照 `core/packaging/env/pool.py` 預建 `lib64` 目錄。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
Track 9A: config/dev/config.project.json + dev/{sdk,module_entry,dev/{models,ast_rules,checker,releaser}}.py
Track 9B: dev/dev/{sandbox_provisioner,tester}.py + dev/dev/testing/{requirements,sandbox,fixtures,worker}.py + _meta/{bootstrap_cabin,verify_repo_meta,README,sub_module_design/dev/dev}.*
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/config/dev/config.project.json` | Modify | 補齊 `core` 微內核靜態規則豁免 |
| `core_v2/yscb/source/dev/{sdk,module_entry}.py` & `dev/{models,ast_rules,checker,releaser}.py` | Modify | `contributes` 驗證、Daemon 安全規則、`check_validators` 擴充點與 `releaser` 加固 |
| `core_v2/yscb/source/dev/dev/{sandbox_provisioner,tester}.py` & `testing/{requirements,sandbox,fixtures,worker}.py` | Modify | `TestRequirement.VENV`、`venv_group` 查表、裸 `host_python`、`_NoSymlinkEnvBuilder`、`configurable/*.tmpl` |
| `core_v2/_meta/{bootstrap_cabin.py,verify_repo_meta.py,README.md,sub_module_design/dev/dev.md}` | Modify | 純 Day-0 瘦身、全模組 Py3.11 掃描與活規格同步 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `WorkerContext` 新增 `host_python: str` 紀錄編排器裸宿主 Python 路徑，`WorkspaceTestFixture.run_cli()` 與 `CleanRoomTestFixture.run_yscb()` 一律透過 `host_python` 啟動 `yscb.py`。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
@dataclass(frozen=True, slots=True)
class CheckValidatorContribution:
    task_id: str
    trigger_contributes_targets: tuple[str, ...] = ()

@dataclass(frozen=True, slots=True)
class CheckValidatorInput:
    module_id: str
    source_root_uri: str
    contributes_targets: tuple[str, ...] = ()

@dataclass(frozen=True, slots=True)
class CheckValidatorOutput:
    findings: tuple[CheckFinding, ...] = ()
```

- **錯誤與例外契約 (Error & Exception Contracts)**：外部 `check_validators` 任務失敗時轉為 `CheckFinding(severity="FAIL", rule_id="EXTERNAL_VALIDATOR_ERROR")` 不靜默吞錯；Tier 1 缺環境時回報明確 `yscb env repair <mod>` 錯誤。
- **階段決策紀錄**：`[P03:DR-01]` `DEV_EXTENSION_POINTS` 宣告 `check_validators`（`MergeStrategy.EXTEND`），確保多下游模組可獨立註冊驗證器互不衝突。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-06 完整涵蓋 Dev 2.0 與開發艙全部 P0/P1
- [x] **邊界防護**：EC-01 ~ EC-04 皆具自動化測試
- [x] **依賴純淨**：嚴守 Dev 2.0 生產碼零裸 I/O 紅線
- **靈魂拷問與防護解法**：新增 Daemon 安全 AST 規則時可能命中 `core` / `dev/testing` / `ast` 既有合法模式，於 Track 9A 完成後立即實跑 `dev check --all` 逐一核對確保零誤報。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `core_v2/_meta/sub_module_design/dev/dev.md` & `core_v2/_meta/README.md` | Modify | 修正 `core_v2/yscb/source/dev/` 路徑、補 `check_validators` 與純 Day-0 說明 |
| **微觀註解** | 源碼檔案 Docstrings | Modify | 同步新規則與沙盒契約 Docstring |

- **決策定稿**：**[P04:DR-01]** Track 9A（Checker/Releaser）與 Track 9B（Sandbox/Cabin）零重疊並行實作，完成後於 `core_v2/` 實機安裝 `dev@build` 並執行全倉三模組總驗收。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：Track 9A — `core` 豁免、`contributes/*.json` 驗證、Daemon 安全 AST 規則、`check_validators` 擴充點與 `releaser` 加固（FR-01, FR-02, FR-03, FR-04）
- [x] **TASK-02**：Track 9B — Tier 1 測試沙盒 3 連修復、`TestRequirement.VENV`、`bootstrap_cabin.py` 純 Day-0 瘦身與 `verify_repo_meta.py` 泛化（FR-05, FR-06）
- [x] **TASK-03**：於 `core_v2/` 實機建置安裝 `dev@build` 並執行全套三模組 dogfooding 總驗收（`dev check --all`、`dev test dev`、`dev test ast --all-scopes`、`dev release-check core/dev/ast`、`verify_repo_meta.py`）

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Minor | `core.foundation.errors.ErrorCode` 無 `ENV_NOT_READY` 枚舉，Tier 1 缺環境錯誤改採既定 `ErrorCode.ENV_BUILD_FAILED` 並附可操作修復指引 `Run 'yscb env repair <mod>' to build it.` | 已於 `sandbox_provisioner.py` 與測試對齊 |
