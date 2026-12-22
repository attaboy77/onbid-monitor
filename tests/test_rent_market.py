"""전월세 실거래 캐시·매칭(rent_market): 지역코드, 다시 받는 조건, 월세/전세 분리, 전환율 기준월."""
import json
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pnu  # noqa: E402
import rent_market as rm  # noqa: E402

RATES = {"기준월": "2026-10", "전환율": {"연립다세대": {"경기": 6.0, "서울 강북지역": 6.0}}}


def deal(deposit, rent, area=50.0, jibun="1-1", public=0, year=2000):
    return [jibun, area, 2, deposit, rent, 1, "", public, year]


def test_regions_are_standard_codes():
    names = pnu.bjd_codes()[0]
    assert len(rm.REGIONS) == len(set(rm.REGIONS)) == 28
    assert all(names[c + "00000"].startswith(("서울특별시 ", "경기도 고양시 ")) for c in rm.REGIONS)
    assert not {"41471", "11210", "11300", "11540"} & set(rm.REGIONS)      # 법원 코드


def test_court_code_converted():
    row = {"출처": "경매", "PNU": "4147111900105940005", "시도": "경기도", "시군구": "고양시 덕양구", "읍면동": "내유동"}
    assert rm.item_place(row) == ("41281", "내유동", "594-5")


def test_months_and_due():
    assert rm.months("2026-02-03", 3) == ["202512", "202601", "202602"]
    assert rm.due(None, "202601", "2026-12-22")
    for ym in ("202610", "202611", "202612"):                              # 최근 3개월은 날마다
        assert rm.due("2026-12-21", ym, "2026-12-22") and not rm.due("2026-12-22", ym, "2026-12-22")
    assert not rm.due("2026-12-01", "202609", "2026-12-22")                # 창을 벗어난 뒤 받았다
    assert rm.due("2026-11-30", "202609", "2026-12-22")                    # 마지막으로 한 번 더


@pytest.mark.parametrize("base, stale", [("2026-10", False), ("2026-06", False), ("2026-05", True), ("", True), ("2026/10", True)])
def test_rate_stale(base, stale):
    assert rm.rate_stale({"기준월": base}, "2026-12-22") is stale


def test_saved_rates_cover_every_kind_and_region():
    rates = rm.load_rates()
    assert not rm.rate_stale(rates, "2026-12-22")
    for kind in rm.KINDS.values():
        assert {rm.rate_region(c) for c in rm.REGIONS} == set(rates["전환율"][kind])


def test_compact_reads_commas_and_drops_unreadable():
    base = {"umdNm": "내유동", "jibun": 648, "excluUseAr": 39, "floor": 2, "dealDay": 3, "buildYear": 1999, "contractType": " "}
    got = rm.compact("RH", [{**base, "deposit": "5,000", "monthlyRent": 10}, {**base, "deposit": " ", "monthlyRent": 10}])
    assert got == {"내유동": [["648", 39.0, 2, 5000, 10, 3, "", 0, 1999]]}
    apt = rm.compact("Apt", [{**base, "deposit": 1, "monthlyRent": 1, "aptNm": "향동마을4단지(임대)"}])
    assert apt["내유동"][0][7] == 1
    assert json.loads(rm.cache_text({"RH": got, "SH": {}})) == {"RH": got, "SH": {}}


def test_enough_wolse_ignores_jeonse():
    m = rm.match([deal(0, 50)] * 5 + [deal(40000, 0)] * 9, "9", 50, 60, 6.0)
    assert (m["실제월세건수"], m["전세건수"], m["판정에쓴전세환산건수"]) == (5, 9, 0)
    assert m["실제월세_중앙값"] == m["시세월세"] == 50 and m["전세환산_중앙값"] == 200
    assert m["시세판정"] == m["전세제외판정"] == "미달"


def test_jeonse_only_when_short_and_flip_visible():
    m = rm.match([deal(0, 50)] * 2 + [deal(20000, 0)] * 5, "9", 50, 60, 6.0)
    assert m["판정에쓴전세환산건수"] == 5
    assert (m["시세판정"], m["전세제외판정"]) == ("충족", "미달")
    m = rm.match([deal(20000, 0)], "9", 50, 60, 6.0)
    assert (m["시세판정"], m["전세제외판정"]) == ("충족", "자료없음")


