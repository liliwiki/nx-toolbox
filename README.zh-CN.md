# nx-toolbox

[![Windows 工具箱](https://img.shields.io/badge/Windows-Toolbox-111827)](https://github.com/liliwiki/nx-toolbox)
[![Python](https://img.shields.io/badge/Python-3.11+-3776AB)](https://www.python.org/)
[![许可证：MIT](https://img.shields.io/badge/许可证-MIT-green.svg)](LICENSE)

[English](README.md) | **简体中文**

Nintendo Switch 维护工具。一个启动器加上若干独立的工具，目前有换包、换卡、美化、存档和线刷。

> 本仓库是非官方社区项目，与 Nintendo 没有隶属、赞助或认可关系。

## 下载

在 [Releases](https://github.com/liliwiki/nx-toolbox/releases) 页面下载 `NXToolbox-<版本>.exe`，双击安装。可以选安装位置和快捷方式，只安装给当前用户，不需要管理员权限；要卸载的话，在系统设置的「已安装的应用」里卸载。

装不上（比如提示找不到文件、文件被删除）多半是杀毒软件误报，可以把安装位置加入杀毒软件的信任后重装，或者改用免安装版 `NXToolbox-<版本>-portable.zip`：解压后双击里面的 `NXToolbox.exe`。

需要 Windows 10 或 11，以及 WebView2 运行时（Windows 11 已内置）。程序没有代码签名，运行前请核对 Release 页面公布的 SHA-256。

## 换包工具

把存储卡上的大气层整合包换成新版。

规则只有三条，按顺序判断：

1. 你手动勾选或取消的，按你的来
2. 在黑名单里的，清除
3. 在白名单里的，保留

其余的一律清除，然后装上新的整合包。

- switch 文件夹里的移植游戏按里面的文件认，整个保留；认不出来的软件单独列出来，想留的可以勾上
- 点更新之前就能看到会改动哪些文件，按文件夹一层层查看
- 在线整合包只读取文件清单，不用先下载整个包
- 更新前创建快照，清掉和覆盖的文件可以恢复
- 写入后逐个文件校验
- 读取整合包和存储卡自带的 `whitelist.txt`、`blacklist.txt`
- 附加功能：在电脑上改整合包菜单里的设置，勾选要一起装的下载内容，换包后保留
- 软件商店：浏览、安装、更新、删除商店里的软件
- 固件下载与复制

内置名单在 [tools/swap/data](tools/swap/data)。

## 其他工具

安装包里还有换卡、美化、存档和线刷。它们不开源，源码不在这个仓库里。换包一直免费。

- **换卡**：把旧卡原样搬到新卡，虚拟系统只复制用到的部分。可以免费检查，开始写卡按次收费
- **美化**：把开机画面、hekate 背景和图标、主题换成你的图片。可以免费写 3 次，之后和存档一起买断
- **存档**：系统进不去了，也能从虚拟系统、主机内部存储或 `rawnand.bin` 里取出游戏存档；单独的 USER 分区、拷出来的存档文件也行，不用插卡。可以免费提取 1 个游戏，之后和美化一起买断
- **线刷**：用主机自己的密钥和备份，加上官方固件，把主机刷成全新的正版系统。可以免费准备和检查，写进主机按台收费，同一台 30 天内再刷不多收

存档和线刷会把 [NX_Extract](https://github.com/liliwiki/nx-extract) 放到存储卡上，用来在主机上提取密钥和备份。它是单独的开源程序（GPLv2），对主机的内部存储只读不写。

## 安全边界

换包工具会删除和覆盖存储卡上的文件。请确认选对了存储卡，并在更新前检查列表。快照可以降低风险，但不能替代完整备份；「正版系统和虚拟系统」体积太大，不会进入快照。

美化工具只改你替换的那个界面用到的文件（恢复默认主题只删 NXThemes Installer 装上去的文件），并保留以前的版本，可以恢复。

存档工具只读取。线刷工具会清空主机里的游戏、存档和用户（只有「修复系统」在检查通过时可以选保留），选错机型、选了比主机用过的更旧的系统，或者中途断电，都可能开不了机。写入前请先把整个 eMMC 备份好，并核对机型和编号。

不要在公开 Issue 中上传主机密钥、联网证书、个人存档或设备标识。安全问题请按 [SECURITY.md](SECURITY.md) 私下报告。

## 结构

```text
host.py            宿主：同一个程序按参数启动成启动器或某个工具
installer/         安装程序的 Inno Setup 脚本
nxhost/            工具箱自己的部分：安装、更新、窗口、查找第三方程序
nxsdk/             工具能用的公共接口：页面接口基类、后台任务、报错和日志、设置、认存储卡
launcher/          启动器页面
ui/                共用的样式和页面外壳
tools/swap/        换包工具
build.py           打包并自测
tests/             测试：.venv\Scripts\python tests\run.py
docs/              中英文发布说明
```

每个工具的结构一样：`tool.json`（描述）、`main.py`（页面接口）、`core/`（后端）、`index.html` 和 `web/`（页面，宿主打开时把 `web/` 里的文件嵌进页面）。

分层：工具箱（`host.py`、`nxhost/`）和各工具都用 `nxsdk/`。工具只引用 `nxsdk` 和自己的 `core`，不引用 `nxhost`，也不引用别的工具；`nxsdk` 两边都不引用；工具箱不引用工具的代码。`tests/host/test_structure.py` 会检查这几条。

每个工具是一个文件夹，带一份 `tool.json`。启动器只读这份描述，用独立进程启动工具；需要管理员权限的工具只在启动时单独提权。

界面是网页，跑在 [pywebview](https://pywebview.flowrl.com/) 和系统的 WebView2 里；逻辑是 Python。

## 开发

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-build.txt
.venv\Scripts\python host.py                 # 启动器
.venv\Scripts\python host.py run swap        # 换包工具
.venv\Scripts\python host.py dev swap        # 在浏览器里调试页面
.venv\Scripts\python build.py                # 打包到 dist/ 和 release/
```

打包安装程序要先装 Inno Setup 7：`winget install JRSoftware.InnoSetup`。

调试时可以把普通文件夹当成存储卡：设置环境变量 `NXTOOLBOX_FAKE_SD=<文件夹>`。

## 版本

版本号写在 `app.json`。采用[语义化版本](https://semver.org/lang/zh-CN/)，变更记录在 [CHANGELOG.md](CHANGELOG.md)。

## 打包

发布的安装程序和免安装版由维护者在本机用 `build.py` 打包（PyInstaller 打程序文件夹，[Inno Setup 7](https://jrsoftware.org/isinfo.php) 做安装程序），没有代码签名。运行前请核对 Release 页面公布的 SHA-256。

## 隐私

本程序不收集、不上传个人数据，只在这些功能里联网：

- 检查更新：读取 `https://download.liliwiki.com/toolbox/version.json`，你选择更新时从同一网站下载安装程序。
- 在线整合包和固件：你选择在线整合包或固件（换包、线刷）时，从 `https://download.liliwiki.com/`（整合包和固件）或你填写的地址读取文件清单并下载。
- 下载线路：从 `download.liliwiki.com` 下载的内容也可能改从海外线路 `https://global-download.liliwiki.com/` 下载。选线路时会问一下 `https://global-download.liliwiki.com/api/line/region` 当前连接来自哪个国家（和下载站网页自己的判断一样），并测一次到国内服务器的延迟。
- 附加功能和软件商店（换包）：打开附加功能时下载整合包的在线菜单，打开软件商店时读取软件列表、图标和截图，都来自 `https://download.nswiki.cn/`；勾选的下载内容和你安装的软件从那里写明的地址下载。
- 布局商店（美化）：打开布局列表时下载 `https://download.liliwiki.com/toolbox/themezer-layouts.zip`（Themezer 社区布局的镜像）并存在电脑上，之后每隔几小时只问一下这个地址文件有没有变。
- 激活、购买和免费次数（换包以外的工具）：打开这些工具、开始写入、购买或输入激活码时，向 `https://download.liliwiki.com/api/license/` 发送主板编号和 Windows 编号算出的两个哈希值（不能还原成原来的编号）、用的是哪个工具、这次做成了没有，以及你输入的激活码或订单号、要买的是哪一项。线刷检查和写入主机时，还会发送主机的 eMMC 编号和证书编号算出的哈希值，用来认出是不是同一台。只用换包时不会发送。
- 缺少 WebView2 时，经你同意后用浏览器打开微软的下载地址。

## 许可证与第三方内容

原创源码和文档采用 [MIT License](LICENSE)。第三方内容遵循各自条款，见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

Nintendo、Nintendo Switch、Atmosphère 及相关名称和标志归各自权利人所有。
