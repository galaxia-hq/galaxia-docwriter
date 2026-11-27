"""DocWriter's own tests, run as its own repository runs them (`python -m unittest discover -s tests` in the app's
folder, against an installed Galaxia: application_layer/testing/README.md): its documents shared between its pages
(pycrdt, kept unread), the file on disk folded in by one page, DocWriter's own routes, its pages let go with their
panels, its setting, its records, its guard on the agent's own edits -- its backend's `setup` run against a fake Galaxia
(galaxia_app.testing's FakeGalaxia), and as its own process under a real dashboard (application_layer.testing's
Dashboard: the host's tool gateway gives only an attached agent its tools, instructions and guard), its older actors
adopted, what it kept in the dashboard's own database copied once -- and its panel built from the DocWriter its
submodule pins, pdf.js's viewer in it."""
import base64
import glob
import json
import os
import queue
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Galaxia's harness first: the galaxia_app imported after is the one Galaxia's dashboard runs the app's process with
from application_layer.testing import Dashboard, HomeBase  # noqa: E402
import galaxia_app  # noqa: E402
from galaxia_app import Invalid  # noqa: E402
from galaxia_app.manifest import load  # noqa: E402
from galaxia_app.testing import FakeGalaxia  # noqa: E402

from galaxia_docwriter import backend, core  # noqa: E402

PANEL = os.path.join(APP, "panel")

try:
    from pycrdt import Doc, Map
except ImportError:                                 # DocWriter is not offered without it
    Doc = Map = None


def drain(q: queue.Queue) -> list:
    out = []
    while True:
        try:
            out.append(q.get_nowait())
        except queue.Empty:
            return out


class Folder(unittest.TestCase):
    """A folder to write in, and the app's own database (core.DB_PATH) in a place of the test's."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(os.path.realpath(self.tmp.name), "work")
        os.makedirs(self.root)
        self.write("draft.md", "# Title\n\nBody.\n")
        saved = core.DB_PATH
        core.DB_PATH = os.path.join(self.tmp.name, "data", "docwriter.db")
        self.addCleanup(setattr, core, "DB_PATH", saved)

    def write(self, name: str, text: str) -> str:
        path = os.path.join(self.root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)
        return path

    def read(self, name: str) -> str:
        with open(os.path.join(self.root, name)) as fh:
            return fh.read()


class PathTest(Folder):
    """`inside` and `tab_id`: a path of the folder, never out of it, links and all."""

    def test_paths_out_of_the_folder_are_refused(self):
        self.assertEqual(core.inside(self.root, "draft.md"), os.path.join(self.root, "draft.md"))
        for bad in ("../x", "/etc/passwd", "a/../../x"):
            with self.assertRaises(core.DocWriterError):
                core.inside(self.root, bad)
        os.symlink("/etc", os.path.join(self.root, "out"))
        with self.assertRaises(core.DocWriterError):
            core.inside(self.root, "out/passwd")

    def test_a_tab_is_named_by_its_path_in_the_folder(self):
        self.assertEqual(core.tab_id(self.root, os.path.join(self.root, "d", "x.md")), "d/x.md")
        self.assertEqual(core.tab_id(self.root, "d/./x.md"), "d/x.md")
        for bad in ("", "../x", "/tmp/x"):
            with self.assertRaises(core.DocWriterError):
                core.tab_id(self.root, bad)


def sink(cid: str):
    got = queue.Queue()
    return core._Sink(cid, got.put), got


@unittest.skipIf(Doc is None, "pycrdt is not installed")
class RoomTest(Folder):
    """A file's document as the pages share it: seeded once, edits passed on, the disk folded in by one page."""

    def test_the_first_page_seeds_and_edits_reach_the_others(self):
        room = core.Room(os.path.join(self.root, "draft.md"))
        s1, q1 = sink("p1")
        s2, q2 = sink("p2")
        first, second = room.join(s1), room.join(s2)
        self.assertEqual(first["seed"], "# Title\n\nBody.\n")
        self.assertNotIn("seed", second)                      # one page seeds it: two would seed it twice
        doc = Doc()
        doc["comments"] = comments = Map()
        comments["t1"] = "a thread"
        room.edit("p1", doc.get_update())
        self.assertEqual(drain(q1), [])
        (kind, value), = drain(q2)
        self.assertEqual(kind, "update")
        other = Doc()
        other.apply_update(base64.b64decode(value["update"]))
        self.assertEqual(dict(other.get("comments", type=Map)), {"t1": "a thread"})

    def test_a_change_on_disk_goes_to_one_page_and_a_save_waits_for_it(self):
        room = core.Room(os.path.join(self.root, "draft.md"))
        s1, q1 = sink("p1")
        s2, q2 = sink("p2")
        room.join(s1)
        room.join(s2)
        room.edit("p1", Doc().get_update())
        drain(q2)
        self.assertEqual(room.save("p1", "# Title\n\nTyped.\n"), {"saved": True})
        self.assertEqual(self.read("draft.md"), "# Title\n\nTyped.\n")
        time.sleep(0.01)
        self.write("draft.md", "# Title\n\nAn actor's.\n")
        room.check()
        told = drain(q1) + drain(q2)
        self.assertEqual(told, [("external", {"text": "# Title\n\nAn actor's.\n"})])   # to one page only
        self.write("draft.md", "# Title\n\nAgain.\n")
        self.assertEqual(room.save("p1", "# Title\n\nMine.\n"), {"saved": False, "changed": True})
        self.assertEqual(self.read("draft.md"), "# Title\n\nAgain.\n")          # not written over

    def test_the_document_outlives_the_page(self):
        path = os.path.join(self.root, "draft.md")
        room = core.Room(path)
        s1, _ = sink("p1")
        room.join(s1)
        doc = Doc()
        doc["comments"] = comments = Map()
        comments["t1"] = "kept"
        room.edit("p1", doc.get_update())
        room.save("p1", "# Title\n\nBody.\n")
        room.persist()
        again = core.Room(path)
        s2, _ = sink("p2")
        init = again.join(s2)
        self.assertNotIn("seed", init)
        back = Doc()
        back.apply_update(base64.b64decode(init["update"]))
        self.assertEqual(dict(back.get("comments", type=Map)), {"t1": "kept"})


