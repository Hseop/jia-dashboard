"""Local-only API Connection Lab. No broker response or credential is logged or stored in SQLite."""
import json
import base64
import hashlib
import os
import re
import secrets
import sqlite3
import datetime as dt
from decimal import Decimal, localcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import manual_book
from lab import LabError, run_check, CHECKS, token_for, authorized_get, toss_transactions_for_cash, TOSS, kis_foreign_margin, kis_integrated_margin
from keychain import keychain as mac_keychain
from portfolio import manual_positions, add_manual_quotes, dec, number
from accounting import aggregate, amount, kis_snapshot, received_at, text, toss_snapshot, _summary, _equity_check, compare_broker_app
from lab import _toss, _kis

ROOT = Path(__file__).parent
HOME = Path(os.environ.get("JIA_LAB_HOME", Path.home() / "Library" / "Application Support" / "JIA Connection Lab"))
DB = HOME / "profiles.sqlite3"
PORT = int(os.environ.get("JIA_LAB_PORT", "8765"))


def trusted_host(value):
    try:
        parsed = urlparse("http://" + value)
        host, port = parsed.hostname, parsed.port
    except (TypeError, ValueError):
        return False
    if host in ("127.0.0.1", "localhost", "::1"):
        return port == PORT
    return bool(host and host.endswith(".ts.net") and host == os.getenv("JIA_TAILSCALE_HOST") and port in (None, 443))


def connect():
    HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(HOME, 0o700)
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE IF NOT EXISTS profiles (id TEXT PRIMARY KEY, label TEXT NOT NULL, broker TEXT NOT NULL, relation TEXT NOT NULL, authorized INTEGER NOT NULL, environment TEXT NOT NULL)")
    columns = {row[1] for row in db.execute("PRAGMA table_info(profiles)")}
    if "mode" not in columns:
        db.execute("ALTER TABLE profiles ADD COLUMN mode TEXT NOT NULL DEFAULT 'api'")
    if "account_type" not in columns:
        db.execute("ALTER TABLE profiles ADD COLUMN account_type TEXT NOT NULL DEFAULT ''")
    if "owner_label" not in columns:
        db.execute("ALTER TABLE profiles ADD COLUMN owner_label TEXT NOT NULL DEFAULT ''")
    db.execute("CREATE TABLE IF NOT EXISTS manual_journal (id TEXT PRIMARY KEY, profile_id TEXT NOT NULL REFERENCES profiles(id), payload TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS manual_trades (id TEXT PRIMARY KEY, profile_id TEXT NOT NULL REFERENCES profiles(id), trade_date TEXT NOT NULL, symbol TEXT NOT NULL, side TEXT NOT NULL CHECK(side IN ('BUY','SELL')), quantity TEXT NOT NULL, price TEXT NOT NULL, fee TEXT NOT NULL, currency TEXT NOT NULL CHECK(currency IN ('KRW','USD')))")
    db.execute("CREATE INDEX IF NOT EXISTS manual_trades_profile_date ON manual_trades(profile_id,trade_date)")
    db.execute("CREATE TABLE IF NOT EXISTS account_snapshots (profile_id TEXT PRIMARY KEY REFERENCES profiles(id), as_of TEXT NOT NULL, data_json TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS manual_cash (profile_id TEXT NOT NULL REFERENCES profiles(id), currency TEXT NOT NULL CHECK(currency IN ('KRW','USD')), amount TEXT NOT NULL, as_of TEXT NOT NULL, PRIMARY KEY(profile_id,currency))")
    db.execute("CREATE TABLE IF NOT EXISTS manual_holdings (profile_id TEXT NOT NULL REFERENCES profiles(id), symbol TEXT NOT NULL, currency TEXT NOT NULL CHECK(currency IN ('KRW','USD')), quantity TEXT NOT NULL, average_price TEXT NOT NULL, as_of TEXT NOT NULL, PRIMARY KEY(profile_id,symbol,currency))")
    db.execute("""CREATE TABLE IF NOT EXISTS esop_lots (
        profile_id TEXT, symbol TEXT, deposited TEXT, maturity TEXT,
        quantity INTEGER, restricted INTEGER, unit_cost INTEGER, taxable INTEGER,
        PRIMARY KEY(profile_id,symbol,deposited))""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS clear_esop AFTER DELETE ON manual_holdings
        WHEN OLD.currency='KRW' BEGIN
        DELETE FROM esop_lots WHERE profile_id=OLD.profile_id AND symbol=OLD.symbol; END""")
    db.execute("CREATE TABLE IF NOT EXISTS manual_confirmed (profile_id TEXT PRIMARY KEY REFERENCES profiles(id), as_of TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS broker_app_checks (profile_id TEXT NOT NULL REFERENCES profiles(id), metric TEXT NOT NULL CHECK(metric IN ('securities','account_total')), currency TEXT NOT NULL CHECK(currency IN ('KRW','USD')), amount TEXT NOT NULL, as_of TEXT NOT NULL, PRIMARY KEY(profile_id,metric,currency))")
    db.commit()
    os.chmod(DB, 0o600)
    return db


def keychain(action, profile_id, field, value=None):
    if field not in ("key", "secret", "account"):
        raise ValueError("invalid field")
    try:
        return mac_keychain(action, profile_id + ":" + field, value)
    except (OSError, RuntimeError):
        raise LabError("Mac Keychain 저장/조회 실패")


def all_profiles():
    with connect() as db:
        rows = [dict(row) for row in db.execute("SELECT * FROM profiles ORDER BY label")]
        latest = {row["profile_id"]: row["as_of"] for row in db.execute("SELECT profile_id,as_of FROM account_snapshots")}
    for row in rows:
        try: account = keychain("get", row["id"], "account")
        except LabError: account = ""
        row["account_masked"] = "••••" + account[-4:] if account else "미입력/자동 선택"
        row["last_checked_at"] = latest.get(row["id"])
        if row["broker"] == "esop" and not account: row["account_masked"] = "번호 없음"
        if row["mode"] == "manual": row["connection_state"] = "수동 입력"
        elif not row["authorized"]: row["connection_state"] = "명의자 권한 확인 대기"
        else:
            try: ready = bool(keychain("get", row["id"], "key") and keychain("get", row["id"], "secret"))
            except LabError: ready = False
            row["connection_state"] = "API 키 입력 대기" if not ready else "계좌번호 입력 대기" if row["broker"] == "kis" and not account else "최근 잔고 있음" if row["last_checked_at"] else "실조회 대기"
    return rows


