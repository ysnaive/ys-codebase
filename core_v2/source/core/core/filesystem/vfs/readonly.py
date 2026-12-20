"""雙層 VFS 路徑匹配與 OS 檔案唯讀位元同步策略。
職責邊界: 負責受保護 HostPath 判定、授權寫入通道(Tunnel)與跨平台 chmod 同步; 不做 URI 路由或目錄權限。
信任等級: 公開安全邊界，強制驗 HostPath 與純型別，OS 探測與 chmod 前必以 has_symlink_raw_path 與 lstat 擋符號連結。
並發與跨平台: 狀態與 chmod 受可重入 RLock 保護(鎖外跑 matcher 防死鎖); Windows 含 FILE_ATTRIBUTE_READONLY 與重試。
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
import stat
import threading
import time
from typing import Callable, ClassVar, Iterator, Optional, Sequence
from weakref import WeakKeyDictionary

from core.filesystem.fs import has_symlink_raw_path
from core.foundation.errors import ErrorCode, YscbError, safe_exception_summary
from core.foundation.primitives import IS_WINDOWS, HostPath, require_pure_int, require_pure_str, require_typed_tuple


def _validate_failed_path_pairs(raw: Sequence[tuple[HostPath, str]]) -> tuple[tuple[HostPath, str], ...]:
    """raw -> 驗二元序列、HostPath 與 UTF-8 純 str -> tuple，違規拋錯。"""
    if isinstance(raw, (str, bytes, bytearray, memoryview)) or not isinstance(raw, Sequence):
        raise ValueError("ReadonlySyncResult.failed_paths must be a Sequence of (HostPath, str) pairs.")
    cleaned: list[tuple[HostPath, str]] = []
    for item in raw:
        if isinstance(item, (str, bytes, bytearray, memoryview)) or not isinstance(item, Sequence) or len(item) != 2:
            raise ValueError("ReadonlySyncResult.failed_paths entry must be a (HostPath, str) pair.")
        hp, reason = item[0], item[1]
        if not isinstance(hp, HostPath):
            raise ValueError(f"ReadonlySyncResult.failed_paths requires (HostPath, str), got {item!r}")
        clean_reason = require_pure_str(reason, "failed_paths.reason")
        cleaned.append((hp, clean_reason))
    return tuple(cleaned)


def _is_stat_os_readonly(st: os.stat_result) -> bool:
    """stat_result -> 非檔案回 False，依 Windows 唯讀旗標或 POSIX 0o222 無寫入位元判定 -> bool。"""
    if not stat.S_ISREG(st.st_mode):
        return False
    if IS_WINDOWS:
        return bool(st.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY) or ((st.st_mode & stat.S_IWRITE) == 0)
    return (stat.S_IMODE(st.st_mode) & 0o222) == 0


# Why: Windows 防毒或索引暫佔檔案致 chmod 拋 PermissionError，需退避重試。
def _chmod_with_nt_retry(raw_path: str, mode: int) -> None:
    """raw_path 與 mode -> 跑 os.chmod，Windows 遇 PermissionError 線性退避重試至多 6 次 -> 失敗拋 OSError。"""
    max_attempts = 6 if IS_WINDOWS else 1
    for attempt in range(max_attempts):
        try:
            os.chmod(raw_path, mode)
            return
        except PermissionError:
            if attempt + 1 >= max_attempts:
                raise
            time.sleep(0.01 * (attempt + 1))


@dataclass(frozen=True, slots=True)
class ReadonlySyncResult:
    """批次同步 OS 唯讀統計值物件; Post-init: 計數 >=0 且 failed_paths 為純 (HostPath, str) 元組。"""

    locked_count: int
    already_locked_count: int
    unlocked_count: int
    failed_paths: tuple[tuple[HostPath, str], ...] = ()

    def __post_init__(self) -> None:
        """統計欄 -> 驗計數 >=0 純 int 並正規化 failed_paths 寫回凍結實例 -> 違規拋錯。"""
        require_pure_int(self.locked_count, "ReadonlySyncResult.locked_count", min_val=0)
        require_pure_int(self.already_locked_count, "ReadonlySyncResult.already_locked_count", min_val=0)
        require_pure_int(self.unlocked_count, "ReadonlySyncResult.unlocked_count", min_val=0)
        object.__setattr__(self, "failed_paths", _validate_failed_path_pairs(self.failed_paths))


class _ReadonlyPolicyInternals:
    """以 WeakKeyDictionary 綁定 ReadonlyPolicy 與 (RLock, _managed_locked) 之橋接器; 隨 GC 釋放。"""
    _STATE: ClassVar[WeakKeyDictionary[ReadonlyPolicy, tuple[threading.RLock, set[HostPath]]]] = WeakKeyDictionary()

    @classmethod
    def bind(cls, policy: ReadonlyPolicy, lock: threading.RLock, managed_locked: set[HostPath]) -> None:
        """policy/RLock/_managed_locked -> 寫入 WeakKeyDictionary -> 無回傳。"""
        cls._STATE[policy] = (lock, managed_locked)

    @classmethod
    def discard_and_was_managed(cls, policy: ReadonlyPolicy, old_path: HostPath) -> bool:
        """policy 與 old_path -> 查弱引用表並持 RLock 移除受管紀錄 -> 原受管回 True 否則 False。"""
        entry = cls._STATE.get(policy)
        if entry is None:
            return False
        lock, managed = entry
        with lock:
            if old_path in managed:
                managed.discard(old_path)
                return True
            return False


class ReadonlyPolicy:
    """結合路徑匹配器與 OS 唯讀執行之雙層防護器; Post-init: 匹配器與 _managed_locked 受可重入 _lock 保護。"""

    def __init__(
        self,
        matcher: Optional[Callable[[HostPath], bool]] = None,
        *,
        owner_matcher: Optional[Callable[[HostPath, str], bool]] = None,
    ) -> None:
        """選填 matcher/owner_matcher -> 驗可呼叫後建 RLock、受管集並註冊橋接 -> 非可呼叫拋錯。"""
        if matcher is not None and not callable(matcher):
            raise ValueError("ReadonlyPolicy matcher must be callable or None.")
        if owner_matcher is not None and not callable(owner_matcher):
            raise ValueError("ReadonlyPolicy owner_matcher must be callable or None.")
        self._lock = threading.RLock()
        self._matcher: Optional[Callable[[HostPath], bool]] = matcher
        self._owner_matcher: Optional[Callable[[HostPath, str], bool]] = owner_matcher
        self._synced_protected: frozenset[HostPath] = frozenset()
        self._managed_locked: set[HostPath] = set()
        _ReadonlyPolicyInternals.bind(self, self._lock, self._managed_locked)

    def update_matcher(
        self,
        matcher: Callable[[HostPath], bool],
        *,
        owner_matcher: Optional[Callable[[HostPath, str], bool]] = None,
    ) -> None:
        """matcher 與選填 owner_matcher -> 驗可呼叫後持 _lock 原子替換 -> 違規拋錯。"""
        if not callable(matcher):
            raise ValueError("ReadonlyPolicy.update_matcher requires a callable matcher.")
        if owner_matcher is not None and not callable(owner_matcher):
            raise ValueError("ReadonlyPolicy.update_matcher owner_matcher must be callable or None.")
        with self._lock:
            self._matcher = matcher
            self._owner_matcher = owner_matcher

    def can_owner_tunnel(self, path: HostPath, owner: str) -> bool:
        """HostPath 與非空純 str owner -> 鎖內快照 _owner_matcher 並鎖外呼叫 -> bool，違規拋錯。"""
        if not isinstance(path, HostPath):
            raise ValueError(f"ReadonlyPolicy.can_owner_tunnel requires HostPath, got {path!r}")
        clean_owner = require_pure_str(owner, "owner", non_empty=True).strip()
        with self._lock:
            # Why: 鎖內僅取引用、鎖外跑回呼，防外部 matcher 取他鎖死鎖。
            owner_matcher = self._owner_matcher
        if owner_matcher is None:
            return False
        return bool(owner_matcher(path, clean_owner))

    def is_protected(self, path: HostPath) -> bool:
        """HostPath -> 鎖內快照 _matcher/_synced_protected，鎖外委派或查集 -> bool，型別拋錯。"""
        if not isinstance(path, HostPath):
            raise ValueError(f"ReadonlyPolicy.is_protected requires HostPath, got {path!r}")
        with self._lock:
            matcher = self._matcher
            synced = self._synced_protected
        if matcher is not None:
            return bool(matcher(path))
        return path in synced

    def _set_file_readonly_verified_locked(
        self,
        path: HostPath,
        raw_p: str,
        *,
        readonly: bool,
        pre_stat: Optional[os.stat_result] = None,
    ) -> bool:
        """已持 _lock 且呼叫端已驗無連結之常規檔模式切換輔助 -> 依 readonly 執行 chmod 並同步維護 _managed_locked -> 常規檔成功回 True，缺檔或目錄回 False。"""
        st = pre_stat
        if st is None:
            try:
                st = os.lstat(raw_p)
            except FileNotFoundError:
                if not readonly:
                    self._managed_locked.discard(path)
                return False
        if not stat.S_ISREG(st.st_mode):
            return False
        if readonly:
            target_mode = stat.S_IREAD if IS_WINDOWS else ((st.st_mode & 0o777) & ~0o222)
            _chmod_with_nt_retry(raw_p, target_mode)
            self._managed_locked.add(path)
        else:
            target_mode = (stat.S_IREAD | stat.S_IWRITE) if IS_WINDOWS else ((st.st_mode & 0o777) | 0o200)
            _chmod_with_nt_retry(raw_p, target_mode)
            self._managed_locked.discard(path)
        return True

    def is_os_readonly(self, path: HostPath) -> bool:
        """HostPath -> 驗無連結後 lstat(無鎖，OSError 回 False) -> 常規唯讀檔回 True，型別拋錯。"""
        if not isinstance(path, HostPath):
            raise ValueError(f"ReadonlyPolicy.is_os_readonly requires HostPath, got {path!r}")
        raw_p = str(path)
        if has_symlink_raw_path(raw_p):
            return False
        try:
            st = os.lstat(raw_p)
        except OSError:
            return False
        return _is_stat_os_readonly(st)

    def lock_file(self, path: HostPath) -> bool:
        """HostPath -> 驗無連結後持 _lock lstat 並 chmod 剝除寫入位元(保留既有可執行位元)入集 -> 缺檔或目錄回 False，連結拋 ACCESS_DENIED。"""
        if not isinstance(path, HostPath):
            raise ValueError(f"ReadonlyPolicy.lock_file requires HostPath, got {path!r}")
        raw_p = str(path)
        if has_symlink_raw_path(raw_p):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing readonly lock across symlink path: {raw_p}")
        with self._lock:
            return self._set_file_readonly_verified_locked(path, raw_p, readonly=True)

    def unlock_file(self, path: HostPath) -> bool:
        """HostPath -> 驗無連結後持 _lock lstat 並 chmod 恢復擁有者寫入位元(保留既有可執行位元)移出受管集 -> 缺檔或目錄回 False，連結拋 ACCESS_DENIED。"""
        if not isinstance(path, HostPath):
            raise ValueError(f"ReadonlyPolicy.unlock_file requires HostPath, got {path!r}")
        raw_p = str(path)
        if has_symlink_raw_path(raw_p):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing readonly unlock across symlink path: {raw_p}")
        with self._lock:
            return self._set_file_readonly_verified_locked(path, raw_p, readonly=False)

    def sync_files(self, protected_paths: Sequence[HostPath]) -> ReadonlySyncResult:
        """HostPath 序列 -> 去重後持 _lock 排序單趟驗無連結與 lstat 解鎖舊檔並加鎖目標常規檔，錯誤入 failed_paths -> ReadonlySyncResult。"""
        validated = require_typed_tuple(protected_paths, HostPath, "protected_paths")
        desired_order: list[HostPath] = []
        desired_set: set[HostPath] = set()
        for hp in validated:
            if hp not in desired_set:
                desired_set.add(hp)
                desired_order.append(hp)
        locked_count = 0
        already_locked_count = 0
        unlocked_count = 0
        failed: list[tuple[HostPath, str]] = []
        with self._lock:
            # Why: 依 comparison_key 固定順序解鎖，確保批次副作用具決定性。
            stale_paths = sorted(
                self._managed_locked - desired_set,
                key=lambda item: item.comparison_key,
            )
            self._synced_protected = frozenset(desired_set)
            for old_hp in stale_paths:
                old_raw = str(old_hp)
                try:
                    if not has_symlink_raw_path(old_raw):
                        try:
                            old_st = os.lstat(old_raw)
                        except OSError:
                            old_st = None
                        if old_st is not None and _is_stat_os_readonly(old_st):
                            if self._set_file_readonly_verified_locked(old_hp, old_raw, readonly=False, pre_stat=old_st):
                                unlocked_count += 1
                                continue
                    self._managed_locked.discard(old_hp)
                except (OSError, YscbError) as exc:
                    failed.append((old_hp, safe_exception_summary(exc)))
            for hp in desired_order:
                raw_p = str(hp)
                try:
                    if has_symlink_raw_path(raw_p):
                        raise YscbError(ErrorCode.ACCESS_DENIED, f"Symlink path rejected in sync_files: {raw_p}")
                    st = os.lstat(raw_p)
                    if not stat.S_ISREG(st.st_mode):
                        failed.append((hp, "Target path is not a regular file."))
                        continue
                    if _is_stat_os_readonly(st):
                        already_locked_count += 1
                        self._managed_locked.add(hp)
                    elif self._set_file_readonly_verified_locked(hp, raw_p, readonly=True, pre_stat=st):
                        locked_count += 1
                except (OSError, YscbError) as exc:
                    failed.append((hp, safe_exception_summary(exc)))
        return ReadonlySyncResult(
            locked_count=locked_count,
            already_locked_count=already_locked_count,
            unlocked_count=unlocked_count,
            failed_paths=tuple(failed),
        )

    @contextmanager
    def authorized_write_tunnel(self, path: HostPath) -> Iterator[None]:
        """HostPath 通道 -> 驗無連結後持 _lock 單次 lstat 暫解唯讀，yield 後 finally 重驗無連結且存在時重上鎖 -> 連結拋 ACCESS_DENIED。"""
        if not isinstance(path, HostPath):
            raise ValueError(f"authorized_write_tunnel requires HostPath, got {path!r}")
        raw_p = str(path)
        if has_symlink_raw_path(raw_p):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing write tunnel across symlink path: {raw_p}")
        # Why: 嚴格於進入 self._lock 前在鎖外評估 is_protected，杜絕持鎖執行外部 matcher 引發跨模組鎖序反轉。
        protected_by_policy = self.is_protected(path)
        with self._lock:
            try:
                pre_st = os.lstat(raw_p)
            except OSError:
                pre_st = None
            was_os_ro = pre_st is not None and _is_stat_os_readonly(pre_st)
            should_relock = was_os_ro or protected_by_policy
            if was_os_ro and pre_st is not None:
                self._set_file_readonly_verified_locked(path, raw_p, readonly=False, pre_stat=pre_st)
            try:
                yield
            finally:
                # Why: yield 期間路徑可能被刪或換連結，重鎖前須重驗防 TOCTOU。
                if should_relock and not has_symlink_raw_path(raw_p) and os.path.lexists(raw_p):
                    try:
                        self._set_file_readonly_verified_locked(path, raw_p, readonly=True)
                    except OSError:
                        if os.path.isfile(raw_p):
                            raise


def vfs_relocate_readonly_entry(
    policy: ReadonlyPolicy,
    old_path: HostPath,
    new_path: HostPath,
    *,
    src_protected: bool,
    dst_protected: bool,
    was_src_os_ro: bool,
) -> None:
    """policy、新舊 HostPath 與旗標 -> 清舊紀錄並依 dst_protected 或原唯讀加解鎖新路徑(含 chmod) -> 連結拋 ACCESS_DENIED。"""
    was_managed = _ReadonlyPolicyInternals.discard_and_was_managed(policy, old_path)
    if dst_protected:
        policy.lock_file(new_path)
    elif was_src_os_ro and (was_managed or src_protected):
        policy.unlock_file(new_path)
