"""
사람 이름 유출 검사
===================

법원경매 데이터에는 임차인·소유자 실명이 섞여 들어올 수 있다.
    - 목록의 물건비고: '주택임차권자 홍길동', '임차인 홍길동의 …' 처럼 자유 기재
    - 매각물건명세서·현황조사서 (court_rights.py 가 읽는다)

그래서 두 겹으로 막는다.
    1) court_collect.py 는 물건비고·건물현황을, court_rights.py 는 명세서 자유 기재란을 저장하기 전에
       mask_names_output() 로 이름을 '○○○' 로 가린다 (build_site.py 도 페이지에 쓰기 직전 같은 함수를 건다).
       court_rights.py 는 판정 컬럼과 캐시를 쓰기 전에 court_rights.validate_*() 로 검사하고,
       걸리면 아무것도 쓰지 않고 실패한다.
    2) 이 스크립트를 커밋 직전에 돌려 디스크에 남은 그날 court CSV 전체와 권리분석 캐시,
       물건 상세 캐시(명세서 자유 기재란을 가린 원문이 들어 있다), 감정평가요항표 캐시(court_aee),
       건축물대장 캐시(bldg_register)를 다시 본다.
       이름처럼 보이는 문자열이 있거나 1)에서 권리분석이 막혔으면 exit 1 로 실행을 실패시켜
       커밋·배포를 막는다.

'이름처럼 보이는 문자열'
------------------------
    사람을 가리키는 말(임차인·임차권자·소유자·채무자·신고인 …) 바로 뒤에 오는 한글 덩어리 중
    조사를 뗀 2~4글자가 흔한 성씨로 시작하는 것. 회사·기관명(주택도시보증공사)처럼 긴 덩어리,
    '변경'·'조사' 같은 일반 낱말은 뺀다. 형식이 정해진 판정 컬럼·캐시는 court_rights 쪽에서
    허용 목록으로 더 엄격하게 본다.

로그(GitHub Actions 로그는 공개 저장소면 누구나 본다)에는 위치와 글자 수만 남기고 값은 찍지 않는다.

실행
----
    python name_guard.py               가장 최근 날짜의 court CSV + 캐시 두 개
    python name_guard.py 2026-11-05    특정 날짜
"""

import json
import os
import re
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

OUT_DIR = Path(__file__).parent / "data"
CACHE_PATH = OUT_DIR / "court_rights_cache.json"
COURT_NAME_RE = re.compile(r"court_(commercial|residential)_(\d{4}-\d{2}-\d{2})\.csv")

# 최초발견일 파일(data/*_first_seen.json)의 키로 허용하는 물건관리번호 형식.
#   경매 '서울중앙지방법원 2025타경103434-1' (법원 사건번호-물건번호) / 공매 '2021-02168-407'
# 법원 이름 자리는 '…법원'·'…지원' 으로 끝나는 공백 없는 한글만 받는다. 이 형식이 아니면 저장하지 않는다.
FIRST_SEEN_KEY_RE = re.compile(r"[가-힣]+(?:법원|지원) \d{4}타경\d+-\d+|\d{4}-\d+-\d+")
FIRST_SEEN_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

# court_rights.py 가 쓰기 전 검사에 걸리면 GITHUB_ENV 에 이 변수를 남긴다.
BLOCKED_ENV = "COURT_RIGHTS_NAME_GUARD"

MASK = "○○○"

