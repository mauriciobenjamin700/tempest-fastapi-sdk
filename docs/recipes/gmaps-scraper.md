---
description: "Use para rodar o sidecar gosom/google-maps-scraper endurecido em Docker e consumir POIs via GmapsScraperClient, GmapsScraperSettings, PlacesBackend e FakeGmapsScraperClient."
---

# Google Maps scraper (sidecar gosom)

Precisa descobrir comércios e pontos de interesse perto de uma coordenada a
partir do Google Maps sem depender da cota paga da Google Places API? O módulo
`tempest_fastapi_sdk.integrations.places.gmaps_scraper` entrega um cliente
assíncrono para o sidecar `gosom/google-maps-scraper` com endurecimento
embutido na assinatura, limpeza garantida de jobs e compatibilidade direta com
o protocolo `PlacesBackend`.

O que vem pronto:

- **`GmapsScraperSettings`** e **`GmapsScraperHTTPKwargs`** — mixin opt-in
  (`GMAPS_SCRAPER_ENABLED=False` por padrão) com validação de URL em produção e
  guardas de tempo (`GMAPS_SCRAPER_MAX_TIME_SECONDS >= 180`).
- **`gmaps_scraper_http_client`** — factory sobre `HTTPClient` que recusa
  `base_url` vazia.
- **`GmapsScraperClient`** — cria o job (`POST /api/v1/jobs`), faz polling até
  `"ok"` ou `"failed"`, baixa e parseia o CSV e **sempre** executa
  `DELETE /api/v1/jobs/{job_id}` no `finally`. Implementa `PlacesBackend`.
- **`parse_gmaps_csv`** — parser puro com `csv.DictReader` que deduplica por
  `place_id`, normaliza telefone brasileiro (`+55 DD ...`), converte os 27
  estados do Brasil para UF e tolera `complete_address` malformado.
- **`GmapsScraperJobError`** — exceção `AppException` (`502`,
  `GMAPS_SCRAPER_JOB_ERROR`, traduzida em `pt-BR` e `en-US`) para job falho ou
  estouro de `wait_seconds`.
- **`FakeGmapsScraperClient`** — dublê em memória em
  `tempest_fastapi_sdk.testing.fakes` (e `tempest_fastapi_sdk.testing`) para
  testes sem container e sem rede.

Nenhum extra adicional é necessário: `httpx` e `csv` já fazem parte da base do
SDK.

