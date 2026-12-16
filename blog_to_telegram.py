#!/usr/bin/env python3
"""
MDSROM Blogger -> Telegram Auto-Publisher
Watches https://majeedalgwdi.blogspot.com/ via Blogger JSON Feed and automatically
publishes every newly published post to the MAJEEDSOFT Telegram channel.
Completely isolated from telegram_publisher.py (uses its own blog_state.json).
"""

from __future__ import annotations

import html
import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

HTML_TAG_RE = re.compile(r"<[^>]+>")
IMG_SRC_RE = re.compile(r'<img[^>]+src=["\']([^"\']+)["\']', re.IGNORECASE)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class SecretMaskFilter(logging.Filter):
    def __init__(self, secret: str) -> None:
        super().__init__()
        self.secret = secret

    def filter(self, record: logging.LogRecord) -> bool:
        if self.secret:
            msg = record.getMessage()
            if self.secret in msg:
                record.msg = msg.replace(self.secret, "***REDACTED***")
                record.args = ()
        return True


def setup_logging(secret: str) -> logging.Logger:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s", "%H:%M:%S"))
    handler.addFilter(SecretMaskFilter(secret))
    root.handlers.clear()
    root.addHandler(handler)
    return logging.getLogger("mdsrom.blog_sync")


def build_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=1.0,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    session.headers.update({"User-Agent": "Mozilla/5.0 (compatible; MDSROMBlogSync/1.0)"})
    return session


def load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"initialized": False, "last_checked": "", "published_posts": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("published_posts"), dict):
            data.setdefault("initialized", True)
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"initialized": False, "last_checked": "", "published_posts": {}}


def save_state(path: Path, state: dict[str, Any]) -> None:
    state["last_checked"] = utc_now_iso()
    tmp = path.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def clean_excerpt(raw_html: str, max_len: int = 260) -> str:
    if not raw_html:
        return ""
    text = HTML_TAG_RE.sub(" ", raw_html)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def fetch_blogger_posts(blog_url: str, max_results: int, session: requests.Session) -> list[dict[str, Any]]:
    feed_url = f"{blog_url.rstrip('/')}/feeds/posts/default?alt=json&max-results={max_results}"
    resp = session.get(feed_url, timeout=20)
    resp.raise_for_status()
    payload = resp.json()

    entries = payload.get("feed", {}).get("entry", [])
    if not isinstance(entries, list):
        return []

    posts: list[dict[str, Any]] = []
    for entry in entries:
        post_id = str(entry.get("id", {}).get("$t", "")).strip()
        title = html.unescape(str(entry.get("title", {}).get("$t", "")).strip())
        if not post_id or not title:
            continue

        # Find canonical post URL
        post_url = ""
        for link in entry.get("link", []):
            if isinstance(link, dict) and link.get("rel") == "alternate" and link.get("href"):
                post_url = str(link["href"]).strip()
                break
        if not post_url:
            post_url = blog_url

        raw_body = (
            entry.get("summary", {}).get("$t")
            or entry.get("content", {}).get("$t")
            or ""
        )
        excerpt = clean_excerpt(str(raw_body), max_len=260)

        categories: list[str] = []
        for cat in entry.get("category", []):
            if isinstance(cat, dict) and cat.get("term"):
                term = str(cat["term"]).strip()
                if term and term not in categories:
                    categories.append(term)

        # Extract post cover image (media$thumbnail or first <img> in content)
        image_url = ""
        thumb = entry.get("media$thumbnail", {})
        if isinstance(thumb, dict) and thumb.get("url"):
            # Upgrade Blogger's tiny /s72-c/ thumbnail to clean resolution
            image_url = re.sub(r"/s\d+(-c)?/", "/s640/", str(thumb["url"]).strip())
        if not image_url and raw_body:
            m = IMG_SRC_RE.search(str(raw_body))
            if m:
                image_url = m.group(1).strip()

        published_at = str(entry.get("published", {}).get("$t", "")).strip()

        posts.append(
            {
                "id": post_id,
                "title": title,
                "url": post_url,
                "excerpt": excerpt,
                "categories": categories[:4],
                "image_url": image_url,
                "published_at": published_at,
            }
        )

    return posts


def format_blog_message(post: dict[str, Any], site_name: str, channel_tag: str) -> str:
    e = html.escape
    lines: list[str] = [
        f"🆕 <b>موضوع جديد على موقع {e(site_name)}</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"📌 <b>{e(post['title'])}</b>",
    ]

    if post["categories"]:
        cats = " • ".join(e(c) for c in post["categories"])
        lines.append(f"🏷 <b>الأقسام:</b> {cats}")

    if post["excerpt"]:
        lines.extend(["", f"📝 {e(post['excerpt'])}"])

    lines.extend(
        [
            "",
            f'🔗 <a href="{e(post["url"], quote=True)}">فتح الموضوع كاملاً في الموقع</a>',
            f"\n#{re.sub(r'[^A-Za-z0-9_]', '', channel_tag)} #MDSROM",
        ]
    )
    text = "\n".join(lines)
    return (text[:990].rstrip() + "…") if len(text) > 1000 else text


