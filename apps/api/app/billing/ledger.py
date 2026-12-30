"""Firestore credit ledger.

Every balance change runs inside one backend transaction. Reservations cannot
drive ``credit_balance_microusd`` negative, and webhook grants are keyed so a
replayed event does not credit twice.

Document layout, in addition to the usage log:
  users/{uid}/credit_reservations/{reservation_id}
  users/{uid}/credit_ledger/{entry_id}
  users/{uid}/topup_requests/{request_id}
  billing_webhook_events/{idempotency_key}
  topup_trx/{provider}_{trx_id}
  platform/managed_spend
  platform/managed_spend/holds/{hold_id}
"""

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from app.adapters.base import AdapterNotReady
from app.agent.llm import PRO_MODEL, resolve_gemini_model
from app.billing.errors import BillingError, InsufficientCredits
from app.billing.metering import MAX_GRANT_MICROUSD
from app.billing.plans import PAID_PLANS
from app.billing.spend_cap import (
    HOLD_TTL_SECONDS,
    ManagedSpendCapReached,
    ManagedSpendUnavailable,
    cap_payload,
)
from app.clock import utcnow, utcnow_iso
from app.models import UsageEvent, UsageSummary
from app.security.identity import UID_PATTERN

_SAFE_ID = UID_PATTERN
_RECENT = 20


def _safe_uid(uid: str) -> str:
    if not isinstance(uid, str) or uid in {".", ".."} or not UID_PATTERN.fullmatch(uid):
        raise BillingError(400, "A valid user id is required.")
    return uid


def _safe_key(value: str, label: str) -> str:
    if not isinstance(value, str) or not _SAFE_ID.fullmatch(value):
        raise BillingError(400, f"A valid {label} is required.")
    return value


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:16]}"


def _iso(clock: Any) -> str:
    current = clock() if clock is not None else utcnow()
    if not isinstance(current, datetime):
        return utcnow_iso()
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc).replace(microsecond=0).isoformat()


