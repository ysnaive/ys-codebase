# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan: P02–P05)

> **建立日期**：2026-12-28  
> **上游討論**：[../discuss_release_infra.md](../discuss_release_infra.md) & [P01_requirements_spec.md](./P01_requirements_spec.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：
  1. **預設遠端來源層（`yscb.py` ↔ `core`）**：將 `yscb.py`（`DEFAULT_PROVIDER_URL`、`DEFAULT_SELF_UPDATE_URL`）與 `core/surface/cli/entrypoint.py`（`CLI_DEFAULT_PROVIDER_URL`、`CLI_DEFAULT_SELF_UPDATE_URL`）同步指向 `https://dl.ysnaive.com/yscb` 與 `https://dl.ysnaive.com/yscb/yscb.py`，維持雙邊物理分離（`DN-02`）與純標準庫邊界。
  2. **`dev` 建置與升版職責分離**：
     - **`dev build <mod> [--all] [--release] [--no-clean] [--no-check]`（`[CONDITIONAL]`）**：於 `builder.py::_build_single_module` 分流 `release: bool`；`release=False` 維持原 `for_release=False` → `module.build://<mod>/<ver>.build.zip`（允許 `clean`）；`release=True` 呼叫 `package_module_zip_bytes(..., for_release=True)` 並經 `write_bytes_through_readonly` 寫入 `module.release://<mod>/<ver>.zip`，**嚴禁執行目錄 `clean`**，零改動 `manifest.json` / `index.json` / `.changes/`。
     - **`dev bump <mod> [--all] [--dry-run] [--with-tests] [--all-scopes] [--sync-launcher]`（`[GATED]`）**：原 `dev.release` 更名為 `dev.bump`（`DEV_BUMP_REF`，CLI `("bump",)`），保留完整交易邏輯（預檢折疊 `.changes/` → 升版 `manifest.json` → 記憶體編譯並落出 `module.release://<mod>/<ver>.zip` → 更新 `index.json` → 清 `.changes/` → 發射 `DEV_MODULE_RELEASED_EVENT`）；`contributes/core.json` 的 `dev.release_dry_run` 改為 `dev.bump_dry_run` 精確正則；`dev release-check` 維持不變。
- **測試策略歸類**：功能擴充與公開介面重構 → 擴充 `yscb/source/core/tests/test_launcher_audit.py`（新增 `yscb.py` ↔ `core` 預設 URL 一致性與獨立性斷言）、擴充 `yscb/source/dev/tests/test_builder.py`（新增 `dev build --release` 無副作用、不刪舊檔/保留 `index.json` 與位元級 SHA-256 確定性測試），同步更新 `yscb/source/dev/tests/{test_release,test_progress,test_sdk}.py` 對應 `dev.bump` / `DEV_BUMP_REF` 與 `dev.bump_dry_run` 放行守門，最後執行 `core` 與 `dev` 子系統全量回歸及 `dev check --all --strict`。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb.py` | Modify | 更新 `DEFAULT_PROVIDER_URL` / `DEFAULT_SELF_UPDATE_URL` 至 `https://dl.ysnaive.com/yscb`（`/yscb.py`） |
| `yscb/source/core/core/surface/cli/entrypoint.py` | Modify | 更新 `CLI_DEFAULT_PROVIDER_URL` / `CLI_DEFAULT_SELF_UPDATE_URL` 至 `https://dl.ysnaive.com/yscb`（`/yscb.py`） |
| `yscb/source/core/tests/test_launcher_audit.py` | Modify | 補上 `yscb.py` 與 `core` 預設 URL 一致性、HTTPS 目標與獨立性測試 |
| `yscb/source/dev/sdk.py` | Modify | `BuildModuleInput` 增 `release: bool = False`；`DEV_RELEASE_REF` 更名 `DEV_BUMP_REF`（`task_id="dev.bump"`）並更新 DTO 說明 |
| `yscb/source/dev/dev/models.py` | Modify | 同步重匯出 `DEV_BUMP_REF`（移除 `DEV_RELEASE_REF`） |
| `yscb/source/dev/dev/builder.py` | Modify | `_build_single_module` / `build_modules` 支援 `release=True` 寫入 `module.release://<mod>/<ver>.zip` 且禁清空目錄 |
| `yscb/source/dev/dev/releaser.py` | Modify | 更新指令錯誤提示與 Docstrings 由 `dev release` 改為 `dev bump` |
| `yscb/source/dev/module_entry.py` | Modify | `BuildGroup.build` 更新摘要；`ReleaseGroup.release` 更名 `bump`（`cli=("bump",)`、`name="dev.bump"`、`[GATED]`） |
| `yscb/source/dev/contributes/core.json` | Modify | `dev.release_dry_run` → `dev.bump_dry_run`（精確非萬用正則 `^dev bump...`） |
| `yscb/source/dev/contributes/agents-workflow.json` | Modify | `AGENTS_CLI_GUIDE` slot 內 `@{task}("dev.release")` → `@{task}("dev.bump")` |
| `yscb/source/dev/dev/tester.py` | Modify | `_build_worker_env` 顯式清空 `YSCB_LOCALE=""` 隔離宿主語系外洩（DR-S01-01） |
| `yscb/source/dev/tests/{test_builder,test_release,test_progress,test_sdk,test_runner}.py` | Modify | 補 `--release` 建置、邊界與沙盒語系隔離測試，遷移 `DEV_BUMP_REF` / `dev.bump` 與 `dev.bump_dry_run` 驗證 |
| `yscb/config/core/config.project.json` | Modify | 將本倉 `locale` 補齊為 `["zh-TW", "zh", "en"]` 確保 `zh.json` 正常回退（DR-S01-01） |
| `yscb/source/dev/assets/{usage_guide.md,skills/manual-yscb-dev/**}` | Modify | 同步 `dev build --release`、`dev bump`、`dev.bump_dry_run`（保留 `standards-docs` 條件守衛） |
| `yscb/source/agents-workflow/assets/skills/manual-yscb-cli/SKILL.md` | Modify | 更新 `[GATED]` 範例 `dev release --dry-run` → `dev bump --dry-run` |
| `yscb/config/agents-workflow/skills/{release-modules/SKILL.md,dev-mod-guardrails/references/{core,dev}.md}` | Modify | 同步 `dev bump`、`dev build --release`、`dev.bump_dry_run` |
| `yscb/source/dev/README.md`、`docs/dev/*`、`docs/core/{guide,surface}.md`、`docs/_project/ARCHITECTURE.md` | Modify | 同步兩層文件之 `dev build --release`、`dev bump`、`DEV_BUMP_REF` 與 `dev.bump_dry_run` 規格 |

- **ADR-01（`dev build --release` 取代獨立 `dev pack` 與原 `dev release` 更名 `dev bump`）**：單一建置入口透過 `--release` 切換 `for_release=False/True`，徹底消除 `build`/`release` 字面重疊；原升版交易獨立命名為 `dev bump`（`[GATED]`）且保留預設順手落出 `<ver>.zip`，讓本機與 CI 共享同一份 `package_module_zip_bytes(for_release=True)` 位元確定性邏輯。
- **ADR-02（維持 `ReleaseModuleInput` / `ReleaseModuleOutput` DTO 命名，僅切換 `DEV_BUMP_REF` 與 `dev.bump`）**：`dev bump` 與 `dev release-check` 同屬發布帳本領域，沿用 `ReleaseModuleInput`/`ReleaseModuleOutput`/`ReleasedModuleRecord` 與 `DEV_MODULE_RELEASED_EVENT` 可避免無謂 DTO 大搬風，同時在 CLI 與 `TaskRef` 層面完成乾淨語意切分。

---

## 3. 介面與例外契約規格 (P03)

> **Signature-Only**：僅列公開／跨模組型別簽名、輸入輸出 DTO 與例外契約，不含函式體實作碼。

```python
# yscb.py & yscb/source/core/core/surface/cli/entrypoint.py
DEFAULT_PROVIDER_URL: Final[str] = "https://dl.ysnaive.com/yscb"
DEFAULT_SELF_UPDATE_URL: Final[str] = "https://dl.ysnaive.com/yscb/yscb.py"
CLI_DEFAULT_PROVIDER_URL: Final[str] = "https://dl.ysnaive.com/yscb"
CLI_DEFAULT_SELF_UPDATE_URL: Final[str] = "https://dl.ysnaive.com/yscb/yscb.py"

# yscb/source/dev/sdk.py
@dataclass(frozen=True, slots=True)
class BuildModuleInput:
    name: Annotated[Optional[str], Arg(summary="Target module ID under module.source://")] = None
    all: Annotated[bool, Option(short="a", summary="Build all modules under module.source://")] = False
    release: Annotated[bool, Option(summary="Build clean release archive(s) to module.release://<mod>/<ver>.zip without mutating manifests or index.json")] = False
    no_clean: Annotated[bool, Option(summary="Keep previous files in module.build://<mod>/ (ignored when --release is set)")] = False
    no_check: Annotated[bool, Option(summary="Skip pre-build static compliance check")] = False

DEV_BUMP_REF: Final[TaskRef[ReleaseModuleInput, ReleaseModuleOutput]] = TaskRef(
    task_id="dev.bump",
    input_type=ReleaseModuleInput,
    output_type=ReleaseModuleOutput,
)

# yscb/source/dev/module_entry.py
@task(cli=("bump",), name="dev.bump", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.GATED)
def bump(self, req: ReleaseModuleInput, ctx: TaskContext) -> ReleaseModuleOutput: ...
```

- **錯誤與例外契約**：
  - `dev build` 同時指定 `name` 與 `--all` 或皆未指定 → `YscbError(ErrorCode.CODEC_VALIDATION_FAILED)`；預檢失敗 → `YscbError(ErrorCode.BUSINESS_FAILURE)` 且不寫入／不覆蓋目標 `.zip`。
  - `dev build --release` 嚴禁刪除 `module.release://<mod>/` 內既有檔案；寫入目標 `<ver>.zip` 一律經 `ctx.vfs.write_bytes_through_readonly`。
  - `dev bump` 非 `--dry-run` 或旗標順序不符 `dev.bump_dry_run` 正則 → 由 `core` 安全引擎 Fail-Closed 拋出 `GATED` 授權阻斷；已移除之 `dev release` 由 CLI 路由依標準未知子命令報錯。
- **Bottom-Up 實作順序**：
  1. `yscb.py` + `core/surface/cli/entrypoint.py` 預設 URL 更新與 `test_launcher_audit.py` 補測。
  2. `dev/sdk.py` → `dev/models.py` → `dev/builder.py` → `dev/releaser.py` → `dev/module_entry.py` → `dev/contributes/{core,agents-workflow}.json`。
  3. `dev/tests/{test_builder,test_release,test_progress,test_sdk}.py` 補測與遷移。
  4. `dev/assets/`、`agents-workflow/assets/`、`yscb/config/agents-workflow/skills/` 與兩層文件（`README.md`、`docs/`）。
  5. `dev check --all --strict` → `dev test core -j 2` & `dev test dev -j 2` → `@build` 熱部署（`core`、`dev`、`agents-workflow`）→ `aw compile && aw release` → `kdb docs check --strict`。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：
  - **風險 1（誤刪 `module.release://` 歷史檔案）**：`dev build` 預設會在目標目錄清空非當次檔名之舊檔，若未於 `--release` 分支硬關閉 `clean`，會把 `index.json` 與歷史 `.zip` 全數刪除 → **解法**：在 `_build_single_module` 依 `release` 強制分流，僅 `not release and clean` 才執行目錄清理，並於 `test_builder.py` 撰寫專項邊界斷言（`ET-01`）。
  - **風險 2（`aw compile` 斷鏈或 `gated_allow_rules` 失效）**：`dev/contributes/agents-workflow.json`、`manual-yscb-dev` 與 `release-modules` 均使用 `@{task}("dev.release")` 巨集，移除 `dev.release` 後若漏改任一處，`aw compile` 會立即報錯；`dev.bump_dry_run` 若正則順序不符 `format_canonical_cli_command` 會導致 `--dry-run` 誤落回 `[GATED]` → **解法**：全倉 `ast grep` + `grep` 徹底盤點並實跑熱部署後 `aw compile && aw release` 與 `dev bump --all --dry-run` 實測驗證。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/dev/{README,spec,toolchain,reference,DESIGN_NOTES}.md`、`docs/core/{guide,surface}.md`、`docs/_project/ARCHITECTURE.md` | Modify | 同步 `dev build --release`、`dev bump`、`DEV_BUMP_REF`、`dev.bump_dry_run` 規格（於 `kdb.sync-docs` 檢核前完成） |
| **微觀 (Docstrings)** | `yscb/source/dev/{sdk.py,module_entry.py,dev/builder.py,dev/releaser.py}`、`yscb/source/dev/README.md` | Modify | 同步公開 DTO / Task Docstrings、CLI help 摘要與模組封裝 README |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：更新 `yscb.py` 與 `core/surface/cli/entrypoint.py` 預設 Provider / Self-Update URL 至 `https://dl.ysnaive.com/yscb`（`/yscb.py`）並補齊 `core` 測試（FR-01）
- [x] **TASK-02**：重構 `dev` 模組 `BuildModuleInput.release` / `dev build --release`、`dev bump`（`DEV_BUMP_REF`、`dev.bump`）與 `contributes/{core,agents-workflow}.json`（FR-02、FR-03、FR-04、EC-01、EC-02、EC-03）
- [x] **TASK-03**：擴充並遷移 `dev` 測試（`test_builder.py`、`test_release.py`、`test_progress.py`、`test_sdk.py`、`test_runner.py`），覆蓋所有新增行為、負向邊界與沙盒語系隔離（FR-02、FR-03、FR-04、EC-01～EC-03、NFR-01、DR-S01-01）
- [x] **TASK-04**：同步更新 `dev` / `agents-workflow` 內建與專案層 Skill、套件文件與中觀 `docs/`，完成熱部署與全套靜態/測試/編譯/文件驗證（FR-05、NFR-01、NFR-02）
- [x] **TASK-DOC**：同步更新新增／異動公開介面 Docstrings 與 Why-Driven 註解

> **BACKPROP 鐵律**：凡偏差等級為 `Major` 或 `Critical`，必須同步回寫本檔 §2/§3 並於下表「處置方式與同步狀態」明確標註 **`已回寫`**。

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-03 | Major | 全量執行 `dev test core` 揭露 `dev/tester.py::_build_worker_env` 未清除宿主 `YSCB_LOCALE` 導致隔離沙盒遭本倉 `["zh-TW", "en"]` 污染；經 Mode B 討論拍板 `DR-S01-01`（Option A）納入沙盒隔離修正與本倉語系鏈補齊 `["zh-TW", "zh", "en"]` | **已回寫** §2 異動檔案清單與測試策略 |
