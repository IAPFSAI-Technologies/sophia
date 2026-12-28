output "server_ipv4" {
  description = "Static Elastic IPv4 address to point Cloudflare DNS A records to"
  value       = aws_eip.app_host.public_ip
}

output "instance_id" {
  description = "EC2 instance ID"
  value       = aws_instance.app_host.id
}

output "s3_bucket_name" {
  description = "Private encrypted S3 bucket for call recordings"
  value       = aws_s3_bucket.recordings.id
}

output "app_url" {
  description = "Primary HTTPS application URL"
  value       = "https://${var.app_domain}"
}

output "voice_url" {
  description = "LiveKit WebSocket URL"
  value       = "wss://${var.voice_domain}"
}

output "cloudflare_dns_records" {
  description = "Add these A records in Cloudflare (Proxy status: DNS only / grey cloud for TLS + WebRTC)"
  value = {
    app = {
      type    = "A"
      name    = var.app_domain
      content = aws_eip.app_host.public_ip
      proxied = false
    }
    voice = {
      type    = "A"
      name    = var.voice_domain
      content = aws_eip.app_host.public_ip
      proxied = false
    }
  }
}
