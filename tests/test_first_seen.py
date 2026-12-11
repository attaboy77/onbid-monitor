"""신규 판정(최초발견일) 시험.

    python -m pytest tests/test_first_seen.py
"""
import json
import pathlib
import sys

import pandas as pd
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import kst  # noqa: E402
import name_guard  # noqa: E402
import onbid_collect2 as oc  # noqa: E402

NAME = "court_commercial_first_seen.json"
CATEGORY = {**oc.CATEGORIES[0], "구분": "상가"}
A, B, C = "고양지원 2025타경5991-1", "서울중앙지방법원 2025타경103434-1", "서울서부지방법원 2025타경51302-1"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(oc, "OUT_DIR", tmp_path)
    day = {"v": "2026-12-11"}
    monkeypatch.setattr(kst, "today", lambda: day["v"])
    return tmp_path, day


def run(ids):
    """save_output 을 한 번 돌리고 {물건관리번호: 신규} 를 돌려준다."""
    out = pd.DataFrame({c: [None] * len(ids) for c in oc.OUTPUT_COLUMNS if c != "신규"})
    out["물건관리번호"] = ids
    oc.save_output(out, CATEGORY, "court", NAME, ["물건관리번호"])
    df = pd.read_csv(oc.output_path(CATEGORY, "court"), dtype=str, keep_default_na=False)
    return dict(zip(df["물건관리번호"], df["신규"]))


def stored(tmp_path):
    return json.loads((tmp_path / NAME).read_text(encoding="utf-8"))


def test_first_run_marks_nothing(env):
    tmp_path, _ = env
    assert run([A, B]) == {A: "", B: ""}
    assert stored(tmp_path) == {A: None, B: None}


def test_same_day_rerun_keeps_new(env):
    tmp_path, day = env
    day["v"] = "2026-12-10"
    run([A])
    day["v"] = "2026-12-11"
    assert run([A, B]) == {A: "", B: "Y"}       # 아침 실행
    assert run([A, B]) == {A: "", B: "Y"}       # 같은 날 두 번째 실행에도 남는다
    assert stored(tmp_path) == {A: None, B: "2026-12-11"}
    day["v"] = "2026-12-12"
    assert run([A, B]) == {A: "", B: ""}        # 다음 날엔 신규가 아니고 날짜는 덮이지 않는다
    assert stored(tmp_path)[B] == "2026-12-11"


def test_reappearing_item_gets_new_date(env):
    tmp_path, day = env
    run([A, C])
    day["v"] = "2026-12-12"
    run([A])                                      # C 가 목록에서 빠짐
    assert C not in stored(tmp_path)
    day["v"] = "2026-12-15"
    assert run([A, C]) == {A: "", C: "Y"}        # 돌아오면 다시 신규
    assert stored(tmp_path)[C] == "2026-12-15"


def test_name_like_key_is_not_stored(env):
    tmp_path, _ = env
    run([A])
    flags = run([A, "홍길동 임차인"])
    assert "홍길동 임차인" not in stored(tmp_path)
    assert flags["홍길동 임차인"] == "Y"
    assert name_guard.validate_first_seen(tmp_path / NAME) == []


def test_guard_rejects_bad_file(tmp_path):
    p = tmp_path / NAME
    p.write_text(json.dumps({"홍길동": "2026-12-11", A: "어제"}, ensure_ascii=False), encoding="utf-8")
    assert len(name_guard.validate_first_seen(p)) == 2
