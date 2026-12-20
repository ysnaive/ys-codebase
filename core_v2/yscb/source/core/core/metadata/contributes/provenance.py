"""零魔術鍵之 RFC 6901 JSON Pointer 外帶溯源圖與合併追蹤器。
職責邊界：負責指標轉義、貢獻鏈紀錄、來源查詢與子樹修剪；不做合併或 I/O。
信任等級：Entry 與 Graph 強制純 str 非空守門；Tracker 僅供內部呼叫。
並發與 I/O：零 I/O；Entry 與 Graph 唯讀無鎖共享，Tracker 為單次合併私有狀態。
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping, Optional

from core.foundation.primitives import (
    HostPath,
    JsonValue,
    MutableJsonObject,
    require_pure_str,
    require_typed_tuple,
)


def ctb_join_pointer(parent: str, token: str) -> str:
    """輸入父指標（'' 或 '/' 開頭）與子鍵 token -> 依 RFC 6901 先轉 '~' 再轉 '/' 後以 '/' 串接（無鎖無 I/O） -> 回傳子指標。"""
    # Why: 依 RFC 6901 先轉 '~' 再轉 '/'，防止含斜線或波浪號之鍵發生路徑偽造碰撞。
    escaped = token.replace("~", "~0").replace("/", "~1")
    return f"{parent}/{escaped}"


@dataclass(frozen=True, slots=True)
class ProvenanceEntry:
    """單一 JSON Pointer 節點之不可變溯源值物件。Post-init Invariants：frozen/slots 唯讀，指標為 '' 或 '/' 開頭純 str，contributors 非空，無需鎖。"""

    json_pointer: str
    contributors: tuple[str, ...]
    final_owner: str

    def __post_init__(self) -> None:
        """輸入初始欄位 -> 驗指標與 final_owner 純 str、檢查前綴並正規化非空 contributors 元組，無鎖無 I/O -> 違規拋 ValueError。"""
        require_pure_str(self.json_pointer, "ProvenanceEntry.json_pointer")
        if self.json_pointer != "" and not self.json_pointer.startswith("/"):
            raise ValueError(
                f"ProvenanceEntry.json_pointer must be '' or start with '/', got {self.json_pointer!r}"
            )
        tup = require_typed_tuple(self.contributors, str, "ProvenanceEntry.contributors")
        if not tup or any(not item.strip() for item in tup):
            raise ValueError("ProvenanceEntry.contributors must contain at least one non-empty donor string.")
        object.__setattr__(self, "contributors", tup)
        require_pure_str(self.final_owner, "ProvenanceEntry.final_owner", non_empty=True)


class ProvenanceGraph:
    """提供精確 RFC 6901 JSON Pointer 來源查詢之唯讀外帶溯源索引。Post-init Invariants：_entries 排序封裝 MappingProxyType，鍵與項目指標一致，無鎖安全。"""

    def __init__(self, entries: Mapping[str, ProvenanceEntry]) -> None:
        """輸入指標對 ProvenanceEntry 映射 -> 按鍵排序驗純 str 鍵、實例與指標一致後封裝唯讀映射，無鎖無 I/O -> 違規拋 ValueError。"""
        if not isinstance(entries, Mapping):
            raise ValueError(f"ProvenanceGraph.entries must be a Mapping, got {entries!r}")
        validated: dict[str, ProvenanceEntry] = {}
        for ptr_key in sorted(entries.keys()):
            require_pure_str(ptr_key, "ProvenanceGraph pointer key")
            entry = entries[ptr_key]
            if not isinstance(entry, ProvenanceEntry):
                raise ValueError(f"ProvenanceGraph value at {ptr_key!r} must be ProvenanceEntry, got {entry!r}")
            if entry.json_pointer != ptr_key:
                raise ValueError(
                    f"ProvenanceGraph key {ptr_key!r} mismatches entry.json_pointer {entry.json_pointer!r}"
                )
            validated[ptr_key] = entry
        self._entries: Mapping[str, ProvenanceEntry] = MappingProxyType(validated)

    def origin_for(self, json_pointer: str) -> Optional[ProvenanceEntry]:
        """輸入 JSON Pointer 純 str -> 驗純 str 後於 _entries 精確查找，無鎖無 I/O -> 命中回傳 ProvenanceEntry，否則 None；非純 str 拋 ValueError。"""
        require_pure_str(json_pointer, "json_pointer")
        return self._entries.get(json_pointer)

    def contributors_for(self, json_pointer: str) -> tuple[str, ...]:
        """輸入 JSON Pointer 純 str -> 驗純 str 後讀取拓撲序貢獻者鏈，無鎖無 I/O -> 命中回傳非空 tuple，否則 ()；非純 str 拋 ValueError。"""
        require_pure_str(json_pointer, "json_pointer")
        entry = self._entries.get(json_pointer)
        return entry.contributors if entry is not None else ()

    def pointers_by_donor(self, donor: str) -> tuple[str, ...]:
        """輸入非空純 str donor -> 驗非空純 str 後掃描預排序 _entries 篩選含 donor 指標，無鎖無 I/O -> 回傳字典序 tuple；違規拋 ValueError。"""
        require_pure_str(donor, "donor", non_empty=True)
        return tuple(ptr for ptr, entry in self._entries.items() if donor in entry.contributors)

    def to_json(self) -> MutableJsonObject:
        """輸入唯讀 ProvenanceGraph -> 按預排序指標將 contributors 轉新 list 並組裝字典，無鎖無 I/O -> 回傳獨立 MutableJsonObject。"""
        out: MutableJsonObject = {}
        for ptr, entry in self._entries.items():
            out[ptr] = {
                "contributors": list(entry.contributors),
                "final_owner": entry.final_owner,
            }
        return out


class CtbWorkspaceProvenanceGraph(ProvenanceGraph):
    """附帶內部工作區根參考之唯讀溯源圖子類別，供聚合結果解碼期執行零系統呼叫 UNC 邊界核對。"""

    def __init__(self, entries: Mapping[str, ProvenanceEntry], *, workspace_root: Optional[HostPath] = None) -> None:
        """輸入溯源項目映射與選配工作區根 -> 委派父類驗證封裝並綁定唯讀 workspace_root -> 違規拋 ValueError。"""
        super().__init__(entries)
        self.workspace_root: Optional[HostPath] = workspace_root


class CtbProvenanceTracker:
    """拓撲合併期累積各指標貢獻鏈與最終擁有者之內部建構器。Post-init Invariants：雙字典鍵集合同步，限單執行緒局部持有，由 build() 產出唯讀圖。"""

    def __init__(self, *, yscb_root: Optional[HostPath] = None) -> None:
        """於單一目標模組拓撲合併啟動時呼叫 -> 初始化空的 _contributors、_owners 與選配工作區根 -> 回傳 None 且不拋例外。"""
        self._contributors: dict[str, list[str]] = {}
        self._owners: dict[str, str] = {}
        self._yscb_root: Optional[HostPath] = yscb_root

    def has_donor(self, json_pointer: str, donor: str) -> bool:
        """輸入已正規化之 json_pointer 與 donor -> 唯讀檢查該指標貢獻鏈是否已含 donor，無鎖無 I/O -> 包含回傳 True，否則 False。"""
        return donor in self._contributors.get(json_pointer, ())

    def touch(self, json_pointer: str, donor: str, *, update_owner: bool = True) -> None:
        """輸入指標、donor 與 update_owner -> 保序去重追加貢獻者，允許覆寫或無擁有者時更新 _owners，無鎖無 I/O -> 原位更新回傳 None。"""
        chain = self._contributors.setdefault(json_pointer, [])
        if donor not in chain:
            chain.append(donor)
        # Why: EXTEND 去重命中既有元素時傳 update_owner=False，僅記貢獻者而保留原擁有者。
        if update_owner or json_pointer not in self._owners:
            self._owners[json_pointer] = donor

    def prune_pointer(self, json_pointer: str) -> None:
        """輸入欲連根移除之指標 -> 自雙字典刪除自身並委派 prune_descendants 清除全部子孫鍵，無鎖無 I/O -> 冪等修剪回傳 None。"""
        self._owners.pop(json_pointer, None)
        self._contributors.pop(json_pointer, None)
        self.prune_descendants(json_pointer)

    def prune_descendants(self, json_pointer: str) -> None:
        """輸入即將被覆寫之父指標 -> 保留自身，將根下非空鍵或帶 '/' 邊界子孫鍵自雙字典剔除，無鎖無 I/O -> 完成回傳 None。"""
        if json_pointer == "":
            for key in [k for k in self._owners if k != ""]:
                self._owners.pop(key, None)
                self._contributors.pop(key, None)
            return
        # Why: 非根修剪強制加尾斜線邊界，避免修剪 '/foo' 時誤刪 '/foo_bar' 同前綴兄弟節點。
        prefix = f"{json_pointer}/"
        stale = [k for k in self._owners if k.startswith(prefix)]
        for key in stale:
            self._owners.pop(key, None)
            self._contributors.pop(key, None)

    def record_subtree(self, json_pointer: str, value: JsonValue, donor: str) -> None:
        """輸入目標指標、無循環 JsonValue 與 donor -> 對當前節點 touch 覆寫擁有者並遞迴容器登錄全子樹，無鎖無 I/O -> 回傳 None。"""
        self.touch(json_pointer, donor, update_owner=True)
        if isinstance(value, Mapping):
            for k, v in value.items():
                self.record_subtree(ctb_join_pointer(json_pointer, k), v, donor)
        elif isinstance(value, (list, tuple)):
            for idx, item in enumerate(value):
                self.record_subtree(f"{json_pointer}/{idx}", item, donor)

    def build(self) -> ProvenanceGraph:
        """依賴已累積之非空純 str 來源與合法指標 -> 按鍵建構 ProvenanceEntry 並封裝 ProvenanceGraph，無鎖無 I/O -> 含非法值拋 ValueError。"""
        built: dict[str, ProvenanceEntry] = {}
        for ptr, final_owner in self._owners.items():
            built[ptr] = ProvenanceEntry(
                json_pointer=ptr,
                contributors=tuple(self._contributors[ptr]),
                final_owner=final_owner,
            )
        if self._yscb_root is not None:
            return CtbWorkspaceProvenanceGraph(built, workspace_root=self._yscb_root)
        return ProvenanceGraph(built)

