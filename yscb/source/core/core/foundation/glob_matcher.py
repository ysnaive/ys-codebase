"""線性時間無回溯 POSIX Glob 分段編譯與動態規劃匹配器。

職責邊界：
- 負責：將 POSIX Glob 樣式（支援 `*`、`?`、`[...]`、`[!...]` 與跨目錄 `**`）編譯為無指數回溯風險之執行緒安全匹配閉包。
- 不負責：檔案系統目錄走訪或語意 URI 解析（歸屬 `core.filesystem`）。
"""

from __future__ import annotations

from typing import Callable, Optional, TypeAlias

from core.foundation.primitives import require_pure_bool, require_pure_str

_GlobCharClassSpec: TypeAlias = tuple[frozenset[str], tuple[tuple[int, int], ...], bool]
_GlobSegToken: TypeAlias = tuple[str, str | _GlobCharClassSpec]


def _parse_glob_char_class(seg_pat: str, start_idx: int) -> tuple[Optional[_GlobCharClassSpec], int]:
    """解析自 `start_idx`（`'['` 之後）起之 POSIX 字元集規格；無閉合 `']'` 時回傳 `(None, start_idx)`。"""
    length = len(seg_pat)
    cur = start_idx
    if cur < length and seg_pat[cur] == "!":
        cur += 1
        if cur < length and seg_pat[cur] == "]":
            cur += 1
    elif (
        cur + 1 < length
        and seg_pat[cur] == "^"
        and seg_pat[cur + 1] == "]"
        and "]" in seg_pat[cur + 2 :]
        and "[" not in seg_pat[cur + 2 : seg_pat.index("]", cur + 2)]
    ):
        cur += 2
    elif cur < length and seg_pat[cur] == "]":
        cur += 1
    while cur < length and seg_pat[cur] != "]":
        cur += 1
    if cur >= length:
        return (None, start_idx)
    body = seg_pat[start_idx:cur]
    negated = body.startswith("!")
    inner = body[1:] if negated else body
    lit_chars: set[str] = set()
    ord_ranges: list[tuple[int, int]] = []
    pos_in = 0
    in_len = len(inner)
    while pos_in < in_len:
        if pos_in + 2 < in_len and inner[pos_in + 1] == "-":
            c1 = inner[pos_in]
            c2 = inner[pos_in + 2]
            if ord(c1) > ord(c2):
                raise ValueError(
                    f"Invalid POSIX glob segment {seg_pat!r}: reversed character range '{c1}-{c2}'."
                )
            ord_ranges.append((ord(c1), ord(c2)))
            pos_in += 3
        else:
            lit_chars.add(inner[pos_in])
            pos_in += 1
    return ((frozenset(lit_chars), tuple(ord_ranges), negated), cur + 1)


def _compile_single_glob_segment_matcher(seg_pat: str) -> Callable[[str], bool]:
    """輸入前提：`seg_pat` 為不含 `'/'` 之單層 POSIX Glob 區段字串。核心轉換／檢查：將連續 `*` 折疊為單一萬用權杖、解析 `[!...]` 字元集並檢核 `ord(c1) <= ord(c2)`，產生雙指標單星號回退之線性時間匹配閉包（最壞時間 O(|P|*|S|) 且零回溯堆疊）。回傳保證與拋錯條件：回傳 `Callable[[str], bool]`；反向字元範圍如 `[z-a]` 時拋出 `ValueError`。"""
    idx = 0
    length = len(seg_pat)
    seg_tokens: list[_GlobSegToken] = []
    while idx < length:
        ch = seg_pat[idx]
        idx += 1
        if ch == "*":
            while idx < length and seg_pat[idx] == "*":
                idx += 1
            seg_tokens.append(("*", ""))
        elif ch == "?":
            seg_tokens.append(("?", ""))
        elif ch == "[":
            cls_spec, next_idx = _parse_glob_char_class(seg_pat, idx)
            if cls_spec is None:
                seg_tokens.append(("L", "["))
            else:
                idx = next_idx
                seg_tokens.append(("C", cls_spec))
        else:
            seg_tokens.append(("L", ch))

    frozen_toks = tuple(seg_tokens)
    t_len = len(frozen_toks)
    if t_len == 1 and frozen_toks[0][0] == "*":
        return lambda seg: "/" not in seg

    def _match_seg(cand_seg: str) -> bool:
        if "/" in cand_seg:
            return False
        p_i = 0
        s_i = 0
        s_len = len(cand_seg)
        star_i = -1
        match_s = 0
        while s_i < s_len:
            if p_i < t_len and frozen_toks[p_i][0] == "*":
                star_i = p_i
                match_s = s_i
                p_i += 1
            elif p_i < t_len:
                tk = frozen_toks[p_i]
                tk_kind = tk[0]
                c_ch = cand_seg[s_i]
                matched_one = False
                if tk_kind == "?":
                    matched_one = True
                elif tk_kind == "L":
                    matched_one = c_ch == tk[1]
                else:
                    cls_p = tk[1]
                    if isinstance(cls_p, tuple):
                        c_set, r_tup, is_neg = cls_p
                        cp_v = ord(c_ch)
                        in_c = (c_ch in c_set) or any(lo <= cp_v <= hi for lo, hi in r_tup)
                        matched_one = (not in_c) if is_neg else in_c
                if matched_one:
                    p_i += 1
                    s_i += 1
                elif star_i != -1:
                    p_i = star_i + 1
                    match_s += 1
                    s_i = match_s
                else:
                    return False
            elif star_i != -1:
                p_i = star_i + 1
                match_s += 1
                s_i = match_s
            else:
                return False
        while p_i < t_len and frozen_toks[p_i][0] == "*":
            p_i += 1
        return p_i == t_len

    return _match_seg


