# Testes

Use esta página para montar a suíte de um serviço do SDK: pytest +
pytest-asyncio + `httpx.AsyncClient`, com o lifespan do app rodando, login de
verdade e o LLM trocado por um fake.

!!! note "`from src... import` em qualquer subpasta de `tests/`"
    O `pyproject.toml` que o `tempest new` gera traz `pythonpath = ["."]` no `[tool.pytest.ini_options]`. Sem isso, o pytest põe no `sys.path` a primeira pasta **sem** `__init__.py` acima do arquivo de teste: `tests/repositories/test_user.py` sem `tests/repositories/__init__.py`, ou `pytest tests/repositories`, falha na coleta com `ModuleNotFoundError: No module named 'src'`. Projeto gerado antes da 0.323.0 ganha a linha à mão:

    ```toml
    [tool.pytest.ini_options]
    asyncio_mode = "auto"
    pythonpath = ["."]
    testpaths = ["tests"]
    ```

Cada tema mora numa subpágina; a ordem abaixo é o caminho de leitura recomendado.

## Onde está cada tarefa

| Subpágina | O que resolve |
| --- | --- |
| [App, login e fakes](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/testing/app.md) | Subir o app no teste, login de verdade, LLM fake numa rota, o envelope de erro e a documentação contra as rotas. |
| [Banco, helpers e factories](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/testing/database.md) | Repository contra SQLite, os helpers de `testing`, sessões que se sobrepõem e as factories de model. |
| [A suíte em paralelo](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/testing/parallel.md) | A suíte espalhada pelos núcleos com o `tempest test`, um banco por worker, e o teste que só falha ali. |

## Recap

- A bateria é pytest + pytest-asyncio + `httpx.AsyncClient`, sem tocar no
  banco de produção: teste de rota roda o lifespan sobre um SQLite em arquivo
  temporário, teste de repository usa SQLite em memória.
- Signup → login → `/auth/me` roda pelo `make_auth_router` de verdade; o
  fixture `auth_headers` entrega o header para as suas rotas protegidas.
- As fixtures compartilhadas ficam no `conftest.py` do seu projeto — o SDK
  entrega os helpers, não as fixtures, para não exigir `pytest` importável em
  runtime de produção.
- `create_test_engine`, `make_test_database` e `make_test_session` cobrem o caso em que
  você não quer um `AsyncDatabaseManager` inteiro (sem `lifespan`, sem probe de
  health) — e conferem chave estrangeira, então o teste semeia o pai antes do
  filho.
- Sessões que se sobrepõem (`gather`, task ao lado, duas requisições em voo)
  pedem SQLite em arquivo no `tmp_path`: em memória todas dividem uma conexão
  e não ficam isoladas.
- `ModelFactory` + `seq` tiram o boilerplate de campo obrigatório: default
  declarado uma vez, override por teste, e o índice da linha chega ao callable
  para coluna única continuar única em `create_many`.
- Teste de endpoint sobe o app com `AsyncClient` e substitui dependência por
  `dependency_overrides` — o mesmo lugar onde entra um
  [fake »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/fakes.md) em vez do provedor real, como o `FakeStructuredBackend`
  no lugar do `OllamaGenerator`.
- `tempest test` (e `tempest check`) espalha a suíte pelos núcleos com o
  pytest-xdist do extra `[tests]`, por padrão; teste que só falha em
  paralelo é problema de isolamento até rodar sozinho e falhar também.
