"""사이트의 월세 시세 표시(build_site.rent_*): 표본 건수, 현금만으로 미달, 단독 참고, 연도 미반영."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import build_site as bs  # noqa: E402

BASE = {"유형": "연립다세대", "법정동": "내유동", "매칭범위": "같은 동", "건축연도": 2003.0, "연도출처": "건축물대장",
        "건축연도반영": "반영", "표본건수": 7, "실제월세건수": 7, "판정에쓴전세환산건수": 0, "시세월세": 70.0, "월세액_중앙값": 60.0,
        "필요월세": 65.0, "시세판정": "충족", "월세액만판정": "충족", "전환율": 6.2, "전환율지역": "경기", "전환율기준월": "2026-10",
        "경계": "", "보증금포함판정": "충족", "보증금포함필요월세": 65.0, "보증금포함경계": "", "보류사유": "", "인수보증금": None, "보증금배수": None}


def page(**kw):
    rows = bs.rent_section({"_시세": {**BASE, **kw}})
    return " ".join(k + v for k, v in rows)


def test_sample_size_shown_in_list_and_detail():
    assert bs.rent_record({"_시세": BASE})["mktN"] == 7
    html = page()
    assert "<strong>7건</strong>" in html and "±10년" in html and "2003년 (건축물대장)" in html and bs.CASH_SHORT not in html
    assert "전세 환산 2건" in page(판정에쓴전세환산건수=2)


def test_cash_only_shortfall():
    assert bs.CASH_SHORT in page(월세액만판정="미달")
    assert bs.rent_record({"_시세": {**BASE, "월세액만판정": "미달"}})["mktCash"]
    assert bs.CASH_SHORT not in page(월세액만판정="미달", 시세판정="미달")     # 이미 미달이면 덧붙이지 않는다


def test_both_verdicts_and_deposit_multiple():
    m = {**BASE, "보증금포함판정": "미달", "보증금포함필요월세": 310.0, "인수보증금": 460_000_000.0, "보증금배수": 62.84}
    rec = bs.rent_record({"_시세": m})
    assert (rec["mktV"], rec["mktBid"], rec["mktDep"]) == ("미달", "충족", "인수보증금 4.6억 (낙찰가의 62.8배)")
    rows = dict(bs.rent_section({"_시세": m}))
    assert "미달" in rows["보증금 포함 판정"] and "310.0만원" in rows["보증금 포함 판정"]
    assert "충족" in rows["낙찰가만 판정"] and "넣지 않은 값" in rows["낙찰가만 판정"]
    assert "173배" in bs.deposit_text({**m, "보증금배수": 173.23})
    assert bs.deposit_text(BASE) == "인수보증금 없음"


def test_hold_reasons_are_written():
    for reason, word in (("공매", "확인된 것이 아니어서"), ("보증금 모름", "0원으로 보면 안"), ("명세서 미확인", "아직 확인하지 못해")):
        rows = dict(bs.rent_section({"_시세": {**BASE, "보증금포함판정": "판정 보류", "보류사유": reason, "보증금포함필요월세": None}}))
        assert "판정 보류" in rows["보증금 포함 판정"] and word in rows["보증금 포함 판정"] and "없음" != rows["인수보증금"]


def test_near_and_basement():
    html = page(경계="Y", 보증금포함경계="Y")
    assert "충족 · 경계" in html and "5% 이내" in html and "경계" not in page()
    assert bs.BASEMENT_NOTE in dict(bs.rent_section({"_시세": BASE, "지하여부": "Y"}))["주의"] and bs.BASEMENT_NOTE not in page()


def test_detached_house_is_reference_only():
    rec = bs.rent_record({"_시세": {**BASE, "유형": "단독다가구", "월세액만판정": "미달"}})
    assert rec["mktV"] == "참고" and not rec["mktCash"]
    html = page(유형="단독다가구")
    assert "참고" in html and "<strong class=\"\">충족" not in html


def test_year_not_used_is_said():
    html = page(건축연도반영="연도 모름", 건축연도=float("nan"))
    assert "건축연도를 몰라" in html and "±10년" not in html
    assert "5건이 안 돼" in page(건축연도반영="거래 부족")
    assert bs.rent_record({"_시세": {**BASE, "건축연도반영": "연도 모름"}})["mktYear"] == "연도 미반영"


def test_missing_match():
    for m in (None, {"유형": "아파트", "시세판정": "매칭불가"}, {**BASE, "표본건수": 0}):
        assert bs.rent_section({"_시세": m}) is None and bs.rent_record({"_시세": m}) == {"mkt": None}
    assert "금액을 적지 않습니다" in page(시세월세=float("nan"), 표본건수=2)
    assert bs.load_rent_match("1999-01-01") == ({}, "")


def test_falls_back_to_last_result_and_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(bs, "OUT_DIR", tmp_path)
    monkeypatch.setattr(bs.rent_market, "STATUS_PATH", tmp_path / "rent_status.json")
    old = bs.pd.DataFrame([{**BASE, "출처": "경매", "물건관리번호": "a-1"}])
    old.to_csv(tmp_path / "rent_match_2026-12-21.csv", index=False, encoding="utf-8-sig")
    market, day = bs.load_rent_match("2026-12-22")
    assert day == "2026-12-21" and "2026-12-21 에 계산한 값" in bs.rent_note("2026-12-22", day)
    row = {"출처": "경매", "물건관리번호": "a-1", "필요월세": 650_000, "인수보증금": 0}
    assert bs.rent_match_of(row, market)["시세월세"] == 70
    assert bs.rent_match_of({**row, "필요월세": 520_000}, market) is None       # 유찰돼 최저가가 바뀐 물건
    assert bs.rent_match_of({**row, "인수보증금": 30_000_000}, market) is None
    assert bs.rent_note("2026-12-22", "2026-12-22") == ""
    (tmp_path / "rent_status.json").write_text('{"날짜": "2026-12-22", "유지": true, "사유": "받음 9/336 (3%)"}', encoding="utf-8")
    assert "받음 9/336" in bs.rent_note("2026-12-22", "2026-12-22")             # 같은 날 다시 돌다 실패한 경우


def test_alert_text():
    import rent_alert
    status = {"날짜": "2026-12-22", "사유": "받음 9/336 (3%)"}
    assert rent_alert.build_alert("2026-12-22", "success", status) is None
    assert "받음 9/336" in rent_alert.build_alert("2026-12-22", "failure", status)
    assert "단계 결과 failure" in rent_alert.build_alert("2026-12-23", "failure", status)     # 어제 사유를 오늘 것처럼 쓰지 않는다


def test_workflow_ends_red_but_still_deploys():
    text = (pathlib.Path(bs.__file__).parent / ".github/workflows/onbid-daily.yml").read_text(encoding="utf-8")
    red = text.index("steps.status.outputs.failed != ''")
    status = text.index("- name: 수집 상태 기록")
    assert "RENT_OUTCOME: ${{ steps.rent.outcome }}" in text[status:] and status < text.index("- name: 결과 커밋")
    assert text.index("upload-pages-artifact") < text.index("- name: 실패 알림") < red < text.index("  deploy:")
    assert "needs.collect.outputs.site_ready == 'true'" in text[text.index("  deploy:"):]
