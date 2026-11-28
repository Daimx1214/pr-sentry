"""GitHub REST access via httpx (F5, F6, F19, F20, F21).

Only the endpoints PR Sentry needs. Reads retry with backoff on 429/5xx and
timeouts (Trap T7). Writes are single-attempt and idempotent by design
(comment upsert by hidden marker, label set reconciliation).
The token comes from the environment only and is never logged.
"""
from __future__ import annotations

import re
import time

import httpx

from ..errors import FetchFailed
from ..netutil import sanitize_proxy_env

API = "https://api.github.com"
ISSUE_REF = re.compile(r"(?i)\b(?:fix(?:e[sd])?|close[sd]?|resolve[sd]?)\s+#(\d+)")


class GitHub:
    def __init__(self, token: str, repo: str, timeout: float = 30.0):
        sanitize_proxy_env()
        self.repo = repo
        self._client = httpx.Client(
            base_url=API,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "pr-sentry/1.0",
            },
            timeout=timeout,
        )

    # -- low-level with retry-on-read ------------------------------------
    def _get(self, path: str, accept: str | None = None, raw: bool = False):
        headers = {"Accept": accept} if accept else None
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                resp = self._client.get(path, headers=headers)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                if resp.status_code == 404:
                    return None
                resp.raise_for_status()
                return resp.text if raw else resp.json()
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                if attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                raise FetchFailed(f"GET {path} failed after retries: {exc}") from exc
        raise FetchFailed(f"GET {path} failed: {last_exc}")

    # -- reads (F5, F6) ----------------------------------------------------
    def list_open_prs(self) -> list[dict]:
        return self._get(f"/repos/{self.repo}/pulls?state=open&per_page=50") or []

    def get_pr(self, number: int) -> dict:
        data = self._get(f"/repos/{self.repo}/pulls/{number}")
        if data is None:
            raise FetchFailed(f"PR #{number} not found in {self.repo}")
        return data

    def get_diff(self, number: int) -> str:
        return self._get(f"/repos/{self.repo}/pulls/{number}",
                         accept="application/vnd.github.diff", raw=True) or ""

    def get_files(self, number: int) -> list[dict]:
        return self._get(f"/repos/{self.repo}/pulls/{number}/files?per_page=100") or []

    def get_commits(self, number: int) -> list[dict]:
        return self._get(f"/repos/{self.repo}/pulls/{number}/commits?per_page=100") or []

    def get_issue(self, number: int) -> dict | None:
        """F6 — a 404 issue is noted, never fatal (Trap T8)."""
        return self._get(f"/repos/{self.repo}/issues/{number}")

    def get_head_sha(self, number: int) -> str:
        pr = self.get_pr(number)
        return pr["head"]["sha"]

    def get_tarball(self, sha: str) -> bytes:
        resp = self._client.get(f"/repos/{self.repo}/tarball/{sha}",
                                follow_redirects=True)
        resp.raise_for_status()
        return resp.content

    def find_marker_comment(self, number: int, marker_prefix: str) -> dict | None:
        comments = self._get(f"/repos/{self.repo}/issues/{number}/comments?per_page=100") or []
        for c in comments:
            if marker_prefix in (c.get("body") or ""):
                return c
        return None

    def list_labels(self) -> list[str]:
        labels = self._get(f"/repos/{self.repo}/labels?per_page=100") or []
        return [lb["name"] for lb in labels]

    # -- writes (allowlist only; the Gate enforces this) -------------------
    def post_comment(self, number: int, body: str) -> dict:
        resp = self._client.post(f"/repos/{self.repo}/issues/{number}/comments",
                                 json={"body": body})
        resp.raise_for_status()
        return resp.json()

    def patch_comment(self, comment_id: int, body: str) -> dict:
        resp = self._client.patch(f"/repos/{self.repo}/issues/comments/{comment_id}",
                                  json={"body": body})
        resp.raise_for_status()
        return resp.json()

    def create_label(self, name: str, color: str, description: str = "") -> None:
        resp = self._client.post(f"/repos/{self.repo}/labels",
                                 json={"name": name, "color": color,
                                       "description": description})
        if resp.status_code not in (201, 422):  # 422 = already exists
            resp.raise_for_status()

    def add_label(self, number: int, name: str) -> None:
        resp = self._client.post(f"/repos/{self.repo}/issues/{number}/labels",
                                 json={"labels": [name]})
        resp.raise_for_status()

    def remove_label(self, number: int, name: str) -> None:
        resp = self._client.delete(
            f"/repos/{self.repo}/issues/{number}/labels/{name}")
        if resp.status_code not in (200, 404):
            resp.raise_for_status()

    def post_status(self, sha: str, state: str, context: str,
                    description: str) -> dict:
        """F21 — commit status on a head SHA (allowlisted 'status' action)."""
        resp = self._client.post(f"/repos/{self.repo}/statuses/{sha}",
                                 json={"state": state, "context": context,
                                       "description": description})
        resp.raise_for_status()
        return resp.json()


def parse_issue_refs(body: str) -> list[int]:
    return [int(n) for n in ISSUE_REF.findall(body or "")]
