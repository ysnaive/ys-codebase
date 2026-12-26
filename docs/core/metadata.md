---
doc_type: "coding.design"
status: "active"
source_paths:
  - "yscb/source/core/core/metadata/config"
  - "yscb/source/core/core/metadata/contributes"
related_docs:
  - "./README.md"
  - "./DESIGN_NOTES.md"
  - "./foundation.md"
  - "./filesystem.md"
  - "./packaging.md"
  - "../_project/ARCHITECTURE.md"
last_updated: "2026-12-26"
---

# `core.metadata`：強型別組態矩陣、智能快照與 Contributes 2.0 擴充引擎

`core.metadata` 涵蓋 `core.metadata.config` 與 `core.metadata.contributes` 兩大子套件，專責宿主與模組清冊解析、2×2 強型別組態矩陣、配置保險庫與宣告式跨模組擴充聚合。

---

## 1. 模組邊界與離線解耦鐵律

```mermaid
flowchart TD
    F["core.foundation"]
    FS["core.filesystem.fs"]
    CFG["metadata.config<br/>manifest / 2x2 matrix / infill / SnapshotVault"]
    CTB["metadata.contributes<br/>spec / compiler / validator / provenance / aggregator"]

    CFG --> F
    CFG --> FS
    CTB --> F
    CTB --> FS
    CTB --> CFG
```

- **允許依賴**：僅 `core.foundation` 與 `core.filesystem.fs`（`contributes` 額外單向依賴 `metadata.config`）。
- **禁止依賴**：`filesystem.{vfs, space, storage}`、`packaging/*`、`execution/*`、`surface/*`。
- **零 `project://` 耦合與零向上爬樹**：`ConfigStore` 與 `SnapshotVault` 直接接收顯式 `host_dir: HostPath` 與 `yscb_root: HostPath`，在專案尚未設定 `project_root` 前仍可完整讀寫組態與建立快照，嚴禁隱式使用 `os.getcwd()`。

---

## 2. `manifest.json` 2.0 與 2×2 強型別組態矩陣（`core.metadata.config`）

### 2.1 `manifest.json` 2.0 契約（`ModuleManifest`）
`parse_manifest_dict` 作為單一權威解析入口，驗證 12 項合法欄位並拒絕未知鍵與型別失配（違規拋 `YscbError(ErrorCode.CONFIG_INVALID)`）：

| 欄位 | 必要性與預設 | 契約與不變量 |
| :--- | :--- | :--- |
| `schema_version` | 選填（預設 `2`） | 固定為整數 `2`。 |
| `id` | 必填（`ModuleId`） | 非保留識別符；若指定 `expected_id` 須完全一致。 |
| `version` | 必填（`SemVer4`） | 合法四段語義版號（支援 `.build` 與預發佈標籤）。 |
| `description` | 必填（`str`） | 模組簡述。 |
| `entry` | 選填（`"module_entry.py"`） | 模組入口相對檔名（經路徑安全檢核）。 |
| `dependencies` | 選填（`{}`） | `Mapping[ModuleId, VersionConstraint]` 強依賴表。 |
| `optional` | 選填（`{}`） | `Mapping[ModuleId, OptionalDependencySpec]` 選配依賴與安裝提示。 |
| `pip_dependencies` | 選填（`{}`） | PEP 503/440 套件與版本約束；禁止 `-` 旗標注入與本機封存後綴。非空即判定為 **Tier 1**（`ModuleManifest.is_tier1 == True`），為空為 **Tier 0**。 |
| `venv_group` | 選填（`None`） | 共用環境群組名，須符合 `[A-Za-z0-9_-]+` 且不分大小寫禁止以保留前綴 `mod_` 開頭。 |
| `eager_warmup` | 選填（`False`） | 是否於 Daemon 啟動時預熱。 |
| `onboarding` | 選填（`()`） | 安裝後顯示給使用者的快速上手指令提示。 |
| `release` | 選填（`None`） | `ReleaseMeta`（`release_type`/`type`、`urgency: ReleaseUrgency`、`summary`；禁止同時提供 `type` 與 `release_type`）。 |

> [!NOTE]
> `metadata.config.manifest` 另透過弱引用旁路表提供 `register_compiled_module_surface_meta` 與 `lookup_compiled_module_*` 輔助函式，供編譯期安全掛載模組別名、描述、根預設任務與指令群組摘要而不阻礙模組 GC。

