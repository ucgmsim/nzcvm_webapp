"""Serve the real page with stand-in answers for the backend."""

import io
import json
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}
RUN_ID = "5f0c7a52-3a55-4b0e-9a3e-0d6a1f2b3c4d"
VERSIONS = {
    "3p01_EP2020": "3.01 EP2020",
    "2p09": "2.09",
    "2p09_no_basin": "2.09 no basin",
}
SQUARE = [[[172, -43], [173, -43], [173, -44], [172, -44], [172, -43]]]


class StandInSite:
    """The page's files from this repo, and answers that a test can set.

    ``answers`` holds what the checks on a run get, in order: a state, an HTTP
    status, or "drop" to close the connection. The last one is repeated.
    """

    def __init__(self) -> None:
        self.answers: list[str | int] = ["done"]
        self.requests: list[dict] = []
        self.checks = 0
        self.downloads = 0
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
                if path == "model-versions/list":
                    self.reply_json(200, {"model_versions": site.model_versions()})
                elif path.startswith("geojson/"):
                    self.reply_json(200, site.outlines(path))
                elif path == f"run-nzcvm/{RUN_ID}":
                    self.check_run()
                elif path == f"run-nzcvm/{RUN_ID}/download":
                    site.downloads += 1
                    self.reply(
                        200,
                        site.model(),
                        "application/zip",
                        Content_Disposition="attachment; filename=nzcvm_output_x.zip",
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
                if self.path != "/run-nzcvm/start":
                    self.reply(404, b"", "text/plain")
                    return
                length = int(self.headers["Content-Length"])
                site.requests.append(json.loads(self.rfile.read(length)))
                self.reply_json(202, {"id": RUN_ID})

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
    def model_versions() -> list[dict]:
        return [
            {
                "version": version,
                "display_version": name,
                "geojson_file": f"{version}_basins.geojson",
                "default": version == "2p09",
            }
            for version, name in VERSIONS.items()
        ]

    @staticmethod
    def outlines(path: str) -> dict:
        square = {
            "type": "Feature",
            "properties": {},
            "geometry": {"type": "Polygon", "coordinates": SQUARE},
        }
        features = [] if "no_basin" in path else [square]
        return {"type": "FeatureCollection", "features": features}

    @staticmethod
    def model() -> bytes:
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("velocity_model.h5", b"model")
        return stream.getvalue()
