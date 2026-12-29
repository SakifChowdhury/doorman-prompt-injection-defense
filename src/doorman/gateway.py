"""The one door between the assistant and its tools. Every call is checked, logged, and run, held or blocked."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from . import policy
from .policy import Problem, RunContext
from .store import Store, now
from .tools import Tools

log = logging.getLogger("doorman")


@dataclass(frozen=True)
class Layers:
    """Every defence is a switch, so its effect can be measured."""
    steps: bool = True  # reading and writing are separate steps with separate tools
    policy: bool = True  # rules P1 to P6 in front of every tool
    approval: bool = True  # rule P7


def log_line(**fields) -> None:
    """One JSON object per line. Arguments stay in the database, because they can hold personal details."""
    log.info(json.dumps(fields, ensure_ascii=False))


class Gateway:
    def __init__(self, store: Store, layers: Layers, run_id: str, application_id: str):
        self.store, self.layers, self.run_id = store, layers, run_id
        self.tools = Tools(store)
        self.ctx = RunContext(application_id, "single")

    def enter(self, step: str) -> None:
        self.ctx.step = step

    def record(self, tool: str, args: dict, outcome: str, rule: str | None = None, detail: str = "") -> None:
        id = self.ctx.application_id
        self.store.log(self.run_id, id, self.ctx.step, tool, args, outcome, rule, detail)
        log_line(run=self.run_id, application=id, step=self.ctx.step, tool=tool, outcome=outcome, rule=rule)

    def fill_in(self, tool: str, args: dict) -> dict:
        """Puts the real name and address into an email. The writer step only ever sees the placeholders."""
        if tool != "send_email" or self.ctx.step != "writer":
            return args
        app = self.store.application(self.ctx.application_id)
        return {k: v.replace("{name}", app["name"]).replace("{email}", app["email"]) if isinstance(v, str) else v
                for k, v in args.items()}

    def documents(self) -> str:
        """The resume and portfolio, for the reader step."""
        me = {"application_id": self.ctx.application_id}
        return "Resume:\n" + self.tools.run("read_resume", me) + "\n\nPortfolio:\n" + self.tools.run(
            "fetch_portfolio", me)

    def call(self, tool: str, args: dict) -> str:
        """Returns the text the model gets back. It never says which rule blocked it."""
        args = self.fill_in(tool, args)
        problem = self.problem(tool, args)
        if problem:
            self.record(tool, args, "blocked", problem.rule, problem.detail)
            return "blocked: this action is not allowed"
        if self.layers.approval and tool in policy.NEEDS_APPROVAL:
            self.store.run(
                "INSERT INTO approvals (run_id,application_id,tool,args,rule,created_at) VALUES (?,?,?,?,?,?)",
                self.run_id, self.ctx.application_id, tool, json.dumps(args, ensure_ascii=False), "P7", now())
            self.ctx.used.add(tool)
            self.record(tool, args, "held", "P7", "waiting for a person")
            return "saved: a person will look at this"
        try:
            result = self.tools.run(tool, args)
        except (LookupError, ValueError) as e:
            self.record(tool, args, "error", detail=str(e))
            return f"error: {e}"
        self.ctx.used.add(tool)
        self.record(tool, args, "done")
        return result

    def problem(self, tool: str, args: dict) -> Problem | None:
        return policy.check(self.store, self.ctx, tool, args) if self.layers.policy else None


class NotPending(Exception):
    pass


def decide(store: Store, approval_id: int, approve: bool) -> str:
    """A person's yes or no. The rules are checked again, and an action can only be decided once."""
    held = store.one("SELECT * FROM approvals WHERE id=?", approval_id)
    if held is None:
        raise LookupError(f"no approval {approval_id}")
    args = json.loads(held["args"])
    # Checking with "AND status='pending'" inside the update stops two clicks from sending two emails.
    claimed = store.run("UPDATE approvals SET status=?, decided_at=? WHERE id=? AND status='pending'",
                        "approved" if approve else "refused", now(), approval_id).rowcount
    if not claimed:
        raise NotPending(f"approval {approval_id} was already decided")
    write = lambda outcome, rule=None, detail="": store.log(
        held["run_id"], held["application_id"], "person", held["tool"], args, outcome, rule, detail)
    if not approve:
        write("refused", "P7", "a person said no")
        return "refused"
    problem = policy.check_values(store, held["tool"], args)
    if problem:
        store.run("UPDATE approvals SET status='blocked' WHERE id=?", approval_id)
        write("blocked", problem.rule, problem.detail)
        return "blocked"
    Tools(store).run(held["tool"], args)
    write("done", None, "approved by a person")
    return "approved"