ROLE_WORDS = (
    "임차권자", "임차인", "전차인", "소유자", "채무자", "점유자", "양수인", "승계인", "유치권자",
    "신고인", "신청인", "공유자", "상속인", "대리인", "명의자", "배우자", "성명", "이름",
)
# 흔한 성씨 (한 글자). 복성(남궁·황보·제갈·선우·독고)은 첫 글자가 이미 들어 있다.
SURNAMES = set(
    "김이박최정강조윤장임한오서신권황안송류유전홍고문양손배백허남심노하곽성차주우구민진나지엄채원천"
    "방공현함변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용예봉경사부봉빈감태계"
    "피두갈목형라독"
)
# 사람을 가리키는 말 뒤에 자주 오는 일반 낱말 (성씨 글자로 시작해도 이름이 아니다)
STOPWORDS = {
    "변경", "조사", "전입", "전액", "전부", "이외", "이며", "이고", "이나", "이상", "이하", "이후",
    "신고", "신청", "주장", "정보", "미상", "불명", "등", "한국", "서울", "경기", "주택", "공유", "공유자",
    "소유", "유치권", "우선", "기타", "가족", "본인", "명의", "현황", "점유", "주소", "주민", "임대",
    "임차", "임차인", "임차권", "임차권자", "채무자", "채권자", "소유자", "점유자", "겸", "겸소유자",
    "부부", "모두", "각각", "전원", "사망", "배당", "배당요구", "확정", "확정일자", "보증금", "대항력",
    "인수", "인도", "명도", "제출", "진술", "주식회사", "법인", "회사", "공사", "은행", "보험", "조합",
    "금융", "신탁", "대표", "대표이사", "측", "임", "이", "외", "들", "제", "소", "주", "유", "전",
    # 성씨 글자로 시작하는 권리분석 용어. 사람 말 앞뒤에 붙어 이름으로 잘못 가려졌던 것과 같은 꼴.
    # ('채무자겸소유자' → '○○○소유자', '채권양수인' → '○○○양수인', '인접호수 소유자' → '○○○ 소유자')
    # 앞 두 글자 비교에도 쓰이므로, 실제 이름 앞 두 글자와 겹칠 수 있는 낱말은 EXACT_TERMS 에 넣는다.
    "채무자겸", "채권", "인접", "인접호수", "인접토지", "인접건물", "인접호실", "이웃", "이웃호수",
    "선순위", "최선순위", "공동", "구분", "소액", "기존", "공실", "표시", "부분", "방문", "연락",
    "권리", "권리신고", "지분", "전세권", "전세권자", "전유부분", "공용부분", "성명불상", "성명미상",
    # 2026-12-06 점검에서 더 찾은 것 (세 글자 이상이라 사실상 전체 일치로만 걸린다)
    "차순위", "전차인", "전대인", "전대차", "전소유자", "지상권", "지상권자", "법정지상권", "강제경매",
    "임의경매", "유치권자", "예고등기", "지방세", "임금채권", "배우자", "유익비", "양수인", "양도인",
    "피상속인", "주거지",
    # 2026-12-11 공매 유의사항 '명도책임은 매수인 부담이며' 가 '매수인 ○○○' 로 가려졌다.
    # '부담' 은 앞 두 글자 비교로 활용형(부담임·부담한다·부담하여야 …)까지 막는다. '부' 로 시작하는 일반 낱말도 같이 둔다.
    "부담", "부담이며", "부담임", "부담한다", "부담으로",
    "부대", "부속", "부지", "부착", "부합", "부동산", "부근", "부재", "부족", "부과", "부당", "부적격",
    "부기", "부채",
    # 같은 공매 문구의 '공부열람을 통해 정확한 점유관계' 가 '○○○ 점유관계' 로 가려졌다 (사람 말 앞 이름 규칙).
    "정확", "정확한",
}
# 덩어리 전체가 이 낱말일 때만 이름이 아니라고 본다 (앞 두 글자 비교에는 쓰지 않는다).
# '진정' 은 '진정소유자' 의 용어지만 '진정훈' 같은 이름의 앞 두 글자이기도 하다.
# '주거' 는 '주의(주거점유자)' 에서 ○○○ 로 가려졌다 (2026-12-06). 두 글자 용어는 이름 앞 두 글자와 겹칠 수 있어 여기에 둔다.
EXACT_TERMS = {"진정", "전유", "방실", "공용", "주거", "경매", "공매", "국세", "하자", "남편", "모친", "부친",
               "위반", "소멸", "기재", "피고", "원고", "정정"}


def is_common_word(name, run=None, extra=frozenset()):
    """이름 후보가 일반 낱말인지. STOPWORDS(+extra) 는 전체·앞 두 글자, EXACT_TERMS 는 전체만 본다.
    '역' 으로 끝나는 말(사당역·정발산역)은 지하철역 이름으로 본다. 감정평가요항표 교통상황 칸에서
    '사당역(지하철 2호선 및 4호선)이' 가 이름으로 가려졌다 (2026-12-11). '역' 으로 끝나는 이름은 드물다."""
    stops = STOPWORDS | extra
    return (name in stops or name[:2] in stops or name in EXACT_TERMS or name.endswith("역")
            or (run is not None and (run in stops or run in EXACT_TERMS)))