def send_telegram_post(
    bot_token: str,
    channel_id: str,
    post: dict[str, Any],
    html_text: str,
    post_style: str,
    session: requests.Session,
) -> int | None:
    api_base = f"https://api.telegram.org/bot{bot_token}"
    keyboard = {
        "inline_keyboard": [
            [{"text": "🌐 فتح الموضوع في الموقع", "url": post["url"]}]
        ]
    }

    def _post(method: str, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{api_base}/{method}"
        for attempt in range(1, 4):
            resp = session.post(url, json=payload, timeout=20)
            body = resp.json()
            if body.get("ok"):
                return body
            if body.get("error_code") == 429:
                wait_s = min(int(body.get("parameters", {}).get("retry_after", 5)) + 1, 60)
                time.sleep(wait_s)
                continue
            if attempt == 3:
                raise RuntimeError(f"Telegram {method} error {body.get('error_code')}: {body.get('description')}")
            time.sleep(2 * attempt)
        raise RuntimeError(f"Telegram {method} failed.")

    # Photo cover style (if selected and image exists)
    if post_style == "photo_post" and post["image_url"].startswith(("http://", "https://")):
        try:
            res = _post(
                "sendPhoto",
                {
                    "chat_id": channel_id,
                    "photo": post["image_url"],
                    "caption": html_text,
                    "parse_mode": "HTML",
                    "reply_markup": keyboard,
                },
            )
            return res.get("result", {}).get("message_id")
        except RuntimeError:
            pass  # Fall back safely to link_preview message

    # Compact link preview style (default: small media thumbnail next to link & title)
    res = _post(
        "sendMessage",
        {
            "chat_id": channel_id,
            "text": html_text,
            "parse_mode": "HTML",
            "link_preview_options": {
                "is_disabled": False,
                "url": post["url"],
                "prefer_small_media": True,
                "show_above_text": True,
            },
            "reply_markup": keyboard,
        },
    )
    return res.get("result", {}).get("message_id")


def main() -> int:
    blog_url = os.getenv("BLOG_URL", "https://majeedalgwdi.blogspot.com").strip()
    site_name = os.getenv("SITE_NAME", "MDSROM Global Hub").strip()
    channel_tag = os.getenv("CHANNEL_TAG", "MAJEEDSOFT").strip()
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    channel_id = os.getenv("TELEGRAM_CHANNEL_ID", "").strip()
    mode = os.getenv("SYNC_MODE", "live").strip().lower()
    post_style = os.getenv("POST_STYLE", "link_preview").strip().lower()
    first_run_count = max(0, int(os.getenv("FIRST_RUN_PUBLISH_COUNT", "1").strip() or "1"))
    max_results = max(5, int(os.getenv("MAX_FEED_RESULTS", "25").strip() or "25"))
    state_file = Path(os.getenv("BLOG_STATE_FILE", "blog_state.json"))

    logger = setup_logging(bot_token)
    if mode == "live" and (not bot_token or not channel_id):
        raise SystemExit("ERROR: TELEGRAM_BOT_TOKEN and TELEGRAM_CHANNEL_ID must be set in Secrets.")

    session = build_session()
    state = load_state(state_file)

    posts = fetch_blogger_posts(blog_url, max_results=max_results, session=session)
    logger.info("Fetched %d posts from %s", len(posts), blog_url)
    if not posts:
        save_state(state_file, state)
        return 0

    # First-run protection: avoid flooding channel with all old blog posts at once
    if not state.get("initialized"):
        logger.info(
            "First run detected: seeding older posts and publishing only the newest %d post(s).",
            first_run_count,
        )
        posts_to_publish = posts[:first_run_count]
        posts_to_seed = posts[first_run_count:]
        for old_post in posts_to_seed:
            state["published_posts"][old_post["id"]] = {
                "title": old_post["title"],
                "url": old_post["url"],
                "seeded": True,
                "recorded_at": utc_now_iso(),
            }
        state["initialized"] = True
        if mode == "live":
            save_state(state_file, state)
    else:
        posts_to_publish = [p for p in posts if p["id"] not in state["published_posts"]]

    if not posts_to_publish:
        logger.info("No new blog posts found since last check.")
        if mode == "live":
            save_state(state_file, state)
        return 0

    # Publish oldest-to-newest so channel order matches site order
    published_now = 0
    for post in reversed(posts_to_publish):
        html_text = format_blog_message(post, site_name, channel_tag)
        if mode == "test":
            logger.info("[TEST MODE] Would publish: %s (%s)", post["title"], post["url"])
            published_now += 1
            continue

        try:
            msg_id = send_telegram_post(bot_token, channel_id, post, html_text, post_style, session)
            state["published_posts"][post["id"]] = {
                "title": post["title"],
                "url": post["url"],
                "message_id": msg_id,
                "published_at": utc_now_iso(),
            }
            save_state(state_file, state)
            published_now += 1
            logger.info("Published new site post to Telegram: %s (msg_id=%s)", post["title"], msg_id)
            time.sleep(3)
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed publishing '%s': %s", post["title"], exc)

    logger.info("Blog sync finished. Newly published: %d | Total tracked: %d", published_now, len(state["published_posts"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
