#!/usr/bin/env bash
set -e

# Generate secure secrets for Hypothesis K8S deployment
# This script generates cryptographically secure random values and updates the secret files

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NAMESPACE="hypothesis"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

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

# Generate a secure random string of specified length
# Usage: generate_secret <length>
generate_secret() {
    local length=${1:-32}
    openssl rand -hex "$length" 2>/dev/null || head -c "$length" /dev/urandom | xxd -p | head -c "$((length * 2))"
}

# Generate a secure password
# Usage: generate_password <length>
generate_password() {
    local length=${1:-24}
    # Mix of alphanumeric and special chars, excluding problematic ones
    tr -dc 'A-Za-z0-9!@#$%^&*' < /dev/urandom | head -c "$length"
}

# Generate JWT signing key (needs to be symmetric)
generate_jwt_key() {
    openssl rand -hex 32
}

# Generate secrets and update files
generate_all_secrets() {
    log_info "Generating secure random secrets..."
    echo ""

    # Core application secrets
    SECRET_KEY=$(generate_secret 48)
    JWT_SIGNING_KEY=$(generate_jwt_key)
    COOKIE_SECRET=$(generate_secret 32)
    COOKIE_SALT=$(generate_secret 16)

    # Database credentials
    DB_PASSWORD=$(generate_password 24)
    DB_USER="h_user_$(openssl rand -hex 4)"

    # Elasticsearch credentials
    ES_PASSWORD=$(generate_password 24)

    # RabbitMQ credentials
    RABBITMQ_USER="rmq_$(openssl rand -hex 4)"
    RABBITMQ_PASS=$(generate_password 24)

    # OIDC secrets (if needed)
    OIDC_SECRET=$(generate_secret 32)

    log_success "Generated secure random values"
    echo ""
}

# Update 01-secrets.yaml with generated values
update_secrets_file() {
    log_info "Updating 01-secrets.yaml..."

    local secrets_file="$SCRIPT_DIR/01-secrets.yaml"

    if [ ! -f "$secrets_file" ]; then
        log_error "01-secrets.yaml not found in $SCRIPT_DIR"
        exit 1
    fi

    # Create a backup
    cp "$secrets_file" "${secrets_file}.backup.$(date +%Y%m%d_%H%M%S)"

    # Use sed to replace placeholder values
    # Note: Using | as delimiter to avoid issues with special characters

    # Core secrets
    sed -i "s|SECRET_KEY: \"[^\"]*\"|SECRET_KEY: \"$SECRET_KEY\"|" "$secrets_file"
    sed -i "s|JWT_SIGNING_KEY: \"[^\"]*\"|JWT_SIGNING_KEY: \"$JWT_SIGNING_KEY\"|" "$secrets_file"
    sed -i "s|H_API_AUTH_COOKIE_SECRET_KEY: \"[^\"]*\"|H_API_AUTH_COOKIE_SECRET_KEY: \"$COOKIE_SECRET\"|" "$secrets_file"
    sed -i "s|H_API_AUTH_COOKIE_SALT: \"[^\"]*\"|H_API_AUTH_COOKIE_SALT: \"$COOKIE_SALT\"|" "$secrets_file"

    # Database URL (update password)
    sed -i "s|postgresql://postgres:postgres@postgresql|postgresql://$DB_USER:$DB_PASSWORD@postgresql|" "$secrets_file"

    # PostgreSQL secret (update both files)
    sed -i "s|POSTGRES_PASSWORD:.*|POSTGRES_PASSWORD: $DB_PASSWORD|" "$secrets_file"
    sed -i "s|POSTGRES_USER:.*|POSTGRES_USER: $DB_USER|" "$secrets_file"

    # Elasticsearch password
    sed -i "s|ELASTIC_PASSWORD:.*|ELASTIC_PASSWORD: $ES_PASSWORD|" "$secrets_file"

    # RabbitMQ URL
    sed -i "s|amqp://[^:]*:[^@]*@rabbitmq|amqp://$RABBITMQ_USER:$RABBITMQ_PASS@rabbitmq|" "$secrets_file"

    # RabbitMQ secret credentials
    sed -i "s|RABBITMQ_DEFAULT_USER: \"[^\"]*\"|RABBITMQ_DEFAULT_USER: \"$RABBITMQ_USER\"|" "$secrets_file"
    sed -i "s|RABBITMQ_DEFAULT_PASS: \"[^\"]*\"|RABBITMQ_DEFAULT_PASS: \"$RABBITMQ_PASS\"|" "$secrets_file"

    log_success "Updated 01-secrets.yaml"
    echo ""
}

