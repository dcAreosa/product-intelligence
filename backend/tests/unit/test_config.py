import pytest
from pydantic import ValidationError

from product_intelligence.infrastructure.config import Settings, validate_test_database_name


def test_production_rejects_default_placeholder_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    with pytest.raises(ValidationError, match="POSTGRES_PASSWORD"):
        Settings(app_env="production")
    with pytest.raises(ValidationError, match="POSTGRES_PASSWORD"):
        Settings(
            app_env="production",
            auth_mode="token",
            api_auth_tokens_json='[{"token": "strong-prod-bearer", "principal_id": "prod"}]',
        )


def test_production_rejects_empty_password() -> None:
    with pytest.raises(ValidationError, match="POSTGRES_PASSWORD"):
        Settings(app_env="production", postgres_password="")


def test_production_accepts_non_placeholder_password() -> None:
    settings = Settings(
        app_env="production",
        postgres_password="strong-prod-secret-value",
        auth_mode="token",
        api_auth_tokens_json='[{"token": "strong-prod-bearer", "principal_id": "prod"}]',
    )
    assert settings.app_env == "production"
    assert settings.postgres_password == "strong-prod-secret-value"
    assert settings.auth_mode == "token"


def test_integration_test_db_guard_rejects_non_test_databases() -> None:
    for unsafe in ("", "product_intelligence", "prod_db", "development"):
        with pytest.raises(RuntimeError, match="non-test database"):
            validate_test_database_name(unsafe)

    assert validate_test_database_name("product_intelligence_test") == "product_intelligence_test"


def test_configured_woo_store_hosts_isolate_zoca_and_digalco() -> None:
    settings = Settings()
    zoca_canon, zoca_local = settings.resolve_woo_hosts("zoca_woocommerce")
    digalco_canon, digalco_local = settings.resolve_woo_hosts("digalco_woocommerce")
    assert zoca_canon == ("zoca.es", "www.zoca.es")
    assert zoca_local == ("zoca-local.ddev.site",)
    assert digalco_canon == ("digalco.com",)
    assert digalco_local == ("digalco-local.ddev.site",)
    assert set(zoca_canon).isdisjoint(digalco_canon)
    assert set(zoca_local).isdisjoint(digalco_local)

    override = Settings(
        woo_digalco_canonical_hosts=" Digalco.COM , shop.digalco.com , digalco.com ",
        woo_digalco_local_hosts="digalco-local.ddev.site",
    )
    assert override.resolve_woo_hosts("digalco") == (
        ("digalco.com", "shop.digalco.com"),
        ("digalco-local.ddev.site",),
    )


def test_ai_analyst_provider_defaults_local_and_fails_closed_on_remote() -> None:
    default_settings = Settings()
    assert default_settings.ai_analyst_provider == "local_llama_cpp"
    assert default_settings.ai_analyst_allow_remote is False
    assert default_settings.ai_analyst_allow_real_data_remote is False
    assert default_settings.ai_analyst_llm_base_url == "http://127.0.0.1:8081"

    with pytest.raises(ValidationError, match="loopback host"):
        Settings(ai_analyst_llm_base_url="https://api.openai.com")

    with pytest.raises(ValidationError, match="AI_ANALYST_ALLOW_REMOTE=true"):
        Settings(ai_analyst_provider="remote_api")

    with pytest.raises(ValidationError, match="AI_ANALYST_REMOTE_API_KEY"):
        Settings(ai_analyst_provider="remote_api", ai_analyst_allow_remote=True)

    with pytest.raises(ValidationError, match="https://"):
        Settings(
            ai_analyst_provider="remote_api",
            ai_analyst_allow_remote=True,
            ai_analyst_remote_api_base_url="http://api.openai.com/v1",
            ai_analyst_remote_api_key="test-key-placeholder",
            ai_analyst_remote_model_id="gpt-5-mini",
            ai_analyst_remote_max_context_tokens=128000,
        )

    with pytest.raises(ValidationError, match="AI_ANALYST_REMOTE_MODEL_ID"):
        Settings(
            ai_analyst_provider="remote_api",
            ai_analyst_allow_remote=True,
            ai_analyst_remote_api_key="test-key-placeholder",
        )

    with pytest.raises(ValidationError, match="AI_ANALYST_REMOTE_MAX_CONTEXT_TOKENS"):
        Settings(
            ai_analyst_provider="remote_api",
            ai_analyst_allow_remote=True,
            ai_analyst_remote_api_key="test-key-placeholder",
            ai_analyst_remote_model_id="gpt-5-mini",
        )

    remote_settings = Settings(
        ai_analyst_provider="remote_api",
        ai_analyst_allow_remote=True,
        ai_analyst_remote_api_key="sk-test-placeholder-must-never-leak",
        ai_analyst_remote_model_id="gpt-5-mini",
        ai_analyst_remote_max_context_tokens=128000,
    )
    assert remote_settings.ai_analyst_provider == "remote_api"
    assert remote_settings.ai_analyst_remote_store_responses is False
    assert "sk-test-placeholder-must-never-leak" not in repr(remote_settings)
