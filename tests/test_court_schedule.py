"""경매 최저매각가를 기일내역(gdsDspslDxdyLst)으로 바꾸는 시험.

목록 API 의 minmaePrice 는 '직전에 열린 기일의 가격'이라 유찰 1회 이상이면 한 회차 뒤처진다
(2026-12-12 기준 유찰 1회 이상 141건, 고양 1.43배·서울 1.25배 과대). 다음 기일의 진짜 최저가는
상세 응답의 기일내역에만 있다.

고정 자료 tests/fixtures/court_dxdy_2026-12-12.json 은 2026-12-12 에 받은 상세 응답 4건에서
기일내역만 추린 것이다 (날짜·시각·법정 호실·코드·가격뿐, 사람 이름 없음).
원본 응답에는 실명이 들어 있어 저장소에 넣지 않는다.

    python -m pytest tests/test_court_schedule.py     또는     python tests/test_court_schedule.py
"""
import copy
import json
import pathlib
import sys

import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import court_collect  # noqa: E402
from court_rights import (  # noqa: E402
    detail_due, detail_entry, item_key, next_sale, schedule_rows, schedule_stale, validate_detail_cache,
)

FIXTURE = pathlib.Path(__file__).resolve().parent / "fixtures" / "court_dxdy_2026-12-12.json"
RAW = json.loads(FIXTURE.read_text(encoding="utf-8"))
TODAY = "2026-12-12"

# (고정 자료 키, 법원, 사건번호, 물건번호, 유찰횟수, 감정가, 목록 최저매각가(지금 CSV), 기대 최저매각가, 기대 매각기일)
CASES = [
    ("고양지원 2025타경63930 #1", "고양지원", "2025타경63930", 1, 8, 813_000_000, 66_960_000, 46_870_000, "20261229"),
    ("고양지원 2024타경74440 #1", "고양지원", "2024타경74440", 1, 5, 518_000_000, 124_372_000, 87_060_000, "20261222"),
    ("고양지원 2024타경74440 #2", "고양지원", "2024타경74440", 2, 5, 431_000_000, 124_372_000, 72_438_000, "20261222"),
    ("서울중앙지방법원 2025타경104220 #1", "서울중앙지방법원", "2025타경104220", 1, 2, 179_000_000, 143_200_000,
     114_560_000, "20261217"),
]


def rows_of(key):
    return schedule_rows(RAW[key])


def frame():
    """지금 CSV 와 같은 목록 값을 가진 물건 4건."""
    return pd.DataFrame([{
        "법원": court, "사건번호": case, "물건번호": item, "유찰횟수": failed, "감정가": appraisal,
        "최저매각가": listed, "최저가율(%)": round(listed / appraisal * 100), "매각기일": sale,
        "입찰시작": sale + "1000", "입찰마감": sale + "1000",
    } for _, court, case, item, failed, appraisal, listed, _, sale in CASES])


def cache_for(df, fetched=TODAY):
    cache = {}
    for (key, *_), (_, row) in zip(CASES, df.iterrows()):
        entry = detail_entry(RAW[key], row["매각기일"], fetched)
        cache[item_key(row)] = entry
    return cache


def test_next_sale_matches_expected():
    for key, *_, price, sale in CASES:
        upcoming = next_sale(rows_of(key))
        assert upcoming is not None, key
        assert (upcoming["price"], upcoming["ymd"]) == (price, sale), key


def test_same_case_items_split():
    """74440 은 한 사건에 물건 2개. 목록은 둘 다 124,372,000 이지만 기일내역은 물건별로 다르다."""
    one = next_sale(rows_of("고양지원 2024타경74440 #1"))
    two = next_sale(rows_of("고양지원 2024타경74440 #2"))
    assert one["price"] == 87_060_000 and two["price"] == 72_438_000
    assert one["price"] != two["price"]


