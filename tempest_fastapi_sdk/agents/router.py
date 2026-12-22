"""Opt-in FastAPI router exposing one agent over HTTP.

`make_agent_router` mounts three things: run the agent and get the whole
record, stream the trace as it happens (SSE), and download an artifact the
run produced.

Artifacts are served from the run rather than embedded in the JSON. A
generated image is megabytes; base64 in a response body inflates it by a
third and makes the payload unreadable in a browser's network tab. The run
reports artifact **names**, and a second request fetches the bytes with a
real media type — which also means an ``<img src>`` works directly.

Kept runs are addressed by their stable ``run_id``, never by a position in
the history: a position shifts every time a newer run arrives, so a link
handed out a second ago would start serving someone else's run.

The router owns only the HTTP surface: model lifecycle, authentication and
rate limiting stay with the caller. What it does own is **who sees which
run** — pass ``owner`` and every run is tagged with the caller's principal
and the history endpoints show each caller only their own.

The agent is either one fixed :class:`~tempest_fastapi_sdk.agents.Agent`
or a FastAPI dependency that builds one per request. The second form is how
a prompt that depends on the caller (their facts, their tenant, today's
date) keeps the ready-made endpoints: building an ``Agent`` costs
microseconds, so a fresh one per request around the process-wide generator
is the normal shape, not an optimisation problem.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from starlette.responses import StreamingResponse

from tempest_fastapi_sdk.agents.agent import Agent
from tempest_fastapi_sdk.agents.schemas import AgentRun
from tempest_fastapi_sdk.agents.tools import AgentContext
from tempest_fastapi_sdk.api import DEFAULT_STATIC_SECURITY_HEADERS
from tempest_fastapi_sdk.api.route_docs import RouteDocs
from tempest_fastapi_sdk.schemas.base import BaseSchema
from tempest_fastapi_sdk.sse import ServerSentEvent, sse_response
from tempest_fastapi_sdk.utils import build_content_disposition

if TYPE_CHECKING:
    from tempest_fastapi_sdk.agents.storage import InMemoryAgentRunSink

OwnerDependency = Callable[..., str] | Callable[..., Awaitable[str]]
"""A FastAPI dependency returning the calling principal's id."""

AgentDependency = Callable[..., Agent] | Callable[..., Awaitable[Agent]]
"""A FastAPI dependency returning the agent that serves one request.

Anything FastAPI accepts in ``Depends`` works: a function taking the
``Request``, one declaring its own ``Depends`` (the current user, a
database session), sync or async. A dependency shared with ``owner`` is
resolved once per request — FastAPI caches it — so the factory and the run
see the same principal.
"""


class AgentRunRequestSchema(BaseSchema):
    """Request body for ``POST /run`` and ``POST /run/stream``.

    Attributes:
        goal (str): What the agent should accomplish.
    """

    goal: str


class AgentArtifactSchema(BaseSchema):
    """One artifact's metadata, without the bytes.

    Attributes:
        name (str): The artifact name, used to fetch it.
        media_type (str): IANA media type.
        size_bytes (int): How large it is.
        description (str | None): What it is.
    """

    name: str
    media_type: str
    size_bytes: int
    description: str | None = None


