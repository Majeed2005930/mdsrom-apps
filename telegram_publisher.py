#!/usr/bin/env python3
"""
MDSROM Telegram Publisher PRO (100% Mandatory App Logo Edition)
- Guarantees a crisp visible app logo on EVERY post using a 7-layer icon resolver:
  1) JSON icon fields -> 2) Aptoide API v7 -> 3) Apple iTunes API (512px) ->
  4) GitHub repo icons -> 5) Google Play Store -> 6) Official website / Google S2 Favicon ->
  7) Branded Monogram Logo fallback (0 missing icons guaranteed).
- Default delivery mode `compact_card` uploads a slim 640x128 luxury header bar with
  the small 88x88 app logo directly via sendPhoto (100% immune to Telegram link-preview failures).
- Fixes `apk_direct` sendDocument thumbnails using official `attach://thumb_attach` syntax,
  falling back to `compact_card` (sendPhoto) for large APKs (>48MB).
- Fixes `web_card` by removing meta-refresh redirect and serving 256x256 OG PNGs.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import logging
import os
import py_compile
import re
import sys
import tempfile
import time
import unittest
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock
from urllib.parse import urljoin, urlparse

import requests
from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

LANCZOS = getattr(Image, "Resampling", Image).LANCZOS
PACKAGE_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z0-9_]+)+$")
GITHUB_REPO_RE = re.compile(r"https?://(?:www\.)?github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)")
HTML_TAG_RE = re.compile(r"<[^>]+>")
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
NON_ALNUM_SPACE_RE = re.compile(r"[^a-z0-9\u0600-\u06FF]+")

IMAGE_FIELD_CANDIDATES = (
    "icon",
    "icon_url",
    "iconUrl",
    "icon_link",
    "image",
    "image_url",
    "imageUrl",
    "img",
    "logo",
    "logo_url",
    "logoUrl",
    "thumb",
    "thumbnail",
    "avatar",
    "icons",
    "graphic",
    "featureGraphic",
)

BAD_CONTENT_TYPES = (
    "text/html",
    "text/plain",
    "application/json",
    "application/xml",
    "text/xml",
    "application/xhtml",
    "image/svg",
)

FALLBACK_PALETTE = (
    (37, 99, 235),
    (16, 185, 129),
    (217, 119, 6),
    (124, 58, 237),
    (225, 29, 72),
    (8, 145, 178),
    (79, 70, 229),
    (234, 88, 12),
)

# ==============================================================================
# STRICT POPULAR APPS ALLOWLIST (OPTIONAL WHEN USING apps.json)
# ==============================================================================
STRICT_BLOCKED_TERMS = (
    "plugin",
    "add-on",
    "addon",
    "extension",
    "theme",
    "skin",
    "icon pack",
    "iconpack",
    "sticker",
    "wallpaper",
    "watchface",
    "watch face",
    "widget",
    "companion",
    "helper",
    "unlocker",
    "donate",
    "pro key",
    "license key",
    "debug",
    "nightly",
    "canary",
    "alpha",
    "demo",
    "sample",
    "test",
    "legacy",
    "deprecated",
    "unmaintained",
)

STRICT_POPULAR_PACKAGES: frozenset[str] = frozenset(
    {
        "com.whatsapp",
        "com.whatsapp.w4b",
        "org.telegram.messenger",
        "org.thunderdog.challegram",
        "org.thoughtcrime.securesms",
        "com.facebook.katana",
        "com.facebook.lite",
        "com.facebook.orca",
        "com.instagram.android",
        "com.zhiliaoapp.musically",
        "com.snapchat.android",
        "com.twitter.android",
        "com.discord",
        "com.imo.android.imoim",
        "com.truecaller",
        "com.android.chrome",
        "org.mozilla.firefox",
        "com.brave.browser",
        "com.opera.browser",
        "com.opera.mini.native",
        "com.duckduckgo.mobile.android",
        "com.dv.adm",
        "idm.internet.download.manager",
        "com.junkfood.seal",
        "com.google.android.youtube",
        "app.revanced.manager.flutter",
        "org.schabi.newpipe",
        "com.github.libretube",
        "org.videolan.vlc",
        "com.mxtech.videoplayer.ad",
        "org.xbmc.kodi",
        "com.spotify.music",
        "com.shazam.android",
        "net.mbc.shahid",
        "com.lemon.lvoverseas",
        "com.camerasideas.instashot",
        "com.picsart.studio",
        "com.canva.editor",
        "com.imaginstudio.imagetools.pixellab",
        "com.niksoftware.snapseed",
        "com.bigwinepot.nwdn.international",
        "app.hiddify.com",
        "com.v2ray.ang",
        "moe.nb4a",
        "com.wireguard.android",
        "com.psiphon3",
        "ch.protonvpn.android",
        "com.cloudflare.onedotonedotonedotone",
        "com.adguard.android",
        "org.adaway",
        "com.openai.chatgpt",
        "com.deepseek.chat",
        "ru.zdevs.zarchiver",
        "com.rarlab.rar",
        "com.lenovo.anyshare.gps",
        "org.localsend.localsend_app",
        "com.intsig.camscanner",
        "cn.wps.moffice_eng",
        "com.google.android.apps.translate",
        "com.termux",
        "moe.shizuku.privileged.api",
        "com.topjohnwu.magisk",
        "com.aurora.store",
        "dev.imranr.obtainium",
        "org.zwanoo.android.speedtest",
        "com.cpuid.cpu_z",
        "com.quran.labs.androidquran",
        "com.kiloo.subwaysurf",
        "com.mojang.minecraftpe",
        "com.roblox.client",
    }
)


def _norm_label(text: str) -> str:
    return NON_ALNUM_SPACE_RE.sub(" ", text.lower()).strip()


def is_strictly_popular_app(app: "AppRecord", extra_allowed: tuple[str, ...] = ()) -> bool:
    pkg = app.package.strip().lower()
    raw_id = app.app_id.strip().lower()
    name_en_low = app.name_en.strip().lower()
    name_en_norm = _norm_label(app.name_en)

    for bad in STRICT_BLOCKED_TERMS:
        if re.search(r"(?<![a-z0-9])" + re.escape(bad) + r"(?![a-z0-9])", name_en_low):
            return False

    if extra_allowed:
        for entry in extra_allowed:
            e_raw = entry.strip().lower()
            if e_raw and (pkg == e_raw or raw_id == e_raw or name_en_norm == _norm_label(e_raw)):
                return True

    return pkg in STRICT_POPULAR_PACKAGES or raw_id in STRICT_POPULAR_PACKAGES


# ==============================================================================
# 1. CONFIGURATION
# ==============================================================================
def _env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


def _env_float(name: str, default: float, minimum: float = 0.0) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, float(raw))
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class PublisherConfig:
    project_name: str = "MDSROM Global Hub"
    channel_title: str = "MAJEEDSOFT"
    hub_fallback_url: str = "https://majeedalgwdi.blogspot.com/"
    apps_source: str = "popular_apps.json"
    pages_base_url: str = "https://majeed2005930.github.io/mdsrom-apps"

    bot_token: str = ""
    channel_id: str = ""

    publish_mode: str = "test"          # "test" | "live"
    display_mode: str = "compact_card"  # "compact_card" | "apk_direct" | "web_card" | "icon_photo"
    batch_size: int = 15
    delay_seconds: float = 3.5
    pages_wait_seconds: int = 120

    strict_popular_only: bool = False
    republish_on_update: bool = True
    republish_missing_logos: bool = True
    mandatory_logo: bool = True
    extra_popular_apps: tuple[str, ...] = ()

    max_apk_mb: int = 48
    apk_download_timeout: int = 45
    apk_upload_timeout: int = 150

    icon_size: int = 128
    icon_format: str = "PNG"
    icon_quality: int = 90
    icon_bg_color: str = "#FFFFFF"
    max_image_bytes: int = 8 * 1024 * 1024
    http_timeout: int = 12
    enable_external_icon_lookup: bool = True

    state_file: Path = Path("telegram_state.json")
    missing_icons_file: Path = Path("missing_icons.json")
    cache_dir: Path = Path(".cache/icons")
    cards_cache_dir: Path = Path(".cache/cards")
    previews_dir: Path = Path("tg_previews")

    @classmethod
    def from_env(cls) -> "PublisherConfig":
        icon_size = _env_int("ICON_SIZE", 128, minimum=64)
        if icon_size not in (64, 72, 96, 128, 256):
            icon_size = 128

        publish_mode = os.getenv("PUBLISH_MODE", "test").strip().lower()
        if publish_mode not in {"test", "live"}:
            publish_mode = "test"

        display_mode = os.getenv("DISPLAY_MODE", "compact_card").strip().lower()
        if display_mode not in {"compact_card", "apk_direct", "web_card", "icon_photo"}:
            display_mode = "compact_card"

        icon_format = os.getenv("ICON_FORMAT", "PNG").strip().upper()
        if icon_format not in {"PNG", "JPEG"}:
            icon_format = "PNG"

        max_apk_mb = min(_env_int("MAX_APK_MB", 48, minimum=5), 49)
        extra_tuple = tuple(x.strip() for x in os.getenv("EXTRA_POPULAR_APPS", "").split(",") if x.strip())

        apps_source = os.getenv("APPS_JSON_URL", "popular_apps.json").strip()
        default_pages_base = "https://majeed2005930.github.io/mdsrom-apps"

        return cls(
            apps_source=apps_source,
            pages_base_url=os.getenv("PAGES_BASE_URL", default_pages_base).strip().rstrip("/"),
            bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
            channel_id=os.getenv("TELEGRAM_CHANNEL_ID", "").strip(),
            publish_mode=publish_mode,
            display_mode=display_mode,
            batch_size=_env_int("BATCH_SIZE", 15, minimum=1),
            delay_seconds=_env_float("DELAY_SECONDS", 3.5, minimum=0.5),
            pages_wait_seconds=_env_int("PAGES_WAIT_SECONDS", 120, minimum=10),
            strict_popular_only=_env_bool("STRICT_POPULAR_ONLY", False),
            republish_on_update=_env_bool("REPUBLISH_ON_UPDATE", True),
            republish_missing_logos=_env_bool("REPUBLISH_MISSING_LOGOS", True),
            mandatory_logo=_env_bool("MANDATORY_LOGO", True),
            extra_popular_apps=extra_tuple,
            max_apk_mb=max_apk_mb,
            apk_download_timeout=_env_int("APK_DOWNLOAD_TIMEOUT", 45, minimum=10),
            apk_upload_timeout=_env_int("APK_UPLOAD_TIMEOUT", 150, minimum=30),
            icon_size=icon_size,
            icon_format=icon_format,
            icon_quality=_env_int("ICON_QUALITY", 90, minimum=60),
            icon_bg_color=os.getenv("ICON_BG_COLOR", "#FFFFFF").strip() or "#FFFFFF",
            http_timeout=_env_int("HTTP_TIMEOUT", 12, minimum=3),
            enable_external_icon_lookup=_env_bool("ENABLE_EXTERNAL_ICON_LOOKUP", True),
            state_file=Path(os.getenv("STATE_FILE", "telegram_state.json")),
            missing_icons_file=Path(os.getenv("MISSING_ICONS_FILE", "missing_icons.json")),
            cache_dir=Path(os.getenv("ICON_CACHE_DIR", ".cache/icons")),
            cards_cache_dir=Path(os.getenv("CARD_CACHE_DIR", ".cache/cards")),
            previews_dir=Path(os.getenv("PREVIEWS_DIR", "tg_previews")),
        )


# ==============================================================================
# 2. LOGGING & HTTP SESSION
# ==============================================================================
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


def setup_logging(secret: str, verbose: bool = False) -> logging.Logger:
    level = logging.DEBUG if verbose else logging.INFO
    root = logging.getLogger()
    root.setLevel(level)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s", "%H:%M:%S")
    )
    handler.addFilter(SecretMaskFilter(secret))
    root.handlers.clear()
    root.addHandler(handler)
    return logging.getLogger("mdsrom.publisher")


def build_http_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=1.0,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET", "HEAD"}),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=20, pool_maxsize=20)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    session.headers.update({"Accept-Encoding": "gzip, deflate"})
    return session


# ==============================================================================
# 3. ATOMIC STATE & UPDATE MANAGER
# ==============================================================================
def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, path)


class StateManager:
    SCHEMA_VERSION = 3

    def __init__(self, state_file: Path, missing_icons_file: Path) -> None:
        self.state_file = state_file
        self.missing_icons_file = missing_icons_file
        self.state: dict[str, Any] = self._load_state()
        self.missing_icons: dict[str, Any] = self._load_missing_icons()

    def _default_state(self) -> dict[str, Any]:
        return {
            "schema_version": self.SCHEMA_VERSION,
            "last_updated": utc_now_iso(),
            "published": {},
            "failed": {},
        }

    def _load_state(self) -> dict[str, Any]:
        if not self.state_file.exists():
            return self._default_state()
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            backup = self.state_file.with_suffix(".corrupt.bak")
            logging.getLogger("mdsrom.state").error("Corrupt state (%s). Backing up to %s.", exc, backup)
            try:
                os.replace(self.state_file, backup)
            except OSError:
                pass
            return self._default_state()

        state = self._default_state()
        if isinstance(raw, list):
            for item in raw:
                if item:
                    state["published"][str(item)] = {"migrated": True}
        elif isinstance(raw, dict):
            if isinstance(raw.get("published"), dict):
                state["published"].update(raw["published"])
            if isinstance(raw.get("failed"), dict):
                state["failed"].update(raw["failed"])
        return state

    def _load_missing_icons(self) -> dict[str, Any]:
        if not self.missing_icons_file.exists():
            return {"last_updated": utc_now_iso(), "count": 0, "apps": {}}
        try:
            raw = json.loads(self.missing_icons_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("apps"), dict):
                return raw
        except (OSError, json.JSONDecodeError):
            pass
        return {"last_updated": utc_now_iso(), "count": 0, "apps": {}}

    def needs_publish(
        self,
        app_id: str,
        current_version: str,
        republish_on_update: bool,
        republish_missing_logos: bool = True,
    ) -> tuple[bool, bool]:
        """Returns (should_publish, is_update)."""
        prev = self.state["published"].get(app_id)
        if not prev:
            return True, False
        if not isinstance(prev, dict):
            return False, False
        if republish_missing_logos and prev.get("has_icon") is False:
            return True, False
        if republish_on_update:
            prev_ver = str(prev.get("version", "")).strip()
            curr_ver = current_version.strip()
            if curr_ver and prev_ver and curr_ver != prev_ver:
                return True, True
        return False, False

    def published_count(self) -> int:
        return len(self.state["published"])

    def mark_published(
        self,
        app_id: str,
        name: str,
        version: str,
        message_id: int | None,
        has_icon: bool,
        display_mode: str,
        apk_uploaded: bool = False,
        is_update: bool = False,
        logo_source: str = "",
        persist: bool = True,
    ) -> None:
        self.state["published"][app_id] = {
            "name": name,
            "version": version,
            "message_id": message_id,
            "has_icon": has_icon,
            "logo_source": logo_source,
            "apk_uploaded": apk_uploaded,
            "display_mode": display_mode,
            "last_was_update": is_update,
            "published_at": utc_now_iso(),
        }
        self.state["failed"].pop(app_id, None)
        self.state["last_updated"] = utc_now_iso()
        if persist:
            self.save_state()

    def mark_failed(self, app_id: str, name: str, error: str, persist: bool = True) -> None:
        prev = self.state["failed"].get(app_id, {})
        self.state["failed"][app_id] = {
            "name": name,
            "attempts": int(prev.get("attempts", 0)) + 1,
            "last_error": error[:300],
            "last_attempt": utc_now_iso(),
        }
        self.state["last_updated"] = utc_now_iso()
        if persist:
            self.save_state()

    def record_missing_icon(
        self, app_id: str, name: str, package: str, checked_urls: list[str], reason: str
    ) -> None:
        self.missing_icons["apps"][app_id] = {
            "name": name,
            "package": package,
            "checked_urls": checked_urls[:5],
            "reason": reason[:200],
            "recorded_at": utc_now_iso(),
        }
        self.missing_icons["count"] = len(self.missing_icons["apps"])
        self.missing_icons["last_updated"] = utc_now_iso()

    def clear_missing_icon(self, app_id: str) -> None:
        if app_id in self.missing_icons["apps"]:
            self.missing_icons["apps"].pop(app_id, None)
            self.missing_icons["count"] = len(self.missing_icons["apps"])
            self.missing_icons["last_updated"] = utc_now_iso()

    def save_state(self) -> None:
        _atomic_write_json(self.state_file, self.state)

    def save_missing_icons(self) -> None:
        _atomic_write_json(self.missing_icons_file, self.missing_icons)


# ==============================================================================
# 4. 7-LAYER MANDATORY LOGO RESOLVER, COMPACT CARD & THUMBNAIL BUILDER
# ==============================================================================
@dataclass
class IconResult:
    success: bool
    icon_path: Path | None = None
    og_icon_path: Path | None = None
    thumb_jpg_path: Path | None = None
    card_path: Path | None = None
    preview_page_path: Path | None = None
    preview_page_url: str = ""
    public_icon_url: str = ""
    source_url: str = ""
    is_monogram_fallback: bool = False
    downloaded: bool = False
    resized: bool = False
    from_cache: bool = False
    width: int = 0
    height: int = 0
    file_size: int = 0
    checked_urls: list[str] = field(default_factory=list)
    error: str = ""


class ImageProcessor:
    def __init__(self, config: PublisherConfig, session: requests.Session) -> None:
        self.config = config
        self.session = session
        self.base_url = (
            config.apps_source.rsplit("/", 1)[0] + "/"
            if config.apps_source.startswith(("http://", "https://"))
            else ""
        )
        self.config.cache_dir.mkdir(parents=True, exist_ok=True)
        self.config.cards_cache_dir.mkdir(parents=True, exist_ok=True)
        self.public_icons_dir = self.config.previews_dir / "icons"
        if self.config.display_mode == "web_card":
            self.public_icons_dir.mkdir(parents=True, exist_ok=True)

        self._font_title = self._load_font(bold=True, size=25)
        self._font_sub = self._load_font(bold=False, size=16)
        self._font_badge = self._load_font(bold=True, size=13)
        self._font_monogram = self._load_font(bold=True, size=104)

    @staticmethod
    def _load_font(bold: bool, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        candidates = (
            [
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
                "C:/Windows/Fonts/arialbd.ttf",
                "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
            ]
            if bold
            else [
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
                "C:/Windows/Fonts/arial.ttf",
                "/System/Library/Fonts/Supplemental/Arial.ttf",
            ]
        )
        for font_path in candidates:
            if Path(font_path).exists():
                try:
                    return ImageFont.truetype(font_path, size=size)
                except OSError:
                    continue
        try:
            return ImageFont.load_default(size=size)
        except TypeError:
            return ImageFont.load_default()

    @staticmethod
    def _app_slug(app_id: str) -> str:
        return hashlib.sha256(app_id.encode("utf-8")).hexdigest()[:16]

    def _normalize_url(self, raw_url: str) -> str | None:
        url = raw_url.strip()
        if not url or url.startswith("data:") or len(url) < 4:
            return None
        if url.startswith("//"):
            url = "https:" + url
        elif not url.startswith(("http://", "https://")):
            if self.base_url:
                url = urljoin(self.base_url, url)
            else:
                return None
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return None
        return url

    def extract_json_icon_urls(self, raw_app: dict[str, Any]) -> list[str]:
        found: list[str] = []

        def _collect(value: Any) -> None:
            if isinstance(value, str):
                norm = self._normalize_url(value)
                if norm and norm not in found:
                    found.append(norm)
            elif isinstance(value, list):
                for item in value:
                    _collect(item)
            elif isinstance(value, dict):
                for pref_key in ("en-US", "en", "ar", "url", "src", "href", "default", "icon"):
                    if pref_key in value:
                        _collect(value[pref_key])
                for v in value.values():
                    _collect(v)

        lower_map = {k.lower(): v for k, v in raw_app.items()}
        for key in IMAGE_FIELD_CANDIDATES:
            if key.lower() in lower_map:
                _collect(lower_map[key.lower()])
        return found

    def _discover_aptoide_icon(self, package_name: str) -> str | None:
        if not package_name or not PACKAGE_RE.match(package_name):
            return None
        try:
            resp = self.session.get(
                "https://ws75.aptoide.com/api/7/app/getMeta",
                params={"package_name": package_name},
                timeout=self.config.http_timeout,
            )
            if resp.status_code == 200:
                payload = resp.json()
                icon = str(payload.get("data", {}).get("icon", "")).strip()
                if icon.startswith(("http://", "https://")):
                    return icon
        except (requests.RequestException, ValueError):
            pass
        return None

    def _discover_itunes_icon(self, display_name: str) -> str | None:
        clean_name = re.sub(r"\([^)]*\)", "", display_name).strip()
        if not clean_name or len(clean_name) < 2:
            return None
        try:
            resp = self.session.get(
                "https://itunes.apple.com/search",
                params={"term": clean_name, "entity": "software", "limit": "5"},
                timeout=self.config.http_timeout,
            )
            if resp.status_code != 200:
                return None
            results = resp.json().get("results", [])
            target_norm = _norm_label(clean_name)
            first_word = target_norm.split()[0] if target_norm else ""
            for item in results:
                track = _norm_label(str(item.get("trackName", "")))
                if not track:
                    continue
                if track == target_norm or (first_word and len(first_word) >= 4 and first_word in track):
                    art = str(item.get("artworkUrl512") or item.get("artworkUrl100") or "").strip()
                    if art.startswith("http"):
                        return art.replace("100x100bb", "512x512bb")
        except (requests.RequestException, ValueError):
            pass
        return None

    def _discover_google_play_icon(self, package_name: str) -> str | None:
        if not package_name or not PACKAGE_RE.match(package_name):
            return None
        url = f"https://play.google.com/store/apps/details?id={package_name}&hl=en&gl=US"
        try:
            resp = self.session.get(
                url,
                timeout=self.config.http_timeout,
                headers={"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36"},
            )
            if resp.status_code != 200:
                return None
            chunk = resp.text[:250_000]
            m = re.search(
                r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
                chunk,
                re.IGNORECASE,
            ) or re.search(
                r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
                chunk,
                re.IGNORECASE,
            )
            if m:
                icon_url = m.group(1).strip()
                if "play-lh.googleusercontent.com" in icon_url or "lh3.googleusercontent.com" in icon_url:
                    return re.sub(r"=w\d+-h\d+.*", "=s256", icon_url)
        except requests.RequestException:
            return None
        return None

    def _discover_github_icons(self, urls: list[str]) -> list[str]:
        candidates: list[str] = []
        for url in urls:
            if not url:
                continue
            m = GITHUB_REPO_RE.search(url)
            if not m:
                continue
            owner, repo = m.group(1), m.group(2).removesuffix(".git")
            for branch in ("main", "master"):
                for rel in (
                    "fastlane/metadata/android/en-US/images/icon.png",
                    "app/src/main/ic_launcher-playstore.png",
                    "icon.png",
                    "logo.png",
                ):
                    candidates.append(f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{rel}")
            candidates.append(f"https://github.com/{owner}.png?size=256")
            break
        return candidates

    def _discover_website_favicons(self, official_url: str) -> list[str]:
        norm = self._normalize_url(official_url)
        if not norm:
            return []
        domain = urlparse(norm).netloc
        if not domain or any(skip in domain for skip in ("play.google.com", "github.com")):
            return []
        return [f"https://www.google.com/s2/favicons?sz=256&domain={domain}"]

    def _download_and_validate_image(self, url: str) -> tuple[bytes | None, str]:
        try:
            resp = self.session.get(
                url,
                timeout=self.config.http_timeout,
                stream=True,
                headers={"User-Agent": "Mozilla/5.0 (compatible; MDSROMBot/3.0)"},
            )
        except requests.RequestException as exc:
            return None, f"network_error:{type(exc).__name__}"

        if resp.status_code != 200:
            return None, f"http_{resp.status_code}"

        ctype = resp.headers.get("Content-Type", "").lower().split(";")[0].strip()
        if any(ctype.startswith(bad) for bad in BAD_CONTENT_TYPES):
            return None, f"invalid_content_type:{ctype}"

        buf = io.BytesIO()
        total = 0
        try:
            for chunk in resp.iter_content(chunk_size=16_384):
                if not chunk:
                    continue
                total += len(chunk)
                if total > self.config.max_image_bytes:
                    return None, "file_too_large"
                buf.write(chunk)
        except requests.RequestException as exc:
            return None, f"stream_error:{type(exc).__name__}"

        raw = buf.getvalue()
        if len(raw) < 64:
            return None, "empty_or_tiny_payload"

        head_sample = raw[:128].lstrip().lower()
        if head_sample.startswith((b"<!doctype html", b"<html", b"<head", b"<svg", b"<?xml")):
            return None, "html_or_svg_payload"

        try:
            with Image.open(io.BytesIO(raw)) as probe:
                probe.verify()
            with Image.open(io.BytesIO(raw)) as probe2:
                w, h = probe2.size
                if w < 16 or h < 16:
                    return None, f"too_small:{w}x{h}"
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            return None, f"corrupt_image:{type(exc).__name__}"

        return raw, "ok"

    def process_image_bytes(self, raw_bytes: bytes, output_path: Path, target_size: int) -> tuple[int, int, int]:
        bg_rgb = ImageColor.getrgb(self.config.icon_bg_color)
        with Image.open(io.BytesIO(raw_bytes)) as src:
            if getattr(src, "is_animated", False):
                src.seek(0)
            src = ImageOps.exif_transpose(src)
            rgba = src.convert("RGBA")
            rgba.thumbnail((target_size, target_size), LANCZOS)

            canvas = Image.new("RGBA", (target_size, target_size), (*bg_rgb, 255))
            canvas.alpha_composite(
                rgba, ((target_size - rgba.width) // 2, (target_size - rgba.height) // 2)
            )
            final_rgb = canvas.convert("RGB")
            output_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_out = output_path.with_suffix(output_path.suffix + ".tmp")
            final_rgb.save(tmp_out, format="PNG", optimize=True, compress_level=9)
            tmp_out.replace(output_path)

        return target_size, target_size, output_path.stat().st_size

    def generate_branded_monogram_icon(self, display_name: str, output_path: Path, target_size: int = 256) -> tuple[int, int, int]:
        """Layer-7 mandatory logo generator so 0% of apps ever lack a crisp logo."""
        words = [w for w in re.findall(r"[A-Za-z0-9]+", display_name) if w]
        if len(words) >= 2:
            initials = (words[0][0] + words[1][0]).upper()
        elif words:
            initials = words[0][:2].upper()
        else:
            initials = "AP"

        digest = int(hashlib.md5(display_name.encode("utf-8")).hexdigest()[:8], 16)
        base_color = FALLBACK_PALETTE[digest % len(FALLBACK_PALETTE)]

        img = Image.new("RGB", (target_size, target_size), base_color)
        draw = ImageDraw.Draw(img)
        pad = max(10, target_size // 16)
        draw.rounded_rectangle(
            [(pad, pad), (target_size - pad, target_size - pad)],
            radius=target_size // 5,
            outline=(255, 255, 255),
            width=max(4, target_size // 42),
        )

        font = self._load_font(bold=True, size=int(target_size * 0.42))
        bbox = draw.textbbox((0, 0), initials, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text(
            ((target_size - tw) // 2 - bbox[0], (target_size - th) // 2 - bbox[1]),
            initials,
            fill=(255, 255, 255),
            font=font,
        )

        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_out = output_path.with_suffix(".png.tmp")
        img.save(tmp_out, format="PNG", optimize=True)
        tmp_out.replace(output_path)
        return target_size, target_size, output_path.stat().st_size

    def build_telegram_thumbnail(self, app_id: str, icon_path: Path) -> Path:
        slug = self._app_slug(app_id)
        thumb_path = self.config.cache_dir / f"{slug}_thumb_128.jpg"
        with Image.open(icon_path) as ic:
            rgb = ic.convert("RGB").resize((128, 128), LANCZOS)
            thumb_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_thumb = thumb_path.with_suffix(".jpg.tmp")
            rgb.save(tmp_thumb, format="JPEG", quality=88, optimize=True)
            tmp_thumb.replace(thumb_path)
        return thumb_path

    def build_compact_card(
        self,
        app_id: str,
        icon_path: Path,
        display_name: str,
        version: str,
        category: str,
        size_mb: float = 0.0,
    ) -> Path:
        """
        Builds a sleek, ultra-compact 640x128 dark header banner with the crisp 88x88
        app logo inside a clean rounded tile. Sent via sendPhoto so Telegram ALWAYS
        renders the app logo visibly on every device with zero crawler failures.
        """
        slug = self._app_slug(f"v2:{app_id}:{display_name}:{version}:{size_mb}")
        card_path = self.config.cards_cache_dir / f"{slug}.png"
        if card_path.exists() and card_path.stat().st_size > 0:
            return card_path

        card_w, card_h = 640, 128
        card = Image.new("RGBA", (card_w, card_h), (13, 18, 30, 255))
        draw = ImageDraw.Draw(card)

        # Subtle outer frame + gold left accent stripe
        draw.rounded_rectangle([(1, 1), (card_w - 2, card_h - 2)], radius=16, outline=(42, 58, 86, 255), width=2)
        draw.rounded_rectangle([(0, 18), (6, card_h - 18)], radius=3, fill=(212, 175, 55, 255))

        # Crisp white rounded backing behind the small 88x88 logo so dark icons always pop
        box_size = 92
        box_x, box_y = 20, (card_h - box_size) // 2
        draw.rounded_rectangle(
            [(box_x - 2, box_y - 2), (box_x + box_size + 2, box_y + box_size + 2)],
            radius=20,
            fill=(248, 250, 252, 255),
        )

        logo_size = 86
        with Image.open(icon_path) as ic:
            ic_rgba = ic.convert("RGBA").resize((logo_size, logo_size), LANCZOS)

        mask = Image.new("L", (logo_size, logo_size), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            [(0, 0), (logo_size - 1, logo_size - 1)], radius=16, fill=255
        )
        card.paste(ic_rgba, (box_x + (box_size - logo_size) // 2, box_y + (box_size - logo_size) // 2), mask)

        def _ascii_safe(text: str, fallback: str, max_len: int) -> str:
            cleaned = "".join(ch for ch in text if 32 <= ord(ch) <= 126).strip() or fallback
            return (cleaned[: max_len - 1] + "...") if len(cleaned) > max_len else cleaned

        text_x = box_x + box_size + 20
        title_clean = _ascii_safe(display_name, "MDSROM App", 28)
        ver_clean = _ascii_safe(version.lstrip("vV"), "Latest", 18) if version else "Latest"
        meta_parts = [f"v{ver_clean}"]
        if size_mb > 0:
            meta_parts.append(f"{size_mb:.1f} MB")
        meta_parts.append("APK")
        subtitle_clean = "  •  ".join(meta_parts)

        draw.text((text_x, 26), title_clean, fill=(248, 250, 252, 255), font=self._font_title)
        draw.text((text_x, 66), subtitle_clean, fill=(148, 163, 184, 255), font=self._font_sub)

        # Gold MAJEEDSOFT / MDSROM badge
        draw.rounded_rectangle([(card_w - 112, 16), (card_w - 16, 42)], radius=8, fill=(26, 36, 56, 255))
        draw.text((card_w - 98, 21), "MDSROM", fill=(212, 175, 55, 255), font=self._font_badge)

        tmp_card = card_path.with_suffix(".png.tmp")
        card.convert("RGB").save(tmp_card, format="PNG", optimize=True)
        tmp_card.replace(card_path)
        return card_path

    def build_web_preview_page(
        self,
        app_id: str,
        og_icon_path: Path,
        display_name: str,
        name_ar: str,
        version: str,
        category: str,
        summary: str,
        apk_url: str,
        official_url: str,
    ) -> tuple[Path, str, str]:
        """Static OpenGraph summary card (256x256 PNG, NO meta refresh so Telegram never drops og:image)."""
        slug = self._app_slug(app_id)
        self.config.previews_dir.mkdir(parents=True, exist_ok=True)
        html_path = self.config.previews_dir / f"{slug}.html"

        base = self.config.pages_base_url.rstrip("/")
        rel_dir = self.config.previews_dir.as_posix().strip("/")
        public_icon_url = f"{base}/{rel_dir}/icons/{og_icon_path.name}"
        preview_page_url = f"{base}/{rel_dir}/{html_path.name}"

        og_title = f"{display_name} v{version.lstrip('vV')}" if version else display_name
        og_desc = " | ".join(p for p in (name_ar, summary) if p)[:180] or self.config.project_name
        target_link = apk_url or official_url or self.config.hub_fallback_url
        e = html.escape

        html_doc = f"""<!doctype html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{e(og_title)} | {e(self.config.channel_title)}</title>
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="{e(self.config.project_name)}">
  <meta property="og:title" content="{e(og_title)}">
  <meta property="og:description" content="{e(og_desc)}">
  <meta property="og:url" content="{e(preview_page_url, quote=True)}">
  <meta property="og:image" content="{e(public_icon_url, quote=True)}">
  <meta property="og:image:type" content="image/png">
  <meta property="og:image:width" content="256">
  <meta property="og:image:height" content="256">
  <meta name="twitter:card" content="summary">
  <meta name="twitter:title" content="{e(og_title)}">
  <meta name="twitter:description" content="{e(og_desc)}">
  <meta name="twitter:image" content="{e(public_icon_url, quote=True)}">