# Update PostgreSQL secret in 10-postgresql.yaml
update_postgres_file() {
    log_info "Updating 10-postgresql.yaml..."

    local pg_file="$SCRIPT_DIR/10-postgresql.yaml"

    if [ -f "$pg_file" ]; then
        cp "$pg_file" "${pg_file}.backup.$(date +%Y%m%d_%H%M%S)"
        sed -i "s|postgres|$(generate_password 16)" "$pg_file"
        log_success "Updated 10-postgresql.yaml"
    fi
    echo ""
}

# Apply secrets to Kubernetes
apply_to_kubernetes() {
    log_info "Applying secrets to Kubernetes..."

    if ! kubectl cluster-info >/dev/null 2>&1; then
        log_error "Cannot connect to Kubernetes cluster"
        log_info "Make sure KUBECONFIG is set correctly"
        return 1
    fi

    # Create namespace if it doesn't exist
    kubectl create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl apply -f -

    # Apply the secrets
    kubectl apply -f "$SCRIPT_DIR/01-secrets.yaml"

    log_success "Secrets applied to Kubernetes"
    echo ""
}

# Display the generated secrets (optional)
display_secrets() {
    log_warn "Generated Secrets (SAVE THESE SECURELY):"
    echo "=========================================="
    echo ""
    echo "Core Application:"
    echo "  SECRET_KEY:           (hidden - check 01-secrets.yaml)"
    echo "  JWT_SIGNING_KEY:      (hidden - check 01-secrets.yaml)"
    echo "  COOKIE_SECRET:        (hidden - check 01-secrets.yaml)"
    echo ""
    echo "Database:"
    echo "  DB_USER:              $DB_USER"
    echo "  DB_PASSWORD:          (hidden - check 01-secrets.yaml)"
    echo ""
    echo "RabbitMQ:"
    echo "  RABBITMQ_USER:        $RABBITMQ_USER"
    echo "  RABBITMQ_PASS:        (hidden - check 01-secrets.yaml)"
    echo ""
    echo "Elasticsearch:"
    echo "  ES_PASSWORD:          (hidden - check 01-secrets.yaml)"
    echo ""
    echo "=========================================="
    echo ""
    log_warn "IMPORTANT: Store these secrets in a password manager!"
    log_warn "Backup files created with .backup.<timestamp> suffix"
    echo ""
}

# Create a sealed secret (for GitOps workflows)
create_sealed_secret() {
    log_info "Creating sealed secret for GitOps..."

    if ! command -v kubeseal >/dev/null 2>&1; then
        log_warn "kubeseal not found. Install it to create sealed secrets."
        log_info "See: https://github.com/bitnami-labs/sealed-secrets"
        return 0
    fi

    kubectl create secret generic h-secret \
        --namespace="$NAMESPACE" \
        --from-literal=SECRET_KEY="$SECRET_KEY" \
        --from-literal=JWT_SIGNING_KEY="$JWT_SIGNING_KEY" \
        --from-literal=H_API_AUTH_COOKIE_SECRET_KEY="$COOKIE_SECRET" \
        --from-literal=H_API_AUTH_COOKIE_SALT="$COOKIE_SALT" \
        --from-literal=DATABASE_URL="postgresql://$DB_USER:$DB_PASSWORD@postgresql:5432/hypothesis" \
        --from-literal=ELASTICSEARCH_URL="http://elastic:$ES_PASSWORD@elasticsearch:9200" \
        --from-literal=BROKER_URL="amqp://$RABBITMQ_USER:$RABBITMQ_PASS@rabbitmq:5672//" \
        --from-literal=DISCORD_CLIENT_ID="" \
        --from-literal=DISCORD_CLIENT_SECRET="" \
        --dry-run=client -o yaml | \
        kubeseal --format yaml > "$SCRIPT_DIR/01-secrets-sealed.yaml"

    log_success "Created sealed secret: 01-secrets-sealed.yaml"
    echo ""
}

