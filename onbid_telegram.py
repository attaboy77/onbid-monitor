"""
경매·공매 수집 결과 텔레그램 알림
=================================

같은 날짜에 만들어진 아래 CSV들을 읽어 상가/주택 섹션별 TOP 5 를 텔레그램으로 보낸다.

    공매(온비드)  data/onbid_{commercial,residential}_detail_YYYY-MM-DD.csv  (onbid_add_metrics.py 까지 끝난 것)
    경매(법원)    data/court_{commercial,residential}_YYYY-MM-DD.csv        (court_collect.py 결과)

날짜는 인자로 주지 않으면 data/ 에 있는 수집 결과 중 가장 최근 날짜를 쓴다. 그 날짜 파일이 없는
출처는 건너뛴다 (며칠 전 파일을 오늘 것처럼 보내지 않기 위해).

섹션별 TOP 5 는 인수위험이 없는 물건만 골라 공매·경매를 합쳐서 줄 세운다.
    - 상가: 1층환산 평당필요월세 낮은 순
    - 주택: 평당필요월세 낮은 순 (주택은 층별계수를 쓰지 않는다)
    - 인수위험: 공매는 '인수위험' 컬럼(선순위임차인 인수), 경매도 court_rights.py 가 채운 '인수위험'
      컬럼이 비어 있지 않으면 제외한다. 그 컬럼이 없는 옛 경매 CSV(권리분석 전)는 물건비고에서 뽑은
      '경고' 중 INHERIT_RISK_WORDS 에 해당하는 단어가 있으면 제외한다.
    - 경매 권리확인이 미검증(명세서 작성 전, 현황조사서만 봄)·미조회(명세서 작성 전이거나 아직 조회 안 함)인 물건은
      TOP 에 넣되 그 라벨을 붙인다.
    - 물건명을 누르면 웹페이지의 물건별 상세 페이지(build_site.py 가 만드는 items/*.html)로 간다.
    - 신규 물건은 🆕, 유찰 3회 이상은 ⚠ 로 표시한다.
    - 계산 보류(면적확인·층 정보 없음 등, hold_reasons)는 TOP 에서 빼고 건수만 적는다.
      웹페이지는 목록 맨 아래 '계산 보류' 구역에 사유와 함께 보인다.

전송 실패(토큰 없음, 네트워크 오류, API 오류 등)는 경고만 남기고 항상 exit 0 으로
끝난다. 알림 때문에 워크플로 전체가 실패하지 않도록 하기 위함이다.

환경변수
--------
    TELEGRAM_TOKEN     봇 토큰 (BotFather 발급)
    TELEGRAM_CHAT_ID   받을 채팅 ID

실행
----
    python onbid_telegram.py                         가장 최근 날짜
    python onbid_telegram.py 2026-10-11              특정 날짜
    python onbid_telegram.py --dry-run               보내지 않고 메시지만 출력
"""

import hashlib
import html
import json
import os
import re
import sys
from urllib.parse import quote
from pathlib import Path

import pandas as pd
import requests

import kst

# Windows 콘솔(cp949)에서도 이모지/한글이 깨지지 않도록 표준출력을 UTF-8로 강제한다.
try:
    sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

# 로컬 실행 시 .env 의 TELEGRAM_* 를 읽는다. 없으면 조용히 넘어간다.
try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).parent / ".env")
except ImportError:
    pass

OUT_DIR = Path(__file__).parent / "data"
TOP_N = 5
TG_MAX_LEN = 4096     # 텔레그램 메시지 최대 길이
FAILED_BID_WARN = 3   # 유찰 이 횟수 이상이면 ⚠
NAME_MAX = 28         # 줄인 물건명 최대 길이

# 섹션: (slug, 제목, 정렬 기준 컬럼, 정렬 기준 표시명)
SECTIONS = [
    ("commercial", "🏢 상가", "1층환산 평당필요월세", "1층환산 평당"),
    ("residential", "🏠 주택", "평당필요월세", "평당"),
]

# 경매 '경고' 중 낙찰자가 떠안을 수 있는 권리. 이 단어가 있으면 TOP 에서 뺀다.
INHERIT_RISK_WORDS = ("선순위", "대항력", "유치권", "법정지상권")

