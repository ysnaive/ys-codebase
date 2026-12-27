"""語意 URI 掛載路由表、Scheme B 14 組標準協定、別名防環與健康診斷。
職責邊界: 組裝 MountRule 與覆寫 VfsProvider 為無單例 UriMountTable，執行別名展開、能力收緊與 HostPath 雙向轉換; 不做授權裁決。
信任等級: 路由核心邊界，公開入口強制驗 scheme、值物件型別、未綁定 @/ 與根目錄符號連結/重解析點。
並發與跨平台: 建構後全不可變(無鎖並發查詢)，反向匹配依 comparison_key 與 normcase 保持決定性。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import os
from pathlib import Path
from typing import BinaryIO, Final, Iterator, Mapping, NoReturn, Optional, Sequence

from core.filesystem.fs import (
    BeforeReplaceHook,
    has_symlink_raw_path,
    is_contained_nonsymlink_path,
    is_symlink_or_reparse,
    resolve_contained_subpath,
)
from core.filesystem.vfs.capabilities import VfsCapabilities, VfsStat
from core.filesystem.vfs.provider import (
    PhysicalDirectoryProvider,
    VfsProvider,
    _SCHEME_TOKEN_RE,
    vfs_resolve_posix_read_str,
    vfs_try_resolve_unmasked_host_path,
)
from core.foundation.errors import ErrorCode, YscbError
from core.foundation.primitives import (
    HostPath,
    ModuleId,
    SemanticUri,
    is_valid_relative_segment,
    require_pure_bool,
    require_pure_str,
    require_typed_tuple,
    safe_realpath,
)

_CORE_PROVIDER_MODULE: Final[ModuleId] = ModuleId("core")

_CAPS_RO_TRACKED: Final[VfsCapabilities] = (
    VfsCapabilities.READABLE
    | VfsCapabilities.PERSISTENT
    | VfsCapabilities.GIT_TRACKED
    | VfsCapabilities.ENUMERABLE
    | VfsCapabilities.PHYSICAL_PATH
)
_CAPS_RO_UNTRACKED: Final[VfsCapabilities] = (
    VfsCapabilities.READABLE
    | VfsCapabilities.PERSISTENT
    | VfsCapabilities.ENUMERABLE
    | VfsCapabilities.PHYSICAL_PATH
)
_CAPS_RW_TRACKED: Final[VfsCapabilities] = (
    VfsCapabilities.READABLE
    | VfsCapabilities.WRITABLE
    | VfsCapabilities.PERSISTENT
    | VfsCapabilities.GIT_TRACKED
    | VfsCapabilities.ENUMERABLE
    | VfsCapabilities.PHYSICAL_PATH
)
_CAPS_RW_LOCAL_PERSIST: Final[VfsCapabilities] = (
    VfsCapabilities.READABLE
    | VfsCapabilities.WRITABLE
    | VfsCapabilities.PERSISTENT
    | VfsCapabilities.ENUMERABLE
    | VfsCapabilities.PHYSICAL_PATH
)
_CAPS_RW_EPHEMERAL: Final[VfsCapabilities] = (
    VfsCapabilities.READABLE
    | VfsCapabilities.WRITABLE
    | VfsCapabilities.ENUMERABLE
    | VfsCapabilities.PHYSICAL_PATH
)


def _validate_mount_scheme_str(scheme: str, *, label: str = "scheme") -> str:
    """scheme 與 label -> 驗非空純 str 與點分正則 -> scheme，非法拋錯。"""
    require_pure_str(scheme, label, non_empty=True)
    if _SCHEME_TOKEN_RE.fullmatch(scheme) is None:
        raise ValueError(f"Invalid VFS {label}: {scheme!r}")
    return scheme


def _format_undefined_remediation(rule: Optional[MountRule], scheme: str) -> str:
    """選填 MountRule 與 scheme -> 依模組與 config_binding 組裝 CLI 指引 -> str。"""
    if rule is not None and rule.provider_module is not None and rule.config_binding is not None:
        mod_str = rule.provider_module.value
        key_str = rule.config_binding
        prefix = f"{mod_str}."
        if key_str.startswith(prefix) and len(key_str) > len(prefix):
            key_str = key_str[len(prefix) :]
        example_val = "./" if scheme == "project" else "<path>"
        return f"Configure '{scheme}://' via: yscb config set {mod_str} {key_str} {example_val}"
    if scheme == "project":
        return "Configure 'project://' via: yscb config set core project_root ./"
    return f"Configure a valid target_path or target_uri for scheme '{scheme}://'."


def _resolve_standard_subdir(yscb_root: HostPath, subdir: str) -> HostPath:
    """yscb_root 與 subdir -> resolve_contained_subpath 驗包含與無連結(含I/O) -> HostPath，SECURITY_GATED 轉 ACCESS_DENIED。"""
    try:
        return resolve_contained_subpath(yscb_root, subdir)
    except YscbError as exc:
        if exc.detail.code == ErrorCode.SECURITY_GATED:
            raise YscbError(ErrorCode.ACCESS_DENIED, exc.detail.message, remediation=exc.detail.remediation) from exc
        raise


@dataclass(frozen=True, slots=True)
class MountRule:
    """協定掛載宣告值物件; Post-init: 雙目標互斥且 @/ 已綁定 provider_module。"""

    scheme: str
    target_path: Optional[HostPath] = None
    target_uri: Optional[SemanticUri] = None
    capabilities: VfsCapabilities = VfsCapabilities.READABLE | VfsCapabilities.ENUMERABLE
    provider_module: Optional[ModuleId] = None
    config_binding: Optional[str] = None
    description: str = ""

    def __post_init__(self) -> None:
        """欄位 -> 驗 scheme、雙目標互斥與純型別，並綁定 @/ 佔位符 -> 違規拋錯。"""
        _validate_mount_scheme_str(self.scheme, label="MountRule.scheme")
        if self.target_path is not None and not isinstance(self.target_path, HostPath):
            raise ValueError(f"MountRule.target_path must be HostPath or None, got {self.target_path!r}")
        if self.target_uri is not None and not isinstance(self.target_uri, SemanticUri):
            raise ValueError(f"MountRule.target_uri must be SemanticUri or None, got {self.target_uri!r}")
        if self.target_path is not None and self.target_uri is not None:
            raise ValueError(f"MountRule '{self.scheme}' cannot declare both target_path and target_uri.")
        if not isinstance(self.capabilities, VfsCapabilities):
            raise ValueError(f"MountRule.capabilities must be VfsCapabilities, got {self.capabilities!r}")
        if self.provider_module is not None and not isinstance(self.provider_module, ModuleId):
            raise ValueError(f"MountRule.provider_module must be ModuleId or None, got {self.provider_module!r}")
        if self.config_binding is not None:
            require_pure_str(self.config_binding, "MountRule.config_binding", non_empty=True)
        require_pure_str(self.description, "MountRule.description")
        # Why: 建構期綁定 @/ 佔位符，杜絕執行期殘留未解析模組。
        if self.target_uri is not None and self.target_uri.uses_module_placeholder:
            if self.provider_module is None:
                raise ValueError(
                    f"MountRule '{self.scheme}' target_uri '{self.target_uri}' uses '@/' without provider_module."
                )
            object.__setattr__(self, "target_uri", self.target_uri.bind_module(self.provider_module))


@dataclass(frozen=True, slots=True)
class MountHealthEntry:
    """協定健康診斷值物件; Post-init: scheme 合法且 healthy/detail 為純 bool/str。"""

    scheme: str
    healthy: bool
    detail: str

    def __post_init__(self) -> None:
        """三欄位 -> 驗 scheme 正則、純 bool 與純 str -> 違規拋錯。"""
        _validate_mount_scheme_str(self.scheme, label="MountHealthEntry.scheme")
        require_pure_bool(self.healthy, "MountHealthEntry.healthy")
        require_pure_str(self.detail, "MountHealthEntry.detail")


def build_standard_mount_rules(
    host_dir: HostPath,
    yscb_root: HostPath,
    *,
    project_root: Optional[HostPath] = None,
    extra_rules: Sequence[MountRule] = (),
) -> tuple[MountRule, ...]:
    """host_dir/yscb_root/project_root/extra_rules -> 拒連結根(含I/O)、建 14 組標準規則並驗無重名 -> 元組，連結拋 ACCESS_DENIED。"""
    if not isinstance(host_dir, HostPath):
        raise ValueError(f"build_standard_mount_rules requires HostPath host_dir, got {host_dir!r}")
    if not isinstance(yscb_root, HostPath):
        raise ValueError(f"build_standard_mount_rules requires HostPath yscb_root, got {yscb_root!r}")
    if project_root is not None and not isinstance(project_root, HostPath):
        raise ValueError(f"build_standard_mount_rules project_root must be HostPath or None, got {project_root!r}")
    if is_symlink_or_reparse(str(host_dir)) or has_symlink_raw_path(str(host_dir)):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing symlink or reparse host_dir: {host_dir}")
    if is_symlink_or_reparse(str(yscb_root)) or has_symlink_raw_path(str(yscb_root)):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing symlink or reparse yscb_root: {yscb_root}")
    if project_root is not None and (
        is_symlink_or_reparse(str(project_root)) or has_symlink_raw_path(str(project_root))
    ):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing symlink or reparse project_root: {project_root}")
    validated_extras = require_typed_tuple(extra_rules, MountRule, "extra_rules")
    standard: tuple[MountRule, ...] = (
        MountRule(
            scheme="yscb",
            target_path=yscb_root,
            capabilities=_CAPS_RO_TRACKED,
            provider_module=_CORE_PROVIDER_MODULE,
            description="YSCB workspace root directory.",
        ),
        MountRule(
            scheme="yscb.host",
            target_path=host_dir,
            capabilities=_CAPS_RO_TRACKED,
            provider_module=_CORE_PROVIDER_MODULE,
            description="Host repository directory containing the workspace.",
        ),
        MountRule(
            scheme="project",
            target_path=project_root,
            capabilities=_CAPS_RW_TRACKED,
            provider_module=_CORE_PROVIDER_MODULE,
            config_binding="project_root",
            description="Configured user project root directory.",
        ),
        MountRule(
            scheme="module",
            target_path=_resolve_standard_subdir(yscb_root, ".modules"),
            capabilities=_CAPS_RO_UNTRACKED,
            provider_module=_CORE_PROVIDER_MODULE,
            description="Installed module artifacts directory.",
        ),
        MountRule(
            scheme="module.source",
            target_path=_resolve_standard_subdir(yscb_root, "source"),
            capabilities=_CAPS_RW_TRACKED,
            provider_module=_CORE_PROVIDER_MODULE,
            description="Module source workspaces directory.",
        ),
        MountRule(
            scheme="module.build",
            target_path=_resolve_standard_subdir(yscb_root, ".build"),
            capabilities=_CAPS_RW_EPHEMERAL,
            provider_module=_CORE_PROVIDER_MODULE,
            description="Ephemeral module build staging directory.",
        ),
        MountRule(
            scheme="module.mirror",
            target_path=_resolve_standard_subdir(yscb_root, ".mirror"),
            capabilities=_CAPS_RO_UNTRACKED,
            provider_module=_CORE_PROVIDER_MODULE,
            description="Local package mirror directory.",
        ),
        MountRule(
            scheme="config",
            target_path=_resolve_standard_subdir(yscb_root, "config"),
            capabilities=_CAPS_RW_TRACKED,
            provider_module=_CORE_PROVIDER_MODULE,
            description="Git-tracked shared workspace configuration directory.",
        ),
        MountRule(
            scheme="config.local",
            target_path=_resolve_standard_subdir(yscb_root, "config.local"),
            capabilities=_CAPS_RW_LOCAL_PERSIST,
            provider_module=_CORE_PROVIDER_MODULE,
            description="Untracked machine-local configuration overrides directory.",
        ),
        MountRule(
            scheme="cache",
            target_path=_resolve_standard_subdir(yscb_root, ".cache"),
            capabilities=_CAPS_RW_EPHEMERAL,
            provider_module=_CORE_PROVIDER_MODULE,
            description="Disposable runtime and module cache directory.",
        ),
        MountRule(
            scheme="storage",
            target_path=_resolve_standard_subdir(yscb_root, "storage"),
            capabilities=_CAPS_RW_TRACKED,
            provider_module=_CORE_PROVIDER_MODULE,
            description="Git-tracked persistent module data directory.",
        ),
        MountRule(
            scheme="storage.local",
            target_path=_resolve_standard_subdir(yscb_root, "storage.local"),
            capabilities=_CAPS_RW_LOCAL_PERSIST,
            provider_module=_CORE_PROVIDER_MODULE,
            description="Untracked persistent local module database and blob directory.",
        ),
        MountRule(
            scheme="snapshot",
            target_path=_resolve_standard_subdir(yscb_root, ".snapshots"),
            capabilities=_CAPS_RO_UNTRACKED,
            provider_module=_CORE_PROVIDER_MODULE,
            description="Workspace deployment snapshots directory.",
        ),
        MountRule(
            scheme="yscb.venv",
            target_path=_resolve_standard_subdir(yscb_root, ".venv"),
            capabilities=_CAPS_RO_UNTRACKED,
            provider_module=_CORE_PROVIDER_MODULE,
            description="Managed virtual environments root directory.",
        ),
    )
    seen_schemes = {rule.scheme for rule in standard}
    for extra in validated_extras:
        if extra.scheme in seen_schemes:
            raise ValueError(f"Duplicate or reserved standard MountRule scheme in extra_rules: {extra.scheme!r}")
        seen_schemes.add(extra.scheme)
    return (*standard, *validated_extras)


class _VfsUndefinedProvider:
    """對應 !undefined 規則之佔位 VfsProvider; 所有操作恆拋附修復指引之 URI_UNDEFINED。"""

    def __init__(self, scheme: str, base_capabilities: VfsCapabilities, description: str, remediation: str) -> None:
        """scheme/能力/描述/remediation -> 存唯讀屬性 -> 無回傳。"""
        self._scheme = scheme
        self._base_capabilities = base_capabilities
        self._description = description
        self._remediation = remediation

    @property
    def scheme(self) -> str:
        """屬性 -> 協定名 -> 純 str。"""
        return self._scheme

    @property
    def base_capabilities(self) -> VfsCapabilities:
        """屬性 -> 基礎 VfsCapabilities -> 不拋錯。"""
        return self._base_capabilities

    @property
    def description(self) -> str:
        """屬性 -> 描述 -> 純 str。"""
        return self._description

    def _raise_undefined(self, uri: SemanticUri) -> NoReturn:
        """SemanticUri -> 組裝 remediation 錯誤 -> 恆拋 URI_UNDEFINED。"""
        raise YscbError(
            ErrorCode.URI_UNDEFINED,
            f"Semantic URI scheme '{self._scheme}://' is undefined while accessing '{uri}'.",
            remediation=self._remediation,
        )

    def get_capabilities(self, uri: SemanticUri) -> VfsCapabilities:
        """URI -> 委派 _raise_undefined -> 拋 URI_UNDEFINED。"""
        self._raise_undefined(uri)

    def exists(self, uri: SemanticUri) -> bool:
        """URI -> 委派 _raise_undefined -> 拋 URI_UNDEFINED。"""
        self._raise_undefined(uri)

    def stat(self, uri: SemanticUri) -> VfsStat:
        """URI -> 委派 _raise_undefined -> 拋 URI_UNDEFINED。"""
        self._raise_undefined(uri)

    def read_bytes(self, uri: SemanticUri) -> bytes:
        """URI -> 委派 _raise_undefined -> 拋 URI_UNDEFINED。"""
        self._raise_undefined(uri)

    def open_read(self, uri: SemanticUri) -> BinaryIO:
        """URI -> 委派 _raise_undefined -> 拋 URI_UNDEFINED。"""
        self._raise_undefined(uri)

    def write_bytes_atomic(
        self,
        uri: SemanticUri,
        data: bytes,
        *,
        before_replace: Optional[BeforeReplaceHook] = None,
    ) -> None:
        """URI/data/hook -> 委派 _raise_undefined -> 拋 URI_UNDEFINED。"""
        _ = (data, before_replace)
        self._raise_undefined(uri)

    def write_stream_atomic(
        self,
        uri: SemanticUri,
        chunks: Iterable[bytes],
        *,
        before_replace: Optional[BeforeReplaceHook] = None,
    ) -> int:
        """URI/chunks/hook -> 委派 _raise_undefined -> 拋 URI_UNDEFINED。"""
        _ = (chunks, before_replace)
        self._raise_undefined(uri)

    def delete(self, uri: SemanticUri, *, recursive: bool = False) -> bool:
        """URI/recursive -> 委派 _raise_undefined -> 拋 URI_UNDEFINED。"""
        _ = recursive
        self._raise_undefined(uri)

    def move(self, src: SemanticUri, dst: SemanticUri) -> None:
        """src/dst -> 以 src 委派 _raise_undefined -> 拋 URI_UNDEFINED。"""
        _ = dst
        self._raise_undefined(src)

    def mkdir(self, uri: SemanticUri, *, parents: bool = True) -> None:
        """URI/parents -> 委派 _raise_undefined -> 拋 URI_UNDEFINED。"""
        _ = parents
        self._raise_undefined(uri)

    def iter_entries(self, uri: SemanticUri, *, recursive: bool = False) -> Iterator[SemanticUri]:
        """URI/recursive -> 委派 _raise_undefined -> 拋 URI_UNDEFINED。"""
        _ = recursive
        self._raise_undefined(uri)

    def try_get_physical_path(self, uri: SemanticUri) -> Optional[HostPath]:
        """URI -> 委派 _raise_undefined -> 拋 URI_UNDEFINED。"""
        self._raise_undefined(uri)


class _VfsSubpathAliasProvider:
    """映射別名至終端子路徑之委派 VfsProvider; Post-init 以 _effective_capabilities 收緊權限。"""

    def __init__(
        self,
        scheme: str,
        target_provider: VfsProvider,
        prefix_uri: SemanticUri,
        effective_capabilities: VfsCapabilities,
        description: str,
    ) -> None:
        """scheme/target_provider/prefix_uri/caps/desc -> 綁定不可變欄位 -> 無回傳。"""
        self._scheme = scheme
        self._target_provider = target_provider
        self._prefix_uri = prefix_uri
        self._effective_capabilities = effective_capabilities
        self._description = description

    @property
    def scheme(self) -> str:
        """屬性 -> 別名協定名 -> 純 str。"""
        return self._scheme

    @property
    def base_capabilities(self) -> VfsCapabilities:
        """屬性 -> 收緊後 VfsCapabilities -> 不拋錯。"""
        return self._effective_capabilities

    @property
    def description(self) -> str:
        """屬性 -> 描述 -> 純 str。"""
        return self._description

    def _map_uri(self, uri: SemanticUri, *, allow_root: bool) -> SemanticUri:
        """URI 與 allow_root -> 驗型別、scheme、無 @/ 與非空根後接 _prefix_uri -> 終端 URI，違規拋錯/ACCESS_DENIED。"""
        if not isinstance(uri, SemanticUri):
            raise ValueError(f"Expected SemanticUri, got {uri!r}")
        if uri.scheme != self._scheme:
            raise ValueError(f"URI scheme mismatch: expected '{self._scheme}://', got '{uri}'")
        if uri.uses_module_placeholder:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Unbound module placeholder '@/' in URI: {uri}")
        if not uri.rel_path:
            if not allow_root:
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Operation requires a non-root file path for '{uri}'.")
            return self._prefix_uri
        return self._prefix_uri.join(uri.rel_path)

    def _unmap_entry(self, target_entry: SemanticUri) -> Optional[SemanticUri]:
        """終端 URI -> 剝離 _prefix_uri 前綴並濾除空路徑與 @ 區段 -> 別名 URI 或 None。"""
        if target_entry.scheme != self._prefix_uri.scheme:
            return None
        base_rel = self._prefix_uri.rel_path
        if not base_rel:
            if not target_entry.rel_path or "@" in target_entry.rel_path.split("/"):
                return None
            return SemanticUri(self._scheme, target_entry.rel_path)
        prefix = f"{base_rel}/"
        if not target_entry.rel_path.startswith(prefix):
            return None
        sub_rel = target_entry.rel_path[len(prefix) :]
        if not sub_rel or "@" in sub_rel.split("/"):
            return None
        return SemanticUri(self._scheme, sub_rel)

    def get_capabilities(self, uri: SemanticUri) -> VfsCapabilities:
        """URI -> 映射查底層能力並與 _effective_capabilities 取交集 -> VfsCapabilities。"""
        mapped = self._map_uri(uri, allow_root=True)
        return self._target_provider.get_capabilities(mapped) & self._effective_capabilities

    def exists(self, uri: SemanticUri) -> bool:
        """URI -> 映射終端子路徑委派 exists -> bool。"""
        return self._target_provider.exists(self._map_uri(uri, allow_root=True))

    def stat(self, uri: SemanticUri) -> VfsStat:
        """URI -> 委派 stat，存在且無 WRITABLE 時覆寫 is_readonly=True -> VfsStat。"""
        raw_st = self._target_provider.stat(self._map_uri(uri, allow_root=True))
        if not raw_st.exists:
            return raw_st
        is_ro = raw_st.is_readonly or (VfsCapabilities.WRITABLE not in self._effective_capabilities)
        return VfsStat(
            exists=raw_st.exists,
            is_dir=raw_st.is_dir,
            is_readonly=is_ro,
            size_bytes=raw_st.size_bytes,
            mtime_ns=raw_st.mtime_ns,
            ino=raw_st.ino,
        )

    def read_bytes(self, uri: SemanticUri) -> bytes:
        """非根 URI -> 驗 READABLE 後映射讀取 -> bytes，無權或根拋 ACCESS_DENIED。"""
        if VfsCapabilities.READABLE not in self._effective_capabilities:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Scheme '{self._scheme}://' is not readable.")
        return self._target_provider.read_bytes(self._map_uri(uri, allow_root=False))

    def open_read(self, uri: SemanticUri) -> BinaryIO:
        """非根 URI -> 驗 READABLE 後映射開串流 -> 須關閉之 BinaryIO，無權或根拋 ACCESS_DENIED。"""
        if VfsCapabilities.READABLE not in self._effective_capabilities:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Scheme '{self._scheme}://' is not readable.")
        return self._target_provider.open_read(self._map_uri(uri, allow_root=False))

    def write_bytes_atomic(
        self,
        uri: SemanticUri,
        data: bytes,
        *,
        before_replace: Optional[BeforeReplaceHook] = None,
    ) -> None:
        """非根 URI/data/hook -> 驗 WRITABLE 後映射原子寫入 -> 唯讀拋 READONLY_VIOLATION，根拋 ACCESS_DENIED。"""
        if VfsCapabilities.WRITABLE not in self._effective_capabilities:
            raise YscbError(ErrorCode.READONLY_VIOLATION, f"Alias scheme '{self._scheme}://' is read-only.")
        self._target_provider.write_bytes_atomic(
            self._map_uri(uri, allow_root=False),
            data,
            before_replace=before_replace,
        )

    def write_stream_atomic(
        self,
        uri: SemanticUri,
        chunks: Iterable[bytes],
        *,
        before_replace: Optional[BeforeReplaceHook] = None,
    ) -> int:
        """非根 URI/chunks/hook -> 驗 WRITABLE 後映射串流原子寫入 -> 回傳寫入位元組數，唯讀拋 READONLY_VIOLATION。"""
        if VfsCapabilities.WRITABLE not in self._effective_capabilities:
            raise YscbError(ErrorCode.READONLY_VIOLATION, f"Alias scheme '{self._scheme}://' is read-only.")
        return self._target_provider.write_stream_atomic(
            self._map_uri(uri, allow_root=False),
            chunks,
            before_replace=before_replace,
        )

    def delete(self, uri: SemanticUri, *, recursive: bool = False) -> bool:
        """非根 URI/recursive -> 驗 WRITABLE 後映射刪除 -> bool，唯讀拋 READONLY_VIOLATION，根拋 ACCESS_DENIED。"""
        if VfsCapabilities.WRITABLE not in self._effective_capabilities:
            raise YscbError(ErrorCode.READONLY_VIOLATION, f"Alias scheme '{self._scheme}://' is read-only.")
        return self._target_provider.delete(self._map_uri(uri, allow_root=False), recursive=recursive)

    def move(self, src: SemanticUri, dst: SemanticUri) -> None:
        """非根 src/dst -> 驗 WRITABLE 後雙端映射搬移 -> 唯讀拋 READONLY_VIOLATION，根或異協定拋錯。"""
        if VfsCapabilities.WRITABLE not in self._effective_capabilities:
            raise YscbError(ErrorCode.READONLY_VIOLATION, f"Alias scheme '{self._scheme}://' is read-only.")
        self._target_provider.move(
            self._map_uri(src, allow_root=False),
            self._map_uri(dst, allow_root=False),
        )

    def mkdir(self, uri: SemanticUri, *, parents: bool = True) -> None:
        """URI/parents -> 驗 WRITABLE 後映射，parents=False 時先具現化前綴根再建目錄 -> 唯讀拋 READONLY_VIOLATION。"""
        if VfsCapabilities.WRITABLE not in self._effective_capabilities:
            raise YscbError(ErrorCode.READONLY_VIOLATION, f"Alias scheme '{self._scheme}://' is read-only.")
        mapped = self._map_uri(uri, allow_root=True)
        # Why: 別名根對應未建子目錄時，自動補齊前綴維持虛擬根語意。
        if not parents and not uri.rel_path and self._prefix_uri.rel_path:
            self._target_provider.mkdir(mapped, parents=True)
            return
        if not parents and uri.rel_path and "/" not in uri.rel_path and self._prefix_uri.rel_path:
            self._target_provider.mkdir(self._prefix_uri, parents=True)
        self._target_provider.mkdir(mapped, parents=parents)

    def iter_entries(self, uri: SemanticUri, *, recursive: bool = False) -> Iterator[SemanticUri]:
        """URI/recursive -> 驗 ENUMERABLE 後列舉並以 _unmap_entry 重映射 -> 迭代器，無權拋 ACCESS_DENIED。"""
        if VfsCapabilities.ENUMERABLE not in self._effective_capabilities:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Scheme '{self._scheme}://' is not enumerable.")
        mapped = self._map_uri(uri, allow_root=True)
        remapped: list[SemanticUri] = []
        for entry in self._target_provider.iter_entries(mapped, recursive=recursive):
            unmapped = self._unmap_entry(entry)
            if unmapped is not None:
                remapped.append(unmapped)
        return iter(remapped)

    def try_get_physical_path(self, uri: SemanticUri) -> Optional[HostPath]:
        """URI -> 無 PHYSICAL_PATH 仍跑未遮罩解析觸發安全檢查再回 None，否則委派 -> Optional[HostPath]。"""
        mapped = self._map_uri(uri, allow_root=True)
        # Why: 遮蔽 PHYSICAL_PATH 仍跑底層解析，確保連結逃逸照常拋錯。
        if VfsCapabilities.PHYSICAL_PATH not in self._effective_capabilities:
            _ = vfs_try_resolve_unmasked_host_path(self._target_provider, mapped)
            return None
        return self._target_provider.try_get_physical_path(mapped)


@dataclass(frozen=True, slots=True)
class _VfsResolvedAliasTarget:
    """別名鏈展開後之終端 scheme、相對前綴與收緊能力紀錄。"""
    terminal_scheme: str
    prefix_rel: str
    tightened_caps: VfsCapabilities


# Why: 固定「基底>最長根>可寫>宣告序」四鍵，確保反向轉 URI 唯一決定性。
@dataclass(order=True, frozen=True, slots=True)
class _VfsPhysicalReverseEntry:
    """依(基底、最長根、可寫、宣告序)四鍵排序之實體根反向路由項目。"""
    alias_rank: int
    neg_root_len: int
    ro_rank: int
    order_index: int
    scheme: str
    root_path: HostPath
    root_cmp_trimmed: str
    root_cmp_prefix: str


def _make_reverse_entry(
    scheme: str,
    root_path: HostPath,
    *,
    is_alias: bool,
    is_writable: bool,
    order_index: int,
) -> _VfsPhysicalReverseEntry:
    """scheme/root_path/旗標/序號 -> 算比較鍵前綴與排序權重 -> _VfsPhysicalReverseEntry。"""
    trimmed = root_path.comparison_key.rstrip("/\\")
    prefix = f"{trimmed}{os.sep}" if trimmed else os.sep
    return _VfsPhysicalReverseEntry(
        alias_rank=1 if is_alias else 0,
        neg_root_len=-len(trimmed),
        ro_rank=0 if is_writable else 1,
        order_index=order_index,
        scheme=scheme,
        root_path=root_path,
        root_cmp_trimmed=trimmed,
        root_cmp_prefix=prefix,
    )


def _match_reverse_entry_rel_fast(
    entry: _VfsPhysicalReverseEntry,
    abs_path: HostPath,
    cand_trimmed: str,
    *,
    caller_verified_no_symlink: bool = False,
) -> Optional[str]:
    """反向項/abs_path/比較鍵 -> 比對前綴並排除連結根與 realpath 偏差，回傳正規化相對路徑字串或 None。"""
    if cand_trimmed != entry.root_cmp_trimmed and not cand_trimmed.startswith(entry.root_cmp_prefix):
        return None
    if os.name != "nt" and caller_verified_no_symlink:
        if cand_trimmed == entry.root_cmp_trimmed:
            return ""
        rel_tail = cand_trimmed[len(entry.root_cmp_prefix) :]
        if not rel_tail or ("@" in rel_tail and "@" in rel_tail.split("/")):
            return None
        return rel_tail
    raw_root = str(entry.root_path)
    if is_symlink_or_reparse(raw_root):
        return None
    if os.path.lexists(raw_root) and os.path.normcase(safe_realpath(raw_root)).rstrip("/\\") != entry.root_cmp_trimmed:
        return None
    if cand_trimmed == entry.root_cmp_trimmed:
        return ""
    raw_abs = str(abs_path)
    abs_parts = Path(raw_abs).parts
    root_parts = entry.root_path.path.parts
    if len(abs_parts) > len(root_parts) and all(
        os.path.normcase(a) == os.path.normcase(b) for a, b in zip(abs_parts[: len(root_parts)], root_parts)
    ):
        parts = tuple(p for p in abs_parts[len(root_parts) :] if p not in ("", "."))
    else:
        if not is_contained_nonsymlink_path(entry.root_path, abs_path, allow_equal=True):
            return None
        try:
            rel_os = os.path.relpath(raw_abs, raw_root)
        except ValueError:
            return None
        parts = tuple(p for p in Path(rel_os).parts if p not in ("", "."))
    if not parts or "@" in parts or any(not is_valid_relative_segment(p) for p in parts):
        return None
    return "/".join(parts)


def _match_reverse_entry_fast(
    entry: _VfsPhysicalReverseEntry,
    abs_path: HostPath,
    cand_trimmed: str,
    *,
    caller_verified_no_symlink: bool = False,
) -> Optional[SemanticUri]:
    """反向項/abs_path/比較鍵 -> 委派 _match_reverse_entry_rel_fast 切分合法區段並包裝 -> SemanticUri 或 None。"""
    rel_path = _match_reverse_entry_rel_fast(
        entry,
        abs_path,
        cand_trimmed,
        caller_verified_no_symlink=caller_verified_no_symlink,
    )
    if rel_path is None:
        return None
    return SemanticUri(entry.scheme, rel_path)


class UriMountTable:
    """零單例 URI 正反向掛載路由表; Post-init 完成防環展開、提供者綁定與反向排序後不可變，支援無鎖並發查詢。"""

    def __init__(
        self,
        rules: Sequence[MountRule],
        *,
        providers: Optional[Mapping[str, VfsProvider]] = None,
    ) -> None:
        """rules 與選填 providers -> 驗重名、展開別名防環、建提供者並排序反向根 -> 重名或型別拋 ValueError，成環拋 URI_CYCLE。"""
        validated_rules = require_typed_tuple(rules, MountRule, "rules")
        rules_by_scheme: dict[str, MountRule] = {}
        for rule in validated_rules:
            if rule.scheme in rules_by_scheme:
                raise ValueError(f"Duplicate MountRule scheme: {rule.scheme!r}")
            rules_by_scheme[rule.scheme] = rule

        override_providers: dict[str, VfsProvider] = {}
        if providers is not None:
            if not isinstance(providers, Mapping):
                raise ValueError("UriMountTable providers must be a Mapping[str, VfsProvider] or None.")
            for raw_k, prov in providers.items():
                clean_k = _validate_mount_scheme_str(raw_k, label="providers key")
                if prov.scheme != clean_k:
                    raise ValueError(
                        f"Provider scheme mismatch for key {clean_k!r}: provider.scheme={prov.scheme!r}"
                    )
                override_providers[clean_k] = prov

        alias_targets: dict[str, _VfsResolvedAliasTarget] = {}
        for rule in validated_rules:
            if rule.scheme in override_providers or rule.target_uri is None:
                continue
            alias_targets[rule.scheme] = _resolve_alias_chain(rule, rules_by_scheme, override_providers)

        built_providers: dict[str, VfsProvider] = dict(override_providers)
        undefined_reasons: dict[str, str] = {}
        for rule in validated_rules:
            if rule.scheme in built_providers or rule.target_uri is not None:
                continue
            if rule.target_path is not None:
                built_providers[rule.scheme] = PhysicalDirectoryProvider(
                    rule.scheme,
                    rule.target_path,
                    base_capabilities=rule.capabilities,
                    description=rule.description,
                )
            else:
                remediation = _format_undefined_remediation(rule, rule.scheme)
                undefined_reasons[rule.scheme] = remediation
                built_providers[rule.scheme] = _VfsUndefinedProvider(
                    rule.scheme,
                    rule.capabilities,
                    rule.description,
                    remediation,
                )

        for rule in validated_rules:
            if rule.scheme in built_providers:
                continue
            resolved_alias = alias_targets[rule.scheme]
            term_scheme = resolved_alias.terminal_scheme
            term_prov = built_providers.get(term_scheme)
            if term_prov is None:
                remediation = _format_undefined_remediation(rules_by_scheme.get(term_scheme), term_scheme)
                undefined_reasons[rule.scheme] = (
                    f"Target scheme '{term_scheme}://' is unregistered ({remediation})."
                )
                built_providers[rule.scheme] = _VfsUndefinedProvider(
                    rule.scheme,
                    resolved_alias.tightened_caps,
                    rule.description,
                    remediation,
                )
            elif term_scheme in undefined_reasons:
                remediation = undefined_reasons[term_scheme]
                undefined_reasons[rule.scheme] = remediation
                built_providers[rule.scheme] = _VfsUndefinedProvider(
                    rule.scheme,
                    term_prov.base_capabilities & resolved_alias.tightened_caps,
                    rule.description,
                    remediation,
                )
            else:
                eff_caps = term_prov.base_capabilities & resolved_alias.tightened_caps
                prefix_uri = SemanticUri(term_scheme, resolved_alias.prefix_rel)
                built_providers[rule.scheme] = _VfsSubpathAliasProvider(
                    rule.scheme,
                    term_prov,
                    prefix_uri,
                    eff_caps,
                    rule.description,
                )

        reverse_entries: list[_VfsPhysicalReverseEntry] = []
        for idx, rule in enumerate(validated_rules):
            if rule.scheme in undefined_reasons:
                continue
            prov = built_providers[rule.scheme]
            is_alias = rule.target_uri is not None and rule.scheme not in override_providers
            root_hp = _try_extract_root_host_path(rule.scheme, prov, alias_targets, built_providers)
            if root_hp is not None:
                reverse_entries.append(
                    _make_reverse_entry(
                        rule.scheme,
                        root_hp,
                        is_alias=is_alias,
                        is_writable=(VfsCapabilities.WRITABLE in prov.base_capabilities),
                        order_index=idx,
                    )
                )
        base_idx = len(validated_rules)
        for extra_offset, (scheme_k, prov) in enumerate(override_providers.items()):
            if scheme_k in rules_by_scheme:
                continue
            root_hp = vfs_try_resolve_unmasked_host_path(prov, SemanticUri(scheme_k, ""))
            if root_hp is not None:
                reverse_entries.append(
                    _make_reverse_entry(
                        scheme_k,
                        root_hp,
                        is_alias=False,
                        is_writable=(VfsCapabilities.WRITABLE in prov.base_capabilities),
                        order_index=base_idx + extra_offset,
                    )
                )
        reverse_entries.sort()
        phys_roots = tuple((entry.scheme, entry.root_path) for entry in reverse_entries)

        self._rules = validated_rules
        self._providers = built_providers
        self._alias_targets = alias_targets
        self._undefined_reasons = undefined_reasons
        self._reverse_entries = tuple(reverse_entries)
        self._physical_roots = phys_roots
        self._physical_root_lens = {
            m_sch: len(m_root.comparison_key.rstrip("/\\"))
            for m_sch, m_root in phys_roots
        }

    def list_rules(self) -> tuple[MountRule, ...]:
        """無參數 -> 凍結 MountRule 元組[無鎖] -> 順序一致。"""
        return self._rules

    def get_provider(self, scheme: str) -> VfsProvider:
        """scheme -> 驗語法後查不可變映射 -> VfsProvider，未註冊拋 URI_UNDEFINED，非法拋錯。"""
        clean_scheme = _validate_mount_scheme_str(scheme)
        prov = self._providers.get(clean_scheme)
        if prov is None:
            raise YscbError(
                ErrorCode.URI_UNDEFINED,
                f"Semantic URI scheme '{clean_scheme}://' is not registered in UriMountTable.",
                remediation=_format_undefined_remediation(None, clean_scheme),
            )
        return prov

    def resolve_physical(self, uri: SemanticUri) -> HostPath:
        """無 @/ 之 URI -> 委派 vfs_inspect_mount_route 取未遮罩實體路徑 -> HostPath，未定義拋 URI_UNDEFINED，非實體拋 ACCESS_DENIED。"""
        if not isinstance(uri, SemanticUri):
            raise ValueError(f"resolve_physical requires SemanticUri, got {uri!r}")
        if uri.uses_module_placeholder:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Unbound module placeholder '@/' in URI: {uri}")
        route = vfs_inspect_mount_route(self, uri)
        if route.unmasked_host_path is None:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"URI '{uri}' is backed by a non-physical provider and has no HostPath.",
            )
        return route.unmasked_host_path

    def to_uri(self, abs_path: HostPath) -> Optional[SemanticUri]:
        """HostPath -> 驗無連結後依序跑 _match_reverse_entry_fast -> 首筆 SemanticUri 或 None，型別拋錯。"""
        if not isinstance(abs_path, HostPath):
            raise ValueError(f"to_uri requires HostPath, got {abs_path!r}")
        if has_symlink_raw_path(str(abs_path)):
            return None
        cand_trimmed = abs_path.comparison_key.rstrip("/\\")
        for entry in self._reverse_entries:
            matched_uri = _match_reverse_entry_fast(
                entry,
                abs_path,
                cand_trimmed,
                caller_verified_no_symlink=True,
            )
            if matched_uri is not None:
                return matched_uri
        return None

    def iter_covering_mounts(self, host_path: HostPath) -> tuple[tuple[str, SemanticUri], ...]:
        """HostPath -> 驗無連結後收集所有涵蓋之基底與別名掛載 -> (scheme, SemanticUri) 元組，型別拋錯。"""
        if not isinstance(host_path, HostPath):
            raise ValueError(f"iter_covering_mounts requires HostPath, got {host_path!r}")
        if has_symlink_raw_path(str(host_path)):
            return ()
        cand_trimmed = host_path.comparison_key.rstrip("/\\")
        matches: list[tuple[str, SemanticUri]] = []
        for entry in self._reverse_entries:
            matched_uri = _match_reverse_entry_fast(
                entry,
                host_path,
                cand_trimmed,
                caller_verified_no_symlink=True,
            )
            if matched_uri is not None:
                matches.append((entry.scheme, matched_uri))
        return tuple(matches)

    def check_health(self) -> tuple[MountHealthEntry, ...]:
        """無參數 -> 檢查未定義原因、非實體根 stat 或實體根連結/非目錄衝突(含OS探測) -> MountHealthEntry 元組。"""
        ordered_schemes: list[str] = [rule.scheme for rule in self._rules]
        seen = set(ordered_schemes)
        for scheme_k in self._providers:
            if scheme_k not in seen:
                ordered_schemes.append(scheme_k)
                seen.add(scheme_k)
        results: list[MountHealthEntry] = []
        for scheme_k in ordered_schemes:
            undef_msg = self._undefined_reasons.get(scheme_k)
            if undef_msg is not None:
                results.append(MountHealthEntry(scheme=scheme_k, healthy=False, detail=undef_msg))
                continue
            prov = self._providers[scheme_k]
            try:
                root_hp = self.resolve_physical(SemanticUri(scheme_k, ""))
            except YscbError as exc:
                if VfsCapabilities.PHYSICAL_PATH not in prov.base_capabilities:
                    try:
                        root_st = prov.stat(SemanticUri(scheme_k, ""))
                    except YscbError as stat_exc:
                        results.append(MountHealthEntry(scheme=scheme_k, healthy=False, detail=stat_exc.detail.message))
                        continue
                    if root_st.exists and not root_st.is_dir:
                        results.append(
                            MountHealthEntry(
                                scheme=scheme_k,
                                healthy=False,
                                detail=f"Mount root exists as non-directory for '{scheme_k}://'",
                            )
                        )
                    else:
                        alias_info = self._alias_targets.get(scheme_k)
                        term_prov = self._providers[alias_info.terminal_scheme] if alias_info is not None else prov
                        detail_label = (
                            "in-memory provider"
                            if VfsCapabilities.PERSISTENT not in term_prov.base_capabilities
                            else "non-physical capability mount"
                        )
                        results.append(MountHealthEntry(scheme=scheme_k, healthy=True, detail=detail_label))
                else:
                    results.append(MountHealthEntry(scheme=scheme_k, healthy=False, detail=exc.detail.message))
                continue
            raw_r = str(root_hp)
            if is_symlink_or_reparse(raw_r) or has_symlink_raw_path(raw_r):
                results.append(
                    MountHealthEntry(
                        scheme=scheme_k,
                        healthy=False,
                        detail=f"Mount root traverses symlink or reparse point: {raw_r}",
                    )
                )
            elif os.path.lexists(raw_r) and not os.path.isdir(raw_r):
                results.append(
                    MountHealthEntry(
                        scheme=scheme_k,
                        healthy=False,
                        detail=f"Mount root exists as non-directory: {raw_r}",
                    )
                )
            else:
                results.append(MountHealthEntry(scheme=scheme_k, healthy=True, detail=raw_r))
        return tuple(results)


def _resolve_alias_chain(
    start_rule: MountRule,
    rules_by_scheme: Mapping[str, MountRule],
    override_providers: Mapping[str, VfsProvider],
) -> _VfsResolvedAliasTarget:
    """起始規則/規則表/覆寫表 -> 沿 target_uri 展開並以 & 收緊能力 -> _VfsResolvedAliasTarget，成環拋 URI_CYCLE。"""
    visited_order: list[str] = [start_rule.scheme]
    visited_set: set[str] = {start_rule.scheme}
    cur_target = start_rule.target_uri
    if cur_target is None:
        raise ValueError(f"Expected target_uri on alias MountRule '{start_rule.scheme}'.")
    accum_caps = start_rule.capabilities
    cur_scheme = cur_target.scheme
    cur_rel = cur_target.rel_path

    while True:
        # Why: 建構期展開別名鏈並以 visited_set 擋環路，防無限遞迴。
        if cur_scheme in visited_set:
            cycle_chain = " -> ".join([*visited_order, cur_scheme])
            raise YscbError(
                ErrorCode.URI_CYCLE,
                f"Cyclic MountRule target_uri reference detected: {cycle_chain}",
                remediation="Remove cyclic target_uri references between MountRule declarations.",
            )
        if cur_scheme in override_providers:
            return _VfsResolvedAliasTarget(
                terminal_scheme=cur_scheme,
                prefix_rel=cur_rel,
                tightened_caps=accum_caps,
            )
        next_rule = rules_by_scheme.get(cur_scheme)
        if next_rule is None or next_rule.target_uri is None:
            if next_rule is not None:
                accum_caps = accum_caps & next_rule.capabilities
            return _VfsResolvedAliasTarget(
                terminal_scheme=cur_scheme,
                prefix_rel=cur_rel,
                tightened_caps=accum_caps,
            )
        visited_order.append(cur_scheme)
        visited_set.add(cur_scheme)
        accum_caps = accum_caps & next_rule.capabilities
        parent_uri = next_rule.target_uri
        combined = parent_uri.join(cur_rel) if cur_rel else parent_uri
        cur_scheme = combined.scheme
        cur_rel = combined.rel_path


@dataclass(frozen=True, slots=True)
class VfsMountRouteInfo:
    """封裝活躍提供者、終端 URI/提供者與未遮罩 HostPath 之內部路由值物件。"""

    provider: VfsProvider
    terminal_uri: SemanticUri
    terminal_provider: VfsProvider
    unmasked_host_path: Optional[HostPath]


def _vfs_inspect_mount_route_core(
    table: UriMountTable,
    uri: SemanticUri,
    *,
    verified_hp: Optional[HostPath] = None,
) -> VfsMountRouteInfo:
    """table 與 URI -> 解析頂層與終端提供者並取未遮罩 HostPath（有 verified_hp 時免重複解算實體路徑）-> VfsMountRouteInfo。"""
    prov = table._providers.get(uri.scheme)
    if prov is None:
        prov = table.get_provider(uri.scheme)
    if uri.scheme in table._undefined_reasons:
        _ = prov.try_get_physical_path(uri)
        return VfsMountRouteInfo(provider=prov, terminal_uri=uri, terminal_provider=prov, unmasked_host_path=None)
    alias_info = table._alias_targets.get(uri.scheme)
    if alias_info is not None:
        term_prov = table._providers.get(alias_info.terminal_scheme)
        if term_prov is None:
            term_prov = table.get_provider(alias_info.terminal_scheme)
        if alias_info.prefix_rel and uri.rel_path:
            combined_rel = f"{alias_info.prefix_rel}/{uri.rel_path}"
        else:
            combined_rel = uri.rel_path or alias_info.prefix_rel
        term_uri = SemanticUri(alias_info.terminal_scheme, combined_rel)
        hp: Optional[HostPath] = (
            verified_hp
            if (verified_hp is not None and isinstance(term_prov, PhysicalDirectoryProvider))
            else vfs_try_resolve_unmasked_host_path(term_prov, term_uri)
        )
        return VfsMountRouteInfo(
            provider=prov,
            terminal_uri=term_uri,
            terminal_provider=term_prov,
            unmasked_host_path=hp,
        )
    hp_direct: Optional[HostPath] = (
        verified_hp
        if (verified_hp is not None and isinstance(prov, PhysicalDirectoryProvider))
        else vfs_try_resolve_unmasked_host_path(prov, uri)
    )
    return VfsMountRouteInfo(provider=prov, terminal_uri=uri, terminal_provider=prov, unmasked_host_path=hp_direct)


@dataclass(frozen=True, slots=True)
class VfsPosixFastReadRoute:
    """封裝 POSIX 唯讀快路徑之頂層/終端提供者與已驗中繼無連結之實體路徑字串。"""

    provider: VfsProvider
    terminal_uri: SemanticUri
    terminal_provider: VfsProvider
    raw_path: str


def vfs_inspect_posix_fast_read_route(
    table: UriMountTable,
    uri: SemanticUri,
) -> Optional[VfsPosixFastReadRoute]:
    """table 與 URI（POSIX 專用）-> 非根實體提供者免建 HostPath 與免葉檔 lstat -> VfsPosixFastReadRoute 或 None。"""
    if os.name == "nt" or not uri.rel_path or uri.scheme in table._undefined_reasons:
        return None
    prov = table._providers.get(uri.scheme)
    if prov is None:
        prov = table.get_provider(uri.scheme)
    alias_info = table._alias_targets.get(uri.scheme)
    if alias_info is not None:
        term_prov = table._providers.get(alias_info.terminal_scheme)
        if term_prov is None:
            term_prov = table.get_provider(alias_info.terminal_scheme)
        combined_rel = f"{alias_info.prefix_rel}/{uri.rel_path}" if alias_info.prefix_rel else uri.rel_path
        term_uri = SemanticUri(alias_info.terminal_scheme, combined_rel)
    else:
        term_prov = prov
        term_uri = uri
    raw_path = vfs_resolve_posix_read_str(term_prov, term_uri)
    if raw_path is None:
        return None
    return VfsPosixFastReadRoute(
        provider=prov,
        terminal_uri=term_uri,
        terminal_provider=term_prov,
        raw_path=raw_path,
    )


def vfs_iter_covering_mount_pairs_verified_str(
    table: UriMountTable,
    cand_trimmed: str,
) -> tuple[tuple[str, str], ...]:
    """table 與已正規化無連結之 POSIX 路徑字串 -> 零 HostPath/SemanticUri 配置收集覆蓋掛載 `(scheme, rel_path)` 元組。"""
    matches: list[tuple[str, str]] = []
    for entry in table._reverse_entries:
        if cand_trimmed == entry.root_cmp_trimmed:
            matches.append((entry.scheme, ""))
        elif cand_trimmed.startswith(entry.root_cmp_prefix):
            rel_tail = cand_trimmed[len(entry.root_cmp_prefix) :]
            if rel_tail and ("@" not in rel_tail or "@" not in rel_tail.split("/")):
                matches.append((entry.scheme, rel_tail))
    return tuple(matches)


def vfs_inspect_mount_route(table: UriMountTable, uri: SemanticUri) -> VfsMountRouteInfo:
    """table 與 URI -> 解析頂層與終端提供者並取未遮罩 HostPath -> VfsMountRouteInfo，違規拋 YscbError。"""
    return _vfs_inspect_mount_route_core(table, uri)


def vfs_inspect_mount_route_verified(
    table: UriMountTable,
    uri: SemanticUri,
    verified_hp: HostPath,
) -> VfsMountRouteInfo:
    """table、URI 與已核驗無連結之 HostPath -> 實體提供者免重複 resolve_contained_subpath -> VfsMountRouteInfo。"""
    return _vfs_inspect_mount_route_core(table, uri, verified_hp=verified_hp)


def vfs_list_physical_mount_roots(table: UriMountTable) -> tuple[tuple[str, HostPath], ...]:
    """table -> 讀預排序實體根清單 -> (scheme, HostPath) 元組。"""
    return table._physical_roots


def vfs_physical_mount_root_lens(table: UriMountTable) -> Mapping[str, int]:
    """table -> 讀預計算各實體掛載根長度表 -> 唯讀映射。"""
    return table._physical_root_lens


def vfs_iter_covering_mounts_verified(
    table: UriMountTable,
    host_path: HostPath,
) -> tuple[tuple[str, SemanticUri], ...]:
    """table 與已核驗無連結之 HostPath -> 免重複全鏈 has_symlink_raw_path 收集所有涵蓋掛載 -> (scheme, SemanticUri) 元組。"""
    cand_trimmed = host_path.comparison_key.rstrip("/\\")
    matches: list[tuple[str, SemanticUri]] = []
    for entry in table._reverse_entries:
        matched_uri = _match_reverse_entry_fast(
            entry,
            host_path,
            cand_trimmed,
            caller_verified_no_symlink=True,
        )
        if matched_uri is not None:
            matches.append((entry.scheme, matched_uri))
    return tuple(matches)


def vfs_iter_covering_mount_pairs_verified(
    table: UriMountTable,
    host_path: HostPath,
) -> tuple[tuple[str, str], ...]:
    """table 與已核驗無連結之 HostPath -> 零 SemanticUri 配置收集所有涵蓋掛載之 `(scheme, rel_path)` 元組。"""
    cand_trimmed = host_path.comparison_key.rstrip("/\\")
    matches: list[tuple[str, str]] = []
    if os.name != "nt":
        for entry in table._reverse_entries:
            if cand_trimmed == entry.root_cmp_trimmed:
                matches.append((entry.scheme, ""))
            elif cand_trimmed.startswith(entry.root_cmp_prefix):
                rel_tail = cand_trimmed[len(entry.root_cmp_prefix) :]
                if rel_tail and ("@" not in rel_tail or "@" not in rel_tail.split("/")):
                    matches.append((entry.scheme, rel_tail))
        return tuple(matches)
    for entry in table._reverse_entries:
        rel_path = _match_reverse_entry_rel_fast(
            entry,
            host_path,
            cand_trimmed,
            caller_verified_no_symlink=True,
        )
        if rel_path is not None:
            matches.append((entry.scheme, rel_path))
    return tuple(matches)


def vfs_has_strict_submount_under(
    table: UriMountTable,
    host_path: HostPath,
) -> bool:
    """table 與已核驗目錄 HostPath -> 判定是否有嚴格位於其子樹內之實體掛載根（零 I/O）-> bool。"""
    dir_trimmed = host_path.comparison_key.rstrip("/\\")
    dir_prefix = f"{dir_trimmed}{os.sep}" if dir_trimmed else os.sep
    return any(entry.root_cmp_trimmed.startswith(dir_prefix) for entry in table._reverse_entries)


def _try_extract_root_host_path(
    scheme: str,
    prov: VfsProvider,
    alias_targets: Mapping[str, _VfsResolvedAliasTarget],
    built_providers: Mapping[str, VfsProvider],
) -> Optional[HostPath]:
    """scheme/prov/映射表 -> 解析基底或別名終端未遮罩根並吞除 YscbError -> HostPath 或 None。"""
    alias_info = alias_targets.get(scheme)
    try:
        if alias_info is not None:
            term_prov = built_providers.get(alias_info.terminal_scheme)
            if term_prov is None:
                return None
            return vfs_try_resolve_unmasked_host_path(
                term_prov,
                SemanticUri(alias_info.terminal_scheme, alias_info.prefix_rel),
            )
        return vfs_try_resolve_unmasked_host_path(prov, SemanticUri(scheme, ""))
    except YscbError:
        return None
