"""项目分层的规矩，谁破坏了这里就失败：

    工具箱（host.py、nxhost/）  ──引用──▶  nxsdk/  ◀──引用──  各工具（tools/<id>/）

- 工具只能引用 nxsdk 和自己的 core，不能引用 nxhost、host，也不能引用别的工具；
- nxsdk 不引用工具箱，也不引用任何工具；
- 工具箱不引用工具的代码（工具是运行时按 tool.json 加载的）。
"""

import ast
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402,F401

ROOT = support.ROOT
HOST_FILES = [ROOT / "host.py", ROOT / "build.py", *sorted((ROOT / "nxhost").glob("*.py"))]
SDK_FILES = sorted((ROOT / "nxsdk").glob("*.py"))
TOOLS = sorted(p.parent for p in (ROOT / "tools").glob("*/tool.json"))
OUR_PACKAGES = {"host", "nxhost", "nxsdk", "core", "tools"}


def imports(path: Path) -> set[str]:
    """这个文件引用了哪些我们自己的顶层包。"""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), str(path))):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        else:
            continue
        found |= {name.split(".")[0] for name in names} & OUR_PACKAGES
    return found


def tool_files(tool: Path) -> list[Path]:
    return sorted(p for p in tool.rglob("*.py") if "__pycache__" not in p.parts)


class Layers(unittest.TestCase):
    def test_tools_only_use_sdk_and_their_own_core(self):
        self.assertTrue(TOOLS)
        for tool in TOOLS:
            for path in tool_files(tool):
                with self.subTest(file=str(path.relative_to(ROOT))):
                    self.assertLessEqual(imports(path), {"nxsdk", "core"})

    def test_tools_do_not_reach_into_other_tools(self):
        """工具的 core 是各自独立的包；也不能拼路径去读别的工具文件夹里的代码。"""
        ids = {t.name for t in TOOLS}
        for tool in TOOLS:
            others = ids - {tool.name}
            for path in tool_files(tool):
                text = path.read_text(encoding="utf-8")
                for other in others:
                    with self.subTest(file=str(path.relative_to(ROOT)), other=other):
                        self.assertNotIn(f"tools/{other}/", text.replace("\\\\", "/").replace("\\", "/"))

    def test_sdk_does_not_use_host_or_tools(self):
        for path in SDK_FILES:
            with self.subTest(file=path.name):
                self.assertLessEqual(imports(path), {"nxsdk"})

    def test_host_does_not_import_tool_code(self):
        for path in HOST_FILES:
            with self.subTest(file=str(path.relative_to(ROOT))):
                self.assertFalse(imports(path) & {"core", "tools"})



class Installer(unittest.TestCase):
    """安装脚本（Inno Setup）和工具箱里写的是同一套名字，改了一边忘了另一边，更新和卸载就认不出来。"""

    ISS = (ROOT / "installer" / "nxtoolbox.iss").read_text(encoding="utf-8")

    def define(self, name: str) -> str:
        found = re.search(rf'^#define {name} "([^"]*)"', self.ISS, re.MULTILINE)
        self.assertIsNotNone(found, name)
        return found.group(1)

    def constant(self, name: str) -> str:
        tree = ast.parse((ROOT / "nxhost" / "install.py").read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
                return ast.literal_eval(node.value) if isinstance(node.value, ast.Constant) else ast.unparse(node.value)
        self.fail(name)

    def test_names_match(self):
        self.assertEqual(self.define("InnoId"), self.constant("INNO_ID"))
        self.assertEqual(self.define("RunningMutex"), self.constant("RUNNING_MUTEX"))
        self.assertEqual(self.define("AppName"), self.constant("APP_NAME"))
        self.assertEqual(self.define("ExeName"), self.constant("EXE_NAME"))
        self.assertEqual(self.define("InnoUninstallKey"),
                         rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{self.constant('INNO_ID')}_is1")

    def test_update_parameter_is_the_one_the_script_reads(self):
        """在线更新传的 /NXUPDATE 要和脚本里认的一致；旧版传的 --install-to 也还要认。"""
        update = (ROOT / "nxhost" / "update.py").read_text(encoding="utf-8")
        self.assertIn('"/NXUPDATE"', update)
        self.assertIn("HasParam('/NXUPDATE')", self.ISS)
        self.assertIn("ParamAfter('--install-to')", self.ISS)

    def test_file_list_name_matches_build(self):
        build = (ROOT / "build.py").read_text(encoding="utf-8")
        name = re.search(r'^FILE_LIST = "([^"]+)"', build, re.MULTILINE).group(1)
        self.assertIn(f"_internal\\{name}", self.ISS)

    def test_build_passes_every_define_the_script_uses(self):
        build = (ROOT / "build.py").read_text(encoding="utf-8")
        defined = set(re.findall(r'^#define (\w+)', self.ISS, re.MULTILINE))
        used = set(re.findall(r'\{#(\w+)\}', self.ISS)) - defined
        for name in sorted(used):
            with self.subTest(define=name):
                self.assertIn(f'"{name}"', build)


class Names(unittest.TestCase):
    def test_host_functions_do_not_shadow_imported_modules(self):
        """函数里给和引用的模块同名的变量赋值，整个函数里那个名字就都成了局部变量，
        用到模块的那一行会报 UnboundLocalError（曾经让启动器打不开）。"""
        for path in HOST_FILES:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            modules = {(a.asname or a.name).split(".")[0] for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))
                       for a in n.names}
            for func in (n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))):
                assigned = {t.id for n in ast.walk(func) if isinstance(n, (ast.Assign, ast.AnnAssign, ast.For, ast.With))
                            for t in ast.walk(n) if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store)}
                with self.subTest(file=path.name, function=func.name):
                    self.assertFalse(assigned & modules)


if __name__ == "__main__":
    unittest.main()
