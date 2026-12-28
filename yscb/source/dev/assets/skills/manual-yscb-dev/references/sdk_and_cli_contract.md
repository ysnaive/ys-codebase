# Core 2.0 SDK & CLI Contract Reference

Pure-SDK contract for Core 2.0 modules: scaffolding, manifest tunneling, declarative `Module`/`TaskGroup`/`@task`, frozen DTOs, `sdk.py`, `ScopedVfs`/`SemanticUri`, typed `Config`, and Tier 0/1 dependencies.

## Contents

- [1. Bootstrapping and Manifest Tunneling](#1-bootstrapping-and-manifest-tunneling)
- [2. Pure-SDK Entry and Declarative Task DSL](#2-pure-sdk-entry-and-declarative-task-dsl)
- [3. Frozen Dataclass DTOs and CLI Binding](#3-frozen-dataclass-dtos-and-cli-binding)
- [4. Public Cross-Module Boundary (sdk.py)](#4-public-cross-module-boundary-sdkpy)
- [5. ScopedVfs, SemanticUri, and Typed Config](#5-scopedvfs-semanticuri-and-typed-config)
- [6. Dependency Tiers (Tier 0 vs Tier 1)](#6-dependency-tiers-tier-0-vs-tier-1)

---

## @{num}() Bootstrapping and Manifest Tunneling

### @{num}() Scaffolding (`dev create`)
Run `@{task}("dev.create") <name> [--desc "..."]` to scaffold `module.source://<name>/`.

- **Naming**: Valid lowercase `ModuleId` starting with a letter; excludes reserved IDs (`core`, `locks`, `wheels`, `daemon`, `project`, `logs`). Refuses to overwrite existing dirs.
- **Skeleton**: `manifest.json` (`schema_version: 2`, `version: "0.1.0.0"`, `dependencies: {"core": ">=2.0.0.0"}`, `optional: {}`, `pip_dependencies: {}`, `eager_warmup: false`, `onboarding: ["yscb <name> status"]`), `README.md`, `module_entry.py`, `configurable/config.project.json.tmpl`, `.yscbignore`, `tests/__init__.py`.
- **Zero Stale Contracts**: NEVER write or keep `tasks.index.json`, `config.schema.json`, or `contributes/_schema.json` in `module.source://<mod>/` (`STALE_CONTRACT_ARTIFACT`); `core.compile_contracts` compiles them in memory at build time.

### @{num}() Manifest Tunneling (`dev manifest`)
`module.source://*/manifest.json` is locked read-only by `dev`'s `spaces.readonly` grant (closed 12-key schema: `schema_version`, `id`, `version`, `description`, `entry`, `dependencies`, `optional`, `pip_dependencies`, `venv_group`, `eager_warmup`, `onboarding`, `release`). Edit non-version fields ONLY via:

- `@{task}("dev.manifest.show") <mod>` — Inspect manifest fields.
- `@{task}("dev.manifest.set") <mod> [--description ...] [--entry ...] [--venv-group ... | --clear-venv-group] [--eager-warmup | --no-eager-warmup] [--onboarding ...]` — Update metadata and re-lock (`--onboarding` is repeatable and validated against real CLI paths).
- `@{task}("dev.manifest.dep") <mod> <dep> [constraint] [--optional] [--hint "..."] [--remove]` — Manage `dependencies`/`optional` (forbids self-deps; validates `VersionConstraint`).
- `@{task}("dev.manifest.pip") <mod> <pkg> [constraint] [--remove]` — Manage `pip_dependencies` (normalizes PEP 503 names; validates PEP 440 specifiers).
- **No Manual Version Edits**: `version` advances strictly via `@{task}("dev.change.add")` + `@{task}("dev.release")`.

---

## @{num}() Pure-SDK Entry and Declarative Task DSL

### @{num}() Import Boundary & Lifecycle
- **Allowed Imports**: Python 3.11+ stdlib, `core.surface.sdk` (60-symbol facade) / `core.surface.sdk.advanced`, and declared `yscb.<dep>.sdk`. NEVER import internal `core.*` or sibling internals (`FORBIDDEN_CORE_IMPORT`, `CROSS_MODULE_SOURCE_IMPORT`).
- **Lazy Top-Level Loading**: Keep `module_entry.py` top-level imports minimal; defer heavy imports inside task methods for fast cold starts.
- **`Module` & `TaskGroup`**: Subclass `Module` with `id`, `description`, optional `aliases`, `groups` (`TaskGroup["MyModule"]` subclasses), `group_summaries`, `config_type`, and `extension_points`. Lifecycle hooks (`on_init(env)`, `on_warmup(env)`, `on_close()`) receive `ModuleEnv` (`vfs`, `logger`, `locale`, `profiler`, `load_config`, `load_contributes`, `open_database`, `open_blob_vault`, `register_closer`); resources close in LIFO order.

### @{num}() `@task`, `@on_event`, `@periodic` & `@on_migrate`
Handlers MUST be synchronous methods (`async def` fails at class creation) with explicit type annotations and signature `(self, ctx: TaskContext) -> Out` or `(self, req: In, ctx: TaskContext) -> Out` (`-> None` maps to `Empty`).

| Decorator | Key Parameters & Rules |
| :--- | :--- |
| `@task(...)` | `cli=("sub", "cmd")` (`()` for root default; `None` for SDK-only), `name`, `summary`, `aliases`, `usage_pros`, `usage_cons`, `dispatch_mode` (`HYBRID`/`WARM_PREFERRED`/`COLD_ONLY`), `interactive_tty`, `security` (`SAFE`/`CONDITIONAL`/`GATED`/`CRITICAL`), `lock`, `concurrency` (`PARALLEL`/`SERIALIZE`), `timeout_ms` |
| `@on_event(...)` | `event` (`EventMetadata`/`EventId`/`str`), `payload_filter`, `mapper` (required if task takes `req`), `background_only`. Forbidden on `GATED`/`CRITICAL`/`COLD_ONLY`. |
| `@periodic(...)` | `interval_sec`, optional `enabled_config_key`, `interval_config_key`. Forbidden on `GATED`/`CRITICAL`/`COLD_ONLY`. |
| `@on_migrate()` | On `Module` directly (max one); exact signature `(self, req: MigrationRequest, ctx: TaskContext) -> None`. |

---

## @{num}() Frozen Dataclass DTOs and CLI Binding

All request, response, config, and event DTOs MUST use `@dataclass(frozen=True, slots=True)` with zero `Any` annotations (`FORBIDDEN_ANY`).

- **Args & Options**: Annotate request fields with `Annotated[T, Arg(summary=..., name=...)]` or `Annotated[T, Option(short=..., long_name=..., summary=..., group=...)]`.
  - Required `Arg` fields MUST precede optional ones; variadic `tuple[T, ...]` MUST be last.
  - Boolean `Option` auto-exposes `--no-<flag>` and MUST NOT collide with reserved globals (`-h`, `--help`, `--json`, `--cold`, `--approve`, `--host-dir`, `--profile`, `--profile-mem`, `-y`, `--yes`).
  - Share `group="..."` for mutually exclusive flags.
- **Output & Exit Codes**: Implement `render_text(self) -> str` (`HumanRenderable`) and `exit_code(self) -> int` (`ExitCodeProvider`) for partial-failure codes.

```python
from __future__ import annotations
from dataclasses import dataclass
from typing import Annotated, Optional
from core.surface.sdk import Arg, Module, Option, SecurityTier, TaskContext, task

@dataclass(frozen=True, slots=True)
class GreetInput:
    target: Annotated[str, Arg(summary="Target name")]
    shout: Annotated[bool, Option(short="s", summary="Uppercase output")] = False
    prefix: Annotated[Optional[str], Option(summary="Optional prefix")] = None

@dataclass(frozen=True, slots=True)
class GreetOutput:
    message: str
    def render_text(self) -> str:
        return self.message

class DemoModule(Module):
    id = "demo"
    description = "Minimal Core 2.0 demo module"

    @task(cli=("greet",), summary="Render greeting", security=SecurityTier.SAFE)
    def greet(self, req: GreetInput, ctx: TaskContext) -> GreetOutput:
        _ = ctx
        msg = f"{req.prefix or 'Hello'}, {req.target}!"
        return GreetOutput(message=msg.upper() if req.shout else msg)
```

---

## @{num}() Public Cross-Module Boundary (`sdk.py`)

Expose shared DTOs, `TaskRef`s, `Config`, `ExtensionPointSpec`s, and `EventMetadata` in `module.source://<mod>/sdk.py` (imported downstream as `from yscb.<mod>.sdk import ...`):

- **Single Class Identity**: Define public DTOs, `TaskRef`, `Config`, and `define_event(...)` ONLY in `sdk.py`; re-export internally from `yscb.<mod>.sdk`. NEVER duplicate dataclass definitions internally.
- **Strict Purity (`SDK_PURITY_VIOLATION`)**: `sdk.py` / `sdk/*.py` may import ONLY Python 3.11+ stdlib, `core.surface.sdk(.advanced)`, and declared `yscb.<dep>.sdk` — zero relative imports, internal imports, or I/O.
- **Cross-Module Calls**: Invoke via `outcome = ctx.call(OTHER_TASK_REF, OtherInput(...))` (`TaskOutcome`); verify `outcome.ok` before reading `outcome.value`.

---

## @{num}() ScopedVfs, SemanticUri, and Typed Config

### @{num}() Host Isolation (`ScopedVfs`)
`open()`, `os.path`, `pathlib.Path`, `os.environ`, `os.getcwd()`, and `subprocess` are blocked (`ISOLATION` rules). Route all I/O through `ctx.vfs` and `ctx.run_process(...)`:
- **Methods**: `read_text`, `read_bytes`, `read_json`, `write_text`, `write_bytes`, `write_json`, `write_stream`, `exists`, `stat`, `iter_entries`, `glob`, `mkdir`, `move`, `delete`, `resolve_caller_uri`, `try_get_physical_path`.
- **Readonly Tunneling**: Only `spaces.readonly` owners may call `write_*_through_readonly` / `delete_through_readonly`.

### @{num}() `SemanticUri` & Standard Schemes
- **CRITICAL**: Always call `SemanticUri.parse("config://my_mod/data.json")` or two-arg `SemanticUri("config", "my_mod/data.json")`. NEVER pass `"scheme://..."` as the first arg to `SemanticUri(uri_str)`.
- **Schemes**: `project://`, `module://<mod>/`, `module.source://<mod>/`, `module.build://<mod>/`, `module.release://<mod>/`, `config://<mod>/` (team), `config.local://<mod>/` (machine-local), `storage://<mod>/`, `storage.local://@/` (private DB/vault via `env.open_database` / `env.open_blob_vault`), `cache://<mod>/`.

### @{num}() Typed `Config` Schema
1. Assign a `@dataclass(frozen=True, slots=True)` root (mark secrets with `secret_field()`) to `Module.config_type`.
2. Put templates in `configurable/config.project.json.tmpl` (and optional `config.local.json.tmpl`); never place `config.*.json` in module root (`SCATTERED_CONFIG_FILE`).
3. Read via `ctx.load_config(MyConfig)`; update via `ctx.call(CORE_CONFIG_SET_REF, ConfigSetInput(...))`.

---

## @{num}() Dependency Tiers (Tier 0 vs Tier 1)

| Tier | `pip_dependencies` | Runtime Rules |
| :--- | :--- | :--- |
| **Tier 0** | `{}` | Host Python 3.11+ only; zero third-party imports (`UNDECLARED_THIRD_PARTY_IMPORT`). Fast cold start, no `.venv/`. |
| **Tier 1** | Non-empty PEP 503/440 map | Isolated managed `.venv/` (module-private or shared via `venv_group` matching `^[A-Za-z0-9_-]+$` and NOT starting with `mod_`). Declare via `@{task}("dev.manifest.pip")`; check/repair via `@{task}("core.env.check")` / `@{task}("core.env.repair")`. |
