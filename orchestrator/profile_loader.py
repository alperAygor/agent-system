"""Load MODEL_PROFILE from config/model_profiles.yaml into environment."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import yaml

logger = logging.getLogger("profile_loader")

FACTORY_ROOT = Path(__file__).resolve().parent.parent
PROFILES_PATH = FACTORY_ROOT / "config" / "model_profiles.yaml"
_applied: str | None = None


def apply_model_profile(profile_name: str | None = None) -> str:
    global _applied
    name = profile_name or os.getenv("MODEL_PROFILE", "4090-quality")
    if _applied == name:
        return name

    if not PROFILES_PATH.exists():
        logger.warning("Model profiles file missing: %s", PROFILES_PATH)
        _applied = name
        return name

    data = yaml.safe_load(PROFILES_PATH.read_text(encoding="utf-8")) or {}
    profiles = data.get("profiles", {})
    profile = profiles.get(name)
    if not profile:
        logger.warning("Unknown MODEL_PROFILE=%s, using env defaults", name)
        _applied = name
        return name

    for key, value in profile.items():
        os.environ[key] = str(value)
    logger.info("Applied model profile: %s (%d overrides)", name, len(profile))
    _applied = name
    return name


def list_profiles() -> list[str]:
    if not PROFILES_PATH.exists():
        return []
    data = yaml.safe_load(PROFILES_PATH.read_text(encoding="utf-8")) or {}
    return list((data.get("profiles") or {}).keys())
