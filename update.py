import gzip
import json
import urllib.request

INDEX_URL = "https://f-droid.org"
BASE_REPO = "https://f-droid.org"

def pick_lang(obj, fallback=""):
    if isinstance(obj, str):
        return obj
    if not isinstance(obj, dict):
        return fallback
    val = obj.get("ar") or obj.get("en-US") or next(iter(obj.values()), fallback)
    return val if isinstance(val, (str, dict)) else fallback

req = urllib.request.Request(
    INDEX_URL,
    headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "gzip"}
)
with urllib.request.urlopen(req, timeout=120) as resp:
    raw = resp.read()
    if resp.info().get("Content-Encoding") == "gzip":
        raw = gzip.decompress(raw)
    data = json.loads(raw.decode("utf-8"))

apps_list = []
for pkg_id, pkg_data in data.get("packages", {}).items():
    try:
        meta = pkg_data.get("metadata") or {}
        versions = pkg_data.get("versions") or {}
        if not versions:
            continue

        latest = max(versions.values(), key=lambda v: (v.get("manifest") or {}).get("versionCode", 0))
        file_info = latest.get("file") or {}
        file_name = file_info.get("name", "")
        if not isinstance(file_name, str) or not file_name.endswith(".apk"):
            continue

        icon_obj = pick_lang(meta.get("icon"), {})
        icon_path = icon_obj.get("name", "") if isinstance(icon_obj, dict) else ""
        icon_url = f"{BASE_REPO}{icon_path}" if icon_path else ""

        cats = meta.get("categories") or ["General"]
        cat_name = cats[0] if isinstance(cats, list) and len(cats) > 0 else "General"

        apps_list.append({
            "id": str(pkg_id),
            "name": str(pick_lang(meta.get("name"), pkg_id)),
            "summary": str(pick_lang(meta.get("summary"), "")),
            "cat": str(cat_name),
            "ver": str((latest.get("manifest") or {}).get("versionName", "1.0")),
            "size": round(float(file_info.get("size", 0)) / (1024 * 1024), 1),
            "icon": icon_url,
            "apk": f"{BASE_REPO}{file_name}"
        })
    except Exception:
        continue

apps_list.sort(key=lambda x: x["name"].lower())

with open("apps.json", "w", encoding="utf-8") as f:
    json.dump({"count": len(apps_list), "apps": apps_list}, f, ensure_ascii=False, separators=(",", ":"))

print(f"SUCCESS: {len(apps_list)} APKs synced.")
