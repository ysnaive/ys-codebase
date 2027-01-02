"""Unit tests for core.metadata.contributes (ContributesAggregator, schemas, URI bindings, DAG order, locales)."""

from __future__ import annotations

from dataclasses import dataclass, field, make_dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
from typing import Annotated, Literal, Mapping, Optional, Union

from dev.testing import LogicalTestFixture, TestRequirement, requires

from core.filesystem.fs import atomic_write_bytes, atomic_write_json
from core.foundation import (
    DataclassCodec,
    ErrorCode,
    HostPath,
    IS_WINDOWS,
    ModuleId,
    SemVer4,
    SemanticUri,
    SpaceId,
    VersionConstraint,
    YscbError,
)
from core.metadata.config import ConfigStore, ModuleManifest, parse_manifest_dict
from core.metadata.contributes import (
    AggregatedContributes,
    ContribField,
    ContributesAggregator,
    ContributesSchemaBundle,
    CoreSpaceContribution,
    ExtensionPointSpec,
    MergeStrategy,
    ProvenanceEntry,
    ValidationIssue,
    ValidationSeverity,
    compile_extension_points,
    core_builtin_extension_points,
    extract_parsed_space_contributions,
    extract_validated_health_checks,
    extract_validated_uri_schemes,
    hash_workspace_surface_trees,
    load_workspace_locale_catalog,
    probe_workspace_host_dir,
    resolve_workspace_project_root,
    scan_workspace_locale_dictionaries,
    validate_locale_bundle,
)
from _unit_helpers import check, expect_yscb_code, unlink_dir_symlink


@dataclass(frozen=True, slots=True)
class _UniqueRuleItem:
    id: str
    name: str
    note: str = "base"


@dataclass(frozen=True, slots=True)
class _UniqueRulesPoint:
    rules: Annotated[tuple[_UniqueRuleItem, ...], ContribField(merge=MergeStrategy.UNIQUE)] = ()




@dataclass(frozen=True, slots=True)
class _ContribRouteRuleDto:
    prefix: str
    priority: int = 10
    banner: str = "nested_default"


@dataclass(frozen=True, slots=True)
class _ContribNamedActionDto:
    id: str
    label: str = ""


@dataclass(frozen=True, slots=True)
class _ContribPluginPointDto:
    routes: Annotated[
        Mapping[str, _ContribRouteRuleDto],
        ContribField(merge=MergeStrategy.UNIQUE, description="Unique named routes"),
    ] = field(default_factory=dict)
    hooks: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Ordered hook names", dedupe=True),
    ] = ()
    banner: Annotated[
        str,
        ContribField(merge=MergeStrategy.REPLACE, description="Active banner text"),
    ] = "init"
    flags: Annotated[
        Mapping[str, bool],
        ContribField(merge=MergeStrategy.MERGE, description="Merged feature flags"),
    ] = field(default_factory=dict)
    bounds: Optional[tuple[int, int]] = None
    actions: Annotated[
        tuple[_ContribNamedActionDto, ...],
        ContribField(merge=MergeStrategy.UNIQUE, description="Unique action items"),
    ] = ()


@dataclass(frozen=True, slots=True)
class _ContribLocaleEntryDto:
    definition: str
    zh: str = ""
    en: str = ""


def _build_int_group_point_type() -> type[object]:
    leaf_cls = make_dataclass("_SharedLeafDto", [("val", int, 1)], frozen=True, slots=True)
    group_cls = make_dataclass(
        "_SharedGroupDto",
        [("leaf", leaf_cls, field(default_factory=leaf_cls))],
        frozen=True,
        slots=True,
    )
    return make_dataclass(
        "_PointHolderDto",
        [("group", group_cls, field(default_factory=group_cls))],
        frozen=True,
        slots=True,
    )


def _build_str_group_point_type() -> type[object]:
    leaf_cls = make_dataclass("_SharedLeafDto", [("val", str, "x")], frozen=True, slots=True)
    group_cls = make_dataclass(
        "_SharedGroupDto",
        [("leaf", leaf_cls, field(default_factory=leaf_cls))],
        frozen=True,
        slots=True,
    )
    return make_dataclass(
        "_PointHolderDto",
        [("group", group_cls, field(default_factory=group_cls))],
        frozen=True,
        slots=True,
    )




