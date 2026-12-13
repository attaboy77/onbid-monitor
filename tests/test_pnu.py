"""PNU 가 CSV 를 거치며 깨지지 않는지, 토지이음 링크용 PNU 가 맞게 만들어지는지.

2026-12: court_rights.py 가 PNU 를 dtype 지정 없이 읽어, 빈 칸이 섞인 상가 CSV 에서 float 가 되었다.
'1168010800102270004' → '1.16801080010227e+18' 로 뒤 4자리가 날아가 토지이음 링크가 메인으로 갔다.
온비드 PNU 는 필지구분이 0(대지)/1(산) 이라 토지이음(1=일반, 2=산)에 그대로 넣으면 조회가 안 된다.
법원 법정동코드는 일부 구가 표준과 다르다 (덕양 41471 → 41281, 금천 11540 → 11545 …).

고정 자료 tests/fixtures/pnu/ 는 data/ 의 2026-12-13 실제 CSV 에서 행을 그대로 뽑은 것이다.
  court_commercial: 논현동 227-4(코드 그대로), 덕양구 오금동 686·금천구 가산동 505-14(코드 교정),
                    식사동 블록·로트(PNU 빈 칸. 이 한 건 때문에 열 전체가 float 로 읽혔다)
  onbid_commercial_detail: 마포구 성산동 646-7 (필지구분 0)
출처 값도 손으로 적지 않고 이 파일과 읽는 경로에서 나온 값을 쓴다
(CSV 에는 '법원경매', onbid_telegram.load_section 을 거치면 '경매').
"""

import io
import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import build_site  # noqa: E402
import court_rights  # noqa: E402
import onbid_telegram  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "pnu"
STAMP = "2026-12-13"
COURT_CSV = FIX / f"court_commercial_{STAMP}.csv"
ONBID_CSV = FIX / f"onbid_commercial_detail_{STAMP}.csv"


def raw_rows(path):
    """CSV 원문 그대로 (모든 칸 문자열)."""
    return pd.read_csv(path, encoding="utf-8-sig", dtype=str, keep_default_na=False).to_dict("records")


def by_dong(rows, dong):
    return next(r for r in rows if r["읍면동"] == dong)


@pytest.fixture
def loaded(monkeypatch):
    """build_site 가 실제로 쓰는 경로(onbid_telegram.load_section)로 읽은 행."""
    monkeypatch.setattr(onbid_telegram, "OUT_DIR", FIX)
    df = onbid_telegram.load_section("commercial", STAMP)
    return df.to_dict("records")


# --- CSV 를 거쳐도 PNU 가 살아남는다 ---------------------------------------------

def test_fixture_has_blank_pnu():
    assert "" in [r["PNU"] for r in raw_rows(COURT_CSV)]        # 이 빈 칸이 float 변환을 부른다


def test_read_csv_keeps_pnu_with_blank():
    df = onbid_telegram.read_csv(COURT_CSV)
    assert [p for p in df["PNU"] if isinstance(p, str)] == [r["PNU"] for r in raw_rows(COURT_CSV) if r["PNU"]]


def test_court_rights_round_trip_keeps_pnu(tmp_path):
    # court_rights 는 CSV 를 읽어 판정 칸을 붙이고 같은 파일에 다시 쓴다. 사이트 접속 없이(client=None) 돌린다.
    # PNU 를 str 로 읽지 않던 때는 여기서 '1.16801080010227e+18' 이 나왔다 (2026-12-13 확인).
    path = tmp_path / COURT_CSV.name
    shutil.copy(COURT_CSV, path)
    rank_col = next(rc for slug, _, rc, _ in onbid_telegram.SECTIONS if slug == "commercial")
    df = court_rights.process(path, None, {}, {}, STAMP, rank_col, {"pdf": 0})
    written = pd.read_csv(io.StringIO(df.to_csv(index=False)), dtype=str, keep_default_na=False)
    assert written["PNU"].tolist() == [r["PNU"] for r in raw_rows(COURT_CSV)]


# --- 출처 판정 --------------------------------------------------------------------

def test_source_values_at_each_stage(loaded):
    assert {r["출처"] for r in raw_rows(COURT_CSV)} == {"법원경매"}
    assert {r["출처"] for r in loaded} == {"경매", "공매"}
    assert all(onbid_telegram.is_court(r) for r in raw_rows(COURT_CSV))
    assert [onbid_telegram.is_court(r) for r in loaded].count(True) == len(raw_rows(COURT_CSV))


# --- 토지이음 PNU: 경매 ------------------------------------------------------------

@pytest.mark.parametrize("stage", ["raw", "loaded"])
def test_eum_pnu_court(stage, loaded):
    rows = raw_rows(COURT_CSV) if stage == "raw" else [r for r in loaded if onbid_telegram.is_court(r)]
    nonhyeon, ogeum, gasan = by_dong(rows, "논현동"), by_dong(rows, "오금동"), by_dong(rows, "가산동")

    # 표준 코드: 그대로
    assert build_site.eum_pnu(nonhyeon) == "1168010800102270004"
    # 법원 코드가 표준과 다른 구: 앞 10자리만 표준으로, 필지구분·지번은 그대로
    assert build_site.eum_pnu(ogeum) == "4128111000106860000"
    assert build_site.eum_pnu(gasan) == "11545" + gasan["PNU"][5:]
    # 블록·로트 지번: PNU 가 없으면 링크도 없다
    assert build_site.eum_pnu(by_dong(rows, "식사동")) == ""


@pytest.mark.parametrize("stage", ["raw", "loaded"])
def test_eum_pnu_court_never_changes_land_type(stage, loaded):
    rows = raw_rows(COURT_CSV) if stage == "raw" else [r for r in loaded if onbid_telegram.is_court(r)]
    for r in rows:
        if isinstance(r["PNU"], str) and r["PNU"]:       # 읽은 경로에서는 빈 칸이 NaN 이다
            out = build_site.eum_pnu(r)
            assert out[10:] == r["PNU"][10:], r["물건명"]


# --- 토지이음 PNU: 공매 ------------------------------------------------------------

def test_eum_pnu_onbid_land_type(loaded):
    onbid = next(r for r in loaded if r["출처"] == "공매")
    assert onbid["PNU"] == "1144012500006460007"
    assert build_site.eum_pnu(onbid) == "1144012500106460007"           # 0(대지) → 1(일반)
    assert build_site.eum_pnu({**onbid, "PNU": "1144012500106460007"}) == "1144012500206460007"   # 1(산) → 2(산)
    assert build_site.eum_pnu({**onbid, "PNU": "1144012500206460007"}) == ""                     # 2(블록) → 없음


def test_eum_pnu_unknown_source_gives_nothing():
    # 출처 칸이 없는 온비드 CSV 원문: 필지구분을 어떻게 읽을지 모르므로 링크를 만들지 않는다
    row = raw_rows(ONBID_CSV)[0]
    assert "출처" not in row
    assert build_site.eum_pnu(row) == ""


def test_eum_pnu_broken_pnu(loaded):
    court = next(r for r in loaded if onbid_telegram.is_court(r) and r["PNU"])
    assert build_site.eum_pnu({**court, "PNU": "1.16801080010227e+18"}) == ""