### 2.2 2×2 組態矩陣與覆疊規則（`ConfigStore` & `DeepInfiller`）

| 層級 | 團隊版控（Git Tracked） | 本機個人（Git Ignored） |
| :--- | :--- | :--- |
| **全域宿主** | `{host_dir}/yscb.config.json`（`yscb_root`、`default_provider`、`installed_modules`） | `{host_dir}/yscb.config.local.json`（本機覆寫設定） |
| **模組層級** | `{yscb_root}/config/<mod>/config.project.json` | `{yscb_root}/config.local/<mod>/config.local.json`（私密憑證與本機覆寫） |

- **有效值合併優先序**：`模組 @dataclass 預設值` -> `config.project.json` -> `config.local.json`（雙邊皆為 JSON 物件時遞迴合併；串列與純量由後層整筆取代）。
- **型別載入與寫前驗證**：`ConfigStore.load_typed` 透過 `DataclassCodec` 還原強型別設定物件；`ConfigStore.set_value` 若傳入 `schema_cls` 會於寫盤前先執行型別／Schema 驗證，非法即拋 `CONFIG_INVALID`。
- **安全脫敏視圖**：`ConfigStore.get_module_redacted_dict` 僅針對 `secret_field` 標記鍵、點號私密路徑、敏感鍵名與內嵌憑證字串進行遮罩，同時保持 `config.local.json` 中非機密覆寫明文可見。
- **原地補齊與 `configurable/*.tmpl` 部署**：
  - `DeepInfiller.infill(existing, template)` 僅遞迴補齊缺失鍵，使用者已修改值 100% 原地保留。
  - `ConfigStore.deploy_configurable` 結合 `extract_json_schema_defaults` 或 `configurable/config.project.json.tmpl` 補齊主組態檔；其餘 `configurable/<rel>.tmpl` 僅於目標不存在時去除 `.tmpl` 複製至 `config/<mod>/<rel>`，已存在則絕不覆蓋。

---

## 3. 智能配置快照庫（`SnapshotVault`）

- **備份邊界**：僅備份 `{host_dir}/yscb.config.json`、`{yscb_root}/config/` 與 `{yscb_root}/storage/`；**嚴格排除 `config.local/`、`storage.local/` 與 `.cache/`**，避免私密憑證與二進位索引殘留於 `.snapshots/`。
- **觸發時機**：由套件生命週期異動（`install` / `update` / `remove` / `rollback`）前觸發；單鍵 `config set/unset` 僅走單檔原子寫入。
- **鎖序與提交標記**：固定鎖序為進程內 `_guard`（`RLock`）-> `.vault.lock`（`FileLock`），快照寫入 `.snapshots/.tmp_<id>` 並以最後原子落盤的 metadata JSON 作為提交標記後更名生效。
- **三階段防重複與自動淘汰（`SnapshotRetentionPolicy`）**：
  1. **內容指紋去重**：比對三區確定性 SHA-256 `state_fingerprint`；若與最新快照完全一致且 `force=False`，直接復用（`reused=True`）且零磁碟寫入。
  2. **連點視窗折疊**：若距最新快照建立未滿 `coalesce_window_sec`（預設 `60.0` 秒）且 `force=False`，保留該連點視窗起點的乾淨快照（`reused=True`），防止短時間連續操作擠掉安全回滾點。
  3. **雙維度自動淘汰**：按 `max_age_days`（預設 `7.0` 天）與 `max_snapshots`（預設 `3` 份）淘汰過期／超額快照，永不刪除剛建立或剛復用的快照。
- **原子回滾**：`SnapshotVault.restore_snapshot` 以 staging 覆蓋還原三區（Windows 目錄鎖定時自動降級先備份再就地同步以維持可回滾性），還原後交由 `packaging.installer` 依 `yscb.config.json` 從鏡像重物化 `.modules/`。

---

## 4. Contributes 2.0 強型別擴充引擎（`core.metadata.contributes`）

`core.metadata.contributes` 實作免改宿主源碼的宣告式依賴注入與雙重驗證引擎，所有編譯、驗證、合併與溯源邏輯集中於 `core`，上層工具（如 `dev`、`vscode-support`）皆直接消費其公開契約。

