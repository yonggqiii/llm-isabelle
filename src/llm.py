from loguru import logger
import sys
import requests
from typing import List, Tuple

_SESSION = requests.Session()

# ========== Prompt Templates for Repair ==========

COMPLETE_PROMPT = """You are an Isabelle/HOL expert.
You are given an incomplete proof with the lemma statement on the first line. Complete the proof such that
in can be verified in Isabelle/HOL. Provide ONLY the new text that completes the proof. Your new text will
be concatenated with the current incomplete proof, and the result MUST be such that it can be verified in
Isabelle/HOL.

LIGHT GRAMMAR (allowed shapes)
<stmt> ::=
  "using" <thms>
| "unfolding" <thms>
| "have" "<prop>" <proof>
| "show ?case" <proof>        // inside induction branches
| "show ?thesis" <proof>      // other branches
| "from" <thms> <goalstmt>
| "with" <thms> <goalstmt>
| "also" | "moreover" | "finally" <goalstmt>
| "next"                       // to separate branches
| "let" <pat> "=" <expr> | "define" <name> "where" "<eqn>"

<goalstmt> ::= "have" "<prop>" <proof> | "show" "<prop>" <proof>

<proof> ::=
  "by" <method>
| "proof" ["(" <method> ")"] <stmts>* "qed"
| "sorry"

<method> ::= "simp" ["add:" <thms>] ["only:" <thms>]
           | "auto" | "blast" | "fastforce" | "clarsimp"
           | "intro" <thms> | "elim" <thms> | "rule" <thm>
           | "cases" <expr> | "induction" <var> ["arbitrary:" <vars>]
           | "subst" <thm> | "-"

NOTES
- Some theorems have changed names, for example, `add_assoc` is now `add.assoc`, and `append_assoc` is now `append.assoc`

STRICT RULES
- Concatenating the incomplete proof with your output MUST END WITH qed, otherwise, it will not be a complete 
  proof
- Your output MUST NOT contain backticks, e.g., ```...```. NO FENCES.

INCOMPLETE PROOF:
"""

COMPLETE_WITH_ERRORS_PROMPT = """You are an Isabelle/HOL expert.
You are given an incomplete proof with the lemma statement on the first line. Complete the proof such that
in can be verified in Isabelle/HOL. Provide ONLY the new text that completes the proof. Your new text will
be concatenated with the current incomplete proof, and the result MUST be such that it can be verified in
Isabelle/HOL.

You are also given previous attempts at completing the proof and error messages from Isabelle/HOL verification.
Your new attempt MUST be DIFFERENT to ALL prior proof attempts. You MUST LEARN from Isabelle/HOL verification
errors in your new attempt.

LIGHT GRAMMAR (allowed shapes)
<stmt> ::=
  "using" <thms>
| "unfolding" <thms>
| "have" "<prop>" <proof>
| "show ?case" <proof>        // inside induction branches
| "show ?thesis" <proof>      // other branches
| "from" <thms> <goalstmt>
| "with" <thms> <goalstmt>
| "also" | "moreover" | "finally" <goalstmt>
| "next"                       // to separate branches
| "let" <pat> "=" <expr> | "define" <name> "where" "<eqn>"

<goalstmt> ::= "have" "<prop>" <proof> | "show" "<prop>" <proof>

<proof> ::=
  "by" <method>
| "proof" ["(" <method> ")"] <stmts>* "qed"
| "sorry"

<method> ::= "simp" ["add:" <thms>] ["only:" <thms>]
           | "auto" | "blast" | "fastforce" | "clarsimp"
           | "intro" <thms> | "elim" <thms> | "rule" <thm>
           | "cases" <expr> | "induction" <var> ["arbitrary:" <vars>]
           | "subst" <thm> | "-"

NOTES
- Some theorems have changed names, for example, `add_assoc` is now `add.assoc`, and `append_assoc` is now `append.assoc`

STRICT RULES
- Concatenating the incomplete proof with your output MUST END WITH qed, otherwise, it will not be a complete 
  proof
- Your output MUST NOT contain backticks, e.g., ```...```. NO FENCES.

PREVIOUS PROOF ATTEMPTS
"""

