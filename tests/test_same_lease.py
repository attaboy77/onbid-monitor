"""한 임대차가 명세서에 두세 행으로 적힌 물건의 인수보증금·선순위임차인수 (court_rights.judge_spec).

임차권등기 행과 권리신고 행(임차인·보증기관)이 따로 있어 같은 보증금이 두세 번 더해졌다 (2026-12-31, 35건).
표의 꼴만 실제 명세서에서 따왔고 값은 모두 지어낸 것이다. 이름은 쓰지 않는다.
"""
import contextlib
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import court_rights as cr  # noqa: E402
from test_rights_offline import make, no_sleep, run, telegram_top  # noqa: E402,F401

SENIOR, DEADLINE, MONEY = 20230821, 20250414, 240_000_000
EMPTY = {"ndstrcRghCtt": "", "sprfcExstcDts": "", "gdsSpcfcRmk": ""}
TAKEOVER, CAUTION = "선순위임차인 인수", "주의(선순위임차인 배당요구)"


def occ(move_in=20210209, deposit=MONEY, fixed=20210209, claim=None, **more):
    return {"전입": move_in, "확정": fixed, "보증금": deposit, "배당요구": claim, **more}


def judge(occupants, single=True, right="2023.08.21. 근저당권"):
    return cr.judge_spec(occupants, SENIOR, DEADLINE, EMPTY, right, single)


@pytest.mark.parametrize("n", [1, 2, 3])
@pytest.mark.parametrize("right", ["2023.08.21. 근저당권", "2023.08.21. 압류", "2023.08.21. 전세권"])
def test_repeated_lease_is_counted_once(n, right):
    assert judge([occ(claim=20250301)] * n, right=right) == (CAUTION, MONEY, 1)


def test_risk_label_still_looks_at_every_row():
    """등기 행에는 배당요구가 없다. 합치더라도 인수위험은 예전처럼 '인수' 로 남는다."""
    assert judge([occ(), occ(claim=20250301)]) == (TAKEOVER, MONEY, 1)
    assert judge([occ(claim=20250301), occ()]) == (TAKEOVER, MONEY, 1)


@pytest.mark.parametrize("other", [
    occ(move_in=20210210), occ(deposit=MONEY - 1), occ(deposit=None),
], ids=["전입일이 다름", "보증금이 다름", "보증금 모름"])
def test_different_rows_are_not_merged(other):
    assert judge([occ(), other]) == (TAKEOVER, MONEY + (other["보증금"] or 0), 2)


def test_unknown_deposits_are_not_merged():
    assert judge([occ(deposit=None), occ(deposit=None)]) == (TAKEOVER, 0, 2)


def test_multi_household_merges_only_the_same_unit():
    first, again, other = occ(세대=1), occ(세대=1, claim=20250301), occ(세대=2)
    assert judge([first, again], single=False) == (TAKEOVER, MONEY, 1)
    assert judge([first, other], single=False) == (TAKEOVER, MONEY * 2, 2)          # 다른 호수의 다른 임차인
    assert judge([first, again, other], single=False) == (TAKEOVER, MONEY * 2, 2)
    assert judge([occ(), occ()], single=False) == (TAKEOVER, MONEY * 2, 2)          # 세대를 모르면 따로 센다
    assert judge([first, occ()], single=False) == (TAKEOVER, MONEY * 2, 2)


def test_known_different_units_are_kept_apart_even_in_a_single_unit_item():
    """공부상 한 호를 둘로 나눠 쓰는 물건이 있다."""
    assert judge([occ(세대=1), occ(세대=2)]) == (TAKEOVER, MONEY * 2, 2)