def add_profile(data):
    label = str(data.get("label", "")).strip()
    owner_label = str(data.get("owner_label", "")).strip()
    selected_broker = data.get("broker")
    broker = "toss" if selected_broker == "toss_ria" else selected_broker
    mode = "manual" if selected_broker in ("toss_ria", "samsung", "esop") else "api"
    account_type = "RIA" if selected_broker == "toss_ria" else ""
    relation = data.get("relation")
    environment = data.get("environment", "real")
    if not label or len(label) > 50 or len(owner_label) > 50 or broker not in ("toss", "kis", "samsung", "esop") or relation not in ("self", "family") or relation == "family" and not owner_label:
        raise LabError("프로필 이름, 증권사, 명의자 구분을 확인하세요")
    if environment not in (("real", "paper") if broker == "kis" else ("real",)):
        raise LabError("투자 환경이 올바르지 않습니다")
    authorized = bool(data.get("authorized")) if relation == "family" else True
    profile_id = secrets.token_hex(12)
    account = str(data.get("account", "")).strip()
    key = str(data.get("key", "")).strip()
    password = str(data.get("secret", "")).strip()
    if (key and not password) or (password and not key):
        raise LabError("API 키와 시크릿을 함께 입력하세요")
    if mode == "manual" and (key or password):
        raise LabError("수동 계좌에는 API 키를 입력하지 마세요")
    if mode == "manual" and broker != "esop" and not account:
        raise LabError("수동 계좌번호를 입력하세요")
    if broker == "kis" and account and not re.fullmatch(r"\d{8}-\d{2}", account):
        raise LabError("한국투자증권 계좌는 8자리-2자리로 입력하세요")
    if broker == "toss" and mode == "api" and account and not account.isdigit():
        raise LabError("토스증권 계좌에는 accountSeq 숫자를 입력하세요")
    if mode == "manual" and account and not re.fullmatch(r"[0-9-]{4,32}", account):
        raise LabError("수동 계좌번호는 숫자와 하이픈만 입력하세요")
    if account:
        for existing in all_profiles():
            if existing["broker"] != broker or existing["environment"] != environment or existing["mode"] != mode:
                continue
            if keychain("get", existing["id"], "account") != account:
                continue
            if mode == "manual" or key and keychain("get", existing["id"], "key") == key:
                raise LabError("같은 증권사 계좌가 이미 등록되어 있습니다")
    stored = []
    try:
        for field, value in (("account", account), ("key", key), ("secret", password)):
            if value:
                keychain("set", profile_id, field, value)
                stored.append(field)
        with connect() as db:
            if broker == "esop":
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM profiles WHERE broker='esop' AND label=?", (label,)).fetchone():
                    raise LabError("이미 등록된 우리사주 프로필입니다")
            db.execute("INSERT INTO profiles (id,label,broker,relation,authorized,environment,mode,account_type,owner_label) VALUES (?,?,?,?,?,?,?,?,?)", (profile_id, label, broker, relation, int(authorized), environment, mode, account_type, owner_label))
            db.commit()
    except Exception:
        for field in stored:
            try: keychain("delete", profile_id, field)
            except LabError: pass
        raise
    return {"id": profile_id, "label": label, "broker": broker, "mode": mode, "state": "saved_local"}


def update_profile(data):
    profile_id = str(data.get("id", ""))
    with connect() as db:
        row = db.execute("SELECT * FROM profiles WHERE id=?", (profile_id,)).fetchone()
    if not row: raise LabError("프로필을 찾을 수 없습니다")
    profile = dict(row)
    label = str(data.get("label", "")).strip()
    owner = str(data.get("owner_label", "")).strip()
    relation = data.get("relation")
    if not label or len(label) > 50 or len(owner) > 50 or relation not in ("self", "family") or relation == "family" and not owner:
        raise LabError("이름과 명의자 표시 이름을 확인하세요")
    authorized = bool(data.get("authorized")) if relation == "family" else True
    new_account = str(data.get("account", "")).strip()
    new_key = str(data.get("key", "")).strip()
    new_secret = str(data.get("secret", "")).strip()
    if bool(new_key) != bool(new_secret): raise LabError("API 키와 시크릿을 함께 입력하세요")
    if profile["mode"] == "manual" and (new_key or new_secret): raise LabError("수동 계좌에는 API 키를 입력할 수 없습니다")
    if new_account:
        if profile["broker"] == "kis" and not re.fullmatch(r"\d{8}-\d{2}", new_account): raise LabError("한투 계좌번호 형식 오류")
        if profile["broker"] == "toss" and profile["mode"] == "api" and not new_account.isdigit(): raise LabError("토스 accountSeq 형식 오류")
        if profile["mode"] == "manual" and not re.fullmatch(r"[0-9-]{4,32}", new_account): raise LabError("수동 계좌번호 형식 오류")
    old = {field: keychain("get", profile_id, field) for field in ("account", "key", "secret")}
    changed_identity = bool((new_account and new_account != old["account"]) or (new_key and new_key != old["key"]) or (new_secret and new_secret != old["secret"]))
    if new_account and new_account != old["account"]:
        for existing in all_profiles():
            if existing["id"] == profile_id or existing["broker"] != profile["broker"] or existing["environment"] != profile["environment"]: continue
            if keychain("get", existing["id"], "account") == new_account:
                raise LabError("같은 증권사 계좌가 이미 등록되어 있습니다")
    if new_account and new_account != old["account"] and profile["mode"] == "api":
        with connect() as db:
            if db.execute("SELECT 1 FROM manual_journal WHERE profile_id=? LIMIT 1", (profile_id,)).fetchone():
                raise LabError("수동 거래가 있는 계좌의 번호 변경은 새 계좌로 등록하세요")
    if changed_identity and profile["mode"] == "manual":
        with connect() as db:
            if any(db.execute("SELECT 1 FROM " + table + " WHERE profile_id=? LIMIT 1", (profile_id,)).fetchone() for table in ("manual_journal", "manual_trades", "manual_holdings", "manual_cash")):
                raise LabError("잔고가 있는 수동 계좌의 번호 변경은 새 계좌로 등록하세요")
    if changed_identity:
        from ledger_web import guard_identity
        guard_identity(profile_id)
    updates = {field: value for field, value in (("account", new_account), ("key", new_key), ("secret", new_secret)) if value}
    try:
        for field, value in updates.items(): keychain("set", profile_id, field, value)
        with connect() as db:
            db.execute("UPDATE profiles SET label=?,owner_label=?,relation=?,authorized=? WHERE id=?", (label, owner, relation, int(authorized), profile_id))
            if changed_identity:
                db.execute("DELETE FROM account_snapshots WHERE profile_id=?", (profile_id,))
                db.execute("DELETE FROM broker_app_checks WHERE profile_id=?", (profile_id,))
                if profile["broker"] == "toss": db.execute("DELETE FROM manual_cash WHERE profile_id=?", (profile_id,))
            db.commit()
    except Exception:
        for field in updates:
            try:
                if old[field]: keychain("set", profile_id, field, old[field])
                else: keychain("delete", profile_id, field)
            except LabError: pass
        raise
    return {"state": "saved_local"}