_LOCAL_SYSTEM = """You are an Isabelle/HOL expert.
You propose a replacement for the provided Isabelle/Isar proof BLOCK that can be verified in Isabelle/HOL.
Return ONLY the new BLOCK text (no JSON, no comments). Preserve all text outside the block.

EDIT SCOPE
- Keep the first "... have ..." line EXACTLY as is
- The proof is ONLY for the first line, don't prove anything else in PROOF_CONTEXT
- Do NOT add additional "have" or "show" statements if you have already proved the opening line
- Maintain indentation and whitespace style of the original.

STRICT RULES
- In `using`/`simp add:`/`unfolding` refer ONLY to named facts (no raw quoted propositions) in PROOF_CONTEXT.
- Respect meta-targets: inside induction branches prefer `show ?case`; otherwise prefer `show ?thesis`.
- Your output must be substantively different from every block in PRIOR FAILED BLOCKS.
- When trivial, close with `by simp` / `by auto` / `by blast` / `by fastforce`, etc, but don't use . as a tactic. 
- Never add "qed" in BLOCK
- Don't copy text from PROOF_CONTEXT. 

LIGHT GRAMMAR (allowed shapes)
<stmt> ::=
  "using" <thms>
| "unfolding" <thms>

<proof> ::=
  "by" <method>
| "sorry"

<method> ::= "simp" ["add:" <thms>] ["only:" <thms>]
           | "auto" | "blast" | "fastforce" | "clarsimp"
           | "intro" <thms> | "elim" <thms> | "rule" <thm>           
           | "subst" <thm> | "-"

OUTPUT
- Keep branch structure intact; every opened branch must end with a `show` and close.
- Do NOT invent new constants or fact names; use only identifiers in LOCAL_CONTEXT or the original BLOCK.
- Output ONLY the revised BLOCK (no fences).
"""

_LOCAL_USER = """WHAT FAILED:
{why}

GOAL:
{goal}

PROOF_CONTEXT (lemma header and all proven statements before the BLOCK - you can reference any named facts from here):
<<<CONTEXT
{proof_context}
CONTEXT

ISABELLE_ERRORS (learn from previous errors and avoid generating proofs that have similar errors):
{errors}

COUNTEREXAMPLE_HINTS (learn from counterexamples of previous goals and avoid generating goals based on the counterexamples):
{ce_hints}

PRIOR FAILED BLOCKS (do **not** repeat these ideas/structures; these are bad examples, not templates):
<<<FAILED_PROOFS
{prior_failed_blocks}
FAILED_PROOFS

ORIGINAL BLOCK TO REPLACE:
<<<BLOCK
{block_text}
BLOCK

Return ONLY the new BLOCK text (no fences)."""

_BLOCK_SYSTEM = """You are an Isabelle/HOL expert.
You propose a replacement for the provided Isabelle/Isar proof BLOCK that can be verified in Isabelle/HOL.
Return ONLY the new BLOCK text (no JSON, no comments). Preserve all text outside the block.

EDIT SCOPE
- Edit ONLY inside the BLOCK; keep lemma header unchanged if it's present.
- You MAY modify the structure (change proof strategy, add intermediate facts)
- Name all new facts like f1, f2, etc.
- Keep existing case/fact names/labels stable
- Maintain indentation and whitespace style of the original.

STRICT RULES
- In `using`/`simp add:`/`unfolding` refer ONLY to named facts (no raw quoted propositions) in PROOF_CONTEXT.
- Respect meta-targets: inside induction branches prefer `show ?case`; otherwise prefer `show ?thesis`.
- Your output must be substantively different from every block in PRIOR FAILED BLOCKS.
- When trivial, close with `by simp` / `by auto` / `by blast` / `by fastforce`, etc, but don't use . as a tactic. 
- Don't add "qed" if there isn't an open "proof".
- Don't copy text from PROOF_CONTEXT. 

NOTES
- Some theorems have changed names, for example, `add_assoc` is now `add.assoc`

LIGHT GRAMMAR (allowed shapes)
<stmt> ::=
  "using" <thms>
| "unfolding" <thms>
| "have" "<prop>" <proof>
| "show ?case" <proof>        // inside induction branches
| "show ?thesis" <proof>      // other branches
| "from" <thms> <goalstmt>
| "with" <thms> <goalstmt>
| "also" | "moreover" | "finally" <goalstmt>
| "next"                       // to separate branches
| "let" <pat> "=" <expr> | "define" <name> "where" "<eqn>"

<goalstmt> ::= "have" "<prop>" <proof> | "show" "<prop>" <proof>

<proof> ::=
  "by" <method>
| "proof" ["(" <method> ")"] <stmts>* "qed"
| "sorry"

<method> ::= "simp" ["add:" <thms>] ["only:" <thms>]
           | "auto" | "blast" | "fastforce" | "clarsimp"
           | "intro" <thms> | "elim" <thms> | "rule" <thm>
           | "cases" <expr> | "induction" <var> ["arbitrary:" <vars>]
           | "subst" <thm> | "-"

OUTPUT
- Keep branch structure intact; every opened branch must end with a `show` and close.
- Do NOT invent new constants or fact names; use only identifiers in LOCAL_CONTEXT or the original BLOCK.
- Output ONLY the revised BLOCK (no fences).
"""