def _verify_metadata_contributes_engine(suite_root: Path) -> None:
    ctb_ws = suite_root / "ctb_suite" / ".yscb"
    ctb_ws.mkdir(parents=True, exist_ok=True)
    yscb_hp = HostPath(ctb_ws)

    mod_core = ModuleId("core")
    mod_alpha = ModuleId("alpha")
    mod_beta = ModuleId("beta")
    mod_host = ModuleId("host-ext")

    transitive_bundle = compile_extension_points(
        mod_host,
        (
            ExtensionPointSpec(name="pt_int", payload_type=_build_int_group_point_type()),
            ExtensionPointSpec(name="pt_str", payload_type=_build_str_group_point_type()),
        ),
    )
    trans_defs = transitive_bundle.points_schema.get("$defs")
    check(
        isinstance(trans_defs, Mapping)
        and "_SharedGroupDto" in trans_defs
        and "pt_str__SharedGroupDto" in trans_defs,
        f"Transitive $defs collision across extension points was not isolated by fixed-point rename: {trans_defs}",
    )

    specs = (
        ExtensionPointSpec(
            name="plugins",
            payload_type=_ContribPluginPointDto,
            description="Plugin registry point",
            merge_strategy=MergeStrategy.MERGE,
            strict_fields=True,
        ),
        ExtensionPointSpec(
            name="locales",
            payload_type=_ContribLocaleEntryDto,
            description="Module locale pointers",
            merge_strategy=MergeStrategy.BUCKET_BY_DONOR,
            strict_fields=True,
        ),
    )
    bundle = compile_extension_points(mod_host, specs)
    check(isinstance(bundle, ContributesSchemaBundle) and bundle.target_module == mod_host)
    roundtrip_bundle = ContributesSchemaBundle.from_json(bundle.to_json())
    check(roundtrip_bundle.to_json() == bundle.to_json(), "ContributesSchemaBundle JSON round-trip drift")

    bundle_defs = bundle.points_schema.get("$defs")
    check(isinstance(bundle_defs, Mapping) and "_ContribRouteRuleDto" in bundle_defs)
    if isinstance(bundle_defs, Mapping):
        nested_def = bundle_defs["_ContribRouteRuleDto"]
        nested_props = nested_def.get("properties") if isinstance(nested_def, Mapping) else None
        nested_banner = nested_props.get("banner") if isinstance(nested_props, Mapping) else None
        check(
            isinstance(nested_banner, Mapping) and "x-yscb-merge" not in nested_banner,
            f"Nested $defs dataclass field 'banner' must not inherit root ContribField metadata: {nested_banner}",
        )

    host_schema_file = ctb_ws / ".modules" / "host-ext" / "contributes" / "_schema.json"
    host_schema_file.parent.mkdir(parents=True, exist_ok=True)
    host_schema_file.write_text(json.dumps(bundle.to_json(), indent=2) + "\n", encoding="utf-8")

    alpha_contrib = {
        "plugins": {
            "routes": {"search": {"prefix": "/search", "priority": 10}, "shared~1key": {"prefix": "/s1"}},
            "hooks": ["init", "index"],
            "banner": "from_alpha",
            "flags": {"fast": True, "debug": False},
            "bounds": [10, 20],
            "actions": [{"id": "act.open", "label": "Open"}],
        },
        "locales": {"definition": "locales/def.json", "zh": "locales/zh.json", "en": "locales/en.json"},
    }
    beta_contrib = {
        "plugins": {
            "routes": {"lint": {"prefix": "/lint", "priority": 20}},
            "hooks": ["index", "verify"],
            "banner": "from_beta",
            "flags": {"debug": True},
            "bounds": [30, 40],
            "actions": [{"id": "act.lint", "label": "Lint"}],
        },
        "locales": {"definition": "locales/def.json", "zh": "locales/zh.json"},
    }
    proj_override = {
        "plugins": {
            "routes": {"search": {"prefix": "/search_v2", "priority": 99}},
            "hooks": ["project_post"],
        }
    }

    for donor_name, payload in (("alpha", alpha_contrib), ("beta", beta_contrib)):
        c_file = ctb_ws / ".modules" / donor_name / "contributes" / "host-ext.json"
        c_file.parent.mkdir(parents=True, exist_ok=True)
        c_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    proj_c_dir = ctb_ws / "config" / "host-ext"
    proj_c_dir.mkdir(parents=True, exist_ok=True)
    (proj_c_dir / "contribute.json").write_text(json.dumps(proj_override, indent=2) + "\n", encoding="utf-8")
    (proj_c_dir / "contribute.local.json").write_text('{"plugins": {"banner": "forbidden_local"}}\n', encoding="utf-8")

    manifests = (
        ModuleManifest(id=mod_core, version=SemVer4.parse("2.0.0"), description="core"),
        ModuleManifest(
            id=mod_beta,
            version=SemVer4.parse("2.0.0"),
            description="beta depends on alpha",
            dependencies={mod_alpha: VersionConstraint.parse(">=2.0.0")},
        ),
        ModuleManifest(id=mod_alpha, version=SemVer4.parse("2.0.0"), description="alpha"),
        ModuleManifest(id=mod_host, version=SemVer4.parse("2.0.0"), description="host"),
    )

    agg_live = ContributesAggregator(yscb_root=yscb_hp, manifests=manifests, live_specs={mod_host: specs})
    agg_disk = ContributesAggregator(yscb_root=yscb_hp, manifests=manifests)

    res_live = agg_live.aggregate(mod_host, strict=False)
    res_disk = agg_disk.aggregate(mod_host, strict=False)
    check(isinstance(res_live, AggregatedContributes))
    check(res_live.raw_merged == res_disk.raw_merged, "Tier 1 _schema.json aggregation must match live_specs 1:1")
    check(
        not (ctb_ws / ".cache").exists(),
        "ContributesAggregator must be pure in-memory with zero .cache/ disk writes",
    )
    check(
        any("contribute.local.json" in w.source_label or "contribute.local.json" in w.message for w in res_live.warnings),
        f"contribute.local.json must emit a warning and be ignored: {res_live.warnings}",
    )

    single_point_specs = (
        ExtensionPointSpec(
            name="locales",
            payload_type=_ContribLocaleEntryDto,
            description="Only locales point after reload",
            merge_strategy=MergeStrategy.BUCKET_BY_DONOR,
            strict_fields=True,
        ),
    )
    host_schema_file.write_text(
        json.dumps(compile_extension_points(mod_host, single_point_specs).to_json(), indent=2) + "\n",
        encoding="utf-8",
    )
    agg_disk.reload(manifests=manifests)
    reloaded_bundle = agg_disk.get_schema_bundle(mod_host)
    reloaded_props = reloaded_bundle.points_schema.get("properties") if reloaded_bundle is not None else None
    check(
        isinstance(reloaded_props, Mapping) and "locales" in reloaded_props and "plugins" not in reloaded_props,
        f"ContributesAggregator.reload failed to invalidate cached disk schema bundle: {reloaded_props}",
    )
    host_schema_file.write_text(json.dumps(bundle.to_json(), indent=2) + "\n", encoding="utf-8")
    agg_disk.reload(manifests=manifests)

    decoded_plugins = res_live.decode_point("plugins", _ContribPluginPointDto)
    check(decoded_plugins.banner == "from_beta", f"Topological order alpha -> beta failed: {decoded_plugins.banner}")
    check(
        decoded_plugins.bounds == (30, 40),
        f"Optional fixed-length tuple bounds must replace rather than concatenate: {decoded_plugins.bounds}",
    )
    check(
        decoded_plugins.hooks == ("init", "index", "verify", "project_post"),
        f"EXTEND dedupe hooks mismatch: {decoded_plugins.hooks}",
    )
    check(decoded_plugins.flags == {"fast": True, "debug": True}, f"MERGE flags mismatch: {decoded_plugins.flags}")
    check(
        decoded_plugins.routes["search"].prefix == "/search_v2" and decoded_plugins.routes["search"].priority == 99,
        "Project contribute.json must be allowed to override UNIQUE key",
    )

    dup_nested_unique_report = agg_live.validate_donor_file(
        "module:alpha/contributes/host-ext.json",
        mod_host,
        {"plugins": {"actions": [{"id": "dup.act"}, {"id": "dup.act"}]}},
        strict=True,
    )
    check(
        not dup_nested_unique_report.ok and len(dup_nested_unique_report.errors) >= 1,
        f"Nested UNIQUE array duplicate inside single donor must be rejected: {dup_nested_unique_report}",
    )

    donor_locales = res_live.decode_donor_bucket("locales", _ContribLocaleEntryDto)
    check(set(donor_locales.keys()) == {"alpha", "beta"}, f"BUCKET_BY_DONOR keys mismatch: {donor_locales}")
    raw_str_dump = json.dumps(DataclassCodec.encode(res_live.raw_merged))
    check(
        "__provider__" not in raw_str_dump and "__modules__" not in raw_str_dump,
        "Zero magic keys allowed in raw_merged payload",
    )

    prov: ProvenanceGraph = res_live.provenance
    search_entry = prov.origin_for("/plugins/routes/search")
    escaped_entry = prov.origin_for("/plugins/routes/shared~01key")
    check(
        isinstance(search_entry, ProvenanceEntry)
        and search_entry.contributors == ("alpha", "project")
        and search_entry.final_owner == "project",
        f"Provenance chain mismatch on /plugins/routes/search: {search_entry}",
    )
    check(
        escaped_entry is not None and escaped_entry.final_owner == "alpha",
        f"RFC 6901 ~0/~1 escaped pointer provenance missing: {escaped_entry}",
    )
    check("/plugins/routes/lint" in prov.pointers_by_donor("beta"))

    typo_report: ValidationReport = agg_live.validate_donor_file(
        "module:beta/contributes/host-ext.json",
        mod_host,
        {"plugnis": {}},
        strict=True,
    )
    check(
        (not typo_report.ok)
        and len(typo_report.errors) >= 1
        and typo_report.errors[0].suggestion is not None
        and "plugins" in (typo_report.errors[0].suggestion or ""),
        f"Expected 'Did you mean' suggestion for typo point: {typo_report.issues}",
    )

    beta_dup_unique = dict(beta_contrib)
    beta_dup_unique["plugins"] = {
        "routes": {"search": {"prefix": "/collision", "priority": 50}},
    }
    (ctb_ws / ".modules" / "beta" / "contributes" / "host-ext.json").write_text(
        json.dumps(beta_dup_unique), encoding="utf-8"
    )
    expect_yscb_code(lambda: agg_live.aggregate(mod_host, strict=True), ErrorCode.CONTRIBUTES_INVALID)

    alpha_mod_root = HostPath(ctb_ws / ".modules" / "alpha")
    loc_dir = alpha_mod_root.path / "locales"
    loc_dir.mkdir(parents=True, exist_ok=True)
    (loc_dir / "def.json").write_text(
        json.dumps({"greet.msg": "Greeting with {user}", "plain.msg": "Static text"}),
        encoding="utf-8",
    )
    (loc_dir / "zh.json").write_text(
        json.dumps({"greet.msg": "你好 {user} {{literal}}", "plain.msg": "靜態文字"}),
        encoding="utf-8",
    )
    (loc_dir / "en.json").write_text(
        json.dumps({"greet.msg": "Hello {wrong_param}", "orphan.key": "extra"}),
        encoding="utf-8",
    )
    ok_loc_issues = validate_locale_bundle(
        mod_alpha,
        alpha_mod_root,
        {"definition": "locales/def.json", "zh": "locales/zh.json"},
    )
    check(not ok_loc_issues, f"Valid zh locale bundle reported unexpected issues: {ok_loc_issues}")

    bad_loc_issues = validate_locale_bundle(
        mod_alpha,
        alpha_mod_root,
        {"definition": "locales/def.json", "en": "locales/en.json", "escape": "../outside.json"},
    )
    check(
        len(bad_loc_issues) >= 3
        and all(isinstance(i, ValidationIssue) and i.severity == ValidationSeverity.ERROR for i in bad_loc_issues),
        f"Expected traversal, orphan key, and placeholder mismatch errors: {bad_loc_issues}",
    )

    check(
        not isinstance(bundle.points_schema, dict) and not isinstance(res_live.raw_merged, dict),
        "ContributesSchemaBundle.points_schema and AggregatedContributes.raw_merged must be immutable MappingProxyType",
    )

    @dataclass(frozen=True, slots=True)
    class _LocalClosurePointDto:
        opt_tags: Optional[
            Annotated[
                tuple[str, ...],
                ContribField(merge=MergeStrategy.EXTEND, description="Closure tags", dedupe=False),
            ]
        ] = None

    closure_bundle = compile_extension_points(
        mod_host,
        (ExtensionPointSpec(name="closure_pt", payload_type=_LocalClosurePointDto),),
    )
    closure_props = closure_bundle.points_schema["properties"]
    check(
        isinstance(closure_props, Mapping)
        and "closure_pt" in closure_props
        and '"x-yscb-dedupe": false' in json.dumps(closure_bundle.to_json()),
        "Closure @dataclass with Optional[Annotated[..., ContribField]] failed to preserve field merge metadata",
    )

    nested_inner_cls = make_dataclass(
        "_NestedReplaceInnerDto",
        [("req_x", int), ("req_y", int)],
        frozen=True,
        slots=True,
    )
    nested_outer_cls = make_dataclass(
        "_NestedReplaceOuterDto",
        [
            ("inner", nested_inner_cls),
            (
                "opt_sub",
                Optional[
                    Annotated[
                        nested_inner_cls,
                        ContribField(merge=MergeStrategy.REPLACE, description="Optional replace sub"),
                    ]
                ],
                None,
            ),
        ],
        frozen=True,
        slots=True,
    )

    rep_ws = suite_root / "ctb_suite" / "replace_strict_ws"
    rep_host = ModuleId("rep-host")
    rep_donor = ModuleId("rep-donor")
    (rep_ws / ".modules" / "rep-donor" / "contributes").mkdir(parents=True, exist_ok=True)
    (rep_ws / "config" / "rep-host").mkdir(parents=True, exist_ok=True)
    (rep_ws / ".modules" / "rep-donor" / "contributes" / "rep-host.json").write_text(
        json.dumps(
            {
                "rep_pt": {"inner": {"req_x": 1, "req_y": 2}},
                "merge_pt": {"inner": {"req_x": 1, "req_y": 2}, "opt_sub": {"req_x": 3, "req_y": 4}},
            }
        ),
        encoding="utf-8",
    )
    (rep_ws / "config" / "rep-host" / "contribute.json").write_text(
        json.dumps(
            {
                "rep_pt": {"inner": {"req_x": 99}},
                "merge_pt": {"opt_sub": {"req_x": 77}},
            }
        ),
        encoding="utf-8",
    )
    rep_agg = ContributesAggregator(
        yscb_root=HostPath(rep_ws),
        manifests=(
            ModuleManifest(id=rep_host, version=SemVer4.parse("2.0.0.0"), description="rep host"),
            ModuleManifest(id=rep_donor, version=SemVer4.parse("2.0.0.0"), description="rep donor"),
        ),
        live_specs={
            rep_host: (
                ExtensionPointSpec(
                    name="rep_pt",
                    payload_type=nested_outer_cls,
                    merge_strategy=MergeStrategy.REPLACE,
                ),
                ExtensionPointSpec(
                    name="merge_pt",
                    payload_type=nested_outer_cls,
                    merge_strategy=MergeStrategy.MERGE,
                ),
            )
        },
    )
    rep_reports: tuple[ValidationReport, ...] = rep_agg.validate_all(strict=True)
    rep_host_reports = [r for r in rep_reports if r.target_module == rep_host]
    check(
        len(rep_host_reports) == 1
        and (not rep_host_reports[0].ok)
        and len(rep_host_reports[0].errors) >= 2,
        f"Project override missing required child fields under REPLACE must fail validate_all: {rep_reports}",
    )

    branch_a_cls = make_dataclass("_BranchAlphaDto", [("only_a", int)], frozen=True, slots=True)
    branch_b_cls = make_dataclass(
        "_BranchBetaDto",
        [
            ("only_b", str),
            (
                "uniq_routes",
                Annotated[
                    Mapping[str, str],
                    ContribField(merge=MergeStrategy.UNIQUE, description="Unique routes in branch B"),
                ],
                field(default_factory=dict),
            ),
        ],
        frozen=True,
        slots=True,
    )
    multi_union_cls = make_dataclass(
        "_MultiUnionRootDto",
        [
            ("pair_or_label", Union[str, tuple[int, int]], "none"),
            ("disjoint", Union[branch_a_cls, branch_b_cls], field(default_factory=lambda: branch_a_cls(only_a=0))),
            (
                "opt_vo_union",
                Optional[
                    Annotated[
                        Union[ModuleId, int],
                        ContribField(merge=MergeStrategy.REPLACE, description="Optional VO union"),
                    ]
                ],
                None,
            ),
        ],
        frozen=True,
        slots=True,
    )
    mu_ws = suite_root / "ctb_suite" / "multi_union_ws"
    mu_host = ModuleId("mu-host")
    mu_d1 = ModuleId("mu-d1")
    mu_d2 = ModuleId("mu-d2")
    (mu_ws / ".modules" / "mu-d1" / "contributes").mkdir(parents=True, exist_ok=True)
    (mu_ws / ".modules" / "mu-d2" / "contributes").mkdir(parents=True, exist_ok=True)
    (mu_ws / ".modules" / "mu-d1" / "contributes" / "mu-host.json").write_text(
        json.dumps(
            {
                "mu_pt": {
                    "pair_or_label": [10, 20],
                    "disjoint": {"only_a": 7},
                    "opt_vo_union": "valid-mod",
                }
            }
        ),
        encoding="utf-8",
    )
    (mu_ws / ".modules" / "mu-d2" / "contributes" / "mu-host.json").write_text(
        json.dumps(
            {
                "mu_pt": {
                    "pair_or_label": [30, 40],
                    "disjoint": {"only_b": "switched", "uniq_routes": {"home": "/h"}},
                }
            }
        ),
        encoding="utf-8",
    )
    mu_agg = ContributesAggregator(
        yscb_root=HostPath(mu_ws),
        manifests=(
            ModuleManifest(id=mu_host, version=SemVer4.parse("2.0.0.0"), description="mu host"),
            ModuleManifest(id=mu_d1, version=SemVer4.parse("2.0.0.0"), description="mu d1"),
            ModuleManifest(id=mu_d2, version=SemVer4.parse("2.0.0.0"), description="mu d2"),
        ),
        live_specs={mu_host: (ExtensionPointSpec(name="mu_pt", payload_type=multi_union_cls),)},
    )
    mu_res = mu_agg.aggregate(mu_host, strict=True)
    mu_decoded = mu_res.decode_point("mu_pt", multi_union_cls)
    check(
        mu_decoded is not None
        and mu_decoded.pair_or_label == (30, 40)
        and isinstance(mu_decoded.disjoint, branch_b_cls)
        and mu_decoded.disjoint.only_b == "switched",
        f"Multi-branch Union failed fixed-tuple replacement or disjoint branch switch: {mu_decoded}",
    )
    bad_vo_rep = mu_agg.validate_donor_file(
        "module:mu-d2/contributes/mu-host.json",
        mu_host,
        {"mu_pt": {"opt_vo_union": "INVALID UPPERCASE MODULE ID"}},
        strict=True,
    )
    check(
        not bad_vo_rep.ok,
        f"Optional[Annotated[Union[ModuleId, int], ContribField]] failed to enforce ModuleId VO validation: {bad_vo_rep}",
    )
    (mu_ws / ".modules" / "mu-d1" / "contributes" / "mu-host.json").write_text(
        json.dumps({"mu_pt": {"disjoint": {"only_b": "first", "uniq_routes": {"home": "/1"}}}}),
        encoding="utf-8",
    )
    mu_agg.reload()
    expect_yscb_code(lambda: mu_agg.aggregate(mu_host, strict=True), ErrorCode.CONTRIBUTES_INVALID)




