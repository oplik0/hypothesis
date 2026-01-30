# Hypothesis Kubernetes Deployment

This directory contains Kubernetes manifests for deploying Hypothesis `h` with Discord OAuth2 authentication and guild-based group membership.

**Domains:** `h.cwc.blizni.uk`, `via.cwc.blizni.uk`, `ws.cwc.blizni.uk`

## Quick Start

### UpCloud Managed Kubernetes (Production)

```bash
cd k8s

# 1. Generate secure secrets
./generate-secrets.sh

# 2. Deploy to UpCloud with SSD storage
kubectl apply -k upcloud/

# 3. Get the LoadBalancer IP
kubectl get svc -n ingress-nginx ingress-nginx-controller

# 4. Point DNS records to the LoadBalancer IP
# h.cwc.blizni.uk    -> <LOAD_BALANCER_IP>
# via.cwc.blizni.uk  -> <LOAD_BALANCER_IP>
# ws.cwc.blizni.uk   -> <LOAD_BALANCER_IP>

# 5. Set up Let's Encrypt
./setup-letsencrypt.sh

# 6. Check certificates
./setup-letsencrypt.sh verify
```

See [README-UPCLOUD.md](README-UPCLOUD.md) for detailed UpCloud instructions.

## Docker Image

The Docker image is automatically built and published to GitHub Container Registry:

**Image:** `ghcr.io/oplik0/hypothesis`

**Tags:**
- `latest` - Latest build from main branch
- `dev` - Latest build from dev branch
- `v*.*.*` - Semantic version tags
- `sha-XXXXXXX` - Short commit SHA

### Updating the Image

```bash
# Update to latest image
cd k8s
./update-image.sh

# Update to specific tag
./update-image.sh v1.2.3

# Or manually with kubectl
kubectl set image deployment/hypothesis-h web=ghcr.io/oplik0/hypothesis:latest -n hypothesis
kubectl rollout status deployment/hypothesis-h -n hypothesis
```

### Generic Cloud Kubernetes

```bash
cd k8s
./generate-secrets.sh
./setup-letsencrypt.sh
kubectl apply -k .
```

See [README-CLOUD.md](README-CLOUD.md) for AWS/GCP/Azure specific instructions.

### Fresh K3S (Local Development)

```bash
cd k8s
./deploy.sh
```

See [README-K3S.md](README-K3S.md) for detailed K3S deployment instructions.

## Architecture

```
┌─────────────────┐
│   User Browser  │
└────────┬────────┘
         │
         ▼
┌─────────────────────────────────────────┐
│         Ingress (nginx)                 │
│  - hypothesis.example.com               │
│  - via.example.com                      │
│  - ws.example.com (WebSocket)           │
└────────┬────────────────────────────────┘
         │
    ┌────┴────┬──────────┬───────────────┐
    │         │          │               │
    ▼         ▼          ▼               ▼
┌────────┐ ┌────────┐ ┌──────────┐ ┌──────────┐
│   h    │ │  via   │ │ websocket│ │  worker  │
│(web)   │ │(proxy) │ │ (realtime)│ │ (celery) │
└───┬────┘ └────────┘ └──────────┘ └────┬─────┘
    │                                    │
    └──────┬───────────────────┬─────────┘
           │                   │
    ┌──────┴────┐      ┌──────┴──────┐
    │PostgreSQL │      │ Elasticsearch│
    │   (15)    │      │    (11)     │
    └───────────┘      └─────────────┘
           │
    ┌──────┴──────┐
    │   RabbitMQ  │
    │    (13)     │
    └─────────────┘

    ┌─────────────┐
    │    Redis    │
    │    (12)     │
    └─────────────┘
```

## File Organization

| File | Description |
|------|-------------|
| `00-namespace.yaml` | Namespace definition |
| `01-secrets.yaml` | Secrets for all services |
| `02-configmaps.yaml` | Configuration maps |
| `10-postgresql.yaml` | PostgreSQL database |
| `11-elasticsearch.yaml` | Elasticsearch search index |
| `12-redis.yaml` | Redis cache/session store |
| `13-rabbitmq.yaml` | RabbitMQ message broker |
| `20-hypothesis.yaml` | Main h application, WebSocket, workers |
| `21-via.yaml` | Via proxy service |
| `30-ingress.yaml` | Ingress rules with SSL |

## Prerequisites

- Kubernetes 1.24+
- kubectl configured
- Ingress controller (nginx-ingress)
- cert-manager (for TLS certificates)
- Storage class (for persistent volumes)

## Quick Start

### 1. Configure Secrets

Edit `01-secrets.yaml` with your actual values:

```yaml
# Required for Discord OAuth
DISCORD_CLIENT_ID: "your-discord-app-id"
DISCORD_CLIENT_SECRET: "your-discord-app-secret"
DISCORD_GUILD_MAPPINGS: "guild_id1:group_pubid1,guild_id2:group_pubid2"
DISCORD_ALLOWED_GUILDS: "guild_id1,guild_id2"
```

