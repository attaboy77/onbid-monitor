"""
법원경매 매각결과 수집기 — 낙찰가 ÷ 최저가 실측 자료
=====================================================

가정낙찰가 상한(onbid_collect2.MIN_PRICE_CAP = 1.3)을 실측으로 정하려고, 실제로 팔린 물건의
(최저가, 낙찰가, 유찰횟수, 용도, 지역, 매각일) 을 모은다. 상세 API 의 기일내역은 낙찰가(dspslAmt)를
비워 두므로 '매각결과검색' 화면(PGJ158M01 → PGJ158M02)의 응답을 쓴다.

    POST /pgj/pgjsearch/selectDspslSchdRsltSrch.on
    body: 물건상세검색과 같은 모양 (court_collect.search_body) + pgmId PGJ158M01 · statNum 3 ·
          auctnGdsStatCd 02(매각만) · bidBgngYmd~bidEndYmd (매각기일 범위)

알아낸 규칙 (2026-12-12 조사)
- 기간을 안 주면 최근 1주만 나온다. 기간을 주면 그 범위의 매각기일. 끝난 사건은 몇 주 뒤 빠져서
  과거는 6~7주 정도만 제대로 남는다 → 처음 한 번 넉넉히 받고(--backfill) 그다음 날마다 쌓는다.
- 행은 목록 단위다 (일괄매각이면 한 물건이 여러 행, 낙찰가는 같다). 물건+매각기일 단위로 묶는다.
- minmaePrice 는 그 매각 회차의 최저가, yuchalCnt 는 그 매각 전 유찰 횟수, maeAmt 가 낙찰가.
- pageSize 는 50까지. 1 은 0건이 나온다. 전체 건수는 1쪽 응답에만 있다.

이름 차단
---------
응답의 글자 칸(물건비고 mulBigo, 주소 maejibun·convAddr·printSt, 법원 이름 …)에는 임차인 실명이
섞일 수 있다. 그래서 아래 FIELDS 에 적은 숫자·코드 칸만 꺼내 담고, 저장 직전 validate() 가
키·값 모두 정해진 형식(숫자, 영문·숫자 코드)인지, 한글이 하나도 없는지 검사한다. 걸리면 쓰지 않는다.
지역·용도·법원은 코드로만 담는다.

실행
----
    python court_sales.py              날마다: 최근 DAILY_DAYS 일
    python court_sales.py --backfill   처음 한 번: 오늘부터 BACKFILL_DAYS 일 전까지

산출물
------
    data/court_sales_cache.json   {"법원코드|사건번호(숫자)|물건번호|매각기일": {...숫자·코드...}}
"""

import json
import re
import sys
import time
from datetime import timedelta
from pathlib import Path

import requests

import kst
from court_collect import BASE_URL, HEADERS, search_body

OUT_DIR = Path(__file__).resolve().parent / "data"
CACHE_PATH = OUT_DIR / "court_sales_cache.json"
URL = BASE_URL + "/pgj/pgjsearch/selectDspslSchdRsltSrch.on"
SUBMISSION = "mf_wfm_mainFrame_sbm_selectDspslRsltSrch"
REFERER = BASE_URL + "/pgj/index.on?w2xPath=/pgj/ui/pgj100/PGJ158M01.xml"

PAGE_SIZE = 50
SOLD = "02"                 # AUCTN_GDS_STAT_CD 02 매각 (응답의 상태는 04 매각허가결정 · 05 매각불허가결정 등)
DAILY_DAYS = 7              # 날마다 다시 보는 기간 (결과는 매각기일 다음날부터 올라오고, 늦게 입력되는 법원도 있다)
BACKFILL_DAYS = 183         # 처음 한 번 받는 기간 (실제로는 6~7주 앞까지만 제대로 남아 있다)
REQUEST_GAP = 1.0           # 요청 사이 쉬는 초
REQUEST_TIMEOUT = (15, 60)

# 지역 × 용도 (court_collect.TARGETS 와 같은 지역, 상가 21100 · 주택 20100)
# 시군구 칸(sgg)은 법원 자체 코드다: 고양 덕양구 471 · 일산동구 285 · 일산서구 287.
# 행정 통계 코드(덕양 281 / 41281)로 질의하거나 세면 0건이 나온다 — 덕양구 기록은 sgg "471" 로 찾아야 한다.
TARGETS = [("11", ""), ("41", "471"), ("41", "285"), ("41", "287")]
USAGES = ["21100", "20100"]

