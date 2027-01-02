# 專題調研與分析報告：YS-Codebase 2.0 全倉 Mode A 程式碼與測試審計反向反詰暨宏觀總成報告（Shard R12）

> **調研主題**：YS-Codebase 2.0 全倉（310 支生產檔 + 81 支測試檔）`Mode A` `/code-audit` × `/test-audit` 跨分片去重、Devil's Advocate 反向反詰與拓撲交付藍圖（Shard R12）  
> **建立日期**：2027-01-02  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：
  - 本報告為 `2027_01_02_0251_repo_mode_a_audit` 全倉唯讀靜態品質與測試總體檢之最終總成分片 **Shard R12**。在前置 11 個平行審計分片（[R01_core_foundation_meta.md](./R01_core_foundation_meta.md) 至 [R11_mod_gcp_gdrive.md](./R11_mod_gcp_gdrive.md)）完成微核心 `core` 六大子域、根啟動器 `yscb.py`、維護發布腳本 `scripts/` 及全部 8 個第一方業務模組（`dev`、`ast`、`agents-workflow`、`agents-workflow-coding`、`knowledge-db`、`vscode-support`、`gcp-support`、`gdrive-workspace`）之 100% 檔案級審查後，本報告以 **Devil's Advocate（反向反詰審計官）** 視角執行全倉跨分片對帳、重疊病灶去重、高風險處方交互碰撞實證驗證，以及下游交付軌道（`aw.batch` vs. `code.full` / `aw.revision`）之單向 DAG 規劃。
  - 演進授權鎖定為 **`[Mode A]`（收斂式破壞性清理模式）**：允許移除零外部契約價值之歷史相容轉發殼層、過時分支、過度匯出門面與碎片測試檔，惟所有刪除與簽章收斂處方皆須通過全倉 `python yscb.py ast refs` 靜態符號圖與 `python yscb.py ast grep` 全文字面雙重驗證，並確保跨模組呼叫端於同一原子波次或嚴格依賴拓撲序同步更新。

- **全倉 391 檔 / 228,817 LOC 審計覆蓋版圖與約束邊界**：
  - **100% 唯讀紅線與四大反過度工程護欄**：全程零生產碼、零測試碼、零組態及零 `plan.md` 修改；嚴格捍衛 `CodeQualityStandards.md` 四大護欄（100% 行為與錯誤語意等價、零教條設計模式、零奈米函式或按行數強拆狀態機、零審計／工單追蹤碼殘留）與 `S6` **三大禁拆閘門（Three No-Split Gates）**。
  - **全倉 11 分片覆蓋率對帳表（生產源碼 310 檔 / 159,424 LOC ＋ 測試源碼 81 檔 / 69,393 LOC ＝ 391 檔 / 228,817 LOC，另含各模組 `manifest.json`、`contributes/*.json`、`.scm` 與語系模板資產）**：

| 分片報告 | 受審領域／第一方模組範疇 | 生產源碼檔數 | 生產源碼 LOC（非空） | 測試源碼檔數 | 測試源碼 LOC（非空） | 覆蓋率與跨層拓撲核驗狀態 |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- |
| [R01_core_foundation_meta.md](./R01_core_foundation_meta.md) | `core.__init__`、`core.foundation`（17 檔）、`core.metadata`（22 檔）＋根清單／貢獻 | 40 | 21,704 | 8 | 5,521 | 100%（零上層依賴、PEP 562 懶門面合規） |
| [R02_core_filesystem.md](./R02_core_filesystem.md) | `core.filesystem`（`fs` 4、`vfs` 7、`storage` 3、`space` 10＋根門面） | 25 | 16,034 | 4 | 5,050 | 100%（`space -> storage -> vfs -> fs` 零逆向邊） |
| [R03_core_packaging_root.md](./R03_core_packaging_root.md) | `core.packaging`（`env` 5、`installer` 9＋根門面）、`yscb.py`、`scripts/*.py` | 18 | 13,016 | 5 | 7,434 | 100%（單檔標準庫啟動器與 `installer -> env` 合規） |
| [R04_core_execution.md](./R04_core_execution.md) | `core.execution`（`event` 2、`lifecycle` 2、`rpc` 4、`daemon` 6、`runtime` 21＋根） | 36 | 22,160 | 3 | 6,225 | 100%（`runtime -/-> daemon` 零反向邊、6 大狀態機禁拆） |
| [R05_core_surface.md](./R05_core_surface.md) | `core.surface`（`sdk` 6、`cli` 13、`bootstrap` 12＋根門面） | 32 | 22,165 | 4 | 6,298 | 100%（`bootstrap -> cli -> sdk` 單向無環） |
| [R06_core_dag_and_e2e.md](./R06_core_dag_and_e2e.md) | `core` 六域宏觀 DAG（橫切審驗前 151 檔 / 408 跨域邊）＋ Core E2E / RC 測試集 | *(橫切核驗)* 0 | *(橫切核驗)* 0 | 11 | 14,302 | 100%（6 域 1,933 匯入 0 循環；雙層 SDK 109 符號全驗） |
| [R07_mod_dev.md](./R07_mod_dev.md) | `yscb/source/dev`（工具鏈核心 11 檔＋`dev.testing` 8 檔＋入口／SDK） | 21 | 11,523 | 8 | 4,506 | 100%（檢出 `fixtures.py` 1 處動態匯入 `core.surface.bootstrap`） |
| [R08_mod_ast.md](./R08_mod_ast.md) | `yscb/source/ast`（Tier-1 L0 Tree-sitter / L1 圖譜引擎 30 檔＋13 `.scm`） | 30 | 13,501 | 8 | 4,762 | 100%（100% 純 SDK、零語言硬分支、4 層鎖不變量完好） |
| [R09_mod_agents_workflow.md](./R09_mod_agents_workflow.md) | `agents-workflow`（31 檔）＋ `agents-workflow-coding`（6 檔） | 37 | 16,164 | 8 | 7,095 | 100%（100% 純 SDK；檢出基底微核心 5 處軟體工程領域洩漏） |
| [R10_mod_kdb_vscode.md](./R10_mod_kdb_vscode.md) | `knowledge-db`（26 `.py`）＋ `vscode-support`（9 `.py` ＋ 10 `.ts`/`.mjs`） | 45 | 13,926 | 9 | 4,373 | 100%（100% 純 SDK；檢出 `DevCheckFinding` 線索契約斷裂） |
| [R11_mod_gcp_gdrive.md](./R11_mod_gcp_gdrive.md) | `gcp-support`（7 檔）＋ `gdrive-workspace`（19 檔） | 26 | 8,774 | 13 | 3,827 | 100%（生產碼 100% 純 SDK；檢出 `on_init` 急切建庫違約） |
| **全倉合計（Full-Repo Baseline）** | **Core 六域 + 啟動器／腳本 + 8 大第一方模組（含內嵌 VS Code TS 擴充）** | **310** | **159,424*** | **81** | **69,393** | **合計 391 檔 / 228,817 LOC（100% 無死角覆蓋）** |

> *註：生產源碼 310 檔純程式碼非空白行實測為 `158,967` LOC，計入伴隨受審之宣告式查詢／套件描述行共 `159,424` LOC；測試源碼 81 檔非空白行實測精確為 `69,393` LOC（物理總行數 `76,541` 行）。*

- **R12 反向反詰與跨分片合成方法論**：
  1. **雙軌定量對帳（Raw vs. Net Deduplicated）**：保留 R01–R11 原始分片統計不篡改，逐條比對橫切分片（尤其 `R05` vs `R06`、`R01/R02/R04` vs `R06`、`R01` vs `R05`、`R06` vs `R03/R07/R11`）重疊計數並建立唯一正準歸屬。
  2. **工作區源碼實證反詰（Source-Level Falsification）**：以 `python yscb.py ast refs` 與 `python yscb.py ast grep` 直接針對高風險處方執行跨模組碰撞查驗，抓出單一分片視野無法察覺之**跨層副作用與處方矛盾**（共完成 **11 項**跨分片去重與宏觀反詰修正）。
  3. **全倉生態系模式提煉與拓撲波次設計**：將散見於多模組之同源技術債提煉為平台級收斂模式，並依模組依賴 DAG 規劃零中途斷裂之交付路徑。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 跨分片量化審計矩陣與全倉去重淨值總覽 (Cross-Shard Quantitative Matrix & Net Deduplicated Totals)

#### 1. 生產程式碼與測試檔案跨分片原始統計 vs. 全倉去重淨值總表

