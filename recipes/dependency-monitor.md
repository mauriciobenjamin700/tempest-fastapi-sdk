# Vigia de dependências (`DependencyMonitor`)

A [readiness](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/http/bootstrap.md#liveness-e-readiness) só roda os checks quando
alguém chama a rota. Num serviço sem orquestrador ninguém chama, e quem avisa que
o Redis caiu é o usuário.

O `DependencyMonitor` roda os mesmos checks sozinho, dentro do processo, e
registra só a **mudança**: uma linha quando a dependência cai, outra quando
volta.

!!! info "Instalação"
    Faz parte do pacote base, sem extra opcional.

## O primeiro vigia

Dê um nome a cada check e abra o vigia com `async with`:

```python
import asyncio
import logging

from tempest_fastapi_sdk.core import DependencyMonitor

logging.basicConfig(format="%(levelname)s %(message)s")

redis_is_up: bool = True


async def redis_check() -> bool:
    """O seu `redis.health_check`, com a queda simulada."""
    return redis_is_up


async def main() -> None:
    global redis_is_up
    async with DependencyMonitor({"redis": redis_check}, interval_s=0.1):
        await asyncio.sleep(0.25)
        redis_is_up = False
        await asyncio.sleep(0.55)
        redis_is_up = True
        await asyncio.sleep(0.25)


asyncio.run(main())
```

A saída:

```text
CRITICAL dependency 'redis' is down: the check reported it unhealthy
WARNING dependency 'redis' is back after 0.5s
```

O Redis ficou fora por cinco verificações, e saíram duas linhas.

## No lifespan do serviço

Dê ao vigia o mesmo dicionário de `checks` da readiness, e ligue-o **depois** de
abrir as conexões:

```python title="src/api/app.py"
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.api import make_health_router
from tempest_fastapi_sdk.cache import AsyncRedisManager
from tempest_fastapi_sdk.core import DependencyCheck, DependencyMonitor
from tempest_fastapi_sdk.db import AsyncDatabaseManager

db = AsyncDatabaseManager("sqlite+aiosqlite:///./app.db")
redis = AsyncRedisManager("redis://localhost:6379/0")
checks: dict[str, DependencyCheck] = {
    "database": db.health_check,
    "redis": redis.health_check,
}


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Abre as conexões, e só então liga o vigia."""
    async with db.lifespan(), redis.lifespan(), DependencyMonitor(checks):
        yield


app = FastAPI(lifespan=lifespan)
app.include_router(make_health_router(checks=checks))
```

Na parada a ordem se inverte: o vigia para primeiro, e o fim do serviço não
aparece no log como queda.

Num worker, sem lifespan, use `monitor.start()` e `await monitor.stop()`. Os dois
podem ser chamados mais de uma vez.

!!! tip "Por que não uma task agendada"
    Um vigia que depende da fila não consegue avisar que a fila caiu. Por isso ele
    é uma task do próprio processo, e cada processo tem o seu: com quatro workers,
    uma queda são quatro linhas.

## O que ele aguenta

Uma dependência com problema raramente responde "não": ela demora, ou levanta uma
exceção.

- **Um check lento só atrapalha a si mesmo.** Os checks rodam em paralelo. O que
  não responde em `timeout_s` é cancelado e conta como queda só dele.
- **Dependência fora no boot aparece.** A primeira verificação é imediata.
- **Falha não encerra o vigia.** Um check, um callback ou um logger que levanta
  exceção não impede a próxima verificação.
- **A linha não leva a mensagem da exceção**, que pode ter a DSN com a senha. Ela
  diz o tipo: `the check raised ConnectionRefusedError`.

!!! warning "Check que bloqueia o event loop não é cortado"
    O cancelamento só age num `await`. Um driver síncrono ou um `time.sleep` trava
    o processo inteiro, e o vigia junto. Rode esse tipo de chamada com
    `asyncio.to_thread`.

!!! note "O Redis escreve também a linha dele"
    `AsyncRedisManager.health_check` registra `Redis health check failed` em
    `WARNING` cada vez que o `PING` falha, na readiness e aqui. Para ficar só com
    a mudança, suba o nível daquele logger:
    `logging.getLogger("tempest_common.cache.redis_manager").setLevel(logging.ERROR)`.

## Agir quando a dependência cai

Use `on_down` e `on_up` para fazer algo além do log. Cada um recebe um
`DependencyChange` e pode ser síncrono ou async:

```python
import asyncio

from tempest_fastapi_sdk.core import DependencyChange, DependencyMonitor

database_is_up: bool = False


async def database_check() -> bool:
    """O seu `db.health_check`: aqui, o banco recusa a conexão."""
    if not database_is_up:
        raise ConnectionRefusedError("postgresql://app:senha@db/app")
    return True


async def tell_the_team(change: DependencyChange) -> None:
    """Mande para o chat da equipe, no lugar do `print`."""
    if change.is_up:
        print(f"{change.name} voltou depois de {change.down_for_s:.1f}s")
    else:
        print(f"{change.name} caiu: {change.reason}")


async def main() -> None:
    global database_is_up
    monitor = DependencyMonitor(
        {"database": database_check},
        interval_s=0.1,
        on_down=tell_the_team,
        on_up=tell_the_team,
    )
    async with monitor:
        await asyncio.sleep(0.25)
        database_is_up = True
        await asyncio.sleep(0.25)


asyncio.run(main())
```

A saída do `print`:

```text
database caiu: the check raised ConnectionRefusedError
database voltou depois de 0.3s
```

O `DependencyChange` não carrega a exceção nem a mensagem dela, então pode ir
para um chat ou um e-mail do jeito que chega.

Para mandar e-mail aos admins, o callback já vem pronto: veja
[Alertas de falha crítica](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/alerts.md#dependencia-fora-alerta-na-queda-e-na-volta).

## Parâmetros

| Parâmetro | Default | O que faz |
| --- | --- | --- |
| `checks` | — | Os checks, por nome. Os mesmos do `make_health_router`. |
| `interval_s` | `60.0` | Segundos entre o fim de uma verificação e a próxima. |
| `timeout_s` | `3.0` | Segundos que cada check tem para responder. |
| `on_down` | `None` | Chamado quando uma dependência cai. |
| `on_up` | `None` | Chamado quando ela volta. |
| `callback_timeout_s` | `30.0` | Segundos que cada callback tem para terminar. A próxima verificação espera por ele. |
| `logger` | `tempest.dependency_monitor` | Logger que recebe as linhas. |

## Recapitulando

- `DependencyMonitor(checks)` avisa a queda e a volta, uma vez cada, sem ninguém
  chamar a rota de saúde.
- No lifespan, ele abre depois das conexões e fecha antes delas.
- `on_down` e `on_up` recebem um `DependencyChange`, sem mensagem de exceção.

Veja também: [Liveness e readiness](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/http/bootstrap.md#liveness-e-readiness),
[Alertas de falha crítica](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/alerts.md) e
[Atraso do event loop](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/loop-lag.md).
