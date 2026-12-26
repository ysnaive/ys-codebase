# Wave 7 盲眼三路審計候選彙整 (Candidates for Devil's Advocate Review)

- **基線 Commit**：`e1e14119`（`poc/wave6_after.json`）
- **審計來源**：3 路獨立盲眼唯讀子代理（效能 `7d256559`、BUG `377db8b4`、潔淨度 `b8d243eb`）
- **候選總數**：15 項（效能 2 項、BUG 5 項、潔淨度 8 項；另 1 項潛在 Exit B 觀察：AST 2-thread 平行解析受限 `FORBIDDEN_UNMANAGED_THREAD`）

---

## A. 效能候選 (2 項)

### `W7-P1` — `core/foundation/codec.py`: `_ActiveCodecMemo` 補齊 `dc_plans` 消除循環型 `@dataclass`（`SymbolNode`）每實例重編譯計畫
- **座標**：`yscb/source/core/core/foundation/codec.py:182-190, 1437-1461, 1680-1695, 2184-2201`
- **實證**：`SymbolNode`（遞迴 `children: tuple[SymbolNode, ...]`）因 `_is_dc_cyclic == True` 不寫入全域 `cache.dc_meta`；`_get_dc_codec_plan` 僅查全域 `cache.dc_plans`（受 `if dc_cls in cache.dc_meta:` 閘門保護），導致單次 `kdb docs check` 命中 0 次、重算 `_DcCodecPlan` **1,852 次**（Host 926 + Worker 926）。5-run A/B：`105.4ms -> 26.1ms`（**4.0× / 淨省 79.3ms**，預估 `09_kdb_docs_check_warm` `-13.6%~-15.5%`）。
- **改法**：於 `_ActiveCodecMemo` 補齊 `dc_plans: Optional[dict[type[object], _DcCodecPlan]] = None`，於 `_decode_by_type` / `_encode_by_type` 對稱建置與清空；`_get_dc_codec_plan` 先查並寫入 `cache.active.dc_plans`，同時保留既有全域 `WeakKeyDictionary` 閘門不變。

### `W7-P2` — `yscb.py::_delegate_to_microkernel`: `--help`/`-h` 經既有 `core.surface.cli` PEP 562 公開門面直通渲染，免預載 `entrypoint.py` 等 12 支模組
- **座標**：`yscb.py:2086-2164`（已於 `_BOOT_DELEGATE_FNS` 白名單）、`core/surface/cli/__init__.py:60-155`（已於 `_ALLOWED_PEP562_FACADE_INITS`）
- **實證**：目前 `yscb.py --help` 匯入 `entrypoint.py` 連帶載入 12 支非必要核心模組（`rpc`, `wire`, `lock`, `config.{infill,manifest,matrix}`, `cli.{approval,fast_session,progress}` 等，+68.2ms）。5-run A/B：`283.8ms -> 207.6ms`（**-26.9% / -76.3ms**；預估 `01_launcher_help_cold` `-22%~-27%`）。
- **改法**：當 `argv` 為空或 `--` 前含 `-h`/`--help` 且不含 `--approve`/`--approve=`/`--profile`/`--profile-mem` 時，僅自 `core.surface.cli` 既有 `__all__` 延遲匯入 `HelpRenderer`/`WorkspaceTasksIndexCache`/`resolve_cli_invocation` 等並配合 `_read_boot_security_state` 直接渲染；缺 `core` 索引或非 `HELP` 路由或拋錯時無縫回落原 `entrypoint.main`。

---

## B. BUG 候選 (5 項)

### `W7-BUG-01` [P1] — `ast`: `config_changed=True` 搭配顯式 `req.spaces` 僅局部重建卻烙印全域 `ast_config_hash`
- **座標**：`yscb/source/ast/ast_engine/sync_engine.py:440-443, 580, 707-713, 760`
- **缺陷**：組態漂移（`config_changed=True`）時若由 `ast sync -s /code` 或唯讀查詢 `ast find -s /code` 觸發，第 442 行未展開 `target_spaces = configured_spaces`、第 708 行僅清 `req.spaces`，第 760 行卻無條件寫入全域 `ast_config_hash`，導致其餘空間永久髒舊或已移除空間孤兒殘留。
- **修法**：L442 改 `if config_changed: target_spaces = configured_spaces`；L580 納入 `config_changed`；L708 改 `if req.spaces and not config_changed:` 強制全量 `DELETE FROM files`。

