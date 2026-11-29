"""이슈팝 SNS 자동 게시 (Instagram 피드·릴스 + Threads).

하루 흐름(KST, 시각은 환경변수로 바꿀 수 있음):
  07:00  오늘자 카드(PNG)·영상(MP4) 생성 → 미리보기 메일 발송(승인 링크)
  (08:00  Threads  — 이슈팝 카드 + TOP5 글 + 플레이스토어 링크: 기본으로 꺼짐)
  08:00  Instagram 피드 — 카드(캡션 링크는 눌리지 않아서 "프로필 링크"로 안내)
  08:00  Instagram 스토리 — 같은 카드 9:16  (12:10 릴스는 기본으로 꺼짐)
  수요일 09:00 묶음 메일 한 통(Ripe Weekly 12:10 한국어·23:00 영어, 데일리컷 18:00, 앱 에피소드 21:00)
  20:00  개발 일지 생성(devlog.py: 공개 저장소 커밋) → 미리보기 메일
  21:00  Threads 게임 개발 일지(화면 위주: 게임 저장소 social/에 새 캡처가 있는 날만, 전→후 이미지 + 짧은 글)
         (앱 에피소드는 수요일 묶음: 새 앱=메모 / 앱 이야기=한 줄 임팩트 / 바이브 코딩=숫자 → 인스타 피드 + Threads)
승인이 필요한 동안(SOCIAL_REQUIRE_APPROVAL=1, 기본값)은 승인된 날만 게시한다(이슈팝·개발 일지 따로 승인). 게시 시각이 지난 뒤
승인하면 다음 확인 주기(1분)에 바로 올라가되, 너무 늦으면(SOCIAL_LATE_LIMIT_MINUTES) 그 채널은 건너뛴다.

Instagram/Threads API는 우리 서버의 **공개 URL에서 미디어를 가져가는 방식**이라 파일은
SOCIAL_MEDIA_DIR/<날짜>-<무작위>/ 에 저장하고 GET /social/media/<그 폴더>/<파일>로 내보낸다
(폴더 이름에 무작위 값을 붙여서 승인 전 미리보기를 남이 날짜만으로 찾아 볼 수 없게).

⚠️ 토큰·시크릿은 서버 환경변수로만 둔다(레포가 public). 갱신된 장기 토큰은 SOCIAL_MEDIA_DIR/tokens.json
(권한 600)에 저장하고, 환경변수 값은 처음 한 번 쓰는 초기값이다.

환경변수(전부 선택, 기본값은 '아무것도 안 올라감' 쪽):
  SOCIAL_ENABLED=1            루프를 켬(기본 꺼짐)
  SOCIAL_DRY_RUN=0            실제 API 호출(기본 1 = 호출하지 않고 로그만)
  SOCIAL_REQUIRE_APPROVAL=0   확인 없이 자동 게시(기본 1)
  SOCIAL_AUTO_ISSUEPOP=0      이슈팝도 메일·승인 받기(기본 1 = 이슈팝만 메일 없이 자동 게시)
  SOCIAL_SIGNING_SECRET       승인 링크 서명 키(없으면 승인 불가 → 승인 필요 모드에선 아무것도 안 올라감)
  SOCIAL_PREVIEW_MAIL_TO      미리보기 받을 주소
  SOCIAL_SMTP_USER/PASSWORD   보내는 Gmail 주소·앱 비밀번호(없으면 FEEDBACK_SMTP_*). 호스트·포트는 FEEDBACK_SMTP_HOST/PORT, 기본 Gmail
  SOCIAL_PUBLIC_BASE          기본 https://api.issue-pop.com
  SOCIAL_MEDIA_DIR            기본 backend/data/social
  SOCIAL_TIMES                기본 DEFAULT_TIMES(아래) — 일부만 적으면 나머지는 기본값
  SOCIAL_CHANNELS             기본 전부(CHANNELS) — 일부만 켤 때 쉼표로
  SOCIAL_LATE_LIMIT_MINUTES   기본 180
  SOCIAL_DEVLOG=0             개발 일지 끔(기본 켬). 저장소 빼기·모델 등은 devlog.py 참고
  (앱 에피소드·데일리컷 홍보는 Ripe Weekly와 같은 수요일 묶음 — SOCIAL_PROMO_WEEKDAY)
  SOCIAL_PROMO=0              Ripe Weekly 홍보 끔(기본 켬). SOCIAL_PROMO_WEEKDAY 기본 2(수요일), ripe_promo.py 참고
  ANTHROPIC_KEY_SOCIAL        개발 일지 글쓰기용 Claude 키(없으면 커밋 제목으로 만든 기본 글)
  IG_USER_ID, IG_ACCESS_TOKEN, THREADS_USER_ID, THREADS_ACCESS_TOKEN
  IG_GRAPH_VERSION            기본 v23.0
  (IG 토큰이 EAA…로 시작하는 시스템 사용자 토큰이면 graph.facebook.com을 쓰고 갱신하지 않음 — 만료 없음.
   IG…로 시작하는 Instagram 로그인 토큰이면 graph.instagram.com + 45일마다 갱신.)
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

KST = ZoneInfo("Asia/Seoul")
ISSUEPOP_CHANNELS = ("threads", "ig_feed", "ig_story", "ig_reel")
DEVLOG_CHANNELS = ("devlog_threads",)                  # 매일(게임 커밋 있는 날만) Threads 게임 개발 일지
EPISODE_CHANNELS = ("episode_ig", "episode_threads")   # 주 1회 "이번 주 만든 것"
PROMO_CHANNELS = ("promo_ko_ig", "promo_ko_threads", "promo_en_ig", "promo_en_threads")  # 주 1회 Ripe Weekly 홍보
DAILYCUT_CHANNELS = ("dailycut_ig", "dailycut_threads")  # 주 1회 데일리컷 홍보
# 수요일 묶음(2026-11-29 사용자 결정): Ripe Weekly + 데일리컷 + 앱 에피소드를 09:00 메일 한 통으로 승인 → 그날 시각별로 게시
WEEKLY_CHANNELS = PROMO_CHANNELS + DAILYCUT_CHANNELS + EPISODE_CHANNELS
CHANNELS = ISSUEPOP_CHANNELS + DEVLOG_CHANNELS + EPISODE_CHANNELS + PROMO_CHANNELS + DAILYCUT_CHANNELS
CHANNEL_LABELS = {"threads": "Threads", "ig_feed": "Instagram 피드", "ig_story": "Instagram 스토리",
                  "ig_reel": "Instagram 릴스",
                  "devlog_threads": "Threads 게임 개발 일지", "episode_ig": "Instagram 피드(앱 에피소드)",
                  "episode_threads": "Threads 앱 에피소드",
                  "promo_ko_ig": "Instagram Ripe Weekly(한국어)", "promo_ko_threads": "Threads Ripe Weekly(한국어)",
                  "promo_en_ig": "Instagram Ripe Weekly(영어)", "promo_en_threads": "Threads Ripe Weekly(영어)",
                  "dailycut_ig": "Instagram 데일리컷", "dailycut_threads": "Threads 데일리컷"}
PLAY_URL = "https://play.google.com/store/apps/details?id=com.issuepop.issue_pop"
# 이슈팝은 매일 08:00 인스타 피드 + 스토리만(2026-11-27 사용자 결정). Threads는 게임 개발 일지(화면 바뀐 날)와
# 주간 앱 에피소드용. 이슈팝 Threads·릴스는 기본으로 끔 — SOCIAL_CHANNELS에 넣으면 다시 켜짐
DEFAULT_OFF = ("ig_reel",)
# Threads는 사용자가 직접 올림(2026-11-30) — 이슈팝·Ripe Weekly·데일리컷은 Threads에 딱 한 번씩만 자동으로.
# 한 번 올라간 묶음은 그 뒤로 Threads 게시를 만들지 않고, 같은 날 남은 것(Ripe 영어 등)은 건너뜀
THREADS_ONCE = {"threads": "issuepop", "promo_ko_threads": "ripe", "promo_en_threads": "ripe",
                "dailycut_threads": "dailycut"}
DEFAULT_TIMES = ("preview=07:00,threads=08:00,ig_feed=08:00,ig_story=08:00,ig_reel=12:10,"
                 "devlog_preview=20:00,devlog_threads=21:00,"
                 # 수요일 묶음: 09:00 메일 → Ripe 한국어 점심, 데일리컷 18:00, 앱 에피소드 21:00,
                 # Ripe 영어 23:00 = 미국 동부 아침 9시
                 "promo_preview=09:00,promo_ko_ig=12:10,promo_ko_threads=12:10,dailycut_ig=18:00,dailycut_threads=18:00,"
                 "episode_ig=21:00,episode_threads=21:00,promo_en_ig=23:00,promo_en_threads=23:00")
MAX_ATTEMPTS = 3
GEN_RETRY_MINUTES = 15  # 생성(렌더·GitHub·Claude)이 실패하면 이만큼 쉬었다 다시, 3번까지
TOKEN_REFRESH_AFTER_DAYS = 45  # 장기 토큰은 60일 — 넉넉히 앞서 갱신
KEY_RE = re.compile(r"^(?:devlog-|promo-)?\d{4}-\d{2}-\d{2}$")  # 승인 단위: 이슈팝은 날짜, 개발 일지는 devlog-날짜
DIR_RE = re.compile(r"^(?:devlog-|promo-)?\d{4}-\d{2}-\d{2}-[0-9a-f]{16}$")
MEDIA_FILES = {"card.png": "image/png", "story.png": "image/png", "reel.mp4": "video/mp4",
               "ko.png": "image/png", "en.png": "image/png", "dailycut.png": "image/png",
               **{f"slide{i}.png": "image/png" for i in range(1, 11)}}

_lock = threading.Lock()  # 상태 파일 읽고 쓰기(루프 스레드 ↔ 승인 요청)


# ---------- 설정 ----------

def _flag(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None or v.strip() == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def enabled() -> bool:
    return _flag("SOCIAL_ENABLED", False)


def dry_run() -> bool:
    return _flag("SOCIAL_DRY_RUN", True)


def require_approval() -> bool:
    return _flag("SOCIAL_REQUIRE_APPROVAL", True)


def issuepop_auto() -> bool:
    """이슈팝(앱 화면 사진)은 확인 메일·승인 없이 매일 자동 게시(2026-11-29 사용자 확인 후). 끄려면 0."""
    return _flag("SOCIAL_AUTO_ISSUEPOP", True)


def public_base() -> str:
    return (os.environ.get("SOCIAL_PUBLIC_BASE") or "https://api.issue-pop.com").rstrip("/")


def media_root() -> Path:
    default = Path(__file__).resolve().parent / "data" / "social"
    return Path(os.environ.get("SOCIAL_MEDIA_DIR") or default)


def times() -> dict[str, tuple[int, int]]:
    out = {}
    for part in (os.environ.get("SOCIAL_TIMES") or DEFAULT_TIMES).split(","):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        h, m = v.strip().split(":")
        out[k.strip()] = (int(h), int(m))
    for part in DEFAULT_TIMES.split(","):  # 빠진 항목은 기본값
        k, v = part.split("=")
        if k not in out:
            h, m = v.split(":")
            out[k] = (int(h), int(m))
    return out


def channels() -> list[str]:
    raw = os.environ.get("SOCIAL_CHANNELS")
    if not raw:
        return [c for c in CHANNELS if c not in DEFAULT_OFF]
    return [c.strip() for c in raw.split(",") if c.strip() in CHANNELS]


def devlog_enabled() -> bool:
    return _flag("SOCIAL_DEVLOG", True)


def promo_enabled() -> bool:
    return _flag("SOCIAL_PROMO", True)


def promo_weekday() -> int:
    """Ripe Weekly 홍보 요일(월=0 … 일=6, 기본 수요일 2)."""
    return int(os.environ.get("SOCIAL_PROMO_WEEKDAY") or 2)


def late_limit_minutes() -> int:
    return int(os.environ.get("SOCIAL_LATE_LIMIT_MINUTES") or 180)


def _at(now: datetime, hm: tuple[int, int]) -> datetime:
    return now.replace(hour=hm[0], minute=hm[1], second=0, microsecond=0)


# ---------- 날짜별 상태 ----------

def _state_path(dirname: str) -> Path:
    return media_root() / dirname / "state.json"


def _find_dir(key: str) -> str | None:
    root = media_root()
    if not root.exists():
        return None
    for p in sorted(root.glob(f"{key}-*")):
        if p.is_dir() and DIR_RE.match(p.name) and p.name[:-17] == key and (p / "state.json").exists():
            return p.name
    return None


def load_state(key: str) -> dict | None:
    """key: "2026-11-27"(이슈팝) 또는 "devlog-2026-11-27"(개발 일지)."""
    d = _find_dir(key)
    if d is None:
        return None
    return json.loads(_state_path(d).read_text(encoding="utf-8"))


def _save_state(state: dict) -> None:
    p = _state_path(state["dir"])
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def media_url(state: dict, name: str) -> str:
    return f"{public_base()}/social/media/{state['dir']}/{name}"


def media_file(dirname: str, name: str) -> Path | None:
    """GET /social/media/{dirname}/{name}용 — 허용된 파일만, 경로 조작 불가."""
    if not DIR_RE.match(dirname) or name not in MEDIA_FILES:
        return None
    p = media_root() / dirname / name
    return p if p.is_file() else None


# ---------- 승인 링크 서명 ----------

def _secret() -> bytes | None:
    s = os.environ.get("SOCIAL_SIGNING_SECRET")
    return s.encode() if s else None


def sign(date: str) -> str:
    key = _secret()
    if key is None:
        return ""
    return hmac.new(key, f"social-approve:{date}".encode(), hashlib.sha256).hexdigest()[:32]


def verify(date: str, sig: str) -> bool:
    expected = sign(date)
    return bool(expected) and hmac.compare_digest(expected, sig or "")


def review_url(date: str) -> str:
    return f"{public_base()}/social/review/{date}?sig={sign(date)}"


# ---------- 생성 ----------

def _snapshot(issues: list[dict]) -> list[dict]:
    keep = ("keyword", "keywords", "category", "representative_title", "outlet_count", "article_count")
    return [{k: it.get(k) for k in keep} for it in issues[:5]]


def generate(issues: list[dict], now: datetime | None = None) -> dict:
    """오늘자 카드·영상을 만들고 상태 파일을 남김. 이미 있으면 그대로 반환."""
    import social_card
    import social_video

    now = now or datetime.now(KST)
    date = now.strftime("%Y-%m-%d")
    existing = load_state(date)
    if existing is not None:
        return existing
    top = _snapshot(issues)
    if not top:
        raise RuntimeError("이슈가 없어 카드를 만들 수 없음")

    dirname = f"{date}-{secrets.token_hex(8)}"
    out = media_root() / dirname
    out.mkdir(parents=True, exist_ok=True)
    card = social_card.render_card(top, now=now)
    (out / "card.png").write_bytes(card)
    (out / "story.png").write_bytes(social_card.render_story(card))
    if "ig_reel" in channels():  # 영상은 1 OCPU에서 1분 넘게 걸려서 릴스를 켰을 때만
        social_video.render_video(top, str(out / "reel.mp4"), now=now)

    state = {
        "kind": "issuepop",
        "key": date,
        "date": date,
        "dir": dirname,
        "generated_at": now.isoformat(),
        "issues": top,
        "caption": social_card.caption(top, now=now),
        "threads_text": threads_text(top, now=now),
        "approved": None,  # None=대기, True=승인, False=반려
        "decided_at": None,
        "preview_sent": False,
        "posts": {c: _new_post() for c in ISSUEPOP_CHANNELS if c in channels() and not threads_once_done(c)},
    }
    with _lock:
        _save_state(state)
    return state


def threads_once_done(channel: str) -> bool:
    """THREADS_ONCE 채널인데 같은 묶음이 이미 한 번 올라갔으면 True."""
    group = THREADS_ONCE.get(channel)
    if group is None:
        return False
    same = {c for c, g in THREADS_ONCE.items() if g == group}
    for f in media_root().glob("*/state.json"):
        try:
            posts = json.loads(f.read_text(encoding="utf-8")).get("posts", {})
        except (OSError, ValueError):
            continue
        if any(posts.get(c, {}).get("status") == "posted" for c in same):
            return True
    return False


def _new_post() -> dict:
    return {"status": "pending", "attempts": 0, "id": None, "error": None}


def episode_history(now: datetime, days: int = 60) -> list[dict]:
    """최근 에피소드들 [{date, angle, repo}] (최근 것이 앞) — 같은 소재·같은 앱이 연달아 나오지 않게."""
    root = media_root()
    out = []
    if not root.exists():
        return out
    cutoff = (now - timedelta(days=days)).strftime("%Y-%m-%d")
    for p in sorted(list(root.glob("devlog-*")) + list(root.glob("promo-*")),
                    key=lambda x: x.name.split("-", 1)[1], reverse=True):  # 예전엔 devlog-(일요일), 지금은 promo-(수요일)
        if not (DIR_RE.match(p.name) and (p / "state.json").exists()):
            continue
        st = json.loads((p / "state.json").read_text(encoding="utf-8"))
        ep = st.get("episode")
        if ep and cutoff <= st["date"] < now.strftime("%Y-%m-%d") and st.get("approved") is not False:
            out.append({"date": st["date"], "angle": ep.get("angle"), "repo": ep.get("repo")})
    return out


def _used_game_captures(now: datetime, days: int = 14) -> set:
    """최근 게임 개발 일지에 이미 쓴 캡처("저장소/경로") — 반려한 날 것도 다시 안 씀."""
    root = media_root()
    used = set()
    cutoff = (now - timedelta(days=days)).strftime("%Y-%m-%d")
    for p in root.glob("devlog-*") if root.exists() else []:
        if DIR_RE.match(p.name) and (p / "state.json").exists():
            st = json.loads((p / "state.json").read_text(encoding="utf-8"))
            if st.get("game") and st["date"] >= cutoff:
                used.add(f"{st['game']['repo']}/{st['game']['after']}")
    return used


def generate_devlog(now: datetime | None = None) -> dict:
    """게임 개발 일지: 지난 24시간 게임 저장소에 새 캡처가 있으면 Threads 전→후 한 장.
    올릴 게 없으면 empty 상태만 남기고 아무것도 안 올림. (앱 에피소드는 수요일 묶음 — generate_promo)"""
    import devlog
    import devlog_card

    now = now or datetime.now(KST)
    date = now.strftime("%Y-%m-%d")
    key = f"devlog-{date}"
    existing = load_state(key)
    if existing is not None:
        return existing
    since, until = devlog.window(now, 1)
    groups = devlog.group_by_project(devlog.fetch_commits(since, until))

    dirname = f"{key}-{secrets.token_hex(8)}"
    out = media_root() / dirname
    out.mkdir(parents=True, exist_ok=True)
    state = {"kind": "devlog", "key": key, "date": date, "dir": dirname, "generated_at": now.isoformat(),
             "approved": None, "decided_at": None, "preview_sent": False,
             "projects": [{"name": g["name"], "count": g["count"]} for g in groups], "posts": {}}
    game = devlog.game_visual(groups, since, until, now, _used_game_captures(now))
    after = devlog.fetch_image(game["repo"], game["after"]) if game else None
    if after is None:
        state["empty"] = True
    else:
        before = devlog.fetch_image(game["repo"], game["before"])
        (out / "slide1.png").write_bytes(devlog_card.render_game(game, before, after))
        state.update(game=game, slides=1, devlog_text=game["text"],
                     posts={c: _new_post() for c in DEVLOG_CHANNELS})
    with _lock:
        _save_state(state)
    return state


def _make_episode(now: datetime, out: Path) -> dict | None:
    """앱 에피소드(지난 7일 커밋): 슬라이드를 out에 쓰고 상태에 넣을 값을 돌려줌. 소재가 없으면 None."""
    import devlog
    import devlog_card

    since, until = devlog.window(now, 7)
    groups = devlog.group_by_project(devlog.fetch_commits(since, until))
    ep = devlog.weekly_episode(groups, since, until, episode_history(now))
    if ep is None:
        return None
    # 그림: 앱 아이콘·대표 화면(스토어 스크린샷), 그 주 캡처(저장소 social/YYYY-MM-DD-*.png)가 있으면 그걸.
    # 바이브 코딩 기록은 앱 하나가 아니라서 그림 없음
    repo = ep["repo"]
    images = {"icon": devlog.fetch_image(repo, ep.get("icon")) if repo else None,
              "shot": devlog.fetch_image(repo, ep.get("shot")) if repo else None,
              "capture": devlog.fetch_image(repo, devlog.week_capture(repo, since, until)) if repo else None}
    ep["has"] = {k: v is not None for k, v in images.items()}
    slides = devlog_card.render_episode(ep, images)
    for i, png in enumerate(slides, 1):
        (out / f"slide{i}.png").write_bytes(png)
    return {"episode": ep, "slides": len(slides), "caption": ep["caption"], "threads_text": ep["threads"]}


def generate_promo(now: datetime | None = None) -> dict:
    """수요일 묶음: Ripe Weekly 홍보(한국어·영어 한 장씩, ko.png/en.png) + 데일리컷 홍보(dailycut.png)
    + 앱 에피소드(지난 7일, slideN.png). 주마다 예시 세트가 바뀜. 하나가 실패해도 나머지는 올림."""
    import dailycut_promo
    import devlog
    import ripe_promo

    now = now or datetime.now(KST)
    date = now.strftime("%Y-%m-%d")
    key = f"promo-{date}"
    existing = load_state(key)
    if existing is not None:
        return existing
    dirname = f"{key}-{secrets.token_hex(8)}"
    out = media_root() / dirname
    out.mkdir(parents=True, exist_ok=True)
    texts = {}
    for lang in ("ko", "en"):
        s_ = ripe_promo.pick(lang, now)
        (out / f"{lang}.png").write_bytes(ripe_promo.render(lang, s_))
        texts[lang] = {"topic": s_["topic"], "caption": ripe_promo.caption(lang, s_),
                       "threads": ripe_promo.threads_text(lang, s_)}
    state = {"kind": "promo", "key": key, "date": date, "dir": dirname, "generated_at": now.isoformat(),
             "promo": texts, "approved": None, "decided_at": None, "preview_sent": False,
             "posts": {c: _new_post() for c in PROMO_CHANNELS if not threads_once_done(c)}}
    try:
        dc = dailycut_promo.pick(now)
        (out / "dailycut.png").write_bytes(dailycut_promo.render(devlog.fetch_image(dailycut_promo.REPO, dc["shot"])))
        state["dailycut"] = {"feature": dc["feature"], "caption": dailycut_promo.caption(dc),
                             "threads": dailycut_promo.threads_text(dc)}
        state["posts"].update({c: _new_post() for c in DAILYCUT_CHANNELS if not threads_once_done(c)})
    except Exception as e:  # noqa: BLE001 - 데일리컷이 안 돼도 나머지는
        print(f"[social] 데일리컷 홍보 못 만듦: {type(e).__name__}: {e}")
    if devlog_enabled():
        try:
            ep = _make_episode(now, out)
        except Exception as e:  # noqa: BLE001
            ep = None
            print(f"[social] 앱 에피소드 못 만듦: {type(e).__name__}: {e}")
        if ep:
            state.update(ep)
            state["posts"].update({c: _new_post() for c in EPISODE_CHANNELS})
    with _lock:
        _save_state(state)
    return state


def threads_text(issues: list[dict], now: datetime | None = None) -> str:
    """Threads 본문(500자 제한, 해시태그 대신 주제 태그 하나)."""
    from social_card import _keyword

    now = now or datetime.now(KST)
    lines = [f"📰 {now.month}월 {now.day}일 오늘 가장 많이 보도된 이슈 TOP {min(5, len(issues))}", ""]
    for i, it in enumerate(issues[:5], 1):
        lines.append(f"{i}. {_keyword(it)} — {it.get('outlet_count', 0)}개 매체 · {it.get('article_count', 0)}건")
    # Threads는 본문 링크가 눌림(Mosseri: 링크를 일부러 낮추지 않음). 인스타 캡션 링크는 안 눌려서 거긴 프로필 링크로 안내
    lines += ["", "매체별 기사는 앱 ‘이슈팝’에서 👇", PLAY_URL, "#오늘의뉴스"]
    return "\n".join(lines)[:500]


# ---------- 미리보기 메일 ----------

# 채널마다 짧은 이름(플랫폼, 어디) — 메일을 열면 "언제 · 어디에 · 뭐가"만 바로 보이게(2026-11-27 사용자 요청)
CHANNEL_FORMAT = {
    "ig_feed": ("Instagram", "인스타 피드"), "ig_story": ("Instagram", "인스타 스토리"),
    "ig_reel": ("Instagram", "인스타 릴스"), "threads": ("Threads", "스레드"),
    "devlog_threads": ("Threads", "스레드"), "episode_ig": ("Instagram", "인스타 피드"),
    "episode_threads": ("Threads", "스레드"),
    "dailycut_ig": ("Instagram", "인스타 피드"), "dailycut_threads": ("Threads", "스레드"),
}
for _l in ("ko", "en"):
    CHANNEL_FORMAT[f"promo_{_l}_ig"] = ("Instagram", "인스타 피드")
    CHANNEL_FORMAT[f"promo_{_l}_threads"] = ("Threads", "스레드")
ANGLE_LABELS = {"story": "만든 이유", "new": "새 앱", "vibe": "이번 주 커밋 수"}
_WEEKDAY_KO = "월화수목금토일"


def _about(state: dict) -> str:
    """무엇인지 짧게(제목)."""
    kind = state.get("kind")
    if kind == "promo":
        return "수요일 묶음"
    if kind == "devlog" and state.get("weekly"):  # 예전(일요일 에피소드) 상태
        return "앱 에피소드"
    if kind == "devlog":
        return f"게임 개발 일지 · {(state.get('game') or {}).get('name') or ''}".rstrip(" ·")
    return "이슈팝 오늘의 이슈 TOP5"


def _summary(plan: list[dict]) -> list[str]:
    """['12:10  인스타 피드 · 스레드 (한국어)', …] — 시각마다 한 줄."""
    slots: dict[tuple, list[dict]] = {}
    for p in plan:
        slots.setdefault(p["time"], []).append(p)
    out = []
    for (h, m), posts in slots.items():
        langs = sorted({p["lang"] for p in posts if p["lang"]})
        whats = list(dict.fromkeys(p["what"] for p in posts if p["what"]))
        out.append(f"{h:02d}:{m:02d}  " + "".join(f"{w} · " for w in whats) + " · ".join(p["format"] for p in posts)
                   + (f" ({'/'.join(langs)})" if langs else ""))
    return out


def _what(state: dict, c: str) -> str | None:
    """묶음 메일에서 무엇인지(수요일 묶음은 세 가지가 섞여서)."""
    if c.startswith("promo_"):
        return "Ripe Weekly"
    if c.startswith("dailycut_"):
        return f"데일리컷({(state.get('dailycut') or {}).get('feature', '')})".replace("()", "")
    if c.startswith("episode_"):
        ep = state.get("episode") or {}
        return f"앱 에피소드({ep.get('name') or '바이브 코딩'} · {ANGLE_LABELS.get(ep.get('angle'), '')})".replace(" · )", ")")
    return None


def _post_plan(state: dict) -> list[dict]:
    """올라갈 게시물 하나하나: 채널·시각·형식·그림·글. 시각 순."""
    t = times()
    out = []
    for c in channels():
        if c not in state.get("posts", {}):
            continue
        lang = c.split("_")[1] if c.startswith("promo_") else None
        if lang:
            files = [f"{lang}.png"]
            text = state["promo"][lang]["caption" if c.endswith("_ig") else "threads"]
        elif c in ("ig_feed", "threads"):
            files, text = ["card.png"], state.get("caption" if c == "ig_feed" else "threads_text")
        elif c == "ig_story":
            files, text = ["story.png"], None
        elif c == "ig_reel":
            files, text = ["reel.mp4"], state.get("caption")
        elif c.startswith("dailycut_"):
            files, text = ["dailycut.png"], state["dailycut"]["caption" if c.endswith("_ig") else "threads"]
        else:  # 개발 일지·에피소드
            files = [f"slide{i}.png" for i in range(1, (state.get("slides") or 0) + 1)]
            text = state.get({"devlog_threads": "devlog_text", "episode_ig": "caption"}.get(c, "threads_text"))
        platform, fmt = CHANNEL_FORMAT.get(c, (CHANNEL_LABELS[c], ""))
        out.append({"channel": c, "time": t[c], "platform": platform, "format": fmt, "what": _what(state, c),
                    "lang": {"ko": "한국어", "en": "영어"}.get(lang), "files": files, "text": text,
                    "status": state["posts"][c]["status"], "error": state["posts"][c].get("error")})
    return sorted(out, key=lambda x: x["time"])


def _day_label(state: dict) -> str:
    d = datetime.strptime(state["date"], "%Y-%m-%d")
    return f"{d.month}월 {d.day}일({_WEEKDAY_KO[d.weekday()]})"


def _plan_html(state: dict, with_status: bool = False) -> str:
    """시각별로 묶은 게시물 카드(메일·확인 페이지 공용, 인라인 스타일)."""
    from html import escape

    slots: dict[tuple, list[dict]] = {}
    for p in _post_plan(state):
        slots.setdefault(p["time"], []).append(p)
    html = ""
    for (h, m), posts in slots.items():
        langs = sorted({p["lang"] for p in posts if p["lang"]})
        head = f"{h:02d}:{m:02d}" + (f" · {'/'.join(langs)}" if langs else "")
        html += (f'<div style="margin:22px 0 8px;padding:8px 14px;background:#3B3640;color:#F6F2E7;border-radius:10px;'
                 f'font-size:18px;font-weight:700">{escape(head)}</div>')
        shown: set[str] = set()
        for p in posts:
            color = "#C13584" if p["platform"] == "Instagram" else "#111111"
            status = ""
            if with_status:
                status = f' · {_STATUS_KO.get(p["status"], "")}' + (f' · {escape(p["error"])}' if p.get("error") else "")
            html += (f'<div style="border:2px solid #3B3640;border-radius:12px;padding:12px 14px;margin:10px 0;background:#fff">'
                     f'<div><span style="display:inline-block;background:{color};color:#fff;font-weight:700;font-size:13px;'
                     f'padding:3px 9px;border-radius:999px">{escape(p["platform"])}</span> '
                     f'<b style="font-size:15px">{escape((p["what"] + " · ") if p["what"] else "")}{escape(p["format"])}</b>'
                     f'{(" · 주제 " + escape(THREADS_TOPICS[p["channel"]])) if p["channel"] in THREADS_TOPICS else ""}'
                     f'{" (글 없음)" if not p["text"] and p["channel"] == "ig_story" else ""}{status}</div>')
            for f in p["files"]:
                url = media_url(state, f)
                if f in shown:
                    html += '<div style="color:#777;font-size:13px;margin-top:8px">그림은 위와 같음</div>'
                    continue
                shown.add(f)
                if f.endswith(".mp4"):
                    html += f'<p><a href="{url}">영상 보기</a></p>'
                else:
                    w = "260px" if f == "story.png" else "100%"
                    html += (f'<img src="{url}" alt="{escape(f)}" style="display:block;width:{w};max-width:100%;'
                             f'border-radius:10px;margin-top:10px">')
            if p["text"]:
                html += (f'<div style="font-size:12px;color:#8A6BD8;font-weight:700;margin-top:12px">'
                         f'{"캡션" if p["platform"] == "Instagram" else "글"}</div>'
                         f'<div style="white-space:pre-wrap;background:#F6F2E7;padding:10px 12px;border-radius:8px;'
                         f'font-size:14px;line-height:1.55;margin-top:4px">{escape(p["text"])}</div>')
            html += "</div>"
    return html


def _link(url: str) -> str:
    """메일엔 '확인하기' 링크 하나만. 열리는 페이지에서 그림·글을 보고 승인/반려 버튼(POST)을 누름
    (메일 앱·보안 검사가 링크를 미리 열어도 승인되지 않게 — 링크(GET)는 보기만)."""
    from html import escape

    return (f'<a href="{escape(url)}" style="display:block;text-align:center;font-size:18px;font-weight:800;'
            f'text-decoration:none;padding:14px 0;margin:16px 0;border-radius:12px;border:2px solid #3B3640;'
            f'background:#8A6BD8;color:#fff">확인하기 →</a>')


def send_preview_email(state: dict) -> bool:
    import smtplib
    from email.message import EmailMessage
    from html import escape

    # 보내는 계정은 SNS 전용(SOCIAL_SMTP_*)을 먼저 씀 — 앱 피드백 메일(FEEDBACK_SMTP_*)을 같이 켜지 않게
    to = os.environ.get("SOCIAL_PREVIEW_MAIL_TO")
    user = os.environ.get("SOCIAL_SMTP_USER") or os.environ.get("FEEDBACK_SMTP_USER")
    password = os.environ.get("SOCIAL_SMTP_PASSWORD") or os.environ.get("FEEDBACK_SMTP_PASSWORD")
    if not to or not user or not password:
        print("[social] 미리보기 메일 설정 없음(SOCIAL_PREVIEW_MAIL_TO / SOCIAL_SMTP_*) — 건너뜀")
        return False
    key = state.get("key", state["date"])
    title = _about(state)
    plan = _post_plan(state)
    summary = _summary(plan)
    note = ("승인해야 올라가요" if require_approval() else "반려 안 하면 올라가요") + (" · 지금은 테스트(안 올라감)" if dry_run() else "")
    url = review_url(key)

    msg = EmailMessage()
    msg["Subject"] = (f"[SNS] {_day_label(state)} {title} — " + " / ".join(summary))[:150]
    msg["From"] = user
    msg["To"] = to
    lines = [f"{_day_label(state)} {title}", *summary, note, "",
             f"확인하기: {url}", "(그림·글 보고 거기서 승인/반려)"]
    msg.set_content("\n".join(lines))
    rows = "".join(f'<div style="font-size:17px;font-weight:700;padding:3px 0">{escape(x)}</div>' for x in summary)
    msg.add_alternative(
        f'<!doctype html><html><body style="margin:0;background:#F6F2E7">'
        f'<div style="max-width:600px;margin:0 auto;padding:18px 16px;font-family:-apple-system,Segoe UI,'
        f'Apple SD Gothic Neo,Malgun Gothic,sans-serif;color:#3B3640">'
        f'<div style="font-size:13px;color:#8A6BD8;font-weight:700">{escape(_day_label(state))} · {escape(title)}</div>'
        f'<div style="background:#fff;border:2px solid #3B3640;border-radius:12px;padding:10px 14px;margin-top:8px">'
        f'{rows}<div style="font-size:13px;color:#777;margin-top:4px">{escape(note)}</div></div>'
        f'{_link(url)}<div style="font-size:13px;color:#777;text-align:center;margin-top:-8px">'
        f'그림·글 보고 거기서 승인/반려</div>'
        f'</div></body></html>', subtype="html")
    host = os.environ.get("FEEDBACK_SMTP_HOST") or "smtp.gmail.com"
    port = int(os.environ.get("FEEDBACK_SMTP_PORT") or 587)
    with smtplib.SMTP(host, port, timeout=20) as smtp:
        smtp.starttls()
        smtp.login(user, password)
        smtp.send_message(msg)
    return True


def decide(key: str, approve: bool) -> dict | None:
    with _lock:
        state = load_state(key)
        if state is None:
            return None
        state["approved"] = approve
        state["decided_at"] = datetime.now(KST).isoformat()
        _save_state(state)
        return state


_STATUS_KO = {"pending": "대기", "posted": "게시됨", "skipped": "건너뜀", "failed": "실패"}


def review_html(state: dict, sig: str, do: str = "") -> str:
    """메일 링크로 여는 확인 페이지. 승인/반려는 버튼(POST)으로만 — 메일 앱이 링크를 미리 열어 봐도 승인되지 않게.
    do=approve|reject(메일의 [승인]/[반려]로 열었을 때)면 맨 위에 그 버튼 하나만 크게."""
    from html import escape

    if state["approved"] is True:
        decision = "✅ 승인됨"
    elif state["approved"] is False:
        decision = "⛔ 반려됨 (이번엔 안 올라가요)"
    else:
        decision = "⏳ 대기 중" + (" — 승인해야 올라가요" if require_approval() else " — 반려하지 않으면 예정대로 올라가요")
    key = state.get("key", state["date"])
    title = _about(state)
    summary = "".join(f"<div><b>{escape(x)}</b></div>" for x in _summary(_post_plan(state)))
    action = f"/social/review/{key}?sig={escape(sig)}"
    buttons = ""
    if any(p["status"] == "pending" for p in state["posts"].values()):
        buttons = (
            f'<form method="post" action="{action}&action=approve" style="display:inline">'
            f'<button style="background:#8A6BD8;color:#fff">승인</button></form> '
            f'<form method="post" action="{action}&action=reject" style="display:inline">'
            f'<button>반려(이번엔 안 올림)</button></form>'
        )
    top = buttons
    if buttons and state["approved"] is None and do in ("approve", "reject"):
        big = ("width:100%;font-size:22px;padding:18px 0;margin:12px 0 4px;"
               + ("background:#8A6BD8;color:#fff" if do == "approve" else "background:#fff;color:#3B3640"))
        label = "✅ 이대로 올리기" if do == "approve" else "⛔ 이번엔 안 올리기"
        other = "reject" if do == "approve" else "approve"
        top = (f'<form method="post" action="{action}&action={do}"><button style="{big}">{label}</button></form>'
               f'<div style="text-align:center;font-size:14px"><a href="{action}&do={other}" style="color:#777">'
               f'{"반려할래요" if do == "approve" else "승인할래요"}</a></div>')
    body = _plan_html(state, with_status=True)
    if state.get("empty"):
        body = "<p>이 기간엔 올릴 게 없어요(게임 화면이 안 바뀌었거나 커밋 없음).</p>"
    return f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>SNS 확인 {state['date']}</title>
<style>body{{font-family:-apple-system,"Segoe UI","Apple SD Gothic Neo","Malgun Gothic",sans-serif;max-width:600px;
margin:0 auto;padding:16px;color:#3B3640;background:#F6F2E7}}
button{{font-size:17px;font-weight:700;padding:12px 22px;border-radius:12px;border:2px solid #3B3640;margin:4px 0;
background:#fff;box-shadow:3px 3px 0 #3B3640}}</style></head><body>
<div style="font-size:13px;color:#8A6BD8;font-weight:700">{escape(_day_label(state))} · {escape(title)}</div>
<div style="background:#fff;border:2px solid #3B3640;border-radius:12px;padding:10px 14px;margin-top:8px;line-height:1.6">
{summary}<div style="font-size:14px;margin-top:4px">{decision}{' · 테스트(안 올라감)' if dry_run() else ''}</div></div>
<div>{top}</div>
{body}
<p>{buttons}</p>
</body></html>"""


