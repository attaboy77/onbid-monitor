"""공개 사이트에 실명이 노출됐던 문장들이 규칙만으로 가려지는지, 오탐으로 가려졌던 문장은 그대로인지 본다.

실명이 든 원문은 저장소에 두지 않는다. tests/leaked_names.local.txt (.gitignore 됨)에서 읽는다.
가려지면 안 되는 문장은 tests/name_guard_keep.txt (실명 없음, 저장소에 둔다)에서 읽는다.
형식: 한 줄에 '가려져야 할 이름들(쉼표로)<TAB>원문'. 원문 속 줄바꿈은 역슬래시+n 두 글자로 적는다.
'#' 로 시작하는 줄은 주석. 파일이 없으면(CI 등) 건너뛴다.

    python -m pytest tests/test_name_guard_leaks.py     또는     python tests/test_name_guard_leaks.py
"""
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import build_site  # noqa: E402
import court_rights  # noqa: E402
import name_guard  # noqa: E402

CASES = pathlib.Path(__file__).with_name("leaked_names.local.txt")
NL = chr(10)
ESCAPED_NL = chr(92) + "n"


def load_cases():
    if not CASES.exists():
        return []
    cases = []
    # splitlines() 는 원문 속 특수 구분 문자에서도 끊으므로 줄바꿈 문자로만 나눈다.
    for line in CASES.read_text(encoding="utf-8").split(NL):
        if not line.strip() or line.startswith("#"):
            continue
        names, text = line.split(chr(9), 1)
        cases.append(([n for n in names.split(",") if n], text.replace(ESCAPED_NL, NL)))
    return cases


def check():
    """(문장 수, 놓친 문장 번호 목록). 이름 값은 출력하지 않는다."""
    cases = load_cases()
    missed = []
    for i, (names, text) in enumerate(cases, 1):
        masked = name_guard.mask_names_output(text)
        if not names or any(n in masked for n in names):
            missed.append(i)
    return len(cases), missed


def test_leaked_sentences_masked_by_rules():
    n, missed = check()
    if n == 0:
        pytest.skip("tests/leaked_names.local.txt 없음")
    assert not missed, f"규칙이 놓친 문장 번호: {missed}"


# 반대쪽: 가려지면 안 되는 문장. 실명이 없어 저장소에 둔다 (CI 에서도 돈다).
KEEP = pathlib.Path(__file__).with_name("name_guard_keep.txt")


def load_keep():
    return [line.replace(ESCAPED_NL, NL) for line in KEEP.read_text(encoding="utf-8").split(NL)
            if line.strip() and not line.startswith("#")]


def check_keep():
    """(문장 수, 가려진 문장 목록). 실명이 없는 문장이라 값을 그대로 보여 준다."""
    cases = load_keep()
    return len(cases), [t for t in cases if name_guard.mask_names_output(t) != t]


def test_keep_sentences_unchanged():
    n, changed = check_keep()
    assert n > 0
    assert not changed, "가려지면 안 되는데 바뀐 문장:\n" + NL.join(
        f"  {t}\n  → {name_guard.mask_names_output(t)}" for t in changed)


# 등기 권리에 딸린 이름. 이름은 지어낸 것이다. {} 자리만 가려지고 날짜·권리 이름은 남아야 한다.
RIGHT_NAMES = [
    "1. 2025.11.21.압류({}에 대하여)\n2. 2025.12.03.압류({}에 대하여)",
    "2025. 11. 21. 압류 ( {} 에 대하여 )",
    "2024.1.15. 가압류({}에 대한)",
    "2024.1.15. 근저당권({}에 관하여)",
    "2024.1.15. 압류 {}에 대하여",
    "{}에 대하여 2024.1.15. 압류, {}에 대하여 압류",
    "2024.1.15. 강제경매개시결정({})",
    "2024.1.15. 압류({}, {}에 대하여)",
    "2024.1.15. 압류({} 및 {}에 대하여)",
    "2024.1.15. 압류({}과 {}에 대하여)",
    "2024.1.15. 압류(토지, {}에 대하여)",
    "2024.1.15. 압류({} 외 2명)",
    "토지: 2024.1.15. 가압류({}에 대하여) 건물: 2023.2.1. 근저당권",
]


@pytest.mark.parametrize("template", RIGHT_NAMES)
@pytest.mark.parametrize("name", ["홍길동", "김철수", "이상민", "정리나", "이용수", "허준", "남궁민수"])
def test_names_after_registered_rights_are_masked(template, name):
    text = template.format(*[name] * template.count("{}"))
    want = template.format(*[name_guard.MASK] * template.count("{}"))
    masked = name_guard.mask_names_output(text)
    assert masked == want
    assert name_guard.find_names_output(text) and name_guard.mask_names_output(masked) == masked


LEAK = "1. 2025.11.21.압류(홍길동에 대하여)\n2. 2025.12.03.압류(김철수에 대하여)"
CLEAN = LEAK.replace("홍길동", name_guard.MASK).replace("김철수", name_guard.MASK)


def test_senior_right_is_masked_when_received_and_when_saved():
    """최선순위 칸: 상세 응답을 받을 때, 그리고 캐시를 저장하기 직전 (옛 규칙으로 저장된 글도 다시 가린다)."""
    got = court_rights.spec_summary({"dspslGdsDxdyInfo": {"tprtyRnkHypthcStngDts": LEAK}})
    assert got["최선순위"] == CLEAN and got["최선순위일자"] == 20251203
    old = {"가나지원|2026타경1|1": {"spec": {**got, "최선순위": LEAK, "비고": LEAK}}}
    assert court_rights.validate_detail_cache(json.loads(json.dumps(old)))          # 커밋 전 검사도 잡는다
    saved = json.loads(court_rights.detail_cache_text(old))["가나지원|2026타경1|1"]["spec"]
    assert saved["최선순위"] == saved["비고"] == CLEAN


def test_senior_right_is_masked_on_page():
    """저장된 글이 어떻든 상세 페이지에 쓰기 직전에 가린다."""
    page = dict(build_site.spec_rows({"최선순위": LEAK}))["최선순위 설정"]
    assert "홍길동" not in page and "김철수" not in page
    assert "2025.11.21.압류(○○○에 대하여)" in page and "2025.12.03.압류(○○○에 대하여)" in page


if __name__ == "__main__":
    n, missed = check()
    print(f"가려져야 할 문장 {n}개, 놓친 문장 번호: {missed or '없음'}")
    k, changed = check_keep()
    print(f"가려지면 안 되는 문장 {k}개, 바뀐 문장: {changed or '없음'}")
    sys.exit(1 if missed or n == 0 or changed else 0)
