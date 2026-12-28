"""I4: the ai_reservation family runtime. Modern AI operations run through Phase 12.

An AI operation's context is the organization whose work it is (D4, and the I1
dispatch contract): a chat turn's project organization, else the member's context
organization. ``billing_cutover.modern_context(family="ai_reservation", ...)``
decides the handler:

* ``None``: a legacy organization; the legacy credit path answers, unchanged
  (OD-1 Option C);
* a ``ModernContext``: this module answers;
* ``BillingFamilyDisabledError``: a modern organization with the family off;
  nobody answers, and the operation is refused before any provider call.

A modern operation is one ``AIOperation`` row (claim version
``MODERN_TURN_LIFECYCLE_VERSION``, D-2) that Phase 12 authorizes for the
organization's billing account and the reliable-delivery worker (I3) runs:
heartbeat, persist-then-settle, and recovery. Every provider request the
operation's generation makes is reported to Phase 12 through the provider call
observer (``Phase12CallRecorder``): checked before it is sent and recorded after
it ends. Nothing here charges in a request transaction, so a rollback inside
generation cannot add or lose credits (F4), an unsaved reply is never charged
(F2), and a dropped connection neither strands nor charges a reservation (F3).
"""

import contextvars
import hashlib
import math
import uuid
from datetime import datetime, timezone

from .ai_audit import MODERN_TURN_LIFECYCLE_VERSION
from .models import AIOperation


ROUTER_VERSION = "jaspen.ai.modern.v1"
POLICY_VERSION = "phase12"
CHARS_PER_TOKEN_BOUND = 2  # a conservative input bound: real prompts run near four characters per token
# Keep request polling below the approved 180-second staging request timeout.
MAX_STAGING_WAIT_SECONDS = 165
SETTLEMENT_MARGIN_SECONDS = 15


class ModernOperationRefused(RuntimeError):
    """A modern operation could not start; ``code`` is operational, never customer wording."""

    def __init__(self, code, detail=None, *, billing_context=None, required_credits=None, available_credits=None):
        super().__init__(detail or code)
        self.code = code
        self.billing_context = billing_context
        # A credit refusal's facts in ledger units, for the customer's message: what this request needed and
        # what the member could spend. Never provider costs.
        self.required_credits = required_credits
        self.available_credits = available_credits


def credit_stop_of(exc):
    """The stop in ``exc`` (or what it was raised from) because the account could not pay for the call, or None.

    Its ``required_credits`` and ``available_credits`` (ledger units, either may be None) are the facts for
    the customer's out-of-credits answer.
    """
    from .billing_ai_operations import OperationCreditLimitError

    seen = exc
    for _depth in range(5):
        if seen is None:
            return None
        if isinstance(seen, OperationCreditLimitError) or (
                isinstance(seen, ModernOperationRefused) and seen.code == "credit_exhausted"):
            return seen
        seen = seen.__cause__ or seen.__context__
    return None


def is_credit_stop(exc):
    """Whether ``exc`` (or what it was raised from) is a stop because the account could not pay for the call."""
    return credit_stop_of(exc) is not None


def input_token_bound(input_characters):
    """A deterministic upper bound on a request's input tokens from its prompt characters."""
    return max(1, math.ceil(int(input_characters or 0) / CHARS_PER_TOKEN_BOUND))


def _router_mode():
    from flask import current_app, has_app_context

    from .ai_governance import router_mode

    return router_mode(current_app.config if has_app_context() else None)


def claim_modern_operation(session, *, user_id, organization_id, operation_type, thread_id=None, route=None,
                           streaming=None, idempotency_key=None, request_fingerprint=None, prompt_family=None):
    """The durable ``AIOperation`` a modern operation is authorized and delivered under. The caller commits."""
    lifecycle = {
        "version": MODERN_TURN_LIFECYCLE_VERSION, "route": route, "streaming": streaming,
        "claimed_at": datetime.now(timezone.utc).isoformat(), "prompt_family": prompt_family,
    }
    operation = AIOperation(
        id=str(uuid.uuid4()), user_id=str(user_id), organization_id=str(organization_id),
        operation_type=str(operation_type), status="started", thread_id=thread_id,
        router_version=ROUTER_VERSION, policy_version=POLICY_VERSION,
        # The router mode that chose this operation's models, and the billing policy that settles it (Phase 12),
        # recorded as they are rather than as the columns' legacy "shadow" defaults.
        router_mode=_router_mode(), policy_mode=POLICY_VERSION,
        idempotency_key=idempotency_key, request_fingerprint=request_fingerprint,
        metadata_json={"turn_lifecycle": lifecycle},
    )
    session.add(operation)
    session.flush()
    return operation


