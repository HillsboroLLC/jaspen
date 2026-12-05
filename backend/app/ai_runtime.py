"""Central execution boundary for every Jaspen AI operation."""

from __future__ import annotations

import hashlib
import json
import uuid
from decimal import Decimal

from flask import current_app, has_request_context, request
from sqlalchemy.exc import IntegrityError

from . import db
from .ai_audit import (
    is_phase12_bound,
    persist_operation,
    projected_charge_for_usage,
    subsidy_classification,
    usage_is_billable_success,
)
from .ai_governance import CREDIT_POLICY_VERSION, ROUTER_VERSION, RouteInputs, credit_policy_mode, router_mode
from .models import AIOperation
from .prompt_version import PROMPT_VERSION_KEY, prompt_version, restamp_prompt_version
from .context_budget import plan_context_request, with_provider_reported_tokens


class AIOperationPaymentRequired(RuntimeError):
    def __init__(self, payload):
        super().__init__('Thinking Power exhausted')
        self.payload = dict(payload or {})


class AIOperationIdempotencyConflict(RuntimeError):
    pass


class AIOperationInProgress(RuntimeError):
    pass


def _request_idempotency_key(explicit=None):
    # ``False`` deliberately disables request-header idempotency. This is used
    # by anonymous, non-billable intake so replay support does not require
    # retaining visitor response content in the durable AI-operation ledger.
    if explicit is False:
        return None
    value = str(explicit or '').strip()
    if not value and has_request_context():
        value = str(request.headers.get('X-Jaspen-Idempotency-Key') or '').strip()
    if not value:
        return None
    if len(value) > 200:
        raise AIOperationIdempotencyConflict('Idempotency key is too long.')
    return value


def _fingerprint(*, user, operation_type, request_payload):
    canonical = json.dumps(
        {
            'user_id': str(getattr(user, 'id', '') or ''),
            'operation_type': str(operation_type or ''),
            'request': request_payload,
        },
        sort_keys=True,
        separators=(',', ':'),
        ensure_ascii=True,
        default=str,
    )
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def _claim_operation(user, *, operation_type, thread_id, customer_visible,
                     subsidy_reason, idempotency_key, request_fingerprint,
                     prompt_version_value=None):
    if not idempotency_key:
        return None, None
    existing = AIOperation.query.filter_by(idempotency_key=idempotency_key).first()
    if existing is not None:
        if is_phase12_bound(existing):
            raise AIOperationIdempotencyConflict("This key belongs to a modern billing operation.")
        if existing.request_fingerprint != request_fingerprint:
            raise AIOperationIdempotencyConflict(
                'This idempotency key was already used for a different AI request.'
            )
        if existing.status in {'succeeded', 'degraded'} and isinstance(existing.result_json, dict):
            return existing, dict(existing.result_json)
        if existing.status == 'started':
            raise AIOperationInProgress('The same AI request is already in progress.')
        existing.status = 'started'
        existing.error_code = None
        existing.result_json = None
        existing.settled_at = None
        # A retry generates again, under the prompt live now; an earlier,
        # different version stays in the history (P5b).
        if prompt_version_value:
            existing.metadata_json = restamp_prompt_version(existing.metadata_json, prompt_version_value)
        db.session.commit()
        return existing, None

    classification = subsidy_classification(
        user, explicit=subsidy_reason, customer_visible=customer_visible,
    )
    operation = AIOperation(
        id=str(uuid.uuid4()),
        user_id=str(user.id) if user is not None else None,
        organization_id=getattr(user, 'active_organization_id', None) if user is not None else None,
        thread_id=str(thread_id or '').strip() or None,
        operation_type=str(operation_type or 'ai_operation'),
        idempotency_key=idempotency_key,
        request_fingerprint=request_fingerprint,
        status='started',
        customer_visible=bool(customer_visible),
        subsidized=bool(classification),
        subsidy_classification=classification,
        router_mode=router_mode(current_app.config),
        router_version=ROUTER_VERSION,
        policy_mode=credit_policy_mode(current_app.config),
        policy_version=CREDIT_POLICY_VERSION,
        projected_credits=0,
        charged_credits=0,
        metadata_json={
            'idempotency_protected': True,
            **({PROMPT_VERSION_KEY: prompt_version_value} if prompt_version_value else {}),
        },
    )
    db.session.add(operation)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return _claim_operation(
            user,
            operation_type=operation_type,
            thread_id=thread_id,
            customer_visible=customer_visible,
            subsidy_reason=subsidy_reason,
            idempotency_key=idempotency_key,
            request_fingerprint=request_fingerprint,
            prompt_version_value=prompt_version_value,
        )
    return operation, None


