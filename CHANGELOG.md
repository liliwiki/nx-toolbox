# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and releases use [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.5.2] - 2026-12-29

### Added

- Saves can be taken from files, without a card: a separate USER partition (also split into parts, with SYSTEM next to it for user names), saves copied out of USER, saves from the card's `Nintendo\save` folder, and backups that are already decrypted. Pick files or a folder, or drop them on the window; the kind is recognised automatically. When a key is missing, the page says which one.
- Flashing can make BOOT0 and BOOT1 on their own, without flashing the system again, to restore in hekate. It is free.
- Swap shows the system version of the emuMMC and warns before starting when the package does not support it.
- Settings has a "keep after closing" section with separate switches for each tool, showing the space each item takes.

### Changed

- Card migration and flashing are bought per use, one or ten at a time. Beautify and saves are bought together once and work on two computers. The purchase window lists every item with its price, and the uses arrive on their own once the payment is confirmed. Everything bought before keeps working for all tools without a limit.
- Flashing the same console again within 30 days of a successful write is not counted.
- The tools show how many uses are left.
- The flashing pages are redesigned.
- Closing a tool deletes the files it made and no longer needs: downloaded packages, firmware and layouts, extracted files, finished records, and all snapshots but the latest. Unfinished work, backups, keys and extracted saves stay. What a crash left behind is removed the next time the tool opens.
- A card saved to the computer for migration is deleted on closing once the new card is written and verified.
- After a successful flash, one click on "the console boots" deletes the flashing files.

### Fixed

- Swap no longer mistakes files that come with other packages for the installed extras "fix game errors", "update lists online" and "repair the shop's mainland source", and no longer puts them back on its own. They are hidden for packages without the online menu.
- Items at the top left of the second flashing step no longer overlap.

## [0.5.1] - 2026-12-26

### Added

- Swap keeps ported games in the `switch` folder. They are recognised by what is inside the folder: Android libraries, console executables, engine data files, music, typical game folders, or a lot of data next to the program. The list shows each one's name, icon and size.
- Swap knows more popular emulators: Vita3K, PFBneo, PGEN, pNES, pSNES, NetherSX2, DraStic, melonDS, mGBA, J2me-nx, Yokoi, Dolphin, Azahar, DuckStation and the community build of PPSSPP. As before, an emulator stays only when the card has games or saves for it.
- Programs in `switch` that swap cannot recognise are listed in a group of their own with name and icon. They are cleaned by default and can be ticked to stay.

### Changed

- Emulators, ROMs and ported games no longer go into snapshots, because of their size. Choosing not to keep them asks for confirmation first.

### Fixed

- A ROM folder made by hand on the card is kept as a whole. Before, only files with a known extension stayed, so a PS1 game kept its `.cue` and lost its `.bin`.
- Activation, updates and downloads failed with "cannot reach the activation server" on computers whose Windows lacks newer root certificates, such as the ones in internet cafes that are reset at every start. The toolbox now brings its own set of root certificates and uses it together with the ones in Windows.

## [0.5.0] - 2026-12-24

### Added

- Saves tool: gets game saves out of a console whose system no longer starts. It reads an emuMMC on the card (partition or file based), the console's eMMC opened by hekate's USB tools, or a hekate eMMC backup (`rawnand.bin`), finds the console's `prod.keys` on its own, and lists every save with the game's name in Simplified Chinese and the user's name. Part of the Chinese names come from Jhmily's switch-zh-title-db, used with permission. The chosen saves are unpacked into `<game name> [TID]/<user>` folders, ready to copy back with DBI. Everything is read-only; saves that cannot be unpacked are kept as the original files.
- Activation for every tool except package swap, which stays free. One purchase activates two computers and works offline afterwards; a temporary code gives one tool (card migration, saves or flashing) one use. A flash that was interrupted and finished later is still the same use.
- Without activation: three beautify writes and the saves of one game. Card migration and flashing can check and prepare everything, but writing needs a purchase or a code. Only successful runs count, restoring never does. The count is kept on the activation server, so starting one needs a network connection.
- Time left next to every progress bar: package swap, firmware, snapshots, add-ons, app store, layout download, taking out saves and the toolbox's own update now show it the way card migration does. It covers the whole job when the size of every step is known, only the current step when it is not, and says so when a step cannot be estimated. The numbers come from speeds measured during the job; speeds from the last job fill in for steps that have not started.
- Flash tool, step by step: it waits for the console's card, puts its extraction program on it, and once "prepare for Flash" has been chosen in it (touch, controller or buttons) copies the keys, the blank certificate and the BOOT0/1 and system backup to the computer and verifies them. The new BOOT0/1 go onto the card in the same connection, and running the program once more connects the eMMC, which is then checked automatically. Writing still needs the final confirmation. A backup folder can be chosen by hand as before.
- Saves tool without keys: when neither the card nor the computer has keys that open the chosen system, it puts NX_Extract on the console's card by itself, says what to tap on the console, and opens the saves as soon as the card (or, for the internal storage, the eMMC) is connected again. Picking a prod.keys file still works.
- Card migration without keys: a button puts NX_Extract on the old card, so the emuMMC can be copied without its empty space. It stays optional; without keys everything is copied as before.
- Saves and card migration also read `switch/prod_emummc.keys`, and package swap keeps that file.

