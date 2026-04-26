#!/usr/bin/env python3
"""Core logic for the MarkEdit plugin manager (shared by CLI and TUI)."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TypedDict, cast
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

# ---------------------------------------------------------------------------
# typed data structures
# ---------------------------------------------------------------------------


class _PluginRequired(TypedDict):
    repo: str
    file: str


class PluginConfig(_PluginRequired, total=False):
    release: bool


class LockEntry(TypedDict):
    file: str
    version: str
    sha256: str
    installed_at: str


class PluginsConfig(TypedDict):
    plugins: list[PluginConfig]


class GitHubRepo(TypedDict):
    name: str
    description: str


# ---------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------

_DEFAULT_SCRIPTS_DIR = Path.home() / "Library/Containers/app.cyan.markedit/Data/Documents/scripts"
SCRIPTS_DIR = Path(os.environ.get("MARKEDIT_SCRIPTS_DIR", _DEFAULT_SCRIPTS_DIR))
CONFIG_FILE = SCRIPTS_DIR / "plugins.json"
LOCK_FILE = SCRIPTS_DIR / "plugins.lock.json"
CACHE_FILE = SCRIPTS_DIR / ".plugins-cache.json"
CACHE_TTL_SECONDS = 3600

GITHUB_API = "https://api.github.com"
GITHUB_RAW = "https://raw.githubusercontent.com"
GITHUB_ORG = "MarkEdit-app"

HTTP_NOT_FOUND = 404

NON_PLUGIN_REPOS = {
    "MarkEdit",
    "MarkEdit-api",
    "MarkEdit-vite",
    "MarkEdit-theming",
    "MarkEdit-skill",
}


def _fail(msg: str) -> SystemExit:
    return SystemExit(msg)


# ---------------------------------------------------------------------------
# http helpers
# ---------------------------------------------------------------------------


def fetch_bytes(url: str, *, accept: str = "application/json") -> bytes:
    request = Request(
        url,
        headers={"Accept": accept, "User-Agent": "markedit-plugins/1.0"},
    )
    try:
        with urlopen(request, timeout=30) as response:
            data: bytes = response.read()
            return data
    except HTTPError as exc:
        if exc.code == HTTP_NOT_FOUND:
            raise _fail(f"  ✗ not found: {url}") from exc
        raise _fail(f"  ✗ HTTP {exc.code}: {url}") from exc
    except URLError as exc:
        raise _fail(f"  ✗ network error: {exc.reason}") from exc


def fetch_json(url: str) -> Any:
    return json.loads(fetch_bytes(url))


# ---------------------------------------------------------------------------
# config and lock file helpers
# ---------------------------------------------------------------------------


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def load_config() -> PluginsConfig:
    if not CONFIG_FILE.exists():
        empty: PluginsConfig = {"plugins": []}
        save_config(empty)
        return empty
    return cast("PluginsConfig", json.loads(CONFIG_FILE.read_text()))


def save_config(config: PluginsConfig) -> None:
    CONFIG_FILE.write_text(json.dumps(config, indent=2) + "\n")


def load_lock() -> dict[str, LockEntry]:
    if LOCK_FILE.exists():
        return cast("dict[str, LockEntry]", json.loads(LOCK_FILE.read_text()))
    return {}


def save_lock(lock: dict[str, LockEntry]) -> None:
    LOCK_FILE.write_text(json.dumps(lock, indent=2) + "\n")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def make_lock_entry(filename: str, version: str, data: bytes) -> LockEntry:
    return LockEntry(
        file=filename,
        version=version,
        sha256=content_hash(data),
        installed_at=now_iso(),
    )


# ---------------------------------------------------------------------------
# plugin metadata helpers
# ---------------------------------------------------------------------------


def plugin_filename(plugin: PluginConfig) -> str:
    return plugin["file"].rsplit("/", maxsplit=1)[-1]


def install_dir(plugin: PluginConfig) -> Path:  # noqa: ARG001
    return SCRIPTS_DIR


def normalize_repo(repo: str) -> str:
    if "/" in repo:
        repo = repo.rsplit("/", maxsplit=1)[-1]
    if not repo.lower().startswith("markedit-"):
        repo = f"MarkEdit-{repo}"
    return f"{GITHUB_ORG}/{repo}"


def short_name(repo: str) -> str:
    name = repo.rsplit("/", maxsplit=1)[-1]
    if name.lower().startswith("markedit-"):
        name = name[len("markedit-"):]
    return name


def find_plugin(plugins: list[PluginConfig], repo: str) -> PluginConfig | None:
    lower = repo.lower()
    return next((p for p in plugins if p["repo"].lower() == lower), None)


# ---------------------------------------------------------------------------
# github org discovery
# ---------------------------------------------------------------------------


def fetch_org_repos() -> list[GitHubRepo]:
    if CACHE_FILE.exists():
        with contextlib.suppress(json.JSONDecodeError, KeyError, ValueError):
            cache = json.loads(CACHE_FILE.read_text())
            fetched_at = datetime.fromisoformat(cache["fetched_at"])
            age = (datetime.now(timezone.utc) - fetched_at).total_seconds()
            if age < CACHE_TTL_SECONDS:
                return cast("list[GitHubRepo]", cache["repos"])

    repos: list[GitHubRepo] = fetch_json(
        f"{GITHUB_API}/orgs/{GITHUB_ORG}/repos?per_page=100",
    )
    plugins = [repo for repo in repos if repo["name"] not in NON_PLUGIN_REPOS]
    result = sorted(plugins, key=lambda repo: repo["name"])

    with contextlib.suppress(OSError):
        CACHE_FILE.write_text(
            json.dumps({"fetched_at": now_iso(), "repos": result}, indent=2) + "\n",
        )

    return result


# ---------------------------------------------------------------------------
# resolution: download the latest build artifact for a plugin
# ---------------------------------------------------------------------------


def resolve_from_release(plugin: PluginConfig) -> tuple[bytes, str]:
    repo = plugin["repo"]
    release = fetch_json(f"{GITHUB_API}/repos/{repo}/releases/latest")
    tag = release.get("tag_name", "unknown")
    assets = release.get("assets", [])

    js_assets = [a for a in assets if a["name"].endswith(".js")]
    if js_assets:
        data = fetch_bytes(js_assets[0]["browser_download_url"], accept="application/octet-stream")
        return data, tag

    zip_assets = [a for a in assets if a["name"].endswith(".zip")]
    if not zip_assets:
        raise _fail(f"  ✗ no .js or .zip asset in release {tag} for {repo}")

    zip_data = fetch_bytes(zip_assets[0]["browser_download_url"], accept="application/octet-stream")
    with zipfile.ZipFile(io.BytesIO(zip_data)) as archive:
        target_name = plugin_filename(plugin)
        js_entries = [n for n in archive.namelist() if n.endswith(".js")]
        matched = next((n for n in js_entries if n.endswith(target_name)), js_entries[0] if js_entries else None)
        if matched is None:
            raise _fail(f"  ✗ no .js file found in zip for {repo}")
        data = archive.read(matched)

    return data, tag


def resolve_from_raw(plugin: PluginConfig) -> tuple[bytes, str]:
    repo = plugin["repo"]
    file_path = plugin["file"]

    commits = fetch_json(f"{GITHUB_API}/repos/{repo}/commits?path={file_path}&per_page=1")
    commit_sha = commits[0]["sha"][:12] if commits else "unknown"

    repo_info = fetch_json(f"{GITHUB_API}/repos/{repo}")
    default_branch = repo_info.get("default_branch", "main")

    data = fetch_bytes(f"{GITHUB_RAW}/{repo}/{default_branch}/{file_path}", accept="application/octet-stream")
    return data, commit_sha


def resolve_plugin(plugin: PluginConfig) -> tuple[bytes, str]:
    if plugin.get("release"):
        return resolve_from_release(plugin)
    return resolve_from_raw(plugin)


# ---------------------------------------------------------------------------
# auto-detection for new plugins
# ---------------------------------------------------------------------------


def auto_detect_plugin(repo: str) -> PluginConfig:
    plugin: PluginConfig = {"repo": repo, "file": ""}

    with contextlib.suppress(SystemExit):
        release = fetch_json(f"{GITHUB_API}/repos/{repo}/releases/latest")
        assets = release.get("assets", [])
        if assets:
            plugin["release"] = True
            js_assets = [a for a in assets if a["name"].endswith(".js")]
            if js_assets:
                plugin["file"] = f"dist/{js_assets[0]['name']}"
            else:
                zip_assets = [a for a in assets if a["name"].endswith(".zip")]
                if zip_assets:
                    repo_name = repo.rsplit("/", maxsplit=1)[-1].lower()
                    plugin["file"] = f"dist/{repo_name}.js"
            return plugin

    with contextlib.suppress(SystemExit):
        contents = fetch_json(f"{GITHUB_API}/repos/{repo}/contents/dist")
        installable = [e for e in contents if e["name"].endswith((".js", ".css"))]
        if installable:
            plugin["file"] = f"dist/{installable[0]['name']}"
            return plugin

    raise _fail(f"  ✗ could not auto-detect plugin file for {repo}")


# ---------------------------------------------------------------------------
# shared install logic
# ---------------------------------------------------------------------------


def install_plugin_file(plugin: PluginConfig, data: bytes) -> Path:
    target_dir = install_dir(plugin)
    target_dir.mkdir(parents=True, exist_ok=True)
    save_path = target_dir / plugin_filename(plugin)
    save_path.write_bytes(data)
    return save_path
