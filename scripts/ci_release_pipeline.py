#!/usr/bin/env python3
"""YS-Codebase 2.0 CI detection, Strategy-II dependency prep, verification & publish planner.

100% Python 3.11+ standard library. Invoked by `.github/workflows/release-pipeline.yml`.
Subcommands:
  - detect        : Compare local release ledgers & yscb.py against remote provider.
  - prepare-deps  : Cold-boot cabin + Strategy-II (cloud-first, local-pending override) deps.
  - verify-module : Run dev check --strict, dev build --release + SHA-256 check, dev test --all-scopes.
  - plan-publish  : Apply dependency cascade hold over verify results & emit GCS upload plan.
"""

from __future__ import annotations

import argparse
import ast
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from typing import Any, Final, Mapping, Optional, Sequence
import urllib.error
import urllib.parse
import urllib.request
import uuid

DEFAULT_REMOTE_URL: Final[str] = "https://dl.ysnaive.com/yscb"
_SEMVER4_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:v|V)?(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?:\.(?P<rev>0|[1-9]\d*))?"
    r"(?:-(?P<pre>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
_HEX64_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{64}$")
_CLAUSE_RE: Final[re.Pattern[str]] = re.compile(r"^(>=|<=|!=|==|~=|\^=|\^|~|>|<|=)\s*(.+)$")
_WILDCARD_SEG_RE: Final[re.Pattern[str]] = re.compile(r"^(?:0|[1-9]\d*)$")
_MAX_REMOTE_BYTES: Final[int] = 4 * 1024 * 1024
_MAX_HTTP_REDIRECTS: Final[int] = 5
_IMMUTABLE_RELEASE_KEYS: Final[tuple[str, ...]] = ("version", "sha256", "released_at")
_PATCHABLE_RELEASE_KEYS: Final[tuple[str, ...]] = ("status", "dependencies", "urgency", "summary", "yanked")


def _compare_prerelease(left: str, right: str) -> int:
    if left == right:
        return 0
    l_parts, r_parts = left.split("."), right.split(".")
    for l_seg, r_seg in zip(l_parts, r_parts):
        if l_seg == r_seg:
            continue
        l_num, r_num = l_seg.isdigit(), r_seg.isdigit()
        if l_num and r_num:
            return 1 if int(l_seg) > int(r_seg) else -1
        if l_num != r_num:
            return -1 if l_num else 1
        return 1 if l_seg > r_seg else -1
    return 0 if len(l_parts) == len(r_parts) else (1 if len(l_parts) > len(r_parts) else -1)


@dataclass(frozen=True, slots=True)
class SemVer4:
    """Four-part semantic version aligned with Core 2.0 (supports prereleases)."""

    major: int
    minor: int
    patch: int
    revision: int = 0
    prerelease: str = ""

    @classmethod
    def parse(cls, raw: str) -> "SemVer4":
        m = _SEMVER4_RE.fullmatch(raw.strip())
        if not m:
            raise ValueError(f"Invalid SemVer4: {raw!r}")
        pre = m.group("pre") or ""
        if pre and any(seg.isdigit() and len(seg) > 1 and seg.startswith("0") for seg in pre.split(".")):
            raise ValueError(f"Leading zero forbidden in SemVer4 prerelease: {raw!r}")
        return cls(
            int(m.group("major")),
            int(m.group("minor")),
            int(m.group("patch")),
            int(m.group("rev")) if m.group("rev") is not None else 0,
            pre,
        )

    def compare_precedence(self, other: "SemVer4") -> int:
        left_triple = (self.major, self.minor, self.patch)
        right_triple = (other.major, other.minor, other.patch)
        if left_triple != right_triple:
            return 1 if left_triple > right_triple else -1
        if bool(self.prerelease) != bool(other.prerelease):
            return -1 if self.prerelease else 1
        if self.prerelease:
            pre_cmp = _compare_prerelease(self.prerelease, other.prerelease)
            if pre_cmp != 0:
                return pre_cmp
        if self.revision != other.revision:
            return 1 if self.revision > other.revision else -1
        return 0

    def __lt__(self, other: "SemVer4") -> bool:
        return self.compare_precedence(other) < 0

    def __le__(self, other: "SemVer4") -> bool:
        return self.compare_precedence(other) <= 0

    def __gt__(self, other: "SemVer4") -> bool:
        return self.compare_precedence(other) > 0

    def __ge__(self, other: "SemVer4") -> bool:
        return self.compare_precedence(other) >= 0

    def __str__(self) -> str:
        if self.prerelease:
            rev_part = f".{self.revision}" if self.revision != 0 else ""
            return f"{self.major}.{self.minor}.{self.patch}{rev_part}-{self.prerelease}"
        return f"{self.major}.{self.minor}.{self.patch}.{self.revision}"


