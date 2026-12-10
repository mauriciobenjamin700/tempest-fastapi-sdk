---
description: "Use para saber quanto tempo um nome depreciado do SDK continua funcionando; mostra o aviso TempestDeprecationWarning, como transformá-lo em erro e como silenciá-lo."
---

# Política de depreciação

Quando o SDK renomeia ou remove um nome público, o nome antigo **continua funcionando** por pelo menos **10 releases minor**, emitindo um `TempestDeprecationWarning` que diz o nome novo e a versão em que o antigo sai. Só nessa versão o nome é apagado.

Esta página mostra o que você vê quando usa um nome depreciado, como transformar o aviso em erro na sua suíte e como silenciá-lo enquanto migra.

## A regra

- Renomear ou remover um nome público (classe, função, constante, parâmetro) deixa o nome antigo de pé, resolvendo para o novo.
- Usar o nome antigo emite `TempestDeprecationWarning`, com o nome novo e a versão de remoção na mensagem.
- Entre a release que deprecia e a que remove há pelo menos 10 releases minor. Uma release major também conta como janela inteira.
- **Nada sai antes da 1.0.0.** Enquanto o SDK estiver na 0.x, toda versão de remoção é a 1.0.0: uma release minor nunca apaga um nome que você importa.
- A remoção acontece na versão anunciada. A suíte do SDK falha quando a versão atual alcança essa versão e o nome ainda está lá.
- Toda entrada do CHANGELOG que quebra compatibilidade (prosa marcada com **Quebra**) traz uma linha **Migração:** dizendo o que trocar no seu código.

!!! info "Nomes depreciados antes da política"
    `test_database`, `test_session` (de `tempest_fastapi_sdk.testing`) e `MinIOSettings` (de `tempest_fastapi_sdk.settings`) estão depreciados desde a 0.309.0. Os apelidos sem sufixo `CPF`, `CNPJ`, `CPFOrCNPJ`, `PhoneBR`, `CEP` (de `tempest_fastapi_sdk.utils`) e `AsyncBrokerManager` (de `tempest_fastapi_sdk.queue`) funcionavam em silêncio e passaram a avisar na 0.390.0. Todos saem na **1.0.0**; as variáveis de ambiente `MINIO_*` também.

## O que você vê

Um serviço que ainda chama o nome antigo:

```python
from tempest_fastapi_sdk.testing import test_database


def main() -> None:
    test_database()


if __name__ == "__main__":
    main()
```

Rodando `python app.py`:

```text
app.py:5: TempestDeprecationWarning: tempest_fastapi_sdk.testing.test_database is deprecated since 0.309.0 and is removed in 1.0.0; use tempest_fastapi_sdk.testing.make_test_database instead. It was renamed because pytest collects any imported callable whose name starts with 'test' as a phantom test.
  test_database()
```

O aviso aponta para a **sua** linha (`app.py:5`), não para dentro do SDK, e diz três coisas: desde quando o nome está depreciado, em que versão ele sai e o que usar no lugar.

!!! warning "Fora do `__main__` o Python esconde o aviso"
    `TempestDeprecationWarning` herda de `DeprecationWarning`, e o filtro padrão do Python só mostra `DeprecationWarning` disparado no próprio `__main__`. A mesma chamada dentro de um módulo importado (`lib.py`) não imprime nada em `python run.py`; com `python -W default run.py` ela aparece. O pytest mostra todos no resumo `warnings summary`, então a sua suíte é o lugar em que você vai vê-los.

## Transformar em erro na sua suíte

O jeito mais seguro de não ser pego pela remoção é fazer a suíte falhar no primeiro uso de nome depreciado do SDK. No `pyproject.toml` do seu serviço:

```toml
[tool.pytest.ini_options]
filterwarnings = [
    "error::tempest_fastapi_sdk.core.TempestDeprecationWarning",
]
```

Com isso o teste que chama `test_database()` falha com `TempestDeprecationWarning` em vez de passar com um aviso no resumo. Como a categoria é do SDK, o filtro não pega depreciação de outras bibliotecas.

## Silenciar enquanto migra

Se você precisa de um tempo, silencie **só** as depreciações do SDK, não todas as `DeprecationWarning`:

```python
import warnings

from tempest_fastapi_sdk.core import TempestDeprecationWarning
from tempest_fastapi_sdk.testing import test_database


def main() -> None:
    warnings.filterwarnings("ignore", category=TempestDeprecationWarning)
    test_database()
    print("sem aviso")


if __name__ == "__main__":
    main()
```

A saída é só `sem aviso`. Na suíte, o equivalente é
`"ignore::tempest_fastapi_sdk.core.TempestDeprecationWarning"` em `filterwarnings`.

!!! tip "Silenciar não adia a remoção"
    O nome some na versão que a mensagem anuncia. Silenciar só tira o aviso da frente; anote a versão e migre antes dela.

## Raiz na 1.0

Na 1.0.0 a raiz `tempest_fastapi_sdk` fica só com o **núcleo**, como o FastAPI faz com `from fastapi import FastAPI, APIRouter, Depends`. Todo o resto vem do subpacote do domínio. Use esta seção para saber o que continua na raiz e como trocar os seus imports antes da 1.0.0.

O núcleo são 16 nomes:

