import asyncio
from collections import defaultdict
from datetime import datetime, timezone
from backend.schemas.repository import RepositoryStatusEvent


class IngestionProgressBroker:
    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[RepositoryStatusEvent]]] = defaultdict(set)
        self._latest: dict[str, RepositoryStatusEvent] = {}

    def publish(self, event: RepositoryStatusEvent) -> None:
        self._latest[event.repository_id] = event
        for queue in list(self._subscribers.get(event.repository_id, ())):
            queue.put_nowait(event)

    def get_latest(self, repository_id: str) -> RepositoryStatusEvent | None:
        return self._latest.get(repository_id)

    def subscribe(self, repository_id: str) -> asyncio.Queue[RepositoryStatusEvent]:
        queue: asyncio.Queue[RepositoryStatusEvent] = asyncio.Queue()
        self._subscribers[repository_id].add(queue)
        return queue

    def unsubscribe(self, repository_id: str, queue: asyncio.Queue[RepositoryStatusEvent]) -> None:
        subs = self._subscribers.get(repository_id)
        if subs and queue in subs:
            subs.remove(queue)
            if not subs:
                self._subscribers.pop(repository_id, None)


progress_broker = IngestionProgressBroker()


def make_status_event(
    repository_id: str,
    status: str,
    progress: int,
    message: str | None = None,
    error_message: str | None = None,
    file_count: int = 0,
    symbol_count: int = 0,
    edge_count: int = 0,
    commit_sha: str | None = None,
) -> RepositoryStatusEvent:
    return RepositoryStatusEvent(
        repository_id=repository_id,
        status=status,
        progress=progress,
        message=message,
        error_message=error_message,
        file_count=file_count,
        symbol_count=symbol_count,
        edge_count=edge_count,
        commit_sha=commit_sha,
        timestamp=datetime.now(timezone.utc),
    )
