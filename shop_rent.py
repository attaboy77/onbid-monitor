"""
상가의 상권 임대료 참고값
=========================

경매 상가가 한국부동산원이 통계를 내는 상권 안에 있으면, 그 상권의 평균 임대료와 필요월세를 나란히 보여준다.
build_site.py 가 부른다. 충족·미달은 붙이지 않고 순위에도 쓰지 않는다 (2027-01-02 결정).
    - 상권 통계는 칸 전체의 평균이라 물건마다 표본을 댈 수 없고, 실거래가 아니라 '거래 가능한 임대료' 추정치다.
    - 그날 1층환산 순위 상위 60건이 모두 '충족' 으로 나왔다. 판정을 붙이면 순위에 도장만 찍는 셈이다.
    - 상권 밖은 권역 평균뿐인데 그 안에서 상권끼리 3배까지 차이 난다. 그래서 값을 내지 않고 '상권 시세 없음' 으로 둔다.

자료: data/shop_rent.json (tools/make_shop_rent.py 가 공개 엑셀로 만든다. 분기마다 손으로 갱신)

상권: 법원 목록의 좌표(좌표X·좌표Y, KATEC)가 상권 경계 안인지 본다. 구 이름으로 짐작하지 않는다.

면적: 부동산원 임대료는 계약면적(전유+공용) ㎡당이고 우리 면적은 전유다. 계약÷전유 배율을 곱해 맞춘다 (area_ratio).
    1. 대장에서 이 호의 전유·공용면적을 찾았으면 실측
    2. 같은 건물의 다른 상가에 실측이 있으면 그 중앙값 (2건 이상 잰 33개 건물에서 호실끼리 최대 11% 차이)
    3. 주용도별 중앙값: 공동주택 1.29 (46개 건물), 그 외 1.95 (64개 건물). 건물당 한 표, 2027-01-02.
       실측 건물로 시험하면 오차 중앙값 10%, 넷 중 하나는 25% 를 넘는다.
    4. 주용도도 모르면 값을 내지 않는다
    2·3 은 '면적 추정' 을 붙인다. 상가 전체 중앙값 1.89 를 일괄로 쓰면 실제 1.2 인 호실이 58% 부풀려진다.
"""

import json
import statistics
from pathlib import Path

import bldg_register
from onbid_telegram import is_missing

PATH = Path(__file__).parent / "data" / "shop_rent.json"

RATIO_HOUSING, RATIO_OTHER = 1.29, 1.95
HOUSING = "공동주택"
EXACT_LEVEL = 1             # 좌표수준. 1 이 아니면 좌표가 대략의 위치다 (256건 중 3건)

NO_DISTRICT = "상권 시세 없음"
NO_PLACE = "상권 확인 안 됨"
NO_FLOOR = "층 확인 안 됨"
NO_FLOOR_STAT = "이 층 통계 없음"
NO_AREA = "면적 확인 안 됨"
ESTIMATED = "면적 추정"
NOTES = {
    NO_DISTRICT: "부동산원이 임대료 통계를 내는 상권의 경계 밖입니다. 넓은 지역 평균은 상권마다 차이가 커서 대신 쓰지 않습니다. "
                 "이 물건의 1층환산 순위는 시세와 견준 것이 아닙니다.",
    NO_PLACE: "물건의 정확한 좌표가 없어 어느 상권인지 확인하지 못했습니다.",
    NO_FLOOR: "층을 확인하지 못해 상권의 층별 임대료와 견주지 못합니다.",
    NO_FLOOR_STAT: "이 상권은 이 층의 임대료 통계가 없습니다.",
    NO_AREA: "공용면적을 확인하지 못했습니다. 상권 임대료는 전유+공용 면적 기준이라 견주지 못합니다.",
}


def load():
    try:
        return json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def number(v):
    try:
        return None if is_missing(v) else float(v)
    except (TypeError, ValueError):
        return None