| 分片 | 範疇簡稱 | 原始 `P0` | 原始 `P1` | 原始 `P2` | 原始小計 | 跨分片去重／反詰調整明細 | 淨計 `P0` | 淨計 `P1` | 淨計 `P2` | 測試檔數 | 測試原始處置 (`Keep/Merge/Delete`) | 測試統一正規化處置 (`Keep/Merge/Delete`) |
| :---: | :--- | ---: | ---: | ---: | ---: | :--- | ---: | ---: | ---: | ---: | :---: | :---: |
| **R01** | `core.{foundation,metadata}` | 3 | 14 | 4 | 21 | 無重疊（`P0-01` 增補 `FlightLogRouter` 跨層防護約束） | 3 | 14 | 4 | 8 | `8 / 0 / 0` | `8 / 0 / 0` |
| **R02** | `core.filesystem` | 3 | 8 | 2 | 13 | 無重疊（控制面檔名 SSOT 與 `R01`/`R06` 協同下沉） | 3 | 8 | 2 | 4 | `1 / 3 / 0` | `1 / 3 / 0` |
| **R03** | `core.packaging` + `yscb.py` + `scripts` | 4 | 11 | 3 | 18 | `F-18` 後半 `dev/tests` 私有匯入併入 `R07` `[T-04]`（前半 `scripts` 非原子寫盤保留 `1 P2`） | 4 | 11 | 3 | 5 | `3 / 2 / 0` | `3 / 2 / 0` |
| **R04** | `core.execution` | 0 | 8 | 3 | 11 | 無重疊（`_a/_b` 雙檔重組為 `runtime` + `daemon` 雙正準檔，總檔數維持 3） | 0 | 8 | 3 | 3 | `1 / 2 / 0` | `1 / 2 / 0` |
| **R05** | `core.surface` | 3 | 8 | 3 | 14 | 作為 `sdk.advanced` PEP 562、`client_discovery` 與 `sdk` docstring 正準擁有方（修正 `P1-02` 保留 `cli_redaction_flag_spec`） | 3 | 8 | 3 | 4 | `4 / 0 / 0` | `4 / 0 / 0` |
| **R06** | `core` 宏觀 DAG + E2E/RC 測試 | 2 | 5 | 1 | 8 | 扣除與 `R05/R04/R02/R01` 重疊之 `C-02(-1 P0)`、`C-03/05/06/07(-4 P1)`、`C-08(-1 P2)`；保留獨家 `C-01(1 P0)` 與 `C-04(1 P1)` | 1 | 1 | 0 | 11 | `2 / 5 / 4` | `2 / 5 / 4` |
| **R07** | `dev` + `dev.testing` | 0 | 9 | 3 | 12 | 無重疊（`P1-01` 與 `R06 C-01` 綁定協同；`P1-04` 同步 `vscode-support/tests`） | 0 | 9 | 3 | 8 | `8 / 0 / 0` | `8 / 0 / 0` |
| **R08** | `ast`（Tier-1） | 4 | 7 | 3 | 14 | 無重疊（`P0-03` `sdk/` 套件化通過全倉工具鏈相容性反詰） | 4 | 7 | 3 | 8 | `8 / 0 / 0` | `8 / 0 / 0` |
| **R09** | `agents-workflow` + `-coding` | 1 | 9 | 4 | 14 | **反詰撤銷 `P2-02(-1 P2)`**（禁止將標準 `ctx.profiler.scope_relative` 倒退包裝回 `_prof.py` 墊片）；2 支合併後刪除之碎片測試檔正規化歸入 `Delete` | 1 | 9 | 3 | 8 | `6 / 2 / 0` | `6 / 0 / 2` |
| **R10** | `knowledge-db` + `vscode-support` | 2 | 8 | 2 | 12 | 無重疊（`C-01` 與 `agents-workflow` 鏡像 DTO 對照實證確認） | 2 | 8 | 2 | 9 | `4 / 4 / 1` | `4 / 4 / 1` |
| **R11** | `gcp-support` + `gdrive-workspace` | 1 | 9 | 3 | 13 | 無重疊（`F-05` 移除 `_prof.py` 確立為全倉標準方向） | 1 | 9 | 3 | 13 | `13 / 0 / 0` | `13 / 0 / 0` |
| **原始加總** | **11 分片未去重直加（Raw Sum）** | **23** | **96** | **31** | **150** | — | — | — | — | **81** | **`58 / 18 / 5`** | — |
| **全倉淨值** | **去重暨反詰校準後淨值（Net）** | — | — | — | — | **生產碼扣除 `-1 P0`、`-4 P1`、`-2 P2`（共 `-7` 項）** | **22** | **92** | **29** | **81** | — | **`58 / 16 / 7`** *(收斂後 74 檔)* |

#### 2. 跨分片重疊去重對帳明細與測試六大異味（`T-01`–`T-06`）全倉淨計

- **生產碼與測試跨分片去重暨反詰帳本（共 11 項宏觀校準）**：
  1. `[Dedup-C1]`（`-1 P1`）：`yscb/source/core/core/surface/sdk/advanced/__init__.py:L1-100` 非 PEP 562 頂層急切匯入同時列於 `R05 P0-01`（`[P0]`）與 `R06 C-03`（`[P1]`）。因 `bootstrap/__init__.py:L16` 頂層匯入 `_sdk_adv` 直接擊穿冷啟動惰性隔離並連帶載入 `sqlite3`/`space`/`vfs`/`rpc`/`declarative`，保留於 `R05 P0-01`（`[P0]`）並扣除 `R06 C-03`。
  2. `[Dedup-C2]`（`-1 P0`、`-1 P1`）：`yscb/source/core/core/surface/sdk/client_discovery.py` 重造 Tier-1 `.venv` SHA-256 雜湊／`pyvenv.cfg`／哨兵（`R06 C-02` `[P0]`）、`tasks.index.json` 路由解析與 1 行 `is_symlink_or_reparse_path` 轉發殼（`R06 C-05` `[P1]`），已 100% 涵蓋於 `R05 P0-03`（`[P0]`）與 `R05 P1-01`（`[P1]`）；合併為單一處方並強制保留 `R06` 標註之「逐模組 `ModuleManifest` 損毀 fail-open 降級哨兵」與「4 MiB 損毀索引回傳 `()`」20% 分歧不變量。
  3. `[Dedup-C3]`（`-1 P1`）：`R06 C-06` 所列 3 組跨域重複（`_NON_READONLY_SPACE_GRANT_SCHEMES`、`_HOST_CONTROL_FILENAMES`、`now_utc_and_epoch_ms`）已分別計入 `R05 P1-06`、`R01 P1-11`/`R02 F-03` 與 `R04 P1-05`；扣除重複計數，採納 `R06` 跨域單一真源（SSOT）下沉至 `core.foundation` 之架構落點。
  4. `[Dedup-C4]`（`-1 P1`）：泛型 `TypeVar` 遞迴代換分叉（`R06 C-07`）併入 `R05 P1-05`（`declarative.py` vs `cli/index_compiler.py`），一併補齊 `foundation/codec.py:L488-493` 對空元組 `tuple[()]` 之重建防禦。
  5. `[Dedup-C5]`（`-1 P2`）：`sdk/__init__.py:L1` 過時 `"60 符號"` 註解（`R05 P2-01` 與 `R06 C-08` 重疊），合併並連帶修正 `yscb/source/core/README.md:L116` `"45 symbols"`。
  6. `[Dedup-C6]`（跨軌邊界對齊）：`R03 F-18` 後半段指認 `yscb/source/dev/tests/test_release.py:L14` 匯入私有 `ins_parse_remote_index`，與 `R06 §2.1`、`R07 [T-04]` 歸一至測試審計帳本（`R03 F-18` 前半段 `scripts/ci_release_pipeline.py` 非原子寫盤仍獨立保留 1 項 `[P2]`）。
  7. `[Falsif-F1]`（`-1 P2`，跨分片處方矛盾裁決）：`R09 P2-02` 建議將 `agents_workflow/vscode_providers.py` 9 處標準 `ctx.profiler.scope_relative(...)` 改包回 `_prof.py::prof_scope`，與 `R11 F-05` 刪除 `_prof.py` 墊片之方向完全相反。經核驗 `core/execution/runtime/contracts.py:L876-878`，正式執行期 `TaskContext.profiler` 恆回傳非空 `Profiler`/`NullProfiler`；**裁定撤銷 `R09 P2-02`**，禁止為遷就殘缺測試假物件而在生產碼增設 `try/except AttributeError` 包裝。
  8. `[Dedup-T1]`（`-1 [T-04]`）：微核心測試輔助檔硬編碼選配模組名 `"dedicated_gdrive_venv"` 同時見於 `R01`（`yscb/source/core/tests/_paths.py:L30`）與 `R05`（`yscb/source/core/tests/_boot.py:L269`），實為同一組生產／消費路徑常數對，合併為 1 項原子更名（改為 `"dedicated_tier1_venv"`）。
  9. `[Dedup-T2]`（跨分片測試越界歸戶）：`R06 §2.1`、`R03 F-18`、`R07 [T-04]` 與 `R11 [T-04]` 分別通報下游 `tests/` 穿透私有 `core.*`，全倉去重後精確鎖定 **4 支下游測試檔**（`dev/tests/test_builder.py`、`dev/tests/test_release.py`、`gcp-support/tests/_test_helpers.py`、`gdrive-workspace/tests/_fake_drive.py`），後 7 個第一方模組生產碼則為 **100% 零私有 `core.*` 穿透**。
  10. `[Guard-G1]`（`R06 C-01` × `R07 P1-01` 啟動鉤子交互修正）與 11. `[Guard-G2]`（`R01 P0-01` × `FlightLogRouter` × `R05 P1-02` 脫敏規格漏接防護）：詳見 `§2.3` 實證反詰。

- **全倉 81 檔測試套件 `T-01`–`T-06` 六維異味原始與去重淨計表**：

