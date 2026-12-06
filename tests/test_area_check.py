"""면적 신뢰도('면적확인') 시험. 평당 감정가 < 그날 목록 중앙값 × AREA_CHECK_RATIO(1/10)
그리고 평수 > AREA_CHECK_MIN_PY(100평) 일 때만 'Y'.

    python -m pytest tests/test_area_check.py     또는     python tests/test_area_check.py
"""
import pathlib
import sys

import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from onbid_collect2 import area_check_flags  # noqa: E402


def sample():
    """2026-12-06 상가 목록을 흉내 낸 것: 보통 물건 중앙값 2,462만원/평 + 문제 물건 3건 (평당 감정가 만원, 평수)."""
    normal = [2462] * 9 + [1800, 3000, 2600, 2300, 2900]
    rows = [{"물건명": f"보통{i}", "평당": v, "평수": 15.0 + i} for i, v in enumerate(normal)]
    rows += [
        {"물건명": "신당동 217-1", "평당": 0.4, "평수": 3133.6},        # 건물 전체 면적 → 걸려야 함
        {"물건명": "양지직매상가1층", "평당": 30.5, "평수": 1042.3},   # 건물 전체 면적 → 걸려야 함
        {"물건명": "풀향기주택", "평당": 309, "평수": 40.0},           # 면적은 맞고 유찰로 낮음 → 걸리면 안 됨
    ]
    df = pd.DataFrame(rows)
    df["감정가"] = df["평당"] * 1e4 * df["평수"]
    return df


def run():
    df = sample()
    flags = dict(zip(df["물건명"], area_check_flags(df)))
    want = {"신당동 217-1": "Y", "양지직매상가1층": "Y", "풀향기주택": ""}
    bad = {k: flags[k] for k, v in want.items() if flags[k] != v}
    others = [k for k, v in flags.items() if k.startswith("보통") and v]
    return bad, others


def test_area_check():
    bad, others = run()
    assert not bad and not others, (bad, others)


def test_threshold_follows_median():
    # 같은 물건이라도 그날 중앙값이 낮으면 걸리지 않는다 (임계가 고정값이 아님)
    df = sample()
    df["감정가"] = df["감정가"] / 10
    df.loc[df["물건명"] == "양지직매상가1층", "감정가"] = 30.5 * 1e4 * 1042.3
    flags = dict(zip(df["물건명"], area_check_flags(df)))
    assert flags["양지직매상가1층"] == ""


def test_small_item_not_flagged_when_median_drops():
    # 비싼 물건이 많아 중앙값이 높은 날: 평당 감정가가 임계 아래인 소형 물건도 평수가 100평 이하면 걸리지 않는다
    df = sample()
    df.loc[df["물건명"].str.startswith("보통"), "감정가"] *= 10        # 중앙값 2억4,620만원/평 → 임계 2,462만원/평
    df = pd.concat([df, pd.DataFrame([{"물건명": "지하 소형", "평당": 500, "평수": 12.0, "감정가": 500 * 1e4 * 12}])],
                   ignore_index=True)
    flags = dict(zip(df["물건명"], area_check_flags(df)))
    assert flags["지하 소형"] == "" and flags["풀향기주택"] == ""
    assert flags["신당동 217-1"] == "Y" and flags["양지직매상가1층"] == "Y"


def test_large_area_alone_is_not_enough():
    # 평수만 크고 평당 감정가가 보통이면 걸리지 않는다 (통상가 한 동 등)
    df = sample()
    df = pd.concat([df, pd.DataFrame([{"물건명": "통상가", "평당": 2000, "평수": 500.0, "감정가": 2000 * 1e4 * 500}])],
                   ignore_index=True)
    assert dict(zip(df["물건명"], area_check_flags(df)))["통상가"] == ""


if __name__ == "__main__":
    bad, others = run()
    print("어긋난 것:", bad or "없음", "· 보통 물건 중 걸린 것:", others or "없음")
    sys.exit(1 if bad or others else 0)
