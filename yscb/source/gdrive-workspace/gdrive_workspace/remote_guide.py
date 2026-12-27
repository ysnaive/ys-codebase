"""L2 remote Drive scaffold and managed root README guide for external collaborators & web AI agents."""

from __future__ import annotations

import hashlib

from core.surface.sdk import TaskContext

from .classifier import encode_base_branch_dir
from .config import (
    REMOTE_QUARANTINE_DIR,
    REMOTE_README_FILENAME,
    REMOTE_ROOT_MANAGED_BEGIN,
    REMOTE_ROOT_MANAGED_END,
    REMOTE_STATE_FILENAME,
    GdriveWorkspaceConfig,
)
from .drive_client import DriveClient


def render_root_managed_block(*, repo_dir: str, default_branch: str, base_dir_name: str) -> str:
    """Render the complete managed guide block embedded inside <root>/README.md."""
    return "\n".join(
        [
            REMOTE_ROOT_MANAGED_BEGIN,
            f"## YS-Codebase Cloud Root & `{repo_dir}/` Managed Workspace Guide (`yscb gdrive-workspace`)",
            "",
            "> **[!IMPORTANT] 自動化託管聲明（請網頁版 AI Agent / Gemini 與外部協作者必讀）**",
            f"> 本根目錄之 `{repo_dir}/` 由 `yscb gdrive-workspace 2.0` 以純雜湊三方狀態機自動雙向同步管理。",
            "",
            "### 1. 目錄結構規範",
            "",
            f"- **純雲端自由儲存區 (`<root>/*`，不含 `{repo_dir}/`、`.trash/` 與系統檔)**：不自動同步回本地，可供人類協作者或網頁版 AI Agent 自由存放參考資料、草稿與獨立產物。",
            f"- **`{repo_dir}/`（100% 純分支同步容器）**：僅存放受控分支目錄——基底主幹 `{repo_dir}/{base_dir_name}/`（對應 Git 分支 `{default_branch}`，含跨分支共用之 `.gitignore` 大檔）與按需存在之非主幹差量層 `{repo_dir}/<branch-slug>/`（Sparse Overlay，合併歸零後自動清除）。",
            f"- **`{REMOTE_QUARANTINE_DIR}/`（雲端安全回收區）**：同步覆寫敗方、遠端移除檔與同名去重複本均會移至此處，亦可供網頁端移入舊檔，定期由 `yscb gdrive-workspace clean` 清理。",
            f"- **`{REMOTE_STATE_FILENAME}`（系統同步狀態帳本）**：記錄各機推送與刪除墓碑之單調序號。",
            "",
            "### 2. 遠端 AI Agent（網頁版 Gemini）與外部協作者操作守則",
            "",
            f"1. **僅讀寫既有分支目錄，切勿自行新建分支資料夾**：請只在既有 `{repo_dir}/{base_dir_name}/` 或本地端已建立之 `{repo_dir}/<branch-slug>/` 內作業；非同步資料請放外層自由區。",
            f"2. **更新或移除檔案方式**：建議直接覆寫原檔；若受網頁端限制無法覆寫，請先將舊檔移入 `{REMOTE_QUARANTINE_DIR}/`（建議建時間子夾），再於原路徑上傳新檔，避免留下同名重複檔。",
            "3. **嚴禁轉換為 Google 原生線上文件格式**：請一律上傳與編輯原始格式（如 `.md`、`.json`、`.py`、`.png`、`.pdf`）；Google Docs / Sheets / Slides 原生檔無標準檔案雜湊，同步引擎會自動跳過、**不會同步回本地**。",
            f"4. **切勿手動修改或刪除 `{REMOTE_STATE_FILENAME}`**：遠端協作者無需也不應更動此系統檔，以免干擾多機快轉對帳。",
            REMOTE_ROOT_MANAGED_END,
        ]
    )


def merge_root_readme(
    existing_text: str,
    *,
    repo_dir: str,
    default_branch: str,
    base_dir_name: str,
) -> str:
    """Update only the managed marker block in <root>/README.md while preserving custom user notes."""
    block = render_root_managed_block(
        repo_dir=repo_dir,
        default_branch=default_branch,
        base_dir_name=base_dir_name,
    )
    if not existing_text.strip():
        return f"# YS-Codebase Cloud Root\n\n{block}\n"

    start = existing_text.find(REMOTE_ROOT_MANAGED_BEGIN)
    end = existing_text.find(REMOTE_ROOT_MANAGED_END)
    if start != -1 and end != -1 and end >= start:
        after_idx = end + len(REMOTE_ROOT_MANAGED_END)
        prefix = existing_text[:start].rstrip()
        suffix = existing_text[after_idx:].lstrip("\r\n")
        parts = [p for p in (prefix, block, suffix.rstrip()) if p]
        return "\n\n".join(parts) + "\n"

    return existing_text.rstrip() + "\n\n" + block + "\n"


def _upsert_remote_markdown(
    ctx: TaskContext,
    drive: DriveClient,
    *,
    parent_id: str,
    filename: str,
    content_text: str,
    existing_file_id: str | None,
    existing_sha256: str | None,
) -> str:
    payload = content_text.encode("utf-8")
    wanted_sha = hashlib.sha256(payload).hexdigest()
    if existing_file_id and existing_sha256 == wanted_sha:
        return existing_file_id
    entry = drive.upload_raw_bytes(
        ctx,
        payload=payload,
        parent_id=parent_id,
        name=filename,
        existing_file_id=existing_file_id,
        content_type="text/markdown; charset=UTF-8",
    )
    return entry.file_id


def ensure_remote_repo_scaffold(
    ctx: TaskContext,
    drive: DriveClient,
    *,
    root_folder_id: str,
    cfg: GdriveWorkspaceConfig,
) -> tuple[str, str, str]:
    """Ensure <root>/.trash, <root>/<repo_dir>/<base_dir>, and <root>/README.md exist on Drive.

    Keeps <root>/<repo_dir>/ strictly pure (branch folders only).
    Returns (repo_folder_id, base_branch_folder_id, quarantine_folder_id).
    """
    base_dir_name = encode_base_branch_dir(cfg.default_branch)
    quarantine_folder_id = drive.ensure_folder(ctx, root_folder_id, REMOTE_QUARANTINE_DIR)
    repo_folder_id = drive.ensure_folder(ctx, root_folder_id, cfg.repo_dir)
    base_folder_id = drive.ensure_folder(ctx, repo_folder_id, base_dir_name)

    root_readmes = [
        e for e in drive.list_children(ctx, root_folder_id, name=REMOTE_README_FILENAME) if not e.is_folder
    ]
    existing_root_text = ""
    existing_root_id: str | None = None
    existing_root_sha: str | None = None
    if root_readmes:
        existing_root_id = root_readmes[0].file_id
        existing_root_sha = root_readmes[0].sha256
        existing_root_text = drive.download_small_bytes(ctx, existing_root_id).decode("utf-8", errors="replace")

    merged_root = merge_root_readme(
        existing_root_text,
        repo_dir=cfg.repo_dir,
        default_branch=cfg.default_branch,
        base_dir_name=base_dir_name,
    )
    _upsert_remote_markdown(
        ctx,
        drive,
        parent_id=root_folder_id,
        filename=REMOTE_README_FILENAME,
        content_text=merged_root,
        existing_file_id=existing_root_id,
        existing_sha256=existing_root_sha,
    )

    return repo_folder_id, base_folder_id, quarantine_folder_id
