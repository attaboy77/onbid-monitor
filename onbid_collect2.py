"""
온비드 공매 상가·주택 수집기 (차세대 API)
=========================================

서울 + 고양시의 압류재산 공매 물건 중 상가(상가용및업무용)와 주택(아파트·연립·다세대·단독·다가구)을
수집하고, 목표수익률을 맞추려면 월세가 얼마여야 하는지를 역산해서 구분별 CSV로 저장한다.
API는 용도를 요청 조건으로 받지 못하므로 한 번에 받아서 CATEGORIES 기준으로 나눈다.

준비
----
    pip install -r requirements.txt

    인증키는 코드에 넣지 않고 환경변수 ONBID_KEY 로 읽는다.
        - 로컬: 프로젝트 루트에 .env 파일을 만들고 ONBID_KEY=발급받은Decoding키 한 줄을 적는다.
                (.env.example 참고. .env 는 .gitignore 로 커밋되지 않는다)
        - GitHub Actions: 저장소 Settings → Secrets and variables → Actions 에
                ONBID_KEY 라는 이름으로 Decoding 키를 등록한다.

실행
----
    python onbid_collect2.py

산출물
------
    data/onbid_commercial_YYYY-MM-DD.csv    상가 (onbid_detail.py 이후 단계의 입력)
    data/onbid_residential_YYYY-MM-DD.csv   주택
    data/onbid_commercial_first_seen.json   상가 물건별 최초발견일 (신규 판정, update_first_seen 참고)
    data/onbid_residential_first_seen.json  주택 물건별 최초발견일
    data/onbid_status.json                  이번 수집의 상태 (지역별 총건수·받은 건수·이상). 텔레그램이 '0건' 이
                                            API 이상인지 필터 결과인지 가르는 데, onbid_detail.py 가 목록이
                                            새로 받은 것인지 아는 데 쓴다. 물건 내용은 없다
"""

import json
import os
import re
import sys
import time
from pathlib import Path

import pandas as pd
import requests

import kst
from name_guard import FIRST_SEEN_KEY_RE

# 로컬 실행 시 .env 파일에서 환경변수를 읽어온다.
# GitHub Actions에서는 .env 파일이 없고 Secrets가 이미 환경변수로 주입되므로
# python-dotenv가 없거나 .env가 없어도 조용히 넘어간다.
try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).parent / ".env")
except ImportError:
    pass

# ---------------------------------------------------------------------------
# 설정
# ---------------------------------------------------------------------------

ENDPOINT = "https://apis.data.go.kr/B010003/OnbidRlstListSrvc2/getRlstCltrList2"

# 공공데이터포털 Decoding 키. 환경변수 ONBID_KEY 로 주입한다 (로컬: .env, Actions: Secrets).
SERVICE_KEY = (os.environ.get("ONBID_KEY") or "").strip()

DEBUG = True     # 첫 요청 URL을 화면에 보여준다 (키는 가림)
PAGE_ROWS = 100  # 한 번에 가져올 건수

# 이 API는 기본 python-requests User-Agent를 거부한다. 브라우저처럼 보내야 한다.
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
}

OUT_DIR = Path(__file__).parent / "data"
OUT_DIR.mkdir(exist_ok=True)

# 조회 대상 지역. 시도는 한 번에 하나만 받으므로 나눠서 호출한다.
TARGETS = [
    {"lctnSdnm": "서울특별시"},
    {"lctnSdnm": "경기도", "lctnSggnm": "고양시 덕양구"},
    {"lctnSdnm": "경기도", "lctnSggnm": "고양시 일산동구"},
    {"lctnSdnm": "경기도", "lctnSggnm": "고양시 일산서구"},
]

# 이 지역들은 공매 물건이 몇 건뿐이라 정말 0건인 날이 있을 수 있다. 하나나 둘이 0건이면 나머지를 저장하고 텔레그램에
# 한 줄로 알린다. 셋 다 0건이거나 서울이 0건이면 이상으로 보고 저장하지 않는다 (main 참고).
MAY_BE_EMPTY = [t for t in TARGETS if t.get("lctnSggnm", "").startswith("고양시 ")]

PRPT_DIV_CD = "0007"        # 압류재산
PVCT_TRGT_YN = "N"          # 수의계약가능여부. 필수 파라미터다
DISPOSAL_SALE = "0001"      # 매각 (임대 제외)

