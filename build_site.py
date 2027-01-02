"""
경매·공매 수집 결과 웹페이지 생성 (GitHub Pages)
================================================

onbid_telegram.py 와 같은 CSV(같은 날짜의 공매 detail + 경매 court)를 읽어
site/index.html 한 장으로 만든다. 데이터는 HTML 안에 JSON으로 박아 넣어서
별도 파일 요청 없이 열린다.

    - 상가/주택 탭, 출처(전체/공매/경매) 필터, 인수위험 제외 토글, 검색
    - 컬럼 머리글 클릭으로 정렬 (휴대폰에서는 카드 보기 + 정렬 드롭다운)
    - 인수위험은 성격별로 나눈다 (onbid_telegram.risk_parts / risk_flags).
      임차인 인수(선순위 임차인 보증금)는 붉은 배경, 기타 인수권리(토지별도등기·유치권·법정지상권 등)는
      보라 배경. 필터도 따로 있다. 미검증·미조회 물건은 주황 글씨
    - 물건명을 누르면 물건별 상세 페이지(site/items/*.html)로 간다. 빌드할 때 같이 만든다.
      상세 페이지: 기본 정보·가격·권리관계·임대차·필요월세 + 우측 외부 링크(지도·로드뷰·네이버부동산·
      토지이음·정부24 건축물대장·인터넷등기소·원본). 파라미터를 못 받는 사이트는 복사할 주소를 같이 보여준다.
      경매 물건은 여기에 임차인현황(명세서 점유자 표, 이름 없음)·매각물건명세서 요약·건축물현황(층별 면적)을
      더한다. 앞의 둘은 court_rights 의 두 캐시(권리분석·물건 상세)에서, 건축물현황은 CSV '건물현황' 에서 읽는다.
    - 사진 (photos.py 의 photo_cache/): 목록은 물건명 왼쪽에 160x120 썸네일 (없으면 빈 자리),
      상세는 480px 사진 격자 + 누르면 크게 보기. 빌드할 때 쓰는 사진만 site/photos/<해시>/ 로 복사한다.
      경매 사진은 사건 단위라 상세에 '같은 사건의 사진' 안내를 단다.
    - 감정평가현황 (court_aee 의 data/court_aee_cache.json): 경매 상세의 건축물현황 다음에 요항표 항목을
      제목·글로 싣는다. 사건 단위라 '같은 사건의 감정평가요항표' 안내를 단다. 위치·교통·이용상태·
      공부와의 차이·기타참고사항은 늘 보이고 나머지는 접어 둔다. 빈 항목('--.')은 빼고, 보여 줄 게 없으면 칸을 띄우지 않는다.
    - 물건명 옆 '🗺 지도': 카카오맵 주소 검색 (onbid_telegram.map_link, 주소를 못 뽑으면 생략)
    - 물건명 옆 '원본↗': 공매는 온비드 물건 상세, 경매는 법원경매 경매사건검색 화면
      (법원경매는 물건별 고정 주소가 없다. onbid_telegram.COURT_CASE_SEARCH_URL 참고.
       대신 목록의 사건번호 옆 '번호 복사' 버튼으로 '고양지원 2025타경63930-1' 같은 전체 사건번호를 복사한다.
       상세의 '법원경매 원본' 칸 복사 버튼은 경매사건검색 입력칸에 넣을 일련번호만 복사한다)

실행
----
    python build_site.py                 가장 최근 날짜
    python build_site.py 2026-10-11      특정 날짜
"""

import hashlib
import json
import re
import shutil
import sys
from collections import Counter
from html import escape
from pathlib import Path
from urllib.parse import quote

import pandas as pd

import bldg_register
import rent_market
import shop_rent
from onbid_collect2 import ASSUMED_WIN_RATE, MIN_PRICE_CAP, MIN_PRICE_MARKUP
import aee_match
import court_aee
import kst
import name_guard
import photos
from pnu import bjd_codes, eum_pnu  # noqa: F401  (tests 가 build_site.eum_pnu 로 부른다)
from court_collect import building_rows
from court_rights import (
    CACHE_PATH as RIGHTS_CACHE_PATH, DETAIL_CACHE_PATH, DXDY_KIND_NAMES, DXDY_RESULT_NAMES, DXDY_SALE, DXDY_SOLD,
    DXDY_UNPAID, DEPOSIT_UNKNOWN, DEPOSIT_UNKNOWN_WARN, OVER_APPRAISAL_WARN, RISK_EARLY_RESIDENT,
    early_residents, item_key, jeonse_lessees, spec_key,
)
RESIDENT_CHECK = "전입세대확인서로 확인 필요"         # '전입 전 거주 의심' 인 물건의 상세페이지에 적는다
LIST_HIDDEN_WARNINGS = (OVER_APPRAISAL_WARN, DEPOSIT_UNKNOWN_WARN)
from onbid_telegram import (
    COURT_CASE_SEARCH_URL,
    OUT_DIR,
    SECTIONS,
    STAMP_RE,
    court_case,
    fmt_floor,
    fmt_man,
    fmt_price,
    is_court,
    is_missing,
    item_link,
    latest_stamp,
    map_address,
    map_link,
    load_section,
    page_id,
    read_csv,
    is_unverified,
    risk_parts,
    short_name,
)

try:
    sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

SITE_DIR = Path(__file__).parent / "site"
ITEMS_DIR = SITE_DIR / "items"      # 물건별 상세 페이지. 빌드마다 지우고 새로 만든다
PHOTOS_SITE_DIR = SITE_DIR / "photos"   # 그날 페이지에 나오는 물건의 사진만. 빌드마다 지우고 새로 복사한다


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
    court = is_court(row)
    case, case_no = "", ""
    if court:
        court_nm, head, case_no, ser = court_case(row)
        case = f"{court_nm} {head}{case_no}-{ser}".strip()

    parts = risk_parts(row)
    if court:
        deadline = fmt_date(row.get("매각기일"))
        price = row.get("최저매각가")
    else:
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
        # 감정가대비 = (가정낙찰가 + 인수보증금) ÷ 감정가. 보증금을 모르면 숫자 없이 '보증금 모름' (정렬은 맨 뒤)
        "apprRatio": appr_ratio(row),
        "apprRatioT": appr_ratio_text(row),
        "failed": 0 if is_missing(failed) else int(failed),
        "deadline": deadline,
        "verdict": "" if is_missing(row.get("판정")) else str(row.get("판정")),
        "riskFlag": bool(row["_위험"]),
        "riskTenant": bool(row["_위험임차인"]),
        "riskRights": bool(row["_위험권리"]),
        "unverified": court and is_unverified(row),
        "tenant": ", ".join(parts["tenant"]),
        "rights": ", ".join(parts["rights"]),
        # 감정가초과매입·인수보증금미상 문구는 목록 셀에 넣지 않는다 (칸이 넓어져 표가 넘친다).
        # 목록에는 '감정가대비' 칸이 같은 내용을 보여주고, 문구는 상세페이지·텔레그램·CSV 경고 칸에 남는다.
        "other": " ".join(t for t in parts["other"] if not t.startswith(LIST_HIDDEN_WARNINGS)),
        "new": str(row.get("신규") or "") == "Y",
        "hold": str(row.get("_보류") or ""),   # 계산 보류 사유 (onbid_telegram.hold_reasons)
        "thumb": (row.get("_사진") or {}).get("thumb", ""),
        **rent_record(row),
        **shop_record(row),
    }


NO_DEPOSIT = "보증금 미포함"


def shop_deposit(row):
    """(인수보증금 문구, 확인된 '없음' 인가). 인수보증금 칸의 0 은 '없음' 일 수도 '모름' 일 수도 있어 주택과 같은 기준으로 가른다.

    2027-01-02 경매 상가 256건: 있음 41 · 모름 29 · 없음 확인 174 · 명세서 미확인 12.
    """
    hold, deposit = rent_market.hold_reason(row), rent_market.deposit_of(row)
    bid = num(row.get("가정낙찰가"))
    if deposit and not bid:
        return f"인수보증금 {fmt_price(deposit)}", False
    words = deposit_text({"인수보증금": deposit or None, "보증금배수": deposit / bid if deposit else None, "보류사유": hold})
    if deposit and hold == rent_market.HOLD_UNKNOWN:
        words += " + 더 있는지 모름"
    clear = not deposit and not hold
    return words + (" (확인)" if clear else ""), clear


def shop_record(row):
    """목록의 '상권 참고' 칸 (상가만). shop 은 정렬용 숫자, 값을 못 내면 None 이라 늘 뒤로 간다."""
    ref = row.get("_상권")
    if ref is None:
        return {"shop": None}
    words, clear = shop_deposit(row)
    return {**shop_value(ref), "shopDep": words, "shopDepOk": clear}


def shop_value(ref):
    if ref["none"]:
        return {"shop": None, "shopNone": ref["none"], "shopName": ref["district"]["상권"] if ref["district"] else ""}
    return {"shop": round(ref["diff"] * 100), "shopName": ref["district"]["상권"], "shopT": shop_rent.diff_text(ref["diff"]),
            "shopEst": ref["estimated"]}


def shop_section(row, stats):
    """상세 페이지 상권 임대료 참고: [(제목, html)]. 상가가 아니면 None. 충족·미달은 적지 않는다."""
    ref = row.get("_상권")
    if ref is None:
        return None
    h = escape
    d = ref["district"]
    words, clear = shop_deposit(row)
    hold = text(rent_market.hold_reason(row))
    deposit = ("인수보증금", f'<strong class="{"" if clear else "warn"}">{h(words.removeprefix("인수보증금 "))}</strong>'
               + (f'<div class="hint">{h(HOLD_NOTES[hold].replace("판정을 보류합니다", "비교값을 그대로 믿으면 안 됩니다"))}</div>' if hold else
                  '<div class="hint">낙찰가와 별도로 떠안는 돈입니다. 위 비교에는 들어 있지 않아 실제 부담은 더 큽니다.</div>' if not clear else ""))
    source = ("출처", f'{h(stats["출처"])}, {h(stats["분기"])}'
              '<div class="hint">상권 전체의 평균이며 이 물건의 시세가 아닙니다. 실제 계약 금액이 아니라 거래 가능한 임대료 추정치입니다. '
              '충족·미달을 판정하지 않고 순위에도 쓰지 않습니다.</div>')
    where = [("상권", f'{h(d["상권"])} <span class="hint-in">(표본 {d["표본호수"]:,}호, 모든 층을 합친 수)</span>')] if d else []
    if ref["none"]:
        return [("참고값", f'<strong>{h(ref["none"])}</strong><div class="hint">{h(shop_rent.NOTES[ref["none"]])}</div>'), deposit, *where, source]
    est = ""
    if ref["estimated"]:
        est = (f' <span class="warn">{shop_rent.ESTIMATED}</span><div class="hint">이 호의 공용면적을 대장에서 찾지 못해 추정한 배율입니다. '
               '실제와 다르면 상권 평균 임대료도 같은 비율로 달라집니다.</div>')
    basement = '<div class="hint">지하 2층 이하도 지하1층 통계를 씁니다.</div>' if ref["floor"] == "지하1층" else ""
    return [
        ("필요월세와 비교", f'{h(d["상권"])} 상권 평균보다 <strong>{h(shop_rent.diff_text(ref["diff"]))}</strong>'
         + f' <span class="warn">{NO_DEPOSIT}</span>'
         + (f' <span class="warn">· {shop_rent.ESTIMATED}</span>' if ref["estimated"] else "")
         + '<div class="hint">낙찰가만으로 계산한 필요월세와 견준 값입니다. 인수보증금을 넣지 않았습니다.</div>'),
        deposit,
        *where,
        ("부동산원 공표값", f'{h(ref["floor"])} ㎡당 월 {ref["unit"]:g}천원 <span class="hint-in">(전유+공용 면적 기준, 보증금을 월세로 환산)</span>{basement}'),
        ("이 면적으로 계산", f'월 {ref["rent"] / 10_000:,.0f}만원 <span class="hint-in">(공표값 × 전유+공용 {ref["contract"]:,.1f}㎡, 이 사이트의 계산)</span>'),
        ("면적 배율", f'전유의 {ref["ratio"]:.2f}배 <span class="hint-in">({h(ref["how"])})</span>{est}'),
        source,
    ]


