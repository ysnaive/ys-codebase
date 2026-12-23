# 子模組實證場景與 CLI 渲染手冊：`knowledge-db 2.0`（混合語意檢索、冷熱容差與 `[GUARD]` 守衛、雙源詞典擴充、零目錄假設文檔雙表與 `kdb.sync_docs` 結案簽章 `S01`～`S06`）

> **對應核心機制規格**：`core_v2/_meta/sub_module_design/knowledge-db/kdb.md`（`v2.2` 定案版）
> **定位**：語意檢索、雙源領域詞典、零目錄假設文檔託管雙表與 `agents-workflow 2.0` 結案同步門禁端到端實證演練手冊
> **狀態**：`Prototype Draft — v2.2 定案版 Companion Scenario & CLI Output SSOT`

## 0. 六大實證場景涵蓋機制總覽矩陣

| 場景編號 | 演練主題 | 驗證之核心機制與契約條款 |
| :--- | :--- | :--- |
| **`S01`** | **混合語意搜尋三級視圖、去重與空間權重** | 四欄獨立 `avgdl` BM25 + ONNX 雙軌 `0.5/0.5` `RRF(k=60)`、`max + 0.2 * sum` 檔案群組聚合、`Simple / Preview / Detail` 三級輸出與 `UniversalRedundancyFilter` |
| **`S02`** | **缺模型 `[GUARD]` 守衛、冷進程預載與冷熱容差降級** | `enable_vector_search=True` 缺權重由 `SearchOutput.render_text()` 頂部輸出 `[GUARD]`（`--json` 純淨 DTO）、`model download` `COLD_ONLY`、跨進程 `_yscb_watermarks` 心跳 TTL 剩餘預算等待、冷啟動 10 符號探針與 `DN-32` 完整度降級 |
| **`S03`** | **`AST 2.0` L1+L0 增量同步與 `fqn` 向量零重算繼承** | `ctx.spaces.diff` + L1 `kinds=("file",)` + L0 `AST_PARSE_FILES_REF(include_parts=True)` 單趟取數、同檔並列類別同名方法 `(file_path, fqn, kind, text_hash)` 零碰撞繼承 |
| **`S04`** | **雙源領域詞典 CRUD、雙向同義詞與零重建擴展** | `Contributes` 唯讀基底 + `storage://knowledge-db/lexicon.json` 疊加、攔截 `DN-XX / DR-XX`、雙向 `synonyms` 反向索引 `0 ms` 查詢期 `1.0 / 0.6 / 0.25` 展開 |
| **`S05`** | **零目錄假設文檔雙表分流與 `D1`～`D4` 零誤報檢核** | BOM/CRLF 正規化、排除 `SKILL.md` 誤判、攔截寫壞標頭滑入未託管表、`D2` 退役 `source_paths`、`D3` GFM `#anchor` 斷錨與 `D4` 自有單檔型別漂移 vs. 範例詞零誤報 |
| **`S06`** | **`aw 2.0` 空間表巨集、`kdb.sync_docs` 簽章與防偽重驗** | `@{kdb.spaces_table}()` Stage 2 展開、`kdb.sync_docs` 首次 `IN_PROGRESS` 停駐提醒、`kdb docs check` 簽章轉 `PASS`，以及後續推進 `sub_02` 防偽重驗零死鎖 |

## 1. 場景 `S01`：混合語意搜尋三級視圖、父子切片去重與 `0.5/0.5` RRF 檔案聚合

工作區同時安裝 `core`、`ast`、`agents-workflow` 與 `knowledge-db`（由 `agents-workflow` 貢獻 `"/docs": 1.2, "/plans": 0.85`、宿主專案 `config://knowledge-db/contribute.json` 宣告 `"project/module_source": 1.0`），本地 `BAAI/bge-small-zh-v1.5`（`512-dim`）權重就緒。Agent 欲探索「跨模組唯讀虛擬檔案系統隔離」之設計規範與核心實作。

### ① Tier 1 預設大綱檢索（`0.5/0.5` RRF + `space_weights` + `max + 0.2 * sum` 聚合）

