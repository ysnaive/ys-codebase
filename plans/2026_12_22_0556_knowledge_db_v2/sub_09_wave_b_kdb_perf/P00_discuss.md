# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_09_wave_b_kdb_perf  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Performance  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依據 `sub_07` 調研報告（`R01_v1_v2_performance_pitfall_audit.md`）Wave B 規劃，全面攻堅 `knowledge-db` 2.0 於 3,000+ 檔 / 40,000+ 符號 / 200+ 託管文檔尺度下之檢索、同步、向量嵌入與文檔治理效能瓶頸（`KDB-P0-1..6`、`KDB-P1-1..5`、`KDB-P2-1..5`）。
- **核心目標**：
  1. **穩態搜尋 `<30ms`**：`sync_workspace` 入口補 $O(1)$ 水位快路徑（`space_gen`、`acked_ast_gen`、`cfg_hash` 一致直接返回，零 `list_files`／零 2,709 次 `resolve_uri`／零強制 `ast.sync`）；模組級 `(committed_gen, model_name)` 連續 L2-normalized `np.float32` 向量矩陣快取 + 移除冗餘 `np.linalg.norm` + `np.argpartition` Top-K + 僅對勝出 ID 水合完整列；延後 `file_uri_map` 解析至截斷後（$\le 15$ 檔，且 `simple` 視圖跳過）。
  2. **真 $O(1)$ 狀態與高效 Stage 1/2 寫入**：新增 `read_watermarks()`（`<0.1ms`）取代等待迴圈與查詢中 4~60× `read_summary()`；補 `idx_vectors_model` 索引與水位計數器讓 `read_summary()` 真 $O(1)$；`apply_stage1_delta` 與 `upsert_vectors_batch` 全面改用 `tx.executemany()`、全量重建跳過逐檔 purge 與單次預載向量重用表；串流讀檔釋放 `live_texts` 尖峰記憶體；Stage 2 讓位後自動續跑防永久降級 BM25，冷探針改精簡欄位 `limit=11`；numpy 向量化 `embed_texts` 與批次提交；`EmbeddingService._ensure_loaded_offline` 加 `RLock`。
  3. **高效 BM25、文檔治理與衛生**：正規化小寫欄位 + `file_ext` 索引解除 `lower()`/`LIKE` 失效、BM25 僅查計分欄並外提常數；`governance/checker.py` 批次化 `AST_QUERY_NODES_REF`（256 檔塊）與 `AST_TRAVERSE_EDGES_REF` + `_vfs_exists_safe` 快取 + `gate_sync_docs` `last_docs_check_gen` 快路徑；`tokenizer.py` `@lru_cache(16384)` + `isascii()`；`LexiconIndex` mtime 快取；`read_space_counts` 單次 `GROUP BY`；32 檔 mtime 行快取。
- **既有組件復用與查重 (Reuse Discovery)**：完全於 `core_v2/yscb/source/knowledge-db/` 原地優化與擴充既有子系統測試，0 新模組、0 公開 SDK DTO 破壞。
- **邊界排除 (Explicitly Excluded)**：不觸碰 `core`/`ast`/`aw`/`dev` 及 1.x 主線；維持 `dev check knowledge-db --strict` 0 fails / 0 warns 與全部既有測試語意不變。
- **架構影響範圍**：`core_v2/yscb/source/knowledge-db/**`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** 全面維持 `knowledge-db` 2.0 檢索排序公式（0.5/0.5 RRF k=60、四欄 BM25、`>=0.70` 餘弦門檻、DN-32 降級、`D1~D4` 確定性檢核）100% 語意等價。
- **[P00:DR-02]** 母傘授權連續 `/auto` 推進至 `sub_10 P06` 統一 Windows 驗收；本機完成 `dev check --strict` 與純邏輯／模擬壓測驗證。

---

## 3. 開放議題與確認紀錄

- 開發者已核准連續 `/auto /goal` 推進 `sub_08~sub_10`。