def compile_posix_glob_matcher(
    pattern: str,
    *,
    allow_dir_prefix: bool = False,
    preserve_leading_slash: bool = False,
    require_trailing_descendant: bool = False,
) -> Callable[[str], bool]:
    """輸入前提：`pattern` 為非空純 `str`，三項匹配策略旗標為純 `bool`。核心轉換：折疊連續 `**` 並將各單層區段預編譯為無回溯分段器，回傳基於一維狀態陣列動態規劃（DP）之閉包匹配器，徹底消除惡意多星號萬用字元引發之指數級 ReDoS 回溯風險。回傳保證與拋錯條件：回傳執行緒安全之 `Callable[[str], bool]`（對非 `str` 候選安全回傳 `False`）；非法 pattern 或旗標型別拋出 `ValueError`。"""
    require_pure_str(pattern, "pattern", non_empty=True)
    require_pure_bool(allow_dir_prefix, "allow_dir_prefix")
    require_pure_bool(preserve_leading_slash, "preserve_leading_slash")
    require_pure_bool(require_trailing_descendant, "require_trailing_descendant")

    leading_slashes = ""
    if preserve_leading_slash:
        slash_cnt = len(pattern) - len(pattern.lstrip("/"))
        leading_slashes = "/" * slash_cnt
    body_pat = pattern[len(leading_slashes) :] if leading_slashes else pattern
    raw_segs = [seg for seg in body_pat.split("/") if seg]
    collapsed: list[str] = []
    for seg in raw_segs:
        if seg == "**" and collapsed and collapsed[-1] == "**":
            continue
        collapsed.append(seg)

    def _extract_glob_sub(candidate: str) -> Optional[str]:
        if type(candidate) is not str:
            return None
        if preserve_leading_slash:
            if leading_slashes:
                if not candidate.startswith(leading_slashes):
                    return None
                rem = candidate[len(leading_slashes) :]
                return None if rem.startswith("/") else rem
            return None if candidate.startswith("/") else candidate
        return candidate

    if not collapsed:
        if allow_dir_prefix:
            return lambda cand: _extract_glob_sub(cand) is not None
        return lambda cand: (sub := _extract_glob_sub(cand)) is not None and not sub.strip("/")

    if collapsed == ["**"]:
        if require_trailing_descendant:
            return lambda cand: (sub := _extract_glob_sub(cand)) is not None and bool(sub.strip("/"))
        return lambda cand: _extract_glob_sub(cand) is not None

    compiled_tokens: list[Optional[Callable[[str], bool]]] = []
    for seg in collapsed:
        if seg == "**":
            compiled_tokens.append(None)
        else:
            compiled_tokens.append(_compile_single_glob_segment_matcher(seg))

    tokens = tuple(compiled_tokens)
    num_tokens = len(tokens)
    trailing_ds_strict = require_trailing_descendant and tokens[-1] is None

    def _advance_epsilon(states: list[bool], *, allow_final_ds: bool) -> None:
        for t_idx in range(num_tokens):
            if states[t_idx] and tokens[t_idx] is None:
                if t_idx == num_tokens - 1 and not allow_final_ds:
                    continue
                states[t_idx + 1] = True

    def _match(candidate: str) -> bool:
        sub = _extract_glob_sub(candidate)
        if sub is None:
            return False
        cand_segs = [s for s in sub.split("/") if s]
        states = [False] * (num_tokens + 1)
        states[0] = True
        _advance_epsilon(states, allow_final_ds=(not trailing_ds_strict))
        if not cand_segs:
            return states[num_tokens]
        for s_idx, c_seg in enumerate(cand_segs):
            nxt = [False] * (num_tokens + 1)
            consumed_final_ds = False
            for t_idx in range(num_tokens):
                if not states[t_idx]:
                    continue
                tok_fn = tokens[t_idx]
                if tok_fn is None:
                    nxt[t_idx] = True
                    if t_idx == num_tokens - 1:
                        consumed_final_ds = True
                elif tok_fn(c_seg):
                    nxt[t_idx + 1] = True
            _advance_epsilon(nxt, allow_final_ds=(not trailing_ds_strict))
            if consumed_final_ds:
                nxt[num_tokens] = True
            states = nxt
            if allow_dir_prefix and states[num_tokens] and s_idx < len(cand_segs) - 1:
                return True
        return states[num_tokens]

    return _match
