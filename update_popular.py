#!/usr/bin/env python3
"""
MDSROM Global Popular Apps Catalog Builder (popular_apps.json)
- Curates 60+ of the world's most-searched & most-downloaded Android apps.
- Pulls official direct APKs from GitHub Releases (when available) and Aptoide API v7
  for major commercial apps (WhatsApp, Telegram, Facebook, TikTok, Instagram, CapCut, etc.).
- Accepts large APKs up to MAX_APP_MB (default: 250 MB) so apps > 50 MB are included
  with their exact size, crisp icon, and direct download link.
- Keeps existing cached entry for an app if a temporary network error occurs.
"""

from __future__ import annotations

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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
    datefmt="%H:%M:%S",
    stream=sys.stdout,
)
logger = logging.getLogger("mdsrom.popular")

APTOIDE_ENDPOINTS = (
    "https://ws75.aptoide.com/api/7/app/getMeta",
    "https://ws2.aptoide.com/api/7/app/getMeta",
)

# ==============================================================================
# CURATED WORLD-FAMOUS ANDROID APPS (MOST SEARCHED & MOST DOWNLOADED)
# ==============================================================================
GLOBAL_POPULAR_APPS: list[dict[str, Any]] = [
    # --- التواصل الاجتماعي والمراسلة ---
    {
        "package": "com.whatsapp",
        "name_en": "WhatsApp Messenger",
        "name_ar": "واتساب الرسمي",
        "category": "تواصل اجتماعي",
        "summary_ar": "تطبيق المراسلة والمكالمات الصوتية والمرئية الأشهر عالمياً.",
        "official_url": "https://www.whatsapp.com/android",
    },
    {
        "package": "com.whatsapp.w4b",
        "name_en": "WhatsApp Business",
        "name_ar": "واتساب للأعمال",
        "category": "تواصل اجتماعي",
        "summary_ar": "النسخة الرسمية لأصحاب المتاجر والأعمال مع الردود التلقائية والكتالوج.",
        "official_url": "https://www.whatsapp.com/business",
    },
    {
        "package": "org.telegram.messenger",
        "name_en": "Telegram",
        "name_ar": "تيليجرام الرسمي",
        "category": "تواصل اجتماعي",
        "summary_ar": "تطبيق المراسلة السحابي السريع مع القنوات والبوتات ونقل الملفات الكبيرة.",
        "official_url": "https://telegram.org/android",
    },
    {
        "package": "org.thunderdog.challegram",
        "name_en": "Telegram X",
        "name_ar": "تيليجرام إكس",
        "category": "تواصل اجتماعي",
        "summary_ar": "النسخة الخفيفة والسريعة الرسمية من تيليجرام بواجهة سلسة.",
        "official_url": "https://telegram.org/",
    },
    {
        "package": "com.facebook.katana",
        "name_en": "Facebook",
        "name_ar": "فيسبوك",
        "category": "تواصل اجتماعي",
        "summary_ar": "تطبيق شبكة التواصل الاجتماعي الأشهر في العالم.",
        "official_url": "https://www.facebook.com/",
    },
    {
        "package": "com.facebook.lite",
        "name_en": "Facebook Lite",
        "name_ar": "فيسبوك لايت",
        "category": "تواصل اجتماعي",
        "summary_ar": "النسخة الخفيفة من فيسبوك السريعة والموفرة للبيانات والبطارية.",
        "official_url": "https://www.facebook.com/lite/",
    },
    {
        "package": "com.facebook.orca",
        "name_en": "Messenger",
        "name_ar": "ماسنجر فيسبوك",
        "category": "تواصل اجتماعي",
        "summary_ar": "تطبيق المحادثات والمكالمات الرسمي لفيسبوك.",
        "official_url": "https://www.messenger.com/",
    },
    {
        "package": "com.instagram.android",
        "name_en": "Instagram",
        "name_ar": "إنستقرام",
        "category": "تواصل اجتماعي",
        "summary_ar": "منصة مشاركة الصور والفيديوهات القصيرة (Reels) والقصص.",
        "official_url": "https://www.instagram.com/",
    },
    {
        "package": "com.zhiliaoapp.musically",
        "name_en": "TikTok",
        "name_ar": "تيك توك",
        "category": "تواصل اجتماعي",
        "summary_ar": "المنصة الأولى عالمياً لمشاهدة وإنشاء الفيديوهات القصيرة والبث المباشر.",
        "official_url": "https://www.tiktok.com/",
    },
    {
        "package": "com.snapchat.android",
        "name_en": "Snapchat",
        "name_ar": "سناب شات",
        "category": "تواصل اجتماعي",
        "summary_ar": "تطبيق التصوير والعدسات ومشاركة اللحظات اليومية.",
        "official_url": "https://www.snapchat.com/",
    },
    {
        "package": "com.twitter.android",
        "name_en": "X (Twitter)",
        "name_ar": "إكس (تويتر)",
        "category": "تواصل اجتماعي",
        "summary_ar": "منصة الأخبار العاجلة والتغريدات والنقاشات العالمية.",
        "official_url": "https://x.com/",
    },
    {
        "package": "com.discord",
        "name_en": "Discord",
        "name_ar": "ديسكورد",
        "category": "تواصل اجتماعي",
        "summary_ar": "منصة الدردشة الصوتية والكتابية للمجتمعات واللاعبين.",
        "official_url": "https://discord.com/",
    },
    {
        "package": "com.imo.android.imoim",
        "name_en": "imo",
        "name_ar": "إيمو",
        "category": "تواصل اجتماعي",
        "summary_ar": "تطبيق مكالمات فيديو وصوت عالي الاستقرار حتى مع الإنترنت الضعيف.",
        "official_url": "https://imo.im/",
    },
    {
        "package": "org.thoughtcrime.securesms",
        "name_en": "Signal",
        "name_ar": "سيجنال",
        "category": "تواصل اجتماعي",
        "summary_ar": "تطبيق مراسلة ومكالمات مشفر بالكامل بأعلى معايير الخصوصية.",
        "official_url": "https://signal.org/android/apk/",
    },
    {
        "package": "com.truecaller",
        "name_en": "Truecaller",
        "name_ar": "تروكولر",
        "category": "تواصل اجتماعي",
        "summary_ar": "كاشف الأرقام المجهولة وحظر المكالمات والرسائل المزعجة.",
        "official_url": "https://www.truecaller.com/",
    },
    # --- المتصفحات ومدراء التحميل ---
    {
        "package": "com.android.chrome",
        "name_en": "Google Chrome",
        "name_ar": "جوجل كروم",
        "category": "متصفحات وتحميل",
        "summary_ar": "المتصفح الأشهر والأسرع من جوجل مع مزامنة الحسابات والحماية المدمجة.",
        "official_url": "https://www.google.com/chrome/",
    },
    {
        "package": "org.mozilla.firefox",
        "name_en": "Firefox Browser",
        "name_ar": "متصفح فايرفوكس",
        "category": "متصفحات وتحميل",
        "summary_ar": "متصفح سريع وآمن يدعم الإضافات ومانعات الإعلانات على أندرويد.",
        "official_url": "https://www.mozilla.org/firefox/mobile/",
    },
    {
        "package": "com.brave.browser",
        "name_en": "Brave Browser",
        "name_ar": "متصفح بريف",
        "category": "متصفحات وتحميل",
        "summary_ar": "متصفح فائق السرعة مع مانع إعلانات ومتتبعات مدمج وتشغيل يوتيوب بالخلفية.",
        "official_url": "https://brave.com/",
    },
    {
        "package": "com.opera.browser",
        "name_en": "Opera Browser",
        "name_ar": "متصفح أوبرا",
        "category": "متصفحات وتحميل",
        "summary_ar": "متصفح متكامل مع VPN مجاني مدمج ومانع إعلانات وتوفير للبيانات.",
        "official_url": "https://www.opera.com/",
    },
    {
        "package": "com.opera.mini.native",
        "name_en": "Opera Mini",
        "name_ar": "أوبرا ميني",
        "category": "متصفحات وتحميل",
        "summary_ar": "المتصفح الخفيف الأشهر لتوفير استهلاك الإنترنت وتسريع التصفح.",
        "official_url": "https://www.opera.com/browsers/opera-mini",
    },
    {
        "package": "com.duckduckgo.mobile.android",
        "name_en": "DuckDuckGo Browser",
        "name_ar": "متصفح دك دك جو",
        "category": "متصفحات وتحميل",
        "summary_ar": "متصفح يركز على الخصوصية وحظر التتبع بضغطة زر.",
        "official_url": "https://duckduckgo.com/",
    },
    {
        "package": "com.dv.adm",
        "name_en": "ADM Download Manager",
        "name_ar": "مدير التحميل ADM",
        "category": "متصفحات وتحميل",
        "summary_ar": "أقوى مدير تحميل لتسريع تنزيل الملفات الكبيرة واستكمالها بعد الانقطاع.",
        "official_url": "https://play.google.com/store/apps/details?id=com.dv.adm",
    },
    {
        "package": "idm.internet.download.manager",
        "name_en": "1DM Download Manager",
        "name_ar": "مدير التحميل 1DM",
        "category": "متصفحات وتحميل",
        "summary_ar": "مدير تحميل سريع يدعم تعدد الاتصالات والروابط المباشرة والفيديوهات.",
        "official_url": "https://play.google.com/store/apps/details?id=idm.internet.download.manager",
    },
    {
        "package": "com.junkfood.seal",
        "name_en": "Seal Video Downloader",
        "name_ar": "سيل لتحميل الفيديوهات",
        "category": "متصفحات وتحميل",
        "summary_ar": "أداة احترافية مفتوحة المصدر لتحميل الفيديو والصوت من مئات المواقع بأعلى جودة.",
        "github_repo": "JunkFood02/Seal",
        "official_url": "https://github.com/JunkFood02/Seal",
    },
    # --- الفيديو والصوتيات والترفيه ---
    {
        "package": "com.google.android.youtube",
        "name_en": "YouTube",
        "name_ar": "يوتيوب الرسمي",
        "category": "فيديو وصوتيات",
        "summary_ar": "التطبيق الرسمي لمشاهدة الفيديوهات والقنوات والبث المباشر.",
        "official_url": "https://www.youtube.com/",
    },
    {
        "package": "app.revanced.manager.flutter",
        "name_en": "ReVanced Manager",
        "name_ar": "ريفانسد مانجر",
        "category": "فيديو وصوتيات",
        "summary_ar": "الأداة الأشهر لتخصيص تطبيقات أندرويد وإضافة المزايا المتقدمة.",
        "github_repo": "ReVanced/revanced-manager",
        "official_url": "https://revanced.app/",
    },
    {
        "package": "org.schabi.newpipe",
        "name_en": "NewPipe",
        "name_ar": "نيو بايب",
        "category": "فيديو وصوتيات",
        "summary_ar": "مشغل يوتيوب خفيف بدون إعلانات مع التشغيل بالخلفية والتحميل المباشر.",
        "github_repo": "TeamNewPipe/NewPipe",
        "official_url": "https://newpipe.net/",
    },
    {
        "package": "com.github.libretube",
        "name_en": "LibreTube",
        "name_ar": "ليبر تيوب",
        "category": "فيديو وصوتيات",
        "summary_ar": "واجهة أنيقة وخالية من الإعلانات لمشاهدة يوتيوب بخصوصية عالية.",
        "github_repo": "libre-tube/LibreTube",
        "official_url": "https://libretube.dev/",
    },
    {
        "package": "org.videolan.vlc",
        "name_en": "VLC for Android",
        "name_ar": "مشغل VLC",
        "category": "فيديو وصوتيات",
        "summary_ar": "أشهر مشغل وسائط مجاني يشغّل جميع صيغ الفيديو والصوت والبث الشبكي.",
        "official_url": "https://www.videolan.org/vlc/download-android.html",
    },
    {
        "package": "com.mxtech.videoplayer.ad",
        "name_en": "MX Player",
        "name_ar": "مشغل MX Player",
        "category": "فيديو وصوتيات",
        "summary_ar": "مشغل فيديو قوي يدعم تسريع العتاد والترجمات بمرونة عالية.",
        "official_url": "https://www.mxplayer.in/",
    },
    {
        "package": "org.xbmc.kodi",
        "name_en": "Kodi",
        "name_ar": "كودي",
        "category": "فيديو وصوتيات",
        "summary_ar": "مركز الوسائط والترفيه المنزلي الأشهر لتشغيل القنوات والأفلام.",
        "official_url": "https://kodi.tv/",
    },
    {
        "package": "com.spotify.music",
        "name_en": "Spotify",
        "name_ar": "سبوتيفاي",
        "category": "فيديو وصوتيات",
        "summary_ar": "منصة البودكاست والموسيقى الأشهر عالمياً.",
        "official_url": "https://www.spotify.com/",
    },
    {
        "package": "com.shazam.android",
        "name_en": "Shazam",
        "name_ar": "شازام",
        "category": "فيديو وصوتيات",
        "summary_ar": "التعرف الفوري على اسم أي صوت أو أغنية خلال ثوانٍ.",
        "official_url": "https://www.shazam.com/",
    },
    {
        "package": "net.mbc.shahid",
        "name_en": "Shahid",
        "name_ar": "شاهد",
        "category": "فيديو وصوتيات",
        "summary_ar": "منصة البث العربية الأشهر للمسلسلات والأفلام والرياضة.",
        "official_url": "https://shahid.mbc.net/",
    },
    # --- التصميم والمونتاج والصور ---
    {
        "package": "com.lemon.lvoverseas",
        "name_en": "CapCut",
        "name_ar": "كاب كات",
        "category": "تصميم ومونتاج",
        "summary_ar": "تطبيق المونتاج الأول عالمياً لصناعة الريلز والفيديوهات الاحترافية.",
        "official_url": "https://www.capcut.com/",
    },
    {
        "package": "com.camerasideas.instashot",
        "name_en": "InShot",
        "name_ar": "إن شوت",
        "category": "تصميم ومونتاج",
        "summary_ar": "محرر فيديو وصور سريع وسهل لمواقع التواصل الاجتماعي.",
        "official_url": "https://inshot.com/",
    },
    {
        "package": "com.picsart.studio",
        "name_en": "PicsArt",
        "name_ar": "بيكس آرت",
        "category": "تصميم ومونتاج",
        "summary_ar": "استوديو شامل لتعديل الصور وتصميم البوسترات والملصقات.",
        "official_url": "https://picsart.com/",
    },
    {
        "package": "com.canva.editor",
        "name_en": "Canva",
        "name_ar": "كانفا",
        "category": "تصميم ومونتاج",
        "summary_ar": "المنصة الأشهر لتصميم الإعلانات والشعارات والبوستات بقوالب جاهزة.",
        "official_url": "https://www.canva.com/",
    },
    {
        "package": "com.imaginstudio.imagetools.pixellab",
        "name_en": "PixelLab",
        "name_ar": "بيكسل لاب",
        "category": "تصميم ومونتاج",
        "summary_ar": "التطبيق المفضل للكتابة العربية الاحترافية وتصميم الشعارات والبنرات.",
        "official_url": "https://play.google.com/store/apps/details?id=com.imaginstudio.imagetools.pixellab",
    },
    {
        "package": "com.niksoftware.snapseed",
        "name_en": "Snapseed",
        "name_ar": "سناب سيد",
        "category": "تصميم ومونتاج",
        "summary_ar": "محرر صور احترافي ومجاني بالكامل من جوجل.",
        "official_url": "https://play.google.com/store/apps/details?id=com.niksoftware.snapseed",
    },
    {
        "package": "com.bigwinepot.nwdn.international",
        "name_en": "Remini",
        "name_ar": "ريميني لتحسين الصور",
        "category": "تصميم ومونتاج",
        "summary_ar": "رفع دقة الصور القديمة والضبابية بالذكاء الاصطناعي.",
        "official_url": "https://remini.ai/",
    },
    # --- الشبكات وVPN وحظر الإعلانات ---
    {
        "package": "app.hiddify.com",
        "name_en": "Hiddify",
        "name_ar": "هيديفاي VPN",
        "category": "شبكات وVPN",
        "summary_ar": "عميل شبكات متطور يدعم بروتوكولات VLESS وHysteria2 وReality وWireGuard.",
        "github_repo": "hiddify/hiddify-app",
        "official_url": "https://hiddify.com/",
    },
    {
        "package": "com.v2ray.ang",
        "name_en": "v2rayNG",
        "name_ar": "في تو راي v2rayNG",
        "category": "شبكات وVPN",
        "summary_ar": "التطبيق الأشهر والأخف لتشغيل سيرفرات VLESS وVMess وTrojan على أندرويد.",
        "github_repo": "2dust/v2rayNG",
        "official_url": "https://github.com/2dust/v2rayNG",
    },
    {
        "package": "moe.nb4a",
        "name_en": "NekoBox for Android",
        "name_ar": "نيكو بوكس",
        "category": "شبكات وVPN",
        "summary_ar": "عميل بروكسي شامل وقوي مبني على نواة sing-box.",
        "github_repo": "MatsuriDayo/NekoBoxForAndroid",
        "official_url": "https://github.com/MatsuriDayo/NekoBoxForAndroid",
    },
    {
        "package": "com.wireguard.android",
        "name_en": "WireGuard",
        "name_ar": "واير جارد VPN",
        "category": "شبكات وVPN",
        "summary_ar": "تطبيق VPN فائق السرعة وخفيف جداً على البطارية.",
        "official_url": "https://www.wireguard.com/",
    },
    {
        "package": "com.psiphon3",
        "name_en": "Psiphon Pro",
        "name_ar": "سايفون برو",
        "category": "شبكات وVPN",
        "summary_ar": "تطبيق VPN شهير لتجاوز الحجب وتأمين الاتصال.",
        "official_url": "https://psiphon.ca/",
    },
    {
        "package": "ch.protonvpn.android",
        "name_en": "Proton VPN",
        "name_ar": "بروتون VPN",
        "category": "شبكات وVPN",
        "summary_ar": "خدمة VPN سويسرية موثوقة بسرعات عالية وحماية قوية للخصوصية.",
        "official_url": "https://protonvpn.com/",
    },
    {
        "package": "com.cloudflare.onedotonedotonedotone",
        "name_en": "1.1.1.1 WARP",
        "name_ar": "كلاود فلير WARP",
        "category": "شبكات وVPN",
        "summary_ar": "تسريع وتأمين الاتصال بالإنترنت عبر شبكة Cloudflare العالمية.",
        "official_url": "https://one.one.one.one/",
    },
    {
        "package": "com.adguard.android",
        "name_en": "AdGuard",
        "name_ar": "أد جارد لمنع الإعلانات",
        "category": "شبكات وVPN",
        "summary_ar": "أقوى مانع إعلانات وجدار حماية لتقليل استهلاك البيانات على أندرويد.",
        "official_url": "https://adguard.com/en/adguard-android/overview.html",
    },
    {
        "package": "org.adaway",
        "name_en": "AdAway",
        "name_ar": "أد أواي",
        "category": "شبكات وVPN",
        "summary_ar": "مانع إعلانات مجاني ومفتوح المصدر يعمل بالروت أو عبر VPN محلي.",
        "github_repo": "AdAway/AdAway",
        "official_url": "https://adaway.org/",
    },
    # --- الذكاء الاصطناعي ---
    {
        "package": "com.openai.chatgpt",
        "name_en": "ChatGPT",
        "name_ar": "شات جي بي تي",
        "category": "ذكاء اصطناعي",
        "summary_ar": "المساعد الذكي الأشهر من OpenAI للكتابة والبرمجة والإجابات الفورية.",
        "official_url": "https://chatgpt.com/",
    },
    {
        "package": "com.deepseek.chat",
        "name_en": "DeepSeek",
        "name_ar": "ديب سيك",
        "category": "ذكاء اصطناعي",
        "summary_ar": "مساعد ذكاء اصطناعي مجاني قوي في التحليل والبرمجة واللغة العربية.",
        "official_url": "https://www.deepseek.com/",
    },
    # --- الأدوات والنظام والصيانة والملفات ---
    {
        "package": "ru.zdevs.zarchiver",
        "name_en": "ZArchiver",
        "name_ar": "زارشيفر لفك الضغط",
        "category": "أدوات والنظام",
        "summary_ar": "أقوى وأسرع تطبيق لإدارة الملفات وفك ضغط ZIP وRAR و7z على أندرويد.",
        "official_url": "https://zdevs.ru/",
    },
    {
        "package": "com.rarlab.rar",
        "name_en": "RAR",
        "name_ar": "تطبيق RAR الرسمي",
        "category": "أدوات والنظام",
        "summary_ar": "التطبيق الرسمي من WinRAR لضغط وفك ضغط الأرشيفات بجميع صيغها.",
        "official_url": "https://www.rarlab.com/",
    },
    {
        "package": "com.lenovo.anyshare.gps",
        "name_en": "SHAREit",
        "name_ar": "شير إت",
        "category": "أدوات والنظام",
        "summary_ar": "تطبيق مشاركة الملفات والتطبيقات بسرعة عالية بدون إنترنت.",
        "official_url": "https://www.ushareit.com/",
    },
    {
        "package": "org.localsend.localsend_app",
        "name_en": "LocalSend",
        "name_ar": "لوكال سيند",
        "category": "أدوات والنظام",
        "summary_ar": "نقل الملفات بين الهاتف والكمبيوتر عبر الواي فاي بدون إنترنت وبدون إعلانات.",
        "github_repo": "localsend/localsend",
        "official_url": "https://localsend.org/",
    },
    {
        "package": "com.intsig.camscanner",
        "name_en": "CamScanner",
        "name_ar": "كام سكانر",
        "category": "أدوات والنظام",
        "summary_ar": "مسح المستندات والصور وتحويلها إلى ملفات PDF عالية الجودة.",
        "official_url": "https://www.camscanner.com/",
    },
    {
        "package": "cn.wps.moffice_eng",
        "name_en": "WPS Office",
        "name_ar": "دبليو بي إس أوفيس",
        "category": "أدوات والنظام",
        "summary_ar": "حزمة متكاملة لفتح وتعديل ملفات Word وExcel وPowerPoint وPDF.",
        "official_url": "https://www.wps.com/",
    },
    {
        "package": "com.google.android.apps.translate",
        "name_en": "Google Translate",
        "name_ar": "ترجمة جوجل",
        "category": "أدوات والنظام",
        "summary_ar": "الترجمة الفورية للنصوص والكاميرا والصوت لأكثر من 100 لغة.",
        "official_url": "https://translate.google.com/",
    },
    {
        "package": "com.termux",
        "name_en": "Termux",
        "name_ar": "تيرمكس",
        "category": "أدوات والنظام",
        "summary_ar": "طرفية لينكس متكاملة لتشغيل السكربتات وأدوات البرمجة والشبكات على أندرويد.",
        "github_repo": "termux/termux-app",
        "official_url": "https://termux.dev/",
    },
    {
        "package": "moe.shizuku.privileged.api",
        "name_en": "Shizuku",
        "name_ar": "شيزوكو",
        "category": "أدوات والنظام",
        "summary_ar": "منح صلاحيات النظام المتقدمة للتطبيقات عبر تصحيح Wi-Fi بدون روت.",
        "github_repo": "RikkaApps/Shizuku",
        "official_url": "https://shizuku.rikka.app/",
    },
    {
        "package": "com.topjohnwu.magisk",
        "name_en": "Magisk",
        "name_ar": "ماجيسك للروت",
        "category": "أدوات والنظام",
        "summary_ar": "الأداة الرسمية الأشهر لإدارة الروت والإضافات على أجهزة أندرويد.",
        "github_repo": "topjohnwu/Magisk",
        "official_url": "https://github.com/topjohnwu/Magisk",
        "fallback_icon": "https://github.com/topjohnwu.png?size=128",
    },
    {
        "package": "com.aurora.store",
        "name_en": "Aurora Store",
        "name_ar": "متجر أورورا",
        "category": "أدوات والنظام",
        "summary_ar": "بديل مفتوح المصدر لتحميل تطبيقات متجر جوجل بلاي مباشرة بدون حساب جوجل.",
        "official_url": "https://auroraoss.com/",
    },
    {
        "package": "dev.imranr.obtainium",
        "name_en": "Obtainium",
        "name_ar": "أوبتاينيوم",
        "category": "أدوات والنظام",
        "summary_ar": "تحديث التطبيقات مباشرة من صفحاتها الرسمية على GitHub فور صدورها.",
        "github_repo": "ImranR98/Obtainium",
        "official_url": "https://obtainium.imranr.dev/",
    },
    {
        "package": "org.zwanoo.android.speedtest",
        "name_en": "Speedtest by Ookla",
        "name_ar": "سبيد تست لقياس السرعة",
        "category": "أدوات والنظام",
        "summary_ar": "التطبيق العالمي الأدق لقياس سرعة الإنترنت والبنق.",
        "official_url": "https://www.speedtest.net/",
    },
    {
        "package": "com.cpuid.cpu_z",
        "name_en": "CPU-Z",
        "name_ar": "سي بي يو زد",
        "category": "أدوات والنظام",
        "summary_ar": "فحص مواصفات المعالج والبطارية والرام والحساسات بدقة.",
        "official_url": "https://www.cpuid.com/",
    },
    # --- تطبيقات إسلامية ---
    {
        "package": "com.quran.labs.androidquran",
        "name_en": "Quran for Android",
        "name_ar": "القرآن الكريم للأندرويد",
        "category": "إسلاميات",
        "summary_ar": "تطبيق المصحف الشريف الموثوق بدون إعلانات مع التفسير والتلاوات.",
        "official_url": "https://quran.com/",
    },
    # --- أشهر الألعاب (حتى 250MB) ---
    {
        "package": "com.kiloo.subwaysurf",
        "name_en": "Subway Surfers",
        "name_ar": "صب واي سيرفرس",
        "category": "ألعاب شهيرة",
        "summary_ar": "لعبة الجري والمغامرة الأشهر عالمياً على الهواتف.",
        "official_url": "https://sybogames.com/",
    },
    {
        "package": "com.mojang.minecraftpe",
        "name_en": "Minecraft",
        "name_ar": "ماينكرافت",
        "category": "ألعاب شهيرة",
        "summary_ar": "لعبة البناء والعالم المفتوح الأكثر شعبية حول العالم.",
        "official_url": "https://www.minecraft.net/",
    },
    {
        "package": "com.roblox.client",
        "name_en": "Roblox",
        "name_ar": "روبلوكس",
        "category": "ألعاب شهيرة",
        "summary_ar": "منصة الألعاب الجماعية والعوالم الافتراضية الأشهر.",
        "official_url": "https://www.roblox.com/",
    },
]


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
    session.headers.update({"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36"})
    return session


