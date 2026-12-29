"""텔레그램 물건명 링크가 웹페이지의 그 물건 상세 페이지를 가리키는지 (onbid_telegram ↔ build_site)."""
import re
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build_site  # noqa: E402
import onbid_telegram as tg  # noqa: E402

STAMP = "2026-12-29"
# 메시지의 물건 하나: 상세 페이지 링크 … 지도 링크 … (경매면) <code>사건 일련번호</code>
LINK_RE = re.compile(r'^\d+\. \[(공매|경매)\] <a href="([^"]*)">')


def rows(kind, numbers, rent, **extra):
    """지어낸 물건들. rent: 순위 값의 시작 (작을수록 위)."""
    out = []
    for i, no in enumerate(numbers):
        address = f"서울특별시 금천구 시흥동 {no} 제1층 제{i + 101}호"
        out.append({
            "물건명": address, "시군구": "금천구", "읍면동": "시흥동", "PNU": "", "감정가": 300_000_000,
            "최저매각가": 100_000_000, "유찰횟수": 1, "평수": 10.0, "전유평수": 10.0, "층": 1, "지하여부": "",
            "필요월세": 500_000, "평당필요월세": rent + i, "1층환산 평당필요월세": rent + i,
            "인수위험": "", "경고": "", "신규": "", "면적확인": "",
            **({"법원": "가나지원", "사건번호": f"2026타경{no}", "물건번호": 1, "권리확인": "명세서",
                "물건관리번호": f"가나지원 2026타경{no}-1"} if kind == "court" else
               {"물건관리번호": f"2026-{no}-001", "온비드링크": f"https://www.onbid.co.kr/{no}"}),
            **{k: v[i] for k, v in extra.items()},
        })
    return pd.DataFrame(out)


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    # 상가에는 같은 번호가 두 번 나오고(200), 앞의 것은 인수위험이라 TOP 에 안 든다.
    # 주택에는 상가와 같은 번호(100·300)가 있고, 상가의 100 도 인수위험이라 TOP 에 안 든다.
    # 그래서 TOP 만 보고 id 를 매기거나 상가·주택이 used 를 따로 쓰면 다른 물건의 페이지로 간다.
    risk = "선순위임차인 인수"
    frames = {
        "court_commercial": rows("court", [100, 200, 200, 210], 10, 인수위험=[risk, risk, "", ""]),
        "onbid_commercial_detail": rows("onbid", [300, 310], 5),
        "court_residential": rows("court", [100, 220], 10),
        "onbid_residential_detail": rows("onbid", [300, 320], 30),
    }
    for name, df in frames.items():
        df.to_csv(tmp_path / f"{name}_{STAMP}.csv", index=False, encoding="utf-8-sig")
    monkeypatch.setattr(tg, "OUT_DIR", tmp_path)
    monkeypatch.setattr(build_site, "OUT_DIR", tmp_path)
    monkeypatch.setattr(build_site, "photo_set", lambda row: None)
    return tmp_path


def message_items():
    """메시지에 실린 물건: [(출처, 상세 링크, 물건 블록 전체)]."""
    blocks = re.split(r"\n(?=\d+\. \[)", tg.build_message(STAMP))[1:]
    return [(*LINK_RE.match(b).groups(), b) for b in blocks]


def test_links_point_to_built_pages_of_the_same_item(data_dir):
    _, details = build_site.build_data(STAMP)
    pages = {pid: row for pid, _, row in details}
    assert len(pages) == len(details) == 10
    items = message_items()
    assert len(items) == 8                                      # 인수위험 2건만 빠진다
    linked = []
    for source, url, block in items:
        assert url.startswith("https://attaboy77.github.io/onbid-monitor/items/") and url.endswith(".html")
        pid = url.rsplit("/", 1)[1].removesuffix(".html")
        assert pid in pages, url
        row = pages[pid]
        assert row["출처"] == source and not row["_위험"], url    # 인수위험이라 빠진 쪽 페이지가 아니다
        assert tg.map_link(row) in block, url                    # 지도 링크도 그대로, 같은 물건의 것
        if source == "경매":
            assert f"<code>{tg.court_case(row)[2]}</code>" in block, url
        linked.append(pid)
    assert len(set(linked)) == len(linked)
    assert sum(pid.endswith("-2") for pid in linked) == 3        # 상가 200 뒤엣것, 주택 100·300


def test_original_site_link_kept_for_web_page(data_dir):
    """item_link 는 웹페이지의 '원본↗' 이 계속 쓴다."""
    _, details = build_site.build_data(STAMP)
    links = {r["출처"]: tg.item_link(r) for _, _, r in details}
    assert links["경매"] == tg.COURT_CASE_SEARCH_URL and links["공매"].startswith("https://www.onbid.co.kr/")
