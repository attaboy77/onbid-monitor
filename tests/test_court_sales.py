"""매각결과 수집(court_sales) 시험: 숫자·코드만 담고 글자 칸은 원천 차단하는지, 물건 단위로 묶는지.

    python -m pytest tests/test_court_sales.py     또는     python tests/test_court_sales.py
"""
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import court_sales  # noqa: E402

TODAY = "2026-12-12"


def row(**kw):
    """응답 한 행. 글자 칸(물건비고·주소·법원 이름)에 일부러 이름처럼 보이는 글을 넣는다."""
    base = {
        "boCd": "B214807", "saNo": "20240130081448", "maemulSer": "1", "maeGiil": "20261209",
        "maegyuljGiil": "20261216", "mulStatcd": "04", "yuchalCnt": "6", "minmaePrice": "92707000",
        "maeAmt": "96233000", "gamevalAmt": "788000000", "lclsUtilCd": "20000", "mclsUtilCd": "21100",
        "sclsUtilCd": "21101", "daepyoSidoCd": "41", "daepyoSiguCd": "471", "daepyoDongCd": "132", "mokGbncd": "03",
        "mulBigo": "임차인 홍길동 대항력 있음", "maejibun": "홍길동 외 1", "convAddr": "고양시 덕양구 어딘가",
        "printSt": "경기도 고양시 덕양구 화정동 1 1층", "jiwonNm": "고양지원", "srnSaNo": "2024타경81448",
        "tel": "031-920-6325", "buldNm": "어떤빌딩",
    }
    base.update(kw)
    return base


def test_only_numbers_and_codes():
    key, rec = court_sales.record_of(row())
    assert key == "B214807|20240130081448|1|20261209"
    assert set(rec) == {"court", "case", "item", *[n for n, _ in court_sales.FIELDS.values()]}
    assert rec["min"] == 92_707_000 and rec["amt"] == 96_233_000 and rec["failed"] == 6
    text = json.dumps(rec, ensure_ascii=False)
    for word in ("홍길동", "고양", "임차인", "031-920", "어떤빌딩", "타경"):
        assert word not in text


def test_text_in_code_field_dropped():
    """코드 칸에 글자가 들어와도 담지 않는다 (None)."""
    _, rec = court_sales.record_of(row(sclsUtilCd="근린생활시설", yuchalCnt="여섯"))
    assert rec["scl"] is None and rec["failed"] is None


def test_unsold_amount_none():
    _, rec = court_sales.record_of(row(maeAmt="0", mulStatcd="03"))
    assert rec["amt"] is None


def test_merge_groups_lump_sale_by_item():
    """일괄매각: 같은 물건의 토지 행·건물 행은 한 기록, 용도는 건물 행 것. 매각기일이 다르면 따로."""
    cache = {}
    rows = [row(mokGbncd="01", lclsUtilCd="10000", mclsUtilCd="10100", sclsUtilCd="10108"),
            row(mokGbncd="02"),
            row(maeGiil="20261021", minmaePrice="132438000", maeAmt="140000000")]
    added, updated = court_sales.merge(cache, rows, TODAY)
    assert (added, updated) == (2, 0)
    rec = cache["B214807|20240130081448|1|20261209"]
    assert rec["scl"] == "21101" and rec["mok"] == "02"
    assert rec["seen"] == rec["used"] == TODAY
    # 다음 날 상태가 바뀌면 갱신, 처음 본 날은 그대로
    added, updated = court_sales.merge(cache, [row(mulStatcd="05")], "2026-12-13")
    assert (added, updated) == (0, 1)
    rec = cache["B214807|20240130081448|1|20261209"]
    assert rec["stat"] == "05" and rec["seen"] == TODAY and rec["used"] == "2026-12-13"


def test_validate():
    cache = {}
    court_sales.merge(cache, [row()], TODAY)
    assert court_sales.validate(json.loads(court_sales.cache_text(cache))) == []
    key = next(iter(cache))
    bad = json.loads(json.dumps(cache))
    bad[key]["mulBigo"] = "임차인 홍길동"
    assert court_sales.validate(bad)                     # 허용되지 않은 키 + 한글
    bad = json.loads(json.dumps(cache))
    bad[key]["scl"] = "근린"
    assert any("한글" in p for p in court_sales.validate(bad))
    bad = json.loads(json.dumps(cache))
    bad[key]["min"] = "92707000"
    assert court_sales.validate(bad)                     # 숫자 칸에 글자
    assert court_sales.validate({"홍길동|1|1|20261209": {}})


def test_request_body():
    body = court_sales.request_body("41", "471", "21100", 2, "20261205", "20261212")
    info = body["dma_srchGdsDtlSrchInfo"]
    assert info["pgmId"] == "PGJ158M01" and info["statNum"] == "3" and info["auctnGdsStatCd"] == "02"
    assert (info["bidBgngYmd"], info["bidEndYmd"]) == ("20261205", "20261212")
    assert (info["rprsAdongSdCd"], info["rprsAdongSggCd"], info["mclDspslGdsLstUsgCd"]) == ("41", "471", "21100")
    assert info["lwsDspslPrcMax"] == ""
    assert body["dma_pageInfo"]["pageSize"] == 50 and body["dma_pageInfo"]["pageNo"] == 2


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-v"]))
