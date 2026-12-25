---
description: "Use para avisar os admins por e-mail no 5xx da API, no crash do app, na task ou consumidor que falhou de vez e no banco ou Redis que caiu; com deduplicação, teto e redação."
---

# Alertas de falha crítica: o admin fica sabendo antes do usuário reclamar

A API respondeu `500` às três da manhã. O log tem o traceback, mas ninguém
lê log às três da manhã. Você descobre de manhã, pelo suporte.

Esta receita faz o `500` (e o crash que o app reporta, e a task que falhou de
vez no worker) chegar por e-mail a quem precisa saber, **uma vez por defeito**, sem inundar a caixa no meio de
um incidente.

## O que você vai construir

Três peças, cada uma trocável:

| Peça | O que faz |
| --- | --- |
| `AlertNotifier` | Decide se o alerta sai: um por defeito por janela, teto por janela para cada origem (API, app, task, consumidor), nunca levanta exceção. |
| `EmailAlertChannel` | Entrega em texto puro por qualquer mailer com `send(to, subject, body)` — o `EmailUtils` serve como está. |
| `static_recipients` / `admin_recipients` | Dizem para quem: a lista do `.env` ou os admins ativos da tabela de usuários. |

```python
from tempest_fastapi_sdk.alerts import (
    AlertNotifier,
    EmailAlertChannel,
    admin_recipients,
    make_server_error_alert,
    static_recipients,
)
```

Nenhum extra novo: o canal usa o `EmailUtils`, que vem do `[email]` que você
já instala para mandar e-mail.

## Configuração

Junte `AlertSettings` às suas settings:

```python
from tempest_fastapi_sdk.settings import AlertSettings, BaseAppSettings, EmailSettings


class Settings(AlertSettings, EmailSettings, BaseAppSettings):
    pass
```

```dotenv
ALERT_ENABLED=true
ALERT_EMAILS=["ops@example.com", "oncall@example.com"]
ALERT_WINDOW_SECONDS=900
ALERT_MAX_PER_WINDOW=20
ALERT_SUBJECT_PREFIX=[ALERTA]
ALERT_APP_MIN_SEVERITY=fatal
```

| Variável | Default | O que controla |
| --- | --- | --- |
| `ALERT_ENABLED` | `false` | Liga tudo. Ligado sem destinatário (`ALERT_EMAILS` vazio e sem `admin_recipients`), o alerta é descartado com um `WARNING` no log `tempest_common.alerts` — nada mais. Desligado, toda chamada é no-op e `disabled_integrations()` lista `"alerts"`. |
| `ALERT_EMAILS` | `[]` | Destinatários fixos. |
| `ALERT_WINDOW_SECONDS` | `900` | Depois de um alerta, o mesmo defeito fica quieto por esse tempo. |
| `ALERT_MAX_PER_WINDOW` | `20` | Teto de e-mails por janela somando todos os defeitos de uma origem (API e app contam separado). |
| `ALERT_SUBJECT_PREFIX` | `[ALERT]` | Começo de todo assunto, para filtro de e-mail. |
| `ALERT_APP_MIN_SEVERITY` | `fatal` | Menor gravidade de relato do app que alerta. |

!!! warning "`ALERT_EMAILS` é uma lista JSON"
    Mesmo formato do `CORS_ORIGINS`. `ALERT_EMAILS=ops@example.com,oncall@example.com`
    **não** vira duas entradas: o pydantic-settings recusa o valor no boot com
    `SettingsError: error parsing value for field "ALERT_EMAILS"`.

## API: alerta em todo 5xx

`register_exception_handlers` já tem o gancho `on_server_error`, que roda
**depois** que a resposta saiu. `make_server_error_alert` é o callback pronto:

```python
from fastapi import FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.utils import EmailUtils
from tempest_fastapi_sdk.alerts import (
    AlertNotifier,
    EmailAlertChannel,
    make_server_error_alert,
    static_recipients,
)
from tempest_fastapi_sdk.settings import AlertSettings, BaseAppSettings, EmailSettings


class Settings(AlertSettings, EmailSettings, BaseAppSettings):
    pass


settings = Settings()
mailer = EmailUtils(**settings.email_kwargs())
notifier = AlertNotifier(
    EmailAlertChannel(mailer, **settings.email_alert_kwargs()),
    static_recipients(settings.ALERT_EMAILS),
    **settings.alert_kwargs(),
    environment="production",
)

app = FastAPI()
register_exception_handlers(app, on_server_error=make_server_error_alert(notifier))
```