# ---------- 토큰 ----------

def _tokens_path() -> Path:
    return media_root() / "tokens.json"


def _load_tokens() -> dict:
    p = _tokens_path()
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {}


def _save_tokens(tokens: dict) -> None:
    p = _tokens_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(tokens), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)


def get_token(service: str) -> str | None:
    """service: 'ig' | 'threads'. 저장된(갱신된) 토큰이 있으면 그걸, 없으면 환경변수."""
    saved = _load_tokens().get(service)
    env = os.environ.get("IG_ACCESS_TOKEN" if service == "ig" else "THREADS_ACCESS_TOKEN")
    # 환경변수를 새 토큰으로 바꿨으면(seed가 달라지면) 그걸 우선
    if saved and saved.get("seed") == _seed_hash(env):
        return saved["token"]
    return env


def _seed_hash(token: str | None) -> str:
    return hashlib.sha256((token or "").encode()).hexdigest()[:16]


REFRESH_URLS = {
    "ig": ("https://graph.instagram.com/refresh_access_token", "ig_refresh_token"),
    "threads": ("https://graph.threads.net/refresh_access_token", "th_refresh_token"),
}


def refresh_tokens_if_due(now: float | None = None) -> list[str]:
    """장기 토큰을 TOKEN_REFRESH_AFTER_DAYS마다 갱신. 갱신한 서비스 목록 반환."""
    now = now or time.time()
    tokens = _load_tokens()
    done = []
    for service, (url, grant) in REFRESH_URLS.items():
        env = os.environ.get("IG_ACCESS_TOKEN" if service == "ig" else "THREADS_ACCESS_TOKEN")
        if not env or (service == "ig" and not _ig_login_token(env)):
            continue  # 비즈니스 시스템 사용자 토큰(EAA…)은 만료가 없어 갱신하지 않음
        cur = tokens.get(service)
        if cur is None or cur.get("seed") != _seed_hash(env):
            # 처음 보는(새로 발급해 넣은) 환경변수 토큰: 지금을 기준으로 기록만 하고, 갱신은 주기가 됐을 때
            cur = tokens[service] = {"token": env, "seed": _seed_hash(env), "refreshed_at": now}
            _save_tokens(tokens)
        if now - cur.get("refreshed_at", 0) < TOKEN_REFRESH_AFTER_DAYS * 86400:
            continue
        token = cur["token"]
        if dry_run():
            print(f"[social] (dry-run) {service} 토큰 갱신 건너뜀")
            continue
        r = requests.get(url, params={"grant_type": grant, "access_token": token}, timeout=30)
        r.raise_for_status()
        new = r.json().get("access_token")
        if not new:
            raise RuntimeError(f"{service} 토큰 갱신 응답에 access_token 없음")
        tokens[service] = {"token": new, "seed": _seed_hash(env), "refreshed_at": now}
        _save_tokens(tokens)
        done.append(service)
    return done


