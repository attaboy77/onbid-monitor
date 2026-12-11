"""감정평가요항표 캐시(court_aee): 코드표로 제목을 붙이고, 이름을 가리고, 형식 검사를 하는지."""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import court_aee  # noqa: E402

# 실명이 아닌 지어낸 이름
DETAIL = {"aeeWevlMnpntLst": [
    {"cortOfcCd": "B000210", "csNo": "20250130103434", "aeeWevlMnpntDtlSeq": 1,
     "aeeWevlMnpntTbltDvsCd": "00082003", "aeeWevlMnpntItmCd": "00083003",
     "aeeWevlMnpntCtt": "인근에 노선버스정류장 및 사당역(지하철 2호선 및 4호선)이 소재함."},
    {"cortOfcCd": "B000210", "csNo": "20250130103434", "aeeWevlMnpntDtlSeq": 2,
     "aeeWevlMnpntTbltDvsCd": "00082003", "aeeWevlMnpntItmCd": "00083026",
     "aeeWevlMnpntCtt": "-등기사항전부증명서상 소유자는 &amp;quot;&amp;quot;홍길동&amp;quot;&amp;quot;임.\n임대관계 미상임."},
    {"cortOfcCd": "B000210", "csNo": "20250130103434", "aeeWevlMnpntDtlSeq": 1,
     "aeeWevlMnpntTbltDvsCd": "00082001", "aeeWevlMnpntItmCd": "00083011",
     "aeeWevlMnpntCtt": "도시지역,   제2종일반주거지역"},
]}


def test_entry_titles_masking_and_newlines():
    entry, unknown = court_aee.entry_from_detail(DETAIL, "2026-12-11")
    assert unknown == []
    items = entry["items"]
    assert [it["제목"] for it in items] == ["교통상황", "기타참고사항(임대관례 및 기타)", "토지이용계획 및 제한상태"]
    assert [it["표"] for it in items] == ["00082003", "00082003", "00082001"]
    assert "사당역" in items[0]["글"]
    assert "홍길동" not in items[1]["글"] and "○○○" in items[1]["글"]
    assert items[1]["글"].count("\n") == 1            # 줄바꿈은 남긴다
    assert items[2]["글"] == "도시지역, 제2종일반주거지역"
    assert court_aee.validate({"서울중앙지방법원|2025타경103434": entry}) == []


def test_case_key_and_remember():
    store = {}
    court_aee.remember(store, " 고양지원 ", "2024타경5253", DETAIL, "2026-12-11")
    assert list(store) == ["고양지원|2024타경5253"]
    court_aee.remember(store, "고양지원", "2024타경9999", {}, "2026-12-11")   # 요항표 없음도 남긴다
    assert store["고양지원|2024타경9999"]["items"] == []


def test_unknown_code_kept_as_code():
    detail = {"aeeWevlMnpntLst": [dict(DETAIL["aeeWevlMnpntLst"][0], aeeWevlMnpntItmCd="00083099")]}
    entry, unknown = court_aee.entry_from_detail(detail, "2026-12-11")
    assert unknown == ["00083099"]
    assert entry["items"][0]["제목"] == "00083099"
    assert court_aee.validate({"고양지원|2024타경5253": entry}) == []


def test_validate_rejects_unmasked_name_and_bad_shape():
    entry, _ = court_aee.entry_from_detail(DETAIL, "2026-12-11")
    raw = json.loads(json.dumps(entry, ensure_ascii=False))
    raw["items"][1]["글"] = "소유자는 홍길동임"
    assert court_aee.validate({"고양지원|2024타경5253": raw})
    assert court_aee.validate({"고양지원|2024타경5253|1": entry})          # 물건 단위 키는 받지 않는다
    assert court_aee.validate({"고양지원|2024타경5253": dict(entry, 원문="x")})
