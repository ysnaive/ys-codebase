# 專題調研與分析報告：Wave 1 閉環對齊體檢、打磨項根因診斷與下游波段接縫評估 (R01_wave1_closure_alignment_and_polish_rca.md)

> 調研主題：Wave 1 全閉環架構健康度對齊、`2026_12_19_1612` 全議題精確根因診斷與 Wave 2/3 接縫風險評估  
> 建立日期：2026-12-19  
> 所屬主計畫：2026_12_19_1612_core_dev_v2_ux_and_path_polish  
> 調研狀態：Concluded  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心問題**：
  - 專案於 `2026-12-12` 至 `2026-12-19` 期間連續完成三大結構性里程碑：`2026_12_12_1015_core_v2_downstream_readiness_fixes`（事件訂閱 `background_only` 脫鉤佇列與 `core.env.list` `site_packages_uris`）、`2026_12_12_1032_core_v2_skeleton_slimming_umbrella`（確立 `AGENTS.md` §4 `Honest-but-Buggy` 威脅模型並四刀淨刪 `11,279 LOC` 敵對黑魔法與重型併發狀態機）、以及 `2026_12_13_1140_core_v2_dev_toolchain_umbrella`（全 6 支子計畫完封 Wave 1.3 `Dev 2.0` 工具鏈、`dev.md` 升格第 19 份 Active Living Spec、舊 `core_v2/tests/` 全面拆遷為自託管 `core/tests/` 與 `verify_repo_meta.py`）。
  - 隨 `sub_06` 9 步空白目錄實機自舉試用完成，目前已開立本打磨計畫 `2026_12_19_1612_core_dev_v2_ux_and_path_polish`（Phase 00 `Discussing`）準備收斂本地路徑去 `.` 前綴、`[Launcher Update]` 假陽性警告、CLI `--help` 對標 1.x 及三項候選延伸打磨。在正式定案 `P00_discuss.md` 並跨入 Wave 2 生態系模組遷移前，亟需進行一次跨「微內核實碼、自舉工具鏈、治理文檔 SSOT 與下游波段接縫」的全面冷眼對齊體檢，確認演進路線有無偏移或潛伏地雷。
- **調研目標與範疇**：
  1. **Wave 1 完工基線實證核驗**：於隔離沙盒實機驗證 `verify_repo_meta.py`（19 份活規格）、`dev check`（34 條無特例規則）、`dev test` 自託管測試探索與日常回歸，以及 `core_v2/yscb.py` 冷啟動匯入鏈耗時剖析。
  2. **`2026_12_19_1612` 全 6 項議題精確根因定錨**：逐一查清 3 項必做與 3 項待拍板延伸議題的底層 `file:line` 根因、真實影響半徑與隱藏連鎖陷阱（特別是 `config.local` 去 `.` 前綴對母倉 Git 與 Google Drive `cloud` 同步空間的衝擊）。
  3. **Wave 2 / Wave 3 遷移接縫與未來 Roadmap 藍圖糾偏**：檢驗 `AccessPolicy`、`dev check` AST 規則、`COALESCE` 移除後之索引併發模型、12 處滯後治理文檔 SSOT，以及 `plans/roadmap/` 六份演進藍圖與 `Core 2.0` 憲法的一致性。

---

## 2. 核心分析與評估 (Core Analysis & Evaluation)

- **核心分析與實證內容**：本次調研透過三路獨立正交審查軌道（Track 1 微內核與啟動器剖析、Track 2 `Dev 2.0` 工具鏈與自託管測試實測、Track 3 全域治理文檔與下游接縫稽核）完成全量源碼與動態沙盒驗證，分述如下。

### 2.1 Wave 1 完工基線與沙盒實機跑測驗證矩陣

