---
description: "Use para buscar POIs com OverpassPlacesBackend (OSM) ou GooglePlacesClient (Google Places v1) sobre o protocolo PlacesBackend; cobre PlaceSchema, Place Details, settings e FakePlacesBackend."
---

# Lugares e POIs (Overpass e Google Places)

Precisa listar restaurantes, farmácias, padarias ou comércios perto de uma
coordenada — sem pagar via OpenStreetMap ou com os dados comerciais da Google
Places API (New) v1? O SDK entrega o mesmo contrato nos dois caminhos:

- **`PlaceSchema`** — schema normalizado de um ponto de interesse, com campos
  opcionais comuns entre fontes (Overpass, Google Places e scrapers), mais
  `raw_data` com o payload bruto do provedor.
- **`PlacesBackend`** (e **`BoundingBoxPlacesBackend`**) — protocolo
  `@runtime_checkable` que isola o seu serviço do provedor de POIs.
- **`OverpassPlacesBackend`** (`tempest_fastapi_sdk.geo`) — cliente assíncrono
  para a Overpass API do OpenStreetMap, com busca por raio (`search_nearby`),
  busca por retângulo (`search_bbox`), consulta de tags por `osm_id`
  (`fetch_tags`), validação contra injeção em Overpass QL e retry com backoff
  exponencial.
- **`GooglePlacesClient`** (`tempest_fastapi_sdk.integrations.places.google_places`) —
  cliente assíncrono para a Google Places API (New) v1, implementando o mesmo
  `PlacesBackend` (`search_nearby`), mais `get_place_details`,
  `get_place_website`, a fábrica `google_places_http_client`, o mixin
  `GooglePlacesSettings` e os parsers offline `parse_google_places` /
  `parse_google_place`.

Nada exige extra adicional: `httpx` já faz parte da instalação base do SDK.

