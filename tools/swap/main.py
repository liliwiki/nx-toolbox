"""换包工具：页面能调用的接口。

这里只做三件事：检查参数、调用 core 里的模块、把结果整理成页面要的样子。
判断和计算都在 core 里（见 core/__init__.py）。
"""

from __future__ import annotations

import base64
import io
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from core import card, emu, extras, firmware, patches, plan, ports, rules, run, snapshots, source, store, ultra
from nxsdk import api, tidy
from nxsdk.api import BaseApi, Cancelled, Job


class _MenuFiles:
    """没插卡时给 ultra.Base 当整合包的文件来源：只有菜单文件有内容，别的读出来是空的（只用来判断看不看得见）。"""

    def __init__(self, texts: dict[str, str]) -> None:
        self.texts = texts

    def open(self, rel: str):
        return io.BytesIO(self.texts.get(rel.strip("/").lower(), "").encode("utf-8"))

TOOL_ID = "swap"
TOOL_NAME = "换包"
DEFAULT_URL = "https://download.liliwiki.com/toolbox/atmosphere.zip"
# 以前的默认地址。保存设置时默认值也会写进文件，所以要认出来换成现在的，不能当成自定义地址
OLD_DEFAULT_URLS = {
    "https://download.liliwiki.com/backup/xlcj/atmosphere.zip",
    "https://download.nswiki.cn/hahappify/xlcj/atmosphere.zip",
}
# patch_ids：读过的整合包里 exefs_patches 补丁的 Build ID，用来认出卡上哪些是系统补丁（见 core/patches.py）
# extras：勾选的下载内容；tweaks：改过的设置 id → 值（开关 true/false，选项是选项名）。id 见 core/extras.py
DEFAULTS = {"url": DEFAULT_URL, "snapshot": True, "read_sd": True, "groups": {}, "user": {}, "patch_ids": [], "extras": [],
            "tweaks": {}, "defaults_next": False}
# defaults_next：点了「不再记住」，下次换包卡上原来的设置也不保留，用整合包默认的（换好就清掉）
OPTION_KEYS = ("url", "snapshot", "read_sd")
CLOSE_WAIT = 5                      # 关窗口时还有任务在跑：先让它停下，最多等这么久再删缓存
ARCHIVE_FILTER = ("压缩包 (*.zip;*.7z;*.rar)",)