1. **程式碼規模與瘦身收斂對照**：
   - `core_v2/source/core/core/`（94 支 `.py`，共 **`82,820 LOC`**）：`foundation` `9,196`、`filesystem` `14,182`、`metadata` `11,334`、`packaging` `9,945`、`execution` `20,821`、`surface` `17,335`；檢索已拔除之 `StepFlight` 與 `COALESCE` 於內核實碼及 18 份 Core 活規格均為 **0 殘留**；`LogRotator` 回補之 `_advisory_log_lock`（`foundation/observability.py:768-804`）嚴守純標準庫 `msvcrt.LK_NBLCK` / `fcntl.flock` 與單向鎖序，完全契合 `Honest-but-Buggy` 準則。
   - `core_v2/yscb.py`：**`2,235 LOC`**（較 `archive/core-v2-hardened` 基線 `5,088 LOC` 精簡 **`-56.1%`**），維持同進程單次委派 `_delegate_to_microkernel`（`yscb.py:1974-2034`）。
   - `core_v2/source/dev/`（非測試生產碼共 **`7,898 LOC`**）：全量 AST 掃描確認非 `tests/` 業務層 100% 僅靜態匯入 `core.surface.sdk`、`core.surface.sdk.advanced` 與標準庫，零裸檔案 I/O、零模組名硬編碼特權。
   - 自託管測試套件：`core_v2/source/core/tests/`（**`38,547 LOC`**，探索共 **118 支**：`4 Contract + 59 Logical + 55 E2E`）與 `core_v2/source/dev/tests/`（**`2,163 LOC`**，探索共 **53 支**：`4 Contract + 44 Logical + 3 E2E + 1 Performance + 1 Stress`），無 `except: pass` 敷衍吞錯。
2. **沙盒實機門禁與匯入剖析數據（Linux Python `3.11.2`，隔離修補 `yscb.py:836` 單行語法後實測）**：

| 實測檢驗項目 | 執行指令 / 探針 | 實測結果與耗時 | 關鍵實證結論 |
| :--- | :--- | :--- | :--- |
| **倉庫元稽核與 19 份活規格** | `python3 -B -W error::ResourceWarning core_v2/verify_repo_meta.py` | `` `[PASS]` ``（`0.73s`） | 19/19 份活規格防孤兒集合一致，18 份 Core 活規格 AST/Runtime 雙向 1:1 對齊 |
| **`dev` 自身零豁免合規自檢** | `python3 -W error::ResourceWarning yscb.py dev check dev` | `` `[PASS]` ``（`1.50s`，27 檔 `0 FAIL / 0 WARN`） | `dev 2.0` 生產碼與契約編譯 100% 通過 34 條靜態與契約規則且 `0 ResourceWarning` |
| **`core` 無豁免反證探針** | 乾淨沙盒執行 `yscb.py dev check core --static-only` | `` `[FAIL]` ``（`6.19s`，117 檔報出 `758` 項底層原語違規） | 反向實證 `dev/checker.py` 內部**零硬編碼 `core` 特例**，所有豁免皆須由 `config://dev` 宣告 |
| **`dev` 日常軌道自託管測試** | `python3 -W error::ResourceWarning yscb.py dev test dev` | `` `[PASS]` ``（`53.56s`，`48/48` 通過，`0 skipped`） | 三層沙盒隔離、直跑 worker `SandboxSecurityError` 攔截與 `0 ResourceWarning` 全部成立 |
| **CLI 冷匯入鏈分解計時** | 獨立子進程分層匯入 `core.surface.cli` 計時（2 輪） | 總牆鐘 `266.3 ~ 271.6 ms`（載入 **283 個模組**） | `core.foundation` `+49.1 ms`、`core.surface.cli` `+133.1 ms`（拉入 `execution.runtime` `+38.7 ms`、`packaging.installer` `+19.7 ms`） |

### 2.2 高優先阻斷硬傷與前置防洩密地雷 (`High-Severity Findings`)

