#!/bin/bash
set -e

# Let's Encrypt + cert-manager setup for Hypothesis
# This script installs cert-manager and configures Let's Encrypt for *.cwc.blizni.uk

NAMESPACE="hypothesis"
EMAIL="admin@blizni.uk"  # Change this to your email

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

log_info() {
    echo -e "${BLUE}[INFO]${NC} $1"
}

log_success() {
    echo -e "${GREEN}[SUCCESS]${NC} $1"
}

log_warn() {
    echo -e "${YELLOW}[WARN]${NC} $1"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

# Check if cert-manager is installed
check_cert_manager() {
    log_info "Checking for cert-manager..."

    if kubectl get pods -n cert-manager 2>/dev/null | grep -q cert-manager; then
        log_success "cert-manager is already installed"
        return 0
    fi

    return 1
}

# Install cert-manager
install_cert_manager() {
    log_info "Installing cert-manager..."

    # Install CRDs first
    kubectl apply -f https://github.com/cert-manager/cert-manager/releases/download/v1.13.0/cert-manager.crds.yaml

    # Install cert-manager
    kubectl apply -f https://github.com/cert-manager/cert-manager/releases/download/v1.13.0/cert-manager.yaml

    # Wait for cert-manager to be ready
    log_info "Waiting for cert-manager to be ready..."
    kubectl wait --for=condition=available --timeout=120s deployment/cert-manager -n cert-manager
    kubectl wait --for=condition=available --timeout=120s deployment/cert-manager-cainjector -n cert-manager
    kubectl wait --for=condition=available --timeout=120s deployment/cert-manager-webhook -n cert-manager

    log_success "cert-manager installed successfully"
}

# Create Let's Encrypt ClusterIssuer
create_cluster_issuer() {
    log_info "Creating Let's Encrypt ClusterIssuer..."

    cat <<EOF | kubectl apply -f -
apiVersion: cert-manager.io/v1
kind: ClusterIssuer
metadata:
  name: letsencrypt-prod
spec:
  acme:
    server: https://acme-v02.api.letsencrypt.org/directory
    email: ${EMAIL}
    privateKeySecretRef:
      name: letsencrypt-prod
    solvers:
    - http01:
        ingress:
          class: nginx
---
apiVersion: cert-manager.io/v1
kind: ClusterIssuer
metadata:
  name: letsencrypt-staging
spec:
  acme:
    server: https://acme-staging-v02.api.letsencrypt.org/directory
    email: ${EMAIL}
    privateKeySecretRef:
      name: letsencrypt-staging
    solvers:
    - http01:
        ingress:
          class: nginx
EOF

    log_success "ClusterIssuers created"
}

# Verify DNS is set up
check_dns() {
    log_info "Checking DNS configuration..."

    local domains=("h.cwc.blizni.uk" "via.cwc.blizni.uk" "ws.cwc.blizni.uk")
    local all_ok=true

    for domain in "${domains[@]}"; do
        if host "$domain" >/dev/null 2>&1 || nslookup "$domain" >/dev/null 2>&1; then
            local ip=$(host "$domain" 2>/dev/null | awk '/has address/ { print $4 }' | head -1)
            log_success "$domain resolves to $ip"
        else
            log_warn "$domain does not resolve - DNS may not be configured yet"
            all_ok=false
        fi
    done

    if [ "$all_ok" = false ]; then
        log_warn "Some domains don't resolve yet. Let's Encrypt will fail until DNS is configured."
        log_info "Make sure these domains point to your ingress controller IP:"
        kubectl get svc -n ingress-nginx ingress-nginx-controller 2>/dev/null || \
        kubectl get svc -n kube-system traefik 2>/dev/null || \
        echo "  Could not detect ingress controller"
    fi
}

# Verify certificates are issued
verify_certificates() {
    log_info "Checking certificate status..."

    sleep 5

    kubectl get certificates -n "$NAMESPACE"

    log_info "Waiting for certificates to be issued (this may take 1-2 minutes)..."

    kubectl wait --for=condition=ready --timeout=120s certificate/hypothesis-tls -n "$NAMESPACE" || true
    kubectl wait --for=condition=ready --timeout=120s certificate/hypothesis-ws-tls -n "$NAMESPACE" || true

    log_info "Certificate status:"
    kubectl describe certificates -n "$NAMESPACE" | grep -A5 "Events:" || true
}

# Main setup
main() {
    echo "=============================================="
    echo "Let's Encrypt Setup for Hypothesis"
    echo "Domains: *.cwc.blizni.uk"
    echo "=============================================="
    echo ""

    # Check if kubectl is available
    if ! command -v kubectl >/dev/null 2>&1; then
        log_error "kubectl not found. Please install kubectl first."
        exit 1
    fi

    # Check if we can connect to the cluster
    if ! kubectl cluster-info >/dev/null 2>&1; then
        log_error "Cannot connect to Kubernetes cluster"
        exit 1
    fi

    # Install cert-manager if not present
    if ! check_cert_manager; then
        install_cert_manager
    fi

    # Create ClusterIssuer
    create_cluster_issuer

    # Check DNS
    check_dns

    log_success "Let's Encrypt setup complete!"
    echo ""
    log_info "Next steps:"
    echo "  1. Ensure your ingress controller is exposed with a public IP"
    echo "  2. Point DNS records (h.cwc.blizni.uk, via.cwc.blizni.uk, ws.cwc.blizni.uk) to that IP"
    echo "  3. Deploy Hypothesis: kubectl apply -k ."
    echo "  4. Wait for certificates: ./setup-letsencrypt.sh verify"
    echo ""
    log_info "To check certificate status:"
    echo "  kubectl get certificates,certificaterequests -n $NAMESPACE"
    echo ""
}

# Handle arguments
case "${1:-setup}" in
    setup)
        main
        ;;
    verify)
        verify_certificates
        ;;
    uninstall)
        log_warn "Uninstalling cert-manager..."
        kubectl delete -f https://github.com/cert-manager/cert-manager/releases/download/v1.13.0/cert-manager.yaml --ignore-not-found=true
        kubectl delete -f https://github.com/cert-manager/cert-manager/releases/download/v1.13.0/cert-manager.crds.yaml --ignore-not-found=true
        log_success "cert-manager uninstalled"
        ;;
    *)
        echo "Usage: $0 [command]"
        echo ""
        echo "Commands:"
        echo "  setup     Install cert-manager and configure Let's Encrypt (default)"
        echo "  verify    Check certificate status"
        echo "  uninstall Remove cert-manager"
        echo ""
        ;;
esac
