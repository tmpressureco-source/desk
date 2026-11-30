"""Desk settings: STEP 10 defaults, validation, change log, ticket check."""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any

# User decisions (STEP 1–3)
FOMO_HANDLE = "TimT32258"
ANALYST_MODE = "rules"
NOTIFIER = "imessage"
MODE = "PAPER"
PAPER_START_STACK = 200.0

DEFAULTS: dict[str, Any] = {
    "scanner": {
        "min_liquidity_usd": 40_000,
        "max_top10_pct": 25,
        "max_h1_change_pct": 80,
        "poll_s": 60,
        "min_pool_age_min": 10,
        "max_wait_min": 60,
        "runner_h24_pct": 300,
    },
    "auditor": {
        "enabled": True,
        "max_dev_pct": 5,
        "max_top10_pct": 25,
        "min_lp_locked_pct": 99,
        "min_pool_age_min": 10,
        "max_bundled": 5,
        "max_delegated_accounts": 10,
        "retries": 3,
    },
    "analyst": {
        "mode": ANALYST_MODE,
        "min_alive_6h": 0.70,
        "min_organic": 0.65,
        "max_chase": 0.30,
        "min_score": 70,
        "timeout_s": 10,
        "rules": {
            "alive_volume_h1": 25_000,
            "organic_buys_h1": 150,
            "bundled_penalty": 0.5,
            "bundled_penalty_wallets": 3,
            "flush_drop_m5_pct": 5,
            "chase_h1_pct": 80,
        },
    },
    "executor": {
        "stack_pct": 8,
        "max_pool_pct": 2,
        "min_ticket_usd": 47.50,
        "below_min": "bump",  # bump | skip
        "recheck_liq_drop_pct": 20,
        "recheck_price_up_pct": 15,
        "confirm_window_min": 5,
    },
    "risk": {
        "poll_s": 15,
        "stop_pct": 6,
        "trail_start_pct": 20,
        "trail_pct": 12,
        "timeout_h": 3,
        "timeout_min_gain_pct": 5,
        "confirm_window_min": 2,
    },
    "desk": {
        "mode": MODE,
        "paper_start_stack": PAPER_START_STACK,
        "report_time": "08:00",
        "notifier": NOTIFIER,
        "rpc_url": "helius",  # redacted alias; real URL is built at runtime
        "push_rejects": False,
        "fees_ref_discount": 0.10,
        "fomo_handle": FOMO_HANDLE,
        "pages_push_s": 60,  # not 15s; see publisher
    },
}

# Sane min/max. Out of range = refuse.
BOUNDS: dict[str, tuple[float, float]] = {
    "scanner.min_liquidity_usd": (1_000, 10_000_000),
    "scanner.max_top10_pct": (1, 100),
    "scanner.max_h1_change_pct": (1, 2_000),
    "scanner.poll_s": (5, 600),
    "scanner.min_pool_age_min": (0, 1_440),
    "scanner.max_wait_min": (1, 1_440),
    "scanner.runner_h24_pct": (10, 10_000),
    "auditor.max_dev_pct": (0, 100),
    "auditor.max_top10_pct": (1, 100),
    "auditor.min_lp_locked_pct": (0, 100),
    "auditor.min_pool_age_min": (0, 1_440),
    "auditor.max_bundled": (0, 1_000),
    "auditor.max_delegated_accounts": (0, 10_000),
    "auditor.retries": (0, 10),
    "analyst.min_alive_6h": (0, 1),
    "analyst.min_organic": (0, 1),
    "analyst.max_chase": (0, 1),
    "analyst.min_score": (0, 100),
    "analyst.timeout_s": (1, 120),
    "analyst.rules.alive_volume_h1": (0, 10_000_000),
    "analyst.rules.organic_buys_h1": (0, 100_000),
    "analyst.rules.bundled_penalty": (0, 1),
    "analyst.rules.bundled_penalty_wallets": (1, 100),
    "analyst.rules.flush_drop_m5_pct": (0, 100),
    "analyst.rules.chase_h1_pct": (1, 2_000),
    "executor.stack_pct": (0.1, 50),
    "executor.max_pool_pct": (0.1, 50),
    "executor.min_ticket_usd": (1, 10_000),
    "executor.recheck_liq_drop_pct": (0, 100),
    "executor.recheck_price_up_pct": (0, 1_000),
    "executor.confirm_window_min": (1, 60),
    "risk.poll_s": (5, 600),
    "risk.stop_pct": (0.5, 50),
    "risk.trail_start_pct": (1, 1_000),
    "risk.trail_pct": (0.5, 50),
    "risk.timeout_h": (0.25, 72),
    "risk.timeout_min_gain_pct": (0, 100),
    "risk.confirm_window_min": (1, 60),
    "desk.paper_start_stack": (1, 10_000_000),
    "desk.fees_ref_discount": (0, 0.5),
    "desk.pages_push_s": (30, 3_600),
}