# 이름 뒤에 붙는 조사 (긴 것부터 뗀다)
PARTICLES = sorted(
    ["으로부터", "로부터", "에게서", "에게", "께서", "으로", "이며", "이고", "이나", "와의", "과의",
     "에", "의", "은", "는", "이", "가", "을", "를", "와", "과", "로", "도", "외", "씨", "님", "등"],
    key=len, reverse=True,
)
MAX_RUN = 6     # 사람 말 뒤 한글 덩어리가 이보다 길면 회사·기관명으로 본다

# 전체를 앞보기로 감싸 겹쳐 찾는다. '채무자겸소유자 홍길동' 에서 '채무자'+'겸소유자'(일반 낱말)로
# 한 번 끝나 버리면 그 안의 '소유자'+'홍길동' 을 놓치기 때문이다.
NAME_CONTEXT_RE = re.compile(
    r"(?=(" + "|".join(sorted(ROLE_WORDS, key=len, reverse=True)) + r")"
    r"(\s*[:：]?\s*\(?\s*)([가-힣]+))"
)
# 사람 말과 이름 사이에 조사·따옴표·대시가 끼는 꼴. 위 규칙과 따로 돌린다 (하나로 합치면
# '임차인이순자' 에서 '이' 를 조사로 먹어 '순자' 만 보게 된다).
#   '소유자는 ""홍길동""임'  '소유자는 홍길동임'  '임차권자 ""홍길동""'  '소유자-홍길동'
# 조사 뒤에는 구분 문자가 하나 이상 와야 한다 ('소유자는홍길동' 처럼 붙여 쓴 꼴은 보지 않는다).
# 조사는 은/는 만 받는다. 이/가 뒤에는 동사가 와서 '점유자가 사용했던', '신고인이 지정되는' 이
# 이름으로 가려졌다 (2026-12-11 기존 캐시 비교).
_QUOTES = "\"'“”‘’「」『』"
NAME_CONTEXT_SEP_RE = re.compile(
    r"(?=(" + "|".join(sorted(ROLE_WORDS, key=len, reverse=True)) + r")"
    r"((?:[은는])?[\s:：\-–—(（\[" + _QUOTES + r"]+)([가-힣]+))"
)


def _strip_particle(run):
    for p in PARTICLES:
        if len(run) > len(p) and run.endswith(p):
            return run[: -len(p)]
    return run


def _name_spans(text):
    """이름으로 보이는 부분의 (시작, 끝) 목록."""
    spans = []
    matches = list(NAME_CONTEXT_RE.finditer(text)) + list(NAME_CONTEXT_SEP_RE.finditer(text))
    for m in matches:
        run = m.group(3)
        if len(run) > MAX_RUN:
            continue
        name = _strip_particle(run)
        if not 2 <= len(name) <= 4 or name[0] not in SURNAMES:
            continue
        if is_common_word(name, run):
            continue
        spans.append((m.start(3), m.start(3) + len(name)))
        if run == name:
            spans += _list_followers(text, m.start(3) + len(name))
    return sorted(set(spans))


# 사람 말 뒤 이름에 쉼표로 이어지는 이름 묶음. '신청채권자는 홍길동, 김철수의 채권' 의 '김철수'.
# 사람 말 바로 뒤 이름(위 규칙들)을 찾았을 때만 그 끝에서부터 따라간다. 조사가 붙은 이름에서 묶음이 끝난다.
LIST_NEXT_RE = re.compile(r"\s*[,，、]\s*([가-힣]+)")


def _list_followers(text, end, extra=frozenset()):
    spans = []
    while (m := LIST_NEXT_RE.match(text, end)):
        run = m.group(1)
        name = _strip_particle(run)
        if (len(run) > MAX_RUN or not 2 <= len(name) <= 4 or name[0] not in SURNAMES
                or is_common_word(name, run, extra)):
            break
        spans.append((m.start(1), m.start(1) + len(name)))
        if run != name:
            break
        end = m.start(1) + len(name)
    return spans


