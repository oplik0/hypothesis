Excellent. Now I have all the context. Let me create a comprehensive updated guide that addresses your Discord OAuth with guild verification and integrates DocDrop.

## Discord OAuth2 + Guild Check with Hypothesis: Updated Architecture

You're correct that **Discord OAuth2 is not natively supported out-of-the-box** in Hypothesis, but it's definitely achievable. Here's the complete solution:

***

## 1. **Hypothesis SSO Support Status**

Hypothesis `h` currently supports:
- **SAML2** (native, through `python3-saml`)
- **OAuth2/OIDC** (partial—mainly through reverse proxy solutions like oauth2-proxy)
- **Internal user/password authentication**

**Discord OAuth is not directly supported**, so you'll need a custom auth provider. Two approaches:

### **Option A: OAuth2-Proxy (Simpler, Reverse Proxy Layer)**
Use `oauth2-proxy` as middleware between users and h to handle Discord OAuth + guild verification.

### **Option B: Custom h Auth Provider (More Control)**
Integrate Discord OAuth directly into h's authentication layer.

I recommend **Option A** for simplicity, but I'll show both approaches.

***

## 2. **Architecture: Option A (oauth2-proxy - Recommended)**

```
User Browser
    ↓
Discord OAuth Login
    ↓
oauth2-proxy
(Guild verification here)
    ↓
Hypothesis h (authenticated)
    ↓
API endpoints (with Discord user context)
```

### Setup oauth2-proxy for Discord Guild Verification

```yaml
# oauth2-proxy/configmap.yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: oauth2-proxy-config
  namespace: hypothesis
data:
  oauth2-proxy.cfg: |
    # OAuth2 Proxy Configuration
    
    # Discord OAuth Settings
    provider = "oidc"
    provider_display_name = "Discord"
    oidc_issuer_url = "https://discord.com/api/oauth"
    client_id = "${DISCORD_CLIENT_ID}"
    client_secret = "${DISCORD_CLIENT_SECRET}"
    
    # Redirect URL (must match Discord app settings)
    redirect_url = "https://hypothesis.example.com/oauth2/callback"
    
    # Cookie settings
    cookie_domain = "hypothesis.example.com"
    cookie_secure = true
    cookie_httponly = true
    cookie_refresh = "1h"
    
    # Session settings
    session_store_type = "redis"
    redis_connection_url = "redis://redis:6379/1"
    
    # Upstream service (h)
    upstream = "http://hypothesis-h:5000"
    
    # Listen address
    http_address = "0.0.0.0:4180"
    
    # Scopes: need identify + guilds to check membership
    scope = "openid profile email guilds"
    
    # Custom claims verification (guild check)
    # This uses oidc_groups_claim but Discord uses "guilds" 
    oidc_groups_claim = "guilds"
    
    # Require specific guild ID in user's guild list
    # You'll implement this via custom webhook/code
    
    # Pass Discord info to upstream
    pass_authorization_header = true
    pass_access_token = true
    pass_user_headers = true
    pass_host_header = true
---
apiVersion: v1
kind: Secret
metadata:
  name: oauth2-proxy-secret
  namespace: hypothesis
type: Opaque
stringData:
  DISCORD_CLIENT_ID: your-discord-app-id
  DISCORD_CLIENT_SECRET: your-discord-app-secret
```

**Problem with oauth2-proxy alone:** Discord OAuth doesn't return guild membership in standard OIDC claims—you need an additional verification step.

**Solution:** Add a middleware service that verifies guild membership:

```python
# discord-guild-checker.py (custom middleware service)
from flask import Flask, request, redirect, jsonify
import requests

app = Flask(__name__)
DISCORD_API_URL = "https://discord.com/api/v10"
REQUIRED_GUILD_ID = "your-guild-id-here"

@app.route('/verify-guild', methods=['POST'])
def verify_guild():
    """Verify user is member of required guild"""
    token = request.headers.get('Authorization', '').replace('Bearer ', '')
    if not token:
        return jsonify({'error': 'No token'}), 401
    
    try:
        # Get user's guilds
        headers = {'Authorization': f'Bearer {token}'}
        r = requests.get(f'{DISCORD_API_URL}/users/@me/guilds', headers=headers)
        guilds = r.json()
        
        guild_ids = [g['id'] for g in guilds]
        
        if REQUIRED_GUILD_ID not in guild_ids:
            return jsonify({
                'error': 'Not member of required guild',
                'required_guild': REQUIRED_GUILD_ID,
                'user_guilds': guild_ids
            }), 403
        
        return jsonify({'verified': True, 'guild_id': REQUIRED_GUILD_ID}), 200
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5001)
```

