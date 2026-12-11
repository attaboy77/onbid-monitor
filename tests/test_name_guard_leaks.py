"""공개 사이트에 실명이 노출됐던 문장들이 규칙만으로 가려지는지, 오탐으로 가려졌던 문장은 그대로인지 본다.

실명이 든 원문은 저장소에 두지 않는다. tests/leaked_names.local.txt (.gitignore 됨)에서 읽는다.
가려지면 안 되는 문장은 tests/name_guard_keep.txt (실명 없음, 저장소에 둔다)에서 읽는다.
형식: 한 줄에 '가려져야 할 이름들(쉼표로)<TAB>원문'. 원문 속 줄바꿈은 역슬래시+n 두 글자로 적는다.
'#' 로 시작하는 줄은 주석. 파일이 없으면(CI 등) 건너뛴다.

    python -m pytest tests/test_name_guard_leaks.py     또는     python tests/test_name_guard_leaks.py
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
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
    import pytest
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


if __name__ == "__main__":
    n, missed = check()
    print(f"가려져야 할 문장 {n}개, 놓친 문장 번호: {missed or '없음'}")
    k, changed = check_keep()
    print(f"가려지면 안 되는 문장 {k}개, 바뀐 문장: {changed or '없음'}")
    sys.exit(1 if missed or n == 0 or changed else 0)
