# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Dev 2.0 宣告式變更集、唯讀版控與發布管線、Core R1-b / `yscb://` 邊界修正與 `dev.md` 升格 Active Living Spec (`sub_06_dev_release_and_active_spec`)  
> 建立日期：2026-12-19  
> 所屬主計畫：`2026_12_13_1140_core_v2_dev_toolchain_umbrella`  
> 狀態：Completed  
> 模型：Gemini Neon (High)  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | Core 2.0 邊界對齊（移除內建 `module.release://`、細化 `yscb://` 非保留子目錄、落地 R1-b） | ① 移除 `mount.py` 內建 `module.release://`（15 → 14 協議）並同步自 `CTB_RESERVED_BUILTIN_URI_SCHEMES` / `services.py` 移除（維持 `module.source`/`module.build`）；② `ctb_check_contributed_target_uri` 與 `is_control_plane_reserved_path` 放行非保留 `yscb://<subdir>`（維持攔截裸 `yscb://`、`.git`、所有控制面保護樹與跨模組隔離區）；③ R1-b：`SpaceRegistry` / `ContributesAggregator` 結合 `AccessPolicy.extra_writable_schemes` 允許獲授權模組於 `<mod>/readonly` 鎖定對應 Scheme（含 `module.source://` 跨模組 manifest）；④ 同步更新 `vfs.md` 與既有 Core 測試。 | P0 | [P00:DR-02] |
| **FR-02** | `dev/contributes/core.json` 宣告 `module.release://` 與 `dev/readonly` | `dev` 透過 `contributes/core.json` 貢獻 `uri_schemes["module.release"] = {"target_uri": "yscb://release", ...}`（支援專案覆寫）及 `spaces["readonly"]`（鎖定 `module.release://` 與 `module.source://*/manifest.json`），由 `dev` 宣告端透過 `write_*_through_readonly()` 穿隧寫入。 | P0 | [P00:DR-02] |
| **FR-03** | 宣告式變更集 (`dev change`) 與唯讀 `manifest.json` 編輯 (`dev manifest`) | ① `dev change {add,list,clear}` 讀寫 `module.source://<mod>/.changes/<ts>_<rand6>.json`（`bump / urgency / summary / created_at`），`dev build` 與 `dev release` 均強制排除 `.changes/`，且不提供手動 `dev bump-*`；② `dev manifest {show,set,dep,pip}` 穿隧編輯 `manifest.json`（12 鍵閉集校驗、自動重鎖、嚴禁修改 `version`）。 | P0 | [P00:DR-01], [P00:DR-02] |
| **FR-04** | 發布預檢 (`dev release-check`)、純淨發布 (`dev release`)、事件發射與 `dev index-patch` | ① `dev release-check` 預設純靜態快檢（`dev check` + 合法 `.changes/` + 折疊版號不可重複且嚴格單調大於全歷史含 `pruned`；選配 `--with-tests` / `--all-scopes`）；② `dev release` 依依賴 DAG 拓撲順序：預檢 → 折疊 `.changes/` → 穿隧寫 `manifest.json["version"]` → 共用 `builder.py` 編譯三契約並打包純淨 `module.release://<mod>/<ver>.zip`（排除 `tests/` 與 `.changes/`、≤ 20 MiB）→ 穿隧寫 `module.release://<mod>/index.json`（對齊 `ins_parse_remote_index`、預設 `keep_all`、支援 `config://dev` `release.retention` 二維滑動視窗）→ 清空已消費 `.changes/` → 選配 `--sync-launcher` 同步 `yscb.py` → 發射 `DEV_MODULE_RELEASED_EVENT`（中途失敗原子回滾 `manifest.json` 與 `.changes/`）；③ `dev index-patch` 穿隧修補 `status / yanked / urgency / summary / dependencies` 並同步 `versions`；④ 對應 DTO、`DEV_*_REF` 與 `DEV_MODULE_RELEASED_EVENT` 全數公開於 `yscb.dev.sdk`。 | P0 | [P00:DR-03], [P00:DR-04], [P00:DR-05] |
| **FR-05** | `dev.md` 升格 Active Living Spec 與實機 `core_v2/yscb.py` Dogfooding 驗證 | 完整更新 `core_v2/sub_module_design/dev/dev.md` 升格為正式 Active Living Spec；於 `core_v2/source/dev/tests/` 新增發布／變更集／manifest／唯讀鎖單元與整合測試，並新增實機 `core_v2/yscb.py` Clean-Room E2E 驗證（用 `dev release` 產出 `core`+`dev` 本地發布倉 → 走真實 `yscb.py init / install / dev check / dev test --list / --profile` 實證 `.cache/logs/{daemon,daily,perf,modules}/` 3+1 JSONL 日誌與效能樹）。 | P0 | [P00:DR-06] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 非 `core` 模組嘗試透過 `uri_schemes` 指向 `yscb://` 裸根目錄、`yscb://.modules`、`yscb://.config.local`、`yscb://.git` 或他模組 `yscb://storage/<other>` | `ctb_check_contributed_target_uri` 與 `is_control_plane_reserved_path` 一律攔截，僅放行非保留子樹（如 `yscb://release`）。 |
| **EC-02** | 未獲 `AccessPolicy.extra_writable_schemes` 授權之第三方模組嘗試在 `<mod>/readonly` 鎖定他模組 `module.source://` | R1-b 嚴格檢查 `extra_writable_schemes`，未授權模組仍拋越權錯誤。 |
| **EC-03** | 業務模組或一般寫入嘗試直接覆寫受 `dev/readonly` 保護的 `manifest.json` 或 `module.release://*/index.json` | VFS 層拋 `READONLY_VIOLATION` 且 OS 層設唯讀屬性；`dev manifest` / `dev release` / `dev index-patch` 經 `write_*_through_readonly()` 成功穿隧並重上唯讀位。 |
| **EC-04** | `.changes/` 為空、含損毀 JSON、非法 `bump`/`urgency` 或空白 `summary` | `dev release-check` / `dev release` Fail-Fast 阻斷並回報精確檔名與原因，絕不改寫 `manifest.json` 或 `index.json`。 |
| **EC-05** | `dev release` 中途（如打包超 20 MiB、契約編譯失敗或寫 `index.json` 異常）失敗 | 原子還原 `manifest.json` 原始內容（含重上唯讀鎖）且保留未消費 `.changes/*.json`，零半成品殘留；`--dry-run` 全程零磁碟寫入與零事件發射。 |
| **EC-06** | `index.json` 版本單調性與二維 `retention` 視窗 | 目標版號若 `<=` 歷史最高版本（含 `pruned` 與 `yanked`）強制阻斷；`retention` 預設兩軸為 `None`（絕不刪檔）；啟用時依 `(max_revisions_per_triplet, max_triplets)` 精確轉 `pruned` 並刪除超窗 `.zip`（保留 `releases` 歷史元資料）；`dev manifest set` 傳入 `version` 鍵強制拒絕。 |
| **EC-07** | `dev` 模組 `dev check dev` 合規與 `core` 微內核豁免 | `dev` 新增全部源碼維持 Tier 0 純標準庫與 `dev check dev` 0 FAIL；`core` 本體微內核規則透過 `config://dev` `check.rule_overrides` 宣告審計例外，零模組名硬編碼。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 純淨與隔離 | `dev` 維持 Tier 0 零第三方依賴與 0 `git` 子行程耦合；`core.surface.sdk`（53+38）不變；1.x 主線與 `docs/` 零異動；全測試 0 `ResourceWarning` / 0 `SyntaxWarning`。 |
| **NFR-02** | 合規與回歸 | `dev check dev` 0 FAIL、`dev test dev --all-scopes` 全綠、`dev test core --no-check`（日常）與受影響 Core 測試全綠、`verify_repo_meta.py` 全綠（Core 14 協議與 `vfs.md` 1:1 對齊）。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]` `yscb.dev.sdk` 單一真理方向與事件定義**：`core_v2/source/dev/sdk.py` 為純契約 SSOT（僅可匯入標準庫與 `core.surface.sdk`，嚴禁相對匯入與 `core.foundation.*`），`dev/models.py` 反向自 `yscb.dev.sdk` 重匯出；事件定義一律使用 `core.surface.sdk.define_event(..., ordered=True)`，嚴禁匯入內部 `EventOrdering`。
- **`[!NOTE]` `yscb://<subdir>` 非別名物化**：`yscb://` 為唯讀能力（`_CAPS_RO_TRACKED`）且 `_KERNEL_ONLY_SCHEMES` 攔截終端為 `yscb` 之寫入，故 `_build_extra_mount_rules`（`factory.py`）與 `_extract_contributed_mount_rules`（`services.py`）對貢獻之非保留 `yscb://<subdir>` 必須直接物化為獨立可寫 `PhysicalDirectoryProvider`（`target_path = yscb_root.join(rel)`），而非只讀別名。
- **`[!NOTE]` `builder.py` 排除規則**：`tests/` 僅在發布打包（`for_release=True`）時排除，`@build.zip` 必須繼續保留 `tests/` 供 `dev test` 解包；`.changes/` 在 `@build.zip` 與正式 `.zip` 皆排除。
- **`[!NOTE]` 活規格 1:1 與 `verify_repo_meta.py` 同步**：修改 `vfs`、`space`、`contributes` 公開簽名時須同步更新 `vfs.md`、`space.md`、`contributes.md`；升格 `dev.md` 為 Active Spec 時須同步更新 `core_v2/verify_repo_meta.py` `_DRAFT_SPECS`。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
Core 2.0 (14 built-in schemes; R1-b readonly + non-reserved yscb://<subdir>)
  └── dev/contributes/core.json
        ├── uri_schemes["module.release"] -> target_uri="yscb://release" (overridable)
        └── spaces["readonly"] -> locks module.release:// & module.source://*/manifest.json

Dev 2.0 Release & Version Governance (Zero Git / Zero Downstream Assumption):
  1. dev change add/list/clear   -> module.source://<mod>/.changes/<ts>_<rand6>.json
  2. dev manifest show/set/dep/pip -> ScopedVfs.write_json_through_readonly(manifest.json)
  3. dev release-check           -> dev check + .changes/ validation + SemVer4 monotonicity
  4. dev release [--all|--dry-run|--with-tests|--sync-launcher]
       -> DAG sort -> fold .changes/ -> tunnel manifest.json version
       -> builder.package_release_zip (no tests/, no .changes/, 3 contracts, <=20MiB)
       -> tunnel module.release://<mod>/index.json (+ optional 2D retention)
       -> delete consumed .changes/ -> optional sync yscb.py
       -> ctx.emit(DEV_MODULE_RELEASED_EVENT, ModuleReleasedEventPayload)
  5. dev index-patch             -> tunnel update index.json (status/yanked/urgency/summary/deps)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/filesystem/vfs/{mount,scoped}.py` | Modify | 移除內建 `module.release://`（15 → 14 協議）並自 `_YSCB_ROOT_RESERVED_FIRST_SEGS` 移除 `"release"` |
| `core_v2/source/core/core/execution/runtime/services.py` | Modify | 自 `DEFAULT_DEV_EXTRA_WRITABLE` 移除 `module.release`；於 `_extract_contributed_mount_rules` 物化非保留 `yscb://<subdir>` 為可寫 `target_path`；傳遞 `authorized_readonly_schemes` 至 Tier 1 / 獨立服務工廠 |
| `core_v2/source/core/core/metadata/contributes/{aggregator,surface_helpers,workspace_builtins}.py` | Modify | 自 `CTB_RESERVED_BUILTIN_URI_SCHEMES` 移除 `module.release`；放行非保留 `yscb://<subdir>`；支援 R1-b 傳遞 `authorized_readonly_schemes` |
| `core_v2/source/core/core/filesystem/space/{rules,registry}.py` & `surface/bootstrap/factory.py` | Modify | 移除 `_SPC_YSCB_PROTECTED_SUBTREES` 硬編碼 `"release"`（並為獲 `module.source` 授權模組放行 `source/` 含 `source/core`）；全鏈路（`factory.py` 提前求值 `AccessPolicy`、`refresh_dynamic_spaces_only`、`registry.py` `reload/with_overlay/set_dynamic_space/build_stateless_readonly_*`）貫通 `authorized_readonly_schemes` 並於 `_build_extra_mount_rules` 物化非保留 `yscb://<subdir>` |
| `core_v2/source/core/tests/{test_vfs_storage_space,test_metadata_packaging,test_surface_cli_e2e_*}.py` | Modify | 對齊 14 協議矩陣、`yscb://` 敏感子樹斷言與 R1-b 測試 |
| `core_v2/sub_module_design/{filesystem/vfs,filesystem/space,metadata/contributes}.md` & `core_v2/verify_repo_meta.py` | Modify | 同步 14 協議表與 R1-b 公開簽名 1:1 對齊；更新 `verify_repo_meta.py` `_DRAFT_SPECS` 以反映 `dev.md` 升格 Active Living Spec |
| `core_v2/source/dev/contributes/core.json` | New | 宣告 `uri_schemes["module.release"] -> yscb://release` 與 `spaces["readonly"]` |
| `core_v2/source/dev/configurable/config.project.json.tmpl` | Modify | 新增選配 `release` 區段（`retention.{max_revisions_per_triplet,max_triplets}` 皆預設 `null`） |
| `core_v2/source/dev/dev/{models,builder,discovery,releaser}.py` | Modify / New | 新增 `ReleaseConfig` / `Change*` / `Manifest*` / `Release*` / `IndexPatch*` DTO 與 `DEV_MODULE_RELEASED_EVENT`；`builder.py` 支援 `for_release` 排除 `tests/` 與 `.changes/`；新建 `releaser.py` 實作變更集折疊、manifest 穿隧、預檢、發布、二維視窗與修補 |
| `core_v2/source/dev/{module_entry,sdk}.py` | Modify | 掛載 `ChangeGroup`、`ManifestGroup`、`ReleaseGroup`；`sdk.py` 匯出新增公開 DTO、`DEV_*_REF` 與 `DEV_MODULE_RELEASED_EVENT` |
| `core_v2/source/dev/tests/{test_release,test_scaffold,test_sdk,test_builder}.py` | New / Modify | 新增變更集、manifest 唯讀穿隧、發布／回滾／事件／二維視窗／`index-patch` 與實機 `core_v2/yscb.py` 3+1 日誌／`--profile` Dogfooding E2E 測試 |
| `core_v2/sub_module_design/dev/dev.md` | Modify | 升格為正式 Active Living Spec（完整對齊 `dev 2.0` 全公開面與 `yscb.dev.sdk`） |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `module.release://` 改由 `dev/contributes/core.json` 貢獻（`target_uri: "yscb://release"`），Core 維持攔截裸 `yscb://` 根目錄與所有真實控制面／跨模組保留子樹，僅放行非保留子樹；`dev` 成為 `module.release://` 原生 `provider_module`。
- **[P02:DR-02]** R1-b 唯讀授權採純資料傳遞（`authorized_readonly_schemes: Mapping[str, frozenset[str]]` 源自 `AccessPolicy.extra_writable_schemes`），不改變 `SpaceRegistry` 與 `ContributesAggregator` 既有無狀態邊界設計，缺省空映射時 100% 向下相容既有安全不變量。
- **[P02:DR-03]** 變更集折疊與發布交易保持完全原子化：先寫暫存狀態於記憶體計算完畢並驗證所有前置條件，僅於正式寫盤階段依序穿隧更新 `manifest.json` → 打包寫入 `.zip` → 穿隧寫入 `index.json` → 刪除已消費 `.changes/*.json` → 發射 `DEV_MODULE_RELEASED_EVENT`；若步驟失敗於 `except/finally` 還原 `manifest.json` 原文。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# Core 2.0 R1-b & yscb:// 邊界擴充（既有公開簽名皆預設參數向下相容）
def ctb_check_contributed_target_uri(target_uri: SemanticUri, owner: str) -> Optional[str]: ...
def ctb_check_space_uri_boundary(
    uri: SemanticUri,
    owner: str,
    *,
    is_readonly_space: bool = False,
    authorized_schemes: frozenset[str] = frozenset(),
) -> Optional[str]: ...
def spc_check_space_uri_owner_boundary(
    uri: SemanticUri,
    owner: str,
    *,
    is_readonly_space: bool = False,
    authorized_schemes: frozenset[str] = frozenset(),
) -> Optional[str]: ...

# Dev 2.0 公開契約 (core_v2/source/dev/dev/models.py & sdk.py)
@dataclass(frozen=True, slots=True)
class ReleaseRetentionConfig:
    max_revisions_per_triplet: Optional[int] = None
    max_triplets: Optional[int] = None

@dataclass(frozen=True, slots=True)
class ReleaseConfig:
    retention: ReleaseRetentionConfig = field(default_factory=ReleaseRetentionConfig)

@dataclass(frozen=True, slots=True)
class ChangeRecord:
    filename: str
    bump: str            # "major" | "minor" | "patch" | "revision"
    urgency: str         # "critical" | "recommended" | "optional"
    summary: str
    created_at: str

@dataclass(frozen=True, slots=True)
class ModuleReleasedEventPayload:
    module_id: str
    old_version: str
    new_version: str
    zip_uri: str
    index_uri: str
    sha256: str
    urgency: str
    summary: str
    pruned_versions: tuple[str, ...] = ()

DEV_MODULE_RELEASED_EVENT: Final[EventMetadata[ModuleReleasedEventPayload]]
# TaskRefs exported in yscb.dev.sdk:
# DEV_CHANGE_ADD_REF, DEV_CHANGE_LIST_REF, DEV_CHANGE_CLEAR_REF
# DEV_MANIFEST_SHOW_REF, DEV_MANIFEST_SET_REF, DEV_MANIFEST_DEP_REF, DEV_MANIFEST_PIP_REF
# DEV_RELEASE_CHECK_REF, DEV_RELEASE_REF, DEV_INDEX_PATCH_REF

# core_v2/source/dev/dev/builder.py
def package_module_zip_bytes(
    ctx: TaskContext,
    mod_id: str,
    *,
    for_release: bool,
    run_check: bool,
    sibling_modules: frozenset[str],
    check_config: Optional[CheckConfig],
) -> tuple[bytes, str, str, tuple[str, ...], int]: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：非法 `bump`/`urgency`/空 `summary`/空 `.changes/`/`version` 不可由 `dev manifest` 修改/目標版號非嚴格單調遞增/超 20 MiB 上限/未知鍵一律拋 `YscbError(ErrorCode.CONFIG_INVALID | ErrorCode.BUSINESS_FAILURE)`；未授權寫入受唯讀保護路徑拋 `YscbError(ErrorCode.READONLY_VIOLATION)`。
- **階段決策紀錄**：`[P03:DR-01]` `DEV_MODULE_RELEASED_EVENT` 透過 `core.surface.sdk.define_event(..., ordered=True)` 定義（確保多模組 DAG 批次發布時下游依拓撲順序收到事件，且維持 `sdk.py` 零內部 `core.*` 匯入）。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-05 完整覆蓋 `[P00:DR-01]` ~ `[P00:DR-06]`
- [x] **邊界防護**：EC-01 ~ EC-07 涵蓋 `yscb://` 禁區、R1-b 越權、唯讀鎖穿隧、損毀變更集、原子回滾與二維視窗
- [x] **依賴純淨**：`dev` 0 第三方依賴、0 `git` 子行程、`core.surface.sdk`（53+38）不變
- **靈魂拷問與防護解法**：
  - *問*：Core 內建 `SpaceRegistry` 與 `ContributesAggregator` 同時存在 `extract_validated_spaces` 與 `SpaceRegistry.__init__`，如何確保兩端對 R1-b 判定一致？*答*：兩端共用選填 `authorized_readonly_schemes: Mapping[str, frozenset[str]]` 參數，由 `WorkspaceKernelFactory` 統一自 `self._access_policy.extra_writable_schemes` 注入；另於 `SpaceRegistry.compile_snapshot` 與 `extract_validated_spaces` 同步驗證，未授權模組仍 100% 攔截。
  - *問*：`dev release --sync-launcher` 讀取宿主 `yscb.py` 時，`dev` 為純 `ScopedVfs` 模組不能直接讀裸路徑，怎麼取得 `yscb.py`？*答*：經 `yscb.host://yscb.py` 讀取（`yscb.host://` 預設唯讀可讀！）再經 `write_bytes_through_readonly("module.release://yscb.py", ...)` 寫入，100% 零裸 `Path`/`open` 違規！
  - *問*：`dev/tests/test_runner.py` 或 `test_scaffold.py` 原本斷言 `extra_writable_schemes` 含 `module.release` 會不會受影響？*答*：隨 Core 移除內建 `module.release` 一併對齊更新，並補測 `dev/contributes/core.json` 動態掛載 `module.release://` 與 `dev/readonly`！

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `docs/dev/README.md` | N/A | 1.x 文檔禁止異動 |
| **專題手冊** | `core_v2/sub_module_design/dev/dev.md` | Modify | 正式升格為 Active Living Spec（全公開面、CLI、SDK、事件與契約） |
| **專題手冊** | `core_v2/sub_module_design/{filesystem/vfs,filesystem/space,metadata/contributes}.md` | Modify | 同步 14 協議掛載表與 R1-b 公開簽名 1:1 對齊 |
| **設計決策** | `docs/dev/DESIGN_NOTES.md` | N/A | 1.x 文檔禁止異動 |
| **微觀註解** | Core 與 Dev 異動源碼 Docstrings | Modify | 同步 R1-b、`yscb://` 邊界與 `releaser.py` / `sdk.py` 公開契約註解 |
| **發布日誌** | `CHANGELOG.md` | Modify | 於 P07 結案登記 `sub_06` |

- **決策定稿**：**[P04:DR-01]** 先行完成 `Pre-Code Analyze Gate` 盲審，確認無架構憲法衝突與漏項後，依序實作 Core R1-b / `yscb://` / 14 協議修正 → `dev` 變更集／manifest／發布引擎／SDK／contributes → 完整單測與實機 `core_v2/yscb.py` Dogfooding 驗證 → `dev.md` 升格 Active Living Spec。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：完成 Core 2.0 最小邊界修正（移除內建 `module.release://` 15→14 協議、放行非保留 `yscb://<subdir>`、落地 R1-b 唯讀授權傳遞），同步更新 `vfs.md`、`space.md`、`contributes.md`、`core/configurable/config.project.json.tmpl` 與受影響 Core 測試並驗證 `verify_repo_meta.py` 全綠
- [x] **TASK-02**：於 `core_v2/source/dev/` 新增 `contributes/core.json`（宣告 `module.release://` 與 `dev/readonly`）、擴充 `config.project.json.tmpl`（`release.retention`）、擴充 `sdk.py` / `models.py` / `scaffold.py` / `builder.py`（排除 `.changes/`、`for_release` 排除 `tests/`）
- [x] **TASK-03**：新建 `core_v2/source/dev/dev/releaser.py`（`change {add,list,clear}`、`manifest {show,set,dep,pip}`、`release-check`、`release`、`index-patch` 與原子回滾 + `DEV_MODULE_RELEASED_EVENT`），掛載至 `module_entry.py` 與 `sdk.py`
- [x] **TASK-04**：編寫 `dev` 單元／整合測試（`test_release.py` 9 支，含實機 `core_v2/yscb.py` Clean-Room Dogfooding E2E：驗證 `dev release` → `yscb.py init/install/dev create/--profile dev check/dev test --list` → `.cache/logs/{daily,perf}/*.jsonl` 落檔與效能樹）與 Core R1-b / `yscb://` 單元測試（`test_vfs_storage_space.py`）
- [x] **TASK-DOC**：將 `core_v2/sub_module_design/dev/dev.md` 補寫升格為正式 Active Living Spec，更新 `core_v2/verify_repo_meta.py` `_DRAFT_SPECS`，並同步異動檔 Docstrings

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | 實機整合測試揭露 `ContributesAggregator.__init__/reload` 與 `core/surface/sdk/client.py` 亦須傳遞 `authorized_readonly_schemes`、`core/configurable/config.project.json.tmpl` 仍殘留已移除之 `"module.release"`，同步補齊並對齊 `contributes.md` | 已於 TASK-01 內原位修正並通過 `verify_repo_meta.py` 與 63/63 Core 日常 + 16/16 `test_metadata_packaging` 回歸 |
| TASK-04 | Minor | `test_sdk.py::test_downstream_module_calls_dev_via_public_sdk` 連續啟動 4 支 CLI 子行程於全量平行負載下逼近 30s 預設逾時，補加 `@test_timeout(60_000)` 避免平行抖動 | 已原位標註並通過 53/53 `dev test dev --all-scopes` 全綠 |
