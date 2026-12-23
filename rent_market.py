"""
주택 전월세 실거래가 수집·캐시와 물건별 매칭
============================================

    python rent_market.py               최근 목록 날짜로 받고 맞춘다
    python rent_market.py 2026-12-22    날짜 지정
    python rent_market.py --match-only  API 를 부르지 않고 캐시로 맞추기만 한다

API
---
    https://apis.data.go.kr/1613000/RTMSDataSvc{RH,Apt,SH}Rent (국토교통부 전월세 실거래가, 키는 ONBID_KEY)
      RH 연립다세대 · Apt 아파트 · SH 단독다가구. 오피스텔은 주택 수집 조건에 없어 받지 않는다 (2026-12-22 결정).
      한 번에 1000건까지 온다. 동·호는 없고, 단독다가구는 지번이 없고 면적이 연면적(계약면적)이다.

지역코드는 표준 법정동코드 앞 5자리 (REGIONS)
---------------------------------------------
    법원 시군구 코드를 쓰면 안 된다. 덕양구는 41281 인데 법원은 41471 이고, 41471 로 부르면
    오류가 아니라 '정상, 0건' 이 온다 (2026-12-22 확인). 그래서 지난 달이 통째로 0건이면 오류로 본다.
    물건 쪽 코드는 pnu.eum_pnu 로 표준 코드로 바꿔 맞춘다.

캐시: data/rent/{지역코드}/{계약년월}.json
------------------------------------------
    {"RH": {"내유동": [[지번, 전용면적, 층, 보증금(만원), 월세(만원), 계약일, 구분, 공공임대(0/1), 건축연도], …]}, "Apt": …, "SH": …}
    원본 거래는 커밋하지 않는다 (.gitignore). 저장소가 공개라 지번·면적·층·금액·계약일이 모이면 특정 세대의
    임대차 조건이 된다. GitHub Actions 캐시로만 넘기고, 캐시가 없으면 12개월을 다시 받는다.
    커밋하는 것은 물건별 집계(data/rent_match_날짜.csv)뿐이고, 거래가 MIN_SHOWN(3)건 미만이면 금액을 비운다.
    받은 날은 data/rent/index.json 에 따로 둔다 (자료가 그대로면 월 파일이 바뀌지 않는다).
    전환율을 곱하지 않은 원본만 둔다. 전환율이 바뀌어도 다시 받을 필요가 없다.
    건물명은 두지 않고 공공임대로 보이는지만 남긴다 (시세보다 훨씬 싸서 매칭에서 뺀다).
    최근 REFRESH_MONTHS(3)개월만 날마다 다시 받는다 (계약 후 30일 안에 신고하므로 뒤늦게 는다).
    그 전 달은 3개월 창을 벗어난 뒤에 받은 적이 있으면 다시 받지 않는다 (due).

연결을 재사용한다 (Client)
--------------------------
    2026-12-22 Actions 실행에서 336개 중 9개만 받았다 (RemoteDisconnected). 같은 요청을 조건만 바꿔 재 보니
      Actions 새 연결 · 0.3초 간격   24/72 실패      Actions 새 연결 · 1.5초 간격   19/36 실패
      Actions 새 연결 · 동시 4개      3/72 실패      Actions 연결 재사용 · 0.3초     1/72 실패
      내 PC 는 네 조건 모두           0/288 실패
    요청 속도나 동시성이 아니라 러너에서 새 연결을 열 때 끊긴다 (늘 10.35초 멈췄다가 끊김). 스레드마다 연결을
    하나씩 열어 두고 쓰고, 끊기면 간격을 늘려 다시 연다.

못 받은 날은 지난 결과를 그대로 둔다 (gate)
--------------------------------------------
    받은 비율이 MIN_RATE(80%) 아래거나, 캐시에 MIN_MONTHS(10)개월이 안 되는 지역이 있으면 rent_match CSV 를 새로 쓰지
    않고 종료 코드 1 로 끝낸다. 결과는 data/rent_status.json 에 남겨 사이트 머리말과 텔레그램(rent_alert.py)이 알린다.

실제 월세와 전세 환산을 섞지 않는다
-----------------------------------
    월세 > 0 이면 실제 월세, 월세 0 이고 보증금만 있으면 전세다. 건수·중앙값 칸이 따로 있다.
    월세 거래의 보증금도 필요월세(보증금 0 가정)와 맞추려고 전환율로 환산해 더한다.
    판정은 실제 월세가 MIN_DEALS(5)건 이상이면 그것만으로 하고, 모자랄 때만 전세 환산분을 보탠다.
    '월세액만판정' 은 보증금을 빼고 실제 월세 거래의 월세액 중앙값만 필요월세와 견준 것이다.
    '전세제외판정' 은 전세 환산분을 빼고 다시 본 판정이다.

    전환율은 두 군데에 들어간다: (가) 전세 거래의 환산, (나) 월세 거래의 보증금 환산.
    '전세제외판정' 은 (가) 만 뺀다. 월세가 MIN_DEALS 건 이상이면 (가) 는 처음부터 계산에 없으므로 두 판정은
    늘 같다 (구조상 같은 것이지 우연이 아니다). 둘이 다를 수 있는 것은 월세가 모자란 물건뿐이고, 그런 물건이
    같게 나온 것은 그때의 전환율·필요월세에서 그랬을 뿐이다.
    그러니 두 판정이 같다고 전환율과 무관한 것이 아니다. (나) 는 모든 물건의 시세를 움직인다.
    2026-12-22 실측 (80건, 그중 월세 모자란 물건 1건): 전세 쪽 전환율만 ±4%p → 판정 변화 0건,
    보증금 쪽만 -1%p → 2건, -2%p → 7건, +1.93%p → 6건. 전환율과 상관없는 판정은 '월세액만판정' 이다.

건축연도: 같은 동이라도 신축과 구축의 월세가 크게 다르다
--------------------------------------------------------
    같은 동 연립 30~60㎡ 에서 2015년 이후 건물의 ㎡당 월세가 2000년 이전 건물의 1.48배다 (147개 동 중앙값).
    물건의 건축연도를 알고, 같은 동에서 ±YEAR_TOL(10)년인 실제 월세가 MIN_DEALS 건 이상이면 그 거래만 쓴다.
    아니면 연도를 가리지 않고 '건축연도반영' 에 까닭을 적는다 (YEAR_* 상수).
    물건의 연도는 건축물대장 사용승인일, 없으면 같은 지번 거래의 건축연도 (item_year).

인수보증금을 넣은 판정과 넣지 않은 판정
----------------------------------------
    '시세판정' 은 낙찰가만으로 계산한 필요월세와, '보증금포함판정' 은 (낙찰가 + 인수보증금) 으로 다시 계산한
    필요월세('보증금포함필요월세')와 견준 것이다. 기존 필요월세 칸과 순위는 건드리지 않는다.
    떠안을 보증금이 없다고 확인된 것이 아니면 충족·미달 대신 '판정 보류' 로 두고 '보류사유' 를 적는다 (hold_reason).
      공매: 매각물건명세서 같은 확인 자료가 없어 일괄 보류. 위험 표시가 없는 것이지 없다고 확인된 것이 아니다.
      경매: 임차인·인수위험이 있는데 금액을 모르거나, 명세서를 아직 확인하지 못한 물건.
    시세와 필요월세의 차이가 NEAR(5%) 이내면 충족이든 미달이든 '경계' 다 (중앙값 추정 오차 안).

전월세전환율: data/jeonse_rates.json (수동 입력)
------------------------------------------------
    기준월을 숫자와 함께 둔다. 기준월이 RATE_STALE_MONTHS(6)개월보다 낡으면 실행할 때마다 경고한다 (rate_stale).
"""

