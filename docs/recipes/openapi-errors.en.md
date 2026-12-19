---
description: "Use to document each route's error `code` values in Swagger; covers `code` on the exception, `error_responses`, `@raises` with `TempestAPIRouter` and `tempest openapi-errors --check`."
---

# Errors in OpenAPI (Swagger / ReDoc)

The SDK serializes **every** `AppException` into a single envelope —
`{detail, code, details}`. Great for the client... as long as it knows **which**
`code` values to expect. And that was exactly the hole: none of it showed up in
the OpenAPI schema.

This recipe closes the hole in four steps. The first two already solve the
frontend's problem; the last two are ergonomics and drift protection. 🚀

## The problem, measured

Take a real route that raises six exceptions:

```python
# src/api/routers/jobs.py
from uuid import UUID

from fastapi import APIRouter

from src.core.exceptions import (
    CandidateAlreadyExistsException,
    CandidateDoesNotHaveCoinsException,
    CategoryNotFoundException,
    ServiceFullException,
    ServiceNotFoundException,
    ServiceOwnerCannotApplyException,
)
from src.schemas import CandidateResponseSchema

router: APIRouter = APIRouter(prefix="/api/jobs")


@router.post("/{service_id}/candidates", status_code=201)
async def apply_to_service(service_id: UUID) -> CandidateResponseSchema:
    """Apply the authenticated user to a service."""
    raise NotImplementedError
```

Ask OpenAPI what that route returns:

```pycon
>>> spec["paths"]["/api/jobs/{service_id}/candidates"]["post"]["responses"].keys()
dict_keys(['201', '422'])
```

Two statuses. But the real flow produces **four**:

| Status | `code` | Exception |
| --- | --- | --- |
| 404 | `SERVICE_NOT_FOUND` | `ServiceNotFoundException` |
| 404 | `CATEGORY_NOT_FOUND` | `CategoryNotFoundException` |
| 403 | `SERVICE_OWNER_CANNOT_APPLY` | `ServiceOwnerCannotApplyException` |
| 409 | `SERVICE_FULL` | `ServiceFullException` |
| 409 | `CANDIDATE_ALREADY_EXISTS` | `CandidateAlreadyExistsException` |
| 400 | `CANDIDATE_DOES_NOT_HAVE_COINS` | `CandidateDoesNotHaveCoinsException` |

Note the pairs: **two 404s and two 409s**. Documenting only the status is not
enough — the frontend needs the `code` to pick the message and the recovery
action.

!!! danger "The practical cost"
    Without the codes in the schema, the generated client has no error enum, the
    frontend writes `if (res.status === 409)` unaware that there are two 409s
    with different recoveries, and a new error code is discovered in production.

## Step 1 — declare `code` in the class body

Before any tooling, one prerequisite: the `code` must be **readable without
instantiating the exception**.

The SDK accepts `code=` at the raise site, and it works identically at runtime.
But it hides the real value from every static reader:

```python
# ⚠️ works, but the `code` is invisible to introspection

from tempest_fastapi_sdk import ConflictException


class CategoryInUseException(ConflictException):
    """Category still referenced by services."""


raise CategoryInUseException("...", code="CATEGORY_IN_USE")
```

```pycon
>>> CategoryInUseException.code            # class attribute
'CONFLICT'
>>> CategoryInUseException("x").code       # instance
'CATEGORY_IN_USE'
```

Reading the right value would require **instantiating**, and instantiating
requires knowing each `__init__` signature — which varies. So no tool can build
`responses` from the classes.

The class-attribute form already works today and is introspectable:

```python
# src/core/exceptions.py
from typing import Any, ClassVar
from uuid import UUID

from tempest_fastapi_sdk import ConflictException


class CategoryInUseException(ConflictException):
    """Category still referenced by services."""

    code: str = "CATEGORY_IN_USE"
    details_example: ClassVar[dict[str, Any]] = {
        "category_id": "8f2c1e40-0000-4000-8000-000000000000"
    }

    def __init__(self, category_id: UUID | str) -> None:
        """Initialize the exception.

        Args:
            category_id (UUID | str): The category that cannot be deleted.
        """
        super().__init__(
            message="Cannot delete a category that still has services.",
            details={"category_id": str(category_id)},
        )
```

```pycon
>>> CategoryInUseException.code, CategoryInUseException.status_code
('CATEGORY_IN_USE', 409)
```

