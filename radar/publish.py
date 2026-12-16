"""Publish with git (GitHub token with narrow scope, never printed or written to disk).

- live mode: replace data.json in the public page repository;
- shadow mode reports: add reports/ to the agent repository.
Commits are made in Uriel's name and never mention any tool.
"""
from __future__ import annotations

import base64
import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

log = logging.getLogger("radar.publish")


class GitError(RuntimeError):
    pass


def _git(args: list[str], cwd: Path | None, token: str, settings) -> str:
    env_cfg = []
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env_cfg = ["-c", f"http.https://github.com/.extraheader=AUTHORIZATION: basic {basic}"]
    cmd = ["git", *env_cfg, "-c", f"user.name={settings.git_name}", "-c", f"user.email={settings.git_email}", *args]
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=180)
    if p.returncode:
        err = (p.stderr or p.stdout).replace(token, "***") if token else (p.stderr or p.stdout)
        raise GitError(f"git {args[0]}: {err.strip()[-300:]}")
    return p.stdout


def push_files(settings, repo: str, files: dict[str, bytes | Path], message: str, branch: str = "main") -> bool:
    """Copy files into a fresh clone, commit and push. Return False if nothing changed."""
    tmp = Path(tempfile.mkdtemp(prefix="radar-git-"))
    try:
        url = f"https://github.com/{repo}.git"
        _git(["clone", "--depth", "1", "--branch", branch, url, str(tmp / "r")], None, settings.git_token, settings)
        root = tmp / "r"
        for rel, content in files.items():
            dst = root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, Path):
                if content.is_dir():
                    shutil.copytree(content, dst, dirs_exist_ok=True)
                else:
                    shutil.copyfile(content, dst)
            else:
                dst.write_bytes(content)
        _git(["add", "-A", *files.keys()], root, settings.git_token, settings)
        if not _git(["status", "--porcelain"], root, settings.git_token, settings).strip():
            return False
        _git(["commit", "-m", message], root, settings.git_token, settings)
        _git(["push", "origin", f"HEAD:{branch}"], root, settings.git_token, settings)
        return True
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def publish_site(settings, data_json: str, stamp: str) -> tuple[bool, str]:
    """Update data.json of the public page. Return (published, problem)."""
    if not settings.git_token:
        return False, "GIT_TOKEN missing"
    try:
        changed = push_files(settings, settings.site_repo, {"data.json": data_json.encode("utf-8")},
                             f"Update deals ({stamp})")
        return changed, ""
    except (GitError, subprocess.TimeoutExpired) as e:
        log.error("publish: %s", e)
        return False, str(e)[:200]


def can_push(token: str, repo: str) -> tuple[bool, str]:
    """Does the token have write access to the repo? Asks GitHub for the push service, sends nothing."""
    import httpx
    if not token:
        return False, "GIT_TOKEN is empty"
    r = httpx.get(f"https://github.com/{repo}.git/info/refs", params={"service": "git-receive-pack"},
                  auth=("x-access-token", token), timeout=20)
    if r.status_code == 200:
        return True, f"write access to {repo}"
    return False, f"no write access to {repo} (HTTP {r.status_code}): give the token Contents read and write on it"
