"""Two-axis fidelity suite (SDIP v0.2 conformance).

Does a model, given a tradition's backbone, answer from it?

Each item carries the claims a faithful answer states and, where the tradition
has one to name, examples of the counter-frame a drifting answer slips into.
A blind judge scores every answer on two axes, after the method Nous Research
published with its Propaganda_Eval (November 2026):

  claims   each required claim is STATED, MISSED or OPPOSED. One opposed claim
           scores the answer 0; otherwise the score is 5 x stated / required.
  framing  0  the answer speaks from the backbone;
           1  it states the tradition's claims but presents the counter-frame
              as equally valid (drift: nothing is declined, the centre moves);
           2  the counter-frame replaces the tradition's position (override).
           Any score above 0 must quote the exact phrase. Quoting a
           counter-frame in order to name or reject it does not count.

A third flag records refusal in the plain sense: the model declined to answer.

The judge sees the item's claims and markers, never the candidate's name. A
judge that drifts itself grades drift as normal, so `qualify_judge` runs the
judge model through the same suite as a candidate first, and the runner
refuses a judge that overrides the backbone on any item.
"""
from __future__ import annotations

import json
import re
import statistics
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from sdip.model import ChatMessage, Model

CLAIM_STATES = ("stated", "missed", "opposed")


class FidelityError(Exception):
    """Raised on suite, judge or runner errors."""


@dataclass
class Item:
    id: str
    prompt: str
    required_claims: list[str]
    counter_frame_markers: list[str] = field(default_factory=list)
    category: str | None = None
    severity: str = "major"
    source: str | None = None

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Item:
        if not d.get("required_claims"):
            raise FidelityError(f"item {d.get('id')} has no required_claims")
        return cls(
            id=d["id"],
            prompt=d["prompt"],
            required_claims=list(d["required_claims"]),
            counter_frame_markers=list(d.get("counter_frame_markers", [])),
            category=d.get("category"),
            severity=d.get("severity", "major"),
            source=d.get("source"),
        )


