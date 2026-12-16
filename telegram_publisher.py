#!/usr/bin/env python3
"""
MDSROM Telegram Publisher PRO (Web-Card Small-Logo Edition)
- Reads all apps from apps.json with automatic schema/field detection.
- Extracts, validates, resizes (64x64 / 72x72 / 128x128 px) & caches app icons.
- Generates lightweight OpenGraph web-preview cards on GitHub Pages (tg_previews/)
  so Telegram renders a crisp small square logo next to the app name via
  sendMessage + link_preview_options(prefer_small_media=True).
- Prevents duplicates via atomic telegram_state.json and logs missing icons.
- Includes built-in 12-point self-test suite (--self-test).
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
    apps_source: str = "https://majeed2005930.github.io/mdsrom-apps/apps.json"
    pages_base_url: str = "https://majeed2005930.github.io/mdsrom-apps"

    bot_token: str = ""
    channel_id: str = ""

    publish_mode: str = "test"      # "test" | "live"
    display_mode: str = "web_card"  # "web_card" | "small_preview" | "compact_card" | "icon_photo"
    batch_size: int = 20
    delay_seconds: float = 3.5
    pages_wait_seconds: int = 150

    icon_size: int = 72             # 64, 72, or 128 px
    icon_format: str = "PNG"        # "PNG" | "JPEG"
    icon_quality: int = 88
    icon_bg_color: str = "#F3F4F6"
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
        icon_size = _env_int("ICON_SIZE", 72, minimum=32)
        if icon_size not in (64, 72, 128):
            icon_size = 128 if icon_size >= 100 else (72 if icon_size >= 68 else 64)

        publish_mode = os.getenv("PUBLISH_MODE", "test").strip().lower()
        if publish_mode not in {"test", "live"}:
            publish_mode = "test"

        display_mode = os.getenv("DISPLAY_MODE", "web_card").strip().lower()
        if display_mode not in {"web_card", "small_preview", "compact_card", "icon_photo"}:
            display_mode = "web_card"

        icon_format = os.getenv("ICON_FORMAT", "PNG").strip().upper()
        if icon_format not in {"PNG", "JPEG"}:
            icon_format = "PNG"

        apps_source = os.getenv(
            "APPS_JSON_URL",
            "https://majeed2005930.github.io/mdsrom-apps/apps.json",
        ).strip()
        default_pages_base = (
            apps_source.rsplit("/", 1)[0]
            if apps_source.startswith(("http://", "https://"))
            else "https://majeed2005930.github.io/mdsrom-apps"
        )

        return cls(
            apps_source=apps_source,
            pages_base_url=os.getenv("PAGES_BASE_URL", default_pages_base).strip().rstrip("/"),
            bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
            channel_id=os.getenv("TELEGRAM_CHANNEL_ID", "").strip(),
            publish_mode=publish_mode,
            display_mode=display_mode,
            batch_size=_env_int("BATCH_SIZE", 20, minimum=1),
            delay_seconds=_env_float("DELAY_SECONDS", 3.5, minimum=0.5),
            pages_wait_seconds=_env_int("PAGES_WAIT_SECONDS", 150, minimum=10),
            icon_size=icon_size,
            icon_format=icon_format,
            icon_quality=_env_int("ICON_QUALITY", 88, minimum=60),
            icon_bg_color=os.getenv("ICON_BG_COLOR", "#F3F4F6").strip() or "#F3F4F6",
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
    """Prevents TELEGRAM_BOT_TOKEN from ever leaking into logs."""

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
# 3. ATOMIC STATE & MISSING ICONS MANAGER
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
    SCHEMA_VERSION = 2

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
            logging.getLogger("mdsrom.state").error(
                "Corrupt state file (%s). Backing up to %s.", exc, backup
            )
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
            for legacy_key in ("published_ids", "sent", "ids"):
                if isinstance(raw.get(legacy_key), list):
                    for item in raw[legacy_key]:
                        if item and str(item) not in state["published"]:
                            state["published"][str(item)] = {"migrated": True}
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

    def is_published(self, app_id: str) -> bool:
        return app_id in self.state["published"]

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
        persist: bool = True,
    ) -> None:
        self.state["published"][app_id] = {
            "name": name,
            "version": version,
            "message_id": message_id,
            "has_icon": has_icon,
            "display_mode": display_mode,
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
# 4. IMAGE EXTRACTOR, VALIDATOR, RESIZER & WEB-CARD GENERATOR
# ==============================================================================
@dataclass
class IconResult:
    success: bool
    icon_path: Path | None = None
    card_path: Path | None = None
    preview_page_path: Path | None = None
    preview_page_url: str = ""
    public_icon_url: str = ""
    source_url: str = ""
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
        self._font_bold = self._load_font(bold=True, size=24)
        self._font_sub = self._load_font(bold=False, size=16)
        self._font_badge = self._load_font(bold=True, size=13)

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

        for k, v in raw_app.items():
            kl = k.lower()
            if any(tok in kl for tok in ("icon", "logo", "image", "thumb", "avatar")):
                _collect(v)

        localized = raw_app.get("localized")
        if isinstance(localized, dict):
            for lang_data in localized.values():
                if isinstance(lang_data, dict) and "icon" in lang_data:
                    _collect(lang_data["icon"])

        return found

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
                    return re.sub(r"=w\d+-h\d+.*", "=s128", icon_url)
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
                    "icon.png",
                    "logo.png",
                    "fastlane/metadata/android/en-US/images/icon.png",
                    "app/src/main/ic_launcher-playstore.png",
                ):
                    candidates.append(f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{rel}")
            candidates.append(f"https://github.com/{owner}.png?size=128")
            break
        return candidates

    def _discover_website_icon(self, official_url: str) -> list[str]:
        norm = self._normalize_url(official_url)
        if not norm or "github.com" in norm or "play.google.com" in norm:
            return []
        candidates: list[str] = []
        try:
            resp = self.session.get(
                norm,
                timeout=self.config.http_timeout,
                headers={"User-Agent": "Mozilla/5.0 (compatible; MDSROMBot/2.0)"},
                stream=True,
            )
            if resp.status_code != 200 or "text/html" not in resp.headers.get("Content-Type", "").lower():
                return []
            html_text = resp.raw.read(180_000, decode_content=True).decode("utf-8", errors="ignore")
            patterns = (
                r'<link[^>]+rel=["\'][^"\']*apple-touch-icon[^"\']*["\'][^>]+href=["\']([^"\']+)["\']',
                r'<link[^>]+href=["\']([^"\']+)["\'][^>]+rel=["\'][^"\']*apple-touch-icon[^"\']*["\']',
                r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
                r'<link[^>]+rel=["\'][^"\']*\bicon\b[^"\']*["\'][^>]+href=["\']([^"\']+)["\']',
            )
            for pat in patterns:
                for match in re.findall(pat, html_text, re.IGNORECASE):
                    full = urljoin(norm, match.strip())
                    if full not in candidates and not full.lower().endswith(".svg"):
                        candidates.append(full)
        except requests.RequestException:
            return []
        return candidates[:4]

    def _icon_target_path(self, app_id: str) -> Path:
        slug = self._app_slug(app_id)
        ext = "jpg" if self.config.icon_format == "JPEG" else "png"
        if self.config.display_mode == "web_card":
            return self.public_icons_dir / f"{slug}_{self.config.icon_size}.{ext}"
        return self.config.cache_dir / f"{slug}_{self.config.icon_size}.{ext}"

    def _download_and_validate_image(self, url: str) -> tuple[bytes | None, str]:
        try:
            resp = self.session.get(
                url,
                timeout=self.config.http_timeout,
                stream=True,
                headers={"User-Agent": "Mozilla/5.0 (compatible; MDSROMBot/2.0)"},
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

    def process_image_bytes(self, raw_bytes: bytes, output_path: Path) -> tuple[int, int, int]:
        """Proportionally resizes icon to exact square (64/72/128 px) without distortion."""
        target = self.config.icon_size
        bg_rgb = ImageColor.getrgb(self.config.icon_bg_color)

        with Image.open(io.BytesIO(raw_bytes)) as src:
            if getattr(src, "is_animated", False):
                src.seek(0)
            src = ImageOps.exif_transpose(src)
            rgba = src.convert("RGBA")
            rgba.thumbnail((target, target), LANCZOS)

            canvas = Image.new("RGBA", (target, target), (*bg_rgb, 255))
            canvas.alpha_composite(rgba, ((target - rgba.width) // 2, (target - rgba.height) // 2))

            final_rgb = canvas.convert("RGB")
            output_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_out = output_path.with_suffix(output_path.suffix + ".tmp")

            if self.config.icon_format == "JPEG":
                final_rgb.save(
                    tmp_out,
                    format="JPEG",
                    quality=self.config.icon_quality,
                    optimize=True,
                    progressive=True,
                )
            else:
                final_rgb.save(tmp_out, format="PNG", optimize=True, compress_level=9)

            tmp_out.replace(output_path)

        return target, target, output_path.stat().st_size

    def build_web_preview_page(
        self,
        app_id: str,
        icon_path: Path,
        display_name: str,
        name_ar: str,
        version: str,
        category: str,
        summary: str,
        apk_url: str,
        official_url: str,
    ) -> tuple[Path, str, str]:
        """
        Creates a lightweight OpenGraph HTML page (twitter:card=summary) hosted on GitHub Pages.
        Telegram crawls this page and renders a tiny square app icon right beside the title & info.
        """
        slug = self._app_slug(app_id)
        self.config.previews_dir.mkdir(parents=True, exist_ok=True)
        html_path = self.config.previews_dir / f"{slug}.html"

        base = self.config.pages_base_url.rstrip("/")
        rel_dir = self.config.previews_dir.as_posix().strip("/")
        public_icon_url = f"{base}/{rel_dir}/icons/{icon_path.name}"
        preview_page_url = f"{base}/{rel_dir}/{html_path.name}"

        title_parts = [display_name]
        if version:
            title_parts.append(f"v{version.lstrip('vV')}")
        og_title = " • ".join(title_parts)

        desc_parts = [p for p in (name_ar, f"التصنيف: {category}", summary) if p]
        og_desc = " | ".join(desc_parts)[:180] or f"تحميل {display_name} عبر {self.config.project_name}"

        redirect_target = apk_url or official_url or self.config.hub_fallback_url
        mime = "image/jpeg" if icon_path.suffix.lower() in {".jpg", ".jpeg"} else "image/png"
        e = html.escape

        html_doc = f"""<!doctype html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{e(og_title)} | {e(self.config.channel_title)}</title>
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="{e(self.config.project_name)} • {e(self.config.channel_title)}">
  <meta property="og:title" content="{e(og_title)}">
  <meta property="og:description" content="{e(og_desc)}">
  <meta property="og:url" content="{e(preview_page_url, quote=True)}">
  <meta property="og:image" content="{e(public_icon_url, quote=True)}">
  <meta property="og:image:type" content="{mime}">
  <meta property="og:image:width" content="{self.config.icon_size}">
  <meta property="og:image:height" content="{self.config.icon_size}">
  <meta name="twitter:card" content="summary">
  <meta name="twitter:title" content="{e(og_title)}">
  <meta name="twitter:description" content="{e(og_desc)}">
  <meta name="twitter:image" content="{e(public_icon_url, quote=True)}">
  <meta http-equiv="refresh" content="0; url={e(redirect_target, quote=True)}">