# 저장할 칸: 응답 키 → (저장 이름, 종류). 종류 int 는 정수, code 는 영문·숫자 코드. 이 밖의 칸은 담지 않는다.
FIELDS = {
    "maeGiil": ("date", "code"),         # 매각기일 YYYYMMDD
    "maegyuljGiil": ("decision", "code"),  # 매각결정기일
    "mulStatcd": ("stat", "code"),       # 물건상태 AUCTN_GDS_STAT_CD (04 매각허가결정, 05 매각불허가결정 …)
    "yuchalCnt": ("failed", "int"),      # 그 매각 전 유찰 횟수
    "minmaePrice": ("min", "int"),       # 그 매각 회차의 최저매각가
    "maeAmt": ("amt", "int"),            # 낙찰가
    "gamevalAmt": ("appr", "int"),       # 감정가
    "lclsUtilCd": ("lcl", "code"),       # 용도 대·중·소분류 코드
    "mclsUtilCd": ("mcl", "code"),
    "sclsUtilCd": ("scl", "code"),
    "daepyoSidoCd": ("sd", "code"),      # 소재지 시도·시군구·읍면동 코드
    "daepyoSiguCd": ("sgg", "code"),
    "daepyoDongCd": ("emd", "code"),
    "mokGbncd": ("mok", "code"),         # 목록구분 01 토지 · 02 건물 · 03 집합건물
}
STORED_KEYS = {name for name, _ in FIELDS.values()} | {"court", "case", "item", "seen", "used"}
INT_KEYS = {name for name, kind in FIELDS.values() if kind == "int"} | {"item"}
CODE_RE = re.compile(r"[0-9A-Za-z]{0,20}")
DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
KEY_RE = re.compile(r"[A-Z0-9]{1,10}\|\d{8,20}\|\d{1,4}\|\d{8}")
KEEP_DAYS = 800             # 이만큼 안 보인 기록은 지운다 (2년 넘게 쌓는다)


def request_body(sd, sgg, mcl, page, start, end):
    """물건상세검색 본문에 매각결과검색 값을 덮어쓴다."""
    body = search_body({"sd": sd, "sgg": sgg}, {"mcl": mcl, "max_min_price": ""}, page, start, end)
    body["dma_pageInfo"]["pageSize"] = PAGE_SIZE
    body["dma_srchGdsDtlSrchInfo"].update({
        "pgmId": "PGJ158M01", "statNum": "3", "cortStDvs": "2", "auctnGdsStatCd": SOLD,
        "dspslAmtMin": "", "dspslAmtMax": "", "lwsDspslPrcMax": "",
    })
    return body


class Fetcher:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update(HEADERS)
        self.requests = 0

    def page(self, sd, sgg, mcl, page, start, end):
        for attempt, wait in enumerate((10, 30, None), 1):
            try:
                r = self.s.post(URL, json=request_body(sd, sgg, mcl, page, start, end),
                                headers={"submissionid": SUBMISSION, "Referer": REFERER}, timeout=REQUEST_TIMEOUT)
                self.requests += 1
                time.sleep(REQUEST_GAP)
                if r.status_code < 500:
                    r.raise_for_status()
                    data = r.json().get("data") or {}
                    total = int((data.get("dma_pageInfo") or {}).get("totalCnt") or 0)
                    return total, data.get("dlt_srchResult") or []
                err = requests.HTTPError(f"HTTP {r.status_code}")
            except (requests.ConnectionError, requests.Timeout) as exc:
                err = exc
            if wait is None:
                raise err
            print(f"    ! 요청 실패 ({type(err).__name__}), {wait}초 뒤 재시도 {attempt}")
            time.sleep(wait)

    def region(self, sd, sgg, mcl, start, end):
        """한 지역·용도의 매각 행 전부. 전체 건수는 1쪽 응답에만 있다."""
        total, rows = self.page(sd, sgg, mcl, 1, start, end)
        page = 1
        while len(rows) < total:
            page += 1
            _, more = self.page(sd, sgg, mcl, page, start, end)
            if not more:
                break
            rows += more
        return total, rows


def _int(value):
    text = str(value if value is not None else "").strip()
    return int(text) if text.isdigit() else None


def _code(value):
    text = str(value if value is not None else "").strip()
    return text if CODE_RE.fullmatch(text) else None