### 2. Configure Domain

Edit `02-configmaps.yaml` and `30-ingress.yaml`:

```yaml
# Change from:
APP_URL: "https://hypothesis.example.com"
# To your actual domain:
APP_URL: "https://annotator.yourdomain.com"
```

### 3. Deploy

```bash
# Create namespace and secrets
kubectl apply -f 00-namespace.yaml
kubectl apply -f 01-secrets.yaml
kubectl apply -f 02-configmaps.yaml

# Deploy databases (wait for each to be ready)
kubectl apply -f 10-postgresql.yaml
kubectl rollout status statefulset/postgresql -n hypothesis --timeout=120s

kubectl apply -f 11-elasticsearch.yaml
kubectl rollout status statefulset/elasticsearch -n hypothesis --timeout=180s

kubectl apply -f 12-redis.yaml
kubectl apply -f 13-rabbitmq.yaml

# Deploy applications
kubectl apply -f 20-hypothesis.yaml
kubectl apply -f 21-via.yaml

# Deploy ingress (requires cert-manager)
kubectl apply -f 30-ingress.yaml
```

## Discord OAuth Setup

### 1. Create Discord Application

1. Go to https://discord.com/developers/applications
2. Click "New Application" → Name it → Create
3. Go to OAuth2 → General
4. Add Redirect URL: `https://your-domain.com/discord/redirect`
5. Copy Client ID and Client Secret
6. Save in `01-secrets.yaml`

### 2. Configure Scopes

In your Discord app, ensure these OAuth2 scopes are enabled:
- `identify` - Get user info
- `email` - Get user email
- `guilds.members.read` - Check guild membership

### 3. Configure Guild Mappings

In `01-secrets.yaml`, set `DISCORD_GUILD_MAPPINGS`:

```yaml
# Format: discord_guild_id:hypothesis_group_pubid
DISCORD_GUILD_MAPPINGS: "123456789:abcdefghij,987654321:klmnopqrst"
```

Users in Discord guild `123456789` will be auto-added to Hypothesis group `abcdefghij`.

### 4. Configure Allowed Guilds

In `01-secrets.yaml`, set `DISCORD_ALLOWED_GUILDS`:

```yaml
# Format: comma-separated guild IDs
DISCORD_ALLOWED_GUILDS: "123456789,987654321"
```

Only these guilds will be checked for membership.

## Feature Flags

Enable Discord login in `02-configmaps.yaml`:

```yaml
FEATURE_LOG_IN_WITH_DISCORD: "true"
```

Enable other providers:
```yaml
FEATURE_LOG_IN_WITH_ORCID: "true"
FEATURE_LOG_IN_WITH_GOOGLE: "true"
FEATURE_LOG_IN_WITH_FACEBOOK: "true"
```

## Scaling

```bash
# Scale web workers
kubectl scale deployment hypothesis-h --replicas=4 -n hypothesis

# Scale Celery workers
kubectl scale deployment hypothesis-worker --replicas=4 -n hypothesis
```

## Monitoring

```bash
# View logs
kubectl logs -f deployment/hypothesis-h -n hypothesis
kubectl logs -f deployment/hypothesis-worker -n hypothesis

# Check status
kubectl get pods -n hypothesis
kubectl get svc -n hypothesis
kubectl get ingress -n hypothesis
```

## Troubleshooting

### Discord OAuth not working

1. Check Discord app Redirect URLs match your domain
2. Verify secrets are applied: `kubectl get secret h-secret -n hypothesis -o yaml`
3. Check h logs: `kubectl logs -f deployment/hypothesis-h -n hypothesis`
4. Ensure `FEATURE_LOG_IN_WITH_DISCORD: "true"` is set

### Guild membership not syncing

1. Verify `DISCORD_GUILD_MAPPINGS` format: `guild_id:group_pubid`
2. Check that user is in `DISCORD_ALLOWED_GUILDS`
3. Verify group pubid exists in Hypothesis

### Database connection errors

```bash
# Check PostgreSQL is running
kubectl get pods -n hypothesis -l app=postgresql

# Check logs
kubectl logs -n hypothesis -l app=postgresql
```

### Elasticsearch connection errors

```bash
# Wait for Elasticsearch to be ready
kubectl rollout status statefulset/elasticsearch -n hypothesis
```

## Custom Images

If you built a custom image with your Discord OAuth implementation:

```yaml
# In 20-hypothesis.yaml
containers:
- name: web
  image: your-registry/hypothesis:discord-oauth-v1
```

Then update:
```bash
kubectl set image deployment/hypothesis-h web=your-registry/hypothesis:discord-oauth-v1 -n hypothesis
```

## Production Considerations

1. **Persistent Storage**: Use PVCs with backup solutions
2. **SSL**: cert-manager with Let's Encrypt
3. **Monitoring**: Prometheus + Grafana
4. **Backups**: Regular PostgreSQL and Elasticsearch backups
5. **Security**: Network policies, RBAC, secret encryption
6. **Resource Limits**: Adjust based on your traffic
