variable "aws_region" {
  description = "AWS region for all resources"
  type        = string
  default     = "ap-south-1"
}

variable "project_name" {
  description = "Short project identifier used for resource naming"
  type        = string
  default     = "sophia"
}

variable "environment" {
  description = "Deployment environment label"
  type        = string
  default     = "prod"
}

variable "instance_type" {
  description = "EC2 instance type (t3.medium recommended for demo + single voice session)"
  type        = string
  default     = "t3.medium"
}

variable "root_volume_size_gb" {
  description = "Encrypted gp3 root EBS volume size in GiB"
  type        = number
  default     = 30
}

variable "app_domain" {
  description = "Primary HTTPS domain for the Sophia dashboard & API"
  type        = string
  default     = "sophia.iapfsai.com"
}

variable "voice_domain" {
  description = "HTTPS/WSS domain for LiveKit WebRTC signaling"
  type        = string
  default     = "voice.sophia.iapfsai.com"
}

variable "admin_ssh_cidrs" {
  description = "CIDR blocks allowed to SSH into the EC2 host (restrict to your IP in production)"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "sip_allowed_cidrs" {
  description = "Telephony provider CIDRs allowed for SIP (5060) and RTP (10000-20000). Empty disables SIP ingress."
  type        = list(string)
  default     = []
}

variable "ssh_public_key" {
  description = "SSH public key material to create an EC2 key pair. Leave empty if reusing existing_key_name."
  type        = string
  default     = ""
}

variable "existing_key_name" {
  description = "Name of an existing EC2 key pair in aws_region (used when ssh_public_key is empty)."
  type        = string
  default     = ""
}

variable "s3_bucket_name" {
  description = "Optional explicit S3 bucket name for encrypted recordings. Leave empty to auto-generate."
  type        = string
  default     = ""
}
