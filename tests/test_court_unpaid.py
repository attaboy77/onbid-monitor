"""대금 미납 이력(결과코드 010) 표시 시험: 낙찰·미납 횟수 컬럼, '경고' 문구, 상세페이지 기일내역 표.

낙찰자가 입찰보증금을 포기하고 대금을 내지 않은 물건은 큰 문제가 있다는 신호인데 어디에도 안 보였다.
순위·필터는 건드리지 않고 보여주기만 한다.

    python -m pytest tests/test_court_unpaid.py     또는     python tests/test_court_unpaid.py
"""
import pathlib
import sys

import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import build_site  # noqa: E402
import court_collect  # noqa: E402
from court_rights import schedule_counts  # noqa: E402

TODAY = "2026-12-12"
KEY = "서울중앙지방법원|2025타경1|1"


def row_(ymd, hm, kind, rslt, price, amt=None):
    return {"ymd": ymd, "hm": hm, "kind": kind, "rslt": rslt, "price": price, "amt": amt}


# 캐시에서 실제로 본 흐름 (서울중앙 물건): 매각 → 허가 → 미납 → 같은 최저가로 재매각 → 매각 → 불허가 → 재매각
ROWS = [
    row_("20260519", "1000", "01", "002", 200_192_000),
    row_("20260623", "1000", "01", "001", 160_153_000, 171_000_000),
    row_("20260630", "1400", "02", "003", None),
    row_("20260810", "1600", "03", "010", 0),
    row_("20260901", "1000", "01", "002", 160_153_000),
    row_("20261006", "1000", "01", "001", 128_122_000),
    row_("20261013", "1400", "02", "005", None),
    row_("20261110", "1000", "01", "002", 128_122_000),
    row_("20261215", "1000", "01", None, 102_497_000),
    row_("20261222", "1400", "02", None, 0),
]


def frame(warning="⚠ 유찰3회"):
    return pd.DataFrame([{
        "법원": "서울중앙지방법원", "사건번호": "2025타경1", "물건번호": 1, "유찰횟수": 3, "감정가": 391_000_000,
        "최저매각가": 128_122_000, "최저가율(%)": 33, "매각기일": "20261215", "입찰시작": "202612151000",
        "입찰마감": "202612151000", "경고": warning,
    }])


def cache():
    return {KEY: {"dxdy": ROWS, "sale": "20261215", "fetched": TODAY, "used": TODAY}}


def test_counts():
    assert schedule_counts(ROWS) == (2, 1)
    assert schedule_counts([]) == (0, 0)


def test_columns_and_warning():
    df = court_collect.apply_schedule(frame(), cache(), TODAY)
    row = df.iloc[0]
    assert row["낙찰횟수"] == 2 and row["대금미납횟수"] == 1
    assert row["경고"] == "🔴 대금미납1회 ⚠ 유찰3회"
    assert row["최저매각가"] == 102_497_000          # 가격 교정은 그대로


def test_warning_idempotent():
    """court_collect 와 court_rights(두 번)가 같은 행에 다시 불러도 문구가 한 번만 붙는다."""
    df = court_collect.apply_schedule(frame(), cache(), TODAY)
    df = court_collect.apply_schedule(df, cache(), TODAY)
    df = court_collect.apply_schedule(df, cache(), TODAY)
    assert df.iloc[0]["경고"] == "🔴 대금미납1회 ⚠ 유찰3회"


def test_no_unpaid_no_warning():
    rows = [r for r in ROWS if r["rslt"] != "010"]
    df = court_collect.apply_schedule(frame(), {KEY: dict(cache()[KEY], dxdy=rows)}, TODAY)
    assert df.iloc[0]["대금미납횟수"] == 0
    assert df.iloc[0]["경고"] == "⚠ 유찰3회"


def test_no_schedule_blank():
    df = court_collect.apply_schedule(frame(""), {}, TODAY)
    assert df.iloc[0]["대금미납횟수"] is None and df.iloc[0]["낙찰횟수"] is None
    assert df.iloc[0]["경고"] == ""


def test_unpaid_text_not_inherit_risk():
    """미납 문구는 '기타 주의' 로 보이고, TOP 제외에 쓰이는 임차인·권리 위험으로 분류되지 않는다."""
    from onbid_telegram import risk_parts

    parts = risk_parts({"경고": "🔴 대금미납1회 ⚠ 유찰3회", "권리확인": None, "인수위험": None, "인수보증금": None})
    assert parts["other"] == ["대금미납1회"]
    assert parts["tenant"] == [] and parts["rights"] == []


def test_schedule_table(monkeypatch):
    monkeypatch.setitem(build_site.CACHES, "detail", cache())
    html = build_site.schedule_section(frame().iloc[0], TODAY)
    assert "<th>회차</th><th>기일</th><th>최저가</th><th>결과</th>" in html
    assert html.count("<tr>") == 1 + len(ROWS)
    assert "<td>1회</td>" in html and "<td>6회</td>" in html             # 매각기일만 회차를 센다
    assert "매각결정기일" in html and "대금지급기한" in html
    assert '<span class="risk">미납</span>' in html
    assert "최고가매각불허가결정" in html
    assert "최저가의 1.07배" in html                                     # 171,000,000 / 160,153,000
    assert "<strong>예정</strong>" in html
    assert html.count("1억 6,015만원") == 2                               # 재매각이 같은 가격으로 다시 시작


def test_schedule_table_absent_without_cache(monkeypatch):
    monkeypatch.setitem(build_site.CACHES, "detail", {})
    assert build_site.schedule_section(frame().iloc[0], TODAY) is None


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-v"]))
