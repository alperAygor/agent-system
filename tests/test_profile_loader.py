"""Model profile loader tests."""

import os
import sys
from pathlib import Path

ORCH = Path(__file__).resolve().parent.parent / "orchestrator"
sys.path.insert(0, str(ORCH))


def test_apply_model_profile_fast(monkeypatch):
    monkeypatch.setenv("MODEL_PROFILE", "4090-fast")
    import profile_loader
    profile_loader._applied = None

    name = profile_loader.apply_model_profile()
    assert name == "4090-fast"
    assert os.environ.get("CRITIC_ENABLED") == "false"


def test_list_profiles():
    import profile_loader
    profiles = profile_loader.list_profiles()
    assert "4090-quality" in profiles
    assert "a100-full" in profiles
