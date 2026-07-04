"""Apple Sign-In JWT verification using Apple's public JWKS."""
import httpx
from jose import jwt
from app.config import get_settings

settings = get_settings()
_APPLE_JWKS_URL = "https://appleid.apple.com/auth/keys"
_APPLE_ISSUER = "https://appleid.apple.com"


async def verify_apple_token(identity_token: str) -> dict:
    async with httpx.AsyncClient() as client:
        resp = await client.get(_APPLE_JWKS_URL, timeout=5.0)
        resp.raise_for_status()
        jwks = resp.json()

    unverified = jwt.get_unverified_header(identity_token)
    kid = unverified.get("kid")

    key = next((k for k in jwks["keys"] if k.get("kid") == kid), None)
    if not key:
        raise ValueError("Apple public key not found for kid")

    claims = jwt.decode(
        identity_token,
        key,
        algorithms=["RS256"],
        audience=settings.apple_bundle_id,
        issuer=_APPLE_ISSUER,
    )
    return claims
