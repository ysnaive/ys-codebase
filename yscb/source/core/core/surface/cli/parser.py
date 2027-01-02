"""職責邊界：負責零匯入靜態命令樹建構、全域保留旗標上下文感知提取、群組預設任務解析、正交/互斥選項群組檢查與模糊拼寫建議。
信任等級：所有CLI字串Token視為不可信輸入，強制執行純量型別轉換、64位元整數範圍邊界、有限浮點數與未知旗標攔截。
並發與I/O：全模組為純記憶體確定性解析器，零檔案或網路I/O；同次呼叫內命令樹節點局部組裝後即唯讀查表。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import json
import math
import re
from typing import Final, Mapping, NoReturn, Optional, Sequence

from core.execution.runtime import TaskExposure
from core.foundation import (
    DEFAULT_CONDITIONAL_VALUE_REDACTION_RULES,
    CliRedactionFlagSpec,
    ErrorCode,
    INT64_MAX,
    INT64_MIN,
    JsonObject,
    JsonValue,
    ModuleId,
    MutableJsonObject,
    YscbError,
    clone_strict_json_object,
    require_pure_bool,
    require_pure_str,
    require_typed_tuple,
)
from core.surface.cli.index import (
    CliOptionSpec,
    IndexedTaskEntry,
    ModuleTasksIndex,
    classify_cli_bool_choices,
)

_TRUE_LITERALS: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})
_FALSE_LITERALS: Final[frozenset[str]] = frozenset({"0", "false", "no", "off"})
_NEG_NUMERIC_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"^-(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$"
)
_NUMERIC_POSITIONAL_TYPES: Final[frozenset[str]] = frozenset(
    {"int", "float", "list[int]", "list[float]"}
)


def _next_positional_accepts_negative_number(task_entry: IndexedTaskEntry, filled_count: int) -> bool:
    """入IndexedTaskEntry與已填位置參數數 -> 判定下一個待填位置槽是否接受int/float/json負數值字面量（無I/O） -> 回bool。"""
    if not task_entry.args:
        return False
    if filled_count < len(task_entry.args):
        target_arg = task_entry.args[filled_count]
    elif task_entry.args[-1].is_variadic:
        target_arg = task_entry.args[-1]
    else:
        return False
    return target_arg.type_name in _NUMERIC_POSITIONAL_TYPES


def _assert_valid_utf8_cli_token(tok: str, label: str = "CLI argument") -> None:
    """入單一CLI字串Token與標籤 -> 驗證字串不含孤立代理碼位且可嚴格編碼為UTF-8（無I/O） -> 合法回None，否則拋CODEC_VALIDATION_FAILED。"""
    try:
        tok.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            f"{label} contains invalid non-UTF-8 byte sequence.",
        ) from exc


def _coerce_cli_argv_tokens(argv: Sequence[str]) -> tuple[str, ...]:
    """入原始argv序列 -> 先驗證非字串容器且全數元素為純str，再逐一檢查合法UTF-8編碼（無I/O） -> 回字串元組，孤立代理拋CODEC_VALIDATION_FAILED。"""
    if isinstance(argv, (str, bytes, bytearray)):
        raise ValueError("argv must be a non-string Sequence[str]")
    items = tuple(argv)
    for elem in items:
        if type(elem) is not str:
            raise ValueError(f"argv elements must be pure str, got {type(elem).__name__}")
        _assert_valid_utf8_cli_token(elem)
    return require_typed_tuple(items, str, "argv")


def _clone_default_value(val: JsonValue) -> JsonValue:
    """入預設JsonValue -> 遞迴深拷貝list與dict容器避免跨次解析共享可變預設值（無I/O） -> 回獨立JsonValue副本。"""
    if isinstance(val, list):
        return [_clone_default_value(item) for item in val]
    if isinstance(val, Mapping):
        return dict(clone_strict_json_object(val, label="CLI default"))
    return val


class CliRouteKind(Enum):
    """CLI靜態路由解析結果種類枚舉：區分HELP說明輸出與INVOKE任務執行。"""

    HELP = "help"
    TASK = "task"


class _ContextualRemainingTuple(tuple[str, ...]):
    """攜帶原始Token序列與初次全域旗標快照之tuple子類別；供雙階段命令樹感知重解析無損還原上下文。"""
    raw_tokens: tuple[str, ...]
    orig_flags: Optional[GlobalCliFlags]
    missing_val_pair: Optional[tuple[str, str]]

    def __new__(
        cls,
        items: Sequence[str],
        raw_tokens: tuple[str, ...],
        orig_flags: Optional[GlobalCliFlags] = None,
        missing_val_pair: Optional[tuple[str, str]] = None,
    ) -> _ContextualRemainingTuple:
        """入剩餘字串序列、原始Token元組、原旗標與缺值旗標對 -> 驗型別建構不可變元組並附掛解析上下文屬性 -> 回實例。"""
        validated = require_typed_tuple(items, str, "remaining_args")
        inst = super().__new__(cls, validated)
        inst.raw_tokens = raw_tokens
        inst.orig_flags = orig_flags
        inst.missing_val_pair = missing_val_pair
        return inst


@dataclass(frozen=True, slots=True)
class GlobalCliFlags:
    """全域保留CLI旗標解析結果不可變容器（frozen/slots）；含help/json/cold/approve/profile與剩餘參數。"""

    help_requested: bool = False
    json_output: bool = False
    force_cold: bool = False
    approve_token: Optional[str] = None
    remaining_args: tuple[str, ...] = ()
    profile: bool = False
    profile_mem: bool = False

    def __post_init__(self) -> None:
        """入self -> 驗全數布林旗標、非空approve權杖與純字串remaining_args元組（保留上下文子類別） -> 回None或拋錯。"""
        require_pure_bool(self.help_requested, "help_requested")
        require_pure_bool(self.json_output, "json_output")
        require_pure_bool(self.force_cold, "force_cold")
        require_pure_bool(self.profile, "profile")
        require_pure_bool(self.profile_mem, "profile_mem")
        if self.approve_token is not None:
            require_pure_str(self.approve_token, "approve_token", non_empty=True)
        if isinstance(self.remaining_args, _ContextualRemainingTuple):
            bound_rem = _ContextualRemainingTuple(
                self.remaining_args,
                self.remaining_args.raw_tokens,
                self.remaining_args.orig_flags if self.remaining_args.orig_flags is not None else self,
                self.remaining_args.missing_val_pair,
            )
            object.__setattr__(self, "remaining_args", bound_rem)
        else:
            object.__setattr__(self, "remaining_args", require_typed_tuple(self.remaining_args, str, "remaining_args"))


@dataclass(slots=True)
class CliCommandNode:
    """靜態CLI命令樹節點；維護標準路徑、摘要、別名映射、所屬模組、群組預設任務、共享別名成員與歧義擁有者。"""

    canonical_path: tuple[str, ...]
    summary: str = ""
    aliases: tuple[str, ...] = ()
    owner_module: Optional[ModuleId] = None
    default_task: Optional[IndexedTaskEntry] = None
    children: dict[str, CliCommandNode] = field(default_factory=dict)
    alias_to_child: dict[str, str] = field(default_factory=dict)
    shared_modules: tuple[ModuleId, ...] = ()
    ambiguous_owners: tuple[ModuleId, ...] = ()


@dataclass(slots=True)
class _SharedCliCommandNode(CliCommandNode):
    """共用模組別名虛擬聚合子樹內部節點；額外標記是否因跨模組碰撞而禁止繼續向下匹配子命令。"""

    blocks_subcommand_descent: bool = False


@dataclass(slots=True)
class _VirtualNodeBuildState:
    """虛擬聚合節點建構期狀態；記錄葉任務、帶參數葉任務與群組擁有者集合以保證跨模組合併順序對稱。"""

    leaf_owners: set[ModuleId] = field(default_factory=set)
    arg_bearing_leaf_owners: set[ModuleId] = field(default_factory=set)
    group_owners: set[ModuleId] = field(default_factory=set)
    leaf_tasks: list[IndexedTaskEntry] = field(default_factory=list)
    custom_group_summary: str = ""


def _node_blocks_subcommand_descent(node: CliCommandNode) -> bool:
    """入CliCommandNode -> 判定節點是否因跨模組碰撞而禁止繼續向下匹配子命令（無I/O） -> 回bool。"""
    return isinstance(node, _SharedCliCommandNode) and node.blocks_subcommand_descent


@dataclass(frozen=True, slots=True)
class CliRouteResolution:
    """CLI路由最終解析結果不可變容器（frozen/slots）；封裝路由種類、命中節點、目標任務與正規化輸入字典。"""

    kind: CliRouteKind
    node: CliCommandNode
    task_entry: Optional[IndexedTaskEntry] = None
    normalized_input: JsonObject = field(default_factory=dict)


@dataclass(slots=True)
class _GlobalFlagParseState:
    """全域旗標掃描之可變狀態容器（避免回傳寬元組）。"""

    help_requested: bool = False
    json_output: bool = False
    force_cold: bool = False
    approve_token: Optional[str] = None
    profile: bool = False
    profile_mem: bool = False


def _consume_global_flag_token(
    tokens: tuple[str, ...],
    idx: int,
    state: _GlobalFlagParseState,
) -> Optional[int]:
    """入 tokens/idx/state -> 若當前位置為全域旗標則更新 state 並回傳下一個索引 -> 回 int|None。"""
    tok = tokens[idx]
    if tok in ("-h", "--help"):
        state.help_requested = True
        return idx + 1
    if tok == "--json":
        state.json_output = True
        return idx + 1
    if tok == "--cold":
        state.force_cold = True
        return idx + 1
    if tok == "--profile":
        state.profile = True
        return idx + 1
    if tok == "--profile-mem":
        state.profile_mem = True
        return idx + 1
    if tok.startswith("--approve="):
        val = tok[len("--approve=") :].strip()
        if not val:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, "Flag '--approve=' requires a non-empty token.")
        state.approve_token = val
        return idx + 1
    if tok == "--approve":
        if idx + 1 >= len(tokens) or not tokens[idx + 1].strip() or tokens[idx + 1].strip().startswith("-"):
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, "Flag '--approve' requires a non-empty token argument.")
        state.approve_token = tokens[idx + 1].strip()
        return idx + 2
    return None


def extract_global_flags(
    argv: Sequence[str],
    indices: Sequence[ModuleTasksIndex] = (),
) -> GlobalCliFlags:
    """入原始argv與選配索引序列 -> 預提取全域保留旗標並保留原始序列上下文供後續命令樹精確校正 -> 回GlobalCliFlags或拋錯。"""
    tokens = _coerce_cli_argv_tokens(argv)
    if indices:
        return extract_contextual_global_flags(tokens, indices)
    st = _GlobalFlagParseState()
    rem: list[str] = []
    idx = 0
    after_double_dash = False

    # Why: 僅於遇到首個旗標或雙橫線前沿命令樹下鑽，確保任務層級位置參數與負數值不會被誤當子命令匹配。
    while idx < len(tokens):
        tok = tokens[idx]
        if after_double_dash:
            rem.append(tok)
            idx += 1
            continue
        if tok == "--":
            rem.append(tok)
            after_double_dash = True
            idx += 1
            continue
        next_idx = _consume_global_flag_token(tokens, idx, st)
        if next_idx is not None:
            idx = next_idx
            continue
        rem.append(tok)
        idx += 1

    return GlobalCliFlags(
        help_requested=st.help_requested,
        json_output=st.json_output,
        force_cold=st.force_cold,
        approve_token=st.approve_token,
        remaining_args=_ContextualRemainingTuple(rem, tokens),
        profile=st.profile,
        profile_mem=st.profile_mem,
    )


def _prune_inactive_node_aliases(node: CliCommandNode) -> None:
    """入CliCommandNode -> 遞迴剔除已被同名正式子命令或高優先模組覆蓋之失效別名並保留根層有效共享別名（無I/O） -> 回None。"""
    is_root = not node.canonical_path
    for seg_name, child in node.children.items():
        kept: list[str] = []
        for al in dict.fromkeys(child.aliases):
            is_direct = al not in node.children and node.alias_to_child.get(al) == seg_name
            is_shared_root = (
                is_root
                and child.owner_module is not None
                and al in node.children
                and node.children[al].owner_module is None
                and child.owner_module in node.children[al].shared_modules
            )
            if is_direct or is_shared_root:
                kept.append(al)
        child.aliases = tuple(kept)
        _prune_inactive_node_aliases(child)


def _finalize_virtual_shared_nodes(
    virtual_root: _SharedCliCommandNode,
    shared_mod_ids: tuple[ModuleId, ...],
    nodes_by_id: Mapping[int, _SharedCliCommandNode],
    states: Mapping[int, _VirtualNodeBuildState],
) -> None:
    """入虛擬根、成員清單、節點索引與建構狀態 -> 依順序無關公式結算共享歸屬、歧義擁有者、阻塞下鑽與群組摘要（無I/O） -> 回None。"""
    for nid, node in nodes_by_id.items():
        st = states[nid]
        is_virtual_root = node is virtual_root
        all_owners = (
            shared_mod_ids
            if is_virtual_root
            else tuple(sorted(st.leaf_owners | st.group_owners, key=lambda m: m.value))
        )
        if is_virtual_root or len(all_owners) >= 2:
            node.owner_module = None
            node.shared_modules = all_owners
        elif len(all_owners) == 1:
            node.owner_module = all_owners[0]
            node.shared_modules = ()
        has_leaf_collision = len(st.leaf_owners) >= 2
        has_arg_group_collision = (
            bool(st.arg_bearing_leaf_owners)
            and bool(st.group_owners)
            and not (len(st.arg_bearing_leaf_owners) == 1 and st.arg_bearing_leaf_owners == st.group_owners)
        )
        if has_arg_group_collision:
            node.default_task = None
            node.ambiguous_owners = tuple(sorted(st.leaf_owners | st.group_owners, key=lambda m: m.value))
            node.blocks_subcommand_descent = True
        elif has_leaf_collision:
            node.default_task = None
            node.ambiguous_owners = tuple(sorted(st.leaf_owners, key=lambda m: m.value))
            node.blocks_subcommand_descent = False
        elif st.leaf_tasks:
            node.default_task = st.leaf_tasks[-1]
            node.ambiguous_owners = ()
            node.blocks_subcommand_descent = False
            if not is_virtual_root and node.default_task.summary:
                node.summary = node.default_task.summary
        else:
            node.default_task = None
            node.ambiguous_owners = ()
            node.blocks_subcommand_descent = False
        if not is_virtual_root and node.default_task is None:
            seg_name = node.canonical_path[-1]
            default_group_sum = f"Command group '{seg_name}'"
            if node.ambiguous_owners:
                if node.children:
                    node.summary = st.custom_group_summary or (
                        f"Shared subcommand group '{seg_name}' across modules: {', '.join(m.value for m in all_owners)}"
                    )
                else:
                    ambig_csv = ", ".join(m.value for m in node.ambiguous_owners)
                    node.summary = f"Ambiguous command '{seg_name}' ({ambig_csv})"
            elif st.custom_group_summary:
                node.summary = st.custom_group_summary
            elif len(all_owners) >= 2 and (not node.summary or node.summary == default_group_sum):
                node.summary = (
                    f"Shared subcommand group '{seg_name}' across modules: {', '.join(m.value for m in all_owners)}"
                )


def _mount_virtual_subcommand_aliases(
    nodes_by_id: Mapping[int, _SharedCliCommandNode],
    sub_alias_claims: Mapping[tuple[int, str], Sequence[tuple[ModuleId, str]]],
) -> None:
    """入虛擬節點索引與子別名主張表 -> 以正式子命令優先原則掛載單模組子別名或為跨模組碰撞建立哨兵節點（無I/O） -> 回None。"""
    for (parent_id, alias_tok), claims in sub_alias_claims.items():
        parent = nodes_by_id[parent_id]
        if alias_tok in parent.children:
            continue
        distinct_mods = tuple(sorted({m for m, _ in claims}, key=lambda m: m.value))
        if len(distinct_mods) == 1:
            if alias_tok not in parent.alias_to_child:
                parent.alias_to_child[alias_tok] = claims[0][1]
        else:
            owners_csv = ", ".join(m.value for m in distinct_mods)
            parent.children[alias_tok] = _SharedCliCommandNode(
                canonical_path=(*parent.canonical_path, alias_tok),
                summary=f"Ambiguous subcommand alias '{alias_tok}' ({owners_csv})",
                owner_module=None,
                default_task=None,
                shared_modules=distinct_mods,
                ambiguous_owners=distinct_mods,
                blocks_subcommand_descent=True,
            )
            parent.alias_to_child.pop(alias_tok, None)


def _mount_shared_alias_subtree(
    alias_name: str,
    holders: Sequence[tuple[ModuleTasksIndex, list[IndexedTaskEntry]]],
) -> _SharedCliCommandNode:
    """入共用頂層別名與持有模組清單 -> 以對稱Prefix-Trie與兩階段子別名掛載建構虛擬聚合子樹（無I/O） -> 回虛擬根節點。"""
    shared_mod_ids = tuple(mod_idx.module_id for mod_idx, _ in holders)
    virtual_root = _SharedCliCommandNode(
        canonical_path=(alias_name,),
        summary=f"Shared alias '{alias_name}' across modules: {', '.join(m.value for m in shared_mod_ids)}",
        owner_module=None,
        shared_modules=shared_mod_ids,
    )
    states: dict[int, _VirtualNodeBuildState] = {id(virtual_root): _VirtualNodeBuildState()}
    nodes_by_id: dict[int, _SharedCliCommandNode] = {id(virtual_root): virtual_root}
    sub_alias_claims: dict[tuple[int, str], list[tuple[ModuleId, str]]] = {}

    for mod_idx, cli_tasks in holders:
        mod_id = mod_idx.module_id
        for task_entry in cli_tasks:
            if not task_entry.command_path:
                root_st = states[id(virtual_root)]
                root_st.leaf_owners.add(mod_id)
                root_st.leaf_tasks.append(task_entry)
                if task_entry.args:
                    root_st.arg_bearing_leaf_owners.add(mod_id)
                continue
            states[id(virtual_root)].group_owners.add(mod_id)
            cur = virtual_root
            full_prefix = [alias_name]
            for seg_idx, seg in enumerate(task_entry.command_path):
                full_prefix.append(seg)
                is_leaf = seg_idx == len(task_entry.command_path) - 1
                rel_group_path = " ".join(task_entry.command_path[: seg_idx + 1])
                group_sum = mod_idx.group_summaries.get(rel_group_path, "")
                default_group_sum = f"Command group '{seg}'"
                existing_child = cur.children.get(seg)
                if existing_child is None:
                    child = _SharedCliCommandNode(
                        canonical_path=tuple(full_prefix),
                        summary=(task_entry.summary if is_leaf else (group_sum or default_group_sum)),
                        aliases=(),
                        owner_module=mod_id,
                    )
                    cur.children[seg] = child
                    states[id(child)] = _VirtualNodeBuildState()
                    nodes_by_id[id(child)] = child
                else:
                    child = nodes_by_id[id(existing_child)]
                child_st = states[id(child)]
                if group_sum and group_sum != default_group_sum and not child_st.custom_group_summary:
                    child_st.custom_group_summary = group_sum
                if is_leaf:
                    child_st.leaf_owners.add(mod_id)
                    child_st.leaf_tasks.append(task_entry)
                    if task_entry.args:
                        child_st.arg_bearing_leaf_owners.add(mod_id)
                    if task_entry.aliases:
                        child.aliases = tuple(dict.fromkeys((*child.aliases, *task_entry.aliases)))
                        for al in dict.fromkeys(task_entry.aliases):
                            claims = sub_alias_claims.setdefault((id(cur), al), [])
                            if (mod_id, seg) not in claims:
                                claims.append((mod_id, seg))
                else:
                    child_st.group_owners.add(mod_id)
                cur = child

    _finalize_virtual_shared_nodes(virtual_root, shared_mod_ids, nodes_by_id, states)
    _mount_virtual_subcommand_aliases(nodes_by_id, sub_alias_claims)
    return virtual_root


def build_cli_command_tree(indices: Sequence[ModuleTasksIndex]) -> CliCommandNode:
    """入ModuleTasksIndex序列 -> 以core優先與模組字典序建構完整命令樹、掛載別名與群組預設任務並清理失效別名 -> 回根CliCommandNode。"""
    root = CliCommandNode(canonical_path=(), summary="YS-Codebase 2.0 Microkernel CLI")
    ordered_indices = sorted(indices, key=lambda idx_item: (0 if idx_item.module_id.value == "core" else 1, idx_item.module_id.value))
    reserved_root_tokens: set[str] = {"init", "self-update"}
    external_alias_holders: dict[str, list[tuple[ModuleTasksIndex, list[IndexedTaskEntry]]]] = {}
    seen_alias_holder_mods: dict[str, set[ModuleId]] = {}

    for mod_idx in ordered_indices:
        is_core = mod_idx.module_id.value == "core"
        cli_tasks = [
            t for t in mod_idx.tasks
            if t.exposure == TaskExposure.CLI_AND_SDK and (bool(t.command_path) or not is_core)
        ]
        if not is_core and not cli_tasks:
            continue
        if is_core:
            mount_root = root
        else:
            mod_name = mod_idx.module_id.value
            if mod_name in reserved_root_tokens:
                continue
            mod_node = root.children.get(mod_name)
            if mod_node is not None and mod_node.owner_module != mod_idx.module_id:
                continue
            dedup_mod_aliases = tuple(dict.fromkeys(mod_idx.module_aliases))
            if mod_node is None:
                mod_node = CliCommandNode(
                    canonical_path=(mod_name,),
                    summary=mod_idx.description or f"Module '{mod_name}' commands",
                    aliases=dedup_mod_aliases,
                    owner_module=mod_idx.module_id,
                )
                root.children[mod_name] = mod_node
                root.alias_to_child.pop(mod_name, None)
            elif dedup_mod_aliases:
                mod_node.aliases = tuple(dict.fromkeys((*mod_node.aliases, *dedup_mod_aliases)))
            for mod_alias in dedup_mod_aliases:
                seen_mods = seen_alias_holder_mods.setdefault(mod_alias, set())
                if mod_idx.module_id not in seen_mods:
                    seen_mods.add(mod_idx.module_id)
                    external_alias_holders.setdefault(mod_alias, []).append((mod_idx, list(cli_tasks)))
                else:
                    for existing_idx, existing_tasks in external_alias_holders[mod_alias]:
                        if existing_idx.module_id == mod_idx.module_id:
                            existing_tasks.extend(cli_tasks)
                            break
            mount_root = mod_node

        for task_entry in cli_tasks:
            if not task_entry.command_path:
                if not is_core:
                    mount_root.default_task = task_entry
                    if not mod_idx.description and task_entry.summary:
                        mount_root.summary = task_entry.summary
                continue
            probe = mount_root
            aborted_path = False
            for seg in task_entry.command_path:
                if probe is root and not is_core and seg in reserved_root_tokens:
                    aborted_path = True
                    break
                existing_child = probe.children.get(seg)
                if existing_child is None:
                    break
                if existing_child.owner_module is not None and existing_child.owner_module != mod_idx.module_id and not is_core:
                    aborted_path = True
                    break
                probe = existing_child
            if aborted_path:
                continue
            cur = mount_root
            full_prefix = list(cur.canonical_path)
            for seg_idx, seg in enumerate(task_entry.command_path):
                full_prefix.append(seg)
                is_leaf = seg_idx == len(task_entry.command_path) - 1
                rel_group_path = " ".join(task_entry.command_path[: seg_idx + 1])
                group_sum = mod_idx.group_summaries.get(rel_group_path)
                default_group_sum = f"Command group '{seg}'"
                child = cur.children.get(seg)
                if child is None:
                    child = CliCommandNode(
                        canonical_path=tuple(full_prefix),
                        summary=(task_entry.summary if is_leaf else (group_sum or default_group_sum)),
                        aliases=task_entry.aliases if is_leaf else (),
                        owner_module=mod_idx.module_id,
                    )
                    cur.children[seg] = child
                    cur.alias_to_child.pop(seg, None)
                elif is_leaf:
                    child.summary = task_entry.summary or child.summary
                    child.aliases = task_entry.aliases
                elif group_sum and child.summary == default_group_sum:
                    child.summary = group_sum
                if is_leaf:
                    child.default_task = task_entry
                    for al in task_entry.aliases:
                        if cur is root and not is_core and al in reserved_root_tokens:
                            continue
                        if al not in cur.children and al not in cur.alias_to_child:
                            cur.alias_to_child[al] = seg
                cur = child
        if is_core:
            reserved_root_tokens.update(root.children.keys())
            reserved_root_tokens.update(root.alias_to_child.keys())

    for mod_alias in sorted(external_alias_holders):
        if mod_alias in reserved_root_tokens or mod_alias in root.children:
            continue
        holders = external_alias_holders[mod_alias]
        if len(holders) == 1:
            if mod_alias not in root.alias_to_child:
                root.alias_to_child[mod_alias] = holders[0][0].module_id.value
        elif len(holders) >= 2:
            root.children[mod_alias] = _mount_shared_alias_subtree(mod_alias, holders)

    _prune_inactive_node_aliases(root)
    return root


def _raise_ambiguous_command_error(node: CliCommandNode) -> NoReturn:
    """入碰撞節點 -> 組裝含共用別名與全部衝突模組全名呼叫範例之結構化歧義錯誤 -> 必定拋YscbError。"""
    alias_tok = node.canonical_path[0] if node.canonical_path else ""
    subpath = node.canonical_path[1:]
    cmd_display = " ".join(("yscb", *node.canonical_path))
    owners_csv = ", ".join(m.value for m in node.ambiguous_owners)
    examples = [f"'{' '.join(('yscb', m.value, *subpath))}'" for m in node.ambiguous_owners]
    if len(examples) == 2:
        joined_examples = f"{examples[0]} or {examples[1]}"
    elif len(examples) > 2:
        joined_examples = f"{', '.join(examples[:-1])}, or {examples[-1]}"
    else:
        joined_examples = examples[0] if examples else f"'{cmd_display}'"
    raise YscbError(
        ErrorCode.CODEC_VALIDATION_FAILED,
        f"Ambiguous command '{cmd_display}': matched multiple modules sharing alias '{alias_tok}' ({owners_csv}).",
        remediation=f"Invoke with an explicit module name instead: {joined_examples}.",
    )


def _gestalt_match_count(a: str, b: str) -> int:
    """純記憶體計算 Ratcliff/Obershelp 最長公共子串總字元數（與 difflib.SequenceMatcher 等價）。"""
    if not a or not b:
        return 0
    best_len = 0
    best_i = 0
    best_j = 0
    la = len(a)
    lb = len(b)
    prev = [0] * (lb + 1)
    for i in range(la):
        ai = a[i]
        curr = [0] * (lb + 1)
        for j in range(lb):
            if ai == b[j]:
                v = prev[j] + 1
                curr[j + 1] = v
                if v > best_len:
                    best_len = v
                    best_i = i - v + 1
                    best_j = j - v + 1
        prev = curr
    if best_len == 0:
        return 0
    return (
        best_len
        + _gestalt_match_count(a[:best_i], b[:best_j])
        + _gestalt_match_count(a[best_i + best_len :], b[best_j + best_len :])
    )


def _best_close_match(word: str, candidates: Sequence[str], *, cutoff: float) -> Optional[str]:
    """入未知詞與已排序候選清單 -> 回傳最高 Gestalt 相似度且達門檻之單一建議（無 difflib 預載）。"""
    best_cand: Optional[str] = None
    best_ratio = cutoff
    lw = len(word)
    for cand in candidates:
        tot = lw + len(cand)
        if tot == 0:
            ratio = 1.0
        else:
            max_possible = 2.0 * min(lw, len(cand)) / tot
            if max_possible < best_ratio:
                continue
            ratio = (2.0 * _gestalt_match_count(word, cand)) / tot
        if ratio >= best_ratio and (best_cand is None or ratio > best_ratio):
            best_ratio = ratio
            best_cand = cand
    return best_cand


def _raise_unknown_command_error(unknown: str, node: CliCommandNode) -> NoReturn:
    """入未知命令Token與當前節點 -> 查找編輯距離最相近子命令或別名並拋出CODEC_VALIDATION_FAILED -> 必定拋YscbError。"""
    candidates = sorted(set(node.children.keys()) | set(node.alias_to_child.keys()))
    suggestion = _best_close_match(unknown, candidates, cutoff=0.55)
    ctx_path = " ".join(("yscb", *node.canonical_path))
    hint = f" Did you mean '{suggestion}'?" if suggestion is not None else ""
    remed = f"Run '{ctx_path} --help' to list available commands."
    if suggestion is not None:
        remed = f"Did you mean '{suggestion}'? {remed}"
    raise YscbError(
        ErrorCode.TASK_NOT_FOUND,
        f"Unknown command '{unknown}' under '{ctx_path}'.{hint}",
        remediation=remed,
    )


def _raise_unknown_option_error(
    opt_name: str,
    by_long: Mapping[str, CliOptionSpec],
    task_id: str,
) -> NoReturn:
    """入未知長選項名稱與任務選項表 -> 查找編輯距離最相近長選項並拋出CODEC_VALIDATION_FAILED -> 必定拋YscbError。"""
    candidates: list[str] = list(by_long.keys())
    for long_k, spec in by_long.items():
        if spec.type_name == "bool":
            candidates.append(f"no-{long_k}")
    suggestion = _best_close_match(opt_name, sorted(set(candidates)), cutoff=0.6)
    hint = f" Did you mean '--{suggestion}'?" if suggestion is not None else ""
    remed = (
        f"Did you mean '--{suggestion}'? Run with '--help' to list available options."
        if suggestion is not None
        else "Run with '--help' to list available options."
    )
    raise YscbError(
        ErrorCode.CODEC_VALIDATION_FAILED,
        f"Unknown option '--{opt_name}' for task '{task_id}'.{hint}",
        remediation=remed,
    )


def _validate_bool_choice(val: bool, choices: Optional[tuple[str, ...]], label: str) -> None:
    """入布林值、選配Literal候選元組與標籤 -> 核對目標布林值是否落於宣告允許之真假集合內 -> 合法回None，違規拋錯。"""
    if choices is None:
        return
    allowed: set[bool] = set()
    for ch in choices:
        c_low = ch.strip().lower()
        if c_low in _TRUE_LITERALS:
            allowed.add(True)
        elif c_low in _FALSE_LITERALS:
            allowed.add(False)
    if val not in allowed:
        joined = " | ".join(choices)
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            f"InvalidChoice for {label}: got {val!r}, expected one of [{joined}].",
        )


def _coerce_scalar_value(
    raw_val: str,
    type_name: str,
    choices: Optional[tuple[str, ...]],
    label: str,
) -> JsonValue:
    """入原始字串、目標型別名、候選元組與標籤 -> 嚴格轉換bool/int64/有限float/json/str並核對枚舉候選 -> 回JsonValue或拋錯。"""
    if type_name == "bool":
        low = raw_val.strip().lower()
        if low in _TRUE_LITERALS:
            bool_val = True
        elif low in _FALSE_LITERALS:
            bool_val = False
        else:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid boolean value {raw_val!r} for {label}.")
        _validate_bool_choice(bool_val, choices, label)
        return bool_val
    if type_name == "int":
        try:
            int_val = int(raw_val)
        except ValueError as exc:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid integer value {raw_val!r} for {label}.") from exc
        if int_val < INT64_MIN or int_val > INT64_MAX:
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Integer value {raw_val!r} out of 64-bit signed range for {label}.",
            )
        if choices is not None:
            try:
                allowed_ints = {int(c) for c in choices}
            except ValueError as exc:
                raise YscbError(
                    ErrorCode.CODEC_VALIDATION_FAILED,
                    f"Malformed integer choice list for {label}: {choices!r}.",
                ) from exc
            if int_val not in allowed_ints:
                joined = " | ".join(choices)
                raise YscbError(
                    ErrorCode.CODEC_VALIDATION_FAILED,
                    f"InvalidChoice for {label}: got {raw_val!r}, expected one of [{joined}].",
                )
        return int_val
    if type_name == "float":
        try:
            flt_val = float(raw_val)
        except ValueError as exc:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid float value {raw_val!r} for {label}.") from exc
        if not math.isfinite(flt_val):
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Non-finite float value {raw_val!r} forbidden for {label}.",
            )
        if choices is not None:
            try:
                allowed_flts = tuple(float(c) for c in choices)
            except ValueError as exc:
                raise YscbError(
                    ErrorCode.CODEC_VALIDATION_FAILED,
                    f"Malformed float choice list for {label}: {choices!r}.",
                ) from exc
            if not any(flt_val == fv for fv in allowed_flts):
                joined = " | ".join(choices)
                raise YscbError(
                    ErrorCode.CODEC_VALIDATION_FAILED,
                    f"InvalidChoice for {label}: got {raw_val!r}, expected one of [{joined}].",
                )
        return flt_val
    if choices is not None and raw_val not in choices:
        joined = " | ".join(choices)
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            f"InvalidChoice for {label}: got {raw_val!r}, expected one of [{joined}].",
        )
    if type_name == "dict":
        try:
            parsed = json.loads(raw_val)
        except ValueError as exc:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid JSON object for {label}: {raw_val!r}") from exc
        if not isinstance(parsed, dict):
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"{label} expects a JSON object, got {type(parsed).__name__}")
        return dict(clone_strict_json_object(parsed, label=label))
    return raw_val


_GLOBAL_RESERVED_FLAGS: Final[frozenset[str]] = frozenset(
    {"-h", "--help", "--json", "--cold", "--approve", "--host-dir", "--profile", "--profile-mem"}
)
_LONG_RESERVED_NON_VALUE_FLAGS: Final[frozenset[str]] = frozenset(
    {"--help", "--cold", "--approve", "--host-dir", "--profile", "--profile-mem"}
)
_CLI_REDACT_SENSITIVE_FLAGS: Final[frozenset[str]] = frozenset({"--approve"})
_CLI_REDACT_NON_VALUE_FLAGS: Final[frozenset[str]] = frozenset(
    {
        "--local",
        "--json",
        "--help",
        "-h",
        "--cold",
        "--profile",
        "--profile-mem",
        "--offline",
        "--no-daemon",
        "--force-daemon",
    }
)
_CLI_REDACT_TWO_TOKEN_VALUE_FLAGS: Final[frozenset[str]] = frozenset(
    {"--host-dir", "--workspace", "--locale", "--cwd"}
)
_CLI_REDACT_KNOWN_EQ_FLAGS: Final[frozenset[str]] = frozenset(
    {"--local", "--approve", "--host-dir", "--workspace", "--locale", "--cwd"}
)


def cli_redaction_flag_spec() -> CliRedactionFlagSpec:
    """回傳供 `foundation.redact_cli_args` 注入之 CLI 旗標與命令槽位脫敏規格（零模組級物件狀態）。"""
    return CliRedactionFlagSpec(
        sensitive_flags=_CLI_REDACT_SENSITIVE_FLAGS,
        non_value_flags=_CLI_REDACT_NON_VALUE_FLAGS,
        two_token_value_flags=_CLI_REDACT_TWO_TOKEN_VALUE_FLAGS,
        known_eq_flags=_CLI_REDACT_KNOWN_EQ_FLAGS,
        conditional_value_rules=DEFAULT_CONDITIONAL_VALUE_REDACTION_RULES,
    )


def _is_trailing_global_flag_tail(tokens: Sequence[str], start_idx: int) -> bool:
    """入Token序列與起始索引 -> 判定剩餘尾端是否全數由合法全域保留旗標組成以免誤當選項值吞入 -> 回bool。"""
    if start_idx >= len(tokens) or "--" in tokens[start_idx:]:
        return False
    dd_end = len(tokens)
    if tokens[start_idx] == "--json" and "--json" in tokens[start_idx + 1 : dd_end]:
        return False
    pos = start_idx
    while pos < dd_end:
        tok = tokens[pos]
        if tok in ("--json", "--cold", "--profile", "--profile-mem", "-h", "--help") or tok.startswith(
            ("--approve=", "--host-dir=")
        ):
            pos += 1
            continue
        if tok in ("--approve", "--host-dir") and pos + 1 < dd_end:
            pos += 2
            continue
        return False
    return True


def _is_non_value_flag_token(
    next_tok: str,
    task_entry: Optional[IndexedTaskEntry],
    opt_spec: Optional[CliOptionSpec] = None,
    *,
    trailing_global_tail: bool = False,
) -> bool:
    """入下一Token、目標任務、當前選項與尾端全域旗標提示 -> 判定該Token是否屬獨立旗標而非前一選項之參數值 -> 回bool。"""
    if next_tok == "--":
        return True
    explicit_choice_match = (
        opt_spec is not None
        and opt_spec.choices is not None
        and next_tok in opt_spec.choices
    )
    if not explicit_choice_match:
        if (
            next_tok in _LONG_RESERVED_NON_VALUE_FLAGS
            or (next_tok in ("-h", "--json") and trailing_global_tail)
            or next_tok.startswith("--approve=")
        ):
            return True
        if task_entry is not None:
            if next_tok.startswith("--") and len(next_tok) > 2:
                body_pre = next_tok[2:]
                cand_pre = body_pre.split("=", 1)[0]
                has_eq_pre = "=" in body_pre
                for decl_opt in task_entry.options:
                    if decl_opt.long_name == cand_pre:
                        return True
                    if not has_eq_pre and decl_opt.type_name == "bool" and cand_pre == f"no-{decl_opt.long_name}":
                        return True
            elif next_tok.startswith("-") and not next_tok.startswith("--") and len(next_tok) > 1:
                cand_s = next_tok[1:].split("=", 1)[0]
                if any(decl_opt.short == cand_s for decl_opt in task_entry.options if decl_opt.short is not None):
                    return True
    allows_arbitrary_str = (
        opt_spec is not None
        and opt_spec.type_name in ("str", "list[str]")
        and (opt_spec.choices is None or next_tok in opt_spec.choices)
    )
    if allows_arbitrary_str:
        return False
    if next_tok in _GLOBAL_RESERVED_FLAGS or next_tok.startswith(("--approve=", "--host-dir=")):
        return True
    if _NEG_NUMERIC_TOKEN_RE.fullmatch(next_tok) is not None:
        if opt_spec is not None and opt_spec.type_name in _NUMERIC_POSITIONAL_TYPES:
            return False
        if task_entry is None or all(o.short != next_tok[1:] for o in task_entry.options if o.short is not None):
            return False
        return True
    if task_entry is not None:
        if next_tok in ("-y", "--yes"):
            return True
        if next_tok.startswith("--") and len(next_tok) > 2:
            body_l = next_tok[2:]
            cand_l = body_l.split("=", 1)[0]
            has_eq = "=" in body_l
            for decl_opt in task_entry.options:
                if decl_opt.long_name == cand_l:
                    return True
                if not has_eq and decl_opt.type_name == "bool" and cand_l == f"no-{decl_opt.long_name}":
                    return True
        elif next_tok.startswith("-") and not next_tok.startswith("--") and len(next_tok) > 1:
            cand_s = next_tok[1:].split("=", 1)[0]
            if any(decl_opt.short == cand_s for decl_opt in task_entry.options if decl_opt.short is not None):
                return True
    return False


def _bind_parsed_option(
    opt_spec: CliOptionSpec,
    *,
    task_entry: IndexedTaskEntry,
    tokens: Sequence[str],
    idx: int,
    has_inline: bool,
    inline_val: str,
    negated_bool: bool,
    group_label: str,
    error_label: str,
    parsed_fields: MutableJsonObject,
    multi_accum: dict[str, list[JsonValue]],
    group_hits: dict[str, dict[str, str]],
) -> int:
    """入選項規格、Token序列、當前索引與累加器 -> 解析單值或多值選項、檢查重複與群組互斥並寫入結果表 -> 回推進後索引int。"""
    if opt_spec.group is not None:
        hits = group_hits.setdefault(opt_spec.group, {})
        hits.setdefault(opt_spec.field, group_label)

    if opt_spec.type_name == "bool":
        if negated_bool:
            bool_v = False
        elif has_inline:
            bool_v = bool(_coerce_scalar_value(inline_val, "bool", None, error_label))
        else:
            bool_v = True
        _validate_bool_choice(bool_v, opt_spec.choices, error_label)
        parsed_fields[opt_spec.field] = bool_v
        return idx + 1

    if has_inline:
        raw_v = inline_val
        next_idx = idx + 1
    else:
        if idx + 1 >= len(tokens) or _is_non_value_flag_token(tokens[idx + 1], task_entry, opt_spec):
            hint_suffix = (
                f" (use '{error_label}=--approve' to pass literal '--approve')"
                if idx + 1 < len(tokens) and tokens[idx + 1] == "--approve" and error_label.startswith("--")
                else ""
            )
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Option '{error_label}' requires a value.{hint_suffix}",
            )
        raw_v = tokens[idx + 1]
        next_idx = idx + 2

    if opt_spec.is_multi:
        elem_tp = opt_spec.type_name[5:-1]
        coerced = _coerce_scalar_value(raw_v, elem_tp, opt_spec.choices, error_label)
        multi_accum.setdefault(opt_spec.field, []).append(coerced)
    else:
        parsed_fields[opt_spec.field] = _coerce_scalar_value(
            raw_v, opt_spec.type_name, opt_spec.choices, error_label
        )
    return next_idx


def _parse_task_tokens(task_entry: IndexedTaskEntry, tokens: Sequence[str]) -> JsonObject:
    """入IndexedTaskEntry與尾端Token序列 -> 解析長短選項、正交互斥群組、雙橫線分隔與位置參數並補齊預設值 -> 回正規化JsonObject。"""
    by_long: dict[str, CliOptionSpec] = {opt.long_name: opt for opt in task_entry.options}
    by_short: dict[str, CliOptionSpec] = {
        opt.short: opt for opt in task_entry.options if opt.short is not None
    }
    parsed_fields: MutableJsonObject = {}
    multi_accum: dict[str, list[JsonValue]] = {}
    group_hits: dict[str, dict[str, str]] = {}
    positionals: list[str] = []

    idx = 0
    after_dd = False
    while idx < len(tokens):
        tok = tokens[idx]
        if after_dd:
            positionals.append(tok)
            idx += 1
            continue
        if tok == "--":
            after_dd = True
            idx += 1
            continue
        if tok in ("-y", "--yes"):
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Static '{tok}' bypass flag is forbidden on '{task_entry.task_id}'; use --approve=<token> when gated.",
            )
        if tok.startswith("--") and len(tok) > 2:
            body = tok[2:]
            if "=" in body:
                opt_name, inline_val = body.split("=", 1)
                has_inline = True
            else:
                opt_name, inline_val = body, ""
                has_inline = False

            negated_bool = False
            opt_spec = by_long.get(opt_name)
            if opt_spec is None and opt_name.startswith("no-") and not has_inline:
                cand_spec = by_long.get(opt_name[3:])
                if cand_spec is not None and cand_spec.type_name == "bool":
                    opt_spec = cand_spec
                    negated_bool = True

            if opt_spec is None:
                _raise_unknown_option_error(opt_name, by_long, task_entry.task_id.value)
            display_flag = f"--{opt_name}"
            idx = _bind_parsed_option(
                opt_spec,
                task_entry=task_entry,
                tokens=tokens,
                idx=idx,
                has_inline=has_inline,
                inline_val=inline_val,
                negated_bool=negated_bool,
                group_label=display_flag,
                error_label=display_flag,
                parsed_fields=parsed_fields,
                multi_accum=multi_accum,
                group_hits=group_hits,
            )
            continue

        if tok.startswith("-") and len(tok) > 1:
            body = tok[1:]
            if "=" in body:
                s_key, s_val = body.split("=", 1)
                has_s_val = True
            else:
                s_key, s_val = body, ""
                has_s_val = False
            opt_spec = by_short.get(s_key)
            if opt_spec is None:
                if (
                    not has_s_val
                    and _NEG_NUMERIC_TOKEN_RE.fullmatch(tok) is not None
                    and _next_positional_accepts_negative_number(task_entry, len(positionals))
                ):
                    positionals.append(tok)
                    idx += 1
                    continue
                raise YscbError(
                    ErrorCode.CODEC_VALIDATION_FAILED,
                    f"Unknown short option '-{s_key}' for task '{task_entry.task_id}'.",
                )
            s_has_t, s_has_f = classify_cli_bool_choices(opt_spec.choices)
            false_only_short = bool(
                not has_s_val
                and opt_spec.type_name == "bool"
                and s_has_f
                and not s_has_t
            )
            idx = _bind_parsed_option(
                opt_spec,
                task_entry=task_entry,
                tokens=tokens,
                idx=idx,
                has_inline=has_s_val,
                inline_val=s_val,
                negated_bool=false_only_short,
                group_label=(f"--no-{opt_spec.long_name}" if false_only_short else f"--{opt_spec.long_name}"),
                error_label=f"-{s_key}",
                parsed_fields=parsed_fields,
                multi_accum=multi_accum,
                group_hits=group_hits,
            )
            continue

        positionals.append(tok)
        idx += 1

    for grp_name, used_field_map in group_hits.items():
        if len(used_field_map) >= 2:
            joined_flags = ", ".join(used_field_map.values())
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Mutually exclusive options in group '{grp_name}' cannot be combined: {joined_flags}.",
            )

    for opt_spec in task_entry.options:
        if opt_spec.field in multi_accum:
            parsed_fields[opt_spec.field] = list(multi_accum[opt_spec.field])
        elif opt_spec.field not in parsed_fields:
            if opt_spec.required:
                m_has_t, m_has_f = classify_cli_bool_choices(opt_spec.choices)
                false_only = opt_spec.type_name == "bool" and m_has_f and not m_has_t
                req_flag = f"--no-{opt_spec.long_name}" if false_only else f"--{opt_spec.long_name}"
                raise YscbError(
                    ErrorCode.CODEC_VALIDATION_FAILED,
                    f"Missing required option '{req_flag}' for task '{task_entry.task_id}'.",
                )
            parsed_fields[opt_spec.field] = _clone_default_value(opt_spec.default)

    pos_idx = 0
    for arg_spec in task_entry.args:
        if arg_spec.is_variadic:
            rem_pos = positionals[pos_idx:]
            pos_idx = len(positionals)
            if arg_spec.required and not rem_pos:
                raise YscbError(
                    ErrorCode.CODEC_VALIDATION_FAILED,
                    f"Missing required positional argument '<{arg_spec.name}...>' for task '{task_entry.task_id}'.",
                )
            if rem_pos:
                elem_tp = arg_spec.type_name[5:-1]
                parsed_fields[arg_spec.field] = [
                    _coerce_scalar_value(item, elem_tp, arg_spec.choices, f"<{arg_spec.name}>")
                    for item in rem_pos
                ]
            else:
                parsed_fields[arg_spec.field] = _clone_default_value(arg_spec.default)
        else:
            if pos_idx < len(positionals):
                parsed_fields[arg_spec.field] = _coerce_scalar_value(
                    positionals[pos_idx], arg_spec.type_name, arg_spec.choices, f"<{arg_spec.name}>"
                )
                pos_idx += 1
            elif arg_spec.required:
                raise YscbError(
                    ErrorCode.CODEC_VALIDATION_FAILED,
                    f"Missing required positional argument '<{arg_spec.name}>' for task '{task_entry.task_id}'.",
                )
            else:
                parsed_fields[arg_spec.field] = _clone_default_value(arg_spec.default)

    if pos_idx < len(positionals):
        extra = positionals[pos_idx]
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            f"Unexpected positional argument '{extra}' for task '{task_entry.task_id}'.",
        )

    return parsed_fields


def _lookup_value_taking_option(tok: str, task_entry: Optional[IndexedTaskEntry]) -> Optional[CliOptionSpec]:
    """入旗標Token與選配任務項 -> 查詢該旗標於目標任務中是否為需消耗下一個Token作為值之選項（無I/O） -> 回CliOptionSpec或None。"""
    if (
        task_entry is None
        or not tok.startswith("-")
        or tok == "--"
        or "=" in tok
        or tok in _GLOBAL_RESERVED_FLAGS
        or tok == "--host-dir"
    ):
        return None
    if tok.startswith("--") and len(tok) > 2:
        opt_name = tok[2:]
        for opt in task_entry.options:
            if opt.long_name == opt_name:
                return opt if opt.type_name != "bool" else None
        return None
    if len(tok) > 1:
        s_key = tok[1:]
        for opt in task_entry.options:
            if opt.short == s_key:
                return opt if opt.type_name != "bool" else None
    return None


def extract_contextual_global_flags(
    argv: Sequence[str],
    indices: Sequence[ModuleTasksIndex],
    *,
    prebuilt_root: Optional[CliCommandNode] = None,
) -> GlobalCliFlags:
    """入argv、索引序列與選配預建命令樹 -> 結合命令樹與任務選項規格精確剝離全域旗標而不誤吞業務參數值 -> 回GlobalCliFlags。"""
    tokens = _coerce_cli_argv_tokens(argv)
    root = prebuilt_root if prebuilt_root is not None else build_cli_command_tree(indices)
    cur = root
    in_cmd_prefix = True
    after_double_dash = False
    st = _GlobalFlagParseState()
    rem: list[str] = []
    missing_val_pair: Optional[tuple[str, str]] = None
    idx = 0

    while idx < len(tokens):
        tok = tokens[idx]
        if after_double_dash:
            rem.append(tok)
            idx += 1
            continue
        if tok == "--":
            rem.append(tok)
            after_double_dash = True
            in_cmd_prefix = False
            idx += 1
            continue
        matched_val_opt = _lookup_value_taking_option(tok, cur.default_task) if not in_cmd_prefix else None
        if matched_val_opt is not None:
            rem.append(tok)
            if idx + 1 < len(tokens):
                nxt_t = tokens[idx + 1]
                if not _is_non_value_flag_token(
                    nxt_t,
                    cur.default_task,
                    matched_val_opt,
                    trailing_global_tail=_is_trailing_global_flag_tail(tokens, idx + 1),
                ):
                    rem.append(nxt_t)
                    idx += 2
                    continue
                if missing_val_pair is None and (
                    nxt_t in ("-h", "--help", "--json", "--cold", "--profile", "--profile-mem", "--approve")
                    or nxt_t.startswith("--approve=")
                ):
                    missing_val_pair = (tok, nxt_t)
            idx += 1
            continue
        next_idx = _consume_global_flag_token(tokens, idx, st)
        if next_idx is not None:
            idx = next_idx
            continue
        if in_cmd_prefix:
            if tok.startswith("-"):
                in_cmd_prefix = False
                continue
            canon_child = tok if tok in cur.children else cur.alias_to_child.get(tok, tok)
            if canon_child in cur.children:
                cur = cur.children[canon_child]
                rem.append(tok)
                idx += 1
                if _node_blocks_subcommand_descent(cur):
                    in_cmd_prefix = False
                continue
            in_cmd_prefix = False
            continue
        rem.append(tok)
        idx += 1

    return GlobalCliFlags(
        help_requested=st.help_requested,
        json_output=st.json_output,
        force_cold=st.force_cold,
        approve_token=st.approve_token,
        remaining_args=_ContextualRemainingTuple(rem, tokens, missing_val_pair=missing_val_pair),
        profile=st.profile,
        profile_mem=st.profile_mem,
    )


def resolve_cli_invocation(
    flags: GlobalCliFlags,
    indices: Sequence[ModuleTasksIndex],
) -> CliRouteResolution:
    """入GlobalCliFlags與ModuleTasksIndex序列 -> 建構命令樹並委派解析路由、群組預設任務或說明請求 -> 回CliRouteResolution。"""
    return resolve_cli_invocation_with_tree(flags, build_cli_command_tree(indices))


def resolve_cli_invocation_with_tree(
    flags: GlobalCliFlags,
    root: CliCommandNode,
) -> CliRouteResolution:
    """入GlobalCliFlags與預建根節點 -> 沿命令樹下鑽匹配子命令、處理--help與群組預設回退並驗證任務參數 -> 回CliRouteResolution或拋錯。"""
    rem_obj = flags.remaining_args
    # Why: 先做無樹全域旗標快篩再於已知命令樹下重解析，避免將子命令同名選項參數（如 --message --json）誤判為全域旗標。
    if isinstance(rem_obj, _ContextualRemainingTuple) and rem_obj.orig_flags is not None:
        orig_flags = rem_obj.orig_flags
        raw_argv = rem_obj.raw_tokens
        ctx_flags = extract_contextual_global_flags(raw_argv, (), prebuilt_root=root)
        if orig_flags is flags:
            eff_flags = ctx_flags
        else:
            eff_flags = GlobalCliFlags(
                help_requested=(
                    flags.help_requested if flags.help_requested != orig_flags.help_requested else ctx_flags.help_requested
                ),
                json_output=(
                    flags.json_output if flags.json_output != orig_flags.json_output else ctx_flags.json_output
                ),
                force_cold=(
                    flags.force_cold if flags.force_cold != orig_flags.force_cold else ctx_flags.force_cold
                ),
                approve_token=(
                    flags.approve_token if flags.approve_token != orig_flags.approve_token else ctx_flags.approve_token
                ),
                remaining_args=ctx_flags.remaining_args,
                profile=(flags.profile if flags.profile != orig_flags.profile else ctx_flags.profile),
                profile_mem=(
                    flags.profile_mem if flags.profile_mem != orig_flags.profile_mem else ctx_flags.profile_mem
                ),
            )
    else:
        eff_flags = flags
    if eff_flags.approve_token is not None:
        _assert_valid_utf8_cli_token(eff_flags.approve_token, "Flag '--approve'")
    raw_seq = eff_flags.remaining_args.raw_tokens if isinstance(eff_flags.remaining_args, _ContextualRemainingTuple) else eff_flags.remaining_args
    for raw_t in raw_seq:
        _assert_valid_utf8_cli_token(raw_t)
    tokens = eff_flags.remaining_args
    cur = root
    idx = 0

    while idx < len(tokens):
        if _node_blocks_subcommand_descent(cur):
            break
        tok = tokens[idx]
        if tok == "--" or tok.startswith("-"):
            break
        canon_child = tok if tok in cur.children else cur.alias_to_child.get(tok, tok)
        if canon_child in cur.children:
            cur = cur.children[canon_child]
            idx += 1
            continue
        break

    tail_tokens = tokens[idx:]
    if eff_flags.help_requested:
        if cur.ambiguous_owners and (
            not cur.children or (_node_blocks_subcommand_descent(cur) and bool(tail_tokens))
        ):
            _raise_ambiguous_command_error(cur)
        if (
            tail_tokens
            and not tail_tokens[0].startswith("-")
            and tail_tokens[0] != "--"
            and cur.children
            and (cur.default_task is None or not cur.default_task.args)
        ):
            _raise_unknown_command_error(tail_tokens[0], cur)
        return CliRouteResolution(kind=CliRouteKind.HELP, node=cur, task_entry=cur.default_task)

    if not tokens:
        return CliRouteResolution(kind=CliRouteKind.HELP, node=root)

    if cur.ambiguous_owners:
        _raise_ambiguous_command_error(cur)

    if cur.children:
        if cur.default_task is None:
            if not tail_tokens:
                return CliRouteResolution(kind=CliRouteKind.HELP, node=cur)
            first_tail = tail_tokens[0]
            if not first_tail.startswith("-"):
                _raise_unknown_command_error(first_tail, cur)
            grp_name = " ".join(("yscb", *cur.canonical_path))
            help_cmd = f"yscb {' '.join(cur.canonical_path)} --help".replace("  ", " ")
            if first_tail == "--host-dir" or first_tail.startswith("--host-dir="):
                raise YscbError(
                    ErrorCode.CODEC_VALIDATION_FAILED,
                    f"Option '--host-dir' is handled by launcher 'yscb.py' and cannot be passed as an argument token to '{grp_name}'.",
                    remediation="Pass host_dir=HostPath(...) directly when calling core.surface.cli.main().",
                )
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Unknown option '{first_tail}' for command group '{grp_name}'; a subcommand is required.",
                remediation=f"Run '{help_cmd}' to inspect subcommands and global options.",
            )
        if tail_tokens and not tail_tokens[0].startswith("-") and tail_tokens[0] != "--":
            if not cur.default_task.args:
                _raise_unknown_command_error(tail_tokens[0], cur)

    if cur.default_task is None:
        _raise_unknown_command_error(tokens[0], root)

    eff_rem_obj = eff_flags.remaining_args
    if isinstance(eff_rem_obj, _ContextualRemainingTuple) and eff_rem_obj.missing_val_pair is not None:
        miss_opt, miss_by = eff_rem_obj.missing_val_pair
        app_hint = (
            f" (use '{miss_opt}=--approve' to pass literal '--approve')"
            if (miss_by == "--approve" or miss_by.startswith("--approve=")) and miss_opt.startswith("--")
            else ""
        )
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            f"Option '{miss_opt}' requires a value.{app_hint}",
        )
    normalized_dto = _parse_task_tokens(cur.default_task, tail_tokens)
    return CliRouteResolution(
        kind=CliRouteKind.TASK,
        node=cur,
        task_entry=cur.default_task,
        normalized_input=normalized_dto,
    )


_SAFE_BARE_CANONICAL_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_@./:+=-]+$")


def _quote_canonical_cli_scalar(raw_val: JsonValue, *, is_positional: bool) -> str:
    """入JSON純量或dict與位置旗標 -> 轉單行標準字串，對含空白、特殊字元或以'-'開頭之位置參數執行JSON雙引號轉義（無I/O） -> 回str。"""
    if raw_val is True:
        text = "true"
    elif raw_val is False:
        text = "false"
    elif isinstance(raw_val, (int, float)):
        text = str(raw_val)
    elif isinstance(raw_val, Mapping):
        text = json.dumps(dict(raw_val), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    elif type(raw_val) is str:
        text = raw_val
    else:
        text = json.dumps(raw_val, ensure_ascii=False, separators=(",", ":"))
    if (
        text
        and not (is_positional and text.startswith("-"))
        and _SAFE_BARE_CANONICAL_TOKEN_RE.fullmatch(text) is not None
    ):
        return text
    return json.dumps(text, ensure_ascii=False)


def format_canonical_cli_command(
    canonical_path: Sequence[str],
    task_entry: IndexedTaskEntry,
    normalized_input: Mapping[str, JsonValue],
) -> str:
    """入正規命令路徑、IndexedTaskEntry與已解析DTO字典 -> 剝除全域旗標並依位置順序與字典序長選項組裝確定性單行CLI字串（無I/O） -> 回str。"""
    path_tup = require_typed_tuple(canonical_path, str, "canonical_path")
    if not isinstance(task_entry, IndexedTaskEntry):
        raise ValueError(f"task_entry must be IndexedTaskEntry, got {type(task_entry).__name__}")
    if not isinstance(normalized_input, Mapping):
        raise ValueError("normalized_input must be a Mapping")
    parts: list[str] = [seg.strip() for seg in path_tup if seg.strip()]
    pos_slots: list[tuple[bool, list[str]]] = []
    for arg_spec in task_entry.args:
        val = normalized_input.get(arg_spec.field, arg_spec.default)
        if arg_spec.is_variadic:
            items = val if isinstance(val, list) else []
            rendered = [_quote_canonical_cli_scalar(elem, is_positional=True) for elem in items]
            pos_slots.append((bool(rendered), rendered))
        else:
            include = arg_spec.required or (val != arg_spec.default and val is not None)
            rendered = [] if val is None else [_quote_canonical_cli_scalar(val, is_positional=True)]
            pos_slots.append((include and bool(rendered), rendered))
    last_included = -1
    for idx, (inc, _toks) in enumerate(pos_slots):
        if inc:
            last_included = idx
    for idx in range(last_included + 1):
        parts.extend(pos_slots[idx][1])
    for opt_spec in sorted(task_entry.options, key=lambda o: o.long_name):
        val = normalized_input.get(opt_spec.field, opt_spec.default)
        if not opt_spec.required and val == opt_spec.default:
            continue
        if opt_spec.type_name == "bool":
            parts.append(f"--{opt_spec.long_name}" if val is True else f"--no-{opt_spec.long_name}")
        elif opt_spec.is_multi:
            if isinstance(val, list):
                for elem in val:
                    parts.append(f"--{opt_spec.long_name}={_quote_canonical_cli_scalar(elem, is_positional=False)}")
        elif val is not None:
            parts.append(f"--{opt_spec.long_name}={_quote_canonical_cli_scalar(val, is_positional=False)}")
    return " ".join(parts)
