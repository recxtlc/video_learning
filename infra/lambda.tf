locals {
  build = "${path.module}/build"
  env = {
    DATA_BUCKET         = aws_s3_bucket.data.id
    COURSES_TABLE       = aws_dynamodb_table.courses.name
    QUEUE_URL           = aws_sqs_queue.jobs.url
    ACCESS_TOKEN        = random_password.token.result
    VIDEO_LEARNING_LLM  = "bedrock"
    BEDROCK_REGION      = var.bedrock_region != "" ? var.bedrock_region : var.region
    VIDEO_STUDY_MODEL   = var.model
    TRANSCRIBE_LANGUAGE = var.transcribe_language
  }
}

# Shared secret the web UI sends in x-access-token. Read it with:
#   terraform output -raw access_token
resource "random_password" "token" {
  length  = 32
  special = false
}

resource "aws_lambda_layer_version" "deps" {
  layer_name          = "${var.name}-deps"
  filename            = "${local.build}/layer.zip"
  source_code_hash    = filebase64sha256("${local.build}/layer.zip")
  compatible_runtimes = ["python3.12"]
}

# ---------------------------------------------------------------- IAM
data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "app" {
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.api.arn}:*", "${aws_cloudwatch_log_group.worker.arn}:*"]
  }
  statement {
    sid       = "CourseFiles"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${aws_s3_bucket.data.arn}/courses/*"]
  }
  statement {
    sid       = "ListCourseFiles"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.data.arn]
  }
  statement {
    sid       = "Courses"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:Scan"]
    resources = [aws_dynamodb_table.courses.arn]
  }
  statement {
    sid       = "Queue"
    actions   = ["sqs:SendMessage", "sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
    resources = [aws_sqs_queue.jobs.arn]
  }
  statement {
    sid       = "SpeechToText"
    actions   = ["transcribe:StartTranscriptionJob", "transcribe:GetTranscriptionJob"]
    resources = ["*"]
  }
  statement {
    sid       = "Claude"
    actions   = ["bedrock-mantle:CreateInference"]
    resources = ["*"]
  }
}

resource "aws_iam_role" "app" {
  name               = "${var.name}-lambda"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}

resource "aws_iam_role_policy" "app" {
  role   = aws_iam_role.app.id
  policy = data.aws_iam_policy_document.app.json
}

resource "aws_cloudwatch_log_group" "api" {
  name              = "/aws/lambda/${var.name}-api"
  retention_in_days = var.log_retention_days
}

resource "aws_cloudwatch_log_group" "worker" {
  name              = "/aws/lambda/${var.name}-worker"
  retention_in_days = var.log_retention_days
}

# ---------------------------------------------------------------- API
resource "aws_lambda_function" "api" {
  function_name    = "${var.name}-api"
  role             = aws_iam_role.app.arn
  runtime          = "python3.12"
  handler          = "video_learning.app.aws.api_handler"
  filename         = "${local.build}/app.zip"
  source_code_hash = filebase64sha256("${local.build}/app.zip")
  layers           = [aws_lambda_layer_version.deps.arn]
  timeout          = 300 # Feynman feedback is one Claude call; a function URL allows up to 15 min
  memory_size      = 512
  environment { variables = local.env }
  depends_on = [aws_cloudwatch_log_group.api]
}

# A function URL instead of API Gateway: no 30 s limit, nothing to pay when idle.
# The app checks the access token on every request.
resource "aws_lambda_function_url" "api" {
  function_name      = aws_lambda_function.api.function_name
  authorization_type = "NONE"
  cors {
    allow_origins = ["https://${aws_cloudfront_distribution.web.domain_name}"]
    allow_methods = ["GET", "POST", "PUT", "DELETE"]
    allow_headers = ["content-type", "x-access-token"]
    max_age       = 3600
  }
}

# Since October 2025 a public function URL needs both permissions.
resource "aws_lambda_permission" "url" {
  statement_id           = "FunctionUrlPublic"
  action                 = "lambda:InvokeFunctionUrl"
  function_name          = aws_lambda_function.api.function_name
  principal              = "*"
  function_url_auth_type = "NONE"
}

resource "aws_lambda_permission" "url_invoke" {
  statement_id             = "FunctionUrlInvoke"
  action                   = "lambda:InvokeFunction"
  function_name            = aws_lambda_function.api.function_name
  principal                = "*"
  invoked_via_function_url = true
}

# ---------------------------------------------------------------- worker
resource "aws_lambda_function" "worker" {
  function_name    = "${var.name}-worker"
  role             = aws_iam_role.app.arn
  runtime          = "python3.12"
  handler          = "video_learning.app.aws.worker_handler"
  filename         = "${local.build}/app.zip"
  source_code_hash = filebase64sha256("${local.build}/app.zip")
  layers           = [aws_lambda_layer_version.deps.arn]
  timeout          = 900 # steps re-queue themselves before this
  memory_size      = 1024
  ephemeral_storage { size = 2048 }
  environment { variables = local.env }
  depends_on = [aws_cloudwatch_log_group.worker]
}

resource "aws_lambda_event_source_mapping" "jobs" {
  event_source_arn = aws_sqs_queue.jobs.arn
  function_name    = aws_lambda_function.worker.arn
  batch_size       = 1
}

# Amazon Transcribe tells the worker when a job ends.
resource "aws_cloudwatch_event_rule" "transcribe" {
  name = "${var.name}-transcribe-done"
  event_pattern = jsonencode({
    source        = ["aws.transcribe"]
    "detail-type" = ["Transcribe Job State Change"]
    detail = {
      TranscriptionJobStatus = ["COMPLETED", "FAILED"]
      TranscriptionJobName   = [{ prefix = "vl-" }]
    }
  })
}

resource "aws_cloudwatch_event_target" "transcribe" {
  rule = aws_cloudwatch_event_rule.transcribe.name
  arn  = aws_lambda_function.worker.arn
}

resource "aws_lambda_permission" "events" {
  statement_id  = "TranscribeEvents"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.worker.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.transcribe.arn
}
