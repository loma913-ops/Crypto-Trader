"""Tests for Firebase deployment packaging and Cloud Run functions/ import root parity."""

from pathlib import Path
import subprocess
import sys

from scripts.prepare_deploy import prepare_deploy


def test_prepare_deploy_bundles_config_and_requirements(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    req_path = prepare_deploy(repo_root=repo_root, skip_uv_export=True)
    assert req_path.is_file()
    bundled = repo_root / "functions" / "agent_config.toml"
    assert bundled.is_file()
    assert bundled.read_text(encoding="utf-8") == (repo_root / "config" / "agent_config.toml").read_text(
        encoding="utf-8"
    )


def test_cloud_run_root_imports_main_cleanly() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    functions_dir = repo_root / "functions"
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import main; assert hasattr(main, 'trading_cycle') and hasattr(main, 'telegram_webhook')",
        ],
        cwd=str(functions_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Cloud Run import check failed: {proc.stderr}"
