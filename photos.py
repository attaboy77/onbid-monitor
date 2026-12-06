"""
물건 사진 수집·가공·캐시
========================
사진은 저장소에 커밋하지 않는다 (git 이력에 남으면 지울 수 없다). PHOTO_DIR(photo_cache/, .gitignore)에 두고
GitHub Actions 캐시(actions/cache)로 실행 사이에 넘긴다. 워크플로가 실행 처음에 캐시를 되살리고
끝에 저장한다. 이미 받은 사건(디렉터리에 meta.json 이 있는 것)은 다시 받지 않는다.

출처
----
    경매  court_rights.CourtClient.detail 이 받는 pgj15B/selectAuctnCsSrchRslt.on 응답의
          csPicLst[].picFile (base64, 긴 변 700px). 확장자는 .jpg 지만 실제로는 GIF(256색)와 JPEG 가 섞여 있다
          (2026-12 표본: 000241 은 JPEG, 나머지 분류는 GIF). 추가 호출은 하지 않는다.
          사진은 사건 단위다 (항목에 사건번호만 있고 물건번호가 없다). 한 사건에 물건이 여럿이면
          다른 물건 사진이 섞여 있으므로 meta 의 scope 를 "case" 로 적는다.
          사건은 법원마다 번호가 겹칠 수 있어 키를 법원코드+사건번호로 잡는다.
    공매  onbid_detail.fetch_detail 응답의 potoUrlList[].urlAdr (외부 URL). BMP 가 섞여 있고
          3MB 가 넘는 것도 있어 받아서 같은 규격의 WebP 로 바꾼다. 물건 단위다.

가공
----
    긴 변 FULL_PX(480)px · WebP 품질 QUALITY(80) · 사건당 최대 MAX_PHOTOS(8)장
    WebP: 2026-12-06 시험 20사건 139장(480px)에서 JPEG q75 대비 8.4% 작다 (4.23MB / 4.61MB).
    원본 대부분이 GIF(256색)라 줄어드는 폭이 작다. 174사건 환산 약 37.7MB.
    경매는 분류코드 우선순위로 고른다 (COURT_PICK): 000245 최대 5장 → 000241 2장 → 그 외(000244·000247 등)는
    남는 자리만. 같은 분류 안에서는 순번 순. 공매는 응답 순서로 앞에서 8장.
    000244 는 전경이 아니라 지적도·위치도가 섞여 있어 우선순위에 넣지 않는다 (2026-12 썸네일 20건 확인).
    목록용 썸네일 thumb.webp: 고른 순서의 첫 장(= 000245 첫 장, 없으면 000241, 그다음 나머지)을
    가운데 기준으로 4:3 가로로 잘라 THUMB_PX x THUMB_H (160x120)px 로. 목록 칸 크기를 맞추려는 것이다.
    늘리지는 않는다 (원본이 더 작으면 4:3 으로 자르기만). 상세용 480px 사진은 원본 비율 그대로.
    480px 를 넘는 크기(원본 700px)는 어떤 경로로도 저장하지 않는다.
    원본 크기로는 저장하지 않는다. EXIF(촬영 위치 등)는 저장할 때 떨어진다.

디렉터리
--------
    photo_cache/court/<법원코드>_<사건번호>/01.webp … 08.webp, thumb.webp, meta.json
    photo_cache/onbid/<물건관리번호>/…

수집 단계에서 사진 처리가 실패해도 수집은 계속된다 (호출하는 쪽이 예외를 삼킨다).

실행
----
    python photos.py maintain        그날 목록에 있는 사건의 used 를 갱신하고 오래 안 쓴 사건을 지운 뒤 통계를 찍는다
    python photos.py stats           통계만
"""
import base64
import io
import json
import re
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageOps

PHOTO_DIR = Path(__file__).parent / "photo_cache"
MAX_PHOTOS = 8
FULL_PX = 480
THUMB_PX = 160
THUMB_H = 120                   # 썸네일은 4:3 가로로 고정 (가운데 잘라 채움)
QUALITY = 80                    # WebP
# 경매 사진 분류코드 우선순위: (분류코드, 최대 장수). 여기 없는 분류(000247 등)는 남는 자리만 채운다.
#   000245 외관·현관·내부 / 000241 주변·주소판 (000244 는 지적도·위치도가 섞여 우선순위에서 뺀다)
COURT_PICK = [("000245", 5), ("000241", 2)]
KEEP_DAYS = 60                  # 이 기간 동안 목록에 안 나온 사건은 지운다 (물건 상세 캐시와 같은 기준)
DOWNLOAD_TIMEOUT = 30
DOWNLOAD_MAX_BYTES = 20_000_000  # 공매 BMP 가 4MB 안팎. 이보다 크면 받지 않는다
KST = timezone(timedelta(hours=9))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

