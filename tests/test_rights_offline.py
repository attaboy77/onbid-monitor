"""법원경매 접속·조회가 실패한 날의 권리분석 (court_rights.process).

2026-12-29 두 번째 실행에서 사이트 접속이 안 되자 TOP 20 이 미조회로 덮여, 이미 확인한 인수위험·인수보증금이
사라졌다 (주택 한 건은 실질매입가 2억 1,603만 → 903만). 실패하면 저장된 캐시로 판정하고, 캐시도 없으면
'권리 미확인(조회 실패)' 로 텔레그램 TOP 에서 뺀다. 자료는 모두 지어낸 것이다.
"""
import pathlib
import sys

import pandas as pd
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import court_collect  # noqa: E402
import court_rights as cr  # noqa: E402
import onbid_telegram  # noqa: E402
from onbid_collect2 import add_rent_columns  # noqa: E402

TODAY = "2026-12-29"
SALE = "20270105"
RANK = "평당필요월세"
DEPOSIT = 207_000_000


class BrokenClient:
    """접속은 됐지만 물건마다 상세 조회가 실패하는 사이트."""
    court_codes = {"가나지원": "B000001"}

    def detail(self, *args):
        raise ConnectionError("시간 초과")


class RewrittenClient(BrokenClient):
    """상세는 주는데 (명세서가 재작성돼 있다) PDF 는 못 주는 사이트."""
    def detail(self, *args):
        return {"dspslGdsDxdyInfo": {"dspslGdsSpcfcEcdocId": "NEWDOC", "gdsSpcfcWrtYmd": "20261228"}}

    def spec_pdf(self, *args):
        raise ConnectionError("시간 초과")


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(cr.time, "sleep", lambda s: None)


def spec(no, written=20261220):
    return {"문서": f"DOC{no}", "작성일": written, "최선순위일자": 20220207, "최선순위": "2022.02.07. 근저당권",
            "배당요구종기": 20260301, "인수권리": "", "지상권": "", "비고": ""}


def make(tmp_path, n, senior=(), no_cache=(), no_occupants=(), unwritten=()):
    """물건 n 건 (번호가 작을수록 싸다). (CSV 경로, 점유자 캐시, 상세 캐시)"""
    df = pd.DataFrame([{
        "출처": "법원경매", "법원": "가나지원", "사건번호": f"2026타경{i}", "물건번호": 1,
        "물건관리번호": f"가나지원 2026타경{i}-1", "PNU": "", "물건명": f"서울특별시 금천구 시흥동 {i} 제1층 제101호",
        "시군구": "금천구", "읍면동": "시흥동", "감정가": 300_000_000, "최저매각가": 9_000_000 + i * 1_000_000,
        "최저가율(%)": 3, "유찰횟수": 3, "매각기일": SALE, "입찰시작": SALE + "1000", "입찰마감": SALE + "1000",
        "경고": "", "배분요구종기": "", "평수": 10.0, "층": 1, "지하여부": "", "신규": "",
    } for i in range(1, n + 1)])
    category = next(c for c in court_collect.CATEGORIES if c["slug"] == "residential")
    add_rent_columns(df, "감정가", category, min_price_col="최저매각가")
    path = tmp_path / f"court_residential_{TODAY}.csv"
    df.to_csv(path, index=False, encoding="utf-8-sig")

    cache, details = {}, {}
    for i in range(1, n + 1):
        if i in no_cache:
            continue
        s = spec(i) if i not in unwritten else {**spec(i), "문서": "", "작성일": None}
        details[f"가나지원|2026타경{i}|1"] = {"area": None, "spec": s, "dxdy": [], "sale": SALE,
                                          "fetched": "2026-12-28", "used": "2026-12-28"}
        if i in no_occupants or i in unwritten:
            continue
        # 선순위 임차인: 전입이 최선순위보다 빠르고 배당요구를 안 했다
        occupants = [{"전입": 20200101, "확정": None, "보증금": DEPOSIT, "배당요구": None}] if i in senior else []
        cache[cr.spec_key(s)] = {"점유자": occupants, "v": cr.PARSER_VERSION, "used": "2026-12-28"}
    return path, cache, details


