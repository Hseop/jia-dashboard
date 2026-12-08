#!/usr/bin/env python3
"""Local read-only API discovery for JIA Dashboard. No credentials or responses written to disk."""
import argparse
import datetime as dt
from decimal import Decimal, InvalidOperation
import getpass
import json
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler

TOSS = "https://openapi.tossinvest.com"
KIS = "https://openapi.koreainvestment.com:9443"

class ProbeError(Exception):
    pass

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

OPENER = build_opener(ProxyHandler({}), NoRedirect())

def request(base, path, *, headers=None, params=None, form=None, payload=None):
    if base not in (TOSS, KIS):
        raise ProbeError("Unsupported host")
    # Only explicitly allow authentication POSTs and read-only endpoints.
    allowed = {
        TOSS: {"/oauth2/token", "/api/v1/accounts", "/api/v1/holdings",
               "/api/v1/exchange-rate"},
        KIS: {"/oauth2/tokenP", "/uapi/domestic-stock/v1/trading/inquire-balance",
              "/uapi/overseas-stock/v1/trading/inquire-balance"},
    }
    if path not in allowed[base]:
        raise ProbeError("Endpoint not allowlisted")
    auth = path in ("/oauth2/token", "/oauth2/tokenP")
    if auth != (form is not None or payload is not None):
        raise ProbeError("Invalid request method")
    h = {"Accept": "application/json", **(headers or {})}
    body = None
    if form is not None:
        body = urlencode(form).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded"
    if payload is not None:
        body = json.dumps(payload).encode()
        h["Content-Type"] = "application/json"
    url = base + path + ("?" + urlencode(params) if params else "")
    try:
        with OPENER.open(Request(url, data=body, headers=h), timeout=20) as res:
            data = json.load(res, parse_float=Decimal)
            response_headers = res.headers
    except HTTPError as exc:
        raise ProbeError("HTTP " + str(exc.code)) from None
    except (URLError, TimeoutError, OSError, ValueError):
        raise ProbeError("Network, timeout, or JSON error") from None
    if not isinstance(data, dict):
        raise ProbeError("Unexpected response type")
    return data, response_headers

def schema(value):
    """Report field names and types only, never scalar values."""
    if isinstance(value, dict):
        return {str(k): schema(v) for k, v in value.items()}
    if isinstance(value, list):
        return {"count": len(value), "example_types": schema(value[0]) if value else None}
    return type(value).__name__

def number(value):
    if isinstance(value, bool) or value is None:
        raise ProbeError("Missing or invalid numeric field")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ProbeError("Invalid numeric field") from None
    if not result.is_finite():
        raise ProbeError("Non-finite numeric field")
    return result

def items(value):
    if not isinstance(value, list) or not all(isinstance(x, dict) for x in value):
        raise ProbeError("Expected list of objects")
    return value

def show_schema(label, data):
    print(label + " OK: " + json.dumps(schema(data), ensure_ascii=False))

def toss_token(client, secret):
    data, _ = request(TOSS, "/oauth2/token", form={
        "grant_type": "client_credentials", "client_id": client, "client_secret": secret})
    token = data.get("access_token")
    if not isinstance(token, str) or not token:
        raise ProbeError("No access token")
    return {"Authorization": "Bearer " + token}

def toss_positions(data):
    rows = items(data["result"]["items"])
    result = []
    for row in rows:
        market, currency = row["marketCountry"], row["currency"]
        if (market, currency) not in (("KR", "KRW"), ("US", "USD")):
            raise ProbeError("Unknown market or currency")
        qty = number(row["quantity"])
        if qty != 0:
            result.append((market, row["symbol"], currency, qty,
                           number(row["marketValue"]["amount"])))
    return result

def kis_token(key, secret):
    data, _ = request(KIS, "/oauth2/tokenP", payload={
        "grant_type": "client_credentials", "appkey": key, "appsecret": secret})
    token = data.get("access_token")
    if not isinstance(token, str) or not token:
        raise ProbeError("No access token")
    return {"authorization": "Bearer " + token, "appkey": key,
            "appsecret": secret, "custtype": "P"}