Image.MAX_IMAGE_PIXELS = 40_000_000     # 비정상적으로 큰 이미지(압축 폭탄) 방지


def today():
    return datetime.now(KST).strftime("%Y-%m-%d")


def _safe(part):
    return re.sub(r"[^0-9A-Za-z가-힣_-]", "", str(part))


def court_dir(court_code, case_no):
    return PHOTO_DIR / "court" / f"{_safe(court_code)}_{_safe(case_no)}"


def onbid_dir(cltr_mng_no):
    return PHOTO_DIR / "onbid" / _safe(cltr_mng_no)


def has_photos(path):
    return (path / "meta.json").exists()


def _resize(img, px):
    img = img.copy()
    img.thumbnail((px, px), Image.LANCZOS)    # 긴 변을 px 로. 작은 원본은 키우지 않는다
    return img


def _thumb(img):
    """가운데 기준 4:3 가로로 잘라 THUMB_PX x THUMB_H 로 줄인다. 원본이 그보다 작으면 자르기만 하고 키우지 않는다."""
    w, h = img.size
    if w * THUMB_H > h * THUMB_PX:          # 납작하다: 좌우를 자른다
        cw, ch = round(h * THUMB_PX / THUMB_H), h
    else:                                   # 세로이거나 4:3 보다 높다: 위아래를 자른다
        cw, ch = w, round(w * THUMB_H / THUMB_PX)
    left, top = (w - cw) // 2, (h - ch) // 2
    img = img.crop((left, top, left + cw, top + ch))
    if cw > THUMB_PX:
        img = img.resize((THUMB_PX, THUMB_H), Image.LANCZOS)
    return img


def _webp(img, path):
    img.save(path, "WEBP", quality=QUALITY, method=6)


def _open(data):
    """이미지 바이트 → RGB 이미지. 회전 정보(EXIF Orientation)는 반영하고 버린다."""
    img = Image.open(io.BytesIO(data))
    img.load()
    img = ImageOps.exif_transpose(img)
    if img.mode != "RGB":
        img = img.convert("RGB")
    return img


