data "aws_caller_identity" "current" {}

data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}

# Latest Ubuntu Server 24.04 LTS (amd64) AMI from Canonical
data "aws_ami" "ubuntu_24_04" {
  most_recent = true
  owners      = ["099720109477"] # Canonical

  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

locals {
  name_prefix = "${var.project_name}-${var.environment}"
  bucket_name = var.s3_bucket_name != "" ? var.s3_bucket_name : "${local.name_prefix}-recordings-${data.aws_caller_identity.current.account_id}"
  key_name    = var.ssh_public_key != "" ? aws_key_pair.deploy[0].key_name : var.existing_key_name
}

# ── SSH Key Pair (optional create) ────────────────────────────────────────────
resource "aws_key_pair" "deploy" {
  count      = var.ssh_public_key != "" ? 1 : 0
  key_name   = "${local.name_prefix}-key"
  public_key = var.ssh_public_key
}

# ── Private S3 Bucket for Encrypted Recordings ────────────────────────────────
resource "aws_s3_bucket" "recordings" {
  bucket = local.bucket_name
}

resource "aws_s3_bucket_public_access_block" "recordings" {
  bucket = aws_s3_bucket.recordings.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "recordings" {
  bucket = aws_s3_bucket.recordings.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_versioning" "recordings" {
  bucket = aws_s3_bucket.recordings.id

  versioning_configuration {
    status = "Enabled"
  }
}

# ── IAM Instance Profile (least-privilege S3 access, no static keys needed) ───
data "aws_iam_policy_document" "ec2_assume_role" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "app_host" {
  name               = "${local.name_prefix}-ec2-role"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume_role.json
}

data "aws_iam_policy_document" "s3_recordings_access" {
  statement {
    sid       = "ListSophiaBucket"
    effect    = "Allow"
    actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
    resources = [aws_s3_bucket.recordings.arn]
  }

  statement {
    sid       = "ManageSophiaObjects"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload"]
    resources = ["${aws_s3_bucket.recordings.arn}/*"]
  }
}

resource "aws_iam_role_policy" "s3_recordings_access" {
  name   = "${local.name_prefix}-s3-recordings"
  role   = aws_iam_role.app_host.id
  policy = data.aws_iam_policy_document.s3_recordings_access.json
}

resource "aws_iam_instance_profile" "app_host" {
  name = "${local.name_prefix}-ec2-profile"
  role = aws_iam_role.app_host.name
}

# ── Security Group ────────────────────────────────────────────────────────────
resource "aws_security_group" "app_host" {
  name        = "${local.name_prefix}-sg"
  description = "Sophia single-host EC2 security group"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description = "SSH access"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = var.admin_ssh_cidrs
  }

  ingress {
    description = "HTTP (Caddy ACME challenge & HTTPS redirect)"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  ingress {
    description = "HTTPS (Caddy TLS for app & voice signaling)"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  ingress {
    description = "LiveKit WebRTC TCP fallback"
    from_port   = 7881
    to_port     = 7881
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  ingress {
    description = "LiveKit WebRTC UDP media"
    from_port   = 50000
    to_port     = 60000
    protocol    = "udp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  dynamic "ingress" {
    for_each = length(var.sip_allowed_cidrs) > 0 ? [1] : []
    content {
      description = "SIP signaling UDP"
      from_port   = 5060
      to_port     = 5060
      protocol    = "udp"
      cidr_blocks = var.sip_allowed_cidrs
    }
  }

  dynamic "ingress" {
    for_each = length(var.sip_allowed_cidrs) > 0 ? [1] : []
    content {
      description = "SIP signaling TCP"
      from_port   = 5060
      to_port     = 5060
      protocol    = "tcp"
      cidr_blocks = var.sip_allowed_cidrs
    }
  }

  dynamic "ingress" {
    for_each = length(var.sip_allowed_cidrs) > 0 ? [1] : []
    content {
      description = "SIP RTP media"
      from_port   = 10000
      to_port     = 20000
      protocol    = "udp"
      cidr_blocks = var.sip_allowed_cidrs
    }
  }

  egress {
    description = "All outbound traffic"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# ── EC2 Host & Static Elastic IP ──────────────────────────────────────────────
resource "aws_instance" "app_host" {
  ami                         = data.aws_ami.ubuntu_24_04.id
  instance_type               = var.instance_type
  subnet_id                   = data.aws_subnets.default.ids[0]
  vpc_security_group_ids      = [aws_security_group.app_host.id]
  iam_instance_profile        = aws_iam_instance_profile.app_host.name
  key_name                    = local.key_name != "" ? local.key_name : null
  associate_public_ip_address = true

  metadata_options {
    http_tokens                 = "required" # Enforce IMDSv2
    http_put_response_hop_limit = 2          # Required for containers using instance role
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = var.root_volume_size_gb
    encrypted             = true
    delete_on_termination = true
  }

  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    app_domain   = var.app_domain
    voice_domain = var.voice_domain
    s3_bucket    = aws_s3_bucket.recordings.id
    aws_region   = var.aws_region
  })

  user_data_replace_on_change = false

  tags = {
    Name = "sophia calling agent"
  }
}

resource "aws_eip" "app_host" {
  domain   = "vpc"
  instance = aws_instance.app_host.id

  tags = {
    Name = "sophia calling agent"
  }
}