def rent_record(row):
    """목록의 '월세 시세' 칸."""
    info = rent_info(row.get("_시세"))
    if info is None:
        return {"mkt": None}
    return {"mkt": info["value"], "mktT": info["text"], "mktV": info["full"], "mktBid": info["bid"], "mktDep": info["deposit"], "mktN": info["n"],
            "mktCash": info["cash"], "mktYear": info["year"][0]}


# ---------------------------------------------------------------------------
# 월세 시세 (rent_market 의 data/rent_match_날짜.csv). 주택만. 순위에는 쓰지 않는다.
# ---------------------------------------------------------------------------

CASH_SHORT = "월세 현금만으로는 미달"
RENT_REF = "참고"
NEAR_WORD = "경계"
BASEMENT_NOTE = "지상 거래가 섞여 시세가 높게 잡혔을 수 있음"
HOLD_NOTES = {
    rent_market.HOLD_ONBID: "공매는 매각물건명세서처럼 떠안을 보증금을 확인할 자료가 없습니다. 위험 표시가 없더라도 "
                            "위험이 없다고 확인된 것이 아니어서 판정을 보류합니다.",
    rent_market.HOLD_UNKNOWN: "임차인이 있거나 인수 위험이 있는데 떠안을 보증금이 얼마인지 확인되지 않았습니다. "
                              "0원으로 보면 안 되므로 판정을 보류합니다.",
    rent_market.HOLD_UNVERIFIED: "매각물건명세서를 아직 확인하지 못해 떠안을 보증금이 있는지 모릅니다. 판정을 보류합니다.",
}
YEAR_SHORT = {      # 건축연도를 가리지 못한 까닭 (목록용, 상세용)
    rent_market.YEAR_UNKNOWN: ("연도 미반영", "건축연도를 몰라 신축·구축을 가리지 않고 비교했습니다."),
    rent_market.YEAR_FEW: ("연도 미반영", f"건축연도 ±{rent_market.YEAR_TOL}년인 월세 거래가 {rent_market.MIN_DEALS}건이 안 돼 "
                           "신축·구축을 가리지 않고 비교했습니다."),
}


def load_rent_match(stamp):
    """({(출처, 물건관리번호): 매칭 결과}, 계산한 날짜). 그날 파일이 없으면 가장 최근 것을 쓴다. 아예 없으면 ({}, '')."""
    days = sorted((p.stem[-10:] for p in OUT_DIR.glob("rent_match_????-??-??.csv") if p.stem[-10:] <= stamp), reverse=True)
    for day in days:
        df = read_csv(OUT_DIR / f"rent_match_{day}.csv")
        if df is not None and not df.empty and "보증금포함판정" in df.columns:
            return {(r["출처"], r["물건관리번호"]): {**r, "_날짜": day} for r in df.to_dict("records")}, day
    return {}, ""


def rent_match_of(row, market):
    """이 물건의 매칭 결과. 지난 날짜 결과인데 그 뒤 최저가·인수보증금이 바뀌었으면 판정이 틀리므로 쓰지 않는다.

    그 뒤 보증금을 모르는 물건이 됐는데 판정을 보류하지 않은 결과도 마찬가지다 ('인수보증금 없음' 으로 보인다).
    """
    m = market.get((row["출처"], row.get("물건관리번호")))
    if not m or is_missing(m.get("필요월세")):
        return m
    same_need = abs(float(m["필요월세"]) - (num(row.get("필요월세")) or 0) / 10_000) < 0.11
    same_deposit = (num(m.get("인수보증금")) or 0) == rent_market.deposit_of(row)
    now_unknown = rent_market.hold_reason(row) == rent_market.HOLD_UNKNOWN and is_missing(m.get("보류사유"))
    return m if same_need and same_deposit and not now_unknown else None


def rent_note(stamp, day):
    """머리말에 붙일 전월세 수집 실패 안내. 정상이면 ''."""
    status = load_json(rent_market.STATUS_PATH)
    held = status.get("날짜") == stamp and status.get("유지")
    if not held and day == stamp:
        return ""
    why = f" ({status['사유']})" if held else ""
    return f" · ⚠ 전월세 실거래 수집 실패{why}. " + (f"월세 시세는 {day} 에 계산한 값입니다" if day else "월세 시세를 표시하지 못합니다")


def rent_info(m):
    """매칭 결과 → 화면에 쓸 값. 시세가 없으면 None.

    단독·다가구는 지번이 없고 면적 기준(연면적)도 달라 충족/미달 대신 '참고' 로만 둔다.
    """
    if not m or is_missing(m.get("표본건수")) or not int(m["표본건수"]):
        return None
    def verdict(name, near):
        return m[name] + (f" · {NEAR_WORD}" if text(m.get(near)) == "Y" else "")

    ref = m["유형"] == rent_market.KINDS["SH"]
    value = num(m.get("시세월세"))
    return {
        "value": value,
        "text": "거래 적음" if value is None else f"{value:,.0f}만",
        "full": RENT_REF if ref else verdict("보증금포함판정", "보증금포함경계"),     # 인수보증금 포함 (앞에 크게)
        "bid": "" if ref else verdict("시세판정", "경계"),                            # 낙찰가만 (뒤에 작게)
        "deposit": deposit_text(m),
        "n": int(m["표본건수"]),
        "cash": not ref and m["시세판정"] == "충족" and m["월세액만판정"] == "미달",
        "year": YEAR_SHORT.get(m["건축연도반영"], ("", "")),
    }


def deposit_text(m):
    """'인수보증금 4.6억 (낙찰가의 62.8배)' / '인수보증금 모름' / '인수보증금 미확인' / '인수보증금 없음'"""
    if not is_missing(m.get("인수보증금")):
        times = float(m["보증금배수"])
        return f"인수보증금 {fmt_price(m['인수보증금'])} (낙찰가의 {times:,.0f}배)" if times >= 100 else \
            f"인수보증금 {fmt_price(m['인수보증금'])} (낙찰가의 {times:.1f}배)"
    hold = text(m.get("보류사유"))
    return "인수보증금 " + ("모름" if hold == rent_market.HOLD_UNKNOWN else "미확인" if hold else "없음")


def rent_section(row):
    """상세 페이지 월세 시세: [(제목, html)]. 매칭 결과가 없으면 None."""
    m = row.get("_시세")
    info = rent_info(m)
    if info is None:
        return None
    h = escape
    man = lambda v: "-" if is_missing(v) else f"{float(v):,.1f}만원"  # noqa: E731
    if info["full"] == RENT_REF:
        rows = [("시세 판정",  (f'<span class="warn">{RENT_REF}</span><div class="hint">단독·다가구 실거래는 지번이 없고 면적도 건물 전체가 아닌 '
                '계약면적이라, 필요월세와 견준 충족·미달을 내지 않습니다.</div>'))]
    else:
        hold = text(m.get("보류사유"))
        near = f'<div class="hint">시세와 필요월세의 차이가 {rent_market.NEAR:.0%} 이내라 중앙값 추정 오차로 뒤집힐 수 있습니다.</div>'
        full = f'<strong class="{"" if info["full"] == "충족" else "warn"}">{h(info["full"])}</strong>'
        full += (f'<div class="hint">{h(HOLD_NOTES[hold])}</div>' if hold else
                 f' <span class="hint-in">(필요월세 {man(m["보증금포함필요월세"])})</span>')
        full += near if NEAR_WORD in info["full"] else ""
        bid = f'{h(info["bid"])} <span class="hint-in">(필요월세 {man(m["필요월세"])}, 인수보증금을 넣지 않은 값)</span>'
        bid += near if NEAR_WORD in info["bid"] else ""
        if info["cash"]:
            bid += (f'<div class="warn">{CASH_SHORT}</div>'
                     '<div class="hint">보증금을 월세로 환산해 더해야 필요월세를 넘습니다. 전환율에 기대는 판정입니다.</div>')
        rows = [("보증금 포함 판정", full), ("낙찰가만 판정", bid)]
    rows.append(("인수보증금", h(info["deposit"].removeprefix("인수보증금 "))))
    n_wolse, n_jeonse = int(m["실제월세건수"]), int(m["판정에쓴전세환산건수"])
    sample = f"<strong>{info['n']}건</strong> <span class=\"hint-in\">(실제 월세 {n_wolse}건"
    sample += f" + 전세 환산 {n_jeonse}건)</span>" if n_jeonse else ")</span>"
    scope = f"{m['매칭범위']} ({m['법정동']}) · 전용면적 ±{rent_market.AREA_TOL:.0%} · 최근 {rent_market.MONTHS}개월"
    if m["건축연도반영"] == rent_market.YEAR_USED:
        scope += f" · 건축연도 ±{rent_market.YEAR_TOL}년"
    scope = h(scope)
    if info["year"][1]:
        scope += f'<div class="warn">{h(info["year"][1])}</div>'
    built = "모름" if is_missing(m.get("건축연도")) else f"{int(m['건축연도'])}년 ({m['연도출처']})"
    market = [
        ("시세 월세", ('거래가 적어 금액을 적지 않습니다' if info["value"] is None else f"<strong>{man(m['시세월세'])}</strong>")
         + ' <span class="hint-in">(보증금 0 기준, 거래 중앙값)</span>'),
        ("월세 현금만", man(m.get("월세액_중앙값")) + ' <span class="hint-in">(보증금을 뺀 월세액 중앙값)</span>'),
        ("비교한 거래", sample),
        ("비교 범위", scope),
        ("물건 건축연도", h(built)),
        ("전월세전환율", h(f"연 {float(m['전환율']):g}% ({m['전환율지역']}, {m['전환율기준월']} 기준)")),
        ("주의", '<span class="hint">국토교통부 전월세 실거래가. 층과 지하 여부, 집 상태는 반영하지 않았습니다. 순위에는 쓰지 않습니다.</span>'
         + (f'<div class="warn">{BASEMENT_NOTE}</div>' if text(row.get("지하여부")) == "Y" else "")),
    ]
    return rows + market