1. **`[H-01]` `core_v2/yscb.py:836` 混入 Python 3.12 專屬 f-string 反斜線語法（違反 Python 3.11+ 基線承諾）**：
   - **精確座標**：`core_v2/yscb.py:836`（`_join_provider_subpath`）。
   - **實證現象**：`return f"{raw_clean.rstrip('/\\')}/{'/'.join(safe_parts)}"` 使用了 PEP 701（Python 3.12+）才允許的 f-string 表達式內含反斜線語法；在 Python `3.11.x` 環境下直接拋出 `SyntaxError: f-string expression part cannot include a backslash`，導致 `core_v2/yscb.py` 與 `verify_repo_meta.py`（第 48 行 `import yscb`）啟動即崩潰。全 `core_v2/` 掃描僅此 1 處。
   - **修復處方**：將 `base = raw_clean.rstrip("/\\")` 抽至 f-string 外部區域變數，並於 `verify_repo_meta.py` 新增針對 Python 3.11 f-string 反斜線限制之靜態詞法守門（避免在 Python 3.12 開發機上漏檢 3.11 相容性）。
2. **`[H-02]` `.config.local/` 與 `.storage.local/` 去 `.` 前綴的雲端機密外洩與安裝器誤掃雙重地雷**：
   - **地雷 A — 母倉 Git 與 Google Drive `cloud` 空間同步外洩**：
     - 實證核查母倉 `ys_codebase/config/core/contribute.json`（`workspace.exclude` L18, L22, L27, L31；`gitignore.include` L48, L52, L57, L61；以及被 `gdrive-support` 綁定為 1:1 鏡像同步的 `cloud` 空間 L104–125）、根目錄 `.gitignore`（L10–11, L109, L113, L119, L123）及 1.x `gdrive-support`（`contributes/core.json:684-685`、`gdrive_support/config.py:380-385`），**全部僅寫死帶點號之 `.config.local` 與 `.storage.local`**。
     - 一旦於本計畫將實體目錄更名為 `config.local/` 與 `storage.local/` 而未先行更新上述排除規則，本地機密設定檔與 SQLite `storage.local/` 資料庫不僅有誤入 Git 風險，更會在執行 `yscb.py gdrive push/sync` 時經由 `cloud` 空間（`"presets": ["workspace", "!gitignore"]` + `"include": ["*"]`）直接上傳至 Google Drive。
   - **地雷 B — `core_v2` 內部真實波及面（56 / 41 檔）與非點號目錄掃描陷阱**：
     - 全量掃描 `core_v2/` 命中 `.config.local` 共 **56 檔**（高於 `P00` 初估之 30 檔）、命中 `.storage.local` 共 **41 檔**（高於初估之 22 檔）。
     - 關鍵非 `.` 前綴假設點：`packaging/installer/engine.py:130, 246, 1098` 在掃描目錄時依賴 `ent.name.startswith(".") or ent.name in INS_RESERVED_NON_MODULE_IDS` 過濾控制目錄——移除 `.` 前綴後，**必須將 `"config.local"` 與 `"storage.local"` 顯式加入 `INS_RESERVED_NON_MODULE_IDS`**（同步核對 `installer/deployer.py:66,70,72`、`installer/engine.py:89,471,744,794,799,1009`、`filesystem/vfs/mount.py:248,269`、`filesystem/vfs/scoped.py:255,257`、`filesystem/space/rules.py:938-977` 顯式保護子樹集合、`filesystem/space/gitignore.py:160-173` `reserved_dirs`、`core_v2/yscb.py:459`，以及活規格 `vfs.md:44,47`、`config.md:54,259,265,277`、`composition_and_bootstrap.md:33,230,236`），並嚴守語意協議名稱 `config.local://` 與 `storage.local://` 100% 不變。
