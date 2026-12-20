"""Orthogonal content, declaration-contract, and comment-free semantic hashing utilities."""

from __future__ import annotations

from collections.abc import Sequence
import hashlib
import json
import re

from .models import (
    CallableDetail,
    ImportSpec,
    SectionDetail,
    SymbolDetail,
    SymbolNode,
    TypeDetail,
    ValueDetail,
)

_WS_COLLAPSE_RE = re.compile(r"\s+")
_COMMENT_NODE_TYPES: frozenset[str] = frozenset(
    {
        "comment",
        "line_comment",
        "block_comment",
        "html_comment",
    }
)


def compute_content_hash(source_bytes: bytes) -> str:
    """Return full lowercase SHA-256 hex digest of raw UTF-8 source bytes."""
    return hashlib.sha256(source_bytes).hexdigest()


def _detail_contract_dict(detail: SymbolDetail | None) -> dict[str, object] | None:
    if detail is None:
        return None
    if isinstance(detail, CallableDetail):
        return {
            "detail_kind": "callable",
            "signature": detail.signature,
            "return_type": detail.return_type,
            "arg_count": detail.arg_count,
            "visibility": detail.visibility,
            "modifiers": list(detail.modifiers),
            "decorators": list(detail.decorators),
        }
    if isinstance(detail, TypeDetail):
        return {
            "detail_kind": "type",
            "signature": detail.signature,
            "bases": list(detail.bases),
            "visibility": detail.visibility,
            "modifiers": list(detail.modifiers),
            "decorators": list(detail.decorators),
        }
    if isinstance(detail, ValueDetail):
        return {
            "detail_kind": "value",
            "type_expr": detail.type_expr,
            "visibility": detail.visibility,
            "modifiers": list(detail.modifiers),
        }
    if isinstance(detail, SectionDetail):
        return {
            "detail_kind": "section",
            "level": detail.level,
        }
    return None


def _symbol_contract_dict(node: SymbolNode) -> dict[str, object]:
    """Project a SymbolNode to its line- and body-independent declaration contract."""
    return {
        "id": node.id,
        "name": node.name,
        "scope_path": list(node.scope_path),
        "fqn": node.fqn,
        "kind": node.kind,
        "language": node.language,
        "detail": _detail_contract_dict(node.detail),
        "children": [_symbol_contract_dict(child) for child in node.children],
    }


def compute_decl_sig_hash(
    imports: Sequence[ImportSpec],
    is_barrel: bool,
    exported_names: Sequence[str],
    root_nodes: Sequence[SymbolNode],
) -> str:
    """Compute declaration-signature hash excluding spans, docstrings, bodies, and comments."""
    payload = {
        "imports": [
            {
                "local_alias": imp.local_alias,
                "target_expr": imp.target_expr,
                "relative_level": imp.relative_level,
                "flags": list(imp.flags),
            }
            for imp in imports
        ],
        "is_barrel": is_barrel,
        "exported_names": list(exported_names),
        "symbols": [_symbol_contract_dict(n) for n in root_nodes],
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def compute_text_semantic_hash(text: str) -> str:
    """Compute normalized whitespace-insensitive SHA-256 hash for non-CST parsers."""
    norm = _WS_COLLAPSE_RE.sub(" ", text).strip()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def _is_docstring_expr_stmt(node: object, parent_type: str, is_first_named_in_block: bool) -> bool:
    import tree_sitter as ts

    if not isinstance(node, ts.Node):
        return False
    if not is_first_named_in_block:
        return False
    if node.type != "expression_statement":
        return False
    if parent_type not in ("module", "block"):
        return False
    named = node.named_children
    return len(named) == 1 and named[0].type == "string"


def compute_cst_semantic_hash(root_node: object, source_bytes: bytes) -> str:
    """Compute SHA-256 over non-comment, non-docstring CST leaf tokens normalized for whitespace."""
    import tree_sitter as ts

    if not isinstance(root_node, ts.Node):
        return compute_text_semantic_hash(source_bytes.decode("utf-8", errors="replace"))
    tokens: list[str] = []
    stack: list[tuple[ts.Node, str, bool]] = [(root_node, "", False)]
    while stack:
        node, p_type, is_first = stack.pop()
        ntype = node.type
        if ntype in _COMMENT_NODE_TYPES or "comment" in ntype:
            continue
        if _is_docstring_expr_stmt(node, p_type, is_first):
            continue
        children = node.children
        if not children:
            raw_tok = source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace").strip()
            if raw_tok:
                tokens.append(f"{ntype}:{raw_tok}")
            continue
        first_named_seen = False
        child_frames: list[tuple[ts.Node, str, bool]] = []
        for ch in children:
            is_first_named = False
            if ch.is_named and not first_named_seen and ch.type not in _COMMENT_NODE_TYPES:
                is_first_named = True
                first_named_seen = True
            child_frames.append((ch, ntype, is_first_named))
        for frame in reversed(child_frames):
            stack.append(frame)
    joined = "\x1f".join(tokens)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()
