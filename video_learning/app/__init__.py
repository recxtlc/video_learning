"""The web app: an HTTP API, a processing pipeline and a browser UI.

The same code runs two ways:
  - locally:  `video-web` (files in a folder, work in a background thread)
  - on AWS:   Lambda + S3 + DynamoDB + SQS + Transcribe + Bedrock (see infra/)
"""
