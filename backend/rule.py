"""Keep or roll back a version from its held-out scores."""

from __future__ import annotations

from typing import Any

HIGHER = ("accuracy", "grade")
LOWER = ("cost_per_claim", "seconds_per_claim")
RULE = (
    "A new version is kept when it meets the objectives, "
    "at least one score improves by more than the noise "
    "and none gets worse by more than the tolerance"
)


def keep_or_roll_back(
    new: dict[str, Any],
    old: dict[str, Any],
    floors: dict[str, float],
    noise: dict[str, float],
    tolerance: dict[str, float],
) -> tuple[bool, str]:
    """Decide from the new held-out average and the current version's average."""
    if new.get("grade") is None:
        return False, "it has no grade"
    missed = [name for name in HIGHER if new[name] < floors[name]]
    better, worse = _compare(new, old, noise, tolerance)
    if missed:
        return False, f"it missed the objectives on {', '.join(missed)}"
    if worse:
        return False, f"{', '.join(worse)} got worse"
    if not better:
        return False, "no score improved by more than the noise"
    return True, f"{', '.join(better)} improved"


def _compare(
    new: dict[str, Any],
    old: dict[str, Any],
    noise: dict[str, float],
    tolerance: dict[str, float],
) -> tuple[list[str], list[str]]:
    better: list[str] = []
    worse: list[str] = []
    for name in HIGHER:
        if new[name] > old[name] + noise[name]:
            better.append(name)
        if new[name] < old[name] - tolerance[name]:
            worse.append(name)
    for name in LOWER:
        if new[name] < old[name] * (1 - noise[name]):
            better.append(name)
        if new[name] > old[name] * (1 + tolerance[name]):
            worse.append(name)
    return better, worse
