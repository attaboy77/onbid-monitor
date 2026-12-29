"""공매 목록이 0건일 때: 필터 결과인지 API 이상인지 가른다 (onbid_collect2 → onbid_telegram).

2026-12-24 부터 공매 주택이 날마다 0건이었는데, API 는 정상(총 1,107건)이고 조건에 맞는 물건이 없었을 뿐인데도
텔레그램이 '수집 이상 — 온비드 API 가 빈 결과를 돌려줌' 이라고 알렸다. 자료는 모두 지어낸 것이다.
"""
import json
import sys
from pathlib import Path

import pandas as pd
import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import kst  # noqa: E402
import onbid_collect2 as oc  # noqa: E402
import onbid_telegram as tg  # noqa: E402
import run_status  # noqa: E402

DAY = "2026-12-30"
SEOUL = "서울특별시"
NOTE = "공매 주택: 조건에 맞는 물건 없음"


def item(no, mcls="10200", scls="10205", appraisal=90_000_000, sqms=50.0, **extra):
    blank = {c: "" for c in oc.RENAMES}      # 실제 응답에 있는 나머지 칸
    return {**blank, "cltrMngNo": f"2026-{no:05d}-001", "onbidCltrNm": f"비밀동 {no} 제2층 제201호", "cltrUsgMclsCtgrId": mcls,
            "cltrUsgSclsCtgrId": scls, "apslEvlAmt": appraisal, "bldSqms": sqms, "landSqms": 10, "usbdNft": 0,
            "alcYn": "N", "dspsMthodNm": "매각", "cltrBidBgngDt": "202701041400", "lctnSggnm": "금천구", **extra}


SHOP = item(1, mcls="10300", scls="10301", appraisal=300_000_000)
# 주택은 셋 다 걸린다: 9평, 면적 없음, 감정가 초과. 도시형생활주택(10208)은 용도에서 빠진다
FILTERED = [item(2, sqms=30.0), item(3, sqms=None), item(4, appraisal=200_000_000), item(5, scls="10208")]


class Api:
    """지역마다 정해 둔 응답을 주는 가짜 온비드. 값: 물건 목록 / 예외 / payload(dict) / (물건 목록, 총건수)."""

    def __init__(self, **by_region):
        self.by_region = {"서울": [SHOP, *FILTERED], "덕양구": [SHOP], "일산동구": [SHOP], "일산서구": [SHOP], **by_region}

    def __call__(self, query):
        name = "서울" if query["lctnSdnm"] == SEOUL else query["lctnSggnm"].split()[-1]
        answer = self.by_region[name]
        if isinstance(answer, Exception):
            raise answer
        if not isinstance(answer, dict):
            items, total = answer if isinstance(answer, tuple) else (answer, len(answer))
            answer = {"header": {"resultCode": "00"},
                      "body": {"items": {"item": items if query["pageNo"] == 1 else []}, "totalCount": total}}
        response = requests.Response()
        response.status_code, response.url = 200, "https://example.invalid/"
        response._content = json.dumps(answer).encode()
        return response


@pytest.fixture
def run(tmp_path, monkeypatch):
    """run(api) → 텔레그램 메시지. 경매는 두 구분 모두 물건이 있는 날이다. run.failed 는 수집이 실패로 끝났는지."""
    monkeypatch.setattr(kst, "today", lambda: DAY)
    monkeypatch.setattr(oc, "SERVICE_KEY", "k" * 10)
    monkeypatch.setattr(oc.time, "sleep", lambda s: None)
    for module in (oc, tg):
        monkeypatch.setattr(module, "OUT_DIR", tmp_path)
    for slug in ("commercial", "residential"):
        pd.DataFrame([{
            "물건명": "서울특별시 금천구 시흥동 1", "시군구": "금천구", "읍면동": "시흥동", "법원": "가나지원",
            "사건번호": "2026타경1", "물건번호": 1, "물건관리번호": "가나지원 2026타경1-1", "감정가": 1e8, "최저매각가": 5e7,
            "유찰횟수": 1, "평수": 10.0, "층": 1, "필요월세": 5e5, "평당필요월세": 5e4, "1층환산 평당필요월세": 5e4,
            "인수위험": "", "경고": "", "권리확인": "명세서",
        }]).to_csv(tmp_path / f"court_{slug}_{DAY}.csv", index=False, encoding="utf-8-sig")

    def go(api):
        monkeypatch.setattr(oc, "get_with_retry", api)
        go.failed = False
        try:
            oc.main()
        except SystemExit as exc:
            assert exc.code == 1
            go.failed = True
        # 상세조회 단계 흉내: 목록에 물건이 있으면 상세 파일이 생긴다
        listing = tmp_path / f"onbid_commercial_{DAY}.csv"
        if tg.csv_rows(listing):
            (tmp_path / f"onbid_commercial_detail_{DAY}.csv").write_bytes(listing.read_bytes())
        return tg.build_message(DAY, DAY)
    return go