| 異味編號 | 異味維度定義 | 11 分片原始檢出群組數 | 跨分片去重調整 | 全倉淨檢出群組數 | 全倉關鍵實證指標 |
| :---: | :--- | ---: | ---: | ---: | :--- |
| `[T-01]` | 空洞／寬鬆／靜默跳過斷言與受測物過度 Mock | 24 | `0` | **24** | 含 2 組寫盤卻未曾呼叫之幽靈安全探針（`R04`）、14 處僅驗 `rc != 0`（`R06`）、2 處遮蔽生產 `[P0]` 之無型別／跳過 `on_init` 測試（`R10`、`R11`） |
| `[T-02]` | 檔案碎片化、跨子系統傾倒、重複替身與重型夾具浪費 | 39 | `-1`（`_provision_vfs_hub` 跨 `R02`/`R05` 共計） | **38** | 7 支待吸收刪除碎片檔、`>5,600L` 跨子系統錯置程式碼、`>2,500L` 零子行程單元測試誤埋 `@e2e_test`、`90+` 個重複內聯 `_Fake*` 類別 |
| `[T-03]` | 墓碑測試、殘缺半成品空殼與切檔殘留死匯入 | 14 | `0` | **14** | 全倉 `assertFalse(hasattr(...))` 為 **0 件**；主要為 E2E 複製標頭殘留 `600+` 處未使用匯入、2 支 3 行殘缺測試與 Wave 1 退役方法呼叫 |
| `[T-04]` | 逆向跨層耦合、私有 `core.*` 穿透與脆弱散文 Grep | 15 | `-1`（`dedicated_gdrive_venv` 跨 `R01`/`R05`） | **14** | 4 支下游測試檔匯入私有 `core.*`、Core 底層測試向上耦合 `surface.system_render` / `yscb.py`、`agents-workflow` 測試硬掃英文提示詞散文 |
| `[T-05]` | 工作區汙染、句柄清理遺漏與共享沙盒突變風險 | 13 | `0` | **13** | **真實工作區 `git status` 汙染為 0 件（100% 沙盒執行）**；檢出 `_cli_e2e_helpers` 漏關 `proc.stdin`、漏 `try...finally` 與缺 `ISOLATED_SANDBOX`/`addCleanup` |
| `[T-06]` | 負向錯誤攔截、損毀復原與公開 API 零覆蓋缺口 | 63 | `0` | **63** | 涵蓋 `scripts/*.py`（0% 行為測試）、`observability.streams`、`dev.health_check`、`[CRITICAL]` `purge`/`rollback` 子行程、RPC 幀損毀與 `SECURITY_GATED` 煞車等 63 組 `ET-*` 規格 |

---

### 2.2 全倉 22 項實證 P0 關鍵缺陷與正交架構拆分總帳 (Top Verified Full-Repo P0 Defect & Architecture Ledger)

經去重與工作區源碼逐一複核，全倉 **22 項淨值 `[P0]`** 按性質嚴格區分為 **A 類：執行期正確性缺陷、契約斷裂與資源洩漏（13 項）** 與 **B 類：單檔混雜正交變更軸（SRP/CCP 違規）及核心協定雙軌分裂（9 項）**，**零項**為單純因檔案行數高而開立之偽 `[P0]`：

