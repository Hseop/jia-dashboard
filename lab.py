"""Read-only broker transport and safe response inspection."""
import datetime as dt
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from keychain import keychain as mac_keychain

TOSS = "https://openapi.tossinvest.com"
KIS = {"real": "https://openapi.koreainvestment.com:9443",
       "paper": "https://openapivts.koreainvestment.com:29443"}
CHECKS = ("auth", "account", "holdings", "cash", "kr_price", "us_price", "fx", "orders", "transactions")
_TOKENS = {}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


class LabError(Exception):
    pass


def request(method, base, path, headers=None, params=None, form=None, body=None):
    # No arbitrary URL or mutating endpoint can be selected by a browser request.
    url = base + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    payload = None
    if form is not None:
        payload = urllib.parse.urlencode(form).encode()
    elif body is not None:
        payload = json.dumps(body).encode()
    req = urllib.request.Request(url, data=payload, headers=headers or {}, method=method)
    for attempt in range(3):
        try:
            with OPENER.open(req, timeout=15) as response:
                raw = response.read(2_000_000)
                return response.status, dict(response.headers), json.loads(raw)
        except urllib.error.HTTPError as exc:
            if method == "GET" and exc.code == 429 and attempt < 2:
                try: delay = float(exc.headers.get("Retry-After", ""))
                except (TypeError, ValueError): delay = 1.25 * (attempt + 1)
                time.sleep(min(max(delay, 1.25), 5))
                continue
            # Broker bodies may echo sensitive data. Read only a documented error code.
            code = ""
            try:
                error = json.loads(exc.read(4096))
                value = error.get("msg_cd") or error.get("error") or error.get("code")
                if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", value): code = " · " + value
            except (ValueError, AttributeError):
                pass
            raise LabError("증권사 HTTP 오류: " + str(exc.code) + code) from None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError):
            raise LabError("연결 또는 응답 형식 오류") from None


def inspect(value, path="$", depth=0, rows=None):
    rows = [] if rows is None else rows
    if depth > 6 or len(rows) >= 90:
        return rows
    kind = "null" if value is None else "boolean" if isinstance(value, bool) else "number" if isinstance(value, (int, float)) else "string" if isinstance(value, str) else "array" if isinstance(value, list) else "object"
    name = path.rsplit(".", 1)[-1]
    unit = "미확인"
    if re.search(r"rate|rt$|율", name, re.I): unit = "비율/환율: 공식 필드 설명 확인"
    if re.search(r"qty|quantity|수량", name, re.I): unit = "주/개 가능성: 공식 필드 설명 확인"
    if re.search(r"price|prc|amt|amount|금액|가격", name, re.I): unit = "통화 단위: 공식 필드 설명 확인"
    sample = "[가림]" if value is not None and kind not in ("array", "object") else ""
    if kind == "array": sample = "길이 " + str(len(value))
    rows.append({"field": path, "type": kind, "unit": unit, "masked": sample})
    if isinstance(value, dict):
        for k, v in value.items():
            inspect(v, path + "." + str(k), depth + 1, rows)
    elif isinstance(value, list) and value:
        inspect(value[0], path + "[0]", depth + 1, rows)
    return rows


def token_for(broker, environment, key, secret, force=False):
    cache_key = (broker, environment, key, secret)
    account = "token:" + hashlib.sha256("\x00".join(cache_key).encode()).hexdigest()
    cached = _TOKENS.get(cache_key)
    now = time.time()
    if not force and cached and cached[0] > now: return cached[1]
    try:
        stored = json.loads(mac_keychain("get", account) or "null") if not force else None
        if not force and isinstance(stored, dict) and stored.get("expires_at", 0) > now and isinstance(stored.get("data"), dict) and stored["data"].get("access_token"):
            _TOKENS[cache_key] = (stored["expires_at"], stored["data"])
            return stored["data"]
    except (RuntimeError, OSError, ValueError, TypeError):
        pass
    if broker == "toss":
        _, _, data = request("POST", TOSS, "/oauth2/token", {"Content-Type": "application/x-www-form-urlencoded"}, form={"grant_type": "client_credentials", "client_id": key, "client_secret": secret})
    else:
        _, _, data = request("POST", KIS[environment], "/oauth2/tokenP", {"Content-Type": "application/json"}, body={"grant_type": "client_credentials", "appkey": key, "appsecret": secret})
    if not data.get("access_token"): raise LabError("토큰이 응답에 없습니다")
    try: seconds = min(max(int(data.get("expires_in", 21600)) - 60, 60), 21600)
    except (ValueError, TypeError): seconds = 21600
    expires_at = now + seconds
    _TOKENS[cache_key] = (expires_at, data)
    try: mac_keychain("set", account, json.dumps({"expires_at": expires_at, "data": data}))
    except (RuntimeError, OSError): pass  # Keep the token in this process only.
    return data


