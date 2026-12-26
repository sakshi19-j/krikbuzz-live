import asyncio
import logging
from collections import defaultdict

from fastapi import WebSocket, WebSocketDisconnect
from sqlalchemy.exc import SQLAlchemyError

from app.database import DatabaseConfigurationError
from app.live_match import MatchNotFound, load_replay, poll_match
from app.schemas import BallResponse, ChatResponse

logger = logging.getLogger(__name__)


class LiveMatchManager:
    def __init__(self) -> None:
        self._clients: dict[str, set[WebSocket]] = defaultdict(set)
        self._ball_cursors: dict[str, int] = {}
        self._chat_cursors: dict[str, int] = {}
        self._lock = asyncio.Lock()
        self._poll_task: asyncio.Task[None] | None = None

    async def connect(self, websocket: WebSocket, match_id: str, since: int) -> bool:
        await websocket.accept()
        async with self._lock:
            try:
                replay = await asyncio.to_thread(load_replay, match_id, since)
            except MatchNotFound:
                await websocket.close(code=1008, reason="Match not found.")
                return False
            except (DatabaseConfigurationError, SQLAlchemyError) as exc:
                logger.error(
                    "WebSocket replay failed after database error (%s).",
                    type(exc).__name__,
                )
                await websocket.close(
                    code=1011, reason="Live feed temporarily unavailable."
                )
                return False

            if replay.replay_expired or since > replay.latest_seq:
                await websocket.send_json(
                    {"type": "reset", "earliestSeq": replay.earliest_seq}
                )
            for ball in replay.balls:
                await websocket.send_json(
                    BallResponse.model_validate(ball).model_dump(mode="json")
                )

            self._clients[match_id].add(websocket)
            self._ball_cursors[match_id] = max(
                self._ball_cursors.get(match_id, 0), replay.latest_seq
            )
            self._chat_cursors[match_id] = max(
                self._chat_cursors.get(match_id, 0), replay.latest_chat_seq
            )
            if self._poll_task is None or self._poll_task.done():
                self._poll_task = asyncio.create_task(self._poll())
        return True

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            for match_id, clients in tuple(self._clients.items()):
                clients.discard(websocket)
                if not clients:
                    self._clients.pop(match_id, None)
                    self._ball_cursors.pop(match_id, None)
                    self._chat_cursors.pop(match_id, None)

    async def _broadcast(self, match_id: str, message: dict[str, object]) -> None:
        clients = tuple(self._clients.get(match_id, ()))

        async def send(client: WebSocket) -> WebSocket | None:
            try:
                await client.send_json(message)
            except (OSError, RuntimeError, WebSocketDisconnect):
                return client
            return None

        disconnected = await asyncio.gather(*(send(client) for client in clients))
        for client in disconnected:
            if client is not None:
                self._clients[match_id].discard(client)

    async def _poll(self) -> None:
        try:
            while True:
                async with self._lock:
                    match_ids = tuple(self._clients)
                    if not match_ids:
                        self._poll_task = None
                        return

                    for match_id in match_ids:
                        try:
                            batch = await asyncio.to_thread(
                                poll_match,
                                match_id,
                                self._ball_cursors.get(match_id, 0),
                                self._chat_cursors.get(match_id, 0),
                            )
                        except MatchNotFound:
                            await self._close_match(match_id, 1008, "Match not found.")
                            continue

                        if batch.replay_expired:
                            await self._broadcast(
                                match_id,
                                {"type": "reset", "earliestSeq": batch.earliest_seq},
                            )
                        for ball in batch.balls:
                            await self._broadcast(
                                match_id,
                                BallResponse.model_validate(ball).model_dump(mode="json"),
                            )
                        for chat in batch.chats:
                            await self._broadcast(
                                match_id,
                                ChatResponse(
                                    seq=chat.seq,
                                    user_id=chat.user_id,
                                    name=chat.name,
                                    text=chat.text,
                                ).model_dump(mode="json"),
                            )

                        self._ball_cursors[match_id] = batch.latest_seq
                        self._chat_cursors[match_id] = batch.latest_chat_seq
                        if not self._clients.get(match_id):
                            self._clients.pop(match_id, None)
                            self._ball_cursors.pop(match_id, None)
                            self._chat_cursors.pop(match_id, None)
                await asyncio.sleep(0.3)
        except (DatabaseConfigurationError, SQLAlchemyError) as exc:
            logger.error(
                "WebSocket polling stopped after database error (%s).",
                type(exc).__name__,
            )
            await self._close_all(1011, "Live feed temporarily unavailable.")

    async def _close_match(self, match_id: str, code: int, reason: str) -> None:
        clients = tuple(self._clients.pop(match_id, ()))
        self._ball_cursors.pop(match_id, None)
        self._chat_cursors.pop(match_id, None)
        for client in clients:
            try:
                await client.close(code=code, reason=reason)
            except (OSError, RuntimeError, WebSocketDisconnect):
                pass

    async def _close_all(self, code: int, reason: str) -> None:
        async with self._lock:
            for match_id in tuple(self._clients):
                await self._close_match(match_id, code, reason)
            self._poll_task = None


live_match_manager = LiveMatchManager()