def inside(x, y, rings):
    """점이 경계 안인지 (홀짝 규칙. 구멍 난 상권도 맞게 센다)."""
    hit = False
    for ring in rings:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
            if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                hit = not hit
    return hit


def district(stats, x, y):
    return next((d for d in stats.get("상권", []) if inside(x, y, d["경계"])), None)


def floor_key(row):
    """통계표의 층 이름. 지하 2층 이하는 통계가 없어 지하1층을 쓴다. 층을 모르면 ''."""
    if str(row.get("지하여부") or "") == "Y":
        return "지하1층"
    floor = number(row.get("층"))
    if not floor or floor < 1:
        return ""
    return f"{int(floor)}층" if floor < 6 else "6층 이상"


def measured(found):
    """대장에서 잰 계약÷전유. 못 쟀으면 None."""
    area = (found or {}).get("area")
    return (area[0] + (area[1] or 0)) / area[0] if area and area[0] else None


def main_use(found):
    """이 물건이 든 동의 주용도. 어느 동인지 모르면 '' (같은 지번의 다른 동 용도를 가져다 쓰지 않는다)."""
    return str(((found or {}).get("title") or {}).get("주용도") or "").strip()


def lot_of(row):
    lot = bldg_register.bldg_lot(row)
    return bldg_register.lot_key(lot) if lot else None


def building_ratios(rows, bldg):
    """{지번: 그 건물 상가들의 실측 배율 중앙값}. 주거 호실은 배율이 달라 상가 물건만 넘겨야 한다."""
    seen = {}
    for row in rows:
        ratio, lot = measured(bldg_register.lookup(bldg, row)), lot_of(row)
        if ratio and lot:
            seen.setdefault(lot, []).append(ratio)
    return {lot: statistics.median(v) for lot, v in seen.items()}


def area_ratio(row, bldg, buildings):
    """(계약÷전유, 어떻게 정했나, 추정인가). 정할 수 없으면 (None, '', False)."""
    found = bldg_register.lookup(bldg, row)
    ratio = measured(found)
    if ratio:
        return ratio, "건축물대장 실측", False
    ratio = buildings.get(lot_of(row))
    if ratio:
        return ratio, "같은 건물 다른 호의 실측", True
    use = main_use(found)
    if not use:
        return None, "", False
    return (RATIO_HOUSING if use == HOUSING else RATIO_OTHER), f"주용도({use}) 중앙값", True


def reference(row, stats, bldg, buildings):
    """상가 한 건의 참고값. 통계 자료가 없으면 None. 값을 못 내면 {'none': 까닭, 'district': 상권 또는 None}."""
    if not stats:
        return None
    x, y = number(row.get("좌표X")), number(row.get("좌표Y"))
    if not x or not y:
        return {"none": NO_PLACE, "district": None}
    d = district(stats, x, y)
    if d is None:
        return {"none": NO_DISTRICT, "district": None}
    if number(row.get("좌표수준")) != EXACT_LEVEL:
        return {"none": NO_PLACE, "district": None}
    floor = floor_key(row)
    if not floor:
        return {"none": NO_FLOOR, "district": d}
    unit = d["층별"].get(floor)
    if not unit:
        return {"none": NO_FLOOR_STAT, "district": d}
    area, need = number(row.get("건물면적")), number(row.get("필요월세"))
    ratio, how, estimated = area_ratio(row, bldg, buildings)
    if not ratio or not area or not need or str(row.get("_면적확인") or "") == "Y":
        return {"none": NO_AREA, "district": d}
    rent = unit * 1000 * area * ratio
    return {"none": "", "district": d, "floor": floor, "unit": unit, "ratio": ratio, "how": how, "estimated": estimated,
            "contract": area * ratio, "rent": rent, "diff": need / rent - 1}


def diff_text(diff):
    """필요월세가 상권 평균보다 몇 % 높은지·낮은지."""
    pct = round(abs(diff) * 100)
    return "비슷함" if not pct else f"{pct}% {'높음' if diff > 0 else '낮음'}"