Três `GET /orders/1`, `/orders/2`, `/orders/3` que estouram o mesmo
`RuntimeError` geram **um** e-mail. Este é o que saiu, capturado com o
`FakeEmailUtils` (aqui o traceback foi encurtado e os caminhos, que no e-mail
são absolutos, foram abreviados):

```text
Assunto: [ALERT] [production] 500 GET /orders/{order_id}: RuntimeError

500 GET /orders/{order_id}: RuntimeError

pricing failed for [REDACTED] token=[REDACTED]

source: api_server_error
environment: production
occurred_at: 2026-12-04T15:53:46.830313+00:00
status: 500
method: GET
route: /orders/{order_id}
exception: RuntimeError
request_id: 715fc7fe-a9f7-4dd4-9873-de773cb32751
fingerprint: cae7186ca235925a

traceback (innermost last):
  ...
  .../fastapi/routing.py:381 in run_endpoint_function
  .../orders.py:17 in read_order
```

A mensagem original era `pricing failed for ana@example.com token=s3cr3t`.

### Só o 500, não o 503 de manutenção

Por padrão alerta todo 5xx que os handlers relatam, inclusive um
`HTTPException(503)` deliberado. Para ficar só no erro inesperado:

```python
from tempest_fastapi_sdk.alerts import AlertNotifier, make_server_error_alert
from tempest_fastapi_sdk.api.handlers import ServerErrorCallback


def only_500(notifier: AlertNotifier) -> ServerErrorCallback:
    return make_server_error_alert(notifier, statuses={500})
```

## App: alerta no crash

O `AppErrorService` recebe o mesmo notifier. O relato tem agora um campo
`severity` (`info`, `warning`, `error`, `fatal`; default `error`), e só o que
está em `ALERT_APP_MIN_SEVERITY` ou acima vira e-mail:

```python
from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.alerts import AlertNotifier
from tempest_fastapi_sdk.app_errors import (
    AppErrorService,
    AppErrorSeverityEnum,
    make_app_error_model,
)

AppErrorModel = make_app_error_model()


def make_service_factory(
    notifier: AlertNotifier, minimum: AppErrorSeverityEnum
) -> Callable[[AsyncSession], AppErrorService]:
    def service_factory(session: AsyncSession) -> AppErrorService:
        return AppErrorService(
            BaseRepository(session, model=AppErrorModel),
            notifier=notifier,
            alert_min_severity=minimum,
        )

    return service_factory
```

O app manda a gravidade no corpo do `POST`:

```json
{"code": "CHECKOUT_CRASH", "message": "NullPointerException at Cart.total", "severity": "fatal", "platform": "android", "app_version": "2.1.0"}
```

O serviço agenda o e-mail com `AlertNotifier.dispatch` e responde sem
esperar o SMTP: o app que acabou de quebrar não fica pendurado no envio.
O assunto fica `[ALERT] App fatal on android 2.1.0: CHECKOUT_CRASH`, e o corpo
leva o `report_id` para você abrir o relato completo na listagem. O `code` vem
do cliente, então o assunto colapsa toda sequência de espaço em branco —
`\r` e `\n` inclusive — num espaço só: um `code` `E\r\nBcc: x@evil.test`
vira o assunto `[ALERT] App fatal on android 2.1.0: E Bcc: x@evil.test`, numa
linha, e o e-mail sai.

!!! warning "A gravidade vem do cliente"
    O `POST` é público. Quem quiser pode mandar `fatal` — por isso todo alerta
    do app passa pela deduplicação e pelo teto da janela, e um atacante não
    passa de `ALERT_MAX_PER_WINDOW` e-mails por janela. O teto é contado **por
    origem**: relatos forjados com `code` variado gastam a cota do app, não a
    da API, e o próximo `500` real continua saindo (teste:
    `test_app_flood_cannot_silence_an_api_alert`).

!!! note "Migração"
    A tabela ganhou a coluna `severity` (`String(20)`, nullable, indexada,
    `server_default='error'`). Gere a migração com o Alembic; as linhas que
    já existem recebem `error` pelo próprio `server_default`.

## Worker: alerta na task e no consumidor

O `500` acontece no request; boa parte da falha de verdade acontece no
worker — o relay do outbox, o pipeline de IA, a varredura da madrugada, o
consumidor de evento. A task do TaskIQ que esgota as tentativas cai no
`DeadLetterSink` do `TaskQueue.dead_letter`, e o consumidor do FastStream que
falha de vez cai no do `MessageBroker.dead_letter`. O `AlertingDeadLetterSink`
é um `DeadLetterSink` que manda o alerta **e** repassa para o sink que grava:

```python
from tempest_fastapi_sdk.alerts import (
    AlertingDeadLetterSink,
    AlertNotifier,
    AlertSourceEnum,
)
from tempest_fastapi_sdk.db import AsyncDatabaseManager
from tempest_fastapi_sdk.queue import MessageBroker
from tempest_fastapi_sdk.tasks import (
    DbDeadLetterSink,
    TaskQueue,
    make_dead_letter_model,
)

DeadLetterModel = make_dead_letter_model()


def wire_worker_alerts(
    tq: TaskQueue,
    mq: MessageBroker,
    db: AsyncDatabaseManager,
    notifier: AlertNotifier,
) -> None:
    tq.dead_letter(
        AlertingDeadLetterSink(
            notifier,
            source=AlertSourceEnum.TASK_FAILURE,
            inner=DbDeadLetterSink(db, DeadLetterModel),
        )
    )
    mq.dead_letter(
        AlertingDeadLetterSink(
            notifier,
            source=AlertSourceEnum.CONSUMER_FAILURE,
            inner=DbDeadLetterSink(db, DeadLetterModel, store_arguments=False),
        )
    )
```

Uma task `essays:grade` que levanta `RuntimeError(f"falhou para {email} token=abc123")`
três vezes na mesma janela grava três linhas e manda **um** e-mail (trecho):

```text
[ALERT] [prod] Task essays:grade failed: RuntimeError

falhou para [REDACTED] token=[REDACTED]

source: task_failure
environment: prod
task_name: essays:grade
task_id: 70e0c647b2424fe6856ea92ab1fd2831
retries: 1
exception: RuntimeError
```

seguido do traceback em `arquivo:linha in função`. No consumidor o assunto é
`Consumer <canal> failed: <Tipo>`, e o corpo leva `channel` e `message_id` no
lugar de `task_name` e `task_id`.

O e-mail **nunca** leva os `args`/`kwargs` da task nem o corpo da mensagem,
pela mesma regra que deixa header, query e corpo fora do alerta da API: são
dado do usuário, não da falha. Os `ALERT_*` que você já configurou valem para
as quatro origens; nenhuma variável nova.

Os dois passos não se derrubam. Se o banco recusar a linha, o alerta sai
mesmo assim e a exceção do `inner` é relançada depois, para o worker logar
como sempre logou. Se o SMTP cair, a linha já está gravada e nada é
relançado. Sem `inner=`, o sink só alerta.

