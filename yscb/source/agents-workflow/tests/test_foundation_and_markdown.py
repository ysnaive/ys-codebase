"""Unit and integration tests for agents-workflow 2.0 foundation, SDK, and AW_VERIFY_MARKDOWN_REF."""

from __future__ import annotations

import json
from types import SimpleNamespace

from core.surface.sdk import SemanticUri, TaskRef
from core.surface.sdk.advanced import TaskId
from dev.testing import (
    LogicalTestFixture,
    TestRequirement,
    WorkspaceTestFixture,
    assert_outcome_ok,
    requires,
    test_timeout,
)

import yscb.agents_workflow.sdk as aw_sdk

from agents_workflow._cli_dtos import CompileCliInput, CompileCliOutput
from agents_workflow.affix import normalize_affix_token, resolve_effective_skill_names
from agents_workflow.builtins_macros import (
    BuiltinMacroContext,
    eval_macro_locale,
    eval_macro_skill,
    eval_macro_slot,
    eval_macro_task,
)
from agents_workflow.frontmatter import (
    has_frontmatter_delimiters,
    parse_frontmatter,
    rewrite_frontmatter_name,
    upsert_frontmatter_bool,
)
from agents_workflow.macro_parser import parse_macro_invocations
from agents_workflow.markdown_verifier import _heading_matches


