"""从换卡工具 tools/partition/main.py 摘出来的页面接口：单卡「调整分区」，以及换卡时带 sizes 的检查和写入。

以后放进「系统工具」的 Api 里。用的是 core/migrate_resize.py 里的完整版函数。
换卡里的 inspect 只给分区的名字和大小；这里要的是带 resizable、min_bytes 的，见 inspect_full。
"""

from __future__ import annotations

from core import disk, layout, migrate, userfs
from nxsdk.api import Job

import migrate_resize                                                    # core/migrate_resize.py

ERRORS = (migrate.MigrateError, layout.LayoutError, disk.DiskError, userfs.UserError)


def inspect_full(number: int) -> dict:
    """和换卡的 migrate.inspect 一样，但每个虚拟系统带上能不能调、最小多大（要读卡上的 prod.keys）。"""
    info = migrate.inspect(number)
    source = migrate.DiskSource(number)
    try:
        info["parts"] = migrate_resize.groups(source.card, migrate_resize.emu_details(source), migrate_resize.file_emu_details(source.root))
    finally:
        source.close()
    return info


class ResizeApi:
    """混进系统工具的 Api 里用（要有 _seen、_busy、_run、_settings、_stage_dir、stage，inspect 要换成 inspect_full）。
    换卡里原来的 check / start_write 多一个 sizes：分区的 id → 想要的新大小（字节，0 是删掉），
    分别调 migrate_resize.check_target(..., sizes) 和 migrate_resize.write_steps / write(..., sizes)。"""

    # ---- 单卡调整：先完整存到电脑并核对，再清空这张卡按新布局写回 ----

    def resize_check(self, number: int, sizes: dict | None = None) -> dict:
        """这张卡按 sizes 重新排会变成什么样，以及电脑上的空间够不够先把它存下来。"""
        try:
            number = int(number)
            summary = self._seen.get(number) or self.inspect(number)
            if summary.get("error"):
                return summary
            target = next((d for d in disk.list_disks() if d["number"] == number), None)
            if target is None:
                return {"error": "找不到这张卡了，可能被拔掉了"}
            source = migrate.DiskSource(number)
            try:
                result = migrate_resize.check_target(summary, source.card, target, number, sizes, same=True)
            finally:
                source.close()
            return {"ok": True, "target": target, **result, "stage": self.stage()}
        except ERRORS as exc:
            return {"error": str(exc)}

    def start_resize(self, number: int, size: int, sizes: dict | None = None) -> dict:
        if self._busy():
            return {"error": "已经有任务在进行"}
        number = int(number)
        try:
            summary = inspect_full(number)                  # 马上要清空这张卡，用刚读到的，不用之前记下的
        except ERRORS as exc:
            return {"error": str(exc)}
        self._seen[number] = summary
        checked = self.resize_check(number, sizes)
        if checked.get("error"):
            return checked
        if checked["target"]["size"] != int(size):
            return {"error": "这张卡和刚才看到的不是同一张了，请重新选一次"}
        folder = self._stage_dir()
        if summary.get("letter") and str(folder).lower().startswith(summary["letter"].lower()):
            return {"error": "电脑上存放的位置在这张卡上，请在设置里换到电脑硬盘上的文件夹"}
        stage = checked["stage"]
        if stage["problem"]:
            return {"error": stage["problem"]}
        need = migrate.stage_need(summary, folder)
        if stage["free"] < need + migrate.FAT_SLACK:
            return {"error": f"电脑上的空间不够：先存这张卡需要 {need / 1073741824:.1f} GB，还剩 {stage['free'] / 1073741824:.1f} GB"}
        verify = bool(self._settings()["verify"])
        steps = migrate.save_steps(summary, True) + migrate_resize.write_steps(summary, verify, sizes, same=True)

        def work(job: Job) -> dict:
            migrate.save(job, number, folder, verify=True)
            source = migrate.StagedSource(folder)
            try:
                result = migrate_resize.write(job, source, number, int(size), verify, sizes, same=True)
            finally:
                source.close()
            result["log"] = (f"{summary['name']} · 重新分区 · {result['files']} 个文件"
                             + (f" · 调整 {result['resized']} 个" if result["resized"] else "")
                             + (f" · 删掉 {result['deleted']} 个分区" if result["deleted"] else ""))
            result["staged"] = True
            return result

        return self._run("调整分区", steps, work, "。卡上的内容都还存在电脑上：到「换卡」里把电脑上存的内容写回这张卡即可")
