# Criterion 1: the table exactly as DB-T01's table.json defines it.
locals {
  definition = jsondecode(file("${path.module}/table.json"))
  table      = local.definition.table
}

resource "aws_dynamodb_table" "main" {
  name                        = coalesce(var.table_name, var.name_prefix)
  billing_mode                = local.table.BillingMode
  hash_key                    = one([for k in local.table.KeySchema : k.AttributeName if k.KeyType == "HASH"])
  range_key                   = one([for k in local.table.KeySchema : k.AttributeName if k.KeyType == "RANGE"])
  deletion_protection_enabled = var.table_deletion_protection

  dynamic "attribute" {
    for_each = local.table.AttributeDefinitions
    content {
      name = attribute.value.AttributeName
      type = attribute.value.AttributeType
    }
  }

  dynamic "global_secondary_index" {
    for_each = local.table.GlobalSecondaryIndexes
    content {
      name               = global_secondary_index.value.IndexName
      hash_key           = one([for k in global_secondary_index.value.KeySchema : k.AttributeName if k.KeyType == "HASH"])
      range_key          = one([for k in global_secondary_index.value.KeySchema : k.AttributeName if k.KeyType == "RANGE"])
      projection_type    = global_secondary_index.value.Projection.ProjectionType
      non_key_attributes = try(global_secondary_index.value.Projection.NonKeyAttributes, null)
    }
  }

  ttl {
    attribute_name = local.definition.ttlAttribute
    enabled        = true
  }

  point_in_time_recovery {
    enabled = var.table_point_in_time_recovery
  }
}
