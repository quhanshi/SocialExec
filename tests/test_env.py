"""Offline coverage for the shared TOML credential loader."""
import pytest

from socialrsi.env import ModelCredentials, load_credentials


TOML = 'base_url = "https://gateway.example/"\napi_key = "fixture-key"\nmodel = "fixture-model"\n'


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("SOCIALRSI_BASE_URL", "SOCIALRSI_API_KEY", "SOCIALRSI_MODEL"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("prefix", ["", "[llm]\n"])
def test_load_toml_with_windows_bom(tmp_path, prefix):
    (tmp_path / "llm.toml").write_text(prefix + TOML, encoding="utf-8-sig")
    assert load_credentials(tmp_path) == ModelCredentials(
        "https://gateway.example/v1", "fixture-key", "fixture-model"
    )


def test_overrides_and_no_double_v1(tmp_path, monkeypatch):
    (tmp_path / "llm.toml").write_text(TOML, encoding="utf-8")
    monkeypatch.setenv("SOCIALRSI_API_KEY", " env-key ")
    monkeypatch.setenv("SOCIALRSI_BASE_URL", "https://override.example/v1/")
    assert load_credentials(tmp_path) == ModelCredentials(
        "https://override.example/v1", "env-key", "fixture-model"
    )


def test_removed_txt_fallback_and_env_only(tmp_path, monkeypatch):
    (tmp_path / "llm.txt").write_text("https://retired.example\nold-key\nold-model\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"Missing model credentials: base_url, api_key, model"):
        load_credentials(tmp_path)
    monkeypatch.setenv("SOCIALRSI_BASE_URL", "https://override.example")
    monkeypatch.setenv("SOCIALRSI_API_KEY", "env-key")
    monkeypatch.setenv("SOCIALRSI_MODEL", "env-model")
    assert load_credentials(tmp_path, normalize_v1=False) == ModelCredentials(
        "https://override.example", "env-key", "env-model"
    )


@pytest.mark.parametrize(
    ("content", "match"),
    [
        ('api_key = "unclosed-fixture-secret', "Invalid llm.toml"),
        ("api_key = 123", "api_key.*quoted string"),
        ('base_url = "https://a.example"\n[llm]\n' + TOML, "not both"),
    ],
)
def test_invalid_toml_or_schema_is_reported_without_secrets(tmp_path, content, match):
    (tmp_path / "llm.toml").write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match=match) as exc:
        load_credentials(tmp_path)
    assert "fixture-secret" not in str(exc.value)
    assert exc.value.__cause__ is None
