"""가정낙찰가(assumed_bid_price) 단위 시험.

유찰이 거듭되면 최저매각가가 감정가의 10% 아래까지 떨어진다. 상한이 없으면
유찰 3회 이상 물건이 전부 '감정가 × 70%' 로 계산돼 최저매각가가 무시된다
(2026-12-11 기준 상가 109건 중 58건, 유찰 3회 이상은 100%).
그래서 가정낙찰가를 최저매각가 × 1.3 까지로 묶었다. 이 시험이 그 걸쇠다.

    python -m pytest tests/test_bid_cap.py     또는     python tests/test_bid_cap.py
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from onbid_collect2 import (  # noqa: E402
    ASSUMED_WIN_RATE,
    MIN_PRICE_CAP,
    MIN_PRICE_MARKUP,
    assumed_bid_price,
)

억 = 100_000_000

# (설명, 감정가, 최저매각가, 기대 가정낙찰가)
CASES = [
    # 유찰 전 — 최저가가 감정가에 가까우면 최저가 × 1.05 가 이긴다. 예전과 같아야 한다.
    ("유찰 0회 (최저=감정)", 1 * 억, 1 * 억, 1.05 * 억),
    # 최저가가 감정가의 80% — 최저가 × 1.05(0.84억)가 감정가 × 0.7(0.70억)보다 커서 바닥은 안 쓰인다.
    ("유찰 1회 (하한이 이김)", 1 * 억, 0.8 * 억, 0.84 * 억),
    # 최저가가 감정가의 60% — 감정가 × 0.7(0.70억)이 하한(0.63억)과 상한(0.78억) 사이. 바닥이 그대로 쓰인다.
    ("유찰 2~3회 (바닥이 1.3배 안쪽)", 1 * 억, 0.6 * 억, 0.70 * 억),
    # 여기서부터가 이번 수정의 핵심. 상한이 없으면 0.7억이 나왔다.
    ("유찰 3회 (최저가 절반)", 1 * 억, 0.5 * 억, 0.65 * 억),
    # 실제 물건: 일산서구 대화동, 8회 유찰. 상한 전 5.69억 → 상한 후 0.871억
    ("유찰 8회 (실제 물건)", 8.13 * 억, 0.67 * 억, 0.871 * 억),
    # 공매는 최저매각가가 없다. 감정가 × 70% 그대로여야 한다.
    ("공매 (최저매각가 없음)", 1 * 억, None, 0.70 * 억),
    # 감정가를 못 구한 물건은 최저가만으로 잡는다.
    ("감정가 없음", 0, 0.5 * 억, 0.525 * 억),
]


def run():
    failed = []
    for label, appraisal, min_price, want in CASES:
        got = assumed_bid_price(appraisal, min_price)
        if abs(got - want) > 1:
            failed.append((label, want, got))
    return failed


def test_assumed_bid_price():
    failed = run()
    assert not failed, failed


def test_cap_never_below_markup():
    """상한이 하한을 뚫지 못한다. 최저매각가 × 1.05 아래로는 절대 안 내려간다."""
    assert MIN_PRICE_CAP >= MIN_PRICE_MARKUP, "상한이 하한보다 낮으면 가정낙찰가가 뒤집힌다"
    for appraisal in (0, 0.1 * 억, 1 * 억, 50 * 억):
        for min_price in (0.1 * 억, 1 * 억, 5 * 억):
            got = assumed_bid_price(appraisal, min_price)
            assert got >= min_price * MIN_PRICE_MARKUP - 1, (appraisal, min_price, got)
            assert got <= max(min_price * MIN_PRICE_CAP, min_price * MIN_PRICE_MARKUP) + 1, (
                appraisal,
                min_price,
                got,
            )


def test_low_failure_count_unchanged():
    """유찰이 적어 최저가가 감정가에 가까운 물건은 예전 공식과 결과가 같아야 한다."""
    for appraisal in (1 * 억, 3 * 억, 10 * 억):
        for ratio in (1.0, 0.9, 0.8):          # 최저가 / 감정가
            min_price = appraisal * ratio
            old = max(min_price * MIN_PRICE_MARKUP, appraisal * ASSUMED_WIN_RATE)
            assert abs(assumed_bid_price(appraisal, min_price) - old) <= 1, (appraisal, ratio)


if __name__ == "__main__":
    failed = run()
    for label, want, got in failed:
        print(f"실패: {label} 기대 {want:,.0f} 실제 {got:,.0f}")
    print(f"{len(CASES)}개 중 {len(CASES) - len(failed)}개 통과")
    sys.exit(1 if failed else 0)