def appr_ratio(row):
    """감정가대비 숫자. 보증금을 모르거나 값이 없으면 None."""
    v = row.get("감정가대비")
    if is_missing(v) or str(v).strip() == DEPOSIT_UNKNOWN:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def appr_ratio_text(row):
    v = row.get("감정가대비")
    if not is_missing(v) and str(v).strip() == DEPOSIT_UNKNOWN:
        return "모름"          # 목록 칸 폭을 줄이려고 짧게. 상세페이지는 '보증금 모름' 으로 쓴다
    r = appr_ratio(row)
    return "-" if r is None else f"{r:.2f}배"


_PHOTO_CACHE = {"codes": None, "sets": {}}


def photo_source(row):
    """물건의 사진 캐시 디렉터리 (photos.py). 경매는 사건 단위라 같은 사건의 물건들이 같은 디렉터리를 쓴다."""
    if is_court(row):
        if _PHOTO_CACHE["codes"] is None:
            _PHOTO_CACHE["codes"] = photos.cached_court_codes()
        code = _PHOTO_CACHE["codes"].get(text(row.get("법원")))
        case = text(row.get("사건번호"))
        return photos.court_dir(code, case) if code and case else None
    mng = text(row.get("물건관리번호"))
    return photos.onbid_dir(mng) if mng else None


def photo_set(row):
    """사진을 site/photos/<해시>/ 로 복사하고 {"thumb", "full": [...], "case": 사건 단위?} 를 돌려준다.
    경로는 site/ 기준. 사진이 없으면 None. 사진이 없거나 읽지 못해도 빌드는 계속한다."""
    src = photo_source(row)
    if src is None or not photos.has_photos(src):
        return None
    if src in _PHOTO_CACHE["sets"]:
        return _PHOTO_CACHE["sets"][src]
    result = None
    try:
        meta = json.loads((src / "meta.json").read_text(encoding="utf-8"))
        files = sorted(src.glob("[0-9][0-9].webp"))
        if files:
            # 디렉터리 이름(법원코드_사건번호)에 한글이 있어 주소에는 해시를 쓴다
            name = hashlib.sha1(f"{src.parent.name}/{src.name}".encode()).hexdigest()[:12]
            dst = PHOTOS_SITE_DIR / name
            dst.mkdir(parents=True, exist_ok=True)
            thumb = src / "thumb.webp"
            for f in files + ([thumb] if thumb.exists() else []):
                shutil.copyfile(f, dst / f.name)
            result = {
                "thumb": f"photos/{name}/thumb.webp" if thumb.exists() else "",
                "full": [f"photos/{name}/{f.name}" for f in files],
                "case": meta.get("scope") == "case",
            }
    except (OSError, ValueError) as exc:
        print(f"! 사진 복사 실패 {src.name} ({type(exc).__name__})")
    _PHOTO_CACHE["sets"][src] = result
    return result


def clear_site_photos():
    """지난 빌드의 사진을 지운다. write_details 와 같은 이유로 파일만 지우고 빈 폴더는 지울 수 있을 때만."""
    if not PHOTOS_SITE_DIR.exists():
        return
    for f in PHOTOS_SITE_DIR.rglob("*"):
        if f.is_file():
            f.unlink()
    for d in sorted(PHOTOS_SITE_DIR.glob("*"), reverse=True):
        try:
            d.rmdir()
        except OSError:
            pass


def photo_section(row):
    """상세 페이지 사진 격자. 사진이 없으면 빈 문자열."""
    ps = row.get("_사진")
    if not ps:
        return ""
    h = escape
    note = ('<p class="hint photo-note">같은 사건의 사진입니다. 다른 물건 사진이 섞여 있을 수 있습니다.</p>'
            if ps["case"] else "")
    imgs = "".join(
        f'<button type="button" class="ph" data-i="{i}"><img src="../{h(u, quote=True)}" alt="사진 {i + 1}" loading="lazy"></button>'
        for i, u in enumerate(ps["full"])
    )
    return f'<section class="card"><h2>사진 <small>{len(ps["full"])}장</small></h2>{note}<div class="photos">{imgs}</div></section>'


def build_data(stamp):
    """(목록 페이지용 데이터, [(상세 페이지 id, 섹션 제목, 원본 행)]) 를 만든다."""
    data = {"stamp": stamp, "sections": []}
    details, used = [], set()
    market, day = load_rent_match(stamp)
    data["rentNote"] = rent_note(stamp, day)
    data["shopSource"] = f"{SHOP['출처']}, {SHOP['분기']}" if SHOP else ""
    for slug, title, rank_col, _ in SECTIONS:
        df = load_section(slug, stamp)
        records = []
        shops = [r for _, r in df.iterrows()] if slug == "commercial" else []
        buildings = shop_rent.building_ratios(shops, CACHES.get("bldg") or {})
        for _, r in ([] if df.empty else df.iterrows()):
            r = r.copy()
            r["_page"] = page_id(r, used)
            r["_사진"] = photo_set(r)
            r["_시세"] = rent_match_of(r, market) if slug == "residential" else None
            r["_상권"] = shop_rent.reference(r, SHOP, CACHES.get("bldg") or {}, buildings) if slug == "commercial" else None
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

# 경매 가정낙찰가 설명. onbid_collect2.assumed_bid_price 의 상수에서 만든다 (공식을 바꾸면 같이 바뀐다).
# 2026-12-12 상한 추가 전 문구 '최저가×1.05 와 감정가×70% 중 큰 값' 이 남아 있던 것을 고쳤다.
BID_FORMULA = (f"최저가×{MIN_PRICE_MARKUP:g} 와 감정가×{ASSUMED_WIN_RATE:.0%} 중 큰 값. "
               f"단 감정가×{ASSUMED_WIN_RATE:.0%} 는 최저가×{MIN_PRICE_CAP:g} 을 넘지 않게")

# 외부 사이트 (2026-12 확인)
#   - 카카오맵: /link/search/검색어 는 카카오 공식 URL 스킴. 이 프로젝트가 텔레그램에서도 쓴다.
#   - 로드뷰: /link/roadview/위도,경도 는 좌표가 있어야 하는데 좌표를 구하려면 API 키가 필요하다.
#     그래서 주소 검색 지도로 보낸다. 지도에 뜨는 주소 말풍선의 로드뷰 아이콘을 누르면 열린다 (2026-12-13 확인).
#   - 복사할 내용이 있는 링크는 누르는 순간 그 내용을 클립보드에 넣는다. 사이트에서 Ctrl+V 한 번이면 된다.
#   - 토지이음: 토지이용계획 열람 화면(luLandDet.jsp)에 pnu 를 붙여 보내면 조회 결과가 바로 뜬다
#     (2026-12-13 브라우저로 확인). 온비드 PNU 는 필지구분을 바꿔야 한다 (eum_pnu 참고).
#     PNU 가 없으면 열람 첫 화면으로 보내고, 같은 화면의 주소 검색창에 붙여 넣게 한다.
#   - 네이버부동산: 메인으로 보내고 지역명을 복사하게 한다. 검색어를 받는 주소가 없다.
#     m.land.naver.com/search/result/검색어 는 실패한 방식이니 다시 시도하지 말 것. 지번·시구동·동 이름
#     모두 "검색 결과 없음" 이 나왔다 (2026-12-29 배포 후 사용자가 눌러 확인).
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


# ---- 출력 직전 이름 가림 ---------------------------------------------------------
# 저장본(court CSV·물건 상세 캐시)이 수집 단계 마스킹을 빠져나가 실명을 담고 있어도 페이지로는
# 내보내지 않도록, 자유 기재란(물건비고·최선순위 설정·인수되는 권리·비고란)을 쓰기 직전에 한 번 더 가린다.
# 규칙은 name_guard.mask_names_output 한 곳에만 둔다 (수집·권리분석이 저장 직전에 쓰는 것과 같다).
def mask_out(s):
    """자유 기재란을 페이지에 쓰기 직전에 이름처럼 보이는 부분을 '○○○' 로 바꾼다."""
    if not s:
        return s
    return name_guard.mask_names_output(str(s))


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


def load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# 경매 물건 상세용 캐시 (court_rights). main 에서 한 번 읽는다.
CACHES = {"rights": {}, "detail": {}, "aee": {}, "bldg": {}}
SHOP = shop_rent.load()     # 부동산원 상권 임대료·경계 (분기마다 손으로 갱신)


def court_spec(row):
    """(명세서 요약 dict 또는 None, 점유자 목록 또는 None). 점유자 목록은 명세서 PDF 를 읽은 물건만 있다."""
    try:
        entry = CACHES["detail"].get(item_key(row)) or {}
    except (KeyError, TypeError, ValueError):
        return None, None
    spec = entry.get("spec")
    key = spec_key(spec)
    if not key:
        return None, None
    occupants = (CACHES["rights"].get(key) or {}).get("점유자")
    return spec, occupants


def fmt_ymd(v):
    """20230407 → '2023-04-07'. 없으면 '-'."""
    d = "".join(c for c in str(v or "") if c.isdigit())
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) >= 8 else "-"


def table_html(head, body, cls=""):
    """head: [머리글], body: [[칸 HTML]]. 칸 값은 이미 이스케이프돼 있어야 한다."""
    return (f'<div class="tw"><table class="t {cls}"><thead><tr>' + "".join(f"<th>{escape(x)}</th>" for x in head)
            + "</tr></thead><tbody>" + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in body)
            + "</tbody></table></div>")


def schedule_section(row, stamp):
    """기일내역: 상세 캐시의 기일내역(dxdy) 전체를 회차 / 기일 / 최저가 / 결과 표로. 기일내역이 없으면 None.

    경매지가 늘 보여주는 표다. 매각 → 대금 미납 뒤 같은 최저가로 다시 시작하는 재매각도 여기서 보인다.
    코드·날짜·금액뿐이라 이름이 들어갈 칸이 없다.
    """
    try:
        rows = (CACHES["detail"].get(item_key(row)) or {}).get("dxdy")
    except (KeyError, TypeError, ValueError):
        return None
    if not rows:
        return None
    today = "".join(c for c in str(stamp) if c.isdigit())
    body, n = [], 0
    for r in rows:
        kind, rslt = r.get("kind"), r.get("rslt")
        when = escape(fmt_dt(f"{r.get('ymd') or ''}{r.get('hm') or ''}"))
        if kind == DXDY_SALE:
            n += 1
            label = f"{n}회"
            price = escape(fmt_won(r.get("price"))) if r.get("price") else ""
        else:
            label = f'<span class="hint-in">{escape(DXDY_KIND_NAMES.get(kind, kind or ""))}</span>'
            price = ""
        if rslt:
            result = escape(DXDY_RESULT_NAMES.get(rslt, rslt))
            if rslt == DXDY_SOLD and r.get("amt"):
                ratio = f" · 최저가의 {r['amt'] / r['price']:.2f}배" if r.get("price") else ""
                result += f' <span class="hint-in">{escape(fmt_won(r["amt"]))}{ratio}</span>'
            if rslt == DXDY_UNPAID:
                result = f'<span class="risk">{result}</span>'
        elif kind == DXDY_SALE and (r.get("ymd") or "") >= today:
            result = "<strong>예정</strong>"
        else:
            result = ""
        body.append([label, when, price, result])
    return table_html(["회차", "기일", "최저가", "결과"], body, "dxdy")