def execute_customer_operation(user, *, generate, operation_type, request_payload,
                               model_type='orbit', max_tokens=900, thread_id=None,
                               customer_visible=True, subsidy_reason=None,
                               idempotency_key=None, validate=None, prompt_family=None,
                               prepare_modern_response=None, route_inputs=None):
    """Execute an AI generator for the organization it is billed to (see ``_execute_customer_operation``).

    The billed organization is resolved once, as billing resolves it, and named in the AI customer scope, so
    the model the operation routes to, its credit hold and the Gemini privacy check all read the plan of the
    organization that pays. ``route_inputs`` (``RouteInputs``) are what the generator routes on, when the caller knows them.
    """
    from .billing_runtime_ai import operation_organization_id
    from .routes.ai_agent import ai_customer_scope

    organization_id = None
    if user is not None:
        try:
            organization_id = operation_organization_id(db.session, user, thread_id)
        except Exception:  # an unreadable thread: billing and routing then use the member's context organization
            organization_id = None
    with ai_customer_scope(getattr(user, 'id', None), organization_id):
        return _execute_customer_operation(
            user, generate=generate, operation_type=operation_type, request_payload=request_payload,
            model_type=model_type, max_tokens=max_tokens, thread_id=thread_id,
            customer_visible=customer_visible, subsidy_reason=subsidy_reason,
            idempotency_key=idempotency_key, validate=validate, prompt_family=prompt_family,
            prepare_modern_response=prepare_modern_response, route_inputs=route_inputs,
            organization_id=organization_id,
        )


