"""같은 날 다시 돌릴 때 공매 상세를 새 목록에 맞추는지 (onbid_collect2 → onbid_detail → onbid_add_metrics → 텔레그램).

2026-12-24 두 번째 실행에서 입찰이 끝난 물건이 목록에서 빠졌는데, 앞 실행이 만든 상세가 남아 텔레그램 주택 2위로
나갔다. 다시 만들 때는 상세조회가 실패한 물건의 인수위험이 사라지지 않아야 한다. 자료는 모두 지어낸 것이다.
"""
import sys
from pathlib import Path

import pandas as pd
import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import kst  # noqa: E402
import onbid_add_metrics as metrics  # noqa: E402
import onbid_collect2 as oc  # noqa: E402
import onbid_detail as detail  # noqa: E402
import onbid_telegram as tg  # noqa: E402
import photos  # noqa: E402
from test_onbid_empty import DAY, NOTE, SHOP, Api, item  # noqa: E402

RISKY, SAFE, LATER = "2026-00010-001", "2026-00011-001", "2026-00012-001"
HOUSES = {no: item(int(no[5:10])) for no in (RISKY, SAFE, LATER)}
DEPOSIT = 50_000_000


def answer(no):
    """상세 API 의 정상 응답. RISKY 만 등기보다 먼저 전입한 임차인이 있다."""
    lease = [{"irstDivNm": "임차인", "bidGrteeAmt": DEPOSIT, "mvinYmd": "20200101"}] if no == RISKY else []
    return {"sqmsList": [{"clandCont": "건물>건물", "sqmsCont": "50㎡"}], "leasInfList": lease,
            "rgstPrmrInfList": [{"irstDivNm": "근저당권", "rgstYmd": "20220101", "inprStngAmt": 1000}]}, None


class Day:
    def __init__(self, path, monkeypatch):
        self.path, self.monkeypatch, self.asked = path, monkeypatch, []

    def run(self, houses, lookup=answer, api=None, metrics_step=True):
        """워크플로의 공매 단계를 차례로 돈다. 수집이 실패해도 뒤 단계는 돈다 (continue-on-error)."""
        self.asked = []
        self.monkeypatch.setattr(oc, "get_with_retry", api or Api(서울=[SHOP, *(HOUSES[no] for no in houses)]))
        self.monkeypatch.setattr(detail, "fetch_detail", lambda no: (self.asked.append(no), lookup(no))[1])
        try:
            oc.main()
            ok = True
        except SystemExit:
            ok = False
        detail.main()
        if metrics_step:
            metrics.main()
        return ok

    def read(self, kind):
        path = self.path / f"onbid_residential_{kind}{DAY}.csv"
        if not path.exists():
            return None
        return pd.read_csv(path, dtype={"물건관리번호": str}, encoding="utf-8-sig").set_index("물건관리번호")

    def shown(self):
        """텔레그램 주택 TOP 에 실린 공매 물건."""
        text = tg.build_message(DAY, DAY) or ""
        pages = {tg.page_id({"출처": "공매", "물건관리번호": no}, set()): no for no in HOUSES}
        return {no for pid, no in pages.items() if f"/{pid}.html" in text}

    def files(self):
        return {p.name: p.read_bytes() for p in self.path.iterdir() if p.name != "onbid_status.json"}


@pytest.fixture
def day(tmp_path, monkeypatch):
    monkeypatch.setattr(kst, "today", lambda: DAY)
    monkeypatch.setattr(oc, "SERVICE_KEY", "k" * 10)
    monkeypatch.setattr(oc.time, "sleep", lambda s: None)
    monkeypatch.setattr(photos, "save_onbid_photos", lambda no, item: None)
    monkeypatch.setattr(sys, "argv", ["x"])
    for module in (oc, detail, metrics, tg):
        monkeypatch.setattr(module, "OUT_DIR", tmp_path)
    return Day(tmp_path, monkeypatch)


def failing(*numbers, reason="요청 실패"):
    return lambda no: (None, reason) if no in numbers else answer(no)


def test_item_gone_from_list_is_gone_from_detail(day):
    day.run([RISKY, SAFE, LATER])
    assert set(day.read("norisk_").index) == {SAFE, LATER} == day.shown()
    day.run([RISKY, LATER])
    assert set(day.read("detail_").index) == {RISKY, LATER}
    assert set(day.read("norisk_").index) == {LATER} == day.shown()


def test_new_item_in_rerun_gets_detail(day):
    day.run([SAFE])
    day.run([SAFE, RISKY])
    assert day.read("detail_").loc[RISKY, "인수위험"] == "선순위임차인 인수" and day.shown() == {SAFE}


def test_empty_list_leaves_no_old_detail(day):
    day.run([SAFE])
    assert day.shown() == {SAFE}
    day.run([])
    assert day.read("detail_") is None and day.read("norisk_") is None
    assert day.shown() == set() and NOTE in tg.build_message(DAY, DAY)


@pytest.mark.parametrize("reason", ["요청 실패", "NODATA"])
def test_failed_lookup_keeps_what_was_received_today(day, reason):
    day.run([RISKY, SAFE])
    before = day.read("detail_")
    assert before.loc[RISKY, "인수보증금"] == DEPOSIT
    day.run([RISKY, SAFE], lookup=failing(RISKY, SAFE, reason=reason))
    pd.testing.assert_frame_equal(day.read("detail_")[before.columns], before, check_dtype=False)
    assert set(day.read("norisk_").index) == {SAFE} == day.shown()


def test_failed_lookup_without_earlier_detail_is_unknown(day):
    day.run([SAFE], lookup=failing(SAFE))                       # 첫 실행부터 못 받은 물건
    assert day.read("detail_").loc[SAFE, "인수위험"] == "권리 미확인(상세조회 실패)"
    day.run([SAFE, LATER], lookup=failing(SAFE, LATER))         # 다시 돌려도 못 받았고, 새로 들어온 물건도 실패
    assert set(day.read("detail_")["인수위험"]) == {"권리 미확인(상세조회 실패)"} and day.shown() == set()
    day.run([SAFE, LATER])                                      # 받으면 풀린다
    assert day.shown() == {SAFE, LATER}


def test_failed_collection_leaves_files_alone(day):
    assert day.run([RISKY, SAFE])
    before = day.files()
    assert not day.run([], api=Api(일산서구=requests.ConnectTimeout("막힘")))
    assert day.files() == before and day.asked == []            # 상세도 다시 조회하지 않는다
    assert day.shown() == {SAFE}


def test_risk_is_not_lost_when_metrics_step_dies(day):
    """상세를 다시 만든 뒤 인수위험 계산 단계가 죽어도 위험한 물건이 안전한 것으로 나가지 않는다."""
    day.run([RISKY, SAFE])
    day.run([RISKY, SAFE], metrics_step=False)
    assert day.shown() == set() and RISKY in day.read("detail_").index
