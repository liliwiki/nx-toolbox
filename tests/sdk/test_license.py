"""激活：核对签名、认电脑、免费次数、临时码、订单。服务器用假的，签名用测试自己的密钥。"""

import base64
import hashlib
import json
import secrets
import shutil
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402

from nxsdk import license  # noqa: E402

# ---- 测试用的 P-256 签名，只求能用 ----
P = 0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff
N = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
G = (0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296, 0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5)


def _add(a, b):
    if a is None or b is None:
        return a or b
    if a[0] == b[0] and (a[1] + b[1]) % P == 0:
        return None
    slope = ((3 * a[0] * a[0] - 3) * pow(2 * a[1], -1, P) if a == b else (b[1] - a[1]) * pow(b[0] - a[0], -1, P)) % P
    x = (slope * slope - a[0] - b[0]) % P
    return x, (slope * (a[0] - x) - a[1]) % P


def _times(k, point):
    out = None
    while k:
        if k & 1:
            out = _add(out, point)
        point, k = _add(point, point), k >> 1
    return out


SECRET = secrets.randbelow(N - 1) + 1
PUBLIC = "".join(f"{v:064x}" for v in _times(SECRET, G))
b64 = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=").decode()  # noqa: E731


def sign(**payload):
    data = b64(json.dumps({"v": 1, "issued": int(time.time()), **payload}).encode())
    k = secrets.randbelow(N - 1) + 1
    r = _times(k, G)[0] % N
    s = pow(k, -1, N) * (int(hashlib.sha256(data.encode()).hexdigest(), 16) + r * SECRET) % N
    return f"{data}.{b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


HERE, OTHER = {"board": "a" * 32, "win": "b" * 32}, {"board": "c" * 32, "win": "b" * 32}
DAY = 86400


