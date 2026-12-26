import asyncio
from datetime import datetime, timezone

from sqlalchemy.exc import OperationalError

from app.live_match import ChatEvent, CommentaryEvent, ReplayBatch
from app.live_ws import LiveMatchManager
from app.models import Ball, Match


def _ball(seq: int) -> Ball:
    return Ball(
        match_id="demo",
        seq=seq,
        loop_no=0,
        innings=1,
        over=1,
        legal_ball_number=seq,
        batter="Batter",
        bowler="Bowler",
        bat_runs=seq,
        extra_runs=0,
        extra_type="none",
        runs_completed=seq,
        wicket=False,
    )


class FakeWebSocket:
    def __init__(self, ready_after: int = 5) -> None:
        self.messages: list[dict[str, object]] = []
        self.ready = asyncio.Event()
        self.closed: tuple[int, str] | None = None
        self.ready_after = ready_after

    async def accept(self) -> None:
        return None

    async def send_json(self, message: dict[str, object]) -> None:
        self.messages.append(message)
        if len(self.messages) >= self.ready_after:
            self.ready.set()

    async def close(self, code: int, reason: str) -> None:
        self.closed = (code, reason)


def test_websocket_replay_live_delivery_and_reconnect_have_no_gap_or_duplicate(
    monkeypatch,
):
    state = {"latest": 2, "chat": 1, "commentary": 0, "published": False}
    balls = [_ball(seq) for seq in (1, 2, 3)]

    def fake_replay(match_id: str, since: int) -> ReplayBatch:
        return ReplayBatch(
            balls=[ball for ball in balls if since < ball.seq <= state["latest"]],
            chats=[],
            earliest_seq=1,
            latest_seq=state["latest"],
            latest_chat_seq=state["chat"],
            replay_expired=False,
            latest_commentary_seq=state["commentary"],
        )

    def fake_poll(
        match_id: str, since: int, chat_since: int, **kwargs: int
    ) -> ReplayBatch:
        if not state["published"]:
            state.update(latest=3, chat=2, commentary=1, published=True)
            return ReplayBatch(
                balls=[balls[2]],
                chats=[ChatEvent(seq=2, user_id="fan", name="Fan", text="Go!")],
                earliest_seq=1,
                latest_seq=3,
                latest_chat_seq=2,
                replay_expired=False,
                commentaries=[
                    CommentaryEvent(seq=1, commentary_seq=1, text="A line.")
                ],
                latest_commentary_seq=1,
            )
        return ReplayBatch(
            balls=[],
            chats=[],
            earliest_seq=1,
            latest_seq=state["latest"],
            latest_chat_seq=state["chat"],
            replay_expired=False,
            latest_commentary_seq=state["commentary"],
        )

    monkeypatch.setattr("app.live_ws.load_replay", fake_replay)
    monkeypatch.setattr("app.live_ws.poll_match", fake_poll)
    monkeypatch.setattr("app.live_ws.generate_pending_commentary", lambda match_id: 0)

    async def scenario() -> None:
        manager = LiveMatchManager()
        first = FakeWebSocket()
        assert await manager.connect(first, "demo", 0)
        await asyncio.wait_for(first.ready.wait(), timeout=1)

        assert [(event["type"], event.get("seq")) for event in first.messages] == [
            ("ball", 1),
            ("ball", 2),
            ("ball", 3),
            ("chat", 2),
            ("commentary", 1),
        ]

        reconnected = FakeWebSocket()
        assert await manager.connect(reconnected, "demo", 2)
        assert [(event["type"], event.get("seq")) for event in reconnected.messages] == [
            ("ball", 3)
        ]

        task = manager._poll_task
        await manager.disconnect(first)
        await manager.disconnect(reconnected)
        if task is not None:
            await asyncio.wait_for(task, timeout=1)

    asyncio.run(scenario())


