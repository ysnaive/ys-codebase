"""Dev 2.0 Auto-Contract 2.0 內建動態契約測試套件。

職責邊界：於隔離 Worker 沙盒中驗證受測 `@build` 模組之已安裝 `manifest.json` v2、
編譯靜態契約檔 (`tasks.index.json` / `config.schema.json` / `contributes/_schema.json`)、
`YscbClient.local` 零 `ResourceWarning` 載入／關閉，以及公開 CLI `--help` 無錯渲染。
"""

from __future__ import annotations

import gc
import json
from pathlib import Path
import warnings

from .fixtures import WorkspaceTestFixture
from .requirements import contract_test


@contract_test
class AutoContractTestCase(WorkspaceTestFixture):
    """針對受測模組沙盒安裝態執行之 Auto-Contract 2.0 契約檢查套件。"""

    def _installed_module_dir(self) -> Path:
        return self.sandbox.yscb_root / ".modules" / self._worker_ctx.target_module

    def test_manifest_v2_installed(self) -> None:
        """驗證受測模組之 `manifest.json` 已安裝於沙盒 `.modules/<mod>/` 且為合法 v2 契約。"""
        mod_id = self._worker_ctx.target_module
        mf_path = self._installed_module_dir() / "manifest.json"
        self.assertTrue(mf_path.is_file(), f"Installed manifest.json missing at '{mf_path}'")
        raw = json.loads(mf_path.read_text(encoding="utf-8"))
        self.assertIsInstance(raw, dict, "manifest.json root must be a JSON object")
        self.assertEqual(raw.get("schema_version", 2), 2, "manifest.json must declare schema_version=2")
        self.assertEqual(raw.get("id"), mod_id, f"manifest.json id mismatch: expected {mod_id!r}")
        self.assertIsInstance(raw.get("version"), str, "manifest.json version must be a string")

    def test_compiled_contracts_valid_json(self) -> None:
        """驗證 `@build` 產出之 `tasks.index.json` 與可選 Schema JSON 皆為合法嚴格 JSON 物件。"""
        mod_dir = self._installed_module_dir()
        tasks_idx = mod_dir / "tasks.index.json"
        self.assertTrue(tasks_idx.is_file(), f"Compiled tasks.index.json missing at '{tasks_idx}'")
        parsed_idx = json.loads(tasks_idx.read_text(encoding="utf-8"))
        self.assertIsInstance(parsed_idx, dict, "tasks.index.json root must be a JSON object")
        self.assertIsInstance(parsed_idx.get("tasks"), list, "tasks.index.json must contain a 'tasks' list")
        for opt_rel in ("config.schema.json", "contributes/_schema.json"):
            opt_path = mod_dir / opt_rel
            if opt_path.is_file():
                opt_doc = json.loads(opt_path.read_text(encoding="utf-8"))
                self.assertIsInstance(opt_doc, dict, f"{opt_rel} root must be a JSON object")

    def test_client_local_load_and_close_clean(self) -> None:
        """驗證 `YscbClient.local` 載入沙盒與關閉全程零 `ResourceWarning`。"""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            cli = self.client()
            cli.close()
            gc.collect()
        res_warns = [w for w in caught if issubclass(w.category, ResourceWarning)]
        self.assertEqual(
            res_warns,
            [],
            f"YscbClient.local lifecycle leaked ResourceWarning(s): {[str(w.message) for w in res_warns]}",
        )

    def test_public_cli_help_renders(self) -> None:
        """驗證沙盒 `yscb --help`（及非 `core` 模組之 `yscb <mod> --help`）可無錯渲染。"""
        yscb_script = self.sandbox.host_dir / "yscb.py"
        if not yscb_script.is_file():
            self.skipTest("Host yscb.py launcher not present in sandbox")
        root_res = self.run_cli(("--help",), timeout_sec=30.0)
        self.assert_cli_ok(root_res, msg="Root 'yscb --help' failed")
        mod_id = self._worker_ctx.target_module
        if mod_id != "core":
            tasks_idx = self._installed_module_dir() / "tasks.index.json"
            if tasks_idx.is_file():
                idx_doc = json.loads(tasks_idx.read_text(encoding="utf-8"))
                tasks_list = idx_doc.get("tasks", []) if isinstance(idx_doc, dict) else []
                has_cli = any(
                    isinstance(item, dict) and item.get("exposure") == "cli_and_sdk"
                    for item in tasks_list
                )
                if has_cli:
                    mod_res = self.run_cli((mod_id, "--help"), timeout_sec=30.0)
                    self.assert_cli_ok(mod_res, msg=f"Module 'yscb {mod_id} --help' failed")