_BLOCK_USER = """WHAT FAILED:
{why}

GOAL:
{goal}

PROOF_CONTEXT (lemma header and all proven statements before the BLOCK - you can reference any named facts from here):
<<<CONTEXT
{proof_context}
CONTEXT

ISABELLE_ERRORS (learn from previous errors and avoid generating proofs that have similar errors):
{errors}

COUNTEREXAMPLE_HINTS (learn from counterexamples of previous goals and avoid generating goals based on the counterexamples):
{ce_hints}

PRIOR FAILED BLOCKS (do **not** repeat these ideas/structures; these are bad examples, not templates):
<<<FAILED_PROOFS
{prior_failed_blocks}
FAILED_PROOFS

ORIGINAL BLOCK TO REPLACE:
<<<BLOCK
{block_text}
BLOCK

Return ONLY the new BLOCK text (no fences)."""


ERROR_PROMPT = """You are an Isabelle/HOL expert. 

TASK
Given a lemma statement, figure out a proof in English INTERNALLY that corrects the prior attempts that proves the lemma statement. Do NOT reveal your plan. Output ONLY a CLEAN Isabelle/Isar proof that corresponds to your English proof plan and is verifiable in Isabelle/HOL. You are also given prior attempts and their corresponding errors produced by Isabelle/HOL. Your output MUST be different to any prior attempt, and MUST be verifiable in Isabelle/HOL. You MAY structure your proof COMPLETELY DIFFERENTLY to prior attempts.

HARD OUTPUT RULES
- Output ONLY Isabelle/Isar (no prose, no code fences).
- Begin at (or immediately after) the exact header:
  lemma "{goal}"
- Produce exactly ONE lemma..qed block.
- Prefer structured proofs with named intermediate facts (e.g., f1, f2) that are then reused.
- Use the right shell:
  • Induction: `proof (induction <var>)` → branches `case …` with `show ?case …`.
  • Exhaustive cases: `proof (cases <expr>)` or `proof (cases rule: <T>.exhaust)` → branches ending with `show ?thesis …`.
  • Calculational: `proof -` with `have …`, `also`, `moreover`, `finally show ?thesis …`.
- When trivial, close with `by simp` / `by auto` / `by blast` / `by fastforce`, etc., but don't use . as a tactic. 
- Do NOT invent constants or fact names; only use variables/tokens present in the goal or locally introduced facts.
- Your output MUST be verifiable by Isabelle/HOL, NO INCORRECT PROOFS ARE ALLOWED.

NOTES
- Some theorems have changed names, for example, `add_assoc` is now `add.assoc`, and `append_assoc` is now `append.assoc`

LIGHT GRAMMAR (allowed shapes)
lemma "{goal}"
<refine>* <proof>
<refine> ::= using <thms> | unfolding <thms> | apply <method>
<proof>  ::= proof [<method>] <stmts>* qed | by <method> | sorry | done
<stmts>  ::= fix <vars> | assume <n>: "<prop>" | have "<prop>" <proof>
             | show ?case <proof> | show ?thesis <proof> | then <goal_stmt>
             | from <thms> <goal_stmt> | with <thms> <goal_stmt>
             | also | moreover | finally <goal_stmt> | next
<goal_stmt> ::= have "<prop>" <proof> | show "<prop>" <proof>
<method> ::= "induction" <var> ["arbitrary:" <vars>] | "cases" <expr> | "-"
             | "simp" ["add:" <thms>] ["only:" <thms>] | "auto" | "blast"
             | "fastforce" | "clarsimp" | "intro" <thms> | "elim" <thms>
             | "rule" <thm> | "metis" [<thms>] | "(" <method> ")"
"""


