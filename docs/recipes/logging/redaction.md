---
description: "Use para tirar dado pessoal e credencial dos logs; contém `redact_rejected_values`, `describe_exception`, `safe_exc_info`, `redact=True` e `RedactionPolicy`."
---

# Redação de dado pessoal nos logs

Use para tirar dado pessoal e credencial dos logs; contém `redact_rejected_values`, `describe_exception`, `safe_exc_info`, `redact=True` e `RedactionPolicy`.

Parte da receita [Logging](../logging.md).

## O banco e a validação citam o valor — `redact_rejected_values`

Um `IntegrityError` que ninguém tratou chega ao catch-all, e o traceback que
vai para o log termina no `str()` da exceção. No Postgres, esse texto é a
frase do servidor, e ela **cita a linha**:

```text
sqlalchemy.exc.IntegrityError: (sqlalchemy.dialects.postgresql.asyncpg.IntegrityError) <class 'asyncpg.exceptions.UniqueViolationError'>: duplicate key value violates unique constraint "p_cpf_key"
DETAIL:  Key (cpf)=(123.456.789-00) already exists.
[SQL: INSERT INTO p (cpf) VALUES ($1)]
[SQL parameters hidden due to hide_parameters=True]
(Background on this error at: https://sqlalche.me/e/20/gkpj)
```

Repare na linha dos parâmetros: `hide_parameters=True` estava ligado. Ele tira o
bloco de parâmetros que o SQLAlchemy anexa, mas o `DETAIL` é texto do
servidor, repassado pelo driver, e fica. O CPF que o cliente mandou ia para o
`error.log`, o `500.log`, o `GET /logs` e o painel `/admin/logs`.

Por isso os três handlers de 5xx aplicam `redact_rejected_values` antes de
logar, por default. Com o mesmo erro, a última linha do traceback vira:

```text
tempest_common.redaction.exceptions.RedactedError: sqlalchemy.exc.IntegrityError: unique violation; constraint=p_cpf_key; table=p; columns=cpf; driver=sqlalchemy.dialects.postgresql.asyncpg.AsyncAdapt_asyncpg_dbapi.IntegrityError; database message withheld from the log
```

As duas saídas acima foram capturadas de um Postgres 16 real, com o
`JSONFormatter` do SDK, no SQLAlchemy 2.0.52. No 2.1.1 o resumo é o mesmo,
menos o `driver=`, que termina em
`AsyncAdapt_asyncpg_dbapi.UniqueViolationError`.

- **Os frames ficam.** Todo `File ..., line ...` é o do erro original; só o
  texto do erro de banco muda.
- **Os nomes de schema ficam.** Constraint, tabela e colunas vêm do
  `parse_integrity_error` — são nomes do DDL, não dado.
- **O texto do servidor sai inteiro**, para todo `DBAPIError`, não só
  `IntegrityError`: um `DataError` também cita a entrada recusada. O
  statement SQL sai junto, porque um `text()` montado com f-string carrega
  o literal.
- **Nada além do log muda.** A resposta é o mesmo envelope 500, e o
  `on_server_error` recebe a exceção original — o Sentry que você pluga ali
  continua vendo tudo, e decidir o que ele guarda é escolha sua.

A validação tem o mesmo problema. Um schema montado **dentro** do servidor que
recusa um campo é defeito seu: o cliente recebe o envelope 500, e o `str()` da
exceção imprime `input_value='<a senha>'`. O log fica com `loc`, `msg` e
`type`; `input` e `ctx`, que carregam o valor, saem *(v1.10.0+)*:

```text
tempest_common.redaction.exceptions.RedactedError: pydantic_core._pydantic_core.ValidationError: SignupSchema: 1 validation error; password: String should have at most 5 characters [string_too_long]
```

Vale para o `ValidationError` do pydantic e os três do FastAPI, também em
`__cause__`, `__context__` e `ExceptionGroup`, e quando a exceção de cima copiou o texto
(`f"falhou: {erro}"`). Um 500 sem nenhum dos dois loga como antes: volta o mesmo objeto.

O caminho **tratado** tinha o mesmo vazamento: ao converter o `IntegrityError` em
`409`, o `BaseRepository` escrevia um `warning` com o texto do driver. Hoje ele escreve
`IntegrityError on User.add: unique violation; constraint=...; table=...; columns=...`, montado
por `describe_database_error`, pública para o seu próprio `except IntegrityError`.

O default do `register_exception_handlers` já protege. Para logar a exceção crua — num ambiente
local, lendo o `DETAIL` de propósito —, passe `redact_exception=None`. Para
uma política própria, passe qualquer callable
`(BaseException) -> BaseException`:

```python
from fastapi import FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api import redact_rejected_values


class PaymentGatewayError(Exception):
    """Erro do gateway, cuja mensagem carrega o número do cartão."""


def redact(error: BaseException) -> BaseException:
    """Esconde o gateway além do banco e da validação."""
    if isinstance(error, PaymentGatewayError):
        return RuntimeError("payment gateway failed; message withheld")
    return redact_rejected_values(error)


app: FastAPI = FastAPI()

register_exception_handlers(app, redact_exception=redact)
```

!!! note "O que o resumo não diz"
    A exceção do driver (o `UniqueViolationError` do asyncpg, e o adapter do
    SQLAlchemy em volta dele) sai da cadeia, porque o texto dela é a mesma
    frase do servidor. O tipo dela continua no resumo, como `driver=...`.

    Mensagem de validador seu que repete um valor da entrada sai como `message withheld: it
    repeats the input`. A que mostra só **um pedaço** do valor passa: não ponha o valor nela.

### No seu `except`: `describe_exception` e `safe_exc_info`

Worker, script e `except` seu não passam pelos handlers. Ali a linha é sua, e
um `f"falhou: {error}"` grava a senha recusada. Use as duas funções:

```python
from pydantic import BaseModel, Field, ValidationError

from tempest_fastapi_sdk.api import describe_exception, safe_exc_info
from tempest_fastapi_sdk.utils import LogUtils

logger: LogUtils = LogUtils(__name__)


class SignupSchema(BaseModel):
    """Um cadastro importado."""

    password: str = Field(min_length=12)


def import_user(row: dict[str, str]) -> None:
    """Importa uma linha, sem parar na inválida."""
    try:
        SignupSchema(**row)
    except ValidationError as error:
        print(describe_exception(error))
        logger.error("import failed", exc_info=safe_exc_info(error))


import_user({"password": "hunter2"})
```

O `print` mostra o resumo, que também fecha o traceback da linha de log:

```text
pydantic_core._pydantic_core.ValidationError: SignupSchema: 1 validation error; password: String should have at least 12 characters [string_too_short]
```

- `describe_exception` é o **texto**: tipo e resumo, para a mensagem ou uma coluna.
- `safe_exc_info` é o **traceback**: os mesmos frames, com o texto trocado. Passe-o
  em `exc_info=`. `exception` e `error_500` anexam a exceção crua se você não passar.
- Exceção comum, como `ConnectionError("redis down")`, sai com a mensagem inteira.

Exceção sua que carrega dado entra na conta com `register_exception_describer`:

```python
from tempest_fastapi_sdk.api import describe_exception, register_exception_describer


class CardRefusedError(Exception):
    """Recusa do gateway, com o número do cartão no texto."""


register_exception_describer(CardRefusedError, lambda error: "card refused")

print(describe_exception(CardRefusedError("4111111111111111")))
```

```text
CardRefusedError: card refused
```

## Dado pessoal fora de toda linha — `redact=True`

Serviço que trata dado pessoal precisa garantir que nenhuma linha de log
carregue e-mail, token ou código de verificação — inclusive as que você não
escreveu: o traceback que cita o payload, o `extra=` passado inteiro, a lib
de terceiro que loga o header `Authorization`. `configure_logging` resolve
isso num parâmetro:

```python
import logging

from tempest_fastapi_sdk.core import RedactionPolicy, configure_logging

policy: RedactionPolicy = RedactionPolicy(extra_keys={"cpf"})
configure_logging(file_output=False, redact=policy)
log: logging.Logger = logging.getLogger("app.signup")

log.info(
    "código enviado para %s",
    "ana@example.com",
    extra={
        "cpf": "123.456.789-00",
        "access_token": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln",
        "plan": "free",
    },
)
try:
    raise ValueError("usuário ana@example.com não encontrado")
except ValueError:
    log.exception("falha no login")
```

Saída (capturada rodando o exemplo, Python 3.11):

```text
{"timestamp": "...", "level": "INFO", "logger": "app.signup", "message": "código enviado para [REDACTED]", "cpf": "[REDACTED]", "access_token": "[REDACTED]", "plan": "free"}
{"timestamp": "...", "level": "ERROR", "logger": "app.signup", "message": "falha no login", "exception": "Traceback (most recent call last):\n  File \"...\", line ..., in <module>\nValueError: usuário [REDACTED] não encontrado"}
```

`redact=True` usa a política default; `RedactionPolicy(...)` acrescenta o que
é do seu domínio. O que ela faz:

