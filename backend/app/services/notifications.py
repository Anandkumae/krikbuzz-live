import json
import logging
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from sqlalchemy import delete, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.push_subscription import PushSubscription
from app.schemas.bonus import validate_push_endpoint_url
from app.schemas.realtime import RealtimeBallEvent

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class WicketNotificationPayload:
    match_id: str
    seq: int
    innings: int
    over: int
    ball: int
    title: str
    body: str


class PushTransport(Protocol):
    async def send(
        self,
        *,
        endpoint: str,
        p256dh: str,
        auth: str,
        payload: dict[str, object],
    ) -> bool: ...


class LoggingNoOpPushTransport:
    """Safe default transport when VAPID/pywebpush credentials are not configured."""

    async def send(
        self,
        *,
        endpoint: str,
        p256dh: str,
        auth: str,
        payload: dict[str, object],
    ) -> bool:
        try:
            safe_endpoint = validate_push_endpoint_url(endpoint)
        except ValueError:
            logger.warning("Blocked unsafe push endpoint URL")
            return False

        if not settings.vapid_private_key or not settings.vapid_public_key:
            logger.debug(
                "Web Push VAPID keys not configured; skipped external push to %s for seq=%s",
                safe_endpoint[:60],
                payload.get("seq"),
            )
            return False
        try:
            from pywebpush import WebPushException, webpush  # type: ignore[import-not-found]
        except ImportError:
            logger.warning(
                "pywebpush is not installed; install it to deliver live Web Push notifications."
            )
            return False

        try:
            webpush(
                subscription_info={
                    "endpoint": safe_endpoint,
                    "keys": {"p256dh": p256dh, "auth": auth},
                },
                data=json.dumps(payload),
                vapid_private_key=settings.vapid_private_key.get_secret_value(),
                vapid_claims={"sub": settings.vapid_subject},
                ttl=30,
            )
            return True
        except WebPushException:
            logger.warning("Web Push delivery failed for endpoint %s", safe_endpoint[:60])
            return False
        except Exception:
            logger.exception("Unexpected Web Push error for endpoint %s", safe_endpoint[:60])
            return False


async def upsert_push_subscription(
    session: AsyncSession,
    *,
    match_id: UUID,
    user_id: UUID | None,
    endpoint: str,
    p256dh: str,
    auth: str,
) -> PushSubscription:
    stmt = (
        insert(PushSubscription)
        .values(
            match_id=match_id,
            user_id=user_id,
            endpoint=endpoint,
            p256dh=p256dh,
            auth=auth,
            last_notified_seq=0,
        )
        .on_conflict_do_update(
            index_elements=[PushSubscription.match_id, PushSubscription.endpoint],
            set_={
                "p256dh": p256dh,
                "auth": auth,
                "user_id": user_id,
            },
        )
        .returning(PushSubscription)
    )
    return (await session.scalars(stmt)).one()


async def delete_push_subscription(
    session: AsyncSession,
    *,
    match_id: UUID,
    endpoint: str,
) -> bool:
    result = await session.execute(
        delete(PushSubscription).where(
            PushSubscription.match_id == match_id,
            PushSubscription.endpoint == endpoint,
        )
    )
    return bool(result.rowcount)


class WicketNotificationService:
    """Dispatches deduplicated wicket push notifications without blocking scoring."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        transport: PushTransport | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.transport: PushTransport = transport or LoggingNoOpPushTransport()

    async def notify_wicket(
        self,
        *,
        match_uuid: UUID,
        event: RealtimeBallEvent,
    ) -> dict[str, int]:
        if not event.wicket:
            return {"claimed": 0, "sent": 0, "failed": 0}

        # Atomic claim guarantees strictly one notification per (subscription, seq)
        # even across concurrent API instances or repeated Pub/Sub deliveries.
        async with self.session_factory() as session:
            async with session.begin():
                rows = (
                    await session.execute(
                        update(PushSubscription)
                        .where(
                            PushSubscription.match_id == match_uuid,
                            PushSubscription.last_notified_seq < event.seq,
                        )
                        .values(last_notified_seq=event.seq)
                        .returning(
                            PushSubscription.id,
                            PushSubscription.endpoint,
                            PushSubscription.p256dh,
                            PushSubscription.auth,
                        )
                    )
                ).all()

        if not rows:
            return {"claimed": 0, "sent": 0, "failed": 0}

        payload: dict[str, object] = {
            "type": "wicket",
            "matchId": event.match_id,
            "seq": event.seq,
            "innings": event.innings,
            "over": event.over,
            "ball": event.ball,
            "title": f"WICKET! ({event.match_id})",
            "body": f"Wicket fell at {event.over - 1}.{event.ball} (Innings {event.innings})!",
        }

        sent = 0
        failed = 0
        for sub_id, endpoint, p256dh, auth in rows:
            try:
                ok = await self.transport.send(
                    endpoint=endpoint,
                    p256dh=p256dh,
                    auth=auth,
                    payload=payload,
                )
                if ok:
                    sent += 1
                else:
                    failed += 1
            except Exception:
                failed += 1
                logger.warning(
                    "Wicket push delivery failed for subscription %s (seq=%s)",
                    sub_id,
                    event.seq,
                )

        return {"claimed": len(rows), "sent": sent, "failed": failed}
