"""Validate static config, bundle agent_config.toml, and export production requirements.txt."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import subprocess
import sys


REQUIRED_PACKAGES = (
    "firebase-functions",
    "firebase-admin",
    "google-genai",
    "httpx",
    "defusedxml",
)


def prepare_deploy(
    *,
    repo_root: Path | None = None,
    skip_uv_export: bool = False,
) -> Path:
    """Validate config/agent_config.toml, copy into functions/, and export requirements.txt."""
    root = repo_root or Path(__file__).resolve().parent.parent
    functions_dir = root / "functions"
    if str(functions_dir) not in sys.path:
        sys.path.insert(0, str(functions_dir))

    from config import load_config  # noqa: PLC0415

    source_cfg = root / "config" / "agent_config.toml"
    cfg = load_config(source_cfg)

    bundled_cfg = functions_dir / "agent_config.toml"
    shutil.copy2(source_cfg, bundled_cfg)
    # Re-validate the bundled copy explicitly.
    load_config(bundled_cfg)

    req_path = functions_dir / "requirements.txt"
    if not skip_uv_export:
        cmd = [
            "uv",
            "export",
            "--frozen",
            "--no-dev",
            "--no-hashes",
            "--no-emit-project",
            "--output-file",
            str(req_path),
        ]
        subprocess.run(cmd, cwd=str(root), check=True)

    if not req_path.is_file():
        raise FileNotFoundError(f"Exported requirements file missing: {req_path}")
    req_text = req_path.read_text(encoding="utf-8").lower()
    missing = [pkg for pkg in REQUIRED_PACKAGES if pkg not in req_text]
    if missing:
        raise RuntimeError(f"Missing required production packages in {req_path}: {missing}")

    print(
        f"Prepared deploy bundle for strategy={cfg.strategy.active_strategy!r}, "
        f"region={cfg.firebase.region!r}: {bundled_cfg.name} + {req_path.name}"
    )
    return req_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare Firebase Functions deploy bundle.")
    parser.add_argument("--skip-uv-export", action="store_true", help="Skip uv export step.")
    args = parser.parse_args()
    prepare_deploy(skip_uv_export=args.skip_uv_export)


if __name__ == "__main__":
    main()
