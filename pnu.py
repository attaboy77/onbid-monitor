"""
PNU(필지고유번호 19자리) 바꾸기
===============================

    PNU[0:5] 시군구 · [5:10] 법정동 · [10] 필지구분 · [11:15] 본번 · [15:19] 부번

필지구분 자리는 출처마다 체계가 다르다 (모두 실제 호출로 확인).
    체계                    일반(대지)  산   블록
    온비드 ltnoPnu              0       1    2
    법원경매 (make_pnu)         1       2    -
    토지이음 luLandDet          1       2    -
    건축물대장 API platGbCd     0       1    2

건축물대장 API 는 2026-12-21 에 이 저장소의 물건으로 확인했다.
    경매 '강북구 수유동 733 하이시티' (PNU 11300 10300 1 0733 0000)
        platGbCd=0 → '수유동 733번지 수유역 하이 시티' 1건,  1·2 → 0건
    같은 동을 번지 없이 platGbCd=1 로 부르면 '수유동 산7-1번지' 처럼 산 지번만, 2 는 '블록' 만 온다.
    공매 '강북구 수유동 279-76 미소지음' (PNU …0 0279 0076): 0 그대로 → 미소지음 1건.
활용가이드(OpenAPI활용가이드_건축HUB_건축물대장_1.0) 요청 명세도 '0:대지 1:산 2:블록' 이다.

법원이 주는 시군구 코드는 일부 구가 표준과 다르다 (덕양 41471 → 41281, 강북 11300 → 11305 …).
토지이음도 건축물대장 API 도 표준 코드가 아니면 조회 결과가 0건이다 (11300 으로 부르면 하이시티가 안 나온다).
앞 10자리가 표준에 없으면 '시도 시군구 읍면동' 이름으로 표준 코드를 찾는다.
"""

from pathlib import Path

from onbid_telegram import is_court, is_missing

# 온비드 → 토지이음. 0 을 그대로 보내면 토지이음이 'Code:4017 토지대장 연계-검색이 안되는 필지' 를 띄운다.
ONBID_TO_EUM_LAND_TYPE = {"0": "1", "1": "2"}
# 토지이음(=법원경매) → 건축물대장 API platGbCd
EUM_TO_BLDG_LAND_TYPE = {"1": "0", "2": "1"}

# 법정동코드 (행정표준코드관리시스템 전체자료 중 현존).
BJD_CODES_PATH = Path(__file__).resolve().parent / "data" / "bjd_codes.tsv"
_BJD = {}


def _text(v):
    return "" if is_missing(v) else str(v).strip()


def bjd_codes():
    """({코드: 이름}, {이름: 코드}). 파일이 없으면 빈 표 (그때는 코드 교정 없이 원래 PNU 를 쓴다)."""
    if not _BJD:
        by_code = {}
        if BJD_CODES_PATH.exists():
            for line in BJD_CODES_PATH.read_text(encoding="utf-8").splitlines():
                code, _, name = line.partition("\t")
                if code.isdigit() and len(code) == 10:
                    by_code[code] = name
        _BJD["code"] = by_code
        _BJD["name"] = {n: c for c, n in by_code.items()}
    return _BJD["code"], _BJD["name"]


def eum_pnu(row):
    """표준 법정동코드 + 토지이음 필지구분(1=일반, 2=산)으로 맞춘 19자리 PNU. 만들 수 없으면 ''."""
    pnu = "".join(c for c in _text(row.get("PNU")) if c.isdigit())
    if len(pnu) != 19:
        return ""
    if row.get("출처") == "공매":
        kind = ONBID_TO_EUM_LAND_TYPE.get(pnu[10])
        if kind is None:
            return ""
        pnu = pnu[:10] + kind + pnu[11:]
    elif not is_court(row):
        return ""              # 출처를 모르면 필지구분을 어느 쪽으로 읽을지 모른다. 틀린 필지로 보내지 않는다
    by_code, by_name = bjd_codes()
    if by_code and pnu[:10] not in by_code:
        name = " ".join(_text(row.get(c)) for c in ("시도", "시군구", "읍면동") if _text(row.get(c)))
        code = by_name.get(name)
        if not code:
            return ""          # 표준 코드를 못 찾으면 틀린 필지로 보내지 않는다
        pnu = code + pnu[10:]
    return pnu


def bldg_lot(row):
    """건축물대장 API 요청 파라미터 (sigunguCd, bjdongCd, platGbCd, bun, ji). 만들 수 없으면 None.

    eum_pnu 를 거쳐 출처별 필지구분을 한 체계(토지이음)로 모은 뒤 건축물대장 체계로 바꾼다.
    블록 지번(온비드 2)은 본번·부번이 없어 조회하지 않는다.
    """
    pnu = eum_pnu(row)
    if not pnu:
        return None
    plat = EUM_TO_BLDG_LAND_TYPE.get(pnu[10])
    if plat is None:
        return None
    return pnu[:5], pnu[5:10], plat, pnu[11:15], pnu[15:19]
