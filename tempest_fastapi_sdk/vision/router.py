"""Opt-in FastAPI router for vision inference.

Mirrors :func:`~tempest_fastapi_sdk.genai.make_genai_router`: pass the loaded
task objects you have (`Classifier` / `Detector` / `Segmenter` from
``ort-vision-sdk``) and the router mounts **only** the matching endpoints. Each
accepts a multipart ``UploadFile`` and returns the response schemas via the
:mod:`~tempest_fastapi_sdk.vision.mapping` helpers.

The task objects are injected already-constructed, so this module carries no
import-time dependency on ``ort-vision-sdk`` — only ``fastapi`` and the
dependency-free mappers/schemas. Pillow (a dependency of ``ort-vision-sdk``)
is imported when the router is built, for the pixel-count check.
"""

from __future__ import annotations

import asyncio
import contextlib
import warnings
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, UploadFile

from tempest_fastapi_sdk.api.route_docs import RouteDocs
from tempest_fastapi_sdk.exceptions.validation import ValidationException
from tempest_fastapi_sdk.utils._image_decode import ImageStream
from tempest_fastapi_sdk.utils.upload import read_upload_capped
from tempest_fastapi_sdk.vision.mapping import (
    to_classification_schema,
    to_detection_schemas,
    to_segmentation_schemas,
)
from tempest_fastapi_sdk.vision.schemas import (
    ClassificationSchema,
    DetectionSchema,
    SegmentationSchema,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Sequence

    from ort_vision_sdk import (
        ClassificationResults,
        DetectionResults,
        SegmentationResults,
    )


class AsyncVisionTask[ResultT](Protocol):
    """Async vision task contract accepted by :func:`make_vision_router`.

    Satisfied by ``ort-vision-sdk`` task objects (``Classifier``, ``Detector``,
    ``Segmenter``) as well as custom or test doubles exposing
    ``async_predict``.
    """

    def async_predict(self, image: bytes, /) -> Awaitable[Sequence[ResultT]]:
        """Run inference on encoded image bytes and return one or more results.

        Args:
            image (bytes): Encoded image bytes read from the upload.

        Returns:
            Awaitable[Sequence[ResultT]]: Sequence whose first element is
            mapped into the HTTP response schema.
        """
        ...


DEFAULT_MAX_IMAGE_UPLOAD_BYTES: int = 20 * 1024 * 1024
"""Largest image upload :func:`make_vision_router` accepts, in bytes (20 MiB).

The whole upload is held in memory while it is decoded, so the ceiling is
enforced while reading, not after.
"""

DEFAULT_MAX_IMAGE_PIXELS: int = 50_000_000
"""Largest ``width * height`` :func:`make_vision_router` decodes (50 MP).

The byte ceiling does not bound memory for images: a PNG of flat colour
compresses by orders of magnitude. Measured with Pillow 13.0.0 and
``ort-vision-sdk`` 0.12.0, a blank 9400 x 9400 PNG of 10 804 bytes decodes
into a 265 080 000-byte RGB array, without tripping Pillow's own
decompression-bomb warning (88.36 MP sits under its 89.48 MP threshold).
The dimensions are read from the header, before any pixel is decoded. 50 MP
covers a 50-megapixel phone photo (8160 x 6120); the models resize to a few
hundred pixels anyway.
"""

DEFAULT_MAX_CONCURRENT_IMAGE_DECODES: int = 2
"""Images one :func:`make_vision_router` decodes and runs at once.

The pixel cap bounds one request, not the process. A blank 1-bit
7071 x 7071 PNG is 6 144 bytes on the wire and sits just under
:data:`DEFAULT_MAX_IMAGE_PIXELS`; ``ort_vision_sdk.io.image.load_image``
turns it into a 149 997 123-byte RGB array, and peak RSS rose by 498 MB
across that one call (``ort-vision-sdk`` 0.12.0, Pillow 13.0.0, measured
with ``resource.getrusage`` around the call). Without a bound, every
thread of the default executor (``min(32, cpu + 4)``) could hold one such
array at the same time. Requests past the bound wait their turn; they are
not refused.
"""


def _check_image(data: bytes, max_pixels: int) -> None:
    """Refuse an image too large by its header, or truncated or corrupt.

    ``PIL.Image.open`` is lazy: it parses the header and stops, so the size
    is checked before any pixel is decoded. Pillow's own decompression-bomb
    warning is silenced for the duration, because this check is the one
    that decides. Only then are the pixels decoded, through
    :class:`~tempest_fastapi_sdk.utils._image_decode.ImageStream`, so a cut
    file is refused even when ``PIL.ImageFile.LOAD_TRUNCATED_IMAGES`` is on
    — ``import weasyprint`` turns it on, and ``ort-vision-sdk`` then decoded
    half an image with the missing rows in gray (#868). The model decodes
    the bytes again; measured on a 12 MP JPEG, this decode costs about
    70 ms against ``ort-vision-sdk``'s own 107 ms.

    Args:
        data (bytes): The encoded image.
        max_pixels (int): Largest accepted ``width * height``.

    Raises:
        ValidationException: When the bytes are not an image Pillow can
            decode, are truncated, or the declared canvas exceeds
            ``max_pixels`` (``422``).
    """
    from PIL import Image

    stream = ImageStream(data)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        try:
            with Image.open(stream) as image:
                width, height = image.size
                if width * height > max_pixels:
                    raise ValidationException(
                        message=f"image has more than {max_pixels} pixels",
                        details={
                            "max_pixels": max_pixels,
                            "width": width,
                            "height": height,
                        },
                    )
                stream.load(image)
        except Image.DecompressionBombError as exc:
            raise ValidationException(
                message=f"image has more than {max_pixels} pixels",
                details={"max_pixels": max_pixels},
            ) from exc
        except (OSError, SyntaxError, ValueError, EOFError) as exc:
            raise ValidationException(
                message="upload is not a decodable image",
            ) from exc


def _image_load_errors() -> tuple[type[BaseException], ...]:
    """Return the decode error ``ort-vision-sdk`` raises, when installed.

    Returns:
        tuple[type[BaseException], ...]: ``(ImageLoadError,)``, or ``()``
        without ``ort-vision-sdk`` (fake or custom task objects), in which
        case nothing is remapped.
    """
    try:
        from ort_vision_sdk.core.exceptions import ImageLoadError
    except ImportError:
        return ()
    return (ImageLoadError,)


def make_vision_router(
    *,
    classifier: AsyncVisionTask[ClassificationResults] | None = None,
    detector: AsyncVisionTask[DetectionResults] | None = None,
    segmenter: AsyncVisionTask[SegmentationResults] | None = None,
    prefix: str = "/api/vision",
    tags: Sequence[str] | None = None,
    max_upload_bytes: int = DEFAULT_MAX_IMAGE_UPLOAD_BYTES,
    max_image_pixels: int | None = DEFAULT_MAX_IMAGE_PIXELS,
    docs_locale: str | None = None,
    max_concurrent: int | None = DEFAULT_MAX_CONCURRENT_IMAGE_DECODES,
    dependencies: Sequence[Any] | None = None,
) -> APIRouter:
    """Build a router exposing only the injected vision tasks.

    Every route reads the upload with
    :func:`~tempest_fastapi_sdk.utils.upload.read_upload_capped`, checks the
    declared pixel count from the image header, decodes the pixels in a
    worker thread to refuse a truncated file, and only then runs the
    model. An oversized upload answers ``413`` (``UPLOAD_TOO_LARGE``); a
    canvas over ``max_image_pixels``, bytes that are not an image, or a
    truncated image answer ``422``, and so does an ``ImageLoadError``
    raised by ``ort-vision-sdk`` while decoding, which used to escape as a
    ``500``.

    At most ``max_concurrent`` uploads are decoded and run through a model
    at a time, across every route of the router; the rest wait. The routes
    carry no authentication of their own: pass ``dependencies`` (an auth
    check, a rate limit) or add them on ``app.include_router``.

    Args:
        classifier (AsyncVisionTask[ClassificationResults] | None): A loaded
            ``Classifier`` (mounts ``POST /classify``), or ``None`` to omit
            it.
        detector (AsyncVisionTask[DetectionResults] | None): A loaded
            ``Detector`` (mounts ``POST /detect``), or ``None``.
        segmenter (AsyncVisionTask[SegmentationResults] | None): A loaded
            ``Segmenter`` (mounts ``POST /segment``), or ``None``.
        prefix (str): Route prefix.
        tags (Sequence[str] | None): OpenAPI tags (defaults to ``["vision"]``).
        max_upload_bytes (int): Largest upload, in bytes. Defaults to
            :data:`DEFAULT_MAX_IMAGE_UPLOAD_BYTES`.
        max_image_pixels (int | None): Largest ``width * height`` decoded.
            Defaults to :data:`DEFAULT_MAX_IMAGE_PIXELS`. ``None`` skips the
            header check and the truncation check (and the Pillow import),
            leaving only Pillow's own decompression-bomb guard inside the
            decoder — and a truncated upload then reaches the model whenever
            ``PIL.ImageFile.LOAD_TRUNCATED_IMAGES`` is on, as it is after
            ``import weasyprint``.
        docs_locale (str | None): Language of the OpenAPI ``summary``
            and ``description`` text — ``"en-US"`` or ``"pt-BR"``.
            ``None`` (default) reads ``API_DOCS_LOCALE`` through
            :class:`~tempest_fastapi_sdk.settings.ServerSettings`,
            whose default is ``"en-US"``.
        max_concurrent (int | None): Uploads decoded and predicted at
            once. Defaults to :data:`DEFAULT_MAX_CONCURRENT_IMAGE_DECODES`.
            ``None`` removes the bound, as before the parameter existed.
        dependencies (Sequence[Any] | None): Router-level dependencies
            (``Depends(...)``), such as an auth check or a rate limit.

    Returns:
        APIRouter: Ready to mount with ``app.include_router``.

    Raises:
        ValueError: When no task object is injected, or
            ``max_concurrent`` is below 1.
        ImportError: When ``max_image_pixels`` is set and Pillow is not
            installed (it comes with the ``[vision]`` extra).
    """
    if classifier is None and detector is None and segmenter is None:
        raise ValueError(
            "make_vision_router needs at least one of classifier / detector / "
            "segmenter",
        )
    if max_image_pixels is not None:
        try:
            import PIL  # noqa: F401
        except ImportError as exc:
            raise ImportError(
                "make_vision_router checks image dimensions with Pillow; "
                'install it with `pip install "tempest-fastapi-sdk[vision]"` '
                "or pass max_image_pixels=None.",
            ) from exc
    if max_concurrent is not None and max_concurrent < 1:
        raise ValueError("max_concurrent must be >= 1 or None")
    load_errors = _image_load_errors()
    route_docs: RouteDocs = RouteDocs(docs_locale)
    router = APIRouter(
        prefix=prefix,
        tags=list(tags or ["vision"]),
        dependencies=list(dependencies) if dependencies is not None else None,
    )
    gate: contextlib.AbstractAsyncContextManager[object] = (
        asyncio.Semaphore(max_concurrent)
        if max_concurrent is not None
        else contextlib.nullcontext()
    )

    async def _predict[ResultT](
        task: AsyncVisionTask[ResultT],
        file: UploadFile,
    ) -> ResultT:
        """Read, bound-check and run one uploaded image through ``task``.

        Args:
            task (AsyncVisionTask[ResultT]): The loaded task object.
            file (UploadFile): The uploaded image.

        Returns:
            ResultT: The first ``Results`` of ``task.async_predict``.

        Raises:
            UploadTooLargeException: When the upload is too large (``413``).
            ValidationException: When the image declares too many pixels or
                fails to decode (``422``).
        """
        data = await read_upload_capped(
            file,
            max_bytes=max_upload_bytes,
            label="image",
        )
        async with gate:
            if max_image_pixels is not None:
                await asyncio.to_thread(_check_image, data, max_image_pixels)
            try:
                return (await task.async_predict(data))[0]
            except load_errors as exc:
                raise ValidationException(
                    message="upload is not a decodable image",
                ) from exc

    if classifier is not None:

        @router.post(
            "/classify",
            response_model=ClassificationSchema,
            summary=route_docs.summary("vision.classify"),
            description=route_docs.description("vision.classify"),
        )
        async def classify(file: UploadFile) -> ClassificationSchema:
            """Classify an uploaded image."""
            return to_classification_schema(await _predict(classifier, file))

    if detector is not None:

        @router.post(
            "/detect",
            response_model=list[DetectionSchema],
            summary=route_docs.summary("vision.detect"),
            description=route_docs.description("vision.detect"),
        )
        async def detect(file: UploadFile) -> list[DetectionSchema]:
            """Detect objects in an uploaded image."""
            return to_detection_schemas(await _predict(detector, file))

    if segmenter is not None:

        @router.post(
            "/segment",
            response_model=list[SegmentationSchema],
            summary=route_docs.summary("vision.segment"),
            description=route_docs.description("vision.segment"),
        )
        async def segment(file: UploadFile) -> list[SegmentationSchema]:
            """Segment instances in an uploaded image."""
            return to_segmentation_schemas(await _predict(segmenter, file))

    return router


__all__: list[str] = [
    "DEFAULT_MAX_CONCURRENT_IMAGE_DECODES",
    "DEFAULT_MAX_IMAGE_PIXELS",
    "DEFAULT_MAX_IMAGE_UPLOAD_BYTES",
    "AsyncVisionTask",
    "make_vision_router",
]
