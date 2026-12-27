# 交付成果總結與雙層文檔驗收報告 (Walkthrough)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：完成 Core 2.0 第 5 內建 Contributes 2.0 擴充點 `health_checks`（Domain 1 純 DTO `HealthCheckInput`/`HealthCheckItem`/`HealthCheckResult` 自 `core.surface.sdk` 匯出）、兩階段零領域偏見統一健康檢查 `python yscb.py doctor`（`SAFE` + `HYBRID`、預設純本地零網路、支援 `--json`/`--remote`/`--strict`），並於 `dev` 新增第 47 條規則 `INVALID_ONBOARDING_COMMAND`、`dev manifest set --onboarding` 與選配探針 `dev.health_check`，同步透過唯讀穿隧修復 `gcp-support/manifest.json` 損毀範例。
- **關鍵設計取捨**：`health_checks` 採宣告式 `BUCKET_BY_DONOR` 拉取並由 `core.doctor` 於 Phase 2 執行前雙重核對同模組歸屬與 `SAFE` + 非互動 + 無突變不變量，對 Phase 1 判定壞 `.venv` 或降級之模組直接標記 `skipped` 防雪崩；`_validate_onboarding_commands` 支援凍結 `tuple` 與模組別名／佔位符，且不誤殺跨模組前置提示。
- **驗證成果摘要**：`core` 172/172 通過、`dev` 82/82 通過（0 `ResourceWarning`），`core@build` 與 `dev@build` 熱部署完成，`dev check --all --strict` 全倉通過並實機跑通 `python yscb.py doctor --cold`。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/foundation/health.py` | New | Domain 1 純凍結 DTO：`HealthCheckItem`、`HealthCheckResult`、`HealthCheckInput`。 |
| `yscb/source/core/core/foundation/__init__.py`、`core/surface/sdk/__init__.py` | Modify | 匯出 3 項 `HealthCheck*` 符號（主 SDK 60→63，維持與 `advanced` 互斥）。 |
| `yscb/source/core/core/metadata/contributes/{workspace_builtins,aggregator}.py` | Modify | 註冊與驗證第 5 內建擴充點 `health_checks`（同模組歸屬與逾時界線）。 |
| `yscb/source/core/core/surface/bootstrap/{system_contracts,system_pkg_ops,system_render}.py` | Modify | 實作 `DoctorInput`、兩階段 `PackageTaskGroup.doctor` 與 `_render_doctor_report`。 |
| `yscb/source/core/core/surface/cli/entrypoint.py`、`core/execution/daemon/service.py` | Modify | 登記 `"core.doctor"` 至漂移抑制與唯讀 RPC 清單。 |
| `yscb/source/dev/{sdk,module_entry,contributes/core.json,dev/checker,dev/releaser}.py` | Modify | 新增 `INVALID_ONBOARDING_COMMAND`（47 規則）、`dev manifest set --onboarding` 與 `dev.health_check` 探針。 |
| `yscb/source/gcp-support/manifest.json` | Modify | 經 `dev manifest set --onboarding` 修復損毀 `onboarding` 指令。 |
| `yscb/source/core/tests/*`、`yscb/source/dev/tests/test_checker.py` | Modify | 補齊 `health_checks`/`doctor`、`INVALID_ONBOARDING_COMMAND` 測試並更新計數／白名單斷言。 |
| `docs/core/{spec,reference,metadata}.md`、`docs/dev/spec.md`、`yscb/source/core/README.md` | Modify | 同步雙層契約與公開 SDK 說明。 |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | `docs/core/{spec,reference,metadata}.md`, `docs/dev/spec.md` | 已更新 | 已同步第 5 擴充點 `health_checks`、`yscb doctor`、47 條規則與 `--onboarding`，並通過 `kdb docs check --strict`。 |
| **中觀 (`DESIGN_NOTES.md`)** | `docs/core/DESIGN_NOTES.md`, `docs/dev/DESIGN_NOTES.md` | 免更 | 無新增反直覺架構妥協。 |
| **隨包 (`README.md`)** | `yscb/source/core/README.md` | 已更新 | 已補充 `yscb doctor` 與 63 符號主 SDK 清單。 |
| **微觀 (Docstrings)** | 上述異動源碼檔 | 已更新 | 零死代碼、零工單編號殘留。 |

- [x] **代碼清理與品質守門**：零死代碼、零除錯輸出、零敷衍修補，且生產註解／Docstring 零 `FR-XX`/`EC-XX`/`DR-XX` 等工單編號殘留。
- [x] **驗證與雙層文檔對齊**：自動化測試全量通過無放寬斷言，`docs/` 與公開介面 Docstrings 已對齊實作現況。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(core,dev): add health_checks extension point, two-phase yscb doctor, and onboarding command validation
```
