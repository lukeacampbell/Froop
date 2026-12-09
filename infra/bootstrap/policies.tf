# OPS-T02 and OPS-T11 criteria 5 and 6: what the CI roles may do.

locals {
  arn_prefix = "arn:aws"
  region     = var.aws_region
  boundary   = aws_iam_policy.boundary.arn
  protected = [
    "arn:aws:iam::${local.account}:role/froop-github-deploy",
    "arn:aws:iam::${local.account}:role/froop-github-plan",
    "arn:aws:iam::${local.account}:role/froop-github-smoke",
    "arn:aws:iam::${local.account}:policy/froop-boundary",
    "arn:aws:iam::${local.account}:policy/froop-github-deploy",
  ]
}

# The deploy role manages only froop- resources, and creates roles only inside froop-boundary.
data "aws_iam_policy_document" "deploy" {
  statement {
    sid       = "TerraformState"
    actions   = ["s3:ListBucket", "s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = [aws_s3_bucket.state.arn, "${aws_s3_bucket.state.arn}/*"]
  }
  statement {
    sid       = "EcrLogin"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }
  statement {
    sid = "EcrPush"
    actions = ["ecr:BatchCheckLayerAvailability", "ecr:InitiateLayerUpload", "ecr:UploadLayerPart", "ecr:CompleteLayerUpload",
      "ecr:PutImage", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:DescribeImages", "ecr:DescribeRepositories",
    "ecr:GetRepositoryPolicy", "ecr:SetRepositoryPolicy", "ecr:ListTagsForResource"]
    resources = ["arn:aws:ecr:${local.region}:${local.account}:repository/froop-*"]
  }
  statement {
    sid       = "Lambda"
    actions   = ["lambda:*"]
    resources = ["arn:aws:lambda:${local.region}:${local.account}:function:froop-*"]
  }
  statement {
    sid = "LambdaEventSources"
    actions = ["lambda:CreateEventSourceMapping", "lambda:GetEventSourceMapping", "lambda:UpdateEventSourceMapping",
    "lambda:DeleteEventSourceMapping", "lambda:ListEventSourceMappings", "lambda:TagResource", "lambda:ListTags"]
    resources = ["*"]
  }
  statement {
    sid       = "Queues"
    actions   = ["sqs:CreateQueue", "sqs:DeleteQueue", "sqs:GetQueueAttributes", "sqs:SetQueueAttributes", "sqs:GetQueueUrl", "sqs:TagQueue", "sqs:UntagQueue", "sqs:ListQueueTags"]
    resources = ["arn:aws:sqs:${local.region}:${local.account}:froop-*"]
  }
  statement {
    sid = "TableManagement"
    actions = ["dynamodb:CreateTable", "dynamodb:DeleteTable", "dynamodb:UpdateTable", "dynamodb:DescribeTable",
      "dynamodb:DescribeTimeToLive", "dynamodb:UpdateTimeToLive", "dynamodb:DescribeContinuousBackups",
    "dynamodb:UpdateContinuousBackups", "dynamodb:TagResource", "dynamodb:UntagResource", "dynamodb:ListTagsOfResource"]
    resources = ["arn:aws:dynamodb:${local.region}:${local.account}:table/froop-*"]
  }
  statement {
    sid       = "Buckets"
    actions   = ["s3:*"]
    resources = ["arn:aws:s3:::froop-*"]
  }
  statement {
    sid       = "PublishTheDashboard"
    actions   = ["s3:PutObject", "s3:DeleteObject", "s3:GetObject"]
    resources = ["arn:aws:s3:::froop-*-static-site/*"]
  }
  statement {
    sid       = "Logs"
    actions   = ["logs:*"]
    resources = ["arn:aws:logs:${local.region}:${local.account}:log-group:/aws/lambda/froop-*", "arn:aws:logs:${local.region}:${local.account}:log-group:/aws/lambda/froop-*:*", "arn:aws:logs:${local.region}:${local.account}:log-group:froop-*", "arn:aws:logs:${local.region}:${local.account}:log-group:froop-*:*"]
  }
  statement {
    sid       = "Describe"
    actions   = ["logs:DescribeLogGroups", "cloudwatch:DescribeAlarms", "sns:ListTopics", "scheduler:ListSchedules", "scheduler:ListScheduleGroups", "secretsmanager:ListSecrets", "iam:GetPolicy", "iam:GetPolicyVersion", "iam:ListPolicyVersions", "sts:GetCallerIdentity"]
    resources = ["*"]
  }
  statement {
    sid       = "AlarmsAndDashboards"
    actions   = ["cloudwatch:PutMetricAlarm", "cloudwatch:DeleteAlarms", "cloudwatch:TagResource", "cloudwatch:ListTagsForResource", "cloudwatch:PutDashboard", "cloudwatch:GetDashboard", "cloudwatch:DeleteDashboards"]
    resources = ["arn:aws:cloudwatch:${local.region}:${local.account}:alarm:froop-*", "arn:aws:cloudwatch::${local.account}:dashboard/froop-*"]
  }
  statement {
    sid       = "AlarmTopic"
    actions   = ["sns:*"]
    resources = ["arn:aws:sns:${local.region}:${local.account}:froop-*"]
  }
  statement {
    sid       = "Schedules"
    actions   = ["scheduler:*"]
    resources = ["arn:aws:scheduler:${local.region}:${local.account}:schedule/froop-*/*", "arn:aws:scheduler:${local.region}:${local.account}:schedule-group/froop-*"]
  }
  statement {
    sid = "SecretMetadataOnly"
    actions = ["secretsmanager:CreateSecret", "secretsmanager:DeleteSecret", "secretsmanager:DescribeSecret", "secretsmanager:UpdateSecret",
      "secretsmanager:RestoreSecret", "secretsmanager:TagResource", "secretsmanager:UntagResource",
    "secretsmanager:GetResourcePolicy", "secretsmanager:PutResourcePolicy", "secretsmanager:DeleteResourcePolicy"]
    resources = ["arn:aws:secretsmanager:${local.region}:${local.account}:secret:froop-*"]
  }
  statement {
    sid       = "SignInApiAndCdn"
    actions   = ["cognito-idp:*", "apigateway:*", "cloudfront:*"]
    resources = ["*"]
  }
  statement {
    sid       = "Budget"
    actions   = ["budgets:*"]
    resources = ["arn:aws:budgets::${local.account}:budget/froop-*"]
  }
  statement {
    sid       = "RolesInsideTheBoundary"
    actions   = ["iam:CreateRole", "iam:PutRolePolicy", "iam:AttachRolePolicy", "iam:DetachRolePolicy", "iam:DeleteRolePolicy", "iam:PutRolePermissionsBoundary", "iam:UpdateAssumeRolePolicy"]
    resources = ["arn:aws:iam::${local.account}:role/froop-*"]
    condition {
      test     = "StringEquals"
      variable = "iam:PermissionsBoundary"
      values   = [local.boundary]
    }
  }
  statement {
    sid       = "ManageFroopRoles"
    actions   = ["iam:GetRole", "iam:GetRolePolicy", "iam:ListRolePolicies", "iam:ListAttachedRolePolicies", "iam:ListInstanceProfilesForRole", "iam:DeleteRole", "iam:TagRole", "iam:UntagRole", "iam:UpdateRole"]
    resources = ["arn:aws:iam::${local.account}:role/froop-*"]
  }
  statement {
    sid       = "PassOnlyToLambdaAndScheduler"
    actions   = ["iam:PassRole"]
    resources = ["arn:aws:iam::${local.account}:role/froop-*"]
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["lambda.amazonaws.com", "scheduler.amazonaws.com"]
    }
  }
  statement {
    sid       = "NeverTheCiRolesOrTheBoundary"
    effect    = "Deny"
    actions   = ["iam:*"]
    resources = local.protected
  }
  statement {
    sid       = "NeverRemoveTheBoundary"
    effect    = "Deny"
    actions   = ["iam:DeleteRolePermissionsBoundary"]
    resources = ["*"]
  }
  statement {
    sid       = "NeverReadStudentData"
    effect    = "Deny"
    actions   = ["dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query", "dynamodb:Scan", "secretsmanager:GetSecretValue"]
    resources = ["*"]
  }
  # IAM's * also matches "/", so "froop-*" above would reach uploads and resumes too.
  statement {
    sid           = "NoObjectsButStateAndDashboard"
    effect        = "Deny"
    actions       = ["s3:GetObject", "s3:GetObjectVersion", "s3:PutObject", "s3:DeleteObject", "s3:DeleteObjectVersion"]
    not_resources = ["${aws_s3_bucket.state.arn}/*", "arn:aws:s3:::froop-*-static-site/*"]
  }
}

