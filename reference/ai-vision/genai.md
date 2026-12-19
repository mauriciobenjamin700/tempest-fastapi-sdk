# `tempest_fastapi_sdk.genai`

IA generativa self-hosted: geração de texto, embeddings, VLM, moderação, cache, métricas e router.

[« IA e visão computacional](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision.md)

---

A superfície de topo do `genai` — geração de texto, embeddings, VLM,
moderação, cache, métricas e router. Os submódulos que exigem outra
disciplina (`hub`, `image`, `inventory`, `rag`, `audio`) têm página própria.

- [`tempest_fastapi_sdk.genai`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision/genai/#tempest_fastapi_sdk.genai)
- [`tempest_fastapi_sdk.genai.AIUsageStore`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision/genai/#tempest_fastapi_sdk.genai.AIUsageStore)
- [`tempest_fastapi_sdk.genai.AIUsageStore.by_service`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision/genai/#tempest_fastapi_sdk.genai.AIUsageStore.by_service)
- [`tempest_fastapi_sdk.genai.AIUsageStore.estimate_cost`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision/genai/#tempest_fastapi_sdk.genai.AIUsageStore.estimate_cost)
- [`tempest_fastapi_sdk.genai.AIUsageStore.per_day`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision/genai/#tempest_fastapi_sdk.genai.AIUsageStore.per_day)
- [`tempest_fastapi_sdk.genai.AIUsageStore.record`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision/genai/#tempest_fastapi_sdk.genai.AIUsageStore.record)
- [`tempest_fastapi_sdk.genai.AIUsageStore.record_duration`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision/genai/#tempest_fastapi_sdk.genai.AIUsageStore.record_duration)
- [`tempest_fastapi_sdk.genai.AIUsageStore.top_subjects`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision/genai/#tempest_fastapi_sdk.genai.AIUsageStore.top_subjects)
- [`tempest_fastapi_sdk.genai.AIUsageStore.totals`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision/genai/#tempest_fastapi_sdk.genai.AIUsageStore.totals)
- [`tempest_fastapi_sdk.genai.BaseAIUsageModel`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision/genai/#tempest_fastapi_sdk.genai.BaseAIUsageModel)
- [`tempest_fastapi_sdk.genai.DailyUsage`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision/genai/#tempest_fastapi_sdk.genai.DailyUsage)
- [`tempest_fastapi_sdk.genai.ServiceUsage`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision/genai/#tempest_fastapi_sdk.genai.ServiceUsage)
- [`tempest_fastapi_sdk.genai.SubjectUsage`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision/genai/#tempest_fastapi_sdk.genai.SubjectUsage)
- [`tempest_fastapi_sdk.genai.UsageTotals`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision/genai/#tempest_fastapi_sdk.genai.UsageTotals)
- [`tempest_fastapi_sdk.genai.make_ai_chat_router`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision/genai/#tempest_fastapi_sdk.genai.make_ai_chat_router)
- [`tempest_fastapi_sdk.genai.make_ai_usage_model`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision/genai/#tempest_fastapi_sdk.genai.make_ai_usage_model)
- [`tempest_fastapi_sdk.genai.make_genai_router`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision/genai/#tempest_fastapi_sdk.genai.make_genai_router)
- [`tempest_fastapi_sdk.genai.make_model_cards`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/ai-vision/genai/#tempest_fastapi_sdk.genai.make_model_cards)