def tenant_section(spec, occupants):
    """임차인현황: 명세서 점유자 표를 전입·확정·보증금·배당요구·대항력으로. 이름은 캐시에도 없다."""
    if spec is None:
        return '<p class="hint">매각물건명세서가 아직 없거나 조회 전입니다. 법원경매 원본의 현황조사서를 확인하세요.</p>'
    if occupants is None:
        return '<p class="hint">명세서는 있지만 점유자 표를 아직 읽지 않았습니다 (다음 수집 때 채워집니다).</p>'
    senior = spec.get("최선순위일자")
    if not occupants:
        return '<p>명세서상 조사된 임차인이 없습니다.</p>'
    flags = {"주거점유자": "주거점유자 (임차인 여부 불명)", "임차인정보불명": "임차인 정보 불명"}
    holders = jeonse_lessees(occupants, senior, spec.get("최선순위"))
    early = early_residents(occupants, senior, spec.get("최선순위"))
    body = []
    for o in sorted(occupants, key=lambda o: o.get("전입") or 99999999):
        move_in = o.get("전입")
        if o in holders:        # 전입이 최선순위보다 늦어도 '없음' 이라고 하면 안 된다
            power = '<span class="risk">주의 (전세권 겸 임차인 의심)</span>'
        elif o in early:
            power = '<span class="risk">주의 (전입 전 거주 의심)</span>'
        elif senior is None or move_in is None:
            power = '<span class="warn">판단 불가</span>'
        elif move_in < senior:
            power = '<span class="risk">있음</span>'
        else:
            power = "없음"
        claim = fmt_ymd(o.get("배당요구"))
        deadline = spec.get("배당요구종기")
        if o.get("배당요구") and deadline and o["배당요구"] > deadline:
            claim += ' <span class="warn">(종기 후)</span>'
        note = " · ".join(filter(None, [flags.get(o.get("플래그"), ""), RESIDENT_CHECK if o in early else ""]))
        body.append([escape(fmt_ymd(move_in)), escape(fmt_ymd(o.get("확정"))),
                     escape(fmt_won(o.get("보증금"))) if o.get("보증금") else "-", claim, power,
                     f'<span class="warn">{escape(note)}</span>' if note else ""])
    basis = f"등기 최선순위 {fmt_ymd(senior)}" if senior else "최선순위 설정일을 읽지 못함"
    return (table_html(["전입(사업자등록)", "확정일자", "보증금", "배당요구", "대항력", "비고"], body, "tenants")
            + f'<p class="hint">대항력: 전입일이 {escape(basis)} 보다 빠르면 있음. 명세서 작성일 {escape(fmt_ymd(spec.get("작성일")))} 기준이며, '
              '한 점유자의 여러 행(등기·현황조사·권리신고)은 합쳤습니다. 이름은 싣지 않습니다.</p>')


def spec_rows(spec):
    """매각물건명세서 요약 [(항목, 값 HTML)]."""
    h = escape

    def para(v, empty="해당 없음", cls=""):
        if not v:
            return empty
        body = h(mask_out(v)).replace("\r\n", "<br>").replace("\n", "<br>")
        return f'<span class="{cls}">{body}</span>' if cls else body

    return [
        ("명세서 작성일", h(fmt_ymd(spec.get("작성일")))),
        ("최선순위 설정", para(spec.get("최선순위"), "-")),
        ("배당요구종기", h(fmt_ymd(spec.get("배당요구종기")))),
        ("인수되는 권리", para(spec.get("인수권리"), cls="rights")),
        ("지상권 개요", para(spec.get("지상권"), cls="rights")),
        ("비고란", para(spec.get("비고"), "없음")),
    ]


def building_section(raw):
    """건축물현황: CSV '건물현황' 원문 → 구조·용도 + 층별 면적 표."""
    blocks = [b for b in str(raw or "").split("\n\n") if b.strip()]
    if not blocks:
        return '<p class="hint">목록에 건물 내역이 없습니다.</p>'
    out = []
    for block in blocks:
        desc, rows = building_rows(block)
        if desc:
            out.append(f'<p class="bdesc">{"<br>".join(escape(d) for d in desc)}</p>')
        if rows:
            body = [[escape(r["구분"]), escape(f"{r['면적']:,.2f}㎡"), escape(f"{r['면적'] / PYEONG:,.1f}평"),
                     '<span class="hint-in">합계 제외</span>' if r["제외"] else ""] for r in rows]
            total = sum(r["면적"] for r in rows if not r["제외"])
            if len(rows) > 1:
                body.append(["<strong>합계</strong>", f"<strong>{total:,.2f}㎡</strong>",
                             f"<strong>{total / PYEONG:,.1f}평</strong>", ""])
            out.append(table_html(["층·구분", "면적", "평", "비고"], body, "bldg"))
    return "".join(out)


# 건축물대장 (bldg_register 의 data/bldg_register_cache.json). 호실을 확정하지 못하면 건물 전체만 보여 준다.
BLDG_REASON_NOTES = {
    "호 없음": "물건명에 호실이 없어 건물 전체(표제부)를 보여 줍니다.",
    "여러 호": "여러 호실을 묶은 물건이라 호실은 맞추지 않고 건물 전체(표제부)를 보여 줍니다.",
    "전유부 없음": "구분소유가 아닌 건물(일반건축물)이라 전유부가 없습니다. 건물 전체(표제부)입니다.",
    "못 찾음": "전유부에서 이 호실을 확정하지 못해 건물 전체(표제부)만 보여 줍니다.",
    "여럿": "전유부에서 이 호실을 확정하지 못해 건물 전체(표제부)만 보여 줍니다.",
}
BLDG_LIST_MAX = 10


def fmt_area(v):
    return f"{v:,.2f}㎡ ({v / PYEONG:,.1f}평)"


def bldg_rows(t, stamp):
    """표제부 하나 → [(항목, html)]. 값이 없거나 0 인 칸은 뺀다 (승강기·주차는 0 도 보여 준다)."""
    h = escape
    rows = []
    name = " ".join(x for x in (mask_out(t.get("건물명")), mask_out(t.get("동"))) if x)
    if name:
        rows.append(("건물", h(name)))
    if t.get("사용승인일"):
        years = int(stamp[:4]) - int(t["사용승인일"][:4])
        rows.append(("사용승인일", f'{h(t["사용승인일"])} <span class="hint-in">({years}년차)</span>'))
    struct = t.get("구조") or t.get("구조상세")
    if struct:
        extra = t.get("구조상세") if t.get("구조상세") and t.get("구조상세") != struct else ""
        rows.append(("주구조", h(struct) + (f' <span class="hint-in">({h(mask_out(extra))})</span>' if extra else "")))
    if t.get("주용도"):
        extra = t.get("용도상세") if t.get("용도상세") and t.get("용도상세") != t.get("주용도") else ""
        rows.append(("주용도", h(t["주용도"]) + (f' <span class="hint-in">({h(mask_out(extra))})</span>' if extra else "")))
    floors = [f"지상 {t['지상']}층" if t.get("지상") else "", f"지하 {t['지하']}층" if t.get("지하") else ""]
    if any(floors):
        rows.append(("층수", " · ".join(f for f in floors if f)))
    if t.get("연면적"):
        rows.append(("연면적", fmt_area(t["연면적"])))
    if t.get("대지면적"):
        rows.append(("대지면적", fmt_area(t["대지면적"])))
    ratio = [f"건폐율 {t['건폐율']:g}%" if t.get("건폐율") else "", f"용적률 {t['용적률']:g}%" if t.get("용적률") else ""]
    if any(ratio):
        rows.append(("건폐율·용적률", " · ".join(r for r in ratio if r)))
    units = [f"{t[k]:,}{u}" for k, u in (("세대", "세대"), ("가구", "가구"), ("호", "호")) if t.get(k)]
    if units:
        rows.append(("세대·호수", " · ".join(units)))
    if t.get("승용승강기") is not None or t.get("비상승강기") is not None:
        ride, emg = t.get("승용승강기") or 0, t.get("비상승강기") or 0
        rows.append(("승강기", "없음" if not ride and not emg else
                     " · ".join(x for x in (f"승용 {ride}대" if ride else "", f"비상용 {emg}대" if emg else "") if x)))
    if t.get("주차") is not None:
        rows.append(("주차대수", f"{t['주차']:,}대" + ("" if t["주차"] else
                     ' <span class="hint-in">(이 동 표제부 기준. 단지 주차장은 따로 잡혀 있을 수 있음)</span>')))
    if t.get("내진설계"):
        rows.append(("내진설계", h(t["내진설계"])))
    return rows


def bldg_area_rows(row, found):
    """이 호실의 전유·공용면적과 목록 평수 대조. 호실을 확정하지 못했으면 []. 경고·순위에는 쓰지 않는다."""
    area = found.get("area")
    if found.get("unit") is None or not area:
        return []
    own, shared = area
    if not own:
        return [("전유면적", '<span class="hint-in">전유공용면적 조회에 이 호실의 전유 면적이 없습니다.</span>')]
    rows = [("전유면적", fmt_area(own))]
    if shared:
        rows.append(("공용면적", fmt_area(shared) + f' <span class="hint-in">(공급 {own + shared:,.2f}㎡)</span>'))
    check = bldg_register.area_check(row, found)
    if check:
        csv, reg, diff = check
        note = (f"목록과 {diff:.0%} 다름 — 평당 값은 목록 평수로 계산돼 있습니다"
                if diff >= bldg_register.AREA_DIFF else "목록과 같음" if diff < 0.01 else f"차이 {diff:.0%}")
        rows.append(("목록 평수 대조", f"목록 {csv:,.1f}평 · 대장 {reg:,.1f}평 "
                                     f'<span class="hint-in">({escape(note)})</span>'))
    return rows