# 구분별 조건. 용도코드는 요청에는 못 쓰고 수신 후 필터로 사용한다.
# 공매는 최저가 필드를 쓸 수 없어 가격 조건은 감정가 기준이다.
CATEGORIES = [
    {
        "구분": "상가",
        "slug": "commercial",
        "mcls": "10300",            # 상가용및업무용건물
        "scls": None,               # 소분류 전체
        "min_appraisal": 200_000_000,
        "max_appraisal": 500_000_000,
        "acq_tax_rate": 0.046,      # 상가 취득세 4.6%
        "floor_coef": True,
        "first_seen": "onbid_commercial_first_seen.json",
    },
    {
        "구분": "주택",
        "slug": "residential",
        "mcls": "10200",            # 주거용건물
        # 아파트, 단독주택, 다가구주택, 다세대주택, 연립주택
        # (도시형생활주택 10208, 기타주거용건물 10219, 오피스텔 10503 은 제외)
        "scls": {"10201", "10204", "10205", "10206", "10209"},
        "min_appraisal": 0,
        "max_appraisal": 100_000_000,
        "acq_tax_rate": 0.011,      # 주택 취득세 1.1%
        "floor_coef": False,        # 주택은 층별 임대료 차이가 작아 층별계수를 쓰지 않는다
        "first_seen": "onbid_residential_first_seen.json",
    },
]

MIN_PY = 10.0                  # 평수 하한 10평. 쇼핑몰 초소형 점포 제외
EXCLUDE_SHARE = True            # 지분물건 제외
FAILED_BID_WARN = 5             # 유찰횟수 경고 기준 (이상이면 경고 표시)
FAILED_BID_STRONG_WARN = 10     # 유찰횟수 강한 경고 기준

# 층별 임대료 계수 (1층 = 1.0). 추측이 아니라 실측값이다.
#   출처: 한국부동산원 상업용부동산 임대동향조사 2026년 3분기, 집합상가 전국 '층별효용비율', 표본 35,060호.
#   원자료(%): 2층 39.63 · 3층 32.71 · 4층 29.63 · 5층 29.07 · 6층 이상 29.41 · 지하1층 33.17
#   4층 이상은 하나로 묶어 0.29 로 쓴다. 지하2층 이하는 자료가 없어 지하1층 값을 쓴다.
#   분기마다 새로 발표되므로 값이 바뀔 수 있다. 고칠 때는 위의 분기·표본 수도 같이 고친다.
# 2026-12-23 이전 값(2층 0.55 · 3층 0.45 · 4층 이상 0.40 · 지하 0.45)은 근거 없이 정한 추측이었다.
# 모두 실측보다 높아 1층이 아닌 물건이 실제보다 좋게 보였다.
FLOOR_COEF = {1: 1.0, 2: 0.40, 3: 0.33}
FLOOR_COEF_HIGH = 0.29   # 4층 이상
FLOOR_COEF_BASEMENT = 0.33

# 면적 신뢰도. 평당 감정가(감정가 / 평수)가 그날 목록 중앙값의 이 비율보다 낮으면 '면적확인'.
# 매각 대상이 일부(한 층·한 호)인데 면적은 건물 전체가 잡힌 물건을 거른다. 이런 물건은 평당필요월세가
# 터무니없이 낮아져 가짜 1위가 된다. 임계는 고정값이 아니라 그날 데이터에서 계산한다.
# 1/10: 2026-12-06 상가(중앙값 2,462만원/평)에서 신당동 217-1(0.4만)·양지직매상가(30.5만)는 걸리고
#       풀향기주택(309만, 면적은 맞음)은 걸리지 않는 비율. 상가(층별계수를 쓰는 목록)에만 적용한다.
AREA_CHECK_RATIO = 0.1
# 그리고 평수가 이보다 커야 한다 (둘 다 만족할 때만 'Y'). 면적 오류는 건물 전체 면적이 들어와 평수가 과대한
# 경우다. 중앙값은 그날 목록에 따라 움직여서, 싼 지하 물건이 많은 날은 임계가 내려가 멀쩡한 소형 물건에
# '건물 전체 면적으로 보임' 이 붙을 수 있다. 평수 조건은 날짜와 무관하게 그것을 막는다.
# 2026-12-06 상가에서 100평 초과는 신당동 217-1(3,134평)·양지직매상가1층(1,042평) 둘뿐이고 둘 다 면적 오류.
AREA_CHECK_MIN_PY = 100

# --- 수익률 역산 가정 ---------------------------------------------------------
TARGET_YIELD = 0.06          # 목표 수익률
ASSUMED_WIN_RATE = 0.70      # 낙찰가 / 감정가 가정치
MIN_PRICE_MARKUP = 1.05      # 경매: 최저매각가 대비 낙찰가 가정치 (최저가보다 조금 높게 낙찰)
MIN_PRICE_CAP = 1.30         # 경매: 가정낙찰가 상한 = 최저매각가 × 1.3 (감정가 바닥이 최저가를 압도하는 것 방지)
ACQ_TAX_RATE = 0.046         # 기본 취득세 (상가 4.6%). 주택은 CATEGORIES 에서 1.1%
LEGAL_FEE = 1_500_000        # 법무비·등기비
EVICTION_COST = 10_000_000   # 명도비. 공매는 인도명령이 없어 넉넉히 잡는다
VACANCY_RATE = 0.10          # 공실률
ANNUAL_OPEX = 1_000_000      # 연간 경비 (재산세·수선충당 등)