### Changed

- Every tool has the same look: a floating sidebar, and the main button of a page in the same place.
- Progress of steps that copy many files follows their size instead of their number.
- 0.4.1 was withdrawn; its fixes are part of the repackaged 0.4.0 and of this release.

## [0.4.0] - 2026-12-23

### Added

- Swap: add-ons page. The settings in the package's own on-console menus (boot entries, USB 3.0, cheats, fan curve and so on) can be changed on the computer and are written straight to the card; optional downloads can be ticked and are installed with every swap. Items that only work on the console are listed as skipped.
- Swap: settings already on the card, settings changed here, ticked downloads and store apps are carried through a swap. "Reset to defaults after a swap" turns this off for the next swap.
- Swap: app store page. Lists the store's apps with icon, screenshot and description; they can be searched, installed, updated, reinstalled and removed. Each file follows the package's install flags, so settings the user changed are kept on update. Apps that came with a package or were copied by hand are recognised by their files, their version is read where the file carries one, and a swap records the ones that match the store so they can be updated later.
- Beautify tool: shows the screens currently on the card by category and replaces the one you pick with an image, cropped, scaled and rotated in the window and written straight to the right file.
  - Fusee boot splash and Atmosphère boot logo (both inside `atmosphere/package3`; the stock boot module stays in the file), hekate boot logo and how long it is shown, and the Nintendo boot logo (IPS patches in `atmosphere/exefs_patches/nxtoolbox_logo`, firmware up to 23.6.0, only when started through Atmosphère). After a package swap the tool offers to write them again.
  - hekate Nyx background and boot entry icons, following hekate's own lookup order.
  - Themes in the `themes` folder: change the background, the layout or both, make a new theme, import a `.nxtheme` or a `layout.json`. Themes are only written to the card; install them on the console with NXThemes Installer.
  - Layout store: every layout from the Themezer community by screen, previewed over your own image, with the author, the firmware it needs and its options. Downloaded once from download.liliwiki.com, works offline, and checks for a newer copy every few hours.
  - "Restore the system default theme" deletes what NXThemes Installer put on the system, the same files its own uninstall removes.
  - Every change keeps earlier versions (up to 20 per item, plus the original), which can be restored. The local data page shows what the layouts and versions take up on the computer and can delete them.
- Repackaged release: card migration and beautify need activation. Checking the cards for a migration is free, and three beautify writes are free. Only successful ones count, restoring never does, and the count is kept on the activation server. Package swap stays free. It also contains the fixes that were first released as 0.4.1.
- Swap and beautify recognise the FAT32 partitions hekate-pro makes on the console's eMMC (EMUSD and the plain FAT32 one) and say so next to the drive letter and in the confirmation. An empty EMUSD is listed too, so a package can be installed onto it. Only files inside that partition are touched.

### Fixed

- Card migration (0.3.0): the console's eMMC connected through hekate reports itself as a removable disk and was offered as a new card; writing to it would have erased its partition table and certificates. A disk with Switch system partitions, or anything hekate exposes other than a whole SD card, is still shown but cannot be chosen, and the partition table is read again from the disk itself right before the first write. Cards with an emuMMC partition are not affected.
- Swap: keeps hekate-pro's `emuSD` folder (its settings and file-based virtual cards) and the `.no_boot_storage` marker, which would otherwise have been cleaned as unknown files.
- Ejecting a drive also flushes and locks other drive letters on the same disk, such as a second EMUSD.
- Card migration: cards partitioned by hekate-pro with the files partition behind emuMMC, or with an EMUSD partition, are refused with the real reason instead of "the partition table may be damaged".
- Swap: folders emptied by the cleaning are removed too, instead of being left as empty shells.
- Swap: a `switch` folder copied into another folder is judged like the one at the card's root, so sounds and ROMs bundled with its programs are no longer kept as the user's own media.

## [0.3.0] - 2026-12-21

Version numbers now use 0.x while tools are still being added: a new tool or a big feature raises the second number, fixes raise the third, and 1.0.0 comes when the tools are complete. Earlier versions are counted as 1.0.0 → 0.1.0, 2.0.0-preview.1 → 0.2.0 and 2.0.0-preview.2 → 0.3.0. This 0.3.0 replaces 2.0.0-preview.2 and adds the installer, card migration and swap changes below. Because 0.3.0 sorts lower than 2.0.0-preview.2, an installed preview.2 does not offer it as an update; run the 0.3.0 installer once over it.

