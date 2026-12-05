# Third-Party Notices

The root MIT License applies only to original nx-toolbox source and documentation created for this repository. Bundled third-party works remain subject to their own copyright and licensing terms.

### 7-Zip

- Project: 7-Zip
- Bundled version: 24.09 (x64), released 2024-11-29
- Files: `tools/swap/bin/7z/7z.exe`, `tools/swap/bin/7z/7z.dll`
- Source: https://www.7-zip.org/
- License: GNU LGPL for most code, with BSD-licensed portions and an unRAR license restriction in parts of `7z.dll`
- License notice: `tools/swap/bin/7z/LICENSE.txt`

The bundled executables are used only for archive operations. The 7-Zip license notice must remain with redistributed binary copies.

### Packaged runtime

Release builds are produced with PyInstaller and include the Python runtime and these packages, each under its own license:

- Python (PSF License) - https://www.python.org/
- pywebview (BSD 3-Clause) - https://github.com/r0x0r/pywebview
- pythonnet and clr-loader (MIT) - https://github.com/pythonnet/pythonnet
- bottle, proxy_tools (MIT)
- Microsoft WebView2 loader, redistributed with pywebview under Microsoft's terms

The WebView2 runtime is not bundled; the program uses the one installed on the system (built into Windows 11). When it is missing (for example on Windows 10 LTSC), the program opens Microsoft's official download link for the Evergreen Bootstrapper in the browser, and the user installs the runtime from Microsoft.

### Themezer layouts

- Project: ThemezerNX/Layouts - https://github.com/ThemezerNX/Layouts
- Use: the Beautify tool's layout store downloads a mirror of this repository (`https://download.liliwiki.com/toolbox/themezer-layouts.zip`) at run time; it is not bundled. Chosen layouts are written into `.nxtheme` files on the user's card.
- License: Mozilla Public License 2.0. Each layout's author is named in its `layout.json` (`AuthorName`), and the tool shows the author next to every layout and keeps it in the theme it writes.
- The merge rules in `tools/beautify/core/layouts.py` are an independent implementation written to produce the same result as Themezer's layout builder; no Themezer source code is included.

### External packages and firmware

nx-toolbox can download or install packages from URLs configured in the source or by the user. Those downloaded files are not part of this repository and remain subject to their own copyright, licenses, and distribution terms. Their presence in a configured workflow does not mean this repository owns, audits, or endorses them.

This repository is unofficial and is not affiliated with, sponsored by, or endorsed by Nintendo. Nintendo, Nintendo Switch, Atmosphère, and related names and marks belong to their respective owners. Users are responsible for determining whether their intended use and redistribution comply with applicable terms and law.
