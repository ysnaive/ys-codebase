"""Unit and integration tests for agents-workflow 2.0 macro compiler, 9 gates, releaser, and dev validator."""

from __future__ import annotations

import json

from core.surface.sdk import Empty, TaskRef
from core.surface.sdk.advanced import TaskId
from dev.testing import (
    LogicalTestFixture,
    TestRequirement,
    WorkspaceTestFixture,
    assert_outcome_ok,
    e2e_test,
    requires,
    test_timeout,
)
from yscb.agents_workflow.sdk import MacroParamSpec, MacroSpec

from agents_workflow.dev_validator import DevCheckValidatorInput, DevCheckValidatorOutput
from agents_workflow.macro_parser import parse_macro_invocations
from agents_workflow.packaging_cli import (
    CompileCliInput,
    CompileCliOutput,
    ReleaseCliInput,
    TargetListOutput,
    TargetMutateInput,
)
from agents_workflow.releaser import ReleaseReport


class TestMacroParserLogic(LogicalTestFixture):
    """Pure lexer/parser tests for @{fn}(...), nested spans, standalone swallowing, and error guards."""

    def test_nested_literal_ignore_and_if_branches(self) -> None:
        specs = {
            "ignore": MacroSpec(task=TaskId("agents-workflow.macro_ignore"), kind="span", stage="stage1", parse_inner=False),
            "literal": MacroSpec(task=TaskId("agents-workflow.macro_literal"), kind="span", stage="stage2", parse_inner=False),
            "if": MacroSpec(
                task=TaskId("agents-workflow.macro_if"),
                kind="span",
                stage="stage2",
                parse_inner=True,
                params=(MacroParamSpec("target", "str", False, ""),),
            ),
            "skill": MacroSpec(
                task=TaskId("agents-workflow.macro_skill"),
                kind="call",
                stage="stage2",
                params=(MacroParamSpec("id", "str", True),),
            ),
        }
        src = (
            "# Title\n"
            "@{ignore.begin}()\n"
            "hidden note\n"
            "@{ignore.end}()\n"
            "@{literal.begin}()\n"
            "nested @{literal.begin}()@{skill}(\"auto\")@{literal.end}()\n"
            "@{literal.end}()\n"
            "@{if.begin}(target=\"claude\")\n"
            "A\n"
            "@{if.elif}(target=\"codex\")\n"
            "B\n"
            "@{if.else}()\n"
            "C\n"
            "@{if.end}()\n"
        )
        s1_invs, s1_diags = parse_macro_invocations(src, specs, stage="stage1")
        self.assertEqual(s1_diags, ())
        self.assertEqual([i.macro_name for i in s1_invs], ["ignore"])
        self.assertTrue(s1_invs[0].is_standalone)

        s2_invs, s2_diags = parse_macro_invocations(src, specs, stage="stage2")
        self.assertEqual(s2_diags, ())
        self.assertEqual([i.macro_name for i in s2_invs], ["literal", "if"])
        self.assertIn("@{literal.begin}()@{skill}(\"auto\")@{literal.end}()", s2_invs[0].branches[0].raw_body)
        self.assertEqual([b.clause for b in s2_invs[1].branches], ["begin", "elif", "else"])
        self.assertEqual(s2_invs[1].branches[1].raw_body, "B\n")

    def test_parser_rejects_missing_parens_unclosed_and_type_mismatch(self) -> None:
        specs = {
            "skill": MacroSpec(
                task=TaskId("agents-workflow.macro_skill"),
                kind="call",
                stage="stage2",
                params=(MacroParamSpec("id", "str", True),),
            ),
            "if": MacroSpec(task=TaskId("agents-workflow.macro_if"), kind="span", stage="stage2", parse_inner=True),
        }
        _invs, diags1 = parse_macro_invocations("bad @{skill} bare", specs, stage="stage2")
        self.assertTrue(any("parentheses" in d.message for d in diags1))
        _invs2, diags2 = parse_macro_invocations("@{skill}(123)", specs, stage="stage2")
        self.assertTrue(any("expects str" in d.message for d in diags2))
        _invs3, diags3 = parse_macro_invocations("@{if.begin}()\nbody", specs, stage="stage2")
        self.assertTrue(any("Unclosed span" in d.message for d in diags3))
        _invs4, diags4 = parse_macro_invocations("@{if.else}()", specs, stage="stage2")
        self.assertTrue(any("without a matching" in d.message for d in diags4))

    def test_donor_overlay_equivalence_verifier(self) -> None:
        """Verify W3-P2 donor equivalence catches SKILL.md edits, binary edits, and new references/ files."""
        from core.surface.sdk import SemanticUri
        from agents_workflow._vfs_cache import CompileDependencyRecorder
        from agents_workflow.compiler import (
            DonorCompileOverlay,
            _verify_donor_source_matches_module_deps,
        )

        class _MemVfs:
            def __init__(self, texts: dict[str, str], blobs: dict[str, bytes], dirs: dict[str, tuple[str, ...]]) -> None:
                self._texts = texts
                self._blobs = blobs
                self._dirs = dirs

            def read_text(self, uri: SemanticUri) -> str:
                key = str(uri)
                if key not in self._texts:
                    raise FileNotFoundError(key)
                return self._texts[key]

            def read_bytes(self, uri: SemanticUri) -> bytes:
                key = str(uri)
                if key not in self._blobs:
                    raise FileNotFoundError(key)
                return self._blobs[key]

            def exists(self, uri: SemanticUri) -> bool:
                key = str(uri)
                return key in self._texts or key in self._blobs or key in self._dirs

            def iter_entries(self, uri: SemanticUri, *, recursive: bool = False) -> tuple[SemanticUri, ...]:
                _ = recursive
                key = str(uri)
                if key not in self._dirs:
                    raise FileNotFoundError(key)
                return tuple(uri.join(rel) for rel in self._dirs[key])

        class _Ctx:
            def __init__(self, vfs: _MemVfs) -> None:
                self.vfs = vfs

        overlay = DonorCompileOverlay(
            module_id="demo",
            source_root_uri="module.source://demo",
            raw_contributes={},
            donor_tasks_index={},
        )
        deps = CompileDependencyRecorder(
            module_text_reads={
                "demo/skills/s1/SKILL.md": "# v1\n",
                "demo/tasks.index.json": "{\"tasks\": []}",
                "other/skills/x/SKILL.md": "# unrelated\n",
            },
            module_bytes_reads={"demo/skills/s1/assets/logo.bin": b"\x01\x02"},
            module_exists_probes={"demo/manifest.json": True, "demo/tasks.index.json": True},
            module_dir_entries={("demo/skills/s1/references", False): None},
        )
        base_texts = {"module.source://demo/skills/s1/SKILL.md": "# v1\n", "module.source://demo/manifest.json": "{}"}
        base_blobs = {"module.source://demo/skills/s1/assets/logo.bin": b"\x01\x02"}
        base_dirs: dict[str, tuple[str, ...]] = {}
        self.assertTrue(_verify_donor_source_matches_module_deps(_Ctx(_MemVfs(base_texts, base_blobs, base_dirs)), overlay, deps))

        # Edited SKILL.md must invalidate equivalence
        edited_texts = dict(base_texts, **{"module.source://demo/skills/s1/SKILL.md": "# v2\n"})
        self.assertFalse(_verify_donor_source_matches_module_deps(_Ctx(_MemVfs(edited_texts, base_blobs, base_dirs)), overlay, deps))

        # Edited binary asset must invalidate equivalence
        edited_blobs = {"module.source://demo/skills/s1/assets/logo.bin": b"\x01\x03"}
        self.assertFalse(_verify_donor_source_matches_module_deps(_Ctx(_MemVfs(base_texts, edited_blobs, base_dirs)), overlay, deps))

        # Newly created references/ directory with a file must invalidate equivalence
        added_dirs = {"module.source://demo/skills/s1/references": ("new_ref.md",)}
        self.assertFalse(_verify_donor_source_matches_module_deps(_Ctx(_MemVfs(base_texts, base_blobs, added_dirs)), overlay, deps))

        # Verify _is_donor_metadata_equivalent handles MappingProxyType/tuple tasks_index and multi-module insert ordering
        from types import MappingProxyType
        from yscb.agents_workflow.sdk import InsertSpec
        from agents_workflow.compiler import _LoadedPackagingState, _is_donor_metadata_equivalent

        raw_ctb = {
            "inserts": [{"token": "T1", "mode": "below", "const": "demo-line"}],
        }
        raw_ti = {"tasks": [{"task_id": "demo.run", "cli": ["run"]}]}
        frozen_ti = MappingProxyType({"tasks": (MappingProxyType({"task_id": "demo.run", "cli": ("run",)}),)})
        meta_texts = {
            "module://demo/contributes/agents-workflow.json": json.dumps(raw_ctb),
            "module://demo/tasks.index.json": json.dumps(raw_ti),
        }
        base_state = _LoadedPackagingState(
            skills={},
            standards={},
            templates={},
            tokens={},
            inserts=(
                InsertSpec(token="T1", mode="below", const="demo-line"),
                InsertSpec(token="T1", mode="below", const="other-line"),
            ),
            insert_owners=("demo", "other"),
            macros={},
            targets={},
        )
        eq_overlay = DonorCompileOverlay(
            module_id="demo",
            source_root_uri="module.source://demo",
            raw_contributes=raw_ctb,
            donor_tasks_index=frozen_ti,
        )
        self.assertTrue(_is_donor_metadata_equivalent(_Ctx(_MemVfs(meta_texts, {}, {})), base_state, eq_overlay))
        changed_ti = MappingProxyType({"tasks": (MappingProxyType({"task_id": "demo.other", "cli": ("other",)}),)})
        diff_overlay = DonorCompileOverlay(
            module_id="demo",
            source_root_uri="module.source://demo",
            raw_contributes=raw_ctb,
            donor_tasks_index=changed_ti,
        )
        self.assertFalse(_is_donor_metadata_equivalent(_Ctx(_MemVfs(meta_texts, {}, {})), base_state, diff_overlay))

    def test_validate_donor_workflow_strips_sole_owned_steps_preserves_merged_workflows(self) -> None:
        """Verify W4-BUG-04 strips solely-owned installed steps but preserves multi-contributor workflows."""
        from yscb.agents_workflow.sdk import StepSpec, WorkflowSpec
        from agents_workflow.dev_validator import DevCheckFinding, _validate_donor_workflow_contributes

        class _Origin:
            def __init__(self, owner: str, contributors: tuple[str, ...]) -> None:
                self.final_owner = owner
                self.contributors = contributors

        class _Prov:
            def __init__(self, origins: dict[str, _Origin]) -> None:
                self._origins = origins

            def origin_for(self, ptr: str) -> object:
                return self._origins.get(ptr)

        class _Agg:
            def __init__(self) -> None:
                self._pts: dict[str, object] = {
                    "steps": {
                        "demo.old-step": StepSpec(title="Old", summary="Removed in source"),
                        "demo.keep": StepSpec(title="Keep", summary="Kept"),
                        "base.init": StepSpec(title="Base", summary="Upstream"),
                    },
                    "workflows": {
                        "demo.wf": WorkflowSpec(title="Demo WF", summary="", chain=("demo.old-step",)),
                        "base.shared": WorkflowSpec(title="Shared", summary="", chain=("base.init",)),
                    },
                    "wires": (),
                }
                self.provenance = _Prov(
                    {
                        "/steps/demo.old-step": _Origin("demo", ("demo",)),
                        "/steps/demo.keep": _Origin("demo", ("demo",)),
                        "/steps/base.init": _Origin("base", ("base",)),
                        "/workflows/demo.wf": _Origin("demo", ("demo",)),
                        "/workflows/base.shared": _Origin("demo", ("base", "demo")),
                    }
                )

            def has_point(self, name: str) -> bool:
                return name in self._pts

            def decode_point(self, name: str, _tp: object) -> object:
                return self._pts[name]

        class _Ctx:
            def load_contributes(self) -> _Agg:
                return _Agg()

        # Donor deleted demo.old-step but forgot to update demo.wf chain -> MUST FAIL
        findings: list[DevCheckFinding] = []
        _validate_donor_workflow_contributes(
            _Ctx(),
            "demo",
            {
                "steps": {"demo.keep": {"title": "Keep", "summary": "Kept"}},
                "workflows": {"demo.wf": {"title": "Demo WF", "chain": ["demo.old-step"]}},
            },
            findings,
        )
        self.assertTrue(any(f.rule_id == "AW_WORKFLOW_INVALID" and "demo.old-step" in f.message for f in findings))

        # Donor extends base.shared (multi-contributor) without re-declaring base.init -> MUST PASS
        findings_ok: list[DevCheckFinding] = []
        _validate_donor_workflow_contributes(
            _Ctx(),
            "demo",
            {
                "steps": {"demo.keep": {"title": "Keep", "summary": "Kept"}},
                "workflows": {"base.shared": {"title": "Shared", "chain": ["demo.keep"]}},
            },
            findings_ok,
        )
        self.assertEqual(findings_ok, [])

    def test_w5_model_env_label_and_macro_path_donor_remap(self) -> None:
        """Verify W5-BUG-02 (YSCB_AGENT_MODEL) and W5-BUG-03 (eval_macro_path donor_uri_remap)."""
        from core.surface.sdk import SemanticUri
        from yscb.agents_workflow.sdk import AwConfig, MacroCallItem, MacroEvalRequest
        from agents_workflow.builtins_macros import BuiltinMacroContext, eval_macro_path
        from agents_workflow.plan_engine import _resolve_model_label

        class _EnvCtx:
            def __init__(self, env: dict[str, str]) -> None:
                self.caller_env = env

        self.assertEqual(_resolve_model_label(_EnvCtx({"YSCB_AGENT_MODEL": "Gemini-Test"}), None), "Gemini-Test")  # type: ignore[arg-type]
        self.assertEqual(_resolve_model_label(_EnvCtx({"YSCB_AGENT_MODEL": "Gemini-Test"}), "Explicit"), "Explicit")  # type: ignore[arg-type]
        self.assertEqual(_resolve_model_label(_EnvCtx({}), None), "Unknown")  # type: ignore[arg-type]

        class _PathVfs:
            def exists(self, uri: SemanticUri) -> bool:
                return str(uri) in {"module.source://fresh/docs/guide.md", "module.source://fresh/assets/a.txt"}

            def try_get_physical_path(self, uri: SemanticUri) -> str:
                if uri.scheme == "project":
                    return "/ws"
                if uri.scheme == "module":
                    return f"/ws/yscb/.modules/{uri.rel_path}"
                return f"/ws/yscb/source/{uri.rel_path}"

        class _PathCtx:
            vfs = _PathVfs()

        d_root = SemanticUri("module.source", "fresh")
        mctx = BuiltinMacroContext(
            ctx=_PathCtx(),  # type: ignore[arg-type]
            aw_config=AwConfig(),
            tokens={},
            inserts=(),
            insert_owners=(),
            targets={},
            skills={},
            live_skills=frozenset(),
            eff_skill_names={},
            locale_def_keys=frozenset(),
            locale_dialect_keys={},
            donor_uri_remap=("fresh", d_root),
        )
        req = MacroEvalRequest(
            macro_name="path",
            stage="stage2",
            items=(
                MacroCallItem(
                    call_id="c1",
                    source_uri=d_root.join("skills/s/SKILL.md"),
                    output_uri=SemanticUri("project", ".agents/skills/s/SKILL.md"),
                    active_targets=("antigravity",),
                    enclosing_region="prose",
                    line=1,
                    args=("module://fresh/docs/guide.md",),
                ),
                MacroCallItem(
                    call_id="c2",
                    source_uri=d_root.join("skills/s/SKILL.md"),
                    output_uri=SemanticUri("project", ".agents/skills/s/SKILL.md"),
                    active_targets=("antigravity",),
                    enclosing_region="prose",
                    line=2,
                    args=("module://@/assets/a.txt",),
                ),
            ),
        )
        res = eval_macro_path(mctx, req)
        self.assertEqual(res.diagnostics, ())
        self.assertEqual(res.values["c1"], "yscb/.modules/fresh/docs/guide.md")
        self.assertEqual(res.values["c2"], "yscb/.modules/fresh/assets/a.txt")

    def test_w6_dev_validator_multi_contrib_chain_and_include_guard(self) -> None:
        """Verify W6-BUG-03 (per-element chain strip on multi-contributor workflows) and W6-BUG-04 (eval_macro_include @/ guard)."""
        from core.surface.sdk import SemanticUri
        from yscb.agents_workflow.sdk import AwConfig, MacroCallItem, MacroEvalRequest, StepSpec, WorkflowSpec
        from agents_workflow.builtins_macros import BuiltinMacroContext, eval_macro_include
        from agents_workflow.dev_validator import DevCheckFinding, _validate_donor_workflow_contributes

        class _Origin:
            def __init__(self, owner: str, contributors: tuple[str, ...]) -> None:
                self.final_owner = owner
                self.contributors = contributors

        class _Prov:
            def __init__(self, origins: dict[str, _Origin]) -> None:
                self._origins = origins

            def origin_for(self, ptr: str) -> object:
                return self._origins.get(ptr)

        class _Agg:
            def __init__(self) -> None:
                self._pts: dict[str, object] = {
                    "steps": {
                        "base.s1": StepSpec(title="S1", summary="Base"),
                        "demo.s2": StepSpec(title="S2", summary="Demo"),
                        "extra.s3": StepSpec(title="S3", summary="Extra"),
                    },
                    "workflows": {
                        "shared.wf": WorkflowSpec(title="Shared", summary="", chain=("base.s1", "demo.s2", "extra.s3")),
                    },
                    "wires": (),
                }
                self.provenance = _Prov(
                    {
                        "/steps/base.s1": _Origin("base", ("base",)),
                        "/steps/demo.s2": _Origin("demo", ("demo",)),
                        "/steps/extra.s3": _Origin("extra", ("extra",)),
                        "/workflows/shared.wf": _Origin("extra", ("base", "demo", "extra")),
                        "/workflows/shared.wf/chain/0": _Origin("base", ("base",)),
                        "/workflows/shared.wf/chain/1": _Origin("demo", ("demo",)),
                        "/workflows/shared.wf/chain/2": _Origin("extra", ("extra",)),
                    }
                )

            def has_point(self, name: str) -> bool:
                return name in self._pts

            def decode_point(self, name: str, _tp: object) -> object:
                return self._pts[name]

        class _Ctx:
            def load_contributes(self) -> _Agg:
                return _Agg()

        # Re-validating demo with its own chain ["demo.s2"] MUST NOT duplicate demo.s2 or drop base.s1 / extra.s3
        findings_ok: list[DevCheckFinding] = []
        _validate_donor_workflow_contributes(
            _Ctx(),
            "demo",
            {
                "steps": {"demo.s2": {"title": "S2", "summary": "Demo"}},
                "workflows": {"shared.wf": {"title": "Shared", "chain": ["demo.s2"]}},
            },
            findings_ok,
        )
        self.assertEqual(findings_ok, [])

        # W6-BUG-04: eval_macro_include only remaps module://@/ for source_uri under donor root
        class _IncVfs:
            def read_text(self, uri: SemanticUri) -> str:
                if str(uri) == "module.source://fresh/frag.md":
                    return "donor-frag"
                raise FileNotFoundError(str(uri))

        class _IncCtx:
            vfs = _IncVfs()

        d_root = SemanticUri("module.source", "fresh")
        mctx = BuiltinMacroContext(
            ctx=_IncCtx(),  # type: ignore[arg-type]
            aw_config=AwConfig(),
            tokens={},
            inserts=(),
            insert_owners=(),
            targets={},
            skills={},
            live_skills=frozenset(),
            eff_skill_names={},
            locale_def_keys=frozenset(),
            locale_dialect_keys={},
            donor_uri_remap=("fresh", d_root),
        )
        res = eval_macro_include(
            mctx,
            MacroEvalRequest(
                macro_name="include",
                stage="stage1",
                items=(
                    MacroCallItem(
                        call_id="own",
                        source_uri=d_root.join("skills/s/SKILL.md"),
                        output_uri=SemanticUri("project", ".agents/skills/s/SKILL.md"),
                        active_targets=("antigravity",),
                        enclosing_region="prose",
                        line=1,
                        args=("module://@/frag.md",),
                    ),
                    MacroCallItem(
                        call_id="foreign",
                        source_uri=SemanticUri("module", "other/skills/s/SKILL.md"),
                        output_uri=SemanticUri("project", ".agents/skills/s/SKILL.md"),
                        active_targets=("antigravity",),
                        enclosing_region="prose",
                        line=2,
                        args=("module://@/frag.md",),
                    ),
                ),
            ),
        )
        self.assertEqual(res.values.get("own"), "donor-frag")
        self.assertNotIn("foreign", res.values)
        self.assertTrue(any(d.call_id == "foreign" for d in res.diagnostics))

    def test_w7_standalone_macro_affix_and_list_output_names(self) -> None:
        """Verify W7-BUG-04 (standalone macro affix + ValueError fallback) and W7-BUG-05 (run_aw_list output filenames)."""
        from unittest.mock import patch
        from core.surface.sdk import SemanticUri
        from yscb.agents_workflow.sdk import AssetSpec, AwConfig, SkillSpec
        from agents_workflow._cli_dtos import AwListInput
        from agents_workflow.compiler import _LoadedPackagingState
        from agents_workflow.packaging_cli import build_standalone_macro_context, run_aw_list

        fake_state = _LoadedPackagingState(
            skills={
                "plan": SkillSpec(source=SemanticUri("module", "agents-workflow/skills/plan"), apply_affix=True),
                "pinned": SkillSpec(source=SemanticUri("module", "agents-workflow/skills/pinned"), apply_affix=False),
            },
            standards={
                "Guide.md": AssetSpec(source=SemanticUri("module", "m/Guide.md")),
                "alias_std": AssetSpec(source=SemanticUri("module", "m/CustomStd.md")),
            },
            templates={
                "Plan.tmpl.md": AssetSpec(source=SemanticUri("module", "m/Plan.tmpl.md")),
                "alias_tmpl": AssetSpec(source=SemanticUri("module", "m/CustomTmpl.tmpl.md")),
            },
            tokens={},
            inserts=(),
            insert_owners=(),
            macros={},
            targets={},
        )

        class _FakeVfs:
            def try_get_physical_path(self, _u: SemanticUri) -> None:
                return None

        class _FakeCtx:
            vfs = _FakeVfs()

            def __init__(self, cfg: AwConfig) -> None:
                self._cfg = cfg

            def load_config(self, _tp: object) -> AwConfig:
                return self._cfg

            def call(self, _ref: object, _req: object) -> object:
                return type("_Out", (), {"ok": False, "value": None})()

        with (
            patch("agents_workflow.packaging_cli._load_packaging_state", return_value=fake_state),
            patch("agents_workflow.packaging_cli._load_locale_key_sets", return_value=(frozenset(), {}, [])),
        ):
            mctx_aff = build_standalone_macro_context(_FakeCtx(AwConfig(skill_prefix="acme", skill_postfix="v2")))  # type: ignore[arg-type]
            self.assertEqual(mctx_aff.eff_skill_names["plan"], "acme-plan-v2")
            self.assertEqual(mctx_aff.eff_skill_names["pinned"], "pinned")

            # Invalid affix falls back cleanly to raw skill ids without crashing standalone macros
            mctx_bad = build_standalone_macro_context(_FakeCtx(AwConfig(skill_prefix="BAD PREFIX!")))  # type: ignore[arg-type]
            self.assertEqual(mctx_bad.eff_skill_names, {"plan": "plan", "pinned": "pinned"})

            std_out = run_aw_list(_FakeCtx(AwConfig()), AwListInput(category="standards"))  # type: ignore[arg-type]
            self.assertTrue(any("aw.standard://Guide.md " in it for it in std_out.items), std_out.items)
            self.assertFalse(any(".md.md" in it for it in std_out.items), std_out.items)
            self.assertTrue(any("aw.standard://CustomStd.md " in it for it in std_out.items), std_out.items)

            tmpl_out = run_aw_list(_FakeCtx(AwConfig()), AwListInput(category="templates"))  # type: ignore[arg-type]
            self.assertTrue(any("aw.template://Plan.tmpl.md " in it for it in tmpl_out.items), tmpl_out.items)
            self.assertFalse(any(".tmpl.md.tmpl.md" in it for it in tmpl_out.items), tmpl_out.items)
            self.assertTrue(any("aw.template://CustomTmpl.tmpl.md " in it for it in tmpl_out.items), tmpl_out.items)

    def test_w8_non_cacheable_release_bypasses_short_circuit(self) -> None:
        """Verify W8-BUG-04: release_manifest with non_cacheable=True never short-circuits."""
        from yscb.agents_workflow.sdk import AwConfig
        from agents_workflow.compiler import _LoadedPackagingState
        from agents_workflow.releaser import _MANIFEST_SCHEMA_VERSION, _try_short_circuit_release

        empty_state = _LoadedPackagingState({}, {}, {}, {}, (), (), {}, {})
        prev_doc = {
            "schema_version": _MANIFEST_SCHEMA_VERSION,
            "non_cacheable": True,
            "source_fingerprint": "fp",
            "config_fingerprints": {},
            "files": {},
            "source_files": {},
            "active_targets": ["antigravity"],
        }
        self.assertIsNone(_try_short_circuit_release(None, AwConfig(), empty_state, prev_doc))  # type: ignore[arg-type]


