"""DocWriter's backend (app.toml): a plain program on galaxia_app, run as its manifest says (`python -m
galaxia_docwriter.backend`) -- `setup(galaxia)` registers what it answers on the `galaxia` object (connect()'s, or a
test's FakeGalaxia's), then `galaxia.run()` serves it until the dashboard closes the connection. The app's side of what
core.py does (module doc there); it imports nothing of Galaxia but galaxia_app.

    an instance      a DocWriter: its key the instance's id, its folder the workspace -- kept as a handler first sees it
                     (`known`): opened, or open already when the backend started (instances.list)
    its agent        the first attached to it; who is attached told to its panels as one is attached or detached
                     ({"agents": [...]}: src/src/galaxia.ts)
    its pages        a page joins from a panel (page/join: the panel's id, Request.panel); the panel gone
                     (panels.on_close), its pages are let go -- their documents left, their notices no longer sent
    what it tells    what concerns one page, to its panels (panels.tell), addressed to that page
    its records      what the author did, as the app's events, in the agent's channel
    its guard        an edit of a file open in it, by the agent's own tools, refused (edits.guard)
    its setting      `wake` ([[settings]]: a pause in typing wakes the agent), read once, then as the user changes it

What it keeps is in its own database, in its data folder (docwriter.db): the documents' state and what each DocWriter
and folder keeps. A home that had DocWriter in its dashboard has those in the home's dashboard.db (data.home()): copied
here once, the first time (`_import`), and left there.

Its page's requests, each a route (core.py's DocWriters answers them), under /api/w/<gatherer>/<instance>/ on its origin
(or with the instance in the query, as galaxia.request names it) -- refused as {"error": why} with a status, as
DocWriter's page reads a refusal:

    GET  dw                  its settings: its folder, its agent's channel, ...
    GET  kv?names=[...]      what it keeps; POST kv {set}
    POST page/join {conn}    a page there, from its panel; page/alive {conn}: whether it is known here still (a
                             backend started again knows none: the page joins again); page/leave {conn}
    POST doc/join|leave|update|save {conn, tab, ...}   a document shared with the other pages
    POST record {type, payload}                         what the author did: a record
    POST fs {op, ...}        its server code's file calls
    GET  api/preview?path    a file it previews, served from disk (Response.file_at: ranges and all)
    ANY  api/<route>         DocWriter's own /api
    GET  preview?...         its preview page (panel/preview.html)
"""

import base64
import inspect
import json
import os
import sqlite3
import threading
from typing import Any, Callable, Dict, List, Optional

from galaxia_app import GalaxiaError, Invalid, Response, connect

from . import core

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))     # the app's folder: its manifest, its panel
PANEL = os.path.join(APP, "panel")
IMPORTED = "imported:dashboard.db"
API_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")