def _execute_customer_operation(user, *, generate, operation_type, request_payload,
                                model_type, max_tokens, thread_id, customer_visible, subsidy_reason,
                                idempotency_key, validate, prompt_family, prepare_modern_response,
                                route_inputs, organization_id):
    """Execute an arbitrary AI generator and settle its visible result once.

    ``prompt_family`` names the prompt the generator uses (P5b evidence only;
    see ``app.prompt_version``). It never changes the request or the charge.
    """
    from .routes.ai_agent import (
        _charge_for_usage,
        _release_reserved_credits,
        _reserve_preflight_credits,
        _settle_reserved_credits,
    )

    if customer_visible and user is not None:
        # I4: the work's organization decides the billing model (I1 dispatch contract). A modern organization
        # runs through Phase 12 and the reliable-delivery worker; a legacy one keeps the path below unchanged.
        from .billing_cutover import modern_context
        from .billing_runtime_ai import execute_modern_operation, modern_idempotency_key, operation_organization_id
        from .routes.ai_agent import _operation_reservation_route
        context = modern_context(db.session, family='ai_reservation',
                                 organization_id=organization_id or operation_organization_id(db.session, user, thread_id))
        if context is not None:
            raw = _request_idempotency_key(idempotency_key)
            return execute_modern_operation(
                user, context=context, generate=generate, operation_type=operation_type,
                idempotency_key=modern_idempotency_key(context, user.id, operation_type, raw),
                request_fingerprint=_fingerprint(user=user, operation_type=operation_type,
                                                 request_payload=request_payload),
                max_tokens=max_tokens, thread_id=thread_id, validate=validate, prompt_family=prompt_family,
                prepare=prepare_modern_response,
                reservation_model=_operation_reservation_route(model_type, operation_type, route_inputs=route_inputs),
            )

    raw_key = _request_idempotency_key(idempotency_key)
    # One HTTP action can legitimately contain several governed components
    # (for example, a scorecard tool call plus the surrounding assistant turn).
    # Namespace the client key by customer and operation so components do not
    # collide and one customer's key can never block another customer.
    key = (
        hashlib.sha256(
            f"{getattr(user, 'id', '')}:{operation_type}:{raw_key}".encode('utf-8')
        ).hexdigest()
        if raw_key
        else None
    )
    fingerprint = _fingerprint(
        user=user, operation_type=operation_type, request_payload=request_payload,
    )
    claimed, cached = _claim_operation(
        user,
        operation_type=operation_type,
        thread_id=thread_id,
        customer_visible=customer_visible,
        subsidy_reason=subsidy_reason,
        idempotency_key=key,
        request_fingerprint=fingerprint,
        prompt_version_value=prompt_version(prompt_family),
    )
    if cached is not None:
        settlement = dict(cached.get('settlement') or {})
        settlement['idempotent_replay'] = True
        return cached.get('value'), dict(cached.get('usage') or {}), settlement

    policy_mode = credit_policy_mode(current_app.config)
    policy_active = policy_mode == 'active'
    # Shadow/off preserve today's settlement behavior. `_charge_for_usage`
    # chooses the legacy amount unless the new policy is active.
    should_charge = bool(customer_visible and user is not None)
    reserved = 0
    if should_charge:
        reservation = _reserve_preflight_credits(
            user,
            str(model_type or 'orbit'),
            token_hint=max(800, int(max_tokens or 900) * 2),
        )
        if not reservation.get('ok'):
            if claimed is not None:
                claimed.status = 'failed'
                claimed.error_code = 'thinking_power_exhausted'
                db.session.commit()
            raise AIOperationPaymentRequired(reservation.get('payload'))
        reserved = int(reservation.get('reserved') or 0)
        db.session.commit()

    try:
        value, usage = generate()
    except Exception as exc:
        if reserved:
            _release_reserved_credits(user, reserved)
        failed_usage = dict(getattr(exc, 'jaspen_usage', {}) or {})
        if claimed is not None:
            failed_usage['operation_id'] = claimed.id
        persist_operation(
            user,
            usage=failed_usage,
            charged_credits=0,
            operation_type=operation_type,
            thread_id=thread_id,
            success=False,
            error_code=type(exc).__name__,
            subsidy_reason=subsidy_reason,
            customer_visible=customer_visible,
            idempotency_key=key,
            request_fingerprint=fingerprint,
            prompt_family=prompt_family,
        )
        db.session.commit()
        raise

    usage = dict(usage or {})
    if claimed is not None:
        usage['operation_id'] = claimed.id
    if validate is not None:
        try:
            value = validate(value)
        except Exception:
            if reserved:
                _release_reserved_credits(user, reserved)
            failed_usage = {
                **usage,
                'degraded': True,
                'operation_failed': True,
                'error_code': 'invalid_ai_reply',
            }
            persist_operation(
                user,
                usage=failed_usage,
                charged_credits=0,
                operation_type=operation_type,
                thread_id=thread_id,
                success=False,
                error_code='invalid_ai_reply',
                subsidy_reason=subsidy_reason,
                customer_visible=customer_visible,
                idempotency_key=key,
                request_fingerprint=fingerprint,
                prompt_family=prompt_family,
            )
            db.session.commit()
            raise
    projected_credits, successful_cost = projected_charge_for_usage(usage)
    if should_charge:
        actual_credits = _charge_for_usage(usage, str(model_type or 'orbit'), user) if usage_is_billable_success(usage) else 0
        credit_settlement = _settle_reserved_credits(
            user, reserved_credits=reserved, actual_credits=actual_credits,
        )
        charged = int(credit_settlement.get('charged') or 0)
        if not credit_settlement.get('ok'):
            persist_operation(
                user,
                usage=usage,
                charged_credits=charged,
                operation_type=operation_type,
                thread_id=thread_id,
                success=False,
                error_code='thinking_power_exhausted',
                subsidy_reason=subsidy_reason,
                customer_visible=customer_visible,
                idempotency_key=key,
                request_fingerprint=fingerprint,
                prompt_family=prompt_family,
            )
            db.session.commit()
            raise AIOperationPaymentRequired(credit_settlement.get('payload'))
    else:
        charged = 0
        credit_settlement = {'remaining': getattr(user, 'credits_remaining', None)}

    settlement = {
        'charged_credits': charged,
        'reserved_credits': int(reserved or 0),
        'projected_credits': int(projected_credits),
        'provider_cost_usd': float(successful_cost or 0),
        'policy_mode': policy_mode,
        'remaining': credit_settlement.get('remaining'),
        'customer_visible': bool(customer_visible),
        'idempotent_replay': False,
        'operation_id': claimed.id if claimed is not None else usage.get('operation_id'),
    }
    result_json = {'value': value, 'usage': usage, 'settlement': settlement}
    operation = persist_operation(
        user,
        usage=usage,
        charged_credits=charged,
        operation_type=operation_type,
        thread_id=thread_id,
        success=True,
        subsidy_reason=subsidy_reason,
        customer_visible=customer_visible,
        idempotency_key=key,
        request_fingerprint=fingerprint,
        result_json=result_json if key else None,
        prompt_family=prompt_family,
    )
    if operation is not None:
        settlement['operation_id'] = operation.id
        if isinstance(operation.result_json, dict):
            operation.result_json = {**operation.result_json, 'settlement': dict(settlement)}
        metadata = dict(operation.metadata_json or {})
        metadata.update({
            'shadow_projected_credits': int(projected_credits),
            'successful_provider_cost_usd': float(successful_cost or 0),
            'legacy_charge_preserved': bool(should_charge and not policy_active),
            'internal_cost_absorbed': not customer_visible,
            'idempotency_protected': bool(key),
            'charge_owner': usage.get('charge_owner') or operation_type,
        })
        operation.metadata_json = metadata
    db.session.commit()
    return value, usage, settlement