</head>
<body style="font-family:sans-serif;background:#0d121e;color:#f8fafc;text-align:center;padding:36px">
  <img src="{e(public_icon_url, quote=True)}" width="128" height="128" alt="{e(display_name)}" style="border-radius:20px;background:#fff;padding:6px">
  <h2>{e(og_title)}</h2>
  <p>{e(og_desc)}</p>
  <p><a href="{e(target_link, quote=True)}" style="display:inline-block;padding:12px 24px;background:#d4af37;color:#0d121e;border-radius:10px;text-decoration:none;font-weight:bold">⬇️ تحميل التطبيق الآن</a></p>
</body>
</html>
"""
        tmp_html = html_path.with_suffix(".html.tmp")
        tmp_html.write_text(html_doc, encoding="utf-8")
        tmp_html.replace(html_path)
        return html_path, preview_page_url, public_icon_url

    def resolve_app_icon(
        self,
        app_id: str,
        raw_app: dict[str, Any],
        display_name: str,
        name_ar: str,
        version: str,
        category: str,
        summary: str,
        package_name: str,
        apk_url: str,
        official_url: str,
        size_mb: float = 0.0,
    ) -> IconResult:
        slug = self._app_slug(app_id)
        icon_path = self.config.cache_dir / f"{slug}_icon_256.png"
        og_icon_path = self.public_icons_dir / f"{slug}_256.png"

        def _finalize(
            source_url: str,
            downloaded: bool,
            resized: bool,
            from_cache: bool,
            is_monogram: bool,
            checked_urls: list[str],
        ) -> IconResult:
            thumb_jpg = self.build_telegram_thumbnail(app_id, icon_path)
            card_path = self.build_compact_card(
                app_id=app_id,
                icon_path=icon_path,
                display_name=display_name,
                version=version,
                category=category,
                size_mb=size_mb,
            )

            preview_page_path = None
            preview_page_url = ""
            public_icon_url = ""
            if self.config.display_mode == "web_card":
                self.public_icons_dir.mkdir(parents=True, exist_ok=True)
                og_icon_path.write_bytes(icon_path.read_bytes())
                preview_page_path, preview_page_url, public_icon_url = self.build_web_preview_page(
                    app_id=app_id,
                    og_icon_path=og_icon_path,
                    display_name=display_name,
                    name_ar=name_ar,
                    version=version,
                    category=category,
                    summary=summary,
                    apk_url=apk_url,
                    official_url=official_url,
                )

            with Image.open(icon_path) as im:
                w, h = im.size
            return IconResult(
                success=True,
                icon_path=icon_path,
                og_icon_path=og_icon_path if self.config.display_mode == "web_card" else None,
                thumb_jpg_path=thumb_jpg,
                card_path=card_path,
                preview_page_path=preview_page_path,
                preview_page_url=preview_page_url,
                public_icon_url=public_icon_url,
                source_url=source_url,
                is_monogram_fallback=is_monogram,
                downloaded=downloaded,
                resized=resized,
                from_cache=from_cache,
                width=w,
                height=h,
                file_size=icon_path.stat().st_size,
                checked_urls=checked_urls,
            )

        # Reuse valid cached 256px icon
        if icon_path.exists() and icon_path.stat().st_size > 0:
            try:
                with Image.open(icon_path) as cached:
                    cw, ch = cached.size
                if cw >= 128 and ch >= 128:
                    return _finalize("cached", False, False, True, False, [])
            except (UnidentifiedImageError, OSError):
                icon_path.unlink(missing_ok=True)

        checked: list[str] = []
        last_error = "no_icon_url_found"

        def _try_urls(urls: list[str]) -> tuple[bytes | None, str]:
            nonlocal last_error
            for candidate in urls:
                if not candidate or candidate in checked:
                    continue
                checked.append(candidate)
                raw_bytes, status = self._download_and_validate_image(candidate)
                if raw_bytes is not None:
                    return raw_bytes, candidate
                last_error = f"{status} ({candidate[:70]})"
            return None, ""

        # Layer 1: JSON icon URLs
        raw_bytes, winner_url = _try_urls(self.extract_json_icon_urls(raw_app))

        # Layers 2–6: Multi-source online official logo discovery
        if raw_bytes is None and self.config.enable_external_icon_lookup:
            # Layer 2: Aptoide API (fast & reliable from GitHub Actions)
            apt_url = self._discover_aptoide_icon(package_name)
            if apt_url:
                raw_bytes, winner_url = _try_urls([apt_url])

        if raw_bytes is None and self.config.enable_external_icon_lookup:
            # Layer 3: Apple iTunes Search API (512px official logos)
            itunes_url = self._discover_itunes_icon(display_name)
            if itunes_url:
                raw_bytes, winner_url = _try_urls([itunes_url])

        if raw_bytes is None and self.config.enable_external_icon_lookup:
            # Layer 4: GitHub repository icons
            gh_urls = self._discover_github_icons([official_url, apk_url])
            if gh_urls:
                raw_bytes, winner_url = _try_urls(gh_urls)

        if raw_bytes is None and self.config.enable_external_icon_lookup:
            # Layer 5: Google Play Store og:image
            gp_url = self._discover_google_play_icon(package_name)
            if gp_url:
                raw_bytes, winner_url = _try_urls([gp_url])

        if raw_bytes is None and self.config.enable_external_icon_lookup:
            # Layer 6: High-res Google S2 Favicon for official site
            fav_urls = self._discover_website_favicons(official_url)
            if fav_urls:
                raw_bytes, winner_url = _try_urls(fav_urls)

        if raw_bytes is not None:
            try:
                self.process_image_bytes(raw_bytes, icon_path, target_size=256)
                return _finalize(winner_url, True, True, False, False, checked)
            except Exception as exc:  # noqa: BLE001
                last_error = f"resize_error:{type(exc).__name__}"

        # Layer 7: Mandatory Branded Monogram Fallback (guarantees 100% logo coverage)
        if self.config.mandatory_logo:
            self.generate_branded_monogram_icon(display_name, icon_path, target_size=256)
            return _finalize("generated_monogram", False, True, False, True, checked)

        return IconResult(success=False, checked_urls=checked, error=last_error)


# ==============================================================================
# 5. DIRECT APK DOWNLOADER & VALIDATOR
# ==============================================================================
def build_clean_apk_filename(app: "AppRecord") -> str:
    base = SAFE_FILENAME_RE.sub("_", app.name_en).strip("._-") or SAFE_FILENAME_RE.sub("_", app.package).strip("._-")
    if not base:
        base = "MDSROM_App"
    ver = SAFE_FILENAME_RE.sub("_", app.version.lstrip("vV")).strip("._-")
    name = f"{base}_v{ver}" if ver else base
    if len(name) > 56:
        name = name[:56].rstrip("._-")
    return f"{name}.apk"


def download_apk_to_temp(
    apk_url: str, max_mb: int, session: requests.Session, timeout: int
) -> tuple[Path | None, int, str]:
    if not apk_url or not apk_url.startswith(("http://", "https://")):
        return None, 0, "no_apk_url"

    max_bytes = max_mb * 1024 * 1024
    headers = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36"}
    try:
        resp = session.get(apk_url, timeout=timeout, stream=True, allow_redirects=True, headers=headers)
    except requests.RequestException as exc:
        return None, 0, f"apk_network_error:{type(exc).__name__}"

    if resp.status_code != 200:
        resp.close()
        return None, 0, f"apk_http_{resp.status_code}"

    ctype = resp.headers.get("Content-Type", "").lower().split(";")[0].strip()
    if ctype.startswith(("text/html", "text/plain", "application/json", "application/xml")):
        resp.close()
        return None, 0, f"apk_invalid_content_type:{ctype}"

    content_len_raw = resp.headers.get("Content-Length", "").strip()
    if content_len_raw.isdigit():
        expected_size = int(content_len_raw)
        if expected_size > max_bytes:
            resp.close()
            return None, expected_size, f"apk_too_large:{expected_size / (1024 * 1024):.1f}MB"
        if expected_size < 1024:
            resp.close()
            return None, expected_size, "apk_too_small"

    tmp_path: Path | None = None
    total = 0
    checked_header = False
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".apk", prefix="mdsrom_") as tmp_fh:
            tmp_path = Path(tmp_fh.name)
            for chunk in resp.iter_content(chunk_size=65_536):
                if not chunk:
                    continue
                if not checked_header:
                    checked_header = True
                    if len(chunk) < 4 or chunk[:4] != b"PK\x03\x04":
                        raise ValueError("invalid_apk_magic_bytes")
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(f"apk_exceeded_limit:{max_mb}MB")
                tmp_fh.write(chunk)
    except ValueError as exc:
        if tmp_path:
            tmp_path.unlink(missing_ok=True)
        return None, total, str(exc)
    except (requests.RequestException, OSError) as exc:
        if tmp_path:
            tmp_path.unlink(missing_ok=True)
        return None, total, f"apk_stream_error:{type(exc).__name__}"
    finally:
        resp.close()

    if not tmp_path or total < 1024:
        if tmp_path:
            tmp_path.unlink(missing_ok=True)
        return None, total, "apk_empty_file"
    return tmp_path, total, "ok"


# ==============================================================================
# 6. CATALOG LOADER & TELEGRAM POST FORMATTER
# ==============================================================================
@dataclass
class AppRecord:
    app_id: str
    name_en: str
    name_ar: str
    version: str
    category: str
    summary: str
    apk_url: str
    official_url: str
    package: str
    size_mb: float
    raw: dict[str, Any]


@dataclass
class RunStats:
    total_apps: int = 0
    popular_matched: int = 0
    unpopular_blocked: int = 0
    updates_detected: int = 0
    apps_with_real_logos: int = 0
    apps_with_monogram_logos: int = 0
    apps_without_icons: int = 0
    apks_uploaded: int = 0
    cards_sent: int = 0
    apps_published: int = 0
    apps_skipped: int = 0
    apps_failed: int = 0
    batch_processed: int = 0


def _clean_text(value: Any, max_len: int = 0) -> str:
    if value is None:
        return ""
    if isinstance(value, dict):
        for k in ("ar", "en-US", "en", "default", "text", "value"):
            if k in value and value[k]:
                value = value[k]
                break
        else:
            value = next((v for v in value.values() if isinstance(v, str) and v.strip()), "")
    elif isinstance(value, list):
        value = " / ".join(str(x).strip() for x in value if x)
    text = re.sub(r"\s+", " ", HTML_TAG_RE.sub(" ", str(value))).strip()
    if max_len > 0 and len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def _pick_field(raw: dict[str, Any], keys: tuple[str, ...]) -> Any:
    lower_map = {k.lower(): v for k, v in raw.items()}
    for key in keys:
        val = lower_map.get(key.lower())
        if val is not None and val != "" and val != []:
            return val
    return None


def _valid_http_url(url: str) -> str:
    url = url.strip()
    if not url:
        return ""
    parsed = urlparse(url)
    return url if parsed.scheme in {"http", "https"} and parsed.netloc else ""


def normalize_app_record(raw: dict[str, Any], fallback_key: str = "") -> AppRecord | None:
    if not isinstance(raw, dict):
        return None

    raw_name = _pick_field(raw, ("name", "title", "app_name", "en_name", "name_en", "label"))
    localized = raw.get("localized") if isinstance(raw.get("localized"), dict) else {}

    name_en = ""
    name_ar = _clean_text(_pick_field(raw, ("name_ar", "ar_name", "arabic_name", "title_ar")), 120)
    if isinstance(raw_name, dict):
        name_en = _clean_text(raw_name.get("en-US") or raw_name.get("en") or raw_name, 120)
        if not name_ar and raw_name.get("ar"):
            name_ar = _clean_text(raw_name.get("ar"), 120)
    else:
        name_en = _clean_text(raw_name, 120)

    package = _clean_text(
        _pick_field(raw, ("package", "packageName", "package_name", "pkg", "id", "app_id")), 160
    ) or fallback_key

    name_en = name_en or name_ar or package
    if not name_en:
        return None

    version = _clean_text(
        _pick_field(raw, ("ver", "version", "versionName", "version_name", "latest_version", "v")), 40
    )
    category = (
        _clean_text(_pick_field(raw, ("cat", "category", "categories", "section", "genre", "type")), 60)
        or "تطبيقات أندرويد"
    )
    summary = _clean_text(_pick_field(raw, ("summary_ar", "summary", "short_desc", "description", "desc")), 280)
    apk_url = _valid_http_url(
        _clean_text(_pick_field(raw, ("apk", "apk_url", "download", "download_url", "direct_url", "file", "url")))
    )
    official_url = _valid_http_url(
        _clean_text(
            _pick_field(raw, ("official", "official_url", "website", "web", "source", "homepage", "repo", "github"))
        )
    )
    if official_url == apk_url:
        official_url = ""

    raw_size = _pick_field(raw, ("size_mb", "sizeMB"))
    try:
        size_mb = float(raw_size) if raw_size is not None else 0.0
    except (ValueError, TypeError):
        size_mb = 0.0

    stable_id = (
        _clean_text(_pick_field(raw, ("id", "package", "packageName", "slug")), 180)
        or fallback_key
        or hashlib.sha256(f"{name_en.lower()}|{apk_url}".encode("utf-8")).hexdigest()[:20]
    )

    return AppRecord(
        app_id=stable_id,
        name_en=name_en,
        name_ar=name_ar if name_ar and name_ar.lower() != name_en.lower() else "",
        version=version,
        category=category,
        summary=summary,
        apk_url=apk_url,
        official_url=official_url,
        package=package,
        size_mb=size_mb,
        raw=raw,
    )


def load_apps_catalog(
    source: str, session: requests.Session, timeout: int, logger: logging.Logger
) -> tuple[list[AppRecord], set[str]]:
    if source.startswith(("http://", "https://")):
        logger.info("Fetching apps catalog from %s", source)
        resp = session.get(source, timeout=max(timeout, 25))
        resp.raise_for_status()
        data = resp.json()
    else:
        path = Path(source)
        logger.info("Reading local apps catalog from %s", path)
        data = json.loads(path.read_text(encoding="utf-8"))

    raw_items: list[tuple[str, dict[str, Any]]] = []
    if isinstance(data, list):
        raw_items = [("", item) for item in data if isinstance(item, dict)]
    elif isinstance(data, dict):
        for key in ("apps", "items", "data", "applications", "packages", "results"):
            if isinstance(data.get(key), list):
                raw_items = [("", item) for item in data[key] if isinstance(item, dict)]
                break
        else:
            raw_items = [(str(k), v) for k, v in data.items() if isinstance(v, dict)]
    else:
        raise ValueError(f"Unsupported catalog top-level type: {type(data).__name__}")

    discovered_keys: set[str] = set()
    records: list[AppRecord] = []
    for fallback_key, raw_obj in raw_items:
        discovered_keys.update(raw_obj.keys())
        rec = normalize_app_record(raw_obj, fallback_key=fallback_key)
        if rec is not None:
            records.append(rec)

    logger.info("Catalog parsed: %d total apps.", len(records))
    return records, discovered_keys


def format_post_html(
    app: AppRecord,
    config: PublisherConfig,
    apk_size_bytes: int = 0,
    is_update: bool = False,
) -> str:
    e = html.escape
    header_line = (
        f"🔄 <b>تحديث جديد متاح الآن</b> • <code>{e(config.channel_title)}</code>"
        if is_update
        else f"🔥 <b>{e(config.project_name)}</b> • <code>{e(config.channel_title)}</code>"
    )
    lines: list[str] = [
        header_line,
        "━━━━━━━━━━━━━━━━━━━━",
        f"📱 <b>{e(app.name_en)}</b>",
    ]
    if app.name_ar:
        lines.append(f"🏷 <b>الاسم:</b> {e(app.name_ar)}")
    if app.version:
        ver_label = "الإصدار الجديد" if is_update else "الإصدار"
        lines.append(f"⚙️ <b>{ver_label}:</b> <code>{e(app.version)}</code>")
    lines.append(f"📂 <b>التصنيف:</b> {e(app.category)}")

    if apk_size_bytes > 0:
        lines.append(f"💾 <b>الحجم:</b> <code>{apk_size_bytes / (1024 * 1024):.1f} MB</code> (ملف مباشر)")
    elif app.size_mb > 0 and "الحجم:" not in app.summary:
        lines.append(f"💾 <b>الحجم:</b> <code>{app.size_mb:.1f} MB</code>")

    if app.summary:
        lines.extend(["", f"📝 {e(app.summary)}"])

    links: list[str] = []
    if app.apk_url:
        link_label = "رابط بديل للتحميل" if apk_size_bytes > 0 else "تحميل APK مباشر"
        links.append(f'⬇️ <a href="{e(app.apk_url, quote=True)}">{link_label}</a>')
    if app.official_url:
        links.append(f'🌐 <a href="{e(app.official_url, quote=True)}">الموقع الرسمي</a>')
    if links:
        lines.extend(["", "  |  ".join(links)])

    tag = "#تحديث #MDSROM" if is_update else "#MDSROM"
    lines.append(f"\n#{re.sub(r'[^A-Za-z0-9_]', '', config.channel_title)} {tag}")
    text = "\n".join(lines)
    return (text[:990].rstrip() + "…") if len(text) > 1000 else text


def build_inline_keyboard(app: AppRecord, apk_attached: bool = False) -> dict[str, Any] | None:
    buttons: list[dict[str, str]] = []
    if app.apk_url:
        btn_text = "🔗 رابط خارجي بديل" if apk_attached else "⬇️ تحميل التطبيق (APK)"
        buttons.append({"text": btn_text, "url": app.apk_url})
    if app.official_url:
        buttons.append({"text": "🌐 الموقع الرسمي", "url": app.official_url})
    return {"inline_keyboard": [buttons]} if buttons else None


# ==============================================================================
# 7. TELEGRAM BOT API CLIENT
# ==============================================================================
class TelegramClient:
    def __init__(
        self,
        bot_token: str,
        channel_id: str,
        session: requests.Session,
        timeout: int,
        upload_timeout: int = 150,
    ) -> None:
        self.bot_token = bot_token
        self.channel_id = channel_id
        self.session = session
        self.timeout = timeout
        self.upload_timeout = upload_timeout
        self.api_base = f"https://api.telegram.org/bot{bot_token}"

    def _call(
        self,
        method: str,
        payload: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        max_retries: int = 3,
        custom_timeout: int | None = None,
    ) -> dict[str, Any]:
        url = f"{self.api_base}/{method}"
        req_timeout = custom_timeout or (self.upload_timeout if files else self.timeout)

        for attempt in range(1, max_retries + 1):
            try:
                if files:
                    for file_spec in files.values():
                        fh = file_spec[1]
                        if hasattr(fh, "seek"):
                            fh.seek(0)
                    resp = self.session.post(url, data=payload, files=files, timeout=req_timeout)
                else:
                    resp = self.session.post(url, json=payload, timeout=req_timeout)
                body = resp.json()
            except (requests.RequestException, ValueError) as exc:
                if attempt == max_retries:
                    raise RuntimeError(f"Telegram HTTP error on {method}: {type(exc).__name__}") from exc
                time.sleep(2 * attempt)
                continue

            if body.get("ok"):
                return body

            error_code = body.get("error_code")
            description = body.get("description", "unknown_error")
            if error_code == 429:
                retry_after = int(body.get("parameters", {}).get("retry_after", 5))
                sleep_for = min(retry_after + 1, 60)
                logging.getLogger("mdsrom.telegram").warning("Telegram 429; sleeping %ds.", sleep_for)
                time.sleep(sleep_for)
                continue
            if error_code and error_code >= 500 and attempt < max_retries:
                time.sleep(2 * attempt)
                continue
            raise RuntimeError(f"Telegram API error {error_code}: {description}")

        raise RuntimeError(f"Telegram {method} failed after {max_retries} attempts.")

    def verify_bot(self) -> dict[str, Any]:
        return self._call("getMe")

    def send_text_post(
        self,
        html_text: str,
        reply_markup: dict[str, Any] | None,
        preview_url: str = "",
        show_above_text: bool = True,
    ) -> int | None:
        payload: dict[str, Any] = {
            "chat_id": self.channel_id,
            "text": html_text,
            "parse_mode": "HTML",
            "link_preview_options": (
                {
                    "is_disabled": False,
                    "url": preview_url,
                    "prefer_small_media": True,
                    "show_above_text": show_above_text,
                }
                if preview_url
                else {"is_disabled": True}
            ),
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return self._call("sendMessage", payload=payload).get("result", {}).get("message_id")

    def send_photo_post(
        self, photo_path: Path, caption_html: str, reply_markup: dict[str, Any] | None
    ) -> int | None:
        data: dict[str, Any] = {
            "chat_id": self.channel_id,
            "caption": caption_html,
            "parse_mode": "HTML",
        }
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
        with photo_path.open("rb") as fh:
            res = self._call(
                "sendPhoto",
                payload=data,
                files={"photo": (photo_path.name, fh, "image/png")},
                custom_timeout=self.timeout + 25,
            )
        return res.get("result", {}).get("message_id")

    def send_document_post(
        self,
        apk_path: Path,
        filename: str,
        caption_html: str,
        reply_markup: dict[str, Any] | None,
        thumbnail_path: Path | None = None,
    ) -> int | None:
        data: dict[str, Any] = {
            "chat_id": self.channel_id,
            "caption": caption_html,
            "parse_mode": "HTML",
        }
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)

        with apk_path.open("rb") as apk_fh:
            if thumbnail_path and thumbnail_path.exists() and thumbnail_path.stat().st_size <= 200_000:
                # Official Telegram Bot API spec: attach://<file_attach_name>
                data["thumbnail"] = "attach://thumb_attach"
                with thumbnail_path.open("rb") as thumb_fh:
                    files = {
                        "document": (filename, apk_fh, "application/vnd.android.package-archive"),
                        "thumb_attach": ("thumb.jpg", thumb_fh, "image/jpeg"),
                    }
                    res = self._call(
                        "sendDocument",
                        payload=data,
                        files=files,
                        custom_timeout=self.upload_timeout,
                    )
            else:
                files = {"document": (filename, apk_fh, "application/vnd.android.package-archive")}
                res = self._call(
                    "sendDocument",
                    payload=data,
                    files=files,
                    custom_timeout=self.upload_timeout,
                )
        return res.get("result", {}).get("message_id")


def wait_for_pages_urls(
    session: requests.Session, urls: list[str], max_wait_seconds: int, logger: logging.Logger
) -> bool:
    check_urls = [u for u in urls if u.startswith(("http://", "https://"))]
    if not check_urls:
        return True
    deadline = time.monotonic() + max_wait_seconds
    attempt = 0
    while time.monotonic() < deadline:
        attempt += 1
        all_ready = True
        for u in check_urls:
            try:
                r = session.get(u, timeout=10, headers={"Cache-Control": "no-cache"})
                if r.status_code != 200:
                    all_ready = False
                    break
            except requests.RequestException:
                all_ready = False
                break
        if all_ready:
            logger.info("GitHub Pages preview URLs are LIVE (attempt %d).", attempt)
            return True
        time.sleep(5)
    logger.warning("Timed out waiting %ds for GitHub Pages URLs.", max_wait_seconds)
    return False


def publish_single_app(
    app: AppRecord,
    icon_res: IconResult,
    config: PublisherConfig,
    tg: TelegramClient | None,
    session: requests.Session,
    pages_ready: bool = True,
    is_update: bool = False,
) -> tuple[int | None, bool, str]:
    logger = logging.getLogger("mdsrom.publisher")

    if config.publish_mode == "test" or tg is None:
        return None, False, f"simulated:{config.display_mode}"

    # Mode 1: Direct APK upload (<= 48MB), falling back to GUARANTEED compact_card sendPhoto for >48MB
    if config.display_mode == "apk_direct" and app.apk_url:
        tmp_apk, apk_size, status = download_apk_to_temp(
            app.apk_url, config.max_apk_mb, session, config.apk_download_timeout
        )
        if tmp_apk is not None:
            try:
                filename = build_clean_apk_filename(app)
                caption_html = format_post_html(app, config, apk_size_bytes=apk_size, is_update=is_update)
                keyboard = build_inline_keyboard(app, apk_attached=True)
                msg_id = tg.send_document_post(
                    apk_path=tmp_apk,
                    filename=filename,
                    caption_html=caption_html,
                    reply_markup=keyboard,
                    thumbnail_path=icon_res.thumb_jpg_path if icon_res.success else None,
                )
                return msg_id, True, f"apk_uploaded:{apk_size / (1024 * 1024):.1f}MB"
            except RuntimeError as exc:
                logger.warning("APK upload failed for '%s' (%s); falling back to compact_card.", app.name_en, exc)
            finally:
                tmp_apk.unlink(missing_ok=True)
        else:
            logger.info("APK > limit or skipped for '%s' (%s); sending compact_card photo.", app.name_en, status)

    caption_html = format_post_html(app, config, is_update=is_update)
    keyboard = build_inline_keyboard(app, apk_attached=False)

    # Mode 2 (DEFAULT & GUARANTEED): Direct sendPhoto of slim 640x128 small-logo card (or square icon_photo)
    if icon_res.success and config.display_mode in {"compact_card", "apk_direct", "icon_photo"}:
        photo = icon_res.icon_path if config.display_mode == "icon_photo" else icon_res.card_path
        if photo and photo.exists():
            msg_id = tg.send_photo_post(photo, caption_html, keyboard)
            return msg_id, False, "compact_card_photo"

    # Mode 3: Fixed web_card (256x256 OG PNG, no meta-refresh) with compact_card photo fallback
    if icon_res.success and config.display_mode == "web_card":
        if pages_ready and icon_res.preview_page_url:
            msg_id = tg.send_text_post(
                caption_html, keyboard, preview_url=icon_res.preview_page_url, show_above_text=True
            )
            return msg_id, False, "web_card"
        if icon_res.card_path and icon_res.card_path.exists():
            msg_id = tg.send_photo_post(icon_res.card_path, caption_html, keyboard)
            return msg_id, False, "compact_card_fallback"

    msg_id = tg.send_text_post(caption_html, keyboard)
    return msg_id, False, "text_only"


# ==============================================================================
# 8. MAIN RUNNER & REPORT
# ==============================================================================
def print_summary(stats: RunStats, config: PublisherConfig, state_total: int, prepare_only: bool) -> None:
    mode_label = "PREPARE-ONLY" if prepare_only else config.publish_mode.upper()
    print(
        f"""