def _score_apk_asset(name: str, is_termux: bool = False) -> int:
    low = name.lower()
    if not low.endswith(".apk"):
        return -1000
    if any(bad in low for bad in ("wear", "tv-", "androidtv", "x86", "armeabi-v7a", "32bit")):
        return -100
    if not is_termux and any(bad in low for bad in ("debug", "alpha", "beta", "canary", "test")):
        return -500
    score = 10
    if "universal" in low:
        score += 50
    elif "arm64" in low or "v8a" in low:
        score += 40
    if "release" in low:
        score += 10
    if is_termux and "universal" in low:
        score += 60
    return score


def fetch_github_release(
    repo: str, package: str, session: requests.Session, gh_token: str
) -> dict[str, Any] | None:
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    headers = {"Accept": "application/vnd.github+json"}
    if gh_token:
        headers["Authorization"] = f"Bearer {gh_token}"

    try:
        resp = session.get(url, headers=headers, timeout=15)
        if resp.status_code != 200:
            return None
        data = resp.json()
    except (requests.RequestException, ValueError):
        return None

    assets = data.get("assets", [])
    if not isinstance(assets, list) or not assets:
        return None

    is_termux = package == "com.termux"
    best_asset = None
    best_score = -999
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        aname = str(asset.get("name", ""))
        sc = _score_apk_asset(aname, is_termux=is_termux)
        if sc > best_score:
            best_score = sc
            best_asset = asset

    if not best_asset or best_score < 0:
        return None

    apk_url = str(best_asset.get("browser_download_url", "")).strip()
    if not apk_url:
        return None

    tag = str(data.get("tag_name") or data.get("name") or "").strip()
    version = re.sub(r"^[vV](?=\d)", "", tag)
    size_bytes = int(best_asset.get("size") or 0)
    return {
        "ver": version,
        "apk": apk_url,
        "size_bytes": size_bytes,
        "source": "github",
    }


