"""打包并自测，产物放在 release/。

    .venv\\Scripts\\python build.py              完整打包
    .venv\\Scripts\\python build.py --no-build   只重新自测已有的 dist
    .venv\\Scripts\\python build.py --manifest   只按 release-notes.txt 重写 version.json，安装包不动

产物：
    dist/NXToolbox/                          程序文件夹（开发时直接运行它）
    release/NXToolbox-<版本>.exe             安装程序（Inno Setup），在线更新也下载它
    release/NXToolbox-<版本>-portable.zip    免安装版：同一套文件，解压后双击 NXToolbox.exe
    release/version.json                     更新清单。1.0 读最外层的字段，2.0 读 "v2" 一节

安装程序要用 Inno Setup 7 编译：winget install JRSoftware.InnoSetup，
或者装好后把 ISCC.exe 的完整路径放进环境变量 NXTOOLBOX_ISCC。
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from nxhost.update import parse_notes

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist" / "NXToolbox"
EXE = DIST / "NXToolbox.exe"
RELEASE = ROOT / "release"
WORK = ROOT / "build"
ICON = ROOT / "icon.ico"
INTERNAL = DIST / "_internal"
BUNDLED = ("launcher", "ui", "tools")   # 界面和工具，放进 _internal，安装文件夹里只剩 exe 和 _internal
DOWNLOAD_URL = "https://download.liliwiki.com/toolbox/nx-toolbox.exe"   # 下载站上固定用这个名字
SELFTEST_TIMEOUT = 60
RUNS = 3

APP = json.loads((ROOT / "app.json").read_text(encoding="utf-8"))
VERSION = APP["version"]
SETUP_NAME = f"NXToolbox-{VERSION}.exe"
PORTABLE_NAME = f"NXToolbox-{VERSION}-portable.zip"
ISS = ROOT / "installer" / "nxtoolbox.iss"
ISCC_ENV = "NXTOOLBOX_ISCC"
FILE_LIST = "files.txt"      # 安装程序装完按它核对文件，查出被杀毒软件删掉的

# PyInstaller 只带宿主用到的标准库。工具是之后才加载的，所以要把整个标准库和整个 nxsdk 带上。
STDLIB_SKIP = {"tkinter", "idlelib", "test", "lib2to3", "turtle", "turtledemo", "ensurepip", "venv", "distutils",
               "pydoc_data", "antigravity", "this"}


PRODUCT = "nx-toolbox"   # 写进 exe 属性里的产品名


def version_numbers() -> list[str]:
    """exe 属性里的版本号只能是四段数字：2.0.0-preview.2 → 2.0.0.0。"""
    return (VERSION.split("-")[0].split(".") + ["0"] * 4)[:4]


def version_file(name: str, description: str) -> Path:
    """生成 PyInstaller 用的版本信息文件。exe 属性里的产品名、版本、描述都来自这里。"""
    fixed = ", ".join(str(int(n)) for n in version_numbers())
    strings = {"CompanyName": "Lili", "FileDescription": description, "FileVersion": VERSION,
               "InternalName": name, "LegalCopyright": "Copyright (c) 2026 Lili",
               "OriginalFilename": f"{name}.exe", "ProductName": PRODUCT, "ProductVersion": VERSION}
    table = ", ".join(f"StringStruct({k!r}, {v!r})" for k, v in strings.items())
    text = (f"VSVersionInfo(ffi=FixedFileInfo(filevers=({fixed}), prodvers=({fixed}), mask=0x3f, flags=0x0, "
            f"OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)), "
            f"kids=[StringFileInfo([StringTable('080404B0', [{table}])]), VarFileInfo([VarStruct('Translation', [2052, 1200])])])")
    WORK.mkdir(exist_ok=True)
    target = WORK / f"version-{name}.txt"
    target.write_text(text, encoding="utf-8")
    return target


def pyinstaller(*args: str) -> None:
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
                    "--workpath", str(WORK), "--specpath", str(WORK), *args], check=True)


def build_app() -> None:
    names = sorted(n for n in sys.stdlib_module_names if n not in STDLIB_SKIP and not n.startswith("_"))
    stdlib = [arg for name in names for arg in ("--hidden-import", name, "--collect-submodules", name)]
    # 商店解密原生模块：本地由 native/sphdec/build.sh 编出，不在仓库里。--collect-submodules 只收 .py，dll 要单独带。
    dll = ROOT / "nxsdk" / "_sphdec.dll"
    extra = ["--add-binary", f"{dll}{os.pathsep}nxsdk"] if dll.is_file() else []
    if not extra:
        print("警告：没有 nxsdk/_sphdec.dll，打出来的包不能解密商店软件（先跑 native/sphdec/build.sh）")
    # 放到存储卡上的提取程序（收费工具用），公开仓库里没有
    payload = ROOT / "nxsdk" / "payload"
    if payload.is_dir():
        extra += ["--add-data", f"{payload}{os.pathsep}nxsdk/payload"]
    extra += ["--add-data", f"{ROOT / 'nxsdk' / 'bin'}{os.pathsep}nxsdk/bin"]         # 7-Zip
    extra += ["--exclude-module", "nxsdk.horizon"]           # 收费工具共用的部分，另外编译好再放进去，见 compile_paid()
    pyinstaller("--onedir", "--name", "NXToolbox", "--icon", str(ICON), "--distpath", str(ROOT / "dist"),
                "--version-file", str(version_file("NXToolbox", "NS 工具箱")),
                "--exclude-module", "tkinter", "--collect-submodules", "nxhost", "--collect-submodules", "nxsdk",
                *stdlib, *extra, str(ROOT / "host.py"))
    for name in BUNDLED:
        shutil.copytree(ROOT / name, INTERNAL / name, ignore=shutil.ignore_patterns("__pycache__"))
    for manifest in (INTERNAL / "tools").glob("*/tool.json"):
        if json.loads(manifest.read_text(encoding="utf-8")).get("held"):       # 还没做好的工具，这一版不发布
            shutil.rmtree(manifest.parent)
    compile_paid()
    # 同一个版本号可能重新打包，留一个打包时间让安装程序分得出来
    stamped = {**APP, "build": time.strftime("%Y%m%d%H%M%S")}
    (INTERNAL / "app.json").write_text(json.dumps(stamped, ensure_ascii=False, indent=2), encoding="utf-8")


def compile_paid() -> None:
    """收费工具编译好再放进安装包，不带源码。编译脚本只在私有仓库里；公开仓库里没有收费工具，也就不用编译。"""
    script = ROOT / "scripts" / "compile_paid.py"
    if script.is_file():
        subprocess.run([sys.executable, str(script), str(INTERNAL)], check=True)
    for manifest in (INTERNAL / "tools").glob("*/tool.json"):
        if json.loads(manifest.read_text(encoding="utf-8")).get("paid"):
            left = [p.name for p in manifest.parent.rglob("*.py") if p.name != "__init__.py" and p.stat().st_size > 200]
            if left:
                sys.exit(f"{manifest.parent.name} 里还有源码，不能打包：{left}")
    if left := [p.name for p in (INTERNAL / "nxsdk").rglob("*.py") if p.name != "__init__.py"]:
        sys.exit(f"nxsdk 里还有源码，不能打包：{left}")


def write_file_list() -> None:
    """程序文件夹里每个文件的相对路径，Windows 写法。清单自己不在里面。"""
    target = INTERNAL / FILE_LIST
    names = sorted(str(p.relative_to(DIST)).replace("/", "\\") for p in DIST.rglob("*") if p.is_file() and p != target)
    target.write_text("\r\n".join(names) + "\r\n", encoding="utf-8")


def find_iscc() -> Path:
    candidates = [os.environ.get(ISCC_ENV, ""), shutil.which("ISCC") or ""]
    for base in (os.environ.get("LOCALAPPDATA", "") + r"\Programs", os.environ.get("ProgramFiles", ""),
                 os.environ.get("ProgramFiles(x86)", "")):
        if base:
            candidates.append(rf"{base}\Inno Setup 7\ISCC.exe")
    for path in candidates:
        if path and Path(path).is_file():
            return Path(path)
    sys.exit(f"找不到 Inno Setup 7 的 ISCC.exe。请先 winget install JRSoftware.InnoSetup，"
             f"或者把它的完整路径放进环境变量 {ISCC_ENV}")


def build_setup() -> Path:
    shutil.rmtree(RELEASE, ignore_errors=True)
    RELEASE.mkdir()
    defines = {"AppVersion": VERSION, "VersionNumeric": ".".join(version_numbers()), "SourceDir": str(DIST),
               "OutputDir": str(RELEASE), "OutputBase": SETUP_NAME.removesuffix(".exe"), "IconFile": str(ICON),
               "PortableName": PORTABLE_NAME}
    if platform.architecture()[0] == "64bit":      # 打出来的程序是 64 位的，就只让它装在 64 位系统上
        defines["X64"] = "1"
    subprocess.run([str(find_iscc()), "/Q", *(f"/D{k}={v}" for k, v in defines.items()), str(ISS)], check=True)
    return RELEASE / SETUP_NAME


def build_portable() -> Path:
    """免安装版：程序文件夹原样压进 zip 的 NXToolbox 文件夹里。"""
    target = RELEASE / PORTABLE_NAME
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for path in sorted(DIST.rglob("*")):
            if path.is_file():
                bundle.write(path, (Path(DIST.name) / path.relative_to(DIST)).as_posix())
    return target


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_manifest(setup: Path) -> None:
    notes = (ROOT / "release-notes.txt").read_text(encoding="utf-8").strip()
    today = time.strftime("%Y-%m-%d")
    manifest = {
        # 1.0 只认纯数字的版本号，所以最外层不带 preview 后缀
        "version": VERSION.split("-")[0], "download_url": DOWNLOAD_URL,
        "changelog": f"{VERSION}\n\n{notes}", "release_date": today,
        # notes 是整段文字，旧版原样显示；新版用拆好的要点（headline、highlights、footer、link）
        "v2": {"version": VERSION, "channel": APP.get("channel", "stable"), "date": today, "notes": notes,
               **parse_notes(notes), "url": DOWNLOAD_URL, "sha256": sha256(setup),
               "size": setup.stat().st_size},
    }
    (RELEASE / "version.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def folder_mb(path: Path) -> float:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) / 1048576


def selftest(*args: str) -> dict:
    """启动一次，等页面就绪后自己退出，返回耗时。
    数据放在临时文件夹里：工具关掉时会清理自己的文件，不能清到这台电脑上真在用的（固件、快照、桌面上的线刷文件）。"""
    with tempfile.TemporaryDirectory(prefix="nxtoolbox_selftest_", ignore_cleanup_errors=True) as home:
        (Path(home) / "Desktop").mkdir()
        out = Path(home) / "selftest.json"
        subprocess.run([str(EXE), *args, "--selftest", str(out)], timeout=SELFTEST_TIMEOUT, check=False,
                       env={**os.environ, "USERPROFILE": home, "LOCALAPPDATA": str(Path(home) / "AppData")})
        return json.loads(out.read_text(encoding="utf-8")) if out.exists() else {"error": "窗口没有就绪"}


def main() -> None:
    if "--manifest" in sys.argv:
        write_manifest(RELEASE / SETUP_NAME)
        print(f"已重写 release/version.json（{VERSION}）")
        return
    if "--no-build" not in sys.argv:
        build_app()
        write_file_list()
        write_manifest(build_setup())
        build_portable()
    print(f"\n版本 {VERSION}")
    print(f"程序文件夹 {folder_mb(DIST):.1f} MB")
    for path in sorted(RELEASE.glob("*")):
        if path.suffix in (".exe", ".zip"):
            print(f"  release/{path.name}  {path.stat().st_size / 1048576:.1f} MB  SHA-256 {sha256(path).upper()}")
        else:
            print(f"  release/{path.name}")
    for label, args in (("启动器", ()), ("换包", ("run", "swap"))):
        runs = [selftest(*args) for _ in range(RUNS)]
        print(f"{label}：进程启动到页面就绪 {[r.get('since_process_ms', r.get('error')) for r in runs]} 毫秒")


if __name__ == "__main__":
    main()
