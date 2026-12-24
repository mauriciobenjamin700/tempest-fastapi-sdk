---
description: "StatusTransitions: declare the allowed status changes in a table, check them before writing and answer which ones come next."
---

# Status transitions

An order, an invitation, an appointment, a payment: almost every entity has a
status, and not every change is valid. Without a table, the rule becomes an
`if` in each service, and one of them forgets a case.

`StatusTransitions` holds the table and does the check. Nothing else: there is
no workflow engine and no side effect.

!!! info "Where it comes from"
    The class is defined in `tempest-common` and re-exported in
    `tempest_fastapi_sdk.core`, in the base package. The refusal is an
    `InvalidStatusTransitionException`, which FastAPI answers with `409`.

## The first example

```python
from tempest_fastapi_sdk.core import BaseStrEnum, StatusTransitions
from tempest_fastapi_sdk.exceptions import InvalidStatusTransitionException


class OrderStatusEnum(BaseStrEnum):
    PENDING = "pending"
    PAID = "paid"
    SHIPPED = "shipped"
    CANCELED = "canceled"


ORDER_FLOW: StatusTransitions[OrderStatusEnum] = StatusTransitions(
    {
        OrderStatusEnum.PENDING: {OrderStatusEnum.PAID, OrderStatusEnum.CANCELED},
        OrderStatusEnum.PAID: {OrderStatusEnum.SHIPPED},
    }
)

print(repr(ORDER_FLOW.ensure("pending", "paid")))  # <OrderStatusEnum.PAID: 'paid'>

try:
    ORDER_FLOW.ensure("pending", "shipped")
except InvalidStatusTransitionException as error:
    print(error.status_code, error.code)  # 409 INVALID_STATUS_TRANSITION
    print(error.details)  # {'current': 'pending', 'target': 'shipped', 'allowed': ['paid', 'canceled']}
```

- `ensure` returns the **new status**, ready to be stored, or raises.
- It takes the enum member or the value that came from the database
  (`"pending"`).
- A status left out of the table (`SHIPPED`, `CANCELED`) has no way out: it is
  terminal.
- Repeating the status (`paid` to `paid`) is refused too. If it is allowed, put
  the status in its own list.

!!! warning "A value the enum does not have"
    `ensure("lost", "paid")` raises `ValueError`, not the transition
    exception. The table has nothing to say about a status that does not
    exist.

## What the screen may offer

```python
from tempest_fastapi_sdk.core import BaseStrEnum, StatusTransitions


class OrderStatusEnum(BaseStrEnum):
    PENDING = "pending"
    PAID = "paid"
    CANCELED = "canceled"


ORDER_FLOW: StatusTransitions[OrderStatusEnum] = StatusTransitions(
    {OrderStatusEnum.PENDING: {OrderStatusEnum.CANCELED, OrderStatusEnum.PAID}}
)

print([status.value for status in ORDER_FLOW.allowed_from("pending")])  # ['paid', 'canceled']
print(ORDER_FLOW.allowed_from("paid"))  # []
print(ORDER_FLOW.allows("paid", "pending"))  # False
print(ORDER_FLOW.is_terminal("paid"))  # True
```

`allowed_from` follows the order in which the enum declares its members, so
the buttons do not move around.

## The exception of your domain

Pass `exception=` for the refusal to carry your code and your message:

```python
from tempest_fastapi_sdk import ConflictException
from tempest_fastapi_sdk.core import BaseStrEnum, StatusTransitions


class OrderStatusEnum(BaseStrEnum):
    PENDING = "pending"
    PAID = "paid"


class OrderStatusException(ConflictException):
    message: str = "The order cannot change to this status"
    code: str = "ORDER_STATUS"


ORDER_FLOW: StatusTransitions[OrderStatusEnum] = StatusTransitions(
    {OrderStatusEnum.PENDING: {OrderStatusEnum.PAID}},
    exception=OrderStatusException,
)

try:
    ORDER_FLOW.ensure("paid", "pending")
except OrderStatusException as error:
    print(error.code, error.message)  # ORDER_STATUS The order cannot change to this status
    print(error.details["allowed"])  # []
```

Any `AppException` subclass works. So does a function, called with
`(message, code=None, details=...)`.

!!! note "Two requests at the same time"
    The check looks at the status you read. If two requests read `pending`
    together, both pass. Read the row with a lock, or write with the old
    status in the `WHERE`.

## Recap

- The table lives at module level, one per entity.
- `ensure` checks and returns the new status; `allowed_from`, `allows` and
  `is_terminal` answer the screen.
- The refusal is a `409` with `current`, `target` and `allowed` in `details`.
