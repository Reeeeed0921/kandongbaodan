"""Check the organized delivery, keeping the original handoff manifest untouched."""
from pathlib import Path
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "docs/maintenance/current_manifest.json"
EXCLUDED_DIRS = {
    ".git", ".local", ".dart_tool", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".idea",
}
EXCLUDED_PATHS = {"backend/data", "backend/model_cache", "runtime/native/current"}
EXCLUDED_FILES = {".DS_Store", ".flutter-plugins", ".flutter-plugins-dependencies", ".alipay-sandbox.json"}


def delivery_files():
    for directory, dirs, names in os.walk(ROOT):
        parent = Path(directory)
        dirs[:] = sorted(
            name for name in dirs
            if name not in EXCLUDED_DIRS
            and (parent / name).relative_to(ROOT).as_posix() not in EXCLUDED_PATHS
            and not (parent / name).is_symlink()
            and (
                parent.relative_to(ROOT).as_posix() != "frontend/build"
                or name == "web"
            )
        )
        for name in sorted(names):
            path = parent / name
            relative = path.relative_to(ROOT).as_posix()
            if (
                path == MANIFEST or name in EXCLUDED_FILES
                or path.suffix in {".pyc", ".pyo"}
                or relative in EXCLUDED_PATHS or path.is_symlink()
                or (relative.startswith("frontend/build/")
                    and not relative.startswith("frontend/build/web/"))
            ):
                continue
            yield path


def record(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return {
        "path": path.relative_to(ROOT).as_posix(),
        "bytes": path.stat().st_size,
        "sha256": digest.hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--refresh", action="store_true",
        help="Record the current delivery baseline; this does not run business tests.",
    )
    args = parser.parse_args()
    current_paths = {path.relative_to(ROOT).as_posix(): path for path in delivery_files()}
    if args.refresh:
        data = {
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "scope": "Organized delivery including prebuilt web and bundled models/runtime; "
                     "excluding generated environments, caches and backend business data.",
            "original_manifest": "docs/archive/handoff-20261109/交接完整性清单.json",
            "files": [record(current_paths[name]) for name in sorted(current_paths)],
        }
        MANIFEST.parent.mkdir(parents=True, exist_ok=True)
        MANIFEST.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Recorded {len(data['files'])} delivery files in {MANIFEST.relative_to(ROOT)}")
        return 0
    if not MANIFEST.is_file():
        parser.exit(1, "Current manifest is missing. Use --refresh only after reviewing the delivery.\n")
    expected = json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]
    issues = []
    expected_names = set()
    for row in expected:
        name = row["path"]
        expected_names.add(name)
        path = current_paths.get(name)
        if path is None:
            issues.append(("missing", name))
        elif path.stat().st_size != row["bytes"] or record(path)["sha256"] != row["sha256"]:
            issues.append(("changed", name))
    issues.extend(("extra", name) for name in sorted(current_paths.keys() - expected_names))
    print(f"Checked {len(expected)} files; mismatches: {len(issues)}")
    for kind, name in issues:
        print(f"{kind}: {name}")
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