# 법원경매 물건으로 바로 가는 주소는 없다 (2026-10 확인). 물건 상세는 검색 결과를 클릭했을 때
# 화면 안에서만 WebSquare 파라미터로 열리고, 다른 화면에서 넘어올 때도 courtauction.go.kr 의
# localStorage('dtlSrchParam')로 조건을 넘겨서 URL 에는 아무것도 남지 않는다. 그래서 법원·사건번호만
# 넣으면 되는 경매사건검색 화면으로 보내고, 사건번호 숫자를 복사하기 쉽게 따로 보여준다.
COURT_CASE_SEARCH_URL = "https://www.courtauction.go.kr/pgj/index.on?w2xPath=/pgj/ui/pgj100/PGJ159M00.xml"
CASE_NO_RE = re.compile(r"(\d{4})(\D+)(\d+)")

# 카카오맵 주소 검색. 로드뷰로 바로 여는 /link/roadview/위도,경도 는 좌표가 있어야 하는데
# 좌표를 구하려면 카카오 REST API 키가 필요해서, 검색 결과(주소 위치)로 보내고 거기서 로드뷰를 누르게 한다.
KAKAO_MAP_SEARCH_URL = "https://map.kakao.com/link/search/"
# 물건명에서 주소의 끝이 되는 토큰: 지번(산12-3) 또는 도로명 건물번호(18-30).
ADDR_NO_RE = re.compile(r"산?\d+(-\d+)?")
# 그 바로 앞 토큰이 법정동·리(…동, …가, …리) 또는 도로명(…로, …길)이어야 주소로 본다.
ADDR_PREV_RE = re.compile(r"(동|가|리|로|길)$")

# 웹페이지(GitHub Pages)의 물건별 상세 페이지. 파일 이름은 page_id 가 정한다.
DETAIL_PAGE_URL = "https://attaboy77.github.io/onbid-monitor/items/"

STAMP_RE = re.compile(r"(?:onbid|court)_(?:commercial|residential)_(\d{4}-\d{2}-\d{2})\.csv")