def test_cash_only_verdict_and_few_deals_hidden():
    m = rm.match([deal(4000, 50)] * 5 + [deal(20000, 0)] * 2, "9", 50, 60, 6.0)
    assert (m["시세월세"], m["월세액_중앙값"]) == (70, 50)
    assert (m["시세판정"], m["월세액만판정"]) == ("충족", "미달")
    assert m["전세건수"] == 2 and m["전세환산_중앙값"] is None          # 1~2건이면 개별 계약 금액이 드러난다
    m = rm.match([deal(0, 77)], "9", 50, 60, 6.0)
    assert m["시세판정"] == "충족" and 77 not in m.values()


def test_build_year_window():
    rows = [deal(0, 90, year=2018)] * 9 + [deal(0, 40, year=1990)] * 5
    m = rm.match(rows, "9", 50, 60, 6.0, 2000)
    assert (m["건축연도반영"], m["표본건수"], m["시세월세"], m["시세판정"]) == ("반영", 5, 40, "미달")
    m = rm.match(rows, "9", 50, 60, 6.0)
    assert (m["건축연도반영"], m["표본건수"], m["시세판정"]) == ("연도 모름", 14, "충족")
    m = rm.match(rows[:-1], "9", 50, 60, 6.0, 2000)          # ±10년이 4건뿐이면 연도를 가리지 않는다
    assert (m["건축연도반영"], m["표본건수"], m["시세판정"]) == ("거래 부족", 13, "충족")
    assert rm.match(rows, "1-1", 50, 60, 6.0, 2000)["건축연도반영"] == "같은 지번"


def test_item_year_sources():
    row = {"출처": "경매", "PNU": "1130010300107330000", "시도": "서울특별시", "시군구": "강북구", "읍면동": "수유동"}
    def bldg(*days):
        return {"11305-10300-0-0733-0000": {"titles": [{"동": f"{i}동", "사용승인일": d, "주부속": "주건축물"} for i, d in enumerate(days)], "units": {}}}
    deals = [deal(0, 1, jibun="733", year=1995)]
    assert rm.item_year(row, deals, "733", bldg("2003-05-01")) == (2003, "건축물대장")
    assert rm.item_year(row, deals, "733", bldg("1985-01-01", "2020-01-01")) == (1995, "같은 지번 거래")
    assert rm.item_year(row, deals, "9", {}) == (None, "")
    assert rm.item_year(row, deals + [deal(0, 1, jibun="733", year=2020)], "733", {}) == (None, "")


def test_jeonse_rate_cannot_move_verdict_when_wolse_is_enough():
    """전세제외판정 == 시세판정 은 월세 5건 이상이면 구조상 늘 같다. 전환율은 월세 보증금 쪽으로만 들어온다."""
    rows = [deal(2000, 50)] * 5 + [deal(50000, 0)] * 30
    for rate in (1.0, 6.0, 15.0):
        m = rm.match(rows, "9", 50, 60, rate)
        assert m["시세판정"] == m["전세제외판정"] and m["시세월세"] == m["실제월세_중앙값"]
    assert rm.match(rows, "9", 50, 60, 5.0)["시세판정"] != rm.match(rows, "9", 50, 60, 6.0)["시세판정"]


def test_hold_reasons():
    court = {"출처": "경매", "권리확인": "명세서", "인수위험": "", "선순위임차인수": 0, "인수보증금": 0}
    assert rm.hold_reason(court) == ""
    assert rm.hold_reason({**court, "출처": "공매", "인수보증금": 5_000_000}) == rm.HOLD_ONBID       # 공매는 일괄 보류
    assert rm.hold_reason({**court, "선순위임차인수": 1}) == rm.HOLD_UNKNOWN
    assert rm.hold_reason({**court, "선순위임차인수": 1, "인수보증금": 30_000_000}) == ""
    assert rm.hold_reason({**court, "권리확인": None}) == rm.HOLD_UNVERIFIED


