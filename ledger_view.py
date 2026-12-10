"""Loopback-only transaction view."""
from argparse import Namespace
from contextlib import closing
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import app
import ledger


FILTERS = {
    "owner": "명의자", "broker": "증권사", "account": "계좌", "start": "시작일",
    "end": "종료일", "symbol": "종목", "kind": "거래 유형", "currency": "통화",
}
COLUMNS = {
    "day": "거래·결제 기준일", "owner": "명의자", "broker": "증권사", "account": "계좌",
    "symbol": "종목", "kind": "유형", "currency": "통화", "quantity": "수량",
    "amount": "금액", "grain": "집계 단위", "state": "거래 상태", "reason": "검증 상태",
}


class View(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.headers.get("Host") != "127.0.0.1:8766" or self.headers.get("Sec-Fetch-Site") == "cross-site":
            self.send_error(403)
            return
        target = urlsplit(self.path)
        if target.path != "/":
            self.send_error(404)
            return
        query = parse_qs(target.query)
        filters = {key: query.get(key, [""])[0] for key in FILTERS}
        controls = "".join(
            f'<label>{label} <input name="{key}" value="{escape(value)}" '
            f'type="{"date" if key in ("start", "end") else "text"}"></label> '
            for (key, label), value in zip(FILTERS.items(), filters.values())
        )
        try:
            profiles = {p["id"]: p for p in app.all_profiles()}
            with closing(ledger.connect()) as db:
                entries = ledger.entries(db, profiles, Namespace(**filters, profile=None, history=False))
                rows = "".join("<tr>" + "".join(
                    f"<td>{escape(str(row[key] if row[key] is not None else '—'))}</td>"
                    for key in COLUMNS
                ) + "</tr>" for row in entries)
        except (OSError, ValueError, ledger.sqlite3.Error, ledger.lab.LabError):
            self.send_error(500, "Ledger unavailable")
            return
        headers = "".join(f"<th>{label}</th>" for label in COLUMNS.values())
        body = (f'<!doctype html><html lang="ko"><meta charset="utf-8"><title>거래 원장</title>'
                f'<h1>거래 원장</h1><form>{controls}<button>조회</button></form>'
                f'<p>조회된 거래는 잔고 대조 전 검증 대기 상태입니다.</p>'
                f'<table><thead><tr>{headers}</tr></thead><tbody>{rows}</tbody></table>').encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; form-action 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)


def serve():
    with HTTPServer(("127.0.0.1", 8766), View) as server:
        print("http://127.0.0.1:8766", flush=True)
        server.serve_forever()