def test_apply_schedule_replaces_list_price():
    df = frame()
    court_collect.apply_schedule(df, cache_for(df), TODAY)
    for (key, *_, appraisal, listed, price, sale), (_, row) in zip(CASES, df.iterrows()):
        assert row["최저매각가"] == price, key
        assert row["매각기일"] == sale, key
        assert row["입찰시작"] == sale + "1000", key
        assert row["최저가율(%)"] == round(price / appraisal * 100), key
        assert row["최저가출처"] == court_collect.SRC_SCHEDULE, key
    # 같은 사건의 두 물건이 서로 다른 값으로 갈라진다
    assert df.loc[1, "최저매각가"] != df.loc[2, "최저매각가"]


def test_failed_rows_counted():
    """8회 유찰 물건에 유찰 행이 정말 8개 (목록 유찰횟수와 일치하면 낡지 않음)."""
    for key, _, _, _, failed, *_, sale in CASES:
        rows = rows_of(key)
        assert sum(r["rslt"] == "002" for r in rows) == failed, key
        assert not schedule_stale({"dxdy": rows}, sale, failed), key


def test_decision_day_excluded():
    """kind 02(매각결정기일)는 결과가 비어 있어도 입찰 기일이 아니다."""
    rows = [r for r in rows_of("고양지원 2025타경63930 #1") if not (r["kind"] == "01" and r["rslt"] is None)]
    assert any(r["kind"] == "02" and r["rslt"] is None for r in rows)
    assert next_sale(rows) is None


def test_earliest_upcoming_chosen():
    rows = rows_of("서울중앙지방법원 2025타경104220 #1")
    later = dict(next_sale(rows), ymd="20270121", price=91_648_000)
    assert next_sale(rows + [later])["ymd"] == "20261217"


def test_no_upcoming_keeps_list_and_marks():
    df = frame()
    cache = cache_for(df)
    key = item_key(df.loc[0])
    cache[key]["dxdy"] = [r for r in cache[key]["dxdy"] if r["rslt"] is not None or r["kind"] != "01"]
    court_collect.apply_schedule(df, cache, TODAY)
    assert df.loc[0, "최저매각가"] == 66_960_000
    assert df.loc[0, "최저가출처"] == court_collect.SRC_NO_UPCOMING
    assert (df["최저가출처"] != court_collect.SRC_SCHEDULE).sum() == 1


def test_missing_detail_marks():
    df = frame()
    cache = cache_for(df)
    del cache[item_key(df.loc[3])]
    court_collect.apply_schedule(df, cache, TODAY)
    assert df.loc[3, "최저매각가"] == 143_200_000
    assert df.loc[3, "최저가출처"] == court_collect.SRC_NO_DETAIL


def test_stale_triggers_refetch():
    key = "고양지원 2025타경63930 #1"
    entry = detail_entry(RAW[key], "20261229", "2026-12-10")
    entry["spec"] = {"문서": "AB", "작성일": 20261109}       # 명세서가 있어도 기일내역이 낡으면 다시 받는다
    assert not detail_due(entry, "20261229", TODAY, failed=8)
    # 목록 유찰횟수가 늘었다 (그새 유찰됨)
    assert detail_due(entry, "20261229", TODAY, failed=9)
    # 캐시의 예정 기일이 목록 매각기일과 다르다 (변경·연기) — sale 이 같아도 예정 행이 다르면
    moved = copy.deepcopy(entry)
    moved["dxdy"][-2]["ymd"] = "20270112"
    assert detail_due(moved, "20261229", TODAY, failed=8)
    # 기일내역이 없는 예전 항목
    old = {k: v for k, v in entry.items() if k != "dxdy"}
    assert detail_due(old, "20261229", TODAY, failed=8)
    # 오늘 이미 받았으면 어긋나도 오늘은 다시 받지 않는다
    assert not detail_due(dict(entry, fetched=TODAY), "20261229", TODAY, failed=9)
    # 단, 기일내역이 아예 없는 예전 항목은 오늘 받았어도 다시 받는다 (2026-12-12 아침 실행분 12건)
    assert detail_due(dict(old, fetched=TODAY), "20261229", TODAY, failed=8)


