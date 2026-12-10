# Renomear variáveis de ambiente sem quebrar o deploy

Use esta receita quando você precisa renomear variáveis de ambiente (ou
juntar/converter variáveis antigas num formato novo) sem exigir que código e
infraestrutura mudem no mesmo minuto.

O `BaseAppSettings` resolve nomes antigos direto do ambiente e do `.env`,
emite `DeprecationWarning` e log estruturado quando o fallback é usado,
recusa conflitos sem imprimir valores e permite ligar modo estrito
(`ENV_ALIASES_STRICT=true`) para validar a limpeza antes de remover a ponte.

## Renomeação 1:1 com `DEPRECATED_ENV_ALIASES`

Use quando o valor não muda — só o nome da variável muda (como `MINIO_*` →
`STORAGE_*` no `StorageSettings`). Declare `DEPRECATED_ENV_ALIASES` na sua
classe `Settings`, sem tocar na declaração do campo nem repetir
`AliasChoices`:

```python
import os
import warnings
from collections.abc import Mapping
from typing import ClassVar

from tempest_fastapi_sdk.settings import BaseAppSettings, StorageSettings


class Settings(StorageSettings, BaseAppSettings):
    """Configuração do serviço com renomeação 1:1 de variável legada."""

    DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
        "APP_PUBLIC_URL": "PUBLIC_BASE_URL",
    }

    PUBLIC_BASE_URL: str = "http://127.0.0.1:8000"


def main() -> None:
    """Lê a variável antiga e mostra o valor resolvido no campo canônico."""
    os.environ["APP_PUBLIC_URL"] = "https://api.example.com"
    with warnings.catch_warnings(record=True) as recorded:
        warnings.simplefilter("always")
        settings: Settings = Settings()
    print(settings.PUBLIC_BASE_URL)
    print(recorded[0].message)


if __name__ == "__main__":
    main()
```

Rodando o exemplo acima, a saída padrão (stdout) é:

```text
https://api.example.com
Environment variable 'APP_PUBLIC_URL' is deprecated; migrate to 'PUBLIC_BASE_URL'.
```

E, no stderr, a linha do logger `tempest_fastapi_sdk.settings` (o exemplo
não configura `logging`, então sai só a mensagem, sem nível nem data):

```text
Deprecated environment variable APP_PUBLIC_URL used; migrate to PUBLIC_BASE_URL
```

- **Lê do ambiente e do `.env`.** Variáveis do processo (`os.environ`) têm
  prioridade sobre o `.env`, e argumentos passados ao construtor
  (`Settings(PUBLIC_BASE_URL=...)`) vencem os dois sem emitir aviso.
- **Coletado em toda a MRO.** `Settings(StorageSettings, BaseAppSettings)`
  herda automaticamente os aliases `MINIO_*` → `STORAGE_*` do
  `StorageSettings` e soma `APP_PUBLIC_URL` → `PUBLIC_BASE_URL` da própria
  classe.
- **Log estruturado de boot.** Sempre que o fallback popula o campo, o logger
  `tempest_fastapi_sdk.settings` registra `WARNING` com
  `extra={"event": "deprecated_env_alias", "deprecated_env": ..., "canonical_env": ...}`
  — nunca imprimindo o valor.

## Conversões não-1:1 com `DEPRECATED_ENV_CONVERTERS`

Use quando a migração muda a unidade (dias → segundos) ou junta várias
variáveis antigas numa URL única (como `REDIS_HOST`/`REDIS_PORT`/`REDIS_DB`/
`REDIS_PASSWORD` → `REDIS_URL`).

Cada entrada de `DEPRECATED_ENV_CONVERTERS` mapeia o **nome canônico novo**
para uma função `EnvAliasConverter` (`(Mapping[str, str]) -> str | None`).
Ela recebe uma visão somente leitura do ambiente mesclado (processo vence
`.env`) e devolve a string convertida — ou `None` quando nenhuma variável
legada está presente:

```python
import os
import warnings
from collections.abc import Mapping
from typing import ClassVar
from urllib.parse import quote

from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    EnvAliasConverter,
    JWTSettings,
    RedisSettings,
)


def expire_days_to_seconds(env: Mapping[str, str]) -> str | None:
    """Converte ACCESS_TOKEN_EXPIRE_DAYS em JWT_ACCESS_TTL_SECONDS.

    Args:
        env (Mapping[str, str]): Variáveis de ambiente mescladas.

    Returns:
        str | None: TTL em segundos como string, ou ``None`` se ausente.
    """
    raw_days: str | None = env.get("ACCESS_TOKEN_EXPIRE_DAYS")
    if raw_days is None:
        return None
    return str(int(raw_days) * 86_400)


def redis_parts_to_url(env: Mapping[str, str]) -> str | None:
    """Monta REDIS_URL a partir de REDIS_HOST, PORT, DB e PASSWORD.

    Args:
        env (Mapping[str, str]): Variáveis de ambiente mescladas.

    Returns:
        str | None: URL ``redis://...`` com senha escapada, ou ``None``.
    """
    keys: tuple[str, ...] = ("REDIS_HOST", "REDIS_PORT", "REDIS_DB", "REDIS_PASSWORD")
    if not any(key in env for key in keys):
        return None
    host: str = env.get("REDIS_HOST", "localhost")
    port: str = env.get("REDIS_PORT", "6379")
    db: str = env.get("REDIS_DB", "0")
    password: str | None = env.get("REDIS_PASSWORD")
    escaped_password: str = quote(password, safe="") if password else ""
    auth: str = f":{escaped_password}@" if escaped_password else ""
    return f"redis://{auth}{host}:{port}/{db}"


class Settings(JWTSettings, RedisSettings, BaseAppSettings):
    """Configuração aceitando formato legado de JWT e Redis durante o rollout."""

    DEPRECATED_ENV_CONVERTERS: ClassVar[Mapping[str, EnvAliasConverter]] = {
        "JWT_ACCESS_TTL_SECONDS": expire_days_to_seconds,
        "REDIS_URL": redis_parts_to_url,
    }


def main() -> None:
    """Mostra as conversões de dias para segundos e de partes do Redis para URL."""
    os.environ["ACCESS_TOKEN_EXPIRE_DAYS"] = "7"
    os.environ["REDIS_HOST"] = "redis.internal"
    os.environ["REDIS_PORT"] = "6380"
    os.environ["REDIS_DB"] = "2"
    os.environ["REDIS_PASSWORD"] = "p@ss/w:o?r#d"

    with warnings.catch_warnings(record=True) as recorded:
        warnings.simplefilter("always")
        settings: Settings = Settings()

    print(settings.JWT_ACCESS_TTL_SECONDS)
    print(settings.REDIS_URL)
    for item in recorded:
        print(item.message)


if __name__ == "__main__":
    main()
```

Saída padrão (stdout) medida:

```text
604800
redis://:p%40ss%2Fw%3Ao%3Fr%23d@redis.internal:6380/2
Deprecated environment variable(s) 'ACCESS_TOKEN_EXPIRE_DAYS' converted to 'JWT_ACCESS_TTL_SECONDS'; migrate to 'JWT_ACCESS_TTL_SECONDS'.
Deprecated environment variable(s) 'REDIS_HOST, REDIS_PORT, REDIS_DB, REDIS_PASSWORD' converted to 'REDIS_URL'; migrate to 'REDIS_URL'.
```

No stderr, uma linha do logger `tempest_fastapi_sdk.settings` por conversão:

```text
Deprecated environment variable(s) ACCESS_TOKEN_EXPIRE_DAYS converted to JWT_ACCESS_TTL_SECONDS; migrate to JWT_ACCESS_TTL_SECONDS
Deprecated environment variable(s) REDIS_HOST, REDIS_PORT, REDIS_DB, REDIS_PASSWORD converted to REDIS_URL; migrate to REDIS_URL
```

- **Escape de credenciais.** Use `urllib.parse.quote(password, safe="")` ao
  montar URLs com senha: caracteres como `@`, `/`, `:`, `?` e `#` quebram o
  parser de URL se entrarem crus.
- **Nomes rastreados sem vazar valores.** O SDK observa quais chaves o
  conversor consultou no `env` para nomeá-las no aviso, no log estruturado e
  na tabela do modo estrito — sem nunca incluir o valor convertido.

## Conflito entre nome antigo e nome novo

Use esta seção para entender o que acontece quando as duas variáveis existem
ao mesmo tempo durante a janela de transição.

- **Mesmo valor:** aceito sem aviso (permite publicar a variável nova antes
  de remover a antiga).
- **Valores diferentes:** o boot falha imediatamente com `SettingsError`,
  mesmo quando um valor está no ambiente do processo e o outro no `.env`:

```text
Conflicting environment variables: PUBLIC_BASE_URL and APP_PUBLIC_URL. Each pair is one setting under its current and its deprecated name, set to different values. Remove the deprecated name (the second of each pair) from the environment and the .env file.
```

A mesma regra vale para conversores: se `JWT_ACCESS_TTL_SECONDS=3600` e
`ACCESS_TOKEN_EXPIRE_DAYS=7` (que converte para `604800`) estiverem definidos
juntos, o boot recusa com `SettingsError`. Se ambos resolverem para `604800`,
o boot segue normalmente.