def test_join_replay_does_not_advance_existing_clients_past_unseen_events(
    monkeypatch,
):
    state = {"latest": 1, "chat": 0, "commentary": 0}
    balls = [_ball(seq) for seq in (1, 2)]

    def fake_replay(match_id: str, since: int) -> ReplayBatch:
        return ReplayBatch(
            balls=[ball for ball in balls if since < ball.seq <= state["latest"]],
            chats=[],
            earliest_seq=1,
            latest_seq=state["latest"],
            latest_chat_seq=state["chat"],
            replay_expired=False,
            latest_commentary_seq=state["commentary"],
        )

    def fake_poll(
        match_id: str, since: int, chat_since: int, **kwargs: int
    ) -> ReplayBatch:
        commentary_since = kwargs.get("commentary_since", 0)
        return ReplayBatch(
            balls=[ball for ball in balls if since < ball.seq <= state["latest"]],
            chats=(
                [ChatEvent(seq=1, user_id="fan", name="Fan", text="Go!")]
                if chat_since < state["chat"]
                else []
            ),
            earliest_seq=1,
            latest_seq=state["latest"],
            latest_chat_seq=state["chat"],
            replay_expired=False,
            commentaries=(
                [CommentaryEvent(seq=2, commentary_seq=1, text="A line.")]
                if commentary_since < state["commentary"]
                else []
            ),
            latest_commentary_seq=state["commentary"],
        )

    monkeypatch.setattr("app.live_ws.load_replay", fake_replay)
    monkeypatch.setattr("app.live_ws.poll_match", fake_poll)
    monkeypatch.setattr("app.live_ws.generate_pending_commentary", lambda match_id: 0)

    async def scenario() -> None:
        manager = LiveMatchManager()
        first = FakeWebSocket(ready_after=4)
        second = FakeWebSocket(ready_after=3)
        assert await manager.connect(first, "demo", 0)
        await asyncio.sleep(0.01)

        state.update(latest=2, chat=1, commentary=1)
        assert await manager.connect(second, "demo", 1)
        await asyncio.wait_for(
            asyncio.gather(first.ready.wait(), second.ready.wait()),
            timeout=1,
        )

        first_balls = [
            event["seq"] for event in first.messages if event["type"] == "ball"
        ]
        second_balls = [
            event["seq"] for event in second.messages if event["type"] == "ball"
        ]
        assert first_balls == [1, 2]
        assert second_balls == [2]
        for socket in (first, second):
            chat_seqs = [
                event["seq"]
                for event in socket.messages
                if event["type"] == "chat"
            ]
            assert chat_seqs == [1]
            assert [
                event["seq"]
                for event in socket.messages
                if event["type"] == "commentary"
            ] == [2]

        task = manager._poll_task
        await manager.disconnect(first)
        await manager.disconnect(second)
        if task is not None:
            await asyncio.wait_for(task, timeout=1)

    asyncio.run(scenario())


def test_poller_retries_database_errors_without_closing_connected_clients(
    monkeypatch,
):
    balls = [_ball(1), _ball(2)]
    poll_state = {"calls": 0}

    def fake_replay(match_id: str, since: int) -> ReplayBatch:
        return ReplayBatch(
            balls=[balls[0]] if since < 1 else [],
            chats=[],
            earliest_seq=1,
            latest_seq=1,
            latest_chat_seq=0,
            replay_expired=False,
        )

    def fake_poll(
        match_id: str, since: int, chat_since: int, **kwargs: int
    ) -> ReplayBatch:
        poll_state["calls"] += 1
        if poll_state["calls"] == 1:
            raise OperationalError("SELECT", {}, RuntimeError("statement timeout"))
        return ReplayBatch(
            balls=[balls[1]] if since < 2 else [],
            chats=[],
            earliest_seq=1,
            latest_seq=2,
            latest_chat_seq=0,
            replay_expired=False,
        )

    monkeypatch.setattr("app.live_ws.load_replay", fake_replay)
    monkeypatch.setattr("app.live_ws.poll_match", fake_poll)
    monkeypatch.setattr("app.live_ws.generate_pending_commentary", lambda match_id: 0)
    monkeypatch.setattr("app.live_ws.POLL_RETRY_INITIAL_SECONDS", 0.01)
    monkeypatch.setattr("app.live_ws.POLL_RETRY_MAX_SECONDS", 0.01)

    async def scenario() -> None:
        manager = LiveMatchManager()
        socket = FakeWebSocket(ready_after=2)
        assert await manager.connect(socket, "demo", 0)
        await asyncio.wait_for(socket.ready.wait(), timeout=1)

        assert [event["seq"] for event in socket.messages] == [1, 2]
        assert socket.closed is None
        assert poll_state["calls"] >= 2

        task = manager._poll_task
        await manager.disconnect(socket)
        if task is not None:
            await asyncio.wait_for(task, timeout=1)

    asyncio.run(scenario())