| Para quê | Nomes |
| --- | --- |
| Aplicação | `TempestAPIRouter`, `register_exception_handlers`, `run_server` |
| Camadas | `BaseModel`, `BaseRepository`, `BaseService`, `BaseController`, `Controller` |
| Schemas | `BaseSchema`, `BaseResponseSchema` |
| Banco | `AsyncDatabaseManager` |
| Exceções | `AppException`, `NotFoundException`, `ConflictException`, `ForbiddenException`, `UnauthorizedException` |

```python
from tempest_fastapi_sdk import BaseRepository, BaseService, NotFoundException
from tempest_fastapi_sdk.auth import UserAuthService
from tempest_fastapi_sdk.utils import PasswordUtils
```

Desde a 0.391.0, `from tempest_fastapi_sdk import X` com `X` fora do núcleo **continua funcionando** e devolve o mesmo objeto que `tempest_fastapi_sdk.<subpacote>.X`, mas emite `TempestDeprecationWarning` com o import novo. O `__all__` da raiz já tem só o núcleo (mais `__version__`), então `from tempest_fastapi_sdk import *` não avisa. O seu type-checker continua aceitando o import antigo até a 1.0.0 (`tests/core/test_root_deprecation.py` roda `mypy --strict` sobre ele).

Um `app.py` que importa um nome de cada lado na primeira linha, `from tempest_fastapi_sdk import BaseModel, PasswordUtils`, e imprime `BaseModel.__name__` e `PasswordUtils.__name__` dentro de `main()`.

Rodando `python app.py` (0.391.0):

```text
app.py:1: TempestDeprecationWarning: tempest_fastapi_sdk.PasswordUtils is deprecated since 0.391.0 and is removed in 1.0.0; use tempest_fastapi_sdk.utils.PasswordUtils instead. Import it with: from tempest_fastapi_sdk.utils import PasswordUtils
  from tempest_fastapi_sdk import BaseModel, PasswordUtils
BaseModel PasswordUtils
```

`BaseModel` é núcleo e não avisa; `PasswordUtils` avisa uma vez e diz a linha que você escreve no lugar.

### Migrar os imports

1. Ache os imports afetados rodando a suíte com as depreciações do SDK como erro:

    ```bash
    uv run pytest -W error::tempest_fastapi_sdk.core.TempestDeprecationWarning
    ```

    Cada módulo que importa da raiz um nome fora do núcleo para na coleta com a mensagem acima, que já traz o import certo.

2. Troque cada import pelo que a mensagem manda, deixando na raiz só o núcleo:

    ```diff
    -from tempest_fastapi_sdk import BaseModel, PasswordUtils
    +from tempest_fastapi_sdk import BaseModel
    +from tempest_fastapi_sdk.utils import PasswordUtils
    ```

3. Deixe o filtro `error::tempest_fastapi_sdk.core.TempestDeprecationWarning` no `filterwarnings` do seu `pyproject.toml`, para um import novo da raiz não voltar.

!!! tip "Onde mora cada nome"
    A [Superfície de topo](reference/top.md) da referência lista o núcleo e, para cada outro nome da raiz, o subpacote de onde importá-lo.

## Para quem contribui com o SDK

Toda depreciação é uma entrada de `DEPRECATIONS` em `tempest_fastapi_sdk/core/deprecation.py`, com o módulo, o nome antigo, o novo, a versão que depreciou (`since`) e a que remove (`removed_in`). Os helpers recusam nome que não está registrado:

- `deprecated_module_getattr(__name__, globals())` vira o `__getattr__` do módulo que perdeu o nome: o nome antigo resolve para o novo e avisa uma vez por processo.
- `@renamed_parameter("antigo")` aceita o parâmetro com o nome velho, avisa e repassa com o nome novo; passar os dois levanta `TypeError`.
- `warn_deprecated(find_deprecation(...))` serve ao nome antigo que continua definido no código, como `test_database`.
- Os nomes da raiz fora do núcleo não são escritos um a um: `root_export_deprecations()` deriva uma entrada por nome do mapa de nomes da raiz (`tempest_fastapi_sdk/_root_exports.py`), e o `tests/test_root_import_guard.py` falha quando um módulo, teste, template ou página deste repositório importa um deles da raiz.

O guard `tests/test_deprecation_registry_guard.py` falha quando a versão do SDK alcança o `removed_in` de alguma entrada, quando a janela é menor que 10 minors, quando uma entrada marca remoção numa versão 0.x ou quando um dos nomes não resolve. O `tests/test_changelog_migration_guard.py` falha quando uma entrada de `[Unreleased]` marcada com **Quebra** não tem a linha **Migração:**.

## Recap

- Nome público renomeado ou removido continua funcionando por pelo menos 10 minors, e nada sai antes da 1.0.0.
- O aviso é `TempestDeprecationWarning`, subclasse de `DeprecationWarning`, com o nome novo e a versão de remoção.
- `error::tempest_fastapi_sdk.core.TempestDeprecationWarning` no `filterwarnings` faz a sua suíte falhar no primeiro uso.
- `warnings.filterwarnings("ignore", category=TempestDeprecationWarning)` silencia só o SDK.
- Toda quebra no CHANGELOG traz uma linha **Migração:**.
- Na 1.0.0 a raiz fica só com o núcleo de 16 nomes; desde a 0.391.0 os outros avisam com o import do subpacote.
