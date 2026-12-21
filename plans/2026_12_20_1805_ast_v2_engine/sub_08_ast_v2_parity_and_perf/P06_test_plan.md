# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：AST 2.0 完備性、v1 多語言平權與效能加固 (`sub_08_ast_v2_parity_and_perf`)  
> 建立日期：2026-12-21  
> 所屬主計畫：`2026_12_20_1805_ast_v2_engine`  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試 | 靜態憲法與 `dev check ast` 零警告零失敗 | NFR-02 | `python3 -O -B core_v2/yscb.py dev check ast` |
| **FT-02** | 整合測試 | L0 8 大修復（點路徑、Markdown 全段 `section` span + 無標題兜底、C++ `.h/.hpp` 原型與基底類、TS `private`/`#private`/`IMPLEMENTS`/`require`、Python `@staticmethod`/`self.field`/首行 docstring、區域屬性隔離、多行 `skeleton`、`ts.Query` 76.6× 加速） | FR-01, FR-02, FR-06, FR-07, NFR-01 | Real `tree_sitter` CST probes + `test_sdk_and_registry` / `test_l0_*` |
| **FT-03** | 整合測試 | L1 全部修復（`SchemaMigration(version=2)` `file_spaces` M:N、`since_gen`、`clean -s` 事件、真零讀他檔 `body_only` 保 `folded_groups`、`__file__` 遍歷、`-v internal`、`fn` 別名、裸選擇器多載切片、泛型 `<T>` 與 `ast_config_hash`） | FR-03, FR-04, FR-05, FR-06, FR-07, EC-01, EC-02, EC-03, EC-04 | `test_l1_store_and_linker` / `test_l1_queries_and_cli` / `test_e2e_scenarios_and_extensions` |
| **RT-01** | 實機狗食 | `core_v2/` 實機 `dev build ast` → `install ast@build --force` → v2 熱遷移既有 `index.db` → `ast sync --rebuild` / `callers "fn sync_index"` / `outline _meta/README.md` / `slice "_meta/README.md::4. 總遷移路線"` / `traverse ... -k imports` / `find -v internal` | FR-01~07 | `python3 -O -B core_v2/yscb.py ast ...` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `dev check ast`: `files=25, contract=ok, fails=0, warns=0` | 2026-12-21 |
| **FT-02** | `Passed` | 全套真實 `tree_sitter` CST/L0 探針全綠；500 格 Markdown inline 解析由 530.2ms 降至 6.9ms（76.6×） | 2026-12-21 |
| **FT-03** | `Passed` | L1 7/7、Auto-Contract 4/4、SDK 8/8、E2E 2/2 全綠；將於 `sub_09` 修復 `dev` 沙盒 `lib64` venv 後於 `core_v2/` 再跑一次全量 `dev test ast --all-scopes` | 2026-12-21 |
| **RT-01** | `Passed` | `core_v2/` 實機 `install ast@build` 無痛遷移 `index.db`、`sync --rebuild` 87 檔 / 2,086 符號 / 13,373 邊、`callers "fn sync_index"`、`outline`/`slice` Markdown 全段與 `__file__` `imports` 遍歷全綠 | 2026-12-21 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | Windows 原生 NTFS 環境執行 `dev build ast` → `install ast@build --force` → `dev test ast --all-scopes`（統一於 `sub_09 P06` 總驗收） | `[跳過/免測]` | 依開發者特別授權連續推進至 `sub_09` 統一進行 Windows 端實機總驗收 |
