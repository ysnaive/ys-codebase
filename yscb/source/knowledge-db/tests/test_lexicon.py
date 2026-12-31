"""Subsystem tests for knowledge_db.lexicon (dual-source merge, synonyms, CRUD, and racy-clean cache)."""

from __future__ import annotations

from unittest.mock import patch

from core.surface.sdk import ErrorCode, YscbError
from core.surface.sdk.advanced import VfsStat
from dev.testing import LogicalTestFixture
from yscb.knowledge_db.sdk import MeansInput

from knowledge_db.config import LexiconContribSpec
from knowledge_db.entry_dtos import LexiconMutateInput, LexiconRemoveInput
from knowledge_db.lexicon import engine as lex_eng
from knowledge_db.lexicon import mutations as lex_mut
from knowledge_db.lexicon import store as lex_store


class TestDualSourceLexicon(LogicalTestFixture):
    """Verify dual-source lexicon layering, bidirectional synonyms, aliases, filtering, and DN/DR block."""

    def test_bidirectional_synonyms_filtering_and_dn_dr_rejection(self) -> None:
        for forbidden in ("", "   ", "DN-01", "DR-12", "dn-99"):
            with self.assertRaises(YscbError) as ctx_err:
                lex_store.validate_lexicon_term_allowed(forbidden)
            self.assertEqual(ctx_err.exception.detail.code, ErrorCode.BUSINESS_FAILURE)

        contributed = {
            "ManagedDoc": LexiconContribSpec(
                definition="Header-governed Markdown document",
                synonyms=("託管文檔",),
                aliases=("governed_doc",),
                related=("DocSpaces",),
            ),
            "AstGraph": LexiconContribSpec(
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

        exact_m, _ = idx.lookup_means("託管文檔", exact=True)
        self.assertEqual(len(exact_m), 1)
        self.assertEqual(exact_m[0].term, "ManagedDoc")
        self.assertEqual(exact_m[0].source, "merged")
        self.assertEqual(exact_m[0].definition, "專案覆寫版託管文檔定義")

        exact_proj_syn, _ = idx.lookup_means("受管文檔", exact=True)
        self.assertEqual(len(exact_proj_syn), 1)
        self.assertEqual(exact_proj_syn[0].term, "ManagedDoc")

        exact_alias, _ = idx.lookup_means("governed_doc", exact=True)
        self.assertEqual(len(exact_alias), 1)
        self.assertEqual(exact_alias[0].term, "ManagedDoc")

        exact_sub, rel_sub = idx.lookup_means("圖譜", exact=False)
        self.assertEqual(exact_sub, ())
        self.assertEqual(tuple(e.term for e in rel_sub), ("AstGraph",))

        self.assertEqual(tuple(e.term for e in idx.list_entries(source="project")), ("CustomTerm",))
        self.assertEqual(tuple(e.term for e in idx.list_entries(source="contributes")), ("AstGraph",))
        self.assertEqual(tuple(e.term for e in idx.list_entries(source="merged")), ("ManagedDoc",))

        out = lex_mut.execute_means(MeansInput(terms=("託管文檔", "UnknownTerm")), idx)
        self.assertEqual(out.queries, ("託管文檔", "UnknownTerm"))
        self.assertEqual(tuple(e.term for e in out.exact_matches), ("ManagedDoc",))
        self.assertEqual(out.unmatched_terms, ("UnknownTerm",))
        with self.assertRaises(YscbError) as empty_err:
            lex_mut.execute_means(MeansInput(terms=("   ",)), idx)
        self.assertEqual(empty_err.exception.detail.code, ErrorCode.CODEC_VALIDATION_FAILED)

    def test_lexicon_cache_checks_exists_and_racy_clean_window(self) -> None:
        raw_content: dict[str, bytes] = {}
        mtime_box = [100_000_000_000]
        read_json_calls = 0

        class _MemVfs:
            def exists(self, uri: str) -> bool:
                return uri in raw_content

            def stat(self, uri: str) -> VfsStat:
                data = raw_content.get(uri)
                if data is None:
                    return VfsStat(exists=False, is_dir=False, is_readonly=False, size_bytes=0, mtime_ns=0, ino=0)
                return VfsStat(exists=True, is_dir=False, is_readonly=False, size_bytes=len(data), mtime_ns=mtime_box[0], ino=1)

            def read_bytes(self, uri: str) -> bytes:
                return raw_content[uri]

            def read_json(self, uri: str) -> object:
                nonlocal read_json_calls
                read_json_calls += 1
                import json

                return json.loads(raw_content[uri].decode("utf-8"))

            def write_json(self, uri: str, payload: object, indent: int = 2) -> None:
                import json

                raw_content[uri] = json.dumps(payload, indent=indent).encode("utf-8")

        class _Agg:
            def has_point(self, name: str) -> bool:
                return name == "lexicon"

            def decode_point(self, _name: str, _tp: object) -> object:
                return {"BaseTerm": LexiconContribSpec(definition="Base def")}

        class _Ctx:
            vfs = _MemVfs()

            def load_contributes(self) -> object:
                return _Agg()

        ctx = _Ctx()
        with patch.object(lex_mut.time, "time_ns", return_value=100_500_000_000):
            # Missing lexicon.json: VfsStat.exists=False caches file_sig=(False, 0, 0) without error
            idx0, cache0 = lex_mut.load_merged_lexicon_cached(ctx, None)
            self.assertEqual(cache0.file_sig, (False, 0, 0))
            self.assertEqual(tuple(e.term for e in idx0.list_entries()), ("BaseTerm",))
            idx0_hit, cache0_hit = lex_mut.load_merged_lexicon_cached(ctx, cache0)
            self.assertIs(idx0_hit, idx0)
            self.assertIs(cache0_hit, cache0)

            # Create lexicon.json inside 2s racy-clean window (same mtime & same byte size edit must invalidate)
            raw_content[lex_store.LEXICON_STORAGE_URI] = b'{"schema_version": 1, "entries": {"Alpha": {"definition": "AAA"}}}'
            idx1, cache1 = lex_mut.load_merged_lexicon_cached(ctx, cache0)
            self.assertEqual(read_json_calls, 1)
            self.assertEqual(idx1.lookup_means("Alpha", exact=True)[0][0].definition, "AAA")

            # Unchanged file hits cache without re-reading JSON
            idx1_hit, _ = lex_mut.load_merged_lexicon_cached(ctx, cache1)
            self.assertIs(idx1_hit, idx1)
            self.assertEqual(read_json_calls, 1)

            # Same-size, same-mtime overwrite within racy-clean window invalidates via content hash
            raw_content[lex_store.LEXICON_STORAGE_URI] = b'{"schema_version": 1, "entries": {"Alpha": {"definition": "BBB"}}}'
            idx2, cache2 = lex_mut.load_merged_lexicon_cached(ctx, cache1)
            self.assertEqual(read_json_calls, 2)
            self.assertEqual(idx2.lookup_means("Alpha", exact=True)[0][0].definition, "BBB")

            # Mutations CRUD + read-only Contributes protection
            add_out, _ = lex_mut.execute_lexicon_add(LexiconMutateInput(term="Beta", definition="B1", synonyms="b1, b1"), ctx)
            self.assertEqual(add_out.action, "added")
            set_out, _ = lex_mut.execute_lexicon_set(LexiconMutateInput(term="Beta", definition="B2"), ctx)
            self.assertEqual(set_out.action, "updated")
            with self.assertRaises(YscbError) as ro_err:
                lex_mut.execute_lexicon_remove(LexiconRemoveInput(term="BaseTerm"), ctx)
            self.assertEqual(ro_err.exception.detail.code, ErrorCode.BUSINESS_FAILURE)
            rm_out = lex_mut.execute_lexicon_remove(LexiconRemoveInput(term="Beta"), ctx)
            self.assertEqual(rm_out.action, "removed")
