"""DB-T01: the table definition, one test per acceptance criterion."""
import boto3
import pytest
from moto import mock_aws

from froop_keys.testing import create_table, table_definition


@pytest.fixture
def table():
    return table_definition()["table"]


def gsi(table, name):
    return next(index for index in table["GlobalSecondaryIndexes"] if index["IndexName"] == name)


def test_1_string_pk_sk_and_on_demand(table):
    types = {a["AttributeName"]: a["AttributeType"] for a in table["AttributeDefinitions"]}
    assert table["KeySchema"] == [{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}]
    assert types["PK"] == types["SK"] == "S"
    assert table["BillingMode"] == "PAY_PER_REQUEST"
    assert "ProvisionedThroughput" not in table


@pytest.mark.parametrize("name", ["GSI1", "GSI2", "GSI3"])
def test_2_to_4_three_global_indexes_with_string_keys(table, name):
    types = {a["AttributeName"]: a["AttributeType"] for a in table["AttributeDefinitions"]}
    keys = gsi(table, name)["KeySchema"]
    assert keys == [{"AttributeName": f"{name}PK", "KeyType": "HASH"}, {"AttributeName": f"{name}SK", "KeyType": "RANGE"}]
    assert types[f"{name}PK"] == types[f"{name}SK"] == "S"


def test_4_no_local_secondary_index(table):
    assert "LocalSecondaryIndexes" not in table
    assert len(table["GlobalSecondaryIndexes"]) == 3


def test_5_projections_hold_only_what_readers_need(table):
    assert gsi(table, "GSI1")["Projection"] == {
        "ProjectionType": "INCLUDE", "NonKeyAttributes": ["title", "location", "expiresAt", "availability"]}
    assert gsi(table, "GSI2")["Projection"] == {"ProjectionType": "KEYS_ONLY"}
    assert gsi(table, "GSI3")["Projection"] == {
        "ProjectionType": "INCLUDE",
        "NonKeyAttributes": ["createdAt", "renderStatus", "notifyStatus", "appliedAt", "generation", "pdfKey", "title", "company", "location"]}


def test_6_ttl_attribute_is_expires_at():
    assert table_definition()["ttlAttribute"] == "expiresAt"


@mock_aws
def test_7_fixture_builds_the_same_table_in_moto():
    client = boto3.client("dynamodb", region_name="us-east-1")
    name = create_table(client)
    described = client.describe_table(TableName=name)["Table"]
    assert {i["IndexName"] for i in described["GlobalSecondaryIndexes"]} == {"GSI1", "GSI2", "GSI3"}
    ttl = client.describe_time_to_live(TableName=name)["TimeToLiveDescription"]
    assert ttl["AttributeName"] == "expiresAt" and ttl["TimeToLiveStatus"] == "ENABLED"


@mock_aws
def test_2_recent_postings_query_returns_newest_published_first():
    client = boto3.client("dynamodb", region_name="us-east-1")
    name = create_table(client)
    for published, key in [("2026-12-01T10:00:00Z", "jobicy.1"), ("2026-12-02T09:00:00Z", "jobicy.2")]:
        client.put_item(TableName=name, Item={
            "PK": {"S": f"POSTING#{key}"}, "SK": {"S": "META"},
            "GSI1PK": {"S": "SOURCE#jobicy.engineering#POSTINGS"}, "GSI1SK": {"S": f"{published}#{key}"},
            "title": {"S": "Software Intern"}, "description": {"S": "not projected"}})
    rows = client.query(TableName=name, IndexName="GSI1", KeyConditionExpression="GSI1PK = :pk",
                        ExpressionAttributeValues={":pk": {"S": "SOURCE#jobicy.engineering#POSTINGS"}},
                        ScanIndexForward=False)["Items"]
    assert [r["GSI1SK"]["S"] for r in rows] == ["2026-12-02T09:00:00Z#jobicy.2", "2026-12-01T10:00:00Z#jobicy.1"]
    assert "description" not in rows[0] and rows[0]["title"]["S"] == "Software Intern"