class Phase12CallRecorder:
    """A provider call observer that reports one operation's requests to its delivery context.

    ``ctx`` is the worker's ``DeliveryContext``: ``begin_attempt()``,
    ``check_call(...)``, ``record_call(...)`` and ``now()``. The first request
    opens attempt 1. A request after a failed one (a fallback candidate or a
    retry) opens a new attempt; a request after a successful one is the next
    tool iteration of the same attempt unless delivery rejects the preceding
    draft and requests a replacement. ``delivered_attempt`` is the attempt of
    the last successful request.
    """

    def __init__(self, ctx):
        self._ctx = ctx
        self._attempt = None
        self.current_attempt = None
        self._call_index = 0
        self._component = "primary"
        self._new_attempt = False
        self._rejected_attempt = None
        self.delivered_attempt = None
        self.recorded_calls = 0
        self._previous_input = None  # (prompt characters, exact input tokens) of the last reported call

    def retry_unusable_attempt(self):
        """A successful provider response could not deliver the requested result."""
        self._rejected_attempt = self.delivered_attempt
        self._new_attempt = True

    def deliver_previous_attempt(self):
        """The replacement failed, so the response it was to replace is delivered and settled after all."""
        if self._rejected_attempt is not None:
            self.delivered_attempt = self.current_attempt = self._rejected_attempt

    def before_call(self, provider, model, request):
        if self._attempt is None or self._new_attempt:
            component = "primary" if self._attempt is None else "fallback"
            self._attempt, self._call_index, self._new_attempt = self._ctx.begin_attempt(), 0, False
            self.current_attempt = self._attempt
        else:
            self._call_index += 1
            component = "tool_iteration"
        characters = int(request.get("input_characters") or 0)
        max_input = input_token_bound(characters)
        max_output = max(1, int(request.get("max_output_tokens") or 1))
        estimate = {}
        if self._previous_input is not None and characters >= self._previous_input[0]:
            # The next round repeats the last call's prompt (known exactly) and adds new characters (bounded).
            previous_characters, previous_tokens = self._previous_input
            estimate = {"expected_input_tokens": previous_tokens + input_token_bound(characters - previous_characters),
                        "repeated_input_tokens": previous_tokens}
        checked = self._ctx.check_call(attempt_number=self._attempt, call_index=self._call_index,
                                       provider=provider, model=model, max_input_tokens=max_input,
                                       max_output_tokens=max_output, **estimate)
        return {"attempt": self._attempt, "call_index": self._call_index, "component": component,
                "provider": provider, "model": model, "requested_at": self._ctx.now(), "characters": characters,
                # Phase 12 prices cached input for this model: the adapter may ask the provider to cache.
                "cache_pricing": bool(isinstance(checked, dict) and checked.get("cache_pricing"))}

    def after_call(self, handle, outcome, *, input_tokens, output_tokens, error=None, status_code=None,
                   request_id=None, cache_write_tokens=None, cache_read_tokens=None):
        reported = input_tokens is not None and output_tokens is not None
        mapped = {"succeeded": "succeeded", "abandoned": "cancelled"}.get(outcome)
        if mapped is None:
            mapped = "timeout" if "timeout" in type(error).__name__.lower() else "failed"
        self._ctx.record_call(
            attempt_number=handle["attempt"], call_index=handle["call_index"], component=handle["component"],
            provider=handle["provider"], model=handle["model"], outcome=mapped,
            usage_label="reported" if reported else "unknown",
            input_tokens=int(input_tokens) if reported else None,
            output_tokens=int(output_tokens) if reported else None,
            requested_at=handle["requested_at"], finished_at=self._ctx.now(),
            error_category=None if mapped == "succeeded" else (type(error).__name__ if error else mapped),
            provider_request_id=request_id,
            **({"cache_write_input_tokens": int(cache_write_tokens or 0),
                "cache_read_input_tokens": int(cache_read_tokens or 0)}
               if reported and (cache_write_tokens or cache_read_tokens) else {}),
        )
        self.recorded_calls += 1
        if reported:
            self._previous_input = (int(handle.get("characters") or 0),
                                    int(input_tokens) + int(cache_write_tokens or 0) + int(cache_read_tokens or 0))
        if mapped == "succeeded":
            self.delivered_attempt = handle["attempt"]
        else:
            self._new_attempt = True