def _eval_single_clause(ver: SemVer4, clause: str) -> bool:
    if clause == "*":
        return True
    m = _CLAUSE_RE.match(clause)
    if m:
        op, raw_target = m.group(1), m.group(2).strip()
        if op == "=":
            op = "=="
    else:
        op, raw_target = "==", clause
    if raw_target == "*":
        if op == "==":
            return True
        raise ValueError(f"Wildcard '*' cannot combine with operator {op!r}: {clause!r}")
    if raw_target.endswith(".*"):
        if op not in ("==", "!="):
            raise ValueError(f"Wildcard prefix {raw_target!r} only supports == or !=: {clause!r}")
        segs = raw_target[:-2].lstrip("vV").split(".")
        if not (1 <= len(segs) <= 3) or any(_WILDCARD_SEG_RE.fullmatch(s) is None for s in segs):
            raise ValueError(f"Invalid wildcard prefix: {clause!r}")
        prefix = tuple(int(s) for s in segs)
        matched = (not ver.prerelease) and (ver.major, ver.minor, ver.patch)[: len(prefix)] == prefix
        return matched if op == "==" else (not matched)
    target = SemVer4.parse(raw_target)
    if op == "==":
        return ver == target
    if op == "!=":
        return ver != target
    if op == ">=":
        return ver >= target
    if op == "<=":
        return ver <= target
    if op == ">":
        return ver > target
    if op == "<":
        if (not target.prerelease) and ver.prerelease:
            return (ver.major, ver.minor, ver.patch, ver.revision) < (target.major, target.minor, target.patch, target.revision)
        return ver < target
    if op in ("~=", "^=", "^"):
        return ver >= target and ver.major == target.major
    if op == "~":
        upper = SemVer4(target.major, target.minor + 1, 0, 0)
        return target <= ver < upper
    raise ValueError(f"Unsupported version operator: {op!r}")


def version_satisfies(ver: SemVer4, constraint_expr: str) -> bool:
    """Evaluate comma-separated SemVer4 constraint clauses against `ver`."""
    expr = constraint_expr.strip()
    if not expr or expr == "*":
        return True
    for raw_clause in expr.split(","):
        clause = raw_clause.strip()
        if not clause:
            continue
        if not _eval_single_clause(ver, clause):
            return False
    return True


def _validate_remote_url(url: str) -> None:
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        raise ValueError(f"Control characters forbidden in remote URL: {url!r}")
    parsed = urllib.parse.urlparse(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").strip().lower()
    if scheme not in ("http", "https") or not host:
        raise ValueError(f"Unsupported or invalid remote HTTP(S) URL: {url!r}")
    if parsed.username is not None or parsed.password is not None or "@" in (parsed.netloc or ""):
        raise ValueError(f"Embedded credentials forbidden in remote URL: {url!r}")
    if scheme == "http" and host not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError(f"Plaintext HTTP is only allowed for loopback hosts: {url!r}")


def _close_stream_quietly(stream: object) -> None:
    close_fn = getattr(stream, "close", None)
    if callable(close_fn):
        try:
            close_fn()
        except OSError:
            pass


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self) -> None:
        super().__init__()
        self._redirect_count = 0

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Optional[urllib.request.Request]:
        self._redirect_count += 1
        if self._redirect_count > _MAX_HTTP_REDIRECTS:
            _close_stream_quietly(fp)
            raise RuntimeError(f"Exceeded max HTTP redirects ({_MAX_HTTP_REDIRECTS}).")
        resolved_url = urllib.parse.urljoin(req.full_url, newurl)
        try:
            _validate_remote_url(resolved_url)
        except BaseException:
            _close_stream_quietly(fp)
            raise
        return super().redirect_request(req, fp, code, msg, headers, resolved_url)