### Added

- Card migration tool: moves an old card to a new one on the computer. Every partition is moved as it is (emuMMC, Android and Linux partitions keep their size) and the FAT32 partition takes the rest of the new card, so the new card only needs room for what the old card uses. Supports dual emuMMC, and can go through the computer when there is only one card reader.
- Swap: the page recalculates on its own after installing firmware, restoring a snapshot, or changing files on the card from the computer.
- On PCs without WebView2, such as Windows 10 LTSC, the toolbox explains what is missing and opens Microsoft's download page instead of showing a blank window.
- The computer does not go to sleep while a job is running, so a long swap or card migration is not cut off when the card reader loses power. The screen can still turn off.
- Downloads pick the download site's line automatically, the same way the site does: mainland China uses the direct line, everywhere else uses the Cloudflare line (`global-download.liliwiki.com`). Users in China behind a proxy who are close to the direct server stay on the direct line.
- Download progress shows the speed and the time left.
- Swap: an archive that holds both a package and firmware is recognised as both. Choosing it as the package uses the package and offers to add the firmware to the local firmware list; adding it as local firmware stores only the firmware part and offers to use the package. The firmware is never installed onto the card's root with the package.
- Swap: installing firmware can be stopped. A firmware folder created by that install is removed when it is stopped or fails; if the folder was already on the card, the tool says the firmware in it is incomplete.
- Swap: when the card cannot be ejected because another program is using it, the tool says what usually holds a card (an Explorer window, an open file, antivirus or search indexing) and offers to force eject it, like Explorer's "eject anyway". Ejecting flushes the card first and retries a few times before calling it busy.
- Portable version: `NXToolbox-<version>-portable.zip` holds the same program folder; extract it and run `NXToolbox.exe`. Updating a portable copy opens the installer wizard on its folder.
- Card migration: when the new card is too small for a whole file-based emuMMC image, the tool offers to keep only the emuMMC system (up to USER), with the partition table and a standard protective MBR written the way hekate does.
- Card migration: shows how long the whole job still needs, measuring write and read speed separately.
- Card migration: when the new card could not be ejected on its own, an "Eject new card" button appears; if another program is using the card, the tool asks before forcing it.
- Swap: the update page has a "Safely eject" button, so a card can be ejected without running a swap.

### Changed