***

## 3. **Architecture: Option B (Custom h Auth Provider - More Control)**

This integrates Discord OAuth directly into h:

```python
# h/auth/providers/discord.py
"""
Discord OAuth2 authentication provider for Hypothesis
Includes guild membership verification
"""
import os
import requests
from datetime import datetime
from pyramid.httpexceptions import HTTPForbidden, HTTPUnauthorized
from h import models
from h.auth import _get_cookies

DISCORD_API_URL = "https://discord.com/api/v10"
REQUIRED_GUILD_ID = os.environ.get('DISCORD_REQUIRED_GUILD_ID')

class DiscordOAuthProvider:
    def __init__(self, request):
        self.request = request
        self.client_id = os.environ.get('DISCORD_CLIENT_ID')
        self.client_secret = os.environ.get('DISCORD_CLIENT_SECRET')
        self.redirect_uri = f"{os.environ.get('HYPOTHESIS_BASE_URL')}/api/sso/callback"
    
    def get_authorization_url(self):
        """Generate Discord OAuth authorization URL"""
        return (
            f"https://discord.com/api/oauth2/authorize?"
            f"client_id={self.client_id}&"
            f"redirect_uri={self.redirect_uri}&"
            f"response_type=code&"
            f"scope=identify+email+guilds"
        )
    
    def exchange_code_for_token(self, code):
        """Exchange authorization code for access token"""
        data = {
            'client_id': self.client_id,
            'client_secret': self.client_secret,
            'grant_type': 'authorization_code',
            'code': code,
            'redirect_uri': self.redirect_uri,
            'scope': 'identify email guilds'
        }
        
        response = requests.post(
            f'{DISCORD_API_URL}/oauth2/token',
            data=data
        )
        
        if response.status_code != 200:
            raise HTTPUnauthorized(
                detail='Failed to exchange code for token'
            )
        
        return response.json()['access_token']
    
    def get_user_info(self, access_token):
        """Fetch user info from Discord"""
        headers = {'Authorization': f'Bearer {access_token}'}
        response = requests.get(
            f'{DISCORD_API_URL}/users/@me',
            headers=headers
        )
        
        if response.status_code != 200:
            raise HTTPUnauthorized(detail='Failed to fetch user info')
        
        return response.json()
    
    def verify_guild_membership(self, access_token, user_id):
        """
        Verify user is member of required guild
        Returns: guild member object if verified, raises HTTPForbidden otherwise
        """
        headers = {'Authorization': f'Bearer {access_token}'}
        
        # Get user's guilds
        response = requests.get(
            f'{DISCORD_API_URL}/users/@me/guilds',
            headers=headers
        )
        
        if response.status_code != 200:
            raise HTTPUnauthorized(detail='Failed to fetch user guilds')
        
        guilds = response.json()
        guild_ids = [g['id'] for g in guilds]
        
        if REQUIRED_GUILD_ID not in guild_ids:
            raise HTTPForbidden(
                detail=f'User is not member of required guild {REQUIRED_GUILD_ID}'
            )
        
        # Optionally, get member details from the guild
        # (Requires bot token, more complex)
        return True
    
    def authenticate(self):
        """Main authentication flow"""
        code = self.request.GET.get('code')
        
        if not code:
            raise HTTPUnauthorized(detail='No authorization code provided')
        
        # Exchange code for token
        access_token = self.exchange_code_for_token(code)
        
        # Get user info
        user_info = self.get_user_info(access_token)
        discord_user_id = user_info['id']
        discord_username = user_info['username']
        email = user_info.get('email')
        
        # Verify guild membership
        self.verify_guild_membership(access_token, discord_user_id)
        
        # Find or create h user
        user = models.User.get_by_username(
            self.request.db,
            f"discord_{discord_user_id}"
        )
        
        if not user:
            # Create new user
            user = models.User(
                username=f"discord_{discord_user_id}",
                email=email,
                display_name=discord_username,
            )
            self.request.db.add(user)
            self.request.db.flush()
        
        # Update user info
        user.display_name = discord_username
        if email:
            user.email = email
        
        self.request.db.commit()
        
        # Set authentication cookies
        headers = _get_cookies(self.request, user)
        
        return user, headers
```

