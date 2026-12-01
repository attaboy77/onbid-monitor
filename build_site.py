"""
경매·공매 수집 결과 웹페이지 생성 (GitHub Pages)
================================================

onbid_telegram.py 와 같은 CSV(같은 날짜의 공매 detail + 경매 court)를 읽어
site/index.html 한 장으로 만든다. 데이터는 HTML 안에 JSON으로 박아 넣어서
별도 파일 요청 없이 열린다.

    - 상가/주택 탭, 출처(전체/공매/경매) 필터, 인수위험 제외 토글, 검색
    - 컬럼 머리글 클릭으로 정렬 (휴대폰에서는 카드 보기 + 정렬 드롭다운)
    - 인수위험 물건은 붉은 배경으로 표시 (판정 기준은 onbid_telegram.load_section 과 같다)
    - 경매 인수위험·비고 칸은 onbid_telegram.risk_notes (권리확인 라벨·인수위험·인수보증금·경고).
      미검증·미조회 물건은 주황 글씨
    - 물건명을 누르면 물건별 상세 페이지(site/items/*.html)로 간다. 빌드할 때 같이 만든다.
      상세 페이지: 기본 정보·가격·권리관계·임대차·필요월세 + 우측 외부 링크(지도·로드뷰·네이버부동산·
      토지이음·정부24 건축물대장·인터넷등기소·원본). 파라미터를 못 받는 사이트는 복사할 주소를 같이 보여준다.
    - 물건명 옆 '🗺 지도': 카카오맵 주소 검색 (onbid_telegram.map_link, 주소를 못 뽑으면 생략)
    - 물건명 옆 '원본↗': 공매는 온비드 물건 상세, 경매는 법원경매 경매사건검색 화면
      (법원경매는 물건별 고정 주소가 없다. onbid_telegram.COURT_CASE_SEARCH_URL 참고.
       대신 사건번호 옆 '번호 복사' 버튼으로 검색창에 넣을 일련번호를 복사한다)

실행
----
    python build_site.py                 가장 최근 날짜
    python build_site.py 2026-10-11      특정 날짜
"""

import hashlib
import json
import re
import sys
from html import escape
from pathlib import Path
from urllib.parse import quote

import pandas as pd

from onbid_telegram import (
    COURT_CASE_SEARCH_URL,
    OUT_DIR,
    SECTIONS,
    STAMP_RE,
    court_case,
    fmt_floor,
    fmt_man,
    fmt_price,
    is_missing,
    item_link,
    latest_stamp,
    map_address,
    map_link,
    load_section,
    is_unverified,
    risk_notes,
    short_name,
)

try:
    sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

SITE_DIR = Path(__file__).parent / "site"
ITEMS_DIR = SITE_DIR / "items"      # 물건별 상세 페이지. 빌드마다 지우고 새로 만든다


def num(v):
    """JSON 에 넣을 숫자. 비어 있으면 None."""
    if is_missing(v):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(f) if f.is_integer() else round(f, 1)


def fmt_date(v):
    """'202610141700' / '20261014' / '2026.10.14' → '2026-10-14'."""
    if is_missing(v):
        return ""
    digits = "".join(c for c in str(v) if c.isdigit())
    if len(digits) < 8:
        return ""
    return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"


def to_record(row):
    source = row["출처"]
    court = source == "경매"
    case, case_no = "", ""
    if court:
        court_nm, head, case_no, ser = court_case(row)
        case = f"{court_nm} {head}{case_no}-{ser}".strip()

    if court:
        risk = risk_notes(row)
        deadline = fmt_date(row.get("매각기일"))
        price = row.get("최저매각가")
    else:
        risk = "" if is_missing(row.get("인수위험")) else str(row.get("인수위험"))
        deadline = fmt_date(row.get("입찰마감"))
        price = row.get("가정낙찰가")

    region = " ".join(str(row.get(c) or "") for c in ("시군구", "읍면동") if not is_missing(row.get(c)))
    failed = row.get("유찰횟수")
    return {
        "src": source,
        "name": short_name(row),
        "full": str(row.get("물건명") or ""),
        "page": f"items/{row['_page']}.html",
        "link": item_link(row),
        "map": map_link(row),
        "case": case,
        "caseNo": case_no,
        "region": region,
        "use": "" if is_missing(row.get("용도")) else str(row.get("용도")),
        "floor": fmt_floor(row),
        "floorN": (-1 if str(row.get("지하여부") or "") == "Y" else 1) * (num(row.get("층")) or 0),
        "py": num(row.get("전유평수")),
        "appraisal": num(row.get("감정가")),
        "appraisalT": fmt_price(row.get("감정가")),
        "price": num(price),
        "priceT": fmt_price(price),
        "rent": num(row.get("필요월세")),
        "rentT": fmt_man(row.get("필요월세")),
        "pyRent": num(row.get("평당필요월세")),
        "pyRentT": fmt_man(row.get("평당필요월세")),
        "flRent": num(row.get("1층환산 평당필요월세")),
        "flRentT": fmt_man(row.get("1층환산 평당필요월세")),
        "failed": 0 if is_missing(failed) else int(failed),
        "deadline": deadline,
        "verdict": "" if is_missing(row.get("판정")) else str(row.get("판정")),
        "riskFlag": bool(row["_위험"]),
        "unverified": court and is_unverified(row),
        "risk": risk,
        "new": str(row.get("신규") or "") == "Y",
    }