### `W7-BUG-02` [P1] — `knowledge-db`: `docs_check` 全倉零錯誤寫入水位線後，固定回傳 `watermark_stamped=False`
- **座標**：`yscb/source/knowledge-db/module_entry.py:497-520`（契約：`sdk.py:242-258`、`docs/knowledge-db/governance.md` §3）
- **缺陷**：`module_entry.py:502` 傳 `stamp_watermark=False` 給 `run_docs_check`，自行於 L508-517 呼叫 `repo.stamp_docs_check_gen(...)` 後直接 `return report`，未更新 `report.watermark_stamped = True`，導致所有 CLI/JSON/SDK 呼叫端永遠拿到 `False` 且 `render_text()` 永遠漏印 `[stamped last_docs_check_gen]`。
- **修法**：呼叫 `repo.stamp_docs_check_gen(...)` 成功後以 `dataclasses.replace(report, watermark_stamped=True)` 回傳。

### `W7-BUG-03` [P2] — `core`: `EnvTaskGroup.env_repair` 裸用 `os.scandir()` 於 `any(...)` 短路洩漏 FD 並觸發 `ResourceWarning`
- **座標**：`yscb/source/core/core/surface/bootstrap/system_groups.py:1191-1200`
- **缺陷**：`any(... for ent in os.scandir(str(w_cand)))` 命中首個 `.whl` 短路時未關閉 `ScandirIterator`，於 `-W error::ResourceWarning` 下觸發 `ResourceWarning: unclosed scandir iterator`。
- **修法**：以 `with os.scandir(str(w_cand)) as w_it:` 包覆。

### `W7-BUG-04` [P2] — `agents-workflow`: `build_standalone_macro_context` 忽略 `skill_prefix`/`skill_postfix`
- **座標**：`yscb/source/agents-workflow/agents_workflow/packaging_cli.py:72-92`
- **缺陷**：L77 寫死 `eff_names = {sid: sid for sid in all_skills}` 未呼叫 `resolve_effective_skill_names`，導致獨立呼叫 `macro_skill` / `macro_path` 結果與 `compiler.py` 不一致。
- **修法**：改呼叫 `resolve_effective_skill_names({sid: spec.apply_affix for sid, spec in state.skills.items()}, prefix=aw_cfg.skill_prefix, postfix=aw_cfg.skill_postfix)`。

### `W7-BUG-05` [P2] — `agents-workflow`: `run_aw_list` 對 `standards`/`templates` 硬編碼 `.md`/`.tmpl.md` 與編譯器檔名規則不一致
- **座標**：`yscb/source/agents-workflow/agents_workflow/packaging_cli.py:242-251`（對照 `compiler.py:864-878`）
- **缺陷**：L244/249 硬拼 `{k}.md` 與 `{k}.tmpl.md`，當鍵名已含後綴或與 `source.name` 不同時輸出錯誤／重疊後綴 URI（如 `MyGuide.md.md`）。
- **修法**：自 `.compiler` 匯入並改用 `_standard_output_name(k, v)` 與 `_template_output_name(k, v)`。

---

## C. 程式碼潔淨度候選 (8 項，全屬同模組內 Copy-Paste 去重)

- **`W7-H-01`** (`ast`): `ast_engine/engine.py:1049-1080` vs `slicer.py:27-36, 55-73` — 抽取 `matches_outline_filter_values` 於 `slicer.py` 共用，消除重複常數表與過濾函式（~30L）。
- **`W7-H-02`** (`agents-workflow`): `module_entry.py:156-167, 171-182, 199-210, 414-426, 430-442` — 抽取 `_compile_cache_scope`（保留內部延遲匯入）與 `_rematerialize_on_event`，合併 5 處快取樣板與兩支逐字相同事件處理器（~40L）。
- **`W7-H-03`** (`core`): `surface/bootstrap/lazy_sessions.py:237-254` vs `450-467` — 同檔抽取 `_try_reuse_active_peer_dispatcher` 消除 17L 活躍內核複用守門重複。
- **`W7-H-04`** (`core`): `metadata/contributes/surface_helpers.py:527-542` vs `553-568` — 同函式內抽取閉包 `_violates_space_uri_boundary` 消除 15L 重複。
- **`W7-H-05`** (`knowledge-db`): `governance/checker.py:188-197` (`_parse_json_str_list`) vs `store/repository.py:44-53` (`_parse_json_tuple`) — 合併為內部共用 `parse_json_str_tuple`。
- **`W7-H-06`** (`core`): `filesystem/vfs/provider.py:97-117` (`_unlink_with_retry`) vs `120-142` (`_rmdir_with_retry`) — 合併為同檔私有 `_remove_path_with_retry(raw_path, *, is_dir)`（保留 `ENOTEMPTY`/`EEXIST` 立即重拋）。
- **`W7-H-07`** (`ast`): `ast_engine/parsers/custom_parsers.py:448-461` vs `500-513` — 同函式內抽取 `_close_subckt(end_line)` 消除 14L `.subckt` 收束重複。
- **`W7-H-08`** (`ast`): `ast_engine/sync_engine.py:156-168` vs `177-189` — 同函式內抽取 `_populate_space_counts(sp_id)` 消除 13L SQL 計數重複。
