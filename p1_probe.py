"""Local, read-only P1 capability probe. Never prints response values or credentials."""
import datetime as dt
import json
import re
import sys
import time

import app
import lab


def shape(rows):
    return {key: sorted({type(row[key]).__name__ for row in rows if key in row})
            for key in sorted({key for row in rows for key in row})}


def walk_toss(secret, path, params, max_pages=20, *, on_page=None, stop_after=None):
    key, password = secret["key"], secret["secret"]
    token = lab.token_for("toss", "real", key, password)["access_token"]
    headers = {"Authorization": "Bearer " + token}
    account = secret.get("account") or ""
    if not account:
        _, _, data = lab.authorized_get("toss", "real", key, password, lab.TOSS, "/api/v1/accounts", headers)
        found = data.get("result")
        if not isinstance(found, list) or len(found) != 1:
            raise lab.LabError("계좌 선택 필요")
        account = str(found[0].get("accountSeq", ""))
    if not re.fullmatch(r"\d+", account):
        raise lab.LabError("계좌 선택 오류")
    headers["X-Tossinvest-Account"] = account
    seen, rows, page_count = set(), [], 0
    while page_count < max_pages:
        _, _, data = lab.authorized_get("toss", "real", key, password, lab.TOSS, path, headers, params)
        result = data.get("result") if isinstance(data, dict) else None
        field = "transactions" if path.endswith("transactions") else "orders"
        if not isinstance(result, dict) or not isinstance(result.get(field), list) or not isinstance(result.get("hasNext"), bool):
            raise lab.LabError("페이지 형식 오류")
        if not all(isinstance(row, dict) for row in result[field]):
            raise lab.LabError("행 형식 오류")
        if on_page is not None:
            on_page(result[field])
        rows.extend(result[field])
        page_count += 1
        if not result["hasNext"] or (stop_after and stop_after(result[field])):
            return {"status": "complete", "pages": page_count, "rows": len(rows), "fields": shape(rows)}
        cursor = result.get("nextCursor")
        if not isinstance(cursor, str) or not cursor or cursor in seen:
            raise lab.LabError("커서 누락 또는 반복")
        seen.add(cursor)
        params["cursor"] = cursor
        time.sleep(0.15)
    return {"status": "limit_reached", "pages": page_count, "rows": len(rows), "fields": shape(rows)}


