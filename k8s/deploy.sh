#!/bin/bash
set -e

# Hypothesis K3S Deployment Script
# Works on fresh K3S instances with no prerequisites

NAMESPACE="hypothesis"
K3S_MODE=false

# Check if running on K3S
check_k3s() {
    if command -v k3s &> /dev/null; then
        echo "✓ K3S detected"
        K3S_MODE=true
        export KUBECONFIG=${KUBECONFIG:-/etc/rancher/k3s/k3s.yaml}
    elif command -v kubectl &> /dev/null; then
        echo "✓ kubectl detected (generic Kubernetes)"
    else
        echo "✗ Neither K3S nor kubectl found"
        exit 1
    fi
}

# Check prerequisites
check_prereqs() {
    echo "=== Checking Prerequisites ==="
    check_k3s

    # Check if kubectl can connect
    if ! kubectl cluster-info &> /dev/null; then
        echo "✗ Cannot connect to Kubernetes cluster"
        exit 1
    fi
    echo "✓ Kubernetes cluster is accessible"

    # Check storage class
    if kubectl get storageclass &> /dev/null; then
        echo "✓ Storage class available"
    else
        echo "⚠ No storage class found - installing local-path provisioner"
        kubectl apply -f https://raw.githubusercontent.com/rancher/local-path-provisioner/v0.0.24/deploy/local-path-storage.yaml
        # Mark it as default
        kubectl patch storageclass local-path -p '{"metadata":{"annotations":{"storageclass.kubernetes.io/is-default-class":"true"}}}'
    fi

    # Check vm.max_map_count for Elasticsearch
    if [ -f /proc/sys/vm/max_map_count ]; then
        CURRENT_LIMIT=$(cat /proc/sys/vm/max_map_count)
        if [ "$CURRENT_LIMIT" -lt 262144 ]; then
            echo "⚠ vm.max_map_count is $CURRENT_LIMIT (needs 262144 for Elasticsearch)"
            echo "  Run: sudo sysctl -w vm.max_map_count=262144"
            if [ "$K3S_MODE" = true ]; then
                sudo sysctl -w vm.max_map_count=262144 || true
                echo "vm.max_map_count=262144" | sudo tee /etc/sysctl.d/99-elasticsearch.conf > /dev/null || true
            fi
        else
            echo "✓ vm.max_map_count is sufficient ($CURRENT_LIMIT)"
        fi
    fi
}

# Deploy all components
deploy() {
    echo ""
    echo "=== Deploying Hypothesis ==="

    # Create namespace
    echo "Creating namespace..."
    kubectl apply -f 00-namespace.yaml

    # Create secrets and configmaps
    echo "Creating secrets and configmaps..."
    kubectl apply -f 01-secrets.yaml
    kubectl apply -f 02-configmaps.yaml

    # Deploy databases
    echo "Deploying databases (this may take a few minutes)..."
    kubectl apply -f 10-postgresql.yaml
    kubectl apply -f 11-elasticsearch.yaml
    kubectl apply -f 12-redis.yaml
    kubectl apply -f 13-rabbitmq.yaml

    # Wait for databases
    echo "Waiting for PostgreSQL..."
    kubectl wait --for=condition=ready pod -l app=postgresql -n $NAMESPACE --timeout=120s || true

    echo "Waiting for Elasticsearch..."
    kubectl wait --for=condition=ready pod -l app=elasticsearch -n $NAMESPACE --timeout=180s || true

    echo "Waiting for Redis..."
    kubectl wait --for=condition=ready pod -l app=redis -n $NAMESPACE --timeout=60s || true

    echo "Waiting for RabbitMQ..."
    kubectl wait --for=condition=ready pod -l app=rabbitmq -n $NAMESPACE --timeout=60s || true

    # Deploy applications
    echo "Deploying Hypothesis applications..."
    kubectl apply -f 20-hypothesis.yaml
    kubectl apply -f 21-via.yaml

    # Wait for applications
    echo "Waiting for Hypothesis to be ready..."
    kubectl rollout status deployment/hypothesis-h -n $NAMESPACE --timeout=300s || true

    # Deploy ingress
    echo "Deploying ingress..."
    if [ "$K3S_MODE" = true ]; then
        kubectl apply -f 30-ingress-k3s.yaml
    else
        kubectl apply -f 30-ingress.yaml
    fi

    echo ""
    echo "=== Deployment Complete ==="
}

# Show status
show_status() {
    echo ""
    echo "=== Status ==="
    kubectl get pods -n $NAMESPACE
    echo ""
    kubectl get svc -n $NAMESPACE
    echo ""
    kubectl get ingress -n $NAMESPACE
}

# Show access info
show_access_info() {
    echo ""
    echo "=== Access Information ==="

    if [ "$K3S_MODE" = true ]; then
        NODE_IP=$(kubectl get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}')
        echo ""
        echo "Add this to your /etc/hosts file:"
        echo "  $NODE_IP hypothesis.local via.local ws.local"
        echo ""
        echo "Then access Hypothesis at:"
        echo "  http://hypothesis.local"
        echo ""
        echo "Or use port-forwarding:"
        echo "  kubectl port-forward -n $NAMESPACE svc/hypothesis-h 5000:5000"
        echo "  Then access http://localhost:5000"
    else
        echo "Check your ingress controller for the external IP"
        echo "  kubectl get ingress -n $NAMESPACE"
    fi
}

# Main
main() {
    echo "Hypothesis Kubernetes Deployment"
    echo "================================="
    echo ""

    check_prereqs
    deploy
    show_status
    show_access_info

    echo ""
    echo "To configure Discord OAuth, edit 01-secrets.yaml and run:"
    echo "  kubectl apply -f 01-secrets.yaml"
    echo "  kubectl rollout restart deployment/hypothesis-h -n $NAMESPACE"
    echo ""
    echo "For logs:"
    echo "  kubectl logs -f deployment/hypothesis-h -n $NAMESPACE"
}

# Handle arguments
case "${1:-}" in
    status)
        show_status
        ;;
    delete)
        echo "Deleting Hypothesis deployment..."
        kubectl delete namespace $NAMESPACE --wait=false
        echo "Namespace deletion initiated"
        ;;
    *)
        main
        ;;
esac