Then add to h's routing configuration:

```python
# h/views/auth.py (add route)
from h.auth.providers.discord import DiscordOAuthProvider

@view_config(
    route_name='sso_callback',
    request_method='GET',
    context=Exception,
    permission=NO_PERMISSION_REQUIRED,
    http_cache=0,
)
def sso_callback(request):
    """Handle SSO provider callback (Discord, etc)"""
    provider_type = request.GET.get('provider', 'discord')
    
    if provider_type == 'discord':
        provider = DiscordOAuthProvider(request)
        user, headers = provider.authenticate()
        
        # Redirect to app
        response = request.response
        response.status = 302
        response.location = '/app.html'
        for name, value in headers:
            response.headers[name] = value
        
        return response
    
    raise HTTPBadRequest(detail='Unknown provider')
```

***

## 4. **Updated Kubernetes Deployment with Discord OAuth**

```yaml
# h/secret.yaml (updated)
apiVersion: v1
kind: Secret
metadata:
  name: h-secret
  namespace: hypothesis
type: Opaque
stringData:
  SESSION_SECRET: your-very-secure-random-secret
  DISCORD_CLIENT_ID: your-discord-app-id
  DISCORD_CLIENT_SECRET: your-discord-app-secret
  DISCORD_REQUIRED_GUILD_ID: "your-guild-id-here"  # e.g., "1234567890"
  HYPOTHESIS_BASE_URL: https://hypothesis.example.com
```

```yaml
# h/deployment.yaml (updated with Discord env vars)
apiVersion: apps/v1
kind: Deployment
metadata:
  name: hypothesis-h
  namespace: hypothesis
spec:
  replicas: 2
  selector:
    matchLabels:
      app: hypothesis-h
  template:
    metadata:
      labels:
        app: hypothesis-h
    spec:
      containers:
      - name: gunicorn
        image: hypothesis/h:latest
        ports:
        - containerPort: 5000
        envFrom:
        - configMapRef:
            name: h-config
        - secretRef:
            name: h-secret
        env:
        - name: PYTHONUNBUFFERED
          value: "1"
        - name: DISCORD_CLIENT_ID
          valueFrom:
            secretKeyRef:
              name: h-secret
              key: DISCORD_CLIENT_ID
        - name: DISCORD_CLIENT_SECRET
          valueFrom:
            secretKeyRef:
              name: h-secret
              key: DISCORD_CLIENT_SECRET
        - name: DISCORD_REQUIRED_GUILD_ID
          valueFrom:
            secretKeyRef:
              name: h-secret
              key: DISCORD_REQUIRED_GUILD_ID
        # ... rest of deployment spec
```

***

## 5. **DocDrop Integration with Hypothesis + Discord SSO**

Now integrating DocDrop with your Hypothesis deployment:

```yaml
# droppdf/configmap.yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: droppdf-config
  namespace: hypothesis
data:
  .env: |
    # Database
    DB_NAME=droppdf
    DB_USER=droppdf_user
    DB_PASSWORD=${DB_PASSWORD}
    DB_HOST=postgresql
    DB_PORT=5432
    
    # Django
    DJANGO_SERVER=production
    DJANGO_DEBUG=false
    DJANGO_SECRET_KEY=${DJANGO_SECRET_KEY}
    
    # Hypothesis Integration
    HYPOTHESIS_API_URL=https://hypothesis.example.com/api
    HYPOTHESIS_CLIENT_URL=https://hypothesis.example.com
    
    # Discord SSO (inherited from h)
    DISCORD_CLIENT_ID=${DISCORD_CLIENT_ID}
    DISCORD_GUILD_ID=${DISCORD_REQUIRED_GUILD_ID}
    
    # AWS S3 (for document storage)
    AWS_ACCESS_KEY_ID=${AWS_ACCESS_KEY_ID}
    AWS_SECRET_ACCESS_KEY=${AWS_SECRET_ACCESS_KEY}
    AWS_STORAGE_BUCKET_NAME=droppdf-docs
    AWS_S3_REGION_NAME=us-east-1
    
    # RabbitMQ (for Celery)
    CELERY_BROKER_URL=amqp://guest:guest@rabbitmq:5672/
    CELERY_RESULT_BACKEND=redis://redis:6379/1
    
    # LibreOffice conversion
    LIBREOFFICE_PATH=/usr/bin/soffice
    
    # OCR
    MAX_SIM_OCR_PROCESSES=2
---
apiVersion: v1
kind: Secret
metadata:
  name: droppdf-secret
  namespace: hypothesis
type: Opaque
stringData:
  DB_PASSWORD: secure-db-password
  DJANGO_SECRET_KEY: secure-django-key
  AWS_ACCESS_KEY_ID: your-aws-key
  AWS_SECRET_ACCESS_KEY: your-aws-secret
  DISCORD_CLIENT_ID: your-discord-app-id
  DISCORD_REQUIRED_GUILD_ID: your-guild-id
```

