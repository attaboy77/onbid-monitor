"""
법원경매 상가 수집기 (courtauction.go.kr)
=========================================

서울 + 고양시(덕양·일산동·일산서)의 상가(상업용및업무용)·주택(아파트·연립·다세대·빌라·단독·다가구)
경매 물건을 수집하고, onbid_collect2.py 와 같은 가정으로 필요월세를 역산해
온비드와 같은 컬럼 구성의 CSV로 구분별로 저장한다. 가격 조건은 최저매각가 기준이다.

법원경매정보에는 공식 API가 없다. 2025년 개편 이후 화면은 WebSquare가 내부 JSON 호출로 채우는데,
tools/court_capture.py 로 캡처해 보니 물건상세검색은 아래 엔드포인트 하나로 동작했다.
쿠키나 로그인 없이 requests 만으로 호출된다.

    POST /pgj/pgjsearch/searchControllerMain.on
    body: {"dma_pageInfo": {...}, "dma_srchGdsDtlSrchInfo": {...}}

알아낸 규칙
-----------
- 시도는 rprsAdongSdCd (서울 11, 경기 41). 시군구는 rprsAdongSggCd 에 화면 드롭다운의 3자리 코드를 넣는다
  (고양 덕양 471 / 일산동 285 / 일산서 287). 5자리(41471)를 넣으면 0건이 된다.
- 용도: 대분류 20000(건물) → 중분류 21100(상업용및업무용) / 20100(주거용건물).
  소분류는 코드 하나만 제대로 걸린다 (콤마로 여러 개를 넣으면 엉뚱한 결과). 그래서 중분류로 받고 소분류는 받은 뒤 거른다.
- 감정가 범위는 aeeEvlAmtMin / aeeEvlAmtMax, 최저매각가 범위는 lwsDspslPrcMin / lwsDspslPrcMax (원 단위 문자열).
  최저매각가 상한을 걸어도 조금 넘는 행이 섞여 오므로 받은 뒤 한 번 더 거른다.
- 매각기일 범위 bidBgngYmd~bidEndYmd. 시작일이 과거면 0건이 나오므로 오늘부터 조회한다.
  공고된 기일은 대략 2~3개월 앞까지만 있어서 끝을 넉넉히 잡아도 된다.
- 결과는 '목록' 단위 행이다 (일괄매각이면 토지·건물이 따로 나온다). 페이징도 이 행 기준이고
  pageSize 는 50까지 된다 (100은 400 오류). 물건 단위로 쓰려면 법원+사건번호+물건번호로 묶어야 한다.

실행
----
    python court_collect.py

산출물
------
    data/court_commercial_YYYY-MM-DD.csv    상가 (온비드 CSV와 같은 컬럼 + 경매 전용 컬럼)
    data/court_residential_YYYY-MM-DD.csv   주택
    data/court_commercial_first_seen.json   상가 물건별 최초발견일 (신규 판정, onbid_collect2.update_first_seen)
    data/court_residential_first_seen.json  주택 물건별 최초발견일
    data/court_detail_cache.json            물건 상세 캐시 (대지권 면적 + 매각물건명세서 머리 항목, fill_details 참고)
    data/court_aee_cache.json               감정평가요항표 캐시 (사건 단위, 이름을 가린 글. court_aee.py 참고)

집합건물은 목록 응답에 토지면적이 없어 물건 상세의 대지권 비율로 '대지권면적' 컬럼을 채운다.
'건물현황' 컬럼에는 목록의 건물 내역(pjbBuldList: 구조·용도·층별 면적) 원문을 이름을 가려 남긴다.
상세 페이지의 건축물현황 표는 이 컬럼을 building_rows() 로 나눠 그린다.
"""

import json
import re
import sys
import time
from datetime import timedelta
from pathlib import Path

import pandas as pd
import requests

import kst
from name_guard import mask_names_output
# 수익률 역산 가정과 공통 필터, 층 파싱은 온비드 수집기와 같은 것을 쓴다. 한쪽만 바꾸면 비교가 어긋난다.
from onbid_collect2 import (
    CATEGORIES as ONBID_CATEGORIES,
    EXCLUDE_SHARE,
    MIN_PY,
    add_rent_columns,
    extract_floor,
    save_empty,
    save_output,
)

# ---------------------------------------------------------------------------
# 설정
# ---------------------------------------------------------------------------

BASE_URL = "https://www.courtauction.go.kr"
SEARCH_URL = BASE_URL + "/pgj/pgjsearch/searchControllerMain.on"

# 브라우저가 보내는 헤더를 그대로 흉내낸다. submissionid / sc-userid 는 WebSquare 가 붙이는 값이다.
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
    "Content-Type": "application/json;charset=UTF-8",
    "Referer": BASE_URL + "/pgj/index.on?w2xPath=/pgj/ui/pgj100/PGJ151F00.xml",
    "submissionid": "mf_wfm_mainFrame_sbm_selectGdsDtlSrch",
    "sc-userid": "SYSTEM",
}

PAGE_SIZE = 50      # 서버 상한. 100은 400 오류
BID_DAYS = 180      # 오늘부터 며칠 뒤 매각기일까지 볼지

