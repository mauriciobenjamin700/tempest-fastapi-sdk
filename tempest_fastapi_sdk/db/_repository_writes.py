"""Row-at-a-time inserts, updates and audited writes of the repository.

:class:`~tempest_fastapi_sdk.db.repository.BaseRepository` inherits this
unchanged; the split only keeps :mod:`tempest_fastapi_sdk.db.repository`
under the repository's file-size ceiling.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import (
    Any,
    List,
    cast,
)
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from tempest_fastapi_sdk.db._delete_conflict import has_pending_writes
from tempest_fastapi_sdk.db._repository_pagination import _RepositoryPagination
from tempest_fastapi_sdk.db._repository_types import ModelType, PrimaryKeyT, ResponseT
from tempest_fastapi_sdk.db.audit import (
    AuditRequestContext,
    BaseAuditLogModel,
    snapshot_model,
)
from tempest_fastapi_sdk.db.integrity import describe_database_error
from tempest_fastapi_sdk.db.model import BaseModel
from tempest_fastapi_sdk.db.signals import RepositorySignalEnum

logger = logging.getLogger("tempest_fastapi_sdk.db.repository")
"""The repository's logger, under the public module's name so filters keep matching."""


class _RepositoryWrites(_RepositoryPagination[ModelType, ResponseT, PrimaryKeyT]):
    """Insert and update rows one instance at a time, audited or not."""

    async def add(self, model: ModelType) -> ModelType:
        """Insert ``model`` into the database.

        Args:
            model (ModelType): The instance to insert.

        Returns:
            ModelType: The same instance with the ``id``, the timestamp
            columns and every other database-generated value loaded.
            Values the flush already brought back are not re-read; only
            what is still unloaded costs a ``SELECT`` (see
            :meth:`_load_server_values`).

        Raises:
            ConflictException: On integrity violations (unique
                constraint, FK error, etc.).
        """
        self._prepare_insert(model)
        try:
            await self._emit_signal(RepositorySignalEnum.PRE_SAVE, model)
            self.session.add(model)
            await self._commit()
            await self._load_server_values([model])
            await self._emit_signal(RepositorySignalEnum.POST_SAVE, model)
            return model
        except IntegrityError as exc:
            await self._rollback_after_failure()
            logger.warning(
                "IntegrityError on %s.add: %s",
                self.model.__name__,
                describe_database_error(exc),
            )
            raise self.create_conflict_exception(
                message=self._create_conflict_message,
            ) from exc
        except Exception:
            await self._rollback_after_failure()
            raise

    async def add_all(self, models: List[ModelType]) -> List[ModelType]:
        """Insert several models in a single transaction.

        Args:
            models (list[ModelType]): The instances to insert.

        Returns:
            list[ModelType]: The same list, every instance with its
            database-generated values loaded. Instances the flush left
            complete cost no ``SELECT``; the rest are re-read together,
            one ``SELECT`` per mapped class and batch of keys, instead of
            one per row (see :meth:`_load_server_values`).

        Raises:
            ConflictException: On integrity violations.
        """
        for model in models:
            self._prepare_insert(model)
        try:
            for model in models:
                await self._emit_signal(RepositorySignalEnum.PRE_SAVE, model)
            self.session.add_all(models)
            await self._commit()
            await self._load_server_values(models)
            for model in models:
                await self._emit_signal(RepositorySignalEnum.POST_SAVE, model)
            return models
        except IntegrityError as exc:
            await self._rollback_after_failure()
            logger.warning(
                "IntegrityError on %s.add_all: %s",
                self.model.__name__,
                describe_database_error(exc),
            )
            raise self.bulk_create_conflict_exception(
                message=self._bulk_create_conflict_message,
            ) from exc
        except Exception:
            await self._rollback_after_failure()
            raise

    async def save_with_outbox(
        self,
        model: ModelType,
        event: BaseModel,
    ) -> ModelType:
        """Insert ``model`` and an outbox ``event`` in one transaction.

        This is the write half of the transactional outbox pattern: the
        business row and the event row commit together, so an event can
        never reference a row that was rolled back (and a committed row
        always has its event durably queued). A separate
        :class:`~tempest_fastapi_sdk.db.outbox.OutboxRelay` later
        publishes the event and marks it sent.

        Args:
            model (ModelType): The business instance to insert.
            event (BaseModel): The outbox row to insert alongside it —
                typically ``OutboxModel.new_event(topic, payload)``.

        Returns:
            ModelType: The ``model`` instance after ``refresh`` so its
            ``id`` and timestamp columns are populated.

        Raises:
            ConflictException: On integrity violations (the whole
                transaction — model and event — is rolled back).
        """
        self._prepare_insert(model)
        try:
            self.session.add(model)
            self.session.add(event)
            await self._commit()
            await self._load_server_values([model])
            return model
        except IntegrityError as exc:
            await self._rollback_after_failure()
            logger.warning(
                "IntegrityError on %s.save_with_outbox: %s",
                self.model.__name__,
                describe_database_error(exc),
            )
            raise self.create_conflict_exception(
                message=self._create_conflict_message,
            ) from exc
        except Exception:
            await self._rollback_after_failure()
            raise

    @staticmethod
    def snapshot(model: ModelType) -> dict[str, Any]:
        """Capture a model's column values for a later audit diff.

        Take this **before** mutating an instance, then pass it to
        :meth:`update_audited` so the audit entry can diff before/after.

        Args:
            model (ModelType): The instance to snapshot.

        Returns:
            dict[str, Any]: A JSON-able ``{column: value}`` snapshot.
        """
        return snapshot_model(cast(BaseModel, model))

    async def add_audited(
        self,
        model: ModelType,
        *,
        actor: str | None = None,
        context: dict[str, Any] | None = None,
        event: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
        request_context: AuditRequestContext | None = None,
        actor_id: UUID | None = None,
        columns: Mapping[str, Any] | None = None,
    ) -> ModelType:
        """Insert ``model`` and a ``create`` audit row in one transaction.

        Requires the repository to be built with ``audit_model=...``. The
        business row and the audit row commit together, so the trail can
        never reference a row that was rolled back.

        Args:
            model (ModelType): The instance to insert.
            actor (str | None): Who performed the create (user id,
                e-mail, ``"system"``, ...).
            context (dict[str, Any] | None): Extra metadata (request id,
                reason, ...).
            event (str | None): Domain event name (``"consent.granted"``);
                needs :class:`~tempest_fastapi_sdk.db.audit.AuditRequestMixin`
                on the audit model.
            ip (str | None): Client IP; needs ``AuditRequestMixin``.
            user_agent (str | None): User agent; needs ``AuditRequestMixin``.
            request_context (AuditRequestContext | None): ``ip`` and
                ``user_agent`` from
                :meth:`~tempest_fastapi_sdk.db.audit.AuditRequestContext.from_request`;
                mutually exclusive with both.
            actor_id (UUID | None): The author's id, for an audit model
                that declares an ``actor_id`` column.
            columns (Mapping[str, Any] | None): Values for domain columns the
                audit subclass declares (``subject_id``, ``tenant_id``), each
                written to the column of the same name.

        Returns:
            ModelType: The instance after ``refresh``.

        Raises:
            RuntimeError: When no ``audit_model`` was configured.
            ValueError: When an origin value targets a column the audit
                model does not have (the transaction is rolled back).
            ConflictException: On integrity violations (the whole
                transaction is rolled back).
        """
        audit_model = self._require_snapshot_audit_model()
        self._prepare_insert(model)
        try:
            self.session.add(model)
            await self.session.flush()
            entry = audit_model.for_create(
                cast(BaseModel, model),
                actor=actor,
                context=context,
                event=event,
                ip=ip,
                user_agent=user_agent,
                request_context=request_context,
                actor_id=actor_id,
                columns=columns,
            )
            self.session.add(entry)
            await self._commit()
            await self._load_server_values([model])
            return model
        except IntegrityError as exc:
            await self._rollback_after_failure()
            logger.warning(
                "IntegrityError on %s.add_audited: %s",
                self.model.__name__,
                describe_database_error(exc),
            )
            raise self.create_conflict_exception(
                message=self._create_conflict_message,
            ) from exc
        except Exception:
            await self._rollback_after_failure()
            raise

    async def _reload_changed_json(
        self, model: ModelType, before: dict[str, Any]
    ) -> None:
        """Flush, then read back the JSON values that differ from ``before``.

        A list or dict in a column without ``MutableList`` / ``MutableDict``
        can be changed in place without SQLAlchemy writing it. Reading it
        back keeps the audit entry to what the database holds. Without such
        a difference nothing is flushed or read.

        Args:
            model (ModelType): The mutated instance.
            before (dict[str, Any]): Its earlier snapshot.
        """
        now = self.snapshot(model)
        changed = [
            key
            for key, value in now.items()
            if isinstance(value, dict | list) and before.get(key) != value
        ]
        if changed:
            await self.session.flush()
            await self.session.refresh(model, attribute_names=changed)

    async def update_audited(
        self,
        model: ModelType,
        before: dict[str, Any],
        *,
        actor: str | None = None,
        context: dict[str, Any] | None = None,
        event: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
        request_context: AuditRequestContext | None = None,
        actor_id: UUID | None = None,
        columns: Mapping[str, Any] | None = None,
    ) -> ModelType:
        """Persist mutations on ``model`` and an ``update`` audit row.

        ``before`` is a snapshot taken with :meth:`snapshot` *before* the
        instance was mutated; the audit row stores the changed-field
        diff. The business update and the audit row commit together.

        Args:
            model (ModelType): The mutated, session-attached instance.
            before (dict[str, Any]): The pre-mutation snapshot.
            actor (str | None): Who performed the update.
            context (dict[str, Any] | None): Extra metadata.
            event (str | None): Domain event name (``"consent.granted"``);
                needs :class:`~tempest_fastapi_sdk.db.audit.AuditRequestMixin`
                on the audit model.
            ip (str | None): Client IP; needs ``AuditRequestMixin``.
            user_agent (str | None): User agent; needs ``AuditRequestMixin``.
            request_context (AuditRequestContext | None): ``ip`` and
                ``user_agent`` from
                :meth:`~tempest_fastapi_sdk.db.audit.AuditRequestContext.from_request`;
                mutually exclusive with both.
            actor_id (UUID | None): The author's id, for an audit model
                that declares an ``actor_id`` column.
            columns (Mapping[str, Any] | None): Values for domain columns the
                audit subclass declares (``subject_id``, ``tenant_id``), each
                written to the column of the same name.

        Returns:
            ModelType: The instance after ``refresh``.

        Raises:
            RuntimeError: When no ``audit_model`` was configured.
            ValueError: When an origin value targets a column the audit
                model does not have.
            ConflictException: On integrity violations.
        """
        audit_model = self._require_snapshot_audit_model()
        try:
            await self._check_instance_write(model)
            await self._reload_changed_json(model, before)
            entry = audit_model.for_update(
                cast(BaseModel, model),
                before,
                actor=actor,
                context=context,
                event=event,
                ip=ip,
                user_agent=user_agent,
                request_context=request_context,
                actor_id=actor_id,
                columns=columns,
            )
            self.session.add(entry)
            await self._commit()
            await self.session.refresh(model)
            return model
        except IntegrityError as exc:
            await self._rollback_after_failure()
            logger.warning(
                "IntegrityError on %s.update_audited: %s",
                self.model.__name__,
                describe_database_error(exc),
            )
            raise self.update_conflict_exception(
                message=self._update_conflict_message,
            ) from exc
        except Exception:
            await self._rollback_after_failure()
            raise

    async def delete_audited(
        self,
        model: ModelType,
        *,
        actor: str | None = None,
        context: dict[str, Any] | None = None,
        event: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
        request_context: AuditRequestContext | None = None,
        actor_id: UUID | None = None,
        columns: Mapping[str, Any] | None = None,
    ) -> None:
        """Delete ``model`` and write a ``delete`` audit row in one tx.

        Snapshots the row before deleting it, so the trail keeps the
        final state of what was removed.

        Args:
            model (ModelType): The session-attached instance to delete.
            actor (str | None): Who performed the delete.
            context (dict[str, Any] | None): Extra metadata.
            event (str | None): Domain event name (``"consent.granted"``);
                needs :class:`~tempest_fastapi_sdk.db.audit.AuditRequestMixin`
                on the audit model.
            ip (str | None): Client IP; needs ``AuditRequestMixin``.
            user_agent (str | None): User agent; needs ``AuditRequestMixin``.
            request_context (AuditRequestContext | None): ``ip`` and
                ``user_agent`` from
                :meth:`~tempest_fastapi_sdk.db.audit.AuditRequestContext.from_request`;
                mutually exclusive with both.
            actor_id (UUID | None): The author's id, for an audit model
                that declares an ``actor_id`` column.
            columns (Mapping[str, Any] | None): Values for domain columns the
                audit subclass declares (``subject_id``, ``tenant_id``), each
                written to the column of the same name.

        Raises:
            RuntimeError: When no ``audit_model`` was configured.
            ValueError: When an origin value targets a column the audit
                model does not have.
            AppException: ``self.delete_conflict_exception``, when one was
                configured and a foreign key still references the row.
            IntegrityError: Any other integrity violation, and that one
                too when no class was configured.
        """
        audit_model = self._require_snapshot_audit_model()
        pending = has_pending_writes(self.session)
        try:
            await self._check_instance_write(model)
            entry = audit_model.for_delete(
                cast(BaseModel, model),
                actor=actor,
                context=context,
                event=event,
                ip=ip,
                user_agent=user_agent,
                request_context=request_context,
                actor_id=actor_id,
                columns=columns,
            )
            await self.session.delete(model)
            self.session.add(entry)
            await self._commit()
        except IntegrityError as exc:
            await self._rollback_after_failure()
            self._raise_delete_conflict(exc, "delete_audited", pending=pending)
            raise
        except Exception:
            await self._rollback_after_failure()
            raise

    async def record_event(
        self,
        event: str,
        *,
        subject: ModelType | None = None,
        changes: dict[str, Any] | None = None,
        actor: str | None = None,
        context: dict[str, Any] | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
        request_context: AuditRequestContext | None = None,
        actor_id: UUID | None = None,
        columns: Mapping[str, Any] | None = None,
    ) -> BaseAuditLogModel:
        """Write an ``event`` audit row — a domain event with no mutation.

        For facts that change no row of this repository's model ("consent
        granted", "export requested", "login failed"). ``entity`` is this
        repository's model name; ``entity_id`` is ``subject``'s id, or
        ``""`` when the event concerns no single row. Commits like the
        other write methods — or only flushes inside an open
        :meth:`transaction` block / with ``autocommit=False``.

        Args:
            event (str): Domain event name (``"export.requested"``).
            subject (ModelType | None): The row the event concerns.
            changes (dict[str, Any] | None): Optional payload; stored as
                ``{}`` when ``None``.
            actor (str | None): Who triggered the event.
            context (dict[str, Any] | None): Extra metadata.
            ip (str | None): Client IP.
            user_agent (str | None): User agent.
            request_context (AuditRequestContext | None): ``ip`` and
                ``user_agent`` together; mutually exclusive with both.
            actor_id (UUID | None): The author's id, for an audit model
                that declares an ``actor_id`` column.
            columns (Mapping[str, Any] | None): Values for domain columns the
                audit subclass declares (``subject_id``, ``tenant_id``), each
                written to the column of the same name.

        Returns:
            BaseAuditLogModel: The persisted audit row.

        Raises:
            RuntimeError: When no ``audit_model`` was configured.
            ValueError: When the audit model lacks
                :class:`~tempest_fastapi_sdk.db.audit.AuditRequestMixin`
                (the event name has nowhere to go), or another origin value
                targets a missing column.
        """
        audit_model = self._require_audit_model()
        entry = audit_model.for_event(
            event,
            entity=self.model.__name__,
            entity_id="" if subject is None else str(getattr(subject, "id", "")),
            changes=changes,
            actor=actor,
            context=context,
            ip=ip,
            user_agent=user_agent,
            request_context=request_context,
            actor_id=actor_id,
            columns=columns,
        )
        try:
            self.session.add(entry)
            await self._commit()
            return entry
        except Exception:
            await self._rollback_after_failure()
            raise

    async def update(self, model: ModelType) -> ModelType:
        """Persist mutations made on an attached ``model``.

        The instance must already be tracked by the session (e.g.
        returned by :meth:`get`) with its fields modified. This
        method only commits and refreshes.

        Args:
            model (ModelType): The mutated instance.

        Returns:
            ModelType: The same instance after ``refresh``.

        Raises:
            ConflictException: On integrity violations.
        """
        try:
            await self._check_instance_write(model)
            await self._emit_signal(RepositorySignalEnum.PRE_SAVE, model)
            await self._commit()
            await self.session.refresh(model)
            await self._emit_signal(RepositorySignalEnum.POST_SAVE, model)
            return model
        except IntegrityError as exc:
            await self._rollback_after_failure()
            logger.warning(
                "IntegrityError on %s.update: %s",
                self.model.__name__,
                describe_database_error(exc),
            )
            raise self.update_conflict_exception(
                message=self._update_conflict_message,
            ) from exc
        except Exception:
            await self._rollback_after_failure()
            raise

    async def update_many(self, models: List[ModelType]) -> List[ModelType]:
        """Commit several mutated instances in a single transaction.

        Args:
            models (list[ModelType]): The mutated instances.

        Returns:
            list[ModelType]: The same list.

        Raises:
            ConflictException: On integrity violations.
        """
        try:
            for model in models:
                await self._check_instance_write(model)
            for model in models:
                await self._emit_signal(RepositorySignalEnum.PRE_SAVE, model)
            await self._commit()
            for model in models:
                await self._emit_signal(RepositorySignalEnum.POST_SAVE, model)
            return models
        except IntegrityError as exc:
            await self._rollback_after_failure()
            logger.warning(
                "IntegrityError on %s.update_many: %s",
                self.model.__name__,
                describe_database_error(exc),
            )
            raise self.bulk_update_conflict_exception(
                message=self._bulk_update_conflict_message,
            ) from exc
        except Exception:
            await self._rollback_after_failure()
            raise
