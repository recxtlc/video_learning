resource "random_id" "suffix" {
  byte_length = 4
}

# ---------------------------------------------------------------- course files
resource "aws_s3_bucket" "data" {
  bucket        = "${var.name}-data-${random_id.suffix.hex}"
  force_destroy = false # holds your courses; empty it yourself before `terraform destroy`
}

resource "aws_s3_bucket_public_access_block" "data" {
  bucket                  = aws_s3_bucket.data.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "data" {
  bucket = aws_s3_bucket.data.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}

# The browser PUTs uploads straight to presigned S3 URLs.
resource "aws_s3_bucket_cors_configuration" "data" {
  bucket = aws_s3_bucket.data.id
  cors_rule {
    allowed_methods = ["PUT"]
    allowed_origins = ["https://${aws_cloudfront_distribution.web.domain_name}"]
    allowed_headers = ["content-type"]
    max_age_seconds = 3600
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "data" {
  bucket = aws_s3_bucket.data.id
  rule {
    id     = "abort-incomplete-uploads"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload { days_after_initiation = 2 }
  }
}

# ---------------------------------------------------------------- courses table
resource "aws_dynamodb_table" "courses" {
  name         = "${var.name}-courses"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "id"
  attribute {
    name = "id"
    type = "S"
  }
  point_in_time_recovery { enabled = true }
}

# ---------------------------------------------------------------- job queue
# FIFO, grouped by course: one pipeline step at a time per course, courses in parallel.
resource "aws_sqs_queue" "dlq" {
  name                      = "${var.name}-jobs-dlq.fifo"
  fifo_queue                = true
  message_retention_seconds = 1209600
}

resource "aws_sqs_queue" "jobs" {
  name                       = "${var.name}-jobs.fifo"
  fifo_queue                 = true
  visibility_timeout_seconds = 960 # > the worker's 900 s timeout
  message_retention_seconds  = 345600
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dlq.arn
    maxReceiveCount     = 3
  })
}
