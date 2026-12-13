"""PNU 가 CSV 를 거치며 깨지지 않는지, 토지이음 링크용 PNU 가 맞게 만들어지는지.

2026-12: court_rights.py 가 PNU 를 dtype 지정 없이 읽어, 빈 칸이 섞인 상가 CSV 에서 float 가 되었다.
'4147110900110050000' → '4.14711090011005e+18' 로 뒤 4자리가 날아가 토지이음 링크가 메인으로 갔다.
온비드 PNU 는 필지구분이 0(대지)/1(산) 이라 토지이음(1=일반, 2=산)에 그대로 넣으면 조회가 안 된다.
"""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import build_site  # noqa: E402
import onbid_telegram  # noqa: E402

PNU = "4147110900110050000"


def test_read_csv_keeps_pnu_with_blank(tmp_path):
    path = tmp_path / "court_commercial_2026-12-13.csv"
    pd.DataFrame({"물건관리번호": ["a", "b"], "PNU": [PNU, ""]}).to_csv(path, index=False, encoding="utf-8-sig")
    df = onbid_telegram.read_csv(path)
    assert df["PNU"].iloc[0] == PNU


def test_court_rights_reads_pnu_as_text():
    src = (Path(__file__).resolve().parent.parent / "court_rights.py").read_text(encoding="utf-8")
    assert 'dtype={"물건관리번호": str, "PNU": str}' in src


def test_eum_pnu_court_kept():
    ok = "4128710100105920014"      # 일산서구 일산동 592-14, 표준 코드라 그대로 쓴다
    assert build_site.eum_pnu({"출처": "경매", "PNU": ok}) == ok


def test_eum_pnu_onbid_land_type():
    assert build_site.eum_pnu({"출처": "공매", "PNU": "1144012500006460007"}) == "1144012500106460007"
    assert build_site.eum_pnu({"출처": "공매", "PNU": "1144012500106460007"}) == "1144012500206460007"   # 산
    assert build_site.eum_pnu({"출처": "공매", "PNU": "1144012500206460007"}) == ""                     # 블록


def test_eum_pnu_broken_or_missing():
    assert build_site.eum_pnu({"출처": "경매", "PNU": "4.14711090011005e+18"}) == ""
    assert build_site.eum_pnu({"출처": "경매", "PNU": None}) == ""


def test_eum_pnu_court_code_fixed_by_name():
    # 법원은 덕양구를 41471 로 준다. 토지이음은 표준 41281 이어야 조회된다 (2026-12-13 브라우저 확인)
    row = {"출처": "경매", "PNU": "4147111100102940000", "시도": "경기도", "시군구": "고양시 덕양구", "읍면동": "삼송동"}
    assert build_site.eum_pnu(row) == "4128111100102940000"
    row = {"출처": "경매", "PNU": "1154010100100010000", "시도": "서울특별시", "시군구": "금천구", "읍면동": "가산동"}
    assert build_site.eum_pnu(row)[:5] == "11545"


def test_eum_pnu_unknown_code_and_name():
    row = {"출처": "경매", "PNU": "9999999999100010000", "시도": "없는도", "시군구": "", "읍면동": ""}
    assert build_site.eum_pnu(row) == ""