# ---------- 게시 API ----------

def _ig_login_token(token: str) -> bool:
    """Instagram 로그인 토큰(IG…, 60일, ig_refresh_token으로 갱신)인지.
    아니면 통합 로그인(Facebook Login for Business)의 시스템 사용자 토큰(EAA…, 만료 없음) → graph.facebook.com."""
    return token.startswith("IG")


def _graph_ig(token: str) -> str:
    host = "graph.instagram.com" if _ig_login_token(token) else "graph.facebook.com"
    return f"https://{host}/{os.environ.get('IG_GRAPH_VERSION') or 'v23.0'}"


GRAPH_THREADS = "https://graph.threads.net/v1.0"


def _post(url: str, data: dict) -> dict:
    r = requests.post(url, data=data, timeout=60)
    if r.status_code >= 400:
        # 응답 본문에 토큰이 섞일 일은 없지만 길이는 자름
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
    return r.json()


def _wait_container(url: str, token: str, field: str, ok: str, fail: tuple[str, ...],
                    timeout: float = 300, interval: float = 5, sleep=time.sleep) -> None:
    deadline = time.monotonic() + timeout
    while True:
        r = requests.get(url, params={"fields": field, "access_token": token}, timeout=30)
        r.raise_for_status()
        status = r.json().get(field)
        if status == ok:
            return
        if status in fail:
            raise RuntimeError(f"미디어 처리 실패: {status} {r.json()}")
        if time.monotonic() > deadline:
            raise RuntimeError(f"미디어 처리 시간 초과(마지막 상태 {status})")
        sleep(interval)