# ---------------------------------------------------------------------------
# Running a modern operation through Phase 12 and the reliable-delivery worker
# ---------------------------------------------------------------------------

# The first hold's token assumption. It is not a cap: every call is still checked against the policy's per-call
# bounds, and settlement holds more, up to the reservation ceiling and what the account can spend (Phase 12).
# Kept small so a Free organization's allowance can start an ordinary turn.
INITIAL_INPUT_BOUND = 2000
INITIAL_OUTPUT_BOUND = 1000
EXECUTOR_NAME = "in_process"
_REGISTRY = {}  # operation id -> _Pending, for the process that submitted it
# The operation this worker thread is running, as (operation id, actor user id): a step that the running
# turn starts (a scorecard from a chat turn) runs within it and does not compete with it for a slot.
_RUNNING_TURN = contextvars.ContextVar("phase12_running_turn", default=None)


class _Pending:
    __slots__ = ("generate", "prepare_response", "prepare_failure", "failure",
                 "generation_failure", "failure_response", "zero_usage_result")

    def __init__(self, generate, prepare_response, prepare_failure):
        self.generate, self.prepare_response = generate, prepare_response
        self.prepare_failure = prepare_failure
        self.failure = self.generation_failure = self.failure_response = self.zero_usage_result = None


def _worker():
    from . import billing_delivery_worker as worker

    if EXECUTOR_NAME not in getattr(worker, "_EXECUTORS", {}):
        worker.executor(EXECUTOR_NAME)(_run_registered)
    return worker


def configured_candidates(session, config):
    """The deployment's configured models that the effective pricing version prices, as (provider, model).

    A generation that calls any other model is refused before the call (Phase 12
    ``UnpricedModelError``), so the operation fails closed with no charge.
    """
    from sqlalchemy import select

    from .ai_governance import resolve_anthropic_model
    from .models import PricingPolicyVersion, ProviderRateEntry

    models = config.get("LLM_PROVIDER_MODELS") if isinstance(config.get("LLM_PROVIDER_MODELS"), dict) else {}
    wanted = set()
    for key in ("claude_haiku", "claude_sonnet", "claude_opus"):
        wanted.add(("anthropic", resolve_anthropic_model(models.get(key), model_key=key)))
    for key in ("gemini_flash", "gemini_pro"):
        if models.get(key):
            wanted.add(("google", str(models[key]).strip()))
    priced = set(session.execute(
        select(ProviderRateEntry.provider, ProviderRateEntry.model)
        .join(PricingPolicyVersion, PricingPolicyVersion.id == ProviderRateEntry.pricing_policy_version_id)
        .where(PricingPolicyVersion.state == "effective")
    ).all())
    candidates = sorted(wanted & {tuple(row) for row in priced})
    if not candidates:
        raise ModernOperationRefused("pricing_required", "no configured model is priced by the effective policy")
    return candidates


def reservation_candidate(candidates, provider, model):
    """The configured candidate a route's ``(provider, model)`` names, or None.

    Routes name Gemini as ``gemini``; Phase 12 prices it as ``google``.
    """
    if not provider or not model:
        return None
    provider = "google" if str(provider).strip().lower() in ("gemini", "google") else str(provider).strip().lower()
    pair = (provider, str(model).strip())
    return pair if pair in {tuple(c) for c in candidates} else None


