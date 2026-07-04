"""
Notifications router — device token registration and test push.

POST /notifications/register   → save APNs token for current user
DELETE /notifications/register → remove token (opt-out)
POST /notifications/test       → send a test push to current user's device
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.db.database import get_db
from app.db.models import User
from app.notifications.apns import apns_client, PushPayload

router = APIRouter(prefix="/notifications", tags=["notifications"])


class RegisterTokenRequest(BaseModel):
    device_token: str
    notifications_enabled: bool = True


@router.post("/register")
async def register_device_token(
    req: RegisterTokenRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    current_user.push_token = req.device_token
    current_user.notifications_enabled = req.notifications_enabled
    db.add(current_user)
    await db.commit()
    return {"ok": True, "notifications_enabled": req.notifications_enabled}


@router.delete("/register")
async def unregister_device(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    current_user.push_token = None
    current_user.notifications_enabled = False
    db.add(current_user)
    await db.commit()
    return {"ok": True}


@router.post("/test")
async def send_test_push(current_user: User = Depends(get_current_user)):
    if not current_user.push_token:
        raise HTTPException(status_code=400, detail="No device token registered for this user")
    if not apns_client.enabled:
        raise HTTPException(status_code=503, detail="APNs not configured on this server")
    ok = await apns_client.send(
        current_user.push_token,
        PushPayload(
            title="IntelliTrade NEXUS",
            body="Push notifications are working!",
            data={"type": "test"},
        ),
    )
    if not ok:
        raise HTTPException(status_code=502, detail="APNs delivery failed")
    return {"ok": True}
