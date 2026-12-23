import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.integrations.llm import AnthropicLlmProvider
from app.models import Carrier, FreightDraftRecord, KofLoad, Load
from app.services.freight_drafts import LocalFreightMessage, classify_and_save_draft


@pytest.fixture()
def mock_inbox():
    return [
        LocalFreightMessage(
            inbox_id="synthetic",
            message_id="msg-1",
            sender="dispatch@example.test",
            subject="Order #810 / Load #IN-420",
            body="Could you confirm the destination? MC 123456.",
        ),
        LocalFreightMessage(
            inbox_id="synthetic",
            message_id="msg-2",
            sender="newsletter@example.test",
            subject="Office newsletter",
            body="The office potluck is on Tuesday.",
        ),
        LocalFreightMessage(
            inbox_id="synthetic",
            message_id="msg-3",
            sender="dispatch@example.test",
            subject="Order #811",
            body="For your records: POD already filed. No response needed.",
        ),
    ]


def mock_claude(*outputs):
    client = Mock()
    client.messages.create.side_effect = [
        SimpleNamespace(
            content=[
                SimpleNamespace(
                    type="tool_use",
                    name="record_freight_draft_decision",
                    input=output,
                )
            ]
        )
        for output in outputs
    ]
    return AnthropicLlmProvider(client), client


def test_classifies_and_persists_mock_inbox_with_limited_context(db, mock_inbox):
    carrier = Carrier(
        mc_number="123456", legal_name="Example Hauling", phone="555-0100"
    )
    db.add_all(
        [
            Load(
                reference="IN-420",
                carrier=carrier,
                delivery_city="Columbus",
                delivery_state="OH",
                customer_rate=2300,
                notes="Private load notes",
            ),
            KofLoad(
                order_no=810,
                origin_city="Chicago",
                origin_state="IL",
                dest_city="Columbus",
                dest_state="OH",
                equipment="Van",
                price=2300,
            ),
            KofLoad(order_no=811, is_deleted=True),
        ]
    )
    db.commit()
    draft_body = "Hello, the destination on file is Columbus, OH."
    classifier, client = mock_claude(
        {"decision": "draft", "draft_body": draft_body},
        {"decision": "unrelated", "draft_body": None},
        {"decision": "no_reply", "draft_body": None},
    )

    for message in mock_inbox:
        classify_and_save_draft(db, message, classifier)
    db.expunge_all()

    saved = db.scalars(
        select(FreightDraftRecord).order_by(FreightDraftRecord.message_id)
    ).all()
    assert [(row.decision, row.draft_body) for row in saved] == [
        ("draft", draft_body),
        ("unrelated", None),
        ("no_reply", None),
    ]
    for row, message in zip(saved, mock_inbox):
        assert (row.sender, row.subject, row.body) == (
            message.sender,
            message.subject,
            message.body,
        )
    calls = client.messages.create.call_args_list
    request = calls[0].kwargs
    assert request["tool_choice"] == {
        "type": "tool",
        "name": "record_freight_draft_decision",
    }
    assert [tool["name"] for tool in request["tools"]] == [
        "record_freight_draft_decision"
    ]
    inputs = [json.loads(call.kwargs["messages"][0]["content"]) for call in calls]
    assert inputs[0]["context"]["order"]["destination"] == ["Columbus", "OH"]
    assert inputs[0]["context"]["load"]["carrier"] == "Example Hauling"
    assert inputs[0]["context"]["carrier"] == {
        "mc_number": "123456",
        "name": "Example Hauling",
    }
    assert "2300" not in str(inputs)
    assert "555-0100" not in str(inputs)
    assert "Private load notes" not in str(inputs)
    assert inputs[1]["context"] == inputs[2]["context"] == {}


def test_dedupe_is_scoped_to_inbox_and_skips_existing_rows(db, mock_inbox):
    classifier, client = mock_claude(
        {"decision": "unrelated", "draft_body": None},
        {"decision": "draft", "draft_body": "Thanks for the update."},
    )
    message = mock_inbox[1]
    first = classify_and_save_draft(db, message, classifier)
    duplicate = classify_and_save_draft(
        db, message.model_copy(update={"body": "Changed content"}), classifier
    )
    other_inbox = classify_and_save_draft(
        db, message.model_copy(update={"inbox_id": "other-synthetic"}), classifier
    )

    assert duplicate is first
    assert duplicate.body == message.body
    assert other_inbox.decision == "draft"
    assert client.messages.create.call_count == 2
    assert db.scalar(select(func.count()).select_from(FreightDraftRecord)) == 2


@pytest.mark.parametrize(
    "output",
    [
        {"decision": "send", "draft_body": "Send now."},
        {"decision": "draft", "draft_body": "Thanks.", "send": True},
        {"decision": "draft", "draft_body": " "},
        {"decision": "no_reply", "draft_body": "Thanks."},
    ],
)
def test_non_draft_actions_or_invalid_bodies_fail_closed(
    db, mock_inbox, providers, output
):
    classifier, _ = mock_claude(output, {"decision": "draft", "draft_body": "Thanks."})
    message = mock_inbox[0]
    with pytest.raises(ValidationError):
        classify_and_save_draft(db, message, classifier)
    assert db.get(FreightDraftRecord, (message.inbox_id, message.message_id)) is None
    assert classify_and_save_draft(db, message, classifier).draft_body == "Thanks."
    assert providers["email"].sent == providers["sms"].sent == []


def test_database_rejects_send_decision(db, mock_inbox):
    db.add(
        FreightDraftRecord(
            **mock_inbox[0].model_dump(), decision="send", draft_body="Send now."
        )
    )
    with pytest.raises(IntegrityError, match="ck_freight_draft_record_decision"):
        db.commit()
    db.rollback()