def _run_registered(ctx):
    """The worker executor: run the submitting process's in-memory generation under the call recorder."""
    from .ai_providers import observer as provider_observer
    from .session_access import worker_organization_scope

    worker = _worker()
    pending = _REGISTRY.pop(ctx.operation_id, None)  # the submitting caller keeps its own reference
    if pending is None:
        raise worker.DeliveryFailed("not_resumable")  # another process or a restart: closed undelivered, no charge
    recorder = Phase12CallRecorder(ctx)

    def emit(text):
        if recorder.current_attempt is not None and text:
            ctx.emit(recorder.current_attempt, text)

    from .routes.ai_agent import ai_customer_scope

    running = _RUNNING_TURN.set((ctx.operation_id, str(ctx.actor_user_id)))
    try:
        # No signed-in request carries the customer on the worker thread; the scope does (as for plan builds).
        with (
            worker_organization_scope(ctx.actor_user_id, ctx.organization_id),
            provider_observer.observing(recorder),
            ai_customer_scope(ctx.actor_user_id, ctx.organization_id),
        ):
            value, usage = pending.generate(emit=emit, should_stop=ctx.should_stop)
    except Exception as exc:  # the generation's own failure: no usable response
        pending.failure = exc
        raise worker.DeliveryFailed(type(exc).__name__) from exc
    finally:
        _RUNNING_TURN.reset(running)
    if usage.get("generation_failed") is True:
        # A governed generator rejected its own output before it could be
        # delivered. Keep the existing failure/fallback path for its caller.
        pending.generation_failure = (value, usage)
        if recorder.recorded_calls or pending.prepare_failure is not None:
            def preserve_failure(session):
                with worker_organization_scope(ctx.actor_user_id, ctx.organization_id):
                    pending.failure_response = pending.prepare_failure(session, {"value": value, "usage": usage})

            raise worker.DeliveryFailed(
                "generation_failed", on_close=preserve_failure if pending.prepare_failure is not None else None,
            )
        return worker.NoBillableUsage()
    if recorder.delivered_attempt is None:
        if recorder.recorded_calls:
            raise worker.DeliveryFailed("provider_undelivered")
        pending.zero_usage_result = (value, usage)
        return worker.NoBillableUsage()
    def prepare_response(session, response):
        with worker_organization_scope(ctx.actor_user_id, ctx.organization_id):
            return pending.prepare_response(session, response)

    return worker.DeliveryResult(
        delivered_attempt_number=recorder.delivered_attempt, response={"value": value, "usage": usage},
        prepare_response=prepare_response if pending.prepare_response is not None else None,
    )


def modern_idempotency_key(context, user_id, operation_type, request_key):
    if not request_key:
        return None
    value = f"phase12:{context.organization_id}:{user_id}:{operation_type}:{request_key}"
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _find_replay(session, *, context, user_id, key, fingerprint):
    from sqlalchemy import select

    from .models_billing_delivery import AIDeliveryJob

    operation = session.execute(select(AIOperation).where(AIOperation.idempotency_key == key)).scalar_one_or_none()
    if operation is None:
        return None
    if (operation.organization_id, operation.user_id, operation.request_fingerprint) != (
        context.organization_id, str(user_id), fingerprint
    ):
        raise ModernOperationRefused("idempotency_conflict")
    if session.get(AIDeliveryJob, operation.id) is None:
        refusal = ((operation.metadata_json or {}).get("credit_refusal") or {}) if isinstance(
            operation.metadata_json, dict) else {}
        raise ModernOperationRefused(operation.error_code or "delivery_pending", billing_context=context,
                                     required_credits=refusal.get("required_credits"),
                                     available_credits=refusal.get("available_credits"))
    return operation.id