# 조회 대상 지역. 시도 하나 + (선택) 시군구 하나씩 호출한다.
TARGETS = [
    {"label": "서울특별시", "sd": "11", "sgg": ""},
    {"label": "고양시 덕양구", "sd": "41", "sgg": "471"},
    {"label": "고양시 일산동구", "sd": "41", "sgg": "285"},
    {"label": "고양시 일산서구", "sd": "41", "sgg": "287"},
]

USAGE_LCL = "20000"   # 건물


def _onbid(label):
    return next(c for c in ONBID_CATEGORIES if c["구분"] == label)


# 구분별 조건. 구분 이름·slug·취득세율·층별계수 사용 여부는 온비드 설정을 그대로 따르고,
# 용도코드와 가격 조건(최저매각가 상한)만 경매용으로 덮어쓴다.
# 상한이 둘인 이유: 목록 API 의 최저매각가는 직전 기일 가격이라 유찰 1회 이상이면 25~43% 높다.
# 최종 상한으로 바로 거르면 실제로는 상한 안인 물건이 빠지므로, 질의·1차는 넉넉히(÷0.7) 받고
# 기일내역으로 가격을 교정한 뒤(fill_details → apply_schedule) 최종 상한으로 거른다 (build_dataframe).
# 0.7 은 받을 범위를 정하는 데만 쓴다. 저장되는 가격은 반드시 기일내역 값이다.
CATEGORIES = [
    {
        **_onbid("상가"),
        "mcl": "21100",             # 상업용및업무용
        "scl": None,                # 소분류 전체 (근린생활시설·판매·업무 등)
        "max_min_price": 715_000_000,           # 질의·1차 상한 (= 최종 ÷ 0.7)
        "final_max_min_price": 500_000_000,     # 기일내역으로 가격을 교정한 뒤의 최종 상한
        "first_seen": "court_commercial_first_seen.json",
    },
    {
        **_onbid("주택"),
        "mcl": "20100",             # 주거용건물
        # 단독, 다가구, 아파트, 연립, 다세대, 빌라
        # (다중주택·기숙사·상가주택·오피스텔·주상복합 제외)
        "scl": {"20101", "20102", "20104", "20105", "20106", "20108"},
        "max_min_price": 143_000_000,
        "final_max_min_price": 100_000_000,
        "first_seen": "court_residential_first_seen.json",
    },
]

# 경매는 유찰 1회마다 최저가가 20~30%씩 내려가므로 공매(주 단위 재입찰)보다 기준을 낮게 둔다.
FAILED_BID_WARN = 3
FAILED_BID_STRONG_WARN = 5

# 물건비고에 이 단어가 있으면 경고 컬럼에 붙인다.
RISK_KEYWORDS = [
    "유치권", "법정지상권", "분묘", "대지권미등기", "대지권 미등기", "대지권없음",
    "건물만", "토지만", "토지별도등기", "선순위", "대항력", "위반건축물", "지분",
]

# 소분류 코드 → 이름 (selectSclLst.on 응답)
SCL_NAMES = {
    # 주거용건물 20100
    "20101": "단독주택", "20102": "다가구주택", "20103": "다중주택",
    "20104": "아파트", "20105": "연립주택", "20106": "다세대주택",
    "20107": "기숙사", "20108": "빌라", "20109": "상가주택",
    "20110": "오피스텔", "20111": "주상복합",
    # 상업용및업무용 21100
    "21101": "근린생활시설", "21102": "문화및집회시설", "21103": "종교시설",
    "21104": "판매시설", "21105": "운수시설", "21106": "의료시설",
    "21107": "교육연구시설", "21108": "노유자시설", "21109": "수련시설",
    "21110": "운동시설", "21111": "업무시설", "21112": "숙박시설",
    "21113": "위락시설", "21114": "교정및군사시설", "21115": "방송통신시설",
    "21116": "발전시설", "21117": "묘지관련시설", "21118": "관광휴게시설",
}

# 목록구분(mokGbncd): 01 토지, 02 건물, 03 집합건물
MOK_LAND = "01"


# ---------------------------------------------------------------------------
# 수집
# ---------------------------------------------------------------------------

