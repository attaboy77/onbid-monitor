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


def test_stale_not_used_unless_fetched_today():
    df = frame()
    cache = cache_for(df, fetched="2026-12-10")
    df.loc[0, "유찰횟수"] = 9            # 목록과 어긋난 캐시
    court_collect.apply_schedule(df, cache, TODAY)
    assert df.loc[0, "최저매각가"] == 66_960_000
    assert df.loc[0, "최저가출처"] == court_collect.SRC_STALE
    assert df.loc[1, "최저가출처"] == court_collect.SRC_SCHEDULE


def test_cache_validates():
    df = frame()
    cache = cache_for(df)
    assert validate_detail_cache(json.loads(json.dumps(cache, ensure_ascii=False))) == []
    bad = copy.deepcopy(cache)
    next(iter(bad.values()))["dxdy"][0]["place"] = "제101호 입찰법정"
    assert validate_detail_cache(bad)


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-v"]))
