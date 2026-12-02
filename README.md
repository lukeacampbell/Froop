# Froop

Job discovery now has a working local Jobicy collector: one shared engineering
feed, resumable pagination, persistent deduplication, and a quiet initial baseline.
See [setup, output examples, decisions, and next steps](services/scraper/README.md).

The DynamoDB worker, Lambda container, SQS retry path, hourly schedule and Terraform
deployment configuration are implemented and locally tested. See the
[AWS setup and deployment runbook](infra/README.md). Nothing is deployed yet.

Greenhouse tools and catalog data live separately on `feature/JDM-T01-greenhouse-local`; they are not included on this branch. Resume matching, PDF generation,
and email delivery are not connected yet.

Owner-specific [Jobicy planning requests](planning/architecture/job-discovery-and-matching/architecture.md#jobicy-change-requests-2026-12-01) are recorded for teammate review.
