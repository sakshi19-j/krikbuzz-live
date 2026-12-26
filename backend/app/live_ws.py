import asyncio
import logging
import time
from collections import defaultdict

from fastapi import WebSocket, WebSocketDisconnect
from sqlalchemy.exc import SQLAlchemyError

from app.ai import AIConfigurationError, AIProviderUnavailable, AIResponseError
from app.database import DatabaseConfigurationError
from app.live_match import (
    COMMENTARY_BATCH_SIZE,
    MatchNotFound,
    generate_pending_commentary,
    load_replay,
    poll_match,
)
from app.schemas import BallResponse, ChatResponse

logger = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS = 0.3
POLL_RETRY_INITIAL_SECONDS = 0.5
POLL_RETRY_MAX_SECONDS = 5.0


def _database_error_type(error: SQLAlchemyError) -> str:
    cause = getattr(error, "orig", None) or error.__cause__
    if cause is None:
        return type(error).__name__
    return f"{type(error).__name__}/{type(cause).__name__}"


class LiveMatchManager:
    def __init__(self) -> None:
        self._clients: dict[str, set[WebSocket]] = defaultdict(set)
        self._ball_cursors: dict[str, int] = {}
        self._chat_cursors: dict[str, int] = {}
        self._commentary_cursors: dict[str, int] = {}
        self._commentary_tasks: dict[str, asyncio.Task[None]] = {}
        self._commentary_more: dict[str, bool] = {}
        self._commentary_retry_after: dict[str, float] = {}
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
            except DatabaseConfigurationError as exc:
                logger.error(
                    "WebSocket replay is unavailable because database configuration "
                    "failed (%s).",
                    type(exc).__name__,
                )
                await websocket.close(
                    code=1011, reason="Live feed is not configured."
                )
                return False
            except SQLAlchemyError as exc:
                logger.warning(
                    "WebSocket replay failed after database error (%s); "
                    "the client may reconnect and retry.",
                    _database_error_type(exc),
                )
                await websocket.close(
                    code=1013, reason="Live feed temporarily unavailable; retrying."
                )
                return False

            existing_clients = bool(self._clients.get(match_id))
            current_ball_cursor = self._ball_cursors.get(
                match_id,
                replay.latest_seq if not existing_clients else 0,
            )
            if replay.replay_expired or since > replay.latest_seq:
                await websocket.send_json(
                    {"type": "reset", "earliestSeq": replay.earliest_seq}
                )
            for ball in replay.balls:
                event = BallResponse.model_validate(ball).model_dump(mode="json")
                await websocket.send_json(event)
                if existing_clients and ball.seq > current_ball_cursor:
                    await self._broadcast(match_id, event)

            self._clients[match_id].add(websocket)
            self._ball_cursors[match_id] = max(
                current_ball_cursor, replay.latest_seq
            )
            if not existing_clients:
                self._chat_cursors[match_id] = replay.latest_chat_seq
                self._commentary_cursors[match_id] = replay.latest_commentary_seq
            else:
                self._chat_cursors.setdefault(match_id, replay.latest_chat_seq)
                self._commentary_cursors.setdefault(
                    match_id, replay.latest_commentary_seq
                )
            if replay.balls:
                self._schedule_commentary(match_id)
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
                    self._commentary_cursors.pop(match_id, None)
                    self._commentary_more.pop(match_id, None)
                    self._commentary_retry_after.pop(match_id, None)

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
        failure_count = 0
        while True:
            poll_failed = False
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
                            commentary_since=self._commentary_cursors.get(
                                match_id, 0
                            ),
                        )
                    except MatchNotFound:
                        await self._close_match(match_id, 1008, "Match not found.")
                        continue
                    except DatabaseConfigurationError as exc:
                        logger.error(
                            "WebSocket polling cannot use the database (%s).",
                            type(exc).__name__,
                        )
                        await self._close_match(
                            match_id, 1011, "Live feed is not configured."
                        )
                        continue
                    except SQLAlchemyError as exc:
                        logger.warning(
                            "WebSocket poll failed after database error (%s); "
                            "the shared poller will retry.",
                            _database_error_type(exc),
                        )
                        poll_failed = True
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
                    for commentary in batch.commentaries:
                        await self._broadcast(
                            match_id,
                            {
                                "type": "commentary",
                                "seq": commentary.seq,
                                "commentarySeq": commentary.commentary_seq,
                                "text": commentary.text,
                            },
                        )

                    self._ball_cursors[match_id] = batch.latest_seq
                    self._chat_cursors[match_id] = batch.latest_chat_seq
                    self._commentary_cursors[
                        match_id
                    ] = batch.latest_commentary_seq
                    if batch.balls or self._commentary_more.get(match_id, False):
                        self._schedule_commentary(match_id)
                    if not self._clients.get(match_id):
                        self._clients.pop(match_id, None)
                        self._ball_cursors.pop(match_id, None)
                        self._chat_cursors.pop(match_id, None)
                        self._commentary_cursors.pop(match_id, None)
                        self._commentary_more.pop(match_id, None)
                        self._commentary_retry_after.pop(match_id, None)

            if poll_failed:
                failure_count += 1
                retry_delay = min(
                    POLL_RETRY_MAX_SECONDS,
                    POLL_RETRY_INITIAL_SECONDS
                    * (2 ** min(failure_count - 1, 4)),
                )
                await asyncio.sleep(retry_delay)
            else:
                failure_count = 0
                await asyncio.sleep(POLL_INTERVAL_SECONDS)

    def _schedule_commentary(self, match_id: str) -> None:
        if time.monotonic() < self._commentary_retry_after.get(match_id, 0):
            return
        task = self._commentary_tasks.get(match_id)
        if task is None or task.done():
            self._commentary_more[match_id] = False
            self._commentary_tasks[match_id] = asyncio.create_task(
                self._generate_commentary(match_id)
            )

    async def _generate_commentary(self, match_id: str) -> None:
        generated = 0
        retry_seconds = 0
        try:
            generated = await asyncio.to_thread(generate_pending_commentary, match_id)
        except (
            DatabaseConfigurationError,
            SQLAlchemyError,
        ) as exc:
            retry_seconds = 5
            logger.error(
                "AI commentary persistence failed (%s).",
                type(exc).__name__,
            )
        except AIConfigurationError as exc:
            retry_seconds = 30
            logger.warning(
                "AI commentary is not configured (%s).",
                type(exc).__name__,
            )
        except (AIProviderUnavailable, AIResponseError) as exc:
            retry_seconds = 15
            logger.warning(
                "AI commentary generation failed (%s): %s",
                type(exc).__name__,
                str(exc),
            )
        except MatchNotFound:
            logger.warning("AI commentary skipped because the match no longer exists.")
        finally:
            current = asyncio.current_task()
            if self._commentary_tasks.get(match_id) is current:
                self._commentary_tasks.pop(match_id, None)
                if match_id in self._clients:
                    self._commentary_more[match_id] = (
                        generated == COMMENTARY_BATCH_SIZE and retry_seconds == 0
                    )
                    if retry_seconds:
                        self._commentary_retry_after[match_id] = (
                            time.monotonic() + retry_seconds
                        )

    async def _close_match(self, match_id: str, code: int, reason: str) -> None:
        clients = tuple(self._clients.pop(match_id, ()))
        self._ball_cursors.pop(match_id, None)
        self._chat_cursors.pop(match_id, None)
        self._commentary_cursors.pop(match_id, None)
        self._commentary_more.pop(match_id, None)
        self._commentary_retry_after.pop(match_id, None)
        for client in clients:
            try:
                await client.close(code=code, reason=reason)
            except (OSError, RuntimeError, WebSocketDisconnect):
                pass

live_match_manager = LiveMatchManager()
