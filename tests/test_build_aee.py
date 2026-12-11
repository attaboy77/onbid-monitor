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
        item("00082003", "00083001", 1, "위치 글\n둘째 줄"),
        item("00082003", "00083003", 2, "교통 글"),
        item("00082003", "00083015", 3, "구조 글"),
        item("00082003", "00083006", 4, "이용 글"),
        item("00082003", "00083017", 5, "설비 글"),
        item("00082003", "00083011", 8, "토지이용 글"),
        item("00082003", "00083014", 9, "공부 글"),
        item("00082003", "00083026", 10, "임대관계 미상"),
    ])
    assert "같은 사건의 감정평가요항표입니다." in html
    # 늘 보이는 다섯 항목이 이 순서로 앞에, 나머지는 원래 순번대로 뒤에
    order = ["위치 글", "교통 글", "이용 글", "공부 글", "임대관계 미상", "구조 글", "설비 글", "토지이용 글"]
    assert [html.index(t) for t in order] == sorted(html.index(t) for t in order)
    for title in ("위치 및 주위환경", "교통상황", "이용상태", "공부와의 차이"):
        assert f'<dt class="pin">{title}</dt>' in html
    assert '<dt class="pin">기타참고사항</dt>' in html          # 괄호 부분은 화면에서 뗀다
    assert "임대관례" not in html
    for title in ("건물의 구조", "설비내역", "토지이용계획 및 제한상태"):
        assert f'<dt class="fo">{title}</dt>' in html
    assert "위치 글<br>둘째 줄" in html
    assert 'data-n="3"' in html


def test_empty_items_dropped():
    html = section([
        item("00082003", "00083001", 1, "위치 글"),
        item("00082003", "00083014", 9, "--."),
        item("00082003", "00083026", 10, "해당없음"),
        item("00082003", "00083013", 6, "-"),
    ])
    assert "공부와의 차이" not in html and "기타참고사항" not in html and "제시목록" not in html
    assert "aee-tg" not in html                                   # 접을 항목이 없으면 버튼도 없다
    assert section([item("00082003", "00083014", 9, "--.")]) is None   # 보여 줄 게 없으면 칸도 없다


def test_tables_grouped_with_headings():
    html = section([item("00082001", "00083001", 1, "토지 위치"), item("00082003", "00083001", 1, "건물 위치")])
    assert html.index("토지감정요항표") < html.index("구분건물감정평가요항표")


def test_no_section_without_items():
    assert section([]) is None
    build_site.CACHES["aee"] = {}
    assert build_site.aee_section(ROW) is None
