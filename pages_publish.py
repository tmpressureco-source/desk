"""Push the static app + plan-B JSON to GitHub Pages.

Cadence: default 60s, and only when the published tree actually changed.
A 15s git-commit cadence is too aggressive for GitHub (secondary rate limits
and the Pages build queue). 60s is the floor we use; unchanged trees are skipped.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

REPO_OWNER = "tmpressureco-source"
REPO_NAME = "desk"
PAGES_BRANCH = "gh-pages"
REMOTE_URL = f"https://github.com/{REPO_OWNER}/{REPO_NAME}.git"
WORKTREE = Path("/workspace/desk-pages")
WEB_SRC = Path("/workspace/desk/web")
SECRETS = Path("/workspace/desk-secrets/.env")
GIT_IDENTITY_NAME = "desk publisher"
GIT_IDENTITY_EMAIL = "360083705+tmpressureco-source@users.noreply.github.com"


def load_secrets() -> dict[str, str]:
    out: dict[str, str] = {}
    if SECRETS.is_file():
        for line in SECRETS.read_text().splitlines():
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    for k in ("GITHUB_TOKEN", "DATA_PATH"):
        if os.environ.get(k):
            out[k] = os.environ[k]
    return out


def data_path() -> str:
    p = load_secrets().get("DATA_PATH") or ""
    if len(p) < 32:
        raise RuntimeError("DATA_PATH missing or shorter than 32 characters")
    return p


class GitError(RuntimeError):
    pass


def _redact(text: str, token: str) -> str:
    if token:
        text = text.replace(token, "[redacted]")
    return text


def git(args: list[str], cwd: Path, timeout: int = 180) -> subprocess.CompletedProcess:
    """Run git. Token goes through a temporary askpass helper, never in argv or the remote URL."""
    token = load_secrets().get("GITHUB_TOKEN") or ""
    run_env = os.environ.copy()
    askpass = None
    if token:
        fd, askpass = tempfile.mkstemp(prefix="git-askpass-", dir="/workspace/desk-secrets")
        os.close(fd)
        Path(askpass).write_text(
            "#!/bin/sh\n"
            "case \"$1\" in\n"
            "  *Username*) printf '%s\\n' x-access-token ;;\n"
            "  *) printf '%s\\n' \"$GITHUB_TOKEN\" ;;\n"
            "esac\n"
        )
        os.chmod(askpass, 0o700)
        run_env["GIT_ASKPASS"] = askpass
        run_env["SSH_ASKPASS"] = askpass
        run_env["GIT_TERMINAL_PROMPT"] = "0"
        run_env["GITHUB_TOKEN"] = token
        run_env["GIT_USERNAME"] = "x-access-token"
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            env=run_env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    finally:
        if askpass:
            try:
                Path(askpass).unlink(missing_ok=True)
            except OSError:
                pass
    if proc.returncode != 0:
        err = _redact((proc.stderr or proc.stdout or f"exit {proc.returncode}").strip(), token)
        raise GitError(err[:800])
    return proc


def tree_hash(root: Path) -> str:
    h = hashlib.sha256()
    if not root.exists():
        return h.hexdigest()
    for path in sorted(p for p in root.rglob("*") if p.is_file() and ".git" not in p.parts):
        rel = path.relative_to(root).as_posix()
        h.update(rel.encode())
        h.update(b"\0")
        h.update(path.read_bytes())
    return h.hexdigest()


def stage_site(data_src: Path) -> Path:
    """Copy web/ to the worktree root and JSON to /d/{DATA_PATH}/. No index at /d/."""
    dest = WORKTREE
    dest.mkdir(parents=True, exist_ok=True)
    secret = data_path()
    for child in list(dest.iterdir()):
        if child.name == ".git":
            continue
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()
    for item in WEB_SRC.iterdir():
        if item.name == "d":
            continue
        target = dest / item.name
        if item.is_dir():
            shutil.copytree(item, target)
        else:
            shutil.copy2(item, target)
    data_dest = dest / "d" / secret
    if data_src.exists():
        shutil.copytree(data_src, data_dest)
    else:
        data_dest.mkdir(parents=True)
    return dest


def _init_empty_branch(dest: Path):
    dest.mkdir(parents=True, exist_ok=True)
    git(["init", "-b", PAGES_BRANCH], cwd=dest)
    git(["config", "user.name", GIT_IDENTITY_NAME], cwd=dest)
    git(["config", "user.email", GIT_IDENTITY_EMAIL], cwd=dest)
    git(["remote", "add", "origin", REMOTE_URL], cwd=dest)


def ensure_worktree() -> Path:
    dest = WORKTREE
    if (dest / ".git").exists():
        git(["config", "user.name", GIT_IDENTITY_NAME], cwd=dest)
        git(["config", "user.email", GIT_IDENTITY_EMAIL], cwd=dest)
        return dest
    dest.mkdir(parents=True, exist_ok=True)
    try:
        git(["clone", "--branch", PAGES_BRANCH, "--single-branch", REMOTE_URL, str(dest)], cwd=Path("/tmp"))
    except GitError:
        if dest.exists() and not (dest / ".git").exists():
            # clone may have created an empty dir or failed mid-way
            for child in list(dest.iterdir()):
                if child.is_dir():
                    shutil.rmtree(child)
                else:
                    child.unlink()
        _init_empty_branch(dest)
    else:
        git(["config", "user.name", GIT_IDENTITY_NAME], cwd=dest)
        git(["config", "user.email", GIT_IDENTITY_EMAIL], cwd=dest)
    return dest


def publish(data_src: Path, message: str = "update desk pages") -> dict:
    """Stage, commit if the tree changed, and push gh-pages. Returns a small status dict."""
    dest = ensure_worktree()
    stage_site(data_src)
    git(["add", "-A"], cwd=dest)
    status = git(["status", "--porcelain"], cwd=dest)
    if not status.stdout.strip():
        return {"pushed": False, "reason": "unchanged"}
    git(["commit", "-m", message], cwd=dest)
    try:
        git(["push", "-u", "origin", PAGES_BRANCH], cwd=dest)
    except GitError as e:
        # First push of a new branch may need --set-upstream; already have -u.
        # If remote rejects non-fast-forward on first create, try anyway once? No retries on policy.
        return {"pushed": False, "reason": "push_failed", "error": str(e)}
    return {"pushed": True, "reason": "updated"}