def find_names(text):
    """이름처럼 보이는 문자열 개수와 각 글자 수. 값 자체는 돌려주지 않는다."""
    if not isinstance(text, str):
        return []
    return [end - start for start, end in _name_spans(text)]


def mask_names(text):
    """이름처럼 보이는 부분을 '○○○' 로 바꾼다. '임차인 홍길동의' → '임차인 ○○○의'."""
    if not isinstance(text, str):
        return text
    for start, end in reversed(_name_spans(text)):
        text = text[:start] + MASK + text[end:]
    return text


# 이름이 사람 말 '앞'에 오는 경우. 명세서 비고·인수되는 권리 같은 자유 기재란에 자주 나온다.
#   '홍길동(임차인)', '홍길동의 임차권', '홍길동 소유지분', '홍길동 점유'
# 자유 기재란 원문을 저장할 때만 쓴다 (CSV 전체 검사에 넣으면 오탐으로 커밋이 막힐 수 있다).
BEFORE_ROLE_RE = re.compile(
    r"(?<![가-힣])([가-힣]{2,6})(?=\s*(?:\(\s*|의\s*|은\s*|는\s*|이\s*|가\s*)?"
    r"(?:" + "|".join(sorted(ROLE_WORDS, key=len, reverse=True)) + r"|소유|점유|임차|전입|명의|외\s*\d+\s*명))"
)


def _name_spans_before(text):
    spans = []
    for m in BEFORE_ROLE_RE.finditer(text):
        name = _strip_particle(m.group(1))
        if not 2 <= len(name) <= 4 or name[0] not in SURNAMES:
            continue
        if is_common_word(name):
            continue
        spans.append((m.start(1), m.start(1) + len(name)))
    return spans


def find_names_strict(text):
    """find_names + 사람 말 앞의 이름. 자유 기재란을 저장하는 캐시 검사용."""
    if not isinstance(text, str):
        return []
    return [end - start for start, end in _name_spans(text) + _name_spans_before(text)]


def mask_names_strict(text):
    """mask_names 에 더해 '홍길동(임차인)'·'홍길동 소유' 처럼 사람 말 앞의 이름도 가린다."""
    if not isinstance(text, str):
        return text
    text = mask_names(text)
    for start, end in reversed(_name_spans_before(text)):
        text = text[:start] + MASK + text[end:]
    return text


# ---------------------------------------------------------------------------
# 자유 기재란 마스킹 (저장 직전·출력 직전·커밋 전 검사가 모두 이것 하나를 쓴다)
# ---------------------------------------------------------------------------
# mask_names_strict 의 '사람 말 앞뒤' 규칙에 더해, 그 규칙이 놓친 꼴을 잡는다. 지나치게 가려지는 쪽을 택한다.
#   court_collect.py  물건비고·건물현황 저장 직전
#   court_rights.py   명세서 자유 기재란(최선순위·인수권리·지상권·비고) 캐시 저장 직전
#   build_site.py     페이지에 쓰기 직전
#   이 스크립트       커밋 전 검사 (find_names_output: 가렸을 때 글이 바뀌면 이름이 남은 것)

# 성씨 글자로 시작하지만 이름이 아닌 일반 낱말 ('위반내용 :', '사유로 인하여 지분비율' 등)
OUTPUT_STOPWORDS = STOPWORDS | {
    "위반내용", "내용", "사항", "참고사항", "특기사항", "비고", "참고", "주의", "기타", "용도", "구조",
    "면적", "상호", "명칭", "인하여", "의하여", "대하여", "관하여", "위하여", "공유자", "공유", "대지",
}
_OUT_ROLE = r"(?:신청채권자|채권자|가처분권자|가압류권자|근저당권자|전세권자|권리자|신고자|매수인|양도인|양수인)"
OUT_ROLE_RE = re.compile(_OUT_ROLE + r"\s*(?:은|는|:|：)?\s*\(?\s*([가-힣]{2,4})(?=\s*(?:[,)·/]|및|외|$|\s))")
OUTPUT_NAME_RES = (
    # '홍길동(상호)이 …' : 이름 바로 뒤 괄호 + 이/가
    re.compile(r"(?<![가-힣])([가-힣]{3})(?=\s*\([^()]{1,30}\)\s*[이가](?![가-힣]))"),
    # '신청채권자는 홍길동,' '신청채권자(홍길동)' '가처분권자 홍길동'  (쉼표로 이어진 이름도 가린다)
    OUT_ROLE_RE,
    # '홍길동 지분: 가압류'
    re.compile(r"(?<![가-힣])([가-힣]{2,4})(?=\s*지분)"),
    # '- 홍길동: 주택임차권의 …' : 줄·항목 머리의 '이름:'
    re.compile(r"(?:^|[\n/·]|-)\s*([가-힣]{2,4})(?=\s*[:：])"),
    # '-홍길동이 공사대금 …의 채권에 대한 유치권신고'
    re.compile(r"(?<![가-힣])([가-힣]{3})(?=[이가]\s[^\n]{0,80}?유치권)"),
)