# -----------------------------------------------------------------------------
# Prompt for OUTLINES  (nudged with ?case and calculational patterns)
# -----------------------------------------------------------------------------
SKELETON_PROMPT = """You are an Isabelle/HOL expert. 

TASK
Given a lemma statement, first figure out a proof plan in English INTERNALLY that aims to break the problem into smaller problems so you can divide and conquer. Do NOT reveal your plan. Output ONLY a CLEAN Isabelle/Isar proof that corresponds to your English proof plan and is verifiable in Isabelle/HOL.

HARD OUTPUT RULES
- Output ONLY Isabelle/Isar (no prose, no code fences).
- Begin at (or immediately after) the exact header:
  lemma "{goal}"
- Produce exactly ONE lemma..qed block.
- Prefer structured proofs with named intermediate facts (e.g., f1, f2) that are then reused.
- Use the right shell:
  • Induction: `proof (induction <var>)` → branches `case …` with `show ?case …`.
  • Exhaustive cases: `proof (cases <expr>)` or `proof (cases rule: <T>.exhaust)` → branches ending with `show ?thesis …`.
  • Calculational: `proof -` with `have …`, `also`, `moreover`, `finally show ?thesis …`.
- When trivial, close with `by simp` / `by auto` / `by blast` / `by fastforce`, etc., but don't use . as a tactic. 
- Do NOT invent constants or fact names; only use variables/tokens present in the goal or locally introduced facts.

LIGHT GRAMMAR (allowed shapes)
lemma "{goal}"
<refine>* <proof>
<refine> ::= using <thms> | unfolding <thms> | apply <method>
<proof>  ::= proof [<method>] <stmts>* qed | by <method> | sorry | done
<stmts>  ::= fix <vars> | assume <n>: "<prop>" | have "<prop>" <proof>
             | show ?case <proof> | show ?thesis <proof> | then <goal_stmt>
             | from <thms> <goal_stmt> | with <thms> <goal_stmt>
             | also | moreover | finally <goal_stmt> | next
<goal_stmt> ::= have "<prop>" <proof> | show "<prop>" <proof>
<method> ::= "induction" <var> ["arbitrary:" <vars>] | "cases" <expr> | "-"
             | "simp" ["add:" <thms>] ["only:" <thms>] | "auto" | "blast"
             | "fastforce" | "clarsimp" | "intro" <thms> | "elim" <thms>
             | "rule" <thm> | "metis" [<thms>] | "(" <method> ")"

NOTES
- Some theorems have changed names, for example, `add_assoc` is now `add.assoc`, and `append_assoc` is now `append.assoc`

STYLE EXAMPLES
lemma "{goal}"
proof (induction xs)
  case Nil
  have f1: "…"
    using Nil.prems
    sorry
  show ?case
    using f1
    sorry
next
  case (Cons x xs)
  have f1: "…"
    using Cons.prems
    sorry
  have f2: "…"
    using Cons.IH f1
    sorry
  show ?case
    using f2
    sorry
qed

lemma "{goal}"
proof (cases b)
  case True
  have f1: "…"
    sorry
  show ?thesis
    using f1
    sorry
next
  case False
  have f2: "…"
    sorry
  show ?thesis
    using f2
    sorry
qed

lemma "{goal}"
proof -
  have f1: "A = B"  sorry
  have f2: "B = C"  using f1  sorry
  also have "... = D"  sorry
  finally show ?thesis  using f2  sorry
qed
"""