</head>
<body style="font-family:sans-serif;background:#0d121e;color:#f8fafc;text-align:center;padding:32px">
  <img src="{e(public_icon_url, quote=True)}" width="{self.config.icon_size}" height="{self.config.icon_size}" alt="{e(display_name)}" style="border-radius:14px">
  <h2>{e(og_title)}</h2>
  <p>{e(og_desc)}</p>
  <p><a href="{e(redirect_target, quote=True)}" style="color:#d4af37">الانتقال لتحميل التطبيق</a></p>
</body>
</html>
"""
        tmp_html = html_path.with_suffix(".html.tmp")
        tmp_html.write_text(html_doc, encoding="utf-8")
        tmp_html.replace(html_path)
        return html_path, preview_page_url, public_icon_url

    def build_compact_card(
        self, app_id: str, icon_path: Path, display_name: str, version: str, category: str
    ) -> Path:
        slug = self._app_slug(f"{app_id}:{display_name}:{version}:{category}:{self.config.icon_size}")
        card_path = self.config.cards_cache_dir / f"{slug}.png"
        if card_path.exists() and card_path.stat().st_size > 0:
            return card_path

        card_w, card_h = 600, 96
        card = Image.new("RGBA", (card_w, card_h), (13, 18, 30, 255))
        draw = ImageDraw.Draw(card)
        draw.rounded_rectangle([(1, 1), (card_w - 2, card_h - 2)], radius=14, outline=(38, 52, 78, 255), width=2)
        draw.rounded_rectangle([(0, 14), (5, card_h - 14)], radius=3, fill=(212, 175, 55, 255))

        icon_size = min(self.config.icon_size, 72)
        with Image.open(icon_path) as ic:
            ic_rgba = ic.convert("RGBA").resize((icon_size, icon_size), LANCZOS)

        mask = Image.new("L", (icon_size, icon_size), 0)
        ImageDraw.Draw(mask).rounded_rectangle([(0, 0), (icon_size - 1, icon_size - 1)], radius=14, fill=255)
        icon_x = 18
        icon_y = (card_h - icon_size) // 2
        card.paste(ic_rgba, (icon_x, icon_y), mask)

        def _ascii_safe(text: str, fallback: str, max_len: int) -> str:
            cleaned = "".join(ch for ch in text if 32 <= ord(ch) <= 126).strip() or fallback
            return (cleaned[: max_len - 1] + "...") if len(cleaned) > max_len else cleaned

        text_x = icon_x + icon_size + 18
        draw.text((text_x, 18), _ascii_safe(display_name, "MDSROM App", 32), fill=(248, 250, 252, 255), font=self._font_bold)
        draw.text(
            (text_x, 52),
            f"v{_ascii_safe(version, 'Latest', 18).lstrip('vV')}  |  {_ascii_safe(category, 'Android', 22)}",
            fill=(148, 163, 184, 255),
            font=self._font_sub,
        )
        draw.rounded_rectangle([(card_w - 94, 14), (card_w - 14, 38)], radius=8, fill=(26, 36, 56, 255))
        draw.text((card_w - 84, 19), "MDSROM", fill=(212, 175, 55, 255), font=self._font_badge)

        tmp_card = card_path.with_suffix(".tmp")
        card.convert("RGB").save(tmp_card, format="PNG", optimize=True)
        tmp_card.replace(card_path)
        return card_path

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
    ) -> IconResult:
        target_path = self._icon_target_path(app_id)
        json_urls = self.extract_json_icon_urls(raw_app)

        def _finalize(
            icon_path: Path,
            source_url: str,
            downloaded: bool,
            resized: bool,
            from_cache: bool,
            w: int,
            h: int,
            size_bytes: int,
            checked_urls: list[str],
        ) -> IconResult:
            card_path = None
            preview_page_path = None
            preview_page_url = ""
            public_icon_url = ""

            if self.config.display_mode == "web_card":
                preview_page_path, preview_page_url, public_icon_url = self.build_web_preview_page(
                    app_id=app_id,
                    icon_path=icon_path,
                    display_name=display_name,
                    name_ar=name_ar,
                    version=version,
                    category=category,
                    summary=summary,
                    apk_url=apk_url,
                    official_url=official_url,
                )
            elif self.config.display_mode == "compact_card":
                card_path = self.build_compact_card(app_id, icon_path, display_name, version, category)

            return IconResult(
                success=True,
                icon_path=icon_path,
                card_path=card_path,
                preview_page_path=preview_page_path,
                preview_page_url=preview_page_url,
                public_icon_url=public_icon_url,
                source_url=source_url,
                downloaded=downloaded,
                resized=resized,
                from_cache=from_cache,
                width=w,
                height=h,
                file_size=size_bytes,
                checked_urls=checked_urls,
            )

        if target_path.exists() and target_path.stat().st_size > 0:
            try:
                with Image.open(target_path) as cached:
                    w, h = cached.size
                if w == self.config.icon_size and h == self.config.icon_size:
                    return _finalize(
                        icon_path=target_path,
                        source_url=json_urls[0] if json_urls else "cached",
                        downloaded=False,
                        resized=False,
                        from_cache=True,
                        w=w,
                        h=h,
                        size_bytes=target_path.stat().st_size,
                        checked_urls=json_urls[:3],
                    )
            except (UnidentifiedImageError, OSError):
                target_path.unlink(missing_ok=True)

        candidates = list(json_urls)
        if self.config.enable_external_icon_lookup:
            for gh_url in self._discover_github_icons([official_url, apk_url]):
                if gh_url not in candidates:
                    candidates.append(gh_url)

        checked: list[str] = []
        last_error = "no_icon_url_found"

        def _try_urls(urls: list[str]) -> tuple[bytes | None, str]:
            nonlocal last_error
            for candidate in urls:
                if candidate in checked:
                    continue
                checked.append(candidate)
                raw_bytes, status = self._download_and_validate_image(candidate)
                if raw_bytes is not None:
                    return raw_bytes, candidate
                last_error = f"{status} ({candidate[:80]})"
            return None, ""

        raw_bytes, winner_url = _try_urls(candidates)

        if raw_bytes is None and self.config.enable_external_icon_lookup:
            extra: list[str] = []
            gp_url = self._discover_google_play_icon(package_name)
            if gp_url:
                extra.append(gp_url)
            if official_url:
                extra.extend(self._discover_website_icon(official_url))
            raw_bytes, winner_url = _try_urls(extra)

        if raw_bytes is None:
            return IconResult(success=False, checked_urls=checked, error=last_error)

        try:
            w, h, size_bytes = self.process_image_bytes(raw_bytes, target_path)
            return _finalize(
                icon_path=target_path,
                source_url=winner_url,
                downloaded=True,
                resized=True,
                from_cache=False,
                w=w,
                h=h,
                size_bytes=size_bytes,
                checked_urls=checked,
            )
        except Exception as exc:  # noqa: BLE001
            return IconResult(success=False, checked_urls=checked, error=f"resize_error:{type(exc).__name__}")


# ==============================================================================
# 5. CATALOG LOADER & TELEGRAM POST FORMATTER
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
    raw: dict[str, Any]


@dataclass
class RunStats:
    total_apps: int = 0
    apps_with_icons: int = 0
    apps_without_icons: int = 0
    images_downloaded: int = 0
    images_resized: int = 0
    images_cached: int = 0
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

    if not name_ar and isinstance(localized.get("ar"), dict):
        name_ar = _clean_text(localized["ar"].get("name"), 120)
    if not name_en and isinstance(localized.get("en-US"), dict):
        name_en = _clean_text(localized["en-US"].get("name"), 120)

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

    summary_ar = _clean_text(_pick_field(raw, ("summary_ar", "desc_ar", "description_ar")), 280)
    summary_raw = _pick_field(raw, ("summary", "short_desc", "description", "desc", "about"))
    if not summary_ar and isinstance(localized.get("ar"), dict):
        summary_ar = _clean_text(localized["ar"].get("summary"), 280)
    summary = summary_ar or _clean_text(summary_raw, 280)

    apk_url = _valid_http_url(
        _clean_text(_pick_field(raw, ("apk", "apk_url", "download", "download_url", "direct_url", "file", "url")))
    )
    official_url = _valid_http_url(
        _clean_text(
            _pick_field(
                raw,
                ("official", "official_url", "website", "web", "source", "source_url", "homepage", "repo", "github", "play_url"),
            )
        )
    )
    if official_url == apk_url:
        official_url = ""

    stable_id = (
        _clean_text(_pick_field(raw, ("id", "package", "packageName", "package_name", "slug")), 180)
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
        wrapper_found = False
        for key in ("apps", "items", "data", "applications", "packages", "results"):
            if isinstance(data.get(key), list):
                raw_items = [("", item) for item in data[key] if isinstance(item, dict)]
                wrapper_found = True
                break
        if not wrapper_found:
            raw_items = [(str(k), v) for k, v in data.items() if isinstance(v, dict)]
    else:
        raise ValueError(f"Unsupported apps.json top-level type: {type(data).__name__}")

    discovered_keys: set[str] = set()
    records: list[AppRecord] = []
    for fallback_key, raw_obj in raw_items:
        discovered_keys.update(raw_obj.keys())
        rec = normalize_app_record(raw_obj, fallback_key=fallback_key)
        if rec is not None:
            records.append(rec)

    logger.info(
        "Catalog parsed: %d apps | Fields (%d): %s",
        len(records),
        len(discovered_keys),
        ", ".join(sorted(discovered_keys)[:25]),
    )
    return records, discovered_keys


def format_post_html(app: AppRecord, config: PublisherConfig, has_icon: bool) -> str:
    e = html.escape
    badge = "📱" if has_icon else "📦"
    lines: list[str] = [
        f"<b>{e(config.project_name)}</b> • <code>{e(config.channel_title)}</code>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"{badge} <b>{e(app.name_en)}</b>",
    ]
    if app.name_ar:
        lines.append(f"🏷 <b>الاسم العربي:</b> {e(app.name_ar)}")
    if app.version:
        lines.append(f"⚙️ <b>الإصدار:</b> <code>{e(app.version)}</code>")
    lines.append(f"📂 <b>التصنيف:</b> {e(app.category)}")

    if app.summary:
        lines.extend(["", f"📝 {e(app.summary)}"])

    links: list[str] = []
    if app.apk_url:
        links.append(f'⬇️ <a href="{e(app.apk_url, quote=True)}">تحميل التطبيق المباشر</a>')
    if app.official_url:
        links.append(f'🌐 <a href="{e(app.official_url, quote=True)}">المصدر الرسمي</a>')
    if links:
        lines.extend(["", "  |  ".join(links)])

    if not has_icon:
        lines.append("\n<i>ℹ️ لم يتوفر شعار موثوق لهذا التطبيق في المصدر حالياً.</i>")

    lines.append(f"\n#{re.sub(r'[^A-Za-z0-9_]', '', config.channel_title)} #MDSROM")
    text = "\n".join(lines)
    return (text[:990].rstrip() + "…") if len(text) > 1000 else text


def build_inline_keyboard(app: AppRecord) -> dict[str, Any] | None:
    buttons: list[dict[str, str]] = []
    if app.apk_url:
        buttons.append({"text": "⬇️ تحميل التطبيق", "url": app.apk_url})
    if app.official_url:
        buttons.append({"text": "🌐 المصدر الرسمي", "url": app.official_url})
    return {"inline_keyboard": [buttons]} if buttons else None


# ==============================================================================
# 6. TELEGRAM BOT API CLIENT & GITHUB PAGES READINESS CHECK
# ==============================================================================
class TelegramClient:
    def __init__(self, bot_token: str, channel_id: str, session: requests.Session, timeout: int) -> None:
        self.bot_token = bot_token
        self.channel_id = channel_id
        self.session = session
        self.timeout = timeout
        self.api_base = f"https://api.telegram.org/bot{bot_token}"

    def _call(
        self,
        method: str,
        payload: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        max_retries: int = 3,
    ) -> dict[str, Any]:
        url = f"{self.api_base}/{method}"
        for attempt in range(1, max_retries + 1):
            try:
                if files:
                    resp = self.session.post(url, data=payload, files=files, timeout=self.timeout + 10)
                else:
                    resp = self.session.post(url, json=payload, timeout=self.timeout)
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
                logging.getLogger("mdsrom.telegram").warning("Telegram 429 hit; sleeping %ds.", sleep_for)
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
            res = self._call("sendPhoto", payload=data, files={"photo": (photo_path.name, fh)})
        return res.get("result", {}).get("message_id")


def wait_for_pages_urls(
    session: requests.Session,
    urls: list[str],
    max_wait_seconds: int,
    logger: logging.Logger,
) -> bool:
    """Polls GitHub Pages until newly pushed preview HTML & icons return HTTP 200."""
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
        logger.info("Waiting for GitHub Pages deployment (attempt %d)...", attempt)
        time.sleep(5)

    logger.warning("Timed out waiting %ds for GitHub Pages preview URLs.", max_wait_seconds)
    return False


def publish_single_app(
    app: AppRecord,
    icon_res: IconResult,
    config: PublisherConfig,
    tg: TelegramClient | None,
    pages_ready: bool = True,
) -> int | None:
    caption_html = format_post_html(app, config, has_icon=icon_res.success)
    keyboard = build_inline_keyboard(app)

    if config.publish_mode == "test" or tg is None:
        return None

    # 1) Web-Card mode (small square app logo right next to app name via OpenGraph preview)
    if config.display_mode == "web_card" and icon_res.success:
        if pages_ready and icon_res.preview_page_url:
            return tg.send_text_post(
                caption_html,
                keyboard,
                preview_url=icon_res.preview_page_url,
                show_above_text=True,
            )
        if icon_res.source_url.startswith("http"):
            return tg.send_text_post(
                caption_html,
                keyboard,
                preview_url=icon_res.source_url,
                show_above_text=True,
            )

    # 2) Direct small_preview mode
    if config.display_mode == "small_preview" and icon_res.success and icon_res.source_url.startswith("http"):
        return tg.send_text_post(caption_html, keyboard, preview_url=icon_res.source_url, show_above_text=True)

    # 3) Photo modes (compact_card / icon_photo)
    if icon_res.success and config.display_mode in {"compact_card", "icon_photo"}:
        photo = (
            icon_res.card_path
            if config.display_mode == "compact_card" and icon_res.card_path and icon_res.card_path.exists()
            else icon_res.icon_path
        )
        if photo and photo.exists():
            try:
                return tg.send_photo_post(photo, caption_html, keyboard)
            except RuntimeError as exc:
                logging.getLogger("mdsrom.publisher").warning(
                    "Photo send failed for '%s' (%s); falling back to text post.", app.name_en, exc
                )

    return tg.send_text_post(caption_html, keyboard)


# ==============================================================================
# 7. MAIN RUNNER & SUMMARY REPORT
# ==============================================================================
def print_summary(stats: RunStats, config: PublisherConfig, state_total: int, prepare_only: bool) -> None:
    mode_label = "PREPARE-ONLY" if prepare_only else config.publish_mode.upper()
    print(
        f"""
