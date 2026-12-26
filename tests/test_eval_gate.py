from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evals.run_evals import run_evaluation  # noqa: E402


async def test_eval_harness_regression_gate_triggers_exit_1(tmp_path: Path) -> None:
    dataset = ROOT / "evals" / "golden_dataset.json"
    report = tmp_path / "offline_report.json"

    # 1. Fresh offline run passes with exit code 0.
    rc_ok = await run_evaluation(
        dataset_path=dataset,
        run_tag="test-ok",
        offline=True,
        baseline_path=None,
        output_path=report,
    )
    assert rc_ok == 0
    assert report.exists()

    # 2. Same report as baseline passes with exit code 0.
    rc_same = await run_evaluation(
        dataset_path=dataset,
        run_tag="test-same",
        offline=True,
        baseline_path=report,
        output_path=tmp_path / "same_report.json",
    )
    assert rc_same == 0

    # 3. Inflate baseline above achieved metric -> gate must fail with exit code 1.
    rows = json.loads(report.read_text(encoding="utf-8"))
    for row in rows:
        if row["category"] == "unanswerable":
            row["refusal_acc"] = 1.06
    bad_baseline = tmp_path / "bad_baseline.json"
    bad_baseline.write_text(json.dumps(rows), encoding="utf-8")

    rc_fail = await run_evaluation(
        dataset_path=dataset,
        run_tag="test-regress",
        offline=True,
        baseline_path=bad_baseline,
        output_path=tmp_path / "regress_report.json",
    )
    assert rc_fail == 1
