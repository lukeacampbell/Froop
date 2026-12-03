"""OPS-T03: tests for scripts/check_plan.py."""
import json

from check_plan import deletions, main


def plan(*changes):
    return {"resource_changes": [{"address": address, "change": {"actions": actions}} for address, actions in changes]}


def write(tmp_path, data):
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def test_creates_updates_and_no_ops_pass(tmp_path):
    data = plan(("module.ingestion[0].aws_lambda_function.scraper", ["update"]),
                ("module.data.aws_dynamodb_table.main", ["no-op"]),
                ("module.ops.aws_sns_topic.alarms", ["create"]))
    assert deletions(data) == []
    assert main([write(tmp_path, data)]) == 0


def test_dropping_a_deployed_module_fails(tmp_path):
    # A discovery-only deploy with no API image would plan the app module away.
    data = plan(("module.app[0].aws_lambda_function.api", ["delete"]),
                ("module.app[0].aws_cloudfront_distribution.dashboard", ["delete"]),
                ("module.ingestion[0].aws_lambda_function.scraper", ["update"]))
    assert deletions(data) == ["module.app[0].aws_lambda_function.api",
                               "module.app[0].aws_cloudfront_distribution.dashboard"]
    assert main([write(tmp_path, data)]) == 1


def test_a_replacement_counts_as_a_delete(tmp_path):
    data = plan(("module.data.aws_s3_bucket.this[\"uploads\"]", ["delete", "create"]))
    assert main([write(tmp_path, data)]) == 1


def test_allow_destroy_lets_an_intended_delete_through(tmp_path):
    data = plan(("module.app[0].aws_lambda_function.api", ["delete"]))
    assert main([write(tmp_path, data), "--allow-destroy"]) == 0


def test_a_plan_with_no_changes_passes(tmp_path):
    assert main([write(tmp_path, {"format_version": "1.2"})]) == 0
