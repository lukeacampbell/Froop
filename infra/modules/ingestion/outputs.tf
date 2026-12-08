output "function_name" { value = aws_lambda_function.scraper.function_name }
output "queue_url" { value = aws_sqs_queue.scrape.url }
output "dead_letter_queue_url" { value = aws_sqs_queue.dead_letter.url }
output "schedule_name" { value = aws_scheduler_schedule.discovery.name }

output "render_queue_arn" { value = aws_sqs_queue.render.arn }
output "render_dead_letter_queue_name" { value = aws_sqs_queue.render_dlq.name }
output "render_queue_visibility_timeout_seconds" { value = aws_sqs_queue.render.visibility_timeout_seconds }
output "render_queue_url" { value = aws_sqs_queue.render.url }
output "render_dead_letter_queue_url" { value = aws_sqs_queue.render_dlq.url }

output "match_queue_url" { value = aws_sqs_queue.match.url }
output "match_queue_arn" { value = aws_sqs_queue.match.arn }
output "match_dead_letter_queue_url" { value = aws_sqs_queue.match_dlq.url }
output "matcher_function_name" { value = try(aws_lambda_function.matcher[0].function_name, null) }
output "matcher_recovery_schedule_name" { value = try(aws_scheduler_schedule.matcher_recovery[0].name, null) }
output "matcher_recovery_schedule_dlq_url" { value = try(aws_sqs_queue.matcher_recovery_schedule_dlq[0].url, null) }
output "matcher_recovery_async_dlq_url" { value = try(aws_sqs_queue.matcher_recovery_async_dlq[0].url, null) }
