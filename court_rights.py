"""
법원경매 매각물건명세서 권리분석
================================

court_collect.py 가 만든 data/court_{commercial,residential}_YYYY-MM-DD.csv 의 물건마다
매각물건명세서의 점유자 표를 읽어 선순위 임차인을 뽑고, 온비드와 같은 컬럼명으로 인수위험을 판정해
같은 CSV 에 덮어쓴다.

    TOP 20 (onbid_telegram 과 같은 정렬 기준)   날마다 상세 JSON 을 새로 받아 판정한다 (명세서 재작성 반영)
    그 밖의 물건                                 물건 상세 캐시(court_collect.fill_details)의 명세서 요약으로
                                                 판정한다. 점유자 표가 캐시에 없으면 그때만 상세·PDF 를 받는다
                                                 (한 번에 NON_TOP_PDF_MAX 건, 매각기일이 가까운 것부터)
    사이트 접속이나 개별 조회가 실패하면         TOP 20 도 두 캐시(명세서 요약·점유자 표)로 판정한다.
                                                 캐시도 없으면 '권리 미확인(조회 실패)' 로 둔다

호출 구조 (2026-10 Playwright 캡처, 로그인 없이 requests 로 동작)
------------------------------------------------------------------
    courtauction  pgj15B/selectAuctnCsSrchRslt.on          물건 상세 JSON. 명세서 머리 항목
                                                           (최선순위 설정, 인수되는 권리, 지상권, 비고)과
                                                           문서 ID·작성일, 배당요구종기가 들어 있다
    courtauction  pgj15B/insertDspslGdsSpecArtcWdrwInf.on  열람 로그를 남기고 뷰어용 encParam 을 준다
    ecfs          sgvomain/selectDocVwrInf.on              문서 목록
    ecfs          sgvomain/getPdf.on                       StreamDocs 접근 토큰
    pvo           streamdocs/v4/documents/{id}             원본 PDF (Accept: application/octet-stream)
    courtauction  pgj15B/selectCurstExmndc.on              현황조사서 JSON (명세서가 없을 때만)

    - index.on 을 먼저 열어 세션 쿠키를 받고 sc-pgmid 헤더(PGJ15BM01 / SGVO201)를 붙여야 한다.
    - getPdf.on 은 화면이 보내는 키가 하나라도 빠지면 500 이다. 그래서 본문 틀을 그대로 둔다.
    - 상세 응답은 사진 base64 때문에 물건당 1~10MB 다.

개인정보
--------
명세서 PDF·현황조사서에는 임차인 실명이 있다. 이름은 어디에도 남기지 않는다.
    - PDF 는 메모리에서만 읽고 디스크에 쓰지 않는다.
    - 점유자 칸은 '새 점유자가 시작되는 행인지' 판단에만 쓰고 값은 읽지 않는다.
    - 캐시·CSV·출력에는 날짜·금액·판정만 남긴다. 명세서의 자유 기재란(인수되는 권리, 비고)도
      이름이 섞일 수 있어 원문은 저장하지 않고 판정에만 쓴다.

판정 (명세서가 있을 때)
-----------------------
    등기최선순위일자  최선순위 설정의 날짜. '(토지) … (건물) …' 처럼 여럿이면 가장 늦은 날짜를 쓴다
                      (늦을수록 선순위로 잡히는 임차인이 많아지는 보수적인 쪽)
    선순위 임차인     권원이 임차인·임차권자·전세 이고 전입(사업자등록)일자가 등기최선순위일자보다 빠른 점유자.
                      한 점유자가 출처(등기·현황조사·권리신고)별로 여러 행이면 전입은 가장 빠른 값,
                      확정은 가장 늦은 값, 보증금은 가장 큰 값, 배당요구는 가장 빠른 값으로 합친다
    인수보증금        선순위 임차인 보증금 합계. 온비드(onbid_add_metrics.py)와 같은 기준이다.
                      한 임대차가 임차권등기 행과 권리신고 행(임차인·보증기관)으로 따로 적혀 두세 번 나오므로,
                      전입일과 보증금이 모두 같으면 한 번만 센다 (선순위임차인수도 같다). 다가구처럼 여러 세대가
                      든 물건은 점유부분이 같은 세대로 확인될 때만 그렇게 하고, 모르면 따로 센다 (same_lease)
                      아래 '전세권 겸 임차인' 의 보증금도 더한다 (같은 금액이 여러 행이면 한 번만)
    인수위험          아래에 해당하는 것을 ' / ' 로 잇는다. 비어 있으면 명세서상 인수 요인을 못 찾은 것
        선순위임차인 인수              선순위 임차인이 배당요구를 안 했거나 종기 뒤에 했거나,
                                       확정일자가 없거나 최선순위보다 늦어 보증금 잔액이 남을 수 있음
        주의(선순위임차인 배당요구)    선순위 임차인이 종기 안에 배당요구했고 확정일자도 최선순위보다 빠름
                                       (대개 전액 배당되지만 매각가가 낮으면 잔액 인수)
        주의(전세권 겸 임차인)         최선순위가 전세권인데 그 전세권자가 임차인을 겸하는 것으로 의심됨.
                                       전입이 전세권 설정일과 같거나 (그 뒤라도) 보증금이 전입 없는 행(전세권
                                       등기)과 같은 점유자가 있을 때. 전세권이 매각으로 소멸해도 배당받지 못한
                                       보증금은 임차인 지위로 낙찰자에게 대항할 수 있다 (대법원 2010마900)
        주의(전입 전 거주 의심)        확정일자는 최선순위보다 빠른데 전입일은 늦은 임차인이 있음. 전입을 뺐다가 다시
                                       했거나 가족이 먼저 전입했으면 대항력이 더 빠를 수 있어 전입세대확인서로 봐야
                                       한다. 떠안을지 확실하지 않아 보증금은 더하지 않고 '보증금 모름' 으로 둔다
        주의(최선순위 불명)            최선순위 날짜를 못 읽었는데 전입한 임차인이 있음
        인수권리 있음                  '매각으로 소멸되지 아니하는 것' 란이 채워져 있음
        법정지상권                     '매각에 따라 설정된 것으로 보는 지상권' 란이 채워져 있음
        주의(명세서 비고)              비고란에 '인수' 가 있음
        주의(임차인 정보 불명)         권원이 '사무실임차인' 인데 전입(사업자등록)일이나 보증금이 비어 있음
        주의(주거점유자)               권원이 '주거점유자' 인 점유자가 있음 (임차인인지 명세서만으로 알 수 없음)
    권리확인          명세서 / 미검증 / 미조회 / 조회실패

명세서가 아직 없을 때 (권리확인 = 미검증)
    현황조사서의 전입일만 본다. 전입한 임차인이 있으면 (최선순위를 알면 그보다 빠른 전입만)
    인수위험 = '주의(현황조사 전입)'. 인수보증금은 비워 둔다. 현황조사서는 사건 단위라
    다른 물건번호의 임차인도 섞여 있을 수 있다 (보수적인 쪽).

명세서를 아직 못 본 TOP 20 밖 물건 (권리확인 = 미조회)
    명세서가 아직 없거나(매각기일 1주 전까지 작성된다), 상세 캐시가 없거나, 그날 PDF 조회 한도를 넘은 물건.
    조회하려다 실패한 물건은 여기가 아니라 아래 '조회 실패' 다.
    예전처럼 물건비고에서 뽑은 경고에 선순위·대항력·유치권·법정지상권이 있으면 그 단어를 인수위험에 넣는다.

조회 실패 (권리확인 = 조회실패)
    접속·조회가 실패했고 캐시로도 판정할 수 없는 물건. TOP 20 안팎을 가리지 않는다.
    인수위험 = '권리 미확인(조회 실패)'. 온비드의 상세조회 실패와 같이 안전한 물건으로 섞이지 않게 한다
    (텔레그램 TOP 에서 빠지고, 실질매입가는 '보증금 모름' 이 된다).
    예전에는 접속이 안 되면 TOP 20 을 미조회로 덮어써서, 이미 확인한 인수위험·인수보증금이 사라지고
    선순위 임차인이 있는 물건이 가장 싸 보였다 (2026-12-29, 40건).

캐시
----
    data/court_rights_cache.json   {"문서ID:작성일": {"점유자": [...], "v": 파서버전, "used": "YYYY-MM-DD"}}
    같은 문서·작성일·파서버전이면 PDF 를 다시 받지 않는다 (재작성되면 작성일이 바뀐다). 60일 넘게 안 쓴 항목은 지운다.
    data/court_detail_cache.json   {"법원|사건번호|물건번호": {"area", "spec", "sale", "fetched", "used"}}
    물건 상세 JSON 의 요약 (court_collect.fill_details 가 만들고, 여기서 TOP 20 을 새로 받으면 갱신한다).
    spec 은 명세서 머리 항목이다. 자유 기재란(인수되는 권리·지상권·비고·최선순위 설정)은 사이트에 보여 주려고
    원문을 남기되, 저장 전에 name_guard.mask_names_output 으로 이름을 가리고 validate_detail_cache 로 다시 본다.

이름 검사
---------
    CSV·캐시를 쓰기 전에 validate_output / validate_cache 로 판정 컬럼과 캐시가 허용된 값(날짜·금액·
    정해진 판정 문구)만 담고 있는지, name_guard 로 CSV 전체에 이름처럼 보이는 문자열이 없는지 본다.
    하나라도 걸리면 아무것도 쓰지 않고 exit 1 하며, GitHub Actions 에서는 커밋 직전의
    name_guard.py 단계가 이를 이어받아 실행을 실패시킨다.
    상세 캐시도 쓰기 전에 validate_detail_cache 로 본다.

실행
----
    python court_rights.py               가장 최근 날짜의 court CSV
    python court_rights.py 2026-10-20    특정 날짜
"""