def bldg_section(row, stamp):
    """건축물대장: 표제부(+ 전유부로 확정한 호실). 캐시에 없으면 None (칸을 띄우지 않는다)."""
    found = bldg_register.lookup(CACHES["bldg"], row)
    if found is None:
        return None
    h = escape
    entry, unit, title = found["entry"], found["unit"], found["title"]
    if not entry.get("titles"):
        return f'<p class="hint">건축물대장에서 이 지번의 건물을 찾지 못했습니다 ({h(entry["fetched"])} 조회).</p>'
    out = []
    if unit is not None:
        ho = mask_out(unit[1])
        ho = ho if not ho or ho.endswith("호") else ho + "호"
        where = " ".join(x for x in (mask_out(unit[0]), ho) if x)
        floor = f"{unit[2]} {unit[3]}층" if unit[3] is not None else unit[2]
        out.append(f'<p class="hint">전유부에서 이 호실을 찾았습니다: <strong>{h(where)}</strong> ({h(floor)})</p>')
    else:
        out.append(f'<p class="hint">{h(BLDG_REASON_NOTES.get(found["reason"], ""))}</p>')
    unit_rows = bldg_area_rows(row, found)
    if unit_rows:
        out.append("<dl>" + "".join(f"<dt>{h(k)}</dt><dd>{v}</dd>" for k, v in unit_rows) + "</dl>")
    if title is not None:
        out.append("<dl>" + "".join(f"<dt>{h(k)}</dt><dd>{v}</dd>" for k, v in bldg_rows(title, stamp)) + "</dl>")
    else:
        main = found["main"]
        out.append(f'<p class="hint">이 지번에 주건축물이 {len(main)}동 있어 어느 동인지 정하지 못했습니다.</p>')
        body = [[h(mask_out(t.get("동")) or mask_out(t.get("건물명")) or "-"), h(t.get("주용도") or "-"),
                 h(" / ".join(x for x in (f"지상 {t['지상']}" if t.get("지상") else "",
                                         f"지하 {t['지하']}" if t.get("지하") else "") if x) or "-"),
                 h(f"{t['연면적']:,.2f}㎡" if t.get("연면적") else "-"), h(t.get("사용승인일") or "-")]
                for t in main[:BLDG_LIST_MAX]]
        out.append(table_html(["동", "주용도", "층수", "연면적", "사용승인일"], body, "bldg"))
        if len(main) > BLDG_LIST_MAX:
            out.append(f'<p class="hint">외 {len(main) - BLDG_LIST_MAX}동</p>')
    parts = "표제부·전유부·전유공용면적" if found.get("area") else "표제부·전유부"
    out.append(f'<p class="hint">건축HUB 건축물대장 {parts} · {h(entry["fetched"])} 조회. '
               '위반건축물 여부는 이 자료에 없어 정부24 건축물대장에서 확인하세요.</p>')
    return "".join(out)


# 늘 보이는 요항표 항목 (이 순서로 앞에 둔다). 나머지는 접어 두고 원래 순번대로 뒤에 붙인다.
#   위치 및 주위환경, 교통상황, 이용상태, 공부와의 차이, 기타참고사항(임대관례 및 기타)
#   공장 요항표의 '기타참고사항'(00083027)은 화면 제목이 같아 같은 자리에 둔다.
AEE_SHOWN = ["00083001", "00083003", "00083006", "00083014", "00083026", "00083027"]
# 내용이 이것뿐이면 줄을 만들지 않는다 ('--.', '-', '해당없음' …)
AEE_EMPTY_RE = re.compile(r"[\s\-.·~]*(?:해당\s*(?:사항)?\s*없음)?[\s\-.·~]*")


AEE_NOT_FOUND = "이 물건의 요항표를 찾지 못했습니다"


def aee_title(it):
    """화면에 쓰는 제목: 코드표 제목에서 괄호 부분을 뗀다 ('기타참고사항(임대관례 및 기타)' → '기타참고사항').
    저장본의 제목은 그대로 둔다."""
    title = court_aee.ITEM_NAMES.get(str(it.get("항목"))) or text(it.get("제목")) or str(it.get("항목"))
    return re.sub(r"\s*\([^()]*\)", "", title).strip() or title


def aee_section(row):
    """감정평가현황: 같은 사건의 감정평가요항표. 보여 줄 항목이 없으면 None (칸을 띄우지 않는다).

    표(토지·구분건물·공장 …)마다 처음 나온 순서로 묶는다. 묶음 안에서는 AEE_SHOWN 순서로 늘 보이는 항목을
    앞에 두고, 나머지는 순번 순서로 뒤에 붙여 접어 둔다. 내용이 '--.'·'해당없음' 뿐인 항목은 뺀다.
    글은 저장할 때 가렸지만 페이지에 쓰기 직전에 mask_out 으로 한 번 더 가린다.
    한 사건에 여러 물건의 설명이 섞여 있으면 aee_match 가 이 물건 부분만 고른다. 맞는 부분이 없으면
    틀린 설명 대신 AEE_NOT_FOUND 한 줄만 보여 준다."""
    try:
        entry = CACHES["aee"].get(court_aee.case_key(row["법원"], row["사건번호"])) or {}
    except (KeyError, TypeError):
        return None
    items = []
    for it in entry.get("items") or []:
        if not isinstance(it, dict):
            continue
        body = mask_out(text(it.get("글")))
        if not body or AEE_EMPTY_RE.fullmatch(body):
            continue
        items.append((it, body))
    if not items:
        return None
    items, picked = aee_match.pick(items, row)
    items = [(it, body) for it, body in items if not AEE_EMPTY_RE.fullmatch(body)]
    if not items:
        return f'<p class="hint">{AEE_NOT_FOUND}</p>'
    h = escape

    def order(pair):
        it = pair[0]
        code = str(it.get("항목"))
        seq = it.get("순번") if isinstance(it.get("순번"), int) else 9999
        return (AEE_SHOWN.index(code), seq) if code in AEE_SHOWN else (len(AEE_SHOWN), seq)

    tables = list(dict.fromkeys(str(it.get("표")) for it, _ in items))
    blocks, hidden = [], 0
    for table in tables:
        rows = sorted((pair for pair in items if str(pair[0].get("표")) == table), key=order)
        if len(tables) > 1:
            blocks.append(f'<h3 class="aee-t">{h(court_aee.TABLE_NAMES.get(table, "감정평가요항표"))}</h3>')
        dl = []
        for it, body in rows:
            shown = str(it.get("항목")) in AEE_SHOWN
            hidden += not shown
            cls = "pin" if shown else "fo"
            dl.append(f'<dt class="{cls}">{h(aee_title(it))}</dt><dd class="{cls}">{h(body).replace(chr(10), "<br>")}</dd>')
        blocks.append("<dl>" + "".join(dl) + "</dl>")
    toggle = (f'<button type="button" class="aee-tg" data-n="{hidden}" hidden>나머지 {hidden}개 항목 펼치기</button>'
              if hidden else "")
    one = "" if len(tables) > 1 else f' · {h(court_aee.TABLE_NAMES.get(tables[0], "감정평가요항표"))}'
    note = ("같은 사건의 감정평가요항표 중 이 물건에 해당하는 부분입니다." if picked == "picked"
            else "같은 사건의 감정평가요항표입니다.")
    # 접기는 스크립트가 건다 (스크립트가 없으면 다 보인다). 펼치기 버튼도 그때 보인다.
    return (f'<div class="aee"><p class="hint aee-note">{note}{one}</p>'
            + "".join(blocks) + toggle + "</div>")


def detail_rows(row, stamp=""):
    """상세 페이지 본문: [(제목, [(항목, 값 HTML)] 또는 본문 HTML)]."""
    court = is_court(row)
    h = escape
    spec, occupants = court_spec(row) if court else (None, None)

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
    if not is_missing(row.get("토지면적")):
        basic.append(("토지면적", h(fmt_area(row.get("토지면적")))))
    elif not is_missing(row.get("대지권면적")):
        basic.append(("토지면적 (대지권)", h(fmt_area(row.get("대지권면적")))))
    elif court and "대지권미등기" in text(row.get("경고")):
        basic.append(("토지면적", '<span class="warn">대지권 미등기</span>'))
    elif court and "건물만" in text(row.get("경고")):
        basic.append(("토지면적", '<span class="warn">건물만 매각 (토지 제외)</span>'))
    else:
        basic.append(("토지면적", "-"))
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
    unpaid = row.get("대금미납횟수")
    if court and not is_missing(unpaid) and int(float(unpaid)) > 0:
        sold = row.get("낙찰횟수")
        sold_txt = "" if is_missing(sold) else f"낙찰 {int(float(sold))}회 · "
        price.append(("낙찰·미납 이력", f'<span class="risk">{sold_txt}대금 미납 {int(float(unpaid))}회</span>'
                      '<div class="hint">낙찰자가 입찰보증금을 포기하고 대금을 내지 않았습니다. 아래 기일내역을 보세요.</div>'))
    if court:
        price.append(("매각기일", h(fmt_dt(row.get("매각기일")))))
        if text(row.get("매각장소")):
            price.append(("매각장소", h(text(row.get("매각장소")))))
    else:
        price.append(("입찰기간", h(f"{fmt_dt(row.get('입찰시작'))} ~ {fmt_dt(row.get('입찰마감'))}")))
    if text(row.get("상태")):
        price.append(("진행상태", h(text(row.get("상태")))))

    rights = []
    parts = risk_parts(row)
    check = text(row.get("권리확인"))
    unchecked = court and check in ("미검증", "미조회", "")
    if court:
        label = {"명세서": "매각물건명세서 확인", "미검증": "미검증 (명세서 작성 전, 현황조사서만 확인)",
                 "미조회": "미조회 (명세서 작성 전이거나 아직 조회 안 함)"}.get(check, check or "권리분석 전")
        rights.append(("권리확인", f'<span class="{"warn" if check in ("미검증", "미조회") else ""}">{h(label)}</span>'))

    def risk_cell(items, flagged, cls):
        if items:
            return f'<span class="{cls if flagged else "warn"}">{h(", ".join(items))}</span>'
        return '<span class="warn">판단 안 됨</span>' if unchecked else "없음"

    rights.append(("임차인 인수위험", risk_cell(parts["tenant"], bool(row.get("_위험임차인")), "risk")))
    rights.append(("기타 인수권리", risk_cell(parts["rights"], bool(row.get("_위험권리")), "rights")))
    early = RISK_EARLY_RESIDENT in text(row.get("인수위험"))
    if early:
        rights.append(("전입 확인", f'<span class="risk">{RESIDENT_CHECK}</span>'
                       '<div class="hint">확정일자는 최선순위보다 빠른데 전입일은 늦은 임차인이 있습니다. '
                       '전입 전부터 살았다면 보증금을 떠안을 수 있습니다.</div>'))
    if text(row.get("인수위험")) == "권리 미확인(조회 실패)":
        rights.append(("조회", '<span class="risk">권리 미확인 (조회 실패)</span>'))
    deposit = row.get("인수보증금")
    known = not is_missing(deposit) and float(deposit) > 0
    if early:       # 확인된 금액이 있어도 그것이 전부가 아닐 수 있다
        rights.append(("인수보증금", f'<span class="warn">{DEPOSIT_UNKNOWN}</span>'
                       + (f' <span class="hint-in">(확인된 선순위 임차인 {h(fmt_won(deposit))})</span>' if known else "")))
    else:
        rights.append(("인수보증금", h(fmt_won(deposit)) if known else ("-" if is_missing(deposit) else "0원")))
    if court and not is_missing(row.get("선순위임차인수")):
        rights.append(("선순위 임차인", f"{int(float(row.get('선순위임차인수')))}명"))
    if text(row.get("등기최선순위일자")) and spec is None:
        rights.append(("최선순위 설정일", h(fmt_dt(row.get("등기최선순위일자")))))
    if not court and text(row.get("등기권리종류")):
        rights.append(("등기 권리", h(text(row.get("등기권리종류")))))
    if not court and text(row.get("등기현황")):
        rights.append(("등기 현황", "<br>".join(h(p) for p in unmask(row.get("등기현황")))))
    other = [t for t in parts["other"] if t not in ("미검증", "미조회", "권리 미확인(조회 실패)")]
    if other:
        rights.append(("기타 주의", f'<span class="warn">{h(" ".join(other))}</span>'))
    if text(row.get("명도책임")):
        rights.append(("명도책임", h(text(row.get("명도책임")))))
    if text(row.get("배분요구종기")) and spec is None:
        rights.append(("배당(배분)요구종기", h(text(row.get("배분요구종기")))))
    if court and text(row.get("명세서작성일")) and spec is None:
        rights.append(("명세서 작성일", h(fmt_dt(row.get("명세서작성일")))))
    if court and text(row.get("물건비고")):
        rights.append(("물건비고", h(mask_out(text(row.get("물건비고")))).replace("\r\n", "<br>").replace("\n", "<br>")))

    lease = []
    if not court:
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
    if court and "실질매입가" in row and not is_missing(row.get("실질매입가")):
        real = row.get("실질매입가")
        unknown = str(real).strip() == DEPOSIT_UNKNOWN
        rent.append(("실질매입가", ('<span class="warn">보증금 모름</span>'
                                   '<div class="hint">임차인 인수 위험이 있는데 인수보증금을 알 수 없습니다. 0원으로 보면 안 됩니다.</div>')
                     if unknown else h(fmt_won(real)) + ' <span class="hint-in">(가정낙찰가 + 인수보증금)</span>'))
        r = appr_ratio(row)
        if unknown:
            rent.append(("감정가대비", '<span class="warn">보증금 모름</span>'))
        elif r is not None:
            cls = "risk" if r > 1 else ""
            note = " · 감정가보다 비싸게 사는 셈" if r > 1 else ""
            rent.append(("감정가대비", f'<span class="{cls}">{r:.2f}배{note}</span>'))
    if court:
        rent.append(("계산 기준가", h(fmt_won(row.get("가정낙찰가"))) +
                     f' <span class="hint-in">({BID_FORMULA})</span>'))
    else:
        if not is_missing(row.get("실제수익률(%)")):
            rent.append(("실제수익률", f"{float(row.get('실제수익률(%)')):.2f}%"))
        if text(row.get("판정")):
            rent.append(("판정", h(text(row.get("판정")))))

    bldg = bldg_section(row, stamp or kst.today())
    tail = [("수익성 (필요월세)", rent)]
    market = rent_section(row)
    if market:
        tail.append(("월세 시세 (전월세 실거래)", market))
    shop = shop_section(row, SHOP)
    if shop:
        tail.append(("상권 임대료 참고", shop))
    if court:
        sections = [("기본 정보", basic), ("가격·일정", price)]
        schedule = schedule_section(row, stamp)
        if schedule:
            sections.append(("기일내역", schedule))
        sections += [("권리관계", rights), ("임차인현황", tenant_section(spec, occupants))]
        if spec is not None:
            sections.append(("매각물건명세서", spec_rows(spec)))
        sections.append(("건축물현황", building_section(row.get("건물현황"))))
        aee = aee_section(row)
        if aee:
            sections.append(("감정평가현황", aee))
        if bldg:
            sections.append(("건축물대장", bldg))
        return sections + tail
    sections = [("기본 정보", basic), ("가격·일정", price), ("권리관계", rights), ("임대차", lease)]
    if bldg:
        sections.append(("건축물대장", bldg))
    return sections + tail


