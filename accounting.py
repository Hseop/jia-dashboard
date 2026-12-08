"""Normalize read-only balances without treating missing fields as zero."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation


def amount(value):
    if value is None or value == "":
        return None
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def text(value):
    return format(value, "f") if value is not None else None


def received_at():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _summary(rows, currency, broker_value=None):
    values = [amount(row.get("market_value")) for row in rows if row.get("currency") == currency]
    observed = sum(values, Decimal(0)) if all(value is not None for value in values) else None
    reported = amount(broker_value)
    delta = observed - reported if observed is not None and reported is not None else None
    tolerance = Decimal("1") if currency == "KRW" else Decimal("0.01")
    return {"observed": text(observed), "broker_reported": text(reported),
            "difference": text(delta),
            "status": "match" if delta is not None and abs(delta) <= tolerance else
                      "mismatch" if delta is not None else "unverified"}


def _equity_check(securities, cash, reported, currency):
    stock = amount(securities)
    deposit = amount(cash)
    broker = amount(reported)
    observed = stock + deposit if stock is not None and deposit is not None else None
    difference = observed - broker if observed is not None and broker is not None else None
    tolerance = Decimal("1") if currency == "KRW" else Decimal("0.01")
    return {"observed": text(observed), "broker_reported": text(broker), "difference": text(difference),
            "status": "match" if difference is not None and abs(difference) <= tolerance else
                      "mismatch" if difference is not None else "unverified"}


def toss_snapshot(profile_id, holdings, buying_power=None, at=None):
    result = holdings.get("result") if isinstance(holdings, dict) else None
    if not isinstance(result, dict) or not isinstance(result.get("items"), list):
        raise ValueError("Toss holdings response missing result.items")
    at = at or received_at()
    positions = []
    for item in result["items"]:
        if not isinstance(item, dict): raise ValueError("Toss holdings item is not an object")
        currency = item.get("currency")
        if currency not in ("KRW", "USD") or not item.get("symbol"):
            raise ValueError("Toss holdings item identity/currency missing")
        market = item.get("marketValue")
        if not isinstance(market, dict): raise ValueError("Toss marketValue missing")
        value = amount(market.get("amount"))
        quantity = amount(item.get("quantity"))
        if value is None or quantity is None: raise ValueError("Toss holdings amount/quantity missing")
        profit = item.get("profitLoss")
        positions.append({"profile_id": profile_id, "source": "api", "symbol": item["symbol"],
                          "name": item.get("name"), "currency": currency, "quantity": text(quantity),
                          "average_price": text(amount(item.get("averagePurchasePrice"))),
                          "last_price": text(amount(item.get("lastPrice"))),
                          "market_value": text(value),
                          "unrealized_pl": text(amount(profit.get("amount"))) if isinstance(profit, dict) else None,
                          "as_of": at, "quote_as_of": None, "field_source": "holdings.items[].marketValue.amount"})
    report = result.get("marketValue", {}).get("amount")
    if not isinstance(report, dict): raise ValueError("Toss overview marketValue.amount missing")
    summary = {currency: _summary(positions, currency, report.get(currency.lower())) for currency in ("KRW", "USD")}
    power = {}
    for currency in ("KRW", "USD"):
        data = (buying_power or {}).get(currency)
        raw = data.get("result") if isinstance(data, dict) else None
        value = amount(raw.get("cashBuyingPower")) if isinstance(raw, dict) and raw.get("currency") == currency else None
        power[currency] = {"amount": text(value), "source": "buying-power.cashBuyingPower", "as_of": at}
    equity_check = {c: _equity_check(summary[c]["observed"], None, None, c) for c in ("KRW", "USD")}
    return {"profile_id": profile_id, "broker": "toss", "source": "api", "as_of": at,
            "positions": positions, "securities": summary,
            "cash": {currency: {"amount": None, "status": "unavailable"} for currency in ("KRW", "USD")},
            "buying_power": power, "broker_total": {"KRW": None, "USD": None},
            "account_reconciliation": equity_check,
            "unsettled": {"KRW": None, "USD": None},
            "missing": ["KRW cash", "USD cash", "account equity", "quote timestamps"],
            "status": "partial"}


def _first_object(value):
    if isinstance(value, dict): return value
    if isinstance(value, list) and value and isinstance(value[0], dict): return value[0]
    return None


def kis_snapshot(profile_id, balances, at=None):
    domestic = balances.get("domestic") if isinstance(balances, dict) else None
    us = balances.get("us") if isinstance(balances, dict) else None
    if not isinstance(domestic, dict) or not isinstance(us, dict):
        raise ValueError("KIS domestic/US balance response missing")
    at = at or received_at()
    rows = []
    for item in domestic.get("output1", []):
        if not isinstance(item, dict): raise ValueError("KIS domestic row invalid")
        quantity = amount(item.get("hldg_qty"))
        if quantity is None: raise ValueError("KIS domestic holding quantity missing")
        if quantity <= 0: continue
        value = amount(item.get("evlu_amt"))
        if value is None or not item.get("pdno"): raise ValueError("KIS domestic holding identity/value missing")
        rows.append({"profile_id": profile_id, "source": "api", "symbol": item["pdno"],
                     "name": item.get("prdt_name"), "currency": "KRW", "quantity": text(quantity),
                     "average_price": text(amount(item.get("pchs_avg_pric"))),
                     "last_price": text(amount(item.get("prpr"))), "market_value": text(value),
                     "unrealized_pl": text(amount(item.get("evlu_pfls_amt"))),
                     "as_of": at, "quote_as_of": None, "field_source": "inquire-balance.output1[].evlu_amt"})
    for item in us.get("output1", []):
        if not isinstance(item, dict): raise ValueError("KIS US row invalid")
        quantity = amount(item.get("ovrs_cblc_qty"))
        if quantity is None: raise ValueError("KIS US holding quantity missing")
        if quantity <= 0: continue
        value = amount(item.get("ovrs_stck_evlu_amt"))
        if value is None or not item.get("ovrs_pdno") or item.get("tr_crcy_cd") != "USD":
            raise ValueError("KIS US holding identity/value/currency missing")
        rows.append({"profile_id": profile_id, "source": "api", "symbol": item["ovrs_pdno"],
                     "name": item.get("ovrs_item_name"), "currency": "USD", "quantity": text(quantity),
                     "average_price": text(amount(item.get("pchs_avg_pric"))),
                     "last_price": text(amount(item.get("now_pric2"))), "market_value": text(value),
                     "unrealized_pl": text(amount(item.get("frcr_evlu_pfls_amt"))),
                     "as_of": at, "quote_as_of": None, "field_source": "inquire-balance.output1[].ovrs_stck_evlu_amt"})
    summary = _first_object(domestic.get("output2"))
    if summary is None: raise ValueError("KIS domestic output2 summary missing")
    krw_cash = amount(summary.get("dnca_tot_amt"))
    krw_reported = summary.get("scts_evlu_amt") or summary.get("evlu_amt_smtl_amt")
    securities = {"KRW": _summary(rows, "KRW", krw_reported), "USD": _summary(rows, "USD")}
    broker_total = text(amount(summary.get("tot_evlu_amt")))
    settlement = amount(summary.get("nxdy_excc_amt"))
    equity_check = {"KRW": _equity_check(securities["KRW"]["observed"], text(settlement), broker_total, "KRW"),
                    "USD": _equity_check(securities["USD"]["observed"], None, None, "USD")}
    equity_check["KRW"]["basis"] = "output2[0].nxdy_excc_amt (settlement)"
    return {"profile_id": profile_id, "broker": "kis", "source": "api", "as_of": at,
            "positions": rows, "securities": securities,
            "cash": {"KRW": {"amount": text(krw_cash), "status": "reported" if krw_cash is not None else "unavailable",
                             "source": "inquire-balance.output2[0].dnca_tot_amt", "as_of": at},
                     "USD": {"amount": None, "status": "unavailable"}},
            "buying_power": {"KRW": {"amount": None}, "USD": {"amount": None}},
            "broker_total": {"KRW": broker_total, "USD": None}, "account_reconciliation": equity_check,
            "unsettled": {"KRW": {"next_day": text(amount(summary.get("nxdy_excc_amt"))),
                                   "receivable_settlement": text(amount(summary.get("prvs_rcdl_excc_amt")))}, "USD": None},
            "missing": ["USD cash", "US securities summary", "quote timestamps"],
            "status": "partial"}


def aggregate(snapshots, rate=None):
    """Aggregate observed values; never call partial observed totals account equity."""
    positions = [row for snap in snapshots for row in snap["positions"]]
    securities = {}
    cash = {}
    missing = []
    for currency in ("KRW", "USD"):
        values = [amount(snap["securities"][currency]["observed"]) for snap in snapshots]
        securities[currency] = text(sum(values, Decimal(0))) if values and all(v is not None for v in values) else None
        cash_values = [amount(snap["cash"][currency].get("amount")) for snap in snapshots]
        cash[currency] = text(sum(cash_values, Decimal(0))) if cash_values and all(v is not None for v in cash_values) else None
        if any(v is None for v in cash_values): missing.append(currency + " cash")
    complete_equity = all(securities[c] is not None and cash[c] is not None for c in ("KRW", "USD"))
    equity = {c: text(amount(securities[c]) + amount(cash[c])) if securities[c] is not None and cash[c] is not None else None for c in ("KRW", "USD")}
    fx = amount(rate)
    converted_equity = text(amount(equity["KRW"]) + amount(equity["USD"]) * fx) if complete_equity and fx is not None else None
    observed_krw = None
    if securities["KRW"] is not None and securities["USD"] is not None and fx is not None:
        observed_krw = text(amount(securities["KRW"]) + amount(securities["USD"]) * fx)
    return {"positions": positions, "securities": securities, "cash": cash, "equity": equity,
            "equity_krw": converted_equity, "observed_securities_krw": observed_krw,
            "status": "complete" if complete_equity and fx is not None and not missing else "partial",
            "missing": missing, "fx_rate": text(fx)}