def search_body(target, category, page, start, end):
    """물건상세검색 요청 본문. 화면이 보내는 필드를 모두 채워야 서버가 받아준다."""
    return {
        "dma_pageInfo": {
            "pageNo": page, "pageSize": PAGE_SIZE, "bfPageNo": "", "startRowNo": "",
            "totalCnt": "", "totalYn": "Y" if page == 1 else "N", "groupTotalCount": "",
        },
        "dma_srchGdsDtlSrchInfo": {
            "rletDspslSpcCondCd": "", "bidDvsCd": "000331", "mvprpRletDvsCd": "00031R",
            "cortAuctnSrchCondCd": "0004601",
            "rprsAdongSdCd": target["sd"], "rprsAdongSggCd": target["sgg"], "rprsAdongEmdCd": "",
            "rdnmSdCd": "", "rdnmSggCd": "", "rdnmNo": "",
            "mvprpDspslPlcAdongSdCd": "", "mvprpDspslPlcAdongSggCd": "", "mvprpDspslPlcAdongEmdCd": "",
            "rdDspslPlcAdongSdCd": "", "rdDspslPlcAdongSggCd": "", "rdDspslPlcAdongEmdCd": "",
            "cortOfcCd": "", "jdbnCd": "", "execrOfcDvsCd": "",
            "lclDspslGdsLstUsgCd": USAGE_LCL, "mclDspslGdsLstUsgCd": category["mcl"],
            "sclDspslGdsLstUsgCd": "",
            "cortAuctnMbrsId": "",
            "aeeEvlAmtMin": "", "aeeEvlAmtMax": "",
            "lwsDspslPrcRateMin": "", "lwsDspslPrcRateMax": "",
            "flbdNcntMin": "", "flbdNcntMax": "", "objctArDtsMin": "", "objctArDtsMax": "",
            "mvprpArtclKndCd": "", "mvprpArtclNm": "", "mvprpAtchmPlcTypCd": "",
            "notifyLoc": "on", "lafjOrderBy": "", "pgmId": "PGJ151F01", "csNo": "",
            "cortStDvs": "2", "statNum": 1,
            "bidBgngYmd": start, "bidEndYmd": end, "dspslDxdyYmd": "",
            "fstDspslHm": "", "scndDspslHm": "", "thrdDspslHm": "", "fothDspslHm": "",
            "dspslPlcNm": "", "lwsDspslPrcMin": "",
            "lwsDspslPrcMax": str(category["max_min_price"]),
            "grbxTypCd": "", "gdsVendNm": "", "fuelKndCd": "",
            "carMdyrMax": "", "carMdyrMin": "", "carMdlNm": "", "sideDvsCd": "",
        },
    }


# 법원경매 사이트는 GitHub Actions 러너(해외 IP)에서 가끔 연결 자체가 안 된다
# (2026-10-28, 11-05 에 모든 요청이 ConnectTimeout). 잠깐 끊긴 경우를 넘기도록 간격을 늘려 재시도한다.
RETRY_WAITS = (10, 30, 90)     # 재시도 전 대기(초). 첫 시도 포함 총 4번
REQUEST_TIMEOUT = (15, 60)     # (연결, 응답) 초


class SiteUnreachable(Exception):
    """재시도해도 사이트에 연결이 안 된다. 남은 지역도 시도하지 않는다."""


def post_with_retry(session, body):
    for attempt, wait in enumerate((*RETRY_WAITS, None), 1):
        try:
            response = session.post(SEARCH_URL, json=body, timeout=REQUEST_TIMEOUT)
            if response.status_code < 500:
                return response
            err = requests.HTTPError(f"HTTP {response.status_code}")
        except (requests.ConnectionError, requests.Timeout) as exc:
            err = exc
        if wait is None:
            if isinstance(err, (requests.ConnectionError, requests.ConnectTimeout)):
                raise SiteUnreachable(str(err)) from err
            raise err
        print(f"    ! 요청 실패 ({type(err).__name__}), {wait}초 뒤 재시도 {attempt}/{len(RETRY_WAITS)}")
        time.sleep(wait)


def fetch_page(session, target, category, page, start, end):
    body = search_body(target, category, page, start, end)
    response = post_with_retry(session, body)
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError:
        print("    ! JSON이 아닌 응답을 받았습니다. 앞부분을 표시합니다:")
        print("      " + response.text[:400].replace("\n", " "))
        return [], 0

    data = payload.get("data") or {}
    if payload.get("status") != 200 or "dlt_srchResult" not in data:
        print(f"    ! 예상과 다른 응답: {payload.get('message')} / {str(payload.get('errors'))[:200]}")
        return [], 0

    total = data.get("dma_pageInfo", {}).get("totalCnt") or 0
    return data["dlt_srchResult"] or [], int(total)


def collect_region(session, target, category, start, end):
    print(f"\n[{category['구분']} / {target['label']}]")
    rows, page, total = [], 1, None
    while True:
        items, count = fetch_page(session, target, category, page, start, end)
        if page == 1:
            total = count
        if not items:
            break
        rows.extend(items)
        print(f"  page {page}: {len(items)}행 (누적 {len(rows)}/{total})")
        if total and len(rows) >= total:
            break
        page += 1
        time.sleep(0.5)      # 서버 배려
    return rows


# ---------------------------------------------------------------------------
# 가공
# ---------------------------------------------------------------------------

AREA_RE = re.compile(r"([\d,]+(?:\.\d+)?)\s*㎡")
# 칸 너비 때문에 숫자 중간에서 줄이 바뀐 경우: '3층 81\n8.09㎡' → '3층 818.09㎡'
WRAPPED_NUM_RE = re.compile(r"(\d)[ \t]*\n[ \t]*(?=[\d,]*\.?\d+[ \t]*㎡)")
FLOOR_WORD_RE = re.compile(r"층|지하|지층|옥탑|다락|계단|내역")