def authorized_get(broker, environment, key, secret, base, path, headers, params=None):
    try:
        return request("GET", base, path, headers, params)
    except LabError as exc:
        if not str(exc).startswith("증권사 HTTP 오류: 401"):
            raise
    fresh = token_for(broker, environment, key, secret, force=True).get("access_token")
    if not fresh: raise LabError("토큰 갱신 응답 오류")
    headers["Authorization" if broker == "toss" else "authorization"] = "Bearer " + fresh
    return request("GET", base, path, headers, params)


def toss_transactions_for_cash(profile, secret, cutoff, max_pages=20):
    """Read complete transaction pages through the oldest manual cash checkpoint."""
    if not 1 <= max_pages <= 20: raise LabError("거래내역 조회 페이지 한도 오류")
    try:
        checkpoint = dt.datetime.fromisoformat(str(cutoff).replace("Z", "+00:00"))
        if checkpoint.tzinfo is None: raise ValueError
    except (TypeError, ValueError):
        raise LabError("예수금 기준 시각 오류") from None
    token = token_for("toss", "real", secret["key"], secret["secret"]).get("access_token")
    if not token: raise LabError("토큰이 응답에 없습니다")
    headers = {"Authorization": "Bearer " + token}
    account = secret.get("account", "")
    if not account:
        _, _, data = authorized_get("toss", "real", secret["key"], secret["secret"], TOSS, "/api/v1/accounts", headers)
        found = data.get("result")
        if not isinstance(found, list) or len(found) != 1: raise LabError("예수금 확인 계좌 식별 실패")
        account = str(found[0].get("accountSeq", ""))
    if not re.fullmatch(r"\d+", account): raise LabError("예수금 확인 계좌 식별 실패")
    headers["X-Tossinvest-Account"] = account
    params = {"limit": 100}
    seen = set()
    pages = []
    settled_started = False
    previous_settled = None
    for _ in range(max_pages):
        _, _, page = authorized_get("toss", "real", secret["key"], secret["secret"], TOSS, "/api/v1/transactions", headers, params)
        result = page.get("result") if isinstance(page, dict) else None
        if not isinstance(result, dict) or not isinstance(result.get("transactions"), list) or not isinstance(result.get("hasNext"), bool):
            raise LabError("거래내역 페이지 형식 오류")
        pages.append(page)
        boundary = False
        for item in result["transactions"]:
            if not isinstance(item, dict): raise LabError("거래내역 행 형식 오류")
            state = item.get("settled")
            if not isinstance(state, bool): raise LabError("거래내역 결제 상태 오류")
            if state is False:
                if settled_started: raise LabError("거래내역 정렬 형식 오류")
                continue
            settled_started = True
            try:
                when = dt.datetime.fromisoformat(str(item.get("transactionTime")).replace("Z", "+00:00"))
                if when.tzinfo is None: raise ValueError
            except (TypeError, ValueError):
                raise LabError("거래내역 처리 시각 오류") from None
            if previous_settled is not None and when > previous_settled:
                raise LabError("거래내역 정렬 형식 오류")
            previous_settled = when
            if when <= checkpoint: boundary = True
        cursor = result.get("nextCursor")
        if result["hasNext"] and (not isinstance(cursor, str) or not cursor or cursor in seen):
            raise LabError("거래내역 커서 누락 또는 반복")
        if not result["hasNext"] and cursor is not None:
            raise LabError("거래내역 종료 상태 오류")
        if not result["hasNext"] or boundary:
            return pages
        seen.add(cursor)
        params["cursor"] = cursor
    raise LabError("거래내역 조회 한도에 도달해 예수금을 확인할 수 없습니다")


