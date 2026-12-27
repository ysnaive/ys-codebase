---
doc_type: "coding.guide"
status: "active"
source_paths:
  - "yscb.py"
  - "yscb/source/core/configurable/config.project.json.tmpl"
  - "yscb/source/core/core/surface/cli/entrypoint.py"
  - "yscb/source/core/core/execution/daemon/spawn_probe.py"
  - "yscb/source/core/core/packaging/installer/engine.py"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./reference.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-27"
---

# `core` 操作與排錯指南 (`guide`)

本手冊面向工作區操作者與維護人員，涵蓋工作區初始化、日常維運、AI Agent／CI 安全白名單配置、升級回滾與常見故障排除。完整旗標與組態鍵查表見 [reference.md](./reference.md)；外部行為判準見 [spec.md](./spec.md)。

---

## 1. 工作區初始化、修復與啟動器更新

### 1.1 全新工作區初始化
```bash
# 使用預設或指定套件來源初始化工作區（建立 yscb.config.json 並物化 .modules/core）
python yscb.py init --provider=<url_or_local_path> --yscb-root=./yscb

# 檢查整體健康度（工作區、Daemon、模組漂移、快照與 .venv）
python yscb.py status
```

### 1.2 修復受損組態或更新 `yscb.py`
```bash
# 人類終端修復 yscb.config.json 與 .modules/core（可加 --offline 僅讀本機鏡像）
python yscb.py init --fix

# 透過獨立自更新通道更新 yscb.py（自動校驗 SHA-256 與 Python AST）
python yscb.py self-update
```
> [!NOTE]
> 在非互動終端（AI Agent／CI／管線）執行 `init --fix` 或 `self-update` 時，必須在獲授權後附加 `--allow-bootstrap-mutation`，否則啟動器會以 `security_gated`（退出碼 `4`）阻斷。

---

## 2. 日常工作區維運操作流

### 2.1 常駐 Daemon 生命週期管理
- **檢視狀態（不延長休眠計時）**：`python yscb.py daemon status`
- **背景啟動或指定休眠秒數**：`python yscb.py daemon start -d -t 600`（需綁定前景除錯時改 `--console`）
- **熱重載已安裝模組與組態**：`python yscb.py daemon reload`
- **排空在途任務並安全停機**：`python yscb.py daemon stop`
- **單次隔離冷執行**（略過 Daemon）：於任意指令附加 `--cold`（或設定 `YSCB_NO_DAEMON=1`）。

### 2.2 2×2 組態與機密分離
- **團隊共用設定**（寫入 `config/<mod>/config.project.json`，納入 Git）：
  ```bash
  python yscb.py config set core project_root "./"
  ```
- **本機覆寫與機密憑證**（寫入 `config.local/<mod>/config.local.json`，自動排除版控）：
  ```bash
  python yscb.py config set <mod> <key> <value> --local
  ```
- **檢視有效合併值與公開 Schema**：`python yscb.py config inspect <mod>`、`python yscb.py schema inspect <mod>`。

### 2.3 邏輯空間、`.gitignore` 與 `/readonly` 同步
- **同步受管 `.gitignore` 區塊**（Zero-Touch 冪等）：`python yscb.py gitignore status` 預覽後執行 `python yscb.py gitignore sync`。
- **同步 OS 唯讀屬性鎖**：`python yscb.py file-lock status` 檢視，必要時執行 `python yscb.py file-lock sync`。
- **空間掃描與增量游標診斷**：`python yscb.py fs spaces`、`python yscb.py fs scan`、`python yscb.py fs status`。
- **Tier 1 `.venv` 健檢與回收**：`python yscb.py env check --deep` 深檢、`python yscb.py env repair <mod>` 修復損毀環境、`python yscb.py env gc` 回收過期環境（保留最新 1 份供離線回滾；加 `--all` 立即全清非活躍環境）。

---

## 3. AI Agent / CI 安全整合與受控白名單

### 3.1 兩段式 `--approve=<token>` 標準操作（`GATED` 指令）
1. 在 `AGENT` / `NON_TTY` 模式下直接執行 `GATED` 指令時，CLI 不會執行副作用，而是於錯誤訊息提供單次 8 碼權杖（有效 300 秒，綁定指令與完整參數）。
2. 經人類確認授權後，以**完全相同之參數**附加 `--approve=<token>` 重送一次即可執行；權杖一經消費或參數不符即刻焚毀。

