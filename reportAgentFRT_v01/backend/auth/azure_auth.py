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
    # COMMENTO: Restituisce jwk client.
    global _jwk_client
    if _jwk_client is None and AZURE_AD_TENANT_ID:
        _jwk_client = PyJWKClient(AZURE_AD_JWKS_URI)
    return _jwk_client


class User:
    """Represents an authenticated user from Azure AD."""

    def __init__(self, claims: dict):
        # COMMENTO: Inizializza l'istanza.
        self.claims = claims
        self.id = claims.get("oid", claims.get("sub", ""))
        self.email = claims.get("preferred_username", claims.get("email", ""))
        self.name = claims.get("name", "")
        self.roles = claims.get("roles", [])

    def __repr__(self):
        # COMMENTO: Gestisce repr.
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
    # COMMENTO: Verifica token.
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
    # COMMENTO: Restituisce current user.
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
    # COMMENTO: Restituisce optional user.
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
