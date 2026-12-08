"""Unit tests for FirestoreStore transactions, native UTC timestamps, revision guards, and locks."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import pytest

from ops.store import (
    CashflowDoc,
    CycleRecordDoc,
    FirestoreStore,
    LlmDecisionDoc,
    LockAcquisitionError,
    MissingStateError,
    PositionEventDoc,
    RevisionConflictError,
    StoreError,
)
from tests.fakes import FakeFirestoreClient


def test_store_fails_closed_when_unbootstrapped() -> None:
    db = FakeFirestoreClient()
    store = FirestoreStore(db)
    with pytest.raises(MissingStateError, match="bootstrap_firestore.py"):
        store.load_cycle_snapshot(("BTC_USDT",))


def test_store_locks_revisions_cashflows_and_events() -> None:
    clock = [datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)]
    db = FakeFirestoreClient(clock_fn=lambda: clock[0])
    store = FirestoreStore(db, now_fn=lambda: clock[0])

    store.bootstrap_initial_state(
        symbols=("BTC_USDT", "ETH_USDT"),
        quote_currency="USDT",
        initial_capital_usdt=Decimal("400.00"),
    )

    snap = store.load_cycle_snapshot(("BTC_USDT", "ETH_USDT"))
    assert snap.runtime.mode == "SHADOW"
    assert snap.portfolio.equity_usdt == Decimal("400.00")
    assert isinstance(snap.portfolio.daily_baseline_at, datetime)

    rt_only, pf_only = store.load_runtime_and_portfolio()
    assert rt_only == snap.runtime
    assert pf_only == snap.portfolio

    # Lease lock acquisition + contention + expiry takeover.
    lock1 = store.acquire_lock("holder_a", 300)
    with pytest.raises(LockAcquisitionError):
        store.acquire_lock("holder_b", 300)

    clock[0] = clock[0] + timedelta(seconds=301)
    lock2 = store.acquire_lock("holder_b", 300)
    assert lock2.holder_id == "holder_b"
    store.release_lock("holder_b", lock2.revision)

    # Optimistic concurrency revision check.
    updated_rt = store.update_runtime_config(snap.runtime.revision, paused=True)
    assert updated_rt.revision == 2
    with pytest.raises(RevisionConflictError):
        store.update_runtime_config(1, paused=False)

    # Position + append-only event separation.
    pos_btc = snap.positions["BTC_USDT"]
    new_pos = store.upsert_position_and_event(
        "BTC_USDT",
        pos_btc.revision,
        status="OPEN",
        strategy_name="supertrend_rsi",
        qty=Decimal("0.001"),
        entry_price=Decimal("100000"),
        entry_fee_usdt=Decimal("0.2"),
        entry_at=clock[0],
        smart_order_id="stp_1",
        stop_price=Decimal("94000"),
        initial_stop_price=Decimal("94000"),
        cooldown_until_candle_at=None,
        event=PositionEventDoc(
            event_id="ev_1",
            event_type="ENTRY_OPENED",
            strategy_name="supertrend_rsi",
            exit_reason="",
            qty=Decimal("0.001"),
            price=Decimal("100000"),
            fee_usdt=Decimal("0.2"),
            realized_pnl_usdt=Decimal("0"),
            smart_order_id="stp_1",
            client_order_id="cid_1",
        ),
    )
    assert new_pos.status == "OPEN"
    assert "positions/BTC_USDT/events/ev_1" in db._docs

    # Idempotent cashflow deduplication.
    cf = CashflowDoc("tx_1", "DEPOSIT", "USDT", Decimal("50"), Decimal("50"), clock[0])
    assert store.record_cashflow_if_new(cf) is True
    assert store.record_cashflow_if_new(cf) is False

    # LLM stats summary query.
    store.save_llm_decision(
        LlmDecisionDoc(
            decision_id="d1",
            strategy_name="supertrend_rsi",
            symbol="BTC_USDT",
            model_id="gemini-3.8-flash",
            prompt_hash="h1",
            feed_status="ok=4,failed=0",
            setup_json="{}",
            headlines=[],
            decision="VETO",
            risk_flags=["EXPLOIT_HACK"],
            rationale="Hack reported.",
            tokens_in=100,
            tokens_out=20,
            latency_ms=250,
        )
    )
    stats = store.get_llm_decision_stats(recent_limit=3, sample_limit=50)
    assert stats.total_sampled == 1
    assert stats.veto_count == 1

    # Read-only latest cycle query (None when empty, newest after saving two).
    assert store.load_latest_cycle() is None
    store.save_cycle(
        CycleRecordDoc(
            cycle_id="cyc_1",
            strategy_name="supertrend_rsi",
            candle_close_at=clock[0],
            equity_usdt=Decimal("400.00"),
            signals=[],
            actions=[],
            errors=["minor warn"],
            duration_ms=150,
        )
    )
    clock[0] = clock[0] + timedelta(hours=1)
    store.save_cycle(
        CycleRecordDoc(
            cycle_id="cyc_2",
            strategy_name="supertrend_rsi",
            candle_close_at=clock[0],
            equity_usdt=Decimal("405.00"),
            signals=[{"type": "ENTRY"}],
            actions=[{"action": "ENTRY_OPENED"}],
            errors=[],
            duration_ms=220,
        )
    )
    latest = store.load_latest_cycle()
    assert latest is not None
    assert latest.cycle_id == "cyc_2"
    assert latest.strategy_name == "supertrend_rsi"
    assert latest.errors_count == 0
    assert latest.signals_count == 1
    assert latest.actions_count == 1
    assert latest.duration_ms == 220


def test_store_rejects_corrupted_documents_missing_required_fields() -> None:
    db = FakeFirestoreClient()
    store = FirestoreStore(db)
    db.collection("config").document("runtime").set(
        {"mode": "SHADOW", "paused": False, "halted": False, "revision": 1}
    )
    with pytest.raises(StoreError, match="halt_type"):
        store.load_runtime_config()

    db.collection("config").document("runtime").set(
        {
            "mode": "SHADOW",
            "paused": False,
            "halted": False,
            "halt_type": "NONE",
            "halt_reason": "",
            "revision": 1,
        }
    )
    db.collection("state").document("portfolio").set(
        {
            "equity_usdt": "400",
            "free_usdt": "400",
            "hwm_usdt": "400",
            "daily_baseline_usdt": "400",
            "daily_baseline_at": datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc),
            "last_wallet_sync_at": datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc),
            "consecutive_errors": 0,
            "revision": 1,
        }
    )
    with pytest.raises(StoreError, match="pending_confirm_action"):
        store.load_runtime_and_portfolio()

    db.collection("positions").document("BTC_USDT").set({"status": "FLAT", "revision": 1})
    db.collection("state").document("portfolio").set(
        {
            "equity_usdt": "400",
            "free_usdt": "400",
            "hwm_usdt": "400",
            "daily_baseline_usdt": "400",
            "daily_baseline_at": datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc),
            "last_wallet_sync_at": datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc),
            "consecutive_errors": 0,
            "pending_confirm_action": "NONE",
            "pending_confirm_nonce": "",
            "pending_confirm_duration_seconds": 0,
            "revision": 1,
        }
    )
    with pytest.raises(StoreError, match="strategy_name"):
        store.load_cycle_snapshot(("BTC_USDT",))
