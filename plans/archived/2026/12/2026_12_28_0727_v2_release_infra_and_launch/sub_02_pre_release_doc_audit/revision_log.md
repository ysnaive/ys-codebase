# 特別授權高頻迭代紀錄書 (Iterate Revision Log)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 0. 特別授權聲明 (Special Authorization Scope)

本文件受開發者顯式授權啟動 `code.iterate` 高頻短循環源碼開發流程：
- **豁免範圍**：豁免 `code.p01`~`code.p05` 重型前置規格書撰寫與 `aw.revision` 百行（`<= 100 LOC`）修訂上限。
- **強制底線**：全程維持「零臆測（Zero Speculation）」、「零敷衍修補（Zero Shallow Patches）」、第一方架構邊界隔離與實機回歸測試紀律；高頻迭代結束後直通 `code.p06`（全量 `REV-XX` 追溯測試與開發者簽核）及 `code.p07`（雙層文檔對齊結案）。
- **授權範圍與目標**：2.0 發版前全倉文檔最終健檢與事實漂移修繕（涵蓋根層 `README.md` / `CHANGELOG.md`、`docs/` 48 篇託管文檔、9 個一級模組之套件 `README.md` 與 `assets/*_guide.md`），並順帶實機覆核 `sub_01` 交付成果；明確排除功能源碼／測試改動、`.github/workflows/`（留待 `sub_03`）與 `plans/archived/` 封存檔。

---

## 1. 迭代紀錄清單 (Short-Cycle Iterations)

### [REV-01] `/swarm` 4 分區全倉文檔事實漂移健檢修繕與 `sub_01` 實機順帶驗收
- **異動檔案**：
  - 根門面與專案總覽（6 檔）：`README.md`、`docs/README.md`、`docs/_project/ARCHITECTURE.md`、`docs/_project/CLI_SPECIFICATION.md`、`docs/_project/GUIDE.md`、`docs/_project/OVERVIEW.md`
  - `core` / `dev`（7 檔）：`docs/core/reference.md`、`docs/core/surface.md`、`docs/dev/README.md`、`docs/dev/reference.md`、`docs/dev/spec.md`、`docs/dev/toolchain.md`、`yscb/source/dev/README.md`
  - `agents-workflow*` / `knowledge-db`（8 檔）：`docs/agents-workflow/DESIGN_NOTES.md`、`docs/agents-workflow/README.md`、`docs/agents-workflow/plan_engine.md`、`docs/agents-workflow/reference.md`、`docs/agents-workflow/spec.md`、`docs/knowledge-db/reference.md`、`docs/knowledge-db/spec.md`、`yscb/source/agents-workflow-coding/README.md`
  - `ast` / `vscode-support` / `gdrive-workspace`（8 檔）：`docs/ast/spec.md`、`docs/gdrive-workspace/spec.md`、`docs/vscode-support/DESIGN_NOTES.md`、`docs/vscode-support/design.md`、`docs/vscode-support/reference.md`、`docs/vscode-support/spec.md`、`yscb/source/gdrive-workspace/assets/usage_guide.md`、`yscb/source/vscode-support/README.md`