def test_deposit_verdict_beside_bid_verdict():
    row = {"필요월세": 400_000, "가정낙찰가": 50_000_000, "인수보증금": 200_000_000}
    assert rm.deposit_need({**row, "인수보증금": 0}) == 40
    full = rm.deposit_need(row)
    assert full * 10_000 == rm.required_monthly_rent(250_000_000, 0.011)
    m = rm.match([deal(0, 50)] * 5, "9", 50, 40, 6.0, full_need=full)
    assert (m["시세판정"], m["보증금포함판정"]) == ("충족", "미달")
    m = rm.match([deal(0, 50)] * 5, "9", 50, 40, 6.0, full_need=40, hold=rm.HOLD_ONBID)
    assert (m["시세판정"], m["보증금포함판정"], m["보증금포함필요월세"]) == ("충족", "판정 보류", None)


@pytest.mark.parametrize("rent, label", [(64, ("충족", "Y")), (63, ("충족", "Y")), (57, ("미달", "Y")), (56, ("미달", "")), (64.1, ("충족", ""))])
def test_near_five_percent_both_sides(rent, label):
    need = 60 if rent != 64 else 62
    m = rm.match([deal(0, rent)] * 5, "9", 50, need, 6.0)
    assert (m["시세판정"], m["경계"]) == label == (m["보증금포함판정"], m["보증금포함경계"])


def test_public_name_filter():
    for name in ("향동마을4단지(임대)", "LH수서2단지아파트", "LH(179-2)", "고양장항LH1단지", "엘에이치3단지", "오류동행복주택"):
        assert rm.PUBLIC_RE.search(name), name
    for name in ("BETHELHOUSE", "CLHOUSE", "PhilHeim", "엘에이치케이빌딩", "래미안포레"):
        assert not rm.PUBLIC_RE.search(name), name


def test_raw_deals_are_ignored_by_git():
    root = pathlib.Path(rm.__file__).parent
    assert "data/rent/" in (root / ".gitignore").read_text(encoding="utf-8").splitlines()


def test_deposit_converted_area_and_lot():
    assert rm.monthly(deal(2000, 50), 6.0) == 60
    rows = [deal(0, 90)] * 5 + [deal(0, 40, jibun="7")] * 20 + [deal(0, 500, area=80, jibun="7")] * 50
    assert rm.match(rows, "1-1", 50, 60, 6.0)["매칭범위"] == "같은 지번"
    m = rm.match(rows, "2", 50, 60, 6.0)
    assert (m["매칭범위"], m["실제월세건수"], m["시세월세"]) == ("같은 동", 25, 40)


