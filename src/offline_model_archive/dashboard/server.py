"""Local dashboard: a stdlib HTTP server for the static page and JSON endpoints.

Endpoints: ``/`` (page with initial data inlined), ``/app.js``, ``/style.css``,
``/state.json``, ``/perf.json``, ``/telemetry.json``, ``/frontier.json``, ``/scan.json``,
``/storage.json`` and ``/events``. ``POST /api/replacements/<id>/approve|reject`` and
``POST /api/storage`` make changes; they need a local origin and the page's token.
Binds to 127.0.0.1 by default; it has no authentication, so do not expose it publicly.
"""

from __future__ import annotations

import http.server
import json
import secrets
import socketserver
import threading
from importlib import resources
from typing import Any, Protocol
from urllib.parse import parse_qs, unquote

from offline_model_archive.config import Config
from offline_model_archive.events import EventLog, read_json
from offline_model_archive.perf import perf_points
from offline_model_archive.telemetry import Telemetry

STATIC = {
    "/stability.js": "application/javascript",
    "/app.js": "application/javascript",
    "/prefs.js": "application/javascript",
    "/frontier3d.js": "application/javascript",
    "/style.css": "text/css",
}

# Scripts only from this server (no inline or third-party code). Inline style attributes are used
# for progress widths. The inlined first-frame data is a non-executable JSON <script> block.
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; "
        "frame-ancestors 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}


class DataProvider(Protocol):
    def state(self) -> dict[str, Any] | None: ...

    def perf(self) -> list[dict[str, Any]]: ...

    def telemetry(self) -> dict[str, Any]: ...

    def events(self) -> list[str]: ...

    def scan(self) -> dict[str, Any] | None: ...

    def frontier(
        self, *, context_k: int = 8, kwh_rate: float = 0.40, weight_mode: str = "anderson"
    ) -> dict[str, Any] | None: ...

    def decide(self, proposal_id: str, action: str) -> dict[str, Any]: ...

    def storage(self) -> dict[str, Any] | None: ...

    def save_storage(self, changes: dict[str, Any]) -> dict[str, Any]: ...


class LiveProvider:
    def __init__(self, cfg: Config, telemetry: Telemetry | None = None) -> None:
        self.cfg = cfg
        self.tele = telemetry or Telemetry(cfg.paths)

    def state(self) -> dict[str, Any] | None:
        data: dict[str, Any] | None = read_json(self.cfg.paths.state, None)
        return data

    def perf(self) -> list[dict[str, Any]]:
        return perf_points(self.cfg)

    def telemetry(self) -> dict[str, Any]:
        return self.tele.snapshot()

    def events(self) -> list[str]:
        return list(reversed(EventLog(self.cfg.paths.events).tail(40)))

    def frontier(
        self, *, context_k: int = 8, kwh_rate: float = 0.40, weight_mode: str = "anderson"
    ) -> dict[str, Any] | None:
        from offline_model_archive.scan import replace

        if not self.cfg.paths.available():
            return None
        return replace.compute(
            self.cfg, context_k=context_k, kwh_rate=kwh_rate, weight_mode=weight_mode
        )

    def decide(self, proposal_id: str, action: str) -> dict[str, Any]:
        from offline_model_archive.scan import replace

        if action == "approve":
            return replace.approve(self.cfg, proposal_id)
        return replace.reject(self.cfg, proposal_id)

    def storage(self) -> dict[str, Any] | None:
        from offline_model_archive.storage import usage

        return usage(self.cfg) if self.cfg.paths.available() else None

    def save_storage(self, changes: dict[str, Any]) -> dict[str, Any]:
        from offline_model_archive.storage import save_settings

        return save_settings(self.cfg, changes)

    def scan(self) -> dict[str, Any] | None:
        from offline_model_archive.scan.store import next_scan_info, report_path, scan_status_path

        report: dict[str, Any] | None = read_json(report_path(self.cfg), None)
        if report is not None:
            report["enabled"] = self.cfg.scan.enabled
            report["live_status"] = read_json(
                scan_status_path(self.cfg),
                {"active": False, "phase": "idle", "source": "", "done": 0, "total": 0},
            )
            report.update(next_scan_info(self.cfg, report))
        return report


