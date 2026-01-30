# Cloud Kubernetes Deployment Guide

This guide covers deploying Hypothesis on cloud Kubernetes providers (AWS EKS, GCP GKE, Azure AKS, DigitalOcean, etc.).

## Quick Start for Cloud K8S

```bash
cd k8s

# 1. Generate secure secrets
./generate-secrets.sh

# 2. Edit secrets for your cloud provider
# (see provider-specific sections below)

# 3. Deploy
kubectl apply -k .
```

## Cloud Provider-Specific Configuration

### AWS EKS

#### Prerequisites
- EKS cluster with ALB ingress controller or nginx-ingress
- AWS Load Balancer Controller installed
- ExternalDNS (optional, for Route53 integration)

#### Storage Classes
```bash
# Use gp3 (recommended) or gp2
kubectl get storageclass gp3 gp2

# Set default storage class
kubectl patch storageclass gp3 -p '{"metadata":{"annotations":{"storageclass.kubernetes.io/is-default-class":"true"}}}'
```

#### Ingress with AWS ALB
```yaml
# Use alb instead of nginx for ingress
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  annotations:
    alb.ingress.kubernetes.io/scheme: internet-facing
    alb.ingress.kubernetes.io/target-type: ip
    alb.ingress.kubernetes.io/listen-ports: '[{"HTTPS":443}]'
```

#### Secrets (AWS Secrets Manager - optional)
```bash
# Install External Secrets Operator
helm repo add external-secrets https://charts.external-secrets.io
helm install external-secrets external-secrets/external-secrets

# Use AWS Secrets Manager instead of Kubernetes secrets
```

### GCP GKE

#### Storage Classes
```bash
# GKE has standard-rwo (SSD) and standard (HDD)
kubectl get storageclass

# Use premium-rwo for SSD (recommended)
kubectl patch storageclass premium-rwo -p '{"metadata":{"annotations":{"storageclass.kubernetes.io/is-default-class":"true"}}}'
```

#### Ingress with GCLB
```yaml
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  annotations:
    kubernetes.io/ingress.global-static-ip-name: "hypothesis-ip"
    networking.gke.io/managed-certificates: "hypothesis-cert"
```

### Azure AKS

#### Storage Classes
```bash
# Use managed-premium for SSD
kubectl get storageclass managed-premium managed-standard

kubectl patch storageclass managed-premium -p '{"metadata":{"annotations":{"storageclass.kubernetes.io/is-default-class":"true"}}}'
```

#### Ingress with Azure LB
```yaml
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  annotations:
    kubernetes.io/ingress.class: azure/application-gateway
```

### DigitalOcean Kubernetes

#### Storage Classes
```bash
# DOKS has do-block-storage
kubectl get storageclass do-block-storage

# It's usually already the default
```

## Generic Cloud Configuration

### 1. Update Domains

Edit `02-configmaps.yaml` and `30-ingress.yaml`:

```bash
# Replace all instances of hypothesis.local with your domain
sed -i 's/hypothesis.local/annotator.yourdomain.com/g' 02-configmaps.yaml
sed -i 's/via.local/via.yourdomain.com/g' 02-configmaps.yaml
sed -i 's/ws.local/ws.yourdomain.com/g' 02-configmaps.yaml
```

### 2. Configure TLS

For production with cert-manager:

```bash
# Install cert-manager
kubectl apply -f https://github.com/cert-manager/cert-manager/releases/download/v1.13.0/cert-manager.yaml

# Create ClusterIssuer (Let's Encrypt)
cat <<EOF | kubectl apply -f -
apiVersion: cert-manager.io/v1
kind: ClusterIssuer
metadata:
  name: letsencrypt-prod
spec:
  acme:
    server: https://acme-v02.api.letsencrypt.org/directory
    email: your-email@example.com
    privateKeySecretRef:
      name: letsencrypt-prod
    solvers:
    - http01:
        ingress:
          class: nginx
EOF

# Use 30-ingress.yaml instead of 30-ingress-k3s.yaml
rm 30-ingress-k3s.yaml
# Edit 30-ingress.yaml to use your domain
```

### 3. Use External Databases (Recommended for Production)

For production, use managed databases instead of in-cluster:

```bash
# Update secrets to point to external databases
kubectl patch secret h-secret -n hypothesis --type=merge -p '{
  "stringData": {
    "DATABASE_URL": "postgresql://user:pass@your-rds-endpoint:5432/hypothesis",
    "ELASTICSEARCH_URL": "https://your-es-endpoint:9200",
    "BROKER_URL": "amqps://user:pass@your-amqp-endpoint:5671"
  }
}'

# Then disable in-cluster databases by removing their YAML files
# from kustomization.yaml
```

