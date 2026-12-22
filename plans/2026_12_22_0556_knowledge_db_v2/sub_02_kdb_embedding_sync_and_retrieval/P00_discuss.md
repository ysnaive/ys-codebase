# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_02_kdb_embedding_sync_and_retrieval  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：於 `core_v2/yscb/source/knowledge-db/knowledge_db/` 實作 `embedding/`、`sync/`、`retrieval/` 與 `formatter/` 四大引擎子系統。
- **核心目標**：打通 FastEmbed ONNX 離線推論與 10 符號探針、純 `AST 2.0` 下游 L1+L0 分塊兩段同步與心跳 TTL 容差、`0.5/0.5` RRF 混合檢索（含 `[GUARD]` 與 `DN-32` 完整度降級），以及三級視圖＋斷崖＋階梯衰減＋雙重去重渲染層。
- **既有組件復用與查重 (Reuse Discovery)**：直接復用 `sub_01` 之 `lexical/`、`lexicon/`、`store/`，並依 `ScopedVfs`、`SpaceClient` 與 `yscb.ast.sdk` 呼叫上游。
- **邊界排除 (Explicitly Excluded)**：本子計畫不實作 `governance/` D1~D4 檢核（僅於 `sync/` 透過純函式回呼接口寫入文檔雙表）、`module_entry.py` 及測試集。
- **架構影響範圍**：僅新建 `knowledge_db/{embedding,sync,retrieval,formatter}/`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** 全面採用 `ScopedVfs.try_get_physical_path()` 提供 FastEmbed `cache_dir`，以 `warnings` 取代 `os.environ` 靜音 Windows Symlink 警告，並保留壞 `.onnx` 負快取與 `_preprocess_text()` + `docstring[:400]`。
- **[P00:DR-02]** 跨進程 Stage 2 忙碌偵測採 15 秒心跳 TTL（`stage2_heartbeat_ms`）＋ `ctx.has_foreground_waiters()` 讓位，零 `os.kill(pid, 0)`；凡存在向量缺口一律依 `DN-32` 整趟降級純 BM25。
- **[P00:DR-03]** 雙重 `UniversalRedundancyFilter` 同時涵蓋切片內淨化（SPDX/重疊 docstring/heading/多餘空行）與同檔父子重疊區間去重。

---

## 3. 開放議題與確認紀錄

- 均已於 `kdb.md` v2.2 確認鎖定。