class Kept(Folder):
    """A DocWriter of the folder, as the backend keeps one Galaxia opened: what it tells its panels and records."""

    def setUp(self):
        super().setUp()
        if not core.AVAILABLE:
            self.skipTest("pycrdt is not installed")
        self.told, self.recorded = queue.Queue(), []
        self.dws = core.DocWriters(lambda key, m: self.told.put((key, m)),
                                   lambda key, kind, payload: self.recorded.append((key, kind, payload)))
        self.addCleanup(self.dws.close)
        self.key = "ab" * 8
        self.dws.keep(self.key, self.root, "g", "c1")

    def api(self, method, route, q=None, body=None):
        return self.dws.api(self.key, method, route, q or {}, body)


class DocWritersTest(Kept):
    """DocWriter's own routes, what it keeps, its pages, its records, the guard on the agent's own edit tools."""

    def test_each_docwriter_has_its_own_tabs_and_its_folder_s_settings(self):
        other = "cd" * 8
        self.dws.keep(other, self.root, "g", "c2")
        self.api("POST", "tabs", body={"id": "draft.md"})
        self.assertEqual(self.dws.api(other, "GET", "tabs", {}, None)[1]["order"], [])   # its tabs, not the folder's
        self.assertEqual(self.dws.config(self.key)["root"], self.root)
        self.assertEqual(self.dws.config(self.key)["channel"], "c1")
        with self.assertRaises(core.DocWriterError):
            self.dws.config("0" * 16)
        self.dws.keep("ef" * 8, self.root, "g")
        self.assertIn("No actor works with this DocWriter", self.dws.config("ef" * 8)["error"])
        self.dws.attach("ef" * 8, "c3")
        self.assertEqual(self.dws.config("ef" * 8)["channel"], "c3")

    def test_tabs_open_rename_close(self):
        self.assertEqual(self.api("POST", "tabs", body={"id": "draft.md"})[1]["active"], "draft.md")
        self.assertEqual(self.api("POST", "tabs", body={"id": "new/notes.md", "activate": False})[1],
                         {"order": ["draft.md", "new/notes.md"], "active": "draft.md", "tabs": ["draft.md", "new/notes.md"]})
        self.assertEqual(self.read("new/notes.md"), "")
        self.api("PATCH", "tabs", body={"id": "new/notes.md", "newId": "notes.md"})
        self.assertTrue(os.path.exists(os.path.join(self.root, "notes.md")))
        self.assertEqual(self.api("DELETE", "tabs", q={"id": "draft.md"})[1]["active"], "notes.md")
        with self.assertRaises(core.DocWriterError):
            self.api("POST", "tabs", body={"id": "../out.md"})

    def test_files_settings_and_what_is_kept(self):
        os.makedirs(os.path.join(self.root, ".git"))
        self.write("d/x.tex", "")
        names = [e["name"] for e in self.api("GET", "files", q={"path": ""})[1]["entries"]]
        self.assertEqual(names, ["d", "draft.md"])           # folders first, .git left out
        self.api("PUT", "document", body={"meta": {"rules": [{"text": "No em dashes."}], "agentSettings": {"agency": "aggressive"}}})
        meta = self.api("GET", "document", q={"tab": "draft.md"})[1]
        self.assertEqual((meta["content"], meta["meta"]["rules"], meta["meta"]["agentSettings"]["agency"]),
                         ("# Title\n\nBody.\n", [{"text": "No em dashes."}], "aggressive"))
        self.dws.kv_set(self.key, {"last_seen:draft.md": "seen", "tabs-like": "x"})
        self.assertEqual(core.kv_get(self.key, ["last_seen:draft.md"]), {"last_seen:draft.md": "seen"})   # per actor
        self.assertEqual(core.kv_get(self.root, ["tabs-like"]), {"tabs-like": "x"})                      # per folder
        self.assertTrue(os.path.isfile(core.DB_PATH))                                                     # its own

    def test_a_page_is_told_what_concerns_it_and_let_go_with_its_panel(self):
        self.dws.join_page(self.key, "p1", "panel-1")
        self.dws.join_page(self.key, "p2", "panel-2")
        self.api("PUT", "hooks", body={"hooks": [{"id": "h", "event": "Stop", "command": "printf built > {{stem}}.out",
                                                  "output": "{{stem}}.out"}]})
        self.dws._run_hook(self.root, "h", "paper.tex")
        key, m = self.told.get(timeout=5)
        self.assertEqual((key, m["to"], m["name"]), (self.key, "p1", "live"))
        self.assertEqual(m["value"]["data"]["path"], os.path.join(self.root, "paper.out"))
        joined = self.dws.join_doc(self.key, "p1", "draft.md")
        self.assertIn("seed", joined)
        self.assertTrue(self.dws.alive(self.key, "p1"))
        self.dws.let_go(self.key, "panel-1")                  # its panel gone (closed, reloaded): let go
        self.assertFalse(self.dws.alive(self.key, "p1"))
        self.assertTrue(self.dws.alive(self.key, "p2"))       # another panel's: not
        with self.assertRaises(core.DocWriterError):
            self.dws.join_doc(self.key, "p1", "draft.md")     # it joins again first

    def test_a_previewed_file_is_named_for_galaxia_to_serve_and_watched(self):
        self.dws.join_page(self.key, "p1")
        pdf = self.write("paper.pdf", "%PDF-1.4\n")
        self.assertEqual(self.dws.preview(self.key, "paper.pdf"), (pdf, "application/pdf"))   # its path, not its bytes
        with self.assertRaises(core.DocWriterError):
            self.dws.preview(self.key, "../elsewhere.pdf")
        time.sleep(0.01)
        self.write("paper.pdf", "%PDF-1.4\n% built again\n")
        key, m = self.told.get(timeout=5)                     # watched: its page told it changed
        self.assertEqual((key, m["to"], m["value"]),
                         (self.key, "p1", {"event": "preview_ready", "data": {"path": pdf}}))

    def test_what_the_author_does_is_recorded(self):
        self.dws.record(self.key, "proposal_resolved", {"file": "draft.md", "outcome": "accepted"})
        self.assertEqual(self.recorded, [(self.key, "proposal_resolved",
                                          {"file": "draft.md", "outcome": "accepted", "by": "user", "via": "docwriter"})])
        with self.assertRaises(core.DocWriterError):
            self.dws.record(self.key, "something_else", {})

    def test_the_agent_s_own_edit_tools_are_refused_on_an_open_document(self):
        self.api("POST", "tabs", body={"id": "draft.md"})
        self.assertIn("docwriter_edit_doc", self.dws.guard(self.key, os.path.join(self.root, "draft.md")))
        self.assertIsNone(self.dws.guard(self.key, os.path.join(self.root, "other.md")))
        self.assertIsNone(self.dws.guard(self.key, ".docwriter/agent/scratch/notes.md"))
        self.assertIsNone(self.dws.guard(self.key, "/etc/hosts"))

    def test_the_page_s_file_calls_stay_in_the_folder(self):
        self.assertEqual(self.dws.fs(self.key, {"op": "read", "path": "draft.md"}), {"text": "# Title\n\nBody.\n"})
        self.dws.fs(self.key, {"op": "write", "path": ".docwriter/agent/scratch/n.md", "text": "note"})
        self.assertEqual(self.read(".docwriter/agent/scratch/n.md"), "note")
        with self.assertRaises(core.DocWriterError):
            self.dws.fs(self.key, {"op": "read", "path": "/etc/hosts"})


