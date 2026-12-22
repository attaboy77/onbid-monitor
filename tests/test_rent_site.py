"""사이트의 월세 시세 표시(build_site.rent_*): 표본 건수, 현금만으로 미달, 단독 참고, 연도 미반영."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import build_site as bs  # noqa: E402

BASE = {"유형": "연립다세대", "법정동": "내유동", "매칭범위": "같은 동", "건축연도": 2003.0, "연도출처": "건축물대장",
        "건축연도반영": "반영", "표본건수": 7, "실제월세건수": 7, "판정에쓴전세환산건수": 0, "시세월세": 70.0, "월세액_중앙값": 60.0,
        "필요월세": 65.0, "시세판정": "충족", "월세액만판정": "충족", "전환율": 6.2, "전환율지역": "경기", "전환율기준월": "2026-10"}


def page(**kw):
    rows = bs.rent_section({"_시세": {**BASE, **kw}})
    return " ".join(k + v for k, v in rows)


def test_sample_size_shown_in_list_and_detail():
    assert bs.rent_record({"_시세": BASE})["mktN"] == 7
    html = page()
    assert "<strong>7건</strong>" in html and "±10년" in html and "2003년 (건축물대장)" in html and bs.CASH_SHORT not in html
    assert "전세 환산 2건" in page(판정에쓴전세환산건수=2)


def test_cash_only_shortfall():
    assert bs.CASH_SHORT in page(월세액만판정="미달")
    assert bs.rent_record({"_시세": {**BASE, "월세액만판정": "미달"}})["mktCash"]
    assert bs.CASH_SHORT not in page(월세액만판정="미달", 시세판정="미달")     # 이미 미달이면 덧붙이지 않는다


def test_inherited_deposit_is_said():
    row = {"_시세": BASE, "_위험임차인": True}
    assert bs.rent_record(row)["mktDep"] and bs.NO_DEPOSIT in dict(bs.rent_section(row))["시세 판정"]
    assert not bs.rent_record({"_시세": BASE})["mktDep"] and bs.NO_DEPOSIT not in page()
    assert not bs.rent_record({**row, "_시세": {**BASE, "시세판정": "미달"}})["mktDep"]


def test_detached_house_is_reference_only():
    rec = bs.rent_record({"_시세": {**BASE, "유형": "단독다가구", "월세액만판정": "미달"}})
    assert rec["mktV"] == "참고" and not rec["mktCash"]
    html = page(유형="단독다가구")
    assert "참고" in html and "<strong class=\"\">충족" not in html


def test_year_not_used_is_said():
    html = page(건축연도반영="연도 모름", 건축연도=float("nan"))
    assert "건축연도를 몰라" in html and "±10년" not in html
    assert "5건이 안 돼" in page(건축연도반영="거래 부족")
    assert bs.rent_record({"_시세": {**BASE, "건축연도반영": "연도 모름"}})["mktYear"] == "연도 미반영"


def test_missing_match():
    for m in (None, {"유형": "아파트", "시세판정": "매칭불가"}, {**BASE, "표본건수": 0}):
        assert bs.rent_section({"_시세": m}) is None and bs.rent_record({"_시세": m}) == {"mkt": None}
    assert "금액을 적지 않습니다" in page(시세월세=float("nan"), 표본건수=2)
    assert bs.load_rent_match("1999-01-01") == {}