`code` (and `status_code`, when the parent's is wrong) in the class body;
`__init__` only builds `message` and `details`.

!!! tip "`details_example` is documentation-only"
    `details_example` is **never** read at runtime — it only populates the
    OpenAPI example. Declare it when the exception attaches context worth showing
    to whoever consumes the API.

    Annotate it as `ClassVar[dict[str, Any]]`: besides being what the project's
    full-typing rule asks for, that is what silences ruff's `RUF012` ("mutable
    default value for class attribute").

### The culprit input: `field`

A **422** already says which input failed, through `loc`. A **409** or a
**401** about the same input did not — so the client re-derived the mapping at
the call site: *"a `CONFLICT` in the signup form means the e-mail, because that
form has only one possible conflict"*. That is knowledge the raiser has and the
caller was guessing.

As of **v0.290.0**, `AppException` models it:

```python
# src/core/exceptions.py
from typing import Any, ClassVar

from tempest_fastapi_sdk import ConflictException


class EmailTakenException(ConflictException):
    """E-mail already registered."""

    code: str = "EMAIL_TAKEN"
    message: str = "This e-mail is already registered."
    field: str | None = "email"
    details_example: ClassVar[dict[str, Any]] = {"email": "ana@example.com"}
```

The envelope gains the key, and nothing else changes:

```json
{
  "detail": "This e-mail is already registered.",
  "code": "EMAIL_TAKEN",
  "details": {},
  "field": "email"
}
```

You can also name it at the raise site when the field depends on the case —
`raise ValidationException("CPF does not match.", field="cpf_cnpj")`. Like
`code`, the class-body form is the introspectable one: it is what
`error_responses()` reads to write the OpenAPI example.

!!! info "Absent, never `null`"
    The key shows up only when the exception names a field. `"field" in body`
    keeps meaning *there is a culprit input* — emitting `null` would force
    every client into a special case.

!!! danger "Invalid credentials name no field"
    Naming `email` on a login 401 confirms the address exists; naming
    `password` confirms the same by omission. That is an account-enumeration
    oracle — the very reason the login message is generic. Leave `field`
    undeclared on that path.

### The warning that catches the silent defect

As of **v0.160.0**, a subclass that declares no `code` of its own — and therefore
inherits a generic SDK one — warns at class creation:

```pycon
>>> class CategoryInUseException(ConflictException):
...     """Category still referenced by services."""
InheritedErrorCodeWarning: src.core.exceptions.CategoryInUseException declares
no `code`, so it inherits the generic ConflictException.code = 'CONFLICT'.
Clients cannot tell it apart from any other 409 response and
`error_responses()` cannot document it. Declare `code = "..."` in the class body.
```

This is a real, silent defect: in a production service one subclass shipped
`code: "CONFLICT"` for **months**, indistinguishable from any other 409 to the
client.

!!! info "When the warning does **not** fire"
    - The subclass declares `code` — the documented path.
    - The subclass declares `message_key` — it already localizes under its own
      key.
    - The inherited `code` is a **domain** one (declared by a project-owned
      ancestor). Specializing `DomainConflictException` is deliberate, not a
      defect.

If the raise-site pattern is deliberate in your project, silence it by category:

```python
import warnings

from tempest_fastapi_sdk.exceptions import InheritedErrorCodeWarning

warnings.filterwarnings("ignore", category=InheritedErrorCodeWarning)
```

### The factory — `not_found_exception(...)` / `conflict_exception(...)`

The class above is ~30 lines that differ from the next aggregate's by
three strings, and its signature carries a trap you cannot guess:
[`BaseRepository`][tempest_fastapi_sdk.BaseRepository] raises the class
it was given as **`exception_class(message=...)`**. An `__init__` taking
only the id — the shape anyone writes first, because the id is what the
*caller* holds — turns **every repository miss into a `TypeError`**: a
500 where the 404 belongs, with nothing pointing at the cause.

```pycon
>>> class BudgetNotFoundException(NotFoundException):
...     code: str = "BUDGET_NOT_FOUND"
...     def __init__(self, budget_id: str) -> None:
...         super().__init__(message=f"Budget {budget_id} not found.")
>>> BudgetNotFoundException(message="Not found.")
TypeError: BudgetNotFoundException.__init__() got an unexpected keyword argument 'message'
```

The factory returns a class that is right in both directions:

```python
# src/core/exceptions.py
from tempest_fastapi_sdk.exceptions import not_found_exception

BudgetNotFoundException = not_found_exception(
    "BUDGET_NOT_FOUND",
    subject="Budget",
    field="budget_id",
)
```

```pycon
>>> BudgetNotFoundException("abc").detail
'Budget abc not found.'
>>> BudgetNotFoundException("abc").details
{'budget_id': 'abc'}
>>> BudgetNotFoundException(message="Not found.").detail
'Not found.'
>>> BudgetNotFoundException(message="Not found.").message
'Not found.'
>>> BudgetNotFoundException.message
'Budget not found.'
>>> BudgetNotFoundException.code, BudgetNotFoundException.__name__
('BUDGET_NOT_FOUND', 'BudgetNotFoundException')
```

On an **instance**, `message` and `detail` answer the same thing: what the
raise site wrote, falling back to the class default when it wrote nothing.
Code that logs or renders a caught exception
(`except AppException as exc: ... exc.message`) reports the real message,
while `error_responses()` still reads the default off the **class**.

`code` lands **in the class body**, so `error_responses()` documents the
exception without instantiating it and `InheritedErrorCodeWarning` never
fires. The class name is derived from the code, so tracebacks stay
readable.

`conflict_exception(...)` is the 409 twin, for the same reason — the
repository's `create_conflict_exception` / `update_conflict_exception`
slots instantiate their classes the same way:

```python
# src/core/exceptions.py
from tempest_fastapi_sdk.exceptions import conflict_exception

EmailTakenException = conflict_exception(
    "EMAIL_TAKEN",
    subject="Email",
    field="email",
    template="{identifier} is already registered.",
)
```

!!! tip "Reach for the factory when the class is only shape"
    Write the subclass by hand when its `__init__` needs logic — building
    `details` from several fields, picking the message from state. When
    it is just "code + subject + field", the factory gives you the same
    thing without the trap.

## Step 2 — `error_responses(*exceptions)`

Now the core. Pass the classes, get the dict FastAPI's `responses=` expects:

```python
# src/api/routers/jobs.py
from uuid import UUID

from fastapi import APIRouter
from tempest_fastapi_sdk.api import error_responses

from src.core.exceptions import (
    CandidateAlreadyExistsException,
    CandidateDoesNotHaveCoinsException,
    CategoryNotFoundException,
    ServiceFullException,
    ServiceNotFoundException,
    ServiceOwnerCannotApplyException,
)
from src.schemas import CandidateResponseSchema

router: APIRouter = APIRouter(prefix="/api/jobs")


@router.post(
    "/{service_id}/candidates",
    status_code=201,
    responses=error_responses(
        ServiceNotFoundException,
        CategoryNotFoundException,
        ServiceOwnerCannotApplyException,
        ServiceFullException,
        CandidateAlreadyExistsException,
        CandidateDoesNotHaveCoinsException,
    ),
)
async def apply_to_service(service_id: UUID) -> CandidateResponseSchema:
    """Apply the authenticated user to a service."""
    raise NotImplementedError
```

Ask OpenAPI again:

```pycon
>>> spec["paths"]["/api/jobs/{service_id}/candidates"]["post"]["responses"].keys()
dict_keys(['201', '400', '403', '404', '409', '422'])
```

All four statuses showed up. And the two 404s stay distinguishable:

```pycon
>>> resp = spec["paths"]["/api/jobs/{service_id}/candidates"]["post"]["responses"]
>>> resp["404"]["description"]
'SERVICE_NOT_FOUND | CATEGORY_NOT_FOUND'
>>> list(resp["404"]["content"]["application/json"]["examples"])
['SERVICE_NOT_FOUND', 'CATEGORY_NOT_FOUND']
>>> resp["404"]["content"]["application/json"]["schema"]
{'$ref': '#/components/schemas/ErrorResponseSchema'}
```

### Why `examples` and not one entry per exception

An OpenAPI restriction: **exactly one response object per status code**. With two
404s on the same endpoint there is no way to emit one entry per exception. So the
helper **groups by status** and distinguishes the codes through `examples`:

```json
{
  "404": {
    "description": "SERVICE_NOT_FOUND | CATEGORY_NOT_FOUND",
    "content": {
      "application/json": {
        "schema": {"$ref": "#/components/schemas/ErrorResponseSchema"},
        "examples": {
          "SERVICE_NOT_FOUND": {
            "summary": "Service does not exist.",
            "value": {"detail": "...", "code": "SERVICE_NOT_FOUND", "details": {}}
          },
          "CATEGORY_NOT_FOUND": {
            "summary": "Category does not exist.",
            "value": {"detail": "...", "code": "CATEGORY_NOT_FOUND", "details": {}}
          }
        }
      }
    }
  }
}
```

Swagger UI and ReDoc render that map as a **selector** — the frontend sees the
codes side by side with each one's payload. ✅

!!! check "No text typed twice"
    `summary` comes from the class `__doc__` (which the project convention
    already requires), and `detail` comes from the class `message` — or from a
    `MessageCatalog`, if you pass one.

!!! note "The rate limiter's 429 is this envelope too (v0.256.0)"
    `RateLimitMiddleware` does not raise `TooManyRequestsException` -- it
    could not: a middleware added through `add_middleware` sits outside
    Starlette's `ExceptionMiddleware`, and an exception raised in it would
    find no handler at all (it would become a 500). It
    **builds** the 429 `JSONResponse` with that same shape.

    What that means for this recipe: document the 429 with
    `error_responses(TooManyRequestsException)` and the real body will match
    the schema. But `tempest openapi-errors --check` will **not** list that
    exception as undocumented or unreachable, because it is never actually
    raised in application code -- the middleware is what produces it.

### `ErrorResponseSchema`

Every entry's `model` is
[`ErrorResponseSchema`](../reference.md), the envelope the SDK's handlers
actually emit:

```python
from typing import Any

from pydantic import Field
from tempest_fastapi_sdk import BaseSchema


class ErrorResponseSchema(BaseSchema):
    """The JSON body the SDK's handlers emit on any failure."""

    detail: str = Field(description="Human-readable message. Localized with a catalog.")
    code: str = Field(description="Stable identifier. Branch on this.")
    details: dict[str, Any] = Field(default_factory=dict)
```

It did not exist before — anyone wanting to declare `responses={409: ...}` by
hand had nothing to point at and had to retype the shape inline on every route.

!!! warning "Branch on `code`, never on `detail`"
    `detail` changes with the request's negotiated locale when a
    `MessageCatalog` is registered. `code` is the stable contract.

### Localizing the examples

By default `error_responses` does **not** localize — it uses the class `message`,
so the generated spec never picks a language implicitly. Pass a catalog when you
want to:

```python
from tempest_fastapi_sdk.api import error_responses
from tempest_fastapi_sdk.exceptions import default_message_catalog

from src.core.exceptions import ServiceNotFoundException


CATALOG = default_message_catalog().merge(
    {
        "pt-BR": {"SERVICE_NOT_FOUND": "Serviço não encontrado"},
        "en-US": {"SERVICE_NOT_FOUND": "Service not found"},
    }
)

responses = error_responses(
    ServiceNotFoundException,
    catalog=CATALOG,
    locale="en-US",
)
```

A partial catalog degrades to the class `message` instead of blanking the
example — the same fallback the runtime handler uses.

### Tweaking the description

```python
from tempest_fastapi_sdk.api import error_responses

from src.core.exceptions import CandidateAlreadyExistsException, ServiceFullException


responses = error_responses(
    ServiceFullException,
    CandidateAlreadyExistsException,
    descriptions={409: "The user cannot apply right now"},
)
```

Unlisted statuses keep the generated `"CODE_A | CODE_B"` summary.

## Step 3 — `@raises(...)` + `TempestAPIRouter`

Same information, written next to the handler instead of inside the route
decorator's argument list:

```python
# src/api/routers/jobs.py
from uuid import UUID

from tempest_fastapi_sdk import TempestAPIRouter
from tempest_fastapi_sdk.api import raises

from src.core.exceptions import (
    CandidateAlreadyExistsException,
    ServiceFullException,
    ServiceNotFoundException,
)
from src.schemas import CandidateResponseSchema

router: TempestAPIRouter = TempestAPIRouter(prefix="/api/jobs")


@router.post("/{service_id}/candidates", status_code=201)
@raises(
    ServiceNotFoundException,
    ServiceFullException,
    CandidateAlreadyExistsException,
)
async def apply_to_service(service_id: UUID) -> CandidateResponseSchema:
    """Apply the authenticated user to a service."""
    raise NotImplementedError
```

`TempestAPIRouter` is a drop-in for `fastapi.APIRouter` — same arguments, same
methods — that expands the tag into `responses=` **before** the route is
constructed. That is why the model reaches `components.schemas` as a real
`$ref`.

```python
from fastapi import APIRouter, FastAPI

router = APIRouter()


app = FastAPI()
app.include_router(router)   # `responses` survives the include
```

!!! warning "Decorator order"
    `@raises` must sit **below** `@router.post`, so it runs first and the route
    decorator receives an already-tagged function.

!!! danger "`@raises` on a plain `APIRouter` is inert"
    The tag is only read by `TempestAPIRouter`. On a bare `fastapi.APIRouter` it
    does nothing — use `responses=error_responses(...)` there.

An explicit `responses=` **wins** per status code, so a hand-written entry always
overrides the generated one:

```python
from fastapi import APIRouter

from tempest_fastapi_sdk.api import raises

from src.core.exceptions import ServiceFullException, ServiceNotFoundException
from src.schemas import CandidateResponseSchema

router = APIRouter()


@router.get("/x", responses={409: {"description": "handwritten"}})
@raises(ServiceFullException, ServiceNotFoundException)
async def read() -> CandidateResponseSchema:
    """The 409 keeps the manual description; the 404 stays generated."""
    raise NotImplementedError
```

!!! question "Why explicit and not automatic?"
    The list is versioned in the diff, `mypy`/the IDE catch a class rename, and
    nothing depends on import-time heuristics. Cost: one line per exception.

## Step 4 — `tempest openapi-errors --check`

The risk of an explicit declaration is that it goes stale. Since the project
convention already requires a `Raises:` section on every docstring, this can be
verified **without runtime magic**:

!!! info "The `tempest` command needs the `[cli]` extra (or `[cli-ops]` on a server)"
    Without either, `tempest` exits with code 2 and prints how to install it.
    In development: `uv add --dev "tempest-fastapi-sdk[cli]"`. Details in
    [Installation → CLI](../installation.md#cli).

```bash
tempest openapi-errors --check
```

The command walks `router → controller → service → repository` with `ast`
(without importing the application), collects each function's exceptions — from
`raise` statements **and** from `Raises:` sections — and compares them against
what each route declared:

```text
src/api/routers/jobs.py:15  POST /{service_id}/candidates
  undocumented: CandidateAlreadyExistsException, ServiceFullException
src/api/routers/jobs.py:25  GET /{service_id}
  unreachable:  ServiceFullException
Found:     2 route(s) with drift — 2 undocumented, 1 unreachable, 0 undefined
Result:    3 problem(s) left — see above; `--fix` repairs what the analysis proves.
```

- **undocumented** — reachable in the flow, absent from the route. The
  documentation hole this recipe fixes.
- **unreachable** — declared on the route, never found in the flow. An inflated
  list documenting an error that cannot happen.
- **undefined** — a name in `error_responses(...)`/`@raises(...)` the file
  neither defines nor imports, with `file:line`. The module fails with
  `NameError` on import, so the application does not even start (#1097).

### Dependencies raise too

FastAPI runs dependencies **before** the handler, and what they raise reaches
the client exactly like a `raise` in the body. The analyzer follows them as
calls:

- `Depends(...)` / `Security(...)` in the handler's parameters — as a default
  (`x: T = Depends(f)`), inside `Annotated[T, Depends(f)]` or through a
  module-level alias (`XDep = Annotated[T, Depends(f)]`), and **their**
  dependencies;
- the route decorator's `dependencies=[...]`;
- the `dependencies=[...]` of the `APIRouter(...)` the route hangs on;
- the `dependencies=[...]` of every `include_router(...)` that mounts that
  router, transitively — by imported name, relative import
  (`from .items import router as items_router`, the `tempest new` shape) or a
  package `__init__` re-export.

A router behind the scaffold's token, and a route behind a capability gate:

```python
# src/api/routers/items.py
from __future__ import annotations

from fastapi import APIRouter, Depends

from src.api.dependencies import require_token
from src.api.dependencies.capabilities import require_items_enabled
from src.schemas import ServiceInfoSchema

router: APIRouter = APIRouter(
    prefix="/items",
    tags=["items"],
    dependencies=[Depends(require_token)],
)


@router.get("/", dependencies=[Depends(require_items_enabled)])
async def list_items() -> ServiceInfoSchema:
    """List items."""
    return ServiceInfoSchema(service="items")
```

```python
# src/api/dependencies/capabilities.py
from __future__ import annotations

from src.core.exceptions import ItemNotFoundException


def require_items_enabled() -> None:
    """Answer 404 while the items capability is off.

    Raises:
        ItemNotFoundException: Always, the capability is off.
    """
    raise ItemNotFoundException("items")
```

No `raise` in the body, and still the route answers 401 and 404:

```text
$ tempest openapi-errors --check --path src
src/api/routers/items.py:19  GET /
  undocumented: ItemNotFoundException, UnauthorizedException
Found:     1 route(s) with drift — 2 undocumented, 0 unreachable, 0 undefined
Result:    2 problem(s) left — see above; `--fix` repairs what the analysis proves.
```

The `UnauthorizedException` comes from inside the SDK: the scaffold's
`require_token` is `make_token_dependency(...)`, and the analyzer knows what the
SDK's auth factories raise (`make_token_dependency`,
`make_bearer_token_dependency`, `make_jwt_user_dependency`,
`make_mfa_required_dependency`, `make_role_dependency`).

Declare wherever you prefer. `responses=error_responses(...)` on the
`APIRouter(...)` or on the `include_router(...)` **counts as a declaration** for
every route under it — it is the same `responses=` FastAPI applies to them in
the OpenAPI:

```python
# src/api/routers/items.py
from __future__ import annotations

from fastapi import APIRouter, Depends
from tempest_fastapi_sdk import UnauthorizedException
from tempest_fastapi_sdk.api import error_responses

from src.api.dependencies import require_token
from src.api.dependencies.capabilities import require_items_enabled
from src.core.exceptions import ItemNotFoundException
from src.schemas import ServiceInfoSchema

router: APIRouter = APIRouter(
    prefix="/items",
    tags=["items"],
    dependencies=[Depends(require_token)],
    responses=error_responses(UnauthorizedException),
)


@router.get(
    "/",
    dependencies=[Depends(require_items_enabled)],
    responses=error_responses(ItemNotFoundException),
)
async def list_items() -> ServiceInfoSchema:
    """List items."""
    return ServiceInfoSchema(service="items")
```

```text
$ tempest openapi-errors --check --path src
No drift — every route documents exactly what it raises (src).
```

!!! note "A router declaration is never `unreachable`"
    A route of the same router that does not reach the 401 is not blamed for
    declaring it: the declaration belongs to the router, and trimming it is not
    one route's call.

!!! tip "`TempestAPIRouter` and subclasses count as routers"
    The `dependencies=` and `responses=` of a `TempestAPIRouter(...)` count
    like those of an `APIRouter(...)`, and so do those of a project class
    deriving from either (`class AppRouter(TempestAPIRouter)`), even in another
    module. Up to 0.349.0 only the `APIRouter` name counted: the
    `TempestAPIRouter` declaration did not cover the routes and its
    dependency's exception was never reported (#735).

!!! info "Fixed in 0.349.0"
    Before, only the handler body was walked. The router above came out with
    no drift at all — with the 401 and the 404 missing from the OpenAPI.

It exits zero when things are in sync, so it doubles as a CI step:

```yaml
# .github/workflows/ci.yml
- name: Errors documented in OpenAPI
  run: uv run tempest openapi-errors --check
```

!!! tip "`tempest check` already runs this step"
    Since 0.349.0 `tempest check` runs the equivalent of
    `openapi-errors --check` between `mypy` and `pytest` (the `openapi-errors`
    step), over `src/` or `app/`. A project with neither skips the step with a
    notice; to switch it off, `check_openapi_errors = false` under
    `[tool.tempest]`. Details in the
    [CLI recipe](cli/quality.md#the-sdks-steps-in-tempest-check).

Options:

| Option | Effect |
| --- | --- |
| `--path DIR` | Directory (or file) to scan. Repeatable. Defaults to `./src` or `./app`. |
| `--check` | Exit non-zero on drift. Without it the report is advisory. |
| `--allow-unreachable` | With `--check`, fail only on `undocumented`. An inflated list stays a warning. |
| `--fix` | Add what is missing, remove the `unreachable` the analysis proves, import or remove the `undefined`. Requires a clean git tree. |
| `--keep-unreachable` | With `--fix`, never remove an `unreachable` (the add-only mode of 1.1). |
| `--dry-run` | With `--fix`, print the diff instead of writing. Runs on a dirty tree. |

!!! warning "It is a guide, not a proof"
    Two known imprecisions, both chosen to **over**-approximate rather than hide
    a hole:

    - **A call with no receiver resolves to module-level functions only.** `f()`
      cannot reach an instance method, so only free functions (imported helpers,
      `@requires` guards) are followed. Before 0.170.2 an `update(UserModel)` —
      SQLAlchemy's `update` — matched any `.update` method in the project, and a
      category route was blamed for a coin pack's 404. `delete`, `insert` and
      `select` collide the same way.
    - **A call with an untyped receiver resolves by name.** `self.svc.get_by_id()`
      resolves through the **type** of `self.svc` when the attribute is
      annotated, and the search stays inside that class's hierarchy. Without an
      annotation it falls back to name resolution: two `get_by_id` methods on
      different classes become one node, so their exceptions merge. That
      inflates the reachable set (possibly clearing a genuine `unreachable`)
      instead of hiding a real hole. Annotating attributes — which the project
      convention already requires — is what buys the precision.
    - **A method inherited from outside the scanned tree is not followed**, with
      one important exception: the classes you **configure** on the base
      constructor. A `not_found_exception=CoinPackNotFoundException` in the
      repository's `super().__init__()` is attributed to the inherited methods
      that really raise it (`get`, `get_by_id`, `resolve`, `delete`,
      `soft_delete`, `restore`), following the
      controller → `service` → `repository` chain. The same holds for the
      `*_conflict_exception` kwargs. Beyond that — an inherited SDK method that
      raises no configured class — no edge is created, so declare what the base
      raises in your `Raises:` section.

        The chain is built from annotated `self.service` / `self.repository`
        **or** from the base's generic parameters: a pass-through layer like
        `class CategoryService(BaseService[CategoryRepository, Resp])` has no
        `__init__` to read, and the subscript is its only statement of what it
        delegates to. Along that chain, a layer that **overrides** the method —
        a repository whose `delete` translates an `IntegrityError` into a domain
        409 — is walked like any other function, not merely consulted for
        configuration. Both fixed in 0.170.1.
    - **Dynamic raises are invisible.** `raise EXCEPTION_MAP[key]` cannot be
      resolved statically — and it marks the route's analysis incomplete,
      which keeps `--fix` from removing the route's `unreachable`.

    Both blind spots are covered by declaring the exception in the function's
    `Raises:` section — which the project convention already requires, and which
    the analyzer reads.

!!! tip "Point `--path` at the whole tree"
    Reachability is limited to what was scanned. Scanning only the router file
    leaves the service calls unresolved, and **every** declaration starts looking
    `unreachable`.

Call-graph analysis stays out of the runtime on purpose: it is far too fragile to
drive a response schema in production, but perfectly acceptable in a check that
exits non-zero.

## Step 5 — `--fix` writes the declarations for you

On an existing project step 4 usually points at dozens of routes. Retyping by
hand what the analyzer already knows is mechanical work — `--fix` does the
Exception → route mapping and writes the result:

```bash
tempest openapi-errors --fix --dry-run   # look at the diff first
tempest openapi-errors --fix             # write
```

On a route that declares nothing yet it injects the parameter and the imports:

```diff
+from tempest_fastapi_sdk.api import error_responses
+
+from src.core.exceptions import CandidateAlreadyExistsException, ServiceFullException

-@router.post("/{service_id}/candidates", status_code=201)
+@router.post(
+    "/{service_id}/candidates",
+    status_code=201,
+    responses=error_responses(
+        CandidateAlreadyExistsException, ServiceFullException
+    ),
+)
 async def apply_to_service(service_id: str) -> CandidateResponseSchema:
```

On a route that already declares some of them it **appends** to what is there —
the original order is preserved:

```diff
-    responses=error_responses(ServiceNotFoundException),
+    responses=error_responses(ServiceNotFoundException, ServiceFullException),
```

An existing `@raises(...)` is extended in place too. A route that declares
nothing, though, always gets `error_responses`, never `@raises`: `@raises` is
only read by `TempestAPIRouter`, so injecting it into a project on a plain
`APIRouter` would produce a decorator that silently does nothing — the worst
possible outcome for a tool that exists to close a documentation gap. An
existing `@raises` proves the project opted into that style, so there it is
honored.

!!! check "The import comes from the package, into the block already there"
    An exception defined in `src/core/exceptions/bad_request.py` and
    re-exported by `src/core/exceptions/__init__.py` is imported from
    `src.core.exceptions` — the shallowest package whose `__init__` imports
    it or lists it in `__all__` — never from the submodule, which the
    `lint-layers` `IMP002` check would report. When the file already has
    `from src.core.exceptions import (...)`, the name joins that block
    instead of opening another `from`. An exception no `__init__`
    re-exports still comes from the module that defines it. Fixed in
    0.349.0.

### The three guarantees

!!! check "It removes only what a complete analysis proves"
    An `unreachable` name leaves the decorator only when **every** call and
    `raise` on the route's flow was resolved. A route reaching a dynamic site
    — `HANDLERS[key]()`, a callable received as a parameter, `self.x()` on an
    attribute holding a callable, `raise error` of a variable — keeps the name,
    reported as `kept (incomplete analysis: <call>)`. A name in a `Raises:` on
    the flow counts as reachable. The import goes too only when nothing else
    in the file uses the name. A decorator losing its last name becomes
    `error_responses()`, still valid. `--keep-unreachable` turns removal off
    (#1097).

    On a router with all three categories, the output ends with:

    ```text
      = src/api/routers/jobs.py  DELETE /{service_id}  kept (incomplete analysis: HOOKS[event]()): ServiceFullException
      ~ src/api/routers/jobs.py (2 route(s))
    Wrote 1 file(s). Review with `git diff`, undo with `git checkout -- .`.
    Fixed:     1 undocumented added, 1 unreachable removed, 1 undefined imported
    Remaining: 1 unreachable kept (incomplete analysis), 0 unresolved
    Result:    1 problem(s) left — see above.
    ```

    Green only when nothing is left (`No drift — ...`), and the exit code
    follows `Result:` — `1` here, on `--dry-run` too (under
    `--allow-unreachable`, a kept `unreachable` is a warning and exits `0`). An `undefined` name that
    resolves nowhere leaves the decorator: the file never keeps a bare name.
    Every rewritten file is parsed and re-checked before it is written
    (`tests/cli/test_openapi_fix_complete.py`).

!!! check "Edits anchored on the AST"
    Every insertion is positioned at the closing parenthesis of a call node, not
    by a regex. Nothing depends on how the decorator happens to be formatted,
    and the rest of the file — comments, layout — is untouched.

    The separating comma is derived from the code itself, via `tokenize`: a
    decorator wrapped over several lines carries a **trailing comma** (the shape
    `ruff format` produces), and prefixing another comma there would emit `,,` —
    a `SyntaxError`. Tokenizing is what makes the check trustworthy: a `,` or a
    `#` inside a string literal (`description="a, b"`) is a token of its own, so
    scanning raw text backwards would go wrong. Fixed in 0.168.3.

    The result goes through `ruff check --select I --fix` and `ruff format`
    with **your project's config** (the temporary file sits next to the file
    being rewritten, and ruff resolves settings walking up the tree), so a new
    import lands sorted and what the command writes passes your own CI's
    `ruff format --check`.

!!! note "With no ruff, it says so instead of pretending"
    Ruff is looked up on `PATH`, as `python -m ruff` and through `uv run ruff`,
    each candidate probed with `--version`. With none, the write still happens
    (the splice is already valid Python) and the command prints
    `note: no working ruff found, ...` telling you to run `tempest fix` after.

!!! check "A clean git tree is required"
    With a clean tree, `git diff` is the review and `git checkout` is the undo —
    the real safety net for a tool that edits code you wrote. With pending
    changes the command exits 1 with
    `error: the working tree has uncommitted changes. ...`.

    `--dry-run` is read-only, so it runs on a dirty tree without complaining.

!!! check "An SDK exception comes from `tempest_fastapi_sdk.exceptions`"
    A route raising `ConflictException` (the `BaseRepository` default),
    `FileTooLargeException`, `InvalidFileTypeException` or any other exception
    class in the `__all__` of `tempest_fastapi_sdk.exceptions` gets
    `from tempest_fastapi_sdk.exceptions import ...` — the public package, not
    the submodule defining the class —, or the name joins the block from that
    package the file already has. When the project defines a class with the
    same name, the project's wins, even when it is defined in two files (then
    the name stays unresolved instead of becoming the SDK's by guess). Fixed in
    #1094 — before, the name was written into the decorator without an import
    and the router failed with `NameError`
    (`tests/cli/test_openapi_fix_sdk_exceptions.py`).

!!! warning "An exception it cannot import is not written"
    A name not in the file, not a project class defined in a single file under
    the scanned root and not in `tempest_fastapi_sdk.exceptions` would need a
    guessed import. It stays **out** of the decorator (the route's other names
    go in), the route keeps its drift and the command exits **1** — on
    `--dry-run` too:

    ```text
      ! src/api/routers/legal.py: could not import DuplicateSlugException — left out of the declaration; import and declare it by hand.
    Fixed:     0 undocumented added, 0 unreachable removed, 0 undefined imported
    Remaining: 0 unreachable kept (incomplete analysis), 1 unresolved
    Result:    1 problem(s) left — see above.
    ```

Run `--check` afterwards: the second pass should report no drift.

## Recap

1. **Declare `code` in the class body.** It is the only introspectable form, and
   `InheritedErrorCodeWarning` tells you when you forget.
2. **`error_responses(*exceptions)`** builds `responses=` grouped by status, with
   the codes in an `examples` map and the body pointing at
   `ErrorResponseSchema`.
3. **`@raises(...)` + `TempestAPIRouter`** say the same thing next to the
   handler, without repeating the parameter.
4. **`tempest openapi-errors --check`** compares declaration against flow in both
   directions and doubles as a CI gate.
5. **`tempest openapi-errors --fix`** writes what is missing, removes the
   `unreachable` a complete analysis proves and repairs the `undefined` — with
   `--dry-run` to see the diff first, and requiring a clean git tree so
   `git checkout` is the undo.

With steps 1 and 2 `openapi.json` becomes the single source of truth, and the
generated client ships with the codes. 🎉
