#!/usr/bin/env python3
"""Textual TUI for the MarkEdit plugin manager."""

from __future__ import annotations

from typing import Any

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import DataTable, Footer, Header, Input, RichLog
from textual import work

from plugins_core import (
    GITHUB_ORG,
    GitHubRepo,
    LockEntry,
    PluginConfig,
    auto_detect_plugin,
    content_hash,
    fetch_org_repos,
    find_plugin,
    install_dir,
    install_plugin_file,
    load_config,
    load_lock,
    make_lock_entry,
    plugin_filename,
    resolve_plugin,
    save_config,
    save_lock,
    short_name,
)

_COL_MARKER = "marker"
_COL_NAME = "name"
_COL_DESC = "desc"
_COL_VERSION = "ver"
_COL_STATUS = "status"


def _clean_desc(desc: str) -> str:
    for suffix in (" for MarkEdit.", " for MarkEdit"):
        desc = desc.removesuffix(suffix)
    return desc.rstrip(".")


class PluginManagerApp(App[None]):
    """MarkEdit plugin manager TUI."""

    TITLE = "MarkEdit Plugin Manager"

    CSS = """
    Screen { layout: vertical; }

    #filter {
        height: 3;
        margin: 1 1 0 1;
    }

    #table {
        height: 1fr;
        margin: 0 1;
    }

    #log {
        height: 10;
        margin: 0 1 1 1;
        border: solid $primary-darken-2;
        padding: 0 1;
    }
    """

    BINDINGS = [
        Binding("i", "install", "Install"),
        Binding("u", "update", "Update"),
        Binding("U", "update_all", "Update All"),
        Binding("d", "remove", "Remove"),
        Binding("r", "refresh", "Refresh status"),
        Binding("/", "focus_filter", "Filter"),
        Binding("escape", "escape", "Clear/back", show=False),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._config = load_config()
        self._lock = load_lock()
        self._all_repos: list[GitHubRepo] = []
        self._filter = ""
        self._status_cache: dict[str, str] = {}

    # ── layout ────────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Vertical():
            yield Input(placeholder="Filter by name or description  (press /)", id="filter")
            yield DataTable(id="table", cursor_type="row", zebra_stripes=True)
            yield RichLog(id="log", max_lines=200, markup=True, highlight=True)
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#table", DataTable)
        table.add_column("", key=_COL_MARKER, width=2)
        table.add_column("Plugin", key=_COL_NAME, width=22)
        table.add_column("Description", key=_COL_DESC)
        table.add_column("Version", key=_COL_VERSION, width=14)
        table.add_column("Update status", key=_COL_STATUS, width=26)
        self._populate_from_config()
        self._fetch_repos()
        table.focus()

    # ── logging ───────────────────────────────────────────────────────────────

    def _log(self, msg: str) -> None:
        self.query_one("#log", RichLog).write(msg)

    # ── table helpers ─────────────────────────────────────────────────────────

    def _populate_from_config(self) -> None:
        """Populate with installed plugins immediately (before org repos arrive)."""
        table = self.query_one("#table", DataTable)
        table.clear()
        query = self._filter.strip().lower()

        for plugin in self._config["plugins"]:
            repo = plugin["repo"]
            name = short_name(repo)
            if query and query not in name.lower():
                continue
            lock_entry = self._lock.get(repo)
            version = lock_entry["version"][:14] if lock_entry else "—"
            on_disk = (install_dir(plugin) / plugin_filename(plugin)).exists()

            if not on_disk:
                marker: Text = Text("✗", style="bold red")
                upd = "not on disk"
            elif lock_entry is None:
                marker = Text("?", style="yellow")
                upd = "untracked"
            else:
                marker = Text("●", style="green")
                upd = self._status_cache.get(repo, "—")

            table.add_row(marker, name, "loading…", version, upd, key=repo)

    def _rebuild_table(self) -> None:
        """Rebuild from all org repos + config, applying the current filter."""
        table = self.query_one("#table", DataTable)
        table.clear()
        query = self._filter.strip().lower()
        installed_map = {p["repo"].lower(): p for p in self._config["plugins"]}
        shown: set[str] = set()

        for repo_info in self._all_repos:
            full = f"{GITHUB_ORG}/{repo_info['name']}"
            name = short_name(full)
            desc = _clean_desc(repo_info.get("description") or "—")

            if query and query not in name.lower() and query not in desc.lower():
                continue

            shown.add(full.lower())
            plugin = installed_map.get(full.lower())
            lock_entry = self._lock.get(full) if plugin else None

            if plugin:
                version = lock_entry["version"][:14] if lock_entry else "—"
                marker = Text("●", style="green")
                upd = self._status_cache.get(full, "—")
            else:
                version = "—"
                marker = Text("○", style="dim")
                upd = "not installed"

            table.add_row(marker, name, desc, version, upd, key=full)

        # also show any installed plugins not found in the org (forks / custom)
        for plugin in self._config["plugins"]:
            repo = plugin["repo"]
            if repo.lower() in shown:
                continue
            name = short_name(repo)
            if query and query not in name.lower():
                continue
            lock_entry = self._lock.get(repo)
            version = lock_entry["version"][:14] if lock_entry else "—"
            upd = self._status_cache.get(repo, "—")
            table.add_row(Text("●", style="green"), name, "custom repo", version, upd, key=repo)

    def _update_row(self, repo: str, marker: Text, version: str, status: str) -> None:
        table = self.query_one("#table", DataTable)
        try:
            table.update_cell(repo, _COL_MARKER, marker)
            table.update_cell(repo, _COL_VERSION, version[:14])
            table.update_cell(repo, _COL_STATUS, status)
        except Exception:
            pass

    def _update_cell(self, repo: str, col: str, value: Any) -> None:
        try:
            self.query_one("#table", DataTable).update_cell(repo, col, value)
        except Exception:
            pass

    def _cursor_repo(self) -> str | None:
        table = self.query_one("#table", DataTable)
        if table.row_count == 0:
            return None
        try:
            row_key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key
            return str(row_key.value) if row_key.value is not None else None
        except Exception:
            return None

    def _is_installed(self, repo: str) -> bool:
        return find_plugin(self._config["plugins"], repo) is not None

    # ── workers ───────────────────────────────────────────────────────────────

    @work(thread=True)
    def _fetch_repos(self) -> None:
        self.call_from_thread(self._log, "[dim]Fetching plugin list from GitHub…[/dim]")
        try:
            repos = fetch_org_repos()
            self.call_from_thread(self._on_repos_loaded, repos)
        except SystemExit as exc:
            self.call_from_thread(self._log, f"[red]Could not fetch repos: {exc}[/red]")

    def _on_repos_loaded(self, repos: list[GitHubRepo]) -> None:
        self._all_repos = repos
        self._rebuild_table()
        self._log(f"[dim]Loaded {len(repos)} plugins[/dim]")

    @work(thread=True)
    def _worker_add(self, repo: str) -> None:
        name = short_name(repo)
        self.call_from_thread(self._log, f"[dim]Detecting {name}…[/dim]")
        try:
            plugin = auto_detect_plugin(repo)
            self.call_from_thread(self._log, f"[dim]  file: {plugin['file']}[/dim]")
            self.call_from_thread(self._log, f"[dim]Installing {name}…[/dim]")
            data, version = resolve_plugin(plugin)
            install_plugin_file(plugin, data)
            filename = plugin_filename(plugin)
            entry = make_lock_entry(filename, version, data)
            self.call_from_thread(self._finish_install, plugin, entry, version)
        except SystemExit as exc:
            self.call_from_thread(self._log, f"[red]✗ {name}: {exc}[/red]")

    def _finish_install(self, plugin: PluginConfig, entry: LockEntry, version: str) -> None:
        repo = plugin["repo"]
        name = short_name(repo)
        if find_plugin(self._config["plugins"], repo) is None:
            self._config["plugins"].append(plugin)
            save_config(self._config)
        self._lock[repo] = entry
        save_lock(self._lock)
        self._log(f"[green]✓ {name} ({version})[/green]")
        self._update_row(repo, Text("●", style="green"), version, "✓ up to date")

    @work(thread=True)
    def _worker_update(self, plugin: PluginConfig) -> None:
        repo = plugin["repo"]
        name = short_name(repo)
        old_ver = self._lock.get(repo, {}).get("version", "?")  # type: ignore[arg-type]
        self.call_from_thread(self._log, f"[dim]Checking {name}…[/dim]")
        try:
            data, version = resolve_plugin(plugin)
            old_entry = self._lock.get(repo)
            if old_entry and old_entry["sha256"] == content_hash(data):
                self.call_from_thread(self._log, f"[dim]{name}: already up to date ({version})[/dim]")
                self.call_from_thread(self._update_cell, repo, _COL_STATUS, "✓ up to date")
                return
            install_plugin_file(plugin, data)
            filename = plugin_filename(plugin)
            entry = make_lock_entry(filename, version, data)
            self.call_from_thread(self._finish_update, repo, entry, old_ver, version)
        except SystemExit as exc:
            self.call_from_thread(self._log, f"[red]✗ {name}: {exc}[/red]")

    def _finish_update(self, repo: str, entry: LockEntry, old_ver: str, new_ver: str) -> None:
        self._lock[repo] = entry
        save_lock(self._lock)
        self._log(f"[green]↑ {short_name(repo)}: {old_ver} → {new_ver}[/green]")
        self._update_row(repo, Text("●", style="green"), new_ver, "✓ up to date")

    @work(thread=True)
    def _worker_check_status(self, plugins: list[PluginConfig]) -> None:
        for plugin in plugins:
            repo = plugin["repo"]
            old_entry = self._lock.get(repo)
            try:
                data, version = resolve_plugin(plugin)
                if old_entry and old_entry["sha256"] == content_hash(data):
                    status = "✓ up to date"
                    styled = f"[green]{status}[/green]"
                else:
                    status = f"↑ update ({version})"
                    styled = f"[yellow]{status}[/yellow]"
            except SystemExit:
                status = "? check failed"
                styled = f"[dim]{status}[/dim]"
            self._status_cache[repo] = status
            self.call_from_thread(self._update_cell, repo, _COL_STATUS, styled)

    # ── actions ───────────────────────────────────────────────────────────────

    def action_install(self) -> None:
        repo = self._cursor_repo()
        if not repo:
            return
        if self._is_installed(repo):
            self._log(f"[yellow]{short_name(repo)} already installed — press u to update[/yellow]")
            return
        self._worker_add(repo)

    def action_update(self) -> None:
        repo = self._cursor_repo()
        if not repo:
            return
        plugin = find_plugin(self._config["plugins"], repo)
        if plugin is None:
            self._log(f"[yellow]{short_name(repo)} not installed — press i to install[/yellow]")
            return
        self._worker_update(plugin)

    def action_update_all(self) -> None:
        plugins = self._config["plugins"]
        if not plugins:
            self._log("[yellow]No plugins installed[/yellow]")
            return
        self._log(f"[dim]Updating {len(plugins)} plugin(s)…[/dim]")
        for p in plugins:
            self._worker_update(p)

    def action_remove(self) -> None:
        repo = self._cursor_repo()
        if not repo:
            return
        plugin = find_plugin(self._config["plugins"], repo)
        if plugin is None:
            self._log(f"[yellow]{short_name(repo)} is not installed[/yellow]")
            return

        filename = plugin_filename(plugin)
        file_path = install_dir(plugin) / filename

        self._config["plugins"] = [p for p in self._config["plugins"] if p["repo"] != repo]
        save_config(self._config)
        self._lock.pop(repo, None)
        save_lock(self._lock)

        deleted = f" (deleted {filename})" if file_path.exists() else ""
        if file_path.exists():
            file_path.unlink()
        self._log(f"[green]✓ removed {short_name(repo)}{deleted}[/green]")
        self._update_row(repo, Text("○", style="dim"), "—", "not installed")

    def action_refresh(self) -> None:
        repo = self._cursor_repo()
        if repo:
            plugin = find_plugin(self._config["plugins"], repo)
            if plugin:
                self._worker_check_status([plugin])
                return
        plugins = self._config["plugins"]
        if plugins:
            self._log(f"[dim]Checking {len(plugins)} plugin(s)…[/dim]")
            self._worker_check_status(plugins)

    def action_focus_filter(self) -> None:
        self.query_one("#filter", Input).focus()

    def action_escape(self) -> None:
        inp = self.query_one("#filter", Input)
        if inp.value:
            inp.value = ""
            self._filter = ""
            if self._all_repos:
                self._rebuild_table()
            else:
                self._populate_from_config()
        self.query_one("#table", DataTable).focus()

    # ── events ────────────────────────────────────────────────────────────────

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "filter":
            self._filter = event.value
            if self._all_repos:
                self._rebuild_table()
            else:
                self._populate_from_config()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "filter":
            self.query_one("#table", DataTable).focus()


def main() -> None:
    PluginManagerApp().run()


if __name__ == "__main__":
    main()
