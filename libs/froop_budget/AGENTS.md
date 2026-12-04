# Bedrock budget

Luke Campbell owns JDM-T05 in job-discovery-and-matching. The parser and Matcher
consume JDM-I04 and EB-Q14. Use DB-I04 keys for all reservations and counters.
OPS-I01 supplies the shared configuration. Preserve the one-transaction and
duplicate-attempt guarantees when changing either caller's integration.

Run `python scripts/run_tests.py libs/froop_budget` for offline tests.