# ---------------------------------------------------------------------------
# 수집
# ---------------------------------------------------------------------------

# 공공데이터포털 API 는 서울처럼 페이지가 많은 지역을 넘기다 가끔 응답이 30초 넘게 멈춘다.
# 예전에는 한 번 타임아웃이 나면 그 지역의 나머지 페이지를 통째로 버려서 그날 공매가 0건이 됐다
# (2026-10-29~11-05 중 6일). 그래서 같은 페이지를 간격을 늘려 가며 다시 요청한다.
RETRY_WAITS = (5, 15, 45)      # 재시도 전 대기(초). 실패하면 첫 시도 포함 총 4번 요청한다
REQUEST_TIMEOUT = (10, 60)     # (연결, 응답) 초
# Actions 러너(미국)에서 apis.data.go.kr 로 새 연결을 열면 셋 중 하나꼴로 10초 멈췄다가 끊긴다. 간격을 늘려도 같고,
# 열린 연결을 계속 쓰면 거의 안 끊긴다 (2026-12-22 실측, rent_market.py 머리말). 그래서 연결을 재사용한다.
SESSION = requests.Session()


# 페이지를 넘기는 사이 목록이 바뀌면 행이 밀려 개수가 맞아도 몇 행을 건너뛸 수 있고, 마지막 쪽이 사라지면 한두 건
# 모자라 보인다 (2026-12-21 서울: 3쪽과 4쪽 사이 1,087 → 1,067행). 둘 다 API 이상이 아니므로 몇 건까지 봐줄지
# 정하는 대신 그 지역을 처음부터 다시 받는다. 이만큼 읽어도 받은 행이 총건수보다 적으면 덜 받은 것으로 본다.
REGION_PASSES = 3


def get_with_retry(query):
    for attempt, wait in enumerate((*RETRY_WAITS, None), 1):
        try:
            response = SESSION.get(ENDPOINT, params=query, headers=HEADERS, timeout=REQUEST_TIMEOUT)
            if response.status_code < 500:
                return response
            err = requests.HTTPError(f"HTTP {response.status_code}")
        except (requests.ConnectionError, requests.Timeout) as exc:
            err = exc
        if wait is None:
            raise err
        print(f"    ! 페이지 {query['pageNo']} 요청 실패 ({type(err).__name__}), {wait}초 뒤 재시도 {attempt}/{len(RETRY_WAITS)}")
        time.sleep(wait)


def fetch_page(params, page, rows=None):
    """(물건 목록, 총건수). 자료가 없다는 응답은 ([], 0), 응답을 알아볼 수 없거나 오류 코드면 ([], None).

    NODATA_ERROR 가 '정말 0건' 인지 '요청한 지역 이름이 틀림' 인지는 응답만으로 가를 수 없다. 2026-12-29 까지의
    로그에 이 응답이 온 적이 없고 공식 문서도 확인하지 못했다. 0건으로 보되 로그에 남긴다.
    """
    rows = rows or PAGE_ROWS
    query = {
        "serviceKey": SERVICE_KEY,
        "pageNo": page,
        "numOfRows": rows,
        "resultType": "json",
        "prptDivCd": PRPT_DIV_CD,
        "pvctTrgtYn": PVCT_TRGT_YN,
        **params,
    }
    global DEBUG
    response = get_with_retry(query)

    if DEBUG:
        shown = response.url
        if SERVICE_KEY:
            shown = shown.replace(requests.utils.quote(SERVICE_KEY, safe=""), "<KEY>")
        print(f"    요청 URL: {shown}")
        DEBUG = False

    response.raise_for_status()

    try:
        payload = response.json()
    except ValueError:
        print("    ! JSON이 아닌 응답을 받았습니다. 앞부분을 표시합니다:")
        print("      " + response.text[:400].replace("\n", " "))
        return [], None

    header = payload.get("header") or {}
    code = header.get("resultCode")

    if code != "00":
        msg = header.get("resultMsg")
        if msg == "NODATA_ERROR":
            print("    자료 없음(NODATA_ERROR) 응답")
            return [], 0
        if msg:
            print(f"    ! {msg}")
        else:
            print("    ! 예상과 다른 응답입니다. 앞부분을 표시합니다:")
            print("      " + json.dumps(payload, ensure_ascii=False)[:400])
        return [], None

    body = payload.get("body", {})
    items = (body.get("items") or {}).get("item") or []
    if isinstance(items, dict):
        items = [items]
    return items, int(body.get("totalCount", 0))


def read_pages(params):
    """한 지역을 1쪽부터 끝까지 한 번 읽는다. (행 목록, 쪽마다 받은 총건수 목록, 오류 응답으로 멈췄는지)"""
    rows, totals, page = [], [], 1
    while True:
        items, total = fetch_page(params, page)
        if total is None:
            return rows, totals, True
        if total:
            totals.append(total)
        if not items:
            break
        rows.extend(items)
        print(f"  {len(rows)} / {total}")
        if len(rows) >= total:
            break
        page += 1
        time.sleep(0.3)      # 서버 배려
    return rows, totals, False