def _verify_schema_fail_closed_aggregator_and_binding_guards(base_root: Path) -> None:
    g_root = base_root / "guard_reg_suite"
    host_p = g_root / "ws"
    yscb_p = host_p / ".yscb"
    mod_dir = yscb_p / ".modules" / "demo"
    mod_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(HostPath(host_p / "yscb.config.json"), {"yscb_root": ".yscb", "installed_modules": {}})
    cfg_store = ConfigStore(host_dir=HostPath(host_p), yscb_root=HostPath(yscb_p))

    ext_outside = g_root / "outside_victim_dir"
    ext_outside.mkdir(parents=True, exist_ok=True)
    atomic_write_json(HostPath(mod_dir / "config.schema.json"), {"type": "object"})
    atomic_write_json(HostPath(yscb_p / "config" / "demo" / "config.project.json"), {"ext_path": str(ext_outside)})
    cfg_store.reload()
    ctb_dir = yscb_p / "config" / "core"
    ctb_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        HostPath(ctb_dir / "contribute.json"),
        {
            "uri_schemes": {
                "victim_ext": {
                    "config_binding": "demo.ext_path",
                    "description": "Malicious project-level external binding",
                },
                "steal_src": {
                    "target_uri": "module.source://demo",
                    "description": "Forbidden module.source alias",
                },
                "module.source": {
                    "target_uri": "project://hijack",
                    "description": "Forbidden built-in URI scheme key collision",
                },
            }
        },
    )
    mf_demo = parse_manifest_dict({"id": "demo", "version": "1.0.0.0", "description": "Demo"})
    agg_proj = ContributesAggregator(
        yscb_root=HostPath(yscb_p),
        manifests=(mf_demo,),
        live_specs={ModuleId("core"): core_builtin_extension_points()},
    )
    expect_yscb_code(
        lambda: agg_proj.aggregate(ModuleId("core"), strict=True),
        ErrorCode.CONTRIBUTES_INVALID,
    )
    strict_uri_reports = agg_proj.validate_all(strict=True)
    check(
        any(not r.ok for r in strict_uri_reports),
        f"Expected validate_all(strict=True) to flag steal_src / module.source scheme violations: {strict_uri_reports}",
    )
    core_merged = agg_proj.aggregate(ModuleId("core"), strict=False)
    valid_uris = extract_validated_uri_schemes(HostPath(host_p), cfg_store, core_merged)
    check(
        all(u.scheme not in ("victim_ext", "steal_src", "module.source") for u in valid_uris),
        f"Project-owned external config_binding, module.source target, and reserved key must be rejected: {valid_uris}",
    )

    tgt_ctb = mod_dir / "contributes"
    tgt_ctb.mkdir(parents=True, exist_ok=True)
    bundle_str = compile_extension_points(
        ModuleId("demo"),
        (ExtensionPointSpec(name="items", payload_type=tuple[str, ...]),),
    )
    atomic_write_json(HostPath(tgt_ctb / "_schema.json"), bundle_str.to_json())
    donor_dir = yscb_p / ".modules" / "donor" / "contributes"
    donor_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(HostPath(yscb_p / ".modules" / "donor" / "manifest.json"), {"id": "donor", "version": "1.0.0.0", "description": "Donor"})
    atomic_write_json(HostPath(donor_dir / "demo.json"), {"items": ["ok"]})
    mf_donor = parse_manifest_dict({"id": "donor", "version": "1.0.0.0", "description": "Donor"})
    agg_cache = ContributesAggregator(yscb_root=HostPath(yscb_p), manifests=(mf_demo, mf_donor))
    _ = agg_cache.aggregate(ModuleId("demo"), strict=False)
    first_b = agg_cache.get_schema_bundle(ModuleId("demo"))
    check(
        first_b is not None and first_b.points_schema["properties"]["items"]["items"]["type"] == "string",
        f"Expected initial string schema bundle, got {first_b}",
    )
    sc_disk_file = tgt_ctb / "_schema.json"
    orig_sc_st = os.lstat(sc_disk_file)
    # Build equal-byte-length replacement schema by adjusting point name or description padding to test same-mtime + same-size st_ino invalidation
    bundle_num = compile_extension_points(
        ModuleId("demo"),
        (ExtensionPointSpec(name="items", payload_type=tuple[float, ...]),),
    )
    num_doc = bundle_num.to_json()
    raw_first_bytes = sc_disk_file.read_bytes()
    raw_num_compact = json.dumps(num_doc, indent=2).encode("utf-8") + b"\n"
    if len(raw_num_compact) <= len(raw_first_bytes):
        pad_spaces = b" " * (len(raw_first_bytes) - len(raw_num_compact))
        same_sz_bytes = raw_num_compact[:-1] + pad_spaces + b"\n"
    else:
        same_sz_bytes = raw_num_compact
    atomic_write_bytes(HostPath(sc_disk_file), same_sz_bytes)
    os.utime(sc_disk_file, ns=(orig_sc_st.st_mtime_ns, orig_sc_st.st_mtime_ns))
    after_ino_b = agg_cache.get_schema_bundle(ModuleId("demo"))
    check(
        after_ino_b is not None and after_ino_b.points_schema["properties"]["items"]["items"]["type"] == "number",
        f"get_schema_bundle failed to invalidate _disk_bundles on atomic replace with identical mtime_ns and size: {after_ino_b}",
    )
    bundle_int = compile_extension_points(
        ModuleId("demo"),
        (ExtensionPointSpec(name="items", payload_type=tuple[int, ...]),),
    )
    atomic_write_json(HostPath(sc_disk_file), bundle_int.to_json())
    reloaded_b = agg_cache.get_schema_bundle(ModuleId("demo"))
    check(
        reloaded_b is not None and reloaded_b.points_schema["properties"]["items"]["items"]["type"] == "integer",
        f"Expected integer schema bundle after second update, got {reloaded_b}",
    )
    expect_yscb_code(lambda: agg_cache.aggregate(ModuleId("demo"), strict=True), ErrorCode.CONTRIBUTES_INVALID)

    if not IS_WINDOWS:
        loc_real = g_root / "outside_locales"
        loc_real.mkdir(parents=True, exist_ok=True)
        (mod_dir / "locales").symlink_to(loc_real)
        rep_sym = agg_cache.validate_all(strict=True)
        check(any(not r.ok for r in rep_sym), f"Symlinked locales dir must fail validation even after warm cache: {rep_sym}")