!!! info "O cliente do Google Places vem do `tempest-integrations`"
    O núcleo mora no [`tempest-integrations`](https://mauriciobenjamin700.github.io/tempest-integrations/), que o SDK instala e
    reexporta. Fora do FastAPI, como em Django ou num script, importe de
    `tempest_integrations.places.google_places`.

## Busca por raio (`search_nearby`)

Use `search_nearby` quando você tem um ponto de referência (por exemplo, a
posição do usuário ou o centro de um bairro) e quer os comércios e amenidades
nomeados dentro de um raio em metros.

```python
import httpx

from tempest_fastapi_sdk.geo import (
    Coordinate,
    OverpassPlacesBackend,
    PlaceSchema,
)


async def buscar_arredores() -> list[PlaceSchema]:
    """Busca POIs nomeados em um raio de 600 m a partir da Praça da Sé."""
    origem = Coordinate(latitude=-23.5505, longitude=-46.6333)
    async with httpx.AsyncClient() as client:
        backend = OverpassPlacesBackend(
            user_agent="meu-app/1.0 (https://meu-app.example.com)",
            client=client,
        )
        return await backend.search_nearby(origem, radius_m=600, timeout_s=45)
```

Se você não passar `client=`, o próprio `OverpassPlacesBackend` abre e fecha um
`httpx.AsyncClient` interno via `async with`:

```python
from tempest_fastapi_sdk.geo import (
    Coordinate,
    OverpassPlacesBackend,
    PlaceSchema,
)


async def buscar_com_cliente_proprio() -> list[PlaceSchema]:
    """Deixa o backend abrir e encerrar o cliente HTTP no contexto async."""
    origem = Coordinate(latitude=-23.5505, longitude=-46.6333)
    async with OverpassPlacesBackend(
        user_agent="meu-app/1.0 (https://meu-app.example.com)",
    ) as backend:
        return await backend.search_nearby(origem, radius_m=800)
```

A consulta enviada à Overpass inclui `node` e `way` com `["name"]["shop"]` e
`["name"]["amenity"~...]` e termina com `out center;`. Para elementos `way`, o
parser `parse_overpass_places` lê `center.lat`/`center.lon` automaticamente e
descarta qualquer elemento sem `tags.name`.

## Busca por retângulo (`search_bbox`)

Use `search_bbox` quando você precisa cobrir um quadrante inteiro ou a área
visível de um mapa em uma única consulta, reduzindo o número de chamadas à
instância pública da Overpass.

```python
import httpx

from tempest_fastapi_sdk.geo import (
    BoundingBox,
    OverpassPlacesBackend,
    PlaceSchema,
)


async def buscar_no_quadrante() -> list[PlaceSchema]:
    """Consulta todos os POIs nomeados dentro de uma bounding box."""
    caixa = BoundingBox(
        min_latitude=-23.56,
        max_latitude=-23.54,
        min_longitude=-46.65,
        max_longitude=-46.62,
    )
    async with httpx.AsyncClient() as client:
        backend = OverpassPlacesBackend(
            user_agent="meu-app/1.0 (https://meu-app.example.com)",
            client=client,
            amenity_types=("cafe", "restaurant", "pharmacy"),
        )
        return await backend.search_bbox(caixa, timeout_s=120)
```

`BoundingBox` é convertido para a ordem exigida pela Overpass QL
`(sul, oeste, norte, leste)` = `(min_latitude, min_longitude, max_latitude, max_longitude)`.
Passe `amenity_types=()` se quiser consultar apenas elementos com tag `shop`.

## Consultar tags de um elemento (`fetch_tags`)

Use `fetch_tags` quando você já guardou o `external_id` de um `PlaceSchema`
(por exemplo `"node/123456"` ou `"way/789012"`) e precisa ler todas as tags
cruas do OpenStreetMap, como `opening_hours`, `cuisine` ou `wheelchair`.

```python
import httpx

from tempest_fastapi_sdk.geo import OverpassPlacesBackend


async def ler_tags_do_local(osm_id: str) -> dict[str, str]:
    """Busca o dicionário de tags OSM de um elemento específico."""
    async with httpx.AsyncClient() as client:
        backend = OverpassPlacesBackend(
            user_agent="meu-app/1.0 (https://meu-app.example.com)",
            client=client,
        )
        return await backend.fetch_tags(osm_id, timeout_s=30)
```

O formato aceito é estritamente `node/<id>`, `way/<id>` ou `relation/<id>` com
identificador numérico inteiro positivo. Qualquer valor fora desse padrão —
incluindo tentativas de injeção de Overpass QL — levanta `ValueError` antes de
qualquer chamada de rede. A mesma proteção vale para cada nome em
`amenity_types` (apenas `^[a-z0-9_]+$`).

## Parser puro (`parse_overpass_places`)

Use `parse_overpass_places` quando você já possui um payload JSON retornado
pela Overpass (por exemplo salvo em cache, arquivo ou fixture) e quer convertê-lo
em `list[PlaceSchema]` sem fazer I/O.

```python
from pydantic import JsonValue

from tempest_fastapi_sdk.geo import PlaceSchema, parse_overpass_places

payload: dict[str, JsonValue] = {
    "elements": [
        {
            "type": "way",
            "id": 987654,
            "center": {"lat": -23.5614, "lon": -46.6559},
            "tags": {
                "name": "Padaria Paulista",
                "shop": "bakery",
                "addr:street": "Av. Paulista",
                "addr:housenumber": "1000",
                "addr:suburb": "Bela Vista",
                "addr:city": "São Paulo",
                "addr:state": "SP",
                "addr:postcode": "01310-100",
                "contact:phone": "+55 11 3000-0000",
                "contact:website": "https://padaria.example.com",
            },
        }
    ]
}

locais: list[PlaceSchema] = parse_overpass_places(payload)
```

Cada `PlaceSchema` recebe `source="overpass"`, `external_id=f"{type}/{id}"`,
endereço montado de `addr:street`, `addr:housenumber`, `addr:suburb` (ou
`addr:neighbourhood`), `addr:city`, `addr:state` e `addr:postcode`, telefone de
`phone`/`contact:phone`, site de `website`/`contact:website`, categorias de
`shop`/`amenity` e o elemento bruto em `raw_data`.

## Protocolo `PlacesBackend` e testes com `FakePlacesBackend`

Use o protocolo `PlacesBackend` na assinatura dos seus serviços para trocar o
provedor sem alterar regra de negócio — e injete `FakePlacesBackend` nos testes
unitários para rodar offline com filtragem real por raio (Haversine) e por
bounding box.

```python
from tempest_fastapi_sdk.geo import Coordinate, PlacesBackend, PlaceSchema
from tempest_fastapi_sdk.testing.fakes import FakePlacesBackend


async def listar_cafes_proximos(
    backend: PlacesBackend,
    centro: Coordinate,
) -> list[str]:
    """Retorna os nomes dos cafés encontrados em até 500 m do centro."""
    locais: list[PlaceSchema] = await backend.search_nearby(centro, radius_m=500)
    return [local.name for local in locais if "cafe" in local.categories]


async def exemplo_teste() -> list[str]:
    """Exercita o serviço completamente offline usando FakePlacesBackend."""
    centro = Coordinate(latitude=-23.5505, longitude=-46.6333)
    fake = FakePlacesBackend(
        [
            PlaceSchema(
                source="overpass",
                external_id="node/1",
                name="Café da Praça",
                coordinate=centro,
                categories=["cafe"],
            )
        ]
    )
    return await listar_cafes_proximos(fake, centro)
```

O `FakePlacesBackend` registra `nearby_queries`, `bbox_queries`, `tag_queries`
e `calls`, além de aceitar `add_place(...)`, `add_tags(...)` e `fail_next(...)`.

## Limites da Overpass pública e retries

A instância pública em `https://overpass-api.de/api/interpreter` impõe regras
de uso estritas que o `OverpassPlacesBackend` trata por padrão:

!!! warning "Política de uso da instância pública"
    - **Header `User-Agent` obrigatório:** medido em 2026-12-03 com um
      `POST` por agente em `overpass-api.de/api/interpreter`, a Overpass
      pública respondeu HTTP `406` sem `User-Agent`, com `curl/8.0` e com
      `python-httpx/0.28.1`, e `200` para um agente que identifica a
      aplicação. O construtor recusa agente vazio, só espaços, `curl` e
      `python-httpx` com `ValueError` imediatamente.
    - **Rate limit e sobrecarga (`429`, `502`, `503`, `504`):** por padrão o
      backend faz 3 tentativas com backoff exponencial via `RetryPolicy`. Você
      pode passar um `RetryPolicy` próprio ou injetar um `HTTPClient` já
      configurado com circuit-breaker.
    - **Consultas grandes:** prefira `search_bbox` por quadrantes ou hospede
      sua própria instância Overpass quando precisar de alto volume contínuo.

```python
from tempest_fastapi_sdk.geo import (
    DEFAULT_OVERPASS_RETRY_STATUSES,
    OverpassPlacesBackend,
)
from tempest_fastapi_sdk.utils.retry import RetryPolicy

policy = RetryPolicy(
    max_attempts=4,
    backoff_initial_seconds=1.5,
    backoff_max_seconds=12.0,
    retry_statuses=DEFAULT_OVERPASS_RETRY_STATUSES,
)
backend = OverpassPlacesBackend(
    user_agent="meu-app/1.0 (contato@meu-app.example.com)",
    retry_policy=policy,
)
```

Veja a referência completa em [`tempest_fastapi_sdk.geo`](../reference/web-ui-utils/geo.md)
e [`tempest_fastapi_sdk.integrations.places.google_places`](../reference/integrations-payments/integrations-places-google-places.md).

## Google Places API (New) v1 (`GooglePlacesClient`)

Use `GooglePlacesClient` quando o serviço precisa de dados da Google Places API
(New) v1 — como avaliações (`rating`), telefones internacionais e `websiteUri` —
mantendo exatamente o mesmo protocolo `PlacesBackend` do `OverpassPlacesBackend`.

### Configurar com `GooglePlacesSettings` e `google_places_http_client`

Use `GooglePlacesSettings` para ler `GOOGLE_PLACES_API_KEY`,
`GOOGLE_PLACES_BASE_URL`, `GOOGLE_PLACES_TIMEOUT` e `GOOGLE_PLACES_ENABLED`, e
passe `**settings.google_places_http_kwargs()` para `google_places_http_client`.
A fábrica anexa a chave no header `X-Goog-Api-Key` (nunca na query string) e
recusa credenciais vazias no boot.

```python
from tempest_fastapi_sdk.geo import Coordinate, PlacesBackend, PlaceSchema
from tempest_fastapi_sdk.integrations.places.google_places import (
    GooglePlacesClient,
    google_places_http_client,
)
from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    EnvironmentSettings,
    GooglePlacesSettings,
)


class AppSettings(GooglePlacesSettings, EnvironmentSettings, BaseAppSettings):
    """Configurações da aplicação com validação de produção para Google Places."""


async def buscar_com_google_places(settings: AppSettings) -> list[PlaceSchema]:
    """Busca padarias e cafés próximos usando GooglePlacesClient via PlacesBackend."""
    origem = Coordinate(latitude=-23.5505, longitude=-46.6333)
    async with google_places_http_client(
        **settings.google_places_http_kwargs()
    ) as http:
        client = GooglePlacesClient(http)
        backend: PlacesBackend = client
        return await backend.search_nearby(origem, radius_m=800)
```

Em produção (`ENV=production`), `EnvironmentSettings` bloqueia o boot quando
`GOOGLE_PLACES_ENABLED=true` e `GOOGLE_PLACES_API_KEY` está vazio. Para subir o
serviço sem a integração configurada, defina `GOOGLE_PLACES_ENABLED=false` — o
mixin pula a checagem de produção e inclui `"google_places"` em
`settings.disabled_integrations()`.

### Filtros, `field_mask` enxuto e detalhes (`get_place_details` / `get_place_website`)

Use `included_types` e `max_results` (1 a 20) em `search_nearby` para filtrar
tipos Table A do Google Places. O `DEFAULT_NEARBY_FIELD_MASK` pede apenas os
campos normalizados por `PlaceSchema` (`places.id`, `places.displayName`,
`places.formattedAddress`, `places.location`, `places.types`, `places.rating`,
`places.internationalPhoneNumber`, `places.websiteUri`) para evitar cobrança
por campos desnecessários.

Para buscar detalhes ou apenas o site de um local pelo `place_id`, use
`get_place_details` ou `get_place_website`: ambos validam `place_id` contra
path traversal (`/`, `\`, `..`) com `ValueError`, aplicam percent-encoding e
retornam `None` quando o Google responde `404`.

```python
from tempest_fastapi_sdk.exceptions import GooglePlacesException
from tempest_fastapi_sdk.geo import Coordinate, PlaceSchema
from tempest_fastapi_sdk.integrations.places.google_places import (
    GooglePlacesClient,
    google_places_http_client,
)


async def enriquecer_sites_proximos(api_key: str) -> list[str]:
    """Busca farmácias próximas e resolve o site oficial via get_place_website."""
    origem = Coordinate(latitude=-23.5505, longitude=-46.6333)
    sites: list[str] = []
    async with google_places_http_client(api_key) as http:
        client = GooglePlacesClient(http)
        try:
            locais: list[PlaceSchema] = await client.search_nearby(
                origem,
                radius_m=1000,
                included_types=("pharmacy",),
                max_results=10,
            )
            for local in locais:
                site: str | None = local.website_uri or await client.get_place_website(
                    local.external_id
                )
                if site is not None:
                    sites.append(site)
        except GooglePlacesException as exc:
            raise RuntimeError(
                f"Google Places falhou ({exc.upstream_status}): {exc.reason}"
            ) from exc
    return sites
```

Qualquer erro HTTP diferente de `404` (ou falha de transporte/circuit breaker)
levanta `GooglePlacesException` (`status_code=502`, `code="GOOGLE_PLACES_ERROR"`,
com `upstream_status` e `reason` em `details` e traduções PT-BR/EN-US prontas no
catálogo de exceções).

### Parser puro do Google Places (`parse_google_places` e `parse_google_place`)

Use `parse_google_places` (para respostas de `searchNearby`) ou
`parse_google_place` (para um único recurso `Place`) em testes offline ou
pipelines com cache sem nenhuma chamada de rede:

```python
from pydantic import JsonValue

from tempest_fastapi_sdk.geo import PlaceSchema
from tempest_fastapi_sdk.integrations.places.google_places import parse_google_places

payload_google: dict[str, JsonValue] = {
    "places": [
        {
            "id": "ChIJN1t_tDeuEmsRUsoyG83frY4",
            "displayName": {"text": "Café da Avenida", "languageCode": "pt"},
            "formattedAddress": "Av. Paulista, 1000 - São Paulo, SP",
            "location": {"latitude": -23.5614, "longitude": -46.6559},
            "types": ["cafe", "bakery"],
            "rating": 4.8,
            "internationalPhoneNumber": "+55 11 3000-0000",
            "websiteUri": "https://cafe.example.com",
        }
    ]
}

locais_google: list[PlaceSchema] = parse_google_places(payload_google)
```

## Recap

- **`PlaceSchema`** padroniza POIs de qualquer provedor com campos opcionais e
  `raw_data`.
- **`PlacesBackend`** (e **`BoundingBoxPlacesBackend`**) desacopla serviços do
  provedor concreto, permitindo trocar `OverpassPlacesBackend`,
  `GooglePlacesClient` e `FakePlacesBackend` sem tocar na regra de negócio.
- **`OverpassPlacesBackend`** busca por raio (`search_nearby`), por retângulo
  (`search_bbox`) e por `osm_id` (`fetch_tags`), exigindo `user_agent`
  identificável e validando `amenity_types` e `osm_id` contra injeção em
  Overpass QL.
- **`GooglePlacesClient`** fala com a Google Places API (New) v1 via
  `google_places_http_client` e `GooglePlacesSettings`, usando `X-Goog-FieldMask`
  enxuto por padrão, protegendo `place_id` contra path traversal e convertendo
  falhas em `GooglePlacesException`.
- **`FakePlacesBackend`** substitui a rede em testes com filtragem espacial
  real e controle de falhas via `fail_next`.
