"""실질매입가·감정가대비 시험: 보증금을 모르면 숫자 대신 '보증금 모름', 1 을 넘으면 경고.

필요월세·순위에는 넣지 않고 보여주기만 한다. 보증금을 모르는 물건을 0 원으로 계산하면
가장 싸 보여 위로 올라오므로(2026-12-12 주택 1위 씨티뷰), 0 을 금액으로 쓰지 않는 것이 핵심이다.

    python -m pytest tests/test_deposit_columns.py     또는     python tests/test_deposit_columns.py
"""
import pathlib
import sys

import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import build_site  # noqa: E402
from court_rights import DEPOSIT_UNKNOWN, add_deposit_columns  # noqa: E402


def frame(rows):
    base = {"감정가": 376_000_000, "가정낙찰가": 2_320_000, "인수보증금": None, "선순위임차인수": None,
            "인수위험": None, "경고": "🔴 유찰15회"}
    return pd.DataFrame([{**base, **r} for r in rows])


def test_unknown_deposit_not_a_number():
    """인수위험이 있거나 선순위 임차인이 있는데 보증금이 0·빈칸이면 두 칸 모두 '보증금 모름'."""
    df = add_deposit_columns(frame([
        {"인수위험": "선순위임차인 인수", "인수보증금": 0, "선순위임차인수": 1},   # 씨티뷰 꼴
        {"인수위험": "인수권리 있음", "인수보증금": None},
        {"인수위험": None, "선순위임차인수": 2, "인수보증금": 0},
    ]))
    assert list(df["실질매입가"]) == [DEPOSIT_UNKNOWN] * 3
    assert list(df["감정가대비"]) == [DEPOSIT_UNKNOWN] * 3
    assert all(w == "🔴 인수보증금미상 🔴 유찰15회" for w in df["경고"])   # 비싸게 산다가 아니라 미상


def test_no_risk_zero_deposit_computed():
    """보증금 0 이고 인수위험도 선순위 임차인도 없으면 실질매입가 = 가정낙찰가 로 정상 계산."""
    df = add_deposit_columns(frame([{"가정낙찰가": 60_930_000, "감정가": 813_000_000, "인수보증금": 0,
                                     "선순위임차인수": 0, "인수위험": ""}]))
    assert df.iloc[0]["실질매입가"] == 60_930_000
    assert df.iloc[0]["감정가대비"] == round(60_930_000 / 813_000_000, 2)
    assert df.iloc[0]["경고"] == "🔴 유찰15회"


def test_over_appraisal_warned():
    """소만마을: 가정낙찰가 232만 + 인수보증금 4억 → 감정가 3.76억의 1.07배. 경고가 붙는다."""
    df = add_deposit_columns(frame([{"인수위험": "선순위임차인 인수", "인수보증금": 400_000_000, "선순위임차인수": 1}]))
    row = df.iloc[0]
    assert row["실질매입가"] == 402_320_000
    assert row["감정가대비"] == 1.07
    assert row["경고"] == "🔴 감정가초과매입(1.07배) 🔴 유찰15회"


def test_under_appraisal_no_warning():
    df = add_deposit_columns(frame([{"인수위험": "선순위임차인 인수", "인수보증금": 100_000_000, "선순위임차인수": 1}]))
    assert df.iloc[0]["감정가대비"] == round(102_320_000 / 376_000_000, 2)
    assert "감정가초과" not in df.iloc[0]["경고"]


def test_no_deposit_over_one_not_warned():
    """유찰 0회 물건이 공식의 5% 가산(최저가 × 1.05)만으로 1.05배가 되는 것은 경고하지 않는다."""
    df = add_deposit_columns(frame([{"가정낙찰가": 105_000_000, "감정가": 100_000_000, "인수보증금": 0,
                                     "선순위임차인수": 0, "인수위험": ""}]))
    assert df.iloc[0]["감정가대비"] == 1.05
    assert df.iloc[0]["경고"] == "🔴 유찰15회"


def test_list_cell_hides_warning_text():
    """목록의 '기타 권리·비고' 셀에서는 두 문구를 뺀다. 상세·텔레그램이 쓰는 risk_parts 에는 남는다."""
    from onbid_telegram import risk_parts

    row = {"출처": "경매", "경고": "🔴 감정가초과매입(1.07배) 🔴 인수보증금미상 🔴 대금미납1회", "권리확인": None,
           "인수위험": None, "인수보증금": None}
    parts = risk_parts(row)["other"]
    assert any(t.startswith("감정가초과매입") for t in parts) and "인수보증금미상" in parts
    shown = " ".join(t for t in parts if not t.startswith(build_site.LIST_HIDDEN_WARNINGS))
    assert "감정가초과" not in shown and "미상" not in shown and "대금미납1회" in shown


def test_idempotent():
    """court_rights 를 같은 날 다시 돌려도 경고가 한 번만 붙는다."""
    df = frame([{"인수위험": "선순위임차인 인수", "인수보증금": 400_000_000, "선순위임차인수": 1},
                {"인수위험": "선순위임차인 인수", "인수보증금": 0, "선순위임차인수": 1}])
    once = add_deposit_columns(df.copy())
    twice = add_deposit_columns(once.copy())
    pd.testing.assert_frame_equal(once, twice)


def test_rank_and_rent_untouched():
    """순위·필요월세에 쓰는 칸은 바꾸지 않는다."""
    df = frame([{"인수위험": "선순위임차인 인수", "인수보증금": 400_000_000, "선순위임차인수": 1}])
    df["필요월세"], df["평당필요월세"] = 510_558, 41_200
    out = add_deposit_columns(df.copy())
    assert list(out["가정낙찰가"]) == list(df["가정낙찰가"])
    assert list(out["필요월세"]) == list(df["필요월세"]) and list(out["평당필요월세"]) == list(df["평당필요월세"])


def test_site_text():
    assert build_site.appr_ratio_text({"감정가대비": DEPOSIT_UNKNOWN}) == "모름"     # 목록 칸은 짧게
    assert build_site.appr_ratio({"감정가대비": DEPOSIT_UNKNOWN}) is None       # 정렬은 맨 뒤
    assert build_site.appr_ratio_text({"감정가대비": 1.875}) == "1.88배"
    assert build_site.appr_ratio_text({"감정가대비": None}) == "-"


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-v"]))
