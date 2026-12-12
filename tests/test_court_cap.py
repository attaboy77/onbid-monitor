"""경매 최저매각가 상한: 넉넉히 받고, 기일내역으로 가격을 교정한 뒤 최종 상한으로 거르는지 시험.

목록 API 의 최저매각가는 직전 기일 가격이라 유찰 1회 이상이면 25~43% 높다. 최종 상한(상가 5억)으로
바로 거르면 실제로는 5억 이하인 물건이 빠진다. 그래서 질의·1차는 ÷0.7(7.15억)로 받고,
유찰 0회는 목록 가격이 정확하므로 바로 최종 상한으로, 나머지는 교정 뒤 최종 상한으로 거른다.

    python -m pytest tests/test_court_cap.py     또는     python tests/test_court_cap.py
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import court_collect  # noqa: E402
import court_rights  # noqa: E402
import kst  # noqa: E402

억 = 100_000_000
COMMERCIAL = next(c for c in court_collect.CATEGORIES if c["slug"] == "commercial")
SALE = "20261229"


def raw(case, failed, listed, appraisal=10 * 억):
    """목록 API 행 하나 (집합건물 1층 20평)."""
    return {
        "boCd": "B214807", "saNo": case, "maemulSer": "1", "docid": f"doc-{case}", "mokGbncd": "03",
        "jiwonNm": "고양지원", "srnSaNo": case, "sclsUtilCd": "21101", "mulJinYn": "Y",
        "printSt": "경기도 고양시 덕양구 어딘가 1층101호", "buldList": "1층101호",
        "pjbBuldList": "철근콘크리트구조 66.12㎡",
        "gamevalAmt": str(int(appraisal)), "minmaePrice": str(int(listed)), "yuchalCnt": str(failed),
        "maeGiil": SALE, "maeHh1": "1000",
    }


def schedule(failed, price):
    """유찰 failed 번 뒤 다음 매각기일 최저가가 price 인 기일내역 (캐시 형식)."""
    rows = [{"ymd": f"2026{m:02d}01", "hm": "1000", "kind": "01", "rslt": "002", "price": int(price * 2), "amt": None}
            for m in range(1, failed + 1)]
    rows.append({"ymd": SALE, "hm": "1000", "kind": "01", "rslt": None, "price": int(price), "amt": None})
    rows.append({"ymd": "20270105", "hm": "1400", "kind": "02", "rslt": None, "price": 0, "amt": None})
    return rows


def entry(failed, price, fetched):
    return {"area": None, "spec": None, "dxdy": schedule(failed, price), "sale": SALE,
            "fetched": fetched, "used": fetched}


def run(monkeypatch, rows, fetched_now, cached_before=None):
    """build_dataframe 을 돌린다. fill_details 는 사이트 대신 fetched_now(사건→(유찰, 기일내역 가격))로 교정한다.

    돌려주는 것: (최종 DataFrame, fill_details 가 받은 사건번호 목록)
    """
    today = kst.today()
    monkeypatch.setattr(court_rights, "load_detail_cache", lambda: dict(cached_before or {}))
    seen = []

    def fake_fill_details(df):
        seen.extend(df["사건번호"])
        cache = {f"고양지원|{case}|1": entry(failed, price, today) for case, (failed, price) in fetched_now.items()}
        return court_collect.apply_schedule(df, cache, today)

    monkeypatch.setattr(court_collect, "fill_details", fake_fill_details)
    out = court_collect.build_dataframe(rows, COMMERCIAL)
    return out, seen


def test_caps_configured():
    caps = {c["slug"]: (c["max_min_price"], c["final_max_min_price"]) for c in court_collect.CATEGORIES}
    assert caps == {"commercial": (715_000_000, 500_000_000), "residential": (143_000_000, 100_000_000)}


def test_unfailed_between_caps_dropped_without_detail(monkeypatch):
    """유찰 0회 물건이 1차 상한과 최종 상한 사이면 상세 없이 걸러진다."""
    out, seen = run(monkeypatch, [raw("2026타경1", 0, 6 * 억), raw("2026타경2", 0, 4 * 억)], {})
    assert "2026타경1" not in seen                     # 상세를 받으러 가지 않는다
    assert list(out["사건번호"]) == ["2026타경2"]
    assert out.iloc[0]["최저매각가"] == 4 * 억


def test_failed_item_survives_after_correction(monkeypatch):
    """유찰 1회 이상 물건이 목록으론 5억 초과지만 교정 후 5억 아래로 내려오면 살아남는다."""
    out, seen = run(monkeypatch, [raw("2025타경3", 1, 6 * 억)], {"2025타경3": (1, 4.8 * 억)})
    assert "2025타경3" in seen
    assert len(out) == 1
    row = out.iloc[0]
    assert row["최저매각가"] == 4.8 * 억 and row["최저가출처"] == court_collect.SRC_SCHEDULE
    assert row["최저가율(%)"] == 48
    assert row["가정낙찰가"] > 0                        # 수익 컬럼은 교정된 가격으로 계산된다


def test_failed_item_still_over_cap_dropped(monkeypatch):
    """교정 후에도 최종 상한을 넘으면 걸러진다."""
    out, seen = run(monkeypatch, [raw("2025타경4", 2, 7 * 억), raw("2025타경3", 1, 6 * 억)],
                    {"2025타경4": (2, 5.6 * 억), "2025타경3": (1, 4.8 * 억)})
    assert "2025타경4" in seen
    assert list(out["사건번호"]) == ["2025타경3"]


def test_over_query_cap_dropped_first(monkeypatch):
    out, seen = run(monkeypatch, [raw("2025타경5", 1, 8 * 억), raw("2025타경3", 1, 6 * 억)],
                    {"2025타경3": (1, 4.8 * 억)})
    assert "2025타경5" not in seen
    assert list(out["사건번호"]) == ["2025타경3"]


def test_uncorrected_failed_item_uses_list_price(monkeypatch):
    """상세를 못 받으면 목록 가격(높게 잡힌 값)으로 최종 상한을 적용한다 — 예전보다 넓게 받지 않는다."""
    out, _ = run(monkeypatch, [raw("2025타경6", 1, 6 * 억), raw("2025타경7", 1, 4.5 * 억)], {})
    assert list(out["사건번호"]) == ["2025타경7"]
    assert out.iloc[0]["최저가출처"] == court_collect.SRC_NO_DETAIL


def test_known_over_cap_not_fetched_again(monkeypatch):
    """어제 받은 기일내역이 아직 맞고(매각기일·유찰횟수 같음) 최종 상한을 넘으면 오늘 다시 받지 않는다."""
    yesterday = "2000-01-01"
    cached = {"고양지원|2025타경8|1": entry(1, 5.2 * 억, yesterday),
              "고양지원|2025타경9|1": entry(1, 5.2 * 억, yesterday)}
    # 2025타경9 는 목록 유찰횟수가 2 로 늘어 캐시가 낡았다 → 빼지 않고 다시 받는다
    out, seen = run(monkeypatch, [raw("2025타경8", 1, 6 * 억), raw("2025타경9", 2, 6 * 억)],
                    {"2025타경9": (2, 4.2 * 억)}, cached_before=cached)
    assert "2025타경8" not in seen and "2025타경9" in seen
    assert list(out["사건번호"]) == ["2025타경9"]


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-v"]))
