"""상세 페이지 감정평가현황(build_site.aee_section): 출력 직전 가림, 늘 보이는 칸, 칸 생략."""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import build_site  # noqa: E402

ROW = {"법원": "고양지원", "사건번호": "2024타경1"}


def item(table, code, seq, text):
    return {"표": table, "항목": code, "순번": seq, "제목": "", "글": text}


def section(items):
    build_site.CACHES["aee"] = {"고양지원|2024타경1": {"fetched": "2026-12-11", "used": "2026-12-11", "items": items}}
    try:
        return build_site.aee_section(ROW)
    finally:
        build_site.CACHES["aee"] = {}


def test_masks_again_before_output():
    # 저장본이 오염돼 이름이 남아 있어도 페이지에는 나가지 않는다 (지어낸 이름)
    html = section([item("00082003", "00083026", 1, '-등기사항전부증명서상 소유자는 ""홍길동""임.')])
    assert "홍길동" not in html and "○○○" in html


def test_order_titles_pins_and_note():
    html = section([
        item("00082003", "00083014", 9, "공부와 다름"),
        item("00082003", "00083001", 1, "위치 글\n둘째 줄"),
        item("00082003", "00083026", 10, "임대관계 미상"),
        item("00082003", "00083003", 2, "교통 글"),
    ])
    assert "같은 사건의 감정평가요항표입니다." in html
    titles = ["위치 및 주위환경", "교통상황", "공부와의 차이", "기타참고사항(임대관례 및 기타)"]
    assert [html.index(t) for t in titles] == sorted(html.index(t) for t in titles)   # 순번 순서
    assert '<dt class="pin">공부와의 차이' in html and '<dt class="pin">기타참고사항' in html
    assert '<dt class="fo">위치 및 주위환경' in html
    assert "위치 글<br>둘째 줄" in html
    assert 'data-n="2"' in html


def test_tables_grouped_with_headings():
    html = section([item("00082001", "00083001", 1, "토지 위치"), item("00082003", "00083001", 1, "건물 위치")])
    assert html.index("토지감정요항표") < html.index("구분건물감정평가요항표")


def test_no_section_without_items():
    assert section([]) is None
    build_site.CACHES["aee"] = {}
    assert build_site.aee_section(ROW) is None
