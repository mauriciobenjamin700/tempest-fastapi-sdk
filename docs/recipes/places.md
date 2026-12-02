---
description: "Use para buscar pontos de interesse (POIs) no OpenStreetMap via Overpass API; cobre PlacesBackend, PlaceSchema, busca por raio ou bounding box, tags por osm_id e FakePlacesBackend."
---

# Lugares e POIs (Overpass)

Precisa listar restaurantes, farmácias, padarias ou comércios perto de uma
coordenada — ou dentro de uma área inteira — sem pagar por uma API de mapas?
O módulo `tempest_fastapi_sdk.geo` entrega três peças que trabalham juntas:

- **`PlaceSchema`** — schema normalizado de um ponto de interesse, com campos
  opcionais comuns entre fontes (Overpass, Google Places e scrapers), mais
  `raw_data` com o payload bruto do provedor.
- **`PlacesBackend`** (e **`BoundingBoxPlacesBackend`**) — protocolo
  `@runtime_checkable` que isola o seu serviço do provedor de POIs.
- **`OverpassPlacesBackend`** — cliente assíncrono para a Overpass API do
  OpenStreetMap, com busca por raio (`search_nearby`), busca por retângulo
  (`search_bbox`), consulta de tags por `osm_id` (`fetch_tags`), validação
  estrita contra injeção em Overpass QL e retry com backoff exponencial.

Nada exige extra adicional: `httpx` já faz parte da instalação base do SDK.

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
    - **Header `User-Agent` obrigatório:** a Overpass pública responde HTTP
      `406` para agentes vazios ou genéricos como `python-httpx` e `curl`. O
      construtor recusa esses valores com `ValueError` imediatamente.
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

Veja a referência completa em [`tempest_fastapi_sdk.geo`](../reference/web-ui-utils/geo.md).

## Recap

- **`PlaceSchema`** padroniza POIs de qualquer provedor com campos opcionais e
  `raw_data`.
- **`PlacesBackend`** (e **`BoundingBoxPlacesBackend`**) desacopla serviços do
  provedor concreto.
- **`OverpassPlacesBackend`** busca por raio (`search_nearby`), por retângulo
  (`search_bbox`) e por `osm_id` (`fetch_tags`), exigindo `user_agent`
  identificável e validando `amenity_types` e `osm_id` contra injeção em
  Overpass QL.
- **`FakePlacesBackend`** substitui a rede em testes com filtragem espacial
  real e controle de falhas via `fail_next`.