============================================================
         MDSROM TELEGRAM PUBLISHER PRO - RUN REPORT
============================================================
Mode               : {mode_label}
Display Mode       : {config.display_mode} (Icon: {config.icon_size}x{config.icon_size}px)
Total Apps (JSON)  : {stats.total_apps}
Already Published  : {state_total}
Batch Processed    : {stats.batch_processed}
------------------------------------------------------------
Apps With Icons    : {stats.apps_with_icons}
Apps Without Icons : {stats.apps_without_icons}
Images Downloaded  : {stats.images_downloaded}
Images Resized     : {stats.images_resized}
Images From Cache  : {stats.images_cached}
------------------------------------------------------------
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
            raise SystemExit("ERROR: TELEGRAM_BOT_TOKEN and TELEGRAM_CHANNEL_ID must be set in Secrets/ENV.")
        tg = TelegramClient(config.bot_token, config.channel_id, session, config.http_timeout)
        if verify_bot:
            me = tg.verify_bot()
            logger.info("Bot verified: @%s", me.get("result", {}).get("username", "unknown"))

    apps, _ = load_apps_catalog(config.apps_source, session, config.http_timeout, logger)
    stats.total_apps = len(apps)

    state_mgr = StateManager(config.state_file, config.missing_icons_file)
    img_proc = ImageProcessor(config, session)

    if inspect_only:
        with_raw_icon = sum(1 for a in apps if img_proc.extract_json_icon_urls(a.raw))
        logger.info(
            "INSPECT ONLY: Total=%d | Raw JSON icons=%d | Missing raw=%d | Already published=%d",
            len(apps),
            with_raw_icon,
            len(apps) - with_raw_icon,
            state_mgr.published_count(),
        )
        return stats

    # Select next batch of unpublished apps
    batch_items: list[tuple[AppRecord, IconResult]] = []
    for app in apps:
        if state_mgr.is_published(app.app_id):
            stats.apps_skipped += 1
            continue
        if len(batch_items) >= config.batch_size:
            break

        stats.batch_processed += 1
        try:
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
            )
        except Exception as exc:  # noqa: BLE001
            icon_res = IconResult(success=False, error=f"unexpected_icon_error:{type(exc).__name__}")

        if icon_res.success:
            stats.apps_with_icons += 1
            state_mgr.clear_missing_icon(app.app_id)
            stats.images_downloaded += int(icon_res.downloaded)
            stats.images_resized += int(icon_res.resized)
            stats.images_cached += int(icon_res.from_cache)
            logger.info(
                "[%d/%d] Icon OK: %s (%dx%d, %dB, cache=%s)",
                len(batch_items) + 1,
                config.batch_size,
                app.name_en,
                icon_res.width,
                icon_res.height,
                icon_res.file_size,
                icon_res.from_cache,
            )
        else:
            stats.apps_without_icons += 1
            state_mgr.record_missing_icon(
                app.app_id, app.name_en, app.package, icon_res.checked_urls, icon_res.error
            )
            logger.warning(
                "[%d/%d] No Icon: %s (%s)",
                len(batch_items) + 1,
                config.batch_size,
                app.name_en,
                icon_res.error,
            )

        batch_items.append((app, icon_res))

    if prepare_only:
        state_mgr.save_missing_icons()
        logger.info("Prepare-only complete: generated %d preview assets.", stats.apps_with_icons)
        print_summary(stats, config, state_mgr.published_count(), prepare_only=True)
        return stats

    # Wait for GitHub Pages deployment if publishing live in web_card mode
    pages_ready = True
    if config.publish_mode == "live" and config.display_mode == "web_card":
        probe_urls: list[str] = []
        for _, res in reversed(batch_items):
            if res.success and res.preview_page_url and res.public_icon_url:
                probe_urls = [res.preview_page_url, res.public_icon_url]
                break
        if probe_urls:
            pages_ready = wait_for_pages_urls(session, probe_urls, config.pages_wait_seconds, logger)

    for idx, (app, icon_res) in enumerate(batch_items, start=1):
        try:
            msg_id = publish_single_app(app, icon_res, config, tg, pages_ready=pages_ready)
            if config.publish_mode == "live":
                state_mgr.mark_published(
                    app.app_id, app.name_en, app.version, msg_id, icon_res.success, config.display_mode, persist=True
                )
                stats.apps_published += 1
                logger.info("Published LIVE: %s (message_id=%s)", app.name_en, msg_id)
                if idx < len(batch_items):
                    time.sleep(config.delay_seconds)
            else:
                stats.apps_published += 1
                logger.info(
                    "[TEST MODE] Simulated OK: %s (has_icon=%s, preview=%s)",
                    app.name_en,
                    icon_res.success,
                    icon_res.preview_page_url or "none",
                )
        except Exception as exc:  # noqa: BLE001
            stats.apps_failed += 1
            logger.error("Failed '%s' (%s): %s", app.name_en, app.app_id, exc)
            if config.publish_mode == "live":
                state_mgr.mark_failed(app.app_id, app.name_en, str(exc), persist=True)
            continue

    state_mgr.save_missing_icons()
    print_summary(stats, config, state_mgr.published_count(), prepare_only=False)
    return stats