def submit_modern_operation(session, *, context, user_id, operation_type, generate, max_output_tokens,
                            config, provider_timeout_seconds, thread_id=None, route=None, streaming=None,
                            idempotency_key=None, request_fingerprint=None, prompt_family=None,
                            before_authorize=None, prepare_response=None, prepare_failure=None,
                            reservation_model=None):
    """Claim, authorize and submit one modern operation; commits.

    ``before_authorize`` (the caller's save of the request) runs only after the
    operation is authorized and its job submitted, in the same transaction, so a
    refused request saves nothing of the caller's.

    ``reservation_model`` is the ``(provider, model)`` the work is routed to; the
    first hold is priced at that model. Every configured candidate stays
    authorized for fallbacks and tool calls. When the model is unknown or not
    priced, the costliest candidate is held (fail safe).

    Returns the operation ID and its local pending executor, if this request
    created the operation. A retry follows the durable job of the winner.
    """
    from sqlalchemy.exc import IntegrityError

    from .billing_ai_operations import authorize_ai_operation

    worker = _worker()
    replay = dict(context=context, user_id=user_id, key=idempotency_key, fingerprint=request_fingerprint)
    if idempotency_key:
        existing_id = _find_replay(session, **replay)
        if existing_id is not None:
            return existing_id, None
    try:
        with session.begin_nested():
            operation = claim_modern_operation(
                session, user_id=user_id, organization_id=context.organization_id, operation_type=operation_type,
                thread_id=thread_id, route=route, streaming=streaming, idempotency_key=idempotency_key,
                request_fingerprint=request_fingerprint, prompt_family=prompt_family,
            )
            candidates = configured_candidates(session, config)
            provider, model = tuple(reservation_model) if reservation_model else (None, None)
            reserve_for = reservation_candidate(candidates, provider, model)
            turn = _RUNNING_TURN.get()
            within = turn[0] if turn and turn[1] == str(user_id) else None
            auth = authorize_ai_operation(
                session, operation_id=operation.id, actor_user_id=str(user_id), step_key=f"{operation_type}:1",
                candidates=[list(pair) for pair in candidates],
                max_input_tokens=INITIAL_INPUT_BOUND,
                max_output_tokens=max(1, min(int(max_output_tokens or 1), INITIAL_OUTPUT_BOUND)),
                reserve_for=list(reserve_for) if reserve_for is not None else None,
                **({"within_operation_id": within} if within else {}),
            )
            refusal = None
            refusal_facts = {}
            if auth.outcome != "authorized":
                refusal = auth.outcome
                operation.status, operation.error_code = "failed", refusal
                if refusal == "credit_exhausted":
                    refusal_facts = {"required_credits": int(auth.required_credits),
                                     "available_credits": int(auth.available_credits or 0)}
                    operation.metadata_json = {**(operation.metadata_json or {}), "credit_refusal": refusal_facts}
            else:
                try:
                    worker.submit_delivery(
                        session, operation_id=operation.id, organization_id=context.organization_id,
                        actor_user_id=str(user_id), executor=EXECUTOR_NAME,
                        payload={"operation_type": operation_type, "thread_id": thread_id, "route": route},
                        provider_timeout_seconds=provider_timeout_seconds,
                    )
                except worker.DeliveryTimingError:
                    worker.release_unsubmitted_operation(
                        session, operation_id=operation.id, organization_id=context.organization_id,
                        actor_user_id=str(user_id),
                    )
                    refusal = operation.error_code = "delivery_timing"
                if refusal is None and before_authorize is not None:
                    # Save the customer's request only once it will run: a request refused before execution
                    # (credits, capacity, timing) leaves its audit row and no unanswered message. A failure
                    # here rolls back the claim, the hold and the job with the savepoint.
                    before_authorize()
    except IntegrityError:
        if idempotency_key:
            existing_id = _find_replay(session, **replay)
            if existing_id is not None:
                return existing_id, None
        raise
    session.commit()  # the job is durable before any provider call
    if refusal is not None:
        raise ModernOperationRefused(refusal, billing_context=context, **refusal_facts)
    pending = _REGISTRY[operation.id] = _Pending(generate, prepare_response, prepare_failure)
    worker.start_in_process(operation.id)
    return operation.id, pending


def forget(operation_id):
    """Drop an in-memory generation the worker never claimed (for example after a refused submit)."""
    return _REGISTRY.pop(operation_id, None)


# ---------------------------------------------------------------------------
# Waiting for an outcome, and the governed-operation entry point
# ---------------------------------------------------------------------------

POLL_SECONDS = 0.1


def _outcome_session_factory():
    """Independent sessions for watching an operation, so the request's own session is never used by two
    threads at once while the worker thread runs the generation."""
    return _worker().default_session_factory()


def wait_for_outcome(*, operation_id, context, user_id, timeout_seconds, sessions=None):
    """Poll the job until it finished (settled, absorbed or closed). Raises ``delivery_pending`` on timeout."""
    import time

    worker = _worker()
    factory = sessions or _outcome_session_factory()
    deadline = time.monotonic() + max(1.0, float(timeout_seconds))
    with factory() as watch:
        while True:
            outcome = worker.delivery_outcome(watch, operation_id=operation_id,
                                              organization_id=context.organization_id,
                                              actor_user_id=str(user_id), include_response=True)
            watch.rollback()  # the next poll reads a fresh snapshot
            if outcome["finished"]:
                return outcome
            if time.monotonic() >= deadline:
                raise ModernOperationRefused("delivery_pending")
            time.sleep(POLL_SECONDS)


