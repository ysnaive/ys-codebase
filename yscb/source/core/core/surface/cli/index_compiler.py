"""職責：負責Module靜態任務索引v2反射編譯（compile_tasks_index），將宣告式SDK匯入與CLI熱路徑索引讀取徹底隔離。
信任：輸入為已驗證之宣告式Module類別/實例或YscbModule，反射編譯期驗證旗標衝突與型別約束。
並發與I/O：純記憶體無狀態反射編譯，零磁碟I/O且無共享可變狀態。
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses
from enum import Enum
import types
from typing import (
    Annotated,
    Generic,
    Literal,
    Mapping,
    Optional,
    Sequence,
    TypeVar,
    Union,
    get_args,
    get_origin,
)

from core.execution.runtime import BoundTask, TaskMetadata, YscbModule
from core.foundation import (
    DataclassCodec,
    ErrorCode,
    JsonValue,
    SCALAR_VO_TYPES,
    SnapshotGen,
    TYPE_ALIAS_TYPES,
    TaskId,
    YscbError,
    resolve_dataclass_init_hints,
)
from core.metadata.config import (
    lookup_compiled_module_group_summaries,
    lookup_compiled_module_root_default_tasks,
    lookup_compiled_module_surface_meta,
)
from core.surface.cli.index import (
    CliArgSpec,
    CliOptionSpec,
    CliSubscriptionSpec,
    IndexedTaskEntry,
    ModuleTasksIndex,
    _RESERVED_GLOBAL_CLI_FLAGS,
    _sanitize_json_default,
    classify_cli_bool_choices,
)
from core.surface.sdk import Arg, Empty, ExitCodeProvider, HumanRenderable, Module, Option


def _iter_concrete_type_branches(
    tp: object,
    _seen_aliases: Optional[frozenset[int]] = None,
) -> tuple[type[object], ...]:
    """入標註->剝Annotated與TypeAliasType展Union->回元組"""
    cur = tp
    seen = _seen_aliases or frozenset()
    while True:
        origin = get_origin(cur)
        if origin is Annotated:
            cur = get_args(cur)[0]
            continue
        if cur is JsonValue:
            return ()
        if TYPE_ALIAS_TYPES and isinstance(cur, TYPE_ALIAS_TYPES):
            aid = id(cur)
            if aid in seen:
                return ()
            seen = seen | {aid}
            cur = cur.__value__
            continue
        break
    origin = get_origin(cur)
    if origin in (Union, types.UnionType):
        out: list[type[object]] = []
        for branch in get_args(cur):
            out.extend(_iter_concrete_type_branches(branch, seen))
        return tuple(out)
    if isinstance(cur, type):
        return (cur,)
    if isinstance(origin, type):
        return (origin,)
    return ()


def _unwrap_field_type_and_marker(raw_tp: object) -> tuple[object, Optional[Arg | Option], bool]:
    """入型別->剝Annotated、TypeAliasType與Optional萃Arg/Option->回元組/拋錯"""
    cur = raw_tp
    marker: Optional[Arg | Option] = None
    is_opt = False
    seen_aliases: set[int] = set()
    while True:
        origin = get_origin(cur)
        if origin is Annotated:
            args = get_args(cur)
            for meta_item in args[1:]:
                if isinstance(meta_item, (Arg, Option)):
                    if marker is not None:
                        raise ValueError(f"Field annotation cannot combine multiple Arg/Option markers: {raw_tp!r}")
                    marker = meta_item
            cur = args[0]
            continue
        if cur is not JsonValue and TYPE_ALIAS_TYPES and isinstance(cur, TYPE_ALIAS_TYPES):
            aid = id(cur)
            if aid in seen_aliases:
                raise ValueError(f"Recursive TypeAlias CLI field annotation is unsupported: {raw_tp!r}")
            seen_aliases.add(aid)
            cur = cur.__value__
            continue
        if origin in (Union, types.UnionType):
            u_args = get_args(cur)
            non_none = [a for a in u_args if a is not type(None)]
            if len(non_none) == 1 and len(non_none) < len(u_args):
                is_opt = True
                cur = non_none[0]
                continue
        break
    return (cur, marker, is_opt)


def _classify_choice_values(raw_vals: Sequence[object]) -> tuple[str, Optional[tuple[str, ...]]]:
    """入枚舉->驗同質純量->回元組/拋錯"""
    if not raw_vals:
        raise ValueError("CLI Literal or Enum annotation cannot be empty")
    unwrapped = [v.value if isinstance(v, Enum) else v for v in raw_vals]
    choices = tuple(str(v) for v in unwrapped)
    if all(type(v) is bool for v in unwrapped):
        return ("bool", choices)
    if all(type(v) is int for v in unwrapped):
        return ("int", choices)
    if all(type(v) is float for v in unwrapped):
        return ("float", choices)
    if all(type(v) is str for v in unwrapped):
        return ("str", choices)
    raise ValueError(f"Heterogeneous or non-scalar CLI Literal/Enum choices are unsupported: {unwrapped!r}")


def _extract_choices_and_type_name(tp: object) -> tuple[str, Optional[tuple[str, ...]], bool]:
    """入Python型別標註 -> 剝除Annotated、TypeAliasType與Optional並解析Literal候選值、基礎純量或list容器型別名 -> 回(型別名, 候選元組, 是否選填)。"""
    seen_aliases: set[int] = set()
    while True:
        while get_origin(tp) is Annotated:
            tp = get_args(tp)[0]
        if tp is JsonValue:
            raise ValueError(f"Multi-type Union CLI field annotation is unsupported: {tp!r}")
        if TYPE_ALIAS_TYPES and isinstance(tp, TYPE_ALIAS_TYPES):
            aid = id(tp)
            if aid in seen_aliases:
                raise ValueError(f"Recursive TypeAlias CLI field annotation is unsupported: {tp!r}")
            seen_aliases.add(aid)
            tp = tp.__value__
            continue
        break
    origin = get_origin(tp)
    if origin in (Union, types.UnionType):
        non_none = [a for a in get_args(tp) if a is not type(None)]
        if len(non_none) == 1:
            return _extract_choices_and_type_name(non_none[0])
        raise ValueError(f"Multi-type Union CLI field annotation is unsupported: {tp!r}")
    if origin is Literal:
        tp_name, choices = _classify_choice_values(get_args(tp))
        return (tp_name, choices, False)
    if isinstance(tp, type) and issubclass(tp, Enum):
        tp_name, choices = _classify_choice_values(tuple(tp))
        return (tp_name, choices, False)
    if origin in (list, tuple, Sequence, cabc.Sequence, frozenset):
        args = get_args(tp)
        if origin is tuple and not (len(args) == 2 and args[1] is Ellipsis):
            raise ValueError(
                f"Fixed-length or heterogeneous tuple CLI annotation is unsupported (use tuple[T, ...]): {tp!r}"
            )
        elem_tp = args[0] if args and args[0] is not Ellipsis else str
        elem_name, elem_choices, elem_is_seq = _extract_choices_and_type_name(elem_tp)
        if elem_is_seq:
            raise ValueError(f"Nested sequence CLI annotation is unsupported: {tp!r}")
        return (f"list[{elem_name}]", elem_choices, True)
    if (isinstance(tp, type) and dataclasses.is_dataclass(tp) and tp not in SCALAR_VO_TYPES) or (
        isinstance(origin, type) and dataclasses.is_dataclass(origin) and origin not in SCALAR_VO_TYPES
    ):
        return ("dict", None, False)
    if tp in (dict, Mapping, cabc.Mapping) or origin in (dict, Mapping, cabc.Mapping):
        return ("dict", None, False)
    if tp is bool:
        return ("bool", None, False)
    if tp is int or tp is SnapshotGen:
        return ("int", None, False)
    if tp is float:
        return ("float", None, False)
    return ("str", None, False)


def _compute_field_default_json(fld: dataclasses.Field[object]) -> tuple[bool, JsonValue]:
    """入dataclass欄位描述子 -> 提取靜態default或零參default_factory並編碼為純JSON值 -> 回(是否有預設值, JsonValue)。"""
    if fld.default is not dataclasses.MISSING:
        return (True, _sanitize_json_default(DataclassCodec.encode(fld.default)))
    if fld.default_factory is not dataclasses.MISSING:
        sample = fld.default_factory()
        return (True, _sanitize_json_default(DataclassCodec.encode(sample)))
    return (False, None)


def _substitute_typevars(tp: object, subst: Mapping[object, object]) -> object:
    """入泛型型別樹與TypeVar替換表 -> 遞迴展開Union/Annotated與泛型參數完成具體型別代換（無I/O） -> 回代換後型別物件。"""
    if not subst:
        return tp
    if isinstance(tp, TypeVar):
        return subst.get(tp, tp)
    origin = get_origin(tp)
    args = get_args(tp)
    if origin is None or not args:
        return tp
    if origin is Annotated:
        return Annotated[(_substitute_typevars(args[0], subst), *args[1:])]
    if origin in (Union, types.UnionType):
        resolved_u = tuple(_substitute_typevars(a, subst) for a in args)
        acc = resolved_u[0]
        for nxt in resolved_u[1:]:
            acc = Union[acc, nxt]
        return acc
    if origin is Literal:
        return tp
    if isinstance(origin, type):
        return origin[tuple(_substitute_typevars(a, subst) for a in args)]
    return tp


def _compile_input_dto_fields(input_type: object, task_id: TaskId) -> tuple[tuple[CliArgSpec, ...], tuple[CliOptionSpec, ...]]:
    """入任務input_type與TaskId -> 解析泛型基底與dataclass欄位之Arg/Option標記編譯為位置與選項規格元組 -> 回(args, opts)或拋錯。"""
    cur_tp = input_type
    seen_aliases: set[int] = set()
    while True:
        while get_origin(cur_tp) is Annotated:
            cur_tp = get_args(cur_tp)[0]
        if cur_tp is not JsonValue and TYPE_ALIAS_TYPES and isinstance(cur_tp, TYPE_ALIAS_TYPES):
            aid = id(cur_tp)
            if aid in seen_aliases:
                raise ValueError(f"Task '{task_id}': recursive TypeAlias input_type is unsupported: {input_type!r}")
            seen_aliases.add(aid)
            cur_tp = cur_tp.__value__
            continue
        break
    if cur_tp is Empty:
        return ((), ())
    origin_tp = get_origin(cur_tp)
    subst_map: dict[object, object] = {}
    if isinstance(cur_tp, type) and dataclasses.is_dataclass(cur_tp) and cur_tp not in SCALAR_VO_TYPES:
        if Generic in cur_tp.__mro__ and bool(cur_tp.__parameters__):
            raise ValueError(f"Task '{task_id}': generic request DTO {cur_tp!r} must specify concrete type arguments")
        dc_cls = cur_tp
    elif isinstance(origin_tp, type) and dataclasses.is_dataclass(origin_tp) and origin_tp not in SCALAR_VO_TYPES:
        dc_cls = origin_tp
        subst_map = dict(zip(dc_cls.__parameters__, get_args(cur_tp)))
    else:
        raise ValueError(
            f"Task '{task_id}': CLI input_type must be Empty or a non-scalar request @dataclass DTO, got {input_type!r}"
        )
    raw_hints = resolve_dataclass_init_hints(dc_cls)
    hints = {k: _substitute_typevars(v, subst_map) for k, v in raw_hints.items()} if subst_map else raw_hints
    args_out: list[CliArgSpec] = []
    opts_out: list[CliOptionSpec] = []
    seen_variadic = False
    seen_optional_arg = False
    seen_opt_flags: set[str] = set()
    implicit_neg_flags: set[str] = set()

    for fld in dataclasses.fields(dc_cls):
        if not fld.init:
            continue
        raw_tp = hints.get(fld.name, fld.type)
        inner_tp, marker, is_opt = _unwrap_field_type_and_marker(raw_tp)
        tp_name, choices, is_seq = _extract_choices_and_type_name(inner_tp)
        has_dflt, dflt_json = _compute_field_default_json(fld)
        is_required = (not has_dflt) and (not is_opt)

        if isinstance(marker, Arg):
            if seen_variadic:
                raise ValueError(f"Task '{task_id}': variadic positional Arg must be the final Arg field")
            if is_required and seen_optional_arg:
                raise ValueError(
                    f"Task '{task_id}': required positional Arg '{fld.name}' cannot follow an optional positional Arg"
                )
            if is_seq:
                seen_variadic = True
            if not is_required:
                seen_optional_arg = True
            arg_name = marker.name if marker.name is not None else fld.name.replace("_", "-")
            eff_arg_dflt: JsonValue = dflt_json if has_dflt else (None if is_opt else ([] if is_seq else None))
            args_out.append(
                CliArgSpec(
                    field=fld.name,
                    name=arg_name,
                    type_name=tp_name,
                    required=is_required,
                    summary=marker.summary,
                    choices=choices,
                    default=eff_arg_dflt,
                )
            )
        else:
            opt_meta = marker if isinstance(marker, Option) else Option()
            long_raw = opt_meta.long_name if opt_meta.long_name is not None else fld.name.replace("_", "-")
            long_clean = long_raw.lstrip("-")
            short_clean = opt_meta.short.lstrip("-") if opt_meta.short is not None else None
            for flag_tok in (f"--{long_clean}", f"-{short_clean}" if short_clean else ""):
                if flag_tok:
                    if flag_tok in _RESERVED_GLOBAL_CLI_FLAGS:
                        raise ValueError(
                            f"Task '{task_id}': CLI option flag '{flag_tok}' collides with reserved global CLI flag"
                        )
                    if flag_tok in seen_opt_flags or flag_tok in implicit_neg_flags:
                        raise ValueError(f"Task '{task_id}': duplicate or colliding CLI option flag '{flag_tok}'")
                    seen_opt_flags.add(flag_tok)
            has_bool_true, has_bool_false = (
                classify_cli_bool_choices(choices) if tp_name == "bool" else (False, False)
            )
            is_bivalent_bool = tp_name == "bool" and has_bool_true and has_bool_false
            allows_neg = tp_name == "bool"
            if allows_neg:
                neg_tok = f"--no-{long_clean}"
                if neg_tok in _RESERVED_GLOBAL_CLI_FLAGS or neg_tok in seen_opt_flags or neg_tok in implicit_neg_flags:
                    raise ValueError(
                        f"Task '{task_id}': negated boolean CLI flag '{neg_tok}' collides with another option"
                    )
                implicit_neg_flags.add(neg_tok)
            eff_default: JsonValue = (
                dflt_json if has_dflt else (False if is_bivalent_bool and not is_opt else None)
            )
            opts_out.append(
                CliOptionSpec(
                    field=fld.name,
                    long_name=long_clean,
                    short=short_clean,
                    type_name=tp_name,
                    required=is_required and not is_bivalent_bool,
                    default=eff_default,
                    group=opt_meta.group,
                    choices=choices,
                    summary=opt_meta.summary,
                )
            )
    return (tuple(args_out), tuple(opts_out))


def _compile_bound_task_entry(bound_task: BoundTask, *, is_root_default: bool = False) -> IndexedTaskEntry:
    """入BoundTask與模組根預設旗標 -> 結合TaskMetadata與DTO欄位編譯產出單一IndexedTaskEntry -> 回IndexedTaskEntry。"""
    meta: TaskMetadata[object, object] = bound_task.metadata
    cli_spec = meta.cli
    args, opts = _compile_input_dto_fields(meta.input_type, meta.task_id) if cli_spec is not None else ((), ())
    subs = tuple(
        CliSubscriptionSpec(
            event_id=s.event_id,
            payload_filter=s.payload_filter,
            background_only=s.background_only,
        )
        for s in meta.subscriptions
    )
    concrete_out_branches = _iter_concrete_type_branches(meta.output_type)
    has_custom_render = any(issubclass(b, HumanRenderable) for b in concrete_out_branches)
    has_custom_exit = any(issubclass(b, ExitCodeProvider) for b in concrete_out_branches)
    eff_cmd_path = () if is_root_default else (cli_spec.command_path if cli_spec is not None else ())
    return IndexedTaskEntry(
        task_id=meta.task_id,
        command_path=eff_cmd_path,
        aliases=cli_spec.aliases if cli_spec is not None else (),
        summary=cli_spec.summary if cli_spec is not None else "",
        usage_pros=cli_spec.usage_pros if cli_spec is not None else (),
        usage_cons=cli_spec.usage_cons if cli_spec is not None else (),
        exposure=meta.exposure,
        security_tier=meta.security_tier,
        dispatch_mode=meta.dispatch_mode,
        interactive_tty=meta.interactive_tty,
        args=args,
        options=opts,
        subscriptions=subs,
        periodic=meta.periodic,
        mutation_scope=meta.mutation_scope,
        resource_key=meta.resource_key,
        concurrency_mode=meta.concurrency_mode,
        timeout_ms=meta.timeout_ms,
        void_output=(concrete_out_branches == (Empty,)),
        custom_render=has_custom_render,
        custom_exit_code=has_custom_exit,
    )


def compile_tasks_index(module_source: type[Module] | Module | YscbModule) -> ModuleTasksIndex:
    """入宣告式Module類別/實例或YscbModule -> 提取模組別名、任務表與根預設任務編譯為靜態ModuleTasksIndex -> 回ModuleTasksIndex。"""
    if isinstance(module_source, type) and issubclass(module_source, Module):
        mod_inst = module_source()
        ymod = mod_inst.to_yscb_module()
        aliases = module_source.aliases
        desc = module_source.description
    elif isinstance(module_source, Module):
        cls_obj = type(module_source)
        ymod = module_source.to_yscb_module()
        aliases = cls_obj.aliases
        desc = cls_obj.description
    elif isinstance(module_source, YscbModule):
        ymod = module_source
        aliases, desc = lookup_compiled_module_surface_meta(module_source)
    else:
        raise TypeError(f"compile_tasks_index expects Module class/instance or YscbModule, got {module_source!r}")

    root_defaults = lookup_compiled_module_root_default_tasks(ymod)
    group_summaries = lookup_compiled_module_group_summaries(ymod)
    try:
        entries = tuple(
            _compile_bound_task_entry(bt, is_root_default=(bt.task_id in root_defaults))
            for bt in ymod.tasks()
        )
        return ModuleTasksIndex(
            module_id=ymod.module_id,
            module_aliases=aliases,
            description=desc,
            tasks=entries,
            group_summaries=group_summaries,
        )
    except ValueError as exc:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Invalid CLI task schema on '{ymod.module_id}': {exc}",
        ) from exc


__all__: tuple[str, ...] = ("compile_tasks_index",)
