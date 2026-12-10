# Voz hospedada: transcrição e síntese remotas

Complemento de [IA generativa hospedada](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/genai-hosted.md): o mesmo
`OpenAICompatSpeech` transcreve e fala num servidor de wire OpenAI (o
`tempest-ai`, a própria OpenAI), sem Whisper nem modelo de voz no seu
processo.

## Transcrição remota (speech-to-text)

O `SpeechToText` roda o Whisper **no seu processo**: baixa peso, ocupa RAM
(ou GPU) e disputa CPU com o resto do serviço. Quando já existe um servidor
que transcreve — o `tempest-ai`, a própria OpenAI, um `vLLM` com Whisper —, o
`OpenAICompatSpeech` manda o áudio para ele pelo endpoint OpenAI
`POST {base_url}/audio/transcriptions` e devolve a mesma `Transcription`.

Primeiro, as settings. A chave e a raiz são as mesmas do `openai_kwargs()`
(`OPENAI_API_KEY`, `OPENAI_BASE_URL`); só o modelo muda, em
`OPENAI_STT_MODEL`:

```bash
# .env
OPENAI_API_KEY=<chave de API do tempest-ai>
OPENAI_BASE_URL=https://ai.buscar.app.br/api/openai/v1
OPENAI_STT_MODEL=<id que GET /models lista>
```

Depois, um serviço que recebe o upload e transcreve:

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, UploadFile

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.settings import BaseAppSettings, HostedGenAISettings
from tempest_fastapi_sdk.genai import OpenAICompatSpeech
from tempest_fastapi_sdk.genai.audio import Transcription


class Settings(HostedGenAISettings, BaseAppSettings):
    """Settings do serviço."""


