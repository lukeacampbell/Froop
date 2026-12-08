# OPS-T03 criterion 4: the names services and CI need (OPS-I01).
output "table_name" { value = module.data.table_name }
output "uploads_bucket_name" { value = module.data.uploads_bucket_name }
output "resumes_bucket_name" { value = module.data.resumes_bucket_name }
output "static_site_bucket_name" { value = module.data.static_site_bucket_name }
output "signing_key_secret_arn" { value = module.data.signing_key_secret_arn }
output "alarm_topic_arn" { value = module.ops.alarm_topic_arn }
output "dashboard_name" { value = module.ops.dashboard_name }

output "api_url" { value = one(module.app[*].api_url) }
output "dashboard_url" { value = one(module.app[*].dashboard_url) }
output "user_pool_client_id" { value = one(module.app[*].user_pool_client_id) }
output "hosted_ui_domain" { value = one(module.app[*].hosted_ui_domain) }
output "issuer_url" { value = one(module.app[*].issuer_url) }
output "cloudfront_key_pair_id" { value = one(module.app[*].cloudfront_key_pair_id) }
output "distribution_id" { value = one(module.app[*].distribution_id) }

output "discovery_queue_url" { value = one(module.ingestion[*].queue_url) }
output "discovery_function_name" { value = one(module.ingestion[*].function_name) }
output "discovery_dead_letter_queue_url" { value = one(module.ingestion[*].dead_letter_queue_url) }
output "matcher_function_name" { value = one(module.ingestion[*].matcher_function_name) }
output "matcher_recovery_schedule_name" { value = one(module.ingestion[*].matcher_recovery_schedule_name) }
output "match_queue_url" { value = one(module.ingestion[*].match_queue_url) }
output "match_dead_letter_queue_url" { value = one(module.ingestion[*].match_dead_letter_queue_url) }
output "render_queue_arn" { value = one(module.ingestion[*].render_queue_arn) }
output "render_queue_url" { value = one(module.ingestion[*].render_queue_url) }
output "render_dead_letter_queue_name" { value = one(module.ingestion[*].render_dead_letter_queue_name) }
output "render_queue_visibility_timeout_seconds" { value = one(module.ingestion[*].render_queue_visibility_timeout_seconds) }

# The spend caps in the units the budget package counts (JDM-I04): whole micro-USD.
output "bedrock_caps_micro_usd" { value = local.bedrock_caps_micro_usd }

output "parser_function_name" { value = one(module.resumes[*].parser_function_name) }
output "parser_dead_letter_queue_url" { value = one(module.resumes[*].parser_dead_letter_queue_url) }
output "renderer_function_name" { value = one(module.resumes[*].renderer_function_name) }
output "notifier_function_name" { value = one(module.resumes[*].notifier_function_name) }
