import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier, Lock

import boto3
import pytest
from boto3.dynamodb.types import TypeDeserializer
from botocore.exceptions import ClientError, ReadTimeoutError
from moto import mock_aws

import froop_keys as keys
from froop_budget import Budget, Caps, ModelPrice, PriceUnknown, Pricing, budget_from_env
from froop_keys.testing import create_table


REGION = "us-east-1"
MODEL = "test-model"
VERSION = "test-version"
NOW = datetime(2026, 12, 3, 23, 30, tzinfo=timezone.utc)
PRICE = Pricing(VERSION, {
    (REGION, MODEL): ModelPrice(125, 500),
    ("us-west-2", MODEL): ModelPrice(250, 1000),
})


@pytest.fixture
def db():
    with mock_aws():
        client = boto3.client("dynamodb", region_name=REGION)
        yield client, create_table(client)


def budget(db, *, caps=Caps(100, 200, 300), client=None, **overrides):
    actual, table = db
    config = {"pricing": PRICE, "pricing_version": VERSION, "region": REGION,
              "model_id": MODEL, "caller": "parser"}
    return Budget(client if client is not None else actual, table, caps=caps, **(config | overrides))


def rows(db):
    client, table = db
    decode = TypeDeserializer().deserialize
    return [{name: decode(value) for name, value in item.items()}
            for item in client.scan(TableName=table)["Items"]]


def totals(db):
    return {(item["PK"], item["SK"]): item["reservedMicroUsd"]
            for item in rows(db) if item["itemType"] == "CostCounter"}


def test_price_rounds_up_once_with_integer_arithmetic(db):
    parser = budget(db)
    assert parser.estimate_micro_usd(MODEL, 1, 1) == 1
    assert parser.estimate_micro_usd(MODEL, 4, 1) == 1
    assert parser.estimate_micro_usd(MODEL, 5, 1) == 2
    assert parser.estimate_micro_usd(MODEL, 0, 0) == 0
    assert budget(db, region="us-west-2").estimate_micro_usd(MODEL, 5, 1) == 3
    assert parser.estimate_micro_usd(MODEL, 10**18 + 1, 0) == 125 * 10**15 + 1


@pytest.mark.parametrize("options", [
    {"pricing_version": "old-version"}, {"region": "unknown-region"}, {"model_id": "unknown-model"},
])
def test_unknown_price_fails_closed(db, options):
    configured = budget(db, **options)
    with pytest.raises(PriceUnknown):
        configured.estimate_micro_usd(options.get("model_id", MODEL), 1, 1)
    assert configured.reserve("alice", "parser:1", 5, NOW) == {"status": "blocked_configuration"}
    assert rows(db) == []


def test_invalid_amounts_and_naive_time_cannot_reserve(db):
    configured = budget(db)
    for bad in (-1, 1.5, True):
        with pytest.raises(ValueError):
            configured.reserve("alice", "parser:1", bad, NOW)
        with pytest.raises(ValueError):
            configured.estimate_micro_usd(MODEL, bad, 0)
    with pytest.raises(PriceUnknown):
        configured.estimate_micro_usd("another-model", 1, 1)
    with pytest.raises(ValueError):
        configured.reserve("alice", "parser:1", 1, NOW.replace(tzinfo=None))
    assert rows(db) == []


def test_one_reservation_records_metadata_and_all_three_counters(db):
    parser = budget(db)
    local_now = NOW.astimezone(timezone(timedelta(hours=2)))
    assert parser.reserve("alice", "parser:1", 50, local_now) == {"status": "reserved"}
    items = rows(db)
    assert totals(db) == {
        ("USER#alice", "COST#HOUR#2026-12-03T23"): 50,
        ("COST#HOUR#2026-12-03T23", "META"): 50,
        ("COST#DAY#2026-12-03", "META"): 50,
    }
    reservation = next(item for item in items if item["itemType"] == "CostReservation")
    assert reservation == {
        **keys.cost_reservation("alice", "parser:1"), "itemType": "CostReservation",
        "upperBoundMicroUsd": 50, "modelId": MODEL, "pricingVersion": VERSION, "caller": "parser",
        "hourWindow": "2026-12-03T23", "dayWindow": "2026-12-03",
        "createdAt": "2026-12-03T23:30:00Z", "expiresAt": int(datetime(2026, 12, 11, tzinfo=timezone.utc).timestamp()),
    }
    for item in items:
        if item["itemType"] == "CostCounter":
            assert item["windowEnd"] == "2026-12-04T00:00:00Z"
            assert item["expiresAt"] == reservation["expiresAt"]


def test_duplicate_is_not_authorized_even_across_windows(db):
    parser = budget(db)
    assert parser.reserve("alice", "parser:1", 70, NOW)["status"] == "reserved"
    before = rows(db)
    assert parser.reserve("alice", "parser:1", 70, NOW)["status"] == "already_reserved"
    assert parser.reserve("alice", "parser:1", 70, NOW + timedelta(hours=1))["status"] == "already_reserved"
    assert rows(db) == before