import io
import json
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pdfplumber
import requests

import html as html_lib

import court_aee
import kst
from court_collect import HEADERS as COURT_HEADERS, CATEGORIES as COURT_CATEGORIES, apply_schedule, land_right_area
from onbid_collect2 import add_rent_columns
from name_guard import find_names_output, has_hangul, mark_blocked, mask_names_output, report, scan_frame
from onbid_telegram import INHERIT_RISK_WORDS, SECTIONS, warn

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

OUT_DIR = Path(__file__).parent / "data"
CACHE_PATH = OUT_DIR / "court_rights_cache.json"
CACHE_KEEP_DAYS = 60
TOP_N = 20
DETAIL_CACHE_PATH = OUT_DIR / "court_detail_cache.json"
NON_TOP_PDF_MAX = 80      # TOP 밖 물건에 대해 한 번에 새로 받을 명세서 PDF 수 (첫 실행 뒤로는 하루 10~30건)
COURT_NAME_RE = re.compile(r"court_(commercial|residential)_(\d{4}-\d{2}-\d{2})\.csv")

CA = "https://www.courtauction.go.kr/pgj"
ECFS = "https://ecfs.scourt.go.kr/sgvo"
PVO = "https://pvo.scourt.go.kr/streamdocs/v4"
UA = COURT_HEADERS["User-Agent"]

CA_HEADERS = dict(COURT_HEADERS, **{"sc-userid": "NONUSER", "sc-pgmid": "PGJ15BM01"})
ECFS_HEADERS = {
    "User-Agent": UA,
    "Content-Type": "application/json;charset=UTF-8",
    "Referer": ECFS + "/websquare/websquare.html?w2xPath=/sgvo/ui/sgvo200/SGVO201M01.xml",
    "sc-userid": "NONUSER",
    "sc-pgmid": "SGVO201",
}

DOC_VIEWER_PARAM_KEYS = [
    "cortCd", "csNo", "userId", "ticket", "docList", "encUserId", "userNm", "purposeCd", "docWriteNo",
    "rdngAplyTypCd", "rdngAplySeq", "pin", "fileEdmsDocId", "docNm", "comTaskTypCd", "aplyYmd", "pspTkn",
    "pspIp", "pspUrl", "lgnUrl", "mngrUserId",
]
GET_PDF_KEYS = {
    "dma_srchEdms": [
        "ecdocId", "ecdocDtlSeq", "ecdocFileSeq", "dcmevdSeq", "csNo", "rdngLimtFileYn", "extnlUserYn",
        "bubviewerYn", "jobKind", "edmsUsePurpDvsCd", "fileEdmsDocId", "vwrSoltnDocId", "rdngLimtScopDvsCd",
        "pin", "urlDvs", "searDvs", "docNm", "userId", "cortCd", "comTaskTypCd", "ecdocCrtHstDvsCd", "scPgmId",
        "docuStartPageNo", "docuLstPageNo", "docuPageNoYn", "csNoR", "cortCdR", "mngrUserId", "passFlag",
        "scinMode", "orglEcdocFileSeq",
    ],
    "dma_downloadOtpt": [
        "cortCd", "ecdocId", "ecdocDtlSeq", "fileEdmsDocId", "userId", "systmCd", "wmYn", "wmTyp", "wmTxt",
        "wmTxtLog", "wmAlignment", "wmTxtRgst", "wmShowWhenDisplayingYn", "wmShowWhenPrintingYn",
        "ecdocFileCnt", "qrYn", "qrParam", "docIssuNo", "fileNm", "invrcdCrrctExstcYn", "invrcdObjcExstcYn",
        "trnscrCrrctExstcYn", "trnscrObjcExstcYn", "dcmevdYn", "dcmevdSeq", "ecdocCrtHstDvsCd", "extnlUserYn",
        "readYn", "use",
    ],
    "dma_downloadOtptDcmevd": [
        "docuSeojWmText", "docuStartPageNo", "docuLstPageNo", "docuSeojWmTextYn", "docuSeojWmTextColor",
        "docuSeojWmImageYn", "docuSeojWmImageType",
    ],
}

# '2023. 6. 15.' / '2025년11월6일' / '2019.12.21.~'. 공백은 미리 지운다 (줄바꿈으로 날짜가 쪼개진 칸이 있다).
DATE_RE = re.compile(r"(\d{4})[.\-/년](\d{1,2})[.\-/월](\d{1,2})")
AMOUNT_RE = re.compile(r"\d{1,3}(?:,\d{3})+|\d{4,}")
NONE_TEXT_RE = re.compile(r"^(해당사항)?없음\.?$|^해당없음\.?$|^-$")
LESSEE_RE = re.compile(r"임차|전세")

# 점유자 표 머리글 → 쓰는 칸 (공백을 지운 머리글의 앞부분으로 찾는다)
COLUMN_PREFIXES = {
    "occupant": "점유자",
    "part": "점유부분",
    "source": "정보출처",
    "title": "점유의권원",
    "deposit": "보증금",
    "move_in": "전입",
    "fixed": "확정일자",
    "dividend": "배당",
}
TABLE_END_PREFIXES = ("<비고>", "※", "등기된부동산", "매각에따라", "비고란")
# 한 점유자의 행은 정보출처가 이 순서로 나온다. 순서가 되돌아가면 다음 점유자다.
SOURCE_ORDER = ("등기", "현황", "권리")

# 권원이 이렇게 적힌 점유자는 위 판정으로 거를 수 없어 플래그를 단다.
OFFICE_LESSEE_TITLE = "사무실임차인"      # 전입(사업자등록)일·보증금 중 하나라도 비어 있으면
RESIDENT_TITLE = "주거점유자"             # 임차인인지 아닌지 명세서만으로 알 수 없음
FLAG_LESSEE_UNKNOWN = "임차인정보불명"
FLAG_RESIDENT = "주거점유자"
RISK_LESSEE_UNKNOWN = "주의(임차인 정보 불명)"
RISK_RESIDENT = "주의(주거점유자)"
RISK_JEONSE_LESSEE = "주의(전세권 겸 임차인)"
RISK_EARLY_RESIDENT = "주의(전입 전 거주 의심)"

# 캐시 항목의 파서 버전. 파서가 남기는 내용이 바뀌면 올린다 (예전 항목은 PDF 를 다시 받는다).
# '세대' 는 버전을 올리지 않고 더했다. 없으면 '어느 세대인지 모름' 이라 예전 항목도 그대로 쓸 수 있다.
PARSER_VERSION = 2

SPEC = "명세서"
UNVERIFIED = "미검증"
NOT_CHECKED = "미조회"
FAILED = "조회실패"
RISK_FAILED = "권리 미확인(조회 실패)"


# ---------------------------------------------------------------------------
# 값 읽기
# ---------------------------------------------------------------------------

def squash(text):
    return re.sub(r"\s+", "", text or "")


def parse_dates(text):
    """칸 안의 날짜들을 YYYYMMDD 정수 목록으로."""
    found = []
    for y, m, d in DATE_RE.findall(squash(text)):
        try:
            found.append(int(date(int(y), int(m), int(d)).strftime("%Y%m%d")))
        except ValueError:
            continue
    return found


def parse_amount(text):
    """'(1)120,000,000(2)10,000,000' 처럼 여럿이면 더한다 (증액분까지 보수적으로)."""
    amounts = [int(a.replace(",", "")) for a in AMOUNT_RE.findall(squash(text))]
    return sum(amounts) if amounts else None


def has_content(text):
    """'해당사항 없음' 같은 빈 표기가 아니라 실제 내용이 있는지."""
    t = squash(text)
    return bool(t) and not NONE_TEXT_RE.match(t)


def ymd(text):
    """'20260807' 같은 8자리 문자열 → 정수. 없으면 None."""
    digits = squash(str(text or ""))
    return int(digits) if re.fullmatch(r"\d{8}", digits) else None


# ---------------------------------------------------------------------------
# 명세서 PDF → 점유자 목록 (이름 없이)
# ---------------------------------------------------------------------------

def header_ranges(cells):
    """점유자 표 머리글 행이면 {칸 이름: (x0, x1)}, 아니면 None. cells 는 [(bbox, text)]."""
    texts = [(bbox, squash(text)) for bbox, text in cells if bbox is not None]
    if not any(t.startswith("점유자") for _, t in texts) or not any("보증금" in t for _, t in texts):
        return None
    ranges = {}
    for key, prefix in COLUMN_PREFIXES.items():
        for bbox, t in texts:
            if t.startswith(prefix) or (key == "deposit" and prefix in t):
                ranges.setdefault(key, (bbox[0], bbox[2]))
    return ranges if len(ranges) == len(COLUMN_PREFIXES) else None


