"""Serve the real page with stand-in answers for the backend."""

import io
import json
import threading
import time
import zipfile
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}
RUN_ID = "5f0c7a52-3a55-4b0e-9a3e-0d6a1f2b3c4d"
SQUARE = [[172, -43], [173, -43], [173, -44], [172, -44], [172, -43]]
# What the backend's settings.START holds.
START = {
    "extent_x_km": 200.0,
    "extent_y_km": 200.0,
    "rotation": 0.0,
    "basins": True,
    "min_vs": 500.0,
    "taper": True,
    "offshore": True,
    "averaging": True,
    "general": {
        "depth_km": 30.0,
        "spacing_xy_m": 400.0,
        "spacing_z_m": 400.0,
        "format": "hdf5",
    },
    "emod3d": {
        "depth_km": 30.0,
        "spacing_m": 400.0,
        "topography": "tapered",
        "format": "emod3d",
    },
    "sw4": {
        "depth_km": 30.0,
        "finest_spacing_m": 200.0,
        "doubling_depths_km": [3.0, 25.0],
        "vs_floor": True,
        "format": "sfile",
    },
    "profiles": {"depth_m": 1000.0, "spacing_z_m": 10.0, "format": "csv"},
}
SETTINGS = {
    "engine": "2026.12.6",
    "data": "v2026.12.6",
    "start": START,
    "limits": {"model_bytes": 2_000_000_000, "sites": 2000},
    "extent": [[160, -30], [185, -30], [185, -55], [160, -55], [160, -30]],
}
FOOTPRINT = [
    [174.0, -42.0],
    [175.5, -42.1],
    [175.4, -41.0],
    [173.9, -40.9],
    [174.0, -42.0],
]
PREVIEW = {
    "grids": [{"name": "grid", "nx": 226, "ny": 226, "nz": 51}],
    "points": 2604876,
    "bytes": 104225474,
    "seconds": 15,
    "footprint": FOOTPRINT,
    "config": '# the config of the server\n[grid]\ntype = "regular"\n',
}


class StandInSite:
    """The page's files from this repo, and answers that a test can set.

    ``answers`` holds what the checks on a run get, in order: a state, an HTTP
    status, or "drop" to close the connection. The last one is repeated.
    ``preview`` and ``start`` are called with a request's body and return the
    status and the JSON of the answer.
    """

    def __init__(self) -> None:
        self.answers: list[str | int] = ["done"]
        self.requests: list[dict] = []
        self.previews: list[dict] = []
        self.old_requests: list[dict] = []
        self.checks = 0
        self.downloads = 0
        # How long the answer with the settings takes.
        self.settings_delay = 0.0
        self.preview: Callable[[dict], tuple[int, dict]] = self.usual_preview
        self.start: Callable[[dict], tuple[int, dict]] = lambda _: (202, {"id": RUN_ID})
        site = self

        class Handler(BaseHTTPRequestHandler):
            def reply(self, status: int, body: bytes, kind: str, **more: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                for name, value in more.items():
                    self.send_header(name.replace("_", "-"), value)
                self.end_headers()
                self.wfile.write(body)

            def reply_json(self, status: int, value: object) -> None:
                self.reply(status, json.dumps(value).encode(), "application/json")

            def do_GET(self) -> None:
                path = self.path.partition("?")[0].lstrip("/") or "index.html"
                if path == "api/settings":
                    time.sleep(site.settings_delay)
                    self.reply_json(200, SETTINGS)
                elif path == "api/outlines":
                    self.reply_json(200, site.outlines())
                elif path == f"api/runs/{RUN_ID}":
                    self.check_run()
                elif path == f"api/runs/{RUN_ID}/download":
                    site.downloads += 1
                    self.reply(
                        200,
                        site.model(),
                        "application/zip",
                        Content_Disposition="attachment; filename=nzcvm_general_x.zip",
                    )
                elif (file := REPO / path).is_file() and file.suffix in TYPES:
                    self.reply(200, file.read_bytes(), TYPES[file.suffix])
                else:
                    self.reply(404, b"", "text/plain")

            def check_run(self) -> None:
                answer = site.answers[min(site.checks, len(site.answers) - 1)]
                site.checks += 1
                if answer == "drop":
                    self.close_connection = True
                elif isinstance(answer, int):
                    self.reply(answer, b"no", "text/html")
                else:
                    self.reply_json(200, {"state": answer})

            def do_POST(self) -> None:
                length = int(self.headers["Content-Length"])
                body = json.loads(self.rfile.read(length))
                if self.path == "/api/preview":
                    site.previews.append(body)
                    self.reply_json(*site.preview(body))
                elif self.path == "/api/runs":
                    site.requests.append(body)
                    self.reply_json(*site.start(body))
                elif self.path in ("/run-nzcvm", "/run-nzcvm/start"):
                    site.old_requests.append(body)
                    self.reply_json(
                        410, {"error": "This page is out of date. Reload it."}
                    )
                else:
                    self.reply(404, b"", "text/plain")

            def log_message(self, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/"
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    @staticmethod
    def usual_preview(body: dict) -> tuple[int, dict]:
        """Answer as the backend does: profiles have no footprint."""
        if body["purpose"] == "profiles":
            return 200, PREVIEW | {"footprint": None}
        return 200, PREVIEW

    def refuse(self, error: str, field: str | None) -> None:
        """Make every preview from now on a refusal."""
        self.preview = lambda _: (400, {"error": error, "field": field})

    def previews_after(self, seconds: float) -> list[dict]:
        """Return the previews asked for so far, once no more have come for a while."""
        seen = -1
        while seen != len(self.previews):
            seen = len(self.previews)
            time.sleep(seconds)
        return list(self.previews)

    @staticmethod
    def outlines() -> dict:
        square = {
            "type": "Feature",
            "properties": {"name": "basin"},
            "geometry": {"type": "Polygon", "coordinates": [SQUARE]},
        }
        return {"type": "FeatureCollection", "features": [square]}

    @staticmethod
    def model() -> bytes:
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("model.h5", b"model")
        return stream.getvalue()
