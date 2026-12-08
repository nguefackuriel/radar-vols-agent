"""Publication par git (jeton GitHub à portée limitée, jamais affiché ni écrit sur disque).

- mode réel : remplace data.json dans le dépôt de la page publique ;
- rapports du mode ombre : ajoute reports/ dans le dépôt de l'agent.
Les commits sont signés au nom d'Uriel et ne mentionnent aucun outil.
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
        raise GitError(f"git {args[0]} : {err.strip()[-300:]}")
    return p.stdout


def push_files(settings, repo: str, files: dict[str, bytes | Path], message: str, branch: str = "main") -> bool:
    """Copie des fichiers dans un clone frais, commit et push. Renvoie False si rien n'a changé."""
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
    """Met à jour data.json de la page publique. Renvoie (publié, problème)."""
    if not settings.git_token:
        return False, "GIT_TOKEN absent"
    try:
        changed = push_files(settings, settings.site_repo, {"data.json": data_json.encode("utf-8")},
                             f"Met à jour les aubaines ({stamp})")
        return changed, ""
    except (GitError, subprocess.TimeoutExpired) as e:
        log.error("publication : %s", e)
        return False, str(e)[:200]
