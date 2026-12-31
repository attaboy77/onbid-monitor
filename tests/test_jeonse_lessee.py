"""최선순위 전세권자가 임차인을 겸하는 물건 (court_rights.judge_spec, 대법원 2010마900).

전입 >= 최선순위라서 선순위 임차인에서 빠지고 '인수 요인 없음' 으로 텔레그램 TOP 에 나갔다 (2026-12-31, 3건).
날짜·금액의 꼴만 실제 물건에서 따왔고 값은 모두 지어낸 것이다.
"""
import pathlib
import sys

import pandas as pd
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import build_site  # noqa: E402
import court_rights as cr  # noqa: E402
import name_guard  # noqa: E402
import onbid_telegram as tg  # noqa: E402
from test_rights_offline import make, no_sleep, run, telegram_top  # noqa: E402,F401

SET_ON, DEADLINE, MONEY = 20190805, 20250120, 230_000_000       # 전세권 설정일, 배당요구종기, 보증금
JEONSE = "2019. 8. 5. 전세권"
RISK = "주의(전세권 겸 임차인)"
EMPTY = {"ndstrcRghCtt": "", "sprfcExstcDts": "", "gdsSpcfcRmk": ""}


def occ(move_in=None, deposit=None, fixed=None, claim=None, **flag):
    return {"전입": move_in, "확정": fixed, "보증금": deposit, "배당요구": claim, **flag}


def judge(occupants, right=JEONSE, senior=SET_ON):
    return cr.judge_spec(occupants, senior, DEADLINE, EMPTY, right)


@pytest.mark.parametrize("occupants", [
    [occ(SET_ON, MONEY, 20190725, 20241217), occ(None, MONEY, None, 20240920)],            # 임차인 행 + 전세권 행
    [occ(SET_ON, MONEY, 20190725), occ(SET_ON, MONEY, 20190725, 20241220)],                # 같은 임차인이 두 행
    [occ(None, MONEY), occ(SET_ON), occ(SET_ON, MONEY, SET_ON, 20260819)],                 # 등기·현황조사·권리신고 세 행
    [occ(SET_ON), occ(None, MONEY)],                                                       # 금액은 전세권 행에만
    [occ(20190902, MONEY), occ(None, MONEY)],                                              # 전입은 늦지만 금액이 같다
], ids=["전세권 행", "두 행", "세 행", "금액 없는 전입", "늦은 전입"])
def test_holder_who_is_also_lessee_is_a_caution(occupants):
    assert judge(occupants) == (RISK, MONEY, 0)                 # 보증금은 한 번만


def test_different_deposits_are_added():
    assert judge([occ(SET_ON, MONEY), occ(SET_ON, 10_000_000), occ(None, MONEY)]) == (RISK, MONEY + 10_000_000, 0)


def test_unknown_deposit_is_not_shown_as_zero():
    risk, deposit, seniors = judge([occ(SET_ON)])
    assert (risk, deposit) == (RISK, 0)
    assert cr.deposit_unknown({"인수위험": risk, "인수보증금": deposit, "선순위임차인수": seniors})


@pytest.mark.parametrize("occupants", [
    [],
    [occ(None, MONEY)],                                         # 전세권 행뿐: 전입한 사람이 없다
    [occ(20210301, 50_000_000), occ(None, MONEY)],              # 나중에 들어온 다른 임차인
    [occ(20210301, 50_000_000), occ(20210301, 50_000_000)],     # 금액이 같은 두 행이지만 전세권 행이 아니다
    [occ(20210301), occ(None, None, None, 20240920)],           # 둘 다 금액이 없는 것은 같은 금액이 아니다
], ids=["없음", "전세권만", "다른 임차인", "다른 임차인 두 행", "금액 모름"])
def test_no_suspicion_no_caution(occupants):
    assert judge(occupants) == ("", 0, 0)


def test_earlier_lessee_is_judged_as_before():
    """전입이 전세권보다 빠르면 원래대로 선순위 임차인이다. 같은 금액의 전세권 행을 또 더하지 않는다."""
    paid = [occ(20190804, MONEY, 20190701, 20241217), occ(None, MONEY)]
    assert judge(paid) == ("주의(선순위임차인 배당요구)", MONEY, 1)
    both = [occ(20180614, 190_000_000), occ(SET_ON, MONEY), occ(SET_ON, 190_000_000)]
    assert judge(both) == (f"선순위임차인 인수 / {RISK}", 190_000_000 + MONEY, 1)


@pytest.mark.parametrize("right", ["2019. 8. 5. 근저당권", "2019.08.05. 압류", "2019.8.5. 가압류",
                                   "2019.8.5. 강제경매개시결정", "", None])
@pytest.mark.parametrize("occupants", [
    [occ(SET_ON, MONEY, 20190725, 20241217), occ(None, MONEY)],
    [occ(20190902, MONEY), occ(None, MONEY)],
], ids=["같은 날", "늦은 전입"])
def test_other_senior_rights_are_unchanged(right, occupants):
    assert judge(occupants, right) == ("", 0, 0) == cr.judge_spec(occupants, SET_ON, DEADLINE, EMPTY)


def test_other_senior_right_still_counts_every_row():
    """최선순위가 전세권이 아니면 되풀이된 선순위 행의 합계도 예전 그대로다."""
    twice = [occ(20180614, MONEY), occ(20180614, MONEY)]
    assert judge(twice, "2019. 8. 5. 근저당권") == ("선순위임차인 인수", MONEY * 2, 2)


def test_out_of_top_with_deposit_in_real_price(tmp_path, monkeypatch):
    path, cache, details = make(tmp_path, 8)
    spec = details["가나지원|2026타경1|1"]["spec"]
    spec.update({"최선순위": JEONSE, "최선순위일자": SET_ON})
    cache[cr.spec_key(spec)]["점유자"] = [occ(SET_ON, MONEY, 20190725, 20241217), occ(None, MONEY)]
    first = run(path, None, cache, details).loc["2026타경1"]    # run 이 validate_output 도 본다
    assert first["인수위험"] == RISK and float(first["인수보증금"]) == MONEY
    assert float(first["실질매입가"]) == float(first["가정낙찰가"]) + MONEY
    top = telegram_top(tmp_path, monkeypatch)
    assert 1 not in top and 2 in top


def test_label_is_a_tenant_risk_and_passes_name_guard():
    assert tg.risk_flags(RISK) == (True, False)
    assert name_guard.mask_names_output(RISK) == RISK
    assert name_guard.scan_frame(pd.DataFrame({"인수위험": [RISK]}), "x.csv") == []


def test_detail_page_does_not_say_no_opposing_power():
    spec = {"최선순위": JEONSE, "최선순위일자": SET_ON, "배당요구종기": DEADLINE, "작성일": 20261201}
    rows = [occ(SET_ON, MONEY), occ(None, MONEY)]
    page = build_site.tenant_section(spec, rows)
    assert "전세권 겸 임차인 의심" in page and "<td>없음</td>" not in page
    page = build_site.tenant_section({**spec, "최선순위": "2019. 8. 5. 근저당권"}, rows)
    assert "전세권 겸 임차인" not in page and "없음" in page
