"""附加功能：照着究极手的菜单脚本在电脑上做（core/ultra.py）、按类别列出设置和下载内容（core/extras.py）、
改设置直接写卡、换包后改回用户的设置、下载内容和整合包一起装。

菜单的写法照着真实的整合包和 my.zip（nswiki 的 hahappify/xlcj/my.zip，2026-12-19）抄的，下载地址换成本机的临时网站。
真实整合包里的整套菜单另外在 test_extras_real.py 里试。
"""

import io
import os
import re
import sys
import threading
import unittest
import zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402
from support import write  # noqa: E402

api = support.load_tool("swap")
from core import card, extras, source, ultra  # noqa: E402
from core.plan import S_EXTRAS_DOWNLOAD, S_EXTRAS_INSTALL, S_INSTALL, S_SNAPSHOT  # noqa: E402

MORE_INI = """;title='在线下载'
[点这刷新一下 - ]
;mini=true
try:
download '{base}/my.zip' /config/ultra/downloads.zip
unzip /config/ultra/downloads.zip /switch/.packages/
del /config/ultra/
refresh package

try:
download 'https://download.liliwiki.com/backup/xlcj/my.zip' /config/ultra/downloads.zip
unzip /config/ultra/downloads.zip /switch/.packages/
del /config/ultra/
refresh package
"""

ENTRY_INI = """[额外文件下载]
[*游戏通用补丁下载]
;mini=true
;mode=forwarder
package_source './Gamepatches/package.ini'

[*amiibo下载]
;mini=true
;mode=forwarder
package_source './amiibo/package.ini'

[*FPS补丁下载]
;mini=true
;mode=forwarder
package_source './FPSLocker/package.ini'

[*大型游戏文件下载]
;mini=true
;mode=forwarder
package_source './game/game.ini'

[大气层相关]
[*在线更新黑白名单]
;mini=true
;mode=forwarder
package_source './list/package.ini'

[*在线更新大气层]
;mini=true
;mode=forwarder
package_source './atmosphere/package.ini'

[以防万一]
[防炸大气层保险]
;mini=true
try:
!path_exists /whitelist.txt
notify "没有黑白名单，请先下载！" 30

try:
touch /update/ready.flag
"""

GAMEPATCHES_INI = """[游戏通用补丁安装器下载]
;mini=true
try:
download '{dead}/Gamepatches.zip' /config/ultra/downloads.zip
unzip /config/ultra/downloads.zip /
del /config/ultra/

try:
download '{base}/plugin/Gamepatches.zip' /config/ultra/downloads.zip
unzip /config/ultra/downloads.zip /
del /config/ultra/

[提示]
[$]
;mode=table
;spacing=1
'一些通用类型的游戏补丁'=''
'需要开启'='SaltyNX，又名底座总成'
''=''
"""

AMIIBO_INI = """[amiibo下载]
;mini=true
try:
download '{base}/plugin/amiibo1.zip' /config/ultra/downloads.zip
unzip /config/ultra/downloads.zip /
del /config/ultra/

[提示]
[$]
;mode=table
'这里的amiibo只是数据包'=''
'数据较大，请耐心等待'=''
"""

FPS_INI = """[FPSLocker 补丁 - 更新]
;mini=true
try:
download '{base}/fpslocker.zip' /config/ultra/downloads.zip
unzip /config/ultra/downloads.zip /config/ultra/
mv /config/ultra/SaltySD/ /SaltySD/
del /config/ultra/
"""

LIST_INI = """[黑白名单下载]
;mini=true
try:
download '{base}/whitelist.txt' /atmosphere/
download '{base}/blacklist.txt' /atmosphere/
touch /whitelist.txt

[提示]
[$]
;mode=table
'黑白名单决定了卡里留哪些东西。'=''
list_file_source '/atmosphere/whitelist.txt'
"""

ONLINE_ROOT_INI = """;title='在线下载'
[额外功能下载]
[*按需要选择]
;mode=forwarder
package_source './download/package.ini'

[应用管理]
[*删除应用]
;mode=forwarder
package_source './Del/package.ini'

[游戏修复]
[*修复游戏报错问题]
;mini=true
;mode=forwarder
package_source './DownGrade/gamedebug.ini'

[相册修改]
[修复商店国内源]
;mini=true
set-ini-val '/config/sphaira/appstoreAPI.ini' 'appstore' 'store_active' 1

[打开时间同步插件]
try:
open /switch/.overlays/QuickNTP.ovl
"""

GAMEDEBUG_INI = """[开始修复]
;mini=true
try:
del /SaltySD/exceptions.txt
download '{base}/plugin/debug.zip' /config/ultra/downloads.zip
unzip /config/ultra/downloads.zip /
del /config/ultra/
reboot
"""

ATMOSPHERE_INI = """[更新大气层]
;mini=true
try:
download '{base}/atmosphere.zip' /config/ultra/Hahappify.zip
unzip /config/ultra/Hahappify.zip /update/
reboot /bootloader/payloads/Fresh_updater.bin
"""


def make_menu(base: str, dead: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in {"More/package.ini": ONLINE_ROOT_INI, "More/download/package.ini": ENTRY_INI, "More/download/Gamepatches/package.ini": GAMEPATCHES_INI,
                           "More/download/amiibo/package.ini": AMIIBO_INI, "More/download/FPSLocker/package.ini": FPS_INI,
                           "More/download/list/package.ini": LIST_INI, "More/DownGrade/gamedebug.ini": GAMEDEBUG_INI,
                           "More/download/atmosphere/package.ini": ATMOSPHERE_INI}.items():
            z.writestr(name, text.format(base=base, dead=dead))
    return buf.getvalue()


def make_zip(path: Path, files: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)


# 签名补丁：很多整合包都自带，「修复游戏报错」下载的也是它
SIGPATCH = ["atmosphere/contents/420000000000000B/exefs.nsp", "atmosphere/contents/420000000000000B/flags/boot2.flag",
            "atmosphere/contents/420000000000000B/toolbox.json", "config/sys-patch/config.ini"]


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        """分段读（只读 zip 末尾的目录，看卡上装没装过）。"""
        found = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
        path = self.translate_path(self.path)
        if not found or not os.path.isfile(path):
            return super().do_GET()
        data = Path(path).read_bytes()
        start, end = int(found[1]), min(int(found[2]) if found[2] else len(data) - 1, len(data) - 1)
        body = data[start:end + 1]
        self.send_response(206)
        self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Web:
    """本机的临时网站，放菜单和附加内容。"""

    def __init__(self, test) -> None:
        self.dir = support.temp_dir(test, "nxextras_web_")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(self.dir)))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        test.addCleanup(self.server.server_close)
        test.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        (self.dir / "my.zip").write_bytes(make_menu(self.base, self.base + "/gone"))
        make_zip(self.dir / "plugin/Gamepatches.zip", {"SaltySD/plugins/Gamepatches/a.elf": "patch",
                                                       "SaltySD/plugins/Gamepatches/": ""})
        make_zip(self.dir / "plugin/amiibo1.zip", {"emuiibo/amiibo/Mario/amiibo.json": "{}",
                                                   "emuiibo/amiibo/Mario/amiibo.flag": ""})
        make_zip(self.dir / "fpslocker.zip", {"SaltySD/plugins/FPSLocker/patches/0100/a.yaml": "fps"})
        make_zip(self.dir / "plugin/debug.zip", {n: "repair" for n in SIGPATCH + ["SaltySD/exceptions.txt"]})
        (self.dir / "whitelist.txt").write_text("JKSV\n", encoding="utf-8")
        (self.dir / "blacklist.txt").write_text("config/old\n", encoding="utf-8")
        (self.dir / "atmosphere.zip").write_bytes(b"x")


# ---------- 「大气层设置」：照着真实整合包的 switch/.packages/More Menu 抄的，删掉了和测试无关的 ----------