3. **`[H-03]` `[Launcher Update]` 假陽性警告根因與 `yscb self-update` 誤降級回 1.x 風險**：
   - **精確座標**：`core_v2/source/core/core/surface/cli/entrypoint.py:85-86, 746-754`、`core_v2/source/core/core/packaging/installer/update_checker.py:326-346, 379-385`、`core_v2/yscb.py:42, 1803`。
   - **實證根因**：`entrypoint.py:753` 呼叫更新檢查時寫死 `self_update_url=CLI_DEFAULT_SELF_UPDATE_URL`（指向 `https://raw.githubusercontent.com/ysnaive/ys-codebase/releases/yscb.py`，即遠端 **1.x** 啟動器），完全忽略 `host_cfg.default_provider`！當工作區以 `--provider=<local_release>` 初始化後，`update_checker.py:346` 將本地 2.0 `yscb.py` 與遠端 GitHub 1.x `yscb.py` 做 LF 正規化後 SHA-256 `!=` 比對（無版號方向比較），判定 `yscb_host_drift=True` 並寫入 `.cache/core/update_check.json` 快取 **12 小時**，導致後續每道指令都在 `stderr` 印出 `Newer yscb.py detected`。更嚴重的是，`core_v2/yscb.py:1803` 的 `self-update` 預設同樣硬編碼 `DEFAULT_SELF_UPDATE_URL`，若使用者依提示執行 `yscb self-update`，**會將本地 2.0 啟動器直接覆寫降級為 1.x**！
   - **修復處方**：統一在 `entrypoint.py` 與 `core_v2/yscb.py` 優先由 `host_cfg.default_provider` 推導伴隨啟動器來源（`<default_provider>/yscb.py` 與 `yscb.py.sha256`，支援本地目錄／`file://` 與遠端 HTTPS Provider），僅於未指定時回退預設官方 URL；若僅檢出雜湊差異而無明確較新版號時，將提示語精確化或於同源位元一致時零誤報。

### 2.3 本計畫（`2026_12_19_1612`）全 6 項必做與待拍板議題根因診斷及收斂建議表

| 議題編號與項目 | 實證根因座標 (`file:line`) | 成本／效益評估與 `P00` 拍板建議 |
| :--- | :--- | :--- |
| **1. `config.local/` 與 `storage.local/` 去 `.` 前綴（已確認）** | `core_v2/` 56 / 41 檔 + `engine.py:130,246,1098` `INS_RESERVED_NON_MODULE_IDS` + 母倉 `contribute.json` / `.gitignore` | **必做（採零舊路徑相容乾淨切換）**：2.0 尚未對外發版無歷史遷移包袱；**強制前置同批**於母倉 `contribute.json` 與 `.gitignore` 同時保留 `.config.local`（供 1.x）並新增 `config.local` / `storage.local`（防雲端洩密）。 |
| **2. `[Launcher Update]` 假陽性（已確認，併入 `H-01`）** | `entrypoint.py:85-86, 753`、`update_checker.py:346`、`yscb.py:42, 836, 1803` | **必做（High 優先）**：改由 `default_provider` 推導 `self_update_url` 消除跨代誤比與誤降級，並順手修復 `yscb.py:836` Python 3.11 `SyntaxError`。 |
| **3. CLI `-h / --help` 對標 1.x 打磨格式（已確認）** | `surface/cli/parser.py:336`（`summary=task_entry.summary if is_leaf else f"Command group '{seg}'"`） | **必做**：根因為 `tasks.index.json` 僅序列化葉節點任務摘要，中間 `TaskGroup` 節點缺乏描述而退回硬編碼泛用字串；於索引建置期導出 `TaskGroup` Docstring 首行／顯式摘要並對齊 1.x `HelpRenderer` 對齊排版，100% 維持零匯入快路徑。 |
| **4. Launcher `1.15~1.33s` 啟動耗時最佳化（待拍板）** | `yscb.py:2016-2034`（已確認為同進程委派，**非雙層子進程**）；瓶頸在 `surface/cli/entrypoint.py:22-83` 頂層匯入鏈載入 **283 個模組** | **強烈建議納入本計畫（低改動高體感回報）**：`entrypoint.py` 頂層直接拉入 `packaging.installer`、`execution.runtime`、`metadata.config` 等重型樹，在 Windows NTFS + 防毒 `stat` 放大下構成 `1.2s` 主因；將 `ProviderClient`/`UpdateChecker` 移入 `_maybe_emit_update_notice` 延遲匯入，並對 `--help` 與熱 RPC 快路徑做匯入切面瘦身，無需改動任何業務契約。 |
| **5. Core 內建指令人類輸出美化（待拍板）** | `surface/bootstrap/system_module.py` 內 `install` / `list` / `file-lock status` / `daemon status` 輸出型別 | **建議納入輕量版**：為高頻系統輸出 DTO 實作既有 `HumanRenderable` 簡潔表格／狀態列摘要，`--json` 封套維持 100% 零變動。 |
| **6. 零星收邊三項（待拍板）** | ① `surface/bootstrap/factory.py:2299-2312, 2408-2412` 直寫 `.modules/<mod>/.yscb_schemas_probed`；② `dev/dev/releaser.py:493` 手寫 `ord(ch) < 32 or ord(ch) == 127`（L25 已匯入 `has_control_chars`）；③ `dev/manifest.json:5` 缺敘述 | **強烈建議全部納入**：特別是 `.yscb_schemas_probed` 以非原子 `Path.write_text` 寫入唯讀部署區 `.modules/<mod>/` 違背不可變套件目錄原則，遷至 `.cache/core/` 單一原子索引或版本標記檔僅數十行改動即可徹底淨化。 |

