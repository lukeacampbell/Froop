# Froop Bedrock budget

JDM-T05 implements JDM-I04. Both the parser and Matcher construct their runtime budget with
`budget_from_env(dynamodb_client, caller, model_id)`. Use a low-level DynamoDB
client in the Bedrock region and the same deployment configuration for both callers.
The DynamoDB client's region must match the `BEDROCK_PRICING` region key
(`us-east-1` under OPS-006).

| Environment variable | Value |
| --- | --- |
| TABLE_NAME | Shared DynamoDB table |
| COST_CAP_USER_PER_HOUR, COST_CAP_PLATFORM_PER_HOUR, COST_CAP_PLATFORM_PER_DAY | Nonnegative integers in micro-USD. One dollar is 1000000 micro-USD. |
| BEDROCK_PRICING_VERSION | Expected rate table release, pinned independently of the supplied table |
| BEDROCK_PRICING | JSON with a version and rates by AWS region and exact model ID |

Example pricing JSON with synthetic rates for tests:

```json
{"version":"fixture","regions":{"us-east-1":{"test-model":{"input_per_1000":125,"output_per_1000":500}}}}
```

Supply verified positive integer micro-USD rates per 1000 tokens in production.
A missing model, region, or expected version, or a mismatched version, raises
`PriceUnknown` at estimation time. An invalid configuration fails before a call.

1. Call budget.estimate_micro_usd(model_id, input_tokens, max_output_tokens).
   Catch the package's PriceUnknown and report blocked_configuration if the
   configured model, region or price version cannot be priced.
2. Call budget.reserve(sub, attempt_id, estimate, now) with a timezone-aware
   datetime and a fresh attempt ID for the intended Bedrock call.
3. Call Bedrock only on reserved. On already_reserved or an exception, do not
   invoke. On deferred, nextAttemptAt is the latest exhausted reset as UTC ISO
   8601. Keep uncertain reservations charged and log actual usage separately.
   Disable automatic SDK retries for Bedrock; a new invocation requires its own
   reservation. Never reuse attempt IDs, including beyond DynamoDB TTL.

The transaction uses DynamoDB PutItem/UpdateItem permissions for the three
counter keys and the reservation key. GetItem permissions on those same keys
allow an atomic read to classify a rejected reservation. The package uses
froop_keys for key construction and AWS clients supplied by its callers.

Run the offline tests with python scripts/run_tests.py libs/froop_budget.
