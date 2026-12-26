"""Exercise live delivery fan-out and reconnect replay against a deployed URL."""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import math
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException


class LoadTestError(RuntimeError):
    pass


@dataclass
class MeasurementState:
    client_count: int
    connected_ids: set[int] = field(default_factory=set)
    arrivals: dict[int, dict[int, float]] = field(default_factory=dict)
    payloads: dict[int, dict[str, object]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


def _origins(base_url: str) -> tuple[str, str]:
    parsed = urlsplit(base_url)
    if parsed.scheme not in {"http", "https", "ws", "wss"} or not parsed.netloc:
        raise LoadTestError("Provide an absolute http(s) or ws(s) project URL.")
    if parsed.username or parsed.password:
        raise LoadTestError("Credentials must not be embedded in the project URL.")
    http_scheme = {"http": "http", "https": "https", "ws": "http", "wss": "https"}[
        parsed.scheme
    ]
    ws_scheme = "wss" if http_scheme == "https" else "ws"
    origin = f"{http_scheme}://{parsed.netloc}"
    return origin, f"{ws_scheme}://{parsed.netloc}"


def _fetch_latest_seq(origin: str, match_id: str) -> int:
    path = f"/api/matches/{quote(match_id, safe='')}/balls?since=0"
    request = Request(
        f"{origin}{path}",
        headers={"Accept": "application/json"},
        method="GET",
    )
    try:
        with urlopen(request, timeout=15) as response:
            payload = json.loads(response.read())
    except HTTPError as exc:
        raise LoadTestError(
            f"Ball replay endpoint returned HTTP {exc.code}."
        ) from exc
    except URLError as exc:
        raise LoadTestError(
            f"Could not reach the ball replay endpoint ({type(exc.reason).__name__})."
        ) from exc
    except (TimeoutError, json.JSONDecodeError) as exc:
        raise LoadTestError(
            f"Could not read the ball replay response ({type(exc).__name__})."
        ) from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("balls"), list):
        raise LoadTestError("Ball replay endpoint returned an invalid response.")
    sequences = [
        ball.get("seq")
        for ball in payload["balls"]
        if isinstance(ball, dict)
        and isinstance(ball.get("seq"), int)
        and not isinstance(ball.get("seq"), bool)
    ]
    return max(sequences, default=0)


def _timestamp(value: object) -> float:
    if not isinstance(value, str):
        raise ValueError("Ball event is missing created_at.")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _ball_socket_url(ws_origin: str, match_id: str, since: int) -> str:
    query = urlencode({"matchId": match_id, "since": since})
    return f"{ws_origin}/ws?{query}"


async def _receive_client(
    client_id: int,
    socket_url: str,
    initial_seq: int,
    stop: asyncio.Event,
    connected: asyncio.Event,
    state: MeasurementState,
) -> None:
    try:
        async with connect(
            socket_url,
            open_timeout=20,
            close_timeout=3,
            ping_interval=20,
            max_size=1_048_576,
        ) as websocket:
            state.connected_ids.add(client_id)
            if len(state.connected_ids) == state.client_count:
                connected.set()

            last_seq = initial_seq

            while not stop.is_set():
                try:
                    message = await asyncio.wait_for(websocket.recv(), timeout=0.5)
                except TimeoutError:
                    continue
                if not isinstance(message, str):
                    state.errors.append(f"Client {client_id} received a non-text event.")
                    continue
                try:
                    event = json.loads(message)
                except json.JSONDecodeError:
                    state.errors.append(f"Client {client_id} received invalid JSON.")
                    continue
                if not isinstance(event, dict):
                    state.errors.append(f"Client {client_id} received an invalid event.")
                    continue
                if event.get("type") == "reset":
                    state.errors.append(f"Client {client_id} received a retention reset.")
                    continue
                if event.get("type") != "ball":
                    continue

                seq = event.get("seq")
                if not isinstance(seq, int) or isinstance(seq, bool):
                    state.errors.append(f"Client {client_id} received a ball without seq.")
                    continue
                if seq <= last_seq:
                    state.errors.append(
                        f"Client {client_id} received duplicate/out-of-order seq {seq}."
                    )
                    continue
                if seq != last_seq + 1:
                    state.errors.append(
                        f"Client {client_id} skipped seq {last_seq + 1} before {seq}."
                    )
                last_seq = seq
                state.arrivals.setdefault(seq, {})[client_id] = time.time()
                state.payloads.setdefault(seq, event)
    except (OSError, WebSocketException, TimeoutError) as exc:
        state.errors.append(f"Client {client_id} failed ({type(exc).__name__}).")


