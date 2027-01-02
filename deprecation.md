# Política de depreciação

Quando uma release minor ou patch do SDK renomeia ou remove um nome público, o nome antigo **continua funcionando** por pelo menos **10 releases minor**, emitindo um `TempestDeprecationWarning` que diz o nome novo e a versão em que o antigo sai — sempre a major seguinte. Uma release **major** é diferente: ela quebra direto, sem apelido nem período de aviso dentro dela.

Esta página mostra o que você vê quando usa um nome depreciado, como transformar o aviso em erro na sua suíte e como silenciá-lo enquanto migra.

## A regra

- **Na 0.x**, renomear ou remover um nome público (classe, função, constante, parâmetro) deixou o nome antigo de pé, resolvendo para o novo, até a 1.0.0.
- **Depois da 1.0**, a mesma regra numa minor ou patch: o nome antigo continua, resolvendo para o novo, por pelo menos 10 releases minor, e sai só na major seguinte (`removed_in` é sempre `X.0.0`). Uma release major também conta como janela inteira.
- **A própria major quebra direto.** O que ela renomeia ou remove sem ter avisado antes não ganha apelido: o nome antigo deixa de existir naquela versão, e o guia de migração dela diz o que trocar. Foi assim que a 1.0.0 trocou os nomes MinIO por S3.
- Usar um nome depreciado emite `TempestDeprecationWarning`, com o nome novo e a versão de remoção na mensagem.
- A remoção acontece na versão anunciada. A suíte do SDK falha quando a versão atual alcança essa versão e o nome ainda está lá.
- Toda entrada do CHANGELOG que quebra compatibilidade (prosa marcada com **Quebra**) traz uma linha **Migração:** dizendo o que trocar no seu código.

!!! warning "Exceções registradas: a 1.14.0, a 1.24.0 e a 1.25.0"
    A 1.14.0 mudou o comportamento de filas e tarefas numa minor, sem período de aviso, ao trocar o código delas pelo pacote `tempest-workers`. Nenhum nome saiu e nenhum import muda. O motivo e o passo a passo estão na [Migração 1.14](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/migration/1-14.md).

    A 1.24.0 fechou os tipos devolvidos pelos `*_kwargs()` das settings. Só o type-checker acusa, em quem herda deles ou os troca por um tipo próprio. Veja a [Migração 1.24](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/migration/1-24.md).

    A 1.25.0 fechou o `EndpointDoc` e deu a ele as chaves `tags` e `include_in_schema`. Só o type-checker acusa. Veja a [Migração 1.25](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/migration/1-25.md).

