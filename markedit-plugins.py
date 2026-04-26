#!/usr/bin/env python3
"""MarkEdit plugin manager.

A standalone CLI tool to install, update, and manage MarkEdit editor plugins.
Plugins are JavaScript files loaded from the MarkEdit scripts/ and styles/ directories.

Usage:
    markedit-plugins add <repo>         Add and install a new plugin
    markedit-plugins install            Install all plugins from plugins.json
    markedit-plugins list               List available plugins from GitHub org
    markedit-plugins remove <repo>      Remove a plugin
    markedit-plugins search [query]     Search/browse plugins and install interactively
    markedit-plugins status             Show installed plugins and update availability
    markedit-plugins tui                Open the interactive TUI
    markedit-plugins update [repo]      Update all (or one) plugin to latest
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import Any

from plugins_core import (
    GITHUB_ORG,
    GitHubRepo,
    _fail,
    auto_detect_plugin,
    content_hash,
    fetch_org_repos,
    find_plugin,
    install_dir,
    install_plugin_file,
    load_config,
    load_lock,
    make_lock_entry,
    normalize_repo,
    plugin_filename,
    resolve_plugin,
    save_config,
    save_lock,
    short_name,
    SCRIPTS_DIR,
)

# ---------------------------------------------------------------------------
# cli scaffolding
# ---------------------------------------------------------------------------

parser = argparse.ArgumentParser(
    prog="markedit-plugins",
    description="Manage MarkEdit editor plugins.",
)
subparsers = parser.add_subparsers(dest="command")

_CommandFunc = Callable[[argparse.Namespace], None]


def subcommand(
    args: list[tuple[list[str], dict[str, Any]]] | None = None,
    *,
    help_text: str | None = None,
    parent: argparse._SubParsersAction[argparse.ArgumentParser] = subparsers,
    name: str | None = None,
) -> Callable[[_CommandFunc], _CommandFunc]:
    def decorator(func: _CommandFunc) -> _CommandFunc:
        cmd_name = name or func.__name__
        sub = parent.add_parser(cmd_name, help=help_text, description=func.__doc__)
        for arg_names, arg_kwargs in args or []:
            sub.add_argument(*arg_names, **arg_kwargs)
        sub.set_defaults(func=func)
        return func
    return decorator


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------


@subcommand(help_text="install all plugins from plugins.json")
def install(_args: argparse.Namespace) -> None:
    """Install all plugins listed in plugins.json."""
    config = load_config()
    lock = load_lock()
    plugins = config["plugins"]

    if not plugins:
        print("no plugins configured in plugins.json")
        return

    print(f"installing {len(plugins)} plugin(s)...\n")

    for plugin in plugins:
        repo = plugin["repo"]
        filename = plugin_filename(plugin)
        print(f"  {short_name(repo)}")

        data, version = resolve_plugin(plugin)
        install_plugin_file(plugin, data)

        lock[repo] = make_lock_entry(filename, version, data)
        print(f"    ✓ {filename} ({version})")

    save_lock(lock)
    print(f"\n✓ {len(plugins)} plugin(s) installed")


@subcommand(
    args=[(["repo"], {"nargs": "?", "help": "specific plugin to update (optional)"})],
    help_text="update plugins to latest versions",
)
def update(args: argparse.Namespace) -> None:
    """Update plugins to their latest versions."""
    config = load_config()
    lock = load_lock()
    plugins = config["plugins"]

    if args.repo:
        target_repo = normalize_repo(args.repo)
        match = find_plugin(plugins, target_repo)
        if match is None:
            raise _fail(f"error: {short_name(target_repo)} not found in plugins.json")
        plugins = [match]

    if not plugins:
        print("no plugins to update")
        return

    updated_count = 0
    skipped_count = 0
    print(f"checking {len(plugins)} plugin(s) for updates...\n")

    for plugin in plugins:
        repo = plugin["repo"]
        filename = plugin_filename(plugin)
        print(f"  {short_name(repo)}")

        data, version = resolve_plugin(plugin)
        new_hash = content_hash(data)
        old_entry = lock.get(repo)

        if old_entry is not None and old_entry["sha256"] == new_hash:
            print(f"    ✓ already up to date ({version})")
            skipped_count += 1
            continue

        install_plugin_file(plugin, data)
        old_version = old_entry["version"] if old_entry is not None else "unknown"
        lock[repo] = make_lock_entry(filename, version, data)
        print(f"    ↑ updated {old_version} → {version}")
        updated_count += 1

    save_lock(lock)
    print(f"\n✓ {updated_count} updated, {skipped_count} already current")


@subcommand(
    args=[(["repo"], {"help": "GitHub repo (e.g. vim, MarkEdit-vim, or MarkEdit-app/MarkEdit-vim)"})],
    help_text="add and install a new plugin",
)
def add(args: argparse.Namespace) -> None:
    """Add a new plugin and install it."""
    repo = normalize_repo(args.repo)
    name = short_name(repo)

    config = load_config()
    plugins = config["plugins"]

    if find_plugin(plugins, repo) is not None:
        raise _fail(f"error: {name} is already in plugins.json")

    print(f"detecting plugin: {name}...")
    plugin = auto_detect_plugin(repo)
    filename = plugin_filename(plugin)
    print(f"  file: {plugin['file']}")
    print(f"  source: {'GitHub Releases' if plugin.get('release') else 'raw file from default branch'}")

    print(f"\ninstalling {filename}...")
    data, version = resolve_plugin(plugin)
    install_plugin_file(plugin, data)

    plugins.append(plugin)
    config["plugins"] = plugins
    save_config(config)

    lock = load_lock()
    lock[repo] = make_lock_entry(filename, version, data)
    save_lock(lock)

    print(f"✓ added {name} ({version})")


@subcommand(
    args=[(["repo"], {"help": "GitHub repo to remove"})],
    help_text="remove a plugin",
)
def remove(args: argparse.Namespace) -> None:
    """Remove a plugin from config and delete its file."""
    repo = normalize_repo(args.repo)
    name = short_name(repo)

    config = load_config()
    plugins = config["plugins"]
    lock = load_lock()

    plugin = find_plugin(plugins, repo)
    if plugin is None:
        raise _fail(f"error: {name} not found in plugins.json")

    filename = plugin_filename(plugin)
    file_path = install_dir(plugin) / filename
    canonical = plugin["repo"]

    config["plugins"] = [p for p in plugins if p["repo"] != canonical]
    save_config(config)
    lock.pop(canonical, None)
    save_lock(lock)

    if file_path.exists():
        file_path.unlink()
        print(f"✓ removed {name} (deleted {filename})")
    else:
        print(f"✓ removed {name} from config ({filename} was not found on disk)")


@subcommand(help_text="show plugin status and check for updates")
def status(_args: argparse.Namespace) -> None:
    """Show installed plugins and check for available updates."""
    config = load_config()
    lock = load_lock()
    plugins = config["plugins"]

    if not plugins:
        print("no plugins configured")
        return

    print(f"{'plugin':<40} {'installed':<16} {'status'}")
    print("─" * 72)

    for plugin in plugins:
        repo = plugin["repo"]
        filename = plugin_filename(plugin)
        lock_entry = lock.get(repo)
        file_path = install_dir(plugin) / filename

        if not file_path.exists():
            plugin_status = "✗ not installed"
            version = "—"
        elif lock_entry is None:
            plugin_status = "? untracked"
            version = "—"
        else:
            version = lock_entry["version"][:14]
            try:
                data, latest_version = resolve_plugin(plugin)
                new_hash = content_hash(data)
                if lock_entry["sha256"] == new_hash:
                    plugin_status = "✓ up to date"
                else:
                    plugin_status = f"↑ update available ({latest_version})"
            except SystemExit:
                plugin_status = "? check failed"

        print(f"  {short_name(repo):<38} {version:<16} {plugin_status}")


@subcommand(help_text="list available MarkEdit plugins", name="list")
def list_plugins(_args: argparse.Namespace) -> None:
    """List all available plugins from the MarkEdit-app GitHub org."""
    config = load_config()
    installed_repos = {p["repo"].lower() for p in config["plugins"]}

    print(f"fetching plugins from github.com/{GITHUB_ORG}...\n")
    repos = fetch_org_repos()

    themes = [r for r in repos if "theme" in r["name"].lower()]
    extensions = [r for r in repos if "theme" not in r["name"].lower()]

    def print_repo(repo: GitHubRepo) -> None:
        full_name = f"{GITHUB_ORG}/{repo['name']}"
        marker = "●" if full_name.lower() in installed_repos else "○"
        description = repo.get("description") or "—"
        for suffix in (" for MarkEdit.", " for MarkEdit"):
            description = description.removesuffix(suffix)
        description = description.rstrip(".")
        print(f"  {marker} {short_name(full_name):<35} {description}")

    if extensions:
        print("extensions:")
        for repo in extensions:
            print_repo(repo)

    if themes:
        print("\nthemes:")
        for repo in themes:
            print_repo(repo)

    print("\n  ● = installed, ○ = not installed")
    print("  add with: markedit-plugins add <name>")


def _curses_picker(matches: list[GitHubRepo], installed_repos: set[str]) -> list[GitHubRepo]:
    """Interactive curses multi-select picker. Returns selected repos to install."""
    import curses

    selected: set[int] = set()
    cursor = 0

    def draw(stdscr: curses.window) -> list[GitHubRepo]:
        nonlocal cursor
        curses.curs_set(0)
        curses.init_pair(1, curses.COLOR_GREEN, curses.COLOR_BLACK)
        curses.init_pair(2, curses.COLOR_BLACK, curses.COLOR_WHITE)

        while True:
            stdscr.erase()
            height, width = stdscr.getmaxyx()
            stdscr.addstr(0, 0, "space: toggle  enter: install  q/esc: quit", curses.A_DIM)

            for i, repo in enumerate(matches):
                row = i + 2
                if row >= height - 1:
                    break

                full_name = f"{GITHUB_ORG}/{repo['name']}"
                is_installed = full_name.lower() in installed_repos
                is_selected = i in selected and not is_installed

                description = repo.get("description") or "—"
                for suffix in (" for MarkEdit.", " for MarkEdit"):
                    description = description.removesuffix(suffix)
                description = description.rstrip(".")

                if is_installed:
                    marker = "●"
                elif is_selected:
                    marker = "✓"
                else:
                    marker = "○"

                line = f"  {marker} {short_name(full_name):<30} {description}"
                line = line[:width - 1]

                attr = curses.A_NORMAL
                if i == cursor:
                    attr = curses.color_pair(2)
                elif is_selected:
                    attr = curses.color_pair(1)
                elif is_installed:
                    attr = curses.A_DIM

                stdscr.addstr(row, 0, line, attr)

            stdscr.addstr(height - 1, 0, f"  {len(selected)} selected", curses.A_DIM)
            stdscr.refresh()

            key = stdscr.getch()
            if key in (ord("q"), 27):
                return []
            elif key in (curses.KEY_UP, ord("k")) and cursor > 0:
                cursor -= 1
            elif key in (curses.KEY_DOWN, ord("j")) and cursor < len(matches) - 1:
                cursor += 1
            elif key == ord(" "):
                full_name = f"{GITHUB_ORG}/{matches[cursor]['name']}"
                if full_name.lower() not in installed_repos:
                    selected.discard(cursor) if cursor in selected else selected.add(cursor)
            elif key in (curses.KEY_ENTER, ord("\n"), ord("\r")):
                return [matches[i] for i in sorted(selected)]

        return []

    try:
        return curses.wrapper(draw)
    except KeyboardInterrupt:
        return []


@subcommand(
    args=[(["query"], {"nargs": "?", "default": None, "help": "filter plugins by name or description (optional)"})],
    help_text="search and install available MarkEdit plugins",
)
def search(args: argparse.Namespace) -> None:
    """Browse and install available plugins with an interactive picker."""
    config = load_config()
    installed_repos = {p["repo"].lower() for p in config["plugins"]}
    repos = fetch_org_repos()

    if args.query:
        query = args.query.lower()
        matches = [
            r for r in repos
            if query in r["name"].lower() or query in (r.get("description") or "").lower()
        ]
        if not matches:
            print(f"no plugins found matching '{args.query}'")
            return
    else:
        matches = repos

    selected = _curses_picker(matches, installed_repos)
    for repo in selected:
        add(argparse.Namespace(repo=f"{GITHUB_ORG}/{repo['name']}"))


@subcommand(help_text="open the interactive TUI")
def tui(_args: argparse.Namespace) -> None:
    """Open the Textual TUI for browsing and managing plugins."""
    from markedit_tui import main
    main()


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------


def main() -> None:
    SCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
    args = parser.parse_args()

    if not hasattr(args, "func"):
        parser.print_help()
        raise SystemExit(1)

    try:
        args.func(args)
    except KeyboardInterrupt:
        print()
        raise SystemExit(0)


if __name__ == "__main__":
    main()