def publish_instagram(kind: str, media, caption: str, sleep=time.sleep) -> str:
    """kind: 'image' | 'reel' | 'carousel'(media=이미지 URL 목록, 2~10장). 반환: 게시물 id."""
    user, token = os.environ.get("IG_USER_ID"), get_token("ig")
    if not user or not token:
        raise RuntimeError("IG_USER_ID / IG_ACCESS_TOKEN 없음")
    base = _graph_ig(token)
    data = {"caption": caption, "access_token": token}
    if kind == "story":  # 스토리는 캡션이 없음(비즈니스 계정만 API로 올릴 수 있음)
        data = {"media_type": "STORIES", "image_url": media, "access_token": token}
    elif kind == "image":
        data["image_url"] = media
    elif kind == "carousel":
        children = [_post(f"{base}/{user}/media",
                          {"image_url": u, "is_carousel_item": "true", "access_token": token})["id"] for u in media]
        for cid in children:
            _wait_container(f"{base}/{cid}", token, "status_code", "FINISHED", ("ERROR", "EXPIRED"),
                            timeout=120, sleep=sleep)
        data.update(media_type="CAROUSEL", children=",".join(children))
    else:
        data.update(media_type="REELS", video_url=media, share_to_feed="true")
    container = _post(f"{base}/{user}/media", data)["id"]
    _wait_container(f"{base}/{container}", token, "status_code", "FINISHED", ("ERROR", "EXPIRED"),
                    timeout=600 if kind == "reel" else 120, sleep=sleep)
    return _post(f"{base}/{user}/media_publish", {"creation_id": container, "access_token": token})["id"]