def building_rows(text):
    """건물 내역 원문 → (구조·용도 줄 목록, [{'구분', '면적', '제외'}]).

    '철근콘크리트조 라멘조 3층 시장\\n1층 811.58㎡\\n옥탑 83.52㎡(연면적제외)' 같은 글이다.
    ㎡ 가 없는 줄은 구조·용도, ㎡ 앞의 글은 구분(층)으로 본다. 집합건물은 '철근콘크리트조 56.88㎡' 처럼
    층 없이 전유면적만 오므로 그 앞 글은 구조로 옮기고 구분은 '건물' 로 둔다.
    '제외' 는 연면적 제외 표기나 '내역'(위 층 면적의 일부)이라 합계에 넣지 않는 행이다.
    """
    if not isinstance(text, str) or not text.strip():
        return [], []
    desc, rows = [], []
    for line in WRAPPED_NUM_RE.sub(r"\1", text).splitlines():
        line = line.strip()
        if not line:
            continue
        matches = list(AREA_RE.finditer(line))
        if not matches:
            desc.append(line)
            continue
        start = 0
        for m in matches:
            label = line[start:m.start()].strip(" :,·")
            start = m.end()
            if label and not FLOOR_WORD_RE.search(label):
                desc.append(label)
                label = "건물"
            # '내역 …'·'내 19.32㎡' 는 위 층 면적의 일부(내역)라 합계에서 뺀다
            rows.append({"구분": label or "건물", "면적": float(m.group(1).replace(",", "")),
                         "제외": "제외" in line or label.startswith("내")})
    return desc, rows


def sum_area(text):
    """'1층 92.34㎡\\n2층 66.09㎡' 같은 면적 목록을 합산한다. '(연면적 제외)' 줄은 뺀다."""
    _, rows = building_rows(text)
    kept = [r["면적"] for r in rows if not r["제외"]]
    return round(sum(kept), 2) if kept else None


def item_floor(main):
    """'지1층비01호', '12층1212호' 같은 목록(buldList)에서 층을 뽑고, 없으면 소재지(printSt)에서 뽑는다.

    예전에는 '(지하)?(\\d+)층' 만 봐서 '지1층'·'제지2층' 을 지상층으로 읽었다 (2026-12 수정).
    """
    floor, basement = extract_floor(main.get("buldList"))
    if floor is None and not basement:
        floor, basement = extract_floor(main.get("printSt"))
    return floor, basement


# 물건 상세 캐시. 대지권 면적(rgltLandLstAll)과 매각물건명세서 머리 항목은 목록 응답에 없고
# 물건 상세(court_rights.CourtClient.detail)에만 있다. 상세 응답은 사진 때문에 물건당 2~6MB·약 2초라
# 날마다 전부 받지 않고 물건별로 캐시해 새 물건(과 명세서가 아직 없는 물건)만 받는다.
# 캐시 키는 '법원|사건번호|물건번호' (이름이 들어가지 않는다). 항목 형식·다시 받는 조건은
# court_rights.detail_entry / detail_due, 저장 전 검사는 court_rights.validate_detail_cache.
DETAIL_CACHE_KEEP_DAYS = 60
DETAIL_FETCH_MAX = 200        # 한 번에 새로 받을 최대 건수. 2026-12 에 150 → 200 (사진이 없는 사건을 며칠에 걸쳐 채운다)
# 사진(photos.py)은 같은 상세 응답에서 꺼낸다. 사진이 아직 없는 사건은 사건마다 물건 하나를 골라
# 상세가 '받을 때'가 아니어도 먼저 받는다. 한 번에 몰아 받지 않고 위 상한 안에서 하루씩 채운다.
DETAIL_FAIL_STOP = 5          # 연속 실패가 이만큼이면 남은 조회를 그만둔다
# 감정평가요항표(court_aee)도 같은 상세 응답에서 꺼낸다. 요항표가 들어오기 전에 상세를 받아 둔 사건은
# 상세가 '받을 때'가 아니라 다시 받지 않으므로, 요항표가 없는 사건을 사건마다 물건 하나씩 따로 받는다.
# 위 상한 안에서, 그중 요항표만을 위한 조회는 하루 이만큼까지 (며칠에 걸쳐 채운다).
AEE_BACKFILL_MAX = 50
NUM_RE = re.compile(r"[\d,]+(?:\.\d+)?")


def land_right_area(detail):
    """상세 응답의 대지권 목록으로 대지권 면적(㎡)을 계산한다. 목록이 없으면 None.

    필지마다 '토지면적 × 대지권비율(분자/분모)' 를 더한다.
    예: 3필지 659.2+659.2+659.1㎡, 비율 1977.5분의 8.973 → 8.973㎡
    """
    total, seen = 0.0, set()
    for group in detail.get("rgltLandLstAll") or []:
        for land in group if isinstance(group, list) else [group]:
            key = (land.get("dspslObjctSeq"), land.get("rgltLandSeq"), land.get("rgltLandLtnoAddr"))
            if key in seen:
                continue
            seen.add(key)
            area = NUM_RE.search(str(land.get("landArDts") or ""))
            try:
                num = float(str(land.get("rgltRateNmrtVal")).replace(",", ""))
                den = float(str(land.get("rgltRateDnmnVal")).replace(",", ""))
            except (TypeError, ValueError):
                continue
            if not area or den <= 0:
                continue
            total += float(area.group().replace(",", "")) * num / den
    return round(total, 2) if seen and total > 0 else None


