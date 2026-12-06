"""사진 고르기·가공 시험 (photos.py). 네트워크를 쓰지 않는다.

    python -m pytest tests/test_photos.py
"""
import base64
import io
import json
import pathlib
import sys

from PIL import Image

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import photos  # noqa: E402


def pic(kind, seq, fmt="GIF", size=(700, 525)):
    img = Image.new("RGB", size, (seq * 20 % 255, 80, 120))
    if fmt == "GIF":
        img = img.convert("P")
    buf = io.BytesIO()
    img.save(buf, fmt)
    return {"cortAuctnPicDvsCd": kind, "cortAuctnPicSeq": str(seq), "picFile": base64.b64encode(buf.getvalue()).decode()}


def kinds(pics):
    return [(p["cortAuctnPicDvsCd"], int(p["cortAuctnPicSeq"])) for p in pics]


def test_priority_and_caps():
    # 순서를 섞어 넣어도 분류 우선순위·순번 순으로 고른다
    pics = [pic("000241", s, "JPEG") for s in (3, 1, 2)] + [pic("000247", 31)] + \
           [pic("000245", s) for s in (19, 13, 14, 15, 16, 17, 18)] + [pic("000244", s) for s in (12, 11)]
    got = kinds(photos.pick_court_photos(pics))
    # 000244 (지적도·위치도가 섞임)는 우선순위가 아니라 남는 자리만
    assert got == [("000245", 13), ("000245", 14), ("000245", 15), ("000245", 16), ("000245", 17),
                   ("000241", 1), ("000241", 2), ("000244", 11)]


def test_others_fill_only_left_slots():
    pics = [pic("000245", 1), pic("000241", 2), pic("000241", 3), pic("000241", 4),
            pic("000247", 5), pic("000243", 6)]
    got = kinds(photos.pick_court_photos(pics))
    # 000241 은 2장까지만, 남는 자리는 그 외 분류(코드 순)로
    assert got == [("000245", 1), ("000241", 2), ("000241", 3), ("000243", 6), ("000247", 5)]


def test_thumbnail_falls_back_by_kind():
    # 000245 가 없으면 000241 첫 장이 맨 앞(=썸네일). 000244 는 000241 보다 뒤
    got = kinds(photos.pick_court_photos([pic("000244", 1), pic("000241", 2, "JPEG"), pic("000247", 3)]))
    assert got == [("000241", 2), ("000244", 1), ("000247", 3)]
    # 000245·000241 이 둘 다 없을 때만 나머지(코드 순)
    got = kinds(photos.pick_court_photos([pic("000247", 1), pic("000244", 2)]))
    assert got[0] == ("000244", 2)


def test_saved_files_are_small_webp(tmp_path, monkeypatch):
    monkeypatch.setattr(photos, "PHOTO_DIR", tmp_path)
    pics = [pic("000245", 1), pic("000245", 2, "GIF", (525, 700)), pic("000241", 3, "JPEG")]
    assert photos.save_court_photos("B000210", "2025타경1", {"csPicLst": pics}) == 3
    d = photos.court_dir("B000210", "2025타경1")
    for f in sorted(d.glob("0*.webp")):
        im = Image.open(f)
        assert im.format == "WEBP" and max(im.size) == photos.FULL_PX
    thumb = Image.open(d / "thumb.webp")
    assert thumb.format == "WEBP" and thumb.size == (photos.THUMB_PX, photos.THUMB_H)
    assert not list(d.glob("*.jpg"))                     # 원본·JPEG 는 남지 않는다
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    assert meta["kinds"] == ["000245", "000245", "000241"] and meta["scope"] == "case"
    # 이미 받은 사건은 다시 받지 않는다
    assert photos.save_court_photos("B000210", "2025타경1", {"csPicLst": pics}) is None


def test_thumbnail_is_4_3_center_crop():
    # 세로·납작·4:3 모두 160x120 으로. 상세용 480px 은 원본 비율 그대로
    for size in [(525, 700), (700, 311), (700, 525), (160, 120)]:
        img = Image.new("RGB", size)
        assert photos._thumb(img).size == (160, 120), size
    assert photos._resize(Image.new("RGB", (525, 700)), photos.FULL_PX).size == (360, 480)
    # 가운데를 남긴다: 세로 사진의 가운데 띠만 흰색이면 썸네일은 전부 흰색
    img = Image.new("RGB", (300, 700), (0, 0, 0))
    img.paste((255, 255, 255), (0, 232, 300, 468))       # 가운데 225px(=300*3/4) 보다 조금 넓은 띠
    t = photos._thumb(img)
    assert min(t.convert("L").getdata()) > 200


def test_thumbnail_never_upscales():
    # 원본이 썸네일보다 작으면 4:3 으로 자르기만 한다
    assert photos._thumb(Image.new("RGB", (100, 200))).size == (100, 75)
    assert photos._thumb(Image.new("RGB", (120, 40))).size == (53, 40)
