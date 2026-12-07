"""OPS-T08 criteria 2 to 4, across folders (checked from the .tf text, no AWS).

The dashboard and the Bedrock cap alarms are in infra/modules/ops (tests in its tftest files).
These tests keep the dashboard's metric names in step with the logging helper, and check that
each alarm OPS-T08 lists exists in the module that owns the resource and notifies the topic.
"""
import re
from pathlib import Path

from froop_logging import METRICS

ROOT = Path(__file__).resolve().parent.parent
MODULES = ROOT / "infra" / "modules"


def module_text(name):
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted((MODULES / name).glob("*.tf")))


def alarms(name):
    """Each aws_cloudwatch_metric_alarm block in a module, as text."""
    text = module_text(name)
    return re.findall(r'resource "aws_cloudwatch_metric_alarm" "\w+" \{(.*?)\n\}', text, re.S)


def test_2_and_3_the_dashboard_reads_exactly_the_helpers_metrics():
    text = module_text("ops")
    on_dashboard = set(re.findall(r'namespace = "(Froop/\w+)", name = "(\w+)"', text))
    on_dashboard.add(tuple(re.search(r'bedrock_metric = \{ namespace = "(Froop/\w+)", name = "(\w+)" \}', text).groups()))
    assert on_dashboard == {(namespace, name) for name, (namespace, _unit) in METRICS.items()}


def find_alarm(module, *needles):
    found = [a for a in alarms(module) if all(n in a for n in needles)]
    assert found, f"{module}: no alarm with {needles}"
    for alarm in found:
        assert re.search(r"alarm_actions\s*=\s*\[var\.alarm_topic_arn\]", alarm), f"{module}: alarm doesn't notify the topic"
    return found


def test_4_every_dead_letter_queue_alarms_above_0():
    for module in ("ingestion", "resumes"):
        for alarm in find_alarm(module, '"ApproximateNumberOfMessagesVisible"'):
            assert re.search(r"threshold\s*=\s*0\b", alarm) and '"GreaterThanThreshold"' in alarm
    # One DLQ alarm per dead-letter queue the resumes module owns (parser and render).
    assert len(find_alarm("resumes", '"ApproximateNumberOfMessagesVisible"')) >= 2


def test_4_scrape_errors_alarm():
    find_alarm("ingestion", "FailedRecords")


def test_4_api_5xx_alarms():
    find_alarm("app", '"AWS/ApiGateway"', '"5xx"')


def test_4_ses_bounces_alarm():
    find_alarm("resumes", '"AWS/SES"', '"Bounce"')


def test_4_bedrock_cap_alarms_use_the_helpers_metric_and_notify_the_topic():
    text = module_text("ops")
    block = re.search(r'resource "aws_cloudwatch_metric_alarm" "bedrock_cap" \{(.*?)\n\}', text, re.S).group(1)
    assert "alarm_actions       = [aws_sns_topic.alarms.arn]" in block
    assert re.search(r"hourly\s*=\s*\{ period = 3600", text) and re.search(r"daily\s*=\s*\{ period = 86400", text)
    assert METRICS["BedrockSpendMicroUsd"][0] == "Froop/Bedrock"
