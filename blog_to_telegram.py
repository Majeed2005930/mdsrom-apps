#!/usr/bin/env python3
"""
MDSROM Blogger -> Telegram Smart Sync (Posts + Pages + Popular Apps Filter)
- Fetches Blogger Posts (/feeds/posts/default) and Static Pages (/feeds/pages/default).
- Extracts apps embedded inside Blogger static pages and filters them strictly when
  POPULAR_APPS_ONLY=true to publish ONLY famous, most-downloaded & most-searched apps.
- Resizes images strictly into small square logos (64/72/96/128 px) via GitHub Pages
  OpenGraph summary cards so Telegram renders small logos only.
- Prevents duplicates via atomic blog_state.json.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import requests
from PIL import Image, ImageColor, ImageOps, UnidentifiedImageError
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

LANCZOS = getattr(Image, "Resampling", Image).LANCZOS
HTML_TAG_RE = re.compile(r"<[^>]+>")
IMG_SRC_RE = re.compile(r'<img[^>]+src=["\']([^"\']+)["\']', re.IGNORECASE)
APK_ANCHOR_RE = re.compile(
    r'<a[^>]+href=["\'](https?://[^"\']+\.apk(?:\?[^"\']*)?)["\'][^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
JS_OBJECT_RE = re.compile(r"\{[^{}]{20,2500}\}", re.DOTALL)

BAD_CONTENT_TYPES = (
    "text/html",
    "text/plain",
    "application/json",
    "application/xml",
    "text/xml",
    "application/xhtml",
    "image/svg",
)

# ==============================================================================
# POPULAR APPS FILTER (Allowlist + Exclusion Blocklist)
# ==============================================================================
EXCLUDED_APP_PATTERNS = (
    "icon pack",
    "iconpack",
    "sticker pack",
    "stickers",
    "live wallpaper",
    "wallpaper",
    "watch face",
    "watchface",
    "keyboard theme",
    "launcher theme",
    "font pack",
    "widget",
    "plugin",
    "add-on",
    "addon",
    "sample",
    "demo",
    "test app",
    "hello world",
    "template",
    "debug",
    "dummy",
    "deprecated",
    "unmaintained",
)

POPULAR_EN_KEYWORDS = (
    # Social & Messaging
    "whatsapp",
    "whatsapp business",
    "gbwhatsapp",
    "telegram",
    "telegram x",
    "nekogram",
    "plus messenger",
    "signal",
    "facebook",
    "facebook lite",
    "messenger",
    "instagram",
    "instapro",
    "tiktok",
    "snapchat",
    "twitter",
    "threads",
    "discord",
    "viber",
    "imo",
    "skype",
    "zoom",
    "google meet",
    "linkedin",
    "pinterest",
    "reddit",
    "truecaller",
    # Browsers & Downloaders
    "chrome",
    "google chrome",
    "firefox",
    "brave",
    "opera",
    "opera mini",
    "edge",
    "duckduckgo",
    "tor browser",
    "kiwi browser",
    "uc browser",
    "1dm",
    "adm",
    "seal",
    "newpipe",
    "libretube",
    "pipepipe",
    "snaptube",
    "vidmate",
    "tubemate",
    # Media, Video & Music
    "youtube",
    "youtube music",
    "revanced",
    "vanced",
    "vlc",
    "mx player",
    "kodi",
    "nova video player",
    "spotify",
    "soundcloud",
    "anghami",
    "shazam",
    "netflix",
    "shahid",
    "yacine tv",
    "drama live",
    "oscar tv",
    "stremio",
    "iptv smarters",
    "tivimate",
    # Photo, Video Editing & Design
    "capcut",
    "inshot",
    "kinemaster",
    "alight motion",
    "vn video",
    "picsart",
    "canva",
    "lightroom",
    "photoshop",
    "snapseed",
    "remini",
    "pixellab",
    "ibispaint",
    # VPN, Network & Ad-Blocking
    "wireguard",
    "openvpn",
    "hiddify",
    "v2ray",
    "v2rayng",
    "nekobox",
    "sing-box",
    "psiphon",
    "proton vpn",
    "protonvpn",
    "windscribe",
    "1.1.1.1",
    "cloudflare warp",
    "http injector",
    "http custom",
    "adguard",
    "blokada",
    "rethinkdns",
    "netguard",
    # Utilities, Files, Stores & System Tools
    "zarchiver",
    "rar",
    "mixplorer",
    "solid explorer",
    "cx file explorer",
    "mt manager",
    "files by google",
    "shareit",
    "xender",
    "localsend",
    "camscanner",
    "adobe acrobat",
    "wps office",
    "microsoft word",
    "microsoft excel",
    "microsoft office",
    "google drive",
    "google translate",
    "google maps",
    "gboard",
    "swiftkey",
    "keepassdx",
    "bitwarden",
    "aegis",
    "authenticator",
    "f-droid",
    "aurora store",
    "obtainium",
    "droid-ify",
    "apkmirror",
    "apkpure",
    "termux",
    "shizuku",
    "magisk",
    "kernelsu",
    "bugjaeger",
    "ladb",
    "activity launcher",
    "quickshortcutmaker",
    "cpu-z",
    "device info hw",
    "speedtest",
    "wifi analyzer",
    "macrodroid",
    "tasker",
    # AI & Productivity
    "chatgpt",
    "gemini",
    "claude",
    "deepseek",
    "perplexity",
    "copilot",
    "notion",
    "obsidian",
    # Islamic
    "quran",
    "muslim pro",
    "athkar",
    "ayat",
    # Top Games
    "pubg",
    "free fire",
    "minecraft",
    "roblox",
    "efootball",
    "fc mobile",
    "fifa",
    "subway surfers",
    "clash of clans",
    "call of duty",
    "gta",
    "dream league",
    "among us",
    "ludo",
)

POPULAR_AR_KEYWORDS = (
    "واتساب",
    "واتس اب",
    "تيليجرام",
    "تليجرام",
    "تلقرام",
    "فيسبوك",
    "فيس بوك",
    "ماسنجر",
    "انستقرام",
    "انستغرام",
    "تيك توك",
    "سناب شات",
    "يوتيوب",
    "كروم",
    "فايرفوكس",
    "ببجي",
    "فري فاير",
    "ماينكرافت",
    "كاب كات",
    "بيكسل لاب",
    "كانفا",
    "سايفون",
    "ياسين",
    "اوسكار",
    "أوسكار",
    "شاهد",
    "سبوتيفاي",
    "القرآن",
    "قرآن",
    "أذكار",
    "اذكار",
    "مواقيت الصلاة",
    "حصن المسلم",
    "تروكولر",
)

POPULAR_PACKAGE_TOKENS = (
    "com.whatsapp",
    "org.telegram",
    "com.facebook",
    "com.instagram",
    "com.zhiliaoapp.musically",
    "com.ss.android.ugc.trill",
    "com.snapchat",
    "com.twitter.android",
    "com.discord",
    "org.videolan.vlc",
    "com.mxtech.videoplayer",
    "org.xbmc.kodi",
    "com.google.android.youtube",
    "com.android.chrome",
    "org.mozilla.firefox",
    "com.brave.browser",
    "com.opera",
    "com.spotify",
    "com.termux",
    "com.topjohnwu.magisk",
    "moe.shizuku",
    "ru.zdevs.zarchiver",
    "com.rarlab.rar",
    "com.wireguard",
    "com.v2ray",
    "app.hiddify",
    "com.adguard",
    "com.canva",
    "com.picsart",
    "com.lemon.lvoverseas",
    "com.openai.chatgpt",
    "com.tencent.ig",
    "com.dts.freefire",
    "com.mojang.minecraftpe",
    "com.aurora.store",
    "org.fdroid.fdroid",
)


def _compile_word_patterns(keywords: tuple[str, ...] | list[str]) -> list[re.Pattern[str]]:
    return [
        re.compile(r"(?<![a-z0-9])" + re.escape(kw.lower()) + r"(?![a-z0-9])", re.IGNORECASE)
        for kw in keywords
        if kw.strip()
    ]


EXCLUDED_RES = _compile_word_patterns(EXCLUDED_APP_PATTERNS)
POPULAR_EN_RES = _compile_word_patterns(POPULAR_EN_KEYWORDS)


def is_popular_app(item: dict[str, Any], extra_keywords: list[str] | None = None) -> bool:
    """Returns True if an extracted app matches the curated popular/most-searched catalog."""
    if item.get("kind") != "page_app":
        return True

    title = str(item.get("title", "")).strip()
    apk_url = str(item.get("apk_url", "")).strip()
    haystack = f"{title} {apk_url}".lower()

    # 1) Reject obvious junk, packs, wallpapers, plugins, demos
    for bad_re in EXCLUDED_RES:
        if bad_re.search(title):
            return False

    # 2) Check custom user keywords from blog_sync.yml (EXTRA_POPULAR_KEYWORDS)
    if extra_keywords:
        for kw in extra_keywords:
            k = kw.strip().lower()
            if k and k in haystack:
                return True

    # 3) Check famous Android package identifiers in title/APK URL
    for pkg in POPULAR_PACKAGE_TOKENS:
        if pkg in haystack:
            return True

    # 4) Check Arabic popular names
    for ar_kw in POPULAR_AR_KEYWORDS:
        if ar_kw in title:
            return True

    # 5) Check English famous app names with strict word boundaries
    for pat in POPULAR_EN_RES:
        if pat.search(title) or pat.search(apk_url):
            return True

    return False


# ==============================================================================
# 1. HELPERS & LOGGING
# ==============================================================================
def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


def _env_float(name: str, default: float, minimum: float = 0.5) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, float(raw))
    except ValueError:
        return default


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
        allowed_methods=frozenset({"GET", "HEAD"}),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=16, pool_maxsize=16)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    session.headers.update({"User-Agent": "Mozilla/5.0 (compatible; MDSROMBlogSync/3.1)"})
    return session


def load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"initialized": True, "last_checked": "", "published_posts": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("published_posts"), dict):
            data.setdefault("initialized", True)
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"initialized": True, "last_checked": "", "published_posts": {}}


def save_state(path: Path, state: dict[str, Any]) -> None:
    state["last_checked"] = utc_now_iso()
    tmp = path.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def clean_text(raw_html: str, max_len: int = 240) -> str:
    if not raw_html:
        return ""
    stripped = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw_html, flags=re.IGNORECASE | re.DOTALL)
    text = HTML_TAG_RE.sub(" ", stripped)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    if max_len > 0 and len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def valid_http_url(url: str, base_url: str = "") -> str:
    u = url.strip()
    if not u or "${" in u or u.startswith("data:") or u.startswith("javascript:"):
        return ""
    if u.startswith("//"):
        u = "https:" + u
    elif not u.startswith(("http://", "https://")) and base_url:
        u = urljoin(base_url, u)
    parsed = urlparse(u)
    return u if parsed.scheme in {"http", "https"} and parsed.netloc else ""


# ==============================================================================
# 2. BLOGGER FEED FETCHER (POSTS + PAGES) & EMBEDDED PAGE APPS EXTRACTOR
# ==============================================================================
def fetch_blogger_feed(
    blog_url: str,
    feed_type: str,
    session: requests.Session,
    logger: logging.Logger,
    page_size: int = 150,
    max_pages: int = 40,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    start_index = 1
    total_reported: int | None = None
    kind = "page" if feed_type == "pages" else "post"

    for page_num in range(1, max_pages + 1):
        feed_url = (
            f"{blog_url.rstrip('/')}/feeds/{feed_type}/default"
            f"?alt=json&max-results={page_size}&start-index={start_index}"
        )
        try:
            resp = session.get(feed_url, timeout=25)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed fetching Blogger %s feed (page %d): %s", feed_type, page_num, exc)
            break

        feed = payload.get("feed", {})
        if total_reported is None:
            raw_total = feed.get("openSearch$totalResults", {}).get("$t")
            if raw_total is not None and str(raw_total).isdigit():
                total_reported = int(raw_total)

        entries = feed.get("entry", [])
        if not isinstance(entries, list) or not entries:
            break

        for entry in entries:
            entry_id = str(entry.get("id", {}).get("$t", "")).strip()
            title = html.unescape(str(entry.get("title", {}).get("$t", "")).strip())
            if not entry_id or not title or entry_id in seen_ids:
                continue
            seen_ids.add(entry_id)

            item_url = ""
            for link in entry.get("link", []):
                if isinstance(link, dict) and link.get("rel") == "alternate" and link.get("href"):
                    item_url = str(link["href"]).strip()
                    break
            if not item_url:
                item_url = blog_url

            raw_html = str(entry.get("content", {}).get("$t") or entry.get("summary", {}).get("$t") or "")
            excerpt = clean_text(raw_html, max_len=240)

            categories: list[str] = []
            for cat in entry.get("category", []):
                if isinstance(cat, dict) and cat.get("term"):
                    term = str(cat["term"]).strip()
                    if term and term not in categories:
                        categories.append(term)

            image_url = ""
            thumb = entry.get("media$thumbnail", {})
            if isinstance(thumb, dict) and thumb.get("url"):
                image_url = re.sub(r"/s\d+(-c)?/", "/s320/", str(thumb["url"]).strip())
            if not image_url and raw_html:
                m = IMG_SRC_RE.search(raw_html)
                if m:
                    image_url = valid_http_url(m.group(1), item_url)

            published_at = str(entry.get("published", {}).get("$t", "")).strip()

            items.append(
                {
                    "id": entry_id,
                    "kind": kind,
                    "title": title,
                    "url": item_url,
                    "apk_url": "",
                    "version": "",
                    "excerpt": excerpt,
                    "categories": categories[:4],
                    "image_url": image_url,
                    "raw_html": raw_html,
                    "published_at": published_at,
                }
            )

        logger.info("Blogger %s page %d: %d entries (collected: %d)", feed_type, page_num, len(entries), len(items))
        start_index += len(entries)
        if len(entries) < page_size:
            break
        if total_reported is not None and len(items) >= total_reported:
            break

    return items


def _extract_js_field(block: str, keys: tuple[str, ...]) -> str:
    for key in keys:
        pat = rf'(?:["\']?{re.escape(key)}["\']?\s*:\s*)(["\'])((?:\\.|(?!\1).)*)\1'
        m = re.search(pat, block, re.IGNORECASE)
        if m:
            val = m.group(2).replace(r"\/", "/").strip()
            if val and "${" not in val:
                return html.unescape(val)
    return ""


def extract_embedded_apps_from_page(page_item: dict[str, Any]) -> list[dict[str, Any]]:
    raw_html = page_item.get("raw_html", "")
    if not raw_html or (".apk" not in raw_html.lower() and "apk" not in raw_html.lower()):
        return []

    page_url = page_item["url"]
    page_title = page_item["title"]
    found_apps: list[dict[str, Any]] = []
    seen_apks: set[str] = set()

    for match in JS_OBJECT_RE.finditer(raw_html):
        block = match.group(0)
        apk_raw = _extract_js_field(block, ("apk", "apk_url", "download", "download_url", "direct", "direct_url"))
        apk_url = valid_http_url(apk_raw, page_url)
        if not apk_url:
            continue
        if ".apk" not in apk_url.lower() and "/download" not in apk_url.lower():
            continue
        if apk_url in seen_apks:
            continue

        name = _extract_js_field(block, ("name", "title", "app_name", "label"))
        if not name or len(name) < 2:
            continue

        seen_apks.add(apk_url)
        version = _extract_js_field(block, ("ver", "version", "v"))
        category = _extract_js_field(block, ("cat", "category", "section")) or page_title
        summary = _extract_js_field(block, ("summary", "desc", "description", "about"))
        icon_url = valid_http_url(_extract_js_field(block, ("icon", "icon_url", "logo", "image", "img")), page_url)

        app_id = "page_app:" + hashlib.sha256(apk_url.encode("utf-8")).hexdigest()[:16]
        found_apps.append(
            {
                "id": app_id,
                "kind": "page_app",
                "title": name,
                "url": page_url,
                "apk_url": apk_url,
                "version": version,
                "excerpt": clean_text(summary, 200),
                "categories": [category],
                "image_url": icon_url or page_item.get("image_url", ""),
                "published_at": page_item.get("published_at", ""),
            }
        )

    for m in APK_ANCHOR_RE.finditer(raw_html):
        apk_url = valid_http_url(m.group(1), page_url)
        if not apk_url or apk_url in seen_apks:
            continue
        seen_apks.add(apk_url)

        anchor_text = clean_text(m.group(2), 90)
        if not anchor_text or anchor_text.lower() in {"download", "apk", "تحميل", "تحميل التطبيق", "تحميل مباشر"}:
            fname = Path(urlparse(apk_url).path).stem
            anchor_text = re.sub(r"[_-]+", " ", fname).strip() or page_title

        window_start = max(0, m.start() - 600)
        window_end = min(len(raw_html), m.end() + 200)
        img_m = IMG_SRC_RE.search(raw_html[window_start:window_end])
        icon_url = valid_http_url(img_m.group(1), page_url) if img_m else page_item.get("image_url", "")

        app_id = "page_app:" + hashlib.sha256(apk_url.encode("utf-8")).hexdigest()[:16]
        found_apps.append(
            {
                "id": app_id,
                "kind": "page_app",
                "title": anchor_text,
                "url": page_url,
                "apk_url": apk_url,
                "version": "",
                "excerpt": f"تطبيق متوفر داخل صفحة: {page_title}",
                "categories": [page_title],
                "image_url": icon_url,
                "published_at": page_item.get("published_at", ""),
            }
        )

    return found_apps


# ==============================================================================
# 3. SMALL SQUARE LOGO PROCESSOR & GITHUB PAGES PREVIEW CARD BUILDER
# ==============================================================================
class SmallLogoBuilder:
    def __init__(
        self,
        previews_dir: Path,
        pages_base_url: str,
        icon_size: int,
        site_name: str,
        channel_tag: str,
        session: requests.Session,
    ) -> None:
        self.previews_dir = previews_dir
        self.icons_dir = previews_dir / "icons"
        self.icons_dir.mkdir(parents=True, exist_ok=True)
        self.pages_base_url = pages_base_url.rstrip("/")
        self.icon_size = icon_size
        self.site_name = site_name
        self.channel_tag = channel_tag
        self.session = session

    @staticmethod
    def _slug(item_id: str) -> str:
        return hashlib.sha256(item_id.encode("utf-8")).hexdigest()[:16]

    def _download_and_resize_logo(self, image_url: str, out_path: Path) -> bool:
        if out_path.exists() and out_path.stat().st_size > 0:
            return True
        if not image_url or not image_url.startswith(("http://", "https://")):
            return False

        try:
            resp = self.session.get(image_url, timeout=14, stream=True)
            if resp.status_code != 200:
                return False
            ctype = resp.headers.get("Content-Type", "").lower().split(";")[0].strip()
            if any(ctype.startswith(bad) for bad in BAD_CONTENT_TYPES):
                return False

            buf = io.BytesIO()
            total = 0
            for chunk in resp.iter_content(chunk_size=16_384):
                if not chunk:
                    continue
                total += len(chunk)
                if total > 8 * 1024 * 1024:
                    return False
                buf.write(chunk)
            raw = buf.getvalue()
            if len(raw) < 64:
                return False
            head = raw[:128].lstrip().lower()
            if head.startswith((b"<!doctype html", b"<html", b"<svg", b"<?xml")):
                return False

            bg_rgb = ImageColor.getrgb("#F3F4F6")
            with Image.open(io.BytesIO(raw)) as src:
                if getattr(src, "is_animated", False):
                    src.seek(0)
                src = ImageOps.exif_transpose(src)
                if src.width < 16 or src.height < 16:
                    return False
                rgba = src.convert("RGBA")
                rgba.thumbnail((self.icon_size, self.icon_size), LANCZOS)
                canvas = Image.new("RGBA", (self.icon_size, self.icon_size), (*bg_rgb, 255))
                canvas.alpha_composite(
                    rgba, ((self.icon_size - rgba.width) // 2, (self.icon_size - rgba.height) // 2)
                )
                tmp = out_path.with_suffix(".png.tmp")
                canvas.convert("RGB").save(tmp, format="PNG", optimize=True, compress_level=9)
                tmp.replace(out_path)
            return True
        except (requests.RequestException, UnidentifiedImageError, OSError, ValueError):
            return False

    def prepare_item_card(self, item: dict[str, Any]) -> tuple[str, str]:
        slug = self._slug(item["id"])
        icon_path = self.icons_dir / f"{slug}_{self.icon_size}.png"
        has_logo = self._download_and_resize_logo(item.get("image_url", ""), icon_path)
        if not has_logo:
            return "", ""

        rel_dir = self.previews_dir.as_posix().strip("/")
        public_icon_url = f"{self.pages_base_url}/{rel_dir}/icons/{icon_path.name}"
        html_path = self.previews_dir / f"{slug}.html"
        preview_page_url = f"{self.pages_base_url}/{rel_dir}/{html_path.name}"

        og_title = item["title"]
        if item.get("version"):
            og_title = f"{og_title} v{item['version'].lstrip('vV')}"
        og_desc = item.get("excerpt") or f"{self.site_name} • {self.channel_tag}"
        redirect_url = item.get("apk_url") or item["url"]
        e = html.escape

        html_doc = f"""<!doctype html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{e(og_title)} | {e(self.channel_tag)}</title>
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="{e(self.site_name)}">
  <meta property="og:title" content="{e(og_title)}">
  <meta property="og:description" content="{e(og_desc[:180])}">
  <meta property="og:url" content="{e(preview_page_url, quote=True)}">
  <meta property="og:image" content="{e(public_icon_url, quote=True)}">
  <meta property="og:image:type" content="image/png">
  <meta property="og:image:width" content="{self.icon_size}">
  <meta property="og:image:height" content="{self.icon_size}">
  <meta name="twitter:card" content="summary">
  <meta name="twitter:title" content="{e(og_title)}">
  <meta name="twitter:description" content="{e(og_desc[:180])}">
  <meta name="twitter:image" content="{e(public_icon_url, quote=True)}">
  <meta http-equiv="refresh" content="0; url={e(redirect_url, quote=True)}">