def delete_profile(data):
    profile_id = str(data.get("id", ""))
    with connect() as db:
        row = db.execute("SELECT label FROM profiles WHERE id=?", (profile_id,)).fetchone()
    if not row: raise LabError("프로필을 찾을 수 없습니다")
    if data.get("confirm_label") != row["label"]: raise LabError("삭제 확인 이름이 일치하지 않습니다")
    for field in ("key", "secret", "account"): keychain("delete", profile_id, field)
    with connect() as db:
        for table in ("manual_journal", "manual_trades", "manual_holdings", "manual_cash", "manual_confirmed", "broker_app_checks", "account_snapshots"):
            db.execute("DELETE FROM " + table + " WHERE profile_id=?", (profile_id,))
        db.execute("DELETE FROM profiles WHERE id=?", (profile_id,))
        db.commit()
    from ledger import purge_profile
    purge_profile(profile_id)
    import daily
    daily.purge(HOME, profile_id)
    return {"state": "deleted_local"}


def check_profile(data):
    profile_id = str(data.get("id", ""))
    with connect() as db:
        row = db.execute("SELECT * FROM profiles WHERE id=?", (profile_id,)).fetchone()
    if not row: raise LabError("프로필을 찾을 수 없습니다")
    profile = dict(row)
    if profile["mode"] == "manual":
        return {"state": "manual_only", "message": "수동 등록 계좌입니다. 공식 API 호출은 하지 않았습니다."}
    if profile["relation"] == "family" and not profile["authorized"]:
        raise LabError("가족 명의자의 직접 발급 및 약관상 공유/위임 허용 확인이 필요합니다")
    secret = {field: keychain("get", profile_id, field) for field in ("key", "secret", "account")}
    return run_check(profile, secret, str(data.get("check", "")), str(data.get("symbol", "")), int(data.get("pages", 1)))


def toss_accounts(profile_id):
    with connect() as db:
        row = db.execute("SELECT * FROM profiles WHERE id=?", (profile_id,)).fetchone()
    if not row or row["broker"] != "toss" or row["mode"] != "api": raise LabError("토스증권 API 프로필을 선택하세요")
    if row["relation"] == "family" and not row["authorized"]:
        raise LabError("가족 명의자의 허용 확인이 필요합니다")
    key = keychain("get", profile_id, "key")
    secret = keychain("get", profile_id, "secret")
    if not key or not secret: raise LabError("API 키와 시크릿이 필요합니다")
    token = token_for("toss", "real", key, secret)["access_token"]
    _, _, response = authorized_get("toss", "real", key, secret, TOSS, "/api/v1/accounts", {"Authorization": "Bearer " + token})
    result = response.get("result", [])
    if not isinstance(result, list): raise LabError("계좌 목록 응답 형식 오류")
    accounts = []
    for item in result:
        if not isinstance(item, dict): continue
        seq = item.get("accountSeq")
        if not isinstance(seq, int): continue
        number = str(item.get("accountNo", ""))
        accounts.append({"accountSeq": seq, "accountNoMasked": "••••" + number[-4:] if number else "번호 없음", "accountType": str(item.get("accountType", ""))})
    return accounts


def select_toss_account(data):
    profile_id = str(data.get("id", ""))
    selected = str(data.get("accountSeq", ""))
    if not selected.isdigit(): raise LabError("계좌 식별값 형식 오류")
    accounts = toss_accounts(profile_id)
    if selected not in {str(item["accountSeq"]) for item in accounts}:
        raise LabError("API 계좌 목록에 없는 식별값입니다")
    if selected != keychain("get", profile_id, "account"):
        from ledger_web import guard_identity
        guard_identity(profile_id)
    keychain("set", profile_id, "account", selected)
    return {"state": "saved_local", "message": "선택한 계좌 식별값을 Keychain에 저장했습니다"}


def all_trades():
    with connect() as db:
        return [dict(row) for row in db.execute("SELECT rowid AS sequence, * FROM manual_trades ORDER BY trade_date DESC, rowid DESC")]


def _nonnegative_amount(value):
    raw = str(value).strip()
    if not re.fullmatch(r"\d{1,18}(?:\.\d{1,8})?", raw):
        raise LabError("금액은 0 이상의 숫자로 입력하세요")
    return text(amount(raw))


def _client_as_of(value):
    try:
        parsed = dt.datetime.fromisoformat(str(value))
        if parsed.tzinfo is None: parsed = parsed.astimezone()
        parsed = parsed.astimezone(dt.timezone.utc)
    except (TypeError, ValueError, OverflowError):
        raise LabError("기준 시각을 확인하세요") from None
    if parsed > dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=1):
        raise LabError("미래 기준 시각은 입력할 수 없습니다")
    return parsed.isoformat(timespec="seconds")


def recent_manual_input(value, hours=24):
    try:
        at = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return at.tzinfo is not None and dt.timedelta(0) <= dt.datetime.now(dt.timezone.utc) - at <= dt.timedelta(hours=hours)
    except (TypeError, ValueError, OverflowError):
        return False


def save_manual_cash(data):
    profile_id = str(data.get("profile_id", ""))
    currency = data.get("currency")
    if currency not in ("KRW", "USD"): raise LabError("통화 오류")
    value = _nonnegative_amount(data.get("amount", ""))
    at = _client_as_of(data.get("as_of"))
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        profile = db.execute("SELECT mode,broker FROM profiles WHERE id=?", (profile_id,)).fetchone()
        if not profile or not (profile["mode"] == "manual" or profile["mode"] == "api" and profile["broker"] == "toss"):
            raise LabError("수동 계좌 또는 토스 API 계좌만 예수금을 직접 입력할 수 있습니다")
        db.execute("INSERT INTO manual_cash VALUES (?,?,?,?) ON CONFLICT(profile_id,currency) DO UPDATE SET amount=excluded.amount,as_of=excluded.as_of", (profile_id, currency, value, at))
        if profile["mode"] == "manual": db.execute("DELETE FROM manual_confirmed WHERE profile_id=?", (profile_id,))
        manual_book.balances(db, profile_id)
        db.commit()
    return {"state": "saved_local"}


def esop_lots(raw, at):
    rows = []
    dates = set()
    cutoff = dt.datetime.fromisoformat(at).astimezone(dt.timezone(dt.timedelta(hours=9))).date()
    try:
        for line in raw.strip().splitlines():
            day, maturity, *numbers = [v.strip() for v in line.split(",")]
            if not dt.date.fromisoformat(day) <= cutoff or dt.date.fromisoformat(maturity) < dt.date.fromisoformat(day) or day in dates:
                raise ValueError
            if not all(re.fullmatch(r"[0-9]{1,9}", n) for n in numbers):
                raise ValueError
            qty, restricted, cost, taxable = map(int, numbers)
            if not qty or max(restricted,taxable)>qty:
                raise ValueError
            dates.add(day)
            rows.append((day,maturity,qty,restricted,cost,taxable))
        if sum(q*c for _,_,q,_,c,_ in rows) >= 10**18:
            raise ValueError
    except ValueError:
        raise LabError("우리사주 예탁일 중복, 날짜와 수량·단가를 확인하세요") from None
    return rows


