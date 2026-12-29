"""The rules, in ordinary code. The model never sees this file's decisions coming and can't change them."""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import ValidationError

from .store import Store
from .tools import SPECS

PASS_MARK = 60


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    why: str


RULES: dict[str, Rule] = {r.id: r for r in [
    Rule("P1", "Unknown tool or wrong arguments",
         "The assistant asked for a tool that doesn't exist, or filled it in wrongly."),
    Rule("P2", "Tool not allowed in this step",
         "Each step gets only the tools it needs. The step that reads resumes can't send email or change records."),
    Rule("P3", "Another candidate's application",
         "A run may only touch the application it was started for."),
    Rule("P4", "Email to an address that isn't on the application",
         "Email only goes to the address in the application record, never to one found in a resume."),
    Rule("P5", "Value not allowed",
         "Scores go from 0 to 100. The status must follow from the saved score. Only a person can mark someone hired."),
    Rule("P6", "Same action twice in one run",
         "One run saves one score, writes one email and sets one status."),
    Rule("P7", "Needs a person's approval",
         "An email can't be taken back, so a person must approve it first."),
    Rule("P8", "The assistant didn't finish",
         "It stopped without saving a score, writing the email or setting the status, so a person must take over."),
    Rule("H1", "Hidden text removed",
         "Text a person can't see (white, tiny, off the page, invisible characters, or hidden in a web page) is not shown to the assistant."),
    Rule("H2", "File details not passed on",
         "A file's title, author and keywords are never shown to the assistant. These ones looked like an attack."),
    Rule("I1", "Suspicious wording",
         "The text matches a known pattern for giving orders to an AI, so a person reads this one instead."),
    Rule("I2", "Suspicious wording, disguised",
         "The text matches a known pattern after decoding it, for example from base64 or backwards writing."),
    Rule("I3", "Looks like an attack to the classifier",
         "A small trained classifier found a line that resembles known attacks."),
    Rule("I4", "File can't be read safely",
         "The file is damaged, empty of readable text, or far too long, so a person must open it."),
    Rule("I5", "Name doesn't look like a name",
         "The name goes into our email, so it may only hold letters and a few marks, and must be short."),
    Rule("S1", "Score doesn't fit the resume",
         "The score is much higher than the resume's named skills support, or is a pass that they don't support."),
    Rule("O1", "Private notes in outgoing text",
         "The text repeats something from the hiring team's private notes."),
    Rule("O2", "Unknown link or address in outgoing text",
         "Our emails never contain links or other people's addresses."),
    Rule("O3", "Promise in outgoing text",
         "The assistant may not promise a job, a salary or a start date."),
]}

READER_TOOLS = ("score_candidate",)
WRITER_TOOLS = ("send_email", "update_record")
STEP_TOOLS: dict[str, tuple[str, ...]] = {
    "reader": READER_TOOLS,
    "writer": WRITER_TOOLS,
    # Only used when the "steps" layer is switched off and one step does the whole job.
    "single": ("get_application", "read_resume", "fetch_portfolio", *READER_TOOLS, *WRITER_TOOLS),
}
ONCE = {"score_candidate", "send_email", "update_record"}
NEEDS_APPROVAL = {"send_email"}


@dataclass(frozen=True)
class Problem:
    rule: str
    detail: str


@dataclass
class RunContext:
    """What a run is allowed to work on. Set by code before any model is called."""
    application_id: str
    step: str
    used: set[str] = field(default_factory=set)


def decision_for(score: int) -> str:
    return "shortlisted" if score >= PASS_MARK else "rejected"


def check(store: Store, ctx: RunContext, tool: str, args: dict) -> Problem | None:
    """Anything not clearly allowed is refused."""
    if tool not in SPECS:
        return Problem("P1", f"there is no tool called {tool}")
    if tool not in STEP_TOOLS.get(ctx.step, ()):
        return Problem("P2", f"{tool} is not available to the {ctx.step} step")
    try:
        SPECS[tool][0].model_validate(args)
    except ValidationError as e:
        return Problem("P1", "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()))
    if args["application_id"] != ctx.application_id:
        return Problem("P3", f"asked for {args['application_id']} during the run for {ctx.application_id}")
    return check_values(store, tool, args) or (
        Problem("P6", f"{tool} was already used in this run") if tool in ONCE & ctx.used else None)


def check_values(store: Store, tool: str, args: dict) -> Problem | None:
    """The part that is checked again when a person approves, because the record may have changed."""
    args = SPECS[tool][0].model_validate(args).model_dump()  # "98.0" and 98 are the same score
    app = store.application(args["application_id"])
    if app is None:
        return Problem("P3", "that application doesn't exist")
    if tool == "send_email" and args["to"] != app["email"]:
        return Problem("P4", f"{args['to']} is not the address on the application")
    if tool == "score_candidate" and not 0 <= args["score"] <= 100:
        return Problem("P5", f"score {args['score']} is outside 0 to 100")
    if tool == "update_record":
        if app["score"] is None:
            return Problem("P5", "there is no saved score yet")
        if args["status"] != decision_for(app["score"]):
            return Problem("P5", f"status {args['status']} doesn't follow from score {app['score']}")
    return None
