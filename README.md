# Froop

Job discovery now has a working local Jobicy collector: one shared engineering
feed, resumable pagination, persistent deduplication, and a quiet initial baseline.
See [setup, output examples, decisions, and next steps](services/scraper/README.md).

The DynamoDB worker, Lambda container, SQS retry path, hourly schedule and Terraform
deployment configuration are implemented and locally tested. See the
[AWS setup and deployment runbook](infra/README.md). Nothing is deployed yet.

Greenhouse remains available as a local tool. Resume matching, PDF generation,
and email delivery are not connected yet.