### 4. Configure Resource Limits

Cloud providers have different node sizes. Adjust resource requests:

```yaml
# In 20-hypothesis.yaml, adjust based on your nodes
resources:
  requests:
    memory: "1Gi"    # Increase for larger nodes
    cpu: "500m"
  limits:
    memory: "2Gi"
    cpu: "2000m"
```

## Cloud Deployment Script

Use the provided cloud deployment script:

```bash
./deploy-cloud.sh \
  --domain annotator.yourdomain.com \
  --provider aws \
  --tls-cert-manager
```

## Monitoring on Cloud

### AWS CloudWatch

```bash
# Install CloudWatch agent
kubectl apply -f https://raw.githubusercontent.com/aws-samples/amazon-cloudwatch-container-insights/latest/k8s-deployment-manifest-templates/deployment-mode/daemonset/container-insights-monitoring/cloudwatch-namespace.yaml
```

### GCP Stackdriver

Comes pre-installed on GKE.

### Azure Monitor

```bash
# Enable Container Insights
az aks enable-addons --addons monitoring --name myAKSCluster --resource-group myResourceGroup
```

### Prometheus + Grafana (Generic)

```bash
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm install prometheus prometheus-community/kube-prometheus-stack
```

## Backups

### PostgreSQL Backups

```bash
# Install Velero for cluster backups
velero install --provider aws --bucket my-backups

# Or use pg_dump cronjob
cat <<EOF | kubectl apply -f -
apiVersion: batch/v1
kind: CronJob
metadata:
  name: postgres-backup
  namespace: hypothesis
spec:
  schedule: "0 2 * * *"
  jobTemplate:
    spec:
      template:
        spec:
          containers:
          - name: backup
            image: postgres:15-alpine
            command:
            - sh
            - -c
            - |
              pg_dump $DATABASE_URL | gzip > /backup/h-$(date +%Y%m%d).sql.gz
            env:
            - name: DATABASE_URL
              valueFrom:
                secretKeyRef:
                  name: h-secret
                  key: DATABASE_URL
            volumeMounts:
            - name: backup
              mountPath: /backup
          volumes:
          - name: backup
            persistentVolumeClaim:
              claimName: backup-pvc
          restartPolicy: OnFailure
EOF
```

## Cost Optimization

### Use Spot/Preemptible Instances for Workers

```yaml
# Add toleration for spot instances
spec:
  template:
    spec:
      tolerations:
      - key: "cloud.google.com/gke-spot"
        operator: "Equal"
        value: "true"
        effect: "NoSchedule"
      nodeSelector:
        cloud.google.com/gke-spot: "true"
```

### Autoscaling

```bash
# Enable HPA for web deployment
kubectl autoscale deployment hypothesis-h --min=2 --max=10 --cpu-percent=70 -n hypothesis

# Enable cluster autoscaler on your cloud provider
```

## Security Best Practices

1. **Use Network Policies**
```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: h-network-policy
  namespace: hypothesis
spec:
  podSelector:
    matchLabels:
      app: hypothesis-h
  policyTypes:
  - Ingress
  ingress:
  - from:
    - namespaceSelector:
        matchLabels:
          name: ingress-nginx
```

2. **Use Pod Security Standards**
```bash
kubectl label namespace hypothesis pod-security.kubernetes.io/enforce=restricted
```

3. **Enable Audit Logging**
Cloud providers have audit logging options in their control panels.

## Troubleshooting Cloud Deployments

### Pods stuck in Pending

```bash
# Check storage class
kubectl get storageclass

# Check node resources
kubectl describe nodes

# Check PVC status
kubectl get pvc -n hypothesis
```

### LoadBalancer not getting IP

```bash
# Check service events
kubectl describe svc hypothesis-h -n hypothesis

# Check cloud provider quotas
```

### TLS certificate not issuing

```bash
# Check cert-manager logs
kubectl logs -n cert-manager deployment/cert-manager

# Check Certificate resource
kubectl describe certificate -n hypothesis

# Check Challenge resource
kubectl get challenges -n hypothesis
```

## Migration from Local to Cloud

1. Export local data:
```bash
kubectl exec -it postgresql-0 -n hypothesis -- pg_dump -U postgres hypothesis > backup.sql
```

2. Import to cloud:
```bash
kubectl exec -it postgresql-0 -n hypothesis -- psql -U postgres -d hypothesis < backup.sql
```

3. Reindex Elasticsearch:
```bash
kubectl exec -it elasticsearch-0 -n hypothesis -- curl -X POST localhost:9200/_reindex
```
