"""이 저장소의 '오늘' 은 전부 여기서 정한다 (한국 날짜).

GitHub Actions 러너는 UTC 라서 07:30 KST 실행 때 datetime.now() / date.today() 는 전날이 된다.
파일명·커밋 메시지·사이트 수집일·텔레그램 알림·캐시 날짜가 모두 이 모듈을 거치게 해서
실행 환경의 TZ 와 상관없이 같은 날짜가 찍히게 한다.

워크플로(셸)에서는 `python kst.py` 로 같은 날짜를 얻는다.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")


def now():
    return datetime.now(KST)


def today():
    """한국 날짜 'YYYY-MM-DD'. 수집 파일명의 날짜와 같은 형식."""
    return now().strftime("%Y-%m-%d")


if __name__ == "__main__":
    print(today())