def fill_details(df):
    """물건 상세 캐시를 채우고 '대지권면적' 컬럼을 붙인다. 실패해도 수집은 계속한다."""
    # court_rights 가 무거운 의존성(pdfplumber)을 가져오고 이 모듈을 import 하므로 필요할 때만
    from court_rights import (
        DETAIL_CACHE_PATH, CourtClient, detail_cache_text, detail_due, detail_entry, item_key,
        load_detail_cache, sale_of, validate_detail_cache,
    )
    from name_guard import report
    import court_aee

    cache = load_detail_cache()
    aee = court_aee.load()
    today = kst.today()
    keys = [item_key(r) for _, r in df.iterrows()]
    sales = [sale_of(r) for _, r in df.iterrows()]
    # 매각기일이 가까운 것부터 (한도에 걸려도 곧 입찰할 물건이 먼저 채워진다)
    # 기일내역(최저매각가)이 목록과 어긋난 물건도 다시 받는다 (court_rights.schedule_stale)
    fails_n = [int(f) for f in df["유찰횟수"]]
    due = sorted((s, i) for i, k, s, f in zip(df.index, keys, sales, fails_n)
                 if detail_due(cache.get(k), s, today, failed=f))

    # 사진이 아직 없는 사건: 사건마다 물건 하나. 이것을 먼저 받고, 그다음 상세가 받을 때가 된 물건.
    photo_need = []
    client = None
    try:
        import photos
        codes = photos.cached_court_codes()
        if not codes:
            client = CourtClient()
            codes = client.court_codes
        seen_cases = set()
        for i, s in sorted(zip(df.index, sales), key=lambda t: t[1]):
            row = df.loc[i]
            code = codes.get(str(row["법원"]).strip())
            case = (code, str(row["사건번호"]))
            if not code or case in seen_cases:
                continue
            seen_cases.add(case)
            if not photos.has_photos(photos.court_dir(*case)):
                photo_need.append((s, i))
    except Exception as exc:
        print(f"  ! 사진 없는 사건 확인 실패, 상세만 받습니다: {type(exc).__name__}")
    in_photo = {i for _, i in photo_need}
    need = photo_need + [(s, i) for s, i in due if i not in in_photo]

    # 요항표가 없는 사건: 위에서 이미 받을 물건이 없는 사건만, 매각기일이 가까운 것부터 사건마다 물건 하나
    case_of = {i: court_aee.case_key(df.at[i, "법원"], df.at[i, "사건번호"]) for i in df.index}
    covered = {case_of[i] for _, i in need[:DETAIL_FETCH_MAX]}
    aee_need, seen_cases = [], set()
    for s, i in sorted(zip(sales, df.index), key=lambda t: t[0]):
        case = case_of[i]
        if case in aee or case in covered or case in seen_cases:
            continue
        seen_cases.add(case)
        aee_need.append((s, i))
    aee_missing = len(aee_need)
    need += aee_need[:AEE_BACKFILL_MAX]

    if need:
        print(f"  물건 상세 조회: {len(need)}건 대상 (사진 없는 사건 {len(photo_need)} · 상세 받을 때 {len(due)} · "
              f"요항표 없는 사건 {aee_missing} 중 {min(aee_missing, AEE_BACKFILL_MAX)}), "
              f"이번에 최대 {DETAIL_FETCH_MAX}건 (캐시 {len(cache)}건)")
        try:
            client = client or CourtClient()
            client.aee = aee            # 상세를 받을 때마다 요항표를 이름을 가려 담는다 (court_aee)
        except Exception as exc:
            print(f"  ! 상세 조회용 접속 실패, 건너뜁니다: {type(exc).__name__}")
            need = []
        fails = 0
        for n, (sale, i) in enumerate(need[:DETAIL_FETCH_MAX], 1):
            row = df.loc[i]
            try:
                code = client.court_codes[str(row["법원"]).strip()]
                detail = client.detail(code, str(row["사건번호"]), int(row["물건번호"]))
                cache[keys[df.index.get_loc(i)]] = detail_entry(detail or {}, sale, today)
                fails = 0
            except Exception as exc:
                fails += 1
                print(f"    ! {row['물건관리번호']} 상세 조회 실패 ({type(exc).__name__})")
                if fails >= DETAIL_FAIL_STOP:
                    print("  ! 연속 실패로 남은 상세 조회를 그만둡니다.")
                    break
            if n % 50 == 0:
                print(f"    {n}/{min(len(need), DETAIL_FETCH_MAX)}")
            time.sleep(0.5)

    df["대지권면적"] = [cache.get(k, {}).get("area") for k in keys]
    apply_schedule(df, cache, today)
    for k in keys:
        if k in cache:
            cache[k]["used"] = today
    cutoff = (kst.now() - timedelta(days=DETAIL_CACHE_KEEP_DAYS)).strftime("%Y-%m-%d")
    cache = {k: v for k, v in cache.items() if v.get("used", "") >= cutoff}

    problems = validate_detail_cache(json.loads(detail_cache_text(cache)))
    if problems:
        # 캐시는 쓰지 않는다. 대지권면적 컬럼은 숫자뿐이라 CSV 는 그대로 저장한다.
        report([f"{DETAIL_CACHE_PATH.name} {p}" for p in problems])
        print("  ! 상세 캐시에 허용되지 않은 값이 있어 저장하지 않았습니다.")
    else:
        DETAIL_CACHE_PATH.write_text(detail_cache_text(cache), encoding="utf-8")

    # 감정평가요항표: 오늘 목록에 있는 사건을 표시하고, 오래 안 보인 사건을 지운 뒤 검사해서 쓴다.
    cases = set(court_aee.case_key(c, n) for c, n in zip(df["법원"], df["사건번호"]))
    for case in cases & set(aee):
        aee[case]["used"] = today
    aee = {k: v for k, v in aee.items() if v.get("used", "") >= cutoff}
    court_aee.save(aee)
    print(f"  감정평가요항표: {len(cases & set(aee))}/{len(cases)}개 사건 (캐시 {len(aee)}개 사건)")

    with_spec = sum(1 for k in keys if (cache.get(k, {}).get("spec") or {}).get("작성일"))
    print(f"  대지권 면적: {df['대지권면적'].notna().sum()}/{len(df)}건 · 명세서 있음: {with_spec}/{len(df)}건")
    return df


