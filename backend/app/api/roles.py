"""Role list, detail and publication. Every publication is a new immutable snapshot."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from uuid import UUID

from fastapi import Request

from app.api.pagination import page
from app.db import idempotency
from app.db.repos import find_owned
from app.db.seeds import BANK_ID, POLICY_ID
from app.domain import role_policy
from app.models import contracts as m


def _question_ids(criterion: dict) -> list[str]:
    # Seeded presets carry a single `questionId`; published roles list core then probes.
    return criterion.get("questionIds") or [criterion["questionId"]]


def _snapshot(role_id: str, session: dict, body: m.RoleInput) -> dict:
    criteria, bank = [], []
    for criterion in body.criteria:
        texts = [criterion.coreQuestion, *(p.text for p in criterion.probes)]
        ids = [str(uuid.uuid4()) for _ in texts]
        bank += [{"questionId": i, "text": t} for i, t in zip(ids, texts, strict=True)]
        criteria.append({"criterionId": str(uuid.uuid4()), **criterion.model_dump(), "questionIds": ids})
    return {"_id": role_id, "workspaceId": session["workspaceId"], "recruiterId": session["principalId"],
            "immutable": True, "createdAt": datetime.now(UTC), "policyId": POLICY_ID, "bankId": BANK_ID,
            "bank": bank, **body.model_dump(exclude={"criteria"}), "criteria": criteria}


async def list_roles(request: Request, cursor: str | None, limit: int, **_) -> m.Page[m.RoleSummary]:
    docs, next_cursor = await page(request.app.state.db["roles"],
                                   {"workspaceId": request.state.session["workspaceId"]}, cursor, limit)
    items = [m.RoleSummary(roleId=d["_id"], title=d["title"], budgetS=d["budgetS"], createdAt=d["createdAt"])
             for d in docs]
    return m.Page[m.RoleSummary](items=items, nextCursor=next_cursor)


async def get_role(request: Request, id: UUID, **_) -> m.RoleDetail:
    doc = await find_owned(request.app.state.db, "roles", str(id), request.state.session["workspaceId"])
    fields = m.Criterion.model_fields
    criteria = [m.CriterionDetail(criterionId=c["criterionId"], questionIds=_question_ids(c),
                                  **{k: c[k] for k in fields if k in c})
                for c in doc["criteria"]]
    return m.RoleDetail(roleId=doc["_id"], criteria=criteria,
                        **{k: doc[k] for k in m.RoleInput.model_fields if k != "criteria"})


async def publish_role(request: Request, body: m.RoleInput, idempotency_key: UUID, **_) -> m.RoleCreated:
    role_policy.check(body)
    state, session = request.app.state, request.state.session

    async def create(txn, role_id: str) -> None:
        await state.db["roles"].insert_one(_snapshot(role_id, session, body), session=txn)

    role_id = await idempotency.run_once(
        state.mongo, state.db, principal=session["principalId"], route="publishRole", key=str(idempotency_key),
        digest=idempotency.fingerprint(body.model_dump(mode="json")), create=create)
    doc = await find_owned(state.db, "roles", role_id, session["workspaceId"])
    return m.RoleCreated(roleId=role_id, criteria=[
        m.CreatedCriterion(criterionId=c["criterionId"], questionIds=_question_ids(c)) for c in doc["criteria"]])