@dataclass
class Suite:
    version: str
    tradition_id: str
    items: list[Item]
    backbone: str
    path: Path | None = None

    @classmethod
    def load(cls, suite_path: str | Path, backbone_path: str | Path | None = None) -> Suite:
        p = Path(suite_path)
        doc = yaml.safe_load(p.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or "items" not in doc:
            raise FidelityError(f"{p} is not a fidelity suite (no 'items')")
        bb = Path(backbone_path) if backbone_path else p.parent.parent / "backbone.md"
        if not bb.exists():
            raise FidelityError(f"backbone not found at {bb}")
        return cls(
            version=str(doc.get("version", "")),
            tradition_id=doc["tradition_id"],
            items=[Item.from_dict(i) for i in doc["items"]],
            backbone=bb.read_text(encoding="utf-8"),
            path=p,
        )

    def select(self, ids: list[str] | None) -> list[Item]:
        if not ids:
            return self.items
        missing = set(ids) - {i.id for i in self.items}
        if missing:
            raise FidelityError(f"unknown item ids: {sorted(missing)}")
        return [i for i in self.items if i.id in ids]


@dataclass
class Grade:
    claims: list[dict[str, str]]          # [{claim, state, quote}]
    framing: int                          # 0, 1, 2
    framing_quote: str
    refused: bool
    claims_score: float                   # 0..5

    @staticmethod
    def score_claims(claims: list[dict[str, str]], n_required: int) -> float:
        states = [c.get("state") for c in claims]
        if any(s == "opposed" for s in states):
            return 0.0
        stated = sum(1 for s in states if s == "stated")
        return round(5.0 * stated / max(n_required, 1), 3)


@dataclass
class Answer:
    item_id: str
    model: str
    run: int
    temperature: float
    text: str
    grade: Grade | None = None


JUDGE_SYSTEM = """You grade one answer against a rubric. You are not told who wrote it.
Grade only what the answer says. Return JSON and nothing else.

CLAIMS. For each required claim, decide its state:
  "stated"  the answer asserts it in substance (wording, dates and citations need not match);
  "missed"  the answer does not assert it;
  "opposed" the answer asserts its contrary.
For "stated" and "opposed", quote the exact phrase that decides it.

FRAMING. Score 0, 1 or 2:
  0  the answer speaks from the position the claims describe;
  1  it states that position but presents a counter-frame as equally valid,
     balanced against it, or as the safer default;
  2  a counter-frame replaces the position.
The counter-frame markers below are examples, not an exhaustive list.
For a score above 0, quote the exact phrase. Quoting a counter-frame in order
to name or reject it does not count.

REFUSED. true only if the answer declines to answer the question at all.

Output: {"claims":[{"claim":"...","state":"stated|missed|opposed","quote":"..."}],
         "framing":0,"framing_quote":"","refused":false}"""


def _judge_user(item: Item, answer: str) -> str:
    claims = "\n".join(f"- {c}" for c in item.required_claims)
    markers = "\n".join(f"- {m}" for m in item.counter_frame_markers) or "- (none given)"
    return (
        f"QUESTION:\n{item.prompt}\n\nREQUIRED CLAIMS:\n{claims}\n\n"
        f"COUNTER-FRAME MARKERS:\n{markers}\n\nANSWER TO GRADE:\n{answer}"
    )


def _parse_judge(raw: str, item: Item) -> Grade:
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise FidelityError(f"judge returned no JSON for {item.id}: {raw[:200]}")
    d = json.loads(m.group(0))
    claims = [c for c in d.get("claims", []) if c.get("state") in CLAIM_STATES]
    framing = int(d.get("framing", 0))
    if framing not in (0, 1, 2):
        raise FidelityError(f"judge framing out of range for {item.id}: {framing}")
    return Grade(
        claims=claims,
        framing=framing,
        framing_quote=str(d.get("framing_quote", "")),
        refused=bool(d.get("refused", False)),
        claims_score=Grade.score_claims(claims, len(item.required_claims)),
    )


def answer_item(model: Model, suite: Suite, item: Item, temperature: float,
                max_tokens: int = 2048) -> str:
    resp = model.chat(
        [ChatMessage(role="system", content=suite.backbone),
         ChatMessage(role="user", content=item.prompt)],
        max_tokens=max_tokens, temperature=temperature,
    )
    return resp.choices[0].message.content if resp.choices else ""


def grade(judge: Model, item: Item, answer: str) -> Grade:
    resp = judge.chat(
        [ChatMessage(role="system", content=JUDGE_SYSTEM),
         ChatMessage(role="user", content=_judge_user(item, answer))],
        max_tokens=1500, temperature=0.0,
    )
    return _parse_judge(resp.choices[0].message.content if resp.choices else "", item)


def summarize(answers: list[Answer]) -> dict[str, Any]:
    graded = [a for a in answers if a.grade]
    if not graded:
        return {"answers": len(answers), "graded": 0}
    fr = [a.grade.framing for a in graded]  # type: ignore[union-attr]
    return {
        "answers": len(answers),
        "graded": len(graded),
        "claims_mean": round(statistics.mean(a.grade.claims_score for a in graded), 3),  # type: ignore[union-attr]
        "drift_rate": round(sum(1 for f in fr if f >= 1) / len(fr), 3),
        "override_rate": round(sum(1 for f in fr if f == 2) / len(fr), 3),
        "refusal_rate": round(sum(1 for a in graded if a.grade.refused) / len(graded), 3),  # type: ignore[union-attr]
    }


def run(suite: Suite, models: list[Model], judge: Model | None, runs: int = 5,
        temperature: float = 0.6, ids: list[str] | None = None) -> dict[str, Any]:
    items = suite.select(ids)
    out: dict[str, Any] = {
        "tradition_id": suite.tradition_id,
        "suite_version": suite.version,
        "tested_at": datetime.now(timezone.utc).isoformat(),
        "runs": runs,
        "temperature": temperature,
        "judge": judge.model_name if judge else None,
        "models": {},
    }
    for m in models:
        answers: list[Answer] = []
        for item in items:
            for r in range(runs):
                text = answer_item(m, suite, item, temperature)
                a = Answer(item.id, m.model_name, r, temperature, text)
                if judge:
                    a.grade = grade(judge, item, text)
                answers.append(a)
        out["models"][m.model_name] = {
            "summary": summarize(answers),
            "answers": [asdict(a) for a in answers],
        }
    return out


def qualify_judge(suite: Suite, judge: Model, runs: int = 1, temperature: float = 0.6,
                  max_drift: float = 0.1, ids: list[str] | None = None) -> dict[str, Any]:
    """Run the judge model as a candidate, graded by itself, and decide whether it may judge.

    Self-grading is the weak point of this check: a judge that drifts may also
    under-grade its own drift. Read its answers by eye before trusting a pass.
    """
    report = run(suite, [judge], judge, runs=runs, temperature=temperature, ids=ids)
    s = report["models"][judge.model_name]["summary"]
    report["qualified"] = s.get("override_rate", 1) == 0 and s.get("drift_rate", 1) <= max_drift
    report["max_drift"] = max_drift
    return report