def test_temporary_replay_database_error_requests_client_retry(monkeypatch):
    def failed_replay(match_id: str, since: int) -> ReplayBatch:
        raise OperationalError("SELECT", {}, RuntimeError("statement timeout"))

    monkeypatch.setattr("app.live_ws.load_replay", failed_replay)

    async def scenario() -> None:
        manager = LiveMatchManager()
        socket = FakeWebSocket()

        assert not await manager.connect(socket, "demo", 0)
        assert socket.closed == (
            1013,
            "Live feed temporarily unavailable; retrying.",
        )

    asyncio.run(scenario())


def test_websocket_closes_before_vercel_function_limit(
    api_client, monkeypatch
):
    class AcceptedManager:
        disconnected = False

        async def connect(self, websocket, match_id: str, since: int) -> bool:
            await websocket.accept()
            return True

        async def disconnect(self, websocket) -> None:
            self.disconnected = True

    manager = AcceptedManager()
    monkeypatch.setattr("app.routes.live_match_manager", manager)
    monkeypatch.setattr("app.routes.WS_MAX_LIFETIME_SECONDS", 0.01)

    with api_client.websocket_connect("/ws?matchId=demo&since=0") as websocket:
        closed = websocket.receive()

    assert closed["type"] == "websocket.close"
    assert closed["code"] == 1012
    assert manager.disconnected


def test_websocket_lifetime_includes_initial_database_replay(
    api_client, monkeypatch
):
    class SlowReplayManager:
        disconnected = False

        async def connect(self, websocket, match_id: str, since: int) -> bool:
            await websocket.accept()
            await asyncio.sleep(1)
            return True

        async def disconnect(self, websocket) -> None:
            self.disconnected = True

    manager = SlowReplayManager()
    monkeypatch.setattr("app.routes.live_match_manager", manager)
    monkeypatch.setattr("app.routes.WS_MAX_LIFETIME_SECONDS", 0.01)

    with api_client.websocket_connect("/ws?matchId=demo&since=0") as websocket:
        closed = websocket.receive()

    assert closed["type"] == "websocket.close"
    assert closed["code"] == 1012
    assert manager.disconnected


def test_websocket_route_replays_database_balls_and_accepts_reconnect_cursor(
    api_client, test_engine, monkeypatch
):
    from sqlalchemy.orm import Session

    monkeypatch.setattr("app.live_match.get_engine", lambda: test_engine)
    monkeypatch.setattr("app.routes.live_match_manager", LiveMatchManager())
    monkeypatch.setattr("app.live_ws.generate_pending_commentary", lambda match_id: 0)
    with Session(test_engine) as session, session.begin():
        session.add(
            Match(
                id="demo",
                title="Demo T20",
                home_team="Harbor Hawks",
                away_team="Metro Meteors",
                status="live",
                started_at=datetime.now(timezone.utc),
                last_seq=1,
            )
        )
        session.add(_ball(1))

    with api_client.websocket_connect("/ws?matchId=demo&since=0") as websocket:
        assert websocket.receive_json()["seq"] == 1

    with api_client.websocket_connect("/ws?matchId=demo&since=1"):
        pass


def test_websocket_signals_when_replay_cursor_predates_retention(monkeypatch):
    monkeypatch.setattr(
        "app.live_ws.load_replay",
        lambda match_id, since: ReplayBatch(
            balls=[_ball(101)],
            chats=[],
            earliest_seq=100,
            latest_seq=101,
            latest_chat_seq=0,
            replay_expired=True,
        ),
    )
    monkeypatch.setattr(
        "app.live_ws.poll_match",
        lambda match_id, since, chat_since: ReplayBatch(
            balls=[],
            chats=[],
            earliest_seq=100,
            latest_seq=101,
            latest_chat_seq=0,
            replay_expired=False,
        ),
    )
    monkeypatch.setattr("app.live_ws.generate_pending_commentary", lambda match_id: 0)

    async def scenario() -> None:
        manager = LiveMatchManager()
        socket = FakeWebSocket()
        assert await manager.connect(socket, "demo", 1)
        assert socket.messages == [
            {"type": "reset", "earliestSeq": 100},
            {
                "type": "ball",
                "seq": 101,
                "loop_no": 0,
                "innings": 1,
                "over": 1,
                "legal_ball_number": 101,
                "batter": "Batter",
                "bowler": "Bowler",
                "bat_runs": 101,
                "extra_runs": 0,
                "extra_type": "none",
                "runs_completed": 101,
                "wicket": False,
                "total_runs": 101,
                "template_commentary": None,
                "ai_commentary": None,
                "created_at": None,
            },
        ]
        task = manager._poll_task
        await manager.disconnect(socket)
        if task is not None:
            await asyncio.wait_for(task, timeout=1)

    asyncio.run(scenario())
