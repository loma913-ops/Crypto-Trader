"""Transactional Firestore persistence layer with native UTC timestamps and revision guards."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable, Sequence, TypeVar

from firebase_admin import firestore

from ops.clock import midnight_utc, utc_now


_T = TypeVar("_T")


VALID_MODES = frozenset({"SHADOW", "CANARY", "LIVE"})
VALID_HALT_TYPES = frozenset({"NONE", "FINANCIAL", "OPERATIONAL"})
VALID_CONFIRM_ACTIONS = frozenset({"NONE", "FLATTEN", "RESUME_REANCHOR"})
VALID_POSITION_STATUSES = frozenset({"OPEN", "FLAT"})
VALID_STOP_STATES = frozenset({"PENDING", "TRIGGERED", "CANCELED"})


class StoreError(RuntimeError):
    """Base error raised by FirestoreStore operations."""


class MissingStateError(StoreError):
    """Raised when required bootstrap documents (config/runtime or state/portfolio) are absent."""


class RevisionConflictError(StoreError):
    """Raised when optimistic concurrency revision checks fail."""


class LockAcquisitionError(StoreError):
    """Raised when an active non-expired execution lease lock is already held."""


def _req_utc_dt(value: Any, field_name: str) -> datetime:
    if value is None:
        raise StoreError(f"Missing required UTC timestamp field: {field_name}")
    if not isinstance(value, datetime):
        raise StoreError(f"Field {field_name} must be a native Timestamp/datetime, got {type(value).__name__}")
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _opt_utc_dt(value: Any, field_name: str) -> datetime | None:
    if value is None:
        return None
    return _req_utc_dt(value, field_name)


def _req_decimal(value: Any, field_name: str) -> Decimal:
    if value is None:
        raise StoreError(f"Missing required Decimal field: {field_name}")
    if isinstance(value, bool):
        raise StoreError(f"Field {field_name} cannot be bool")
    try:
        dec = Decimal(str(value))
    except Exception as exc:
        raise StoreError(f"Invalid Decimal for {field_name}: {value!r}") from exc
    if not dec.is_finite():
        raise StoreError(f"Field {field_name} must be finite, got {value!r}")
    return dec


def _opt_decimal(value: Any, field_name: str) -> Decimal | None:
    if value is None:
        return None
    return _req_decimal(value, field_name)


def _to_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise StoreError(f"Field {field_name} must be an integer, got {value!r}")
    return value


def _to_bool(value: Any, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise StoreError(f"Field {field_name} must be a boolean, got {value!r}")
    return value


def _to_str(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise StoreError(f"Field {field_name} must be a string, got {type(value).__name__}")
    return value


@dataclass(frozen=True)
class RuntimeConfigDoc:
    """Mutable operational controls stored in config/runtime."""

    mode: str
    paused: bool
    halted: bool
    halt_reason: str
    halt_type: str
    max_capital_override_usdt: Decimal | None
    revision: int
    updated_at: datetime | None


@dataclass(frozen=True)
class PortfolioStateDoc:
    """Live equity, cashflow-adjusted HWM, and two-step confirmation state in state/portfolio."""

    equity_usdt: Decimal
    free_usdt: Decimal
    hwm_usdt: Decimal
    daily_baseline_usdt: Decimal
    daily_baseline_at: datetime
    last_wallet_sync_at: datetime
    consecutive_errors: int
    pending_confirm_action: str
    pending_confirm_nonce: str
    pending_confirm_started_at: datetime | None
    pending_confirm_duration_seconds: int
    pending_confirm_expires_at: datetime | None
    revision: int
    updated_at: datetime | None


@dataclass(frozen=True)
class LockDoc:
    """Distributed lease lock stored in state/lock."""

    holder_id: str
    started_at: datetime | None
    duration_seconds: int
    expires_at: datetime
    revision: int
    updated_at: datetime | None


@dataclass(frozen=True)
class PositionDoc:
    """Bounded current position state stored in positions/{symbol}."""

    symbol: str
    status: str
    strategy_name: str
    qty: Decimal
    entry_price: Decimal
    entry_fee_usdt: Decimal
    entry_at: datetime | None
    smart_order_id: str
    stop_price: Decimal
    initial_stop_price: Decimal
    cooldown_until_candle_at: datetime | None
    revision: int
    updated_at: datetime | None


@dataclass(frozen=True)
class PositionEventDoc:
    """Append-only trade lifecycle event stored in positions/{symbol}/events/{event_id}."""

    event_id: str
    event_type: str
    strategy_name: str
    exit_reason: str
    qty: Decimal
    price: Decimal
    fee_usdt: Decimal
    realized_pnl_usdt: Decimal
    smart_order_id: str
    client_order_id: str
    created_at: datetime | None = None


@dataclass(frozen=True)
class CycleRecordDoc:
    """Cycle evaluation audit record stored in cycles/{cycle_id}."""

    cycle_id: str
    strategy_name: str
    candle_close_at: datetime
    equity_usdt: Decimal
    signals: list[dict[str, Any]]
    actions: list[dict[str, Any]]
    errors: list[str]
    duration_ms: int
    created_at: datetime | None = None


@dataclass(frozen=True)
class LatestCycleInfo:
    """Compact summary of the most recent trading cycle record."""

    cycle_id: str
    strategy_name: str
    created_at: datetime | None
    candle_close_at: datetime | None
    errors_count: int
    signals_count: int
    actions_count: int
    duration_ms: int


@dataclass(frozen=True)
class LlmDecisionDoc:
    """Explainability and counterfactual replay record stored in llm_decisions/{decision_id}."""

    decision_id: str
    strategy_name: str
    symbol: str
    model_id: str
    prompt_hash: str
    feed_status: str
    setup_json: str
    headlines: list[str]
    decision: str
    risk_flags: list[str]
    rationale: str
    tokens_in: int
    tokens_out: int
    latency_ms: int
    created_at: datetime | None = None


@dataclass(frozen=True)
class CashflowDoc:
    """Idempotent external deposit/withdrawal ledger stored in cashflows/{tx_id}."""

    tx_id: str
    type: str
    asset: str
    amount: Decimal
    usdt_value: Decimal
    exchange_completed_at: datetime
    processed_at: datetime | None = None


@dataclass(frozen=True)
class PaperStopOrderRecord:
    """Virtual protective STOP Smart Order persisted inside paper_state/account."""

    smart_order_id: str
    client_order_id: str
    symbol: str
    side: str
    quantity: Decimal
    stop_price: Decimal
    state: str
    created_at: datetime
    fill_price: Decimal | None = None
    fee_usdt: Decimal | None = None


@dataclass(frozen=True)
class PaperAccountDoc:
    """Virtual PaperAdapter balances and stop orders stored in paper_state/account."""

    balances: dict[str, Decimal]
    stop_orders: dict[str, PaperStopOrderRecord]
    revision: int
    updated_at: datetime | None = None


@dataclass(frozen=True)
class CycleSnapshot:
    """Batched read snapshot for a trading cycle or /status check."""

    runtime: RuntimeConfigDoc
    portfolio: PortfolioStateDoc
    positions: dict[str, PositionDoc]


@dataclass(frozen=True)
class LlmStatsSummary:
    """Compact summary of recent LLM veto decisions for Telegram /llm."""

    total_sampled: int
    veto_count: int
    approve_count: int
    recent: tuple[LlmDecisionDoc, ...] = field(default_factory=tuple)


class FirestoreStore:
    """Transactional backend-only Firestore store following AGENTS.md rules."""

    def __init__(
        self,
        db_client: Any,
        *,
        now_fn: Callable[[], datetime] = utc_now,
        server_timestamp: Any = firestore.SERVER_TIMESTAMP,
    ) -> None:
        self._db = db_client
        self._now_fn = now_fn
        self._server_timestamp = server_timestamp

    def _run_tx(self, callback: Callable[[Any], _T]) -> _T:
        tx = self._db.transaction()
        runner = firestore.transactional(callback)
        return runner(tx)

    def _runtime_ref(self) -> Any:
        return self._db.collection("config").document("runtime")

    def _portfolio_ref(self) -> Any:
        return self._db.collection("state").document("portfolio")

    def _lock_ref(self) -> Any:
        return self._db.collection("state").document("lock")

    def _position_ref(self, symbol: str) -> Any:
        return self._db.collection("positions").document(symbol)

    def _paper_ref(self) -> Any:
        return self._db.collection("paper_state").document("account")

    @staticmethod
    def _parse_runtime(data: dict[str, Any]) -> RuntimeConfigDoc:
        mode = _to_str(data.get("mode"), "config/runtime.mode").upper()
        if mode not in VALID_MODES:
            raise StoreError(f"Invalid config/runtime.mode: {mode!r}")
        halt_type = _to_str(data.get("halt_type"), "config/runtime.halt_type").upper()
        if halt_type not in VALID_HALT_TYPES:
            raise StoreError(f"Invalid config/runtime.halt_type: {halt_type!r}")
        return RuntimeConfigDoc(
            mode=mode,
            paused=_to_bool(data.get("paused"), "config/runtime.paused"),
            halted=_to_bool(data.get("halted"), "config/runtime.halted"),
            halt_reason=_to_str(data.get("halt_reason"), "config/runtime.halt_reason"),
            halt_type=halt_type,
            max_capital_override_usdt=_opt_decimal(
                data.get("max_capital_override_usdt"),
                "config/runtime.max_capital_override_usdt",
            ),
            revision=_to_int(data.get("revision"), "config/runtime.revision"),
            updated_at=_opt_utc_dt(data.get("updatedAt"), "config/runtime.updatedAt"),
        )

    @staticmethod
    def _parse_portfolio(data: dict[str, Any]) -> PortfolioStateDoc:
        action = _to_str(
            data.get("pending_confirm_action"),
            "state/portfolio.pending_confirm_action",
        ).upper()
        if action not in VALID_CONFIRM_ACTIONS:
            raise StoreError(f"Invalid pending_confirm_action: {action!r}")
        return PortfolioStateDoc(
            equity_usdt=_req_decimal(data.get("equity_usdt"), "state/portfolio.equity_usdt"),
            free_usdt=_req_decimal(data.get("free_usdt"), "state/portfolio.free_usdt"),
            hwm_usdt=_req_decimal(data.get("hwm_usdt"), "state/portfolio.hwm_usdt"),
            daily_baseline_usdt=_req_decimal(
                data.get("daily_baseline_usdt"), "state/portfolio.daily_baseline_usdt"
            ),
            daily_baseline_at=_req_utc_dt(
                data.get("daily_baseline_at"), "state/portfolio.daily_baseline_at"
            ),
            last_wallet_sync_at=_req_utc_dt(
                data.get("last_wallet_sync_at"), "state/portfolio.last_wallet_sync_at"
            ),
            consecutive_errors=_to_int(
                data.get("consecutive_errors"), "state/portfolio.consecutive_errors"
            ),
            pending_confirm_action=action,
            pending_confirm_nonce=_to_str(
                data.get("pending_confirm_nonce"), "state/portfolio.pending_confirm_nonce"
            ),
            pending_confirm_started_at=_opt_utc_dt(
                data.get("pending_confirm_started_at"),
                "state/portfolio.pending_confirm_started_at",
            ),
            pending_confirm_duration_seconds=_to_int(
                data.get("pending_confirm_duration_seconds"),
                "state/portfolio.pending_confirm_duration_seconds",
            ),
            pending_confirm_expires_at=_opt_utc_dt(
                data.get("pending_confirm_expires_at"),
                "state/portfolio.pending_confirm_expires_at",
            ),
            revision=_to_int(data.get("revision"), "state/portfolio.revision"),
            updated_at=_opt_utc_dt(data.get("updatedAt"), "state/portfolio.updatedAt"),
        )

    @staticmethod
    def _default_flat_position(symbol: str) -> PositionDoc:
        return PositionDoc(
            symbol=symbol,
            status="FLAT",
            strategy_name="",
            qty=Decimal("0"),
            entry_price=Decimal("0"),
            entry_fee_usdt=Decimal("0"),
            entry_at=None,
            smart_order_id="",
            stop_price=Decimal("0"),
            initial_stop_price=Decimal("0"),
            cooldown_until_candle_at=None,
            revision=0,
            updated_at=None,
        )

    @staticmethod
    def _parse_position(symbol: str, data: dict[str, Any]) -> PositionDoc:
        status = _to_str(data.get("status"), f"positions/{symbol}.status").upper()
        if status not in VALID_POSITION_STATUSES:
            raise StoreError(f"Invalid position status for {symbol}: {status!r}")
        return PositionDoc(
            symbol=symbol,
            status=status,
            strategy_name=_to_str(data.get("strategy_name"), f"positions/{symbol}.strategy_name"),
            qty=_req_decimal(data.get("qty"), f"positions/{symbol}.qty"),
            entry_price=_req_decimal(data.get("entry_price"), f"positions/{symbol}.entry_price"),
            entry_fee_usdt=_req_decimal(
                data.get("entry_fee_usdt"), f"positions/{symbol}.entry_fee_usdt"
            ),
            entry_at=_opt_utc_dt(data.get("entry_at"), f"positions/{symbol}.entry_at"),
            smart_order_id=_to_str(data.get("smart_order_id"), f"positions/{symbol}.smart_order_id"),
            stop_price=_req_decimal(data.get("stop_price"), f"positions/{symbol}.stop_price"),
            initial_stop_price=_req_decimal(
                data.get("initial_stop_price"), f"positions/{symbol}.initial_stop_price"
            ),
            cooldown_until_candle_at=_opt_utc_dt(
                data.get("cooldown_until_candle_at"),
                f"positions/{symbol}.cooldown_until_candle_at",
            ),
            revision=_to_int(data.get("revision"), f"positions/{symbol}.revision"),
            updated_at=_opt_utc_dt(data.get("updatedAt"), f"positions/{symbol}.updatedAt"),
        )

    @staticmethod
    def _parse_paper_account(data: dict[str, Any]) -> PaperAccountDoc:
        raw_balances = data.get("balances")
        if not isinstance(raw_balances, dict):
            raise StoreError("paper_state/account.balances must be a map")
        balances: dict[str, Decimal] = {
            str(asset): _req_decimal(amt, f"paper_state/account.balances.{asset}")
            for asset, amt in raw_balances.items()
        }
        raw_stops = data.get("stop_orders") or {}
        if not isinstance(raw_stops, dict):
            raise StoreError("paper_state/account.stop_orders must be a map")
        stops: dict[str, PaperStopOrderRecord] = {}
        for oid, item in raw_stops.items():
            if not isinstance(item, dict):
                raise StoreError(f"Invalid paper stop order entry {oid!r}")
            state = _to_str(item.get("state"), f"stop_orders.{oid}.state").upper()
            if state not in VALID_STOP_STATES:
                raise StoreError(f"Invalid paper stop order state {state!r}")
            stops[str(oid)] = PaperStopOrderRecord(
                smart_order_id=_to_str(item.get("smart_order_id"), f"stop_orders.{oid}.smart_order_id"),
                client_order_id=_to_str(item.get("client_order_id"), f"stop_orders.{oid}.client_order_id"),
                symbol=_to_str(item.get("symbol"), f"stop_orders.{oid}.symbol"),
                side=_to_str(item.get("side"), f"stop_orders.{oid}.side"),
                quantity=_req_decimal(item.get("quantity"), f"stop_orders.{oid}.quantity"),
                stop_price=_req_decimal(item.get("stop_price"), f"stop_orders.{oid}.stop_price"),
                state=state,
                created_at=_req_utc_dt(item.get("created_at"), f"stop_orders.{oid}.created_at"),
                fill_price=_opt_decimal(
                    item.get("fill_price"), f"stop_orders.{oid}.fill_price"
                ),
                fee_usdt=_opt_decimal(
                    item.get("fee_usdt"), f"stop_orders.{oid}.fee_usdt"
                ),
            )
        return PaperAccountDoc(
            balances=balances,
            stop_orders=stops,
            revision=_to_int(data.get("revision"), "paper_state/account.revision"),
            updated_at=_opt_utc_dt(data.get("updatedAt"), "paper_state/account.updatedAt"),
        )

    def load_runtime_config(self) -> RuntimeConfigDoc:
        """Read config/runtime and fail closed if missing."""
        snap = self._runtime_ref().get()
        if not snap.exists:
            raise MissingStateError(
                "Firestore document config/runtime is missing. Run scripts/bootstrap_firestore.py first."
            )
        return self._parse_runtime(snap.to_dict() or {})

    def load_runtime_and_portfolio(self) -> tuple[RuntimeConfigDoc, PortfolioStateDoc]:
        """Fetch config/runtime and state/portfolio in a single batched read."""
        snaps = list(self._db.get_all([self._runtime_ref(), self._portfolio_ref()]))
        by_path = {snap.reference.path: snap for snap in snaps}

        rt_snap = by_path.get(self._runtime_ref().path)
        pf_snap = by_path.get(self._portfolio_ref().path)
        if rt_snap is None or not rt_snap.exists:
            raise MissingStateError(
                "Firestore document config/runtime is missing. Run scripts/bootstrap_firestore.py first."
            )
        if pf_snap is None or not pf_snap.exists:
            raise MissingStateError(
                "Firestore document state/portfolio is missing. Run scripts/bootstrap_firestore.py first."
            )

        return (
            self._parse_runtime(rt_snap.to_dict() or {}),
            self._parse_portfolio(pf_snap.to_dict() or {}),
        )

    def load_cycle_snapshot(self, symbols: Sequence[str]) -> CycleSnapshot:
        """Fetch config/runtime, state/portfolio, and positions/{symbol} in a single batched read."""
        refs = [self._runtime_ref(), self._portfolio_ref()]
        refs.extend(self._position_ref(sym) for sym in symbols)
        snaps = list(self._db.get_all(refs))
        by_path = {snap.reference.path: snap for snap in snaps}

        rt_snap = by_path.get(self._runtime_ref().path)
        pf_snap = by_path.get(self._portfolio_ref().path)
        if rt_snap is None or not rt_snap.exists:
            raise MissingStateError(
                "Firestore document config/runtime is missing. Run scripts/bootstrap_firestore.py first."
            )
        if pf_snap is None or not pf_snap.exists:
            raise MissingStateError(
                "Firestore document state/portfolio is missing. Run scripts/bootstrap_firestore.py first."
            )

        runtime = self._parse_runtime(rt_snap.to_dict() or {})
        portfolio = self._parse_portfolio(pf_snap.to_dict() or {})
        positions: dict[str, PositionDoc] = {}
        for sym in symbols:
            pos_snap = by_path.get(self._position_ref(sym).path)
            if pos_snap is None or not pos_snap.exists:
                positions[sym] = self._default_flat_position(sym)
            else:
                positions[sym] = self._parse_position(sym, pos_snap.to_dict() or {})

        return CycleSnapshot(runtime=runtime, portfolio=portfolio, positions=positions)

    def acquire_lock(self, holder_id: str, duration_seconds: int) -> LockDoc:
        """Acquire the transactional distributed lease lock state/lock."""
        if not holder_id.strip():
            raise ValueError("holder_id must be non-empty")
        if duration_seconds < 1:
            raise ValueError("duration_seconds must be >= 1")

        lock_ref = self._lock_ref()

        def _tx_body(tx: Any) -> LockDoc:
            now = self._now_fn()
            snap = lock_ref.get(transaction=tx)
            current_rev = 0
            if snap.exists:
                data = snap.to_dict() or {}
                current_rev = _to_int(data.get("revision"), "state/lock.revision")
                existing_holder = _to_str(data.get("holder_id"), "state/lock.holder_id")
                expires_at = _opt_utc_dt(data.get("expiresAt"), "state/lock.expiresAt")
                if existing_holder and expires_at is not None and expires_at > now:
                    raise LockAcquisitionError(
                        f"Execution lock held by {existing_holder!r} until {expires_at.isoformat()}"
                    )

            new_rev = current_rev + 1
            expires_at = now + timedelta(seconds=duration_seconds)
            payload = {
                "holder_id": holder_id,
                "startedAt": self._server_timestamp,
                "durationSeconds": duration_seconds,
                "expiresAt": expires_at,
                "revision": new_rev,
                "updatedAt": self._server_timestamp,
            }
            tx.set(lock_ref, payload)
            return LockDoc(
                holder_id=holder_id,
                started_at=now,
                duration_seconds=duration_seconds,
                expires_at=expires_at,
                revision=new_rev,
                updated_at=now,
            )

        return self._run_tx(_tx_body)

    def release_lock(self, holder_id: str, expected_revision: int) -> None:
        """Release state/lock only if still owned by holder_id at expected_revision."""
        lock_ref = self._lock_ref()

        def _tx_body(tx: Any) -> None:
            now = self._now_fn()
            snap = lock_ref.get(transaction=tx)
            if not snap.exists:
                return
            data = snap.to_dict() or {}
            current_rev = _to_int(data.get("revision"), "state/lock.revision")
            current_holder = _to_str(data.get("holder_id"), "state/lock.holder_id")
            if current_holder != holder_id or current_rev != expected_revision:
                return
            tx.update(
                lock_ref,
                {
                    "holder_id": "",
                    "durationSeconds": 0,
                    "expiresAt": now,
                    "revision": current_rev + 1,
                    "updatedAt": self._server_timestamp,
                },
            )

        self._run_tx(_tx_body)

    def update_runtime_config(
        self,
        expected_revision: int,
        *,
        mode: str | None = None,
        paused: bool | None = None,
        halted: bool | None = None,
        halt_reason: str | None = None,
        halt_type: str | None = None,
        max_capital_override_usdt: Decimal | None = None,
        clear_max_capital_override: bool = False,
    ) -> RuntimeConfigDoc:
        """Transactionally update config/runtime enforcing optimistic revision concurrency."""
        ref = self._runtime_ref()

        def _tx_body(tx: Any) -> RuntimeConfigDoc:
            snap = ref.get(transaction=tx)
            if not snap.exists:
                raise MissingStateError("config/runtime does not exist")
            current = self._parse_runtime(snap.to_dict() or {})
            if current.revision != expected_revision:
                raise RevisionConflictError(
                    f"config/runtime revision mismatch: expected {expected_revision}, got {current.revision}"
                )

            next_mode = current.mode if mode is None else mode.upper()
            if next_mode not in VALID_MODES:
                raise StoreError(f"Invalid mode {next_mode!r}")
            next_halt_type = current.halt_type if halt_type is None else halt_type.upper()
            if next_halt_type not in VALID_HALT_TYPES:
                raise StoreError(f"Invalid halt_type {next_halt_type!r}")
            next_override = current.max_capital_override_usdt
            if clear_max_capital_override:
                next_override = None
            elif max_capital_override_usdt is not None:
                next_override = max_capital_override_usdt

            next_paused = current.paused if paused is None else paused
            next_halted = current.halted if halted is None else halted
            next_reason = current.halt_reason if halt_reason is None else halt_reason
            next_rev = current.revision + 1

            tx.update(
                ref,
                {
                    "mode": next_mode,
                    "paused": next_paused,
                    "halted": next_halted,
                    "halt_reason": next_reason,
                    "halt_type": next_halt_type,
                    "max_capital_override_usdt": str(next_override) if next_override is not None else None,
                    "revision": next_rev,
                    "updatedAt": self._server_timestamp,
                },
            )
            return RuntimeConfigDoc(
                mode=next_mode,
                paused=next_paused,
                halted=next_halted,
                halt_reason=next_reason,
                halt_type=next_halt_type,
                max_capital_override_usdt=next_override,
                revision=next_rev,
                updated_at=self._now_fn(),
            )

        return self._run_tx(_tx_body)

    def update_portfolio_state(
        self,
        expected_revision: int,
        *,
        equity_usdt: Decimal | None = None,
        free_usdt: Decimal | None = None,
        hwm_usdt: Decimal | None = None,
        daily_baseline_usdt: Decimal | None = None,
        daily_baseline_at: datetime | None = None,
        last_wallet_sync_at: datetime | None = None,
        consecutive_errors: int | None = None,
        pending_confirm_action: str | None = None,
        pending_confirm_nonce: str | None = None,
        pending_confirm_started_at: datetime | None = None,
        pending_confirm_duration_seconds: int | None = None,
        pending_confirm_expires_at: datetime | None = None,
        clear_pending_confirm: bool = False,
    ) -> PortfolioStateDoc:
        """Transactionally update state/portfolio enforcing revision concurrency."""
        ref = self._portfolio_ref()

        def _tx_body(tx: Any) -> PortfolioStateDoc:
            snap = ref.get(transaction=tx)
            if not snap.exists:
                raise MissingStateError("state/portfolio does not exist")
            current = self._parse_portfolio(snap.to_dict() or {})
            if current.revision != expected_revision:
                raise RevisionConflictError(
                    f"state/portfolio revision mismatch: expected {expected_revision}, got {current.revision}"
                )

            next_equity = current.equity_usdt if equity_usdt is None else equity_usdt
            next_free = current.free_usdt if free_usdt is None else free_usdt
            next_hwm = current.hwm_usdt if hwm_usdt is None else hwm_usdt
            next_daily = current.daily_baseline_usdt if daily_baseline_usdt is None else daily_baseline_usdt
            next_daily_at = current.daily_baseline_at if daily_baseline_at is None else daily_baseline_at
            next_sync_at = current.last_wallet_sync_at if last_wallet_sync_at is None else last_wallet_sync_at
            next_errors = current.consecutive_errors if consecutive_errors is None else consecutive_errors

            if clear_pending_confirm:
                next_action = "NONE"
                next_nonce = ""
                next_started = None
                next_dur = 0
                next_expires = None
            else:
                next_action = (
                    current.pending_confirm_action
                    if pending_confirm_action is None
                    else pending_confirm_action.upper()
                )
                if next_action not in VALID_CONFIRM_ACTIONS:
                    raise StoreError(f"Invalid pending_confirm_action: {next_action!r}")
                next_nonce = current.pending_confirm_nonce if pending_confirm_nonce is None else pending_confirm_nonce
                next_started = (
                    current.pending_confirm_started_at
                    if pending_confirm_started_at is None
                    else pending_confirm_started_at
                )
                next_dur = (
                    current.pending_confirm_duration_seconds
                    if pending_confirm_duration_seconds is None
                    else pending_confirm_duration_seconds
                )
                next_expires = (
                    current.pending_confirm_expires_at
                    if pending_confirm_expires_at is None
                    else pending_confirm_expires_at
                )

            next_rev = current.revision + 1
            tx.update(
                ref,
                {
                    "equity_usdt": str(next_equity),
                    "free_usdt": str(next_free),
                    "hwm_usdt": str(next_hwm),
                    "daily_baseline_usdt": str(next_daily),
                    "daily_baseline_at": next_daily_at,
                    "last_wallet_sync_at": next_sync_at,
                    "consecutive_errors": next_errors,
                    "pending_confirm_action": next_action,
                    "pending_confirm_nonce": next_nonce,
                    "pending_confirm_started_at": next_started,
                    "pending_confirm_duration_seconds": next_dur,
                    "pending_confirm_expires_at": next_expires,
                    "revision": next_rev,
                    "updatedAt": self._server_timestamp,
                },
            )
            return PortfolioStateDoc(
                equity_usdt=next_equity,
                free_usdt=next_free,
                hwm_usdt=next_hwm,
                daily_baseline_usdt=next_daily,
                daily_baseline_at=next_daily_at,
                last_wallet_sync_at=next_sync_at,
                consecutive_errors=next_errors,
                pending_confirm_action=next_action,
                pending_confirm_nonce=next_nonce,
                pending_confirm_started_at=next_started,
                pending_confirm_duration_seconds=next_dur,
                pending_confirm_expires_at=next_expires,
                revision=next_rev,
                updated_at=self._now_fn(),
            )

        return self._run_tx(_tx_body)

    def upsert_position_and_event(
        self,
        symbol: str,
        expected_revision: int,
        *,
        status: str,
        strategy_name: str,
        qty: Decimal,
        entry_price: Decimal,
        entry_fee_usdt: Decimal,
        entry_at: datetime | None,
        smart_order_id: str,
        stop_price: Decimal,
        initial_stop_price: Decimal,
        cooldown_until_candle_at: datetime | None,
        event: PositionEventDoc,
    ) -> PositionDoc:
        """Atomically update positions/{symbol} and append positions/{symbol}/events/{event_id}."""
        norm_status = status.upper()
        if norm_status not in VALID_POSITION_STATUSES:
            raise StoreError(f"Invalid position status {status!r}")

        pos_ref = self._position_ref(symbol)
        event_ref = pos_ref.collection("events").document(event.event_id)

        def _tx_body(tx: Any) -> PositionDoc:
            snap = pos_ref.get(transaction=tx)
            current_rev = 0
            if snap.exists:
                current = self._parse_position(symbol, snap.to_dict() or {})
                current_rev = current.revision
            if current_rev != expected_revision:
                raise RevisionConflictError(
                    f"positions/{symbol} revision mismatch: expected {expected_revision}, got {current_rev}"
                )

            next_rev = current_rev + 1
            pos_payload = {
                "symbol": symbol,
                "status": norm_status,
                "strategy_name": strategy_name,
                "qty": str(qty),
                "entry_price": str(entry_price),
                "entry_fee_usdt": str(entry_fee_usdt),
                "entry_at": entry_at,
                "smart_order_id": smart_order_id,
                "stop_price": str(stop_price),
                "initial_stop_price": str(initial_stop_price),
                "cooldown_until_candle_at": cooldown_until_candle_at,
                "revision": next_rev,
                "updatedAt": self._server_timestamp,
            }
            event_payload = {
                "event_type": event.event_type,
                "strategy_name": event.strategy_name,
                "exit_reason": event.exit_reason,
                "qty": str(event.qty),
                "price": str(event.price),
                "fee_usdt": str(event.fee_usdt),
                "realized_pnl_usdt": str(event.realized_pnl_usdt),
                "smart_order_id": event.smart_order_id,
                "client_order_id": event.client_order_id,
                "createdAt": self._server_timestamp,
            }
            tx.set(pos_ref, pos_payload)
            tx.set(event_ref, event_payload)
            return PositionDoc(
                symbol=symbol,
                status=norm_status,
                strategy_name=strategy_name,
                qty=qty,
                entry_price=entry_price,
                entry_fee_usdt=entry_fee_usdt,
                entry_at=entry_at,
                smart_order_id=smart_order_id,
                stop_price=stop_price,
                initial_stop_price=initial_stop_price,
                cooldown_until_candle_at=cooldown_until_candle_at,
                revision=next_rev,
                updated_at=self._now_fn(),
            )

        return self._run_tx(_tx_body)

    def append_position_event(self, symbol: str, event: PositionEventDoc) -> None:
        """Append an isolated audit event (e.g., PARTIAL_FILL_DUST) without opening a position."""
        event_ref = self._position_ref(symbol).collection("events").document(event.event_id)
        event_ref.set(
            {
                "event_type": event.event_type,
                "strategy_name": event.strategy_name,
                "exit_reason": event.exit_reason,
                "qty": str(event.qty),
                "price": str(event.price),
                "fee_usdt": str(event.fee_usdt),
                "realized_pnl_usdt": str(event.realized_pnl_usdt),
                "smart_order_id": event.smart_order_id,
                "client_order_id": event.client_order_id,
                "createdAt": self._server_timestamp,
            }
        )

    def record_cashflow_if_new(self, cashflow: CashflowDoc) -> bool:
        """Idempotently record cashflows/{tx_id}. Returns True only when newly inserted."""
        cf_ref = self._db.collection("cashflows").document(cashflow.tx_id)

        def _tx_body(tx: Any) -> bool:
            snap = cf_ref.get(transaction=tx)
            if snap.exists:
                return False
            tx.set(
                cf_ref,
                {
                    "type": cashflow.type,
                    "asset": cashflow.asset,
                    "amount": str(cashflow.amount),
                    "usdt_value": str(cashflow.usdt_value),
                    "exchange_completed_at": cashflow.exchange_completed_at,
                    "processedAt": self._server_timestamp,
                },
            )
            return True

        return bool(self._run_tx(_tx_body))

    def save_cycle(self, record: CycleRecordDoc) -> None:
        """Persist an immutable cycle audit record in cycles/{cycle_id}."""
        self._db.collection("cycles").document(record.cycle_id).set(
            {
                "strategy_name": record.strategy_name,
                "candle_close_at": record.candle_close_at,
                "equity_usdt": str(record.equity_usdt),
                "signals": record.signals,
                "actions": record.actions,
                "errors": record.errors,
                "duration_ms": record.duration_ms,
                "createdAt": self._server_timestamp,
            }
        )

    def save_llm_decision(self, record: LlmDecisionDoc) -> None:
        """Persist an immutable LLM veto gate record in llm_decisions/{decision_id}."""
        self._db.collection("llm_decisions").document(record.decision_id).set(
            {
                "strategy_name": record.strategy_name,
                "symbol": record.symbol,
                "model_id": record.model_id,
                "prompt_hash": record.prompt_hash,
                "feed_status": record.feed_status,
                "setup_json": record.setup_json,
                "headlines": record.headlines,
                "decision": record.decision,
                "risk_flags": record.risk_flags,
                "rationale": record.rationale,
                "tokens_in": record.tokens_in,
                "tokens_out": record.tokens_out,
                "latency_ms": record.latency_ms,
                "createdAt": self._server_timestamp,
            }
        )

    def get_llm_decision_stats(
        self,
        *,
        recent_limit: int,
        sample_limit: int,
    ) -> LlmStatsSummary:
        """Fetch bounded recent LLM decisions and compute veto/approve counts in one query."""
        if recent_limit < 1:
            raise ValueError(f"recent_limit must be >= 1, got {recent_limit}")
        if sample_limit < 1:
            raise ValueError(f"sample_limit must be >= 1, got {sample_limit}")
        limit = max(recent_limit, sample_limit)
        query = (
            self._db.collection("llm_decisions")
            .order_by("createdAt", direction=firestore.Query.DESCENDING)
            .limit(limit)
        )
        docs: list[LlmDecisionDoc] = []
        veto_count = 0
        approve_count = 0
        for snap in query.stream():
            data = snap.to_dict() or {}
            decision = _to_str(data.get("decision"), "llm_decisions.decision").upper()
            if decision == "VETO":
                veto_count += 1
            elif decision == "APPROVE":
                approve_count += 1
            raw_headlines = data.get("headlines")
            if raw_headlines is None:
                raw_headlines = []
            elif not isinstance(raw_headlines, list):
                raise StoreError("llm_decisions.headlines must be a list")
            raw_flags = data.get("risk_flags")
            if raw_flags is None:
                raw_flags = []
            elif not isinstance(raw_flags, list):
                raise StoreError("llm_decisions.risk_flags must be a list")
            docs.append(
                LlmDecisionDoc(
                    decision_id=snap.id,
                    strategy_name=_to_str(data.get("strategy_name"), "llm_decisions.strategy_name"),
                    symbol=_to_str(data.get("symbol"), "llm_decisions.symbol"),
                    model_id=_to_str(data.get("model_id"), "llm_decisions.model_id"),
                    prompt_hash=_to_str(data.get("prompt_hash"), "llm_decisions.prompt_hash"),
                    feed_status=_to_str(data.get("feed_status"), "llm_decisions.feed_status"),
                    setup_json=_to_str(data.get("setup_json"), "llm_decisions.setup_json"),
                    headlines=list(raw_headlines),
                    decision=decision,
                    risk_flags=list(raw_flags),
                    rationale=_to_str(data.get("rationale"), "llm_decisions.rationale"),
                    tokens_in=_to_int(data.get("tokens_in"), "llm_decisions.tokens_in"),
                    tokens_out=_to_int(data.get("tokens_out"), "llm_decisions.tokens_out"),
                    latency_ms=_to_int(data.get("latency_ms"), "llm_decisions.latency_ms"),
                    created_at=_opt_utc_dt(data.get("createdAt"), "llm_decisions.createdAt"),
                )
            )
        return LlmStatsSummary(
            total_sampled=len(docs),
            veto_count=veto_count,
            approve_count=approve_count,
            recent=tuple(docs[:recent_limit]),
        )

    def load_latest_cycle(self) -> LatestCycleInfo | None:
        """Read the single most recent cycle audit record from cycles/ (1 read, 0 writes)."""
        query = (
            self._db.collection("cycles")
            .order_by("createdAt", direction=firestore.Query.DESCENDING)
            .limit(1)
        )
        for snap in query.stream():
            data = snap.to_dict() or {}
            return LatestCycleInfo(
                cycle_id=snap.id,
                strategy_name=_to_str(data.get("strategy_name"), "cycles.strategy_name"),
                created_at=_opt_utc_dt(data.get("createdAt"), "cycles.createdAt"),
                candle_close_at=_opt_utc_dt(data.get("candle_close_at"), "cycles.candle_close_at"),
                errors_count=len(data.get("errors") or []),
                signals_count=len(data.get("signals") or []),
                actions_count=len(data.get("actions") or []),
                duration_ms=_to_int(data.get("duration_ms"), "cycles.duration_ms"),
            )
        return None

    def load_paper_account(self) -> PaperAccountDoc:
        """Read paper_state/account and fail closed if missing."""
        snap = self._paper_ref().get()
        if not snap.exists:
            raise MissingStateError(
                "Firestore document paper_state/account is missing. Run scripts/bootstrap_firestore.py first."
            )
        return self._parse_paper_account(snap.to_dict() or {})

    def mutate_paper_account(
        self,
        mutator: Callable[[PaperAccountDoc], tuple[dict[str, Decimal], dict[str, PaperStopOrderRecord], _T]],
    ) -> tuple[PaperAccountDoc, _T]:
        """Transactionally read, transform, and save paper_state/account with revision check."""
        ref = self._paper_ref()

        def _tx_body(tx: Any) -> tuple[PaperAccountDoc, _T]:
            snap = ref.get(transaction=tx)
            if not snap.exists:
                raise MissingStateError(
                    "Firestore document paper_state/account is missing. Run scripts/bootstrap_firestore.py first."
                )
            current = self._parse_paper_account(snap.to_dict() or {})
            new_balances, new_stops, result = mutator(current)
            next_rev = current.revision + 1
            serialized_stops = {
                oid: {
                    "smart_order_id": rec.smart_order_id,
                    "client_order_id": rec.client_order_id,
                    "symbol": rec.symbol,
                    "side": rec.side,
                    "quantity": str(rec.quantity),
                    "stop_price": str(rec.stop_price),
                    "state": rec.state,
                    "created_at": rec.created_at,
                    "fill_price": str(rec.fill_price) if rec.fill_price is not None else None,
                    "fee_usdt": str(rec.fee_usdt) if rec.fee_usdt is not None else None,
                }
                for oid, rec in new_stops.items()
            }
            tx.update(
                ref,
                {
                    "balances": {k: str(v) for k, v in new_balances.items()},
                    "stop_orders": serialized_stops,
                    "revision": next_rev,
                    "updatedAt": self._server_timestamp,
                },
            )
            updated_doc = PaperAccountDoc(
                balances=dict(new_balances),
                stop_orders=dict(new_stops),
                revision=next_rev,
                updated_at=self._now_fn(),
            )
            return updated_doc, result

        return self._run_tx(_tx_body)

    def bootstrap_initial_state(
        self,
        *,
        symbols: Sequence[str],
        quote_currency: str,
        initial_capital_usdt: Decimal,
        force: bool = False,
    ) -> dict[str, str]:
        """Explicit idempotent CLI bootstrap for SHADOW mode and initial portfolio state."""
        now = self._now_fn()
        day_start_utc = midnight_utc(now)
        outcomes: dict[str, str] = {}

        def _seed_doc(ref: Any, label: str, payload: dict[str, Any]) -> None:
            snap = ref.get()
            if snap.exists and not force:
                outcomes[label] = "skipped (already exists)"
                return
            ref.set(payload)
            outcomes[label] = "overwritten" if snap.exists else "created"

        _seed_doc(
            self._runtime_ref(),
            "config/runtime",
            {
                "mode": "SHADOW",
                "paused": False,
                "halted": False,
                "halt_reason": "",
                "halt_type": "NONE",
                "max_capital_override_usdt": None,
                "revision": 1,
                "updatedAt": self._server_timestamp,
            },
        )
        _seed_doc(
            self._portfolio_ref(),
            "state/portfolio",
            {
                "equity_usdt": str(initial_capital_usdt),
                "free_usdt": str(initial_capital_usdt),
                "hwm_usdt": str(initial_capital_usdt),
                "daily_baseline_usdt": str(initial_capital_usdt),
                "daily_baseline_at": day_start_utc,
                "last_wallet_sync_at": now,
                "consecutive_errors": 0,
                "pending_confirm_action": "NONE",
                "pending_confirm_nonce": "",
                "pending_confirm_started_at": None,
                "pending_confirm_duration_seconds": 0,
                "pending_confirm_expires_at": None,
                "revision": 1,
                "updatedAt": self._server_timestamp,
            },
        )
        _seed_doc(
            self._paper_ref(),
            "paper_state/account",
            {
                "balances": {quote_currency: str(initial_capital_usdt)},
                "stop_orders": {},
                "revision": 1,
                "updatedAt": self._server_timestamp,
            },
        )
        for sym in symbols:
            _seed_doc(
                self._position_ref(sym),
                f"positions/{sym}",
                {
                    "symbol": sym,
                    "status": "FLAT",
                    "strategy_name": "",
                    "qty": "0",
                    "entry_price": "0",
                    "entry_fee_usdt": "0",
                    "entry_at": None,
                    "smart_order_id": "",
                    "stop_price": "0",
                    "initial_stop_price": "0",
                    "cooldown_until_candle_at": None,
                    "revision": 1,
                    "updatedAt": self._server_timestamp,
                },
            )
        return outcomes