# Threads 주제 태그(글 하나에 하나). (사용자 요청 2026-11-28)
THREADS_TOPICS = {"devlog_threads": "게임개발", "episode_threads": "1인개발",
                  "promo_ko_threads": "자동화", "promo_en_threads": "automation",
                  "dailycut_threads": "생활정보"}


def publish_threads(image: str | None, text: str, sleep=time.sleep, topic: str | None = None) -> str:
    """image가 None이면 글만(TEXT). topic은 Threads 주제 태그."""
    user, token = os.environ.get("THREADS_USER_ID"), get_token("threads")
    if not user or not token:
        raise RuntimeError("THREADS_USER_ID / THREADS_ACCESS_TOKEN 없음")
    data = {"media_type": "IMAGE", "image_url": image} if image else {"media_type": "TEXT"}
    if topic:
        data["topic_tag"] = topic
    container = _post(f"{GRAPH_THREADS}/{user}/threads", {**data, "text": text, "access_token": token})["id"]
    _wait_container(f"{GRAPH_THREADS}/{container}", token, "status", "FINISHED", ("ERROR", "EXPIRED"),
                    timeout=120, sleep=sleep)
    return _post(f"{GRAPH_THREADS}/{user}/threads_publish", {"creation_id": container, "access_token": token})["id"]


