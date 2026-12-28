# Sophia on AWS (Mumbai) — low-cost single-host deployment

This is an operator-run deployment. It does not create AWS resources or incur charges by itself.

## Architecture and cost controls

- One Ubuntu EC2 host in **ap-south-1 (Mumbai)** runs the existing Docker Compose stack.
- Start with **t3.medium (4 GiB)** for synthetic/demo testing, one concurrent voice session, and conservative limits. Move to t3.large only after measuring CPU/RAM and actual concurrency. A single-host stack is not high availability.
- Use a small gp3 EBS volume sized for OS, Docker images and temporary data. Keep recordings and database backups in private S3.
- Use an EC2 instance profile (IAM role) for S3. Do not create long-lived AWS access keys.
- Keep `DEMO_MODE=true` and `DIALER=simulate` until the authority, consent, telephony and security approvals are complete.
- Sarvam is the external speech provider and is billed separately. This deployment does not make STT/TTS free. Keep calls short, enforce call duration limits, and monitor Sarvam usage.
- Do not run a separate Redis/LiveKit Cloud/Render worker for this self-hosted mode.

AWS charges continue while an EC2 instance, EBS volume, snapshots, Elastic IP/public IPv4, S3 storage or data transfer are allocated. Stop/delete resources when not in use. Check the AWS Pricing Calculator for current Mumbai prices before launch.

## 1. DNS and AWS resources

1. Create an EC2 key pair and a security group in ap-south-1.
2. Launch Ubuntu Server 24.04 LTS, t3.medium for initial demo, 30–40 GiB gp3 EBS, encrypted volume.
3. Attach an EC2 IAM instance profile with the policy in [s3-instance-role-policy.json](./s3-instance-role-policy.json), replacing the bucket name.
4. Create a private S3 bucket in ap-south-1. Enable Block Public Access, bucket versioning if affordable, and default SSE-S3 encryption. Add a lifecycle policy to expire old backups according to the approved retention period.
5. Allocate an Elastic IP only if a stable IP is needed; note that public IPv4/EIP charges may apply.
6. Create DNS A records for `app.your-domain` and `voice.your-domain` pointing to the EC2 public/Elastic IP. The root domain can be used instead of app subdomain if desired.

## 2. Security group

Allow only the required inbound ports:

| Port | Protocol | Source | Purpose |
|---|---|---|---|
| 22 | TCP | Your fixed admin IP only | SSH |
| 80, 443 | TCP | 0.0.0.0/0 | Caddy HTTP challenge / HTTPS |
| 7881 | TCP | 0.0.0.0/0 | LiveKit WebRTC TCP fallback |
| 50000–60000 | UDP | 0.0.0.0/0 | LiveKit WebRTC media |
| 5060 | UDP/TCP | SIP provider IP ranges only | SIP signalling, only when SIP trunk is configured |
| 10000–20000 | UDP | SIP provider IP ranges only | SIP RTP, only when SIP trunk is configured |

Do **not** expose 5432, 6379, 8000, 7880, or admin endpoints publicly. Restrict SIP/RTP source ranges to the telephony provider's published IP ranges; do not open SIP to the entire internet. Review current LiveKit networking documentation before enabling production calls.

## 3. Bootstrap

SSH into the instance as `ubuntu`, then:

```bash
git clone https://github.com/IAPFSAI-Technologies/sophia.git
cd sophia
bash deploy/aws/bootstrap-ubuntu.sh
```

The bootstrap installs Docker Engine/Compose, clones/updates the repository under `/opt/sophia`, creates private environment templates and a 2 GiB swap file. Log out and back in after it finishes.

## 4. Configure secrets (never commit them)

Edit `/opt/sophia/.env` and `/opt/sophia/backend/.env`. Set file permissions to 600.

Root `.env`:
- `DOMAIN`: base domain, e.g. `example.com` (Caddy serves `example.com` and `voice.example.com`).
- `POSTGRES_PASSWORD`: unique long random password.
- `LIVEKIT_API_KEY` and `LIVEKIT_API_SECRET`: generate unique random values.
- `AWS_REGION=ap-south-1`, `AWS_S3_BUCKET`: private bucket name.

