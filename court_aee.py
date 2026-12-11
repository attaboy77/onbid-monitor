"""
법원경매 감정평가요항표 캐시
============================

물건 상세 응답(pgj15B/selectAuctnCsSrchRslt.on)의 aeeWevlMnpntLst 를 data/court_aee_cache.json 에 쌓는다.
따로 부르지 않는다. CourtClient.detail() 이 상세를 받을 때마다 client.aee 가 있으면 여기에 담고,
court_collect.fill_details / court_rights.main 이 끝에서 save() 로 쓴다.

사건 단위
---------
    요항표는 사건 단위다. 같은 사건의 물건 1·2번(물건명이 다른 것) 응답이 완전히 같았고 (2026-12-11, 2개 사건),
    항목에도 물건번호 없이 법원코드·사건번호만 있다. 그래서 키는 '법원|사건번호' 다 (사진 캐시와 같은 단위).
    한 사건에 토지·건물·공장 요항표가 함께 오거나 같은 표가 두 번(감정 대상 둘) 오기도 해서 항목 수는 6~28개다.

저장 형식
---------
    {"고양지원|2024타경5253": {"fetched": "2026-12-11", "used": "2026-12-11",
        "items": [{"표": "00082003", "항목": "00083001", "순번": 1, "제목": "위치 및 주위환경", "글": "…"}, …]}}
    표·항목은 코드 그대로 두고, 제목은 아래 표로 바꿔 함께 둔다 (표 이름은 TABLE_NAMES 로 바꾼다).
    글은 HTML 이스케이프를 풀고(두 번 이스케이프된 칸이 있다) name_guard.mask_names_output 으로 이름을 가린 뒤 저장한다.
    원문은 저장하지 않는다. 쓰기 전에 validate() 로 다시 보고 걸리면 파일을 쓰지 않는다.
    응답에 요항표가 없으면(2008-08-18 이전 감정 등) items 가 [] 인 항목을 남겨 다시 받지 않는다.

코드표
------
    법원경매 화면은 공통코드(/pgj/scframe/lib/sccd/list.on, PGJ-AEE_WEVL_MNPNT_TBLT_DVS_CD·AEE_WEVL_MNPNT_ITM_CD)로
    코드를 이름으로 바꾼다. 2026-12-11 에 받은 표를 그대로 박아 둔다 (매번 받지 않는다).
    표에 없는 코드가 오면 제목을 코드 그대로 두고 경고만 남긴다.
"""

import html
import json
import re
from pathlib import Path

from name_guard import find_names_output, mask_names_output, report

AEE_CACHE_PATH = Path(__file__).parent / "data" / "court_aee_cache.json"
KEEP_DAYS = 60      # 목록에서 빠진 사건을 지우기까지 (상세 캐시와 같다)

TABLE_NAMES = {
    "00082001": "토지감정요항표",
    "00082002": "건물감정평가요항표",
    "00082003": "구분건물감정평가요항표",
    "00082004": "공장감정평가요항표",
    "00082005": "자동차감정평가요항표",
    "00082006": "임야감정평가요항표",
    "00082007": "어업권감정평가요항표",
}
ITEM_NAMES = {
    "00083001": "위치 및 주위환경",
    "00083002": "위치 및 부근의 상황",
    "00083003": "교통상황",
    "00083004": "인접 도로상태",
    "00083005": "인접 도로상태등",
    "00083006": "이용상태",
    "00083007": "이용상태 및 장래성",
    "00083008": "형태 및 이용상태",
    "00083009": "토지의 형상 및 이용상태",
    "00083010": "토지의 상황",
    "00083011": "토지이용계획 및 제한상태",
    "00083012": "도시계획 및 기타공법상의 제한사항",
    "00083013": "제시목록 외의 물건",
    "00083014": "공부와의 차이",
    "00083015": "건물의 구조",
    "00083016": "건물의 구조 및 현상",
    "00083017": "설비내역",
    "00083018": "부합물 및 종물",
    "00083019": "기계/기구의 현상",
    "00083020": "공작물의 현상",
    "00083021": "년식 및 주행거리",
    "00083022": "색상",
    "00083023": "관리상태",
    "00083024": "사용연료",
    "00083025": "유효검사기간",
    "00083026": "기타참고사항(임대관례 및 기타)",
    "00083027": "기타참고사항",
    "00083028": "기타(옵션등)",
    "00083029": "입지조건",
    "00083030": "임지사항",
    "00083031": "임목상황",
    "00083032": "사업체의 개요",
    "00083033": "어종 및 어기",
    "00083034": "어장의 시설현황",
    "00083035": "어획고 및 동변천상황과 판로",
    "00083036": "경영상황",
}

CASE_KEY_RE = re.compile(r"[가-힣 ]{2,40}\|\d{4}[가-힣]{1,4}\d+")
CODE_RE = re.compile(r"\d{8}")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
ITEM_KEYS = {"표", "항목", "순번", "제목", "글"}


