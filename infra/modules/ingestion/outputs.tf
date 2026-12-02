output "function_name" { value = aws_lambda_function.scraper.function_name }
output "queue_url" { value = aws_sqs_queue.scrape.url }
output "dead_letter_queue_url" { value = aws_sqs_queue.dead_letter.url }
output "schedule_name" { value = aws_scheduler_schedule.discovery.name }
