"""Owner-approved staged DEMO verification planning for pending-stop slippage."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import statistics
from typing import Any, Mapping


MAX_TOTAL_ORDERS = 3
MAX_VOLUME_PER_ORDER = 0.01
MAX_ORDERS_PER_STAGE = 1
MAX_APPROVAL_AGE_SECONDS = 900

STAGES: tuple[Mapping[str, Any], ...] = (
    {
        "stage": 1,
        "name": "PENDING_STOP_PLACEMENT",
        "direction": "BUY_STOP",
        "max_orders": MAX_ORDERS_PER_STAGE,
        "evidence": "Broker ticket and exact pending-stop parameters.",
    },
    {
        "stage": 2,
        "name": "FILLED_STOP_SLIPPAGE",
        "direction": "SELL_STOP",
        "max_orders": MAX_ORDERS_PER_STAGE,
        "evidence": "Broker deal price versus requested stop price.",
    },
    {
        "stage": 3,
        "name": "REPEAT_UNDER_EXPLICIT_APPROVAL",
        "direction": "BUY_STOP",
        "max_orders": MAX_ORDERS_PER_STAGE,
        "evidence": "Independent repeat of stage 1 and stage 2 with identical caps.",
    },
)

_CANDIDATE_FIELDS = (
    "symbol",
    "strategy_id",
    "direction",
    "volume",
    "entry",
    "stop_loss",
    "take_profit",
    "expires_at_utc",
)


@dataclass(frozen=True)
class StageAuthorization:
    stage: int
    approval_id: str
    approval_hash: str
    candidate_hash: str
    owner_token_hash: str
    created_at_utc: int
    expires_at_utc: int
    max_volume: float
    max_orders: int


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def candidate_from_mapping(value: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError("candidate must be a mapping")
    candidate: dict[str, Any] = {}
    for field in _CANDIDATE_FIELDS:
        if field not in value:
            raise ValueError(f"candidate.{field} is required")
        candidate[field] = value[field]
    return candidate


def normalize_candidate(value: Mapping[str, Any]) -> dict[str, Any]:
    candidate = candidate_from_mapping(value)
    candidate["symbol"] = str(candidate["symbol"]).strip().upper()
    candidate["strategy_id"] = str(candidate["strategy_id"]).strip()
    candidate["direction"] = str(candidate["direction"]).strip().upper()
    for field in ("volume", "entry", "stop_loss", "take_profit"):
        candidate[field] = float(candidate[field])
    candidate["expires_at_utc"] = int(candidate["expires_at_utc"])
    return candidate


def candidate_hash(value: Mapping[str, Any]) -> str:
    return _digest(normalize_candidate(value))


def candidate_blockers(value: Mapping[str, Any], *, now_utc: int) -> list[str]:
    try:
        candidate = normalize_candidate(value)
    except (TypeError, ValueError, OverflowError) as exc:
        return [f"CANDIDATE_INVALID:{type(exc).__name__}:{exc}"]
    blockers: list[str] = []
    if not candidate["symbol"]:
        blockers.append("SYMBOL_REQUIRED")
    if not candidate["strategy_id"]:
        blockers.append("STRATEGY_ID_REQUIRED")
    if candidate["direction"] not in {"BUY", "SELL"}:
        blockers.append("DIRECTION_MUST_BE_BUY_OR_SELL")
    for field in ("volume", "entry", "stop_loss", "take_profit"):
        number = candidate[field]
        if not math.isfinite(number) or number <= 0:
            blockers.append(f"{field.upper()}_MUST_BE_POSITIVE_AND_FINITE")
    if candidate["volume"] > MAX_VOLUME_PER_ORDER:
        blockers.append("VOLUME_EXCEEDS_SINGLE_ORDER_CAP")
    expiry_seconds = candidate["expires_at_utc"] - now_utc
    if expiry_seconds < 60 or expiry_seconds > 86_400:
        blockers.append("PENDING_ORDER_EXPIRY_OUTSIDE_LIMIT")
    if not blockers:
        if candidate["direction"] == "BUY":
            if not candidate["stop_loss"] < candidate["entry"] < candidate["take_profit"]:
                blockers.append("BUY_STOP_PRICE_ORDER_INVALID")
        elif not candidate["take_profit"] < candidate["entry"] < candidate["stop_loss"]:
            blockers.append("SELL_STOP_PRICE_ORDER_INVALID")
    return list(dict.fromkeys(blockers))


def build_staged_plan(
    value: Mapping[str, Any],
    *,
    now_utc: int,
    submissions_already_made: int = 0,
) -> dict[str, Any]:
    blockers = candidate_blockers(value, now_utc=now_utc)
    candidate = normalize_candidate(value) if not blockers else {}
    if submissions_already_made < 0 or submissions_already_made > MAX_TOTAL_ORDERS:
        blockers.append("SUBMISSION_COUNT_INVALID")
    stages = []
    for stage in STAGES:
        stages.append({
            **dict(stage),
            "status": (
                "COMPLETE"
                if submissions_already_made >= int(stage["stage"])
                else "AWAITING_OWNER_APPROVAL"
            ),
            "volume_cap": MAX_VOLUME_PER_ORDER,
            "owner_approval_required": True,
        })
    return {
        "status": "INVALID_CANDIDATE" if blockers else "AWAITING_OWNER_APPROVAL",
        "candidate": candidate,
        "candidate_hash": candidate_hash(candidate) if candidate else None,
        "stages": stages,
        "max_total_orders": MAX_TOTAL_ORDERS,
        "max_orders_per_stage": MAX_ORDERS_PER_STAGE,
        "max_volume_per_order": MAX_VOLUME_PER_ORDER,
        "orders_submitted_already": submissions_already_made,
        "orders_remaining": max(0, MAX_TOTAL_ORDERS - submissions_already_made),
        "automatic_submission_enabled": False,
        "live_execution_enabled": False,
        "orders_sent_by_planner": 0,
        "explicit_owner_approval_required": True,
        "guard_verified": False,
        "blockers": blockers,
        "created_at_utc": now_utc,
    }


def create_stage_authorization(
    value: Mapping[str, Any],
    *,
    stage: int,
    owner_approval_token: str,
    now_utc: int,
    approval_id: str,
) -> StageAuthorization:
    if stage not in {item["stage"] for item in STAGES}:
        raise ValueError("stage must identify a configured validation stage")
    if not isinstance(owner_approval_token, str) or len(owner_approval_token) < 12:
        raise ValueError("explicit owner approval token is required")
    candidate = normalize_candidate(value)
    return StageAuthorization(
        stage=int(stage),
        approval_id=str(approval_id),
        approval_hash=_digest({
            "approval_id": str(approval_id),
            "stage": int(stage),
            "candidate_hash": candidate_hash(candidate),
            "owner_token_hash": _digest(owner_approval_token),
            "created_at_utc": int(now_utc),
        }),
        candidate_hash=candidate_hash(candidate),
        owner_token_hash=_digest(owner_approval_token),
        created_at_utc=int(now_utc),
        expires_at_utc=int(now_utc) + MAX_APPROVAL_AGE_SECONDS,
        max_volume=MAX_VOLUME_PER_ORDER,
        max_orders=MAX_ORDERS_PER_STAGE,
    )


def authorization_to_mapping(authorization: StageAuthorization) -> dict[str, Any]:
    return {
        "stage": authorization.stage,
        "approval_id": authorization.approval_id,
        "approval_hash": authorization.approval_hash,
        "candidate_hash": authorization.candidate_hash,
        "owner_token_hash": authorization.owner_token_hash,
        "created_at_utc": authorization.created_at_utc,
        "expires_at_utc": authorization.expires_at_utc,
        "max_volume": authorization.max_volume,
        "max_orders": authorization.max_orders,
    }


def authorize_stage(
    value: Mapping[str, Any],
    *,
    authorization: StageAuthorization | Mapping[str, Any],
    owner_approval_token: str,
    now_utc: int,
    submissions_already_made: int,
    used_approval_ids: tuple[str, ...] = (),
) -> tuple[bool, tuple[str, ...]]:
    if isinstance(authorization, Mapping):
        try:
            authorization = StageAuthorization(
                stage=int(authorization["stage"]),
                approval_id=str(authorization["approval_id"]),
                approval_hash=str(authorization["approval_hash"]),
                candidate_hash=str(authorization["candidate_hash"]),
                owner_token_hash=str(authorization["owner_token_hash"]),
                created_at_utc=int(authorization["created_at_utc"]),
                expires_at_utc=int(authorization["expires_at_utc"]),
                max_volume=float(authorization["max_volume"]),
                max_orders=int(authorization["max_orders"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            return False, (f"APPROVAL_INVALID:{type(exc).__name__}:{exc}",)
    blockers = list(candidate_blockers(value, now_utc=now_utc))
    if submissions_already_made < 0 or submissions_already_made >= MAX_TOTAL_ORDERS:
        blockers.append("TOTAL_ORDER_CAP_REACHED")
    if authorization.stage != submissions_already_made + 1:
        blockers.append("STAGE_SEQUENCE_INVALID")
    if now_utc < authorization.created_at_utc or now_utc > authorization.expires_at_utc:
        blockers.append("OWNER_APPROVAL_EXPIRED")
    if authorization.approval_id in set(used_approval_ids):
        blockers.append("OWNER_APPROVAL_ALREADY_USED")
    if authorization.candidate_hash != candidate_hash(value):
        blockers.append("OWNER_APPROVAL_CANDIDATE_MISMATCH")
    if authorization.owner_token_hash != _digest(owner_approval_token):
        blockers.append("OWNER_APPROVAL_TOKEN_MISMATCH")
    expected_hash = _digest({
        "approval_id": authorization.approval_id,
        "stage": authorization.stage,
        "candidate_hash": authorization.candidate_hash,
        "owner_token_hash": authorization.owner_token_hash,
        "created_at_utc": authorization.created_at_utc,
    })
    if authorization.approval_hash != expected_hash:
        blockers.append("OWNER_APPROVAL_HASH_INVALID")
    if authorization.max_volume != MAX_VOLUME_PER_ORDER:
        blockers.append("OWNER_APPROVAL_VOLUME_CAP_INVALID")
    if authorization.max_orders != MAX_ORDERS_PER_STAGE:
        blockers.append("OWNER_APPROVAL_STAGE_ORDER_CAP_INVALID")
    return not blockers, tuple(dict.fromkeys(blockers))


_TRUSTED_FILL_SOURCES = frozenset({
    "MT5_BROKER_DEAL_HISTORY",
    "MT5_BROKER_POSITION",
})


def evaluate_collected_evidence(
    fills: tuple[Mapping[str, Any], ...],
    *,
    min_fills: int = 3,
    max_slippage_points: float | None = None,
) -> dict[str, Any]:
    values: list[float] = []
    blockers: list[str] = []
    rejected = 0
    for fill in fills:
        source = str(fill.get("evidence_source", ""))
        if (fill.get("broker_confirmed") is not True
                or source not in _TRUSTED_FILL_SOURCES
                or fill.get("account_is_demo") is not True):
            rejected += 1
            continue
        if fill.get("protective_levels_valid") is not True:
            blockers.append("FILL_PROTECTIVE_LEVELS_INVALID")
            continue
        try:
            slippage = float(fill["slippage_points"])
        except (KeyError, TypeError, ValueError, OverflowError):
            rejected += 1
            continue
        if (not math.isfinite(slippage) or slippage < 0
                or (max_slippage_points is not None
                    and slippage > float(max_slippage_points) + 1e-9)):
            blockers.append("FILL_SLIPPAGE_OUTSIDE_LIMIT")
            continue
        values.append(slippage)
    blockers = list(dict.fromkeys(blockers))
    if len(values) < max(1, int(min_fills)):
        blockers.append("INSUFFICIENT_FILL_EVIDENCE_FOR_GUARD_VERIFICATION")
    report: dict[str, Any] = {
        "guard_verified": False,
        "protection_verified": False,
        "valid_fills": len(values),
        "rejected_fills": rejected,
        "median_pips": None,
        "p95_pips": None,
        "live_verified": False,
        "verification_scope": "DEMO",
        "requires_extended_owner_authorized_run": True,
        "blockers": blockers,
    }
    if values:
        ordered = sorted(values)
        report["median_pips"] = statistics.median(ordered)
        report["p95_pips"] = ordered[
            min(len(ordered) - 1, int(len(ordered) * 0.95))
        ]
    if not blockers:
        report.update({
            "guard_verified": True,
            "protection_verified": True,
            "requires_extended_owner_authorized_run": False,
        })
    return report


def render_plan_text(plan: Mapping[str, Any]) -> str:
    lines = [
        "GAZAR staged pending-stop slippage verification",
        "=" * 48,
        f"Status: {plan.get('status')}",
        f"Guard verified: {plan.get('guard_verified')}",
        f"Automatic submission enabled: {plan.get('automatic_submission_enabled')}",
        f"Live execution enabled: {plan.get('live_execution_enabled')}",
        f"Orders sent by planner: {plan.get('orders_sent_by_planner')}",
        f"Maximum total orders: {plan.get('max_total_orders')}",
        f"Maximum volume per order: {plan.get('max_volume_per_order')}",
    ]
    candidate = plan.get("candidate") or {}
    if candidate:
        lines.extend([
            "Candidate:",
            f"  symbol={candidate.get('symbol')}",
            f"  direction={candidate.get('direction')}",
            f"  volume={candidate.get('volume')}",
            f"  entry={candidate.get('entry')}",
            f"  stop_loss={candidate.get('stop_loss')}",
            f"  take_profit={candidate.get('take_profit')}",
            f"  expires_at_utc={candidate.get('expires_at_utc')}",
        ])
    blockers = tuple(plan.get("blockers") or ())
    if blockers:
        lines.append("Blockers:")
        lines.extend(f"  - {item}" for item in blockers)
    lines.append("Stages:")
    for stage in plan.get("stages") or ():
        lines.append(
            f"  {stage.get('stage')}. {stage.get('name')} "
            f"({stage.get('status')}, {stage.get('direction')}, "
            f"max orders={stage.get('max_orders')})"
        )
        lines.append(f"     evidence: {stage.get('evidence')}")
    lines.append(
        "Approval: each stage requires a fresh explicit owner token; "
        "this planner never submits an order."
    )
    return "\n".join(lines)