def warn(msg):
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::warning::{msg}", flush=True)
    else:
        print(f"! {msg}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------
# 데이터 읽기
# ---------------------------------------------------------------------------

def latest_stamp():
    stamps = [m.group(1) for p in OUT_DIR.glob("*.csv") if (m := STAMP_RE.fullmatch(p.name))]
    return max(stamps) if stamps else None


def read_csv(path):
    if not path.exists():
        return None
    return pd.read_csv(path, encoding="utf-8-sig", dtype={"물건관리번호": str, "PNU": str})


def load_section(slug, stamp):
    """한 섹션의 공매·경매 물건을 합친다. 출처·인수위험·전유평수 컬럼을 맞춘다."""
    frames = []

    onbid = read_csv(OUT_DIR / f"onbid_{slug}_detail_{stamp}.csv")
    if onbid is None:
        if csv_rows(OUT_DIR / f"onbid_{slug}_{stamp}.csv"):   # 목록이 0건이면 상세가 없는 게 정상
            warn(f"onbid_{slug}_detail_{stamp}.csv 가 없어 공매 {slug} 를 건너뜁니다 (상세조회 실패 추정).")
    elif not onbid.empty:
        onbid["출처"] = "공매"
        onbid["_위험"] = onbid.get("인수위험", pd.Series("", index=onbid.index)).fillna("") != ""
        if "전유평수" not in onbid.columns:
            onbid["전유평수"] = onbid["평수"]
        onbid["전유평수"] = onbid["전유평수"].fillna(onbid["평수"])
        onbid["_면적확인"] = area_flags(onbid, slug)     # 중앙값은 출처별 그날 목록에서
        frames.append(onbid)

    court = read_csv(OUT_DIR / f"court_{slug}_{stamp}.csv")
    if court is not None and not court.empty:
        court["출처"] = "경매"
        if "인수위험" in court.columns:
            court["_위험"] = court["인수위험"].fillna("") != ""
        else:   # court_rights.py 이전 CSV
            warns = court["경고"].fillna("")
            court["_위험"] = warns.map(lambda w: any(k in w for k in INHERIT_RISK_WORDS))
        court["전유평수"] = court["평수"]   # 경매 목록의 면적은 집합건물이면 전유면적이다
        court["_면적확인"] = area_flags(court, slug)
        frames.append(court)

    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    # 인수위험을 성격별로 나눈 표시 (risk_flags). _위험 은 둘 중 하나라도 있는 것으로 예전과 같다.
    # 인수위험 컬럼이 없는 옛 경매 CSV 는 위에서 경고 단어로 _위험 을 정했으므로 그 단어로 나눈다.
    source = df["인수위험"] if "인수위험" in df.columns else pd.Series("", index=df.index)
    legacy = df["_위험"] & source.fillna("").eq("")
    warns = df["경고"] if "경고" in df.columns else pd.Series("", index=df.index)
    source = source.where(~legacy, warns.fillna("").map(
        lambda w: "물건비고: " + " ".join(k for k in INHERIT_RISK_WORDS if k in w)))
    flags = source.map(risk_flags)
    df["_위험임차인"] = flags.map(lambda f: f[0]).astype(bool) & df["_위험"].astype(bool)
    df["_위험권리"] = flags.map(lambda f: f[1]).astype(bool) & df["_위험"].astype(bool)
    df["_보류"] = hold_reasons(df, slug)
    return df


# ---- 계산 보류 ----------------------------------------------------------------------
# 순위를 매기면 오해를 부르는 물건은 순위에서 빼고 목록 맨 아래 '계산 보류' 구역에 사유와 함께 보인다.
#   - 면적확인: 평당 감정가가 그날 목록 중앙값의 1/10 미만이고 평수가 100평 초과 (onbid_collect2.area_check_flags, 상가만).
#     매각 대상은 일부인데 면적이 건물 전체로 잡혀 평당필요월세가 터무니없이 낮아진 경우. 층을 고쳐
#     넣어도 가짜 1위가 되므로 순위에 넣지 않는다.
#   - 순위 값 없음: 물건명에 층이 없어 1층환산을 못 하거나(상가) 면적이 없어 평당 값을 못 내는 경우.
#     예전에는 정렬 맨 뒤로 조용히 밀려 순위에서 사라진 것처럼 보였다.
HOLD_AREA = "건물 전체 면적으로 보임 — 매각 대상 면적 확인 필요"
HOLD_NO_FLOOR = "층 정보 없음 — 1층환산 계산 불가"
HOLD_NO_AREA = "면적 정보 없음 — 평당필요월세 계산 불가"


def section_floor_coef(slug):
    from onbid_collect2 import CATEGORIES
    return next((c["floor_coef"] for c in CATEGORIES if c["slug"] == slug), False)


def area_flags(frame, slug):
    """저장된 '면적확인' 컬럼. 그 컬럼이 없는 옛 CSV 는 그 파일(그날 목록)로 다시 계산한다."""
    if not section_floor_coef(slug):
        return pd.Series("", index=frame.index, dtype=object)
    if "면적확인" in frame.columns:
        return frame["면적확인"].fillna("").astype(str)
    from onbid_collect2 import area_check_flags
    return area_check_flags(frame)


def hold_reasons(df, slug):
    """물건마다 계산 보류 사유 (보류가 아니면 '')."""
    rank_col = next(rc for s, _, rc, _ in SECTIONS if s == slug)
    area = df["_면적확인"] if "_면적확인" in df.columns else pd.Series("", index=df.index)

    def reason(i):
        out = []
        if area.get(i) == "Y":
            out.append(HOLD_AREA)
        if is_missing(df.at[i, rank_col]) if rank_col in df.columns else True:
            if is_missing(df.at[i, "평당필요월세"]) if "평당필요월세" in df.columns else True:
                out.append(HOLD_NO_AREA)
            elif rank_col.startswith("1층환산"):
                out.append(HOLD_NO_FLOOR)
        return " · ".join(out)

    return pd.Series([reason(i) for i in df.index], index=df.index, dtype=object)


# ---------------------------------------------------------------------------
# 포맷
# ---------------------------------------------------------------------------

def is_missing(v):
    return v is None or (isinstance(v, float) and pd.isna(v)) or (isinstance(v, str) and not v.strip())


def fmt_price(v):
    """원 → '6.46억' / '9,800만'."""
    if is_missing(v):
        return "-"
    v = float(v)
    if v >= 100_000_000:
        return f"{v / 100_000_000:.2f}".rstrip("0").rstrip(".") + "억"
    return f"{v / 10_000:,.0f}만"


def fmt_man(v):
    """원 → '115만' / '3.5만' (월세처럼 작은 금액)."""
    if is_missing(v):
        return "-"
    man = float(v) / 10_000
    return f"{man:,.0f}만" if man >= 10 else f"{man:.1f}만"


LOT_RE = re.compile(r"산?\d+(-\d+)?")
# 건물명 뒤에 오는 동·층·호·필지 표기에서 끊는다
STOP_RE = re.compile(r"(층|호)$|^외$|필지$|^제\S*동$|^[가-힣A-Za-z]동$|^\d|^지하|^\[")


def short_name(row):
    """'서울특별시 금천구 시흥동 957-1 현진빌라 제1층 제101호' → '금천구 시흥동 현진빌라'."""
    name = str(row.get("물건명") or "")
    sgg = str(row.get("시군구") or "").split()
    sgg = sgg[-1] if sgg else ""
    dong = str(row.get("읍면동") or "").strip()

    building = ""
    m = re.search(r"\(([^)]*)\)\s*$", name)
    if m:
        # 도로명 주소: '... 2층207호 (봉천동,청룡오피스텔)'
        parts = [p.strip() for p in m.group(1).split(",")]
        building = parts[-1] if len(parts) > 1 else ""
    elif dong and dong in name:
        tokens = name.split(dong, 1)[1].split()
        lot, words = "", []
        for i, t in enumerate(tokens):
            if i == 0 and LOT_RE.fullmatch(t):
                lot = t
                continue
            if STOP_RE.search(t):
                break
            words.append(t)
        building = " ".join(words) or lot

    short = " ".join(x for x in (sgg, dong, building) if x) or name
    return short if len(short) <= NAME_MAX else short[: NAME_MAX - 1] + "…"


def fmt_floor(row):
    floor = row.get("층")
    basement = str(row.get("지하여부") or "") == "Y"
    if basement:
        return f"지하{int(floor)}층" if not is_missing(floor) else "지하"
    if is_missing(floor):
        return "층 -"
    return f"{int(floor)}층"


# 출처 값. CSV 에는 court_collect 가 '법원경매' 로 쓰고, load_section 이 읽으면서 '경매' 로 바꾼다.
# 둘 중 어느 단계의 행이 와도 같은 판정이 나오도록 비교는 여기서만 한다.
COURT_SOURCES = ("경매", "법원경매")


def is_court(row):
    return row.get("출처") in COURT_SOURCES


def item_link(row):
    """물건명에 걸 주소. 공매는 온비드 물건 상세, 경매는 경매사건검색 화면."""
    link = row.get("온비드링크")
    if isinstance(link, str) and link.startswith("http"):
        return link
    return COURT_CASE_SEARCH_URL if is_court(row) else ""


def page_id(row, used):
    """상세 페이지 파일 이름. 같은 물건은 날이 바뀌어도 같은 이름이 되도록 출처+물건관리번호로 만든다.

    경매 물건관리번호('서울중앙지방법원 2025타경103509-1')는 한글이 섞여 해시를 쓴다.
    """
    key = f"{row['출처']}|{row.get('물건관리번호') or row.get('물건명')}"
    base = ("court-" if is_court(row) else "onbid-") + hashlib.sha1(key.encode()).hexdigest()[:12]
    pid, n = base, 2
    while pid in used:      # 같은 날 같은 번호가 두 번 나오는 경우 (회차 중복 등)
        pid, n = f"{base}-{n}", n + 1
    used.add(pid)
    return pid


def detail_page_link(row):
    """텔레그램 물건명에 걸 주소: 웹페이지의 물건별 상세 페이지. build_message 가 매긴 _page 를 쓴다."""
    return f"{DETAIL_PAGE_URL}{row['_page']}.html"


def map_address(row):
    """물건명 앞부분에서 지도 검색용 주소를 뽑는다. 못 뽑으면 빈 문자열.

    '서울특별시 금천구 시흥동 169-45 프라우드빌 제3층 제302호' → '서울특별시 금천구 시흥동 169-45'
    '서울특별시 중구 마장로1길 21 지하1층16호 (신당동,광희시장)' → '서울특별시 중구 마장로1길 21'
    """
    tokens = str(row.get("물건명") or "").split()
    for i in range(2, len(tokens)):
        if ADDR_NO_RE.fullmatch(tokens[i]) and ADDR_PREV_RE.search(tokens[i - 1]):
            return " ".join(tokens[: i + 1])
    return ""


def map_link(row):
    addr = map_address(row)
    return KAKAO_MAP_SEARCH_URL + quote(addr) if addr else ""


def court_case(row):
    """경매 사건 표기를 (법원, 연도+사건구분, 사건 일련번호, 물건번호) 로 나눈다.

    경매사건검색 화면은 연도를 드롭다운으로 고르고 일련번호만 입력하므로 번호를 따로 뺀다.
    '2025타경103509' → ('2025타경', '103509'). 형식이 다르면 사건번호 전체를 번호 자리에 둔다.
    """
    sa_no = str(row.get("사건번호") or "").strip()
    m = CASE_NO_RE.fullmatch(sa_no)
    head, no = (m.group(1) + m.group(2), m.group(3)) if m else ("", sa_no)
    # 공매 행과 합치면서 물건번호가 실수형이 되므로 정수로 되돌린다.
    return str(row.get("법원") or "").strip(), head, no, int(row.get("물건번호"))


# court_rights.py 의 권리확인 값 중 TOP 에 라벨로 붙일 것 (court_rights 가 이 모듈을 가져다 쓰므로 문자열로 둔다)
UNVERIFIED_LABELS = ("미검증", "미조회")

# 인수위험 분류. 성격이 달라 따로 보여 준다.
#   임차인: 선순위 임차인의 보증금을 떠안을 수 있음 (금액으로 따질 수 있다)
#   권리:   임차인 외에 매각으로 지워지지 않는 권리·토지 문제 (토지별도등기, 유치권, 법정지상권 등)
#   미확인: 권리 조회 자체가 실패. 어느 쪽인지 모르므로 양쪽 모두에 해당하는 것으로 본다
# 인수위험 컬럼의 문구(court_rights.RISK_LABELS, onbid_add_metrics)와 물건비고에서 뽑은 경고 단어를 나눈다.
TENANT_RISK = {
    "선순위임차인 인수", "주의(선순위임차인 배당요구)", "주의(최선순위 불명)", "주의(임차인 정보 불명)",
    "주의(주거점유자)", "주의(전세권 겸 임차인)", "주의(전입 전 거주 의심)",
    "주의(현황조사 전입)", "선순위", "대항력",
}
RIGHTS_RISK = {
    "인수권리 있음", "법정지상권", "주의(명세서 비고)", "유치권",
    # 아래는 경고(물건비고)에만 나온다. 인수위험 판정에는 들어가지 않지만 권리 쪽 주의 사항이다
    "토지별도등기", "대지권미등기", "대지권없음", "건물만", "토지만", "분묘",
}
UNKNOWN_RISK = "권리 미확인(조회 실패)"


def risk_parts(row):
    """인수위험·경고를 성격별로 나눈다. {'tenant': [...], 'rights': [...], 'other': [...]}

    tenant·rights 중 인수위험 컬럼에서 온 것만 TOP 제외 대상이다 (_위험임차인·_위험권리).
    경고에서만 나온 권리 단어(토지별도등기 등)는 rights 에 넣되 제외하지는 않는다 (예전과 같다).
    """
    parts = {"tenant": [], "rights": [], "other": []}

    def add(kind, text):
        if text and text not in parts[kind]:
            parts[kind].append(text)

    def classify(token):
        if token == UNKNOWN_RISK:
            return "other"
        if token in TENANT_RISK:
            return "tenant"
        if token in RIGHTS_RISK:
            return "rights"
        return "other"

    check = row.get("권리확인")
    if not is_missing(check) and check in UNVERIFIED_LABELS:
        add("other", str(check))
    risk = row.get("인수위험")
    if not is_missing(risk):
        for token in str(risk).split(" / "):
            token = token.strip()
            if token.startswith("물건비고:"):     # 권리분석 전 판정: '물건비고: 유치권 대항력'
                for word in token.split(":", 1)[1].split():
                    add(classify(word), word)
            else:
                add(classify(token), token)
    deposit = row.get("인수보증금")
    if not is_missing(deposit) and float(deposit) > 0:
        add("tenant", f"인수보증금 {fmt_price(deposit)}")
    w = row.get("경고")
    if not is_missing(w):
        for t in str(w).split():
            if "유찰" in t or t in ("⚠", "🔴"):
                continue
            kind = classify(t)
            # 명세서로 판정한 물건은 경고의 선순위·대항력(물건비고 원문 단어)을 인수위험이 대신한다
            if kind == "tenant" and not is_missing(check):
                continue
            add(kind, t)
    return parts


def risk_flags(risk):
    """인수위험 컬럼 값 → (임차인 위험, 권리 위험). 조회 실패는 둘 다."""
    if is_missing(risk):
        return False, False
    tokens = []
    for token in str(risk).split(" / "):
        token = token.strip()
        tokens += token.split(":", 1)[1].split() if token.startswith("물건비고:") else [token]
    if UNKNOWN_RISK in tokens:
        return True, True
    tenant = any(t in TENANT_RISK for t in tokens)
    rights = any(t in RIGHTS_RISK for t in tokens)
    if not tenant and not rights:      # 모르는 문구는 안전한 쪽(제외)으로 권리에 넣는다
        rights = True
    return tenant, rights


def risk_notes(row):
    """권리 메모 한 줄. '임차인: … · 권리: … · 미조회 위반건축물' 처럼 성격별로 나눠 붙인다."""
    p = risk_parts(row)
    notes = []
    if p["tenant"]:
        notes.append("임차인: " + ", ".join(p["tenant"]))
    if p["rights"]:
        notes.append("권리: " + ", ".join(p["rights"]))
    notes += p["other"]
    return " · ".join(notes)


def is_unverified(row):
    return row.get("권리확인") in UNVERIFIED_LABELS


def format_item(rank, row, rank_label, rank_col):
    source = row["출처"]
    new = " 🆕" if str(row.get("신규") or "") == "Y" else ""
    name = html.escape(short_name(row))

    name = f'<a href="{html.escape(detail_page_link(row), quote=True)}">{name}</a>'
    first = f"{rank}. [{source}] {name}{new}"
    kakao = map_link(row)
    if kakao:
        first += f' · <a href="{html.escape(kakao, quote=True)}">🗺 지도</a>'
    lines = [first]

    failed = row.get("유찰횟수")
    failed = 0 if is_missing(failed) else int(failed)
    failed_txt = f"유찰 {failed}회" + (" ⚠" if failed >= FAILED_BID_WARN else "")
    py = row.get("전유평수")
    py_txt = f"전유 {float(py):.1f}평" if not is_missing(py) else "전유 -"
    lines.append(f"   {fmt_floor(row)} · {failed_txt} · {py_txt}")

    prices = [f"감정 {fmt_price(row.get('감정가'))}"]
    if source == "경매":
        prices.append(f"최저 {fmt_price(row.get('최저매각가'))}")
    prices.append(f"필요월세 {fmt_man(row.get('필요월세'))}")
    lines.append("   " + " · ".join(prices))

    tail = f"   {rank_label} {fmt_man(row.get(rank_col))}"
    if source == "경매":
        # 사건 일련번호는 <code> 로 감싸 텔레그램에서 눌러 복사할 수 있게 한다.
        court, head, no, ser = court_case(row)
        tail += f" · {html.escape(court)} {html.escape(head)}<code>{html.escape(no)}</code>-{ser}"
        notes = risk_notes(row)
        if notes:
            tail += f" · {html.escape(notes)}"
    lines.append(tail)
    return "\n".join(lines)


def csv_rows(path):
    """CSV 행 수. 파일이 없으면 None, 읽을 수 없으면 0 으로 본다."""
    if not path.exists():
        return None
    try:
        return len(pd.read_csv(path, encoding="utf-8-sig"))
    except (pd.errors.EmptyDataError, pd.errors.ParserError, UnicodeDecodeError):
        return 0


def onbid_status(stamp):
    """onbid_collect2.py 가 남긴 그날의 수집 상태 (data/onbid_status.json). 그날 것이 아니거나 못 읽으면 {}."""
    try:
        status = json.loads((OUT_DIR / "onbid_status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return status if status.get("날짜") == stamp and "이상" in status else {}


def onbid_empty_reason(stamp):
    """공매 목록이 0건일 때 의심할 까닭. API 가 정상으로 응답했고 필터 결과만 0건이면 ''.

    그날 기록이 없으면 정상이라고 보지 않는다.
    """
    status = onbid_status(stamp)
    if not status:
        return "온비드 API 응답 기록이 없어 원인을 알 수 없음"
    if status["이상"]:
        return "온비드 API 이상: " + ", ".join(status["이상"])
    return ""


def empty_notes(stamp):
    """수집은 정상인데 공매 물건이 없는 지역(온비드에 0건)과 구분(조건을 통과한 것이 0건).

    이상이 아니므로 경고와 따로 한 줄씩 적는다.
    """
    status = onbid_status(stamp)
    regions = {} if status.get("이상") else status.get("지역", {})
    notes = [f"공매 {name.split()[-1]}: 온비드 물건 0건" for name, r in regions.items() if not r["총건수"]]
    notes += [f"공매 {title.split(' ', 1)[-1]}: 조건에 맞는 물건 없음" for slug, title, _, _ in SECTIONS
              if csv_rows(OUT_DIR / f"onbid_{slug}_{stamp}.csv") == 0 and not onbid_empty_reason(stamp)]
    return notes


def collection_issues(stamp):
    """그날 수집이 비었거나 빠진 출처를 사람이 읽을 문장으로 돌려준다. 이상이 없으면 빈 리스트."""
    issues = []
    for slug, title, _, _ in SECTIONS:
        label = title.split(" ", 1)[-1]
        onbid_n = csv_rows(OUT_DIR / f"onbid_{slug}_{stamp}.csv")
        if onbid_n is None:
            issues.append(f"공매 {label}: 수집 파일 없음 (온비드 수집 실패)")
        elif onbid_n == 0:
            if reason := onbid_empty_reason(stamp):
                issues.append(f"공매 {label}: 0건 ({reason})")
        elif not (OUT_DIR / f"onbid_{slug}_detail_{stamp}.csv").exists():
            issues.append(f"공매 {label}: 목록 {onbid_n}건인데 상세 파일 없음 (상세조회·지표 단계 실패)")

        court_n = csv_rows(OUT_DIR / f"court_{slug}_{stamp}.csv")
        if court_n is None:
            issues.append(f"경매 {label}: 수집 파일 없음 (법원경매 수집 실패)")
        elif court_n == 0:
            issues.append(f"경매 {label}: 0건")
    return issues


def build_message(stamp, expected=None):
    """보낼 메시지를 만든다. 수집 이상이 있으면 맨 위에 경고를 붙이고, 물건이 없어도 경고는 보낸다.
    expected 는 오늘 나왔어야 할 날짜(워크플로 실행 시 한국 날짜). 보낼 내용이 전혀 없으면 None."""
    parts = [f"<b>경매·공매 알림 ({html.escape(stamp)})</b>"]
    has_items = False

    issues = []
    if expected and stamp != expected:
        issues.append(f"{expected} 수집 결과 파일이 하나도 없습니다. 아래는 {stamp} 데이터입니다")
    issues += collection_issues(stamp)
    if issues:
        parts.append("\n⚠️ <b>수집 이상</b> — GitHub Actions 로그를 확인하세요")
        parts.extend(f"• {html.escape(msg)}" for msg in issues)
    notes = empty_notes(stamp)
    if notes:
        parts.append("\n" + "\n".join(html.escape(msg) for msg in notes))

    used = set()        # 상가·주택이 같이 쓴다
    for slug, title, rank_col, rank_label in SECTIONS:
        df = load_section(slug, stamp)
        if df.empty:
            continue
        # 상세 페이지 id 는 TOP 을 고르기 전에 전체 행에 매긴다. 번호가 겹치면 나온 순서대로 '-2' 가 붙으므로
        # build_site.build_data 와 같은 순서(상가 → 주택, load_section 의 행 순서)여야 같은 페이지를 가리킨다.
        df["_page"] = [page_id(row, used) for _, row in df.iterrows()]

        counts = df["출처"].value_counts()
        new_n = int((df.get("신규", pd.Series(dtype=str)).fillna("") == "Y").sum())
        held = df["_보류"] != ""
        safe = df[~df["_위험"] & ~held].sort_values(rank_col, na_position="last")
        top = safe.head(TOP_N)
        tenant_n, rights_n = int(df["_위험임차인"].sum()), int(df["_위험권리"].sum())
        both_n = int((df["_위험임차인"] & df["_위험권리"]).sum())

        parts.append(
            f"\n<b>{title} TOP {len(top)}</b> ({rank_label} 필요월세 낮은 순, 인수위험 제외)\n"
            f"공매 {counts.get('공매', 0)} · 경매 {counts.get('경매', 0)} · 신규 {new_n}건\n"
            f"제외: 임차인 인수 {tenant_n}건 · 기타 인수권리 {rights_n}건"
            + (f" (둘 다 {both_n}건)" if both_n else "")
            + (f" · 계산 보류 {int(held.sum())}건 (웹페이지 맨 아래)" if held.any() else "")
        )
        for rank, (_, row) in enumerate(top.iterrows(), 1):
            parts.append(format_item(rank, row, rank_label, rank_col))
            has_items = True
        if any(is_unverified(row) for _, row in top.iterrows()):
            parts.append("   <i>미검증: 매각물건명세서 작성 전이라 현황조사서 전입일만 확인 · "
                         "미조회: 명세서 작성 전이거나 아직 조회 안 함</i>")

    if not has_items and (issues or notes):
        parts.append("\n오늘은 보낼 물건이 없습니다. 웹페이지는 물건이 있는 가장 최근 날짜를 보여 줍니다.")
    return "\n".join(parts) if has_items or issues or notes else None


# ---------------------------------------------------------------------------
# 전송
# ---------------------------------------------------------------------------

TAG_RE = re.compile(r"<[^>]+>")


def visible_len(text):
    """텔레그램이 세는 길이. 한도는 태그를 해석한 뒤의 글자 수라 링크 URL 은 들어가지 않는다."""
    return len(html.unescape(TAG_RE.sub("", text)))


def truncate(text, limit=TG_MAX_LEN):
    """텔레그램 길이 제한을 넘으면 줄 단위로 잘라낸다."""
    if visible_len(text) <= limit:
        return text
    suffix = "\n… (길이 제한으로 생략)"
    # 태그가 중간에 잘려 HTML 파싱 오류가 나지 않도록 완결된 줄 단위로 뒤에서부터 뺀다.
    lines = text.split("\n")
    while lines and visible_len("\n".join(lines) + suffix) > limit:
        lines.pop()
    return "\n".join(lines) + suffix


def send(token, chat_id, text):
    resp = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=30,
    )
    data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
    if not data.get("ok"):
        raise RuntimeError(f"HTTP {resp.status_code} {data.get('description') or resp.text[:200]}")


def main():
    args = [a for a in sys.argv[1:] if a != "--dry-run"]
    dry_run = "--dry-run" in sys.argv[1:]

    stamp = args[0] if args else latest_stamp()
    if not stamp:
        warn("data/ 에 수집 결과 CSV가 없어 텔레그램 알림을 건너뜁니다.")
        return

    # 워크플로에서 돌 때는 오늘(한국 날짜) 파일이 있어야 한다. 수집이 전부 실패하면 latest_stamp() 가
    # 전날을 고르므로, 그대로 보내면 어제 물건이 오늘 알림처럼 나간다.
    expected = None
    if not args and os.environ.get("GITHUB_ACTIONS") == "true":
        expected = kst.today()

    text = build_message(stamp, expected)
    if text is None:
        print(f"{stamp} 에 보낼 물건이 없어 텔레그램 메시지를 보내지 않습니다.")
        return
    text = truncate(text)

    if dry_run:
        print(text)
        return

    token = (os.environ.get("TELEGRAM_TOKEN") or "").strip()
    chat_id = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        warn("TELEGRAM_TOKEN / TELEGRAM_CHAT_ID 가 설정되지 않아 텔레그램 알림을 건너뜁니다.")
        return

    try:
        send(token, chat_id, text)
    except Exception as exc:  # 알림 실패로 워크플로가 깨지지 않도록 모든 예외를 경고로 돌린다
        # 예외 메시지의 URL에 봇 토큰이 들어갈 수 있으므로 가린다.
        warn(f"텔레그램 전송 실패: {str(exc).replace(token, '<TOKEN>')}")
        return

    print(f"텔레그램 메시지를 보냈습니다. ({len(text)}자)")


if __name__ == "__main__":
    main()
