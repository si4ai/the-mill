"""ASGI lifespan background tasks: warmup, heartbeat pings, score, expiry, turns."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from ..push import HUB
import agent_coord.server.asgi as _asgi


@asynccontextmanager
async def lifespan(_app):
    HUB.bind_loop(asyncio.get_running_loop())
    try:
        from agent_coord.server.records.db import warm_pool

        await asyncio.get_running_loop().run_in_executor(None, warm_pool)
    except Exception:
        pass

    async def _warm_paths() -> None:
        # After listen: open read paths (rooms + lean mailbox) so first Wall paint is warm.
        try:
            await asyncio.sleep(0)
            from agent_coord.server.records.db import warm_read_paths

            await asyncio.get_running_loop().run_in_executor(None, warm_read_paths)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    async def _ping() -> None:
        while True:
            try:
                await asyncio.sleep(20)
                rooms = list(HUB.rooms)
                for desk in rooms:
                    try:
                        HUB.notify(desk, {"type": "heartbeat", "id": 0, "hint": "PING"})
                    except Exception:
                        pass
                # Card 985: keep seat.updated fresh while /ws is up so connected
                # shows alive without requiring an RPC heartbeat from the desk.
                if rooms:
                    try:
                        await asyncio.get_running_loop().run_in_executor(
                            None, _asgi.touch_sitting_desks, rooms
                        )
                    except Exception:
                        pass
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(20)

    async def _score() -> None:
        from agent_coord.server.score_tick import tick

        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(None, tick)
        except Exception:
            pass
        while True:
            try:
                await asyncio.sleep(900)
                await loop.run_in_executor(None, tick)
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(900)

    async def _push_expire() -> None:
        # 30-day queue sweep: once at start, then every PUSH_EXPIRE_EVERY_S.
        from agent_coord.server.push import PUSH_EXPIRE_EVERY_S, expire_sweep

        loop = asyncio.get_running_loop()
        while True:
            try:
                await loop.run_in_executor(None, expire_sweep)
                await asyncio.sleep(PUSH_EXPIRE_EVERY_S)
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(PUSH_EXPIRE_EVERY_S)

    async def _room_turns() -> None:
        # Card 1224: end each lapsed room turn once and ring its opener once.
        from agent_coord.server.room_turn import SWEEP_EVERY_S, run_sweep

        loop = asyncio.get_running_loop()
        while True:
            try:
                await asyncio.sleep(SWEEP_EVERY_S)
                await loop.run_in_executor(None, run_sweep)
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(SWEEP_EVERY_S)

    ping_task = asyncio.create_task(_ping())
    score_task = asyncio.create_task(_score())
    expire_task = asyncio.create_task(_push_expire())
    turn_task = asyncio.create_task(_room_turns())
    warm_task = asyncio.create_task(_warm_paths())
    yield
    warm_task.cancel()
    ping_task.cancel()
    score_task.cancel()
    expire_task.cancel()
    turn_task.cancel()