class Api(BaseApi):
    def __init__(self, ctx) -> None:
        super().__init__(ctx)
        self._listing: source.Listing | None = None
        self._source_error = ""
        self._job: Job | None = None
        self._menu: extras.Menu | None = None     # 在线菜单；_menu_url 是读它用的地址，换了地址才重新读
        self._menu_url: str | None = None
        self._menu_error = ""
        self._own_menu = False                    # 整合包或者卡上自己带「在线下载」菜单；没有的话用的是默认那份
        self._sizes: dict = {}                    # 下载内容多大（id → 字节），问过就不再问
        self._titles: dict = {}                   # 附加功能 id → 名字（最近一次读到的菜单），页面显示用
        self._paths: dict = {}                    # 下载内容会往卡上写哪些文件（id → 路径），看卡上装没装过
        self._store_cat: list[dict] | None = None  # 商店软件清单（repo.json），读过就不再读
        self._emu: dict[str, str] = {}            # 卡的位置 → 虚拟系统的版本，连着的时候只读一次
        self._emu_lock = threading.Lock()
        source.sweep()                 # 上次没正常关窗口（崩溃、被结束）留下的下载
        source.load_kept()

    def _shutdown(self) -> None:
        """关窗口：还在跑的任务先停下，再删掉这个窗口下载的整合包和固件（用户要保留的挪出来）。"""
        if self._busy():
            self._job.cancel()
            deadline = time.time() + CLOSE_WAIT
            while self._busy() and time.time() < deadline:
                time.sleep(0.1)
        source.close(tidy.kept(TOOL_ID, "downloads"))

    def _tidy(self) -> None:
        if not tidy.kept(TOOL_ID, "downloads"):
            tidy.remove(source.KEPT_DIR)
        snapshots.trim(snapshots.MAX_SNAPSHOTS if tidy.kept(TOOL_ID, "snapshots") else 1)

    # ---- 设置 ----

    def _settings(self) -> dict:
        settings = api.tool_settings(TOOL_ID, DEFAULTS)
        if settings["url"] in OLD_DEFAULT_URLS:
            settings["url"] = DEFAULT_URL
        return settings

    def _save(self, **patch) -> dict:
        return api.update_tool_settings(TOOL_ID, DEFAULTS, patch)

    @staticmethod
    def _public(settings: dict) -> dict:
        """给页面看的设置。默认下载地址不外露，用空字符串表示"用默认的"。"""
        public = {k: v for k, v in settings.items() if k != "patch_ids"}
        return {**public, "url": "" if settings["url"] == DEFAULT_URL else settings["url"]}

    def options(self) -> dict:
        return self._public(self._settings())

    def set_option(self, key: str, value) -> dict:
        if key not in OPTION_KEYS:
            return {"error": f"没有这个设置：{key}"}
        if key == "url":
            value = str(value).strip() or DEFAULT_URL
        return self._public(self._save(**{key: value}))

    # ---- 存储卡 ----

    def cards(self) -> list[dict]:
        return card.detect()

    def _dialog(self, kind: str, file_types: tuple = ()) -> str | None:
        if self._window is None:
            return None
        import webview
        mode = getattr(webview.FileDialog, kind)
        picked = self._window.create_file_dialog(mode, file_types=file_types) if file_types else self._window.create_file_dialog(mode)
        return picked[0] if picked else None

    def pick_card(self, path: str | None = None) -> dict:
        path = path or self._dialog("FOLDER")
        return self.card(path) if path else {"cancelled": True}

    def card(self, path: str) -> dict:
        reason = card.check_target(path)
        return {"error": reason} if reason else {"card": card.info(path)}

    def card_stamp(self, path: str) -> dict:
        """卡上内容的指纹。界面隔一会儿取一次，变了就重新计算要清哪些；有任务在跑时不取，免得和任务抢卡。"""
        if self._busy():
            return {"busy": True}
        try:
            return {"stamp": card.stamp(path)} if os.path.isdir(path) else {"error": "这个位置不存在"}
        except OSError as exc:
            return {"error": api.explain(exc)}

    def emu_system(self, path: str, again: bool = False) -> dict:
        """虚拟系统的版本，认不出来是空的；too_new 是现在选的整合包不支持它。要读卡，页面单独来问，不耽误别的。again：刚插上的卡，重新读。"""
        with self._emu_lock:
            if again or path not in self._emu:
                try:
                    self._emu[path] = "" if self._busy() else emu.version(path)
                except Exception as exc:           # 只是多显示一个版本，出什么错都不能耽误换包
                    api.report(exc, "读虚拟系统的版本")
                    self._emu[path] = ""
            found = self._emu[path]
        return {"version": found, "too_new": emu.too_new(found, self._listing.hos if self._listing else None)}

    def eject(self, path: str, force: bool = False) -> dict:
        """弹出存储卡。被别的程序占着时返回 {"busy": True}，页面问过用户再带 force 强制弹出。"""
        return card.eject(path, bool(force))

    # ---- 整合包来源 ----

    def _learn_patches(self) -> None:
        """记下这个整合包带的系统补丁的 Build ID。以后只清理、或者换成别家的包时，也认得出卡上旧的系统补丁。"""
        ids = patches.package_ids(self._listing.files) if self._listing else set()
        known = self._settings()["patch_ids"]
        new = sorted(ids - set(known))
        if new:
            self._save(patch_ids=(known + new)[-patches.MAX_LEARNED:])

    def source(self) -> dict:
        listing = self._listing
        if listing is None:
            return {"kind": "none", "error": self._source_error}
        return {"kind": listing.kind, "name": listing.name, "ams": listing.ams, "hos": listing.hos,
                "files": len(listing.files), "mb": round(listing.size / 1048576, 1), "error": "",
                "downloaded": bool(plan.cached_package(listing))}

    def use_source(self, kind: str, path: str | None = None) -> dict:
        """kind: online / local / none。

        本地压缩包里只有固件，返回 {"firmware": 路径}，页面问用户要不要加到「固件」；
        整合包和固件放在一起的，用里面的整合包，再带上 also_firmware（里面固件的名字）和 archive，页面问要不要把固件也加进去。"""
        self._source_error = ""
        extra = {}
        try:
            if kind == "online":
                self._listing = None
                self._listing = source.list_online(self._settings()["url"])
            elif kind == "local":
                path = path or self._dialog("OPEN", ARCHIVE_FILTER)
                if not path:
                    return {**self.source(), "cancelled": True}
                contents = source.inspect(path)
                if contents is None:
                    return {**self.source(), "error": "读不了这个压缩包，可能已经损坏，或者不是 zip、7z、rar"}
                if not contents.package:
                    if contents.firmware:
                        return {**self.source(), "firmware": path}
                    return {**self.source(), "error": "这不是整合包：里面没有 atmosphere、bootloader 或 payload.bin"}
                self._listing = source.list_local(path, contents)
                if contents.firmware:
                    extra = {"also_firmware": firmware.names_in(path, contents), "archive": path}
            else:
                self._listing = None
            self._learn_patches()
        except Exception as exc:
            self._source_error = f"读不到整合包的内容。{api.report(exc, '读整合包清单')}"
        return {**self.source(), **extra}

    # ---- 附加功能 ----

    def _menu_address(self, card_path: str | None) -> str | None:
        """「在线下载」菜单的地址：整合包里写的，没有就看卡上的，都没有是 None。"""
        if self._listing and self._listing.menu_url:
            return self._listing.menu_url
        if card_path:
            try:
                text = Path(card_path, *extras.PACKAGES.split("/"), *extras.MORE_INI.split("/")).read_text(
                    encoding="utf-8-sig", errors="replace")
                url = extras.menu_url_from(text)
                if url:
                    return url
            except OSError:
                pass
        return None

    def _package_has_menu(self) -> bool:
        """7z、rar 的整合包不解压读不到菜单里的地址，只看有没有那个文件。"""
        menu = f"{extras.PACKAGES}/{extras.MORE_INI}".lower()
        return bool(self._listing) and any(f.replace("\\", "/").lower() == menu for f in self._listing.files)

    def _load_menu(self, card_path: str | None, reload: bool) -> None:
        """在线菜单换了地址或者要求重新读时才联网。"""
        url = self._menu_address(card_path)
        self._own_menu = bool(url) or self._package_has_menu()
        url = url or extras.MENU_URL       # amiibo、FPS 补丁这些哪家的包都能用
        if reload or url != self._menu_url:
            self._menu_url, self._menu_error, self._sizes, self._paths = url, "", {}, {}
            try:
                self._menu = extras.load(url)
            except Exception as exc:
                self._menu = None
                self._menu_error = f"读不到整合包的下载菜单。{api.report(exc, '读附加功能菜单')}"

    def _catalog(self, card_path: str | None) -> tuple[extras.Catalog, ultra.Disk]:
        """卡上的「大气层设置」菜单加上在线菜单。没插卡时用整合包里的菜单，先看看有哪些设置（读不到卡上现在的状态）。"""
        card = card_path if card_path and os.path.isdir(card_path) else None
        texts = self._menu.texts if self._menu else {}
        base = ultra.Base(card)
        if not card and self._listing:
            # 没插卡：当作卡上只有整合包里的文件（菜单里「看得见」的条件按整合包算），菜单文件用整合包里的
            texts = {**self._listing.menu_texts, **texts}
            base = ultra.Base(None, (), (_MenuFiles(self._listing.menu_texts), self._listing.files))
        disk = ultra.Disk(base, source.session_dir())
        catalog = extras.build(disk, texts)
        if not self._own_menu:
            catalog.hide_own()
        for item in catalog.items:
            item.size = self._sizes.get(item.id)
        extras.probe_sizes(catalog.items)
        self._sizes.update({i.id: i.size for i in catalog.items if i.size})
        self._titles = {i.id: i.title for i in catalog.items}
        return catalog, disk

    def extras(self, card_path: str | None = None, reload: bool = False) -> dict:
        """附加功能：按类别列出设置和下载内容，设置带着卡上现在的状态。"""
        self._load_menu(card_path, reload)
        catalog, disk = self._catalog(card_path)
        settings = self._settings()
        picked, tweaks = set(settings["extras"]), settings["tweaks"]
        groups = catalog.groups(disk, values=bool(card_path))
        have = self._installed(catalog, disk, card_path) if card_path else set()
        for group in groups:
            for item in group["items"]:
                if item["kind"] == "action":
                    item["on"] = item["id"] in picked
                    item["have"] = item["id"] in have
                elif item["id"] in tweaks:
                    item["saved"] = tweaks[item["id"]]
        return {"groups": groups, "skipped": catalog.skipped, "missing": catalog.missing, "error": self._menu_error, "settings": catalog.settings,
                "card": bool(card_path), "saved": len([i for i in tweaks if i in self._titles]),
                "defaults_next": bool(settings.get("defaults_next"))}

    def _installed(self, catalog: extras.Catalog, disk: ultra.Disk, card_path: str) -> set[str]:
        """卡上已经装了的下载内容（在主机上装的也算）：看它会写的文件卡上有没有。"""
        items = [i for i in catalog.items if i.content]
        todo = [i for i in items if i.id not in self._paths]
        if todo:
            texts = self._menu.texts if self._menu else {}
            env = plan.env_of(card_path, None)
            work = str(source.session_dir() / "names")
            with ThreadPoolExecutor(max_workers=6) as pool:
                for item, paths in zip(todo, pool.map(lambda i: extras.installs_of(i, texts, env, work), todo)):
                    self._paths[item.id] = paths
        return {i.id for i in items if extras.installed(self._paths.get(i.id), disk)}

    def set_extra(self, item_id: str, on: bool) -> dict:
        picked = [i for i in self._settings()["extras"] if i != item_id]
        self._save(extras=picked + ([item_id] if on else []))
        return {"ok": True}

    def set_tweak(self, card_path: str | None, item_id: str, value) -> dict:
        return self.set_tweaks(card_path, {item_id: value})

    def set_tweaks(self, card_path: str | None, changes: dict) -> dict:
        """改设置（可以一次改几项，比如一整条风扇曲线）：记下来（以后换包装好整合包后会改回这样），有卡就马上写进卡。"""
        if card_path:
            reason = self._check_start(card_path)
            if reason:
                return {"error": reason}
        catalog, disk = self._catalog(card_path)
        items = []
        for item_id, value in changes.items():
            item = catalog.find(item_id)
            if not item or item.kind == "action":
                return {"error": "菜单里没有这一项了，刷新一下再试"}
            if not item.accepts(value, disk):
                return {"error": f"「{item.label}」" + ("没有这个选项" if item.kind == "choice" else "不能设成这样")}
            if item.kind == "entries":
                changes[item_id] = extras.EntriesItem.normal(value)
            items.append(item)
        if not items:
            return {"error": "没有要改的"}
        saved = {**self._settings()["tweaks"], **changes}
        for other in catalog.items:            # 风扇曲线：选了预设，自定义的滑块就不再记；拖了滑块，预设也不再记
            if other.id not in changes and any(item.conflicts(other) for item in items):
                saved.pop(other.id, None)
        self._save(tweaks=saved)
        if not card_path:
            return {"ok": True, "job": False}
        texts = self._menu.texts if self._menu else {}
        env = plan.env_of(card_path, None)

        def shown(item: extras.Item) -> str:
            value = changes[item.id]
            if item.kind == "toggle":
                return "开" if value else "关"
            if item.kind == "entries":
                return "、".join(f"{e['name']}（{e['folder']}）" for e in value) or "全部删掉"
            return next((c.label for c in item.choices(disk) if c.name == value), str(value)) if item.kind == "choice" else str(value)

        def work(job: Job) -> dict:
            result = run.extras_only(job, card_path, extras.Picks(tweaks=dict(changes)), texts, env, False)
            result["log"] = f"{card_path} · " + "，".join(f"{i.label}：{shown(i)}" for i in items)
            return result

        self._run("修改设置", plan.extras_steps(False), work, card_path, "可能只改了一部分，再改一次就好")
        return {"ok": True, "job": True}

    def forget_tweaks(self, undo: bool = False) -> dict:
        """不再记住改过的设置：下次换包设置用整合包默认的（卡上现在的、在主机上设的也不保留）。卡上现在的先不动。
        undo=True：撤销（下次换包照常保留卡上的设置；记住的已经清掉了，不回来）。"""
        if undo:
            self._save(defaults_next=False)
        else:
            self._save(tweaks={}, defaults_next=True)
        return {"ok": True}

    def extras_install(self, card_path: str) -> dict:
        """把勾选的下载内容现在就装进卡，不装整合包、不清理。"""
        reason = self._check_start(card_path)
        if reason:
            return {"error": reason}
        settings = self._settings()
        picks = plan.picks_of(settings, False)
        picks.actions = [i for i in picks.actions if i in self._titles]
        if not picks.actions:
            return {"error": "还没有勾选下载内容"}
        snap = bool(settings["snapshot"])
        texts = self._menu.texts if self._menu else {}
        env = plan.env_of(card_path, None)

        def work(job: Job) -> dict:
            result = run.extras_only(job, card_path, picks, texts, env, snap)
            result["log"] = f"{card_path} · " + ("、".join(result["extras"]) or "已经装过了")
            return result

        return self._run("安装下载内容", plan.extras_steps(snap), work, card_path)

    def remove_app(self, card_path: str, item_id: str) -> dict:
        """「已装的软件」里删掉一个：照菜单里「删除应用」的写法删，删之前按设置存快照。不记、不跟着换包。"""
        reason = self._check_start(card_path)
        if reason:
            return {"error": reason}
        catalog, _ = self._catalog(card_path)
        item = catalog.find(item_id)
        if not item or not item.remove:
            return {"error": "卡上已经没有这个软件了，刷新一下再看"}
        snap = bool(self._settings()["snapshot"])
        texts = self._menu.texts if self._menu else {}
        env = plan.env_of(card_path, None)

        def work(job: Job) -> dict:
            result = run.extras_only(job, card_path, extras.Picks(actions=[item_id]), texts, env, snap, title="删除软件")
            result["log"] = f"{card_path} · 删除 {item.title}"
            return result

        return self._run("删除软件", plan.extras_steps(snap), work, card_path)

    # ---- 软件商店 ----

    def _store_catalog(self, reload: bool = False) -> list[dict]:
        if self._store_cat is None or reload:
            self._store_cat = store.catalog()
        return self._store_cat

    def _detect_installed(self, card_path: str, cat: list[dict]) -> dict:
        """卡上装了哪些商店软件：名字 → {version, by}。
        by=record 有 .get 记录（带版本）；binary 主程序文件在卡上；files 该装的文件都在卡上（缓存过清单）。"""
        have = store.installed(card_path)
        cache = store.load_file_cache()
        out: dict[str, dict] = {}
        for pkg in cat:
            name = pkg["name"]
            if name in have:
                out[name] = {"version": have[name], "by": "record", "status": "record"}
                continue
            binary = (pkg.get("binary") or "").strip()
            entry = store.cache_get(cache, name, pkg.get("md5"))
            if binary and store.on_card(card_path, binary):
                by = "binary"
            elif entry and store.files_on_card(card_path, entry.get("files") or []):
                by = "files"
            else:
                continue
            ver = store.installed_version(card_path, pkg, entry)   # 尽量认出真实版本
            out[name] = {"version": ver["version"], "by": by, "status": ver["status"]}
        return out

    def _store_app(self, pkg: dict, det: dict | None) -> dict:
        """repo.json 一项 → 给界面的一项（带图标、截图、是否已装、版本知不知道、能否更新）。"""
        name = pkg["name"]
        by = det["by"] if det else ""
        status = det.get("status") if det else ""
        have = det["version"] if det else ""
        removable = by == "record"                              # 有 .get 记录才能按记录删
        known = removable or status in ("latest", "known")      # 版本是否已知（记录 / 读出了权威版本 / 和最新全同）
        update = bool(known and have and pkg.get("version") and have != pkg["version"])
        return {**pkg, "icon": store.icon_url(name), "screen": store.screen_url(name),
                "installed": det is not None, "have": have, "known": known,
                "removable": removable, "by": by, "update": update}

    def store_list(self, card_path: str | None = None, reload: bool = False) -> dict:
        """商店软件清单，带上卡上装了哪些、有没有新版本。卡上装了但商店已下架的也列出来（gone）。"""
        card = card_path if card_path and os.path.isdir(card_path) else None
        try:
            cat = self._store_catalog(reload)
            err = ""
        except Exception as exc:                 # 拿不到清单也让「已安装」能用（卡上记录是本地的）
            cat, err = [], f"拿不到商店软件清单。{api.report(exc, '读商店清单')}"
        det = self._detect_installed(card, cat) if card else {}
        apps = [self._store_app(pkg, det.get(pkg["name"])) for pkg in cat]
        have = store.installed(card) if card else {}
        listed = {pkg["name"] for pkg in cat}
        for name, cur in have.items():           # 卡上装了、但商店清单里没有的
            if name not in listed:
                apps.append({"name": name, "title": name, "version": "", "author": "", "description": "",
                             "details": "", "category": "", "updated": "",
                             "icon": store.icon_url(name), "screen": store.screen_url(name),
                             "installed": True, "have": cur or "", "known": True, "removable": True,
                             "by": "record", "update": False, "gone": True})
        return {"apps": apps, "card": bool(card), "error": err if not apps else ""}

    def store_scan(self, card_path: str | None = None) -> dict:
        """核对已装：解密那些没记录、也没靠 binary 认出来的小包，看该装的文件在不在卡上（缓存起来）。
        只扫一次（结果缓存，按 md5 失效），之后 store_list 就能认出整合包/手动拷进来的软件。"""
        if not (card_path and os.path.isdir(card_path)):
            return {"scanned": 0, "found": 0}
        try:
            cat = self._store_catalog()
        except Exception:
            return {"scanned": 0, "found": 0}
        have = store.installed(card_path)
        cache = store.load_file_cache()
        todo = []
        for pkg in cat:
            name = pkg["name"]
            if name in have:
                continue
            if (pkg.get("filesize") or 0) > store.SCAN_MAX_KB:
                continue                                     # 太大不解密（amiibo、词典这种）
            if store.cache_get(cache, name, pkg.get("md5")) is not None:
                continue                                     # 已缓存
            binary = (pkg.get("binary") or "").strip()
            if binary and not store.on_card(card_path, binary):
                continue                                     # 有 binary 但主程序不在卡上＝没装，不解密
            todo.append(pkg)                                 # 装了的（含 binary 认出的）才解密，顺手缓存哈希判版本
        scanned = found = 0
        for pkg in todo:
            try:
                info = run.store_manifest_info(pkg)
            except Exception:
                continue
            entry = store.cache_put(cache, pkg["name"], pkg.get("md5"), info["manifest"],
                                    info["version"], info.get("hashes"))
            scanned += 1
            if store.files_on_card(card_path, entry.get("files") or []):
                found += 1
        if scanned:
            store.save_file_cache(cache)
        return {"scanned": scanned, "found": found}

    def _adopt_records(self, card_path: str) -> int:
        """换包后：对得上商店某个软件、文件都在卡上、但还没记录的，补写一条 .get 记录（以后能在商店更新）。"""
        if not (card_path and os.path.isdir(card_path)):
            return 0
        try:
            cat = self._store_catalog()
        except Exception:
            return 0
        have = store.installed(card_path)
        cache = store.load_file_cache()
        done = 0
        for pkg in cat:
            name = pkg["name"]
            if name in have:
                continue
            entry = store.cache_get(cache, name, pkg.get("md5"))
            binary = (pkg.get("binary") or "").strip()
            by_bin = bool(binary and store.on_card(card_path, binary))
            by_files = bool(entry and store.files_on_card(card_path, entry.get("files") or []))
            if not (by_bin or by_files):
                continue
            if entry is None or not (entry.get("manifest") or "").strip():
                if (pkg.get("filesize") or 0) > store.SCAN_MAX_KB:
                    continue                                 # 太大不解密，这个就不补记录了
                try:                                         # 没缓存清单就解密拿一次（通常是 binary 认出的）
                    info = run.store_manifest_info(pkg)
                except Exception:
                    continue
                entry = store.cache_put(cache, name, pkg.get("md5"), info["manifest"],
                                        info["version"], info.get("hashes"))
                if not store.files_on_card(card_path, entry.get("files") or []) and not by_bin:
                    continue
            try:
                if run.store_adopt(card_path, pkg, entry):
                    done += 1
            except OSError:
                pass
        if cache:
            store.save_file_cache(cache)
        return done

    def store_install(self, card_path: str, name: str) -> dict:
        """从商店装一个软件，或更新到新版本（卡上已经有就更新）。"""
        reason = self._check_start(card_path)
        if reason:
            return {"error": reason}
        try:
            pkg = next((p for p in self._store_catalog() if p["name"] == name), None)
            if pkg is None:
                pkg = next((p for p in self._store_catalog(True) if p["name"] == name), None)
        except Exception as exc:
            return {"error": f"拿不到商店软件清单。{api.report(exc, '读商店清单')}"}
        if pkg is None:
            return {"error": "商店里没有这个软件了，刷新一下再看"}
        snap = bool(self._settings()["snapshot"])

        def work(job: Job) -> dict:
            result = run.store_app(job, card_path, pkg, snap)
            result["log"] = f"{card_path} · {'更新' if result['update'] else '安装'} {result['title']} {result['version']}".rstrip()
            return result

        return self._run("安装商店软件", plan.store_steps(snap), work, card_path)

    def store_remove(self, card_path: str, name: str) -> dict:
        """删掉卡上商店装的一个软件（照记录的 manifest.install 删，U/G/L 删、E 留）。"""
        reason = self._check_start(card_path)
        if reason:
            return {"error": reason}
        if name not in store.installed(card_path):
            return {"error": "卡上没有装这个软件"}
        snap = bool(self._settings()["snapshot"])

        def work(job: Job) -> dict:
            result = run.store_remove(job, card_path, name, snap)
            result["log"] = f"{card_path} · 删除 {result['title']}"
            return result

        return self._run("删除商店软件", plan.store_remove_steps(snap), work, card_path)

    # ---- 计划与规则 ----

    def _rules(self, card_path: str) -> rules.RuleSet:
        return plan.ruleset(card_path, self._listing, self._settings())

    def plan(self, card_path: str) -> dict:
        reason = card.check_target(card_path)
        if reason:
            return {"error": reason}
        return {**plan.view(plan.make(card_path, self._listing, self._settings(), self._menu, self._titles, self._paths)),
                "source": self.source()}

    def app_icon(self, card_path: str, path: str) -> str:
        """switch 里一个软件的图标（data: 地址），没有就是空的。"""
        run._inside(card_path, path)            # 不在卡里的会报错
        program = plan.app_file(card_path, path)
        icon = ports.read_icon(program) if program else b""
        return "data:image/jpeg;base64," + base64.b64encode(icon).decode() if icon else ""

    def set_group(self, group_id: str, on: bool, card_path: str | None = None) -> dict:
        if group_id not in rules.GROUP_DEFAULTS:
            return {"error": f"这个类别不能开关：{group_id}"}
        settings = self._settings()
        # 移植游戏这些要看卡上的内容才知道是哪一类，所以有卡就按卡上的算
        probe = (self._rules(card_path) if card_path else
                 rules.RuleSet(settings["groups"], {}, [], [], self._listing.files if self._listing else None))
        # 整组重新勾选时，把组里单独设过的项一起还原
        user = {p: v for p, v in settings["user"].items() if probe.group_of(rules.norm(p)) != group_id}
        self._save(groups={**settings["groups"], group_id: bool(on)}, user=user)
        return {"ok": True}

    def set_rule(self, card_path: str, path: str, keep: bool) -> dict:
        return self.set_rules(card_path, [path], keep)

    def set_rules(self, card_path: str, paths: list[str], keep: bool) -> dict:
        """把这些路径设成保留或清除。结果和不设规则时一样的，就不留规则。"""
        targets = {rules.norm(p): p for p in paths}
        user = {p: v for p, v in self._settings()["user"].items() if rules.norm(p) not in targets}
        self._save(user=user)
        ruleset = self._rules(card_path)
        for key, path in targets.items():
            if ruleset.evaluate(key).keep != bool(keep):
                user[path] = "keep" if keep else "del"
        self._save(user=user)
        return {"ok": True}

    def children(self, card_path: str, path: str) -> list[dict]:
        """列出一个文件夹里面的东西，给页面一层层点进去用。path 为空表示卡的根目录。"""
        path = path.strip("/\\")
        folder = run._inside(card_path, path) if path else card_path
        ruleset = self._rules(card_path)
        try:
            entries = sorted(os.scandir(folder), key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()))
        except OSError:
            return []
        if not path:
            entries = [e for e in entries if e.name.lower() not in rules.IGNORED_ROOTS]
        rows = []
        for entry in entries[:plan.MAX_ITEMS]:
            rel = f"{path}/{entry.name}" if path else entry.name
            rows.append(plan.describe(card_path, rel, entry.is_dir(follow_symlinks=False), ruleset.evaluate(rules.norm(rel)), ruleset))
        return rows

    def clear_rule(self, path: str) -> dict:
        settings = self._settings()
        self._save(user={p: v for p, v in settings["user"].items() if rules.norm(p) != rules.norm(path)})
        return {"ok": True}

    def rule_list(self, card_path: str) -> list[dict]:
        rows = self._rules(card_path).listing()
        for row in rows:
            row["hit"] = os.path.exists(os.path.join(card_path, row["path"]))
        return rows

    # ---- 执行 ----

    def _busy(self) -> bool:
        return self._job is not None and self._job.snapshot()["running"]

    def _run(self, title: str, steps: list[str], work, card_path: str, hurt: str = "可从快照恢复") -> dict:
        """hurt：停止时卡上已经改动了，日志里补一句怎么回事。"""
        def logged(job: Job):
            snapshots.begin()
            try:
                result = work(job)
            except Cancelled:
                api.oplog_add(TOOL_NAME, title, "已停止" + (f"，{hurt}" if job.snapshot()["danger"] else ""), ok=False)
                raise
            except Exception as exc:
                api.oplog_add(TOOL_NAME, title, f"失败：{api.explain(exc)}", ok=False)
                raise
            snapshots.finished()
            api.oplog_add(TOOL_NAME, title, result.pop("log", card_path))
            return result

        self._job = Job(title, steps).start(logged)
        return {"ok": True, "steps": steps}

    def _stale_online(self) -> bool:
        """要用这个窗口里下载好的在线整合包时，先问一下服务器：换了新包就重新读清单（旧的下载随之作废）。
        问不到服务器就照常用下载好的。"""
        listing = self._listing
        now = source.remote_identity(listing.location)
        if not now or source.same_file(listing.remote or {}, now):
            return False
        self.use_source("online")
        return True

    def _check_start(self, card_path: str) -> str | None:
        return card.check_target(card_path) or ("已经有任务在进行" if self._busy() else None)

    def start(self, card_path: str, expect_delete: int | None = None) -> dict:
        """expect_delete 是用户在确认框里看到的删除数量；和现在算出来的对不上就不开始。"""
        reason = self._check_start(card_path)
        if reason:
            return {"error": reason}
        todo = plan.make(card_path, self._listing, self._settings(), self._menu, self._titles, self._paths)
        if todo.cached and self._stale_online():
            return {"error": "在线整合包刚刚更新了，已经重新读取，请再确认一次", "replan": True}
        if expect_delete is not None and todo.delete_files != expect_delete:
            return {"error": f"卡上的内容变了（现在要清掉 {todo.delete_files} 个文件，确认时是 {expect_delete} 个），请重新确认",
                    "replan": True}
        if not todo.listing and not todo.deletes and not todo.picks:
            return {"error": "没有需要清理的东西"}

        def work(job: Job) -> dict:
            result = run.update(job, todo)
            listing = todo.listing
            if listing:                                # 换好整合包后，把对得上商店的插件补上 .get 记录，以后能在商店更新
                try:
                    result["adopted"] = self._adopt_records(card_path)
                except Exception:
                    result["adopted"] = 0
            if listing and self._settings().get("defaults_next"):
                self._save(defaults_next=False)        # 这次换包已经恢复成默认的了，以后照常保留卡上的设置
            parts = [card_path, ("仅清理" if not listing and todo.deletes else "仅下载内容" if not listing
                                 else "在线" if listing.kind == "online" else "本地")
                     + ("（用已下载的包）" if todo.cached else "")]
            if result["deleted"]:
                parts.append(f"清掉 {result['deleted']}")
            if listing:
                parts.append(f"装入 {result['installed']}")
            if result["extras"]:
                parts.append("附加功能 " + "、".join(result["extras"]))
            result["log"] = " · ".join(parts)
            result["card"] = card.info(card_path)
            return result

        return self._run(todo.title, todo.steps, work, card_path)

    def progress(self) -> dict:
        return self._job.snapshot() if self._job else {"running": False, "idle": True}

    def pause(self, paused: bool) -> dict:
        if self._job:
            self._job.pause(bool(paused))
        return {"ok": True}

    def stop(self) -> dict:
        if self._job:
            self._job.cancel()
        return {"ok": True}

    # ---- 固件 ----

    def firmware_list(self, card_path: str | None = None) -> dict:
        hos = card.info(card_path)["hos"] if card_path and os.path.isdir(card_path) else None

        def mark(items: list[dict]) -> list[dict]:
            for item in items:
                item["compatible"] = None if not (hos and item["version"]) else (
                    tuple(map(int, item["version"].split("."))) <= tuple(map(int, hos.split("."))))
            return items

        result = {"local": mark(firmware.local()), "online": [], "online_error": "", "hos": hos}
        try:
            result["online"] = mark(firmware.online())
            for item in result["online"]:
                item["downloaded"] = firmware.downloaded(item)
        except Exception as exc:
            result["online_error"] = f"拿不到在线固件列表。{api.report(exc, '读在线固件列表')}"
        return result

    def firmware_add(self, path: str | None = None) -> dict:
        """加到本地固件。压缩包里还有整合包的话带上 package: True，页面问要不要用它更新。"""
        path = path or self._dialog("OPEN", ARCHIVE_FILTER)
        if not path:
            return {"cancelled": True}
        contents = source.inspect(path)
        if contents is None:
            return {"error": "读不了这个压缩包，可能已经损坏，或者不是 zip、7z、rar"}
        if not contents.firmware:
            return {"error": "这个压缩包里没有固件文件（.nca）"}
        try:
            added = firmware.add_local(path, contents)
        except Exception as exc:
            return {"error": api.report(exc, "添加本地固件")}
        return {"path": added[0], "names": [os.path.splitext(os.path.basename(p))[0] for p in added],
                "package": contents.package, "source": path}

    def firmware_delete(self, path: str) -> dict:
        try:
            firmware.delete_local(path)
        except OSError as exc:
            return {"error": api.explain(exc)}
        return {"ok": True}

    def firmware_install(self, card_path: str, item: dict) -> dict:
        reason = self._check_start(card_path)
        if reason:
            return {"error": reason}
        reuse = firmware.cached(item)

        def work(job: Job) -> dict:
            result = run.firmware(job, card_path, item, reuse)
            result["log"] = f"{item['name']} → {card_path}" + ("（用已下载的固件）" if reuse else "")
            return result

        return self._run("安装固件", plan.firmware_steps(item, reuse), work, card_path,
                         f"卡上的 {item['name']} 文件夹里固件不完整")

    # ---- 快照 ----

    def snapshots(self) -> dict:
        return {"items": snapshots.list_all(), "mb": snapshots.total_mb(), "max": snapshots.MAX_SNAPSHOTS, "kept": tidy.kept(TOOL_ID, "snapshots")}

    def snapshot_restore(self, snapshot_id: str, card_path: str) -> dict:
        reason = self._check_start(card_path)
        if reason:
            return {"error": reason}

        def work(job: Job) -> dict:
            result = run.restore(job, snapshot_id, card_path)
            result["log"] = f"{result['files']} 个文件 → {card_path}"
            return result

        return self._run("恢复快照", [plan.R_RESTORE], work, card_path)

    def snapshot_delete(self, snapshot_id: str) -> dict:
        snapshots.delete(snapshot_id)
        return self.snapshots()

    def snapshot_delete_all(self) -> dict:
        snapshots.delete_all()
        return self.snapshots()
