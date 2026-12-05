# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and releases use [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Beautify: layout store for themes. Lists every layout from the Themezer community by screen, with each layout's preview laid over your own image (dark or light console theme), the author and the firmware it needs. Layout options (toggles, choices, numbers, text, colours) can be set before writing. The layouts are mirrored on download.liliwiki.com, downloaded once and kept on the computer, so the list works offline; it checks for a newer copy every few hours.
- Beautify: a new theme can have a background, a layout or both. An existing theme's layout can be kept, changed or removed, with or without a new background. A `layout.json` downloaded from the Themezer website can be imported.
- Beautify: "Restore the system default theme" deletes what NXThemes Installer put on the system (the same files its own uninstall removes). The deleted files are backed up and the change can be undone from the history; theme files in the `themes` folder are not touched.

### Fixed

- The toolbox no longer fails to start with "No such file or directory: 'nul'" on computers whose NUL device is disabled. Uninstalling on such a computer still waits for the program to exit before deleting its folder.

## [2.0.0-preview.3] - 2026-12-03

### Added

- Beautify tool: shows the screens currently on the card by category — boot (Atmosphère boot splash, hekate boot logo), hekate (Nyx background, each boot entry's icon) and themes in the `themes` folder — and replaces the one you pick with an image. The image is cropped, scaled and rotated in the window and written straight to the right file on the card; nothing to copy by hand.
  - Atmosphère boot splash is written into `atmosphere/package3` after checking its layout; nothing outside the splash area changes. After a package swap restores the stock splash, the tool offers to write yours again.
  - hekate icons follow hekate's own lookup order. When an icon file is shared with other entries or would be tinted, the entry gets its own file and only its `icon=` line changes.
  - Themes: replace the background of an existing `.nxtheme` (zip or SZS), or make a new theme from an image. Themes are only written to the card; install them on the console with NXThemes Installer.
  - Every write keeps the original first and can be undone from the change history. Undo warns when a file was changed again afterwards.
  - The Nintendo boot logo (IPS patch) is listed as coming later.
- The computer does not go to sleep while a job is running, so a long swap or card migration is not cut off when the card reader loses power. The screen can still turn off.

### Changed

- Card migration: an emuMMC partition that keeps its size copies only the parts with content instead of the whole image (it still copies everything when prod.keys is missing). Saving the old card to the computer does the same and stores partitions as sparse files, so a mostly empty emuMMC takes little disk space.
- Card migration: checks after writing read what is really on the card — the card is flushed and remounted first and files are read past the Windows cache. Checks of the copy saved on the computer bypass the cache too.
- Card migration: when writing finishes, the new card is flushed and ejected, and the done page says it can be pulled out.
- Card migration: a FAT32 drive is refused as the place to save the old card before starting, since partition files are larger than 4 GB.

### Fixed

- Card migration: the done page no longer says every file was checked when "check files after writing" was turned off.

## [2.0.0-preview.2] - 2026-12-02

### Added

- Card migration tool: moves an old card to a new one on the computer. The new card only needs room for what the old card uses. Supports Android and Linux partitions and dual emuMMC, can grow or shrink emuMMC, and can go through the computer when there is only one card reader.
- Repartition a single card: resize emuMMC and remove emuMMC, Android or Linux partitions. The whole card is first saved to the computer and verified, then written back with the new layout.
- Swap: the page recalculates on its own after installing firmware, restoring a snapshot, or changing files on the card from the computer.
- On PCs without WebView2, such as Windows 10 LTSC, the toolbox explains what is missing and opens Microsoft's download page instead of showing a blank window.

### Changed

- Swap: only removable cards are detected. Computer drives and locations containing system or user folders are refused; on a location that is not a removable card, only blacklisted items inside the Atmosphère folders are removed.
- Swap: every run first confirms the location and how many files will be removed and installed, and does not start if the card changed after confirming.
- Swap: game packages (nsp, nsz, xci, xcz), emulator ROMs, videos and music anywhere on the card are kept by default.
- Swap: whitelisted items are kept only when they are in use — save tools without saves, emulators without ROMs, empty folders, boot entries without Android, old sysmodules, forwarders and media bundled with plugins are removed. Usefulness follows each tool's real folder layout. A moved JKSV backup folder, the emuMMC folders named in emummc.ini (including SX OS's Emutendo and sxos/emunand), and Dusklight saves and themes are kept.
- Swap: a downloaded package or firmware is kept when installing fails or is stopped, so retrying skips the download. It is downloaded again only if the file on the server changed, and deleted after a successful install, when the window closes, or on the next start if the program did not exit cleanly. Downloaded firmware no longer goes into the local firmware list.
- Swap: wording follows what is actually happening — installing onto a card without Atmosphère, updating, reinstalling the same version, or cleaning only. "Remove" and snapshot wording only appear when something will be removed or overwritten.
- Swap: deleting a local firmware or a single snapshot asks for confirmation, like deleting all snapshots already did.
- Error messages are written for users: network, server, and file errors (connection refused, timeout, 404, card removed, disk full, write-protected card, damaged archive, and so on) say what went wrong and what to do, instead of showing the raw system error. The raw error and its traceback go to `%LOCALAPPDATA%\NXToolbox\v2\logs\error.log`.
- The update window lists the new version's highlights, each with a title and one line, plus a button that opens the full release notes in the browser, instead of one block of text. Earlier versions show the plain notes, which are shorter now.
- Windows fit the screen: a window that would not fit the work area (low resolution or high display scaling) opens smaller, centered on the screen under the mouse. In a narrow window the sidebar shrinks to icons and content wraps to the window's width.
- Swap: the backend is reorganized by job — card, package source (listing, download cache, extraction), plan, and execution — and the page is split into a few files. A page can reference stylesheets and scripts in its own folder; the host inlines them.

