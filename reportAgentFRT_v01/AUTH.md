# Azure AD Authentication Implementation Guide

This document details the complete implementation of Azure Active Directory (Azure AD / Microsoft Entra ID) authentication for a FastAPI + Next.js application. Use this as a reference for implementing the same authentication system in other projects.

---

## Table of Contents

1. [Overview](#overview)
2. [Architecture](#architecture)
3. [Prerequisites](#prerequisites)
4. [Azure AD Setup (via CLI)](#azure-ad-setup-via-cli)
5. [Backend Implementation (FastAPI)](#backend-implementation-fastapi)
6. [Frontend Implementation (Next.js)](#frontend-implementation-nextjs)
7. [Environment Variables](#environment-variables)
8. [File Structure](#file-structure)
9. [Complete Code Reference](#complete-code-reference)
10. [Testing](#testing)
11. [Troubleshooting](#troubleshooting)

---

## Overview

This implementation uses:
- **Backend**: FastAPI with PyJWT for JWT token validation
- **Frontend**: Next.js with MSAL (Microsoft Authentication Library) React
- **Auth Flow**: OAuth 2.0 Authorization Code Flow with PKCE (for SPA)

### How It Works

1. User clicks "Sign in with Microsoft" on the frontend
2. MSAL redirects to Azure AD login page
3. User authenticates with their Microsoft account
4. Azure AD returns an access token to the frontend
5. Frontend includes the token in all API requests (`Authorization: Bearer <token>`)
6. Backend validates the token against Azure AD's public keys
7. If valid, the request proceeds; if invalid, returns 401 Unauthorized

---

## Architecture

```
┌─────────────────┐     ┌─────────────────┐     ┌─────────────────┐
│                 │     │                 │     │                 │
│   Next.js App   │────▶│   Azure AD      │────▶│   FastAPI       │
│   (Frontend)    │     │   (Auth)        │     │   (Backend)     │
│                 │◀────│                 │     │                 │
└─────────────────┘     └─────────────────┘     └─────────────────┘
        │                                               │
        │           Authorization: Bearer <token>       │
        └───────────────────────────────────────────────┘
```

---

## Prerequisites

- Azure subscription with Azure AD access
- Azure CLI installed (`az` command)
- Node.js 18+ for frontend
- Python 3.9+ for backend

---

## Azure AD Setup (via CLI)

### Step 1: Login to Azure

```bash
az login
```

### Step 2: Get Your Tenant ID

```bash
az account show --query "{tenantId:tenantId, subscriptionId:id, user:user.name}" -o json
```

Output:
```json
{
  "tenantId": "your-tenant-id",
  "subscriptionId": "your-subscription-id",
  "user": "your-email@domain.com"
}
```

### Step 3: Create App Registration

```bash
az ad app create \
  --display-name "Your App Name" \
  --sign-in-audience "AzureADMyOrg" \
  --web-redirect-uris "http://localhost:3000" "https://your-production-url.com" \
  --enable-id-token-issuance true \
  --enable-access-token-issuance true \
  --query "{appId:appId, displayName:displayName, id:id}" \
  -o json
```

Output:
```json
{
  "appId": "your-client-id",
  "displayName": "Your App Name",
  "id": "object-id"
}
```

**Save the `appId` - this is your Client ID.**

### Step 4: Configure SPA Redirect URIs

```bash
az ad app update \
  --id "your-client-id" \
  --set spa='{"redirectUris":["http://localhost:3000","https://your-production-url.com"]}'
```

### Step 5: Set API Identifier URI

```bash
az ad app update \
  --id "your-client-id" \
  --identifier-uris "api://your-client-id"
```

### Step 6: Add API Scope

```bash
az ad app update \
  --id "your-client-id" \
  --set api='{"oauth2PermissionScopes":[{"adminConsentDescription":"Allow the application to access the API on behalf of the signed-in user","adminConsentDisplayName":"Access API","id":"'$(uuidgen)'","isEnabled":true,"type":"User","userConsentDescription":"Allow the application to access the API on your behalf","userConsentDisplayName":"Access API","value":"access_as_user"}]}'
```

### Step 7: Verify Configuration

```bash
az ad app show --id "your-client-id" --query "{appId:appId, displayName:displayName, identifierUris:identifierUris, spa:spa.redirectUris, scopes:api.oauth2PermissionScopes[].value}" -o json
```

---

## Backend Implementation (FastAPI)

### Step 1: Install Dependencies

Add to `requirements.txt`:
```
PyJWT[crypto]==2.8.0
```

Install:
```bash
pip install PyJWT[crypto]
```

### Step 2: Create Auth Module

Create directory structure:
```
backend/
├── auth/
│   ├── __init__.py
│   └── azure_auth.py
```

#### `backend/auth/__init__.py`

```python
# Azure AD Authentication module
```

#### `backend/auth/azure_auth.py`

```python
"""
Azure AD Authentication for FastAPI

This module provides JWT token validation for Azure AD authentication.
"""

import os
from typing import Optional
from fastapi import HTTPException, Depends, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
import jwt
from jwt import PyJWKClient
import logging

logger = logging.getLogger(__name__)

# Azure AD Configuration from environment variables
AZURE_AD_TENANT_ID = os.getenv("AZURE_AD_TENANT_ID", "")
AZURE_AD_CLIENT_ID = os.getenv("AZURE_AD_CLIENT_ID", "")
AZURE_AD_AUDIENCE = os.getenv("AZURE_AD_AUDIENCE", AZURE_AD_CLIENT_ID)

# Disable authentication for development if needed
AUTH_DISABLED = os.getenv("AUTH_DISABLED", "false").lower() == "true"

# JWT validation settings
AZURE_AD_ISSUER = f"https://login.microsoftonline.com/{AZURE_AD_TENANT_ID}/v2.0"
AZURE_AD_JWKS_URI = f"https://login.microsoftonline.com/{AZURE_AD_TENANT_ID}/discovery/v2.0/keys"

# Security scheme
security = HTTPBearer(auto_error=False)

# Cache the JWK client
_jwk_client: Optional[PyJWKClient] = None


def get_jwk_client() -> PyJWKClient:
    """Get or create cached JWK client for Azure AD."""
    global _jwk_client
    if _jwk_client is None and AZURE_AD_TENANT_ID:
        _jwk_client = PyJWKClient(AZURE_AD_JWKS_URI)
    return _jwk_client


class User:
    """Represents an authenticated user from Azure AD."""

    def __init__(self, claims: dict):
        self.claims = claims
        self.id = claims.get("oid", claims.get("sub", ""))
        self.email = claims.get("preferred_username", claims.get("email", ""))
        self.name = claims.get("name", "")
        self.roles = claims.get("roles", [])

    def __repr__(self):
        return f"User(id={self.id}, email={self.email}, name={self.name})"


async def validate_token(token: str) -> User:
    """
    Validate an Azure AD JWT token and return the user.

    Args:
        token: The JWT access token from Azure AD

    Returns:
        User object with claims from the token

    Raises:
        HTTPException: If token is invalid or expired
    """
    if not AZURE_AD_TENANT_ID or not AZURE_AD_CLIENT_ID:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Azure AD not configured. Set AZURE_AD_TENANT_ID and AZURE_AD_CLIENT_ID."
        )

    try:
        jwk_client = get_jwk_client()
        signing_key = jwk_client.get_signing_key_from_jwt(token)

        # Decode and validate the token
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            audience=AZURE_AD_AUDIENCE,
            issuer=AZURE_AD_ISSUER,
            options={
                "verify_exp": True,
                "verify_aud": True,
                "verify_iss": True,
            }
        )

        logger.debug(f"Token validated for user: {claims.get('preferred_username', 'unknown')}")
        return User(claims)

    except jwt.ExpiredSignatureError:
        logger.warning("Token has expired")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has expired",
            headers={"WWW-Authenticate": "Bearer"},
        )
    except jwt.InvalidAudienceError:
        logger.warning("Invalid token audience")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token audience",
            headers={"WWW-Authenticate": "Bearer"},
        )
    except jwt.InvalidIssuerError:
        logger.warning("Invalid token issuer")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token issuer",
            headers={"WWW-Authenticate": "Bearer"},
        )
    except jwt.PyJWTError as e:
        logger.warning(f"Token validation failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid token: {str(e)}",
            headers={"WWW-Authenticate": "Bearer"},
        )
    except Exception as e:
        logger.error(f"Unexpected error during token validation: {e}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security)
) -> Optional[User]:
    """
    FastAPI dependency to get the current authenticated user.

    Use this dependency in route handlers to require authentication:

        @router.get("/protected")
        async def protected_route(user: User = Depends(get_current_user)):
            return {"message": f"Hello {user.name}"}
    """
    # If auth is disabled, return a dummy user for development
    if AUTH_DISABLED:
        logger.debug("Authentication disabled - returning dummy user")
        return User({
            "oid": "dev-user",
            "preferred_username": "dev@localhost",
            "name": "Development User",
            "roles": ["admin"]
        })

    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return await validate_token(credentials.credentials)


async def get_optional_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security)
) -> Optional[User]:
    """
    FastAPI dependency to optionally get the current user.

    Returns None if no valid token is provided (useful for routes that
    work both authenticated and unauthenticated).
    """
    if AUTH_DISABLED:
        return User({
            "oid": "dev-user",
            "preferred_username": "dev@localhost",
            "name": "Development User",
            "roles": ["admin"]
        })

    if credentials is None:
        return None

    try:
        return await validate_token(credentials.credentials)
    except HTTPException:
        return None
```

### Step 3: Protect API Routes

Update your routes file to import and use the auth dependency:

```python
from fastapi import APIRouter, Depends, Query
from backend.auth.azure_auth import get_current_user, get_optional_user, User, validate_token

router = APIRouter()

# Protected endpoint - requires authentication
@router.get("/me")
async def get_current_user_info(user: User = Depends(get_current_user)):
    """Get the current authenticated user's information."""
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "roles": user.roles
    }

# Protected endpoint example
@router.get("/chats")
async def get_chats(user: User = Depends(get_current_user)):
    """Get all chats for the authenticated user."""
    return {"chats": [], "user": user.email}

# Protected POST endpoint
@router.post("/messages")
async def send_message(request: dict, user: User = Depends(get_current_user)):
    """Send a message - requires authentication."""
    return {"status": "ok", "user": user.email}

# WebSocket with token authentication
@router.websocket("/ws/{chat_id}")
async def websocket_endpoint(websocket: WebSocket, chat_id: str, token: Optional[str] = Query(None)):
    """WebSocket endpoint with token authentication via query parameter."""
    import os
    auth_disabled = os.getenv("AUTH_DISABLED", "false").lower() == "true"

    if not auth_disabled:
        if not token:
            await websocket.close(code=4001, reason="Missing authentication token")
            return
        try:
            user = await validate_token(token)
        except Exception as e:
            await websocket.close(code=4001, reason=f"Invalid token: {str(e)}")
            return

    await websocket.accept()
    # ... rest of websocket logic
```

---

## Frontend Implementation (Next.js)

### Step 1: Install Dependencies

```bash
npm install @azure/msal-browser @azure/msal-react --legacy-peer-deps
```

Or add to `package.json`:
```json
{
  "dependencies": {
    "@azure/msal-browser": "^3.27.0",
    "@azure/msal-react": "^2.1.1"
  }
}
```

### Step 2: Create Auth Configuration

Create directory structure:
```
lib/
├── auth/
│   ├── index.ts
│   ├── authConfig.ts
│   ├── AuthProvider.tsx
│   └── useAuth.ts
```

#### `lib/auth/authConfig.ts`

```typescript
/**
 * Azure AD MSAL Configuration
 *
 * Environment variables required:
 * - NEXT_PUBLIC_AZURE_AD_CLIENT_ID: Your Azure AD application (client) ID
 * - NEXT_PUBLIC_AZURE_AD_TENANT_ID: Your Azure AD tenant ID
 * - NEXT_PUBLIC_AZURE_AD_REDIRECT_URI: The redirect URI (e.g., http://localhost:3000)
 */

import { Configuration, LogLevel, PopupRequest } from "@azure/msal-browser";

// Azure AD configuration from environment variables
const clientId = process.env.NEXT_PUBLIC_AZURE_AD_CLIENT_ID || "";
const tenantId = process.env.NEXT_PUBLIC_AZURE_AD_TENANT_ID || "";
const redirectUri = process.env.NEXT_PUBLIC_AZURE_AD_REDIRECT_URI || "http://localhost:3000";

// Check if auth is configured
export const isAuthConfigured = Boolean(clientId && tenantId);

// MSAL configuration
export const msalConfig: Configuration = {
  auth: {
    clientId: clientId,
    authority: `https://login.microsoftonline.com/${tenantId}`,
    redirectUri: redirectUri,
    postLogoutRedirectUri: redirectUri,
    navigateToLoginRequestUrl: true,
  },
  cache: {
    cacheLocation: "sessionStorage", // Use sessionStorage for better security
    storeAuthStateInCookie: false,
  },
  system: {
    loggerOptions: {
      loggerCallback: (level, message, containsPii) => {
        if (containsPii) {
          return;
        }
        switch (level) {
          case LogLevel.Error:
            console.error(message);
            return;
          case LogLevel.Warning:
            console.warn(message);
            return;
          case LogLevel.Info:
            // console.info(message);
            return;
          case LogLevel.Verbose:
            // console.debug(message);
            return;
          default:
            return;
        }
      },
      logLevel: LogLevel.Warning,
    },
  },
};

// Scopes for API access - modify based on your API permissions
export const loginRequest: PopupRequest = {
  scopes: [`api://${clientId}/access_as_user`],
};

// Scopes for Microsoft Graph (optional - for user profile)
export const graphScopes = {
  scopes: ["User.Read"],
};

// API scope for your backend
export const apiScopes = {
  scopes: [`api://${clientId}/access_as_user`],
};
```

#### `lib/auth/AuthProvider.tsx`

```typescript
"use client";

import { MsalProvider } from "@azure/msal-react";
import { PublicClientApplication, EventType, EventMessage, AuthenticationResult } from "@azure/msal-browser";
import { msalConfig, isAuthConfigured } from "./authConfig";
import { ReactNode, useEffect, useState } from "react";

// Create MSAL instance only if configured
let msalInstance: PublicClientApplication | null = null;

if (isAuthConfigured && typeof window !== "undefined") {
  msalInstance = new PublicClientApplication(msalConfig);
}

interface AuthProviderProps {
  children: ReactNode;
}

export function AuthProvider({ children }: AuthProviderProps) {
  const [isInitialized, setIsInitialized] = useState(false);

  useEffect(() => {
    const initializeMsal = async () => {
      if (!msalInstance) {
        setIsInitialized(true);
        return;
      }

      try {
        // Initialize MSAL
        await msalInstance.initialize();

        // Handle redirect promise
        const response = await msalInstance.handleRedirectPromise();
        if (response) {
          console.log("Login redirect completed:", response.account?.username);
        }

        // Set active account if not set
        const accounts = msalInstance.getAllAccounts();
        if (accounts.length > 0 && !msalInstance.getActiveAccount()) {
          msalInstance.setActiveAccount(accounts[0]);
        }

        // Listen for login events
        msalInstance.addEventCallback((event: EventMessage) => {
          if (event.eventType === EventType.LOGIN_SUCCESS && event.payload) {
            const payload = event.payload as AuthenticationResult;
            msalInstance?.setActiveAccount(payload.account);
          }
        });

        setIsInitialized(true);
      } catch (error) {
        console.error("MSAL initialization error:", error);
        setIsInitialized(true);
      }
    };

    initializeMsal();
  }, []);

  // Show loading while initializing
  if (!isInitialized) {
    return (
      <div className="flex items-center justify-center h-screen bg-background">
        <div className="text-center">
          <div className="animate-spin rounded-full h-12 w-12 border-t-2 border-b-2 border-primary mx-auto"></div>
          <p className="mt-4 text-muted-foreground">Initializing...</p>
        </div>
      </div>
    );
  }

  // If auth is not configured, render children without MSAL wrapper
  if (!msalInstance) {
    return <>{children}</>;
  }

  return <MsalProvider instance={msalInstance}>{children}</MsalProvider>;
}

export { msalInstance };
```

#### `lib/auth/useAuth.ts`

```typescript
"use client";

import { useMsal, useIsAuthenticated, useAccount } from "@azure/msal-react";
import { InteractionStatus } from "@azure/msal-browser";
import { useCallback, useEffect, useState } from "react";
import { loginRequest, apiScopes, isAuthConfigured } from "./authConfig";
import { msalInstance } from "./AuthProvider";

export interface AuthUser {
  id: string;
  email: string;
  name: string;
  username: string;
}

export function useAuth() {
  const { instance, accounts, inProgress } = useMsal();
  const isAuthenticated = useIsAuthenticated();
  const account = useAccount(accounts[0] || null);
  const [accessToken, setAccessToken] = useState<string | null>(null);

  // Get user info
  const user: AuthUser | null = account
    ? {
        id: account.localAccountId || account.homeAccountId || "",
        email: account.username || "",
        name: account.name || "",
        username: account.username || "",
      }
    : null;

  // Acquire access token silently
  const getAccessToken = useCallback(async (): Promise<string | null> => {
    if (!isAuthConfigured || !account) {
      return null;
    }

    try {
      const response = await instance.acquireTokenSilent({
        ...apiScopes,
        account: account,
      });
      setAccessToken(response.accessToken);
      return response.accessToken;
    } catch (error) {
      console.error("Silent token acquisition failed:", error);

      // Try interactive token acquisition
      try {
        const response = await instance.acquireTokenPopup(apiScopes);
        setAccessToken(response.accessToken);
        return response.accessToken;
      } catch (popupError) {
        console.error("Interactive token acquisition failed:", popupError);
        return null;
      }
    }
  }, [instance, account]);

  // Refresh token periodically
  useEffect(() => {
    if (isAuthenticated && account) {
      getAccessToken();

      // Refresh token every 5 minutes
      const interval = setInterval(() => {
        getAccessToken();
      }, 5 * 60 * 1000);

      return () => clearInterval(interval);
    }
  }, [isAuthenticated, account, getAccessToken]);

  // Login function
  const login = useCallback(async () => {
    if (!isAuthConfigured) {
      console.warn("Azure AD authentication is not configured");
      return;
    }

    try {
      await instance.loginPopup(loginRequest);
    } catch (error) {
      console.error("Login failed:", error);
      throw error;
    }
  }, [instance]);

  // Logout function
  const logout = useCallback(async () => {
    if (!isAuthConfigured) {
      return;
    }

    try {
      await instance.logoutPopup({
        postLogoutRedirectUri: window.location.origin,
      });
    } catch (error) {
      console.error("Logout failed:", error);
      throw error;
    }
  }, [instance]);

  return {
    isAuthenticated: isAuthConfigured ? isAuthenticated : true, // Allow access if auth not configured
    isLoading: inProgress !== InteractionStatus.None,
    user,
    accessToken,
    login,
    logout,
    getAccessToken,
    isAuthConfigured,
  };
}

// Helper function to get token outside of React components
export async function getAccessTokenSilent(): Promise<string | null> {
  if (!isAuthConfigured || !msalInstance) {
    return null;
  }

  const account = msalInstance.getActiveAccount();
  if (!account) {
    return null;
  }

  try {
    const response = await msalInstance.acquireTokenSilent({
      ...apiScopes,
      account: account,
    });
    return response.accessToken;
  } catch (error) {
    console.error("Silent token acquisition failed:", error);
    return null;
  }
}
```

#### `lib/auth/index.ts`

```typescript
export { AuthProvider } from "./AuthProvider";
export { useAuth, getAccessTokenSilent } from "./useAuth";
export { msalConfig, loginRequest, isAuthConfigured } from "./authConfig";
```

### Step 3: Create Auth Components

Create directory structure:
```
components/
├── auth/
│   ├── index.ts
│   ├── LoginPage.tsx
│   ├── ProtectedRoute.tsx
│   └── UserMenu.tsx
```

#### `components/auth/LoginPage.tsx`

```typescript
"use client";

import { useAuth } from "@/lib/auth";

export function LoginPage() {
  const { login, isLoading, isAuthConfigured } = useAuth();

  const handleLogin = async () => {
    try {
      await login();
    } catch (error) {
      console.error("Login error:", error);
    }
  };

  if (!isAuthConfigured) {
    return (
      <div className="flex items-center justify-center min-h-screen bg-gradient-to-br from-slate-50 to-slate-100 dark:from-slate-900 dark:to-slate-800">
        <div className="text-center p-8 bg-white dark:bg-slate-800 rounded-2xl shadow-xl max-w-md">
          <h2 className="text-xl font-semibold text-slate-800 dark:text-slate-100 mb-2">
            Authentication Not Configured
          </h2>
          <p className="text-slate-600 dark:text-slate-400 mb-4">
            Azure AD authentication is not configured. Please set the environment variables.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex items-center justify-center min-h-screen bg-gradient-to-br from-slate-50 to-slate-100 dark:from-slate-900 dark:to-slate-800">
      <div className="text-center p-8 bg-white dark:bg-slate-800 rounded-2xl shadow-xl max-w-md w-full mx-4">
        {/* Logo */}
        <div className="w-20 h-20 mx-auto mb-6 bg-gradient-to-br from-indigo-500 to-purple-600 rounded-2xl flex items-center justify-center shadow-lg">
          <svg xmlns="http://www.w3.org/2000/svg" width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="text-white">
            <path d="M12 8V4H8" />
            <rect width="16" height="12" x="4" y="8" rx="2" />
          </svg>
        </div>

        {/* Title */}
        <h1 className="text-2xl font-bold text-slate-800 dark:text-slate-100 mb-2">
          Your App Name
        </h1>
        <p className="text-slate-600 dark:text-slate-400 mb-8">
          Sign in to continue
        </p>

        {/* Login Button */}
        <button
          onClick={handleLogin}
          disabled={isLoading}
          className="w-full flex items-center justify-center gap-3 px-6 py-3 bg-[#0078d4] hover:bg-[#106ebe] text-white rounded-lg font-medium transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {isLoading ? (
            <>
              <div className="animate-spin rounded-full h-5 w-5 border-t-2 border-b-2 border-white"></div>
              <span>Signing in...</span>
            </>
          ) : (
            <>
              {/* Microsoft Logo */}
              <svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 23 23">
                <path fill="#f35325" d="M1 1h10v10H1z" />
                <path fill="#81bc06" d="M12 1h10v10H12z" />
                <path fill="#05a6f0" d="M1 12h10v10H1z" />
                <path fill="#ffba08" d="M12 12h10v10H12z" />
              </svg>
              <span>Sign in with Microsoft</span>
            </>
          )}
        </button>

        <p className="mt-8 text-xs text-slate-500">
          Secure login powered by Azure Active Directory
        </p>
      </div>
    </div>
  );
}
```

#### `components/auth/ProtectedRoute.tsx`

```typescript
"use client";

import { ReactNode } from "react";
import { useAuth, isAuthConfigured } from "@/lib/auth";
import { LoginPage } from "./LoginPage";

interface ProtectedRouteProps {
  children: ReactNode;
}

export function ProtectedRoute({ children }: ProtectedRouteProps) {
  const { isAuthenticated, isLoading } = useAuth();

  // If auth is not configured, allow access
  if (!isAuthConfigured) {
    return <>{children}</>;
  }

  // Show loading state while checking authentication
  if (isLoading) {
    return (
      <div className="flex items-center justify-center h-screen bg-background">
        <div className="text-center">
          <div className="animate-spin rounded-full h-12 w-12 border-t-2 border-b-2 border-primary mx-auto"></div>
          <p className="mt-4 text-muted-foreground">Checking authentication...</p>
        </div>
      </div>
    );
  }

  // If not authenticated, show login page
  if (!isAuthenticated) {
    return <LoginPage />;
  }

  // User is authenticated, render children
  return <>{children}</>;
}
```

#### `components/auth/UserMenu.tsx`

```typescript
"use client";

import { useAuth } from "@/lib/auth";

export function UserMenu() {
  const { user, logout, isAuthConfigured } = useAuth();

  if (!isAuthConfigured || !user) {
    return null;
  }

  const initials = user.name
    ? user.name.split(" ").map((n) => n[0]).join("").toUpperCase().slice(0, 2)
    : user.email?.charAt(0).toUpperCase() || "U";

  return (
    <div className="flex items-center gap-2 p-2">
      <div className="w-8 h-8 rounded-full bg-gradient-to-br from-indigo-500 to-purple-600 flex items-center justify-center text-white text-sm font-medium">
        {initials}
      </div>
      <div className="flex-1 min-w-0">
        <p className="text-sm font-medium truncate">{user.name}</p>
        <p className="text-xs text-muted-foreground truncate">{user.email}</p>
      </div>
      <button
        onClick={logout}
        className="text-sm text-red-600 hover:text-red-700"
      >
        Sign out
      </button>
    </div>
  );
}
```

#### `components/auth/index.ts`

```typescript
export { LoginPage } from "./LoginPage";
export { ProtectedRoute } from "./ProtectedRoute";
export { UserMenu } from "./UserMenu";
```

### Step 4: Update Layout

Update `app/layout.tsx`:

```typescript
import type { Metadata } from "next";
import { Inter } from "next/font/google";
import "./globals.css";
import { AuthProvider } from "@/lib/auth";
import { ProtectedRoute } from "@/components/auth";

const inter = Inter({ subsets: ["latin"] });

export const metadata: Metadata = {
  title: "Your App",
  description: "Your app description",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className={inter.className}>
        <AuthProvider>
          <ProtectedRoute>{children}</ProtectedRoute>
        </AuthProvider>
      </body>
    </html>
  );
}
```

### Step 5: Update API Client

Update your API client to include auth headers:

```typescript
import { getAccessTokenSilent, isAuthConfigured } from "./auth";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api";

// Helper to get auth headers
async function getAuthHeaders(): Promise<HeadersInit> {
  const headers: HeadersInit = {
    "Content-Type": "application/json",
  };

  if (isAuthConfigured) {
    const token = await getAccessTokenSilent();
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }
  }

  return headers;
}

export const api = {
  async get(endpoint: string) {
    const headers = await getAuthHeaders();
    const response = await fetch(`${API_BASE_URL}${endpoint}`, { headers });

    if (!response.ok) {
      if (response.status === 401) {
        throw new Error("Authentication required. Please sign in again.");
      }
      throw new Error(`API error: ${response.statusText}`);
    }

    return response.json();
  },

  async post(endpoint: string, data: any) {
    const headers = await getAuthHeaders();
    const response = await fetch(`${API_BASE_URL}${endpoint}`, {
      method: "POST",
      headers,
      body: JSON.stringify(data),
    });

    if (!response.ok) {
      if (response.status === 401) {
        throw new Error("Authentication required. Please sign in again.");
      }
      throw new Error(`API error: ${response.statusText}`);
    }

    return response.json();
  },

  // WebSocket with authentication
  async connectWebSocket(endpoint: string): Promise<WebSocket> {
    let url = `${API_BASE_URL.replace('http', 'ws')}${endpoint}`;

    if (isAuthConfigured) {
      const token = await getAccessTokenSilent();
      if (token) {
        url += `?token=${encodeURIComponent(token)}`;
      }
    }

    return new WebSocket(url);
  },
};
```

---

## Environment Variables

### Backend (`.env`)

```env
# Azure AD Authentication
AZURE_AD_TENANT_ID=your-tenant-id
AZURE_AD_CLIENT_ID=your-client-id
AZURE_AD_AUDIENCE=api://your-client-id

# Set to "true" to disable auth for local development
AUTH_DISABLED=false
```

### Frontend (`.env.local`)

```env
# API URL
NEXT_PUBLIC_API_URL=http://localhost:8000/api

# Azure AD Authentication
NEXT_PUBLIC_AZURE_AD_TENANT_ID=your-tenant-id
NEXT_PUBLIC_AZURE_AD_CLIENT_ID=your-client-id
NEXT_PUBLIC_AZURE_AD_REDIRECT_URI=http://localhost:3000
```

---

## File Structure

```
project/
├── backend/
│   ├── auth/
│   │   ├── __init__.py
│   │   └── azure_auth.py          # JWT validation, User class, dependencies
│   ├── api/
│   │   └── routes.py              # Protected routes with Depends(get_current_user)
│   └── main.py
├── frontend/
│   ├── lib/
│   │   └── auth/
│   │       ├── index.ts           # Exports
│   │       ├── authConfig.ts      # MSAL configuration
│   │       ├── AuthProvider.tsx   # MSAL provider wrapper
│   │       └── useAuth.ts         # Auth hook & getAccessTokenSilent
│   ├── components/
│   │   └── auth/
│   │       ├── index.ts           # Exports
│   │       ├── LoginPage.tsx      # Login UI
│   │       ├── ProtectedRoute.tsx # Route guard
│   │       └── UserMenu.tsx       # User info & logout
│   ├── app/
│   │   └── layout.tsx             # Wrapped with AuthProvider & ProtectedRoute
│   └── .env.local
├── .env
├── requirements.txt               # Include PyJWT[crypto]
└── AUTH.md                        # This file
```

---

## Testing

### Test Authentication Disabled (Development)

1. Set `AUTH_DISABLED=true` in backend `.env`
2. Remove Azure AD variables from frontend `.env.local`
3. App should work without login

### Test Authentication Enabled

1. Set all environment variables
2. Start backend: `python -m uvicorn backend.main:app --reload`
3. Start frontend: `npm run dev`
4. Navigate to http://localhost:3000
5. Click "Sign in with Microsoft"
6. Authenticate with your Azure AD account
7. Verify you can access protected routes

### Test API Protection

```bash
# Without token - should fail
curl http://localhost:8000/api/me
# Response: 401 Unauthorized

# With valid token - should succeed
curl -H "Authorization: Bearer <your-token>" http://localhost:8000/api/me
# Response: {"id": "...", "email": "...", "name": "..."}
```

---

## Troubleshooting

### "AADSTS50011: Reply URL mismatch"
- Ensure redirect URI in Azure Portal matches exactly (including trailing slashes)
- Check you're using SPA platform type, not Web

### "AADSTS65001: Consent required"
- Go to Azure Portal → App registrations → API permissions
- Click "Grant admin consent"

### Token validation fails
- Verify `AZURE_AD_TENANT_ID` matches in frontend and backend
- Verify `AZURE_AD_CLIENT_ID` matches in frontend and backend
- Check the API scope is correctly configured (`api://{client-id}/access_as_user`)

### CORS errors
- Ensure your FastAPI app has CORS middleware configured
- Add your frontend URL to allowed origins

### Popup blocked
- MSAL uses popup for login by default
- Ensure popups are allowed for your domain
- Alternative: Use redirect flow instead of popup

---

## Quick Reference Commands

```bash
# Get tenant ID
az account show --query tenantId -o tsv

# List app registrations
az ad app list --display-name "Your App" --query "[].{appId:appId, displayName:displayName}" -o table

# View app configuration
az ad app show --id "your-client-id" --query "{appId:appId, identifierUris:identifierUris, spa:spa.redirectUris, scopes:api.oauth2PermissionScopes[].value}" -o json

# Delete app registration (if needed)
az ad app delete --id "your-client-id"
```

---

## Summary

This implementation provides:

1. **Secure token validation** - JWT tokens are validated against Azure AD's public keys
2. **Automatic token refresh** - Tokens are refreshed before expiration
3. **Development mode** - `AUTH_DISABLED=true` bypasses auth for local development
4. **WebSocket support** - Token passed via query parameter for WebSocket connections
5. **User context** - User info available in both frontend (`useAuth()`) and backend (`Depends(get_current_user)`)
6. **Graceful fallback** - App works without auth if not configured

For questions or issues, refer to:
- [MSAL.js Documentation](https://github.com/AzureAD/microsoft-authentication-library-for-js)
- [Azure AD Documentation](https://docs.microsoft.com/en-us/azure/active-directory/)
- [FastAPI Security](https://fastapi.tiangolo.com/tutorial/security/)
