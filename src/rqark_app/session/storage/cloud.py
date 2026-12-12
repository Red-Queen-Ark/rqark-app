import asyncio
from collections.abc import Sequence

from rqark_core.types.tool import PlanItem

from rqark_app.cloud.client import DataCloudError, RQArkDataCloudClient
from rqark_app.types.session import Session, message_from_dict, parse_dt

from .base import SessionStorage

#: Sessions whose messages are fetched at the same time on :meth:`CloudStorage.load`.
LOAD_CONCURRENCY = 8


class CloudStorage(SessionStorage):
    def __init__(self, client: RQArkDataCloudClient, source: str = '', list_source: str | None = None):
        self.client = client
        self.source = source
        self.list_source = list_source

    async def create(self, session: Session) -> None:
        await self.client.create_session(self._metadata(session), source=self._source())

    async def save(self, session: Session) -> None:
        payload = self._payload(session)
        try:
            await self.client.update_session(session.uuid, payload, source=self._source())
            return
        except DataCloudError as error:
            if error.status_code != 404:
                raise
        await self.client.create_session(self._metadata(session), source=self._source())
        await self.client.update_session(session.uuid, payload, source=self._source())

    async def load(self, ids: Sequence[str] | None = None) -> list[Session]:
        wanted = None if ids is None else set(ids)
        if wanted is not None and not wanted:
            return []
        infos = await self.client.list_sessions(source=self.list_source)
        if wanted is not None:
            infos = [info for info in infos if info.get('id') in wanted]
        if not infos:
            return []
        gate = asyncio.Semaphore(LOAD_CONCURRENCY)

        async def restore(info: dict) -> Session:
            async with gate:
                return await self._restore(info)

        return list(await asyncio.gather(*(restore(info) for info in infos)))

    async def delete(self, session_id: str) -> bool:
        try:
            await self.client.delete_session(session_id)
        except DataCloudError as error:
            if error.status_code == 404:
                return False
            raise
        return True

    def _source(self) -> str | None:
        return self.source or None

    def _payload(self, session: Session) -> dict:
        payload = session.to_dict()
        payload.pop('created_at', None)
        payload.pop('updated_at', None)
        if not payload.get('agent_id'):
            payload.pop('agent_id', None)
        if not payload.get('provider_name'):
            payload.pop('provider_name', None)
        return payload

    def _metadata(self, session: Session) -> dict:
        payload = self._payload(session)
        payload.pop('history', None)
        return payload

    async def _restore(self, info: dict) -> Session:
        messages = await self.client.list_session_messages(info['id'])
        return Session(
            uuid=info['id'],
            created_at=parse_dt(info['created_at']),
            updated_at=parse_dt(info['updated_at']),
            title=info.get('title') or '',
            agent_id=info.get('agent_id') or '',
            provider_name=info.get('provider_name') or '',
            plan_items=[PlanItem(**item) for item in info.get('plan_items') or []],
            history=[message_from_dict(message['data']) for message in messages],
        )