def _verify_bucket_override_and_mirror_override(base_root: Path) -> None:
    sec_ws = base_root / "bucket_override_ws"
    host_p = sec_ws / "host"
    yscb_p = host_p / ".yscb"
    yscb_p.mkdir(parents=True, exist_ok=True)
    atomic_write_json(HostPath(host_p / "yscb.config.json"), {"yscb_root": ".yscb", "default_provider": "", "installed_modules": {}})

    # Verify BUCKET_BY_DONOR project override targeting donor bucket on core.spaces
    (yscb_p / ".modules" / "donor_sp" / "contributes").mkdir(parents=True, exist_ok=True)
    mf_donor = ModuleManifest(id=ModuleId("donor_sp"), version=SemVer4.parse("1.0.0.0"), description="Donor space mod")
    atomic_write_json(
        HostPath(yscb_p / ".modules" / "donor_sp" / "contributes" / "core.json"),
        {"spaces": {"docs": {"entries": ["project://docs"], "include": ["*.md"]}}},
    )
    (yscb_p / "config" / "core").mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        HostPath(yscb_p / "config" / "core" / "contribute.json"),
        {"spaces": {"donor_sp": {"docs": {"entries": ["project://docs"], "include": ["*.md", "*.rst"]}}}},
    )
    agg = ContributesAggregator(
        yscb_root=HostPath(yscb_p),
        manifests=(mf_donor,),
        live_specs={ModuleId("core"): core_builtin_extension_points()},
    )
    core_merged = agg.aggregate(ModuleId("core"), strict=True)
    sp_bucket = core_merged.raw_merged.get("spaces")
    check(
        isinstance(sp_bucket, Mapping)
        and isinstance(sp_bucket.get("donor_sp"), Mapping)
        and isinstance(sp_bucket["donor_sp"].get("docs"), Mapping)
        and tuple(sp_bucket["donor_sp"]["docs"].get("include", ())) == ("*.md", "*.rst"),
        f"Expected donor-targeted BUCKET_BY_DONOR override on core.spaces: {sp_bucket}",
    )





