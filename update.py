
import json
import urllib.request
from urllib.parse import urljoin
from datetime import datetime, timezone

INDEX_URL = "https://f-droid.org/repo/index-v2.json"
REPO_BASE = "https://f-droid.org/repo/"
USER_AGENT = "MDSROM-Global-Hub/2.0"

def localized(value, fallback=""):
    if isinstance(value, str):
        return value.strip()

    if isinstance(value, dict):
        for lang in ("ar", "en-US", "en"):
            if lang in value:
                result = localized(value[lang], "")
                if result:
                    return result

        for item in value.values():
            result = localized(item, "")
            if result:
                return result

    return fallback

def version_code(version):
    manifest = version.get("manifest") or {}
    try:
        return int(manifest.get("versionCode", 0))
    except (TypeError, ValueError):
        return 0

def file_url(file_data):
    if not isinstance(file_data, dict):
        return ""

    name = file_data.get("name", "")
    if not isinstance(name, str) or not name:
        return ""

    if name.startswith(("https://", "http://")):
        return name

    return urljoin(REPO_BASE, name.lstrip("/"))

def make_icon_url(icon):
    if not isinstance(icon, dict):
        return ""

    for lang in ("ar", "en-US", "en"):
        entry = icon.get(lang)
        url = file_url(entry)
        if url:
            return url

    for entry in icon.values():
        url = file_url(entry)
        if url:
            return url

    return ""

def main():
    request = urllib.request.Request(
        INDEX_URL,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Accept-Encoding": "identity"
        }
    )

    print("Downloading F-Droid Index V2...")

    with urllib.request.urlopen(request, timeout=240) as response:
        if response.status != 200:
            raise RuntimeError("F-Droid HTTP error")

        raw = response.read()

    if not raw:
        raise RuntimeError("Empty F-Droid response")

    data = json.loads(raw.decode("utf-8-sig"))
    packages = data.get("packages")

    if not isinstance(packages, dict):
        raise RuntimeError("Invalid F-Droid packages data")

    apps = []
    skipped = 0
    icons_found = 0

    for package_id, package_data in packages.items():
        try:
            metadata = package_data.get("metadata") or {}
            versions = package_data.get("versions") or {}

            if not isinstance(versions, dict) or not versions:
                skipped += 1
                continue

            valid_versions = [
                v for v in versions.values()
                if isinstance(v, dict) and version_code(v) > 0
            ]

            if not valid_versions:
                skipped += 1
                continue

            latest = max(valid_versions, key=version_code)
            manifest = latest.get("manifest") or {}
            file_info = latest.get("file") or {}

            filename = file_info.get("name", "")

            if not isinstance(filename, str) or not filename.lower().endswith(".apk"):
                skipped += 1
                continue

            apk_url = file_url(file_info)

            if not apk_url:
                skipped += 1
                continue

            size_bytes = file_info.get("size", 0)

            try:
                size_mb = round(float(size_bytes) / 1048576, 2)
            except (TypeError, ValueError):
                size_mb = 0

            categories = metadata.get("categories") or ["General"]

            if not isinstance(categories, list):
                categories = ["General"]

            icon = make_icon_url(metadata.get("icon"))

            if icon:
                icons_found += 1

            app = {
                "id": str(package_id),
                "name": localized(
                    metadata.get("name"), str(package_id)
                ),
                "summary": localized(
                    metadata.get("summary"), ""
                ),
                "description": localized(
                    metadata.get("description"), ""
                ),
                "cat": str(categories[0]) if categories else "General",
                "categories": categories,
                "ver": str(manifest.get("versionName", "")),
                "versionCode": version_code(latest),
                "size": size_mb,
                "icon": icon,
                "apk": apk_url,
                "source": "F-Droid",
                "added": metadata.get("added", 0),
                "lastUpdated": metadata.get("lastUpdated", 0),
                "license": metadata.get("license", ""),
                "webSite": metadata.get("webSite", ""),
                "sourceCode": metadata.get("sourceCode", "")
            }

            apps.append(app)

        except (AttributeError, TypeError, ValueError, KeyError):
            skipped += 1
            continue

    if not apps:
        raise RuntimeError("No valid applications extracted")

    apps.sort(key=lambda a: a["name"].lower())

    output = {
        "source": "F-Droid",
        "source_index": INDEX_URL,
        "generated": datetime.now(timezone.utc).isoformat(),
        "count": len(apps),
        "icons_count": icons_found,
        "skipped": skipped,
        "apps": apps
    }

    with open("apps.json", "w", encoding="utf-8") as file:
        json.dump(
            output,
            file,
            ensure_ascii=False,
            separators=(",", ":")
        )

    print("--------------------------------")
    print("SUCCESS")
    print("Applications:", len(apps))
    print("Icons found:", icons_found)
    print("Skipped:", skipped)
    print("Created apps.json")
    print("--------------------------------")

if __name__ == "__main__":
    main()
