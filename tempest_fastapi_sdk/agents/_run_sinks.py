"""The framework-free half of :mod:`tempest_fastapi_sdk.agents.storage`.

:class:`AgentRunSink` is the protocol the agent consumes and
:class:`InMemoryAgentRunSink` the store that needs nothing installed. They
live apart from :class:`~tempest_fastapi_sdk.agents.storage.DbAgentRunSink`
so the agent core imports without SQLAlchemy; import them from
:mod:`tempest_fastapi_sdk.agents.storage` or :mod:`tempest_fastapi_sdk.agents`,
which re-export the same objects.
"""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from tempest_fastapi_sdk.agents.schemas import AgentRun


@runtime_checkable
class AgentRunSink(Protocol):
    """Where a finished run goes.

    Called once per run, after the answer is assembled. The agent
    swallows whatever this raises — a storage failure must not turn a
    completed run into a failed request.

    The parameter is positional-only, so a plain function works whatever
    it names it — ``async def store(finished: AgentRun) -> None`` is an
    ``AgentRunSink``. With a named parameter mypy and basedpyright rejected
    every sink not spelled ``run``.
    """

    async def __call__(self, run: AgentRun, /) -> None:
        """Handle one finished run.

        Args:
            run (AgentRun): The completed run.
        """
        ...


class InMemoryAgentRunSink:
    """Keep the last N runs in process memory.

    Bounded on purpose: runs carry their artifacts, so an unbounded list
    of image-generating runs is a memory leak with a slow fuse. When the
    buffer is full the oldest run is dropped.

    Example:

        >>> sink = InMemoryAgentRunSink(max_runs=50)
        >>> agent = Agent(generator, run_sink=sink)
        >>> await agent.run("...")
        >>> sink.recent(5)

    Attributes:
        max_runs (int): How many runs to keep.
    """

    def __init__(self, max_runs: int = 100) -> None:
        """Configure the buffer.

        Args:
            max_runs (int): How many runs to keep before dropping the
                oldest.

        Raises:
            ValueError: When ``max_runs`` is not positive.
        """
        if max_runs <= 0:
            raise ValueError("max_runs must be positive")
        self.max_runs = max_runs
        self._runs: deque[AgentRun] = deque(maxlen=max_runs)

    async def __call__(self, run: AgentRun) -> None:
        """Store one finished run.

        Args:
            run (AgentRun): The completed run.
        """
        self._runs.append(run)

    def recent(self, limit: int | None = None) -> list[AgentRun]:
        """Return the most recent runs, newest first.

        Args:
            limit (int | None): How many to return; ``None`` for all kept.

        Returns:
            list[AgentRun]: The runs, newest first.
        """
        runs = list(reversed(self._runs))
        return runs if limit is None else runs[:limit]

    def get(self, run_id: str) -> AgentRun | None:
        """Return the kept run with ``run_id``.

        Args:
            run_id (str): The run's
                :attr:`~tempest_fastapi_sdk.agents.AgentRun.run_id`.

        Returns:
            AgentRun | None: The run, or ``None`` when it was never kept or
            has already been dropped from the buffer.
        """
        for run in self._runs:
            if run.run_id == run_id:
                return run
        return None

    def clear(self) -> None:
        """Drop every kept run."""
        self._runs.clear()

    def __len__(self) -> int:
        """Return how many runs are kept.

        Returns:
            int: The buffer size.
        """
        return len(self._runs)


__all__: list[str] = ["AgentRunSink", "InMemoryAgentRunSink"]