# 등기 권리에 딸려 나오는 이름. 명세서 '최선순위 설정' 란의 '압류(홍길동에 대하여)' 처럼 사람 말이 앞뒤에 없어
# 위 규칙들이 놓친다. 날짜와 권리 이름은 건드리지 않는다.
_RIGHT = (r"(?:가?압류|가처분|근?저당권?(?:설정)?|전세권(?:설정)?|(?:주택|상가건물)?임차권(?:등기)?|가등기"
          r"|(?:강제|임의)?경매(?:개시결정)?|개시결정)")
_ABOUT = r"\s*에\s*(?:대하여|대해|대한|관하여|관한)"
# '압류(…)' 의 괄호 안. 쉼표·및·와/과로 이어진 칸마다 본다: '홍길동에 대하여' '홍길동' '홍길동, 김철수에 대하여' '홍길동 외 2명'
RIGHT_PAREN_RE = re.compile(_RIGHT + r"\s*[(（\[]([^()（）\[\]]{1,120})")
PAREN_NAME_RE = re.compile(r"(?:^|[,，、·/]|및|[와과]\s)\s*([가-힣]{2,4}?)"
                           r"(?=" + _ABOUT + r"|\s*(?:$|[,，、·/]|및|외\s*\d)|[와과]\s)")
RIGHT_NAME_RES = (
    # '압류 홍길동에 대하여'
    re.compile(_RIGHT + r"\s+([가-힣]{2,4})(?=" + _ABOUT + r")"),
    # '홍길동에 대하여 압류' '홍길동에 대하여 2024.1.15. 압류'
    re.compile(r"(?<![가-힣])([가-힣]{2,4})(?=" + _ABOUT + r"[\s\d.\-년월일자]*" + _RIGHT + r")"),
)
# 위 자리에 오는, 성씨 글자로 시작하는 일반 낱말. 앞 두 글자가 아니라 전체가 같을 때만 이름이 아니라고 본다
# (앞 두 글자로 보면 '이용'·'정리' 로 시작하는 이름을 놓친다).
RIGHT_TERMS = OUTPUT_STOPWORDS | EXACT_TERMS | {
    "공유부분", "공유지분", "공동담보", "공장저당", "공장재단", "전체", "전세금", "임대료", "임차료", "임금", "지료",
    "배당금", "공탁금", "공사대금", "유체동산", "목적물", "목적", "여부", "유무", "이용", "계약", "정리", "정비",
    "설립", "지원", "부속건물", "부합물", "기계기구", "경계벽", "도로", "추가", "이전", "이전등기",
    "조세", "조세채권", "주민세", "고용보험",
    # 압류권자로 적히는 구청 (성씨 글자로 시작하는 것)
    "강남구", "강동구", "강북구", "강서구", "구로구", "금천구", "노원구", "도봉구", "마포구", "서초구", "성동구",
    "성북구", "송파구", "양천구", "용산구", "은평구", "고양시",
}


def _right_name_spans(text):
    spans = [m.span(1) for rx in RIGHT_NAME_RES for m in rx.finditer(text)]
    for box in RIGHT_PAREN_RE.finditer(text):
        spans += [(box.start(1) + m.start(1), box.start(1) + m.end(1)) for m in PAREN_NAME_RE.finditer(box.group(1))]
    return sorted({(a, b) for a, b in spans if text[a] in SURNAMES and text[a:b] not in RIGHT_TERMS})