@pytest.mark.parametrize("name, use, single", [
    ("서울특별시 금천구 시흥동 1 제1층 제101호", "다세대주택", True),
    ("서울특별시 금천구 시흥동 1 102동 2층106호 (시흥동,가나빌)", "연립주택", True),
    ("서울특별시 금천구 시흥동 1 지하층비02호", "업무시설", True),
    ("서울특별시 금천구 시흥동 1", "단독주택", False),
    ("서울특별시 금천구 시흥동 1 5호", "단독주택", False),
    ("서울특별시 금천구 시흥동 1 지하층1호", "다가구주택", False),
    ("서울특별시 금천구 시흥동 1", "근린생활시설", False),
    ("서울특별시 금천구 시흥동 1 101호, 102호", "근린생활시설", False),
])
def test_single_unit_items(name, use, single):
    assert cr.is_single_unit({"물건명": name, "용도": use}) is single


@pytest.mark.parametrize("same", [
    ("303호", "3층303호전부", "제3층제303호 전부", "101동 303호", "303호전부(방2칸)"),
    ("비01호", "B01호", "지하층1호", "제지하층 제비01호", "지층비01호"),
    ("2층전부", "2층 전체", "제2층전부"),
])
def test_unit_written_differently(same):
    keys = {cr.unit_key(t) for t in same}
    assert len(keys) == 1 and keys != {""}


def test_units_that_differ_or_are_unknown():
    assert len({cr.unit_key(t) for t in ("101호", "비01호", "1호", "201호", "2층전부", "1층전부", "지하1층전부")}) == 7
    for t in ("", None, "전부", "미상", "2층", "2층13㎡", "옥탑층", "101호, 102호"):
        assert cr.unit_key(t) == "", t


def test_parser_numbers_units_without_storing_them(monkeypatch):
    """명세서 표 → 점유자. 같은 세대는 같은 번호, 모르면 '세대' 가 없다. 호수·이름은 남지 않는다."""
    keys = list(cr.COLUMN_PREFIXES)
    heads = {"occupant": "점유자 성명", "part": "점유 부분", "source": "정보출처 구분", "title": "점유의 권원",
             "deposit": "보증금", "move_in": "전입신고일자", "fixed": "확정일자", "dividend": "배당요구여부"}

    def cells(**row):
        return [((i * 10, 0, i * 10 + 9, 5), row.get(k, "")) for i, k in enumerate(keys)]

    def tenant(part, source, move_in, who="있음"):
        return cells(occupant=who, part=part, source=source, title="주거 임차인", deposit="240,000,000", move_in=move_in)

    rows = [cells(**heads),
            tenant("2층전부", "등기사항전부증명서", "2021.02.09."), tenant("2층", "현황조사", "2021.02.09.", ""),
            tenant("비01호", "권리신고", "2022.02.10."), tenant("2층13㎡", "권리신고", "2022.02.11."),
            tenant("2층전체", "권리신고", "2021.02.09.")]
    monkeypatch.setattr(cr.pdfplumber, "open", lambda f: contextlib.nullcontext(None))
    monkeypatch.setattr(cr, "table_rows", lambda pdf: iter(rows))
    got = cr.parse_spec_pdf(b"")
    assert [o.get("세대") for o in got] == [1, 2, None, 1]
    assert cr.validate_cache({"DOC:20261201": {"점유자": got, "v": cr.PARSER_VERSION, "used": "2026-12-31"}}) == []
    assert judge(got, single=False)[1:] == (MONEY * 3, 3)       # 2층 두 행만 한 번으로


def test_amounts_in_csv_and_still_out_of_top(tmp_path, monkeypatch):
    path, cache, details = make(tmp_path, 8, senior=(1,))
    key = cr.spec_key(details["가나지원|2026타경1|1"]["spec"])
    row = cache[key]["점유자"][0]
    cache[key]["점유자"] = [row, dict(row), dict(row)]
    first = run(path, None, cache, details).loc["2026타경1"]
    assert first["인수위험"] == TAKEOVER and float(first["선순위임차인수"]) == 1
    assert float(first["인수보증금"]) == row["보증금"]
    assert float(first["실질매입가"]) == float(first["가정낙찰가"]) + row["보증금"]
    assert 1 not in telegram_top(tmp_path, monkeypatch)
