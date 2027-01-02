"""상권 임대료 참고값(shop_rent, build_site.shop_*): 상권 안팎, 면적 배율 3단계, 표시 문구."""
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import bldg_register  # noqa: E402
import build_site as bs  # noqa: E402
import court_collect  # noqa: E402
import court_rights  # noqa: E402
import shop_rent as sr  # noqa: E402

SQUARE = [[0, 0], [100, 0], [100, 100], [0, 100], [0, 0]]
HOLE = [[40, 40], [60, 40], [60, 60], [40, 60], [40, 40]]
STATS = {"분기": "2026년 3분기", "기준월": "2026-09", "출처": "한국부동산원 시험",
         "상권": [{"시도": "서울", "상권": "천호", "표본호수": 70, "층별": {"지하1층": 7.0, "1층": 50.0, "6층 이상": 10.0},
                 "경계": [SQUARE, HOLE]}]}
ROW = {"좌표X": "10", "좌표Y": "10", "좌표수준": "1", "층": 1.0, "지하여부": "", "건물면적": 40.0, "필요월세": 1_900_000,
       "출처": "경매", "권리확인": "명세서", "가정낙찰가": 100_000_000, "인수보증금": 0.0, "선순위임차인수": 0.0, "인수위험": None}


@pytest.fixture
def found(monkeypatch):
    """대장 조회 결과를 정해 준다."""
    box = {"area": [40.0, 36.0], "title": {"주용도": "판매시설"}, "main": []}
    monkeypatch.setattr(bldg_register, "lookup", lambda cache, row: box)
    monkeypatch.setattr(sr, "lot_of", lambda row: row.get("지번", "A"))
    return box


def ref(buildings=None, **kw):
    return sr.reference({**ROW, **kw}, STATS, {}, buildings or {})


def test_measured_area(found):
    r = ref()
    assert r["rent"] == pytest.approx(50_000 * 76) and r["diff"] == pytest.approx(-0.5) and not r["estimated"]
    assert sr.diff_text(r["diff"]) == "50% 낮음" and sr.diff_text(0.204) == "20% 높음" and sr.diff_text(0.001) == "비슷함"


def test_ratio_order(found):
    found["area"] = None
    same = ref({"A": 2.6})
    assert same["ratio"] == 2.6 and same["estimated"] and "같은 건물" in same["how"]
    assert ref({"B": 2.6})["ratio"] == sr.RATIO_OTHER
    found["title"] = {"주용도": "공동주택"}
    assert ref()["ratio"] == sr.RATIO_HOUSING and ref()["estimated"]
    found["title"] = None
    assert ref()["none"] == sr.NO_AREA
    found["main"] = [{"주용도": "공동주택"}]          # 어느 동인지 모르면 다른 동의 용도를 쓰지 않는다
    assert ref()["none"] == sr.NO_AREA


def test_building_ratio_is_median_of_measured(monkeypatch):
    monkeypatch.setattr(bldg_register, "lookup", lambda cache, row: {"area": row["a"]})
    monkeypatch.setattr(sr, "lot_of", lambda row: row["지번"])
    rows = [{"지번": "A", "a": [10, 10]}, {"지번": "A", "a": [10, 12]}, {"지번": "A", "a": [10, 20]}, {"지번": "B", "a": None}]
    assert sr.building_ratios(rows, {}) == {"A": pytest.approx(2.2)}


def test_no_value_reasons(found):
    assert ref(좌표X="500")["none"] == sr.NO_DISTRICT and ref(좌표X="500")["district"] is None
    assert ref(좌표X="50", 좌표Y="50")["none"] == sr.NO_DISTRICT          # 상권 안의 구멍
    assert ref(좌표X=None)["none"] == sr.NO_PLACE and ref(좌표X=float("nan"))["none"] == sr.NO_PLACE
    assert ref(좌표수준="3")["none"] == sr.NO_PLACE                        # 대략의 좌표로는 상권 안이라고 하지 않는다
    assert ref(층=float("nan"))["none"] == sr.NO_FLOOR
    assert ref(층=3.0)["none"] == sr.NO_FLOOR_STAT
    assert ref(_면적확인="Y")["none"] == sr.NO_AREA
    assert sr.reference(ROW, {}, {}, {}) is None


