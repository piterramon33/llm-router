"""Load model tiers (config/models.toml) and policy settings (config/policies/)."""

from __future__ import annotations

import json
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

DEFAULT_MODELS_PATH = Path("config") / "models.toml"
DEFAULT_POLICY_DIR = Path("config") / "policies"


@dataclass(frozen=True)
class Tier:
    name: str
    model: str
    effort: str | None
    max_tokens: int


@dataclass(frozen=True)
class Profile:
    name: str
    provider: str
    tiers: dict[str, Tier]

    def describe(self) -> dict[str, Any]:
        return {"name": self.name, "provider": self.provider,
                "tiers": {name: asdict(tier) for name, tier in self.tiers.items()}}


def _tier(name: str, data: dict[str, Any]) -> Tier:
    return Tier(name=name, model=str(data["model"]), effort=data.get("effort"),
                max_tokens=int(data.get("max_tokens", 8000)))


def load_profile(name: str, path: Path = DEFAULT_MODELS_PATH) -> Profile:
    with Path(path).open("rb") as handle:
        data = tomllib.load(handle)
    profiles = data.get("profiles", {})
    if name not in profiles:
        raise ValueError(f"No profile '{name}' in {path}. Profiles: {sorted(profiles)}")
    entry = profiles[name]
    tiers = {tier: _tier(tier, values) for tier, values in entry.get("tiers", {}).items()}
    for special in ("self_check", "judge"):
        if special in entry:
            tiers[special] = _tier(special, entry[special])
    for required in ("cheap", "strong", "self_check", "judge"):
        if required not in tiers:
            raise ValueError(f"Profile '{name}' needs a '{required}' entry.")
    return Profile(name=name, provider=str(entry["provider"]), tiers=tiers)


def load_toml(path: Path) -> dict[str, Any]:
    with Path(path).open("rb") as handle:
        return tomllib.load(handle)


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
