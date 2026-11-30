# Deploying to AWS

**Status: not deployed yet.** These are the steps; none of them has been run.
The Docker images have not been built on this machine either (Docker is not
installed here), so expect to fix small things on the first build.

The plan is the simplest one that gives a public HTTPS demo link: one EC2
instance running the same `docker compose` stack as local development, with
Caddy in front for HTTPS. Roughly USD 15-20 a month for a `t3.small`; stop the
instance when you are not demoing to pay only for the disk.

## Before you start

- An AWS account with billing alerts switched on.
- This repository pushed to GitHub.
- A domain or subdomain you can point at the server (HTTPS needs one). A free
  option is a subdomain from a dynamic-DNS provider.
- A **separate API key for the demo** with a low monthly spend limit set in the
  provider's console. A public demo means strangers spend your credit.

## 1. Launch the server

In the EC2 console: Launch instance.

| Setting | Value |
|---|---|
| Image | Ubuntu Server 24.04 LTS |
| Type | `t3.small` (2 GB memory; the embedding model needs more than a `t3.micro` has) |
| Key pair | create one and keep the `.pem` file safe |
| Security group | allow 22 (SSH) from **your IP only**, 80 and 443 from anywhere |
| Storage | 20 GB |

Allocate an Elastic IP and attach it, then create a DNS `A` record for your
domain pointing at that IP.

## 2. Install Docker on the server

```bash
ssh -i your-key.pem ubuntu@YOUR_ELASTIC_IP
```

```bash
curl -fsSL https://get.docker.com | sudo sh && sudo usermod -aG docker ubuntu
```

Log out and back in so the group change applies.

## 3. Get the code and configure it

```bash
git clone https://github.com/YOUR_USER/YOUR_REPO.git pdpl && cd pdpl
```

```bash
cp .env.example .env && nano .env
```

In `.env`, set the API key, and add these three lines (replace the domain):

```
POSTGRES_PASSWORD=choose-a-long-random-password
PUBLIC_API_URL=https://YOUR_DOMAIN
CORS_ORIGINS=https://YOUR_DOMAIN
```

## 4. Put HTTPS in front

Create `Caddyfile` in the project folder. Caddy gets and renews the
certificate by itself.

```
YOUR_DOMAIN {
    handle /api/* {
        reverse_proxy api:8000
    }
    handle /health {
        reverse_proxy api:8000
    }
    handle {
        reverse_proxy web:3000
    }
}
```

Create `docker-compose.prod.yml` next to it:

```yaml
services:
  caddy:
    image: caddy:2
    ports: ["80:80", "443:443"]
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile
      - caddy_data:/data
    depends_on: [api, web]
  api:
    ports: !reset []      # only Caddy is exposed to the internet
    environment:
      # Trust Caddy's X-Forwarded-For header, so rate limits apply per visitor
      # rather than to Caddy itself. Safe here because only Caddy can reach the API.
      FORWARDED_ALLOW_IPS: "*"
  web:
    ports: !reset []
volumes:
  caddy_data:
```

## 5. Start it

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

The first start builds both images and fills the vector index, which takes a
few minutes. Then check:

```bash
curl https://YOUR_DOMAIN/health
```

It should return `{"status":"ok","chunks":170}`. Open `https://YOUR_DOMAIN` for the chat.

## Updating

```bash
git pull && docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

## Before sharing the link publicly

The API has no login, but each visitor (by IP address) is limited to 5 questions
a minute and 50 a day; reading sources is not limited. Change the limits with
`RATE_LIMIT_PER_MINUTE` and `RATE_LIMIT_PER_DAY` in `.env` (0 turns a limit off).
Keep the spend cap on the demo key as well: the limits are per visitor, so many
visitors together can still spend it. The counts are kept in memory, so they
reset when the API restarts.

## A more "production" shape, if an interviewer asks

- Database on RDS for PostgreSQL (pgvector is a supported extension) instead of a container.
- API and web as containers on ECS Fargate or App Runner, images in ECR.
- API key in Secrets Manager instead of a `.env` file.
- GitHub Actions building and pushing images on merge to `main`.
- Traces sent to an OTLP backend by setting `OTEL_EXPORTER_OTLP_ENDPOINT`.