def _publish(channel: str, state: dict) -> str:
    if dry_run():
        print(f"[social] (dry-run) {CHANNEL_LABELS[channel]} 게시 건너뜀: {state['dir']}")
        return "dry-run"
    if channel == "threads":
        return publish_threads(media_url(state, "card.png"), state["threads_text"])
    if channel == "ig_feed":
        return publish_instagram("image", media_url(state, "card.png"), state["caption"])
    if channel == "ig_story":
        return publish_instagram("story", media_url(state, "story.png"), "")
    if channel == "ig_reel":
        return publish_instagram("reel", media_url(state, "reel.mp4"), state["caption"])
    if channel == "devlog_threads":
        image = media_url(state, "slide1.png") if state.get("slides") else None
        return publish_threads(image, state["devlog_text"], topic=THREADS_TOPICS[channel])
    if channel == "episode_ig":
        if state["slides"] == 1:
            return publish_instagram("image", media_url(state, "slide1.png"), state["caption"])
        slides = [media_url(state, f"slide{i}.png") for i in range(1, state["slides"] + 1)]
        return publish_instagram("carousel", slides, state["caption"])
    if channel.startswith("promo_"):
        lang = channel.split("_")[1]
        image = media_url(state, f"{lang}.png")
        if channel.endswith("_ig"):
            return publish_instagram("image", image, state["promo"][lang]["caption"])
        return publish_threads(image, state["promo"][lang]["threads"], topic=THREADS_TOPICS[channel])
    if channel.startswith("dailycut_"):
        image = media_url(state, "dailycut.png")
        if channel.endswith("_ig"):
            return publish_instagram("image", image, state["dailycut"]["caption"])
        return publish_threads(image, state["dailycut"]["threads"], topic=THREADS_TOPICS[channel])
    if channel == "episode_threads":
        return publish_threads(media_url(state, "slide1.png"), state["threads_text"],
                               topic=THREADS_TOPICS[channel])
    raise ValueError(channel)


