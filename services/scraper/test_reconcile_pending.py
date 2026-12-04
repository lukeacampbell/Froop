"""Offline cutover tests on the same table schema used by the deployed worker."""
import unittest
from unittest.mock import patch

import boto3
from botocore.exceptions import ClientError
from moto import mock_aws

from dynamo_discovery import decode, encode
from froop_keys import SOURCE_ID, pending_discovery, pending_discovery_item, posting
from froop_keys.testing import create_table
from reconcile_pending import reconcile


@mock_aws
class ReconcileTests(unittest.TestCase):
    def setUp(self):
        self.db = boto3.client("dynamodb", region_name="us-east-1")
        self.table = create_table(self.db)

    def put(self, row):
        self.db.put_item(TableName=self.table, Item=encode(row))

    def get(self, key):
        return decode(self.db.get_item(TableName=self.table, Key=encode(key)).get("Item", {}))

    def legacy(self, job):
        self.put(dict(posting(job), **pending_discovery(job), postingKey=job,
                      sourceId=SOURCE_ID, firstSeenAt=42, discoveryStatus="pending"))

    def run_migration(self, apply=True):
        return reconcile(self.db, self.table, page_size=1, apply=apply)

    def test_dry_run_pagination_cutover_and_replay_after_ack(self):
        quiet = dict(posting("jobicy.1"), discoveryStatus="baseline")
        self.put(quiet)
        for job in ("jobicy.2", "jobicy.3"):
            self.legacy(job)
        existing = dict(pending_discovery_item(SOURCE_ID, "jobicy.3"), itemType="PendingDiscovery",
                        postingKey="jobicy.3", createdAt=50)
        self.put(existing)
        self.assertEqual(self.run_migration(False), {"legacy_markers": 2, "converted": 0})
        self.assertEqual(self.get(posting("jobicy.2"))["discoveryStatus"], "pending")
        self.assertEqual(self.run_migration()["converted"], 2)
        self.assertEqual(self.get(posting("jobicy.1")), quiet)
        self.assertEqual(self.get(pending_discovery_item(SOURCE_ID, "jobicy.1")), {})
        self.assertEqual(self.get(pending_discovery_item(SOURCE_ID, "jobicy.3")), existing)
        key = pending_discovery_item(SOURCE_ID, "jobicy.2")
        self.assertEqual(self.get(key), dict(key, itemType="PendingDiscovery", postingKey="jobicy.2", createdAt=42))
        self.assertNotIn("GSI1SK", self.get(posting("jobicy.2")))
        self.db.delete_item(TableName=self.table, Key=encode(key))
        self.assertEqual(self.run_migration()["legacy_markers"], 0)
        self.assertEqual(self.get(key), {})

    def test_conflicting_target_rolls_back_marker_removal(self):
        job = "jobicy.8"
        self.legacy(job)
        key = pending_discovery_item(SOURCE_ID, job)
        self.put(dict(key, itemType="unexpected"))
        with self.assertRaises(ClientError):
            self.run_migration()
        self.assertEqual(self.get(posting(job))["discoveryStatus"], "pending")
        self.assertEqual(self.get(key)["itemType"], "unexpected")

    def test_lost_response_resumes_without_duplicate_work(self):
        for job in ("jobicy.1", "jobicy.2"):
            self.legacy(job)
        write = self.db.transact_write_items

        def lose_response(**kwargs):
            write(**kwargs)
            raise TimeoutError()

        with patch.object(self.db, "transact_write_items", side_effect=lose_response), self.assertRaises(TimeoutError):
            self.run_migration()
        self.assertEqual(self.run_migration()["converted"], 1)
        for job in ("jobicy.1", "jobicy.2"):
            self.assertEqual(self.get(pending_discovery_item(SOURCE_ID, job))["createdAt"], 42)
