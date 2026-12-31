"""확정일자는 최선순위보다 빠른데 전입일은 늦은 임차인 (court_rights.judge_spec '전입 전 거주 의심').

전입 >= 최선순위라서 '인수 요인 없음' 으로 텔레그램 TOP 에 나갔다 (2026-12-31, 1건).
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
import rent_market  # noqa: E402
from test_rights_offline import make, no_sleep, run, telegram_top  # noqa: E402,F401

SENIOR, DEADLINE, MONEY = 20220405, 20250310, 88_000_000
RIGHT = "2022.4.5. 압류"
RISK = "주의(전입 전 거주 의심)"
CHECK = "전입세대확인서로 확인 필요"
EMPTY = {"ndstrcRghCtt": "", "sprfcExstcDts": "", "gdsSpcfcRmk": ""}


def occ(move_in=20230213, fixed=20200811, deposit=MONEY, claim=20250203, **more):
    return {"전입": move_in, "확정": fixed, "보증금": deposit, "배당요구": claim, **more}


def judge(occupants, right=RIGHT, senior=SENIOR):
    return cr.judge_spec(occupants, senior, DEADLINE, EMPTY, right)


@pytest.mark.parametrize("occupants", [
    [occ()], [occ(claim=None)], [occ(deposit=None)], [occ(), occ()],
    [occ(move_in=20230213, fixed=None, deposit=None, claim=None), occ()],
], ids=["배당요구 함", "배당요구 안 함", "보증금 빈칸", "두 행", "현황조사 행과 함께"])
def test_fixed_before_and_moved_in_after_is_a_caution(occupants):
    risk, deposit, seniors = judge(occupants)
    assert (risk, deposit, seniors) == (RISK, 0, 0)             # 보증금·선순위임차인수에는 넣지 않는다
    assert cr.deposit_unknown({"인수위험": risk, "인수보증금": deposit, "선순위임차인수": seniors})


@pytest.mark.parametrize("row", [
    occ(fixed=20220406), occ(fixed=SENIOR), occ(fixed=None), occ(move_in=SENIOR), occ(move_in=None),
    occ(플래그=cr.FLAG_RESIDENT),
], ids=["확정도 늦음", "확정이 같은 날", "확정 없음", "전입이 같은 날", "전입 없음", "주거점유자"])
def test_other_tenants_get_no_new_caution(row):
    assert RISK not in judge([row])[0]


def test_unknown_senior_date_is_judged_as_before():
    assert judge([occ()], "", None) == ("주의(최선순위 불명)", 0, 0)


def test_senior_tenant_is_judged_as_before():
    senior = occ(move_in=20210101, fixed=20210101, deposit=50_000_000)
    assert judge([senior]) == ("주의(선순위임차인 배당요구)", 50_000_000, 1)
    assert judge([senior, occ()]) == (f"주의(선순위임차인 배당요구) / {RISK}", 50_000_000, 1)


def test_jeonse_lessee_keeps_its_own_judgement():
    """전세권 겸 임차인으로 잡힌 행은 그대로 (보증금을 더한다). 금액이 다른 임차인만 새로 의심한다."""
    jeonse = "2022.4.5. 전세권"
    registered = occ(move_in=None, fixed=None, claim=None)
    assert judge([occ(), registered], jeonse) == ("주의(전세권 겸 임차인)", MONEY, 0)
    assert judge([occ(move_in=SENIOR)], jeonse) == ("주의(전세권 겸 임차인)", MONEY, 0)
    assert judge([occ(deposit=MONEY + 1), registered], jeonse) == (RISK, 0, 0)


def test_known_deposit_of_another_tenant_is_not_the_whole():
    row = {"인수위험": f"선순위임차인 인수 / {RISK}", "인수보증금": 50_000_000, "선순위임차인수": 1,
           "가정낙찰가": 100_000_000, "감정가": 90_000_000, "경고": ""}
    assert cr.deposit_unknown(row)
    out = cr.add_deposit_columns(pd.DataFrame([row])).iloc[0]
    assert out["실질매입가"] == out["감정가대비"] == cr.DEPOSIT_UNKNOWN and cr.DEPOSIT_UNKNOWN_WARN in out["경고"]
    assert not cr.deposit_unknown({**row, "인수위험": "선순위임차인 인수"})


def test_leaves_top_with_unknown_deposit(tmp_path, monkeypatch):
    path, cache, details = make(tmp_path, 8)
    spec = details["가나지원|2026타경1|1"]["spec"]
    spec.update({"최선순위": RIGHT, "최선순위일자": SENIOR})
    assert 1 in telegram_top(tmp_path, monkeypatch)
    cache[cr.spec_key(spec)]["점유자"] = [occ()]
    out = run(path, None, cache, details)                       # run 이 validate_output 도 본다
    first = out.loc["2026타경1"]
    assert (first["인수위험"], float(first["인수보증금"]), first["권리확인"]) == (RISK, 0, "명세서")
    assert first["실질매입가"] == first["감정가대비"] == "보증금 모름"
    assert "인수보증금미상" in first["경고"]
    assert set(out["인수위험"].drop("2026타경1")) == {""}
    top = telegram_top(tmp_path, monkeypatch)
    assert 1 not in top and 2 in top
    assert rent_market.hold_reason({**first, "출처": "경매"}) == rent_market.HOLD_UNKNOWN


def test_label_is_a_tenant_risk_and_passes_name_guard():
    assert tg.risk_flags(RISK) == (True, False)
    for text in (RISK, CHECK, f"선순위임차인 인수 / {RISK}"):
        assert name_guard.mask_names_output(text) == text
    assert name_guard.scan_frame(pd.DataFrame({"인수위험": [RISK]}), "x.csv") == []


def test_detail_page_asks_for_the_resident_certificate():
    spec = {"최선순위": RIGHT, "최선순위일자": SENIOR, "배당요구종기": DEADLINE, "작성일": 20261201}
    page = build_site.tenant_section(spec, [occ()])
    assert "전입 전 거주 의심" in page and CHECK in page and "없음" not in page.split("tenants")[1].split("</table>")[0]
    page = build_site.tenant_section(spec, [occ(fixed=20230213)])
    assert "전입 전 거주 의심" not in page and CHECK not in page and "없음" in page


def test_old_rent_verdict_without_hold_is_not_reused():
    """전월세 수집이 실패해 지난 결과를 쓸 때 '인수보증금 없음 · 충족' 이 남으면 안 된다."""
    row = {"출처": "경매", "물건관리번호": "가나지원 2026타경1-1", "필요월세": 520_000, "인수위험": RISK,
           "인수보증금": 0, "선순위임차인수": 0, "권리확인": "명세서"}
    key = (row["출처"], row["물건관리번호"])
    old = {"필요월세": 52.0, "인수보증금": None, "보류사유": "", "보증금포함판정": "충족"}
    assert build_site.rent_match_of(row, {key: old}) is None
    assert build_site.rent_match_of({**row, "인수위험": ""}, {key: old}) is old
    held = {**old, "보류사유": rent_market.HOLD_UNKNOWN, "보증금포함판정": rent_market.HOLD}
    assert build_site.rent_match_of(row, {key: held}) is held