def test_stale_not_used_unless_fetched_today():
    df = frame()
    cache = cache_for(df, fetched="2026-12-10")
    df.loc[0, "유찰횟수"] = 9            # 목록과 어긋난 캐시
    court_collect.apply_schedule(df, cache, TODAY)
    assert df.loc[0, "최저매각가"] == 66_960_000
    assert df.loc[0, "최저가출처"] == court_collect.SRC_STALE
    assert df.loc[1, "최저가출처"] == court_collect.SRC_SCHEDULE


def test_sale_amount_captured():
    """dspslAmt → amt. 고정 자료는 모두 None/0 이라 None. 매각된 회차의 금액은 정수로 담긴다."""
    for key, *_ in CASES:
        assert all(r["amt"] is None for r in rows_of(key)), key
    sold = {"gdsDspslDxdyLst": [
        {"dxdyYmd": "20260623", "dxdyHm": "1000", "auctnDxdyKndCd": "01", "auctnDxdyRsltCd": "001",
         "tsLwsDspslPrc": 160153000, "dspslAmt": 171000000},
        {"dxdyYmd": "20260630", "dxdyHm": "1400", "auctnDxdyKndCd": "02", "auctnDxdyRsltCd": "003",
         "tsLwsDspslPrc": None, "dspslAmt": 0},
        {"dxdyYmd": "20260701", "dxdyHm": "1000", "auctnDxdyKndCd": "01", "auctnDxdyRsltCd": "002",
         "tsLwsDspslPrc": 1, "dspslAmt": "171000000"},
    ]}
    rows = schedule_rows(sold)
    assert [r["amt"] for r in rows] == [171_000_000, None, 171_000_000]
    assert set(rows[0]) == {"ymd", "hm", "kind", "rslt", "price", "amt"}
    entry = {"dxdy": rows, "sale": "", "fetched": TODAY, "used": TODAY}
    assert validate_detail_cache({"고양지원|2025타경1|1": entry}) == []
    entry["dxdy"][0]["amt"] = "171000000"                # 글자 금액은 캐시에 들어가면 안 된다
    assert validate_detail_cache({"고양지원|2025타경1|1": entry})


def test_cache_validates():
    df = frame()
    cache = cache_for(df)
    assert validate_detail_cache(json.loads(json.dumps(cache, ensure_ascii=False))) == []
    bad = copy.deepcopy(cache)
    next(iter(bad.values()))["dxdy"][0]["place"] = "제101호 입찰법정"
    assert validate_detail_cache(bad)


# 오늘 상가 CSV 의 평수·층 (수익 컬럼 계산에 쓰인다)
AREA = [12.4, 13.5, 11.2, 14.1]


def collected_csv(tmp_path, slug="commercial"):
    """court_collect 가 목록 가격으로 쓴 CSV 를 흉내낸다 (수익 컬럼도 목록 가격 기준)."""
    from onbid_collect2 import add_rent_columns

    df = frame()
    df["최저가출처"] = court_collect.SRC_NO_DETAIL         # court_collect 단계에서는 기일내역이 없었다
    df["경고"] = ""
    df["배분요구종기"] = ""
    df["물건관리번호"] = [f"{c} {n}-{i}" for c, n, i in zip(df["법원"], df["사건번호"], df["물건번호"])]
    df["평수"], df["층"], df["지하여부"] = AREA, 1, ""
    category = next(c for c in court_collect.CATEGORIES if c["slug"] == slug)
    add_rent_columns(df, "감정가", category, min_price_col="최저매각가")
    path = tmp_path / f"court_{slug}_2026-12-12.csv"
    df.to_csv(path, index=False, encoding="utf-8-sig")    # 다시 읽으면 매각기일이 숫자로 읽힌다
    return df, path


def run_rights(tmp_path, slug="commercial"):
    """court_rights.process (사이트 접속 없음) → main 처럼 CSV 로 썼다가 다시 읽은 결과."""
    import court_rights

    df, path = collected_csv(tmp_path, slug)
    details = cache_for(df)                               # court_rights 단계에서 갱신된 상세 캐시
    rank_col = "1층환산 평당필요월세" if slug == "commercial" else "평당필요월세"
    out = court_rights.process(path, None, {}, details, TODAY, rank_col, {"pdf": 0})
    written = tmp_path / "written.csv"
    out.to_csv(written, index=False, encoding="utf-8-sig")
    return pd.read_csv(written, dtype={"매각기일": str, "입찰시작": str, "입찰마감": str})