def case_key(court_name, case_no):
    """'법원|사건번호'. 상세 캐시 키(court_rights.item_key)에서 물건번호를 뺀 것."""
    return f"{str(court_name).strip()}|{str(case_no).strip()}"


def clean_text(value):
    """본문 → 이스케이프를 풀고 이름을 가린 글. 줄바꿈은 둔다 (화면이 <br> 로 바꾼다)."""
    text = str(value or "")
    for _ in range(2):          # '&amp;quot;' 처럼 두 번 이스케이프된 칸이 있다
        text = html.unescape(text)
    text = re.sub(r"[ \t　]+", " ", text)
    text = "\n".join(line.strip() for line in text.replace("\r", "").split("\n")).strip()
    return mask_names_output(text)


def entry_from_detail(detail, today):
    """상세 응답(dma_result) → 캐시 항목. 표에 없는 코드가 있으면 (항목, 모르는 코드 목록)."""
    items, unknown = [], []
    for row in detail.get("aeeWevlMnpntLst") or []:
        table = str(row.get("aeeWevlMnpntTbltDvsCd") or "")
        code = str(row.get("aeeWevlMnpntItmCd") or "")
        if table not in TABLE_NAMES:
            unknown.append(table)
        if code not in ITEM_NAMES:
            unknown.append(code)
        try:
            seq = int(row.get("aeeWevlMnpntDtlSeq"))
        except (TypeError, ValueError):
            seq = None
        items.append({"표": table, "항목": code, "순번": seq, "제목": ITEM_NAMES.get(code, code),
                      "글": clean_text(row.get("aeeWevlMnpntCtt"))})
    return {"fetched": today, "used": today, "items": items}, unknown


def remember(store, court_name, case_no, detail, today):
    """CourtClient.detail 이 부른다. store(dict)에 사건 항목을 넣거나 바꾼다."""
    entry, unknown = entry_from_detail(detail, today)
    if unknown:
        print(f"    ! 감정평가요항표 코드표에 없는 코드 {sorted(set(unknown))} ({case_no})")
    store[case_key(court_name, case_no)] = entry


def load():
    try:
        return json.loads(AEE_CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def validate(cache):
    """정해진 키·형식만 담고, 글에 이름 의심 문자열이 없는지. 값은 돌려주지 않는다."""
    problems = []
    if not isinstance(cache, dict):
        return ["최상위가 객체가 아님"]
    for n, (key, entry) in enumerate(cache.items()):
        where = f"항목 {n}"
        if not CASE_KEY_RE.fullmatch(str(key)) or find_names_output(key):
            problems.append(f"{where}: 키 형식이 다름")
        if not isinstance(entry, dict) or set(entry) - {"fetched", "used", "items"}:
            problems.append(f"{where}: 허용되지 않은 키")
            continue
        for k in ("fetched", "used"):
            if not DATE_RE.fullmatch(str(entry.get(k, ""))):
                problems.append(f"{where}: {k} 형식이 다름")
        items = entry.get("items")
        if not isinstance(items, list):
            problems.append(f"{where}: items 가 목록이 아님")
            continue
        for m, it in enumerate(items):
            at = f"{where} 요항 {m}"
            if not isinstance(it, dict) or set(it) - ITEM_KEYS:
                problems.append(f"{at}: 허용되지 않은 키")
                continue
            if not CODE_RE.fullmatch(str(it.get("표", ""))) or not CODE_RE.fullmatch(str(it.get("항목", ""))):
                problems.append(f"{at}: 코드 형식이 다름")
            if it.get("순번") is not None and not isinstance(it["순번"], int):
                problems.append(f"{at}: 순번이 숫자가 아님")
            if it.get("제목") not in (ITEM_NAMES.get(it.get("항목")), it.get("항목")):
                problems.append(f"{at}: 제목이 코드표와 다름")
            text = it.get("글")
            if not isinstance(text, str):
                problems.append(f"{at}: 글이 아님")
            elif find_names_output(text):
                problems.append(f"{at}: 이름 의심 문자열 ({len(find_names_output(text))}개)")
    return problems


def cache_text(cache):
    return json.dumps(cache, ensure_ascii=False, indent=1, sort_keys=True)


def save(cache):
    """검사를 통과하면 쓴다. 걸리면 쓰지 않고 문제 목록을 돌려준다 (그날 받은 요항표는 버려진다)."""
    problems = validate(json.loads(cache_text(cache)))
    if problems:
        report([f"{AEE_CACHE_PATH.name} {p}" for p in problems])
        print(f"  ! {AEE_CACHE_PATH.name} 에 허용되지 않은 값이 있어 저장하지 않았습니다.")
        return problems
    AEE_CACHE_PATH.write_text(cache_text(cache), encoding="utf-8")
    return []