def save_manual_holding(data):
    profile_id = str(data.get("profile_id", ""))
    symbol = str(data.get("symbol", "")).strip().upper()
    currency = data.get("currency")
    if not re.fullmatch(r"[A-Z0-9.\-]{1,16}", symbol) or currency not in ("KRW", "USD"):
        raise LabError("종목코드·통화를 확인하세요")
    at = _client_as_of(data.get("as_of"))
    lots = esop_lots(data.get("lots",""),at)
    if lots:
        count = sum(row[2] for row in lots)
        cost = sum(row[2]*row[4] for row in lots)
        quantity = str(count)
        average_price = text(round(Decimal(cost)/count,8))
    else:
        quantity = _nonnegative_amount(data.get("quantity", ""))
        if amount(quantity) <= 0: raise LabError("수량은 0보다 커야 합니다")
        average_price = _nonnegative_amount(data.get("average_price", ""))
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        profile = db.execute("SELECT mode,broker FROM profiles WHERE id=?", (profile_id,)).fetchone()
        if not profile or profile["mode"] != "manual": raise LabError("수동 계좌만 보유종목을 직접 입력할 수 있습니다")
        if db.execute("SELECT 1 FROM manual_trades WHERE profile_id=? LIMIT 1", (profile_id,)).fetchone():
            raise LabError("이 계좌는 매매내역 방식입니다. 직접 잔고와 혼합할 수 없습니다")
        if lots:
            if profile["broker"] != "esop" or currency != "KRW":
                raise LabError("우리사주 원화 계좌에만 예탁 내역을 등록할 수 있습니다")
            db.execute("DELETE FROM esop_lots WHERE profile_id=? AND symbol=?", (profile_id,symbol))
            db.executemany("INSERT INTO esop_lots VALUES(?,?,?,?,?,?,?,?)",
                           [(profile_id,symbol,*row) for row in lots])
        elif currency == "KRW":
            old = db.execute("SELECT quantity,average_price FROM manual_holdings WHERE profile_id=? AND symbol=? AND currency=?", (profile_id,symbol,currency)).fetchone()
            if old and (amount(old[0]),amount(old[1])) != (amount(quantity),amount(average_price)):
                if db.execute("SELECT 1 FROM esop_lots WHERE profile_id=? AND symbol=?", (profile_id,symbol)).fetchone():
                    raise LabError("예탁 내역과 다른 수량·단가입니다. 예탁 내역을 먼저 갱신하세요")
        db.execute("INSERT INTO manual_holdings VALUES (?,?,?,?,?,?) ON CONFLICT(profile_id,symbol,currency) DO UPDATE SET quantity=excluded.quantity,average_price=excluded.average_price,as_of=excluded.as_of",
                   (profile_id, symbol, currency, quantity, average_price, at))
        db.execute("DELETE FROM manual_confirmed WHERE profile_id=?", (profile_id,))
        manual_book.balances(db, profile_id)
        db.commit()
    return {"state": "saved_local"}


def delete_manual_holding(data):
    profile_id = str(data.get("profile_id", ""))
    symbol = str(data.get("symbol", "")).strip().upper()
    currency = data.get("currency")
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM manual_holdings WHERE profile_id=? AND symbol=? AND currency=?", (profile_id, symbol, currency)).fetchone():
            raise LabError("수동 보유종목을 찾을 수 없습니다")
        db.execute("DELETE FROM manual_holdings WHERE profile_id=? AND symbol=? AND currency=?", (profile_id, symbol, currency))
        db.execute("DELETE FROM manual_confirmed WHERE profile_id=?", (profile_id,))
        manual_book.balances(db, profile_id)
        db.commit()
    return {"state": "deleted_local"}


def confirm_manual_account(data):
    profile_id = str(data.get("profile_id", ""))
    with connect() as db:
        profile = db.execute("SELECT mode FROM profiles WHERE id=?", (profile_id,)).fetchone()
        if not profile or profile["mode"] != "manual": raise LabError("수동 계좌를 선택하세요")
        cash = {row[0] for row in db.execute("SELECT currency FROM manual_cash WHERE profile_id=?", (profile_id,))}
        if cash != {"KRW", "USD"}: raise LabError("KRW와 USD 예수금을 각각 확인해 입력하세요. 없는 통화는 0을 입력하세요")
        db.execute("INSERT INTO manual_confirmed VALUES (?,?) ON CONFLICT(profile_id) DO UPDATE SET as_of=excluded.as_of", (profile_id, received_at()))
        db.commit()
    return {"state": "confirmed_local"}


def all_manual_holdings():
    with connect() as db:
        holdings = [dict(row) for row in db.execute("SELECT * FROM manual_holdings ORDER BY profile_id,currency,symbol")]
        lots = {}
        for lot in db.execute("SELECT * FROM esop_lots ORDER BY deposited"):
            lots.setdefault((lot["profile_id"],lot["symbol"],"KRW"),[]).append(dict(lot))
        for row in holdings:
            row["lots"] = lots.get((row["profile_id"],row["symbol"],row["currency"]),[])
        confirmed = {row["profile_id"]: row["as_of"] for row in db.execute("SELECT * FROM manual_confirmed")}
    return {"holdings": holdings, "confirmed": confirmed}


def toss_cash_activity(pages, currency, cash_as_of):
    """A manual cash figure is usable only if the latest broker activity does not supersede it."""
    if currency not in ("KRW", "USD") or not isinstance(pages, list) or not pages:
        raise ValueError("Toss transactions pages missing")
    at = dt.datetime.fromisoformat(cash_as_of)
    if at.tzinfo is None: raise ValueError("manual cash time is timezone-naive")
    changes_cash = {"BUY", "SELL", "DEPOSIT", "WITHDRAWAL", "EXCHANGE_IN", "EXCHANGE_OUT", "DIVIDEND", "INTEREST", "FEE"}
    boundary = False
    for page in pages:
        result = page.get("result") if isinstance(page, dict) else None
        if not isinstance(result, dict) or not isinstance(result.get("transactions"), list) or not isinstance(result.get("hasNext"), bool):
            raise ValueError("Toss transactions page incomplete")
        for item in result["transactions"]:
            if not isinstance(item, dict): raise ValueError("Toss transaction is not an object")
            kind = item.get("transactionType")
            if kind in ("SECURITIES_TRANSFER_IN", "SECURITIES_TRANSFER_OUT"): continue
            if kind not in changes_cash: return "unverified"
            item_currency = item.get("currency")
            if item_currency not in ("KRW", "USD"): return "unverified"
            settled = item.get("settled")
            if not isinstance(settled, bool): return "unverified"
            try:
                dt.date.fromisoformat(item["settlementDate"])
            except (KeyError, TypeError, ValueError):
                return "unverified"
            if settled is False:
                if item_currency == currency: return "unsettled"
                continue
            try:
                when = dt.datetime.fromisoformat(str(item["transactionTime"]).replace("Z", "+00:00"))
                if when.tzinfo is None: return "unverified"
            except (KeyError, TypeError, ValueError):
                return "unverified"
            if when <= at: boundary = True
            if item_currency != currency: continue
            if when > at: return "newer_activity"
    last = pages[-1]["result"]
    return "current" if not last["hasNext"] or boundary else "unverified"