SETTINGS = {
    "More Menu/package.ini": """;title='大气层设置'
[大气层设置]
[*USB3.0设置]
;mode=forwarder
package_source './usb/package.ini'

[*充电速度]
;mode=forwarder
package_source './Speed/package.ini'

[*风扇增强]
;mode=forwarder
package_source './curves/Curves Manager.ini'

[*作弊设置]
;mode=forwarder
package_source './cheat/package.ini'

[系统]
[*UTF8路径支持]
;mode=forwarder
package_source './SPC/package.ini'

[*系统入口开关]
;mode=forwarder
package_source './SysLaunch.ini'

[*自启动控制]
;mode=forwarder
package_source './ASM.ini'

[*创建双虚拟入口]
;mode=forwarder
package_source './create/create.ini'

[功能开关]
[极限超频总开关]
;mode=toggle
;toggle_state_condition=path_exists '/atmosphere/kips/hoc.kip'
try:
on:
exec {local_ip}
notify "开不了就是还没有当前版本的极限超频。" 30
exec 极限超频开
set-ini-val /bootloader/ini/payloads.ini 真实安全模式 emummc_force_disable 1

off:
exec {local_ip}
exec 极限超频关

[没虚拟必开]
;mode=toggle?off
on:
set-ini-val /exosphere.ini exosphere blank_prodinfo_sysmmc 1
cp /atmosphere/hosts/emummc.txt /atmosphere/hosts/sysmmc.txt
notify "重启生效" 30

off:
set-ini-val /exosphere.ini exosphere blank_prodinfo_sysmmc 0
del /atmosphere/hosts/sysmmc.txt

[修复补丁]
;mode=toggle
;toggle_state_condition=path_exists '/atmosphere/exefs_patches/nifm_patches/0C4C.ips'
on:
unzip './SPC/Data/sigpatches.zip' /

off:
del /atmosphere/exefs_patches/nifm_patches/
del /bootloader/patches.ini

[说明]
[$]
;mode=table
'修改后'='重启生效'
""",
    "More Menu/boot_package.ini": """[data]
ini_file '/bootloader/hekate_ipl.ini'
set-ini-val './config.ini' hekate num 0
set-ini-val './config.ini' {ini_file(1)} num 1
set-ini-val './config.ini' {ini_file(2)} num 2
set-ini-val './config.ini' {ini_file(3)} num 3
set-ini-val './config.ini' {ini_file(9)} num 0

ini_file './config.ini'
set-ini-val /bootloader/hekate_ipl.ini config autoboot {ini_file({ini_file(*开机默认启动,footer)},num)}
set-ini-val /bootloader/hekate_ipl.ini config autoboot_list 0

[极限超频开]
try:
download '{base}/jxcp/{ams_version}.zip' /config/ultra/downloads.zip
unzip /config/ultra/downloads.zip /
del /config/ultra/

[极限超频关]
del /atmosphere/kips/hoc.kip

[OffOffOffOff]
notify "除正版系统外，至少保持一个开启。" 30
force_failure
""",
    "More Menu/usb/package.ini": """[大气层USB配置]
[USB3.0开关]
;toggle_state_condition=matching_ini_val /atmosphere/config/system_settings.ini usb usb30_force_enabled u8!0x1
;mode=toggle
on:
set-ini-val /atmosphere/config/system_settings.ini usb usb30_force_enabled u8!0x1

off:
set-ini-val /atmosphere/config/system_settings.ini usb usb30_force_enabled u8!0x0

[重启生效]
[立即重启]
reboot
""",
    "More Menu/Speed/package.ini": """[充电速度]
;mode=named_step_trackbar
json_source '[{"name":"[慢速]             1536mA", "value":"u32!0x600"}, {"name":"[默认]              正常", "command":"remove-ini-key", "value":"0"}, {"name":"[快速]              2560mA", "value":"u32!0xA00"}]' name
set-ini-val /atmosphere/config/system_settings.ini psm charge_current_limit_milli_ampere {json_source(*,value)}
{json_source(*,command)} /atmosphere/config/system_settings.ini psm charge_current_limit_milli_ampere
""",
    "More Menu/curves/Curves Manager.ini": """[@预设]
[*自定义曲线]
;mode=forwarder
package_source './Curves Custom.ini'

[超静音 - [默认超静音]]
set-ini-val './config.ini' Preset footer '超静音'
set-ini-val './config.ini' 36°C?D value 0
cp './Curves Boot.ini' './boot_package.ini'
exec boot
refresh

[狂暴风扇 - [风扇策略]]
set-ini-val './config.ini' Preset footer '狂暴风扇'
set-ini-val './config.ini' 36°C?D value 25
cp './Curves Boot.ini' './boot_package.ini'
exec boot
refresh
""",
    "More Menu/curves/Curves Custom.ini": """[@手持]
[手持]
[33°C?H]
;mode=trackbar
;min_value=0
;max_value=255
set-ini-val './config.ini' Preset footer '自定义'
cp './Curves Boot.ini' './boot_package.ini'
exec boot

[@底座]
[底座]
[36°C?D]
;mode=trackbar
;min_value=0
;max_value=255
set-ini-val './config.ini' Preset footer '自定义'
cp './Curves Boot.ini' './boot_package.ini'
exec boot
""",
    "More Menu/curves/Curves Boot.ini": """[boot]
clear hex_sum_cache
ini_file './config.ini'
set-ini-val /atmosphere/config/system_settings.ini tc tskin_rate_table_console 'str!"[[0, 36000, 0, {ini_file(36°C?D,value)}]]"'
set-ini-val /atmosphere/config/system_settings.ini tc tskin_rate_table_handheld 'str!"[[0, 33000, 0, {ini_file(33°C?H,value)}]]"'
del './boot_package.ini'
""",
    "More Menu/curves/config.ini": "[Preset]\nfooter=超静音\n\n[36°C?D]\nvalue=0\n\n[33°C?H]\nvalue=0\n",
    "More Menu/cheat/package.ini": """[金手指记忆功能]
[开启记录上次金手指状态]
;toggle_state_condition=matching_ini_val /atmosphere/config/system_settings.ini atmosphere dmnt_always_save_cheat_toggles u8!0x1
;mode=toggle
on:
set-ini-val /atmosphere/config/system_settings.ini atmosphere dmnt_always_save_cheat_toggles u8!0x1

off:
set-ini-val /atmosphere/config/system_settings.ini atmosphere dmnt_always_save_cheat_toggles u8!0x0

[开启单游戏金手指记忆]
;mode=default
try:
touch /atmosphere/contents/{title_id}/cheats/toggles.txt
""",
    "More Menu/SPC/package.ini": """[UTF8路径支持]
[UTF8路径支持-虚拟系统]
;mode=toggle?off
;visibility_condition=path_exists './Data/utf8.zip'
;toggle_state_condition=matching_ini_val '/bootloader/hekate_ipl.ini' 虚拟系统-中文路径 fsoverlay 'bootloader/fsoverlays/fs.kip'
ini_file '/exosphere.ini'
set-ini-val './config.ini' 8G footer {ini_file(exosphere,enable_mem_mode)}
ini_file './config.ini'
try:
on:
exec {if_version_<(18.5.0,{hos_version},YES,NO)}
exec {ini_file(UTF8路径支持-真实系统,footer)}{ini_file(8G,footer)}
remove-ini-section /bootloader/hekate_ipl.ini 虚拟系统-中文路径
set-ini-val /bootloader/hekate_ipl.ini 虚拟系统-中文路径 emummcforce 1
set-ini-val /bootloader/hekate_ipl.ini 虚拟系统-中文路径 fsoverlay 'bootloader/fsoverlays/fs.kip'

off:
remove-ini-section /bootloader/hekate_ipl.ini 虚拟系统-中文路径

[请等待中文补丁推送更新]
;visibility_condition=!path_exists './Data/utf8.zip'
notify "还没做好，等更新。" 34
""",
    "More Menu/SPC/boot_package.ini": """[NO]
notify "不在该补丁支持的范围内" 34
path_exists ./10086

[null0]
unzip './Data/utf8.zip' /

[null1]
unzip './Data/utf8-8G.zip' /
""",
    "More Menu/SysLaunch.ini": """[系统入口开关]
[虚拟系统]
;mode=toggle
;toggle_state_condition=matching_ini_val '/bootloader/hekate_ipl.ini' 虚拟系统 emummcforce 1
try:
on:
remove-ini-section /bootloader/hekate_ipl.ini 虚拟系统
set-ini-val /bootloader/hekate_ipl.ini 虚拟系统 emummcforce 1
set-ini-val ./config.ini 虚拟系统 footer On
exec data

off:
set-ini-val ./config.ini 虚拟系统 footer Off
ini_file ./config.ini
exec {if_null({ini_file(真实系统,footer)},On)}{if_null({ini_file(虚拟系统,footer)},On)}{if_null({ini_file(虚拟安全模式,footer)},Off)}{if_null({ini_file(真实安全模式,footer)},Off)}
remove-ini-section /bootloader/hekate_ipl.ini 虚拟系统
exec data

[真实系统]
;mode=toggle
;toggle_state_condition=matching_ini_val '/bootloader/hekate_ipl.ini' 真实系统 emummc_force_disable 1
try:
on:
remove-ini-section /bootloader/hekate_ipl.ini 真实系统
set-ini-val /bootloader/hekate_ipl.ini 真实系统 emummc_force_disable 1
set-ini-val ./config.ini 真实系统 footer On
exec data

off:
set-ini-val ./config.ini 真实系统 footer Off
ini_file ./config.ini
exec {if_null({ini_file(真实系统,footer)},On)}{if_null({ini_file(虚拟系统,footer)},On)}{if_null({ini_file(虚拟安全模式,footer)},Off)}{if_null({ini_file(真实安全模式,footer)},Off)}
remove-ini-section /bootloader/hekate_ipl.ini 真实系统
exec data
""",
    "More Menu/ASM.ini": """[自动进入系统]
;mode=toggle
on:
set-ini-val /bootloader/hekate_ipl.ini config autoboot 0
set-ini-val './config.ini' *开机默认启动 footer hekate

off:
set-ini-val /bootloader/hekate_ipl.ini config autoboot 0
set-ini-val /bootloader/hekate_ipl.ini config autoboot_list 0
set-ini-val './config.ini' *开机默认启动 footer hekate
notify "开机时将显示系统选择页面" 21

[*开机默认启动]
ini_file_source /bootloader/hekate_ipl.ini
filter config
filter 重装大气层
set-footer {ini_file_source(*)}
set-ini-val './config.ini' *开机默认启动 footer {ini_file_source(*)}
exec data
set-ini-val ./config.ini 自动进入系统 footer On
refresh-return
""",
    "More Menu/create/create.ini": """[*选择虚拟系统]
file_source '/emuMMC/*/'
set-footer '{file_name}'
""",
    "More Menu/create/name.txt": "{hos_version}虚拟\n1号虚拟\n2号虚拟\n",
}