# The plan role reads everything Terraform needs to plan, but never student data or the key.
data "aws_iam_policy_document" "plan" {
  statement {
    sid       = "ReadState"
    actions   = ["s3:ListBucket", "s3:GetObject"]
    resources = [aws_s3_bucket.state.arn, "${aws_s3_bucket.state.arn}/*"]
  }
  statement {
    sid       = "TakeTheStateLock"
    actions   = ["s3:PutObject", "s3:DeleteObject"]
    resources = ["${aws_s3_bucket.state.arn}/*.tflock"]
  }
  statement {
    sid           = "NoObjectsOutsideTheState"
    effect        = "Deny"
    actions       = ["s3:GetObject"]
    not_resources = ["${aws_s3_bucket.state.arn}/*"]
  }
  statement {
    sid    = "NeverStudentDataOrTheKey"
    effect = "Deny"
    actions = ["dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query", "dynamodb:Scan", "dynamodb:PartiQLSelect",
      "secretsmanager:GetSecretValue", "sqs:ReceiveMessage", "logs:GetLogEvents", "logs:FilterLogEvents", "logs:StartQuery",
    "cognito-idp:ListUsers", "cognito-idp:AdminGetUser", "cognito-idp:ListUsersInGroup"]
    resources = ["*"]
  }
}