class DemoProvider:
    def state(self) -> dict[str, Any] | None:
        from offline_model_archive.demo import demo_state

        return demo_state()

    def perf(self) -> list[dict[str, Any]]:
        from offline_model_archive.demo import demo_perf

        return demo_perf()

    def telemetry(self) -> dict[str, Any]:
        from offline_model_archive.demo import demo_telemetry

        return demo_telemetry()

    def events(self) -> list[str]:
        from offline_model_archive.demo import DEMO_EVENTS

        return DEMO_EVENTS

    def scan(self) -> dict[str, Any] | None:
        from offline_model_archive.demo import demo_scan

        return demo_scan()

    def __init__(self) -> None:
        from offline_model_archive.demo import demo_frontier, demo_storage

        self._frontier = demo_frontier()
        self._decisions: dict[str, str] = {}
        self._lock = threading.Lock()
        self._storage = demo_storage()

    def storage(self) -> dict[str, Any] | None:
        return self._storage

    def save_storage(self, changes: dict[str, Any]) -> dict[str, Any]:
        from dataclasses import asdict

        from offline_model_archive.storage import StorageSettings, check_settings, parse_settings

        new = parse_settings(changes, StorageSettings(**self._storage["settings"]))
        check_settings(new, self._storage)
        self._storage = {**self._storage, "settings": asdict(new)}
        return self._storage

    def frontier(
        self, *, context_k: int = 8, kwh_rate: float = 0.40, weight_mode: str = "anderson"
    ) -> dict[str, Any] | None:
        from offline_model_archive.demo import demo_frontier

        data = self._frontier
        if context_k != 8 or abs(kwh_rate - 0.40) >= 1e-9 or weight_mode != "anderson":
            data = demo_frontier(context_k=context_k, kwh_rate=kwh_rate, weight_mode=weight_mode)
        # Chart settings change the comparison, never the session's proposal decisions.
        with self._lock:
            proposals = [
                {**p, "status": self._decisions.get(p["id"], p["status"])}
                for p in data["proposals"]
            ]
        return {**data, "proposals": proposals}

    def decide(self, proposal_id: str, action: str) -> dict[str, Any]:
        with self._lock:
            if proposal_id in self._decisions:
                raise ValueError(f"proposal is already {self._decisions[proposal_id]}")
            for p in self._frontier["proposals"]:
                if p["id"] == proposal_id:
                    status = {"approve": "approved", "reject": "rejected"}[action]
                    self._decisions[proposal_id] = status
                    return {**p, "status": status}
        raise KeyError(proposal_id)


def _static(name: str) -> bytes:
    return (
        resources.files("offline_model_archive.dashboard").joinpath(f"static/{name}").read_bytes()
    )


def render_index(provider: DataProvider, token: str = "") -> bytes:
    initial = {
        "token": token,
        "mode": "demo" if isinstance(provider, DemoProvider) else "live",
        "study": json.loads(_static("study655.json")),
        "frontier": provider.frontier(),
        "state": provider.state(),
        "perf": provider.perf(),
        "telemetry": provider.telemetry(),
        "events": provider.events(),
        "scan": provider.scan(),
        "storage": provider.storage(),
    }
    # Inline the first frame so the page is complete on first paint (and for screenshots).
    blob = json.dumps(initial).replace("</", "<\\/")
    page = _static("index.html").decode()
    if isinstance(provider, DemoProvider):
        page = page.replace("<!--MODE-->", " · Demo archive").replace(
            "<!--SAMPLE-->", " · Simulated"
        )
    return page.replace(
        "<!--INITIAL_DATA-->", f'<script id="initial" type="application/json">{blob}</script>'
    ).encode()


LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]", "::1")


def _is_local(value: str | None) -> bool:
    """True for a Host/Origin value that points at this machine."""
    if not value:
        return False
    host = value.split("://", 1)[-1].rsplit(":", 1)[0] if value.count(":") < 3 else value
    return host in LOCAL_HOSTS