- Swap: only removable cards are detected. Computer drives and locations containing system or user folders are refused; on a location that is not a removable card, only blacklisted items inside the Atmosphère folders are removed.
- Swap: every run first confirms the location and how many files will be removed and installed, and does not start if the card changed after confirming.
- Swap: game packages (nsp, nsz, xci, xcz), emulator ROMs, videos and music anywhere on the card are kept by default.
- Swap: whitelisted items are kept only when they are in use — save tools without saves, emulators without ROMs, empty folders, boot entries without Android, old sysmodules, forwarders and media bundled with plugins are removed. Usefulness follows each tool's real folder layout. A moved JKSV backup folder, the emuMMC folders named in emummc.ini (including SX OS's Emutendo and sxos/emunand), and Dusklight saves and themes are kept.
- Swap: a downloaded package or firmware is kept until the swap window closes, so retrying or installing again skips the download. Before a kept package is reused the server is asked whether it changed; if it did, the package list is read again and the user confirms once more. Kept downloads are deleted when the window closes, on the next start if the program did not exit cleanly, or right away when they turn out to be damaged. Downloaded firmware no longer goes into the local firmware list.
- Swap: zip packages and zip firmware are written to the card straight from the archive instead of being extracted to the computer first; the check afterwards compares each file on the card with the CRC stored in the zip. 7z and rar archives are still extracted first, and stopping during their extraction now ends it at once and shows its percentage.
- Swap: local .7z packages can be read again; their listing was always empty before, so every .7z package was refused as "not a package". File names in 7z, rar and other non-zip archives are read as UTF-8 so Chinese names are not garbled.
- Swap: wording follows what is actually happening — installing onto a card without Atmosphère, updating, reinstalling the same version, or cleaning only. "Remove" and snapshot wording only appear when something will be removed or overwritten.
- Swap: deleting a local firmware or a single snapshot asks for confirmation, like deleting all snapshots already did.
- Error messages are written for users: network, server, and file errors (connection refused, timeout, 404, card removed, disk full, write-protected card, damaged archive, and so on) say what went wrong and what to do, instead of showing the raw system error. The raw error and its traceback go to `%LOCALAPPDATA%\NXToolbox\v2\logs\error.log`.
- The update window lists the new version's highlights, each with a title and one line, plus a button that opens the full release notes in the browser, instead of one block of text. Earlier versions show the plain notes, which are shorter now.
- Windows fit the screen: a window that would not fit the work area (low resolution or high display scaling) opens smaller, centered on the screen under the mouse. In a narrow window the sidebar shrinks to icons and content wraps to the window's width.
- Swap: the backend is reorganized by job — card, package source (listing, download cache, extraction), plan, and execution — and the page is split into a few files. A page can reference stylesheets and scripts in its own folder; the host inlines them.
- When a line cannot be reached, or a download breaks off, the toolbox switches to the other line and carries on from where it stopped instead of starting over. A file that changed on the server in the meantime is downloaded again from the start, so pieces of two files are never joined.
- The toolbox no longer sends HEAD requests (the Cloudflare line refuses them); it asks for the first byte instead.
- Card migration: an emuMMC partition copies only the parts with content instead of the whole image (it still copies everything when prod.keys is missing). Saving the old card to the computer does the same and stores partitions as sparse files, so a mostly empty emuMMC takes little disk space.
- Card migration: checks after writing read what is really on the card — the card is flushed and remounted first and files are read past the Windows cache. Checks of the copy saved on the computer bypass the cache too.
- Card migration: when writing finishes, the new card is flushed and ejected, and the done page says it can be pulled out.
- Card migration: a FAT32 drive is refused as the place to save the old card before starting, since partition files are larger than 4 GB.
- The toolbox code is split into the toolbox itself (`nxhost`) and what tools may use (`nxsdk`), and both tools have the same layout.
- The installer is now built with Inno Setup instead of a self-extracting single file. It installs straight into the chosen folder, so files no longer go through a temporary folder first, where antivirus software often deleted them and the install failed with "file not found". The wizard is in Chinese, installs for the current user only, creates shortcuts and registers in "Installed apps" without PowerShell, and uninstalls from there (optionally removing the user's data). An existing install from the old installer is taken over in place.
- After installing, the installer checks that every file is still there. If antivirus software removed some, it says which ones and how to restore them or use the portable version.
- Card migration: emuMMC is copied by what it actually uses for every kind. File-based emuMMC (including an image of the whole internal storage) now copies only the used clusters too, and so do the partitions after USER: emuMMC data is decrypted with `switch/prod.keys` and copied by cluster, FAT32 is copied by cluster, partitions that were never formatted copy only their start, and small or unknown partitions are copied whole.
- Card migration: before starting, the page says how much of each emuMMC will be copied and why. When the card has no `switch/prod.keys`, or the keys do not match, a keys file can be picked from the computer; it is tried first and used only when it decrypts the emuMMC.
- Swap: copying firmware to the card shows progress by file count; downloading still shows MB.
- Swap: plugin files packed one folder deep are no longer kept as if they were videos, music or ROMs.

### Fixed

- Swap: a computer data drive with a Nintendo or emuMMC folder at its root was treated as a card, and everything not whitelisted on it was removed.
- Swap: game mods in `exefs_patches` and `nro_patches` are told apart from the package's system patches by Build ID and kept, even when the package blacklists the whole patch folder. Single-file `romfs.bin` mods are kept, only `cheats/<Build ID>.txt` counts as cheats, and `atmosphere/saves` and `hosts` are no longer removed.
- Swap: a truncated download is reported as an error instead of being treated as complete.
- Swap: no empty snapshot is created when nothing on the card would be removed or overwritten.
- Card migration: the done page no longer says every file was checked when "check files after writing" was turned off.
- The toolbox no longer fails to start with "No such file or directory: 'nul'" on computers whose NUL device is disabled. Uninstalling on such a computer still waits for the program to exit before deleting its folder.

## [0.2.0] - 2026-10-13

A rewrite.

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

## [0.1.0] - 2026-06-12

### Added

- Extensible Windows toolbox launcher for present and future Switch utilities.
- Initial SD Card Package Tool with whitelist-based cleanup previews.
- Package and firmware installation from local or configured online sources.
- Snapshot backup and restore workflow for update operations.
- Atmosphère and firmware version detection.
- Operation logging, download progress, and application update workflow.
- Separate English and Simplified Chinese project documentation.
- Contribution guidelines, security policy, Issue templates, and Pull Request template.

[0.5.2]: https://github.com/liliwiki/nx-toolbox/releases/tag/v0.5.2
[0.5.1]: https://github.com/liliwiki/nx-toolbox/releases/tag/v0.5.1
[0.5.0]: https://github.com/liliwiki/nx-toolbox/releases/tag/v0.5.0
[0.4.0]: https://github.com/liliwiki/nx-toolbox/releases/tag/v0.4.0
[0.3.0]: https://github.com/liliwiki/nx-toolbox/releases/tag/v0.3.0
[0.2.0]: https://github.com/liliwiki/nx-toolbox/releases/tag/v0.2.0
[0.1.0]: https://github.com/liliwiki/nx-toolbox/releases/tag/v0.1.0
