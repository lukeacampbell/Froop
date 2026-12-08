"""JDM-I04: price and reserve each Bedrock invocation before sending it."""

import json
import logging
import os
from collections.abc import Mapping
from types import MappingProxyType
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

import froop_keys as keys
from froop_logging import Logger, emit_metric


class PriceUnknown(LookupError):
    """The configured region, model or pricing version has no usable price."""


def _integer(value, name, *, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")
    return value


@dataclass(frozen=True)
class ModelPrice:
    """Integer micro-USD per 1,000 tokens."""

    input_per_1000: int
    output_per_1000: int

    def __post_init__(self):
        _integer(self.input_per_1000, "input price")
        _integer(self.output_per_1000, "output price")


@dataclass(frozen=True)
class Pricing:
    """A versioned mapping keyed by (AWS region, Bedrock model ID)."""

    version: str
    models: Mapping[tuple[str, str], ModelPrice]

    def __post_init__(self):
        object.__setattr__(self, "models", MappingProxyType(dict(self.models)))

    def estimate_micro_usd(self, region, model_id, input_tokens, output_tokens, *, version):
        if not version or version != self.version or (region, model_id) not in self.models:
            raise PriceUnknown(f"No price for {model_id!r} in {region!r} at version {version!r}")
        price = self.models[region, model_id]
        total = (
            _integer(input_tokens, "input tokens") * price.input_per_1000
            + _integer(output_tokens, "output tokens") * price.output_per_1000
        )
        return (total + 999) // 1000


@dataclass(frozen=True)
class Caps:
    """Configured limits in integer micro-USD."""

    user_hour: int
    platform_hour: int
    platform_day: int

    def __post_init__(self):
        _integer(self.user_hour, "user hourly cap")
        _integer(self.platform_hour, "platform hourly cap")
        _integer(self.platform_day, "platform daily cap")


@dataclass(frozen=True)
class _Window:
    key: dict
    cap: int
    start: datetime
    end: datetime

    @property
    def expiry(self):
        return int((self.end + timedelta(days=7)).timestamp())


_SERIALIZER = TypeSerializer()
_DESERIALIZER = TypeDeserializer()
_MAX_TRANSACTION_ATTEMPTS = 4
_RETRYABLE_CANCELLATIONS = {"None", "ConditionalCheckFailed", "TransactionConflict"}


def _encode(item):
    return {name: _SERIALIZER.serialize(value) for name, value in item.items()}


def _utc_iso(value):
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


class Budget:
    """Use a low-level DynamoDB client and share this interface across callers.

    Configure one instance per caller/model. Only a returned 'reserved' result
    authorizes a Bedrock request. Use a fresh attempt ID for every new invocation.
    A transport exception never authorizes a call, even if the write committed.
    """

    def __init__(self, client, table_name, *, caps, pricing, pricing_version, region, model_id, caller,
                 metric=emit_metric):
        if not all(isinstance(value, str) and value for value in (table_name, region, model_id, caller)):
            raise ValueError("table_name, region, model_id and caller must be nonempty strings")
        self._client = client
        self._table = table_name
        self._caps = caps
        self._pricing = pricing
        self._version = pricing_version
        self._region = region
        self._model_id = model_id
        self._caller = caller
        self._metric = metric

    def estimate_micro_usd(self, model_id, input_tokens, output_tokens):
        if model_id != self._model_id:
            raise PriceUnknown(f"Reservation budget is not configured for {model_id!r}")
        return self._pricing.estimate_micro_usd(
            self._region, model_id, input_tokens, output_tokens, version=self._version,
        )

    def reserve(self, sub, attempt_id, upper_bound_micro_usd, now):
        amount = _integer(upper_bound_micro_usd, "reservation amount")
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise ValueError("now must be a timezone-aware datetime")
        now = now.astimezone(timezone.utc)
        reservation_key = keys.cost_reservation(sub, attempt_id)
        windows = self._windows(sub, now)
        try:
            self.estimate_micro_usd(self._model_id, 0, 0)
        except PriceUnknown:
            return self._blocked_or_duplicate(reservation_key)
        if any(amount > window.cap for window in windows):
            return self._blocked_or_duplicate(reservation_key)

        reservation = keys.check_item({
            **reservation_key,
            "itemType": "CostReservation",
            "upperBoundMicroUsd": amount,
            "caller": self._caller,
            "modelId": self._model_id,
            "pricingVersion": self._version,
            "hourWindow": keys.utc_hour(now),
            "dayWindow": keys.utc_date(now),
            "createdAt": _utc_iso(now),
            "expiresAt": max(window.expiry for window in windows),
        })
        operations = [{"Put": {
            "TableName": self._table,
            "Item": _encode(reservation),
            "ConditionExpression": "attribute_not_exists(PK)",
        }}]
        operations.extend(self._increment(window, amount) for window in windows)

        for attempt in range(_MAX_TRANSACTION_ATTEMPTS):
            try:
                # A separate reserve() call must never reuse this SDK idempotency token.
                self._client.transact_write_items(TransactItems=operations, ClientRequestToken=uuid4().hex)
                return self._noted({"status": "reserved"}, amount)
            except ClientError as error:
                code = error.response["Error"]["Code"]
                reasons = {reason.get("Code", "None") for reason in error.response.get("CancellationReasons", [])}
                if code == "TransactionCanceledException" and reasons <= _RETRYABLE_CANCELLATIONS:
                    outcome = self._denial(reservation_key, windows, amount)
                    if outcome is not None:
                        return self._noted(outcome, amount)
                    if "TransactionConflict" not in reasons:
                        raise
                elif code != "TransactionConflictException":
                    raise
                if attempt == _MAX_TRANSACTION_ATTEMPTS - 1:
                    raise

    def _noted(self, outcome, amount):
        """OPS-Q15: one BedrockSpendMicroUsd per newly reserved call (its upper bound, which is
        charged whether or not the call finishes) and one DeferredWork per deferral. Metrics never
        change a reservation's result."""
        name, value = {"reserved": ("BedrockSpendMicroUsd", amount), "deferred": ("DeferredWork", 1)}.get(
            outcome["status"], (None, None))
        if name:
            try:
                self._metric(name, value, dimensions={"Caller": self._caller})
            except Exception as err:  # noqa: BLE001 - a metrics failure must not block or double a reservation
                # OPS-T08: through froop_logging, so the line carries service and environment;
                # exc= logs only the error's type and file:line, never its message.
                Logger(self._caller).error("metric_failed", component="budget", exc=err)
        return outcome

    def _windows(self, sub, now):
        hour = now.replace(minute=0, second=0, microsecond=0)
        day = hour.replace(hour=0)
        return (
            _Window(keys.user_cost_hour(sub, keys.utc_hour(hour)), self._caps.user_hour,
                    hour, hour + timedelta(hours=1)),
            _Window(keys.platform_cost_hour(keys.utc_hour(hour)), self._caps.platform_hour,
                    hour, hour + timedelta(hours=1)),
            _Window(keys.platform_cost_day(keys.utc_date(day)), self._caps.platform_day,
                    day, day + timedelta(days=1)),
        )

    def _increment(self, window, amount):
        return {"Update": {
            "TableName": self._table,
            "Key": _encode(window.key),
            "ConditionExpression": "attribute_not_exists(reservedMicroUsd) OR reservedMicroUsd <= :remaining",
            "UpdateExpression": (
                "SET itemType = :type, windowStart = :start, windowEnd = :end, expiresAt = :expiry "
                "ADD reservedMicroUsd :amount"
            ),
            "ExpressionAttributeValues": _encode({
                ":remaining": window.cap - amount,
                ":amount": amount,
                ":type": "CostCounter",
                ":start": _utc_iso(window.start),
                ":end": _utc_iso(window.end),
                ":expiry": window.expiry,
            }),
        }}

    def _blocked_or_duplicate(self, key):
        exists = self._client.get_item(TableName=self._table, Key=_encode(key), ConsistentRead=True).get("Item")
        return {"status": "already_reserved" if exists else "blocked_configuration"}

    def _denial(self, reservation_key, windows, amount):
        # Take one strongly consistent snapshot, so the latest exhausted reset
        # is computed from one view of the reservation and all three counters.
        row_keys = (reservation_key, *(window.key for window in windows))
        response = self._client.transact_get_items(TransactItems=[
            {"Get": {"TableName": self._table, "Key": _encode(key)}} for key in row_keys
        ])
        reservation, *counters = response["Responses"]
        if reservation.get("Item"):
            return {"status": "already_reserved"}
        exhausted = []
        for window, counter in zip(windows, counters, strict=True):
            value = counter.get("Item", {}).get("reservedMicroUsd")
            if value is not None and _DESERIALIZER.deserialize(value) + amount > window.cap:
                exhausted.append(window.end)
        if exhausted:
            return {"status": "deferred", "nextAttemptAt": _utc_iso(max(exhausted))}
        return None

_LOGGER = logging.getLogger(__name__)


def _load_pricing(raw):
    """Parse BEDROCK_PRICING into an immutable snapshot, failing closed on bad config."""
    try:
        config = json.loads(raw)
        if not isinstance(config, dict):
            raise TypeError("BEDROCK_PRICING must be a JSON object")
        regions = config.get("regions", {})
        if not isinstance(regions, dict):
            raise TypeError("BEDROCK_PRICING regions must be a JSON object")
        models = {}
        for region, rates in regions.items():
            if not isinstance(region, str) or not isinstance(rates, dict):
                raise TypeError("Each region entry must map model IDs to rates")
            for model, values in rates.items():
                if not isinstance(model, str) or not isinstance(values, dict):
                    raise TypeError("Each model rate must be a JSON object")
                price = ModelPrice(**values)
                if min(price.input_per_1000, price.output_per_1000) == 0:
                    raise ValueError("Configured Bedrock rates must be positive")
                models[region, model] = price
        version = config.get("version", "")
        if not isinstance(version, str) or not version.strip():
            version = ""
        return Pricing(version, models)
    except (json.JSONDecodeError, TypeError, ValueError) as err:
        _LOGGER.error(json.dumps({
            "component": "budget",
            "event": "invalid_bedrock_pricing",
            "errorType": type(err).__name__,
        }))
        return Pricing("", {})


def budget_from_env(client, caller, model_id):
    """Load the shared OPS-I01 runtime configuration for one caller and model."""
    caps = Caps(*(int(os.environ[name]) for name in (
        "COST_CAP_USER_PER_HOUR", "COST_CAP_PLATFORM_PER_HOUR", "COST_CAP_PLATFORM_PER_DAY")))
    pricing = _load_pricing(os.environ.get("BEDROCK_PRICING", "{}"))
    return Budget(client, os.environ["TABLE_NAME"], caller=caller, model_id=model_id,
                  caps=caps, region=client.meta.region_name, pricing=pricing,
                  pricing_version=os.environ.get("BEDROCK_PRICING_VERSION", ""))