def collect_region(params, record):
    """한 지역의 전체 행. record(dict)에 총건수·받음(건수)·오류(오류 응답으로 멈췄는지)를 적는다.

    총건수가 읽는 내내 같고 그만큼 받았을 때만 바로 끝낸다. 아니면 처음부터 다시 읽는다 (REGION_PASSES 참고).
    마지막까지 총건수가 바뀌더라도 마지막 총건수만큼 받았으면 정상이다.
    0건도 다시 확인한다. 한 번이라도 물건이 있다고 했으면 뒤에 0건이라고 해도 0건으로 치지 않는다 (덜 받음이 된다).
    """
    known = 0       # 가장 최근에 들은 0 이 아닌 총건수
    print(f"\n[{' '.join(params.values())}]")
    for attempt in range(1, REGION_PASSES + 1):
        rows, totals, error = read_pages(params)
        known = totals[-1] if totals else known
        record.update({"총건수": known, "받음": len(rows), "오류": error})
        if error or (len(set(totals)) == 1 and len(rows) >= totals[0]):
            break
        if attempt == REGION_PASSES:
            break
        if not totals:
            print(f"  0건이 맞는지 다시 확인합니다 ({attempt + 1}/{REGION_PASSES})")
        else:
            print(f"  총건수가 도중에 바뀌었거나({totals[0]} → {totals[-1]}) 덜 받아({len(rows)}건) "
                  f"처음부터 다시 받습니다 ({attempt + 1}/{REGION_PASSES})")
    return rows