### 2.4 Wave 2 / Wave 3 下游遷移接縫與工具鏈規則評估 (`Medium / Low Findings`)

1. **`[M-01]` Wave 2 前置窄門：`AccessPolicy._GRANTABLE_VFS_SCHEMES` 白名單無法涵蓋三大 Tier 0 模組寫入需求**：
   - **實證座標**：`core_v2/source/core/core/execution/runtime/services.py:92-94` 將可授權寫入協議硬鎖為 `{"module.source", "module.build", "config"}`；`core/configurable/config.project.json.tmpl:16-26` 預設僅授權 `dev`。
   - **下游實際需求缺口**：
     - `vscode-support`：需寫入 `project://.vscode/settings.json` 並唯讀穿隧 `project://.vscode/schemas/**`（`1.x contributes/core.json:84`）。
     - `agents-workflow`：需寫入自訂貢獻協議 `workflow.{plans,archived,roadmap}://`（含唯讀穿隧 `changelog.md`、`archived/**`、`TODO.md`）以及專案根物化目標 `project://{AGENTS.md,.agents/**}`。
     - `gdrive-support`：需雙向同步寫入 `cloud` 空間（涵蓋 `project://` 受管子樹）。
   - **架構建議（不在 `2026_12_19_1612` 擴張，列為 Wave 2 開工前獨立前置微計畫）**：為 `AccessPolicy` 設計「允許授權模組自訂貢獻協議（如 `workflow.*://`）或受控 `project://<prefix>` 子路徑前綴」之最小特權模型，切勿在 Wave 2 遷移時被迫無條件開放整棵 `project://`。
2. **`[M-02]` `dev check` 兩條靜態規則誤殺風險與 `dev/testing` 宿主橋接契約明文化**：
   - **靜態規則精準度（`core_v2/source/dev/dev/ast_rules.py:21-26, 568-572, 603-604`）**：`FORBIDDEN_DYNAMIC_REFLECTION` 目前無差別封殺所有 `getattr`、`hasattr`、`setattr`、`delattr`、`vars`、`dir` 與 `__dict__`；`FORBIDDEN_IMPLICIT_CWD` 則對任意接收者物件的 `.cwd()` 與 `.abspath()` 方法呼叫一律報 `FAIL`。後續遷移 `ast`、`knowledge-db`、`gdrive-support` 時極易迫使業務模組堆積 `rule_overrides`。建議於 Wave 2 前將高危動態執行（`eval`/`exec`/`__import__`）維持 `FAIL`，一般屬性反射（`getattr`/`hasattr`）降級或細分，並將 `.cwd()`/`.abspath()` 限縮於 `os`/`pathlib` 接收者。
   - **測試橋接層明文化（`dev/testing/fixtures.py:279-280`、`worker.py:47-193`、`dev/tests/test_runner.py:229`、`dev/sdk.py:107-123`）**：`fixtures.py:280` 透過 `importlib.import_module("core.surface.bootstrap")` 延遲建置測試客戶端，且 `worker.py` 將 `_SandboxSdkMetaFinder` 掛於 `sys.meta_path` 尾部（若在母倉根目錄直接以非隔離 `cwd` 呼叫，根目錄單檔 `yscb.py` 會遮蔽 `yscb.dev.sdk`）；建議於 `dev.md` 正面界定 `dev/testing/` 為「隔離測試宿主橋接層」，並將 `test_runner.py:229` `clean_room.launcher_script is None` 之靜默 `skipTest` 改為顯式斷言，同時於 `config://dev` 文件提醒覆寫 `rule_overrides` 時保留 `dev/testing/*.py` 項目。