```yaml
# droppdf/deployment.yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: droppdf
  namespace: hypothesis
spec:
  replicas: 1
  selector:
    matchLabels:
      app: droppdf
  template:
    metadata:
      labels:
        app: droppdf
    spec:
      serviceAccountName: droppdf
      containers:
      # Django app container
      - name: django
        image: droppdf:latest  # Your custom DocDrop image
        ports:
        - containerPort: 8000
        envFrom:
        - configMapRef:
            name: droppdf-config
        - secretRef:
            name: droppdf-secret
        env:
        - name: PYTHONUNBUFFERED
          value: "1"
        volumeMounts:
        - name: shared-volume
          mountPath: /app/uploads
        livenessProbe:
          httpGet:
            path: /health/
            port: 8000
          initialDelaySeconds: 30
          periodSeconds: 10
        readinessProbe:
          httpGet:
            path: /health/
            port: 8000
          initialDelaySeconds: 10
          periodSeconds: 5
        resources:
          requests:
            memory: "512Mi"
            cpu: "250m"
          limits:
            memory: "1Gi"
            cpu: "500m"
      
      # Celery worker container
      - name: celery-worker
        image: droppdf:latest
        command: ["celery", "-A", "droppdf", "worker", "-l", "info"]
        envFrom:
        - configMapRef:
            name: droppdf-config
        - secretRef:
            name: droppdf-secret
        env:
        - name: PYTHONUNBUFFERED
          value: "1"
        volumeMounts:
        - name: shared-volume
          mountPath: /app/uploads
        - name: libreoffice-cache
          mountPath: /tmp/libreoffice
        resources:
          requests:
            memory: "1Gi"
            cpu: "500m"
          limits:
            memory: "2Gi"
            cpu: "1000m"
      
      # Optional: Celery beat (scheduler for periodic tasks)
      - name: celery-beat
        image: droppdf:latest
        command: ["celery", "-A", "droppdf", "beat", "-l", "info"]
        envFrom:
        - configMapRef:
            name: droppdf-config
        - secretRef:
            name: droppdf-secret
        env:
        - name: PYTHONUNBUFFERED
          value: "1"
        volumeMounts:
        - name: shared-volume
          mountPath: /app/uploads
        resources:
          requests:
            memory: "256Mi"
            cpu: "100m"
          limits:
            memory: "512Mi"
            cpu: "250m"
      
      volumes:
      - name: shared-volume
        emptyDir: {}
      - name: libreoffice-cache
        emptyDir: {}
---
apiVersion: v1
kind: Service
metadata:
  name: droppdf
  namespace: hypothesis
spec:
  selector:
    app: droppdf
  ports:
  - port: 8000
    targetPort: 8000
  type: ClusterIP
```

```yaml
# rabbitmq/deployment.yaml (for Celery)
apiVersion: apps/v1
kind: Deployment
metadata:
  name: rabbitmq
  namespace: hypothesis
spec:
  replicas: 1
  selector:
    matchLabels:
      app: rabbitmq
  template:
    metadata:
      labels:
        app: rabbitmq
    spec:
      containers:
      - name: rabbitmq
        image: rabbitmq:3-management-alpine
        ports:
        - containerPort: 5672  # AMQP
        - containerPort: 15672  # Management UI
        env:
        - name: RABBITMQ_DEFAULT_USER
          value: guest
        - name: RABBITMQ_DEFAULT_PASS
          value: guest
        volumeMounts:
        - name: rabbitmq-data
          mountPath: /var/lib/rabbitmq
        livenessProbe:
          exec:
            command:
            - rabbitmq-diagnostics
            - -q
            - ping
          initialDelaySeconds: 30
          periodSeconds: 10
      volumes:
      - name: rabbitmq-data
        emptyDir: {}
---
apiVersion: v1
kind: Service
metadata:
  name: rabbitmq
  namespace: hypothesis
spec:
  selector:
    app: rabbitmq
  ports:
  - name: amqp
    port: 5672
    targetPort: 5672
  - name: management
    port: 15672
    targetPort: 15672
  type: ClusterIP
```

