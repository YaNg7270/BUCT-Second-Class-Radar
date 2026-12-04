import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from server import Desk, Handler, Problem


def brief(id=5, revision=1, title="志愿服务招募"):
    return {"id": id, "revision": revision, "title": title, "screening_layer": "A",
            "deadline": {"normalized": "2026-12-03T19:00:00+00:00"}, "source": {"name": "学在材院"}}


def snapshot(*items, cursor):
    return {"activities": list(items), "count": len(items), "cursor": cursor}


def delta(*events, cursor, more=False):
    return {"changes": list(events), "next_cursor": cursor, "has_more": more}


def upsert(item, sequence):
    return {"id": item["id"], "revision": item["revision"], "operation": "upsert",
            "sequence": sequence, "activity": item}


class DeskTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "desk.db"
        self.desk = Desk(self.path)

    def sync(self, pages, full=False):
        with patch("server.fetch_page", side_effect=pages) as fetch_page:
            self.desk.sync(full)
            return [call.args[0] for call in fetch_page.call_args_list]

    def test_state_and_personal_tasks_survive_source_changes_and_restart(self):
        desk = self.desk
        self.assertIsNone(desk.state()["cursor"])
        item = brief()
        self.assertEqual(self.sync([snapshot(item, cursor=4)]), ["activities"])
        desk.create({"activity_id": 5})
        created, = desk.state()["tasks"]
        self.assertEqual(created["due"], "2026-12-04")
        desk.change(created["id"], {"title": "我的安排", "notes": "带上材料", "due": "2026-12-05",
                                    "done": True, "remind_at": "2026-12-05T09:10"})
        edited = desk.state()["tasks"]
        desk.create({"activity_id": 5})
        self.assertEqual(desk.state()["tasks"], edited)
        corrected = brief(revision=2, title="更新的公告")
        paths = self.sync([delta(upsert(corrected, 5), cursor=5, more=True),
                           delta({"sequence": 6, "operation": "remove", "id": 5, "revision": 3}, cursor=6)])
        self.assertEqual(paths, ["changes?cursor=4&limit=100", "changes?cursor=5&limit=100"])
        restored = Desk(self.path)
        self.assertEqual(restored.state()["activities"], [])
        self.assertEqual(restored.state()["tasks"], edited)
        self.assertEqual(restored.state()["cursor"], 6)
        restored.change(created["id"], {"done": False})
        self.assertFalse(restored.state()["tasks"][0]["done"])
        restored.change(created["id"], None)
        self.assertEqual(restored.state()["tasks"], [])

    def test_full_repair_replaces_source_and_offline_attempts_keep_cache(self):
        self.sync([snapshot(brief(), cursor=10)])
        self.desk.create({"activity_id": 5})
        saved = self.desk.state()
        with self.assertRaises(Problem):
            self.sync([Problem(502, "离线")])
        self.assertEqual(self.desk.state(), saved)
        with self.assertRaises(Problem):
            self.sync([snapshot(brief(7), {"id": "bad"}, cursor=20)], full=True)
        self.assertEqual(self.desk.state(), saved)
        self.sync([snapshot(brief(5, 3, "新版本"), cursor=13)], full=True)
        self.sync([snapshot(brief(5, 3, "同版本重放"), cursor=13)], full=True)
        self.sync([snapshot(brief(5, 2, "旧版本"), cursor=13)], full=True)
        self.assertEqual(self.desk.state()["activities"][0]["title"], "新版本")
        self.sync([snapshot(cursor=1)], full=True)
        repaired = self.desk.state()
        self.assertEqual(repaired["cursor"], 1)
        self.assertEqual(repaired["activities"], [])
        self.assertEqual(repaired["tasks"], saved["tasks"])

    def test_malformed_page_rolls_back_and_retry_resumes_from_last_complete_page(self):
        self.sync([snapshot(cursor=0)])
        with self.assertRaises(Problem):
            self.sync([delta(upsert(brief(), 1), cursor=1, more=True),
                       delta(upsert(brief(8), 2), upsert(brief(9), 2), cursor=2)])
        state = Desk(self.path).state()
        self.assertEqual(state["cursor"], 1)
        self.assertEqual([a["id"] for a in state["activities"]], [5])
        self.sync([delta(upsert(brief(8), 2), cursor=2)])
        self.assertEqual({a["id"] for a in self.desk.state()["activities"]}, {5, 8})
        self.sync([delta(upsert(brief(8, 3, "改为周五"), 3), cursor=3)])
        self.sync([delta(upsert(brief(8, 2, "旧版本"), 4), cursor=4)])
        self.assertIn("改为周五", [a["title"] for a in self.desk.state()["activities"]])

    def test_same_origin_http_lifecycle(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.desk = self.desk
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            def request(method, path, data=None, **headers):
                conn = HTTPConnection(*server.server_address, timeout=5)
                try:
                    conn.request(method, path, json.dumps(data) if data is not None else None,
                                 {"Content-Type": "application/json", **headers})
                    res = conn.getresponse()
                    return res.status, json.loads(res.read())
                finally:
                    conn.close()
            try:
                self.assertEqual(request("GET", "/api/state")[1]["tasks"], [])
                status, state = request("POST", "/api/tasks", {"title": " 实验报告 ", "notes": "草稿"})
                self.assertEqual(status, 200)
                task = state["tasks"][0]
                self.assertEqual(task["title"], "实验报告")
                url = f"/api/tasks/{task['id']}"
                self.assertEqual(request("PATCH", url, {"due": "2026-02-30"})[0], 400)
                self.assertEqual(request("PATCH", url, {"remind_at": "no"})[0], 400)
                self.assertEqual(request("PATCH", url, {"done": True})[1]["tasks"][0]["done"], True)
                self.assertEqual(request("DELETE", url, Origin="http://another-site.invalid")[0], 403)
                self.assertEqual(request("GET", "/api/state", Host="foreign.invalid")[0], 403)
                self.assertEqual(request("DELETE", url)[1]["tasks"], [])
                self.assertEqual(request("DELETE", url)[0], 404)
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
