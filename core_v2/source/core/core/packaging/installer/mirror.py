"""職責:管mirror套件與idx定位/驗簽/合併
信任:快取可竄改,拒連結重驗雜湊
不變量:idx原子寫,留本機既有Zip紀錄
"""

from __future__ import annotations

import os
import stat
from typing import Optional

from core.filesystem.fs import (
    assert_no_symlink_raw_path,
    atomic_write_json,
    has_symlink_raw_path,
    is_symlink_or_reparse,
    read_json_dict,
    resolve_contained_subpath,
    try_resolve_contained_subpath,
)
from core.foundation.errors import ErrorCode, YscbError
from core.foundation.primitives import HostPath, ModuleId, SemVer4
from core.packaging.installer.models import (
    RemoteModuleIndex,
    ins_assert_not_reserved_module_id,
    ins_encode_remote_index,
    ins_parse_remote_index,
    ins_verify_zip_archive,
)


class MirrorStore:
    """不可變鏡像倉;I/O拒連結"""

    def __init__(self, *, yscb_root: HostPath) -> None:
        """入root->拒連結綁根->init"""
        if not isinstance(yscb_root, HostPath):
            raise ValueError(f"MirrorStore.yscb_root must be HostPath, got {yscb_root!r}")
        assert_no_symlink_raw_path(str(yscb_root))
        self._yscb_root = yscb_root
        self._mirror_root = resolve_contained_subpath(yscb_root, ".mirror")

    @property
    def yscb_root(self) -> HostPath:
        """入self->讀屬性->回HostPath"""
        return self._yscb_root

    def has_package(self, module_id: ModuleId, version: SemVer4) -> bool:
        """入id/ver->驗正規檔->回bool"""
        pkg_path = self.get_package_path(module_id, version)
        raw_path = str(pkg_path)
        if is_symlink_or_reparse(raw_path) or has_symlink_raw_path(raw_path):
            return False
        try:
            st = os.lstat(raw_path)
        except OSError:
            return False
        # Why: 拒連結僅認正規檔為有效包
        return stat.S_ISREG(st.st_mode)

    def get_package_path(self, module_id: ModuleId, version: SemVer4) -> HostPath:
        """入id/ver->拒保留字解徑->回HostPath"""
        if not isinstance(module_id, ModuleId):
            raise ValueError(f"MirrorStore.get_package_path requires ModuleId, got {module_id!r}")
        if not isinstance(version, SemVer4):
            raise ValueError(f"MirrorStore.get_package_path requires SemVer4, got {version!r}")
        ins_assert_not_reserved_module_id(module_id, label="MirrorStore.get_package_path module_id")
        return resolve_contained_subpath(self._mirror_root, module_id.value, f"{version}.zip")

    def verify_zip_integrity(
        self,
        zip_path: HostPath,
        *,
        expected_sha256: Optional[str] = None,
        ignore_sha256: bool = False,
    ) -> None:
        """入Zip/sha->驗簽防炸彈->拋錯"""
        ins_verify_zip_archive(
            zip_path,
            expected_sha256=expected_sha256,
            ignore_sha256=ignore_sha256,
        )

    def save_index_cache(self, index: RemoteModuleIndex) -> None:
        """入idx->併舊紀錄原子寫->拋錯"""
        if not isinstance(index, RemoteModuleIndex):
            raise ValueError(f"MirrorStore.save_index_cache requires RemoteModuleIndex, got {index!r}")
        ins_assert_not_reserved_module_id(index.module_id, label="MirrorStore.save_index_cache module_id")
        try:
            prev_idx = self.load_index_cache(index.module_id)
        except YscbError as exc:
            if exc.detail.code == ErrorCode.SECURITY_GATED:
                raise
            prev_idx = None
        # Why: 併本機舊Zip紀錄防淘汰失聯
        eff_idx = index
        if prev_idx is not None:
            merged_rels = dict(index.releases)
            merged_vers = list(index.versions)
            ver_set = set(merged_vers)
            prev_ver_set = set(prev_idx.versions)
            for old_ver_str, old_rel in prev_idx.releases.items():
                if old_ver_str in merged_rels:
                    continue
                try:
                    parsed_old_v = SemVer4.parse(old_ver_str)
                except ValueError:
                    continue
                if self.has_package(index.module_id, parsed_old_v):
                    merged_rels[old_ver_str] = old_rel
                    if (
                        not old_rel.yanked
                        and old_rel.status == "active"
                        and parsed_old_v in prev_ver_set
                        and parsed_old_v not in ver_set
                    ):
                        merged_vers.append(parsed_old_v)
                        ver_set.add(parsed_old_v)
            if len(merged_rels) != len(index.releases):
                eff_idx = RemoteModuleIndex(
                    module_id=index.module_id,
                    versions=tuple(merged_vers),
                    releases=merged_rels,
                )
        idx_path = resolve_contained_subpath(self._mirror_root, index.module_id.value, "index.json")
        atomic_write_json(idx_path, ins_encode_remote_index(eff_idx))

    def load_index_cache(self, module_id: ModuleId) -> Optional[RemoteModuleIndex]:
        """入id->讀檔解析->回idx|None"""
        if not isinstance(module_id, ModuleId):
            raise ValueError(f"MirrorStore.load_index_cache requires ModuleId, got {module_id!r}")
        ins_assert_not_reserved_module_id(module_id, label="MirrorStore.load_index_cache module_id")
        idx_path = try_resolve_contained_subpath(self._mirror_root, module_id.value, "index.json")
        if idx_path is None:
            return None
        raw_doc = read_json_dict(idx_path)
        if raw_doc is None:
            return None
        return ins_parse_remote_index(raw_doc, module_id)
