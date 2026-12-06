"""
저장된 법원경매 데이터의 자유 기재란을 name_guard.mask_names_output 으로 다시 가린다.
    - data/court_*_YYYY-MM-DD.csv 의 물건비고·건물현황
    - data/court_detail_cache.json 의 spec 자유 기재란(최선순위·인수권리·지상권·비고)
가림 규칙이 바뀌었을 때 한 번 돌린다. 바뀐 칸만 바뀌도록 CSV 서식(따옴표·줄바꿈)은 그대로 둔다.
로그에는 파일별 바뀐 칸 수만 찍는다.

    python tools/remask_court_data.py
"""
import csv
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import court_rights  # noqa: E402
from name_guard import COURT_NAME_RE, FREE_TEXT_COLUMNS, mask_names_output  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass


def remask_csv(path):
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig")
    bom = raw.startswith(b"\xef\xbb\xbf")
    newline = "\r\n" if "\r\n" in text.split("\n", 1)[0] + "\n" else "\n"
    rows = list(csv.reader(io.StringIO(text, newline="")))
    if not rows:
        return 0
    cols = [i for i, c in enumerate(rows[0]) if c in FREE_TEXT_COLUMNS]
    changed = 0
    for row in rows[1:]:
        for i in cols:
            if i < len(row):
                masked = mask_names_output(row[i])
                if masked != row[i]:
                    row[i] = masked
                    changed += 1
    if changed:
        out = io.StringIO(newline="")
        csv.writer(out, lineterminator=newline).writerows(rows)
        path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + out.getvalue().encode("utf-8"))
    return changed


def remask_cache(path):
    cache = json.loads(path.read_text(encoding="utf-8"))
    changed = 0
    for entry in cache.values():
        spec = entry.get("spec") if isinstance(entry, dict) else None
        if not isinstance(spec, dict):
            continue
        for k in court_rights.SPEC_TEXT_KEYS:
            v = spec.get(k)
            if isinstance(v, str) and (m := mask_names_output(v)) != v:
                spec[k] = m
                changed += 1
    if changed:
        path.write_text(court_rights.detail_cache_text(cache), encoding="utf-8")
    return changed


def main():
    total = 0
    for path in sorted((ROOT / "data").glob("court_*.csv")):
        if COURT_NAME_RE.fullmatch(path.name):
            n = remask_csv(path)
            total += n
            if n:
                print(f"{path.name}: {n}칸")
    n = remask_cache(court_rights.DETAIL_CACHE_PATH)
    total += n
    print(f"{court_rights.DETAIL_CACHE_PATH.name}: {n}칸")
    print(f"합계 {total}칸")


if __name__ == "__main__":
    main()
