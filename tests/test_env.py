"""Offline coverage for the shared TOML credential loader."""
import pytest

from socialrsi.env import ModelCredentials, load_credentials, load_gateway_credentials, load_max_output_tokens


TOML = '[default]\nbase_url = "https://gateway.example/"\napi_key = "fixture-key"\nmodel = "fixture-model"\n'


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("SOCIALRSI_BASE_URL", "SOCIALRSI_API_KEY", "SOCIALRSI_MODEL"):
        monkeypatch.delenv(name, raising=False)


def test_output_limit_without_credentials(tmp_path):
    assert load_max_output_tokens(tmp_path) == 32768
    path = tmp_path / "llm.toml"
    path.write_text(TOML, encoding="utf-8")
    assert load_max_output_tokens(tmp_path) == 32768
    path.write_text("[default]\nmax_output_tokens = 12345\n", encoding="utf-8-sig")
    assert load_max_output_tokens(tmp_path) == 12345


@pytest.mark.parametrize("value", ["0", "-1", "true", "1.5", '"123"'])
def test_output_limit_requires_positive_integer(tmp_path, value):
    (tmp_path / "llm.toml").write_text(TOML + f"max_output_tokens = {value}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="positive integer"):
        load_max_output_tokens(tmp_path)


def test_load_toml_with_windows_bom(tmp_path):
    (tmp_path / "llm.toml").write_text(TOML, encoding="utf-8-sig")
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
        ("[default]\napi_key = 123", "api_key.*quoted string"),
        ('base_url = "https://a.example"\n[llm]\n' + TOML, r"under \[default\]"),
    ],
)
def test_invalid_toml_or_schema_is_reported_without_secrets(tmp_path, content, match):
    (tmp_path / "llm.toml").write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match=match) as exc:
        load_credentials(tmp_path)
    assert "fixture-secret" not in str(exc.value)
    assert exc.value.__cause__ is None


def test_profile_inherits_default_and_can_override_per_field(tmp_path, monkeypatch):
    (tmp_path / "llm.toml").write_text(TOML + """
[profiles.qwen]
model = "qwen4-max"

[profiles.alt]
model = "alt-model"
base_url = "https://other.example/v1"
api_key = "other-key"
""", encoding="utf-8")
    monkeypatch.setenv("SOCIALRSI_API_KEY", "env-key")
    default, by_model = load_gateway_credentials(tmp_path)
    assert default == ModelCredentials("https://gateway.example/v1", "env-key", "fixture-model")
    assert by_model == {
        "qwen4-max": ModelCredentials("https://gateway.example/v1", "env-key", "qwen4-max"),
        "alt-model": ModelCredentials("https://other.example/v1", "other-key", "alt-model"),
    }


def test_duplicate_profile_models_are_rejected(tmp_path):
    (tmp_path / "llm.toml").write_text(TOML + """
[profiles.first]
model = "same"

[profiles.second]
model = "same"
""", encoding="utf-8")
    with pytest.raises(ValueError, match="distinct model ID"):
        load_gateway_credentials(tmp_path)