def test_filter_only_zero_is_a_note_not_a_warning(run, capsys):
    text = run(Api())
    assert "수집 이상" not in text and "빈 결과" not in text
    assert text.split("\n").count(NOTE) == 1 and text.count("조건에 맞는 물건 없음") == 1     # 상가는 물건이 있다
    log = capsys.readouterr().out
    house = log[log.index("[주택]"):]
    assert "주택 용도만: 5 → 3 (대분류 일치 4, 그중 대상 아닌 소분류 1)" in house
    assert "감정가 0~100,000,000원: 3 → 2 (감정가 빈 물건 0)" in house
    assert "평수 10.0평 이상: 2 → 0 (제외: 면적 빈 물건 1, 10.0평 미만 1)" in house
    assert "비밀동" not in house                      # 건수만 남기고 물건 내용은 찍지 않는다


ERROR = {"header": {"resultCode": "22", "resultMsg": "LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR"}}
NODATA = {"header": {"resultCode": "03", "resultMsg": "NODATA_ERROR"}}


@pytest.mark.parametrize("api, why", [
    (Api(일산서구=ERROR), "경기도 고양시 일산서구 응답 오류"),
    (Api(서울=NODATA), "서울특별시 총건수 0건"),
    (Api(서울=[]), "서울특별시 총건수 0건"),
    (Api(덕양구=NODATA, 일산동구=[], 일산서구=NODATA), "고양시 3개 구 모두 총건수 0건"),
    (Api(덕양구=[], 일산동구=[], 일산서구=ERROR), "경기도 고양시 일산서구 응답 오류"),
    (Api(덕양구=[], 일산서구=([SHOP], 9)), "경기도 고양시 일산서구 9건 중 1건만 받음"),
    (Api(서울=([SHOP, *FILTERED], 900)), "서울특별시 900건 중 5건만 받음"),
    (Api(덕양구=requests.ConnectTimeout("막힘")), "경기도 고양시 덕양구 요청 실패"),
], ids=["오류 코드", "서울 자료 없음", "서울 0건", "고양 세 구 0건", "두 구 0건 + 오류", "한 구 0건 + 덜 받음",
        "페이지가 끊김", "시간 초과"])
def test_incomplete_region_fails_and_saves_nothing(run, tmp_path, api, why):
    """한 지역이라도 다 못 받으면 저장하지 않고 실패로 끝낸다 (run_status 가 재시도를 띄운다)."""
    text = run(api)
    assert run.failed and not list(tmp_path.glob("onbid_*.csv")) and not list(tmp_path.glob("*first_seen*"))
    assert "<b>수집 이상</b>" in text and NOTE not in text
    assert "• 공매 상가: 수집 파일 없음 (온비드 수집 실패)" in text
    # 같은 날 앞 실행이 남긴 파일(0건 CSV·최초발견일)은 그대로 두고, 그 0건을 정상이라고 하지도 않는다
    assert NOTE in run(Api()) and not run.failed
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.name != "onbid_status.json"}
    text = run(api)
    assert run.failed and f"• 공매 주택: 0건 (온비드 API 이상: {why})" in text and NOTE not in text
    assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.name != "onbid_status.json"}


@pytest.mark.parametrize("zero", [[], NODATA], ids=["정상 코드 0건", "자료 없음"])
@pytest.mark.parametrize("names", [["일산서구"], ["덕양구"], ["덕양구", "일산동구"]], ids="+".join)
def test_empty_goyang_district_is_saved_with_a_note(run, tmp_path, monkeypatch, names, zero):
    """고양시 구 하나나 둘이 0건이면 나머지를 저장하고 한 줄로만 알린다. 경고도 재시도도 없다."""
    text = run(Api(**dict.fromkeys(names, zero)))
    assert not run.failed and tg.csv_rows(tmp_path / f"onbid_commercial_{DAY}.csv") == 1
    assert "수집 이상" not in text
    lines = text.split("\n")
    assert [x for x in lines if "온비드 물건 0건" in x] == [f"공매 {n}: 온비드 물건 0건" for n in names]
    assert lines.count(NOTE) == 1                       # 구분별 0건 안내는 그대로
    # 재시도 여부는 수집 단계 결과와 파일로 정한다
    monkeypatch.setattr(run_status, "DATA", tmp_path)
    assert run_status.judge("공매", "success", DAY) == (run_status.OK, "")


def test_empty_district_note_only_when_collection_was_fine(run):
    assert "온비드 물건 0건" not in run(Api())
    run(Api(일산서구=[]))
    text = run(Api(일산서구=ERROR))                       # 같은 날 다시 돌려 실패하면 0건이라고 하지 않는다
    assert run.failed and "온비드 물건 0건" not in text and "수집 이상" in text