# '최저가출처' 값. 목록 값을 그대로 쓴 물건 수를 셀 수 있게 남긴다.
SRC_SCHEDULE = "기일내역"
SRC_NO_DETAIL = "목록(상세 없음)"           # 상세를 아직 못 받았다
SRC_NO_UPCOMING = "목록(예정 기일 없음)"    # 기일내역에 아직 안 열린 매각기일이 없다
SRC_STALE = "목록(기일내역 낡음)"           # 기일내역이 목록의 매각기일·유찰횟수와 어긋나는데 오늘 다시 받지 못했다


def apply_schedule(df, cache, today, quiet=False):
    """최저매각가·매각기일을 상세 캐시의 기일내역 '아직 안 열린 매각기일' 로 바꾸고 최저가율을 다시 계산한다.

    목록 API 의 minmaePrice 는 직전에 열린 기일의 가격이라 유찰 1회 이상이면 한 회차 뒤처진다.
    기일내역이 목록과 어긋나면(court_rights.schedule_stale) 오늘 새로 받은 것만 믿는다.
    쓸 수 없으면 목록 값을 두고 '최저가출처' 에 이유를 남긴다. 물건별로 값이 다르다 (같은 사건이라도).
    """
    from court_rights import item_key, next_sale, sale_of, schedule_counts, schedule_stale

    # court_rights 가 CSV 를 다시 읽으면 날짜 칸이 숫자로 읽힌다. 'YYYYMMDD' 글자를 넣을 수 있게 맞춘다.
    for col in ("매각기일", "입찰시작", "입찰마감"):
        if col in df.columns:
            df[col] = df[col].astype(object)
    sources, sold, unpaid = [], [], []
    for i in df.index:
        row = df.loc[i]
        entry = cache.get(item_key(row))
        # 낙찰·미납 이력은 과거 기록이라 기일내역이 낡았어도 그대로 센다 (보여주기만 한다)
        counts = schedule_counts(entry["dxdy"]) if entry and entry.get("dxdy") is not None else (None, None)
        sold.append(counts[0])
        unpaid.append(counts[1])
        if not entry or entry.get("dxdy") is None:
            sources.append(SRC_NO_DETAIL)
            continue
        upcoming = next_sale(entry["dxdy"])
        if not upcoming:
            sources.append(SRC_NO_UPCOMING)
            continue
        if entry.get("fetched") != today and schedule_stale(entry, sale_of(row), int(row["유찰횟수"])):
            sources.append(SRC_STALE)
            continue
        df.at[i, "최저매각가"] = int(upcoming["price"])
        df.at[i, "매각기일"] = upcoming["ymd"]
        df.at[i, "입찰시작"] = df.at[i, "입찰마감"] = upcoming["ymd"] + (upcoming.get("hm") or "")
        sources.append(SRC_SCHEDULE)
    df["최저가출처"] = sources
    df["낙찰횟수"] = pd.Series(sold, index=df.index, dtype=object)
    df["대금미납횟수"] = pd.Series(unpaid, index=df.index, dtype=object)
    if "경고" in df.columns:
        df["경고"] = [unpaid_warning(w, n) for w, n in zip(df["경고"], unpaid)]
    df["최저가율(%)"] = [round(m / a * 100) if a else None for m, a in zip(df["최저매각가"], df["감정가"])]
    counts = pd.Series(sources, dtype=object).value_counts()
    if not quiet:
        print("  최저매각가 출처: " + " · ".join(f"{k} {v}" for k, v in counts.items()))
    return df


def make_pnu(row):
    """법정동코드(10) + 산여부(1: 일반, 2: 산) + 본번(4) + 부번(4). 지번이 숫자가 아니면 만들지 않는다."""
    dong = row.get("srchHjguRdCd") or ""
    lotno = (row.get("daepyoLotno") or "").strip()
    m = re.fullmatch(r"(산)?\s*(\d+)(?:-(\d+))?", lotno)
    if len(dong) != 10 or not m:
        return ""
    return f"{dong}{'2' if m.group(1) else '1'}{int(m.group(2)):04d}{int(m.group(3) or 0):04d}"


UNPAID_WARN_RE = re.compile(r"\s*🔴 대금미납\d+회")


def unpaid_warning(warning, unpaid):
    """'경고' 에 대금 미납 이력을 붙인다 ('🔴 대금미납2회'). 몇 번 불러도 같은 결과 (court_rights 가 다시 부른다)."""
    base = UNPAID_WARN_RE.sub("", "" if pd.isna(warning) else str(warning)).strip()
    if unpaid:
        return f"🔴 대금미납{int(unpaid)}회" + (" " + base if base else "")
    return base


