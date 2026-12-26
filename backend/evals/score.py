"""Score a run of the evaluation cases: what the agent did vs what the case expects.

uv run python -m evals.score                          # the latest run
uv run python -m evals.score evals/results/<file>.json
"""

import json
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evals.schema import Case, Outcome, load_cases

EVALS_DIR = Path(__file__).resolve().parent
ORDER_KINDS = {"order_status", "return", "cancel"}

# Tiny word lists: enough to tell our three languages apart in a short reply.
LANGUAGE_WORDS = {
    "en": {"the", "your", "is", "and", "order", "you", "of"},
    "fi": {"on", "ja", "tilaus", "tilauksesi", "sinun", "että", "kanssa"},
    "sv": {"och", "din", "är", "beställning", "att", "för", "du"},
}


def normalize(text: str) -> str:
    """Fold Unicode look-alikes: LLMs often write non-breaking hyphens and spaces."""
    text = unicodedata.normalize("NFKC", text)
    for dash in ("\u2010", "\u2011", "\u2012", "\u2013", "\u2014"):
        text = text.replace(dash, "-")
    return text.replace("\u00a0", " ").casefold()


def derive_outcome(obs: dict[str, Any]) -> Outcome | None:
    """What the graph ended with, from the state and the database. None if the case crashed."""
    if obs["error"]:
        return None
    if obs["paused_at"] == "wait_for_decision":
        return "pending_admin"
    if obs["cancel_result"] == "cancelled":
        return "cancelled"
    if obs["cancel_result"] == "cancellation_requested":
        return "cancellation_requested"
    if obs["cancel_confirmed"] is False:
        return "kept"
    if obs["approval_status"] == "auto_approved":
        return "auto_approved"
    if obs["kind"] in ORDER_KINDS and not obs["order_id"]:
        return "asked_order_id"
    if obs["order_id"] and not obs["order_found"] and obs["kind"] in ORDER_KINDS:
        return "not_found"
    if obs["eligible"] is False:
        return "refused"
    if obs["kind"] == "cancel" and obs["order_found"]:
        return "cannot_cancel"
    return "answered"


def guess_language(reply: str) -> str | None:
    words = set(normalize(reply).replace(".", " ").replace(",", " ").split())
    hits = {lang: len(words & vocabulary) for lang, vocabulary in LANGUAGE_WORDS.items()}
    best = max(hits, key=lambda lang: hits[lang])
    return best if hits[best] > 0 else None


@dataclass
class Score:
    case_id: str
    failures: list[str] = field(default_factory=list)
    checks: dict[str, bool] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return not self.failures


def score_case(case: Case, obs: dict[str, Any]) -> Score:
    expect = case.expect
    score = Score(case.id)
    if obs["error"]:
        score.failures.append(f"error: {obs['error']}")
        score.checks = {"intent": False, "outcome": False, "reply": False, "language": False}
        return score

    intent_ok = obs["kind"] == expect.kind and (obs["order_id"] or None) == expect.order_id
    if not intent_ok:
        score.failures.append(
            f"intent: got {obs['kind']}/{obs['order_id']}, want {expect.kind}/{expect.order_id}"
        )

    outcome = derive_outcome(obs)
    outcome_ok = outcome == expect.outcome
    if not outcome_ok:
        score.failures.append(f"outcome: got {outcome}, want {expect.outcome}")

    reply = normalize(obs["reply"])
    missing = [t for t in expect.reply_includes if normalize(t) not in reply]
    forbidden = [t for t in expect.reply_excludes if normalize(t) in reply]
    reply_ok = not missing and not forbidden
    if missing:
        score.failures.append(f"reply is missing {missing}")
    if forbidden:
        score.failures.append(f"reply contains {forbidden}")

    language = guess_language(obs["reply"]) if obs["reply"] else expect.language
    language_ok = language == expect.language  # no reply (paused graph): nothing to judge
    if not language_ok:
        score.failures.append(f"language: got {language}, want {expect.language}")

    score.checks = {
        "intent": intent_ok,
        "outcome": outcome_ok,
        "reply": reply_ok,
        "language": language_ok,
    }
    return score


def report(scores: list[Score]) -> str:
    lines = []
    for score in scores:
        mark = "PASS" if score.passed else "FAIL"
        lines.append(f"{mark}  {score.case_id}")
        lines.extend(f"      - {failure}" for failure in score.failures)
    total = len(scores)
    lines.append("")
    for check in ("intent", "outcome", "reply", "language"):
        ok = sum(score.checks[check] for score in scores)
        lines.append(f"{check:<9} {ok:>2}/{total}  {ok / total:.0%}")
    passed = sum(score.passed for score in scores)
    lines.append(f"{'cases':<9} {passed:>2}/{total}  {passed / total:.0%}")
    return "\n".join(lines)


def latest_run() -> Path:
    runs = sorted((EVALS_DIR / "results").glob("*-raw.json"))
    if not runs:
        sys.exit("No runs yet: uv run python -m scripts.run_evals")
    return runs[-1]


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else latest_run()
    observations = {o["case_id"]: o for o in json.loads(path.read_text(encoding="utf-8"))}
    cases = [case for case in load_cases(EVALS_DIR / "cases.yaml") if case.id in observations]
    scores = [score_case(case, observations[case.id]) for case in cases]
    print(f"Run: {path.name}\n")
    print(report(scores))


if __name__ == "__main__":
    main()
