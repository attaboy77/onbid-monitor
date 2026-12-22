"""
건축물대장 (건축HUB 건축물대장정보 서비스) 캐시
=============================================

상세 페이지 '건축물대장' 칸에 쓸 표제부·전유부를 data/bldg_register_cache.json 에 지번 단위로 쌓는다.

    python bldg_register.py              오늘(가장 최근) 상세 페이지 물건 중 캐시에 없는·오래된 지번을 받는다
    python bldg_register.py 2026-12-21   날짜 지정

API
---
    https://apis.data.go.kr/1613000/BldRgstHubService/ (공공데이터포털 15134735, 키는 ONBID_KEY 를 같이 쓴다)
      getBrTitleInfo  표제부: 동마다 구조·용도·층수·면적·승강기·주차·사용승인일
      getBrExposInfo  전유부: 호마다 동명칭·호명칭·층 (면적은 없다)
      getBrExposPubuseAreaInfo  전유공용면적: 호마다 전유·공용 면적 줄들. dongNm·hoNm 으로 거를 수 있어
                      호실을 확정한 물건만 한 번씩 부른다. 거른 결과에도 다른 동의 같은 호가 섞여 오므로
                      (동명칭 없이 '102' 로 부르면 '205동 102' 가 온다) 동·호가 정확히 같은 줄만 더한다.
    활용가이드(OpenAPI활용가이드_건축HUB_건축물대장_1.0, 2024-10) 기준으로 만들었다.
      - 관리건축물대장PK 체계가 바뀌었다 (옛 '시군구코드-일련번호' → 최대 22자리 일련번호).
        PK 는 문자열로 둔다. 숫자로 두면 브라우저(JS)에서 16자리 넘는 자리가 틀어진다.
      - numOfRows 는 100 까지만 먹는다 (1000 을 줘도 100건). 전유부가 1,240호인 지번은 13번 부른다.
    필지구분(platGbCd)은 0=대지 1=산 2=블록 이다. 경매 PNU(1=일반)와 다르다. pnu.py 참고.

응답에 사람 이름이 있나
-----------------------
    2026-12-21 실제 응답의 키를 모두 봤다. 표제부·전유부 어디에도 소유자 칸이 없다
    (허가기관 부서명 pmsnoKikCdNm '주택과' 같은 것뿐). 그래도 정해 둔 칸만 골라 담고,
    글 칸(건물명·동명칭·기타용도 …)은 저장 전에 name_guard 로 검사해 걸리면 쓰지 않는다.

받는 양
-------
    하루 한도 10,000건. 한 번 실행에 지번 LOTS_PER_RUN 개, 요청 CALLS_PER_RUN 번까지만 받는다
    (경매 상세처럼 매각기일이 가까운 물건부터 조금씩). 전유부는 표제부가 '집합' 인 지번만 부른다.

전유면적은 왜 받나
------------------
    필요월세·평당필요월세·1층환산이 모두 평수로 나누는데, 그 평수의 출처가 목록 하나뿐이다
    (양지직매상가가 1,042평으로 잡혀 가짜 1위가 된 적이 있다 → 면적확인 게이트).
    대장 전유면적은 그 평수를 대조할 독립된 출처다. 지금은 상세 페이지에 대조 결과를 보여 주기만 하고
    경고·순위에는 쓰지 않는다 (area_check). 몇 건이 어긋나는지 보고 정한다.

갱신 주기: REFRESH_DAYS(90일)
----------------------------
    대장은 증축·용도변경·대수선이 있을 때만 바뀐다. 2026-12 응답의 생성일자(crtnDay)가 대부분 2022-08 이다.
    경매·공매 물건은 목록에 길어야 몇 달 있으니, 90일이면 물건 하나가 목록에 있는 동안 대부분 한 번 받고 끝난다.
    그래도 기간이 긴 물건이 바뀐 대장을 오래 보여 주지 않게 90일에 한 번은 다시 받는다.
    조회 결과가 0건인 지번은 EMPTY_REFRESH_DAYS(30일) 뒤에 다시 본다 (대장 미등재·신축 등록 대기일 수 있다).
    목록에서 KEEP_DAYS(60일) 넘게 안 나온 지번은 지운다 (다른 캐시와 같다).

호실 맞추기
-----------
    물건명에 동·층·호가 섞여 있다: '1층에이117호', '213동 1층102호', '제지1층 제101호', '지하층1100호'.
    전유부 호명칭은 'A117', 'KA1608', 'B03' 처럼 영문을 쓰기도 해서 '에이→A, 비→B …' 로 맞춰 비교한다.
    같다고 보는 조건 (하나라도 어긋나면 못 찾은 것으로 둔다. 틀린 호실은 안 보여 주는 것보다 나쁘다):
      - 호명칭이 정확히 같다 (공백·'-'·'제'·'호' 만 무시)
      - 물건명에 동이 있으면 동명칭도 같다
      - 물건명에 층이 있으면 지상/지하와 층번호도 같다
      - 위 조건을 만족하는 호가 딱 하나
    '102-107호' 처럼 여러 호를 묶은 물건은 맞추지 않는다.
    못 찾으면 상세에는 표제부(건물 전체)만 나온다.
"""

