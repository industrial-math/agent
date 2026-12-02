"""GitHub App authentication and a small REST client (standard library + PyJWT)."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import jwt

log = logging.getLogger(__name__)

API = "https://api.github.com"


class GitHubError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(f"GitHub API {status}: {message}")
        self.status = status


def request(method: str, path: str, token: str | None, body: dict | None = None, *, auth: str = "Bearer",
            ok404: bool = False):
    url = path if path.startswith("http") else API + path
    req = urllib.request.Request(url, method=method,
                                 data=json.dumps(body).encode() if body is not None else None)
    if token:   # no token: an unauthenticated request, for public data
        req.add_header("Authorization", f"{auth} {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "IMGAgent")
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
            return json.loads(data) if data else None
    except urllib.error.HTTPError as e:
        if ok404 and e.code == 404:
            return None
        raise GitHubError(e.code, f"{method} {path}: {e.read().decode(errors='replace')[:500]}") from None


class App:
    """The GitHub App: signs JWTs and hands out installation tokens."""

    def __init__(self, app_id: str, private_key: str):
        self.app_id = str(app_id)
        self.private_key = private_key
        self._lock = threading.Lock()
        self._slug: str | None = None
        self._bot_id: int | None = None

    def jwt(self) -> str:
        now = int(time.time())
        # iat 60 s in the past against clock drift; GitHub allows at most 10 minutes of validity.
        return jwt.encode({"iat": now - 60, "exp": now + 540, "iss": self.app_id},
                          self.private_key, algorithm="RS256")

    def installation_token(self, installation_id: int, repository: str | None = None) -> str:
        """A token for one installation, limited to one repository (name without owner) if given."""
        body = {"repositories": [repository]} if repository else {}
        r = request("POST", f"/app/installations/{installation_id}/access_tokens", self.jwt(), body)
        return r["token"]

    def identity(self, token: str | None = None) -> tuple[str, int]:
        """The app's slug (e.g. "img-agent") and the numeric id of its bot user, for commits as <slug>[bot].

        /app takes the app's JWT; /users/... doesn't (401 Bad credentials), so the bot user is looked up
        with an installation token if one is given, else without authentication (it is public).
        """
        with self._lock:
            if self._slug is None:
                self._slug = request("GET", "/app", self.jwt())["slug"]
            if self._bot_id is None:
                self._bot_id = request("GET", f"/users/{self._slug}%5Bbot%5D", token)["id"]
            return self._slug, self._bot_id


class GitError(RuntimeError):
    """A git command failed. The message has git's own error output and never the token."""

    def __init__(self, args: list[str], returncode: int, stderr: str):
        what = redact(" ".join(args))
        detail = stderr.strip() or "(no output)"
        super().__init__(f"git {what} exited with {returncode}: {detail}")
        self.returncode, self.stderr = returncode, stderr


class MissingBranch(GitError):
    """The branch to clone isn't there, usually because the repository is still empty."""

    def __init__(self, args: list[str], returncode: int, stderr: str, branch: str):
        super().__init__(args, returncode, stderr)
        self.branch = branch


TOKEN_RE = re.compile(r"\bgh[opsur]_[A-Za-z0-9_.\-]+|(?<=x-access-token:)[^@\s'\"]+|(?i:(?<=basic )[A-Za-z0-9+/=]{20,})")


def redact(text: str) -> str:
    """Text with GitHub tokens (and Basic credentials made from them) replaced by ***."""
    return TOKEN_RE.sub("***", text)


class RedactingFilter(logging.Filter):
    """Keeps tokens out of the log, tracebacks included, whatever put them there."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        clean, exc = redact(message), redact(record.exc_text) if record.exc_text else record.exc_text
        if clean != message:
            record.msg, record.args = clean, None
        record.exc_text = exc
        return True


def _auth_header(token: str) -> str:
    """The header git sends to github.com: the token stays out of URLs, argv and git's own messages."""
    return "AUTHORIZATION: basic " + base64.b64encode(f"x-access-token:{token}".encode()).decode()


HEADER_KEY = "http.https://github.com/.extraheader"


def git(*args: str, token: str | None = None) -> subprocess.CompletedProcess:
    """Run git; a token is passed through the environment (GIT_CONFIG_*), never on the command line.
    Raises GitError with git's stderr when it fails."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}   # a rejected token fails instead of waiting for a password
    if token:
        env |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": HEADER_KEY, "GIT_CONFIG_VALUE_0": _auth_header(token)}
    r = subprocess.run(["git", *args], capture_output=True, text=True, env=env)
    if r.returncode:
        raise GitError(list(args), r.returncode, redact(r.stderr))
    return r


def clone(repo: str, token: str, dest: Path, *, ref: str | None = None, depth: int | None = None,
          sparse: list[str] | None = None) -> None:
    """Clone github.com/<repo> into dest; the clone keeps the token (as an http.extraheader in its own
    .git/config, not in the remote URL) so the scripts can push."""
    cmd = ["clone", "-q"]
    if ref:
        cmd += ["--branch", ref]
    if depth:
        cmd += ["--depth", str(depth)]
    if sparse is not None:
        cmd += ["--filter=blob:none", "--sparse"]
    try:
        git(*cmd, f"https://github.com/{repo}.git", str(dest), token=token)
    except GitError as e:
        if ref and "not found in upstream" in e.stderr:
            raise MissingBranch(cmd, e.returncode, e.stderr, ref) from None
        raise
    set_token(dest, repo, token)
    if sparse:
        git("-C", str(dest), "sparse-checkout", "set", "--no-cone", *sparse)


def set_token(dest: Path, repo: str, token: str) -> None:
    """Swap a fresh token into the clone (installation tokens last an hour; the docs writer can take long)."""
    git("-C", str(dest), "config", HEADER_KEY, _auth_header(token))