def test_floor_key():
    key = lambda f, b="": sr.floor_key({"층": f, "지하여부": b})  # noqa: E731
    assert [key(1.0), key(5), key(6), key(12), key(2, "Y"), key(None)] == ["1층", "5층", "6층 이상", "6층 이상", "지하1층", ""]


def test_site_never_says_verdict(found):
    for estimated in (False, True):
        if estimated:
            found["area"] = None
        row = {**ROW, "_상권": ref()}
        rec = bs.shop_record(row)
        html = " ".join(k + v for k, v in bs.shop_section(row, STATS))
        assert rec == {"shop": rec["shop"], "shopName": "천호", "shopT": sr.diff_text(row["_상권"]["diff"]), "shopEst": estimated,
                       "shopDep": "인수보증금 없음 (확인)", "shopDepOk": True}
        assert (sr.ESTIMATED in html) == estimated
        assert "한국부동산원 시험, 2026년 3분기" in html and "표본 70호" in html and "㎡당 월 50천원" in html
        assert not [w for w in ("충족", "미달") if w in html.replace("충족·미달을 판정하지 않고", "")]


def test_site_outside_district(found):
    row = {**ROW, "_상권": ref(좌표X="500")}
    assert bs.shop_record(row) == {"shop": None, "shopNone": "상권 시세 없음", "shopName": "",
                                   "shopDep": "인수보증금 없음 (확인)", "shopDepOk": True}
    assert "시세와 견준 것이 아닙니다" in dict(bs.shop_section(row, STATS))["참고값"]
    assert bs.shop_record({"_상권": None}) == {"shop": None} and bs.shop_section({"_상권": None}, STATS) is None


def test_deposit_zero_is_not_always_none(found):
    dep = lambda **kw: bs.shop_deposit({**ROW, **kw})  # noqa: E731
    assert dep() == ("인수보증금 없음 (확인)", True)
    assert dep(인수위험="인수권리 있음") == ("인수보증금 모름", False)              # 칸은 0 이지만 '없음' 이 아니다
    assert dep(선순위임차인수=1.0) == ("인수보증금 모름", False)
    assert dep(권리확인="미조회") == ("인수보증금 미확인", False) and dep(출처="공매") == ("인수보증금 미확인", False)
    assert dep(인수보증금=77_000_000.0) == ("인수보증금 7,700만 (낙찰가의 0.8배)", False)
    assert dep(인수보증금=12_040_000_000.0)[0].endswith("(낙찰가의 120배)")
    assert dep(인수보증금=77_000_000.0, 인수위험=court_rights.RISK_EARLY_RESIDENT)[0].endswith("더 있는지 모름")


def test_deposit_always_beside_value(found):
    for kw, word in (({}, "없음 (확인)"), ({"인수위험": "인수권리 있음"}, "모름"), ({"인수보증금": 77_000_000.0}, "7,700만")):
        rows = dict(bs.shop_section({**ROW, **kw, "_상권": ref()}, STATS))
        assert bs.NO_DEPOSIT in rows["필요월세와 비교"] and word in rows["인수보증금"]
        assert ('class="warn"' in rows["인수보증금"]) == bool(kw)
        assert list(rows)[:2] == ["필요월세와 비교", "인수보증금"]


def test_collector_keeps_coordinates():
    raw = {"boCd": "B", "saNo": "1", "maemulSer": "1", "docid": "d", "jiwonNm": "법원", "srnSaNo": "2026타경1", "printSt": "서울 1층101호",
           "xCordi": "313177", "yCordi": "552368", "cordiLvl": "1"}
    row = court_collect.group_items([raw], {"구분": "상가"}).iloc[0]
    assert (row["좌표X"], row["좌표Y"], row["좌표수준"]) == ("313177", "552368", "1")


def test_shipped_data():
    stats = sr.load()
    assert stats["분기"] and len(stats["상권"]) > 90
    for d in stats["상권"]:
        assert d["층별"].get("1층", 0) > 0 and d["표본호수"] > 0 and all(len(r) > 3 for r in d["경계"])
    # 법원 목록의 실제 좌표: 중구 마장로1길 21 (광희시장) 은 동대문 상권
    assert sr.district(stats, 312909, 552282)["상권"] == "동대문"