| 淨編號 | 來源分片 | 精確檔案與行號座標 | 類別 | 實證根因與影響危害 | 無損收斂處方（含 R12 反詰護欄） |
| :---: | :---: | :--- | :---: | :--- | :--- |
| `[NP0-01]` | `R03 F-01` | `yscb.py:L846-886, L943-944` | **A. 資源洩漏／安全** | `_fetch_bytes_from_source` 捕獲 `HTTPError`（本身為開啟之回應串流）與 `_SafeRedirectHandler` 拋錯前均未關閉底層串流，於 `-W error::ResourceWarning` 下輪詢 404 候選包即觸發 Socket 洩漏致命錯誤；且 `_validate_http_url` 漏擋 `user:pass@host` 內嵌憑證。 | `S3`：`except HTTPError as exc:` 補 `exc.close()`、重導向拋錯前關閉 `fp`，並對齊 `provider.py` 攔截 URL userinfo。 |
| `[NP0-02]` | `R03 F-03` | `scripts/bootstrap_cabin.py:L394, L409-466` | **A. 組態損毀缺陷** | Phase 1 先以僅含 `core`/`dev` 之最小鍵覆寫宿主 `yscb.config.json`，後續 5 處子行程 `rc != 0` 直接 `return rc`，繞過 `except BaseException:` 回滾區塊，永久截斷開發者原有模組註冊表。 | `S3`：改以 `succeeded = False` + `try...finally` 統一回滾（既有檔案原子寫回原位元組、全新檢出則清除半成品）。 |
| `[NP0-03]` | `R03 F-04` | `scripts/ci_release_pipeline.py:L31-127` | **A. 發布崩潰缺陷** | `_SEMVER4_RE` 拒絕合法預發行版號，且 `_CLAUSE_RE` 漏列 `~=`／`^=`／`2.0.*`（遇 `~=2.0.0.0` 時 `~` 分支誤切出 `"=2.0.0.0"` 傳入 `SemVer4.parse` 直接拋未捕獲 `ValueError` 炸毀 CI）；另 `_fetch_remote_bytes` 使用無上限裸 `urlopen`。 | `S3`：對齊 `yscb.py` 預發行與完整約束運算子語法，HTTP 下載補齊 `ProxyHandler({})`、跳數與 `4 MiB` 串流上限。 |
| `[NP0-04]` | `R02 F-01` | `yscb/source/core/core/filesystem/space/registry.py:L679-694` | **A. 安全邊界繞過** | `SpcCapturedRegistryView.match_path` 對監看器未過濾之 `dirty_paths` 直接呼叫跟隨連結之 `target_hp.path.is_dir()`（`os.stat`），繞過無連結 `lstat` 防線且漏做 `pos_entry_prefixes` O(1) 快篩。 | `S3`：與 `SpaceRegistry.match_path` 共用單次 `_probe_target_lstat_kind`（純 `os.lstat`）與前綴快篩輔助函式。 |
| `[NP0-05]` | `R02 F-02` | `yscb/source/core/core/filesystem/vfs/provider.py:L692-751` | **A. I/O 截斷風險** | POSIX 預設熱路徑 `vfs_read_bytes_posix_fast_path` 以 `O_NOFOLLOW \| O_NONBLOCK` 開啟 `fd` 並驗明 `S_ISREG` 後，漏呼 `os.set_blocking(fd, True)` 即交 `os.fdopen(fd, "rb").read()`，於 FUSE/`virtiofs` 遇 `EAGAIN` 有短讀或拋 `BlockingIOError` 風險。 | `S3`：於 `provider.py:L745` `os.fdopen` 前補齊 `os.set_blocking(fd, True)` 與 `os.set_inheritable(fd, False)`。 |
| `[NP0-06]` | `R01 P0-03` | `yscb/source/core/core/metadata/config/matrix.py:L487-508` | **A. 錯誤碼契約失真** | `_config_write_lock` 寫作 `if not cand_lock.acquire(..., blocking=True, timeout_sec=15.0): raise YscbError(ILLEGAL_LOCK_REENTRANCY)`；惟 `FileLock.acquire(blocking=True)` 逾時直接拋 `TASK_TIMEOUT` 絕不回傳 `False`，致死分支與錯誤契約誤導。 | `S3`：移除永不可達 `if not` 分支並校準 docstring 對齊 `ErrorCode.TASK_TIMEOUT` 真實契約。 |
| `[NP0-07]` | `R05 P0-01`<br>*(`+R06 C-03`)* | `yscb/source/core/core/surface/sdk/advanced/__init__.py:L1-100` | **A. 冷啟動隔離擊穿** | `sdk/advanced/__init__.py` 未實作 PEP 562 `_LAZY_EXPORTS`，導致 `bootstrap/__init__.py:L16` 頂層匯入時一次性把 `sqlite3`、`space`、`vfs`、`rpc` 與 `1,648L` `declarative` 拖入記憶體，亦拖累 60+ 個僅取 `JsonValue` 之下游檔案。 | `S6`：改為標準 PEP 562 `_LAZY_EXPORTS` 惰性門面，並補入 `test_core_architecture.py` 門面守衛清單。 |
| `[NP0-08]` | `R05 P0-02` | `yscb/source/core/core/surface/bootstrap/contract_compiler.py:L140, L1129`、`system_module.py:L167-197`、`sdk/declarative.py:L960-966` | **A. 契約靜默丟失** | `contract_compiler.py:L140` 傳入 `CoreSystemModule` **類別**予僅接受 `_SdkYscbModule` 實例之 `lookup_compiled_module_contracts`，且 `_CustomizedYscbModule` 剝除編譯契約屬性、`L1129` 硬寫 `config_schema=None`，恆靜默回傳 `(None, ())`。 | `S3`/`S5`：令 `lookup_compiled_module_contracts` 多態支援 `type[Module]`、`Module` 與包裝器協定，打通 `core` 組態契約編譯。 |
| `[NP0-09]` | `R06 C-01` | `yscb/source/core/core/surface/sdk/advanced/__init__.py:L43-50, L77-79, L96-98` | **A. 全域單例篡改破口** | 6 個純內核 `bootstrap <-> sdk` 橋接符號（含 `register_sdk_core_session_factory` 等全域工廠寫入器）暴露於下游白名單放行之 `sdk.advanced`（下游直接引用數為 `0`），使任意業務模組可覆寫行程全域啟動單例。 | `S6`：將可變註冊器移入核心內部私有橋接門面；**【R12 護欄】須同步於 `sdk.advanced` 提供零參數冪等 `ensure_local_sdk_bootstrap()` 供 `dev.testing` 呼叫**。 |
| `[NP0-10]` | `R08 P0-01` | `yscb/source/ast/ast_engine/sync_engine.py:L287-292, L362-374`、`module_entry.py:L306-317` | **A. 狀態誤判缺陷** | `collect_status_stats` 在 `registry.spaces` 為空時以過濾後子集 `target_spaces` 取代全量 `configured_spaces` 重算 `ast_config_hash`，導致多空間 `default_spaces` 下執行 `ast status -s <subset>` 恆誤報 `is_stale=True` 並擊穿 O(1) 水位快路徑。 | `S3`/`S5`：統一以 `configured_spaces` 單次計算 `cur_cfg_hash` 傳入 `collect_status_stats`。 |
| `[NP0-11]` | `R08 P0-02` | `yscb/source/ast/ast_engine/l0_service.py:L188-204, L397-422`、`grammar_registry.py:L287, L314, L451` | **A. 快取失步／例外穿透** | 暖駐 Daemon 下 `L0Service._query_cache` 永久快取 `.scm` 且無任何清除鉤子、`_region_cache` 漏納 `.regions.scm` 雜湊，致修改 `.scm` 後 `ast sync --rebuild` 仍靜默套用舊查詢；另 `ts.QueryError` 未轉譯 `YscbError` 直接擊穿批次隔離。 | `S3`：補齊 `L0Service.clear_caches()` 並串接 `clean`/`sync(rebuild=True)`，區域快取鍵納入查詢雜湊，將 `ts.QueryError` 統一轉譯為 `BUSINESS_FAILURE`。 |
| `[NP0-12]` | `R10 C-01` | `yscb/source/vscode-support/vscode_support/workspace_sync.py:L72-95, L489-666` | **A. 跨模組線索契約斷裂** | `DevCheckFinding` 與 `yscb.dev.sdk.CheckFinding` 發生四重欄位失配（缺必填 `category`、`file` vs `file_path`、`line: None` vs `int=0`、`"fail"` vs `"FAIL"`）；一旦任一 `VSCODE_*` 規則觸發即引發 `DataclassCodec` 解碼失敗並被吞沒為 `EXTERNAL_VALIDATOR_ERROR`。 | `S5`：對齊 `agents-workflow/_cli_dtos.py:L25-34` 驗證無誤之鏡像寫法（或 `try: from yscb.dev.sdk import CheckFinding` + 1:1 Fallback DTO），並以強型別 `TaskRef` 測試鎖定。 |
| `[NP0-13]` | `R11 F-01` | `yscb/source/gdrive-workspace/module_entry.py:L347-353, L437-450` | **A. 唯讀零副作用違約** | `GdriveWorkspaceModule.on_init`（與冷呼叫 `status()`）無條件執行 `env.open_database("state.db", ...)`，於未綁定工作區立刻在磁碟建立並遷移 `state.db`，直接違反 `vscode_view` 與 `status`「無 `state.db` 時絕不建庫」契約（連帶 `yscb doctor` 即產生磁碟副作用）。 | `S3`：移除 `on_init` 急切開庫，改為唯讀路徑先以 `ctx.vfs.exists(STATE_DB_URI)` 探測、寫入路徑惰性初始化，並收斂全檔 6 處 `owned_db` 重複樣板。 |
| `[NP0-14]` | `R01 P0-01` | `yscb/source/core/core/foundation/profiler/redaction.py:L179-459` | **B. 層級倒置／重複狀態機** | 零依賴底座直接硬編碼上層 `surface.cli` 之 `core.config.set` / `--module` / `--key` / `--value` / `--local` 命令槽位語意，且兩遍權杖掃描狀態機與未預編譯 Regex 重複。 | `S6`+`S1`+`S3`：抽象為宣告式 `ConditionalValueRedactionRule` 並收斂單遍掃描器；**【R12 護欄】必須確保 Daemon/Worker/SDK 內 `FlightLogRouter.record_perf` 仍持有預設或注入之規則，嚴防非 CLI 軌機密外洩**。 |
| `[NP0-15]` | `R01 P0-02` | `yscb/source/core/core/foundation/primitives.py:L1-2086` | **B. 四正交變更軸混雜** | 單檔混載「領域值物件／路徑守衛」、「AI/CI 工具鏈環境白名單與 `CallerMode` 偵測」、「嚴格 JSON 編解碼」與「218L POSIX Glob DP 編譯器」四條獨立演進軸。 | `S6`：拆分為 `primitives.py`、`env_policy.py`、`json_strict.py`、`glob_matcher.py`，由 `core.foundation` `_LAZY_EXPORTS` 統一轉匯出並同步 `test_core_architecture.py` 白名單。 |
| `[NP0-16]` | `R02 F-03` | `yscb/source/core/core/filesystem/vfs/scoped.py:L86-2142`、`space/{rules,compiler,gitignore,registry}.py` | **B. 三正交軸＋四重控制面複製** | `scoped.py`（`2,270L`）混載 Scheme 控制面裁決矩陣、`ScopedVfs`/`VfsHub` I/O 門面與外部不可信路徑解連結匯入器；且控制面保留根檔／保護子樹於 `space` 4 檔與 `metadata` 重複維護。 | `S6`+`S3`：拆出 `vfs/policy.py`（及樹匯入輔助）與 `space/control_plane.py`，並將宿主控制檔名基石常數下沉至 `core.foundation`。 |
| `[NP0-17]` | `R03 F-02` | `yscb/source/core/core/packaging/installer/models.py:L52-1109` | **B. 三正交軸混雜** | `models.py` 同時承載純凍結 DTO、遠端 `index.json`/`manifest.json` JSON 編解碼器，以及 425L 底層 `O_NOFOLLOW` Inode 防抽換與 Zip 炸彈／大小寫碰撞串流檢驗引擎（零共享鎖）。 | `S6`：將底層檔案描述子與 Zip 串流安全引擎拆出為 `installer/zip_guard.py`，於 `Mode A` 直接更新內部匯入不留別名殼。 |
| `[NP0-18]` | `R05 P0-03`<br>*(`+R06 C-02/05`)* | `yscb/source/core/core/surface/sdk/client_discovery.py:L66-455` | **B. 三正交軸＋核心協定雙軌重造** | `client_discovery.py` 混載無連結檔案讀取、`tasks.index.json` v2 路由解析（與 `cli/index.py` 雙軌）及 Tier-1 `.venv` SHA-256 身分探測（與 `packaging/env/spec.py` 雙軌重寫 ~350L），具高度靜默分裂風險。 | `S6`+`S3`：開放 `surface.sdk` 匯入 `filesystem.fs`，複用 `packaging.env` 唯讀規格／探針與共用路由解析器，嚴格保留逐模組 fail-open 哨兵語意。 |
| `[NP0-19]` | `R08 P0-03` | `yscb/source/ast/sdk.py:L1-1557` | **B. 三正交軸混雜** | 單一 `sdk.py` 混載跨模組 RPC/Event/Contributes 契約、選擇器語法解析器（致 `ast_engine` 跨界匯入私有 `_split_selector_params`）及 ~640L 終端文字渲染與 8K 摺疊器。 | `S6`：拆分為平台原生支援之 `yscb/source/ast/sdk/{__init__,contracts,selector,render}.py` 純契約套件，100% 維持 `yscb.ast.sdk` 單一型別身分。 |
| `[NP0-20]` | `R08 P0-04` | `yscb/source/ast/ast_engine/sync_engine.py:L70-81, L128-390`、`snapshot_ready.py:L16-20` | **B. 讀寫軸耦合逆向拖載** | 零鎖唯讀空間狀態／組態雜湊探針綁死於持鎖寫入引擎 `sync_engine.py` 內，迫使唯讀 `snapshot_ready.py` 匯入 3 個私有底線符號並於冷查詢拖入 `linker` → `store_planner` 整條寫入鏈。 | `S6`：抽離下層唯讀 `ast_engine/space_status.py`（收納水位鍵常數、髒檔計數與 `collect_status_stats`），恢復嚴格單向 DAG。 |
| `[NP0-21]` | `R09 P0-01` | `yscb/source/agents-workflow/{plan_engine.py,sdk.py,markdown_verifier.py}`、`contributes/vscode-support.json` | **B. 微核心領域中立性穿透** | 領域無關工作流微核心遭 5 處軟體工程規則穿透：硬編碼 `P07_walkthrough.md`、`P01` 復原掃描前綴、`sdk.py` 匯出 `extract_active_requirement_ids`、`P06` 測試結論詞彙及 `**/P[0-9]*.md` 監聽遮罩。 | `S6`+`S5`：刪除 `p07_u` 冗餘特判、改掃描帳本 `step.outputs`、將 `extract_active_requirement_ids` 遷回 `agents-workflow-coding`（原子同波更新 6 處呼叫／測試／文件），並參數化 `VerifyMarkdownInput.allowed_bracket_tokens`。 |
| `[NP0-22]` | `R10 C-02` | `yscb/source/vscode-support/extension_src/src/extension.ts:L152-1895` | **B. 六正交軸單體閉包＋`Disposable` 洩漏** | 單一 `1,744L` `activate()` 閉包藉 6 個可變空函式指標混塞 PTY 終端、Config WebviewPanel、`vscode.git` 觀察器、Daemon 雙視圖、動態貢獻視圖與輪詢迴圈（致 `1,897L` 0% 單元測試），且洩漏重複 Config 面板與已關閉 Git 倉庫監聽器。 | `S6`+`S5`：按正交軸拆分為 5 個獨立控制器模組（納入 `build.mjs --test-modules` 測試），以 `Map<modId, WebviewPanel>` 單例復用並於 `onDidCloseRepository` 精確 `.dispose()`。 |

