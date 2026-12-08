"""Local portfolio positions. Broker snapshots are fetched on demand, never persisted."""
from decimal import Decimal, InvalidOperation

from lab import LabError, TOSS, authorized_get, token_for, _kis
from accounting import received_at


def dec(value):
    try:
        number = Decimal(str(value))
        if not number.is_finite(): raise ValueError
        return number
    except (InvalidOperation, ValueError, TypeError):
        raise LabError("숫자 형식 오류") from None


def number(value):
    return format(value, "f")


def manual_positions(trades):
    positions = {}
    for trade in sorted(trades, key=lambda x: (x["trade_date"], x.get("sequence", 0))):
        key = (trade["profile_id"], trade["symbol"], trade["currency"])
        row = positions.setdefault(key, {"profile_id": trade["profile_id"], "symbol": trade["symbol"],
                                         "currency": trade["currency"], "quantity": Decimal(0), "cost": Decimal(0),
                                         "source": "manual"})
        row["input_as_of"] = trade["trade_date"]
        quantity, price, fee = dec(trade["quantity"]), dec(trade["price"]), dec(trade["fee"])
        if quantity <= 0 or price < 0 or fee < 0: raise LabError("매매 수량·가격·수수료를 확인하세요")
        if trade["side"] == "BUY":
            row["quantity"] += quantity
            row["cost"] += quantity * price + fee
        elif trade["side"] == "SELL":
            if quantity > row["quantity"]: raise LabError("매도 수량이 당시 보유 수량을 넘습니다")
            average = row["cost"] / row["quantity"]
            row["quantity"] -= quantity
            row["cost"] -= average * quantity
            if row["quantity"] == 0: row["cost"] = Decimal(0)
        else: raise LabError("매매 구분 오류")
    return [{**row, "quantity": number(row["quantity"]), "cost": number(row["cost"]),
             "average_price": number(row["cost"] / row["quantity"]), "market_value": None,
             "last_price": None} for row in positions.values() if row["quantity"] > 0]


def auto_positions(profile, secret):
    if profile["broker"] == "toss":
        pages, _, _ = _toss(profile, secret, "holdings", "", 1)
        data = pages[0].get("result", {})
        items = data.get("items", []) if isinstance(data, dict) else []
        result = []
        for item in items:
            if not isinstance(item, dict): continue
            result.append({"profile_id": profile["id"], "symbol": item.get("symbol"), "name": item.get("name"),
                           "currency": item.get("currency"), "quantity": item.get("quantity"),
                           "average_price": item.get("averagePurchasePrice"), "last_price": item.get("lastPrice"),
                           "market_value": (item.get("marketValue") or {}).get("amount") if isinstance(item.get("marketValue"), dict) else None,
                           "source": "api"})
        return result
    pages, _, _ = _kis(profile, secret, "holdings", "", 3)
    data = pages[0]
    result = []
    for item in data.get("domestic", {}).get("output1", []):
        if not isinstance(item, dict) or dec(item.get("hldg_qty", "0")) <= 0: continue
        result.append({"profile_id": profile["id"], "symbol": item.get("pdno"), "name": item.get("prdt_name"),
                       "currency": "KRW", "quantity": item.get("hldg_qty"), "average_price": item.get("pchs_avg_pric"),
                       "last_price": item.get("prpr"), "market_value": item.get("evlu_amt"), "source": "api"})
    for item in data.get("us", {}).get("output1", []):
        if not isinstance(item, dict) or dec(item.get("ovrs_cblc_qty", "0")) <= 0: continue
        result.append({"profile_id": profile["id"], "symbol": item.get("ovrs_pdno"), "name": item.get("ovrs_item_name"),
                       "currency": "USD", "quantity": item.get("ovrs_cblc_qty"), "average_price": item.get("pchs_avg_pric"),
                       "last_price": item.get("now_pric2"), "market_value": item.get("ovrs_stck_evlu_amt"), "source": "api"})
    return result


def add_manual_quotes(positions, profiles, secrets):
    manual = [row for row in positions if row["source"] == "manual"]
    symbols = sorted({row["symbol"] for row in manual})
    if not symbols: return None
    toss = next((p for p in profiles if p["broker"] == "toss" and p["mode"] == "api" and p["authorized"] and secrets.get(p["id"], {}).get("key")), None)
    if toss:
        try:
            credentials = secrets[toss["id"]]
            token = token_for("toss", "real", credentials["key"], credentials["secret"])["access_token"]
            _, _, data = authorized_get("toss", "real", credentials["key"], credentials["secret"], TOSS, "/api/v1/prices", {"Authorization": "Bearer " + token}, {"symbols": ",".join(symbols[:200])})
            quotes = {x.get("symbol"): x for x in data.get("result", []) if isinstance(x, dict)}
            for row in manual:
                quote = quotes.get(row["symbol"])
                if not quote or quote.get("currency") != row["currency"]: continue
                price = dec(quote.get("lastPrice"))
                if price <= 0: continue
                row["last_price"] = number(price)
                row["market_value"] = number(price * dec(row["quantity"]))
                row["quote_as_of"] = quote.get("timestamp")
                row["quote_received_at"] = received_at()
                row["quote_source"] = "Toss prices"
                row["market_value_source"] = "calculated"
        except (LabError, ValueError, KeyError, TypeError):
            pass
    remaining = [row for row in manual if row["market_value"] is None]
    kis = next((p for p in profiles if p["broker"] == "kis" and p["mode"] == "api" and p["authorized"] and secrets.get(p["id"], {}).get("key")), None)
    if kis:
        for row in remaining:
            try:
                data = _kis(kis, secrets[kis["id"]], "kr_price" if row["currency"] == "KRW" else "us_price", row["symbol"], 1)[0][0]
                output = data.get("output", {})
                price = dec(output.get("stck_prpr" if row["currency"] == "KRW" else "last"))
                if price <= 0: continue
                row["last_price"] = number(price)
                row["market_value"] = number(price * dec(row["quantity"]))
                row["quote_as_of"] = None  # KIS response has no exchange quote timestamp.
                row["quote_received_at"] = received_at()
                row["quote_source"] = "KIS quote"
                row["market_value_source"] = "calculated"
            except (LabError, ValueError, KeyError, TypeError):
                continue
    if any(row["market_value"] is None for row in manual):
        return "일부 수동 종목 현재가 미조회"
    if len(symbols) > 200: return "토스 현재가는 처음 200개만 한 번에 조회했습니다"
    return None
