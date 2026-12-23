import re

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.integrations.llm import AnthropicLlmProvider
from app.models import Carrier, FreightDraftRecord, KofLoad, Load
from app.services.assistant_credentials import get_assistant_key


class LocalFreightMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    inbox_id: str = Field(min_length=1, max_length=120)
    message_id: str = Field(min_length=1, max_length=512)
    sender: str = Field(min_length=1, max_length=320)
    subject: str = Field(max_length=1000)
    body: str = Field(max_length=100_000)


def _draft_context(db: Session, text: str) -> dict:
    context: dict = {}
    order = re.search(r"\border\s*(?:#|no\.?|:)?\s*(\d{1,10})(?![\w-])", text, re.I)
    if order and (order_no := int(order[1])) <= 2_147_483_647:
        row = db.get(KofLoad, order_no)
        if row and not row.is_deleted:
            context["order"] = {
                "number": row.order_no,
                "origin": [row.origin_city, row.origin_state],
                "destination": [row.dest_city, row.dest_state],
                "carrier": row.carrier,
                "equipment": row.equipment,
            }
    reference = re.search(
        r"\bload\s*(?:#\s*|no\.?\s*|:\s*)([A-Z0-9][A-Z0-9-]{0,119})(?![\w-])",
        text,
        re.I,
    )
    if reference:
        loads = db.scalars(
            select(Load)
            .where(Load.reference == reference[1])
            .options(joinedload(Load.carrier))
            .limit(2)
        ).all()
        if len(loads) == 1:
            load = loads[0]
            context["load"] = {
                "reference": load.reference,
                "pickup": [load.pickup_city, load.pickup_state],
                "delivery": [load.delivery_city, load.delivery_state],
                "equipment": load.equipment_type,
                "carrier": load.carrier.legal_name if load.carrier else None,
            }
    mc = re.search(r"\bMC[\s#:-]*(\d{1,8})(?![\w-])", text, re.I)
    if mc:
        carrier = db.scalar(select(Carrier).where(Carrier.mc_number == mc[1]))
        if carrier:
            context["carrier"] = {
                "mc_number": carrier.mc_number,
                "name": carrier.legal_name,
            }
    return context


def classify_and_save_draft(
    db: Session,
    message: LocalFreightMessage,
    classifier: AnthropicLlmProvider | None = None,
) -> FreightDraftRecord:
    key = (message.inbox_id, message.message_id)
    record = db.get(FreightDraftRecord, key)
    if record is not None:
        return record

    if classifier is None:
        credentials = get_assistant_key(db)
        if credentials is None:
            raise ValueError("Configure Claude before generating freight drafts")
        classifier = AnthropicLlmProvider(api_key=credentials[0])

    model_input = {
        "sender": message.sender,
        "subject": message.subject,
        "body": message.body[:16_000],
    }
    context = _draft_context(db, f"{message.subject}\n{model_input['body']}")
    decision = classifier.draft_freight_reply(model_input, context)
    record = FreightDraftRecord(
        **message.model_dump(),
        decision=decision.decision,
        draft_body=decision.draft_body,
    )
    db.add(record)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.get(FreightDraftRecord, key)
        if existing is None:
            raise
        return existing
    return record
