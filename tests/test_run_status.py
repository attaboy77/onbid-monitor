"""수집 상태 기록·재시도 판단·정상화 알림(run_status.py)과 연결이 막혔을 때 일찍 멈추기.

2026-12-20·21·23 07:30: 공매·경매·전월세가 모두 연결 실패였는데 앞의 두 번은 초록색으로 끝났다.
"""

import json
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import onbid_collect2  # noqa: E402
import rent_market as rm  # noqa: E402
import run_status as rs  # noqa: E402

DAY = "2026-12-23"
GOOD = {"공매": "success", "경매": "success", "전월세": "success"}


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "DATA", tmp_path)
    monkeypatch.setattr(rs.kst, "today", lambda: DAY)
    for k in ("GITHUB_OUTPUT", "RUN_URL", "TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(k, raising=False)
    return tmp_path


def fill(data, got=84, total=84):
    for slug in rs.SLUGS:
        for name in (f"onbid_{slug}_{DAY}", f"onbid_{slug}_detail_{DAY}", f"court_{slug}_{DAY}"):
            (data / f"{name}.csv").write_text("a\n1\n", encoding="utf-8")
    rent(data, got, total)


def rent(data, got, total, reason=""):
    (data / "rent_status.json").write_text(json.dumps(
        {"날짜": DAY, "받음": got, "받을것": total, "유지": bool(reason), "사유": reason}), encoding="utf-8")


def run(data, monkeypatch, outcomes, sent=None, ok=True):
    out = data / "out.txt"
    out.write_text("", encoding="utf-8")
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setattr(sys, "argv", ["run_status.py"])
    monkeypatch.setattr(rs, "notify", lambda text: (sent if sent is not None else []).append(text) or ok)
    for s, env in rs.SOURCES.items():
        monkeypatch.setenv(env, outcomes[s])
    rs.main()
    return dict(line.split("=", 1) for line in out.read_text(encoding="utf-8").splitlines())


def test_all_good(data, monkeypatch):
    fill(data)
    sent = []
    assert run(data, monkeypatch, GOOD, sent) == {"failed": "", "retry": "false"} and not sent
    assert not rs.still_failing(rs.load("run_status.json"), DAY)


@pytest.mark.parametrize("source", list(rs.SOURCES))
def test_any_single_failure_retries_and_is_red(data, monkeypatch, source):
    fill(data)
    assert run(data, monkeypatch, {**GOOD, source: "failure"}) == {"failed": source, "retry": "true"}
    assert rs.still_failing(rs.load("run_status.json"), DAY)


def test_step_success_but_files_missing(data, monkeypatch):
    fill(data)
    (data / f"court_residential_{DAY}.csv").unlink()
    (data / f"onbid_commercial_detail_{DAY}.csv").unlink()
    assert run(data, monkeypatch, GOOD)["failed"] == "공매·경매"


def test_empty_onbid_list_without_detail_is_fine(data, monkeypatch):
    fill(data)
    (data / f"onbid_residential_{DAY}.csv").write_text("a\n", encoding="utf-8")
    (data / f"onbid_residential_detail_{DAY}.csv").unlink()
    assert run(data, monkeypatch, GOOD)["retry"] == "false"


def test_partial_rent_retries_without_red(data, monkeypatch):
    fill(data, got=80)
    assert run(data, monkeypatch, GOOD) == {"failed": "", "retry": "true"}


def test_recovery_is_sent_once_and_only_for_recovered(data, monkeypatch):
    fill(data)
    sent = []
    rent(data, 0, 84, "받음 0/84 (0%)")
    run(data, monkeypatch, dict.fromkeys(rs.SOURCES, "failure"), sent)
    first = rs.load("run_status.json")["공매"]["실패시각"]
    run(data, monkeypatch, dict.fromkeys(rs.SOURCES, "failure"), sent)
    assert not sent and rs.load("run_status.json")["공매"]["실패시각"] == first
    run(data, monkeypatch, {**GOOD, "전월세": "failure"}, sent)
    assert len(sent) == 1 and "정상화 — 공매·경매<" in sent[0] and "아직 실패: 전월세" in sent[0]
    rent(data, 84, 84)
    run(data, monkeypatch, GOOD, sent)
    assert len(sent) == 2 and "정상화 — 전월세<" in sent[1]
    run(data, monkeypatch, GOOD, sent)
    assert len(sent) == 2


def test_recovery_kept_when_send_fails(data, monkeypatch):
    fill(data)
    run(data, monkeypatch, {**GOOD, "경매": "failure"})
    sent = []
    run(data, monkeypatch, GOOD, sent, ok=False)
    assert run(data, monkeypatch, GOOD, sent)["retry"] == "false" and len(sent) == 2


def test_still_failing_when_no_record_today(data):
    assert rs.still_failing({}, DAY)
    assert rs.still_failing({"날짜": "2026-12-22", **{s: {"상태": "정상"} for s in rs.SOURCES}}, DAY)


class Blocked:
    calls = 0

    def get(self, *a, **k):
        Blocked.calls += 1
        raise requests.ConnectTimeout("막힘")


def test_rent_stops_early_when_blocked(tmp_path, monkeypatch):
    monkeypatch.setattr(rm, "CACHE_DIR", tmp_path / "rent")
    monkeypatch.setattr(rm, "INDEX_PATH", tmp_path / "rent" / "index.json")
    monkeypatch.setattr(rm.time, "sleep", lambda s: None)
    monkeypatch.setattr(rm.Client, "session", lambda self: Blocked())
    Blocked.calls = 0
    client = rm.Client("k")
    got, failed, total = rm.collect(client, DAY)
    assert got == 0 and failed == total == 336
    assert rm.UNREACHABLE_AFTER <= Blocked.calls <= rm.UNREACHABLE_AFTER + rm.WORKERS


def test_rent_answer_resets_the_count(monkeypatch):
    monkeypatch.setattr(rm.time, "sleep", lambda s: None)

    class Flaky:
        n = 0

        def get(self, *a, **k):
            Flaky.n += 1
            if Flaky.n % 4:
                raise requests.ConnectionError("끊김")
            r = requests.Response()
            r.status_code, r._content = 200, b'{"response": {"header": {"resultCode": "000"}, "body": {"totalCount": 0}}}'
            return r

    monkeypatch.setattr(rm.Client, "session", lambda self: Flaky())
    client = rm.Client("k")
    for _ in range(20):
        client.page("RH", "11110", "202612", 1)
    assert client.refused == 0 and client.calls == 80


def test_onbid_stops_after_first_failed_region(tmp_path, monkeypatch):
    asked = []

    def boom(target, record):
        asked.append(target)
        raise requests.ConnectTimeout("막힘")

    monkeypatch.setattr(onbid_collect2, "SERVICE_KEY", "k" * 10)
    monkeypatch.setattr(onbid_collect2, "OUT_DIR", tmp_path)
    monkeypatch.setattr(onbid_collect2, "collect_region", boom)
    with pytest.raises(SystemExit) as e:
        onbid_collect2.main()
    assert e.value.code == 1 and len(asked) == 1
