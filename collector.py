"""Single-process scheduled collection shared with the local HTTP server."""
from contextlib import closing
from time import monotonic, sleep

import daily
import sqlite3
import ledger
import ledger_snapshot
from ledger_web import gate

last = 0
state = {"history": "대기", "ledger": "대기"}


def collect(app):
    global last
    data = app.portfolio_data()
    try:
        saved = daily.record(app.HOME, data)
        state["history"] = "저장" if saved else "기존 기록 유지"
    except Exception:
        state["history"] = "저장 실패"
    try:
        daily.save_prices(app.HOME,data)
    except Exception:
        state["prices"]="시세 기록 실패"
    last = monotonic()
    return data


def reconcile(app):
    results = []
    with closing(ledger.connect()) as db:
        for p in app.all_profiles():
            if p["mode"] != "api" or not p["authorized"]:
                continue
            row = db.execute("""SELECT b.at,a.at FROM baseline b LEFT JOIN api_opening a
                USING(profile,at) WHERE profile=? ORDER BY b.at DESC LIMIT 1""", (p["id"],)).fetchone()
            if not row or not row[1]:
                results.append("기초 스냅샷 대기")
                continue
            try:
                ledger_snapshot.automatic(db, p, row[0])
                results.append("잠정 검산")
            except Exception:
                results.append("재시도 대기")
    state["ledger"] = " · ".join(results) or "대기"


def worker(app):
    next_sync = 0
    next_prices = 0
    while True:
        sleep(30)
        if not gate.acquire(False):
            continue
        try:
            if not last or monotonic() - last >= 600:
                collect(app)
            if monotonic() >= next_sync:
                reconcile(app)
                next_sync = monotonic() + 3600
            if monotonic() >= next_prices:
                import market_history, kis_history
                next_prices = monotonic() + 21600
                try:
                    kis_history.update(app, recent=True)
                    market_history.backfill(app, recent=True)
                    market_history.action_checks(app, recent=True)
                except Exception:
                    state["prices"]="과거 시세 갱신 대기"
        except Exception:
            state["history"] = "예약 조회 실패"
            sleep_after = 300
        else:
            sleep_after = 0
        finally:
            gate.release()
        sleep(sleep_after)


def dashboard(app, path, data):
    import monitor
    import performance
    with gate:
        if path == "/api/reconstruction":
            import reconstruction
            return reconstruction.build(app,data.get("profile"))
        if path == "/api/trade-performance":
            import trade_performance
            return trade_performance.report(app,data)
        if path == "/api/dividends":
            from datetime import datetime
            with closing(app.connect()) as profiles, closing(ledger.connect()) as db:
                ids={p[0] for p in profiles.execute("SELECT id FROM profiles WHERE authorized=1")}
                return performance.dividends(db,ids,str(datetime.now(daily.KST).date()))
        if path == "/api/market":
            return monitor.prices(app)
        if path == "/api/settings":
            return monitor.preferences(app.HOME,data)
        if path == "/api/flow":
            daily.attest(app.HOME,data)
        if path == "/api/portfolio":
            result = collect(app)
            try:
                result["comparisons"] = performance.period_marks(app.HOME, result)
                result["marks"] = result["comparisons"].pop("day")
            except (ValueError, KeyError, TypeError, ArithmeticError, OSError, sqlite3.Error):
                result["marks"] = None
            result["risk"] = monitor.exposure(result)
            result["risk"]["basket"] = monitor.look_through(result["risk"],monitor.preferences(app.HOME)["notes"])
            return result
        with closing(app.connect()) as db:
            groups = performance.scope_groups([dict(r) for r in db.execute(
                "SELECT id,owner_label,relation,broker FROM profiles")])
        rows = daily.history(app.HOME)
        return dict(history=rows, prices=daily.prices(app.HOME), charts=performance.chart_series(app.HOME, groups), attribution=performance.attribution(app.HOME), periods=performance.periods(rows),
                    settings=monitor.preferences(app.HOME), state=state.copy())