def record_of(row):
    """응답 한 행 → (키, 숫자·코드만 담은 기록). 키를 만들 수 없으면 (None, None).

    FIELDS 에 없는 칸은 보지도 않는다. 값이 형식에 안 맞으면 None 으로 둔다 (글자가 섞여 들어오지 않게).
    """
    court, case, item, date = _code(row.get("boCd")), _int(row.get("saNo")), _int(row.get("maemulSer")), _code(row.get("maeGiil"))
    if not court or case is None or item is None or not date or not re.fullmatch(r"\d{8}", date):
        return None, None
    rec = {"court": court, "case": str(case), "item": item}
    for src, (name, kind) in FIELDS.items():
        rec[name] = _int(row.get(src)) if kind == "int" else _code(row.get(src))
    if not rec.get("amt"):
        rec["amt"] = None
    return f"{court}|{case}|{item}|{date}", rec


def merge(cache, rows, today):
    """행을 물건+매각기일 단위로 묶어 캐시에 넣는다. 일괄매각은 건물 행(목록구분 02·03)의 용도를 쓴다.

    돌려주는 것: (새로 들어온 수, 갱신된 수)
    """
    groups = {}
    for row in rows:
        key, rec = record_of(row)
        if key is None:
            continue
        prev = groups.get(key)
        # 건물 행을 우선 (토지 행 01 은 용도가 '대지' 같은 것이라 물건 용도로 맞지 않다)
        if prev is None or (prev.get("mok") == "01" and rec.get("mok") != "01"):
            groups[key] = rec
    added = updated = 0
    for key, rec in groups.items():
        old = cache.get(key)
        rec["seen"] = old.get("seen", today) if old else today
        rec["used"] = today
        if old is None:
            added += 1
        elif {k: v for k, v in old.items() if k not in ("seen", "used")} != {k: v for k, v in rec.items() if k not in ("seen", "used")}:
            updated += 1
        cache[key] = rec
    return added, updated


def validate(cache):
    """캐시가 정해진 키·형식(숫자, 영문·숫자 코드, 날짜)만 담고 한글이 하나도 없는지. 문제 목록."""
    problems = []
    if not isinstance(cache, dict):
        return ["최상위가 객체가 아님"]
    text = json.dumps(cache, ensure_ascii=False)
    if re.search(r"[가-힣ㄱ-ㅎㅏ-ㅣ]", text):
        problems.append("한글이 들어 있음")
    for n, (key, rec) in enumerate(cache.items()):
        where = f"항목 {n}"
        if not KEY_RE.fullmatch(str(key)):
            problems.append(f"{where}: 키 형식이 다름")
        if not isinstance(rec, dict) or set(rec) - STORED_KEYS:
            problems.append(f"{where}: 허용되지 않은 키")
            continue
        for k, v in rec.items():
            if v is None:
                continue
            if k in INT_KEYS:
                ok = isinstance(v, int) and not isinstance(v, bool)
            elif k in ("seen", "used"):
                ok = isinstance(v, str) and bool(DAY_RE.fullmatch(v))
            else:
                ok = isinstance(v, str) and bool(CODE_RE.fullmatch(v))
            if not ok:
                problems.append(f"{where}: '{k}' 형식이 다름")
                break
    return problems


def load():
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def cache_text(cache):
    return json.dumps(cache, ensure_ascii=False, indent=0, sort_keys=True) + "\n"


def collect(days, cache=None, fetcher=None):
    today = kst.today()
    start_d = kst.now().date() - timedelta(days=days)
    start, end = start_d.strftime("%Y%m%d"), kst.now().date().strftime("%Y%m%d")
    cache = load() if cache is None else cache
    fetcher = fetcher or Fetcher()
    print(f"매각결과 {start} ~ {end} (매각만)")
    added = updated = 0
    for sd, sgg in TARGETS:
        for mcl in USAGES:
            total, rows = fetcher.region(sd, sgg, mcl, start, end)
            a, u = merge(cache, rows, today)
            added, updated = added + a, updated + u
            print(f"  {sd}-{sgg or '전체'} {mcl}: {total}행 → 새 기록 {a} · 갱신 {u}")
    cutoff = (kst.now() - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    cache = {k: v for k, v in cache.items() if v.get("used", "") >= cutoff}
    print(f"  요청 {fetcher.requests}번 · 새 기록 {added} · 갱신 {updated} · 캐시 {len(cache)}건")
    return cache


def main():
    days = BACKFILL_DAYS if "--backfill" in sys.argv else DAILY_DAYS
    cache = collect(days)
    problems = validate(json.loads(cache_text(cache)))
    if problems:
        from name_guard import report
        report([f"{CACHE_PATH.name} {p}" for p in problems])
        sys.exit("매각결과 캐시에 허용되지 않은 값이 있어 쓰지 않았습니다.")
    CACHE_PATH.write_text(cache_text(cache), encoding="utf-8")
    print(f"{CACHE_PATH} 에 저장했습니다.")


if __name__ == "__main__":
    main()
