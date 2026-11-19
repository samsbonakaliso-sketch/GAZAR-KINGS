"""Print an owner-gated staged slippage verification plan without submitting orders."""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any, Mapping

from gazar.slippage_validation import build_staged_plan, render_plan_text


def _load_candidate(path: str | None) -> dict[str, Any]:
    if not path:
        return {
            "symbol": "<REQUIRED>",
            "strategy_id": "<REQUIRED>",
            "direction": "BUY",
            "volume": 0.0,
            "entry": 0.0,
            "stop_loss": 0.0,
            "take_profit": 0.0,
            "expires_at_utc": 0,
        }
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        raise ValueError("candidate JSON must contain an object")
    candidate = payload.get("candidate", payload)
    if not isinstance(candidate, Mapping):
        raise ValueError("candidate must be an object")
    return dict(candidate)


def run_slippage_validation(
    candidate: Mapping[str, Any] | None = None,
    *,
    now_utc: int | None = None,
    submissions_already_made: int = 0,
) -> dict[str, Any]:
    now = int(time.time()) if now_utc is None else int(now_utc)
    source = dict(candidate) if candidate is not None else _load_candidate(None)
    return build_staged_plan(
        source,
        now_utc=now,
        submissions_already_made=submissions_already_made,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-json", help="JSON file containing a broker-derived candidate")
    parser.add_argument(
        "--submissions-already-made",
        type=int,
        default=0,
        help="number of already authorized stage submissions",
    )
    args = parser.parse_args()
    candidate = _load_candidate(args.candidate_json)
    plan = build_staged_plan(
        candidate,
        now_utc=int(time.time()),
        submissions_already_made=args.submissions_already_made,
    )
    print(render_plan_text(plan))
    print("\nResult:")
    print(json.dumps(plan, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
