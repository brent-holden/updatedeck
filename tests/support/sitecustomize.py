"""Auto-imported by Python children when tests/support is on PYTHONPATH."""

import os

if os.environ.get("UPDATEDECK_TEST_GUARD") == "1":
    try:
        import updatedeck_test_guard

        updatedeck_test_guard.install()
    except Exception as exc:  # pragma: no cover - a broken guard must be loud
        raise SystemExit(f"could not install UpdateDeck test guard: {exc}")