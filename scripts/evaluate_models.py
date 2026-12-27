"""Run the 120 questions in data/tasks.json through the API and the Celery workers.

    EVAL_API_URL=... EVAL_API_KEY=... python scripts/evaluate_models.py \
        --models deepseek-flash deepseek-v4-pro --out results/reference.json

Every answer is graded twice: by a pattern and by the LLM judge. With --blind the judge
does not get the reference answer. The script reads the item details from the database.
"""

import argparse
import asyncio
import json
import os
import statistics
import time
from pathlib import Path
from typing import Any

import httpx
from app.artifacts import get_artifact
from app.db import SessionFactory
from app.models import Grade, ModelEndpoint, ReviewItem, RunItem
from sqlalchemy import select

ROOT = Path(__file__).resolve().parent.parent
RUBRIC = [{"name": "correct", "description": "The final answer is right.", "weight": 1}]


async def post(client: httpx.AsyncClient, path: str, body: dict[str, Any]) -> dict[str, Any]:
    response = await client.post(path, json=body)
    response.raise_for_status()
    return response.json()


async def read_items(run_id: str, task_ids: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    async with SessionFactory() as session:
        rows = (
            await session.execute(
                select(RunItem, ModelEndpoint.model_id)
                .join(ModelEndpoint, ModelEndpoint.id == RunItem.model_endpoint_id)
                .where(RunItem.eval_run_id == run_id)
            )
        ).all()
        ids = [item.id for item, _ in rows]
        grades: dict[Any, dict[str, Grade]] = {}
        for grade in (
            await session.execute(select(Grade).where(Grade.run_item_id.in_(ids)))
        ).scalars():
            grades.setdefault(grade.run_item_id, {})[grade.grader.value] = grade
        reviews = {
            review.run_item_id: review.reason.value
            for review in (
                await session.execute(select(ReviewItem).where(ReviewItem.run_item_id.in_(ids)))
            ).scalars()
        }
    items = []
    for item, model in rows:
        task = task_ids[str(item.task_id)]
        artifact = await get_artifact(item.id) or {}
        pattern = grades.get(item.id, {}).get("deterministic")
        judge = grades.get(item.id, {}).get("llm_judge")
        items.append(
            {
                "task": task["id"],
                "source": task["source"],
                "capability": task["capability"],
                "model": model,
                "status": item.status.value,
                "attempts": item.attempt_count,
                "error": item.error,
                "output": (artifact.get("raw_response") or {}).get("text"),
                "expected": task["expected_output"],
                "pattern_score": float(pattern.score) if pattern and pattern.score else 0.0,
                "judge_score": float(judge.score) if judge and judge.score is not None else None,
                "judge_rationale": judge.rationale if judge else None,
                "review_reason": reviews.get(item.id),
                "latency_ms": item.latency_ms,
                "prompt_tokens": item.prompt_tokens,
                "completion_tokens": item.completion_tokens,
                "cost_usd": float(item.cost_usd or 0),
            }
        )
    return sorted(items, key=lambda row: (row["model"], row["task"]))


def summarize(items: list[dict[str, Any]]) -> dict[str, Any]:
    out = {}
    for model in sorted({row["model"] for row in items}):
        rows = [row for row in items if row["model"] == model]
        done = [row for row in rows if row["status"] == "succeeded"]
        judged = [row for row in done if row["judge_score"] is not None]
        latencies = sorted(row["latency_ms"] for row in done)
        out[model] = {
            "items": len(rows),
            "succeeded": len(done),
            "dead_lettered": sum(row["status"] == "dead_lettered" for row in rows),
            "failed": sum(row["status"] == "failed" for row in rows),
            "extra_attempts": sum(max(row["attempts"] - 1, 0) for row in rows),
            "right_by_pattern": {
                source: [
                    sum(row["pattern_score"] == 1 for row in done if row["source"] == source),
                    sum(row["source"] == source for row in done),
                ]
                for source in sorted({row["source"] for row in rows})
            },
            "judge_and_pattern_agree": sum(
                (row["judge_score"] >= 0.5) == (row["pattern_score"] == 1) for row in judged
            ),
            "judge_passes_wrong_answer": sum(
                row["judge_score"] >= 0.5 and row["pattern_score"] == 0 for row in judged
            ),
            "judge_rejects_right_answer": sum(
                row["judge_score"] < 0.5 and row["pattern_score"] == 1 for row in judged
            ),
            "judge_gave_no_score": len(done) - len(judged),
            "sent_to_review": sum(row["review_reason"] is not None for row in rows),
            "p50_latency_ms": statistics.median(latencies) if latencies else None,
            "p95_latency_ms": latencies[round(0.95 * (len(latencies) - 1))] if latencies else None,
            "usd_per_1000_answers": round(
                sum(row["cost_usd"] for row in done) / max(len(done), 1) * 1000, 3
            ),
        }
    return out


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--models", nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--blind", action="store_true")
    parser.add_argument("--no-judge", action="store_true")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--replay", action="store_true", help="wait, then replay the dead letters")
    args = parser.parse_args()

    tasks = json.loads((ROOT / "data" / "tasks.json").read_text())[: args.limit]
    headers = {"X-API-Key": os.environ["EVAL_API_KEY"]}
    base_url = os.environ.get("EVAL_API_URL", "http://localhost:8002")
    async with httpx.AsyncClient(base_url=base_url, timeout=60, headers=headers) as client:
        task_set = await post(client, "/v1/task-sets", {"name": f"public-{time.time():.0f}"})
        task_ids = {}
        for task in tasks:
            config: dict[str, Any] = {"pattern": task["pattern"]}
            if not args.no_judge:
                config["rubric"] = RUBRIC
            body = {
                "prompt": task["prompt"],
                "capability": task["capability"],
                "expected_output": None if args.blind else task["expected_output"],
                "grader_type": "regex",
                "grader_config": config,
            }
            created = await post(client, f"/v1/task-sets/{task_set['id']}/tasks", body)
            task_ids[created["id"]] = task
        endpoints = [
            await post(
                client,
                "/v1/models",
                {"name": m, "provider": "openai", "model_id": m, "model_version": "current"},
            )
            for m in args.models
        ]

        async def wait(run_id: str) -> dict[str, Any]:
            while True:
                await asyncio.sleep(1)
                run = (await client.get(f"/v1/eval-runs/{run_id}")).json()
                left = sum(m["counts"]["queued"] + m["counts"]["running"] for m in run["models"])
                if run["status"] not in ("pending", "running") and not left:
                    return run

        start = time.perf_counter()
        body = {"task_set_id": task_set["id"], "model_endpoint_ids": [e["id"] for e in endpoints]}
        run = await post(client, "/v1/eval-runs", body)
        run_id = run["id"]
        run = await wait(run_id)
        seconds = time.perf_counter() - start
        out: dict[str, Any] = {
            "judge_sees_reference": not args.blind,
            "judge": None if args.no_judge else os.environ.get("JUDGE_MODEL_ID"),
            "run_status": run["status"],
            "seconds": round(seconds, 1),
            "usd_total_with_judge": run["total_cost_usd"],
        }
        items = await read_items(run_id, task_ids)
        out |= {"summary": summarize(items), "items": items}
        if args.replay:
            input("Restart the worker with working settings, then press Enter: ")
            dead = (await client.get(f"/v1/eval-runs/{run_id}/dead-letters")).json()
            for letter in dead:
                await post(client, f"/v1/dead-letters/{letter['run_item_id']}/replay", {})
            await wait(run_id)
            after = await read_items(run_id, task_ids)
            out |= {"replayed": len(dead), "summary_after_replay": summarize(after)}
    args.out.parent.mkdir(exist_ok=True)
    args.out.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps({k: v for k, v in out.items() if k != "items"}, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
