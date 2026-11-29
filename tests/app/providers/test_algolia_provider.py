import json

import pytest
from algoliasearch.http.api_response import ApiResponse
from algoliasearch.http.exceptions import AlgoliaException

from app.config import Settings
from app.providers.algolia_provider import AlgoliaProvider


@pytest.fixture
def algolia(monkeypatch):
    provider = AlgoliaProvider(
        Settings(algolia_app_id="test-app", algolia_api_key="test-key")
    )
    requests = []

    def request(*, verb, path, request_options, use_read_transporter):
        body = json.loads(request_options.data) if request_options.data else None
        requests.append((path, body))
        if "/task/" in path:
            data = {"status": "published"}
        elif path.endswith("/batch"):
            data = {"taskID": 42, "objectIDs": ["pet_1"]}
        elif path.endswith("/settings"):
            data = {}
        elif path == "/1/indexes" and body is None:
            data = {"items": [], "nbPages": 1}
        else:
            data = {
                "taskID": 42,
                "objectID": "pet_1",
                "createdAt": "2026-11-29T00:00:00Z",
                "deletedAt": "2026-11-29T00:00:00Z",
            }
        return ApiResponse(verb=verb, raw_data=json.dumps(data), status_code=200)

    monkeypatch.setattr(provider.client._transporter, "request", request)
    return provider, requests


def test_upsert_preserves_object_id_and_waits_until_published(algolia):
    provider, requests = algolia
    document = {"id": "pet_1", "objectID": "pet_1", "type": "pets", "source": "/linden"}

    provider.upsert(document)

    assert requests == [
        ("/1/indexes/linden-pets", document),
        ("/1/indexes/linden-pets/task/42", None),
    ]


def test_upsert_batch_waits_for_every_chunk_and_routes_each_index(algolia):
    provider, requests = algolia
    documents = [
        {"objectID": f"pet_{i}", "type": "pets", "source": "/linden"}
        for i in range(1001)
    ] + [{"objectID": "user_1", "type": "users", "source": "/identies"}]

    provider.upsert_batch(documents)

    batches = [(path, body) for path, body in requests if path.endswith("/batch")]
    assert [(path, len(body["requests"])) for path, body in batches] == [
        ("/1/indexes/linden-pets/batch", 1000),
        ("/1/indexes/linden-pets/batch", 1),
        ("/1/indexes/identies-users/batch", 1),
    ]
    assert batches[0][1]["requests"][0]["body"]["objectID"] == "pet_0"
    assert len([path for path, _ in requests if "/task/" in path]) == 3


@pytest.mark.parametrize("batch", [False, True])
def test_delete_waits_for_completion(algolia, batch):
    provider, requests = algolia

    if batch:
        provider.delete_batch("linden-pets", ["pet_1", "pet_2"])
        assert requests[0][0] == "/1/indexes/linden-pets/batch"
        assert [r["body"]["objectID"] for r in requests[0][1]["requests"]] == [
            "pet_1",
            "pet_2",
        ]
    else:
        provider.delete("linden-pets", "pet_1")
        assert requests[0][0] == "/1/indexes/linden-pets/pet_1"
    assert requests[-1] == ("/1/indexes/linden-pets/task/42", None)


def test_index_settings_and_healthcheck_use_v4_client(algolia):
    provider, requests = algolia

    provider.ensure_index("linden-pets")

    assert provider.healthcheck() is True
    assert requests == [("/1/indexes/linden-pets/settings", None), ("/1/indexes", None)]


def test_write_failure_is_propagated_and_healthcheck_returns_false(
    algolia, monkeypatch
):
    provider, _ = algolia

    def unavailable(**kwargs):
        raise AlgoliaException("service unavailable")

    monkeypatch.setattr(provider.client._transporter, "request", unavailable)
    with pytest.raises(AlgoliaException, match="service unavailable"):
        provider.upsert({"objectID": "pet_1", "type": "pets", "source": "/linden"})
    assert provider.healthcheck() is False
