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
    '{ Effect = "Allow", Action = ["dynamodb:Query"], Resource = [var.table_arn, "*"] }',
    '{ Effect = "Allow", Action = ["dynamodb:Get*"], Resource = "*" }',
    '{ Effect = "Allow", Action = ["s3:Get*"], Resource = ["*"] }',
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


def policy_document(statement):
    return f'data "aws_iam_policy_document" "x" {{\n  {statement}\n}}\n'


@pytest.mark.parametrize("statement", [
    # effect defaults to Allow
    'statement {\n    actions   = ["dynamodb:GetItem"]\n    resources = ["*"]\n  }',
    'statement {\n    effect    = "Allow"\n    actions   = ["s3:PutObject"]\n    resources = [aws_s3_bucket.x.arn, "*"]\n  }',
    'statement {\n    sid     = "Read"\n    actions = ["secretsmanager:GetSecretValue"]\n    resources = ["*"]\n'
    '    condition {\n      test     = "StringEquals"\n      variable = "aws:x"\n      values   = ["y"]\n    }\n  }',
])
def test_a_policy_document_granting_data_on_every_resource_fails(tmp_path, statement):
    root = write(tmp_path, policy_document(statement))
    assert len(findings(root)) == 1


@pytest.mark.parametrize("statement", [
    'statement {\n    actions   = ["dynamodb:GetItem"]\n    resources = [var.table_arn]\n  }',
    'statement {\n    actions   = ["cognito-idp:*", "apigateway:*"]\n    resources = ["*"]\n  }',
    'statement {\n    effect    = "Deny"\n    actions   = ["dynamodb:GetItem"]\n    resources = ["*"]\n  }',
    'statement {\n    actions   = ["logs:CreateLogStream"]\n    resources = ["arn:aws:logs:*:*:*"]\n  }',
])
def test_a_scoped_or_non_data_policy_document_passes(tmp_path, statement):
    root = write(tmp_path, policy_document(statement))
    assert findings(root) == []


def test_a_marked_policy_document_statement_is_allowed(tmp_path):
    root = write(tmp_path, policy_document('# iam-check: allow-wildcard the reason\n'
                                           '  statement {\n    actions   = ["dynamodb:GetItem"]\n    resources = ["*"]\n  }'))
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
