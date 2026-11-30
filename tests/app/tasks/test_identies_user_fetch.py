"""Exercise the real SDK constructor and response conversion at the HTTP boundary."""

import importlib
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest
import requests

from app.models.event import Event
from app.models.user import User

nats_module = importlib.import_module("app.tasks.process_nats_event")
USER_ID = UUID("00000000-0000-0000-0000-000000000001")


@pytest.fixture
def identies_response(monkeypatch):
    response = Mock(status_code=200)
    response.json.return_value = {
        "id": str(USER_ID),
        "email": "ada@example.com",
        "first_name": "Ada",
        "last_name": "Lovelace",
        "provider": "google",
        "external_id": "oauth-user-1",
        "verified": True,
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
    }
    request = Mock(return_value=response)
    monkeypatch.setattr(requests.Session, "request", request)
    monkeypatch.setattr(nats_module, "_get_m2m_token", lambda: "test-token")
    monkeypatch.setattr(
        nats_module,
        "get_settings",
        lambda: SimpleNamespace(identies_base_url="https://identies.example.com"),
    )

    return request


def test_fetch_identies_user_uses_supported_sdk_contract(identies_response):
    request = identies_response
    user = nats_module._fetch_identies_user(str(USER_ID))

    assert user.id == USER_ID
    assert user.email == "ada@example.com"
    assert user.first_name == "Ada"
    assert user.last_name == "Lovelace"
    assert user.external_id == "oauth-user-1"
    assert user.verified is True
    request.assert_called_once()
    assert (
        request.call_args.kwargs["url"]
        == f"https://identies.example.com/users/{USER_ID}"
    )


def test_event_onboards_unknown_user_using_real_sdk_response(
    db, execution_boundary, monkeypatch, identies_response
):
    delay = Mock()
    monkeypatch.setattr(nats_module, "session_scope", execution_boundary)
    monkeypatch.setattr(nats_module.index_entity_task, "delay", delay)
    message = {
        "source": "tests",
        "event_type": "thing.created",
        "subject": "/things/1",
        "event_data": {},
        "user_id": str(USER_ID),
    }

    nats_module.process_nats_event_task(message)

    user = db.get(User, USER_ID)
    assert user is not None
    assert user.email == "ada@example.com"
    assert user.external_id == "oauth-user-1"
    assert db.query(Event).filter(Event.user_id == USER_ID).count() == 1
    delay.assert_called_once()
    identies_response.assert_called_once()

    # A later event for a known user should not fetch/onboard them again.
    nats_module.process_nats_event_task(message)
    identies_response.assert_called_once()
    assert delay.call_count == 2
