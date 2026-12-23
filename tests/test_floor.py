"""층 파싱(extract_floor) 단위 시험. 온비드·법원경매가 같은 함수를 쓴다.

    python -m pytest tests/test_floor.py     또는     python tests/test_floor.py
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from onbid_collect2 import extract_floor  # noqa: E402

# (물건명, 기대 (층, 지하여부))
CASES = [
    # '비' 가 지하 표시인데 지상층으로 계산되던 것 (2026-12-06)
    ("서대문구 홍제동 192-29 비1층비101호", (1, "Y")),
    ("종로구 광화문오피시아빌딩 비층106호", (None, "Y")),
    ("종로구 광화문오피시아빌딩 비층107호", (None, "Y")),
    # '비동' 은 B동(건물 이름)이지 지하가 아니다
    ("야긴하이빌 비동 5층501호", (5, "")),
    ("한성네오빌 비동 3층302호", (3, "")),
    ("파로스프라자 비동 지1층비25호", (1, "Y")),   # 지1층 때문에 지하
    # 한글 바로 뒤에 숫자+층이 붙은 지상층을 못 읽던 것 (2026-12-06)
    ("양지직매상가1층", (1, "")),
    ("강선마을 상가동 에이2층6호", (2, "")),
    ("야긴하이빌 비동 5층501호", (5, "")),       # 지하 아님
]


def run():
    failed = []
    for text, want in CASES:
        got = extract_floor(text)
        if got != want:
            failed.append((text, want, got))
    return failed


def test_extract_floor():
    failed = run()
    assert not failed, failed


if __name__ == "__main__":
    failed = run()
    for text, want, got in failed:
        print(f"실패: {text!r} 기대 {want} 실제 {got}")
    print(f"{len(CASES)}개 중 {len(CASES) - len(failed)}개 통과")
    sys.exit(1 if failed else 0)


def test_floor_coefficient_is_reb_2026q3():
    """한국부동산원 2026년 3분기 집합상가 전국 층별효용비율 (2026-12-23 에 추측값에서 바꿈)."""
    from onbid_collect2 import floor_coefficient
    assert [floor_coefficient(f, "") for f in (1, 2, 3, 4, 5, 12)] == [1.0, 0.40, 0.33, 0.29, 0.29, 0.29]
    assert [floor_coefficient(f, "Y") for f in (1, 2, None)] == [0.33] * 3
    assert floor_coefficient(None, "") is None
