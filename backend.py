"""DocWriter's backend (app.toml), a process of its own written with galaxia_app: its instances, its page's requests,
its records, its guard on the agent's own edits -- the app's side of what core.py does (module doc there). It imports
nothing of Galaxia but galaxia_app.

    DocWriterApp   the App `python -m galaxia_app.run backend:DocWriterApp` runs: an instance is a DocWriter (its key
                   the instance's id, its folder the workspace), kept as a handler first sees it (`_known`) -- opened,
                   or open already when the backend started (instances.list); a request of its page (its panel, on the
                   app's own origin) answered by core.py's DocWriters; what concerns one page told to its panels
                   (panels.tell), and who is attached told them as an agent is attached or detached ({"agents":
                   [...]}); the author's records inserted as the app's events, in the agent's channel; an edit of a file
                   open in it, by the agent's own tools, refused (edits.guard)

What it keeps is in its own database, in its data folder (docwriter.db): the documents' state and what each DocWriter
and folder keeps. A home that had DocWriter in its dashboard has those in dashboard.db (in the home, three folders above
the data folder, <home>/apps/docwriter/data): copied here once, the first time (`_import`), and left there.

Its page's requests (core.py's routes, under /api/w/<gatherer>/<instance>/ on its origin):

    GET  dw                  its settings: its folder, its agent's channel, ...
    GET  kv?names=[...]      what it keeps; POST kv {set}
    POST page/join {conn}    a page there; page/alive {conn} every 10 s (-> {alive}); page/leave {conn}
    POST doc/join|leave|update|save {conn, tab, ...}   a document shared with the other pages
    POST record {type, payload}                         what the author did: a record
    POST fs {op, ...}        its server code's file calls
    GET  api/preview?path    a file it previews, served from disk (Response.file_at: ranges and all)
    GET|POST|PUT|DELETE api/<route>                     DocWriter's own /api
    GET  preview?...         its preview page (panel/preview.html)
"""

import base64
import json
import os
import sqlite3
import threading
from typing import Any, Dict, List, Optional

from galaxia_app import App, GalaxiaError, Invalid, Response

import core

HERE = os.path.dirname(os.path.abspath(__file__))
PANEL = os.path.join(HERE, "panel")
SWEEP = 10.0                    # seconds between looks for pages gone without saying so
IMPORTED = "imported:dashboard.db"


