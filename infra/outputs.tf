output "site_url" {
  description = "Open this in a browser."
  value       = "https://${aws_cloudfront_distribution.web.domain_name}"
}

output "api_url" {
  value = aws_lambda_function_url.api.function_url
}

output "access_token" {
  description = "Paste into the site when it asks. terraform output -raw access_token"
  value       = random_password.token.result
  sensitive   = true
}

output "data_bucket" {
  value = aws_s3_bucket.data.id
}

output "dead_letter_queue" {
  description = "Pipeline steps that failed 3 times end up here."
  value       = aws_sqs_queue.dlq.url
}
