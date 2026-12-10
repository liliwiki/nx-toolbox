# 系统工具（还没做）的存放处

改动系统的功能以后放进单独的「系统工具」。换卡工具只做"把旧卡原样搬到新卡"，原来里面调整虚拟系统大小、删分区的代码摘到了这里。

这个文件夹不在 `tools/` 里：工具箱不会加载它，`build.py` 也不会打包它，测试也不跑它。这里的代码不能直接运行，要等系统工具建好后并进去。

## 摘出来的功能

- 单卡「调整分区」整页：调整虚拟系统大小、删掉不要的分区。先把整张卡存到电脑并核对，再清空这张卡按新的分区重建。
- 换卡时调整虚拟系统（分区式和文件式）的大小，要卡上的 `switch/prod.keys`。
- 换卡时删除虚拟系统、Android、Linux 分区。删掉的虚拟系统正被 `emummc.ini` 用着时改成不启用。

## 文件

`partition/` 下面按原来的位置放：

| 文件 | 原来在 | 内容 |
| --- | --- | --- |
| `api_resize.py` | `tools/partition/main.py` | 页面接口 `resize_check`、`start_resize`；带每个虚拟系统能调多少的 `inspect_full` |
| `core/migrate_resize.py` | `core/migrate.py` | 只给调大小、删分区用的函数；`groups`、`check_target`、`write_steps`、`write_partitions`、`write` 的完整版（多了 `sizes` 和 `same` 参数） |
| `core/userfs_resize.py` | `core/userfs.py` | 调整 USER 分区大小（`plan`、`write_resized`、`nand_tables`……），完整版的 `verify` |
| `core/emucfg_resize.py` | `core/emucfg.py` | `disable`：删掉虚拟系统分区后让 emummc.ini 不启用 |
| `core/emufile_resize.py` | `core/emufile.py` | 按新大小建文件式虚拟系统的镜像文件 |
| `web/resize.js` | `web/resize.js` | 调整分区页 |
| `web/parts_edit.js` | `web/move.js` | 能调大小、能删的分区列表，确认框里的改动清单；末尾的注释记着 app.js、run.js 里原来和它配套的几行 |
| `web/parts_edit.css` | `web/style.css` | 滑杆、删除按钮、改动清单的样式 |

## 换卡里还留着的、系统工具会用到的

- `core/layout.py` 的 `plan()`、`span_sectors()` 还认 `sizes`（每个分区的新大小，0 是删掉）。换卡不传，就是原样搬。
- `core/migrate.py` 的 `_open_user`、`used_ranges`、`save`（带 `verify` 存完核对）、`StagedSource` 等，换卡自己也在用。
- `core/userfs.py` 的 `check_tree` 是完整版 `verify` 的前半段（从根目录走一遍）。

## 摘出来之前的完整版本

想看原来在换卡里能跑的样子，看提交 `ea484b9`（摘出来之前的最后一个提交）。还没在实机上测过调大小和删分区（测试计划第 2、3 轮）。