# Generate Discord OAuth configuration helper
generate_discord_config() {
    echo ""
    log_info "Discord OAuth Configuration:"
    echo "============================="
    echo ""
    echo "To enable Discord OAuth, you need to:"
    echo ""
    echo "1. Create a Discord app at: https://discord.com/developers/applications"
    echo ""
    echo "2. Add redirect URL:"
    echo "   http://hypothesis.local/discord/redirect"
    echo "   (or your production domain)"
    echo ""
    echo "3. Get your Client ID and Secret from Discord"
    echo ""
    echo "4. Run this command to update secrets:"
    echo ""
    echo "   kubectl patch secret h-secret -n $NAMESPACE --type=merge -p '{"
    echo "     \"stringData\": {"
    echo "       \"DISCORD_CLIENT_ID\": \"your-app-id\","
    echo "       \"DISCORD_CLIENT_SECRET\": \"your-app-secret\","
    echo "       \"DISCORD_ALLOWED_GUILDS\": \"your-guild-id\""
    echo "     }"
    echo "   }'"
    echo ""
    echo "5. Enable the feature flag:"
    echo ""
    echo "   kubectl patch configmap h-config -n $NAMESPACE --type=merge -p '{"
    echo "     \"data\": {"
    echo "       \"FEATURE_LOG_IN_WITH_DISCORD\": \"true\""
    echo "     }"
    echo "   }'"
    echo ""
    echo "6. Restart the deployment:"
    echo ""
    echo "   kubectl rollout restart deployment/hypothesis-h -n $NAMESPACE"
    echo ""
    echo "============================="
    echo ""
}

# Main execution
main() {
    echo "=============================================="
    echo "Hypothesis K8S Secret Generator"
    echo "=============================================="
    echo ""

    # Check for openssl
    if ! command -v openssl >/dev/null 2>&1; then
        log_error "openssl is required but not installed"
        exit 1
    fi

    case "${1:-generate}" in
        generate)
            generate_all_secrets
            update_secrets_file
            display_secrets
            generate_discord_config

            log_info "Next steps:"
            echo "  1. Review the updated 01-secrets.yaml"
            echo "  2. Run: ./deploy.sh  (to deploy to Kubernetes)"
            echo "  3. Or: kubectl apply -f 01-secrets.yaml  (to apply just secrets)"
            echo ""
            ;;
        apply)
            generate_all_secrets
            update_secrets_file
            apply_to_kubernetes
            log_success "Secrets generated and applied to Kubernetes"
            ;;
        sealed)
            generate_all_secrets
            create_sealed_secret
            log_success "Sealed secret created for GitOps"
            ;;
        discord)
            generate_discord_config
            ;;
        help|--help|-h)
            echo "Usage: $0 [command]"
            echo ""
            echo "Commands:"
            echo "  generate  Generate secrets and update files (default)"
            echo "  apply     Generate secrets, update files, and apply to Kubernetes"
            echo "  sealed    Generate secrets and create a sealed secret for GitOps"
            echo "  discord   Show Discord OAuth configuration instructions"
            echo "  help      Show this help message"
            echo ""
            ;;
        *)
            log_error "Unknown command: $1"
            echo "Run '$0 help' for usage information"
            exit 1
            ;;
    esac
}

main "$@"