!!! warning "Nenhum valor aparece em erro, warning ou log"
    Mensagens de conflito, `DeprecationWarning`, logs estruturados e erros de
    modo estrito citam apenas os **nomes** das variáveis — nunca senhas ou
    tokens.

## Modo estrito: `ENV_ALIASES_STRICT=true`

Use no final da janela de migração (em staging ou no CI) para garantir que
nenhum container ou `.env` ainda carrega variáveis antigas antes de apagar
`DEPRECATED_ENV_ALIASES` e `DEPRECATED_ENV_CONVERTERS` do código.

Com `ENV_ALIASES_STRICT` em qualquer valor verdadeiro (`1`, `true`, `yes`,
`on`, `t`, `y`, sem diferenciar maiúsculas), qualquer alias ou conversor
acionado derruba o boot com a tabela completa de migração:

```text
Deprecated environment variables are disallowed (ENV_ALIASES_STRICT is enabled):
  - ACCESS_TOKEN_EXPIRE_DAYS -> JWT_ACCESS_TTL_SECONDS
  - APP_PUBLIC_URL -> PUBLIC_BASE_URL
  - REDIS_HOST, REDIS_PORT, REDIS_DB, REDIS_PASSWORD -> REDIS_URL
Migrate each variable to its canonical name and remove the deprecated one.
```

Mesmo quando o nome canônico já está definido com o mesmo valor do nome
antigo, o modo estrito ainda acusa a variável antiga restante para impedir
que ela sobreviva esquecida no ambiente.

!!! tip "Sobrescrevendo `settings_customise_sources`"
    Se a sua classe `Settings` sobrescrever `settings_customise_sources`,
    chame `super().settings_customise_sources(...)` ou inclua
    `DeprecatedEnvAliasesSettingsSource(settings_cls, (env_settings, dotenv_settings))`
    na tupla retornada. Com `EnvironmentSettings` e `ENV=test` vindo do
    ambiente ou do construtor, o `.env` continua fora da leitura de aliases e
    conversores.

## Depois do corte: `REMOVED_ENV_VARS`

Use quando você apagar um par de `DEPRECATED_ENV_ALIASES`. Sem o alias, o
nome antigo vira só mais uma variável que ninguém lê, e o deploy que ainda o
carrega sobe no default do campo sem avisar. Mova o par para
`REMOVED_ENV_VARS` e esse deploy para no boot:

```python
from collections.abc import Mapping
from typing import ClassVar

from tempest_fastapi_sdk.settings import BaseAppSettings


class Settings(BaseAppSettings):
    """Settings do serviço, depois de aposentar APP_PUBLIC_URL."""

    REMOVED_ENV_VARS: ClassVar[Mapping[str, str]] = {
        "APP_PUBLIC_URL": "PUBLIC_BASE_URL",
    }

    PUBLIC_BASE_URL: str = "http://localhost:8000"


settings = Settings()
```

Com `APP_PUBLIC_URL` no ambiente ou no `.env`:

```text
pydantic_settings.exceptions.SettingsError: Environment variables that are no longer read are set:
  - APP_PUBLIC_URL -> PUBLIC_BASE_URL
Each one used to fill the setting on its right, which now falls back to its default. Rename it in the environment and the .env file.
```

O valor nunca entra na mensagem. Como `DEPRECATED_ENV_ALIASES`, o mapa é
juntado por toda a MRO; um nome que alguma classe ainda lista em
`DEPRECATED_ENV_ALIASES` volta a ser lido e não é recusado. É assim que o
`StorageSettings` trata as `MINIO_*` desde a 1.0.0 (veja o
[Guia de migração 1.0](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/migration/1-0.md)); o comportamento está em
`tests/settings/test_deprecated_env_aliases.py`.

## Recap

- **1:1:** declare `DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]]`
  (`{"NOME_ANTIGO": "NOME_NOVO"}`) — lê do ambiente e do `.env`, sem
  `AliasChoices`.
- **Conversão:** declare `DEPRECATED_ENV_CONVERTERS`
  (`{"NOME_NOVO": fn}`) com `(Mapping[str, str]) -> str | None`.
- **Segurança:** conflito entre antigo e novo levanta `SettingsError`; valor
  nunca vai para erro, aviso ou log.
- **Corte final:** ligue `ENV_ALIASES_STRICT=true` para barrar qualquer
  variável legada antes de remover o mapa de migração.
- **Depois do corte:** mova o par para `REMOVED_ENV_VARS`; o nome antigo
  ainda definido recusa o boot em vez de cair no default.

Veja também: [Settings (mixins e ordem de composição)](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/settings.md),
[Storage (S3)](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/storage.md),
[Referência de `settings`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/admin-data-api/settings.md#tempest_fastapi_sdk.settings.base.DeprecatedEnvAliasesSettingsSource).
