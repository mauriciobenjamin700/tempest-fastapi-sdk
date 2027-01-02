"""A user's notification center: inbox, channels and delivery log.

Say "notify this user" once. The text lands in an inbox the user can page
and mark as read, and goes out on every channel the service has — the open
browser tab, the phone, the e-mail — with each attempt recorded:

* :class:`UserNotifier` — what the application calls; never raises unless
  asked to;
* :class:`NotificationProcessor` — stores the inbox row and delivers, in a
  background task by default or in a worker behind a broker
  (:class:`BrokerNotificationDispatcher`);
* :class:`NotificationChannel` — the one-method contract, with
  :class:`SSENotificationChannel`, :class:`PushNotificationChannel` and
  :class:`EmailNotificationChannel`;
* :class:`NotificationTexts` — events instead of ready-made texts, read by
  each user in their own language;
* :class:`NotificationInbox` and :func:`make_notifications_router` — the
  user's side;
* :class:`NotificationDeliveryLog` — the team's side: what was delivered,
  refused or never sent, and why;
* :class:`NotificationAckSigner` — optional: a signed URL in the payload
  with which the client says it received the notification.

:class:`NotificationDeliveryLog` also works alone, as the log of
:class:`~tempest_fastapi_sdk.push.DeviceService`.

Re-exports use the PEP 484 ``from x import Y as Y`` form combined with
``__all__`` so every type-checker accepts them.
"""

from tempest_fastapi_sdk.notifications.ack import (
    NotificationAckSigner as NotificationAckSigner,
)
from tempest_fastapi_sdk.notifications.channels import SSE_EVENT_NAME as SSE_EVENT_NAME
from tempest_fastapi_sdk.notifications.channels import (
    EmailNotificationChannel as EmailNotificationChannel,
)
from tempest_fastapi_sdk.notifications.channels import (
    NotificationChannel as NotificationChannel,
)
from tempest_fastapi_sdk.notifications.channels import (
    PushNotificationChannel as PushNotificationChannel,
)
from tempest_fastapi_sdk.notifications.channels import (
    SSENotificationChannel as SSENotificationChannel,
)
from tempest_fastapi_sdk.notifications.channels import (
    UserEmailNotificationChannel as UserEmailNotificationChannel,
)
from tempest_fastapi_sdk.notifications.delivery_log import (
    NotificationDeliveryLog as NotificationDeliveryLog,
)
from tempest_fastapi_sdk.notifications.dispatch import (
    DEFAULT_QUEUE_CHANNEL as DEFAULT_QUEUE_CHANNEL,
)
from tempest_fastapi_sdk.notifications.dispatch import (
    BrokerNotificationDispatcher as BrokerNotificationDispatcher,
)
from tempest_fastapi_sdk.notifications.dispatch import (
    InProcessNotificationDispatcher as InProcessNotificationDispatcher,
)
from tempest_fastapi_sdk.notifications.dispatch import (
    NotificationDispatcher as NotificationDispatcher,
)
from tempest_fastapi_sdk.notifications.dispatch import (
    NotificationPublisher as NotificationPublisher,
)
from tempest_fastapi_sdk.notifications.inbox import (
    NotificationInbox as NotificationInbox,
)
from tempest_fastapi_sdk.notifications.models import (
    BaseIntNotificationDeliveryModel as BaseIntNotificationDeliveryModel,
)
from tempest_fastapi_sdk.notifications.models import (
    BaseIntNotificationModel as BaseIntNotificationModel,
)
from tempest_fastapi_sdk.notifications.models import (
    BaseNotificationDeliveryModel as BaseNotificationDeliveryModel,
)
from tempest_fastapi_sdk.notifications.models import (
    BaseNotificationModel as BaseNotificationModel,
)
from tempest_fastapi_sdk.notifications.models import (
    BaseUUIDNotificationDeliveryModel as BaseUUIDNotificationDeliveryModel,
)
from tempest_fastapi_sdk.notifications.models import (
    BaseUUIDNotificationModel as BaseUUIDNotificationModel,
)
from tempest_fastapi_sdk.notifications.models import (
    NotificationReceiptMixin as NotificationReceiptMixin,
)
from tempest_fastapi_sdk.notifications.models import (
    make_notification_delivery_model as make_notification_delivery_model,
)
from tempest_fastapi_sdk.notifications.models import (
    make_notification_model as make_notification_model,
)
from tempest_fastapi_sdk.notifications.notifier import UserNotifier as UserNotifier
from tempest_fastapi_sdk.notifications.processor import (
    NotificationPreferences as NotificationPreferences,
)
from tempest_fastapi_sdk.notifications.processor import (
    NotificationProcessor as NotificationProcessor,
)
from tempest_fastapi_sdk.notifications.router import (
    make_notifications_router as make_notifications_router,
)
from tempest_fastapi_sdk.notifications.schemas import (
    DeliveryFailureSchema as DeliveryFailureSchema,
)
from tempest_fastapi_sdk.notifications.schemas import (
    DeliveryOutcomeEnum as DeliveryOutcomeEnum,
)
from tempest_fastapi_sdk.notifications.schemas import (
    DeliveryReceiptResponseSchema as DeliveryReceiptResponseSchema,
)
from tempest_fastapi_sdk.notifications.schemas import (
    DeliveryResponseSchema as DeliveryResponseSchema,
)
from tempest_fastapi_sdk.notifications.schemas import DeliveryResult as DeliveryResult
from tempest_fastapi_sdk.notifications.schemas import (
    DeliverySkipReasonEnum as DeliverySkipReasonEnum,
)
from tempest_fastapi_sdk.notifications.schemas import (
    DeliveryTotalSchema as DeliveryTotalSchema,
)
from tempest_fastapi_sdk.notifications.schemas import (
    NotificationChannelEnum as NotificationChannelEnum,
)
from tempest_fastapi_sdk.notifications.schemas import (
    NotificationJobSchema as NotificationJobSchema,
)
from tempest_fastapi_sdk.notifications.schemas import (
    NotificationMessage as NotificationMessage,
)
from tempest_fastapi_sdk.notifications.schemas import (
    NotificationPageSchema as NotificationPageSchema,
)
from tempest_fastapi_sdk.notifications.schemas import (
    NotificationParam as NotificationParam,
)
from tempest_fastapi_sdk.notifications.schemas import (
    NotificationResponseSchema as NotificationResponseSchema,
)
from tempest_fastapi_sdk.notifications.schemas import (
    UnreadCountSchema as UnreadCountSchema,
)
from tempest_fastapi_sdk.notifications.texts import (
    NotificationTexts as NotificationTexts,
)