def make_handler(
    provider: DataProvider, token: str | None = None
) -> type[http.server.BaseHTTPRequestHandler]:
    secret: str = token or secrets.token_urlsafe(24)

    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "oma-dashboard"

        def log_message(self, format: str, *args: Any) -> None:  # quiet access log
            pass

        def send(self, body: bytes | str, ctype: str, code: int = 200) -> None:
            data = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            for name, value in SECURITY_HEADERS.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def send_json(self, data: Any) -> None:
            self.send(json.dumps(data), "application/json")

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                return self.send(render_index(provider, secret), "text/html; charset=utf-8")
            if path in STATIC:
                return self.send(_static(path[1:]), STATIC[path] + "; charset=utf-8")
            if path == "/state.json":
                st = provider.state()
                if st is None:
                    return self.send("no state yet", "text/plain", 503)
                return self.send_json(st)
            if path == "/perf.json":
                return self.send_json(provider.perf())
            if path == "/telemetry.json":
                return self.send_json(provider.telemetry())
            if path == "/frontier.json":
                qs = parse_qs(self.path.split("?", 1)[1]) if "?" in self.path else {}
                try:
                    ctx_k = int(qs.get("context_k", ["8"])[0])
                except ValueError:
                    ctx_k = 8
                try:
                    kwh = float(qs.get("kwh_rate", ["0.40"])[0])
                except ValueError:
                    kwh = 0.40
                w_mode = qs.get("weight_mode", ["anderson"])[0]
                return self.send_json(
                    provider.frontier(context_k=ctx_k, kwh_rate=kwh, weight_mode=w_mode)
                )
            if path == "/storage.json":
                return self.send_json(provider.storage())
            if path == "/scan.json":
                return self.send_json(provider.scan())
            if path == "/events":
                return self.send("\n".join(provider.events()), "text/plain; charset=utf-8")
            return self.send("not found", "text/plain", 404)

        def save_storage(self) -> None:
            try:
                size = int(self.headers.get("Content-Length") or 0)
                changes = json.loads(self.rfile.read(size)) if 0 < size <= 4096 else None
            except ValueError:
                changes = None
            if not isinstance(changes, dict):
                return self.send("bad request", "text/plain", 400)
            try:
                return self.send_json(provider.save_storage(changes))
            except ValueError as e:
                return self.send(str(e), "text/plain; charset=utf-8", 409)

        def do_POST(self) -> None:
            """Decide a replacement or save storage settings: local origin + per-start token."""
            parts = [unquote(x) for x in self.path.split("?", 1)[0].strip("/").split("/")]
            decision = (
                len(parts) == 4
                and parts[:2] == ["api", "replacements"]
                and parts[3] in ("approve", "reject")
            )
            if not decision and parts != ["api", "storage"]:
                return self.send("not found", "text/plain", 404)
            origin = self.headers.get("Origin")
            if (
                not _is_local(self.headers.get("Host"))
                or (origin is not None and not _is_local(origin))
                or not secrets.compare_digest(self.headers.get("X-OMA-Token", ""), secret)
            ):
                return self.send("forbidden", "text/plain", 403)
            if not decision:
                return self.save_storage()
            try:
                result = provider.decide(parts[2], parts[3])
            except KeyError:
                return self.send("no such proposal", "text/plain", 404)
            except ValueError as e:
                return self.send(str(e), "text/plain", 409)
            return self.send_json(result)

    return Handler


class DashboardServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(cfg: Config | None, host: str, port: int, demo: bool = False) -> None:
    if demo:
        provider: DataProvider = DemoProvider()
    else:
        assert cfg is not None
        live = LiveProvider(cfg)
        live.tele.start()
        provider = live
    with DashboardServer((host, port), make_handler(provider)) as httpd:
        print(f"dashboard: http://{host}:{port}/" + ("  (demo data)" if demo else ""), flush=True)
        httpd.serve_forever()
