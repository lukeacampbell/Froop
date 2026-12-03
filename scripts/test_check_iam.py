"""OPS-T07 criterion 3: tests for scripts/check_iam.py."""
import pytest

from check_iam import ROOT, findings


def write(tmp_path, body):
    folder = tmp_path / "infra" / "modules" / "x"
    folder.mkdir(parents=True)
    (folder / "main.tf").write_text(body, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("statement", [
    '{ Effect = "Allow", Action = ["dynamodb:GetItem"], Resource = "*" }',
    '{ Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject"], Resource = ["*"] }',
    '{ Effect = "Allow", Action = "secretsmanager:GetSecretValue", Resource = "*" }',
    '{ Effect = "Allow", Action = ["sqs:SendMessage"], Resource = "*",\n  Condition = { StringEquals = { "a" = "b" } } }',
    '{ Effect = "Allow", Action = "*", Resource = "*" }',
])
def test_data_access_on_every_resource_fails(tmp_path, statement):
    root = write(tmp_path, f"policy = jsonencode({{ Statement = [\n  {statement}\n] }})\n")
    assert len(findings(root)) == 1


@pytest.mark.parametrize("statement", [
    '{ Effect = "Allow", Action = ["dynamodb:GetItem"], Resource = var.table_arn }',
    '{ Effect = "Allow", Action = ["ecr:GetAuthorizationToken"], Resource = "*" }',
    '{ Effect = "Allow", Action = ["logs:CreateLogStream"], Resource = "arn:aws:logs:*:*:*" }',
    '{ Effect = "Deny", Action = "s3:*", Resource = "*", Principal = "*" }',
])
def test_scoped_or_non_data_statements_pass(tmp_path, statement):
    root = write(tmp_path, f"policy = jsonencode({{ Statement = [\n  {statement}\n] }})\n")
    assert findings(root) == []


def test_a_marked_statement_is_allowed(tmp_path):
    root = write(tmp_path, 'policy = jsonencode({ Statement = [\n'
                           '  # iam-check: allow-wildcard permissions boundary: role policies narrow it\n'
                           '  { Effect = "Allow", Action = ["dynamodb:GetItem"], Resource = "*" }\n] })\n')
    assert findings(root) == []


def test_a_secret_value_in_terraform_fails(tmp_path):
    root = write(tmp_path, 'resource "aws_secretsmanager_secret_version" "key" {\n  secret_string = "x"\n}\n')
    assert len(findings(root)) == 1


def test_the_repository_passes():
    assert findings(ROOT) == []