def setup(galaxia) -> core.DocWriters:
    """DocWriter's handlers, registered on `galaxia` -> the DocWriters it serves (closed as its program ends)."""
    lock = threading.Lock()
    seen: Dict[str, Any] = {}                  # key -> galaxia.at(its instance), as a handler last saw it
    settings: Dict[str, Any] = {}              # its settings, read once, then as the user changes them

    def wake() -> bool:
        if not settings:
            settings.update(galaxia.settings.get())
        return bool(settings.get("wake"))

    def at(key: str):
        with lock:
            return seen.get(key)

    def tell(key: str, message: dict) -> None:
        here = at(key)
        if here is None:
            return
        try:
            here.panels.tell(message)
        except GalaxiaError:                    # its instance closed meanwhile, or Galaxia gone
            pass

    def record(key: str, kind: str, payload: dict) -> None:
        here = at(key)
        if here is None:
            return
        channel = writers.row(key).get("channel") or None
        if channel and channel not in here.agents.attached():
            channel = None
        here.events.insert([{"type": f"docwriter.{kind}", "payload": payload}], channel)

    core.DB_PATH = os.path.join(galaxia.data.folder(), "docwriter.db")
    _import(os.path.join(galaxia.data.home(), "dashboard.db"))
    writers = core.DocWriters(tell, record, wake)

    def known(here, channels: Optional[List[str]] = None) -> None:
        """The instance `here` is bound to, kept: its agent the first attached to it (`channels`, as known; None:
        asked). Once; seen again, the object bound to it kept as it is now (its group, should it have moved)."""
        key = here.instance.id
        with lock:
            if key in seen:
                seen[key] = here
                return
        if channels is None:
            try:
                channels = [str(c) for c in here.agents.attached()]
            except GalaxiaError:
                channels = []
        with lock:
            if key in seen:
                return
            seen[key] = here
        writers.keep(key, here.instance.folder or "", here.instance.gatherer, channels[0] if channels else "")

    def agents(here) -> None:
        """Its panels told who is attached now: the page's agent is the first of them (src/src/galaxia.ts)."""
        try:
            here.panels.tell({"agents": [str(c) for c in here.agents.attached()]})
        except GalaxiaError:
            pass

    # -- its instances, its agents, its panels, its setting

    @galaxia.instances.on_open
    def opened(here, args):
        if not core.AVAILABLE:
            raise GalaxiaError("DocWriter needs pycrdt where its backend runs (its pyproject.toml): pip install pycrdt, "
                               "then restart it", "unavailable")
        folder = here.instance.folder or ""
        if not os.path.isdir(folder):
            raise Invalid(f"no directory {folder or '(none)'}: DocWriter works in a folder")
        known(here, [])                          # new (or adopted): its agents attached after
        return {"title": os.path.basename(folder.rstrip("/")) or folder}

    @galaxia.instances.on_close
    def closed(here):
        with lock:
            seen.pop(here.instance.id, None)

    @galaxia.agents.on_attached
    def attached(here, channel):
        known(here)
        writers.attach(here.instance.id, channel)
        agents(here)

    @galaxia.agents.on_detached
    def detached(here, channel):
        agents(here)

    @galaxia.panels.on_close
    def panel_closed(here, panel):
        writers.let_go(here.instance.id, panel)

    @galaxia.settings.on_change
    def settings_changed(now):
        settings.clear()
        settings.update(now)

    @galaxia.edits.guard
    def guard(here, path, caller):
        known(here)
        try:
            return writers.guard(here.instance.id, path)
        except core.DocWriterError:
            return None

    # -- its page's requests

    def route(method: str, path: str) -> Callable:
        """`fn(key, data, **values)` (with a `request` parameter, the Request too) answers its page's `method` request
        of `path` for the DocWriter it names: one naming none answered 404, and a refusal (core.DocWriterError, a
        malformed value) {"error": why} with its status, as DocWriter's page reads one."""
        def register(fn: Callable) -> Callable:
            wants = "request" in inspect.signature(fn).parameters

            def answer(here, data, request, **values):
                if here is None:
                    return _error(404, "which DocWriter? (its gatherer and instance)")
                known(here)
                if method != "GET" and not isinstance(data, dict):
                    return _error(400, "a JSON object, please")
                try:
                    return fn(here.instance.id, data, **values, **({"request": request} if wants else {}))
                except core.DocWriterError as exc:
                    return _error(exc.status, str(exc))
                except (ValueError, OSError) as exc:
                    return _error(400, f"{type(exc).__name__}: {exc}")
            galaxia.requests.route(method, path, answer)
            return fn
        return register

    @route("GET", "preview")
    def preview_page(key, query):
        page = os.path.join(PANEL, "preview.html")
        if not os.path.isfile(page):
            return _error(404, "DocWriter's page is not built here")
        return Response.file_at(page, "text/html; charset=utf-8")

    @route("GET", "api/preview")                # (before api/<route...>: a path's first route of its method answers)
    def previewed(key, query):
        full, kind = writers.preview(key, query.get("path", ""))
        return Response.file_at(full, kind, headers={"x-content-type-options": "nosniff"})

    def api(key, data, route, request):
        method = request.method.upper()
        status, value = writers.api(key, method, route, request.query, data if method != "GET" else None)
        return Response.json(value, status)
    for method in API_METHODS:
        route(method, "api/<route...>")(api)

    @route("GET", "dw")
    def config(key, query):
        return writers.config(key)

    @route("GET", "kv")
    def kept(key, query):
        return writers.kv(key, [str(n) for n in json.loads(query.get("names") or "[]")])

    @route("POST", "kv")
    def keep(key, body):
        writers.kv_set(key, body.get("set") if isinstance(body.get("set"), dict) else {})
        return {}

    @route("POST", "page/join")
    def page_join(key, body, request):
        writers.join_page(key, str(body.get("conn") or ""), request.panel)
        return {}

    @route("POST", "page/alive")
    def page_alive(key, body):
        return {"alive": writers.alive(key, str(body.get("conn") or ""))}

    @route("POST", "page/leave")
    def page_leave(key, body):
        writers.leave_page(key, str(body.get("conn") or ""))
        return {}

    @route("POST", "doc/join")
    def doc_join(key, body):
        return writers.join_doc(key, str(body.get("conn") or ""), str(body.get("tab") or ""))

    @route("POST", "doc/leave")
    def doc_leave(key, body):
        writers.leave_doc(key, str(body.get("conn") or ""), str(body.get("tab") or ""))
        return {}

    @route("POST", "doc/update")
    def doc_update(key, body):
        writers.edit_doc(key, str(body.get("tab") or ""), str(body.get("conn") or ""),
                         base64.b64decode(str(body.get("update") or ""), validate=True))
        return {}

    @route("POST", "doc/save")
    def doc_save(key, body):
        return writers.save_doc(key, str(body.get("tab") or ""), str(body.get("conn") or ""),
                                str(body.get("text") or ""))

    @route("POST", "record")
    def recorded(key, body):
        writers.record(key, str(body.get("type") or ""), body.get("payload"))
        return {}

    @route("POST", "fs")
    def files(key, body):
        return writers.fs(key, body)

    for d in galaxia.instances.list():          # those open already (the backend started again): known at once
        try:
            known(galaxia.at(d))
        except GalaxiaError:                    # closed meanwhile
            pass
    return writers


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


if __name__ == "__main__":
    galaxia = connect()
    writers = setup(galaxia)
    galaxia.run()
    writers.close()