class Fake:
    def __init__(self, n):
        self.n, self.calls, self.asked = n, 0, []

    def month(self, kind, code, ym):
        self.calls += 1
        self.asked.append((code, ym))
        return [{"umdNm": "가동", "jibun": i, "excluUseAr": 30, "totalFloorAr": 30, "deposit": 1, "monthlyRent": 1} for i in range(self.n)]


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(rm, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(rm, "INDEX_PATH", tmp_path / "index.json")
    monkeypatch.setattr(rm, "REGIONS", ["41281"])
    return tmp_path


def test_second_run_fetches_only_three_months(cache):
    first, same, nextday = Fake(4), Fake(4), Fake(4)
    assert rm.collect(first, "2026-12-22") == (12, 0, 12)
    assert rm.collect(same, "2026-12-22") == (0, 0, 0) and same.calls == 0
    assert rm.collect(nextday, "2026-12-23") == (3, 0, 3)
    assert {ym for _, ym in nextday.asked} == {"202610", "202611", "202612"}
    rm.collect(Fake(4), "2027-01-02")
    assert not (cache / "41281/202601.json").exists() and (cache / "41281/202701.json").exists()


def test_zero_and_shrunk_months_do_not_overwrite(cache):
    rm.collect(Fake(4), "2026-12-22")
    assert rm.collect(Fake(1), "2026-12-23") == (0, 0, 3)
    got, failed, _ = rm.collect(Fake(0), "2026-12-23")            # 틀린 지역코드도 '정상 0건' 으로 온다
    assert got == 0 and failed == 2
    assert rm.count(rm.load_json(cache / "41281/202611.json")) == 12


def test_renamed_field_is_an_error(cache, capsys):
    class Renamed(Fake):
        def month(self, *a):
            return [{**it, "monthlyRent": None} for it in super().month(*a)]
    assert rm.collect(Renamed(4), "2026-12-22")[0] == 0
    assert "못 읽음" in capsys.readouterr().out


# --- 2026-12-22 Actions: 336개 중 9개만 받고 자료없음 48건으로 멀쩡한 결과를 덮었다 ---------------------

class Flaky(Fake):
    """앞의 good 번만 되고 나머지는 연결이 끊긴다."""
    def __init__(self, good):
        super().__init__(4)
        self.good = good

    def month(self, *a):
        if self.calls >= self.good:
            raise rm.ApiError("ConnectionError RemoteDisconnected")
        return super().month(*a)


@pytest.fixture
def run(cache, monkeypatch):
    """main() 을 임시 폴더에서 돌린다. 어제 결과가 이미 있다."""
    import onbid_telegram as ot
    monkeypatch.setattr(rm, "DATA", cache)
    monkeypatch.setattr(rm, "STATUS_PATH", cache / "rent_status.json")
    monkeypatch.setattr(rm, "WORKERS", 1)
    monkeypatch.setattr(rm, "api_key", lambda: "k")
    monkeypatch.setattr(rm.kst, "today", lambda: "2026-12-22")
    monkeypatch.setattr(rm.sys, "argv", ["rent_market.py", "2026-12-22"])
    monkeypatch.setattr(ot, "load_section", lambda *a: rm.pd.DataFrame([{"출처": "공매", "물건관리번호": "1", "용도": "아파트"}]))
    out = cache / "rent_match_2026-12-22.csv"
    out.write_text("어제 결과", encoding="utf-8")

    def go(client):
        monkeypatch.setattr(rm, "Client", lambda key: client)
        code = 0
        try:
            rm.main()
        except SystemExit as exc:
            code = exc.code
        return code, out.read_text(encoding="utf-8-sig"), rm.load_json(rm.STATUS_PATH)
    return go


def test_failed_collection_keeps_last_result_and_exits_nonzero(run, capsys):
    code, text, status = run(Flaky(9))           # 12개월 중 3개월만 받는다
    assert code == 1 and text == "어제 결과"
    assert status["유지"] and (status["받음"], status["받을것"]) == (3, 12)
    assert "::error::" in capsys.readouterr().out


def test_good_collection_writes(run):
    code, text, status = run(Fake(4))
    assert code == 0 and text.startswith("출처") and not status["유지"]


def test_gate_thresholds(cache):
    assert "받음 9/336" in rm.gate(9, 336, "2026-12-22")
    assert "1곳" in rm.gate(12, 12, "2026-12-22")                        # 비율이 좋아도 캐시가 비어 있으면 안 쓴다
    rm.collect(Fake(4), "2026-12-22")
    assert rm.gate(80, 100, "2026-12-22") == rm.gate(0, 0, "2026-12-22") == rm.gate(None, None, "2026-12-22") == ""
    assert rm.gate(79, 100, "2026-12-22")


def test_second_round_retries_failed_months(cache):
    class Once(Fake):
        def month(self, kind, code, ym):
            if (code, ym) not in self.asked:
                self.asked.append((code, ym))
                raise rm.ApiError("끊김")
            return super().month(kind, code, ym)
    assert rm.collect(Once(4), "2026-12-22") == (12, 0, 12)


def test_client_reuses_connection_and_backs_off(monkeypatch):
    waits, sessions = [], []

    class Session:
        def __init__(self):
            sessions.append(self)
            self.n = 0

        def get(self, *a, **k):
            self.n += 1
            if self.n in (1, 2):
                raise rm.requests.ConnectionError("Remote end closed")
            class R:
                status_code = 200
                json = staticmethod(lambda: {"response": {"header": {"resultCode": "000"}, "body": {"totalCount": 0, "items": ""}}})
            return R()
    monkeypatch.setattr(rm.requests, "Session", Session)
    monkeypatch.setattr(rm.time, "sleep", waits.append)
    c = rm.Client("k")
    assert c.page("RH", "41281", "202611", 1) == ([], 0) and c.page("RH", "41281", "202610", 1) == ([], 0)
    assert len(sessions) == 1 and (c.calls, c.retries) == (4, 2)
    assert [w for w in waits if w != rm.GAP] == list(rm.RETRY_WAITS[:2])