def run(path, client, cache, details):
    out = cr.process(path, client, cache, details, TODAY, RANK, {"pdf": 80})
    out.to_csv(path, index=False, encoding="utf-8-sig")
    written = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    assert cr.validate_output(written) == []
    return written.set_index("사건번호")


def telegram_top(tmp_path, monkeypatch):
    """텔레그램 메시지에 실린 사건 일련번호."""
    monkeypatch.setattr(onbid_telegram, "OUT_DIR", tmp_path)
    text = onbid_telegram.build_message(TODAY)
    return [int(m) for m in onbid_telegram.re.findall(r"<code>(\d+)</code>", text)]


@pytest.mark.parametrize("client", [None, BrokenClient()], ids=["접속 실패", "개별 조회 실패"])
def test_keeps_risk_and_deposit_from_cache(tmp_path, monkeypatch, client):
    row = run(*_args(make(tmp_path, 25, senior=(1,)), client))
    first = row.loc["2026타경1"]
    assert first["권리확인"] == "명세서" and first["인수위험"] == "선순위임차인 인수"
    assert float(first["인수보증금"]) == DEPOSIT and float(first["선순위임차인수"]) == 1
    assert float(first["실질매입가"]) == float(first["가정낙찰가"]) + DEPOSIT      # 보증금이 빠져 싸 보이지 않는다
    assert first["명세서작성일"].startswith("20261220") and first["배분요구종기"] == "2026/03/01"
    assert set(row["권리확인"]) == {"명세서"}                                     # TOP 20 안팎 모두
    top = telegram_top(tmp_path, monkeypatch)
    assert 1 not in top and 2 in top


@pytest.mark.parametrize("client", [None, BrokenClient()], ids=["접속 실패", "개별 조회 실패"])
def test_without_cache_is_failed_and_not_in_top(tmp_path, monkeypatch, client):
    # 1: 상세 캐시도 없음, 2: 명세서 요약은 있는데 점유자 표 없음, 3: 저장된 상세에 명세서가 아직 없음
    # 22: TOP 20 밖인데 점유자 표 없음. 앞의 셋이 빠지면 텔레그램 TOP 으로 올라올 수 있는 순위다
    row = run(*_args(make(tmp_path, 25, no_cache=(1,), no_occupants=(2, 22), unwritten=(3,)), client))
    for no in (1, 2, 3, 22):
        r = row.loc[f"2026타경{no}"]
        assert (r["권리확인"], r["인수위험"]) == ("조회실패", "권리 미확인(조회 실패)"), no
        assert r["실질매입가"] == cr.DEPOSIT_UNKNOWN, no
    top = telegram_top(tmp_path, monkeypatch)
    assert top and not {1, 2, 3, 22} & set(top)


def test_outside_top_without_any_cache_when_site_down(tmp_path):
    row = run(*_args(make(tmp_path, 25, no_cache=(23,)), None))
    assert row.loc["2026타경23", "권리확인"] == "조회실패"


def test_outside_top_not_written_yet_stays_unchecked(tmp_path):
    """TOP 밖에서 '명세서 작성 전' 인 것을 이미 아는 물건은 조회 실패가 아니다."""
    row = run(*_args(make(tmp_path, 25, unwritten=(24,)), None))
    assert (row.loc["2026타경24", "권리확인"], row.loc["2026타경24", "인수위험"]) == ("미조회", "")


def test_rewritten_spec_without_pdf_is_not_judged_by_old_one(tmp_path):
    """명세서가 재작성된 것을 알았는데 새 PDF 를 못 읽었으면 옛 명세서로 안전하다고 하지 않는다."""
    row = run(*_args(make(tmp_path, 3), RewrittenClient()))
    assert set(row["권리확인"]) == {"조회실패"}


def _args(made, client):
    path, cache, details = made
    return path, client, cache, details
