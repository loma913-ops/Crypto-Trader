"""Unit tests for fail-fast Secret Manager JSON bundle loading."""

import json
import pytest

from ops.secrets import SecretsError, load_exchange_secrets, load_ops_secrets


def test_load_ops_secrets_valid() -> None:
    env = {
        "OPS_SECRETS": json.dumps(
            {
                "telegram_bot_token": "123:ABC",
                "telegram_webhook_secret": "whsec_test",
                "telegram_allowed_chat_ids": [1001, 1002],
                "telegram_allowed_user_ids": [2001],
                "gemini_api_key": "gem_key_123",
            }
        )
    }
    ops = load_ops_secrets("OPS_SECRETS", env=env)
    assert ops.telegram_bot_token == "123:ABC"
    assert ops.telegram_webhook_secret == "whsec_test"
    assert ops.telegram_allowed_chat_ids == frozenset({1001, 1002})
    assert ops.telegram_allowed_user_ids == frozenset({2001})
    assert ops.gemini_api_key == "gem_key_123"
    assert "gem_key_123" not in repr(ops)
    assert "whsec_test" not in repr(ops)


def test_load_ops_secrets_rejects_missing_or_invalid() -> None:
    with pytest.raises(SecretsError, match="missing or empty"):
        load_ops_secrets("OPS_SECRETS", env={})

    with pytest.raises(SecretsError, match="valid JSON"):
        load_ops_secrets("OPS_SECRETS", env={"OPS_SECRETS": "{not-json"})

    bad_ids = {
        "OPS_SECRETS": json.dumps(
            {
                "telegram_bot_token": "123:ABC",
                "telegram_webhook_secret": "whsec",
                "telegram_allowed_chat_ids": ["not_an_int"],
                "telegram_allowed_user_ids": [2001],
                "gemini_api_key": "gem_key",
            }
        )
    }
    with pytest.raises(SecretsError, match="only integers"):
        load_ops_secrets("OPS_SECRETS", env=bad_ids)


def test_load_exchange_secrets_shadow_vs_live() -> None:
    assert load_exchange_secrets("EXCHANGE_SECRETS", required=False, env={}) is None
    assert load_exchange_secrets("EXCHANGE_SECRETS", required=False, env={"EXCHANGE_SECRETS": "{}"}) is None

    with pytest.raises(SecretsError, match="missing or empty"):
        load_exchange_secrets("EXCHANGE_SECRETS", required=True, env={})

    with pytest.raises(SecretsError, match="empty JSON object"):
        load_exchange_secrets("EXCHANGE_SECRETS", required=True, env={"EXCHANGE_SECRETS": "{}"})

    valid = {
        "EXCHANGE_SECRETS": json.dumps(
            {"poloniex_api_key": "pk_1", "poloniex_api_secret": "ps_1"}
        )
    }
    ex = load_exchange_secrets("EXCHANGE_SECRETS", required=True, env=valid)
    assert ex is not None
    assert ex.poloniex_api_key == "pk_1"
    assert "ps_1" not in repr(ex)