!!! info "O cliente vem do `tempest-integrations`"
    O núcleo mora no [`tempest-integrations`](https://mauriciobenjamin700.github.io/tempest-integrations/), que o SDK instala e
    reexporta. Fora do FastAPI, como em Django ou num script, importe de
    `tempest_integrations.places.gmaps_scraper`.

## Quando usar (e quando evitar)

Use esta integração quando você precisa de um sidecar opcional para enriquecer
catálogos locais (por exemplo em pipelines em lote ou jobs de descoberta) e
quer manter o resto do serviço isolado atrás de `PlacesBackend`.

Evite expor o sidecar diretamente na rede pública ou usá-lo no caminho síncrono
de uma requisição HTTP de usuário: cada job leva segundos a minutos e o SDK
exige `max_time >= 180s` (o mínimo que se espera que o sidecar aceite — não
medido aqui). Para consultas rápidas e gratuitas sobre
dados abertos, prefira [`OverpassPlacesBackend`](places.md).

## Hardening do sidecar (Dockerfile e Docker Compose)

O sidecar `gosom/google-maps-scraper` acessa a internet para consultar o Google
Maps. Espera-se (não medido aqui) que o container rode sem
root, sem filesystem gravável, sem porta exposta no host, sem telemetria, sem
baixar navegadores Playwright e sem egress para serviços de descoberta de IP —
é isso que a configuração abaixo retira dele.

!!! note "O que foi e o que não foi medido"
    Nenhum container subiu para escrever esta receita. O comportamento do
    sidecar — que ele funcione sem root e com `read_only: true`, o efeito de
    `DISABLE_TELEMETRY` e de `SCRAPEMATE_SKIP_PLAYWRIGHT_BROWSER_INSTALL`, os
    hosts de descoberta de IP que ele consulta, a API sem autenticação e a
    recusa de `max_time` abaixo de 3 minutos — não foi verificado; é a
    expectativa que motiva a configuração abaixo.
    O que o SDK garante (`build_job`, o `DELETE` no `finally`, a validação de
    `job_id` e de `max_time_seconds`) é coberto por
    `tests/integrations/places/test_gmaps_scraper.py`. Antes de produção, suba
    o Compose abaixo e confira um job ponta a ponta.

### Dockerfile endurecido

Fixe a imagem por digest `sha256` em vez de `:latest` flutuante. Antes de
atualizar a imagem, consulte o digest oficial com
`docker buildx imagetools inspect ghcr.io/gosom/google-maps-scraper:latest` e
substitua o hash abaixo pelo digest verificado para a arquitetura do seu host.

```dockerfile
# Atualize o digest via:
# docker buildx imagetools inspect ghcr.io/gosom/google-maps-scraper:latest
FROM ghcr.io/gosom/google-maps-scraper@sha256:0000000000000000000000000000000000000000000000000000000000000000

ENV DISABLE_TELEMETRY=1 \
    SCRAPEMATE_SKIP_PLAYWRIGHT_BROWSER_INSTALL=1

USER 10001:10001
```

### Bloco `docker-compose.yaml` endurecido

Mantenha o serviço sob `profiles: ["gmaps"]` para que ele só suba quando o
operador ativar o perfil explicitamente (`docker compose --profile gmaps up`),
sem bloco `ports:` (acessível apenas pela rede interna do Compose) e com
`extra_hosts` apontando para `127.0.0.1` os endpoints de descoberta de IP
externo que se espera que o scraper consulte (não medido aqui).

```yaml
services:
  gmaps-scraper:
    build:
      context: ./docker/gmaps-scraper
      dockerfile: Dockerfile
    profiles:
      - gmaps
    command:
      - "-web"
      - "-addr"
      - ":8080"
      - "-data-folder"
      - "/tmp/gmaps-data"
    environment:
      DISABLE_TELEMETRY: "1"
      SCRAPEMATE_SKIP_PLAYWRIGHT_BROWSER_INSTALL: "1"
    extra_hosts:
      - "api.ipify.org:127.0.0.1"
      - "ifconfig.me:127.0.0.1"
      - "icanhazip.com:127.0.0.1"
      - "ident.me:127.0.0.1"
      - "ifconfig.co:127.0.0.1"
    user: "10001:10001"
    read_only: true
    tmpfs:
      - /tmp:rw,noexec,nosuid,size=256m
    cap_drop:
      - ALL
    security_opt:
      - "no-new-privileges:true"
    cpus: 1.0
    mem_limit: 512m
    pids_limit: 128
    restart: unless-stopped
```

!!! warning "Sem `ports:` no Compose"
    Não medido aqui: a expectativa é que o
    `gosom/google-maps-scraper` não implemente autenticação na API
    `/api/v1/jobs`. Nesse caso, publicar a porta `8080` no host permite que
    qualquer cliente na rede submeta jobs arbitrários. Deixe o sidecar acessível apenas pelo nome interno do
    serviço (`http://gmaps-scraper:8080`) na rede privada do Compose.

## Configuração com `GmapsScraperSettings`

Componha `GmapsScraperSettings` com `EnvironmentSettings` e `BaseAppSettings`
por último. Por depender de sidecar, `GMAPS_SCRAPER_ENABLED` começa como
`False`: em produção, o boot só exige `GMAPS_SCRAPER_URL` quando a flag está
ligada.

```python
from tempest_fastapi_sdk.geo import Coordinate, PlaceSchema
from tempest_fastapi_sdk.integrations.places.gmaps_scraper import (
    GmapsScraperClient,
    gmaps_scraper_http_client,
)
from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    EnvironmentSettings,
    GmapsScraperSettings,
)


class AppSettings(EnvironmentSettings, GmapsScraperSettings, BaseAppSettings):
    """Configuração do serviço com sidecar opcional do Google Maps scraper."""


async def raspar_arredores(settings: AppSettings) -> list[PlaceSchema]:
    """Cria o cliente a partir das settings e executa um job por palavra-chave."""
    http = gmaps_scraper_http_client(**settings.gmaps_scraper_http_kwargs())
    client = GmapsScraperClient(
        http,
        default_keywords=("padaria", "farmácia"),
        max_time_seconds=settings.GMAPS_SCRAPER_MAX_TIME_SECONDS,
        poll_seconds=settings.GMAPS_SCRAPER_POLL_SECONDS,
        wait_seconds=settings.GMAPS_SCRAPER_WAIT_SECONDS,
    )
    origem = Coordinate(latitude=-5.0892, longitude=-42.8019)
    try:
        return await client.scrape(
            origem,
            keywords=["padaria", "supermercado"],
            radius_m=800,
        )
    finally:
        await http.aclose()
```

### Hardening na assinatura de `build_job`

`GmapsScraperClient.build_job` fixa `fast_mode=True` e `email=False`, converte
`max_time_seconds` para nanossegundos do Go (`max_time_seconds * 1_000_000_000`)
e **não aceita** `fast_mode`, `email` nem `proxies` como parâmetros. Assim o
consumidor não dispara Chromium headless nem roteia tráfego por proxies por
engano.

```python
from pydantic import JsonValue

from tempest_fastapi_sdk.geo import Coordinate
from tempest_fastapi_sdk.integrations.places.gmaps_scraper import GmapsScraperClient


def montar_payload() -> dict[str, JsonValue]:
    """Gera o payload JSON endurecido enviado em POST /api/v1/jobs."""
    origem = Coordinate(latitude=-23.5505, longitude=-46.6333)
    return GmapsScraperClient.build_job(
        origem,
        keywords=["cafeteria"],
        radius_m=1000,
        max_time_seconds=180,
    )
```

## Uso atrás de `PlacesBackend`

`GmapsScraperClient` satisfaz o protocolo `PlacesBackend`. Quando o seu serviço
depende apenas de `PlacesBackend`, trocar entre `OverpassPlacesBackend`,
`GmapsScraperClient` e `FakeGmapsScraperClient` não muda uma linha de lógica de
domínio.

```python
from tempest_fastapi_sdk.exceptions import GmapsScraperJobError
from tempest_fastapi_sdk.geo import Coordinate, PlacesBackend, PlaceSchema


async def descobrir_comercios(
    backend: PlacesBackend,
    origem: Coordinate,
) -> list[PlaceSchema]:
    """Consulta POIs usando qualquer implementação de PlacesBackend."""
    try:
        return await backend.search_nearby(origem, radius_m=800)
    except GmapsScraperJobError:
        return []
```

Em `GmapsScraperClient.search_nearby(coordinate, radius_m=800, included_types=...)`,
`included_types` sobrescreve as palavras-chave da chamada; quando omitido, o
cliente usa `default_keywords` configurado no construtor. O SDK não embute
nenhuma lista fixa de categorias de comércio — o serviço escolhe os termos que
fazem sentido para o próprio domínio.

## Parser puro (`parse_gmaps_csv`)

Use `parse_gmaps_csv` quando você já possui o CSV baixado de um job (por
exemplo em uma fixture ou snapshot em disco) e quer normalizá-lo sem rede.

```python
from tempest_fastapi_sdk.geo import PlaceSchema
from tempest_fastapi_sdk.integrations.places.gmaps_scraper import parse_gmaps_csv


def normalizar_snapshot(csv_text: str) -> list[PlaceSchema]:
    """Converte o CSV do sidecar em registros PlaceSchema deduplicados."""
    return parse_gmaps_csv(csv_text)
```

O parser aplica as seguintes regras:

- Deduplica por `place_id` (mantém a primeira ocorrência) e ignora linhas sem
  `place_id`, sem `title` ou sem coordenada numérica WGS84 válida.
- Converte `review_rating` zerado (`"0"`, `"0.0"`, vazio) para `None`.
- Lê `complete_address` via `json.loads` tolerando JSON malformado, extraindo
  `borough`, `city`, `postal_code` e normalizando os 27 estados brasileiros
  para a sigla UF (incluindo acentos e prefixos como `"State of Piauí"`).
- Normaliza telefones brasileiros (`"(86)99407-0266"` → `"+55 86 99407-0266"`)
  para compatibilidade com a Google Places API, preservando números
  internacionais estrangeiros e `0800`.

## Testes offline com `FakeGmapsScraperClient`

Use `FakeGmapsScraperClient` para testar serviços que dependem de
`GmapsScraperClient` ou `PlacesBackend` sem subir o container Docker.

```python
from tempest_fastapi_sdk.exceptions import GmapsScraperJobError
from tempest_fastapi_sdk.geo import Coordinate, PlaceSchema
from tempest_fastapi_sdk.testing.fakes import FakeGmapsScraperClient


async def testar_servico_offline() -> list[PlaceSchema]:
    """Exercita busca por raio e falha simulada sem sidecar Docker."""
    fake = FakeGmapsScraperClient(default_keywords=("padaria",))
    origem = Coordinate(latitude=-5.0892, longitude=-42.8019)
    fake.add_place(
        PlaceSchema(
            source="gmaps_scraper",
            external_id="ChIJ-1",
            name="Padaria Central",
            coordinate=origem,
            phone="+55 86 99407-0266",
            state="PI",
        )
    )
    encontrados = await fake.search_nearby(origem, radius_m=500)

    fake.fail_next(GmapsScraperJobError(job_id="job-1", status="failed"))
    try:
        await fake.scrape(origem, keywords=["padaria"])
    except GmapsScraperJobError:
        pass
    return encontrados
```

## Pegadinhas

- **Limpeza garantida no `finally`**: `GmapsScraperClient.scrape` sempre envia
  `DELETE /api/v1/jobs/{job_id}` mesmo quando o job termina em `"failed"` ou
  estoura `wait_seconds`. Se o próprio `DELETE` falhar, o cliente registra um
  `WARNING` e preserva a exceção original.
- **`job_id` contra path traversal**: qualquer `id` retornado pelo sidecar
  contendo `..`, `/`, `\`, `?`, `#`, `%` ou espaços é recusado com `ValueError`
  antes de montar o caminho HTTP.
- **`max_time` mínimo de 180 s**: a expectativa (não medida aqui) é que o
  `gosom/google-maps-scraper` rejeite valores abaixo de 3 minutos. O SDK recusa antes de chamar o sidecar: `build_job` levanta
  `ValueError("max_time_seconds must be >= 180")` e `GmapsScraperSettings`
  recusa `GMAPS_SCRAPER_MAX_TIME_SECONDS` menor que `180` com
  `ValidationError`.

## Recap

- Suba o `gosom/google-maps-scraper` como sidecar opcional (`profiles: ["gmaps"]`),
  fixado por digest `sha256`, sem `ports:`, não-root, `read_only: true`,
  `cap_drop: [ALL]` e bloqueando endpoints de IP externo via `extra_hosts`.
- Componha `GmapsScraperSettings` (opt-in por padrão) e crie o cliente HTTP com
  `gmaps_scraper_http_client(**settings.gmaps_scraper_http_kwargs())`.
- Use `GmapsScraperClient` diretamente (`scrape`) ou atrás de `PlacesBackend`
  (`search_nearby`), e teste offline com `FakeGmapsScraperClient`.
- Veja a assinatura completa na
  [referência de `integrations.places.gmaps_scraper`](../reference/integrations-payments/integrations-places-gmaps-scraper.md).