import json
import os
import re
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import requests

import kst
from name_guard import find_names_output, report
from pnu import bldg_lot

try:
    sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

ENDPOINT = "https://apis.data.go.kr/1613000/BldRgstHubService/"
CACHE_PATH = Path(__file__).parent / "data" / "bldg_register_cache.json"

REFRESH_DAYS = 90
EMPTY_REFRESH_DAYS = 30
KEEP_DAYS = 60
LOTS_PER_RUN = 30
CALLS_PER_RUN = 400
AREAS_PER_RUN = 80          # 전유공용면적: 호실 확정 물건 한 건에 한 번
PAGE_ROWS = 100             # API 최대
MAX_PAGES = 40              # 한 지번 전유부 4,000호까지. 넘으면 그 지번 전유부는 받지 않는다
TIMEOUT = 20
MAX_RETRIES = 2
# Actions 러너(미국)에서 apis.data.go.kr 로 새 연결을 열면 셋 중 하나꼴로 10초 멈췄다가 끊긴다. 간격을 늘려도 같고,
# 열린 연결을 계속 쓰면 거의 안 끊긴다 (2026-12-22 실측, rent_market.py 머리말). 그래서 연결을 재사용한다.
SESSION = requests.Session()

PYEONG = 3.3058            # onbid_add_metrics.PY_SQMS 와 같은 값 (평수 계산에 쓴 값)
LOT_KEY_RE = re.compile(r"\d{5}-\d{5}-[012]-\d{4}-\d{4}")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

# 표제부에서 담는 칸: 저장 이름 → (응답 키, 형). 이 밖의 칸은 저장하지 않는다.
TITLE_FIELDS = {
    "pk": ("mgmBldrgstPk", "pk"),
    "대장": ("regstrGbCdNm", "str"),        # 일반 / 집합
    "종류": ("regstrKindCdNm", "str"),      # 일반 / 표제부
    "주부속": ("mainAtchGbCdNm", "str"),    # 주건축물 / 부속건축물
    "동": ("dongNm", "str"),
    "건물명": ("bldNm", "str"),
    "도로명": ("newPlatPlc", "str"),
    "구조": ("strctCdNm", "str"),
    "구조상세": ("etcStrct", "str"),
    "주용도": ("mainPurpsCdNm", "str"),
    "용도상세": ("etcPurps", "str"),
    "지상": ("grndFlrCnt", "int"),
    "지하": ("ugrndFlrCnt", "int"),
    "높이": ("heit", "num"),
    "승용승강기": ("rideUseElvtCnt", "int"),
    "비상승강기": ("emgenUseElvtCnt", "int"),
    "연면적": ("totArea", "num"),
    "건축면적": ("archArea", "num"),
    "대지면적": ("platArea", "num"),
    "건폐율": ("bcRat", "num"),
    "용적률": ("vlRat", "num"),
    "세대": ("hhldCnt", "int"),
    "가구": ("fmlyCnt", "int"),
    "호": ("hoCnt", "int"),
    "허가일": ("pmsDay", "date"),
    "사용승인일": ("useAprDay", "date"),
    "내진설계": ("rserthqkDsgnApplyYn", "yn"),
}
PARKING_KEYS = ("indrMechUtcnt", "oudrMechUtcnt", "indrAutoUtcnt", "oudrAutoUtcnt")
TITLE_KEYS = set(TITLE_FIELDS) | {"주차"}
ENTRY_KEYS = {"fetched", "used", "titles", "units"}
AREA_DIFF = 0.20            # 목록 평수와 대장 전유면적이 이만큼 넘게 다르면 상세에 '다름' 으로 적는다
TEXT_KEYS = {k for k, (_, t) in TITLE_FIELDS.items() if t == "str"}


