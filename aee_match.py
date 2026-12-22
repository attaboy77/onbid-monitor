"""
감정평가요항표에서 이 물건 부분만 고르기
========================================

요항표는 사건 단위라 한 사건에 여러 물건의 설명이 섞여 있다. 고양지원 2025타경62467 은
기호4~7 파주 농지 / 기호8,9,10 일산 장항동 / 기호1~3 파주 공장이 함께 온다.
기호 번호는 물건번호와 맞지 않으므로 본문의 주소·호수로 고른다. pick() 이 하는 일:

    1. 표(같은 표가 두 번 오면 각각)와 줄 앞 표시('-기호8,9 :' '[기호8]' '[본건#1-6]' '일련번호 (1)')로 묶는다.
       표시가 없는 글은 그 표의 모든 기호에 걸리는 공통 글로 본다.
    2. '위치' 항목의 주소를 물건 주소와 견준다: 동 2 · 구 1 · 같은 시 0 · 다른 시 -1.
       묶음마다 주소가 다르면 가장 잘 맞는 것만 남긴다. 동·구가 맞는 묶음이 없으면 호수가 적힌 묶음만 남긴다.
       주소가 하나뿐이면 고를 것이 없다. 옆 동네 역 이름으로 적는 감정서가 있어(북가좌동 물건에 '은평구 증산역')
       동·구가 달라도 숨기지 않고, 아예 다른 시이고 호수도 안 나올 때만 숨긴다.
    3. 남은 기호 중 우리 호수가 적힌 기호가 있으면 그것만 남긴다. 다른 건물의 같은 호수가 겹치면
       (62467 의 기호8·9 는 둘 다 2층 216호) 이용상태가 물건 용도와 같은 쪽을 고른다.
    4. 호수로 가릴 수 없으면 기호 표시가 붙은 채로 모두 둔다.
"""

import re

LOCATION_ITEMS = {"00083001", "00083002"}
USE_ITEM = "00083006"
LAND_USE_ITEM = "00083011"      # '제11호나목' 같은 법 조문이 있어 호수를 찾지 않는다

_LETTERS = "가나다라마바사아자차카타파하"
_NUM = rf"[\"'“”(\[]*(?:\d{{1,3}}(?![\d층필면개동년월]|호)|[{_LETTERS}](?![가-힣]))[\"'“”)\]]*"
_LABEL = rf"(?:기호|일련번호|본건\s*#)\s*(?P<nums>{_NUM}(?:\s*(?:[,.·~\-]+|및|과|와)\s*{_NUM})*)"
LABEL_RE = re.compile(_LABEL)
LABEL_START_RE = re.compile(rf"[\s\-–*·○]*(?:\d+\)\s*)?[\[<(]?\s*(?:본건\s*)?{_LABEL}")
# 기호 묶음이 끝나고 공통 글이 시작되는 줄
COMMON_START_RE = re.compile(r"\s*(?:\d+\)|※|\*|[\-–]?\s*(?:본건|대상물건|임대관계))")

_HO_RE = re.compile(r"(?<![\d\-])(\d+(?:-\d+)?(?:[,·~][^\d,·~]{0,8}\d+(?:-\d+)?)*)호(?!선)")
_HO_LETTER_RE = re.compile(rf"(?:층|동|제)([{_LETTERS}])호")


def label_numbers(text):
    """글에 나온 기호 번호 집합. '4~7' → {4,5,6,7}, '(가),(나)' → {1,2}."""
    found = set()
    for m in LABEL_RE.finditer(text):
        prev, end = None, 0
        nums = m.group("nums")
        for t in re.finditer(rf"\d+|[{_LETTERS}]", nums):
            n = int(t.group()) if t.group().isdigit() else _LETTERS.index(t.group()) + 1
            if prev is not None and re.search(r"[~\-]", nums[end:t.start()]) and prev < n:
                found.update(range(prev, n))
            found.add(n)
            prev, end = n, t.end()
    return found


def split_segments(text):
    """글 → [(기호 집합 또는 None(공통), 글)]. 한 줄에 여러 기호가 있으면 나누지 않고 모두에 건다."""
    segments = []
    for line in text.split("\n"):
        if LABEL_START_RE.match(line):
            segments.append([label_numbers(line), [line]])
        elif not segments or (segments[-1][0] is not None and COMMON_START_RE.match(line)):
            segments.append([None, [line]])
        else:
            segments[-1][1].append(line)
    return [(labels, "\n".join(lines)) for labels, lines in segments]


def ho_numbers(text):
    """글에 적힌 호수. '제114,115호' → {114,115}, '101~103호' → {101,102,103}, '2층가호' → {가}."""
    flat = re.sub(r"\s+", "", text)
    found = set(_HO_LETTER_RE.findall(flat))
    for m in _HO_RE.finditer(flat):
        prev, end = None, 0
        for t in re.finditer(r"\d+(?:-\d+)?", m.group(1)):
            value = t.group().lstrip("0") or "0"
            if prev and "~" in m.group(1)[end:t.start()] and prev.isdigit() and value.isdigit():
                if 0 < int(value) - int(prev) < 200:
                    found.update(str(n) for n in range(int(prev), int(value)))
            found.add(value)
            prev, end = value, t.end()
    return found


