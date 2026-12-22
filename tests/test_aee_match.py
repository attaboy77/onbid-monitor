"""요항표에서 이 물건 부분만 고르기(aee_match): 주소·호수로 기호 묶음을 고르고, 옆 동네 표기는 숨기지 않는다."""
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import aee_match  # noqa: E402
import build_site  # noqa: E402

LOC, TRAFFIC, USE, BUILD, ETC = "00083001", "00083003", "00083006", "00083015", "00083026"


def item(table, code, text):
    return {"표": table, "항목": code, "순번": 1, "제목": "", "글": text}, text


def row(name, sido, gu, dong, use="근린생활시설"):
    return {"물건명": name, "시도": sido, "시군구": gu, "읍면동": dong, "용도": use}


def joined(items):
    return "\n".join(body for _, body in items)


RODEO = row("경기도 고양시 일산동구 장항동 757 로데오탑 2층216호", "경기도", "고양시 일산동구", "장항동")
# 고양지원 2025타경62467 을 줄인 것
MIXED = [
    item("00082001", LOC, '-기호4~7 : 본건은 경기도 파주시 광탄면 용미리 소재 "용미초등학교" 남서측에 위치함.'),
    item("00082001", ETC, "토지 임대관계는 미상임."),
    item("00082003", LOC, "-기호8,9 : 본건은 경기도 고양시 일산동구 장항동 소재 ‘3호선 정발산역’ 서측 인근에 위치함.\n\n"
                          "-기호10 : 본건은 경기도 고양시 일산동구 장항동 소재 '3호선 백석역' 서측 인근에 위치함."),
    item("00082003", BUILD, "[기호8]\n지상 7층 건물 내 제2층 제216호로서,\n\n외벽 : 돌붙임.\n\n"
                            "[기호9]\n지상 15층 건물 내 제2층 제216호로서,\n\n[기호10]\n지상 59층 건물 내 제55층 제5502호로서,"),
    item("00082003", USE, "기호8 : 근린생활시설로 이용중임.\n\n기호9 : 오피스텔로 이용중임.\n\n기호10 : 공동주택(아파트)로 이용중임."),
    item("00082003", ETC, "임대관계 미상임."),
    item("00082004", "00083002", '본건은 경기도 파주시 파주읍 봉서리 소재 "문산수억고등학교" 북동측에 소재함.'),
    item("00082004", USE, "-기호2 : 공장으로 이용중임."),
]


def test_picks_our_symbol_among_mixed_groups():
    got, status = aee_match.pick(MIXED, RODEO)
    text = joined(got)
    assert status == "picked"
    assert "정발산역" in text and "지상 7층" in text and "외벽 : 돌붙임." in text and "임대관계 미상임." in text
    for wrong in ("용미리", "봉서리", "백석역", "5502", "공장", "토지 임대관계"):
        assert wrong not in text


def test_same_ho_in_two_buildings_resolved_by_use():
    text = joined(aee_match.pick(MIXED, RODEO)[0])
    assert "지상 15층" not in text and "오피스텔" not in text
    # 용도로도 못 가르면 둘 다 기호 표시가 붙은 채로 둔다
    text = joined(aee_match.pick(MIXED, {**RODEO, "용도": "기타"})[0])
    assert "[기호8]" in text and "[기호9]" in text and "[기호10]" not in text


def test_no_group_matches():
    other = row("경기도 고양시 덕양구 화정동 1 가나빌딩 3층301호", "경기도", "고양시 덕양구", "화정동")
    assert aee_match.pick(MIXED, other) == ([], "none")


def test_not_found_message_on_page():
    r = {**row("서울특별시 강북구 수유동 1 3층301호", "서울특별시", "강북구", "수유동"), "법원": "고양지원", "사건번호": "2024타경1"}
    build_site.CACHES["aee"] = {"고양지원|2024타경1": {"items": [it for it, _ in MIXED]}}
    try:
        html = build_site.aee_section(r)
    finally:
        build_site.CACHES["aee"] = {}
    assert "이 물건의 요항표를 찾지 못했습니다" in html and "용미리" not in html