def save_broker_app_check(data):
    profile_id = str(data.get("profile_id", ""))
    metric = data.get("metric")
    currency = data.get("currency")
    if metric not in ("securities", "account_total") or currency not in ("KRW", "USD"):
        raise LabError("대조 항목 오류")
    value = _nonnegative_amount(data.get("amount", ""))
    at = _client_as_of(data.get("as_of"))
    with connect() as db:
        if not db.execute("SELECT 1 FROM profiles WHERE id=?", (profile_id,)).fetchone():
            raise LabError("계좌를 찾을 수 없습니다")
        db.execute("INSERT INTO broker_app_checks VALUES (?,?,?,?,?) ON CONFLICT(profile_id,metric,currency) DO UPDATE SET amount=excluded.amount,as_of=excluded.as_of", (profile_id, metric, currency, value, at))
        db.commit()
    return {"state": "saved_local"}


def journal(data):
    """Only new, eligible journal entries affect balances. Validate before commit."""
    action = data.get("action")
    pid = data.get("profile", "")
    with connect() as db:
        if action == "list":
            from performance import selected_profiles
            profiles = [dict(r) for r in db.execute("SELECT * FROM profiles WHERE authorized=1")]
            ids = {p["id"] for p in selected_profiles(profiles, pid)}
            return {"rows": [dict(json.loads(payload), profile=owner, journal_id=key)
                             for owner, key, payload in db.execute("SELECT profile_id,id,payload FROM manual_journal ORDER BY rowid DESC")
                             if owner in ids]}
        db.execute("BEGIN IMMEDIATE")
        profile = db.execute("SELECT * FROM profiles WHERE id=? AND authorized=1", (pid,)).fetchone()
        if not profile:
            raise LabError("권한이 있는 계좌를 선택하세요")
        key = data.get("journal_id")
        applied = manual_book.enabled(profile)
        if key:
            old = db.execute("SELECT payload FROM manual_journal WHERE id=? AND profile_id=?", (key,pid)).fetchone()
            if not old:
                raise LabError("거래를 다시 조회하세요")
            applied = applied and bool(json.loads(old[0]).get("applied"))
        if action == "delete" and key:
            db.execute("DELETE FROM manual_journal WHERE id=? AND profile_id=?", (key,pid))
            if applied:
                manual_book.balances(db, pid)
            return {"deleted": True, "applied": applied}
        if applied and db.execute("SELECT 1 FROM manual_trades WHERE profile_id=?", (pid,)).fetchone():
            raise LabError("기존 매매내역 방식의 계좌입니다. 직접 잔고와 혼합할 수 없습니다.")
        if action != "save":
            raise LabError("거래 작업을 확인하세요")
        kind = data["kind"]
        unit = data["currency"]
        trade = dt.date.fromisoformat(data["trade"])
        settlement = dt.date.fromisoformat(data["settlement"]) if data.get("settlement") else None
        kst = dt.timezone(dt.timedelta(hours=9))
        if trade > dt.datetime.now(kst).date() or settlement and settlement < trade:
            raise LabError("거래일과 결제일을 확인하세요")
        symbol = data.get("symbol","").strip().upper()
        stock = kind in ("BUY","SELL")
        if not stock and kind not in ("DIVIDEND","DEPOSIT","WITHDRAWAL","FEE","TAX","INTEREST","EXCHANGE_IN","EXCHANGE_OUT","TRANSFER_IN","TRANSFER_OUT"):
            raise LabError("거래 유형을 확인하세요")
        if unit not in ("KRW","USD") or ((stock or symbol) and not re.fullmatch(r"[A-Z0-9.\-]{1,16}",symbol)):
            raise LabError("통화와 종목을 확인하세요")
        def numeric(field):
            value = str(data.get(field,""))
            if not re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,8})?",value):
                raise LabError("금액과 수량은 소수점 8자리 이내로 입력하세요")
            return Decimal(value)
        row = dict(kind=kind,currency=unit,trade=str(trade),settlement=str(settlement) if settlement else None,symbol=symbol)
        if stock:
            qty, price, fee = map(numeric, ("quantity","price","fee"))
            if min(qty,price)<=0:
                raise LabError("수량과 단가는 양수여야 합니다")
            row.update(quantity=text(qty),price=text(price),fee=text(fee))
            with localcontext() as ctx:
                ctx.prec = 60
                net = qty*price*(-1 if kind=="BUY" else 1)-fee
        else:
            net = numeric("amount")
            if net<=0:
                raise LabError("금액은 양수로 입력하세요")
            if kind in ("WITHDRAWAL","FEE","TAX","EXCHANGE_OUT","TRANSFER_OUT"):
                net = -net
        if applied:
            prior = manual_book.entries(db, pid)
            if prior:
                start = prior[0]["start"]
            else:
                stamps = db.execute("SELECT as_of FROM manual_holdings WHERE profile_id=? UNION ALL "
                                    "SELECT as_of FROM manual_cash WHERE profile_id=?", (pid, pid))
                start = max((dt.datetime.fromisoformat(r[0]).astimezone(kst).date().isoformat()
                             for r in stamps), default="")
            if str(trade) < start:
                raise LabError("시작 잔고 이전의 거래는 반영할 수 없습니다. 기준일 " + start)
            row.update(applied=True, start=start, updated_at=received_at())
        row["amount"] = text(net)
        payload = json.dumps(row,sort_keys=True)
        if key:
            db.execute("UPDATE manual_journal SET payload=? WHERE id=? AND profile_id=?", (payload,key,pid))
        else:
            key = secrets.token_hex(12)
            db.execute("INSERT INTO manual_journal VALUES(?,?,?)", (key,pid,payload))
        if applied:
            manual_book.balances(db, pid)
        return {"journal_id":key, "applied":applied}


