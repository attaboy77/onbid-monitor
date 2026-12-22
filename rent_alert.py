"""전월세 실거래 수집이 실패했으면 텔레그램으로 따로 경고한다 (court_alert.py 와 같은 방식).

    RENT_OUTCOME=failure python rent_alert.py   # 워크플로가 '2-3)' 단계 결과를 넘긴다

경고를 보냈든 아니든 exit 0. 실행을 실패로 끝내는 것은 워크플로 맨 끝 단계가 한다.
"""

import html
import json
import os

import kst
from onbid_telegram import OUT_DIR, send, warn


def build_alert(stamp, outcome, status, run_url=""):
    """보낼 경고문. 이상이 없으면 None. outcome 은 steps.rent.outcome, status 는 data/rent_status.json."""
    if outcome in ("", "success"):
        return None
    reason = status.get("사유") if status.get("날짜") == stamp else ""
    lines = ["<b>⚠ 전월세 실거래 수집 실패 — 월세 시세는 지난 계산값 유지</b>", f"날짜: {stamp}",
             f"사유: {html.escape(reason or f'단계 결과 {outcome}')}"]
    if run_url:
        lines.append(html.escape(run_url))
    return "\n".join(lines)


def main():
    try:
        status = json.loads((OUT_DIR / "rent_status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        status = {}
    text = build_alert(kst.today(), (os.environ.get("RENT_OUTCOME") or "").strip(), status, os.environ.get("RUN_URL", ""))
    if text is None:
        print("전월세 수집 정상.")
        return
    print(text)
    token = (os.environ.get("TELEGRAM_TOKEN") or "").strip()
    chat_id = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        warn("TELEGRAM_TOKEN / TELEGRAM_CHAT_ID 가 없어 전월세 수집 실패 경고를 보내지 못했습니다.")
        return
    try:
        send(token, chat_id, text)
    except Exception as exc:  # 경고 전송 실패로 나머지 단계를 막지 않는다
        warn(f"전월세 수집 실패 경고 전송 실패: {str(exc).replace(token, '<TOKEN>')}")
        return
    print("텔레그램으로 전월세 수집 실패 경고를 보냈습니다.")


if __name__ == "__main__":
    main()
