"""Subsystem tests for knowledge_db.lexical (tokenizer + 4-field BM25) and knowledge_db.lexicon."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from types import ModuleType

from core.surface.sdk import ErrorCode, YscbError
from dev.testing import LogicalTestFixture, WorkspaceTestFixture


def _load_kdb_pkg() -> tuple[str, Path]:
    """Ensure knowledge-db source package is importable under synthetic namespace for unit tests."""
    pkg_name = "_kdb_unit_pkg"
    kdb_root = Path(__file__).resolve().parent.parent
    if pkg_name not in sys.modules:
        pkg = ModuleType(pkg_name)
        pkg.__path__ = [str(kdb_root)]
        sys.modules[pkg_name] = pkg
    return (pkg_name, kdb_root)


def _import_kdb_submod(dotted: str) -> ModuleType:
    pkg_name, _ = _load_kdb_pkg()
    full_name = f"{pkg_name}.{dotted}"
    if full_name in sys.modules:
        return sys.modules[full_name]
    return importlib.import_module(full_name)


class TestLexicalAndBM25(LogicalTestFixture):
    """Verify bilingual tokenization, 4-field independent avgdl BM25, exact-match & coverage rules."""

    def test_tokenizer_camel_cjk_mixed_and_stopwords(self) -> None:
        tok_mod = _import_kdb_submod("knowledge_db.lexical.tokenizer")
        toks = tok_mod.tokenize_text("解析HTMLParser與scoped_vfs的return值")
        self.assertIn("html", toks)
        self.assertIn("parser", toks)
        self.assertIn("htmlparser", toks)
        self.assertIn("scoped", toks)
        self.assertIn("vfs", toks)
        self.assertIn("scopedvfs", toks)
        self.assertIn("解析", toks)
        self.assertNotIn("return", toks)
        self.assertNotIn("的", toks)
        self.assertEqual(tok_mod.extract_last_segment("Foo.Bar::load_binary"), "load_binary")

    def test_four_field_independent_avgdl_last_segment_and_coverage_bypass(self) -> None:
        bm25_mod = _import_kdb_submod("knowledge_db.lexical.bm25")
        c_short_name = bm25_mod.Bm25CandidateDoc(
            symbol_id="a.py::Foo.run_sync",
            name="Foo.run_sync",
            fqn="Foo.run_sync",
            len_name=3,
            len_sig=4,
            len_members=0,
            len_doc=300,
            term_field_freqs={"run": (1, 1, 0, 0), "sync": (1, 1, 0, 0), "runsync": (1, 0, 0, 0)},
        )
        c_doc_only = bm25_mod.Bm25CandidateDoc(
            symbol_id="b.py::OtherHelper",
            name="OtherHelper",
            fqn="OtherHelper",
            len_name=2,
            len_sig=3,
            len_members=0,
            len_doc=5,
            term_field_freqs={"run": (0, 0, 0, 1), "sync": (0, 0, 0, 1)},
        )
        stats = bm25_mod.FieldStats(total_docs=10, avgdl_name=2.5, avgdl_sig=4.0, avgdl_members=1.0, avgdl_doc=50.0)
        hits = bm25_mod.score_bm25_candidates(
            (c_short_name, c_doc_only),
            query_term_weights={"run": 1.0, "sync": 1.0, "runsync": 1.0},
            base_tokens=frozenset({"run", "sync", "runsync"}),
            term_doc_freqs={"run": 2, "sync": 2, "runsync": 1},
            stats=stats,
            raw_identifier="run_sync",
        )
        self.assertEqual(len(hits), 2)
        self.assertEqual(hits[0].symbol_id, "a.py::Foo.run_sync")
        self.assertTrue(hits[0].exact_match)
        self.assertGreater(hits[0].score, hits[1].score * 2.0)

        # Subword coverage < 0.50 rejects noisy single-token match when >= 3 base tokens and not exact
        c_noisy = bm25_mod.Bm25CandidateDoc(
            symbol_id="c.py::ConfigOnly",
            name="ConfigOnly",
            fqn="ConfigOnly",
            len_name=2,
            len_sig=2,
            len_members=0,
            len_doc=2,
            term_field_freqs={"config": (1, 0, 0, 0)},
        )
        # Exact match on joined 'foobar' still bypasses 1/3 < 0.50 rejection
        c_exact_bypass = bm25_mod.Bm25CandidateDoc(
            symbol_id="d.py::foo_bar",
            name="foo_bar",
            fqn="foo_bar",
            len_name=1,
            len_sig=1,
            len_members=0,
            len_doc=0,
            term_field_freqs={"foobar": (1, 0, 0, 0)},
        )
        hits2 = bm25_mod.score_bm25_candidates(
            (c_noisy, c_exact_bypass),
            query_term_weights={"foo": 1.0, "bar": 1.0, "foobar": 1.0, "config": 1.0},
            base_tokens=frozenset({"foo", "bar", "foobar", "config"}),
            term_doc_freqs={"foo": 1, "bar": 1, "foobar": 1, "config": 5},
            stats=stats,
            raw_identifier="foo_bar",
        )
        self.assertEqual(tuple(h.symbol_id for h in hits2), ("d.py::foo_bar",))

        # Docstring-only mention must NOT trigger exact_match=True / 2.0x boost
        c_doc_mention = bm25_mod.Bm25CandidateDoc(
            symbol_id="e.py::Unrelated",
            name="Unrelated",
            fqn="Unrelated",
            len_name=1,
            len_sig=1,
            len_members=0,
            len_doc=5,
            term_field_freqs={"foobar": (0, 0, 0, 1)},
        )
        doc_hits = bm25_mod.score_bm25_candidates(
            (c_doc_mention,),
            query_term_weights={"foobar": 1.0},
            base_tokens=frozenset({"foobar"}),
            term_doc_freqs={"foobar": 1},
            stats=stats,
            raw_identifier="foobar",
        )
        self.assertEqual(len(doc_hits), 1)
        self.assertFalse(doc_hits[0].exact_match)


class TestDualSourceLexicon(WorkspaceTestFixture):
    """Verify dual-source lexicon layering, bidirectional synonyms, Max-Weight Retention, and DN/DR block."""

    def test_bidirectional_synonyms_max_weight_and_dn_dr_rejection(self) -> None:
        cfg_mod = _import_kdb_submod("knowledge_db.config")
        lex_store = _import_kdb_submod("knowledge_db.lexicon.store")
        lex_eng = _import_kdb_submod("knowledge_db.lexicon.engine")

        for forbidden in ("DN-01", "DR-12", "dn-99"):
            with self.assertRaises(YscbError) as ctx_err:
                lex_store.validate_lexicon_term_allowed(forbidden)
            self.assertEqual(ctx_err.exception.detail.code, ErrorCode.BUSINESS_FAILURE)

        contributed = {
            "RRF": cfg_mod.LexiconContribSpec(
                definition="Reciprocal Rank Fusion",
                synonyms=("倒數排名融合",),
                aliases=("rank_fusion",),
                related=("BM25",),
            )
        }
        project = {
            "rrf": lex_store.ProjectLexiconRecord(
                term="RRF",
                definition="專案覆寫版 RRF 定義",
                synonyms=("雙軌排名融合",),
                related=("hybrid_search",),
            )
        }
        idx = lex_eng.build_lexicon_index(contributed, project)

        # Bidirectional synonym lookup finds primary merged entry
        exact_m, _ = idx.lookup_means("倒數排名融合", exact=True)
        self.assertEqual(len(exact_m), 1)
        self.assertEqual(exact_m[0].term, "RRF")
        self.assertEqual(exact_m[0].source, "merged")
        self.assertEqual(exact_m[0].definition, "專案覆寫版 RRF 定義")

        # 0ms reverse expansion assigns 0.6 to RRF & sibling synonyms, 0.25 to related, 1.0 to base
        exp = idx.expand_query("倒數排名融合")
        self.assertEqual(exp.term_weights.get("rrf"), 0.6)
        self.assertEqual(exp.term_weights.get("bm25"), 0.25)
        self.assertEqual(exp.term_weights.get("倒數"), 1.0)

        # Pure-ASCII short lexicon key 'ast' must NOT falsely expand inside 'fastembed'
        idx2 = lex_eng.build_lexicon_index(
            {"ast": cfg_mod.LexiconContribSpec(definition="Abstract Syntax Tree", synonyms=("語法樹",))},
            {},
        )
        exp_no_sub = idx2.expand_query("fastembed")
        self.assertEqual(exp_no_sub.expanded_terms, ())
