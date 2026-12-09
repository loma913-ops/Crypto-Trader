"""Read-only Kraken Pro private API & ledger cashflow reconciliation verification CLI."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import sys


REPO_ROOT = Path(__file__).resolve().parent.parent
FUNCTIONS_DIR = REPO_ROOT / "functions"
if str(FUNCTIONS_DIR) not in sys.path:
    sys.path.insert(0, str(FUNCTIONS_DIR))

from adapters.base import split_symbol  # noqa: E402
from adapters.kraken import KrakenSpotAdapter  # noqa: E402
from config import load_config  # noqa: E402
from ops.secrets import load_exchange_secrets  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Verify read-only Kraken Pro balances, open stop-loss orders, and ledger cashflow HWM delta."
    )
    parser.add_argument("--days", type=int, default=7, help="Lookback window in days (default: 7).")
    args = parser.parse_args()
    if args.days < 1:
        parser.error("--days must be >= 1")

    cfg = load_config(REPO_ROOT / "config" / "agent_config.toml")
    ex_secrets = load_exchange_secrets(cfg.firebase.exchange_secret_name, required=True)

    with KrakenSpotAdapter(
        cfg.exchange,
        api_key=ex_secrets.kraken_api_key,
        api_secret=ex_secrets.kraken_api_secret,
        allow_private_writes=False,
    ) as adapter:
        rules = adapter.get_market_rules(cfg.exchange.watchlist)
        balances = adapter.get_balances()
        open_stops = adapter.list_open_stop_orders()

        now = datetime.now(tz=timezone.utc)
        start_ms = int((now - timedelta(days=args.days)).timestamp() * 1000)
        end_ms = int(now.timestamp() * 1000)
        activities = adapter.get_wallet_activity(start_ms, end_ms)

        quote = cfg.exchange.quote_currency.upper()
        allowed_assets = {quote, *(split_symbol(s, quote)[0] for s in cfg.exchange.watchlist)}
        net_cashflow_quote = Decimal("0")
        for act in activities:
            if act.status.upper() != "COMPLETED":
                continue
            act_asset = act.asset.upper()
            if act_asset not in allowed_assets:
                print(
                    f"  Skipping non-watchlist cashflow {act.tx_id} ({act_asset} {act.amount}) from HWM delta."
                )
                continue
            if act_asset == quote:
                val = act.amount
            else:
                pair = f"{act_asset}_{quote}"
                candles = adapter.get_candles(pair, cfg.exchange.candle_interval, 1)
                if not candles:
                    print(f"  Warning: no candle price for {pair}; skipping cashflow {act.tx_id}.")
                    continue
                val = act.amount * candles[-1].close
            if act.activity_type == "DEPOSIT":
                net_cashflow_quote += val
            elif act.activity_type == "WITHDRAWAL":
                net_cashflow_quote -= val

        print(f"Kraken Pro Read-Only Check (allow_private_writes=False, window={args.days}d):")
        print(f"  Watchlist markets: {len(rules)}")
        print(f"  Non-zero spot balances: {sum(1 for b in balances.values() if b.total > 0)}")
        for asset, bal in sorted(balances.items()):
            if bal.total > 0:
                print(f"    {asset}: avail={bal.available}, held={bal.held}")
        print(f"  Open stop-loss orders: {len(open_stops)}")
        print(f"  Ledger deposit/withdrawal entries returned: {len(activities)}")
        print(f"  Simulated HWM net external cashflow delta: {net_cashflow_quote:+.4f} {quote}")


if __name__ == "__main__":
    main()