class TestAwFoundationPrimitives(LogicalTestFixture):
    """Pure logic tests for frontmatter, affix, and extract_active_requirement_ids."""

    def test_frontmatter_parse_duplicate_reject_and_rewrite(self) -> None:
        raw = (
            "---\n"
            "name: plan\n"
            "description: >\n"
            "  Plan and drive\n"
            "  workflow steps.\n"
            "allowed-tools: Read, Grep\n"
            "disable-model-invocation: true\n"
            "---\n"
            "# Plan\n"
        )
        self.assertTrue(has_frontmatter_delimiters(raw))
        parsed = parse_frontmatter(raw)
        self.assertEqual(parsed.fields["name"], "plan")
        self.assertEqual(parsed.fields["description"], "Plan and drive workflow steps.")
        self.assertIs(parsed.fields["disable-model-invocation"], True)
        rewritten = rewrite_frontmatter_name(raw, "yscb-plan")
        self.assertIn("name: yscb-plan\n", rewritten)
        self.assertTrue(rewritten.endswith("# Plan\n"))

        dup = "---\nname: a\nname: b\n---\nbody\n"
        with self.assertRaises(ValueError):
            parse_frontmatter(dup)
        unexpanded = "---\nname: a\n@{if.begin}(target=\"claude\")\n---\nbody\n"
        self.assertTrue(has_frontmatter_delimiters(unexpanded))
        with self.assertRaises(ValueError):
            parse_frontmatter(unexpanded)

        base_fm = "---\nname: demo\ndescription: Explicit demo.\n---\n# Demo\n"
        injected = upsert_frontmatter_bool(base_fm, "disable-model-invocation", True)
        self.assertIs(parse_frontmatter(injected).fields["disable-model-invocation"], True)
        self.assertIn("disable-model-invocation: true\n---", injected)
        # Idempotent when key already exists (even with different value)
        self.assertEqual(upsert_frontmatter_bool(injected, "disable-model-invocation", False), injected)
        # Preserves CRLF line endings
        crlf_fm = "---\r\nname: demo\r\ndescription: Explicit demo.\r\n---\r\n# Demo\r\n"
        crlf_inj = upsert_frontmatter_bool(crlf_fm, "disable-model-invocation", True)
        self.assertIn("disable-model-invocation: true\r\n---", crlf_inj)
        with self.assertRaises(ValueError):
            upsert_frontmatter_bool("# No frontmatter\n", "disable-model-invocation", True)

    def test_affix_five_step_normalization_and_collision(self) -> None:
        self.assertEqual(normalize_affix_token("yscb", kind="prefix"), "yscb-")
        self.assertEqual(normalize_affix_token("yscb-", kind="prefix"), "yscb-")
        self.assertEqual(normalize_affix_token("v2", kind="postfix"), "-v2")
        mapped = resolve_effective_skill_names(
            {"plan": True, "yscb-demo-manual": True, "how-to-yscb": False},
            prefix="yscb",
            postfix="v2",
        )
        self.assertEqual(mapped["plan"], "yscb-plan-v2")
        self.assertEqual(mapped["yscb-demo-manual"], "yscb-demo-manual-v2")
        self.assertEqual(mapped["how-to-yscb"], "how-to-yscb")

        with self.assertRaises(ValueError):
            resolve_effective_skill_names({"plan": True, "yscb-plan": True}, prefix="yscb")
        with self.assertRaises(ValueError):
            normalize_affix_token("Bad_Prefix", kind="prefix")

    def test_extract_active_requirement_ids_strips_noise(self) -> None:
        md = (
            "# Spec\n"
            "- Active: FR-01, EC-02, NFR-03\n"
            "- Dropped: ~~FR-99~~ and `EC-88`\n"
            "<!-- FR-77 ignored -->\n"
            "```markdown\n"
            "FR-66 inside fence\n"
            "```\n"
        )
        self.assertEqual(
            aw_sdk.extract_active_requirement_ids(md),
            frozenset({"FR-01", "EC-02", "NFR-03"}),
        )

    def test_heading_semantic_match_cjk_negation_nested_literal_and_slot_join(self) -> None:
        # Semantic heading match & CJK negation parity
        self.assertTrue(_heading_matches("1. 自動化測試案例與需求追溯表 (Automated Test Cases)", "1. 自動化測試"))
        self.assertFalse(_heading_matches("2. 邊界與異常情況", "2. 完全無關"))
        self.assertFalse(_heading_matches("2. 邊界與異常情況", "2. 隨意標題"))
        self.assertFalse(_heading_matches("3. 非功能需求 (Non-Functional Requirements)", "3. 功能需求"))
        self.assertTrue(_heading_matches("3. 非功能需求 (Non-Functional Requirements)", "3. 非功能需求"))

        # Nested @{literal} shield containing @{if.end}() and @{if.else}() inside @{if}
        specs = {
            "literal": aw_sdk.MacroSpec(
                task=TaskId("agents-workflow.macro_literal"), kind="span", stage="stage2", parse_inner=False
            ),
            "if": aw_sdk.MacroSpec(
                task=TaskId("agents-workflow.macro_if"),
                kind="span",
                stage="stage2",
                parse_inner=True,
                params=(aw_sdk.MacroParamSpec("target", "str", False, ""),),
            ),
        }
        nested_src = (
            "@{if.begin}(target=\"claude\")\n"
            "before\n"
            "@{literal.begin}()\n"
            "example @{if.else}() and @{if.end}() verbatim\n"
            "@{literal.end}()\n"
            "after\n"
            "@{if.end}()\n"
        )
        invs, diags = parse_macro_invocations(nested_src, specs, stage="stage2")
        self.assertEqual(diags, ())
        self.assertEqual(len(invs), 1)
        self.assertEqual(invs[0].macro_name, "if")
        self.assertEqual([b.clause for b in invs[0].branches], ["begin"])
        self.assertIn("example @{if.else}() and @{if.end}() verbatim", invs[0].branches[0].raw_body)
        self.assertIn("after\n", invs[0].branches[0].raw_body)

        # eval_macro_slot: table-row single-newline join vs prose double-newline join
        dummy_locale = SimpleNamespace(
            translate=lambda key, chain=(), params=None: (
                f"/{params['name']}" if key == "agent_syntax.skill_trigger" and params else f"{key}:{','.join(chain)}"
            )
        )
        dummy_ctx = SimpleNamespace(locale=dummy_locale)
        mctx = BuiltinMacroContext(
            ctx=dummy_ctx,  # type: ignore[arg-type]
            aw_config=aw_sdk.AwConfig(release_targets=(), language="zh"),
            tokens={"TBL": aw_sdk.TokenSpec(), "PROSE": aw_sdk.TokenSpec()},
            inserts=(
                aw_sdk.InsertSpec(token="TBL", mode="below", const="| A | 1 |"),
                aw_sdk.InsertSpec(token="TBL", mode="below", const="| B | 2 |"),
                aw_sdk.InsertSpec(token="PROSE", mode="below", const="## Part A\nAlpha."),
                aw_sdk.InsertSpec(token="PROSE", mode="below", const="## Part B\nBeta."),
            ),
            insert_owners=("mod1", "mod2", "mod1", "mod2"),
            targets={},
            skills={},
            live_skills=frozenset({"plan"}),
            eff_skill_names={"plan": "yscb-plan"},
            locale_def_keys=frozenset({"agent_tool.view_file"}),
        )
        src_u = SemanticUri.parse("project://doc.md")
        slot_res = eval_macro_slot(
            mctx,
            aw_sdk.MacroEvalRequest(
                macro_name="slot",
                stage="stage1",
                items=(
                    aw_sdk.MacroCallItem("c_tbl", src_u, src_u, 1, "prose", (), args=("TBL",)),
                    aw_sdk.MacroCallItem("c_prose", src_u, src_u, 2, "prose", (), args=("PROSE",)),
                ),
            ),
        )
        self.assertEqual(slot_res.diagnostics, ())
        self.assertEqual(slot_res.values["c_tbl"], "| A | 1 |\n| B | 2 |")
        self.assertEqual(slot_res.values["c_prose"], "## Part A\nAlpha.\n\n## Part B\nBeta.")

        # Empty active_targets fallback for locale and skill macros
        loc_res = eval_macro_locale(
            mctx,
            aw_sdk.MacroEvalRequest(
                macro_name="locale",
                stage="stage2",
                items=(aw_sdk.MacroCallItem("c_loc", src_u, src_u, 1, "prose", (), args=("agent_tool.view_file",)),),
            ),
        )
        self.assertEqual(loc_res.values["c_loc"], "agent_tool.view_file:zh,en")
        sk_res = eval_macro_skill(
            mctx,
            aw_sdk.MacroEvalRequest(
                macro_name="skill",
                stage="stage2",
                items=(aw_sdk.MacroCallItem("c_sk", src_u, src_u, 1, "prose", (), args=("plan",)),),
            ),
        )
        self.assertEqual(sk_res.values["c_sk"], "/yscb-plan")

    def test_macro_task_four_details_cli_prefix_and_static_guards(self) -> None:
        aw_idx = {
            "module_id": "agents-workflow",
            "module_aliases": ["aw"],
            "tasks": [
                {
                    "task_id": "agents-workflow.plan_check",
                    "command_path": ["plan", "check"],
                    "exposure": "cli_and_sdk",
                    "security_tier": "safe",
                    "summary": "Re-verify passed steps",
                    "args": [{"name": "plan", "type": "str", "required": False, "summary": "Plan selector"}],
                    "options": [
                        {"short": "p", "long_name": "plan", "type": "str", "required": False, "summary": "Override"},
                        {"short": None, "long_name": "model", "type": "str", "required": False, "summary": "Model name"},
                    ],
                },
                {
                    "task_id": "agents-workflow.verify_markdown",
                    "command_path": [],
                    "exposure": "sdk_only",
                    "security_tier": "safe",
                    "summary": "Internal SDK verifier",
                },
            ],
        }
        core_idx = {
            "module_id": "core",
            "module_aliases": [],
            "tasks": [
                {
                    "task_id": "core.status",
                    "command_path": ["status"],
                    "exposure": "cli_and_sdk",
                    "security_tier": "safe",
                    "summary": "Show workspace status",
                    "args": [],
                    "options": [],
                },
                {
                    "task_id": "core.watcher",
                    "command_path": [],
                    "exposure": "cli_and_sdk",
                    "security_tier": "safe",
                    "summary": "Daemon watcher",
                },
            ],
        }

        def _make_mctx(host_dir: str, proj_dir: str, cli_prefix: str = "auto", donor: tuple[str, dict] | None = None) -> BuiltinMacroContext:
            vfs_files = {
                "module://agents-workflow/tasks.index.json": json.dumps(aw_idx),
                "module://core/tasks.index.json": json.dumps(core_idx),
            }
            phys_map = {"yscb.host://": host_dir, "project://": proj_dir}
            fake_vfs = SimpleNamespace(
                exists=lambda u: str(u) in vfs_files,
                read_text=lambda u: vfs_files[str(u)],
                try_get_physical_path=lambda u: phys_map.get(str(u)),
            )
            return BuiltinMacroContext(
                ctx=SimpleNamespace(vfs=fake_vfs),  # type: ignore[arg-type]
                aw_config=aw_sdk.AwConfig(release_targets=(), language="zh", cli_prefix=cli_prefix),
                tokens={},
                inserts=(),
                insert_owners=(),
                targets={},
                skills={},
                live_skills=frozenset(),
                eff_skill_names={},
                locale_def_keys=frozenset(),
                donor_tasks_index=donor,
            )

        src_u = SemanticUri.parse("project://doc.md")
        # 1. Nested cabin host_dir (project/core_v2) + all 4 details + alias=False + core.* no group prefix
        m_nest = _make_mctx("/repo/core_v2", "/repo")
        res = eval_macro_task(
            m_nest,
            aw_sdk.MacroEvalRequest(
                macro_name="task",
                stage="stage2",
                items=(
                    aw_sdk.MacroCallItem("c_cmd", src_u, src_u, 1, "prose", (), args=("agents-workflow.plan_check",)),
                    aw_sdk.MacroCallItem("c_noalias", src_u, src_u, 2, "prose", (), args=("agents-workflow.plan_check", "cmd", False)),
                    aw_sdk.MacroCallItem("c_usage", src_u, src_u, 3, "prose", (), args=("agents-workflow.plan_check", "usage")),
                    aw_sdk.MacroCallItem("c_brief", src_u, src_u, 4, "prose", (), args=("agents-workflow.plan_check", "brief")),
                    aw_sdk.MacroCallItem("c_full", src_u, src_u, 5, "prose", (), args=("agents-workflow.plan_check", "full")),
                    aw_sdk.MacroCallItem("c_core", src_u, src_u, 6, "prose", (), args=("core.status",)),
                ),
            ),
        )
        self.assertEqual(res.diagnostics, ())
        self.assertEqual(res.values["c_cmd"], "python core_v2/yscb.py aw plan check")
        self.assertEqual(res.values["c_noalias"], "python core_v2/yscb.py agents-workflow plan check")
        self.assertEqual(res.values["c_usage"], "python core_v2/yscb.py aw plan check [plan] [--plan <STR>] [--model <STR>]")
        self.assertEqual(res.values["c_brief"], "python core_v2/yscb.py aw plan check [plan] [--plan <STR>] [--model <STR>] [SAFE] — Re-verify passed steps")
        self.assertIn("- **Command**: `python core_v2/yscb.py aw plan check [plan] [--plan <STR>] [--model <STR>]`", res.values["c_full"])
        self.assertIn("- **Security**: `[SAFE]`", res.values["c_full"])
        self.assertIn("`-p, --plan <STR>`", res.values["c_full"])
        self.assertEqual(res.values["c_core"], "python core_v2/yscb.py status")

        # 2. Flat project, parent-external host, Windows cross-drive fallback, and explicit cli_prefix override
        for h_dir, p_dir, ovr, expected in (
            ("/repo", "/repo", "auto", "python yscb.py status"),
            ("/outer", "/outer/app", "auto", "python ../yscb.py status"),
            ("C:/tools", "H:/repo", "auto", "python yscb.py status"),
            ("/repo/core_v2", "/repo", "yscb", "yscb status"),
        ):
            r_pfx = eval_macro_task(
                _make_mctx(h_dir, p_dir, cli_prefix=ovr),
                aw_sdk.MacroEvalRequest(
                    macro_name="task",
                    stage="stage2",
                    items=(aw_sdk.MacroCallItem("c0", src_u, src_u, 1, "prose", (), args=("core.status",)),),
                ),
            )
            self.assertEqual(r_pfx.values["c0"], expected)

        # 3. Static broken-link guards: sdk_only, empty command_path, unknown task, missing module, invalid detail, donor pass
        r_err = eval_macro_task(
            _make_mctx("/repo", "/repo"),
            aw_sdk.MacroEvalRequest(
                macro_name="task",
                stage="stage2",
                items=(
                    aw_sdk.MacroCallItem("e_sdk", src_u, src_u, 1, "prose", (), args=("agents-workflow.verify_markdown",)),
                    aw_sdk.MacroCallItem("e_empty", src_u, src_u, 2, "prose", (), args=("core.watcher",)),
                    aw_sdk.MacroCallItem("e_unk", src_u, src_u, 3, "prose", (), args=("core.nope",)),
                    aw_sdk.MacroCallItem("e_mod", src_u, src_u, 4, "prose", (), args=("missing_mod.run",)),
                    aw_sdk.MacroCallItem("e_det", src_u, src_u, 5, "prose", (), args=("core.status", "verbose")),
                ),
            ),
        )
        self.assertEqual(len(r_err.diagnostics), 5)

        donor_idx = {"module_id": "newmod", "module_aliases": ["nm"], "tasks": [{"task_id": "newmod.go", "command_path": ["go"], "exposure": "cli_and_sdk", "security_tier": "safe", "summary": "Go", "args": [], "options": []}]}
        r_donor = eval_macro_task(
            _make_mctx("/repo", "/repo", donor=("newmod", donor_idx)),
            aw_sdk.MacroEvalRequest(
                macro_name="task",
                stage="stage2",
                items=(aw_sdk.MacroCallItem("c_d", src_u, src_u, 1, "prose", (), args=("newmod.go",)),),
            ),
        )
        self.assertEqual(r_donor.diagnostics, ())
        self.assertEqual(r_donor.values["c_d"], "python yscb.py nm go")

    def test_i18n_bcp47_fallback_directives_template_candidates_and_lang_macro(self) -> None:
        from agents_workflow.builtins_macros import BuiltinMacroContext, eval_macro_lang
        from agents_workflow.i18n import (
            decompose_bcp47_tag,
            expand_bcp47_chain,
            format_language_directive,
            resolve_effective_locale_chain,
            template_candidate_uris,
        )
        from core.surface.sdk import SemanticUri, TaskOutcome

        self.assertEqual(aw_sdk.AwConfig().language, "auto")
        self.assertEqual(decompose_bcp47_tag("zh-TW"), ("zh-TW", "zh"))
        self.assertEqual(decompose_bcp47_tag("zh_Hant_TW.UTF-8@mod"), ("zh-Hant-TW", "zh-Hant", "zh"))
        self.assertEqual(decompose_bcp47_tag("en_US"), ("en-US", "en"))
        self.assertEqual(decompose_bcp47_tag("C"), ())
        self.assertEqual(expand_bcp47_chain(("zh-TW",)), ("zh-TW", "zh", "en"))
        self.assertEqual(expand_bcp47_chain(("zh-TW", "en")), ("zh-TW", "zh", "en"))
        self.assertEqual(expand_bcp47_chain(("ja-JP", "zh-TW")), ("ja-JP", "ja", "zh-TW", "zh", "en"))
        self.assertEqual(expand_bcp47_chain(()), ("en",))

        self.assertEqual(
            format_language_directive("zh-TW"),
            "Traditional Chinese (繁體中文; do not mix Simplified Chinese)",
        )
        self.assertEqual(format_language_directive("zh-CN"), "Simplified Chinese (简体中文)")
        self.assertEqual(format_language_directive("en-US"), "English")
        self.assertEqual(format_language_directive("ja"), "Japanese (日本語)")
        self.assertEqual(
            format_language_directive("th-TH"),
            "the language matching BCP-47 locale 'th-TH'",
        )

        # Template candidate probing across {lang}, en/, zh-TW/, and flat paths
        for decl in (
            "module://agents-workflow/assets/templates/en/plan.tmpl.md",
            "module://agents-workflow/assets/templates/{lang}/plan.tmpl.md",
            "module://agents-workflow/assets/templates/plan.tmpl.md",
        ):
            cands = tuple(str(u) for u in template_candidate_uris(SemanticUri.parse(decl), ("zh-TW", "zh", "en")))
            self.assertEqual(
                cands,
                (
                    "module://agents-workflow/assets/templates/zh-TW/plan.tmpl.md",
                    "module://agents-workflow/assets/templates/zh/plan.tmpl.md",
                    "module://agents-workflow/assets/templates/en/plan.tmpl.md",
                    "module://agents-workflow/assets/templates/plan.tmpl.md",
                ),
            )
            self.assertFalse(any("{lang}" in c for c in cands))

        cands_zh_en = tuple(
            str(u)
            for u in template_candidate_uris(
                SemanticUri.parse("module://agents-workflow/assets/templates/zh-TW/plan.tmpl.md"),
                ("en",),
            )
        )
        self.assertEqual(
            cands_zh_en,
            (
                "module://agents-workflow/assets/templates/en/plan.tmpl.md",
                "module://agents-workflow/assets/templates/zh-TW/plan.tmpl.md",
                "module://agents-workflow/assets/templates/plan.tmpl.md",
            ),
        )

        class _CoreInspectCtx:
            def __init__(self, core_locale: list[str]) -> None:
                self._loc = core_locale

            def call(self, ref: object, req: object) -> TaskOutcome:
                _ = ref, req
                view = type("_V", (), {"data": {"effective": {"locale": self._loc}, "schema": None}})()
                return TaskOutcome(ok=True, value=view)

        ctx_auto = _CoreInspectCtx(["zh-TW", "en"])
        self.assertEqual(
            resolve_effective_locale_chain(ctx_auto, aw_sdk.AwConfig(language="auto")),  # type: ignore[arg-type]
            ("zh-TW", "zh", "en"),
        )
        self.assertEqual(
            resolve_effective_locale_chain(ctx_auto, aw_sdk.AwConfig(language="ja-JP")),  # type: ignore[arg-type]
            ("ja-JP", "ja", "en"),
        )

        mctx = BuiltinMacroContext(
            ctx=ctx_auto,  # type: ignore[arg-type]
            aw_config=aw_sdk.AwConfig(release_targets=(), language="auto"),
            tokens={},
            inserts=(),
            insert_owners=(),
            targets={},
            skills={},
            live_skills=frozenset(),
            eff_skill_names={},
            locale_def_keys=frozenset(),
        )
        src_u = SemanticUri.parse("module://agents-workflow/assets/standards/AgentsStandards.md")
        r_lang = eval_macro_lang(
            mctx,
            aw_sdk.MacroEvalRequest(
                macro_name="lang",
                stage="stage2",
                items=(
                    aw_sdk.MacroCallItem("c_tag", src_u, src_u, 1, "prose", (), args=()),
                    aw_sdk.MacroCallItem("c_dir", src_u, src_u, 2, "prose", (), args=("directive",)),
                    aw_sdk.MacroCallItem("c_ch", src_u, src_u, 3, "prose", (), kwargs={"mode": "chain"}),
                    aw_sdk.MacroCallItem("c_bad", src_u, src_u, 4, "prose", (), args=("bogus",)),
                ),
            ),
        )
        self.assertEqual(r_lang.values["c_tag"], "zh-TW")
        self.assertEqual(
            r_lang.values["c_dir"],
            "Traditional Chinese (繁體中文; do not mix Simplified Chinese)",
        )
        self.assertEqual(r_lang.values["c_ch"], "zh-TW, zh, en")
        self.assertEqual(len(r_lang.diagnostics), 1)
        self.assertIn("bogus", r_lang.diagnostics[0].message)
        self.assertIn("core", mctx.config_cache)

        # Validation cache env fingerprint reflects effective locale_chain changes
        from agents_workflow._validation_cache import compute_validation_env_fp

        class _FpVfs:
            def try_get_physical_path(self, u: object) -> str:
                return f"/fake/{u}"

            def stat(self, u: object) -> object:
                _ = u
                return type("_St", (), {"exists": False, "is_dir": False, "size_bytes": 0, "mtime_ns": 0})()

            def iter_entries(self, u: object, recursive: bool = False) -> tuple[object, ...]:
                _ = u, recursive
                return ()

        fp_ctx_zh = type("_FpCtx", (), {"vfs": _FpVfs(), "call": ctx_auto.call})()
        fp_ctx_en = type("_FpCtx", (), {"vfs": _FpVfs(), "call": _CoreInspectCtx(["en"]).call})()
        fp_zh = compute_validation_env_fp(fp_ctx_zh, aw_sdk.AwConfig(language="auto"))  # type: ignore[arg-type]
        fp_en = compute_validation_env_fp(fp_ctx_en, aw_sdk.AwConfig(language="auto"))  # type: ignore[arg-type]
        self.assertNotEqual(fp_zh, fp_en)

    def test_autonum_styles_heading_hierarchy_groups_and_invalid_style(self) -> None:
        from agents_workflow.autonum import apply_autonum_pass, format_counter
        from agents_workflow.macro_parser import parse_macro_invocations
        from core.surface.sdk.advanced import TaskId

        # All 8 styles + boundary values
        self.assertEqual([format_counter(n, "arabic") for n in (1, 2, 10)], ["1", "2", "10"])
        self.assertEqual([format_counter(n, "alpha") for n in (1, 2, 26, 27)], ["a", "b", "z", "aa"])
        self.assertEqual([format_counter(n, "ALPHA") for n in (1, 2, 26, 27)], ["A", "B", "Z", "AA"])
        self.assertEqual([format_counter(n, "roman") for n in (1, 2, 4, 9, 14)], ["i", "ii", "iv", "ix", "xiv"])
        self.assertEqual([format_counter(n, "ROMAN") for n in (1, 2, 4, 9, 14)], ["I", "II", "IV", "IX", "XIV"])
        self.assertEqual([format_counter(n, "greek") for n in (1, 2, 24, 25)], ["α", "β", "ω", "αα"])
        self.assertEqual([format_counter(n, "GREEK") for n in (1, 2, 24, 25)], ["Α", "Β", "Ω", "ΑΑ"])
        self.assertEqual([format_counter(n, "circled") for n in (1, 2, 20, 21, 50, 51)], ["①", "②", "⑳", "㉑", "㊿", "(51)"])
        with self.assertRaises(ValueError):
            format_counter(1, "unknown_style")

        specs = {
            "num": aw_sdk.MacroSpec(
                task=TaskId("agents-workflow.macro_num"),
                kind="call",
                stage="stage2",
                params=(
                    aw_sdk.MacroParamSpec("group", "str", False, ""),
                    aw_sdk.MacroParamSpec("style", "str", False, ""),
                ),
            )
        }
        doc = (
            "# Unnumbered Title\n\n"
            "## @{num}() Overview\n"
            "### @{num}() Detail A\n"
            "#### @{num}() Deep\n"
            "### @{num}() Detail B\n"
            "```markdown\n"
            "## @{num}(group=\"code_ex\") Fenced Heading Ignored For Hierarchy\n"
            "```\n"
            "## @{num}() Next\n"
            "### @{num}() Sub\n"
            "- @{num}(group=\"steps\", style=\"circled\") Step one\n"
            "- @{num}(group=\"steps\", style=\"circled\") Step two\n"
            "- @{num}(group=\"alpha_list\", style=\"alpha\") Alpha A\n"
            "- @{num}(group=\"alpha_list\", style=\"alpha\") Alpha B\n"
            "- @{num}(group=\"bad\", style=\"bogus\") Bad style\n"
        )
        invs, p_diags = parse_macro_invocations(doc, specs, stage="stage2")
        self.assertEqual(p_diags, ())
        out, n_diags = apply_autonum_pass("doc:test", doc, invs)
        self.assertIn("## 1. Overview\n", out)
        self.assertIn("### 1.1 Detail A\n", out)
        self.assertIn("#### 1.1.1 Deep\n", out)
        self.assertIn("### 1.2 Detail B\n", out)
        self.assertIn("## 2. Next\n", out)
        self.assertIn("### 2.1 Sub\n", out)
        self.assertIn("- ① Step one\n", out)
        self.assertIn("- ② Step two\n", out)
        self.assertIn("- a Alpha A\n", out)
        self.assertIn("- b Alpha B\n", out)
        self.assertEqual(len(n_diags), 1)
        self.assertIn("bogus", n_diags[0].message)
        self.assertIn("circled", n_diags[0].fix_hint)

    def test_frontmatter_strict_quoting_escapes_and_comments(self) -> None:
        double_quoted = (
            "---\n"
            "name: demo-dq\n"
            'description: "Tool manual: alpha, beta. Trigger when: running checks:" # inline comment\n'
            'win_path: "C:\\\\new\\\\dir\\t\\"ok\\"" # comment after dq\n'
            "note: plain_ok # comment: allowed after hash\n"
            "---\n"
            "# Demo\n"
        )
        pfm_dq = parse_frontmatter(double_quoted)
        self.assertEqual(
            pfm_dq.fields["description"],
            "Tool manual: alpha, beta. Trigger when: running checks:",
        )
        self.assertEqual(pfm_dq.fields["win_path"], 'C:\\new\\dir\t"ok"')
        self.assertEqual(pfm_dq.fields["note"], "plain_ok")

        single_quoted = (
            "---\n"
            "name: demo-sq\n"
            "description: 'Explicit /auto ONLY (NEVER auto-trigger): autonomous cruising.' # trailing\n"
            "---\n"
            "# Demo\n"
        )
        pfm_sq = parse_frontmatter(single_quoted)
        self.assertEqual(
            pfm_sq.fields["description"],
            "Explicit /auto ONLY (NEVER auto-trigger): autonomous cruising.",
        )

        block_scalar = (
            "---\n"
            "name: demo-blk\n"
            "description: >\n"
            "  Trigger when: running multi-line\n"
            "  folded scalar:\n"
            "---\n"
            "# Demo\n"
        )
        pfm_blk = parse_frontmatter(block_scalar)
        self.assertEqual(pfm_blk.fields["description"], "Trigger when: running multi-line folded scalar:")

        for bad_fm in (
            "---\nname: bad1\ndescription: Foo: bar.\n---\n# Bad\n",
            "---\nname: bad2\ndescription: Trailing colon:\n---\n# Bad\n",
            "---\nname: bad3\ndescription: Trailing colon: # inline note\n---\n# Bad\n",
        ):
            self.assertTrue(has_frontmatter_delimiters(bad_fm))
            with self.assertRaisesRegex(ValueError, "quote"):
                parse_frontmatter(bad_fm)

        pre_stage2 = "---\nname: stage1-ok\ndescription: Trigger when: pre-stage2.\n---\n# Body\n"
        self.assertTrue(has_frontmatter_delimiters(pre_stage2))

    def test_line_byte_starts_cr_u2028_and_windows_unc_rel_paths(self) -> None:
        from agents_workflow.builtins_macros import _compute_rel_posix
        from agents_workflow.markdown_verifier import _line_byte_starts

        text = "first\rsecond\u2028third\nfourth"
        raw_bytes = text.encode("utf-8")
        starts = _line_byte_starts(text)
        lines = text.splitlines()
        self.assertEqual(len(starts), len(lines))
        for ln, off in zip(lines, starts):
            self.assertTrue(raw_bytes[off:].startswith(ln.encode("utf-8")))

        self.assertEqual(_compute_rel_posix(r"c:\repo\docs\a.md", r"C:\repo\plans"), "../docs/a.md")
        self.assertEqual(_compute_rel_posix(r"D:\ext\file.md", r"C:\repo\plans"), "D:/ext/file.md")
        self.assertEqual(_compute_rel_posix(r"\\srv\share\repo\a.md", r"\\SRV\SHARE\repo\b"), "../a.md")
        self.assertEqual(_compute_rel_posix(r"\\srv1\share\a.md", r"\\srv2\share\b"), "//srv1/share/a.md")
        self.assertEqual(_compute_rel_posix("/ws/repo/docs/a.md", "/ws/repo"), "docs/a.md")
        self.assertEqual(_compute_rel_posix("/ws/repo", "/ws/repo"), ".")