import json
import re
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import pandas as pd
import requests

import kst
import bldg_register
from bldg_register import ApiError, api_key, mask_key
from court_rights import deposit_unknown
from onbid_collect2 import CATEGORIES, required_monthly_rent
from onbid_telegram import is_court, is_missing, is_unverified
from pnu import bjd_codes, eum_pnu

DATA = Path(__file__).parent / "data"
CACHE_DIR = DATA / "rent"
INDEX_PATH = CACHE_DIR / "index.json"
RATES_PATH = DATA / "jeonse_rates.json"
STATUS_PATH = DATA / "rent_status.json"

ENDPOINT = "https://apis.data.go.kr/1613000/RTMSDataSvc{0}Rent/getRTMSDataSvc{0}Rent"
KINDS = {"RH": "연립다세대", "Apt": "아파트", "SH": "단독다가구"}
USE_KIND = {"다세대주택": "RH", "연립주택": "RH", "아파트": "Apt", "단독주택": "SH", "다가구주택": "SH"}

# 표준 법정동코드 앞 5자리 (2026-12-22 확정: 서울 25구 + 고양 3구)
REGIONS = ("11110 11140 11170 11200 11215 11230 11260 11290 11305 11320 11350 11380 11410 11440 11470 11500 "
           "11530 11545 11560 11590 11620 11650 11680 11710 11740 41281 41285 41287").split()