HEKATE = """[config]
autoboot=0
autoboot_list=0
bootwait=0

[虚拟系统]
pkg3=atmosphere/package3
emummcforce=1

[真实系统]
pkg3=atmosphere/package3
emummc_force_disable=1

[正版系统]
stock=1
"""

SYSTEM_SETTINGS = "[usb]\r\nusb30_force_enabled=u8!0x1\r\n\r\n[atmosphere]\r\nfatal_auto_reboot_interval=u64!0x2710\r\n"


def lay_settings(root: Path, base: str = "http://127.0.0.1:9") -> None:
    """一张装好了整合包的卡：hekate、大气层的设置文件，和「大气层设置」的菜单。"""
    for rel, text in SETTINGS.items():
        write(root, f"switch/.packages/{rel}", text.replace("{base}", base))
    write(root, "bootloader/hekate_ipl.ini", HEKATE)
    write(root, "atmosphere/config/system_settings.ini", SYSTEM_SETTINGS)
    write(root, "exosphere.ini", "[exosphere]\nenable_mem_mode=0\nblank_prodinfo_sysmmc=0\n")
    write(root, "atmosphere/hosts/emummc.txt", "127.0.0.1 *nintendo*")
    write(root, "atmosphere/package3", b"PK31" + bytes(0x34) + bytes([0, 0, 0, 21]) + bytes([0, 1, 10, 1]))
    make_zip(root / "switch/.packages/More Menu/SPC/Data/utf8.zip", {"bootloader/fsoverlays/fs.kip": "kip"})
    make_zip(root / "switch/.packages/More Menu/SPC/Data/sigpatches.zip",
             {"atmosphere/exefs_patches/nifm_patches/0C4C.ips": "ips", "bootloader/patches.ini": "[p]"})


def disk_of(root: Path, fetch=None) -> ultra.Disk:
    return ultra.Disk(ultra.Base(str(root)), str(root.parent / (root.name + "_work")), fetch)


class UltraTest(unittest.TestCase):
    """照做究极手脚本的那些规矩。"""

    def setUp(self):
        self.root = support.temp_dir(self, "nxultra_")

    def run_lines(self, text: str, disk=None, here="switch/.packages/More Menu", **env):
        disk = disk or disk_of(self.root)
        ultra.Runner(disk, env).run([l for l in text.strip().splitlines() if l.strip()], here)
        return disk

    def test_ini_edit_keeps_the_rest(self):
        ini = ultra.IniText("; 注释\r\n[usb]\r\nusb30_force_enabled = u8!0x1\r\n\r\n[tc]\r\na=1".encode())
        ini.set("usb", "usb30_force_enabled", "u8!0x0")
        ini.set("tc", "b", "2")
        ini.set("psm", "x", "1")
        self.assertEqual(ini.encode().decode(), "; 注释\r\n[usb]\r\nusb30_force_enabled=u8!0x0\r\n\r\n[tc]\r\na=1\r\nb=2\r\n\r\n[psm]\r\nx=1",
                         "换行符、注释、最后没有换行都照旧")
        ini.remove_section("tc")
        ini.remove_key("usb", "usb30_force_enabled")
        self.assertEqual(ini.encode().decode(), "; 注释\r\n[usb]\r\n\r\n[psm]\r\nx=1")
        self.assertTrue(ultra.same_value("u32!0x00000A00", "u32!0xa00"))
        self.assertFalse(ultra.same_value("u8!0x1", "u32!0x1"))

    def test_try_rolls_back_and_reports(self):
        write(self.root, "a.ini", "[s]\nk=old\n")
        disk = self.run_lines("""
try:
set-ini-val /a.ini s k first
notify "第一段不行" 30
path_exists /nope
try:
set-ini-val /a.ini s k second
""")
        self.assertEqual(ultra.ini_get(disk.read_text("a.ini"), "s", "k"), "second", "第一段改的退回去，用第二段")
        with self.assertRaises(ultra.Failure) as caught:
            self.run_lines("try:\nnotify \"至少保持一个开启\" 30\nforce_failure\ntry:\npath_exists /nope")
        self.assertIn("至少保持一个开启", str(caught.exception))

    def test_placeholders(self):
        write(self.root, "h.ini", "[config]\nnum=1\n\n[虚拟系统]\nx=1\n\n[真实系统]\nx=2\n")
        write(self.root, "switch/.packages/More Menu/boot_package.ini",
              "[A21.0.0]\ntouch /ok.flag\n\n[YES]\ntouch /yes.flag\n")
        disk = self.run_lines("""
ini_file /h.ini
set-ini-val /out.ini r first {ini_file({math({ini_file(config,num)}+1,ture)})}
set-ini-val /out.ini r none {if_null({ini_file(无,键)},空)}
exec A{hos_version}
exec {if_version_<(18.5.0,{hos_version},YES,NO)}
""", hos_version="21.0.0")
        out = disk.read_text("out.ini")
        self.assertEqual(ultra.ini_get(out, "r", "first"), "真实系统", "{ini_file(2)} 是第 3 节的名字")
        self.assertEqual(ultra.ini_get(out, "r", "none"), "空")
        self.assertTrue(disk.is_file("ok.flag") and disk.is_file("yes.flag"))
        with self.assertRaises(ultra.Unsupported):
            self.run_lines("touch /atmosphere/contents/{title_id}/x")

    def test_disk_result(self):
        write(self.root, "config/ultra/old.bin", "o")
        write(self.root, "atmosphere/contents/0100/cheats/toggles.txt", "t")
        write(self.root, "atmosphere/contents/0200/cheats/toggles.txt", "t")
        write(self.root, "Ultra Tuner/a.txt", "a")
        disk = self.run_lines("""
del /config/ultra/
set-ini-val /config/ultra/new.ini s k v
del /atmosphere/contents/*/cheats/toggles.txt
mv '/Ultra Tuner' /moved/
cp /config/ultra/new.ini /copy.ini
""", here="")
        result = disk.result()
        self.assertEqual(sorted(result.removes), ["Ultra Tuner", "atmosphere/contents/0100/cheats/toggles.txt",
                                                  "atmosphere/contents/0200/cheats/toggles.txt", "config/ultra"])
        self.assertEqual(sorted(w.rel for w in result.writes), ["config/ultra/new.ini", "copy.ini", "moved/Ultra Tuner/a.txt"],
                         "先删整个文件夹再写里面的新文件")


