"""데일리컷 홍보(매주 수요일, 한국어 한 장) — 인스타 피드 + Threads. (2026-11-29 사용자 요청: "그냥 홍보용")

데일리컷: 혜택·청약·물가·날씨 같은 공공데이터 생활 정보를 매일 모아 보여 주는 앱(저장소 Dailycut).
그림은 저장소의 Play 스토어 스크린샷(store/screenshots/*.png, 1080x2160 — 위에 제목이 이미 들어간 홍보 이미지)을
인스타 피드 4:5(1080x1350) 가운데에 놓고, 양옆은 스크린샷 바탕색으로 채움. 주마다 기능 하나씩 돌아가며(ISO 주 번호).
링크는 넣지 않고 "프로필 링크에서"로 안내. 문구는 미리 써 둔 것(Claude 안 씀).
"""
from __future__ import annotations

import io
from datetime import datetime

from PIL import Image

REPO = "Dailycut"  # GitHub 저장소 이름
W, H = 1080, 1350

# 기능별: 스크린샷, 인스타 캡션 첫 줄(존댓말), Threads 글(소피 말투 — devlog.THREADS_TONE)
SETS = [
    {"feature": "혜택", "shot": "store/screenshots/1_benefit.png",
     "ig": "받을 수 있는 정부 혜택, 한 번에 찾아봐요.\n나이·지역 같은 조건만 고르면 받을 수 있는 지원을 추려 드려요.",
     "th": "몰라서 못 받는 정부 혜택 너무 아깝자너💦\n내 조건만 고르면 추려주게 만들어 놨지렁👾\n다들 받을 거 다 받고 있어?💜"},
    {"feature": "전월세", "shot": "store/screenshots/2_rent.png",
     "ig": "우리 동네 아파트·오피스텔 전월세,\n실거래가로 한눈에 봐요.",
     "th": "이사 전에 동네 전월세 시세 궁금하자너\n실거래가 모아서 보여주게 해 놨어👾\n데일리컷 전월세 탭💜"},
    {"feature": "지역화폐", "shot": "store/screenshots/3_localcur.png",
     "ig": "지역사랑상품권, 어디서 쓸 수 있을까요?\n동네 가맹점과 판매처를 찾아봐요.",
     "th": "지역화폐 받았는데 어디서 쓰는지 몰라서 만듦👾\n동네 가맹점이랑 판매처 찾아줌💜"},
    {"feature": "장바구니 물가", "shot": "store/screenshots/4_life.png",
     "ig": "채소·과일·고기 시세를 지난주와 비교하고,\n내 장바구니 지수도 만들어 봐요.",
     "th": "장 보러 가기 전에 체크👾\n채소·과일 시세 지난주랑 비교해줌\n내 장바구니 지수도 만들 수 있지렁💜"},
    {"feature": "오늘 날씨", "shot": "store/screenshots/5_today.png",
     "ig": "오늘 날씨·미세먼지·옷차림을\n한 화면에서 확인해요.",
     "th": "아침마다 날씨 앱, 미세먼지 앱 따로 여는 거 귀차나서👾\n한 화면에 다 모아 둠💜"},
    {"feature": "행사 달력", "shot": "store/screenshots/6_culture.png",
     "ig": "우리 동네 축제·전시·공연을\n달력으로 확인해요.",
     "th": "주말에 뭐하지 고민될 때👾\n우리 동네 축제·전시·공연 달력으로 보여줌\n이번 주말 뭐 해?💜"},
    {"feature": "나들이", "shot": "store/screenshots/7_outing.png",
     "ig": "덜 붐비는 관광지, 캠핑장,\n반려동물과 갈 수 있는 곳까지 찾아봐요.",
     "th": "이번 주말 덜 붐비는 데 어디야?👾\n관광지·캠핑장·반려동물 동반 장소 찾아줌💜"},
    {"feature": "박물관·미술관", "shot": "store/screenshots/8_museum.png",
     "ig": "가까운 박물관·미술관을\n찾아봐요.",
     "th": "추운 날엔 박물관·미술관이 최고👾\n가까운 곳 찾아줌💜"},
]


def pick(now: datetime) -> dict:
    return SETS[now.isocalendar()[1] % len(SETS)]


def caption(s: dict) -> str:
    return (f"{s['ig']}\n\n데일리컷은 공공데이터로 혜택·물가·날씨 같은 생활 정보를 매일 모아 보여 주는 앱이에요.\n"
            f"프로필 링크에서 만나 보세요.\n\n#데일리컷 #생활정보 #정부지원금 #1인개발")


def threads_text(s: dict) -> str:
    return s["th"]  # 해시태그 없이 — 주제 태그는 따로 붙음


def render(shot: Image.Image | None) -> bytes:
    """스크린샷(1:2)을 4:5 가운데에. 양옆은 스크린샷 왼쪽 위 바탕색."""
    if shot is None:
        raise RuntimeError("데일리컷 스크린샷을 못 가져옴")
    shot = shot.convert("RGB")
    bg = shot.getpixel((8, 8))
    img = Image.new("RGB", (W, H), bg)
    w = round(shot.width * H / shot.height)
    img.paste(shot.resize((w, H), Image.LANCZOS), ((W - w) // 2, 0))
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