ALIASES = {
    "stop": "risk.stop_pct",
    "stop_pct": "risk.stop_pct",
    "trail": "risk.trail_pct",
    "trail_pct": "risk.trail_pct",
    "stack": "desk.paper_start_stack",
    "stack_pct": "executor.stack_pct",
    "below_min": "executor.below_min",
    "notifier": "desk.notifier",
    "mode": "desk.mode",
    "rpc_url": "desk.rpc_url",
    "fomo_handle": "desk.fomo_handle",
    "analyst_mode": "analyst.mode",
    "report_time": "desk.report_time",
}

ALLOWED_ENUMS = {
    "analyst.mode": ("rules", "jev"),
    "executor.below_min": ("bump", "skip"),
    "desk.mode": ("PAPER", "LIVE"),
    "desk.notifier": ("imessage", "telegram", "webpush"),
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_path(root: dict, path: str):
    cur: Any = root
    for part in path.split("."):
        cur = cur[part]
    return cur


def _set_path(root: dict, path: str, value):
    parts = path.split(".")
    cur = root
    for part in parts[:-1]:
        cur = cur[part]
    cur[parts[-1]] = value


class SettingError(ValueError):
    pass


class Config:
    def __init__(self, data: dict | None = None):
        self.data = deepcopy(DEFAULTS if data is None else data)
        self._changelog: list[dict] = []

    def resolve_key(self, name: str) -> str:
        key = ALIASES.get(name, name)
        try:
            _get_path(self.data, key)
        except (KeyError, TypeError) as e:
            raise SettingError(f"unknown setting {name!r}") from e
        return key

    def get(self, name: str):
        return _get_path(self.data, self.resolve_key(name))

    def validate(self, key: str, value: Any) -> Any:
        if key in ALLOWED_ENUMS and value not in ALLOWED_ENUMS[key]:
            allowed = " | ".join(ALLOWED_ENUMS[key])
            raise SettingError(f"{key} must be one of {allowed}")
        if key == "desk.mode" and value == "LIVE":
            # LIVE still needs a typed confirmation and a PAPER night; callers handle that.
            pass
        if key == "desk.report_time":
            if not isinstance(value, str) or len(value) != 5 or value[2] != ":":
                raise SettingError("desk.report_time must be HH:MM")
            hh, mm = value.split(":")
            if not (hh.isdigit() and mm.isdigit() and 0 <= int(hh) <= 23 and 0 <= int(mm) <= 59):
                raise SettingError("desk.report_time must be HH:MM")
            return value
        if key == "desk.rpc_url":
            from rpc import redact_rpc_setting
            return redact_rpc_setting(value)
        if key in ("desk.fomo_handle", "desk.notifier", "analyst.mode", "executor.below_min", "desk.mode"):
            return value
        if key in BOUNDS:
            lo, hi = BOUNDS[key]
            try:
                num = float(value)
            except (TypeError, ValueError) as e:
                raise SettingError(f"{key} must be a number in [{lo}, {hi}]") from e
            if num < lo or num > hi:
                raise SettingError(f"{key} out of range; allowed {lo} to {hi}")
            if isinstance(_get_path(DEFAULTS, key), bool):
                return bool(value)
            if isinstance(_get_path(DEFAULTS, key), int) and not isinstance(_get_path(DEFAULTS, key), bool):
                return int(num) if float(num).is_integer() or key.endswith("_s") or key.endswith("_min") or key.endswith("_h") or key.endswith("retries") or key.endswith("_pct") and key.startswith("analyst.min_score") else int(num) if key in (
                    "auditor.retries",
                    "analyst.min_score",
                    "analyst.timeout_s",
                    "scanner.poll_s",
                    "scanner.min_pool_age_min",
                    "scanner.max_wait_min",
                    "auditor.max_bundled",
                    "auditor.max_delegated_accounts",
                    "auditor.min_pool_age_min",
                    "risk.poll_s",
                    "risk.timeout_h",
                    "risk.confirm_window_min",
                    "executor.confirm_window_min",
                    "desk.pages_push_s",
                    "analyst.rules.organic_buys_h1",
                    "analyst.rules.bundled_penalty_wallets",
                ) else num
            # keep ints for int defaults
            default = _get_path(DEFAULTS, key)
            if isinstance(default, int) and not isinstance(default, bool):
                return int(num) if abs(num - round(num)) < 1e-9 else num
            return num
        if key.endswith("enabled") or key == "desk.push_rejects":
            return bool(value)
        return value

    def set(self, name: str, value: Any, *, log=True) -> tuple[str, Any, Any]:
        key = self.resolve_key(name)
        value = self.validate(key, value)
        old = _get_path(self.data, key)
        _set_path(self.data, key, value)
        if log and old != value:
            log_old, log_new = old, value
            if key == "desk.rpc_url":
                from rpc import redact_rpc_setting
                log_old, log_new = redact_rpc_setting(old), redact_rpc_setting(value)
            self._changelog.append(
                {"key": key, "old": log_old, "new": log_new, "ts": _now()}
            )
        return key, old, value

    def change_log(self) -> list[dict]:
        return list(self._changelog)

    def flush_changelog(self) -> list[dict]:
        items = self.change_log()
        self._changelog.clear()
        return items

    def ticket_check(self, stack: float | None = None) -> dict:
        """Run on stack / stack_pct / below_min changes and at the start of a night."""
        stack_pct = float(self.get("executor.stack_pct"))
        min_ticket = float(self.get("executor.min_ticket_usd"))
        below_min = self.get("executor.below_min")
        if stack is None:
            if self.get("desk.mode") == "PAPER":
                stack = float(self.get("desk.paper_start_stack"))
            else:
                stack = float(self.get("desk.paper_start_stack"))
        min_stack = min_ticket / (stack_pct / 100.0)
        result = {
            "stack_usd": stack,
            "stack_pct": stack_pct,
            "min_ticket_usd": min_ticket,
            "min_stack_usd": min_stack,
            "below_min": below_min,
            "effective_ticket_usd": stack * (stack_pct / 100.0),
            "effective_stack_pct": stack_pct,
            "message": None,
            "warn": False,
        }
        if stack < min_stack and below_min == "bump":
            pct = (min_ticket / stack) * 100.0
            result["effective_ticket_usd"] = min_ticket
            result["effective_stack_pct"] = pct
            result["message"] = (
                f"tickets bumped to ${min_ticket:.2f} = {pct:.2f}% of stack"
            )
        elif stack < min_stack and below_min == "skip":
            result["warn"] = True
            result["message"] = (
                f"every coin will be skipped, stack under ${min_stack:.2f}"
            )
        return result

    def public_dict(self) -> dict:
        """Settings safe to publish (no secrets). rpc_url is always the alias."""
        from rpc import redact_rpc_setting
        data = deepcopy(self.data)
        try:
            data["desk"]["rpc_url"] = redact_rpc_setting(data.get("desk", {}).get("rpc_url"))
        except Exception:
            if "desk" in data:
                data["desk"]["rpc_url"] = "helius"
        return data


def load() -> Config:
    return Config()
