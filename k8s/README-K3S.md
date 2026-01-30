# K3S Deployment Guide

This guide walks through deploying Hypothesis on a fresh K3S instance with **zero prerequisites**.

## What is K3S?

[K3S](https://k3s.io/) is a lightweight Kubernetes distribution perfect for edge, IoT, CI, and development. It includes:
- Traefik ingress controller (built-in)
- CoreDNS (built-in)
- Metrics server (built-in)
- Containerd (built-in)

## Prerequisites

- A Linux server (or VM) with 4GB+ RAM
- K3S installed: `curl -sfL https://get.k3s.io | sh -`
- kubectl configured: `export KUBECONFIG=/etc/rancher/k3s/k3s.yaml`

## Quick Deploy (Fresh K3S)

```bash
# 1. Clone or copy this k8s directory to your K3S server
cd /path/to/k8s

# 2. Deploy everything at once
kubectl apply -k .

# 3. Wait for pods to be ready (takes 2-3 minutes)
kubectl wait --for=condition=ready pod -l app=postgresql -n hypothesis --timeout=120s
kubectl wait --for=condition=ready pod -l app=elasticsearch -n hypothesis --timeout=180s
kubectl rollout status deployment/hypothesis-h -n hypothesis --timeout=300s

# 4. Add entries to /etc/hosts (on your local machine, not the server)
# Replace <K3S_SERVER_IP> with your K3S server IP
sudo echo "<K3S_SERVER_IP> hypothesis.local via.local ws.local" >> /etc/hosts

# 5. Access Hypothesis at http://hypothesis.local
```

## Step-by-Step Deploy

If you prefer to deploy components individually:

```bash
# Deploy in order
kubectl apply -f 00-namespace.yaml
kubectl apply -f 01-secrets.yaml
kubectl apply -f 02-configmaps.yaml

# Deploy databases
kubectl apply -f 10-postgresql.yaml
kubectl apply -f 11-elasticsearch.yaml
kubectl apply -f 12-redis.yaml
kubectl apply -f 13-rabbitmq.yaml

# Wait for databases
kubectl rollout status statefulset/postgresql -n hypothesis --timeout=120s
kubectl rollout status statefulset/elasticsearch -n hypothesis --timeout=180s

# Deploy applications
kubectl apply -f 20-hypothesis.yaml
kubectl apply -f 21-via.yaml

# Wait for applications
kubectl rollout status deployment/hypothesis-h -n hypothesis --timeout=300s

# Deploy K3S ingress (uses Traefik by default)
kubectl apply -f 30-ingress-k3s.yaml
```

## Configure Discord OAuth (Optional)

1. Create a Discord app at https://discord.com/developers/applications
2. Add redirect URL: `http://hypothesis.local/discord/redirect`
3. Update secrets:

```bash
kubectl patch secret h-secret -n hypothesis --type=merge -p '{
  "stringData": {
    "DISCORD_CLIENT_ID": "your-app-id",
    "DISCORD_CLIENT_SECRET": "your-app-secret",
    "DISCORD_ALLOWED_GUILDS": "your-guild-id"
  }
}'
```

4. Enable the feature flag:

```bash
kubectl patch configmap h-config -n hypothesis --type=merge -p '{
  "data": {
    "FEATURE_LOG_IN_WITH_DISCORD": "true"
  }
}'

# Restart to pick up changes
kubectl rollout restart deployment/hypothesis-h -n hypothesis
```

## Using Custom Images

If you built the custom h image with Discord OAuth support:

```bash
# Option 1: Push to a registry and update image
kubectl set image deployment/hypothesis-h \
  web=your-registry/hypothesis:discord-oauth \
  -n hypothesis

# Option 2: Import image directly to K3S
# On build machine:
docker save hypothesis:h-discord > h-discord.tar

# On K3S server:
sudo k3s ctr images import h-discord.tar

# Then update deployment to use:
# image: hypothesis:h-discord
# imagePullPolicy: Never  (important!)
```

## Accessing Without DNS

If you can't edit `/etc/hosts`, use port-forwarding:

```bash
# Terminal 1: Forward h service
kubectl port-forward -n hypothesis svc/hypothesis-h 5000:5000

# Access at http://localhost:5000
```

## Storage

K3S uses `local-path` provisioner by default. Data is stored on the node at:
- PostgreSQL: `/var/lib/rancher/k3s/storage/`
- Elasticsearch: `/var/lib/rancher/k3s/storage/`

For production, consider using:
- Longhorn (distributed block storage)
- NFS
- HostPath with backups

## Troubleshooting

### Pods stuck in Pending

```bash
# Check storage
kubectl get storageclass

# If no storage class, K3S should have local-path
# If missing, install it:
kubectl apply -f https://raw.githubusercontent.com/rancher/local-path-provisioner/v0.0.24/deploy/local-path-storage.yaml
```

### Cannot pull image

```bash
# K3S uses containerd, check images
sudo k3s ctr images list | grep hypothesis

# If using private registry, configure registries.yaml
# See: https://docs.k3s.io/installation/private-registry
```

### Ingress not working

```bash
# Check Traefik is running
kubectl get pods -n kube-system | grep traefik

# Check ingress
kubectl get ingress -n hypothesis

# Test directly via service
kubectl port-forward -n hypothesis svc/hypothesis-h 5000:5000
```

### Elasticsearch failing

```bash
# Check if vm.max_map_count is set
sudo sysctl vm.max_map_count

# Should be at least 262144
sudo sysctl -w vm.max_map_count=262144

# Make permanent
echo "vm.max_map_count=262144" | sudo tee /etc/sysctl.d/99-elasticsearch.conf
```

## Production on K3S

For production deployments on K3S:

1. **Use real TLS certificates:**
   - Install cert-manager
   - Update ingress to use cert-manager issuer
   - Change `hypothesis.local` to your real domain

2. **Secure secrets:**
   ```bash
   # Generate real secrets
   export SECRET_KEY=$(openssl rand -hex 32)
   export JWT_KEY=$(openssl rand -hex 32)
   # ... etc, then kubectl apply
   ```

3. **Use external databases:**
   - Managed PostgreSQL (AWS RDS, etc)
   - Managed Elasticsearch

4. **Enable monitoring:**
   ```bash
   # Prometheus + Grafana
   helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
   helm install prometheus prometheus-community/kube-prometheus-stack
   ```

## Uninstall

```bash
# Remove everything
kubectl delete namespace hypothesis

# Clean up storage (optional - removes all data)
sudo rm -rf /var/lib/rancher/k3s/storage/*
```

## Resource Requirements

| Component | CPU | Memory | Storage |
|-----------|-----|--------|---------|
| PostgreSQL | 100m | 256Mi | 10Gi |
| Elasticsearch | 250m | 1Gi | 20Gi |
| Redis | 50m | 64Mi | - |
| RabbitMQ | 100m | 256Mi | - |
| h (web) | 250m | 512Mi | - |
| h (websocket) | 100m | 256Mi | - |
| h (worker) | 250m | 512Mi | - |
| Via | 100m | 256Mi | - |

**Total minimum:** 1.5 CPU, 3.5GB RAM

## Architecture on K3S

```
┌─────────────────────────────────────┐
│           K3S Node                  │
│                                     │
│  ┌──────────┐     ┌──────────────┐ │
│  │ Traefik  │────▶│  hypothesis  │ │
│  │ (built-in)│    │     (h)      │ │
│  └──────────┘     └──────┬───────┘ │
│       │                  │         │
│       │           ┌──────┴──────┐  │
│       │           │ PostgreSQL  │  │
│       │           │Elasticsearch│  │
│       │           │ Redis       │  │
│       │           │ RabbitMQ    │  │
│       │           └─────────────┘  │
│       │                            │
│  ┌────┴────┐                       │
│  │  Via    │                       │
│  └─────────┘                       │
│                                    │
│  local-path (storage)              │
└────────────────────────────────────┘
```
