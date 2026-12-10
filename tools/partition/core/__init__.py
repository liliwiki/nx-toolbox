"""换卡工具的后端。页面接口（main.py）只调这里：

- migrate：换卡的整个过程——看旧卡、存到电脑、写新卡
- layout：分区布局——读旧卡、找虚拟系统分区、给新卡算布局和分区表
- disk：整块磁盘的读写、锁卷、等 Windows 重新认分区（认卡本身在 nxsdk.cards）
- clone：按扇区搬数据并核对
- fat32：在一段扇区上建 FAT32
- emucfg、emufile：虚拟系统的配置，以及文件形式的虚拟系统
- userfs、xts：虚拟系统里加密的 USER 分区，找出用着的部分、搬完检查
"""
