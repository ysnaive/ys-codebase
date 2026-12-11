# 專題調研與分析報告：Core 2.0 下游模組對接 DX 與 1.x 無痛遷移解鎖規格 (R03_downstream_dx_evaluation_and_unlock_handoff.md)

> 調研主題：Core 2.0 下游三代表模組（`vscode-support`、`ast`、`knowledge-db`）對接開發體驗與封版前上游解鎖處方  
> 建立日期：2026-12-01  
> 所屬主計畫：2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella  
> 調研狀態：Concluded  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心問題**：於 Core 2.0 封版前，針對輕量投影型 `vscode-support`（Tier 0）、快取熱更新型 `ast`（Tier 1）與跨模組重型 `knowledge-db`（Tier 1 + ONNX）共 40 項 1.x 核心功能進行逐檔擬真移植推演。評估顯示宣告式 SDK 可消除約 2,700+ 行樣板膠水碼，但微內核強隔離沙盒存在若干過度收緊的邊界，需在封版前以正交窄門解鎖。
- **調研目標與範疇**：
  1. 盤點三類下游模組遷移時的真實阻塞點（`B1`～`B8`）與摩擦點（`M1`～`M4`），核對 18 份 Active Living Specs 與 `Gate 0` 單向 DAG 約束。
  2. 篩選出嚴守「單點派發經 `RuntimeDispatcher`（`runtime.md` §1.1）」、「`sdk` 53 + `sdk.advanced` 38 雙層門面不變量」與「`resolve_caller_uri` 封鎖 `module://` 安全邊界」的上游最小正交解鎖清單，交由 `sub_06` 實作驗收。

---

## 2. 核心分析與評估 (Core Analysis & Evaluation)

### 2.1 下游阻塞與摩擦項對齊活規格之收斂決策表

| 編號 | 下游模組痛點 | 活規格與安全不變量核對 | 定案上游解鎖處方（納入 `sub_06`） |
| :--- | :--- | :--- | :--- |
| **DX-01 (`B1`)** | `spaces.readonly` 保護路徑（如 `.vscode/schemas/`）未提供空間擁有者穿隧寫刪介面，且組裝根漏接 `AccessPolicy`。 | 一般 `vfs.write_text` 維持預設阻斷防誤改（相容既有 Worker `ReadonlyPolicy` 契約）；顯式 `*_through_readonly` 僅開放 `KernelVfs`、`readonly_tunnel_modules` 及單一擁有該 `/readonly` 空間之宣告模組。 | `ReadonlyPolicy` 擴充 `owner_matcher` / `can_owner_tunnel(path, owner)` 並於 `factory.py` 與 `services.py` 雙端接線；`ScopedVfs` 公開 `write_{bytes,text,json}_through_readonly` 與 `delete_through_readonly`；補接 `AccessPolicy`（含 `dev` 寫入授權與自訂可寫協議 `provider_module`）。 |
| **DX-02 (`B2`)** | `core.config.inspect` 拒絕跨模組讀取公開 Schema，且 `core.contributes.list` 剝除 `points_schema`（遮蔽 `core` 記憶體 `live_specs`）。 | 機密與生效組態值絕不可跨模組外洩；唯讀 JSON Schema 屬公開靜態型別契約。 | 於 `ConfigContributesTaskGroup` 新增 `SecurityTier.SAFE` 之 `core.schema.inspect`（`yscb schema inspect [module]`），回傳磁碟或由 `config_type` 合成之 `config_schema` 與完整 `contributes_schema`（零生效組態值）；`core.config.inspect` 同步支援 `config_type` 合成 Schema 回退。 |
| **DX-03 (`B3`)** | `core.env.list` 未區分現役環境與 7 天 GC 待回收舊環境，亦未回傳 `site-packages` 路徑。 | 維持既有 `{"environments": [...]}` 結構向下相容，以附加欄位提供 IDE 投影所需元資料。 | 擴充 `core.env.list` 每筆環境項目，補齊 `active: bool`、`bound_modules: list[str]` 與無符號連結之 `site_packages_dirs: list[str]`。 |
| **DX-04 (`B4`)** | `SpaceScanner.clean(space_id, consumer_id)` 已支援清除單一消費者游標，但 `SpaceClient` 漏開對應介面阻塞 `ast clean` / `kdb clean`。 | 嚴禁跨模組重置他人游標或誤清空空間檔案快照（強制非空 `consumer` 且驗證 `caller_mod` 前綴所有權）。 | 新增 `SDK_ONLY` 系統任務 `core.space.reset_cursor` 與 `SpaceClient.reset_cursor(space_id, *, consumer=None) -> int`。 |
| **DX-05 (`B7`+`M4`)** | `huggingface_hub` 下載快取含內部相對 symlink 觸發 `storage.local://` 守衛；暖進程缺 `HF_ENDPOINT` 白名單；微批次推論缺前景讓路探針；`rollback`/`restore` 漏發預移除事件、`env.repair` 漏發重載事件。 | 嚴守 `storage.local://` 零 symlink 鐵律與 `runtime.md` 主控端單點派發（跨模組全量交換走跨模組唯讀 `cache://<mod>/`）。 | (1) `ScopedVfs.import_tree_dereferencing_symlinks(src_dir, dst_uri)` 僅解開目標嚴格位於 `src_dir` 內之相對連結並原子寫入正規檔（越界拋 `SECURITY_GATED`）；(2) `TOOLCHAIN_ENV_ALLOWLIST` 納入 `HF_ENDPOINT`（脫敏憑證）與 `HF_HUB_OFFLINE`；(3) `TaskContext.has_foreground_waiters() -> bool` 零 IPC 查詢同容器／調度器前景等待狀態；(4) `rollback`/`restore` 對將移除模組發射 `MODULE_REMOVING_EVENT`、`env.repair` 發射 `WORKSPACE_RELOADED_EVENT`。 |

---

## 3. 結論 (Conclusion)

- **核心結論**：在不破壞 Core 2.0 單向依賴 DAG、53+38 雙層 SDK 符號表及跨模組隔離邊界的前提下，透過上述 5 組正交窄門能力即可 100% 解除 `vscode-support`、`ast` 與 `knowledge-db` 的上游對接阻塞。
- **後續行動建議**：建立子計畫 `sub_06_downstream_dx_unlock_and_spec_parity`，與修復本地 `R02` 審計清單之 `sub_05_r02_audit_remediation_and_test_hardening` 同步落地、同步更新對應 Living Specs，並執行無記憶盲審子代理交叉審查直至 `P0 = 0, P1 = 0`。
