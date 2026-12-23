---
description: "Use para perguntar sobre uma imagem a um modelo de visão e linguagem rodando local com `VisionTextGenerator`."
---

# Visão multimodal (VLM local)

Use para perguntar sobre uma imagem a um modelo de visão e linguagem rodando local.

Parte da receita [IA generativa self-hosted](../genai.md).

O `VisionTextGenerator` é o irmão multimodal do `TextGenerator`: carrega
um `AutoModelForVision2Seq` + `AutoProcessor` e gera texto condicionado a
imagens, no seu hardware. Paridade com o `OllamaGenerator`, que já aceita
`images`. Requer `[genai]` + `[genai-vlm]` (Pillow).

```python
import asyncio

from tempest_fastapi_sdk.genai import VisionTextGenerator

gen = VisionTextGenerator("llava-hf/llava-1.5-7b-hf")


async def main() -> None:
    """Run this example."""
    descricao = await gen.generate(
        "USER: <image>\nDescreva a imagem.\nASSISTANT:",
        images=["foto.jpg"],
    )


asyncio.run(main())
```

As imagens entram como caminho, `bytes`, `PIL.Image` ou `ndarray` NumPy
(mesma leniência do `ort-vision-sdk`). `generate`/`chat` são
image-opcionais — chamadas só-texto continuam funcionando (é um
`TextBackend`).

O `GenerationConfig` vale aqui campo por campo como no `TextGenerator`, e
os argumentos por chamada também — incluindo `stop_event`:

- `seed` usa um `generator` próprio da chamada na amostragem simples;
- `stop` (no config ou `stop=` por chamada, que vence o config) encerra a
  decodificação no token que completa a string de parada, lida contra o
  tokenizer do processor. A string de parada **fica** no texto devolvido,
  igual ao `TextGenerator`;
- os demais campos (`max_new_tokens`, `temperature`, `top_p`, `top_k`,
  `repetition_penalty`, `do_sample`) vão para o `model.generate`.

```python
import asyncio
import threading

from tempest_fastapi_sdk.genai import GenerationConfig, VisionTextGenerator

gen = VisionTextGenerator("llava-hf/llava-1.5-7b-hf")
config = GenerationConfig(max_new_tokens=128, do_sample=False, stop=["\n\n"])


async def main() -> None:
    """Run this example."""
    parar = threading.Event()
    legenda: str = await gen.generate(
        "USER: <image>\nDê uma legenda curta.\nASSISTANT:",
        images=["foto.jpg"],
        config=config,
        stop=["."],
        stop_event=parar,
    )
    print(legenda)


asyncio.run(main())
```

Antes, `stop` no config era descartado em silêncio (a geração passava da
string de parada), e `stop=` ou `stop_event=` por chamada faziam o
`model.generate` levantar `ValueError` listando o argumento entre os
`model_kwargs` não usados. `tests/genai/test_vision_text_config.py` percorre
`GenerationConfig.model_fields`: campo novo que o VLM nem aplica nem recusa
com erro claro derruba o teste.

!!! warning "Convenções de processor variam por família"
    Esta classe mira a interface comum `processor(text=..., images=...)`
    de LLaVA e Qwen2-VL. Outras famílias podem exigir um adaptador fino
    (token de placeholder de imagem, formato do chat template). Valide o
    modelo alvo antes de produção.

## Onde está? `VisionLocator`

Um modelo de *grounding* responde com caixas. O `VisionLocator` faz a pergunta
no formato em que o modelo foi treinado e devolve as caixas em pixels:

```python
import asyncio

from tempest_fastapi_sdk.genai import (
    QWEN2_VL_BOXES,
    GroundingResult,
    VisionLocator,
    VisionTextGenerator,
)

model: VisionTextGenerator = VisionTextGenerator("Qwen/Qwen2-VL-2B-Instruct")
locator: VisionLocator = VisionLocator(model, QWEN2_VL_BOXES)


async def main() -> None:
    """Localiza um objeto na foto."""
    result: GroundingResult = await locator.locate("foto.jpg", "o círculo vermelho")
    for box in result.boxes:
        print(box.x1, box.y1, box.x2, box.y2)


asyncio.run(main())
```

Lista vazia quer dizer que o modelo não escreveu caixa; `result.answer` mostra o
que ele respondeu. Caixa cortada ou ilegível levanta `GroundingFormatError`. O
formato precisa ser o do modelo: com o errado, não há erro, só nenhuma caixa.
`parse_boxes` lê a resposta crua, sem carregar modelo:

```python
from tempest_fastapi_sdk.genai import QWEN2_VL_BOXES, BoundingBox, parse_boxes

answer: str = "<|box_start|>(100,200),(500,600)<|box_end|>"
boxes: list[BoundingBox] = parse_boxes(
    answer, width=1000, height=500, box_format=QWEN2_VL_BOXES
)
print(boxes[0].x1, boxes[0].y1, boxes[0].x2, boxes[0].y2)
```

Saída: `100.0 100.0 500.0 300.0`.

!!! warning "`LOCATE_ANYTHING_BOXES`"
    É o formato do `nvidia/LocateAnything-3B`, cujos pesos são só para
    pesquisa. Segundo o `tempest-agents`, carregar esse modelo pelo
    `VisionTextGenerator` não foi verificado.
