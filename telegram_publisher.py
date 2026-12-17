#!/usr/bin/env python3
"""
MDSROM Telegram Publisher PRO (Strict Popular Apps + Auto-Updates + Direct APK Edition)
- Publishes ONLY famous, heavily searched & downloaded apps via a strict allowlist
  (exact official Android package IDs or exact normalized app names) and blocks all
  obscure apps, plugins, sticker packs, themes, wallpapers, and test/nightly builds.
- Automatically detects and republishes NEW VERSION UPDATES for those famous apps.
- Uploads genuine APK files directly to Telegram (<= 48 MB) with crisp square thumbnails,
  falling back cleanly to lightweight OpenGraph web_card for larger APKs.
- Includes built-in self-test suite (--self-test).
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

# ==============================================================================
# STRICT POPULAR APPS ALLOWLIST (EXACT PACKAGES & EXACT NAMES ONLY)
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
    "remote control",
    "keyboard layout",
    "dictionary",
    "wordlist",
    "language pack",
)

STRICT_POPULAR_PACKAGES: frozenset[str] = frozenset(
    {
        # Messaging & Social
        "com.whatsapp",
        "com.whatsapp.w4b",
        "org.telegram.messenger",
        "org.telegram.messenger.web",
        "org.thunderdog.challegram",
        "tw.nekomimi.nekogram",
        "org.thoughtcrime.securesms",
        "com.facebook.katana",
        "com.facebook.lite",
        "com.facebook.orca",
        "com.instagram.android",
        "com.instagram.barcelona",
        "com.zhiliaoapp.musically",
        "com.ss.android.ugc.trill",
        "com.snapchat.android",
        "com.twitter.android",
        "com.discord",
        "com.viber.voip",
        "com.imo.android.imoim",
        "us.zoom.videomeetings",
        "com.linkedin.android",
        "com.pinterest",
        "com.reddit.frontpage",
        "com.truecaller",
        # Browsers & Download Managers
        "com.android.chrome",
        "org.mozilla.firefox",
        "org.mozilla.fennec_fdroid",
        "com.brave.browser",
        "com.opera.browser",
        "com.opera.mini.native",
        "com.microsoft.emmx",
        "com.duckduckgo.mobile.android",
        "org.torproject.torbrowser",
        "com.kiwibrowser.browser",
        "com.junkfood.seal",
        "com.dv.adm",
        "idm.internet.download.manager",
        "idm.internet.download.manager.plus",
        "com.tachibana.downloader",
        # Video, Audio & Streaming
        "com.google.android.youtube",
        "com.google.android.apps.youtube.music",
        "app.revanced.manager.flutter",
        "org.schabi.newpipe",
        "com.github.libretube",
        "infinityloop1309.newpipeenhanced",
        "org.videolan.vlc",
        "com.mxtech.videoplayer.ad",
        "com.mxtech.videoplayer.pro",
        "org.xbmc.kodi",
        "com.spotify.music",
        "com.soundcloud.android",
        "com.anghami",
        "com.shazam.android",
        "com.netflix.mediaclient",
        "net.mbc.shahid",
        "com.stremio.one",
        "com.nst.iptvsmarterstvbox",
        "ar.tvplayer.tv",
        "de.danoeh.antennapod",
        # Photo, Video Editing & Design
        "com.lemon.lvoverseas",
        "com.camerasideas.instashot",
        "com.nexstreaming.app.kinemasterfree",
        "com.alightcreative.motion",
        "com.frontrow.vlog",
        "com.picsart.studio",
        "com.canva.editor",
        "com.adobe.lrmobile",
        "com.niksoftware.snapseed",
        "com.imaginstudio.imagetools.pixellab",
        "jp.ne.ibis.ibispaintx.app",
        "com.bigwinepot.nwdn.international",
        # VPN, Proxy & Ad-Blockers
        "com.wireguard.android",
        "de.blinkt.openvpn",
        "net.openvpn.openvpn",
        "app.hiddify.com",
        "com.v2ray.ang",
        "moe.nb4a",
        "io.nekohasekai.sfa",
        "com.psiphon3",
        "ch.protonvpn.android",
        "com.cloudflare.onedotonedotonedotone",
        "com.adguard.android",
        "org.adaway",
        "org.blokada.origin.alarm",
        "com.celzero.bravedns",
        "eu.faircode.netguard",
        # Stores, System, Root, Files & Core Utilities
        "org.fdroid.fdroid",
        "com.aurora.store",
        "com.looker.droidify",
        "dev.imranr.obtainium",
        "com.termux",
        "moe.shizuku.privileged.api",
        "com.topjohnwu.magisk",
        "me.weishu.kernelsu",
        "ru.zdevs.zarchiver",
        "com.rarlab.rar",
        "bin.mt.plus",
        "com.mixplorer",
        "pl.solidexplorer2",
        "com.cxinventor.file.explorer",
        "com.amaze.filemanager",
        "org.fossify.filemanager",
        "org.fossify.gallery",
        "com.google.android.apps.nbu.files",
        "org.localsend.localsend_app",
        "org.kde.kdeconnect_tp",
        "com.lenovo.anyshare.gps",
        "cn.xender",
        "com.intsig.camscanner",
        "cn.wps.moffice_eng",
        "com.microsoft.office.officehubrow",
        "com.google.android.apps.translate",
        "com.google.android.apps.maps",
        "com.google.android.apps.docs",
        "com.google.android.inputmethod.latin",
        "com.touchtype.swiftkey",
        "com.x8bit.bitwarden",
        "com.kunzisoft.keepass.free",
        "com.beemdevelopment.aegis",
        "com.google.android.apps.authenticator2",
        "com.cpuid.cpu_z",
        "ru.andr7e.deviceinfohw",
        "org.zwanoo.android.speedtest",
        "com.vrem.wifianalyzer",
        "com.arlosoft.macrodroid",
        "net.dinglisch.android.taskerm",
        "eu.sisik.hackendebug",
        "com.draco.ladb",
        "app.organicmaps",
        "net.osmand.plus",
        "org.kiwix.kiwixmobile",
        "com.nutomic.syncthingandroid",
        "com.fsck.k9",
        "net.thunderbird.android",
        "com.ichi2.anki",
        "md.obsidian",
        # AI & Education / Islamic
        "com.openai.chatgpt",
        "com.google.android.apps.bard",
        "com.anthropic.claude",
        "com.deepseek.chat",
        "ai.perplexity.app.android",
        "com.quran.labs.androidquran",
        "com.bitsmedia.android.muslimpro",
        # Top Games
        "com.tencent.ig",
        "com.dts.freefireth",
        "com.dts.freefiremax",
        "com.mojang.minecraftpe",
        "com.roblox.client",
        "jp.konami.pesam",
        "com.ea.gp.fifamobile",
        "com.kiloo.subwaysurf",
        "com.supercell.clashofclans",
        "com.activision.callofduty.shooter",
    }
)

STRICT_POPULAR_EXACT_NAMES: frozenset[str] = frozenset(
    {
        "whatsapp",
        "whatsapp messenger",
        "whatsapp business",
        "telegram",
        "telegram foss",
        "telegram x",
        "nekogram",
        "signal",
        "facebook",
        "facebook lite",
        "messenger",
        "instagram",
        "threads",
        "tiktok",
        "snapchat",
        "twitter",
        "discord",
        "viber",
        "imo",
        "zoom",
        "linkedin",
        "pinterest",
        "reddit",
        "truecaller",
        "chrome",
        "google chrome",
        "firefox",
        "fennec f droid",
        "brave",
        "brave browser",
        "opera",
        "opera mini",
        "microsoft edge",
        "duckduckgo",
        "tor browser",
        "kiwi browser",
        "seal",
        "1dm",
        "adm",
        "snaptube",
        "vidmate",
        "youtube",
        "youtube music",
        "revanced manager",
        "newpipe",
        "libretube",
        "pipepipe",
        "vlc",
        "vlc for android",
        "mx player",
        "kodi",
        "spotify",
        "soundcloud",
        "anghami",
        "shazam",
        "netflix",
        "shahid",
        "stremio",
        "yacine tv",
        "oscar tv",
        "drama live",
        "antennapod",
        "capcut",
        "inshot",
        "kinemaster",
        "alight motion",
        "picsart",
        "canva",
        "lightroom",
        "snapseed",
        "pixellab",
        "ibispaint x",
        "remini",
        "wireguard",
        "openvpn for android",
        "openvpn connect",
        "hiddify",
        "v2rayng",
        "nekobox",
        "psiphon",
        "psiphon pro",
        "proton vpn",
        "protonvpn",
        "1 1 1 1",
        "adguard",
        "adaway",
        "blokada",
        "rethinkdns",
        "netguard",
        "f droid",
        "aurora store",
        "droid ify",
        "obtainium",
        "termux",
        "shizuku",
        "magisk",
        "kernelsu",
        "zarchiver",
        "rar",
        "mt manager",
        "mixplorer",
        "solid explorer",
        "cx file explorer",
        "amaze",
        "amaze file manager",
        "fossify file manager",
        "fossify gallery",
        "localsend",
        "kde connect",
        "shareit",
        "xender",
        "camscanner",
        "wps office",
        "google translate",
        "google maps",
        "google drive",
        "gboard",
        "swiftkey",
        "bitwarden",
        "keepassdx",
        "aegis authenticator",
        "cpu z",
        "device info hw",
        "speedtest",
        "wifi analyzer",
        "macrodroid",
        "tasker",
        "bugjaeger",
        "organic maps",
        "osmand",
        "kiwix",
        "syncthing",
        "k 9 mail",
        "thunderbird",
        "ankidroid",
        "obsidian",
        "chatgpt",
        "gemini",
        "claude",
        "deepseek",
        "perplexity",
        "quran for android",
        "quran",
        "muslim pro",
        "pubg mobile",
        "free fire",
        "minecraft",
        "roblox",
        "efootball",
        "fc mobile",
        "subway surfers",
        "clash of clans",
        "call of duty mobile",
        "واتساب",
        "تيليجرام",
        "فيسبوك",
        "انستقرام",
        "تيك توك",
        "يوتيوب",
        "كاب كات",
        "ياسين تي في",
        "اوسكار تي في",
    }
)


def _norm_label(text: str) -> str:
    return NON_ALNUM_SPACE_RE.sub(" ", text.lower()).strip()


def is_strictly_popular_app(app: "AppRecord", extra_allowed: tuple[str, ...] = ()) -> bool:
    """
    Ultra-strict allowlist filter:
    1) Immediately blocks plugins, themes, sticker packs, wallpapers, demos, nightly builds.
    2) Allows ONLY exact official package IDs, exact popular app names, or explicit user extras.
    """
    pkg = app.package.strip().lower()
    raw_id = app.app_id.strip().lower()
    name_en_low = app.name_en.strip().lower()
    name_en_norm = _norm_label(app.name_en)
    name_ar_norm = _norm_label(app.name_ar)

    # 1) Hard reject add-ons/packs/test/nightly variants even if they share a famous brand name
    for bad in STRICT_BLOCKED_TERMS:
        if re.search(r"(?<![a-z0-9])" + re.escape(bad) + r"(?![a-z0-9])", name_en_low):
            return False

    # 2) Explicit user-defined extras from EXTRA_POPULAR_APPS (exact package or exact normalized name)
    if extra_allowed:
        for entry in extra_allowed:
            e_raw = entry.strip().lower()
            e_norm = _norm_label(e_raw)
            if not e_raw:
                continue
            if pkg == e_raw or raw_id == e_raw or name_en_norm == e_norm or (name_ar_norm and name_ar_norm == e_norm):
                return True

    # 3) Exact official Android package match
    if pkg in STRICT_POPULAR_PACKAGES or raw_id in STRICT_POPULAR_PACKAGES:
        return True

    # 4) Exact normalized app name match
    if name_en_norm in STRICT_POPULAR_EXACT_NAMES:
        return True
    if name_ar_norm and name_ar_norm in STRICT_POPULAR_EXACT_NAMES:
        return True

    return False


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

    publish_mode: str = "test"        # "test" | "live"
    display_mode: str = "apk_direct"  # "apk_direct" | "web_card" | "small_preview" | "compact_card" | "icon_photo"
    batch_size: int = 15
    delay_seconds: float = 3.5
    pages_wait_seconds: int = 150

    # Strict Popularity & Auto-Update Settings
    strict_popular_only: bool = True
    republish_on_update: bool = True
    extra_popular_apps: tuple[str, ...] = ()

    # Direct APK Upload Settings (Telegram standard Bot API max is 50 MB)
    max_apk_mb: int = 48
    apk_download_timeout: int = 45
    apk_upload_timeout: int = 150

    # Image Processing Settings
    icon_size: int = 128
    icon_format: str = "PNG"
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
        icon_size = _env_int("ICON_SIZE", 128, minimum=32)
        if icon_size not in (64, 72, 128):
            icon_size = 128 if icon_size >= 100 else (72 if icon_size >= 68 else 64)

        publish_mode = os.getenv("PUBLISH_MODE", "test").strip().lower()
        if publish_mode not in {"test", "live"}:
            publish_mode = "test"

        display_mode = os.getenv("DISPLAY_MODE", "apk_direct").strip().lower()
        if display_mode not in {"apk_direct", "web_card", "small_preview", "compact_card", "icon_photo"}:
            display_mode = "apk_direct"

        icon_format = os.getenv("ICON_FORMAT", "PNG").strip().upper()
        if icon_format not in {"PNG", "JPEG"}:
            icon_format = "PNG"

        max_apk_mb = min(_env_int("MAX_APK_MB", 48, minimum=5), 49)

        extra_raw = os.getenv("EXTRA_POPULAR_APPS", "")
        extra_tuple = tuple(x.strip() for x in extra_raw.split(",") if x.strip())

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
            batch_size=_env_int("BATCH_SIZE", 15, minimum=1),
            delay_seconds=_env_float("DELAY_SECONDS", 3.5, minimum=0.5),
            pages_wait_seconds=_env_int("PAGES_WAIT_SECONDS", 150, minimum=10),
            strict_popular_only=_env_bool("STRICT_POPULAR_ONLY", True),
            republish_on_update=_env_bool("REPUBLISH_ON_UPDATE", True),
            extra_popular_apps=extra_tuple,
            max_apk_mb=max_apk_mb,
            apk_download_timeout=_env_int("APK_DOWNLOAD_TIMEOUT", 45, minimum=10),
            apk_upload_timeout=_env_int("APK_UPLOAD_TIMEOUT", 150, minimum=30),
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
# 3. ATOMIC STATE & VERSION UPDATE MANAGER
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

    def needs_publish(self, app_id: str, current_version: str, republish_on_update: bool) -> tuple[bool, bool]:
        """Returns (should_publish, is_update)."""
        prev = self.state["published"].get(app_id)
        if not prev:
            return True, False
        if not republish_on_update or not isinstance(prev, dict):
            return False, False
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
        persist: bool = True,
    ) -> None:
        self.state["published"][app_id] = {
            "name": name,
            "version": version,
            "message_id": message_id,
            "has_icon": has_icon,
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
# 4. IMAGE EXTRACTOR, VALIDATOR, RESIZER, THUMBNAIL & WEB-CARD GENERATOR
# ==============================================================================
@dataclass
class IconResult:
    success: bool
    icon_path: Path | None = None
    thumb_jpg_path: Path | None = None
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
        if self.config.display_mode in {"web_card", "apk_direct"}:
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
        if self.config.display_mode in {"web_card", "apk_direct"}:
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

    def build_telegram_thumbnail(self, app_id: str, icon_path: Path) -> Path:
        slug = self._app_slug(app_id)
        thumb_path = self.config.cache_dir / f"{slug}_thumb_{self.config.icon_size}.jpg"
        if thumb_path.exists() and 0 < thumb_path.stat().st_size <= 190_000:
            return thumb_path

        thumb_dim = min(max(self.config.icon_size, 64), 320)
        with Image.open(icon_path) as ic:
            rgb = ic.convert("RGB")
            if rgb.size != (thumb_dim, thumb_dim):
                rgb = rgb.resize((thumb_dim, thumb_dim), LANCZOS)
            thumb_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_thumb = thumb_path.with_suffix(".jpg.tmp")
            rgb.save(tmp_thumb, format="JPEG", quality=88, optimize=True)
            tmp_thumb.replace(thumb_path)
        return thumb_path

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
        card.paste(ic_rgba, (18, (card_h - icon_size) // 2), mask)

        def _ascii_safe(text: str, fallback: str, max_len: int) -> str:
            cleaned = "".join(ch for ch in text if 32 <= ord(ch) <= 126).strip() or fallback
            return (cleaned[: max_len - 1] + "...") if len(cleaned) > max_len else cleaned

        text_x = 18 + icon_size + 18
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
            thumb_jpg_path = self.build_telegram_thumbnail(app_id, icon_path)
            card_path = None
            preview_page_path = None
            preview_page_url = ""
            public_icon_url = ""

            if self.config.display_mode in {"web_card", "apk_direct"}:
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
                thumb_jpg_path=thumb_jpg_path,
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
    apk_url: str,
    max_mb: int,
    session: requests.Session,
    timeout: int,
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
    raw: dict[str, Any]


@dataclass
class RunStats:
    total_apps: int = 0
    popular_matched: int = 0
    unpopular_blocked: int = 0
    updates_detected: int = 0
    apps_with_icons: int = 0
    apps_without_icons: int = 0
    images_downloaded: int = 0
    images_resized: int = 0
    images_cached: int = 0
    apks_uploaded: int = 0
    apks_fallback: int = 0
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

    logger.info("Catalog parsed: %d total apps.", len(records))
    return records, discovered_keys


def format_post_html(
    app: AppRecord,
    config: PublisherConfig,
    has_icon: bool,
    apk_size_bytes: int = 0,
    is_update: bool = False,
) -> str:
    e = html.escape
    header_line = (
        f"🔄 <b>تحديث جديد متاح الآن</b> • <code>{e(config.channel_title)}</code>"
        if is_update
        else f"🔥 <b>{e(config.project_name)}</b> • <code>{e(config.channel_title)}</code>"
    )
    badge = "📱" if has_icon else "📦"
    lines: list[str] = [
        header_line,
        "━━━━━━━━━━━━━━━━━━━━",
        f"{badge} <b>{e(app.name_en)}</b>",
    ]
    if app.name_ar:
        lines.append(f"🏷 <b>الاسم العربي:</b> {e(app.name_ar)}")
    if app.version:
        ver_label = "الإصدار الجديد" if is_update else "الإصدار"
        lines.append(f"⚙️ <b>{ver_label}:</b> <code>{e(app.version)}</code>")
    lines.append(f"📂 <b>التصنيف:</b> {e(app.category)}")
    if apk_size_bytes > 0:
        lines.append(f"💾 <b>الحجم:</b> <code>{apk_size_bytes / (1024 * 1024):.1f} MB</code> (تحميل مباشر من القناة)")

    if app.summary:
        lines.extend(["", f"📝 {e(app.summary)}"])

    links: list[str] = []
    if app.apk_url:
        link_label = "رابط بديل للتحميل" if apk_size_bytes > 0 else "تحميل التطبيق المباشر"
        links.append(f'⬇️ <a href="{e(app.apk_url, quote=True)}">{link_label}</a>')
    if app.official_url:
        links.append(f'🌐 <a href="{e(app.official_url, quote=True)}">المصدر الرسمي</a>')
    if links:
        lines.extend(["", "  |  ".join(links)])

    if not has_icon:
        lines.append("\n<i>ℹ️ لم يتوفر شعار موثوق لهذا التطبيق في المصدر حالياً.</i>")

    tag = "#تحديث #MDSROM" if is_update else "#MDSROM"
    lines.append(f"\n#{re.sub(r'[^A-Za-z0-9_]', '', config.channel_title)} {tag}")
    text = "\n".join(lines)
    return (text[:990].rstrip() + "…") if len(text) > 1000 else text


def build_inline_keyboard(app: AppRecord, apk_attached: bool = False) -> dict[str, Any] | None:
    buttons: list[dict[str, str]] = []
    if app.apk_url:
        btn_text = "🔗 رابط خارجي بديل" if apk_attached else "⬇️ تحميل التطبيق"
        buttons.append({"text": btn_text, "url": app.apk_url})
    if app.official_url:
        buttons.append({"text": "🌐 المصدر الرسمي", "url": app.official_url})
    return {"inline_keyboard": [buttons]} if buttons else None


# ==============================================================================
# 7. TELEGRAM BOT API CLIENT & GITHUB PAGES READINESS CHECK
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
            res = self._call(
                "sendPhoto",
                payload=data,
                files={"photo": (photo_path.name, fh)},
                custom_timeout=self.timeout + 20,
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
                with thumbnail_path.open("rb") as thumb_fh:
                    files = {
                        "document": (filename, apk_fh, "application/vnd.android.package-archive"),
                        "thumbnail": ("thumb.jpg", thumb_fh, "image/jpeg"),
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
    session: requests.Session,
    urls: list[str],
    max_wait_seconds: int,
    logger: logging.Logger,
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
        logger.info("Waiting for GitHub Pages deployment (attempt %d)...", attempt)
        time.sleep(5)

    logger.warning("Timed out waiting %ds for GitHub Pages preview URLs.", max_wait_seconds)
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
        return None, (config.display_mode == "apk_direct" and bool(app.apk_url)), "simulated"

    if config.display_mode == "apk_direct" and app.apk_url:
        tmp_apk, apk_size, status = download_apk_to_temp(
            app.apk_url, config.max_apk_mb, session, config.apk_download_timeout
        )
        if tmp_apk is not None:
            try:
                filename = build_clean_apk_filename(app)
                caption_html = format_post_html(
                    app, config, has_icon=icon_res.success, apk_size_bytes=apk_size, is_update=is_update
                )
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
                logger.warning(
                    "Direct APK upload failed for '%s' (%s); falling back to web_card/link.",
                    app.name_en,
                    exc,
                )
            finally:
                tmp_apk.unlink(missing_ok=True)
        else:
            logger.info(
                "APK direct skipped for '%s' (%s); falling back to web_card/link post.",
                app.name_en,
                status,
            )

    caption_html = format_post_html(app, config, has_icon=icon_res.success, is_update=is_update)
    keyboard = build_inline_keyboard(app, apk_attached=False)

    if config.display_mode in {"web_card", "apk_direct"} and icon_res.success:
        if pages_ready and icon_res.preview_page_url:
            msg_id = tg.send_text_post(
                caption_html, keyboard, preview_url=icon_res.preview_page_url, show_above_text=True
            )
            return msg_id, False, "web_card"
        if icon_res.source_url.startswith("http"):
            msg_id = tg.send_text_post(
                caption_html, keyboard, preview_url=icon_res.source_url, show_above_text=True
            )
            return msg_id, False, "small_preview_fallback"

    if config.display_mode == "small_preview" and icon_res.success and icon_res.source_url.startswith("http"):
        msg_id = tg.send_text_post(caption_html, keyboard, preview_url=icon_res.source_url, show_above_text=True)
        return msg_id, False, "small_preview"

    if icon_res.success and config.display_mode in {"compact_card", "icon_photo"}:
        photo = (
            icon_res.card_path
            if config.display_mode == "compact_card" and icon_res.card_path and icon_res.card_path.exists()
            else icon_res.icon_path
        )
        if photo and photo.exists():
            try:
                msg_id = tg.send_photo_post(photo, caption_html, keyboard)
                return msg_id, False, config.display_mode
            except RuntimeError as exc:
                logger.warning("Photo send failed for '%s' (%s); falling back to text.", app.name_en, exc)

    msg_id = tg.send_text_post(caption_html, keyboard)
    return msg_id, False, "text_only"


# ==============================================================================
# 8. MAIN RUNNER & SUMMARY REPORT
# ==============================================================================
def print_summary(stats: RunStats, config: PublisherConfig, state_total: int, prepare_only: bool) -> None:
    mode_label = "PREPARE-ONLY" if prepare_only else config.publish_mode.upper()
    print(
        f"""