!!! tip "Alerta sem guardar o conteúdo"
    O `DbDeadLetterSink` redige a mensagem e grava o traceback por padrão, e
    `store_arguments=False` tira os argumentos da linha — o caminho para
    serviço com LGPD está em
    [Confiabilidade das tarefas](queue-tasks/tasks-reliability.md#painel-de-dead-letter-no-admin).

## Dependência fora: alerta na queda e na volta

O [`DependencyMonitor`](dependency-monitor.md) percebe
que o banco ou o Redis caiu sem ninguém chamar o serviço. O
`make_dependency_alert` é o callback que transforma a queda, e a volta, em e-mail:

```python
from tempest_fastapi_sdk.alerts import (
    AlertNotifier,
    EmailAlertChannel,
    make_dependency_alert,
    static_recipients,
)
from tempest_fastapi_sdk.core import DependencyCheck, DependencyMonitor
from tempest_fastapi_sdk.settings import AlertSettings, BaseAppSettings, EmailSettings
from tempest_fastapi_sdk.utils import EmailUtils


class Settings(AlertSettings, EmailSettings, BaseAppSettings):
    pass


def build_monitor(
    checks: dict[str, DependencyCheck],
    settings: Settings,
) -> DependencyMonitor:
    """Monta o vigia que avisa por e-mail."""
    notifier = AlertNotifier(
        EmailAlertChannel(
            EmailUtils(**settings.email_kwargs()),
            **settings.email_alert_kwargs(),
        ),
        static_recipients(settings.ALERT_EMAILS),
        **settings.alert_kwargs(),
        environment="production",
    )
    alert = make_dependency_alert(notifier)
    return DependencyMonitor(checks, on_down=alert, on_up=alert)
```

O e-mail da queda, capturado com o `FakeEmailUtils`:

```text
Assunto: [ALERT] [production] Dependency database is down

Dependency database is down

the check did not finish within 3s

source: api_server_error
environment: production
occurred_at: 2026-12-25T01:30:13.290614+00:00
dependency: database
state: down
fingerprint: 6d0e37cbd8e63509
```

Três cuidados:

- **Um `AlertNotifier` só para o vigia.** Um banco fora derruba muitas rotas de
  uma vez, e os alertas de `500` gastariam o teto da janela antes deste. Com
  `backend=` no Redis, dê também um `namespace=` próprio.
- **`static_recipients`, não `admin_recipients`.** A lista de admins mora no banco
  que caiu.
- **Toda mudança sai, mesmo dentro da janela.** Se o banco cai, volta e cai de
  novo, são três e-mails: com a deduplicação, o último diria que ele voltou. O
  teto por origem continua valendo, e cada processo manda o seu.

O campo `source` é o do processo em que o vigia roda, porque a lista de origens
não tem uma para dependência. Num worker, passe
`make_dependency_alert(notifier, source=AlertSourceEnum.TASK_FAILURE)`.

## Para quem vai o e-mail

`static_recipients(settings.ALERT_EMAILS)` é a lista fixa: entradas em branco
somem e repetidas viram uma.

`admin_recipients` lê os admins ativos (`is_admin` e `is_active`) da sua
tabela de usuários, na hora de cada entrega — admin promovido passa a receber
sem restart:

```python
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.alerts import AlertRecipientsProvider, admin_recipients


def recipients(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_model: type[BaseUserModel],
    emails: list[str],
) -> AlertRecipientsProvider:
    return admin_recipients(sessionmaker, user_model, extra=emails)
```

A consulta roda numa sessão própria, uma vez por e-mail enviado (não por
erro), porque o alerta roda depois da resposta, quando a sessão do request já
fechou — ou foi revertida.

## Deduplicação e teto

O *fingerprint* decide o que é "o mesmo defeito":

| Origem | Fingerprint |
| --- | --- |
| API | tipo da exceção + método + **template** da rota (`/orders/{order_id}`, nunca `/orders/42`) |
| App | plataforma + `code` + `app_version` |
| Task | nome da task + tipo da exceção |
| Consumidor | canal + tipo da exceção |

Dentro de `ALERT_WINDOW_SECONDS`, só a primeira ocorrência de cada
fingerprint vira e-mail. As outras são contadas, e o próximo e-mail do mesmo
fingerprint diz quantas foram:

```text
suppressed: 3 earlier occurrence(s) of this fingerprint were not e-mailed
```

Por cima disso, `ALERT_MAX_PER_WINDOW` limita o total da janela **por
origem**: um incidente que derruba cem rotas diferentes manda vinte e-mails,
não cem — e a enxurrada de uma origem não cala a outra.

### Vários workers: Redis

O contador default fica na memória **do processo**. Com quatro workers do
uvicorn, cada um manda a sua primeira ocorrência. Ele guarda no máximo
`DEFAULT_ALERT_MAX_TRACKED_KEYS` (10 000) chaves — `max_tracked_keys=` muda
isso — e descarta as tocadas há mais tempo além disso: a impressão digital do
erro de app leva o `code` que um cliente público escolhe, e até a 1.6.1 cada
um distinto deixava chaves por 24 horas que todo alerta depois varria. Uma
chave descartada custa no máximo um e-mail a mais para uma impressão digital
antiga; o teto por origem nunca é o descartado enquanto chegam impressões
novas. Para contar junto, passe o Redis:

```python
import redis.asyncio as redis

from tempest_fastapi_sdk.alerts import AlertChannel, AlertNotifier, static_recipients


def shared_notifier(channel: AlertChannel, url: str) -> AlertNotifier:
    return AlertNotifier(
        channel,
        static_recipients(["ops@example.com"]),
        backend=redis.Redis.from_url(url),
    )
```

Se o Redis cair, o notifier passa a contar na memória do processo e loga
`alert throttle backend failed; counting in memory`: nem perde o alerta, nem
manda um e-mail por erro — e o Redis fora do ar é justamente quando todo
request falha.

## O que o e-mail nunca leva

Nem headers, nem query string, nem corpo do request, nem IP, nem `user_id`,
nem `device_id`, nem argumento de task, nem corpo de mensagem da fila, nem
linha de código, nem variável local do traceback. A
mensagem da exceção passa por `redact_rejected_values` e pela
[`BrazilianRedactionPolicy`](#cpf-cnpj-e-telefone) (e-mail,
`Bearer`, JWT, `token=`/`password=`…, CPF, CNPJ e telefone), e a rota é o
template, não o caminho com o id.

A suíte prova isso por requisição real: `tests/alerts/test_server_errors.py`
manda `Authorization: Bearer headersecret`, `?api_key=querysecret` e uma
mensagem com e-mail, `token=` e JWT, e confere que nenhum chega ao e-mail.

### Sem a mensagem da exceção

Use quando a mensagem pode citar dado que nenhum padrão reconhece, como o
nome de uma pessoa. Com `include_message=False`, o e-mail leva tipo, rota ou
task, `request_id` e frames, e o resumo diz para ler a mensagem no log:

```python
from fastapi import FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.alerts import (
    AlertingDeadLetterSink,
    AlertNotifier,
    make_server_error_alert,
)


def wire_alerts(app: FastAPI, notifier: AlertNotifier) -> AlertingDeadLetterSink:
    """Alerta sem a mensagem da exceção, na API e no worker.

    Args:
        app (FastAPI): A aplicação.
        notifier (AlertNotifier): Deduplica e entrega.

    Returns:
        AlertingDeadLetterSink: O sink das tasks.
    """
    register_exception_handlers(
        app,
        on_server_error=make_server_error_alert(notifier, include_message=False),
    )
    return AlertingDeadLetterSink(notifier, include_message=False)
```

A mesma opção existe nos builders (`server_error_alert`,
`dead_letter_alert`, `app_error_alert`) e, para o crash do app, em
`AppErrorService(..., alert_include_message=False)`. O default é `True`.

Passar `policy=` **substitui** a política padrão. Para somar um padrão seu sem
perder CPF, CNPJ e telefone, construa outra `BrazilianRedactionPolicy` com
`extra_patterns=`.

### CPF, CNPJ e telefone

A política padrão não reconhece documento nem telefone. Use
`BrazilianRedactionPolicy` quando o serviço trata dado de pessoa: ela aceita
os mesmos argumentos e aplica a passada brasileira depois dos padrões da
política.

```python
from tempest_fastapi_sdk.core import BrazilianRedactionPolicy

policy: BrazilianRedactionPolicy = BrazilianRedactionPolicy()
print(policy.redact_text("estorno de 529.982.247-25 para +5586999998888"))
print(policy.redact_text("pedido 12345678901 não encontrado"))
```

```text
estorno de [REDACTED] para [REDACTED]
pedido 12345678901 não encontrado
```

A mesma política serve ao log: `configure_logging(redact=BrazilianRedactionPolicy())`.

- CPF e CNPJ **com** pontuação saem sempre, com dígito verificador certo ou
  não.
- Sem pontuação, só quando o dígito verificador confere, então um número de
  pedido de 11 dígitos fica. O CNPJ alfanumérico entra na conta.
- Telefone com ou sem `+55`, DDD, parênteses, espaço ou hífen. Sem DDD, precisa
  do hífen (`99999-8888`).

!!! warning "O que ela não distingue"
    Um número de 10 ou 11 dígitos com forma de DDD mais telefone também é
    escondido, mesmo que seja outra coisa. E nome de pessoa nenhum padrão
    reconhece.

## Nada aqui derruba a resposta

Falha de SMTP, de Redis ou da consulta de destinatários é logada em
`tempest_common.alerts` e engolida. O cliente continua recebendo o mesmo
`500` com o mesmo envelope — testado com o mailer falso configurado para
recusar o envio.

## Recapitulando

- `AlertSettings` + `alert_kwargs()` / `email_alert_kwargs()` montam o
  notifier; `ALERT_EMAILS` é lista JSON.
- `make_server_error_alert(notifier)` vai no `on_server_error=`; `statuses=`
  filtra.
- `AppErrorService(..., notifier=, alert_min_severity=)` alerta crash do app a
  partir de `fatal`; a coluna `severity` pede migração.
- `AlertingDeadLetterSink(notifier, source=..., inner=DbDeadLetterSink(...))`
  no `TaskQueue.dead_letter` e no `MessageBroker.dead_letter` alerta a task e o
  consumidor que falharam de vez, sem argumento nem corpo no e-mail.
- `make_dependency_alert(notifier)` no `on_down=` e no `on_up=` do
  `DependencyMonitor` avisa que o banco ou o Redis caiu, e que voltou.
- Um e-mail por defeito por janela, teto por origem, Redis para vários workers.
- Destinatários do `.env` ou dos admins ativos do banco.