class Case(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(license.FOLDER, ignore_errors=True)
        self.calls, self.answers = [], {}
        for patch in (mock.patch.object(license, "PUBLIC_KEYS", (PUBLIC,)), mock.patch.object(license, "machine", lambda: dict(HERE)),
                      mock.patch.object(license, "_post", self.post), mock.patch.object(license, "_ask", support.real_ask), mock.patch.object(license, "_report_later", license.report_uses)):
            patch.start()
            self.addCleanup(patch.stop)

    def post(self, name, body=None):
        self.calls.append((name, body))
        answer = self.answers.get(name, license.Offline("没网"))
        if isinstance(answer, Exception):
            raise answer
        return answer(body) if callable(answer) else answer

    def later(self, seconds):
        real = time.time
        patch = mock.patch.object(license.time, "time", lambda: real() + seconds)
        patch.start()
        self.addCleanup(patch.stop)

    def serve(self, **used):
        """假的服务器：照 server/rules.js 的规矩记免费次数。返回占着和做成了的 {id: [工具, 状态]}。"""
        uses = {f"以前{tool}{n}": [tool, "done"] for tool, count in used.items() for n in range(count)}

        def free(body):
            for result in body["results"]:
                if result["ok"]:
                    uses[result["id"]] = [result["tool"], "done"]
                elif uses.get(result["id"], [0, ""])[1] == "open":
                    del uses[result["id"]]
            tool, use_id = body.get("tool"), body.get("id")
            count = {t: {"used": sum(u[0] == t for u in uses.values()), "limit": n} for t, n in license.FREE.items()}
            if use_id and use_id in uses:
                if uses[use_id][1] != "open":
                    raise license.LicenseError("用掉了", "spent", {})
            elif use_id:
                if count[tool]["used"] >= count[tool]["limit"]:
                    raise license.LicenseError("用完了", "used_up", {"ticket": sign(kind="free", id="", machine=HERE, nonce=body["nonce"], uses=count)})
                uses[use_id] = [tool, "open"]
                count[tool]["used"] += 1
            return {"ticket": sign(kind="free", id=use_id or "", tool=tool, machine=HERE, nonce=body["nonce"], uses=count)}
        self.answers["free"] = free
        return uses

    def refused(self, tool="saves", **how):
        use, answer = license.begin(tool, "换卡", **how)
        self.assertFalse(use.id)
        self.assertTrue(answer["license"])
        return answer["error"]

    def start(self, tool="saves", **how):
        use, answer = license.begin(tool, "换卡", **how)
        self.assertIsNone(answer)
        return use


class Tickets(Case):
    def test_changed_ticket_is_refused(self):
        good = sign(kind="full", id="1", machine=HERE, expires=None)
        self.assertEqual(license.read_ticket(good)["kind"], "full")
        data, sig = good.split(".")
        forged = b64(json.dumps({"v": 1, "kind": "full", "machine": HERE}).encode())
        for bad in (f"{forged}.{sig}", f"{data}.{sig[:-4]}AAAA", data, "", "a.b", "é.é", f"{data}.{sig}.x"):
            with self.subTest(bad=bad[:12]):
                self.assertIsNone(license.read_ticket(bad))

    def test_real_keys_are_valid_points(self):
        for key in ("b0867b3541e1a61548bd295e734c2afa40b2b619aad1447654f2a7b7f6628d54c572bd6b749310e2fd2c91c0c61486a770ac86baf817ce0b206343a1faf5c254",
                    "e0156decb7f746423b666323164319947fe5ee35b7bc0e62464bedfc5b7bd8a635e9f48dd0c700bfbf8101d0f97bb3c84c2462092744a7b1b9bd58c140cb071c"):
            x, y = int(key[:64], 16), int(key[64:], 16)
            self.assertEqual((y * y - x ** 3 + 3 * x - 0x5ac635d8aa3a93e7b3ebbd55769886bc651d06b0cc53b0f63bce3c3e27d2604b) % P, 0)

    def test_ticket_for_another_pc_does_not_count(self):
        license._save("full.txt", sign(kind="full", id="1", machine=OTHER, expires=None))
        self.assertFalse(license.state()["full"])
        with self.assertRaises(license.LicenseError):
            license.activate(sign(kind="full", id="1", machine=OTHER, expires=None))

    def test_hand_signed_ticket_can_be_pasted(self):
        text = sign(kind="full", id="1", machine=HERE, expires=None)
        self.assertEqual(license.activate(f" {text[:40]}\n{text[40:]} ")["kind"], "full")
        self.assertEqual(self.calls, [])


class Machine(unittest.TestCase):
    def table(self, raw):
        bios = bytes([0, 4, 0, 0]) + b"vendor\0\0"
        return b"\0" * 8 + bios + bytes([1, 0x1B, 1, 0]) + b"\1\2\3\4" + raw + b"\0" * 3 + b"\0\0"

    def test_board_uuid(self):
        import uuid
        real = uuid.UUID("4c4c4544-0051-3510-8052-b4c04f4a3132")
        self.assertEqual(license._board_uuid(self.table(real.bytes_le)), str(real))
        fake = uuid.UUID("03000200-0400-0500-0006-000700080009")
        for raw in (b"\0" * 16, b"\xff" * 16, fake.bytes_le):
            self.assertEqual(license._board_uuid(self.table(raw)), "")
        self.assertEqual(license._board_uuid(b""), "")

    def test_this_pc_has_an_id(self):
        here = license.machine()
        self.assertTrue(here["win"])
        self.assertEqual(here, license.machine())

    def test_console_ids(self):
        self.assertEqual(license.console_ids("AB12 ", ""), license.console_ids("ab12"))
        self.assertEqual(len(license.console_ids("ab12", "nx63")), 2)
        self.assertEqual(license.console_ids(), [])


class Free(Case):
    def test_only_success_counts(self):
        uses = self.serve()
        self.start().failed()
        self.assertEqual((uses, license.state()["free"]["saves"]), ({}, 1))
        self.start().done()
        self.assertEqual([u[1] for u in uses.values()], ["done"])
        self.assertIn("免费次数已经用完", self.refused())
        self.assertEqual(license.state()["free"], {"beautify": 3, "saves": 0, "games": 1})
        self.start("beautify").done()
        self.assertEqual(license.free_left("beautify"), {"left": 2})

    def test_needs_network_every_time(self):
        self.assertIn("要联网核对", self.refused())
        self.serve()
        self.start().failed()
        self.answers.clear()
        self.assertIn("要联网核对", self.refused())
        self.assertEqual(license.free_left("saves"), {"left": 1, "offline": True})

    def test_network_lost_in_the_middle_is_reported_later(self):
        uses = self.serve()
        use = self.start()
        answer = self.answers.pop("free")
        use.done()
        self.assertEqual([u[1] for u in uses.values()], ["open"])
        self.answers["free"] = answer
        self.assertIn("免费次数已经用完", self.refused())
        self.assertEqual([u[1] for u in uses.values()], ["done"])
        self.assertEqual(list(license.FOLDER.glob("use-*.json")), [])

    def test_deleting_the_local_files_does_not_help(self):
        self.serve()
        self.start()
        license._live.clear()
        shutil.rmtree(license.FOLDER)
        self.assertIn("免费次数已经用完", self.refused())

    def test_tool_killed_halfway_is_given_back(self):
        uses = self.serve()
        self.start()
        license._live.clear()                              # 像是进程没了
        self.start().done()
        self.assertEqual(len(uses), 1)

    def test_old_or_forged_answers_are_refused(self):
        self.serve()
        good = self.answers["free"]
        old = good({"results": [], "nonce": "旧的", "tool": "saves", "id": "x"})
        for answer in (old, {}, {"ticket": "a.b"}, {"ticket": sign(kind="full", id="1", machine=HERE)}):
            self.answers["free"] = answer
            self.assertIn("要联网核对", self.refused("beautify"))
        self.answers["free"] = lambda body: good({**body, "id": "别的一次"})
        self.assertIn("要联网核对", self.refused("beautify"))

    def test_answer_lost_on_the_way_is_given_back(self):
        uses = self.serve()
        good = self.answers["free"]

        def lost(body):
            good(body)
            raise license.Offline("回答没收到")
        self.answers["free"] = lost
        self.assertIn("要联网核对", self.refused())
        self.assertEqual(len(uses), 1)
        self.answers["free"] = good
        self.start().done()
        self.assertEqual(len(uses), 1)

    def test_second_half_never_waits_for_the_network(self):
        uses = self.serve()
        first = self.start()
        first.hold()
        self.assertEqual([u[1] for u in uses.values()], ["open"])
        answer = self.answers.pop("free")
        self.assertIn("要联网核对", self.refused(held=first.id))
        second = self.start(held=first.id, offline=True)
        self.answers["free"] = answer
        second.failed()                                    # 没写成：退回，再来还是这一次
        self.start(held=first.id, offline=True).done()
        self.assertEqual(uses, {first.id: ["saves", "done"]})
        self.assertIn("免费次数已经用完", self.refused(held=first.id, offline=True))

    def test_giving_back(self):
        uses = self.serve()
        use = self.start()
        use.hold()
        license.give_back("saves", use.id)
        self.assertEqual(uses, {})


class Full(Case):
    def activate(self):
        self.answers["activate"] = {"ticket": sign(kind="full", id="1", machine=HERE, expires=None)}
        return license.activate("nx-2222-3333-4444")

    def test_works_forever_without_network(self):
        self.assertEqual(self.activate()["code"], "NX-2222-3333-4444")
        self.answers.clear()
        self.later(3650 * DAY)
        for tool in license.FREE:
            use = self.start(tool)
            self.assertFalse(use.id)
            use.done()
        self.assertEqual(license.free_left("saves"), {"full": True})
        self.assertIsNone(license.start_flash(["x"])[1])

    def test_only_a_signed_answer_takes_it_away(self):
        self.activate()
        for answer in (license.Offline("没网"), license.LicenseError("出错"), {"state": "unknown"}, {"state": "revoked"}, {"state": "revoked", "ticket": "a.b"},
                       {"state": "revoked", "ticket": sign(kind="revoked", id="别的")}):
            license._note(checked=0)
            self.answers["check"] = answer
            self.assertTrue(license.refresh()["full"])
        license._note(checked=0)
        self.answers["check"] = {"state": "revoked", "ticket": sign(kind="revoked", id="1")}
        self.assertFalse(license.refresh()["full"])

    def test_refusal_reaches_the_page(self):
        import host
        self.answers["activate"] = license.LicenseError("满了", "full", {"error": "满了", "reason": "full", "devices": [{"id": "d"}]})
        answer = host.LauncherApi._licensed(license.activate, "NX-1")
        self.assertEqual((answer["error"], answer["reason"], answer["devices"]), ("满了", "full", [{"id": "d"}]))


BOUGHT = lambda **how: sign(kind="set", id="2", machine=HERE, expires=None, tools=["beautify", "saves"], **how)  # noqa: E731


class Set(Case):
    """新的买断：只包含授权里写着的工具，换卡和线刷另外按次收费。"""

    def test_covers_only_its_tools(self):
        self.answers["activate"] = {"ticket": BOUGHT()}
        state = license.activate("NX-2222-3333-4444")
        self.assertEqual((state["kind"], state["full"], state["set"], state["code"]), ("set", False, ["beautify", "saves"], "NX-2222-3333-4444"))
        self.assertEqual(self.calls[-1][1]["v"], 2)
        self.answers.clear()
        for tool in ("beautify", "saves"):
            self.assertFalse(self.start(tool, need_code="要码").id)
            self.assertEqual(license.free_left(tool), {"full": True})
        self.assertIn("要联网核对", self.refused("partition"))
        self.assertIsNotNone(license.start_flash(["c1"])[1])

    def test_same_console_again_is_not_counted(self):
        self.answers["free"] = lambda body: {"ticket": sign(kind="free", id="", machine=HERE, nonce=body["nonce"], uses={}, again=body.get("consoles") == ["c1"])}
        self.assertTrue(license.free_left("flash", ["c1"])["again"])
        self.assertNotIn("again", license.free_left("flash", ["c2"]))
        self.assertNotIn("again", license.free_left("flash"))

    def test_revoked_alone(self):
        license._keep(BOUGHT())
        license._keep(sign(kind="full", id="1", machine=HERE, expires=None))
        self.answers["check"] = lambda body: {"state": "revoked", "ticket": sign(kind="revoked", id="2")} if body["id"] == "2" else {"state": "ok"}
        state = license.refresh()
        self.assertEqual((state["full"], state["set"]), (True, []))


class Temp(Case):
    """临时码：给一个工具多用一次。"""

    def setUp(self):
        super().setUp()
        support.uses.reset(saves=1)
        self.addCleanup(support.uses.reset)
        patch = mock.patch.object(license, "_ask", self.ask)
        patch.start()
        self.addCleanup(patch.stop)

    def ask(self, tool=None, use_id=None, **how):
        self.how = how
        permit = support.uses.ask(tool, use_id, **how)
        license._show({**permit, "issued": 0})
        return permit

    def enter(self, tool):
        uses = {t: {"used": 0, "limit": n} for t, n in license.FREE.items()}

        def answer(body):
            support.uses.codes.append(tool)
            return {"tool": tool, "ticket": sign(kind="free", id="", machine=HERE, nonce=body["nonce"], uses={**uses, tool: {**uses.get(tool, {}), "temp": 1}})}
        self.answers["activate"] = answer
        return license.activate("XS-2222-3333")

    def test_entering_shows_it_and_is_not_an_activation(self):
        state = self.enter("saves")
        self.assertEqual((state["kind"], state["tool"], state["full"], state["temp"]), ("temp", "saves", False, {"partition": 0, "saves": 1, "flash": 0}))
        self.assertFalse((license.FOLDER / "full.txt").exists())
        self.assertEqual(license.free_left("saves"), {"left": 1, "temp": 1})

    def test_saves_free_use_first_then_the_code(self):
        self.enter("saves")
        self.start("saves").done()
        self.assertEqual(license.free_left("saves"), {"left": 0, "temp": 1})
        self.start("saves").failed()
        self.assertEqual(license.free_left("saves"), {"left": 0, "temp": 1}, "没做成要退回")
        self.start("saves", need_code="要码").done()
        self.assertEqual(license.free_left("saves"), {"left": 0})
        self.assertIn("要码", self.refused("saves", need_code="要码"))
        self.assertIn("免费次数已经用完", self.refused("saves"))

    def test_code_is_for_one_tool(self):
        self.enter("saves")
        self.assertIn("按台收费", license.start_flash(["c1"])[1]["error"])

    def test_swap_has_no_free_use(self):
        support.uses.reset(partition=0, system=0)
        self.assertIn("按次收费", self.refused("partition"))
        self.assertIn("要先激活", self.refused("system"))
        self.assertEqual(license.free_left("partition"), {"left": 0})
        self.enter("partition")
        self.start("partition").done()
        self.assertIn("按次收费", self.refused("partition"))

    def test_flash_interrupted_and_finished_later_counts_once(self):
        self.enter("flash")
        use, refused = license.start_flash(["c1", "k1"])
        self.assertIsNone(refused)
        self.assertEqual(self.how, {"temp": True, "consoles": ["c1", "k1"]})
        use.hold()
        license._live.clear()                              # 断电
        license.report_uses()
        self.assertEqual(list(support.uses.open), [use.id], "写到一半的不退回")
        support.uses.online = False
        license.spend("flash", use.id)
        support.uses.online = True
        license.report_uses()
        self.assertEqual(support.uses.done("flash"), 1)
        self.assertIsNotNone(license.start_flash(["c1"])[1])

    def test_flash_restored_is_given_back(self):
        self.enter("flash")
        use, _ = license.start_flash(["c1"])
        use.hold()
        license.give_back("flash", use.id)
        self.assertIsNone(license.start_flash(["c1"])[1])

    def test_full_needs_no_code(self):
        license._keep(sign(kind="full", id="1", machine=HERE, expires=None))
        use, refused = license.start_flash(["c1"])
        self.assertEqual((use.id, refused), ("", None))
        license.spend("flash", use.id)
        self.assertEqual(list(license.FOLDER.glob("use-*.json")), [])

    def test_server_refusal_reaches_the_user(self):
        with mock.patch.object(license, "_ask", side_effect=license.LicenseError("另一台主机", "other_console")):
            self.assertIn("另一台主机", license.start_flash(["c2"])[1]["error"])


class Orders(Case):
    def test_claiming_does_not_activate_confirming_does(self):
        self.answers["order"] = {"no": "12345", "state": "open", "amount": 29, "item": "set"}
        self.answers["claim"] = {"no": "12345", "state": "claimed", "amount": 29, "item": "set"}
        license.order("set")
        self.assertEqual((self.calls[-1][1]["item"], license.state()["orders"]), ("set", {}), "没说付过款不算在等")
        license.claim("12345")
        self.assertEqual((license.state()["set"], license.state()["orders"]), ([], {"set": "12345"}))
        self.answers["orderstate"] = {"no": "12345", "state": "done", "item": "set", "code": "NX-2222-3333-4444", "ticket": BOUGHT()}
        state = license.refresh()                         # 工具箱关着的时候确认的，下次打开就激活
        self.assertEqual((state["full"], state["set"], state["orders"], state["code"]), (False, ["beautify", "saves"], {}, "NX-2222-3333-4444"))

    def test_bought_uses_arrive_and_other_orders_keep_waiting(self):
        for no, item in (("11111", "flash10"), ("22222", "set"), ("33333", "partition")):
            self.answers["order"] = self.answers["claim"] = {"no": no, "state": "open" if no == "33333" else "claimed", "amount": 1, "item": item}
            license.order(item)
        self.assertEqual(license.state()["orders"], {"flash10": "11111", "set": "22222"})

        def answer(body):
            if body["no"] != "11111":
                return {"no": body["no"], "state": "claimed" if body["no"] == "22222" else "open", "item": "set" if body["no"] == "22222" else "partition"}
            return {"no": "11111", "state": "done", "item": "flash10", "tool": "flash", "times": 10, "code": "XS-2222-3333",
                    "ticket": sign(kind="free", id="", machine=HERE, nonce=body["nonce"], uses={"flash": {"used": 0, "limit": 0, "temp": 10}})}
        self.answers["orderstate"] = answer
        state = license.refresh()
        self.assertEqual((state["temp"]["flash"], state["orders"], state["code"]), (10, {"set": "22222"}, ""))
        self.later(9 * DAY)                                # 没说付过款的，过几天不再问；说过的一直问
        license.refresh()
        self.assertEqual(list(license._orders()), ["22222"])
        self.answers["orderstate"] = license.LicenseError("找不到", "unknown")
        self.assertEqual(license.refresh()["orders"], {})

    def test_order_left_by_an_older_version(self):
        license._note(order="12345")
        self.answers["orderstate"] = {"no": "12345", "state": "done", "item": None, "code": "NX-2222-3333-4444", "ticket": sign(kind="full", id="1", machine=HERE, expires=None)}
        state = license.refresh()
        self.assertEqual((state["full"], state["orders"]), (True, {}))


class Server(unittest.TestCase):
    """真的走一遍 HTTP：拒绝的原因要传得过来，回答看不懂或出错算连不上。"""

    def answer(self, status, body):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(status)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass
        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with mock.patch.object(license, "SERVER", f"http://127.0.0.1:{server.server_port}/"):
            return support.real_post("x", {})

    def test_answers(self):
        self.assertEqual(self.answer(200, b'{"a": 1}'), {"a": 1})
        with self.assertRaises(license.LicenseError) as caught:
            self.answer(409, json.dumps({"error": "作废了", "reason": "voided"}).encode())
        self.assertEqual((str(caught.exception), caught.exception.reason), ("作废了", "voided"))
        for status, body in ((500, b'{"error": "x", "reason": "server"}'), (403, b"<html>"), (200, b"<html>"), (200, b"[]")):
            with self.subTest(status=status, body=body), self.assertRaises(license.Offline):
                self.answer(status, body)


if __name__ == "__main__":
    unittest.main()
