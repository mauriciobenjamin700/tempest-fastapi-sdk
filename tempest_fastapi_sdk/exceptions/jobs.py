"""Exception raised by :class:`~tempest_fastapi_sdk.tasks.JobStore` on enqueue."""

from tempest_fastapi_sdk.exceptions.too_many_requests import (
    TooManyRequestsException,
)


class JobOwnerLimitException(TooManyRequestsException):
    """Raised when an owner has no slot left for one more job.

    What ``JobStore(slots=...).enqueue(..., owner=...)`` answers instead of
    writing the row. It names neither the owner nor the limit, and sends no
    ``Retry-After``: a slot comes back when a job ends, and nobody knows when
    that is.
    """

    message: str = "This owner already has as many unfinished jobs as allowed"
    code: str = "JOB_OWNER_LIMIT_REACHED"


__all__: list[str] = [
    "JobOwnerLimitException",
]