def test_court_rights_step_keeps_schedule_price(tmp_path):
    """court_collect 가 목록 가격으로 CSV 를 쓴 뒤 court_rights 단계에서 기일내역이 처음 생긴 경우.

    워크플로는 court_collect.py → court_rights.py 순서다. court_rights 가 상세를 새로 받아 상세 캐시를
    갱신하고 CSV 를 덮어쓰므로, 그때 다시 적용하지 않으면 옛 가격이 남는다 (2026-12-12 에 32건).
    """
    from onbid_collect2 import assumed_bid_price, required_monthly_rent

    back = run_rights(tmp_path)
    for (key, *_, appraisal, listed, price, sale), (_, row), py in zip(CASES, back.iterrows(), AREA):
        assert row["최저매각가"] == price, key
        assert row["매각기일"] == sale, key
        assert row["입찰시작"] == row["입찰마감"] == sale + "1000", key
        assert row["최저가율(%)"] == round(price / appraisal * 100), key
        assert row["최저가출처"] == court_collect.SRC_SCHEDULE, key
        # 수익 컬럼도 새 가격 기준 (상가 취득세 4.6%)
        bid = assumed_bid_price(appraisal, price)
        assert row["가정낙찰가"] == round(bid, -4), key
        assert row["필요월세"] == required_monthly_rent(bid, 0.046), key
        assert row["1층환산 평당필요월세"] == round(required_monthly_rent(bid, 0.046) / py, -2), key
    assert back.loc[1, "최저매각가"] != back.loc[2, "최저매각가"]     # 74440 #1·#2 가 갈라진다


def test_court_rights_hand_checked_63930(tmp_path):
    """공식부터 따로 검산한 값: 최저가 46,870,000 / 가정낙찰 60,931,000 (×1.3 상한) / 1층환산 41,174 근처.

    CSV 의 가정낙찰가는 만 원, 1층환산은 백 원 단위로 반올림해 쓴다.
    """
    row = run_rights(tmp_path).iloc[0]
    assert row["사건번호"] == "2025타경63930"
    assert row["최저매각가"] == 46_870_000
    assert row["가정낙찰가"] == round(60_931_000, -4)
    assert abs(row["1층환산 평당필요월세"] - 41_174) <= 50


def test_court_rights_residential_tax(tmp_path):
    """주택 CSV 는 취득세 1.1% 로 다시 계산한다 (상가 4.6% 가 섞이면 주택 전체 필요월세가 어긋난다)."""
    from onbid_collect2 import assumed_bid_price, required_monthly_rent

    back = run_rights(tmp_path, "residential")
    for (key, *_, appraisal, listed, price, sale), (_, row) in zip(CASES, back.iterrows()):
        bid = assumed_bid_price(appraisal, price)
        assert row["필요월세"] == required_monthly_rent(bid, 0.011), key
        assert row["필요월세"] != required_monthly_rent(bid, 0.046), key
        assert pd.isna(row["1층환산 평당필요월세"]), key


def test_reprice_idempotent(tmp_path):
    """TOP 선정 전과 판정 뒤 두 번 적용해도 한 번 적용과 같다."""
    import court_rights

    df, path = collected_csv(tmp_path)
    details = cache_for(df)
    category = court_rights.category_of(path)
    once = court_rights.reprice(pd.read_csv(path, encoding="utf-8-sig"), details, TODAY, category)
    twice = court_rights.reprice(once.copy(), details, TODAY, category)
    pd.testing.assert_frame_equal(once, twice)


def test_category_of():
    import court_rights

    assert court_rights.category_of("data/court_commercial_2026-12-12.csv")["acq_tax_rate"] == 0.046
    assert court_rights.category_of("data/court_residential_2026-12-12.csv")["acq_tax_rate"] == 0.011
    try:
        court_rights.category_of("data/court_other_2026-12-12.csv")
    except ValueError:
        pass
    else:
        raise AssertionError("모르는 구분은 오류여야 한다")


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-v"]))
