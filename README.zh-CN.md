# nx-toolbox

[![Windows 工具箱](https://img.shields.io/badge/Windows-Toolbox-111827)](https://github.com/Lili679280/nx-toolbox)
[![Python](https://img.shields.io/badge/Python-3.11+-3776AB)](https://www.python.org/)
[![许可证：MIT](https://img.shields.io/badge/许可证-MIT-green.svg)](LICENSE)

[English](README.md) | **简体中文**

Nintendo Switch 维护工具。一个启动器加上若干独立的工具，目前有换包、换卡和美化。

> 这是 2.0 的开发分支，当前发布的是预览版。1.0 的源码在 [main 分支](https://github.com/Lili679280/nx-toolbox/tree/main)。
>
> 本仓库是非官方社区项目，与 Nintendo 没有隶属、赞助或认可关系。

## 下载

在 [Releases](https://github.com/Lili679280/nx-toolbox/releases) 页面下载 `NXToolbox-<版本>.exe`，双击安装。可以选安装位置和快捷方式，只安装给当前用户，不需要管理员权限；要卸载的话，再运行一次安装程序，或者在系统设置的「已安装的应用」里卸载。

需要 Windows 10 或 11，以及 WebView2 运行时（Windows 11 已内置）。程序没有代码签名，运行前请核对 Release 页面公布的 SHA-256。

## 换包工具

把存储卡上的大气层整合包换成新版。

规则只有三条，按顺序判断：

1. 你手动勾选或取消的，按你的来
2. 在黑名单里的，清除
3. 在白名单里的，保留

其余的一律清除，然后装上新的整合包。

- 点更新之前就能看到会改动哪些文件，按文件夹一层层查看
- 在线整合包只读取文件清单，不用先下载整个包
- 更新前创建快照，清掉和覆盖的文件可以恢复
- 写入后逐个文件校验
- 读取整合包和存储卡自带的 `whitelist.txt`、`blacklist.txt`
- 固件下载与复制

内置名单在 [tools/swap/data](tools/swap/data)。

## 美化工具

按类别列出卡上现在的界面，选一个换成你的图片，直接写进卡上对应的文件：

- 大气层开机画面（在 `atmosphere/package3` 里）、hekate 开机图
- hekate 背景、各启动项图标
- `themes` 文件夹里的主题：换背景、换布局，或者新建主题（在主机上用 NXThemes Installer 安装）。布局来自布局商店（Themezer 社区布局的镜像），预览盖在你的图上，可以调布局的可选项；也能导入 `layout.json` 文件。
- 恢复系统默认主题（删掉 NXThemes Installer 装到系统上的东西）

每次修改前都保留原来的文件，可以在修改记录里撤销。

## 安全边界

换包工具会删除和覆盖存储卡上的文件。请确认选对了存储卡，并在更新前检查列表。快照可以降低风险，但不能替代完整备份；「正版系统和虚拟系统」体积太大，不会进入快照。

美化工具只改你替换的那个界面用到的文件（恢复默认主题只删 NXThemes Installer 装上去的文件），并保留原文件用于撤销。

不要在公开 Issue 中上传主机密钥、联网证书、个人存档或设备标识。安全问题请按 [SECURITY.md](SECURITY.md) 私下报告。

## 结构

```text
host.py            宿主：同一个程序按参数启动成启动器或某个工具
bootstrap.py       单文件安装程序
setup/             安装和卸载界面
nxhost/            工具箱自己的部分：安装、更新、窗口、查找第三方程序
nxsdk/             工具能用的公共接口：页面接口基类、后台任务、报错和日志、设置、认存储卡
launcher/          启动器页面
ui/                共用的样式和页面外壳
tools/swap/        换包工具
tools/partition/   换卡工具
tools/beautify/    美化工具（开机画面、hekate、主题）
drafts/system-tool/ 以后的系统工具：从换卡里摘出来的调整分区代码，不打包
build.py           打包并自测
tests/             测试：.venv\Scripts\python tests\run.py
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

调试时可以把普通文件夹当成存储卡：设置环境变量 `NXTOOLBOX_FAKE_SD=<文件夹>`。

## 版本

版本号写在 `app.json`。采用[语义化版本](https://semver.org/lang/zh-CN/)，变更记录在 [CHANGELOG.md](CHANGELOG.md)。

## 打包

发布的安装程序由维护者在本机用 `build.py` 打包，没有代码签名。运行前请核对 Release 页面公布的 SHA-256。

## 隐私

本程序不收集、不上传个人数据，只在这些功能里联网：

- 检查更新：读取 `https://download.liliwiki.com/toolbox/version.json`，你选择更新时从同一网站下载安装程序。
- 在线整合包：你选择在线整合包或固件时，从 `https://download.liliwiki.com/`（整合包和固件）或你填写的地址读取文件清单并下载。
- 布局商店（美化）：打开布局列表时下载 `https://download.liliwiki.com/toolbox/themezer-layouts.zip`（Themezer 社区布局的镜像）并存在电脑上，之后每隔几小时只问一下这个地址文件有没有变。
- 缺少 WebView2 时，经你同意后用浏览器打开微软的下载地址。

## 许可证与第三方内容

原创源码和文档采用 [MIT License](LICENSE)。第三方内容遵循各自条款，见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

Nintendo、Nintendo Switch、Atmosphère 及相关名称和标志归各自权利人所有。
