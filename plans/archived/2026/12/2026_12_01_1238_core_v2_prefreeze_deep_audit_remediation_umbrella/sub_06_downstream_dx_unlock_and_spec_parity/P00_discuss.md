# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：下游對接 DX 正交窄門解鎖與 18 份活規格對齊 (sub_06)  
> 建立日期：2026-12-01  
> 所屬主計畫：2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：結合 `vscode-support`、`ast`、`knowledge-db` 下游對接 DX 分析報告與本地 `R02` 反饋，於封版前一併解鎖上游卡手與阻塞點，並由盲審子代理依規格書審查業務邏輯與原始碼直至 `P0`、`P1` 清空。
- **核心目標**：在不違反 Core 2.0 單向依賴 DAG、`RuntimeDispatcher` 單點協調公理及 `53 + 38` 雙層 SDK 門面符號數之前提下，落地 5 組輕量正交上游能力，使 Wave 2/3 下游模組具備 100% 無阻塞遷移基礎。
- **既有組件復用與查重 (Reuse Discovery)**：直接復用 `ReadonlyPolicy.authorized_write_tunnel`、`SpaceScanner.clean(space_id, consumer_id)`、`DataclassCodec.export_json_schema`、`ContributesAggregator.list_extension_points` 與 `TOOLCHAIN_ENV_ALLOWLIST`。
- **邊界排除 (Explicitly Excluded)**：不繞過 `RuntimeDispatcher` 建立同 Worker 私下跨模組直呼（嚴守 `runtime.md` §1.1，大型快照交換走跨模組唯讀 `cache://<mod>/`）；不放寬 `resolve_caller_uri` 對 `module://` 之安全阻斷；不變動 `sdk.__all__`（53）與 `sdk.advanced.__all__`（38）符號集合。
- **架構影響範圍**：`foundation/primitives.py`、`filesystem/vfs/`、`filesystem/space/registry.py`、`execution/runtime/`、`surface/bootstrap/` 及對應 Active Living Specs 與測試套件。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] `ReadonlyPolicy` 宣告者專屬穿隧與 `ScopedVfs.*_through_readonly`**：
  - 一般 `ScopedVfs.write_*` / `delete` 維持預設阻斷防誤改；於 `ScopedVfs` 公開 `write_bytes_through_readonly`、`write_text_through_readonly`、`write_json_through_readonly` 與 `delete_through_readonly`，當呼叫端為 `KernelVfs`、列於 `AccessPolicy.readonly_tunnel_modules`、或目標路徑僅受 `<caller>/readonly` 保護（無其他模組 `/readonly` 共管且非控制面保留路徑）時放行穿隧並自動重鎖 OS 唯讀位元；同時於 `factory.py` 與 `services.py` 補接 `AccessPolicy` 授權。
- **[P00:DR-02] 公開唯讀 `core.schema.inspect` 與現役環境 `core.env.list` 元資料**：
  - 新增 `SecurityTier.SAFE` 之 `core.schema.inspect`（`yscb schema inspect [module]`），回傳磁碟或由 `config_type` 合成之 `config_schema` 及完整 `contributes_schema`（含 `core` `live_specs`），完全不讀取或暴露生效組態值；`core.config.inspect` 同步補上 `config_type` 合成 Schema 回退。
  - `core.env.list` 為每筆環境補齊 `active: bool`、`bound_modules: list[str]` 與無符號連結之 `site_packages_dirs: list[str]`。
- **[P00:DR-03] `SpaceClient.reset_cursor`、無連結模型匯入、前景讓路探針與生命週期事件補齊**：
  - 新增 `core.space.reset_cursor` 與 `SpaceClient.reset_cursor(space_id, *, consumer=None) -> int`，強制檢驗 `caller_mod` 游標所有權且僅清除該游標列。
  - 於 `ScopedVfs` 新增 `import_tree_dereferencing_symlinks(src_dir: HostPath, dst_uri: SemanticUri | str) -> int`，僅解開真實目標嚴格位於 `src_dir` 內部之符號連結並以正規檔原子寫入 `dst_uri`（外部逃逸拋 `SECURITY_GATED`）；`TOOLCHAIN_ENV_ALLOWLIST` 納入 `HF_ENDPOINT`（脫敏憑證）與 `HF_HUB_OFFLINE`。
  - 於 `TaskContext` 新增零 IPC `has_foreground_waiters() -> bool`；於 `rollback`/`restore` 預先對將移除模組發射 `MODULE_REMOVING_EVENT`、於 `env.repair` 結尾發射 `WORKSPACE_RELOADED_EVENT`。

---

## 3. 開放議題與確認紀錄

- 無開放阻塞議題；全數對齊既有 Active Living Specs 架構公理並進入實作。