# 부동산원 권역: 강북지역 14개 구. 나머지 서울은 강남지역.
SEOUL_NORTH = set("11110 11140 11170 11200 11215 11230 11260 11290 11305 11320 11350 11380 11410 11440".split())

MONTHS = 12
REFRESH_MONTHS = 3
PAGE_ROWS = 1000
TIMEOUT = (10, 40)          # (연결, 응답) 초
UNREACHABLE_AFTER = 15      # 응답이 하나도 없이 연결 실패만 이만큼 이어지면 사이트가 막힌 것으로 보고 멈춘다.
                            # 멀쩡한 날에도 새 연결은 셋 중 하나꼴로 끊긴다. 15번 연속은 우연으로 보기 어렵다.
RETRY_WAITS = (1, 3, 8, 15)  # 재시도 전 대기(초). 첫 시도까지 모두 5번
GAP = 0.2                   # 요청 사이 간격(초), 스레드마다
WORKERS = 3
ROUNDS = 2                  # 못 받은 달은 한 바퀴 더 돈다
TIME_LIMIT = 15 * 60        # 이 시간을 넘기면 남은 달은 다음 실행으로 미룬다 (받은 달은 캐시에 남는다)
MIN_RATE = 0.8
MIN_MONTHS = 10
CALLS_PER_RUN = 3000        # API 하나의 하루 한도 10,000 보다 넉넉히 아래

MIN_DEALS = 5
MIN_SHOWN = 3               # 거래가 이보다 적으면 중앙값이 곧 개별 계약 금액이라 적지 않는다
AREA_TOL = 0.15
YEAR_TOL = 10
NEAR = 0.05
HOLD = "판정 보류"
HOLD_ONBID, HOLD_UNKNOWN, HOLD_UNVERIFIED = "공매", "보증금 모름", "명세서 미확인"
YEAR_USED, YEAR_LOT, YEAR_UNKNOWN, YEAR_FEW = "반영", "같은 지번", "연도 모름", "거래 부족"
RATE_STALE_MONTHS = 6
# 민간임대도 '임대' 로 빠진다 (일산2차아이파크(민간임대) 136건은 시세의 0.91배라 시세에 가깝다).
# 필터를 꺼도 판정이 바뀌는 물건이 없어 그대로 둔다 (2026-12-22, 80건).
# LH 는 앞뒤가 영문자가 아닐 때만 (BETHELHOUSE 같은 이름이 걸렸다)
PUBLIC_RE = re.compile(r"임대|엘에이치(?!케이)|(?<![A-Za-z])LH(?![A-Za-z])|행복주택|장기전세", re.I)


# ---------------------------------------------------------------------------
# 달 계산 · 전환율
# ---------------------------------------------------------------------------

def add_months(ym, n):
    y, m = divmod(int(ym[:4]) * 12 + int(ym[4:]) - 1 + n, 12)
    return f"{y:04d}{m + 1:02d}"


def months(today, count=MONTHS):
    """이번 달까지 count 개월 (오래된 달부터)."""
    now = today[:4] + today[5:7]
    return [add_months(now, -i) for i in range(count - 1, -1, -1)]


