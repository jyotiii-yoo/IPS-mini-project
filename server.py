#!/usr/bin/env python3
"""100% Python-powered server with server-side HTML rendering and JSON persistence."""

from __future__ import annotations

import json
import os
import re
import socket
import sys
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

ROOT_DIR = Path(__file__).resolve().parent
DATA_FILE = ROOT_DIR / "seats.json"
TOTAL_SEATS = 40
DEFAULT_OCCUPIED = 34
ROWS = 4
COLS = 10


def default_seats() -> list[bool]:
    return [i < DEFAULT_OCCUPIED for i in range(TOTAL_SEATS)]


def load_seats() -> list[bool]:
    if not DATA_FILE.exists():
        return default_seats()
    try:
        payload = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        seats = payload.get("seats")
        if (
            isinstance(seats, list)
            and len(seats) == TOTAL_SEATS
            and all(isinstance(v, bool) for v in seats)
        ):
            return seats
    except (OSError, json.JSONDecodeError):
        pass
    return default_seats()


def save_seats(seats: list[bool]) -> None:
    occupied = sum(1 for s in seats if s)
    payload = {
        "total": len(seats),
        "occupied": occupied,
        "available": len(seats) - occupied,
        "seats": seats,
    }
    DATA_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def compute_metrics(seats: list[bool]) -> dict[str, int]:
    total = len(seats)
    occupied = sum(1 for s in seats if s)
    available = total - occupied
    percent = round((occupied / total) * 100) if total else 0
    return {
        "total": total,
        "occupied": occupied,
        "available": available,
        "percent": percent,
    }


def render_seat_grid_html(seats: list[bool]) -> str:
    rows_html: list[str] = []
    for r in range(ROWS):
        cells: list[str] = []
        for c in range(COLS):
            idx = r * COLS + c
            is_occupied = seats[idx]
            cls = "seat-unit--occupied" if is_occupied else "seat-unit--available"
            state_label = "Occupied" if is_occupied else "Available"
            pressed = "true" if is_occupied else "false"
            cells.append(
                f'<form method="POST" action="/toggle-seat" class="seat-unit-form">'
                f'<input type="hidden" name="index" value="{idx}" />'
                f'<button type="submit" class="seat-unit {cls}" '
                f'aria-label="Seat {idx + 1}: {state_label}. Click to toggle." '
                f'aria-pressed="{pressed}" '
                f'title="Seat {idx + 1} · {state_label} (click to toggle)">'
                f"</button></form>"
            )
        rows_html.append(f'<div class="seat-segment-row">{"".join(cells)}</div>')
    return "\n                ".join(rows_html)


def render_html_with_seats(filename: str, seats: list[bool]) -> bytes:
    html = (ROOT_DIR / filename).read_text(encoding="utf-8")
    m = compute_metrics(seats)

    html = re.sub(
        r'(<[^>]*data-seat-total[^>]*>)([^<]*)(</[^>]+>)',
        rf'\g<1>{m["total"]}\g<3>',
        html,
    )
    html = re.sub(
        r'(<[^>]*data-seat-occupied[^>]*>)([^<]*)(</[^>]+>)',
        rf'\g<1>{m["occupied"]}\g<3>',
        html,
    )
    html = re.sub(
        r'(<[^>]*data-seat-available[^>]*>)([^<]*)(</[^>]+>)',
        rf'\g<1>{m["available"]}\g<3>',
        html,
    )
    html = re.sub(
        r'(<[^>]*data-seat-percent[^>]*>)([^<]*)(</[^>]+>)',
        rf'\g<1>{m["percent"]}% OCCUPIED\g<3>',
        html,
    )
    grid_html = render_seat_grid_html(seats)
    if "<!--SSR_SEAT_GRID_START-->" in html and "<!--SSR_SEAT_GRID_END-->" in html:
        html = re.sub(
            r"<!--SSR_SEAT_GRID_START-->[\s\S]*?<!--SSR_SEAT_GRID_END-->",
            f"<!--SSR_SEAT_GRID_START-->\n                {grid_html}\n                <!--SSR_SEAT_GRID_END-->",
            html,
        )
    elif "<!--SSR_SEAT_GRID-->" in html:
        html = html.replace("<!--SSR_SEAT_GRID-->", grid_html)

    return html.encode("utf-8")


class LibrarySeatHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT_DIR), **kwargs)

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _send_html(self, body: bytes) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, data: dict) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, location: str) -> None:
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        clean_path = self.path.split("?", 1)[0]
        if clean_path == "/api/seats":
            seats = load_seats()
            m = compute_metrics(seats)
            self._send_json(
                HTTPStatus.OK,
                {
                    "total": m["total"],
                    "occupied": m["occupied"],
                    "available": m["available"],
                    "seats": seats,
                },
            )
            return

        if clean_path in ("/", "/index.html"):
            seats = load_seats()
            self._send_html(render_html_with_seats("index.html", seats))
            return

        if clean_path in ("/dashboard", "/dashboard.html"):
            seats = load_seats()
            self._send_html(render_html_with_seats("dashboard.html", seats))
            return

        if clean_path == "/how-it-works":
            self.path = "/how-it-works.html"
        elif clean_path == "/about":
            self.path = "/about.html"

        super().do_GET()

    def do_POST(self) -> None:
        clean_path = self.path.split("?", 1)[0]
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length > 0 else b""

        if clean_path == "/toggle-seat":
            params = parse_qs(raw.decode("utf-8", errors="ignore"))
            raw_idx = params.get("index", [""])[0]
            if raw_idx.isdigit():
                idx = int(raw_idx)
                if 0 <= idx < TOTAL_SEATS:
                    seats = load_seats()
                    seats[idx] = not seats[idx]
                    save_seats(seats)
            self._redirect("/dashboard.html")
            return

        if clean_path == "/reset-seats":
            save_seats(default_seats())
            self._redirect("/dashboard.html")
            return

        if clean_path == "/api/seats/reset":
            seats = default_seats()
            save_seats(seats)
            m = compute_metrics(seats)
            self._send_json(
                HTTPStatus.OK,
                {
                    "total": m["total"],
                    "occupied": m["occupied"],
                    "available": m["available"],
                    "seats": seats,
                },
            )
            return

        if clean_path != "/api/seats":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return

        try:
            payload = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON body"})
            return

        seats = payload.get("seats") if isinstance(payload, dict) else None
        if not (
            isinstance(seats, list)
            and len(seats) == TOTAL_SEATS
            and all(isinstance(v, bool) for v in seats)
        ):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": f"Expected 'seats' boolean list of length {TOTAL_SEATS}"},
            )
            return

        save_seats(seats)
        m = compute_metrics(seats)
        self._send_json(
            HTTPStatus.OK,
            {
                "total": m["total"],
                "occupied": m["occupied"],
                "available": m["available"],
                "seats": seats,
            },
        )


def get_lan_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    if len(sys.argv) > 1:
        port = int(sys.argv[1])
    if not DATA_FILE.exists():
        save_seats(default_seats())
    server = ThreadingHTTPServer(("0.0.0.0", port), LibrarySeatHandler)
    lan_ip = get_lan_ip()
    print(f"Library Seat running locally at http://127.0.0.1:{port}")
    print(f"Library Seat available on Wi-Fi/LAN at http://{lan_ip}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
        server.server_close()


if __name__ == "__main__":
    main()