# 토지이음·건축물대장용 PNU 는 pnu.py 가 만든다 (출처마다 필지구분 체계가 다르다).


def detail_links(row):
    """우측 외부 링크: [(이름, 주소, 설명, 복사할 문자열)]."""
    court = is_court(row)
    full = text(row.get("물건명"))
    addr = map_address(row) or full          # 지번·도로명 주소. 못 뽑으면 물건명 전체
    region = " ".join(text(row.get(c)) for c in ("시군구", "읍면동") if text(row.get(c)))
    pnu = eum_pnu(row)
    # 건축물대장 칸이 없거나, 칸은 있어도 건물을 못 찾았다는 안내뿐이면 정부24 에서 직접 찾게 한다.
    bldg = bldg_register.lookup(CACHES["bldg"], row)
    if bldg is not None and bldg["entry"].get("titles"):
        gov24_note = "정부24는 로그인이 필요해 바로 갈 수 없습니다. 주요 내용은 이 페이지 '건축물대장' 칸에 있습니다."
    else:
        gov24_note = "로그인 후 주소 검색에 붙여 넣으세요."

    links = [
        ("카카오맵", KAKAO_SEARCH + quote(addr), "주소 검색 결과로 이동", ""),
        ("로드뷰", KAKAO_SEARCH + quote(addr),
         "주소 검색 지도로 갑니다. 지도의 주소 말풍선에서 가운데 로드뷰 아이콘을 누르면 그 자리 로드뷰가 열립니다.", ""),
        ("네이버부동산", NAVER_LAND_MAIN,
         "바로 가는 주소가 없습니다. 지역명이 복사되니 검색창에 붙여 넣으세요.", region or addr),
    ]
    if len(pnu) == 19:
        links.append(("토지이용계획 (토지이음)", EUM_LAND_URL + pnu,
                      "필지번호(PNU)로 조회. 자동 조회가 안 되면 화면의 주소 검색에 붙여 넣으세요.", addr))
    else:
        links.append(("토지이용계획 (토지이음)", EUM_MAIN, "주소 검색에 붙여 넣으세요.", addr))
    links += [
        ("건축물대장 (정부24)", GOV24_BLDG_URL, gov24_note, full),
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
    court = is_court(row)
    h = escape
    flags = []
    if bool(row.get("_위험임차인")):
        flags.append('<span class="flag f-risk">임차인 인수</span>')
    if bool(row.get("_위험권리")):
        flags.append('<span class="flag f-rights">기타 인수권리</span>')
    if court and is_unverified(row):
        flags.append(f'<span class="flag f-warn">{h(text(row.get("권리확인")))}</span>')
    if text(row.get("신규")) == "Y":
        flags.append('<span class="flag f-new">NEW</span>')
    if text(row.get("_보류")):
        flags.append(f'<span class="flag f-warn">계산 보류: {h(text(row.get("_보류")))}</span>')

    sections = "".join(
        f'<section class="card"><h2>{h(title)}</h2>' +
        (rows if isinstance(rows, str) else
         "<dl>" + "".join(f"<dt>{h(k)}</dt><dd>{v}</dd>" for k, v in rows) + "</dl>") +
        "</section>"
        for title, rows in detail_rows(row, stamp)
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
            .replace("__PHOTOS__", photo_section(row))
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

    CACHES["rights"] = load_json(RIGHTS_CACHE_PATH)
    CACHES["detail"] = load_json(DETAIL_CACHE_PATH)
    CACHES["aee"] = load_json(court_aee.AEE_CACHE_PATH)
    CACHES["bldg"] = load_json(bldg_register.CACHE_PATH)
    clear_site_photos()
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

    note += escape(data.pop("rentNote", ""))
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = TEMPLATE.replace("__NO_DEPOSIT__", NO_DEPOSIT).replace("__DATA__", payload).replace("__STAMP__", stamp).replace("__NOTE__", note)

    SITE_DIR.mkdir(exist_ok=True)
    (SITE_DIR / "index.html").write_text(html, encoding="utf-8")
    write_details(details, stamp)
    (SITE_DIR / ".nojekyll").write_text("", encoding="utf-8")
    # 검색엔진 노출 방지. 프로젝트 페이지(사용자.github.io/저장소/)는 도메인 루트가 아니라
    # robots.txt 가 무시되므로, HTML 의 noindex 메타 태그가 실제로 막는 역할을 한다.
    (SITE_DIR / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
    counts = ", ".join(f"{s['title']} {len(s['items'])}건" for s in data["sections"])
    with_photo = sum(1 for _, _, r in details if r.get("_사진"))
    aee = [aee_section(r) for _, _, r in details if is_court(r)]
    no_aee = sum(1 for a in aee if a and AEE_NOT_FOUND in a)
    with_aee = sum(1 for a in aee if a) - no_aee
    bldg = [bldg_register.lookup(CACHES["bldg"], r) for _, _, r in details]
    with_bldg = sum(1 for b in bldg if b)
    rents = [i for _, _, r in details if (i := rent_info(r.get("_시세")))]
    with_unit = sum(1 for b in bldg if b and b["unit"])
    shop = Counter("면적 추정" if s.get("estimated") else s["none"] or "참고값" for _, _, r in details if (s := r.get("_상권")))
    if rent_market.rate_stale(SHOP, stamp):
        print(f"! 상권 임대료 자료가 없거나 오래됐습니다 ({SHOP.get('분기') or '없음'}). tools/make_shop_rent.py 로 새 분기를 만드세요.")
    print(f"{SITE_DIR / 'index.html'} 생성 ({stamp}: {counts}), 상세 페이지 {len(details)}개 "
          f"(사진 있는 물건 {with_photo} · 감정평가현황 있는 물건 {with_aee}, 맞는 요항표 못 찾음 {no_aee} · "
          f"건축물대장 있는 물건 {with_bldg}, 그중 호실 확정 {with_unit} · "
          f"월세 시세 있는 물건 {len(rents)}, 현금만으로는 미달 {sum(i['cash'] for i in rents)}, "
          f"참고 {sum(i['full'] == RENT_REF for i in rents)} · 상권 {dict(shop)})")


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
  --rights-bg: #f3effd; --rights-line: #cbbdf2; --rights-text: #5b3cc4;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #12151b; --panel: #1b1f27; --text: #e6e8ec; --muted: #9aa3b2; --line: #2c323d;
    --accent: #7fa2ff; --risk-bg: #3a1d1f; --risk-line: #6b2b2f; --risk-text: #ff9b94;
    --new: #5ad08e; --warn: #f0b252;
    --rights-bg: #261f3a; --rights-line: #4a3d78; --rights-text: #b9a5ff;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text);
  font: 14px/1.5 -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans KR", sans-serif; }
header { padding: 16px 16px 8px; max-width: 2400px; margin: 0 auto; }
h1 { font-size: 20px; margin: 0 0 4px; }
.sub { color: var(--muted); font-size: 13px; }
main { max-width: 2400px; margin: 0 auto; padding: 0 16px 32px; }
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
.legend i.r2 { background: var(--rights-bg); border-color: var(--rights-line); }
.wrap { background: var(--panel); border: 1px solid var(--line); border-radius: 10px; overflow-x: auto; }
table { width: 100%; border-collapse: collapse; }
th, td { padding: 7px 8px; border-bottom: 1px solid var(--line); text-align: left; white-space: nowrap; vertical-align: top; }
/* 헤더는 두 줄로 접히게 둔다. 긴 제목("1층환산 평당")이 칸 폭을 억지로 늘리는 걸 막는다 */
th { position: sticky; top: 0; background: var(--panel); font-size: 12px; color: var(--muted);
  cursor: pointer; user-select: none; white-space: normal;
  box-shadow: 0 1px 0 var(--line), 0 3px 4px -2px rgba(0,0,0,.12); }
th:hover { color: var(--text); }
th[aria-sort="ascending"]::after { content: " ▲"; }
th[aria-sort="descending"]::after { content: " ▼"; }
td.n, th.n { text-align: right; font-variant-numeric: tabular-nums; }
td.name { white-space: normal; min-width: 400px; max-width: 640px; }
/* 임차인 인수·기타 권리 칸이 한두 글자로 쪼그라들지 않게 바닥을 깔아준다 */
td.wide { min-width: 150px; }
.nm { display: flex; gap: 10px; align-items: flex-start; }
/* 한글 물건명이 단어 중간에서 끊기지 않게 (띄어쓰기에서만 줄바꿈). 띄어쓰기 없이 칸보다 긴 덩어리만 넘칠 때 끊는다 */
.nm > div { min-width: 0; word-break: keep-all; overflow-wrap: break-word; }
.th { flex: 0 0 160px; width: 160px; height: 120px; border-radius: 6px; overflow: hidden; background: var(--bg); }
.th img { display: block; width: 160px; height: 120px; object-fit: cover; }
span.th { background: none; }
td.name a { color: var(--accent); font-weight: 600; text-decoration: none; }
td.name a:hover { text-decoration: underline; }
.full, .case { display: block; color: var(--muted); font-size: 12px; }
.map { margin-left: 6px; font-size: 12px; white-space: nowrap; }
.copy { font: inherit; font-size: 11px; padding: 0 6px; margin-left: 4px; cursor: pointer;
  color: inherit; background: transparent; border: 1px solid currentColor; border-radius: 4px; }
tr.risk td { background: var(--risk-bg); }
tr.risk td:first-child { box-shadow: inset 3px 0 var(--risk-text); }
tr.risk2 td { background: var(--rights-bg); }
tr.risk2 td:first-child { box-shadow: inset 3px 0 var(--rights-text); }
.risktxt { color: var(--risk-text); font-weight: 600; white-space: normal; }
.rightstxt { color: var(--rights-text); font-weight: 600; white-space: normal; }
.soft { white-space: normal; }
.badge { display: inline-block; font-size: 11px; font-weight: 700; padding: 1px 6px; border-radius: 4px;
  border: 1px solid var(--line); margin-right: 4px; }
.b-공매 { color: #6d4bd1; border-color: currentColor; }
.b-경매 { color: #0b7c86; border-color: currentColor; }
.new { color: var(--new); font-weight: 700; font-size: 11px; margin-left: 4px; }
.warnN { color: var(--warn); font-weight: 700; }
.unk { color: var(--muted); font-size: 12px; }
.mkv { display: block; font-weight: 700; }
.mk { display: block; font-size: 12px; color: var(--muted); }
.mk.warnN { color: var(--warn); }
.empty { padding: 32px; text-align: center; color: var(--muted); }
tr.holdhead td { background: var(--bg); color: var(--warn); font-weight: 700; padding-top: 14px; white-space: normal; }
tr.held td { color: var(--muted); }
.holdwhy { display: block; color: var(--warn); font-size: 12px; font-weight: 600; }
.k { display: none; }

/* 넓은 화면에서는 가로 스크롤이 필요 없다. overflow 를 풀어야 th 의 sticky 가 살아난다
   (overflow-x:auto 면 overflow-y 도 auto 가 되어 .wrap 이 스크롤 컨테이너가 되고, 머리글이 .wrap 기준으로 붙는다) */
@media (min-width: 1500px) { .wrap { overflow: visible; } }

/* 좁은 노트북(1500px 이하): 썸네일과 물건칸을 줄여 14칸이 최대한 들어가게 한다 */
@media (min-width: 761px) and (max-width: 1500px) {
  .th { flex: 0 0 120px; width: 120px; height: 90px; }
  .th img { width: 120px; height: 90px; }
  td.name { min-width: 350px; }
}

@media (max-width: 760px) {
  #mobileSort { display: inline-block; }
  .wrap { background: none; border: 0; overflow: visible; }
  table, tbody, tr, td { display: block; width: 100%; }
  thead { display: none; }
  tr { background: var(--panel); border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px;
    margin-bottom: 10px; display: grid; grid-template-columns: 1fr 1fr; gap: 2px 12px; }
  tr.risk { background: var(--risk-bg); border-color: var(--risk-line); }
  tr.risk2 { background: var(--rights-bg); border-color: var(--rights-line); }
  tr.risk td, tr.risk2 td { background: none; }
  tr.risk td:first-child, tr.risk2 td:first-child { box-shadow: none; }
  td { border: 0; padding: 2px 0; white-space: normal; text-align: left !important; }
  td.name, td.wide { grid-column: 1 / -1; max-width: none; min-width: 0; }
  td.name { margin-bottom: 4px; }
  .th { flex-basis: 120px; width: 120px; height: 90px; }
  .th img { width: 120px; height: 90px; }
  span.th { display: none; }
  td:empty, td.hideM { display: none; }
  tr.holdhead { display: block; background: none; border: 0; padding: 8px 0 0; }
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
    <label class="chk"><input type="checkbox" id="hideTenant"> 임차인 인수 제외</label>
    <label class="chk"><input type="checkbox" id="hideRights"> 기타 인수권리 제외</label>
    <label class="chk"><input type="checkbox" id="onlyNew"> 신규만</label>
    <input type="search" id="q" placeholder="지역·물건명·사건번호 검색">
    <select id="mobileSort" aria-label="정렬"></select>
  </div>
  <div class="count"><span id="count"></span> · <span class="legend"><i></i>임차인 인수위험</span> · <span class="legend"><i class="r2"></i>기타 인수권리 (토지별도등기·유치권 등)</span> · <span class="warnN">미검증</span>: 명세서 작성 전(현황조사서만 확인) · <span class="warnN">미조회</span>: 명세서 작성 전이거나 아직 조회 안 함<span id="shopNote"></span></div>
  <div class="wrap"><table><thead><tr id="head"></tr></thead><tbody id="body"></tbody></table></div>
</main>
<script>
const DATA = __DATA__;

const COLS = [
  { key: "name", label: "물건", cls: "name", text: true },
  // 출처(경매/공매) 칸은 뺐다. 물건명 앞 뱃지에 이미 같은 내용이 있고, 그 46px이 있어야 14칸이 다 들어간다.
  // it.src 자체는 뱃지와 공매/경매 필터에서 계속 쓴다.
  { key: "floorN", label: "층", n: true },
  { key: "py", label: "전유평", n: true },
  { key: "appraisal", label: "감정가", n: true },
  { key: "price", label: "최저/가정낙찰", n: true },
  // (가정낙찰가 + 인수보증금) ÷ 감정가. 1 을 넘으면 감정가보다 비싸게 사는 셈. 순위에는 쓰지 않는다
  { key: "apprRatio", label: "감정가대비", n: true },
  { key: "rent", label: "필요월세", n: true },
  { key: "pyRent", label: "평당필요월세", n: true },
  { key: "flRent", label: "1층환산 평당", n: true, onlyCommercial: true },
  // 같은 동 전월세 실거래 중앙값(보증금 0 기준)과 거래 건수. 순위에는 쓰지 않는다
  { key: "mkt", label: "월세 시세", n: true, onlyResidential: true },
  // 필요월세가 부동산원 상권 평균보다 몇 % 높은지·낮은지. 참고값이라 충족·미달을 붙이지 않고 색도 넣지 않는다
  { key: "shop", label: "상권 참고", n: true, onlyCommercial: true },
  { key: "failed", label: "유찰", n: true },
  { key: "deadline", label: "입찰·매각일", text: true },
  { key: "verdict", label: "판정", text: true },
  { key: "tenant", label: "임차인 인수", text: true, cls: "wide" },
  { key: "rights", label: "기타 권리·비고", text: true, cls: "wide" },
];

const state = { tab: 0, src: "", hideTenant: false, hideRights: false, onlyNew: false, q: "", sortKey: null, dir: 1 };
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function cols() {
  const slug = DATA.sections[state.tab].slug;
  return COLS.filter((c) => (!c.onlyCommercial || slug === "commercial") && (!c.onlyResidential || slug === "residential"));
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

// 인수보증금: 확인된 '없음' 만 흐리게, 금액이 있거나 모르면 눈에 띄게 (0 으로 보이면 안 된다)
const shopDep = (it) => `<span class="mk ${it.shopDepOk ? "" : "warnN"}">${esc(it.shopDep)}</span>`;

function cell(c, it) {
  const k = `<span class="k">${esc(c.label)}</span>`;
  switch (c.key) {
    case "name": {
      const title = `<a href="${esc(it.page)}">${esc(it.name)}</a>` +
        (it.link ? `<a class="map" href="${esc(it.link)}" target="_blank" rel="noopener">원본↗</a>` : "");
      // 썸네일은 물건명 왼쪽. 사진이 없으면 같은 크기의 빈 자리를 둬서 줄을 맞춘다
      const th = it.thumb
        ? `<a class="th" href="${esc(it.page)}" tabindex="-1" aria-hidden="true"><img src="${esc(it.thumb)}" alt="" width="160" height="120" loading="lazy"></a>`
        : `<span class="th"></span>`;
      return `<td class="name"><div class="nm">${th}<div><span class="badge b-${esc(it.src)}">${esc(it.src)}</span>${title}` +
        (it.new ? `<span class="new">NEW</span>` : "") +
        (it.map ? `<a class="map" href="${esc(it.map)}" target="_blank" rel="noopener">🗺 지도</a>` : "") +
        `<span class="full">${esc(it.full)}</span>` +
        (it.hold ? `<span class="holdwhy">계산 보류: ${esc(it.hold)}</span>` : "") +
        (it.case ? `<span class="case">${esc(it.case)} ` +
          `<button type="button" class="copy" data-copy="${esc(it.case)}">번호 복사</button></span>` : "") + `</div></div></td>`;
    }
    case "floorN": return `<td class="n">${k}${esc(it.floor)}</td>`;
    case "py": return `<td class="n">${k}${it.py == null ? "-" : it.py.toFixed(1) + "평"}</td>`;
    case "appraisal": return `<td class="n">${k}${esc(it.appraisalT)}</td>`;
    case "price": return `<td class="n">${k}${esc(it.priceT)}</td>`;
    case "apprRatio": return `<td class="n">${k}<span class="${it.apprRatio > 1 ? "warnN" : (it.apprRatioT === "모름" ? "unk" : "")}">${esc(it.apprRatioT)}</span></td>`;
    case "rent": return `<td class="n">${k}${esc(it.rentT)}</td>`;
    case "pyRent": return `<td class="n">${k}${esc(it.pyRentT)}</td>`;
    case "flRent": return `<td class="n">${k}${esc(it.flRentT)}</td>`;
    case "mkt": return it.mktV
      ? `<td class="n">${k}${esc(it.mktT)}` +
        `<span class="mkv ${it.mktV === "충족" ? "" : "warnN"}">${it.mktBid ? "보증금 포함: " : ""}${esc(it.mktV)}</span>` +
        (it.mktBid ? `<span class="mk">낙찰가만: ${esc(it.mktBid)}</span>` : "") +
        `<span class="mk">${esc(it.mktDep)}</span>` +
        `<span class="mk"><b>거래 ${it.mktN}건</b>${it.mktYear ? " · " + esc(it.mktYear) : ""}</span>` +
        (it.mktCash ? `<span class="mk warnN">월세 현금만으로는 미달</span>` : "") +
        `</td>`
      : `<td class="n">${k}-</td>`;
    case "shop": return it.shop != null
      ? `<td class="n">${k}${esc(it.shopName)} 평균보다<span class="mkv">${esc(it.shopT)}</span>` +
        `<span class="mk warnN">__NO_DEPOSIT__</span>` + shopDep(it) +
        (it.shopEst ? `<span class="mk warnN">면적 추정</span>` : "") + `</td>`
      : it.shopNone
        ? `<td class="n">${k}<span class="soft">${esc(it.shopNone)}</span>` + (it.shopName ? `<span class="mk">${esc(it.shopName)} 상권</span>` : "") + shopDep(it) + `</td>`
        : `<td class="n">${k}-</td>`;
    case "failed": return `<td class="n">${k}<span class="${it.failed >= 3 ? "warnN" : ""}">${it.failed}회</span></td>`;
    case "deadline": return `<td>${k}${esc(it.deadline || "-")}</td>`;
    case "verdict": return it.verdict ? `<td>${k}${esc(it.verdict)}</td>` : `<td class="hideM">-</td>`;
    case "tenant": return it.tenant ? `<td class="wide">${k}<span class="${it.riskTenant ? "risktxt" : "soft"}">${esc(it.tenant)}</span></td>` : `<td class="hideM"></td>`;
    case "rights": {
      const txt = [it.rights, it.other].filter(Boolean).join(" · ");
      return txt ? `<td class="wide">${k}<span class="${it.riskRights ? "rightstxt" : it.unverified ? "warnN" : "soft"}">${esc(txt)}</span></td>` : `<td class="hideM"></td>`;
    }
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
    (!state.hideTenant || !it.riskTenant) &&
    (!state.hideRights || !it.riskRights) &&
    (!state.onlyNew || it.new) &&
    (!q || [it.name, it.full, it.case, it.region, it.use].join(" ").toLowerCase().includes(q))
  ).sort(compare);
  // 계산 보류(면적확인·층 정보 없음 등)는 정렬과 상관없이 맨 아래 따로 둔다. 순위에 섞이면 가짜 1위가 된다.
  const ranked = rows.filter((it) => !it.hold), held = rows.filter((it) => it.hold);
  $("shopNote").textContent = sec.slug === "commercial" && DATA.shopSource
    ? ` · 상권 참고: 필요월세를 그 상권의 평균 임대료와 견준 값(인수보증금 미포함). 시세 판정이 아니며 순위에 쓰지 않음 (출처: ${DATA.shopSource})` : "";
  const tn = rows.filter((it) => it.riskTenant).length, rn = rows.filter((it) => it.riskRights).length;
  $("count").textContent = `${ranked.length}건 표시 (임차인 인수 ${tn}건 · 기타 인수권리 ${rn}건)` +
    (held.length ? ` · 계산 보류 ${held.length}건 (맨 아래)` : "");
  const tr = (it, extra) => `<tr class="${[it.riskTenant ? "risk" : it.riskRights ? "risk2" : "", extra].filter(Boolean).join(" ")}">${cols().map((c) => cell(c, it)).join("")}</tr>`;
  $("body").innerHTML = rows.length
    ? ranked.map((it) => tr(it, "")).join("") +
      (held.length ? `<tr class="holdhead"><td colspan="${cols().length}">계산 보류 ${held.length}건 — 순위 계산에서 뺀 물건 (사유는 물건마다 표시)</td></tr>` +
        held.map((it) => tr(it, "held")).join("") : "")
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
$("hideTenant").addEventListener("change", (e) => { state.hideTenant = e.target.checked; renderBody(); });
$("hideRights").addEventListener("change", (e) => { state.hideRights = e.target.checked; renderBody(); });
$("onlyNew").addEventListener("change", (e) => { state.onlyNew = e.target.checked; renderBody(); });
$("q").addEventListener("input", (e) => { state.q = e.target.value; renderBody(); });
// 전체 사건번호(법원 사건번호-물건번호)를 복사한다.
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
  --rights-bg: #f3effd; --rights-text: #5b3cc4;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #12151b; --panel: #1b1f27; --text: #e6e8ec; --muted: #9aa3b2; --line: #2c323d;
    --accent: #7fa2ff; --risk-bg: #3a1d1f; --risk-text: #ff9b94; --new: #5ad08e; --warn: #f0b252;
    --rights-bg: #261f3a; --rights-text: #b9a5ff;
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
.f-rights { color: var(--rights-text); background: var(--rights-bg); }
.rights { color: var(--rights-text); font-weight: 700; }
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
aside p.autocp { margin: 0 0 8px; }
.cp { display: flex; gap: 6px; align-items: center; margin-top: 4px; }
.cp code { flex: 1; min-width: 0; font-size: 12px; padding: 3px 6px; border-radius: 4px; background: var(--bg);
  border: 1px solid var(--line); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.copy { font: inherit; font-size: 12px; padding: 2px 8px; cursor: pointer; color: var(--text);
  background: var(--panel); border: 1px solid var(--line); border-radius: 4px; }
.tw { overflow-x: auto; }
table.t { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
table.t th, table.t td { padding: 6px 8px; border-bottom: 1px solid var(--line); text-align: left; white-space: nowrap; }
table.t th { color: var(--muted); font-size: 12px; font-weight: 600; }
table.bldg td:nth-child(2), table.bldg td:nth-child(3), table.tenants td:nth-child(3) { text-align: right; }
table.dxdy td:nth-child(3) { text-align: right; }
.bdesc { margin: 0 0 6px; color: var(--muted); }
.card p.hint { margin: 8px 0 0; }
.card h2 small { color: var(--muted); font-weight: 400; font-size: 12px; }
.card p.photo-note { margin: -4px 0 8px; }
.card p.aee-note { margin: -4px 0 8px; }
.aee dl { grid-template-columns: 170px minmax(0, 1fr); gap: 8px 12px; }
.aee dd { line-height: 1.55; }
.aee h3.aee-t { font-size: 13px; margin: 14px 0 6px; padding-top: 10px; border-top: 1px solid var(--line); }
.aee h3.aee-t:first-of-type { margin-top: 0; padding-top: 0; border-top: 0; }
.aee dt.pin { font-weight: 600; }
.aee.folded .fo { display: none; }
.aee-tg { margin-top: 10px; font: inherit; font-size: 13px; padding: 4px 10px; cursor: pointer; color: var(--accent);
  background: var(--panel); border: 1px solid var(--line); border-radius: 6px; }
.photos { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 8px; }
.ph { padding: 0; border: 1px solid var(--line); border-radius: 6px; overflow: hidden; background: var(--bg);
  cursor: zoom-in; display: flex; align-items: center; justify-content: center; aspect-ratio: 4 / 3; }
.ph img { display: block; max-width: 100%; max-height: 100%; }
.lb { position: fixed; inset: 0; background: rgba(0, 0, 0, .88); display: none; align-items: center;
  justify-content: center; z-index: 10; }
.lb.on { display: flex; }
.lb img { width: auto; height: auto; max-width: 94vw; max-height: 86vh; min-width: min(94vw, 720px);
  object-fit: contain; cursor: zoom-out; }
.lb button { position: absolute; background: rgba(255, 255, 255, .14); color: #fff; border: 0; border-radius: 6px;
  font: 600 22px/1 sans-serif; padding: 10px 14px; cursor: pointer; }
.lb .x { top: 12px; right: 12px; } .lb .pv { left: 12px; } .lb .nx { right: 12px; }
.lb .no { position: absolute; bottom: 14px; color: #ddd; font-size: 13px; }
@media (max-width: 860px) {
  .layout { grid-template-columns: 1fr; }
  aside { position: static; }
  dl { grid-template-columns: 110px minmax(0, 1fr); }
  .aee dl { grid-template-columns: 1fr; gap: 2px; }
  .aee dd { margin-bottom: 8px; }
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
    <main>__PHOTOS____SECTIONS__</main>
    <aside class="card"><h2>외부 링크</h2><p class="autocp">복사 칸이 있는 링크는 누르면 그 내용이 자동으로 복사됩니다. 사이트에서 Ctrl+V 하세요.</p><ul>__LINKS__</ul></aside>
  </div>
</div>
<div class="lb" id="lb" role="dialog" aria-label="사진 크게 보기"><img alt=""><button type="button" class="x" aria-label="닫기">✕</button><button type="button" class="pv" aria-label="이전">‹</button><button type="button" class="nx" aria-label="다음">›</button><span class="no"></span></div>
<script>
// 사진 크게 보기: 누르면 열고, 좌우 버튼·화살표 키로 넘기고, Esc·바깥·사진을 누르면 닫는다.
(() => {
  const lb = document.getElementById("lb"), big = lb.querySelector("img"), no = lb.querySelector(".no");
  const srcs = [...document.querySelectorAll(".ph img")].map((im) => im.src);
  let cur = 0;
  const show = (i) => {
    cur = (i + srcs.length) % srcs.length;
    big.src = srcs[cur];
    no.textContent = `${cur + 1} / ${srcs.length}`;
    lb.querySelector(".pv").hidden = lb.querySelector(".nx").hidden = srcs.length < 2;
    lb.classList.add("on");
  };
  const close = () => lb.classList.remove("on");
  document.addEventListener("click", (e) => {
    const b = e.target.closest(".ph");
    if (b) show(+b.dataset.i);
  });
  lb.addEventListener("click", (e) => {
    if (e.target.closest(".pv")) show(cur - 1);
    else if (e.target.closest(".nx")) show(cur + 1);
    else close();
  });
  document.addEventListener("keydown", (e) => {
    if (!lb.classList.contains("on")) return;
    if (e.key === "Escape") close();
    else if (e.key === "ArrowLeft") show(cur - 1);
    else if (e.key === "ArrowRight") show(cur + 1);
  });
})();
// 목록에서 들어왔으면 뒤로 가기로 돌아가 탭·필터·정렬을 유지한다.
document.getElementById("back").addEventListener("click", (e) => {
  try {
    if (document.referrer && new URL(document.referrer).origin === location.origin && history.length > 1) {
      e.preventDefault();
      history.back();
    }
  } catch (_) {}
});
// 감정평가현황 펼치기·접기. 늘 보이는 항목(기타참고사항·공부와의 차이)은 접어도 남는다.
document.querySelectorAll(".aee").forEach((box) => {
  const b = box.querySelector(".aee-tg");
  if (!b) return;
  box.classList.add("folded");
  b.hidden = false;
});
document.addEventListener("click", (e) => {
  const b = e.target.closest(".aee-tg");
  if (!b) return;
  const box = b.closest(".aee");
  const folded = box.classList.toggle("folded");
  b.textContent = folded ? `나머지 ${b.dataset.n}개 항목 펼치기` : "접기";
});
// 외부 링크를 누르면(가운데 버튼 포함) 같은 칸의 복사 내용을 클립보드에 넣는다. 링크는 그대로 새 탭으로 열린다.
function autoCopy(e) {
  const a = e.target.closest("aside li > a");
  const b = a && a.parentElement.querySelector(".copy");
  if (!b || !navigator.clipboard) return;
  navigator.clipboard.writeText(b.dataset.copy).then(() => {
    b.textContent = "복사됨"; setTimeout(() => { b.textContent = "복사"; }, 1500);
  }, () => {});
}
document.addEventListener("click", autoCopy);
document.addEventListener("auxclick", (e) => { if (e.button === 1) autoCopy(e); });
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