def due(fetched, ym, today):
    """이 달을 (다시) 받아야 하는지. 최근 3개월은 날마다, 그 전 달은 창을 벗어난 뒤에 받은 적이 없을 때만."""
    if not fetched:
        return True
    settled = add_months(ym, REFRESH_MONTHS)
    return fetched < min(today, f"{settled[:4]}-{settled[4:]}-01")


def rate_stale(rates, today):
    """전환율 기준월이 RATE_STALE_MONTHS 보다 낡았는지. 기준월이 없거나 형식이 다르면 낡은 것으로 본다."""
    m = re.fullmatch(r"(\d{4})-(0[1-9]|1[0-2])", str((rates or {}).get("기준월") or ""))
    if not m:
        return True
    return (int(today[:4]) - int(m[1])) * 12 + int(today[5:7]) - int(m[2]) > RATE_STALE_MONTHS


def load_rates():
    return json.loads(RATES_PATH.read_text(encoding="utf-8"))


def rate_region(code):
    return "경기" if code.startswith("41") else "서울 강북지역" if code in SEOUL_NORTH else "서울 강남지역"


# ---------------------------------------------------------------------------
# 받기
# ---------------------------------------------------------------------------

def _s(v):
    return re.sub(r"\s+", " ", str(v if v is not None else "")).strip()


def _num(v):
    try:
        return float(_s(v).replace(",", ""))
    except ValueError:
        return None


def compact(kind, items):
    """응답 항목 → {동: [행]}. 보증금·월세를 못 읽는 행은 뺀다 (0 으로 두면 전세·월세가 뒤바뀐다)."""
    out = {}
    for it in items:
        area = _num(it.get("totalFloorAr" if kind == "SH" else "excluUseAr"))
        deposit, rent = _num(it.get("deposit")), _num(it.get("monthlyRent"))
        if area is None or deposit is None or rent is None:
            continue
        name = _s(it.get("aptNm") or it.get("mhouseNm"))
        floor, day, built = _num(it.get("floor")), _num(it.get("dealDay")), _num(it.get("buildYear"))
        out.setdefault(_s(it.get("umdNm")), []).append([
            _s(it.get("jibun")), round(area, 2), None if floor is None else int(floor), int(deposit), int(rent),
            None if day is None else int(day), _s(it.get("contractType")), int(bool(PUBLIC_RE.search(name))),
            None if not built else int(built)])
    # 응답 순서가 바뀌어도 파일이 바뀌지 않게 정렬한다
    return {dong: sorted(rows, key=lambda r: json.dumps(r, ensure_ascii=False)) for dong, rows in sorted(out.items())}


UNREACHABLE = "사이트 연결 불가"


