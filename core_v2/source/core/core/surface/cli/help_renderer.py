"""職責邊界：將靜態命令樹節點與任務索引格式化為人類對齊雙欄或Agent緊湊單行之CLI說明文本；不執行命令解析或任務派發。
信任等級：輸入皆為已完成欄位校驗之CliCommandNode與IndexedTaskEntry強型別結構。
並發與I/O：HelpRenderer實例僅持不可變CallerMode枚舉，全數渲染方法皆為純記憶體字串組裝、零I/O且執行緒安全。
"""

from __future__ import annotations

import json
from typing import Final, Optional, Sequence

from core.execution.runtime import CORE_MODULE_ID
from core.surface.cli.caller_mode import CallerMode
from core.surface.cli.index import CliArgSpec, CliOptionSpec, IndexedTaskEntry, classify_cli_bool_choices
from core.surface.cli.parser import CliCommandNode

_BANNER_LINE: Final[str] = "=" * 80


def _format_arg_token(arg: CliArgSpec) -> str:
    """入CliArgSpec -> 組裝必填尖括號或選填方括號、枚舉候選集與可變長省略號標記（無I/O） -> 回參數語法字串。"""
    choice_part = f"=[{' | '.join(arg.choices)}]" if arg.choices else ""
    ellipsis = "..." if arg.is_variadic else ""
    body = f"{arg.name}{choice_part}{ellipsis}"
    return f"<{body}>" if arg.required else f"[{body}]"


def _format_option_flag_spec(opt: CliOptionSpec) -> str:
    """入CliOptionSpec -> 依短旗標、布林正反雙向開關或型別/枚舉提示組裝完整選項標頭（無I/O） -> 回選項語法字串。"""
    short_prefix = f"-{opt.short}, " if opt.short is not None else ""
    if opt.type_name == "bool":
        has_true, has_false = classify_cli_bool_choices(opt.choices)
        if has_true and has_false:
            return f"{short_prefix}--{opt.long_name} / --no-{opt.long_name}"
        if has_false and not has_true:
            return f"{short_prefix}--no-{opt.long_name}"
        return f"{short_prefix}--{opt.long_name}"
    val_hint = f"[{' | '.join(opt.choices)}]" if opt.choices else opt.type_name.upper()
    return f"{short_prefix}--{opt.long_name} <{val_hint}>"


def _format_option_meta_suffix(opt: CliOptionSpec) -> str:
    """入CliOptionSpec -> 彙整必填、JSON序列化預設值與可重複標記為括號後綴（無I/O） -> 回後綴字串或空字串。"""
    parts: list[str] = []
    if opt.required:
        parts.append("required")
    elif opt.default is not None:
        parts.append(f"default: {json.dumps(opt.default, ensure_ascii=False)}")
    return f" ({', '.join(parts)})" if parts else ""