class TestAwVerifyMarkdownService(WorkspaceTestFixture):
    """Live AST 2.0 integration tests for AW_VERIFY_MARKDOWN_REF."""

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_verify_markdown_sections_unchecked_and_portability(self) -> None:
        tmpl = (
            "# Test Plan\n\n"
            "## 1. Automated Cases\n\n- [ ] item\n\n"
            "## 2. Execution Log\n\nPassed\n\n"
            "## 3. UX Signoff\n\n- [ ] sign\n"
        )
        good_doc = (
            "# Test Plan\n\n"
            "## 1. Automated Cases\n\n- [x] FT-01\n\n"
            "## 2. Execution Log\n\nAll passed\n"
            "```md\n<!-- comment inside fence allowed -->\n[待填寫] allowed in fence\n```\n\n"
            "## 3. UX Signoff\n\n- [ ] Pending\n"
            "See file:///tmp/local.md\n"
        )
        bad_doc = (
            "# Test Plan\n\n"
            "<!-- leftover comment -->\n"
            "## 1. Automated Cases\n\n[待填寫]\n"
        )
        for rel_p, body in (
            ("tmpl/P06.tmpl.md", tmpl),
            ("plans/p1/P06.md", good_doc),
            ("plans/p1/bad.md", bad_doc),
        ):
            dest = self.sandbox.project_dir / rel_p
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(body, encoding="utf-8")

        with self.client() as cli:
            out_ok = assert_outcome_ok(
                self,
                cli.call(
                    aw_sdk.AW_VERIFY_MARKDOWN_REF,
                    aw_sdk.VerifyMarkdownInput(
                        file_uri=SemanticUri.parse("project://plans/p1/P06.md"),
                        template_uri=SemanticUri.parse("project://tmpl/P06.tmpl.md"),
                    ),
                ),
            )
            self.assertEqual(out_ok.issues, ())
            self.assertEqual(out_ok.unchecked_count, 1)
            self.assertEqual(out_ok.unchecked_by_section.get("1"), 0)
            self.assertEqual(out_ok.unchecked_by_section.get("3"), 1)
            self.assertIn("All passed", out_ok.section_bodies.get("2", ""))
            self.assertTrue(any(w.category == "PORTABILITY" for w in out_ok.warnings))

            out_slice = assert_outcome_ok(
                self,
                cli.call(
                    aw_sdk.AW_VERIFY_MARKDOWN_REF,
                    aw_sdk.VerifyMarkdownInput(
                        file_uri=SemanticUri.parse("project://plans/p1/P06.md"),
                        template_uri=SemanticUri.parse("project://tmpl/P06.tmpl.md"),
                        section_heading_prefix="2.",
                    ),
                ),
            )
            self.assertEqual(out_slice.issues, ())
            self.assertEqual(list(out_slice.section_bodies.keys()), ["2"])

            out_bad = assert_outcome_ok(
                self,
                cli.call(
                    aw_sdk.AW_VERIFY_MARKDOWN_REF,
                    aw_sdk.VerifyMarkdownInput(
                        file_uri=SemanticUri.parse("project://plans/p1/bad.md"),
                        template_uri=SemanticUri.parse("project://tmpl/P06.tmpl.md"),
                    ),
                ),
            )
            cats = {iss.category for iss in out_bad.issues}
            self.assertIn("HTML_COMMENT", cats)
            self.assertIn("PLACEHOLDER", cats)
            self.assertIn("SECTION_STRUCTURE", cats)
            self.assertTrue(any("FULL_REWRITE" in iss.message for iss in out_bad.issues))

            # Regression: inline code_span on task line must not hide `- [ ]` or `[待填寫：...]`
            bt_md = (
                "# 測試計畫\n\n"
                "## 1. 自動化測試\n- [ ] 更新 `docs/README.md` 並完成 `[待填寫：行內範例]` 檢查\n\n"
                "## 2. 實測紀錄\n[待填寫：帶冒號提示佔位符]\n\n"
                "## 3. 實機驗收\n- [x] UX-01 [測試通過]\n"
            )
            (self.sandbox.project_dir / "plans/p1/bt.md").write_text(bt_md, encoding="utf-8")
            out_bt = assert_outcome_ok(
                self,
                cli.call(
                    aw_sdk.AW_VERIFY_MARKDOWN_REF,
                    aw_sdk.VerifyMarkdownInput(
                        file_uri=SemanticUri.parse("project://plans/p1/bt.md"),
                        template_uri=SemanticUri.parse("project://tmpl/P06.tmpl.md"),
                    ),
                ),
            )
            self.assertEqual(out_bt.unchecked_count, 1)
            self.assertEqual(out_bt.unchecked_by_section.get("1"), 1)
            ph_issues = [iss for iss in out_bt.issues if iss.category == "PLACEHOLDER"]
            self.assertEqual(len(ph_issues), 1)
            self.assertIn("待填寫：帶冒號提示佔位符", ph_issues[0].message)

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_verify_markdown_section_scoping_dynamic_placeholders_h3_negation_and_portability(self) -> None:
        tmpl = (
            "# 需求規格書 (Requirements Specification)\n\n"
            "> **建立日期**：[YYYY-MM-DD]\n\n"
            "## 1. 功能需求清單 (Functional Requirements)\n\n"
            "| **FR-01** | [需求名稱] | [待填寫] | P0 |\n\n"
            "## 2. 邊界與異常情況 (Edge Cases & Failure Modes)\n\n"
            "### 2.1 錯誤處理邊界\n\n"
            "| **EC-01** | [異常或邊界情境] | [待填寫] |\n\n"
            "## 3. 非功能需求 (Non-Functional Requirements)\n\n"
            "| **NFR-01** | [效能/安全/隔離] | [待填寫] |\n"
        )
        scoped_doc = (
            "# 需求規格書\n\n"
            "> **建立日期**：2026-12-21\n\n"
            "## 1. 功能需求清單\n\n"
            "| **FR-01** | 核心能力 | 完成驗證 | P0 |\n\n"
            "## 2. 邊界與異常情況\n\n"
            "<!-- later section comment must be ignored when slicing 1. -->\n"
            "| **EC-01** | [異常或邊界情境] | D:\\work\\ignored.py |\n\n"
            "## 3. 非功能需求\n\n"
            "| **NFR-01** | [效能/安全/隔離] | [待填寫] |\n"
        )
        hardened_bad_doc = (
            "# 需求規格書\n\n"
            "> **建立日期**：2026-12-21\n"
            "- [ ] Pre-H2 unchecked item\n\n"
            "## 1. 功能需求清單\n\n"
            "Paths: C:/Users/alice/app and D:\\work\\repo\\x.py and project://plans/p1\n\n"
            "## 2. 邊界與異常情況\n\n"
            "| **EC-01** | [異常或邊界情境] | 明確處理 |\n\n"
            "## 3. 功能需求\n\n"
            "| **NFR-01** | 延遲 | <50ms |\n"
        )
        mismatch_doc = (
            "# 需求規格書\n\n"
            "> **建立日期**：2026-12-21\n\n"
            "## 1. 功能需求清單\n\nDone.\n\n"
            "## 2. 完全無關\n\n### 2.1 錯誤處理邊界\n\nDone.\n\n"
            "## 3. 非功能需求\n\nDone.\n"
        )
        for rel_p, body in (
            ("tmpl/P01.tmpl.md", tmpl),
            ("plans/p2/scoped.md", scoped_doc),
            ("plans/p2/hardened_bad.md", hardened_bad_doc),
            ("plans/p2/mismatch.md", mismatch_doc),
        ):
            dest = self.sandbox.project_dir / rel_p
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(body, encoding="utf-8")

        with self.client() as cli:
            out_scoped = assert_outcome_ok(
                self,
                cli.call(
                    aw_sdk.AW_VERIFY_MARKDOWN_REF,
                    aw_sdk.VerifyMarkdownInput(
                        file_uri=SemanticUri.parse("project://plans/p2/scoped.md"),
                        template_uri=SemanticUri.parse("project://tmpl/P01.tmpl.md"),
                        section_heading_prefix="1.",
                    ),
                ),
            )
            self.assertEqual(out_scoped.issues, ())
            self.assertEqual(out_scoped.warnings, ())

            out_bad = assert_outcome_ok(
                self,
                cli.call(
                    aw_sdk.AW_VERIFY_MARKDOWN_REF,
                    aw_sdk.VerifyMarkdownInput(
                        file_uri=SemanticUri.parse("project://plans/p2/hardened_bad.md"),
                        template_uri=SemanticUri.parse("project://tmpl/P01.tmpl.md"),
                    ),
                ),
            )
            self.assertTrue(
                any(i.category == "PLACEHOLDER" and "[異常或邊界情境]" in i.message for i in out_bad.issues),
                f"Expected dynamic placeholder issue, got {out_bad.issues}",
            )
            self.assertTrue(
                any(i.category == "SECTION_STRUCTURE" and "2.1 錯誤處理邊界" in i.message for i in out_bad.issues),
                f"Expected missing H3 issue, got {out_bad.issues}",
            )
            self.assertTrue(
                any(i.category == "SECTION_STRUCTURE" and "非功能需求" in i.message for i in out_bad.issues),
                f"Expected CJK negation mismatch issue, got {out_bad.issues}",
            )
            port_msgs = [w.message for w in out_bad.warnings if w.category == "PORTABILITY"]
            self.assertTrue(any("C:/Users" in m for m in port_msgs), f"Expected C:/Users warning, got {port_msgs}")
            self.assertTrue(any("D:\\work\\repo\\x.py" in m for m in port_msgs), f"Expected D:\\work warning, got {port_msgs}")
            self.assertFalse(any("project://" in m for m in port_msgs), f"Unexpected URI false positive: {port_msgs}")
            self.assertEqual(out_bad.unchecked_count, 1)
            self.assertEqual(out_bad.unchecked_by_section.get("_preamble"), 1)

            out_mis = assert_outcome_ok(
                self,
                cli.call(
                    aw_sdk.AW_VERIFY_MARKDOWN_REF,
                    aw_sdk.VerifyMarkdownInput(
                        file_uri=SemanticUri.parse("project://plans/p2/mismatch.md"),
                        template_uri=SemanticUri.parse("project://tmpl/P01.tmpl.md"),
                    ),
                ),
            )
            self.assertTrue(
                any(i.category == "SECTION_STRUCTURE" and "邊界與異常情況" in i.message for i in out_mis.issues),
                f"Expected semantic heading mismatch issue, got {out_mis.issues}",
            )

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_compile_rejects_dead_skill_subpath(self) -> None:
        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        sk_dir = cfg_aw / "skills" / "dead-ref-skill"
        sk_dir.mkdir(parents=True, exist_ok=True)
        (sk_dir / "SKILL.md").write_text(
            "---\nname: dead-ref-skill\ndescription: Dead sub-path test.\n---\n"
            "Read `@{path}(\"skill://dead-ref-skill/references/missing.md\")`.\n",
            encoding="utf-8",
        )
        (cfg_aw / "contribute.json").write_text(
            json.dumps({"skills": {"dead-ref-skill": {"source": "config://agents-workflow/skills/dead-ref-skill"}}}),
            encoding="utf-8",
        )
        compile_ref = TaskRef(TaskId("agents-workflow.compile_cmd"), CompileCliInput, CompileCliOutput)
        with self.client() as cli:
            c_out = assert_outcome_ok(self, cli.call(compile_ref, CompileCliInput()))
            self.assertFalse(c_out.ok)
            self.assertTrue(
                any("Dead skill sub-path" in e and "references/missing.md" in e for e in c_out.errors),
                f"Expected dead skill sub-path error, got {c_out.errors}",
            )

    @test_timeout(90_000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_workflows_catalog_macro_and_skill_kind_trigger_validation(self) -> None:
        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        sk_dir = cfg_aw / "skills" / "catalog-demo"
        sk_dir.mkdir(parents=True, exist_ok=True)
        (sk_dir / "SKILL.md").write_text(
            "---\nname: catalog-demo\ndescription: Renders workflows catalog macro.\n---\n"
            "# Catalog\n\n@{aw.workflows_catalog}()\n",
            encoding="utf-8",
        )
        (cfg_aw / "contribute.json").write_text(
            json.dumps(
                {
                    "skills": {
                        "catalog-demo": {
                            "source": "config://agents-workflow/skills/catalog-demo",
                            "kind": "manual",
                            "trigger": "passive",
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        from agents_workflow._cli_dtos import (
            DevCheckValidatorInput,
            DevCheckValidatorOutput,
            ReleaseCliInput,
            ReleaseReport,
        )

        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        val_ref = TaskRef(
            TaskId("agents-workflow.validate_module_contributes"),
            DevCheckValidatorInput,
            DevCheckValidatorOutput,
        )
        with self.client() as cli:
            r_out = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r_out.ok, f"Release errors: {r_out.errors}")
            rendered = (self.sandbox.project_dir / ".agents" / "skills" / "catalog-demo" / "SKILL.md").read_text(
                encoding="utf-8"
            )
            self.assertIn("### Standard Workflows", rendered)
            self.assertIn("### Standalone Steps", rendered)
            self.assertIn("| Workflow | Param | When to Use |", rendered)
            self.assertNotIn("標準工作流", rendered)
            self.assertIn("`aw.research`", rendered)
            self.assertIn("`aw.discuss`", rendered)
            self.assertIn("`aw.sub-plan`", rendered)
            self.assertIn("`aw.close`", rendered)
            self.assertNotIn("`aw.research-frame` |", rendered)

            # Removing a previously released readonly skill must delete it cleanly without READONLY_VIOLATION
            (cfg_aw / "contribute.json").write_text(json.dumps({"skills": {}}), encoding="utf-8")
            r_rm = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r_rm.ok, f"Retired skill release errors: {r_rm.errors}")
            self.assertTrue(any("catalog-demo/SKILL.md" in u for u in r_rm.removed), f"Expected removed catalog-demo, got {r_rm.removed}")
            self.assertFalse((self.sandbox.project_dir / ".agents" / "skills" / "catalog-demo").exists())

            # Invalid skill kind/trigger and non-kebab-case step ID rejected by dev_validator
            bad_mod = self.create_mock_source_module("bad_meta_mod")
            (bad_mod / "contributes").mkdir(parents=True, exist_ok=True)
            (bad_mod / "contributes" / "agents-workflow.json").write_text(
                json.dumps(
                    {
                        "skills": {"bad-k": {"kind": "bogus", "trigger": "manual_only"}},
                        "steps": {"Bad_Mod.Upper_Step": {"title": "Bad"}},
                    }
                ),
                encoding="utf-8",
            )
            v_out = assert_outcome_ok(
                self,
                cli.call(
                    val_ref,
                    DevCheckValidatorInput(
                        module_id="bad_meta_mod",
                        source_root_uri="module.source://bad_meta_mod",
                        contributes_targets=("agents-workflow",),
                    ),
                ),
            )
            self.assertTrue(any(f.rule_id == "AW_SKILL_INVALID" and "kind" in f.message for f in v_out.findings))
            self.assertTrue(any(f.rule_id == "AW_SKILL_INVALID" and "trigger" in f.message for f in v_out.findings))
            self.assertTrue(any(f.rule_id == "AW_STEP_ID_INVALID" for f in v_out.findings))

            # Valid kind='workflow' accepted by dev_validator with zero AW_SKILL_INVALID findings
            ok_wf_mod = self.create_mock_source_module("ok_wf_kind_mod")
            (ok_wf_mod / "contributes").mkdir(parents=True, exist_ok=True)
            (ok_wf_mod / "assets" / "skills" / "workflow-demo").mkdir(parents=True, exist_ok=True)
            (ok_wf_mod / "assets" / "skills" / "workflow-demo" / "SKILL.md").write_text(
                "---\nname: workflow-demo\ndescription: Demo workflow skill.\n---\n\n# Demo\n",
                encoding="utf-8",
            )
            (ok_wf_mod / "contributes" / "agents-workflow.json").write_text(
                json.dumps(
                    {
                        "skills": {
                            "workflow-demo": {
                                "source": "module://ok_wf_kind_mod/assets/skills/workflow-demo",
                                "kind": "workflow",
                                "trigger": "hybrid",
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            v_ok_wf = assert_outcome_ok(
                self,
                cli.call(
                    val_ref,
                    DevCheckValidatorInput(
                        module_id="ok_wf_kind_mod",
                        source_root_uri="module.source://ok_wf_kind_mod",
                        contributes_targets=("agents-workflow",),
                    ),
                ),
            )
            self.assertFalse(
                any(f.rule_id == "AW_SKILL_INVALID" for f in v_ok_wf.findings),
                f"Unexpected AW_SKILL_INVALID for kind='workflow': {v_ok_wf.findings}",
            )

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_english_template_markdown_verifier_and_revision_prepare(self) -> None:
        """Verify markdown_verifier and run_prepare_revision/check_revision work seamlessly with English templates."""
        from core.surface.sdk import SemanticUri

        verify_ref = aw_sdk.AW_VERIFY_MARKDOWN_REF
        pub_tmpls = self.sandbox.yscb_root / "storage.local" / "agents-workflow" / "published" / "templates"
        pub_tmpls.mkdir(parents=True, exist_ok=True)

        en_p06_tmpl = (
            "# Test & Acceptance Report\n\n"
            "## 1. Test Cases\n\n"
            "| ID | Case |\n| :--- | :--- |\n| FT-01 | [Fill in test case] |\n\n"
            "## 2. Final Sign-Off\n\n"
            "- [ ] Confirmed [PASSED] or [SKIPPED/WAIVED]\n"
        )
        en_p06_ok = (
            "# Test & Acceptance Report\n\n"
            "## 1. Test Cases\n\n"
            "| ID | Case |\n| :--- | :--- |\n| FT-01 | Verify BCP-47 fallback |\n\n"
            "## 2. Final Sign-Off\n\n"
            "- [x] Confirmed [SKIPPED/WAIVED] per batch blueprint\n"
        )
        en_p06_bad = (
            "# Test & Acceptance Report\n\n"
            "## 1. Test Cases\n\n"
            "| ID | Case |\n| :--- | :--- |\n| FT-01 | [To be filled] |\n\n"
            "## 2. Final Sign-Off\n\n"
            "- [x] Confirmed [PASSED]\n"
        )
        en_rev_tmpl = (
            "# Revision Log\n\n"
            "> **Created**: [YYYY-MM-DD]\n"
            "> **Ledger**: [plan.md](./plan.md)\n\n"
            "## 1. Revision Entries\n\n"
            "### [REV-01] [Short Summary]\n\n"
            "- **Modified Files**: [To be filled]\n"
            "- **Change Summary**: [To be filled]\n"
            "- **Verification**: [To be filled]\n"
            "- [ ] Completed changes and regression verification\n"
        )
        (pub_tmpls / "en_p06.tmpl.md").write_text(en_p06_tmpl, encoding="utf-8")
        (pub_tmpls / "revision_log.tmpl.md").write_text(en_rev_tmpl, encoding="utf-8")
        plan_dir = self.sandbox.project_dir / "plans" / "en_demo"
        plan_dir.mkdir(parents=True, exist_ok=True)
        (plan_dir / "P06_ok.md").write_text(en_p06_ok, encoding="utf-8")
        (plan_dir / "P06_bad.md").write_text(en_p06_bad, encoding="utf-8")

        with self.client() as cli:
            out_ok = assert_outcome_ok(
                self,
                cli.call(
                    verify_ref,
                    aw_sdk.VerifyMarkdownInput(
                        file_uri=SemanticUri.parse("project://plans/en_demo/P06_ok.md"),
                        template_uri=SemanticUri.parse("aw.template://en_p06.tmpl.md"),
                    ),
                ),
            )
            self.assertEqual(out_ok.issues, (), f"Unexpected English verifier issues: {out_ok.issues}")
            self.assertEqual(out_ok.unchecked_count, 0)

            out_bad = assert_outcome_ok(
                self,
                cli.call(
                    verify_ref,
                    aw_sdk.VerifyMarkdownInput(
                        file_uri=SemanticUri.parse("project://plans/en_demo/P06_bad.md"),
                        template_uri=SemanticUri.parse("aw.template://en_p06.tmpl.md"),
                    ),
                ),
            )
            self.assertTrue(any(i.category == "PLACEHOLDER" for i in out_bad.issues))

            prep_ref = TaskRef(TaskId("agents-workflow.prepare_revision"), aw_sdk.PlanPrepareRequest, aw_sdk.PlanPrepareResult)
            chk_ref = TaskRef(TaskId("agents-workflow.check_revision"), aw_sdk.PlanGateRequest, aw_sdk.PlanGateResult)
            p_res = assert_outcome_ok(
                self,
                cli.call(
                    prep_ref,
                    aw_sdk.PlanPrepareRequest(
                        plan_dir=SemanticUri.parse("project://plans/en_demo"),
                        step_id="aw.revision",
                        raw_param="polish_en",
                        outputs=(),
                        ledger_steps=(),
                    ),
                ),
            )
            self.assertEqual(p_res.instance_key, "01")
            rev_path = plan_dir / "revision_log.md"
            rev_txt = rev_path.read_text(encoding="utf-8")
            self.assertIn("## 1. Revision Entries", rev_txt)
            self.assertIn("- **Modified Files**:", rev_txt)

            rev_path.write_text(
                rev_txt.replace("- **Modified Files**: ", "- **Modified Files**: `i18n.py`")
                .replace("- **Change Summary**: ", "- **Change Summary**: Add BCP-47 fallback")
                .replace("- **Verification**: ", "- **Verification**: All tests passed")
                .replace("- [ ]", "- [x]"),
                encoding="utf-8",
            )
            g_res = assert_outcome_ok(
                self,
                cli.call(
                    chk_ref,
                    aw_sdk.PlanGateRequest(
                        plan_dir=SemanticUri.parse("project://plans/en_demo"),
                        instance_id="aw.revision@polish_en#01",
                        step_id="aw.revision",
                        param="polish_en",
                        outputs=(),
                        ledger_steps=(),
                        instance_key="01",
                    ),
                ),
            )
            self.assertEqual(g_res.status, "PASS", f"Expected PASS for English revision_log, got: {g_res}")

            # Second prepare_revision (REV-02) on existing English revision_log.md also appends English fields
            p_res2 = assert_outcome_ok(
                self,
                cli.call(
                    prep_ref,
                    aw_sdk.PlanPrepareRequest(
                        plan_dir=SemanticUri.parse("project://plans/en_demo"),
                        step_id="aw.revision",
                        raw_param="second_en_rev",
                        outputs=(),
                        ledger_steps=(),
                    ),
                ),
            )
            self.assertEqual(p_res2.instance_key, "02")
            rev_txt2 = rev_path.read_text(encoding="utf-8")
            self.assertIn("### [REV-02] second_en_rev", rev_txt2)
            rev2_block = rev_txt2.split("### [REV-02] second_en_rev", 1)[1]
            self.assertIn("- **Modified Files**:", rev2_block)
            self.assertNotIn("異動檔案", rev2_block)


class TestAstRegionDiskCacheFingerprintUnit(LogicalTestFixture):
    """Verify md_region_cache.json invalidates when AST manifest/contributes fingerprint changes."""

    def test_disk_region_cache_invalidates_on_ast_engine_fp_change(self) -> None:
        from core.surface.sdk import TaskOutcome
        from yscb.ast.sdk import FileRegionsResult, QueryRegionsOutput, Span, SyntaxRegion
        from agents_workflow.ast_adapter import MarkdownRegionItem, query_markdown_regions_chunked

        vfs_files: dict[str, bytes] = {
            "module://ast/manifest.json": b'{"version":"2.0.0"}',
            "module://ast/contributes/ast.json": b'{"languages":{}}',
        }
        rpc_calls = 0

        class _MemVfs:
            def read_bytes(self, uri: str) -> bytes:
                if uri not in vfs_files:
                    raise FileNotFoundError(uri)
                return vfs_files[uri]

            def read_text(self, uri: str) -> str:
                return self.read_bytes(uri).decode("utf-8")

            def write_text(self, uri: str, text: str) -> None:
                vfs_files[uri] = text.encode("utf-8")

        class _FakeCtx:
            vfs = _MemVfs()

            def call(self, _ref: object, req: object) -> TaskOutcome[QueryRegionsOutput]:
                nonlocal rpc_calls
                rpc_calls += 1
                res = tuple(
                    FileRegionsResult(
                        target=it.target,
                        language="markdown",
                        content_hash="abc",
                        regions=(SyntaxRegion("heading", Span(0, 5, 1, 0, 1, 5)),),
                    )
                    for it in req.items  # type: ignore[attr-defined]
                )
                return TaskOutcome(ok=True, value=QueryRegionsOutput(results=res))

        ctx = _FakeCtx()
        items = (MarkdownRegionItem(path="a.md", content="# Hi\n"),)
        query_markdown_regions_chunked(ctx, items)  # type: ignore[arg-type]
        self.assertEqual(rpc_calls, 1)
        # Second call hits disk cache with matching AST engine_fp
        query_markdown_regions_chunked(ctx, items)  # type: ignore[arg-type]
        self.assertEqual(rpc_calls, 1)
        # Bumping module://ast/manifest.json invalidates both in-memory RegionCacheState and disk cache
        from agents_workflow.ast_adapter import RegionCacheState, begin_region_cache_scope

        state = RegionCacheState()
        with begin_region_cache_scope(state):
            query_markdown_regions_chunked(ctx, items)  # type: ignore[arg-type]
        self.assertEqual(rpc_calls, 1)
        vfs_files["module://ast/manifest.json"] = b'{"version":"2.0.1"}'
        with begin_region_cache_scope(state):
            query_markdown_regions_chunked(ctx, items)  # type: ignore[arg-type]
        self.assertEqual(rpc_calls, 2)
        with begin_region_cache_scope(state):
            query_markdown_regions_chunked(ctx, items)  # type: ignore[arg-type]
        self.assertEqual(rpc_calls, 2)

    def test_commonmark_fence_stripping_and_backlog_newline_sanitization(self) -> None:
        from yscb.agents_workflow.sdk import AwConfig, mask_fenced_code_lines, strip_fenced_code_blocks
        from agents_workflow._cli_dtos import QueueAddInput, TodoAddInput
        from agents_workflow.backlog import run_queue_add, run_todo_add

        md_crlf = (
            "## 1. Real Heading\r\n"
            "````markdown\r\n"
            "### [REV-01] Fake inside 4-backtick fence\r\n"
            "```\r\n"
            "still inside\r\n"
            "````\r\n"
            "~~~\r\n"
            "### [REV-02] Fake inside tilde fence\r\n"
            "~~~\r\n"
            "### [REV-03] Real revision\r\n"
        )
        stripped = strip_fenced_code_blocks(md_crlf)
        self.assertIn("## 1. Real Heading", stripped)
        self.assertIn("### [REV-03] Real revision", stripped)
        self.assertNotIn("[REV-01]", stripped)
        self.assertNotIn("[REV-02]", stripped)

        masked_lines = mask_fenced_code_lines(md_crlf).splitlines()
        self.assertEqual(len(masked_lines), len(md_crlf.splitlines()))
        self.assertEqual(masked_lines[0], "## 1. Real Heading")
        self.assertEqual(masked_lines[-1], "### [REV-03] Real revision")
        self.assertTrue(all(ln == "" for ln in masked_lines[1:-1]))

        files: dict[str, str] = {}

        class _Vfs:
            def exists(self, u: object) -> bool:
                return str(u) in files

            def read_text(self, u: object) -> str:
                key = str(u)
                if key not in files:
                    raise FileNotFoundError(key)
                return files[key]

            def read_bytes(self, u: object) -> bytes:
                return self.read_text(u).encode("utf-8")

            def write_text(self, u: object, text: str) -> None:
                files[str(u)] = text

            def read_json(self, u: object) -> object:
                return json.loads(self.read_text(u))

            def write_json(self, u: object, obj: object) -> None:
                files[str(u)] = json.dumps(obj)

            def write_bytes(self, u: object, data: bytes) -> None:
                files[str(u)] = data.decode("utf-8")

            def iter_entries(self, *_a: object, **_kw: object) -> tuple[object, ...]:
                return ()

        class _Agg:
            def has_point(self, _p: str) -> bool:
                return False

        from core.surface.sdk.advanced import NullProfiler

        class _Ctx:
            vfs = _Vfs()
            profiler = NullProfiler()
            caller_env: dict[str, str] = {}

            def load_config(self, _cls: object) -> AwConfig:
                return AwConfig()

            def load_contributes(self) -> _Agg:
                return _Agg()

        todo_out = run_todo_add(_Ctx(), TodoAddInput(text="line1\nline2\r\nline3", tag="bug\nfix"))  # type: ignore[arg-type]
        todo_lines = [ln for ln in files[todo_out.file_uri].splitlines() if ln.startswith("- [ ]")]
        self.assertEqual(len(todo_lines), 1)
        self.assertIn("`[bug fix]` line1 line2 line3", todo_lines[0])

        q_out = run_queue_add(_Ctx(), QueueAddInput(entry="step A\r\nstep B"))  # type: ignore[arg-type]
        self.assertEqual(q_out.items, ("step A step B",))
        q_uri_str = str(AwConfig().paths.roadmap.join("QUEUE.md"))
        q_lines = [ln for ln in files[q_uri_str].splitlines() if ln.startswith("1.")]
        self.assertEqual(q_lines, ["1. step A step B"])

    def test_dev_validator_reuses_precompiled_tasks_index(self) -> None:
        from agents_workflow.dev_validator import _collect_known_task_ids
        from core.surface.sdk import TaskOutcome

        compile_calls = 0

        class _SpyCtx:
            def call(self, ref: object, _req: object) -> TaskOutcome[object]:
                nonlocal compile_calls
                tid = str(getattr(ref, "task_id", ref))
                if tid == "core.compile_contracts":
                    compile_calls += 1
                if tid == "core.tasks.list":
                    return TaskOutcome(ok=True, value={"tasks": [{"task_id": "core.status", "module_id": "core"}]})
                return TaskOutcome(ok=True, value=None)

        precompiled = {"tasks": [{"task_id": "demo.my_gate", "module_id": "demo"}]}
        known, idx = _collect_known_task_ids(
            _SpyCtx(),  # type: ignore[arg-type]
            "demo",
            "module.source://demo",
            need_workspace_tasks=True,
            referenced_task_ids=frozenset({"demo.my_gate"}),
            precompiled_tasks_index=precompiled,
        )
        self.assertEqual(compile_calls, 0)
        self.assertEqual(idx, precompiled)
        self.assertEqual(known, {"demo.my_gate"})

    def test_revision_nway_shared_numbering_sec1_insert_and_ignore_extra_sections(self) -> None:
        from agents_workflow.builtins_plan_hooks import run_check_revision, run_prepare_revision
        from core.surface.sdk import SemanticUri, TaskOutcome
        from core.surface.sdk.advanced import NullProfiler
        from yscb.agents_workflow.sdk import LedgerStepSnapshot, PlanGateRequest, PlanPrepareRequest
        from yscb.ast.sdk import FileRegionsResult, QueryRegionsOutput

        plan_dir = SemanticUri.parse("aw.plans://demo_plan")
        rev_uri = plan_dir.join("revision_log.md")
        tpl_uri = SemanticUri("aw.template", "revision_log.tmpl.md")
        files: dict[str, str] = {
            str(tpl_uri): (
                "# 快速迭代紀錄書 (Revision Log)\n\n"
                "## 1. 迭代紀錄清單\n\n"
                "### [REV-01] [修訂簡述]\n"
                "- **異動檔案**：[待填寫：檔案]\n"
            ),
            str(rev_uri): (
                "# 特別授權高頻迭代紀錄書\n\n"
                "## 0. 特別授權聲明\n\n"
                "- **授權範圍**：[待填寫：尚在編輯中]\n\n"
                "---\n\n"
                "## 1. 迭代紀錄清單 (Short-Cycle Iterations)\n\n"
                "### [REV-01] First iterate round\n"
                "- **異動檔案**：a.py\n"
                "- **變更摘要**：first\n"
                "- **驗證結果**：pass\n\n"
                "### [REV-02] Second iterate round\n"
                "- **異動檔案**：b.py\n"
                "- **變更摘要**：second\n"
                "- **驗證結果**：pass\n\n"
                "---\n\n"
                "## 2. 迭代結束與進入驗收確認\n\n"
                "- [ ] 開發者確認高頻迭代結束\n"
            ),
        }

        class _Vfs:
            def exists(self, u: object) -> bool:
                return str(u) in files

            def read_text(self, u: object) -> str:
                key = str(u)
                if key not in files:
                    raise FileNotFoundError(key)
                return files[key]

            def read_bytes(self, u: object) -> bytes:
                return self.read_text(u).encode("utf-8")

            def write_text(self, u: object, text: str) -> None:
                files[str(u)] = text

            def read_json(self, u: object) -> object:
                return json.loads(self.read_text(u))

            def write_json(self, u: object, obj: object) -> None:
                files[str(u)] = json.dumps(obj)

            def stat(self, _u: object) -> object:
                return SimpleNamespace(exists=True, is_dir=False, is_file=True)

            def mkdir(self, _u: object, **_kw: object) -> None:
                return None

            def try_get_physical_path(self, _u: object) -> None:
                return None

        class _Ctx:
            vfs = _Vfs()
            profiler = NullProfiler()
            caller_env: dict[str, str] = {}

            def call(self, _ref: object, req: object) -> TaskOutcome[object]:
                items = getattr(req, "items", ())
                return TaskOutcome(
                    ok=True,
                    value=QueryRegionsOutput(
                        results=tuple(
                            FileRegionsResult(target=it.target, language="markdown", content_hash="h", regions=())
                            for it in items
                        )
                    ),
                )

        prep = run_prepare_revision(
            _Ctx(),  # type: ignore[arg-type]
            PlanPrepareRequest(
                plan_dir=plan_dir,
                step_id="aw.revision",
                raw_param="Hotfix",
                outputs=(),
                ledger_steps=(),
            ),
        )
        self.assertEqual(prep.instance_key, "03")
        updated = files[str(rev_uri)]
        self.assertLess(updated.index("### [REV-03] Hotfix"), updated.index("## 2. 迭代結束與進入驗收確認"))

        # Fill REV-03 while §0 still has [待填寫] and §2 still has unchecked - [ ]: aw.revision#03 must PASS!
        files[str(rev_uri)] = updated.replace(
            "### [REV-03] Hotfix\n- **異動檔案**：\n- **變更摘要**：\n- **驗證結果**：\n- [ ] 完成變更與回歸驗證",
            "### [REV-03] Hotfix\n- **異動檔案**：c.py\n- **變更摘要**：fix\n- **驗證結果**：ok\n- [x] 完成變更與回歸驗證",
        )
        gate_res = run_check_revision(
            _Ctx(),  # type: ignore[arg-type]
            PlanGateRequest(
                plan_dir=plan_dir,
                instance_id="aw.revision@Hotfix#03",
                step_id="aw.revision",
                param="Hotfix",
                outputs=(),
                ledger_steps=(
                    LedgerStepSnapshot(
                        instance_id="aw.revision@Hotfix#03",
                        step_id="aw.revision",
                        param="Hotfix",
                        instance_key="03",
                        files=("revision_log.md",),
                    ),
                ),
                instance_key="03",
            ),
        )
        self.assertEqual(gate_res.status, "PASS", f"Unexpected issues: {gate_res.issues}")

    def test_promote_no_active_and_plan_new_focus_switch_note(self) -> None:
        from types import SimpleNamespace
        from unittest import mock
        from agents_workflow._cli_dtos import (
            PlanMutationOutput,
            PlanNewInput,
            RoadmapPromoteInput,
            TodoPromoteInput,
        )
        from agents_workflow.backlog import (
            run_roadmap_promote,
            run_todo_promote,
        )
        from agents_workflow.plan_engine import run_plan_new
        from core.surface.sdk import SemanticUri
        from core.surface.sdk.advanced import NullProfiler
        from yscb.agents_workflow.sdk import AwConfig, StepSpec

        cfg = AwConfig()
        rm_dir = cfg.paths.roadmap
        plans_dir = cfg.paths.plans
        todo_u = rm_dir.join("TODO.md")
        rm_u = rm_dir.join("side_topic.md")
        active_u = SemanticUri("cache", "agents-workflow/active_plan.json")
        files: dict[str, str] = {
            str(todo_u): "- [ ] **TODO-09** `[core]` Side task\n",
            str(rm_u): "# Side Topic\n",
            str(active_u): '{"active_plan": "2026_12_28_0100_main_plan"}',
            str(plans_dir.join("2026_12_28_0100_main_plan").join("plan.md")): "# Main Plan\n",
        }

        class _Vfs:
            def exists(self, u: object) -> bool:
                s = str(u)
                return s in files or s == str(rm_dir)

            def read_text(self, u: object) -> str:
                key = str(u)
                if key not in files:
                    raise FileNotFoundError(key)
                return files[key]

            def write_text(self, u: object, text: str) -> None:
                files[str(u)] = text

            def read_json(self, u: object) -> object:
                return json.loads(self.read_text(u))

            def write_json(self, u: object, obj: object) -> None:
                files[str(u)] = json.dumps(obj)

            def move(self, src: object, dst: object) -> None:
                files[str(dst)] = files.pop(str(src))

            def iter_entries(self, u: object, **_kw: object) -> tuple[object, ...]:
                if str(u) == str(rm_dir) and str(rm_u) in files:
                    return (rm_u,)
                return ()

            def stat(self, _u: object) -> object:
                return SimpleNamespace(exists=True, is_dir=False, is_file=True)

            def mkdir(self, _u: object, **_kw: object) -> None:
                return None

            def try_get_physical_path(self, _u: object) -> None:
                return None

        class _Agg:
            def has_point(self, _p: str) -> bool:
                return False

        class _Ctx:
            vfs = _Vfs()
            profiler = NullProfiler()
            caller_env: dict[str, str] = {}

            def load_config(self, _cls: object) -> AwConfig:
                return cfg

            def load_contributes(self) -> _Agg:
                return _Agg()

        captured: list[PlanNewInput] = []

        def _fake_plan_new(_ctx: object, req: PlanNewInput, **_kw: object) -> PlanMutationOutput:
            captured.append(req)
            return PlanMutationOutput(
                plan_rel=f"2026_12_28_0200_{req.slug}",
                active_step="aw.discuss@init",
                added_or_changed=("aw.discuss@init",),
                message="ok",
            )

        with mock.patch("agents_workflow.backlog.run_plan_new", side_effect=_fake_plan_new), mock.patch(
            "agents_workflow.backlog.refresh_vscode_plans_snapshot"
        ) as m_refresh:
            run_todo_promote(_Ctx(), TodoPromoteInput(todo_ids=("TODO-09",), slug="side_todo", no_active=True))  # type: ignore[arg-type]
            run_roadmap_promote(_Ctx(), RoadmapPromoteInput(topic="side_topic.md", slug="side_rm", no_active=True))  # type: ignore[arg-type]
        self.assertEqual([r.no_active for r in captured], [True, True])
        self.assertEqual(m_refresh.call_count, 1)

        # Verify plan_new emits focus-switch note when overwriting an existing active_plan, and stays silent with no_active=True
        fake_steps = {"aw.discuss": StepSpec(title="Discuss", summary="Discuss")}
        with mock.patch("agents_workflow.plan_engine._sync_vscode_plans_snapshot"), mock.patch(
            "agents_workflow.plan_engine._resolve_active_frontier_guidance", return_value=((), (), ())
        ), mock.patch("agents_workflow.plan_engine._load_workflow_registries", return_value=(fake_steps, {}, ())), mock.patch(
            "agents_workflow.plan_engine._ensure_frontier_scaffolded", side_effect=lambda _c, _u, _r, steps, _m, **_kw: steps
        ):
            out_keep = run_plan_new(_Ctx(), PlanNewInput(slug="bg_plan", steps=(), no_active=True))  # type: ignore[arg-type]
            self.assertNotIn("active_plan switched", out_keep.message)
            self.assertIn("2026_12_28_0100_main_plan", files[str(active_u)])

            out_switch = run_plan_new(_Ctx(), PlanNewInput(slug="new_main", steps=(), no_active=False))  # type: ignore[arg-type]
            self.assertIn("active_plan switched from '2026_12_28_0100_main_plan'", out_switch.message)
            self.assertIn("--no-active", out_switch.message)
            self.assertIn(out_switch.plan_rel, files[str(active_u)])