- **變更摘要**：
  - **根層與 `_project/`**：擴增至完整 9 個一級模組（補齊 `vscode-support`、`gcp-support`、`gdrive-workspace`）、修正 `init` 預設 `.yscb` 與 `https://dl.ysnaive.com/yscb`（`/yscb.py`）、`idle_timeout_sec`（`300.0 → 600.0`）、`doctor` / `health_checks` / `core.restore_default` / `eval-ab-benchmark`，清除 `README.md` 殘留 `dev release`；`CHANGELOG.md` 暫未動（保留給開發者拍板是否於 `sub_03` 統一撰寫 2.0.0.0 正式節錄）。
  - **`core` & `dev`**：補齊 `dl.ysnaive.com` 預設網址與 `contributes`/`fs`/`env repair` 精確旗標、修正 `core.surface.sdk.__all__`（`60 → 63`）與擴充點數（`4 → 5`，補 `health_checks`）、解決 `dev check` 規則數漂移（`46 → 47`，補 `INVALID_ONBOARDING_COMMAND`）、同步 `dev build --release` 零清空行為、`dev manifest set --onboarding`、`dev.health_check` 與 `YSCB_LOCALE=""` 沙盒隔離。
  - **`agents-workflow*` & `knowledge-db`**：修正 `aw` 巨集數（`10 → 12`）與選配 `vscode-support` 依賴、補齊嚴格 YAML 1.2 編譯閘門／平行焦點規則／UTC 歸檔回退／`plan search --include-archived` 與實際 `gates.py` 錯誤碼；補齊 `DocsCheckOutput.warnings` 與 `KdbStatusOutput.unwatched_spaces`；修正 `agents-workflow-coding/README.md` 兩個工作流技能觸發型態（`hybrid → passive`）。
  - **`ast` / `vscode-support` / `gcp-support` / `gdrive-workspace`**：補齊 `ast` `[INDEX NOT BUILT]` 與 `ast.health_check`；同步 `vscode-support` 紅膠囊錯誤卡／逐 `boot_id` 受理／傘計畫焦點卡與 `n / m` 優先排版並修掉 2 處簡體字（`宿主机 → 宿主機`）；同步 `gdrive-workspace` 403 監控暫停防迴圈與 `watch [on|off|toggle]`。
- **實機驗證結果**：
  - `sub_01` 順帶實機驗收（`doc-verifier`）：`dev -h` / `build -h` / `bump -h` 確認 `build --release` 與 `bump` 就緒且 `dev release -h` 回傳 `task_not_found`（exit 3）；`dev build dev --release --no-check --json` 產出確定性 `sha256` 並清理臨時 zip；`yscb.py` 與 `core/entrypoint.py` 皆精確指向 `https://dl.ysnaive.com/yscb`。
  - 全倉門禁：`python yscb.py dev check --all --strict` **10/10 PASS (0F/0W)**；`python yscb.py kdb docs check --strict` **48 篇託管文檔 0E/0W**；全倉 `raw.githubusercontent.com` / 舊 `dev release` / `docs/` 簡體字 / 套件視角汙染皆為 **0 違規**；4 個改動套件文檔模組（`dev`、`agents-workflow-coding`、`gdrive-workspace`、`vscode-support`）已完成 `@build` 熱部署與 `aw compile` / `aw release --force`。

### [REV-02] 發版前全倉機密／個資掃描與脫敏清查
- **異動檔案**：
  - `yscb/config/gdrive-workspace/config.project.json`
  - `plans/2026_12_28_0727_v2_release_infra_and_launch/discuss_release_infra.md`
- **變更摘要**：
  - 全倉掃描 3,446 個已版控檔與 10 個未追蹤非忽略檔（檢核私鑰、GCP/OAuth/GitHub/AWS Token、GCP `PROJECT_NUMBER`、敏感檔名與個人信箱／地址 PII）：實質機密／金鑰／敏感檔名皆為 0 洩漏。
  - 清空已版控 `yscb/config/gdrive-workspace/config.project.json` 之私人測試 Drive Folder ID（`"root_folder_id": ""`），並將 `discuss_release_infra.md` 內兩個個人／Admin 信箱脫敏為泛稱（防日後歸檔公開外洩）；`CHANGELOG.md` 依開發者決議留待 `sub_03` 正式 2.0.0.0 發版時定稿。
- **實機驗證結果**：
  - 脫敏後重掃 PII / 私人 Folder ID 0 命中，`yscb/config/gcp-support/config.project.json` 與 `yscb/config/gdrive-workspace/config.project.json` 皆無硬編碼憑證或私人 ID，`python yscb.py kdb docs check --strict` 與 `python yscb.py dev check --all --strict` 維持 0E/0W。

---

## 2. 迭代結束與進入驗收確認 (Iteration Handoff Gate)

- [x] 開發者確認高頻迭代結束，進入 code.p06 驗收