async def _check_reconnect_replay(
    ws_origin: str,
    match_id: str,
    since: int,
    expected_event: dict[str, object],
    timeout_seconds: float,
) -> tuple[bool, list[int]]:
    socket_url = _ball_socket_url(ws_origin, match_id, since)
    received: list[int] = []
    previous_seq = since
    deadline = asyncio.get_running_loop().time() + timeout_seconds
    try:
        async with connect(
            socket_url,
            open_timeout=20,
            close_timeout=3,
            ping_interval=20,
            max_size=1_048_576,
        ) as websocket:
            while asyncio.get_running_loop().time() < deadline:
                remaining = deadline - asyncio.get_running_loop().time()
                try:
                    message = await asyncio.wait_for(websocket.recv(), timeout=remaining)
                except TimeoutError:
                    break
                if not isinstance(message, str):
                    continue
                event = json.loads(message)
                if not isinstance(event, dict) or event.get("type") != "ball":
                    continue
                seq = event.get("seq")
                if not isinstance(seq, int) or isinstance(seq, bool):
                    return False, received
                if seq <= previous_seq or seq != previous_seq + 1:
                    return False, received
                received.append(seq)
                previous_seq = seq
                if seq == since + 1 and event != expected_event:
                    return False, received
                if received:
                    break
    except (OSError, WebSocketException, TimeoutError, json.JSONDecodeError):
        return False, received
    return bool(received and received[0] == since + 1), received


def _summarize(
    baseline_seq: int,
    client_count: int,
    max_latency_ms: float,
    state: MeasurementState,
    replay_ok: bool,
    replay_sequences: list[int],
) -> dict[str, object]:
    measured: list[float] = []
    missing_deliveries = 0
    bad_timestamps = 0
    ball_sequences: list[int] = []
    for seq, clients in state.arrivals.items():
        if seq <= baseline_seq:
            continue
        ball_sequences.append(seq)
        if not isinstance(clients, dict):
            missing_deliveries += client_count
            continue
        missing_deliveries += max(0, client_count - len(clients))
        event = state.payloads.get(seq)
        if not isinstance(event, dict):
            bad_timestamps += 1
            continue
        try:
            inserted_at = _timestamp(event.get("created_at"))
        except (TypeError, ValueError):
            bad_timestamps += 1
            continue
        measured.extend((received_at - inserted_at) * 1000 for received_at in clients.values())

    measured.sort()
    p95_index = max(0, math.ceil(len(measured) * 0.95) - 1)
    maximum = max(measured, default=None)
    negative_latencies = sum(latency < 0 for latency in measured)
    sequence_errors = [
        error
        for error in state.errors
        if "skipped seq" in error
        or "duplicate/out-of-order" in error
        or "invalid JSON" in error
        or "invalid event" in error
        or "without seq" in error
    ]
    passed = (
        bool(ball_sequences)
        and missing_deliveries == 0
        and bad_timestamps == 0
        and negative_latencies == 0
        and not sequence_errors
        and not state.errors
        and maximum is not None
        and maximum <= max_latency_ms
        and replay_ok
    )
    return {
        "passed": passed,
        "clients": client_count,
        "baseline_seq": baseline_seq,
        "unique_balls": len(ball_sequences),
        "first_seq": min(ball_sequences, default=None),
        "last_seq": max(ball_sequences, default=None),
        "missing_client_deliveries": missing_deliveries,
        "negative_latency_samples": negative_latencies,
        "max_insert_to_client_ms": round(maximum, 2) if maximum is not None else None,
        "p95_insert_to_client_ms": round(measured[p95_index], 2) if measured else None,
        "max_latency_threshold_ms": max_latency_ms,
        "reconnect_replay_ok": replay_ok,
        "reconnect_since_seq": replay_sequences[0] - 1 if replay_sequences else None,
        "reconnect_replay_sequences": replay_sequences,
        "errors": state.errors,
    }