# ---------------------------------------------------------------------------
# 요청
# ---------------------------------------------------------------------------

def api_key():
    key = os.environ.get("ONBID_KEY", "").strip()
    if not key:
        env = Path(__file__).parent / ".env"
        if env.exists():
            for line in env.read_text(encoding="utf-8").splitlines():
                if line.startswith("ONBID_KEY="):
                    key = line.split("=", 1)[1].strip()
    return key


def mask_key(text):
    return re.sub(r"serviceKey=[^&\s]*", "serviceKey=<KEY>", str(text))


class ApiError(Exception):
    pass


class Client:
    def __init__(self, key, budget=CALLS_PER_RUN):
        self.key = key
        self.calls = 0
        self.budget = budget

    def page(self, op, lot, page, extra=None):
        """(items, totalCount). 실패면 ApiError (메시지에 키를 남기지 않는다)."""
        if self.calls >= self.budget:
            raise ApiError("이번 실행 요청 한도")
        sigungu, bjdong, plat, bun, ji = lot
        params = {"serviceKey": self.key, "_type": "json", "numOfRows": str(PAGE_ROWS), "pageNo": str(page),
                  "sigunguCd": sigungu, "bjdongCd": bjdong, "platGbCd": plat, "bun": bun, "ji": ji,
                  **(extra or {})}
        for attempt in range(MAX_RETRIES + 1):
            self.calls += 1
            try:
                r = SESSION.get(ENDPOINT + op, params=params, timeout=TIMEOUT)
                if r.status_code >= 500 or r.status_code == 429:
                    raise ApiError(f"HTTP {r.status_code}")
                data = r.json()
                break
            except (requests.RequestException, ValueError, ApiError) as exc:
                if attempt == MAX_RETRIES:
                    raise ApiError(mask_key(f"{op}: {type(exc).__name__} {exc}"[:200])) from None
                time.sleep(2 * (attempt + 1))
        head = (data.get("response") or {}).get("header") or {}
        if str(head.get("resultCode")) != "00":
            raise ApiError(f"{op}: resultCode {head.get('resultCode')} {head.get('resultMsg')}")
        body = data["response"].get("body") or {}
        items = body.get("items") or {}
        items = items.get("item", []) if isinstance(items, dict) else []
        if isinstance(items, dict):
            items = [items]
        time.sleep(0.2)
        return items, int(body.get("totalCount") or 0)

    def all_pages(self, op, lot, extra=None):
        items, total = self.page(op, lot, 1, extra)
        pages = -(-total // PAGE_ROWS)
        if pages > MAX_PAGES:
            raise ApiError(f"{op}: {total}건 (한 지번 상한 넘음)")
        for p in range(2, pages + 1):
            more, _ = self.page(op, lot, p, extra)
            items += more
        return items


# ---------------------------------------------------------------------------
# 응답 → 저장 형식
# ---------------------------------------------------------------------------

def _clean(v):
    return re.sub(r"\s+", " ", str(v if v is not None else "")).strip()


def _convert(value, kind):
    if kind == "pk":
        return re.sub(r"\D", "", str(value if value is not None else ""))
    if kind == "str":
        return _clean(value)
    if kind == "date":
        s = re.sub(r"\D", "", str(value or ""))
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if len(s) == 8 and s[4:6] != "00" else ""
    if kind == "yn":
        return {"1": "적용", "0": "미적용"}.get(_clean(value), "")
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return int(n) if kind == "int" else round(n, 2)


def title_entry(item):
    out = {name: _convert(item.get(src), kind) for name, (src, kind) in TITLE_FIELDS.items()}
    parking = [_convert(item.get(k), "int") for k in PARKING_KEYS]
    out["주차"] = sum(p for p in parking if p) if any(p is not None for p in parking) else None
    return out


def group_units(items):
    """전유부 응답 → {동명칭: [[호명칭, 지상/지하, 층번호], …]}. 동명칭을 호마다 되풀이하지 않는다."""
    out = {}
    for it in items:
        out.setdefault(_clean(it.get("dongNm")), []).append(
            [_clean(it.get("hoNm")), _clean(it.get("flrGbCdNm")), _convert(it.get("flrNo"), "int")])
    return out


def iter_units(entry):
    """[동명칭, 호명칭, 지상/지하, 층번호] 로 하나씩."""
    for dong, units in (entry.get("units") or {}).items():
        for ho, gb, flr in units:
            yield [dong, ho, gb, flr]


def week_start(today):
    """그 주 월요일. 'used' 를 날마다 바꾸면 캐시 파일이 날마다 커밋되므로 주 단위로만 바꾼다."""
    d = date.fromisoformat(today)
    return (d - timedelta(days=d.weekday())).isoformat()


def unit_area(items, dong, ho):
    """전유공용면적 응답 → [전유㎡, 공용㎡]. 동·호가 정확히 같은 줄만 더한다. 전유 줄이 없으면 전유는 None."""
    own = shared = 0.0
    n_own = 0
    for it in items:
        if _clean(it.get("dongNm")) != dong or _clean(it.get("hoNm")) != ho:
            continue
        area = _convert(it.get("area"), "num") or 0
        if _clean(it.get("exposPubuseGbCdNm")) == "전유":
            own += area
            n_own += 1
        else:
            shared += area
    return [round(own, 2) if n_own else None, round(shared, 2)]


def fetch_area(client, lot, dong, ho):
    extra = {"hoNm": ho, **({"dongNm": dong} if dong else {})}
    return unit_area(client.all_pages("getBrExposPubuseAreaInfo", lot, extra), dong, ho)


def lot_key(lot):
    return "-".join(lot)


def fetch_lot(client, lot, today):
    titles = [title_entry(it) for it in client.all_pages("getBrTitleInfo", lot)]
    units = {}
    if any(t["대장"] == "집합" for t in titles):
        units = group_units(client.all_pages("getBrExposInfo", lot))
    return {"fetched": today, "used": week_start(today), "titles": titles, "units": units}


# ---------------------------------------------------------------------------
# 캐시
# ---------------------------------------------------------------------------

def load():
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def validate(cache):
    """정해진 키·형식만 담고, 글 칸에 이름 의심 문자열이 없는지. 값은 돌려주지 않는다."""
    problems = []
    if not isinstance(cache, dict):
        return ["최상위가 객체가 아님"]
    for n, (key, entry) in enumerate(cache.items()):
        where = f"항목 {n}"
        if not LOT_KEY_RE.fullmatch(str(key)):
            problems.append(f"{where}: 키 형식이 다름")
        if not isinstance(entry, dict) or not ENTRY_KEYS <= set(entry) <= ENTRY_KEYS | {"areas"}:
            problems.append(f"{where}: 허용되지 않은 키")
            continue
        for k in ("fetched", "used"):
            if not DATE_RE.fullmatch(str(entry.get(k, ""))):
                problems.append(f"{where}: {k} 형식이 다름")
        for m, t in enumerate(entry["titles"] if isinstance(entry["titles"], list) else [None]):
            at = f"{where} 표제부 {m}"
            if not isinstance(t, dict) or set(t) - TITLE_KEYS:
                problems.append(f"{at}: 허용되지 않은 키")
                continue
            if not re.fullmatch(r"\d{0,22}", str(t.get("pk", ""))):
                problems.append(f"{at}: PK 형식이 다름")
            for k, v in t.items():
                if k in TEXT_KEYS or k in ("pk", "허가일", "사용승인일", "내진설계"):
                    if not isinstance(v, str):
                        problems.append(f"{at}: {k} 가 글이 아님")
                    elif find_names_output(v):
                        problems.append(f"{at}: {k} 에 이름 의심 문자열")
                elif v is not None and not isinstance(v, (int, float)):
                    problems.append(f"{at}: {k} 가 숫자가 아님")
        areas = entry.get("areas", {})
        if not isinstance(areas, dict):
            problems.append(f"{where}: 면적이 객체가 아님")
        else:
            for dong, hos in areas.items():
                if not isinstance(hos, dict):
                    problems.append(f"{where} 면적: 형식이 다름")
                    continue
                for ho, v in hos.items():
                    if any(find_names_output(x) for x in (dong, ho)):
                        problems.append(f"{where} 면적: 이름 의심 문자열")
                    if not (isinstance(v, list) and len(v) == 2
                            and all(x is None or isinstance(x, (int, float)) for x in v)):
                        problems.append(f"{where} 면적: 형식이 다름")
        if not isinstance(entry["units"], dict):
            problems.append(f"{where}: 전유부가 객체가 아님")
            continue
        for dong, units in entry["units"].items():
            if find_names_output(dong):
                problems.append(f"{where} 전유부 동명칭: 이름 의심 문자열")
            for m, u in enumerate(units if isinstance(units, list) else [None]):
                if not (isinstance(u, list) and len(u) == 3 and all(isinstance(x, str) for x in u[:2])
                        and (u[2] is None or isinstance(u[2], int))):
                    problems.append(f"{where} 전유부 {m}: 형식이 다름")
                elif find_names_output(u[0]):
                    problems.append(f"{where} 전유부 {m}: 이름 의심 문자열")
    return problems


def cache_text(cache):
    """지번 하나에 한 줄 (전유부가 수천 호인 지번이 있어 들여쓰기하면 파일이 너무 길어진다)."""
    def one(v):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return "{\n" + ",\n".join(f"{one(k)}:{one(v)}" for k, v in sorted(cache.items())) + "\n}\n"


def save(cache):
    problems = validate(json.loads(json.dumps(cache, ensure_ascii=False)))
    if problems:
        report([f"{CACHE_PATH.name} {p}" for p in problems])
        print(f"  ! {CACHE_PATH.name} 에 허용되지 않은 값이 있어 저장하지 않았습니다.")
        return problems
    CACHE_PATH.write_text(cache_text(cache), encoding="utf-8")
    return []


def due(entry, today):
    if not entry:
        return True
    age = (date.fromisoformat(today) - date.fromisoformat(entry["fetched"])).days
    return age >= (REFRESH_DAYS if entry.get("titles") else EMPTY_REFRESH_DAYS)


# ---------------------------------------------------------------------------
# 호실 맞추기
# ---------------------------------------------------------------------------

# 영문 호·동을 한글로 적은 것. 긴 것부터 바꾼다. '이'(E)·'지'(G)·'오'(O)·'유'(U) 는
# 흔한 글자라 넣지 않는다 (넣으면 '지하'·'이' 가 섞인 호명칭이 엉뚱하게 같아질 수 있다).
LETTERS = [("더블유", "W"), ("에이치", "H"), ("에이", "A"), ("브이", "V"), ("엑스", "X"), ("와이", "Y"),
           ("제이", "J"), ("제트", "Z"), ("에프", "F"), ("케이", "K"), ("에스", "S"), ("비", "B"),
           ("씨", "C"), ("디", "D"), ("엘", "L"), ("엠", "M"), ("엔", "N"), ("피", "P"), ("큐", "Q"),
           ("알", "R"), ("티", "T")]
RANGE_RE = re.compile(r"\d+-\d+$")
FLOOR_RE = re.compile(r"(지하|지|비|B)?(\d*)$")


def norm(s, suffix=""):
    """비교용: 대문자, 공백·기호 빼기, 앞 '제'·뒤 suffix 빼기, 한글 영문자 이름 → 영문."""
    s = re.sub(r"[\s\-_.,·()]", "", str(s or "")).upper()
    if suffix and s.endswith(suffix):
        s = s[:-len(suffix)]
    if s.startswith("제") and not s.startswith(("제이", "제트")):
        s = s[1:]
    for k, v in LETTERS:
        s = s.replace(k, v)
    return s


def parse_floor(s):
    """'지하2' → (True, 2), '3' → (False, 3), '지하' → (True, None). 모르면 (None, None)."""
    s = norm(s)
    m = FLOOR_RE.search(s)
    if not m or not (m.group(1) or m.group(2)):
        return None, None
    return bool(m.group(1)), (int(m.group(2)) if m.group(2) else None)


def parse_unit(name, dong_of_lot=""):
    """물건명 → {'동', '지하', '층', '호', '다른호', '여러호'}. 호가 없으면 None."""
    name = re.sub(r"\s*\([^()]*\)\s*$", "", str(name or "")).strip()
    words = name.split()
    idx = next((i for i in range(len(words) - 1, -1, -1) if words[i].endswith("호")), None)
    if idx is None or idx < 2:
        return None
    word = words[idx][:-1]
    under = floor = None
    floor_at = None
    if "층" in word:
        before, _, ho = word.rpartition("층")
        under, floor = parse_floor(before)
        floor_at = idx
    else:
        ho = word
        if idx >= 1 and words[idx - 1].endswith("층"):
            under, floor = parse_floor(words[idx - 1][:-1])
            floor_at = idx - 1
    out = {"동": "", "지하": under, "층": floor, "호": "", "다른호": "", "여러호": False}
    if RANGE_RE.search(ho):
        out["여러호"] = True
    out["호"] = norm(ho)
    if word.count("층") >= 2:          # '1층리빙관1층152' → 전유부 '리빙관 1층152'
        out["다른호"] = norm(word.partition("층")[2])
    j = (floor_at if floor_at is not None else idx) - 1
    if floor_at == idx:
        j = idx - 1
    if j >= 2:
        w = words[j]
        m = re.fullmatch(r"(?:제)?([0-9A-Za-z가-힣]{1,6})동", w)
        if m and w != dong_of_lot:
            out["동"] = norm(m.group(1))
    return out if out["호"] else None


def dong_norm(s):
    """'401동(근린생활시설)' → '401'. 괄호 안은 용도 설명이라 뺀다."""
    return norm(re.sub(r"\([^()]*\)", "", str(s or "")), suffix="동")


def unit_hos(unit):
    """전유부 호명칭의 비교용 이름들. 'A동602호' 처럼 자기 동명칭을 앞에 붙인 것은 떼어 낸 것도 넣는다."""
    ho = norm(unit[1], suffix="호")
    names = {ho}
    dong = norm(unit[0])
    if dong and ho.startswith(dong) and len(ho) > len(dong):
        names.add(ho[len(dong):])
    return names


def match_unit(entry, row):
    """(전유부 호 [동, 호, 지상/지하, 층] 또는 None, 사유). 사유: '찾음' '호 없음' '여러 호' '전유부 없음' '못 찾음' '여럿'."""
    parsed = parse_unit(row.get("물건명"), str(row.get("읍면동") or "").strip())
    if parsed is None:
        return None, "호 없음"
    if parsed["여러호"]:
        return None, "여러 호"
    units = list(iter_units(entry))
    if not units:
        return None, "전유부 없음"
    wanted = {parsed["호"], parsed["다른호"]} - {""}
    cands = [u for u in units if unit_hos(u) & wanted]
    if parsed["동"]:
        cands = [u for u in cands if dong_norm(u[0]) == parsed["동"]]
    if parsed["지하"] is not None:
        cands = [u for u in cands if (u[2] == "지하") == parsed["지하"]]
    if parsed["층"] is not None:
        cands = [u for u in cands if u[3] == parsed["층"]]
    uniq = {tuple(u) for u in cands}
    if len(uniq) == 1:
        return list(uniq.pop()), "찾음"
    return None, ("못 찾음" if not uniq else "여럿")


def pick_title(entry, row, unit):
    """보여 줄 표제부 하나. 고를 수 없으면 None (그때는 주건축물 목록을 보여 준다)."""
    titles = entry.get("titles") or []
    main = [t for t in titles if t.get("주부속") != "부속건축물"]
    if unit is not None:
        same = [t for t in main if dong_norm(t.get("동")) == dong_norm(unit[0])]
        if len(same) == 1:
            return same[0]
    else:
        parsed = parse_unit(row.get("물건명"), str(row.get("읍면동") or "").strip())
        if parsed and parsed["동"]:
            same = [t for t in main if dong_norm(t.get("동")) == parsed["동"]]
            if len(same) == 1:
                return same[0]
    return main[0] if len(main) == 1 else None


def lookup(cache, row):
    """build_site 가 부른다. {'entry', 'unit', 'reason', 'title', 'main'} 또는 None (캐시에 없음)."""
    lot = bldg_lot(row)
    if lot is None:
        return None
    entry = cache.get(lot_key(lot))
    if not entry:
        return None
    unit, reason = match_unit(entry, row)
    title = pick_title(entry, row, unit)
    main = [t for t in entry.get("titles") or [] if t.get("주부속") != "부속건축물"]
    area = None
    if unit is not None:
        area = ((entry.get("areas") or {}).get(unit[0]) or {}).get(unit[1])
    return {"entry": entry, "unit": unit, "reason": reason, "title": title, "main": main, "area": area}


def csv_pyeong(row):
    """평당 값을 나누는 데 쓴 평수 (onbid_telegram.load_section 의 '전유평수': 경매는 목록 평수)."""
    for col in ("전유평수", "평수"):
        try:
            v = float(row.get(col))
        except (TypeError, ValueError):
            continue
        if v == v and v > 0:
            return v
    return None


def area_check(row, found):
    """(목록 평수, 대장 전유평수, 차이 비율) — 대장 기준 |목록 - 대장| / 대장. 비교할 수 없으면 None."""
    if not found or not found.get("area") or not found["area"][0]:
        return None
    csv = csv_pyeong(row)
    if csv is None:
        return None
    reg = found["area"][0] / PYEONG
    return csv, round(reg, 1), abs(csv - reg) / reg


# ---------------------------------------------------------------------------
# 실행
# ---------------------------------------------------------------------------

def target_rows(stamp):
    """상세 페이지가 만들어지는 물건 (build_site 와 같은 경로로 읽는다)."""
    from onbid_telegram import SECTIONS, load_section
    rows = []
    for slug, *_ in SECTIONS:
        df = load_section(slug, stamp)
        if df is not None and not df.empty:
            rows += df.to_dict("records")
    return rows


def sale_date(row):
    for col in ("매각기일", "입찰마감"):
        v = str(row.get(col) or "")
        m = re.search(r"\d{4}-\d{2}-\d{2}", v)
        if m:
            return m.group(0)
    return "9999-99-99"


def main():
    from onbid_telegram import latest_stamp
    stamp = sys.argv[1] if len(sys.argv) > 1 else latest_stamp()
    if not stamp:
        sys.exit("data/ 에 수집 결과 CSV가 없습니다.")
    key = api_key()
    if not key:
        print("  ! ONBID_KEY 가 없어 건축물대장을 받지 않습니다.")
        return 0
    today = kst.today()
    cache = load()
    rows = target_rows(stamp)

    lots, no_lot = {}, 0
    for r in sorted(rows, key=sale_date):
        lot = bldg_lot(r)
        if lot is None:
            no_lot += 1
            continue
        lots.setdefault(lot_key(lot), lot)
    for k in lots:
        if k in cache:
            cache[k]["used"] = week_start(today)
    need = [k for k in lots if due(cache.get(k), today)]
    print(f"  건축물대장: 물건 {len(rows)}건 · 지번 {len(lots)}개 (PNU 로 지번을 못 만든 물건 {no_lot}) · "
          f"받을 지번 {len(need)}개 중 {min(len(need), LOTS_PER_RUN)}개")

    client = Client(key)
    got = failed = 0
    for k in need[:LOTS_PER_RUN]:
        try:
            cache[k] = fetch_lot(client, lots[k], today)
            got += 1
        except ApiError as exc:
            failed += 1
            print(f"    ! {k}: {exc}")
            if "요청 한도" in str(exc):
                break

    # 전유공용면적: 호실을 확정한 물건만, 아직 면적이 없는 호 (지번을 다시 받으면 areas 도 새로 받는다)
    area_need = []
    for r in sorted(rows, key=sale_date):
        found = lookup(cache, r)
        if found and found["unit"] is not None and found["area"] is None:
            k = lot_key(bldg_lot(r))
            if (k, found["unit"][0], found["unit"][1]) not in [(a, b, c) for a, b, c, _ in area_need]:
                area_need.append((k, found["unit"][0], found["unit"][1], bldg_lot(r)))
    area_got = 0
    for k, dong, ho, lot in area_need[:AREAS_PER_RUN]:
        try:
            v = fetch_area(client, lot, dong, ho)
        except ApiError as exc:
            print(f"    ! {k} 면적: {exc}")
            if "요청 한도" in str(exc):
                break
            continue
        cache[k].setdefault("areas", {}).setdefault(dong, {})[ho] = v
        area_got += 1
    print(f"  전유공용면적: 받을 호 {len(area_need)}개 중 {area_got}개 받음")

    cutoff = date.fromisoformat(today)
    for k in [k for k, e in cache.items() if (cutoff - date.fromisoformat(e["used"])).days > KEEP_DAYS]:
        del cache[k]

    if save(cache):
        return 1
    stats = {}
    for r in rows:
        found = lookup(cache, r)
        reason = "캐시 없음" if found is None else found["reason"]
        stats[reason] = stats.get(reason, 0) + 1
    print(f"  건축물대장: 지번 {got}개 받음 (실패 {failed}, 요청 {client.calls}번), 캐시 {len(cache)}개 · "
          f"호실 {', '.join(f'{k} {v}' for k, v in sorted(stats.items()))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