def page_id(row, used):
    """상세 페이지 파일 이름. 같은 물건은 날이 바뀌어도 같은 이름이 되도록 출처+물건관리번호로 만든다.

    경매 물건관리번호('서울중앙지방법원 2025타경103509-1')는 한글이 섞여 해시를 쓴다.
    """
    key = f"{row['출처']}|{row.get('물건관리번호') or row.get('물건명')}"
    base = ("court-" if row["출처"] == "경매" else "onbid-") + hashlib.sha1(key.encode()).hexdigest()[:12]
    pid, n = base, 2
    while pid in used:      # 같은 날 같은 번호가 두 번 나오는 경우 (회차 중복 등)
        pid, n = f"{base}-{n}", n + 1
    used.add(pid)
    return pid


def build_data(stamp):
    """(목록 페이지용 데이터, [(상세 페이지 id, 섹션 제목, 원본 행)]) 를 만든다."""
    data = {"stamp": stamp, "sections": []}
    details, used = [], set()
    for slug, title, rank_col, _ in SECTIONS:
        df = load_section(slug, stamp)
        records = []
        for _, r in ([] if df.empty else df.iterrows()):
            r = r.copy()
            r["_page"] = page_id(r, used)
            records.append(to_record(r))
            details.append((r["_page"], title, r))
        data["sections"].append({
            "slug": slug,
            "title": title,
            "rankKey": "flRent" if rank_col.startswith("1층환산") else "pyRent",
            "items": records,
        })
    return data, details


# ---------------------------------------------------------------------------
# 물건 상세 페이지
# ---------------------------------------------------------------------------

PYEONG = 3.305785   # ㎡ / 평

# 외부 사이트 (2026-12 확인)
#   - 카카오맵: /link/search/검색어 는 카카오 공식 URL 스킴. 이 프로젝트가 텔레그램에서도 쓴다.
#   - 로드뷰: /link/roadview/위도,경도 는 좌표가 있어야 하는데 좌표를 구하려면 API 키가 필요하다.
#     그래서 주소 검색 지도로 보내고, 지도에서 로드뷰 버튼을 누르게 한다.
#   - 토지이음: 토지이용계획 열람 화면(luLandDet.jsp)에 pnu 를 붙여 보낸다. 화면이 스크립트로 그려져
#     자동 조회되는지 서버 쪽에서는 확인하지 못했다. 조회가 안 되더라도 같은 화면에 주소 검색창이 있으므로
#     복사한 주소로 바로 찾을 수 있다.
#   - 네이버부동산: 검색어를 받는 주소를 확인하지 못해 메인으로 보내고 지역명을 복사하게 한다.
#   - 건축물대장(정부24)·등기부등본(인터넷등기소): 로그인·주소 검색을 거쳐야 해서 파라미터로 넘길 수 없다.
#     서비스 화면으로 보내고 주소를 복사하게 한다.
KAKAO_SEARCH = "https://map.kakao.com/link/search/"
EUM_LAND_URL = "https://www.eum.go.kr/web/ar/lu/luLandDet.jsp?mode=search&isNoScr=script&pnu="
EUM_MAIN = "https://www.eum.go.kr/web/ar/lu/luLandDet.jsp"
NAVER_LAND_MAIN = "https://new.land.naver.com/"
GOV24_BLDG_URL = "https://www.gov.kr/mw/AA020InfoCappView.do?HighCtgCD=A01010001&CappBizCD=15000000098"
IROS_URL = "https://www.iros.go.kr/"

# 온비드 임대차정보·등기현황의 '(임**)', '((주)****)' 같은 가린 이름 칸. 가려져 있어도 페이지에는 싣지 않는다.
MASKED_NAME_RE = re.compile(r"\((?:[^()]|\([^()]*\))*\*(?:[^()]|\([^()]*\))*\)")


def text(v):
    return "" if is_missing(v) else str(v).strip()