</head>
<body style="font-family:sans-serif;background:#0d121e;color:#f8fafc;text-align:center;padding:32px">
  <img src="{e(public_icon_url, quote=True)}" width="{self.icon_size}" height="{self.icon_size}" alt="{e(og_title)}" style="border-radius:14px">
  <h2>{e(og_title)}</h2>
  <p><a href="{e(redirect_url, quote=True)}" style="color:#d4af37">الانتقال إلى الموقع</a></p>
</body>
</html>
"""
        tmp_html = html_path.with_suffix(".html.tmp")
        tmp_html.write_text(html_doc, encoding="utf-8")
        tmp_html.replace(html_path)
        return preview_page_url, public_icon_url


# ==============================================================================
# 4. MESSAGE FORMATTING & TELEGRAM SENDER (SMALL LOGO ONLY)
# ==============================================================================
def format_message(item: dict[str, Any], site_name: str, channel_tag: str) -> str:
    e = html.escape
    kind = item["kind"]

    if kind == "page_app":
        header = f"🔥 <b>تطبيق شهير من {e(site_name)}</b>"
        icon = "📱"
    elif kind == "page":
        header = f"📂 <b>صفحة على موقع {e(site_name)}</b>"
        icon = "🧭"
    else:
        header = f"📰 <b>مقال من موقع {e(site_name)}</b>"
        icon = "📌"

    lines: list[str] = [
        header,
        "━━━━━━━━━━━━━━━━━━━━",
        f"{icon} <b>{e(item['title'])}</b>",
    ]

    if item.get("version"):
        lines.append(f"⚙️ <b>الإصدار:</b> <code>{e(item['version'])}</code>")

    if item.get("categories"):
        cats = " • ".join(e(c) for c in item["categories"])
        lines.append(f"🏷 <b>القسم:</b> {cats}")

    if item.get("excerpt"):
        lines.extend(["", f"📝 {e(item['excerpt'])}"])

    links: list[str] = []
    if item.get("apk_url"):
        links.append(f'⬇️ <a href="{e(item["apk_url"], quote=True)}">تحميل التطبيق مباشر</a>')
    if item.get("url"):
        label = "فتح الصفحة في الموقع" if kind in {"page", "page_app"} else "قراءة المقال كاملاً"
        links.append(f'🌐 <a href="{e(item["url"], quote=True)}">{label}</a>')

    if links:
        lines.extend(["", "  |  ".join(links)])

    lines.append(f"\n#{re.sub(r'[^A-Za-z0-9_]', '', channel_tag)} #MDSROM")
    text = "\n".join(lines)
    return (text[:3900].rstrip() + "…") if len(text) > 3950 else text


def build_keyboard(item: dict[str, Any]) -> dict[str, Any]:
    buttons: list[dict[str, str]] = []
    if item.get("apk_url"):
        buttons.append({"text": "⬇️ تحميل التطبيق", "url": item["apk_url"]})
    if item.get("url"):
        btn_label = "🌐 فتح الصفحة" if item["kind"] in {"page", "page_app"} else "🌐 فتح المقال في الموقع"
        buttons.append({"text": btn_label, "url": item["url"]})
    return {"inline_keyboard": [buttons]} if buttons else {"inline_keyboard": []}


def wait_for_pages_urls(
    session: requests.Session, urls: list[str], max_wait: int, logger: logging.Logger
) -> bool:
    targets = [u for u in urls if u.startswith(("http://", "https://"))]
    if not targets:
        return True
    deadline = time.monotonic() + max_wait
    attempt = 0
    while time.monotonic() < deadline:
        attempt += 1
        ready = True
        for u in targets:
            try:
                r = session.get(u, timeout=10, headers={"Cache-Control": "no-cache"})
                if r.status_code != 200:
                    ready = False
                    break
            except requests.RequestException:
                ready = False
                break
        if ready:
            logger.info("GitHub Pages small-logo previews are LIVE (attempt %d).", attempt)
            return True
        logger.info("Waiting for GitHub Pages deployment (attempt %d)...", attempt)
        time.sleep(5)
    logger.warning("Timed out waiting %ds for GitHub Pages previews.", max_wait)
    return False


def send_small_logo_post(
    bot_token: str,
    channel_id: str,
    item: dict[str, Any],
    html_text: str,
    preview_page_url: str,
    pages_ready: bool,
    session: requests.Session,
) -> int | None:
    api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    chosen_preview_url = (
        preview_page_url
        if (preview_page_url and pages_ready)
        else (item["url"] if item.get("url") else "")
    )

    payload: dict[str, Any] = {
        "chat_id": channel_id,
        "text": html_text,
        "parse_mode": "HTML",
        "link_preview_options": (
            {
                "is_disabled": False,
                "url": chosen_preview_url,
                "prefer_small_media": True,
                "show_above_text": True,
            }
            if chosen_preview_url
            else {"is_disabled": True}
        ),
    }
    kb = build_keyboard(item)
    if kb["inline_keyboard"]:
        payload["reply_markup"] = kb

    for attempt in range(1, 4):
        resp = session.post(api_url, json=payload, timeout=20)
        body = resp.json()
        if body.get("ok"):
            return body.get("result", {}).get("message_id")
        if body.get("error_code") == 429:
            wait_s = min(int(body.get("parameters", {}).get("retry_after", 5)) + 1, 60)
            logging.getLogger("mdsrom.blog_sync").warning("Telegram 429 rate limit; sleeping %ds.", wait_s)
            time.sleep(wait_s)
            continue
        if attempt == 3:
            raise RuntimeError(f"Telegram API error {body.get('error_code')}: {body.get('description')}")
        time.sleep(2 * attempt)
    raise RuntimeError("Telegram sendMessage failed.")


# ==============================================================================
# 5. MAIN ENTRYPOINT
# ==============================================================================
def main() -> int:
    parser = argparse.ArgumentParser(description="MDSROM Blogger Smart Sync (Popular Apps Only)")
    parser.add_argument("--prepare-only", action="store_true", help="Build small-logo preview pages only")
    args = parser.parse_args()

    blog_url = os.getenv("BLOG_URL", "https://majeedalgwdi.blogspot.com").strip()
    pages_base_url = os.getenv("PAGES_BASE_URL", "https://majeed2005930.github.io/mdsrom-apps").strip()
    site_name = os.getenv("SITE_NAME", "MDSROM Global Hub").strip()
    channel_tag = os.getenv("CHANNEL_TAG", "MAJEEDSOFT").strip()
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    channel_id = os.getenv("TELEGRAM_CHANNEL_ID", "").strip()
    mode = os.getenv("SYNC_MODE", "live").strip().lower()
    include_pages = _env_bool("INCLUDE_PAGES", True)
    include_page_apps = _env_bool("INCLUDE_PAGE_APPS", True)
    popular_apps_only = _env_bool("POPULAR_APPS_ONLY", True)
    extra_keywords = [
        k.strip() for k in os.getenv("EXTRA_POPULAR_KEYWORDS", "").split(",") if k.strip()
    ]
    publish_old_posts = _env_bool("PUBLISH_OLD_POSTS", True)
    batch_size = _env_int("BATCH_SIZE", 20, minimum=1)
    icon_size = _env_int("ICON_SIZE", 96, minimum=48)
    if icon_size not in (64, 72, 96, 128):
        icon_size = 96
    delay_seconds = _env_float("DELAY_SECONDS", 3.5, minimum=1.0)
    pages_wait_seconds = _env_int("PAGES_WAIT_SECONDS", 150, minimum=15)
    state_file = Path(os.getenv("BLOG_STATE_FILE", "blog_state.json"))
    previews_dir = Path(os.getenv("BLOG_PREVIEWS_DIR", "blog_previews"))

    logger = setup_logging(bot_token)
    if mode == "live" and not args.prepare_only and (not bot_token or not channel_id):
        raise SystemExit("ERROR: TELEGRAM_BOT_TOKEN and TELEGRAM_CHANNEL_ID must be set in Secrets.")

    session = build_session()
    state = load_state(state_file)
    published_map: dict[str, Any] = state["published_posts"]

    posts = fetch_blogger_feed(blog_url, "posts", session, logger)
    pages = fetch_blogger_feed(blog_url, "pages", session, logger) if include_pages else []

    page_apps: list[dict[str, Any]] = []
    raw_page_apps_count = 0
    excluded_apps_count = 0

    if include_page_apps and pages:
        for pg in pages:
            extracted = extract_embedded_apps_from_page(pg)
            if not extracted:
                continue
            raw_page_apps_count += len(extracted)
            if popular_apps_only:
                kept = [a for a in extracted if is_popular_app(a, extra_keywords)]
                excluded_apps_count += len(extracted) - len(kept)
                logger.info(
                    "Page '%s': %d extracted -> kept %d popular, excluded %d unpopular.",
                    pg["title"],
                    len(extracted),
                    len(kept),
                    len(extracted) - len(kept),
                )
                page_apps.extend(kept)
            else:
                logger.info("Extracted %d embedded app(s) from page '%s'.", len(extracted), pg["title"])
                page_apps.extend(extracted)

    all_items = list(reversed(posts)) + list(reversed(pages)) + page_apps
    logger.info(
        "Collected -> Posts: %d | Pages: %d | Popular Apps: %d (Excluded: %d) | Total: %d",
        len(posts),
        len(pages),
        len(page_apps),
        excluded_apps_count,
        len(all_items),
    )

    if not all_items:
        if mode == "live" and not args.prepare_only:
            save_state(state_file, state)
        return 0

    def _is_already_published(item_id: str) -> bool:
        entry = published_map.get(item_id)
        if not isinstance(entry, dict):
            return False
        if publish_old_posts and entry.get("seeded") is True:
            return False
        return True

    pending = [it for it in all_items if not _is_already_published(it["id"])]
    total_pending = len(pending)
    if not pending:
        logger.info("All %d eligible site items are already published. Nothing pending.", len(all_items))
        if mode == "live" and not args.prepare_only:
            save_state(state_file, state)
        return 0

    batch = pending[:batch_size]
    logo_builder = SmallLogoBuilder(previews_dir, pages_base_url, icon_size, site_name, channel_tag, session)

    prepared: list[tuple[dict[str, Any], str, str]] = []
    logos_ready = 0
    for it in batch:
        preview_url, icon_url = logo_builder.prepare_item_card(it)
        if preview_url:
            logos_ready += 1
        prepared.append((it, preview_url, icon_url))

    if args.prepare_only:
        logger.info("Prepare-only complete: built %d small-logo preview card(s) for batch of %d.", logos_ready, len(batch))
        return 0

    pages_ready = True
    if mode == "live":
        probe_urls: list[str] = []
        for _, p_url, i_url in reversed(prepared):
            if p_url and i_url:
                probe_urls = [p_url, i_url]
                break
        if probe_urls:
            pages_ready = wait_for_pages_urls(session, probe_urls, pages_wait_seconds, logger)

    published_now = 0
    failed_now = 0

    for idx, (item, preview_url, _) in enumerate(prepared, start=1):
        html_text = format_message(item, site_name, channel_tag)
        if mode == "test":
            logger.info(
                "[TEST %d/%d] (%s) %s | small_logo=%s",
                idx,
                len(prepared),
                item["kind"],
                item["title"],
                bool(preview_url),
            )
            published_now += 1
            continue

        try:
            msg_id = send_small_logo_post(
                bot_token, channel_id, item, html_text, preview_url, pages_ready, session
            )
            published_map[item["id"]] = {
                "kind": item["kind"],
                "title": item["title"],
                "url": item["url"],
                "apk_url": item.get("apk_url", ""),
                "message_id": msg_id,
                "has_small_logo": bool(preview_url),
                "published_at": utc_now_iso(),
            }
            state["initialized"] = True
            save_state(state_file, state)
            published_now += 1
            logger.info("[%d/%d] Published (%s): %s (msg_id=%s)", idx, len(prepared), item["kind"], item["title"], msg_id)
            if idx < len(prepared):
                time.sleep(delay_seconds)
        except Exception as exc:  # noqa: BLE001
            failed_now += 1
            logger.error("[%d/%d] Failed '%s': %s", idx, len(prepared), item["title"], exc)

    remaining = max(0, total_pending - published_now)
    print(
        f"""
============================================================
    MDSROM WEBSITE -> TELEGRAM SMART SYNC REPORT
============================================================
Popular Filter     : {"ON" if popular_apps_only else "OFF"}
Posts Found        : {len(posts)}
Static Pages Found : {len(pages)}
Page Apps Scanned  : {raw_page_apps_count}
Popular Apps Kept  : {len(page_apps)}
Excluded Unpopular : {excluded_apps_count}
Small Logos Built  : {logos_ready} ({icon_size}x{icon_size}px)
Published This Run : {published_now}
Failed This Run    : {failed_now}
Remaining Pending  : {remaining}
============================================================
"""
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