# OPS-T15 criterion 2: the smoke role acts only on dev's resources, and only as OPS-T14's run needs:
# a throwaway Cognito user, the two manual Matcher ticks and a digest, reading and then deleting the
# test user's items and objects, queue depths and one DLQ redrive. ReadOnlyAccess (main.tf) covers
# the plan, quotas, cost counters and logs; nothing here reaches the CI roles or the signing key.
data "aws_iam_policy_document" "smoke" {
  statement {
    sid       = "ReadState"
    actions   = ["s3:ListBucket", "s3:GetObject"]
    resources = [aws_s3_bucket.state.arn, "${aws_s3_bucket.state.arn}/*"]
  }
  statement {
    sid       = "ThrowawayStudent"
    actions   = ["cognito-idp:AdminCreateUser", "cognito-idp:AdminSetUserPassword", "cognito-idp:AdminGetUser", "cognito-idp:AdminDeleteUser", "cognito-idp:ListUsers"]
    resources = ["arn:aws:cognito-idp:${local.region}:${local.account}:userpool/*"]
    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/Environment"
      values   = ["dev"]
    }
  }
  statement {
    sid       = "ManualTicks"
    actions   = ["lambda:InvokeFunction"]
    resources = ["arn:aws:lambda:${local.region}:${local.account}:function:froop-dev-matcher", "arn:aws:lambda:${local.region}:${local.account}:function:froop-dev-notifier"]
  }
  statement {
    sid       = "CleanUpTheTestStudent"
    actions   = ["dynamodb:Query", "dynamodb:GetItem", "dynamodb:DeleteItem", "dynamodb:BatchWriteItem"]
    resources = ["arn:aws:dynamodb:${local.region}:${local.account}:table/froop-dev", "arn:aws:dynamodb:${local.region}:${local.account}:table/froop-dev/index/*"]
  }
  statement {
    sid       = "TestObjects"
    actions   = ["s3:ListBucket", "s3:GetObject", "s3:DeleteObject", "s3:DeleteObjectVersion"]
    resources = ["arn:aws:s3:::froop-dev-*", "arn:aws:s3:::froop-dev-*/*"]
  }
  statement {
    sid       = "QueuesAndOneRedrive"
    actions   = ["sqs:GetQueueAttributes", "sqs:GetQueueUrl", "sqs:ReceiveMessage", "sqs:ChangeMessageVisibility", "sqs:StartMessageMoveTask", "sqs:ListMessageMoveTasks"]
    resources = ["arn:aws:sqs:${local.region}:${local.account}:froop-dev-*"]
  }
  statement {
    sid       = "PoisonMessageForTheRedrive"
    actions   = ["sqs:SendMessage", "sqs:DeleteMessage"] # DeleteMessage: a failed redrive removes its own message (OPS-T14)
    resources = ["arn:aws:sqs:${local.region}:${local.account}:froop-dev-*-dlq"]
  }
  statement {
    # OPS-T14 criterion 4: StartMessageMoveTask needs send permission on the destination queue.
    sid       = "RedriveIntoTheMatchQueue"
    actions   = ["sqs:SendMessage"]
    resources = ["arn:aws:sqs:${local.region}:${local.account}:froop-dev-match"]
  }
  statement {
    # The read-only plan (OPS-TC-12) reads IAM (GetRole, ListRolePolicies...), so only IAM writes are denied.
    sid    = "NeverTheKeyOrIamWrites"
    effect = "Deny"
    actions = ["secretsmanager:GetSecretValue", "sts:AssumeRole", "iam:Create*", "iam:Delete*", "iam:Put*",
      "iam:Attach*", "iam:Detach*", "iam:Update*", "iam:Add*", "iam:Remove*", "iam:Set*", "iam:Tag*",
    "iam:Untag*", "iam:Upload*", "iam:Change*", "iam:Enable*", "iam:Deactivate*", "iam:Reset*", "iam:Resync*", "iam:PassRole"]
    resources = ["*"]
  }
  statement {
    sid           = "NoObjectsOutsideDevAndState"
    effect        = "Deny"
    actions       = ["s3:GetObject", "s3:DeleteObject", "s3:DeleteObjectVersion"]
    not_resources = ["${aws_s3_bucket.state.arn}/*", "arn:aws:s3:::froop-dev-*/*"]
  }
}