class CatalogTest(unittest.TestCase):
    """按类别列出来、读出卡上现在的状态。"""

    def setUp(self):
        self.root = support.temp_dir(self, "nxcat_")
        lay_settings(self.root)
        self.disk = disk_of(self.root)
        self.catalog = extras.build(self.disk, {})
        self.items = {i.title: i for i in self.catalog.items}

    def test_groups_and_values(self):
        groups = {g["name"]: [i["title"] for i in g["items"]] for g in self.catalog.groups(self.disk)}
        heads: dict[str, list[str]] = {}
        for item in next(g for g in self.catalog.groups(self.disk) if g["name"] == "大气层设置")["items"]:
            heads.setdefault(item["head"], []).append(item["title"])
        self.assertEqual(list(groups)[0], "大气层设置", "照整合包的菜单分：大气层设置在最前面")
        self.assertEqual(list(heads), ["常用", "系统", "功能开关"], "按那一页的小标题分块，第一段叫「常用」")
        self.assertEqual(heads["常用"], ["USB 3.0", "充电速度", "33°C", "36°C", "风扇曲线", "金手指记忆", "金手指默认开启"])
        self.assertEqual(heads["系统"], ["中文补丁：虚拟系统", "虚拟系统入口", "真实系统入口", "开机自动进入",
                                       "开机画面停留时间", "报错后自动重启", "自建虚拟系统入口"], "看不到的「请等待中文补丁」不列")
        self.assertEqual(heads["功能开关"], ["极限超频", "没虚拟必开", "修复补丁"])
        self.assertEqual(self.catalog.skipped, [], "滑块、单游戏金手指、创建双虚拟入口工具箱都另外做了；「立即重启」这种主机操作不提")
        value = {t: i.value(self.disk) for t, i in self.items.items()}
        self.assertEqual(value["USB 3.0"], True)
        self.assertEqual(value["极限超频"], False)
        self.assertEqual(value["没虚拟必开"], False, "没有条件的开关看 footer，没有就按 toggle?off")
        self.assertEqual(value["充电速度"], "[默认]              正常", "没有这个键就是「删掉这个键」的那一项")
        self.assertEqual(value["风扇曲线"], "超静音")
        self.assertEqual(value["开机自动进入"], "不自动进入")
        self.assertEqual(value["开机画面停留时间"], "不停留")
        self.assertEqual(value["报错后自动重启"], "10 秒")
        self.assertEqual([c.label for c in self.items["开机自动进入"].choices(self.disk)], ["不自动进入", "虚拟系统", "真实系统", "正版系统"])

    def test_fan_curve_page(self):
        points = {(i.part, i.title): i for i in self.catalog.items if i.kind == "number"}
        self.assertEqual(sorted(points), [("底座", "36°C"), ("手持", "33°C")])
        point = points[("手持", "33°C")]
        self.assertEqual((point.sub, point.group, point.low, point.high), ("自定义风扇曲线", "大气层设置", 0, 255))
        self.assertEqual(point.value(self.disk), 0)
        self.assertTrue(point.conflicts(self.items["风扇曲线"]), "拖了滑块，风扇曲线的预设就不再记")
        self.assertFalse(point.accepts(256) or point.accepts(True) or point.accepts("1"))

    def test_without_settings_menu(self):
        empty = support.temp_dir(self, "nxcat_empty_")
        catalog = extras.build(disk_of(empty), {})
        self.assertFalse(catalog.settings)
        self.assertEqual(catalog.items, [], "卡上没有整合包时不列设置")

    def test_package_menu_without_card(self):
        """没插卡时用整合包里带的菜单，先列出有哪些设置，但读不出状态。"""
        pkg = package_zip(support.temp_dir(self, "nxcat_pkg_") / "atmosphere.zip", "http://127.0.0.1:9")
        listing = source.list_local(str(pkg))
        self.assertIn("switch/.packages/more menu/package.ini", listing.menu_texts)
        disk = ultra.Disk(ultra.Base(None), str(support.temp_dir(self, "nxcat_work_")))
        catalog = extras.build(disk, listing.menu_texts)
        self.assertTrue(catalog.settings)
        items = {i["title"]: i for g in catalog.groups(disk, values=False) for i in g["items"]}
        for title in ("USB 3.0", "风扇曲线", "开机画面停留时间", "报错后自动重启"):
            self.assertIn(title, items)
        self.assertEqual([c["label"] for c in items["开机画面停留时间"]["choices"]], ["不停留", "1 秒", "2 秒", "3 秒", "5 秒"])
        self.assertFalse([t for t, i in items.items() if "value" in i], "卡上的状态读不到，不给当前值")


def apply_on(root: Path, tweaks: dict, fetch=None, env=None) -> list[str]:
    disk = disk_of(root, fetch)
    catalog = extras.build(disk, {})
    done = extras.apply(catalog, extras.Picks(tweaks=tweaks), disk, env or {"ams_version": "1.10.1", "hos_version": "21.0.0"})
    result = disk.result()
    for rel in result.removes:
        target = root / rel
        if target.is_dir():
            import shutil
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
    for w in result.writes:
        target = root / w.rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(zipfile.ZipFile(w.path).read(w.member) if w.member else Path(w.path).read_bytes() if w.path else b"")
    return done


def ids(root: Path) -> dict:
    disk = disk_of(root)
    return {i.title: i.id for i in extras.build(disk, {}).items}