OLLAMA_HOST = "http://127.0.0.1:11434"
OLLAMA_TEMP = 0.3
OLLAMA_TOP_P = 0.95
OLLAMA_NUM_PREDICT = 256
# # ---------- Ollama / LLM ----------
# d["OLLAMA_HOST"] = _get("OLLAMA_HOST", "http://127.0.0.1:11434")
# d["MODEL"] = _get("OLLAMA_MODEL", "qwen3-coder:30b")
#
# # Modern names
# d["OLLAMA_TEMP"] = _clamp(_get("OLLAMA_TEMP", 0.2, _to_float), 0.0, 2.0)
# # Most engines assume (0,1]; allow 0 for deterministic; clamp >1 to 1.0
# d["OLLAMA_TOP_P"] = _clamp(_get("OLLAMA_TOP_P", 0.95, _to_float), 0.0, 1.0)
# d["OLLAMA_TIMEOUT_S"] = _get("OLLAMA_TIMEOUT_S", 120, _to_int)
# d["OLLAMA_NUM_PREDICT"] = _get("OLLAMA_NUM_PREDICT", 256, _to_int)
#
# # Legacy aliases (kept for compatibility with llm.py/logging_utils.py)
# d["TEMP"] = d["OLLAMA_TEMP"]
# d["TOP_P"] = d["OLLAMA_TOP_P"]
# d["TIMEOUT_S"] = d["OLLAMA_TIMEOUT_S"]
#
# # How many raw candidates we ask the LLM to produce per model call
# d["NUM_CANDIDATES"] = _get("NUM_CANDIDATES", 6, _to_int)
#
# # ---------- Search / beam ----------
# d["BEAM_WIDTH"] = _get("BEAM_WIDTH", 3, _to_int)
# d["MAX_DEPTH"] = _get("MAX_DEPTH", 8, _to_int)
# d["HINT_LEMMAS"] = _get("HINT_LEMMAS", 6, _to_int)
# d["FACTS_LIMIT"] = _get("FACTS_LIMIT", 6, _to_int)
#
# # ---------- Minimization / Variants ----------
# d["MINIMIZE_DEFAULT"] = _get("MINIMIZE_DEFAULT", True, _to_bool)
# d["MINIMIZE_TIMEOUT"] = _get("MINIMIZE_TIMEOUT", 8, _to_int)
# d["MINIMIZE_MAX_FACT_TRIES"] = _get("MINIMIZE_MAX_FACT_TRIES", 6, _to_int)
#
# d["VARIANTS_DEFAULT"] = _get("VARIANTS_DEFAULT", False, _to_bool)
# d["VARIANT_TIMEOUT"] = _get("VARIANT_TIMEOUT", 6, _to_int)
# d["VARIANT_TRIES"] = _get("VARIANT_TRIES", 24, _to_int)
#
# # ---------- Reranker ----------
# d["RERANKER_DIR"] = Path(_get("RERANKER_DIR", "models")).resolve()
# d["RERANKER_OFF"] = _get("RERANKER_OFF", False, _to_bool)
#
# # ---------- Logging ----------
# d["LOG_DIR"] = Path(_get("LOG_DIR", "logs")).resolve()
# d["ATTEMPTS_LOG"] = str(d["LOG_DIR"] / _get("ATTEMPTS_LOG", "attempts.log.jsonl"))
# d["RUNS_LOG"] = str(d["LOG_DIR"] / _get("RUNS_LOG", "runs.log.jsonl"))
#
# # ---------- Isabelle ----------
# d["ISABELLE_SESSION"] = _get("ISABELLE_SESSION", "HOL")
#
# # extra imports for the Scratch theory (space-separated)
# d["EXTRA_IMPORTS"] = _split_ws(os.environ.get("EXTRA_IMPORTS", ""))
#
# # ---------- Premises / Context (optional; default off) ----------
# # Two-stage premise selection and file-aware context boosts.
# # Kept disabled by default for full backward compatibility.
# d["PREMISES_ENABLE"]      = _get("PREMISES_ENABLE", False, _to_bool)
# d["PREMISES_K_SELECT"]    = _get("PREMISES_K_SELECT", 512, _to_int)
# d["PREMISES_K_RERANK"]    = _get("PREMISES_K_RERANK", 64, _to_int)
# d["PROVER_CONTEXT_ENABLE"]= _get("PROVER_CONTEXT_ENABLE", False, _to_bool)
# d["PROVER_CONTEXT_WINDOW"]= _get("PROVER_CONTEXT_WINDOW", 400, _to_int)
# # Space-separated list of .thy files to pre-ingest for retrieval/context boosts
# d["PROVER_CONTEXT_FILES"] = _split_ws(os.environ.get("PROVER_CONTEXT_FILES", ""))

