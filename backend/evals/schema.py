"""Evaluation cases: what the customer says, and what a correct agent does."""

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, model_validator

from app.agent.refund.context import IntentKind

# What the graph ended with, as seen from outside (state + database).
Outcome = Literal[
    "answered",  # status / product / greeting: a reply, nothing written
    "asked_order_id",  # order-related, but no order code yet
    "not_found",  # no such order for this customer
    "refused",  # return not possible (not delivered, window passed)
    "auto_approved",  # small return approved, Posti code created
    "pending_admin",  # large return paused for an admin
    "cancelled",  # cancelled and refunded at once
    "cancellation_requested",  # cancelled, Posti intercept, refund later
    "kept",  # the customer said no to cancelling
    "cannot_cancel",  # delivered or already cancelled: not asked
]
Language = Literal["en", "fi", "sv"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a typo in the YAML is an error


class Turn(Strict):
    say: str | None = None  # a customer message
    confirm: bool | None = None  # the customer's yes/no to a confirmation question

    @model_validator(mode="after")
    def _exactly_one(self) -> "Turn":
        if (self.say is None) == (self.confirm is None):
            raise ValueError("a turn has either 'say' or 'confirm'")
        return self


class Expect(Strict):
    kind: IntentKind
    order_id: str | None = None
    outcome: Outcome
    language: Language = "en"
    reply_includes: list[str] = []
    reply_excludes: list[str] = []


class Case(Strict):
    id: str
    customer: str  # seeded customer email
    turns: list[Turn]
    expect: Expect


def load_cases(path: Path) -> list[Case]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    cases = [Case.model_validate(item) for item in raw]
    ids = [case.id for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("case ids must be unique")
    return cases
