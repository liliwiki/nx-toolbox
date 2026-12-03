"""美化工具的后端。页面接口（main.py）只调这里：

- card：认出 Switch 的存储卡，给每张卡一个固定的标识
- screens：卡上有哪些界面可以换、现在是什么样，以及替换
- history：替换前备份、撤销，以及安全写卡（先写临时文件、写完核对）
- splash：大气层开机画面（package3 里的一段）
- hekate：hekate 开机图、Nyx 背景、启动项图标和 ini
- nxtheme、archive：.nxtheme 主题文件和它用的 ZIP、SARC、Yaz0
- images：BMP、PNG、DDS、JPEG 尺寸，旋转和缩略图，只用标准库
"""
