"""Unit and integration tests for agents-workflow 2.0 foundation, SDK, and AW_VERIFY_MARKDOWN_REF."""

from __future__ import annotations

from core.surface.sdk import SemanticUri
from dev.testing import (
    LogicalTestFixture,
    TestRequirement,
    WorkspaceTestFixture,
    assert_outcome_ok,
    requires,
)

import yscb.agents_workflow.sdk as aw_sdk

from agents_workflow._byte_patch import ByteEdit, apply_byte_edits
from agents_workflow.affix import normalize_affix_token, resolve_effective_skill_names
from agents_workflow.frontmatter import (
    has_frontmatter_delimiters,
    parse_frontmatter,
    rewrite_frontmatter_name,
)


class TestAwFoundationPrimitives(LogicalTestFixture):
    """Pure logic tests for _byte_patch, frontmatter, affix, and extract_active_requirement_ids."""

    def test_byte_patch_and_error_guards(self) -> None:
        src = b"alpha beta gamma"
        out = apply_byte_edits(
            src,
            (
                ByteEdit(6, 10, b"BETA"),
                ByteEdit(0, 5, b"ALPHA"),
                ByteEdit(16, 16, b"!"),
            ),
        )
        self.assertEqual(out, b"ALPHA BETA gamma!")
        self.assertEqual(apply_byte_edits(src, ()), src)
        with self.assertRaises(ValueError):
            apply_byte_edits(src, (ByteEdit(0, 6, b"x"), ByteEdit(5, 8, b"y")))
        with self.assertRaises(ValueError):
            apply_byte_edits(src, (ByteEdit(2, 2, b"a"), ByteEdit(2, 2, b"b")))
        with self.assertRaises(ValueError):
            apply_byte_edits(src, (ByteEdit(0, 99, b"x"),))

    def test_frontmatter_parse_duplicate_reject_and_rewrite(self) -> None:
        raw = (
            "---\n"
            "name: research\n"
            "description: >\n"
            "  Run deep research\n"
            "  with evidence.\n"
            "allowed-tools: Read, Grep\n"
            "disable-model-invocation: true\n"
            "---\n"
            "# Research\n"
        )
        self.assertTrue(has_frontmatter_delimiters(raw))
        parsed = parse_frontmatter(raw)
        self.assertEqual(parsed.fields["name"], "research")
        self.assertEqual(parsed.fields["description"], "Run deep research with evidence.")
        self.assertIs(parsed.fields["disable-model-invocation"], True)
        rewritten = rewrite_frontmatter_name(raw, "yscb-research")
        self.assertIn("name: yscb-research\n", rewritten)
        self.assertTrue(rewritten.endswith("# Research\n"))

        dup = "---\nname: a\nname: b\n---\nbody\n"
        with self.assertRaises(ValueError):
            parse_frontmatter(dup)
        unexpanded = "---\nname: a\n@{if.begin}(target=\"claude\")\n---\nbody\n"
        self.assertTrue(has_frontmatter_delimiters(unexpanded))
        with self.assertRaises(ValueError):
            parse_frontmatter(unexpanded)

    def test_affix_five_step_normalization_and_collision(self) -> None:
        self.assertEqual(normalize_affix_token("yscb", kind="prefix"), "yscb-")
        self.assertEqual(normalize_affix_token("yscb-", kind="prefix"), "yscb-")
        self.assertEqual(normalize_affix_token("v2", kind="postfix"), "-v2")
        mapped = resolve_effective_skill_names(
            {"research": True, "yscb-cli-guide": True, "how-to-yscb": False},
            prefix="yscb",
            postfix="v2",
        )
        self.assertEqual(mapped["research"], "yscb-research-v2")
        self.assertEqual(mapped["yscb-cli-guide"], "yscb-cli-guide-v2")
        self.assertEqual(mapped["how-to-yscb"], "how-to-yscb")

        with self.assertRaises(ValueError):
            resolve_effective_skill_names({"research": True, "yscb-research": True}, prefix="yscb")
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


class TestAwVerifyMarkdownService(WorkspaceTestFixture):
    """Live AST 2.0 integration tests for AW_VERIFY_MARKDOWN_REF."""

    @requires(TestRequirement.WORKSPACE)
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