__all__: list[str] = [
    "DEFAULT_QUEUE_CHANNEL",
    "SSE_EVENT_NAME",
    "BaseIntNotificationDeliveryModel",
    "BaseIntNotificationModel",
    "BaseNotificationDeliveryModel",
    "BaseNotificationModel",
    "BaseUUIDNotificationDeliveryModel",
    "BaseUUIDNotificationModel",
    "BrokerNotificationDispatcher",
    "DeliveryFailureSchema",
    "DeliveryOutcomeEnum",
    "DeliveryReceiptResponseSchema",
    "DeliveryResponseSchema",
    "DeliveryResult",
    "DeliverySkipReasonEnum",
    "DeliveryTotalSchema",
    "EmailNotificationChannel",
    "InProcessNotificationDispatcher",
    "NotificationAckSigner",
    "NotificationChannel",
    "NotificationChannelEnum",
    "NotificationDeliveryLog",
    "NotificationDispatcher",
    "NotificationInbox",
    "NotificationJobSchema",
    "NotificationMessage",
    "NotificationPageSchema",
    "NotificationParam",
    "NotificationPreferences",
    "NotificationProcessor",
    "NotificationPublisher",
    "NotificationReceiptMixin",
    "NotificationResponseSchema",
    "NotificationTexts",
    "PushNotificationChannel",
    "SSENotificationChannel",
    "UnreadCountSchema",
    "UserEmailNotificationChannel",
    "UserNotifier",
    "make_notification_delivery_model",
    "make_notification_model",
    "make_notifications_router",
]