def _fetch_remote_bytes(url: str, *, timeout: float = 20.0, max_bytes: int = _MAX_REMOTE_BYTES) -> Optional[bytes]:
    """Fetch URL with proxy isolation, redirect cap, and bounded size; return None on 404."""
    _validate_remote_url(url)
    sep = "&" if "?" in url else "?"
    bust_url = f"{url}{sep}t={int(time.time())}"
    req = urllib.request.Request(
        bust_url,
        headers={
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
            "User-Agent": "ys-codebase-ci/2.0",
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _SafeRedirectHandler())
    try:
        with opener.open(req, timeout=timeout) as resp:
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise RuntimeError(f"Remote payload exceeded {max_bytes} bytes: {url}")
                chunks.append(chunk)
            return b"".join(chunks)
    except urllib.error.HTTPError as exc:
        code = int(exc.code)
        reason = str(exc.reason)
        _close_stream_quietly(exc)
        if code == 404:
            return None
        raise RuntimeError(f"HTTP {code} fetching {url}: {reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error fetching {url}: {exc.reason}") from exc


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp_path.write_text(text, encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _atomic_write_json(path: Path, payload: object) -> None:
    _atomic_write_text(path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


def _parse_launcher_version(source_text: str) -> SemVer4:
    """Extract literal `__version__` string from `yscb.py` via AST."""
    tree = ast.parse(source_text, filename="yscb.py")
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "__version__":
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                return SemVer4.parse(node.value.value)
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == "__version__":
                    if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                        return SemVer4.parse(node.value.value)
    raise ValueError("Unable to locate literal __version__ in yscb.py.")


def _load_local_manifests(repo_root: Path) -> dict[str, dict[str, Any]]:
    source_root = repo_root / "yscb" / "source"
    result: dict[str, dict[str, Any]] = {}
    for mf_path in sorted(source_root.glob("*/manifest.json")):
        data = json.loads(mf_path.read_text(encoding="utf-8"))
        mod_id = str(data.get("id") or mf_path.parent.name)
        result[mod_id] = data
    return result


def _validate_index_doc(mod_id: str, doc: Mapping[str, Any]) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """Validate release index structure and return (active_visible_versions, releases_map)."""
    if doc.get("module_id") != mod_id:
        raise ValueError(f"{mod_id}/index.json: module_id mismatch ({doc.get('module_id')!r})")
    raw_rels = doc.get("releases")
    if not isinstance(raw_rels, dict):
        raise ValueError(f"{mod_id}/index.json: 'releases' must be a dict")
    releases: dict[str, dict[str, Any]] = {}
    for k, entry in raw_rels.items():
        if not isinstance(k, str) or not isinstance(entry, dict):
            raise ValueError(f"{mod_id}/index.json: malformed release entry {k!r}")
        v = SemVer4.parse(k)
        if str(v) != k or entry.get("version") != k:
            raise ValueError(f"{mod_id}/index.json: version key/field mismatch for {k!r}")
        sha = str(entry.get("sha256", "")).lower()
        if not _HEX64_RE.match(sha):
            raise ValueError(f"{mod_id}/index.json: invalid sha256 for {k}")
        deps = entry.get("dependencies", {})
        if not isinstance(deps, dict):
            raise ValueError(f"{mod_id}/index.json: dependencies for {k} must be a dict")
        releases[k] = entry
    expected_visible = sorted(
        (k for k, e in releases.items() if e.get("status", "active") == "active" and not bool(e.get("yanked", False))),
        key=SemVer4.parse,
    )
    raw_versions = doc.get("versions")
    if not isinstance(raw_versions, list) or list(raw_versions) != expected_visible:
        raise ValueError(f"{mod_id}/index.json: 'versions' does not match active non-yanked releases")
    return expected_visible, releases


def _active_versions(doc: Optional[Mapping[str, Any]]) -> list[str]:
    if not doc or not isinstance(doc.get("releases"), dict):
        return []
    return sorted(
        (
            k
            for k, e in doc["releases"].items()
            if isinstance(k, str)
            and isinstance(e, dict)
            and e.get("status", "active") == "active"
            and not bool(e.get("yanked", False))
        ),
        key=SemVer4.parse,
    )


def _normalize_patchable(doc: Mapping[str, Any]) -> dict[str, Any]:
    rels = doc.get("releases", {})
    norm_rels = {}
    if isinstance(rels, dict):
        for k in sorted(rels.keys()):
            e = rels[k]
            if isinstance(e, dict):
                norm_rels[k] = {pk: e.get(pk) for pk in _PATCHABLE_RELEASE_KEYS}
    return {
        "description": doc.get("description", ""),
        "versions": doc.get("versions", []),
        "releases": norm_rels,
    }


def detect_releases(
    repo_root: Path,
    *,
    remote_url: str = DEFAULT_REMOTE_URL,
    remote_fetcher: Any = None,
) -> dict[str, Any]:
    """Compare local manifests, release ledgers & yscb.py against remote provider."""
    fetch_bytes = remote_fetcher or _fetch_remote_bytes
    base = remote_url.rstrip("/")
    manifests = _load_local_manifests(repo_root)

    pending_modules: dict[str, dict[str, Any]] = {}
    index_patch_modules: dict[str, dict[str, Any]] = {}
    remote_versions: dict[str, list[str]] = {}
    remote_latest_map: dict[str, Optional[str]] = {}
    detect_errors: dict[str, str] = {}

    for mod_id, mf in manifests.items():
        idx_path = repo_root / "yscb" / "release" / mod_id / "index.json"
        local_idx = json.loads(idx_path.read_text(encoding="utf-8")) if idx_path.is_file() else None
        raw_remote = fetch_bytes(f"{base}/{mod_id}/index.json")
        remote_idx = json.loads(raw_remote.decode("utf-8")) if raw_remote is not None else None

        remote_rels = remote_idx.get("releases", {}) if isinstance(remote_idx, dict) else {}
        remote_vers_parsed = [SemVer4.parse(k) for k in remote_rels.keys()]
        remote_max = max(remote_vers_parsed) if remote_vers_parsed else None
        remote_latest_map[mod_id] = str(remote_max) if remote_max else None
        remote_versions[mod_id] = _active_versions(remote_idx)

        if local_idx is None:
            if remote_idx is not None:
                detect_errors[mod_id] = f"Local release index deleted while remote has {remote_max}."
            continue

        try:
            _, local_rels = _validate_index_doc(mod_id, local_idx)
        except ValueError as exc:
            detect_errors[mod_id] = str(exc)
            continue

        if not local_rels:
            if remote_rels:
                detect_errors[mod_id] = f"Local release index emptied while remote has {remote_max}."
            continue

        # Verify immutable fields of all previously published remote versions.
        tamper_err: Optional[str] = None
        for rver, rentry in remote_rels.items():
            if rver not in local_rels:
                tamper_err = f"Published remote version {rver} removed from local index.json."
                break
            lentry = local_rels[rver]
            for ikey in _IMMUTABLE_RELEASE_KEYS:
                if lentry.get(ikey) != rentry.get(ikey):
                    tamper_err = f"Immutable field '{ikey}' mutated for published version {rver}."
                    break
            if tamper_err:
                break
        if tamper_err:
            detect_errors[mod_id] = tamper_err
            continue

        local_max = max(SemVer4.parse(k) for k in local_rels.keys())
        if remote_max is not None and local_max < remote_max:
            detect_errors[mod_id] = f"Version rollback detected: local {local_max} < remote {remote_max}."
            continue

        if remote_max is None or local_max > remote_max:
            mf_ver = SemVer4.parse(str(mf.get("version", "")))
            if mf_ver != local_max:
                detect_errors[mod_id] = (
                    f"manifest.json version ({mf_ver}) != index.json latest ({local_max}); run 'dev bump'."
                )
                continue
            target_str = str(local_max)
            entry = local_rels[target_str]
            pending_modules[mod_id] = {
                "module_id": mod_id,
                "target_version": target_str,
                "expected_sha256": str(entry["sha256"]).lower(),
                "dependencies": dict(entry.get("dependencies", {})),
                "remote_latest": str(remote_max) if remote_max else None,
            }
        elif remote_idx is not None and _normalize_patchable(local_idx) != _normalize_patchable(remote_idx):
            index_patch_modules[mod_id] = {
                "module_id": mod_id,
                "remote_latest": str(remote_max),
                "index_path": f"yscb/release/{mod_id}/index.json",
            }

    # Launcher yscb.py check
    launcher_path = repo_root / "yscb.py"
    local_launcher_ver = _parse_launcher_version(launcher_path.read_text(encoding="utf-8"))
    raw_remote_launcher = fetch_bytes(f"{base}/yscb.py")
    remote_launcher_ver = (
        _parse_launcher_version(raw_remote_launcher.decode("utf-8")) if raw_remote_launcher is not None else None
    )
    launcher_pending = False
    if remote_launcher_ver is not None and local_launcher_ver < remote_launcher_ver:
        detect_errors["yscb.py"] = f"Launcher version rollback: local {local_launcher_ver} < remote {remote_launcher_ver}."
    elif remote_launcher_ver is None or local_launcher_ver > remote_launcher_ver:
        launcher_pending = True

    verify_targets: list[dict[str, Any]] = []
    for mod_id in sorted(pending_modules.keys()):
        verify_targets.append({"module_id": mod_id, "publish_module": True})
    if launcher_pending and "core" not in pending_modules and "core" not in detect_errors:
        verify_targets.append({"module_id": "core", "publish_module": False})

    has_work = bool(pending_modules or index_patch_modules or launcher_pending or detect_errors)
    return {
        "remote_url": base,
        "has_work": has_work,
        "pending_modules": pending_modules,
        "index_patch_modules": index_patch_modules,
        "remote_versions": remote_versions,
        "remote_latest": remote_latest_map,
        "launcher_pending": launcher_pending,
        "launcher_version": str(local_launcher_ver),
        "remote_launcher_version": str(remote_launcher_ver) if remote_launcher_ver else None,
        "verify_targets": verify_targets,
        "detect_errors": detect_errors,
    }


def _collect_topo_deps(manifests: Mapping[str, Mapping[str, Any]], target_mod: str) -> list[str]:
    """Return hard deps + direct optional deps (and their hard deps) in hard-dependency topological order."""
    seeds: set[str] = set()
    target_mf = manifests.get(target_mod, {})
    for dep_id in (target_mf.get("dependencies") or {}).keys():
        if dep_id in manifests and dep_id != target_mod:
            seeds.add(dep_id)
    for opt_id in (target_mf.get("optional") or {}).keys():
        if opt_id in manifests and opt_id != target_mod and opt_id != "dev":
            seeds.add(opt_id)

    visited: set[str] = set()
    visiting: set[str] = set()
    order: list[str] = []

    def dfs(mod_id: str) -> None:
        if mod_id in visited:
            return
        if mod_id in visiting:
            raise RuntimeError(f"Dependency cycle involving {mod_id}")
        visiting.add(mod_id)
        deps = manifests.get(mod_id, {}).get("dependencies") or {}
        for dep_id in sorted(deps.keys()):
            if dep_id in manifests and dep_id != target_mod:
                dfs(dep_id)
        visiting.remove(mod_id)
        visited.add(mod_id)
        order.append(mod_id)

    for seed in sorted(seeds):
        dfs(seed)
    return order


def _run_cmd(cmd: Sequence[str], *, cwd: Path, check: bool = True) -> subprocess.CompletedProcess[str]:
    print(f"+ {' '.join(cmd)}", flush=True)
    proc = subprocess.run(cmd, cwd=str(cwd), text=True, capture_output=False)
    if check and proc.returncode != 0:
        raise RuntimeError(f"Command failed (rc={proc.returncode}): {' '.join(cmd)}")
    return proc


def prepare_deps(repo_root: Path, detect_data: Mapping[str, Any], target_mod: str) -> None:
    """Cold-boot cabin and install transitive dependencies using Strategy II (cloud-first + local pending override)."""
    py = sys.executable
    # Reset ephemeral CI yscb.config.json before seeding so auto_restore_on_drift
    # does not attempt to restore unrelated modules whose .zip archives are gitignored.
    host_cfg_path = repo_root / "yscb.config.json"
    _atomic_write_json(
        host_cfg_path,
        {
            "yscb_root": "./yscb",
            "default_provider": "./yscb/release",
            "installed_modules": {},
        },
    )
    _run_cmd([py, "scripts/bootstrap_cabin.py", "--force-reseed"], cwd=repo_root)

    manifests = _load_local_manifests(repo_root)
    deps_topo = _collect_topo_deps(manifests, target_mod)
    # 1) If target_mod is Tier 1 (pip_dependencies), install it so its .venv is provisioned.
    # 2) If agents-workflow is installed, its dev_validator compiles repo config://agents-workflow/
    #    which references kdb.docs:// and vscode-support tasks; ensure those Tier 0 peers are present.
    extra_peers: list[str] = []
    if "agents-workflow" in deps_topo:
        for peer in ("knowledge-db", "vscode-support"):
            if peer in manifests and peer not in deps_topo:
                extra_peers.append(peer)
    target_is_tier1 = bool(manifests.get(target_mod, {}).get("pip_dependencies"))
    install_plan = list(deps_topo)
    for peer in extra_peers:
        if peer not in install_plan:
            install_plan.append(peer)
    if target_is_tier1 and target_mod not in install_plan:
        install_plan.append(target_mod)
    if not install_plan:
        return

    pending = detect_data.get("pending_modules") or {}
    remote_latest = detect_data.get("remote_latest") or {}
    remote_url = str(detect_data.get("remote_url") or DEFAULT_REMOTE_URL)

    # Collect effective constraints placed on each dep by target_mod or its intermediate deps.
    constraints_by_dep: dict[str, list[str]] = {}
    for owner in (*deps_topo, target_mod):
        for dep_id, raw_c in (manifests.get(owner, {}).get("dependencies") or {}).items():
            if raw_c:
                constraints_by_dep.setdefault(dep_id, []).append(str(raw_c))

    for dep_id in install_plan:
        use_local = (dep_id == target_mod) or (dep_id in pending) or (not remote_latest.get(dep_id))
        _run_cmd([py, "yscb.py", "--cold", "daemon", "stop", "--force"], cwd=repo_root, check=False)

        if use_local:
            if dep_id in pending:
                ver = pending[dep_id]["target_version"]
                print(f"[prepare-deps] {dep_id}: LOCAL PENDING release {ver}", flush=True)
                _run_cmd([py, "yscb.py", "--cold", "dev", "build", dep_id, "--release", "--no-check"], cwd=repo_root)
                _run_cmd(
                    [py, "yscb.py", "install", f"{dep_id}@{ver}", "--provider", "./yscb/release", "--force"],
                    cwd=repo_root,
                )
            else:
                print(f"[prepare-deps] {dep_id}: LOCAL @build (not on remote)", flush=True)
                _run_cmd([py, "yscb.py", "--cold", "dev", "build", dep_id, "--no-check"], cwd=repo_root)
                _run_cmd([py, "yscb.py", "install", f"{dep_id}@build", "--force"], cwd=repo_root)
        else:
            joined_c = ",".join(dict.fromkeys(constraints_by_dep.get(dep_id, [])))
            spec = f"{dep_id}@{joined_c}" if joined_c else dep_id
            print(f"[prepare-deps] {dep_id}: CLOUD ({remote_url}) spec={spec}", flush=True)
            _run_cmd(
                [py, "yscb.py", "install", spec, "--provider", remote_url, "--force"],
                cwd=repo_root,
            )
    _run_cmd([py, "yscb.py", "--cold", "daemon", "stop", "--force"], cwd=repo_root, check=False)


def verify_module(
    repo_root: Path,
    detect_data: Mapping[str, Any],
    target_mod: str,
    *,
    out_dir: Path,
    jobs: int = 2,
) -> bool:
    """Verify a single module: dev check --strict, dev build --release + SHA-256 check, dev test --all-scopes."""
    out_dir.mkdir(parents=True, exist_ok=True)
    py = sys.executable
    pending = (detect_data.get("pending_modules") or {}).get(target_mod)
    publish_module = pending is not None

    result: dict[str, Any] = {
        "module_id": target_mod,
        "publish_module": publish_module,
        "target_version": pending["target_version"] if publish_module else None,
        "ok": False,
        "error": None,
        "zip_filename": None,
        "sha256": None,
    }

    try:
        # 1. Static strict compliance check
        _run_cmd([py, "yscb.py", "dev", "check", target_mod, "--strict"], cwd=repo_root)

        # 2. Release packaging + deterministic SHA-256 verification (for pending releases)
        if publish_module:
            target_ver = str(pending["target_version"])
            expected_sha = str(pending["expected_sha256"]).lower()
            proc = subprocess.run(
                [py, "yscb.py", "dev", "build", target_mod, "--release", "--no-check", "--json"],
                cwd=str(repo_root),
                text=True,
                capture_output=True,
            )
            if proc.returncode != 0:
                print(proc.stdout, flush=True)
                print(proc.stderr, file=sys.stderr, flush=True)
                raise RuntimeError(f"dev build --release failed (rc={proc.returncode})")

            zip_path = repo_root / "yscb" / "release" / target_mod / f"{target_ver}.zip"
            if not zip_path.is_file():
                raise RuntimeError(f"Expected release archive missing: {zip_path}")
            actual_sha = hashlib.sha256(zip_path.read_bytes()).hexdigest().lower()
            if actual_sha != expected_sha:
                raise RuntimeError(
                    f"SHA-256 mismatch for {target_mod}@{target_ver}: "
                    f"index.json expects {expected_sha}, built zip is {actual_sha}. "
                    f"Source changed after 'dev bump'?"
                )
            staged_zip = out_dir / f"{target_ver}.zip"
            shutil.copy2(zip_path, staged_zip)
            result["zip_filename"] = staged_zip.name
            result["sha256"] = actual_sha

        # 3. Targeted full-scope test suite
        _run_cmd(
            [py, "yscb.py", "dev", "test", target_mod, "--all-scopes", "-j", str(jobs)],
            cwd=repo_root,
        )
        result["ok"] = True
    except Exception as exc:  # noqa: BLE001
        result["ok"] = False
        result["error"] = str(exc)
        print(f"[verify-module] FAILED {target_mod}: {exc}", file=sys.stderr, flush=True)

    _atomic_write_json(out_dir / "result.json", result)
    return bool(result["ok"])


def _topo_sort_subset(manifests: Mapping[str, Mapping[str, Any]], subset: Sequence[str]) -> list[str]:
    subset_set = set(subset)
    visited: set[str] = set()
    order: list[str] = []

    def dfs(mod_id: str) -> None:
        if mod_id in visited:
            return
        visited.add(mod_id)
        for dep_id in sorted((manifests.get(mod_id, {}).get("dependencies") or {}).keys()):
            if dep_id in subset_set:
                dfs(dep_id)
        order.append(mod_id)

    for m in sorted(subset_set):
        dfs(m)
    return order


def plan_publish(
    repo_root: Path,
    detect_data: Mapping[str, Any],
    verify_results: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Compute final publish plan with fixed-point dependency cascade hold."""
    manifests = _load_local_manifests(repo_root)
    pending: dict[str, Any] = dict(detect_data.get("pending_modules") or {})
    remote_versions: dict[str, list[str]] = dict(detect_data.get("remote_versions") or {})
    detect_errors: dict[str, str] = dict(detect_data.get("detect_errors") or {})
    index_patches: dict[str, Any] = dict(detect_data.get("index_patch_modules") or {})

    passed_set: set[str] = set()
    failed_modules: dict[str, str] = {}
    for mod_id in sorted(pending.keys()):
        vr = verify_results.get(mod_id)
        if vr and vr.get("ok"):
            passed_set.add(mod_id)
        else:
            failed_modules[mod_id] = str((vr or {}).get("error") or "verify job did not succeed")

    held_modules: dict[str, str] = {}
    changed = True
    while changed:
        changed = False
        for mod_id in sorted(passed_set):
            deps = pending[mod_id].get("dependencies") or {}
            for dep_id, raw_constraint in sorted(deps.items()):
                avail = set(remote_versions.get(dep_id, []))
                if dep_id in passed_set:
                    avail.add(str(pending[dep_id]["target_version"]))
                satisfied = any(version_satisfies(SemVer4.parse(v), str(raw_constraint)) for v in avail)
                if not satisfied:
                    passed_set.remove(mod_id)
                    held_modules[mod_id] = (
                        f"Cascade hold: requires {dep_id} ({raw_constraint}), "
                        f"not satisfied by remote + passing releases"
                    )
                    changed = True
                    break

    publish_order = _topo_sort_subset(manifests, sorted(passed_set))
    publish_modules = [
        {
            "module_id": m,
            "version": pending[m]["target_version"],
            "sha256": pending[m]["expected_sha256"],
            "index_path": f"yscb/release/{m}/index.json",
        }
        for m in publish_order
    ]

    launcher_pending = bool(detect_data.get("launcher_pending"))
    core_vr = verify_results.get("core")
    publish_launcher = False
    launcher_error: Optional[str] = None
    if launcher_pending:
        if "yscb.py" in detect_errors:
            launcher_error = detect_errors["yscb.py"]
        elif core_vr and core_vr.get("ok"):
            publish_launcher = True
        else:
            launcher_error = f"core verify failed: {(core_vr or {}).get('error') or 'unknown error'}"

    has_failures = bool(detect_errors or failed_modules or held_modules or launcher_error)
    return {
        "publish_modules": publish_modules,
        "index_patch_modules": [index_patches[m] for m in sorted(index_patches.keys())],
        "publish_launcher": publish_launcher,
        "launcher_version": detect_data.get("launcher_version"),
        "failed_modules": failed_modules,
        "held_modules": held_modules,
        "detect_errors": detect_errors,
        "launcher_error": launcher_error,
        "has_failures": has_failures,
    }


def execute_publish(
    repo_root: Path,
    plan: Mapping[str, Any],
    *,
    artifacts_dir: Path,
    bucket_prefix: str = "gs://dl.ysnaive.com/yscb",
    dry_run: bool = False,
) -> list[str]:
    """Upload approved artifacts per-file via gcloud storage cp (NEVER rsync --delete)."""
    prefix = bucket_prefix.rstrip("/")
    uploaded: list[str] = []

    def upload(src: Path, dst: str, *, cache_control: str, no_clobber: bool = False) -> None:
        cmd = ["gcloud", "storage", "cp"]
        if no_clobber:
            cmd.append("--no-clobber")
        cmd.extend([f"--cache-control={cache_control}", str(src), dst])
        if dry_run:
            print(f"[dry-run] {' '.join(cmd)}", flush=True)
        else:
            _run_cmd(cmd, cwd=repo_root)
        uploaded.append(dst)

    for item in plan.get("publish_modules") or []:
        mod_id = item["module_id"]
        ver = item["version"]
        expected_sha = item["sha256"]
        zip_src = artifacts_dir / f"verify-{mod_id}" / f"{ver}.zip"
        if not zip_src.is_file():
            raise RuntimeError(f"Missing staged artifact zip for {mod_id}@{ver}: {zip_src}")
        actual_sha = hashlib.sha256(zip_src.read_bytes()).hexdigest().lower()
        if actual_sha != expected_sha:
            raise RuntimeError(f"Artifact SHA-256 tamper for {mod_id}@{ver}: {actual_sha} != {expected_sha}")
        upload(
            zip_src,
            f"{prefix}/{mod_id}/{ver}.zip",
            cache_control="public, max-age=31536000, immutable",
            no_clobber=True,
        )
        upload(
            repo_root / item["index_path"],
            f"{prefix}/{mod_id}/index.json",
            cache_control="public, max-age=60",
        )

    for item in plan.get("index_patch_modules") or []:
        mod_id = item["module_id"]
        upload(
            repo_root / item["index_path"],
            f"{prefix}/{mod_id}/index.json",
            cache_control="public, max-age=60",
        )

    if plan.get("publish_launcher"):
        launcher_src = repo_root / "yscb.py"
        sha = hashlib.sha256(launcher_src.read_bytes()).hexdigest().lower()
        sha_file = artifacts_dir / "yscb.py.sha256"
        _atomic_write_text(sha_file, f"{sha}  yscb.py\n")
        upload(sha_file, f"{prefix}/yscb.py.sha256", cache_control="public, max-age=60")
        upload(launcher_src, f"{prefix}/yscb.py", cache_control="public, max-age=60")

    return uploaded


def render_summary(plan: Mapping[str, Any], *, published: bool) -> str:
    """Render concise Markdown report for GitHub Step Summary."""
    lines = ["## YS-Codebase 2.0 Release Pipeline Summary", ""]
    mode = "Publish (`main`)" if published else "Dry-Run Verify Only (non-`main` / PR)"
    lines.append(f"- **Mode**: {mode}")
    lines.append("")
    lines.append("| Target | Action / Status | Details |")
    lines.append("| :--- | :--- | :--- |")
    for item in plan.get("publish_modules") or []:
        st = "Published" if published else "Verified (Ready)"
        lines.append(f"| `{item['module_id']}` | {st} | `{item['version']}` |")
    for item in plan.get("index_patch_modules") or []:
        st = "Index Patched" if published else "Index Patch Ready"
        lines.append(f"| `{item['module_id']}` | {st} | metadata sync (`{item['remote_latest']}`) |")
    if plan.get("publish_launcher"):
        st = "Published" if published else "Verified (Ready)"
        lines.append(f"| `yscb.py` | {st} | `{plan.get('launcher_version')}` |")
    for mod_id, reason in sorted((plan.get("held_modules") or {}).items()):
        lines.append(f"| `{mod_id}` | Cascade Hold | {reason} |")
    for mod_id, err in sorted((plan.get("failed_modules") or {}).items()):
        lines.append(f"| `{mod_id}` | Failed | {err} |")
    if plan.get("launcher_error"):
        lines.append(f"| `yscb.py` | Failed | {plan['launcher_error']} |")
    for target, err in sorted((plan.get("detect_errors") or {}).items()):
        lines.append(f"| `{target}` | Detect Blocked | {err} |")
    return "\n".join(lines) + "\n"


def _write_gh_outputs(outputs: Mapping[str, str]) -> None:
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if not gh_out:
        return
    with open(gh_out, "a", encoding="utf-8") as fh:
        for k, v in outputs.items():
            fh.write(f"{k}={v}\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="YS-Codebase 2.0 CI release pipeline helper")
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_det = sub.add_parser("detect")
    p_det.add_argument("--remote-url", default=DEFAULT_REMOTE_URL)
    p_det.add_argument("--out", type=Path, required=True)

    p_prep = sub.add_parser("prepare-deps")
    p_prep.add_argument("--detect", type=Path, required=True)
    p_prep.add_argument("--module", required=True)

    p_ver = sub.add_parser("verify-module")
    p_ver.add_argument("--detect", type=Path, required=True)
    p_ver.add_argument("--module", required=True)
    p_ver.add_argument("--out-dir", type=Path, required=True)
    p_ver.add_argument("-j", "--jobs", type=int, default=2)

    p_pub = sub.add_parser("plan-publish")
    p_pub.add_argument("--detect", type=Path, required=True)
    p_pub.add_argument("--artifacts-dir", type=Path, required=True)
    p_pub.add_argument("--bucket-prefix", default="gs://dl.ysnaive.com/yscb")
    p_pub.add_argument("--execute", action="store_true")
    p_pub.add_argument("--out", type=Path, required=True)

    args = parser.parse_args(argv)
    repo_root = args.repo_root.resolve()

    if args.cmd == "detect":
        data = detect_releases(repo_root, remote_url=args.remote_url)
        _atomic_write_json(args.out, data)
        _write_gh_outputs(
            {
                "has_work": "true" if data["has_work"] else "false",
                "has_verify": "true" if data["verify_targets"] else "false",
                "verify_matrix": json.dumps(data["verify_targets"], separators=(",", ":")),
                "has_publishable": "true"
                if (data["pending_modules"] or data["index_patch_modules"] or data["launcher_pending"])
                else "false",
            }
        )
        if not data["has_work"]:
            summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
            if summary_path:
                with open(summary_path, "a", encoding="utf-8") as fh:
                    fh.write("## YS-Codebase 2.0 Release Pipeline\n\n無待發布版本（Skipped）。\n")
        print(json.dumps({k: data[k] for k in ("has_work", "verify_targets", "index_patch_modules", "launcher_pending", "detect_errors")}, indent=2))
        return 0

    if args.cmd == "prepare-deps":
        detect_data = json.loads(args.detect.read_text(encoding="utf-8"))
        prepare_deps(repo_root, detect_data, args.module)
        return 0

    if args.cmd == "verify-module":
        detect_data = json.loads(args.detect.read_text(encoding="utf-8"))
        ok = verify_module(repo_root, detect_data, args.module, out_dir=args.out_dir, jobs=args.jobs)
        return 0 if ok else 1

    if args.cmd == "plan-publish":
        detect_data = json.loads(args.detect.read_text(encoding="utf-8"))
        verify_results: dict[str, dict[str, Any]] = {}
        if args.artifacts_dir.is_dir():
            for res_path in sorted(args.artifacts_dir.glob("verify-*/result.json")):
                vr = json.loads(res_path.read_text(encoding="utf-8"))
                verify_results[str(vr["module_id"])] = vr
        plan = plan_publish(repo_root, detect_data, verify_results)
        if args.execute:
            execute_publish(repo_root, plan, artifacts_dir=args.artifacts_dir, bucket_prefix=args.bucket_prefix)
        _atomic_write_json(args.out, plan)
        summary_md = render_summary(plan, published=args.execute)
        print(summary_md)
        summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary_path:
            with open(summary_path, "a", encoding="utf-8") as fh:
                fh.write(summary_md)
        return 1 if plan["has_failures"] else 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