def walk_kis(profile, secret, overseas, start, end, max_pages=20, *, on_page=None):
    env = profile["environment"]
    if env != "real":
        raise lab.LabError("실전 프로필만 검증")
    account = secret.get("account") or ""
    if not re.fullmatch(r"\d{8}-\d{2}", account):
        raise lab.LabError("계좌 식별 오류")
    key, password = secret["key"], secret["secret"]
    token = lab.token_for("kis", env, key, password)["access_token"]
    headers = {"authorization": "Bearer " + token, "appkey": key, "appsecret": password, "custtype": "P"}
    cano, product = account.split("-")
    params = {"CANO": cano, "ACNT_PRDT_CD": product}
    if overseas:
        path, suffix, tr_id = "/uapi/overseas-stock/v1/trading/inquire-ccnl", "200", "TTTS3035R"
        params.update(PDNO="%", ORD_STRT_DT=start, ORD_END_DT=end, SLL_BUY_DVSN="00", CCLD_NCCS_DVSN="00", OVRS_EXCG_CD="%", SORT_SQN="DS", ORD_DT="", ORD_GNO_BRNO="", ODNO="")
    else:
        path, suffix = "/uapi/domestic-stock/v1/trading/inquire-daily-ccld", "100"
        tr_id = "CTSC9115R" if (dt.date.today() - dt.datetime.strptime(end, "%Y%m%d").date()).days > 90 else "TTTC0081R"
        params.update(INQR_STRT_DT=start, INQR_END_DT=end, SLL_BUY_DVSN_CD="00", PDNO="", CCLD_DVSN="00", INQR_DVSN="00", INQR_DVSN_3="00", ORD_GNO_BRNO="", ODNO="", INQR_DVSN_1="", EXCG_ID_DVSN_CD="ALL")
    params["CTX_AREA_FK" + suffix] = ""
    params["CTX_AREA_NK" + suffix] = ""
    headers["tr_id"] = tr_id
    seen, rows, page_count = set(), [], 0
    while page_count < max_pages:
        _, response_headers, data = lab.authorized_get("kis", env, key, password, lab.KIS[env], path, headers, params)
        if not isinstance(data, dict) or data.get("rt_cd") != "0":
            code = data.get("msg_cd") if isinstance(data, dict) else None
            raise lab.LabError("업무 오류: " + (code if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", code) else "코드 없음"))
        page_rows = data.get("output" if overseas else "output1")
        if not isinstance(page_rows, list) or not all(isinstance(row, dict) for row in page_rows):
            raise lab.LabError("페이지 형식 오류 (output1=" + type(page_rows).__name__ + ")")
        if on_page is not None:
            on_page(page_rows)
        rows.extend(page_rows)
        page_count += 1
        cont = next((v for k, v in response_headers.items() if k.lower() == "tr_cont"), "")
        if on_page is not None and cont not in ("D", "E", "F", "M"):
            raise lab.LabError("연속조회 종료 상태 미확인")
        if cont not in ("F", "M"):
            return {"status": "complete", "pages": page_count, "rows": len(rows), "fields": shape(rows), "tr_id": tr_id}
        cursor = (data.get("ctx_area_fk" + suffix), data.get("ctx_area_nk" + suffix))
        if not all(isinstance(x, str) for x in cursor) or not cursor[1] or cursor in seen:
            raise lab.LabError("커서 누락 또는 반복")
        seen.add(cursor)
        params["CTX_AREA_FK" + suffix], params["CTX_AREA_NK" + suffix] = cursor
        headers["tr_cont"] = "N"
        time.sleep(0.15)
    return {"status": "limit_reached", "pages": page_count, "rows": len(rows), "fields": shape(rows), "tr_id": tr_id}


def main():
    today = dt.date.today()
    recent = ((today - dt.timedelta(days=7)).strftime("%Y%m%d"), today.strftime("%Y%m%d"))
    historical = ((today - dt.timedelta(days=150)).strftime("%Y%m%d"), (today - dt.timedelta(days=143)).strftime("%Y%m%d"))
    results = {}
    for profile in app.all_profiles():
        if profile["mode"] != "api" or profile["broker"] not in ("toss", "kis"):
            continue
        secret = {field: app.keychain("get", profile["id"], field) for field in ("key", "secret", "account")}
        if not secret["key"] or not secret["secret"]:
            results[profile["broker"]] = {"status": "credentials_missing"}
            continue
        if profile["broker"] == "toss":
            jobs = {"transactions_recent": lambda: walk_toss(secret, "/api/v1/transactions", {"limit": 100, "from": (today - dt.timedelta(days=7)).isoformat()}),
                    "transactions_historical": lambda: walk_toss(secret, "/api/v1/transactions", {"limit": 100, "from": (today - dt.timedelta(days=150)).isoformat(), "to": (today - dt.timedelta(days=143)).isoformat()}),
                    "orders_recent": lambda: walk_toss(secret, "/api/v1/orders", {"status": "CLOSED", "limit": 100, "from": (today - dt.timedelta(days=7)).isoformat()})}
        else:
            jobs = {"cash_evidence": lambda: kis_cash_evidence(profile, secret, *recent),
                    "domestic_recent": lambda: walk_kis(profile, secret, False, *recent),
                    "domestic_historical": lambda: walk_kis(profile, secret, False, *historical),
                    "overseas_recent": lambda: walk_kis(profile, secret, True, *recent),
                    "overseas_historical": lambda: walk_kis(profile, secret, True, *historical)}
        results[profile["broker"]] = {}
        for name, job in jobs.items():
            try:
                results[profile["broker"]][name] = job()
            except (lab.LabError, OSError, ValueError) as exc:
                results[profile["broker"]][name] = {"status": "error", "reason": str(exc)[:100]}
    print(json.dumps(results, ensure_ascii=False, indent=2))





def kis_cash_evidence(profile, secret, start, end):
    """Return structural evidence only. Daily securities activity is not a cash book."""
    from decimal import Decimal, InvalidOperation

    if profile["environment"] != "real" or not profile["authorized"]:
        raise lab.LabError("실전 계좌 권한 확인 필요")
    margin = lab.kis_foreign_margin(profile, secret)
    usd = [row for row in margin["output"]
           if row.get("natn_name") == "미국" and row.get("crcy_cd") == "USD"]
    try:
        deposit = len(usd) == 1 and Decimal(str(usd[0].get("frcr_dncl_amt1"))).is_finite()
    except InvalidOperation:
        deposit = False
    key, password = secret["key"], secret["secret"]
    account, product = secret["account"].split("-")
    token = lab.token_for("kis", "real", key, password)["access_token"]
    headers = {"authorization": "Bearer " + token, "appkey": key, "appsecret": password,
               "custtype": "P", "tr_id": "CTOS4001R"}
    params = dict(CANO=account, ACNT_PRDT_CD=product, ERLM_STRT_DT=start, ERLM_END_DT=end,
                  OVRS_EXCG_CD="", PDNO="", SLL_BUY_DVSN_CD="00", LOAN_DVSN_CD="",
                  CTX_AREA_FK100="", CTX_AREA_NK100="")
    _, response, data = lab.authorized_get("kis", "real", key, password, lab.KIS["real"],
        "/uapi/overseas-stock/v1/trading/inquire-period-trans", headers, params)
    cont = next((v for k, v in response.items() if k.lower() == "tr_cont"), "")
    valid = data.get("rt_cd") == "0" and isinstance(data.get("output1"), list)
    return {"usd_deposit_numeric": deposit, "daily_response_valid": valid,
            "daily_terminal": valid and cont in ("D", "E"),
            "daily_rows_observed": valid and bool(data["output1"])}


if __name__ == "__main__":
    sys.exit(main())