def warn_label(failed, remark):
    labels = []
    if failed >= FAILED_BID_STRONG_WARN:
        labels.append(f"🔴 유찰{failed}회")
    elif failed >= FAILED_BID_WARN:
        labels.append(f"⚠ 유찰{failed}회")
    if isinstance(remark, str):
        compact = remark.replace(" ", "")
        hits = [k for k in RISK_KEYWORDS if k.replace(" ", "") in compact]
        labels.extend(dict.fromkeys(k.replace(" ", "") for k in hits))
    return " ".join(labels)


def group_items(raw_rows, category):
    """목록 단위 행을 물건(법원+사건+물건번호) 단위로 묶는다."""
    groups = {}
    for r in raw_rows:
        key = (r["boCd"], r["saNo"], r["maemulSer"])
        groups.setdefault(key, {})[r["docid"]] = r     # 지역 조회가 겹쳐도 같은 행은 한 번만

    items = []
    for (bo_cd, sa_no, ser), docs in groups.items():
        parts = list(docs.values())
        buildings = [p for p in parts if p.get("mokGbncd") != MOK_LAND]
        lands = [p for p in parts if p.get("mokGbncd") == MOK_LAND]
        main = buildings[0] if buildings else parts[0]

        # 건물 면적은 pjbBuldList 에 있다. areaList 는 비어 있는 경우가 많다 (서울 주택 기준 약 1/3).
        bld_texts = [p.get("pjbBuldList") or p.get("areaList") for p in buildings]
        bld_area = sum(filter(None, (sum_area(t) for t in bld_texts))) or None
        land_area = sum(filter(None, (sum_area(p.get("areaList")) for p in lands))) or None
        floor, basement = item_floor(main) if len(buildings) == 1 else (None, "")

        appraisal = int(main.get("gamevalAmt") or 0)
        minimum = int(main.get("minmaePrice") or 0)
        failed = int(main.get("yuchalCnt") or 0)
        remark = (main.get("mulBigo") or "").strip()
        sale_dt = (main.get("maeGiil") or "") + (main.get("maeHh1") or "")

        items.append({
            "구분": category["구분"],
            "_scl": main.get("sclsUtilCd"),
            "물건관리번호": f"{main['jiwonNm']} {main['srnSaNo']}-{ser}",
            "물건명": (main.get("printSt") or "").strip(),
            "층": floor,
            "지하여부": basement,
            "용도": SCL_NAMES.get(main.get("sclsUtilCd"), main.get("dspslUsgNm") or ""),
            "시도": main.get("hjguSido", ""),
            "시군구": main.get("hjguSigu", ""),
            "읍면동": main.get("hjguDong", ""),
            "감정가": appraisal,
            "건물면적": bld_area,
            "토지면적": land_area,
            "유찰횟수": failed,
            "경고": warn_label(failed, remark),
            "지분여부": "Y" if "지분" in remark else "N",
            "명도책임": "매수인(인도명령 가능)",
            "입찰시작": sale_dt,
            "입찰마감": sale_dt,       # 기일입찰이라 매각기일 당일 마감
            "배분요구종기": "",         # 목록 응답에는 없다 (사건 상세 조회 필요)
            "상태": "진행" if main.get("mulJinYn") == "Y" else f"상태코드 {main.get('mulStatcd')}",
            "PNU": make_pnu(main),
            # 목록 응답의 좌표 (KATEC, m). 상가가 부동산원 상권 안에 있는지 보는 데 쓴다 (shop_rent.py).
            # 좌표수준이 1 이 아니면 대략의 위치다 (새로 지은 지번 등).
            "좌표X": main.get("xCordi") or "",
            "좌표Y": main.get("yCordi") or "",
            "좌표수준": main.get("cordiLvl") or "",
            "최종수정": "",
            "온비드링크": "",
            # --- 경매 전용 ---
            "출처": "법원경매",
            "법원": main["jiwonNm"],
            "담당계": main.get("jpDeptNm", ""),
            "사건번호": main["srnSaNo"],
            "물건번호": int(ser),
            "최저매각가": minimum,
            "최저가율(%)": round(minimum / appraisal * 100) if appraisal else None,
            "매각기일": main.get("maeGiil", ""),
            "매각장소": main.get("maePlace", ""),
            # 자유 기재란에 임차인 실명이 섞여 온다. 경고는 원문으로 뽑고 저장할 때는 이름을 가린다.
            # 사이트 출력·커밋 전 검사와 같은 함수(name_guard.mask_names_output)를 쓴다.
            "물건비고": mask_names_output(remark),
            # 층별 면적·구조·용도 원문 (상세 페이지 건축물현황). 건물 목록이 여럿이면 빈 줄로 나눈다
            "건물현황": "\n\n".join(mask_names_output(t.strip()) for t in bld_texts if isinstance(t, str) and t.strip()),
        })
    return pd.DataFrame(items)