def _toss(profile, secret, check, symbol, pages):
    token_data = token_for("toss", "real", secret["key"], secret["secret"])
    token = token_data.get("access_token")
    if not token: raise LabError("토큰이 응답에 없습니다")
    if check == "auth": return [token_data], "POST /oauth2/token", 1
    headers = {"Authorization": "Bearer " + token}
    account = secret.get("account", "")
    if check != "account" and check not in ("kr_price", "us_price", "fx"):
        if not account:
            _, _, account_data = authorized_get("toss", "real", secret["key"], secret["secret"], TOSS, "/api/v1/accounts", headers)
            found = account_data.get("result", [])
            if len(found) != 1: raise LabError("계좌가 여러 개이거나 없습니다. 프로필에 accountSeq를 입력하세요")
            account = str(found[0].get("accountSeq", ""))
        if not re.fullmatch(r"\d+", account): raise LabError("accountSeq는 숫자여야 합니다")
        headers["X-Tossinvest-Account"] = account
    paths = {"account": "/api/v1/accounts", "holdings": "/api/v1/holdings", "cash": "/api/v1/buying-power", "kr_price": "/api/v1/prices", "us_price": "/api/v1/prices", "fx": "/api/v1/exchange-rate", "orders": "/api/v1/orders", "transactions": "/api/v1/transactions"}
    path = paths[check]
    params = {}
    if check in ("kr_price", "us_price"):
        params["symbols"] = symbol or ("005930" if check == "kr_price" else "AAPL")
    if check == "fx": params = {"baseCurrency": "USD", "quoteCurrency": "KRW"}
    if check == "cash": params = {"currency": "KRW"}
    if check == "orders": params = {"status": "CLOSED", "limit": 20}
    if check == "transactions": params = {"limit": 20}
    items = []
    for _ in range(pages):
        _, _, data = authorized_get("toss", "real", secret["key"], secret["secret"], TOSS, path, headers, params)
        items.append(data)
        result = data.get("result", {}) if isinstance(data, dict) else {}
        if check not in ("orders", "transactions") or not isinstance(result, dict) or not result.get("hasNext") or not result.get("nextCursor"):
            break
        params["cursor"] = result["nextCursor"]
    if check == "cash":
        _, _, usd = authorized_get("toss", "real", secret["key"], secret["secret"], TOSS, path, headers, {"currency": "USD"})
        items = [{"KRW": items[0], "USD": usd}]
    return items, "GET " + path, len(items)


