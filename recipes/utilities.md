# Utilitários diversos

Helpers pequenos e sem estado do SDK base: nenhum extra, nenhuma
configuração. Cada um resolve uma dor que todo serviço acaba reescrevendo, e
quase sempre reescreve com o mesmo defeito: `datetime` sem fuso, IP lido de
um header que o cliente controla, senha temporária que a própria política
recusa.

Esta página cobre os helpers genéricos. As famílias maiores de `utils`
(documento brasileiro, campos validados, upload, download, retry, métricas)
têm receita própria, listadas em [Onde mora o resto](#onde-mora-o-resto).

## Datas em UTC: `utcnow` / `to_utc`

`datetime.utcnow()` devolve um `datetime` **sem fuso**, que o Python compara
como hora local em qualquer conta seguinte. `utcnow()` devolve o agora já
com `tzinfo=UTC`. `to_utc(value)` converte qualquer `datetime` para UTC, e
lê o valor sem fuso como se já estivesse em UTC.

```python
from datetime import datetime, timedelta, timezone

from tempest_fastapi_sdk.utils import to_utc, utcnow

created_at: datetime = utcnow()
naive: datetime = to_utc(datetime(2026, 8, 2, 10, 30))
brasilia: datetime = to_utc(
    datetime(2026, 8, 2, 10, 30, tzinfo=timezone(timedelta(hours=-3)))
)

print(created_at)
print(naive)
print(brasilia)
```

```text
2026-11-01 12:25:28.636506+00:00
2026-08-02 10:30:00+00:00
2026-08-02 13:30:00+00:00
```

O valor sem fuso **não** é convertido: `10:30` continua `10:30`, só ganha o
`+00:00`. Já o horário de Brasília vira `13:30` em UTC.

## Datas no fuso local

O banco guarda UTC. Quem lê um recibo ou filtra "hoje" usa o relógio do lugar
onde está. Entre 21h e meia-noite em Brasília, a data em UTC **já é a do dia
seguinte**: `.date()` no valor do banco responde o dia errado, sem erro nenhum.

Passe o instante e o fuso:

```python
from datetime import UTC, datetime

from tempest_fastapi_sdk.utils import (
    format_local_date,
    format_local_datetime,
    format_local_time,
    local_date,
    timezone_for_uf,
    to_local,
)

starts_at: datetime = datetime(2026, 8, 23, 2, 30, tzinfo=UTC)

print(starts_at.date())  # 2026-08-23
print(local_date(starts_at, "America/Sao_Paulo"))  # 2026-08-22
print(to_local(starts_at, "America/Sao_Paulo"))  # 2026-08-22 23:30:00-03:00

print(format_local_datetime(starts_at, "America/Sao_Paulo"))  # 22/08/2026 23:30
print(format_local_date(starts_at, timezone_for_uf("AC")))  # 22/08/2026
print(format_local_time(starts_at, timezone_for_uf("AC")))  # 21:30
```

O fuso é um `ZoneInfo` ou o nome dele na base IANA. Um `datetime` sem fuso é
lido como UTC, igual ao `to_utc`.

### Filtrar "hoje" no banco

`local_day_start` e `local_day_end` devolvem os limites do dia **em UTC**. O fim
é exclusivo, então o filtro do repository usa `__gte` e `__lt`:

```python
import asyncio
from datetime import UTC, date, datetime

from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel, BaseRepository
from tempest_fastapi_sdk.utils import local_date, local_day_end, local_day_start

ZONE: str = "America/Sao_Paulo"


class OrderModel(BaseModel):
    __tablename__ = "orders_local_day_demo"

    code: Mapped[str] = mapped_column()
    paid_at: Mapped[datetime] = mapped_column()


async def main() -> None:
    """Run this example."""
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    async with db.engine.begin() as conn:
        await conn.run_sync(OrderModel.__table__.create)
    async with db.get_session_context() as session:
        orders: BaseRepository[OrderModel] = BaseRepository(session, model=OrderModel)
        for code, paid_at in (
            ("ontem", datetime(2026, 8, 22, 2, 59, tzinfo=UTC)),
            ("primeiro", datetime(2026, 8, 22, 3, 0, tzinfo=UTC)),
            ("ultimo", datetime(2026, 8, 23, 2, 59, tzinfo=UTC)),
            ("amanha", datetime(2026, 8, 23, 3, 0, tzinfo=UTC)),
        ):
            await orders.add(OrderModel(code=code, paid_at=paid_at))

        now: datetime = datetime(2026, 8, 23, 2, 30, tzinfo=UTC)
        today: date = local_date(now, ZONE)
        paid: list[OrderModel] = await orders.list(
            filters={
                "paid_at__gte": local_day_start(today, ZONE),
                "paid_at__lt": local_day_end(today, ZONE),
            },
            order_by="paid_at",
            ascending=True,
        )
        print(today, [order.code for order in paid])
    await db.disconnect()


asyncio.run(main())
```

Saída:

```text
2026-08-22 ['primeiro', 'ultimo']
```

Não some 24 horas ao começo do dia para achar o fim: na virada do horário de
verão um dia tem 23 ou 25.

### Chaves de mês e de semana

`month_key` e `iso_week_key` dão um texto por mês e por semana, para agrupar,
para chave de cache e para contador. A ordem alfabética é a do calendário:

```python
from datetime import UTC, date, datetime

from tempest_fastapi_sdk.utils import iso_week_key, local_date, month_key

paid_at: datetime = datetime(2026, 9, 1, 1, 0, tzinfo=UTC)

print(month_key(local_date(paid_at, "America/Sao_Paulo")))  # 2026-08
print(iso_week_key(date(2026, 8, 22)))  # 2026-W34
print(iso_week_key(date(2027, 1, 1)))  # 2026-W53
```

As duas recebem um **dia**, não um instante: passar um `datetime` levanta
`TypeError`. A semana ISO tem ano próprio, e 1º de janeiro de 2027 é da semana 53
de 2026.

### O fuso de cada UF

`timezone_for_uf` aceita a sigla ou o `UFEnum` e devolve o fuso **da capital**.
Três estados têm mais de um:

| UF | Fuso devolvido | O outro fuso do estado |
| --- | --- | --- |
| AM | `America/Manaus` (UTC-4) | `America/Eirunepe` (UTC-5), no oeste |
| PA | `America/Belem` (UTC-3) | `America/Santarem` (UTC-3), no oeste |
| PE | `America/Recife` (UTC-3) | `America/Noronha` (UTC-2), em Fernando de Noronha |

Para um lugar que não segue a capital, passe o nome do fuso dele:

```python
from datetime import UTC, datetime

from tempest_fastapi_sdk.utils import format_local_time, timezone_for_uf

at: datetime = datetime(2026, 8, 22, 12, 0, tzinfo=UTC)

print(timezone_for_uf("mt").key)  # America/Cuiaba
print(format_local_time(at, timezone_for_uf("PE")))  # 09:00
print(format_local_time(at, "America/Noronha"))  # 10:00
```

### Fuso ou UF que vem do cliente

Declare o tipo na rota. Com `ZoneInfo` e `UFField` o valor errado é um **422**;
um `str` cru passaria e só quebraria dentro da função, como **500**:

```python
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk.utils import UFField, format_local_datetime, timezone_for_uf

app: FastAPI = FastAPI()
STARTS_AT: datetime = datetime(2026, 8, 23, 2, 30, tzinfo=UTC)


@app.get("/ticket")
async def ticket(timezone: ZoneInfo) -> dict[str, str]:
    """Write the start on the clock the client chose."""
    return {"starts_at": format_local_datetime(STARTS_AT, timezone)}


@app.get("/ticket/{uf}")
async def ticket_by_state(uf: UFField) -> dict[str, str]:
    """Write the start on the clock of the state."""
    return {"starts_at": format_local_datetime(STARTS_AT, timezone_for_uf(uf))}


client: TestClient = TestClient(app)
print(client.get("/ticket", params={"timezone": "America/Cuiaba"}).json())
print(client.get("/ticket", params={"timezone": "Brasilia"}).status_code)
print(client.get("/ticket/ac").json())
print(client.get("/ticket/xx").status_code)
```

```text
{'starts_at': '22/08/2026 22:30'}
422
{'starts_at': '22/08/2026 21:30'}
422
```

!!! info "Funciona em imagem sem base de fusos"
    O Python procura os fusos no sistema e, sem eles, no pacote `tzdata`, que
    vem com o SDK. Não há nada a instalar em imagem mínima nem no Windows.

## Filtrar e estender um dict: `modify_dict`

Remove chaves e acrescenta outras num passo só, devolvendo um dict **novo**:

```python
from typing import Any

from tempest_fastapi_sdk.utils import modify_dict

payload: dict[str, Any] = {"id": 1, "password": "x", "name": "Ana"}
safe: dict[str, Any] = modify_dict(payload, exclude=["password"], include={"role": "user"})

print(safe)
print(payload)
```

```text
{'id': 1, 'name': 'Ana', 'role': 'user'}
{'id': 1, 'password': 'x', 'name': 'Ana'}
```

O original fica intacto.

## IP do cliente: `get_client_ip`

Rate limit, auditoria e bloqueio por IP dependem de saber quem chamou. Atrás
de um proxy, o peer da conexão é o proxy, e o IP real vem num header. O
problema é que o cliente também pode mandar esse header.

`get_client_ip` só confia em **um** header, o que você nomeia em
`trusted_header`, e só quando o valor é exatamente **um** IP. Sem
`trusted_header`, usa o peer da conexão.

```python
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from tempest_fastapi_sdk.utils import get_client_ip

app: FastAPI = FastAPI()


@app.get("/whoami")
async def whoami(request: Request) -> dict[str, str]:
    return {
        "trusted": get_client_ip(request, trusted_header="x-real-ip"),
        "peer": get_client_ip(request),
    }


client: TestClient = TestClient(app)
print(client.get("/whoami", headers={"X-Real-IP": "203.0.113.7"}).json())
print(client.get("/whoami", headers={"X-Real-IP": "203.0.113.7, 10.0.0.1"}).json())
```

```text
{'trusted': '203.0.113.7', 'peer': 'testclient'}
{'trusted': 'testclient', 'peer': 'testclient'}
```

Na segunda chamada o header traz uma lista, não um IP, e é ignorado: a
resposta cai no peer. Quando nem header nem peer existem, o retorno é
`"unknown"`.

!!! warning "Nomeie o header que **a sua borda** escreve"
    `trusted_header` só é seguro quando o proxy na frente do serviço
    sobrescreve esse header em toda requisição. Se ninguém o sobrescreve, o
    cliente escolhe o IP que você vai registrar. Na dúvida, deixe `None`.

### Em middleware ASGI: `get_client_ip_from_scope`

Middleware ASGI puro não tem `Request`, tem o `scope`. A regra é a mesma:

```python
from typing import Any

from tempest_fastapi_sdk.utils import get_client_ip_from_scope

scope: dict[str, Any] = {
    "type": "http",
    "headers": [(b"x-real-ip", b"198.51.100.9")],
    "client": ("10.0.0.2", 5000),
}

print(get_client_ip_from_scope(scope, trusted_header="x-real-ip"))
print(get_client_ip_from_scope({"type": "http", "headers": [], "client": None}))
```

```text
198.51.100.9
unknown
```

### Validar um valor: `parse_client_ip`

É a peça que as duas funções acima usam para decidir se o header vale.
Devolve o IP na forma canônica, ou `None`:

```python
from tempest_fastapi_sdk.utils import parse_client_ip

for value in ["203.0.113.7", " 203.0.113.7 ", "203.0.113.7, 10.0.0.1", "::ffff:1.2.3.4", "nao-e-ip"]:
    print(repr(value), parse_client_ip(value))
```

```text
'203.0.113.7' 203.0.113.7
' 203.0.113.7 ' 203.0.113.7
'203.0.113.7, 10.0.0.1' None
'::ffff:1.2.3.4' ::ffff:1.2.3.4
'nao-e-ip' None
```

??? info "Por que a forma canônica importa"
    O Python 3.12 escreve o IPv6 mapeado `::ffff:1.2.3.4` como
    `::ffff:102:304`; o 3.13 em diante, como `::ffff:1.2.3.4`. Duas réplicas
    em versões diferentes contariam o mesmo cliente em dois baldes de rate
    limit. `parse_client_ip` devolve a forma pontuada nas duas.

### Contar sem guardar o IP: `hash_client_ip`

Visitante único por dia não precisa do endereço. Guarde um hash que ninguém
desfaz sem o segredo do serviço:

```python
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from tempest_fastapi_sdk.utils import (
    get_client_ip,
    hash_client_ip,
    local_date,
    utcnow,
)

SECRET: str = "troque-por-uma-chave-do-ambiente"
app: FastAPI = FastAPI()
visitors: set[str] = set()


@app.get("/landing")
async def landing(request: Request) -> dict[str, int]:
    """Count the distinct visitors of the day."""
    ip: str = get_client_ip(request, trusted_header="x-real-ip")
    today: str = local_date(utcnow(), "America/Sao_Paulo").isoformat()
    visitor: str | None = hash_client_ip(ip, SECRET, f"visits:{today}")
    if visitor is not None:
        visitors.add(visitor)
    return {"visitors": len(visitors)}


client: TestClient = TestClient(app)
for ip in ("2001:db8:1:2:aaaa::1", "2001:db8:1:2:bbbb::9", "203.0.113.7", "unknown"):
    print(ip, client.get("/landing", headers={"X-Real-IP": ip}).json())
```

```text
2001:db8:1:2:aaaa::1 {'visitors': 1}
2001:db8:1:2:bbbb::9 {'visitors': 1}
203.0.113.7 {'visitors': 2}
unknown {'visitors': 2}
```

- Os dois IPv6 são **um** aparelho: ele troca os últimos 64 bits sozinho, então
  o hash usa só o `/64`. IPv4 entra inteiro.
- O terceiro argumento é a **finalidade**. Finalidades diferentes dão hashes sem
  relação; com a data nela, um dia não cruza com o outro.
- Sem endereço, o hash é `None`: quem não se identifica não vira um visitante só.

`normalize_client_ip` devolve só o corte (`2001:db8:1:2::`), que **ainda é dado
pessoal**. O hash tem 16 caracteres; `length=` aceita de 8 a 64.

!!! warning "O segredo fica fora do banco"
    Quem tem o segredo testa os 2³² endereços IPv4 e acha o original. Guarde-o
    no ambiente, longe da tabela de hashes.

## Máscara de exibição

A página pública que confere um ingresso precisa que a portaria reconheça o
titular, e não precisa do nome completo dele. A máscara mostra o bastante para
reconhecer e esconde o resto:

```python
from tempest_fastapi_sdk.utils import (
    mask_cpf_cnpj,
    mask_email,
    mask_ip,
    mask_person_name,
)

print(mask_person_name("Maria Benedita dos Santos"))  # Maria B. S.
print(mask_email("ana@example.com"))  # a***@example.com
print(mask_email("ana@example.com", mask_domain=True))  # a***@e***.com
print(mask_cpf_cnpj("52998224725"))  # ***.***.247-25
print(mask_cpf_cnpj("12.ABC.345/01DE-35"))  # **.***.***/01DE-35
print(mask_ip("203.0.113.45"))  # 203.0.113.0/24
```

Passe `mask_domain=True` quando o domínio também identifica a pessoa, como o de
uma família ou de uma empresa pequena.

Vazio, `None` ou um valor que não é aquele dado vira `***`. Nenhuma das quatro
levanta exceção nem devolve o original:

```python
from tempest_fastapi_sdk.utils import (
    mask_cpf_cnpj,
    mask_email,
    mask_ip,
    mask_person_name,
)

print(mask_email("ana sem arroba"))  # ***
print(mask_person_name("52998224725 Silva"))  # ***
print(mask_cpf_cnpj("52998224724"))  # ***
print(mask_ip(None))  # ***
print(mask_person_name("Maria"))  # M***
print(mask_person_name("Maria", keep_single_name=True))  # Maria
```

O CPF com dígito verificador errado também some: se não é um documento, ninguém
sabe o que são os caracteres que ficariam à mostra. Nome de uma palavra só vira
a inicial, porque pode ser um login.
Passe `keep_single_name=True` quando alguém
confere o nome com um documento, como na portaria de um evento, e nunca no campo
que pode guardar um login: ele sairia inteiro.

### Máscara ou `RedactionPolicy`?

| | Máscara | [`RedactionPolicy`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/logging/redaction.md#dado-pessoal-fora-de-toda-linha-redacttrue) |
| --- | --- | --- |
| Entrada | **um valor** que você sabe o que é | texto livre, `dict`, registro de log, evento do Sentry |
| Saída | um pedaço reconhecível | `[REDACTED]`, nada do original |
| Use em | tela, recibo, listagem do admin, linha de log que alguém vai correlacionar | log, Sentry e alerta: o que sai do processo sem passar por uma pessoa |

As duas convivem. Mascare o campo que você quer ver na linha de log e deixe a
política ligada para o que escapar; ela não mexe no que já está mascarado:

```python
from tempest_fastapi_sdk.core import BrazilianRedactionPolicy
from tempest_fastapi_sdk.utils import mask_cpf_cnpj, mask_email

policy: BrazilianRedactionPolicy = BrazilianRedactionPolicy()
line: str = f"saque de {mask_email('ana@example.com')} ({mask_cpf_cnpj('52998224725')})"

print(policy.redact_text(line))  # saque de a***@example.com (***.***.247-25)
print(policy.redact_text("saque de ana@example.com"))  # saque de [REDACTED]
```

!!! warning "Máscara não é anonimização"
    `Maria B. S.` numa lista de dez pessoas ainda identifica alguém. E senha,
    token e código de verificação não têm pedaço seguro para mostrar: esses são
    da `RedactionPolicy`.

!!! info "As máscaras vêm do `tempest-common`"
    Definidas no [`tempest-common`](https://mauriciobenjamin700.github.io/tempest-common/masking/)
    e reexportadas aqui, como os mesmos objetos.

## Tokens opacos: `generate_opaque_token` / `verify_opaque_token`

Para API key, link de convite, token de reset: gere o par
`(plaintext, hash)`, **mostre o plaintext uma vez** e guarde só o hash
(SHA-256). A verificação é em tempo constante.

```python
from tempest_fastapi_sdk.utils import (
    generate_opaque_token,
    hash_opaque_token,
    verify_opaque_token,
)

plaintext, token_hash = generate_opaque_token()

print(len(plaintext), len(token_hash))
print(verify_opaque_token(plaintext, token_hash))
print(verify_opaque_token("chute", token_hash))
print(hash_opaque_token(plaintext) == token_hash)
```

```text
43 64
True
False
True
```

O plaintext tem 43 caracteres com o default `nbytes=32`; o hash é o hex de
64 caracteres que vai para a coluna. `hash_opaque_token` serve para buscar a
linha pelo token recebido.

!!! tip "Por que opaco e não JWT"
    Token opaco é revogável (apague o hash) e não carrega claim legível. Use
    para segredo de longa duração, como API key. Para sessão curta e sem
    estado, use [JWT](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/security.md).

## Senha gerada: `generate_password`

Conta criada por login social, ou provisionada por um admin, não tem senha
digitada, mas a coluna costuma ser `NOT NULL`. A senha gerada precisa ser
imprevisível **e** aceita pela política de senha do serviço.

```python
from tempest_fastapi_sdk.utils import generate_password

password: str = generate_password()
longer: str = generate_password(min_length=30)

print(password, len(password))
print(len(longer))
```

```text
yUzj1w1z82o04gfhKnK?LxIE 24
30
```

O default tem 24 caracteres, e sempre traz minúscula, maiúscula, dígito e
caractere especial. Os parâmetros espelham a política
(`min_length`, `max_bytes`, `require_complexity`), então passe os mesmos
valores do `Settings`.

!!! info "Por que não `secrets.token_urlsafe`"
    Contra a política com complexidade ligada, amostrando 200 000 vezes,
    `secrets.token_urlsafe(32)` foi recusada em 26,54% das vezes e
    `secrets.token_hex(32)` em 100% (não tem maiúscula nem caractere
    especial). Gerador que passa três vezes em quatro falha de forma
    intermitente, em produção, dentro de um callback de OAuth.
    `generate_password` sorteia um caractere de cada classe primeiro, então
    passa sempre.

Política impossível falha na hora, não no cadastro:

```python
from tempest_fastapi_sdk.utils import generate_password

try:
    generate_password(min_length=12, max_bytes=6)
except ValueError as exc:
    print(exc)
```

```text
password policy is unsatisfiable: max_bytes=6 is below the effective minimum length of 12
```

## URL assinada: `sign_path` / `verify_path`

Um link de download que expira, sem tabela de token: `sign_path` anexa
`expires` e `signature` ao caminho, e `verify_path` confere os dois na rota.

!!! info "`sign_path` e `verify_path` vêm do `tempest-common`"
    Definidos no [`tempest-common`](https://mauriciobenjamin700.github.io/tempest-common/signed-urls/) e reexportados em `tempest_fastapi_sdk.utils`, com o mesmo rótulo de derivação: a URL assinada por um pacote confere no outro. A recusa continua sendo `InvalidSignedURLException`/`ExpiredSignedURLException` (403).

```python
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from tempest_fastapi_sdk.utils import sign_path, verify_path
from tempest_fastapi_sdk.exceptions import AppException

now: datetime = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)
path: str = "/api/files/relatorio 2026.pdf"
url: str = sign_path(
    path,
    secret="s3cr3t",
    expires_in=timedelta(minutes=10),
    purpose="files",
    now=now,
)
print(url)

query: dict[str, list[str]] = parse_qs(urlsplit(url).query)
expires: int = int(query["expires"][0])
signature: str = query["signature"][0]

verify_path(path, expires=expires, signature=signature, secret="s3cr3t", purpose="files", now=now)
print("válida")

for purpose, instant in [("files", now + timedelta(minutes=11)), ("email-link", now)]:
    try:
        verify_path(
            path,
            expires=expires,
            signature=signature,
            secret="s3cr3t",
            purpose=purpose,
            now=instant,
        )
    except AppException as exc:
        print(exc.status_code, exc.code)
```

```text
/api/files/relatorio%202026.pdf?expires=1793535000&signature=nozJSjnE1ujH8np8VTXahFq6JFcMwod0p5p1M9lJJiI
válida
403 SIGNED_URL_EXPIRED
403 SIGNED_URL_INVALID
```

- **`path` é o caminho decodificado**, como a rota vê em
  `request.scope["path"]`. O espaço vira `%20` na URL, mas você assina e
  verifica `relatorio 2026.pdf`.
- **`purpose` amarra a assinatura a um uso.** URL assinada para `files` não
  vale para `email-link`, mesmo com o mesmo segredo.
- **`now=`** existe para teste; em produção, omita.

Servir arquivo do disco com URL assinada já pronta está em
[Storage em disco local](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/local-storage.md).

## Id assinado para QR code: `IdTokenSigner`

O QR code de um check-in ou o link "confirmar presença" leva o id de um
registro. `IdTokenSigner` junta ao `UUID` a prova de que foi o servidor que o
escreveu, sem tabela de token:

```python
from uuid import UUID, uuid4

from tempest_fastapi_sdk.utils import IdTokenSigner

signer: IdTokenSigner = IdTokenSigner("segredo-da-aplicacao", "check-in")
ticket_id: UUID = uuid4()
token: str = signer.sign(ticket_id)

assert signer.verify(token) == ticket_id
assert signer.verify(token[:-1]) is None
```

O segundo argumento é o uso: um token de `"check-in"` não passa num signer de
outro contexto com o mesmo segredo. O mesmo id dá sempre o mesmo token, então o
QR code pode ser redesenhado em vez de guardado. O token não expira e o id é
legível por quem o tem: depois do `verify`, busque o registro e confira o estado
dele.

## Chave do JWT que chega depois: `DeferredJWTUtils`

Um router captura o `JWTUtils` quando a aplicação é montada, antes de o banco ou
o cofre que guarda a chave poder ser lido. `DeferredJWTUtils` é um `JWTUtils` sem
chave até o `bind`:

```python
from tempest_fastapi_sdk.utils import DeferredJWTUtils

tokens: DeferredJWTUtils = DeferredJWTUtils(issuer="pedidos")
assert tokens.decode_or_none("x") is None

tokens.bind("uma-chave-com-pelo-menos-32-bytes!!")
assert tokens.is_bound
```

Antes do `bind`, `encode` e `decode` levantam `RuntimeError` e `decode_or_none`
devolve `None`. Chave vazia no `bind` é `ValueError`.

Para gerar a chave no primeiro boot e guardá-la no banco, veja
[Chave de assinatura no banco](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/auth-flow/signing-key.md).

## Payload de formulário: `form_encode`

Algumas APIs (Stripe é a mais conhecida) recebem `application/x-www-form-urlencoded`
com objeto aninhado em notação de colchete. `form_encode` achata o dict:

```python
from typing import Any

from tempest_fastapi_sdk.utils import form_encode

payload: dict[str, Any] = {
    "amount": 1000,
    "metadata": {"user_id": 42},
    "items": [{"price": "price_123", "quantity": 2}],
    "paid": True,
    "note": None,
}

print(form_encode(payload))
```

```text
{'amount': '1000', 'metadata[user_id]': '42', 'items[0][price]': 'price_123', 'items[0][quantity]': '2', 'paid': 'true'}
```

`None` **some** em vez de virar `""`: nessas APIs string vazia apaga o campo,
então mandar `""` apagaria um dado que você nem quis tocar. O resultado vai
direto em `httpx` como `data=`.

## Contraste de cor: `is_light` / `relative_luminance`

Cor de marca escolhida pelo cliente, texto por cima: preto ou branco?
`is_light` responde pela luminância relativa do WCAG.

```python
from tempest_fastapi_sdk.utils import is_light, relative_luminance

for color in ["#ffffff", "#000", "#2563eb", "#facc15", "rebeccapurple"]:
    print(color, relative_luminance(color), is_light(color))
```

```text
#ffffff 1.0 True
#000 0.0 False
#2563eb 0.15315153582201535 False
#facc15 0.6356386777636567 True
rebeccapurple None False
```

Fundo claro (`True`) pede texto escuro. Cor que não é hex (`rebeccapurple`,
`rgb(...)`) volta `None` na luminância e é tratada como escura.

!!! note "Import de `tempest_fastapi_sdk.utils`"
    Os dois não são re-exportados no topo do pacote, só em
    `tempest_fastapi_sdk.utils`.

## Onde mora o resto

| Família | Exemplos | Receita |
| --- | --- | --- |
| Documento, telefone, CEP, moeda BR | `is_valid_cpf`, `normalize_phone_br`, `format_currency_br` | [Helpers brasileiros](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/br-helpers.md) |
| Campos Pydantic prontos | `CPFField`, `PriceField`, `PixKeyField`, `SlugField` | [Campos validados](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/fields.md) |
| Upload e tipo de arquivo | `UploadUtils`, `read_upload_capped`, `sniff_mime` | [Uploads](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/uploads.md) |
| Download e `Content-Disposition` | `DownloadUtils`, `build_content_disposition` | [Downloads](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/downloads.md) |
| Retry e cliente HTTP | `async_retry`, `RetryPolicy`, `HTTPClient` | [HTTP client](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/http-client.md) |
| Senha, JWT, throttle de login | `PasswordUtils`, `check_password_policy`, `AttemptThrottle` | [Auth flow](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/auth-flow.md) e [Segurança](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/security.md) |
| TOTP | `TOTPHelper` | [MFA](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/mfa.md) |
| E-mail | `EmailUtils` | [E-mail transacional](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/email.md) |
| Métricas de sistema | `MetricsUtils` | [Métricas](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/metrics.md) |
| Logging | `LogUtils` | [Logging](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/logging.md) |
| Arquivo em storage | `FileStoreUtils` | [File store](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/file-store.md) |

## Recap

- `utcnow()` / `to_utc()`: sempre com fuso, em UTC; valor sem fuso é lido
  como UTC.
- `local_date`, `local_day_start`/`local_day_end`, `format_local_*`: o dia e o
  relógio de um fuso; `timezone_for_uf` é o da capital do estado.
- `modify_dict(data, exclude=, include=)`: filtra e estende sem mutar.
- `get_client_ip` / `get_client_ip_from_scope`: um header confiável, opt-in,
  e só quando ele traz exatamente um IP; `parse_client_ip` é a regra.
- `hash_client_ip`: conta um cliente por finalidade sem guardar o endereço.
- `mask_email`, `mask_person_name`, `mask_cpf_cnpj`, `mask_ip`: um pedaço
  reconhecível de um valor conhecido; texto livre é da `RedactionPolicy`.
- `generate_opaque_token()`: plaintext uma vez, hash no banco, verificação em
  tempo constante.
- `generate_password()`: senha que a política aceita sempre, por construção.
- `sign_path` / `verify_path`: link que expira, preso a um `purpose`.
- `IdTokenSigner(segredo, contexto)`: `UUID` assinado para QR code e link.
- `DeferredJWTUtils`: `JWTUtils` cuja chave chega no `bind`.
- `form_encode`: dict aninhado em notação de colchete, sem mandar `None`.
- `is_light`: texto escuro ou claro sobre uma cor qualquer.