- `docs/core/vfs.md` 章節於雙軌皆居第 1 名：$S = 1.2 \times (0.5/61 + 0.5/61) = 0.0197$。
- `scoped.py` 同時命中 `_assert_scheme_read_allowed`（$S_1 = 1.0 \times (0.5/62 + 0.5/61) = 0.0163$）與 `class ScopedVfs`（$S_2 = 1.0 \times (0.5/63 + 0.5/64) = 0.0157$），檔案群組總分為 $\text{TotalScore} = 0.0163 + 0.2 \times 0.0157 = 0.0194$：

```bash
yscb kdb search "跨模組唯讀虛擬檔案系統隔離"
```

```text
[knowledge-db] 查詢 '跨模組唯讀虛擬檔案系統隔離' 命中 3 個檔案群組 (tier=simple, mode=hybrid_rrf, gen=18):
  docs/core/vfs.md [markdown, score=0.0197]
    L14-L52 [section, 0.0197] :: Scheme B 模組隔離協議讀寫矩陣
  yscb/source/core/core/filesystem/vfs/scoped.py [python, score=0.0194]
    L112-L156 [method, 0.0163] :: def _assert_scheme_read_allowed(self, uri: SemanticUri) -> None
    L41-L198 [class, 0.0157] :: class ScopedVfs
  plans/2026_12_19_wave2_preflight/discuss_init.md [markdown, score=0.0133]
    L22-L48 [section, 0.0133] :: storage.local 跨模組唯讀開放評估
```

### ② Tier 2 切片預覽與父子去重（`-s` 互斥視圖群組 + `--max-snippet-lines=8` 正交並用）

同檔內 `ScopedVfs` 類別與其子方法 `_assert_scheme_read_allowed` 同時命中，`UniversalRedundancyFilter` 自動保留高分聚焦子方法切片，避免外層 `class ScopedVfs` 把第 `112-156` 行重複印出第二次；超長切片尾端自動附上真實行區間與 `yscb ast slice` 引導：

```bash
yscb kdb search "ScopedVfs read isolation" --ftype=py -s --limit=5 --max-snippet-lines=8
```

```text
[knowledge-db] 查詢 'ScopedVfs read isolation' 命中 1 個檔案群組 (tier=preview, mode=hybrid_rrf, gen=18):
  yscb/source/core/core/filesystem/vfs/scoped.py [python, score=0.0164]
    L112-L156 [method, 0.0164] :: def _assert_scheme_read_allowed(self, uri: SemanticUri) -> None
      doc: Enforce Scheme B cross-module read isolation (only config.local:// is foreign-read-isolated).
      | def _assert_scheme_read_allowed(self, uri: SemanticUri) -> None:
      |     """Enforce Scheme B cross-module read isolation."""
      |     if uri.scheme in _MODULE_READ_ISOLATED_SCHEMES:
      |         owner = self._extract_module_owner(uri)
      |         if owner != self._module_id:
      |             raise YscbError(ErrorCode.ACCESS_DENIED, f"Cross-module read denied: {uri}")
      |         return
      |     return
      | ... [truncated 37 lines; target spans lines 112-156, use 'yscb ast slice' to view]
```

## 2. 場景 `S02`：缺模型嚴格 `[GUARD]` 守衛、冷進程預載與跨進程冷熱容差降級

### ① 新環境未下載 ONNX 權重時觸發嚴格 `[GUARD]`（文字頂部渲染 vs. `--json` 純淨 DTO）

全新 Clone 環境中 `enable_vector_search=true`，但 `storage.local://knowledge-db/models/` 尚無模型權重。Agent 呼叫 `yscb kdb search` 時，系統絕不私自連線下載：於人類文字模式由 `SearchOutput.render_text()` 在輸出頂部呈現 `[GUARD]` 要求 Agent 停步請示人類（若加 `--json` 則 Core CLI 跳過 `render_text()`，警告純淨載於 `guard_notice` 欄位）：

```bash
yscb kdb search "倒數排名融合"
```

```text
[GUARD] 向量檢索已啟用但本地尚未下載模型 'BAAI/bge-small-zh-v1.5'，當前結果僅由純 BM25 產出（召回品質受限）；請停步詢問開發者是否執行 'yscb kdb model download' 或於組態將 enable_vector_search 設為 false。
[knowledge-db] 查詢 '倒數排名融合' 命中 1 個檔案群組 (tier=simple, mode=lexical_bm25_degraded, gen=18):
  yscb/source/knowledge-db/knowledge_db/retrieval/rrf.py [python, score=8.4120]
    L18-L64 [function, 8.4120] :: def fuse_rrf_rankings(bm25_hits: Sequence[RankedHit], vector_hits: Sequence[RankedHit], k: int = 60) -> tuple[RankedHit, ...]
```