### Fixed

- Swap: a computer data drive with a Nintendo or emuMMC folder at its root was treated as a card, and everything not whitelisted on it was removed.
- Swap: game mods in `exefs_patches` and `nro_patches` are told apart from the package's system patches by Build ID and kept, even when the package blacklists the whole patch folder. Single-file `romfs.bin` mods are kept, only `cheats/<Build ID>.txt` counts as cheats, and `atmosphere/saves` and `hosts` are no longer removed.
- Swap: a truncated download is reported as an error instead of being treated as complete.
- Swap: no empty snapshot is created when nothing on the card would be removed or overwritten.

## [2.0.0-preview.1] - 2026-10-13

A rewrite. Preview release.

### Changed

- New interface built on pywebview and WebView2, replacing the Tkinter launcher and wizard.
- The launcher and each tool now run as separate processes from one program.
- Swap rules reduced to three: manual choices, then the blacklist, then the whitelist; everything else is removed before the new package is installed.
- Distributed as a single-file installer: choose the location and shortcuts, per-user install without administrator rights, uninstall from Windows Settings or by running the installer again.

### Added

- File-level preview of what an update will change, browsable by folder.
- Listing of online packages without downloading the archive.
- Verification of every file written to the card.
- Support for `whitelist.txt` and `blacklist.txt` shipped in the package or on the card.
- Online update with SHA-256 verification.

### Removed

- Retro-style launcher and sound effects.
- Drag-and-drop of archives onto the window.

## [1.0.0] - 2026-06-12

### Added

- Extensible Windows toolbox launcher for present and future Switch utilities.
- Initial SD Card Package Tool with whitelist-based cleanup previews.
- Package and firmware installation from local or configured online sources.
- Snapshot backup and restore workflow for update operations.
- Atmosphère and firmware version detection.
- Operation logging, download progress, and application update workflow.
- Separate English and Simplified Chinese project documentation.
- Contribution guidelines, security policy, Issue templates, and Pull Request template.

[Unreleased]: https://github.com/liliwiki/nx-toolbox/compare/v2.0.0-preview.3...v2
[2.0.0-preview.3]: https://github.com/liliwiki/nx-toolbox/releases/tag/v2.0.0-preview.3
[2.0.0-preview.2]: https://github.com/liliwiki/nx-toolbox/releases/tag/v2.0.0-preview.2
[2.0.0-preview.1]: https://github.com/liliwiki/nx-toolbox/releases/tag/v2.0.0-preview.1
[1.0.0]: https://github.com/liliwiki/nx-toolbox/releases/tag/v1.0.0