class Faked(Folder):
    """Its backend (backend.py's `setup`) run against a fake Galaxia, which checks each call against its manifest: a home
    of the test's (data.home), where an old dashboard.db may be, its data folder in it (<home>/apps/docwriter/data)."""

    def setUp(self):
        super().setUp()
        if not core.AVAILABLE:
            self.skipTest("pycrdt is not installed")
        self.home = os.path.join(self.tmp.name, "home")
        self.data = os.path.join(self.home, "apps", "docwriter", "data")
        os.makedirs(self.data)

    def fake(self) -> FakeGalaxia:
        kept = {}
        f = FakeGalaxia(lambda galaxia: kept.update(writers=backend.setup(galaxia)), folder=APP, data=self.data,
                        home=self.home)
        self.addCleanup(f.close)
        self.addCleanup(kept["writers"].close)                # as its program does after galaxia.run()
        return f

    @staticmethod
    def ask(f, inst, method, path, body=None):
        r = f.request(inst, method, path, body=json.dumps(body).encode() if body is not None else b"")
        return r.status, (json.loads(r.body) if r.body[:1] in (b"{", b"[") else r)


class BackendTest(Faked):
    def test_an_instance_is_a_docwriter_on_its_folder_its_agent_the_first_attached(self):
        f = self.fake()
        self.assertEqual(core.DB_PATH, os.path.join(self.data, "docwriter.db"))          # its own, in its data folder
        i = f.open(self.root)
        self.assertEqual(i.title, "work")
        with self.assertRaises(Invalid) as refused:
            f.open(os.path.join(self.root, "nope"))
        self.assertIn("no directory", str(refused.exception))
        status, cfg = self.ask(f, i, "GET", "dw")
        self.assertEqual((status, cfg["root"], cfg["channel"]), (200, self.root, ""))
        self.assertIn("No actor works with this DocWriter", cfg["error"])
        f.attach(i, "c1")
        f.attach(i, "c2")
        status, cfg = self.ask(f, i, "GET", "dw")
        self.assertEqual((cfg["channel"], cfg["gatherer"]), ("c1", i.gatherer))             # its agent: the first
        self.assertEqual([m for _, m in f.told], [{"agents": ["c1"]}, {"agents": ["c1", "c2"]}])  # its panels told
        f.detach(i, "c2")
        self.assertEqual(f.told[-1], (i.id, {"agents": ["c1"]}))

    def test_its_page_s_requests(self):
        f = self.fake()
        i = f.open(self.root)
        f.attach(i, "c1")
        self.assertEqual(self.ask(f, i, "POST", "page/join", {"conn": "p1"})[0], 200)
        status, joined = self.ask(f, i, "POST", "doc/join", {"conn": "p1", "tab": "draft.md"})
        self.assertEqual((status, joined["seed"]), (200, "# Title\n\nBody.\n"))
        self.assertEqual(self.ask(f, i, "POST", "doc/join", {"conn": "p1", "tab": "../out.md"})[0], 400)
        self.assertEqual(self.ask(f, i, "POST", "doc/join", {"conn": "p9", "tab": "draft.md"})[0], 409)   # not joined
        status, saved = self.ask(f, i, "POST", "doc/save",
                                 {"conn": "p1", "tab": "draft.md", "text": "# Title\n\nTyped.\n"})
        self.assertEqual((status, saved, self.read("draft.md")), (200, {"saved": True}, "# Title\n\nTyped.\n"))
        self.assertEqual(self.ask(f, i, "POST", "api/tabs", {"id": "draft.md"})[1]["order"], ["draft.md"])
        self.assertEqual(self.ask(f, i, "GET", "nothing")[0], 404)
        self.assertEqual(f.request(None, "GET", "dw").status, 404)                        # which DocWriter?
        self.assertEqual(self.ask(f, i, "POST", "page/join", [1])[0], 400)               # not a JSON object
        status, err = self.ask(f, i, "POST", "doc/update", {"conn": "p1", "tab": "draft.md", "update": "%%"})
        self.assertEqual(status, 400)                                                     # not base64
        self.assertIn("Error", err["error"])

    def test_its_pages_go_with_their_panels(self):
        """A page joins from a panel (its requests name it); the panel gone -- closed, reloaded, its page left -- its
        pages are let go, and a page asking finds it is not known here (it joins again)."""
        f = self.fake()
        i = f.open(self.root)
        one, two = f.panel_open(i), f.panel_open(i)
        for conn, panel in (("p1", one), ("p2", two)):
            self.assertEqual(f.request(i, "POST", "page/join", body={"conn": conn}, panel=panel).status, 200)
        alive = lambda conn: self.ask(f, i, "POST", "page/alive", {"conn": conn})[1]["alive"]   # noqa: E731
        self.assertEqual((alive("p1"), alive("p2")), (True, True))
        f.panel_close(i, one)
        self.assertEqual((alive("p1"), alive("p2")), (False, True))
        self.assertEqual(self.ask(f, i, "POST", "doc/join", {"conn": "p1", "tab": "draft.md"})[0], 409)   # join first

    def test_whether_a_pause_in_typing_wakes_the_agent_is_its_setting(self):
        f = self.fake()
        i = f.open(self.root)
        self.assertFalse(self.ask(f, i, "GET", "dw")[1]["wake"])                          # not, by default
        f.set_settings(wake=True)                                                         # the user's, on the Apps page
        self.assertTrue(self.ask(f, i, "GET", "dw")[1]["wake"])

    def test_its_preview_page_and_a_previewed_file_are_served_from_disk(self):
        f = self.fake()
        i = f.open(self.root)
        page = f.request(i, "GET", "preview")
        self.assertEqual((page.status, page.file["path"], page.file["type"]),
                         (200, os.path.realpath(os.path.join(PANEL, "preview.html")), "text/html; charset=utf-8"))
        pdf = self.write("paper.pdf", "%PDF-1.4\n")
        got = f.request(i, "GET", "api/preview", {"path": "paper.pdf"})
        self.assertEqual((got.status, got.file["path"], got.file["type"], got.headers["x-content-type-options"]),
                         (200, pdf, "application/pdf", "nosniff"))
        self.assertEqual(self.ask(f, i, "GET", "api/preview", None)[0], 400)           # no path

    def test_the_author_s_records_are_its_events_in_its_agent_s_channel(self):
        f = self.fake()
        i = f.open(self.root)
        self.ask(f, i, "POST", "record", {"type": "comment", "payload": {"file": "draft.md", "text": "why?"}})
        f.attach(i, "c1")
        self.ask(f, i, "POST", "record", {"type": "reply", "payload": {"file": "draft.md", "text": "this"}})
        self.assertEqual(self.ask(f, i, "POST", "record", {"type": "else", "payload": {}})[0], 400)
        got = [(r["type"], r["properties"].get("channel"), r["payload"]["text"], r["payload"]["via"]) for r in f.rows]
        self.assertEqual(got, [("docwriter.comment", None, "why?", "docwriter"),       # no agent yet: in none
                               ("docwriter.reply", "c1", "this", "docwriter")])

    def test_its_guard_refuses_the_agent_s_own_edit_of_an_open_document(self):
        f = self.fake()
        i = f.open(self.root)
        f.attach(i, "c1")
        self.ask(f, i, "POST", "api/tabs", {"id": "draft.md"})
        self.assertIn("docwriter_edit_doc", f.guard(i, os.path.join(self.root, "draft.md"), caller="c1"))
        self.assertIsNone(f.guard(i, os.path.join(self.root, "notes.md"), caller="c1"))
        self.assertIsNone(f.guard(i, "/etc/hosts", caller="c1"))

    def test_what_an_old_dashboard_kept_is_copied_once(self):
        key = "12" * 8
        old = os.path.join(self.home, "dashboard.db")
        conn = sqlite3.connect(old)
        conn.executescript("""CREATE TABLE docwriter_docs (path TEXT PRIMARY KEY, state BLOB NOT NULL, disk TEXT, at REAL NOT NULL);
            CREATE TABLE docwriter_kv (scope TEXT NOT NULL, name TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY (scope, name));""")
        conn.execute("INSERT INTO docwriter_kv VALUES (?, 'tabs', ?)", (key, json.dumps({"order": ["draft.md"], "active": "draft.md"})))
        conn.execute("INSERT INTO docwriter_kv VALUES ('*', 'tools', '[]')")
        conn.commit()
        conn.close()
        self.fake()
        self.assertEqual(core.kv_get(key, ["tabs"])["tabs"], json.dumps({"order": ["draft.md"], "active": "draft.md"}))
        self.assertEqual(core.kv_get("*", ["tools"]), {"tools": None})        # the old tool list: not copied
        conn = sqlite3.connect(old)
        conn.execute("UPDATE docwriter_kv SET value = 'changed' WHERE name = 'tabs'")
        conn.commit()
        conn.close()
        self.fake()                                                           # started again: not copied again
        self.assertNotEqual(core.kv_get(key, ["tabs"])["tabs"], "changed")