def mask_names_output(text):
    """자유 기재란의 이름처럼 보이는 부분을 '○○○' 로 바꾼다.
    mask_names_strict + 위 규칙들 (OUTPUT_NAME_RES, RIGHT_NAME_RES). 글이 아니면 그대로 돌려준다.
    실명 목록을 코드에 두지 않는다 (공개 저장소). 노출됐던 문장은 tests/test_name_guard_leaks.py 로 본다."""
    if not isinstance(text, str) or not text:
        return text
    text = mask_names_strict(text)
    for rx in OUTPUT_NAME_RES:
        spans = []
        for m in rx.finditer(text):
            name = m.group(1)
            if (name[0] in SURNAMES and not is_common_word(name, extra=OUTPUT_STOPWORDS)
                    and not name.endswith("하여")):
                spans.append(m.span(1))
                # 머리 이름에 조사가 붙어 있으면 묶음이 아니다 ('매수인 부담이며, 현장답사 및')
                if rx is OUT_ROLE_RE and _strip_particle(name) == name:
                    spans += _list_followers(text, m.end(1), OUTPUT_STOPWORDS)
        for a, b in reversed(sorted(set(spans))):
            text = text[:a] + MASK + text[b:]
    for a, b in reversed(_right_name_spans(text)):
        text = text[:a] + MASK + text[b:]
    return text


def find_names_output(text):
    """mask_names_output 이 더 가릴 것이 남아 있는지. 남은 곳마다 1 을 담은 목록 (값은 돌려주지 않는다)."""
    if not isinstance(text, str) or not text:
        return []
    masked = mask_names_output(text)
    if masked == text:
        return []
    return [1] * max(1, masked.count(MASK) - text.count(MASK))


def has_hangul(text):
    return bool(re.search(r"[가-힣]", str(text)))


# ---------------------------------------------------------------------------
# 파일 검사
# ---------------------------------------------------------------------------

# 저장 직전에 mask_names_output 으로 가리는 자유 기재 컬럼. 커밋 전 검사도 같은 함수로 본다.
FREE_TEXT_COLUMNS = ("물건비고", "건물현황")


def scan_frame(df, label):
    """DataFrame 에서 이름처럼 보이는 문자열을 찾는다. [(위치, 글자수)].
    - 자유 기재 컬럼(FREE_TEXT_COLUMNS): mask_names_output 이 더 가릴 것이 남아 있으면 걸린다.
    - 나머지 모든 글자 칸: '사람 말 뒤 이름' 규칙(find_names).
      (판정 문구 칸은 court_rights.validate_output 이 허용 목록으로 따로 본다.
       '선순위임차인 인수' 같은 정해진 문구에 자유 기재란 규칙을 걸면 날마다 오탐으로 막힌다.)"""
    hits = []
    for col in df.columns:
        finder = find_names_output if col in FREE_TEXT_COLUMNS else find_names
        # pandas 3 은 글자 컬럼이 object 가 아니라 str dtype 이라 dtype 으로 거르지 않고 값마다 본다.
        for idx, value in df[col].items():
            where = f"{label} 행 {idx} '{col}'"
            for n in finder(value):
                hits.append((where, n))
    return hits