***

## 6. **Updated Ingress with Both Services**

```yaml
# ingress/ingress.yaml (updated)
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: hypothesis-ingress
  namespace: hypothesis
  annotations:
    cert-manager.io/cluster-issuer: letsencrypt-prod
    nginx.ingress.kubernetes.io/proxy-body-size: 100m
spec:
  ingressClassName: nginx
  tls:
  - hosts:
    - hypothesis.example.com
    - via.example.com
    - droppdf.example.com
    secretName: hypothesis-tls
  rules:
  - host: hypothesis.example.com
    http:
      paths:
      - path: /
        pathType: Prefix
        backend:
          service:
            name: hypothesis-h
            port:
              number: 5000
  - host: via.example.com
    http:
      paths:
      - path: /
        pathType: Prefix
        backend:
          service:
            name: via-proxy
            port:
              number: 9083
  - host: droppdf.example.com
    http:
      paths:
      - path: /
        pathType: Prefix
        backend:
          service:
            name: droppdf
            port:
              number: 8000
```

***

## 7. **Discord App Setup**

In Discord Developer Portal:

```
1. Create new application
2. Go to OAuth2 > General
3. Add Redirect URL:
   https://hypothesis.example.com/api/sso/callback
   
4. Set Scopes:
   - identify
   - email
   - guilds
   
5. Copy Client ID and Secret
6. Store in Kubernetes secret
```

***

## 8. **Guild Verification Implementation Details**

The guild check happens in multiple places:

```python
# droppdf/models.py
from django.db import models
from h import models as h_models

class DiscordUser(models.Model):
    """Track Discord user information"""
    discord_id = models.CharField(max_length=50, unique=True)
    h_user = models.OneToOneField(h_models.User, on_delete=models.CASCADE)
    guild_id = models.CharField(max_length=50)  # Required guild
    verified_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'discord_users'

# droppdf/decorators.py
from functools import wraps
from django.http import HttpResponseForbidden

def require_guild_membership(view_func):
    """Decorator to verify user is in required Discord guild"""
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not hasattr(request.user, 'discord_user'):
            return HttpResponseForbidden('Not authenticated via Discord')
        
        # Guild check already done at OAuth level
        # But can re-verify here if needed
        return view_func(request, *args, **kwargs)
    
    return wrapper
```

***

## 9. **Development/Testing Workflow**

```bash
# 1. Create Discord test app
#    (Save credentials)

# 2. Deploy to K8S
kubectl apply -f postgresql/
kubectl apply -f redis/
kubectl apply -f rabbitmq/
kubectl apply -f h/
kubectl apply -f via/
kubectl apply -f droppdf/
kubectl apply -f ingress/

# 3. Test Discord login flow
# Visit: https://hypothesis.example.com/api/sso/discord
# Should redirect to Discord login
# After approval, verify guild membership
# Should create h user with discord_ prefix

# 4. Monitor guild verification
kubectl logs -f deployment/hypothesis-h -n hypothesis
kubectl logs -f deployment/droppdf -n hypothesis

# 5. Test DocDrop document upload
# Upload PDF to droppdf.example.com
# Should trigger Celery task
# Monitor: kubectl logs -f deployment/droppdf -n hypothesis (celery-worker)
```

***

## 10. **Key Takeaways on Your Implementation**

| Aspect | Answer |
|--------|--------|
| **Is Discord OAuth natively supported in h?** | No, requires custom auth provider or oauth2-proxy middleware |
| **Guild check support?** | Not in h itself; must be added via custom provider (Option B) or middleware (Option A) |
| **DocDrop integration?** | Yes, runs alongside h/via, shares PostgreSQL, Discord SSO inheritance |
| **Effort level** | Medium—~200-300 lines of custom Python code for Discord provider |
| **Recommendation** | Use Option B (custom h provider) for tighter integration, guild verification on every auth |

***

Let me know if you need clarification on:
- Building the custom Docker image for h with Discord provider
- Specific guild permission checks (vs just membership)
- DocDrop document annotation workflow with Hypothesis
- Production-ready error handling and rate limiting for Discord API