class TestCompilerReleaserAndValidator(WorkspaceTestFixture):
    """End-to-end sandbox tests for 2-stage compilation, multi-host release, soft-unmerge, and gates."""

    @e2e_test
    @test_timeout(120000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_multi_target_release_affix_soft_unmerge_and_gitignore(self) -> None:
        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        skill_dir = cfg_aw / "skills" / "demo-skill"
        (skill_dir / "references").mkdir(parents=True, exist_ok=True)
        (skill_dir / "scripts").mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            "---\n"
            "name: demo-skill\n"
            "description: Demo workflow skill.\n"
            "@{if.begin}(target=\"claude\")\n"
            "context: fork\n"
            "@{if.end}()\n"
            "---\n"
            "# Demo (`@{skill}(\"demo-skill\")`)\n"
            "Read [guide](./references/guide.md) using `@{locale}(\"agent_tool.view_file\")`.\n"
            "Run `python @{path}(\"skill://demo-skill/scripts/check.py\")`.\n"
            "Spec: `@{path}(\"aw.standard://AgentsStandards.md\")`.\n",
            encoding="utf-8",
        )
        (skill_dir / "references" / "guide.md").write_text("# Guide\nHello.\n", encoding="utf-8")
        (skill_dir / "references" / "pruned.md").write_text(
            "@{if.begin}(config=\"agents-workflow:enable_entry_projection\", value=false)\n"
            "Never materialized\n"
            "@{if.end}()\n",
            encoding="utf-8",
        )
        (skill_dir / "scripts" / "check.py").write_text("@dataclass\nclass X: pass\n", encoding="utf-8")
        (cfg_aw / "contribute.json").write_text(
            json.dumps(
                {
                    "skills": {"demo-skill": {"source": "config://agents-workflow/skills/demo-skill"}},
                    "inserts": [
                        {
                            "token": "AGENTS_SKILL_ROUTING",
                            "mode": "below",
                            "const": "| **Demo** | `@{skill}(\"demo-skill\")` |",
                        }
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        self.set_module_config(
            "agents-workflow",
            {"release_targets": ["antigravity"], "skill_prefix": "yscb"},
            local=False,
        )

        compile_ref = TaskRef(TaskId("agents-workflow.compile_cmd"), CompileCliInput, CompileCliOutput)
        release_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        add_ref = TaskRef(TaskId("agents-workflow.target_add"), TargetMutateInput, ReleaseReport)
        rem_ref = TaskRef(TaskId("agents-workflow.target_remove"), TargetMutateInput, ReleaseReport)
        set_ref = TaskRef(TaskId("agents-workflow.target_set"), TargetMutateInput, ReleaseReport)

        with self.client() as cli:
            c_out = assert_outcome_ok(self, cli.call(compile_ref, CompileCliInput()))
            self.assertTrue(c_out.ok, f"Compile errors: {c_out.errors}")

            r_out = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput()))
            self.assertTrue(r_out.ok, f"Release errors: {r_out.errors}")

            ag_skill = self.sandbox.project_dir / ".agents" / "skills" / "yscb-demo-skill" / "SKILL.md"
            self.assertTrue(ag_skill.is_file())
            ag_txt = ag_skill.read_text(encoding="utf-8")
            self.assertIn("name: yscb-demo-skill\n", ag_txt)
            self.assertNotIn("context: fork", ag_txt)
            self.assertIn("`/yscb-demo-skill`", ag_txt)
            self.assertFalse((ag_skill.parent / "references" / "pruned.md").exists())
            self.assertIn("@dataclass", (ag_skill.parent / "scripts" / "check.py").read_text(encoding="utf-8"))

            gi_txt = (self.sandbox.project_dir / ".gitignore").read_text(encoding="utf-8")
            self.assertIn("/.agents/skills/yscb-demo-skill/", gi_txt)
            self.assertNotIn("\n/.agents/skills/\n", gi_txt)

            assert_outcome_ok(self, cli.call(add_ref, TargetMutateInput(targets=("claude",))))
            cl_skill = self.sandbox.project_dir / ".claude" / "skills" / "yscb-demo-skill" / "SKILL.md"
            self.assertIn("context: fork", cl_skill.read_text(encoding="utf-8"))
            cl_entry = self.sandbox.project_dir / "CLAUDE.md"
            cl_entry.write_text(cl_entry.read_text(encoding="utf-8") + "\n## Local Hand Notes\nKeep me.\n", encoding="utf-8")

            assert_outcome_ok(self, cli.call(rem_ref, TargetMutateInput(targets=("claude",))))
            self.assertFalse(cl_skill.exists())
            self.assertFalse((self.sandbox.project_dir / ".claude").exists())
            rem_cl = cl_entry.read_text(encoding="utf-8")
            self.assertNotIn("YSCB_AGENTS BEGIN", rem_cl)
            self.assertIn("## Local Hand Notes", rem_cl)

            r_multi = assert_outcome_ok(
                self, cli.call(set_ref, TargetMutateInput(targets=("antigravity", "opencode", "codex")))
            )
            self.assertEqual(r_multi.warnings, ())
            agents_md = (self.sandbox.project_dir / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn(r"/yscb-demo-skill \| @yscb-demo-skill \| $yscb-demo-skill", agents_md)
            shared_skill = (self.sandbox.project_dir / ".agents" / "skills" / "yscb-demo-skill" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("/yscb-demo-skill | $yscb-demo-skill", shared_skill)

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_compile_gates_reject_bad_config_and_warn_orphan_ref(self) -> None:
        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        skill_dir = cfg_aw / "skills" / "bad-skill"
        (skill_dir / "references").mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: bad-skill\ndescription: Bad config test.\n---\n"
            "@{if.begin}(config=\"missing_prefix\")\nX\n@{if.end}()\n",
            encoding="utf-8",
        )
        (skill_dir / "references" / "orphan.md").write_text("# Orphan\n", encoding="utf-8")
        (cfg_aw / "contribute.json").write_text(
            json.dumps({"skills": {"bad-skill": {"source": "config://agents-workflow/skills/bad-skill"}}}),
            encoding="utf-8",
        )
        compile_ref = TaskRef(TaskId("agents-workflow.compile_cmd"), CompileCliInput, CompileCliOutput)
        with self.client() as cli:
            c_out = assert_outcome_ok(self, cli.call(compile_ref, CompileCliInput()))
            self.assertFalse(c_out.ok)
            self.assertTrue(any("<module>:<dotted.key>" in e for e in c_out.errors))
            self.assertTrue(any("orphan.md" in w for w in c_out.warnings))

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_dev_validator_reports_warn_orphan_and_fail_unknown_task(self) -> None:
        mod_dir = self.create_mock_source_module("donor_mod")
        sk_dir = mod_dir / "assets" / "skills" / "donor-skill"
        (sk_dir / "references").mkdir(parents=True, exist_ok=True)
        (sk_dir / "SKILL.md").write_text(
            "---\nname: donor-skill\ndescription: Donor skill.\n---\n# Donor\n",
            encoding="utf-8",
        )
        (sk_dir / "references" / "unused_note.md").write_text("# Unused\n", encoding="utf-8")
        (mod_dir / "contributes").mkdir(parents=True, exist_ok=True)
        (mod_dir / "contributes" / "agents-workflow.json").write_text(
            json.dumps(
                {
                    "skills": {"donor-skill": {"source": "module.source://donor_mod/assets/skills/donor-skill"}},
                    "steps": {
                        "donor.step": {
                            "gates": ["donor_mod.nonexistent_gate"],
                        }
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        val_ref = TaskRef(
            TaskId("agents-workflow.validate_module_contributes"),
            DevCheckValidatorInput,
            DevCheckValidatorOutput,
        )
        with self.client() as cli:
            v_out = assert_outcome_ok(
                self,
                cli.call(
                    val_ref,
                    DevCheckValidatorInput(
                        module_id="donor_mod",
                        source_root_uri="module.source://donor_mod",
                        contributes_targets=("agents-workflow",),
                    ),
                ),
            )
            self.assertTrue(
                any(f.rule_id == "AW_ORPHAN_REFERENCE" and f.severity == "WARN" for f in v_out.findings),
                f"Expected WARN AW_ORPHAN_REFERENCE, got {v_out.findings}",
            )
            self.assertTrue(
                any(f.rule_id == "AW_UNKNOWN_TASK" and f.severity == "FAIL" for f in v_out.findings),
                f"Expected FAIL AW_UNKNOWN_TASK, got {v_out.findings}",
            )

    @e2e_test
    @test_timeout(90000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_entry_inject_self_heal_and_pruned_skill_exclusion(self) -> None:
        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        live_dir = cfg_aw / "skills" / "live-only"
        pruned_dir = cfg_aw / "skills" / "pruned-only"
        live_dir.mkdir(parents=True, exist_ok=True)
        pruned_dir.mkdir(parents=True, exist_ok=True)
        (live_dir / "SKILL.md").write_text(
            "---\nname: live-only\ndescription: Active skill.\n---\n# Live\n",
            encoding="utf-8",
        )
        (pruned_dir / "SKILL.md").write_text(
            "@{if.begin}(target=\"claude\")\n"
            "---\nname: pruned-only\ndescription: Claude only.\n---\n# Pruned\n"
            "@{if.end}()\n",
            encoding="utf-8",
        )
        (cfg_aw / "contribute.json").write_text(
            json.dumps(
                {
                    "skills": {
                        "live-only": {"source": "config://agents-workflow/skills/live-only"},
                        "pruned-only": {"source": "config://agents-workflow/skills/pruned-only"},
                    }
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity"]}, local=False)
        release_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)

        with self.client() as cli:
            r1 = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput()))
            self.assertTrue(r1.ok, f"Release errors: {r1.errors}")
            self.assertTrue((self.sandbox.project_dir / ".agents" / "skills" / "live-only" / "SKILL.md").is_file())
            self.assertFalse((self.sandbox.project_dir / ".agents" / "skills" / "pruned-only").exists())
            gi_txt = (self.sandbox.project_dir / ".gitignore").read_text(encoding="utf-8")
            self.assertIn("/.agents/skills/live-only/", gi_txt)
            self.assertNotIn("pruned-only", gi_txt)

            r2 = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput(force=False)))
            self.assertIn("project://AGENTS.md", r2.unchanged)

            agents_path = self.sandbox.project_dir / "AGENTS.md"
            orig_txt = agents_path.read_text(encoding="utf-8")
            tampered = orig_txt.replace("<!-- === YSCB_AGENTS BEGIN === -->\n", "<!-- === YSCB_AGENTS BEGIN === -->\nTAMPERED\n", 1)
            agents_path.write_text(tampered + "\n## Hand Note\nKeep me.\n", encoding="utf-8")

            r3 = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput(force=False)))
            self.assertIn("project://AGENTS.md", r3.written)
            self.assertNotIn("project://AGENTS.md", r3.unchanged)
            healed = agents_path.read_text(encoding="utf-8")
            self.assertNotIn("TAMPERED", healed)
            self.assertIn("## Hand Note\nKeep me.", healed)

            agents_path.write_text("## Hand Note\nKeep me.\n", encoding="utf-8")
            r4 = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput(force=False)))
            self.assertIn("project://AGENTS.md", r4.written)
            restored = agents_path.read_text(encoding="utf-8")
            self.assertIn("<!-- === YSCB_AGENTS BEGIN === -->", restored)
            self.assertIn("<!-- === YSCB_AGENTS END === -->", restored)
            self.assertIn("## Hand Note\nKeep me.", restored)

    @e2e_test
    @test_timeout(90000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_target_project_isolation_and_target_list_orphans(self) -> None:
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity"]}, local=False)
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity", "claude"]}, local=True)
        add_ref = TaskRef(TaskId("agents-workflow.target_add"), TargetMutateInput, ReleaseReport)
        list_ref = TaskRef(TaskId("agents-workflow.target_list"), Empty, TargetListOutput)

        with self.client() as cli:
            r_add = assert_outcome_ok(self, cli.call(add_ref, TargetMutateInput(targets=("opencode",), project=True)))
            self.assertTrue(r_add.ok, f"Release errors: {r_add.errors}")
            proj_cfg_path = self.sandbox.yscb_root / "config" / "agents-workflow" / "config.project.json"
            proj_cfg = json.loads(proj_cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(proj_cfg.get("release_targets"), ["antigravity", "opencode"])

        self.set_module_config("agents-workflow", {"release_targets": ["antigravity", "ghost_host"]}, local=True)
        with self.client() as cli:
            tl = assert_outcome_ok(self, cli.call(list_ref, Empty()))
            self.assertIn("ghost_host", tl.orphan_targets)
            self.assertTrue(bool(tl.target_descriptions.get("antigravity")))
            rendered = tl.render_text()
            self.assertIn("[ORPHAN]", rendered)
            self.assertIn("ghost_host", rendered)
            self.assertIn(tl.target_descriptions["antigravity"], rendered)

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_dev_validator_catches_invalid_macro_task_and_workflow_cycles(self) -> None:
        mod_dir = self.create_mock_source_module("bad_wf_mod")
        sk_dir = mod_dir / "assets" / "skills" / "donor-inc"
        (sk_dir / "references").mkdir(parents=True, exist_ok=True)
        (mod_dir / "assets" / "frag.md").write_text("Included fragment text.\n", encoding="utf-8")
        (sk_dir / "SKILL.md").write_text(
            "---\nname: donor-inc\ndescription: Donor include test.\n---\nSee [ref](./references/ref.md).\n",
            encoding="utf-8",
        )
        (sk_dir / "references" / "ref.md").write_text(
            "# Ref\n@{include}(\"module://bad_wf_mod/assets/frag.md\")\n",
            encoding="utf-8",
        )
        (mod_dir / "contributes").mkdir(parents=True, exist_ok=True)
        (mod_dir / "contributes" / "agents-workflow.json").write_text(
            json.dumps(
                {
                    "skills": {"donor-inc": {"source": "module.source://bad_wf_mod/assets/skills/donor-inc"}},
                    "macros": {
                        "bad_macro": {
                            "task": "bad_wf_mod.missing_macro_task",
                            "kind": "call",
                            "stage": "stage2",
                        }
                    },
                    "steps": {
                        "bad-wf.a": {"title": "A"},
                        "bad-wf.b": {"title": "B"},
                    },
                    "workflows": {
                        "bad-wf.loop-a": {"title": "Loop A", "chain": ["bad-wf.loop-b"]},
                        "bad-wf.loop-b": {"title": "Loop B", "chain": ["bad-wf.loop-a"]},
                        "bad-wf.wired-cycle": {"title": "Wired", "chain": ["bad-wf.a", "bad-wf.b"]},
                    },
                    "wires": [
                        {"step": "bad-wf.a", "after": ["bad-wf.b"], "scope": ["bad-wf.wired-cycle"]},
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        val_ref = TaskRef(
            TaskId("agents-workflow.validate_module_contributes"),
            DevCheckValidatorInput,
            DevCheckValidatorOutput,
        )
        with self.client() as cli:
            v_out = assert_outcome_ok(
                self,
                cli.call(
                    val_ref,
                    DevCheckValidatorInput(
                        module_id="bad_wf_mod",
                        source_root_uri="module.source://bad_wf_mod",
                        contributes_targets=("agents-workflow",),
                    ),
                ),
            )
            self.assertTrue(
                any(
                    f.rule_id == "AW_UNKNOWN_TASK" and f.severity == "FAIL" and "bad_macro" in f.message
                    for f in v_out.findings
                ),
                f"Expected AW_UNKNOWN_TASK for bad_macro, got {v_out.findings}",
            )
            wf_fails = [f for f in v_out.findings if f.rule_id == "AW_WORKFLOW_INVALID" and f.severity == "FAIL"]
            self.assertTrue(
                any("bad-wf.loop-a" in f.message and "cycle" in f.message.lower() for f in wf_fails),
                f"Expected workflow nesting cycle finding, got {wf_fails}",
            )
            self.assertTrue(
                any("bad-wf.wired-cycle" in f.message and "cycle" in f.message.lower() for f in wf_fails),
                f"Expected wire DAG cycle finding, got {wf_fails}",
            )
            self.assertFalse(
                any("frag.md" in f.message for f in v_out.findings),
                f"Expected donor @{{include}} inside references/ to remap cleanly, got {v_out.findings}",
            )

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_uninstalled_donor_reference_task_macro_and_custom_macro_dry_run(self) -> None:
        from agents_workflow.dev_validator import DevCheckValidatorInput, DevCheckValidatorOutput
        from core.surface.sdk import TaskRef
        from core.surface.sdk.advanced import TaskId
        from dev.testing import assert_outcome_ok

        mod_dir = self.create_mock_source_module(
            "fresh_donor",
            manifest_extra={"dependencies": {"core": ">=2.0.0.0", "agents-workflow": ">=2.0.0.0"}},
            entry_source=(
                "from __future__ import annotations\n"
                "from typing import ClassVar\n"
                "from core.surface.sdk import DispatchMode, Empty, Module, SecurityTier, TaskContext, task\n"
                "from yscb.agents_workflow.sdk import MacroEvalRequest, MacroEvalResult\n"
                "class FreshDonorModule(Module):\n"
                "    id: ClassVar[str] = 'fresh_donor'\n"
                "    @task(cli=('ping',), name='ping', summary='Ping', dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)\n"
                "    def ping(self, ctx: TaskContext) -> Empty:\n"
                "        _ = ctx\n"
                "        return Empty()\n"
                "    @task(cli=None, name='macro_tbl', summary='Tbl', dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)\n"
                "    def macro_tbl(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:\n"
                "        _ = (req, ctx)\n"
                "        return MacroEvalResult()\n"
            ),
        )
        refs_dir = mod_dir / "assets" / "skills" / "fresh-skill" / "references"
        refs_dir.mkdir(parents=True, exist_ok=True)
        (mod_dir / "contributes").mkdir(parents=True, exist_ok=True)
        (mod_dir / "assets" / "skills" / "fresh-skill" / "SKILL.md").write_text(
            "---\nname: fresh-skill\ndescription: Fresh donor skill\n---\n\nSee [guide.md](./references/guide.md).\n",
            encoding="utf-8",
        )
        (refs_dir / "guide.md").write_text(
            "Run `@{task}(\"fresh_donor.ping\")` and view:\n\n@{fresh_donor.tbl}()\n",
            encoding="utf-8",
        )
        (mod_dir / "contributes" / "agents-workflow.json").write_text(
            json.dumps(
                {
                    "skills": {"fresh-skill": {"source": "module://fresh_donor/assets/skills/fresh-skill"}},
                    "macros": {
                        "fresh_donor.tbl": {
                            "task": "fresh_donor.macro_tbl",
                            "kind": "call",
                            "stage": "stage2",
                        }
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        val_ref = TaskRef(
            TaskId("agents-workflow.validate_module_contributes"),
            DevCheckValidatorInput,
            DevCheckValidatorOutput,
        )
        with self.client() as cli:
            v_out = assert_outcome_ok(
                self,
                cli.call(
                    val_ref,
                    DevCheckValidatorInput(
                        module_id="fresh_donor",
                        source_root_uri="module.source://fresh_donor",
                        contributes_targets=("agents-workflow",),
                    ),
                ),
            )
            fails = [f for f in v_out.findings if f.severity == "FAIL"]
            self.assertEqual(fails, [], f"Expected zero FAIL findings for uninstalled donor dry-run, got {fails}")

    @e2e_test
    @test_timeout(90000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_release_source_fingerprint_short_circuit_and_self_heal(self) -> None:
        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        skill_dir = cfg_aw / "skills" / "fast-skill"
        skill_dir.mkdir(parents=True, exist_ok=True)
        skill_src = skill_dir / "SKILL.md"
        skill_src.write_text(
            "---\nname: fast-skill\ndescription: Fast fingerprint skill.\n---\n# Fast v1\n"
            "@{if.begin}(config=\"ast:auto_sync_max_dirty_files\", value=25)\nDefaultDirtyLimit\n@{if.else}()\nCustomDirtyLimit\n@{if.end}()\n",
            encoding="utf-8",
        )
        (cfg_aw / "contribute.json").write_text(
            json.dumps({"skills": {"fast-skill": {"source": "config://agents-workflow/skills/fast-skill"}}}),
            encoding="utf-8",
        )
        self.set_module_config("ast", {"auto_sync_max_dirty_files": 25}, local=False)
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity"]}, local=False)
        release_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        manifest_path = self.sandbox.yscb_root / "storage.local" / "agents-workflow" / "release_manifest.json"
        out_skill = self.sandbox.project_dir / ".agents" / "skills" / "fast-skill" / "SKILL.md"

        with self.client() as cli:
            r1 = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput()))
            self.assertTrue(r1.ok, f"Release 1 errors: {r1.errors}")
            self.assertTrue(len(r1.written) > 0)
            self.assertTrue(out_skill.is_file())
            manifest_doc = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertTrue(bool(manifest_doc.get("source_fingerprint")))
            self.assertIn("ast", manifest_doc.get("config_fingerprints", {}))
            m1_stat = manifest_path.stat()

            # 2nd run with unchanged sources & outputs short-circuits with zero writes and no manifest rewrite
            r2 = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput(force=False)))
            self.assertTrue(r2.ok)
            self.assertEqual(r2.written, ())
            self.assertIn("project://.agents/skills/fast-skill/SKILL.md", r2.unchanged)
            self.assertEqual(manifest_path.stat().st_mtime_ns, m1_stat.st_mtime_ns)

            # W6-BUG-02: cross-module config.local:// override invalidates short-circuit and recompiles
            self.assertIn("DefaultDirtyLimit", out_skill.read_text(encoding="utf-8"))
            self.set_module_config("ast", {"auto_sync_max_dirty_files": 50}, local=True)
            r2b = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput(force=False)))
            self.assertTrue(r2b.ok)
            self.assertIn("project://.agents/skills/fast-skill/SKILL.md", r2b.written)
            self.assertIn("CustomDirtyLimit", out_skill.read_text(encoding="utf-8"))

            # Deleting an output file bypasses short-circuit and self-heals immediately
            out_skill.chmod(0o644)
            out_skill.unlink()
            r3 = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput(force=False)))
            self.assertTrue(r3.ok)
            self.assertIn("project://.agents/skills/fast-skill/SKILL.md", r3.written)
            self.assertTrue(out_skill.is_file())

            # Tampering a Tier-2 output file with same byte length bypasses short-circuit and self-heals
            orig_out = out_skill.read_text(encoding="utf-8")
            tampered_out = orig_out.replace("Fast v1", "HACK XX")
            self.assertEqual(len(tampered_out.encode("utf-8")), len(orig_out.encode("utf-8")))
            out_skill.chmod(0o644)
            out_skill.write_text(tampered_out, encoding="utf-8")
            r4 = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput(force=False)))
            self.assertTrue(r4.ok)
            self.assertIn("project://.agents/skills/fast-skill/SKILL.md", r4.written)
            self.assertIn("# Fast v1", out_skill.read_text(encoding="utf-8"))

            # Modifying source file (same byte length) invalidates source fingerprint and recompiles
            skill_src.write_text(
                "---\nname: fast-skill\ndescription: Fast fingerprint skill.\n---\n# Fast v2\n",
                encoding="utf-8",
            )
            r5 = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput(force=False)))
            self.assertTrue(r5.ok)
            self.assertIn("project://.agents/skills/fast-skill/SKILL.md", r5.written)
            self.assertIn("# Fast v2", out_skill.read_text(encoding="utf-8"))

            # --force always bypasses short-circuit and rewrites all outputs
            r6 = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput(force=True)))
            self.assertTrue(r6.ok)
            self.assertIn("project://.agents/skills/fast-skill/SKILL.md", r6.written)
            self.assertEqual(r6.unchanged, ())

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_diagnostics_only_validation_disk_cache_and_isolation(self) -> None:
        """W12-P1: diagnostics_only disk cache persists and never poisons full compile/release artifacts."""
        from agents_workflow.dev_validator import DevCheckValidatorInput, DevCheckValidatorOutput
        from core.surface.sdk import TaskRef
        from core.surface.sdk.advanced import TaskId
        from dev.testing import assert_outcome_ok

        aw_mod = self.sandbox.yscb_root / ".modules" / "agents-workflow"
        aw_src = self.sandbox.yscb_root / "source" / "agents-workflow"
        if not aw_src.exists():
            import shutil
            shutil.copytree(aw_mod, aw_src, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

        val_ref = TaskRef(
            TaskId("agents-workflow.validate_module_contributes"),
            DevCheckValidatorInput,
            DevCheckValidatorOutput,
        )
        release_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        val_cache = self.sandbox.yscb_root / ".cache" / "agents-workflow" / "compile_validation_cache.json"

        with self.client() as cli:
            v1 = assert_outcome_ok(
                self,
                cli.call(
                    val_ref,
                    DevCheckValidatorInput(
                        module_id="agents-workflow",
                        source_root_uri="module.source://agents-workflow",
                        contributes_targets=("agents-workflow",),
                    ),
                ),
            )
            self.assertEqual([f for f in v1.findings if f.severity == "FAIL"], [])
            self.assertTrue(val_cache.is_file(), "Expected compile_validation_cache.json to be persisted")
            cache_doc = json.loads(val_cache.read_text(encoding="utf-8"))
            self.assertEqual(cache_doc.get("schema_version"), 1)
            self.assertTrue(bool(cache_doc.get("entries")))

            # Subsequent full release in same session must NEVER hit empty-artifacts diagnostics_only entry
            rel = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput(force=True)))
            self.assertTrue(rel.ok, f"Release failed after validation cache write: {rel.errors}")
            self.assertTrue(len(rel.written) > 0, "Full release must emit real artifacts, not empty diagnostics_only bundle")

            # Second validation call hits warm validation cache with identical clean findings
            v2 = assert_outcome_ok(
                self,
                cli.call(
                    val_ref,
                    DevCheckValidatorInput(
                        module_id="agents-workflow",
                        source_root_uri="module.source://agents-workflow",
                        contributes_targets=("agents-workflow",),
                    ),
                ),
            )
            self.assertEqual([f for f in v2.findings if f.severity == "FAIL"], [])

    def test_load_locale_key_sets_respects_donor_overlay(self) -> None:
        """W13-BUG-02: _load_locale_key_sets reads donor_overlay locales when validating agents-workflow source."""
        from agents_workflow.compiler import DonorCompileOverlay, _load_locale_key_sets
        from core.surface.sdk import SemanticUri
        from yscb.agents_workflow.sdk import TargetSpec

        files = {
            "module://agents-workflow/locales/definition.json": '{"old_key": "desc"}',
            "module://agents-workflow/locales/nouns-a.json": '{"old_key": "Old"}',
            "module.source://agents-workflow/locales/definition.json": '{"old_key": "desc", "new_key": "new"}',
            "module.source://agents-workflow/locales/nouns-a.json": '{"old_key": "Old", "new_key": "New"}',
        }

        class _FakeVfs:
            def read_text(self, uri: SemanticUri) -> str:
                key = str(uri)
                if key not in files:
                    raise FileNotFoundError(key)
                return files[key]

        class _FakeCtx:
            vfs = _FakeVfs()

        targets = {"t1": TargetSpec(dialect="nouns-a")}
        overlay = DonorCompileOverlay(
            module_id="agents-workflow",
            source_root_uri="module.source://agents-workflow",
            raw_contributes={},
        )
        def_k, dial_k, diags = _load_locale_key_sets(_FakeCtx(), targets, ("t1",), donor_overlay=overlay)  # type: ignore[arg-type]
        self.assertEqual(diags, [])
        self.assertIn("new_key", def_k)
        self.assertIn("new_key", dial_k["nouns-a"])

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_auto_sync_freshness_health_check_and_mismatched_markers(self) -> None:
        """Verify AwConfig.auto_sync, check_release_freshness, health_check probe, and _inject_managed_block mismatch."""
        from core.surface.sdk import HealthCheckInput, HealthCheckResult, YscbError
        from yscb.agents_workflow.sdk import AwConfig
        from agents_workflow.releaser import _inject_managed_block

        self.assertTrue(AwConfig().auto_sync)
        with self.assertRaises(YscbError):
            _inject_managed_block("<!-- === YSCB_AGENTS BEGIN === -->\norphan\n", "body", "YSCB_AGENTS")

        hc_ref = TaskRef(TaskId("agents-workflow.health_check"), HealthCheckInput, HealthCheckResult)
        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        with self.client() as cli:
            # Before first release: health_check is read-only and reports warn (missing)
            hc1 = assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput()))
            self.assertEqual(hc1.status, "warn")
            self.assertEqual(len(hc1.items), 1)
            self.assertEqual(hc1.items[0].severity, "warn")
            self.assertIn("missing", hc1.items[0].message)
            self.assertFalse((self.sandbox.project_dir / "AGENTS.md").exists())

            # After release: health_check reports ok (fresh)
            rel_out = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(rel_out.ok)
            hc2 = assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput()))
            self.assertEqual(hc2.status, "ok")

            # After corrupting last_release_status cache: health_check reports error
            status_file = self.sandbox.yscb_root / ".cache" / "agents-workflow" / "last_release_status.json"
            status_file.write_text(json.dumps({"ok": False, "errors": ["synthetic failure"]}), encoding="utf-8")
            hc3 = assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput()))
            self.assertEqual(hc3.status, "error")
            self.assertIn("synthetic failure", hc3.items[0].message)

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_auto_locale_templates_fallback_agents_lang_and_cache_invalidation(self) -> None:
        """Verify auto->core.locale inheritance, templates/{lang} + en + flat compat, AGENTS.md lang, and cache invalidation."""
        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        tmpl_root = cfg_aw / "templates"
        (tmpl_root / "en").mkdir(parents=True, exist_ok=True)
        (tmpl_root / "zh-TW").mkdir(parents=True, exist_ok=True)
        (tmpl_root / "en" / "dual.tmpl.md").write_text("# Dual EN\n\n## 1. Scope\n\nEN body.\n", encoding="utf-8")
        (tmpl_root / "zh-TW" / "dual.tmpl.md").write_text("# Dual ZH-TW\n\n## 1. 範疇\n\nZH-TW body.\n", encoding="utf-8")
        (tmpl_root / "en" / "en_only.tmpl.md").write_text("# EN Only\n\n## 1. Summary\n\nFallback EN.\n", encoding="utf-8")
        (tmpl_root / "flat_legacy.tmpl.md").write_text("# Flat Legacy\n\n## 1. Body\n\nFlat body.\n", encoding="utf-8")
        (cfg_aw / "contribute.json").write_text(
            json.dumps(
                {
                    "templates": {
                        "dual": {"source": "config://agents-workflow/templates/{lang}/dual.tmpl.md"},
                        "en_only": {"source": "config://agents-workflow/templates/en/en_only.tmpl.md"},
                        "flat_legacy": {"source": "config://agents-workflow/templates/flat_legacy.tmpl.md"},
                    }
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        core_cfg_path = self.sandbox.yscb_root / "config" / "core" / "config.project.json"
        core_cfg_doc = json.loads(core_cfg_path.read_text(encoding="utf-8")) if core_cfg_path.is_file() else {}
        core_cfg_doc["locale"] = ["zh-TW", "en"]
        core_cfg_path.write_text(json.dumps(core_cfg_doc, indent=2), encoding="utf-8")
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity"], "language": "auto"}, local=False)

        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        pub_tmpls = self.sandbox.yscb_root / "storage.local" / "agents-workflow" / "published" / "templates"
        agents_md = self.sandbox.project_dir / "AGENTS.md"

        with self.client() as cli:
            r1 = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r1.ok, f"Release 1 errors: {r1.errors}")
            ag_txt = agents_md.read_text(encoding="utf-8")
            self.assertIn("Traditional Chinese (繁體中文; do not mix Simplified Chinese)", ag_txt)
            self.assertIn("`zh-TW`", ag_txt)
            self.assertIn("ZH-TW body.", (pub_tmpls / "dual.tmpl.md").read_text(encoding="utf-8"))
            self.assertIn("Fallback EN.", (pub_tmpls / "en_only.tmpl.md").read_text(encoding="utf-8"))
            self.assertIn("Flat body.", (pub_tmpls / "flat_legacy.tmpl.md").read_text(encoding="utf-8"))

            # Unchanged release short-circuits
            r_noop = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput(force=False)))
            self.assertTrue(r_noop.ok)
            self.assertEqual(r_noop.written, ())

            # Changing core.locale invalidates short-circuit and switches AGENTS.md + templates to en
            self.set_module_config("core", {"locale": ["en"]}, local=True)
            r2 = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput(force=False)))
            self.assertTrue(r2.ok, f"Release 2 errors: {r2.errors}")
            self.assertIn("project://AGENTS.md", r2.written)
            self.assertIn("**English**", agents_md.read_text(encoding="utf-8"))
            self.assertIn("`en`", agents_md.read_text(encoding="utf-8"))
            self.assertIn("EN body.", (pub_tmpls / "dual.tmpl.md").read_text(encoding="utf-8"))

            # Explicit aw.language override takes precedence over core.locale
            self.set_module_config("agents-workflow", {"language": "zh-TW"}, local=True)
            r3 = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput(force=False)))
            self.assertTrue(r3.ok, f"Release 3 errors: {r3.errors}")
            self.assertIn("ZH-TW body.", (pub_tmpls / "dual.tmpl.md").read_text(encoding="utf-8"))
            self.assertIn("Fallback EN.", (pub_tmpls / "en_only.tmpl.md").read_text(encoding="utf-8"))

            # Creating higher-priority zh-TW/en_only.tmpl.md invalidates short-circuit and overrides en fallback
            (tmpl_root / "zh-TW" / "en_only.tmpl.md").write_text("# ZH-TW Override\n\n## 1. 摘要\n\nNew ZH-TW.\n", encoding="utf-8")
            r4 = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput(force=False)))
            self.assertTrue(r4.ok, f"Release 4 errors: {r4.errors}")
            self.assertIn("New ZH-TW.", (pub_tmpls / "en_only.tmpl.md").read_text(encoding="utf-8"))

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_autonum_post_if_pruning_per_target_literal_and_invalid_style(self) -> None:
        """Verify @{num}() runs after @{if} pruning with per-target counters, literal protection, and error diagnostics."""
        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        skill_dir = cfg_aw / "skills" / "num-demo"
        skill_dir.mkdir(parents=True, exist_ok=True)
        skill_md = skill_dir / "SKILL.md"
        skill_md.write_text(
            "---\n"
            "name: num-demo\n"
            "description: Auto-numbering verification skill.\n"
            "---\n"
            "# AutoNum Demo\n\n"
            "## @{num}() Intro\n"
            "### @{num}() Sub A\n"
            "@{if.begin}(module=\"nonexistent_mod_xyz\")\n"
            "## @{num}() Pruned Module Section\n"
            "@{if.end}()\n"
            "@{if.begin}(target=\"claude\")\n"
            "## @{num}() Claude Exclusive\n"
            "@{if.end}()\n"
            "## @{num}() Closing\n"
            "- @{num}(group=\"steps\", style=\"circled\") First\n"
            "- @{num}(group=\"steps\", style=\"circled\") Second\n"
            "- @{num}(group=\"rom\", style=\"roman\") One\n"
            "- @{num}(group=\"rom\", style=\"roman\") Two\n"
            "@{literal.begin}()\n"
            "## @{num}() Literal Example\n"
            "@{literal.end}()\n"
            "<!-- ## @{num}() Commented Out -->\n",
            encoding="utf-8",
        )
        (cfg_aw / "contribute.json").write_text(
            json.dumps({"skills": {"num-demo": {"source": "config://agents-workflow/skills/num-demo"}}}, indent=2),
            encoding="utf-8",
        )
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity", "claude"]}, local=False)
        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        cmp_ref = TaskRef(TaskId("agents-workflow.compile_cmd"), CompileCliInput, CompileCliOutput)

        with self.client() as cli:
            r_out = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r_out.ok, f"Release errors: {r_out.errors}")

            ag_txt = (self.sandbox.project_dir / ".agents" / "skills" / "num-demo" / "SKILL.md").read_text(encoding="utf-8")
            cl_txt = (self.sandbox.project_dir / ".claude" / "skills" / "num-demo" / "SKILL.md").read_text(encoding="utf-8")

            # Antigravity pruned both nonexistent_mod_xyz and target="claude": 1., 1.1, 2. (zero gap)
            self.assertIn("## 1. Intro", ag_txt)
            self.assertIn("### 1.1 Sub A", ag_txt)
            self.assertNotIn("Claude Exclusive", ag_txt)
            self.assertIn("## 2. Closing", ag_txt)
            self.assertIn("- ① First\n- ② Second", ag_txt)
            self.assertIn("- i One\n- ii Two", ag_txt)
            self.assertIn("## @{num}() Literal Example", ag_txt)
            self.assertIn("<!-- ## @{num}() Commented Out -->", ag_txt)

            # Claude kept target="claude" with independent counters: 1., 1.1, 2., 3. (zero gap)
            self.assertIn("## 1. Intro", cl_txt)
            self.assertIn("### 1.1 Sub A", cl_txt)
            self.assertIn("## 2. Claude Exclusive", cl_txt)
            self.assertIn("## 3. Closing", cl_txt)
            self.assertIn("## @{num}() Literal Example", cl_txt)

            # Negative path: unknown style triggers clean compile ERROR diagnostic
            skill_md.write_text(
                "---\nname: num-demo\ndescription: Bad style test.\n---\n## @{num}(style=\"bad_style\") Fail\n",
                encoding="utf-8",
            )
            c_bad = assert_outcome_ok(self, cli.call(cmp_ref, CompileCliInput()))
            self.assertFalse(c_bad.ok)
            self.assertTrue(any("bad_style" in err for err in c_bad.errors), f"Unexpected errors: {c_bad.errors}")

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_disable_model_invocation_projection_and_shared_dir_guard(self) -> None:
        """Verify target-aware disable-model-invocation injection for B-Strict explicit skills and shared-dir guard."""
        from agents_workflow.frontmatter import parse_frontmatter

        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)

        # 1. Disjoint skills dirs: claude (supported) vs codex (unsupported)
        self.set_module_config("agents-workflow", {"release_targets": ["claude", "codex"]}, local=False)
        with self.client() as cli:
            r1 = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r1.ok, f"Release errors: {r1.errors}")

            cl_auto = parse_frontmatter(
                (self.sandbox.project_dir / ".claude" / "skills" / "auto" / "SKILL.md").read_text(encoding="utf-8")
            )
            cx_auto = parse_frontmatter(
                (self.sandbox.project_dir / ".agents" / "skills" / "auto" / "SKILL.md").read_text(encoding="utf-8")
            )
            cl_pause = parse_frontmatter(
                (self.sandbox.project_dir / ".claude" / "skills" / "pause" / "SKILL.md").read_text(encoding="utf-8")
            )
            self.assertIs(cl_auto.fields.get("disable-model-invocation"), True)
            self.assertNotIn("disable-model-invocation", cx_auto.fields)
            self.assertNotIn("disable-model-invocation", cl_pause.fields)

        # 2. Shared skills dir: antigravity (supported) + codex (unsupported) -> conservative omit
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity", "codex"]}, local=False)
        with self.client() as cli:
            r2 = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r2.ok, f"Release errors: {r2.errors}")
            shared_audit = parse_frontmatter(
                (self.sandbox.project_dir / ".agents" / "skills" / "skill-audit" / "SKILL.md").read_text(encoding="utf-8")
            )
            self.assertNotIn("disable-model-invocation", shared_audit.fields)

        # 3. Single supported target: antigravity -> injects disable-model-invocation: true on B-Strict only
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity"]}, local=False)
        with self.client() as cli:
            r3 = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r3.ok, f"Release errors: {r3.errors}")
            ag_audit = parse_frontmatter(
                (self.sandbox.project_dir / ".agents" / "skills" / "skill-audit" / "SKILL.md").read_text(encoding="utf-8")
            )
            ag_pause = parse_frontmatter(
                (self.sandbox.project_dir / ".agents" / "skills" / "pause" / "SKILL.md").read_text(encoding="utf-8")
            )
            self.assertIs(ag_audit.fields.get("disable-model-invocation"), True)
            self.assertNotIn("disable-model-invocation", ag_pause.fields)