============================================================
         MDSROM TELEGRAM PUBLISHER PRO - RUN REPORT
============================================================
Mode               : {mode_label}
Display Mode       : {config.display_mode} (Icon: {config.icon_size}x{config.icon_size}px, Max APK: {config.max_apk_mb}MB)
Strict Popular Only: {"ON (Exact Famous Apps Only)" if config.strict_popular_only else "OFF"}
Auto Updates       : {"ON" if config.republish_on_update else "OFF"}
------------------------------------------------------------
Total Apps (JSON)  : {stats.total_apps}
Popular Matched    : {stats.popular_matched}
Unpopular Blocked  : {stats.unpopular_blocked}
Updates Detected   : {stats.updates_detected}
Already Published  : {state_total}
Batch Processed    : {stats.batch_processed}
------------------------------------------------------------
Apps With Icons    : {stats.apps_with_icons}
Apps Without Icons : {stats.apps_without_icons}
APKs Uploaded      : {stats.apks_uploaded}
APKs Fallback Link : {stats.apks_fallback}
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
        logger.info(
            "STRICT POPULAR FILTER ON: Matched %d famous apps | Blocked %d unpopular apps.",
            stats.popular_matched,
            stats.unpopular_blocked,
        )
    else:
        eligible_apps = all_apps
        stats.popular_matched = len(all_apps)

    state_mgr = StateManager(config.state_file, config.missing_icons_file)
    img_proc = ImageProcessor(config, session)

    if inspect_only:
        for a in eligible_apps[:100]:
            logger.info("ELIGIBLE FAMOUS APP: %s (%s) v%s", a.name_en, a.package, a.version)
        return stats

    batch_items: list[tuple[AppRecord, IconResult, bool]] = []
    for app in eligible_apps:
        should_pub, is_update = state_mgr.needs_publish(
            app.app_id, app.version, config.republish_on_update
        )
        if not should_pub:
            stats.apps_skipped += 1
            continue
        if len(batch_items) >= config.batch_size:
            break

        if is_update:
            stats.updates_detected += 1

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
                "[%d/%d] %s Icon OK: %s (%s) v%s",
                len(batch_items) + 1,
                config.batch_size,
                "UPDATE" if is_update else "NEW",
                app.name_en,
                app.package,
                app.version,
            )
        else:
            stats.apps_without_icons += 1
            state_mgr.record_missing_icon(
                app.app_id, app.name_en, app.package, icon_res.checked_urls, icon_res.error
            )
            logger.warning(
                "[%d/%d] %s No Icon: %s (%s)",
                len(batch_items) + 1,
                config.batch_size,
                "UPDATE" if is_update else "NEW",
                app.name_en,
                icon_res.error,
            )

        batch_items.append((app, icon_res, is_update))

    if prepare_only:
        state_mgr.save_missing_icons()
        logger.info("Prepare-only complete: generated %d preview assets.", stats.apps_with_icons)
        print_summary(stats, config, state_mgr.published_count(), prepare_only=True)
        return stats

    pages_ready = True
    if config.publish_mode == "live" and config.display_mode in {"web_card", "apk_direct"}:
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
                    persist=True,
                )
                stats.apps_published += 1
                if apk_uploaded:
                    stats.apks_uploaded += 1
                elif config.display_mode == "apk_direct":
                    stats.apks_fallback += 1
                logger.info(
                    "Published LIVE (%s): %s v%s (message_id=%s, delivery=%s)",
                    "UPDATE" if is_update else "NEW",
                    app.name_en,
                    app.version,
                    msg_id,
                    note,
                )
                if idx < len(batch_items):
                    time.sleep(config.delay_seconds)
            else:
                stats.apps_published += 1
                logger.info(
                    "[TEST MODE] Would publish (%s): %s (%s) v%s | has_icon=%s",
                    "UPDATE" if is_update else "NEW",
                    app.name_en,
                    app.package,
                    app.version,
                    icon_res.success,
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
            self.text = content.decode("utf-8", errors="ignore")
            self.raw = io.BytesIO(content)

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
                apps_source=str(self.root / "apps.json"),
                pages_base_url="https://majeed2005930.github.io/mdsrom-apps",
                publish_mode="test",
                display_mode="apk_direct",
                icon_size=128,
                batch_size=10,
                strict_popular_only=False,
                republish_on_update=True,
                max_apk_mb=48,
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

        def test_03_06_icon_resize_thumbnail_webcard_and_cache(self) -> None:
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
            self.assertEqual((res.width, res.height), (128, 128))
            self.assertIsNotNone(res.thumb_jpg_path)
            self.assertTrue(res.thumb_jpg_path.exists())

            cached = proc.resolve_app_icon(
                "com.demo", raw_app, "Demo", "تجربة", "1.0", "Tools", "Summary", "com.demo", "https://ex.com/a.apk", ""
            )
            self.assertTrue(cached.from_cache and not cached.downloaded)

        def test_07_apk_validator_and_size_limit(self) -> None:
            valid_apk = b"PK\x03\x04" + (b"\x00" * 4096)
            sess = MagicMock()
            sess.get.side_effect = [
                _FakeResp(200, valid_apk, "application/vnd.android.package-archive"),
                _FakeResp(200, b"<html>Fake APK</html>", "application/octet-stream"),
                _FakeResp(200, valid_apk, "application/vnd.android.package-archive", {"Content-Length": str(60 * 1024 * 1024)}),
            ]
            p, sz, st = download_apk_to_temp("https://ex.com/ok.apk", 48, sess, 10)
            self.assertIsNotNone(p)
            self.assertEqual(st, "ok")
            self.assertEqual(sz, len(valid_apk))
            p.unlink(missing_ok=True)

            p_bad, _, st_bad = download_apk_to_temp("https://ex.com/bad.apk", 48, sess, 10)
            self.assertIsNone(p_bad)
            self.assertIn("invalid_apk_magic_bytes", st_bad)

            p_big, _, st_big = download_apk_to_temp("https://ex.com/big.apk", 48, sess, 10)
            self.assertIsNone(p_big)
            self.assertIn("apk_too_large", st_big)

        def test_08_09_dedup_and_version_update_detection(self) -> None:
            m1 = StateManager(self.cfg.state_file, self.cfg.missing_icons_file)
            self.assertEqual(m1.needs_publish("org.videolan.vlc", "3.5.0", True), (True, False))
            m1.mark_published("org.videolan.vlc", "VLC", "3.5.0", 101, True, "apk_direct", apk_uploaded=True)

            m2 = StateManager(self.cfg.state_file, self.cfg.missing_icons_file)
            self.assertEqual(m2.needs_publish("org.videolan.vlc", "3.5.0", True), (False, False))
            self.assertEqual(m2.needs_publish("org.videolan.vlc", "3.6.0", True), (True, True))
            self.assertEqual(m2.needs_publish("org.videolan.vlc", "3.6.0", False), (False, False))

        def test_10_12_strict_popular_filter_blocks_obscure_apps(self) -> None:
            sample = [
                {"id": "org.telegram.messenger", "package": "org.telegram.messenger", "name": "Telegram", "ver": "11.0"},
                {"id": "org.videolan.vlc", "package": "org.videolan.vlc", "name": "VLC", "ver": "3.5"},
                {"id": "com.obscure.calc", "package": "com.obscure.calc", "name": "Obscure Calc 99", "ver": "1.0"},
                {"id": "org.telegram.stickers", "package": "org.telegram.stickers", "name": "Telegram Sticker Pack", "ver": "1.0"},
                {"id": "com.custom.oscar", "package": "com.custom.oscar", "name": "Oscar TV", "ver": "2.0"},
            ]
            Path(self.cfg.apps_source).write_text(json.dumps(sample), encoding="utf-8")
            strict_cfg = PublisherConfig(
                apps_source=self.cfg.apps_source,
                publish_mode="test",
                strict_popular_only=True,
                republish_on_update=True,
                enable_external_icon_lookup=False,
                state_file=self.cfg.state_file,
                missing_icons_file=self.cfg.missing_icons_file,
                cache_dir=self.cfg.cache_dir,
                cards_cache_dir=self.cfg.cards_cache_dir,
                previews_dir=self.cfg.previews_dir,
            )
            stats = run_publisher(strict_cfg)
            self.assertEqual(stats.total_apps, 5)
            self.assertEqual(stats.popular_matched, 3)  # Telegram, VLC, Oscar TV
            self.assertEqual(stats.unpopular_blocked, 2)  # Obscure Calc, Telegram Sticker Pack
            self.assertEqual(stats.apps_published, 3)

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
# 10. CLI ENTRYPOINT
# ==============================================================================
def main() -> int:
    parser = argparse.ArgumentParser(description="MDSROM Telegram Publisher PRO")
    parser.add_argument("--mode", choices=("test", "live"), help="Override PUBLISH_MODE")
    parser.add_argument(
        "--display-mode",
        choices=("apk_direct", "web_card", "small_preview", "compact_card", "icon_photo"),
    )
    parser.add_argument("--batch-size", type=int, help="Max apps per run")
    parser.add_argument("--max-apk-mb", type=int, help="Max APK size in MB (<= 49)")
    parser.add_argument("--icon-size", type=int, choices=(64, 72, 128), help="Target icon size in pixels")
    parser.add_argument("--source", type=str, help="Override apps.json URL or local file path")
    parser.add_argument("--inspect-only", action="store_true", help="List eligible popular apps only")
    parser.add_argument("--prepare-only", action="store_true", help="Build preview icons/HTML only without sending")
    parser.add_argument("--verify-bot", action="store_true", help="Verify Telegram bot via getMe")
    parser.add_argument("--self-test", action="store_true", help="Run built-in test suite")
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
        extra_popular_apps=base.extra_popular_apps,
        max_apk_mb=min(args.max_apk_mb, 49) if args.max_apk_mb else base.max_apk_mb,
        apk_download_timeout=base.apk_download_timeout,
        apk_upload_timeout=base.apk_upload_timeout,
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