def add_trade(data):
    profile_id = str(data.get("profile_id", ""))
    with connect() as db:
        row = db.execute("SELECT mode FROM profiles WHERE id=?", (profile_id,)).fetchone()
    if not row or row["mode"] != "manual": raise LabError("수동 등록 계좌만 매매내역을 입력할 수 있습니다")
    date = str(data.get("trade_date", ""))
    try: parsed = dt.date.fromisoformat(date)
    except ValueError: raise LabError("매매일자를 확인하세요") from None
    if parsed > dt.date.today(): raise LabError("미래 매매일자는 입력할 수 없습니다")
    symbol = str(data.get("symbol", "")).strip().upper()
    side = data.get("side")
    currency = data.get("currency")
    if not re.fullmatch(r"[A-Z0-9.\-]{1,16}", symbol) or side not in ("BUY", "SELL") or currency not in ("KRW", "USD"):
        raise LabError("종목코드·매매 구분·통화를 확인하세요")
    values = {}
    for field in ("quantity", "price", "fee"):
        raw = str(data.get(field, "0"))
        if not re.fullmatch(r"\d{1,18}(?:\.\d{1,8})?", raw): raise LabError("수량·가격·수수료 형식을 확인하세요")
        values[field] = dec(raw)
    if values["quantity"] <= 0: raise LabError("수량은 0보다 커야 합니다")
    record = {"id": secrets.token_hex(12), "profile_id": profile_id, "trade_date": date,
              "symbol": symbol, "side": side, "currency": currency,
              **{field: number(value) for field, value in values.items()}}
    with connect() as db:
        if manual_book.entries(db, profile_id) or db.execute("SELECT 1 FROM manual_holdings WHERE profile_id=? LIMIT 1", (profile_id,)).fetchone():
            raise LabError("이 계좌는 직접 잔고 방식입니다. 매매내역과 혼합할 수 없습니다")
        db.execute("INSERT INTO manual_trades VALUES (?,?,?,?,?,?,?,?,?)",
                   tuple(record[field] for field in ("id", "profile_id", "trade_date", "symbol", "side", "quantity", "price", "fee", "currency")))
        # Check the full timeline, including later sales after a backdated insertion.
        timeline = [dict(row) for row in db.execute("SELECT rowid AS sequence, * FROM manual_trades WHERE profile_id=?", (profile_id,))]
        manual_positions(timeline)
        db.execute("DELETE FROM manual_confirmed WHERE profile_id=?", (profile_id,))
        db.commit()
    return {"state": "saved_local", "id": record["id"]}


def delete_trade(data):
    trade_id = str(data.get("id", ""))
    with connect() as db:
        row = db.execute("SELECT profile_id FROM manual_trades WHERE id=?", (trade_id,)).fetchone()
        if not row: raise LabError("매매내역을 찾을 수 없습니다")
        db.execute("DELETE FROM manual_trades WHERE id=?", (trade_id,))
        timeline = [dict(item) for item in db.execute("SELECT rowid AS sequence, * FROM manual_trades WHERE profile_id=?", (row["profile_id"],))]
        manual_positions(timeline)
        db.execute("DELETE FROM manual_confirmed WHERE profile_id=?", (row["profile_id"],))
        db.commit()
    return {"state": "deleted_local"}


