import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN_ID = "io.github.joaoant42.worklog"


@pytest.fixture(scope="module")
def manifest() -> dict:
    with (ROOT / "aoe-plugin.toml").open("rb") as fh:
        return tomllib.load(fh)


@pytest.fixture(scope="module")
def integration(manifest: dict) -> dict:
    entries = manifest["agent_integrations"]
    assert len(entries) == 1
    return entries[0]


@pytest.fixture(scope="module")
def pyproject() -> dict:
    with (ROOT / "pyproject.toml").open("rb") as fh:
        return tomllib.load(fh)


def test_manifest_id_is_the_worklog_plugin_id(manifest: dict) -> None:
    assert manifest["id"] == PLUGIN_ID


def test_manifest_targets_api_version_43(manifest: dict) -> None:
    assert manifest["api_version"] == 43


def test_manifest_requires_aoe_1_29_up_to_2(manifest: dict) -> None:
    assert manifest["aoe_version"] == ">=1.29.0, <2.0.0"


def test_manifest_declares_only_the_session_integration_capability(manifest: dict) -> None:
    assert manifest["capabilities"] == ["session.integration"]


def test_manifest_has_no_runtime_build_step(manifest: dict) -> None:
    assert "runtime" not in manifest


def test_manifest_has_exactly_one_agent_integration(manifest: dict) -> None:
    assert len(manifest["agent_integrations"]) == 1


def test_integration_tool_and_display_name(integration: dict) -> None:
    assert integration["tool"] == "worklog"
    assert integration["display_name"] == "Worklog"


def test_integration_provider_versions(integration: dict) -> None:
    assert integration["provider_versions"] == [">=0.1.0"]


def test_integration_launches_on_the_host_only(integration: dict) -> None:
    assert integration["launch"]["host_only"] is True


def test_integration_detects_native_or_pane(integration: dict) -> None:
    assert integration["detection"]["mode"] == "native_or_pane"


def test_integration_has_one_waiting_pane_rule_with_the_needs_you_regex(integration: dict) -> None:
    rules = integration["detection"]["pane"]
    assert len(rules) == 1
    assert rules[0]["status"] == "waiting"
    assert rules[0]["regex"] == "(?m)^[1-9][0-9]* needs? you"


def test_command_runs_through_sh_dash_c(integration: dict) -> None:
    assert integration["command"].startswith("sh -c ")


def test_command_points_at_the_plugin_directory(integration: dict) -> None:
    assert f"plugins/{PLUGIN_ID}" in integration["command"]


def test_command_runs_the_package_with_isolated_python(integration: dict) -> None:
    assert "python3 -P -s -m worklog_terminal" in integration["command"]


@pytest.mark.parametrize(
    "config_dir",
    [
        "$XDG_CONFIG_HOME/agent-of-empires",
        "$HOME/.config/agent-of-empires",
        "$HOME/.agent-of-empires",
    ],
)
def test_command_searches_every_aoe_config_dir(integration: dict, config_dir: str) -> None:
    assert config_dir in integration["command"]


def test_pyproject_requires_python_3_11(pyproject: dict) -> None:
    assert pyproject["project"]["requires-python"] == ">=3.11"


def test_pyproject_has_no_build_system(pyproject: dict) -> None:
    assert "build-system" not in pyproject


def test_pyproject_configures_ruff(pyproject: dict) -> None:
    assert "ruff" in pyproject["tool"]


def test_pyproject_configures_mypy(pyproject: dict) -> None:
    assert "mypy" in pyproject["tool"]