settings: Settings = Settings()
speech: OpenAICompatSpeech = OpenAICompatSpeech(**settings.openai_speech_kwargs())


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Fecha o cliente HTTP do backend no desligamento."""
    yield
    await speech.aclose()


app: FastAPI = FastAPI(lifespan=lifespan)
register_exception_handlers(app)


@app.post("/transcrever")
async def transcrever(arquivo: UploadFile) -> Transcription:
    """Transcreve o áudio enviado em português."""
    audio: bytes = await arquivo.read()
    return await speech.transcribe(audio, language="pt", with_segments=False)
```

Pedaço por pedaço:

- `openai_speech_kwargs()` devolve `model`, `api_key`, `base_url` e
  `provider="openai"` — o splat monta o backend. Com `OPENAI_STT_MODEL`
  vazio ele levanta `ValueError` no boot, como o `openai_kwargs()` faz com o
  `OPENAI_MODEL`.
- `base_url` **inclui** a versão (`.../v1`), igual ao `OpenAICompatGenerator`;
  o backend acrescenta `/audio/transcriptions`. Para o `tempest-ai`, passe
  `https://ai.buscar.app.br/api/openai/v1`.
- O pedido é multipart com `file`, `model`, `language`, `prompt` e
  `temperature` (cada um só quando você passa) e `response_format=verbose_json`, o formato que traz `duration`,
  `language` e `segments`. A chave vai em `Authorization: Bearer`.
- `language` aceita o código ISO-639-1 (`"pt"`) ou um `LanguageEnum`
  (`LanguageEnum.PT_BR` vira `"pt"`); `None` deixa o servidor detectar.
- `with_segments=False` devolve `segments=[]`; `duration` e `language`
  continuam preenchidos.
- `prompt` dá vocabulário ao modelo — nomes de cidade, de produto —, e
  `temperature` fixa a temperatura do decode. Como montar o prompt e o
  limite de tokens dele estão em
  [Dar vocabulário ao Whisper](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/genai/audio.md#dar-vocabulario-ao-whisper-prompt-e-hotwords).
  Se o servidor respeita os campos é com ele: o SDK garante que vão no form.
- `audio` aceita `bytes` ou um caminho local (`str` ou `Path`). String é
  sempre caminho, nunca URL: o backend não busca nada fora da máquina.

!!! tip "Troca direta pelo `SpeechToText`"

    `OpenAICompatSpeech.transcribe` aceita os mesmos `language`,
    `with_segments`, `with_words`, `prompt` e `temperature` do
    `SpeechToText` (o
    `hotwords` é só do local) e cumpre o protocolo
    `SpeechTranscriber`. Código que faz
    `await transcriber.transcribe(audio, language="pt", with_segments=False)`
    não muda; e `make_genai_router(speech_to_text=speech)` serve o
    `/transcribe` com ele.

### Palavras com tempo e confiança: `with_words`

Use quando precisa saber **qual** palavra o modelo ouviu mal — nota de
pronúncia, legenda palavra a palavra, destacar trecho duvidoso. Com
`with_words=True` a resposta traz `words`, cada uma com início, fim e a
confiança do Whisper:

```python
from tempest_fastapi_sdk.genai import OpenAICompatSpeech
from tempest_fastapi_sdk.genai.audio import Transcription, TranscriptionWord


async def palavras_duvidosas(
    speech: OpenAICompatSpeech,
    audio: bytes,
    limiar: float = 0.5,
) -> list[TranscriptionWord]:
    """Devolve as palavras que o modelo reconheceu com pouca confiança.

    Args:
        speech (OpenAICompatSpeech): O backend de transcrição.
        audio (bytes): A gravação.
        limiar (float): Confiança abaixo da qual a palavra é duvidosa.

    Returns:
        list[TranscriptionWord]: As palavras abaixo do limiar.
    """
    result: Transcription = await speech.transcribe(
        audio,
        language="pt",
        with_words=True,
    )
    return [
        palavra
        for palavra in result.words
        if palavra.probability is not None and palavra.probability < limiar
    ]
```

- O pedido ganha o campo `timestamp_granularities[]` **repetido**: `word`
  e, enquanto `with_segments=True`, também `segment` — a OpenAI devolve só
  as granularidades pedidas, e sem o `segment` o `segments` viria vazio.
  `with_words=False` (o default) não manda o campo: o pedido é o mesmo de
  antes e `words=[]`.
- `probability` (0 a 1) é extensão do `tempest-ai`, fora do wire da
  OpenAI. Servidor que não manda deixa `probability=None`, nunca um `0.0`
  inventado — por isso o filtro acima confere `is not None`.
- `word` chega sem espaço em volta e com a pontuação colada (`"dia,"`,
  `"bem?"`). O faster-whisper 1.2.1 entrega cada palavra com um espaço na
  frente (`" dia,"`, medido com o modelo `small`); o `tempest-ai` tira esse
  espaço antes de responder e o SDK faz o mesmo com o que vier, então a
  palavra é igual venha de onde vier. O espaçamento do texto inteiro
  continua em `result.text`.
- Item de `words` que não é objeto é ignorado, como em `segments`.
  Servidor que não sabe marcar palavra pode recusar o campo — chega como
  `ValidationException` (422 no seu cliente).
- O `SpeechToText` local aceita o mesmo `with_words`
  ([Palavras com tempo e confiança](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/genai/audio.md#palavras-com-tempo-e-confianca-with_words)).

Os erros do servidor viram exceções que o `register_exception_handlers`
já sabe responder:

| Status do servidor | Exceção | O que o seu cliente recebe |
| --- | --- | --- |
| 401, 403 | `HostedAuthenticationError` | 500 — chave errada é defeito de configuração |
| 413 | `FileTooLargeException` (mensagem do servidor) | 413 |
| 400, 422 | `ValidationException` (mensagem do servidor) | 422 |
| 429 | `HostedRateLimitError` | 500 |
| 5xx | `HostedServerError` | 500 |

Em `413`/`400`/`422`, `details` traz `backend`, `model`, `status` e o
`server_code` que o servidor mandou (`AUDIO_TOO_LARGE`, `INVALID_AUDIO`).

## Síntese remota (text-to-speech)

O mesmo `OpenAICompatSpeech` fala texto num servidor remoto pelo
`POST {base_url}/audio/speech`, e devolve os bytes do áudio. É o caminho para
um serviço que não quer o XTTS (ou o Bark) no próprio processo e já tem um
`tempest-ai` com o TTS ligado.

O modelo de voz é outro, então vai num argumento próprio, `speech_model`. Com
o padrão `"default"`, o `tempest-ai` usa o TTS que estiver servindo; na
OpenAI, passe um id real (`"tts-1"`).

```python
from pathlib import Path

from tempest_fastapi_sdk.genai import OpenAICompatSpeech
from tempest_fastapi_sdk.genai.audio import LanguageEnum

speech: OpenAICompatSpeech = OpenAICompatSpeech(
    "default",
    api_key="tai_...",
    base_url="https://ai.buscar.app.br/api/openai/v1",
    speech_model="default",
)


async def ler_em_voz_alta(texto: str, amostra: Path | None) -> bytes:
    """Fala o texto com a voz do catálogo ou clonada da amostra."""
    if amostra is not None:
        return await speech.synthesize(
            texto,
            language=LanguageEnum.PT_BR,
            speaker_wav=amostra,
        )
    return await speech.synthesize(
        texto,
        language="pt",
        voice="Ana Florence",
        out_path="resposta.wav",
    )
```

Pedaço por pedaço:

- O corpo é JSON: `model` (o `speech_model`), `input`, `response_format`
  (`"wav"` por padrão) e, quando você passa, `voice`.
- `speaker` é o mesmo campo que `voice`, com o nome que o `TextToSpeech`
  usa — é o que faz o `OpenAICompatSpeech` cumprir o protocolo
  `SpeechSynthesizer`. Os dois juntos com valores diferentes levantam
  `ValueError` antes de qualquer pedido.
- `language` sai como o campo `language`: um `LanguageEnum` vira o código
  ISO-639-1 (`LanguageEnum.PT_BR` → `"pt"`, o mesmo que o XTTS v2 aceita) e
  uma string vai como está (`"zh-cn"`).
- `speaker_wav` aceita `bytes` ou um caminho local, e sai em base64 no campo
  `reference_audio`: é a amostra da voz a clonar. String é sempre caminho,
  nunca URL; arquivo ausente levanta `FileNotFoundError` com o nome do
  arquivo, sem o caminho.
- `out_path` também grava os bytes devolvidos.

!!! note "`language` e `reference_audio` não são do wire OpenAI"

    O `CreateSpeechRequest` da OpenAI não tem esses dois campos: são
    extensões que o `tempest-ai` lê. Um servidor que não os conhece pode
    ignorá-los ou recusar o pedido com `400`.

Os erros seguem a tabela da transcrição: `400`/`422` (texto em branco, voz
ou idioma que o servidor não serve, amostra que ele não decodifica) viram
`ValidationException`, `413` vira `FileTooLargeException`, e o resto vira um
`HostedAPIError` tipado (`404 CAPABILITY_DISABLED` do `tempest-ai` sai como
`HostedAPIError` com `status_code == 404`). E
`make_genai_router(text_to_speech=speech)` serve o `/tts` com ele.

### Síntese em stream

`synthesize_stream` pede o mesmo corpo com `response_format: "pcm"` e
`stream_format: "audio"` (as constantes `STREAM_RESPONSE_FORMAT` e
`STREAM_FORMAT`) e entrega o PCM 16-bit mono a 24 kHz conforme o servidor
manda — o player começa no primeiro pedaço:

```python
from tempest_fastapi_sdk.genai import OpenAICompatSpeech
from tempest_fastapi_sdk.genai.audio import pcm_to_wav

speech = OpenAICompatSpeech(
    "default",
    api_key="tai_...",
    base_url="https://ai.buscar.app.br/api/openai/v1",
)


async def falar_em_stream(texto: str) -> bytes:
    """Repassa cada pedaço ao player e devolve o WAV inteiro no fim."""
    pcm = b""
    async for pedaco in speech.synthesize_stream(
        texto, language="pt", voice="Ana Florence"
    ):
        pcm += pedaco
    return pcm_to_wav(pcm)
```

Cada pedaço tem amostras inteiras: um byte que a rede separou de uma amostra
fica guardado para o pedaço seguinte. Os erros (`400`/`422`, `413`, o resto)
são os mesmos do `synthesize` e saem antes do primeiro pedaço.
