"""Subsystem tests for knowledge_db.lexicon (dual-source merge, bidirectional synonyms, DN/DR rejection)."""

from __future__ import annotations

import importlib
from pathlib import Path
import sys
from types import ModuleType

from core.surface.sdk import ErrorCode, YscbError
from dev.testing import WorkspaceTestFixture


def _import_kdb_submod(dotted: str) -> ModuleType:
    pkg_name = "_kdb_unit_pkg"
    kdb_root = Path(__file__).resolve().parent.parent
    if pkg_name not in sys.modules:
        pkg = ModuleType(pkg_name)
        pkg.__path__ = [str(kdb_root)]
        sys.modules[pkg_name] = pkg
    full_name = f"{pkg_name}.{dotted}"
    if full_name in sys.modules:
        return sys.modules[full_name]
    return importlib.import_module(full_name)


class TestDualSourceLexicon(WorkspaceTestFixture):
    """Verify dual-source lexicon layering, bidirectional synonyms, aliases, filtering, and DN/DR block."""

    def test_bidirectional_synonyms_filtering_and_dn_dr_rejection(self) -> None:
        cfg_mod = _import_kdb_submod("knowledge_db.config")
        lex_store = _import_kdb_submod("knowledge_db.lexicon.store")
        lex_eng = _import_kdb_submod("knowledge_db.lexicon.engine")

        for forbidden in ("DN-01", "DR-12", "dn-99"):
            with self.assertRaises(YscbError) as ctx_err:
                lex_store.validate_lexicon_term_allowed(forbidden)
            self.assertEqual(ctx_err.exception.detail.code, ErrorCode.BUSINESS_FAILURE)

        contributed = {
            "ManagedDoc": cfg_mod.LexiconContribSpec(
                definition="Header-governed Markdown document",
                synonyms=("託管文檔",),
                aliases=("governed_doc",),
                related=("DocSpaces",),
            ),
            "AstGraph": cfg_mod.LexiconContribSpec(
                definition="Deterministic symbol graph",
                synonyms=("符號圖譜",),
            ),
        }
        project = {
            "manageddoc": lex_store.ProjectLexiconRecord(
                term="ManagedDoc",
                definition="專案覆寫版託管文檔定義",
                synonyms=("受管文檔",),
                related=("D1_D4",),
            ),
            "customterm": lex_store.ProjectLexiconRecord(
                term="CustomTerm",
                definition="Project-only custom domain term",
                synonyms=("自訂術語",),
            ),
        }
        idx = lex_eng.build_lexicon_index(contributed, project)

        # Bidirectional synonym lookup from both base and project synonyms finds primary merged entry
        exact_m, _ = idx.lookup_means("託管文檔", exact=True)
        self.assertEqual(len(exact_m), 1)
        self.assertEqual(exact_m[0].term, "ManagedDoc")
        self.assertEqual(exact_m[0].source, "merged")
        self.assertEqual(exact_m[0].definition, "專案覆寫版託管文檔定義")

        exact_proj_syn, _ = idx.lookup_means("受管文檔", exact=True)
        self.assertEqual(len(exact_proj_syn), 1)
        self.assertEqual(exact_proj_syn[0].term, "ManagedDoc")

        # Alias lookup resolves to primary term
        exact_alias, _ = idx.lookup_means("governed_doc", exact=True)
        self.assertEqual(len(exact_alias), 1)
        self.assertEqual(exact_alias[0].term, "ManagedDoc")

        # Substring fallback finds related matches when exact=False
        exact_sub, rel_sub = idx.lookup_means("圖譜", exact=False)
        self.assertEqual(exact_sub, ())
        self.assertEqual(tuple(e.term for e in rel_sub), ("AstGraph",))

        # Source layer filtering works cleanly
        self.assertEqual(tuple(e.term for e in idx.list_entries(source="project")), ("CustomTerm",))
        self.assertEqual(tuple(e.term for e in idx.list_entries(source="contributes")), ("AstGraph",))
        self.assertEqual(tuple(e.term for e in idx.list_entries(source="merged")), ("ManagedDoc",))
