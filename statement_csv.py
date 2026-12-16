"""Strict Korean cash statement adapter. Ignore names, account numbers and memos."""
from datetime import datetime
from decimal import Decimal
import re

TYPES = {
    "입금": "DEPOSIT", "출금": "WITHDRAWAL", "이체입금": "TRANSFER_IN",
    "이체출금": "TRANSFER_OUT", "대체입금": "TRANSFER_IN", "대체출금": "TRANSFER_OUT",
    "환전입금": "EXCHANGE_IN", "환전출금": "EXCHANGE_OUT",
    "배당금": "DIVIDEND", "배당금입금": "DIVIDEND", "이자": "INTEREST",
    "예탁금이용료": "INTEREST", "수수료": "FEE", "세금": "TAX", "원천징수세": "TAX",
}
OUT = {"WITHDRAWAL", "TRANSFER_OUT", "EXCHANGE_OUT", "FEE", "TAX"}


def number(value):
    value = value.strip()
    if not re.fullmatch(r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:[.][0-9]+)?", value):
        raise ValueError("금액 형식 오류")
    return Decimal(value.replace(",", ""))


def convert(row):
    def field(*keys):
        values = [row[key].strip() for key in keys if row.get(key, "").strip()]
        if len(values) != 1:
            raise ValueError("필수 열 누락 또는 모호한 열")
        return values[0]

    raw = field("거래일자", "거래일", "일자")
    day = datetime.strptime(re.sub(r"[-./]", "", raw), "%Y%m%d").date()
    kind = TYPES.get(field("거래구분", "거래유형", "거래명", "거래내용").replace(" ", ""))
    currency = field("통화", "통화코드", "거래통화").upper()
    if not kind or currency not in ("KRW", "USD"):
        raise ValueError("현금성 거래 구분 또는 통화 확인 필요")
    incoming = number(row.get("입금액") or "0")
    outgoing = number(row.get("출금액") or "0")
    if incoming or outgoing:
        if min(incoming, outgoing) < 0 or (incoming and outgoing) or bool(outgoing) != (kind in OUT):
            raise ValueError("입출금 방향 오류")
        amount = incoming - outgoing
    else:
        amount = number(field("정산금액", "거래금액", "금액"))
        if amount < 0 and kind not in OUT:
            raise ValueError("현금 방향 오류")
        if kind in OUT:
            amount = -abs(amount)
    if not amount:
        raise ValueError("금액 확인 필요")
    return dict(day=day.isoformat(), kind=kind, currency=currency,
                symbol=row.get("종목코드", "").strip().upper(), quantity="", amount=str(amount))