def table_rows(pdf):
    """모든 페이지의 표 행을 [(bbox, text)] 로. 병합돼 가려진 칸은 bbox 가 None 이다.

    다음 페이지로 이어지는 표는 마지막 행의 아래 테두리가 없어 pdfplumber 가 그 행을 표로 못 잡는다.
    그래서 페이지 마지막 표 아래의 글자들을 한 행으로 묶어 덧붙인다 (글자마다 bbox 를 단다).
    """
    for page in pdf.pages:
        tables = page.find_tables()
        for table in tables:
            for row, texts in zip(table.rows, table.extract()):
                yield list(zip(row.cells, texts))
        if tables:
            x0, _, x1, bottom = tables[-1].bbox
            words = [w for w in page.extract_words()
                     if w["top"] >= bottom - 1 and x0 <= (w["x0"] + w["x1"]) / 2 <= x1]
            if words:
                words.sort(key=lambda w: (round(w["top"]), w["x0"]))
                yield [((w["x0"], w["top"], w["x1"], w["bottom"]), w["text"]) for w in words]


def source_rank(text):
    t = squash(text)
    return next((i for i, prefix in enumerate(SOURCE_ORDER) if t.startswith(prefix)), None)


def unit_no(text):
    """점유부분의 호수 숫자 ('제301호' → '301'). 없으면 빈 문자열."""
    return "".join(re.findall(r"\d+", squash(text)))


def unit_key(text):
    """점유부분 → 같은 세대인지 견줄 열쇠. 어느 세대인지 알 수 없으면 ''.

    '제3층제303호전부'·'303호' → '303', '비01호'·'B01호'·'지하층1호' → '비1', '2층전부'·'2층전체' → '2층'.
    '전부'·'미상'·'2층'·'2층13㎡' 는 어느 세대인지 알 수 없다 (2층에 여러 세대가 있을 수 있다).
    """
    t = squash(text)
    base = "비" if re.search(r"지하|지층|[비Bb]\d", t) else ""
    units = {int(n) for n in re.findall(r"(\d+)호", t)}
    if units:
        return f"{base}{units.pop()}" if len(units) == 1 else ""
    m = re.fullmatch(r"제?(?:지하)?(\d*)층(?:전부|전체)", t)
    return f"{base}{m.group(1)}층" if m else ""


def parse_spec_pdf(pdf_bytes):
    """명세서 PDF 의 점유자 표를 점유자 단위 dict 목록으로. 표를 못 찾으면 None.

    페이지를 넘어간 표는 머리글 없이 이어지고 칸 수도 달라서(첫 페이지 17칸, 다음 페이지 10칸)
    칸 번호가 아니라 머리글 칸의 x 범위로 값을 맞춘다.
    새 점유자의 시작은 셋 중 하나로 본다. 점유자 칸은 '내용이 있는지'만 보고 값은 읽지 않는다.
        - 점유자 칸에 내용이 있다
        - 정보출처 순서(등기→현황조사→권리신고)가 되돌아갔다
        - 점유부분의 호수가 바뀌었다
    페이지 경계에서는 점유자 칸이 빈 칸으로 이어지거나 아예 안 잡혀서 첫 조건만으로는 부족하다.
    """
    ranges, rows = None, []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for cells in table_rows(pdf):
            if ranges is None:
                ranges = header_ranges(cells)
                continue
            first = squash(next((t for b, t in cells if b is not None and t), ""))
            if first.startswith(TABLE_END_PREFIXES):
                break
            row = {}
            for bbox, text in cells:
                if bbox is None:
                    continue
                center = (bbox[0] + bbox[2]) / 2
                key = next((k for k, (x0, x1) in ranges.items() if x0 <= center <= x1), None)
                if key:
                    row[key] = f"{row.get(key, '')} {text or ''}"
            rows.append(row)
    if ranges is None:
        return None

    occupants = []
    prev_rank, prev_unit = None, ""
    for cell in rows:
        rank, unit = source_rank(cell.get("source")), unit_no(cell.get("part"))
        new = (
            not occupants
            or bool(squash(cell.get("occupant")))
            or (rank is not None and prev_rank is not None and rank <= prev_rank)
            or (unit and prev_unit and unit != prev_unit)
        )
        if new:
            occupants.append({"titles": [], "move_in": [], "fixed": [], "deposit": [], "dividend": [], "units": set()})
            prev_unit = ""
        prev_rank = rank if rank is not None else prev_rank
        prev_unit = unit or prev_unit
        occ = occupants[-1]
        occ["titles"].append(squash(cell.get("title")))
        occ["units"] |= {unit_key(cell.get("part"))} - {""}
        occ["move_in"] += parse_dates(cell.get("move_in"))
        fixed = parse_dates(cell.get("fixed"))
        if fixed:
            occ["fixed"].append(fixed[0])
        amount = parse_amount(cell.get("deposit"))
        if amount:
            occ["deposit"].append(amount)
        occ["dividend"] += parse_dates(cell.get("dividend"))

    result, seen_units = [], []
    for occ in occupants:
        values = {
            "전입": min(occ["move_in"]) if occ["move_in"] else None,
            "확정": max(occ["fixed"]) if occ["fixed"] else None,
            "보증금": max(occ["deposit"]) if occ["deposit"] else None,
            "배당요구": min(occ["dividend"]) if occ["dividend"] else None,
        }
        # 세대: 이 명세서 안에서 같은 세대끼리 같은 번호 (호수는 남기지 않는다). 모르면 넣지 않는다
        if len(occ["units"]) == 1:
            unit = next(iter(occ["units"]))
            if unit not in seen_units:
                seen_units.append(unit)
            values["세대"] = seen_units.index(unit) + 1
        # 판정만 할 수 없는 두 경우는 표시(플래그)를 달아 남긴다. 점유자 칸 값은 여전히 읽지 않는다.
        if any(RESIDENT_TITLE in t for t in occ["titles"]):
            result.append({**values, "플래그": FLAG_RESIDENT})
            continue
        if any(OFFICE_LESSEE_TITLE in t for t in occ["titles"]) and not (occ["move_in"] and occ["deposit"]):
            result.append({**values, "플래그": FLAG_LESSEE_UNKNOWN})
            continue
        has_values = occ["move_in"] or occ["deposit"]
        lessee = any(LESSEE_RE.search(t) for t in occ["titles"]) or (not any(occ["titles"]) and has_values)
        if not lessee or not has_values:
            continue        # 소유자·채무자 점유, '조사된 임차내역 없음' 같은 행
        result.append(values)
    return result


# ---------------------------------------------------------------------------
# 판정
# ---------------------------------------------------------------------------

def registered_deposits(occupants):
    """전입 없이 보증금만 있는 행의 금액들. 최선순위가 전세권이면 전세권 등기(또는 전세권자의 신고) 행으로 본다."""
    return {o["보증금"] for o in occupants if not o["전입"] and o["보증금"] and not o.get("플래그")}


def jeonse_lessees(occupants, senior_date, senior_right):
    """최선순위 전세권자가 임차인을 겸하는 것으로 의심되는 점유자 행. 최선순위가 전세권이 아니면 [].

    이름은 읽지 않으므로 같은 사람인지는 날짜와 금액으로만 본다.
        - 전입일이 전세권 설정일과 같다
        - 전입일이 그 뒤지만 보증금이 전입 없는 행(전세권 등기)과 같다
    전입이 설정일보다 빠른 점유자는 이미 선순위 임차인이라 넣지 않는다.
    """
    if senior_date is None or "전세권" not in squash(senior_right):
        return []
    registered = registered_deposits(occupants)
    return [o for o in occupants if o.get("플래그") != FLAG_RESIDENT and o["전입"]
            and (o["전입"] == senior_date or (o["전입"] > senior_date and o["보증금"] in registered))]


def early_residents(occupants, senior_date, senior_right):
    """전입하기 전부터 살았던 것으로 의심되는 임차인 행: 확정일자 < 최선순위 < 전입일.

    전세권 겸 임차인으로 이미 잡힌 행은 그 판정(보증금을 더한다)을 그대로 두고 여기 넣지 않는다.
    """
    if senior_date is None:
        return []
    holders = jeonse_lessees(occupants, senior_date, senior_right)
    return [o for o in occupants if o.get("플래그") != FLAG_RESIDENT and o not in holders
            and o["확정"] and o["전입"] and o["확정"] < senior_date < o["전입"]]


def is_single_unit(row):
    """한 세대만 파는 물건인지 (물건명에 호수가 하나). 단독·다가구나 호수가 없는 물건은 여러 세대로 본다."""
    units = set(re.findall(r"(\d+)\s*호", str(row.get("물건명") or "")))
    return len(units) == 1 and not re.search(r"단독|다가구", str(row.get("용도") or ""))


def same_lease(a, b, single_unit):
    """두 점유자 행이 같은 임대차인지. 이름은 읽지 않으므로 전입일·보증금·세대로만 본다.

    세대를 둘 다 알면 같아야 하고, 모르면 한 세대짜리 물건일 때만 같다고 본다. 보증금을 모르는 행은 합치지 않는다.
    """
    if not a["보증금"] or (a["전입"], a["보증금"]) != (b["전입"], b["보증금"]):
        return False
    if a.get("세대") and b.get("세대"):
        return a["세대"] == b["세대"]
    return single_unit


