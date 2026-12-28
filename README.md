# nx-toolbox

[![Windows Toolbox](https://img.shields.io/badge/Windows-Toolbox-111827)](https://github.com/liliwiki/nx-toolbox)
[![Python](https://img.shields.io/badge/Python-3.11+-3776AB)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**English** | [简体中文](README.zh-CN.md)

Maintenance tools for Nintendo Switch. A launcher plus independent tools: package swap, card migration, beautify, saves and flashing. The interface is in Simplified Chinese.

> This repository is an unofficial community project. It is not affiliated with, sponsored by, or endorsed by Nintendo.

## Download

Get `NXToolbox-<version>.exe` from the [Releases](https://github.com/liliwiki/nx-toolbox/releases) page and run it to install. You can choose the install location and shortcuts; it installs for the current user only and does not need administrator rights. To uninstall, use "Installed apps" in Windows Settings.

If installing fails (for example a file cannot be found or was deleted), antivirus software has most likely flagged a file by mistake. Add the install location to its trusted list and install again, or use the portable `NXToolbox-<version>-portable.zip` instead: extract it and run `NXToolbox.exe` inside.

Requires Windows 10 or 11 with the WebView2 runtime (built into Windows 11). The executable is unsigned. Verify the SHA-256 published on the Release page before running it.

## Package swap tool

Replaces the Atmosphère package on a storage card with a new one.

Three rules, checked in order:

1. Anything you ticked or unticked by hand wins
2. Paths on the blacklist are removed
3. Paths on the whitelist are kept

Everything else is removed, then the new package is installed.

- Ported games in the `switch` folder are recognised by their files and kept; programs it cannot recognise are listed separately, so you can tick the ones to keep
- See which files will change before you start, folder by folder
- Online packages are listed without downloading the whole archive
- A snapshot taken before the update lets you restore removed and overwritten files
- Every written file is verified
- Reads `whitelist.txt` and `blacklist.txt` shipped in the package or on the card
- Add-ons: change the settings in the package's own menus on the computer and tick downloads to install along; both are carried through a swap
- App store: browse, install, update and remove the store's apps
- Firmware download and copy

The built-in lists are in [tools/swap/data](tools/swap/data).

## Other tools

The installer also contains card migration, beautify, saves and flashing. They are closed source and not part of this repository. Package swap stays free.

- **Card migration**: moves an old card to a new one as it is and copies only the used parts of an emuMMC. Checking is free, writing the new card is paid per use
- **Beautify**: replaces boot screens, the hekate background and icons, and themes with your images. Three writes are free, after that it is bought once together with Saves
- **Saves**: takes game saves out of an emuMMC, the console's internal storage or a `rawnand.bin`, even when the system no longer starts. Also reads a USER partition or save files you already copied, without a card. The saves of one game are free, after that it is bought once together with Beautify
- **Flash**: rebuilds the genuine system from the console's own keys and backup plus official firmware. Preparing and checking is free, writing to a console is paid per console; flashing the same one again within 30 days is not charged

Saves and Flash put [NX_Extract](https://github.com/liliwiki/nx-extract) on the card to get the keys and the backup on the console. It is a separate open-source program (GPLv2) that only reads the console's internal storage.

## Safety

The swap tool deletes and overwrites files on the storage card. Confirm you picked the right card and review the list before updating. Snapshots reduce risk but do not replace a full backup; the Nintendo and emuMMC folders are too large to be included in snapshots.

The beautify tool only writes the files of the screen you replace (restoring the default theme deletes only the files NXThemes Installer installs), and keeps the earlier version so it can be restored.

The saves tool only reads. The flash tool erases the games, saves and users on the console (only "repair" can keep them, when the check allows it). Choosing the wrong model or a system older than the console has already run, or losing power halfway, can leave it unable to start. Back up the whole eMMC first, and check the model and serial before writing.

Do not post console keys, certificates, saves, or device identifiers in public issues. Report security problems privately as described in [SECURITY.md](SECURITY.md).

## Layout

```text
host.py            Host: one program that starts as the launcher or as a tool
installer/         Inno Setup script for the installer
nxhost/            The toolbox's own parts: install, update, window, program detection
nxsdk/             What tools may use: page API base, background jobs, errors and log, settings, card detection
launcher/          Launcher page
ui/                Shared styles and page shell
tools/swap/        Package swap tool
build.py           Build and self-test
tests/             Tests: .venv\Scripts\python tests\run.py
docs/              Release notes in English and Simplified Chinese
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

Building the installer needs Inno Setup 7: `winget install JRSoftware.InnoSetup`.

Set `NXTOOLBOX_FAKE_SD=<folder>` to treat an ordinary folder as a storage card while debugging.

## Versioning

The version is in `app.json`. Releases follow [Semantic Versioning](https://semver.org/); changes are recorded in [CHANGELOG.md](CHANGELOG.md).

## Builds

Release installers and portable zips are built locally by the maintainer with `build.py` (PyInstaller builds the program folder, [Inno Setup 7](https://jrsoftware.org/isinfo.php) builds the installer) and are not code-signed. Verify the SHA-256 published on the Release page.

## Privacy

This program does not collect or send personal data. It contacts the network only for these features:

- Update check: reads `https://download.liliwiki.com/toolbox/version.json` and, when you choose to update, downloads the installer from the same site.
- Online packages and firmware: when you choose an online package or firmware (Swap, Flash), it reads the file list from, and downloads from, `https://download.liliwiki.com/` (packages and firmware) or a URL you enter.
- Download line: anything from `download.liliwiki.com` may come from its overseas line `https://global-download.liliwiki.com/` instead. To choose, the toolbox asks `https://global-download.liliwiki.com/api/line/region` which country the connection comes from (the same check the download site's own page makes) and times one request to the direct server.
- Add-ons and app store (Swap): opening the add-ons page downloads the package's online menu, and opening the app store reads its app list, icons and screenshots, both from `https://download.nswiki.cn/`. Downloads you tick and apps you install come from the addresses named there.
- Layout store (Beautify): when you open the layout list, it downloads `https://download.liliwiki.com/toolbox/themezer-layouts.zip` (a mirror of the Themezer community layouts) and keeps it on the computer; after that it only asks the same address every few hours whether the file changed.
- Activation, purchase and free uses (every tool except package swap): when you open such a tool, start a write, buy or enter a code, it sends `https://download.liliwiki.com/api/license/` two hashes made from the mainboard and Windows ids (the ids cannot be recovered from them), which tool is used, whether it succeeded, the code or order number you entered, and which item you are buying. When you check a console for flashing and write to it, hashes made from its eMMC and certificate numbers are sent too, to recognise the same console again. Nothing is sent if you only use package swap.
- When WebView2 is missing, it opens Microsoft's download link in your browser if you agree.

## License and third-party content

Original source and documentation are under the [MIT License](LICENSE). Third-party content keeps its own terms; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Nintendo, Nintendo Switch, Atmosphère, and related names and marks belong to their respective owners.