3. **`[M-03]` `COALESCE` 移除後對 Wave 3（`ast` / `knowledge-db`）併發語意完整性確認**：
   - 經核對 `execution/event/engine.py`、`execution/daemon/service.py` 與 `execution/runtime/contracts.py`（現為 `PARALLEL / SERIALIZE / PREEMPT`）：連續改檔觸發之 `space → ast → kdb` 背景增量索引透過 `@on_event(background_only=True)` + `EventOrdering.UNORDERED` 原地折疊即可天然合併為單趟背景更新；多路併發前景 `--sync` 在 `SERIALIZE` 排隊下，只要任務內部核對 `storage` 世代水位執行「無變更 $O(1)$ 短路返回」，第 2 位等候者即可毫秒級返回，**完全無需復活 `COALESCE` / `StepFlight`**（唯建議於 Wave 3 開發指引註明勿再填寫僅為相容保留簽名之 `@task(..., equivalence_fn=...)`）。

### 2.5 全域治理文檔 SSOT 漂移清冊（12 處）與未來 Roadmap 六大藍圖體檢

1. **治理文檔、待辦帳本與計畫狀態滯後清冊（共 12 處）**：

| 檔案路徑 | 行號座標 | 現況滯後／漂移描述 | 應對齊之實碼真相與處置動作 |
| :--- | :---: | :--- | :--- |
| `core_v2/ROADMAP.md` | L6, L30, L71 | 更新日停在 `2026-12-13`；仍寫「15 協議語意 URI 路由表」 | `sub_06` 已將 `module.release://` 移交 `dev` 貢獻，Core 內建實為 **14 協議** |
| `core_v2/ROADMAP.md` | L101, L108, L113, L131, L138 | 仍標 `dev/dev.md` 為 `Prototype Draft`、`Wave 1.3 待推進`、`TODO-35/36 待閉環` | `dev.md` 已升格 `Active Living Spec`，Wave 1 全閉環且 `TODO-35/36` 均已結案 |
| `core_v2/handoff.md` | L3–4, L17, L24, L26, L47 | 仍寫「15 協議」、`dev.md` 為 `Draft`、`TODO-35` 待承接、Pick Next 首選 `dev 2.0` | 刷新為 Wave 1（Core + Dev 2.0）全閉環基線，Pick Next 指向本打磨計畫與 Wave 2 |
| `plans/roadmap/TODO.md` | L48–51 | `[TODO-28]`（`ZipInfo.create_system = 3`）仍列 Active | `core_v2/source/dev/dev/builder.py:148` 已實作並有測試鎖定；註明 2.0 已解決或核銷 |
| `plans/roadmap/TODO.md` | L58–61 | `[TODO-33]` 仍寫 `SERIALIZE/COALESCE/QUIESCE 佇列等候明細` | `sub_03` 已物理移除 `COALESCE`，應刪去該詞避免誤導後續診斷面板設計 |
| `plans/roadmap/TODO.md` | L63–66 | `[TODO-35]` 仍列 Active（「待 Wave 1.3 `dev 2.0` build 雙端閉環」） | 已於 `sub_01` / `sub_02` 徹底閉環（`CHANGELOG.md` L35），應直接核銷移除 |
| `plans/roadmap/declarative_dev_changeset_and_auto_bump.md` | L5, L52–57 | 狀態仍為 `Ready`（Tier 1 - #3），含舊 `0o444` 鎖與同批改造描述 | 主體已於 `sub_06` 完整落地；應結案歸檔，僅將未做之 `git_tree_sha` 併入 `#7`、`constraints.txt` 歸 `TODO-01` |
| `plans/2026_12_11_1048_.../changelog.md` | L6 | 標頭狀態仍為 `In Progress` 且目錄尚未移入 `plans/archived/` | 根 `CHANGELOG.md` L72 已標 `Completed`，應更新狀態並歸檔 |
| `plans/2026_12_13_1140_.../changelog.md` | L6, L19–20 | 標頭狀態仍為 `In Progress`、缺 `sub_06` 結案列且尚未歸檔 | 補齊 `sub_06` 結案列、更新標頭為 `Completed` 並歸檔（順帶同步 `sub_05` `117 -> 118` 測試數備註） |
| `core_v2/source/core/tests/` | `_harness.py:1590`, `_runtime_daemon_suite.py:2948,2950,3143` | 殘留 4 處 `COALESCE` 純註解／斷言訊息文字（零功能引用） | 順手正名為 `SERIALIZE` 語意，消除文字殘留 |