def _write(target, images, meta):
    """사진들을 임시 디렉터리에 쓴 뒤 한 번에 옮긴다. meta.json 이 있으면 '받은 사건' 이므로 반쯤 쓴 상태를 남기지 않는다."""
    tmp = target.with_name(target.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    for i, img in enumerate(images, 1):
        _webp(_resize(img, FULL_PX), tmp / f"{i:02d}.webp")
    if images:
        _webp(_thumb(images[0]), tmp / "thumb.webp")
    meta = dict(meta, count=len(images), fetched=today(), used=today())
    (tmp / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    shutil.rmtree(target, ignore_errors=True)
    tmp.rename(target)
    return len(images)


def _seq(p):
    s = str(p.get("cortAuctnPicSeq") or "")
    return int(s) if s.isdigit() else 0


def pick_court_photos(pics):
    """COURT_PICK 우선순위로 최대 MAX_PHOTOS 장을 고른다. 고른 순서가 화면 순서이고 첫 장이 썸네일이 된다."""
    pics = [p for p in pics if p.get("picFile")]
    by_kind = {}
    for p in sorted(pics, key=_seq):
        by_kind.setdefault(str(p.get("cortAuctnPicDvsCd") or ""), []).append(p)
    chosen = []
    for kind, cap in COURT_PICK:
        chosen += by_kind.get(kind, [])[:cap]
    named = {k for k, _ in COURT_PICK}
    rest = [p for k in sorted(by_kind) if k not in named for p in by_kind[k]]
    chosen += rest[:max(0, MAX_PHOTOS - len(chosen))]
    return chosen[:MAX_PHOTOS]


def save_court_photos(court_code, case_no, detail):
    """경매 물건 상세 응답(dma_result)에서 사진을 꺼내 저장한다. 이미 받은 사건이면 건너뛴다.

    받은 장수를 돌려준다 (건너뛰면 None). 사진이 0장인 사건도 meta 를 남겨 다시 보지 않는다.
    """
    target = court_dir(court_code, case_no)
    if has_photos(target) or not isinstance(detail, dict):
        return None
    pics = detail.get("csPicLst") or []
    images, kinds = [], []
    for p in pick_court_photos(pics):
        try:
            images.append(_open(base64.b64decode(p["picFile"].split(",", 1)[-1])))
            kinds.append(str(p.get("cortAuctnPicDvsCd") or ""))
        except Exception:
            continue        # 깨진 사진 한 장은 건너뛴다 (그 자리는 비운다)
    return _write(target, images, {
        "source": "court", "court": str(court_code), "case": str(case_no),
        "scope": "case",                    # 같은 사건의 다른 물건 사진이 섞일 수 있다
        "total": len(pics), "kinds": kinds,
    })


def _onbid_urls(item):
    lst = item.get("potoUrlList") or []
    if isinstance(lst, dict):
        lst = [lst]
    return [x.get("urlAdr") for x in lst if isinstance(x, dict) and x.get("urlAdr")]


def save_onbid_photos(cltr_mng_no, item, session=None):
    """공매 상세 응답의 사진 URL 을 받아 WebP 로 바꿔 저장한다. 이미 받은 물건이면 건너뛴다.

    한 장도 못 받았는데 URL 은 있었다면(일시 장애 추정) meta 를 남기지 않아 다음 실행에 다시 받는다.
    """
    import requests

    target = onbid_dir(cltr_mng_no)
    if has_photos(target) or not isinstance(item, dict):
        return None
    urls = _onbid_urls(item)
    s = session or requests
    images, failed = [], 0
    for url in urls:
        if len(images) >= MAX_PHOTOS:
            break
        try:
            r = s.get(url, timeout=DOWNLOAD_TIMEOUT, headers={"User-Agent": UA}, stream=True)
            r.raise_for_status()
            data = r.raw.read(DOWNLOAD_MAX_BYTES + 1, decode_content=True)
            if len(data) > DOWNLOAD_MAX_BYTES:
                failed += 1
                continue
            images.append(_open(data))
        except Exception:
            failed += 1
    if urls and not images:
        return 0
    return _write(target, images, {
        "source": "onbid", "item": str(cltr_mng_no), "scope": "item",
        "total": len(urls), "failed": failed,
    })


# ---------------------------------------------------------------------------
# 유지보수 (워크플로 마지막에)
# ---------------------------------------------------------------------------

def _current_dirs(stamp):
    """그날 CSV 에 나온 물건의 사진 디렉터리."""
    import pandas as pd

    from onbid_telegram import OUT_DIR

    dirs = set()
    codes = None
    for path in OUT_DIR.glob(f"court_*_{stamp}.csv"):
        df = pd.read_csv(path, dtype=str, encoding="utf-8-sig")
        if df.empty:
            continue
        if codes is None:
            codes = cached_court_codes()
        for court, case in zip(df.get("법원", []), df.get("사건번호", [])):
            code = codes.get(str(court).strip())
            if code:
                dirs.add(court_dir(code, case))
    for path in OUT_DIR.glob(f"onbid_*_detail_{stamp}.csv"):
        df = pd.read_csv(path, dtype=str, encoding="utf-8-sig")
        for mng in df.get("물건관리번호", []):
            dirs.add(onbid_dir(mng))
    return dirs


def cached_court_codes():
    """법원 이름 → 법원코드. CourtClient 가 접속할 때 남긴 court_codes.json 에서 읽는다 (접속하지 않는다).
    아직 없으면 {} — 부르는 쪽이 CourtClient 로 받는다."""
    path = PHOTO_DIR / "court_codes.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def remember_court_codes(codes):
    """CourtClient 가 받은 법원 이름→코드 표를 남겨 둔다 (maintain 이 접속 없이 쓰도록)."""
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    (PHOTO_DIR / "court_codes.json").write_text(json.dumps(codes, ensure_ascii=False), encoding="utf-8")


def all_dirs():
    return [p.parent for p in PHOTO_DIR.glob("*/*/meta.json")]


def maintain(stamp=None):
    stamp = stamp or today()
    now = today()
    cutoff = (datetime.now(KST) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    current = _current_dirs(stamp)
    touched = removed = 0
    for d in all_dirs():
        meta_path = d / "meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if d in current and meta.get("used") != now:
            meta["used"] = now
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
            touched += 1
        elif meta.get("used", "") < cutoff:
            shutil.rmtree(d, ignore_errors=True)
            removed += 1
    for tmp in PHOTO_DIR.glob("*/*.tmp"):
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"사진 캐시 정리: 오늘 목록 {len(current)}건 중 사진 있는 곳 {sum(1 for d in current if has_photos(d))}건 · "
          f"used 갱신 {touched} · {KEEP_DAYS}일 넘게 안 쓴 {removed}건 삭제")
    stats()


def stats():
    dirs = all_dirs()
    n_case = {"court": 0, "onbid": 0}
    n_photo = size = empty = 0
    for d in dirs:
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        n_case[meta.get("source", d.parent.name)] = n_case.get(meta.get("source", d.parent.name), 0) + 1
        n_photo += meta.get("count", 0)
        empty += meta.get("count", 0) == 0
        size += sum(f.stat().st_size for f in d.iterdir() if f.is_file())
    print(f"사진 캐시: 경매 {n_case['court']}사건 · 공매 {n_case['onbid']}물건 (사진 0장 {empty}) · "
          f"사진 {n_photo}장 · {size / 1024 / 1024:.1f}MB")


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    cmd = sys.argv[1] if len(sys.argv) > 1 else "stats"
    if cmd == "maintain":
        maintain(sys.argv[2] if len(sys.argv) > 2 else None)
    else:
        stats()