@pytest.mark.parametrize("content", [None, "깨진 파일", '{"날짜": "2026-12-29", "이상": []}'],
                         ids=["기록 없음", "못 읽음", "어제 기록"])
def test_without_todays_record_it_warns(run, tmp_path, content):
    run(Api())
    path = tmp_path / "onbid_status.json"
    path.unlink() if content is None else path.write_text(content, encoding="utf-8")
    text = tg.build_message(DAY, DAY)
    assert "• 공매 주택: 0건 (온비드 API 응답 기록이 없어 원인을 알 수 없음)" in text and NOTE not in text


def test_status_has_counts_only(run, tmp_path):
    run(Api())
    raw = (tmp_path / "onbid_status.json").read_text(encoding="utf-8")
    status = json.loads(raw)
    assert status["지역"][SEOUL] == {"총건수": 5, "받음": 5} and len(status["지역"]) == len(oc.TARGETS)
    assert (status["날짜"], status["이상"]) == (DAY, []) and "비밀동" not in raw


# --- 페이지를 넘기는 사이 총건수가 바뀌는 경우 ------------------------------------------

def collect(monkeypatch, passes, size=2):
    """passes: 읽을 때마다의 쪽별 (행 수, 총건수). 다 쓰면 마지막 것을 되풀이한다. (받은 행, 기록, 읽은 횟수)"""
    state = {"pass": -1}

    def fetch(params, page):
        if page == 1:
            state["pass"] += 1
        pages = passes[min(state["pass"], len(passes) - 1)]
        n, total = pages[page - 1] if page <= len(pages) else (0, 0)       # 끝을 넘긴 쪽은 NODATA
        return [{"읽은 회": state["pass"]}] * n, total

    monkeypatch.setattr(oc, "fetch_page", fetch)
    monkeypatch.setattr(oc.time, "sleep", lambda s: None)
    record = {}
    rows = oc.collect_region({"lctnSdnm": SEOUL}, record)
    return rows, record, state["pass"] + 1


STEADY = [(2, 5), (2, 5), (1, 5)]


def test_steady_total_is_read_once(monkeypatch):
    rows, record, passes = collect(monkeypatch, [STEADY])
    assert (len(rows), passes, oc.region_problem(record)) == (5, 1, "")


@pytest.mark.parametrize("first", [
    [(2, 6), (2, 5), (1, 5)],           # 줄었다: 개수는 맞지만 행이 밀려 하나를 건너뛰었을 수 있다 (2026-12-21 꼴)
    [(2, 4), (2, 5), (1, 5)],           # 늘었다
    [(2, 5), (2, 5)],                   # 마지막 쪽이 사라져 하나 모자라 보인다
], ids=["줄어듦", "늘어남", "마지막 쪽이 사라짐"])
def test_total_changed_while_paging_is_read_again_not_failed(monkeypatch, first):
    rows, record, passes = collect(monkeypatch, [first, STEADY])
    assert (len(rows), passes, oc.region_problem(record)) == (5, 2, "")
    assert {r["읽은 회"] for r in rows} == {1}          # 앞서 읽은 것과 섞지 않는다


def test_total_that_keeps_changing_is_accepted_when_all_received(monkeypatch):
    rows, record, passes = collect(monkeypatch, [[(2, 6), (2, 5), (1, 5)]])
    assert (len(rows), passes, oc.region_problem(record)) == (5, oc.REGION_PASSES, "")


@pytest.mark.parametrize("pages", [[(2, 5), (1, 5), (1, 5)], [(2, 5), (2, 5)]], ids=["짧은 쪽", "끊긴 쪽"])
def test_short_every_time_is_a_problem(monkeypatch, pages):
    rows, record, passes = collect(monkeypatch, [pages])
    assert passes == oc.REGION_PASSES and oc.region_problem(record) == "5건 중 4건만 받음"


def test_zero_is_confirmed_before_it_is_believed(monkeypatch):
    rows, record, passes = collect(monkeypatch, [[(0, 0)], STEADY])         # 잠깐 0건이라고 했다가 정상
    assert (len(rows), passes, oc.region_problem(record)) == (5, 2, "")
    rows, record, passes = collect(monkeypatch, [[(0, 0)]])
    assert (len(rows), passes, oc.region_problem(record)) == (0, oc.REGION_PASSES, oc.EMPTY)


def test_zero_after_items_were_seen_is_short_not_empty(monkeypatch):
    rows, record, _ = collect(monkeypatch, [[(2, 5), (1, 5)], [(0, 0)]])    # 5건이라더니 0건이라고 한다
    assert rows == [] and oc.region_problem(record) == "5건 중 0건만 받음"
