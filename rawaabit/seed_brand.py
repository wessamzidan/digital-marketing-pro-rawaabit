#!/usr/bin/env python3
"""
seed_brand.py
=============
Load a brand pack (profile overlay + guidelines) into Digital Marketing Pro's brand store,
so every skill reads it: ~/.claude-marketing/brands/<slug>/profile.json and guidelines/.

A brand pack is a folder:
    profile.overlay.json      sections of profile.json (identity, brand_voice, language, ...)
    guidelines/<category>.md  voice-and-tone, messaging, restrictions, channel-styles,
                              visual-identity; any other name is saved as a custom guideline

The filled AlRawaabit pack holds internal policy and lives OUTSIDE this public repo
(rawaabit/brand-private/ is gitignored; keep the master copy in Nextcloud or the brain).
rawaabit/brand-template/ is the empty shape to copy.

Usage:
    python rawaabit/seed_brand.py --source rawaabit/brand-private
    python rawaabit/seed_brand.py --source PATH --slug alrawaabit --dry-run
    python rawaabit/seed_brand.py --source PATH --overwrite   # pack values replace filled fields

Merging: on a brand this run creates, the pack's values are used as given. On an existing
brand only EMPTY fields are filled ("" / [] / {}), unless --overwrite. Exit 0 on success,
1 on an error, 2 when nothing was written (--dry-run).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
import _common  # noqa: E402

CATEGORIES = {"voice-and-tone", "messaging", "restrictions", "channel-styles", "visual-identity"}
KEEP = {"brand_slug", "created_at", "schema_version"}  # never taken from a pack


def _empty(value) -> bool:
    return value in ("", None) or value == [] or value == {}


def merge(base, overlay, overwrite: bool):
    """Overlay into base. Dicts merge key by key; any other value replaces the base value
    when overwrite is set or the base value is empty."""
    if isinstance(base, dict) and isinstance(overlay, dict):
        out = dict(base)
        for key, value in overlay.items():
            if key in KEEP:
                continue
            out[key] = merge(base.get(key), value, overwrite) if key in base else value
        return out
    return overlay if (overwrite or _empty(base)) else base


def run(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Load a brand pack into the DMP brand store.")
    parser.add_argument("--source", required=True, help="brand pack folder (profile.overlay.json + guidelines/)")
    parser.add_argument("--slug", default="alrawaabit", type=_common.path_component,
                        help="brand slug (default: alrawaabit)")
    parser.add_argument("--name", help="brand name for a new brand (default: the pack's brand_name)")
    parser.add_argument("--overwrite", action="store_true", help="pack values replace filled fields")
    parser.add_argument("--dry-run", action="store_true", help="show what would change; write nothing")
    args = parser.parse_args(argv)

    source = Path(args.source).expanduser()
    overlay_path = source / "profile.overlay.json"
    try:
        overlay = _common.read_json(overlay_path)
    except (OSError, ValueError) as exc:
        print(json.dumps({"error": f"cannot read {overlay_path}: {exc}"}, ensure_ascii=False))
        return 1
    problems = _common.profile_problems(overlay)
    if problems:
        print(json.dumps({"error": "; ".join(problems)}, ensure_ascii=False))
        return 1
    name = args.name or overlay.get("brand_name") or args.slug
    guidelines = sorted((source / "guidelines").glob("*.md")) if (source / "guidelines").is_dir() else []

    profile_path = _common.brands_root() / args.slug / "profile.json"
    created = not profile_path.exists()
    if args.dry_run:
        print(json.dumps({"dry_run": True, "slug": args.slug, "would_create_brand": created,
                          "profile": str(profile_path),
                          "sections": sorted(k for k in overlay if k not in KEEP),
                          "guidelines": [g.stem for g in guidelines]}, ensure_ascii=False, indent=2))
        return 2

    if created:
        proc = subprocess.run([sys.executable, str(SCRIPTS / "setup.py"), "--create-brand", name,
                               "--slug", args.slug], capture_output=True, text=True)
        print(proc.stdout.strip(), file=sys.stderr)
        if proc.returncode != 0 or not profile_path.exists():
            print(json.dumps({"error": "setup.py --create-brand failed", "stderr": proc.stderr.strip()},
                             ensure_ascii=False))
            return 1

    profile = _common.load_profile(profile_path)
    merged = merge(profile, overlay, overwrite=args.overwrite or created)
    merged["updated_at"] = datetime.now().isoformat()
    problems = _common.profile_problems(merged)
    if problems:
        print(json.dumps({"error": "; ".join(problems)}, ensure_ascii=False))
        return 1
    _common.atomic_write_json(profile_path, merged)

    saved = []
    for path in guidelines:
        category = path.stem if path.stem in CATEGORIES else path.stem.lower()
        proc = subprocess.run([sys.executable, str(SCRIPTS / "guidelines-manager.py"), "--brand", args.slug,
                               "--action", "save", "--category", category, "--file", str(path)],
                              capture_output=True, text=True)
        try:
            result = json.loads(proc.stdout)
        except ValueError:
            result = {"error": proc.stderr.strip() or proc.stdout.strip()}
        if result.get("status") != "saved":
            print(json.dumps({"error": f"guideline {path.name} not saved", "detail": result}, ensure_ascii=False))
            return 1
        saved.append(category)

    print(json.dumps({"status": "seeded", "slug": args.slug, "brand_created": created,
                      "profile": str(profile_path), "guidelines_saved": saved,
                      "next": "Run /digital-marketing-pro:validate-profile, then "
                              "/digital-marketing-pro:engagement start"}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(run())
