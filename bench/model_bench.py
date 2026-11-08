#!/usr/bin/env python3
"""
model_bench.py — Lightweight LLM benchmarking tool.

Measures speed and quality across OpenAI-compatible model endpoints.
Designed for comparing a local model against a cloud model.

Usage:
    python model_bench.py --endpoint http://localhost:8000/v1 --model local-model --api-key KEY
    python model_bench.py --endpoint http://localhost:8000/v1 --model local-model --api-key KEY \
                          --endpoint2 https://api.x.ai/v1 --model cloud-model --api-key2 $CLOUD_KEY
    python model_bench.py --help

Metrics per model:
    - TTFT (time to first token)
    - Tokens/sec (generation)
    - Total time
    - Quality score (pass/fail on structured checks)
"""

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass, field
from typing import Optional

from llm_client import TASKS, CHECK_FNS, count_tokens, call_openai_compatible


# ── Benchmark runner ─────────────────────────────────────────────

@dataclass
class ModelConfig:
    name: str
    endpoint: str
    api_key: str
    max_tokens: int = 4096


@dataclass
class TaskResult:
    task_name: str
    passed: bool
    ttft: float
    total_time: float
    token_count: int
    tokens_per_sec: float
    output: str = ""


@dataclass
class ModelResult:
    model_name: str
    endpoint: str
    results: list = field(default_factory=list)

    def avg_ttft(self) -> float:
        if not self.results:
            return 0
        return sum(r.ttft for r in self.results) / len(self.results)

    def avg_tps(self) -> float:
        if not self.results:
            return 0
        return sum(r.tokens_per_sec for r in self.results) / len(self.results)

    def avg_total(self) -> float:
        if not self.results:
            return 0
        return sum(r.total_time for r in self.results) / len(self.results)

    def quality_rate(self) -> float:
        if not self.results:
            return 0
        return sum(1 for r in self.results if r.passed) / len(self.results)


def run_benchmark(models: list[ModelConfig], task: Optional[str] = None, iterations: int = 1) -> list[ModelResult]:
    """Run benchmarks on all model configs."""
    # Filter tasks if specific one requested
    tasks = TASKS
    if task:
        tasks = [t for t in TASKS if t["name"] == task]

    model_results = []

    for mconf in models:
        mr = ModelResult(model_name=mconf.name, endpoint=mconf.endpoint)
        print(f"\n{'='*60}")
        print(f"  MODEL: {mconf.name}")
        print(f"  ENDPOINT: {mconf.endpoint}")
        print(f"{'='*60}")

        for task_idx, task_def in enumerate(tasks):
            for iteration in range(1, iterations + 1):
                if iterations > 1:
                    print(f"\n  [{task_def['name']}] iteration {iteration}/{iterations}... ", end="", flush=True)
                else:
                    print(f"\n  [{task_def['name']}]... ", end="", flush=True)

                result = call_openai_compatible(
                    endpoint=mconf.endpoint,
                    model=mconf.name,
                    api_key=mconf.api_key,
                    prompt=task_def["prompt"],
                    max_tokens=mconf.max_tokens,
                    stream=False,
                )

                quality_fn = CHECK_FNS.get(task_def["quality_fn"], lambda t: True)
                passed = quality_fn(result["text"])

                tps = result["token_count"] / result["total_time"] if result["total_time"] > 0 else 0

                task_result = TaskResult(
                    task_name=task_def["name"],
                    passed=passed,
                    ttft=result["ttft"],
                    total_time=result["total_time"],
                    token_count=result["token_count"],
                    tokens_per_sec=tps,
                    output=result["text"][:200] + ("..." if len(result["text"]) > 200 else ""),
                )

                mr.results.append(task_result)
                status = "PASS" if passed else "FAIL"
                print(f"TTFT={result['ttft']:.2f}s  TPS={tps:.1f}  "
                      f"Tokens={result['token_count']}  Total={result['total_time']:.1f}s  [{status}]")

        model_results.append(mr)

    return model_results


# ── Report output ────────────────────────────────────────────────

def print_report(results: list[ModelResult]):
    """Print a formatted comparison table."""
    print("\n\n")
    print("=" * 80)
    print("  BENCHMARK RESULTS")
    print("=" * 80)

    # Table header
    print(f"\n{'Model':<30} {'TTFT':>8} {'TPS':>8} {'Total':>8} {'Quality':>8} {'Tasks':>8}")
    print("-" * 80)

    for mr in results:
        quality_pct = mr.quality_rate() * 100
        print(f"{mr.model_name:<30} "
              f"{mr.avg_ttft():>7.2f}s "
              f"{mr.avg_tps():>7.1f} "
              f"{mr.avg_total():>7.1f}s "
              f"{quality_pct:>6.0f}% "
              f"{sum(1 for r in mr.results if r.passed)}/{len(mr.results)}")

    print()

    # Detailed per-task breakdown
    print("-" * 80)
    print("  DETAILED BREAKDOWN")
    print("-" * 80)

    all_task_names = list({r.task_name for mr in results for r in mr.results})

    for task_name in all_task_names:
        print(f"\n  [{task_name}]")
        for mr in results:
            task_results = [r for r in mr.results if r.task_name == task_name]
            if task_results:
                r = task_results[-1]  # last iteration
                status = "PASS" if r.passed else "FAIL"
                print(f"    {mr.model_name:<30} "
                      f"TTFT={r.ttft:.2f}s  "
                      f"TPS={r.tokens_per_sec:.1f}  "
                      f"Tokens={r.token_count}  "
                      f"[{status}]")

    print("\n" + "=" * 80)

    # Save results to file
    report_path = save_report(results)
    print(f"\n  Full report saved to: {report_path}")