class AgentRunResponseSchema(BaseSchema):
    """Response body for ``POST /run``.

    Mirrors :class:`~tempest_fastapi_sdk.agents.AgentRun` with the artifact
    **bytes** replaced by metadata, so the payload stays small and JSON-safe.

    Attributes:
        run_id (str): The run's stable id — what the artifact URL uses.
        goal (str): What was asked.
        output (str): The final answer.
        stop_reason (str): Why the run ended.
        succeeded (bool): Whether the model finished on its own terms.
        seconds (float): Total duration.
        agent (str): The agent's name.
        steps (list[dict[str, Any]]): The trace.
        artifacts (list[AgentArtifactSchema]): What it produced.
    """

    run_id: str
    goal: str
    output: str
    stop_reason: str
    succeeded: bool
    seconds: float
    agent: str
    steps: list[dict[str, Any]]
    artifacts: list[AgentArtifactSchema]

    @classmethod
    def from_run(cls, run: AgentRun) -> AgentRunResponseSchema:
        """Build the response from a finished run.

        Args:
            run (AgentRun): The completed run.

        Returns:
            AgentRunResponseSchema: The JSON-safe view.
        """
        return cls(
            run_id=run.run_id,
            goal=run.goal,
            output=run.output,
            stop_reason=str(run.stop_reason),
            succeeded=run.succeeded,
            seconds=run.seconds,
            agent=run.agent,
            steps=[step.model_dump(mode="json") for step in run.steps],
            artifacts=[
                AgentArtifactSchema(
                    name=artifact.name,
                    media_type=artifact.media_type,
                    size_bytes=artifact.size_bytes,
                    description=artifact.description,
                )
                for artifact in run.artifacts
            ],
        )


async def _anonymous() -> str | None:
    """Return no principal: the router runs without owner scoping.

    Returns:
        str | None: Always ``None``.
    """
    return None


def _agent_dependency(agent: Agent | AgentDependency) -> Callable[..., Any]:
    """Return the dependency the run endpoints resolve their agent through.

    A fixed agent is wrapped in a dependency that returns it, so both forms
    reach the endpoints the same way and the fixed form behaves exactly as
    before — the same instance on every request.

    Args:
        agent (Agent | AgentDependency): What ``make_agent_router`` received.

    Returns:
        Callable[..., Any]: A dependency for ``Depends``.

    Raises:
        TypeError: When ``agent`` is neither an ``Agent`` nor callable.
    """
    if isinstance(agent, Agent):
        fixed = agent

        async def _fixed() -> Agent:
            """Return the one agent this router serves.

            Returns:
                Agent: The instance given to ``make_agent_router``.
            """
            return fixed

        return _fixed
    if callable(agent):
        return agent
    raise TypeError(
        "make_agent_router expects an Agent or a FastAPI dependency returning "
        f"one, got {type(agent).__name__}",
    )


