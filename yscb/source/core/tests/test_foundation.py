"""Unit tests for core.foundation (primitives, value objects, codec, schema, observability, profiler, DAG, health)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import io
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
import tracemalloc
from typing import Annotated, Callable, Generic, Literal, Mapping, Optional, Sequence, TypeVar, Union
import unittest.mock
from unittest import mock

from dev.testing import LogicalTestFixture

from core.foundation import (
    CallCycleError,
    CancellationToken,
    CliRedactionFlagSpec,
    ConditionalValueRedactionRule,
    DaemonLogRecord,
    DailyEventRecord,
    DataclassCodec,
    DeadlineGuard,
    EnvHash,
    ErrorCode,
    ErrorDetail,
    EventCycleError,
    EventId,
    ExecutionTraceRecord,
    FORCE_FLIGHT_LOGS_ENV_KEY,
    FlightLogConfig,
    FlightLogRouter,
    HOST_CONTROL_FILENAMES,
    HOST_DIR_ENV_KEY,
    HealthCheckInput,
    HealthCheckItem,
    HealthCheckResult,
    HostMemorySnapshot,
    HostPath,
    INT64_MAX,
    INT64_MIN,
    IS_WINDOWS,
    JsonObject,
    LocaleCatalog,
    LogLevel,
    LogRecord,
    LogRotator,
    MAX_LOCALE_INTERPOLATION_DEPTH,
    MAX_USER_JSON_DEPTH,
    ManagedProcessTree,
    MemoryTrackingGuard,
    ModuleId,
    NullProfiler,
    PRIVATE_ENV_PREFIX,
    PUBLIC_ENV_ALLOWLIST,
    Profiler,
    ProfilerNodeSnapshot,
    ProfilerRingBuffer,
    ProfilerSession,
    ProgressEvent,
    ROOT_DIR_ENV_KEY,
    SCALAR_VO_TYPES,
    SECRET_FIELD_METADATA_KEY,
    SchemaExporter,
    SemVer4,
    SemanticUri,
    SignalWakeupGuard,
    SnapshotGen,
    SpaceId,
    SpacePath,
    StructuredLogger,
    TEST_SANDBOX_ENV_KEY,
    TOOLCHAIN_ENV_ALLOWLIST,
    TREE_ID_ENV_KEY,
    TYPE_ALIAS_TYPES,
    TaskCancelledException,
    TaskId,
    VersionConstraint,
    WIN_IO_REPARSE_TAG_MOUNT_POINT,
    WIN_IO_REPARSE_TAG_SYMLINK,
    YscbError,
    build_isolated_python_env,
    clamp_positive_sec,
    clone_strict_json_object,
    compile_posix_glob_matcher,
    decode_profiler_snapshot,
    decrement_ref_count,
    detect_host_dialect_from_env,
    extract_toolchain_env,
    get_process_start_tag,
    guard_standard_streams,
    infer_sequence_element_dataclass,
    invoke_observer_safely,
    is_fatal_error_code,
    is_path_symlink_or_reparse,
    is_process_alive,
    is_sensitive_key,
    is_stat_symlink_or_reparse,
    matches_agent_env,
    matches_ci_env,
    normalize_upper_env,
    now_utc_and_epoch_ms,
    read_host_memory_info,
    read_pid_rss_kb,
    read_process_rss_kb,
    read_public_env_value,
    redact_cli_args,
    redact_sensitive_value,
    reject_nonfinite_json_constant,
    render_profiler_tree,
    require_pure_bool,
    require_pure_int,
    resolve_explicit_caller_mode_token,
    safe_exception_summary,
    safe_realpath,
    sanitize_utf8_text,
    secret_field,
    spawn_detached,
    strict_parse_json_object,
    strict_parse_json_value,
    tty_read_stdin_line,
    tty_read_stdin_secret,
    tty_write_stdout,
)
from _paths import CORE_SRC_ROOT
from _unit_helpers import assert_raises_val_error, check, expect_yscb_code, wait_until


@dataclass(frozen=True, slots=True)
class _CodecLeafDto:
    count: int
    ratio: float
    flag: bool
    label: str = "def"


@dataclass(frozen=True, slots=True)
class _UnionLeftDto:
    tag: str
    score: int


@dataclass(frozen=True, slots=True)
class _UnionRightDto:
    tag: str
    note: str


@dataclass(frozen=True, slots=True)
class _CodecCompositeDto:
    title: str
    item: Optional[_CodecLeafDto]
    choice: Union[_UnionLeftDto, _UnionRightDto]
    extras: tuple[_CodecLeafDto, ...] = ()


@dataclass(frozen=True, slots=True)
class _ValueObjectBundleDto:
    version: SemVer4
    constraint: VersionConstraint
    uri: SemanticUri
    space_id: SpaceId
    space_path: SpacePath
    gen: SnapshotGen
    env_hash: EnvHash
    deps: Mapping[ModuleId, VersionConstraint] = field(default_factory=dict)
    space_gens: Mapping[SpaceId, SnapshotGen] = field(default_factory=dict)
    gen_paths: Mapping[SnapshotGen, SpacePath] = field(default_factory=dict)


class _SchemaMergeTag(Enum):
    MERGE = "merge"
    EXTEND = "extend"


@dataclass(frozen=True, slots=True)
class _SchemaFieldMeta:
    description: str = ""
    merge: Optional[_SchemaMergeTag] = None


@dataclass(frozen=True, slots=True)
class _SchemaTreeNodeDto:
    name: Annotated[str, "Node display name"]
    level: LogLevel = LogLevel.INFO
    uri: Optional[SemanticUri] = None
    gen: SnapshotGen = SnapshotGen(0)
    children: Annotated[
        tuple[_SchemaTreeNodeDto, ...],
        _SchemaFieldMeta(description="Child tree nodes", merge=_SchemaMergeTag.EXTEND),
    ] = ()
    next_peer: Optional[_SchemaTreeNodeDto] = None


_SchemaItemT = TypeVar("_SchemaItemT")


@dataclass(frozen=True, slots=True)
class _SchemaGenBoxDto(Generic[_SchemaItemT]):
    payload: _SchemaItemT


@dataclass(frozen=True, slots=True)
class _SchemaRootEnvelopeDto:
    module_id: ModuleId
    version: SemVer4
    env_hash: EnvHash
    space: SpaceId
    root_node: _SchemaTreeNodeDto
    optional_leaf: Optional[_CodecLeafDto] = None


class _MemoryStructuredLogger:
    def __init__(self, name: str, rotator: LogRotator) -> None:
        self.records: list[LogRecord] = []
        self._name = name
        self._rotator = rotator

    def log(self, level: LogLevel, message: str, *, fields: Optional[JsonObject] = None) -> None:
        rec = LogRecord(
            ts_utc="2026-11-22T00:00:00Z",
            level=level,
            logger_name=self._name,
            message=message,
            fields=fields if fields is not None else {},
        )
        self.records.append(rec)
        self._rotator.append_jsonl(DataclassCodec.encode_object(rec))

    def debug(self, message: str, *, fields: Optional[JsonObject] = None) -> None:
        self.log(LogLevel.DEBUG, message, fields=fields)

    def info(self, message: str, *, fields: Optional[JsonObject] = None) -> None:
        self.log(LogLevel.INFO, message, fields=fields)

    def warning(self, message: str, *, fields: Optional[JsonObject] = None) -> None:
        self.log(LogLevel.WARNING, message, fields=fields)

    def error(self, message: str, *, fields: Optional[JsonObject] = None) -> None:
        self.log(LogLevel.ERROR, message, fields=fields)


class _ToxicStrError(RuntimeError):
    def __str__(self) -> str:
        raise RuntimeError("toxic __str__ failure")


def _expect_codec_or_val_err(fn: Callable[[], object]) -> None:
    try:
        fn()
    except (YscbError, ValueError) as exc:
        if isinstance(exc, YscbError):
            check(exc.detail.code == ErrorCode.CODEC_VALIDATION_FAILED, f"Unexpected YscbError code: {exc.detail.code}")
        return
    raise AssertionError("Expected YscbError(CODEC_VALIDATION_FAILED) or ValueError")


def _sample_mapper(items: Sequence[_CodecLeafDto]) -> Optional[_CodecLeafDto]:
    return items[0] if items else None


def _unresolved_mapper_base(items: object) -> None:
    _ = items


def _build_nested_dict(depth: int) -> dict[str, object]:
    cur: dict[str, object] = {"leaf": 1}
    for _ in range(depth):
        cur = {"n": cur}
    return cur


def _verify_codec_contracts() -> None:
    sample = _CodecCompositeDto(
        title="alpha",
        item=_CodecLeafDto(count=42, ratio=1.5, flag=True, label="x"),
        choice=_UnionLeftDto(tag="left", score=99),
        extras=(_CodecLeafDto(count=-7, ratio=0.25, flag=False),),
    )
    raw = DataclassCodec.encode(sample)
    typed_raw = DataclassCodec.encode_typed(_CodecCompositeDto, sample)
    env = DataclassCodec.encode_envelope(sample)
    check(raw == typed_raw, "encode and encode_typed mismatch")
    check(DataclassCodec.decode_envelope(_CodecCompositeDto, env) == sample, "decode_envelope round-trip mismatch")
    check(DataclassCodec.decode(_CodecCompositeDto, raw) == sample, "decode round-trip mismatch")

    right_raw = DataclassCodec.encode(
        _CodecCompositeDto(
            title="beta",
            item=None,
            choice=_UnionRightDto(tag="right", note="ok"),
        )
    )
    decoded_right = DataclassCodec.decode(_CodecCompositeDto, right_raw)
    check(isinstance(decoded_right, _CodecCompositeDto), "Expected _CodecCompositeDto")
    check(decoded_right.item is None and isinstance(decoded_right.choice, _UnionRightDto), "Optional/Union decode mismatch")

    _expect_codec_or_val_err(
        lambda: DataclassCodec.decode(
            _CodecLeafDto, {"count": True, "ratio": 1.0, "flag": False, "label": "bad_bool"}
        )
    )
    _expect_codec_or_val_err(lambda: require_pure_int(True, "flag_as_int"))
    _expect_codec_or_val_err(lambda: require_pure_bool(1, "int_as_bool"))
    for bad_num in (math.nan, math.inf, -math.inf):
        _expect_codec_or_val_err(
            lambda v=bad_num: DataclassCodec.encode(_CodecLeafDto(count=1, ratio=v, flag=False))
        )
    _expect_codec_or_val_err(lambda: strict_parse_json_object('{"ratio": NaN}'))

    min_ok = DataclassCodec.decode(_CodecLeafDto, {"count": INT64_MIN, "ratio": 0.0, "flag": False})
    max_ok = DataclassCodec.decode(_CodecLeafDto, {"count": INT64_MAX, "ratio": 0.0, "flag": True})
    check(min_ok == _CodecLeafDto(count=INT64_MIN, ratio=0.0, flag=False), "INT64_MIN failed")
    check(max_ok == _CodecLeafDto(count=INT64_MAX, ratio=0.0, flag=True), "INT64_MAX failed")
    _expect_codec_or_val_err(lambda: DataclassCodec.decode(_CodecLeafDto, {"count": INT64_MAX + 1, "ratio": 0.0, "flag": True}))
    _expect_codec_or_val_err(lambda: DataclassCodec.decode(_CodecLeafDto, {"count": INT64_MIN - 1, "ratio": 0.0, "flag": False}))

    _expect_codec_or_val_err(lambda: DataclassCodec.encode(_CodecLeafDto(count=1, ratio=0.0, flag=True, label="\ud800")))
    _expect_codec_or_val_err(lambda: strict_parse_json_object('{"bad": "\\ud800"}'))
    check("\ud800" not in sanitize_utf8_text("pre\ud800post"), "sanitize_utf8_text kept lone surrogate")

    ok_depth = _build_nested_dict(MAX_USER_JSON_DEPTH - 1)
    too_deep = _build_nested_dict(MAX_USER_JSON_DEPTH)
    check(clone_strict_json_object(ok_depth) == ok_depth, "Exact max JSON depth failed")
    _expect_codec_or_val_err(lambda: clone_strict_json_object(too_deep))

    h_first = DataclassCodec.canonical_hash({"b": [1, 2], "a": {"y": True, "x": 1}})
    h_second = DataclassCodec.canonical_hash({"a": {"x": 1, "y": True}, "b": [1, 2]})
    h_bool_diff = DataclassCodec.canonical_hash({"a": {"x": True, "y": True}, "b": [1, 2]})
    check(h_first == h_second and h_first != h_bool_diff, "canonical_hash invariant failed")

    DataclassCodec.evict_module_prefix(__name__)
    check(DataclassCodec.decode(_CodecCompositeDto, raw) == sample, "decode after evict_module_prefix failed")

    ok_res, elem_cls = infer_sequence_element_dataclass(_sample_mapper, strict_unresolved=True)
    check(ok_res and elem_cls is _CodecLeafDto, f"Expected _CodecLeafDto inference, got {elem_cls!r}")
    orig_ann = _unresolved_mapper_base.__annotations__.get("items", "object")
    _unresolved_mapper_base.__annotations__["items"] = "Sequence[MissingRefDto]"
    try:
        ok_unres, unres_cls = infer_sequence_element_dataclass(_unresolved_mapper_base, strict_unresolved=False)
        check((not ok_unres) and unres_cls is None, "Unresolved lenient inference should return (False, None)")
        expect_yscb_code(
            lambda: infer_sequence_element_dataclass(_unresolved_mapper_base, strict_unresolved=True),
            ErrorCode.CODEC_VALIDATION_FAILED,
        )
    finally:
        _unresolved_mapper_base.__annotations__["items"] = orig_ann


def _verify_value_objects_and_env_policy() -> None:
    check(PRIVATE_ENV_PREFIX == "_YSCB_", f"Unexpected PRIVATE_ENV_PREFIX: {PRIVATE_ENV_PREFIX!r}")
    for priv_key in (
        TREE_ID_ENV_KEY,
        TEST_SANDBOX_ENV_KEY,
        FORCE_FLIGHT_LOGS_ENV_KEY,
        HOST_DIR_ENV_KEY,
        ROOT_DIR_ENV_KEY,
    ):
        check(priv_key.startswith(PRIVATE_ENV_PREFIX), f"Private env key missing prefix: {priv_key!r}")
    expected_allowlist = frozenset(
        {
            "YSCB_NO_DAEMON",
            "YSCB_FORCE_DAEMON",
            "YSCB_LOG_LEVEL",
            "YSCB_NO_UPDATE_CHECK",
            "YSCB_LOCALE",
            "YSCB_OFFLINE",
            "YSCB_CALLER_MODE",
            "YSCB_CI_APPROVE_GATED",
            "YSCB_PROFILE_MEM",
            "YSCB_TEST_SANDBOX",
            "YSCB_AGENT_MODEL",
        }
    )
    check(PUBLIC_ENV_ALLOWLIST == expected_allowlist, f"PUBLIC_ENV_ALLOWLIST mismatch: {PUBLIC_ENV_ALLOWLIST}")

    domain_error_codes = (
        ErrorCode.URI_UNDEFINED,
        ErrorCode.URI_CYCLE,
        ErrorCode.ACCESS_DENIED,
        ErrorCode.READONLY_VIOLATION,
        ErrorCode.SPACE_CYCLE,
        ErrorCode.SPACE_NOT_FOUND,
        ErrorCode.STORAGE_CORRUPT,
        ErrorCode.SCHEMA_MIGRATION_ERROR,
        ErrorCode.CONFIG_INVALID,
        ErrorCode.CONTRIBUTES_INVALID,
        ErrorCode.DEPENDENCY_CONFLICT,
        ErrorCode.PACKAGE_INTEGRITY_ERROR,
        ErrorCode.ENV_BUILD_FAILED,
    )
    for err_code in domain_error_codes:
        det = ErrorDetail(err_code, "diagnostic", remediation="fix")
        check(DataclassCodec.decode(ErrorDetail, DataclassCodec.encode(det)) == det, f"ErrorCode codec failed: {err_code}")

    ver_norm = SemVer4.parse("1.2.3")
    check(ver_norm == SemVer4(1, 2, 3, 0) and str(ver_norm) == "1.2.3.0", f"3-segment SemVer4 failed: {ver_norm!r}")
    check(ver_norm.triple() == (1, 2, 3), f"SemVer4.triple mismatch: {ver_norm.triple()!r}")
    ver_rev = SemVer4.parse("1.2.3.7")
    ver_build = SemVer4.parse("1.2.3.build")
    ver_pre = SemVer4.parse("1.2.3-beta.2")
    ver_pre_ten = SemVer4.parse("1.2.3-beta.10")
    ver_pre_rev = SemVer4.parse("1.2.3.4-alpha.1")
    check(ver_build.is_build and ver_build.revision == 0 and str(ver_build) == "1.2.3.build", "SemVer4 .build mismatch")
    check(str(ver_pre) == "1.2.3-beta.2" and str(ver_pre_rev) == "1.2.3.4-alpha.1", "SemVer4 prerelease __str__ mismatch")
    check(SemVer4.parse("1.10.0") > SemVer4.parse("1.9.0"), "Numeric minor ordering failed")
    check(ver_rev > ver_norm and ver_norm > ver_build and ver_norm > ver_pre, "SemVer4 precedence invariant failed")
    check(ver_pre_ten > ver_pre and ver_pre <= ver_pre_ten and ver_rev >= ver_norm, "SemVer4 comparison operators failed")
    check(ver_norm.compare_precedence(SemVer4(1, 2, 3, 0)) == 0, "SemVer4 equal precedence failed")
    for bad_ver in ("", "1.2", "1.2.3.4.5", "01.2.3", "1.2.3.unknown", "1.2.3.build-rc.1", "1.2.3-beta..1", "1.2.3-01", "1.2.3-rc.02"):
        assert_raises_val_error(lambda raw_v=bad_ver: SemVer4.parse(raw_v))
    assert_raises_val_error(lambda: SemVer4(1, 2, 3, revision=1, is_build=True))
    assert_raises_val_error(lambda: SemVer4(True, 0, 0))

    eq_three = VersionConstraint.parse("==1.2.3")
    ne_three = VersionConstraint.parse("!=1.2.3")
    gt_three = VersionConstraint.parse(">1.2.3")
    le_three = VersionConstraint.parse("<=1.2.3")
    eq_four = VersionConstraint.parse("==1.2.3.0")
    check(eq_three.satisfies(ver_norm) and eq_three.satisfies(ver_rev), "==1.2.3 must accept numeric revisions")
    check((not ne_three.satisfies(ver_norm)) and (not ne_three.satisfies(ver_rev)), "!=1.2.3 must reject 1.2.3.x family")
    check(ne_three.satisfies(ver_build) and ne_three.satisfies(ver_pre), "!=1.2.3 must accept build/prerelease")
    check((not gt_three.satisfies(ver_rev)) and le_three.satisfies(ver_rev), "1.2.3.7 must satisfy <=1.2.3 and not >1.2.3")
    check(gt_three.satisfies(SemVer4.parse("1.2.4-alpha.1")) and (not le_three.satisfies(SemVer4.parse("1.2.4-alpha.1"))), "1.2.4-alpha.1 must exceed <=1.2.3")
    check((not eq_three.satisfies(ver_build)) and (not eq_three.satisfies(ver_pre)), "==1.2.3 must reject build/pre")
    check(eq_four.satisfies(ver_norm) and (not eq_four.satisfies(ver_rev)), "==1.2.3.0 must require exact revision")
    caret = VersionConstraint.compatible_same_major(SemVer4.parse("1.2.3"))
    tilde = VersionConstraint.parse("~=1.2.3")
    for maj_lock in (caret, tilde):
        check(maj_lock.satisfies(SemVer4.parse("1.2.3.0")), "Same-major floor failed")
        check(maj_lock.satisfies(SemVer4.parse("1.99.0.5")), "Same-major upgrade failed")
        check(not maj_lock.satisfies(SemVer4.parse("1.2.2.9")), "Same-major lower bound failed")
        check(not maj_lock.satisfies(SemVer4.parse("2.0.0.0")), "Same-major ceiling failed")
        check(not maj_lock.satisfies(SemVer4.parse("2.0.0-alpha.1")), "Same-major next-major prerelease leaked")
    conj = VersionConstraint.parse(">=1.2.0, <2.0.0, !=1.5.0.0")
    check(conj.satisfies(SemVer4.parse("1.5.0.1")) and (not conj.satisfies(SemVer4.parse("1.5.0.0"))), "Conjunction failed")
    check(VersionConstraint.parse("*").satisfies(ver_build), "Wildcard '*' failed")
    check(VersionConstraint.parse("1.2.*").satisfies(ver_rev) and (not VersionConstraint.parse("1.2.*").satisfies(SemVer4.parse("1.3.0"))), "Prefix wildcard failed")
    check(VersionConstraint.parse("build").satisfies(ver_build) and (not VersionConstraint.parse("build").satisfies(ver_norm)), "build constraint failed")
    check(not VersionConstraint.parse("<2.0.0").satisfies(SemVer4.parse("2.0.0-alpha.1")), "<2.0.0 must reject 2.0.0-alpha.1")
    check(not VersionConstraint.parse("<2.0.0.0").satisfies(SemVer4.parse("2.0.0.build")), "<2.0.0.0 must reject 2.0.0.build")
    check(VersionConstraint.compatible_same_major(ver_build).satisfies(ver_build), "compatible_same_major(.build) must satisfy self")
    for bad_cons in ("", "   ", ">=1.0.0,", ",<2.0.0", ">>1.0.0", "^1.2.*"):
        assert_raises_val_error(lambda raw_c=bad_cons: VersionConstraint.parse(raw_c))

    uri_mod = SemanticUri.parse("storage.local://@\\state//main.db/")
    check(str(uri_mod) == "storage.local://@/state/main.db", f"SemanticUri normalization failed: {uri_mod}")
    check(uri_mod.uses_module_placeholder and uri_mod.name == "main.db" and uri_mod.suffix == ".db", "SemanticUri props failed")
    bound_uri = uri_mod.bind_module(ModuleId("knowledge-db"))
    check(str(bound_uri) == "storage.local://knowledge-db/state/main.db" and (not bound_uri.uses_module_placeholder), "bind_module failed")
    root_uri = SemanticUri.parse("project://")
    check(root_uri.parent is None and root_uri.name == "" and root_uri.suffix == "", "Root SemanticUri props failed")
    joined_uri = (root_uri / "src").join("core", "init.py")
    check(str(joined_uri) == "project://src/core/init.py", f"SemanticUri join/truediv failed: {joined_uri}")
    check(joined_uri.parent == SemanticUri.parse("project://src/core"), "SemanticUri.parent mismatch")
    check(SemanticUri.parse("project://src").parent == root_uri, "Single-segment SemanticUri.parent mismatch")
    for bad_uri in (
        "",
        "relative/no_scheme",
        "://missing_scheme",
        "1bad://path",
        "project://../escape",
        "project://a/../b",
        "project://./dot",
        "project://CON/file.txt",
        "project://nul.json",
        "project://bad:stream",
        "project://sub/@/illegal_at",
        "project://trail ",
    ):
        assert_raises_val_error(lambda raw_u=bad_uri: SemanticUri.parse(raw_u))
    assert_raises_val_error(lambda: joined_uri.join("..", "x"))
    assert_raises_val_error(lambda: joined_uri.join("@"))

    named_sp = SpaceId.parse("core/gitignore")
    synth_sp = SpaceId.parse("/gitignore")
    check((not named_sp.is_synthetic) and named_sp.owner == "core" and str(named_sp) == "core/gitignore", "Named SpaceId failed")
    check(synth_sp.is_synthetic and synth_sp.owner == "" and str(synth_sp) == "/gitignore", "Synthetic SpaceId failed")
    for bad_sp in ("", "/", "core/", "bare_name", "a/b/c", "../gitignore", "core/BAD_CAPS"):
        assert_raises_val_error(lambda raw_s=bad_sp: SpaceId.parse(raw_s))

    sp_path = SpacePath.parse("src\\foundation/primitives.py")
    check(str(sp_path) == "src/foundation/primitives.py", f"SpacePath normalization failed: {sp_path}")
    check(str(SpacePath.parse(".gitignore")) == ".gitignore", "Dotfile SpacePath failed")
    for bad_rel in ("", "/leading/slash", "trailing/slash/", "a//b", "../escape", "a/../b", "CON.py", "file:ads"):
        assert_raises_val_error(lambda raw_p=bad_rel: SpacePath.parse(raw_p))

    gen_zero = SnapshotGen(0)
    gen_one = gen_zero.next()
    check(gen_one == SnapshotGen(1) and gen_zero < gen_one and gen_zero <= gen_one and gen_one > gen_zero and gen_one >= gen_zero, "SnapshotGen ordering failed")
    assert_raises_val_error(lambda: SnapshotGen(-1))
    assert_raises_val_error(lambda: SnapshotGen(True))

    eh = EnvHash("0123456789abcdef0123456789abcdef")
    check(eh.short(16) == "0123456789abcdef" and str(eh) == "0123456789abcdef0123456789abcdef", "EnvHash failed")
    for bad_eh in ("", "0123456789abcde", "0123456789ABCDEF", "0123456789abcdefg", "a" * 65):
        assert_raises_val_error(lambda raw_h=bad_eh: EnvHash(raw_h))

    vo_bundle = _ValueObjectBundleDto(
        version=SemVer4.parse("2.1.0"),
        constraint=VersionConstraint.parse("^2.0.0"),
        uri=SemanticUri.parse("config://@/settings.json"),
        space_id=synth_sp,
        space_path=sp_path,
        gen=SnapshotGen(7),
        env_hash=eh,
        deps={ModuleId("core"): VersionConstraint.parse(">=2.0.0.0")},
        space_gens={named_sp: SnapshotGen(3), synth_sp: SnapshotGen(4)},
        gen_paths={SnapshotGen(3): SpacePath.parse("README.md")},
    )
    vo_wire = DataclassCodec.encode_object(vo_bundle, expected_type=_ValueObjectBundleDto)
    check(vo_wire["version"] == "2.1.0.0" and type(vo_wire["gen"]) is int and vo_wire["gen"] == 7, f"Unexpected VO wire format: {vo_wire}")
    vo_round = DataclassCodec.decode(_ValueObjectBundleDto, vo_wire)
    check(vo_round == vo_bundle, "VO bundle DataclassCodec round-trip mismatch")
    _expect_codec_or_val_err(lambda: DataclassCodec.decode(SnapshotGen, True))
    _expect_codec_or_val_err(lambda: DataclassCodec.decode(SnapshotGen, -1))
    _expect_codec_or_val_err(lambda: DataclassCodec.decode(SnapshotGen, "7"))
    _expect_codec_or_val_err(lambda: DataclassCodec.decode(SemanticUri, "missing_scheme"))


def _verify_schema_exporter() -> None:
    schema = SchemaExporter.export(_SchemaRootEnvelopeDto, title="CustomRootContract")
    check(schema.get("$schema") == "https://json-schema.org/draft/2020-12/schema", f"Missing Draft 2020-12 URI: {schema}")
    check(schema.get("title") == "CustomRootContract" and schema.get("type") == "object", "Root schema metadata mismatch")
    check(schema.get("additionalProperties") is False, "Root schema must set additionalProperties=False")
    props = schema.get("properties")
    defs = schema.get("$defs")
    check(isinstance(props, dict) and isinstance(defs, dict), "Schema properties/$defs must be dicts")
    if not isinstance(props, dict) or not isinstance(defs, dict):
        return
    check("_SchemaTreeNodeDto" in defs and "_CodecLeafDto" in defs, f"Expected nested $defs entries, got {list(defs.keys())}")
    opt_leaf_sc = props.get("optional_leaf")
    check(
        isinstance(opt_leaf_sc, dict)
        and opt_leaf_sc.get("anyOf") == [{"$ref": "#/$defs/_CodecLeafDto"}, {"type": "null"}],
        f"Optional dataclass schema mismatch: {opt_leaf_sc}",
    )
    node_def = defs["_SchemaTreeNodeDto"]
    check(isinstance(node_def, dict) and node_def.get("additionalProperties") is False, "Nested def additionalProperties must be False")
    if isinstance(node_def, dict):
        node_props = node_def.get("properties")
        check(isinstance(node_props, dict), "Node properties missing")
        if isinstance(node_props, dict):
            nm_sc = node_props.get("name")
            lvl_sc = node_props.get("level")
            ch_sc = node_props.get("children")
            peer_sc = node_props.get("next_peer")
            check(isinstance(nm_sc, dict) and nm_sc.get("description") == "Node display name", f"Annotated str description missing: {nm_sc}")
            check(
                isinstance(lvl_sc, dict) and lvl_sc.get("enum") == ["debug", "info", "warning", "error"],
                f"Enum schema mismatch: {lvl_sc}",
            )
            check(
                isinstance(ch_sc, dict)
                and ch_sc.get("description") == "Child tree nodes"
                and ch_sc.get("x-yscb-merge") == "extend"
                and ch_sc.get("items") == {"$ref": "#/$defs/_SchemaTreeNodeDto"},
                f"Recursive tuple Annotated schema mismatch: {ch_sc}",
            )
            check(
                isinstance(peer_sc, dict)
                and peer_sc.get("anyOf") == [{"$ref": "#/$defs/_SchemaTreeNodeDto"}, {"type": "null"}],
                f"Recursive Optional schema mismatch: {peer_sc}",
            )

    direct_rec_schema = SchemaExporter.export(_SchemaTreeNodeDto)
    rec_defs = direct_rec_schema.get("$defs")
    check(
        isinstance(rec_defs, dict) and "_SchemaTreeNodeDto" in rec_defs,
        f"Self-recursive root must populate $defs target: {direct_rec_schema}",
    )
    dict_meta_box_schema = SchemaExporter.export(_SchemaGenBoxDto[Annotated[str, {"description": "dict_meta_val"}]])
    check(dict_meta_box_schema.get("type") == "object", f"Dict metadata Annotated generic export failed: {dict_meta_box_schema}")


def _verify_observability_rotator_locale_telemetry(tmp_root: Path) -> None:
    obs_dir = HostPath(tmp_root / "ws_obs_rotator")
    obs_dir.path.mkdir(parents=True, exist_ok=True)

    jsonl_path = obs_dir.join("unicode_events.jsonl")
    stale_tmp = jsonl_path.path.parent / f".{jsonl_path.path.name}.rot_tmp_99999_1_abcdef012345"
    stale_tmp.write_text("stale_crash_temp", encoding="utf-8")
    old_epoch = time.time() - 120.0
    os.utime(stale_tmp, (old_epoch, old_epoch))
    fresh_tmp = jsonl_path.path.parent / f".{jsonl_path.path.name}.rot_tmp_99999_2_abcdef012345"
    fresh_tmp.write_text("fresh_inflight_temp", encoding="utf-8")
    own_tmp = jsonl_path.path.parent / f".{jsonl_path.path.name}.rot_tmp_{os.getpid()}_1_abcdef012345"
    own_tmp.write_text("own_pid_temp", encoding="utf-8")
    os.utime(own_tmp, (old_epoch, old_epoch))
    jsonl_path.path.write_bytes(b'{"corrupt_partial":')
    jsonl_rot = LogRotator(jsonl_path, max_bytes=140, keep_lines=3)
    try:
        check(not stale_tmp.exists(), "LogRotator failed to clean up aged 3-part crash rotation temp file")
        check(fresh_tmp.exists(), "LogRotator prematurely deleted fresh (<60s) 3-part rotation temp file")
        check(own_tmp.exists(), "LogRotator deleted own-PID 3-part rotation temp file")
        fresh_tmp.unlink()
        own_tmp.unlink()
        for seq_i in range(5):
            jsonl_rot.append_jsonl({"seq": seq_i, "text": f"alpha\u2028beta\u2029item_{seq_i}"})
        all_rows = jsonl_rot.read_jsonl()
        check(len(all_rows) == 3, f"Expected keep_lines=3 JSONL rows after rotation, got {len(all_rows)}: {all_rows}")
        check([row["seq"] for row in all_rows] == [2, 3, 4], f"Unexpected JSONL sequence tail: {all_rows}")
        check(all_rows[-1]["text"] == "alpha\u2028beta\u2029item_4", f"Unicode U+2028/U+2029 corrupted: {all_rows[-1]}")
        lim_rows = jsonl_rot.read_jsonl(limit=2)
        check([row["seq"] for row in lim_rows] == [3, 4], f"read_jsonl(limit=2) mismatch: {lim_rows}")
    finally:
        jsonl_rot.close()

    hist_path = obs_dir.join("rolling_text.log")
    hist_rot = LogRotator(hist_path, max_bytes=4096, max_lines=2, max_history_files=2)
    try:
        for idx in range(7):
            hist_rot.append_line(f"line\u2028entry_{idx}")
        check((hist_path.path.parent / f"{hist_path.path.name}.1").is_file(), "History .1 missing")
        check((hist_path.path.parent / f"{hist_path.path.name}.2").is_file(), "History .2 missing")
        check(not (hist_path.path.parent / f"{hist_path.path.name}.3").exists(), "History .3 exceeded max_history_files=2")
        tail_txt = hist_rot.read_tail_lines(limit=4)
        check(
            tail_txt == ("line\u2028entry_3", "line\u2028entry_4", "line\u2028entry_5", "line\u2028entry_6"),
            f"History read_tail_lines mismatch: {tail_txt}",
        )
    finally:
        hist_rot.close()

    struct_log_path = obs_dir.join("structured.jsonl")
    struct_rot = LogRotator(struct_log_path)
    logger: StructuredLogger = _MemoryStructuredLogger("core.test", struct_rot)
    logger.info("boot_ok", fields={"step": 1})
    logger.error("boom_err", fields={"fatal": False})
    struct_rows = struct_rot.read_jsonl()
    check(len(struct_rows) == 2 and struct_rows[0]["level"] == "info" and struct_rows[1]["level"] == "error", f"StructuredLogger rows mismatch: {struct_rows}")
    struct_rot.close()
    expect_yscb_code(lambda: struct_rot.append_line("after_close"), ErrorCode.TEARDOWN_ERROR)
    expect_yscb_code(lambda: struct_rot.append_jsonl({"after": True}), ErrorCode.TEARDOWN_ERROR)
    if not IS_WINDOWS:
        ext_victim = obs_dir.join("victim.txt").path
        ext_victim.write_text("do_not_overwrite\n", encoding="utf-8")
        sym_log = obs_dir.join("sym_attack.log")
        os.symlink(ext_victim, sym_log.path)
        sym_rot = LogRotator(sym_log)
        try:
            expect_yscb_code(lambda: sym_rot.append_line("injected"), ErrorCode.ACCESS_DENIED)
            check(ext_victim.read_text(encoding="utf-8") == "do_not_overwrite\n", "LogRotator followed symlink")
        finally:
            sym_rot.close()
            os.unlink(sym_log.path)
        anc_ext_dir = obs_dir.join("ext_anc_target").path
        anc_ext_dir.mkdir(parents=True, exist_ok=True)
        anc_base = obs_dir.join("anc_trap")
        deep_log = anc_base.join("nested/escape.log")
        anc_rot = LogRotator(deep_log)
        os.symlink(anc_ext_dir, anc_base.path)
        try:
            expect_yscb_code(lambda: anc_rot.append_line("escaped"), ErrorCode.ACCESS_DENIED)
            check(not (anc_ext_dir / "nested").exists(), "LogRotator traversed symlinked ancestor during mkdir")
        finally:
            anc_rot.close()
            os.unlink(anc_base.path)
        hist_sym = hist_path.path.parent / f"{hist_path.path.name}.1"
        hist_sym.unlink(missing_ok=True)
        os.symlink(ext_victim, hist_sym)
        hist_chk_rot = LogRotator(hist_path, max_bytes=4096, max_lines=2, max_history_files=2)
        try:
            expect_yscb_code(lambda: hist_chk_rot.read_tail_lines(limit=4), ErrorCode.ACCESS_DENIED)
        finally:
            hist_chk_rot.close()
            hist_sym.unlink(missing_ok=True)

    check(MAX_LOCALE_INTERPOLATION_DEPTH == 5, f"Unexpected MAX_LOCALE_INTERPOLATION_DEPTH: {MAX_LOCALE_INTERPOLATION_DEPTH}")
    mod_core = ModuleId("core")
    mod_alpha = ModuleId("alpha")
    mod_zeta = ModuleId("zeta")
    catalog = LocaleCatalog(
        {
            mod_core: {
                "nouns-agy": {"tool.view": "view_file"},
                "zh-TW": {
                    "msg.hint": "請使用 {tool.view} 檢視 {{literal}} {target}",
                    "tool.view": "檢視器",
                    "hop0": "{hop1}",
                    "hop1": "{hop2}",
                    "hop2": "{hop3}",
                    "hop3": "{hop4}",
                    "hop4": "{hop5}",
                    "hop5": "{hop6}",
                    "hop6": "too_deep",
                    "cyc.a": "A->{cyc.b}",
                    "cyc.b": "B->{cyc.a}",
                },
                "zh": {"only.zh": "中文保底"},
                "en": {"only.zh": "english_fallback", "tool.view": "viewer"},
            },
            mod_alpha: {
                "en": {"shared.key": "from_alpha"},
            },
            mod_zeta: {
                "en": {"shared.key": "from_zeta"},
            },
        },
        default_chain=("zh",),
    )
    rendered_agy = catalog.translate(
        "msg.hint",
        caller_module=mod_core,
        chain=("nouns-agy", "zh-TW", "en"),
        params={"target": "README {{raw}}"},
    )
    check(rendered_agy == "請使用 view_file 檢視 {literal} README {{raw}}", f"Locale interpolation/escape mismatch: {rendered_agy!r}")
    no_implicit_parent = catalog.translate("only.zh", caller_module=mod_core, chain=("zh-TW", "en"))
    check(no_implicit_parent == "english_fallback", f"LocaleCatalog must not split 'zh-TW' into 'zh': {no_implicit_parent!r}")
    check(catalog.translate("shared.key", caller_module=mod_zeta, chain=("en",)) == "from_zeta", "caller_module priority failed")
    check(catalog.translate("shared.key", chain=("en",)) == "from_alpha", "Alphabetical module fallback failed")
    check(catalog.translate("zeta:shared.key", caller_module=mod_alpha, chain=("en",)) == "from_zeta", "Explicit <module>: prefix failed")
    check(catalog.translate("hop0", caller_module=mod_core, chain=("zh-TW",)) == "{hop6}", "Depth 5 cap failed")
    check(catalog.translate("hop1", caller_module=mod_core, chain=("zh-TW",)) == "too_deep", "Exact depth 5 resolution failed")
    check(catalog.translate("cyc.a", caller_module=mod_core, chain=("zh-TW",)) == "A->B->{cyc.a}", "Cycle guard failed")

    byte_cap_path = obs_dir.join("compact_byte_ceiling.log")
    byte_cap_rot = LogRotator(byte_cap_path, max_bytes=110, keep_lines=20)
    try:
        for idx in range(8):
            byte_cap_rot.append_line(f"payload_segment_number_{idx:02d}_abcdefghijklmnop")
        disk_sz = byte_cap_path.path.stat().st_size
        kept_tail = byte_cap_rot.read_tail_lines()
        check(disk_sz <= 110, f"In-place keep_lines compaction exceeded max_bytes=110: {disk_sz}")
        check(
            kept_tail == (
                "payload_segment_number_06_abcdefghijklmnop",
                "payload_segment_number_07_abcdefghijklmnop",
            ),
            f"Unexpected tail after byte-capped compaction: {kept_tail}",
        )
        byte_cap_rot.append_line("oversized_single_line_" + ("x" * 160))
        check(
            len(byte_cap_rot.read_tail_lines()) == 1,
            "Single oversized line must remain as sole surviving record",
        )
    finally:
        byte_cap_rot.close()

    _verify_profiler_and_redaction()
    _verify_flight_log_router_and_concurrent_rotator(obs_dir)


def _verify_profiler_and_redaction() -> None:
    corr_rec = LogRecord(
        ts_utc="2026-11-25T10:00:00Z",
        level=LogLevel.INFO,
        logger_name="core.test",
        message="correlated",
        fields={"ok": True},
        trace_id="tr-abc",
        span_id="CLI/Dispatch",
        task_id="core.status",
        exec_mode="hot",
        daemon_boot_id="boot1234",
        pid=os.getpid(),
    )
    check(corr_rec.trace_id == "tr-abc" and corr_rec.pid == os.getpid(), "LogRecord correlation fields mismatch")
    assert_raises_val_error(
        lambda: LogRecord("2026-11-25T10:00:00Z", LogLevel.INFO, "core.test", "bad_pid", pid=-1)
    )
    assert_raises_val_error(
        lambda: LogRecord("2026-11-25T10:00:00Z", LogLevel.INFO, "core.test", "bool_pid", pid=True)
    )

    null_prof: Profiler = NullProfiler()
    with null_prof.scope("CLI/Noop"):
        check(null_prof.current_span_path() == "", "NullProfiler span path must stay empty")
    check(null_prof.snapshot().calls == 0, "NullProfiler snapshot must report zero calls")

    prof: Profiler = ProfilerSession("CLI", track_memory=False, capture_callers=True)
    _unentered_guard = prof.scope("Unentered/NeverPushed")
    check(prof.current_span_path() == "", "Un-entered ProfilerSession.scope guard must not push onto stack")
    with prof.scope("Boot/Init"):
        check(prof.current_span_path() == "Boot/Init", f"Unexpected span path: {prof.current_span_path()!r}")
        time.sleep(0.004)
        with prof.scope_relative("LoadConfig"):
            check(prof.current_span_path() == "Boot/Init/LoadConfig", "scope_relative path mismatch")
            time.sleep(0.004)
    with prof.scope("Group", "LeafTask"):
        time.sleep(0.002)
    check(prof.current_span_path() == "", "Span path must reset to empty after exiting scopes")

    worker_sub = ProfilerNodeSnapshot(
        name="Worker",
        self_ms=1.0,
        total_ms=3.0,
        calls=1,
        children=(ProfilerNodeSnapshot(name="Exec", self_ms=2.0, total_ms=2.0, calls=1),),
    )
    prof.merge_subtree(worker_sub, mount_path="Boot/Init")
    snap = prof.snapshot()
    check(snap.name == "CLI" and len(snap.children) == 2, f"Unexpected root snapshot: {snap}")
    check(snap.children[0].total_ms >= snap.children[1].total_ms, "Children must be sorted descending by total_ms")
    boot_node = next(ch for ch in snap.children if ch.name == "Boot")
    init_node = boot_node.children[0]
    check(init_node.name == "Init" and init_node.calls == 1, f"Unexpected Boot/Init node: {init_node}")
    check(
        any("test_foundation.py:" in c for c in init_node.callers),
        f"Expected captured caller file:line, got {init_node.callers}",
    )
    check(any(ch.name == "Worker" for ch in init_node.children), f"Merged Worker subtree missing: {init_node}")
    check(
        abs(init_node.total_ms - (init_node.self_ms + sum(ch.total_ms for ch in init_node.children))) < 0.05,
        f"Self/Total invariant violated after merge_subtree: {init_node}",
    )

    rendered = render_profiler_tree(snap, include_mem=True, include_callers=True)
    check("Scope" in rendered and "Total ms" in rendered and "Alloc KB" in rendered and "Worker" in rendered, rendered)

    bench_prof = ProfilerSession("Bench", track_memory=False, capture_callers=True)
    t_start = time.perf_counter()
    for idx in range(30):
        with bench_prof.scope("Chain", f"Node{idx}"):
            pass
    overhead_ms = (time.perf_counter() - t_start) * 1000.0
    check(overhead_ms < 5.0 and bench_prof.snapshot().children[0].total_ms < 1.5, f"Profiler overhead too high: {overhead_ms:.3f}ms")

    was_tracing = tracemalloc.is_tracing()
    try:
        if was_tracing:
            tracemalloc.stop()
        with MemoryTrackingGuard(enabled=False):
            check(not tracemalloc.is_tracing(), "Disabled MemoryTrackingGuard started tracemalloc")
        try:
            with MemoryTrackingGuard(enabled=True):
                check(tracemalloc.is_tracing(), "Enabled MemoryTrackingGuard did not start tracemalloc")
                mem_prof = ProfilerSession("Mem", track_memory=True)
                with mem_prof.scope("Alloc"):
                    _buf = [bytearray(4096) for _ in range(8)]
                    check(len(_buf) == 8)
                check(mem_prof.snapshot().alloc_kb >= 0.0)
                raise RuntimeError("boom")
        except RuntimeError:
            pass
        check(not tracemalloc.is_tracing(), "MemoryTrackingGuard failed to stop tracemalloc after exception")
        tracemalloc.start()
        with MemoryTrackingGuard(enabled=True):
            check(tracemalloc.is_tracing())
        check(tracemalloc.is_tracing(), "MemoryTrackingGuard must not stop pre-existing tracemalloc")
    finally:
        if not was_tracing and tracemalloc.is_tracing():
            tracemalloc.stop()
        elif was_tracing and not tracemalloc.is_tracing():
            tracemalloc.start()

    rss_kb = read_process_rss_kb()
    check(type(rss_kb) is int and rss_kb >= 0, f"Invalid read_process_rss_kb: {rss_kb!r}")
    if sys.platform.startswith("linux") or IS_WINDOWS:
        check(rss_kb > 0, f"Expected positive RSS on {sys.platform}, got {rss_kb}")

    check(decode_profiler_snapshot(None) is None and decode_profiler_snapshot("bad") is None)
    deep_raw: dict[str, object] = {"name": "leaf", "self_ms": 0.1, "total_ms": 0.1, "calls": 1, "children": []}
    for lvl in range(40):
        deep_raw = {"name": f"n{lvl}", "self_ms": 0.0, "total_ms": 0.1, "calls": 1, "children": [deep_raw]}
    check(decode_profiler_snapshot(deep_raw, max_depth=32) is None, "Over-deep profiler snapshot must return None")
    wide_raw = {
        "name": "root",
        "self_ms": 0.0,
        "total_ms": 1.0,
        "calls": 1,
        "children": [{"name": f"c{i}", "self_ms": 0.0, "total_ms": 0.0, "calls": 1} for i in range(20)],
    }
    check(decode_profiler_snapshot(wide_raw, max_nodes=10) is None, "Over-node-limit snapshot must return None")
    check(decode_profiler_snapshot({"name": "bad", "self_ms": -1.0, "total_ms": 1.0, "calls": 1}) is None)

    orig_payload: dict[str, object] = {
        "api_key": "sk-secret",
        "nested": {"password": "pw", "url": "https://alice:pw123@example.com/repo", "note": "Bearer tok999"},
        "safe": "hello",
    }
    red_val = redact_sensitive_value(orig_payload)
    check(orig_payload["api_key"] == "sk-secret", "redact_sensitive_value must not mutate input")
    check(isinstance(red_val, dict) and red_val["api_key"] == "[REDACTED]", f"Top-level secret not redacted: {red_val}")
    if isinstance(red_val, dict) and isinstance(red_val["nested"], dict):
        check(red_val["nested"]["password"] == "[REDACTED]", "Nested password not redacted")
        check("pw123" not in str(red_val["nested"]["url"]) and "[REDACTED]" in str(red_val["nested"]["url"]), "URL creds leaked")
        check("tok999" not in str(red_val["nested"]["note"]), "Bearer token leaked")

    raw_argv = [
        "--approve=tok_eq",
        "--token",
        "tok_sep",
        "--api-key",
        "k_sep",
        "https://bob:s3cr3t@host.local/a",
        "config",
        "set",
        "gdrive",
        "oauth_secret",
        "raw_oauth_val",
    ]
    cli_spec = CliRedactionFlagSpec(
        sensitive_flags=frozenset({"--approve"}),
        non_value_flags=frozenset({"--local", "--json", "--help", "-h", "--cold"}),
        two_token_value_flags=frozenset({"--host-dir"}),
        known_eq_flags=frozenset({"--local", "--approve", "--host-dir"}),
    )
    red_argv = redact_cli_args(raw_argv, flag_spec=cli_spec)
    check(raw_argv[2] == "tok_sep", "redact_cli_args must not mutate input list")
    check(red_argv[0] == "--approve=[REDACTED]" and red_argv[2] == "[REDACTED]" and red_argv[4] == "[REDACTED]", f"Flag redaction failed: {red_argv}")
    check(redact_cli_args(["--approve=tok_eq"]) == ("--approve=tok_eq",), "foundation must not hardcode upper-layer --approve flag without flag_spec")
    check("s3cr3t" not in red_argv[5] and "[REDACTED]" in red_argv[5], f"URL arg redaction failed: {red_argv}")
    check(red_argv[-2] == "oauth_secret" and red_argv[-1] == "[REDACTED]", f"config set redaction failed: {red_argv}")
    red_local_cfg = redact_cli_args(["config", "set", "secmod", "dsn", "base64val==", "--local"])
    check(red_local_cfg == ("config", "set", "secmod", "dsn", "[REDACTED]", "--local"), f"config set --local redaction failed: {red_local_cfg}")
    red_local_pre = redact_cli_args(["config", "set", "--local", "secmod", "endpoint", "https://priv.local"])
    check(red_local_pre == ("config", "set", "--local", "secmod", "endpoint", "[REDACTED]"), f"config set --local prefix redaction failed: {red_local_pre}")


def _verify_flight_log_router_and_concurrent_rotator(obs_dir: HostPath) -> None:
    logs_root = obs_dir.join("flight_logs")
    sbx_router = FlightLogRouter(logs_root, env={TEST_SANDBOX_ENV_KEY: "1"}, daemon_boot_id="boot1234abcd")
    legacy_sbx_router = FlightLogRouter(logs_root, env={"YSCB_TEST_SANDBOX": "1"}, daemon_boot_id="boot1234abcd")
    check((not sbx_router.enabled) and (not legacy_sbx_router.enabled), "Sandbox flags must suppress FlightLogRouter")
    sample_trace = ExecutionTraceRecord(
        ts_utc="2026-11-25T12:00:00Z",
        epoch_ms=1795521600000,
        trace_id="tr-flight-1",
        daemon_boot_id="boot1234abcd",
        pid=os.getpid(),
        task_id="core.status",
        args=("--token", "super_secret_tok", "https://u:pw@host/x"),
        caller_mode="cli",
        caller_cwd=str(obs_dir),
        executed_hot=True,
        exit_code=0,
        ok=True,
        duration_ms=14.5,
        rss_kb=4096,
        rss_delta_kb=128,
        mem_tracked=False,
        dispatched_tasks=("core.status",),
        profiler_tree=ProfilerNodeSnapshot(
            name="CLI",
            self_ms=4.5,
            total_ms=14.5,
            calls=1,
            children=(ProfilerNodeSnapshot(name="RPC", self_ms=10.0, total_ms=10.0, calls=1),),
        ),
        error_detail={"api_key": "secret_key_val", "info": "clean"},
    )
    sbx_router.record_perf(sample_trace)
    check(not logs_root.path.exists(), "Suppressed FlightLogRouter must not touch disk")
    sbx_router.close()
    legacy_sbx_router.close()

    forced_router = FlightLogRouter(
        logs_root,
        config=FlightLogConfig(retention_days=3, max_daemon_files=2),
        env={TEST_SANDBOX_ENV_KEY: "1", FORCE_FLIGHT_LOGS_ENV_KEY: "1"},
        daemon_boot_id="boot1234abcd",
    )
    try:
        check(forced_router.enabled and forced_router.daemon_boot_id == "boot1234abcd")
        d_path = forced_router.daemon_log_path()
        check(d_path is not None and d_path.path.parent.name == "daemon" and "boot1234" in d_path.path.name)
        check(forced_router.daily_log_path(date_str="2026-11-25").path.name == "2026-11-25.jsonl")
        check(forced_router.perf_log_path(date_str="2026-11-25").path.name == "2026-11-25.jsonl")

        (logs_root.path / "daemon").mkdir(parents=True, exist_ok=True)
        old_d1 = logs_root.path / "daemon" / "daemon_20260101_000001_10_old00001.jsonl"
        old_d2 = logs_root.path / "daemon" / "daemon_20260101_000002_11_old00002.jsonl"
        old_d1.write_text("{}\n", encoding="utf-8")
        old_d2.write_text("{}\n", encoding="utf-8")
        forced_router.record_daemon(
            DaemonLogRecord(
                ts_utc="2026-11-25T12:00:00Z",
                epoch_ms=1795521600000,
                daemon_boot_id="boot1234abcd",
                pid=os.getpid(),
                event="daemon.ready",
                detail={"auth_token": "tok_hide", "ok": True},
            )
        )
        check((not old_d1.exists()) and old_d2.exists(), "Daemon file retention pruning failed")
        if d_path is not None:
            raw_daemon_txt = d_path.path.read_text(encoding="utf-8")
            check("tok_hide" not in raw_daemon_txt and "[REDACTED]" in raw_daemon_txt, "Daemon detail redaction failed")

        (logs_root.path / "daily").mkdir(parents=True, exist_ok=True)
        (logs_root.path / "perf").mkdir(parents=True, exist_ok=True)
        old_daily = logs_root.path / "daily" / "2026-11-20.jsonl"
        keep_daily = logs_root.path / "daily" / "2026-11-24.jsonl"
        old_perf = logs_root.path / "perf" / "2026-11-20.jsonl"
        old_daily.write_text("{}\n", encoding="utf-8")
        keep_daily.write_text("{}\n", encoding="utf-8")
        old_perf.write_text("{}\n", encoding="utf-8")

        forced_router.record_daily(
            DailyEventRecord(
                ts_utc="2026-11-25T12:00:00Z",
                epoch_ms=1795521600000,
                kind="task.in",
                trace_id="tr-flight-1",
                daemon_boot_id="boot1234abcd",
                pid=os.getpid(),
                exec_mode="hot",
                module="core",
                task_id="core.status",
                fields={"password": "pw_secret", "step": 1},
            )
        )
        forced_router.record_perf(sample_trace)
        check((not old_daily.exists()) and keep_daily.exists() and (not old_perf.exists()), "Dated log pruning failed")
        daily_txt = forced_router.daily_log_path(date_str="2026-11-25").path.read_text(encoding="utf-8")
        check("pw_secret" not in daily_txt and "[REDACTED]" in daily_txt, "Daily fields redaction failed")

        perf_rows = forced_router.read_recent_perf(limit=10, date_str="2026-11-25")
        check(len(perf_rows) == 1, f"Expected 1 perf row, got {len(perf_rows)}")
        check("super_secret_tok" not in perf_rows[0].args and "[REDACTED]" in perf_rows[0].args, "Perf args redaction failed")
        check(
            perf_rows[0].error_detail is not None and perf_rows[0].error_detail.get("api_key") == "[REDACTED]",
            f"Perf error_detail redaction failed: {perf_rows[0].error_detail}",
        )
        check(perf_rows[0].profiler_tree == sample_trace.profiler_tree, "Perf profiler_tree round-trip mismatch")
    finally:
        forced_router.close()

    no_sbx_router = FlightLogRouter(
        obs_dir.join("flight_nosbx"),
        config=FlightLogConfig(respect_sandbox=False),
        env={TEST_SANDBOX_ENV_KEY: "1"},
    )
    check(no_sbx_router.enabled, "respect_sandbox=False must override sandbox flag")
    no_sbx_router.close()

    blocker = obs_dir.join("blocked_root")
    blocker.path.write_text("file_blocks_dir", encoding="utf-8")
    failopen_router = FlightLogRouter(blocker, config=FlightLogConfig(respect_sandbox=False))
    failopen_router.record_perf(sample_trace)
    failopen_router.close()

    ring = ProfilerRingBuffer(maxlen=3)
    for ms_val in (10.0, 20.0, 30.0, 40.0):
        ring.record(
            ExecutionTraceRecord(
                ts_utc="2026-11-25T12:00:00Z",
                epoch_ms=1795521600000,
                trace_id="tr-ring",
                daemon_boot_id="",
                pid=os.getpid(),
                task_id="core.status",
                args=(),
                caller_mode="cli",
                caller_cwd=str(obs_dir),
                executed_hot=True,
                exit_code=0,
                ok=True,
                duration_ms=ms_val,
                profiler_tree=ProfilerNodeSnapshot(
                    name="Root",
                    self_ms=0.0,
                    total_ms=ms_val,
                    calls=1,
                    children=(ProfilerNodeSnapshot(name="Dispatch", self_ms=ms_val, total_ms=ms_val, calls=1),),
                ),
            )
        )
    recents = ring.recent(limit=2)
    check([rec.duration_ms for rec in recents] == [30.0, 40.0], f"RingBuffer eviction/recent mismatch: {recents}")
    summary = ring.summarize()
    by_task = summary.get("by_task")
    top_phases = summary.get("top_phases")
    check(
        isinstance(by_task, dict)
        and isinstance(by_task.get("core.status"), dict)
        and by_task["core.status"]["count"] == 3
        and by_task["core.status"]["latest_ms"] == 40.0
        and by_task["core.status"]["max_ms"] == 40.0
        and by_task["core.status"]["avg_ms"] == 30.0,
        f"Unexpected ring summary by_task: {summary}",
    )
    check(isinstance(top_phases, dict) and "Dispatch" in top_phases, f"Missing top_phases: {summary}")

    conc_path = obs_dir.join("concurrent_rotator.jsonl")
    worker_code = (
        "import sys\n"
        "from core.foundation import HostPath, LogRotator\n"
        "rot = LogRotator(HostPath(sys.argv[1]), max_bytes=256, max_history_files=4)\n"
        "wid = int(sys.argv[2])\n"
        "try:\n"
        "    for idx in range(25):\n"
        "        rot.append_jsonl({'worker': wid, 'seq': idx, 'pad': 'abcdefghij'})\n"
        "finally:\n"
        "    rot.close()\n"
    )
    env_cp = os.environ.copy()
    env_cp["PYTHONPATH"] = os.pathsep.join(sys.path)
    procs = [
        subprocess.Popen(
            [sys.executable, "-B", "-W", "error::ResourceWarning", "-c", worker_code, str(conc_path), str(wid)],
            env=env_cp,
            creationflags=subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0,
        )
        for wid in range(3)
    ]
    for proc in procs:
        check(proc.wait(timeout=15.0) == 0, "Concurrent LogRotator worker failed")
    check_rot = LogRotator(conc_path, max_bytes=256, max_history_files=4)
    try:
        raw_lines = check_rot.read_tail_lines(limit=200)
        check(len(raw_lines) > 0, "Concurrent LogRotator produced empty log")
        for ln in raw_lines:
            parsed_obj = json.loads(ln)
            check(isinstance(parsed_obj, dict) and "worker" in parsed_obj and "seq" in parsed_obj, f"Corrupt line: {ln}")
    finally:
        check_rot.close()


def _verify_foundation_primitives_errors_proc(tmp_root: Path) -> None:
    ws_hp = HostPath(tmp_root / "ws_found")
    ws_hp.path.mkdir(parents=True, exist_ok=True)

    check(safe_exception_summary(_ToxicStrError()) == "_ToxicStrError: <unprintable exception>", "Toxic str leak")
    detail = ErrorDetail(ErrorCode.BUSINESS_FAILURE, "boom", remediation="retry")
    fb_detail = detail.with_fallback_task("mod.task")
    check(fb_detail.source_task == "mod.task" and fb_detail.code == ErrorCode.BUSINESS_FAILURE, "ErrorDetail fallback failed")
    y_err = YscbError(ErrorCode.SECURITY_GATED, "denied", source_task="sec.op")
    check(y_err.detail.code == ErrorCode.SECURITY_GATED and "denied" in safe_exception_summary(y_err), "YscbError detail mismatch")

    tok_a = CancellationToken()
    tok_b = CancellationToken()
    cb_events: list[tuple[bool, str]] = []
    unreg = tok_a.register_callback(lambda p, r: cb_events.append((p, r)))
    unreg()
    tok_a.register_callback(lambda p, r: cb_events.append((p, r)))
    combined, unbind_comb = CancellationToken.combine(tok_a, tok_b)
    try:
        tok_b.cancel(preempted=True, reason="preempt_now")
        check(combined.is_cancelled and combined.is_preempted and combined.reason == "preempt_now", "combine failed")
        try:
            combined.raise_if_cancelled()
        except TaskCancelledException as exc:
            check(exc.detail.code == ErrorCode.TASK_PREEMPTED, f"Expected TASK_PREEMPTED, got {exc.detail.code}")
        else:
            raise AssertionError("Expected TaskCancelledException")
    finally:
        unbind_comb()
    tok_a.cancel(reason="manual_stop")
    check(cb_events == [(False, "manual_stop")], f"Unexpected cancel callbacks: {cb_events}")

    dg = DeadlineGuard.from_timeout_ms(250, cancel_token=CancellationToken())
    rem = dg.remaining_ms()
    check(rem is not None and 0 < rem <= 250, f"Unexpected remaining_ms: {rem}")

    assert_raises_val_error(lambda: HostPath("relative/path"))
    assert_raises_val_error(lambda: ws_hp.join("..", "escape"))
    assert_raises_val_error(lambda: ws_hp.join("bad:stream"))
    check(safe_realpath(str(ws_hp)) == str(ws_hp), f"safe_realpath diverged on HostPath: {safe_realpath(str(ws_hp))!r}")
    with mock.patch("core.foundation.primitives.IS_WINDOWS", True):
        with mock.patch("core.foundation.primitives.os.path.realpath", return_value="\\\\?\\C:\\ws\\sub"):
            check(safe_realpath("C:\\ws\\sub") == "C:\\ws\\sub", "safe_realpath must strip transient Windows drive prefix")
            check(safe_realpath("\\\\?\\C:\\ws\\sub") == "\\\\?\\C:\\ws\\sub", "safe_realpath must preserve explicit extended drive input")
        with mock.patch("core.foundation.primitives.os.path.realpath", return_value="\\\\?\\UNC\\srv\\share\\f.txt"):
            check(safe_realpath("\\\\srv\\share\\f.txt") == "\\\\srv\\share\\f.txt", "safe_realpath must strip transient Windows UNC prefix")
        with mock.patch("core.foundation.primitives.os.path.realpath", return_value="\\\\?\\Volume{1234-5678}\\sub"):
            check(safe_realpath("C:\\ws\\sub") == "\\\\?\\Volume{1234-5678}\\sub", "safe_realpath must preserve Volume GUID paths")
    if IS_WINDOWS:
        assert_raises_val_error(lambda: ws_hp.join("CON"))
    rel_resolved = ws_hp.resolve_caller_relative("sub/item.txt")
    check(rel_resolved == ws_hp.join("sub", "item.txt"), "resolve_caller_relative mismatch")

    mod_id = ModuleId("alpha_mod")
    tid = TaskId("alpha_mod.run")
    eid = EventId("alpha_mod.evt")
    check(tid.module_id == mod_id and eid.module_id == mod_id, "module_id property mismatch")
    for bad_id in ("", "bad/slash", "no_dot", ".lead", "trail."):
        assert_raises_val_error(lambda v=bad_id: TaskId(v))
        assert_raises_val_error(lambda v=bad_id: EventId(v))
    assert_raises_val_error(lambda: ModuleId("a.b"))

    orig_sigint = signal.getsignal(signal.SIGINT)
    hits: list[str] = []
    guard = SignalWakeupGuard(
        (signal.SIGINT,),
        lambda: hits.append("first"),
        on_second_signal=lambda: hits.append("second"),
    )
    try:
        guard.install()
        signal.raise_signal(signal.SIGINT)
        wait_until(lambda: "first" in hits, timeout_sec=1.5)
        signal.raise_signal(signal.SIGINT)
        wait_until(lambda: "second" in hits, timeout_sec=1.5)
        check(hits == ["first", "second"], f"SignalWakeupGuard hits mismatch: {hits}")
    finally:
        guard.close()
        if signal.getsignal(signal.SIGINT) is not orig_sigint:
            signal.signal(signal.SIGINT, orig_sigint)
    check(signal.getsignal(signal.SIGINT) is orig_sigint, "SignalWakeupGuard failed to restore SIGINT")
    ctx_hits: list[int] = []
    with SignalWakeupGuard((signal.SIGINT,), lambda: ctx_hits.append(1)):
        signal.raise_signal(signal.SIGINT)
        wait_until(lambda: len(ctx_hits) == 1, timeout_sec=1.5)
    if signal.getsignal(signal.SIGINT) is not orig_sigint:
        signal.signal(signal.SIGINT, orig_sigint)
    check(signal.getsignal(signal.SIGINT) is orig_sigint, "Context manager failed to restore SIGINT")

    tree = ManagedProcessTree(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        cwd=ws_hp,
    )
    try:
        check(tree.pid > 0, "Invalid ManagedProcessTree pid")
        check(is_process_alive(tree.pid), "Child should be alive")
        start_tag = get_process_start_tag(tree.pid)
        check(isinstance(start_tag, str) and len(start_tag) > 0, f"Invalid start tag: {start_tag!r}")
        tree.snapshot_descendants()
        check(tree.poll() is None, "Sleep child exited prematurely")
    finally:
        tree.terminate_tree(grace_sec=0.5)
        if tree.poll() is None:
            tree.kill_tree_now()
    wait_until(lambda: not is_process_alive(tree.pid), timeout_sec=3.0)

    det_pid = spawn_detached([sys.executable, "-c", "import time; time.sleep(30)"], cwd=ws_hp)
    try:
        check(det_pid > 0 and is_process_alive(det_pid), "spawn_detached child not alive")
    finally:
        try:
            os.kill(det_pid, signal.SIGTERM)
        except OSError:
            pass
    wait_until(lambda: not is_process_alive(det_pid), timeout_sec=3.0)


def _verify_managed_process_tree_capture_output(suite_root: Path) -> None:
    cap_dir = HostPath(suite_root / "proc_capture_probe")
    cap_dir.path.mkdir(parents=True, exist_ok=True)
    assert_raises_val_error(
        lambda: ManagedProcessTree(
            [sys.executable, "-c", "pass"],
            cwd=cap_dir,
            inherit_tty=True,
            capture_output=True,
        )
    )
    with ManagedProcessTree(
        [sys.executable, "-c", "import sys; sys.stdout.write('cap_out'); sys.stderr.write('cap_err')"],
        cwd=cap_dir,
        capture_output=True,
    ) as tree:
        check(tree.stdout_pipe is not None and tree.stderr_pipe is not None, "Expected captured pipes")
        raw_out = tree.stdout_pipe.read()
        raw_err = tree.stderr_pipe.read()
        deadline = time.monotonic() + 5.0
        while tree.poll() is None and time.monotonic() < deadline:
            time.sleep(0.01)
        check(tree.poll() == 0, f"Expected clean child exit, got {tree.poll()}")
        check(raw_out == b"cap_out" and raw_err == b"cap_err", f"Unexpected pipe capture: {raw_out!r} / {raw_err!r}")
        tree.close_pipes()
        tree.close_pipes()

    assert_raises_val_error(
        lambda: ManagedProcessTree(
            [sys.executable, "-c", "pass"],
            cwd=cap_dir,
            inherit_tty=True,
            pipe_stdin=True,
        )
    )
    with ManagedProcessTree(
        [sys.executable, "-c", "import sys; data = sys.stdin.buffer.read(); sys.stdout.buffer.write(data[::-1])"],
        cwd=cap_dir,
        capture_output=True,
        pipe_stdin=True,
    ) as stdin_tree:
        check(stdin_tree.stdin_pipe is not None and stdin_tree.stdout_pipe is not None)
        stdin_tree.stdin_pipe.write(b"\x01\x02hello\xff")
        stdin_tree.stdin_pipe.close()
        echoed = stdin_tree.stdout_pipe.read()
        deadline2 = time.monotonic() + 5.0
        while stdin_tree.poll() is None and time.monotonic() < deadline2:
            time.sleep(0.01)
        check(stdin_tree.poll() == 0 and echoed == b"\xffolleh\x02\x01", f"Unexpected stdin pipe echo: {echoed!r}")
        stdin_tree.close_pipes()

    check("CARGO_HOME" in TOOLCHAIN_ENV_ALLOWLIST and "SSH_AUTH_SOCK" in TOOLCHAIN_ENV_ALLOWLIST)
    filtered_tc = extract_toolchain_env(
        {
            "CARGO_HOME": "/opt/cargo",
            "ssh_auth_sock": "/tmp/agent.sock",
            "GIT_SSH_COMMAND": "ssh -i key",
            "AWS_SECRET_ACCESS_KEY": "must_strip",
            "GITHUB_TOKEN": "ghp_strip",
            "PYTHONPATH": "/hijack",
            "_YSCB_INTERNAL": "1",
            "YSCB_LOCALE": "en",
            "BAD=KEY": "1",
            "BAD\x00KEY": "1",
        }
    )
    check(
        filtered_tc == {"CARGO_HOME": "/opt/cargo", "ssh_auth_sock": "/tmp/agent.sock", "GIT_SSH_COMMAND": "ssh -i key"},
        f"Unexpected extract_toolchain_env result: {filtered_tc}",
    )
    with mock.patch.dict(
        os.environ,
        {
            "CARGO_HOME": "/tmp/tc_cargo",
            "SSH_AUTH_SOCK": "/tmp/tc_sock",
            "PROCESSOR_ARCHITECTURE": "AMD64",
            "PROCESSOR_ARCHITEW6432": "AMD64",
            "AWS_SECRET_ACCESS_KEY": "drop_me",
            "PYTHONPATH": "/tmp/drop_py",
            "_YSCB_SECRET_FLAG": "1",
        },
        clear=False,
    ):
        iso_default = build_isolated_python_env()
        iso_tc = build_isolated_python_env(include_toolchain_env=True)
        check("CARGO_HOME" not in iso_default and "SSH_AUTH_SOCK" not in iso_default)
        check(
            iso_default.get("PROCESSOR_ARCHITECTURE") == "AMD64"
            and iso_default.get("PROCESSOR_ARCHITEW6432") == "AMD64",
            f"Windows architecture env vars must survive build_isolated_python_env: {iso_default}",
        )
        check(iso_tc.get("CARGO_HOME") == "/tmp/tc_cargo" and iso_tc.get("SSH_AUTH_SOCK") == "/tmp/tc_sock")
        for env_map in (iso_default, iso_tc):
            check(
                "AWS_SECRET_ACCESS_KEY" not in env_map
                and "PYTHONPATH" not in env_map
                and "_YSCB_SECRET_FLAG" not in env_map
                and env_map.get("PYTHONNOUSERSITE") == "1"
            )

    check(is_sensitive_key("api_token") and is_sensitive_key("MySecretKey") and is_sensitive_key("_yscb_auth"))
    check((not is_sensitive_key("endpoint")) and (not is_sensitive_key("")))
    bad_key_obj: object = 123
    assert_raises_val_error(lambda: is_sensitive_key(bad_key_obj))
    check(SECRET_FIELD_METADATA_KEY == "yscb_secret" and callable(secret_field))


def _verify_foundation_glob_and_prefreeze_regressions() -> None:
    check(compile_posix_glob_matcher("[^]")("^") is True, "Single caret bracket class failed")
    check(compile_posix_glob_matcher("[^]n]ote1.txt")("note1.txt") is True, "Literal caret+bracket class failed")
    check(compile_posix_glob_matcher("[--0]")(".") is True, "Leading dash ASCII range failed")
    check(compile_posix_glob_matcher("**/a/**/a/**/b")("a/a/a/a/c") is False, "Linear glob DP non-match failed")
    adv_glob_fn = compile_posix_glob_matcher("pkg/*a*a*a*a*a*a*a*a*b")
    t0_glob = time.perf_counter()
    matched_adv = adv_glob_fn("pkg/" + ("a" * 80) + "c")
    dt_glob_ms = (time.perf_counter() - t0_glob) * 1000.0
    check(matched_adv is False and dt_glob_ms < 100.0, f"Multi-star glob exceeded linear budget: {dt_glob_ms:.2f}ms")
    check(adv_glob_fn("pkg/" + ("a" * 40) + "b") is True, "Expected positive multi-star glob match")
    cls_glob_fn = compile_posix_glob_matcher("dir/[!a-c]?[0-9][")
    check(cls_glob_fn("dir/dx7[") is True and cls_glob_fn("dir/ax7[") is False and cls_glob_fn("dir/d/7[") is False)
    assert_raises_val_error(lambda: compile_posix_glob_matcher("dir/[z-a]"))
    _verify_glob_redact_and_hf_toolchain_regressions()
    _verify_signal_wakeup_guard_nonmain_and_sigterm()
    _verify_semver_revision_mro_generics_and_negated_glob()


def _verify_glob_redact_and_hf_toolchain_regressions() -> None:
    lead_m = compile_posix_glob_matcher("sub/item.txt", preserve_leading_slash=True)
    check(lead_m("sub/item.txt") is True and lead_m("/sub/item.txt") is False)
    root_m = compile_posix_glob_matcher("/**", preserve_leading_slash=True)
    non_str_obj: object = 42
    check(root_m(non_str_obj) is False)  # runtime fast-path guard against non-str

    mix_spec = CliRedactionFlagSpec(
        sensitive_flags=frozenset({"--approve"}),
        non_value_flags=frozenset({"--local"}),
        two_token_value_flags=frozenset({"--host-dir"}),
        known_eq_flags=frozenset({"--local", "--approve", "--host-dir"}),
    )
    red_eq = redact_cli_args(["config", "set", "mymod", "api_token", "--local=true", "SUPER_SECRET_ALPHA"], flag_spec=mix_spec)
    check("SUPER_SECRET_ALPHA" not in red_eq and "[REDACTED]" in red_eq, f"Leaked secret in {red_eq}")
    red_named = redact_cli_args(["config", "set", "--module", "mymod", "--key", "api.token", "--value", "NAMED_SECRET_VAL"])
    check("NAMED_SECRET_VAL" not in " ".join(red_named) and "--value" in red_named, f"Named config set redaction failed: {red_named}")
    red_dash = redact_cli_args(["config", "set", "mymod", "api.token", "-p@ssTokenDash"])
    check("-p@ssTokenDash" not in " ".join(red_dash), f"Dash-prefixed secret leaked: {red_dash}")
    tc_at = extract_toolchain_env({"HF_ENDPOINT": "https://u:p@ssSecretAt@hf.example.com/v1"})
    check("ssSecretAt" not in tc_at.get("HF_ENDPOINT", ""), f"@-in-password leaked: {tc_at}")
    red_mix = redact_cli_args(
        ["--approve=deadbeef", "--host-dir", "/tmp/ws", "config", "set", "--local", "mymod", "custom_field", "SUPER_SECRET_BETA"],
        flag_spec=mix_spec,
    )
    check("SUPER_SECRET_BETA" not in red_mix and "[REDACTED]" in red_mix, f"Leaked secret in {red_mix}")

    tc_env = extract_toolchain_env(
        {
            "HF_ENDPOINT": "https://user_cred:secret_pw@hf-mirror.example.com/custom",
            "HF_HUB_OFFLINE": "1",
            "UNLISTED_RANDOM_SECRET": "nope",
        }
    )
    check(tc_env.get("HF_ENDPOINT") == "https://hf-mirror.example.com/custom", f"Unexpected HF_ENDPOINT: {tc_env}")
    check(tc_env.get("HF_HUB_OFFLINE") == "1" and "UNLISTED_RANDOM_SECRET" not in tc_env)


def _verify_signal_wakeup_guard_nonmain_and_sigterm() -> None:
    empty_guard = SignalWakeupGuard((), lambda: None)
    empty_guard.close()
    wakeup_threads = [t for t in threading.enumerate() if t.name == "yscb-sig-wakeup" and t.is_alive()]
    check(not wakeup_threads, f"Zero-signal SignalWakeupGuard leaked threads: {wakeup_threads}")

    probe_code = "\n".join((
        "import os, signal, sys, threading",
        "from core.foundation import SignalWakeupGuard",
        "hits = []",
        "g = SignalWakeupGuard((int(signal.SIGTERM),), lambda: hits.append(1))",
        "g.install()",
        "if signal.getsignal(signal.SIGTERM) == signal.SIG_DFL:",
        "    sys.exit(2)",
        "t = threading.Thread(target=g.close)",
        "t.start(); t.join(timeout=5.0)",
        "os.kill(os.getpid(), signal.SIGTERM)",
        "sys.exit(0)",
    ))
    if not IS_WINDOWS:
        src_root = str(CORE_SRC_ROOT)
        cp = subprocess.run(
            [sys.executable, "-B", "-W", "error::ResourceWarning", "-c", probe_code],
            env={**os.environ, "PYTHONPATH": src_root},
            capture_output=True,
            text=True,
            timeout=15.0,
            check=False,
        )
        check(
            cp.returncode == -int(signal.SIGTERM),
            f"Process must terminate via SIGTERM after install()+non-main close(), got rc={cp.returncode}, stderr={cp.stderr!r}",
        )



_TGenBox = TypeVar("_TGenBox")


@dataclass(frozen=True, slots=True)
class _GenericBasePayload(Generic[_TGenBox]):
    item: _TGenBox
    token: str = secret_field(default="hidden")


@dataclass(frozen=True, slots=True)
class _DerivedIntPayload(_GenericBasePayload[int]):
    label: str = "ok"


def _verify_semver_revision_mro_generics_and_negated_glob() -> None:
    vc_lt = VersionConstraint.parse("<2.0.0")
    check(vc_lt.satisfies(SemVer4.parse("2.0.0.build")) is False, "Expected <2.0.0 to reject 2.0.0.build")
    check(vc_lt.satisfies(SemVer4.parse("2.0.0.0")) is False, "Expected <2.0.0 to reject 2.0.0.0")
    check(vc_lt.satisfies(SemVer4.parse("2.0.0.1")) is False, "Expected <2.0.0 to reject 2.0.0.1")
    vc_lt4 = VersionConstraint.parse("<2.0.0.2")
    check(vc_lt4.satisfies(SemVer4.parse("2.0.0.build")) is True and vc_lt4.satisfies(SemVer4.parse("2.0.0.1-rc1")) is True)
    check(vc_lt4.satisfies(SemVer4.parse("2.0.0.1")) is True and vc_lt4.satisfies(SemVer4.parse("2.0.0.2")) is False)
    rev_pre = SemVer4.parse("1.2.3.1-alpha.1")
    base_rel = SemVer4.parse("1.2.3.0")
    check(rev_pre > base_rel and SemVer4.parse("1.2.3.1") > rev_pre and base_rel > SemVer4.parse("1.2.3.0-beta.1"))
    check(
        VersionConstraint.parse("<1.2.3.0").satisfies(rev_pre) is False
        and VersionConstraint.parse(">=1.2.3.0").satisfies(rev_pre) is True
        and VersionConstraint.parse("<=1.2.3.0").satisfies(rev_pre) is False
    )

    neg_cls = compile_posix_glob_matcher("[!]a]")
    check(neg_cls("b") is True and neg_cls("]") is False and neg_cls("a") is False)
    caret_note = compile_posix_glob_matcher("[^]n]ote1.txt")
    check(caret_note("^ote1.txt") is True and caret_note("]ote1.txt") is True and caret_note("note1.txt") is True and caret_note("xote1.txt") is False)
    caret_pair = compile_posix_glob_matcher("[^][b]")
    check(caret_pair("^b") is True and caret_pair("]b") is False)

    mixed_red = redact_cli_args(["config", "set", "--module", "alpha", "--key", "api_secret", "PLAIN_MIXED_SECRET"])
    check("PLAIN_MIXED_SECRET" not in " ".join(mixed_red) and "[REDACTED]" in mixed_red, f"Mixed config set leaked: {mixed_red}")

    decoded_box = DataclassCodec.decode(_DerivedIntPayload, {"item": 42, "token": "sec", "label": "tag"})
    check(isinstance(decoded_box, _DerivedIntPayload) and decoded_box.item == 42 and decoded_box.label == "tag")
    bad_box_failed = False
    try:
        _ = DataclassCodec.decode(_DerivedIntPayload, {"item": "not-an-int", "token": "sec", "label": "tag"})
    except YscbError as exc_b:
        bad_box_failed = exc_b.detail.code == ErrorCode.CODEC_VALIDATION_FAILED
    check(bad_box_failed, "Expected Generic[T] MRO int field to reject string value")
    exp_sc = SchemaExporter.export(_DerivedIntPayload)
    props_sc = exp_sc.get("properties")
    check(isinstance(props_sc, Mapping) and isinstance(props_sc.get("item"), Mapping) and props_sc["item"].get("type") == "integer")
    check(isinstance(props_sc, Mapping) and isinstance(props_sc.get("token"), Mapping) and props_sc["token"].get("x-yscb-secret") is True)



@dataclass(frozen=True, slots=True)
class _MapSchemaDto:
    bool_map: dict[bool, int] = field(default_factory=dict)
    lit_map: dict[Literal["fast", "safe"], str] = field(default_factory=dict)


def _verify_cli_slot_redaction_and_map_schema(tmp_root: Path) -> None:
    red_key_first = redact_cli_args(["config", "set", "--key", "api_secret", "mymod", "SECRET_PAYLOAD_99"])
    check(
        "mymod" in red_key_first and "SECRET_PAYLOAD_99" not in " ".join(red_key_first),
        f"Expected mymod preserved and secret value redacted: {red_key_first}",
    )
    red_local_toggle = redact_cli_args(["config", "set", "--local", "--no-local", "mymod", "token_key", "VAL_PUBLIC"])
    check("VAL_PUBLIC" not in " ".join(red_local_toggle), f"Expected secret key redaction: {red_local_toggle}")

    map_sc = SchemaExporter.export(_MapSchemaDto)
    m_props = map_sc.get("properties")
    check(isinstance(m_props, Mapping), f"Expected properties map: {map_sc}")
    if isinstance(m_props, Mapping):
        bm_sc = m_props.get("bool_map")
        lm_sc = m_props.get("lit_map")
        check(
            isinstance(bm_sc, Mapping) and isinstance(bm_sc.get("propertyNames"), Mapping),
            f"Expected propertyNames on dict[bool, int]: {bm_sc}",
        )
        check(
            isinstance(lm_sc, Mapping) and isinstance(lm_sc.get("propertyNames"), Mapping),
            f"Expected propertyNames on dict[Literal, str]: {lm_sc}",
        )

    early_val_red = redact_cli_args(["config", "set", "--value", "EARLY_SECRET_VAL", "mymod", "api_token"])
    early_eq_red = redact_cli_args(["config", "set", "--value=EARLY_EQ_SECRET", "mymod", "api_token"])
    check(
        "EARLY_SECRET_VAL" not in " ".join(early_val_red)
        and "EARLY_EQ_SECRET" not in " ".join(early_eq_red),
        f"Early --value flag before sensitive positional key leaked: {early_val_red} / {early_eq_red}",
    )
    dash_end_rng = compile_posix_glob_matcher("[+--]")
    check(
        dash_end_rng("+") is True
        and dash_end_rng(",") is True
        and dash_end_rng("-") is True
        and dash_end_rng(".") is False,
        "Character range ending in '-' ([+--]) failed to match '+', ',', '-' cleanly",
    )
    sec_export = SchemaExporter.export(_DerivedIntPayload)
    sec_props = sec_export.get("properties")
    check(
        isinstance(sec_props, Mapping)
        and isinstance(sec_props.get("token"), Mapping)
        and "default" not in sec_props["token"],
        f"Non-empty secret_field default must be omitted from SchemaExporter: {sec_props}",
    )

    assert_raises_val_error(lambda: compile_posix_glob_matcher("[a--]"))
    assert_raises_val_error(lambda: compile_posix_glob_matcher("[!a--]"))
    assert_raises_val_error(lambda: compile_posix_glob_matcher("[a--b]"))

    ext_victim_dir = tmp_root / "external_log_victim"
    ext_victim_dir.mkdir(parents=True, exist_ok=True)
    old_victim_jsonl = ext_victim_dir / "1999-01-01.jsonl"
    old_victim_jsonl.write_text('{"keep": true}\n', encoding="utf-8")
    old_epoch = time.time() - 86400 * 400
    os.utime(old_victim_jsonl, (old_epoch, old_epoch))
    guarded_logs_dir = tmp_root / "symlink_guarded_logs"
    guarded_logs_dir.mkdir(parents=True, exist_ok=True)
    sym_ok = True
    try:
        os.symlink(str(ext_victim_dir), str(guarded_logs_dir / "daily"), target_is_directory=True)
    except (OSError, NotImplementedError):
        sym_ok = False
    if sym_ok:
        guarded_router = FlightLogRouter(
            HostPath(guarded_logs_dir),
            config=FlightLogConfig(enabled=True, retention_days=1, respect_sandbox=False),
        )
        try:
            expect_yscb_code(lambda: guarded_router.daily_log_path(), ErrorCode.ACCESS_DENIED)
            guarded_router.record_daily(
                DailyEventRecord(
                    ts_utc="2026-12-02T00:00:00Z",
                    epoch_ms=1796169600000,
                    kind="IN",
                    trace_id="tr_sym",
                    daemon_boot_id="",
                    pid=1,
                    exec_mode="cold",
                    module="core",
                )
            )
        finally:
            guarded_router.close()
        check(
            old_victim_jsonl.is_file() and not (ext_victim_dir / "2026-12-02.jsonl").exists(),
            "External directory behind symlinked daily log subdir must neither be written to nor pruned",
        )

    chained_red = redact_cli_args(["--use-token", "--token", "SUPER_SECRET_GAMMA", "--enable-secret", "--password=PW_DELTA"])
    check(
        "SUPER_SECRET_GAMMA" not in chained_red and "PW_DELTA" not in chained_red and "--use-token" in chained_red,
        f"Adjacent sensitive-stem boolean flag leaked subsequent secret value: {chained_red}",
    )
    desc_glob = compile_posix_glob_matcher("foo/**", allow_dir_prefix=True, require_trailing_descendant=True)
    check(
        desc_glob("foo") is False and desc_glob("foo/bar") is True and desc_glob("foo/bar/baz") is True,
        "Trailing '**' with allow_dir_prefix=True and require_trailing_descendant=True must reject bare base 'foo'",
    )

    @dataclass(frozen=True, slots=True)
    class _FwdDictKeySchemaSample:
        by_int: dict[int, str]
        by_mod: dict[ModuleId, int]

    fwd_exported = SchemaExporter.export(_FwdDictKeySchemaSample)
    fwd_defs = fwd_exported.get("$defs", {})
    fwd_root = fwd_defs.get("_FwdDictKeySchemaSample", fwd_exported)
    fwd_props = fwd_root.get("properties", {}) if isinstance(fwd_root, dict) else {}
    check(
        isinstance(fwd_props.get("by_int"), dict)
        and fwd_props["by_int"].get("propertyNames", {}).get("x-yscb-vo") == "int_key"
        and isinstance(fwd_props.get("by_mod"), dict)
        and fwd_props["by_mod"].get("propertyNames", {}).get("x-yscb-vo") == "ModuleId",
        f"SchemaExporter failed to unwrap ForwardRef dict key types under postponed annotations: {fwd_props}",
    )

    # Verify URL query parameter secret redaction and nested generic dataclass encoding
    url_redacted = redact_cli_args(
        [
            "curl",
            "https://api.example.com/v1?access_token=QUERY_SECRET_ALPHA&page=1",
            "https://bob:INLINE_PW_BETA@api.example.com/path?x=1",
        ]
    )
    check(
        all("QUERY_SECRET_ALPHA" not in arg and "INLINE_PW_BETA" not in arg for arg in url_redacted),
        f"URL query parameter or inline userinfo secret leaked in redact_cli_args: {url_redacted}",
    )

    _GenValT = TypeVar("_GenValT")

    @dataclass(frozen=True, slots=True)
    class _GenericBox(Generic[_GenValT]):
        mapping: dict[str, _GenValT]

    @dataclass(frozen=True, slots=True)
    class _GenericEnvelope:
        box: _GenericBox[int]

    encoded_gen = DataclassCodec.encode(_GenericEnvelope(box=_GenericBox(mapping={"count": 7})))
    decoded_gen = DataclassCodec.decode(_GenericEnvelope, encoded_gen, localns={"_GenericBox": _GenericBox})
    check(
        isinstance(encoded_gen, Mapping)
        and encoded_gen.get("box") == {"mapping": {"count": 7}}
        and decoded_gen.box.mapping == {"count": 7},
        f"Generic dataclass round-trip failed: {encoded_gen} -> {decoded_gen}",
    )

    @dataclass(frozen=True, slots=True)
    class _WithCallableField:
        version: int
        cb: Optional[Callable[[int], str]] = None

    got_callable_codec_err = False
    try:
        DataclassCodec.encode(_WithCallableField(version=1))
    except YscbError as cb_exc:
        got_callable_codec_err = cb_exc.detail.code == ErrorCode.CODEC_VALIDATION_FAILED
    check(got_callable_codec_err, "Expected YscbError(CODEC_VALIDATION_FAILED) for Callable[[int], str] dataclass field")

    # Verify MemoryTrackingGuard per-instance ownership (nested guard does not stop outer guard's tracemalloc)
    tracemalloc_was_on = tracemalloc.is_tracing()
    if tracemalloc_was_on:
        tracemalloc.stop()
    try:
        with MemoryTrackingGuard(True):
            check(tracemalloc.is_tracing(), "Outer MemoryTrackingGuard must start tracemalloc")
            with MemoryTrackingGuard(True):
                check(tracemalloc.is_tracing(), "Inner MemoryTrackingGuard must keep tracemalloc active")
            check(tracemalloc.is_tracing(), "Inner MemoryTrackingGuard must not stop outer guard's tracemalloc")
        check(not tracemalloc.is_tracing(), "Outer MemoryTrackingGuard must stop tracemalloc on exit")
    finally:
        if tracemalloc_was_on and not tracemalloc.is_tracing():
            tracemalloc.start()



def _verify_foundation_dag_primitive() -> None:
    import core.foundation as foundation_mod
    import core.surface.sdk as sdk_mod
    from core.foundation import CompiledDag, DagCycleError, DagNodeSpec, compile_dag

    check(
        sdk_mod.CompiledDag is CompiledDag
        and sdk_mod.DagCycleError is DagCycleError
        and sdk_mod.DagNodeSpec is DagNodeSpec
        and sdk_mod.compile_dag is compile_dag
        and foundation_mod.compile_dag is compile_dag,
        "core.foundation and core.surface.sdk must export identical DAG symbols",
    )

    empty_dag = compile_dag(())
    check(
        empty_dag.order == ()
        and empty_dag.waves == ()
        and empty_dag.reverse_order == ()
        and empty_dag.has_cycle is False
        and empty_dag.cycle == (),
        f"Empty DAG contract mismatch: {empty_dag}",
    )
    for fn in (
        empty_dag.rank,
        empty_dag.direct_dependencies,
        empty_dag.direct_dependents,
        empty_dag.ancestors,
        empty_dag.descendants,
    ):
        try:
            fn("missing")
        except KeyError:
            pass
        else:
            raise AssertionError("Unknown node query on CompiledDag must raise KeyError")

    specs_base = (
        DagNodeSpec(id="A"),
        DagNodeSpec(id="B", after=("A",), sealed=True),
        DagNodeSpec(id="C", after=("A",), before=("B",)),
    )
    permutations = (
        specs_base,
        (specs_base[2], specs_base[1], specs_base[0]),
        (specs_base[1], specs_base[0], specs_base[2]),
    )
    for perm in permutations:
        dag = compile_dag(perm)
        check(
            dag.order == ("A", "C", "B")
            and dag.waves == (("A",), ("C",), ("B",))
            and dag.reverse_order == ("B", "C", "A")
            and dag.has_cycle is False
            and dag.cycle == ()
            and dag.rank("A") == 0
            and dag.rank("C") == 1
            and dag.rank("B") == 2
            and dag.direct_dependencies("B") == frozenset({"A", "C"})
            and dag.direct_dependents("A") == frozenset({"B", "C"})
            and dag.ancestors("B") == frozenset({"A", "C"})
            and dag.descendants("A") == frozenset({"B", "C"}),
            f"Interposed DAG mismatch for permutation {perm}: {dag}",
        )

    diamond = compile_dag(
        (
            DagNodeSpec(id="merge", after=("left", "right", "left")),
            DagNodeSpec(id="right", after=("root",), before=("merge",)),
            DagNodeSpec(id="left", after=("root",)),
            DagNodeSpec(id="root", before=("left", "right")),
        )
    )
    check(
        diamond.order == ("root", "left", "right", "merge")
        and diamond.waves == (("root",), ("left", "right"), ("merge",))
        and diamond.direct_dependencies("merge") == frozenset({"left", "right"}),
        f"Diamond/parallel-edge DAG mismatch: {diamond}",
    )

    hetero_key_dag = compile_dag(
        (DagNodeSpec(id="b"), DagNodeSpec(id="a"), DagNodeSpec(id="c")),
        key_fn=lambda k: 0 if k == "c" else ("z" if k == "a" else (1, k)),
    )
    check(hetero_key_dag.order == ("c", "a", "b"), f"Heterogeneous sort key order mismatch: {hetero_key_dag.order}")

    cyc_nodes = (
        DagNodeSpec(id="A", after=("B",)),
        DagNodeSpec(id="D", after=("A",)),
        DagNodeSpec(id="B", after=("D",)),
    )
    for perm in (cyc_nodes, tuple(reversed(cyc_nodes))):
        try:
            compile_dag(perm)
        except DagCycleError as exc:
            check(exc.cycle == ("A", "D", "B", "A"), f"Unexpected deterministic cycle: {exc.cycle}")
        else:
            raise AssertionError("Cyclic DAG with on_cycle='error' must raise DagCycleError")

    for self_node in (DagNodeSpec(id="S", after=("S",)), DagNodeSpec(id="S", before=("S",))):
        try:
            compile_dag((self_node,))
        except DagCycleError as exc:
            check(exc.cycle == ("S", "S"), f"Self-cycle mismatch: {exc.cycle}")
        else:
            raise AssertionError("Self-dependency must raise DagCycleError")

    degraded = compile_dag(
        (
            DagNodeSpec(id="ok"),
            DagNodeSpec(id="x", after=("y", "ok")),
            DagNodeSpec(id="y", after=("x",)),
        ),
        on_cycle="append_remaining",
    )
    check(
        degraded.has_cycle is True
        and degraded.cycle == ("x", "y", "x")
        and degraded.order == ("ok", "x", "y")
        and degraded.waves == (("ok",), ("x", "y"))
        and degraded.ancestors("x") == frozenset({"ok", "y"})
        and "x" not in degraded.ancestors("x")
        and "x" not in degraded.descendants("x"),
        f"Degraded cycle DAG mismatch: {degraded}",
    )

    for bad_specs in (
        (DagNodeSpec(id="S", sealed=True, before=("X",)), DagNodeSpec(id="X")),
        (DagNodeSpec(id="S", sealed=True), DagNodeSpec(id="X", after=("S",))),
        (DagNodeSpec(id="X", after=("missing",)),),
        (DagNodeSpec(id="X"), DagNodeSpec(id="X")),
    ):
        try:
            compile_dag(bad_specs)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected ValueError for invalid DAG specs: {bad_specs}")

    ignored = compile_dag(
        (DagNodeSpec(id="S", sealed=True, before=("ghost",)), DagNodeSpec(id="A", after=("ghost",))),
        missing_target="ignore",
    )
    check(ignored.order == ("A", "S"), f"missing_target='ignore' mismatch: {ignored}")

    for bad_call in (
        lambda: compile_dag((DagNodeSpec(id="a"),), key_fn=lambda _k: True),  # type: ignore[arg-type,return-value]
        lambda: compile_dag((DagNodeSpec(id="a"),), missing_target="bad"),  # type: ignore[arg-type]
        lambda: compile_dag((DagNodeSpec(id="a"),), on_cycle="bad"),  # type: ignore[arg-type]
        lambda: DagNodeSpec(id=[]),  # type: ignore[arg-type]
        lambda: DagCycleError(("A",)),
        lambda: DagCycleError(("A", "B")),
    ):
        try:
            bad_call()
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid DAG input/policy must raise ValueError")



@dataclass(frozen=True, slots=True)
class _CyclicCodecNode:
    name: str
    children: tuple[_CyclicCodecNode, ...] = ()


def _verify_proc_memory_and_public_env() -> None:
    # 1. Host memory & PID RSS primitives
    my_rss = read_pid_rss_kb(os.getpid())
    if sys.platform.startswith("linux") or IS_WINDOWS or sys.platform == "darwin":
        check(my_rss > 0, f"Expected positive RSS for current PID, got {my_rss}")
    for bad_pid in (0, -1, True, "123", 999_999_999):
        check(read_pid_rss_kb(bad_pid) == 0, f"Invalid/missing PID {bad_pid!r} must fail-open to 0")  # type: ignore[arg-type]

    host_mem = read_host_memory_info()
    if sys.platform.startswith("linux") or IS_WINDOWS:
        check(
            isinstance(host_mem, HostMemorySnapshot)
            and host_mem.total_kb > 0
            and 0 <= host_mem.available_kb <= host_mem.total_kb
            and 0.0 <= host_mem.available_ratio <= 1.0,
            f"Unexpected HostMemorySnapshot: {host_mem!r}",
        )

    check("YSCB_AGENT_MODEL" in PUBLIC_ENV_ALLOWLIST, "YSCB_AGENT_MODEL missing from PUBLIC_ENV_ALLOWLIST")
    with unittest.mock.patch.dict(os.environ, {"YSCB_AGENT_MODEL": "claude-4"}, clear=False):
        check(read_public_env_value("YSCB_AGENT_MODEL") == "claude-4")


def _verify_reparse_point_filter_and_shared_primitives(base_root: Path) -> None:
    import stat as _stat
    import types as _types
    from core.foundation import primitives as prim_mod

    # 1. Windows reparse point tag filtering: block SYMLINK/MOUNT_POINT, allow OneDrive/WOF cloud placeholders
    reparse_bit = 0x0400
    st_posix_link = _types.SimpleNamespace(st_mode=_stat.S_IFLNK | 0o777, st_file_attributes=0, st_reparse_tag=0)
    st_regular = _types.SimpleNamespace(st_mode=_stat.S_IFREG | 0o644, st_file_attributes=0, st_reparse_tag=0)
    st_win_symlink = _types.SimpleNamespace(
        st_mode=_stat.S_IFDIR | 0o755, st_file_attributes=reparse_bit, st_reparse_tag=WIN_IO_REPARSE_TAG_SYMLINK
    )
    st_win_mount = _types.SimpleNamespace(
        st_mode=_stat.S_IFDIR | 0o755, st_file_attributes=reparse_bit, st_reparse_tag=WIN_IO_REPARSE_TAG_MOUNT_POINT
    )
    st_onedrive_cloud = _types.SimpleNamespace(
        st_mode=_stat.S_IFREG | 0o644, st_file_attributes=reparse_bit, st_reparse_tag=0x9000001A
    )
    st_wof_compressed = _types.SimpleNamespace(
        st_mode=_stat.S_IFREG | 0o644, st_file_attributes=reparse_bit, st_reparse_tag=0x80000017
    )
    st_unknown_reparse = _types.SimpleNamespace(
        st_mode=_stat.S_IFREG | 0o644, st_file_attributes=reparse_bit, st_reparse_tag=0
    )

    check(is_stat_symlink_or_reparse(st_posix_link) is True, "POSIX symlink must always return True")  # type: ignore[arg-type]
    check(is_stat_symlink_or_reparse(st_regular) is False, "Regular file must return False")  # type: ignore[arg-type]
    with unittest.mock.patch.object(prim_mod, "IS_WINDOWS", True):
        check(is_stat_symlink_or_reparse(st_win_symlink) is True, "IO_REPARSE_TAG_SYMLINK must return True")  # type: ignore[arg-type]
        check(is_stat_symlink_or_reparse(st_win_mount) is True, "IO_REPARSE_TAG_MOUNT_POINT must return True")  # type: ignore[arg-type]
        check(is_stat_symlink_or_reparse(st_onedrive_cloud) is False, "OneDrive cloud placeholder must return False")  # type: ignore[arg-type]
        check(is_stat_symlink_or_reparse(st_wof_compressed) is False, "WOF compressed placeholder must return False")  # type: ignore[arg-type]
        check(is_stat_symlink_or_reparse(st_unknown_reparse) is False, "Unknown/zero reparse tag must return False")  # type: ignore[arg-type]
        check(is_stat_symlink_or_reparse(st_regular) is False, "Regular file on Windows must return False")  # type: ignore[arg-type]

    probe_file = base_root / "reparse_probe_regular.txt"
    probe_file.write_text("ok", encoding="utf-8")
    check(is_path_symlink_or_reparse(probe_file) is False, "Regular path must return False")
    check(is_path_symlink_or_reparse(base_root / "does_not_exist_probe") is False, "Missing path must return False")

    # 3. Shared JSON / VO / TypeAlias primitives
    check(strict_parse_json_value("[1, true, {\"k\": \"v\"}]") == [1, True, {"k": "v"}])
    check(strict_parse_json_value("42") == 42)
    assert_raises_val_error(lambda: strict_parse_json_value('{"a": 1, "a": 2}'))
    assert_raises_val_error(lambda: strict_parse_json_value("NaN"))
    assert_raises_val_error(lambda: strict_parse_json_value("Infinity"))
    assert_raises_val_error(lambda: reject_nonfinite_json_constant("NaN"))
    check(ModuleId in SCALAR_VO_TYPES and EnvHash in SCALAR_VO_TYPES and len(SCALAR_VO_TYPES) == 11)
    check(isinstance(TYPE_ALIAS_TYPES, tuple))



class TestFoundation(LogicalTestFixture):
    """Unit tests for core.foundation."""

    def test_codec_contracts(self) -> None:
        _verify_codec_contracts()

    def test_cyclic_dataclass_active_memo_dc_plans(self) -> None:
        from core.foundation import codec as codec_mod

        tree = _CyclicCodecNode(
            "root",
            tuple(_CyclicCodecNode(f"c{i}", (_CyclicCodecNode(f"leaf{i}"),)) for i in range(6)),
        )
        orig_classify = codec_mod._classify_dc_field_plan
        calls: list[str] = []

        def _spy_classify(name: str, is_req: bool, getter: object, raw_type: object) -> object:
            calls.append(name)
            return orig_classify(name, is_req, getter, raw_type)  # type: ignore[arg-type]

        with unittest.mock.patch.object(codec_mod, "_classify_dc_field_plan", side_effect=_spy_classify):
            raw = DataclassCodec.encode_typed(_CyclicCodecNode, tree)
            check(len(calls) == 2, f"Expected 1 plan compile (2 fields) on encode, got {len(calls)} calls")
            calls.clear()
            decoded = DataclassCodec.decode(_CyclicCodecNode, raw)
            check(len(calls) == 2, f"Expected 1 plan compile (2 fields) on decode, got {len(calls)} calls")
        check(decoded == tree, "Cyclic tree round-trip mismatch")
        check(codec_mod._CodecMetadataCache.instance().active.dc_plans is None, "active.dc_plans must reset to None")

    def test_value_objects_and_env_policy(self) -> None:
        _verify_value_objects_and_env_policy()

    def test_schema_exporter(self) -> None:
        _verify_schema_exporter()

    def test_observability_rotator_locale_telemetry(self) -> None:
        _verify_observability_rotator_locale_telemetry(self.temp_dir)

    def test_foundation_primitives_errors_proc(self) -> None:
        _verify_foundation_primitives_errors_proc(self.temp_dir)

    def test_managed_process_tree_capture_output(self) -> None:
        _verify_managed_process_tree_capture_output(self.temp_dir)

    def test_foundation_glob_and_prefreeze_regressions(self) -> None:
        _verify_foundation_glob_and_prefreeze_regressions()

    def test_cli_slot_redaction_and_map_schema(self) -> None:
        _verify_cli_slot_redaction_and_map_schema(self.temp_dir)

    def test_foundation_dag_primitive(self) -> None:
        _verify_foundation_dag_primitive()

    def test_proc_memory_and_public_env(self) -> None:
        _verify_proc_memory_and_public_env()

    def test_reparse_point_filter_and_shared_primitives(self) -> None:
        _verify_reparse_point_filter_and_shared_primitives(self.temp_dir)

    def test_health_check_dto_negative_validation(self) -> None:
        from dataclasses import FrozenInstanceError
        from core.foundation.health import HEALTH_CHECK_SEVERITIES

        for sev in HEALTH_CHECK_SEVERITIES:
            it = HealthCheckItem(code="CHK_OK", severity=sev, message="healthy")
            res = HealthCheckResult(status=sev, summary="summary", items=(it,))
            self.assertEqual(res.status, sev)
            self.assertEqual(res.items, (it,))
        with self.assertRaises(FrozenInstanceError):
            HealthCheckItem(code="C", severity="ok", message="m").code = "X"  # type: ignore[misc]

        for bad_kwargs in (
            {"code": "", "severity": "ok", "message": "m"},
            {"code": "   ", "severity": "ok", "message": "m"},
            {"code": 123, "severity": "ok", "message": "m"},
            {"code": "C", "severity": "critical", "message": "m"},
            {"code": "C", "severity": "", "message": "m"},
            {"code": "C", "severity": "ok", "message": ""},
            {"code": "C", "severity": "ok", "message": "   "},
            {"code": "C", "severity": "ok", "message": "m", "remediation_cmd": ""},
            {"code": "C", "severity": "ok", "message": "m", "remediation_cmd": 99},
        ):
            with self.assertRaises(ValueError, msg=f"Expected ValueError for {bad_kwargs}"):
                HealthCheckItem(**bad_kwargs)  # type: ignore[arg-type]

        for bad_res_kwargs in (
            {"status": "bad", "summary": "s"},
            {"status": "", "summary": "s"},
            {"status": "ok", "summary": ""},
            {"status": "ok", "summary": "   "},
            {"status": "ok", "summary": "s", "items": ["not-item"]},
            {"status": "ok", "summary": "s", "items": ("not-item",)},
            {"status": "ok", "summary": "s", "items": 42},
        ):
            with self.assertRaises(ValueError, msg=f"Expected ValueError for {bad_res_kwargs}"):
                HealthCheckResult(**bad_res_kwargs)  # type: ignore[arg-type]

        self.assertEqual(HealthCheckInput().remote, False)
        self.assertEqual(HealthCheckInput(remote=True).remote, True)
        for bad_remote in (1, 0, "true", None):
            with self.assertRaises(ValueError, msg=f"Expected ValueError for remote={bad_remote!r}"):
                HealthCheckInput(remote=bad_remote)  # type: ignore[arg-type]

    def test_observability_streams_and_tty_isolation(self) -> None:
        assert_raises_val_error(lambda: guard_standard_streams(allow_interactive_tty=1).__enter__())  # type: ignore[arg-type]
        fake_root_out = io.StringIO()
        fake_in = io.StringIO("line_one\nsecret_tok\n")
        orig_out, orig_in = sys.stdout, sys.stdin
        try:
            sys.stdout = fake_root_out
            sys.stdin = fake_in
            with guard_standard_streams() as cap_outer:
                sys.stdout.write("captured_main")
                with self.assertRaises(io.UnsupportedOperation):
                    _ = sys.stdout.fileno()
                with self.assertRaises(io.UnsupportedOperation):
                    _ = sys.stdout.buffer
                other_err: list[BaseException] = []

                def _peer_thread() -> None:
                    try:
                        sys.stdout.write("peer_passthrough")
                    except BaseException as exc:
                        other_err.append(exc)

                t = threading.Thread(target=_peer_thread)
                t.start()
                t.join(timeout=2.0)
                check(not other_err, f"Peer thread failed: {other_err}")
                with guard_standard_streams(allow_interactive_tty=True) as cap_tty:
                    tty_write_stdout("tty_prompt:")
                    check(cap_tty.getvalue() == "", "Interactive TTY passthrough should not capture")
                sys.stdout.write("_after_tty")
                check(cap_outer.getvalue() == "captured_main_after_tty")
            check(sys.stdout is fake_root_out, "sys.stdout must restore when guard count reaches 0")
            check(fake_root_out.getvalue() == "peer_passthroughtty_prompt:")
            check(tty_read_stdin_line("p1:") == "line_one")
            check(tty_read_stdin_secret("p2:") == "secret_tok")
            check(tty_read_stdin_line("") == "")
        finally:
            sys.stdout = orig_out
            sys.stdin = orig_in

    def test_errors_cancel_and_env_policy_boundaries(self) -> None:
        check(is_fatal_error_code(ErrorCode.EVENT_CYCLE_DETECTED) is True)
        check(is_fatal_error_code(ErrorCode.CONFIG_INVALID) is False)
        check(bool(EventCycleError("evt cycle").detail.remediation))
        check(bool(CallCycleError("call cycle").detail.remediation))
        for code, expected_cls in (
            (ErrorCode.TASK_CANCELLED, TaskCancelledException),
            (ErrorCode.EVENT_CYCLE_DETECTED, EventCycleError),
            (ErrorCode.CALL_CYCLE_DETECTED, CallCycleError),
            (ErrorCode.CONFIG_INVALID, YscbError),
        ):
            with self.assertRaises(expected_cls):
                ErrorDetail(code, "boom").raise_as_exception()
        assert_raises_val_error(lambda: ErrorDetail("NOT_ENUM", "m"))  # type: ignore[arg-type]
        assert_raises_val_error(lambda: ErrorDetail(ErrorCode.CONFIG_INVALID, 123))  # type: ignore[arg-type]
        assert_raises_val_error(lambda: ErrorDetail(ErrorCode.CONFIG_INVALID, "m", remediation=1))  # type: ignore[arg-type]

        assert_raises_val_error(lambda: ProgressEvent("s", completed=True, total=1))  # type: ignore[arg-type]
        assert_raises_val_error(lambda: ProgressEvent("s", completed=0, total=INT64_MAX + 1))
        assert_raises_val_error(lambda: clamp_positive_sec(1.0, min_sec=5.0, max_sec=2.0))
        check(clamp_positive_sec(None, default_sec=3.5, min_sec=1.0, max_sec=10.0) == 3.5)
        dl = DeadlineGuard.from_timeout_ms(10)
        time.sleep(0.03)
        expect_yscb_code(lambda: dl.remaining_ms(expired_message="probe"), ErrorCode.TASK_TIMEOUT)

        norm_env = normalize_upper_env({"ci": "1", "  ": "x", "Agent_Id": "v"})
        check(norm_env.get("CI") == "1" and norm_env.get("AGENT_ID") == "v")
        check(resolve_explicit_caller_mode_token({"YSCB_CALLER_MODE": "agent"}) == "agent")
        check(resolve_explicit_caller_mode_token({"YSCB_CALLER_MODE": "invalid"}) == "__unknown__")
        check(resolve_explicit_caller_mode_token({}) == "")
        check(detect_host_dialect_from_env({"CURSOR_AGENT": "1"}) == "nouns-cursor")
        check(detect_host_dialect_from_env({}) is None)
        check(matches_ci_env({"GITHUB_ACTIONS": "true"}) is True and matches_ci_env({"CI": "false"}) is False)
        check(matches_agent_env({"CLAUDECODE": "1"}) is True and matches_agent_env({}) is False)
        refs: dict[str, int] = {"a": 2}
        check(decrement_ref_count(refs, "a") == 1 and refs["a"] == 1)
        check(decrement_ref_count(refs, "a") == 0 and "a" not in refs)
        check(decrement_ref_count(refs, "missing") == 0 and decrement_ref_count(refs, "") == 0)

        def _sys_exit() -> None:
            raise SystemExit(2)

        def _kb_int() -> None:
            raise KeyboardInterrupt()

        invoke_observer_safely(_sys_exit)
        with self.assertRaises(KeyboardInterrupt):
            invoke_observer_safely(_kb_int)
        check({"yscb.config.json", "yscb.config.local.json", "yscb.py", ".gitignore"} == HOST_CONTROL_FILENAMES)
        ts_utc, epoch_ms = now_utc_and_epoch_ms()
        check(ts_utc.endswith("Z") and isinstance(epoch_ms, int) and epoch_ms > 0)

    def test_conditional_value_redaction_and_uninjected_flight_log(self) -> None:
        assert_raises_val_error(
            lambda: ConditionalValueRedactionRule(
                command_sequences=(),
                positional_slots=("key", "val"),
                key_slot="key",
                value_slot="val",
                slot_flags={},
            )
        )
        assert_raises_val_error(
            lambda: ConditionalValueRedactionRule(
                command_sequences=(("vault", "put"),),
                positional_slots=("key", "val"),
                key_slot="missing",
                value_slot="val",
                slot_flags={},
            )
        )
        custom_rule = ConditionalValueRedactionRule(
            command_sequences=(("vault", "put"),),
            positional_slots=("name", "payload"),
            key_slot="name",
            value_slot="payload",
            slot_flags={"--name": "name", "--payload": "payload"},
            force_redact_true_flags=frozenset({"--encrypted"}),
            force_redact_false_flags=frozenset({"--plain"}),
        )
        custom_spec = CliRedactionFlagSpec(
            non_value_flags=frozenset({"--encrypted", "--plain"}),
            two_token_value_flags=frozenset({"--name", "--payload"}),
            known_eq_flags=frozenset({"--name", "--payload", "--encrypted", "--plain"}),
            conditional_value_rules=(custom_rule,),
        )
        red_custom = redact_cli_args(["vault", "put", "api_token", "MY_SECRET_XYZ"], flag_spec=custom_spec)
        check("MY_SECRET_XYZ" not in red_custom and "[REDACTED]" in red_custom)
        red_enc = redact_cli_args(["vault", "put", "--encrypted", "public_key", "ENC_SECRET"], flag_spec=custom_spec)
        check("ENC_SECRET" not in red_enc and "[REDACTED]" in red_enc)

        logs_dir = HostPath(self.temp_dir / "uninjected_flight_logs")
        router = FlightLogRouter(logs_dir, config=FlightLogConfig(enabled=True, respect_sandbox=False))
        try:
            router.record_perf(
                ExecutionTraceRecord(
                    ts_utc="2026-12-02T00:00:00Z",
                    epoch_ms=1796169600000,
                    trace_id="tr_default_red",
                    daemon_boot_id="boot01",
                    pid=os.getpid(),
                    task_id="core.config.set",
                    args=("config", "set", "--value", "UNINJECTED_SECRET_777", "mod_a", "api_token"),
                    caller_mode="cli",
                    caller_cwd=str(self.temp_dir),
                    executed_hot=False,
                    exit_code=0,
                    ok=True,
                    duration_ms=1.2,
                    rss_kb=1024,
                    rss_delta_kb=0,
                    mem_tracked=False,
                    dispatched_tasks=("core.config.set",),
                )
            )
        finally:
            router.close()
        perf_file = logs_dir.path / "perf" / "2026-12-02.jsonl"
        perf_text = perf_file.read_text(encoding="utf-8")
        check("UNINJECTED_SECRET_777" not in perf_text and "[REDACTED]" in perf_text)
