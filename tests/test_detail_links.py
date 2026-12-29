"""상세 페이지 외부 링크(build_site.detail_links): 네이버부동산 주소 검색, 정부24 설명."""
import sys
from pathlib import Path
from urllib.parse import quote

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import build_site  # noqa: E402

ADDR = "서울특별시 금천구 시흥동 169-45"
ROW = {"출처": "공매", "물건명": ADDR + " 프라우드빌 제3층 제302호", "시군구": "금천구", "읍면동": "시흥동"}


def link(name, row=ROW):
    return next(x for x in build_site.detail_links(row) if x[0].startswith(name))


def test_naver_searches_lot_address():
    _, url, note, copy = link("네이버부동산")
    assert url == "https://m.land.naver.com/search/result/" + quote(ADDR)
    assert (note, copy) == ("주소 검색 결과로 이동", "금천구 시흥동")


def test_naver_falls_back_to_main_without_address():
    _, url, note, copy = link("네이버부동산", {**ROW, "물건명": "주소 없는 물건"})
    assert url == build_site.NAVER_LAND_MAIN
    assert "메인에서" in note and copy == "금천구 시흥동"


@pytest.mark.parametrize("found, in_page", [
    (None, False),                                   # 칸 없음
    ({"entry": {"titles": []}}, False),              # 칸은 있지만 '건물을 찾지 못했습니다'
    ({"entry": {"titles": [{"dong": ""}]}}, True),
])
def test_gov24_note(monkeypatch, found, in_page):
    monkeypatch.setattr(build_site.bldg_register, "lookup", lambda cache, row: found)
    _, _, note, copy = link("건축물대장 (정부24)")
    assert note == ("정부24는 로그인이 필요해 바로 갈 수 없습니다. 주요 내용은 이 페이지 '건축물대장' 칸에 있습니다."
                    if in_page else "로그인 후 주소 검색에 붙여 넣으세요.")
    assert copy == ROW["물건명"]