def kis_balance(headers, account, overseas=False):
    cano, product = account[:8], account[8:]
    size = "200" if overseas else "100"
    prefix = "overseas-stock" if overseas else "domestic-stock"
    path = "/uapi/" + prefix + "/v1/trading/inquire-balance"
    params = {"CANO": cano, "ACNT_PRDT_CD": product,
              "CTX_AREA_FK" + size: "", "CTX_AREA_NK" + size: ""}
    if overseas:
        params.update(OVRS_EXCG_CD="NASD", TR_CRCY_CD="USD")
    else:
        params.update(AFHR_FLPR_YN="N", OFL_YN="", INQR_DVSN="02",
                      UNPR_DVSN="01", FUND_STTL_ICLD_YN="N",
                      FNCG_AMT_AUTO_RDPT_YN="N", PRCS_DVSN="00")
    h = {**headers, "tr_id": "TTTS3012R" if overseas else "TTTC8434R",
         "tr_cont": ""}
    positions, summaries, cursors = [], [], set()
    for page in range(10):
        data, response_headers = request(KIS, path, headers=h, params=params)
        if str(data.get("rt_cd")) != "0":
            raise ProbeError("Broker returned unsuccessful status")
        show_schema(("US" if overseas else "KR") + " balance page " + str(page + 1), data)
        page_rows = data.get("output1")
        if overseas and isinstance(page_rows, dict) and page_rows:
            page_rows = [page_rows]
        positions.extend(items(page_rows))
        summaries.append(data.get("output2"))
        continuation = response_headers.get("tr_cont", "")
        if continuation not in ("M", "F"):
            return positions, summaries
        cursor = (data.get("ctx_area_fk" + size), data.get("ctx_area_nk" + size))
        if not all(isinstance(x, str) for x in cursor) or cursor in cursors or not any(cursor):
            raise ProbeError("Missing or repeated pagination cursor")
        cursors.add(cursor)
        params["CTX_AREA_FK" + size], params["CTX_AREA_NK" + size] = cursor
        h["tr_cont"] = "N"
        time.sleep(0.4)
    raise ProbeError("Pagination limit reached; incomplete result")

def kis_positions(rows, overseas=False):
    result = []
    for row in rows:
        if overseas:
            if row.get("tr_crcy_cd") not in (None, "USD"):
                raise ProbeError("Unexpected foreign currency")
            market, currency, symbol = "US", "USD", row["ovrs_pdno"]
            qty, amount = number(row["ovrs_cblc_qty"]), number(row["ovrs_stck_evlu_amt"])
        else:
            market, currency, symbol = "KR", "KRW", row["pdno"]
            qty, amount = number(row["hldg_qty"]), number(row["evlu_amt"])
        if qty != 0:
            result.append((market, symbol, currency, qty, amount))
    return result

def aggregate(positions):
    result = {}
    for market, symbol, currency, qty, amount in positions:
        key = (market, symbol, currency)
        old_qty, old_amount = result.get(key, (Decimal(0), Decimal(0)))
        result[key] = (old_qty + qty, old_amount + amount)
    return result

def safe_probe(label, func):
    try:
        return func()
    except (ProbeError, KeyError, TypeError, AttributeError, ValueError) as exc:
        # No raw exceptions, broker messages, URLs or response bodies.
        reason = str(exc) if isinstance(exc, ProbeError) else "Unexpected response schema"
        print(label + " FAILED: " + reason)
        return None

def secret(prompt):
    if not sys.stdin.isatty():
        raise ProbeError("Interactive terminal required")
    return getpass.getpass(prompt).strip()