def test_neighbouring_district_is_not_hidden():
    # 서대문구 북가좌동 351-20: 감정서가 옆 동네 역으로 위치를 적었다 (맞는 설명)
    r = row("서울특별시 서대문구 북가좌동 351-20 2층가호", "서울특별시", "서대문구", "북가좌동", "다세대주택")
    items = [item("00082003", LOC, '대상물건은 서울특별시 은평구 증산동 소재 "증산역(지하철6호선)" 북동측 인근에 위치함.')]
    assert aee_match.pick(items, r) == (items, "all")


def test_single_group_in_another_city():
    items = [item("00082003", LOC, "본건은 경기도 파주시 운정동 소재 '운정역' 인근에 위치함."),
             item("00082003", BUILD, "4층 건물 내 제3층 제302호로서")]
    ours = row("경기도 고양시 일산동구 성석동 1 3층302호", "경기도", "고양시 일산동구", "성석동")
    assert aee_match.pick(items, ours)[1] == "all"                 # 우리 호수가 적혀 있다
    assert aee_match.pick(items, {**ours, "물건명": "경기도 고양시 일산동구 성석동 1 2층201호"})[1] == "none"


def test_bracket_hash_labels_and_ho_list():
    items = [item("00082003", LOC, '[본건#1-6]은 경기도 고양시 덕양구 원흥동 소재 "공원" 인근.\n'
                                   '[본건#7]은 경기도 고양시 덕양구 삼송동 소재 "삼송역" 인근.'),
             item("00082003", BUILD, "[본건#1-6]은 9층 건 내,\n제1층 제114,115,116호로서\n\n[본건#7]은 24층 건 내,\n제9층 912호로서"),
             item("00082003", ETC, "[본건#1-7] 공히 임대현황은 미상입니다.")]
    r = row("경기도 고양시 덕양구 삼원로 51 1층115호 (원흥동,줌하이필드)", "경기도", "고양시 덕양구", "원흥동")
    text = joined(aee_match.pick(items, r)[0])
    assert "제114,115,116호" in text and "임대현황" in text and "삼송" not in text and "912호" not in text


def test_unresolvable_labels_are_kept():
    items = [item("00082003", LOC, "본건은 서울시 서초구 양재동 소재 '연구원' 인근."),
             item("00082003", BUILD, "19층 건물 내 1층 1177호 외 48개호수로서"),
             item("00082003", USE, "-기호1:공실.\n\n-기호2,3:골프존.")]
    r = row("서울특별시 서초구 매헌로 16 1층리빙관1층152호 (양재동,하이브랜드)", "서울특별시", "서초구", "양재동", "판매시설")
    assert aee_match.pick(items, r) == (items, "all")


def test_two_labels_in_one_line_kept_for_both():
    items = [item("00082003", USE, "본건 기호1은 사무소로, 기호2는 음식점으로 이용중임."),
             item("00082003", BUILD, "<기호 1>\n제지하1층 제디비04호\n<기호 2>\n제1층 제디109호")]
    text = joined(aee_match.pick(items, row("서울 동작구 노량진동 16-1 1층디109호", "서울특별시", "동작구", "노량진동"))[0])
    assert "음식점" in text and "디109호" in text and "디비04호" not in text


@pytest.mark.parametrize("text, want", [
    ("기호4~7 :", {4, 5, 6, 7}), ('기호"2" - "9" :', set(range(2, 10))), ("일련번호 (1), (2) :", {1, 2}),
    ("기호(가),(나) 공히", {1, 2}), ("<기호 1>", {1}), ("기호 1(205호):", {1}),
])
def test_label_numbers(text, want):
    assert aee_match.label_numbers(text) == want


@pytest.mark.parametrize("text, want", [
    ("제16층 제케이에이1607호", {"1607"}), ("지하철 3호선", set()), ("101호 외 7개호", {"101"}),
    ("101~103호", {"101", "102", "103"}), ("2층가호", {"가"}), ("제비층 제02호", {"2"}), ("4층401-2호", {"401-2"}),
])
def test_ho_numbers(text, want):
    assert aee_match.ho_numbers(text) == want
