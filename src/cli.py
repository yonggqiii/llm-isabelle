import argparse
import sys
from typing import List, Optional
from loguru import logger
from . import driver, isabelle


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="Planner: Plan → Sketch → Fill (Isabelle/HOL)"
    )
    ap.add_argument(
        "--goal",
        dest="goal",
        help="Lemma statement, e.g., map f (xs @ ys) = map f xs @ map f ys",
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

    logger.trace(f"goal: {args.goal}")
    logger.trace(f"model: {args.model}")
    logger.trace(f"timeout: {args.timeout}")
    logger.trace(f"ollama-timeout: {args.ollama_timeout}")
    logger.trace(f"isabelle-timeout: {args.isabelle_timeout}")

    try:
        isabelle.init_isabelle()
        x, y = driver.run(
            args.goal,
            args.model,
            args.timeout,
            args.ollama_timeout,
            args.isabelle_timeout,
            args.temp,
        )
        if x:
            logger.success("Success:\n" + y)
        else:
            logger.error("Failure:\n" + y)
    except Exception as e:
        logger.error("Failure:\n" + str(e))
    finally:
        isabelle.graceful_terminate()


if __name__ == "__main__":
    raise SystemExit(main())