def run(show):
    if not sys.stdin.isatty():
        raise SystemExit("Run locally in an interactive terminal.")
    print("JIA P0 API probe (read-only). Do not share terminal output if showing values.")
    print("Register only accounts you are authorized to access under broker terms.")
    print("Toss token issuance invalidates the client's previous token; avoid concurrent apps.")
    all_positions, seen_accounts, seen_clients = [], set(), set()
    kis_sessions = {}
    requested, success, failures = 0, 0, 0
    fx = None
    while True:
        choice = input("Broker [t=Toss, k=KIS, q=finish]: ").strip().lower()
        if choice == "q":
            break
        if choice not in ("t", "k"):
            continue
        owner = input("Owner alias (e.g. self/family1): ").strip()
        if not owner:
            continue
        if choice == "t":
            client = secret("Toss Client ID: ")
            key_id = ("t", client)
            if key_id in seen_clients:
                print("Client already entered; skipped to avoid duplicate token issuance.")
                continue
            seen_clients.add(key_id)
            h = safe_probe("Toss auth", lambda: toss_token(client, secret("Client Secret: ")))
            if h is None:
                failures += 1
                continue
            print("Toss auth OK")
            accounts = safe_probe("Toss account list", lambda:
                                  items(request(TOSS, "/api/v1/accounts", headers=h)[0]["result"]))
            if accounts is None:
                failures += 1
                continue
            print("Accounts discovered:", len(accounts))
            if fx is None:
                rate = safe_probe("Toss FX", lambda: request(
                    TOSS, "/api/v1/exchange-rate", headers=h,
                    params={"baseCurrency": "USD", "quoteCurrency": "KRW"})[0])
                if rate is not None:
                    show_schema("FX", rate)
                    def parse_fx():
                        result = rate["result"]
                        if (result["baseCurrency"], result["quoteCurrency"]) != ("USD", "KRW"):
                            raise ProbeError("Wrong FX direction")
                        value = number(result["midRate"])
                        if value <= 0:
                            raise ProbeError("Invalid FX rate")
                        return value
                    fx = safe_probe("FX parse", parse_fx)
            for idx, account in enumerate(accounts, 1):
                requested += 1
                label = "Toss " + owner + " #" + str(idx)
                if not account.get("accountSeq") or account.get("accountType") != "BROKERAGE":
                    print(label + " unsupported account type or missing identifier")
                    failures += 1
                    continue
                account_id = ("t", str(account["accountNo"])) if account.get("accountNo") else None
                if account_id is None or account_id in seen_accounts:
                    print(label + " duplicate or missing account number; excluded")
                    failures += 1
                    continue
                seen_accounts.add(account_id)
                def fetch():
                    data, _ = request(TOSS, "/api/v1/holdings", headers={
                        **h, "X-Tossinvest-Account": str(account["accountSeq"])})
                    show_schema(label, data)
                    return toss_positions(data)
                result = safe_probe(label, fetch)
                if result is None:
                    failures += 1
                else:
                    all_positions.extend(result)
                    success += 1
                    if show:
                        print(label, "positions:", result)
        else:
            account = re.sub(r"[- ]", "", secret("KIS account (8+2 digits): "))
            if not re.fullmatch(r"[0-9]{10}", account):
                print("Invalid account format")
                failures += 1
                continue
            requested += 1
            account_id = ("k", account)
            if account_id in seen_accounts:
                print("Duplicate account excluded")
                failures += 1
                continue
            seen_accounts.add(account_id)
            key = secret("KIS App Key: ")
            h = kis_sessions.get(key)
            if h is None:
                h = safe_probe("KIS auth", lambda: kis_token(key, secret("App Secret: ")))
                if h is None:
                    failures += 1
                    continue
                kis_sessions[key] = h
                print("KIS auth OK")
            else:
                print("Reusing this KIS session; account authorization still checked by API.")
            completed = []
            for overseas in (False, True):
                label = "KIS " + owner + (" US" if overseas else " KR")
                def fetch():
                    rows, summaries = kis_balance(h, account, overseas)
                    return kis_positions(rows, overseas), summaries
                result = safe_probe(label, fetch)
                if result is not None:
                    completed.append(result[0])
                    all_positions.extend(result[0])
                    if show:
                        print(label, "positions:", result[0])
                        if not overseas:
                            summary = result[1][0] if result[1] else None
                            if isinstance(summary, list) and len(summary) == 1:
                                print("KIS reported KRW deposit:", summary[0].get("dnca_tot_amt", "unavailable"))
                else:
                    failures += 1
            if len(completed) == 2:
                success += 1
    print("\nAccounts with complete KR/US holdings:", success, "/", requested)
    print("Errors/exclusions:", failures)
    print("Retrieved at:", dt.datetime.now(dt.timezone.utc).isoformat())
    print("PARTIAL STOCK VALUATION ONLY — not total equity; cash, other assets and liabilities excluded.")
    merged = aggregate(all_positions)
    print("Distinct instruments:", len(merged))
    if show:
        totals = {}
        for (market, symbol, currency), (qty, amount) in sorted(merged.items()):
            print(market, symbol, currency, qty, amount)
            totals[currency] = totals.get(currency, Decimal(0)) + amount
        print("Observed stock values by currency:", totals or "unavailable")
        if fx is not None:
            print("Toss USD/KRW reference mid-rate:", fx)
            if totals:
                print("Observed stock valuation KRW:", totals.get("KRW", Decimal(0))
                      + totals.get("USD", Decimal(0)) * fx)
        elif "USD" in totals:
            print("KRW conversion unavailable: no verified FX")
    print("No credentials or response bodies saved by this script.")

def self_test():
    a = toss_positions({"result": {"items": [
        {"marketCountry": "US", "currency": "USD", "symbol": "TEST",
         "quantity": "1.25", "marketValue": {"amount": "12.50"}}]}})
    b = kis_positions([{"ovrs_pdno": "TEST", "ovrs_cblc_qty": "2",
                        "ovrs_stck_evlu_amt": "20", "tr_crcy_cd": "USD"}], True)
    result = aggregate(a + b)
    assert result[("US", "TEST", "USD")] == (Decimal("3.25"), Decimal("32.50"))
    assert toss_positions({"result": {"items": []}}) == []
    assert schema({"secret": "SENSITIVE"}) == {"secret": "str"}
    for bad in (None, "", "NaN", "Infinity", True):
        try:
            number(bad)
        except ProbeError:
            continue
        raise AssertionError("Missing or invalid number accepted")
    print("Synthetic parser and aggregation tests passed (no live API calls).")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--show", action="store_true", help="Display financial values in the local terminal")
    parser.add_argument("--self-test", action="store_true", help="Run synthetic tests without network access")
    args = parser.parse_args()
    if args.self_test:
        self_test()
    else:
        try:
            run(args.show)
        except (KeyboardInterrupt, EOFError):
            print("\nStopped; no local data written.")