def fmt_won(v):
    """원 → '2억 4,600만원' 처럼 정확한 금액."""
    if is_missing(v):
        return "-"
    try:
        v = int(round(float(v)))
    except (TypeError, ValueError):
        return str(v)
    eok, man = divmod(v // 10_000, 10_000)
    parts = ([f"{eok:,}억"] if eok else []) + ([f"{man:,}만"] if man else [])
    return " ".join(parts) + "원" if parts else f"{v:,}원"


def fmt_area(sqm):
    """㎡ → '78.93㎡ (23.9평)'."""
    if is_missing(sqm):
        return "-"
    try:
        sqm = float(sqm)
    except (TypeError, ValueError):
        return str(sqm)
    return f"{sqm:,.2f}㎡ ({sqm / PYEONG:,.1f}평)"


def fmt_dt(v):
    """'202611111700' → '2026-11-11 17:00', '20261124' → '2026-11-24'."""
    d = "".join(c for c in text(v) if c.isdigit())
    if len(d) < 8:
        return text(v) or "-"
    out = f"{d[:4]}-{d[4:6]}-{d[6:8]}"
    if len(d) >= 12 and d[8:12] != "0000":
        out += f" {d[8:10]}:{d[10:12]}"
    return out


def unmask(v):
    """가린 이름 칸을 빼고, ' | ' 로 나뉜 항목 목록으로 돌려준다."""
    return [re.sub(r"\s+", " ", MASKED_NAME_RE.sub("", p)).strip() for p in text(v).split(" | ") if p.strip()]


def detail_rows(row):
    """상세 페이지 본문: [(제목, [(항목, 값 HTML)])]."""
    court = row["출처"] == "경매"
    h = escape

    basic = []
    if court:
        court_nm, head, no, ser = court_case(row)
        basic.append(("사건번호", h(f"{court_nm} {head}{no}") + (f" (물건번호 {ser})" if ser else "")))
        if text(row.get("담당계")):
            basic.append(("담당계", h(text(row.get("담당계")))))
    else:
        basic.append(("물건관리번호", h(text(row.get("물건관리번호")))))
    basic += [
        ("소재지", h(text(row.get("물건명")))),
        ("용도", h(text(row.get("용도")) or "-")),
        ("층", h(fmt_floor(row))),
    ]
    excl = row.get("전유면적") if not court else row.get("건물면적")
    basic.append(("전유면적" if not court else "건물(전유)면적", h(fmt_area(excl))))
    basic.append(("토지면적", h(fmt_area(row.get("토지면적")))))
    if text(row.get("면적상세")):
        basic.append(("면적 상세", h(text(row.get("면적상세")))))
    if text(row.get("지분여부")) == "Y":
        basic.append(("지분", '<span class="warn">지분 매각</span>'))

    price = [("감정가", h(fmt_won(row.get("감정가"))))]
    appraisal = row.get("감정가")
    if court:
        low = row.get("최저매각가")
        pct = row.get("최저가율(%)")
        if is_missing(pct) and not is_missing(low) and not is_missing(appraisal) and float(appraisal):
            pct = float(low) / float(appraisal) * 100
        pct_txt = "" if is_missing(pct) else f' <span class="pct">감정가의 {float(pct):.0f}%</span>'
        price.append(("최저매각가", h(fmt_won(low)) + pct_txt))
    else:
        bid = row.get("가정낙찰가")
        pct_txt = ""
        if not is_missing(bid) and not is_missing(appraisal) and float(appraisal):
            pct_txt = f' <span class="pct">감정가의 {float(bid) / float(appraisal) * 100:.0f}%</span>'
        price.append(("가정낙찰가", h(fmt_won(bid)) + pct_txt +
                      '<div class="hint">최저입찰가는 수집하지 않습니다. 온비드 원본에서 확인하세요.</div>'))
    failed = row.get("유찰횟수")
    failed = 0 if is_missing(failed) else int(float(failed))
    price.append(("유찰횟수", f'<span class="{"warn" if failed >= 3 else ""}">{failed}회</span>'))
    if court:
        price.append(("매각기일", h(fmt_dt(row.get("매각기일")))))
        if text(row.get("매각장소")):
            price.append(("매각장소", h(text(row.get("매각장소")))))
    else:
        price.append(("입찰기간", h(f"{fmt_dt(row.get('입찰시작'))} ~ {fmt_dt(row.get('입찰마감'))}")))
    if text(row.get("상태")):
        price.append(("진행상태", h(text(row.get("상태")))))

    rights = []
    risk = text(row.get("인수위험"))
    risk_html = f'<span class="risk">{h(risk)}</span>' if risk else "없음"
    if court:
        check = text(row.get("권리확인"))
        label = {"명세서": "매각물건명세서 확인", "미검증": "미검증 (명세서 작성 전, 현황조사서만 확인)",
                 "미조회": "미조회 (권리분석 TOP 20 밖)"}.get(check, check or "권리분석 전")
        rights.append(("권리확인", f'<span class="{"warn" if check in ("미검증", "미조회") else ""}">{h(label)}</span>'))
        if check in ("미검증", "미조회", ""):
            risk_html = f'<span class="risk">{h(risk)}</span>' if risk else '<span class="warn">판단 안 됨</span>'
    rights.append(("인수위험", risk_html))
    deposit = row.get("인수보증금")
    rights.append(("인수보증금", h(fmt_won(deposit)) if not is_missing(deposit) and float(deposit) > 0
                   else ("-" if is_missing(deposit) else "0원")))
    if court and not is_missing(row.get("선순위임차인수")):
        rights.append(("선순위 임차인", f"{int(float(row.get('선순위임차인수')))}명"))
    if text(row.get("등기최선순위일자")):
        rights.append(("최선순위 설정일", h(fmt_dt(row.get("등기최선순위일자")))))
    if not court and text(row.get("등기권리종류")):
        rights.append(("등기 권리", h(text(row.get("등기권리종류")))))
    if not court and text(row.get("등기현황")):
        rights.append(("등기 현황", "<br>".join(h(p) for p in unmask(row.get("등기현황")))))
    warn_txt = " ".join(t for t in text(row.get("경고")).split() if t not in ("⚠", "🔴") and "유찰" not in t)
    if warn_txt:
        rights.append(("경고", f'<span class="warn">{h(warn_txt)}</span>'))
    if text(row.get("명도책임")):
        rights.append(("명도책임", h(text(row.get("명도책임")))))
    if text(row.get("배분요구종기")):
        rights.append(("배당(배분)요구종기", h(text(row.get("배분요구종기")))))
    if court and text(row.get("명세서작성일")):
        rights.append(("명세서 작성일", h(fmt_dt(row.get("명세서작성일")))))
    if court and text(row.get("물건비고")):
        rights.append(("물건비고", h(text(row.get("물건비고"))).replace("\r\n", "<br>").replace("\n", "<br>")))

    lease = []
    if court:
        lease.append(("임대차", '<span class="hint">경매는 임차인 보증금·차임을 수집하지 않습니다. '
                               '법원경매 원본의 매각물건명세서·현황조사서에서 확인하세요.</span>'))
    else:
        items = unmask(row.get("임대차정보"))
        lease.append(("임대차 내역", "<br>".join(h(p) for p in items) if items else "없음"))
        lease.append(("보증금 (대표)", h(fmt_won(row.get("보증금액")))))
        lease.append(("차임 (대표)", h(fmt_won(row.get("차임")))))
        if text(row.get("전입일자")):
            lease.append(("전입일자", h(fmt_dt(row.get("전입일자")))))
        if text(row.get("확정일자")):
            lease.append(("확정일자", h(fmt_dt(row.get("확정일자")))))

    rent = [
        ("필요월세", h(fmt_man(row.get("필요월세")))),
        ("평당 필요월세", h(fmt_man(row.get("평당필요월세")))),
    ]
    if not is_missing(row.get("1층환산 평당필요월세")):
        coef = row.get("층별계수")
        coef_txt = "" if is_missing(coef) else f' <span class="hint-in">(층별계수 {float(coef):g})</span>'
        rent.append(("1층환산 평당", f"<strong>{h(fmt_man(row.get('1층환산 평당필요월세')))}</strong>{coef_txt}"))
    if court:
        rent.append(("계산 기준가", h(fmt_won(row.get("가정낙찰가"))) +
                     ' <span class="hint-in">(최저가×1.05 와 감정가×70% 중 큰 값)</span>'))
    else:
        if not is_missing(row.get("실제수익률(%)")):
            rent.append(("실제수익률", f"{float(row.get('실제수익률(%)')):.2f}%"))
        if text(row.get("판정")):
            rent.append(("판정", h(text(row.get("판정")))))

    return [("기본 정보", basic), ("가격·일정", price), ("권리관계", rights),
            ("임대차", lease), ("수익성 (필요월세)", rent)]


def detail_links(row):
    """우측 외부 링크: [(이름, 주소, 설명, 복사할 문자열)]."""
    court = row["출처"] == "경매"
    full = text(row.get("물건명"))
    addr = map_address(row) or full          # 지번·도로명 주소. 못 뽑으면 물건명 전체
    region = " ".join(text(row.get(c)) for c in ("시군구", "읍면동") if text(row.get(c)))
    pnu = "".join(c for c in text(row.get("PNU")) if c.isdigit())

    links = [
        ("카카오맵", KAKAO_SEARCH + quote(addr), "주소 검색 결과로 이동", ""),
        ("로드뷰", KAKAO_SEARCH + quote(addr),
         "좌표 없이는 로드뷰로 바로 열 수 없어 지도 검색으로 갑니다. 지도 오른쪽 위 '로드뷰'를 누르세요.", ""),
        ("네이버부동산", NAVER_LAND_MAIN, "검색 파라미터 미지원 → 메인에서 지역명을 붙여 넣으세요.", region or addr),
    ]
    if len(pnu) == 19:
        links.append(("토지이용계획 (토지이음)", EUM_LAND_URL + pnu,
                      "필지번호(PNU)로 조회. 자동 조회가 안 되면 화면의 주소 검색에 붙여 넣으세요.", addr))
    else:
        links.append(("토지이용계획 (토지이음)", EUM_MAIN, "주소 검색에 붙여 넣으세요.", addr))
    links += [
        ("건축물대장 (정부24)", GOV24_BLDG_URL, "로그인 후 주소 검색에 붙여 넣으세요.", full),
        ("등기부등본 (인터넷등기소)", IROS_URL, "부동산 등기열람·발급 → 주소 검색에 붙여 넣으세요.", full),
    ]
    if court:
        court_nm, head, no, ser = court_case(row)
        links.append(("법원경매 원본", COURT_CASE_SEARCH_URL,
                      f"물건별 주소가 없어 경매사건검색으로 갑니다. 법원 '{court_nm}', 연도 {head[:4]} 선택 후 "
                      f"사건번호를 붙여 넣으세요 (물건번호 {ser}).", no))
    else:
        link = text(row.get("온비드링크"))
        if link.startswith("http"):
            links.append(("온비드 원본", link, "온비드 물건 상세", ""))
        else:
            links.append(("온비드 원본", "https://www.onbid.co.kr/", "상세 주소가 없어 메인으로 갑니다. 물건관리번호로 검색하세요.",
                          text(row.get("물건관리번호"))))
    return links


def render_detail(pid, section_title, row, stamp):
    court = row["출처"] == "경매"
    h = escape
    flags = []
    if bool(row.get("_위험")):
        flags.append('<span class="flag f-risk">인수위험</span>')
    if court and is_unverified(row):
        flags.append(f'<span class="flag f-warn">{h(text(row.get("권리확인")))}</span>')
    if text(row.get("신규")) == "Y":
        flags.append('<span class="flag f-new">NEW</span>')

    sections = "".join(
        f'<section class="card"><h2>{h(title)}</h2><dl>' +
        "".join(f"<dt>{h(k)}</dt><dd>{v}</dd>" for k, v in rows) +
        "</dl></section>"
        for title, rows in detail_rows(row)
    )
    links = "".join(
        f'<li><a href="{h(url, quote=True)}" target="_blank" rel="noopener">{h(name)} ↗</a>'
        f'<p>{h(note)}</p>' +
        (f'<div class="cp"><code>{h(copy)}</code><button type="button" class="copy" data-copy="{h(copy, quote=True)}">복사</button></div>'
         if copy else "") +
        "</li>"
        for name, url, note, copy in detail_links(row)
    )
    return (DETAIL_TEMPLATE
            .replace("__TITLE__", h(short_name(row)))
            .replace("__SRC__", h(row["출처"]))
            .replace("__SECTION__", h(section_title))
            .replace("__FULL__", h(text(row.get("물건명"))))
            .replace("__FLAGS__", "".join(flags))
            .replace("__SECTIONS__", sections)
            .replace("__LINKS__", links)
            .replace("__STAMP__", h(stamp)))


def write_details(details, stamp):
    # 지난 빌드의 상세 페이지(이미 내려간 물건)를 남기지 않는다. 폴더째 지우면 Windows·OneDrive 에서
    # 폴더가 잡혀 있을 때 실패하므로 파일만 지운다.
    ITEMS_DIR.mkdir(parents=True, exist_ok=True)
    for old in ITEMS_DIR.glob("*.html"):
        old.unlink()
    for pid, section_title, row in details:
        (ITEMS_DIR / f"{pid}.html").write_text(render_detail(pid, section_title, row, stamp), encoding="utf-8")


def item_count(data):
    return sum(len(s["items"]) for s in data["sections"])


def main():
    stamp = sys.argv[1] if len(sys.argv) > 1 else latest_stamp()
    if not stamp:
        sys.exit("data/ 에 수집 결과 CSV가 없습니다.")

    data, details = build_data(stamp)
    note = ""
    # 날짜를 지정하지 않았는데 최신 날짜 수집이 통째로 비었으면(온비드 0건 + 경매 수집 실패 등)
    # 빈 페이지 대신 물건이 있는 가장 최근 날짜를 보여 주고, 그 사실을 머리말에 적는다.
    if len(sys.argv) <= 1 and item_count(data) == 0:
        stamps = sorted({m.group(1) for p in OUT_DIR.glob("*.csv") if (m := STAMP_RE.fullmatch(p.name))}, reverse=True)
        for prev in stamps:
            if prev >= stamp:
                continue
            prev_data, prev_details = build_data(prev)
            if item_count(prev_data):
                print(f"! {stamp} 수집 결과가 0건이라 {prev} 데이터로 페이지를 만듭니다.")
                note = f" · ⚠ {stamp} 수집 결과가 없어 {prev} 데이터를 표시합니다"
                stamp, data, details = prev, prev_data, prev_details
                break

    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = TEMPLATE.replace("__DATA__", payload).replace("__STAMP__", stamp).replace("__NOTE__", note)

    SITE_DIR.mkdir(exist_ok=True)
    (SITE_DIR / "index.html").write_text(html, encoding="utf-8")
    write_details(details, stamp)
    (SITE_DIR / ".nojekyll").write_text("", encoding="utf-8")
    # 검색엔진 노출 방지. 프로젝트 페이지(사용자.github.io/저장소/)는 도메인 루트가 아니라
    # robots.txt 가 무시되므로, HTML 의 noindex 메타 태그가 실제로 막는 역할을 한다.
    (SITE_DIR / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
    counts = ", ".join(f"{s['title']} {len(s['items'])}건" for s in data["sections"])
    print(f"{SITE_DIR / 'index.html'} 생성 ({stamp}: {counts}), 상세 페이지 {len(details)}개")


TEMPLATE = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>경매·공매 물건 __STAMP__</title>
<style>
:root {
  --bg: #f6f7f9; --panel: #fff; --text: #1d2330; --muted: #6b7280; --line: #e3e6eb;
  --accent: #2557d6; --risk-bg: #fdecec; --risk-line: #f3b4b4; --risk-text: #b42318;
  --new: #0e7a3e; --warn: #b45309;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #12151b; --panel: #1b1f27; --text: #e6e8ec; --muted: #9aa3b2; --line: #2c323d;
    --accent: #7fa2ff; --risk-bg: #3a1d1f; --risk-line: #6b2b2f; --risk-text: #ff9b94;
    --new: #5ad08e; --warn: #f0b252;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text);
  font: 14px/1.5 -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans KR", sans-serif; }
header { padding: 16px 16px 8px; max-width: 1400px; margin: 0 auto; }
h1 { font-size: 20px; margin: 0 0 4px; }
.sub { color: var(--muted); font-size: 13px; }
main { max-width: 1400px; margin: 0 auto; padding: 0 16px 32px; }
.tabs { display: flex; gap: 4px; border-bottom: 1px solid var(--line); margin: 8px 0 12px; }
.tab { border: 0; background: none; color: var(--muted); font: inherit; font-weight: 600;
  padding: 10px 14px; border-bottom: 2px solid transparent; cursor: pointer; }
.tab[aria-selected="true"] { color: var(--text); border-bottom-color: var(--accent); }
.controls { display: flex; flex-wrap: wrap; gap: 8px 12px; align-items: center; margin-bottom: 10px; }
.seg { display: inline-flex; border: 1px solid var(--line); border-radius: 8px; overflow: hidden; }
.seg button { border: 0; background: var(--panel); color: var(--text); font: inherit; padding: 6px 12px; cursor: pointer; }
.seg button + button { border-left: 1px solid var(--line); }
.seg button[aria-pressed="true"] { background: var(--accent); color: #fff; }
label.chk { display: inline-flex; gap: 6px; align-items: center; cursor: pointer; }
input[type=search], select { font: inherit; padding: 6px 10px; border: 1px solid var(--line);
  border-radius: 8px; background: var(--panel); color: var(--text); }
input[type=search] { flex: 1 1 180px; min-width: 0; }
#mobileSort { display: none; }
.count { color: var(--muted); font-size: 13px; margin-bottom: 8px; }
.legend { display: inline-flex; align-items: center; gap: 6px; }
.legend i { width: 14px; height: 14px; border-radius: 3px; background: var(--risk-bg); border: 1px solid var(--risk-line); }
.wrap { background: var(--panel); border: 1px solid var(--line); border-radius: 10px; overflow-x: auto; }
table { width: 100%; border-collapse: collapse; }
th, td { padding: 8px 10px; border-bottom: 1px solid var(--line); text-align: left; white-space: nowrap; vertical-align: top; }
th { position: sticky; top: 0; background: var(--panel); font-size: 12px; color: var(--muted);
  cursor: pointer; user-select: none; }
th:hover { color: var(--text); }
th[aria-sort="ascending"]::after { content: " ▲"; }
th[aria-sort="descending"]::after { content: " ▼"; }
td.n, th.n { text-align: right; font-variant-numeric: tabular-nums; }
td.name { white-space: normal; min-width: 220px; max-width: 340px; }
td.name a { color: var(--accent); font-weight: 600; text-decoration: none; }
td.name a:hover { text-decoration: underline; }
.full, .case { display: block; color: var(--muted); font-size: 12px; }
.map { margin-left: 6px; font-size: 12px; white-space: nowrap; }
.copy { font: inherit; font-size: 11px; padding: 0 6px; margin-left: 4px; cursor: pointer;
  color: inherit; background: transparent; border: 1px solid currentColor; border-radius: 4px; }
tr.risk td { background: var(--risk-bg); }
tr.risk td:first-child { box-shadow: inset 3px 0 var(--risk-text); }
.risktxt { color: var(--risk-text); font-weight: 600; white-space: normal; }
.badge { display: inline-block; font-size: 11px; font-weight: 700; padding: 1px 6px; border-radius: 4px;
  border: 1px solid var(--line); margin-right: 4px; }
.b-공매 { color: #6d4bd1; border-color: currentColor; }
.b-경매 { color: #0b7c86; border-color: currentColor; }
.new { color: var(--new); font-weight: 700; font-size: 11px; margin-left: 4px; }
.warnN { color: var(--warn); font-weight: 700; }
.empty { padding: 32px; text-align: center; color: var(--muted); }
.k { display: none; }

@media (max-width: 760px) {
  #mobileSort { display: inline-block; }
  .wrap { background: none; border: 0; overflow: visible; }
  table, tbody, tr, td { display: block; width: 100%; }
  thead { display: none; }
  tr { background: var(--panel); border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px;
    margin-bottom: 10px; display: grid; grid-template-columns: 1fr 1fr; gap: 2px 12px; }
  tr.risk { background: var(--risk-bg); border-color: var(--risk-line); }
  tr.risk td { background: none; }
  tr.risk td:first-child { box-shadow: none; }
  td { border: 0; padding: 2px 0; white-space: normal; text-align: left !important; }
  td.name, td.wide { grid-column: 1 / -1; max-width: none; min-width: 0; }
  td.name { margin-bottom: 4px; }
  td:empty, td.hideM { display: none; }
  .k { display: inline; color: var(--muted); font-size: 12px; margin-right: 6px; }
}
</style>
</head>
<body>
<header>
  <h1>경매·공매 물건</h1>
  <div class="sub">수집일 __STAMP__ · 서울·고양 · 공매=온비드, 경매=법원경매<span class="warnN">__NOTE__</span></div>
</header>
<main>
  <div class="tabs" role="tablist" id="tabs"></div>
  <div class="controls">
    <div class="seg" id="srcSeg">
      <button data-src="" aria-pressed="true">전체</button>
      <button data-src="공매" aria-pressed="false">공매</button>
      <button data-src="경매" aria-pressed="false">경매</button>
    </div>
    <label class="chk"><input type="checkbox" id="hideRisk"> 인수위험 제외</label>
    <label class="chk"><input type="checkbox" id="onlyNew"> 신규만</label>
    <input type="search" id="q" placeholder="지역·물건명·사건번호 검색">
    <select id="mobileSort" aria-label="정렬"></select>
  </div>
  <div class="count"><span id="count"></span> · <span class="legend"><i></i>인수위험 물건</span> · <span class="warnN">미검증</span>: 명세서 작성 전(현황조사서만 확인) · <span class="warnN">미조회</span>: 권리분석 TOP 20 밖</div>
  <div class="wrap"><table><thead><tr id="head"></tr></thead><tbody id="body"></tbody></table></div>
</main>
<script>
const DATA = __DATA__;

const COLS = [
  { key: "name", label: "물건", cls: "name", text: true },
  { key: "src", label: "출처", text: true, hideM: true },
  { key: "floorN", label: "층", n: true },
  { key: "py", label: "전유평", n: true },
  { key: "appraisal", label: "감정가", n: true },
  { key: "price", label: "최저/가정낙찰", n: true },
  { key: "rent", label: "필요월세", n: true },
  { key: "pyRent", label: "평당필요월세", n: true },
  { key: "flRent", label: "1층환산 평당", n: true, onlyCommercial: true },
  { key: "failed", label: "유찰", n: true },
  { key: "deadline", label: "입찰·매각일", text: true },
  { key: "verdict", label: "판정", text: true },
  { key: "risk", label: "인수위험·비고", text: true, cls: "wide" },
];

const state = { tab: 0, src: "", hideRisk: false, onlyNew: false, q: "", sortKey: null, dir: 1 };
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function cols() {
  return COLS.filter((c) => !c.onlyCommercial || DATA.sections[state.tab].slug === "commercial");
}

function renderTabs() {
  $("tabs").innerHTML = DATA.sections.map((s, i) =>
    `<button class="tab" role="tab" data-i="${i}" aria-selected="${i === state.tab}">${esc(s.title)} <small>${s.items.length}</small></button>`
  ).join("");
}

function renderHead() {
  $("head").innerHTML = cols().map((c) => {
    const sort = state.sortKey === c.key ? (state.dir > 0 ? "ascending" : "descending") : "none";
    return `<th data-key="${c.key}" class="${c.n ? "n" : ""}" aria-sort="${sort}">${esc(c.label)}</th>`;
  }).join("");
  $("mobileSort").innerHTML = cols().flatMap((c) => [
    `<option value="${c.key}:1">${esc(c.label)} ↑</option>`,
    `<option value="${c.key}:-1">${esc(c.label)} ↓</option>`,
  ]).join("");
  $("mobileSort").value = `${state.sortKey}:${state.dir}`;
}

function cell(c, it) {
  const k = `<span class="k">${esc(c.label)}</span>`;
  switch (c.key) {
    case "name": {
      const title = `<a href="${esc(it.page)}">${esc(it.name)}</a>` +
        (it.link ? `<a class="map" href="${esc(it.link)}" target="_blank" rel="noopener">원본↗</a>` : "");
      return `<td class="name"><span class="badge b-${esc(it.src)}">${esc(it.src)}</span>${title}` +
        (it.new ? `<span class="new">NEW</span>` : "") +
        (it.map ? `<a class="map" href="${esc(it.map)}" target="_blank" rel="noopener">🗺 지도</a>` : "") +
        `<span class="full">${esc(it.full)}</span>` +
        (it.case ? `<span class="case">${esc(it.case)} ` +
          `<button type="button" class="copy" data-copy="${esc(it.caseNo)}">번호 복사</button></span>` : "") + `</td>`;
    }
    case "src": return `<td class="hideM">${esc(it.src)}</td>`;
    case "floorN": return `<td class="n">${k}${esc(it.floor)}</td>`;
    case "py": return `<td class="n">${k}${it.py == null ? "-" : it.py.toFixed(1) + "평"}</td>`;
    case "appraisal": return `<td class="n">${k}${esc(it.appraisalT)}</td>`;
    case "price": return `<td class="n">${k}${esc(it.priceT)}</td>`;
    case "rent": return `<td class="n">${k}${esc(it.rentT)}</td>`;
    case "pyRent": return `<td class="n">${k}${esc(it.pyRentT)}</td>`;
    case "flRent": return `<td class="n">${k}${esc(it.flRentT)}</td>`;
    case "failed": return `<td class="n">${k}<span class="${it.failed >= 3 ? "warnN" : ""}">${it.failed}회</span></td>`;
    case "deadline": return `<td>${k}${esc(it.deadline || "-")}</td>`;
    case "verdict": return it.verdict ? `<td>${k}${esc(it.verdict)}</td>` : `<td class="hideM">-</td>`;
    case "risk": return it.risk ? `<td class="wide">${k}<span class="${it.riskFlag ? "risktxt" : it.unverified ? "warnN" : ""}">${esc(it.risk)}</span></td>` : `<td class="hideM"></td>`;
  }
}

function compare(a, b) {
  const k = state.sortKey;
  const va = a[k], vb = b[k];
  const ea = va == null || va === "", eb = vb == null || vb === "";
  if (ea || eb) return ea === eb ? 0 : ea ? 1 : -1;   // 빈 값은 방향과 무관하게 항상 뒤로
  if (typeof va === "number" && typeof vb === "number") return (va - vb) * state.dir;
  return String(va).localeCompare(String(vb), "ko") * state.dir;
}

function renderBody() {
  const sec = DATA.sections[state.tab];
  const q = state.q.trim().toLowerCase();
  const rows = sec.items.filter((it) =>
    (!state.src || it.src === state.src) &&
    (!state.hideRisk || !it.riskFlag) &&
    (!state.onlyNew || it.new) &&
    (!q || [it.name, it.full, it.case, it.region, it.use].join(" ").toLowerCase().includes(q))
  ).sort(compare);
  const risky = rows.filter((it) => it.riskFlag).length;
  $("count").textContent = `${rows.length}건 표시 (인수위험 ${risky}건)`;
  $("body").innerHTML = rows.length
    ? rows.map((it) => `<tr class="${it.riskFlag ? "risk" : ""}">${cols().map((c) => cell(c, it)).join("")}</tr>`).join("")
    : `<tr><td class="empty" colspan="${cols().length}">조건에 맞는 물건이 없습니다.</td></tr>`;
}

function render() { renderTabs(); renderHead(); renderBody(); }

function setTab(i) {
  state.tab = i;
  state.sortKey = DATA.sections[i].rankKey;
  state.dir = 1;
  render();
}

$("tabs").addEventListener("click", (e) => {
  const b = e.target.closest(".tab");
  if (b) setTab(+b.dataset.i);
});
$("head").addEventListener("click", (e) => {
  const th = e.target.closest("th");
  if (!th) return;
  const k = th.dataset.key;
  state.dir = state.sortKey === k ? -state.dir : 1;
  state.sortKey = k;
  renderHead(); renderBody();
});
$("mobileSort").addEventListener("change", (e) => {
  const [k, d] = e.target.value.split(":");
  state.sortKey = k; state.dir = +d;
  renderHead(); renderBody();
});
$("srcSeg").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  state.src = b.dataset.src;
  for (const x of $("srcSeg").children) x.setAttribute("aria-pressed", x === b);
  renderBody();
});
$("hideRisk").addEventListener("change", (e) => { state.hideRisk = e.target.checked; renderBody(); });
$("onlyNew").addEventListener("change", (e) => { state.onlyNew = e.target.checked; renderBody(); });
$("q").addEventListener("input", (e) => { state.q = e.target.value; renderBody(); });
// 경매사건검색 화면의 사건번호 입력칸에 붙여 넣을 일련번호를 복사한다.
$("body").addEventListener("click", (e) => {
  const b = e.target.closest(".copy");
  if (!b) return;
  const done = () => { b.textContent = "복사됨"; setTimeout(() => { b.textContent = "번호 복사"; }, 1500); };
  if (navigator.clipboard) navigator.clipboard.writeText(b.dataset.copy).then(done, () => prompt("사건번호", b.dataset.copy));
  else prompt("사건번호", b.dataset.copy);
});

setTab(0);
</script>
</body>
</html>
"""


DETAIL_TEMPLATE = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>__TITLE__ · 경매·공매 물건</title>
<style>
:root {
  --bg: #f6f7f9; --panel: #fff; --text: #1d2330; --muted: #6b7280; --line: #e3e6eb;
  --accent: #2557d6; --risk-bg: #fdecec; --risk-text: #b42318; --new: #0e7a3e; --warn: #b45309;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #12151b; --panel: #1b1f27; --text: #e6e8ec; --muted: #9aa3b2; --line: #2c323d;
    --accent: #7fa2ff; --risk-bg: #3a1d1f; --risk-text: #ff9b94; --new: #5ad08e; --warn: #f0b252;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text);
  font: 14px/1.6 -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans KR", sans-serif; }
.page { max-width: 1200px; margin: 0 auto; padding: 16px; }
.back { color: var(--accent); text-decoration: none; font-size: 13px; }
h1 { font-size: 22px; margin: 8px 0 2px; }
.full { color: var(--muted); margin: 0 0 6px; }
.meta { color: var(--muted); font-size: 12px; }
.badge, .flag { display: inline-block; font-size: 11px; font-weight: 700; padding: 1px 6px; border-radius: 4px;
  border: 1px solid currentColor; margin-right: 4px; vertical-align: 2px; }
.b-공매 { color: #6d4bd1; } .b-경매 { color: #0b7c86; }
.f-risk { color: var(--risk-text); background: var(--risk-bg); }
.f-warn { color: var(--warn); } .f-new { color: var(--new); }
.layout { display: grid; grid-template-columns: minmax(0, 1fr) 320px; gap: 16px; margin-top: 16px; align-items: start; }
.card { background: var(--panel); border: 1px solid var(--line); border-radius: 10px; padding: 14px 16px; margin-bottom: 12px; }
.card h2 { font-size: 15px; margin: 0 0 8px; }
dl { display: grid; grid-template-columns: 140px minmax(0, 1fr); gap: 6px 12px; margin: 0; }
dt { color: var(--muted); }
dd { margin: 0; overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
.pct { display: inline-block; margin-left: 6px; font-weight: 700; color: var(--accent); }
.risk { color: var(--risk-text); font-weight: 700; }
.warn { color: var(--warn); font-weight: 700; }
.hint { color: var(--muted); font-size: 12px; }
.hint-in { color: var(--muted); font-size: 12px; }
aside { position: sticky; top: 12px; }
aside ul { list-style: none; margin: 0; padding: 0; }
aside li { padding: 10px 0; border-top: 1px solid var(--line); }
aside li:first-child { border-top: 0; padding-top: 0; }
aside a { color: var(--accent); font-weight: 600; text-decoration: none; }
aside a:hover { text-decoration: underline; }
aside p { margin: 2px 0 0; color: var(--muted); font-size: 12px; }
.cp { display: flex; gap: 6px; align-items: center; margin-top: 4px; }
.cp code { flex: 1; min-width: 0; font-size: 12px; padding: 3px 6px; border-radius: 4px; background: var(--bg);
  border: 1px solid var(--line); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.copy { font: inherit; font-size: 12px; padding: 2px 8px; cursor: pointer; color: var(--text);
  background: var(--panel); border: 1px solid var(--line); border-radius: 4px; }
@media (max-width: 860px) {
  .layout { grid-template-columns: 1fr; }
  aside { position: static; }
  dl { grid-template-columns: 110px minmax(0, 1fr); }
}
</style>
</head>
<body>
<div class="page">
  <a class="back" href="../index.html" id="back">← 목록으로</a>
  <h1><span class="badge b-__SRC__">__SRC__</span>__TITLE__ __FLAGS__</h1>
  <p class="full">__FULL__</p>
  <div class="meta">__SECTION__ · 수집일 __STAMP__</div>
  <div class="layout">
    <main>__SECTIONS__</main>
    <aside class="card"><h2>외부 링크</h2><ul>__LINKS__</ul></aside>
  </div>
</div>
<script>
// 목록에서 들어왔으면 뒤로 가기로 돌아가 탭·필터·정렬을 유지한다.
document.getElementById("back").addEventListener("click", (e) => {
  try {
    if (document.referrer && new URL(document.referrer).origin === location.origin && history.length > 1) {
      e.preventDefault();
      history.back();
    }
  } catch (_) {}
});
document.addEventListener("click", (e) => {
  const b = e.target.closest(".copy");
  if (!b) return;
  const done = () => { b.textContent = "복사됨"; setTimeout(() => { b.textContent = "복사"; }, 1500); };
  if (navigator.clipboard) navigator.clipboard.writeText(b.dataset.copy).then(done, () => prompt("복사", b.dataset.copy));
  else prompt("복사", b.dataset.copy);
});
</script>
</body>
</html>
"""


if __name__ == "__main__":
    main()