- **Chave sensível** — todo campo de `extra=`, e toda chave de dict passado
  como argumento ou aninhado num valor, cujo nome contém um fragmento de
  `DEFAULT_REDACT_KEYS` (`password`, `token`, `secret`, `signature`,
  `authorization`, `cookie`, `email`, `api_key`, ...) tem o valor trocado inteiro. O match é
  por **substring**, em minúsculas e com `-` virando `_`: `access_token`,
  `X-API-Key` e `Set-Cookie` casam.
- **Padrão de texto** — mensagem, argumentos, traceback (`exc_text`),
  `stack_info` e todo valor string passam por e-mail, `Bearer <credencial>`,
  JWT e o segmento de token das rotas que o próprio SDK monta com credencial
  na URL (`/activate/<token>`, `/password-reset/<token>`,
  `/email-change/<token>`, `/email-verify/<token>` — fica
  `/password-reset/[REDACTED]`), mais `chave=valor` / `chave: valor` quando a chave é sensível
  (`?token=abc` na query, `{'password': 'x'}` citado numa exceção). O valor vai
  até o delimitador real — espaço, aspas, `,`, `;`, `&` ou fim —, então um
  `]` no meio do segredo não corta a redação: `password=ab]cdef` sai
  `password=[REDACTED]`. O `]` que fecha a estrutura fica de fora
  (`[token=abc]` sai `[token=[REDACTED]]`); por isso um segredo que termina
  num `]` ou `}` sem par deixa esse último caractere visível.
- **`extra_keys` / `extra_patterns`** acrescentam sem repetir os defaults;
  `keys` / `patterns` substituem. Padrão em string é compilado na
  construção.
- **`?ticket=` e `?key=`** de uma URL citada no texto saem como `[REDACTED]`
  *(v1.15.0+)*, e também o nome dado a `register_credential_query_keys`. Só
  depois de `?` ou `&`: `cache miss, key=user:42` fica como está. `code` e
  `state` ficam de fora, porque um log também cita URL com `code` de erro.
- **`exact_keys`** compara por **igualdade**, para nome curto que a
  substring pegaria demais: com `RedactionPolicy(exact_keys={"code"})`,
  `"GET /invite?code=123456 status_code=200"` sai
  `"GET /invite?code=[REDACTED] status_code=200"` — `code` some, o status da
  resposta fica. Vale também para `extra=` e dict aninhado.

O filtro vai em **todo handler** que `configure_logging` instala — stdout e
os seis arquivos —, e não no logger: filtro de logger não roda para registro
propagado de logger filho, filtro de handler roda. Handler que você
pendura por conta própria (syslog, um sink seu) recebe o mesmo filtro assim.
O evento do Sentry é outro caminho — a exceção que a integração captura não
passa por handler de log nenhum —, e quem o redige é o `before_send` da
[receita do Sentry](../sentry.md).

```python
import logging
import sys

from tempest_fastapi_sdk.core import RedactionFilter, RedactionPolicy

handler: logging.Handler = logging.StreamHandler(sys.stderr)
handler.addFilter(RedactionFilter(RedactionPolicy(extra_keys={"cpf"})))
logging.getLogger().addHandler(handler)
```

!!! warning "O que muda no registro"
    A redação reescreve o `LogRecord` no lugar: `msg` vira a mensagem já
    renderizada e redigida, e `args` é limpo. Quem agrupa log pelo template
    (`"código enviado para %s"`) passa a ver a mensagem final. E o match por
    substring erra para o lado de esconder: `email_verified` e `token_type`
    também saem como `[REDACTED]`.

!!! info "Custo"
    Medido com `configure_logging(file_output=False)` escrevendo em
    `/dev/null`, 20 000 registros, melhor de 5 rodadas, Python 3.11: uma linha
    no formato do `AccessLogMiddleware` (mensagem com 4 argumentos, 7 campos
    de `extra=`) foi de ~13,5 µs para ~26 µs; um `logger.exception` com
    traceback curto, de ~44 µs para ~66 µs. O registro é redigido uma vez,
    não uma por handler. Com `redact=False` (o default) nenhum filtro é
    instalado.

Em `LogSettings`, `LOG_REDACT=true` liga a política default pelo `logging_kwargs()`.

## Recap

- O valor recusado pelo banco ou pela validação não chega ao log: ligado por
  default, em `redact_rejected_values`.
- `describe_exception` e `safe_exc_info` dão o mesmo texto seguro no seu
  `except`.
- `redact=True` cobre todo handler; `RedactionPolicy` ajusta chaves e padrões.
