"""Cloud Run functions (2nd gen) entrypoints for scheduled trading cycle and Telegram webhook."""

from __future__ import annotations

from zoneinfo import ZoneInfo

import firebase_admin
from firebase_admin import firestore
from firebase_functions import https_fn, options, scheduler_fn

from adapters.base import ExchangeAdapter
from adapters.paper import PaperAdapter
from adapters.poloniex import PoloniexSpotAdapter
from config import AgentConfig, ConfigError, load_config
from core.executor import run_trading_cycle
from llm.news_fetcher import NewsFetcher
from llm.veto_gate import LlmVetoGate
from ops.secrets import load_exchange_secrets, load_ops_secrets
from ops.store import FirestoreStore
from ops.telegram import TelegramClient, TelegramWebhookHandler


_CONFIG: AgentConfig = load_config()


def _ensure_firebase_app() -> None:
    if not firebase_admin._apps:
        firebase_admin.initialize_app()


def _build_adapter(mode: str, cfg: AgentConfig, store: FirestoreStore) -> ExchangeAdapter:
    if cfg.exchange.name.lower() != "poloniex":
        raise ConfigError(f"Unsupported exchange adapter: {cfg.exchange.name!r}")
    norm_mode = mode.upper()
    if norm_mode == "SHADOW":
        public_adapter = PoloniexSpotAdapter(cfg.exchange, allow_private_writes=False)
        return PaperAdapter(
            public_adapter=public_adapter,
            store=store,
            paper_cfg=cfg.paper,
            quote_currency=cfg.exchange.quote_currency,
        )
    if norm_mode not in {"CANARY", "LIVE"}:
        raise ValueError(f"Unsupported runtime mode: {mode!r}")

    ex_secrets = load_exchange_secrets(cfg.firebase.exchange_secret_name, required=True)
    return PoloniexSpotAdapter(
        cfg.exchange,
        api_key=ex_secrets.poloniex_api_key,
        api_secret=ex_secrets.poloniex_api_secret,
        allow_private_writes=True,
    )


@scheduler_fn.on_schedule(
    schedule=_CONFIG.firebase.schedule_cron,
    timezone=ZoneInfo(_CONFIG.firebase.schedule_timezone),
    region=_CONFIG.firebase.region,
    max_instances=_CONFIG.firebase.max_instances,
    timeout_sec=_CONFIG.firebase.cycle_timeout_seconds,
    memory=options.MemoryOption(_CONFIG.firebase.memory_mb),
    secrets=[_CONFIG.firebase.ops_secret_name, _CONFIG.firebase.exchange_secret_name],
)
def trading_cycle(event: scheduler_fn.ScheduledEvent) -> None:
    """Scheduled trading cycle entrypoint."""
    _ensure_firebase_app()
    cfg = _CONFIG
    ops_secrets = load_ops_secrets(cfg.firebase.ops_secret_name)
    db_client = firestore.client()
    store = FirestoreStore(db_client)
    runtime = store.load_runtime_config()

    adapter = _build_adapter(runtime.mode, cfg, store)
    news_fetcher = NewsFetcher(cfg.news)
    veto_gate = LlmVetoGate(cfg.llm, api_key=ops_secrets.gemini_api_key)
    tg_client = TelegramClient(cfg.telegram, bot_token=ops_secrets.telegram_bot_token)

    try:
        run_trading_cycle(
            config=cfg,
            adapter=adapter,
            store=store,
            news_fetcher=news_fetcher,
            veto_gate=veto_gate,
            notifier=lambda msg: tg_client.broadcast(ops_secrets.telegram_allowed_chat_ids, msg),
        )
    finally:
        close_adapter = getattr(adapter, "close", None)
        if callable(close_adapter):
            close_adapter()
        news_fetcher.close()
        tg_client.close()


@https_fn.on_request(
    region=_CONFIG.firebase.region,
    max_instances=_CONFIG.firebase.max_instances,
    timeout_sec=_CONFIG.firebase.webhook_timeout_seconds,
    memory=options.MemoryOption(_CONFIG.firebase.memory_mb),
    secrets=[_CONFIG.firebase.ops_secret_name, _CONFIG.firebase.exchange_secret_name],
    invoker="public",
)
def telegram_webhook(req: https_fn.Request) -> https_fn.Response:
    """Authenticated Telegram Bot HTTPS webhook entrypoint."""
    _ensure_firebase_app()
    cfg = _CONFIG
    ops_secrets = load_ops_secrets(cfg.firebase.ops_secret_name)
    db_client = firestore.client()
    store = FirestoreStore(db_client)
    tg_client = TelegramClient(cfg.telegram, bot_token=ops_secrets.telegram_bot_token)

    created_adapters: list[ExchangeAdapter] = []
    created_news_fetchers: list[NewsFetcher] = []

    def _adapter_factory(mode: str) -> ExchangeAdapter:
        ad = _build_adapter(mode, cfg, store)
        created_adapters.append(ad)
        return ad

    def _news_fetcher_factory() -> NewsFetcher:
        nf = NewsFetcher(cfg.news)
        created_news_fetchers.append(nf)
        return nf

    handler = TelegramWebhookHandler(
        config=cfg,
        ops_secrets=ops_secrets,
        store=store,
        adapter_factory=_adapter_factory,
        telegram_client=tg_client,
        news_fetcher_factory=_news_fetcher_factory,
        veto_gate_factory=lambda: LlmVetoGate(cfg.llm, api_key=ops_secrets.gemini_api_key),
    )
    try:
        status_code, body = handler.handle_request(
            method=req.method,
            headers=req.headers,
            raw_body=req.get_data(),
        )
        return https_fn.Response(body, status=status_code)
    finally:
        for ad in created_adapters:
            close_fn = getattr(ad, "close", None)
            if callable(close_fn):
                close_fn()
        for nf in created_news_fetchers:
            nf.close()
        tg_client.close()