---

### 2.3 跨模組生態系重現模式與反向反詰／跨分片交互風險校準 (Cross-Module Ecosystem Patterns & Devil's Advocate Falsification Adjustments)

#### 1. 五大跨模組生態系結構模式（Cross-Module Ecosystem Patterns）

透過全倉 391 檔橫向交叉比對（搭配 `python yscb.py ast grep` 跨 685 檔實測），單一模組審計中看似孤立之異味實則源於 **5 項全倉級生態系模式**，下游應以平台級統一規範一次收斂，避免各模組各自打補丁：

1. **`[Pattern E-01]` 6 大模組複製貼上 `_prof.py` 測試假物件容錯墊片（全倉 44 檔 / 249 處匹配）**：
   - **實證分佈**：`dev/dev/_prof.py`、`ast/ast_engine/_prof.py`、`knowledge-db/knowledge_db/_prof.py`、`agents-workflow/agents_workflow/_prof.py`、`agents-workflow-coding/agents_workflow_coding/_prof.py` 與 `gdrive-workspace/gdrive_workspace/_prof.py` 6 處逐字重複 `try: prof = ctx.profiler except AttributeError: return nullcontext()`。
   - **根因與統一收斂**：Core 2.0 正式執行期 `TaskContext.profiler` 恆回傳非空 `Profiler`（未啟用時為 `NullProfiler()`），該墊片純為遷就各模組測試內手寫之殘缺 `_FakeCtx`（漏設 `.profiler = NullProfiler()`）。`Mode A` 下應於各模組共用測試替身（或由 `dev.testing` 提供標準輕量 `FakeTaskContext` 基類）補齊 `profiler: Profiler = NullProfiler()`，逐步全面淘汰 `_prof.py` 並直呼標準 SDK `ctx.profiler.scope_relative(...)`（同時否決 `R09 P2-02` 倒退回墊片之建議）。
2. **`[Pattern E-02]` 選配 `ViewProtocol v1` 無頭鏡像死旗標與手寫序列化樣板（`agents-workflow` × `gdrive-workspace` × `vscode-support`）**：
   - **實證分佈**：`agents-workflow/agents_workflow/vscode_dtos.py` 與 `gdrive-workspace/gdrive_workspace/vscode_dtos.py` 為維持對選配模組 `vscode-support` 之零硬依賴無頭運作，各自以 `try: from yscb.vscode_support.sdk import ... except ImportError:` 定義 `_Fallback*` 冷凍 dataclass（經反詰確認為合法選配解耦，予以保留）；惟兩檔皆殘留全倉 **0 引用**之 `HAS_VSCODE_SUPPORT_SDK` 常數（`agents-workflow` 另殘留 0 引用之 `VIEW_PROTOCOL_VERSION` 重匯出），且 `gdrive-workspace/vscode_providers.py` 手寫 88 行逐欄位 JSON 編碼器。應同步拔除死旗標、為 `vscode-support/sdk.py` 補齊 `__all__`（`R10 C-10`），並以 ~20 行通用冷凍 dataclass 遞迴轉換器收斂快照序列化。
3. **`[Pattern E-03]` 跨模組擴充點「弱型別字串 RPC／失配鏡像 DTO」反模式 vs. 強型別 `TaskRef` 雙向契約鎖定**：
   - **全倉對照實證**：
     - **鏡像成功組 vs. 斷裂組**：R12 直接比對 `yscb/source/dev/sdk.py:L201-234`（`CheckFinding`）、`yscb/source/agents-workflow/agents_workflow/_cli_dtos.py:L25-34` 與 `yscb/source/vscode-support/vscode_support/workspace_sync.py:L71-78`：證實 `agents-workflow` 之 `DevCheckFinding` 6 欄位與預設值 100% 精確對齊 `dev.sdk.CheckFinding`，而 `vscode-support` 則發生 4 欄位失配（`[NP0-12]`），且因 `test_ext_synthesizer.py:L576` 以裸字串 `"vscode-support.validate_contributes_and_bundle"` 搭配 `dict` 取值而徹底漏檢！
     - **同源契約缺口**：① `gcp-support/sdk.py` 漏匯出 `AuthStatusOutput` 與 `GCP_AUTH_STATUS_REF`，迫使 `gdrive-workspace` 以裸字串 `"gcp-support.auth.status"` 加 `Mapping.get()` 解包（`R11 F-03`）；② `CoreSystemModule` `doctor` 繞過漏匯出之 `CoreHealthCheckContribution` 直接手拆裸 `dict`（`R01 P1-02`）；③ `dev` 與 `agents-workflow` 內部各自雙重定義 `_CoreEnvListReply`（`R07 P1-05`）與 `_CoreCompileContractsReq/Resp`（`R09 P1-02`）。
   - **生態系準則**：所有跨模組選配擴充點一律採用 `try: from yscb.<target>.sdk import ... except ImportError:` + **單元測試 `dataclasses.fields` 1:1 欄位對齊斷言**，並嚴禁測試以裸字串 `c.call("mod.task", {...})` 繞過強型別 `TaskRef` 編解碼驗證。
4. **`[Pattern E-04]` 生產碼 100% 純 SDK 合規 vs. 下游 `tests/` 4 檔穿透私有 `core.*` 之根因修補**：
   - 全部 8 個下游第一方模組共 `294` 處靜態 `core.*` 生產匯入 **100% 嚴守 `core.surface.sdk{.advanced}`**（唯一動態穿透為 `dev/testing/fixtures.py:L283`）。下游測試僅存之 4 支越界檔案中，`gcp-support/tests/_test_helpers.py` 與 `gdrive-workspace/tests/_fake_drive.py` 之所以匯入私有 `core.filesystem.vfs.VfsHub`，係因 `dev.testing` 缺乏免啟動完整 `YscbClient` 之輕量沙盒 `ScopedVfs` 建構輔助。於 `dev.testing` 正式提供受控沙盒 VFS 工廠並搭配 `sdk.advanced.ensure_local_sdk_bootstrap()`，即可令全倉下游生產＋測試達成 **100% 零私有 `core.*` 匯入**。
5. **`[Pattern E-05]` 測試夾具重型化錯置（`>2,500L` 純邏輯測試誤埋 `@e2e_test`）與 `90+` 個內聯 `_Fake*` 替身氾濫**：
   - 橫跨 `R04`（8 支方法）、`R06`（`core_a` 全檔 100% 零子行程及 `core_b/c`、`bootstrap`、`lifecycle`、`rc_e2e_b` 逾 `2,500L`）、`R07`（6 支方法）、`R08`（3 支方法）、`R09`（2 支方法）與 `R10`（2 段 DTO 渲染測試），大量零子行程、零沙盒 I/O 之純記憶體測試被掛載於 `@e2e_test` 或 `WorkspaceTestFixture`，不僅拖慢完整回歸，更導致**日常預設軌道 `python yscb.py dev test <mod> -j 2` 完全跳過該批核心單元防線**！同時 `ast`（8 套）、`agents-workflow`（30 套）、`knowledge-db`（34 套）、`dev`（3 套 Spy VFS）與 `core/execution`（8 套 Provider）重複於方法內手刻超過 `90` 個內聯替身類別（伴隨數十處 `# type: ignore`），亟需各模組提煉單一強型別 `_*_test_doubles.py` 共用。

#### 2. Devil's Advocate 跨分片處方碰撞校準與「三不拆」防禦裁決

以下 **6 項跨分片交互碰撞護欄** 均經 R12 以 `python yscb.py ast refs` 與 `python yscb.py ast grep` 對工作區源碼實測驗證，下游實作**必須嚴格遵守，否則將引發跨層回歸或機密外洩**：

