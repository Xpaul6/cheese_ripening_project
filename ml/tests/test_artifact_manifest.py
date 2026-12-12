import json

import pytest

from ml.artifact_manifest import create_manifest, verify_manifest
from ml.release_rules import REQUIRED_RISK_CHECKS


def package(path, rules=2):
    (path / "models.joblib").write_bytes(b"fixture; never deserialized")
    (path / "model_info.json").write_text(
        json.dumps(
            {
                "version": "test",
                "feature_schema_version": 2,
                "promotion": {
                    "status": "passed",
                    "rules_version": rules,
                    "checks": {
                        "parent": dict.fromkeys(REQUIRED_RISK_CHECKS, True),
                        "baseline": dict.fromkeys(REQUIRED_RISK_CHECKS, True),
                        "readiness": {"mae_unchanged": True},
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    create_manifest(path)


def test_verified_package_and_immutable_manifest(tmp_path):
    package(tmp_path)
    assert verify_manifest(tmp_path)["model_version"] == "test"
    with pytest.raises(FileExistsError):
        create_manifest(tmp_path)


@pytest.mark.parametrize("name", ["models.joblib", "model_info.json"])
def test_modified_package_rejected_before_loading(tmp_path, name):
    package(tmp_path)
    with (tmp_path / name).open("ab") as file:
        file.write(b"corruption")
    with pytest.raises(ValueError, match="checksum"):
        verify_manifest(tmp_path)


def test_old_approval_does_not_become_new_approval(tmp_path):
    package(tmp_path, rules=1)
    with pytest.raises(ValueError, match="approval"):
        verify_manifest(tmp_path)
    assert verify_manifest(tmp_path, require_approved=False)