def _kis(profile, secret, check, symbol, pages):
    env = profile["environment"]
    base = KIS[env]
    key, password = secret["key"], secret["secret"]
    token_data = token_for("kis", env, key, password)
    token = token_data.get("access_token")
    if not token: raise LabError("토큰이 응답에 없습니다")
    if check == "auth": return [token_data], "POST /oauth2/tokenP", 1
    account = secret.get("account", "")
    if not re.fullmatch(r"\d{8}-\d{2}", account): raise LabError("한국투자증권 계좌는 8자리-2자리로 입력하세요")
    cano, product = account.split("-")
    headers = {"authorization": "Bearer " + token, "appkey": key, "appsecret": password, "custtype": "P"}
    shared = {"CANO": cano, "ACNT_PRDT_CD": product}
    today = dt.date.today()
    start = (today - dt.timedelta(days=7)).strftime("%Y%m%d")
    end = today.strftime("%Y%m%d")
    real = env == "real"
    if check in ("account", "holdings", "cash"):
        path = "/uapi/domestic-stock/v1/trading/inquire-balance"
        tr_id = "TTTC8434R" if real else "VTTC8434R"
        params = dict(shared, AFHR_FLPR_YN="N", OFL_YN="", INQR_DVSN="02", UNPR_DVSN="01", FUND_STTL_ICLD_YN="N", FNCG_AMT_AUTO_RDPT_YN="N", PRCS_DVSN="00", CTX_AREA_FK100="", CTX_AREA_NK100="")
    elif check == "kr_price":
        path, tr_id = "/uapi/domestic-stock/v1/quotations/inquire-price", "FHKST01010100"
        params = {"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": symbol or "005930"}
    elif check == "us_price":
        path, tr_id = "/uapi/overseas-price/v1/quotations/price", "HHDFS00000300"
        params = {"AUTH": "", "EXCD": "NAS", "SYMB": symbol or "AAPL"}
    elif check == "orders":
        path = "/uapi/domestic-stock/v1/trading/inquire-daily-ccld"
        tr_id = "TTTC0081R" if real else "VTTC0081R"
        params = dict(shared, INQR_STRT_DT=start, INQR_END_DT=end, SLL_BUY_DVSN_CD="00", PDNO="", CCLD_DVSN="00", INQR_DVSN="00", INQR_DVSN_3="00", ORD_GNO_BRNO="", ODNO="", INQR_DVSN_1="", CTX_AREA_FK100="", CTX_AREA_NK100="", EXCG_ID_DVSN_CD="ALL")
    elif check == "transactions":
        path = "/uapi/overseas-stock/v1/trading/inquire-ccnl"
        tr_id = "TTTS3035R" if real else "VTTS3035R"
        params = dict(shared, PDNO="%" if real else "", ORD_STRT_DT=start, ORD_END_DT=end, SLL_BUY_DVSN="00", CCLD_NCCS_DVSN="00", OVRS_EXCG_CD="%" if real else "", SORT_SQN="DS", ORD_DT="", ORD_GNO_BRNO="", ODNO="", CTX_AREA_NK200="", CTX_AREA_FK200="")
    elif check == "fx":
        data = kis_integrated_margin(profile, secret)
        return [data], "GET /uapi/domestic-stock/v1/trading/intgr-margin", 1
    else: raise LabError("지원하지 않는 조회")
    items = []
    for _ in range(pages):
        headers["tr_id"] = tr_id
        _, response_headers, data = authorized_get("kis", env, key, password, base, path, headers, params)
        items.append(data)
        if data.get("rt_cd") != "0": raise LabError("증권사 업무 오류: " + str(data.get("msg_cd", "코드 없음")))
        cont = next((v for k, v in response_headers.items() if k.lower() == "tr_cont"), "")
        if cont not in ("M", "F"): break
        suffix = "200" if check == "transactions" else "100"
        fk, nk = data.get("ctx_area_fk" + suffix), data.get("ctx_area_nk" + suffix)
        if not nk: raise LabError("연속조회 커서가 없어 잔고가 불완전합니다")
        if len(items) == pages: raise LabError("연속조회 페이지 한도에 도달해 잔고가 불완전합니다")
        params["CTX_AREA_FK" + suffix], params["CTX_AREA_NK" + suffix] = fk or "", nk
        headers["tr_cont"] = "N"
    if check == "holdings":
        domestic = items[0]
        if len(items) > 1:
            domestic = dict(domestic)
            domestic["output1"] = [position for page in items for position in page.get("output1", [])]
        us_path = "/uapi/overseas-stock/v1/trading/inquire-balance"
        headers["tr_id"] = "TTTS3012R" if real else "VTTS3012R"
        headers.pop("tr_cont", None)
        us_pages = []
        for exchange in (("NASD",) if real else ("NASD", "NYSE", "AMEX")):
            us_params = dict(shared, OVRS_EXCG_CD=exchange, TR_CRCY_CD="USD", CTX_AREA_FK200="", CTX_AREA_NK200="")
            for page in range(20):
                _, response_headers, us_page = authorized_get("kis", env, key, password, base, us_path, headers, us_params)
                if us_page.get("rt_cd") != "0": raise LabError("미국 잔고 조회 오류: " + str(us_page.get("msg_cd", "코드 없음")))
                us_pages.append(us_page)
                cont = next((v for k, v in response_headers.items() if k.lower() == "tr_cont"), "")
                nk = us_page.get("ctx_area_nk200")
                if cont not in ("M", "F"): break
                if not nk: raise LabError("미국 잔고 연속조회 커서가 없습니다")
                if page == 19: raise LabError("미국 잔고 연속조회 한도에 도달했습니다")
                us_params["CTX_AREA_FK200"] = us_page.get("ctx_area_fk200") or ""
                us_params["CTX_AREA_NK200"] = nk
                headers["tr_cont"] = "N"
            headers.pop("tr_cont", None)
        us_data = dict(us_pages[0])
        us_data["output1"] = [position for page in us_pages for position in page.get("output1", [])]
        items = [{"domestic": domestic, "us": us_data}]
        path += " + " + us_path
    return items, "GET " + path, len(items)


