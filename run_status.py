"""공매·경매·전월세 수집 결과를 data/run_status.json 에 남기고, 재시도할지 정하고, 복구되면 "정상화" 를 알린다.

2026-12-20·21·23 의 07:30 실행은 러너에서 한국 사이트로 연결이 안 돼 셋이 모두 실패했다. 수집 단계가 모두
continue-on-error 라 앞의 두 번은 실행이 초록색으로 끝났고, 다시 돌리지도 않았다.

    python run_status.py                 결과를 기록한다 (워크플로 collect 작업, 커밋 앞)
        ONBID_OUTCOME / COURT_OUTCOME / RENT_OUTCOME   각 수집 단계의 steps.<id>.outcome
        GITHUB_OUTPUT 에 failed(실패한 이름들)·retry(true/false) 를 쓴다
    python run_status.py --still-failing  지금 파일을 보고 재시도가 아직 필요하면 yes, 아니면 no (retry 작업)

상태
----
    실패   수집 단계가 실패했거나 오늘(한국 날짜) 파일이 없다. 재시도하고, 실행을 빨간색으로 끝내고, 복구되면 알린다
    일부   전월세를 다 받지는 못했지만 80% 는 넘겨 시세는 새로 썼다. 재시도만 한다
    정상

'실패시각' 은 처음 실패한 시각이고, 복구 알림을 실제로 보낸 뒤에야 지운다 (전송이 실패하면 다음 실행이 다시 보낸다).
"""

import html
import json
import os
import sys
from pathlib import Path

import kst

DATA = Path(__file__).parent / "data"
SLUGS = {"commercial": "상가", "residential": "주택"}
SOURCES = {"공매": "ONBID_OUTCOME", "경매": "COURT_OUTCOME", "전월세": "RENT_OUTCOME"}
OK, PARTIAL, FAILED = "정상", "일부", "실패"

try:
    sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass


def load(name):
    try:
        data = json.loads((DATA / name).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def missing_files(source, stamp):
    """오늘 있어야 하는데 없는 파일의 설명. 공매는 목록에 물건이 있는데 상세 파일이 없는 경우도 센다."""
    prefix = {"공매": "onbid", "경매": "court"}[source]
    out = []
    for slug, label in SLUGS.items():
        listing = DATA / f"{prefix}_{slug}_{stamp}.csv"
        if not listing.exists():
            out.append(f"{label} 파일 없음")
        elif source == "공매" and not (DATA / f"onbid_{slug}_detail_{stamp}.csv").exists():
            # 0건인 날은 상세 파일이 없는 게 정상이다 (머리글 한 줄뿐이거나 빈 파일)
            if sum(1 for line in listing.read_text(encoding="utf-8-sig").splitlines() if line.strip()) > 1:
                out.append(f"{label} 상세 파일 없음")
    return out


def judge(source, outcome, stamp):
    """(상태, 사유)."""
    if source == "전월세":
        status = load("rent_status.json")
        today = status if status.get("날짜") == stamp else {}
        if outcome != "success":
            return FAILED, today.get("사유") or f"단계 결과 {outcome or '없음'}"
        got, total = today.get("받음"), today.get("받을것")
        return (PARTIAL, f"받음 {got}/{total}") if total and got < total else (OK, "")
    reasons = [] if outcome == "success" else [f"수집 단계 결과 {outcome or '없음'}"]
    reasons += missing_files(source, stamp)
    return (FAILED, ", ".join(reasons)) if reasons else (OK, "")


def update(old, outcomes, stamp, now):
    """(새 상태, 복구된 것 [(이름, 처음 실패한 시각, 사유)])."""
    new, recovered = {}, []
    for source in SOURCES:
        state, why = judge(source, outcomes.get(source, ""), stamp)
        since = (old.get(source) or {}).get("실패시각") or ""
        if state == FAILED:
            since = since or now
        elif since:
            recovered.append((source, since, why))
        new[source] = {"상태": state, "사유": why, "실패시각": since}
    return new, recovered


def recovery_text(recovered, now, status, run_url=""):
    names = "·".join(name for name, _, _ in recovered)
    lines = [f"<b>✅ 수집 정상화 — {html.escape(names)}</b>"]
    lines += [f"{html.escape(name)}: {since} 실패 → {now} 복구" + (f" ({html.escape(why)})" if why else "")
              for name, since, why in recovered]
    still = [s for s in SOURCES if status[s]["상태"] == FAILED]
    if still:
        lines.append(f"아직 실패: {'·'.join(still)}")
    if run_url:
        lines.append(html.escape(run_url))
    return "\n".join(lines)


def notify(text):
    """텔레그램으로 보냈으면 True. 실패해도 예외를 내지 않는다."""
    from onbid_telegram import send, warn
    token = (os.environ.get("TELEGRAM_TOKEN") or "").strip()
    chat_id = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        warn("TELEGRAM_TOKEN / TELEGRAM_CHAT_ID 가 없어 정상화 알림을 보내지 못했습니다.")
        return False
    try:
        send(token, chat_id, text)
    except Exception as exc:
        warn(f"정상화 알림 전송 실패: {str(exc).replace(token, '<TOKEN>')}")
        return False
    print("텔레그램으로 정상화 알림을 보냈습니다.")
    return True


def needs_retry(status):
    return any((status.get(s) or {}).get("상태") != OK for s in SOURCES)


def still_failing(status, stamp):
    """재시도가 아직 필요한가. 그 사이 다른 실행이 오늘 것을 다 받아 놓았으면 필요 없다."""
    return status.get("날짜") != stamp or needs_retry(status)


def main():
    stamp, now = kst.today(), kst.now().strftime("%Y-%m-%d %H:%M")
    if "--still-failing" in sys.argv:
        print("yes" if still_failing(load("run_status.json"), stamp) else "no")
        return
    outcomes = {s: (os.environ.get(env) or "").strip() for s, env in SOURCES.items()}
    status, recovered = update(load("run_status.json"), outcomes, stamp, now)
    if recovered:
        text = recovery_text(recovered, now, status, os.environ.get("RUN_URL", ""))
        print(text)
        if notify(text):
            for name, _, _ in recovered:
                status[name]["실패시각"] = ""
    failed = [s for s in SOURCES if status[s]["상태"] == FAILED]
    retry = needs_retry(status)
    (DATA / "run_status.json").write_text(
        json.dumps({"날짜": stamp, "시각": now, **status}, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8", newline="\n")
    for s in SOURCES:
        print(f"  {s}: {status[s]['상태']} {status[s]['사유']}".rstrip())
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"failed={'·'.join(failed)}\nretry={'true' if retry else 'false'}\n")


if __name__ == "__main__":
    main()
