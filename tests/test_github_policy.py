import json

from mcp_server.github_policy import (
    POLICY_VERSION,
    load_repository_action_config,
)


def test_admin_configuration_is_strict_and_cannot_remove_behavioral_or_ci_gates(tmp_path):
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({
        "version": POLICY_VERSION,
        "repositories": {"acme/demo": {
            "publish_review_comments": True,
            "enable_autonomous_fixes": True,
            "allowed_low_risk_categories": ["style"],
            "required_checks": ["syntax", "static"],
        }},
    }))
    configs = load_repository_action_config(str(path))
    assert configs == {}  # Misconfigured policy fails closed.
    path.write_text(json.dumps({
        "version": POLICY_VERSION,
        "repositories": {"acme/demo": {"publish_review_comments": True, "owner_instruction": "from PR"}},
    }))
    assert load_repository_action_config(str(path)) == {}

    path.write_text(json.dumps({
        "version": POLICY_VERSION,
        "repositories": {"acme/demo": {
            "required_github_checks": ["unit-tests", "lint / python"],
            "allow_source_sharing": True,
        }},
    }))
    trusted = load_repository_action_config(str(path))["acme/demo"]
    assert trusted.required_github_checks == ("unit-tests", "lint / python")
    assert trusted.allow_source_sharing is True


def test_policy_cannot_lower_floor_or_remove_hard_protected_paths(tmp_path):
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({
        "version": POLICY_VERSION,
        "repositories": {"acme/demo": {
            "publish_review_comments": True,
            "enable_autonomous_fixes": True,
            "allowed_low_risk_categories": ["style"],
            "confidence_threshold": 0.50,
            "max_changed_lines": 3,
            "protected_paths": [],
            "permitted_branches": ["feature"],
            "required_checks": ["syntax", "static", "behavioral", "ci"],
        }},
    }))
    assert load_repository_action_config(str(path)) == {}
    path.write_text(json.dumps({
        "version": POLICY_VERSION,
        "repositories": {"acme/demo": {
            "publish_review_comments": True,
            "enable_autonomous_fixes": True,
            "allowed_low_risk_categories": ["style"],
            "protected_paths": [],
            "permitted_branches": ["feature"],
            "required_checks": ["syntax", "static", "behavioral", "ci"],
        }},
    }))
    config = load_repository_action_config(str(path))["acme/demo"]
    assert ".github/" in config.protected_paths