class ApplyTest(unittest.TestCase):
    """照做的结果和主机上点一下一样。"""

    def setUp(self):
        self.root = support.temp_dir(self, "nxapply_")
        lay_settings(self.root)
        self.ids = ids(self.root)

    def hekate(self, section, key):
        return ultra.ini_get((self.root / "bootloader/hekate_ipl.ini").read_text(encoding="utf-8"), section, key)

    def test_simple_settings(self):
        done = apply_on(self.root, {self.ids["USB 3.0"]: False, self.ids["充电速度"]: "[快速]              2560mA",
                                    self.ids["开机画面停留时间"]: "3 秒", self.ids["报错后自动重启"]: "10 秒"})
        self.assertEqual(done, ["USB 3.0", "充电速度", "开机画面停留时间"], "和卡上一样的不改")
        settings = (self.root / "atmosphere/config/system_settings.ini").read_bytes().decode()
        self.assertIn("usb30_force_enabled=u8!0x0\r\n", settings, "原来的换行符")
        self.assertIn("[psm]\r\ncharge_current_limit_milli_ampere=u32!0xA00", settings)
        self.assertEqual(self.hekate("config", "bootwait"), "3")
        speed = (self.root / "switch/.packages/More Menu/Speed/config.ini").read_text(encoding="utf-8")
        self.assertIn("index=2", speed, "究极手的菜单里也显示选了这一项")
        apply_on(self.root, {self.ids["充电速度"]: "[默认]              正常"})
        self.assertNotIn("charge_current_limit", (self.root / "atmosphere/config/system_settings.ini").read_text())

    def test_boot_entries_and_autoboot(self):
        apply_on(self.root, {self.ids["开机自动进入"]: "真实系统"})
        self.assertEqual(self.hekate("config", "autoboot"), "2")
        apply_on(self.root, {self.ids["虚拟系统入口"]: False})
        self.assertIsNone(self.hekate("虚拟系统", "emummcforce"))
        self.assertEqual(self.hekate("config", "autoboot"), "1", "删了一个入口，自动进入的序号跟着改")
        with self.assertRaises(ultra.Failure) as caught:
            apply_on(self.root, {self.ids["真实系统入口"]: False})
        self.assertIn("至少保持一个开启", str(caught.exception))
        self.assertEqual(self.hekate("真实系统", "emummc_force_disable"), "1", "没做成就什么都不改")
        apply_on(self.root, {self.ids["开机自动进入"]: "不自动进入"})
        self.assertEqual(self.hekate("config", "autoboot"), "0")

    def test_chinese_path_and_patches(self):
        # 照整合包原来的做法：另加一个「虚拟系统-中文路径」启动项，原来的入口不动；排在「虚拟系统」后面
        apply_on(self.root, {self.ids["中文补丁：虚拟系统"]: True, self.ids["修复补丁"]: True, self.ids["没虚拟必开"]: True})
        hekate = self.root / "bootloader/hekate_ipl.ini"
        self.assertEqual(self.hekate("虚拟系统-中文路径", "fsoverlay"), "bootloader/fsoverlays/fs.kip")
        self.assertIsNone(self.hekate("虚拟系统", "fsoverlay"), "原来的入口不动")
        names = [n for n, _ in ultra.ini_sections(hekate.read_text(encoding="utf-8"))]
        self.assertEqual(names.index("虚拟系统-中文路径"), names.index("虚拟系统") + 1, "紧跟在虚拟系统后面")
        self.assertEqual((self.root / "bootloader/fsoverlays/fs.kip").read_text(), "kip", "按 8G 和另一个开关选的 zip")
        self.assertTrue((self.root / "atmosphere/exefs_patches/nifm_patches/0C4C.ips").is_file())
        self.assertEqual((self.root / "atmosphere/hosts/sysmmc.txt").read_text(), "127.0.0.1 *nintendo*")
        footer = (self.root / "switch/.packages/More Menu/config.ini").read_text(encoding="utf-8")
        self.assertIn("[没虚拟必开]\nfooter=On", footer, "没有条件的开关，状态记在究极手的 config.ini")
        disk = disk_of(self.root)
        values = {i.title: i.value(disk) for i in extras.build(disk, {}).items}
        self.assertEqual((values["中文补丁：虚拟系统"], values["修复补丁"], values["没虚拟必开"]), (True, True, True))
        apply_on(self.root, {self.ids["修复补丁"]: False, self.ids["没虚拟必开"]: False, self.ids["中文补丁：虚拟系统"]: False})
        self.assertNotIn("[虚拟系统-中文路径]", hekate.read_text(encoding="utf-8"), "关掉就删掉那个启动项")
        self.assertEqual(self.hekate("虚拟系统", "emummcforce"), "1")
        self.assertFalse((self.root / "atmosphere/exefs_patches/nifm_patches").exists())
        self.assertFalse((self.root / "atmosphere/hosts/sysmmc.txt").exists())

    def test_old_system_refused(self):
        with self.assertRaises(ultra.Failure) as caught:
            apply_on(self.root, {self.ids["中文补丁：虚拟系统"]: True}, env={"ams_version": "1.7.0", "hos_version": "17.0.0"})
        self.assertIn("不在该补丁支持的范围内", str(caught.exception))
        self.assertIsNone(self.hekate("虚拟系统-中文路径", "fsoverlay"))

    def test_entries_in_order(self):
        """启动菜单按 虚拟系统、虚拟系统-中文路径、虚拟安全模式、真实系统、真实系统-中文路径、真实安全模式、正版系统 排，别的跟在后面；开机自动进入跟着同一个启动项走。"""
        apply_on(self.root, {self.ids["真实系统入口"]: False})
        apply_on(self.root, {self.ids["开机自动进入"]: "正版系统"})
        apply_on(self.root, {self.ids["真实系统入口"]: True})
        text = (self.root / "bootloader/hekate_ipl.ini").read_text(encoding="utf-8")
        self.assertEqual([n for n, _ in ultra.ini_sections(text)], ["config", "虚拟系统", "真实系统", "正版系统"], "重新打开的入口不排到最后")
        self.assertEqual(self.hekate("config", "autoboot"), "3", "自动进入的还是正版系统")
        messy = ("[config]\r\nautoboot=2\r\nautoboot_list=0\r\n\r\n[修复休眠关机问题]\r\npayload=a.bin\r\n\r\n[正版系统]\r\nstock=1\r\n"
                 "[真实安全模式]\r\nemummc_force_disable=1\r\n\r\n[虚拟安全模式]\r\nemummcforce=1\r\n\r\n[虚拟系统]\r\nemummcforce=1\r\n"
                 "\r\n[真实系统]\r\nemummc_force_disable=1\r\n\r\n[真实系统-中文路径]\r\nfsoverlay=x\r\n\r\n[虚拟系统-中文路径]\r\nfsoverlay=x\r\n")
        write(self.root, "bootloader/hekate_ipl.ini", messy)
        disk = disk_of(self.root)
        extras.order_entries(disk)
        text = disk.read_text("bootloader/hekate_ipl.ini")
        self.assertEqual([n for n, _ in ultra.ini_sections(text)],
                         ["config", "虚拟系统", "虚拟系统-中文路径", "虚拟安全模式", "真实系统", "真实系统-中文路径", "真实安全模式", "正版系统",
                          "修复休眠关机问题"])
        self.assertEqual(ultra.ini_get(text, "config", "autoboot"), "7", "原来第 2 项是正版系统，现在是第 7 项")
        self.assertIn("\r\n\r\n[虚拟安全模式]\r\nemummcforce=1\r\n\r\n[真实系统]", text, "换行照原来的，节之间空一行")

    def test_fan_preset(self):
        apply_on(self.root, {self.ids["风扇曲线"]: "狂暴风扇"})
        settings = (self.root / "atmosphere/config/system_settings.ini").read_text(encoding="utf-8")
        self.assertIn('tskin_rate_table_console=str!"[[0, 36000, 0, 25]]"', settings)
        self.assertFalse((self.root / "switch/.packages/More Menu/curves/boot_package.ini").exists(), "脚本自己删掉的临时文件")
        disk = disk_of(self.root)
        self.assertEqual(extras.build(disk, {}).find(self.ids["风扇曲线"]).value(disk), "狂暴风扇")

    def test_cheats_on_by_default(self):
        """工具箱自己加的开关：金手指默认开启。"""
        apply_on(self.root, {self.ids["金手指默认开启"]: True})
        self.assertIn("dmnt_cheats_enabled_by_default=u8!0x1", (self.root / "atmosphere/config/system_settings.ini").read_text(encoding="utf-8"))
        disk = disk_of(self.root)
        self.assertTrue(extras.build(disk, {}).find(self.ids["金手指默认开启"]).value(disk))
        apply_on(self.root, {self.ids["金手指默认开启"]: False})
        self.assertIn("dmnt_cheats_enabled_by_default=u8!0x0", (self.root / "atmosphere/config/system_settings.ini").read_text(encoding="utf-8"))

    def test_fan_curve_points(self):
        ids = {(i.part, i.title): i.id for i in extras.build(disk_of(self.root), {}).items if i.kind == "number"}
        apply_on(self.root, {ids[("底座", "36°C")]: 100, ids[("手持", "33°C")]: 40})
        text = (self.root / "atmosphere/config/system_settings.ini").read_text(encoding="utf-8")
        self.assertIn('tskin_rate_table_console=str!"[[0, 36000, 0, 100]]"', text)
        self.assertIn('tskin_rate_table_handheld=str!"[[0, 33000, 0, 40]]"', text)
        disk = disk_of(self.root)
        catalog = extras.build(disk, {})
        self.assertEqual(catalog.find(ids[("底座", "36°C")]).value(disk), 100)
        self.assertEqual(catalog.find(self.ids["风扇曲线"]).value(disk), "自定义")
        apply_on(self.root, {self.ids["风扇曲线"]: "超静音"})
        disk = disk_of(self.root)
        self.assertEqual(extras.build(disk, {}).find(ids[("底座", "36°C")]).value(disk), 0, "选了预设，曲线回到预设的值")

    def test_virtual_entries(self):
        (self.root / "emuMMC/RAW1").mkdir(parents=True)
        (self.root / "emuMMC/SD00").mkdir(parents=True)
        disk = disk_of(self.root)
        item = extras.build(disk, {}).find(self.ids["自建虚拟系统入口"])
        self.assertEqual(item.public(disk)["folders"], ["RAW1", "SD00"])
        self.assertEqual(item.public(disk)["names"], ["1号虚拟", "2号虚拟"], "带主机变量的名字不列")
        self.assertEqual(item.value(disk), [])
        apply_on(self.root, {item.id: [{"name": "2号虚拟", "folder": "SD00"}, {"name": "1号虚拟", "folder": "RAW1"}]})
        self.assertEqual(self.hekate("2号虚拟", "emupath"), "emuMMC/SD00")
        self.assertEqual(self.hekate("1号虚拟", "emummcforce"), "1")
        self.assertEqual(self.hekate("虚拟系统", "emummcforce"), "1", "整合包自带的入口不动")
        disk = disk_of(self.root)
        self.assertEqual(extras.build(disk, {}).find(item.id).value(disk),
                         [{"name": "1号虚拟", "folder": "RAW1"}, {"name": "2号虚拟", "folder": "SD00"}])
        apply_on(self.root, {item.id: [{"name": "1号虚拟", "folder": "RAW1"}]})
        self.assertIsNone(self.hekate("2号虚拟", "emupath"), "去掉的入口从 hekate 里删掉")
        self.assertEqual(self.hekate("1号虚拟", "emupath"), "emuMMC/RAW1")
        with self.assertRaises(ultra.Failure):
            apply_on(self.root, {item.id: [{"name": "3号", "folder": "NOPE"}]})
        self.assertFalse(item.accepts([{"name": "a[b]", "folder": "RAW1"}]))
        self.assertFalse(item.accepts([{"name": "a", "folder": "../x"}]))

    def test_cheats_per_game(self):
        tid = "0100ABCD00010000"
        write(self.root, f"atmosphere/contents/{tid}/cheats/0123456789ABCDEF.txt", "[x]\n")
        write(self.root, "atmosphere/contents/0100000000001000/exefs/main", "")
        disk = disk_of(self.root)
        games = [i for i in extras.build(disk, {}).items if i.sub == "单游戏金手指记忆"]
        self.assertEqual([(g.title, g.group, g.desc) for g in games], [(tid, "大气层设置", "1 个金手指文件")], "只列有金手指的游戏")
        self.assertFalse(games[0].value(disk))
        apply_on(self.root, {games[0].id: True})
        self.assertTrue((self.root / f"atmosphere/contents/{tid}/cheats/toggles.txt").exists())
        apply_on(self.root, {games[0].id: False})
        self.assertFalse((self.root / f"atmosphere/contents/{tid}/cheats/toggles.txt").exists())
        self.assertTrue((self.root / f"atmosphere/contents/{tid}/cheats/0123456789ABCDEF.txt").exists())

    def test_installed_apps(self):
        """「删除应用」：卡上装了的才列，带上商店的版本；删的时候连商店记录一起删。「删除其它杂项」拆成每项一个。"""
        texts = {
            "switch/.packages/more/package.ini": "[应用管理]\n[*删除应用]\n;mode=forwarder\npackage_source './Del/package.ini'\n\n"
                                                 "[*大型游戏文件下载]\n;mode=forwarder\npackage_source './game/game.ini'\n",
            "switch/.packages/more/del/package.ini": "[*删除后台程序]\n;mode=forwarder\npackage_source './ovl.ini'\n\n"
                                                     "[*删除其它杂项]\njson_file_source './misc.json' name\ndel {json_file_source(*,path1)}\ndel {json_file_source(*,path2)}\n",
            "switch/.packages/more/del/ovl.ini": """[时间同步 - 删除]
;visibility_condition=path_exists /switch/.overlays/QuickNTP.ovl
json_file '/switch/.packages/More/Dlm/repo.json'
remove-ini-section '/config/ultrahand/NroVersion.ini' '时间同步-究极手插件'
del /switch/.overlays/QuickNTP.ovl
del /switch/appstore/.get/packages/{json_file(packages,title='时间同步-究极手插件',name)}/

[金手指 - 删除]
;visibility_condition=path_exists /switch/.overlays/EdiZon.ovl
del /switch/.overlays/EdiZon.ovl
""",
            "switch/.packages/more/del/misc.json": '[{"name": "虚拟amiibo文件 - 删除", "path1": "/emuiibo/"}, {"name": "DNF - 删除", "path1": "/switch/Frostbite2D/"}]',
            "switch/.packages/more/dlm/repo.json": '{"packages": [{"title": "时间同步-究极手插件", "name": "QuickNTP", "version": "1.5"}]}',
        }
        write(self.root, "switch/.overlays/QuickNTP.ovl", "x")
        write(self.root, "switch/appstore/.get/packages/QuickNTP/info.json", "{}")
        write(self.root, "emuiibo/amiibo/a.json", "{}")
        write(self.root, "config/ultrahand/NroVersion.ini", "[时间同步-究极手插件]\nold=1.4\nfooter=无更新\n")
        disk = disk_of(self.root)
        catalog = extras.build(disk, texts)
        apps = {i.title: i for i in catalog.items if i.remove}
        self.assertEqual(list(apps), ["时间同步", "虚拟amiibo文件"], "没装的（金手指、DNF）不列")
        self.assertEqual(apps["时间同步"].desc, "有新版本：装的是 1.4，商店里是 1.5")
        self.assertEqual(apps["时间同步"].group, "应用管理")
        self.assertEqual((catalog.missing, catalog.skipped), ([], []), "大型游戏文件下载上游一直是空的：不列、也不提")
        done = extras.apply(catalog, extras.Picks(actions=[apps["时间同步"].id, apps["虚拟amiibo文件"].id]), disk, {}, texts)
        self.assertEqual(done, ["时间同步", "虚拟amiibo文件"])
        result = disk.result()
        self.assertEqual(sorted(result.removes), ["emuiibo", "switch/.overlays/QuickNTP.ovl", "switch/appstore/.get/packages/QuickNTP"])
        self.assertEqual([w.rel for w in result.writes], ["config/ultrahand/NroVersion.ini"], "商店的版本记录也删掉")

    def test_overclock_downloads_for_this_version(self):
        asked = []

        def fetch(url):
            asked.append(url)
            path = self.root.parent / (self.root.name + "_hoc.zip")
            make_zip(path, {"atmosphere/kips/hoc.kip": "hoc"})
            return str(path)

        apply_on(self.root, {self.ids["极限超频"]: True}, fetch)
        self.assertEqual(asked, ["http://127.0.0.1:9/jxcp/1.10.1.zip"], "按要装的大气层版本下载")
        self.assertEqual((self.root / "atmosphere/kips/hoc.kip").read_text(), "hoc")
        self.assertFalse((self.root / "config/ultra").exists())

        apply_on(self.root, {self.ids["极限超频"]: False})
        self.assertFalse((self.root / "atmosphere/kips/hoc.kip").exists())

        # 现在的极限超频装的是 loader.kip（菜单只认 hoc.kip）：工具箱也认它，关的时候一起删
        def loader(url):
            path = self.root.parent / (self.root.name + "_loader.zip")
            make_zip(path, {"atmosphere/kips/loader.kip": "oc"})
            return str(path)

        apply_on(self.root, {self.ids["极限超频"]: True}, loader)
        disk = disk_of(self.root)
        self.assertTrue(extras.build(disk, {}).find(self.ids["极限超频"]).value(disk), "装的是 loader.kip 也算开着")
        apply_on(self.root, {self.ids["极限超频"]: False})
        self.assertFalse((self.root / "atmosphere/kips/loader.kip").exists())

        def gone(url):
            raise ultra.Failure("HTTP 404")

        with self.assertRaises(ultra.Failure) as caught:
            apply_on(self.root, {self.ids["极限超频"]: True}, gone)
        self.assertIn("HTTP 404", str(caught.exception))
        self.assertIn("还没有当前版本的极限超频", str(caught.exception), "带上脚本自己的提示")


