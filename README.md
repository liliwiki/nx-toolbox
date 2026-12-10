# nx-toolbox

[![Windows Toolbox](https://img.shields.io/badge/Windows-Toolbox-111827)](https://github.com/Lili679280/nx-toolbox)
[![Python](https://img.shields.io/badge/Python-3.11+-3776AB)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**English** | [简体中文](README.zh-CN.md)

Maintenance tools for Nintendo Switch. A launcher plus independent tools: package swap, card migration and beautify. The interface is in Simplified Chinese.

> This is the 2.0 development branch and its releases are previews. The 1.0 source is on the [main branch](https://github.com/Lili679280/nx-toolbox/tree/main).
>
> This repository is an unofficial community project. It is not affiliated with, sponsored by, or endorsed by Nintendo.

## Download

Get `NXToolbox-<version>.exe` from the [Releases](https://github.com/Lili679280/nx-toolbox/releases) page and run it to install. You can choose the install location and shortcuts; it installs for the current user only and does not need administrator rights. To uninstall, run the installer again or use "Installed apps" in Windows Settings.

Requires Windows 10 or 11 with the WebView2 runtime (built into Windows 11). The executable is unsigned. Verify the SHA-256 published on the Release page before running it.

## Package swap tool

Replaces the Atmosphère package on a storage card with a new one.

Three rules, checked in order:

1. Anything you ticked or unticked by hand wins
2. Paths on the blacklist are removed
3. Paths on the whitelist are kept

Everything else is removed, then the new package is installed.

- See which files will change before you start, folder by folder
- Online packages are listed without downloading the whole archive
- A snapshot taken before the update lets you restore removed and overwritten files
- Every written file is verified
- Reads `whitelist.txt` and `blacklist.txt` shipped in the package or on the card
- Firmware download and copy

The built-in lists are in [tools/swap/data](tools/swap/data).

## Beautify tool

Shows the screens on the card by category and replaces the one you pick with an image, written straight to the right file:

- Atmosphère boot splash (inside `atmosphere/package3`) and hekate boot logo
- hekate Nyx background and boot entry icons
- Themes in the `themes` folder: change the background and the layout, or make a new theme (installed on the console with NXThemes Installer). Layouts come from a layout store that mirrors the Themezer community layouts, with a preview over your own image and the layout's options; a `layout.json` file can also be imported.
- Restore the system default theme (removes what NXThemes Installer installed)

Every change keeps the original file and can be undone from the change history.

## Safety

The swap tool deletes and overwrites files on the storage card. Confirm you picked the right card and review the list before updating. Snapshots reduce risk but do not replace a full backup; the Nintendo and emuMMC folders are too large to be included in snapshots.

The beautify tool only writes the files of the screen you replace (restoring the default theme deletes only the files NXThemes Installer installs), and keeps the original for undo.

Do not post console keys, certificates, saves, or device identifiers in public issues. Report security problems privately as described in [SECURITY.md](SECURITY.md).

## Layout

```text
host.py            Host: one program that starts as the launcher or as a tool
bootstrap.py       Single-file installer
setup/             Install and uninstall screens
nxhost/            The toolbox's own parts: install, update, window, program detection
nxsdk/             What tools may use: page API base, background jobs, errors and log, settings, card detection
launcher/          Launcher page
ui/                Shared styles and page shell
tools/swap/        Package swap tool
tools/partition/   Card migration tool
tools/beautify/    Beautify tool (boot splash, hekate, themes)
drafts/system-tool/ Future system tool: repartitioning code taken out of card migration, not bundled
build.py           Build and self-test
tests/             Tests: .venv\Scripts\python tests\run.py
```

Every tool has the same layout: `tool.json` (description), `main.py` (page API), `core/` (backend), `index.html` and `web/` (the page; the host inlines `web/` files when opening it).

Layers: the toolbox (`host.py`, `nxhost/`) and the tools both use `nxsdk/`. Tools import only `nxsdk` and their own `core`, never `nxhost` or another tool; `nxsdk` imports neither; the toolbox never imports tool code. `tests/host/test_structure.py` enforces this.

Each tool is a folder with a `tool.json`. The launcher reads only that description and starts the tool as a separate process; tools that need administrator rights are elevated on their own at launch.

The interface is web content running in [pywebview](https://pywebview.flowrl.com/) on the system WebView2; the logic is Python.

## Development

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-build.txt
.venv\Scripts\python host.py                 # launcher
.venv\Scripts\python host.py run swap        # swap tool
.venv\Scripts\python host.py dev swap        # debug the page in a browser
.venv\Scripts\python build.py                # build into dist/ and release/
```

Set `NXTOOLBOX_FAKE_SD=<folder>` to treat an ordinary folder as a storage card while debugging.

## Versioning

The version is in `app.json`. Releases follow [Semantic Versioning](https://semver.org/); changes are recorded in [CHANGELOG.md](CHANGELOG.md).

## Builds

Release installers are built locally by the maintainer with `build.py` and are not code-signed. Verify the SHA-256 published on the Release page.

## Privacy

This program does not collect or send personal data. It contacts the network only for these features:

- Update check: reads `https://download.liliwiki.com/toolbox/version.json` and, when you choose to update, downloads the installer from the same site.
- Online packages: when you choose an online package or firmware, it reads the file list from, and downloads from, `https://download.liliwiki.com/` (packages and firmware) or a URL you enter.
- Layout store (Beautify): when you open the layout list, it downloads `https://download.liliwiki.com/toolbox/themezer-layouts.zip` (a mirror of the Themezer community layouts) and keeps it on the computer; after that it only asks the same address every few hours whether the file changed.
- When WebView2 is missing, it opens Microsoft's download link in your browser if you agree.

## License and third-party content

Original source and documentation are under the [MIT License](LICENSE). Third-party content keeps its own terms; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Nintendo, Nintendo Switch, Atmosphère, and related names and marks belong to their respective owners.