def judge_spec(occupants, senior_date, deadline, info, senior_right="", single_unit=False):
    """명세서 점유자 목록 + 머리 항목으로 (인수위험, 인수보증금, 선순위임차인수).

    senior_right 는 '최선순위 설정' 란의 글. 전세권인지 볼 때만 쓴다.
    single_unit 은 한 세대만 파는 물건인지 (is_single_unit). 되풀이된 행을 한 번만 셀 때 쓴다.
    인수위험은 되풀이된 행까지 모두 보고 정한다.
    """
    risks = []
    deposit_sum, senior_n = 0, 0
    leases = []
    # 주거점유자는 임차인인지 알 수 없어 선순위 판정에 넣지 않고 아래에서 주의만 단다.
    lessees = [o for o in occupants if o.get("플래그") != FLAG_RESIDENT]
    if senior_date is None:
        if any(o["전입"] for o in lessees):
            risks.append("주의(최선순위 불명)")
    else:
        takeover = caution = False
        for o in lessees:
            if o["전입"] is None or o["전입"] >= senior_date:
                continue
            if not any(same_lease(o, seen, single_unit) for seen in leases):
                leases.append(o)
                senior_n += 1
                deposit_sum += o["보증금"] or 0
            claimed = o["배당요구"] is not None and (deadline is None or o["배당요구"] <= deadline)
            fixed_first = o["확정"] is not None and o["확정"] < senior_date
            if claimed and fixed_first:
                caution = True
            else:
                takeover = True
        if takeover:
            risks.append("선순위임차인 인수")
        elif caution:
            risks.append("주의(선순위임차인 배당요구)")
        holders = jeonse_lessees(occupants, senior_date, senior_right)
        if holders:
            risks.append(RISK_JEONSE_LESSEE)
            # 한 보증금이 전세권 등기·현황조사·권리신고 행에 되풀이되므로 금액이 같으면 한 번만 센다.
            # 의심되는 행에 금액이 없으면 전입 없는 행(전세권 등기)의 금액을 쓴다.
            amounts = {o["보증금"] for o in holders if o["보증금"]} or registered_deposits(lessees)
            counted = {o["보증금"] for o in lessees if o["전입"] and o["전입"] < senior_date}
            deposit_sum += sum(amounts - counted)
        if early_residents(occupants, senior_date, senior_right):
            risks.append(RISK_EARLY_RESIDENT)       # 보증금은 더하지 않는다 (deposit_unknown)

    if any(o.get("플래그") == FLAG_LESSEE_UNKNOWN for o in occupants):
        risks.append(RISK_LESSEE_UNKNOWN)
    if any(o.get("플래그") == FLAG_RESIDENT for o in occupants):
        risks.append(RISK_RESIDENT)
    if has_content(info.get("ndstrcRghCtt")):
        risks.append("인수권리 있음")
    if has_content(info.get("sprfcExstcDts")):
        risks.append("법정지상권")
    if "인수" in squash(info.get("gdsSpcfcRmk")):
        risks.append("주의(명세서 비고)")
    return " / ".join(risks), deposit_sum, senior_n


def judge_survey(survey, senior_date):
    """현황조사서 JSON 의 임차인 전입일만 본다. 이름 칸(intrpsNm)은 읽지 않는다."""
    move_ins = []
    for lessee in (survey or {}).get("dlt_ordTsLserLtn") or []:
        move_ins += parse_dates(lessee.get("mvinDtlCtt"))
    if senior_date is not None:
        move_ins = [d for d in move_ins if d < senior_date]
    return ("주의(현황조사 전입)" if move_ins else ""), len(move_ins)


# ---------------------------------------------------------------------------
# 물건 상세 캐시 (명세서 머리 항목 요약)
# ---------------------------------------------------------------------------

SPEC_TEXT_KEYS = ("최선순위", "인수권리", "지상권", "비고")
SPEC_INT_KEYS = ("작성일", "최선순위일자", "배당요구종기")


def item_key(row):
    """상세 캐시 키 '법원|사건번호|물건번호'. 이름이 들어가지 않는다."""
    return f"{str(row['법원']).strip()}|{str(row['사건번호']).strip()}|{int(row['물건번호'])}"


def sale_of(row):
    """매각기일 'YYYYMMDD' (CSV 에서 숫자로 읽혀도 같은 값)."""
    digits = re.sub(r"\D", "", str(row.get("매각기일") or "").split(".")[0])
    return digits[:8]


def free_text(value):
    """자유 기재란 → 이름을 가린 한 덩어리 글. '해당사항 없음' 같은 빈 표기는 ''."""
    text = str(value or "")
    for _ in range(2):          # '&amp;quot;' 처럼 두 번 이스케이프된 칸이 있다
        text = html_lib.unescape(text)
    text = re.sub(r"[ \t\u3000]+", " ", text).strip()
    return mask_names_output(text) if has_content(text) else ""


def spec_summary(detail):
    """상세 응답 → 명세서 머리 항목. 문서 ID·작성일이 비어 있으면 명세서가 아직 없는 것."""
    info = detail.get("dspslGdsDxdyInfo") or {}
    senior = parse_dates(info.get("tprtyRnkHypthcStngDts"))
    deadlines = [ymd(d.get("dstrtDemnLstprdYmd")) for d in detail.get("dstrtDemnInfo") or []]
    return {
        "문서": str(info.get("dspslGdsSpcfcEcdocId") or ""),
        "작성일": ymd(info.get("gdsSpcfcWrtYmd")),
        "최선순위일자": max(senior) if senior else None,
        "최선순위": free_text(info.get("tprtyRnkHypthcStngDts")),
        "배당요구종기": min(filter(None, deadlines), default=None),
        "인수권리": free_text(info.get("ndstrcRghCtt")),
        "지상권": free_text(info.get("sprfcExstcDts")),
        "비고": free_text(info.get("gdsSpcfcRmk")),
    }


def spec_key(spec):
    """권리분석 캐시 키 '문서ID:작성일'. 명세서가 없으면 None."""
    if spec and spec.get("문서") and spec.get("작성일"):
        return f"{spec['문서']}:{spec['작성일']}"
    return None


# 기일내역 (gdsDspslDxdyLst). 목록 API 의 최저매각가(minmaePrice)는 '직전에 열린 기일의 가격'이라
# 유찰 1회 이상이면 한 회차 뒤처진다. 다음 기일의 진짜 최저가는 상세 응답의 기일내역에만 있다.
# 저감률(20%·30%)로 계산하지 않는다: 변경·연기된 사건이 있어 법원별 패턴 일치율이 78~91% 뿐이다.
# 행 하나: ymd 기일(YYYYMMDD) · hm 시각(HHMM) · kind 기일종류 · rslt 결과코드 (아직 안 열렸으면 None) ·
#          price 그 회차 최저매각가 · amt 매각가(dspslAmt, 매각된 회차만. 없거나 0 이면 None)
# amt 는 '유찰 n회 물건이 최저가의 몇 배에 팔리는가' 를 실측해 가정낙찰가 상한(MIN_PRICE_CAP)을 정하려고 담는다.
#
# 코드 이름은 사이트 화면(PGJ15BM01)이 쓰는 공통코드 조회 /pgj/scframe/lib/sccd/list.on 의 공식 값이다 (2026-12-12 조회).
#   기일종류 PGJ-AUCTN_DXDY_KND_CD : 01 매각기일 · 02 매각결정기일 · 03 대금지급기한 · 04 대금지급및 배당기일 ·
#            05 배당기일 · 06 일부배당 · 07 일부배당 및 상계 · 08 심문기일 · 09 추가배당기일 · 11 개찰기일
#   결과코드 LJH-AUCTN_DXDY_RSLT_CD : 000 매각준비 · 001 매각 · 002 유찰 · 003 최고가매각허가결정 ·
#            004 차순위매각허가결정 · 005 최고가매각불허가결정 · 006 차순위매각불허가결정 · 007 기한변경 ·
#            008 추후지정 · 009 납부 · 010 미납 · 011 기한후납부 · 012 상계허가 · 013 진행 · 014 변경 ·
#            015 배당종결 · 016 배당불가 · 017 최고가매각허가취소결정 · 018 차순위매각허가취소결정
#   캐시에서 실제로 본 흐름: 01/001 매각 → 02/003 매각허가 → 03/010 대금 미납 → 같은 최저가로 다시 01 (재매각).
#   01/001 매각 → 02/005 매각불허가 → 같은 최저가로 다시 01.
DXDY_SALE = "01"        # 매각기일. 02(매각결정기일)·03(대금지급기한)은 입찰 기일이 아니다
DXDY_FAILED = "002"     # 유찰
DXDY_SOLD = "001"       # 매각 (낙찰)
DXDY_UNPAID = "010"     # 미납 — 낙찰자가 입찰보증금을 포기하고 대금을 안 냈다. 물건에 큰 문제가 있다는 신호
DXDY_KIND_NAMES = {
    "01": "매각기일", "02": "매각결정기일", "03": "대금지급기한", "04": "대금지급및 배당기일", "05": "배당기일",
    "06": "일부배당", "07": "일부배당 및 상계", "08": "심문기일", "09": "추가배당기일", "11": "개찰기일",
}
DXDY_RESULT_NAMES = {
    "000": "매각준비", "001": "매각", "002": "유찰", "003": "최고가매각허가결정", "004": "차순위매각허가결정",
    "005": "최고가매각불허가결정", "006": "차순위매각불허가결정", "007": "기한변경", "008": "추후지정",
    "009": "납부", "010": "미납", "011": "기한후납부", "012": "상계허가", "013": "진행", "014": "변경",
    "015": "배당종결", "016": "배당불가", "017": "최고가매각허가취소결정", "018": "차순위매각허가취소결정",
}
DXDY_KEYS = {"ymd", "hm", "kind", "rslt", "price", "amt"}


