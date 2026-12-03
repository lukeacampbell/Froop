# WEB-T03: what the dashboard's build and the team need. None of these is a secret.

output "api_url" {
  description = "The API's base URL. VITE_API_URL."
  value       = aws_apigatewayv2_api.http.api_endpoint
}

output "api_id" {
  description = "The HTTP API's ID."
  value       = aws_apigatewayv2_api.http.id
}

output "api_function_name" {
  description = "The API Lambda's name, for logs and for deploying a new image."
  value       = aws_lambda_function.api.function_name
}
