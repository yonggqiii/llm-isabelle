import csv
import argparse
import sys
from typing import List, Optional
from loguru import logger
from . import driver, isabelle
from time import time
from datetime import datetime
import enlighten


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="Planner: Plan → Sketch → Fill (Isabelle/HOL)"
    )
    ap.add_argument(
        "--goal-file",
        dest="goal_file",
        help="goals file",
    )
    ap.add_argument(
        "--model", default="qwen3-coder:30b", help="Model id (e.g., 'qwen2.5:14b')"
    )
    ap.add_argument(
        "--timeout", type=int, default=120, help="Total wall-clock seconds for timeout"
    )
    ap.add_argument("--temp", type=float, default=0.3, help="Temperature")
    ap.add_argument(
        "--isabelle-timeout",
        type=int,
        default=10,
        help="Wall-clock seconds for isabelle timeout",
    )
    ap.add_argument(
        "--ollama-timeout",
        type=int,
        default=120,
        help="Wall-clock seconds for ollama timeout",
    )
    ap.add_argument(
        "--trace",
        dest="trace",
        action="store_true",
        help="Print planner progress AND repair details.",
    )
    args = ap.parse_args(argv)
    logger.remove()
    logger.add(
        sys.stderr,
        format="<green>{time:MM-DD HH:mm:ss}</green> <level>{level: <8}</level> <cyan>{function}</cyan>:<cyan>{line}</cyan> - <level>{message}</level>",
        level="TRACE" if args.trace else "INFO",
    )

    logger.trace(f"goals file: {args.goal_file}")
    logger.trace(f"model: {args.model}")
    logger.trace(f"timeout: {args.timeout}")
    logger.trace(f"ollama-timeout: {args.ollama_timeout}")
    logger.trace(f"isabelle-timeout: {args.isabelle_timeout}")

    manager = enlighten.get_manager()

    total = 0
    succeeded = 0
    result = [["Goal", "Success", "Time"]]
    with open(args.goal_file) as f:
        goals = f.read().split("\n")
        try:
            pbar = manager.counter(
                total=len([goal for goal in goals if goal]),
                desc="Proving",
                unit="goals",
            )
            status_bar = manager.status_bar(
                "Experiments", justify=enlighten.Justify.CENTER
            )
            status_bar.update("Initializing Isabelle...")
            isabelle.init_isabelle()
            status_bar.update("Isabelle started...")
            last_goal = None
            last_succ = False
            last_s = 0
            for goal in goals:
                if not goal:
                    continue
                start = time()
                total += 1
                status_bar.update(
                    f"Proving {goal}..."
                    if not last_goal
                    else (
                        f"Successfully proved {last_goal} in {last_s}s. Proving {goal}..."
                        if last_succ
                        else f"Failed to prove {last_goal}. Proving {goal}..."
                    )
                )
                try:
                    x, y = driver.run(
                        goal.strip(),
                        args.model,
                        args.timeout,
                        args.ollama_timeout,
                        args.isabelle_timeout,
                        args.temp,
                    )
                    end = time()
                    if x:
                        logger.success("Success:\n" + y)
                        succeeded += 1
                        last_goal = goal
                        last_succ = True
                        last_s = round(end - start, 1)
                        result.append([goal, True, round(end - start, 1)])
                    else:
                        last_goal = goal
                        last_succ = False
                        last_s = round(end - start, 1)
                        result.append([goal, False, round(end - start, 1)])
                        logger.error("Failure:\n" + y)
                    pbar.update()
                except Exception as e:
                    end = time()
                    status_bar.update(f"An exception occurred...")
                    logger.error(e)
                    last_goal = goal
                    last_succ = False
                    last_s = round(end - start, 1)
                    result.append([goal, False, round(end - start, 1)])
                    pbar.update()
            status_bar.update("Complete")
        finally:
            isabelle.graceful_terminate()

    logger.success(
        f"Completed. Succeeded: {succeeded}/{total}. Average time: {sum(i[2] for i in result[1:]) / (len(result) - 1)}s"
    )
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = f"{ts}.csv"
    with open(out, "w+") as f:
        w = csv.writer(f)
        w.writerows(result)


if __name__ == "__main__":
    raise SystemExit(main())