def reverse_customer_operation_charge(user, settlement, *, error_code='persistence_rolled_back'):
    """Void a legacy charge once when its result was not durably retained."""
    from .routes.ai_agent import _release_reserved_credits

    details = dict(settlement or {})
    operation_id = str(details.get('operation_id') or '').strip()
    operation = db.session.get(AIOperation, operation_id) if operation_id else None
    if details.get('policy_mode') == 'phase12' or is_phase12_bound(operation):
        return 0  # Phase 12 owns the delivered operation's settlement.
    if operation is not None and (operation.metadata_json or {}).get('charge_reversed'):
        return 0
    charged = max(0, int(details.get('charged_credits') or 0))
    if charged:
        _release_reserved_credits(user, charged)
    if operation is not None:
        total_cost = float(operation.total_provider_cost_usd or 0)
        operation.charged_credits = 0
        operation.successful_provider_cost_usd = 0
        operation.status = 'failed'
        operation.error_code = str(error_code)
        metadata = dict(operation.metadata_json or {})
        metadata.update({
            'result_persistence_rolled_back': True,
            'charge_reversed': True,
            'failed_attempt_provider_cost_usd': total_cost,
            'failed_attempt_costs_absorbed': True,
        })
        operation.metadata_json = metadata
        operation.result_json = None
    db.session.commit()
    return charged


def finalize_batch_charge_allocation(user, settlement, *, component_ids, persisted_component_ids):
    """Allocate one batch charge equally across its persisted generated cards.

    The provider operation remains one settlement. Its intended charge is
    divided into equal integer shares in original option order; rounding
    remainders go to the earliest persisted cards. The failed/unpersisted
    portion is refunded and recorded as absorbed provider cost. Finalization is
    idempotent by operation id, so a replay cannot allocate or refund twice.
    """
    from .routes.ai_agent import _release_reserved_credits

    details = dict(settlement or {})
    operation_id = str(details.get('operation_id') or '').strip()
    operation = db.session.get(AIOperation, operation_id) if operation_id else None
    if details.get('policy_mode') == 'phase12' or is_phase12_bound(operation):
        # A modern batch settles the delivering attempt once. Cards have no
        # separate charge or legacy refund against that operation.
        from .models_billing_phase12 import AIBillingOperation
        binding = db.session.get(AIBillingOperation, operation_id) if operation_id else None
        charged = binding.charged_credits if binding is not None else details.get('charged_credits')
        return {'charged_credits': int(charged or 0), 'allocations': []}
    if operation is None:
        return {'charged_credits': int(details.get('charged_credits') or 0), 'allocations': []}
    metadata = dict(operation.metadata_json or {})
    if metadata.get('batch_allocation_finalized'):
        return {
            'charged_credits': int(operation.charged_credits or 0),
            'allocations': list(metadata.get('batch_charge_allocations') or []),
        }

    ordered = [str(value) for value in (component_ids or []) if str(value)]
    persisted = {str(value) for value in (persisted_component_ids or []) if str(value)}
    intended = max(0, int(operation.charged_credits or details.get('charged_credits') or 0))
    total = len(ordered)
    retained = [value for value in ordered if value in persisted]
    allocated_total = (intended * len(retained)) // total if total else 0
    base, remainder = divmod(allocated_total, len(retained)) if retained else (0, 0)
    allocations = [
        {'component_id': value, 'charged_credits': base + (1 if index < remainder else 0)}
        for index, value in enumerate(retained)
    ]
    refund = intended - allocated_total
    if refund:
        _release_reserved_credits(user, refund)

    successful_cost = float(operation.successful_provider_cost_usd or 0)
    retained_cost = successful_cost * (len(retained) / total) if total else 0.0
    operation.charged_credits = allocated_total
    operation.successful_provider_cost_usd = Decimal(str(retained_cost))
    metadata.update({
        'batch_allocation_finalized': True,
        'batch_charge_rule': 'equal_integer_shares_original_option_order',
        'batch_intended_charge': intended,
        'batch_allocated_charge': allocated_total,
        'batch_absorbed_charge': refund,
        'batch_charge_allocations': allocations,
        'batch_generated_components': ordered,
        'batch_persisted_components': retained,
        'failed_attempt_provider_cost_usd': float(
            metadata.get('failed_attempt_provider_cost_usd') or 0
        ) + max(0.0, successful_cost - retained_cost),
        'failed_attempt_costs_absorbed': True,
    })
    operation.metadata_json = metadata
    if isinstance(operation.result_json, dict):
        result_json = dict(operation.result_json)
        result_json['settlement'] = {
            **dict(result_json.get('settlement') or {}),
            'charged_credits': allocated_total,
            'batch_allocations': allocations,
        }
        operation.result_json = result_json
    db.session.commit()
    return {'charged_credits': allocated_total, 'allocations': allocations}