def kis_foreign_margin(profile, secret):
    """Read currency-specific KIS deposits, unsettled amounts and reference FX."""
    if profile["environment"] != "real":
        raise LabError("해외증거금 통화별조회는 실전 계좌에서만 검증했습니다")
    account = secret.get("account", "")
    if not re.fullmatch(r"\d{8}-\d{2}", account):
        raise LabError("한국투자증권 계좌 형식 오류")
    cano, product = account.split("-")
    token = token_for("kis", "real", secret["key"], secret["secret"])["access_token"]
    headers = {"authorization": "Bearer " + token, "appkey": secret["key"],
               "appsecret": secret["secret"], "custtype": "P", "tr_id": "TTTC2101R"}
    _, _, data = authorized_get("kis", "real", secret["key"], secret["secret"], KIS["real"], "/uapi/overseas-stock/v1/trading/foreign-margin",
                         headers, {"CANO": cano, "ACNT_PRDT_CD": product})
    if data.get("rt_cd") != "0" or not isinstance(data.get("output"), list):
        raise LabError("해외증거금 통화별조회 응답 오류")
    return data


def kis_integrated_margin(profile, secret):
    if profile["environment"] != "real":
        raise LabError("통합증거금 현황은 실전 계좌에서만 검증했습니다")
    account = secret.get("account", "")
    if not re.fullmatch(r"\d{8}-\d{2}", account):
        raise LabError("한국투자증권 계좌 형식 오류")
    cano, product = account.split("-")
    token = token_for("kis", "real", secret["key"], secret["secret"])["access_token"]
    headers = {"authorization": "Bearer " + token, "appkey": secret["key"],
               "appsecret": secret["secret"], "custtype": "P", "tr_id": "TTTC0869R"}
    _, _, data = authorized_get("kis", "real", secret["key"], secret["secret"], KIS["real"], "/uapi/domestic-stock/v1/trading/intgr-margin",
                         headers, {"CANO": cano, "ACNT_PRDT_CD": product,
                                   "CMA_EVLU_AMT_ICLD_YN": "N", "WCRC_FRCR_DVSN_CD": "01",
                                   "FWEX_CTRT_FRCR_DVSN_CD": "01"})
    if data.get("rt_cd") != "0" or not isinstance(data.get("output"), dict):
        raise LabError("통합증거금 현황 응답 오류")
    return data


def run_check(profile, secret, check, symbol="", pages=1):
    if check not in CHECKS: raise LabError("지원하지 않는 조회")
    if not 1 <= pages <= 3: raise LabError("페이지 수는 1~3입니다")
    if symbol and not re.fullmatch(r"[A-Za-z0-9.\-]{1,16}", symbol): raise LabError("종목 코드 형식 오류")
    if not secret.get("key") or not secret.get("secret"):
        return {"state": "live_pending", "message": "실제 키가 없어 실호출 대기 중입니다"}
    items, endpoint, count = (_toss if profile["broker"] == "toss" else _kis)(profile, secret, check, symbol, pages)
    return {"state": "live_verified", "endpoint": endpoint, "pages": count,
            "fields": inspect(items[0]), "note": "자료형은 실제 응답 기준. 단위 추정은 확인 필요. 모든 값은 가렸습니다."}