def operation_timeout_seconds(session):
    """How long a caller waits: the effective capacity policy's execution bound plus a settlement margin."""
    from sqlalchemy import select

    from .models import CapacityPolicyVersion

    rules = session.execute(select(CapacityPolicyVersion.rules_json).where(
        CapacityPolicyVersion.state == "effective")).scalar_one_or_none() or {}
    runaway = rules.get("runaway") if isinstance(rules, dict) else {}
    bound = int((runaway or {}).get("max_operation_seconds") or 0)
    return min(MAX_STAGING_WAIT_SECONDS, bound + SETTLEMENT_MARGIN_SECONDS)


def _jsonable(value):
    import json

    return json.loads(json.dumps(value, default=str))


def execute_modern_operation(user, *, context, generate, operation_type, idempotency_key, request_fingerprint,
                             max_tokens, thread_id=None, validate=None, prompt_family=None, prepare=None,
                             reservation_model=None):
    """``ai_runtime.execute_customer_operation`` for a modern organization: the same ``(value, usage,
    settlement)`` contract, through Phase 12 and the worker. A failure is never charged and raises the
    generation's own error, as the legacy path does."""
    from flask import current_app

    from . import db
    from .ai_providers import anthropic as anthropic_provider
    session = db.session

    def run(emit, should_stop):
        value, usage = generate()
        if validate is not None:
            value = validate(value)
        return _jsonable(value), _jsonable(dict(usage or {}))

    persistence_error = None

    def prepare_response(persist_session, response):
        nonlocal persistence_error
        try:
            value = prepare(response["value"], response["usage"])
        except Exception as exc:
            persistence_error = exc
            raise
        return {**response, "value": _jsonable(value)}

    operation_id, pending = submit_modern_operation(
        session, context=context, user_id=user.id, operation_type=operation_type, generate=run,
        max_output_tokens=max_tokens, config=current_app.config,
        provider_timeout_seconds=anthropic_provider.request_timeout_seconds(), thread_id=thread_id,
        streaming=False, idempotency_key=idempotency_key, request_fingerprint=request_fingerprint,
        prompt_family=prompt_family, prepare_response=prepare_response if prepare is not None else None,
        reservation_model=reservation_model,
    )
    try:
        outcome = wait_for_outcome(operation_id=operation_id, context=context, user_id=user.id,
                                   timeout_seconds=operation_timeout_seconds(session))
    finally:
        if pending is not None:
            forget(operation_id)
    session.expire_all()
    if not outcome["persisted"]:
        if persistence_error is not None:
            raise persistence_error
        if pending is not None:
            if pending.failure is not None:
                raise pending.failure
            unbilled = pending.generation_failure if outcome["delivery_status"] == "undelivered" else None
            if outcome["delivery_status"] == "no_billable_usage":
                unbilled = pending.zero_usage_result or pending.generation_failure
            if unbilled is not None:
                value, usage = unbilled
                return value, dict(usage), _settlement(outcome, operation_id)
        raise ModernOperationRefused(outcome["outcome"] or "not_delivered")
    response = outcome["response"]
    return response["value"], dict(response["usage"]), _settlement(outcome, operation_id, replay=pending is None)


def _settlement(outcome, operation_id, *, replay=False):
    return {
        "charged_credits": int(outcome.get("charged_credits") or 0), "reserved_credits": 0,
        "projected_credits": int(outcome.get("charged_credits") or 0), "provider_cost_usd": None,
        "policy_mode": "phase12", "remaining": None, "customer_visible": True, "idempotent_replay": replay,
        "operation_id": operation_id, "billing_state": outcome.get("billing_state"),
        "delivery_status": outcome.get("delivery_status"),
    }


def operation_organization_id(session, user, thread_id=None):
    """The organization whose work an operation is: the thread's project organization, else the member's
    context organization (D4: the work's organization pays)."""
    from .billing_cutover import context_organization_id
    from .session_access import active_org_id_for_user, canonical_row

    project = canonical_row(user, thread_id) if thread_id else None
    if project is not None and project.organization_id:
        return project.organization_id
    return context_organization_id(session, getattr(user, "id", None),
                                   preferred_organization_id=active_org_id_for_user(user))
