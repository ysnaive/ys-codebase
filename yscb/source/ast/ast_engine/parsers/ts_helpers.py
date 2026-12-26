"""Zero-language-branch CST inspection helpers driven purely by LanguageSpec rules."""

from __future__ import annotations

import bisect
import re
from types import ModuleType
from typing import Optional

from ..models import (
    ImportSpec,
    ScopeRulesSpec,
    Span,
    VisibilityRulesSpec,
    make_span_from_points,
    strip_angle_generics,
)

_TS_CACHE: list[ModuleType] = []


def _get_ts() -> ModuleType:
    if not _TS_CACHE:
        import tree_sitter as ts

        _TS_CACHE.append(ts)
    return _TS_CACHE[0]

_VIS_KEYWORDS: frozenset[str] = frozenset({"public", "private", "protected", "internal"})
_MOD_KEYWORDS: frozenset[str] = frozenset(
    {
        "public", "private", "protected", "internal", "static", "abstract", "virtual",
        "override", "sealed", "partial", "async", "readonly", "const", "extern",
        "inline", "constexpr", "export", "default", "final", "unsafe",
    }
)
_CPP_INCLUDE_RE = re.compile(r'#include\s*[<"]([^>"]+)[>"]')
_USING_ALIAS_RE = re.compile(r"using\s+([A-Za-z0-9_]+)\s*=\s*([A-Za-z0-9_.:]+)")
_USING_NS_RE = re.compile(r"using\s+(?:namespace\s+|static\s+)?([A-Za-z0-9_.:]+)")
_JS_FROM_RE = re.compile(r"""from\s+['"]([^'"]+)['"]""")
_JS_SPEC_RE = re.compile(r"^(?:type\s+(?!as\s+[A-Za-z0-9_$]+\s*$))?([A-Za-z0-9_$*]+)(?:\s+as\s+([A-Za-z0-9_$]+))?$")
_JS_DEFAULT_MIXED_RE = re.compile(r"^import\s+(?:type\s+(?=[A-Za-z0-9_$]+\s*,))?([A-Za-z0-9_$]+)\s*,")
_CJS_REQ_RE = re.compile(r"""require\s*\(\s*['"]([^'"]+)['"]\s*\)""")
_WRAPPER_ANCESTORS: frozenset[str] = frozenset(
    {"decorated_definition", "lexical_declaration", "variable_declaration", "export_statement"}
)
_STATIC_DECORATORS: frozenset[str] = frozenset({"staticmethod", "classmethod"})


def clean_doc_summary(raw_doc: str) -> str:
    """Clean raw docstring or comment block and return its first concise summary line."""
    text = raw_doc.strip()
    if not text:
        return ""
    for q in ('"""', "'''", '"', "'"):
        if text.startswith(q) and text.endswith(q) and len(text) >= 2 * len(q):
            text = text[len(q) : -len(q)].strip()
            break
    if text.startswith("/**"):
        text = text[3:]
    elif text.startswith("/*"):
        text = text[2:]
    if text.endswith("*/"):
        text = text[:-2]
    for line in text.splitlines():
        cleaned = line.strip().lstrip("*/#").strip()
        if cleaned.startswith("<summary>"):
            cleaned = cleaned[len("<summary>") :]
            if cleaned.endswith("</summary>"):
                cleaned = cleaned[: -len("</summary>")]
            cleaned = cleaned.strip()
        if cleaned and not cleaned.startswith("</summary>"):
            return cleaned[:240]
    return ""


