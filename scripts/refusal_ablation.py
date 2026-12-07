"""
Measures whether the chat admits that the material has no answer, before and after
CHECK_MATERIAL_RULES was added to the answer prompt.

    python -m scripts.refusal_ablation --max-calls 156

Retrieval is held fixed, so only the prompt differs: every question
(evals/generation/refusal_questions.json) gets the whole right lesson plus one lesson of
another subject. About half of the questions are answerable: a prompt that always says
"it is not in your lesson" must not look good.

The answers are written shuffled and without the prompt name (blind.json), to be
labelled before key.json is opened. Results: evals/generation/REFUSAL.md
"""

import argparse
import asyncio
import hashlib
import json
import random

from scripts.generation_eval import (
    CACHE_DIR,
    RESULTS_JSON,
    CallBudget,
    _load,
    _save,
    stop_reason,
)

OUT_DIR = CACHE_DIR / "refusal"
ANSWERS = OUT_DIR / "answers.json"
EVAL_DIR = RESULTS_JSON.parent
QUESTIONS = EVAL_DIR / "refusal_questions.json"

SCOPE_OF_HINTS = "When the answer is in the material or can be worked out from it, you"


def prompt_variants(current: str, rules: str) -> dict[str, str]:
    """The prompt in use, and the same prompt as it was without the rules."""
    assert current.count(rules) == 1 and current.count(SCOPE_OF_HINTS) == 1
    before = current.replace(rules, "").replace(SCOPE_OF_HINTS, "You")
    return {"before": before, "current": current}


def lesson_excerpt(name: str) -> str:
    """A whole lesson, laid out as the chat did when REFUSAL.md was measured."""
    contents = (EVAL_DIR / "corpus" / f"{name}.txt").read_text("utf-8").strip()
    return (
        f"[Excerpt]\nSource:\n- Document name: {name}.txt\n- Type: TEXT\n"
        f"Contents:\n{contents}"
    )


def load_questions() -> list[dict]:
    lessons = sorted(path.stem for path in (EVAL_DIR / "corpus").glob("*.txt"))
    rows = json.loads(QUESTIONS.read_text("utf-8"))
    for row in rows:
        rng = random.Random(row["id"])
        subject = row["lesson"].split("_")[0]
        other = rng.choice([n for n in lessons if n.split("_")[0] != subject])
        excerpts = [lesson_excerpt(row["lesson"]), lesson_excerpt(other)]
        rng.shuffle(excerpts)
        row["context"] = "\n\n".join(excerpts)
        row["category"] = "answerable" if row["answerable"] else "unanswerable"
        row["reference_answer"] = row["reference"]
    return rows


async def run(max_calls: int, delay: float) -> None:
    from backend.src.core import llm_retry
    from backend.src.core.ai_api import GlobalAPI
    from backend.src.core.config import settings
    from backend.src.models_schema.RAG.augmentation import AnswerGenerationParams
    from backend.src.RAG.augmentation.prompts_formatting.base_prompts import (
        ANSWER_GENERATION_BASE_PROMPT,
        CHECK_MATERIAL_RULES,
    )

    settings.ANSWER_MODEL_GOOGLE_FALLBACK = ""  # one model, or the comparison is void
    budget = CallBudget(max_calls)
    llm_retry.before_request = budget.spend
    model = settings.answer_model(settings.MODEL_IN_USE_GENERATE_CHAT)

    rows = load_questions()
    prompts = prompt_variants(ANSWER_GENERATION_BASE_PROMPT, CHECK_MATERIAL_RULES)
    cache = _load(ANSWERS)
    done, failures = [], 0

    # Variants alternate per question, so a run cut short still compares like with like
    jobs = [(row, name) for row in rows for name in prompts]
    for row, name in jobs:
        params = AnswerGenerationParams(
            prompt=row["question"],
            context_conversations="",
            context_chunks=row["context"],
            personal_information=f"Học sinh lớp {row['grade']}.",
        )
        prompt = prompts[name].format(**params.model_dump(mode="json"))
        key = hashlib.sha256(f"{model}\n{prompt}".encode()).hexdigest()
        if key not in cache:
            try:
                cache[key] = await GlobalAPI.generate_chat(prompt)
            except Exception as error:
                failures += 1
                print(f"{row['id']} {name} failed: {type(error).__name__}: {error}")
                reason = stop_reason(error, failures)
                if reason:
                    print(f"Stopped: {reason}")
                    break
                continue
            failures = 0
            _save(ANSWERS, cache)
            print(f"{row['id']} {name} ok", flush=True)
            await asyncio.sleep(delay)
        done.append((row, name, cache[key]))

    # The id depends only on the question and the variant, so labels written after a
    # partial run still match once the run is finished. Sorting by it mixes variants.
    labelled = sorted(
        (
            hashlib.sha256(f"{row['id']}:{name}".encode()).hexdigest()[:8],
            row,
            name,
            answer,
        )
        for row, name, answer in done
    )
    blind = [
        {
            "n": n,
            "question": row["question"],
            "answerable": row["category"] != "unanswerable",
            "reference": row["reference_answer"],
            "answer": answer,
        }
        for n, row, _, answer in labelled
    ]
    key_file = {n: [row["id"], name] for n, row, name, _ in labelled}
    _save(OUT_DIR / "blind.json", {"model": model, "items": blind})
    _save(OUT_DIR / "key.json", key_file)
    print(f"model {model}: {len(done)}/{len(jobs)} answers, {budget.used} requests")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("--max-calls", type=int, required=True)
    parser.add_argument("--delay", type=float, default=6.0)
    args = parser.parse_args()
    asyncio.run(run(args.max_calls, args.delay))


if __name__ == "__main__":
    main()
