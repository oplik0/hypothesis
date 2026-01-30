#!/usr/bin/env bash
set -e

# Update Hypothesis image in Kubernetes
# Usage: ./update-image.sh [tag]

NAMESPACE="hypothesis"
IMAGE="ghcr.io/oplik0/hypothesis"

# Deployments to update
DEPLOYMENTS=(
    "hypothesis-h:web,db-init"
    "hypothesis-websocket:websocket"
    "hypothesis-worker:worker"
    "hypothesis-beat:beat"
)

# Colors
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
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

# Get the tag to use
TAG=${1:-dev}
IMAGE_FULL="${IMAGE}:${TAG}"

log_info "Updating Hypothesis image to: $IMAGE_FULL"
echo ""

# Update all deployments
for dep_containers in "${DEPLOYMENTS[@]}"; do
    IFS=':' read -r deployment containers <<< "$dep_containers"

    log_info "Updating $deployment..."

    # Build kubectl set image arguments for all containers
    set_image_args=""
    IFS=',' read -ra container_list <<< "$containers"
    for container in "${container_list[@]}"; do
        set_image_args="${set_image_args}${container}=${IMAGE_FULL} "
    done

    # Update the deployment
    kubectl set image deployment/$deployment \
        $set_image_args \
        -n $NAMESPACE

done

echo ""
log_info "Waiting for rollouts to complete..."
echo ""

# Wait for all deployments to rollout
for dep_containers in "${DEPLOYMENTS[@]}"; do
    IFS=':' read -r deployment _ <<< "$dep_containers"
    log_info "Waiting for $deployment..."
    kubectl rollout status deployment/$deployment -n $NAMESPACE --timeout=300s
done

echo ""
log_success "All images updated successfully!"
echo ""

# Show current images
log_info "Current images in deployments:"
echo ""
for dep_containers in "${DEPLOYMENTS[@]}"; do
    IFS=':' read -r deployment _ <<< "$dep_containers"
    echo "Deployment: $deployment"
    kubectl get deployment $deployment -n $NAMESPACE -o jsonpath='{range .spec.template.spec.containers[*]}{"  "}{.name}{": "}{.image}{"\n"}{end}'
    echo ""
done
