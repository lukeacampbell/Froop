"""OPS-T08 criterion 4: the OPS-I04 alarms exist and all go to the team's SNS topic (checked from the .tf text).

The DLQ, scrape-error, API 5xx, and SES bounce alarms live in the modules that own those resources
(OPS-I01); the Bedrock spend alarms are in infra/modules/ops (tested by its terraform test).
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULES = ROOT / "infra" / "modules"


def alarms():
    found = {}
    for path in MODULES.glob("*/*.tf"):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r'resource "aws_cloudwatch_metric_alarm" "(\w+)" \{(.*?)\n\}', text, re.S):
            found[f"{path.parent.name}.{match.group(1)}"] = match.group(2)
    return found


def setting(body, name):
    match = re.search(rf"^\s*{name}\s*=\s*(.+)$", body, re.M)
    return match.group(1).strip() if match else None


def test_4_every_alarm_notifies_the_team_topic():
    found = alarms()
    assert len(found) >= 8
    for name, body in found.items():
        assert setting(body, "alarm_actions") in ("[var.alarm_topic_arn]", "[aws_sns_topic.alarms.arn]"), name


def test_4_dlq_depth_above_zero():
    found = alarms()
    for name in ("ingestion.dlq", "resumes.render_dlq", "resumes.parser_dlq"):
        body = found[name]
        assert setting(body, "metric_name") == '"ApproximateNumberOfMessagesVisible"', name
        assert setting(body, "threshold") == "0" and setting(body, "comparison_operator") == '"GreaterThanThreshold"', name


def test_4_scrape_errors():
    body = alarms()["ingestion.worker_errors"]
    assert '"Errors"' in body and '"FailedRecords"' in body and setting(body, "threshold") == "0"


def test_4_api_5xx():
    body = alarms()["app.api_5xx"]
    assert setting(body, "namespace") == '"AWS/ApiGateway"' and setting(body, "metric_name") == '"5xx"'


def test_4_ses_bounces():
    body = alarms()["resumes.ses_bounces"]
    assert setting(body, "namespace") == '"AWS/SES"' and setting(body, "metric_name") == '"Bounce"'


def test_4_bedrock_spend_at_a_percentage_of_the_hourly_and_daily_caps():
    body = alarms()["ops.bedrock_spend"]
    assert setting(body, "metric_name") == '"BedrockSpendUSD"'
    assert setting(body, "threshold") == "each.value.cap * var.bedrock_alarm_percent / 100"
