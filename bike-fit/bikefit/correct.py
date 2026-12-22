"""Click-to-correct: a local page for marking your real hip, knee and ankle.

Serves a handful of stills at full knee extension on 127.0.0.1. Saving sends
the clicks back here, which re-runs the analysis. Nothing leaves the computer.
The model's own points stay hidden until you save, so they can't sway you.
"""

from __future__ import annotations

import json
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .draw import read_frames
from .placement import CLICK_JOINTS, MIN_STILLS, Corrections, check_stills, pick_samples

PAGE = Path(__file__).with_name("correct.html")
MAX_BODY = 200_000


def prepare_stills(an, video: Path, n: int, existing: Corrections | None = None) -> list[dict]:
    """Cropped JPEGs of the near leg at full extension, with what the page needs."""
    tr, xy = an.track, an.cleaned.xy
    samples = pick_samples(an.rows, n)
    if existing:                              # keep showing the stills already clicked
        index = {int(f): i for i, f in enumerate(tr.frames)}
        kept = [index[s["frame"]] for s in existing.stills if s["frame"] in index]
        samples = sorted(set(kept)) if len(kept) >= MIN_STILLS else samples
    done = {s["frame"]: s for s in existing.stills} if existing else {}
    images = read_frames(video, [int(tr.frames[i]) for i in samples], int(tr.frames[0]))
    # One crop for every still, generous enough that a badly placed model point
    # can't cut the real joint off.
    leg = np.concatenate([xy[j] for j in (*CLICK_JOINTS, "toe")])
    leg = leg[np.all(np.isfinite(leg), axis=1)]
    lo, hi = np.percentile(leg, 1, axis=0), np.percentile(leg, 99, axis=0)
    pad = 0.3 * float(max(hi - lo))
    x0, y0 = (int(v) for v in np.maximum(lo - pad, 0))
    x1, y1 = (int(v) for v in np.minimum(hi + pad, [tr.width, tr.height]))
    stills = []
    for i in samples:
        frame = int(tr.frames[i])
        img = images.get(frame)
        if img is None:
            continue
        ok, buf = cv2.imencode(".jpg", img[y0:y1, x0:x1], [cv2.IMWRITE_JPEG_QUALITY, 92])
        if not ok:
            continue
        stills.append({"frame": frame, "x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0,
                       "jpeg": buf.tobytes(),
                       "model": {j: [float(v) for v in xy[j][i]] for j in CLICK_JOINTS},
                       "clicked": {j: done[frame][j] for j in CLICK_JOINTS} if frame in done else {}})
    return stills


def make_server(stills: list[dict], width: int, height: int, side: str,
                on_save: Callable[[Corrections], dict]) -> tuple[ThreadingHTTPServer, str]:
    """Build the server (not yet running) and its URL.

    on_save gets the clicks and returns a JSON-able result to show on the page.
    The random token in the path keeps other pages and users on this computer out.
    """
    token = secrets.token_urlsafe(16)
    meta = [{k: v for k, v in s.items() if k != "jpeg"} for s in stills]
    data = json.dumps({"stills": meta, "minStills": MIN_STILLS}).replace("<", "\\u003c")
    page = PAGE.read_text(encoding="utf-8").replace("/*DATA*/null", data).encode()
    allowed = {s["frame"] for s in stills}

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _route(self) -> str | None:
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            prefix = f"/{token}/"
            if host not in ("127.0.0.1", "localhost") or not self.path.startswith(prefix):
                self._send(404, b"{}")
                return None
            return self.path[len(prefix):]

        def do_GET(self):
            route = self._route()
            if route is None:
                return
            if route == "":
                return self._send(200, page, "text/html; charset=utf-8")
            name = route.removeprefix("still/").removesuffix(".jpg")
            if route.startswith("still/") and name.isdigit() and int(name) < len(stills):
                return self._send(200, stills[int(name)]["jpeg"], "image/jpeg")
            self._send(404, b"{}")

        def do_POST(self):
            route = self._route()
            if route is None:
                return
            if route == "finish":
                self._send(200, b"{}")
                self.server.finished = True
                return
            size = int(self.headers.get("Content-Length") or 0)
            if route != "save" or not 0 < size <= MAX_BODY:
                return self._send(404, b"{}")
            try:
                rows = check_stills(json.loads(self.rfile.read(size)), width, height)
                if any(r["frame"] not in allowed for r in rows):
                    raise ValueError("unknown still")
                if len(rows) < MIN_STILLS:
                    raise ValueError(f"mark at least {MIN_STILLS} stills")
                result = on_save(Corrections(side, width, height, rows))
            except ValueError as e:
                return self._send(400, json.dumps({"error": str(e)}).encode())
            except Exception as e:                     # show it on the page and in the terminal
                self._send(500, json.dumps({"error": f"{type(e).__name__}: {e}"}).encode())
                raise
            self._send(200, json.dumps(result).encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.finished = False
    server.timeout = 0.5
    return server, f"http://127.0.0.1:{server.server_port}/{token}/"


def serve_until_finished(server: ThreadingHTTPServer) -> None:
    try:
        while not server.finished:
            server.handle_request()
    finally:
        server.server_close()