def write_status(regions, problems):
    """data/onbid_status.json: 오늘 API 가 정상으로 응답했는지. problems 가 비어 있으면 정상이다."""
    status = {"날짜": kst.today(),
              "지역": {label: {"총건수": r["총건수"], "받음": r["받음"]} for label, r in regions.items()},
              "이상": problems}
    (OUT_DIR / "onbid_status.json").write_text(json.dumps(status, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


EMPTY = "총건수 0건"


def region_problem(record):
    """한 지역의 응답에 이상이 있으면 짧은 설명, 없으면 ''. 이상이 있으면 그날 것을 저장하지 않는다.

    총건수 0건은 여기서는 이상이다. 고양시 구는 main 이 따로 봐준다 (MAY_BE_EMPTY).
    """
    if record["오류"]:
        return "응답 오류"
    if not record["총건수"]:
        return EMPTY
    if record["받음"] < record["총건수"]:
        return f"{record['총건수']}건 중 {record['받음']}건만 받음"
    return ""


# ---------------------------------------------------------------------------
# 필터 및 계산
# ---------------------------------------------------------------------------

# 층 표기. 온비드 물건명과 법원경매 목록(buldList·printSt)이 같은 함수를 쓴다.
#   지하: '제지하2층', '제지2층', '지1층', '지하1층', 'B1층', '비1층' / 숫자 없는 '지층', '지하층', '비층' /
#         호수 앞의 '비'·'B' ('제비102호', '비01호', 'B101호')
#   지상: '제3층', '12층1212호' / 층 표기 없이 호수만 있으면 '501호' → 5층
# '지'는 앞에 다른 한글이 붙으면 지하가 아니다 ('…단지1층'). '제'는 예외로 허용한다.
# '비동' 은 B동(건물 이름)이라 지하가 아니다: '비' 바로 뒤에 숫자+층·'층'·숫자+호가 올 때만 지하로 본다.
#   ('야긴하이빌 비동 5층501호' → 5층, '파로스프라자 비동 지1층비25호' → 지1층 때문에 지하1층)
_LEAD = r"(?:(?<=제)|(?<=지상)|(?<![가-힣A-Za-z]))"
BASEMENT_FLOOR_RE = re.compile(_LEAD + r"(?:지하|지|비|B)\s*(\d+)\s*층")
BASEMENT_MARK_RE = re.compile(_LEAD + r"(?:지하?층|비층|(?:비|B)-?\d+호)")
# 지상층은 한글 바로 뒤에 붙어도 읽는다 ('양지직매상가1층', '상가동 에이2층6호'). 지하 표기는 위에서 먼저 걸러지므로
# '지1층'·'비1층' 이 여기로 오지 않는다. 숫자 중간에서 시작하지 않도록 앞자리가 숫자인 경우만 막는다.
FLOOR_RE = re.compile(r"(?<!\d)(\d+)\s*층")
HO_RE = re.compile(r"(?<!\d)(\d{3,4})호")


def extract_floor(name):
    """층 표기에서 (층, 지하여부 'Y'/'') 를 뽑는다. 지하인데 층 숫자가 없으면 (None, 'Y')."""
    if not isinstance(name, str) or not name:
        return None, ""
    m = BASEMENT_FLOOR_RE.search(name)
    if m:
        return int(m.group(1)), "Y"
    if BASEMENT_MARK_RE.search(name):
        return None, "Y"
    m = FLOOR_RE.search(name)
    if m:
        return int(m.group(1)), ""
    m = HO_RE.search(name)
    if m and int(m.group(1)[:-2]) > 0:
        return int(m.group(1)[:-2]), ""
    return None, ""


def floor_coefficient(floor, is_basement):
    """층수를 1층 임대료 대비 비율로 환산하는 계수를 돌려준다."""
    if is_basement == "Y":
        return FLOOR_COEF_BASEMENT
    if pd.isna(floor):
        return None
    floor = int(floor)
    return FLOOR_COEF.get(floor, FLOOR_COEF_HIGH)


def area_check_flags(df, appraisal_col="감정가", ratio=AREA_CHECK_RATIO, min_py=AREA_CHECK_MIN_PY):
    """'면적확인' 컬럼 값('Y'/''). 평당 감정가가 이 목록 중앙값 × ratio 보다 낮고 평수가 min_py 보다 크면 'Y'."""
    if df.empty or appraisal_col not in df.columns or "평수" not in df.columns:
        return pd.Series("", index=df.index, dtype=object)
    py = pd.to_numeric(df["평수"], errors="coerce")
    per_py = pd.to_numeric(df[appraisal_col], errors="coerce") / py.where(py > 0)
    threshold = per_py.median() * ratio
    return ((per_py < threshold) & (py > min_py)).map({True: "Y", False: ""})


def assumed_bid_price(appraisal, min_price=None):
    """가정낙찰가. 기본은 감정가 × 가정낙찰률.

    최저매각가를 알 수 있는 경매는 두 가지를 함께 본다.
      · 아래로: 최저매각가 × 1.05 보다 싸게는 못 산다 (최저가보다 조금 높게 낙찰된다)
      · 위로  : 감정가 × 70% 바닥을 두되, 최저매각가 × 1.3 을 넘지 않는다

    상한이 필요한 이유 — 유찰이 거듭되면 최저매각가가 감정가의 10% 아래까지 떨어진다.
    상한이 없으면 유찰 3회 이상 물건 전부가 감정가 × 70% 로 계산돼 최저매각가가 아예
    무시된다 (2026-12-11 기준 상가 109건 중 58건, 유찰 3회 이상은 100%).
    8회 유찰 물건을 최저가의 8.5배에 산다고 가정하는 셈이라 순위가 크게 뒤틀린다.
    """
    bid = appraisal * ASSUMED_WIN_RATE
    if min_price and not pd.isna(min_price):
        bid = max(min_price * MIN_PRICE_MARKUP, min(bid, min_price * MIN_PRICE_CAP))
    return bid


def required_monthly_rent(bid_price, acq_tax_rate=ACQ_TAX_RATE):
    """가정낙찰가에서 목표수익률을 맞추기 위해 필요한 월세를 역산한다."""
    if not bid_price:
        return None

    total_cost = bid_price * (1 + acq_tax_rate) + LEGAL_FEE + EVICTION_COST

    # 보증금은 물건마다 달라 알 수 없으므로 0으로 둔다. 보수적인 방향이다.
    required_net = total_cost * TARGET_YIELD
    required_gross = (required_net + ANNUAL_OPEX) / (1 - VACANCY_RATE)

    return round(required_gross / 12)


def add_rent_columns(df, appraisal_col, category, min_price_col=None):
    """가정낙찰가·필요월세·평당필요월세와 (상가만) 층별 환산 컬럼을 채운다. 법원경매 수집기도 같이 쓴다.

    min_price_col 을 주면 (경매) 가정낙찰가에 최저매각가를 반영한다.
    """
    min_prices = df[min_price_col] if min_price_col else [None] * len(df)
    bids = pd.Series(
        [assumed_bid_price(a, m) for a, m in zip(df[appraisal_col], min_prices)],
        index=df.index,
    )
    df["가정낙찰가"] = bids.round(-4)
    df["필요월세"] = bids.map(lambda b: required_monthly_rent(b, category["acq_tax_rate"]))
    df["평당필요월세"] = (df["필요월세"] / df["평수"]).round(-2)

    if category["floor_coef"]:
        df["층별계수"] = [
            floor_coefficient(f, b) for f, b in zip(df["층"], df["지하여부"])
        ]
        df["1층환산 평당필요월세"] = (df["평당필요월세"] / df["층별계수"]).round(-2)
        df["면적확인"] = area_check_flags(df, appraisal_col)
    else:
        # 컬럼은 남겨 두어 상가 CSV와 구조를 맞춘다.
        df["층별계수"] = None
        df["1층환산 평당필요월세"] = None
        df["면적확인"] = ""


def sort_column(category):
    return "1층환산 평당필요월세" if category["floor_coef"] else "평당필요월세"


def prepare_dataframe(raw_rows):
    """구분과 상관없는 공통 정리: 숫자 변환, 회차 중복 제거, 매각만, 지분 제외."""
    df = pd.DataFrame(raw_rows)
    if df.empty:
        return df

    numeric = ["apslEvlAmt", "landSqms", "bldSqms", "usbdNft"]
    for col in numeric:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    # 같은 물건이 주 단위 재입찰 회차별로 여러 행 나온다.
    # 물건관리번호로 묶어서 입찰시작일이 가장 빠른 회차 한 건만 남긴다.
    before = len(df)
    if "cltrMngNo" in df.columns and "cltrBidBgngDt" in df.columns:
        df["_bidBgngDt"] = pd.to_datetime(df["cltrBidBgngDt"], errors="coerce")
        df = (
            df.sort_values("_bidBgngDt")
            .drop_duplicates(subset="cltrMngNo", keep="first")
            .drop(columns="_bidBgngDt")
        )
        print(f"  회차 중복 제거 (물건관리번호별 최빠른 입찰시작일만): {before} → {len(df)}")

    before = len(df)
    if "dspsMthodNm" in df.columns:
        df = df[df["dspsMthodNm"] == "매각"]
        print(f"  매각 물건만 (임대 제외): {before} → {len(df)}")

    before = len(df)
    if EXCLUDE_SHARE and "alcYn" in df.columns:
        df = df[df["alcYn"] != "Y"]
        print(f"  지분물건 제외: {before} → {len(df)}")

    return df


def build_dataframe(df, category):
    """공통 정리를 마친 df 에서 한 구분(상가/주택)을 골라 필요월세 등을 계산한다."""
    label = category["구분"]
    print(f"\n[{label}]")

    # 괄호 안은 왜 빠졌는지 보기 위한 건수다. 0건이 필터 때문인지 빈 값 때문인지 로그로 가른다.
    before = len(df)
    df = df[df["cltrUsgMclsCtgrId"].astype(str) == category["mcls"]]
    note = ""
    if category["scls"]:
        same_class = len(df)
        df = df[df["cltrUsgSclsCtgrId"].astype(str).isin(category["scls"])]
        note = f" (대분류 일치 {same_class}, 그중 대상 아닌 소분류 {same_class - len(df)})"
    print(f"  {label} 용도만: {before} → {len(df)}{note}")

    lo, hi = category["min_appraisal"], category["max_appraisal"]
    before, blank = len(df), int(df["apslEvlAmt"].isna().sum())
    df = df[df["apslEvlAmt"].fillna(0).between(lo, hi)]
    print(f"  감정가 {lo:,}~{hi:,}원: {before} → {len(df)} (감정가 빈 물건 {blank})")

    if df.empty:
        return df

    df = df.assign(구분=label, 평수=(df["bldSqms"] / 3.3058).round(1))

    before, blank = len(df), int(df["평수"].isna().sum())
    df = df[df["평수"].fillna(0) >= MIN_PY].copy()
    print(f"  평수 {MIN_PY}평 이상: {before} → {len(df)} "
          f"(제외: 면적 빈 물건 {blank}, {MIN_PY}평 미만 {before - len(df) - blank})")

    if df.empty:
        return df

    if "onbidCltrNm" in df.columns:
        floor_info = df["onbidCltrNm"].map(extract_floor)
        df["층"] = floor_info.map(lambda t: t[0])
        df["지하여부"] = floor_info.map(lambda t: t[1])

    add_rent_columns(df, "apslEvlAmt", category)

    def warn_label(n):
        if n >= FAILED_BID_STRONG_WARN:
            return f"🔴 유찰{int(n)}회"
        if n >= FAILED_BID_WARN:
            return f"⚠ 유찰{int(n)}회"
        return ""

    df["경고"] = df["usbdNft"].fillna(0).map(warn_label)
    df["온비드링크"] = df.apply(onbid_detail_url, axis=1)

    return df


# 차세대 온비드 물건 상세 (2026-10 확인). 예전 /op/cta/cltrdtl/collateralRealEstateDetail.do?cltrHstrNo= 는 404.
# 네 값이 모두 있어야 열리고 하나라도 빠지면 500 이다. 넷 다 목록 API 응답에 들어 있다.
# 회차(pbctNo·pbctCdtnNo)는 prepare_dataframe 에서 남긴 행의 것을 쓴다.
ONBID_DETAIL_URL = "https://www.onbid.co.kr/op/cltrpbancinf/cltrdtl/CltrDtlController/mvmnCltrDtl.do"
ONBID_DETAIL_KEYS = ["onbidCltrno", "onbidPbancNo", "pbctNo", "pbctCdtnNo"]


def onbid_detail_url(row):
    """API 한 행으로 온비드 물건 상세 주소를 만든다. 값이 하나라도 없으면 빈 문자열."""
    values = []
    for key in ONBID_DETAIL_KEYS:
        value = pd.to_numeric(row.get(key), errors="coerce")
        if pd.isna(value):
            return ""
        values.append(f"{key}={int(value)}")
    return ONBID_DETAIL_URL + "?" + "&".join(values)


KEEP_COLUMNS = [
    "구분",
    "cltrMngNo", "onbidCltrNm", "층", "지하여부", "cltrUsgSclsCtgrNm",
    "lctnSdnm", "lctnSggnm", "lctnEmdNm",
    "apslEvlAmt", "가정낙찰가", "필요월세", "평당필요월세",
    "층별계수", "1층환산 평당필요월세",
    "bldSqms", "평수", "landSqms",
    "usbdNft", "경고", "alcYn", "evcRsbyTrgtCont",
    "cltrBidBgngDt", "cltrBidEndDt", "dtbtRqrEdtmCont",
    "pbctStatNm", "ltnoPnu", "mdfcnDt", "온비드링크",
]

RENAMES = {
    "cltrMngNo": "물건관리번호",
    "onbidCltrNm": "물건명",
    "cltrUsgSclsCtgrNm": "용도",
    "lctnSdnm": "시도", "lctnSggnm": "시군구", "lctnEmdNm": "읍면동",
    "apslEvlAmt": "감정가",
    "bldSqms": "건물면적", "landSqms": "토지면적",
    "usbdNft": "유찰횟수", "alcYn": "지분여부",
    "evcRsbyTrgtCont": "명도책임",
    "cltrBidBgngDt": "입찰시작", "cltrBidEndDt": "입찰마감",
    "dtbtRqrEdtmCont": "배분요구종기",
    "pbctStatNm": "상태", "ltnoPnu": "PNU", "mdfcnDt": "최종수정",
}

# 저장되는 CSV의 공통 컬럼 (한글 이름). 법원경매 수집기도 이 순서를 따른다.
OUTPUT_COLUMNS = [RENAMES.get(c, c) for c in KEEP_COLUMNS] + ["신규"]


def _fmt(value):
    return "" if pd.isna(value) else f"{value:,.0f}"


def output_path(category, prefix):
    return OUT_DIR / f"{prefix}_{category['slug']}_{kst.today()}.csv"


def save_empty(category, prefix):
    """조건을 통과한 물건이 없어도 헤더만 있는 CSV를 남긴다.

    파일이 없으면 다음 단계(상세조회·텔레그램)가 며칠 전 파일을 오늘 것으로 오인할 수 있다.
    최초발견일 파일은 건드리지 않는다.
    """
    path = output_path(category, prefix)
    pd.DataFrame(columns=OUTPUT_COLUMNS).to_csv(path, index=False, encoding="utf-8-sig")
    print(f"[{category['구분']}] 조건을 통과한 물건이 없습니다. 빈 CSV를 {path} 에 저장했습니다.")


def update_first_seen(ids, name):
    """물건별 최초발견일(한국 날짜)을 갱신해 저장하고 {물건관리번호: 날짜} 를 돌려준다.

    파일에는 '지금 목록에 있는 물건' 만 남는다.
    - 이번에도 목록에 있는 물건: 기록된 날짜를 그대로 둔다 (다시 덮지 않는다).
    - 처음 보는 물건, 또는 직전 저장 때 목록에 없었다가 돌아온 물건: 오늘 날짜.
    - 목록에서 빠진 물건: 지운다. 그래서 나중에 돌아오면 그날이 새 최초발견일이 된다 (기일변경 등).
    신규 = 최초발견일이 오늘인 물건이라, 같은 날 몇 번을 돌려도 그날 신규는 그대로 남는다.
    파일이 아예 없으면(처음 실행) 날짜를 알 수 없으므로 null 로 두고 신규로 치지 않는다.

    키는 물건관리번호(경매는 '법원 사건번호-물건번호')다. 이름이 섞일 수 없도록 그 형식만 저장한다.
    일부 지역 수집이 실패한 결과는 수집기가 이 함수까지 오지 않게 막는다 (빠진 물건이 지워지지 않도록).
    """
    path = OUT_DIR / name
    first_run = not path.exists()
    store = {} if first_run else json.loads(path.read_text(encoding="utf-8"))
    today = kst.today()

    ids = set(ids)
    bad = {i for i in ids if not FIRST_SEEN_KEY_RE.fullmatch(i)}
    if bad:
        # 키를 그대로 찍으면 로그에 무엇이 섞였는지 남으므로 개수만 알린다.
        print(f"::warning::{name}: 물건관리번호 형식이 아닌 {len(bad)}건은 최초발견일을 저장하지 않습니다.")
    updated = {i: (store[i] if i in store else (None if first_run else today)) for i in sorted(ids - bad)}
    path.write_text(json.dumps(updated, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    return {**updated, **{i: today for i in bad}}


def save_output(out, category, prefix, first_seen_name, preview_cols):
    """신규 표시를 붙이고 정렬해서 data/{prefix}_{slug}_YYYY-MM-DD.csv 로 저장한다.

    out 은 OUTPUT_COLUMNS 중 '신규'를 뺀 컬럼(+출처별 추가 컬럼)을 가진 DataFrame 이다.
    신규 = 최초발견일이 오늘(KST)인 물건 (update_first_seen 참고).
    """
    ids = out["물건관리번호"].astype(str)
    first_seen = update_first_seen(ids, first_seen_name)
    today = kst.today()
    out = out.copy()
    out["신규"] = ids.map(lambda x: "Y" if first_seen.get(x) == today else "")

    extras = [c for c in out.columns if c not in OUTPUT_COLUMNS]
    out = out[OUTPUT_COLUMNS + extras].sort_values(sort_column(category), ascending=True)

    path = output_path(category, prefix)
    out.to_csv(path, index=False, encoding="utf-8-sig")

    print(f"\n[{category['구분']}] {len(out)}건을 {path} 에 저장했습니다.")
    print(f"이 중 신규(최초발견일 {today}) {(out['신규'] == 'Y').sum()}건")

    cols = [c for c in preview_cols if category["floor_coef"] or c not in ("층별계수", "1층환산 평당필요월세")]
    preview = out[cols].head(15).copy()
    for col in ("감정가", "최저매각가", "필요월세", "평당필요월세", "1층환산 평당필요월세"):
        if col in preview.columns:
            preview[col] = preview[col].map(_fmt)
    print("--- 미리보기 ---")
    print(preview.to_string(index=False))


# ---------------------------------------------------------------------------

def main():
    if not SERVICE_KEY:
        sys.exit(
            "인증키가 없습니다. 환경변수 ONBID_KEY 를 설정하세요.\n"
            "  로컬: 프로젝트 루트에 .env 파일을 만들고 ONBID_KEY=발급받은Decoding키 를 적으세요 (.env.example 참고).\n"
            "  GitHub Actions: 저장소 Secrets에 ONBID_KEY 를 등록하세요."
        )
    print(f"인증키 길이: {len(SERVICE_KEY)}자 (끝 4자리: ...{SERVICE_KEY[-4:]})")

    # 도중에 죽어도 같은 날 앞 실행의 '정상' 기록이 남지 않게 먼저 덮어 둔다.
    regions = {}
    write_status(regions, ["수집이 끝나지 않음"])

    raw, failed, empty = [], "", []
    for target in TARGETS:
        label, record = " ".join(target.values()), {}
        try:
            rows = collect_region(target, record)
            regions[label] = record
            problem = region_problem(record)
        except requests.RequestException as exc:
            print(f"  ! 요청 실패: {exc}")
            problem = "요청 실패"
        if problem == EMPTY and target in MAY_BE_EMPTY:
            empty.append(target)
            if len(empty) < len(MAY_BE_EMPTY):
                print("  0건으로 보고 나머지 지역을 계속 받습니다.")
                continue
            label, problem = "고양시", f"{len(empty)}개 구 모두 {EMPTY}"
        if problem:
            # 한 지역이라도 빠지면 아래에서 아무것도 저장하지 않는다. 남은 지역을 받아도 버리므로 바로 멈추고
            # 새 실행의 재시도에 맡긴다 (2026-12-23: 연결이 막힌 채 네 지역을 다 돌며 7분을 썼다).
            print("  남은 지역은 시도하지 않습니다.")
            failed = f"{label} {problem}"
            break
        raw.extend(rows)

    # 일부 지역이라도 못 받았으면 (시간 초과·오류 응답·총건수보다 덜 받음, 서울이나 고양시 전체가 0건) 결과가 불완전하다.
    # 불완전한 결과를 저장하면 그날 CSV 가 0건처럼 보이고 최초발견일 파일에서 빠진 물건이 지워져 다음에 멀쩡한
    # 물건이 '신규'로 쏟아진다. 그래서 아무것도 저장하지 않고 종료 코드 1 로 끝낸다. 워크플로는 이 단계가
    # 실패해도 계속 진행하고 30분 뒤 다시 돌린다. 그날 파일이 없으면 텔레그램에 '공매 수집 파일 없음' 경고가
    # 붙고 웹페이지는 직전 날짜를 보여 준다.
    if failed:
        write_status(regions, [failed])
        print(f"\n::error::온비드 수집 불완전 — {failed}. 저장하지 않습니다.")
        sys.exit(1)

    print(f"\n총 {len(raw)}건 수집. 필터를 적용합니다.")
    save_categories(raw)
    write_status(regions, [])


def save_categories(raw):
    base = prepare_dataframe(raw)

    for category in CATEGORIES:
        df = build_dataframe(base, category)
        if df.empty:
            save_empty(category, "onbid")
            continue

        cols = [c for c in KEEP_COLUMNS if c in df.columns]
        out = df[cols].rename(columns=RENAMES)
        save_output(
            out, category, "onbid", category["first_seen"],
            ["물건명", "층", "지하여부", "용도", "감정가", "필요월세", "평수",
             "평당필요월세", "층별계수", "1층환산 평당필요월세", "경고"],
        )


if __name__ == "__main__":
    main()