class Hosted(HomeBase):
    """DocWriter as a real dashboard runs it (application_layer.testing): its own process, on a home of the test's
    (group `g`, agents c1 and c2), a folder to write in."""

    def setUp(self):
        super().setUp()
        if not core.AVAILABLE:
            self.skipTest("pycrdt is not installed")
        self.root = os.path.join(os.path.realpath(self.tmp.name), "work")
        os.makedirs(self.root)
        self.write("draft.md", "# Title\n\nBody.\n")

    def write(self, name: str, text: str) -> str:
        path = os.path.join(self.root, name)
        with open(path, "w") as fh:
            fh.write(text)
        return path

    def dashboard(self) -> Dashboard:
        """A dashboard on the test's home, DocWriter installed: its backend's process started as it is first needed,
        stopped before the home goes."""
        return Dashboard(apps=[APP]).within(self)

    @staticmethod
    def ask(d, inst, method, path, body=None, origin=None):
        status, got, _ = d.app_ask("docwriter", inst, method, path, body, origin=origin)
        return status, got


class AppTest(Hosted):
    def test_an_instance_is_a_docwriter_on_its_folder_its_agent_attached(self):
        d = self.dashboard()
        m = load(APP)                                                         # its manifest, as the dashboard reads it
        self.assertEqual((m.instances, m.access, m.agent.offered, list(m.backend.command)),
                         ("many", "task", True, ["python", "-m", "galaxia_docwriter.backend"]))
        self.assertEqual({t.name for t in m.tools}, {"edit_doc", "read_doc", "write_doc", "comment_doc",
                                                     "reply_to_comment", "list_threads"})
        self.assertTrue(all(t.handled_by == "panel" for t in m.tools))
        i = d.open("docwriter", "g", self.root)
        self.assertEqual(i.title, "work")
        self.assertNotEqual(d.open("docwriter", "g", self.root).id, i.id)     # many: another, the same folder
        self.assertTrue(d.in_task(i, "c1"))
        status, cfg = self.ask(d, i, "GET", "dw")
        self.assertEqual((status, cfg["root"], cfg["channel"], cfg["gatherer"]), (200, self.root, "c1", "g"))
        self.assertEqual(self.ask(d, i, "POST", "page/join", {"conn": "p1"})[0], 200)
        status, joined = self.ask(d, i, "POST", "doc/join", {"conn": "p1", "tab": "draft.md"})
        self.assertEqual((status, joined["seed"]), (200, "# Title\n\nBody.\n"))
        self.assertEqual(self.ask(d, i, "POST", "doc/join", {"conn": "p1", "tab": "../out.md"})[0], 400)
        status, page = self.ask(d, i, "GET", "preview")
        self.assertEqual(status, 200)
        self.assertIn(b"DocWriter preview", page)

    def test_its_setting_is_taken_from_the_home_s_config_the_first_time(self):
        """`wake` was `[dashboard] docwriter_wake` of the home's config.toml before it was a setting: taken from there
        the first time, its page told it (dw)."""
        with open(os.path.join(self.ag_home, "config.toml"), "w") as fh:         # ag's, in the platform's home
            fh.write("[dashboard]\ndocwriter_wake = true\n")
        d = self.dashboard()
        i = d.open("docwriter", "g", self.root)
        self.assertTrue(d.in_task(i, "c1"))
        self.assertIs(self.ask(d, i, "GET", "dw")[1]["wake"], True)
        self.assertEqual(d.set_settings("docwriter", wake=False)["wake"], False)       # the user's, from then on
        deadline = time.time() + 10                                                   # (its backend told meanwhile)
        while self.ask(d, i, "GET", "dw")[1]["wake"] and time.time() < deadline:
            time.sleep(0.05)
        self.assertIs(self.ask(d, i, "GET", "dw")[1]["wake"], False)

    def test_the_author_s_records_are_its_events_in_the_agent_s_channel_never_in_a_context(self):
        d = self.dashboard()
        i = d.open("docwriter", "g", self.root)
        self.assertTrue(d.in_task(i, "c1"))
        self.ask(d, i, "POST", "record", {"type": "comment", "payload": {"file": "draft.md", "text": "why?"}})
        got = d.events("docwriter", i, ["docwriter.comment"])                # (its records written first)
        self.assertEqual([(e["properties"]["channel"], e["payload"]["text"], e["payload"]["via"]) for e in got],
                         [("c1", "why?", "docwriter")])
        self.assertEqual({e.name for e in load(APP).events},            # its own types, records: none a context
                         {"docwriter.proposal_resolved", "docwriter.comment", "docwriter.reply", "docwriter.doc_settings"})

    def test_its_guard_refuses_an_attached_agent_s_own_edit_of_an_open_document(self):
        d = self.dashboard()
        i = d.open("docwriter", "g", self.root)
        self.assertTrue(d.in_task(i, "c1"))
        self.ask(d, i, "POST", "api/tabs", {"id": "draft.md"})
        why = d.guard("g", "c1", os.path.join(self.root, "draft.md"))
        self.assertIn("docwriter_edit_doc", why)
        self.assertIsNone(d.guard("g", "c2", os.path.join(self.root, "draft.md")))   # not attached: not its
        self.assertIsNone(d.guard("g", "c1", os.path.join(self.root, "notes.md")))

    def test_an_older_docwriter_s_actor_is_adopted_and_what_it_kept_copied_once(self):
        key = "12" * 8
        conn = sqlite3.connect(os.path.join(self.home, "dashboard.db"))          # the dashboard's own, from before
        conn.executescript("""CREATE TABLE docwriter_docs (path TEXT PRIMARY KEY, state BLOB NOT NULL, disk TEXT, at REAL NOT NULL);
            CREATE TABLE docwriter_kv (scope TEXT NOT NULL, name TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY (scope, name));""")
        conn.execute("INSERT INTO docwriter_kv VALUES (?, 'tabs', ?)", (key, json.dumps({"order": ["draft.md"], "active": "draft.md"})))
        conn.execute("INSERT INTO docwriter_kv VALUES ('*', 'tools', '[]')")
        conn.commit()
        conn.close()
        d = self.dashboard()                              # its backend started anew: the old database read once
        mine = {"session_id": "c1", "gatherer": "g", "cwd": self.root, "role": json.dumps({"docwriter": key})}
        d.adopt_actors([mine])                            # its actor from before, as the dashboard adopts it
        (i,) = d.instances("g", "docwriter")
        self.assertEqual((i.id, i.folder, d.agents_of(i)), (key, self.root, ["c1"]))
        d.adopt_actors([mine])
        self.assertEqual([x.id for x in d.instances("g", "docwriter")], [key])                 # once
        status, tabs = self.ask(d, i, "GET", "api/tabs")
        self.assertEqual((status, tabs["order"]), (200, ["draft.md"]))      # what it kept, here now
        own = sqlite3.connect(os.path.join(self.data_folder("docwriter"), "docwriter.db"))
        try:                                                                 # the old tool list: not copied
            self.assertIsNone(own.execute("SELECT value FROM docwriter_kv WHERE scope = '*' AND name = 'tools'")
                              .fetchone())
        finally:
            own.close()
        rows = [mine, {"session_id": "c9", "gatherer": "g", "cwd": self.root, "role": json.dumps({"browser": "34" * 8})}]
        d.adopt_actors(rows)
        self.assertEqual([(x.app, x.id) for x in d.instances("g")], [("docwriter", key)])   # its own app's alone