### 4.1 Python `@dataclass` SSOT 與跨 Tier 同源契約
- **單一真理來源**：宿主模組以 `@dataclass(frozen=True, slots=True)` + `Annotated[T, ContribField(merge=..., description=..., dedupe=...)]` 定義 `ExtensionPointSpec`，由 `compile_extension_points` 編譯為不可變 `ContributesSchemaBundle`（JSON Schema Draft 2020-12 附 `x-yscb-merge` / `x-yscb-bucket-by-donor` / `x-yscb-dedupe` 擴充鍵；頂層保留 `$schema` 禁止宣告同名擴充點）。
- **Tier 0 / Tier 1 同源零重複**：Tier 0 模組與記憶體測試直接使用 `live_specs`；Tier 1 模組打包時透過同一 `compile_extension_points` 輸出隨包 `contributes/_schema.json`，使 Tier 0 內核聚合與 IDE Schema 投影皆無須匯入 Tier 1 Python 程式碼。
- **純記憶體按需聚合與同構覆寫**：
  - 不再落盤中介快取檔，改由 `ContributesAggregator` 依完整 stat 簽章與世代號在鎖外讀檔、鎖內快取並支援 `reload()`。
  - `config/<target>/contribute.json` 與 `module://<donor>/contributes/<target>.json` 採 **100% 頂層同構格式**；嚴禁 `config/<target>/contribute.local.json`（偵測到時產出診斷警告並忽略，不讀其內容）。

### 4.2 兩階拓撲聚合、五大合併策略與 `ProvenanceGraph`

```mermaid
flowchart TD
    M1["階層 1：模組貢獻<br/>.modules/&lt;donor&gt;/contributes/&lt;target&gt;.json<br/>依 manifest.dependencies 拓撲序（core 置頂，同層字母序）"]
    M2["階層 2：專案覆寫<br/>config/&lt;target&gt;/contribute.json<br/>貢獻者標記為 project（禁 contribute.local.json）"]
    VAL["Schema 驗證 + Core 內建附加校驗<br/>Strict Egress (ERROR) / Tolerant Ingress (WARNING)"]
    AGG["AggregatedContributes<br/>raw_merged（純淨凍結 JSON，零魔術鍵）<br/>+ ProvenanceGraph（RFC 6901 JSON Pointer 溯源）"]

    M1 --> VAL
    M2 --> VAL
    VAL --> AGG
```

| `MergeStrategy` | 適用層級／型別 | 合併語意與衝突處理 |
| :--- | :--- | :--- |
| **`MERGE`** | `Mapping` / `@dataclass` | 遞迴逐鍵合併物件，後序覆蓋同名純量鍵。 |
| **`EXTEND`** | `Sequence` / `tuple` | 保序附加元素；預設 `dedupe=True` 去重（命中既有項時保留原擁有者並追加貢獻者記錄）。 |
| **`REPLACE`** | 任意欄位 | 後序整包取代前序值並修剪該指標子樹溯源。 |
| **`UNIQUE`** | `Mapping` 鍵集合 | 禁止不同模組宣告同名鍵（碰撞產出 `CONTRIBUTES_INVALID` 級診斷）；僅允許 `"project"` 覆寫檔合法覆蓋或修訂。 |
| **`BUCKET_BY_DONOR`** | 擴充點層級（如 `spaces`、`locales`） | 依來源 `<donor>` 自動分桶為 `{ "<donor>": <payload> }`，解碼時透過 `AggregatedContributes.decode_donor_bucket` 還原為 `Mapping[str, T]`；專案覆寫檔亦支援以 `<donor>/<subkey>` 或已知模組鍵針對特定桶進行合規覆寫。 |

- **無魔術鍵溯源（`ProvenanceGraph`）**：`AggregatedContributes.raw_merged` 經遞迴凍結且嚴禁注入任何 `__provider__` / `__modules__` 魔術鍵，所有貢獻鏈與最終覆寫者獨立存於 `ProvenanceGraph`（以 RFC 6901 轉義之 JSON Pointer 索引，支援 `origin_for`、`contributors_for` 與 `pointers_by_donor`）。

---

## 5. Core 內建四大擴充點與雙重驗證契約