Backend `backend/.env`:
- `SARVAM_API_KEY`, `DATA_KEY`, and one-time `INITIAL_ADMIN_SETUP_TOKEN`.
- Set `LIVEKIT_URL=ws://127.0.0.1:7880`, `LIVEKIT_PUBLIC_URL=wss://voice.example.com`.
- Set the same `LIVEKIT_API_KEY` and `LIVEKIT_API_SECRET` values as root `.env`.
- Keep `DEMO_MODE=true`, `DIALER=simulate`, `SECURE_COOKIES=true`.
- Leave SIP trunk fields empty until an approved SIP provider is configured.

Generate secrets locally on the instance:
```bash
openssl rand -hex 32   # passwords / API secret / one-time setup token
python3 -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())' # DATA_KEY after backend dependencies are installed, or use a trusted local Python env
```

Never reuse a production `DATA_KEY` casually: changing it makes existing encrypted database fields and recordings unreadable. Back it up securely outside the server.

The compose files load root `.env` for interpolation and both `.env` files into application containers. Do not paste secret values into GitHub issues, chat, or source files.

## 5. Deploy and verify

```bash
cd /opt/sophia
bash deploy/aws/deploy.sh
docker compose ps
docker compose logs --tail=100 api agent livekit caddy
curl -fsS https://YOUR_DOMAIN/api/health
```

First run uses synthetic/demo data. Create the first administrator with the temporary setup token and remove that token from `backend/.env` after setup.

The voice agent is a dedicated Compose service built from `Dockerfile.voice`; the API dispatches `property-tax-agent` and the agent joins the local LiveKit server. Verify logs show agent registration and job acceptance before testing a browser call. Browser call must connect to `wss://voice.YOUR_DOMAIN`.

## 6. S3 recordings and database backups

The app encrypts recordings with `DATA_KEY` before upload. On AWS, `backend/app/storage.py` uses the EC2 instance role and `AWS_S3_BUCKET`; static AWS keys and a third-party S3 endpoint are not required.

Run a manual PostgreSQL backup:
```bash
cd /opt/sophia
bash deploy/aws/backup-postgres.sh
```

Schedule it with cron only after testing restore. A backup is not proven until a restore test succeeds. Configure S3 lifecycle expiration to match the approved data-retention policy.

## 7. Voice latency and cost profile

The existing agent keeps Sarvam realtime STT, Sarvam TTS and Silero VAD. The agent uses streaming speech recognition, VAD turn detection and interruption handling; the current brain response is still generated before TTS playback for each turn, so do not advertise true token-to-audio streaming until it is implemented and measured. Browser echo cancellation remains a client responsibility.

Cost controls:
- Start with one concurrent call; do not scale replicas until load-tested.
- Keep the configured 300-second maximum call duration and campaign attempt limits.
- Use demo/simulated calls before SIP.
- Track per-call STT/TTS/LLM and telephony usage.
- Do not use an always-on GPU; speech and language APIs remain external.
- Consider Amazon Bedrock only after confirming an India inference profile and comparing measured cost/latency with Sarvam.

## 8. Production go-live checklist

- [ ] DNS and HTTPS valid for app and voice subdomains.
- [ ] EC2 role can access only the named S3 bucket.
- [ ] Postgres and Redis ports are loopback-only.
- [ ] LiveKit UDP media works from real browsers/networks.
- [ ] Agent joins the correct room and AI speaks first.
- [ ] Barge-in, false-interruption and echo tests pass on laptop/mobile.
- [ ] Hindi, Kannada, English and mixed-language tests pass.
- [ ] S3 upload and database backup restore verified.
- [ ] SIP provider configured and source IPs restricted (if outbound phone calls are required).
- [ ] Data residency, consent, recording disclosure, retention and authority approvals confirmed.
- [ ] Load test completed before increasing concurrency.

This repository configuration does not launch EC2, create DNS, provision S3, register a SIP trunk, or approve real citizen calling. Those are account-side actions and incur costs.