def portfolio_data():
    profiles = all_profiles()
    trades = all_trades()
    errors = []
    secrets_by_id = {}
    snapshots = []
    toss_profile = None
    for profile in profiles:
        if profile["mode"] != "api": continue
        if not profile["authorized"]:
            errors.append({"profile_id": profile["id"], "message": "명의자 권한 확인 대기"})
            continue
        try:
            credentials = {field: keychain("get", profile["id"], field) for field in ("key", "secret", "account")}
            secrets_by_id[profile["id"]] = credentials
            if not credentials["key"] or not credentials["secret"]:
                raise LabError("API 키 미입력")
            at = received_at()
            if profile["broker"] == "toss":
                toss_profile = profile
                raw = _toss(profile, credentials, "holdings", "", 1)[0][0]
                try:
                    power = _toss(profile, credentials, "cash", "", 1)[0][0]
                except LabError:
                    power = None
                snap = toss_snapshot(profile["id"], raw, power, at)
            else:
                raw = _kis(profile, credentials, "holdings", "", 20)[0][0]
                try:
                    margin = kis_foreign_margin(profile, credentials)
                except LabError:
                    margin = None
                    errors.append({"profile_id": profile["id"], "message": "USD 예수금·환율 미조회"})
                snap = kis_snapshot(profile["id"], raw, margin, at)
                if all(snap["cash"][c].get("amount") is not None and snap["securities"][c]["observed"] is not None for c in ("KRW", "USD")):
                    snap["status"] = "calculated"
                try:
                    margin_fx = kis_integrated_margin(profile, credentials)["output"].get("usd_frst_bltn_exrt")
                    parsed_fx = amount(margin_fx)
                    if parsed_fx is not None and parsed_fx > 0:
                        snap["fx"] = {"rate": text(parsed_fx), "source": "intgr-margin.output.usd_frst_bltn_exrt", "as_of": received_at()}
                except LabError:
                    pass
            with connect() as db:
                db.execute("INSERT INTO account_snapshots (profile_id,as_of,data_json) VALUES (?,?,?) ON CONFLICT(profile_id) DO UPDATE SET as_of=excluded.as_of,data_json=excluded.data_json",
                           (profile["id"], at, json.dumps(snap, ensure_ascii=False)))
                db.commit()
            snapshots.append(snap)
        except (LabError, ValueError, KeyError, TypeError):
            errors.append({"profile_id": profile["id"], "message": "API 잔고 갱신 실패"})
            with connect() as db:
                old = db.execute("SELECT data_json FROM account_snapshots WHERE profile_id=?", (profile["id"],)).fetchone()
            if old:
                stale = json.loads(old["data_json"])
                stale["stale"] = True
                snapshots.append(stale)
            else:
                errors.append({"profile_id": profile["id"], "message": "이전 잔고도 없음"})
    positions = manual_positions(trades)
    with connect() as db:
        db.execute("BEGIN")
        holding_rows, cash_rows_all, traded = [], [], set()
        for profile in profiles:
            if profile["mode"] == "manual":
                holdings, cash = manual_book.balances(db, profile["id"])
                traded.update((profile["id"], r["currency"]) for r in manual_book.entries(db, profile["id"])
                              if r["kind"] in ("BUY", "SELL"))
                holding_rows.extend(holdings)
                cash_rows_all.extend(cash)
            elif profile["broker"] == "toss":
                cash_rows_all.extend(dict(r) for r in db.execute(
                    "SELECT * FROM manual_cash WHERE profile_id=?", (profile["id"],)))
        manual_confirmed = {row[0]: row[1] for row in db.execute("SELECT profile_id,as_of FROM manual_confirmed")}
    for row in holding_rows:
        positions.append({"profile_id": row["profile_id"], "symbol": row["symbol"], "currency": row["currency"],
                          "quantity": row["quantity"], "average_price": row["average_price"],
                          "cost": row["cost"], "market_value": None, "last_price": None,
                          "source": "manual", "input_as_of": row["as_of"]})
    cash_by_profile = {}
    for row in cash_rows_all:
        cash_by_profile.setdefault(row["profile_id"], {})[row["currency"]] = row
    for snap in snapshots:
        if snap["broker"] != "toss" or snap["source"] != "api": continue
        activity = None
        if cash_by_profile.get(snap["profile_id"]):
            try:
                cash_rows = cash_by_profile[snap["profile_id"]]
                activity = toss_transactions_for_cash(next(p for p in profiles if p["id"] == snap["profile_id"]),
                                                      secrets_by_id[snap["profile_id"]],
                                                      min(row["as_of"] for row in cash_rows.values()))
            except (LabError, KeyError, IndexError, ValueError):
                errors.append({"profile_id": snap["profile_id"], "message": "수동 예수금 이후 거래 확인 실패"})
        for currency, row in cash_by_profile.get(snap["profile_id"], {}).items():
            try:
                freshness = toss_cash_activity(activity, currency, row["as_of"]) if activity is not None else "unverified"
            except (ValueError, TypeError):
                freshness = "unverified"
            if freshness == "current":
                snap["cash"][currency] = {"amount": row["amount"], "status": "entered", "source": "manual_cash", "as_of": row["as_of"]}
            else:
                snap["cash"][currency] = {"amount": None, "reference_amount": row["amount"], "status": "needs_confirmation", "source": "manual_cash", "as_of": row["as_of"]}
                errors.append({"profile_id": snap["profile_id"], "message": currency + " 예수금 재확인 필요"})
        snap["missing"] = [entry for entry in snap["missing"] if not (entry in ("KRW cash", "USD cash") and snap["cash"][entry[:3]].get("amount") is not None)]
        for currency in ("KRW", "USD"):
            snap["account_reconciliation"][currency] = _equity_check(snap["securities"][currency]["observed"], snap["cash"][currency].get("amount"), None, currency)
        if all(snap["cash"][c].get("amount") is not None and snap["securities"][c]["observed"] is not None for c in ("KRW", "USD")):
            snap["status"] = "calculated"
            snap["missing"] = [entry for entry in snap["missing"] if entry != "account equity"]
            snap["missing"].append("broker account total")
    try:
        warning = add_manual_quotes(positions, profiles, secrets_by_id)
        if warning: errors.append({"profile_id": "", "message": warning})
    except (LabError, ValueError):
        errors.append({"profile_id": "", "message": "수동 종목 현재가 조회 실패"})
    for profile in profiles:
        if profile["mode"] != "manual": continue
        rows = [row for row in positions if row["profile_id"] == profile["id"]]
        at = received_at()
        # Samsung and ESOP quantities are standing instructions, independent of cash freshness.
        persistent = profile["broker"] in ("samsung", "esop")
        confirmation = manual_confirmed.get(profile["id"])
        confirmed = bool(confirmation and (persistent or recent_manual_input(confirmation)))
        stale_holdings = False
        for row in rows:
            row["as_of"] = at
            stamp = row.get("input_as_of") or ""
            if not persistent and ((confirmation and not confirmed) or
                                   ("T" in stamp and not recent_manual_input(stamp))):
                stale_holdings = True
                row["reference_market_value"] = row["market_value"]
                row["market_value"] = None
                row["balance_status"] = "needs_confirmation"
            row["unrealized_pl"] = text(amount(row["market_value"]) - amount(row["cost"])) if row.get("market_value") is not None else None
        cash_rows = cash_by_profile.get(profile["id"], {})
        fresh_cash = {c: c in cash_rows and cash_rows[c]["amount"] is not None and (persistent or recent_manual_input(cash_rows[c]["as_of"])) for c in ("KRW", "USD")}
        securities = {c: _summary(rows, c) if confirmed or (profile["id"], c) in traded or any(r["currency"] == c for r in rows) else
                      {"observed": None, "broker_reported": None, "difference": None, "status": "unverified"} for c in ("KRW", "USD")}
        snapshots.append({"profile_id": profile["id"], "broker": profile["broker"], "source": "manual", "as_of": at,
                          "positions": rows, "securities": securities,
                          "cash": {c: {"amount": cash_rows[c]["amount"] if fresh_cash[c] else None,
                                       "reference_amount": cash_rows[c]["amount"] if c in cash_rows and not fresh_cash[c] else None,
                                       "status": "entered" if fresh_cash[c] else "needs_confirmation" if cash_rows.get(c, {}).get("amount") is not None else "unavailable",
                                       "opening": cash_rows.get(c, {}).get("opening"), "change": cash_rows.get(c, {}).get("change"),
                                       "last_trade": cash_rows.get(c, {}).get("last_trade"),
                                       "source": "manual_cash", "as_of": cash_rows[c]["as_of"] if c in cash_rows else None} for c in ("KRW", "USD")},
                          "buying_power": {c: {"amount": None} for c in ("KRW", "USD")},
                          "broker_total": {"KRW": None, "USD": None},
                          "account_reconciliation": {c: _equity_check(None, None, None, c) for c in ("KRW", "USD")},
                          "missing": ([] if confirmed or (persistent and rows) else ["manual holdings completeness"]) +
                                     (["manual holdings refresh"] if stale_holdings else []) +
                                     [c + " cash" for c in ("KRW", "USD") if not fresh_cash[c]],
                          "status": "calculated" if confirmed and not stale_holdings and all(fresh_cash.values()) and all(securities[c]["observed"] is not None for c in ("KRW", "USD")) else "partial"})
    with connect() as db:
        app_checks = [dict(row) for row in db.execute("SELECT * FROM broker_app_checks")]
    for snap in snapshots:
        snap["app_checks"] = [compare_broker_app(snap, row["metric"], row["currency"], row["amount"], row["as_of"])
                              for row in app_checks if row["profile_id"] == snap["profile_id"]]
    fx = None
    fx_meta = None
    if toss_profile and toss_profile["id"] in secrets_by_id:
        try:
            response = _toss(toss_profile, secrets_by_id[toss_profile["id"]], "fx", "", 1)[0][0]
            rate = response.get("result", {})
            if rate.get("baseCurrency") == "USD" and rate.get("quoteCurrency") == "KRW":
                parsed = amount(rate.get("midRate"))
                expiry = rate.get("validUntil")
                try: valid_until = dt.datetime.fromisoformat(str(expiry).replace("Z", "+00:00"))
                except ValueError: valid_until = None
                if parsed is not None and parsed > 0 and valid_until is not None and valid_until.tzinfo is not None and valid_until >= dt.datetime.now(dt.timezone.utc):
                    fx = text(parsed)
                    fx_meta = {"source": "Toss reference midRate", "valid_from": rate.get("validFrom"),
                               "valid_until": expiry, "received_at": received_at(), "rate": fx}
                else:
                    errors.append({"profile_id": "", "message": "토스 참고 환율 만료 또는 형식 오류"})
        except (LabError, ValueError, AttributeError):
            errors.append({"profile_id": "", "message": "환율 미조회"})
    if fx is None:
        for snap in snapshots:
            candidate = snap.get("fx") or {}
            if not snap.get("stale") and amount(candidate.get("rate")) is not None:
                fx = candidate["rate"]
                fx_meta = candidate
                break
    current = [snap for snap in snapshots if not snap.get("stale")]
    totals = aggregate(current, fx)
    if len(snapshots) != len(profiles) or any(snap.get("stale") or snap["status"] not in ("calculated", "complete") for snap in snapshots) or errors:
        totals["status"] = "partial"
        totals["equity_krw"] = None
    elif totals["status"] == "complete":
        totals["status"] = "calculated"
    grouped = []
    from performance import scope_groups
    scopes = {p["id"]: [p["id"]] for p in profiles}
    scopes.update(scope_groups(profiles))
    for scope, ids in scopes.items():
        level, key = scope.split(":", 1) if ":" in scope else ("account", scope)
        members = [snap for snap in current if snap["profile_id"] in ids]
        value = aggregate(members, fx)
        value.pop("positions")
        if (len(members) != len(ids) or any(m["status"] not in ("calculated", "complete") for m in members)
                or any(e.get("profile_id") in ids for e in errors)):
            value["status"] = "partial"
            value["equity_krw"] = None
            value["observed_securities_krw"] = None
            # Missing stock valuations do not invalidate independently observed cash.
            # aggregate already requires a balance for every member in each currency.
            if len(members) != len(ids):
                value["cash"] = {"KRW": None, "USD": None}
            for field in ("securities", "equity", "unrealized_pl"):
                value[field] = {"KRW": None, "USD": None}
        elif value["status"] == "complete":
            value["status"] = "calculated"
        grouped.append(dict(level=level, key=key, scope=scope, profile_ids=ids, totals=value))
    return {"positions": [row | {"stale": bool(snap.get("stale"))} for snap in snapshots for row in snap["positions"]], "trades": trades, "totals": totals,
            "accounts": snapshots, "groups": grouped, "fx": fx_meta, "errors": errors, "as_of": received_at(),
            "note": "미확인 현금·미결제·수동 계좌를 0으로 취급하지 않습니다. 환산액은 참고 환율 기준이며 완전한 계좌 순자산과 다릅니다."}


