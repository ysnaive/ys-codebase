"""職責:實作EventMetadata/UNORDERED折疊/靜態過濾/ScopedHop驗環,不派發任務
信任:過濾器與JSON經深拷貝凍結
並發:零I/O,Outbox與Queue獨立Lock
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import threading
from types import MappingProxyType
from typing import Callable, Generic, Mapping, Optional, Protocol, Sequence, TypeVar

from core.foundation.codec import DataclassCodec, infer_sequence_element_dataclass
from core.foundation.errors import EventCycleError
from core.foundation.json_strict import (
    JsonObject,
    JsonPrimitive,
    JsonValue,
    clone_strict_json_object,
    validate_json_primitive,
)
from core.foundation.primitives import (
    EventId,
    TaskId,
    is_valid_type_annotation,
    require_pure_bool,
    require_pure_str,
    require_typed_tuple,
)

TPayload = TypeVar("TPayload")
TIn = TypeVar("TIn")
TIn_co = TypeVar("TIn_co", covariant=True)
ScopedHop = tuple[str, EventId]


class EventOrdering(Enum):
    """控制雙緩衝採單輪折疊或FIFO之Enum"""

    UNORDERED = "unordered"
    ORDERED = "ordered"


def normalize_payload_filter(
    payload_filter: Optional[Mapping[str, Sequence[JsonPrimitive]]],
) -> Optional[Mapping[str, tuple[JsonPrimitive, ...]]]:
    """入Mapping->驗str鍵與基礎序列凍結->回MappingProxyType/拋錯"""
    if payload_filter is None:
        return None
    if not isinstance(payload_filter, Mapping):
        raise ValueError(f"payload_filter must be a Mapping, got {payload_filter!r}")
    normalized: dict[str, tuple[JsonPrimitive, ...]] = {}
    for key, allowed in payload_filter.items():
        require_pure_str(key, "payload_filter key")
        if isinstance(allowed, (str, bytes, bytearray)) or not isinstance(allowed, Sequence):
            raise ValueError(f"payload_filter[{key!r}] must be a non-string Sequence of JsonPrimitive.")
        items = tuple(allowed)
        for item in items:
            validate_json_primitive(item, f"payload_filter[{key!r}]")
        normalized[key] = items
    return MappingProxyType(normalized)


@dataclass(frozen=True, slots=True)
class EventMetadata(Generic[TPayload]):
    """事件ID/型別/折疊序凍結契約,建構後不可變"""

    event_id: EventId
    payload_type: type[TPayload]
    ordering: EventOrdering = EventOrdering.UNORDERED
    description: str = ""

    def __post_init__(self) -> None:
        """入self->驗EventId/type/順序/str->回None/拋ValueError"""
        if not isinstance(self.event_id, EventId):
            raise ValueError(f"EventMetadata.event_id must be EventId, got {self.event_id!r}")
        if not is_valid_type_annotation(self.payload_type):
            raise ValueError(f"EventMetadata.payload_type must be a valid type or alias, got {self.payload_type!r}")
        if not isinstance(self.ordering, EventOrdering):
            raise ValueError(f"EventMetadata.ordering must be EventOrdering, got {self.ordering!r}")
        require_pure_str(self.description, "EventMetadata.description")


def hop_conflicts(existing: ScopedHop, cand_scope: str, cand_id: EventId) -> bool:
    """入ScopedHop/scope/id->判空scope萬用或同名衝突->回bool"""
    ex_scope, ex_id = existing
    if ex_id != cand_id:
        return False
    return not ex_scope or not cand_scope or ex_scope == cand_scope


def _merge_single_scoped_hop(merged_hops: list[ScopedHop], hop: ScopedHop) -> None:
    """入累積跳點串列與新ScopedHop -> 空scope收斂同事件為單一萬用跳點，否則去重原地附加（無I/O） -> 回None。"""
    h_scope, h_eid = hop
    if not h_scope:
        seen_wildcard = False
        filtered: list[ScopedHop] = []
        for ex_scope, ex_eid in merged_hops:
            if ex_eid != h_eid:
                filtered.append((ex_scope, ex_eid))
            elif not seen_wildcard:
                seen_wildcard = True
                filtered.append(("", h_eid))
        if not seen_wildcard:
            filtered.append(("", h_eid))
        merged_hops[:] = filtered
        return
    if any(ex_eid == h_eid and (not ex_scope or ex_scope == h_scope) for ex_scope, ex_eid in merged_hops):
        return
    merged_hops.append(hop)


@dataclass(frozen=True, slots=True)
class CausalLineage:
    """事件祖先鏈凍結物件,chain與scopes等長無衝突"""

    chain: tuple[EventId, ...] = ()
    scopes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """入self->轉tuple補空scope攔衝突->回None/拋錯"""
        c_tup = require_typed_tuple(self.chain, EventId, "CausalLineage.chain")
        s_tup = require_typed_tuple(self.scopes, str, "CausalLineage.scopes")
        if len(s_tup) not in (0, len(c_tup)):
            raise ValueError("CausalLineage.scopes must be empty or match CausalLineage.chain length.")
        eff_s = s_tup if s_tup else tuple("" for _ in c_tup)
        seen_hops: list[ScopedHop] = []
        for sc, eid in zip(eff_s, c_tup):
            if any(hop_conflicts(prev, sc, eid) for prev in seen_hops):
                raise ValueError(f"CausalLineage contains conflicting duplicate hop {(sc, eid)!r}")
            seen_hops.append((sc, eid))
        object.__setattr__(self, "chain", c_tup)
        object.__setattr__(self, "scopes", eff_s)

    def scoped_hops(self) -> tuple[ScopedHop, ...]:
        """入self->配對scopes與chain->回ScopedHop元組"""
        return tuple(zip(self.scopes, self.chain))

    def advance(
        self,
        next_event_id: EventId,
        *,
        source_task: Optional[str] = None,
        workspace_scope: str = "",
    ) -> CausalLineage:
        """入id/scope->驗閉環加跳點->回CausalLineage/拋EventCycleError"""
        if not isinstance(next_event_id, EventId):
            raise ValueError(f"next_event_id must be EventId, got {next_event_id!r}")
        require_pure_str(workspace_scope, "workspace_scope")
        if source_task is not None:
            require_pure_str(source_task, "source_task")
        cur_hops = self.scoped_hops()
        if any(hop_conflicts(h, workspace_scope, next_event_id) for h in cur_hops):
            cycle_str = " -> ".join([*(str(e) for e in self.chain), str(next_event_id)])
            raise EventCycleError(
                f"Event causal cycle detected: {cycle_str}",
                source_task=source_task,
            )
        return CausalLineage(
            chain=(*self.chain, next_event_id),
            scopes=(*(s for s, _ in cur_hops), workspace_scope),
        )

    @staticmethod
    def merge(lineages: Sequence[CausalLineage]) -> CausalLineage:
        """入lineages->保序去重收斂萬用->回CausalLineage/拋錯"""
        lin_tup = require_typed_tuple(lineages, CausalLineage, "CausalLineage.merge lineages")
        merged_hops: list[ScopedHop] = []
        for lin in lin_tup:
            for hop in lin.scoped_hops():
                _merge_single_scoped_hop(merged_hops, hop)
        return CausalLineage(
            chain=tuple(eid for _s, eid in merged_hops),
            scopes=tuple(s for s, _eid in merged_hops),
        )


@dataclass(frozen=True, slots=True)
class RawEventRecord:
    """已完成因果推進與深拷貝之凍結事件紀錄"""

    event_id: EventId
    emitter_task: TaskId
    raw_payload: JsonObject
    ordering: EventOrdering
    lineage: CausalLineage = field(default_factory=CausalLineage)

    def __post_init__(self) -> None:
        """入self->驗ID/順序/因果鏈並深拷貝JSON->回None/拋錯"""
        if not isinstance(self.event_id, EventId) or not isinstance(self.emitter_task, TaskId):
            raise ValueError("RawEventRecord requires EventId and TaskId.")
        if not isinstance(self.ordering, EventOrdering) or not isinstance(self.lineage, CausalLineage):
            raise ValueError("RawEventRecord requires EventOrdering and CausalLineage.")
        object.__setattr__(
            self,
            "raw_payload",
            clone_strict_json_object(self.raw_payload, label="RawEventRecord.raw_payload"),
        )


@dataclass(frozen=True, slots=True)
class EventBatchEnvelope:
    """雙緩衝批次封套,負載深拷貝且因果鏈對齊"""

    event_id: EventId
    ordering: EventOrdering
    payloads: tuple[JsonObject, ...]
    merged_lineage: CausalLineage
    record_lineages: tuple[CausalLineage, ...] = ()

    def __post_init__(self) -> None:
        """入self->深拷貝payloads驗因果鏈對齊->回None/拋錯"""
        if not isinstance(self.event_id, EventId) or not isinstance(self.ordering, EventOrdering):
            raise ValueError("EventBatchEnvelope requires EventId and EventOrdering.")
        if not isinstance(self.merged_lineage, CausalLineage):
            raise ValueError("EventBatchEnvelope.merged_lineage must be CausalLineage.")
        if isinstance(self.payloads, (str, bytes)) or not isinstance(self.payloads, Sequence):
            raise ValueError("EventBatchEnvelope.payloads must be a non-string Sequence.")
        if isinstance(self.record_lineages, (str, bytes)) or not isinstance(self.record_lineages, Sequence):
            raise ValueError("EventBatchEnvelope.record_lineages must be a non-string Sequence.")
        p_tup = tuple(
            clone_strict_json_object(p, label="EventBatchEnvelope.payloads") for p in self.payloads
        )
        l_tup = tuple(self.record_lineages)
        if any(not isinstance(lin, CausalLineage) for lin in l_tup):
            raise ValueError("EventBatchEnvelope.record_lineages elements must be CausalLineage.")
        if l_tup and len(l_tup) != len(p_tup):
            raise ValueError("EventBatchEnvelope.record_lineages length must match payloads.")
        object.__setattr__(self, "payloads", p_tup)
        object.__setattr__(self, "record_lineages", l_tup)

    def filter_for_subscription(
        self,
        payload_filter: Optional[Mapping[str, tuple[JsonPrimitive, ...]]],
    ) -> tuple[tuple[JsonObject, ...], CausalLineage]:
        """入filter->篩payloads合命中因果鏈->回(tuple,CausalLineage)"""
        norm_filter = normalize_payload_filter(payload_filter)
        if not norm_filter:
            return (self.payloads, self.merged_lineage)
        eff_lineages = self.record_lineages or (self.merged_lineage,) * len(self.payloads)
        matched = [
            (raw, lin)
            for raw, lin in zip(self.payloads, eff_lineages)
            if _payload_matches_filter(raw, norm_filter)
        ]
        if not matched:
            return ((), CausalLineage())
        return (
            tuple(raw for raw, _lin in matched),
            CausalLineage.merge([lin for _raw, lin in matched]),
        )


class BoundEventSubscription(Protocol, Generic[TIn_co]):
    """共變安全訂閱Protocol,隔離解碼與輸入轉型"""

    @property
    def event_id(self) -> EventId:
        """入self->讀事件ID->回EventId"""
        ...

    @property
    def payload_filter(self) -> Optional[Mapping[str, tuple[JsonPrimitive, ...]]]:
        """入self->讀靜態過濾器->回Mapping|None"""
        ...

    @property
    def background_only(self) -> bool:
        """入self->讀背景脫鉤旗標->回bool"""
        ...

    def decode_and_map(self, raw_payloads: Sequence[JsonObject]) -> Optional[TIn_co]:
        """入JSON序列->過濾解碼跑batch_mapper->回TIn_co|None"""
        ...


@dataclass(frozen=True, slots=True)
class EventSubscriptionSpec(Generic[TPayload, TIn]):
    """綁EventMetadata或EventId至mapper之凍結訂閱規格"""

    event: EventMetadata[TPayload] | EventId
    batch_mapper: Callable[[Sequence[TPayload]], Optional[TIn]]
    payload_filter: Optional[Mapping[str, tuple[JsonPrimitive, ...]]] = None
    payload_type: Optional[type[TPayload]] = None
    background_only: bool = False

    def __post_init__(self) -> None:
        """入self->驗event/mapper/過濾器/背景旗標預檢推導->回None/拋錯"""
        if not isinstance(self.event, (EventMetadata, EventId)):
            raise ValueError(f"EventSubscriptionSpec.event must be EventMetadata or EventId, got {self.event!r}")
        if not callable(self.batch_mapper):
            raise ValueError("EventSubscriptionSpec.batch_mapper must be callable.")
        if self.payload_type is not None and not is_valid_type_annotation(self.payload_type):
            raise ValueError(f"EventSubscriptionSpec.payload_type must be a valid type or alias, got {self.payload_type!r}")
        require_pure_bool(self.background_only, "EventSubscriptionSpec.background_only")
        object.__setattr__(self, "payload_filter", normalize_payload_filter(self.payload_filter))
        if not isinstance(self.event, EventMetadata) and self.payload_type is None:
            infer_sequence_element_dataclass(self.batch_mapper, strict_unresolved=False)

    @property
    def event_id(self) -> EventId:
        """入self->拆EventMetadata或直取ID->回EventId"""
        return self.event.event_id if isinstance(self.event, EventMetadata) else self.event

    def _effective_payload_form(self, *, strict_unresolved: bool) -> Optional[object]:
        """入strict->解析EventMetadata/type/簽章->回型別|None"""
        if isinstance(self.event, EventMetadata):
            return self.event.payload_type
        if self.payload_type is not None:
            return self.payload_type
        _, inf_tp = infer_sequence_element_dataclass(self.batch_mapper, strict_unresolved=strict_unresolved)
        return inf_tp

    def decode_and_map(self, raw_payloads: Sequence[JsonObject]) -> Optional[TIn]:
        """入JSON序列->過濾解碼或深拷貝並映射->回TIn|None"""
        if self.payload_filter:
            raw_payloads = [item for item in raw_payloads if _payload_matches_filter(item, self.payload_filter)]
            if not raw_payloads:
                return None
        form = self._effective_payload_form(strict_unresolved=True)
        if form is not None:
            decoded_batch = tuple(DataclassCodec.decode(form, item) for item in raw_payloads)
            return self.batch_mapper(decoded_batch)
        raw_cast: Sequence[TPayload] = tuple(clone_strict_json_object(item) for item in raw_payloads)
        return self.batch_mapper(raw_cast)


def _scalar_matches_allowed(val: JsonValue, allowed_values: Sequence[JsonPrimitive]) -> bool:
    """入val/允許值->排Enum並分bool/float比對->回bool"""
    if isinstance(val, Enum):
        return False
    for allowed in allowed_values:
        if isinstance(val, bool) != isinstance(allowed, bool) or isinstance(val, float) != isinstance(allowed, float):
            continue
        if val == allowed:
            return True
    return False


def _payload_matches_filter(
    raw: JsonObject,
    payload_filter: Mapping[str, tuple[JsonPrimitive, ...]],
) -> bool:
    """入raw/filter->逐鍵驗純量或list命中->回bool/拋錯"""
    for field_key, allowed_values in payload_filter.items():
        if isinstance(allowed_values, (str, bytes, bytearray)) or not isinstance(allowed_values, Sequence):
            raise ValueError(f"payload_filter[{field_key!r}] must be a non-string Sequence.")
        if field_key not in raw:
            return False
        val = raw[field_key]
        if isinstance(val, (list, tuple)):
            if not any(_scalar_matches_allowed(item, allowed_values) for item in val):
                return False
        elif not _scalar_matches_allowed(val, allowed_values):
            return False
    return True


class TaskLocalOutbox:
    """單步事件暫存匣,Lock護_staged並自base_lineage分支"""

    def __init__(
        self,
        emitter_task: TaskId,
        base_lineage: CausalLineage,
        *,
        workspace_scope: str = "",
    ) -> None:
        """入TaskId/基準鏈/scope->驗型別建Lock->回None/拋錯"""
        if not isinstance(emitter_task, TaskId) or not isinstance(base_lineage, CausalLineage):
            raise ValueError("TaskLocalOutbox requires TaskId and CausalLineage.")
        require_pure_str(workspace_scope, "workspace_scope")
        self._emitter_task = emitter_task
        self._base_lineage = base_lineage
        self._ws_scope = workspace_scope
        self._staged: list[RawEventRecord] = []
        self._lock = threading.Lock()

    @property
    def base_lineage(self) -> CausalLineage:
        """入self->讀入站基準鏈->回CausalLineage"""
        return self._base_lineage

    def compute_immediate_lineage(self, event_id: EventId) -> CausalLineage:
        """入id->自基準鏈算子鏈->回CausalLineage/拋EventCycleError"""
        return self._base_lineage.advance(
            event_id,
            source_task=str(self._emitter_task),
            workspace_scope=self._ws_scope,
        )

    def stage(
        self,
        event_id: EventId,
        raw_payload: JsonObject,
        ordering: EventOrdering = EventOrdering.UNORDERED,
    ) -> RawEventRecord:
        # Why: 自基準鏈分支,同單步多發同型事件不誤報自環
        """入id/負載/順序->分支驗環加鎖暫存->回RawEventRecord/拋錯"""
        branched_lineage = self._base_lineage.advance(
            event_id,
            source_task=str(self._emitter_task),
            workspace_scope=self._ws_scope,
        )
        record = RawEventRecord(
            event_id=event_id,
            emitter_task=self._emitter_task,
            raw_payload=raw_payload,
            ordering=ordering,
            lineage=branched_lineage,
        )
        with self._lock:
            self._staged.append(record)
        return record

    def discard(self) -> None:
        """入self->加鎖清_staged->回None"""
        with self._lock:
            self._staged.clear()

    def drain_committed(self) -> tuple[RawEventRecord, ...]:
        """入self->加鎖排空_staged->回RawEventRecord元組"""
        with self._lock:
            committed = tuple(self._staged)
            self._staged.clear()
            return committed


class DoubleBufferedEventQueue:
    """主控Turn雙緩衝佇列,Lock護寫入與原子交換"""

    def __init__(self) -> None:
        """入self->建Lock與空_staging->回None"""
        self._lock = threading.Lock()
        self._staging: list[RawEventRecord] = []

    @property
    def has_pending(self) -> bool:
        """入self->加鎖判_staging非空->回bool"""
        with self._lock:
            return bool(self._staging)

    def append_committed(self, records: Sequence[RawEventRecord]) -> None:
        """入records->驗型別加鎖追加_staging->回None/拋錯"""
        tup = require_typed_tuple(records, RawEventRecord, "DoubleBufferedEventQueue.append_committed")
        if not tup:
            return
        with self._lock:
            self._staging.extend(tup)

    def clear(self) -> None:
        """入self->加鎖清_staging->回None"""
        with self._lock:
            self._staging.clear()

    def freeze_and_swap(self) -> tuple[EventBatchEnvelope, ...]:
        """入self->加鎖換_staging鎖外折UNORDERED->回封套tuple"""
        with self._lock:
            if not self._staging:
                return ()
            # Why: 鎖內僅換指標,折疊與因果合併移出臨界區
            frozen = self._staging
            self._staging = []

        envelopes: list[EventBatchEnvelope] = []
        unordered_index_by_id: dict[EventId, int] = {}
        unordered_groups: dict[EventId, list[RawEventRecord]] = {}

        for rec in frozen:
            if rec.ordering == EventOrdering.ORDERED:
                envelopes.append(
                    EventBatchEnvelope(
                        event_id=rec.event_id,
                        ordering=EventOrdering.ORDERED,
                        payloads=(rec.raw_payload,),
                        merged_lineage=rec.lineage,
                        record_lineages=(rec.lineage,),
                    )
                )
            elif rec.event_id not in unordered_groups:
                unordered_index_by_id[rec.event_id] = len(envelopes)
                unordered_groups[rec.event_id] = [rec]
                envelopes.append(
                    EventBatchEnvelope(
                        event_id=rec.event_id,
                        ordering=EventOrdering.UNORDERED,
                        payloads=(),
                        merged_lineage=CausalLineage(),
                    )
                )
            else:
                unordered_groups[rec.event_id].append(rec)

        for eid, group in unordered_groups.items():
            slot = unordered_index_by_id[eid]
            rec_lins = tuple(r.lineage for r in group)
            envelopes[slot] = EventBatchEnvelope(
                event_id=eid,
                ordering=EventOrdering.UNORDERED,
                payloads=tuple(r.raw_payload for r in group),
                merged_lineage=CausalLineage.merge(rec_lins),
                record_lineages=rec_lins,
            )
        return tuple(envelopes)