class Client:
    def __init__(self, key, budget=CALLS_PER_RUN):
        self.key, self.budget, self.calls, self.retries = key, budget, 0, 0
        self.refused = 0            # 이어진 연결 실패 수 (응답이 오면 0)
        self.lock, self.local = threading.Lock(), threading.local()

    def session(self):
        if not hasattr(self.local, "session"):
            self.local.session = requests.Session()
        return self.local.session

    def page(self, kind, code, ym, page):
        params = {"serviceKey": self.key, "_type": "json", "LAWD_CD": code, "DEAL_YMD": ym,
                  "numOfRows": PAGE_ROWS, "pageNo": page}
        for wait in (*RETRY_WAITS, None):
            with self.lock:
                if self.refused >= UNREACHABLE_AFTER:
                    raise ApiError(UNREACHABLE)
                if self.calls >= self.budget:
                    raise ApiError("이번 실행 요청 한도")
                self.calls += 1
            time.sleep(GAP)
            try:
                r = self.session().get(ENDPOINT.format(kind), params=params, timeout=TIMEOUT)
                with self.lock:
                    self.refused = 0
                if r.status_code != 200:
                    raise ApiError(f"HTTP {r.status_code}")
                data = r.json()["response"]
                break
            except (requests.RequestException, ValueError, KeyError, TypeError, ApiError) as exc:
                if isinstance(exc, requests.ConnectionError):
                    with self.lock:
                        self.refused += 1
                if wait is None:
                    raise ApiError(mask_key(f"{type(exc).__name__} {exc}")[:200]) from None
                with self.lock:
                    self.retries += 1
                time.sleep(wait)
        head = data.get("header") or {}
        if str(head.get("resultCode")) not in ("000", "00"):
            raise ApiError(f"resultCode {head.get('resultCode')} {head.get('resultMsg')}")
        body = data.get("body") or {}
        items = body.get("items")
        items = items.get("item", []) if isinstance(items, dict) else []
        return ([items] if isinstance(items, dict) else items), int(body.get("totalCount") or 0)

    def month(self, kind, code, ym):
        items, total = self.page(kind, code, ym, 1)
        for p in range(2, -(-total // PAGE_ROWS) + 1):
            items = items + self.page(kind, code, ym, p)[0]
        if len(items) != total:
            raise ApiError(f"{kind}: {total}건 중 {len(items)}건만 받음")
        return items


def fetch(client, code, ym, today):
    entry, total = {}, 0
    for kind in KINDS:
        items = client.month(kind, code, ym)
        total += len(items)
        entry[kind] = compact(kind, items)
        lost = len(items) - count({kind: entry[kind]})
        if lost > len(items) * 0.05:        # 응답 칸 이름이 바뀌면 행이 조용히 사라진다
            raise ApiError(f"{kind}: {len(items)}건 중 {lost}건의 금액·면적을 못 읽음")
    if not total and ym != today[:4] + today[5:7]:
        raise ApiError("지난 달인데 0건 — 지역코드가 표준 법정동코드인지 확인")
    return entry


def cache_path(code, ym):
    return CACHE_DIR / code / f"{ym}.json"


def count(entry):
    return sum(len(rows) for dongs in entry.values() for rows in dongs.values())


def cache_text(entry):
    """동마다 한 줄 (바뀐 동만 diff 에 나온다)."""
    kinds = []
    for kind, dongs in entry.items():
        lines = [f"  {json.dumps(d, ensure_ascii=False)}: {json.dumps(rows, ensure_ascii=False, separators=(',', ':'))}"
                 for d, rows in dongs.items()]
        kinds.append(f' "{kind}": {{\n' + ",\n".join(lines) + "\n }")
    return "{\n" + ",\n".join(kinds) + "\n}\n"


def load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def collect(client, today):
    """(받은 달, 못 받은 달, 받을 달) 수."""
    started = time.monotonic()
    index = load_json(INDEX_PATH)
    window = months(today)
    jobs = [(c, ym) for ym in reversed(window) for c in REGIONS
            if not cache_path(c, ym).exists() or due(index.get(f"{c}|{ym}"), ym, today)]
    print(f"  전월세 실거래: 지역 {len(REGIONS)} × {len(window)}개월 중 받을 것 {len(jobs)}개")
    late = lambda: time.monotonic() - started > TIME_LIMIT  # noqa: E731

    def one(job):
        if late():
            return job, None, "시간 초과"
        try:
            return job, fetch(client, *job, today), ""
        except ApiError as exc:
            return job, None, str(exc)

    got, done, pending = 0, 0, jobs
    for turn in range(ROUNDS):
        failed = []
        with ThreadPoolExecutor(WORKERS) as pool:
            for (code, ym), entry, error in pool.map(one, pending):
                done += 1
                if done % 50 == 0:
                    print(f"    {done}개째 · 받음 {got} · 요청 {client.calls}번 · {time.monotonic() - started:.0f}초", flush=True)
                if entry is None:
                    failed.append((code, ym))
                    if error not in ("시간 초과", UNREACHABLE):
                        print(f"    ! {code} {ym}: {error}", flush=True)
                    continue
                got += store(code, ym, entry, index, today)
        pending = failed
        if getattr(client, "refused", 0) >= UNREACHABLE_AFTER:
            print(f"    ! 연결 실패가 {UNREACHABLE_AFTER}번 이어져 남은 수집을 멈춥니다.", flush=True)
            break
        if not pending or late():
            break
    keep = set(window)
    for path in CACHE_DIR.glob("*/*.json"):     # 12개월 창을 벗어난 달
        if re.fullmatch(r"\d{6}", path.stem) and path.stem not in keep:
            path.unlink()
    index = {k: v for k, v in sorted(index.items()) if k.split("|")[1] in keep}
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    INDEX_PATH.write_text(json.dumps(index, indent=0) + "\n", encoding="utf-8", newline="\n")
    print(f"  받음 {got}/{len(jobs)} · 실패 {len(pending)} · 요청 {client.calls}번 (재시도 {getattr(client, 'retries', 0)}) · "
          f"{time.monotonic() - started:.0f}초")
    return got, len(pending), len(jobs)


def store(code, ym, entry, index, today):
    """한 달치를 캐시에 쓴다. 썼으면 1."""
    path = cache_path(code, ym)
    old = count(load_json(path))
    if count(entry) < old / 2:          # 일부만 온 응답으로 멀쩡한 달을 덮지 않는다
        print(f"    ! {code} {ym}: {old}건 → {count(entry)}건으로 줄어 덮어쓰지 않음")
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(cache_text(entry), encoding="utf-8", newline="\n")
    index[f"{code}|{ym}"] = today
    return 1


def gate(got, total, today):
    """매칭 결과를 새로 쓰면 안 되는 까닭. 써도 되면 ''. total 이 None 이면 받기를 하지 않은 실행(--match-only)."""
    if total and got / total < MIN_RATE:
        return f"받음 {got}/{total} ({got / total:.0%})"
    short = [c for c in REGIONS if sum(cache_path(c, ym).exists() for ym in months(today)) < MIN_MONTHS]
    return f"{MIN_MONTHS}개월치가 안 되는 지역 {len(short)}곳" if short else ""


def write_status(stamp, got, total, reason):
    STATUS_PATH.write_text(json.dumps({"날짜": stamp, "받을것": total, "받음": got, "유지": bool(reason), "사유": reason},
                                      ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


# ---------------------------------------------------------------------------
# 물건 ↔ 거래
# ---------------------------------------------------------------------------

def item_place(row):
    """(지역코드, 법정동, 지번). PNU 를 표준 코드로 바꾼 뒤 읽는다. 못 하면 None."""
    p = eum_pnu(row)
    name = bjd_codes()[0].get(p[:10], "") if p else ""
    if not name:
        return None
    bun, ji = int(p[11:15]), int(p[15:19])
    return p[:5], name.split()[-1], ("산" if p[10] == "2" else "") + str(bun) + (f"-{ji}" if ji else "")


def item_area(row):
    for col in ("전유면적", "건물면적"):
        v = row.get(col)
        if not is_missing(v) and float(v) > 0:
            return float(v)
    return None


def load_deals(code, kind, window):
    """{동: [행]} (최근 12개월, 공공임대 제외)."""
    out = {}
    for ym in window:
        for dong, rows in load_json(cache_path(code, ym)).get(kind, {}).items():
            out.setdefault(dong, []).extend(r for r in rows if not r[7])
    return out


def monthly(deal, rate):
    """보증금 0 기준 월세 (만원)."""
    return deal[3] * rate / 100 / 12 + deal[4]


def verdict(values, need):
    if not values:
        return "자료없음"
    return "충족" if statistics.median(values) >= need else "미달"


def one_year(years):
    """연도들이 사실상 하나면(1년 안쪽) 그 연도, 여러 동이 섞였으면 None."""
    years = [int(y) for y in years if y and int(y) > 1900]
    return statistics.mode(years) if years and max(years) - min(years) <= 1 else None


def item_year(row, deals, jibun, bldg):
    """(건축연도, 출처). 대장에서 동을 골랐으면 그 동, 못 골랐으면 모든 동의 연도가 같을 때만."""
    found = bldg_register.lookup(bldg, row)
    if found:
        titles = [found["title"]] if found["title"] else found["main"]
        year = one_year([(t.get("사용승인일") or "")[:4] for t in titles])
        if year:
            return year, "건축물대장"
    year = one_year([d[8] for d in deals if d[0] and d[0] == jibun])
    return (year, "같은 지번 거래") if year else (None, "")


def near(values, need):
    """시세 중앙값이 필요월세의 ±5% 안인지."""
    return bool(values) and abs(statistics.median(values) / need - 1) <= NEAR + 1e-9      # 정확히 5% 도 경계


def deposit_of(row):
    v = pd.to_numeric(row.get("인수보증금"), errors="coerce")
    return 0 if pd.isna(v) else float(v)


def hold_reason(row):
    """보증금을 넣은 판정을 보류하는 까닭. 판정할 수 있으면 ''."""
    if not is_court(row):
        return HOLD_ONBID
    if deposit_unknown(row):
        return HOLD_UNKNOWN
    if not deposit_of(row) and (is_missing(row.get("권리확인")) or is_unverified(row)):
        return HOLD_UNVERIFIED
    return ""


def deposit_need(row):
    """(낙찰가 + 인수보증금) 으로 다시 계산한 필요월세 (만원). 떠안은 보증금에도 취득세를 붙인다 (보수적)."""
    if not deposit_of(row):
        return float(row["필요월세"]) / 10_000
    tax = next(c["acq_tax_rate"] for c in CATEGORIES if c["slug"] == "residential")
    return required_monthly_rent(float(row["가정낙찰가"]) + deposit_of(row), tax) / 10_000


def match(deals, jibun, area, need, rate, built=None, full_need=None, hold=""):
    """한 물건의 매칭. deals 는 같은 동의 거래, need 는 필요월세(만원), built 는 물건의 건축연도.

    full_need 는 인수보증금까지 넣은 필요월세(만원, 없으면 need), hold 는 보류 사유.
    """
    full_need = full_need or need
    similar = [d for d in deals if abs(d[1] / area - 1) <= AREA_TOL]
    lot = [d for d in similar if d[0] and d[0] == jibun]
    scope, used = ("같은 지번", lot) if sum(d[4] > 0 for d in lot) >= MIN_DEALS else ("같은 동", similar)
    year = YEAR_LOT if scope == "같은 지번" else YEAR_UNKNOWN if not built else YEAR_FEW
    if year == YEAR_FEW:
        same_age = [d for d in similar if d[8] and abs(d[8] - built) <= YEAR_TOL]
        if sum(d[4] > 0 for d in same_age) >= MIN_DEALS:
            used, year = same_age, YEAR_USED
    wolse = [monthly(d, rate) for d in used if d[4] > 0]
    jeonse = [monthly(d, rate) for d in used if d[4] == 0 and d[3] > 0]
    extra = jeonse if len(wolse) < MIN_DEALS else []
    cash = [d[4] for d in used if d[4] > 0]
    med = lambda v: round(statistics.median(v), 1) if len(v) >= MIN_SHOWN else None  # noqa: E731
    return {
        "매칭범위": scope, "건축연도반영": year, "표본건수": len(wolse) + len(extra), "실제월세건수": len(wolse), "전세건수": len(jeonse), "판정에쓴전세환산건수": len(extra),
        "실제월세_중앙값": med(wolse), "월세액_중앙값": med(cash), "전세환산_중앙값": med(jeonse), "시세월세": med(wolse + extra),
        "필요월세": round(need, 1), "시세판정": verdict(wolse + extra, need), "전세제외판정": verdict(wolse, need),
        "월세액만판정": verdict(cash, need), "경계": "Y" if near(wolse + extra, need) else "",
        "보증금포함필요월세": None if hold else round(full_need, 1),
        "보증금포함판정": HOLD if hold else verdict(wolse + extra, full_need),
        "보증금포함경계": "Y" if not hold and near(wolse + extra, full_need) else "", "보류사유": hold,
    }


def match_rows(rows, today, rates, shift=0.0, bldg=None):
    """물건별 매칭 결과. 금액은 만원. shift 는 전환율을 %p 로 움직여 보는 값."""
    window, loaded, out = months(today), {}, []
    for row in rows:
        kind, place, area = USE_KIND.get(str(row.get("용도")).strip()), item_place(row), item_area(row)
        rec = {"출처": row.get("출처"), "물건관리번호": row.get("물건관리번호"), "유형": KINDS.get(kind, "")}
        if kind is None or place is None or place[0] not in REGIONS or not area or is_missing(row.get("필요월세")):
            out.append({**rec, "시세판정": "매칭불가", "전세제외판정": "매칭불가"})
            continue
        code, dong, jibun = place
        if (code, kind) not in loaded:
            loaded[(code, kind)] = load_deals(code, kind, window)
        region = rate_region(code)
        rate = rates["전환율"][KINDS[kind]][region] + shift
        deals = loaded[(code, kind)].get(dong, [])
        built, source = item_year(row, deals, jibun, bldg or {})
        out.append({**rec, "지역코드": code, "법정동": dong, "지번": jibun, "면적": area,
                    "건축연도": built, "연도출처": source,
                    **match(deals, jibun, area, float(row["필요월세"]) / 10_000, rate, built,
                            deposit_need(row), hold_reason(row)),
                    "인수보증금": deposit_of(row) or None,
                    "보증금배수": round(deposit_of(row) / float(row["가정낙찰가"]), 2) if deposit_of(row) else None,
                    "전환율": rate, "전환율지역": region, "전환율기준월": rates["기준월"]})
    return out


def main():
    from onbid_telegram import latest_stamp, load_section
    args = [a for a in sys.argv[1:] if a != "--match-only"]
    stamp = args[0] if args else latest_stamp()
    if not stamp:
        sys.exit("data/ 에 수집 결과 CSV가 없습니다.")
    today = kst.today()
    rates = load_rates()
    if rate_stale(rates, today):
        print(f"::warning::전월세전환율 기준월({rates.get('기준월')})이 {RATE_STALE_MONTHS}개월보다 낡았습니다. "
              f"R-ONE 에서 새 값을 확인해 {RATES_PATH.name} 의 숫자와 기준월을 같이 고치세요.")
    got = total = None
    if "--match-only" not in sys.argv:
        key = api_key()
        if not key:
            sys.exit("ONBID_KEY 가 없어 전월세 실거래를 받지 못합니다.")
        got, _, total = collect(Client(key), today)
    reason = gate(got, total, today)
    write_status(stamp, got, total, reason)
    if reason:
        print(f"::error::전월세 수집 부족 — {reason}. 월세 시세 매칭을 새로 쓰지 않고 지난 결과를 그대로 둡니다.")
        sys.exit(1)
    df = load_section("residential", stamp)
    out = pd.DataFrame(match_rows(df.to_dict("records"), today, rates, bldg=load_json(bldg_register.CACHE_PATH)))
    if "건축연도" in out:
        out["건축연도"] = out["건축연도"].astype("Int64")
    if out.empty:
        print("  주택 물건이 없습니다.")
        return
    out.to_csv(DATA / f"rent_match_{stamp}.csv", index=False, encoding="utf-8-sig")
    if "건축연도반영" in out:
        print(f"  건축연도 ±{YEAR_TOL}년: {out['건축연도반영'].value_counts().to_dict()}")
    if "보증금포함판정" in out:
        print(f"  보증금 포함 판정: {out['보증금포함판정'].value_counts().to_dict()} · 보류 사유 "
              f"{out.loc[out['보류사유'].fillna('') != '', '보류사유'].value_counts().to_dict()} · "
              f"경계 {int((out['보증금포함경계'] == 'Y').sum())}건")
    print(f"  시세 매칭 {len(out)}건: {out['시세판정'].value_counts().to_dict()} · 전세 환산을 쓴 물건 "
          f"{int((out.get('판정에쓴전세환산건수', pd.Series(dtype=float)).fillna(0) > 0).sum())}건 · 전세를 빼면 판정이 달라지는 물건 "
          f"{int((out['시세판정'] != out['전세제외판정']).sum())}건")


if __name__ == "__main__":
    main()
