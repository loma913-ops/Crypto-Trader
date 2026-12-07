"""Explicit idempotent Firestore bootstrap script for Stage 2 SHADOW mode."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

import firebase_admin
from firebase_admin import firestore


REPO_ROOT = Path(__file__).resolve().parent.parent
FUNCTIONS_DIR = REPO_ROOT / "functions"
if str(FUNCTIONS_DIR) not in sys.path:
    sys.path.insert(0, str(FUNCTIONS_DIR))

from config import load_config  # noqa: E402
from ops.store import FirestoreStore  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Seed initial SHADOW mode runtime/portfolio/paper/position documents in Firestore."
    )
    parser.add_argument("--project", required=True, help="Target Firebase/GCP project ID.")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing documents (dangerous on active accounts).",
    )
    args = parser.parse_args()

    cfg = load_config(REPO_ROOT / "config" / "agent_config.toml")
    if not firebase_admin._apps:
        firebase_admin.initialize_app(options={"projectId": args.project})

    db_client = firestore.client()
    store = FirestoreStore(db_client)
    outcomes = store.bootstrap_initial_state(
        symbols=cfg.exchange.watchlist,
        quote_currency=cfg.exchange.quote_currency,
        initial_capital_usdt=cfg.paper.initial_capital_usdt,
        force=args.force,
    )
    print(f"Firestore bootstrap complete for project={args.project!r}:")
    for doc_path, status in outcomes.items():
        print(f"  - {doc_path}: {status}")


if __name__ == "__main__":
    main()