def save_report(results: list[ModelResult]) -> str:
    """Save results as JSON."""
    import pathlib
    out_dir = pathlib.Path(__file__).parent / "bench_results"
    out_dir.mkdir(exist_ok=True)

    timestamp = time.strftime("%Y%m%d_%H%M%S")
    filepath = out_dir / f"benchmark_{timestamp}.json"

    data = []
    for mr in results:
        model_data = {
            "model": mr.model_name,
            "endpoint": mr.endpoint,
            "avg_ttft": round(mr.avg_ttft(), 3),
            "avg_tps": round(mr.avg_tps(), 2),
            "avg_total_time": round(mr.avg_total(), 3),
            "quality_rate": round(mr.quality_rate(), 2),
            "tasks": [],
        }
        for r in mr.results:
            model_data["tasks"].append({
                "name": r.task_name,
                "passed": r.passed,
                "ttft": round(r.ttft, 3),
                "total_time": round(r.total_time, 3),
                "token_count": r.token_count,
                "tokens_per_sec": round(r.tokens_per_sec, 2),
            })
        data.append(model_data)

    with open(filepath, "w") as f:
        json.dump(data, f, indent=2)

    return str(filepath)


# ── CLI ──────────────────────────────────────────────────────────

def parse_args():
    parser = argparse.ArgumentParser(
        description="Benchmark LLM models via OpenAI-compatible API",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Single model
  python model_bench.py --endpoint http://localhost:8000/v1 \
      --model Qwen/Qwen3.6-35B-A3B-FP8 --api-key YOUR_KEY

  # Compare two models
  python model_bench.py --endpoint http://localhost:8000/v1 \
      --model Qwen/Qwen3.6-35B-A3B-FP8 --api-key SPARK_KEY \
      --endpoint2 https://api.x.ai/v1 --model x-ai/grok-4.5 --api-key2 XAI_KEY

  # Single task, 3 iterations
  python model_bench.py --endpoint http://localhost:8000/v1 \
      --model Qwen/Qwen3.6-35B-A3B-FP8 --api-key YOUR_KEY \
      --task code_generation --iterations 3
        """,
    )

    parser.add_argument("--endpoint", required=True, help="Base URL of first model (e.g., http://localhost:8000/v1)")
    parser.add_argument("--model", required=True, help="Model name for first endpoint")
    parser.add_argument("--api-key", required=True, help="API key for first endpoint")
    parser.add_argument("--max-tokens", type=int, default=4096, help="Max tokens per response (default: 4096)")

    # Second model (optional comparison)
    parser.add_argument("--endpoint2", help="Second endpoint for comparison")
    parser.add_argument("--model2", help="Model name for second endpoint")
    parser.add_argument("--api-key2", help="API key for second endpoint")

    # Third model (optional)
    parser.add_argument("--endpoint3", help="Third endpoint for comparison")
    parser.add_argument("--model3", help="Model name for third endpoint")
    parser.add_argument("--api-key3", help="API key for third endpoint")

    # Options
    parser.add_argument("--task", help="Run only a specific task: code_generation, reasoning, json_output, summarization")
    parser.add_argument("--iterations", type=int, default=1, help="Run each task N times and average (default: 1)")

    return parser.parse_args()


def main():
    args = parse_args()

    models = [
        ModelConfig(
            name=args.model,
            endpoint=args.endpoint,
            api_key=args.api_key,
            max_tokens=args.max_tokens,
        ),
    ]

    if args.endpoint2 and args.model2 and args.api_key2:
        models.append(ModelConfig(
            name=args.model2,
            endpoint=args.endpoint2,
            api_key=args.api_key2,
            max_tokens=args.max_tokens,
        ))

    if args.endpoint3 and args.model3 and args.api_key3:
        models.append(ModelConfig(
            name=args.model3,
            endpoint=args.endpoint3,
            api_key=args.api_key3,
            max_tokens=args.max_tokens,
        ))

    results = run_benchmark(models, task=args.task, iterations=args.iterations)
    print_report(results)


if __name__ == "__main__":
    main()
