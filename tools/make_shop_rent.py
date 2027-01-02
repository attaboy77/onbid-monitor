"""
한국부동산원 상가 통계표(엑셀)와 상권 구획도(zip) → data/shop_rent.json

    pip install openpyxl pyshp pyproj        (이 도구만 쓴다. 매일 도는 수집에는 필요 없어 requirements.txt 에 넣지 않는다)
    python tools/make_shop_rent.py <상가 통계표.xlsx> <상권구획도.zip>

분기마다 한 번 손으로 돌린다. 두 파일은 로그인 없이 받는다:
    https://www.reb.or.kr/r-one/portal/bbs/rpt/searchBulletinPage.do
      '20○○년 ○분기 상업용부동산 임대동향조사' 의 '상가 통계표(공표용)' · '전국 16개시도 상권(권역) 구획도'

이용 조건: R-ONE 서비스이용약관 제10조 2항(저작자·출처표시를 조건으로 자유 이용), 제9조 2항(임의 변경·왜곡 금지).
그래서 부동산원이 공표한 값은 반올림만 하고, 우리가 계산한 값과 화면에서 나눠 적는다.

집합상가만 쓴다 (경매 상가 256건 중 249건이 집합건물, 2027-01-02). 시트 405 = 층별임대료, 401 = 기본정보(표본 호수).
경계 좌표는 법원 목록의 xCordi·yCordi 와 같은 KATEC 으로 바꿔 둔다. 그래야 날마다 좌표 변환 없이 바로 견준다.
"""

import io
import json
import re
import sys
import zipfile
from pathlib import Path

import openpyxl
import shapefile
from pyproj import Transformer

OUT = Path(__file__).resolve().parent.parent / "data" / "shop_rent.json"
KATEC = ("+proj=tmerc +lat_0=38 +lon_0=128 +k=0.9999 +x_0=400000 +y_0=600000 +ellps=bessel +units=m "
         "+towgs84=-115.80,474.99,674.11,1.16,-2.31,-1.63,6.43 +no_defs")
SIDO = {"11": "서울", "41": "경기"}
SHEET_BASE, SHEET_FLOOR = "401", "405"
HEADER_ROW = 3      # 0부터. 이 줄의 마지막 칸이 최신 분기 ('2026.3Q')


def rows_of(book, name, item):
    """(최신 분기, 자료 줄). 시트 구성이 바뀌었으면 멈춘다."""
    rows = [list(r) for r in book[name].iter_rows(values_only=True)]
    head = [c for c in rows[HEADER_ROW] if c is not None]
    if not re.fullmatch(r"\d{4}\.[1-4]Q", str(head[-1])) or "집합" not in str(rows[0][0]):
        sys.exit(f"시트 {name} 의 모양이 예상과 다릅니다: {rows[0][0]} / {head[-1]}")
    last = rows[HEADER_ROW].index(head[-1])
    data = [r for r in rows[HEADER_ROW + 1:] if item in r]
    if not data:
        sys.exit(f"시트 {name} 에 '{item}' 이 없습니다.")
    return head[-1], last, data


def main():
    book = openpyxl.load_workbook(sys.argv[1], read_only=True)
    quarter, last, floors = rows_of(book, SHEET_FLOOR, "층별임대료(천원/㎡)")
    quarter2, last2, base = rows_of(book, SHEET_BASE, "호수(호)")
    if quarter != quarter2:
        sys.exit(f"시트마다 분기가 다릅니다: {quarter} / {quarter2}")
    rent = {}
    for r in floors:
        if isinstance(r[last], (int, float)) and r[last] > 0:
            rent.setdefault((r[0], r[1]), {})[r[2]] = round(r[last], 1)
    sample = {(r[0], r[1]): int(r[last2]) for r in base if isinstance(r[last2], (int, float))}

    z = zipfile.ZipFile(sys.argv[2])
    part = {n.rsplit(".", 1)[-1].lower(): io.BytesIO(z.read(n)) for n in z.namelist()}
    if "Mercator" not in part["prj"].getvalue().decode("utf-8"):
        sys.exit("구획도 좌표계가 웹 메르카토르가 아닙니다. 변환식을 다시 확인하세요.")
    to_katec = Transformer.from_crs("EPSG:3857", KATEC, always_xy=True)
    out, missing = [], []
    for sr in shapefile.Reader(shp=part["shp"], dbf=part["dbf"], shx=part["shx"], encoding="utf-8").iterShapeRecords():
        a = sr.record.as_dict()
        if a["집합"] != "O" or a["시도"] not in SIDO:
            continue
        key = (SIDO[a["시도"]], a["상권명"])
        if key not in rent or key not in sample:
            missing.append(key)
            continue
        pts, parts = sr.shape.points, [*sr.shape.parts, len(sr.shape.points)]
        rings = [[[round(v) for v in to_katec.transform(x, y)] for x, y in pts[s:e]] for s, e in zip(parts, parts[1:])]
        out.append({"시도": key[0], "상권": key[1], "표본호수": sample[key], "층별": rent[key], "경계": rings})
    if missing:
        sys.exit(f"구획도에는 있는데 통계표에 없는 상권: {missing}")
    year, q = quarter[:4], int(quarter[5])
    head = {
        "분기": f"{year}년 {q}분기", "기준월": f"{year}-{q * 3:02d}",
        "출처": "한국부동산원 상업용부동산 임대동향조사 (집합상가 층별임대료)",
        "단위": "천원/㎡·월, 계약면적(전유+공용) 기준, 보증금을 월세로 환산해 더한 값",
    }
    out.sort(key=lambda d: (d["시도"], d["상권"]))
    lines = ",\n".join("  " + json.dumps(d, ensure_ascii=False, separators=(",", ":")) for d in out)
    text = json.dumps(head, ensure_ascii=False, indent=1)[:-2] + ',\n "상권": [\n' + lines + "\n ]\n}\n"
    json.loads(text)
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"{OUT} · {head['분기']} · 상권 {len(out)}곳 · {len(text.encode()) / 1024:.0f}KB")


if __name__ == "__main__":
    main()