# ---------- 接口：页面上改设置、勾下载内容，换包时一起做 ----------

def flat(listing: dict) -> dict:
    return {i["title"]: i for g in listing["groups"] for i in g["items"]}


class InstallTest(unittest.TestCase):
    """下载内容真正装一次：只装下载内容、和整合包一起装、坏线路换下一条、快照能把覆盖的放回去。"""

    def setUp(self):
        self.web = Web(self)
        self.root = support.temp_dir(self, "nxextras_card_")
        write(self.root, "atmosphere/package3", b"PK31" + bytes(60))
        write(self.root, "emuiibo/amiibo/Mario/amiibo.json", "old mario")
        write(self.root, "switch/.packages/More/package.ini", MORE_INI.format(base=self.web.base))
        os.environ[card.FAKE_SD_ENV] = str(self.root)
        self.addCleanup(os.environ.pop, card.FAKE_SD_ENV, None)
        api.use_source("none")
        api._save(groups={}, user={}, patch_ids=[], snapshot=True, extras=[], tweaks={}, defaults_next=False)
        self.card = str(self.root)
        self.addCleanup(lambda: api._save(extras=[], user={}, tweaks={}, defaults_next=False))
        api.set_rules(self.card, ["atmosphere", "emuiibo", "switch"], True)   # 卡上的都留着，这里只看附加功能

    def pick(self, *titles):
        listing = api.extras(self.card, reload=True)
        self.assertEqual(listing["error"], "", listing)
        items = flat(listing)
        for title in titles:
            api.set_extra(items[title]["id"], True)
        return items

    def run_plan(self):
        from test_swap import wait
        plan = api.plan(self.card)
        started = api.start(self.card, plan["totals"]["delete"])
        self.assertTrue(started.get("ok"), started)
        state = wait()
        self.assertIsNone(state["error"], state)
        return plan, started, state

    def test_menu(self):
        listing = api.extras(self.card, reload=True)
        self.assertEqual(api._menu_url, self.web.base + "/my.zip", "菜单地址从卡上的整合包里读")
        self.assertFalse(listing["settings"], "卡上没有「大气层设置」，只有下载内容")
        groups = {g["name"]: [i["title"] for i in g["items"]] for g in listing["groups"]}
        self.assertEqual(groups, {"额外功能下载": ["游戏通用补丁", "amiibo", "FPS补丁", "在线更新黑白名单", "防炸大气层保险"],
                                  "游戏和相册": ["修复游戏报错", "修复商店国内源"]},
                         "「点这刷新一下」「打开时间同步插件」「在线更新大气层」不算")
        self.assertEqual(listing["skipped"], [])
        self.assertEqual(listing["missing"], ["删除应用"], "菜单里有入口、指向的页不在；大型游戏文件下载不提")
        self.assertEqual(flat(listing)["修复商店国内源"]["head"], "相册修改")
        items = flat(listing)
        self.assertEqual(items["游戏通用补丁"]["desc"], "一些通用类型的游戏补丁，需要开启SaltyNX，又名底座总成。")
        self.assertEqual(items["amiibo"]["desc"], "这里的amiibo只是数据包。", "「请耐心等待」不要，大小另外写")
        self.assertEqual(items["在线更新黑白名单"]["desc"], "黑白名单决定了卡里留哪些东西。", "list_file_source 不是字")
        size = (self.web.dir / "plugin/amiibo1.zip").stat().st_size
        self.assertEqual(items["amiibo"]["size"], f"{max(1, round(size / 1024))} KB")
        self.assertEqual(extras.menu_url_from(MORE_INI.format(base="https://a.example")), "https://a.example/my.zip")

    def test_extras_only(self):
        self.pick("amiibo", "FPS补丁", "游戏通用补丁")
        plan, started, state = self.run_plan()
        self.assertEqual(plan["mode"], "extras")
        self.assertEqual(plan["extras"], ["游戏通用补丁", "amiibo", "FPS补丁"])
        self.assertEqual(started["steps"], [S_EXTRAS_DOWNLOAD, S_SNAPSHOT, S_EXTRAS_INSTALL])
        self.assertEqual(state["result"]["extras"], ["游戏通用补丁", "amiibo", "FPS补丁"])
        self.assertEqual((self.root / "emuiibo/amiibo/Mario/amiibo.json").read_text(), "{}")
        self.assertTrue((self.root / "emuiibo/amiibo/Mario/amiibo.flag").is_file())
        self.assertEqual((self.root / "SaltySD/plugins/FPSLocker/patches/0100/a.yaml").read_text(), "fps")
        self.assertEqual((self.root / "SaltySD/plugins/Gamepatches/a.elf").read_text(), "patch", "第一条线路 404，用第二条")
        self.assertFalse((self.root / "config/ultra").exists(), "下载用的临时文件夹不写到卡上")
        # 覆盖掉的旧 amiibo 在快照里
        snap = api.snapshots()["items"][0]
        self.assertTrue(api.snapshot_restore(snap["id"], self.card).get("ok"))
        from test_swap import wait
        self.assertIsNone(wait()["error"])
        self.assertEqual((self.root / "emuiibo/amiibo/Mario/amiibo.json").read_text(), "old mario")

    def test_lists_touch_and_notify(self):
        self.pick("防炸大气层保险")
        from test_swap import wait
        plan = api.plan(self.card)
        self.assertTrue(api.start(self.card, plan["totals"]["delete"]).get("ok"))
        self.assertIn("没有黑白名单，请先下载", wait()["error"], "只提示了一句、什么都没做，就是没做成")
        api.set_extra(flat(api.extras(self.card))["防炸大气层保险"]["id"], False)
        self.pick("在线更新黑白名单")
        self.run_plan()
        self.assertEqual((self.root / "atmosphere/whitelist.txt").read_text(encoding="utf-8"), "JKSV\n")
        self.assertTrue((self.root / "whitelist.txt").is_file())

    def test_with_package(self):
        archive = support.temp_dir(self, "nxextras_pkg_") / "package.zip"
        make_zip(archive, {"atmosphere/package3": b"PK31" + bytes(60), "bootloader/hekate_ipl.ini": "[new]",
                           "switch/.packages/More/package.ini": MORE_INI.format(base=self.web.base)})
        self.assertEqual(api.use_source("local", str(archive))["kind"], "local")
        self.assertEqual(api._listing.menu_url, self.web.base + "/my.zip", "菜单地址从整合包里读")
        self.pick("amiibo")
        plan, started, state = self.run_plan()
        self.assertEqual(started["steps"][0], S_EXTRAS_DOWNLOAD)
        self.assertEqual(started["steps"][-1], S_EXTRAS_INSTALL)
        self.assertLess(started["steps"].index(S_INSTALL), started["steps"].index(S_EXTRAS_INSTALL))
        self.assertEqual((self.root / "bootloader/hekate_ipl.ini").read_text(), "[new]")
        self.assertEqual((self.root / "emuiibo/amiibo/Mario/amiibo.json").read_text(), "{}")

    def test_downloads_on_card_kept_through_swap(self):
        """卡上已经装了的下载内容（在主机上装的也算）认得出来；换包清理会清掉的，没勾也装回去，清不掉的不重装。"""
        write(self.root, "SaltySD/plugins/FPSLocker/patches/0100/a.yaml", "mine")
        items = flat(api.extras(self.card, reload=True))
        self.assertEqual((items["FPS补丁"]["have"], items["amiibo"]["have"], items["游戏通用补丁"]["have"]), (True, True, False))
        self.assertEqual(extras.zip_names(self.web.base + "/fpslocker.zip"), ["SaltySD/plugins/FPSLocker/patches/0100/a.yaml"])
        archive = support.temp_dir(self, "nxextras_pkg_") / "package.zip"
        make_zip(archive, {"atmosphere/package3": b"PK31" + bytes(60), "bootloader/hekate_ipl.ini": "[new]",
                           "switch/.packages/More/package.ini": MORE_INI.format(base=self.web.base)})
        self.assertEqual(api.use_source("local", str(archive))["kind"], "local")
        api.extras(self.card)
        plan, started, state = self.run_plan()
        self.assertIn("装回卡上原有的 FPS补丁", plan["extras"], "amiibo 在白名单里，清不掉，不提")
        self.assertEqual(state["result"]["extras"], ["FPS补丁"], "amiibo 在白名单里，清不掉，不用重装")
        self.assertEqual((self.root / "SaltySD/plugins/FPSLocker/patches/0100/a.yaml").read_text(), "fps")
        self.assertEqual((self.root / "emuiibo/amiibo/Mario/amiibo.json").read_text(), "old mario")

    def foreign_package(self, files=()) -> Path:
        """别家的整合包：没有「在线下载」菜单。"""
        archive = support.temp_dir(self, "nxextras_pkg_") / "package.zip"
        make_zip(archive, {"atmosphere/package3": b"PK31" + bytes(60), "bootloader/hekate_ipl.ini": "[new]",
                           **{f: "theirs" for f in files}})
        return archive

    def test_repairs_never_put_back(self):
        """签名补丁、名单、商店设置很多包都自带：不当成装过「修复游戏报错」这些，换包也不装回，不会盖掉新包自己的。"""
        for name in SIGPATCH + ["SaltySD/exceptions.txt", "atmosphere/whitelist.txt", "atmosphere/blacklist.txt", "whitelist.txt",
                                "config/sphaira/appstoreAPI.ini"]:
            write(self.root, name, "old")
        api._save(user={})          # 照平常的规则清理，旧的都会清掉
        items = flat(api.extras(self.card, reload=True))
        self.assertEqual([t for t in extras.ONE_OFF if items[t]["have"]], [])
        self.assertEqual(api.use_source("local", str(self.foreign_package(SIGPATCH[:2])))["kind"], "local")
        api.extras(self.card)
        plan, started, state = self.run_plan()
        self.assertFalse([t for t in plan["extras"] if "装回" in t], plan["extras"])
        self.assertEqual(state["result"]["extras"], [])
        self.assertEqual((self.root / SIGPATCH[0]).read_text(), "theirs")
        self.assertFalse((self.root / "SaltySD/exceptions.txt").exists())

    def test_repair_done_when_picked(self):
        self.pick("修复游戏报错")
        plan, started, state = self.run_plan()
        self.assertEqual(state["result"]["extras"], ["修复游戏报错"])
        self.assertEqual((self.root / SIGPATCH[0]).read_text(), "repair")

    def test_other_packages_hide_own_items(self):
        """整合包和卡上都没有「在线下载」菜单：不列只对带菜单的包有用的，以前勾过的也不做；amiibo 这些照常。"""
        from test_swap import wait
        self.addCleanup(setattr, extras, "MENU_URL", extras.MENU_URL)
        extras.MENU_URL = self.web.base + "/my.zip"
        self.pick("修复游戏报错", "amiibo")
        (self.root / "switch/.packages/More/package.ini").unlink()
        titles = set(flat(api.extras(self.card)))
        self.assertFalse(titles & extras.OWN_ONLY)
        self.assertLessEqual({"amiibo", "FPS补丁", "游戏通用补丁"}, titles)
        self.assertTrue(api.extras_install(self.card).get("ok"))
        self.assertEqual(wait()["result"]["extras"], ["amiibo"])
        self.assertEqual(api.use_source("local", str(self.foreign_package()))["kind"], "local")
        self.assertFalse(set(flat(api.extras(self.card))) & extras.OWN_ONLY)
        plan, started, state = self.run_plan()
        self.assertEqual((plan["extras"], state["result"]["extras"]), (["amiibo"], ["amiibo"]))
        self.assertFalse((self.root / SIGPATCH[0]).exists())
        # 换成带菜单的包，又有了；7z 读不到菜单里的地址，看有没有那个文件
        own = support.temp_dir(self, "nxextras_pkg_") / "package.zip"
        make_zip(own, {"atmosphere/package3": b"PK31" + bytes(60),
                       "switch/.packages/More/package.ini": MORE_INI.format(base=self.web.base)})
        api.use_source("local", str(own))
        self.assertLessEqual(extras.OWN_ONLY, set(flat(api.extras(self.card))))
        api._listing.menu_url = None
        self.assertLessEqual(extras.OWN_ONLY, set(flat(api.extras(self.card))))

    def test_download_failure_leaves_card_alone(self):
        self.pick("amiibo")
        (self.web.dir / "plugin/amiibo1.zip").unlink()
        from test_swap import wait
        plan = api.plan(self.card)
        self.assertTrue(api.start(self.card, plan["totals"]["delete"]).get("ok"))
        state = wait()
        self.assertIn("amiibo", state["error"])
        self.assertFalse(state["danger"], "还没动卡")
        self.assertEqual((self.root / "emuiibo/amiibo/Mario/amiibo.json").read_text(), "old mario")

    def test_install_from_extras_page(self):
        """「附加功能」页直接装：不清理、不装整合包，覆盖的进快照。"""
        from test_swap import wait
        write(self.root, "ceshi/notes.txt", "notes")      # 换包时会被清掉的东西，这里不能动
        api.extras(self.card, reload=True)
        self.assertEqual(api.extras_install(self.card)["error"], "还没有勾选下载内容")
        self.pick("amiibo")
        started = api.extras_install(self.card)
        self.assertEqual(started.get("steps"), [S_EXTRAS_DOWNLOAD, S_SNAPSHOT, S_EXTRAS_INSTALL], started)
        state = wait()
        self.assertIsNone(state["error"], state)
        self.assertEqual(state["result"]["extras"], ["amiibo"])
        self.assertEqual((self.root / "emuiibo/amiibo/Mario/amiibo.json").read_text(), "{}")
        self.assertTrue((self.root / "ceshi/notes.txt").is_file())
        self.assertEqual(api.snapshots()["items"][0]["title"], "安装下载内容")

    def test_unchecked_means_nothing_to_do(self):
        self.pick()
        plan = api.plan(self.card)
        self.assertEqual(plan["totals"]["extras"], 0)
        self.assertNotEqual(plan["mode"], "extras")