2. **其餘 5 份未來 `plans/roadmap/*.md` 演進藍圖對齊評估**：
   - **高度契合、無走歪風險（3 份）**：
     - `declarative_track_schema_and_domain_packs.md`（Tier 3 - #6）：明確拒絕 JSON DSL 圖靈化，改採 Python `TrackSpec` `@dataclass` + 按需階段提示詞（零閒置 Token 開銷），完全契合 `Core 2.0` 強型別哲學（僅需於落地時將文中舊 `code.symbol://` 改走 `yscb.<mod>.sdk` 公開契約）。
     - `gdrive_git_bundle_and_patch_workflow.md`（`Deferred`）：克制保持與同步主幹解耦，三階段安全套用直擊痛點（注意 L31 依賴 `storage.local/` 受 `.gitignore` 保護之前提須由 `[H-02]` 先行兌現）。
     - `i18n_workflow_and_downstream_governance.md`（Tier 4 - #8）：採「ACI 固定代號 + Human 輕量映射」並維持 `Backlog` 凍結（L79 提及已退役 `server` 模組之舊註記於日後啟動時清理即可）。
   - **需局部糾偏以防走歪（2 份）**：
     - **`git_support_module_and_guardrails.md`（Tier 4 - #7 — 契約衝突預警）**：L6, L31, L46 規劃於 `core` 新增 `pre_cli_dispatch` 結構化 Veto dict + `ExecutionContext.metadata` 阻塞派發，**直接違反 `Core 2.0`「`runtime` 單點派發、零可變字典上下文、事件單向脫鉤」核心不變量**。防誤改已由 `dev/readonly` 空間覆蓋，未來 `git-support` 僅應作為訂閱 `DEV_MODULE_RELEASED_EVENT` 的純下游選配模組，嚴禁為此反改微內核新增前置 Veto 鉤子。
     - **`ast_compile_pipeline_and_kdb_doc_governance.md`（Tier 3 - #5 — 範疇膨脹預警）**：單份藍圖同時捆綁「無損 CST 模板編譯管線、文檔治理移交、`kdb means` 詞彙字典、LSP + GUI Kit」四件正交大事（且仍寫依賴已內化退役的 `server` + `file-space`）。建議拆出高投報比的輕量功能（`kdb means`、`skill_prefix`），並避免將短生命週期模板編譯強綁於重型 Tier 1 `ast` `.venv`。

---

## 3. 結論 (Conclusion)

