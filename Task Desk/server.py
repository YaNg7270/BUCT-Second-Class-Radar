"""Windows-local task desk. Run with Python 3.12, then open http://127.0.0.1:8787."""

import argparse
import json
import mimetypes
import re
import sqlite3
import threading
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
BASE = "http://120.48.185.50:9090/api/v1/platform/second-class/"
VERSION = "platform-api-v1"
SQL_MAX = 2**63 - 1


class Problem(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def fetch(path):
    try:
        with urlopen(BASE + path, timeout=12) as response:
            mime = response.headers.get_content_type()
            content = response.read(32 * 1024 * 1024 + 1)
    except HTTPError as error:
        if error.code == 404 and path.startswith("media/"):
            raise Problem(404, "这张报名图片暂时无法读取") from error
        raise Problem(502, "二课服务暂时无法访问，请稍后重试") from error
    except (URLError, OSError, HTTPException) as error:
        raise Problem(502, "连接二课服务失败，请检查网络后重试") from error
    if len(content) > 32 * 1024 * 1024:
        raise Problem(502, "二课服务返回的数据过大")
    return mime, content


def fetch_page(path):
    _, content = fetch(path)
    try:
        data = json.loads(content)
    except (ValueError, UnicodeError) as error:
        raise Problem(502, "二课服务返回了无效的数据") from error
    if not isinstance(data, dict) or data.get("api_version") != VERSION:
        raise Problem(502, "二课服务的数据版本无法识别")
    return data


def integer(value, minimum=1):
    return type(value) is int and minimum <= value <= SQL_MAX


def check_activity(item):
    if not (isinstance(item, dict) and item.get("screening_layer") == "A"
            and integer(item.get("id")) and integer(item.get("revision"))
            and isinstance(item.get("title"), str) and item["title"].strip()):
        raise Problem(502, "二课活动格式有误，请重新同步")


def save_activity(db, item):
    db.execute("""
        INSERT INTO activities(id, revision, brief) VALUES(?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET revision=excluded.revision, brief=excluded.brief
        WHERE excluded.revision > activities.revision
    """, (item["id"], item["revision"], json.dumps(item, ensure_ascii=False)))


def task_values(data):
    values = dict(data)
    for key, value in values.items():
        if key == "done":
            if type(value) is not bool:
                raise Problem(400, "完成状态无效")
        elif key not in {"title", "notes", "due", "remind_at"} or not isinstance(value, str):
            raise Problem(400, "任务字段无效")
    if "title" in values:
        values["title"] = values["title"].strip()
        if not values["title"]:
            raise Problem(400, "请输入任务名称")
    try:
        due = values.get("due")
        if due and date.fromisoformat(due).isoformat() != due:
            raise ValueError
        reminder = values.get("remind_at")
        if reminder and datetime.strptime(reminder, "%Y-%m-%dT%H:%M").isoformat(timespec="minutes") != reminder:
            raise ValueError
    except ValueError as error:
        raise Problem(400, "请检查日期和提醒时间") from error
    return values


def deadline_day(item):
    deadline = item.get("deadline") or {}
    if not isinstance(deadline, dict) or not isinstance(deadline.get("normalized"), str):
        return ""
    try:
        stamp = datetime.fromisoformat(deadline["normalized"])
        if stamp.tzinfo:
            stamp = stamp.astimezone(timezone(timedelta(hours=8)))
        return stamp.date().isoformat()
    except ValueError:
        return ""


class Desk:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.sync_lock = threading.Lock()
        with closing(self.connect()) as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '', due TEXT NOT NULL DEFAULT '',
                    remind_at TEXT NOT NULL DEFAULT '', done INTEGER NOT NULL DEFAULT 0,
                    activity_id INTEGER UNIQUE
                );
                CREATE TABLE IF NOT EXISTS activities (
                    id INTEGER PRIMARY KEY, revision INTEGER NOT NULL, brief TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sync (
                    id INTEGER PRIMARY KEY CHECK (id=1), cursor INTEGER, last_sync TEXT
                );
                INSERT OR IGNORE INTO sync(id) VALUES(1);
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=8)
        db.row_factory = sqlite3.Row
        return db

    def state(self):
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            meta = dict(db.execute("SELECT cursor,last_sync FROM sync").fetchone())
            tasks = [dict(row, done=bool(row["done"])) for row in db.execute(
                "SELECT * FROM tasks ORDER BY id DESC")]
            activities = [json.loads(row[0]) for row in db.execute("SELECT brief FROM activities")]
        activities.sort(key=lambda a: (a.get("urgency") == "高", a.get("discovered_at", ""), a["id"]), reverse=True)
        return {**meta, "tasks": tasks, "activities": activities}

    def sync(self, full):
        with self.sync_lock, closing(self.connect()) as db:
            cursor = db.execute("SELECT cursor FROM sync").fetchone()[0]
            if full or cursor is None:
                page = fetch_page("activities")
                items = page.get("activities")
                if (not isinstance(items, list) or not integer(page.get("cursor"), 0)
                        or not integer(page.get("count"), 0) or page["count"] != len(items)):
                    raise Problem(502, "二课全量数据不完整，已保留本地活动")
                with db:
                    seen = set()
                    previous = {row[0] for row in db.execute("SELECT id FROM activities")}
                    for item in items:
                        check_activity(item)
                        if item["id"] in seen:
                            raise Problem(502, "二课快照包含重复活动")
                        seen.add(item["id"])
                        save_activity(db, item)
                    db.executemany("DELETE FROM activities WHERE id=?", ((i,) for i in previous - seen))
                    db.execute("UPDATE sync SET cursor=?,last_sync=?", (page["cursor"], datetime.now(timezone.utc).isoformat()))
                return
            while True:
                page = fetch_page(f"changes?cursor={cursor}&limit=100")
                changes, more, next_cursor = page.get("changes"), page.get("has_more"), page.get("next_cursor")
                if (not isinstance(changes, list) or type(more) is not bool or (more and not changes)
                        or not integer(next_cursor, 0)):
                    raise Problem(502, "二课增量分页格式有误")
                with db:
                    for event in changes:
                        if (not isinstance(event, dict) or not integer(event.get("sequence"), cursor + 1)
                                or not integer(event.get("id")) or not integer(event.get("revision"))):
                            raise Problem(502, "二课变化序号或版本无效")
                        if event.get("operation") == "remove":
                            db.execute("DELETE FROM activities WHERE id=?", (event["id"],))
                        elif event.get("operation") == "upsert":
                            item = event.get("activity")
                            check_activity(item)
                            if (item["id"], item["revision"]) != (event["id"], event["revision"]):
                                raise Problem(502, "活动编号或版本与变化记录不符")
                            save_activity(db, item)
                        else:
                            raise Problem(502, "二课变化类型无法识别")
                        cursor = event["sequence"]
                    if next_cursor != cursor:
                        raise Problem(502, "二课分页游标不一致")
                    db.execute("UPDATE sync SET cursor=?", (cursor,))
                    if not more:
                        db.execute("UPDATE sync SET last_sync=?", (datetime.now(timezone.utc).isoformat(),))
                        return

    def create(self, data):
        with closing(self.connect()) as db, db:
            if "activity_id" in data:
                activity_id = data["activity_id"]
                if set(data) != {"activity_id"} or not integer(activity_id):
                    raise Problem(400, "活动编号无效")
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM tasks WHERE activity_id=?", (activity_id,)).fetchone():
                    return
                row = db.execute("SELECT brief FROM activities WHERE id=?", (activity_id,)).fetchone()
                if not row:
                    raise Problem(404, "活动已移出收件箱")
                item = json.loads(row[0])
                db.execute("INSERT INTO tasks(title,due,activity_id) VALUES(?,?,?)",
                           (item["title"], deadline_day(item), activity_id))
                return
            values = task_values(data)
            if "title" not in values:
                raise Problem(400, "请输入任务名称")
            db.execute("INSERT INTO tasks(title,notes,due,remind_at,done) VALUES(?,?,?,?,?)",
                       (values["title"], values.get("notes", ""), values.get("due", ""),
                        values.get("remind_at", ""), values.get("done", False)))

    def change(self, task_id, data):
        with closing(self.connect()) as db, db:
            if data is None:
                result = db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
            else:
                values = task_values(data)
                if not values:
                    raise Problem(400, "请选择需要修改的任务字段")
                columns = ", ".join(f"{key}=?" for key in values)
                result = db.execute(f"UPDATE tasks SET {columns} WHERE id=?", (*values.values(), task_id))
            if result.rowcount == 0:
                raise Problem(404, "任务不存在")