class ServedTest(Hosted):
    """Its panel and its backend on its own origin -- pdf.js's viewer its panel's own -- and its mark from the
    dashboard's. (What the host does with an app that starts an agent of its own -- the gateway, the guard, its agent
    started from the menu or by the coordinator agent -- Galaxia's own tests check on its test app Scribe.)"""

    def test_its_page_and_its_backend_on_its_own_origin(self):
        d = self.dashboard()
        inst = d.open("docwriter", "g", self.root)
        port = int(d.origin("docwriter").rsplit(":", 1)[1])
        status, page, _ = d.ask("GET", "/", port=port)
        self.assertEqual(status, 200)
        self.assertIn(b"/_galaxia/galaxia.js", page)                                # the panel kit, from Galaxia
        status, cfg = self.ask(d, inst, "GET", "dw")                                 # its instance in the path
        self.assertEqual((status, cfg["root"]), (200, self.root))
        status, _, _ = d.ask("GET", f"/api/dw?gatherer=g&instance={inst.id}", port=port)   # or the query
        self.assertEqual(status, 200)
        self.assertEqual(self.ask(d, inst, "POST", "page/join", {"conn": "p1"})[0], 200)
        status, _ = self.ask(d, inst, "POST", "page/join", {"conn": "p1"}, origin="http://evil.example")
        self.assertEqual(status, 403)                                                   # only its own panel writes
        status, svg, headers = d.ask("GET", "/apps/mark/docwriter.svg")                 # its mark, from its folder
        self.assertEqual((status, headers["content-type"]), (200, "image/svg+xml"))
        self.assertIn(b"#7C3AED", svg)

    def test_pdf_js_and_a_previewed_pdf_from_its_own_origin(self):
        if not os.path.isfile(os.path.join(PANEL, "pdfjs", "web", "viewer.html")):
            self.skipTest("DocWriter's page is not built")
        d = self.dashboard()
        inst = d.open("docwriter", "g", self.root)
        port = int(d.origin("docwriter").rsplit(":", 1)[1])
        status, viewer, headers = d.ask("GET", "/pdfjs/web/viewer.html", port=port)
        self.assertEqual((status, headers["content-type"].split(";")[0]), (200, "text/html"))
        self.assertIn(b"docwriter-theme.css", viewer)
        status, _, headers = d.ask("GET", "/pdfjs/build/pdf.mjs", port=port)       # a module: as JavaScript
        self.assertEqual((status, headers["content-type"].split(";")[0]), (200, "text/javascript"))
        self.write("paper.pdf", "%PDF-1.4\n" + "x" * 100)
        status, part, headers = d.app_ask("docwriter", inst, "GET", "api/preview?path=paper.pdf",
                                          headers={"Range": "bytes=0-7"})
        self.assertEqual((status, part, headers["content-type"]), (206, b"%PDF-1.4", "application/pdf"))


