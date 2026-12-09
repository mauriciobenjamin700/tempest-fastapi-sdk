"""Helpers that read a HuggingFace ONNX export before it is optimized.

Split out of :mod:`tempest_fastapi_sdk.modelops.quantize`, which re-exports
every name here: locating the graph, resolving the fusion architecture from
``config.json``, and carrying the export's sidecar files along.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tempest_fastapi_sdk.modelops._fs import size_mb
from tempest_fastapi_sdk.modelops._quantize_specs import _ORT_FUSION_MODEL_TYPES

_CONFIG_HEAD_KEYS: tuple[str, ...] = ("num_attention_heads", "n_head", "num_heads")
"""Keys a HuggingFace config may use for the attention-head count."""

_CONFIG_HIDDEN_KEYS: tuple[str, ...] = ("hidden_size", "n_embd", "d_model")
"""Keys a HuggingFace config may use for the hidden size."""

_EXTERNAL_DATA_THRESHOLD_MB: float = 1900.0
"""Graph size above which tensors must be written outside the protobuf.

Protobuf caps a single message at 2 GB. A graph near that ceiling cannot be
serialized inline, so the writer switches to external data. This is a format
limit, not a tuning knob.
"""


@dataclass(frozen=True)
class _FusionArchitecture:
    """What ONNX Runtime's fusion pass needs to know about a model.

    Attributes:
        model_type (str): Fusion model type, e.g. ``"bert"``.
        num_heads (int): Attention-head count, or ``0`` to let the runtime
            infer it from the graph.
        hidden_size (int): Hidden size, or ``0`` to let the runtime infer it.
    """

    model_type: str
    num_heads: int
    hidden_size: int


def _resolve_export_graph(export_dir: Path, file_name: str | None) -> Path:
    """Pick which ONNX graph inside a transformers export to work on.

    Args:
        export_dir (Path): Directory an ONNX export wrote.
        file_name (str | None): Explicit graph to use. Required when the
            export holds more than one.

    Returns:
        Path: The chosen graph file.

    Raises:
        FileNotFoundError: When the directory, or the named graph, is missing.
        ValueError: When the export holds several graphs and none was named.
    """
    if not export_dir.is_dir():
        raise FileNotFoundError(f"export directory not found: {export_dir}")
    if file_name is not None:
        graph = export_dir / file_name
        if not graph.is_file():
            raise FileNotFoundError(f"graph not found in export: {graph}")
        return graph
    graphs = sorted(export_dir.glob("*.onnx"))
    if not graphs:
        raise FileNotFoundError(f"no .onnx graph in export directory: {export_dir}")
    if len(graphs) > 1:
        names = ", ".join(graph.name for graph in graphs)
        raise ValueError(
            f"export holds {len(graphs)} graphs ({names}); pass file_name= to "
            "pick one. Encoder-decoder exports split into several graphs, and "
            "each has to be processed on its own"
        )
    return graphs[0]


def _resolve_fusion_architecture(
    export_dir: Path,
    model_type: str | None,
    supported_types: Mapping[str, Any],
) -> _FusionArchitecture:
    """Read a transformers export's config and map it onto ONNX Runtime's registry.

    Head count and hidden size are optional: ONNX Runtime treats ``0`` as
    "infer it from the graph", which is what a config missing those keys gets.
    The model type is not optional — fusing a graph as the wrong shape yields a
    model that loads and computes the wrong thing — so an unknown architecture
    raises instead of falling back to a default.

    Args:
        export_dir (Path): Directory holding ``config.json``.
        model_type (str | None): Override, skipping the config lookup. Must
            name a type the installed runtime knows.
        supported_types (Mapping[str, Any]): The runtime's fusion registry.

    Returns:
        _FusionArchitecture: Resolved fusion arguments.

    Raises:
        FileNotFoundError: When ``config.json`` is missing and no override was
            given.
        ValueError: When the config is unreadable, or the architecture is not
            in the mapping, or the override is unknown to the runtime.
    """
    if model_type is not None and model_type not in supported_types:
        known = ", ".join(sorted(supported_types))
        raise ValueError(
            f"model_type={model_type!r} is not a fusion type this onnxruntime "
            f"knows; supported: {known}"
        )

    config_path = export_dir / "config.json"
    config: dict[str, Any] = {}
    if config_path.is_file():
        try:
            config = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"could not read {config_path}: {exc}") from exc
    elif model_type is None:
        raise FileNotFoundError(
            f"{config_path} not found: optimize/quantize expect the directory "
            "an ONNX export wrote, config.json included. Pass model_type= to "
            "work on a bare graph instead"
        )

    if model_type is None:
        declared = config.get("model_type")
        if not isinstance(declared, str):
            raise ValueError(
                f"{config_path} has no string 'model_type'; pass model_type= explicitly"
            )
        if declared not in _ORT_FUSION_MODEL_TYPES:
            known = ", ".join(sorted(_ORT_FUSION_MODEL_TYPES))
            raise ValueError(
                f"no fusion mapping for architecture {declared!r}. Fusing it as "
                "the wrong graph shape would produce a model that loads and "
                f"returns wrong numbers, so it is not guessed. Mapped "
                f"architectures: {known}. Pass model_type= to choose a fusion "
                "type yourself, or skip optimization and quantize directly"
            )
        model_type = _ORT_FUSION_MODEL_TYPES[declared]

    return _FusionArchitecture(
        model_type=model_type,
        num_heads=_first_int(config, _CONFIG_HEAD_KEYS),
        hidden_size=_first_int(config, _CONFIG_HIDDEN_KEYS),
    )


def _first_int(config: Mapping[str, Any], keys: Sequence[str]) -> int:
    """Read the first key holding an int, or ``0`` when none does.

    Args:
        config (Mapping[str, Any]): Parsed HuggingFace config.
        keys (Sequence[str]): Candidate keys, most canonical first.

    Returns:
        int: The value found, or ``0`` meaning "let the runtime infer it".
    """
    for key in keys:
        value = config.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return 0


def _copy_export_sidecars(source: Path, destination: Path) -> None:
    """Copy an export's non-graph files next to the processed graph.

    An ONNX export directory is a graph plus the files a runtime needs to use
    it: ``config.json``, the tokenizer, preprocessor settings. Processing the
    graph without carrying those forward leaves an output directory that
    ``AutoTokenizer`` cannot load, so they come along.

    Args:
        source (Path): Original export directory.
        destination (Path): Directory the processed graph was written to.
    """
    for entry in sorted(source.iterdir()):
        if not entry.is_file() or entry.suffix in {".onnx", ".onnx_data"}:
            continue
        target = destination / entry.name
        if not target.exists():
            shutil.copy2(entry, target)


def _use_external_data(graph: Path, override: bool | None) -> bool:
    """Decide whether the output graph needs external tensor storage.

    Args:
        graph (Path): Input graph, used to size the decision.
        override (bool | None): Explicit choice, or ``None`` to size it.

    Returns:
        bool: Whether to write tensors outside the protobuf.
    """
    if override is not None:
        return override
    return size_mb(graph) > _EXTERNAL_DATA_THRESHOLD_MB