class Handler(BaseHTTPRequestHandler):
    def send_data(self, status, mime, data):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, status, data):
        self.send_data(status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode())

    def body(self):
        if self.headers.get_content_type() != "application/json":
            raise Problem(415, "请发送 JSON 数据")
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 128 * 1024:
                raise Problem(400, "请求长度无效")
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, UnicodeError) as error:
            raise Problem(400, "JSON 数据无效") from error
        return body

    def handle_route(self):
        desk = self.server.desk
        path = urlsplit(self.path).path
        port = self.server.server_port
        host = self.headers.get("Host", "")
        if host not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            raise Problem(403, "请通过本机地址打开任务台")
        if self.command != "GET" and self.headers.get("Origin", f"http://{host}") != f"http://{host}":
            raise Problem(403, "请从本机任务台提交更改")
        if self.command == "GET":
            if path == "/api/state":
                return self.send_json(200, desk.state())
            media = re.fullmatch(r"/api/media/([1-9][0-9]{0,18})", path)
            if media:
                mime, content = fetch(f"media/{media[1]}")
                if mime not in {"image/png", "image/jpeg", "image/webp"}:
                    raise Problem(502, "报名图片格式无效")
                return self.send_data(200, mime, content)
            root = ROOT / "web"
            file = (root / path.lstrip("/")).resolve() if path != "/" else root / "index.html"
            if not file.is_relative_to(root) or not file.is_file():
                raise Problem(404, "页面或文件不存在")
            mime = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            return self.send_data(200, mime, file.read_bytes())
        if self.command == "POST" and path == "/api/sync":
            full = self.body().get("full", False)
            if type(full) is not bool:
                raise Problem(400, "同步方式无效")
            desk.sync(full)
        elif self.command == "POST" and path == "/api/tasks":
            desk.create(self.body())
        else:
            task = re.fullmatch(r"/api/tasks/([1-9][0-9]{0,18})", path)
            if not task or self.command not in {"PATCH", "DELETE"} or not integer(int(task[1])):
                raise Problem(404, "接口不存在")
            desk.change(int(task[1]), self.body() if self.command == "PATCH" else None)
        self.send_json(200, desk.state())

    def dispatch(self):
        try:
            self.handle_route()
        except Problem as error:
            self.send_json(error.status, {"error": str(error)})
        except (sqlite3.Error, OSError) as error:
            self.log_error("%s", type(error).__name__)
            self.send_json(500, {"error": "本地任务台暂时无法读写数据"})

    do_GET = do_POST = do_PATCH = do_DELETE = dispatch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "desk.db")
    parser.add_argument("--open", action="store_true", help="Open the workbench in your browser")
    args = parser.parse_args()
    address = f"http://127.0.0.1:{args.port}"
    if args.open:
        import webbrowser
        try:
            with urlopen(address + "/api/state", timeout=1) as response:
                running = json.load(response)
            if isinstance(running, dict) and {"tasks", "activities", "last_sync", "cursor"} <= running.keys():
                webbrowser.open(address)
                return
        except (OSError, ValueError, HTTPException):
            pass
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.desk = Desk(args.db)
        print(f"Task Desk http://127.0.0.1:{server.server_port}", flush=True)
        if args.open:
            webbrowser.open(f"http://127.0.0.1:{server.server_port}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