### 3.2 設定受控 `GATED` 正則白名單
針對安全且高頻的受控子模式，可透過以下兩處配置白名單（**永不作用於 `CRITICAL` 指令**）：
- **工作區組態**：於 `yscb.config.json` 或 `config/core/config.project.json` 設定 `security.gated_allow_patterns`（對正規化後命令字串執行 `re.fullmatch`）。
- **內建與模組貢獻規則**：`core` 內建 `core.restore_default`（`^restore(?: --offline)?$`）讓對齊團隊 `yscb.config.json` 之常規還原免審批直通（`--ignore-sha256`、`--provider`、`--force` 仍維持 `GATED`）；如需停用特定規則，可在 `config/core/contribute.json` 設 `"enabled": false` 或將 `security.allow_contributed_gated_rules` 設為 `false`。
- **懶驗證與自動還原開關**：`yscb.py` 預設於指令前採 3-stat 印記快路徑與 6 小時週期核驗（`env_verify_interval_sec: 21600`），遇模組或 `.venv` 漂移自動委派 `restore`；若需關閉自動還原改採純提示，設 `auto_restore_on_drift: false`。
- **CI 管線**：僅在受控 CI 環境顯式配置 `security.ci_approve_gated: true`（或設 `YSCB_CI_APPROVE_GATED=1`）。

---

## 4. 模組升級、離線回滾與緊急解鎖 SOP

1. **交易式安裝／升級**：
   ```bash
   python yscb.py install <mod>@<version_or_constraint>
   python yscb.py update [mod...]
   ```
   交易前自動建立 `SnapshotVault` 快照；升級遷移失敗會自動全量回滾組態、鏡像、模組與該模組 `storage.local/`。
2. **離線快照回滾（限人類互動終端）**：
   ```bash
   python yscb.py status          # 查閱可用 snapshot_id
   python yscb.py rollback [snapshot_id]
   ```
   回滾直接復用 `.mirror/` 與尚未被 GC 清除之舊 `.venv`，無須連網。
3. **緊急解除受管檔案唯讀鎖**：
   - 正常維護優先走對應模組工具（如模組 `manifest.json` 改版走 `dev change add` + `dev release`）。
   - 確需緊急手動修改受鎖檔案時，執行 `[GATED]` 指令 `python yscb.py file-lock unlock <path_or_uri>`，修畢後立即執行 `python yscb.py file-lock sync` 恢復保護。

---

## 5. 常見故障排錯對照表

| 症狀／錯誤碼 | 常見根因 | 處置步驟 |
| :--- | :--- | :--- |
| `URI_UNDEFINED`（存取 `project://` 失敗） | 未設定 `core` 的 `project_root` 組態 | 執行 `python yscb.py config set core project_root "./"` 後重試。 |
| `SECURITY_GATED` 且提示組態損毀或 `HUMAN_TTY` 被降級 | 任一層安全組態 JSON 語法錯、安全布林為字串、正則無效或為符號連結（Fail-Closed） | 逐一檢查 `yscb.config*.json` 與 `config{,.local}/core/config.*.json`，修復非法值並確認非符號連結。 |
| 每次指令皆走冷啟動，Daemon 不自動拉起 | 沙盒在命令結束後靜默殺掉背景進程，觸發 `.cache/daemon/spawn_probe.json` 熔斷（累計 ≥ 2 次） | 確認容器是否允許背景常駐；測試或強制啟用可暫設 `YSCB_FORCE_DAEMON=1`，乾淨執行一次 `daemon start` / `daemon stop` 會將計數歸零。 |
| `TRANSPORT_LOST`（熱派發中途失敗） | Daemon 於收單（`CALL_ACCEPTED`）後中斷，客戶端為防重複副作用拒收自動重試 | 先透過 `status` 或查詢指令確認目標狀態是否已生效，再決定是否安全重送。 |
| `ENV_BUILD_FAILED`（建立 Tier 1 `.venv` 失敗） | 套件無對應平台預編譯 Wheel（強制 `--only-binary=:all:`）或離線缺少 Wheel 快取 | 確認目標平台有對應版本 Wheel，或先於聯網環境整備快取後再執行 `env repair`。 |
| `READONLY_VIOLATION` 或磁碟寫入權限拒絕 | 目標受 `/readonly` 空間保護（例如 `module.source://*/manifest.json` 或已發布歸檔） | 改用對應授權工具操作；若屬緊急維護走 `file-lock unlock` 並於事後 `file-lock sync`。 |
| 容器掛載（`virtiofs`）高並發測試異常或緩慢 | Windows 宿主掛載磁碟之跨系統 stat／WAL 競態 | 執行測試或重載操作時加上並發節流（如 `-j 2`），避免高並發掃描飽和。 |
