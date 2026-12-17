"""Optional public observations. Fixed URL, no account or watchlist parameters."""
import csv
from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO, StringIO
from threading import Lock
import time
import urllib.request
import zipfile

SERIES = ("DGS2","DGS10","VIXCLS","BAMLH0A0HYM2","WALCL")
URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=" + ",".join(SERIES)
limit = 4_000_000
lock = Lock()
cached = {}
retry = 0


def parse(raw):
    result = {}
    if len(raw)>limit:
        raise ValueError
    files = [raw]
    if raw.startswith(b"PK"):
        with zipfile.ZipFile(BytesIO(raw)) as archive:
            if len(archive.infolist())>10 or sum(f.file_size for f in archive.infolist())>limit:
                raise ValueError
            files = [archive.read(f) for f in archive.infolist() if f.filename.endswith(".csv")]
    for content in files:
        for row in csv.DictReader(StringIO(content.decode("utf-8-sig"))):
            day = date.fromisoformat(row["observation_date"])
            if day>datetime.now(timezone.utc).date():
                continue
            for key in SERIES:
                if row.get(key) in ("",None,"."):
                    continue
                value = Decimal(row[key])
                if value.is_finite() and (key not in result or str(day)>result[key]["day"]):
                    result[key] = dict(day=str(day),value=str(value))
    if not result:
        raise ValueError
    return result


def observations():
    global cached,retry
    with lock:
        if time.monotonic()>=retry:
            try:
                with urllib.request.urlopen(URL,timeout=30) as response:
                    values = parse(response.read(limit+1))
                cached = dict(values=values,at=datetime.now(timezone.utc).isoformat(),failed=False)
                retry = time.monotonic()+21600
            except Exception:
                cached = dict(cached,failed=True)
                retry = time.monotonic()+600
        return cached
