variable "name" {
  description = "Prefix for every resource name."
  type        = string
  default     = "video-learning"
}

variable "region" {
  description = "AWS region. It must offer Claude in Amazon Bedrock and Amazon Transcribe (eu-west-1, us-east-1, ...)."
  type        = string
  default     = "eu-west-1"
}

variable "model" {
  description = "Claude model ID in Amazon Bedrock."
  type        = string
  default     = "anthropic.claude-sonnet-5-5"
}

variable "bedrock_region" {
  description = "Region for Claude calls, if different from var.region (empty = same)."
  type        = string
  default     = ""
}

variable "transcribe_language" {
  description = "Language of the videos, for Amazon Transcribe (en-US, en-GB, ...)."
  type        = string
  default     = "en-US"
}

variable "log_retention_days" {
  type    = number
  default = 14
}