class TestCompilerStrictFrontmatter(WorkspaceTestFixture):
    """Verify Post-Stage-2 strict YAML scalar, angle-bracket, and length-cap gates in compiler."""

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_stage2_quoted_description_and_if_guard_pass(self) -> None:
        """File-head @{if} guard + quoted ': ' description with @{skill} passes compile and projects DMI."""
        from agents_workflow.frontmatter import parse_frontmatter

        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        skill_dir = cfg_aw / "skills" / "strict-ok"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            '@{if.begin}(target="antigravity")\n'
            "---\n"
            "name: strict-ok\n"
            "description: 'Explicit @{skill}(\"strict-ok\") ONLY (NEVER auto-trigger): quoted colon check.'\n"
            "---\n"
            "# Strict OK\n"
            "@{if.end}()\n",
            encoding="utf-8",
        )
        (cfg_aw / "contribute.json").write_text(
            json.dumps(
                {
                    "skills": {
                        "strict-ok": {
                            "source": "config://agents-workflow/skills/strict-ok",
                            "kind": "command",
                            "trigger": "explicit",
                        }
                    }
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity"]}, local=False)
        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        with self.client() as cli:
            r_out = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r_out.ok, f"Release errors: {r_out.errors}")
            out_txt = (self.sandbox.project_dir / ".agents" / "skills" / "strict-ok" / "SKILL.md").read_text(
                encoding="utf-8"
            )
            pfm = parse_frontmatter(out_txt)
            self.assertEqual(
                pfm.fields.get("description"),
                "Explicit /strict-ok ONLY (NEVER auto-trigger): quoted colon check.",
            )
            self.assertIs(pfm.fields.get("disable-model-invocation"), True)

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_unquoted_colon_in_description_fails_compile(self) -> None:
        """Unquoted ': ' in Post-Stage-2 description blocks compilation with fm:<sid> diagnostic."""
        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        skill_dir = cfg_aw / "skills" / "bad-colon"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            "---\n"
            "name: bad-colon\n"
            "description: Unquoted description: fails strict YAML.\n"
            "---\n"
            "# Bad Colon\n",
            encoding="utf-8",
        )
        (cfg_aw / "contribute.json").write_text(
            json.dumps(
                {"skills": {"bad-colon": {"source": "config://agents-workflow/skills/bad-colon"}}},
                indent=2,
            ),
            encoding="utf-8",
        )
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity"]}, local=False)
        cmp_ref = TaskRef(TaskId("agents-workflow.compile_cmd"), CompileCliInput, CompileCliOutput)
        with self.client() as cli:
            c_out = assert_outcome_ok(self, cli.call(cmp_ref, CompileCliInput()))
            self.assertFalse(c_out.ok)
            self.assertTrue(
                any("bad-colon" in err and "quote" in err.lower() for err in c_out.errors),
                f"Expected quote diagnostic for bad-colon, got: {c_out.errors}",
            )

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_description_angle_brackets_and_length_cap_rejected(self) -> None:
        """Descriptions containing '<', '>', or >1024 chars fail Stage-2 compile; 1024 chars passes."""
        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        skill_dir = cfg_aw / "skills" / "desc-guard"
        skill_dir.mkdir(parents=True, exist_ok=True)
        skill_md = skill_dir / "SKILL.md"
        (cfg_aw / "contribute.json").write_text(
            json.dumps(
                {"skills": {"desc-guard": {"source": "config://agents-workflow/skills/desc-guard"}}},
                indent=2,
            ),
            encoding="utf-8",
        )
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity"]}, local=False)
        cmp_ref = TaskRef(TaskId("agents-workflow.compile_cmd"), CompileCliInput, CompileCliOutput)

        with self.client() as cli:
            # 1. Angle bracket '>' rejected
            skill_md.write_text(
                '---\nname: desc-guard\ndescription: "Read large files (>150L)."\n---\n# Guard\n',
                encoding="utf-8",
            )
            c_gt = assert_outcome_ok(self, cli.call(cmp_ref, CompileCliInput()))
            self.assertFalse(c_gt.ok)
            self.assertTrue(any("desc-guard" in e and ">" in e for e in c_gt.errors), f"Errors: {c_gt.errors}")

            # 2. Angle bracket '<' rejected
            skill_md.write_text(
                '---\nname: desc-guard\ndescription: "Pass <slug> argument."\n---\n# Guard\n',
                encoding="utf-8",
            )
            c_lt = assert_outcome_ok(self, cli.call(cmp_ref, CompileCliInput()))
            self.assertFalse(c_lt.ok)
            self.assertTrue(any("desc-guard" in e and "<" in e for e in c_lt.errors), f"Errors: {c_lt.errors}")

            # 3. Exceeding 1024 chars rejected
            too_long = "a" * 1025
            skill_md.write_text(
                f'---\nname: desc-guard\ndescription: "{too_long}"\n---\n# Guard\n',
                encoding="utf-8",
            )
            c_len = assert_outcome_ok(self, cli.call(cmp_ref, CompileCliInput()))
            self.assertFalse(c_len.ok)
            self.assertTrue(any("desc-guard" in e and "1024" in e for e in c_len.errors), f"Errors: {c_len.errors}")

            # 4. Exactly 1024 chars passes
            exact_cap = "b" * 1024
            skill_md.write_text(
                f'---\nname: desc-guard\ndescription: "{exact_cap}"\n---\n# Guard\n',
                encoding="utf-8",
            )
            c_ok = assert_outcome_ok(self, cli.call(cmp_ref, CompileCliInput()))
            self.assertTrue(c_ok.ok, f"Expected 1024-char description to pass, got errors: {c_ok.errors}")