def package_zip(path: Path, base: str) -> Path:
    """一个带「大气层设置」菜单的整合包：设置都是整合包默认的（USB 3.0 开、开机不停留）。"""
    folder = path.parent / "pkg"
    lay_settings(folder, base)
    write(folder, "switch/.packages/More/package.ini", MORE_INI.format(base=base))
    with zipfile.ZipFile(path, "w") as z:
        for file in folder.rglob("*"):
            if file.is_file():
                z.write(file, file.relative_to(folder).as_posix())
    return path


class TweakTest(unittest.TestCase):
    """改设置：直接写卡并记住；换包装好整合包后改回来。"""

    def setUp(self):
        self.web = Web(self)
        self.root = support.temp_dir(self, "nxtweak_card_")
        lay_settings(self.root, self.web.base)
        os.environ[card.FAKE_SD_ENV] = str(self.root)
        self.addCleanup(os.environ.pop, card.FAKE_SD_ENV, None)
        api.use_source("none")
        api._save(groups={}, user={}, patch_ids=[], snapshot=True, extras=[], tweaks={}, defaults_next=False)
        self.addCleanup(lambda: api._save(extras=[], user={}, tweaks={}, defaults_next=False))
        self.card = str(self.root)
        self.items = flat(api.extras(self.card, reload=True))

    def settings_text(self):
        return (self.root / "atmosphere/config/system_settings.ini").read_text(encoding="utf-8")

    def test_change_writes_card_and_remembers(self):
        from test_swap import wait
        snaps = len(api.snapshots()["items"])
        usb = self.items["USB 3.0"]
        self.assertEqual((usb["kind"], usb["value"]), ("toggle", True))
        self.assertEqual(api.set_tweak(self.card, usb["id"], False), {"ok": True, "job": True})
        state = wait()
        self.assertIsNone(state["error"], state)
        self.assertIn("usb30_force_enabled=u8!0x0", self.settings_text())
        again = flat(api.extras(self.card))["USB 3.0"]
        self.assertEqual((again["value"], again["saved"]), (False, False), "读回来是关的，并且记住了")
        self.assertEqual(len(api.snapshots()["items"]), snaps, "改设置不做快照，改回来就行")
        boot = self.items["开机画面停留时间"]
        self.assertEqual([c["label"] for c in boot["choices"]], ["不停留", "1 秒", "2 秒", "3 秒", "5 秒"])
        self.assertEqual(api.set_tweak(self.card, boot["id"], "nope")["error"], "「开机画面停留时间」没有这个选项")
        self.assertTrue(api.set_tweak(self.card, boot["id"], "2 秒")["job"])
        self.assertIsNone(wait()["error"])
        self.assertEqual(ultra.ini_get((self.root / "bootloader/hekate_ipl.ini").read_text(encoding="utf-8"), "config", "bootwait"), "2")
        self.assertEqual(api.extras(self.card)["saved"], 2)
        api.forget_tweaks()
        self.assertEqual(api.extras(self.card)["saved"], 0)

    def test_failed_change_reports(self):
        from test_swap import wait
        self.assertTrue(api.set_tweak(self.card, self.items["虚拟系统入口"]["id"], False)["job"])
        self.assertIsNone(wait()["error"])
        self.assertTrue(api.set_tweak(self.card, self.items["真实系统入口"]["id"], False)["job"])
        self.assertIn("至少保持一个开启", wait()["error"])
        self.assertIn("[真实系统]", (self.root / "bootloader/hekate_ipl.ini").read_text(encoding="utf-8"))

    def test_swap_puts_settings_back(self):
        from test_swap import wait
        api._save(tweaks={self.items["USB 3.0"]["id"]: False, self.items["开机画面停留时间"]["id"]: "3 秒"})
        write(self.root, "atmosphere/config/system_settings.ini", SYSTEM_SETTINGS.replace("0x1", "0x0"))
        archive = package_zip(support.temp_dir(self, "nxtweak_pkg_") / "package.zip", self.web.base)
        self.assertEqual(api.use_source("local", str(archive))["kind"], "local")
        api.extras(self.card)
        plan = api.plan(self.card)
        self.assertEqual(plan["extras"], ["改回你改过的 2 项设置", "保留卡上现在的设置"])
        started = api.start(self.card, plan["totals"]["delete"])
        self.assertEqual(started["steps"][-1], S_EXTRAS_INSTALL)
        state = wait()
        self.assertIsNone(state["error"], state)
        self.assertEqual(state["result"]["extras"], ["USB 3.0", "开机画面停留时间"], "整合包装好后又改回来")
        self.assertIn("usb30_force_enabled=u8!0x0", self.settings_text())
        self.assertIn("fatal_auto_reboot_interval=u64!0x2710", self.settings_text(), "别的照整合包")
        self.assertEqual(ultra.ini_get((self.root / "bootloader/hekate_ipl.ini").read_text(encoding="utf-8"), "config", "bootwait"), "3")
        # 只清理、不装整合包时，卡上的设置本来就在，不用再改
        api.use_source("none")
        self.assertNotIn("改回你改过的 2 项设置", api.plan(self.card)["extras"])

    def test_forget_means_package_defaults(self):
        """点了「换包后恢复默认」：改过的不再改回，卡上在主机上设的也不保留，用整合包默认的；换完以后照常保留。可以撤销。"""
        from test_swap import wait
        api._save(tweaks={self.items["USB 3.0"]["id"]: False})
        write(self.root, "atmosphere/config/system_settings.ini", SYSTEM_SETTINGS.replace("u8!0x1", "u8!0x0"))
        write(self.root, "bootloader/hekate_ipl.ini", HEKATE.replace("bootwait=0", "bootwait=2"))
        archive = package_zip(support.temp_dir(self, "nxtweak_pkg_") / "package.zip", self.web.base)
        api.use_source("local", str(archive))
        api.forget_tweaks()
        listing = api.extras(self.card)
        self.assertEqual((listing["saved"], listing["defaults_next"]), (0, True))
        api.forget_tweaks(undo=True)
        self.assertFalse(api.extras(self.card)["defaults_next"], "撤销")
        self.assertEqual(api.plan(self.card)["extras"], ["保留卡上现在的设置"])
        api.forget_tweaks()
        plan = api.plan(self.card)
        self.assertEqual(plan["extras"], ["其余设置恢复成整合包默认的"])
        self.assertTrue(api.start(self.card, plan["totals"]["delete"]).get("ok"))
        state = wait()
        self.assertIsNone(state["error"], state)
        self.assertIn("usb30_force_enabled=u8!0x1", self.settings_text(), "整合包默认的")
        self.assertEqual(ultra.ini_get((self.root / "bootloader/hekate_ipl.ini").read_text(encoding="utf-8"), "config", "bootwait"), "0")
        self.assertFalse(api.extras(self.card)["defaults_next"], "换完就照常保留卡上的设置")

    def test_swap_keeps_settings_made_on_switch(self):
        """在主机上设的（工具箱不知道）也不用重设：换包前卡上是什么，整合包装好后变了的改回来。"""
        from test_swap import wait
        write(self.root, "bootloader/hekate_ipl.ini", HEKATE.replace("bootwait=0", "bootwait=2"))
        write(self.root, "atmosphere/exefs_patches/nifm_patches/0C4C.ips", "ips")
        write(self.root, "bootloader/patches.ini", "[p]")
        before = flat(api.extras(self.card, reload=True))
        self.assertEqual((before["开机画面停留时间"]["value"], before["修复补丁"]["value"]), ("2 秒", True), "读的是卡上现在的")
        self.assertNotIn("saved", before["修复补丁"], "工具箱里没改过")
        archive = package_zip(support.temp_dir(self, "nxtweak_pkg_") / "package.zip", self.web.base)
        api.use_source("local", str(archive))
        api.extras(self.card)
        plan = api.plan(self.card)
        self.assertEqual(plan["extras"], ["保留卡上现在的设置"])
        self.assertTrue(api.start(self.card, plan["totals"]["delete"]).get("ok"))
        state = wait()
        self.assertIsNone(state["error"], state)
        self.assertEqual(sorted(state["result"]["extras"]), ["修复补丁", "开机画面停留时间"], "只改回整合包盖掉的")
        self.assertEqual(ultra.ini_get((self.root / "bootloader/hekate_ipl.ini").read_text(encoding="utf-8"), "config", "bootwait"), "2")
        self.assertTrue((self.root / "atmosphere/exefs_patches/nifm_patches/0C4C.ips").is_file())
        after = flat(api.extras(self.card, reload=True))
        self.assertEqual((after["开机画面停留时间"]["value"], after["修复补丁"]["value"], after["USB 3.0"]["value"]), ("2 秒", True, True))


if __name__ == "__main__":
    unittest.main()