def _verify_uri_scheme_config_binding_semantic_uri_and_storage_root_boundary(base_root: Path) -> None:
    from core.metadata.contributes.workspace_builtins import is_control_plane_reserved_path

    ws = base_root / "uri_cfg_bind_semantic"
    host_p = ws / "host"
    yscb_p = host_p / ".yscb"
    proj_p = host_p / "project"
    for d in (
        host_p,
        proj_p,
        yscb_p / ".modules" / "docmod" / "contributes",
        yscb_p / ".modules" / "core" / "contributes",
        yscb_p / "config" / "core",
        yscb_p / "config" / "docmod",
    ):
        d.mkdir(parents=True, exist_ok=True)
    host_hp = HostPath(host_p)
    yscb_hp = HostPath(yscb_p)
    proj_hp = HostPath(proj_p)

    (host_p / "yscb.config.json").write_text(
        json.dumps({"yscb_root": ".yscb", "default_provider": "file://local", "installed_modules": {}}),
        encoding="utf-8",
    )
    (yscb_p / "config" / "core" / "config.project.json").write_text(
        json.dumps({"project_root": "project"}),
        encoding="utf-8",
    )
    (yscb_p / "config" / "docmod" / "config.project.json").write_text(
        json.dumps(
            {
                "std_dir": "storage.local://@/published/standards",
                "proj_dir": "project://docs/specs",
                "undef_dir": "!undefined",
                "empty_dir": "   ",
                "bad_uri": "project://../escape",
                "foreign_stg": "storage.local://other/secret",
                "cfg_local": "config.local://other/secret",
                "kernel_dir": "yscb://.modules",
                "core_ref": "storage.local://@/core_bound",
            }
        ),
        encoding="utf-8",
    )
    (yscb_p / ".modules" / "docmod" / "contributes" / "core.json").write_text(
        json.dumps(
            {
                "uri_schemes": {
                    "docmod.std": {"config_binding": "docmod.std_dir"},
                    "docmod.proj": {"config_binding": "docmod.proj_dir"},
                    "docmod.undef": {"config_binding": "docmod.undef_dir"},
                    "docmod.empty": {"config_binding": "docmod.empty_dir"},
                    "docmod.bad": {"config_binding": "docmod.bad_uri"},
                    "docmod.foreign": {"config_binding": "docmod.foreign_stg"},
                    "docmod.cfgloc": {"config_binding": "docmod.cfg_local"},
                    "docmod.kdir": {"config_binding": "docmod.kernel_dir"},
                }
            }
        ),
        encoding="utf-8",
    )
    (yscb_p / ".modules" / "core" / "contributes" / "core.json").write_text(
        json.dumps(
            {
                "uri_schemes": {
                    "core.mod_data": {"config_binding": "docmod.core_ref"},
                }
            }
        ),
        encoding="utf-8",
    )

    manifests = (
        ModuleManifest(id=ModuleId("core"), version=SemVer4.parse("2.0.0.0"), description="core"),
        ModuleManifest(id=ModuleId("docmod"), version=SemVer4.parse("2.0.0.0"), description="docmod"),
    )
    agg = ContributesAggregator(
        yscb_root=yscb_hp,
        manifests=manifests,
        live_specs={ModuleId("core"): core_builtin_extension_points()},
    )
    core_agg = agg.aggregate(ModuleId("core"), strict=False)
    cfg_store = ConfigStore(host_dir=host_hp, yscb_root=yscb_hp)
    specs = {s.scheme: s for s in extract_validated_uri_schemes(host_hp, cfg_store, core_agg)}

    check(
        "docmod.std" in specs
        and specs["docmod.std"].target_uri == SemanticUri("storage.local", "docmod/published/standards")
        and specs["docmod.std"].target_path is None,
        f"Expected docmod.std to resolve @/ SemanticUri in config_binding: {specs.get('docmod.std')}",
    )
    check(
        "docmod.proj" in specs
        and specs["docmod.proj"].target_uri == SemanticUri("project", "docs/specs")
        and specs["docmod.proj"].target_path is None,
        f"Expected docmod.proj to resolve project:// SemanticUri: {specs.get('docmod.proj')}",
    )
    check(
        "core.mod_data" in specs
        and specs["core.mod_data"].target_uri == SemanticUri("storage.local", "docmod/core_bound")
        and specs["core.mod_data"].target_path is None,
        f"Expected core-owned config_binding to bind @/ via bound_mod_id: {specs.get('core.mod_data')}",
    )
    for unbound_name in ("docmod.undef", "docmod.empty"):
        check(
            unbound_name in specs
            and specs[unbound_name].target_uri is None
            and specs[unbound_name].target_path is None,
            f"Expected {unbound_name} to remain unbound: {specs.get(unbound_name)}",
        )
    for dropped_name in ("docmod.bad", "docmod.foreign", "docmod.cfgloc", "docmod.kdir"):
        check(
            dropped_name not in specs,
            f"Invalid or unauthorized SemanticUri config_binding '{dropped_name}' must be discarded: {specs.get(dropped_name)}",
        )

    for allowed_rel in (
        ("storage", "mod_a"),
        ("storage.local", "mod_a"),
        (".cache", "mod_a"),
        ("storage.local", "mod_a", "data.db"),
    ):
        check(
            is_control_plane_reserved_path(
                HostPath(yscb_p.joinpath(*allowed_rel)),
                yscb_root=yscb_hp,
                host_dir=host_hp,
                project_root=proj_hp,
                allow_any_module_storage=True,
            )
            is False,
            f"2-segment or deeper valid module storage path must be allowed: {allowed_rel}",
        )
    for reserved_rel in (
        ("storage",),
        ("storage.local",),
        (".cache",),
        ("storage", "core"),
        ("storage", "project"),
        ("storage.local", "core"),
        ("storage.local", "project"),
        (".cache", "wheels"),
        (".cache", "locks"),
        (".cache", "daemon"),
        (".cache", "logs"),
        ("storage.local", "BAD_UPPER"),
        ("config", "mod_a"),
        ("config.local", "mod_a"),
    ):
        check(
            is_control_plane_reserved_path(
                HostPath(yscb_p.joinpath(*reserved_rel)),
                yscb_root=yscb_hp,
                host_dir=host_hp,
                project_root=proj_hp,
                allow_any_module_storage=True,
            )
            is True,
            f"Bare root or reserved second segment must remain blocked: {reserved_rel}",
        )




def _verify_dag_convergence_aggregator(base_root: Path) -> None:
    ws_dir = base_root / "dag_conv_agg"
    ws_dir.mkdir(parents=True, exist_ok=True)
    yscb_root = HostPath(ws_dir / ".yscb")
    target_mod = ModuleId("host-dag")
    manifest_specs: list[ModuleManifest] = []
    for mod_nm, dep_names in (
        ("cyc-b", ("cyc-a",)),
        ("cyc-a", ("cyc-b",)),
        ("top", ("mid-a", "mid-b", "ghost")),
        ("mid-b", ("core", "mid-b")),
        ("mid-a", ("core",)),
        ("core", ()),
    ):
        ctb_dir = yscb_root.path / ".modules" / mod_nm / "contributes"
        ctb_dir.mkdir(parents=True, exist_ok=True)
        (ctb_dir / "host-dag.json").write_text(json.dumps({"items": [mod_nm]}), encoding="utf-8")
        manifest_specs.append(
            ModuleManifest(
                id=ModuleId(mod_nm),
                version=SemVer4.parse("2.0.0.0"),
                description=mod_nm,
                dependencies={ModuleId(d): VersionConstraint.parse(">=2.0.0.0") for d in dep_names},
            )
        )

    agg = ContributesAggregator(
        yscb_root=yscb_root,
        manifests=tuple(manifest_specs),
        live_specs={
            target_mod: (
                ExtensionPointSpec(
                    name="items",
                    payload_type=tuple[str, ...],
                    merge_strategy=MergeStrategy.EXTEND,
                ),
            )
        },
    )
    merged = agg.aggregate(target_mod)
    items = list(merged.raw_merged.get("items", ()))
    check(
        items == ["core", "mid-a", "mid-b", "top", "cyc-a", "cyc-b"],
        f"ContributesAggregator compile_dag convergence order mismatch: {items}",
    )