### ② 顯式冷啟動下載模型（`COLD_ONLY`）與跨進程水位熱／冷容差降級

1. 開發者授權後執行 `yscb kdb model download`（`DispatchMode.COLD_ONLY` 獨立冷進程下載並以 `model.embedding_size` 驗證 `512` 維度，完全不佔用常駐 Daemon Worker）。
2. **跨進程熱模式心跳 TTL 與剩餘預算等待**：大型分支切換觸發 1,500 個新符號於背景 Stage 2 微批次補齊向量，背景寫入 `_yscb_watermarks` 之 `stage2_started_at_ms`、`stage2_heartbeat_ms`（15s TTL）與 `stage2_phase="embedding"`；當前已運行 `elapsed_ms = 3400 ms >= jit_vector_timeout_ms (3000 ms)`，另一終端前景發起 `search` 零鎖讀得該水位後等待 `0 ms` 瞬時降級純 BM25 並於 `SearchOutput.render_text()` 頂部提示 `[後台向量資料庫更新中，已暫時降級為純 BM25 搜尋]`（背景 Stage 2 偵測 `ctx.has_foreground_waiters()` 讓位時，因覆蓋尚不完整亦依 `DN-32` 整體降級純 BM25 零偏斜）。
3. **冷模式 10 符號計時探針**：於 `--cold` 且無有效 Stage 2 心跳時，若待補向量達 `400` 個符號，引擎先抽前 `10` 個符號推論並落庫實測耗時 `95 ms`，推估全量需 `3,800 ms > 3,000 ms`，立即熔斷剩餘計算並依 `DN-32` 以純 BM25 秒回。

## 3. 場景 `S03`：`AST 2.0` L1+L0 增量同步與同檔同名方法 `fqn` 無碰撞向量繼承

`yscb/source/knowledge-db/knowledge_db/sync/runners.py` 內同時定義了 `ColdSyncRunner.run(self) -> int` 與 `HotSyncRunner.run(self) -> int` 兩個同名方法及另外 4 個輔助符號（共 6 個符號）。開發者在該檔頂部新增一段 25 行架構註解，使全檔所有符號行號下移 25 行，但各類別與方法內文未改。

1. `AST 2.0` 完成增量解析推進至 `ast_generation = 19` 並發射 `AST_INDEX_UPDATED_EVENT`。
2. `knowledge-db` 讀取一次 `runners.py` 原文並送入 L0 `AST_PARSE_FILES_REF(..., include_parts=True)` 擷取完整 `parts["doc"]` 與 `fqn`。
3. Stage 1 更新 `symbols` 表之 `start_line / end_line` 時，比對 `symbol_vectors` 複合索引 **`(file_path, fqn, kind, text_hash, model_name)`**：`ColdSyncRunner.run` 與 `HotSyncRunner.run` 憑各自獨立 `fqn` 100% 精準對號繼承自身舊向量（零跨類別錯配），**`computed_vectors = 0`**，全程耗時 `< 8 ms`：

```bash
yscb kdb index
```

```text
[knowledge-db] Index Synced (gen=19): updated_files=1 deleted_files=0 symbols=1428 vectors(reused=6, computed=0) docs(managed=49, unmanaged=24) (6.8ms)
```

## 4. 場景 `S04`：雙源領域詞典 CRUD、攔截 `DN/DR` 與雙向同義詞 `0 ms` 反向展開

### ① 攔截誤將 `DN-XX` / `DR-XX` 塞入領域詞典

```bash
yscb kdb lexicon add DN-12 -d "Windows 句柄釋放注意事項"
# stderr -> [knowledge-db] 詞典拒絕收錄編號紀錄 'DN-12'：工程防坑妥協請直接寫入源碼 Docstring 或 DESIGN_NOTES.md；計畫局部決策請留存於計畫目錄。 (exit_code=1)
```

### ② 單鍵定義、雙向反向展開與 `0 ms` 免重建跨語彙召回

