output "renderer_function_name" { value = aws_lambda_function.renderer.function_name }
output "notifier_function_name" { value = aws_lambda_function.notifier.function_name }
output "notifier_function_arn" { value = aws_lambda_function.notifier.arn }
output "renderer_timeout_seconds" {
  description = "JDM-T10 sets the render queue's visibility timeout to at least 6 times this."
  value       = aws_lambda_function.renderer.timeout
}