# ---------- 루프 한 번 ----------

_gen_failures: dict[str, tuple[int, datetime]] = {}  # key → (실패 횟수, 마지막 실패 시각)


def tick(get_issues, now: datetime | None = None) -> list[str]:
    """1분마다 호출. 해야 할 일(생성·메일·게시)을 하고 한 일 목록을 반환."""
    now = now or datetime.now(KST)
    date = now.strftime("%Y-%m-%d")
    did = _run_batch(date, "preview", ISSUEPOP_CHANNELS, lambda: generate(get_issues(), now=now), now, "",
                     auto=issuepop_auto())
    if devlog_enabled():
        did += _run_batch(f"devlog-{date}", "devlog_preview", DEVLOG_CHANNELS,
                          lambda: generate_devlog(now), now, "devlog_")
    if promo_enabled() and now.weekday() == promo_weekday():
        did += _run_batch(f"promo-{date}", "promo_preview", WEEKLY_CHANNELS, lambda: generate_promo(now), now, "promo_")
    return did


def _run_batch(key: str, preview: str, batch_channels: tuple, make, now: datetime, tag: str,
               auto: bool = False) -> list[str]:
    """한 묶음(이슈팝 하루치 / 개발 일지 하루치): 생성 → 미리보기 메일 → 승인 확인 → 채널별 시각에 게시.
    auto=True면 메일·승인 없이 게시(반려는 확인 페이지에서 여전히 가능)."""
    t = times()
    did: list[str] = []
    if now < _at(now, t[preview]):
        return did
    state = load_state(key)
    if state is None:
        active = [c for c in channels() if c in batch_channels]
        first_post = min((_at(now, t[c]) for c in active), default=_at(now, t[preview]))
        if now > first_post + timedelta(minutes=late_limit_minutes()):
            return did  # 오늘은 이미 너무 늦음(예: 서버가 하루 종일 꺼져 있다가 저녁에 켜짐)
        fails, last = _gen_failures.get(key, (0, None))
        if fails >= MAX_ATTEMPTS or (last and now - last < timedelta(minutes=GEN_RETRY_MINUTES)):
            return did  # 생성이 계속 실패하면 쉬었다가(GitHub 호출 제한 등), 3번 넘으면 그날은 포기
        try:
            state = make()
        except Exception:
            _gen_failures[key] = (fails + 1, now)
            raise
        _gen_failures.pop(key, None)
        did.append(f"{tag}generate")
    if not state["preview_sent"]:
        sent = False if (state.get("empty") or auto) else send_preview_email(state)
        with _lock:
            state = load_state(key)
            state["preview_sent"] = True  # 설정이 없어 못 보낸 경우도 다시 시도하지 않음
            _save_state(state)
        if sent:
            did.append(f"{tag}preview_mail")

    if state["approved"] is False:
        return did
    if require_approval() and not auto and state["approved"] is not True:
        return did

    for c in channels():
        if c not in state["posts"]:
            continue
        post = state["posts"][c]
        if post["status"] in ("posted", "skipped", "failed"):
            continue
        due = _at(now, t[c])
        if now < due:
            continue
        if now > due + timedelta(minutes=late_limit_minutes()):
            post.update(status="skipped", error="게시 시각에서 너무 늦음")
        elif threads_once_done(c):
            post.update(status="skipped", error="Threads는 한 번만(이후엔 직접 올림)")
        else:
            try:
                post["id"] = _publish(c, state)
                post["status"] = "posted"
                post["posted_at"] = now.isoformat()
                post["error"] = None
                did.append(c)
            except Exception as e:  # noqa: BLE001 - 다음 주기에 다시
                post["attempts"] += 1
                post["error"] = f"{type(e).__name__}: {e}"[:300]
                if post["attempts"] >= MAX_ATTEMPTS:
                    post["status"] = "failed"
                print(f"[social] {CHANNEL_LABELS[c]} 게시 실패({post['attempts']}회): {post['error']}")
        with _lock:
            fresh = load_state(key)
            fresh["posts"][c] = post
            _save_state(fresh)
            state = fresh
    return did
