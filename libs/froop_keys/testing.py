"""Shared moto table fixture (DB-T01 criterion 7).

Every unit test that touches DynamoDB builds its table here, from the same
infra/modules/data/table.json that Terraform deploys, so tests and the real
table can't drift. Test-only: Lambda images don't ship the JSON file.
"""
import json
from pathlib import Path

TABLE_JSON = Path(__file__).resolve().parents[2] / "infra" / "modules" / "data" / "table.json"


def table_definition():
    """The parsed table.json: {"ttlAttribute": ..., "table": CreateTable fields}."""
    with TABLE_JSON.open(encoding="utf-8") as handle:
        return json.load(handle)


def create_table(client, name="froop-test"):
    """Create the Froop table on a boto3 DynamoDB client (use inside moto's mock_aws)."""
    definition = table_definition()
    client.create_table(TableName=name, **definition["table"])
    client.update_time_to_live(
        TableName=name,
        TimeToLiveSpecification={"Enabled": True, "AttributeName": definition["ttlAttribute"]},
    )
    return name