| 碰撞編號 | 交互分片與處方 | 工作區源碼實證碰撞根因（R12 `ast refs` / `ast grep` 查獲） | 強制協同順序與修正後處方 |
| :---: | :--- | :--- | :--- |
| **`[Guard-01]`** | `R06 C-01`（封閉 `sdk.advanced` 啟動註冊器）<br>×<br>`R07 P1-01`（移除 `fixtures.py` 動態匯入並於 `ast_rules` 封殺 `import_module`） | `yscb/source/dev/dev/testing/fixtures.py:L283-284` 呼叫 `importlib.import_module("core.surface.bootstrap")` 觸發 `register_sdk_*_factory`。若 `R06` 僅移除 `sdk.advanced` 註冊器而不留公開冪等入口，`dev.testing` 將無合法途徑啟動本地 `YscbClient`；若 `R07` 先於 `ast_rules.py` 攔截 `import_module` 而未先遷移 `fixtures.py`，`dev check dev --strict` 將立即自爆（另確認 `core` 內 13 個 PEP 562 `__init__.py` 與 `module_loader.py` 不受下游模組規則誤殺）。 | **先 Core 後 Dev**：Wave 1 於 `core` 將可變 `register_sdk_*_factory` 移入核心私有橋接門面（阻絕下游篡改工廠），**同時於 `core.surface.sdk.advanced` 公開零參數冪等 `ensure_local_sdk_bootstrap() -> None`**；Wave 2 於 `dev` 將 `fixtures.py` 改接該公開函式，同提交啟用 `ast_rules.py` 之 `import_module` 靜態守門。 |
| **`[Guard-02]`** | `R01 P0-01`（移除 `redaction.py` 硬編碼 `core.config.set`）<br>×<br>`FlightLogRouter`（`flight_log.py:L696`）<br>×<br>`R05 P1-02`（自 `cli/__init__.py` 移除 `cli_redaction_flag_spec`） | **重大反詰攔截**：經 `ast refs` 追蹤 `redact_cli_args` 與 `FlightLogRouter`，`flight_log.py:L696`（`FlightLogRouter.record_perf`）以預設無參數呼叫 `redact_cli_args(entry.args)`，且 `FlightLogRouter` 於 `daemon/service.py:L162`、`runtime/worker_entry.py:L126`、`sdk/client.py:L237` 等**禁止匯入 `core.surface.cli` 之下層／SDK 位置**實例化！若依 `R01 P0-01` 單純把 `core.config.set` 脫敏邏輯搬去 `surface.cli` 注入，Daemon／Worker／SDK 飛行日誌將**直接明文洩漏 `core.config.set` 機密值**；且若 `bootstrap` 需讀取 `cli_redaction_flag_spec` 注入 `WorkspaceKernel`，則 `R05 P1-02` 刪除 `cli/__init__.py::cli_redaction_flag_spec` 將違反 `test_core_architecture.py` 跨子包門面規則！ | **雙重修正**：(1) 於 `redaction.py` 將命令槽位規則資料化為 `ConditionalValueRedactionRule`，並由 `FlightLogRouter.__init__` 接收選配 `redaction_spec: Optional[CliRedactionFlagSpec]`（未注入之純 SDK／Worker 路徑仍保有 `core.config.set` `--value` 預設保護規則）；(2) **撤銷 `R05 P1-02` 對 `cli/__init__.py::cli_redaction_flag_spec` 之移除**，保留其作為 `cli -> bootstrap` 合法門面契約。 |
| **`[Guard-03]`** | `R07 P1-04`（刪除 `LogicalTestFixture` 6 支 1 行 `assert_*` 轉發殼）<br>×<br>`R10`（`vscode-support/tests`） | 經 `ast grep "self.assert_"` 跨越全倉 377 支 `.py` 檔實測：除 `dev` 自身 3 處外，外部唯一呼叫端位於 `yscb/source/vscode-support/tests/test_jsonc_and_projector.py`（20 處 `self.assert_outcome_ok`）與 `test_ext_synthesizer.py`（8 處 `assert_outcome_ok` + 1 處 `assert_cli_ok`），合計 **32 處精確命中**。若 Wave 2 單獨部署 `dev @build`，`vscode-support` 測試將立即拋 `AttributeError`。 | 於移除 `dev/testing/fixtures.py:L196-257` 轉發殼之**同一原子提交（或同子計畫）**同步更新 `vscode-support/tests/` 該 2 檔共 29 處呼叫改用 `from dev.testing import assert_outcome_ok, assert_cli_ok`。 |
| **`[Guard-04]`** | `R08 P0-03`（`yscb/source/ast/sdk.py` 拆分為 `ast/sdk/` 套件）<br>×<br>Core／Dev／VS Code 工具鏈 | 經 `ast grep "sdk.py" --ftype py` 全倉核驗：`core/execution/runtime/module_loader.py:L231`、`worker_spawn.py:L99`、`contract_compiler.py:L968`、`dev/ast_rules.py:L476`、`dev/testing/worker.py:L103` 與 `vscode-support/vscode_support/stub_bridge.py:L178` **全數已原生支援 `sdk/__init__.py` 套件結構**！ | 處方安全放行；僅須依 `R08` 清單同步更新 `ast/tests/test_e2e_scenarios_and_extensions.py:L86` 之單檔路徑斷言（未來若其他模組跟進套件化，注意 `dev/tests/test_sdk.py:L94` 專測 `dev/sdk.py` 單檔）。 |
| **`[Guard-05]`** | `R09 P0-01`（自 `agents-workflow/sdk.py` 遷出 `extract_active_requirement_ids` 並參數化 `markdown_verifier`）<br>×<br>`agents-workflow-coding` | 執行計畫本身（如 `code.full`）即依賴已部署之 `agents-workflow` 與 `agents-workflow-coding` 進行 `yscb aw plan check`（包含 `P01`–`P06` 門禁）。若兩模組分拆於不同波次部署 `@build`，過渡期會觸發 `ImportError` 或將 `P06_test_plan.md` 之 `[測試通過]` 誤判為未替換佔位符！ | `agents-workflow` 與 `agents-workflow-coding` **必須綁定於同一交付子計畫內同步修改、同步 `dev build` 並同步安裝 `@build` + `aw release`**。 |
| **`[Guard-06]`** | `R01 P0-02`（`primitives.py` 四軸拆分）<br>×<br>`R02 F-03`、`R04 P1-05`、`R06 C-06`（跨域常數／時戳下沉） | 多個分片同時建議向 `core.foundation` 下沉符號（`R04` 建議 `now_utc_and_epoch_ms` 入 `observability`，`R06` 建議入 `primitives`，`R02`/`R06` 建議下沉 `HOST_CONTROL_FILENAMES`）。 | **統一落點裁定**：`now_utc_and_epoch_ms` 定錨於 `core.foundation.observability`；`HOST_CONTROL_FILENAMES` 與受保護控制面子樹根集合定錨於拆分後之 `core.foundation.primitives`；兩者均重匯出於 `core.foundation.__all__` 並一次性登錄 `test_core_architecture.py` 匯入白名單。 |

- **全倉 `S6` 三大禁拆閘門與 `D2` 偽死碼排除總結**：
  - 全倉 **35 個高行數核心狀態機、自指紋管線與單檔啟動器**經逐一反詰確認**禁止按 LOC 強拆**，代表性保護標的包括：`yscb.py`（`2,946L` Day-0 純標準庫單檔不變量）、`foundation/codec.py`（`2,870L` 共享型別快取）、`dev/checker.py`（`2,689L` 自指紋規則管線）、`execution/runtime/dispatcher.py`（`2,369L`）、`execution/daemon/service.py`（`1,944L`）、`foundation/proc.py`（`1,909L`）、`packaging/installer/engine.py`（`1,837L`）、`filesystem/storage/database.py`（`1,796L` WAL 雙鎖序狀態機）、`surface/sdk/declarative.py`（`1,648L`）、`surface/bootstrap/factory.py`（`1,573L`）、`dev/ast_rules.py`（`1,557L` 自指紋）、`agents-workflow/plan_engine.py`（`1,552L`）、`gdrive-workspace/reconciler.py`（`1,351L` 五階三方鎖狀態機）、`ast/ast_engine/linker.py`（`1,309L` 4-Pass 共享索引）及 `gcp-support/sdk.py`（`808L` 純契約單檔限制）。
  - 全倉 **22 組靜態 `callers == 0` 之合法公開／動態契約**經 `ast grep` 雙重驗證成功排除誤刪風險（包含 `core.surface.sdk` 9 項與 `sdk.advanced` 14 項公開嵌入契約、`dev.sdk` 46 項 `TaskRef` DTO、`SpaceRegistry.is_watch_dir_pruned` 屬性綁定、`WriteTransaction.delete_watermark` 跨模組呼叫、`_boot.py::cli_oneshot_main` 子行程 `--cli-oneshot` 入口、`agents-workflow` 之 `scaffold_outputs`/`check_outputs` 公開鉤子、`RpcConnectionFsm.getEpoch()` 測試探針及 `GCP_REST_CALL_REF`/`GDWS_*_REF` 公開控制面契約）。

---

### 2.4 全倉 81 檔測試套件健康度與 1:1 淨化收斂藍圖 (Full-Repo Test Suite Health & 81-File Purification Blueprint)

#### 1. 全倉 81 檔 $\to$ 74 檔正準 1:1 子系統拓撲收斂總表

