import json
import urllib.request

INDEX_URL = "https://f-droid.org"
BASE_REPO = "https://f-droid.org"

def pick_lang(obj, fallback=""):
    if not isinstance(obj, dict):
        return fallback
    return obj.get("ar") or obj.get("en-US") or next(iter(obj.values()), fallback)

req = urllib.request.Request(INDEX_URL, headers={"User-Agent": "MDSROM-Sync/1.0"})
with urllib.request.urlopen(req, timeout=60) as resp:
    data = json.loads(resp.read().decode("utf-8"))

apps_list = []
for pkg_id, pkg_data in data.get("packages", {}).items():
    meta = pkg_data.get("metadata", {})
    versions = pkg_data.get("versions", {})
    if not versions:
        continue

    latest = max(versions.values(), key=lambda v: v.get("manifest", {}).get("versionCode", 0))
    file_info = latest.get("file", {})
    file_name = file_info.get("name", "")
    if not file_name.endswith(".apk"):
        continue

    icon_obj = pick_lang(meta.get("icon"), {})
    icon_path = icon_obj.get("name", "") if isinstance(icon_obj, dict) else ""
    icon_url = f"{BASE_REPO}{icon_path}" if icon_path else ""

    cats = meta.get("categories", ["General"])
    apps_list.append({
        "id": pkg_id,
        "name": pick_lang(meta.get("name"), pkg_id),
        "summary": pick_lang(meta.get("summary"), ""),
        "cat": cats if cats else "General",
        "ver": latest.get("manifest", {}).get("versionName", "1.0"),
        "size": round(file_info.get("size", 0) / (1024 * 1024), 1),
        "icon": icon_url,
        "apk": f"{BASE_REPO}{file_name}"
    })

apps_list.sort(key=lambda x: x["name"].lower())

with open("apps.json", "w", encoding="utf-8") as f:
    json.dump({"count": len(apps_list), "apps": apps_list}, f, ensure_ascii=False, separators=(",", ":"))

print(f"Synced {len(apps_list)} verified APKs.")
