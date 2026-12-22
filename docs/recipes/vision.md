---
description: "Use para expor detecção, classificação e segmentação em ONNX numa API; contém schemas e mappers de resposta, grafo combinado, inputs aceitos e `make_vision_router` com limites."
---

# Visão computacional (ONNX)

APIs de classificação, detecção e segmentação rodando em ONNX Runtime,
via [`ort-vision-sdk`](https://pypi.org/project/ort-vision-sdk/). O extra
`[vision]` traz o motor de inferência; o módulo
`tempest_fastapi_sdk.vision` adiciona a camada que falta pra uma API: os
**schemas Pydantic** de resposta e os **mappers** que convertem o
resultado do modelo neles.

```bash
uv add "tempest-fastapi-sdk[vision]"
```

!!! info "Submódulo, não top-level"
    Como `cache`/`queue`/`tasks`, a visão é pesada (ONNX Runtime) e fica
    no submódulo: `from tempest_fastapi_sdk.vision import Detector`.
    Acessar `Detector`/`Classifier`/`Segmenter` sem o extra instalado
    levanta um `ImportError` claro apontando pra `[vision]`. Os schemas e
    mappers não dependem do extra — importam sempre.

## Detecção

`Detector` carrega um modelo ONNX (YOLO por padrão) e roda `async_predict`
(async via `asyncio.to_thread`). Cada chamada devolve `list[...]` de
tamanho 1 — pegue o `[0]` e mapeie pros schemas:

```python
# src/api/routers/vision.py
from fastapi import APIRouter, UploadFile

from tempest_fastapi_sdk.utils import read_upload_capped
from tempest_fastapi_sdk.vision import DetectionSchema, Detector, to_detection_schemas

router = APIRouter(prefix="/api/vision", tags=["vision"])

# Carregue o modelo uma vez (no startup / singleton), não por request.
detector = Detector("models/yolov8n.onnx", labels="coco")


@router.post("/detect")
async def detect(file: UploadFile) -> list[DetectionSchema]:
    """Detecta objetos na imagem enviada."""
    data: bytes = await read_upload_capped(file, max_bytes=20 * 1024 * 1024)
    results = (await detector.async_predict(data))[0]
    return to_detection_schemas(results)
```

Cada `DetectionSchema` traz `class_id`, `class_name`, `confidence` e
`box` (`x1/y1/x2/y2` em pixels). Sem deteções → `[]`.

!!! tip "Carregue o modelo uma vez"
    Instanciar `Detector` lê e otimiza o arquivo ONNX — caro. Faça no
    startup (ou um singleton em `app.state` / dependency) e reuse entre
    requests. `async_predict` já joga a inferência numa thread, então não
    bloqueia o event loop.

## Classificação

`Classifier` devolve o top-1 + a lista ranqueada. `to_classification_schema`
retorna **um** `ClassificationSchema` (não uma lista):

```python
from fastapi import APIRouter, UploadFile

from tempest_fastapi_sdk.utils import read_upload_capped
from tempest_fastapi_sdk.vision import (
    ClassificationSchema,
    Classifier,
    to_classification_schema,
)

router = APIRouter()


classifier = Classifier("models/resnet.onnx", labels="imagenet")


@router.post("/classify")
async def classify(file: UploadFile) -> ClassificationSchema:
    """Classifica a imagem (top-1 + probabilidades top-k)."""
    data: bytes = await read_upload_capped(file, max_bytes=20 * 1024 * 1024)
    results = (await classifier.async_predict(data, top_k=5))[0]
    return to_classification_schema(results)
```

`ClassificationSchema`: `class_id`/`class_name`/`confidence` (top-1) +
`probabilities: list[ClassProbabilitySchema]` (ranqueado).

## Segmentação

`Segmenter` é como o detector mas com máscaras. `to_segmentation_schemas`
devolve box + label por instância — **a máscara em pixels é omitida** do
JSON (raramente é o que uma API quer; leia de `SegmentationResult.mask`
quando precisar dos pixels):

```python
from fastapi import APIRouter, UploadFile

from tempest_fastapi_sdk.utils import read_upload_capped
from tempest_fastapi_sdk.vision import (
    SegmentationSchema,
    Segmenter,
    to_segmentation_schemas,
)

router = APIRouter()


segmenter = Segmenter("models/yolov8n-seg.onnx", labels="coco")


@router.post("/segment")
async def segment(file: UploadFile) -> list[SegmentationSchema]:
    data: bytes = await read_upload_capped(file, max_bytes=20 * 1024 * 1024)
    results = (await segmenter.async_predict(data))[0]
    return to_segmentation_schemas(results)
```

## Detecção + classificação num grafo só

Às vezes o rótulo que interessa não é *o que* está na imagem, mas *qual é
o estado* de cada coisa encontrada: um detector acha cada ovelha, e um
classificador julga a mucosa de cada uma. Rodar os dois estágios como dois
modelos custa uma ida e volta por objeto detectado.

`DetectClassify` roda um `.onnx` que já tem os dois estágios fundidos —
uma inferência, quantos objetos houver:

```python
from fastapi import FastAPI, UploadFile

from tempest_fastapi_sdk.utils import read_upload_capped
from tempest_fastapi_sdk.vision import (
    DetectClassify,
    DetectClassifySchema,
    to_detect_classify_schemas,
)

app: FastAPI = FastAPI()
pipeline: DetectClassify = DetectClassify("fused.onnx")


@app.post("/triage")
async def triage(file: UploadFile) -> list[DetectClassifySchema]:
    """Detect every animal and classify the crop of each one.

    Args:
        file (UploadFile): The uploaded image.

    Returns:
        list[DetectClassifySchema]: One entry per detected object, each
            carrying the second-stage verdict.
    """
    data: bytes = await read_upload_capped(file, max_bytes=20 * 1024 * 1024)
    results = (await pipeline.async_predict(data))[0]
    return to_detect_classify_schemas(results)
```

A resposta aninha o segundo estágio dentro de cada detecção:

```json
[
  {
    "class_id": 18,
    "class_name": "sheep",
    "confidence": 0.94,
    "box": {"x1": 12.0, "y1": 40.0, "x2": 210.0, "y2": 300.0},
    "classification": {
      "class_id": 3,
      "class_name": "famacha_3",
      "confidence": 0.77,
      "probabilities": [
        {"class_id": 3, "class_name": "famacha_3", "probability": 0.77},
        {"class_id": 2, "class_name": "famacha_2", "probability": 0.21}
      ]
    }
  }
]
```

!!! warning "Os dois `class_id` não são comparáveis"
    Detector e classificador têm espaços de rótulo **independentes**: o
    `18` de `sheep` e o `3` de `famacha_3` não têm relação nenhuma. Por
    isso o veredito do classificador vem aninhado em `classification`, e
    não achatado ao lado — achatar faria os dois ids parecerem da mesma
    escala.

    `classification` é `null` quando o pipeline não produziu segundo
    estágio para aquele objeto.

!!! tip "Rodar é `[vision]`; fundir é `[modelops-compose]`"
    O `.onnx` fundido é um artefato de build. Servir ele **não** puxa
    `onnx` — só `[vision]`, como o resto desta página. Quem monta o
    arquivo é `fuse_detect_classify`, na receita
    [Modelops](modelops/formats.md#fundir-detector-e-classificador).

## Inputs aceitos + execução

`async_predict` aceita os mesmos inputs do `ort-vision-sdk`: caminho,
`bytes`, `numpy.ndarray` ou imagem PIL — então os bytes do upload entram
direto. Leia com `read_upload_capped(file, max_bytes=...)` em vez de
`await file.read()`: ele lê em blocos e recusa com `413` assim que passa do
teto, antes de o upload inteiro ocupar a memória que o teto devia negar.

| Método | Quando usar |
| --- | --- |
| `predict(img)` | Síncrono — scripts, jobs offline. |
| `async_predict(img)` | Default em FastAPI — roda via `asyncio.to_thread`, não bloqueia o loop. |
| `ort_async_predict(img)` | `run_async` nativo do ORT — alta concorrência. |

!!! note "Extras de aceleração"
    GPU: `tempest-fastapi-sdk[vision]` + `pip install ort-vision-sdk[gpu]`
    (troca pra `onnxruntime-gpu`). Backend OpenCV de imagem:
    `ort-vision-sdk[opencv]`. Escolha os providers no construtor
    (`Detector(..., providers=[...])`).

## Endpoint pronto: `make_vision_router`

Em vez de fiar cada rota na mão, injete os objetos que você carregou e o
router monta **só** os endpoints correspondentes (espelha o
`make_genai_router`):

```python
from fastapi import FastAPI
from tempest_fastapi_sdk.vision import Detector, make_vision_router

app = FastAPI()
app.include_router(make_vision_router(detector=Detector("yolov8n.onnx", labels="coco")))
# -> POST /api/vision/detect (UploadFile) -> list[DetectionSchema]
```

`classifier=` monta `POST /classify`, `segmenter=` monta `POST /segment`.
Só o que for injetado aparece; sem nenhum objeto, levanta `ValueError`.
Cada endpoint lê o `UploadFile`, chama `async_predict` e mapeia via
`to_*_schemas`.

### Limites de upload e de pixels

Toda rota do `make_vision_router` confere três coisas **antes** de rodar o
modelo, e recusa quando alguma falha — `413 UPLOAD_TOO_LARGE` para o
tamanho do upload, `422` para o resto:

| Parâmetro | Default | O que barra |
| --- | --- | --- |
| `max_upload_bytes` | `DEFAULT_MAX_IMAGE_UPLOAD_BYTES` (20 MiB) | upload grande demais — lido em blocos, recusado ao cruzar o teto |
| `max_image_pixels` | `DEFAULT_MAX_IMAGE_PIXELS` (50 MP) | canvas declarado no header acima do teto — lido sem decodificar |
| — | — | bytes que não são imagem, imagem truncada — os pixels são decodificados numa thread antes do modelo —, e o `ImageLoadError` do `ort-vision-sdk` (antes virava `500`) |

```python
from fastapi import FastAPI

from tempest_fastapi_sdk.vision import Detector, make_vision_router

app: FastAPI = FastAPI()
app.include_router(
    make_vision_router(
        detector=Detector("yolov8n.onnx", labels="coco"),
        max_upload_bytes=5 * 1024 * 1024,
        max_image_pixels=12_000_000,
    ),
)
```

!!! info "Por que contar pixel, se já tem teto de bytes"
    PNG de cor chapada comprime ordens de grandeza. Medido com Pillow
    13.0.0 e `ort-vision-sdk` 0.12.0: um PNG em branco de 9400 x 9400 com
    10 804 bytes decodifica num array RGB de 265 080 000 bytes — e passa
    calado pelo aviso de decompression bomb do próprio Pillow, porque
    88,36 MP fica abaixo do limiar dele (89,48 MP). O teto de bytes não pega
    esse arquivo; o de pixels pega, lendo só o header.

`max_image_pixels=None` desliga a checagem de header e a de truncamento (e o
import do Pillow), deixando só a defesa do próprio Pillow dentro do decoder.

!!! warning "Sem a checagem, imagem truncada chega ao modelo com o `[pdf]` instalado"
    `import weasyprint` liga `PIL.ImageFile.LOAD_TRUNCATED_IMAGES`, e com
    ela o `ort-vision-sdk` decodifica metade de uma imagem com o resto em
    cinza. Com `max_image_pixels` definido o router decodifica os pixels antes
    e responde `422`, com a chave ligada ou não. O custo é uma decodificação a
    mais: medido num JPEG de 12 MP, cerca de 70 ms, contra 107 ms da
    decodificação do próprio `ort-vision-sdk`.

### Quantas decodificações ao mesmo tempo, e quem pode chamar

O teto de pixels limita **um** request, não o processo. Um PNG de 1 bit em
branco de 7071 x 7071 tem 6 144 bytes e fica logo abaixo dos 50 MP; o
`load_image` do `ort-vision-sdk` o transforma num array RGB de 149 997 123
bytes, e o pico de RSS subiu 498 MB nessa única chamada (`ort-vision-sdk`
0.12.0, Pillow 13.0.0; `resource.getrusage` lido antes e depois da chamada).
Por isso o router decodifica e roda o modelo em no máximo
`max_concurrent` uploads de cada vez, somando todas as rotas dele — padrão
`DEFAULT_MAX_CONCURRENT_IMAGE_DECODES` (2). Quem passa disso espera a vez;
não é recusado. `max_concurrent=None` tira o limite, como era antes do
parâmetro existir.

As rotas não têm autenticação própria. Passe a checagem (e um rate limit)
em `dependencies=`, que vale para todas as rotas e roda antes de o upload
ser lido:

```python
from fastapi import Depends, FastAPI

from tempest_fastapi_sdk.vision import Detector, make_vision_router


async def require_user() -> None:
    """Troque pela sua dependência de autenticação."""


app: FastAPI = FastAPI()
app.include_router(
    make_vision_router(
        detector=Detector("yolov8n.onnx", labels="coco"),
        max_concurrent=2,
        dependencies=[Depends(require_user)],
    ),
)
```

## Recap

- `uv add "tempest-fastapi-sdk[vision]"`; importe de `tempest_fastapi_sdk.vision` (submódulo).
- `Detector` / `Classifier` / `Segmenter` (lazy; `ImportError` claro sem o extra).
- Carregue o modelo **uma vez**; use `async_predict` no FastAPI.
- Pegue o `[0]` do retorno e mapeie: `to_detection_schemas`, `to_classification_schema`, `to_segmentation_schemas`.
- Os schemas (`DetectionSchema`/`ClassificationSchema`/`SegmentationSchema`) serializam direto na resposta; máscara de pixels fica de fora do JSON.
- No máximo `max_concurrent` uploads (padrão 2) decodificados ao mesmo tempo; autenticação e rate limit vão em `dependencies=`.
