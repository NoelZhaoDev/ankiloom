from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from ankiloom.models import CardProposal


class ProposalEventBus:
    """In-process asyncio SSE event bus for progressive slow-path proposal updates."""

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[CardProposal]]] = {}

    def publish(self, proposal: CardProposal) -> None:
        queues = self._subscribers.get(proposal.proposal_id)
        if not queues:
            return
        for q in list(queues):
            try:
                q.put_nowait(proposal)
            except asyncio.QueueFull:
                # Drop oldest if consumer is slow and push newest state
                try:
                    q.get_nowait()
                    q.put_nowait(proposal)
                except asyncio.QueueEmpty:
                    pass

    async def subscribe(
        self, proposal_id: str, *, heartbeat_sec: float = 15.0
    ) -> AsyncIterator[str]:
        queue: asyncio.Queue[CardProposal] = asyncio.Queue(maxsize=16)
        self._subscribers.setdefault(proposal_id, set()).add(queue)
        try:
            while True:
                try:
                    updated = await asyncio.wait_for(queue.get(), timeout=heartbeat_sec)
                    yield f"event: proposal_updated\ndata: {updated.model_dump_json()}\n\n"
                except TimeoutError:
                    yield ": heartbeat\n\n"
        finally:
            subs = self._subscribers.get(proposal_id)
            if subs is not None:
                subs.discard(queue)
                if not subs:
                    self._subscribers.pop(proposal_id, None)