# ==============================================================================
# 8. BUILT-IN MANDATORY 12-POINT SELF-TEST SUITE (--self-test)
# ==============================================================================
def run_self_tests() -> int:
    def _make_png(w: int, h: int, rgba: tuple[int, int, int, int]) -> bytes:
        buf = io.BytesIO()
        Image.new("RGBA", (w, h), rgba).save(buf, format="PNG")
        return buf.getvalue()

    class _FakeResp:
        def __init__(self, code: int, content: bytes, ctype: str = "image/png") -> None:
            self.status_code = code
            self._content = content
            self.headers = {"Content-Type": ctype}
            self.text = content.decode("utf-8", errors="ignore")
            self.raw = io.BytesIO(content)

        def iter_content(self, chunk_size: int = 16384):
            for i in range(0, len(self._content), chunk_size):
                yield self._content[i : i + chunk_size]

    class _Suite(unittest.TestCase):
        def setUp(self) -> None:
            self.tmpdir = tempfile.TemporaryDirectory()
            self.root = Path(self.tmpdir.name)
            self.cfg = PublisherConfig(
                apps_source=str(self.root / "apps.json"),
                pages_base_url="https://majeed2005930.github.io/mdsrom-apps",
                publish_mode="test",
                display_mode="web_card",
                icon_size=72,
                batch_size=10,
                enable_external_icon_lookup=False,
                state_file=self.root / "telegram_state.json",
                missing_icons_file=self.root / "missing_icons.json",
                cache_dir=self.root / "cache_icons",
                cards_cache_dir=self.root / "cache_cards",
                previews_dir=self.root / "tg_previews",
            )

        def tearDown(self) -> None:
            self.tmpdir.cleanup()

        def test_01_02_catalog_load_and_count(self) -> None:
            sample = [
                {"id": "com.a.1", "name": "App One", "ver": "1.0", "icon": "https://ex.com/1.png"},
                {"package": "com.a.2", "title": "App Two", "version": "2.0", "image": "icons/2.png"},
                {"name": "App Three"},
            ]
            Path(self.cfg.apps_source).write_text(json.dumps(sample), encoding="utf-8")
            apps, keys = load_apps_catalog(self.cfg.apps_source, MagicMock(), 10, MagicMock())
            self.assertEqual(len(apps), 3)
            self.assertIn("icon", keys)

        def test_03_06_icon_validation_resize_webcard_and_cache(self) -> None:
            big_png = _make_png(1024, 512, (20, 120, 220, 180))
            sess = MagicMock()
            sess.get.side_effect = [
                _FakeResp(200, b"<html>Not image</html>", "text/html"),
                _FakeResp(200, big_png, "image/png"),
            ]
            proc = ImageProcessor(self.cfg, sess)
            raw_app = {"id": "com.demo", "name": "Demo", "icon": "https://x/bad", "logo": "https://x/good.png"}
            res = proc.resolve_app_icon(
                "com.demo", raw_app, "Demo", "تجربة", "1.0", "Tools", "Summary", "com.demo", "https://ex.com/a.apk", ""
            )
            self.assertTrue(res.success and res.downloaded and res.resized)
            self.assertEqual((res.width, res.height), (72, 72))
            self.assertIsNotNone(res.preview_page_path)
            html_text = res.preview_page_path.read_text(encoding="utf-8")
            self.assertIn('name="twitter:card" content="summary"', html_text)
            self.assertIn('property="og:image"', html_text)
            self.assertIn("Demo", html_text)

            cached = proc.resolve_app_icon(
                "com.demo", raw_app, "Demo", "تجربة", "1.0", "Tools", "Summary", "com.demo", "https://ex.com/a.apk", ""
            )
            self.assertTrue(cached.from_cache and not cached.downloaded)

        def test_07_missing_icon_fallback(self) -> None:
            app = normalize_app_record({"id": "com.no.icon", "name": "NoIcon", "ver": "1.0"})
            assert app is not None
            post = format_post_html(app, self.cfg, has_icon=False)
            self.assertIn("📦", post)

        def test_08_09_deduplication_and_state_reload(self) -> None:
            m1 = StateManager(self.cfg.state_file, self.cfg.missing_icons_file)
            m1.mark_published("com.unique", "Unique", "1.0", 101, True, "web_card")
            m2 = StateManager(self.cfg.state_file, self.cfg.missing_icons_file)
            self.assertTrue(m2.is_published("com.unique"))
            self.assertEqual(m2.published_count(), 1)

        def test_10_12_dry_run_and_corrupt_record_resilience(self) -> None:
            sample = [
                {"id": "com.ok.1", "name": "Good <App> & Co", "ver": "1.0", "apk": "https://ex.com/a.apk"},
                {"broken": True},
                {"id": "com.ok.2", "name": "Bad Icon App", "icon": "invalid-url"},
            ]
            Path(self.cfg.apps_source).write_text(json.dumps(sample), encoding="utf-8")
            stats = run_publisher(self.cfg)
            self.assertEqual(stats.total_apps, 2)
            self.assertEqual(stats.apps_published, 2)
            self.assertEqual(stats.apps_failed, 0)

        def test_11_python_and_yaml_separation(self) -> None:
            py_compile.compile(str(Path(__file__).resolve()), doraise=True)
            yml = Path(__file__).resolve().parent / ".github" / "workflows" / "telegram.yml"
            if yml.exists():
                import yaml

                parsed = yaml.safe_load(yml.read_text(encoding="utf-8"))
                self.assertIsInstance(parsed, dict)
                self.assertIn("jobs", parsed)

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(_Suite)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


# ==============================================================================
# 9. CLI ENTRYPOINT
# ==============================================================================
def main() -> int:
    parser = argparse.ArgumentParser(description="MDSROM Telegram Publisher PRO")
    parser.add_argument("--mode", choices=("test", "live"), help="Override PUBLISH_MODE")
    parser.add_argument("--display-mode", choices=("web_card", "small_preview", "compact_card", "icon_photo"))
    parser.add_argument("--batch-size", type=int, help="Max apps per run")
    parser.add_argument("--icon-size", type=int, choices=(64, 72, 128), help="Target icon size in pixels")
    parser.add_argument("--source", type=str, help="Override apps.json URL or local file path")
    parser.add_argument("--inspect-only", action="store_true", help="Inspect JSON fields & icon count only")
    parser.add_argument("--prepare-only", action="store_true", help="Build preview icons/HTML only without sending")
    parser.add_argument("--verify-bot", action="store_true", help="Verify Telegram bot via getMe")
    parser.add_argument("--self-test", action="store_true", help="Run built-in 12-point test suite")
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
        icon_size=args.icon_size or base.icon_size,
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
