# UpCloud Managed Kubernetes Deployment Guide

This guide covers deploying Hypothesis on [UpCloud Managed Kubernetes](https://upcloud.com/products/managed-kubernetes).

## UpCloud Specifics

- **Ingress Controller**: NGINX (standard)
- **Storage Class**: `upcloud-block-storage` (HDD) or `upcloud-block-storage-fast` (SSD)
- **Load Balancer**: UpCloud Load Balancer (automatically provisioned)
- **CSI Driver**: UpCloud CSI for persistent volumes

## Quick Start

```bash
# 1. Set up kubectl for your UpCloud cluster
# Follow: https://upcloud.com/docs/products/managed-kubernetes/get-started/

# 2. Clone this repo and enter k8s directory
cd k8s

# 3. Generate secrets
./generate-secrets.sh

# 4. Check your UpCloud storage classes
kubectl get storageclass

# 5. Deploy with UpCloud-specific settings
kubectl apply -k upcloud/

# 6. Get the LoadBalancer IP
kubectl get svc -n hypothesis ingress-nginx-controller

# 7. Point DNS records to the LoadBalancer IP
# h.cwc.blizni.uk -> <LOAD_BALANCER_IP>
# via.cwc.blizni.uk -> <LOAD_BALANCER_IP>
# ws.cwc.blizni.uk -> <LOAD_BALANCER_IP>

# 8. Set up Let's Encrypt
./setup-letsencrypt.sh
```

## Storage Configuration

UpCloud provides two storage classes:

| Storage Class | Type | Use Case |
|--------------|------|----------|
| `upcloud-block-storage` | HDD (MaxIOPS) | Cost-effective, good for backups |
| `upcloud-block-storage-fast` | SSD | High performance, recommended for databases |

The `upcloud/` overlay uses `upcloud-block-storage-fast` by default for databases.

## Ingress on UpCloud

UpCloud Managed Kubernetes comes with NGINX Ingress Controller pre-installed:

```bash
# Check if nginx-ingress is installed
kubectl get pods -n ingress-nginx

# Get the LoadBalancer IP
kubectl get svc -n ingress-nginx ingress-nginx-controller

# The output will show something like:
# NAME                       TYPE           CLUSTER-IP     EXTERNAL-IP
# ingress-nginx-controller   LoadBalancer   10.21.111.52   83.136.254.25
```

## UpCloud-Specific kustomization.yaml

```yaml
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization

namespace: hypothesis

resources:
  - ../00-namespace.yaml
  - ../01-secrets.yaml
  - ../02-configmaps.yaml
  - ../10-postgresql.yaml
  - ../11-elasticsearch.yaml
  - ../12-redis.yaml
  - ../13-rabbitmq.yaml
  - ../20-hypothesis.yaml
  - ../21-via.yaml
  - ../30-ingress.yaml  # Use production ingress with cert-manager

patchesStrategicMerge:
  - storage-class-patch.yaml  # Use UpCloud storage classes
  - resource-limits-patch.yaml  # Adjust for UpCloud nodes
```

## Node Pool Recommendations

For Hypothesis deployment on UpCloud:

| Component | Node Plan | Count | Notes |
|-----------|-----------|-------|-------|
| System | 4GB RAM, 2 CPU | 2 | For ingress, monitoring |
| Database | 8GB RAM, 4 CPU | 2 | For PostgreSQL, Elasticsearch |
| Application | 4GB RAM, 2 CPU | 3 | For h, via, workers |

Total: ~7 nodes, can be optimized based on load.

## Cost Optimization

1. **Use smaller nodes for development**:
   ```bash
   # Start with 2GB RAM nodes for testing
   upctl kubernetes nodegroup create \
     --kubernetes-uuid <cluster-uuid> \
     --name dev-pool \
     --node-count 2 \
     --plan 2xCPU-4GB
   ```

2. **Enable autoscaling**:
   ```bash
   upctl kubernetes nodegroup create \
     --kubernetes-uuid <cluster-uuid> \
     --name auto-pool \
     --node-count 2 \
     --plan 4xCPU-8GB \
     --min-node-count 2 \
     --max-node-count 10
   ```

## Firewall Rules

UpCloud Managed Kubernetes automatically handles most networking, but ensure these ports are open:

| Port | Protocol | Source | Purpose |
|------|----------|--------|---------|
| 80 | TCP | 0.0.0.0/0 | HTTP redirects |
| 443 | TCP | 0.0.0.0/0 | HTTPS traffic |
| 6443 | TCP | Your IP | Kubernetes API (if accessing directly) |

## Troubleshooting UpCloud Specific Issues

### PVC Stuck in Pending

```bash
# Check storage class
kubectl get storageclass upcloud-block-storage-fast

# If not found, use standard
kubectl patch storageclass upcloud-block-storage -p '{"metadata":{"annotations":{"storageclass.kubernetes.io/is-default-class":"true"}}}'
```

### LoadBalancer Not Getting IP

```bash
# Check UpCloud Load Balancer in control panel
# Or check events
kubectl describe svc -n ingress-nginx ingress-nginx-controller

# UpCloud LB provisioning can take 2-3 minutes
```

### Node Out of Resources

```bash
# Check node usage
kubectl top nodes

# Scale node pool via UpCloud control panel or CLI
upctl kubernetes nodegroup scale \
  --kubernetes-uuid <cluster-uuid> \
  --name <nodegroup-name> \
  --node-count 4
```

## UpCloud CLI Commands

```bash
# Install upctl: https://github.com/UpCloudLtd/upcloud-cli

# List clusters
upctl kubernetes list

# Get kubeconfig
upctl kubernetes config <cluster-uuid> --write ~/.kube/upcloud-hypothesis

# Set as default
export KUBECONFIG=~/.kube/upcloud-hypothesis

# View node groups
upctl kubernetes nodegroup list <cluster-uuid>

# Create node group for Hypothesis
upctl kubernetes nodegroup create \
  --kubernetes-uuid <cluster-uuid> \
  --name hypothesis-db \
  --node-count 2 \
  --plan 4xCPU-8GB \
  --labels "app=database"
```

## Monitoring on UpCloud

UpCloud provides basic monitoring via control panel. For advanced monitoring:

```bash
# Install Prometheus + Grafana
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm install prometheus prometheus-community/kube-prometheus-stack \
  --set prometheus.prometheusSpec.retention=30d

# Access Grafana
kubectl port-forward svc/prometheus-grafana 3000:80
# Login: admin / prom-operator
```

## Backup Strategy for UpCloud

1. **Database Backups**:
   ```bash
   # Automated daily backups via UpCloud Managed PostgreSQL (if using)
   # Or use Velero for PVC backups
   ```

2. **Velero for Cluster Backups**:
   ```bash
   # Install Velero with UpCloud object storage
   velero install \
     --provider aws \
     --bucket <your-bucket> \
     --secret-file ./credentials-velero \
     --backup-location-config region=fi-hel1,s3ForcePathStyle=true,s3Url=https://<your-account>.fi-hel1.upcloudobjects.com
   ```

## Complete Deployment Example

```bash
#!/bin/bash
set -e

CLUSTER_UUID="your-upcloud-cluster-uuid"
DOMAIN="cwc.blizni.uk"

echo "Setting up UpCloud Kubernetes for Hypothesis..."

# Get kubeconfig
upctl kubernetes config "$CLUSTER_UUID" --write ~/.kube/upcloud-hypothesis
export KUBECONFIG=~/.kube/upcloud-hypothesis

# Verify connection
kubectl cluster-info

# Check storage classes
echo "Available storage classes:"
kubectl get storageclass

# Generate secrets
cd k8s
./generate-secrets.sh

# Deploy
echo "Deploying to UpCloud..."
kubectl apply -k upcloud/

# Wait for LoadBalancer
echo "Waiting for LoadBalancer IP..."
while true; do
  LB_IP=$(kubectl get svc -n ingress-nginx ingress-nginx-controller -o jsonpath='{.status.loadBalancer.ingress[0].ip}' 2>/dev/null)
  if [ -n "$LB_IP" ]; then
    echo "LoadBalancer IP: $LB_IP"
    break
  fi
  sleep 5
done

# Show DNS records needed
echo ""
echo "=========================================="
echo "Add these DNS A records:"
echo "  h.$DOMAIN    -> $LB_IP"
echo "  via.$DOMAIN  -> $LB_IP"
echo "  ws.$DOMAIN   -> $LB_IP"
echo "=========================================="

# Set up Let's Encrypt
echo "Setting up Let's Encrypt..."
./setup-letsencrypt.sh

echo "Done! Access Hypothesis at https://h.$DOMAIN"
```

## Support

- UpCloud Support: https://upcloud.com/support
- UpCloud Docs: https://upcloud.com/docs/
- Hypothesis Docs: https://h.readthedocs.io/