def _amount(value):
    """금액 칸 → 양의 정수. 없거나 0 이면 None."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value) if value > 0 else None
    text = str(value or "").strip()
    return int(text) if text.isdigit() and int(text) > 0 else None


def schedule_rows(detail):
    """상세 응답 → 기일내역 행 목록 (이름이 들어가는 칸은 담지 않는다)."""
    rows = []
    for d in detail.get("gdsDspslDxdyLst") or []:
        if not isinstance(d, dict):
            continue
        price = d.get("tsLwsDspslPrc")
        rows.append({
            "amt": _amount(d.get("dspslAmt")),
            "ymd": re.sub(r"\D", "", str(d.get("dxdyYmd") or ""))[:8],
            "hm": re.sub(r"\D", "", str(d.get("dxdyHm") or ""))[:4],
            "kind": str(d["auctnDxdyKndCd"]) if d.get("auctnDxdyKndCd") is not None else None,
            "rslt": str(d["auctnDxdyRsltCd"]) if d.get("auctnDxdyRsltCd") not in (None, "") else None,
            "price": int(price) if isinstance(price, (int, float)) or str(price or "").isdigit() else None,
        })
    return rows


def schedule_counts(rows):
    """기일내역 → (낙찰 횟수, 대금 미납 횟수)."""
    rows = rows or []
    return (sum(r.get("rslt") == DXDY_SOLD for r in rows), sum(r.get("rslt") == DXDY_UNPAID for r in rows))


def next_sale(rows):
    """아직 안 열린 매각기일 중 가장 이른 행. 없으면 None.

    대상: kind == '01' 이고 rslt 가 없는 행 (가격이 있는 것만). kind '02' 매각결정기일은 뺀다.
    """
    upcoming = [r for r in rows or [] if r.get("kind") == DXDY_SALE and r.get("rslt") is None
                and r.get("ymd") and r.get("price")]
    return min(upcoming, key=lambda r: (r["ymd"], r.get("hm") or "")) if upcoming else None


def schedule_stale(entry, sale, failed):
    """기일내역 캐시가 목록과 어긋나 다시 받아야 하는지.

    - 기일내역이 아예 없다 (이 기능 전에 받은 항목)
    - 캐시의 예정 매각기일이 목록의 매각기일과 다르다
    - 캐시의 유찰 행 수가 목록의 유찰횟수와 다르다
    """
    rows = (entry or {}).get("dxdy")
    if rows is None:
        return True
    upcoming = next_sale(rows)
    if (upcoming or {}).get("ymd") != sale:
        return True
    if failed is not None and sum(r.get("rslt") == DXDY_FAILED for r in rows) != int(failed):
        return True
    return False


def detail_entry(detail, sale, today):
    return {"area": land_right_area(detail), "spec": spec_summary(detail), "dxdy": schedule_rows(detail),
            "sale": sale, "fetched": today, "used": today}


def detail_due(entry, sale, today, failed=None):
    """상세를 (다시) 받아야 하는지. 명세서가 이미 있는 항목은 다시 받지 않는다 (TOP 20 은 따로 날마다 받는다).

    명세서는 매각기일 1주 전까지 작성되므로, 아직 없는 항목은 3일마다, 기일 1주 안쪽이면 날마다 다시 본다.
    failed(목록의 유찰횟수)를 주면 기일내역이 낡았을 때도 다시 받는다 (schedule_stale). 오늘 이미 받은
    항목은 어긋나도 다시 받지 않는다 (사이트가 아직 안 고쳐진 것이므로 다음 날 다시 본다).
    단, 기일내역이 아예 없는 항목(이 기능 전에 받은 것)은 오늘 받았어도 다시 받는다.
    """
    if not entry or entry.get("sale") != sale:
        return True
    if failed is not None and entry.get("dxdy") is None:
        return True         # 기일내역이 생기기 전에 받은 항목은 오늘 받았어도 다시 받는다
    if failed is not None and (entry.get("fetched") or "") < today and schedule_stale(entry, sale, failed):
        return True
    if spec_key(entry.get("spec")):
        return False
    fetched = entry.get("fetched") or ""
    if fetched >= today:
        return False
    try:
        days_left = (datetime.strptime(sale, "%Y%m%d") - datetime.strptime(today, "%Y-%m-%d")).days
        age = (datetime.strptime(today, "%Y-%m-%d") - datetime.strptime(fetched, "%Y-%m-%d")).days
    except ValueError:
        return True
    return days_left <= 7 or age >= 3


def load_detail_cache():
    try:
        return json.loads(DETAIL_CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


DETAIL_KEY_RE = re.compile(r"[가-힣 ]{2,40}\|\d{4}[가-힣]{1,4}\d+\|\d+")


def validate_detail_cache(cache):
    """상세 캐시가 정해진 키·형식만 담고, 자유 기재란에 이름 의심 문자열이 없는지."""
    problems = []
    if not isinstance(cache, dict):
        return ["최상위가 객체가 아님"]
    for n, (key, entry) in enumerate(cache.items()):
        where = f"항목 {n}"
        if not DETAIL_KEY_RE.fullmatch(key) or find_names_output(key):
            problems.append(f"{where}: 키 형식이 다름")
        if not isinstance(entry, dict) or set(entry) - {"area", "spec", "dxdy", "sale", "fetched", "used"}:
            problems.append(f"{where}: 허용되지 않은 키")
            continue
        dxdy = entry.get("dxdy")
        if dxdy is not None:
            if not isinstance(dxdy, list) or any(not isinstance(r, dict) or set(r) - DXDY_KEYS for r in dxdy):
                problems.append(f"{where}: dxdy 형식이 다름")
            else:
                for r in dxdy:
                    if not (re.fullmatch(r"\d{8}|", str(r.get("ymd", ""))) and re.fullmatch(r"\d{4}|", str(r.get("hm", "")))
                            and all(r.get(k) is None or re.fullmatch(r"\d{1,4}", str(r[k])) for k in ("kind", "rslt"))
                            and all(r.get(k) is None or isinstance(r[k], int) for k in ("price", "amt"))):
                        problems.append(f"{where}: dxdy 값 형식이 다름")
                        break
        if entry.get("area") is not None and not isinstance(entry["area"], (int, float)):
            problems.append(f"{where}: area 가 숫자가 아님")
        for k in ("fetched", "used"):
            if k in entry and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(entry[k])):
                problems.append(f"{where}: {k} 형식이 다름")
        if "sale" in entry and not re.fullmatch(r"\d{8}|", str(entry["sale"])):
            problems.append(f"{where}: sale 형식이 다름")
        spec = entry.get("spec")
        if spec is None:
            continue
        if not isinstance(spec, dict) or set(spec) - {"문서", *SPEC_INT_KEYS, *SPEC_TEXT_KEYS}:
            problems.append(f"{where}: spec 에 허용되지 않은 키")
            continue
        if not re.fullmatch(r"[0-9A-Fa-f]*", str(spec.get("문서", ""))):
            problems.append(f"{where}: 문서 ID 형식이 다름")
        if any(spec.get(k) is not None and not isinstance(spec[k], int) for k in SPEC_INT_KEYS):
            problems.append(f"{where}: spec 날짜가 숫자가 아님")
        for k in SPEC_TEXT_KEYS:
            value = spec.get(k, "")
            if not isinstance(value, str):
                problems.append(f"{where}: spec '{k}' 가 글이 아님")
            elif find_names_output(value):
                problems.append(f"{where}: spec '{k}' 에 이름 의심 문자열 ({len(find_names_output(value))}개)")
    return problems


def detail_cache_text(cache):
    """저장할 글. 자유 기재란은 받을 때(free_text) 가렸지만 저장 직전에 한 번 더 가린다.

    가림 규칙을 넓힌 뒤에도 예전에 받아 둔 글이 옛 규칙으로 가려진 채 남지 않게 한다.
    """
    for entry in cache.values():
        spec = entry.get("spec") if isinstance(entry, dict) else None
        if isinstance(spec, dict):
            spec.update({k: mask_names_output(spec[k]) for k in SPEC_TEXT_KEYS if k in spec})
    return json.dumps(cache, ensure_ascii=False, indent=1, sort_keys=True)


# ---------------------------------------------------------------------------
# 조회
# ---------------------------------------------------------------------------

class CourtClient:
    RETRIES = 3

    def __init__(self):
        self.s = requests.Session()
        self.request("GET", f"{CA}/index.on?w2xPath=/pgj/ui/pgj100/PGJ151F00.xml", headers={"User-Agent": UA})
        lst = self.ca_post("pgj002/selectCortOfcLst.on", {"cortExecrOfcDvsCd": "00079B"}, "")
        self.court_codes = {c["name"]: c["code"] for c in lst["cortOfcLst"]}
        self.court_names = {code: name for name, code in self.court_codes.items()}
        # 감정평가요항표 캐시 (court_aee). 부르는 쪽이 court_aee.load() 로 넣어 두면 상세를 받을 때마다 채운다.
        self.aee = None
        try:        # photos.maintain 이 접속 없이 CSV 의 법원 이름을 사진 디렉터리로 바꾸는 데 쓴다
            import photos
            photos.remember_court_codes(self.court_codes)
        except Exception:
            pass

    def request(self, method, url, **kwargs):
        """서버가 연속 요청 중 연결을 끊는 일이 잦아서 연결 오류만 몇 번 다시 시도한다."""
        for attempt in range(1, self.RETRIES + 1):
            try:
                r = self.s.request(method, url, timeout=90, **kwargs)
                r.raise_for_status()
                return r
            except (requests.ConnectionError, requests.Timeout):
                if attempt == self.RETRIES:
                    raise
                time.sleep(3 * attempt)

    def ca_post(self, path, body, submission):
        r = self.request("POST", f"{CA}/{path}", json=body, headers=dict(CA_HEADERS, submissionid=submission))
        data = r.json().get("data")
        if data is None:
            raise RuntimeError(f"{path} 응답에 data 가 없음")
        return data

    def detail(self, code, case_no, item_no):
        result = self.ca_post("pgj15B/selectAuctnCsSrchRslt.on", {"dma_srchGdsDtlSrch": {
            "csNo": case_no, "cortOfcCd": code, "dspslGdsSeq": str(item_no), "pgmId": "PGJ151F01", "srchInfo": {},
        }}, "mf_wfm_mainFrame_sbm_selectGdsDtlSrchDtlInfo")["dma_result"]
        # 같은 응답의 csPicLst(사진)를 사진 캐시에 남긴다. 추가 호출은 없고, 실패해도 상세 조회는 그대로 쓴다.
        try:
            import photos
            photos.save_court_photos(code, case_no, result)
        except Exception as exc:
            print(f"    ! 사진 저장 실패 {case_no} ({type(exc).__name__})")
        # 같은 응답의 aeeWevlMnpntLst(감정평가요항표, 사건 단위)를 이름을 가려 담는다. 추가 호출은 없다.
        if self.aee is not None and code in self.court_names:
            try:
                court_aee.remember(self.aee, self.court_names[code], case_no, result, kst.today())
            except Exception as exc:
                print(f"    ! 감정평가요항표 저장 실패 {case_no} ({type(exc).__name__})")
        return result

    def survey(self, code, case_no):
        return self.ca_post("pgj15B/selectCurstExmndc.on", {"dma_srchCurstExmn": {
            "cortOfcCd": code, "csNo": case_no, "auctnInfOriginDvsCd": "2", "ordTsCnt": "",
        }}, "mf_wfm_mainFrame_sbm_selectCurstExmndc")

    def spec_pdf(self, code, item_no, info):
        """명세서 원본 PDF 바이트. 디스크에 쓰지 않는다."""
        spec = self.ca_post("pgj15B/insertDspslGdsSpecArtcWdrwInf.on", {"dma_dspslGdsSpecLog": {
            "cortOfcCd": code, "csNo": info["csNo"], "dspslGdsSeq": int(item_no), "orvParam": info["orvParam"],
            "dspslGdsSpcfcEcdocId": info["dspslGdsSpcfcEcdocId"], "cortAuctnMbrsId": "NONUSER", "docFlag": "1",
            "dspslDxdyPbancEcdocId": "",
        }}, "mf_wfm_mainFrame_sbm_insertDspslGdsSpecLogInfo")["dma_dspslSpcfcInfo"]

        parm = dict.fromkeys(DOC_VIEWER_PARAM_KEYS, "")
        r = self.request("POST", f"{ECFS}/sgvomain/selectDocVwrInf.on",
                         json={"dma_parm": {**parm, "encParam": spec["encParam"], "sidParam": "NA"}},
                         headers=dict(ECFS_HEADERS, submissionid="mf_sbm_docVwr"))
        docs = r.json()["data"]["dlt_rcrd"]
        rec = next((d for d in docs if d["ecdocId"] == info["dspslGdsSpcfcEcdocId"]), docs[0])

        body = {k: dict.fromkeys(keys, "") for k, keys in GET_PDF_KEYS.items()}
        body["dma_srchEdms"].update(
            ecdocId=rec["ecdocId"], ecdocDtlSeq=rec["ecdocDtlSeq"], csNo=info["csNo"], extnlUserYn="Y",
            bubviewerYn="N", jobKind="JH", rdngLimtScopDvsCd=rec["rdngLimtScopDvsCd"], docNm=rec["docNm"],
            userId="NONUSER", cortCd=code[1:],
        )
        body["dma_header"] = {"SC-Userid": "NONUSER", "SC-Pgmid": "SGVO201", "SC-Token": "NA", "LifeSpan": "", "SID": ""}
        body["dma_downloadOtpt"].update(systmCd="SGV", wmYn="Y", wmTyp="0", dcmevdYn="N", readYn="Y")
        r = self.request("POST", f"{ECFS}/sgvomain/getPdf.on", json=body,
                         headers=dict(ECFS_HEADERS, submissionid=f"mf_tac_pdf_contents_1_1_{rec['ecdocId']}_body_sbm_pdf"))
        pdf = r.json()["data"]

        r = self.request("GET", f"{PVO}/documents/{pdf['streamdocsId']}", headers={
            "User-Agent": UA, "Accept": "application/octet-stream",
            "Authorization": f"Access-Token {pdf['accessToken']}",
            "Referer": "https://pvo.scourt.go.kr/streamdocs/view/sd",
        })
        if not r.content.startswith(b"%PDF-"):
            raise RuntimeError("PDF 가 아닌 응답")
        return r.content


# ---------------------------------------------------------------------------
# 물건 하나
# ---------------------------------------------------------------------------

def spec_columns(spec):
    """명세서 요약 → CSV 에 쓰는 날짜 컬럼."""
    deadline = spec.get("배당요구종기")
    return {
        "등기최선순위일자": spec.get("최선순위일자"),
        "배분요구종기": f"{deadline // 10000}/{deadline // 100 % 100:02d}/{deadline % 100:02d}" if deadline else "",
        "명세서작성일": spec.get("작성일"),
    }


def has_occupants(cache, spec):
    key = spec_key(spec)
    return bool(key) and cache.get(key, {}).get("v") == PARSER_VERSION


def judge_cached(row, spec, cache, stamp):
    """명세서 요약 + 캐시에 있는 점유자 표로 판정 (조회 없음). row 는 CSV 의 물건 행."""
    entry = cache[spec_key(spec)]
    entry["used"] = stamp
    info = {"ndstrcRghCtt": spec["인수권리"], "sprfcExstcDts": spec["지상권"], "gdsSpcfcRmk": spec["비고"]}
    risk, deposit, n = judge_spec(entry["점유자"], spec.get("최선순위일자"), spec.get("배당요구종기"), info,
                                  spec.get("최선순위"), is_single_unit(row))
    return {**spec_columns(spec), "권리확인": SPEC, "인수위험": risk, "인수보증금": deposit, "선순위임차인수": n}


def judge_offline(row, cache, stamp, details):
    """접속·조회가 실패한 물건: 저장된 명세서 요약·점유자 표로 판정한다. 캐시가 없으면 조회실패.

    조회 도중 상세까지는 받아 명세서가 재작성된 것을 알았는데 PDF 를 못 읽었으면, 옛 명세서로 판정하지
    않고 조회실패로 둔다 (details 는 이미 새 명세서를 가리키고 점유자 표가 없다).
    """
    spec = (details.get(item_key(row)) or {}).get("spec")
    if has_occupants(cache, spec):
        return judge_cached(row, spec, cache, stamp)
    return {"권리확인": FAILED, "인수위험": RISK_FAILED}


def check_item(client, row, cache, stamp, details):
    """물건 하나의 판정 컬럼 dict. 상세를 새로 받아 상세 캐시(details)도 갱신한다."""
    code = client.court_codes.get(str(row["법원"]).strip())
    if not code:
        raise RuntimeError("법원 코드를 찾지 못함")
    case_no, item_no = str(row["사건번호"]), int(row["물건번호"])
    detail = client.detail(code, case_no, item_no)
    info = detail["dspslGdsDxdyInfo"]
    entry = detail_entry(detail, sale_of(row), stamp)
    details[item_key(row)] = entry
    spec = entry["spec"]

    if not spec_key(spec):
        risk, n = judge_survey(client.survey(code, case_no), spec["최선순위일자"])
        return {**spec_columns(spec), "권리확인": UNVERIFIED, "인수위험": risk, "인수보증금": None,
                "선순위임차인수": n}

    if not has_occupants(cache, spec):
        occupants = parse_spec_pdf(client.spec_pdf(code, item_no, info))
        if occupants is None:
            raise RuntimeError("명세서에서 점유자 표를 찾지 못함")
        cache[spec_key(spec)] = {"점유자": occupants, "v": PARSER_VERSION}
        time.sleep(0.5)
    return judge_cached(row, spec, cache, stamp)


# ---------------------------------------------------------------------------

def load_cache():
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def prune_cache(cache, stamp):
    cutoff = (datetime.strptime(stamp, "%Y-%m-%d") - timedelta(days=CACHE_KEEP_DAYS)).strftime("%Y-%m-%d")
    return {k: v for k, v in cache.items() if v.get("used", "") >= cutoff}


def cache_text(cache):
    return json.dumps(cache, ensure_ascii=False, indent=1, sort_keys=True)


# ---------------------------------------------------------------------------
# 이름 검사 (쓰기 전). name_guard.py 도 커밋 직전에 같은 함수로 디스크 파일을 다시 본다.
# 문제 문자열에는 위치만 넣고 값은 넣지 않는다 (Actions 로그에 남는다).
# ---------------------------------------------------------------------------

RISK_LABELS = {
    "선순위임차인 인수", "주의(선순위임차인 배당요구)", "주의(최선순위 불명)", "인수권리 있음", "법정지상권",
    "주의(명세서 비고)", RISK_LESSEE_UNKNOWN, RISK_RESIDENT, RISK_JEONSE_LESSEE, RISK_EARLY_RESIDENT,
    "주의(현황조사 전입)", RISK_FAILED,
}
LEGACY_RISK_RE = re.compile(r"물건비고: (?:" + "|".join(INHERIT_RISK_WORDS) + r")(?: (?:"
                            + "|".join(INHERIT_RISK_WORDS) + r"))*")
NUMBER_RE = re.compile(r"\d+(?:\.0)?")
OUTPUT_FORMATS = {
    "인수보증금": NUMBER_RE,
    "선순위임차인수": NUMBER_RE,
    "등기최선순위일자": NUMBER_RE,
    "명세서작성일": NUMBER_RE,
    "배분요구종기": re.compile(r"\d{4}/\d{2}/\d{2}"),
}
OCCUPANT_KEYS = {"전입", "확정", "보증금", "배당요구", "세대"}
FLAGS = {FLAG_LESSEE_UNKNOWN, FLAG_RESIDENT}


def validate_output(df):
    """판정 컬럼이 허용된 값만 담고 있는지. df 는 dtype=str, 빈 칸은 '' 로 읽은 것."""
    problems = []
    for idx, row in df.iterrows():
        if row["권리확인"] not in (SPEC, UNVERIFIED, NOT_CHECKED, FAILED):
            problems.append(f"행 {idx} '권리확인': 허용되지 않은 값 ({len(row['권리확인'])}글자)")
        risk = row["인수위험"]
        bad = [p for p in risk.split(" / ") if p not in RISK_LABELS and not LEGACY_RISK_RE.fullmatch(p)] if risk else []
        if bad:
            problems.append(f"행 {idx} '인수위험': 허용되지 않은 문구 {len(bad)}개")
        for col, pattern in OUTPUT_FORMATS.items():
            value = row.get(col, "")
            if value and not pattern.fullmatch(value):
                problems.append(f"행 {idx} '{col}': 형식이 다른 값 ({len(value)}글자)")
    return problems


def validate_cache(cache):
    """캐시가 날짜·금액·정해진 플래그만 담고 있는지."""
    problems = []
    if not isinstance(cache, dict):
        return ["최상위가 객체가 아님"]
    for n, (key, entry) in enumerate(cache.items()):
        where = f"항목 {n}"
        if has_hangul(key) or len(key) > 100:
            problems.append(f"{where}: 키 형식이 다름")
        if not isinstance(entry, dict) or set(entry) - {"점유자", "v", "used"}:
            problems.append(f"{where}: 허용되지 않은 키")
            continue
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(entry.get("used", ""))):
            problems.append(f"{where}: used 형식이 다름")
        for occ in entry.get("점유자") or []:
            if not isinstance(occ, dict) or set(occ) - OCCUPANT_KEYS - {"플래그"}:
                problems.append(f"{where}: 점유자에 허용되지 않은 키")
                continue
            if any(occ.get(k) is not None and not isinstance(occ[k], int) for k in OCCUPANT_KEYS):
                problems.append(f"{where}: 점유자 값이 숫자가 아님")
            if "플래그" in occ and occ["플래그"] not in FLAGS:
                problems.append(f"{where}: 허용되지 않은 플래그")
    return problems


def check_before_write(frames, cache, details):
    """쓰려는 CSV(전체 칸)와 캐시 두 개를 검사. 문제 목록."""
    problems = [f"{DETAIL_CACHE_PATH.name} {p}" for p in validate_detail_cache(json.loads(detail_cache_text(details)))]
    for path, df in frames:
        on_disk = pd.read_csv(io.StringIO(df.to_csv(index=False)), dtype=str, keep_default_na=False)
        problems += [f"{where}: 이름 의심 문자열 ({n}글자)" for where, n in scan_frame(on_disk, path.name)]
        problems += [f"{path.name} {p}" for p in validate_output(on_disk)]
    problems += [f"{CACHE_PATH.name} {p}" for p in validate_cache(json.loads(cache_text(cache)))]
    return problems


def latest_stamp():
    stamps = [m.group(2) for p in OUT_DIR.glob("court_*.csv") if (m := COURT_NAME_RE.fullmatch(p.name))]
    return max(stamps) if stamps else None


def legacy_risk(warning):
    """TOP 밖 물건: 물건비고에서 뽑은 경고의 권리 단어 (예전 판정과 같다)."""
    words = [w for w in INHERIT_RISK_WORDS if w in str(warning or "")]
    return "물건비고: " + " ".join(words) if words else ""


# 실질매입가 = 가정낙찰가 + 인수보증금. 대항력 있는 선순위 임차인의 보증금은 낙찰자가 떠안는 돈이다.
# 필요월세·순위에는 넣지 않고 표에 보여주기만 한다. 보증금을 모르는 물건(인수위험이 있거나 선순위 임차인이
# 있는데 인수보증금이 0·빈칸)은 0 을 금액으로 쓰면 가장 싸 보이므로 숫자 대신 DEPOSIT_UNKNOWN 을 쓴다.
DEPOSIT_UNKNOWN = "보증금 모름"
# 경고 문구 둘. 목록 표의 셀에는 넣지 않고 '경고' 칸·상세페이지·텔레그램에만 보인다 (build_site.LIST_HIDDEN_WARNINGS)
#   감정가초과매입(N배): 인수보증금을 알고(> 0) 실질매입가가 감정가를 넘을 때. 유찰 0회 물건이 공식의
#                       5% 가산(최저가 × 1.05)만으로 1 을 넘는 것은 위험이 아니라 헛경고라 뺀다.
#   인수보증금미상     : 보증금을 모르는 물건. 얼마를 떠안을지 모르므로 더 위험하다.
OVER_APPRAISAL_WARN = "감정가초과매입"
DEPOSIT_UNKNOWN_WARN = "인수보증금미상"
DEPOSIT_WARN_RE = re.compile(r"\s*🔴 (?:감정가초과매입\([\d.]+배\)|인수보증금미상)")


def deposit_unknown(row):
    """보증금을 모르는 물건인지: (인수위험 있음 또는 선순위임차인수 ≥ 1) 이고 인수보증금이 0 또는 빈칸.

    '전입 전 거주 의심' 이 있으면 다른 임차인의 인수보증금이 있어도 모르는 것으로 본다 (그 금액이 전부가 아닐 수 있다).
    """
    risk = str(row.get("인수위험") if not pd.isna(row.get("인수위험")) else "").strip()
    if RISK_EARLY_RESIDENT in risk:
        return True
    seniors = pd.to_numeric(row.get("선순위임차인수"), errors="coerce")
    deposit = pd.to_numeric(row.get("인수보증금"), errors="coerce")
    has_tenant_risk = bool(risk) or (not pd.isna(seniors) and seniors >= 1)
    return has_tenant_risk and (pd.isna(deposit) or deposit <= 0)


def add_deposit_columns(df):
    """'실질매입가'·'감정가대비' 를 붙이고 '경고' 앞에 문구를 단다. 몇 번 불러도 결과가 같다.

    - 보증금을 모르면 두 칸 모두 '보증금 모름' (숫자를 넣지 않는다) + '🔴 인수보증금미상'
    - 인수보증금 > 0 이고 감정가대비 > 1 이면 '🔴 감정가초과매입(N배)'
    """
    real, ratio, warns = [], [], []
    for _, row in df.iterrows():
        base = DEPOSIT_WARN_RE.sub("", "" if pd.isna(row.get("경고")) else str(row.get("경고"))).strip()
        bid = pd.to_numeric(row.get("가정낙찰가"), errors="coerce")
        appraisal = pd.to_numeric(row.get("감정가"), errors="coerce")
        if deposit_unknown(row):
            real.append(DEPOSIT_UNKNOWN)
            ratio.append(DEPOSIT_UNKNOWN)
            warns.append(f"🔴 {DEPOSIT_UNKNOWN_WARN}" + (" " + base if base else ""))
            continue
        if pd.isna(bid):
            real.append(None)
            ratio.append(None)
            warns.append(base)
            continue
        deposit = pd.to_numeric(row.get("인수보증금"), errors="coerce")
        total = int(bid) + (0 if pd.isna(deposit) else int(deposit))
        r = round(total / appraisal, 2) if not pd.isna(appraisal) and appraisal > 0 else None
        real.append(total)
        ratio.append(r)
        over = r is not None and r > 1 and not pd.isna(deposit) and deposit > 0
        warns.append(f"🔴 {OVER_APPRAISAL_WARN}({r:.2f}배)" + (" " + base if base else "") if over else base)
    df["실질매입가"] = pd.Series(real, index=df.index, dtype=object)
    df["감정가대비"] = pd.Series(ratio, index=df.index, dtype=object)
    if "경고" in df.columns:
        df["경고"] = warns
    return df


def category_of(path):
    """CSV 이름 court_{slug}_YYYY-MM-DD.csv → court_collect 의 구분 설정 (취득세율·층별계수). 모르면 오류."""
    m = re.fullmatch(r"court_([a-z]+)_\d{4}-\d{2}-\d{2}\.csv", Path(path).name)
    found = [c for c in COURT_CATEGORIES if m and c["slug"] == m.group(1)]
    if not found:
        raise ValueError(f"구분을 알 수 없는 CSV: {Path(path).name}")
    return found[0]


def reprice(df, details, stamp, category):
    """상세 캐시의 기일내역으로 최저매각가 등을 다시 적용하고 수익 컬럼을 그 가격으로 다시 계산한다.

    court_collect 와 같은 함수(apply_schedule, add_rent_columns)를 쓴다. 몇 번 불러도 결과가 같다.
    """
    apply_schedule(df, details, stamp)
    add_rent_columns(df, "감정가", category, min_price_col="최저매각가")
    return df


def process(path, client, cache, details, stamp, rank_col, budget):
    """판정 컬럼을 붙인 DataFrame. 쓰지는 않는다 (main 에서 검사 뒤에 쓴다).

    budget: {"pdf": 남은 건수}. TOP 밖 물건이 새 명세서 PDF 를 받을 때마다 줄인다 (두 CSV 가 같이 쓴다).
    """
    # PNU 는 19자리 정수처럼 보이지만 ID 다. 빈 칸이 섞이면 float 로 읽혀 뒤 4자리가 날아간다 (2026-12 상가 116건)
    df = pd.read_csv(path, encoding="utf-8-sig", dtype={"물건관리번호": str, "PNU": str})
    print(f"\n대상 CSV: {path} ({len(df)}건)")
    if df.empty:
        return None

    df["권리확인"] = NOT_CHECKED
    df["인수위험"] = df["경고"].map(legacy_risk)
    for col in ("인수보증금", "선순위임차인수", "등기최선순위일자", "명세서작성일"):
        df[col] = pd.NA
    df["배분요구종기"] = df["배분요구종기"].astype("object")

    # TOP 20 은 명세서 PDF 권리분석을 받을 물건을 정하는 관문이다. 가격이 내려가 올라와야 할 물건이
    # 옛 순위로 빠지지 않도록, 고르기 전에 지금 캐시의 기일내역으로 가격·수익 컬럼을 맞춘다.
    category = category_of(path)
    reprice(df, details, stamp, category)

    top = df.sort_values(rank_col, na_position="last").head(TOP_N)
    for idx, row in top.iterrows():
        label = f"{row['법원']} {row['사건번호']}-{int(row['물건번호'])}"
        offline = client is None
        if not offline:
            try:
                result = check_item(client, row, cache, stamp, details)
            except Exception as exc:  # 한 물건 실패로 나머지를 버리지 않는다
                warn(f"{label}: 권리 조회 실패, 캐시로 판정합니다 ({type(exc).__name__}: {str(exc)[:120]})")
                offline = True
        if offline:
            result = judge_offline(row, cache, stamp, details)
        for col, value in result.items():
            df.at[idx, col] = value
        seniors = f" · 선순위 {result['선순위임차인수']}명" if "선순위임차인수" in result else ""
        print(f"  {label}: {result['권리확인']}{' (캐시)' if offline and seniors else ''}{seniors} · "
              f"{result['인수위험'] or '인수 요인 없음'}")
        if client is not None:
            time.sleep(0.5)

    counts = df.loc[top.index, "권리확인"].value_counts().to_dict()
    risky = (df.loc[top.index, "인수위험"] != "").sum()
    print(f"  TOP {len(top)}: {counts} · 인수위험 {risky}건")

    # TOP 밖: 상세 캐시의 명세서 요약으로 판정한다. 점유자 표가 없으면 한도 안에서 새로 받는다.
    rest = df.drop(index=top.index)
    rest = rest.assign(_sale=rest.apply(sale_of, axis=1)).sort_values("_sale")
    cached = fetched = 0
    for idx, row in rest.iterrows():
        entry = details.get(item_key(row))
        spec = (entry or {}).get("spec")
        if not spec_key(spec) and (entry or client is not None):
            continue            # 명세서 작성 전이거나 아직 조회 안 함 → 미조회 그대로
        try:
            if has_occupants(cache, spec):
                result = judge_cached(row, spec, cache, stamp)
                cached += 1
            elif client is None:
                result = judge_offline(row, cache, stamp, details)      # 접속 실패 + 캐시 없음 → 조회실패
            elif budget["pdf"] > 0:
                budget["pdf"] -= 1
                result = check_item(client, row, cache, stamp, details)
                fetched += 1
                time.sleep(0.5)
            else:
                continue        # 그날 조회 한도를 넘음 → 미조회 그대로
        except Exception as exc:
            print(f"  ! {row['법원']} {row['사건번호']}-{int(row['물건번호'])}: 명세서 조회 실패 ({type(exc).__name__})")
            result = judge_offline(row, cache, stamp, details)
        for col, value in result.items():
            df.at[idx, col] = value
    left = (df.loc[rest.index, "권리확인"] == NOT_CHECKED).sum()
    failed = (df.loc[rest.index, "권리확인"] == FAILED).sum()
    print(f"  TOP 밖 {len(rest)}건: 캐시로 판정 {cached} · 새로 조회 {fetched} · 미조회 {left} · 조회실패 {failed}")
    # 위에서 상세를 새로 받으며 기일내역(dxdy)이 처음 생긴 물건이 있다. court_collect 가 CSV 를 쓴 뒤라
    # 그대로 두면 옛 가격이 남으므로, 방금 갱신한 상세 캐시로 가격·수익 컬럼을 한 번 더 맞춘다.
    reprice(df, details, stamp, category)
    # 인수보증금은 판정이 끝나야 알 수 있다. 보여주기만 한다 (순위·필요월세에는 넣지 않는다).
    add_deposit_columns(df)
    return df


def main():
    # 인자가 없으면 오늘(한국 날짜) 파일만 다룬다. 예전에는 가장 최근 파일(latest_stamp)을 골라서,
    # 경매 수집이 실패한 날(2026-12-13, 사이트 403)에 어제 court CSV 를 오늘 기준으로 다시 덮어썼다.
    # 예전 날짜를 다시 돌리려면 `python court_rights.py YYYY-MM-DD` 처럼 날짜를 직접 준다.
    stamp = sys.argv[1] if len(sys.argv) > 1 else kst.today()

    paths = [(OUT_DIR / f"court_{slug}_{stamp}.csv", rank_col) for slug, _, rank_col, _ in SECTIONS]
    paths = [(p, c) for p, c in paths if p.exists()]
    if not paths:
        warn(f"{stamp} 의 court CSV 가 없어 경매 권리분석을 건너뜁니다 (다른 날짜 파일은 건드리지 않습니다).")
        return

    cache = load_cache()
    details = load_detail_cache()
    try:
        client = CourtClient()
        client.aee = court_aee.load()      # TOP 20 을 날마다 새로 받을 때 요항표도 갱신된다
    except Exception as exc:
        # 접속이 안 돼도 캐시가 있는 물건은 TOP 20 까지 판정할 수 있다. 캐시가 없으면 조회실패로 남는다.
        warn(f"법원경매 사이트 접속 실패: 캐시로만 권리분석합니다 ({type(exc).__name__}: {str(exc)[:120]})")
        client = None

    frames = []
    budget = {"pdf": NON_TOP_PDF_MAX}
    for path, rank_col in paths:
        df = process(path, client, cache, details, stamp, rank_col, budget)
        if df is not None:
            frames.append((path, df))
    cache = prune_cache(cache, stamp)

    problems = check_before_write(frames, cache, details)
    if problems:
        report(problems)
        mark_blocked()
        sys.exit("이름처럼 보이는 문자열이 있어 CSV·캐시를 쓰지 않았습니다.")

    for path, df in frames:
        df.to_csv(path, index=False, encoding="utf-8-sig")
        print(f"{path} 에 덮어썼습니다.")
    CACHE_PATH.write_text(cache_text(cache), encoding="utf-8")
    DETAIL_CACHE_PATH.write_text(detail_cache_text(details), encoding="utf-8")
    if client is not None and client.aee is not None:
        court_aee.save(client.aee)       # 검사에 걸리면 쓰지 않는다 (판정 CSV 는 그대로 쓴다)


if __name__ == "__main__":
    main()
