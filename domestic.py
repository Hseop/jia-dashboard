"""Local Korean display names. Fetch public KIS masters without portfolio parameters."""
from io import BytesIO
import json
import os
import re
import time
from threading import Lock
import urllib.request
import zipfile

_lock = Lock()
_retry = 0


def parse_master(raw, market):
    result = {}
    with zipfile.ZipFile(BytesIO(raw)) as archive:
        info = archive.getinfo(market + "_code.mst")
        if info.file_size > 8_000_000:
            raise ValueError
        for line in archive.read(info).splitlines():
            code = line[:9].strip().decode("ascii", errors="ignore")
            if not re.fullmatch(r"[A-Z0-9]{6}", code) or not line[9:21].startswith(b"KR"):
                continue
            name = line[21:61].decode("cp949", errors="ignore").strip()
            if name:
                result[code] = name
    if not result:
        raise ValueError
    return result


def names(home):
    global _retry
    path = home / "domestic-names.local.json"
    with _lock:
        try:
            data = json.loads(path.read_text(encoding="utf8"))
            if not isinstance(data,dict):
                raise ValueError
            if time.time()-path.stat().st_mtime < 86400:
                return data
        except (OSError,ValueError):
            data = {}
        if time.monotonic() < _retry:
            return data
        _retry = time.monotonic()+600
        fresh = {}
        try:
            for market in ("kospi","kosdaq"):
                url = "https://new.real.download.dws.co.kr/common/master/"+market+"_code.mst.zip"
                with urllib.request.urlopen(url,timeout=8) as response:
                    fresh.update(parse_master(response.read(4_000_000),market))
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(fresh,ensure_ascii=False),encoding="utf8")
            os.replace(tmp,path)
            return fresh
        except Exception:
            return data or fresh