- **核心結論**：
  1. **Wave 1 主幹架構極為穩健**：`Honest-but-Buggy` 四刀瘦身（`-11,279 LOC`）與 `Dev 2.0` 自舉工具鏈完全遵循「控制反轉、萬物皆 `Task`、零特權下游模組」初衷，無架構性走歪。
  2. **存在 3 項必須於本打磨計畫一併攔截的高優先實質問題**：`core_v2/yscb.py:836` Python 3.11 `SyntaxError`（`H-01`）、`config.local`/`storage.local` 去 `.` 前綴前的母倉 `contribute.json`/`.gitignore` 防雲端洩密與 `INS_RESERVED_NON_MODULE_IDS` 防誤掃守門（`H-02`）、以及 `entrypoint.py:753` / `yscb.py:1803` 硬編碼 1.x GitHub URL 導致的 `[Launcher Update]` 假陽性與 `self-update` 誤降級陷阱（`H-03`）。
  3. **`2026_12_19_1612` 三項待拍板延伸議題均具明確高投報比根因解法**：`entrypoint.py` 頂層 283 模組延遲匯入切分（解 `1.2s` 啟動耗時）、高頻系統指令 `HumanRenderable` 摘要、以及 `.yscb_schemas_probed` 遷出 `.modules/<mod>/` + `releaser.py:493` / `dev/manifest.json` 收邊，建議全數納入本計畫一次收官。
- **後續建議（雙軌切分落地路線）**：
  1. **第一軌 — 直接收編入本打磨計畫 `2026_12_19_1612`（出口 ① 升級實作）**：
     - 確認納入：**必做 3 項 + `H-01`（Python 3.11 修復與 `verify_repo_meta.py` 守門）+ `H-02`（母倉同步雙列防護與 `INS_RESERVED_NON_MODULE_IDS`）+ 延伸 3 項（`entrypoint.py` 延遲匯入加速、內建指令人類摘要、`.yscb_schemas_probed` 遷入 `.cache/core/` 等零星收邊）**，並順手刷新 `core_v2/{ROADMAP,handoff}.md` 與 `TODO.md`（核銷 `TODO-35`、正名 `TODO-33`）之 SSOT 滯後。
  2. **第二軌 — 列為 Wave 2 開工前獨立前置準備與路線圖維護（出口 ② 路線圖／治理維護）**：
     - 歸檔已完工之 `2026_12_11_1048`、`2026_12_13_1140` 與已落地之 `declarative_dev_changeset_and_auto_bump.md`；修訂 `#7 git-support` 藍圖移除內核 `pre_cli_dispatch` Veto 假設並拆分 `#5`。
     - 在啟動 Wave 2（`vscode-support` / `agents-workflow` / `gdrive-support`）前，單獨開立小型前置計畫完成 `AccessPolicy` 最小特權擴充（`M-01`）與 `dev check` 反射／CWD 規則精準化及 `dev.md` 測試橋接契約明文化（`M-02`）。

### 3.1 本地實碼複核與拍板修訂紀錄（2026-12-19）

- **實碼複核修正**：
  1. `[H-02]` 邊界與影響面：`core_v2/` 追蹤源碼／測試／活規格實測命中為 **38 檔**（`.config.local`）與 **28 檔**（`.storage.local`）；母倉防雲端外洩僅須更新專案組態 `ys_codebase/config/core/contribute.json` 與根 `.gitignore`（嚴守不異動 1.x `ys_codebase/source/gdrive-support/**`）。
  2. 啟動加速（Item 4）：除 `entrypoint.py:22-83` 頂層匯入鏈外，`core_v2/yscb.py:9-36` 亦於頂層無條件匯入 `ast`、`urllib.request`、`http.client`、`zipfile`、`zlib`、`shutil`、`subprocess`，本計畫採雙端延遲匯入以最大化 Windows 熱路徑加速。
  3. `[M-02]` `dev check` 規則取捨：將 `.cwd()`/`.abspath()` 限縮至 `os`/`pathlib` 接收者屬明確誤殺（留待 Wave 2 前置處理）；`getattr`/`hasattr` 屬 `DR-05` 零反射憲法，維持 `FAIL` 不全域放寬。
- **開發者出口拍板（出口 ① + 治理收尾授權）**：全數採納第一軌（必做 3 項 + `H-01`/`H-02`/`H-03` + 延伸 3 項 + `core_v2/{ROADMAP,handoff}.md` 刷新）、`config.local`/`storage.local` 零舊路徑相容乾淨切換，並授權先行執行 `1048`/`1140` 歸檔、`TODO-35`/`TODO-33` 清理及 `#7`/`#5` 路線圖修訂。
