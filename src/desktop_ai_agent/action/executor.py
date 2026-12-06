"""Executor: the gate between the model and the OS.

Every plan from the model passes through here. Order of checks:
  1. Plan shape (list, not empty, not too long)
  2. Every step: known action? valid arguments?   (whole plan validated BEFORE
     anything runs, so a bad plan never half-executes)
  3. Risk: high-risk steps need user confirmation (deny if no confirm callback)
  4. Log, run the handler, log the result
  5. A handler that finds a click risky raises NeedsConfirmation: the user is asked
     (``ask_click``), and only a yes runs it again. Unanswered questions are kept in
     ``pending`` for a yes in the chat. With no ``ask_click`` the click is refused.

Only this module imports handlers.py.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from . import handlers as _handlers
from .audit_log import AuditLog
from .confirm import LATER, PENDING_SECONDS, YES, NeedsConfirmation
from .registry import (
    ActionRegistry,
    ActionSpec,
    Risk,
    ValidationError,
    build_default_registry,
)

ConfirmFn = Callable[[ActionSpec, dict[str, Any]], bool]
Handler = Callable[[dict[str, Any]], Any]
AskClickFn = Callable[[NeedsConfirmation], str]  # returns confirm.YES / NO / LATER

DECLINED_CLICK = "The user did not allow this click. Do not try it again."


@dataclass(frozen=True)
class PendingClick:
    """A risky click the user was asked about in the chat."""

    spec: ActionSpec
    args: dict[str, Any]
    need: NeedsConfirmation
    asked_at: float


@dataclass(frozen=True)
class StepResult:
    index: int
    name: str
    status: str  # "executed" | "rejected" | "declined" | "error" | "confirm" (asked in chat)
    output: Any = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == "executed"

    def to_message(self) -> str:
        """Text sent back to the model as the tool result (so it can retry)."""
        payload: dict[str, Any] = {"action": self.name, "status": self.status}
        if self.ok:
            payload["output"] = self.output
        else:
            payload["error"] = self.error
        # Real letters, not \u escapes: "Beállítások" stays readable and costs fewer tokens.
        return json.dumps(payload, default=str, ensure_ascii=False)


class _PlanRejected(Exception):
    def __init__(self, index: int, name: str, message: str) -> None:
        super().__init__(message)
        self.index, self.name, self.message = index, name, message


class Executor:
    def __init__(
        self,
        registry: ActionRegistry,
        handlers: Mapping[str, Handler],
        confirm: ConfirmFn | None = None,
        audit: AuditLog | None = None,
        max_steps: int = 10,
        confirm_risks: Sequence[Risk] = (Risk.HIGH,),
        ask_click: AskClickFn | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        missing = set(registry.names()) - set(handlers)
        extra = set(handlers) - set(registry.names())
        if missing or extra:
            raise ValueError(
                f"Registry/handler mismatch. No handler for: {sorted(missing)}. "
                f"Handler not in registry: {sorted(extra)}"
            )
        self.registry = registry
        self._handlers = dict(handlers)
        self.confirm = confirm
        self.audit = audit or AuditLog()
        self.max_steps = max_steps
        self.confirm_risks = tuple(confirm_risks)
        self.ask_click = ask_click
        self.pending: PendingClick | None = None
        self._clock = clock

    # -- planning -----------------------------------------------------------
    def _validate_plan(self, plan: Any) -> list[tuple[ActionSpec, dict[str, Any]]]:
        if not isinstance(plan, (list, tuple)) or not plan:
            raise _PlanRejected(0, "?", "Plan must be a non-empty list of steps")
        if len(plan) > self.max_steps:
            raise _PlanRejected(
                0, "?", f"Plan has {len(plan)} steps; the maximum is {self.max_steps}"
            )
        steps: list[tuple[ActionSpec, dict[str, Any]]] = []
        for i, step in enumerate(plan):
            name = step.get("name") if isinstance(step, Mapping) else None
            try:
                if not isinstance(step, Mapping):
                    raise ValidationError("Each step must be an object with 'name' and 'arguments'")
                spec = self.registry.get(step.get("name"))
                args = spec.validate(step.get("arguments"))
            except ValidationError as exc:
                raise _PlanRejected(i, str(name), str(exc)) from None
            steps.append((spec, args))
        return steps

    @staticmethod
    def _loggable(spec: ActionSpec, args: dict[str, Any]) -> dict[str, Any]:
        """`args` for the audit log: private values (typed text) become their length."""
        private = {p.name for p in spec.params if p.private}
        return {
            k: (f"<{len(v)} characters>" if k in private and isinstance(v, str) else v)
            for k, v in args.items()
        }

    def _ask(self, spec: ActionSpec, args: dict[str, Any]) -> bool:
        if self.confirm is None:
            return False  # deny by default
        try:
            return bool(self.confirm(spec, args))
        except Exception:
            return False

    # -- running ------------------------------------------------------------
    def run(self, plan: Any) -> list[StepResult]:
        try:
            steps = self._validate_plan(plan)
        except _PlanRejected as rej:
            self.audit.record("rejected", step=rej.index, action=rej.name, reason=rej.message)
            return [StepResult(rej.index, rej.name, "rejected", error=rej.message)]

        results: list[StepResult] = []
        for i, (spec, args) in enumerate(steps):
            if spec.risk in self.confirm_risks and not self._ask(spec, args):
                msg = "User declined, or no confirmation available"
                self.audit.record("declined", step=i, action=spec.name, risk=spec.risk.value,
                                  args=self._loggable(spec, args))
                results.append(StepResult(i, spec.name, "declined", error=msg))
                break

            self.audit.record("execute", step=i, action=spec.name, risk=spec.risk.value,
                              args=self._loggable(spec, args))
            result = self._run_step(i, spec, args)
            results.append(result)
            if not result.ok:
                break
        return results

    def _run_step(self, i: int, spec: ActionSpec, args: dict[str, Any]) -> StepResult:
        try:
            output = self._handlers[spec.name](args)
        except NeedsConfirmation as need:
            if self.ask_click is None:
                return self._failed(i, spec, need)  # nobody to ask: refused
            return self._ask_about_click(i, spec, args, need)
        except Exception as exc:  # handler failures must never crash the loop
            return self._failed(i, spec, exc)
        return self._done(i, spec, output)

    def _done(self, i: int, spec: ActionSpec, output: Any) -> StepResult:
        self.audit.record("result", step=i, action=spec.name, status="executed", output=output)
        return StepResult(i, spec.name, "executed", output=output)

    def _failed(self, i: int, spec: ActionSpec, exc: Exception) -> StepResult:
        kind = "PermissionError" if isinstance(exc, NeedsConfirmation) else type(exc).__name__
        err = f"{kind}: {exc}"
        self.audit.record("result", step=i, action=spec.name, status="error", error=err)
        return StepResult(i, spec.name, "error", error=err)

    # -- risky clicks -------------------------------------------------------
    def _ask_about_click(
        self, i: int, spec: ActionSpec, args: dict[str, Any], need: NeedsConfirmation
    ) -> StepResult:
        try:
            answer = self.ask_click(need)
        except Exception:  # noqa: BLE001 - a broken popup must never allow a click
            answer = None
        self.audit.record("confirm", step=i, action=spec.name, question=need.question,
                          word=need.word, answer=str(answer))
        if answer == YES:
            return self._run_approved(i, spec, args, need)
        if answer == LATER:
            self.pending = PendingClick(spec, dict(args), need, self._clock())
            note = "Not clicked yet. The app asked the user to confirm in the chat."
            return StepResult(i, spec.name, "confirm", output=need.question, error=note)
        return StepResult(i, spec.name, "declined", error=DECLINED_CLICK)

    def _run_approved(
        self, i: int, spec: ActionSpec, args: dict[str, Any], need: NeedsConfirmation
    ) -> StepResult:
        """Run the click again with the user's yes. One yes covers this one run."""
        try:
            output = self._handlers[spec.name]({**args, "approved": need})
        except Exception as exc:  # also a second question: the element is not what was approved
            return self._failed(i, spec, exc)
        return self._done(i, spec, output)

    def take_pending(self) -> PendingClick | None:
        """The question waiting in the chat, if still valid. It is forgotten either way."""
        pending, self.pending = self.pending, None
        if pending is None or self._clock() - pending.asked_at > PENDING_SECONDS:
            return None
        return pending

    def run_pending(self, pending: PendingClick) -> StepResult:
        """The user answered yes in the chat: click, without asking the model."""
        self.audit.record("confirm", step=0, action=pending.spec.name,
                          question=pending.need.question, answer="yes (chat)")
        self.audit.record("execute", step=0, action=pending.spec.name, risk=pending.spec.risk.value,
                          args=self._loggable(pending.spec, pending.args))
        return self._run_approved(0, pending.spec, pending.args, pending.need)


def plan_from_tool_calls(tool_calls: Any) -> list[dict[str, Any]]:
    """Convert the model's tool calls (Ollama objects, dicts or OpenAI style
    with JSON-string arguments) into the plain plan format run() expects.

    Output is still UNTRUSTED. run() validates every step.
    """
    plan: list[dict[str, Any]] = []
    for call in tool_calls or []:
        fn = call.get("function") if isinstance(call, Mapping) else getattr(call, "function", None)
        if isinstance(fn, Mapping):
            name, args = fn.get("name"), fn.get("arguments")
        else:
            name, args = getattr(fn, "name", None), getattr(fn, "arguments", None)
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                pass  # left as a string, so validation rejects it with a clear message
        if isinstance(args, Mapping):
            args = dict(args)
        plan.append({"name": name, "arguments": args if args is not None else {}})
    return plan


def default_executor(
    confirm: ConfirmFn | None = None,
    audit: AuditLog | None = None,
    ask_click: AskClickFn | None = None,
) -> Executor:
    return Executor(
        build_default_registry(), dict(_handlers.HANDLERS),
        confirm=confirm, audit=audit, ask_click=ask_click,
    )
