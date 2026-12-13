"""법원경매 수집이 실패했거나 오늘(한국 날짜) court CSV 가 없으면 텔레그램으로 따로 경고한다.

워크플로의 '1-2) 법원경매 수집' 단계는 continue-on-error 라서, 사이트가 막혀도(2026-12-13: 403)
실행 전체는 '성공'으로 끝나고 실패 알림(if: failure())도 나가지 않는다. 이 스크립트가 그 빈틈을 메운다.

    python court_alert.py              # 오늘 파일만 확인
    COURT_OUTCOME=failure python court_alert.py   # 워크플로가 수집 단계 결과를 넘긴다

경고를 보냈든 아니든 exit 0 (공매 쪽 단계는 계속 돌아야 한다).
"""

import html
import os

import kst
from onbid_telegram import OUT_DIR, SECTIONS, send, warn

HEADLINE = "⚠ 법원경매 수집 실패 — 오늘은 공매만"


def missing_sections(stamp):
    """오늘 court CSV 가 없는 구분의 이름 (예: ['상가', '주택'])."""
    return [title.split(" ", 1)[-1] for slug, title, _, _ in SECTIONS
            if not (OUT_DIR / f"court_{slug}_{stamp}.csv").exists()]


def build_alert(stamp, outcome, run_url=""):
    """보낼 경고문. 이상이 없으면 None. outcome 은 워크플로 steps.<id>.outcome (없으면 빈 문자열)."""
    missing = missing_sections(stamp)
    failed = outcome not in ("", "success")
    if not missing and not failed:
        return None

    if len(missing) == len(SECTIONS):
        head = HEADLINE
    elif missing:
        names = "·".join(missing)
        josa = "은" if (ord(names[-1]) - 0xAC00) % 28 else "는"   # 받침 있으면 '은' (주택은 / 상가는)
        head = f"⚠ 법원경매 수집 일부 실패 — 오늘 {names}{josa} 공매만"
    else:
        head = "⚠ 법원경매 수집 단계 실패 — court CSV 는 생겼지만 상세 수집 등이 끝나지 않았을 수 있음"

    lines = [f"<b>{html.escape(head)}</b>", f"날짜: {stamp}"]
    if outcome:
        lines.append(f"수집 단계 결과: {html.escape(outcome)}")
    if missing:
        lines.append(f"없는 파일: {', '.join(f'court_*_{stamp}.csv ({m})' for m in missing)}")
    if run_url:
        lines.append(html.escape(run_url))
    return "\n".join(lines)


def main():
    stamp = kst.today()
    outcome = (os.environ.get("COURT_OUTCOME") or "").strip()
    text = build_alert(stamp, outcome, os.environ.get("RUN_URL", ""))
    if text is None:
        print(f"법원경매 수집 정상: court CSV {stamp} 있음.")
        return

    warn(text.split("\n", 1)[0].replace("<b>", "").replace("</b>", ""))
    print(text)
    token = (os.environ.get("TELEGRAM_TOKEN") or "").strip()
    chat_id = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        warn("TELEGRAM_TOKEN / TELEGRAM_CHAT_ID 가 설정되지 않아 경매 수집 실패 경고를 보내지 못했습니다.")
        return
    try:
        send(token, chat_id, text)
    except Exception as exc:  # 경고 전송 실패로 나머지 단계를 막지 않는다
        warn(f"경매 수집 실패 경고 전송 실패: {str(exc).replace(token, '<TOKEN>')}")
        return
    print("텔레그램으로 경매 수집 실패 경고를 보냈습니다.")


if __name__ == "__main__":
    main()