def row_ho(row):
    """물건명의 호수. 괄호 안은 보지 않는다. '102-107호' 처럼 묶인 호는 양 끝도 넣는다."""
    found = ho_numbers(re.sub(r"\([^()]*\)", " ", str(row.get("물건명") or "")))
    for value in list(found):
        a, _, b = value.partition("-")
        if len(a) >= 3 and len(b) >= 3:
            found |= {a, b}
    return found


def _city(text):
    if "서울" in text:
        return "서울"
    m = (re.search(r"([가-힣]{2})(?:특별자치시|특별시|광역시)", text)
         or re.search(r"(?:^|\s)([가-힣]{2,3})시(?=\s|$)", text)
         or re.search(r"(?:^|\s)([가-힣]{2,3})군(?=\s|$)", text))
    return m.group(1) if m else None


def _place(text):
    return {"시": _city(text),
            "구": set(re.findall(r"(?:^|\s)([가-힣]{1,4}구)(?=\s|$)", text)),
            "동": set(re.findall(r"(?:^|\s)([가-힣]+\d*(?:동|읍|면|리|가))(?=\s|$)", text))}


def location_of(text):
    """'본건은 경기도 파주시 광탄면 용미리 소재 …' → 주소. 주소가 없으면 None."""
    head = re.split(r"소재|위치|[\"'‘’“”「『]", text, maxsplit=1)[0][:80]
    place = _place(head)
    return place if place["시"] or place["구"] or place["동"] else None


def row_place(row):
    return _place(" ".join(str(row.get(k) or "") for k in ("시도", "시군구", "읍면동")))


def location_level(place, ours):
    if place["시"] and ours["시"] and place["시"] != ours["시"]:
        return -1
    if place["동"] & ours["동"]:
        return 2
    return 1 if place["구"] & ours["구"] else 0


def _tables(items):
    """[(항목, 글)] → {(표, 몇 번째): [(순서, 항목, [(기호, 글)])]}."""
    tables, seen = {}, {}
    for n, (it, body) in enumerate(items):
        table, code = str(it.get("표")), str(it.get("항목"))
        nth = seen.get((table, code), 0)
        seen[(table, code)] = nth + 1
        tables.setdefault((table, nth), []).append((n, code, split_segments(body)))
    return tables


def pick(items, row):
    """[(항목, 글)] 에서 이 물건 부분만. (남은 [(항목, 글)], 상태) — 상태는 'all'(그대로)·'picked'·'none'."""
    ours, our_ho = row_place(row), row_ho(row)
    use = str(row.get("용도") or "").strip()
    tables = _tables(items)

    # 후보 = (표, 기호). 기호 표시가 없는 표는 기호 None 하나.
    groups = {}
    for key, entries in tables.items():
        symbols = set().union(*(labels for _, _, segs in entries for labels, _ in segs if labels))
        for symbol in symbols or {None}:
            segs = [(n, code, i, labels, text) for n, code, parts in entries
                    for i, (labels, text) in enumerate(parts) if labels is None or symbol in labels]
            place = next((p for _, code, _, _, text in segs if code in LOCATION_ITEMS
                          and (p := location_of(text))), None)
            ho_segs = [s for s in segs if s[1] != LAND_USE_ITEM and our_ho & ho_numbers(s[4])]
            groups[(key, symbol)] = {
                "level": location_level(place, ours) if place else None,
                "place": place and (place["시"], frozenset(place["구"]), frozenset(place["동"])),
                "ho": bool(ho_segs),
                # 공통 글에 적힌 호수는 어느 기호의 것인지 알려 주지 않는다
                "own_ho": frozenset((s[0], s[2]) for s in ho_segs if s[3]),
                "use": bool(use) and any(s[1] == USE_ITEM and s[3] and use in s[4] for s in segs),
            }

    # 2. 주소
    places = {g["place"] for g in groups.values() if g["place"]}
    if places:
        best = max(g["level"] for g in groups.values() if g["place"])
        if len(places) > 1 and best >= 1:
            keep = {k for k, g in groups.items() if g["level"] == best or (g["level"] is None and g["ho"])}
        elif len(places) > 1 or best < 0:
            keep = {k for k, g in groups.items() if g["ho"]}
        else:
            keep = set(groups)
    else:
        keep = set(groups)
    if not keep:
        return [], "none"

    # 3. 호수 (표 안에서). 같은 호수가 서로 다른 글에 있으면 용도로 가른다.
    for table in tables:
        hit = {k for k in keep if k[0] == table and groups[k]["own_ho"]}
        if not hit:
            continue
        if len({groups[k]["own_ho"] for k in hit}) > 1:
            hit = {k for k in hit if groups[k]["use"]} or hit
        keep = {k for k in keep if k[0] != table} | hit

    out, changed = {}, False
    for key, entries in tables.items():
        symbols = {s for k, s in keep if k == key}
        for n, _, parts in entries:
            kept = [text for labels, text in parts if symbols and (labels is None or labels & symbols)]
            if len(kept) == len(parts):
                out[n] = items[n]
                continue
            changed = True
            body = "\n".join(kept).strip()
            if body:
                out[n] = (items[n][0], body)
    return [out[n] for n in sorted(out)], "picked" if changed else "all"