`core_builtin_extension_points()` 註冊 `core` 自身的四項強型別擴充點：

| 擴充點 | `MergeStrategy` | 項目契約（Payload） | 職責與核心檢核規則 |
| :--- | :---: | :--- | :--- |
| **`uri_schemes`** | `UNIQUE` | `dict[str, CoreUriSchemeContribution]` | 宣告模組自訂語意協議（`token`、`target_uri` / `config_binding`、`provider_module`、`description`）。禁止非 `core` 覆寫內建 14 組標準掛載與控制面保留協議；`extract_validated_uri_schemes` 驗證專案外 `config_binding` 必須來自 `config.local` 並經 `is_permitted_contributed_mount_root` 守門。 |
| **`spaces`** | `BUCKET_BY_DONOR` | `dict[str, CoreSpaceContribution]` | 宣告各模組靜態邏輯空間（`entries`、`include`、`exclude`、`presets`、`compose`、`watch`、`hash_policy`、`description`）。禁止專案覆寫 `core/*` 空間或經由 `spaces`/`readonly` 越權掛載受保護子樹；由 `extract_parsed_space_contributions` 轉換為 `ParsedSpaceContribution`。 |
| **`locales`** | `BUCKET_BY_DONOR` | `dict[str, str]` | 宣告各模組語系基準檔 `definition` 與各 `<lang-id>` 相對路徑。經 `validate_locale_bundle` 檢查無符號連結圍欄、孤兒鍵與 `{placeholder}` 一致性（扣除合法名詞參照），由 `load_workspace_locale_catalog` 組裝為 `LocaleCatalog`。 |
| **`gated_allow_rules`** | `UNIQUE` | `dict[str, CoreGatedAllowRule]` | 宣告正規化 Canonical CLI 正則白名單規則，使匹配之 `GATED` 呼叫於 CLI 安全閘門條件式降級視同 `CONDITIONAL` 直通（`CRITICAL` 紅線永不受此白名單放行）。 |

### 5.1 `CoreGatedAllowRule` 與 `gated_allow_rules` 契約細節
- **資料模型（`CoreGatedAllowRule`）**：不可變 `@dataclass(frozen=True, slots=True)`，具三項欄位：
  - `pattern: Optional[str] = None`：匹配正規化 Canonical CLI 命令字串之 Python 正則表達式。
  - `description: str = ""`：規則用途與審計說明。
  - `enabled: bool = True`：布林啟用開關（專案覆寫可僅覆寫既有規則之 `enabled: false` 停用上游模組規則，無須重複填寫 `pattern`）。
- **聚合期附加校驗不變量（`ContributesAggregator`）**：
  - 新建規則必須提供非空純字串 `pattern`（僅專案覆寫已存在之 `rule_key` 時允許省略 `pattern` 沿用上游原值）。
  - 所有非空 `pattern` 皆以 `re.compile` 預檢合法性，無效正則、空白字串或非布林 `enabled` 皆產出 `ValidationIssue` 並過濾剔除該違規項目。
  - 因採 `UNIQUE` 合併策略，不同模組不可宣告同名規則鍵，專案層 `config/core/contribute.json` 則可安全覆蓋或停用任一規則。

### 5.2 雙重驗證模式與工作區內建輔助
- **Strict Egress（`strict=True`）**：供 `yscb contributes check` 與 `dev check` 使用；未知擴充點、未知欄位、型別錯誤、`UNIQUE` 跨模組衝突、`gated_allow_rules` 非法正則與 `locales` 契約違規皆產出 `ValidationSeverity.ERROR`，並透過近似匹配提供 `Did you mean` 修正建議。
- **Tolerant Ingress（`strict=False`）**：執行期 `ContributesAggregator.aggregate` 遇非致命欄位瑕疵記錄 `ValidationSeverity.WARNING` 於 `AggregatedContributes.warnings`，隔離單一壞欄位而不拖垮其餘合法模組。
- **工作區內建輔助 API**：`discover_installed_manifests_map`、`probe_workspace_host_dir`、`resolve_workspace_project_root`、`is_control_plane_reserved_path`、`hash_json_dir_shallow` 與 `hash_workspace_surface_trees` 提供給上層執行期與 CLI 表面複用，確保工作區控制面邊界與快取指紋判定全倉唯一口徑。
