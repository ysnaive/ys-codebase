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

from agents_workflow._cli_dtos import (
    CompileCliInput,
    CompileCliOutput,
    DevCheckFinding,
    DevCheckValidatorInput,
    DevCheckValidatorOutput,
    ReleaseCliInput,
    ReleaseReport,
    TargetListOutput,
    TargetMutateInput,
)
from agents_workflow.macro_parser import parse_macro_invocations


class _StubOrigin:
    def __init__(self, owner: str, contributors: tuple[str, ...]) -> None:
        self.final_owner = owner
        self.contributors = contributors


class _StubProv:
    def __init__(self, origins: dict[str, _StubOrigin]) -> None:
        self._origins = origins

    def origin_for(self, ptr: str) -> object:
        return self._origins.get(ptr)


class _StubAgg:
    def __init__(self, pts: dict[str, object], origins: dict[str, _StubOrigin]) -> None:
        self._pts = pts
        self.provenance = _StubProv(origins)

    def has_point(self, name: str) -> bool:
        return name in self._pts

    def decode_point(self, name: str, _tp: object) -> object:
        return self._pts[name]


class _StubCtx:
    def __init__(self, agg: _StubAgg) -> None:
        self._agg = agg

    def load_contributes(self) -> _StubAgg:
        return self._agg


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
        """Verify donor equivalence catches SKILL.md edits, binary edits, and new references/ files."""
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
        """Verify validator strips solely-owned installed steps while preserving multi-contributor workflows."""
        from yscb.agents_workflow.sdk import StepSpec, WorkflowSpec
        from agents_workflow.dev_validator import _validate_donor_workflow_contributes

        agg = _StubAgg(
            {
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
            },
            {
                "/steps/demo.old-step": _StubOrigin("demo", ("demo",)),
                "/steps/demo.keep": _StubOrigin("demo", ("demo",)),
                "/steps/base.init": _StubOrigin("base", ("base",)),
                "/workflows/demo.wf": _StubOrigin("demo", ("demo",)),
                "/workflows/base.shared": _StubOrigin("demo", ("base", "demo")),
            },
        )
        ctx = _StubCtx(agg)

        findings: list[DevCheckFinding] = []
        _validate_donor_workflow_contributes(
            ctx,  # type: ignore[arg-type]
            "demo",
            {
                "steps": {"demo.keep": {"title": "Keep", "summary": "Kept"}},
                "workflows": {"demo.wf": {"title": "Demo WF", "chain": ["demo.old-step"]}},
            },
            findings,
        )
        self.assertTrue(any(f.rule_id == "AW_WORKFLOW_INVALID" and "demo.old-step" in f.message for f in findings))

        findings_ok: list[DevCheckFinding] = []
        _validate_donor_workflow_contributes(
            ctx,  # type: ignore[arg-type]
            "demo",
            {
                "steps": {"demo.keep": {"title": "Keep", "summary": "Kept"}},
                "workflows": {"base.shared": {"title": "Shared", "chain": ["demo.keep"]}},
            },
            findings_ok,
        )
        self.assertEqual(findings_ok, [])

    def test_model_env_label_and_macro_path_donor_remap(self) -> None:
        """Verify YSCB_AGENT_MODEL fallback and eval_macro_path donor_uri_remap."""
        from core.surface.sdk import SemanticUri
        from yscb.agents_workflow.sdk import AwConfig, MacroCallItem, MacroEvalRequest
        from agents_workflow.builtins_macros import BuiltinMacroContext, _is_module_installed, eval_macro_path
        from agents_workflow.plan_engine import _resolve_model_label

        class _EnvCtx:
            def __init__(self, env: dict[str, str]) -> None:
                self.caller_env = env

        self.assertEqual(_resolve_model_label(_EnvCtx({"YSCB_AGENT_MODEL": "Gemini-Test"}), None), "Gemini-Test")  # type: ignore[arg-type]
        self.assertEqual(_resolve_model_label(_EnvCtx({"YSCB_AGENT_MODEL": "Gemini-Test"}), "Explicit"), "Explicit")  # type: ignore[arg-type]
        self.assertEqual(_resolve_model_label(_EnvCtx({}), None), "Unknown")  # type: ignore[arg-type]

        class _PathVfs:
            def exists(self, uri: SemanticUri) -> bool:
                return str(uri) in {
                    "module.source://fresh/manifest.json",
                    "module.source://fresh/docs/guide.md",
                    "module.source://fresh/assets/a.txt",
                }

            def try_get_physical_path(self, uri: SemanticUri) -> str:
                if uri.scheme == "project":
                    return "/ws"
                if uri.scheme == "module":
                    return f"/ws/yscb/.modules/{uri.rel_path}"
                return f"/ws/yscb/source/{uri.rel_path}"

        class _PathCtx:
            vfs = _PathVfs()

            def call(self, ref: object, req: object) -> object:
                from types import SimpleNamespace

                tid = str(getattr(ref, "task_id", ""))
                if tid == "core.config.inspect":
                    return SimpleNamespace(ok=True, value=SimpleNamespace(data={"effective": {}, "schema": None}))
                if tid == "core.compile_contracts":
                    return SimpleNamespace(
                        ok=True,
                        value=SimpleNamespace(
                            config_schema={
                                "type": "object",
                                "properties": {"testing": {"type": "boolean", "default": True}},
                            }
                        ),
                    )
                return SimpleNamespace(ok=False, value=None)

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
            donor_uri_remap=("fresh", d_root),
        )
        self.assertTrue(_is_module_installed(mctx, "fresh"))
        self.assertFalse(_is_module_installed(mctx, "not-installed"))
        from agents_workflow.builtins_macros import _inspect_module_config

        fresh_eff, fresh_sc = _inspect_module_config(mctx, "fresh")
        self.assertIsNotNone(fresh_sc)
        self.assertEqual(fresh_eff, {"testing": True})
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

    def test_dev_validator_multi_contrib_chain_and_include_guard(self) -> None:
        """Verify per-element chain strip on multi-contributor workflows and eval_macro_include @/ guard."""
        from core.surface.sdk import SemanticUri
        from yscb.agents_workflow.sdk import AwConfig, MacroCallItem, MacroEvalRequest, StepSpec, WorkflowSpec
        from agents_workflow.builtins_macros import BuiltinMacroContext, eval_macro_include
        from agents_workflow.dev_validator import _validate_donor_workflow_contributes

        agg = _StubAgg(
            {
                "steps": {
                    "base.s1": StepSpec(title="S1", summary="Base"),
                    "demo.s2": StepSpec(title="S2", summary="Demo"),
                    "extra.s3": StepSpec(title="S3", summary="Extra"),
                },
                "workflows": {
                    "shared.wf": WorkflowSpec(title="Shared", summary="", chain=("base.s1", "demo.s2", "extra.s3")),
                },
                "wires": (),
            },
            {
                "/steps/base.s1": _StubOrigin("base", ("base",)),
                "/steps/demo.s2": _StubOrigin("demo", ("demo",)),
                "/steps/extra.s3": _StubOrigin("extra", ("extra",)),
                "/workflows/shared.wf": _StubOrigin("extra", ("base", "demo", "extra")),
                "/workflows/shared.wf/chain/0": _StubOrigin("base", ("base",)),
                "/workflows/shared.wf/chain/1": _StubOrigin("demo", ("demo",)),
                "/workflows/shared.wf/chain/2": _StubOrigin("extra", ("extra",)),
            },
        )

        findings_ok: list[DevCheckFinding] = []
        _validate_donor_workflow_contributes(
            _StubCtx(agg),  # type: ignore[arg-type]
            "demo",
            {
                "steps": {"demo.s2": {"title": "S2", "summary": "Demo"}},
                "workflows": {"shared.wf": {"title": "Shared", "chain": ["demo.s2"]}},
            },
            findings_ok,
        )
        self.assertEqual(findings_ok, [])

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

    def test_standalone_macro_affix_and_list_output_names(self) -> None:
        """Verify standalone macro affix fallback and run_aw_list output filenames."""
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
            patch("agents_workflow.packaging_cli._load_locale_key_sets", return_value=(frozenset(), [])),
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

    def test_non_cacheable_release_bypasses_short_circuit(self) -> None:
        """Verify release_manifest with non_cacheable=True never short-circuits."""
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

    def test_load_locale_key_sets_respects_donor_overlay(self) -> None:
        """Verify _load_locale_key_sets reads donor_overlay locales when validating agents-workflow source."""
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
        def_k, diags = _load_locale_key_sets(_FakeCtx(), targets, ("t1",), donor_overlay=overlay)  # type: ignore[arg-type]
        self.assertEqual(diags, [])
        self.assertIn("new_key", def_k)

    def test_merge_donor_overlay_strips_deleted_assets_by_provenance(self) -> None:
        """Deleted donor skills, standards, and skill override keys are stripped using provenance."""
        from core.surface.sdk import SemanticUri
        from yscb.agents_workflow.sdk import AssetSpec, SkillSpec
        from agents_workflow.compiler_state import DonorCompileOverlay, _LoadedPackagingState, _merge_donor_overlay

        prov = _StubProv(
            {
                "/skills/stale-skill": _StubOrigin("donor", ("donor",)),
                "/skills/shared-skill": _StubOrigin("donor", ("base", "donor")),
                "/skills/shared-skill/references/donor_ref.md": _StubOrigin("donor", ("donor",)),
                "/skills/shared-skill/references/base_ref.md": _StubOrigin("base", ("base",)),
                "/standards/stale.md": _StubOrigin("donor", ("donor",)),
                "/standards/base.md": _StubOrigin("base", ("base",)),
            }
        )
        base_state = _LoadedPackagingState(
            skills={
                "stale-skill": SkillSpec(source=SemanticUri("module", "donor/skills/stale")),
                "shared-skill": SkillSpec(
                    source=SemanticUri("module", "base/skills/shared"),
                    references={
                        "donor_ref.md": SemanticUri("module", "donor/refs/donor_ref.md"),
                        "base_ref.md": SemanticUri("module", "base/refs/base_ref.md"),
                    },
                ),
            },
            standards={
                "stale.md": AssetSpec(source=SemanticUri("module", "donor/std/stale.md")),
                "base.md": AssetSpec(source=SemanticUri("module", "base/std/base.md")),
            },
            templates={},
            tokens={},
            inserts=(),
            insert_owners=(),
            macros={},
            targets={},
            provenance=prov,
        )
        merged = _merge_donor_overlay(
            base_state,
            DonorCompileOverlay(
                module_id="donor",
                source_root_uri="module.source://donor",
                raw_contributes={"skills": {}, "standards": {}},
            ),
        )
        self.assertNotIn("stale-skill", merged.skills)
        self.assertNotIn("stale.md", merged.standards)
        self.assertIn("base.md", merged.standards)
        self.assertIn("shared-skill", merged.skills)
        self.assertNotIn("donor_ref.md", merged.skills["shared-skill"].references)
        self.assertIn("base_ref.md", merged.skills["shared-skill"].references)

    def test_vfs_json_cache_records_deps_and_validation_cache_racy_clean_hashes(self) -> None:
        """Verify json_cache hit records module_text_reads, empty root_key skips cache, and racy-clean uses written_at_ns."""
        from types import SimpleNamespace
        from core.surface.sdk import SemanticUri
        from agents_workflow._vfs_cache import (
            BoundedFifoMap,
            ModuleVfsCache,
            begin_compile_dep_recorder,
            begin_module_vfs_cache_scope,
            vfs_read_json_cached,
        )
        from agents_workflow._validation_cache import (
            ValidationDiskEntry,
            revalidate_validation_disk_entry,
            revalidate_vfs_probes,
        )

        files: dict[str, bytes] = {
            "module://demo/data.json": b'{"k": 1}',
            "config://demo/cfg.txt": b"aaaa",
        }
        mtimes: dict[str, int] = {
            "module://demo/data.json": 10_000_000_000,
            "config://demo/cfg.txt": 10_000_000_000,
        }
        read_count = 0

        class _Vfs:
            def __init__(self, root_phys: object) -> None:
                self._root = root_phys

            def try_get_physical_path(self, _u: SemanticUri) -> object:
                return self._root

            def read_text(self, u: SemanticUri | str) -> str:
                nonlocal read_count
                read_count += 1
                return files[str(u)].decode("utf-8")

            def read_bytes(self, u: SemanticUri | str) -> bytes:
                return files[str(u)]

            def stat(self, u: SemanticUri | str) -> object:
                s = str(u)
                if s not in files:
                    return SimpleNamespace(exists=False, is_dir=False, size_bytes=0, mtime_ns=0)
                return SimpleNamespace(exists=True, is_dir=False, size_bytes=len(files[s]), mtime_ns=mtimes[s])

        ctx = SimpleNamespace(vfs=_Vfs("/ws/.modules"))
        cache = ModuleVfsCache()
        uri = SemanticUri("module", "demo/data.json")
        with begin_module_vfs_cache_scope(ctx, cache):  # type: ignore[arg-type]
            self.assertEqual(vfs_read_json_cached(ctx, uri), {"k": 1})  # type: ignore[arg-type]
            self.assertEqual(read_count, 1)
            with begin_compile_dep_recorder() as rec:
                self.assertEqual(vfs_read_json_cached(ctx, uri), {"k": 1})  # type: ignore[arg-type]
            self.assertEqual(read_count, 1)
            self.assertEqual(rec.module_text_reads.get("demo/data.json"), '{"k": 1}')

        # Empty root_key must bypass json_cache so unresolvable workspaces never share entries
        ctx_no_root = SimpleNamespace(vfs=_Vfs(None))
        with begin_module_vfs_cache_scope(ctx_no_root, cache):  # type: ignore[arg-type]
            vfs_read_json_cached(ctx_no_root, uri)  # type: ignore[arg-type]
            vfs_read_json_cached(ctx_no_root, uri)  # type: ignore[arg-type]
        self.assertEqual(read_count, 3)

        # Racy-clean uses entry.written_at_ns (not now_ns): same size + same mtime within 2s MUST hash and detect edit
        import hashlib

        cfg_stat = (True, False, 4, 10_000_000_000)
        orig_h = hashlib.blake2b(b"aaaa", digest_size=16).hexdigest()
        self.assertTrue(
            revalidate_vfs_probes(
                ctx,  # type: ignore[arg-type]
                file_stats=(("config://demo/cfg.txt", cfg_stat),),
                exists_probes=(),
                dir_entries=(),
                file_hashes={"config://demo/cfg.txt": orig_h},
                written_at_ns=10_500_000_000,
            )
        )
        files["config://demo/cfg.txt"] = b"bbbb"  # same byte size, same mtime!
        self.assertFalse(
            revalidate_vfs_probes(
                ctx,  # type: ignore[arg-type]
                file_stats=(("config://demo/cfg.txt", cfg_stat),),
                exists_probes=(),
                dir_entries=(),
                file_hashes={"config://demo/cfg.txt": orig_h},
                written_at_ns=10_500_000_000,
            )
        )
        # Module entry within 2s of written_at_ns MUST hash even though wall-clock now_ns is years ahead
        mod_entry = ValidationDiskEntry(
            diagnostics=(),
            file_stats=(),
            exists_probes=(),
            dir_entries=(),
            config_fingerprints=(),
            module_text_hashes=(("demo/data.json", (True, False, 8, 10_000_000_000), hashlib.blake2b(b'{"k": 1}', digest_size=16).hexdigest()),),
            module_bytes_hashes=(),
            module_exists_probes=(),
            module_dir_entries=(),
            written_at_ns=10_500_000_000,
        )
        files["module://demo/data.json"] = b'{"k": 2}'  # same byte size, same mtime
        self.assertFalse(
            revalidate_validation_disk_entry(
                ctx,  # type: ignore[arg-type]
                mod_entry,
                lambda _c, _m: ({}, None),
                lambda _e, _s: "",
            )
        )
        # BoundedFifoMap enforces cap cleanly without pop(next(iter(...)))
        fifo: BoundedFifoMap[int, str] = BoundedFifoMap(max_entries=2)
        fifo.put(1, "a")
        fifo.put(2, "b")
        fifo.put(3, "c")
        self.assertEqual(len(fifo), 2)
        self.assertEqual(fifo.lookup(1), (False, None))
        self.assertEqual(fifo.lookup(3), (True, "c"))

    def test_releaser_restores_readonly_on_delete_error_and_self_uninstall_cleanup(self) -> None:
        """Releaser restores readonly space in finally on delete error; self-uninstall cleans managed files and soft-unmerges."""
        from types import SimpleNamespace
        from unittest.mock import patch
        from core.surface.sdk import SemanticUri
        from yscb.agents_workflow.sdk import AwConfig
        from agents_workflow.compiler_state import CompiledFileArtifact, CompiledWorkspaceBundle, _LoadedPackagingState
        from agents_workflow.releaser import MANIFEST_URI, cleanup_on_self_uninstall, materialize_workspace_bundle

        retired_uri = "project://.agents/skills/old-skill/SKILL.md"
        manifest_doc = {
            "schema_version": 1,
            "files": {
                retired_uri: {"sha256": "abc", "tier": 2, "kind": "skill_md", "marker": ""},
            },
        }
        dynamic_ro_calls: list[tuple[str, ...]] = []

        class _Spaces:
            def set_dynamic(self, name: str, spec: object) -> None:
                if name == "readonly":
                    dynamic_ro_calls.append(tuple(str(e) for e in getattr(spec, "entries", ())))

            def clear_dynamic(self, _name: str) -> None:
                return None

        class _FailDelVfs:
            def exists(self, u: SemanticUri) -> bool:
                return str(u) in (str(MANIFEST_URI), retired_uri)

            def read_text(self, u: SemanticUri) -> str:
                if str(u) == str(MANIFEST_URI):
                    return json.dumps(manifest_doc)
                return ""

            def delete_through_readonly(self, _u: SemanticUri, recursive: bool = False) -> None:
                _ = recursive
                raise OSError("delete failure")

        ctx = SimpleNamespace(vfs=_FailDelVfs(), spaces=_Spaces(), load_config=lambda _cls: AwConfig())
        empty_bundle = CompiledWorkspaceBundle((), ("antigravity",), frozenset(), {}, (), ())
        empty_state = _LoadedPackagingState({}, {}, {}, {}, (), (), {}, {})

        with (
            patch("agents_workflow.releaser._load_packaging_state", return_value=empty_state),
            patch("agents_workflow.releaser.compile_workspace_bundle", return_value=empty_bundle),
        ):
            with self.assertRaisesRegex(OSError, "delete failure"):
                materialize_workspace_bundle(ctx, force=True, dry_run=False)  # type: ignore[arg-type]
        self.assertEqual(len(dynamic_ro_calls), 2)
        self.assertIn("project://.agents/skills/old-skill", dynamic_ro_calls[0])
        self.assertNotIn("project://.agents/skills/old-skill", dynamic_ro_calls[1])

        # Verify dry_run writes zero files while reporting planned writes and removals
        dry_writes: list[str] = []
        dry_bundle = CompiledWorkspaceBundle(
            artifacts=(CompiledFileArtifact(SemanticUri("project", ".agents/skills/new-skill/SKILL.md"), 2, "skill_md", b"hi"),),
            active_targets=("antigravity",),
            live_skills=frozenset({"new-skill"}),
            eff_skill_names={"new-skill": "new-skill"},
            managed_skill_dir_rels=(".agents/skills/new-skill",),
            diagnostics=(),
        )

        class _DryVfs(_FailDelVfs):
            def stat(self, _u: SemanticUri) -> object:
                return SimpleNamespace(exists=False, is_dir=False, size_bytes=0, mtime_ns=0)

            def write_text_through_readonly(self, u: SemanticUri, _t: str) -> None:
                dry_writes.append(str(u))

            def write_json(self, u: SemanticUri, _obj: object) -> None:
                dry_writes.append(str(u))

        dry_ctx = SimpleNamespace(vfs=_DryVfs(), spaces=_Spaces(), load_config=lambda _cls: AwConfig())
        with (
            patch("agents_workflow.releaser._load_packaging_state", return_value=empty_state),
            patch("agents_workflow.releaser.compile_workspace_bundle", return_value=dry_bundle),
        ):
            rep_dry = materialize_workspace_bundle(dry_ctx, force=False, dry_run=True)  # type: ignore[arg-type]
        self.assertTrue(rep_dry.ok)
        self.assertTrue(rep_dry.dry_run)
        self.assertEqual(dry_writes, [])
        self.assertIn("project://.agents/skills/new-skill/SKILL.md", rep_dry.written)
        self.assertIn(retired_uri, rep_dry.removed)

        # Verify cleanup_on_self_uninstall soft-unmerges Tier 1 and deletes Tier 2/3 + manifest
        uninst_files: dict[str, str] = {
            str(MANIFEST_URI): json.dumps(
                {
                    "schema_version": 1,
                    "files": {
                        "project://AGENTS.md": {"kind": "entry_inject", "marker": "YSCB_AGENTS"},
                        "project://ONLY_MANAGED.md": {"kind": "entry_inject", "marker": "YSCB_AGENTS"},
                        "project://.agents/skills/demo/SKILL.md": {"kind": "skill_md", "marker": ""},
                    },
                }
            ),
            "project://AGENTS.md": "<!-- === YSCB_AGENTS BEGIN === -->\nmanaged\n<!-- === YSCB_AGENTS END === -->\n\nCustom user notes.\n",
            "project://ONLY_MANAGED.md": "<!-- === YSCB_AGENTS BEGIN === -->\nmanaged\n<!-- === YSCB_AGENTS END === -->\n",
            "project://.agents/skills/demo/SKILL.md": "---\nname: demo\n---\n",
        }

        class _UninstVfs:
            def exists(self, u: SemanticUri) -> bool:
                return str(u) in uninst_files

            def read_text(self, u: SemanticUri) -> str:
                return uninst_files[str(u)]

            def write_text(self, u: SemanticUri, text: str) -> None:
                uninst_files[str(u)] = text

            def iter_entries(self, _u: SemanticUri, recursive: bool = False) -> tuple[SemanticUri, ...]:
                _ = recursive
                return ()

            def delete_through_readonly(self, u: SemanticUri, recursive: bool = False) -> None:
                _ = recursive
                uninst_files.pop(str(u), None)

        cleanup_on_self_uninstall(SimpleNamespace(vfs=_UninstVfs()))  # type: ignore[arg-type]
        self.assertEqual(uninst_files.get("project://AGENTS.md"), "Custom user notes.\n")
        self.assertNotIn("project://ONLY_MANAGED.md", uninst_files)
        self.assertNotIn("project://.agents/skills/demo/SKILL.md", uninst_files)
        self.assertNotIn(str(MANIFEST_URI), uninst_files)

    def test_module_three_tier_cache_invalidation(self) -> None:
        """Verify AgentsWorkflowModule._clear_caches clears Region, ModuleVfs, and CompileBundle caches together."""
        from module_entry import AgentsWorkflowModule
        from agents_workflow.compiler_state import CompiledWorkspaceBundle
        from agents_workflow.compiler import _CachedBundleEntry
        from agents_workflow._vfs_cache import CompileDependencyRecorder

        mod = AgentsWorkflowModule()
        rc = mod._get_region_cache()
        vc = mod._get_module_vfs_cache()
        cc = mod._get_compile_cache()
        self.assertIs(rc, mod._get_region_cache())
        self.assertIs(vc, mod._get_module_vfs_cache())
        self.assertIs(cc, mod._get_compile_cache())

        rc.entries[("h", ())] = ("h", ())
        vc._snap.text_cache.put(("/r", "a.txt"), "hello")
        cc._snap.entries.put("k", _CachedBundleEntry(CompiledWorkspaceBundle((), (), frozenset(), {}, (), ()), CompileDependencyRecorder(), ()))
        self.assertEqual(len(rc.entries), 1)
        self.assertEqual(len(vc._snap.text_cache), 1)
        self.assertEqual(len(cc._snap.entries), 1)

        mod._clear_caches()
        self.assertEqual(len(rc.entries), 0)
        self.assertEqual(len(vc._snap.text_cache), 0)
        self.assertEqual(len(cc._snap.entries), 0)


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