def mock_check():
    return {"state": "mock_only", "endpoint": "모의 응답", "pages": 1, "fields": [
        {"field": "$.result.accountSeq", "type": "number", "unit": "식별자", "masked": "[가림]"},
        {"field": "$.result.holdings[0].quantity", "type": "string", "unit": "주/개 가능성: 공식 필드 설명 확인", "masked": "[가림]"}],
        "note": "네트워크 호출 없이 만든 예시입니다. 실제 연결 검증 결과가 아닙니다."}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # URLs, account data, and broker errors never enter server logs.

    def send_json(self, status, value):
        body = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; form-action 'self'; frame-ancestors 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not trusted_host(self.headers.get("Host", "")):
            self.send_json(403, {"error": "접속 주소가 올바르지 않습니다"})
            return
        if self.path == "/":
            body = (ROOT / "index.html").read_bytes()
            style = body.split(b"<style>", 1)[1].split(b"</style>", 1)[0]
            style_hash = base64.b64encode(hashlib.sha256(style).digest()).decode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'sha256-" + style_hash + "'; form-action 'self'; frame-ancestors 'none'")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/jia.svg":
            body = (ROOT / "jia.svg").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/app.js":
            body = (ROOT / "app.js").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/api/company":
            try:
                snapshot = json.loads((HOME / "company.local.json").read_text(encoding="utf-8"))
                rows = snapshot["rows"]
                if not isinstance(rows, list) or not all(isinstance(r, list) for r in rows):
                    raise ValueError
                self.send_json(200, {"rows": rows, "url": snapshot.get("url")})
            except FileNotFoundError:
                self.send_json(200, {"rows": []})
            except (ValueError, TypeError, KeyError, OSError):
                self.send_json(400, {"error": "기업분석 파일을 확인하세요"})
        elif self.path == "/api/profiles":
            self.send_json(200, {"profiles": all_profiles(), "checks": CHECKS})
        elif self.path == "/api/manual-trades":
            self.send_json(200, {"trades": all_trades()})
        elif self.path == "/api/manual-holdings":
            self.send_json(200, all_manual_holdings())
        else:
            self.send_json(404, {"error": "찾을 수 없습니다"})

    def do_POST(self):
        # Same-origin check also blocks drive-by requests from other local web pages.
        origin = self.headers.get("Origin", "")
        host = self.headers.get("Host", "")
        if not trusted_host(host) or not origin or urlparse(origin).netloc != host or urlparse(origin).scheme not in ("http", "https"):
            self.send_json(403, {"error": "요청 출처가 올바르지 않습니다"})
            return
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            self.send_json(415, {"error": "JSON 요청만 받습니다"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > (6_000_000 if self.path == "/api/ledger" else 10_000): raise LabError("입력 크기 오류")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict): raise LabError("입력 형식 오류")
            if self.path in ("/api/ledger", "/api/profiles/update", "/api/profiles/delete", "/api/toss-select"):
                from ledger_web import gate, handle
                if not gate.acquire(timeout=45):
                    raise LabError("동기화 또는 계좌 변경 진행 중입니다. 잠시 후 재시도하세요")
                try:
                    result = {"/api/ledger": handle, "/api/profiles/update": update_profile,
                              "/api/profiles/delete": delete_profile, "/api/toss-select": select_toss_account}[self.path](data)
                except (ValueError, KeyError, TypeError, ArithmeticError, sqlite3.IntegrityError):
                    raise LabError("기준 시각, 잔고 또는 CSV 형식과 중복을 확인하세요") from None
                finally:
                    gate.release()
            elif self.path == "/api/domestic-names":
                import domestic
                result = domestic.names(HOME)
            elif self.path == "/api/macro":
                import macro
                result = macro.observations()
            elif self.path == "/api/mock": result = mock_check()
            elif self.path in ("/api/reconstruction","/api/trade-performance","/api/portfolio","/api/market","/api/dividends","/api/settings","/api/history","/api/flow"):
                import collector, sys
                try:
                    result = collector.dashboard(sys.modules[__name__], self.path, data)
                except (TypeError, KeyError, ValueError, ArithmeticError):
                    raise LabError("입력 형식 또는 조회 가능한 기록을 확인하세요") from None
            else:
                from ledger_web import gate
                with gate:
                    if self.path == "/api/profiles": result = add_profile(data)
                    elif self.path == "/api/check": result = check_profile(data)
                    elif self.path == "/api/toss-accounts": result = {"accounts": toss_accounts(str(data.get("id", "")))}
                    elif self.path == "/api/journal": result = journal(data)
                    elif self.path == "/api/manual-trades": result = add_trade(data)
                    elif self.path == "/api/manual-trades/delete": result = delete_trade(data)
                    elif self.path == "/api/manual-cash": result = save_manual_cash(data)
                    elif self.path == "/api/manual-holdings": result = save_manual_holding(data)
                    elif self.path == "/api/manual-holdings/delete": result = delete_manual_holding(data)
                    elif self.path == "/api/manual-confirm": result = confirm_manual_account(data)
                    elif self.path == "/api/broker-app-check": result = save_broker_app_check(data)
                    else:
                        self.send_json(404, {"error": "찾을 수 없습니다"})
                        return
            self.send_json(200, result)
        except LabError as exc:
            self.send_json(400, {"error": str(exc)})
        except (ValueError, TypeError, KeyError):
            self.send_json(400, {"error": "입력 형식 오류"})
        except Exception:
            self.send_json(500, {"error": "처리 실패. 로컬 앱 상태를 확인하세요"})


if __name__ == "__main__":
    import sys, threading
    sys.modules["app"] = sys.modules[__name__]
    import collector
    connect().close()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print("JIA Dashboard: http://127.0.0.1:" + str(PORT))
    threading.Thread(target=collector.worker, args=(sys.modules[__name__],), daemon=True).start()
    server.serve_forever()
