# Froop Bedrock budget

JDM-T05 implements JDM-I04. Construct a Budget with a low-level DynamoDB client,
the shared table name, caps in whole micro-USD, a caller name, region, model ID,
and a configured pricing version. Pricing maps (region, model ID) pairs to
ModelPrice(input_per_1000, output_per_1000), with both prices in integer
micro-USD per 1,000 tokens. Supply verified model rates from the deployment
configuration. The library ships no rates.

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
