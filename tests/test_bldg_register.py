"""건축물대장 (bldg_register.py · pnu.bldg_lot · build_site.bldg_section).

필지구분: 2026-12-21 실제 호출로 platGbCd 0=대지 1=산 2=블록 을 확인했다 (pnu.py 머리말).
경매 PNU 는 1=일반 이라 0 으로 바꿔 보내야 하고, 법원 시군구 코드(강북 11300)는 표준(11305)으로 바꿔야 한다.
호실 맞추기의 전유부 호명칭은 같은 날 실제 응답에서 옮긴 것이다 (금관(가동)비113, 401동(근린생활시설),
리빙관 1층152, A동602호, KA1608 …).
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import bldg_register as br  # noqa: E402
import build_site  # noqa: E402
import pnu  # noqa: E402


# --- 지번 → 요청 파라미터 -----------------------------------------------------------

def test_court_lot_land_type_and_code():
    # 경매 '강북구 수유동 733 하이시티': 법원 PNU 11300 10300 1 0733 0000
    row = {"출처": "경매", "PNU": "1130010300107330000", "시도": "서울특별시", "시군구": "강북구", "읍면동": "수유동"}
    assert pnu.bldg_lot(row) == ("11305", "10300", "0", "0733", "0000")
    assert pnu.bldg_lot({**row, "출처": "법원경매"}) == ("11305", "10300", "0", "0733", "0000")   # CSV 원문 값
    assert pnu.bldg_lot({**row, "PNU": "1130010300207330000"})[2] == "1"                         # 경매 2(산) → 1


def test_onbid_lot_land_type_kept():
    row = {"출처": "공매", "PNU": "1130510300002790076"}        # 수유동 279-76 미소지음
    assert pnu.bldg_lot(row) == ("11305", "10300", "0", "0279", "0076")
    assert pnu.bldg_lot({**row, "PNU": "1130510300102790076"})[2] == "1"        # 1(산) 그대로
    assert pnu.bldg_lot({**row, "PNU": "1130510300202790076"}) is None          # 2(블록): 본번·부번이 없다


def test_lot_needs_source_and_pnu():
    assert pnu.bldg_lot({"PNU": "1130510300002790076"}) is None                 # 출처를 모르면 보내지 않는다
    assert pnu.bldg_lot({"출처": "경매", "PNU": ""}) is None
    assert pnu.bldg_lot({"출처": "경매", "PNU": "1.13001030010733e+18"}) is None


# --- 응답 → 저장 형식 ---------------------------------------------------------------

TITLE_ITEM = {
    "mgmBldrgstPk": 1000000000000001047965, "regstrGbCdNm": "집합", "regstrKindCdNm": "표제부",
    "mainAtchGbCdNm": "주건축물", "dongNm": " ", "bldNm": "수유역 하이 시티", "strctCdNm": "철근콘크리트구조",
    "mainPurpsCdNm": "공동주택", "etcPurps": "아파트", "grndFlrCnt": 15, "ugrndFlrCnt": 2,
    "rideUseElvtCnt": 2, "emgenUseElvtCnt": 0, "indrAutoUtcnt": 30, "oudrAutoUtcnt": 4,
    "indrMechUtcnt": 0, "oudrMechUtcnt": 0, "totArea": 13993.7, "useAprDay": "19921014", "pmsDay": " ",
    "rserthqkDsgnApplyYn": "1", "pmsnoKikCdNm": "주택과", "ownerNm": "지어낸칸",
}


def test_title_entry_whitelist_and_pk_string():
    t = br.title_entry(TITLE_ITEM)
    assert set(t) <= br.TITLE_KEYS
    assert "ownerNm" not in t and "지어낸칸" not in str(t)        # 정한 칸 밖은 담지 않는다
    assert t["pk"] == "1000000000000001047965"                     # 22자리 새 PK, 문자열
    assert t["주차"] == 34 and t["동"] == "" and t["사용승인일"] == "1992-10-14" and t["허가일"] == ""
    assert t["내진설계"] == "적용"


def test_group_units():
    items = [{"dongNm": "A동", "hoNm": "A동602호", "flrGbCdNm": "지상", "flrNo": 6},
             {"dongNm": "A동", "hoNm": "B01", "flrGbCdNm": "지하", "flrNo": 1}]
    entry = {"units": br.group_units(items)}
    assert entry["units"] == {"A동": [["A동602호", "지상", 6], ["B01", "지하", 1]]}
    assert list(br.iter_units(entry))[1] == ["A동", "B01", "지하", 1]


def entry(units=None, titles=None):
    grouped = {}
    for d, ho, gb, fl in units or []:
        grouped.setdefault(d, []).append([ho, gb, fl])
    return {"fetched": "2026-12-21", "used": "2026-12-21", "titles": titles or [], "units": grouped}


def test_validate_rejects_extra_keys_and_names():
    good = {"11305-10300-0-0733-0000": entry([["", "303", "지상", 3]], [br.title_entry(TITLE_ITEM)])}
    assert br.validate(good) == []
    bad = {"11305-10300-0-0733-0000": dict(good["11305-10300-0-0733-0000"], owner="x")}
    assert br.validate(bad)
    bad_title = dict(br.title_entry(TITLE_ITEM), 소유자="x")
    assert br.validate({"11305-10300-0-0733-0000": entry(titles=[bad_title])})
    named = dict(br.title_entry(TITLE_ITEM), 건물명="소유자 홍길동 소유")       # 지어낸 이름
    assert br.validate({"11305-10300-0-0733-0000": entry(titles=[named])})
    assert br.validate({"11300-10300-1-0733": entry()})                         # 키 형식


def test_due():
    assert br.due(None, "2026-12-21")
    full = entry(titles=[br.title_entry(TITLE_ITEM)])
    assert not br.due(full, "2027-03-20") and br.due(full, "2027-03-21")        # 90일
    assert br.due(entry(), "2027-01-20")                                         # 0건은 30일


def test_week_start():
    assert br.week_start("2026-12-21") == "2026-12-21"      # 월요일
    assert br.week_start("2026-12-27") == "2026-12-21"


# --- 물건명 → 동·층·호 --------------------------------------------------------------

@pytest.mark.parametrize("name, want", [
    ("경기도 고양시 일산서구 대화동 1050-185 고양일산호수공원가로수길 1층에이117호", ("", False, 1, "A117")),
    ("경기도 고양시 덕양구 향동동 571 디엠씨호반베르디움더포레2단지 213동 1층102호", ("213", False, 1, "102")),
    ("서울특별시 마포구 성산동 27 더클래식 제지1층 제101호", ("", True, 1, "101")),
    ("서울특별시 은평구 불광동 281-22 디앤제이하우징 제에이동 제3층 제301호", ("A", False, 3, "301")),
    ("서울특별시 강동구 천호동 453-19 나비빌딩 지하층1100호", ("", True, None, "1100")),
    ("서울특별시 강서구 화곡동 396-23 화종아트빌라 제비층 제02호", ("", True, None, "02")),
    ("경기도 고양시 덕양구 향동동 396 현대테라타워디엠씨 5층비-524호", ("", False, 5, "B524")),
    ("경기도 고양시 덕양구 향동동 391 디엠씨플렉스데시앙 16층케이에이1608호", ("", False, 16, "KA1608")),
    ("서울특별시 서대문구 북가좌동 351-20 2층가호", ("", False, 2, "가")),
    ("서울특별시 강북구 우이동 73-98 청솔빌라 301호", ("", None, None, "301")),
    ("서울특별시 강북구 삼양로 627 5층501호 (우이동,무지개그린아트)", ("", False, 5, "501")),
    ("서울특별시 노원구 하계동 250-3 하계테크노타운부대동 3층301호", ("", False, 3, "301")),   # 긴 덩어리는 건물명
])
def test_parse_unit(name, want):
    p = br.parse_unit(name)
    assert (p["동"], p["지하"], p["층"], p["호"]) == want


def test_parse_unit_no_ho_and_range():
    assert br.parse_unit("경기도 고양시 일산동구 사리현동 393-2 제1동") is None
    assert br.parse_unit("서울특별시 마포구 서교동 377-1") is None
    assert br.parse_unit("서울특별시 강동구 천호동 571 래미안강동팰리스 상가동 1층102-107호")["여러호"]


def test_parse_unit_skips_legal_dong():
    # 물건명 '…동' 이 법정동이면 건물 동으로 보지 않는다
    p = br.parse_unit("서울특별시 강북구 수유동 하이시티 3층 303호", dong_of_lot="수유동")
    assert p["동"] == ""


# --- 호실 맞추기 --------------------------------------------------------------------

def match(name, units):
    return br.match_unit(entry(units), {"물건명": name})


def test_match_exact_forms_from_real_responses():
    assert match("서울특별시 서초구 양재동 217 서울오토갤러리 지1층금관(가동)비113호",
                 [["", "전문상가(다동)비113", "지하", 1], ["", "금관(가동)비113", "지하", 1],
                  ["", "은관(나동)비113", "지하", 1]])[0][1] == "금관(가동)비113"
    assert match("서울특별시 은평구 대조동 241 베르디움스테이1 401동 1층133호",
                 [["401동(근린생활시설)", "B133", "지하", 1], ["401동(근린생활시설)", "133", "지상", 1],
                  ["101동", "133", "지상", 1]])[0] == ["401동(근린생활시설)", "133", "지상", 1]
    assert match("서울특별시 서초구 매헌로 16 1층리빙관1층152호 (양재동,하이브랜드)",
                 [["하이브랜드", "패션관 1층152", "지상", 1], ["하이브랜드", "리빙관 1층152", "지상", 1]]
                 )[0][1] == "리빙관 1층152"
    assert match("서울특별시 송파구 오금동 618-3 센트럴오금 에이동 6층602호",
                 [["A동", "A동602호", "지상", 6], ["B동", "B동602호", "지상", 6]])[0][1] == "A동602호"
    assert match("경기도 고양시 덕양구 향동동 391 디엠씨플렉스데시앙 16층케이에이1608호",
                 [["DMC 플렉스 데시앙", "KA1608", "지상", 16], ["DMC 플렉스 데시앙", "KB1608", "지상", 16]]
                 )[0][1] == "KA1608"


def test_match_refuses_when_unsure():
    units = [["101동", "301", "지상", 3], ["102동", "301", "지상", 3]]
    assert match("경기도 어딘가 1 빌라 3층301호", units) == (None, "여럿")             # 동이 없으면 정할 수 없다
    assert match("경기도 어딘가 1 빌라 102동 3층301호", units)[0][0] == "102동"
    assert match("경기도 어딘가 1 빌라 103동 3층301호", units) == (None, "못 찾음")      # 없는 동
    assert match("경기도 어딘가 1 빌라 102동 4층301호", units) == (None, "못 찾음")      # 층이 다르다
    assert match("경기도 어딘가 1 빌라 102동 지1층301호", units) == (None, "못 찾음")    # 지하/지상이 다르다
    assert match("경기도 어딘가 1 빌라 102동 3층3010호", units) == (None, "못 찾음")     # 앞부분만 같은 것은 아니다
    assert match("경기도 어딘가 1 빌라 3층102-107호", units) == (None, "여러 호")
    assert match("경기도 어딘가 1 빌라 3층301호", []) == (None, "전유부 없음")
    assert match("경기도 어딘가 1 단독주택", units) == (None, "호 없음")


# --- 상세 페이지 ---------------------------------------------------------------------

def title(dong, purpose="공동주택", main=True):
    t = br.title_entry({**TITLE_ITEM, "dongNm": dong, "mainPurpsCdNm": purpose})
    t["주부속"] = "주건축물" if main else "부속건축물"
    return t


ROW = {"출처": "경매", "PNU": "1130010300107330000", "시도": "서울특별시", "시군구": "강북구", "읍면동": "수유동"}
KEY = "11305-10300-0-0733-0000"


def section(name, e):
    build_site.CACHES["bldg"] = {KEY: e}
    try:
        return build_site.bldg_section({**ROW, "물건명": name}, "2026-12-21")
    finally:
        build_site.CACHES["bldg"] = {}


def test_section_matched_unit_picks_its_dong():
    e = entry([["101동", "303", "지상", 3], ["102동", "303", "지상", 3]],
              [title("101동", "공동주택"), title("102동", "근린생활시설"), title("경비실", main=False)])
    html = section("서울특별시 강북구 수유동 733 하이시티 102동 3층 303호", e)
    assert "전유부에서 이 호실을 찾았습니다" in html and "102동 303호" in html
    assert "근린생활시설" in html and "1992-10-14" in html and "34대" in html


def test_section_unmatched_shows_whole_building_only():
    e = entry([["", "301", "지상", 3]], [title("")])
    html = section("서울특별시 강북구 수유동 733 하이시티 3층 303호", e)
    assert "확정하지 못해 건물 전체(표제부)만" in html and "찾았습니다" not in html
    assert "수유역 하이 시티" in html


def test_section_many_buildings_lists_them():
    e = entry([], [title(f"{n}동") for n in range(101, 113)])
    html = section("서울특별시 강북구 수유동 733 단지", e)
    assert "주건축물이 12동" in html and "외 2동" in html


def test_section_absent_when_not_cached():
    assert build_site.bldg_section({**ROW, "물건명": "x 1층101호"}, "2026-12-21") is None


# --- 전유공용면적 ---------------------------------------------------------------------

def area_item(dong, ho, kind, area):
    return {"dongNm": dong, "hoNm": ho, "exposPubuseGbCdNm": kind, "area": area}


def test_unit_area_only_exact_dong_and_ho():
    # 동명칭 없이 hoNm=102 로 부르면 '205동 102' 도 온다 (2026-12-21 실제 응답)
    items = [area_item("213동", "102", "전유", 33.0434), area_item("213동", "102", "공용", 3.3914),
             area_item("205동", "102", "전유", 70.9637), area_item("213동", "1102", "전유", 50)]
    assert br.unit_area(items, "213동", "102") == [33.04, 3.39]
    assert br.unit_area([area_item(" ", "301", "전유", 36.08)], "", "301") == [36.08, 0.0]
    assert br.unit_area(items, "999동", "102") == [None, 0.0]


def test_validate_areas():
    e = entry([["", "301", "지상", 3]], [br.title_entry(TITLE_ITEM)])
    assert br.validate({KEY: {**e, "areas": {"": {"301": [36.08, 6.99]}}}}) == []
    assert br.validate({KEY: {**e, "areas": {"": {"301": ["36", 1]}}}})
    assert br.validate({KEY: {**e, "areas": [1]}})


def test_area_check_and_section():
    e = {**entry([["", "303", "지상", 3]], [title("")]), "areas": {"": {"303": [33.06, 10.0]}}}
    build_site.CACHES["bldg"] = {KEY: e}
    try:
        name = "서울특별시 강북구 수유동 733 하이시티 3층 303호"
        same = {**ROW, "물건명": name, "전유평수": 10.0}
        found = br.lookup(build_site.CACHES["bldg"], same)
        csv, reg, diff = br.area_check(same, found)
        assert (csv, reg) == (10.0, 10.0) and diff < 0.01
        html = build_site.bldg_section(same, "2026-12-21")
        assert "33.06㎡" in html and "목록과 같음" in html and "전유공용면적" in html
        far = {**same, "전유평수": 13.0}
        html = build_site.bldg_section(far, "2026-12-21")
        assert "목록과 30% 다름" in html
    finally:
        build_site.CACHES["bldg"] = {}


def test_no_area_row_without_confirmed_unit():
    e = {**entry([["", "301", "지상", 3]], [title("")]), "areas": {"": {"301": [33.06, 0]}}}
    build_site.CACHES["bldg"] = {KEY: e}
    try:
        html = build_site.bldg_section({**ROW, "물건명": "서울특별시 강북구 수유동 733 하이시티 3층 303호",
                                        "전유평수": 10.0}, "2026-12-21")
        assert "전유면적" not in html and "목록 평수 대조" not in html
    finally:
        build_site.CACHES["bldg"] = {}


def test_bid_formula_text_matches_code():
    # 2026-12-12 상한(최저가×1.3) 추가 뒤에도 옛 설명이 남아 있었다
    from onbid_collect2 import MIN_PRICE_CAP, assumed_bid_price
    assert f"최저가×{MIN_PRICE_CAP:g}" in build_site.BID_FORMULA
    assert assumed_bid_price(100, 10) == 10 * MIN_PRICE_CAP          # 상한이 실제로 걸린다