def extract_modifiers_and_decorators(node: object, source_bytes: bytes) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Extract canonical modifier tokens and decorator names from a definition CST node."""
    ts = _get_ts()

    if not isinstance(node, ts.Node):
        return ((), ())
    mods: list[str] = []
    decs: list[str] = []
    cur = node.parent
    while cur is not None and cur.type in _WRAPPER_ANCESTORS:
        if cur.type == "export_statement" and "exported" not in mods:
            mods.append("exported")
        elif cur.type == "decorated_definition":
            for ch in cur.children:
                if ch.type == "decorator":
                    txt = source_bytes[ch.start_byte : ch.end_byte].decode("utf-8", errors="replace").strip().lstrip("@")
                    if txt:
                        decs.append(txt.split("(", 1)[0].strip())
        cur = cur.parent
    for ch in node.children:
        ct = ch.type
        if ct in (
            "modifier",
            "accessibility_modifier",
            "override_modifier",
            "storage_class_specifier",
            "type_qualifier",
            "virtual",
            "async",
            "static",
            "readonly",
            "abstract",
        ):
            tok = source_bytes[ch.start_byte : ch.end_byte].decode("utf-8", errors="replace").strip().lower()
            for part in tok.split():
                if part in _MOD_KEYWORDS and part not in mods:
                    mods.append(part)
        elif ct == "attribute_list":
            txt = source_bytes[ch.start_byte : ch.end_byte].decode("utf-8", errors="replace").strip().strip("[]")
            if txt:
                decs.append(txt.split("(", 1)[0].strip())
        elif ct == "modifiers":
            tok = source_bytes[ch.start_byte : ch.end_byte].decode("utf-8", errors="replace").strip().lower()
            for part in tok.split():
                if part in _MOD_KEYWORDS and part not in mods:
                    mods.append(part)
    for dec in decs:
        if dec.rsplit(".", 1)[-1] in _STATIC_DECORATORS and "static" not in mods:
            mods.append("static")
    head_txt = source_bytes[node.start_byte : min(node.end_byte, node.start_byte + 80)].decode("utf-8", errors="replace")
    first_tok = head_txt.lstrip().split(None, 1)[0].lower() if head_txt.strip() else ""
    if first_tok == "async" and "async" not in mods:
        mods.append("async")
    return (tuple(mods), tuple(decs))


def resolve_visibility(
    node: object,
    source_bytes: bytes,
    rules: VisibilityRulesSpec,
    parent_kind: Optional[str],
    short_name: str,
    modifiers: tuple[str, ...],
) -> str:
    """Infer symbol visibility strictly from VisibilityRulesSpec without language branches."""
    ts = _get_ts()

    mod_set = set(modifiers)
    if "public" in mod_set:
        return "public"
    if "private" in mod_set and "protected" in mod_set:
        return "private"
    if "protected" in mod_set and "internal" in mod_set:
        return "protected"
    for v in ("protected", "internal", "private"):
        if v in mod_set:
            return v
    if rules.sibling_access_node and isinstance(node, ts.Node):
        curr = node.prev_named_sibling
        while curr is not None:
            if curr.type == rules.sibling_access_node:
                spec_txt = source_bytes[curr.start_byte : curr.end_byte].decode("utf-8", errors="replace").strip().rstrip(":").strip().lower()
                if spec_txt in _VIS_KEYWORDS:
                    return spec_txt
                break
            curr = curr.prev_named_sibling
    if rules.preserve_dunder_public and short_name.startswith("__") and short_name.endswith("__") and len(short_name) >= 4:
        return "public"
    if rules.prefix_rules:
        for prefix in sorted(rules.prefix_rules.keys(), key=len, reverse=True):
            if prefix and short_name.startswith(prefix):
                return rules.prefix_rules[prefix]
    if parent_kind and parent_kind in rules.default_by_parent_kind:
        return rules.default_by_parent_kind[parent_kind]
    return rules.default_top_level or "public"


def resolve_out_of_line_name(
    raw_name: str,
    base_scope: tuple[str, ...],
    kind: str,
    rules: ScopeRulesSpec,
) -> tuple[str, tuple[str, ...], str]:
    """Split qualified out-of-line definitions such as 'core::Engine::Step' into (name, scope_path, kind)."""
    if not rules.out_of_line_qualified_defs or not rules.separator or rules.separator not in raw_name:
        return (raw_name, base_scope, kind)
    cleaned = strip_angle_generics(raw_name).strip()
    parts = [p.strip() for p in cleaned.split(rules.separator) if p.strip()]
    if len(parts) < 2:
        return (raw_name, base_scope, kind)
    new_kind = "method" if kind in ("function", "") else kind
    return (parts[-1], (*base_scope, *parts[:-1]), new_kind)


def extract_param_types_and_arg_count(
    params_node: object,
    source_bytes: bytes,
    self_aliases: tuple[str, ...],
) -> tuple[tuple[str, ...], int]:
    """Extract normalized parameter type tokens and receiver-deducted argument count from a parameter list."""
    ts = _get_ts()

    if not isinstance(params_node, ts.Node):
        return ((), 0)
    self_set = set(self_aliases)
    param_types: list[str] = []
    count = 0
    first_seen = False
    for ch in params_node.named_children:
        if ch.type in ("comment", "line_comment", "block_comment"):
            continue
        raw_txt = source_bytes[ch.start_byte : ch.end_byte].decode("utf-8", errors="replace").strip()
        if not raw_txt or raw_txt in ("/", "*"):
            continue
        first_ident = raw_txt.split(":", 1)[0].split("=", 1)[0].strip().lstrip("*")
        if not first_seen and first_ident in self_set:
            first_seen = True
            continue
        first_seen = True
        count += 1
        type_node = ch.child_by_field_name("type")
        if type_node is not None:
            t_txt = source_bytes[type_node.start_byte : type_node.end_byte].decode("utf-8", errors="replace").strip().lstrip(":").strip()
            param_types.append(" ".join(t_txt.split()))
        else:
            if ":" in raw_txt:
                t_part = raw_txt.split(":", 1)[1].split("=", 1)[0].strip()
                param_types.append(" ".join(t_part.split()))
            else:
                toks = raw_txt.split("=")[0].strip().split()
                if len(toks) >= 2:
                    param_types.append(" ".join(toks[:-1]))
                else:
                    param_types.append(raw_txt.split("=", 1)[0].strip())
    return (tuple(param_types), count)


def extract_call_arg_count(
    call_node: object,
    comment_starts: Optional[list[int]] = None,
) -> Optional[int]:
    """Count named argument expressions on a call/invocation CST node, with O(1)/O(log C) comment-free fast path."""
    ts = _get_ts()

    if not isinstance(call_node, ts.Node):
        return None
    args_node = call_node.child_by_field_name("arguments")
    if args_node is None:
        for ch in call_node.named_children:
            if ch.type in ("argument_list", "arguments"):
                args_node = ch
                break
    if args_node is None:
        return None
    if comment_starts is not None:
        if not comment_starts:
            return args_node.named_child_count
        idx = bisect.bisect_left(comment_starts, args_node.start_byte)
        if idx >= len(comment_starts) or comment_starts[idx] >= args_node.end_byte:
            return args_node.named_child_count
    cnt = 0
    for ch in args_node.named_children:
        if ch.type not in ("comment", "line_comment", "block_comment"):
            cnt += 1
    return cnt


def _make_import_span(node: object, source_bytes: bytes) -> Span:
    ts = _get_ts()

    if isinstance(node, ts.Node):
        return make_span_from_points(source_bytes, node.start_byte, node.end_byte, node.start_point, node.end_point)
    return Span(0, 0, 1, 0, 1, 0)


def extract_imports_from_node(import_node: object, source_bytes: bytes) -> list[ImportSpec]:
    """Extract normalized ImportSpec facts from any language's @import.stmt CST node."""
    ts = _get_ts()

    if not isinstance(import_node, ts.Node):
        return []
    text = source_bytes[import_node.start_byte : import_node.end_byte].decode("utf-8", errors="replace").strip()
    span = _make_import_span(import_node, source_bytes)
    ntype = import_node.type
    out: list[ImportSpec] = []

    if ntype == "import_from_statement":
        body = " ".join(line.split("#", 1)[0].strip() for line in text.splitlines())
        m = re.match(r"^from\s+(\.*)([A-Za-z0-9_.]*)\s+import\s+\(?(.+?)\)?$", body)
        if m is not None:
            dots, mod_path, names_part = m.group(1), m.group(2).strip(), m.group(3)
            rel_level = len(dots)
            base_expr = f"{dots}{mod_path}"
            sep = "" if (not base_expr or base_expr.endswith(".")) else "."
            for raw_item in names_part.split(","):
                item = raw_item.strip().strip("()")
                if not item:
                    continue
                if item == "*":
                    wild_alias = f"*:{base_expr}" if base_expr else "*"
                    out.append(ImportSpec(wild_alias, f"{base_expr}{sep}*", span, relative_level=rel_level, flags=("wildcard",)))
                elif " as " in item:
                    orig, alias = item.split(" as ", 1)
                    out.append(ImportSpec(alias.strip(), f"{base_expr}{sep}{orig.strip()}", span, relative_level=rel_level))
                else:
                    out.append(ImportSpec(item, f"{base_expr}{sep}{item}", span, relative_level=rel_level))
        return out

    if ntype == "import_statement" and text.startswith("import ") and "from " not in text and "{" not in text:
        clause = text[len("import ") :].split("#", 1)[0].strip().rstrip(";")
        for part in clause.split(","):
            item = part.strip()
            if not item:
                continue
            if " as " in item:
                orig, alias = item.split(" as ", 1)
                out.append(ImportSpec(alias.strip(), orig.strip(), span))
            else:
                out.append(ImportSpec(item, item, span))
        return out

    if ntype == "variable_declarator":
        m_req = _CJS_REQ_RE.search(text)
        if m_req is not None:
            mod_spec = m_req.group(1).strip()
            rel_lvl = 1 if mod_spec.startswith("./") else (2 if mod_spec.startswith("../") else 0)
            name_nd = import_node.child_by_field_name("name")
            if name_nd is not None and name_nd.type == "object_pattern":
                for prop in name_nd.named_children:
                    if prop.type == "shorthand_property_identifier_pattern":
                        sym_nm = source_bytes[prop.start_byte : prop.end_byte].decode("utf-8", errors="replace").strip()
                        if sym_nm:
                            out.append(ImportSpec(sym_nm, f"{mod_spec}:{sym_nm}", span, relative_level=rel_lvl))
                    elif prop.type == "pair_pattern":
                        k_nd = prop.child_by_field_name("key")
                        v_nd = prop.child_by_field_name("value")
                        orig = source_bytes[k_nd.start_byte : k_nd.end_byte].decode("utf-8", errors="replace").strip() if k_nd is not None else ""
                        alias = source_bytes[v_nd.start_byte : v_nd.end_byte].decode("utf-8", errors="replace").strip() if v_nd is not None else orig
                        if orig and alias:
                            out.append(ImportSpec(alias, f"{mod_spec}:{orig}", span, relative_level=rel_lvl))
            elif name_nd is not None:
                alias = source_bytes[name_nd.start_byte : name_nd.end_byte].decode("utf-8", errors="replace").strip()
                if alias:
                    out.append(ImportSpec(alias, f"{mod_spec}:default", span, relative_level=rel_lvl))
        return out

    if ntype == "preproc_include":
        m_inc = _CPP_INCLUDE_RE.search(text)
        if m_inc is not None:
            hdr = m_inc.group(1).strip()
            out.append(ImportSpec(hdr, hdr, span, relative_level=1 if '"' in text else 0))
        return out

    if ntype in ("using_directive", "using_declaration"):
        m_al = _USING_ALIAS_RE.search(text)
        if m_al is not None:
            out.append(ImportSpec(m_al.group(1).strip(), m_al.group(2).strip(), span))
            return out
        m_ns = _USING_NS_RE.search(text)
        if m_ns is not None:
            ns = m_ns.group(1).strip()
            out.append(ImportSpec(f"*:{ns}", ns, span, flags=("wildcard",)))
        return out

    m_from = _JS_FROM_RE.search(text)
    if m_from is not None:
        mod_spec = m_from.group(1).strip()
        is_reexport = ntype == "export_statement" or text.startswith("export ")
        rel_lvl = 1 if mod_spec.startswith("./") else (2 if mod_spec.startswith("../") else 0)
        base_flags: tuple[str, ...] = ("reexport",) if is_reexport else ()
        if not is_reexport and ("{" in text or "*" in text):
            m_mix_def = _JS_DEFAULT_MIXED_RE.match(text)
            if m_mix_def is not None:
                out.append(
                    ImportSpec(m_mix_def.group(1), f"{mod_spec}:default", span, relative_level=rel_lvl, flags=base_flags)
                )
        if "{" in text and "}" in text:
            inner = text[text.find("{") + 1 : text.find("}")]
            for part in inner.split(","):
                m_sp = _JS_SPEC_RE.match(part.strip())
                if m_sp is not None:
                    orig = m_sp.group(1)
                    alias = m_sp.group(2) or orig
                    out.append(ImportSpec(alias, f"{mod_spec}:{orig}", span, relative_level=rel_lvl, flags=base_flags))
        elif "*" in text:
            m_star = re.search(r"\*\s+as\s+([A-Za-z0-9_$]+)", text)
            alias = m_star.group(1) if m_star is not None else f"*:{mod_spec}"
            out.append(ImportSpec(alias, f"{mod_spec}:*", span, relative_level=rel_lvl, flags=(*base_flags, "wildcard")))
        else:
            m_def = re.match(r"^(?:import|export)\s+(?:type\s+)?([A-Za-z0-9_$]+)\s+from", text)
            if m_def is not None:
                out.append(ImportSpec(m_def.group(1), f"{mod_spec}:default", span, relative_level=rel_lvl, flags=base_flags))
    return out