class HelpRenderer:
    """感知CallerMode之零匯入CLI說明渲染器；對HUMAN_TTY輸出雙欄對齊排版，對AGENT與NON_TTY輸出省Token緊湊格式。"""

    def __init__(self, caller_mode: CallerMode = CallerMode.HUMAN_TTY) -> None:
        """入CallerMode枚舉 -> 驗型別並保存目標呼叫者模式（零I/O） -> 回None或拋TypeError。"""
        if not isinstance(caller_mode, CallerMode):
            raise TypeError(f"caller_mode must be CallerMode, got {type(caller_mode).__name__}")
        self._caller_mode = caller_mode

    @property
    def compact_mode(self) -> bool:
        """入self -> 判定當前模式是否屬AGENT或NON_TTY緊湊渲染模式（無I/O） -> 回bool。"""
        return self._caller_mode in (CallerMode.AGENT, CallerMode.NON_TTY)

    def render_node(self, node: CliCommandNode) -> str:
        """入CliCommandNode -> 組裝Usage、安全與派發徽章、優劣指引、位置參數、分組選項、子命令與全域旗標 -> 回完整說明字串。"""
        cmd_prefix = " ".join(("yscb", *node.canonical_path))
        task_entry = node.default_task
        is_root = not node.canonical_path
        lines: list[str] = []

        if not self.compact_mode:
            if is_root:
                header_title = "YS-Codebase - Ultra-Thin Modular Microkernel CLI"
            elif len(node.canonical_path) == 1 and node.owner_module is None and bool(node.shared_modules):
                header_title = f"YS-Codebase Shared Alias: {node.canonical_path[0]}"
            elif (
                len(node.canonical_path) == 1
                and node.owner_module is not None
                and node.owner_module != CORE_MODULE_ID
            ):
                header_title = f"YS-Codebase Module: {node.canonical_path[0]}"
            else:
                header_title = f"Command: {cmd_prefix}"
            lines.append(_BANNER_LINE)
            lines.append(header_title)
            lines.append(_BANNER_LINE)
            lines.append("")

        usage_tail: list[str] = []
        if node.children:
            usage_tail.append("<command>" if task_entry is None else "[command]")
        if task_entry is not None:
            usage_tail.extend(_format_arg_token(a) for a in task_entry.args)
        usage_tail.append("[options]")
        lines.append(f"Usage: {cmd_prefix} {' '.join(usage_tail)}")

        summary_txt = task_entry.summary if (task_entry is not None and task_entry.summary) else node.summary
        if summary_txt and (self.compact_mode or not is_root):
            lines.append("")
            lines.append(summary_txt)

        if node.shared_modules:
            lines.append(f"Modules  : {', '.join(m.value for m in node.shared_modules)}")

        if node.ambiguous_owners:
            ambig_csv = ", ".join(m.value for m in node.ambiguous_owners)
            lines.append(
                f"Warning  : [AMBIGUOUS] Direct invocation conflicts across modules ({ambig_csv}); use full module name."
            )

        if node.aliases:
            lines.append(f"Aliases  : {', '.join(node.aliases)}")

        if task_entry is not None:
            sec_badge = task_entry.security_tier.value.upper()
            disp_badge = task_entry.dispatch_mode.value.upper()
            lines.append("")
            lines.append(f"Security : [{sec_badge}]")
            lines.append(f"Dispatch : [{disp_badge}]")
            if node.children:
                lines.append(f"Default  : Runs '{task_entry.task_id}' when invoked without a subcommand")

        if node.children:
            if is_root:
                core_names = [
                    name for name in sorted(node.children) if node.children[name].owner_module == CORE_MODULE_ID
                ]
                mod_names = [
                    name
                    for name in sorted(node.children)
                    if node.children[name].owner_module != CORE_MODULE_ID
                    and not (
                        node.children[name].owner_module is None
                        and bool(node.children[name].shared_modules)
                    )
                ]
                if core_names:
                    lines.append("")
                    lines.append("CORE COMMANDS:")
                    lines.extend(self._render_subcommand_rows(node, core_names))
                if mod_names:
                    lines.append("")
                    lines.append("MODULE COMMANDS:")
                    lines.extend(self._render_subcommand_rows(node, mod_names))
            else:
                lines.append("")
                lines.append("SUBCOMMANDS:" if self.compact_mode else "AVAILABLE SUBCOMMANDS:")
                lines.extend(self._render_subcommands(node))

        if task_entry is not None:
            if task_entry.args:
                lines.append("")
                lines.append("ARGUMENTS:")
                lines.extend(self._render_arguments(task_entry.args))

            if task_entry.options:
                lines.append("")
                lines.append("OPTIONS:")
                lines.extend(self._render_options(task_entry.options))

            if task_entry.usage_pros:
                lines.append("")
                lines.append("RECOMMENDED USAGE (Pros):")
                for item in task_entry.usage_pros:
                    lines.append(f"  + {item}")

            if task_entry.usage_cons:
                lines.append("")
                lines.append("RESTRICTIONS & GATES (Cons):")
                for item in task_entry.usage_cons:
                    lines.append(f"  - {item}")

        lines.append("")
        lines.append("GLOBAL OPTIONS:")
        lines.extend(self._render_global_options())

        if not self.compact_mode:
            if is_root:
                lines.append("")
                lines.append("Run 'yscb <command> --help' for command details.")
            elif node.children:
                lines.append("")
                lines.append(f"Run '{cmd_prefix} <subcommand> --help' for command details.")
            lines.append(_BANNER_LINE)

        return "\n".join(lines) + "\n"

    def _render_subcommand_rows(self, node: CliCommandNode, child_names: Sequence[str]) -> list[str]:
        """入CliCommandNode與子鍵序列 -> 組合子節點名稱、別名、安全徽章、共享來源模組與歧義摘要並雙欄格式化（無I/O） -> 回區段行串列。"""
        is_shared_parent = bool(node.shared_modules)
        rows: list[tuple[str, str]] = []
        for child_name in child_names:
            child = node.children[child_name]
            alias_part = f" ({', '.join(child.aliases)})" if child.aliases else ""
            if child.ambiguous_owners:
                ambig_csv = ", ".join(m.value for m in child.ambiguous_owners)
                right_text = f"[AMBIGUOUS] Provided by multiple modules ({ambig_csv}); use full module name"
            else:
                badge = f"[{child.default_task.security_tier.value.upper()}] " if child.default_task is not None else ""
                owner_tag = (
                    f"({child.owner_module.value}) "
                    if is_shared_parent and child.owner_module is not None
                    else ""
                )
                right_text = f"{badge}{owner_tag}{child.summary}".strip()
            rows.append((f"{child_name}{alias_part}", right_text))
        return self._format_two_col(rows)

    def _render_subcommands(self, node: CliCommandNode) -> list[str]:
        """入CliCommandNode -> 按字典序排列子節點名稱、別名與摘要並雙欄格式化（無I/O） -> 回區段行串列。"""
        return self._render_subcommand_rows(node, sorted(node.children))

    def _render_arguments(self, args: Sequence[CliArgSpec]) -> list[str]:
        """入CliArgSpec序列 -> 組合位置參數語法標記與必填選填摘要並雙欄格式化（無I/O） -> 回區段行串列。"""
        rows: list[tuple[str, str]] = []
        for arg in args:
            req_tag = "required" if arg.required else "optional"
            desc = f"{arg.summary} ({req_tag})".strip() if arg.summary else f"({req_tag})"
            rows.append((_format_arg_token(arg), desc))
        return self._format_two_col(rows)

    def _render_options(self, options: Sequence[CliOptionSpec]) -> list[str]:
        """入CliOptionSpec序列 -> 區分未分組選項與具名互斥/正交群組並渲染雙欄說明區塊（無I/O） -> 回區段行串列。"""
        ungrouped: list[CliOptionSpec] = []
        grouped: dict[str, list[CliOptionSpec]] = {}
        for opt in options:
            if opt.group is None:
                ungrouped.append(opt)
            else:
                grouped.setdefault(opt.group, []).append(opt)

        out: list[str] = []
        if ungrouped:
            rows = [
                (_format_option_flag_spec(o), f"{o.summary}{_format_option_meta_suffix(o)}".strip())
                for o in ungrouped
            ]
            out.extend(self._format_two_col(rows))

        for grp_name, grp_opts in grouped.items():
            if out:
                out.append("")
            out.append(f"  [Group: {grp_name} (Mutually Exclusive)]")
            rows = [
                (_format_option_flag_spec(o), f"{o.summary}{_format_option_meta_suffix(o)}".strip())
                for o in grp_opts
            ]
            out.extend(self._format_two_col(rows, indent="    "))
        return out

    def _render_global_options(self) -> list[str]:
        """入self -> 產生全域保留旗標（--help/--json/--cold/--approve/--profile等）說明區塊 -> 回區段行串列。"""
        rows: list[tuple[str, str]] = [
            ("-h, --help", "Show zero-import command help and exit"),
            ("--json", "Emit strict single-object TaskOutcome JSON to stdout"),
            ("--cold", "Force local cold execution bypassing warm daemon"),
            ("--approve=<token>", "Consume single-use approval token for GATED tasks"),
            ("--host-dir=<path>", "Explicit workspace host directory override"),
            ("--profile", "Print hierarchical execution timing tree to stderr"),
            ("--profile-mem", "Track tracemalloc memory allocations and print profile tree to stderr"),
        ]
        return self._format_two_col(rows)

    def _format_two_col(
        self,
        rows: Sequence[tuple[str, str]],
        *,
        indent: str = "  ",
    ) -> list[str]:
        """入左右欄字串對序列與縮排 -> 緊湊模式以冒號單行連接，一般模式計算欄寬對齊或折行縮排 -> 回格式化行串列。"""
        if not rows:
            return []
        # Why: Agent 與非互動管道無需視覺空白填充，改採緊湊鍵值行減少上下文 Token 消耗。
        if self.compact_mode:
            return [
                f"{indent}{left} : {right}" if right else f"{indent}{left}"
                for left, right in rows
            ]
        width = min(36, max(len(left) for left, _ in rows))
        rendered: list[str] = []
        for left, right in rows:
            if not right:
                rendered.append(f"{indent}{left}")
            elif len(left) <= width:
                rendered.append(f"{indent}{left.ljust(width)}  {right}")
            else:
                rendered.append(f"{indent}{left}\n{indent}{' ' * width}  {right}")
        return rendered


def render_task_help(
    task_entry: IndexedTaskEntry,
    *,
    caller_mode: CallerMode = CallerMode.HUMAN_TTY,
    module_prefix: Optional[str] = None,
) -> str:
    """入IndexedTaskEntry、CallerMode與選配模組前綴 -> 封裝臨時葉節點並委派HelpRenderer渲染單一任務說明 -> 回說明字串。"""
    eff_prefix = (
        (None if task_entry.task_id.module_id == CORE_MODULE_ID else task_entry.task_id.module_id.value)
        if module_prefix is None
        else module_prefix
    )
    canon = (eff_prefix, *task_entry.command_path) if eff_prefix else task_entry.command_path
    node = CliCommandNode(
        canonical_path=canon,
        summary=task_entry.summary,
        aliases=task_entry.aliases,
        owner_module=task_entry.task_id.module_id,
        default_task=task_entry,
    )
    return HelpRenderer(caller_mode).render_node(node)