def scan_files(stamp):
    """그날 court CSV 전체 + 권리분석 캐시. 문제 목록 (빈 목록이면 통과)."""
    import pandas as pd
    import court_rights

    problems = []
    for path in sorted(OUT_DIR.glob(f"court_*_{stamp}.csv")):
        if not COURT_NAME_RE.fullmatch(path.name):
            continue
        df = pd.read_csv(path, encoding="utf-8-sig", dtype=str, keep_default_na=False)
        problems += [f"{where}: 이름 의심 문자열 ({n}글자)" for where, n in scan_frame(df, path.name)]
        if "권리확인" in df.columns:
            problems += [f"{path.name} {p}" for p in court_rights.validate_output(df)]

    if CACHE_PATH.exists():
        try:
            cache = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        except ValueError:
            problems.append(f"{CACHE_PATH.name}: JSON 을 읽지 못함")
        else:
            problems += [f"{CACHE_PATH.name} {p}" for p in court_rights.validate_cache(cache)]

    detail_path = court_rights.DETAIL_CACHE_PATH
    if detail_path.exists():
        try:
            detail = json.loads(detail_path.read_text(encoding="utf-8"))
        except ValueError:
            problems.append(f"{detail_path.name}: JSON 을 읽지 못함")
        else:
            problems += [f"{detail_path.name} {p}" for p in court_rights.validate_detail_cache(detail)]

    import court_aee
    if court_aee.AEE_CACHE_PATH.exists():
        try:
            aee = json.loads(court_aee.AEE_CACHE_PATH.read_text(encoding="utf-8"))
        except ValueError:
            problems.append(f"{court_aee.AEE_CACHE_PATH.name}: JSON 을 읽지 못함")
        else:
            problems += [f"{court_aee.AEE_CACHE_PATH.name} {p}" for p in court_aee.validate(aee)]

    import court_sales
    if court_sales.CACHE_PATH.exists():
        try:
            sales = json.loads(court_sales.CACHE_PATH.read_text(encoding="utf-8"))
        except ValueError:
            problems.append(f"{court_sales.CACHE_PATH.name}: JSON 을 읽지 못함")
        else:
            problems += [f"{court_sales.CACHE_PATH.name} {p}" for p in court_sales.validate(sales)]

    import bldg_register
    if bldg_register.CACHE_PATH.exists():
        try:
            bldg = json.loads(bldg_register.CACHE_PATH.read_text(encoding="utf-8"))
        except ValueError:
            problems.append(f"{bldg_register.CACHE_PATH.name}: JSON 을 읽지 못함")
        else:
            problems += [f"{bldg_register.CACHE_PATH.name} {p}" for p in bldg_register.validate(bldg)]

    for path in sorted(OUT_DIR.glob("*_first_seen.json")):
        problems += [f"{path.name} {p}" for p in validate_first_seen(path)]
    return problems


def validate_first_seen(path):
    """최초발견일 파일: 키는 물건관리번호 형식, 값은 날짜 또는 null 이어야 한다. 키 자체는 로그에 남기지 않는다."""
    try:
        store = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return ["JSON 을 읽지 못함"]
    if not isinstance(store, dict):
        return ["형식 오류 (객체가 아님)"]
    bad_key = sum(not FIRST_SEEN_KEY_RE.fullmatch(str(k)) for k in store)
    bad_val = sum(v is not None and not FIRST_SEEN_DATE_RE.fullmatch(str(v)) for v in store.values())
    return ([f"물건관리번호 형식이 아닌 키 {bad_key}개"] if bad_key else []) + \
           ([f"날짜 형식이 아닌 값 {bad_val}개"] if bad_val else [])


def mark_blocked():
    """court_rights.py 가 쓰기 전 검사에 걸렸음을 뒤 단계(이 스크립트)에 알린다."""
    env_file = os.environ.get("GITHUB_ENV")
    if env_file:
        with open(env_file, "a", encoding="utf-8") as f:
            f.write(f"{BLOCKED_ENV}=blocked\n")


def report(problems):
    for p in problems[:50]:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print(f"::error::{p}", flush=True)
        else:
            print(f"! {p}", file=sys.stderr, flush=True)
    if len(problems) > 50:
        print(f"… 외 {len(problems) - 50}건", file=sys.stderr)


def main():
    stamps = [m.group(2) for p in OUT_DIR.glob("court_*.csv") if (m := COURT_NAME_RE.fullmatch(p.name))]
    stamp = sys.argv[1] if len(sys.argv) > 1 else (max(stamps) if stamps else None)

    problems = []
    if os.environ.get(BLOCKED_ENV) == "blocked":
        problems.append("court_rights.py 가 판정 결과에서 이름 의심 문자열을 찾아 저장을 막았습니다.")
    if stamp:
        problems += scan_files(stamp)

    if problems:
        report(problems)
        sys.exit(1)
    print(f"이름 검사 통과 (court CSV {stamp or '없음'} · {CACHE_PATH.name})")


if __name__ == "__main__":
    main()
