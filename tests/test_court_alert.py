"""법원경매 수집 실패 경고(court_alert.py)와 court_rights.py 의 오늘 날짜 고정.

2026-12-13: 사이트가 403 을 돌려 court CSV 가 안 생겼는데, continue-on-error 때문에 경고가 없었고
court_rights.py 는 latest_stamp() 로 12-12 파일을 골라 다시 덮어썼다.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import court_alert  # noqa: E402
import court_rights  # noqa: E402

TODAY = "2026-12-13"
YESTERDAY = "2026-12-12"


def touch(dir_, slug, stamp, text="a,b\n1,2\n"):
    path = dir_ / f"court_{slug}_{stamp}.csv"
    path.write_text(text, encoding="utf-8")
    return path


def test_alert_when_no_court_csv_today(tmp_path, monkeypatch):
    monkeypatch.setattr(court_alert, "OUT_DIR", tmp_path)
    touch(tmp_path, "commercial", YESTERDAY)      # 어제 파일은 있어도 소용없다
    text = court_alert.build_alert(TODAY, "failure")
    assert court_alert.HEADLINE in text
    assert "법원경매 수집 실패 — 오늘은 공매만" in text


def test_alert_when_step_succeeded_but_file_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(court_alert, "OUT_DIR", tmp_path)
    assert court_alert.HEADLINE in court_alert.build_alert(TODAY, "success")
    assert court_alert.HEADLINE in court_alert.build_alert(TODAY, "")


def test_alert_partial(tmp_path, monkeypatch):
    monkeypatch.setattr(court_alert, "OUT_DIR", tmp_path)
    touch(tmp_path, "commercial", TODAY)
    text = court_alert.build_alert(TODAY, "failure")
    assert "오늘 주택은 공매만" in text
    touch(tmp_path, "residential", TODAY)
    (tmp_path / f"court_commercial_{TODAY}.csv").unlink()
    assert "오늘 상가는 공매만" in court_alert.build_alert(TODAY, "failure")


def test_alert_step_failed_files_present(tmp_path, monkeypatch):
    monkeypatch.setattr(court_alert, "OUT_DIR", tmp_path)
    touch(tmp_path, "commercial", TODAY)
    touch(tmp_path, "residential", TODAY)
    assert "단계 실패" in court_alert.build_alert(TODAY, "failure")


def test_no_alert_when_ok(tmp_path, monkeypatch):
    monkeypatch.setattr(court_alert, "OUT_DIR", tmp_path)
    touch(tmp_path, "commercial", TODAY)
    touch(tmp_path, "residential", TODAY)
    assert court_alert.build_alert(TODAY, "success") is None


def test_main_sends(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(court_alert, "OUT_DIR", tmp_path)
    monkeypatch.setattr(court_alert.kst, "today", lambda: TODAY)
    monkeypatch.setattr(court_alert, "send", lambda t, c, text: sent.append(text))
    monkeypatch.setenv("TELEGRAM_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "c")
    monkeypatch.setenv("COURT_OUTCOME", "failure")
    court_alert.main()
    assert len(sent) == 1 and court_alert.HEADLINE in sent[0]


def test_rights_does_not_touch_yesterday(tmp_path, monkeypatch):
    """오늘 court CSV 가 없으면 court_rights.main 은 어제 파일을 건드리지 않고 끝난다."""
    old = touch(tmp_path, "commercial", YESTERDAY)
    before = old.read_bytes()
    monkeypatch.setattr(court_rights, "OUT_DIR", tmp_path)
    monkeypatch.setattr(court_rights.kst, "today", lambda: TODAY)
    monkeypatch.setattr(sys, "argv", ["court_rights.py"])

    def boom(*a, **k):
        raise AssertionError("오늘 파일이 없으면 처리하면 안 된다")

    monkeypatch.setattr(court_rights, "process", boom)
    monkeypatch.setattr(court_rights, "CourtClient", boom)
    court_rights.main()
    assert old.read_bytes() == before