- **處置口徑正規化說明**：各分片原始加總為 `Keep: 58 / Merge: 18 / Delete: 5`（共 81 檔），其中 `R09` 將兩支「方法 100% 併入正準檔後自磁碟刪除之碎片檔」（`test_compiler_cache_and_frontmatter.py`、`test_base_assets_e2e.py`）標記於 `Merge`，而 `R06`（4 檔）與 `R10`（1 檔）將同類「吸收後刪除之碎片檔」標記於 `Delete`。按全倉統一正規化口徑（**保留原檔名且無跨檔結構重組為 `Keep`；原位接收／遷出大規模跨檔區塊或原位正名為 `Merge`；方法全數遷出後自版本庫移除檔案為 `Delete`**），全倉 **81 支測試檔**收斂為 **`Keep: 58`、`Merge: 16`、`Delete: 7`**，最終落定為 **74 支 1:1 正準子系統測試與夾具檔（淨減 7 支歷史碎片檔）**：

| 動作分類 | 涉及檔數 | 具體檔案清單與目標正準歸宿（100% 保留並強化有效正負向覆蓋，零遺失 `T-06` 邊界） |
| :--- | ---: | :--- |
| **`Delete`（吸收後移除碎片檔）** | **7 檔** | 1. `yscb/source/core/tests/test_surface_cli_e2e_core_a.py`（100% 零子行程 $\to$ 歸還 `test_surface_cli.py`、`test_surface_bootstrap.py`）<br>2. `yscb/source/core/tests/test_surface_cli_e2e_core_b.py`（子行程安全歸 `test_surface_cli_e2e_bootstrap.py`、熱同步歸 `lifecycle.py`、純單元歸 `test_surface_{cli,sdk}.py`）<br>3. `yscb/source/core/tests/test_surface_cli_e2e_core_c.py`（`init` 歸 `bootstrap.py`、`doctor` 歸 `obs.py`、白名單單元歸 `test_surface_{cli,sdk}.py`）<br>4. `yscb/source/core/tests/test_rc_e2e_b.py`（多行程 RC 併入 `test_runtime_daemon_e2e.py`；純 `DataclassCodec` 歸 `test_foundation.py`；純 `FileLock` 歸 `test_fs.py`）<br>5. `yscb/source/agents-workflow/tests/test_compiler_cache_and_frontmatter.py`（9 方法 1:1 併入 `test_compiler_and_releaser.py` 與 `test_releaser_and_locale.py`）<br>6. `yscb/source/agents-workflow/tests/test_base_assets_e2e.py`（拔除 `__@{` 墓碑與 `manual-yscb-dev` 逆向耦合後併入 `test_releaser_and_locale.py` 與 `test_plan_engine_and_backlog.py`）<br>7. `yscb/source/vscode-support/tests/test_bundle_sync.py`（58L 單方法 1:1 併入 `test_ext_synthesizer.py`） |
| **`Merge`（正名重組／跨子系統雙向歸位）** | **16 檔** | • **人工切檔／非標準命名正名重組（4 檔 $\to$ 4 正準檔）**：`core/tests/test_runtime_daemon_{a,b}.py` $\to$ 重組為 1:1 `test_execution_runtime.py` 與 `test_execution_daemon.py`（純邏輯回歸 `test_execution_core.py`）；`core/tests/test_rc_e2e_a.py` $\to$ 正名為 `test_runtime_daemon_e2e.py`；`knowledge-db/tests/test_governance_unit.py` $\to$ 正名為 `test_governance.py`。<br>• **跨子系統越界傾倒剝離與純化（12 檔原地整併）**：`core/tests/{test_vfs,test_storage,test_space}.py`（自 `3,405L` `test_space.py` 剝離 `~1,150L` `vfs`/`storage` 錯置碼）、`core/tests/test_packaging_installer.py`（自 `5,466L` 剝離 `~1,950L`/36% `metadata`/`env` 錯置碼）、`core/tests/test_surface_cli_e2e_{launcher,bootstrap,lifecycle,obs}.py` 與 `_cli_e2e_helpers.py`（清除每檔 60–101 個複製死匯入並修復 `proc.stdin` 洩漏）、`knowledge-db/tests/test_store_and_sync.py`、`vscode-support/tests/test_ext_synthesizer.py`、`vscode-support/extension_src/test/extension.test.mjs`。 |
| **`Keep`（原位保留＋方法級純化與 `ET-*` 補齊）** | **58 檔** | 其餘 58 支已對齊 1:1 子系統所有權之測試與輔助檔（含各模組 `__init__.py`、Core 單元檔及 `dev` 8 檔、`ast` 8 檔、`agents-workflow*` 6 檔、`knowledge-db`/`vscode-support` 4 檔、`gcp-support`/`gdrive-workspace` 13 檔）；若於 `R03` 選擇獨立建立 `test_root_scripts.py` 覆蓋 `scripts/{bootstrap_cabin,ci_release_pipeline}.py`（或擴充 `test_launcher_audit.py`），亦嚴格符合 1:1 子系統邊界。 |

#### 2. `core/tests/` 跨分片方法遷移防撞路由與全倉測試效能／覆蓋收益

- **`core/tests/` 跨分片寫入衝突防護矩陣**：由於 `R01`–`R06` 存在多對一之跨檔方法歸還（例如 `test_foundation.py` 同時接收 `R02 test_fs`、`R05 test_surface_sdk` 與 `R06 test_rc_e2e_b` 遷入案例；`test_metadata_{config,contributes}.py` 接收 `R03 test_packaging_installer` 遷回之 `~1,700L`；`test_surface_{bootstrap,cli,sdk}.py` 接收 `R04` 渲染斷言與 `R06` 逾 `2,500L` 純記憶體測試），**下游執行 `core/tests/` 整併時，應於 Core 生產碼穩定後按「先單元接收檔、後 E2E 剝離刪除檔」或單一 Core 測試純化子計畫原子執行**，嚴禁平行子代理同時編輯同一支 `core/tests/test_*.py`。
- **四大可量化工程與速度收益**：
  1. **預設軌道（`Logical + Contract`）找回 `>2,800L` 隱形單元防線**：將誤埋於 `@e2e_test` 之 `>2,500L` Core 純記憶體測試（`R06`）與 `R04`/`R08`/`R10` 零子行程測試遷回 `LogicalTestFixture`，並將 `R07`/`R08`/`R09` 共 11 支零沙盒 I/O 方法卸除 `WorkspaceTestFixture` 開銷，使日常 `python yscb.py dev test <module> -j 2` 即刻覆蓋完整邊界。
  2. **大幅削減 Windows / 容器 E2E 冷啟動乘法稅**：合併 `_e2e_fixture.py` 雙重孤兒檢查為單次批次掃描（每測試 `tearDown` 省去 `2N` 次 Windows `powershell.exe` WMI 冷啟動，每方法省 4–8 秒）、記憶化重複 26 次之 123 檔 `_package_core_release_zip` 壓縮、合併 `TestRcE2EPartA/B` 省去第 2 套離線 wheelhouse `.venv` 解壓建置。
  3. **根除「遮蔽生產 `P0`」之失真測試**：修復 `vscode-support` 無型別 `dict` 呼叫（曾掩蓋 `[NP0-12]`）、`gdrive-workspace` 繞過 `self.client()` `on_init`（曾掩蓋 `[NP0-13]`）、`core/execution` 寫盤未呼叫之 `"peera.steal"` / `"prober.bypass"` 幽靈探針，以及 `scripts/*.py` 0% 行為覆蓋盲區（曾掩蓋 `[NP0-02]`、`[NP0-03]`）。
  4. **補齊 63 組 `ET-*` 負向與損毀復原規格**：於既有正準測試檔內閉環補齊 `[CRITICAL]` `purge`/`rollback` 真實子行程阻斷、RPC 幀損毀／`CALL_ACCEPTED` 斷線禁重試、`dev.health_check`、`observability.streams`、暖駐 `.scm --rebuild`、OAuth `503` 保命不刪憑證與 `SECURITY_GATED` 大量上傳煞車。

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論（Full-Repo Architectural & Test Health Verdict）**：
  1. **宏觀架構基線高度穩健（零循環依賴、生產碼 100% 純 SDK 隔離）**：跨越全倉 **391 檔 / 228,817 LOC** 實證確認，微核心 `core` 六域單向 DAG（1,933 處匯入 / 408 條跨域邊）達成 **0 向上逆向邊、0 循環匯入**；全部 8 個下游第一方模組生產碼之 294 處靜態 `core.*` 匯入 **100% 遵守 `core.surface.sdk{.advanced}` 純契約邊界**（零原生宿主檔案／SQLite／未受管執行緒逃逸），且全倉 35 個大型並行狀態機與線性引擎均符合 `S6` 三大禁拆閘門，架構骨幹無須翻修。
  2. **全倉去重暨反詰後淨計問題規模**：
     - **生產程式碼（310 檔）**：原始 11 分片直加為 `P0: 23 / P1: 96 / P2: 31`（150 項）；經 R12 扣除跨分片重疊與反詰撤銷（`-1 P0`、`-4 P1`、`-2 P2`）後，**全倉淨值為 `[P0]` 22 項、`[P1]` 92 項、`[P2]` 29 項（淨計 143 項）**。其中 22 項 `[P0]` 精準聚焦於 13 項真實執行期資源／契約／快取缺陷（如 `yscb.py` `HTTPError` Socket 洩漏、`scripts/` 回滾繞過與 `~=` 解析崩潰、`space` 髒路徑 `is_dir` 穿透連結、`vfs` POSIX 快路徑漏設阻塞模式、`sdk.advanced` 急切匯入與啟動單例暴露、`CoreSystemModule` 契約查表恆空、`ast` 子集狀態誤判與 `.scm` 快取失步、`vscode-support` `DevCheckFinding` 解碼斷裂、`gdrive-workspace` `on_init` 急切建庫）及 9 項明確違反 SRP/CCP 之正交軸混雜與領域中立穿透。
     - **測試套件（81 檔）**：**100% 沙盒執行（0 件真實工作區汙染、0 件 `hasattr` 墓碑）**；依統一正規化處置收斂為 **`Keep: 58`、`Merge: 16`、`Delete: 7`（最終 74 支 1:1 正準測試檔）**，並鎖定 `T-01: 24`、`T-02: 38`、`T-03: 14`、`T-04: 14`、`T-05: 13` 及 `T-06: 63` 組 `ET-*` 負向補強規格。
  3. **需開發者一併確認之 1 項微契約裁決（源自 `R01 P1-04`）**：`FlightLogRouter.module_log_path`（全倉 0 生產呼叫，對應 `docs/core/foundation.md:L131` 所載 `3+1` 日誌之 `+1` 預留口）於 `Mode A` 下建議**直接裁撤為純 3 軌路由並同步更新文件與測試**（或選擇保留預留口並將參數收緊為 `ModuleId`）。