def build_dataframe(raw_rows, category):
    label = category["구분"]
    print(f"\n[{label}] 필터 적용")
    df = group_items(raw_rows, category)
    if df.empty:
        return df
    print(f"  물건 단위로 묶음: {len(raw_rows)}행 → {len(df)}건")

    if category["scl"]:
        before = len(df)
        df = df[df["_scl"].isin(category["scl"])]
        print(f"  {label} 소분류만: {before} → {len(df)}")

    cap, final_cap = category["max_min_price"], category["final_max_min_price"]
    before = len(df)
    df = df[df["최저매각가"].between(1, cap)]
    print(f"  최저매각가 {cap:,}원 이하 (1차): {before} → {len(df)}")

    # 유찰 0회는 최저가 = 감정가라 목록 가격이 이미 정확하다. 상세 없이 최종 상한으로 바로 거른다.
    before = len(df)
    df = df[(df["유찰횟수"] > 0) | (df["최저매각가"] <= final_cap)]
    print(f"  유찰 0회는 최종 상한 {final_cap:,}원으로: {before} → {len(df)}")

    before = len(df)
    if EXCLUDE_SHARE:
        df = df[df["지분여부"] != "Y"]
        print(f"  지분물건 제외: {before} → {len(df)}")

    df = df.assign(평수=(df["건물면적"] / 3.3058).round(1))
    before = len(df)
    df = df[df["평수"].fillna(0) >= MIN_PY].drop(columns="_scl").copy()
    print(f"  평수 {MIN_PY}평 이상: {before} → {len(df)}")

    if df.empty:
        return df

    # 상세 캐시에 이미 믿을 만한 기일내역이 있고 그 가격이 최종 상한을 넘는 물건은 다시 받지 않는다.
    df = drop_known_over_cap(df, final_cap)

    # 최저매각가는 상세의 기일내역으로 바꾼 뒤(fill_details → apply_schedule) 최종 상한으로 거르고
    # 수익 컬럼을 계산한다. 상세를 못 채우면 목록 값 그대로이고 '최저가출처' 에 그렇게 남는다.
    df["최저가출처"] = SRC_NO_DETAIL
    try:
        df = fill_details(df)
    except Exception as exc:   # 상세는 부가 정보라 실패해도 물건 수집 결과는 저장한다
        print(f"  ! 물건 상세 채우기 실패, 건너뜁니다 ({type(exc).__name__}: {str(exc)[:120]})")

    before = len(df)
    df = df[df["최저매각가"].between(1, final_cap)].copy()
    print(f"  교정 후 최저매각가 {final_cap:,}원 이하 (최종): {before} → {len(df)}")
    if df.empty:
        return df

    # 온비드와 같은 식으로 계산하되, 가정낙찰가는 max(최저매각가 × 1.05, min(감정가 × 70%, 최저매각가 × 1.3)) 로 잡는다
    # (onbid_collect2.assumed_bid_price. 1.3 상한은 2026-12-12 에 넣었다).
    add_rent_columns(df, "감정가", category, min_price_col="최저매각가")
    return df


def drop_known_over_cap(df, final_cap):
    """상세 캐시의 기일내역(apply_schedule 이 믿는 것만)으로 이미 최종 상한을 넘는 물건을 뺀다.

    한 번 받아 상한 밖으로 확인된 물건이 날마다 상세 조회 한도(DETAIL_FETCH_MAX)를 쓰지 않게 한다.
    기일내역이 낡았으면(매각기일·유찰횟수가 바뀜) 빼지 않고 다시 받는다.
    """
    from court_rights import load_detail_cache

    probe = apply_schedule(df.copy(), load_detail_cache(), kst.today(), quiet=True)
    over = (probe["최저가출처"] == SRC_SCHEDULE) & (probe["최저매각가"] > final_cap)
    print(f"  기일내역으로 이미 최종 상한 초과인 물건 제외: {len(df)} → {len(df) - int(over.sum())}")
    return df[~over].copy()


# ---------------------------------------------------------------------------

def main():
    # 시작일이 과거면 검색 결과가 0건이 되므로 한국 날짜를 쓴다 (kst.py 참고).
    start = kst.now().date()
    end = start + timedelta(days=BID_DAYS)
    start_s, end_s = start.strftime("%Y%m%d"), end.strftime("%Y%m%d")
    print(f"매각기일 {start_s} ~ {end_s}")

    session = requests.Session()
    session.headers.update(HEADERS)

    problems = []
    for category in CATEGORIES:
        raw, failed = [], []
        for target in TARGETS:
            try:
                raw.extend(collect_region(session, target, category, start_s, end_s))
            except SiteUnreachable as exc:
                print(f"  ! 사이트 연결 불가, 남은 수집을 중단합니다: {exc}")
                print("::error::법원경매 사이트 연결 불가 — 오늘 경매 수집을 건너뜁니다.")
                sys.exit(1)
            except requests.RequestException as exc:
                print(f"  ! 요청 실패: {exc}")
                failed.append(target["label"])

        print(f"\n[{category['구분']}] 총 {len(raw)}행 수집.")
        # 일부 지역이 빠진 결과를 저장하면 최초발견일 파일에서 빠진 물건이 지워진다. 이 구분은 저장하지 않는다.
        if failed:
            problems.append(f"{category['구분']}: 실패 지역 {', '.join(failed)}")
            continue
        if not raw:
            continue

        df = build_dataframe(raw, category)
        if df.empty:
            save_empty(category, "court")
            continue

        save_output(
            df, category, "court", category["first_seen"],
            ["물건관리번호", "층", "용도", "감정가", "최저매각가", "최저가율(%)", "평수",
             "평당필요월세", "1층환산 평당필요월세", "매각기일", "경고"],
        )

    if problems:
        print(f"::error::법원경매 수집 불완전 — {' / '.join(problems)}. 해당 구분은 저장하지 않았습니다.")
        sys.exit(1)


if __name__ == "__main__":
    main()