def execute_customer_text_operation(user, *, messages, system_prompt, operation_type,
                                    model_type='orbit', legacy_model=None,
                                    strategy_objective='balanced', max_tokens=900,
                                    temperature=0.2, thread_id=None,
                                    customer_visible=True, subsidy_reason=None,
                                    idempotency_key=None, routing_signals=None,
                                    validate=None, prompt_family=None):
    """Execute one routed text result through the shared operation boundary."""
    from .routes.ai_agent import _generate_routed_chat_reply

    selection = {
        'model_type': str(model_type or 'orbit'),
        'llm_model': str(
            legacy_model
            or (current_app.config.get('LLM_PROVIDER_MODELS') or {}).get('claude_sonnet')
            or 'claude-sonnet-5'
        ),
    }
    signals = dict(routing_signals or {})
    def generate():
        budget_result = None
        if prompt_family in {'scorecard_assistant', 'execution_assistant'}:
            # Plan inside the governed operation boundary. A configuration or
            # protected-overflow failure is an operation failure, not a
            # fabricated provider attempt, and carries no provider cost.
            budget_result = plan_context_request(
                system_prompt=system_prompt,
                messages=messages,
                tools=[],
                model=selection['llm_model'],
                max_output_tokens=max_tokens,
                config=current_app.config,
            )
        value, usage = _generate_routed_chat_reply(
            budget_result.messages if budget_result is not None else messages,
            selection,
            system_prompt=(
                budget_result.system_prompt if budget_result is not None else system_prompt
            ),
            strategy_objective=strategy_objective,
            operation_type=operation_type,
            max_tokens=max_tokens,
            temperature=temperature,
            routing_signals=signals,
        )
        if budget_result is not None:
            usage = dict(usage or {})
            usage['context_budget'] = with_provider_reported_tokens(
                budget_result.manifest,
                usage.get('input_tokens'),
            )
        return value, usage

    return execute_customer_operation(
        user,
        generate=generate,
        operation_type=operation_type,
        request_payload={
            'messages': messages,
            'system_prompt': system_prompt,
            'strategy_objective': strategy_objective,
            'max_tokens': max_tokens,
            'temperature': temperature,
            'routing_signals': signals,
        },
        model_type=selection['model_type'],
        max_tokens=max_tokens,
        thread_id=thread_id,
        customer_visible=customer_visible,
        subsidy_reason=subsidy_reason,
        idempotency_key=idempotency_key,
        validate=validate,
        prompt_family=prompt_family,
        route_inputs=RouteInputs(
            model_selection=selection, strategy_objective=strategy_objective,
            system_prompt=system_prompt, messages=messages, routing_signals=signals,
        ),
    )


def execute_system_text_operation(**kwargs):
    """Run a non-customer operation with full audit and no customer charge."""
    reason = kwargs.pop('subsidy_reason', 'internal')
    return execute_customer_text_operation(
        None, customer_visible=False, subsidy_reason=reason, **kwargs,
    )