class PanelTest(unittest.TestCase):
    """The built page (panel/, with pdf.js's viewer in it): every file its pages load is there, it talks to Galaxia by
    its panel kit alone, git keeps all of it, and it is built from the DocWriter its submodule pins."""

    ATTR = re.compile(r'''(?:src|href)="(?![a-z]+:|#)([^"?#]+)"''')

    def setUp(self):
        if not os.path.isfile(os.path.join(PANEL, "index.html")):
            self.skipTest("DocWriter's page is not built")

    def scripts(self) -> str:
        out = []
        for f in sorted(glob.glob(os.path.join(PANEL, "assets", "*.js"))):
            with open(f, encoding="utf-8") as fh:
                out.append(fh.read())
        return "".join(out)

    def test_every_file_the_pages_load_is_there(self):
        for page in ("index.html", "preview.html"):
            with open(os.path.join(PANEL, page), encoding="utf-8") as fh:
                loaded = self.ATTR.findall(fh.read())
            if page == "index.html":
                self.assertIn("/_galaxia/galaxia.js", loaded)              # the panel kit, from Galaxia
            for ref in loaded:
                self.assertFalse(ref.startswith("/_ag/"), f"{page}: {ref}")   # the old paths: none
                if ref.startswith("/_galaxia/"):
                    continue
                self.assertTrue(os.path.isfile(os.path.join(PANEL, ref.lstrip("/"))), f"{page}: {ref}")
        self.assertTrue(os.path.isfile(os.path.join(PANEL, "pdfjs", "web", "viewer.html")))
        self.assertTrue(os.path.isfile(os.path.join(PANEL, "pdfjs", "LICENSE")))
        scripts = self.scripts()
        self.assertIn("/pdfjs/web/viewer.html", scripts)                # pdf.js: its own copy, at its origin's /pdfjs/
        for gone in ("/_ag/lib/pdfjs/", "/docwriter/w/"):
            self.assertNotIn(gone, scripts)

    def test_it_talks_to_galaxia_by_its_panel_kit_alone(self):
        scripts = self.scripts()
        self.assertIn("Galaxia.connect", scripts)
        for old in ("AgApp", "/_ag/app.js"):                            # the old kit, gone from it
            self.assertNotIn(old, scripts)
        with open(os.path.join(PANEL, "index.html"), encoding="utf-8") as fh:
            self.assertNotIn("/_ag/app.js", fh.read())

    def _git(self, *args, cwd=APP) -> str:
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout

    def git_checkout(self) -> bool:
        return shutil.which("git") is not None and \
            subprocess.run(["git", "-C", PANEL, "rev-parse"], capture_output=True).returncode == 0

    def test_git_keeps_all_of_it(self):
        if not self.git_checkout():
            self.skipTest("not a git checkout")
        left = self._git("ls-files", "--others", "--ignored", "--exclude-standard", ".", cwd=PANEL).split()
        self.assertEqual(left, [])

    def test_it_is_built_from_the_docwriter_its_submodule_pins(self):
        if not self.git_checkout():
            self.skipTest("not a git checkout")
        top = self._git("rev-parse", "--show-toplevel").strip()
        upstream = os.path.relpath(os.path.join(os.path.realpath(APP), "src", "upstream"), os.path.realpath(top))
        staged = self._git("ls-files", "--stage", "--", upstream, cwd=top).split()
        self.assertEqual(staged[:1], ["160000"])
        with open(os.path.join(PANEL, "LICENSE"), encoding="utf-8") as fh:
            built = re.match(r"DocWriter \(github\.com/docwriter-org/docwriter at ([0-9a-f]{40})\)", fh.readline())
        self.assertIsNotNone(built)
        self.assertEqual(built.group(1), staged[1])

    def test_its_tools_are_the_ones_its_page_answers(self):
        with open(os.path.join(APP, "tools.json")) as fh:
            tools = json.load(fh)
        self.assertEqual([t["name"] for t in tools], ["edit_doc", "read_doc", "write_doc", "comment_doc",
                                                      "reply_to_comment", "list_threads"])
        self.assertTrue(all(t["handled_by"] == "panel" and t["input_schema"]["type"] == "object" for t in tools))