```bash
# 1. 以英文縮寫或中文主詞新增專案詞條至 Git 版控之 storage://knowledge-db/lexicon.json
yscb kdb lexicon add "DFSQueueSwap" \
  -d "Core 2.0 事件排空迴圈在單步結束時以 O(1) 交換雙佇列並凍結批次投遞之無鎖設計。" \
  --synonyms "雙緩衝凍結交換,double_buffer_swap" \
  --related "EventBus,emit_imm"

# 2. Agent 於讀碼中途以同義詞「雙緩衝凍結交換」反向查詢 means 亦能直接命中主詞條
yscb kdb means "雙緩衝凍結交換"
```

```text
=== DFSQueueSwap [project] ===
  定義: Core 2.0 事件排空迴圈在單步結束時以 O(1) 交換雙佇列並凍結批次投遞之無鎖設計。
  同義詞 (0.6x 雙向): 雙緩衝凍結交換, double_buffer_swap
  關聯詞 (0.25x): EventBus, emit_imm
```

- **雙向對稱零重建即時生效**：無須執行 `yscb kdb index`，緊接著搜尋同義詞 `yscb kdb search "雙緩衝凍結交換" --lexical-only` 時，雙向同義詞反向索引自動展開主鍵 `DFSQueueSwap`（`0.6x`）、同群 `double_buffer_swap`（`0.6x`）與關聯詞 `EventBus`（`0.25x`，套用 Max-Weight Retention），瞬間召回純英文命名的底層實作。

## 5. 場景 `S05`：零目錄假設文檔雙表分流（含 BOM/CRLF 防護）與 `D1`～`D4` 零誤報檢核

納管空間內同時存在以下 4 份 `.md` 檔案（散落於不同目錄，不依賴 `docs/` 路徑硬編碼）：

1. `yscb/source/knowledge-db/assets/skills/knowledge-db/SKILL.md`：頂部具 `---` Frontmatter，但鍵為 `name` 與 `description` $\to$ 自動歸入 **`unmanaged_docs`**（`frontmatter_kind="other"`），**零報錯**。
2. `plans/roadmap/TODO.md`：無 Frontmatter $\to$ 自動歸入 **`unmanaged_docs`**（`frontmatter_kind="none"`），**零報錯**。
3. `notes/search_draft.md`（Windows UTF-8 BOM + `\r\n` 換行）：頂部寫了 `source_paths: ["src/search.py"]` 卻漏寫必填 `doc_type` 與 `status` $\to$ 剝離 BOM 與正規化換行後精準命中託管簽章鍵 `source_paths`，**強制留於 `managed_docs`** 並報 `D1_HEADER_SCHEMA` 錯誤（絕不因 BOM/CRLF 滑入未託管表逃檢）。
4. `docs/knowledge-db/README.md`：`status: "active"`，`source_paths` 顯式單檔綁定 `yscb/source/knowledge-db/knowledge_db/engine.py` 與已退役刪除的 `yscb/source/file-space/manager.py`；正文含教學範例反引號 `` `PIDController` ``、標準庫 `` `os.cpu_count()` ``、GFM 斷錨連結 `[檢索細節](./retrieval.md#old-removed-heading)`，以及顯式綁定單檔內自有類別已移除方法反引號 `` `KnowledgeEngine.callers` ``。

執行 `yscb kdb docs check` 時直接讀取預存之 `doc_refs_json` 與 L1 符號表秒級完成檢核（`PIDController` 與 `os.cpu_count()` 完全零誤報）：

```bash
yscb kdb docs check
```

```text
[knowledge-db] 文檔一致性檢核 (gen=19, 已檢核託管文檔=2, 未託管略過=2, errors=3, warns=1)
  [ERROR] notes/search_draft.md:L1 (D1_HEADER_SCHEMA) 託管文檔 Header 缺少必填欄位: doc_type, status
    Hint: 請於頂部 YAML Frontmatter 補齊 doc_type 與 status (draft | active | deprecated | archived)。
  [ERROR] docs/knowledge-db/README.md:L6 (D2_SOURCE_PATH_MISSING) source_paths 綁定路徑不存在: 'yscb/source/file-space/manager.py'
    Hint: 目標源碼已搬移或退役，請更新或移除該筆 source_paths 綁定。
  [ERROR] docs/knowledge-db/README.md:L88 (D3_BROKEN_LINK_OR_ANCHOR) 相對連結標題錨點不存在: './retrieval.md#old-removed-heading'
    Hint: 請核對 'docs/knowledge-db/retrieval.md' 現有章節 GFM Slug 並更新 #anchor。
  [WARN] docs/knowledge-db/README.md:L114 (D4_STALE_MEMBER_REF) source_paths 綁定型別 'KnowledgeEngine' 下已不存在成員 'callers'
    Hint: 若該方法已遷移至 'yscb ast callers'，請同步更新文檔正文描述。
```