- **後續交付軌道比較與拓撲波次建議（Post-Research Delivery Exit Roadmap）**：

| 交付選項 | 工作流配置 | 適用範圍與執行機制 | 優勢與風險權衡 | 推薦度 |
| :--- | :--- | :--- | :--- | :---: |
| **選項 A（首選推薦）** | **`aw.batch` 依單向拓撲 DAG 分 5 波次（8 個 `code.full` 子計畫）全量收斂** | 以 `aw.batch` 統一納管全倉 143 項淨處方與 81$\to$74 檔測試純化，嚴格沿模組依賴 DAG 由底向上分波建置、`dev test -j 2` 驗收並部署 `@build` 後再推進下一波。 | **徹底滿足 `[Guard-01]`–`[Guard-06]` 跨模組原子協同約束**，單一子計畫變更半徑可控（符合 `<=150L` 單次寫入與 `P06` 門禁），且可統一追蹤延後項（`DI-XX`）。 | **★ 首選** |
| **選項 B（分期止血）** | **聚焦型 `code.full` 先清零 22 項 `P0` ＋ 高危 `T-01/T-04/T-06`，其餘 `P1/P2` 登錄 `/todo`** | 開立 2–3 個獨立 `code.full` 計畫優先修復全部 22 項 `[P0]`、補齊 `scripts/` 與關鍵負向測試並拔除 4 檔私有 `core.*` 測試匯入；92 項 `P1` 與 29 項 `P2` 分批轉入 `TODO.md`。 | 首期交付最快、風險面立竿見影收斂；惟測試大檔跨子系統剝離（如 `test_space.py`、`test_packaging_installer.py`、E2E 7 碎片檔刪除）留待次期將承受二次搬移成本。 | 次選（適合時程緊迫時） |
| **選項 C（僅限孤立修補）** | **`aw.revision` / `code.iterate` 快速修訂軌** | **僅適用於零公開契約變動之孤立單點修復**（如單獨修補 `scripts/{bootstrap_cabin,ci_release_pipeline}.py` 之 `[NP0-02]`/`[NP0-03]`）。 | **不適合**跨模組 `Mode A` 門面收斂、正交拆檔（`S6`）或 81$\to$74 檔測試重組（缺乏前置 `P01`–`P05` 跨檔呼叫端對帳易觸發 Two-Strike）。 | 僅限 `scripts/` 先行熱修 |

- **推薦選項 A（`aw.batch` 五波次 8 子計畫拓撲 DAG 執行藍圖）**：
  - **Wave 1 — Core 底座、六域門面與啟動腳本收斂（3 個依序子計畫，落實 `[Guard-01, 02, 06]`）**：
    - `sub_01`（`R01` + `R02`）：拆分 `foundation/{primitives,env_policy,json_strict,glob_matcher}.py`、落地資料化 `ConditionalValueRedactionRule`（保底 `FlightLogRouter.record_perf` 脫敏）、下沉 `HOST_CONTROL_FILENAMES` 與 `now_utc_and_epoch_ms`、修復 `matrix._config_write_lock`、`space` `lstat`、`vfs` `set_blocking` 並拆出 `vfs/policy.py` 與 `space/control_plane.py`（同步純化 R01/R02 12 支單元測試）。
    - `sub_02`（`R03` + `R04`）：修復 `yscb.py` Socket 洩漏與 URL userinfo、`scripts/{bootstrap_cabin,ci_release_pipeline}.py` 回滾與 `~=` 解析、拆出 `installer/zip_guard.py`、修正 `rpc` `HELLO.peer_pid`、清除 `execution`/`packaging` 死碼與轉發殼，重組 `test_execution_{core,runtime,daemon}.py`、剝離 `test_packaging_installer.py` 越界段落並補齊根腳本測試。
    - `sub_03`（`R05` + `R06`）：將 `sdk/advanced/__init__.py` 轉為 PEP 562、封閉可變啟動工廠並公開 `ensure_local_sdk_bootstrap()`（保留 `cli.__init__::cli_redaction_flag_spec`）、修復 `lookup_compiled_module_contracts` 多態查表、收斂 `client_discovery.py` 與雙層熱 RPC 代理，最後原子執行 Core E2E 11$\to$7 檔刪除整併與 `>2,500L` 單元測試歸位。
  - **Wave 2 — 基礎工具鏈與語法圖譜引擎（2 個可平行設計、依序 `@build` 部署之子計畫，落實 `[Guard-01, 03, 04]`）**：
    - `sub_04`（`R07` `dev`）：`fixtures.py` 改接 `ensure_local_sdk_bootstrap()` 並啟用 `ast_rules.py` `import_module` 攔截、提供 `dev.testing` 輕量沙盒 `ScopedVfs` 與標準 `NullProfiler` 測試替身、靜態化 `StressTestGuard.run_concurrent`、移除 `LogicalTestFixture` 6 支 1 行轉發殼（**同提交同步更新 `vscode-support/tests` 29 處呼叫**）並收斂 `DevAuditSession`。
    - `sub_05`（`R08` `ast`）：修復 `collect_status_stats` 子集雜湊誤判、`L0Service` `.scm` 快取失效與 `ts.QueryError` 轉譯、抽離唯讀 `space_status.py`、將 `sdk.py` 拆為 `ast/sdk/` 純契約套件，並完成 8 支測試檔 `ISOLATED_SANDBOX` 與 `ET-AST-01..04` 補強。
  - **Wave 3 — 知識庫與工作流雙模組同步收斂（1–2 個子計畫，落實 `[Guard-05]`）**：
    - `sub_06`（`R10a` `knowledge-db` + `R09` `agents-workflow` & `agents-workflow-coding`）：修復 `knowledge-db` `Sequence` 註記與 `docs_check`/`gate_sync_docs` 管線去重並正名 `test_governance.py`；**同一原子子計畫同步更新 `agents-workflow` 與 `agents-workflow-coding`**（遷出 `extract_active_requirement_ids`、參數化 `VerifyMarkdownInput.allowed_bracket_tokens`、清除 `compiler.py` 27 項轉匯出、正交拆分 `hooks_*.py` 與 `gates_*.py`、移除 2 支碎片測試檔並執行 `@build` + `aw release`）。
  - **Wave 4 — VS Code 雙半部與 GCP 憑證傳輸底座（1 個子計畫）**：
    - `sub_07`（`R10b` `vscode-support` + `R11a` `gcp-support`）：對齊 `vscode-support` `CheckFinding` 線索契約、將 `extension.ts` 1,744L `activate()` 拆分為 5 個無洩漏控制器並重編譯驗證 `<200 KiB` bundle、合併刪除 `test_bundle_sync.py`；於 `gcp-support/sdk.py` 上提 `AuthStatusOutput`／`GCP_AUTH_STATUS_REF`／傳輸門檻常數、修復 `STORAGE_CORRUPT` 吞錯並拔除 `_test_helpers.py` 私有 `core.filesystem.vfs` 匯入。
  - **Wave 5 — Google Drive 協作同步終端收斂（1 個子計畫）**：
    - `sub_08`（`R11b` `gdrive-workspace`）：修復 `on_init` 與 `status` 惰性開庫契約（`[NP0-13]`）、改接強型別 `GCP_AUTH_STATUS_REF`、移除 `_prof.py` 與 `HAS_VSCODE_SUPPORT_SDK` 死旗標、完成 `reconciler`/`scanner`/`drive_client` 內部 `S1`/`S3`/`S4`/`S5` 收斂、拔除 `_fake_drive.py` 私有 `core.filesystem.vfs` 匯入並補齊 `SECURITY_GATED`／`ROUTE_SHADOW`／`Detached HEAD` 負向測試。

- [x] 確認開發者對調研結論與後續方向之拍板