class IsolationTest(unittest.TestCase):
    """Its backend imports nothing of Galaxia but galaxia_app: the modules its process imports, by name."""

    def test_only_galaxia_app(self):
        library = os.path.dirname(os.path.dirname(os.path.abspath(galaxia_app.__file__)))   # (as the dashboard runs it)
        said = subprocess.run(
            [sys.executable, "-c", "import sys; sys.path.insert(0, '.'); import galaxia_docwriter.backend; "
             "print('\\n'.join(sorted(m for m in sys.modules if m.split('.')[0] in "
             "('application_layer', 'agent_layer', 'ag', 'harness_kit', 'home_kit', 'galaxia_app'))))"],
            cwd=APP, capture_output=True, text=True, check=True, env={**os.environ, "PYTHONPATH": library})
        tops = {m.split(".")[0] for m in said.stdout.split()}
        self.assertEqual(tops, {"galaxia_app"})


class SyncTeXTest(unittest.TestCase):
    """DocWriter's SyncTeX (core.py's `synctex`, by its tex.py): a line to its place in the PDF and back, the paths its
    folder's."""

    def test_a_line_to_its_place_in_the_pdf_and_back(self):
        if not (shutil.which("pdflatex") and shutil.which("synctex")):
            self.skipTest("no pdflatex and synctex here")
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        with open(os.path.join(root, "paper.tex"), "w") as fh:
            fh.write("\\documentclass{article}\n\\begin{document}\nFirst page.\n\\newpage\nSecond page, its own line.\n"
                     "\\end{document}\n")
        subprocess.run(["pdflatex", "-synctex=1", "-interaction=nonstopmode", "paper.tex"], cwd=root,
                       capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
        there = core.synctex(root, {"pdf": "paper.pdf", "mode": "forward", "file": "paper.tex", "line": 5})
        self.assertTrue(there["ok"], there)
        self.assertEqual(there["page"], 2)
        back = core.synctex(root, {"pdf": "paper.pdf", "page": 2, "x": there["h"] + 5, "y": there["v"] - 2})
        self.assertEqual((back["ok"], back["file"], back["line"]), (True, "paper.tex", 5))
        with self.assertRaises(core.DocWriterError):
            core.synctex(root, {"pdf": "../elsewhere.pdf", "page": 1, "x": 1, "y": 1})


if __name__ == "__main__":
    unittest.main()