def fetch_aptoide_meta(package: str, session: requests.Session) -> dict[str, Any] | None:
    for endpoint in APTOIDE_ENDPOINTS:
        try:
            resp = session.get(endpoint, params={"package_name": package}, timeout=15)
            if resp.status_code != 200:
                continue
            payload = resp.json()
            if payload.get("info", {}).get("status") != "OK":
                continue
            data = payload.get("data", {})
            file_info = data.get("file", {})
            apk_url = str(file_info.get("path") or file_info.get("path_alt") or "").strip()
            if not apk_url or not apk_url.startswith(("http://", "https://")):
                continue
            ver = str(file_info.get("vername") or "").strip()
            size_bytes = int(file_info.get("filesize") or data.get("size") or 0)
            icon_url = str(data.get("icon") or "").strip()
            return {
                "ver": ver,
                "apk": apk_url,
                "size_bytes": size_bytes,
                "icon": icon_url,
                "source": "aptoide",
            }
        except (requests.RequestException, ValueError, TypeError):
            continue
    return None


def load_previous_catalog(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return {str(item.get("package", "")): item for item in raw if isinstance(item, dict) and item.get("package")}
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def main() -> int:
    output_file = Path(os.getenv("POPULAR_JSON_FILE", "popular_apps.json"))
    max_app_mb = max(50, int(os.getenv("MAX_APP_MB", "250").strip() or "250"))
    max_bytes = max_app_mb * 1024 * 1024
    gh_token = os.getenv("GITHUB_TOKEN", "").strip()

    session = build_session()
    prev_map = load_previous_catalog(output_file)

    catalog: list[dict[str, Any]] = []
    direct_upload_count = 0
    large_app_count = 0
    skipped_too_large = 0
    failed_count = 0

    for idx, spec in enumerate(GLOBAL_POPULAR_APPS, start=1):
        pkg = spec["package"]
        gh_repo = spec.get("github_repo", "")
        gh_data = fetch_github_release(gh_repo, pkg, session, gh_token) if gh_repo else None
        apt_data = fetch_aptoide_meta(pkg, session)

        chosen = gh_data or apt_data
        if not chosen:
            if pkg in prev_map:
                catalog.append(prev_map[pkg])
                logger.warning("[%d/%d] %s: API unavailable, kept cached entry.", idx, len(GLOBAL_POPULAR_APPS), pkg)
            else:
                failed_count += 1
                logger.warning("[%d/%d] %s: unavailable right now (skipped).", idx, len(GLOBAL_POPULAR_APPS), pkg)
            continue

        size_bytes = int(chosen.get("size_bytes") or 0)
        size_mb = round(size_bytes / (1024 * 1024), 1) if size_bytes > 0 else 0.0

        if size_bytes > max_bytes:
            skipped_too_large += 1
            logger.info(
                "[%d/%d] %s skipped (%.1f MB > limit %d MB).",
                idx,
                len(GLOBAL_POPULAR_APPS),
                spec["name_en"],
                size_mb,
                max_app_mb,
            )
            continue

        icon_url = (
            (apt_data or {}).get("icon", "")
            or spec.get("fallback_icon", "")
            or prev_map.get(pkg, {}).get("icon", "")
        )

        size_note = f"💾 الحجم: {size_mb:.1f} MB • " if size_mb > 0 else ""
        if size_mb > 48:
            summary_full = f"{size_note}{spec['summary_ar']}"
            large_app_count += 1
        else:
            summary_full = spec["summary_ar"]
            direct_upload_count += 1

        record = {
            "id": pkg,
            "package": pkg,
            "name": spec["name_en"],
            "name_ar": spec["name_ar"],
            "ver": chosen.get("ver", ""),
            "cat": spec["category"],
            "summary": summary_full,
            "size_mb": size_mb,
            "apk": chosen["apk"],
            "official": spec.get("official_url", ""),
            "icon": icon_url,
            "source": chosen.get("source", ""),
            "updated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        }
        catalog.append(record)
        logger.info(
            "[%d/%d] OK: %s v%s (%.1f MB via %s)",
            idx,
            len(GLOBAL_POPULAR_APPS),
            spec["name_en"],
            record["ver"] or "latest",
            size_mb,
            record["source"],
        )
        time.sleep(0.25)

    tmp = output_file.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(catalog, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, output_file)

    print(
        f"""
============================================================
      MDSROM GLOBAL POPULAR APPS SYNC REPORT
============================================================
Max App Size Limit : {max_app_mb} MB
Total Curated Apps : {len(GLOBAL_POPULAR_APPS)}
Ready in Catalog   : {len(catalog)}
  <= 48 MB (Direct): {direct_upload_count}
  > 48 MB (Link)   : {large_app_count}
Skipped (> Limit)  : {skipped_too_large}
Unavailable        : {failed_count}
Output File        : {output_file}
============================================================
"""
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
