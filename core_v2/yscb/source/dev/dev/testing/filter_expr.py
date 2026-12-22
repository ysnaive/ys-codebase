"""pytest 風格 `-k` 布林篩選表達式詞法分析器與遞迴下降剖析器（純標準庫、零 `eval`/`ast.parse`）。

文法與優先序（由低至高）：
- `expr     := or_expr EOF`
- `or_expr  := and_expr ('or' and_expr)*`
- `and_expr := not_expr ('and' not_expr)*`
- `not_expr := 'not' not_expr | primary`
- `primary  := '(' or_expr ')' | TERM`

僅獨立單詞（忽略大小寫）為 `or` / `and` / `not` 時視為運算子；
包含運算子子字串之識別符（如 `order`、`android`、`annotate`、`test_not_found`）一律視為字面量 `TERM`。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import NoReturn, Optional, TypeAlias

_OP_KINDS: dict[str, str] = {"or": "OR", "and": "AND", "not": "NOT"}


@dataclass(frozen=True, slots=True)
class _Token:
    kind: str
    value: str
    pos: int


@dataclass(frozen=True, slots=True)
class _TermNode:
    needle: str

    def eval_lower(self, target_lower: str) -> bool:
        return self.needle in target_lower


@dataclass(frozen=True, slots=True)
class _NotNode:
    operand: _ExprNode

    def eval_lower(self, target_lower: str) -> bool:
        return not self.operand.eval_lower(target_lower)


@dataclass(frozen=True, slots=True)
class _AndNode:
    left: _ExprNode
    right: _ExprNode

    def eval_lower(self, target_lower: str) -> bool:
        return self.left.eval_lower(target_lower) and self.right.eval_lower(target_lower)


@dataclass(frozen=True, slots=True)
class _OrNode:
    left: _ExprNode
    right: _ExprNode

    def eval_lower(self, target_lower: str) -> bool:
        return self.left.eval_lower(target_lower) or self.right.eval_lower(target_lower)


_ExprNode: TypeAlias = _TermNode | _NotNode | _AndNode | _OrNode


@dataclass(frozen=True, slots=True)
class FilterExpr:
    """已編譯之不可變 `-k` 布林篩選表達式（執行期無狀態、執行緒安全）。"""

    source: str
    _root: _ExprNode

    def matches(self, node_id: str) -> bool:
        """以大小寫不敏感子字串比對 `node_id` 是否符合本篩選表達式。"""
        return self._root.eval_lower(node_id.lower())


def _tokenize(expr: str) -> list[_Token]:
    tokens: list[_Token] = []
    n = len(expr)
    i = 0
    while i < n:
        ch = expr[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "(":
            tokens.append(_Token("LPAREN", "(", i))
            i += 1
            continue
        if ch == ")":
            tokens.append(_Token("RPAREN", ")", i))
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            start = i
            i += 1
            chars: list[str] = []
            closed = False
            while i < n:
                cur = expr[i]
                if cur == "\\" and i + 1 < n and expr[i + 1] in (quote, "\\"):
                    chars.append(expr[i + 1])
                    i += 2
                    continue
                if cur == quote:
                    i += 1
                    closed = True
                    break
                chars.append(cur)
                i += 1
            if not closed:
                raise ValueError(f"Unterminated quote starting at position {start}")
            lit = "".join(chars)
            if not lit:
                raise ValueError(f"Empty quoted term at position {start}")
            tokens.append(_Token("TERM", lit, start))
            continue
        start = i
        while i < n and (not expr[i].isspace()) and expr[i] not in ("(", ")", "'", '"'):
            i += 1
        word = expr[start:i]
        kind = _OP_KINDS.get(word.lower(), "TERM")
        tokens.append(_Token(kind, word, start))
    return tokens


class _Parser:
    def __init__(self, tokens: list[_Token]) -> None:
        self._tokens = tokens
        self._idx = 0

    def _peek(self) -> Optional[_Token]:
        return self._tokens[self._idx] if self._idx < len(self._tokens) else None

    def _advance(self) -> _Token:
        tok = self._tokens[self._idx]
        self._idx += 1
        return tok

    def _raise_unexpected_trailing(self, tok: _Token) -> NoReturn:
        if tok.kind == "RPAREN":
            raise ValueError(f"Unexpected ')' at position {tok.pos}: no matching '('")
        if tok.kind == "TERM":
            raise ValueError(
                f"Unexpected term {tok.value!r} at position {tok.pos}: use 'and' or 'or' between terms"
            )
        if tok.kind == "LPAREN":
            raise ValueError(f"Unexpected '(' at position {tok.pos}: use 'and' or 'or' before '('")
        if tok.kind == "NOT":
            raise ValueError(f"Unexpected 'not' at position {tok.pos}: use 'and' or 'or' before 'not'")
        raise ValueError(f"Unexpected token {tok.value!r} at position {tok.pos}")

    def parse(self) -> _ExprNode:
        node = self._parse_or()
        rem = self._peek()
        if rem is not None:
            self._raise_unexpected_trailing(rem)
        return node

    def _parse_or(self) -> _ExprNode:
        node = self._parse_and()
        while (tok := self._peek()) is not None and tok.kind == "OR":
            op = self._advance()
            node = _OrNode(node, self._parse_and(after_op=op))
        return node

    def _parse_and(self, *, after_op: Optional[_Token] = None) -> _ExprNode:
        node = self._parse_not(after_op=after_op)
        while (tok := self._peek()) is not None and tok.kind == "AND":
            op = self._advance()
            node = _AndNode(node, self._parse_not(after_op=op))
        return node

    def _parse_not(self, *, after_op: Optional[_Token] = None) -> _ExprNode:
        tok = self._peek()
        if tok is not None and tok.kind == "NOT":
            op = self._advance()
            return _NotNode(self._parse_not(after_op=op))
        return self._parse_primary(after_op=after_op)

    def _parse_primary(self, *, after_op: Optional[_Token] = None) -> _ExprNode:
        tok = self._peek()
        if tok is None:
            if after_op is not None:
                raise ValueError(f"Missing operand after {after_op.value!r} at position {after_op.pos}")
            raise ValueError("Unexpected end of filter expression")
        if tok.kind == "TERM":
            self._advance()
            return _TermNode(tok.value.lower())
        if tok.kind == "LPAREN":
            open_tok = self._advance()
            nxt = self._peek()
            if nxt is not None and nxt.kind == "RPAREN":
                raise ValueError(f"Empty parentheses '()' at position {open_tok.pos}")
            inner = self._parse_or()
            close_tok = self._peek()
            if close_tok is None:
                raise ValueError(f"Unmatched '(' at position {open_tok.pos}: missing closing ')'")
            if close_tok.kind != "RPAREN":
                self._raise_unexpected_trailing(close_tok)
            self._advance()
            return inner
        if tok.kind == "RPAREN":
            raise ValueError(f"Unexpected ')' at position {tok.pos}: expected a filter term, 'not', or '('")
        raise ValueError(
            f"Unexpected operator {tok.value!r} at position {tok.pos}: expected a filter term, 'not', or '('"
        )


def compile_filter_expr(expr: Optional[str]) -> Optional[FilterExpr]:
    """編譯 pytest 風格 `-k` 篩選表達式；`None` 或純空白回傳 `None`（代表全部匹配），語法錯誤拋 `ValueError`。"""
    if expr is None or not expr.strip():
        return None
    tokens = _tokenize(expr)
    if not tokens:
        return None
    return FilterExpr(source=expr, _root=_Parser(tokens).parse())


def match_filter_expr(node_id: str, expr: Optional[str]) -> bool:
    """一次性判斷 `node_id` 是否符合 `-k` 篩選表達式（`None`/空白回傳 `True`，語法錯誤拋 `ValueError`）。"""
    compiled = compile_filter_expr(expr)
    return True if compiled is None else compiled.matches(node_id)