============================================================
         MDSROM TELEGRAM PUBLISHER PRO - RUN REPORT
============================================================
Mode               : {mode_label}
Display Mode       : {config.display_mode} (Mandatory Logo: {"ON" if config.mandatory_logo else "OFF"})
Auto Updates       : {"ON" if config.republish_on_update else "OFF"}
------------------------------------------------------------
Total Apps         : {stats.total_apps}
Eligible Apps      : {stats.popular_matched}
Updates Detected   : {stats.updates_detected}
Already Published  : {state_total}
Batch Processed    : {stats.batch_processed}
------------------------------------------------------------
Real Official Logos: {stats.apps_with_real_logos}
Monogram Fallbacks : {stats.apps_with_monogram_logos}
Without Logos      : {stats.apps_without_icons}
Photo Cards Sent   : {stats.cards_sent}
APKs Uploaded      : {stats.apks_uploaded}
Apps Published     : {stats.apps_published}
Apps Skipped       : {stats.apps_skipped}
Apps Failed        : {stats.apps_failed}
============================================================
"""
    )


def run_publisher(
    config: PublisherConfig,
    inspect_only: bool = False,
    verify_bot: bool = False,
    prepare_only: bool = False,
) -> RunStats:
    logger = setup_logging(config.bot_token)
    session = build_http_session()
    stats = RunStats()

    tg: TelegramClient | None = None
    if (config.publish_mode == "live" and not prepare_only) or verify_bot:
        if not config.bot_token or not config.channel_id:
            raise SystemExit("ERROR: TELEGRAM_BOT_TOKEN and TELEGRAM_CHANNEL_ID must be set in Secrets.")
        tg = TelegramClient(
            config.bot_token,
            config.channel_id,
            session,
            config.http_timeout,
            config.apk_upload_timeout,
        )
        if verify_bot:
            me = tg.verify_bot()
            logger.info("Bot verified: @%s", me.get("result", {}).get("username", "unknown"))

    all_apps, _ = load_apps_catalog(config.apps_source, session, config.http_timeout, logger)
    stats.total_apps = len(all_apps)

    if config.strict_popular_only:
        eligible_apps = [a for a in all_apps if is_strictly_popular_app(a, config.extra_popular_apps)]
        stats.popular_matched = len(eligible_apps)
        stats.unpopular_blocked = len(all_apps) - len(eligible_apps)
    else:
        eligible_apps = all_apps
        stats.popular_matched = len(all_apps)

    state_mgr = StateManager(config.state_file, config.missing_icons_file)
    img_proc = ImageProcessor(config, session)

    if inspect_only:
        for a in eligible_apps[:100]:
            logger.info("APP: %s (%s) v%s", a.name_en, a.package, a.version)
        return stats

    batch_items: list[tuple[AppRecord, IconResult, bool]] = []
    for app in eligible_apps:
        should_pub, is_update = state_mgr.needs_publish(
            app.app_id, app.version, config.republish_on_update, config.republish_missing_logos
        )
        if not should_pub:
            stats.apps_skipped += 1
            continue
        if len(batch_items) >= config.batch_size:
            break

        if is_update:
            stats.updates_detected += 1

        stats.batch_processed += 1
        icon_res = img_proc.resolve_app_icon(
            app_id=app.app_id,
            raw_app=app.raw,
            display_name=app.name_en,
            name_ar=app.name_ar,
            version=app.version,
            category=app.category,
            summary=app.summary,
            package_name=app.package,
            apk_url=app.apk_url,
            official_url=app.official_url,
            size_mb=app.size_mb,
        )

        if icon_res.success:
            if icon_res.is_monogram_fallback:
                stats.apps_with_monogram_logos += 1
            else:
                stats.apps_with_real_logos += 1
            state_mgr.clear_missing_icon(app.app_id)
            logger.info(
                "[%d/%d] LOGO READY (%s): %s v%s | source=%s",
                len(batch_items) + 1,
                config.batch_size,
                "MONOGRAM" if icon_res.is_monogram_fallback else "OFFICIAL",
                app.name_en,
                app.version,
                icon_res.source_url[:65],
            )
        else:
            stats.apps_without_icons += 1
            state_mgr.record_missing_icon(
                app.app_id, app.name_en, app.package, icon_res.checked_urls, icon_res.error
            )

        batch_items.append((app, icon_res, is_update))

    if prepare_only:
        state_mgr.save_missing_icons()
        print_summary(stats, config, state_mgr.published_count(), prepare_only=True)
        return stats

    pages_ready = True
    if config.publish_mode == "live" and config.display_mode == "web_card":
        probe_urls: list[str] = []
        for _, res, _ in reversed(batch_items):
            if res.success and res.preview_page_url and res.public_icon_url:
                probe_urls = [res.preview_page_url, res.public_icon_url]
                break
        if probe_urls:
            pages_ready = wait_for_pages_urls(session, probe_urls, config.pages_wait_seconds, logger)

    for idx, (app, icon_res, is_update) in enumerate(batch_items, start=1):
        try:
            msg_id, apk_uploaded, note = publish_single_app(
                app, icon_res, config, tg, session, pages_ready=pages_ready, is_update=is_update
            )
            if config.publish_mode == "live":
                state_mgr.mark_published(
                    app.app_id,
                    app.name_en,
                    app.version,
                    msg_id,
                    icon_res.success,
                    config.display_mode,
                    apk_uploaded=apk_uploaded,
                    is_update=is_update,
                    logo_source="monogram" if icon_res.is_monogram_fallback else "official",
                    persist=True,
                )
                stats.apps_published += 1
                if apk_uploaded:
                    stats.apks_uploaded += 1
                elif "photo" in note or "card" in note:
                    stats.cards_sent += 1
                logger.info("Published LIVE: %s v%s (msg_id=%s, delivery=%s)", app.name_en, app.version, msg_id, note)
                if idx < len(batch_items):
                    time.sleep(config.delay_seconds)
            else:
                stats.apps_published += 1
                logger.info(
                    "[TEST MODE] %s v%s | card_ready=%s | official_logo=%s",
                    app.name_en,
                    app.version,
                    bool(icon_res.card_path and icon_res.card_path.exists()),
                    not icon_res.is_monogram_fallback,
                )
        except Exception as exc:  # noqa: BLE001
            stats.apps_failed += 1
            logger.error("Failed '%s': %s", app.name_en, exc)
            if config.publish_mode == "live":
                state_mgr.mark_failed(app.app_id, app.name_en, str(exc), persist=True)

    state_mgr.save_missing_icons()
    print_summary(stats, config, state_mgr.published_count(), prepare_only=False)
    return stats


# ==============================================================================
# 9. BUILT-IN SELF-TEST SUITE (--self-test)
# ==============================================================================
def run_self_tests() -> int:
    def _make_png(w: int, h: int, rgba: tuple[int, int, int, int]) -> bytes:
        buf = io.BytesIO()
        Image.new("RGBA", (w, h), rgba).save(buf, format="PNG")
        return buf.getvalue()

    class _FakeResp:
        def __init__(self, code: int, content: bytes, ctype: str = "image/png", headers: dict[str, str] | None = None) -> None:
            self.status_code = code
            self._content = content
            self.headers = {"Content-Type": ctype, **(headers or {})}

        def iter_content(self, chunk_size: int = 16384):
            for i in range(0, len(self._content), chunk_size):
                yield self._content[i : i + chunk_size]

        def close(self) -> None:
            pass

    class _Suite(unittest.TestCase):
        def setUp(self) -> None:
            self.tmpdir = tempfile.TemporaryDirectory()
            self.root = Path(self.tmpdir.name)
            self.cfg = PublisherConfig(
                apps_source=str(self.root / "popular_apps.json"),
                publish_mode="test",
                display_mode="compact_card",
                mandatory_logo=True,
                enable_external_icon_lookup=False,
                state_file=self.root / "telegram_state.json",
                missing_icons_file=self.root / "missing_icons.json",
                cache_dir=self.root / "cache_icons",
                cards_cache_dir=self.root / "cache_cards",
                previews_dir=self.root / "tg_previews",
            )

        def tearDown(self) -> None:
            self.tmpdir.cleanup()

        def test_01_official_icon_and_compact_card(self) -> None:
            sess = MagicMock()
            sess.get.return_value = _FakeResp(200, _make_png(512, 512, (25, 180, 90, 255)))
            proc = ImageProcessor(self.cfg, sess)
            res = proc.resolve_app_icon(
                "com.whatsapp",
                {"icon": "https://ex.com/wa.png"},
                "WhatsApp",
                "واتساب",
                "2.26.1",
                "Social",
                "Chat",
                "com.whatsapp",
                "https://ex.com/wa.apk",
                "https://whatsapp.com",
                size_mb=95.4,
            )
            self.assertTrue(res.success and not res.is_monogram_fallback)
            self.assertIsNotNone(res.card_path)
            self.assertTrue(res.card_path.exists())
            with Image.open(res.card_path) as im:
                self.assertEqual(im.size, (640, 128))

        def test_02_mandatory_monogram_fallback_never_missing(self) -> None:
            sess = MagicMock()
            sess.get.return_value = _FakeResp(404, b"not found", "text/html")
            proc = ImageProcessor(self.cfg, sess)
            res = proc.resolve_app_icon(
                "com.demo.missing",
                {"icon": "https://ex.com/broken.png"},
                "Demo App",
                "",
                "1.0",
                "Tools",
                "",
                "com.demo.missing",
                "",
                "",
            )
            self.assertTrue(res.success and res.is_monogram_fallback)
            self.assertTrue(res.card_path is not None and res.card_path.exists())

        def test_03_web_card_has_no_meta_refresh(self) -> None:
            web_cfg = PublisherConfig(
                apps_source=self.cfg.apps_source,
                display_mode="web_card",
                mandatory_logo=True,
                enable_external_icon_lookup=False,
                cache_dir=self.cfg.cache_dir,
                cards_cache_dir=self.cfg.cards_cache_dir,
                previews_dir=self.cfg.previews_dir,
            )
            proc = ImageProcessor(web_cfg, MagicMock())
            res = proc.resolve_app_icon("com.x", {}, "AppX", "", "1.0", "Tools", "", "com.x", "https://ex/a.apk", "")
            self.assertTrue(res.preview_page_path is not None and res.preview_page_path.exists())
            html_content = res.preview_page_path.read_text(encoding="utf-8")
            self.assertNotIn('http-equiv="refresh"', html_content)
            self.assertIn('content="256"', html_content)

        def test_04_send_document_uses_attach_thumbnail(self) -> None:
            sess = MagicMock()
            mock_resp = MagicMock()
            mock_resp.json.return_value = {"ok": True, "result": {"message_id": 77}}
            sess.post.return_value = mock_resp
            tg = TelegramClient("tok", "@chan", sess, 10)
            apk = self.root / "test.apk"
            apk.write_bytes(b"PK\x03\x04" + b"\x00" * 2048)
            thumb = self.root / "thumb.jpg"
            Image.new("RGB", (128, 128), (10, 20, 30)).save(thumb, format="JPEG")
            msg_id = tg.send_document_post(apk, "test.apk", "cap", None, thumb)
            self.assertEqual(msg_id, 77)
            _, kwargs = sess.post.call_args
            self.assertEqual(kwargs["data"]["thumbnail"], "attach://thumb_attach")
            self.assertIn("thumb_attach", kwargs["files"])

        def test_05_syntax_check(self) -> None:
            py_compile.compile(str(Path(__file__).resolve()), doraise=True)

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(_Suite)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


# ==============================================================================
# 10. CLI ENTRYPOINT
# ==============================================================================
def main() -> int:
    parser = argparse.ArgumentParser(description="MDSROM Telegram Publisher PRO")
    parser.add_argument("--mode", choices=("test", "live"))
    parser.add_argument("--display-mode", choices=("compact_card", "apk_direct", "web_card", "icon_photo"))
    parser.add_argument("--batch-size", type=int)
    parser.add_argument("--max-apk-mb", type=int)
    parser.add_argument("--source", type=str)
    parser.add_argument("--inspect-only", action="store_true")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--verify-bot", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()

    if args.self_test:
        return run_self_tests()

    base = PublisherConfig.from_env()
    config = PublisherConfig(
        apps_source=args.source or base.apps_source,
        pages_base_url=base.pages_base_url,
        bot_token=base.bot_token,
        channel_id=base.channel_id,
        publish_mode=args.mode or base.publish_mode,
        display_mode=args.display_mode or base.display_mode,
        batch_size=args.batch_size or base.batch_size,
        delay_seconds=base.delay_seconds,
        pages_wait_seconds=base.pages_wait_seconds,
        strict_popular_only=base.strict_popular_only,
        republish_on_update=base.republish_on_update,
        republish_missing_logos=base.republish_missing_logos,
        mandatory_logo=base.mandatory_logo,
        extra_popular_apps=base.extra_popular_apps,
        max_apk_mb=min(args.max_apk_mb, 49) if args.max_apk_mb else base.max_apk_mb,
        apk_download_timeout=base.apk_download_timeout,
        apk_upload_timeout=base.apk_upload_timeout,
        icon_size=base.icon_size,
        icon_format=base.icon_format,
        icon_quality=base.icon_quality,
        icon_bg_color=base.icon_bg_color,
        http_timeout=base.http_timeout,
        enable_external_icon_lookup=base.enable_external_icon_lookup,
        state_file=base.state_file,
        missing_icons_file=base.missing_icons_file,
        cache_dir=base.cache_dir,
        cards_cache_dir=base.cards_cache_dir,
        previews_dir=base.previews_dir,
    )
    run_publisher(
        config,
        inspect_only=args.inspect_only,
        verify_bot=args.verify_bot,
        prepare_only=args.prepare_only,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