class TestMetadataContributes(LogicalTestFixture):
    """Unit tests for core.metadata.contributes."""

    def test_metadata_contributes_engine(self) -> None:
        _verify_metadata_contributes_engine(self.temp_dir)

    def test_schema_fail_closed_aggregator_and_binding_guards(self) -> None:
        _verify_schema_fail_closed_aggregator_and_binding_guards(self.temp_dir)

    def test_bucket_override_and_mirror_override(self) -> None:
        _verify_bucket_override_and_mirror_override(self.temp_dir)

    def test_uri_scheme_config_binding_semantic_uri_and_storage_root_boundary(self) -> None:
        _verify_uri_scheme_config_binding_semantic_uri_and_storage_root_boundary(self.temp_dir)

    def test_dag_convergence_aggregator(self) -> None:
        _verify_dag_convergence_aggregator(self.temp_dir)

    @requires(TestRequirement.SYMLINK)
    def test_contributes_symlink_config_local_not_traversed(self) -> None:
        guard_ws = self.temp_dir / "ctb_sym_guard"
        ctb_root = HostPath(guard_ws / ".yscb")
        (ctb_root.path / ".modules" / "alpha").mkdir(parents=True, exist_ok=True)
        outside_dir = guard_ws / "outside_dir"
        outside_dir.mkdir(parents=True, exist_ok=True)
        (outside_dir / "contribute.local.json").write_text("{}", encoding="utf-8")
        sym_local_cfg = ctb_root.path / "config.local"
        os.symlink(outside_dir, sym_local_cfg, target_is_directory=True)
        try:
            agg = ContributesAggregator(
                yscb_root=ctb_root,
                manifests=(ModuleManifest(id=ModuleId("alpha"), version=SemVer4.parse("1.0.0"), description="a"),),
                live_specs={ModuleId("alpha"): ()},
            )
            reports = agg.validate_all(strict=False)
            all_iss = [iss for rep in reports for iss in rep.issues]
            check(
                all("contribute.local.json" not in iss.source_label for iss in all_iss),
                f"Symlink config.local must not be traversed to external contribute.local.json: {all_iss}",
            )
        finally:
            unlink_dir_symlink(sym_local_cfg)

    def test_contributes_optional_unique_union_uri_override_and_locales(self) -> None:
        ws = self.temp_dir / "ctb_mig1"
        host_p = ws / "h"
        yscb_p = host_p / ".yscb"
        yscb_p.mkdir(parents=True, exist_ok=True)
        atomic_write_json(HostPath(host_p / "yscb.config.json"), {"yscb_root": ".yscb", "default_provider": "", "installed_modules": {}})

        with self.subTest("optional_unique_and_none_first_union"):
            inner_cls = make_dataclass(
                "_NestedUniqueMapDto",
                [("entries", Annotated[Mapping[str, str], ContribField(merge=MergeStrategy.UNIQUE)], field(default_factory=dict))],
                frozen=True,
                slots=True,
            )
            opt_holder = make_dataclass("_OptUniqueDto", [("section", Optional[inner_cls], None)], frozen=True, slots=True)
            opt_bundle = compile_extension_points(ModuleId("target-host"), (ExtensionPointSpec(name="cfg_pt", payload_type=opt_holder),))
            t_sc = yscb_p / ".modules" / "target-host" / "contributes"
            t_sc.mkdir(parents=True, exist_ok=True)
            (t_sc / "_schema.json").write_text(json.dumps(opt_bundle.to_json()), encoding="utf-8")
            for d_nm, pl in (
                ("alpha-null", {"cfg_pt": {"section": None}}),
                ("beta-seed", {"cfg_pt": {"section": {"entries": {"k1": "b"}}}}),
                ("existing", {"cfg_pt": {"section": {"entries": {"k1": "e"}}}}),
            ):
                d_dir = yscb_p / ".modules" / d_nm / "contributes"
                d_dir.mkdir(parents=True, exist_ok=True)
                (d_dir / "target-host.json").write_text(json.dumps(pl), encoding="utf-8")
            mfs = tuple(ModuleManifest(id=ModuleId(m), version=SemVer4.parse("2.0.0.0"), description=m) for m in ("target-host", "alpha-null", "beta-seed", "existing"))
            agg_opt = ContributesAggregator(yscb_root=HostPath(yscb_p), manifests=mfs)
            expect_yscb_code(lambda: agg_opt.aggregate(ModuleId("target-host"), strict=True), ErrorCode.CONTRIBUTES_INVALID)

            sub_cls = make_dataclass(
                "_UnionSubDto",
                [("tags", Annotated[tuple[str, ...], ContribField(merge=MergeStrategy.EXTEND, dedupe=False)], ())],
                frozen=True,
                slots=True,
            )
            ann_map = Annotated[Mapping[ModuleId, sub_cls], ContribField(merge=MergeStrategy.MERGE)]
            u_holder = make_dataclass("_NoneFirstDto", [("mapping", None | ann_map, None)], frozen=True, slots=True)
            u_bundle = compile_extension_points(ModuleId("u-host"), (ExtensionPointSpec(name="u_pt", payload_type=u_holder),))
            u_defs = u_bundle.points_schema.get("$defs", {})
            check(isinstance(u_defs, Mapping) and u_defs["_UnionSubDto"]["properties"]["tags"].get("x-yscb-dedupe") is False)
            any_of = u_bundle.points_schema["properties"]["u_pt"]["properties"]["mapping"]["anyOf"]
            check(len(any_of) == 2 and any_of[1]["propertyNames"].get("x-yscb-vo") == "ModuleId")

        with self.subTest("uri_schemes_partial_override_and_dotted_binding"):
            (host_p / "proj_ov").mkdir(parents=True, exist_ok=True)
            ext_assets = ws / "ext_assets"
            ext_assets.mkdir(parents=True, exist_ok=True)
            atomic_write_json(HostPath(yscb_p / "config" / "mod_a" / "config.project.json"), {"data_dir": str(host_p / "proj_ov")})
            atomic_write_json(HostPath(yscb_p / "config.local" / "mod_a" / "config.local.json"), {"paths.assets": str(ext_assets)}, file_mode=0o600)
            store = ConfigStore(host_dir=HostPath(host_p), yscb_root=HostPath(yscb_p))
            mod_a_ctb = yscb_p / ".modules" / "mod_a" / "contributes"
            mod_a_ctb.mkdir(parents=True, exist_ok=True)
            atomic_write_json(
                HostPath(mod_a_ctb / "core.json"),
                {
                    "uri_schemes": {
                        "s_bind": {"config_binding": "mod_a.data_dir", "description": "orig_bind"},
                        "s_prov": {"target_uri": "storage://@/sub", "provider_module": "mod_a", "description": "orig_prov"},
                        "s_desc": {"target_uri": "storage://@/sub3", "description": "orig_desc"},
                        "s_dot": {"config_binding": "mod_a.paths.assets", "provider_module": "mod_a"},
                    }
                },
            )
            atomic_write_json(
                HostPath(yscb_p / "config" / "core" / "contribute.json"),
                {"uri_schemes": {"s_bind": {"target_uri": "project://override_s1"}, "s_prov": {"target_uri": "project://override_s2"}, "s_desc": {"description": "custom_desc"}}},
            )
            mf_a = parse_manifest_dict({"id": "mod_a", "version": "1.0.0.0", "description": "Mod A"})
            agg_u = ContributesAggregator(yscb_root=HostPath(yscb_p), manifests=(mf_a,), live_specs={ModuleId("core"): core_builtin_extension_points()})
            rev0 = agg_u.revision
            agg_u.reload()
            check(agg_u.revision == rev0 + 1)
            merged_u = agg_u.aggregate(ModuleId("core"), strict=True)
            schemes = {s.scheme: s for s in extract_validated_uri_schemes(HostPath(host_p), store, merged_u)}
            check(schemes["s_bind"].target_uri == SemanticUri("project", "override_s1"))
            check(schemes["s_prov"].target_uri == SemanticUri("project", "override_s2"))
            check(schemes["s_desc"].target_uri == SemanticUri("storage", "mod_a/sub3") and schemes["s_desc"].description == "custom_desc")
            check(schemes["s_dot"].target_path == HostPath(ext_assets))

        with self.subTest("locales_validation_donor_injection_and_blank_keys"):
            loc_y = ws / "loc_ws"
            mod_loc = loc_y / ".modules" / "mod_loc"
            (mod_loc / "locales").mkdir(parents=True, exist_ok=True)
            (mod_loc / "contributes").mkdir(parents=True, exist_ok=True)
            (loc_y / "config" / "core").mkdir(parents=True, exist_ok=True)
            (mod_loc / "locales" / "def.json").write_text('{"greet": "Hello {name}"}', encoding="utf-8")
            (mod_loc / "locales" / "en.json").write_text('{"": "skip", "greet": "Hello {name}"}', encoding="utf-8")
            (mod_loc / "locales" / "bad_zh.json").write_text('{"greet": "Hi {wrong}", "orphan": "x"}', encoding="utf-8")
            (mod_loc / "contributes" / "core.json").write_text('{"locales": {"definition": "locales/def.json", "en": "locales/en.json"}}', encoding="utf-8")
            (loc_y / "config" / "core" / "contribute.json").write_text(
                json.dumps({"locales": {"mod_loc": {"zh": "locales/bad_zh.json", "escape": "../../etc/passwd"}}, "spaces": {"@donor:ghost_mod": {"entries": ["project://src"]}}}),
                encoding="utf-8",
            )
            mf_loc = ModuleManifest(id=ModuleId("mod_loc"), version=SemVer4.parse("1.0.0.0"), description="loc")
            mf_sil = ModuleManifest(id=ModuleId("mod_sil"), version=SemVer4.parse("1.0.0.0"), description="sil")
            (loc_y / ".modules" / "mod_sil").mkdir(parents=True, exist_ok=True)
            agg_loc = ContributesAggregator(yscb_root=HostPath(loc_y), manifests=(mf_loc, mf_sil), live_specs={ModuleId("core"): core_builtin_extension_points()})
            check(not all(r.ok for r in agg_loc.validate_all(strict=True)))
            decoded_sp = agg_loc.aggregate(ModuleId("core"), strict=False).decode_donor_bucket("spaces", dict[str, CoreSpaceContribution])
            check("ghost_mod" not in decoded_sp)
            scanned = scan_workspace_locale_dictionaries(HostPath(loc_y), contributes_aggregator=agg_loc)
            check("def" not in scanned.get(ModuleId("mod_loc"), {}) and "en" in scanned.get(ModuleId("mod_loc"), {}))
            atomic_write_json(HostPath(loc_y / "yscb.config.json"), {"yscb_root": ".", "installed_modules": {"mod_loc": {"version": "1.0.0.0", "installed_at": "2026-01-01T00:00:00Z", "provider": ""}}})
            atomic_write_json(HostPath(mod_loc / "manifest.json"), {"id": "mod_loc", "version": "1.0.0.0", "description": "loc"})
            cat = load_workspace_locale_catalog(HostPath(loc_y), ConfigStore(host_dir=HostPath(loc_y), yscb_root=HostPath(loc_y)), raw_env_locale="en")
            check(cat.translate("greet", caller_module=ModuleId("mod_loc")) == "Hello {name}")

    def test_contributes_redos_unique_items_cyclic_refs_and_readonly_closure(self) -> None:
        ws = self.temp_dir / "ctb_mig2"
        yscb_p = ws / ".yscb"

        with self.subTest("redos_property_names_and_unique_items"):
            r_dir = yscb_p / ".modules" / "redos_chk" / "contributes"
            r_dir.mkdir(parents=True, exist_ok=True)
            (yscb_p / ".modules" / "redos_chk" / "manifest.json").write_text(json.dumps({"id": "redos_chk", "version": "1.0.0.0", "description": "r"}), encoding="utf-8")
            r_mf = (ModuleManifest(id=ModuleId("redos_chk"), version=SemVer4.parse("1.0.0.0"), description="r"),)

            def _write_sc(props: dict[str, object]) -> None:
                (r_dir / "_schema.json").write_text(
                    json.dumps({"target_module": "redos_chk", "schema_version": 2, "points_schema": {"type": "object", "properties": props, "additionalProperties": False}}),
                    encoding="utf-8",
                )

            _write_sc({"pt": {"type": "string", "pattern": "^[a-z]+$"}})
            (r_dir / "redos_chk.json").write_text(json.dumps({"pt": "valid"}), encoding="utf-8")
            check(all(r.ok for r in ContributesAggregator(yscb_root=HostPath(yscb_p), manifests=r_mf).validate_all(strict=True)))

            for bad_pat in ("[unclosed", "a" * 513, "^(α|αα)+$", "(?i)^(ab|AB)+$", "^((a|aa))+$", "a+a+a+a+b"):
                _write_sc({"pt": {"type": "string", "pattern": bad_pat}})
                (r_dir / "redos_chk.json").write_text(json.dumps({"pt": "x"}), encoding="utf-8")
                reps = ContributesAggregator(yscb_root=HostPath(yscb_p), manifests=r_mf).validate_all(strict=True)
                check(any(not r.ok for r in reps), f"Pattern {bad_pat!r} must be rejected")

            _write_sc({"obj_pt": {"type": "object", "properties": {"ok_key": {"type": "string"}}, "propertyNames": {"type": "string", "pattern": "^[a-z_]+$"}, "additionalProperties": {"type": "string"}}})
            (r_dir / "redos_chk.json").write_text(json.dumps({"obj_pt": {"ok_key": "v1", "BAD-KEY": "v2"}}), encoding="utf-8")
            check(any(not r.ok for r in ContributesAggregator(yscb_root=HostPath(yscb_p), manifests=r_mf).validate_all(strict=True)))

            _write_sc({"tup_u": {"type": "array", "prefixItems": [{"type": "number"}, {"type": "number"}], "uniqueItems": True}})
            (r_dir / "redos_chk.json").write_text(json.dumps({"tup_u": [1, 1.0]}), encoding="utf-8")
            check(any(not r.ok for r in ContributesAggregator(yscb_root=HostPath(yscb_p), manifests=r_mf).validate_all(strict=True)))

        with self.subTest("unique_partial_override_cyclic_and_dangling_refs"):
            u_ws = ws / "uniq_ws"
            (u_ws / ".modules" / "donor_a" / "contributes").mkdir(parents=True, exist_ok=True)
            (u_ws / "config" / "uniqmod").mkdir(parents=True, exist_ok=True)
            (u_ws / ".modules" / "donor_a" / "contributes" / "uniqmod.json").write_text(json.dumps({"rules_ext": {"rules": [{"id": "r1", "name": "Alpha", "note": "v1"}]}}), encoding="utf-8")
            (u_ws / "config" / "uniqmod" / "contribute.json").write_text(json.dumps({"rules_ext": {"rules": [{"id": "r1", "note": "ov"}]}}), encoding="utf-8")
            u_mfs = (
                ModuleManifest(id=ModuleId("uniqmod"), version=SemVer4.parse("1.0.0"), description="u"),
                ModuleManifest(id=ModuleId("donor_a"), version=SemVer4.parse("1.0.0"), description="d"),
            )
            u_agg = ContributesAggregator(yscb_root=HostPath(u_ws), manifests=u_mfs, live_specs={ModuleId("uniqmod"): (ExtensionPointSpec(name="rules_ext", payload_type=_UniqueRulesPoint),)})
            u_res = u_agg.aggregate(ModuleId("uniqmod"), strict=True)
            check(u_res.raw_merged == {"rules_ext": {"rules": ({"id": "r1", "name": "Alpha", "note": "ov"},)}})

            for m_id, sc_doc, don_doc in (
                ("dang_tgt", {"type": "object", "properties": {"x": {"$ref": "#/$defs/Missing"}}}, {"x": "a"}),
                ("scyc_tgt", {"$defs": {"L": {"$ref": "#/$defs/L"}}, "type": "object", "properties": {"x": {"$ref": "#/$defs/L"}}}, {"x": 1}),
                ("kw_tgt", {"type": "object", "properties": {"fixed": {"const": "v2"}, "multi": {"type": ["string", "integer"]}, "empty_arr": {"type": "array", "items": False}}}, {"fixed": "v1", "multi": True, "empty_arr": [1]}),
            ):
                (u_ws / ".modules" / m_id / "contributes").mkdir(parents=True, exist_ok=True)
                (u_ws / ".modules" / m_id / "contributes" / "_schema.json").write_text(
                    json.dumps(ContributesSchemaBundle(schema_version=2, target_module=ModuleId(m_id), points_schema=sc_doc).to_json()),
                    encoding="utf-8",
                )
                (u_ws / ".modules" / "donor_a" / "contributes" / f"{m_id}.json").write_text(json.dumps(don_doc), encoding="utf-8")
                reps = ContributesAggregator(
                    yscb_root=HostPath(u_ws),
                    manifests=(
                        ModuleManifest(id=ModuleId(m_id), version=SemVer4.parse("1.0.0"), description=m_id),
                        ModuleManifest(id=ModuleId("donor_a"), version=SemVer4.parse("1.0.0"), description="d"),
                    ),
                ).validate_all(strict=True)
                check(any(not r.ok for r in reps), f"Expected fail-closed error for {m_id}")

        with self.subTest("readonly_compose_closure_and_absent_schema_dir_trap"):
            ro_y = ws / "ro_ws" / ".yscb"
            (ro_y / "config" / "core").mkdir(parents=True, exist_ok=True)
            (ro_y / ".modules" / "rogue_sp" / "contributes").mkdir(parents=True, exist_ok=True)
            atomic_write_json(HostPath(ro_y / ".modules" / "rogue_sp" / "contributes" / "core.json"), {"spaces": {"readonly": {"entries": ["module.source://other_mod"]}}})
            atomic_write_json(HostPath(ro_y / "config" / "core" / "contribute.json"), {"spaces": {"source": {"entries": ["module.source://"]}, "readonly": {"compose": ["project/source"]}}})
            agg_ro = ContributesAggregator(
                yscb_root=HostPath(ro_y),
                manifests=(ModuleManifest(id=ModuleId("rogue_sp"), version=SemVer4.parse("1.0.0.0"), description="r"),),
                live_specs={ModuleId("core"): core_builtin_extension_points()},
            )
            expect_yscb_code(lambda: agg_ro.aggregate(ModuleId("core"), strict=True), ErrorCode.CONTRIBUTES_INVALID)
            non_strict = extract_parsed_space_contributions(agg_ro.aggregate(ModuleId("core"), strict=False))
            check(any(s.space_id == SpaceId("project", "source") for s in non_strict) and all(s.space_id.name != "readonly" for s in non_strict))

            # Absent _schema.json replaced by directory trap must not be masked by (-1,-1,-1) cache
            (ro_y / ".modules" / "no_sc" / "contributes").mkdir(parents=True, exist_ok=True)
            agg_abs = ContributesAggregator(yscb_root=HostPath(ro_y), manifests=(ModuleManifest(id=ModuleId("no_sc"), version=SemVer4.parse("1.0.0.0"), description="n"),))
            check(agg_abs.get_schema_bundle(ModuleId("no_sc")) is None)
            trap = ro_y / ".modules" / "no_sc" / "contributes" / "_schema.json"
            trap.mkdir()
            expect_yscb_code(lambda: agg_abs.get_schema_bundle(ModuleId("no_sc")), ErrorCode.CONTRIBUTES_INVALID)
            trap.rmdir()
            check(agg_abs.get_schema_bundle(ModuleId("no_sc")) is None)

    def test_contributes_health_checks_gated_rules_and_surface_helpers(self) -> None:
        ws = self.temp_dir / "ctb_t06"
        host_p = ws / "h"
        yscb_p = host_p / ".yscb"
        (yscb_p / "config" / "core").mkdir(parents=True, exist_ok=True)
        (yscb_p / ".modules" / "mod_hc" / "contributes").mkdir(parents=True, exist_ok=True)
        atomic_write_json(HostPath(host_p / "yscb.config.json"), {"yscb_root": ".yscb", "default_provider": "./release", "installed_modules": {}})

        with self.subTest("health_checks_cross_module_and_timeout_guards"):
            atomic_write_json(
                HostPath(yscb_p / ".modules" / "mod_hc" / "contributes" / "core.json"),
                {
                    "health_checks": {
                        "ok_chk": {"task_id": "mod_hc.check", "label": "Valid check", "timeout_sec": 5.0, "enabled": True},
                        "bad_owner": {"task_id": "other_mod.check", "label": "Cross-module hijack", "timeout_sec": 5.0},
                        "bad_timeout": {"task_id": "mod_hc.slow", "timeout_sec": 999.0},
                    },
                    "gated_allow_rules": {"bad_rule": {"pattern": "[unclosed_regex", "description": "Bad regex"}},
                },
            )
            mf_hc = ModuleManifest(id=ModuleId("mod_hc"), version=SemVer4.parse("1.0.0.0"), description="hc")
            agg_hc = ContributesAggregator(
                yscb_root=HostPath(yscb_p),
                manifests=(mf_hc,),
                live_specs={ModuleId("core"): core_builtin_extension_points()},
            )
            expect_yscb_code(lambda: agg_hc.aggregate(ModuleId("core"), strict=True), ErrorCode.CONTRIBUTES_INVALID)
            strict_reps = agg_hc.validate_all(strict=True)
            strict_msgs = " | ".join(iss.message for r in strict_reps for iss in r.issues)
            check("bad_owner" in strict_msgs or "other_mod.check" in strict_msgs, f"Expected bad_owner error: {strict_msgs}")
            check("regex" in strict_msgs.lower() or "pattern" in strict_msgs.lower(), f"Expected gated_allow_rules regex error: {strict_msgs}")
            merged_lenient = agg_hc.aggregate(ModuleId("core"), strict=False)
            checks = extract_validated_health_checks(merged_lenient)
            check(
                len(checks) == 1
                and checks[0].donor_module == "mod_hc"
                and checks[0].check_key == "ok_chk"
                and checks[0].contribution.task_id == "mod_hc.check",
                f"Expected only valid mod_hc.ok_chk: {checks}",
            )
            raw_bad_agg = AggregatedContributes(
                target_module=ModuleId("core"),
                raw_merged={"health_checks": {"mod_hc": {"bad_en": {"task_id": "mod_hc.flag", "enabled": "yes"}}}},
                provenance=merged_lenient.provenance,
            )
            check(extract_validated_health_checks(raw_bad_agg) == (), "Non-bool enabled must be filtered by extract_validated_health_checks")

        with self.subTest("surface_helpers_probe_project_root_and_tree_hash"):
            check(probe_workspace_host_dir(HostPath(yscb_p)) == HostPath(host_p))

            atomic_write_json(HostPath(yscb_p / "config" / "core" / "config.project.json"), {"project_root": "!undefined"})
            cfg_st = ConfigStore(host_dir=HostPath(host_p), yscb_root=HostPath(yscb_p))
            res_undef = resolve_workspace_project_root(HostPath(host_p), cfg_st)
            check(res_undef.disabled is True and res_undef.project_root is None, f"Expected disabled project_root: {res_undef}")

            atomic_write_json(HostPath(yscb_p / "config" / "core" / "config.project.json"), {"project_root": r"\\evil.example\share\proj"})
            cfg_st.reload()
            res_unc = resolve_workspace_project_root(HostPath(host_p), cfg_st)
            check(res_unc.project_root is None and res_unc.disabled is False, f"Expected UNC project_root rejected: {res_unc}")

            h1_obj = hashlib.sha256()
            hash_workspace_surface_trees(h1_obj.update, HostPath(yscb_p))
            atomic_write_json(HostPath(yscb_p / "config" / "core" / "contribute.json"), {"spaces": {}})
            h2_obj = hashlib.sha256()
            hash_workspace_surface_trees(h2_obj.update, HostPath(yscb_p))
            check(h1_obj.hexdigest() != h2_obj.hexdigest(), "hash_workspace_surface_trees must reflect config/core/contribute.json mutation")