class FirestoreBillingLedger:
    """Atomic credit account on the Firestore backend."""

    enabled = True

    def __init__(self, backend: Any, *, daily_limit: int = 20, clock: Any | None = None) -> None:
        self.backend = backend
        self.daily_limit = max(0, int(daily_limit))
        self.clock = clock or utcnow

    async def record(self, event: UsageEvent) -> None:
        uid = _uid_from_context()
        event_id = _new_id("e")
        await self.backend.set(
            f"users/{uid}/usage_events/{event_id}",
            {
                "id": event_id,
                "subject": event.subject,
                "kind": event.kind,
                "model": event.model,
                "input_tokens": int(event.input_tokens or 0),
                "output_tokens": int(event.output_tokens or 0),
                "cost_microusd": int((event.metadata or {}).get("cost_microusd") or 0),
                "metadata": dict(event.metadata or {}),
                "created_at": _iso(self.clock),
            },
            merge=False,
        )

    async def summary(self, subject: str) -> UsageSummary:
        uid = _uid_from_context()
        rows = await self.backend.list_collection(f"users/{uid}/usage_events")
        input_tokens = 0
        output_tokens = 0
        for _doc_id, data in rows:
            input_tokens += int(data.get("input_tokens") or 0)
            output_tokens += int(data.get("output_tokens") or 0)
        return UsageSummary(
            subject=subject,
            enabled=True,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            events=len(rows),
        )

    async def handle_webhook(self, body: bytes, signature: str | None) -> None:
        del body, signature
        raise AdapterNotReady("Polar webhooks are verified on POST /api/billing/webhooks/polar.")

    async def get_account_billing(self, uid: str) -> dict[str, Any]:
        uid = _safe_uid(uid)
        user = await self.backend.get(f"users/{uid}") or {}
        day = self.clock().astimezone(timezone.utc).date().isoformat()
        quota = await self.backend.get(f"users/{uid}/quotas/{day}") or {}
        usage = await self._recent(f"users/{uid}/usage_events")
        ledger = await self._recent(f"users/{uid}/credit_ledger")
        topups = await self._recent(f"users/{uid}/topup_requests")
        used = int(quota.get("turns") or 0)
        limit = self.daily_limit
        spend = await self.get_managed_spend(uid)
        return {
            "plan": str(user.get("plan") or "free"),
            "subscription_status": str(user.get("subscription_status") or "none"),
            "credit_balance_microusd": int(user.get("credit_balance_microusd") or 0),
            "managed_spend": spend,
            "current_period_end": user.get("current_period_end"),
            "billing_customer_id": str(user.get("billing_customer_id") or ""),
            "credit_ledger": ledger,
            "usage_events": usage,
            "daily_free_turns_used": used,
            "daily_free_turns_limit": limit,
            "allowlist_turns_used": int(quota.get("allowlist_turns") or 0),
            "topup_requests": topups,
        }

    async def reserve_credits(
        self,
        uid: str,
        amount_microusd: int,
        reservation_id: str,
        reason: str,
    ) -> dict[str, Any]:
        uid = _safe_uid(uid)
        reservation_id = _safe_key(reservation_id, "reservation id")
        amount = _positive_amount(amount_microusd)
        path = f"users/{uid}/credit_reservations/{reservation_id}"
        user_path = f"users/{uid}"

        async def op(txn: Any) -> dict[str, Any]:
            existing = await txn.get(path)
            user = await txn.get(user_path) or {}
            balance = int(user.get("credit_balance_microusd") or 0)
            if existing:
                return {
                    "reservation_id": reservation_id,
                    "amount_microusd": int(existing.get("amount_microusd") or 0),
                    "balance_microusd": balance,
                    "status": str(existing.get("status") or "pending"),
                    "idempotent": True,
                }
            if balance < amount:
                raise InsufficientCredits(
                    "Not enough credits for this managed turn. Add credits in Settings."
                )
            balance -= amount
            txn.set(user_path, {"uid": uid, "credit_balance_microusd": balance, "plan": user.get("plan") or "free"}, merge=True)
            txn.set(
                path,
                {
                    "id": reservation_id,
                    "amount_microusd": amount,
                    "status": "pending",
                    "reason": reason,
                    "created_at": _iso(self.clock),
                },
                merge=False,
            )
            return {
                "reservation_id": reservation_id,
                "amount_microusd": amount,
                "balance_microusd": balance,
                "status": "pending",
                "idempotent": False,
            }

        return await self.backend.transaction(op)

    async def reconcile_reservation(
        self,
        uid: str,
        reservation_id: str,
        actual_cost_microusd: int,
        usage_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        uid = _safe_uid(uid)
        reservation_id = _safe_key(reservation_id, "reservation id")
        actual = max(0, int(actual_cost_microusd))
        meta = dict(usage_meta or {})
        path = f"users/{uid}/credit_reservations/{reservation_id}"
        user_path = f"users/{uid}"

        async def op(txn: Any) -> dict[str, Any]:
            reservation = await txn.get(path)
            if not reservation:
                raise BillingError(404, "Credit reservation not found.")
            status = str(reservation.get("status") or "")
            if status in {"settled", "released"}:
                user = await txn.get(user_path) or {}
                return {
                    "reservation_id": reservation_id,
                    "status": status,
                    "idempotent": True,
                    "balance_microusd": int(user.get("credit_balance_microusd") or 0),
                    "charged_microusd": int(reservation.get("charged_microusd") or 0),
                }
            reserved = int(reservation.get("amount_microusd") or 0)
            user = await txn.get(user_path) or {}
            balance = int(user.get("credit_balance_microusd") or 0)
            delta = reserved - actual
            if delta > 0:
                balance += delta
                charged = reserved - delta
            else:
                extra = min(-delta, balance)
                balance -= extra
                charged = reserved + extra
            now = _iso(self.clock)
            txn.set(user_path, {"credit_balance_microusd": balance}, merge=True)
            txn.set(
                path,
                {
                    "status": "settled",
                    "actual_cost_microusd": actual,
                    "charged_microusd": charged,
                    "settled_at": now,
                },
                merge=True,
            )
            event_id = _new_id("e")
            entry_id = _new_id("c")
            txn.set(
                f"users/{uid}/usage_events/{event_id}",
                {
                    "id": event_id,
                    "subject": uid,
                    "kind": str(meta.get("kind") or "agent_turn"),
                    "model": str(meta.get("model") or ""),
                    "input_tokens": int(meta.get("input_tokens") or 0),
                    "output_tokens": int(meta.get("output_tokens") or 0),
                    "cost_microusd": charged,
                    "metadata": meta,
                    "reservation_id": reservation_id,
                    "created_at": now,
                },
                merge=False,
            )
            if charged:
                txn.set(
                    f"users/{uid}/credit_ledger/{entry_id}",
                    {
                        "id": entry_id,
                        "amount_microusd": -charged,
                        "reason": str(reservation.get("reason") or "managed_turn"),
                        "source": "meter",
                        "reservation_id": reservation_id,
                        "created_at": now,
                        "metadata": {"actual_cost_microusd": actual, "reserved_microusd": reserved},
                    },
                    merge=False,
                )
            return {
                "reservation_id": reservation_id,
                "status": "settled",
                "idempotent": False,
                "balance_microusd": balance,
                "charged_microusd": charged,
                "usage_event_id": event_id,
            }

        return await self.backend.transaction(op)

    async def release_reservation(self, uid: str, reservation_id: str, reason: str) -> dict[str, Any]:
        uid = _safe_uid(uid)
        reservation_id = _safe_key(reservation_id, "reservation id")
        path = f"users/{uid}/credit_reservations/{reservation_id}"
        user_path = f"users/{uid}"

        async def op(txn: Any) -> dict[str, Any]:
            reservation = await txn.get(path)
            user = await txn.get(user_path) or {}
            balance = int(user.get("credit_balance_microusd") or 0)
            if not reservation:
                return {
                    "reservation_id": reservation_id,
                    "status": "absent",
                    "idempotent": True,
                    "balance_microusd": balance,
                }
            status = str(reservation.get("status") or "")
            if status in {"released", "settled"}:
                return {
                    "reservation_id": reservation_id,
                    "status": status,
                    "idempotent": True,
                    "balance_microusd": balance,
                }
            reserved = int(reservation.get("amount_microusd") or 0)
            balance += reserved
            now = _iso(self.clock)
            txn.set(user_path, {"credit_balance_microusd": balance}, merge=True)
            txn.set(
                path,
                {"status": "released", "released_at": now, "release_reason": reason, "charged_microusd": 0},
                merge=True,
            )
            return {
                "reservation_id": reservation_id,
                "status": "released",
                "idempotent": False,
                "balance_microusd": balance,
                "refunded_microusd": reserved,
            }

        return await self.backend.transaction(op)

    async def grant_credits(
        self,
        uid: str,
        amount_microusd: int,
        idempotency_key: str,
        source: str,
        external_ref: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        uid = _safe_uid(uid)
        key = _safe_key(idempotency_key, "idempotency key")
        amount = _grant_amount(amount_microusd)

        async def op(txn: Any) -> dict[str, Any]:
            return await self._grant(txn, uid, amount, key, source, external_ref, metadata)

        return await self.backend.transaction(op)

    async def update_subscription(
        self,
        uid: str,
        plan: str,
        subscription_status: str,
        billing_customer_id: str,
        current_period_end: str | None,
        idempotency_key: str,
        event_time: int | None = None,
    ) -> dict[str, Any]:
        uid = _safe_uid(uid)
        key = _safe_key(idempotency_key, "idempotency key")
        user_path = f"users/{uid}"
        event_path = f"billing_webhook_events/{key}"
        incoming = _as_unix(event_time)

        async def op(txn: Any) -> dict[str, Any]:
            existing = await txn.get(event_path)
            user = await txn.get(user_path) or {}
            if existing:
                return {
                    "uid": uid,
                    "plan": str(user.get("plan") or "free"),
                    "subscription_status": str(user.get("subscription_status") or "none"),
                    "idempotent": True,
                }
            stored = _as_unix(user.get("subscription_updated_at"))
            plan_name = (plan or "free").strip().lower() or "free"
            status = (subscription_status or "none").strip().lower() or "none"
            now = _iso(self.clock)
            current_status = str(user.get("subscription_status") or "none").strip().lower()
            if _subscription_is_stale(stored, incoming, current_status, status):
                txn.set(
                    event_path,
                    {
                        "uid": uid,
                        "kind": "subscription",
                        "ignored": True,
                        "event_time": incoming,
                        "created_at": now,
                    },
                    merge=False,
                )
                return {
                    "uid": uid,
                    "plan": str(user.get("plan") or "free"),
                    "subscription_status": str(user.get("subscription_status") or "none"),
                    "idempotent": False,
                    "ignored": True,
                }
            body = {
                "uid": uid,
                "plan": plan_name,
                "subscription_status": status,
                "billing_customer_id": billing_customer_id or user.get("billing_customer_id") or "",
                "current_period_end": current_period_end,
                "credit_balance_microusd": int(user.get("credit_balance_microusd") or 0),
            }
            if incoming is not None:
                body["subscription_updated_at"] = incoming
            txn.set(
                user_path,
                body,
                merge=True,
            )
            txn.set(
                event_path,
                {
                    "uid": uid,
                    "kind": "subscription",
                    "plan": plan_name,
                    "subscription_status": status,
                    "created_at": now,
                },
                merge=False,
            )
            return {
                "uid": uid,
                "plan": plan_name,
                "subscription_status": status,
                "idempotent": False,
            }

        return await self.backend.transaction(op)

    async def create_topup(
        self,
        uid: str,
        *,
        provider: str,
        amount_bdt: int,
        amount_microusd: int,
        sender: str,
        trx_id: str,
        email: str = "",
    ) -> dict[str, Any]:
        uid = _safe_uid(uid)
        provider_name = provider.strip().lower()
        trx = (trx_id or "").strip().upper()
        claim = f"topup_trx/{provider_name}_{trx}"
        if not _SAFE_ID.fullmatch(f"{provider_name}_{trx}"):
            raise BillingError(400, "A valid transaction id is required.")

        async def op(txn: Any) -> dict[str, Any]:
            if await txn.get(claim):
                raise BillingError(409, "That transaction id was already submitted.")
            request_id = _new_id("tu")
            now = _iso(self.clock)
            doc = {
                "id": request_id,
                "uid": uid,
                "email": (email or "").strip().lower(),
                "provider": provider_name,
                "amount_bdt": int(amount_bdt),
                "amount_microusd": int(amount_microusd),
                "sender": sender,
                "trx_id": trx,
                "status": "pending",
                "created_at": now,
            }
            txn.set(f"users/{uid}/topup_requests/{request_id}", doc, merge=False)
            txn.set(claim, {"uid": uid, "request_id": request_id, "created_at": now}, merge=False)
            return doc

        return await self.backend.transaction(op)

    async def get_topup(self, uid: str, request_id: str) -> dict[str, Any] | None:
        uid = _safe_uid(uid)
        request_id = _safe_key(request_id, "request id")
        data = await self.backend.get(f"users/{uid}/topup_requests/{request_id}")
        if not data:
            return None
        body = dict(data)
        body.setdefault("id", request_id)
        body.setdefault("uid", uid)
        return body

    async def approve_topup(self, uid: str, request_id: str, *, admin_email: str) -> dict[str, Any]:
        uid = _safe_uid(uid)
        request_id = _safe_key(request_id, "request id")
        path = f"users/{uid}/topup_requests/{request_id}"
        key = _safe_key(f"bd-topup-{request_id}", "idempotency key")

        async def op(txn: Any) -> dict[str, Any]:
            request = await txn.get(path)
            if not request or request.get("uid") not in {None, uid}:
                raise BillingError(404, "Top-up request not found.")
            amount = int(request.get("amount_microusd") or 0)
            status = str(request.get("status") or "")
            if status == "approved":
                granted = await self._grant(
                    txn,
                    uid,
                    amount,
                    key,
                    "bd_mfs",
                    str(request.get("trx_id") or ""),
                    {"provider": request.get("provider"), "request_id": request_id},
                )
                granted["idempotent"] = True
                granted["status"] = "approved"
                return granted
            if status != "pending":
                raise BillingError(409, "Top-up request cannot be approved.")
            granted = await self._grant(
                txn,
                uid,
                amount,
                key,
                "bd_mfs",
                str(request.get("trx_id") or ""),
                {"provider": request.get("provider"), "request_id": request_id, "admin": admin_email},
            )
            txn.set(
                path,
                {
                    "status": "approved",
                    "approved_at": _iso(self.clock),
                    "approved_by": admin_email,
                },
                merge=True,
            )
            granted["status"] = "approved"
            return granted

        return await self.backend.transaction(op)

    async def _grant(
        self,
        txn: Any,
        uid: str,
        amount: int,
        key: str,
        source: str,
        external_ref: str,
        metadata: dict[str, Any] | None,
    ) -> dict[str, Any]:
        event_path = f"billing_webhook_events/{key}"
        existing = await txn.get(event_path)
        user_path = f"users/{uid}"
        user = await txn.get(user_path) or {}
        balance = int(user.get("credit_balance_microusd") or 0)
        if existing:
            return {
                "idempotent": True,
                "balance_microusd": balance,
                "amount_microusd": int(existing.get("amount_microusd") or 0),
                "entry_id": existing.get("entry_id"),
            }
        now = _iso(self.clock)
        entry_id = None
        if amount > 0:
            balance += amount
            entry_id = _new_id("c")
            txn.set(
                f"users/{uid}/credit_ledger/{entry_id}",
                {
                    "id": entry_id,
                    "amount_microusd": amount,
                    "reason": source,
                    "source": source,
                    "external_ref": external_ref,
                    "created_at": now,
                    "metadata": dict(metadata or {}),
                },
                merge=False,
            )
        txn.set(
            user_path,
            {
                "uid": uid,
                "plan": user.get("plan") or "free",
                "credit_balance_microusd": balance,
            },
            merge=True,
        )
        txn.set(
            event_path,
            {
                "uid": uid,
                "amount_microusd": amount,
                "source": source,
                "external_ref": external_ref,
                "entry_id": entry_id,
                "created_at": now,
            },
            merge=False,
        )
        return {
            "idempotent": False,
            "balance_microusd": balance,
            "amount_microusd": amount,
            "entry_id": entry_id,
        }

    async def get_managed_spend(self, uid: str) -> dict[str, Any]:
        uid = _safe_uid(uid)
        try:
            user = await self.backend.get(f"users/{uid}") or {}
            global_doc = await self.backend.get("platform/managed_spend") or {}
        except Exception as exc:
            raise ManagedSpendUnavailable() from exc
        return {
            "user_spent_microusd": _spend_field(user, "managed_spend_microusd"),
            "user_reserved_microusd": _spend_field(user, "managed_spend_reserved_microusd"),
            "global_spent_microusd": _spend_field(global_doc, "spent_microusd"),
            "global_reserved_microusd": _spend_field(global_doc, "reserved_microusd"),
            "paid_global_spent_microusd": _spend_field(global_doc, "paid_spent_microusd"),
            "paid_global_reserved_microusd": _spend_field(global_doc, "paid_reserved_microusd"),
            "credit_balance_microusd": _credit_balance(user),
            "plan": str(user.get("plan") or "free"),
        }

    async def reclaim_stale_managed_spend_holds(self) -> int:
        """Release pending holds older than the turn TTL so a crash cannot wedge the cap."""

        try:
            rows = await self.backend.list_collection("platform/managed_spend/holds")
        except Exception as exc:
            raise ManagedSpendUnavailable() from exc
        reclaimed = 0
        now = self.clock()
        for hold_id, data in rows:
            if str(data.get("status") or "") != "pending":
                continue
            if not _hold_is_stale(data.get("created_at"), now, HOLD_TTL_SECONDS):
                continue
            uid = str(data.get("uid") or "")
            try:
                result = await self.expire_managed_spend_hold(uid, hold_id)
            except (BillingError, ManagedSpendUnavailable):
                continue
            if result.get("status") == "expired" and not result.get("idempotent"):
                reclaimed += 1
        return reclaimed

    async def reserve_managed_spend(
        self,
        uid: str,
        amount_microusd: int,
        hold_id: str,
        reason: str,
        *,
        cap_microusd: int,
        block_microusd: int,
        model: str = "",
        paid_cap_microusd: int = 0,
        paid_block_microusd: int = 0,
        priced_at: str = "",
        price_input_microusd: int = 0,
        price_output_microusd: int = 0,
        price_model: str = "",
    ) -> dict[str, Any]:
        uid = _safe_uid(uid)
        hold_id = _safe_key(hold_id, "spend hold id")
        amount = max(1, int(amount_microusd))
        cap = max(1, int(cap_microusd))
        block = max(1, int(block_microusd))
        paid_cap = max(0, int(paid_cap_microusd))
        paid_block = max(0, int(paid_block_microusd))
        user_path = f"users/{uid}"
        global_path = "platform/managed_spend"
        hold_path = f"platform/managed_spend/holds/{hold_id}"
        day = self.clock().astimezone(timezone.utc).date().isoformat()
        quota_path = f"users/{uid}/quotas/{day}"

        await self.reclaim_stale_managed_spend_holds()

        async def op(txn: Any) -> dict[str, Any]:
            existing = await txn.get(hold_path)
            user = await txn.get(user_path) or {}
            global_doc = await txn.get(global_path) or {}
            quota = await txn.get(quota_path) or {}
            user_spent = _spend_field(user, "managed_spend_microusd")
            user_reserved = _spend_field(user, "managed_spend_reserved_microusd")
            global_spent = _spend_field(global_doc, "spent_microusd")
            global_reserved = _spend_field(global_doc, "reserved_microusd")
            paid_spent = _spend_field(global_doc, "paid_spent_microusd")
            paid_reserved = _spend_field(global_doc, "paid_reserved_microusd")
            if existing:
                return {
                    "hold_id": hold_id,
                    "amount_microusd": _spend_field(existing, "amount_microusd"),
                    "status": str(existing.get("status") or "pending"),
                    "funding_source": _hold_funding(existing),
                    "idempotent": True,
                }
            funding = _funding_source(
                user,
                quota,
                model=model,
                daily_limit=self.daily_limit,
                user_spent=user_spent,
                user_reserved=user_reserved,
                global_spent=global_spent,
                global_reserved=global_reserved,
                block=block,
                amount=amount,
            )
            if funding == "free":
                if global_spent + global_reserved + amount > block:
                    raise ManagedSpendCapReached(
                        cap_payload(
                            _CapSettings(cap, block),
                            scope="global",
                            spent_microusd=global_spent,
                            reserved_microusd=global_reserved,
                        )
                    )
                if user_spent + user_reserved + amount > block:
                    raise ManagedSpendCapReached(
                        cap_payload(
                            _CapSettings(cap, block),
                            scope="user",
                            spent_microusd=user_spent,
                            reserved_microusd=user_reserved,
                        )
                    )
            elif paid_block > 0 and paid_spent + paid_reserved + amount > paid_block:
                raise ManagedSpendCapReached(
                    cap_payload(
                        _CapSettings(paid_cap or paid_block, paid_block),
                        scope="paid_global",
                        spent_microusd=paid_spent,
                        reserved_microusd=paid_reserved,
                    )
                )
            now = _iso(self.clock)
            if funding == "free":
                txn.set(
                    user_path,
                    {
                        "uid": uid,
                        "managed_spend_microusd": user_spent,
                        "managed_spend_reserved_microusd": user_reserved + amount,
                    },
                    merge=True,
                )
                txn.set(
                    global_path,
                    {
                        "spent_microusd": global_spent,
                        "reserved_microusd": global_reserved + amount,
                        "paid_spent_microusd": paid_spent,
                        "paid_reserved_microusd": paid_reserved,
                        "updated_at": now,
                    },
                    merge=True,
                )
            else:
                txn.set(
                    global_path,
                    {
                        "spent_microusd": global_spent,
                        "reserved_microusd": global_reserved,
                        "paid_spent_microusd": paid_spent,
                        "paid_reserved_microusd": paid_reserved + amount,
                        "updated_at": now,
                    },
                    merge=True,
                )
            txn.set(
                hold_path,
                {
                    "id": hold_id,
                    "uid": uid,
                    "amount_microusd": amount,
                    "status": "pending",
                    "reason": reason,
                    "funding_source": funding,
                    "created_at": now,
                    "priced_at": priced_at,
                    "price_model": price_model or model,
                    "price_input_microusd": max(0, int(price_input_microusd)),
                    "price_output_microusd": max(0, int(price_output_microusd)),
                },
                merge=False,
            )
            return {
                "hold_id": hold_id,
                "amount_microusd": amount,
                "status": "pending",
                "funding_source": funding,
                "idempotent": False,
            }

        try:
            return await self.backend.transaction(op)
        except ManagedSpendCapReached:
            raise
        except Exception as exc:
            raise ManagedSpendUnavailable() from exc

    async def get_managed_spend_hold(self, hold_id: str) -> dict[str, Any] | None:
        hold_id = _safe_key(hold_id, "spend hold id")
        try:
            hold = await self.backend.get(f"platform/managed_spend/holds/{hold_id}")
        except Exception as exc:
            raise ManagedSpendUnavailable() from exc
        return hold if isinstance(hold, dict) else None

    async def reconcile_managed_spend(
        self,
        uid: str,
        hold_id: str,
        actual_cost_microusd: int,
    ) -> dict[str, Any]:
        uid = _safe_uid(uid)
        hold_id = _safe_key(hold_id, "spend hold id")
        actual = max(0, int(actual_cost_microusd))
        user_path = f"users/{uid}"
        global_path = "platform/managed_spend"
        hold_path = f"platform/managed_spend/holds/{hold_id}"

        async def op(txn: Any) -> dict[str, Any]:
            nonlocal actual
            hold = await txn.get(hold_path)
            user = await txn.get(user_path) or {}
            global_doc = await txn.get(global_path) or {}
            if not hold:
                return {"hold_id": hold_id, "status": "absent", "idempotent": True}
            status = str(hold.get("status") or "")
            if status in {"settled", "released"}:
                return {"hold_id": hold_id, "status": status, "idempotent": True}
            reserved = _spend_field(hold, "amount_microusd")
            if reserved > 0:
                actual = min(actual, reserved)
            funding = _hold_funding(hold)
            now = _iso(self.clock)
            if funding == "credits":
                paid_spent = _spend_field(global_doc, "paid_spent_microusd") + actual
                paid_reserved = _spend_field(global_doc, "paid_reserved_microusd")
                if status != "expired":
                    paid_reserved = max(0, paid_reserved - reserved)
                txn.set(
                    global_path,
                    {
                        "spent_microusd": _spend_field(global_doc, "spent_microusd"),
                        "reserved_microusd": _spend_field(global_doc, "reserved_microusd"),
                        "paid_spent_microusd": paid_spent,
                        "paid_reserved_microusd": paid_reserved,
                        "updated_at": now,
                    },
                    merge=True,
                )
            else:
                user_spent = _spend_field(user, "managed_spend_microusd") + actual
                global_spent = _spend_field(global_doc, "spent_microusd") + actual
                # Expired holds already dropped reserved during reclaim. A late
                # settlement still records the actual Vertex cost.
                if status == "expired":
                    user_reserved = _spend_field(user, "managed_spend_reserved_microusd")
                    global_reserved = _spend_field(global_doc, "reserved_microusd")
                else:
                    user_reserved = max(0, _spend_field(user, "managed_spend_reserved_microusd") - reserved)
                    global_reserved = max(0, _spend_field(global_doc, "reserved_microusd") - reserved)
                txn.set(
                    user_path,
                    {
                        "managed_spend_microusd": user_spent,
                        "managed_spend_reserved_microusd": user_reserved,
                    },
                    merge=True,
                )
                txn.set(
                    global_path,
                    {
                        "spent_microusd": global_spent,
                        "reserved_microusd": global_reserved,
                        "paid_spent_microusd": _spend_field(global_doc, "paid_spent_microusd"),
                        "paid_reserved_microusd": _spend_field(global_doc, "paid_reserved_microusd"),
                        "updated_at": now,
                    },
                    merge=True,
                )
            txn.set(
                hold_path,
                {
                    "status": "settled",
                    "actual_cost_microusd": actual,
                    "settled_at": now,
                },
                merge=True,
            )
            return {
                "hold_id": hold_id,
                "status": "settled",
                "idempotent": False,
                "charged_microusd": actual,
            }

        try:
            return await self.backend.transaction(op)
        except Exception as exc:
            raise ManagedSpendUnavailable() from exc

    async def release_managed_spend(self, uid: str, hold_id: str, reason: str) -> dict[str, Any]:
        uid = _safe_uid(uid)
        hold_id = _safe_key(hold_id, "spend hold id")
        user_path = f"users/{uid}"
        global_path = "platform/managed_spend"
        hold_path = f"platform/managed_spend/holds/{hold_id}"

        async def op(txn: Any) -> dict[str, Any]:
            hold = await txn.get(hold_path)
            user = await txn.get(user_path) or {}
            global_doc = await txn.get(global_path) or {}
            if not hold:
                return {"hold_id": hold_id, "status": "absent", "idempotent": True}
            status = str(hold.get("status") or "")
            if status in {"settled", "released", "expired"}:
                return {"hold_id": hold_id, "status": status, "idempotent": True}
            reserved = _spend_field(hold, "amount_microusd")
            funding = _hold_funding(hold)
            now = _iso(self.clock)
            _drop_hold_reservation(txn, user_path, global_path, user, global_doc, reserved, funding, now)
            txn.set(
                hold_path,
                {"status": "released", "released_at": now, "release_reason": reason},
                merge=True,
            )
            return {"hold_id": hold_id, "status": "released", "idempotent": False}

        try:
            return await self.backend.transaction(op)
        except Exception as exc:
            raise ManagedSpendUnavailable() from exc

    async def expire_managed_spend_hold(self, uid: str, hold_id: str) -> dict[str, Any]:
        """Drop reserved funds for a stale hold without treating it as a finished turn."""

        uid = _safe_uid(uid)
        hold_id = _safe_key(hold_id, "spend hold id")
        user_path = f"users/{uid}"
        global_path = "platform/managed_spend"
        hold_path = f"platform/managed_spend/holds/{hold_id}"

        async def op(txn: Any) -> dict[str, Any]:
            hold = await txn.get(hold_path)
            user = await txn.get(user_path) or {}
            global_doc = await txn.get(global_path) or {}
            if not hold:
                return {"hold_id": hold_id, "status": "absent", "idempotent": True}
            status = str(hold.get("status") or "")
            if status in {"settled", "released", "expired"}:
                return {"hold_id": hold_id, "status": status, "idempotent": True}
            reserved = _spend_field(hold, "amount_microusd")
            funding = _hold_funding(hold)
            now = _iso(self.clock)
            _drop_hold_reservation(txn, user_path, global_path, user, global_doc, reserved, funding, now)
            txn.set(
                hold_path,
                {"status": "expired", "expired_at": now, "release_reason": "stale_hold"},
                merge=True,
            )
            return {"hold_id": hold_id, "status": "expired", "idempotent": False}

        try:
            return await self.backend.transaction(op)
        except Exception as exc:
            raise ManagedSpendUnavailable() from exc

    async def _recent(self, path: str) -> list[dict[str, Any]]:
        rows = await self.backend.list_collection(path)
        rows.sort(key=lambda item: str(item[1].get("created_at") or ""), reverse=True)
        found = []
        for doc_id, data in rows[:_RECENT]:
            body = dict(data)
            body.setdefault("id", doc_id)
            found.append(body)
        return found


def _uid_from_context() -> str:
    from app.security.identity import require_uid

    return require_uid()


_TERMINAL_SUBSCRIPTION = frozenset({"canceled", "cancelled", "revoked"})


def _subscription_is_stale(
    stored: int | None,
    incoming: int | None,
    current_status: str,
    new_status: str,
) -> bool:
    """True when this delivery must not replace the stored subscription state."""

    if incoming is None or stored is None:
        return False
    if incoming < stored:
        return True
    return (
        incoming == stored
        and current_status in _TERMINAL_SUBSCRIPTION
        and new_status not in _TERMINAL_SUBSCRIPTION
    )


def _as_unix(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _positive_amount(amount: int) -> int:
    try:
        value = int(amount)
    except (TypeError, ValueError) as exc:
        raise BillingError(400, "Credit amount is not valid.") from exc
    if value <= 0 or value > MAX_GRANT_MICROUSD:
        raise BillingError(400, "Credit amount is not valid.")
    return value


class _CapSettings:
    """Tiny stand-in so cap_payload can read cap fields from stored micro-USD."""

    def __init__(self, cap_microusd: int, block_microusd: int) -> None:
        self.managed_ai_spend_cap_usd = cap_microusd / 1_000_000
        ratio = (block_microusd / cap_microusd) if cap_microusd else 0.90
        self.managed_ai_spend_block_ratio = ratio


def _spend_field(doc: dict[str, Any], field: str) -> int:
    """Missing documents and missing fields are 0. Present junk fails closed."""

    if field not in doc:
        return 0
    value = doc[field]
    if type(value) is not int or value < 0:
        raise ManagedSpendUnavailable()
    return value


def _credit_balance(doc: dict[str, Any]) -> int:
    """Paid credit balance. Missing is 0. Present junk fails closed."""

    if "credit_balance_microusd" not in doc:
        return 0
    value = doc["credit_balance_microusd"]
    if type(value) is not int or value < 0:
        raise ManagedSpendUnavailable()
    return value


def _hold_funding(hold: dict[str, Any]) -> str:
    """Legacy holds without the field were free-tier reservations."""

    value = str(hold.get("funding_source") or "free").strip().lower()
    return "credits" if value == "credits" else "free"


def _funding_source(
    user: dict[str, Any],
    quota: dict[str, Any],
    *,
    model: str,
    daily_limit: int,
    user_spent: int,
    user_reserved: int,
    global_spent: int,
    global_reserved: int,
    block: int,
    amount: int = 0,
) -> str:
    """Credit-paid when this turn will debit purchased credits."""

    plan = str(user.get("plan") or "free").strip().lower()
    balance = _credit_balance(user)
    if plan in PAID_PLANS:
        return "credits"
    # Same predicate as the free-cap rejection: already at the block, or this
    # hold would push spent+reserved over it.
    hold = max(0, int(amount))
    over_free_cap = (
        (user_spent + user_reserved) >= block
        or (user_spent + user_reserved + hold) > block
        or (global_spent + global_reserved) >= block
        or (global_spent + global_reserved + hold) > block
    )
    resolved = resolve_gemini_model(model) if model else ""
    quota_exhausted = int(quota.get("turns") or 0) >= max(0, int(daily_limit))
    if balance > 0 and (over_free_cap or quota_exhausted or resolved == PRO_MODEL):
        return "credits"
    return "free"


def _drop_hold_reservation(
    txn: Any,
    user_path: str,
    global_path: str,
    user: dict[str, Any],
    global_doc: dict[str, Any],
    reserved: int,
    funding: str,
    now: str,
) -> None:
    if funding == "credits":
        txn.set(
            global_path,
            {
                "paid_reserved_microusd": max(0, _spend_field(global_doc, "paid_reserved_microusd") - reserved),
                "updated_at": now,
            },
            merge=True,
        )
        return
    txn.set(
        user_path,
        {
            "managed_spend_reserved_microusd": max(
                0, _spend_field(user, "managed_spend_reserved_microusd") - reserved
            )
        },
        merge=True,
    )
    txn.set(
        global_path,
        {
            "reserved_microusd": max(0, _spend_field(global_doc, "reserved_microusd") - reserved),
            "updated_at": now,
        },
        merge=True,
    )


def _hold_is_stale(created_at: object, now: datetime, ttl_seconds: int) -> bool:
    if not isinstance(created_at, str) or not created_at.strip():
        return True
    try:
        stamp = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    except ValueError:
        return True
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    current = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    return (current - stamp).total_seconds() >= max(1, int(ttl_seconds))


def _grant_amount(amount: int) -> int:
    try:
        value = int(amount)
    except (TypeError, ValueError) as exc:
        raise BillingError(400, "Credit amount is not valid.") from exc
    if value < 0 or value > MAX_GRANT_MICROUSD:
        raise BillingError(400, "Credit amount is not valid.")
    return value