## 6. 場景 `S06`：`aw 2.0` 空間表巨集展開、`kdb.sync_docs` 簽章與母子計畫防偽重驗零死鎖

### ① `aw compile` Stage 2 自動展開 `@{kdb.spaces_table}()`

當執行 `yscb aw compile` 物化技能包時，`knowledge-db/references/registered-spaces.md` 內的 `@{kdb.spaces_table}()` 觸發 `knowledge-db.macro_spaces_table` `@task`，渲染當前工作區已註冊且 `weight > 0` 之有效空間清冊：

```markdown
| 空間代號 (`space_id`) | 檢索權重 (`weight`) | 空間定位說明 |
| :--- | :---: | :--- |
| `/docs` | `1.20` | 系統架構與模組知識庫手冊（高優先級現況 SSOT） |
| `project/module_source` | `1.00` | 專案核心模組與業務原始碼 |
| `/plans` | `0.85` | 活躍研發計畫與演進路線圖（預設排除歷史封存歸檔區） |
```

### ② `code.full` 尾段 `kdb.sync_docs`（`code.P06 -> kdb.sync_docs -> code.P07`）停駐提醒、CLI 簽章與後續 `sub_02` 防偽重驗零死鎖

母傘計畫 `2026_12_21_1600_kdb_v2` 下的子案 `sub_01_lexicon_cli` 採用 `code.full` 工作流（透過頂層 `wires` 自動接線 `code.P06 -> kdb.sync_docs -> code.P07`，`code.P07` 維持標準結案終點）：

1. **16:40 — `sub_01` 完成 `code.P06` 驗收簽核後首跑 `plan check`（首次抵達平穩停駐提醒）**：
   - 此時 `sub_01` 之 `kdb.sync_docs` 在 `changelog.md` 狀態仍為 `pending`，工作區 `ast_generation = 25`、`last_docs_check_gen = 19`。
   - 執行 `yscb aw plan check`：`code.P06` 過關轉 `[x]`，貪婪推進探測 `kdb.sync_docs` 見 `state != "passed"` 且 `19 < 25`，回傳 **`IN_PROGRESS`**（`status_label="WAITING_DOCS_SYNC"` + `INFO` `PlanGateIssue`，`EXIT 0`），平穩停駐於 `[/] kdb.sync_docs` 並投影完整文檔與詞典同步指引。
2. **16:43 — Agent 整理文檔並實機執行 `yscb kdb docs check` 簽章過關並進入 `code.P07`**：
   - Agent 更新 `docs/knowledge-db/README.md`（`ast_generation` 推進至 `26`），執行全範圍 CLI 檢查簽章後再跑 `plan check`：

```bash
yscb kdb docs check
# stdout -> [knowledge-db] 文檔一致性檢核 (gen=26, 已檢核託管文檔=49, 未託管略過=24, errors=0, warns=0) [stamped last_docs_check_gen]
yscb aw plan check
# stdout -> [PASS] sub_01_lexicon_cli: Step advanced.
# stdout ->   Passed: kdb.sync_docs  |  Frontier: code.P07
```

3. **17:30 — 推進兄弟子案 `sub_02` 與母傘 `plan archive` 防偽重驗（零退回死鎖）**：
   - 後續開發 `sub_02` 修改其他檔案使全域 `ast_generation` 推進至 `34`。當母傘執行終局 `yscb aw plan archive` 對 `sub_01` 所有已 `[x]` 步階執行防偽重驗時，`gate_sync_docs` 先確認全倉託管文檔 `report.error_count == 0`，再見 `req.ledger_steps` 中 `sub_01` 之 `kdb.sync_docs` 已為 `state == "passed"`，直接回傳 **`PASS`**（唯有當 `sub_02` 實際弄壞某篇託管文檔連結導致 `error_count > 0` 時才會回傳 `FAIL` 攔截），徹底消除全域世代增長造成的假性降級死鎖。
