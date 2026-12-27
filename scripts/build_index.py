#!/usr/bin/env python3
"""
Builds the static GMML Marketplace index (site/index.json) from mods/*.json.

For each entry in mods/<id>.json, queries the mod repository's latest GitHub Release,
downloads its .gmmod asset, validates manifest.json inside the archive, extracts
metadata, and computes SHA256. Zero third-party Python dependencies required.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import io
import json
import os
import re
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

MOD_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
MAX_GMMOD_BYTES = 128 * 1024 * 1024


def http_get(url: str, token: str | None = None, accept: str | None = None) -> bytes:
    headers = {"User-Agent": "gmml-registry-indexer/1.0"}
    if accept:
        headers["Accept"] = accept
    if token and "api.github.com" in url:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read(MAX_GMMOD_BYTES + 1)
        if len(data) > MAX_GMMOD_BYTES:
            raise ValueError(f"Asset exceeds {MAX_GMMOD_BYTES} bytes limit: {url}")
        return data


def validate_registry_entry(path: Path) -> dict:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: root must be a JSON object")

    mod_id = raw.get("id", "")
    if not isinstance(mod_id, str) or not MOD_ID_RE.match(mod_id):
        raise ValueError(f"{path}: invalid mod id '{mod_id}'")
    if path.stem != mod_id:
        raise ValueError(f"{path}: filename stem '{path.stem}' must match id '{mod_id}'")

    repo = raw.get("repo", "")
    if not isinstance(repo, str) or not REPO_RE.match(repo):
        raise ValueError(f"{path}: invalid GitHub repo '{repo}' (expected owner/name)")

    tags = raw.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(t, str) and 1 <= len(t) <= 32 for t in tags):
        raise ValueError(f"{path}: 'tags' must be a list of short strings")

    return {
        "id": mod_id,
        "repo": repo,
        "tags": [t.strip().lower() for t in tags if t.strip()],
        "homepage": raw.get("homepage") or f"https://github.com/{repo}",
        "min_gmml_version": raw.get("min_gmml_version", ""),
    }


def extract_manifest_from_gmmod(archive_bytes: bytes, expected_id: str) -> dict:
    with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as zf:
        names = [n.replace("\\", "/") for n in zf.namelist() if not n.endswith("/")]
        manifest_name = None
        strip_prefix = ""
        for n in names:
            if n.lower() == "manifest.json":
                manifest_name = n
                break
        if not manifest_name:
            depth1 = [n for n in names if n.count("/") == 1 and n.rsplit("/", 1)[1].lower() == "manifest.json"]
            if len(depth1) == 1:
                manifest_name = depth1[0]
                strip_prefix = manifest_name.rsplit("/", 1)[0] + "/"
        if not manifest_name:
            raise ValueError("Archive does not contain manifest.json at root")

        raw = zf.read(manifest_name).decode("utf-8-sig")
        manifest = json.loads(raw)
        if not isinstance(manifest, dict):
            raise ValueError("manifest.json must be a JSON object")

        actual_id = manifest.get("id", "")
        if actual_id != expected_id:
            raise ValueError(f"manifest.json id '{actual_id}' does not match registry id '{expected_id}'")

        entry = manifest.get("entry", "main.js").replace("\\", "/")
        expected_entry = (strip_prefix + entry).lower()
        if not any(n.lower() == expected_entry for n in names):
            raise ValueError(f"Entry script '{entry}' not found in .gmmod archive")

        return manifest


def fetch_latest_release(repo: str, token: str | None) -> dict | None:
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    try:
        data = http_get(api_url, token=token, accept="application/vnd.github+json")
        return json.loads(data.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def build_entry(entry: dict, token: str | None, strict: bool) -> dict | None:
    repo = entry["repo"]
    release = fetch_latest_release(repo, token)
    if release is None:
        msg = f"[{entry['id']}] No published GitHub Release found for {repo}"
        if strict:
            raise ValueError(msg)
        print(f"WARN: {msg} (skipped from index)", file=sys.stderr)
        return None

    assets = release.get("assets", [])
    gmmod_asset = None
    for a in assets:
        name = str(a.get("name", ""))
        if name.lower().endswith(".gmmod"):
            gmmod_asset = a
            break

    if not gmmod_asset:
        msg = f"[{entry['id']}] Latest release '{release.get('tag_name')}' has no .gmmod asset"
        if strict:
            raise ValueError(msg)
        print(f"WARN: {msg} (skipped from index)", file=sys.stderr)
        return None

    download_url = gmmod_asset["browser_download_url"]
    archive_bytes = http_get(download_url, token=None)
    manifest = extract_manifest_from_gmmod(archive_bytes, entry["id"])
    sha256 = hashlib.sha256(archive_bytes).hexdigest()

    result = {
        "id": entry["id"],
        "name": manifest.get("name") or entry["id"],
        "version": manifest.get("version") or str(release.get("tag_name", "0.1.0")).lstrip("v"),
        "author": manifest.get("author") or repo.split("/", 1)[0],
        "description": manifest.get("description") or "",
        "tags": entry["tags"],
        "repo": repo,
        "homepage": entry["homepage"],
        "release_url": release.get("html_url") or f"https://github.com/{repo}/releases",
        "download_url": download_url,
        "sha256": sha256,
        "size_bytes": len(archive_bytes),
        "published_at": release.get("published_at") or "",
    }
    if entry["min_gmml_version"]:
        result["min_gmml_version"] = entry["min_gmml_version"]
    return result


def write_landing_html(out_dir: Path, index_data: dict) -> None:
    count = len(index_data.get("mods", []))
    gen = index_data.get("generated_at", "")
    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>GMML Official Mod Registry</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; max-width: 720px; margin: 48px auto; padding: 0 20px; background: #12141a; color: #e6e9ef; }}
    a {{ color: #6bb5ff; }}
    code {{ background: #1e222d; padding: 2px 6px; border-radius: 4px; }}
  </style>
</head>
<body>
  <h1>GMML Official Mod Registry</h1>
  <p>Indexed mods: <strong>{count}</strong> &middot; Last updated: <code>{gen}</code></p>
  <p>JSON index: <a href="./index.json"><code>index.json</code></a></p>
  <p>Repository: <a href="https://github.com/GameMaker-Modding/gmml-registry">GameMaker-Modding/gmml-registry</a></p>
</body>
</html>
"""
    (out_dir / "index.html").write_text(html, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build GMML Marketplace index.json")
    parser.add_argument("--mods-dir", default="mods", help="Directory containing <mod_id>.json descriptors")
    parser.add_argument("--out-dir", default="site", help="Output directory for index.json")
    parser.add_argument("--check", action="store_true", help="Validate descriptors only (skip network if --offline)")
    parser.add_argument("--offline", action="store_true", help="Do not query GitHub API (schema check only)")
    parser.add_argument("--strict", action="store_true", help="Fail if any mod has no published .gmmod release")
    args = parser.parse_args()

    mods_dir = Path(args.mods_dir)
    if not mods_dir.is_dir():
        print(f"Error: mods directory not found: {mods_dir}", file=sys.stderr)
        return 1

    descriptors = sorted(mods_dir.glob("*.json"))
    entries = []
    seen_ids = set()
    for p in descriptors:
        entry = validate_registry_entry(p)
        if entry["id"] in seen_ids:
            raise ValueError(f"Duplicate mod id: {entry['id']}")
        seen_ids.add(entry["id"])
        entries.append(entry)

    print(f"Validated {len(entries)} registry descriptor(s).")
    if args.offline:
        return 0

    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    indexed_mods = []
    for entry in entries:
        built = build_entry(entry, token=token, strict=args.strict)
        if built is not None:
            indexed_mods.append(built)
            print(f"  + {built['id']} v{built['version']} ({built['size_bytes']} B, sha256={built['sha256'][:12]}...)")

    if args.check:
        print("Validation check passed.")
        return 0

    indexed_mods.sort(key=lambda m: m["id"].lower())
    index_data = {
        "schema_version": 1,
        "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mods": indexed_mods,
    }

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "index.json").write_text(json.dumps(index_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    write_landing_html(out_dir, index_data)
    print(f"Wrote {out_dir / 'index.json'} with {len(indexed_mods)} mod(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
