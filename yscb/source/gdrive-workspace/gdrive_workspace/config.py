"""L0 configuration dataclass and fixed operational constants for gdrive-workspace 2.0."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from core.surface.sdk import ErrorCode, YscbError

DRIVE_SCOPE: Final[str] = "https://www.googleapis.com/auth/drive"
DRIVE_API_BASE: Final[str] = "https://www.googleapis.com/drive/v3"
DRIVE_UPLOAD_BASE: Final[str] = "https://www.googleapis.com/upload/drive/v3"
DRIVE_FOLDER_MIME: Final[str] = "application/vnd.google-apps.folder"
GOOGLE_APPS_MIME_PREFIX: Final[str] = "application/vnd.google-apps."

STATE_DB_URI: Final[str] = "storage.local://@/state.db"
LOCAL_QUARANTINE_PREFIX: Final[str] = "storage.local://@/quarantine"
DEFAULT_REPO_DIR: Final[str] = "repo"
DEFAULT_BRANCH_NAME: Final[str] = "main"
REMOTE_QUARANTINE_DIR: Final[str] = ".trash"
REMOTE_STATE_FILENAME: Final[str] = ".yscb_workspace_state.json"
REMOTE_README_FILENAME: Final[str] = "README.md"
REMOTE_ROOT_MANAGED_BEGIN: Final[str] = "<!-- === YSCB GDRIVE WORKSPACE BEGIN === -->"
REMOTE_ROOT_MANAGED_END: Final[str] = "<!-- === YSCB GDRIVE WORKSPACE END === -->"
REMOTE_RESERVED_REPO_NAMES: Final[frozenset[str]] = frozenset(
    {REMOTE_QUARANTINE_DIR, REMOTE_STATE_FILENAME, REMOTE_README_FILENAME}
)
PENDING_DELETED_SENTINEL: Final[str] = "__DELETED__"
SYNC_SPACE_NAME: Final[str] = "gdws_sync"
SYNC_SPACE_ID: Final[str] = "/gdws_sync"

WATCH_INTERVAL_SEC: Final[float] = 60.0
WRITE_RATE_LIMIT_RPS: Final[float] = 2.5
MASS_PUSH_WARN_FILES: Final[int] = 500
MASS_PUSH_WARN_BYTES: Final[int] = 500 * 1024 * 1024
MAX_NULL_TOMBSTONES: Final[int] = 2000
MAX_JSON_FILE_BYTES: Final[int] = 4 * 1024 * 1024
RESUMABLE_THRESHOLD_BYTES: Final[int] = 5 * 1024 * 1024
RESUMABLE_CHUNK_BYTES: Final[int] = 4 * 1024 * 1024
STATE_WRITE_RETRY_MAX: Final[int] = 3
STATE_VERIFY_SETTLE_SEC: Final[float] = 0.15
ANCESTRY_CACHE_MAX_ENTRIES: Final[int] = 4096
UPLOAD_SESSION_EXPIRY_DAYS: Final[int] = 7

GIT_BATCH_MAX_PATHS: Final[int] = 2000
GIT_BATCH_MAX_STDIN_BYTES: Final[int] = 131072
GIT_MAX_OUTPUT_BYTES: Final[int] = 8 * 1024 * 1024
GIT_LEGACY_ARGV_MAX_CHARS: Final[int] = 4096

HARD_SECURITY_EXCLUDES: Final[tuple[str, ...]] = (
    ".git",
    ".git/**",
    ".env",
    ".env.*",
    "**/.env",
    "**/.env.*",
    "*.pem",
    "**/*.pem",
    "*.key",
    "**/*.key",
    "*.p12",
    "**/*.p12",
    "*client_secret*.json",
    "**/*client_secret*.json",
    "*credentials*.json",
    "**/*credentials*.json",
    ".DS_Store",
    "**/.DS_Store",
    "Thumbs.db",
    "**/Thumbs.db",
    ".yscb/.venv/**",
    ".yscb/.cache/**",
    ".yscb/.modules/**",
    ".yscb/.build/**",
    ".yscb/.snapshots/**",
    ".yscb/.temp/**",
    ".yscb/config.local/**",
    ".yscb/storage.local/**",
    "yscb/.venv/**",
    "yscb/.cache/**",
    "yscb/.modules/**",
    "yscb/.build/**",
    "yscb/.snapshots/**",
    "yscb/.temp/**",
    "yscb/config.local/**",
    "yscb/storage.local/**",
)

DEFAULT_BUILD_EXCLUDES: Final[tuple[str, ...]] = (
    "node_modules/**",
    "**/node_modules/**",
    ".venv/**",
    "**/.venv/**",
    "__pycache__/**",
    "**/__pycache__/**",
    "*.pyc",
    "**/*.pyc",
    "build/**",
    "dist/**",
    "target/**",
    "out/**",
    ".next/**",
    ".nuxt/**",
    "Library/**",
    "Temp/**",
    "Obj/**",
    "Logs/**",
    "Binaries/**",
    "Intermediate/**",
    "DerivedData/**",
    "*.log",
    "**/*.log",
    "*.tmp",
    "**/*.tmp",
    "*.o",
    "**/*.o",
    "*.obj",
    "**/*.obj",
    "*.pdb",
    "**/*.pdb",
    ".vs/**",
    ".idea/**",
)


@dataclass(frozen=True, slots=True)
class GdriveWorkspaceConfig:
    """Configuration contract for gdrive-workspace 2.0."""

    root_folder_id: str = ""
    repo_dir: str = DEFAULT_REPO_DIR
    default_branch: str = DEFAULT_BRANCH_NAME
    branch_mode: Literal["auto", "flat-main"] = "auto"
    exclude: tuple[str, ...] = ()
    include: tuple[str, ...] = ()
    watch_enabled: bool = False
    git_large_file_warn_mb: int = 50

    def __post_init__(self) -> None:
        clean_repo = self.repo_dir.strip() if isinstance(self.repo_dir, str) else ""
        if (
            not clean_repo
            or "/" in clean_repo
            or "\\" in clean_repo
            or clean_repo in (".", "..")
            or clean_repo in REMOTE_RESERVED_REPO_NAMES
        ):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid repo_dir: {self.repo_dir!r}")
        if clean_repo != self.repo_dir:
            object.__setattr__(self, "repo_dir", clean_repo)

        clean_branch = self.default_branch.strip() if isinstance(self.default_branch, str) else ""
        if (
            not clean_branch
            or clean_branch in (".", "..", "HEAD")
            or clean_branch in REMOTE_RESERVED_REPO_NAMES
            or "\\" in clean_branch
        ):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid default_branch: {self.default_branch!r}")
        if clean_branch != self.default_branch:
            object.__setattr__(self, "default_branch", clean_branch)

        if self.branch_mode not in ("auto", "flat-main"):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid branch_mode: {self.branch_mode!r}")
        if isinstance(self.git_large_file_warn_mb, bool) or not isinstance(self.git_large_file_warn_mb, int):
            raise YscbError(ErrorCode.CONFIG_INVALID, "git_large_file_warn_mb must be an integer.")