def test_transaction_committed_but_response_lost_is_not_reauthorized(db):
    class LostResponse:
        def transact_write_items(self, **kwargs):
            db[0].transact_write_items(**kwargs)
            raise ReadTimeoutError(endpoint_url="https://example.invalid")

    with pytest.raises(ReadTimeoutError):
        budget(db, client=LostResponse()).reserve("alice", "parser:lost", 60, NOW)
    assert budget(db).reserve("alice", "parser:lost", 60, NOW)["status"] == "already_reserved"
    assert list(totals(db).values()) == [60, 60, 60]


def test_transaction_conflict_retries_but_does_not_retry_an_access_error(db):
    class FailFirst:
        def __init__(self, failure):
            self.failure = failure
            self.calls = 0

        def transact_write_items(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise ClientError({"Error": {"Code": self.failure}}, "TransactWriteItems")
            return db[0].transact_write_items(**kwargs)

    conflict = FailFirst("TransactionConflictException")
    assert budget(db, client=conflict).reserve("alice", "parser:conflict", 50, NOW)["status"] == "reserved"
    assert conflict.calls == 2
    access_error = FailFirst("AccessDeniedException")
    with pytest.raises(ClientError):
        budget(db, client=access_error).reserve("alice", "parser:denied", 50, NOW)
    assert access_error.calls == 1
    assert list(totals(db).values()) == [50, 50, 50]


@pytest.mark.parametrize(("caps", "second_user", "start", "reset"), [
    (Caps(100, 200, 300), "alice", NOW - timedelta(hours=11), "2026-12-03T13:00:00Z"),
    (Caps(100, 100, 300), "bob", NOW - timedelta(hours=11), "2026-12-03T13:00:00Z"),
    (Caps(100, 200, 100), "bob", NOW - timedelta(hours=11), "2026-12-04T00:00:00Z"),
    (Caps(100, 100, 100), "alice", NOW - timedelta(hours=11), "2026-12-04T00:00:00Z"),
])
def test_each_cap_rolls_back_all_writes_and_uses_latest_reset(db, caps, second_user, start, reset):
    parser = budget(db, caps=caps)
    assert parser.reserve("alice", "parser:one", 65, start)["status"] == "reserved"
    before = rows(db)
    assert parser.reserve(second_user, "parser:two", 40, start) == {
        "status": "deferred", "nextAttemptAt": reset,
    }
    assert rows(db) == before
    boundary = datetime.fromisoformat(reset)
    assert parser.reserve(second_user, "parser:two", 40, boundary)["status"] == "reserved"


def test_a_call_above_a_whole_cap_is_blocked_without_writes(db):
    parser = budget(db, caps=Caps(100, 100, 30))
    assert parser.reserve("alice", "parser:oversized", 31, NOW) == {"status": "blocked_configuration"}
    assert rows(db) == []
    assert parser.reserve("alice", "parser:fits", 30, NOW)["status"] == "reserved"


class ConcurrentMotoClient:
    """Overlap callers, then let Moto process transactions with DynamoDB's isolation.

    Moto is not thread-safe. Without the lock one thread can roll back part of a
    different thread's transaction. Only the emulator calls are serialized.
    """

    def __init__(self, client):
        self.client = client
        self.start = Barrier(2)
        self.lock = Lock()

    def transact_write_items(self, **kwargs):
        self.start.wait(timeout=10)
        with self.lock:
            return self.client.transact_write_items(**kwargs)

    def transact_get_items(self, **kwargs):
        with self.lock:
            return self.client.transact_get_items(**kwargs)


def test_concurrent_parser_and_matcher_share_one_platform_daily_cap(db):
    caps = Caps(100, 200, 100)
    client = ConcurrentMotoClient(db[0])
    parser = budget(db, caps=caps, client=client)
    matcher = budget(db, caps=caps, caller="matcher", client=client)

    def reserve(party, sub, attempt):
        return party.reserve(sub, attempt, 60, NOW)["status"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(reserve, parser, "alice", "parser:1")
        second = pool.submit(reserve, matcher, "bob", "matcher:1")
        assert sorted([first.result(timeout=10), second.result(timeout=10)]) == ["deferred", "reserved"]
    assert list(totals(db).values()) == [60, 60, 60]


def test_concurrent_same_attempt_authorizes_only_one_caller(db):
    parser = budget(db, client=ConcurrentMotoClient(db[0]))

    def reserve():
        return parser.reserve("alice", "parser:duplicate", 40, NOW)["status"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = [pool.submit(reserve) for _ in range(2)]
        assert sorted([first.result(timeout=10), second.result(timeout=10)]) == ["already_reserved", "reserved"]
    assert list(totals(db).values()) == [40, 40, 40]

def test_shared_config_for_parser_and_matcher(db, monkeypatch):
    client, table = db
    config = {"version": VERSION, "regions": {REGION: {MODEL: {"input_per_1000": 125, "output_per_1000": 500}}}}
    for key, value in {
        "TABLE_NAME": table, "BEDROCK_PRICING": json.dumps(config), "BEDROCK_PRICING_VERSION": VERSION,
        "COST_CAP_USER_PER_HOUR": "20", "COST_CAP_PLATFORM_PER_HOUR": "30", "COST_CAP_PLATFORM_PER_DAY": "40",
    }.items():
        monkeypatch.setenv(key, value)
    start = NOW.replace(hour=10)
    parser = budget_from_env(client, "parser", MODEL)
    matcher = budget_from_env(client, "matcher", MODEL)
    assert parser.estimate_micro_usd(MODEL, 80, 20) == matcher.estimate_micro_usd(MODEL, 80, 20) == 20
    assert parser.reserve("alice", "p", 20, start)["status"] == "reserved"
    assert matcher.reserve("alice", "m", 1, start)["status"] == "deferred"
    assert matcher.reserve("bob", "m", 11, start)["status"] == "deferred"
    assert matcher.reserve("bob", "m", 10, start)["status"] == "reserved"
    assert matcher.reserve("bob", "later", 11, start + timedelta(hours=1))["status"] == "deferred"

    for pin in ("older", ""):
        monkeypatch.setenv("BEDROCK_PRICING_VERSION", pin)
        stale = budget_from_env(client, "parser", MODEL)
        with pytest.raises(PriceUnknown):
            stale.estimate_micro_usd(MODEL, 1, 1)
        assert stale.reserve("alice", "stale", 1, NOW)["status"] == "blocked_configuration"


def test_pricing_snapshot_is_immutable():
    rates = {(REGION, MODEL): ModelPrice(1, 2)}
    pricing = Pricing(VERSION, rates)
    rates.clear()
    assert pricing.models[REGION, MODEL] == ModelPrice(1, 2)
    with pytest.raises(TypeError):
        pricing.models[REGION, MODEL] = ModelPrice(2, 3)


@pytest.mark.parametrize("raw_pricing", [
    "{not-json",
    "[]",
    json.dumps({"version": VERSION, "regions": "bad"}),
    json.dumps({"version": VERSION, "regions": {REGION: {MODEL: {"input_per_1000": 125, "output_per_1000": 500, "extra": 1}}}}),
    json.dumps({"version": VERSION, "regions": {REGION: {MODEL: {"input_per_1000": 1.5, "output_per_1000": 500}}}}),
    json.dumps({"version": VERSION, "regions": {REGION: {MODEL: {"input_per_1000": 0, "output_per_1000": 500}}}}),
])
def test_malformed_pricing_fails_closed_without_crashing(db, monkeypatch, caplog, raw_pricing):
    client, table = db
    for key, value in {
        "TABLE_NAME": table, "BEDROCK_PRICING": raw_pricing, "BEDROCK_PRICING_VERSION": VERSION,
        "COST_CAP_USER_PER_HOUR": "20", "COST_CAP_PLATFORM_PER_HOUR": "30", "COST_CAP_PLATFORM_PER_DAY": "40",
    }.items():
        monkeypatch.setenv(key, value)
    configured = budget_from_env(client, "parser", MODEL)
    with pytest.raises(PriceUnknown):
        configured.estimate_micro_usd(MODEL, 1, 1)
    assert configured.reserve("alice", "bad-pricing", 1, NOW) == {"status": "blocked_configuration"}
    assert "invalid_bedrock_pricing" in caplog.text
    assert "input_per_1000" not in caplog.text


# JDM-T10 criterion 3 / OPS-Q15: spend and deferral metrics come from the reservation package.

def test_ops_q15_each_new_reservation_emits_spend_once_with_caller(db):
    seen = []
    matcher = budget(db, caller="matcher", metric=lambda *a, **k: seen.append((a, k)))
    assert matcher.reserve("alice", "m:1", 40, NOW) == {"status": "reserved"}
    assert matcher.reserve("alice", "m:1", 40, NOW) == {"status": "already_reserved"}  # no second charge
    assert seen == [(("BedrockSpendMicroUsd", 40), {"dimensions": {"Caller": "matcher"}})]


def test_ops_q15_deferral_emits_deferred_work_and_no_spend(db):
    seen = []
    matcher = budget(db, caps=Caps(10, 200, 300), metric=lambda *a, **k: seen.append(a))
    assert matcher.reserve("alice", "m:1", 10, NOW)["status"] == "reserved"
    assert matcher.reserve("alice", "m:2", 1, NOW)["status"] == "deferred"
    assert seen == [("BedrockSpendMicroUsd", 10), ("DeferredWork", 1)]


def test_ops_q15_standard_emf_line_and_a_failing_metric_never_blocks(db, capsys):
    budget(db, caller="parser").reserve("alice", "p:1", 7, NOW)
    emf = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert emf["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "Froop/Bedrock"
    assert emf["BedrockSpendMicroUsd"] == 7 and emf["Caller"] == "parser"

    def boom(*_a, **_k):
        raise RuntimeError("private text")
    assert budget(db, metric=boom).reserve("alice", "p:2", 7, NOW) == {"status": "reserved"}
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line["message"] == "metric_failed" and line["level"] == "ERROR" and line["component"] == "budget"
    assert "service" in line and "environment" in line
    assert "private text" not in json.dumps(line)