!!! info "A 1.0.0 removeu tudo que a 0.x depreciou"
    Durante a 0.x nada saiu: toda versão de remoção era a 1.0.0. A 1.0.0 apagou de uma vez os nomes da raiz fora do núcleo, os apelidos `CPF`/`CNPJ`/`CPFOrCNPJ`/`PhoneBR`/`CEP`, `AsyncBrokerManager`, `test_database`/`test_session`, `MinIOSettings` e as variáveis `MINIO_*`. Na mesma release ela renomeou os nomes MinIO para S3 (`AsyncMinIOClient` → `AsyncS3Client`, `[minio]` → `[s3]` e os outros) sem apelido — tabela em [MinIO → S3](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/migration/1-0.md#minio-s3). O que trocar em cada caso está no [Guia de migração 1.0](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/migration/1-0.md). O que está depreciado hoje está [na tabela abaixo](#depreciado-hoje).

## Depreciado hoje

Os nomes que ainda funcionam e avisam, com a versão em que saem. Todos são importados de `tempest_fastapi_sdk.core`:

| Nome antigo | Use | Desde | Sai na |
| --- | --- | --- | --- |
| `OAUTH_CALLBACK_QUERY_KEYS` | `CREDENTIAL_QUERY_KEYS` | 1.10.0 | 2.0.0 |
| `OAUTH_CALLBACK_QUERY_PATTERN` | `CREDENTIAL_QUERY_PATTERN` | 1.10.0 | 2.0.0 |

## O que você vê

Um nome depreciado avisa na **sua** linha, não dentro do SDK, e a mensagem diz desde quando, em que versão ele sai e o que usar no lugar. Foi assim que a 0.392.0 avisou ao importar da raiz um nome que a 1.0.0 removeu (`from tempest_fastapi_sdk import BaseModel, PasswordUtils` na linha 1 de um `app.py`):

```text
app.py:1: TempestDeprecationWarning: tempest_fastapi_sdk.PasswordUtils is deprecated since 0.392.0 and is removed in 1.0.0; use tempest_fastapi_sdk.utils.PasswordUtils instead. Import it with: from tempest_fastapi_sdk.utils import PasswordUtils
  from tempest_fastapi_sdk import BaseModel, PasswordUtils
```

!!! warning "Fora do `__main__` o Python esconde o aviso"
    `TempestDeprecationWarning` herda de `DeprecationWarning`, e o filtro padrão do Python só mostra `DeprecationWarning` disparado no próprio `__main__`. A mesma chamada dentro de um módulo importado não imprime nada em `python run.py`; com `python -W default run.py` ela aparece. O pytest mostra todos no resumo `warnings summary`, então a sua suíte é o lugar em que você vai vê-los.

## Transformar em erro na sua suíte

O jeito mais seguro de não ser pego pela remoção é fazer a suíte falhar no primeiro uso de nome depreciado do SDK. No `pyproject.toml` do seu serviço:

```toml
[tool.pytest.ini_options]
filterwarnings = [
    "error::tempest_fastapi_sdk.core.TempestDeprecationWarning",
]
```

Com isso o teste que usa um nome depreciado falha com `TempestDeprecationWarning` em vez de passar com um aviso no resumo. Como a categoria é do SDK, o filtro não pega depreciação de outras bibliotecas.

## Silenciar enquanto migra

Se você precisa de um tempo, silencie **só** as depreciações do SDK, não todas as `DeprecationWarning`:

```python
import warnings

from tempest_fastapi_sdk.core import TempestDeprecationWarning


def main() -> None:
    warnings.filterwarnings("ignore", category=TempestDeprecationWarning)
    print("depreciações do SDK silenciadas")


if __name__ == "__main__":
    main()
```

Na suíte, o equivalente é
`"ignore::tempest_fastapi_sdk.core.TempestDeprecationWarning"` em `filterwarnings`.

!!! tip "Silenciar não adia a remoção"
    O nome some na versão que a mensagem anuncia. Silenciar só tira o aviso da frente; anote a versão e migre antes dela.

## Variáveis de ambiente

Uma variável de ambiente renomeada segue a mesma janela: o nome antigo continua sendo lido, com aviso, até a versão anunciada. Quando ele sai, setá-lo não cai em silêncio no default do campo: construir o settings levanta `SettingsError` com o nome novo (`REMOVED_ENV_VARS`). Foi o que a 1.0.0 fez com as `MINIO_*` do `StorageSettings`; o mesmo mecanismo serve ao seu serviço, em [Renomear variáveis de ambiente](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/env-migration.md).

## Para quem contribui com o SDK

Toda depreciação é uma entrada de `DEPRECATIONS` em `tempest_fastapi_sdk/core/deprecation.py`, com o módulo, o nome antigo, o novo, a versão que depreciou (`since`) e a que remove (`removed_in`). Os helpers recusam nome que não está registrado:

- `deprecated_module_getattr(__name__, globals())` vira o `__getattr__` do módulo que perdeu o nome: o nome antigo resolve para o novo e avisa uma vez por processo.
- `@renamed_parameter("antigo")` aceita o parâmetro com o nome velho, avisa e repassa com o nome novo; passar os dois levanta `TypeError`.
- `warn_deprecated(find_deprecation(...))` serve ao nome antigo que continua definido no código.

O guard `tests/test_deprecation_registry_guard.py` falha quando a versão do SDK alcança o `removed_in` de alguma entrada, quando a janela é menor que 10 minors, quando o `removed_in` não é uma major (`X.0.0`), quando um dos nomes não resolve, e quando a raiz resolve qualquer nome fora do núcleo. O `tests/test_changelog_migration_guard.py` falha quando uma entrada de `[Unreleased]` marcada com **Quebra** não tem a linha **Migração:**.

## Recap

- Nome público renomeado ou removido numa minor continua funcionando por pelo menos 10 minors e sai na major seguinte.
- A major quebra direto, sem apelido; o guia de migração dela diz o que trocar.
- O aviso é `TempestDeprecationWarning`, subclasse de `DeprecationWarning`, com o nome novo e a versão de remoção.
- `error::tempest_fastapi_sdk.core.TempestDeprecationWarning` no `filterwarnings` faz a sua suíte falhar no primeiro uso.
- `warnings.filterwarnings("ignore", category=TempestDeprecationWarning)` silencia só o SDK.
- Toda quebra no CHANGELOG traz uma linha **Migração:**.
- A 1.0.0 removeu tudo que a 0.x depreciou; o [Guia de migração 1.0](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/migration/1-0.md) diz o que trocar.
