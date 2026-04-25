from loguru import logger
from time import time
from . import llm, isabelle


def run(
    goal: str,
    model: str,
    timeout: int,
    ollama_timeout: int,
    isabelle_timeout: int,
    temperature: float,
):
    start_time = time()

    ls = []
    attempts = set()
    resets = 0
    best = ""
    best_errs = []
    while True:
        try:
            if not ls:
                # Generate the whole proof.
                logger.opt(colors=True).info(f"Generating whole proof")
                result = llm.generate_whole_proof(
                    goal, model, ollama_timeout, temperature
                )
            else:
                logger.opt(colors=True).info(f"Correcting proofs")
                result = llm.fix_errors(goal, ls, model, ollama_timeout, temperature)
            if not best:
                best = result
            logger.info(f"Received LLM response.")
        except Exception as e:
            logger.error(f"Error from LLM response:\n" + str(e))
            raise e

        if (t := time() - start_time) > (timeout * 3 / 4):
            break

        if result in attempts:
            logger.trace("This proof has already been tried before.")
            attempts = set()
            ls = []
            resets += 1
            logger.trace("Stopping since retrying more than once.")
            if resets > 1:
                break
            temperature += 0.1
            continue
        # Check the proof.
        logger.info(f"Checking proof against Isabelle...")
        response = isabelle.run_theory(isabelle.build_theory(result), isabelle_timeout)
        logger.trace("Obtained response:\n" + str(response))
        is_ok = isabelle.is_response_ok(response)
        if is_ok and "sorry" not in result:
            logger.success("Successfully verified by Isabelle.")
            return True, result
        else:
            logger.info("Failed Isabelle verification.")
        if not best_errs:
            best_errs = response

        if isabelle.get_earliest_error_line_no(
            best_errs
        ) < isabelle.get_earliest_error_line_no(response):
            best = result
            best_errs = response

        if (t := time() - start_time) > (timeout * 3 / 4):
            break

        errs = "\n".join(isabelle.get_errors(response))

        logger.trace("Errors:\n" + errs)
        attempts.add(result)
        ls.append((result, errs))
        temperature += 0.05

    logger.info("LLM tried too many times. Truncate and ask LLM to complete.")

    line_no = isabelle.get_earliest_error_line_no(best_errs)
    truncated = strip_ending_haves("\n".join(best.split("\n")[: line_no - 4]))
    logger.info("Truncated:\n" + truncated)
    ls = []
    attempts = set()
    repeats = 0
    while True:
        if (t := time() - start_time) > timeout:
            raise TimeoutError(f"Timeout: {t}s")
        if not ls:
            complete_result = llm.ask_llm_to_complete(
                truncated, model, ollama_timeout, temperature=temperature
            )
        else:
            complete_result = llm.ask_llm_to_complete_with_errors(
                truncated, ls, model, ollama_timeout, temperature=temperature
            )

        result = truncated + "\n" + complete_result
        if result in attempts:
            repeats += 1
            if repeats > 3:
                return False, result
            else:
                continue
        logger.info(f"Checking against Isabelle...")
        response = isabelle.run_theory(isabelle.build_theory(result), isabelle_timeout)
        logger.trace("Obtained response:\n" + str(response))
        is_ok = isabelle.is_response_ok(response)
        if is_ok and "sorry" not in result:
            logger.success("Successfully verified by Isabelle.")
            return True, result
        else:
            logger.info("Failed Isabelle verification.")
        if (t := time() - start_time) > timeout:
            raise TimeoutError(f"Timeout: {t}s")
        errs = "\n".join(isabelle.get_errors(response))
        ls.append((result, errs))
        attempts.add(result)

        temperature += 0.05


def strip_ending_haves(proof) -> str:
    while proof:
        ls = proof.strip().split("\n")
        if "have" in ls[-1].strip():
            ls = ls[:-1]
            proof = "\n".join(ls)
        else:
            return proof
    return proof
