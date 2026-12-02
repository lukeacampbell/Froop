# Development composition

JDM-T12 implements only the discovery slice here. Shared operations own the final
environment composition. Consume the existing shared DynamoDB table, ECR repository,
SNS alarm topic and bootstrap roles/state bucket. Never replace or duplicate them.
Keep the schedule off for the initial review. No deploy has been authorized yet.