class DocWriterApp(App):
    def start(self, galaxia) -> None:
        super().start(galaxia)
        self.lock = threading.Lock()
        self.here: Dict[str, Any] = {}             # key -> galaxia.at(its instance), as a handler last saw it
        self.stopped = threading.Event()
        data = galaxia.data.folder()
        core.DB_PATH = os.path.join(data, "docwriter.db")
        home = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(data))))   # <home>/apps/<app>/data
        core.CONFIG = os.path.join(home, "config.toml")
        _import(os.path.join(home, "dashboard.db"))
        self.dw = core.DocWriters(self._tell, self._record)
        galaxia.instances.on_open(self.opened)
        galaxia.instances.on_close(self.closed)
        galaxia.agents.on_attached(self.attached)
        galaxia.agents.on_detached(self.detached)
        galaxia.edits.guard(self.guard)
        galaxia.requests.handle(self.request)
        for d in galaxia.instances.list():           # those open already (the backend started again): known at once
            try:
                self._known(galaxia.at(d))
            except GalaxiaError:                    # closed meanwhile
                pass
        threading.Thread(target=self._sweep, name="docwriter-sweep", daemon=True).start()

    def stop(self) -> None:
        if hasattr(self, "dw"):
            self.stopped.set()
            self.dw.close()

    # -- instances and agents

    def _known(self, here, channels: Optional[List[str]] = None) -> None:
        """The instance `here` is bound to, kept: its agent the first attached to it (`channels`, as known; None:
        asked). Once; seen again, the object bound to it kept as it is now (its group, should it have moved)."""
        key = here.instance.id
        with self.lock:
            if key in self.here:
                self.here[key] = here
                return
        if channels is None:
            try:
                channels = [str(c) for c in here.agents.attached()]
            except GalaxiaError:
                channels = []
        with self.lock:
            if key in self.here:
                return
            self.here[key] = here
            self.dw.keep(key, here.instance.folder or "", here.instance.gatherer, channels[0] if channels else "")

    def opened(self, here, args: dict) -> dict:
        if not core.AVAILABLE:
            raise GalaxiaError("DocWriter needs pycrdt where its backend runs (its requirements.txt): pip install "
                               "pycrdt, then restart it", "unavailable")
        folder = here.instance.folder or ""
        if not os.path.isdir(folder):
            raise Invalid(f"no directory {folder or '(none)'}: DocWriter works in a folder")
        self._known(here, [])                        # new (or adopted): its agents attached after
        return {"title": os.path.basename(folder.rstrip("/")) or folder}

    def closed(self, here) -> None:
        with self.lock:
            self.here.pop(here.instance.id, None)

    def attached(self, here, channel: str) -> None:
        self._known(here)
        self.dw.attach(here.instance.id, channel)
        self._agents(here)

    def detached(self, here, channel: str) -> None:
        self._agents(here)

    def _agents(self, here) -> None:
        """Its panels told who is attached now: the page's agent is the first of them (src/src/galaxia.ts)."""
        try:
            here.panels.tell({"agents": [str(c) for c in here.agents.attached()]})
        except GalaxiaError:
            pass

    def guard(self, here, path: str, caller) -> Optional[str]:
        self._known(here)
        try:
            return self.dw.guard(here.instance.id, path)
        except core.DocWriterError:
            return None

    # -- what it tells its panels, and records

    def _here(self, key: str):
        with self.lock:
            return self.here.get(key)

    def _tell(self, key: str, message: dict) -> None:
        here = self._here(key)
        if here is None:
            return
        try:
            here.panels.tell(message)
        except GalaxiaError:                        # its instance closed meanwhile, or Galaxia gone
            pass

    def _record(self, key: str, kind: str, payload: dict) -> None:
        here = self._here(key)
        if here is None:
            return
        channel = self.dw.row(key).get("channel") or None
        if channel and channel not in here.agents.attached():
            channel = None
        here.events.insert([{"type": f"docwriter.{kind}", "payload": payload}], channel)

    def _sweep(self) -> None:
        while not self.stopped.wait(SWEEP):
            try:
                self.dw.sweep()
            except Exception:  # noqa: BLE001 - the next look tries again
                pass

    # -- its page's requests

    def request(self, here, req) -> Response:
        if here is None:
            return _error(404, "which DocWriter? (its gatherer and instance)")
        self._known(here)
        key, method, path, query, body = here.instance.id, req.method, req.path, req.query, req.body
        try:
            if path == "preview" and method == "GET":
                page = os.path.join(PANEL, "preview.html")
                if not os.path.isfile(page):
                    return _error(404, "DocWriter's page is not built here")
                return Response.file_at(page, "text/html; charset=utf-8")
            if path == "api/preview" and method == "GET":
                full, kind = self.dw.preview(key, query.get("path", ""))
                return Response.file_at(full, kind, headers={"x-content-type-options": "nosniff"})
            if path.startswith("api/"):
                status, value = self.dw.api(key, method, path[len("api/"):], query,
                                            _json(body) if method != "GET" else None)
                return Response.json(value, status)
            if method == "GET":
                if path == "dw":
                    return Response.json(self.dw.config(key))
                if path == "kv":
                    return Response.json(self.dw.kv(key, [str(n) for n in json.loads(query.get("names") or "[]")]))
                return _error(404, "not found")
            b = _json(body)
            if not isinstance(b, dict):
                return _error(400, "a JSON object, please")
            conn = str(b.get("conn") or "")
            if path == "page/join":
                self.dw.join_page(key, conn)
                return Response.json({})
            if path == "page/alive":
                return Response.json({"alive": self.dw.alive(key, conn)})
            if path == "page/leave":
                self.dw.leave_page(key, conn)
                return Response.json({})
            if path == "doc/join":
                return Response.json(self.dw.join_doc(key, conn, str(b.get("tab") or "")))
            if path == "doc/leave":
                self.dw.leave_doc(key, conn, str(b.get("tab") or ""))
                return Response.json({})
            if path == "doc/update":
                self.dw.edit_doc(key, str(b.get("tab") or ""), conn,
                                 base64.b64decode(str(b.get("update") or ""), validate=True))
                return Response.json({})
            if path == "doc/save":
                return Response.json(self.dw.save_doc(key, str(b.get("tab") or ""), conn, str(b.get("text") or "")))
            if path == "kv":
                self.dw.kv_set(key, b.get("set") if isinstance(b.get("set"), dict) else {})
                return Response.json({})
            if path == "record":
                self.dw.record(key, str(b.get("type") or ""), b.get("payload"))
                return Response.json({})
            if path == "fs":
                return Response.json(self.dw.fs(key, b))
            return _error(404, "not found")
        except core.DocWriterError as exc:
            return _error(exc.status, str(exc))
        except (ValueError, OSError) as exc:
            return _error(400, f"{type(exc).__name__}: {exc}")


def _json(body: bytes):
    try:
        return json.loads(body or b"{}")
    except ValueError:
        raise core.DocWriterError("a JSON body, please") from None


def _error(status: int, text: str) -> Response:
    return Response.json({"error": text}, status)


def _import(old: str) -> None:
    """What DocWriter kept in the dashboard's own database before it was an app (dashboard.db's docwriter_docs and
    docwriter_kv), copied into its own once: what is here already wins."""
    conn = core._db()
    try:
        if conn.execute("SELECT 1 FROM docwriter_kv WHERE scope = '*' AND name = ?", (IMPORTED,)).fetchone():
            return
        if os.path.isfile(old):
            src = sqlite3.connect(f"file:{old}?mode=ro", uri=True, timeout=8)
            try:
                tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
                if "docwriter_docs" in tables:
                    for row in src.execute("SELECT path, state, disk, at FROM docwriter_docs"):
                        conn.execute("INSERT OR IGNORE INTO docwriter_docs (path, state, disk, at) VALUES (?, ?, ?, ?)", row)
                if "docwriter_kv" in tables:
                    for row in src.execute("SELECT scope, name, value FROM docwriter_kv WHERE scope != '*'"):
                        conn.execute("INSERT OR IGNORE INTO docwriter_kv (scope, name, value) VALUES (?, ?, ?)", row)
            finally:
                src.close()
        conn.execute("INSERT OR IGNORE INTO docwriter_kv (scope, name, value) VALUES ('*', ?, '1')", (IMPORTED,))
    finally:
        conn.close()
