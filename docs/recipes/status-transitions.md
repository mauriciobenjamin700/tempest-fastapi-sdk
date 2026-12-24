---
description: "StatusTransitions: declare numa tabela as mudanças de status permitidas, confira antes de gravar e responda quais são as próximas."
---

# Transições de status

Pedido, convite, consulta, pagamento: quase toda entidade tem um status, e nem
toda mudança vale. Sem uma tabela, a regra vira um `if` em cada service, e um
deles esquece um caso.

`StatusTransitions` guarda a tabela e faz a conferência. Só isso: não há motor
de workflow nem efeito colateral.

!!! info "De onde vem"
    A classe é definida no `tempest-common` e reexportada em
    `tempest_fastapi_sdk.core`, no pacote base. A recusa sai como
    `InvalidStatusTransitionException`, que o FastAPI responde com `409`.

## O primeiro exemplo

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

- `ensure` devolve o **novo status**, pronto para gravar, ou levanta.
- Vale o membro do enum ou o valor que veio do banco (`"pending"`).
- Status fora da tabela (`SHIPPED`, `CANCELED`) não tem saída: é terminal.
- Repetir o status (`paid` para `paid`) também é recusado. Se for permitido,
  ponha o status na própria lista.

!!! warning "Valor que o enum não tem"
    `ensure("perdido", "paid")` levanta `ValueError`, não a exceção de
    transição. A tabela não tem o que dizer sobre um status que não existe.

## O que a tela pode oferecer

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

`allowed_from` segue a ordem em que o enum declara os membros, então os botões
não trocam de lugar.

## A exceção do seu domínio

Passe `exception=` para que a recusa saia com o seu código e a sua mensagem:

```python
from tempest_fastapi_sdk import ConflictException
from tempest_fastapi_sdk.core import BaseStrEnum, StatusTransitions


class OrderStatusEnum(BaseStrEnum):
    PENDING = "pending"
    PAID = "paid"


class OrderStatusException(ConflictException):
    message: str = "O pedido não pode mudar para este status"
    code: str = "ORDER_STATUS"


ORDER_FLOW: StatusTransitions[OrderStatusEnum] = StatusTransitions(
    {OrderStatusEnum.PENDING: {OrderStatusEnum.PAID}},
    exception=OrderStatusException,
)

try:
    ORDER_FLOW.ensure("paid", "pending")
except OrderStatusException as error:
    print(error.code, error.message)  # ORDER_STATUS O pedido não pode mudar para este status
    print(error.details["allowed"])  # []
```

Toda subclasse de `AppException` serve. Uma função também, chamada com
`(message, code=None, details=...)`.

!!! note "Duas requisições ao mesmo tempo"
    A conferência olha o status que você leu. Se duas requisições leem
    `pending` juntas, as duas passam. Leia a linha com lock, ou grave com o
    status antigo no `WHERE`.

## Recapitulando

- A tabela vive no nível do módulo, uma por entidade.
- `ensure` confere e devolve o novo status; `allowed_from`, `allows` e
  `is_terminal` respondem à tela.
- A recusa é um `409` com `current`, `target` e `allowed` em `details`.
