"""Fail-fast Secret Manager JSON bundle loader and validator."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
import os
from typing import Any, Literal, overload


class SecretsError(RuntimeError):
    """Raised when required Secret Manager environment bundles are missing or invalid."""


@dataclass(frozen=True)
class OpsSecrets:
    """Operational credentials stored in the OPS_SECRETS JSON bundle."""

    telegram_bot_token: str
    telegram_webhook_secret: str
    telegram_allowed_chat_ids: frozenset[int]
    telegram_allowed_user_ids: frozenset[int]
    gemini_api_key: str

    def __repr__(self) -> str:
        return (
            "OpsSecrets(telegram_bot_token='***', telegram_webhook_secret='***', "
            f"telegram_allowed_chat_ids={sorted(self.telegram_allowed_chat_ids)}, "
            f"telegram_allowed_user_ids={sorted(self.telegram_allowed_user_ids)}, "
            "gemini_api_key='***')"
        )


@dataclass(frozen=True)
class ExchangeSecrets:
    """Exchange API credentials stored in the EXCHANGE_SECRETS JSON bundle."""

    poloniex_api_key: str
    poloniex_api_secret: str

    def __repr__(self) -> str:
        return "ExchangeSecrets(poloniex_api_key='***', poloniex_api_secret='***')"


def _parse_json_bundle(raw_value: str, secret_name: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw_value)
    except json.JSONDecodeError as exc:
        raise SecretsError(f"Secret {secret_name} does not contain valid JSON.") from exc
    if not isinstance(parsed, dict):
        raise SecretsError(f"Secret {secret_name} must decode to a JSON object.")
    return parsed


def _req_nonempty_str(bundle: dict[str, Any], secret_name: str, key: str) -> str:
    val = bundle.get(key)
    if not isinstance(val, str) or not val.strip():
        raise SecretsError(f"Secret {secret_name} is missing a non-empty string for {key!r}.")
    return val.strip()


def _req_int_set(bundle: dict[str, Any], secret_name: str, key: str) -> frozenset[int]:
    val = bundle.get(key)
    if not isinstance(val, list) or not val:
        raise SecretsError(f"Secret {secret_name} requires a non-empty integer list for {key!r}.")
    result: set[int] = set()
    for item in val:
        if isinstance(item, bool) or not isinstance(item, int):
            raise SecretsError(f"Secret {secret_name} key {key!r} must contain only integers.")
        result.add(item)
    return frozenset(result)


def load_ops_secrets(
    secret_name: str,
    env: Mapping[str, str] | None = None,
) -> OpsSecrets:
    """Load and strictly validate OPS_SECRETS JSON from environment variables."""
    source_env = os.environ if env is None else env
    raw_value = source_env.get(secret_name)
    if not raw_value or not raw_value.strip():
        raise SecretsError(f"Required operational secret {secret_name!r} is missing or empty.")

    bundle = _parse_json_bundle(raw_value, secret_name)
    return OpsSecrets(
        telegram_bot_token=_req_nonempty_str(bundle, secret_name, "telegram_bot_token"),
        telegram_webhook_secret=_req_nonempty_str(bundle, secret_name, "telegram_webhook_secret"),
        telegram_allowed_chat_ids=_req_int_set(bundle, secret_name, "telegram_allowed_chat_ids"),
        telegram_allowed_user_ids=_req_int_set(bundle, secret_name, "telegram_allowed_user_ids"),
        gemini_api_key=_req_nonempty_str(bundle, secret_name, "gemini_api_key"),
    )


@overload
def load_exchange_secrets(
    secret_name: str,
    *,
    required: Literal[True],
    env: Mapping[str, str] | None = None,
) -> ExchangeSecrets: ...


@overload
def load_exchange_secrets(
    secret_name: str,
    *,
    required: Literal[False],
    env: Mapping[str, str] | None = None,
) -> ExchangeSecrets | None: ...


@overload
def load_exchange_secrets(
    secret_name: str,
    *,
    required: bool,
    env: Mapping[str, str] | None = None,
) -> ExchangeSecrets | None: ...


def load_exchange_secrets(
    secret_name: str,
    *,
    required: bool,
    env: Mapping[str, str] | None = None,
) -> ExchangeSecrets | None:
    """Load EXCHANGE_SECRETS JSON; optional/empty in SHADOW mode when required=False."""
    source_env = os.environ if env is None else env
    raw_value = source_env.get(secret_name)
    if not raw_value or not raw_value.strip():
        if required:
            raise SecretsError(f"Required exchange secret {secret_name!r} is missing or empty.")
        return None

    bundle = _parse_json_bundle(raw_value, secret_name)
    if not bundle:
        if required:
            raise SecretsError(f"Required exchange secret {secret_name!r} is an empty JSON object.")
        return None

    return ExchangeSecrets(
        poloniex_api_key=_req_nonempty_str(bundle, secret_name, "poloniex_api_key"),
        poloniex_api_secret=_req_nonempty_str(bundle, secret_name, "poloniex_api_secret"),
    )