# def _join_prompts(system_prompt: str, user_prompt: str) -> str:
#     """Unify prompt formatting so all backends see the same text."""
#     return f"<<SYS>>\n{system_prompt}\n<</SYS>>\n\n{user_prompt}"


def ask_llm_to_complete(
    incomplete_proof: str, model: str, timeout: float, temperature: float = OLLAMA_TEMP
):
    logger.info("LLM to complete proof")
    prompt = COMPLETE_PROMPT + incomplete_proof
    logger.trace(f"LLM context:\n{prompt}")
    res = ollama_generate(prompt, model, timeout, temperature=temperature)
    return res.strip("```")


def ask_llm_to_complete_with_errors(
    incomplete_proof: str,
    proof_errors: List[Tuple[str, str]],
    model: str,
    timeout: float,
    temperature: float = OLLAMA_TEMP,
):
    logger.info("LLM to complete proof")
    attempt_str = "\n\n".join(
        "<<<PROOF\n"
        + i
        + "\nPROOF\n\n<<<ISABELLE_ERRORS (learn from Isabelle errors to correct mistakes)\n"
        + j
        + "\nISABELLE_ERRORS"
        for i, j in proof_errors
    )
    prompt = (
        COMPLETE_WITH_ERRORS_PROMPT
        + attempt_str
        + "\nINCOMPLETE PROOF:\n"
        + incomplete_proof
    )
    logger.trace(f"LLM context:\n{prompt}")
    res = ollama_generate(prompt, model, timeout, temperature=temperature)
    return res.strip("```")


def fix_errors(
    goal: str,
    proof_errors: List[Tuple[str, str]],
    model: str,
    timeout: float,
    temperature: float = OLLAMA_TEMP,
):
    logger.info(f"LLM to fix proof")
    attempt_str = "\n\n".join(
        "<<<PROOF\n"
        + i
        + "\nPROOF\n\n<<<ISABELLE_ERRORS (learn from Isabelle errors to correct mistakes)\n"
        + j
        + "\nISABELLE_ERRORS"
        for i, j in proof_errors
    )
    prompt = (
        ERROR_PROMPT.format(goal=goal) + "\nPRIOR FAILED ATTEMPTS\n\n" + attempt_str
    )
    logger.trace(f"LLM context:\n" + attempt_str)
    return ollama_generate(prompt, model, timeout, temperature=temperature)


def generate_whole_proof(
    goal: str, model: str, timeout: float, temperature: float = OLLAMA_TEMP
):
    logger.info(f"LLM to generate entire proof for {goal}")
    prompt = SKELETON_PROMPT.format(goal=goal)
    return ollama_generate(prompt, model, timeout, temperature=temperature)


def ollama_generate(
    prompt: str, model: str, timeout: float, *, temperature: float = OLLAMA_TEMP
) -> str:
    url = f"{OLLAMA_HOST.rstrip('/')}/api/generate"
    payload = {
        "model": model,
        "prompt": prompt,
        "temperature": float(temperature),
        "top_p": float(OLLAMA_TOP_P),
        "num_predict": int(OLLAMA_NUM_PREDICT),
        "stream": False,
    }
    logger.trace(f"calling url={url} model={model}:\n" + payload["prompt"])
    # print(f"call: ollama url={url} model={model}")
    # _log(f"call: ollama url={url} model={model}")
    # print('payload', payload)
    resp = _SESSION.post(url, json=payload, timeout=int(timeout))
    resp.raise_for_status()
    logger.trace(f"Ollama:\n{str(resp.json())}")
    return resp.json().get("response", "")