def extract_local_export_names(export_node: object, source_bytes: bytes) -> list[str]:
    """Extract exported symbol names from local export clauses such as `export { a, b as c }` without `from`."""
    ts = _get_ts()

    if not isinstance(export_node, ts.Node):
        return []
    text = source_bytes[export_node.start_byte : export_node.end_byte].decode("utf-8", errors="replace").strip()
    if _JS_FROM_RE.search(text) is not None:
        return []
    out: list[str] = []
    for ch in export_node.named_children:
        if ch.type == "export_clause":
            inner = source_bytes[ch.start_byte : ch.end_byte].decode("utf-8", errors="replace").strip().strip("{}")
            for part in inner.split(","):
                m_sp = _JS_SPEC_RE.search(part.strip())
                if m_sp is not None:
                    alias = m_sp.group(2) or m_sp.group(1)
                    if alias and alias not in out:
                        out.append(alias)
    return out


def extract_dunder_all_names(root_node: object, source_bytes: bytes) -> Optional[list[str]]:
    """Extract explicit module-level `__all__ = [...]` / `(...)` names if declared, else return None."""
    ts = _get_ts()

    if not isinstance(root_node, ts.Node):
        return None
    for ch in root_node.named_children:
        stmt = ch.named_children[0] if (ch.type == "expression_statement" and ch.named_children) else ch
        if stmt.type != "assignment":
            continue
        left = stmt.child_by_field_name("left")
        right = stmt.child_by_field_name("right")
        if left is None or right is None:
            continue
        left_txt = source_bytes[left.start_byte : left.end_byte].decode("utf-8", errors="replace").strip()
        if left_txt != "__all__":
            continue
        if right.type not in ("list", "tuple"):
            continue
        names: list[str] = []
        for elem in right.named_children:
            if elem.type == "string":
                raw = source_bytes[elem.start_byte : elem.end_byte].decode("utf-8", errors="replace").strip()
                for q in ('"""', "'''", '"', "'"):
                    if raw.startswith(q) and raw.endswith(q) and len(raw) >= 2 * len(q):
                        val = raw[len(q) : -len(q)].strip()
                        if val and val not in names:
                            names.append(val)
                        break
        return names
    return None