def make_agent_router(
    agent: Agent | AgentDependency,
    *,
    run_store: InMemoryAgentRunSink | None = None,
    prefix: str = "/api/agent",
    tags: list[str] | None = None,
    owner: OwnerDependency | None = None,
    docs_locale: str | None = None,
) -> APIRouter:
    """Build a router exposing one agent.

    Endpoints:

    * ``POST {prefix}/run`` — run to completion, return the record.
    * ``POST {prefix}/run/stream`` — stream each step as an SSE event; the
      closing ``done`` event carries ``{"run_id": ...}``.
    * ``GET {prefix}/runs`` — recent runs (only with a ``run_store``).
    * ``GET {prefix}/runs/{run_id}/artifacts/{name}`` — download an
      artifact from a kept run (only with a ``run_store``). ``name`` may
      contain ``/``, which is how a delegated agent's artifacts are named
      (``illustrator/bike.png``).

    Example:

        >>> store = InMemoryAgentRunSink(max_runs=50)
        >>> agent = Agent(generator, tools=tools, run_sink=store)
        >>> app.include_router(
        ...     make_agent_router(agent, run_store=store, owner=current_user_id),
        ... )

    A prompt that depends on the caller passes a factory instead:

        >>> async def agent_for(user_id: str = Depends(current_user_id)) -> Agent:
        ...     prompt = BASE_PROMPT + await facts_prompt(facts, subject=user_id)
        ...     return Agent(generator, system_prompt=prompt, run_sink=store)
        >>> app.include_router(
        ...     make_agent_router(agent_for, run_store=store, owner=current_user_id),
        ... )

    Args:
        agent (Agent | AgentDependency): The agent to expose — one fixed
            instance, or a FastAPI dependency returning the ``Agent`` for
            each request. The dependency is resolved before the run starts,
            on every endpoint that runs the agent; the history and artifact
            endpoints never call it. A per-request agent must write to the
            same ``run_store`` for its runs to show up there.
        run_store (InMemoryAgentRunSink | None): The same sink the agent
            writes to. Without it the history endpoints are not mounted,
            because there would be nothing to read — a run's artifacts
            live only as long as something holds the run.
        prefix (str): URL prefix.
        tags (list[str] | None): OpenAPI tags. Defaults to ``["agent"]``.
        owner (OwnerDependency | None): A FastAPI dependency returning the
            caller's principal id (a user or tenant id), resolved on every
            request like any ``Depends``. Each run is tagged with it
            (``AgentRun.owner``), ``GET /runs`` lists only the caller's
            runs, and an artifact of another caller's run answers ``404``
            exactly like a run that does not exist. Without it every caller
            sees every kept run — only acceptable when a single principal
            can reach the router at all.
        docs_locale (str | None): Language of the OpenAPI ``summary``
            and ``description`` text — ``"en-US"`` or ``"pt-BR"``.
            ``None`` (default) reads ``API_DOCS_LOCALE`` through
            :class:`~tempest_fastapi_sdk.settings.ServerSettings`,
            whose default is ``"en-US"``.

    Returns:
        APIRouter: Ready to mount with ``app.include_router``.

    Raises:
        TypeError: When ``agent`` is neither an ``Agent`` nor callable.
    """
    route_docs: RouteDocs = RouteDocs(docs_locale)
    router = APIRouter(prefix=prefix, tags=list(tags or ["agent"]))
    principal_of: Callable[..., Any] = owner if owner is not None else _anonymous
    agent_of: Callable[..., Any] = _agent_dependency(agent)

    @router.post(
        "/run",
        response_model=AgentRunResponseSchema,
        summary=route_docs.summary("agent.run_agent"),
        description=route_docs.description("agent.run_agent"),
    )
    async def run_agent(
        body: AgentRunRequestSchema,
        principal: str | None = Depends(principal_of),
        serving: Agent = Depends(agent_of),
    ) -> AgentRunResponseSchema:
        """Run the agent to completion and return the whole record.

        Args:
            body (AgentRunRequestSchema): The goal.
            principal (str | None): The caller, from the ``owner``
                dependency.
            serving (Agent): The agent for this request — the fixed one,
                or what the factory built.

        Returns:
            AgentRunResponseSchema: Answer, trace, artifact metadata and
            the stop reason.
        """
        run = await serving.run(body.goal, context=AgentContext(owner=principal))
        return AgentRunResponseSchema.from_run(run)

    @router.post(
        "/run/stream",
        summary=route_docs.summary("agent.stream_agent"),
        description=route_docs.description("agent.stream_agent"),
    )
    async def stream_agent(
        body: AgentRunRequestSchema,
        principal: str | None = Depends(principal_of),
        serving: Agent = Depends(agent_of),
    ) -> StreamingResponse:
        """Stream the agent's steps as they complete.

        Each event carries one step, so a UI can show the agent working
        instead of a spinner. The stream ends when the run does.

        Args:
            body (AgentRunRequestSchema): The goal.
            principal (str | None): The caller, from the ``owner``
                dependency.
            serving (Agent): The agent for this request — the fixed one,
                or what the factory built.

        Returns:
            StreamingResponse: An SSE stream of ``step`` events and a
            closing ``done`` event.
        """
        context = AgentContext(owner=principal)

        async def events() -> AsyncIterator[bytes]:
            """Yield one SSE frame per completed step, then a ``done`` marker.

            The trailing marker matters for a client: an agent's last step
            looks exactly like its earlier ones, so without it a UI cannot
            tell "finished" from "still thinking". It carries the run id,
            which is what the artifact URL needs.
            """
            async for step in serving.stream(body.goal, context=context):
                payload = json.dumps(step.model_dump(mode="json"))
                yield (
                    ServerSentEvent(data=payload, event="step")
                    .encode()
                    .encode(
                        "utf-8",
                    )
                )
            done = json.dumps({"run_id": context.run_id})
            yield ServerSentEvent(data=done, event="done").encode().encode("utf-8")

        return sse_response(events())

    if run_store is not None:
        store = run_store

        def visible(run: AgentRun, principal: str | None) -> bool:
            """Return whether ``principal`` may see ``run``.

            Args:
                run (AgentRun): A kept run.
                principal (str | None): The caller.

            Returns:
                bool: Always ``True`` without an ``owner`` dependency;
                otherwise only for the run's own owner.
            """
            return owner is None or run.owner == principal

        @router.get(
            "/runs",
            response_model=list[AgentRunResponseSchema],
            summary=route_docs.summary("agent.list_runs"),
            description=route_docs.description("agent.list_runs"),
        )
        async def list_runs(
            principal: str | None = Depends(principal_of),
            limit: int = Query(default=20, ge=1),
        ) -> list[AgentRunResponseSchema]:
            """List the caller's most recent runs, newest first.

            Args:
                principal (str | None): The caller, from the ``owner``
                    dependency.
                limit (int): How many to return; below 1 answers ``422``
                    (a negative value used to slice from the end and drop
                    the oldest runs).

            Returns:
                list[AgentRunResponseSchema]: The kept runs this caller may
                see; empty when there are none.
            """
            mine = [run for run in store.recent() if visible(run, principal)]
            return [AgentRunResponseSchema.from_run(run) for run in mine[:limit]]

        @router.get(
            "/runs/{run_id}/artifacts/{name:path}",
            response_class=Response,
            summary=route_docs.summary("agent.get_artifact"),
            description=route_docs.description("agent.get_artifact"),
        )
        async def get_artifact(
            run_id: str,
            name: str,
            principal: str | None = Depends(principal_of),
        ) -> Response:
            """Download one artifact from a kept run.

            Args:
                run_id (str): The run's stable id.
                name (str): The artifact name; may contain ``/``.
                principal (str | None): The caller, from the ``owner``
                    dependency.

            The media type is whatever produced the artifact chose — an
            MCP server's ``mime_type`` included — so the response carries
            :data:`~tempest_fastapi_sdk.api.DEFAULT_STATIC_SECURITY_HEADERS`
            (``nosniff`` and a sandboxing CSP) and a ``Content-Disposition``
            that is ``inline`` only for a type in
            :data:`~tempest_fastapi_sdk.utils.INLINE_SAFE_MEDIA_TYPES`:
            ``text/html`` or ``image/svg+xml`` is a download, never a page
            of the API's origin.

            Returns:
                Response: The bytes, with the artifact's media type.

            Raises:
                HTTPException: 404 when the run is not kept, belongs to
                    another caller, or has no such artifact — an artifact
                    is only reachable while its run is still in the buffer.
            """
            run = store.get(run_id)
            if run is None or not visible(run, principal):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"no kept run with id {run_id!r}",
                )
            artifact = run.artifact(name)
            if artifact is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"run {run_id!r} has no artifact named {name!r}",
                )
            headers: dict[str, str] = dict(DEFAULT_STATIC_SECURITY_HEADERS)
            headers["Content-Disposition"] = build_content_disposition(
                artifact.name,
                as_attachment=False,
                media_type=artifact.media_type,
            )
            return Response(
                content=artifact.data,
                media_type=artifact.media_type,
                headers=headers,
            )

    return router


__all__: list[str] = [
    "AgentArtifactSchema",
    "AgentDependency",
    "AgentRunRequestSchema",
    "AgentRunResponseSchema",
    "OwnerDependency",
    "make_agent_router",
]
