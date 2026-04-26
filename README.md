# MarkEdit Plugin Manager

A lightweight tool to install, update, and manage [MarkEdit](https://github.com/MarkEdit-app/MarkEdit) editor plugins — available as both a CLI and an interactive Textual TUI.

Plugins are sourced from the [MarkEdit-app](https://github.com/MarkEdit-app) GitHub organisation and installed as JavaScript (or CSS) files into MarkEdit's scripts directory. No package manager required — pure Python stdlib for all network calls.

---

## Requirements

- Python 3.11+
- [Textual](https://github.com/Textualize/textual) (TUI only) — `pip install textual`

---

## Installation

Clone the repo and make the CLI executable:

```sh
git clone git@github.com:thomas-dam/markedit-extensions-tui.git
cd markedit-extensions-tui
pip install textual          # only needed for the TUI
chmod +x markedit-plugins.py
```

Optionally symlink it onto your PATH:

```sh
ln -s "$PWD/markedit-plugins.py" /usr/local/bin/markedit-plugins
```

---

## TUI

Launch the interactive browser with:

```sh
python3 markedit-plugins.py tui
# or directly
python3 markedit_tui.py
```

The TUI fetches all available plugins from GitHub, marks which ones you have installed, and lets you manage everything from the keyboard.

| Key | Action |
|-----|--------|
| `↑ ↓` | Navigate the plugin list |
| `i` | Install the highlighted plugin |
| `u` | Update the highlighted plugin |
| `U` | Update **all** installed plugins |
| `d` | Remove the highlighted plugin |
| `r` | Refresh update status (highlighted, or all) |
| `/` | Focus the filter bar |
| `Esc` | Clear filter / return to table |
| `q` | Quit |

---

## CLI

```
usage: markedit-plugins [-h] {install,update,add,remove,status,list,search,tui} ...
```

### Commands

| Command | Description |
|---------|-------------|
| `add <repo>` | Detect, add, and install a plugin |
| `install` | Install all plugins listed in `plugins.json` |
| `update [repo]` | Update one or all plugins to their latest version |
| `remove <repo>` | Remove a plugin and delete its file |
| `status` | Show installed plugins and whether updates are available |
| `list` | List all available plugins from the MarkEdit-app org |
| `search [query]` | Browse plugins with an interactive curses picker |
| `tui` | Open the Textual TUI |

### Examples

```sh
# Install a plugin by short name, full name, or org/repo
markedit-plugins add vim
markedit-plugins add MarkEdit-vim
markedit-plugins add MarkEdit-app/MarkEdit-vim

# Install / update everything in plugins.json
markedit-plugins install
markedit-plugins update

# Update a single plugin
markedit-plugins update vim

# See what's installed and whether updates are available
markedit-plugins status

# Browse all available plugins (curses picker, space to select, enter to install)
markedit-plugins search
markedit-plugins search theme
```

---

## How it works

```
markedit-plugins.py   ← CLI entry point (argparse + curses picker)
markedit_tui.py       ← Textual TUI (async workers, live filter)
plugins_core.py       ← Shared logic: HTTP, GitHub API, config/lock I/O
```

Plugins are tracked in two files inside MarkEdit's scripts directory:

| File | Purpose |
|------|---------|
| `plugins.json` | Which plugins are configured (repo + file path) |
| `plugins.lock.json` | Installed version, sha256 hash, and install timestamp per plugin |

The GitHub org repo list is cached to disk for one hour (`.plugins-cache.json`) to avoid redundant API calls.

---

## Environment

Set `MARKEDIT_SCRIPTS_DIR` to override the default scripts location:

```sh
export MARKEDIT_SCRIPTS_DIR="$HOME/my-custom-scripts"
```

Default: `~/Library/Containers/app.cyan.markedit/Data/Documents/scripts`