async def run_test(args: argparse.Namespace) -> dict[str, object]:
    http_origin, ws_origin = _origins(args.url)
    initial_seq = await asyncio.to_thread(_fetch_latest_seq, http_origin, args.match_id)
    stop = asyncio.Event()
    connected = asyncio.Event()
    state = MeasurementState(client_count=args.clients)
    socket_url = _ball_socket_url(ws_origin, args.match_id, initial_seq)
    clients = [
        asyncio.create_task(
            _receive_client(index, socket_url, initial_seq, stop, connected, state)
        )
        for index in range(args.clients)
    ]

    try:
        await asyncio.wait_for(connected.wait(), timeout=args.connect_timeout)
        baseline_seq = await asyncio.to_thread(
            _fetch_latest_seq,
            http_origin,
            args.match_id,
        )
        await asyncio.sleep(args.duration)
    except TimeoutError as exc:
        details = "; ".join(state.errors[:5])
        failure = f"Not all {args.clients} WebSocket clients connected in time."
        if details:
            failure = f"{failure} {details}"
        raise LoadTestError(
            failure
        ) from exc
    finally:
        stop.set()
        await asyncio.gather(*clients)

    new_sequences = sorted(seq for seq in state.arrivals if seq > baseline_seq)
    replay_ok = False
    replay_sequences: list[int] = []
    replay_errors = state.errors
    if new_sequences:
        latest_seq = new_sequences[-1]
        expected_event = state.payloads.get(latest_seq)
        if isinstance(expected_event, dict):
            replay_ok, replay_sequences = await _check_reconnect_replay(
                ws_origin,
                args.match_id,
                latest_seq - 1,
                expected_event,
                args.replay_timeout,
            )
            if not replay_ok:
                replay_errors.append("Reconnect did not replay the last ball in order.")

    report = _summarize(
        baseline_seq,
        args.clients,
        args.max_latency_ms,
        state,
        replay_ok,
        replay_sequences,
    )
    if not new_sequences:
        replay_errors.append("No new balls arrived during the measurement window.")
        report["errors"] = replay_errors
    report["passed"] = bool(report["passed"] and new_sequences)
    return report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Measure live WebSocket delivery and reconnect replay."
    )
    parser.add_argument("url", help="Project origin, e.g. https://your-app.vercel.app")
    parser.add_argument("--match-id", default="demo")
    parser.add_argument("--clients", type=int, default=50)
    parser.add_argument("--duration", type=float, default=30)
    parser.add_argument("--connect-timeout", type=float, default=30)
    parser.add_argument("--replay-timeout", type=float, default=5)
    parser.add_argument("--max-latency-ms", type=float, default=1000)
    args = parser.parse_args()
    if (
        args.clients < 1
        or args.duration <= 0
        or args.connect_timeout <= 0
        or args.replay_timeout <= 0
        or args.max_latency_ms <= 0
    ):
        parser.error("client count and timeout/latency values must be positive.")
    return args


def main() -> int:
    args = parse_args()
    try:
        report = asyncio.run(run_test(args))
    except LoadTestError as exc:
        print(json.dumps({"passed": False, "error": str(exc)}, indent=2))
        return 1
    except (OSError, WebSocketException) as exc:
        print(
            json.dumps(
                {"passed": False, "error": f"Load test failed ({type(exc).__name__})."},
                indent=2,
            )
        )
        return 1
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
