"""Integrity manifest, checked before deserializing a local model package."""

import argparse
import hashlib
import json
from pathlib import Path

from ml.release_rules import REQUIRED_RISK_CHECKS, RULES_VERSION

FILES = ("models.joblib", "model_info.json")


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def create_manifest(directory):
    directory = Path(directory)
    info = json.loads((directory / "model_info.json").read_text(encoding="utf-8"))
    manifest = {
        "manifest_version": 1,
        "model_version": info["version"],
        "feature_schema_version": info["feature_schema_version"],
        "files": {name: digest(directory / name) for name in FILES},
    }
    path = directory / "manifest.json"
    if path.exists():
        raise FileExistsError("Manifest already exists; use a new immutable package")
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def verify_manifest(directory, *, require_approved=True):
    directory = Path(directory)
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("manifest_version") != 1 or set(manifest.get("files", {})) != set(FILES):
        raise ValueError("Unsupported or incomplete model manifest")
    for name in FILES:
        if digest(directory / name) != manifest["files"][name]:
            raise ValueError(f"Model package checksum mismatch: {name}")
    info = json.loads((directory / "model_info.json").read_text(encoding="utf-8"))
    if (
        info["version"] != manifest["model_version"]
        or info["feature_schema_version"] != manifest["feature_schema_version"]
    ):
        raise ValueError("Manifest and model metadata disagree")
    if require_approved:
        promotion = info.get("promotion", {})
        groups = promotion.get("checks", {})
        if (
            promotion.get("status") != "passed"
            or promotion.get("rules_version") != RULES_VERSION
            or not all(group in groups for group in ["parent", "baseline", "readiness"])
            or not all(
                REQUIRED_RISK_CHECKS.issubset(groups.get(name, {}))
                for name in ["parent", "baseline"]
            )
            or groups.get("readiness", {}).get("mae_unchanged") is not True
            or not all(
                checks and all(value is True for value in checks.values())
                for checks in groups.values()
            )
        ):
            raise ValueError("Model lacks approval under current promotion rules")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["create", "verify"])
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    result = (
        create_manifest(args.directory)
        if args.action == "create"
        else verify_manifest(args.directory)
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
