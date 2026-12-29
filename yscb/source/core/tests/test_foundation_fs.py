"""Domain tests for core.foundation, core.filesystem.fs, and core.execution.{event,lifecycle,rpc}."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import json
import math
import os
from pathlib import Path
import signal
import socket
import struct
import subprocess
import sys
import threading
import tempfile
import time
import unittest.mock
import tracemalloc
from typing import Annotated, Callable, Generic, Literal, Mapping, Optional, Sequence, TypeVar, Union
from unittest import mock

from core.execution.event import (
    CausalLineage,
    DoubleBufferedEventQueue,
    EventMetadata,
    EventOrdering,
    RawEventRecord,
    TaskLocalOutbox,
    hop_conflicts,
)
from core.execution.lifecycle import (
    ColdTurnRunner,
    ContainerState,
    LifoResourceStack,
    StepExecutionResult,
    TurnEngine,
    TurnExecutionReport,
    TurnKind,
    TurnScope,
    WorkerContainerLifecycle,
)
from core.execution.rpc import (
    FrameKind,
    InboundCallHandler,
    MAX_FRAME_BYTES,
    MultiplexedChannel,
    RpcServerListener,
    accept_worker_handshake,
    bind_loopback_ephemeral,
    connect_and_handshake,
)
from core.execution.runtime import WORKER_AUTH_ENV_KEY, sanitize_caller_env
from core.filesystem.fs import (
    ensure_private_dir,
    sync_tree_from_manifest,
    FileLock,
    IGNORED_FS_PREFIXES,
    PollingDirectoryWatcher,
    atomic_write_bytes,
    atomic_write_json,
    hash_nofollow_regular_sha256,
    is_contained_nonsymlink_path,
    is_symlink_or_reparse,
    read_json_dict,
    resolve_contained_subpath,
    try_resolve_contained_subpath,
)
from core.foundation import (
    compile_posix_glob_matcher,
    CancellationToken,
    DaemonLogRecord,
    DailyEventRecord,
    DataclassCodec,
    DeadlineGuard,
    EnvHash,
    ErrorCode,
    ErrorDetail,
    EventId,
    ExecutionTraceRecord,
    FORCE_FLIGHT_LOGS_ENV_KEY,
    FlightLogConfig,
    FlightLogRouter,
    HOST_DIR_ENV_KEY,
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
    ROOT_DIR_ENV_KEY,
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
    TaskCancelledException,
    TaskId,
    VersionConstraint,
    YscbError,
    build_isolated_python_env,
    clone_strict_json_object,
    decode_profiler_snapshot,
    extract_toolchain_env,
    get_process_start_tag,
    infer_sequence_element_dataclass,
    is_process_alive,
    is_sensitive_key,
    read_process_rss_kb,
    redact_cli_args,
    redact_sensitive_value,
    render_profiler_tree,
    secret_field,
    require_pure_bool,
    require_pure_int,
    safe_exception_summary,
    safe_realpath,
    sanitize_utf8_text,
    spawn_detached,
    strict_parse_json_object,
)
from _harness import assert_raises_val_error, check, expect_yscb_code, wait_until
from _paths import CORE_SRC_ROOT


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
class _Wave12VoBundleDto:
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


def _verify_wave12_value_objects_and_env() -> None:
    check(PRIVATE_ENV_PREFIX == "_YSCB_", f"Unexpected PRIVATE_ENV_PREFIX: {PRIVATE_ENV_PREFIX!r}")
    check(WORKER_AUTH_ENV_KEY.startswith(PRIVATE_ENV_PREFIX), "WORKER_AUTH_ENV_KEY must carry PRIVATE_ENV_PREFIX")
    for priv_key in (
        WORKER_AUTH_ENV_KEY,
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
    sanitized = sanitize_caller_env(
        {
            WORKER_AUTH_ENV_KEY: "forged_auth",
            WORKER_AUTH_ENV_KEY.lower(): "forged_lower",
            TREE_ID_ENV_KEY: "forged_tree",
            TEST_SANDBOX_ENV_KEY: "1",
            f"{PRIVATE_ENV_PREFIX}INJECTED": "blocked",
            "YSCB_LOCALE": "en,zh",
            "YSCB_OFFLINE": "1",
            "UNLISTED_RANDOM_VAR": "dropped",
        }
    )
    check(sanitized == {"YSCB_LOCALE": "en,zh", "YSCB_OFFLINE": "1"}, f"sanitize_caller_env leak: {sanitized}")

    wave12_codes = (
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
    for err_code in wave12_codes:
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

    vo_bundle = _Wave12VoBundleDto(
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
    vo_wire = DataclassCodec.encode_object(vo_bundle, expected_type=_Wave12VoBundleDto)
    check(vo_wire["version"] == "2.1.0.0" and type(vo_wire["gen"]) is int and vo_wire["gen"] == 7, f"Unexpected VO wire format: {vo_wire}")
    vo_round = DataclassCodec.decode(_Wave12VoBundleDto, vo_wire)
    check(vo_round == vo_bundle, "Wave 1.2 VO bundle DataclassCodec round-trip mismatch")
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
    obs_dir = HostPath(tmp_root / "ws_obs_wave12")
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
        any("test_foundation_fs.py:" in c for c in init_node.callers),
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
    red_argv = redact_cli_args(raw_argv)
    check(raw_argv[2] == "tok_sep", "redact_cli_args must not mutate input list")
    check(red_argv[0] == "--approve=[REDACTED]" and red_argv[2] == "[REDACTED]" and red_argv[4] == "[REDACTED]", f"Flag redaction failed: {red_argv}")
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
        check(forced_router.module_log_path("knowledge-db").path.name == "knowledge-db.jsonl")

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


def _try_create_symlink_or_junction(link_path: Path, target_path: Path, *, is_dir: bool) -> bool:
    try:
        link_path.symlink_to(target_path, target_is_directory=is_dir)
        return True
    except OSError:
        if not IS_WINDOWS or not is_dir:
            return False
        res = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(target_path)],
            check=False,
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return res.returncode == 0


def _verify_filesystem_fs(tmp_root: Path) -> None:
    fs_root = HostPath(tmp_root / "ws_fs_root")
    outside_root = HostPath(tmp_root / "outside_fs_root")
    fs_root.path.mkdir(parents=True, exist_ok=True)
    outside_root.path.mkdir(parents=True, exist_ok=True)

    json_target = resolve_contained_subpath(fs_root, "cfg", "settings.json")
    atomic_write_json(json_target, {"version": 2, "items": ["a", "b"]})
    loaded_json = read_json_dict(fs_root, "cfg", "settings.json")
    check(loaded_json == {"version": 2, "items": ["a", "b"]}, f"Atomic JSON mismatch: {loaded_json}")

    bin_target = resolve_contained_subpath(fs_root, "cfg", "blob.bin")
    atomic_write_bytes(bin_target, b"hello-sha256")
    digest = hash_nofollow_regular_sha256(str(bin_target))
    check(len(digest) == 64, f"Unexpected sha256 digest: {digest}")

    corrupt_target = resolve_contained_subpath(fs_root, "cfg", "corrupt.json")
    atomic_write_bytes(corrupt_target, b"{not_valid_json")
    check(read_json_dict(corrupt_target) is None, "Corrupt JSON must return None")

    assert_raises_val_error(lambda: resolve_contained_subpath(fs_root, "..", "outside"))
    check(try_resolve_contained_subpath(fs_root, "..", "outside") is None, "Escape subpath must return None")
    check(is_contained_nonsymlink_path(fs_root, bin_target), "Normal file containment check failed")
    check(not is_contained_nonsymlink_path(fs_root, outside_root), "Outside path passed containment")

    secret_file = outside_root.path / "secret.txt"
    secret_file.write_text("secret", encoding="utf-8")
    link_dir = fs_root.path / "escape_dir"
    if _try_create_symlink_or_junction(link_dir, outside_root.path, is_dir=True):
        try:
            check(is_symlink_or_reparse(str(link_dir)), "Reparse/symlink not detected")
            check(not is_contained_nonsymlink_path(fs_root, link_dir, is_dir=True), "Symlink dir passed containment")
            check(
                not is_contained_nonsymlink_path(fs_root, link_dir / "secret.txt"),
                "Symlink intermediate passed containment",
            )
        finally:
            if IS_WINDOWS:
                os.rmdir(link_dir)
            else:
                link_dir.unlink(missing_ok=True)

    locks_dir = resolve_contained_subpath(fs_root, "locks")
    lock_file_path = resolve_contained_subpath(locks_dir, "domain_res.lock")
    lk_main = FileLock(lock_file_path)
    lk_peer = FileLock(lock_file_path)
    check(lk_main.acquire(shared=False, blocking=False), "Initial exclusive lock failed")
    try:
        try:
            lk_main.acquire(shared=False, blocking=False)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Same-instance double acquire must raise RuntimeError")
        check(not lk_peer.acquire(shared=False, blocking=False), "Non-blocking lock succeeded while held")
        expect_yscb_code(lambda: lk_peer.acquire(shared=False, blocking=True, timeout_sec=0.0), ErrorCode.TASK_TIMEOUT)
        lk_main.downgrade_to_shared()
        check(lk_main.is_shared, "Lock should be shared after downgrade")
        check(lk_peer.acquire(shared=True, blocking=False), "Peer shared lock failed while downgraded")
        lk_peer.release()
        lk_main.upgrade_to_exclusive()
        check(not lk_main.is_shared, "Lock should be exclusive after upgrade")
    finally:
        if lk_peer.is_acquired:
            lk_peer.release()
        if lk_main.is_acquired:
            lk_main.release()
    child_lock_script = (
        "import sys, time\n"
        "from core.filesystem.fs import FileLock\n"
        "from core.foundation import HostPath\n"
        "lk = FileLock(HostPath(sys.argv[1]))\n"
        "if not lk.acquire(shared=False, blocking=False):\n"
        "    raise SystemExit(2)\n"
        "try:\n"
        "    with open(sys.argv[2], 'w', encoding='utf-8') as f: f.write('held')\n"
        "    while not open_ok(sys.argv[3]): time.sleep(0.02)\n"
        "finally:\n"
        "    lk.release()\n"
    ).replace(
        "while not open_ok(sys.argv[3])",
        "import os\n    while not os.path.exists(sys.argv[3])",
    )
    held_marker = fs_root.path / "child_held.flag"
    release_marker = fs_root.path / "child_release.flag"
    env_cp = os.environ.copy()
    env_cp["PYTHONPATH"] = os.pathsep.join(sys.path)
    lock_proc = subprocess.Popen(
        [sys.executable, "-B", "-W", "error::ResourceWarning", "-c", child_lock_script, str(lock_file_path), str(held_marker), str(release_marker)],
        env=env_cp,
        creationflags=subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0,
    )
    try:
        wait_until(lambda: held_marker.exists(), timeout_sec=5.0)
        check(not lk_peer.acquire(shared=False, blocking=False), "Cross-process lock must fail while child holds it")
        release_marker.write_text("go", encoding="utf-8")
        check(lock_proc.wait(timeout=5.0) == 0, "Lock holder child failed")
        check(lk_peer.acquire(shared=False, blocking=True, timeout_sec=2.0), "Lock acquire failed after child exited")
    finally:
        if lk_peer.is_acquired:
            lk_peer.release()
        if lock_proc.poll() is None:
            lock_proc.kill()
            lock_proc.wait(timeout=3.0)

    watch_dir = fs_root.join("watch_root")
    watch_dir.path.mkdir(parents=True, exist_ok=True)
    ignored_sub = watch_dir.path / (IGNORED_FS_PREFIXES[0] + "scratch")
    ignored_sub.mkdir(parents=True, exist_ok=True)
    suppressed_file = watch_dir.join("echo_skip.txt")
    normal_file = watch_dir.join("tracked.txt")
    batches: list[frozenset[HostPath]] = []
    batch_evt = threading.Event()
    suppressed_flag = [True]

    def _on_watch(paths: frozenset[HostPath]) -> None:
        batches.append(paths)
        batch_evt.set()

    def _is_suppressed(p: HostPath, _m: int, _s: int, _i: int) -> bool:
        return suppressed_flag[0] and p == suppressed_file

    explicit_ignored = frozenset({"build", ".cache", "node_modules"})
    watcher = PollingDirectoryWatcher(
        (watch_dir,),
        _on_watch,
        debounce_sec=0.04,
        poll_interval_sec=0.02,
        is_suppressed=_is_suppressed,
        ignored_dir_names=explicit_ignored,
    )
    watcher.start()
    try:
        (ignored_sub / "temp.txt").write_text("ignored", encoding="utf-8")
        atomic_write_bytes(suppressed_file, b"suppressed_v1")
        time.sleep(0.15)
        check(not batches, f"Ignored/suppressed writes triggered watcher: {batches}")

        suppressed_flag[0] = False
        resynced = watcher.resync_paths((watch_dir,))
        check(not resynced or suppressed_file not in resynced, f"Spurious resync leakage: {resynced}")
        batches.clear()
        batch_evt.clear()

        atomic_write_bytes(normal_file, b"real_change")
        check(batch_evt.wait(timeout=2.5), "Watcher did not emit debounced batch")
        seen_paths = {p for batch in batches for p in batch}
        check(normal_file in seen_paths, f"Normal file missing in watcher batches: {seen_paths}")
        check(normal_file in watcher.tracked_paths, "Normal file missing from tracked_paths")

        batches.clear()
        batch_evt.clear()
        pruned_targets: list[HostPath] = []
        for pruned_name in sorted(explicit_ignored):
            pruned_dir = watch_dir.path / pruned_name / "nested"
            pruned_dir.mkdir(parents=True, exist_ok=True)
            pruned_file = HostPath(pruned_dir / "ignored_artifact.txt")
            atomic_write_bytes(pruned_file, b"derived_noise")
            pruned_targets.append(pruned_file)
        time.sleep(0.15)
        check(not batches, f"Pruned directories triggered watcher: {batches}")
        resynced_pruned = watcher.resync_paths((watch_dir,))
        for p_target in pruned_targets:
            check(p_target not in watcher.tracked_paths, f"Pruned file leaked into tracked_paths: {p_target}")
            check(p_target not in resynced_pruned, f"Pruned file leaked into resync_paths: {p_target}")
    finally:
        watcher.stop()

    anc_watch_dir = fs_root.join("build", "watched_app")
    anc_watch_dir.path.mkdir(parents=True, exist_ok=True)
    anc_tracked_file = anc_watch_dir.join("main.py")
    anc_nested_build_file = anc_watch_dir.join("build", "out.bin")
    check(
        is_contained_nonsymlink_path(
            anc_watch_dir,
            anc_tracked_file,
            ignored_dir_names=explicit_ignored,
        ),
        "Ancestor directory named 'build' above watch root must not be pruned",
    )
    check(
        not is_contained_nonsymlink_path(
            anc_watch_dir,
            anc_nested_build_file,
            ignored_dir_names=explicit_ignored,
        ),
        "Relative child directory named 'build' under watch root must be pruned",
    )
    anc_batches: list[frozenset[HostPath]] = []
    anc_evt = threading.Event()

    def _on_anc_watch(paths: frozenset[HostPath]) -> None:
        anc_batches.append(paths)
        anc_evt.set()

    anc_watcher = PollingDirectoryWatcher(
        (anc_watch_dir,),
        _on_anc_watch,
        debounce_sec=0.04,
        poll_interval_sec=0.02,
        ignored_dir_names=explicit_ignored,
    )
    anc_watcher.start()
    try:
        atomic_write_bytes(anc_tracked_file, b"print_free = 1\n")
        check(anc_evt.wait(timeout=2.5), "Watcher under ancestor 'build/' failed to emit event")
        anc_seen = {p for batch in anc_batches for p in batch}
        check(anc_tracked_file in anc_seen, f"Expected main.py under ancestor 'build/': {anc_seen}")
        check(anc_tracked_file in anc_watcher.tracked_paths, "main.py missing from ancestor-build watcher tracked_paths")
    finally:
        anc_watcher.stop()


class _SampleStepExecutor:
    def __init__(self, *, fail_event: bool = False) -> None:
        self.calls: list[str] = []
        self._fail_event = fail_event

    def run_primary_step(self, request: str, turn: TurnScope) -> StepExecutionResult[str]:
        self.calls.append(f"primary:{request}")
        turn.scoped_stack.push_closeable("primary.res", lambda: self.calls.append("close:primary"))
        outbox = TaskLocalOutbox(TaskId("demo.primary"), CausalLineage())
        outbox.stage(EventId("demo.ev"), {"item": request}, ordering=EventOrdering.ORDERED)
        return StepExecutionResult(ok=True, outcome=f"done:{request}", committed_events=outbox.drain_committed())

    def run_event_step(self, batch: object, turn: TurnScope) -> Sequence[StepExecutionResult[str]]:
        _ = batch
        self.calls.append("event")
        if self._fail_event:
            diag = ErrorDetail(ErrorCode.BUSINESS_FAILURE, "event failed", source_task="demo.sub")
            turn.record_event_diagnostic(diag)
            return (StepExecutionResult(ok=False, error=diag, fatal_abort_turn=True),)
        return (StepExecutionResult(ok=True, outcome="sub_ok"),)

    def finalize_turn_events(self, _turn: TurnScope, *, abort_only: bool = False) -> Optional[ErrorDetail]:
        self.calls.append(f"finalize:{abort_only}")
        return None


class _CustomFatalBaseError(BaseException):
    pass


def _verify_event_and_lifecycle(tmp_root: Path) -> None:
    _ = tmp_root
    ev_u = EventId("mod.unord")
    ev_o = EventId("mod.ord")
    ev_meta = EventMetadata(ev_o, _CodecLeafDto, ordering=EventOrdering.ORDERED, description="ordered ev")
    check(ev_meta.event_id == ev_o and ev_meta.ordering == EventOrdering.ORDERED, "EventMetadata mismatch")

    queue = DoubleBufferedEventQueue()
    check(not queue.has_pending, "New queue should be empty")
    lin_root = CausalLineage().advance(EventId("mod.seed"), workspace_scope="ws_a")
    rec_first = RawEventRecord(ev_o, TaskId("mod.emit"), {"seq": 1}, EventOrdering.ORDERED, lin_root)
    rec_u_first = RawEventRecord(ev_u, TaskId("mod.emit"), {"k": "a"}, EventOrdering.UNORDERED, lin_root)
    rec_u_second = RawEventRecord(ev_u, TaskId("mod.emit"), {"k": "b"}, EventOrdering.UNORDERED, lin_root)
    rec_second = RawEventRecord(ev_o, TaskId("mod.emit"), {"seq": 2}, EventOrdering.ORDERED, lin_root)
    queue.append_committed((rec_first, rec_u_first, rec_u_second, rec_second))
    check(queue.has_pending, "Queue must report pending records")

    envelopes = queue.freeze_and_swap()
    check(not queue.has_pending, "Queue must empty after swap")
    ordered_seqs = [e.payloads[0]["seq"] for e in envelopes if e.event_id == ev_o]
    check(ordered_seqs == [1, 2], f"ORDERED batches broke FIFO: {ordered_seqs}")
    unord_envs = [e for e in envelopes if e.event_id == ev_u]
    check(len(unord_envs) == 1 and len(unord_envs[0].payloads) == 2, f"UNORDERED should merge: {unord_envs}")
    queue.append_committed((rec_first,))
    queue.clear()
    check(not queue.has_pending, "Queue clear failed")

    hop_a = lin_root.scoped_hops()[0]
    check(hop_conflicts(hop_a, "ws_a", EventId("mod.seed")), "Same scope+event should conflict")
    check(not hop_conflicts(hop_a, "ws_b", EventId("mod.seed")), "Different workspace scope should not conflict")
    lin_next = lin_root.advance(EventId("mod.step"), workspace_scope="ws_b")
    lin_merged = CausalLineage.merge((lin_root, lin_next))
    check(len(lin_merged.chain) >= 2, "CausalLineage merge lost hops")

    order: list[str] = []
    stack = LifoResourceStack()
    stack.push_closeable("first", lambda: order.append("first"))
    stack.push_closeable("toxic", lambda: (_ for _ in ()).throw(_ToxicStrError()))
    stack.push_closeable("sys_exit", lambda: (_ for _ in ()).throw(SystemExit(3)))
    stack.push_closeable("last", lambda: order.append("last"))
    teardown_errs = stack.close_all_lifo()
    check(order == ["last", "first"], f"LIFO order mismatch: {order}")
    check(len(teardown_errs) == 2, f"Expected 2 TEARDOWN_ERROR entries: {teardown_errs}")
    check(all(err.code == ErrorCode.TEARDOWN_ERROR for err in teardown_errs), "Wrong teardown error code")
    check(any("<unprintable exception>" in err.message for err in teardown_errs), "Toxic str leaked in teardown")

    base_order: list[str] = []
    base_stack = LifoResourceStack()
    base_stack.push_closeable("bottom", lambda: base_order.append("bottom"))
    base_stack.push_closeable("fatal", lambda: (_ for _ in ()).throw(_CustomFatalBaseError("ctrl_break")))
    base_stack.push_closeable("top", lambda: base_order.append("top"))
    try:
        base_stack.close_all_lifo()
    except _CustomFatalBaseError:
        pass
    else:
        raise AssertionError("Custom BaseException must propagate after LIFO cleanup")
    check(base_order == ["top", "bottom"], f"BaseException skipped LIFO closers: {base_order}")

    life = WorkerContainerLifecycle()
    check(life.state == ContainerState.UNINITIALIZED, "Initial state must be UNINITIALIZED")
    assert_raises_val_error(lambda: life.transition_boot_phase(ContainerState.DRAINING))
    life.transition_boot_phase(ContainerState.BOOTING)
    life.transition_boot_phase(ContainerState.WARMING)
    warm_ok: list[str] = []
    life.warmup(
        {
            ModuleId("bad_mod"): lambda: (_ for _ in ()).throw(_ToxicStrError()),
            ModuleId("good_mod"): lambda: warm_ok.append("good"),
        }
    )
    check(warm_ok == ["good"], "Warmup must isolate failing module hook")
    check(ModuleId("bad_mod") in life.degraded_modules, "Failed warmup must mark module degraded")
    life.transition_boot_phase(ContainerState.READY)
    hot_scope = life.begin_hot_turn(TurnKind.HOT_FOREGROUND, turn_id="hot_t1")
    check(hot_scope is not None and hot_scope.turn_id == "hot_t1", "begin_hot_turn failed in READY")
    life.quiesce()
    check(life.state == ContainerState.QUIESCED and life.base_state == ContainerState.READY, "Lifecycle failed to enter QUIESCED")
    life.resume()
    check(life.state == ContainerState.READY, "Lifecycle resume did not restore READY")
    drain_errs = life.drain_and_stop(grace_period_ms=500)
    check(life.state == ContainerState.STOPPED and drain_errs == (), "drain_and_stop failed")
    check(life.begin_hot_turn(TurnKind.HOT_FOREGROUND) is None, "STOPPED must reject new hot turns")

    ok_exec = _SampleStepExecutor(fail_event=False)
    ok_engine = TurnEngine(ok_exec)
    ok_rep: TurnExecutionReport = ok_engine.execute_turn("alpha", TurnKind.COLD, turn_id="cold_t1")
    check(ok_rep.primary_result.ok and ok_rep.fatal_event_error is None, "TurnEngine turn failed")
    check("event" in ok_exec.calls and "close:primary" in ok_exec.calls, f"Missing turn stages: {ok_exec.calls}")

    fail_exec = _SampleStepExecutor(fail_event=True)
    fail_runner = ColdTurnRunner(
        TurnEngine(fail_exec),
        on_bootstrap_check=lambda st: st.push_closeable("boot", lambda: fail_exec.calls.append("close:boot")),
    )
    bad_scope = TurnScope("cold_t2", TurnKind.COLD, CancellationToken())
    bad_rep = fail_runner.execute_leased_turn("beta", scope=bad_scope, fallback_task="demo.primary")
    check(bad_rep.fatal_event_error is not None, "Fatal event error not surfaced")
    check("close:boot" in fail_exec.calls, "ColdTurnRunner failed to close bootstrap closer")


class _RpcProbeHandler(InboundCallHandler):
    def __init__(self) -> None:
        self.call_started = threading.Event()
        self.allow_finish = threading.Event()
        self.saw_peer_cancel = threading.Event()

    def on_call(
        self,
        _stream_id: int,
        payload: dict[str, object],
        ack_accepted: Callable[[], bool],
        emit_progress: Callable[[dict[str, object]], None],
        peer_cancel_token: CancellationToken,
    ) -> tuple[bool, dict[str, object]]:
        _ = ack_accepted()
        self.call_started.set()
        mode = str(payload.get("mode", "fast"))
        emit_progress({"phase": mode})
        if mode == "hold":
            self.allow_finish.wait(timeout=4.0)
        elif mode == "wait_cancel":
            if peer_cancel_token.wait(timeout_sec=3.0):
                self.saw_peer_cancel.set()
            return (False, {"cancelled": True})
        return (True, {"echo": payload.get("val")})

    def on_control(self, kind: FrameKind, payload: dict[str, object]) -> dict[str, object]:
        return {"ok": True, "kind": kind.value, "keys": list(payload.keys())}


def _verify_execution_rpc(tmp_root: Path) -> None:
    check(MAX_FRAME_BYTES == 67108864, f"Unexpected MAX_FRAME_BYTES: {MAX_FRAME_BYTES}")
    rpc_ws = HostPath(tmp_root / "ws_rpc")
    rpc_ws.path.mkdir(parents=True, exist_ok=True)
    probe_handler = _RpcProbeHandler()

    srv = RpcServerListener(rpc_ws, probe_handler, boot_id="boot_rpc_1", auth_token="rpc_secret")
    ep = srv.start()
    cli_ep_ch = None
    try:
        cli_ep_ch = connect_and_handshake(ep, handler=probe_handler, connect_timeout_sec=2.0)
        check(cli_ep_ch is not None and cli_ep_ch.ping(timeout_ms=2000), "RpcServerListener handshake/ping failed")
    finally:
        if cli_ep_ch is not None:
            cli_ep_ch.close()
        srv.close_all()

    hs_sock = bind_loopback_ephemeral()
    bad_cli: Optional[socket.socket] = None
    accepted_conn: Optional[socket.socket] = None
    try:
        hs_addr = hs_sock.getsockname()
        bad_cli = socket.create_connection((str(hs_addr[0]), int(hs_addr[1])), timeout=2.0)
        bad_cli.sendall(struct.pack(">I", 65537) + b"{}")
        accepted_conn, _addr = hs_sock.accept()
        accepted_ch = accept_worker_handshake(
            accepted_conn,
            expected_auth_token="rpc_secret",
            boot_id="boot_hs",
            handler=probe_handler,
            expected_workspace_root=rpc_ws,
        )
        check(accepted_ch is None, "Pre-auth oversized frame must be rejected")
    finally:
        for sock_obj in (accepted_conn, bad_cli, hs_sock):
            if sock_obj is not None:
                try:
                    sock_obj.close()
                except OSError:
                    pass

    left_sock, right_sock = socket.socketpair()
    cli_ch: Optional[MultiplexedChannel] = None
    srv_ch: Optional[MultiplexedChannel] = None
    try:
        cli_ch = MultiplexedChannel(left_sock, is_initiator=True, handler=probe_handler, max_frame_bytes=512)
        srv_ch = MultiplexedChannel(right_sock, is_initiator=False, handler=probe_handler, max_frame_bytes=512)
        if left_sock.family in (socket.AF_INET, socket.AF_INET6):
            nodelay_val = left_sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY)
            check(nodelay_val != 0, f"TCP_NODELAY not enabled on MultiplexedChannel: {nodelay_val}")

        big_out = cli_ch.call({"mode": "fast", "val": "x" * 1024})
        check(
            (not big_out.was_accepted) and big_out.error_code == ErrorCode.PAYLOAD_TOO_LARGE,
            f"Oversized payload should fail PAYLOAD_TOO_LARGE: {big_out}",
        )

        pre_cancel = CancellationToken()
        pre_cancel.cancel(reason="pre_aborted")
        unsent_out = cli_ch.call({"mode": "fast", "val": 1}, cancel_token=pre_cancel)
        check(
            (not unsent_out.was_accepted) and unsent_out.error_code == ErrorCode.TASK_CANCELLED,
            f"Pre-cancelled call should never be accepted: {unsent_out}",
        )

        probe_handler.call_started.clear()
        hold_res: list[object] = []

        def _run_hold() -> None:
            hold_res.append(cli_ch.call({"mode": "hold", "val": 99}))

        hold_thr = threading.Thread(target=_run_hold, daemon=True)
        hold_thr.start()
        check(probe_handler.call_started.wait(timeout=2.0), "Hold call did not start")
        srv_ch.close_when_idle()
        check(not srv_ch.is_closed, "close_when_idle must keep retiring channel alive while call in-flight")
        probe_handler.allow_finish.set()
        hold_thr.join(timeout=3.0)
        check(bool(hold_res) and srv_ch.wait_until_closed(timeout_sec=3.0), "Retiring channel failed to drain and close")
    finally:
        if cli_ch is not None:
            cli_ch.close()
        if srv_ch is not None:
            srv_ch.close()
        for raw_s in (left_sock, right_sock):
            try:
                raw_s.close()
            except OSError:
                pass

    c_left, c_right = socket.socketpair()
    cancel_cli: Optional[MultiplexedChannel] = None
    cancel_srv: Optional[MultiplexedChannel] = None
    try:
        probe_handler.call_started.clear()
        probe_handler.saw_peer_cancel.clear()
        cancel_cli = MultiplexedChannel(c_left, is_initiator=True, handler=probe_handler)
        cancel_srv = MultiplexedChannel(c_right, is_initiator=False, handler=probe_handler)
        live_tok = CancellationToken()
        progress_seen = threading.Event()

        def _trigger_cancel() -> None:
            if progress_seen.wait(timeout=2.0):
                live_tok.cancel(reason="abort_in_flight")

        canceller = threading.Thread(target=_trigger_cancel, daemon=True)
        canceller.start()
        in_flight_out = cancel_cli.call(
            {"mode": "wait_cancel"},
            on_progress=lambda _p: progress_seen.set(),
            cancel_token=live_tok,
        )
        canceller.join(timeout=2.0)
        check(in_flight_out.was_accepted and probe_handler.saw_peer_cancel.is_set(), "Accepted cancel failed to propagate")
    finally:
        if cancel_cli is not None:
            cancel_cli.close()
        if cancel_srv is not None:
            cancel_srv.close()
        for raw_s in (c_left, c_right):
            try:
                raw_s.close()
            except OSError:
                pass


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


def _verify_prefreeze_remediation_regressions(tmp_root: Path) -> None:
    check(compile_posix_glob_matcher("[^]")("^") is True, "Single caret bracket class failed")
    check(compile_posix_glob_matcher("[^]n]ote1.txt")("note1.txt") is True, "Literal caret+bracket class failed")
    check(compile_posix_glob_matcher("[--0]")(".") is True, "Leading dash ASCII range failed")
    check(compile_posix_glob_matcher("**/a/**/a/**/b")("a/a/a/a/c") is False, "Linear glob DP non-match failed")

    rb_dir = tmp_root / "sync_manifest_pycache_case"
    (rb_dir / "pkg" / "__pycache__").mkdir(parents=True, exist_ok=True)
    (rb_dir / "pkg" / "__pycache__" / "mod.cpython-311.pyc").write_bytes(b"pyc")
    (rb_dir / "pkg" / ".tmp_stale").write_bytes(b"tmp")
    sync_tree_from_manifest(HostPath(rb_dir), {}, exists=False)
    check(not rb_dir.exists(), "sync_tree_from_manifest(exists=False) must remove __pycache__ and root")
    _verify_glob_redact_and_hf_toolchain_regressions()
    _verify_private_dir_and_manifest_sync_edges(tmp_root)
    _verify_signal_wakeup_guard_nonmain_and_sigterm()
    _verify_semver_revision_mro_generics_and_negated_glob()


def _verify_glob_redact_and_hf_toolchain_regressions() -> None:
    lead_m = compile_posix_glob_matcher("sub/item.txt", preserve_leading_slash=True)
    check(lead_m("sub/item.txt") is True and lead_m("/sub/item.txt") is False)
    root_m = compile_posix_glob_matcher("/**", preserve_leading_slash=True)
    non_str_obj: object = 42
    check(root_m(non_str_obj) is False)  # runtime fast-path guard against non-str

    red_eq = redact_cli_args(["config", "set", "mymod", "api_token", "--local=true", "SUPER_SECRET_ALPHA"])
    check("SUPER_SECRET_ALPHA" not in red_eq and "[REDACTED]" in red_eq, f"Leaked secret in {red_eq}")
    red_named = redact_cli_args(["config", "set", "--module", "mymod", "--key", "api.token", "--value", "NAMED_SECRET_VAL"])
    check("NAMED_SECRET_VAL" not in " ".join(red_named) and "--value" in red_named, f"Named config set redaction failed: {red_named}")
    red_dash = redact_cli_args(["config", "set", "mymod", "api.token", "-p@ssTokenDash"])
    check("-p@ssTokenDash" not in " ".join(red_dash), f"Dash-prefixed secret leaked: {red_dash}")
    tc_at = extract_toolchain_env({"HF_ENDPOINT": "https://u:p@ssSecretAt@hf.example.com/v1"})
    check("ssSecretAt" not in tc_at.get("HF_ENDPOINT", ""), f"@-in-password leaked: {tc_at}")
    red_mix = redact_cli_args(
        ["--approve=deadbeef", "--host-dir", "/tmp/ws", "config", "set", "--local", "mymod", "custom_field", "SUPER_SECRET_BETA"]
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


def _verify_private_dir_and_manifest_sync_edges(tmp_root: Path) -> None:
    priv_dir = tmp_root / "priv_acl_check"
    ensure_private_dir(HostPath(priv_dir))
    if not IS_WINDOWS:
        check((priv_dir.stat().st_mode & 0o777) == 0o700)
        sym_priv = tmp_root / "priv_symlink_escape"
        sym_hp = HostPath(sym_priv)
        sym_priv.symlink_to(priv_dir)
        expect_yscb_code(lambda: ensure_private_dir(sym_hp), ErrorCode.SECURITY_GATED)
        chmod_fail_dir = tmp_root / "priv_chmod_denied"
        with unittest.mock.patch("os.chmod", side_effect=PermissionError("simulated chmod denied")):
            expect_yscb_code(lambda: ensure_private_dir(HostPath(chmod_fail_dir)), ErrorCode.ACCESS_DENIED)
    file_collision = tmp_root / "priv_file_collision"
    file_collision.write_bytes(b"not-a-dir")
    expect_yscb_code(lambda: ensure_private_dir(HostPath(file_collision)), ErrorCode.ACCESS_DENIED)

    file_target = tmp_root / "sync_file_as_target"
    file_target.write_bytes(b"stale-file")
    sync_tree_from_manifest(HostPath(file_target), {}, exists=False)
    check(not file_target.exists(), "exists=False must unlink non-directory target collision")

    assert_raises_val_error(
        lambda: sync_tree_from_manifest(
            HostPath(tmp_root / "sync_conflict_dir"),
            {"a": b"manifest-payload", "a/b": b"manifest-payload"},
            exists=True,
        )
    )

    live_sync = tmp_root / "sync_live_exists"
    (live_sync / "stale_sub").mkdir(parents=True, exist_ok=True)
    (live_sync / "stale_sub" / "old.txt").write_bytes(b"old")
    (live_sync / "stale_sub" / ".stale.tmp_4242_0123456789ab").write_bytes(b"orphan_in_stale")
    inflight_name = ".config.project.json.tmp_4242_0123456789ab"
    (live_sync / inflight_name).write_bytes(b"inflight")
    (live_sync / ".tmp_stray_orphan").write_bytes(b"orphan")
    if not IS_WINDOWS:
        os.mkfifo(str(live_sync / "stale_pipe.fifo"))
    sync_tree_from_manifest(HostPath(live_sync), {"kept/data.bin": b"manifest-payload"}, exists=True, private_mode=False)
    check((live_sync / "kept" / "data.bin").read_bytes() == b"manifest-payload")
    check(not (live_sync / "stale_sub").exists() and not (live_sync / ".tmp_stray_orphan").exists())
    check((live_sync / inflight_name).is_file())
    if not IS_WINDOWS:
        check(not (live_sync / "stale_pipe.fifo").exists())

    priv_sync = tmp_root / "sync_priv_exists"
    priv_sync.mkdir(parents=True, exist_ok=True)
    (priv_sync / inflight_name).write_bytes(b"secret")
    sync_tree_from_manifest(HostPath(priv_sync), {"sec.bin": b"manifest-payload"}, exists=True, private_mode=True)
    check(not (priv_sync / inflight_name).exists() and (priv_sync / "sec.bin").read_bytes() == b"manifest-payload")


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


def _verify_cli_slot_redaction_map_schema_and_nested_watch_roots(tmp_root: Path) -> None:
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

    w_base = tmp_root / "nested_ignored_subroot_watch"
    sub_kept = w_base / "build" / "special"
    sub_kept.mkdir(parents=True, exist_ok=True)
    kept_f = sub_kept / "asset.txt"
    kept_f.write_text("v1", encoding="utf-8")
    changes: list[frozenset[HostPath]] = []
    watcher = PollingDirectoryWatcher(
        (HostPath(w_base), HostPath(sub_kept)),
        changes.append,
        debounce_sec=0.02,
        poll_interval_sec=0.02,
    )
    watcher.start()
    try:
        resync_diff = watcher.resync_paths((HostPath(w_base),))
        check(
            HostPath(kept_f) not in resync_diff and HostPath(kept_f) in watcher.tracked_paths,
            f"Nested watched root under ignored 'build/' must not be falsely evicted on resync: {resync_diff}",
        )
    finally:
        watcher.stop()

    w_file_sub = w_base / "dist" / "bundle.js"
    w_dir_sub = w_base / "dist" / "assets"
    w_dir_sub.mkdir(parents=True, exist_ok=True)
    w_file_sub.write_text("console.log(1);", encoding="utf-8")
    (w_dir_sub / "logo.svg").write_text("<svg/>", encoding="utf-8")
    watcher2 = PollingDirectoryWatcher(
        (HostPath(w_base), HostPath(w_dir_sub), HostPath(w_file_sub)),
        changes.append,
        debounce_sec=0.02,
        poll_interval_sec=0.02,
    )
    watcher2.start()
    try:
        diff_root = watcher2.resync_paths((HostPath(w_base),))
        check(
            HostPath(w_file_sub) not in diff_root and HostPath(w_file_sub) in watcher2.tracked_paths,
            f"Regular-file watched sub-root under ignored dir must remain tracked: {diff_root}",
        )
        added_asset = w_dir_sub / "icon.svg"
        added_asset.write_text("<svg/>", encoding="utf-8")
        diff_inter = watcher2.resync_paths((HostPath(w_base / "dist"),))
        check(
            HostPath(added_asset) in diff_inter
            and HostPath(w_file_sub) in watcher2.tracked_paths
            and HostPath(w_dir_sub / "logo.svg") in watcher2.tracked_paths,
            f"Resyncing intermediate ignored dir must discover nested sub-roots without false eviction: {diff_inter}",
        )
    finally:
        watcher2.stop()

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

    zero_deb_root = tmp_root / "watcher_zero_debounce"
    zero_deb_root.mkdir(parents=True, exist_ok=True)
    zero_deb_hits: list[frozenset[HostPath]] = []
    zero_watcher = PollingDirectoryWatcher(
        (HostPath(zero_deb_root),),
        zero_deb_hits.append,
        debounce_sec=0.0,
        poll_interval_sec=0.01,
    )
    zero_watcher.start()
    try:
        zf = zero_deb_root / "instant.txt"
        zf.write_text("ok", encoding="utf-8")
        deadline_zw = time.monotonic() + 1.5
        while not zero_deb_hits and time.monotonic() < deadline_zw:
            time.sleep(0.01)
        check(bool(zero_deb_hits), "PollingDirectoryWatcher with debounce_sec=0.0 failed to emit change")
    finally:
        zero_watcher.stop()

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

    # Verify FileLock displaced unlinked lock inode reopen on POSIX and downgrade_to_shared transition
    with tempfile.TemporaryDirectory(prefix="yscb_lock_inode_") as lk_tmp_s:
        lk_root = HostPath(Path(lk_tmp_s))
        lk_file = lk_root.join("displaced.lock")
        lock_a = FileLock(lk_file, allow_transitions=True)
        lock_b = FileLock(lk_file, allow_transitions=True)
        lock_c = FileLock(lk_file, allow_transitions=True)
        lock_a.acquire(shared=False, timeout_sec=2.0)
        try:
            lock_a.downgrade_to_shared()
            check(lock_a.is_shared, "FileLock.downgrade_to_shared must transition to shared mode")
            lock_b.acquire(shared=True, timeout_sec=2.0)
            lock_b.release()
        finally:
            lock_a.release()
        if not IS_WINDOWS:
            holder_a = FileLock(lk_file, allow_transitions=False)
            holder_a.acquire(timeout_sec=2.0)
            unlinked_while_held = threading.Event()
            b_acquired_evt = threading.Event()
            b_errors: list[BaseException] = []

            def _contend_after_unlink() -> None:
                try:
                    unlinked_while_held.wait(timeout=5.0)
                    lock_c.acquire(timeout_sec=3.0)
                    b_acquired_evt.set()
                except BaseException as exc_b:
                    b_errors.append(exc_b)

            t_contend = threading.Thread(target=_contend_after_unlink)
            t_contend.start()
            os.unlink(str(lk_file))
            unlinked_while_held.set()
            time.sleep(0.05)
            holder_a.release()
            t_contend.join(timeout=5.0)
            try:
                check(not b_errors and b_acquired_evt.is_set(), f"Waiter failed after lock unlink: {b_errors}")
                lock_d = FileLock(lk_file, allow_transitions=False)
                contended_timeout = False
                try:
                    lock_d.acquire(timeout_sec=0.05)
                except YscbError:
                    contended_timeout = True
                finally:
                    lock_d.release()
                check(contended_timeout, "Displaced lock waiter must lock freshly recreated path inode rather than orphan inode")
            finally:
                lock_c.release()

        # Verify PollingDirectoryWatcher re-entrant stop() + resync_paths() inside on_changed without deadlock
        w_dir = Path(lk_tmp_s) / "watch_reentrant"
        w_dir.mkdir(parents=True, exist_ok=True)
        (w_dir / "seed.txt").write_text("v0", encoding="utf-8")
        cb_done_evt = threading.Event()
        watcher_holder: list[PollingDirectoryWatcher] = []

        def _reentrant_cb(_changed: tuple[HostPath, ...]) -> None:
            w_inst = watcher_holder[0]
            w_inst.resync_paths((HostPath(w_dir / "seed.txt"),))
            w_inst.stop()
            cb_done_evt.set()

        w_obj = PollingDirectoryWatcher(
            (HostPath(w_dir),),
            _reentrant_cb,
            poll_interval_sec=0.05,
            debounce_sec=0.02,
        )
        watcher_holder.append(w_obj)
        w_obj.start()
        try:
            time.sleep(0.06)
            (w_dir / "seed.txt").write_text("v1", encoding="utf-8")
            check(cb_done_evt.wait(timeout=3.0), "PollingDirectoryWatcher deadlocked on stop()+resync_paths() inside callback")
        finally:
            w_obj.stop()

        # Verify single-segment multi-star glob matcher runs in linear time without backtracking blowup
        adv_glob_fn = compile_posix_glob_matcher("pkg/*a*a*a*a*a*a*a*a*b")
        t0_glob = time.perf_counter()
        matched_adv = adv_glob_fn("pkg/" + ("a" * 80) + "c")
        dt_glob_ms = (time.perf_counter() - t0_glob) * 1000.0
        check(
            matched_adv is False and dt_glob_ms < 100.0,
            f"Multi-star single-segment glob exceeded linear budget: matched={matched_adv}, ms={dt_glob_ms:.2f}",
        )
        check(adv_glob_fn("pkg/" + ("a" * 40) + "b") is True, "Expected positive multi-star glob match")
        cls_glob_fn = compile_posix_glob_matcher("dir/[!a-c]?[0-9][")
        check(
            cls_glob_fn("dir/dx7[") is True
            and cls_glob_fn("dir/ax7[") is False
            and cls_glob_fn("dir/d/7[") is False,
            "Character class and unclosed bracket literal semantics regressed",
        )
        got_rev_range = False
        try:
            _ = compile_posix_glob_matcher("dir/[z-a]")
        except ValueError:
            got_rev_range = True
        check(got_rev_range, "Reversed character range [z-a] must raise ValueError")

        # Verify case-only rename detection under case-insensitive HostPath comparison_key via public PollingDirectoryWatcher
        case_watch_dir = Path(lk_tmp_s) / "case_watch_root"
        case_watch_dir.mkdir(parents=True, exist_ok=True)
        upper_file = case_watch_dir / "Readme.MD"
        upper_file.write_text("same_body", encoding="utf-8")
        orig_st_case = os.lstat(upper_file)
        case_events: list[tuple[str, ...]] = []
        case_evt_done = threading.Event()

        def _on_case_changed(batch: frozenset[HostPath]) -> None:
            case_events.append(tuple(sorted(str(p) for p in batch)))
            case_evt_done.set()

        orig_normcase = os.path.normcase
        with unittest.mock.patch("os.path.normcase", side_effect=lambda p: orig_normcase(p).lower()):
            cw = PollingDirectoryWatcher(
                [HostPath(case_watch_dir)],
                _on_case_changed,
                poll_interval_sec=0.03,
                debounce_sec=0.02,
            )
            cw.start()
            try:
                lower_file = case_watch_dir / "readme.md"
                os.rename(upper_file, lower_file)
                os.utime(lower_file, ns=(orig_st_case.st_atime_ns, orig_st_case.st_mtime_ns))
                check(
                    case_evt_done.wait(timeout=3.0)
                    and any(any(p.endswith("readme.md") for p in b) for b in case_events)
                    and [p.path.name for p in cw.tracked_paths] == ["readme.md"],
                    f"PollingDirectoryWatcher missed case-only rename with equal comparison_key: events={case_events}, tracked={cw.tracked_paths}",
                )
            finally:
                cw.stop()

            single_dir = case_watch_dir / "single_root_case"
            single_dir.mkdir(parents=True, exist_ok=True)
            single_upper = single_dir / "HostCfg.JSON"
            single_lower = single_dir / "hostcfg.json"
            single_upper.write_text("{}", encoding="utf-8")
            single_events: list[tuple[str, ...]] = []
            single_evt_done = threading.Event()

            def _on_single_case(batch_s: frozenset[HostPath]) -> None:
                single_events.append(tuple(sorted(str(p) for p in batch_s)))
                single_evt_done.set()

            if single_lower.exists():
                orig_st_single = os.lstat(single_upper)
                cw_single = PollingDirectoryWatcher(
                    [HostPath(single_upper)],
                    _on_single_case,
                    poll_interval_sec=0.03,
                    debounce_sec=0.02,
                )
                cw_single.start()
                try:
                    os.rename(single_upper, single_lower)
                    os.utime(single_lower, ns=(orig_st_single.st_atime_ns, orig_st_single.st_mtime_ns))
                    check(
                        single_evt_done.wait(timeout=3.0)
                        and any(any(p.endswith("hostcfg.json") for p in b) for b in single_events)
                        and [p.path.name for p in cw_single.tracked_paths] == ["hostcfg.json"],
                        f"Single-file watch root missed case-only rename: events={single_events}, tracked={cw_single.tracked_paths}",
                    )
                finally:
                    cw_single.stop()
            else:
                os.link(single_upper, single_lower)
                renamed_active = [False]
                orig_hp_init_s = HostPath.__init__

                def _sim_win_single_init(self_hp: HostPath, raw_s: object) -> None:
                    if renamed_active[0] and str(raw_s).endswith("HostCfg.JSON"):
                        orig_hp_init_s(self_hp, single_lower)
                        return
                    orig_hp_init_s(self_hp, str(raw_s) if not isinstance(raw_s, (Path, HostPath)) else raw_s)

                with unittest.mock.patch.object(HostPath, "__init__", _sim_win_single_init):
                    cw_single = PollingDirectoryWatcher(
                        [HostPath(single_upper)],
                        _on_single_case,
                        poll_interval_sec=0.03,
                        debounce_sec=0.02,
                    )
                    cw_single.start()
                    try:
                        renamed_active[0] = True
                        check(
                            single_evt_done.wait(timeout=3.0)
                            and any(any(p.endswith("hostcfg.json") for p in b) for b in single_events)
                            and [p.path.name for p in cw_single.tracked_paths] == ["hostcfg.json"],
                            f"Single-file watch root missed case-only rename: events={single_events}, tracked={cw_single.tracked_paths}",
                        )
                    finally:
                        cw_single.stop()

from dev.testing import LogicalTestFixture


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
class _W7CyclicCodecNode:
    name: str
    children: tuple[_W7CyclicCodecNode, ...] = ()


class TestFoundationFs(LogicalTestFixture):
    """Decomposed test_foundation_fs.py checks."""

    def test_codec_contracts(self) -> None:
        _verify_codec_contracts()

    def test_w7_cyclic_dataclass_active_memo_dc_plans(self) -> None:
        """Verify W7-P1: cyclic dataclass compiles _DcCodecPlan once per encode/decode and clears active memo."""
        from core.foundation import codec as codec_mod

        tree = _W7CyclicCodecNode(
            "root",
            tuple(_W7CyclicCodecNode(f"c{i}", (_W7CyclicCodecNode(f"leaf{i}"),)) for i in range(6)),
        )
        orig_classify = codec_mod._classify_dc_field_plan
        calls: list[str] = []

        def _spy_classify(name: str, is_req: bool, getter: object, raw_type: object) -> object:
            calls.append(name)
            return orig_classify(name, is_req, getter, raw_type)  # type: ignore[arg-type]

        with unittest.mock.patch.object(codec_mod, "_classify_dc_field_plan", side_effect=_spy_classify):
            raw = DataclassCodec.encode_typed(_W7CyclicCodecNode, tree)
            check(len(calls) == 2, f"Expected 1 plan compile (2 fields) on encode, got {len(calls)} calls")
            calls.clear()
            decoded = DataclassCodec.decode(_W7CyclicCodecNode, raw)
            check(len(calls) == 2, f"Expected 1 plan compile (2 fields) on decode, got {len(calls)} calls")
        check(decoded == tree, "Cyclic tree round-trip mismatch")
        check(codec_mod._CodecMetadataCache.instance().active.dc_plans is None, "active.dc_plans must reset to None")

    def test_wave12_value_objects_and_env(self) -> None:
        _verify_wave12_value_objects_and_env()

    def test_schema_exporter(self) -> None:
        _verify_schema_exporter()

    def test_observability_rotator_locale_telemetry(self) -> None:
        _verify_observability_rotator_locale_telemetry(self.temp_dir)

    def test_foundation_primitives_errors_proc(self) -> None:
        _verify_foundation_primitives_errors_proc(self.temp_dir)

    def test_managed_process_tree_capture_output(self) -> None:
        _verify_managed_process_tree_capture_output(self.temp_dir)

    def test_filesystem_fs(self) -> None:
        _verify_filesystem_fs(self.temp_dir)

    def test_event_and_lifecycle(self) -> None:
        _verify_event_and_lifecycle(self.temp_dir)

    def test_execution_rpc(self) -> None:
        _verify_execution_rpc(self.temp_dir)

    def test_prefreeze_remediation_regressions(self) -> None:
        _verify_prefreeze_remediation_regressions(self.temp_dir)

    def test_cli_slot_redaction_map_schema_and_nested_watch_roots(self) -> None:
        _verify_cli_slot_redaction_map_schema_and_nested_watch_roots(self.temp_dir)

    def test_foundation_dag_primitive(self) -> None:
        _verify_foundation_dag_primitive()

    def test_task04_proc_memory_agent_model_and_vfs_executable(self) -> None:
        _verify_task04_proc_memory_agent_model_and_vfs_executable(self.temp_dir)

    def test_watcher_dir_pruner_and_worker_pool_hot_fast_path(self) -> None:
        _verify_watcher_dir_pruner_and_worker_pool_hot_fast_path(self.temp_dir)

    def test_py314_jsonvalue_typealias_and_pep649_annotations(self) -> None:
        _verify_py314_jsonvalue_typealias_and_pep649_annotations()


def _verify_py314_jsonvalue_typealias_and_pep649_annotations() -> None:
    import collections.abc as _cabc
    import types as _types
    from typing import get_args, get_origin, get_type_hints
    from core.execution.runtime import TaskRef
    from core.foundation import (
        DagSortKey,
        JsonValue,
        MutableJsonObject,
        SchemaExporter,
        is_valid_type_annotation,
        resolve_dataclass_init_hints,
    )
    from core.foundation import codec as codec_mod
    from core.surface.bootstrap.system_contracts import SystemResultView
    from core.surface.cli.index_compiler import _extract_choices_and_type_name
    from core.surface.sdk.declarative import _check_cli_choice_homogeneity_and_is_bool

    def _is_resolved_json_object(tp: object) -> bool:
        if sys.version_info >= (3, 12):
            return tp == JsonObject
        return get_origin(tp) in (_cabc.Mapping, Mapping) and len(get_args(tp)) == 2 and get_args(tp)[0] is str

    def _is_resolved_mutable_json_object(tp: object) -> bool:
        if sys.version_info >= (3, 12):
            return tp == MutableJsonObject
        return get_origin(tp) is dict and len(get_args(tp)) == 2 and get_args(tp)[0] is str

    # 1. Cross-module get_type_hints without importing JsonValue (exact downstream Python 3.14 repro)
    consumer_name = "_yscb_test_json_consumer_mod"
    consumer_mod = _types.ModuleType(consumer_name)
    sys.modules[consumer_name] = consumer_mod
    try:
        exec(
            "from __future__ import annotations\n"
            "from dataclasses import dataclass\n"
            "from core.foundation import JsonObject, MutableJsonObject\n"
            "@dataclass(frozen=True, slots=True)\n"
            "class ConsumerView:\n"
            "    data: JsonObject\n"
            "    mut: MutableJsonObject\n",
            consumer_mod.__dict__,
        )
        consumer_cls = consumer_mod.ConsumerView
        check("JsonValue" not in consumer_mod.__dict__, "Consumer module must not define JsonValue")
        h_default = get_type_hints(consumer_cls, include_extras=True)
        h_explicit = get_type_hints(consumer_cls, globalns=consumer_mod.__dict__, localns={}, include_extras=True)
        check(
            _is_resolved_json_object(h_default["data"]) and _is_resolved_json_object(h_explicit["data"]),
            f"Unexpected data hint: {h_explicit}",
        )
        check(
            _is_resolved_mutable_json_object(h_default["mut"]) and _is_resolved_mutable_json_object(h_explicit["mut"]),
            f"Unexpected mut hint: {h_explicit}",
        )
        inst = consumer_cls(data={"a": [1, True, None, {"b": "ok"}]}, mut={"x": 2})
        enc = DataclassCodec.encode_typed(consumer_cls, inst)
        dec = DataclassCodec.decode(consumer_cls, enc)
        check(dec.data["a"][3]["b"] == "ok" and dec.mut["x"] == 2, f"ConsumerView round-trip mismatch: {dec}")
        exp = SchemaExporter.export(consumer_cls)
        check("properties" in exp and "data" in exp["properties"], f"SchemaExporter failed on ConsumerView: {exp}")
    finally:
        sys.modules.pop(consumer_name, None)
        DataclassCodec.evict_module_prefix(consumer_name)

    # 2. SystemResultView direct resolution & round-trip
    srv_hints = get_type_hints(SystemResultView, include_extras=True)
    check(_is_resolved_json_object(srv_hints["data"]), f"SystemResultView.data hint mismatch: {srv_hints}")
    srv_init = resolve_dataclass_init_hints(SystemResultView)
    check(_is_resolved_json_object(srv_init["data"]), f"resolve_dataclass_init_hints mismatch: {srv_init}")
    srv = SystemResultView(summary="ok", data={"items": [1, {"k": "v"}]}, code=0)
    srv_dec = DataclassCodec.decode(SystemResultView, DataclassCodec.encode_typed(SystemResultView, srv))
    check(
        srv_dec.summary == "ok" and srv_dec.code == 0 and srv_dec.data["items"][1]["k"] == "v",
        f"SystemResultView round-trip mismatch: {srv_dec}",
    )

    # 3. is_valid_type_annotation, TaskRef/EventMetadata, TypeVar bound, CLI rejection, and DagSortKey
    check(is_valid_type_annotation(JsonValue) is True, "is_valid_type_annotation must accept JsonValue")
    check(is_valid_type_annotation(DagSortKey) is True, "is_valid_type_annotation must accept DagSortKey")
    check(is_valid_type_annotation(True) is False and is_valid_type_annotation(123) is False, "Non-type values must be rejected")
    ref = TaskRef("demo.json_echo", JsonValue, JsonValue)
    check(ref.input_type is JsonValue and ref.output_type is JsonValue, "TaskRef must accept JsonValue")
    evt = EventMetadata(EventId("demo.json_evt"), payload_type=JsonValue)
    check(evt.payload_type is JsonValue, "EventMetadata must accept JsonValue")
    check(codec_mod._type_satisfies_bound(int, JsonValue) is True, "int must satisfy JsonValue bound")
    check(codec_mod._type_satisfies_bound(JsonValue, JsonValue) is True, "JsonValue must satisfy JsonValue bound")
    check(codec_mod._type_satisfies_bound(bytes, JsonValue) is False, "bytes must not satisfy JsonValue bound")

    for bad_fn in (
        lambda: _check_cli_choice_homogeneity_and_is_bool(JsonValue),
        lambda: _extract_choices_and_type_name(JsonValue),
    ):
        try:
            bad_fn()
        except ValueError:
            pass
        else:
            raise AssertionError("CLI field validation must reject JsonValue instead of degrading to str")

    # 4. DagSortKey cross-module resolution & TypeAliasType module eviction on Python 3.12+
    if sys.version_info >= (3, 12):
        from typing import TypeAliasType

        dag_mod_name = "_yscb_test_dag_consumer_mod"
        dag_mod = _types.ModuleType(dag_mod_name)
        sys.modules[dag_mod_name] = dag_mod
        try:
            exec(
                "from __future__ import annotations\n"
                "from core.foundation import DagSortKey\n"
                "class Holder:\n"
                "    key: tuple[DagSortKey, ...]\n",
                dag_mod.__dict__,
            )
            dag_hints = get_type_hints(dag_mod.Holder, include_extras=True)
            check(dag_hints["key"] == tuple[DagSortKey, ...], f"DagSortKey hint mismatch: {dag_hints}")
        finally:
            sys.modules.pop(dag_mod_name, None)

        alias_mod_name = "_yscb_test_hot_alias_mod"
        alias_mod = _types.ModuleType(alias_mod_name)
        sys.modules[alias_mod_name] = alias_mod
        try:
            exec(
                "from typing import TypeAliasType\n"
                "HotInt = TypeAliasType('HotInt', int)\n",
                alias_mod.__dict__,
            )
            hot_alias = alias_mod.HotInt
            check(isinstance(hot_alias, TypeAliasType), "Expected TypeAliasType instance")
            check(
                codec_mod._node_mentions_module_prefix(hot_alias, alias_mod_name, f"{alias_mod_name}.") is True,
                "Module-owned TypeAliasType must be matched for hot-unload eviction",
            )
        finally:
            sys.modules.pop(alias_mod_name, None)

    # 5. Own-annotations helper on eager (non-__future__) dataclass inheritance
    eager_name = "_yscb_test_eager_ann_mod"
    eager_mod = _types.ModuleType(eager_name)
    sys.modules[eager_name] = eager_mod
    try:
        exec(
            "from dataclasses import dataclass\n"
            "@dataclass(frozen=True)\n"
            "class BaseDto:\n"
            "    base_x: int\n"
            "@dataclass(frozen=True)\n"
            "class ChildDto(BaseDto):\n"
            "    child_y: str\n",
            eager_mod.__dict__,
        )
        child_own = codec_mod._get_own_annotations(eager_mod.ChildDto)
        check(set(child_own.keys()) == {"child_y"}, f"Expected only own annotations, got {child_own}")
        resolved_child = resolve_dataclass_init_hints(eager_mod.ChildDto)
        check(resolved_child == {"base_x": int, "child_y": str}, f"Unexpected child hints: {resolved_child}")
    finally:
        sys.modules.pop(eager_name, None)
        DataclassCodec.evict_module_prefix(eager_name)


def _verify_task04_proc_memory_agent_model_and_vfs_executable(base_root: Path) -> None:
    from core.execution.runtime.cli_contracts import _ALLOWED_ENV_EXACT, sanitize_caller_env
    from core.filesystem.fs import atomic_write_bytes
    from core.filesystem.vfs import ReadonlyPolicy, UriMountTable, VfsHub, build_standard_mount_rules
    from core.foundation import (
        HostMemorySnapshot,
        PUBLIC_ENV_ALLOWLIST,
        read_host_memory_info,
        read_pid_rss_kb,
        read_public_env_value,
    )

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

    # 2. YSCB_AGENT_MODEL allowlist
    check("YSCB_AGENT_MODEL" in PUBLIC_ENV_ALLOWLIST, "YSCB_AGENT_MODEL missing from PUBLIC_ENV_ALLOWLIST")
    check("YSCB_AGENT_MODEL" in _ALLOWED_ENV_EXACT, "YSCB_AGENT_MODEL missing from _ALLOWED_ENV_EXACT")
    san = sanitize_caller_env({"YSCB_AGENT_MODEL": "gemini-2.5-pro"})
    check(san.get("YSCB_AGENT_MODEL") == "gemini-2.5-pro", f"YSCB_AGENT_MODEL stripped: {san}")
    with unittest.mock.patch.dict(os.environ, {"YSCB_AGENT_MODEL": "claude-4"}, clear=False):
        check(read_public_env_value("YSCB_AGENT_MODEL") == "claude-4")

    # 3. atomic_write_bytes & ScopedVfs/KernelVfs executable flag
    ws = base_root / "vfs_exec_flag"
    host_p = ws / "repo"
    yscb_p = host_p / ".yscb"
    host_p.mkdir(parents=True, exist_ok=True)
    yscb_p.mkdir(parents=True, exist_ok=True)
    ro_target_p = host_p / "locked_run.sh"
    ro_policy = ReadonlyPolicy(
        matcher=lambda hp: hp.path.name == "locked_run.sh",
        owner_matcher=lambda hp, owner: owner == "mod_exec" and hp.path.name == "locked_run.sh",
    )
    rules = build_standard_mount_rules(HostPath(host_p), HostPath(yscb_p), project_root=HostPath(host_p))
    hub = VfsHub(UriMountTable(rules), readonly_policy=ro_policy)
    mod_vfs = hub.for_module(ModuleId("mod_exec"))
    kern_vfs = hub.for_kernel()

    raw_script = HostPath(host_p / "raw_exec.sh")
    atomic_write_bytes(raw_script, b"#!/bin/sh\necho hi\n", executable=True)
    mod_vfs.write_text("project://scoped_run.sh", "#!/bin/sh\necho scoped\n", executable=True)
    mod_vfs.write_text_through_readonly("project://locked_run.sh", "#!/bin/sh\necho locked\n", executable=True)
    kern_vfs.write_bytes_through_readonly("project://locked_run.sh", b"#!/bin/sh\necho kern\n", executable=True)

    if not IS_WINDOWS:
        check((os.lstat(str(raw_script)).st_mode & 0o777) == 0o755, "atomic_write_bytes(executable=True) must yield 0o755")
        scoped_p = host_p / "scoped_run.sh"
        check((os.lstat(scoped_p).st_mode & 0o777) == 0o755, "ScopedVfs.write_text(executable=True) must yield 0o755")
        # executable=None preserves existing +x
        mod_vfs.write_bytes("project://scoped_run.sh", b"#!/bin/sh\necho kept\n")
        check((os.lstat(scoped_p).st_mode & 0o777) == 0o755, "executable=None must preserve existing +x")
        # executable=False clears +x
        mod_vfs.write_bytes("project://scoped_run.sh", b"#!/bin/sh\necho noexec\n", executable=False)
        check((os.lstat(scoped_p).st_mode & 0o111) == 0, "executable=False must clear execute bits")
        # write_text_through_readonly with executable=True under readonly lock yields 0o555
        check(
            (os.lstat(ro_target_p).st_mode & 0o777) == 0o555,
            f"write_bytes/text_through_readonly(executable=True) under readonly lock must yield 0o555, got {oct(os.lstat(ro_target_p).st_mode & 0o777)}",
        )
    assert_raises_val_error(lambda: mod_vfs.write_bytes("project://bad.sh", b"x", executable=1))  # type: ignore[arg-type]


def _verify_watcher_dir_pruner_and_worker_pool_hot_fast_path(base_root: Path) -> None:
    from core.execution.rpc import InboundCallHandler
    from core.execution.runtime import (
        CallPropagationContext,
        ModuleDescriptor,
        TaskExposure,
        TaskRouteSpec,
    )
    from core.execution.runtime.worker_pool import (
        HotWorkerPool,
        PoolHostCallbacks,
        WorkerCallSpec,
        _compute_group_desc_fingerprint,
        tier1_group_key_for,
    )
    from core.execution.runtime.wire import (
        ModuleSdkCatalogEntry,
        WorkerCallbackContext,
        WorkerCommandEnvelope,
        WorkerCommandKind,
    )
    from core.filesystem.fs import PollingDirectoryWatcher, atomic_write_bytes

    # 1. PollingDirectoryWatcher has zero hardcoded default ignored dirs; pruning is 100% caller/space dir_pruner driven
    w_root = base_root / "watcher_pruner_test"
    (w_root / "packages").mkdir(parents=True, exist_ok=True)
    (w_root / "bin").mkdir(parents=True, exist_ok=True)
    (w_root / "obj").mkdir(parents=True, exist_ok=True)
    (w_root / "src").mkdir(parents=True, exist_ok=True)
    pkg_file = HostPath(w_root / "packages" / "mod.ts")
    bin_file = HostPath(w_root / "bin" / "app.dll")
    obj_file = HostPath(w_root / "obj" / "tmp.o")
    src_file = HostPath(w_root / "src" / "app.cs")
    atomic_write_bytes(pkg_file, b"export const x = 1;")
    atomic_write_bytes(bin_file, b"dll")
    atomic_write_bytes(obj_file, b"obj")
    atomic_write_bytes(src_file, b"class A {}")

    raw_watcher = PollingDirectoryWatcher(
        (HostPath(w_root),),
        lambda _paths: None,
        debounce_sec=0.05,
        poll_interval_sec=0.05,
    )
    raw_watcher.start()
    try:
        raw_tracked = raw_watcher.tracked_paths
        check(pkg_file in raw_tracked, f"packages/ must not be hidden-pruned by default: {raw_tracked}")
        check(bin_file in raw_tracked, f"bin/ must not be hidden-pruned by default: {raw_tracked}")
    finally:
        raw_watcher.stop()

    pruned_dirs_norm = {
        os.path.normcase(str(w_root / "bin")).rstrip("/\\"),
        os.path.normcase(str(w_root / "obj")).rstrip("/\\"),
    }
    scanned_dirs: list[str] = []
    orig_scandir = os.scandir

    def _spy_scandir(path: object):
        scanned_dirs.append(os.path.normcase(str(path)).rstrip("/\\"))
        return orig_scandir(str(path))

    watcher = PollingDirectoryWatcher(
        (HostPath(w_root),),
        lambda _paths: None,
        debounce_sec=0.05,
        poll_interval_sec=0.05,
        dir_pruner=lambda raw_d: os.path.normcase(raw_d).rstrip("/\\") in pruned_dirs_norm,
    )
    with unittest.mock.patch("core.filesystem.fs.atomic.os.scandir", side_effect=_spy_scandir):
        watcher.start()
        try:
            tracked = watcher.tracked_paths
            check(src_file in tracked, f"Expected src/app.cs tracked: {tracked}")
            check(pkg_file in tracked, f"Expected packages/mod.ts tracked: {tracked}")
            check(bin_file not in tracked, f"Pruned bin/ leaked into tracked: {tracked}")
            check(obj_file not in tracked, f"Pruned obj/ leaked into tracked: {tracked}")
            for pd in pruned_dirs_norm:
                check(pd not in scanned_dirs, f"os.scandir descended into pruned dir {pd}: {scanned_dirs}")
        finally:
            watcher.stop()

    # 2. HotWorkerPool._ensure_worker uses consistent sdk_catalog and zero full SHA-256 rehash on hot RPC
    ws_wp = base_root / "wp_fast_path"
    dep_dir = ws_wp / ".modules" / "dep_a"
    con_dir = ws_wp / ".modules" / "con_b"
    dep_dir.mkdir(parents=True, exist_ok=True)
    con_dir.mkdir(parents=True, exist_ok=True)
    (dep_dir / "sdk.py").write_text("VER = 'v1'\n", encoding="utf-8")
    (con_dir / "module_entry.py").write_text(
        "from core.surface.sdk import Module, TaskContext, task\n"
        "from yscb.dep_a.sdk import VER\n\n"
        "class ConB(Module):\n"
        "    id = 'con_b'\n"
        "    @task(name='ping')\n"
        "    def ping(self, ctx: TaskContext) -> str:\n"
        "        _ = (self, ctx)\n"
        "        return VER\n\n"
        "def create_module():\n"
        "    return ConB().to_yscb_module()\n",
        encoding="utf-8",
    )
    con_desc = ModuleDescriptor(
        module_id=ModuleId("con_b"),
        module_dir=HostPath(con_dir),
        venv_group="grp_wp_fast",
        venv_python=HostPath(sys.executable),
        declared_tasks=(TaskRouteSpec(task_id=TaskId("con_b.ping"), exposure=TaskExposure.SDK_ONLY),),
        direct_dependencies=(ModuleId("dep_a"),),
    )
    sdk_cat = (ModuleSdkCatalogEntry(module_id=ModuleId("dep_a"), module_dir=HostPath(dep_dir)),)

    class _NoopCb(InboundCallHandler):
        def on_call(self, stream_id, payload, ack_accepted, emit_progress, peer_cancel_token):
            _ = (stream_id, payload, ack_accepted, emit_progress, peer_cancel_token)
            return (True, {"ok": True})

    fp_calls: list[int] = []
    orig_fp = _compute_group_desc_fingerprint

    def _spy_fp(descs, cat=()):
        fp_calls.append(len(cat))
        return orig_fp(descs, cat)

    pool = HotWorkerPool(
        HostPath(ws_wp),
        _NoopCb(),
        host_callbacks=PoolHostCallbacks(resolve_sdk_catalog=lambda: sdk_cat),
        cache_dir=HostPath(ws_wp / ".cache"),
    )
    try:
        cb_ctx = WorkerCallbackContext(
            propagation=CallPropagationContext(turn_id="t1"),
            caller_cwd=HostPath(ws_wp),
            caller_env={},
        )
        spec = WorkerCallSpec(
            group_descriptors=(con_desc,),
            command=WorkerCommandEnvelope(
                action=WorkerCommandKind.RUN_STEP,
                task_id=TaskId("con_b.ping"),
                caller_cwd=HostPath(ws_wp),
                callback_context=cb_ctx,
            ),
            timeout_ms=10000,
        )
        with unittest.mock.patch("core.execution.runtime.worker_pool._compute_group_desc_fingerprint", side_effect=_spy_fp):
            out1, _ = pool.call_worker_with_guard(spec)
            check(out1.error_code is None and out1.result_payload is not None, f"First hot worker call failed: {out1}")
            check(all(c == 1 for c in fp_calls) and len(fp_calls) >= 1, f"Expected sdk_catalog passed to fingerprint: {fp_calls}")
            fp_calls.clear()
            for _ in range(3):
                out_hot, _ = pool.call_worker_with_guard(spec)
                check(out_hot.error_code is None and out_hot.result_payload is not None, f"Hot call failed: {out_hot}")
            check(fp_calls == [], f"Expected zero full-module SHA-256 fingerprint calls on hot RPC, got {fp_calls}")
            # Epoch bump + upstream SDK edit triggers single recompute with sdk_catalog and respawn
            (dep_dir / "sdk.py").write_text("VER = 'v2'\n", encoding="utf-8")
            pool.bump_groups_epoch(frozenset({ModuleId("con_b")}), (con_desc,))
            out2, _ = pool.call_worker_with_guard(spec)
            check(out2.error_code is None and out2.result_payload is not None, f"Post-bump call failed: {out2}")
            check(len(fp_calls) >= 1 and all(c == 1 for c in fp_calls), f"Expected sdk_catalog recompute after epoch bump: {fp_calls}")
            check(out2.result_payload.get("raw_output") == "v2", f"Expected respawned worker to see VER='v2': {out2.result_payload}")
            _ = tier1_group_key_for(con_desc)
    finally:
        pool.prepare_lifo_shutdown(grace_ms=500)
        pool.collect_lifo_shutdown_diagnostics()
