# SHIPPED.md — o que o SDK já cobre

Inventário do que está entregue, para não re-planejar trabalho pronto.
Vive fora do `CLAUDE.md` de propósito: ele carrega as **regras**, e uma
regra que chega depois de 800 linhas de histórico não dispara. A cada
release, o que shippou é escrito aqui; as regras ficam lá, curtas e no
começo.

**Esta é a fonte da verdade sobre escopo entregue.** Se uma linha daqui
descreve como backlog algo que já existe (ou vice-versa), corrija na
mesma PR — nenhum teste lê prosa.

O histórico completo por versão, com Added/Changed/Fixed, está em
[`CHANGELOG.md`](CHANGELOG.md); este arquivo é o mapa por assunto.

## Roadmap — features we still owe

The SDK currently covers (Sep 2025+, post-v0.31.x):

- **Auth** — JWT/bearer/role/permission/X-Token deps (JWT deps
  read the token from header → cookie → query string via
  `query_param=`, for cookieless `EventSource`/SSE clients), full
  bundled flow (`UserAuthService` + `make_auth_router` covering
  signup/activate/login/password-reset; signup is closable since
  v0.272.0 via `AUTH_SIGNUP_ENABLED=false` or `allow_signup=False`,
  which keeps the route out of the app **and** out of the OpenAPI
  schema while leaving activation mounted), `BaseUserModel` +
  `BaseUserTokenModel` (nullable `payload` column carrying flow
  context), email change/re-verify/recovery
  (`request_email_change`/`confirm_email_change`,
  `request_email_verification`/`confirm_email_verification`,
  `request_email_recovery` — password + MFA-if-enrolled, opt-in
  `AUTH_EMAIL_RECOVERY_ENABLED`; old-email security notice via
  `AUTH_EMAIL_CHANGE_NOTIFY_OLD`; `EMAIL_CHANGE` token purpose;
  JSON + backend HTML pages + bilingual templates), OAuth2/OIDC
  providers (`GoogleOAuthClient`, `GitHubOAuthClient`,
  `OIDCProvider`) **plus the five bundled social-login routes since
  v0.273.0** (see the dedicated bullet below), CSRF middleware +
  `make_csrf_token_dependency`,
  opt-in DB-backed opaque refresh tokens
  (`BaseUserRefreshTokenModel`, `make_user_refresh_token_model`,
  `refresh_token_model=` on `UserAuthService`) with rotation,
  family-wide reuse detection (durable since v0.252.0: the detection path
  reads `family_id`, rolls the request's staged writes back itself, and only
  then issues the `UPDATE` and a `commit` that outlives the unwind — before,
  the revocation only reached `flush()` and went out with the session
  teardown, so detection without consequence looked like the theft had been
  handled) and `POST /auth/logout` (`LogoutSchema`). **WebAuthn / passkeys (v0.217.0, extra `[webauthn]` =
  `fido2`):** `WebAuthnService` (both ceremonies + list/delete),
  `BaseWebAuthnCredentialModel`/`make_web_authn_credential_model`,
  `Memory`/`RedisWebAuthnChallengeStore` (`GETDEL`, so single-use holds under
  concurrency), six routes via `make_auth_router(webauthn=)` gated by
  `AUTH_WEBAUTHN_ENABLED` (missing service raises at wiring, like
  `recovery_code_model`). Beyond what `fido2` verifies the SDK checks the
  **signature counter** (a stalled one is the spec's cloned-authenticator
  signal; authenticators reporting `0` are exempt — for them it carries no
  information), pops the challenge on use, keeps credential IDs unique per
  *table*, and answers `authenticate_begin` identically for an unknown email
  (otherwise it is an enumeration oracle). `AUTH_WEBAUTHN_RP_ID` is the
  security boundary — changing it invalidates every credential;
  `AUTH_WEBAUTHN_ALLOWED_ORIGINS` **replaces** the `fido2` default rule
  rather than extending it. Passkey login deliberately skips the MFA
  challenge, so registering a passkey requires the password plus, on an MFA
  account, the second factor (`WebAuthnRegisterBeginSchema`,
  `UserAuthService.reauthenticate`, v0.335.0). Tests drive real crypto through a software authenticator
  (`tests/auth/webauthn_authenticator.py`) — a mocked verifier would assert
  away exactly the properties worth testing. Recipe:
  `docs/recipes/webauthn.md`. **Token-type checks for foreign tokens
  (v0.258.0):** `token_type_allowed(..., strict=True, legacy_claims=("type",))`;
  since #972 `legacy_claims` defaults to `("type", "token_type")`
  (`DEFAULT_LEGACY_TYPE_CLAIMS`).
  The default — a payload without `typ` passes — is right for tokens this SDK
  minted and wrong for everyone else's: a service that already separated
  access from refresh under a claim of its own has no `typ` and none of the
  SDK's fallback markers, so every legacy token reached the accept path and a
  refresh token authorized any call site for the length of its TTL.
  `legacy_claims` names where else to read the type from (in order, only when
  `typ` is absent); `strict` refuses what stays unclassified, and does **not**
  disable the SDK's own `refresh: True` / `purpose: "mfa_pending"` markers.
  **(0.364.0, #778)** Back-office account management with no link:
  `UserAuthService.admin_create_user` (active account, signup's policy /
  protected fields / conflict, `email_verified_at` unset) and
  `admin_set_password` (reset's policy, revokes sessions and passkeys by
  default); neither consults `require_mail_delivery`. Tests:
  `tests/auth/test_admin_account_management.py`.
- **Firebase ID token verification (v0.230.0, extra `[firebase]` =
  `firebase-admin`)** — for services whose clients sign in with Firebase and
  arrive with an ID token. `FirebaseAuth` owns the idempotent
  `get_app()`/`except ValueError` init (two instances with the same
  `app_name` share one app; distinct names talk to distinct projects),
  verifies off the event loop via `asyncio.to_thread`, and takes the
  credential from inline JSON, a service-account file, or the environment's
  default credential, in that order. `FirebaseIdentity` is a frozen dataclass
  (`uid`, `email`, `email_verified`, `phone_number`, `provider`, full
  `claims`); `FirebaseUserResolver[UserT]` is the seam from a uid to the
  project's user, since the SDK does not own that rule. Dependencies:
  `get_identity` / `get_uid` (strict) and `get_optional_identity` (soft,
  `None`). Every failure carries its own `code` —
  `FIREBASE_TOKEN_MISSING` / `_INVALID` / `_EXPIRED` / `_REVOKED`,
  `FIREBASE_UNAVAILABLE`, and `FIREBASE_USER_DISABLED` at **403** (the caller
  proved who they are), which is also the one failure the soft variant still
  raises. The `except` ordering is load-bearing: on `firebase-admin` 7.5.0
  `ExpiredIdTokenError` and `RevokedIdTokenError` are subclasses of
  `InvalidIdTokenError` (measured), so catching the parent first would
  collapse three codes into one — a parametrized test pins it. The extra is
  heavy (33 packages, 52 MB measured) and deliberately **out of `[all]`**;
  the import is lazy, so only construction needs it. Tests run offline: a
  locally generated RSA service account plus a patch on the real
  `verify_id_token`, and one test feeds a non-JWT to the genuine verifier,
  which rejects it structurally before any network call. Config:
  `FirebaseSettings` (`FIREBASE_PROJECT_ID`, `FIREBASE_CREDENTIALS_PATH`,
  `FIREBASE_CREDENTIALS_JSON`). Recipe: `docs/recipes/firebase-auth.md`.
- **Unified push, web + mobile (v0.231.0)** — `tempest_fastapi_sdk.push`.
  `PushDispatcher` is a one-method `Protocol` (the `UploadStorage` shape);
  `WebPushTransport` adapts the existing VAPID dispatcher and `FCMTransport`
  delivers to iOS/Android through `firebase_admin.messaging`, reusing the
  `[firebase]` extra and the service account `FirebaseAuth` loaded
  (`FCMTransport(auth=...)` via the new `FirebaseAuth.app`).
  `BaseDeviceTokenModel` holds browsers and phones in one table;
  `DeviceService` registers idempotently by token (since #632 a token of
  another account stays with its owner; `transfer_ownership=True` moves it),
  fans out concurrently, and prunes on one rule
  with two vocabularies — 404/410 on the web, `UnregisteredError` /
  `SenderIdMismatchError` on FCM. `PushFanoutResult` separates `delivered` /
  `pruned` / `failed` / `skipped`, and `skipped` never deletes: a web-only
  service keeps its iOS rows. `make_push_router` exposes register/unregister
  plus the VAPID key; `PushSettings` resolves the `enabled` collision between
  `WebPushSettings` and `FirebaseSettings`. Tokens are masked everywhere
  (`mask_push_token`). **`webpush` is untouched** — the VAPID code stays
  there (moving it would create an import cycle between the two packages) and
  `tests/webpush/` passes with zero edits. Two measured details:
  `Message.token` is deprecated in favour of `fid` on firebase-admin 7.5.0
  but they are different wire fields, so registration tokens stay in `token`;
  and FCM's `InvalidArgumentError` prunes only when the server's sentence
  says the registration token is not valid (#1192), because the type covers
  malformed payloads too and pruning on it would wipe a fleet.
  `PushResult` carries `message_id`, `error_code` (provider's word or
  `PushErrorCodeEnum`) and `status_code`; `PushDispatcher.send` returns
  `str | None`. Recipe: `docs/recipes/push.md`.
- **Notification center** — `tempest_fastapi_sdk.notifications` (#1212,
  #1193). `UserNotifier.notify` never raises unless `strict=True`; the
  `NotificationProcessor` commits the inbox row first and then delivers on
  each `NotificationChannel` independently (SSE, push, e-mail shipped).
  Dispatch is in-process by default (`InProcessNotificationDispatcher`,
  `drain()` on shutdown) or over any broker
  (`BrokerNotificationDispatcher` + the `NotificationPublisher` protocol,
  which `MessageBroker` satisfies). `NotificationTexts` renders an event in
  the reader's language and refuses a missing placeholder at the sender; an
  event without text is a signal, SSE only. `NotificationDeliveryLog` is the
  single log of every channel, push included: `DeviceService(delivery_log=)`
  feeds it without the rest of the center. It writes in its own session,
  never raises and never stores a token; retention is `purge_older_than`.
  A redelivered job writes the inbox once and only completes the channels
  the log has no row for; two workers with the same job take turns through
  `claimed_until` on the inbox row, which expires, and `delivery_timeout=`
  cuts a channel that would outlive it. A worker subscribes to a
  `retry_queues` topology: a plain `broker.on(name)` drops what fails.
  Database errors reach the log without the notification's text. Not built: an e-mail template (plain text only)
  and a preferences table (the project answers `NotificationPreferences`).
  Recipe: `docs/recipes/notifications.md`.
- **Notification receipts** — `NotificationAckSigner` (#1292). The SSE and
  push channels put a signed `data.ack_url` in the payload and the client
  calls it on arrival; `make_notifications_router(ack_signer=, delivery_log=)`
  answers it without login and `NotificationDeliveryLog.mark_received` keeps
  the first time in `received_at`. The MAC covers notification, channel and
  expiry as raw text and is checked before anything is parsed or read, so a
  malformed URL is a `403`. Opt-in: the column comes from
  `NotificationReceiptMixin` (or `track_receipts=True`) and a table without
  it is refused at start-up (or on first resolution when `delivery_log` is a
  FastAPI dependency provider, #1306, so `app.dependency_overrides` can swap it). A `404` may mean the record is not written yet;
  the recipe's client tries again. Limits: devices share the URL, so
  `received_at` means at least one of them; a signal and a push sent outside
  the center carry no URL; only `delivered` rows are marked. Not built: a
  received/delivered total. Tests: `tests/notifications/test_ack.py`.
- **Offline-first push with an owner** — `tempest_fastapi_sdk.sync` (#1228).
  `OwnedSyncService` upserts by the client's `id` in one statement with the
  owner in the `WHERE` of `DO UPDATE`; no row back means another account,
  answered as the repository's `404`. It starts with an `UPDATE` that
  changes nothing, which locks the stored row on PostgreSQL and takes
  SQLite's write lock before any read. Last write wins, a tombstone is
  revived, only `writable_fields` are copied, `_after_save` shares the
  transaction, `_require_owned` checks a reference. A value its column
  cannot hold (text length, `NUL`, integer range) is a `422` on every
  database, so an offline queue does not retry it for ever.
  `make_sync_router`
  mounts the four routes. Underneath, `bulk_upsert(conflict_where=)`. Not
  built: telling the account's other devices by Web Push (second step in
  the issue). Recipe: `docs/recipes/offline-sync.md`, which lost its
  hand-written upsert.
- **Legal documents and consent** — `tempest_fastapi_sdk.legal` (#1211).
  `LegalDocuments` reads `<root>/<kind>/v<N>.md` at construction (a broken
  file stops the boot) and keeps them in memory; `store=` takes anything
  with `get`/`set` (`redis.asyncio.Redis` as is, no `[cache]` extra) so
  replicas agree during a rolling deploy, and `warm_up` never replaces a
  newer version. `LegalService.accept` is one `ON CONFLICT DO NOTHING` per
  user, type and version; sending the version read turns a stale screen
  into a `409`. `status` compares files with rows, so a new version is
  pending with no migration. The user FK is `RESTRICT` by default, and the
  acceptance's columns are in `__readonly_columns__`: evidence is not
  edited. Not
  built: a dependency that blocks routes while something is pending.
  Recipe: `docs/recipes/legal-documents.md`.
- **Per-user tables keyed by UUID or int** — `user_id_column` /
  `UserIdType` / `UserIdT` in `tempest_fastapi_sdk.db` (module
  `db/user_id.py`): the one helper behind every `make_*_model` that takes
  `user_id_type=`. `make_device_token_model` uses it, and
  `DeviceService[Model, int]` types the integer-keyed service (`UUID` stays
  the default). Hand-written classes subclass `BaseUUID*Model` / `BaseInt*Model`
  (notifications, coupons, legal, invitations; #1364). The bases are not generic:
  mypy and pyright refuse `Model.user_id` on a parametrized base. The older per-user factories (auth, wallet, reviews, chat,
  web push subscription) still assume UUID.
- **Stripe (v0.232.0, no extra)** —
  `tempest_fastapi_sdk.integrations.payment.stripe`. `StripeClient` over
  `HTTPClient` with a generic `StripeResource` (create/retrieve/update/delete/
  list + `auto_paginate`) across nine resources; `Idempotency-Key` on every
  write; `stripe_http_client` pinning `Stripe-Version`; zero- and
  three-decimal-aware money helpers; webhook verification over `t.body` with
  a replay window, rotation support and a `sign_payload` for tests;
  `StripeEvent` (265 types generated from the spec, drift-tested);
  `StripeError` carrying type/code/decline_code/param/request_id; thin
  response models with `extra="allow"`. Ships alongside two pieces of general
  value: **`form_encode`** (bracket-notation flattening, public) and the
  **generator reading the request body's media type** so form-only APIs emit
  `data=form_encode(payload)`. Also fixes a parser bug where note sinks were
  removed by equality, aborting any re-entrant spec.
  **The client is hand-written on purpose**: generating Stripe's spec yields
  3.3 MB of schemas costing 5.8 s / 492 MB RSS to import, and `/v1/prices`
  alone reaches 864 of 1440 schemas, so no small subset exists. Measurements
  and the fetch/regen steps live in `scripts/regen_stripe.py`. Recipe:
  `docs/recipes/stripe.md`.
- **Permission guards (v0.167.0)** — `@requires(*guards, user_param=None)`
  (`tempest_fastapi_sdk.authz`, re-exported at the root) runs plain
  `(user) -> user | None` guards before a function body, at any layer, sync or
  async; guards deny by raising an `AppException`, and a non-`None` return
  replaces the user the body sees (how `require_active` narrows `UserT | None`).
  The user param resolves from the annotations (`BaseModel`/`BaseUserModel`
  subclass), `user_param=` disambiguates. Misuse caught in three places:
  `TempestPermissionError` at import (no guard, wrong arity, async guard on a
  sync fn, unresolvable user param), `GuardContractWarning` at call time
  (foreign exception, `return False`), and
  `tempest permissions [--check|--strict|--path]` statically (`ast`) — errors
  `no-guards`/`user-param-missing`/`user-param-ambiguous`/`guard-arity`/
  `guard-async-in-sync`/`guard-returns-bool`/`guard-foreign-exception`,
  warnings `guard-never-denies`/`guard-missing-annotation`/`guard-return-type`/
  `guard-unresolved` (ambiguous or out-of-scope guard reported, never guessed).
  `openapi-errors` follows the guards, so their exceptions land in
  `error_responses(...)`. `declared_guards`/`guarded_user_param` introspect a
  route. **Metadata (v0.168.0):** a guard may declare a 2nd param
  `meta: dict[str, Any]` — `meta={...}` literals fixed at decoration plus
  `include_args=True` merging the call's args (user excluded, omitted params
  contribute defaults, `Depends(...)` markers dropped, `meta=` wins a name
  clash); one-param guards untouched; `TempestPermissionError` when `meta=`
  isn't a mapping or nothing consumes it; `guard_metadata(fn)` reads the
  literals; new static codes `meta-unused` (error), `guard-meta-missing`/
  `guard-meta-annotation`/`meta-key-collision` (warnings). Recipe:
  `docs/recipes/permission-guards.md`.
- **DB** — `AsyncDatabaseManager` (+ `is_memory_sqlite_url` /
  `shared_memory_url`, v0.252.0: a `:memory:` URL is rewritten to a
  shared-cache database with a normal pool, so overlapping sessions stop
  dying on `cannot start a transaction within a transaction` without giving
  up savepoint atomicity; `poolclass=` from the caller is never
  overridden), `BaseRepository[T]` with
  bulk ops (`bulk_create_values`, `bulk_upsert` — `on_conflict="update"` or
  the idempotent `"nothing"`, `returning_ids=True` for the created ids, #581 —,
  `get_or_create` / `add_or_return` for atomic create-or-fetch by natural
  key returning `(row, created)` with no `UPDATE`, #1092/#1093 —,
  `bulk_update`,
  `add_all`, etc.), `AlembicHelper`, `BaseModel`, audit /
  soft-delete mixins, `reorder_base_columns_first` Alembic
  hook so generated migrations ship `id`/`is_active`/
  `created_at`/`updated_at` first. `alembic.ini` ships with
  `sqlalchemy.url` empty — URL resolves at runtime from env /
  settings / constructor. **First-boot bootstrap (v0.275.0):**
  `AlembicHelper.sync_schema()` tells an empty database, one that
  predates Alembic and one already migrated apart, reporting which path
  it took via `SchemaSyncOutcomeEnum`; `adopt()` stamps the **base** (never
  `head`), `base_revision()` and `has_existing_schema()` are the two
  questions behind it. On an empty database the whole tree runs without the
  destructive guard (no data to lose), so a past `drop_column` never blocks
  a first boot; the other two states keep it. Exists because `create_tables()` + `stamp("head")`
  is a plausible bootstrap that leaves an old schema with Alembic
  declaring itself up to date — recipe `docs/recipes/migrations.md`.
  **Async callers (#323):** every `AlembicHelper` method that runs
  `env.py` has an `*_async` twin (`upgrade_async`, `sync_schema_async`,
  `check_async`, ... — same signature, worker thread, works with any
  `env.py` already generated); the sync method raises a `RuntimeError`
  naming the twin when a loop is running, instead of Alembic's nested
  `asyncio.run` error. Generated `env.py` also accepts
  `config.attributes["connection"]` (Alembic connection sharing).
  Guard: `tests/db/test_migrations_async.py`. **Quiet, bind-aware revision
  read (#805):** `current()` reads `alembic_version` with a plain `SELECT`
  (no `MigrationContext`, so no `Context impl ...` log per probe); the
  readers take `bind=` (sync `Engine`/`Connection`, async
  `AsyncEngine`/`AsyncConnection` on `_async`) and then create/dispose no
  engine; `schema_at_head_check(db)` is the ready-made
  `make_health_router(checks=...)` entry. Tests:
  `tests/db/test_migrations_current_read.py`. **Transactions (v0.200.0):**
  `transaction(session)` / `savepoint(session)` (+ `repo.transaction()` /
  `.savepoint()`), depth counter in `session.info` so **every repository on
  that session joins the same block**; `commit()`/`flush()`/`rollback()` on
  the repository (`commit()` degrades to flush inside a block, `rollback()`
  inside one raises), `autocommit=False`. `enable_sqlite_savepoints` is
  applied to every SQLite engine `AsyncDatabaseManager` builds — without it
  `RELEASE SAVEPOINT` **commits** on pysqlite, so test and production
  disagreed about atomicity. **SQLite concurrency (v0.227.0):** every
  SQLite engine also opens in **WAL** with a 30 s busy timeout
  (`sqlite_wal=` / `sqlite_busy_timeout=`, `DATABASE_SQLITE_WAL` /
  `DATABASE_SQLITE_BUSY_TIMEOUT`, public `enable_sqlite_wal`), which is
  what lets a web process and a `taskiq worker` share one file — measured
  across two processes, the rollback journal fails the writer with
  `database is locked` where WAL commits at once. **SQLite foreign keys
  (#395, v0.304.0):** every SQLite engine `AsyncDatabaseManager` and
  `create_test_engine` build runs `PRAGMA foreign_keys=ON` from a `connect`
  listener (`sqlite_foreign_keys=` / `DATABASE_SQLITE_FOREIGN_KEYS` /
  `create_test_engine(foreign_keys=)`, public `enable_sqlite_foreign_keys`),
  so an orphan raises and `ON DELETE CASCADE` deletes; both paths go through
  one internal `_configure_sqlite_engine`, so `create_test_engine` also got
  the savepoint fix. Migration engines stay FK-off (batch mode rebuilding a
  parent cascades its children away, 3 -> 0 rows, no error) and the
  generated `env.py` refuses a handed-over FK-on connection
  (`require_sqlite_foreign_keys_off`). Guards:
  `tests/db/test_sqlite_foreign_keys.py`,
  `tests/db/test_migrations_foreign_keys.py`,
  `tests/test_engine_configuration_guard.py`. **SQLite Unicode case
  (#945):** the same `_configure_sqlite_engine` registers Unicode `lower` /
  `upper` (`deterministic=True`) on every connection (public
  `enable_sqlite_unicode_case`), so `icontains` / `iexact` / `ilike` / the
  `name` shortcut fold accents on SQLite as on PostgreSQL; plain `like`
  keeps SQLite's ASCII-only folding. Guard:
  `tests/db/test_sqlite_unicode_case.py`. **Refused `COMMIT` (#411,
  v0.304.0):** `enable_sqlite_savepoints` also registers a pool `reset`
  listener that rolls back when the driver is still `in_transaction`, so a
  `COMMIT` refused with `database is locked` no longer returns the
  connection to the pool inside its `BEGIN`. Guard:
  `tests/db/test_sqlite_failed_commit.py`. **Search (v0.200.0):**
  `search()` portable
  (escaped ILIKE, AND across words, OR across columns) +
  `full_text_search()` (`websearch_to_tsquery` + `ts_rank` + `setweight` on
  PG, falls back elsewhere; `supports_full_text` reports which);
  `search_condition()`/`full_text_condition()` return the clause and
  `where=` now takes `WhereClause = Q | ColumnElement[bool]`, so a search
  paginates through `paginate()`. Regconfig is inlined, not bound — asyncpg
  cannot infer `regconfig` for a placeholder. **Enum columns (v0.200.0):**
  `TempestEnum` via `BaseModel.type_annotation_map`, so `Mapped[MyEnum]`
  stores the **value**, gets a `CHECK` on SQLite and an `_enum`-suffixed
  native type on PG; `enum_column()` for `default`/`index`. **BREAKING** —
  the previous default stored `.name`. **Enum migrations (v0.200.0):**
  `op.replace_enum` (rename+recreate+cast inside the transaction, defaults
  read from `information_schema` and restored, `value_map=` for renames,
  reversible; SQLite rebuilds via `copy_from` because batch mode otherwise
  carries the stale CHECK), `sync_enum_types` autogenerate hook (compares
  `pg_enum` / the CHECK — autogenerate compares neither), and
  `render_enum_types` (without it **every migration touching an enum column
  failed on import**). Both wired into `env.py.template`. **Enum CHECK +
  downgrade (0.309.0, #453/#454):** `render_enum_types` omits the
  type-bound CHECK (SQLAlchemy 2.1 + Alembic 1.20 rendered two, PG refused
  the second); `op.drop_enum_type` (`DROP TYPE IF EXISTS` on PG, no-op
  elsewhere) + `drop_enum_types_on_downgrade` hook (type leaves with the last
  table). **Generated env.py (0.309.0, #451):** three statements calling
  `run_alembic_env(metadata)` (body lives in `db/alembic_env.py`,
  `DEFAULT_REVISION_HOOKS` to extend), ruff-clean under both src layouts,
  `alembic.ini` with `prepend_sys_path = .` + `path_separator = os`.
  **Nome do tipo e rename (#518):** `enum_type_name` tira um `Enum` final
  da classe (`CandidateSlugEnum` → `candidate_slug_enum`, sem
  `_enum_enum`); `op.rename_enum_type` (PG `ALTER TYPE ... RENAME`, SQLite
  renomeia o `CHECK`) detectado pelo `sync_enum_types`, que também passou a
  escrever o reverso de `replace_enum`/`rename_enum_type` no downgrade.
  **CHECK por coluna no batch do SQLite (#526):** `sqlite_enum_checks`
  (hook) + `op.create_enum_check`/`op.drop_enum_check` (no-op fora do
  SQLite): `add_column` enum ganha o `CHECK` nomeado por coluna, `drop_column`
  derruba o `CHECK` antes; segunda coluna do mesmo enum vira
  `ck_<tabela>_<enum>_<coluna>` no `TempestEnum`.
  **Tipo de coluna enum nova (#527):** `create_enum_types_on_add_column`
  (hook) + `op.create_enum_type` (`CREATE TYPE` só se faltar, no-op fora
  do PG) antes do `add_column`; `drop_enum_types_on_downgrade` cobre
  `drop_column` também.
  **`check()` de enum no SQLite (0.313.0, #483):** `run_alembic_env` passa
  `include_object=type_bound_check_include_object(metadata)`, que descarta do
  lado do banco o `CHECK` cujo `(tabela, nome)` casa um `CHECK` `_type_bound`
  da metadata — o comparador do Alembic lê a constraint refletida mas pula a da
  metadata (`all_table_check_constraints` filtra `_type_bound`), então `check()`
  propunha um `remove_constraint` fantasma para `ck_<tabela>_<enum>` logo depois
  de um `upgrade head` limpo. A tabela entra na chave para que duas tabelas com
  um `CHECK` homônimo não escondam o drift uma da outra. Drift real continua
  acusado — inclusive a mudança de membro do enum, que faz o
  `sync_enum_types` anexar um `ReplaceEnumOp`; sem `ReplaceEnumOp.to_diff_tuple`
  o `check()` levantava `NotImplementedError` ao achatar as operações
  (`UpgradeOps.as_diffs`), então o drift virava crash em vez de relatório. Não
  foi introduzido pelo #482 (já reproduzia no `env.py` anterior). Testes:
  `tests/db/test_alembic_env.py::TestCheckOnSqlite` e
  `::TestTypeBoundCheckIncludeObject`.
  **`inherit_schema` no SQLAlchemy 2.1 (0.313.0, #496):**
  `TempestEnum._resolve_for_python_type` lê `_inherit_schema` (atributo
  interno) em vez da propriedade deprecada e só repassa o parâmetro
  `inherit_schema` quando verdadeiro, então `Mapped[Enum]` não emite
  `SADeprecationWarning` no import dos models sob 2.1. A suíte roda com
  `SADeprecationWarning` como erro (`[tool.pytest.ini_options].filterwarnings`)
  e a matriz 2.1.4 declara o model com `warnings.simplefilter("error")`.
  **Query plans
  (v0.200.0):** `explain_queries(session)` / `repo.explain()` → typed
  `ExplainReport`/`QueryPlan`; `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` on
  PG, `EXPLAIN QUERY PLAN` on SQLite reported as `PLAN_ONLY` with `None`
  metrics; **writes are never re-analyzed**; plans fetched at driver level
  because `session.execute` applies the wrapped statement's result mapping.
  Recipes: `transactions.md`, `text-search.md`, `enum-columns.md`,
  `query-plans.md`. **Backup/restore:** `DatabaseBackup(url)` dumps and
  restores Postgres (custom + plain) and SQLite over one URL. **Database in a
  container (v0.258.0):** `docker_container=` runs `pg_dump`/`pg_restore`/
  `psql` **inside** that container, so the application image does not carry
  `postgresql-client` pinned to a compatible server version just for a
  nightly job. The dump crosses back over stdout and the restore streams in
  over stdin (nothing is `docker cp`-ed in, so no half-written temp file is
  left behind); `-h`/`-p` are dropped because the URL's host describes the
  route from *outside*; `PGPASSWORD` crosses by name (`-e PGPASSWORD`), never
  by value, so it stays off the container's command line; a non-zero exit
  removes the destination file so a truncated dump cannot pass for a good
  one. Measured across a real `postgres:16-alpine` under the `docker` mark
  (`make test-docker`), not asserted from argv. Recipe:
  `deploy-safety.md`.
- **Standardized exceptions** (`AppException` + subclasses) +
  `register_exception_handlers`. **Factories (v0.227.0):**
  `not_found_exception(code, subject=, field=, template=, ...)` and
  `conflict_exception(...)` build the per-domain 404/409 that every
  project hand-copies — the generated class accepts both
  `(identifier)` and `(message=...)`, which is what keeps a
  `BaseRepository` miss a 404 instead of a `TypeError`-driven 500.
  **OpenAPI error docs (v0.160.0):**
  `ErrorResponseSchema` (the `{detail, code, details}` envelope as a
  schema), `error_responses(*exc_classes)` (class-introspected
  `responses=`; groups by status, codes in an `examples` selector since
  OpenAPI allows one response object per status; `catalog=`/`locale=`/
  `descriptions=`), `@raises(...)` + `TempestAPIRouter` (drop-in
  `APIRouter` expanding the tag before route construction, so the model
  lands in `components.schemas`; explicit `responses=` wins per status) +
  `declared_raises`/`RaisesSpec`, `AppException.details_example`,
  `InheritedErrorCodeWarning` (subclass inheriting a **generic** SDK
  `code` — domain codes and `message_key` never warn), and
  `tempest openapi-errors [--check|--allow-unreachable|--path|--fix|--dry-run]`
  (static `ast` walk of router->controller->service->repository reading
  `raise` + `Raises:` sections; reports undocumented/unreachable, CI gate).
  **`--fix` (v0.166.0)** writes the missing declarations back: injects
  `responses=error_responses(...)` into the decorator + the needed imports, or
  appends to an existing `error_responses`/`@raises` call preserving order.
  AST-anchored edits, `ruff` normalized, requires a clean git tree (`--dry-run`
  is read-only and prints the diff). An ambiguous exception import is
  reported as `unresolved` instead of guessed. **Since #1097** `--fix` also
  removes an `unreachable` name (and its now-unused import) when the route's
  analysis is complete — every call resolved; a dynamic call keeps it as
  `kept (incomplete analysis: <call>)`, `--keep-unreachable` restores the
  add-only mode —, reports `undefined` (a declared name the file neither
  defines nor imports) and imports or removes it, re-checks every rewritten
  file before writing, and ends on a `Fixed:` / `Remaining:` / `Result:`
  summary with exit `1` while anything is left
  (`tests/cli/test_openapi_fix_complete.py`). Declaring
  `code` in the **class body** is now the documented pattern — the raise-site
  `code=` form is not introspectable.
- **Observability** — structured logging + per-level files +
  `/logs` endpoint, metrics (CPU/RAM/GPU/Disk), Prometheus
  `/metrics` endpoint + `PrometheusMiddleware`, request-id
  middleware with contextvar propagation (both pure ASGI since #948, as is
  `GracefulShutdownMiddleware.wrap`), typed `HTTPClient`
  (httpx wrapper with retry/backoff/circuit-breaker /
  `X-Request-ID` propagation; outbound name configurable via
  `request_id_header=` since v0.341.0), `async_retry` (v0.280.0 — applies a
  `RetryPolicy` to any coroutine, not just an HTTP call; `RetryPolicy`
  moved to `utils/retry.py`, old import path kept;
  **`retry_on_read_timeout` since v0.303.2** — `False` stops retrying a
  `ReadTimeout` while still retrying connect errors and `retry_statuses`;
  the Ollama/OpenAI-compat generators and `OllamaEmbedder` default to it,
  because a generation the server aborted is never finished by a retry; **`logger=` is typed
  `RetryLogger` since v0.281.0** — a `Protocol` with `warning`/`error`, so
  the `LogUtils` this SDK hands the service is accepted where
  `logging.Logger | None` rejected it, and `logger=logger.logger` is no
  longer the workaround). **Rotation is on by default
  (v0.258.0):** the per-level handlers are `RotatingFileHandler` with
  `configure_logging(max_bytes=10_000_000, backup_count=5)` — ~60 MB per
  level, hard cap; `max_bytes=0` restores the plain `FileHandler` for a host
  where `logrotate` owns retention. This is the writer side of the ceiling
  the `/logs` router already had (`DEFAULT_MAX_RECORDS_PER_FILE = 20_000`);
  `/logs` reads the exact filenames, so rotated files are outside the
  window. **`LogUtils` takes `%`-style positionals and `stacklevel`
  (v0.258.0)** — a service that already logs in `%`-style adopts the facade
  without rewriting call sites, interpolation stays lazy, and `stacklevel=2`
  by default points `funcName`/`lineno` at the caller instead of the facade.
  **`MetricsUtils.disk_async()` + `strict=` (v0.258.0)** —
  `disks_async([path])` logs and skips a bad path (right for a plural list,
  silent absence for a single one, which a dashboard cannot tell from a disk
  nobody asked about); `disk_async` propagates, and `strict=True` carries
  that to the plural variants.
  **Every level method takes `exc_info`, and a reserved field name is
  refused at the call (v0.281.0)** — `exc_info` was a parameter of `error`
  only, so on the other four levels it fell into `**fields`, became
  `extra=`, and `logging` raised `KeyError` inside `makeRecord` — *after*
  the level check, which made it dormant in a service running above that
  level and made it fire during the incident that raised the verbosity.
  `debug`/`info`/`warning`/`error`/`critical` now all accept
  `exc_info: bool | Literal["auto"]`, and any field shadowing a
  `LogRecord` attribute (`stack_info`, `msg`, `args`, `levelname`, `name`,
  `asctime`, and the rest) raises `TypeError` naming the key, regardless of
  level. The reserved set is read off a real `LogRecord`, not typed out:
  measured at 22 names on 3.11 and 23 on 3.12/3.13, the addition being
  `taskName`.
  **`LogUtils` configures the root logger (v0.280.0)** — `LogUtils(__name__)`
  in every module now shares one handler set instead of giving each module
  logger its own with `propagate=False`; the old shape opened `N` stdout and
  `N * 6` file handlers on the same six paths, with that many
  `RotatingFileHandler` instances racing to roll one file over. `scope="logger"`
  restores it for a deliberately isolated subsystem, and the first instance is
  the one that decides level and format. **`LogUtils.error_500()` +
  `exc_info="auto"` + `reinitialize_logging()` + `configure_root_once()`
  (v0.280.0)** — writing to the SDK's own `500.log` no longer means importing
  `HTTP_500_MARKER` from `core.logging`; `"auto"` attaches a traceback only
  when one is being handled; `reinitialize_logging()` undoes the logger
  disabling that Alembic's `fileConfig()` performs. **`DELETE /logs` +
  `resolve_log_files()` (v0.280.0)** — the router's third verb, behind the same
  `X-Token`, truncating in place because the handlers hold open descriptors;
  `all` covers `500.log` here and not on the read. **`LOG_MAX_BYTES` /
  `LOG_BACKUP_COUNT` + `logging_kwargs()` on `LogSettings` (v0.280.0)** — the
  rotation knobs `configure_logging` always accepted are now settable from the
  environment. **`make_logs_router(dependencies=...)` + `read_log_entries()` /
  `LogReadResult` + `clear_log_files()` (#426, v0.309.0)** — the logs go
  behind the service's own auth (a callable or a ready `Depends(...)`; with
  only `dependencies` no `X-Token` is read, with `token_secret` too both gates
  apply, an empty list still fails closed), and the read (per-file cap,
  `truncated` flag, filters, newest first) and the in-place truncate are public
  sync functions the router and the admin log page are now shells over.
  **`LogReadResult.skipped` (#1028)** — a line that is not JSON or does not
  validate as `LogEntrySchema` is left out and counted instead of failing the
  page with `500`; naive record timestamps read as UTC, undecodable bytes
  become `U+FFFD`, and the router logs one `WARNING` per request with the count.
- **Database error introspection** — `parse_integrity_error()` reads an
  `IntegrityError` back into the constraint that refused it
  (`IntegrityFailure` / `IntegrityViolationEnum`), so a service answers `409`
  naming the field instead of a generic conflict (v0.280.0). Covers Postgres
  and SQLite, the two dialects the SDK supports; every pattern was read off a
  real server, and `tests/db/test_integrity_live.py` (marked `docker`)
  reproduces them live. Reads `error.orig`, never `str(error)`, whose
  `[SQL: ...]` echo carries user data. **Structured diagnostics first
  (v0.302.0, #367):** on Postgres it reads the driver's `sqlstate`, `detail`,
  `constraint_name`, `table_name` and `column_name` through `orig` /
  `__cause__` (duck-typed, no `asyncpg` import), and falls back to the text —
  SQLAlchemy 2.1.1 dropped `DETAIL:` from `str(error.orig)` and every unique
  parsed to `columns=()`. A unique now names its table, and a translated
  sentence (`lc_messages`) is classified by `sqlstate`.
  `tests/db/test_integrity_sqlalchemy_matrix.py` (marked `docker`) reruns the
  live module under the declared floor and 2.1.1.
  **`redact_database_errors` (v0.299.0)** — the default `redact_exception`
  of the three 5xx handlers: a `DBAPIError` anywhere in the chain is logged
  as a `RedactedError` summary (kind, constraint, table, columns, driver
  type), because Postgres's `DETAIL` quotes the value the client sent and
  `hide_parameters=True` does not remove it. Frames kept; response and
  `on_server_error` untouched; `redact_exception=None` opts out. The same
  summary (`describe_database_error`) replaces `exc.orig` in the ten
  `BaseRepository` conflict warnings.
- **Error i18n** — the built-in `MessageCatalog` covers **every** exception
  code the SDK can raise, in `pt-BR` and `en-US` (v0.280.0: the thirteen
  `OAUTH_*` codes were missing and fell back to the exception's English
  `message`). `tests/test_i18n_coverage_guard.py` refuses the next omission.
- **HTTP layer** — `RequestIDMiddleware`, `RateLimitMiddleware`,
  `IdempotencyMiddleware` (memory + Redis stores),
  `ResponseCacheMiddleware` (v0.159.0 — ETag/conditional-GET always on +
  opt-in server-side cache via `ResponseCacheStore`/`Memory`/`Redis`; respects
  `no-store`/`private`/`Set-Cookie`, `vary=` key; both pure ASGI since #948,
  and the memory stores — with `MemoryDedupStore` — sweep expired keys every
  1000 operations and take `max_entries=` since #949),
  `BodySizeLimitMiddleware`, `AccessLogMiddleware` (v0.275.0 — one
  structured line per request, pure ASGI so the exception path stays
  intact; `redact` for secrets in the URL, prefix `exempt_paths` for SSE,
  `5xx` at `ERROR`; since v0.277.0 the `request_id` reaches the line in
  **either** registration order, read from the context variable when inner
  and from the response header when outer), `HoneypotBanMiddleware` (v0.275.0 — 39
  curated scanner signatures in `DEFAULT_HONEYPOT_PATTERNS` matched
  against path **and** query, `BanStore`/`MemoryBanStore`/`RedisBanStore`,
  fail-open by default, client IP via `trusted_ip_header`; since #979 path
  and query patterns are matched apart, via `matches_request(path, query)`,
  so a decoded `%3F` stays path; since #980 an unresolved `"unknown"` IP is
  refused but never banned),
  hardened static files, CORS,
  health + tool-spec routers (readiness runs its checks concurrently, each
  under `make_health_router(timeout=)`, and logs only the exception type —
  #447, v0.309.0). **Quotas (v0.216.0):** `RateLimitRule`
  (sliding window, or **token bucket** when `burst` is set),
  `StaticRateLimitPolicy`/`PlanRateLimitPolicy` (+ `plan_by_jwt_claim`/
  `plan_by_header`/`key_by_plan_principal`) and `MemoryQuotaStore`/
  `RedisQuotaStore` on `RateLimitMiddleware(policy=, quota_store=)`. The
  store decides **every** rule before writing any — a request barred by the
  daily ceiling must not burn a per-minute token, and only one Lua script
  makes that atomic across replicas. `PlanRateLimitPolicy` validates its
  mapping at construction (each defect surfaces as *unlimited* traffic) but
  an unknown plan *name* falls back to the default. Bucket key TTL is
  `capacity / rate`, not the window: window-derived, a 10/min bucket with
  `burst=1000` expired an hour before it filled and came back **full**.
  `RateLimit-*` headers describe the tightest rule; `RateLimit-Reset` is
  emitted only where it is known. `lupa` is a dev dep so `fakeredis` runs
  the real Lua. **Server clock (v0.302.0, #339):** both Redis stores
  (`RedisQuotaStore`, `RedisRateLimitStore`) read `TIME` inside the script
  instead of taking the replica's `time.time()` — measured on real Redis 4
  and 7, a client one hour ahead or behind got a free request past an
  exhausted limit; `redis.replicate_commands()` keeps Redis 4.0.14 working.
  `MemoryQuotaStore(clock=)` makes refill deterministic in tests.
  **Pure ASGI + bounded memory store (#948, #949):** `RateLimitMiddleware`,
  `CSRFMiddleware` and `SessionMiddleware` no longer inherit from
  `BaseHTTPMiddleware` (the route runs in the caller's task, the body is not
  relayed); `MemoryRateLimitStore` sweeps keys whose window emptied every
  1000 hits and takes `max_entries=` (evicts the least recently hit key).
- **Dependency headers on a route's own `Response` (#978)** —
  `DependencyHeadersMiddleware` (pure ASGI) appends, on
  `http.response.start`, the headers that `make_token_dependency`
  (`Cache-Control: no-store`), `make_rate_limit_dependency` (`RateLimit-*`)
  and `make_csrf_token_dependency` (`Set-Cookie`) wrote to FastAPI's
  injected `Response`, which FastAPI copies only when the route returns
  data. Covers `JSONResponse`, `StreamingResponse` and the `401` the token
  dependency raises; a pair already present is not repeated. Consumer
  dependencies opt in with `carry_dependency_headers(request, response)`.
- **Pagination** — offset + cursor.
- **Settings mixins** — every `*Settings` carries
  `title`/`description`/`examples` on every field.
- **System checks read the names the mixins declare (v0.272.0)** —
  `check_debug` / `check_database` resolve the debug flag as
  `SERVER_DEBUG` then `DEBUG`, so a service composing `ServerSettings`
  is actually covered; before, both asked for a bare `DEBUG` that no
  mixin defines, which made `check_debug` inert and inverted
  `check_database`. `check_secrets` gained `security.W004`, comparing
  each secret against `model_fields[name].default` — the SDK's own
  32-character `JWT_SECRET` placeholder cleared both the empty and the
  length branch, so the one value guaranteed to be wrong was the one the
  check approved.
- **Social login is inside `make_auth_router` (v0.273.0)** — issue #250.
  `AUTH_OAUTH_ENABLED=true` + `oauth_clients={"google": ...}` mounts
  `/auth/oauth/{provider}/login|callback` and
  `/auth/oauth/accounts[/unlink]`; measured, the full router goes from 25
  routes with no OAuth path to 29 with four. The callback issues through
  `issue_token_pair`, which is the point: the hand-rolled
  `encode({"sub": ...})` the old recipe taught carries
  `['exp', 'iat', 'sub']` and is accepted only by `token_type_allowed`'s
  legacy branch (`lax=True strict=False`), while the bundled token carries
  `['email', 'exp', 'iat', 'sub', 'typ']` and passes `strict=True` — so a
  service with no legacy tokens that correctly sets `strict=True` used to
  break every Google login, invisibly, because no SDK code ran on that path.
  Ships `OAuthSettings` (credentials + `google_kwargs`/`github_kwargs` +
  `oauth_redirect_uri`, which **derives** the callback URL instead of asking
  for it twice), `BaseUserOAuthAccountModel`/`make_user_oauth_account_model`
  (separate table, `UNIQUE (provider, subject)` and `UNIQUE (user_id,
  provider)` declared on the abstract base), `NameMixin`, `OAuthClient` as a
  public `Protocol`, and `login_with_oauth`/`list_oauth_accounts`/
  `unlink_oauth_account`. The three security rules that used to live only in
  the recipe's `!!! danger` blocks now have a test class each: the `state`
  compared with `hmac.compare_digest` against an `HttpOnly` cookie that binds
  the provider key, linking by email gated on
  `AUTH_OAUTH_LINK_BY_VERIFIED_EMAIL` **and** `email_verified is True`
  (`None` is not a yes — GitHub's `GET /user` never says), and the identity
  keyed on `(provider, subject)`. Account creation defaults to inheriting
  `AUTH_SIGNUP_ENABLED`, so the v0.272.0 kill-switch closes this door too.
- **Login social pede o segundo fator à conta com TOTP (0.314.0, #543)** —
  o callback e o `/auth/oauth/{provider}/token` chamam `authenticate_oauth`
  (resolve a conta, não emite nada) e ramificam em `is_mfa_enrolled` como o
  `/login`; o `/mfa/verify` carimba `second_factor_amr(mfa_token)` — o
  primeiro passo que o `mfa_token` registra mais `otp`, então
  `["ext", "otp"]` aqui. Testes: `tests/auth/test_oauth_mfa.py`; as rotas
  estão como `gated` em `tests/test_mfa_token_paths_guard.py`.
- **Link enviado por e-mail carimba `amr=["email"]` (0.314.0, #543)** — o
  `/activate` e o `/password-reset/confirm` emitem `AMR_EMAIL_LINK` em vez
  de `["pwd"]` (nenhum dos dois confere senha); com TOTP, o desafio verifica
  para `["email", "otp"]`. Fica fora de `MFA_AMR_METHODS`, então o gate de
  MFA continua recusando. Testes: `tests/auth/test_email_link_amr.py`.
- **Offline verification of OIDC realm tokens (v0.297.0)** — issue #288.
  `OIDCTokenVerifier(issuer, jwks_url, algorithms=("RS256",), ...)` plugs
  into `OIDCProvider(token_verifier=...)`, which then reads the audience and
  the identity from the verified claims with no `tokeninfo_url` /
  `userinfo_url` round-trip. The JWK Set is fetched through the injected
  async `HTTPClient` and cached (`lifespan` 300s, `min_refresh_interval`
  60s, concurrent misses share one fetch); `PyJWKClient` is not used because
  it refetches once per unknown `kid` (measured: five forged `kid`s, five
  fetches, PyJWT 2.13.0) and fetches with blocking `urlopen`. The error
  taxonomy is the deliverable, one test class per row: 502
  `OAUTH_PROVIDER_UNAVAILABLE` (new `OAuthProviderUnavailableException`)
  only when the key set cannot be read; 401 `OAUTH_TOKEN_REJECTED` for an
  unknown `kid`, a non-JWT, an `alg` outside the closed list (`none`
  included, refused before any fetch), a bad signature/`iss`/`exp` or a
  missing `exp`; 401 `OAUTH_TOKEN_AUDIENCE_MISMATCH` for another client's
  `aud`/`azp`. Measured against Keycloak 26.3.5: `"aud": "account"` +
  `"azp": "<client>"`, accepted. New extra `[oidc]` (PyJWT + `cryptography`).
- **RFC 7662 introspection on `OIDCProvider` (v0.297.0)** —
  `introspection_url=` sends `POST token=` with `client_secret_post`. The
  recipe used to point `tokeninfo_url` (a `GET ?access_token=`) at
  Keycloak's `/token/introspect`, which answers **405** to a `GET`
  (measured, Keycloak 26.3), so every token was refused. A 4xx from the
  endpoint answers 502 `OAUTH_ERROR`, not 401: the refused credential is
  the service's. `tokeninfo_url` + `introspection_url` together raise.
- **`generate_password` guarantees the policy by construction (v0.273.0)** —
  the OAuth callback creates accounts and `hashed_password` stays `NOT NULL`,
  so a password has to be minted. Drawing from a flat alphabet does not work:
  against `_enforce_password_policy` with complexity on and the default
  12-character floor, 200 000 samples each, `token_urlsafe(16)` was rejected
  53.01% of the time, `token_urlsafe(32)` 26.54% and `token_hex(32)` 100%.
  One character per required class, filled and shuffled with
  `secrets.SystemRandom`, is 0/2000 across every policy combination.
- **The front doors expose what the SDK already could do (v0.274.0)** —
  issues #252, #253, #254, #255, all found by one real migration onto
  v0.273.0 and all the same shape: the capability existed, the door
  everyone enters through did not offer it, so the consumer reimplemented
  the piece to reach it.
  **(#252)** `make_bearer_token_dependency` / `make_jwt_user_dependency` /
  `current_user_dependency` / `make_auth_router` now forward `strict` and
  `legacy_claims` to `token_type_allowed`. Measured with a legacy refresh
  token declaring `{"type": "refresh"}`: `HTTP 200` under the default,
  `401` with `strict=True` — so before this, every refresh token such a
  service ever issued authorized any route for its whole TTL, and the only
  way to fix it was to stop using the factories.
  **(#253)** `_issue_token` now spends the user's other unused tokens of the
  same purpose, so only the newest activation / reset / email-change link
  works (`AUTH_SINGLE_ACTIVE_TOKEN`, default `True`). It is what makes the
  victim's own correct reaction effective: measured,
  `AUTH_SINGLE_ACTIVE_TOKEN=False` leaves the attacker's link working
  **after** the victim reset the password themselves. Scoped to the same
  purpose and the same user; the row is marked `used_at`, not deleted.
  **(#254)** `require_active` / `require_admin` / `require_authenticated`
  take `exception=` and `unauthenticated=` (free functions and the
  `UserAuthService` mirrors), plus `make_flag_guard(attr, exception=...)`
  for the flags the SDK does not model (and `make_value_guard(column,
  allowed, exception=...)` for value columns, #567). The generic `code="FORBIDDEN"` was
  what made them unadoptable by the service that followed the SDK's own
  advice and declared `USER_IS_NOT_ADMIN`.
  **(#255)** Ten typed OAuth refusals, each with its own `code`. The pair
  that mattered: `OAUTH_EMAIL_TAKEN` has a next step for the person,
  `OAUTH_EMAIL_UNVERIFIED` has none by design — and both arrived as the same
  `409 CONFLICT`. Every class subclasses what that site already raised, so
  `except ConflictException` keeps working.
- **SSE** — `EventStream` (bounded queue + `overflow` backpressure —
  `drop_oldest`/`drop_newest`/`block`, `dropped_events` counter,
  `max_queue=0` to disable), `ServerSentEvent`, `sse_response`
  (`on_disconnect=` cleanup), `EventStream.response`, and `SSEBroker`
  (per-channel fan-out; `SSEBroker.response(channel)` bundles
  register + response + unregister-on-disconnect; in-memory
  single-process, or multi-worker via an injected Redis pub/sub bridge
  — same call site). Authenticated stream for the browser `EventSource`:
  `UserAuthService.sse_router(broker)` / `make_sse_router` mount
  `POST <prefix>/ticket` + `GET <prefix>/stream?ticket=` — a 60 s
  `typ="stream"` JWT carrying the channel, refused by every bearer guard;
  header and login cookie also open the stream, `?access_token=` only behind
  `allow_access_token_query=True`; no DB session held while streaming.
- **Throttle** — `AttemptThrottle` (any `ThrottleBackend`, e.g.
  `redis.asyncio.Redis`) and, since v0.306.0, the bundled
  `InMemoryThrottleBackend` (process-local, `clock=` injectable for
  tests; multi-worker deployments still need Redis).
- **Base CRUD layers** — `BaseService[Repo, Resp, UpdateT]` and
  `BaseController[Service, Resp, UpdateT]` with
  `get_by_id`/`get_or_none`/`list`/`paginate`/`count`/`exists`/`update`/
  `delete`; `update` is partial-aware (PUT/PATCH) and `UpdateT` is an
  optional 3rd generic (defaults to `BaseSchema`, PEP 696).
- **Base enums** — `BaseStrEnum` / `BaseIntEnum` with
  `values`/`keys`/`choices`/`to_dict`/`from_value`/`has_value`/`has_key`.
- **Validated field types** — `tempest_fastapi_sdk.utils` Annotated
  Pydantic types: `PositiveIntField`/`NonNegativeIntField`/`CentsField`/
  `PortField`/`PositiveFloatField`/`NonNegativeFloatField`/`PercentField`/
  `RatioField`/`LatitudeField`/`LongitudeField`/`PriceField`/
  `NonEmptyStrField`/`SlugField`/`HexColorField`.
- **Runtime typing** — `strict_types` / `typed` / `require_annotations`
  decorators (over `pydantic.validate_call`); ruff `ANN` enabled in the
  SDK and `tempest new` templates (ANN401 off — `Any` is valid); a
  `[tool.tempest] typing_strictness` knob (`lenient`/`standard`/`strict`,
  `--strictness` override) layered onto `tempest lint`/`fix`/`type`/`check`.
  **`[tool.pydantic-mypy] init_typed = true` (v0.241.0)** in the SDK's own
  `pyproject.toml` and in the `tempest new` template: the plugin alone types
  every model constructor argument `Any`, so no schema construction was
  checked at all. Guard: `tests/test_pydantic_mypy_guard.py`. A service
  scaffolded before v0.241.0 needs the block pasted in by hand — mypy reads
  plugin config only from the config file, so `tempest check` cannot layer it
  the way it layers `--strict`.
  **Nested `Any` in public returns (#843, v0.390.0)** — guard with a
  reasoned ratchet of 195 cases: `tests/test_public_nested_any_return_guard.py`.
  No shipped annotation changed. Narrowing a shipped annotation breaks a
  consumer in 0.x (a `TypedDict` is not assignable to `dict[str, Any]`,
  `Awaitable` is refused by `create_task`, `JsonValue` refuses arithmetic
  on a read value), so pagination, metrics `to_dict()`, room snapshot, push summary, retry labels, dependency
  factories, `subscribe`/`task_method` and the free-JSON helpers keep
  their annotation until 1.0 (52 entries under `_BREAKS_CONSUMER`); the
  guard runs the old consumer code through `mypy --strict`.
- **Vision** (`[vision]` extra) — `tempest_fastapi_sdk.vision` wrapping
  `ort-vision-sdk`: lazy `Detector`/`Classifier`/`Segmenter` + prediction
  schemas + `to_detection_schemas`/`to_classification_schema`/
  `to_segmentation_schemas` mappers.
- **Filas e tarefas no `tempest-workers` (v1.14.0, #1236)** — `queue` e o núcleo
  de `tasks` são reexport do pacote (`tempest-workers>=0.3.0`, dependência
  base). Cinco classes são subclasse fina, só para `lifespan_dependency`. Ficam
  no SDK: `tasks/jobs.py`, `tasks/dead_letter.py`, `alerts/dead_letter.py` (o
  padrão de redação registra os erros do FastAPI e do SQLAlchemy) e as settings.
  Vieram junto `auto_connect`/`reset()` (#1210) e `OwnerSlotLimiter` (#1218).
  Desde a versão seguinte, `JobStore(slots=...)` + `JobSlotMixin` (coluna
  `slot_token`, opcional) reservam a vaga no `enqueue(owner=...)`, renovam e a
  devolvem no fim do job; dono sem vaga recebe `JobOwnerLimitException` (429).
  A 1.14.0 mudou comportamento numa minor:
  `docs/migration/1-14.md`. Guard: `tests/test_workers_reexport_guard.py`.
- **Lote da v1.15.0** — `exact_overrides` no `BodySizeLimitMiddleware` (#1284);
  `StorageSettings.storage_public_bucket_url()` / `build_stored_path_layout()`
  (#1294); `LAY005` no `lint-layers`, com `IMP002`/`TST004` comparando origem
  (#1295, #1296); traceback do 500 redigido como o log (#1290). Do
  `tempest-common` 0.10.0: `count(amount=)`, `find_kind`,
  `find_missing(skip_unmatched=)`, `ambiguous_phone=`, `?ticket=`/`?key=`
  escondidos no log e exemplo de paginação dentro do teto (#1285–#1287, #1291,
  #1293).
  `faces` vira reexport do `tempest-faces` (#1241). WhatsApp em grupo, no status
  e com prévia de link, pelo `tempest-integrations` 0.4.0 (#816). `null` num
  `enum` do OpenAPI deixa o campo anulável no código gerado.
- **Modelops (v0.173.0)** — `tempest_fastapi_sdk.modelops`, two extras
  (`[modelops]` psutil+nvidia-ml-py, `[modelops-onnx]` onnx+onnxruntime); the
  module imports with neither. **Bench:** `benchmark` (any callable) + `benchmark_onnx`/
  `benchmark_torch`/`benchmark_models` — warm-up + N reps, median/IQR first,
  p95/p99, throughput, RSS peak/delta, GPU memory; symbolic dims resolved via
  `dynamic_dims=`/`input_shapes=` or raise (never guessed). **Energy:**
  `PowerSampler` protocol + `NvmlPowerSampler` (prefers the NVML total-energy
  counter, falls back to integrating power), `NvidiaSmiPowerSampler`,
  `RaplEnergySampler` (CPU package via powercap, package domains only,
  wraparound handled), `NullPowerSampler`; `resolve_power_sampler`/
  `resolve_cpu_energy_sampler`; every reading carries an `EnergySourceEnum` and a
  CPU run resolves no GPU sampler. **Ranking:** `composite_scores`
  (`DEFAULT_COST_WEIGHTS`, weights renormalized over measured dims twice),
  `pareto_points` (unmeasured axis skipped, cost-only frontier without
  `quality`), `rank` → `BenchmarkReport`. **Export:** `export_torch_to_onnx`,
  `export_onnx_to_ort` (file or dir, FIXED/RUNTIME, `target_platform`, type
  reduction, `.required_operators.config`), `optimize_onnx_graph`.
  **Quantization:** `quantize_onnx_dynamic`/`quantize_onnx_static` plus the
  transformers-export path `optimize_hf_onnx` (`model_type=` override,
  `file_name=` for multi-graph exports) / `quantize_hf_onnx` (arm64/avx2/
  avx512/avx512_vnni; `reduce_range` refused where the ISA cannot saturate),
  and `quantize_hf_bnb`. **No `optimum` dependency** — it capped
  `transformers<4.58` while only wrapping `onnxruntime`, so the tables it
  carried (`_OPTIMIZATION_SPECS`, `_ISA_QUANTIZATION_SPECS`,
  `_ORT_FUSION_MODEL_TYPES`) are ported constants pinned by tests, and
  producing the export is a documented `uvx optimum-cli` step. See the
  "Dependency policy" section in the global `CLAUDE.md`. **Static:**
  `analyze_onnx`/`analyze_ort`/`analyze_torch`/`analyze_model`. CLI
  `tempest model analyze|bench|optimize|quantize|export-ort|hardware`.
  **sklearn to the edge (v0.188.0, `[modelops-sklearn]` = skl2onnx):**
  `export_sklearn_to_onnx` (float32 + ZipMap off), `verify_sklearn_onnx`,
  `edge_bundle` (returns the *smallest* artifact — optimize/`.ort` grow tiny
  graphs), `uses_ml_domain` (int8 quantization does not apply to
  `ai.onnx.ml`). `hummingbird-ml` rejected: caps `onnx<=1.16.1`. **Binary-tree defect relocated (v0.201.0):** it was recorded as a `skl2onnx` conversion bug; holding `skl2onnx` 1.20.0 / `sklearn` 1.9.0 / `onnx` 1.22.0 fixed and moving only the runtime showed it is **`onnxruntime`** — error 1.0 vs `predict_proba` on 1.27.0, 9.5e-08 on 1.28.0. Floor moved to `onnxruntime>=1.28`; `BINARY_TREE_FIXED_IN_ONNXRUNTIME` still gates the export warning for a force-assembled environment.
  **Pinned pickle digest (0.309.0, #440):** `expected_sha256` on
  `load_sklearn_artifact` / `edge_pipeline_from_pickle`, checked before
  `joblib.load` through the same handle that is unpickled;
  `ArtifactDigestMismatchError(ValueError)`; hex any case, `sha256:` optional.
  **Serving (v0.189.0):** `OnnxPredictor` (resolves input/output names,
  `DEFAULT_INTRA_OP_THREADS = 1` for constrained devices, reports the
  providers *actually* in use, `reload` builds the new session before
  dropping the old so a bad rollout degrades to the previous version),
  `make_prediction_router`, `RegistryModelSource` (fleet update over the
  existing `ArtifactRegistry`, one cached file per version).
  **Serving hardening (v0.300.0):** inference and reload off the event
  loop (`asyncio.to_thread`; 0.992 s stall → <1 ms with a 1 s stub),
  `max_rows` (`DEFAULT_MAX_PREDICT_ROWS = 10_000`, 422 beyond),
  `dependencies` / `admin_dependencies` guards, `/model` reports the file
  name unless `expose_model_path=True`; `reload` warms **before** the swap
  and refuses a model that fails warm-up; `predict` reads session + info as
  one snapshot; `RegistryModelSource.sync` serialised by a lock, `.part`
  download + rename, optional `sha256` row check (`checksum_field`).
  Monitor label buckets capped (`MAX_TRACKED_LABELS = 64` + baseline
  classes + `OTHER_LABEL`) and keyed by value (`0.0` ≡ `0`); `[modelops]`
  now declares `numpy`.
  **Monitoring (v0.190.0):** `PredictionMonitor` + `baseline_from_samples`
  + `population_stability_index` — latency/volume, input drift (PSI vs a
  training-time baseline of bin edges only) and prediction distribution;
  constant memory (counters, never rows), per-window, `insufficient_data`
  below `MIN_ROWS_FOR_DRIFT`; PSI thresholds documented as a **convention,
  not a statistical test**. `PredictionMetrics` publishes it to Prometheus;
  `make_prediction_router(monitor=, metrics=)` mounts `GET /monitor`.
  **Edge package (v0.191.0):** `edge_pipeline` (export → verify → drift
  baseline → `manifest.json` + gzip, in one shippable directory),
  `load_edge_package` (predictor + monitor wired, SHA-256 checked),
  `read_manifest`; `EdgeManifest` is a **cross-language contract** with a
  pinned `schema_version` — `tempest-react-sdk/tabular` reads the same file
  in the browser. Measured and documented: graph optimisation is a no-op on
  `ai.onnx.ml`, `.ort` more than doubles the file, int8 does not apply, gzip
  reaches 10-13%; and `DEFAULT_INTRA_OP_THREADS = 1` was **re-justified** —
  the old "coordination costs more than parallelism" claim was not
  measurable; the real reason is oversubscription across concurrent
  requests. Recipe: `docs/recipes/modelops.md`.
- **GenAI self-hosted** (`[genai]` extra: transformers+torch+accelerate;
  `[genai-quant]` = bitsandbytes) — `tempest_fastapi_sdk.genai`, delivered
  in slices. **Shipped (v0.96):** hardware capacity check — `probe_hardware`
  → `HardwareInfo` (CPU/RAM/CUDA-VRAM/MPS/disk, degrades without
  psutil/torch; since v0.303.2 RAM falls back to
  `/proc/meminfo` on Linux without psutil; since #398 (v0.304.0) both
  sources are clamped on Linux to the process's cgroup memory limit (v2
  `memory.max` / v1 `memory.limit_in_bytes`, over the ancestry; available
  = `limit - (usage - (file - shmem))`, measured against real OOM kills)
  and flagged `ram_cgroup_limited=True`, and an unread RAM/disk is flagged
  `ram_measured`/`disk_measured=False` instead of passing as `0` free, so
  `CapacityReport.memory_measured=False` answers "not measured", not
  "add memory"), `can_run`/`recommend` → `CapacityReport` (fits? device,
  estimate vs available, suggestion to quantize/offload; since v0.303.1 an unquantized load is sized at the precision
  `TextGenerator(dtype="auto")` loads — `float32` on CPU, not `bfloat16`,
  measured RSS in `docs/recipes/genai.md#em-cpu`), `estimate_model_bytes`/
  `bytes_per_param`/`fetch_num_params` (Hub metadata, no weight download),
  `ModelDtypeEnum`. Capacity fns import WITHOUT the extra. **Shipped (v0.98) —
  `TextGenerator`**: local causal LM (`generate`/`chat`/`stream` async via
  to_thread), auto device/dtype, int8/int4 quant (BitsAndBytesConfig), lazy
  `load` + `unload`/`unload_if_idle` (+ `idle_unload_seconds`),
  `resolve_device`/`auto_dtype_name`; torch/transformers lazy. **Shipped
  (v0.99) — embeddings + scale:** `Embedder` (local text→vectors, mean
  pooling, batched, optional `EmbeddingCache`/`InMemoryEmbeddingCache`),
  `BatchScheduler` (coalesce concurrent calls into one batch — pure
  asyncio, no extra; items already queued are taken without a timer since
  v0.252.0, so a busy loop no longer splits a full batch), `ModelRegistry` (LRU model sharing with unload).
  Classes-only (no bundled router). Submodule import like
  queue/tasks/vision. **Refinements (v0.100):** `WebSearch.retrieve`
  (one-shot search→extract→context), `ContentExtractor.extract_many`
  (bounded concurrent), generic `chunk_text` (any string), `Embedder(
  normalize=True)` + `cosine_similarity` (semantic search). **Corpus RAG
  (v0.101):** `VectorStore` Protocol + `InMemoryVectorStore` +
  `PgVectorStore` (pgvector, reuses the service Postgres) + `Retriever`
  (`index`/`search`/`retrieve` tying `Embedder` → store → `build_context`);
  `Chunk.score`. **Chroma + chat memory (v0.108, `[genai-chroma]` =
  chromadb):** `ChromaVectorStore` (ephemeral / persistent / injected client)
  and `ChatMemory` — recency-aware per-user long-term memory over a Chroma
  collection, `index()` embeds + upserts and evicts the oldest past a soft
  per-user quota, `search()` returns scored `MemoryHit`s over any
  `SupportsEmbed`. Uses `PersistentClient` (embedded, no HTTP server), so the
  `chromadb` server advisory PYSEC-2026-311 is not reachable through the SDK.
  **Chunk identity + re-index (v0.300.0):** every SDK store and
  `HybridRetriever` key a chunk by `(source, index, text)` and `add`/`index`
  **replace** the batch's sources (`source#index` collided because
  `chunk_text` restarts at 0); `PgVectorStore` validates the table
  identifier, indexes `source` and inserts in one `executemany`;
  **approximate index (v0.300.0, #319):** `PgVectorStore.ensure_schema(
  ann_index="hnsw" | "ivfflat", m=, ef_construction=, lists=)` builds
  `<table>_embedding_idx` with `vector_cosine_ops` (HNSW refused below
  pgvector 0.5.0; an existing index with other params is refused, never
  rebuilt) and `search(ef_search=, probes=)` sets them transaction-local
  via `set_config`;
  `ChatMemory(candidate_multiplier=4)` over-fetches before the recency
  re-rank and evicts by UTC instant (`created_at_ts`).
  **Chat memory on Postgres (#684):** `PgChatMemory(embedder, db, dim=)` —
  same surface and ranking as `ChatMemory` over a pgvector table
  (`message_id` PK, `user_id`/`chat_id`/`role`/`content`/`created_at
  timestamptz`/`embedding vector(dim)`), no `[genai-chroma]` and no `pgvector`
  package (`[postgres]` + `CREATE EXTENSION vector`); search always filters
  `user_id` before `<=>`; deletes take `session=` to join the caller's
  transaction; `ensure_schema(ann_index=)` needs pgvector >= 0.8.0 and search
  turns on iterative scans so the per-user filter does not empty HNSW recall.
  **Audio (v0.102, `[genai-audio]` = faster-whisper + coqui-tts + the Coqui
  runtime — torch, torchaudio, torchcodec, declared since v0.252.0 because
  coqui-tts hides them behind its own extras; `transformers<5` from v0.252.0
  to v0.341.0, dropped in v0.342.0 with coqui-tts>=0.28.0 (+ `six`, which it
  imports undeclared); XTTS v2 is
  licence-gated and needs `COQUI_TOS_AGREED=1` on a server):** `tempest_fastapi_sdk.genai.audio` — `SpeechToText`
  (faster-whisper transcribe → `Transcription`) + `TextToSpeech` (Coqui TTS
  synthesize → WAV bytes, XTTS voice cloning via `speaker_wav`), lazy +
  to_thread + semaphore, auto device/compute. **Language presets (v0.103):**
  `LanguageEnum` enum (PT_BR/EN_US) + `preset_for`/`TextToSpeech.for_language`
  — resolves Whisper code + default TTS model per language;
  `transcribe`/`synthesize` accept the enum, a raw code, or None. **XTTS
  naturalness (Unreleased):** `XTTSSampling` (temperature/top_p/top_k/
  penalties/speed, `None` = Coqui default) on both XTTS paths;
  `drop_final_period` (XTTS read the final "." aloud 5/24 → 0/24);
  `synthesize` of XTTS shares the streaming path (`split_for_xtts` +
  `inference` per part, `pause_ms` between parts, `XTTS_WHOLE_PAUSE_MS`
  400 by default) instead of Coqui's `tts_to_file`; `silence_pcm`. **Shipped (v0.97) — RAG context**
  (`tempest_fastapi_sdk.genai.rag`, `[genai-rag]` extra = httpx +
  trafilatura + pymupdf): `WebSearchBackend` Protocol + `SearxngBackend`
  (SearXNG JSON API, leviathan pattern) + `WebSearch`; `ContentExtractor`
  (trafilatura, failures never raise); `PdfReader` (PyMuPDF detailed
  extraction → `Document`/`Chunk`, `read`/`chunks` with overlap);
  `build_context(question, sources)` → prompt block mixing web +
  PDF. All import lazily.
- **GenAI self-hosted roadmap (v0.139–0.154).** Shipped on top of the
  above: seed/stop honored on the transformers path (v0.139); retry/
  backoff/circuit-breaker on Ollama + SearXNG via `HTTPClient` (+ its
  `stream()`/`transport=`) (v0.140); **tool calling** on `TextGenerator`
  (`chat_with_tools`, chat-template `tools=`) closing the pipeline gap
  (v0.141); **structured output** `generate_structured` + `parse_structured`
  (Ollama `format=`, transformers `lm-format-enforcer` via
  `[genai-structured]`) (v0.142) + **`chat_structured(messages, schema)`** on `OllamaGenerator`
  (v0.225.0), which keeps the instruction in a `system` turn separate from
  the document in `user` — measured to matter for schema adherence — and
  posts `format` at the top level of `/api/chat`, where the daemon reads
  it (a schema passed as a keyword to `chat()` lands in `options` and is
  ignored silently, so an explicit `format=` now raises);
  **backend parity (v0.242.0):** the same `chat_structured(messages, schema)`
  on `TextGenerator`, plus the runtime-checkable `StructuredTextBackend`
  protocol both satisfy, so a document-reading service swaps daemon for
  local weights without touching the call site; local generation takes a
  `stop_event` (a transformers stopping criterion, asked every token)
  because cancelling the coroutine that awaits a thread stops nothing —
  measured both ways, and `run_cancellable(stop_event=...)` sets it;
  **`VisionTextGenerator`** local VLM
  (`[genai-vlm]`) (v0.143); RAG **`Reranker`** cross-encoder (v0.144) +
  **`HybridRetriever`** BM25+dense RRF (`reciprocal_rank_fusion`, `rank-bm25`
  in `[genai-rag]`) + `SupportsRetrieve` (v0.145/0.154); **`OnnxEmbedder`**
  torch-free embeddings (`[genai-onnx]`) (v0.146); prompt→completion
  **generation cache** (`InMemory`/`RedisGenerationCache`, deterministic-only)
  (v0.147); **token/context** (`count_tokens`/`truncate_messages`) (v0.148);
  **`make_vision_router`** (v0.149); **`GenAIMetrics`** Prometheus (v0.150);
  content **moderation** (`RuleModerator`/`ClassifierModerator`) (v0.151) —
  the classifier scores multi-label models with a sigmoid and classifies the
  whole text in overlapping 64-token windows, max per label (v0.300.0);
  and integration — `AIChatPipeline` moderation + context truncation (v0.152);
  trust boundary (v0.300.0) — `stream()` moderates the reply
  (`stream_moderation="incremental"|"buffered"`), `history` is moderated and
  limited to `user`/`assistant` in the router, the memory owner comes from
  `make_ai_chat_router(current_user_id=...)` (required with `memory=`), the
  `RuleModerator` normalizes (NFKC, `Cf` stripped, casefold) and matches
  punctuation-edged terms, and `ContentExtractor` refuses private/non-http
  destinations on every redirect hop with a body cap
  (`allow_private_networks=` opt-out), connecting to the validated IP with
  `Host` + TLS SNI kept on the hostname, so DNS rebinding is closed (#315);
  metrics+cache on `TextGenerator`/`Embedder` (v0.153); **OTel spans**
  (`genai_span`) — ambient tracing on `generate`/`chat`/`embed`/RAG reusing the
  `setup_tracing` `TracerProvider` (GenAI semconv; no-op without `[otel]`)
  (v0.156). The OpenAI-compatible
  client was **deliberately skipped** (self-hosted-only). Test tiers
  (unit/`@model`/`@gpu`) + plans live under `planning/genai/`. **Fix:** `httpx`
  + `email-validator` are base deps so a minimal/`[genai]` install imports
  (v0.151.1). **Hardening (v0.300.0):** in-memory generation/embedding
  caches are LRU (`max_entries=1024`); generation cache key scoped by
  operation + `revision`/`quantization`; `OllamaError` for `{"error": ...}`
  bodies and stream lines; `OllamaGenerator.chat` gets cache + metrics;
  `GenAIMetrics` `status` label; `OpenAICompatGenerator` drops HF-only
  fields (`forward_params=` opts in) and refuses reserved keywords;
  `BatchScheduler` resolves every future on every path; per-tokenizer
  lm-format-enforcer index cache; `truncate_messages` keeps tool calls with
  their results; `HTTPClient.stream` no longer replays after the first line.
- **Provedores hospedados (0.314.0, #539, extra `[genai-hosted]`)** —
  `AnthropicGenerator` (Messages API) e `OpenAICompatGenerator` (OpenAI,
  DeepSeek) nos mesmos protocolos do `OllamaGenerator`: `generate`/`chat`/
  `stream`, `chat_with_tools` (o `Agent` roda sobre qualquer um), e
  `chat_structured`; `OpenAICompatEmbedder` para o `Retriever`.
  `HostedGenAISettings` (`ANTHROPIC_*`, `OPENAI_*`, `DEEPSEEK_*` +
  `*_kwargs()`), erros tipados `HostedAPIError` /
  `HostedAuthenticationError` / `HostedRateLimitError` /
  `HostedServerError` (subclasses de `httpx.HTTPStatusError`). Sobre
  `httpx`, sem `anthropic`/`openai` (ambos exigem `httpx2`). Embedding
  Anthropic/DeepSeek fica fora: nenhum dos dois documenta endpoint. O
  "OpenAI-compatible client deliberately skipped" acima foi revertido por
  esta entrega. Receita: `docs/recipes/genai-hosted.md`.
- **Transcrição remota (0.353.0, extra `[genai-hosted]`)** —
  `OpenAICompatSpeech` em `genai/openai_compat_speech.py`: `transcribe`
  (`bytes | str | Path`, `language`, `with_segments`) contra
  `POST {base_url}/audio/transcriptions` com `verbose_json`, cumpre o
  `SpeechTranscriber` e troca o `SpeechToText` sem mudar a chamada. `413` →
  `FileTooLargeException`, `400`/`422` → `ValidationException`, resto pela
  família `HostedAPIError`. `HostedGenAISettings.OPENAI_STT_MODEL` +
  `openai_speech_kwargs()`. Síntese (`/audio/speech`) fica fora: pede um
  segundo modelo na mesma instância. Na mesma versão,
  `HostedGenAISettings.google_kwargs()` virou `gemini_kwargs()` (colidia com
  o `OAuthSettings.google_kwargs(prefix=...)`), com o guard
  `test_settings_mixin_clash_guard`.
- **Vocabulário na transcrição (#758)** — `prompt` e `temperature` no
  `SpeechTranscriber`, no `OpenAICompatSpeech` (campos do form) e no
  `SpeechToText` (`initial_prompt`/`temperature` do faster-whisper, mais
  `hotwords`); `OllamaSpeech` recusa os dois; `/transcribe` do
  `make_genai_router` aceita `prompt` no form. Limite medido no
  faster-whisper 1.2.1: últimos 223 tokens do prompt. Receita: "Dar
  vocabulário ao Whisper" em `docs/recipes/genai.md`.
- **Palavras na transcrição (0.385.0)** — `TranscriptionWord` e
  `Transcription.words`; `with_words=True` no `OpenAICompatSpeech`
  (`timestamp_granularities[]` repetido: `word` + `segment`) e no
  `SpeechToText` (`word_timestamps=True` do faster-whisper). `probability`
  `None` quando o servidor não manda; `word` sem espaço em volta nos dois.
  `OllamaSpeech` e o protocolo `SpeechTranscriber` não ganharam o
  parâmetro. Receita: "Palavras com tempo e confiança" em
  `docs/recipes/genai-hosted/speech.md`.
- **Resultado estruturado completo e provedor pelo id do modelo
  (v0.332.0 (2026-10-27), extra `[genai-hosted]`)** — `complete_structured` nos dois
  geradores hospedados devolve `StructuredCompletion` (saída, texto,
  `TokenUsage`, `stop_reason` normalizado e o original, erro de validação)
  sem levantar por recusa, `max_tokens` ou JSON inválido; `effort`,
  `cache_system`, `max_tokens` por chamada. `image_part` + tradução de
  `image_url` para o bloco `image` da Messages API. `TokenUsage` ganha
  `cache_write_tokens`. `hosted_generator` / `resolve_provider`
  (`MODEL_PREFIXES`) montam Anthropic, OpenAI, Gemini (endpoint compatível
  com OpenAI, `GOOGLE_EFFORT_VALUES`) ou DeepSeek pelo id;
  `HostedGenAISettings` ganha `GOOGLE_*`, `google_kwargs()` e
  `hosted_kwargs(model)`. Receita: seção "Resultado completo" de
  `docs/recipes/genai-hosted.md`.
- **Um provedor hospedado escolhido no `.env` (v0.344.0, extra
  `[genai-hosted]`)** — `HostedGenAISettings` ganha `GENAI_PROVIDER`,
  `GENAI_API_KEY` e `GENAI_BASE_URL`. Com `GENAI_PROVIDER` preenchido,
  `hosted_kwargs` manda todo modelo para esse provedor (chave e URL genéricas,
  com volta para as do provedor), recusa modelo cujo prefixo é de outro
  provedor e `provider=` que discorda; vazio, nada muda.
  `genai_effective_api_key()` e o guard de produção (provedor sem chave
  efetiva derruba o boot). Receita: seção "Um provedor escolhido no `.env`"
  de `docs/recipes/genai-hosted.md`.
- **PDF agnóstico de provedor (v0.345.0, extra `[genai-hosted]`, #701)** —
  `document_part(data, media_type="application/pdf", *, filename=None)` monta
  a parte `file` do Chat Completions; o `AnthropicGenerator` a traduz para o
  bloco `document` base64 (`to_anthropic_document`, `filename` → `title`), o
  formato OpenAI a repassa, e Google/DeepSeek levantam `ValueError` antes de
  qualquer request (`OpenAICompatGenerator(accepts_documents=False)`, que
  `hosted_generator` e `google_kwargs()`/`deepseek_kwargs()` passam).
  `supports_documents(provider)` / `DOCUMENT_PROVIDERS` para checar no boot.
  Formato fixado por `httpx.MockTransport`, não por chamada a provedor real.
  Teste: `tests/genai/test_document_part.py`. Receita: seção "PDF" de
  `docs/recipes/genai-hosted.md`.
- **Reconhecimento facial (v0.223.0, extra `[faces]`; desde a v1.15.0 é
  reexport do `tempest-faces`, #1241)** —
  `tempest_fastapi_sdk.faces`: `FaceRecognizer` (`detect` sem biometria /
  `recognize` / `embed_face` que recusa entrada ruim), `compare_faces`,
  `FaceDetector` (SCRFD decodificado à mão + NMS), `align_face` +
  `similarity_transform` (Umeyama; `ARCFACE_TEMPLATE` portado e pinado),
  packs `buffalo_s` 16 MB (padrão, medido) e `buffalo_l` 191 MB.
  **Sem opencv, sem torch, sem biblioteca de sistema.** Folga medida: mesma
  pessoa 0,877–0,962 contra máx 0,180 entre diferentes — limiar 0,45 no meio de
  ~0,7, ao contrário da diarização, onde é apertado. `insightface` **medido e
  rejeitado**: 558 MB em 24 pacotes e `opencv-python` ligando contra 5 libs GL.
  Corrigido: recorte apertado 112×112 dava 0 faces (moldura de 20% → 1), e face
  abaixo de 40 px volta com `embedding` vazio em vez de vetor da ampliação.
  Vetor de rosto é **dado biométrico sensível** — a camada de cadastro
  persistente fica para entrega separada. Receita: `docs/recipes/faces.md`.

> A pilha de voz foi construída em quatro incrementos numerados 0.219.0-0.222.0,
> mas **nenhum deles foi ao PyPI**: a corrida de contagem por requisição nasceu
> na primeira, então publicá-los em ordem entregaria o defeito quatro vezes
> antes da correção. Tudo saiu na **v0.223.0**, junto com o reconhecimento
> facial. Os números intermediários não são instaláveis.

- **Contagem automática de falantes (v0.223.0)** — `num_speakers="auto"` é o
  padrão do `SpeakerDiarizer`: `estimate_speaker_count` lê a contagem do maior
  salto espectral na matriz de afinidade dos turnos, e uma segunda passada
  re-agrupa para ela. **12/12 exato** num banco de 12 gravações com verdade por
  construção, contra 8/10 do melhor limiar fixo. `affinity_report` expõe
  autovalores, saltos e margem. **Veto de monólogo** (`SOLO_COHESION_P10`): a
  busca espectral sempre acha divisão, e um ditado real de 6 turnos voltava
  como 2 falantes — percentil 10 da similaridade foi 0,490–0,667 para 1 voz e
  −0,080–0,166 para várias, e o corte fica no meio. É escala do modelo
  embarcado, não constante universal. Descartei um banco anterior por ser
  circular (a verdade vinha do próprio diarizador).
- **Contagem de falantes é argumento por chamada (v0.223.0)** —
  `SpeakerDiarizer.diarize(audio, num_speakers=...)`. Antes o transcriber
  escrevia no diarizador compartilhado antes de usá-lo, e duas requisições
  simultâneas liam a última escrita: quem pediu 2 falantes recebia 5, sem erro.
  Reproduzido (`[5, 5]` onde o esperado era `[2, 5]`) e fixado em
  `tests/genai/audio/test_concurrency.py`. O `unload()` que a mesma linha
  chamava saiu — derrubava ~46 MB debaixo de quem estava em voo — e o par
  `set_config`/`process` do engine ficou sob lock, porque a contagem vive na
  config dele.
- **Superfície de voz (v0.223.0)** — `make_voice_router` (`POST
  /voice/transcribe` + `POST`/`GET`/`DELETE` `/voice/profiles`; listar e apagar
  são direito da pessoa, e a listagem **não** devolve o embedding) e
  `tempest voice models|diarize|transcribe` (`diarize` não carrega Whisper).
  `profiles=` sem `current_user_id=` levanta na montagem — id vindo do corpo
  deixaria qualquer um gravar biometria em conta alheia. Upload limitado
  (25 MiB) **durante** a leitura, não depois.
- **Identificação de voz (v0.223.0)** — `VoiceEmbedder`,
  `VoiceProfileService` (cadastrar/identificar/apagar), `BaseVoiceProfileModel`
  + `make_voice_profile_model`, e `ConversationTranscriber.transcribe(
  identify_with=, session=, user_ids=)` que nomeia a conversa inteira numa
  chamada. Identifica **uma vez por cluster**, no turno mais longo dele.
  Medido com voz real: cadastrando de um turno e identificando **outro** turno
  da mesma pessoa, 0,687 e 0,734; falante não cadastrado volta `None`.
  **Impressão vocal é dado biométrico** (LGPD Art. 5º, II): `consent_reference`
  é obrigatório e em branco levanta `ConsentRequired`, o consentimento fica na
  mesma linha do vetor, o áudio **nunca** é gravado, e `forget_user()` é método
  — não exemplo — porque apagar é direito incondicional (Art. 18, VI). Perfil
  de outro modelo nunca é comparado (`model_name` por linha, `stale_profiles()`
  acha quem recadastrar); cadastro abaixo de 3 s é recusado.
- **Diarização (v0.223.0, `[genai-diarization]` = sherpa-onnx)** —
  `tempest_fastapi_sdk.genai.audio`: `SpeakerDiarizer` (quem falou quando),
  `ConversationTranscriber` (junta com o `SpeechToText` existente por
  sobreposição de tempo), `DiarizedTranscription`/`SpeakerTurn` com
  `transcript()` e `by_speaker()`, `ensure_models()` (46 MB, fora do wheel,
  honra `TEMPEST_VOICE_MODEL_DIR`; SHA-256 dos dois modelos fixado e
  timeout de socket de 60 s no download desde a v0.300.0). **sherpa-onnx e não pyannote**: 1
  dependência contra 21 (torch/lightning/matplotlib/otel/SDK pago) e modelos
  abertos contra pipeline gated no HuggingFace; RTF 0,125 em CPU. Transcreve a
  gravação **uma vez** e atribui depois — trecho que atravessa troca de falante
  cai em quem tem a maior parte, e fala fora de todo turno volta com
  `speaker = -1` em vez de sumir. Limiar padrão **0,9** (não o 0,5 do
  sherpa-onnx) por varredura em 3 gravações onde nenhum valor acerta as três;
  passar `num_speakers` é a diferença entre certo e errado. Índices de falante
  renumerados densos — o agrupamento devolvia `0,1,2,4,7,8,9`.
  `sherpa-onnx-core` é declarado explicitamente: o sdist não declara a
  dependência que os wheels declaram, e o uv lockava do sdist, deixando o
  extra quebrado no primeiro uso.
- **GenAI weight lifecycle (v0.176.0)** — `tempest_fastapi_sdk.genai.hub`,
  extra `[genai-hub]` (`huggingface-hub` alone; contained in `[genai]`, and
  the module imports with neither). `ModelRef` carries the weight identity
  (id/revision/cache/token/`local_files_only`/`trust_remote_code`) and emits
  **only non-default** kwargs, so an unpinned call stays byte-identical and the
  same dict works with narrower loaders. `resolve_revision` (branch → commit
  sha, `None` when unreachable — never raises), `model_disk_bytes` (Hub
  metadata, no download), `download_model` (`allow`/`ignore` globs →
  `ModelSnapshot`; refuses with `OSError` when free space < estimate x1.1),
  `list_cached_models`/`cache_size_bytes`/`remove_cached_model` (by sha or ref
  name, `dry_run`, `0` for absent = no-op). The disk check counts only the
  files the globs select (via `huggingface_hub.utils.filter_repo_objects`)
  minus those already cached for the revision (v0.300.0);
  `model_disk_bytes` takes the same `allow_patterns`/`ignore_patterns`. All 5 transformers loaders
  (`TextGenerator`/`Embedder`/`VisionTextGenerator`/`ClassifierModerator`/
  `Reranker`) take `revision=`/`local_files_only=`/`trust_remote_code=`;
  `SpeechToText` maps onto faster-whisper's `download_root`/`use_auth_token`
  and has no `trust_remote_code` (CTranslate2 runs no repo Python);
  `OnnxEmbedder` pins its tokenizer only (`tokenizer_revision=`/`hf_token=`).
  CLI `tempest model pull|cache-list|cache-rm`. Recipe:
  `docs/recipes/model-weights.md`.
- **Image generation (v0.177.0)** — `tempest_fastapi_sdk.genai.image`, extra
  `[genai-image]` (`diffusers`+`pillow`; module imports without it). Closes
  the last missing generative modality. `ImageGenerator` mirrors
  `TextGenerator` (device/dtype resolution, lazy load, `unload_if_idle`, the
  Hub pinning keywords): `generate(prompt, config=)` → `list[GeneratedImage]`
  carrying the **seed** (drawn when unset, so every result is reproducible),
  `edit(prompt, image, strength=)` via `AutoPipelineForImage2Image.from_pipe`
  (reuses the loaded UNet/VAE/text encoders — no second copy of a ~7 GB
  pipeline), `.pipeline` escape hatch for scheduler/LoRA.
  `ImageGenerationConfig` renames to the diffusers spellings
  (`steps`→`num_inference_steps`, `num_images`→`num_images_per_prompt`) and
  forwards only what is set — turbo wants 4 steps/guidance 0.0, full SDXL
  wants 30/7.5. `max_concurrent=1` by default (one diffusion call saturates
  the GPU; two double peak VRAM). `make_genai_router(image_generator=)` →
  `POST /image` returning the encoded bytes + `X-Image-Seed`. **Dependency
  note:** `diffusers` declares `httpx<1.0.0` + `huggingface-hub<2.0` —
  inert today and confined to the optional extra, accepted because
  schedulers/pipelines/VAE are real engineering, not a preset table.
  **v0.178.0** added `pipeline_kwargs=` (extra `from_pretrained` keywords,
  applied last so they beat the computed ones) after real-model validation
  showed the load itself takes decisions `.pipeline` cannot express —
  `safety_checker=None` (SD 1.x/2.x bundle an extra CLIP), `variant="fp16"`,
  `use_safetensors=True`. Recipe: `docs/recipes/image-generation.md`.
- **Runtime model inventory (v0.179.0)** — `tempest_fastapi_sdk.genai.inventory`
  (pure Python, no extra). `describe_model(handle, key=)` → `LoadedModel`
  reading **attributes only** (never triggers a load; unknown fields are
  `None`, never guessed; a handle exposing only `is_loaded` still appears);
  `LoadedModel.idle_past_threshold` is `False` whenever any input is unknown.
  `runtime_report(models, probe=)` → `ModelRuntimeReport` sorted **loaded
  first, longest-idle first** next to `probe_hardware()`. `ModelRegistry`
  gained `.inventory()` / `.items()` / `.unload_idle()` — the last frees
  weights but **keeps the entry** (it reloads on next use), unlike
  `evict()`. `GET /models` via `make_genai_router(models=)`.
  `ClassifierModerator` / `SpeechToText` / `OnnxEmbedder` gained the uniform
  `seconds_idle` / `unload_if_idle` / `unload` they lacked. **Fix:** the
  router's guard tested truthiness, so an empty `ModelRegistry` (`__len__`
  == 0 — the startup state) read as "nothing injected"; it now tests
  `is None`. **v0.180.0** wired the inventory into the two surfaces someone
  already watches: `GenAIMetrics.observe_inventory(report)` publishes
  `genai_models_loaded{kind,device}` / `genai_models_known` /
  `genai_gpu_vram_free_bytes{index}` (labelled series **cleared per call** —
  a gauge is a snapshot, so an unloaded model must stop being reported), and
  `make_model_cards(models, include_vram=)` (`genai/admin.py`) returns
  `AdminSite(dashboard_cards=)` entries reading the handles at **render**
  time. Also closed the `docs/reference.md` hole: the top-level `genai`
  surface + `genai.rag` + `genai.audio` now render (269 symbols), where
  before only the three new submodules did.
- **Shared model lifecycle (v0.300.0)** — private
  `utils/_lifecycle.py::ModelLifecycle` (under `utils` so `faces` does not
  import `genai`) behind `TextGenerator`, `Embedder`,
  `ImageGenerator`, `VisionTextGenerator`, `Reranker`,
  `ClassifierModerator`, `OnnxEmbedder`, `SpeechToText`, `TextToSpeech`,
  `SpeakerDiarizer`, `VoiceEmbedder` and `faces.FaceRecognizer`: one build per cold start however many threads race
  (load lock, `is_loaded` checked inside it), and an in-flight counter —
  `seconds_idle` reads `0.0` during a call, `unload_if_idle` refuses, an
  explicit `unload()` (and so `ModelRegistry` eviction) is deferred until
  the last call leaves. Each class keeps its own public
  `load`/`unload`/`unload_if_idle` so the API reference still renders them.
  `TextGenerator.stream` runs load + decode on a worker thread and stops
  decoding on `aclose()`; `ImageGenerator.generate/edit` load and decode the
  input off the loop; `probe_hardware` reads GPU memory through NVML when
  `pynvml` is installed (no CUDA context); `OnnxEmbedder` gained
  `pooling="mean"|"cls"`, named-output selection, the tokenizer's own pad
  id and `idle_unload_seconds`; `TextToSpeech` and `VoiceEmbedder` gained
  `idle_unload_seconds`, and `TextToSpeech` no longer leaks its temp `.wav`
  on failure. `ModelRegistry` eviction marks the loader evicted, so a handle
  kept past it re-registers through the registry (evicting the LRU) and waits
  for the evicted model's in-flight calls before building — `max_models`
  holds for kept handles too (#320); the one allowance is a call nested
  inside another model's call, which does not wait.
- **Per-call sampling seed (v0.300.0)** — `TextGenerator` (and now
  `VisionTextGenerator`, which used to drop `config.seed` and choke on a
  per-call `seed=`) seeds plain multinomial sampling through a private
  `_SeededSampler` logits processor holding its own `torch.Generator`,
  instead of `transformers.set_seed`: concurrent seeded calls match the
  serial run and the process RNG is left alone. The warper chain is a port
  of `_get_logits_processor`, resolved through the model's
  `_prepare_generation_config`, pinned end to end against the installed
  transformers by `tests/genai/test_text_seed.py`. **Not covered:** beam
  sampling, assisted/prompt-lookup decoding and DoLa keep the process-wide
  `set_seed`. `VisionTextGenerator` applies every `GenerationConfig` field
  and per-call keyword the way `TextGenerator` does — `stop` through the
  shared `_apply_stop_strings`, plus `stop_event` (#332) — pinned by
  `tests/genai/test_vision_text_config.py`, which walks
  `GenerationConfig.model_fields`.
- **Agents (v0.181.0)** — `tempest_fastapi_sdk.agents`, submodule import, **no
  extra**. Goal in, traced run out — the split from `AIChatPipeline` (which
  answers a chat *turn*). `Agent.run/stream` → `AgentRun` (output + `steps` +
  `artifacts` + `stop_reason`); `AgentBudget` bounds steps/wall-clock/tool
  calls and `StopReasonEnum` names which fired (`succeeded` is `COMPLETED` only —
  a truncated run still carries text; a model reply with no text and no tool
  call is `EMPTY_RESPONSE`, not `COMPLETED`, since v0.303.2). **Three deliberate properties:** a
  raising tool becomes an observation fed back to the model, never a crashed
  run; every ceiling is enforced *and reported* (`max_seconds` defaults to 120
  because steps alone do not bound a hung call); binary results never enter
  the prompt (`ToolResult` = text for the model + `AgentArtifact` bytes for
  the caller). Handlers take **two** positionals `(arguments, context)` — the
  `AgentContext` holds artifacts **by name**, which is what chains multimodal
  work (draw `bike.png`, then have the VLM describe `bike.png`, no disk, no
  base64); `require_artifact` lists what exists so the model can self-correct.
  Builtin tools over the local models: `generate_image_tool`,
  `describe_image_tool`, `transcribe_audio_tool`, `speak_tool`,
  `retrieve_tool`, `web_search_tool`, `save_artifact_tool`, `text_tool`;
  `AgentTool.from_tool` adapts a pipeline `Tool`. Persistence **opt-in**:
  none → `InMemoryAgentRunSink` (bounded — runs carry artifacts) →
  `BaseAgentRunModel`/`make_agent_run_model`/`DbAgentRunSink` (keeps the trace
  and artifact *names*, not bytes). `make_agent_router` (`POST /run`,
  `/run/stream` SSE + `done`, `GET /runs`, artifact download with a real media
  type). Run state lives in a local `_RunState`, never on `self` — two
  concurrent runs on one agent must not mix. Recipe:
  `docs/recipes/agents.md`.
- **Multi-agent + loops (v0.182.0)** — delegation with **no team object**: an
  agent already picks tools by name, so `agent_tool(agent)` /
  `team_tools({agent: description})` make a specialist *a tool*. Three guards
  a plain tool does not need: the **clock is inherited**
  (`AgentContext.deadline` is absolute; each run takes the **earlier** of its
  own budget and the inherited one, so a child never outlives the request its
  parent holds open), **depth is bounded** (`max_depth`, default 3, turns
  A->B->A into a readable refusal), and the **child's work returns**
  (artifacts namespaced `<agent>/<name>`; a truncated child comes back as
  `[stopped: …] …` instead of passing partial work as complete). New
  `StepKindEnum.AGENT` + `AgentStep.children`/`.agent`/`.total_steps` — a
  delegation can cost as much as a whole run and must not read as a function
  call. **Loops:** `run_until(agent, goal, until=)` repeats until a predicate
  *you* wrote accepts (real Python — parse it, import it, call it — a far
  harder gate than asking the model); `refine(worker, critic, goal)` is
  generate-critique-revise, critic approves with the exact token `APPROVED`
  and never rewrites. `LoopResult`/`LoopIteration` keep every round;
  `accepted=False` means nothing passed. **Fixed here:** the effective
  deadline was written to the run state but not back to the `AgentContext`,
  so delegation handed the child `None` and it ran to its own budget.
- **Tool calls written in the text (#866, v0.374.0)** — `Agent` and the
  `AIChatPipeline` tool loop run a call the model wrote as JSON in `content`
  when `tool_calls` is empty, **on by default**
  (`parse_text_tool_calls=False` turns it off). The whole reply (trimmed, one
  optional markdown fence) must be one `{"name", "arguments"}` object, a list,
  or several separated by whitespace, every `name` a registered tool — all or
  nothing. Parser in `agents/_tool_calls.py` (with `parse_arguments`, moved
  out of `Agent`). Tool step gets `AgentStep.from_text=True`; the assistant
  echo carries the call in `tool_calls` with empty `content` (echoing the
  JSON as `content` measured 12/34 on `qwen2.5-coder:14b`, the model repeated
  the call). Measured 2026-11-27, 34 tasks, t0: `qwen2.5-coder:14b` 7/34 ->
  29/34; `gpt-oss:20b` 32/34 -> 32/34. Recipe: `docs/recipes/agents.md`.
- **MCP, both directions (v0.355.0, extra `[fastmcp]` = `tempest-agents[mcp]`
  since #1243, which declares `fastmcp>=4.1.0`,
  out of `[all]`)** — `tempest_fastapi_sdk.mcp`, submodule import, imports
  without the extra. **Serve:** the consumer builds the `FastMCP` and
  decorates it (FastMCP derives tool/resource/prompt schemas from type
  hints — the SDK does not wrap that); `mount_mcp(app, server,
  principal=current_user, dependencies=...)` mounts the streamable-HTTP
  transport behind an **ordinary FastAPI route**, so the SDK's own auth
  dependencies refuse an unauthenticated client with the API's `401` before
  the MCP server sees the request (no `principal`/`dependencies` →
  `ValueError` unless `allow_unauthenticated=True`; a `principal` that
  resolves `None` — a `soft=True` dependency — is answered `401` under the
  same rule); the server must be built with `mask_error_details=True` —
  `_unmasked_servers` walks `server.providers` (unwrapping `_inner` to each
  `FastMCPProvider.server`) and a non-masking server or mounted child is a
  `ValueError` (a default `FastMCP` sends `Error calling tool 'x': <text>`,
  and a masking parent does not mask an unmasking child — fastmcp 4.1.8
  only logs a warning); `stateless=True` by default; with `stateless=False`
  `mcp/_sessions.py` `SessionBindings` binds each issued `Mcp-Session-Id`
  to `principal_key(principal)` (`sub` claim, or type + `id`) and answers
  another principal — or an anonymous one — with the transport's own
  `404 Session not found` body, byte for byte; released on `DELETE`/`404`,
  idle bindings (30 min, nothing in flight) pruned on the next open, per
  process;
  `app.router.lifespan_context` is wrapped (app lifespan outside, transport
  inside); `mcp_principal(kind)` reads the resolved caller inside a tool.
  `add_agent_tools` exposes `AgentTool`s with their own `parameters` and the
  agent failure contract (`AgentToolError` text through, anything else
  `tool failed: <Type>`, per-call `timeout` 120 s, artifacts as MCP
  image/audio/embedded-blob content). `add_fastapi_routes` exposes picked
  routes (`operations=`/`tags=`, required; unknown ids/tags raise) through
  FastMCP's `OpenAPIProvider` over an in-process ASGI client, **forwarding
  the MCP caller's `Authorization`/`Cookie`** (`forward_headers=`) so the
  route's own dependencies authenticate the caller; forwarded headers are
  stripped from the tool schema and a model-supplied value is overwritten or
  removed; the route call carries the MCP request's `Host` and client
  address, and runs with `raise_app_exceptions=False`, so an unhandled route
  exception ends as the app's `500`, never as the exception;
  `app.openapi_schema` cache restored. Every call is checked in
  `mcp/_routes.py` before it reaches the app, over `iter_route_contexts` (an
  included router is one entry of `app.routes`): the operation must be
  selected (`404`) and each path value must reach the route as the tool sent
  it (`400`), so neither a slash nor the app's own `root_path` can steer or
  split the call. `{key:path}` accepts slashes: fastmcp's provider-wide
  `allow_path_slashes` (4.2.10 on) is passed only when a selected route
  declares `:path`, and the other parameters are then checked by the SDK
  with fastmcp's own rule (#1262). **Consume:**
  `MCPToolset.stdio/.http` (or a configured `fastmcp.Client`) →
  `await toolset.tools()` → `AgentTool`s (`prefix=`, `include=`); timeout
  (30 s, shortened by the run's `deadline`; an exhausted run refuses
  without calling, since a zero timeout means none to the client), JSON-RPC
  errors and error results → `AgentToolError`; binary content → artifacts.
  `connect`/`disconnect` (idempotent) = `LifecycleResource`; stdio passes
  `keep_alive=False` because FastMCP's default leaves the subprocess running
  after the client exits (measured). Tests: `tests/mcp/` — uvicorn on a
  loopback port and a stdio subprocess, both against the SDK's own server.
  Recipe: `docs/recipes/mcp.md`.
- **Agents audit (v0.300.0)** — ceilings now hold *during* a call, not
  just between turns: every model call runs under `asyncio.timeout` of the
  time left and every tool call under that plus a grace that shrinks per
  delegation depth (so a child always stops before its parent cuts it), and
  `max_steps`/`max_tool_calls`/deadline are checked before **each** call of
  a many-call turn. `arguments` as a JSON string (OpenAI wire format) is
  parsed; invalid JSON is a tool error. `role: tool` messages carry
  `tool_call_id` + `name` when the call had an id. `ToolResult.final` ends
  the run — `final_answer` uses it, so structured runs stop on the call and
  their JSON `output` is what the moderator checks; `data` only on a
  COMPLETED run. `run_structured` copies the agent (skills survive). Skill
  loading and the structured answer live per context
  (`AgentContext.opened_skills`/`.answer`), not in the shared `state`.
  Unexpected tool exceptions: model reads full text, trace keeps only the
  type (`expose_tool_errors=True` to opt out). A raising moderator fails
  closed (`BLOCKED`). Router: stable `AgentRun.run_id` in URLs (not list
  index), `{name:path}` for `<agent>/<file>` artifacts, `owner=` dependency
  tagging runs (`AgentRun.owner`/`AgentContext.owner`) and scoping `/runs` +
  artifact download. `refine` approves only on the exact token from a worker
  run that completed; `run_until` keeps an earlier inherited deadline;
  `schema_of` keeps `$defs` for self-referential models; Redis fact keys no
  longer merge `None`/`""`/`"_"`; builtins never overwrite an artifact.
- **Per-request agent + full transcript in tests (#407)** —
  `make_agent_router` takes an `Agent` **or** a FastAPI dependency returning
  one (`AgentDependency`); `/run` and `/run/stream` resolve it per request,
  history/artifact endpoints never call it, an `owner=` dependency shared
  with the factory resolves once. Chosen over `Agent.run(system_prompt=...)`,
  which would touch `run`/`stream`/`run_structured` and the skills/structured
  prompt composition to save ~3.3 µs of construction.
  `ScriptedBackend.messages_seen` keeps each call's full conversation as a
  deep copy.
- **Raw tool errors stay off the model (#406)** — a non-`AgentToolError`
  exception reaches the model as `tool failed: <Type>` (it used to read the
  full text, and `raise_for_status()` put `?apikey=` in the conversation). The
  trace and log are unchanged. `expose_tool_errors=True` (same knob) hands the
  text to model **and** trace through `_mask_secrets` (query params named
  `*key*`/`*token*`/`*secret*`/`*password*`, `Authorization`, URL password) —
  a backstop, pinned by a test that a secret in another shape passes.
- **Media type independente da imagem (0.303.0)** —
  `guess_media_type` + `XLSX_MEDIA_TYPE`/`DOCX_MEDIA_TYPE`/`PPTX_MEDIA_TYPE`
  (`utils`, topo; xlsx também em `spreadsheet`). Tabela própria antes do
  `mimetypes`, cuja tabela embutida não tem Office/OpenDocument/ogg: na
  `python:3.13-slim` (sem `/etc/mime.types`) o download de `.xlsx` saía
  `application/octet-stream`. Usado por `DownloadUtils` e
  `AsyncMinIOClient.download_response`.
- **Profile `prod` no compose gerado (0.303.0, #384)** — serviço `api`
  atrás de `profiles: ["prod"]` no `docker-compose.yaml` do `tempest new` /
  `tempest generate --docker`: `build: .`, `env_file: .env`,
  `environment:` reescrevendo os hosts `localhost` do `.env` para os nomes
  de serviço (SMTP fica com o `.env`), `depends_on` healthy por extra,
  healthcheck em `/health/readiness` via `urllib`. Infra publicada só em
  `127.0.0.1`; `asyncpg` vira dependência do projeto gerado. Migrations:
  sem serviço `migrate` — a API migra no lifespan (ver abaixo). Receita:
  "Profile `prod`" em `cli.md`; teste live em
  `tests/cli/test_docker_compose_live.py`.
- **Scaffold migrado e enxuto (0.313.0, #519 #521 #522)** — o
  `tempest new` escreve `alembic.ini` (caminhos em `%(here)s`) + `alembic/`
  com uma revision `baseline` autogerada, e o lifespan gerado chama
  `sync_schema_async` antes do `db.connect()` (`DATABASE_MIGRATE_ON_STARTUP`
  desliga). `admin`/`auth` são opt-in (`IMPLIED_EXTRAS`: `admin` traz
  `auth`); sem eles não há `UserModel`, painel nem JWT. `[tasks-redis]` gera
  a camada `tasks`, Redis no compose e `TASKIQ_BROKER_URL=redis://` no
  `Settings`. Templates com blocos `@@if <extra>@@`. Testes:
  `tests/cli/test_new_required_extras.py`.
- **Scaffold com fábricas de controller (0.315.0)** — o `tempest new`
  gera `src/api/dependencies/controllers.py` (`get_service_info_controller`,
  recebida pelo router do `GET /api/` por `Depends`), `get_settings()` com
  `@lru_cache` em `src/core/settings.py` (sobrescrevível por
  `dependency_overrides`) e `get_mailer` / `get_storage` só com
  `[email]` / `[minio]`. Testes: `tests/cli/test_scaffold_dependencies.py`.
- **Scaffold no padrão de serviço (0.349.0, #718)** — o `tempest new`
  gera `core/exceptions/` por status (`bad_request`, `unauthorized`,
  `forbidden`, `not_found`, `conflict`; `code`/`message`/`field` no corpo,
  sem `__init__`), `core/constants/messages/{errors,successes}.py`,
  `core/enums/` e `core/types/` como pacote, `db/configs/connection.py`
  (`make_db_manager`, `hide_parameters=True`) e `migrations.py`
  (`run_migrations`, chamado pelo lifespan), `api/docs/` com `EndpointDoc`
  (só no template), `layers_strict = true`, e a suíte em
  `tests/{unit,integration}/<área>/` com `tests/unit/architecture`
  (`lint_layers`, `analyze_paths`, `assert_schema_metadata`) e o contrato
  de exceções. Página "Padrão de serviço" (`docs/service-standard.md`) com
  o gate de cada item. Testes: `tests/cli/test_scaffold_service_standard.py`.
- **Dependency de sessão com fábrica (0.303.0, #381)** —
  `make_session_dependency(session_auth=...)` aceita `SessionAuthFactory`
  (`(request) -> SessionAuth`), resolvido por request; overloads tipam
  `required=True` como `Session`. Mesmo molde do `session_dependency_for`
  do banco. Receita: "`SessionAuth` montado depois do import" em
  `sessions.md`.
- **Defaults de geração no gerador (0.303.0)** — `config=` em
  `TextGenerator`/`OllamaGenerator`, `num_ctx=`/`options=` no
  `OllamaGenerator`, aplicados em toda chamada e na chave do cache. Existe
  porque o `Agent` não passa opção ao modelo: no Ollama 0.30.11 a janela
  default cortou o prompt de um agente para 2 051 tokens sem erro (resposta
  errada, `completed`); `num_ctx=32768` leu os 11 551. Receita: seção "O
  modelo roda com os defaults do gerador" em `agents.md`.
- **Cancelar para o modelo local (0.303.0)** — `TextGenerator` e
  `VisionTextGenerator` rodam toda chamada sob um `threading.Event` (o do
  caller ou um privado) e o acionam quando a corotina é cancelada, então
  timeout do `AgentBudget`, `asyncio.timeout` e `run_cancellable` param a
  decodificação em até um token. Antes, o budget do agente cortava a espera
  e a thread seguia até `max_new_tokens`: Qwen2.5-0.5B em CPU, 300 tokens
  forçados, budget de 1 s — 9,3 a 10,8 s decodificando depois do `timeout`
  (em medições diferentes), agora 0,01 a 0,02 s. `chat_with_tools` ganha `stop_event=`.
- **Concorrência do gerador local em CPU (0.303.0)** —
  `TextGenerator(max_concurrent=N)` e `VisionTextGenerator(max_concurrent=N)`
  rodam a decodificação num pool de N threads próprias (fila FIFO; default
  `None` = sem limite). Pool, não semáforo, porque o OpenMP do torch mantém
  um time por thread chamadora: serial, 4,5 s por chamada numa thread só e
  6,4 s depois de alternar entre quatro. Qwen2.5-0.5B em CPU, quatro chamadas
  simultâneas: `max_concurrent=1` dá 26,9 tokens/s (sem limite: 22,4) e
  latência mediana de 11,91 s (22,73 s). Sem knob de threads
  (`torch.set_num_threads` é global). Receita: "Vários pedidos ao mesmo
  tempo em CPU" em `genai.md`; nota em `agents.md`.
- **Leitura de `.xlsx` (v0.304.0, `[spreadsheet]`)** —
  `read_xlsx` / `read_xlsx_as` / `read_xlsx_sheets` em
  `tempest_fastapi_sdk.spreadsheet` (`spreadsheet/reader.py`): bytes, caminho
  ou arquivo binário (upload), uma aba por nome/posição ou todas, célula
  **tipada** como o `openpyxl` (`read_only`, `data_only`) entrega. Mesmo
  helper de linha do CSV (`_number_rows` / `_validate_rows`): cabeçalho na
  linha 1, linha em branco pulada sem mexer na numeração, `omit_blank`.
  Erros `422`: `InvalidSpreadsheetError` (não é `.xlsx`),
  `SheetNotFoundError` (lista as abas), `SpreadsheetRowError` (linha + aba;
  `GoogleSheetRowError` virou subclasse). Google:
  `download_google_sheet_xlsx` (pasta inteira, **descarta o `gid`** — com
  ele o export devolve uma aba só, medido) e `read_google_sheet_xlsx`
  (todas as abas pelo nome; confere o extra antes do download). Medido em
  2026-10-04: export `.xlsx` responde `307` + media type do xlsx, ID
  inexistente `404` HTML; o Google grava o resultado de toda fórmula (as
  975 de 1 429 que chegam `None` são resultado `""`); número vem `int` ou
  `float` na mesma coluna, data vem `datetime`, porcentagem vem razão.
- **Limites do leitor de `.xlsx` (v0.304.0, #404)** — `max_uncompressed_bytes`
  (100 MiB, soma do diretório central do ZIP), `max_compression_ratio` (100,
  por parte de ≥1 MiB) e `max_rows` (100 000 por aba, conferido em streaming)
  em `read_xlsx` / `read_xlsx_as` / `read_xlsx_sheets` / `read_google_sheet_xlsx`;
  `max_bytes` (32 MiB, corpo em streaming) em `download_google_sheet_xlsx` /
  `read_google_sheet_xlsx`. Passou do limite: `SpreadsheetTooLargeError`
  (`SPREADSHEET_TOO_LARGE`, `413`, subclasse de `FileTooLargeException`), nunca
  truncamento; `None` desliga. Defaults são constantes públicas
  `DEFAULT_XLSX_*` / `DEFAULT_GOOGLE_SHEET_MAX_DOWNLOAD_BYTES` com a conta na
  docstring. Medido: zip bomb de 1,7 MB (505 MB de XML) ia a 2 278 MB de RSS e
  151 s; agora recusa em 0,1 s. O `zipfile` para no `file_size` declarado e
  confere o CRC (CPython 3.11 a 3.14), então diretório central mentindo vira
  `InvalidSpreadsheetError`; XML truncado (`SyntaxError` do parser) deixou de
  escapar como `500`.
- **Leitura de planilha sem bloquear o event loop (0.309.0, #432)** —
  `read_xlsx_async` / `read_xlsx_as_async` / `read_xlsx_sheets_async` em
  `tempest_fastapi_sdk.spreadsheet`: o leitor síncrono numa thread
  (`asyncio.to_thread`) atrás de um semáforo
  (`DEFAULT_MAX_CONCURRENT_XLSX_READS` = 4 **por event loop**, criado no
  primeiro uso do loop; `semaphore=` troca por um do chamador). Os caminhos
  async do `spreadsheet/google.py` deixaram de parsear no loop: o parse do
  CSV e a validação do `read_google_sheet_as` vão por `to_thread`, o
  `read_google_sheet_xlsx` chama `read_xlsx_sheets_async`. Receita usa a
  variante async no endpoint de importação. Medido (99 999 linhas, 4 MB):
  leitura síncrona numa corrotina segurou o loop 5,4 s (ticker de 10 ms: 1 de
  ~540); a async deixou 473 ticks. Quatro leituras simultâneas: 25,0 s contra
  21,6 s em série — o semáforo limita memória e pool de threads, não acelera.
  Guard: `tests/test_spreadsheet_event_loop_guard.py`.
- **Limites do leitor CSV do Google (v0.304.0, #413)** — `max_bytes`
  (`DEFAULT_GOOGLE_CSV_MAX_DOWNLOAD_BYTES`, 10 MiB, pelo mesmo streaming do
  `.xlsx`) e `max_rows` (`DEFAULT_XLSX_MAX_ROWS`, 100 000, contado durante o
  parse) em `read_google_sheet` / `read_google_sheet_as`; mesmo
  `SpreadsheetTooLargeError` (`413`, `details["sheet"]` `None`), `None`
  desliga, zero/negativo é `ValueError` antes da requisição. O parse lê dos
  bytes baixados (`TextIOWrapper` sobre `BytesIO`), sem cópia decodificada
  inteira e sem decodificar o que vem depois da linha recusada. Medido no
  CPython 3.11: ~11 bytes de memória por byte de CSV numa aba de 8 colunas
  (100 000 linhas = 9,2 MB cabem; o limite de linhas dispara antes), ~31,5
  no pior caso (células de dois caracteres; 10,3 MB → 309 MB). A planilha
  pública de 16 abas (maior aba 18 577 bytes, 2 580 linhas no total) passa
  com os defaults.
- **Leitura de Google Sheets (0.303.0, sem extra)** —
  `read_google_sheet` / `read_google_sheet_as` / `google_sheet_export_url` em
  `tempest_fastapi_sdk.spreadsheet`. Lê uma aba de planilha compartilhada
  como *qualquer pessoa com o link* pelo `/export?format=csv`, só com `httpx`
  + `csv`. Parseia o `#gid=` (fragmento, nunca vai ao servidor), segue o
  `307` para `*.googleusercontent.com` mesmo em cliente injetado sem
  `follow_redirects`, e recusa o que não é `text/csv` com
  `GoogleSheetAccessError` (`502`) — medido: ID inexistente `404` HTML,
  `gid` inválido `400` HTML; planilha privada **não medida**.
  `read_google_sheet_as` valida cada linha num modelo Pydantic e o
  `GoogleSheetRowError` (`422`) traz o número da linha da planilha
  (cabeçalho = 1). Célula vazia = campo ausente (`omit_blank=True`). O
  `.xlsx` exportado é lido pela entrada abaixo.
- **Planilhas (v0.229.0, `[spreadsheet]` extra = openpyxl)** —
  `tempest_fastapi_sdk.spreadsheet`. `SheetWriter` segura o cursor de linha
  (`title_block`/`header_row`/`group_row`/`write_row`/`total_row`/
  `blank_rows`, todos devolvendo a próxima linha livre; `apply_widths`,
  `freeze_below`); `Column` declara título, largura, máscara e alinhamento
  **uma vez**, então o formato não diverge entre a primeira linha e a
  milésima. As máscaras `BR_*` embutem o código de idioma `416`
  (`[$R$-416]`), porque `#,##0.00` puro é resolvido com o locale de **quem
  abre** — a mesma planilha lê `1.234,56` aqui e `1,234.56` num en-US.
  `SheetStyle` é **dado puro** (hex + inteiros, zero objeto openpyxl), então
  o tema é definível e testável sem o extra. `new_workbook` remove a aba
  `Sheet` fantasma; `workbook_to_bytes` entrega bytes (sem arquivo temporário
  e sem corrida entre duas requisições). O gerador de um documento
  específico — que abas, que linhas, que regras — continua sendo do serviço;
  aqui está só a camada que todo gerador reescrevia.
- **Leitura de PDF (v0.229.0, `[pdf-read]` extra = pypdf)** —
  `extract_pdf_text` / `extract_pdf_pages` em `tempest_fastapi_sdk.pdf`, o
  inverso do renderer e o primeiro passo de todo pipeline "entrega o
  documento pro modelo". **Camada de texto apenas, sem OCR**: um PDF
  escaneado devolve `""` em vez de documento em branco, porque prompt vazio
  é como um modelo inventa resposta confiante sobre página que ninguém leu.
  Fronteira de página sobrevive como marcador (parametrizável). `max_chars` é
  **teto duro** desde a v0.252.0 — o aviso entra no orçamento, não por cima
  dele — e o corte prefere a última página completa; quando nem a primeira
  cabe, corta dentro dela e anuncia `TRUNCATED MID-PAGE`, porque devolver só
  o aviso era entregar prompt vazio ao modelo. Aviso que não deixa **um
  terço** do orçamento para texto é omitido: anotação não substitui payload.
  Extra separado do `[pdf]` de propósito: renderizar puxa WeasyPrint mais
  Pango e fontconfig do sistema, e quem só lê não deve carregar nada disso.
- **PDF (v0.218.0, `[pdf]` extra = weasyprint + jinja2)** —
  `tempest_fastapi_sdk.pdf`, submodule import. `PdfRenderer` (HTML string /
  template / typed document; `asyncio.to_thread` + semaphore since layout is
  CPU-bound), five bundled documents each with a Pydantic schema
  (`Receipt`/`Quote`/`Report`/`Contract`/`VoucherDocument` + `Party`/
  `Branding`/`LineItem`/`Clause`/`Signatory`/`ReportColumn`), BR filters
  (`brl`/`extenso`/`data`/`data_extenso`/`doc`/`qtd` over `format_cents`/
  `valor_por_extenso`/…), `make_pdf_router`, `tempest pdf list|schema|render`
  (`--html` skips layout for browser preview). Project `template_dir` shadows
  the bundled templates file by file, like `EmailUtils`.
  **WeasyPrint** for CSS Paged Media (repeating header, `página X de Y`);
  browser engines cost 150 MB in the image and `xhtml2pdf` would pin
  `reportlab<5` on every consumer. **Totals are computed from the items**,
  never accepted. **Reproducible only with `SOURCE_DATE_EPOCH`** — the PDF carries
  no clock, but the embedded font subset stamps its `head` table, so runs
  seconds apart differ (three hashes across three container runs). The first
  version claimed determinism and "proved" it with two renders in **one
  process**, which match trivially; the test now crosses a process boundary.
  Even pinned, bytes depend on font + WeasyPrint versions, so a hash does not
  travel between images. **`AssetPolicy` denies every fetch by default** (`data:` excepted —
  it fetches nothing); allowed dirs are checked on the *resolved* path so `../`
  and symlinks do not escape, and `_fail_on_errors` aborts the render at the
  first refusal rather than shipping an invoice with a hole where the logo was.
  **Refusals are per render (#435):** every render fetches through its own
  `AssetPolicy.for_render()` copy, so concurrent renders sharing one policy
  each report only their own URLs; the caller's `refusals` list is never
  read or cleared.
  `logo_data_uri` accepts only `data:`; `accent_color`/`page_size`/`margin` are
  shape-constrained because they land **inside the stylesheet**.
  **Fixed while building:** the report's grand total was a `<tfoot>`
  (`table-footer-group` → repeats), printing at the foot of page 2 above rows
  that summed to something else; and a `ValidationError` raised inside the
  router body escaped as **500** (FastAPI converts only the models it declared).
  Needs Pango + fontconfig + a font at runtime — `tempest generate
  --dockerfile` emits the apt line when the project pins the extra. Recipe:
  `docs/recipes/pdf.md`.
- **SSR** (`[ssr]` extra) — `tempest_fastapi_sdk.ssr`: typed Python
  pages rendered to HTML via `tempestweb`'s `render_to_html` /
  `render_document`. `Page` (typed `Component` base — `body()` +
  overridable `shell()` layout), `html_response` (widget tree →
  `HTMLResponse`, full document or bare HTMX fragment), and
  `make_htmx_router` (serves a wheel-bundled HTMX 2.x locally, no CDN).
  `tempestweb` imported lazily so `import tempest_fastapi_sdk` never
  needs the extra.
- **SSR: head na página-base, confirmação, flash e redirect-back
  (v0.301.0, #348/#349/#352)** — `Page.stylesheets` / `head` /
  `title_suffix` + `document_title()` lidos por `html_response`;
  `form_for(confirm=)` / `confirm()` + `/_ssr/confirm.js` (sem JS inline,
  texto lido do atributo); `FlashMiddleware` + `flash` / `get_flashes` +
  `FlashMessages` (cookie HMAC de leitura única); `redirect_back` /
  `back_url` anti open redirect; `register_html_error_handlers` +
  `ErrorPage` (página no GET, flash + 303 no POST, JSON na API). Receita:
  `docs/recipes/ssr-actions.md`.
- **Assinatura de webhook do Mercado Pago portada do provedor (v0.251.0)** —
  `build_manifest`, `SignatureHeader`, `DEFAULT_SIGNATURE_VERSIONS`, mais
  `versions=` e `tolerance_seconds=` em `verify_signature`. O manifesto omite
  par ausente (era template fixo, e por isso **nenhuma** entrega sem `data.id`
  verificava), chave de header é case-insensitive, valor só-espaço é ausente,
  `ts` não-numérico é rejeitado. Portado de `mercadopago/sdk-nodejs` commit
  `99857f33`, com digests conferidos contra `openssl`. Entrega real do tópico
  `order` observada em 2026-11-13 (#498) — ver a entrada da v0.358.0.
  Receita: `docs/recipes/mercado-pago.md`.
- **Guard de tipo nos exemplos da doc (v0.257.0)** —
  `tests/test_docs_type_guard.py` escreve os 1999 blocos parseáveis dos 226
  arquivos markdown (as duas línguas mais o `README.md`) como módulo e roda mypy com a config deste repo, lendo quatro códigos:
  `arg-type`, `call-arg`, `name-defined`, `used-before-def`. Fecha o ponto cego
  que `test_docs_examples_compile` e `test_docs_method_guard` declaravam no
  próprio docstring — tipo de argumento. Primeira execução: 162 achados, dos
  quais 89 eram `NameError` na colagem (placeholder escrito **depois** da linha
  que o usa) e quatro eram anotação do SDK recusando o argumento que a própria
  receita mandava passar (`on_disconnect=task.cancel`, os três protocolos de
  Redis, `require_authenticated` de identidade não-`BaseUserModel`). Ignora
  `attr-defined` de propósito: página que excerta corpo de classe sem
  `__init__` é legítima. ~40s com cache frio, <1s quente.
- **Guard de versão do `uv.lock` (v0.251.0)** —
  `tests/test_lock_version_guard.py` lê `git show HEAD:uv.lock`, porque
  `uv run` conserta o arquivo em disco antes de qualquer teste ler; o workflow
  de release compara a tag com as três versões. Fecha o drift que shippou em
  v0.236.0, v0.237.0, v0.238.0 e v0.247.0.
- **QR do Pix tipado (v0.250.0)** — `PixPayment`, `PixPointOfInteraction`,
  `PixTransactionData`, `create_pix_payment`, `get_pix_payment`,
  `parse_pix_payment`. Fecha o buraco que a v0.249.0 apenas documentou: a
  especificação não declara `point_of_interaction` no pagamento e o
  `BaseSchema` é `extra="ignore"`, então o `Payment` gerado descartava o QR na
  validação, em silêncio. Campos portados do SDK Node oficial (commit
  `c2d3c6ae`) e fixados por teste; `financial_institution` aceita `int` ou
  `str` por divergência medida entre as fontes; propriedades `qr_code` /
  `qr_code_base64` / `ticket_url` são None-safe. Não importa os schemas
  gerados, então ler um QR não paga os 0,76 s de construção deles. Receita:
  `docs/recipes/mercado-pago.md`.
- **Mercado Pago (v0.249.0)** — `integrations/payment/mercado_pago`: 324
  schemas e 143 operações geradas da OpenAPI oficial do provedor
  (`mercadopago/openapi`, Apache-2.0, commit `73bc0e49`), mais
  `DEFAULT_BASE_URL`, `MercadoPagoEventEnum`, os helpers de dinheiro e a
  verificação de webhook. Codegen escolhido por medição: 261 KB de spec e
  0,76 s / 107 MB de import, contra 847 KB e 0,67 s / 107 MB do OpenPix — o
  argumento que fechou o codegen no Stripe não se aplica. 142 das 143
  operações têm `operationId`, então os nomes de método são do provedor.
  `MercadoPagoSettings` traz token e webhook secret, sem campo de ambiente
  porque a spec declara um único host. Três armadilhas medidas: dinheiro em
  **reais** (o inverso do OpenPix), o QR do Pix só modelado em
  `OrderTransactionPayment` (Orders API), e a assinatura de webhook ainda
  **não** confirmada contra notificação real — o manifesto é parametrizável
  por isso. Receita: `docs/recipes/mercado-pago.md`.
- **App error reports (v0.248.0)** — `app_errors`: `make_app_error_model`,
  `AppErrorService`, `make_app_error_router` e os schemas, para o frontend
  reportar ao backend o erro que quebrou na mão do usuário. Truncar em vez de
  recusar (o remetente acabou de quebrar e não trata 422); `user_id` do token
  e nunca do corpo (dois schemas, e é isso que impede atribuir o erro a outra
  conta); `user_id` nullable com FK `SET NULL`, porque erro de login acontece
  antes do usuário e apagar a conta não pode apagar a evidência do bug;
  `created_at` indexado; listagem opt-in atrás de `admin_dependency`, ou pelo
  `AdminSite`. O teto do POST público fica no `RateLimitMiddleware`, com
  `FailOpenRateLimitStore` — medido: o middleware nu **propaga** a falha da
  store, o que perderia justamente os relatos do incidente em curso. Receita:
  `docs/recipes/app-errors.md`.
- **Alertas de falha crítica (#939)** — `alerts`: `AlertNotifier`
  (uma entrega por fingerprint por janela + teto por janela **por origem** —
  relato forjado no `POST` público não cala o alerta de 5xx, contagem
  dos suprimidos no próximo e-mail, `backend=` Redis com fallback em memória
  quando ele cai, nunca levanta), `EmailAlertChannel` (texto puro pelo
  `AdminMailer`, que saiu do `wallet` e é o mesmo objeto), `AlertChannel` /
  `AlertRecipientsProvider` (Protocol), `static_recipients` e
  `admin_recipients` (admins ativos, sessão própria, uma consulta por e-mail),
  `make_server_error_alert` (o `on_server_error` pronto; fingerprint =
  exceção + método + template da rota), `app_error_alert` e
  `AppErrorService(notifier=, alert_min_severity=)` com o novo
  `AppErrorSeverityEnum` persistido (`server_default='error'`).
  `AlertSettings` (`ALERT_*`). O e-mail nunca leva header, query, corpo, IP,
  `user_id` nem `device_id`; a mensagem passa por `redact_database_errors` +
  `RedactionPolicy`. Testes: `tests/alerts/`,
  `tests/app_errors/test_app_error_alerts.py`. Receita:
  `docs/recipes/alerts.md`.
- **Alerta no worker e dead-letter com LGPD (v0.388.0, #1053, #1054)** —
  `AlertSourceEnum.TASK_FAILURE` / `CONSUMER_FAILURE` (teto próprio por
  origem), `dead_letter_alert` (sem `args`/`kwargs`/corpo; fingerprint =
  origem + task/canal + tipo) e `AlertingDeadLetterSink(notifier, source=,
  inner=)`, que grava e alerta sem um derrubar o outro, no
  `TaskQueue.dead_letter` e no `MessageBroker.dead_letter`.
  `DbDeadLetterSink(policy=, redact_exception=, store_arguments=)` redige o
  `error` por padrão, grava `traceback` em frames e deixa o serviço cortar os
  argumentos; linha cortada fica `requeueable=False` e o requeue a pula.
  Testes: `tests/alerts/test_dead_letter_alerts.py`,
  `tests/tasks/test_dead_letter_privacy.py`. Receitas: `docs/recipes/alerts.md`
  (Worker) e `docs/recipes/queue-tasks/tasks-reliability.md`.
- **Overlay da spec da OpenPix (v0.259.0)** — `scripts/openpix_overlay.py`.
  `vendor/openpix-openapi.json` continua byte a byte o documento do provedor,
  então refresh upstream é diff só do que **eles** mudaram; tudo que a gente
  sabe que o documento erra vive no overlay, uma correção nomeada por vez com a
  evidência ao lado, aplicada antes de gerar. Três famílias: (1) **unidade
  inteira** — 154 campos `number` que são centavo ou contagem viram `integer`,
  com a descrição lida **antes** do nome porque `inputAmount` é centavo na
  lista de depósito e é "currency unit, not cents" na cotação de stablecoin;
  os genuinamente fracionários ficam `float`. (2) **campos que a resposta
  traz e o documento não declara** — `Charge.fee`, `Charge.discount`,
  `Charge.value_with_discount`, `ChargeRefund.refund_id`; sem declaração o
  `extra="ignore"` os descartava, e quem gravava `charge.fee` num ledger
  escreveria zero em toda linha. Uma terceira família — um `DELETE` de payment
  que o documento omitiria — foi **removida na v0.260.0**: o endpoint não
  existe. O overlay se aposenta sozinho: propriedade que o provedor passar a
  declarar não é sobrescrita. Testes: `tests/integrations/payment/
  openpix/test_overlay.py`. Recipe: `openpix.md`, seção "O que este pacote
  corrige na spec".
- **Política que apaga a própria SPA é recusada (v0.277.0)** —
  `make_spa_router` levanta `ValueError` quando `security_headers` carrega
  `sandbox` sem `allow-scripts` ou `default-src 'none'` sem `script-src`, que
  é a forma de `DEFAULT_STATIC_SECURITY_HEADERS` (o default deste router até a
  v0.251.0, e destinado a arquivo não confiável). Antes servia documento em
  branco com a causa só no console do browser. A checagem é sobre a forma da
  política, não sobre a identidade da constante, e `allow_blocking_headers=True`
  mantém o override que a v0.251.0 decidiu deixar cru.
- **A procedência do documento do Mercado Pago é o próprio provedor
  (v0.276.0)** — issue #228. `vendor/mercadopago-openapi.yaml` é, byte a
  byte, o `spec3.yaml` de `github.com/mercadopago/openapi` no commit
  `73bc0e49` (que ainda é `main`). A afirmação anterior — "não existe
  documento upstream" — saiu de uma sonda que adivinhou o nome do arquivo
  (`openapi.yaml` → `404`; `spec3.yaml` → `200`), enquanto o docstring do
  módulo `scripts/regen_mercado_pago.py` nomeava a origem corretamente trinta
  linhas acima da frase que a negava. `make mercadopago-fetch` rebaixa, e o
  `SPEC_SHA256` passou a ser afirmação sobre **eles**, não sobre nós. Não
  fecha a #226: o documento do provedor omite as mesmas sete operações.
- **Operação não verificada passa a ser marcada (v0.262.0)** — issue #227. O
  documento do Mercado Pago vem do provedor mas omite operações que o SDK
  oficial dele chama, e esse SDK cobre 65 das 147 operações; as outras 82 ficavam indistinguíveis dele
  no cliente gerado. Agora são três baldes — 65 cobertas pelo SDK, 35 sondadas
  vivas, 47 sem evidência —, e as 47 carregam `**Unverified.**` na docstring
  gerada. São todas não-`GET`, porque a sonda é por método **e** path e só fala
  pelo verbo que usa: `GET /v1/customers` responde `404` enquanto
  `POST /v1/customers` é onde o SDK cria cliente. `PROBED_OPERATIONS` guarda o
  que foi sondado, quando e com que código; `make mercadopago-diff` separa os
  baldes. Testes: `TestUnverifiedOperationsAreMarked`,
  `TestTheProbeOnlySpeaksForItsOwnVerb`.
- **Mercado Pago pela API de Orders: Pix, cartão e rollout (v0.311.0)** —
  `MercadoPagoPixProvider` e `MercadoPagoCardProvider` sobre `/v1/orders`,
  contrato novo `CardProvider` / `CardCharge` / `CardChargeRequest`
  (`PaymentStatusEnum.AUTHORIZED`), `make_mercado_pago_webhook_delivery_dependency`
  + `MercadoPagoOrderDelivery` (verifica e relê a order; notificação crua
  recusada; `404` é resposta) e `PixProviderRouter`. A API de Payments e as 7
  operações de QR presencial marcadas `deprecated` saíram do cliente, com os
  modelos que só elas alcançavam; `Order` aceita os estados que o sandbox
  devolveu fora do enum. Ciclo inteiro medido no sandbox com vendedora de
  teste (Pix criar/ler/cancelar; cartão aprovar, recusar com 402, autorizar +
  capturar, autorizar + cancelar, reembolso parcial e total). Receitas de
  credenciais de teste e de teste de webhook. Falta: uma entrega de webhook
  real e o `PayoutProvider` do Mercado Pago. Testes:
  `test_mercado_pago_adapter.py` (fixtures reais redigidas),
  `test_mercado_pago_sandbox.py` (`network`), `test_deprecations.py`,
  `test_contract.py`, `test_routing.py`.
- **Estorno de Pix, Pix vencido e `FakeCardProvider` (v0.312.0)** — issues
  #505, #500, #504, #501, #502. `MercadoPagoPixProvider.refund_pix_charge`
  (parcial e total, mesmo retry de "ainda não" do cartão; o refund subiu para
  o transporte comum dos dois adapters; fora do Protocol `PixProvider`,
  porque o adapter da OpenPix não estorna). Order `canceled` / `expired` lida
  como `EXPIRED`. `FakeCardProvider` em `testing.fakes` (`decline_next`,
  `advance`, transições recusadas com `ValueError`). Medido no sandbox: Pix
  pago com `first_name` `APRO`, Pix vencido com `PT60S`, estorno de Pix,
  idempotência do provedor, parcelas (só 1x na conta de teste) e o BIN do
  Mastercard de teste antigo. Evidência §9.6. Testes:
  `test_mercado_pago_adapter.py`, `test_contract.py`,
  `tests/testing/test_fakes_*.py`.
- **Estorno de Pix no protocolo, idempotente (0.358.0)** — issue #755.
  `PixRefundProvider` (estende `PixProvider`: `refund_pix_charge(charge_id,
  amount_cents=None, *, refund_reference)` → `PixRefund` e
  `get_refunded_cents`), `PixRefundStatusEnum`,
  `PixRefundExceedsBalanceException` / `PixRefundReferenceConflictException`
  (409). Mercado Pago: `X-Idempotency-Key` = UUID5(order id, referência), saldo
  conferido antes mas o pedido sai mesmo assim para o retry receber o replay;
  forma antiga sem referência mantida por `@overload` (devolve `PixCharge`).
  OpenPix: `correlationID` do estorno = referência, lista antes do `POST` e
  relista depois de falha. `FakePixProvider`: estornos por cobrança,
  `fail_after_next_refund`, `refunds`. `PixProviderRouter.refund_pix_charge`
  / `get_refunded_cents`. Receita `pix-refund.md`. Testes:
  `test_refund_contract.py` (os três provedores contra o mesmo contrato,
  adapters sobre simuladores), `test_contract.py`, `test_routing.py`,
  `test_mercado_pago_adapter.py`, `tests/testing/test_fakes_*.py`.
- **Webhook de Orders verificando e Pix idempotente por `reference` no
  Mercado Pago (0.358.0)** — issues #753 e #754. `build_manifest` (e por
  ele `sign_manifest` / `verify_signature`) assina o `data.id` em
  minúsculas: toda entrega real de Orders (`ORD01…`) voltava `401`. Diverge
  do `sdk-nodejs` no `99857f33` (que parou de passar para minúsculas no
  `ac20999a`); a evidência é a entrega real de 2026-11-13 na #498.
  `MercadoPagoWebhookEvent.data_id` guarda o id original.
  `MercadoPagoEventEnum.ORDER`. `MercadoPagoPixProvider` deriva a
  `X-Idempotency-Key` da `reference` (`reference_idempotency_key`, UUID5 sob
  `PIX_IDEMPOTENCY_NAMESPACE`); o cartão segue com UUID4 por chamada; `409
  idempotency_key_already_used` sai como `httpx.HTTPStatusError`.
  `FakePixProvider` devolve a cobrança existente para a mesma `reference`.
  Testes: `test_mercado_pago.py`, `test_webhook_dependency.py`,
  `test_mercado_pago_adapter.py`, `test_contract.py` (mesma `reference` →
  mesmo `provider_charge_id` em OpenPix, Mercado Pago e fake).
- **Busca de chargebacks do Mercado Pago tipada (v0.312.0)** — issue #226.
  `search_chargebacks(payment_id=...)` → `ChargebackSearchResponse` /
  `ChargebackSearchPaging`, do `200` observado com a vendedora de teste; sem
  `payment_id` a API responde `400`, que a forma anterior (só `limit` /
  `offset`) nunca evitava. Advanced payments (5) e `transaction-intents`
  continuam barrados pelo PolicyAgent antes do roteamento. Evidência §9.7.
  Testes: `test_sandbox_observations.py`, `test_generated_drift.py`.
- **Mercado Pago: as `GET` sondadas sem credencial, medidas de novo
  (v0.312.0)** — issue #488. As 34 que só o `PROBED_OPERATIONS`
  sustentava, contra irmão inventado com o token da vendedora: 20 em
  `SELLER_ROUTED_GETS` (cada uma diz o que o irmão respondeu), 2 marcadas
  `**Not routed.**`, 12 marcadas `**Unverified.**`; o que sobra no
  `PROBED_OPERATIONS` o SDK oficial também chama. Evidência §9.8. Testes:
  `test_sandbox_observations.py`.
- **Sandbox do Mercado Pago: `/users/me` tipado e as 47 classificadas
  (v0.311.0)** — issue #226. Medido em 2026-10-09 com token `TEST-`, só
  com requisição que não pode dar certo (corpo malformado, id inexistente),
  comparada a um path inventado sob o mesmo prefixo, porque em vários
  prefixos `401`/`403` sai antes do roteamento. Das 47 não-`GET` sem
  evidência, o overlay registra 32 roteadas (`SANDBOX_ROUTED_OPERATIONS`), 4
  não roteadas (`UNROUTED_OPERATIONS`) e 11 inconclusivas. No cliente, depois
  da remoção da API de Payments e do QR presencial descontinuado, ficam 27
  que perderam o `**Unverified.**`, 2 métodos com `**Not routed.**`
  (`update_chargeback`, `create_qr_integrator_config`) e as 11 ainda
  marcadas. `get_authenticated_user` devolve `AuthenticatedUser` (+4
  objetos aninhados), lido da resposta observada (`OBSERVED_SCHEMAS`). As
  outras seis do SDK seguem `dict[str, Any]`: o PolicyAgent deu `403` ao
  token de teste. Evidência em `vendor/mercadopago-evidence.md` §8, incluindo
  a reavaliação das 35 sondadas de 2026-08-28. Testes:
  `test_sandbox_observations.py`, com fixture redigida e dois testes
  `network`.
- **Campo declarado com o tipo errado deixa de quebrar a leitura (v0.269.0)**
  — issue #238. A Woovi devolve `expiresIn` inteiro e o documento declara
  `string`, então toda resposta de cobrança falhava na validação Pydantic —
  o andar seguinte ao `splits` da v0.265.0. A camada de overlay ganhou
  `MISTYPED_PROPERTIES`, irmã da `CHARGE_RESPONSE_PROPERTIES` (campo
  ausente) para o caso de campo declarado errado; `_retype` pula o que já
  estiver certo, então o override se aposenta sozinho quando o provedor
  corrigir. Decisivo para a correção não ser palpite: o documento se
  contradiz três vezes sobre o mesmo campo (`Charge` `string`,
  `ChargePayload` `number`, `WebhookCharge` `integer`), e o `WebhookCharge`
  é o mesmo objeto de cobrança. Testes:
  `tests/integrations/payment/openpix/test_real_payload_shapes.py`, com o
  corpo **capturado da API** — os fixtures antigos saíam da mesma
  especificação errada que os modelos, então fantasia e implementação
  concordavam — mais o guard contra regeração repor o tipo errado.
- **Guard de digest do documento do Mercado Pago (v0.271.0)** — issue #228.
  `scripts/regen_mercado_pago.py` ganhou `SPEC_SHA256` + `spec_digest()` e o
  drift test compara os dois, espelhando o que a OpenPix tem desde a v0.260.0.
  Fecha a segunda das três opções que a issue lista. Antes, editar o YAML
  vendorizado à mão e regenerar passava verde (medido: 14 passed com um
  comentário acrescentado); agora falha nomeando o arquivo. A opção 1 — achar
  a origem — fechou na v0.276.0.
- **Adapter da OpenPix exercitado no fio, e as seis correções que isso
  achou (v0.270.0)** — issues #239 a #245.
  `tests/integrations/payment/adapters/test_openpix_adapter_wire.py` dirige
  `OpenPixPixProvider` sobre `httpx.MockTransport` com corpos capturados do
  sandbox — 43 testes, dois deles montando rota real (webhook assinado de
  ponta a ponta, e leitura atrás de `register_exception_handlers`, porque
  status code é fato sobre serviço). Era o buraco de fundo: os 12 testes de
  adapter usam um stub que devolve modelo construído em Python, e foi por
  isso que a #238 shippou passando por eles.
  O que a fronteira achou, cada uma com correção própria: `value` de webhook
  não-numérico virando `amount_cents=0` em silêncio (**#239** — o guard
  `isinstance` era mais estreito que `to_cents`, que aceita `str` de
  propósito); bloco `customer` só com `name` violando o `oneOf` da própria
  spec (**#240** — `name` é necessário nas três variantes e suficiente em
  nenhuma); status fora do enum virando 500 na API e `PENDING` silencioso no
  webhook (**#241** — os dois agora dão `PaymentStatusEnum.UNKNOWN`, membro novo,
  e a leitura da API parou de recusar); `charge_id` sem escape no path, onde
  `order#42` virava um `DELETE` em `/charge/order` (**#242** — corrigido no
  **emissor**, `_path_param` com `quote(..., safe="")`, valendo para 58
  interpolações na OpenPix e 108 no Mercado Pago); `raw` mudando de grafia
  conforme o caminho (**#243** — `by_alias=True`, a grafia do fio nos dois,
  com nota de migração). E `MISTYPED_POINTERS` (**#244**), tabela irmã
  endereçada por JSON pointer, para o campo mistipado que não mora em
  `components.schemas` — `dispute.value` inline, que mantinha `get_dispute`
  quebrado, e `pix.value` nos três callbacks `receivedPix*`.
  A correção da #241 é um **lift**, não uma deleção: remover o `enum` no
  lugar apaga a classe `ChargeStatus` gerada, que é superfície pública, então
  os valores viraram componente próprio e a propriedade virou
  `ChargeStatus | str | None`.
- **Navegador de storage no admin (v0.340.0)** — `StorageBrowserService`
  + `storage=` no `make_admin_router` montam `{prefix}/storage`: pasta
  paginada (subpastas primeiro), página do objeto com metadados e
  pré-visualização (imagem, vídeo, áudio, PDF pela rota `raw`; texto escapado
  num editor in-place com checagem de ETag), upload, troca de conteúdo,
  renomeação (cópia + exclusão) e exclusão, `read_only=True` e
  `AdminSurfaceEnum.STORAGE` na `surface_policy`. Protocolo `AdminStorageClient`
  com as cinco chamadas que `AsyncMinIOClient` e `LocalObjectStorageClient`
  já tinham — nenhum método novo nos clientes. SVG/HTML **nunca** renderizam:
  a rota `raw` reaproveita `object_download_response` (allowlist inline +
  `nosniff` + CSP `sandbox`).
- **Área "Bloqueios" no admin e `BlockRegistry` (v1.16.0)** — issue
  #1298. Piso de `tempest-common` em `>=0.11.0`, reexportando `BlockedKey`.
  Protocolo separado `BlockListingStore` (`blocked`, `reset`) em
  `tempest_fastapi_sdk.api.middlewares` implementado por `MemoryRateLimitStore`
  (leitura sem mutação nem reordenação), `RedisRateLimitStore` (`scan_iter` +
  `glob_escape` + Lua somente leitura com `TIME`; erros sobem mesmo com
  `fail_open=True`) e `FailOpenRateLimitStore` (delega, `NotImplementedError`
  se `inner` não lista). `BlockRegistry` / `BlockKeyKindEnum` /
  `BlockSourceReport` em `tempest_fastapi_sdk.utils.blocks` (sem FastAPI);
  `blocks=` em `make_admin_router`, `make_auth_router`,
  `make_auth_pages_router` e `RateLimitMiddleware` (exige `name=`, recusa
  `policy=`). `GET {prefix}/blocks` e `POST {prefix}/blocks/release` com
  `AdminSurfaceEnum.BLOCKS`, CSRF, nonce, aviso de processo único,
  `resolve_login_keys` em lotes lendo só `email`, `blocks_audit_model=`
  gravando `ADMIN_BLOCK_RELEASED_EVENT` antes do desbloqueio (e
  `ADMIN_BLOCK_RELEASE_FAILED_EVENT` se ele falhar) e log estruturado com a chave bruta (nunca o e-mail resolvido). Textos em
  `admin/_i18n_blocks.py` (`search.*` movido para `admin/_i18n_search.py`).
  Receita: `docs/recipes/admin/blocks.md`.
- **Painel de tasks no admin (v0.268.0)** — issue #234.
  `TaskPanelService` + `tasks=` no `make_admin_router` montam
  `{prefix}/tasks` (execuções filtráveis do `JobStore` + agenda lida do
  registro do broker), o detalhe de uma execução e o cancelamento
  cooperativo, no mesmo formato opcional do console SQL. Qualquer uma das
  metades serve; seção sem fonte não renderiza. `make_job_admin_model` dá a
  listagem com paginação/filtro/export, simétrico ao de dead-letter. **Sem
  profundidade de fila** (a TaskIQ não expõe) e **sem coluna de próxima
  execução** (o `pycron` não tem `next()`) — as duas ausências ficam escritas
  na tela e na docstring. Validado em browser real, que achou três defeitos
  que os 15 testes não pegaram: chrome ausente, coluna de cron mentindo para
  task com intervalo, e trilho de progresso invisível na linha listrada.
- **Erro esperado do Alembic vira uma linha acionável (v0.267.0)** — issue
  #233. `CommandError` chegava no `pretty_exceptions` do Typer: ~20 frames com
  o caminho do SDK no topo, para terminar numa única linha útil. Os seis
  comandos de `tempest db` passam por um tradutor que casa quatro condições
  conhecidas (banco atrás da head, histórico com mais de uma head, revisão
  inexistente, revisões fora da mesma linhagem) e imprime o que fazer;
  mensagem desconhecida sai verbatim, e `TEMPEST_DEBUG=1` devolve o traceback.
  Só a CLI: o `AlembicHelper` continua propagando a exceção tipada. Guard:
  `tests/cli/test_db_alembic_errors.py`, que inclui o repro contra Alembic de
  verdade, sem double.
- **Página de auth sobrevive ao default do SQLAlchemy (v0.266.0)** — issue
  #237. `async_sessionmaker` usa `expire_on_commit=True` por default, e as
  páginas HTML renderizam depois do commit que consome o token: o primeiro
  `user.<coluna>` do template virava IO fora do greenlet e o usuário via 500
  num fluxo que deu certo. Recarga condicional por `inspect(user).expired`,
  que não toca no banco — quem usa o `AsyncDatabaseManager` não paga query
  extra. Quatro rotas (o GET do formulário de reset não commita; as páginas
  de erro não leem coluna). Guard: `tests/auth/test_expire_on_commit.py`,
  a primeira fixture da suíte que **não** desliga o `expire_on_commit`.
- **Corpo de request para de afirmar o que ninguém disse (v0.265.0)** — issue
  #236. `create_pix_charge` falhava com 400 em toda chamada: o codegen
  materializava array opcional como `default_factory=list` e o `_dump` gerado
  só descartava `None`, então `"splits": []` ia no corpo sempre e a Woovi
  recusa lista vazia de split. Duas correções: o `_dump` gerado ganha
  `exclude_unset=True` (colateral medido zero — os dois módulos gerados não
  têm nenhum campo com default literal), e array opcional em modelo que o
  fechamento alcança só como corpo vira `| None = None`, reusando a mesma
  maquinaria de direção que decide `extra="allow"` desde a v0.260.0. Modelo
  alcançado nas duas direções mantém a lista e é o `exclude_unset` que o
  segura. 21 campos (9 OpenPix, 12 Mercado Pago); resposta intocada. Testes:
  `tests/openapi/test_payload_arrays.py` (as quatro direções) e
  `tests/integrations/payment/openpix/test_request_body_shape.py`, que lê o
  corpo enviado de um `MockTransport` — nenhum teste olhava para o corpo.
- **Um fluxo, um idioma (v0.264.0)** — issue #235. O e-mail lia
  `AUTH_DEFAULT_LOCALE` e a página negociava `Accept-Language`, então um
  cadastro saía bilíngue e nenhuma configuração consertava (setar o default
  era exatamente o valor que o header atropelava). As duas pontas passam a
  chamar `resolve_locale`: `?lang=` carimbado no link (`stamp_locale`,
  `AUTH_STAMP_LOCALE_IN_LINK` para desligar) → `user.locale` (duck-typed,
  `LocaleColumnMixin` para quem quer a coluna tipada) → `Accept-Language` →
  `AUTH_DEFAULT_LOCALE`. O link vence a linha porque registra a língua
  **daquele** e-mail — trocar a preferência entre o envio e o clique não
  descasa a página da mensagem. Cobre os 5 `_maybe_send_*` e os 5 endpoints
  HTML. Testes: `TestFlowCoherence` roda e-mail e página do mesmo
  fluxo e falha no código da v0.263.0 com o sintoma do relato.
- **Protocolo de cliente de terceiro deixa de mentir (v0.263.0)** — issue
  #231. A receita de segurança prometia que `redis.asyncio.Redis` funciona
  out-of-the-box como `ThrottleBackend` e que o `fakeredis` serve nos testes;
  medido com basedpyright contra redis-py 8.1.0, **os dois eram recusados** —
  `expire(name, seconds)` exigia o nome `seconds` e o redis-py chama de
  `time`; `delete(name)` exigia keyword e o redis-py declara `delete(*names)`.
  O mypy aceita as duas formas, que é como shippou. Agora todo parâmetro
  obrigatório desses protocolos é posicional, e os oito membros
  `Awaitable[Any]` (`get`/`expire`/`delete`, `hget`/`hset`/`hgetall`,
  `eval` nos dois middlewares) declaram o contrato real — `Awaitable[object]`
  onde o resultado é descartado, nunca `Awaitable[None]`. Guard:
  `tests/test_protocol_shape_guard.py`, que acusa os 8 retornos erasados e os
  16 parâmetros nomeados quando alimentado com o código da v0.262.0.
- **`AdminAuthBackend` genérica no principal (v0.263.0)** — issue #232. O
  valor central do ponto de extensão de auth do admin atravessava seis
  métodos como `Any`, com o contrato só em prosa. Agora
  `AdminAuthBackend(ABC, Generic[PrincipalT])`, e `UserModelAuthBackend`
  declara `AdminAuthBackend[BaseUserModel]`. Runtime intocado; `mypy --strict`
  passa a exigir o parâmetro em subclasse de consumidor
  (`disallow_any_generics`), o que o guia de migração cobre com a linha exata.
- **Segunda rodada de segurança (v0.336.0)** — os 7 achados
  `needs_validation` da auditoria de 2026-10-29 ganharam conserto do lado do
  SDK e as issues #659–#663 foram fechadas: guard de produção do CORS cobre
  `"null"` e regex aberto com credenciais, `accel_redirect` valida o
  `media_type`, a busca textual exclui colunas secretas e ganha
  `searchable_columns`, `StripeObjectMismatchError`, `set-password` apaga
  passkeys, `/auth/password-change` responde `200` (par, ou o desafio do
  login em conta com MFA sem `code`), `SIGNUP_PROTECTED_FIELDS` cobre o TOTP,
  `IntrospectionAuth(audiences=)`, `SSEBroker` sobrevive a mensagem malformada,
  inscrição Web Push recusa endpoint interno (`PUSH_ENDPOINT_NOT_PUBLIC`) e
  `ps_single_quote` dobra as aspas tipográficas. Defaults trocados em
  `docs/migration.md` (seções 0.336.0).
- **Release de segurança da auditoria (v0.335.0)** — 45 achados confirmados
  da auditoria completa de 2026-10-29 (artefatos fora do repo, em
  `~/security-audit-skill/tempest-fastapi-sdk/run-1`), mais três itens que o
  dono pediu na mesma release, em 14 advisories GHSA. Superfície nova:
  `surface_policy`/`AdminSurfaceEnum` e `BaseModel.__secret_columns__` no admin,
  `AdminSessionRevocations`, `SessionStore.touch`, `redact_capability_urls`,
  `AttemptThrottle.reserve`/`release`, `credential_headers=` e
  `allow_anonymous=` no cache e na idempotência, `result_serializer=` no
  `TaskQueue`, decodificador de áudio limitado (`max_audio_seconds`),
  `path_root=` nas ferramentas de mídia do agente, `revoke_passkeys=` na
  recuperação de conta e a coluna `BaseUserModel.email_verified_at`. O que
  mudou de default está em `docs/migration.md` (seção 0.335.0).
- **`make_jwt_bearer_resolver` (v0.335.0)** — o resolver de JWT para
  `make_websocket_router`: decodifica com o `JWTUtils` da aplicação e só
  admite access token (`token_type_allowed(..., strict=True)` por padrão), então
  refresh, MFA pendente e ticket de stream fecham o handshake com `4401`. A
  receita deixou de mostrar o resolver escrito à mão, que devolvia o `sub` de
  qualquer token assinado com o mesmo segredo.
- **Fan-out com teto por destinatário (`[Unreleased]`, #951)** —
  `WebSocketHub(send_timeout=5.0)` escreve os sockets em paralelo e derruba
  (close `1013`) quem não aceita o frame no prazo; o envelope vira JSON uma
  vez por chamada. `SSEBroker(publish_timeout=5.0)` faz o mesmo em
  `overflow="block"`, encerrando o stream que não drena. Testes:
  `tests/websockets/test_hub_slow_consumer.py`,
  `tests/sse/test_broker_slow_consumer.py`. Receitas: `websocket.md` (seção
  "Cliente morto e cliente que parou de ler") e `sse.md`.
- **`heartbeat` público, fora do router (v0.261.0)** — issue #225. A mecânica
  existia desde a v0.197.0 mas só dentro de `make_websocket_router`, que impõe
  bearer no handshake e registro num hub indexado por `user_id: UUID`.
  Signaling de WebRTC com salas anônimas, endereçado por `peer_id`, não encaixa
  em nenhum dos dois e reimplementava tudo. Agora é context manager async sobre
  socket já aceito: `async with heartbeat(ws, settings=settings) as live`.
  `live.interval_seconds` para anunciar a cadência, `live.touch()` para vida
  por evidência que o socket não vê, `max_message_bytes=` opcional porque cap
  de tamanho é outra política, e `ws.receive` restaurado na saída. **Qualquer**
  frame passa a contar como prova de vida, não só `pong` — peer no meio de
  negociação está presente. E o router manda um `hello` com
  `heartbeat_seconds` antes de tudo, porque o browser não distingue intervalo
  quieto de link morto e precisa calibrar o próprio watchdog. Testes:
  `tests/websockets/test_heartbeat.py`. Receita: `websocket.md`, seção
  "Heartbeat sem o router".
- **Nome do tamanho de página configurável no fio (v0.261.0)** — issue #209.
  `CompactPaginationSchema`/`CompactPaginationFilterSchema` publicam `size`
  mantendo `page_size` como nome Python, e as duas classes base ligam
  `populate_by_name` para o consumidor sobrescrever só o campo com outro alias.
  O nome do fio se escreve duas vezes (`validation_alias` +
  `serialization_alias`); `Field(alias=...)` passa no mypy e quebra em pyright.
  `BaseRepository.paginate` não muda — a renomeação vive no schema e em nenhum
  outro lugar. Receita: `database.md`, seção "O nome do tamanho de página no
  fio".
- **Refresh da spec da OpenPix + procedência vendorizada (v0.260.0)** — o
  documento estava duas versões atrás (`3.0.3` "OpenPix" contra `3.1.0`
  "Woovi"), e nada media isso: `test_specification_is_vendored` checava
  existência e tamanho. Agora `vendor/openpix-openapi.json` é guardado como o
  provedor serve (JSON, sem reformatar), o sha256 vive em `SPEC_SHA256` e um
  teste o compara — editar o vendorizado à mão passou a falhar.
  `make openpix-fetch` rebaixa e imprime o digest novo, `make openpix-diff`
  relata a distância contra o publicado, e `vendor/PROVENANCE.md` +
  `vendor/openpix-evidence.md` guardam de onde cada documento veio e o que foi
  medido. **Breaking:** o documento novo traz `operationId` em 125 de 125
  operações onde o antigo tinha zero, então os 125 métodos mudaram de nome
  (`post_api_v1_charge` → `create_charge`); superfície foi de 373/106 para
  **686 schemas / 125 operações**; `OpenPixEnvironmentEnum.PRODUCTION` virou
  `https://api.woovi.com`. Tabela de renomeação em `docs/migration.md`.
- **Dois métodos que não podiam funcionar, corrigidos na raiz (v0.260.0)** —
  `post_api_v1_dispute_id_evidence` montava `/api/v1/dispute/:id/evidence`, com
  dois-pontos literal na URL e sem argumento para nomear a disputa;
  `get_api_v1_account_register` dizia "by CorrelationID" e não recebia nada. Os
  dois vinham de defeitos que a Woovi publicou e já corrigiu. O gerador ganhou
  os guards que faltavam: path com sintaxe Express vira nota, e parâmetro
  `in: path` sem placeholder no template passa a chegar ao arquivo gerado — a
  nota existia, mas morria no sumário porque `_build_parameters` rodava fora do
  `capture()` da operação. Testes: `tests/openapi/test_parse.py::
  TestPathTemplateGaps`.
- **SDK oficial do Mercado Pago vira a autoridade (v0.260.0)** — o provedor
  publica OpenAPI num repositório próprio (achado na v0.276.0), mas o
  documento omite sete operações que o SDK oficial dele chama, então rebaixar
  não basta. `mercadopago`
  no PyPI (3.5.0) passou a ser a autoridade **em conflito, não teto**: onde
  discordam o SDK vence, onde ele é silencioso o documento fica — ele é
  wrapper fino, e as 82 operações que só nós temos respondem `401`/`403`.
  `make mercadopago-diff` relata as duas direções; a que importa está em zero,
  fixada offline por `TestTheSdkIsTheAuthority` contra `OFFICIAL_SDK_CALLS`.
  Duas rotas corrigidas (`DELETE /v1/customers/{id}/delete` →
  `/v1/customers/{id}`, `GET /authorized_payments` → `/authorized_payments/
  search`), sete adicionadas com `dict[str, Any]` nos dois lados (path e verbo
  medidos, forma não), três `GET` removidas por responderem `404`. Duas
  armadilhas de leitura medidas: regex atribui verbo de chamada multi-linha à
  URL seguinte (3 fantasmas), e ler só literal esconde URL montada em variável
  (2 operações reais). Evidência: `vendor/mercadopago-evidence.md`.
- **`extra="allow"` para de vazar para payload (v0.260.0)** — classe alcançável
  pela resposta **e** pelo request body volta a `extra="ignore"`; o fecho do
  body é subtraído do fecho da resposta. São 4 classes na OpenPix — a âncora
  `PreRegistrationPayloadObject`, body e `200` da mesma operação, onde o typo
  do caller ia para o provedor no dump, mais as três que ela alcança — e 25 na
  Mercado Pago. Guard: `TestPayloadModelsNeverAllowExtra`.
- **Model de resposta gerado usa `extra="allow"` (v0.259.0)** — vale para toda
  integração gerada, e é transitivo, porque o objeto aninhado é onde o campo
  descartado se esconde. Model de payload continua `extra="ignore"`: ali chave
  inesperada é erro de digitação de quem chamou, e levá-la ao provedor é pior
  que descartar. Fecha na raiz o defeito que o `parse_pix_payment` contornava —
  o `point_of_interaction` do Mercado Pago (o QR do Pix) era descartado na
  validação sem exceção e sem aviso.
- **Bound numérico em schema de string vira bound de tamanho (v0.258.0)** —
  o gerador passava `maximum` ao pé da letra e emitia `Field(le=140)` num
  `str`. Pydantic não rejeita o valor: levanta `TypeError: Unable to apply
  constraint 'le' to supplied value` na construção, então
  `ChargeRefundPayload` e `RefundPayload` da OpenPix falhavam sempre que o
  refund carregava comentário. `maximum`/`minimum` sob `type: string` (e sob
  o `["string", "null"]` da 3.1) agora são relidos como
  `max_length`/`min_length`; bound exclusivo não tem equivalente de tamanho
  e é descartado; schema numérico não muda. O gerado da OpenPix regenera com
  as duas linhas corrigidas.
- **Header declarado vira argumento no cliente gerado (v0.247.0)** — o
  gerador OpenAPI emitia `'header' parameter 'X' skipped (pass it via
  HTTPClient default_headers)`; agora header declarado na operação é
  argumento keyword-only da chamada, com `None` significando "não mandar".
  A saída antiga era defeito para chave de idempotência: `default_headers`
  manda o mesmo valor em toda requisição, então a segunda cobrança seria
  deduplicada em cima da primeira. Medido na spec oficial do Mercado Pago,
  as notas de construto não modelado caem de 9 para 5, e a distribuição —
  127 operações sem header, 15 com um, 1 com dois — é o que justifica um
  argumento nomeado por header em vez de uma estrutura de agrupamento.
  `cookie` segue descartado, sozinho e com o motivo na nota. O gerado do
  OpenPix **não muda**: aquela spec declara zero headers, e
  `make openpix-regen` produz diff vazio.
- **Canonical Pix contract (v0.246.0)** — `integrations/payment/base.py`:
  `PixProvider` (a plain `Protocol`, like every other provider seam here),
  `PixChargeRequest` / `PixCharge` / `PixPayer` / `PixPaymentEvent`, and a
  `PaymentStatusEnum` a service can branch on. The reason it exists is measured
  divergence: OpenPix states cents in a `float` with three charge states,
  Mercado Pago states reais in a `float` with nine payment states, five order
  states and four transaction states — so `charge.status == "COMPLETED"`
  couples a service to one endpoint of one provider. `PixCharge` keeps the
  provider's own string beside the canonical one (`provider_status`) and the
  whole payload in `raw`, because `BaseSchema` is `extra="ignore"` and would
  otherwise drop everything the contract does not model. It also turns
  `use_enum_values` **off**: with `BaseSchema`'s default, `status` would hold
  the string and `charge.status is PaymentStatusEnum.PAID` would be `False` on
  every charge while `==` kept working. `adapters/openpix.py` ships the first
  translation; adapters resolve lazily, so importing
  `integrations.payment` still leaves `openpix.schemas` out of `sys.modules`
  (guarded by a subprocess test). Recipe: `docs/recipes/pix-protocol.md`.
- **OpenPix settings (v0.245.0)** — `OpenPixSettings` carries
  `OPENPIX_APP_ID` and `OPENPIX_ENVIRONMENT`, and `openpix_kwargs()` returns the
  `HTTPClient` keywords the client wraps: base URL resolved from the
  environment, plus the AppID in `Authorization` **raw** (no `Bearer`). Sandbox
  is the default, and the field is a `Literal`, so `prod` fails at load instead
  of charging the wrong environment. The field is a string rather than
  `OpenPixEnvironmentEnum` so `settings` never drags the lazy `integrations`
  namespace in — the enum is imported inside the method, keeping one source of
  truth for the hosts.
- **Web app revalidation + immutable paths (v0.316.0)** —
  `make_web_app_router` answers `If-None-Match` (weak comparison, lists,
  `*`) and, absent it, `If-Modified-Since` with an empty `304` carrying
  `ETag`/`Cache-Control`/security headers — assets, `index.html`, the SPA
  fallback and `build_web_app`'s shell — and serves `HEAD`.
  `immutable=[<globs>]` plus an optional `immutable.json`
  (`{"immutable": [<globs>]}`) at the build root send
  `public, max-age=31536000, immutable`; fixed-name entry points never.
  No compression in the router: nginx `gzip on` (measured weakening the
  ETag, 304 still holds).
- **Versioned CSS URL, body font, full-width shell, rich table cells
  (v0.301.0; #341, #350, #346)** — `StyleSheet.url(path)` /
  `StyleSheet.version()` give the content-versioned link
  (`?v=<12 hex of the CSS SHA-256>`, same in every process rendering the
  same rules — tested across two subprocesses); `make_css_router` answers
  the current `?v=` with `public, max-age=31536000, immutable` and anything
  else (bare path, stale version) with `no-cache`, which is also the new
  `css_response` default. `ThemeTokens` emits `--t-font-family-body`
  (`SYSTEM_FONT_STACK` by default, `font_family_body=` to change) and the
  reset applies it to `body`. `Shell(width="full")` adds
  `tui-shell__main--full` (no max-width, margin or padding).
  `DataTable.columns` takes `str | TableColumn` — `render=` (row → widget,
  widgets or escaped `str`), `align=` (`tui-table__cell--<align>`,
  `right` with tabular figures), `class_name=`, `header=`; the table sits
  in a focusable `tui-table-scroll` wrapper that scrolls it horizontally
  instead of widening the page on a phone. The
  `tempest generate` scaffold links `CSS_URL`.
- **App palette (v0.243.0, floor `tempestweb>=0.67.0` from v0.244.0)** —
  `build_web_app(..., theme=...)` hands a `tempest_core.Theme` to every
  session's `App`. This is the half CSS cannot reach: a themed component
  resolves its colors at construction and bakes them into an inline
  `style`, so rebranding the custom properties alone leaves those at the
  Material baseline. The build installs the palette around the `view`
  call, so every component the view constructs resolves against it with
  no call-site change; a `theme=` passed straight to a widget still wins.
  Needs the floor above — `tempestweb` 0.66.0 accepts the argument and
  paints baseline, because the connection lives in `tempest-core` 0.12.0.
  Measured at both ends (core 0.12.0 and 0.14.0): a red-seeded palette
  resolves a filled button to the scheme's `primary`, not the baseline
  violet. Pair it with `tempestweb.html.theme_css(theme)` in the shell
  head for what the base stylesheet paints.
- **Custom app shell (v0.225.0)** — `build_web_app(..., shell=...)` and
  `make_web_app_router(..., shell=...)` replace the artifact's
  `index.html`, the only part of the HTML an application owns (document
  `lang`, description/Open Graph meta, favicon, CSP nonce). Accepts a
  `str` (the document), a `Path` (read per request) or a callable invoked
  per request — declaring a `Request` parameter or none. On the static
  router the override answers the SPA fallback too. A `str` without `<`
  is rejected as a path written where a document was expected.
- **UI layer (v0.224.0, `[ssr]` extra)** — `tempest_fastapi_sdk.ui`, the
  interface layer of a service, mirroring `src/ui/` one-to-one:
  `ui.pages` (`Page`, moved here; `ssr.Page` re-exports it),
  `ui.layout` (`Shell` landmarks, CSS `Grid`), `ui.components`
  (`Card`, `Alert`, `DataTable` — columns/headers from the row schema —,
  `Pagination` + `pagination_for(BasePaginationSchema)`, `EmptyState`,
  `NavBar`, `ComponentClasses`, `component_stylesheet`), `ui.forms` and
  `ui.css` (below), plus `app_stylesheet()` composing tokens + reset +
  form + component rules. Components render class names, never inline
  styles. `tempest new --extras "ssr"` (and `tempest generate --src`)
  scaffolds the whole layer plus `api/routers/web.py`; the generated
  project is import-tested and served in
  `tests/cli/test_scaffold_runtime.py`.
- **Scaffolded `CLAUDE.md` (v0.224.0)** — every project from `tempest
  new` carries the rules that keep Tempest services alike: layer
  dependency direction, the seven-step order for a new domain, raising
  SDK exceptions (with `code` declared) instead of building responses,
  the pagination envelope, the `ui` layer rules, a "do not reimplement"
  table mapping intent to the SDK symbol, code conventions, commands and
  a definition of done. Its examples are executed in CI
  (`tests/cli/test_scaffold_runtime.py`): the document's own domain is
  written into a scaffolded project and served, and every SDK symbol it
  imports is resolved against the package.
- **Forms from Pydantic schemas (v0.224.0)** — `tempest_fastapi_sdk.ui.forms`:
  `form_for` / `form_spec_for` / `fields_for` / `render_form` generate an
  accessible `<form>` from a schema (label bound by `for`, `aria-invalid`,
  `aria-describedby`, native `minlength`/`max`/`step`/`pattern` from the
  field metadata), and `parse_form` reads the submission back into the
  schema — unchecked checkbox to `False`, absent key left out so the
  default applies, empty optional to `None`, repeated keys and textarea
  lines to `list`. `FormResult` carries per-field errors plus the raw
  input, so re-rendering keeps what the reader typed. Overrides via
  `json_schema_extra={"ui": {...}}`; nested models and `bytes` fields
  raise `UnsupportedFieldError` rather than rendering something that
  cannot round-trip. **v0.301.0 (#340, #345, #347, #351):**
  `{"ui": {"control": "hidden"}}` is a bare `<input type="hidden">`
  (no label/hint/wrapper, any type or `max_length`; its errors join the
  form-level list), `{"ui": {"omit": True}}` names the old
  `hidden: True` omission (which keeps its meaning); `form_dependency(Schema)`
  gives the route `Annotated[FormResult[Schema], Depends(...)]` with no
  `Request`, typed under mypy `--strict`; `UploadFile` /
  `list[UploadFile]` (or `{"control": "file"}`) render `<input
  type="file">` with `accept`/`multiple`, switch the form to
  `multipart/form-data`, and reach the model as the `UploadFile` itself
  (an empty control reads as absent; the file is never pre-filled on
  re-render); a present `help_text` key always wins (`""`/`None`/`False`
  suppress the hint) and `describe=False` turns off the `description`
  fallback. Emits the elements through `tag`/`attrs`: measured,
  `tempest_core`'s `Input` renders without a `name` and `Dropdown` /
  `TextArea` render as empty `<div>`s under the HTML renderer
  (`tests/ui/test_core_contract.py`).
- **Typed CSS (v0.224.0)** — `tempest_fastapi_sdk.ui.css`: `Rule`
  (typed `Style` and/or raw declarations, optional flex `layout=`),
  `Media` (`min_width` / `max_width` / `dark` / `reduced_motion`),
  `StyleSheet` (`to_css`, `merge`, `class_names`, `etag`, and a `cls()`
  that raises on a class the sheet does not define), `ThemeTokens`
  (adapts `tempest_core`'s `TokenSet` into CSS custom properties —
  39 colour roles in light and dark, spacing, shape, typography, motion;
  `breakpoint()` returns a number because a media query cannot read
  `var()`), and `make_css_router` / `css_response` / `stylesheet_links`
  serving the sheet rendered once with a strong `ETag` and `304`.
  `html_response` gained `stylesheets=` and `head=`. Note: `Style`
  validates colours as hex, so token references live in
  `Rule.declarations`, not in `Style`.
- **Geolocation (v0.104, `[geo]` extra = httpx)** — `tempest_fastapi_sdk.geo`,
  distance + travel-time between two points with no paid API. Two layers over
  shared schemas (`Coordinate`, `TravelEstimate`, `TravelModeEnum` CAR/MOTORCYCLE/
  BUS): offline heuristic — `haversine_km` (great-circle) + `estimate_travel`
  (road = Haversine x circuity factor; time = car avg speed x mode factor,
  `source="heuristic"`, zero deps/network); real routing — `RoutingBackend`
  Protocol + `OSRMBackend` (free OSRM demo/self-host, injected
  `httpx.AsyncClient`, `source="osrm"`). Moto/bus derive from car via
  `DEFAULT_MODE_DURATION_FACTORS` so both layers work on a car-only profile.
  Submodule import like vision; heuristic imports without the extra.
  **Expanded (v0.106):** offline geometry (`bounding_box`, `within_radius`/
  `nearest` with `key=`, `initial_bearing`/`destination_point`,
  `point_in_polygon`/`polygon_area_km2`, `path_length_km`); DB radius search
  (`GeoPointMixin` + `GeoRepositoryMixin.nearby` bbox-prefilter+haversine,
  `PostGISRepositoryMixin.nearby` ST_DWithin, `make_geo_point_model`);
  geocoding (`GeocodingBackend`/`NominatimBackend` + `GeocodeResult`);
  **structured address (0.307.0):** both directions ask
  `addressdetails=1` and map the entry's `address` object into
  `GeocodeAddress` (`city`/`state`/`state_code`/`country`/`country_code`/
  `postcode`, every field optional and `None` when the response carries no
  address object); `city` is the first of `city`/`town`/`village`/
  `municipality` present — an order measured on recorded payloads, since one
  point can carry several;
  **geocoding cache (0.310.0):** `CachedGeocodingBackend` wraps any
  `GeocodingBackend` behind a pluggable `GeocodeCacheStore` (`get`/`set` +
  TTL) — `InMemoryGeocodeCacheStore` for tests/dev, `RedisGeocodeCacheStore`
  over a redis-subset protocol (positional, `Awaitable`, no `redis` import);
  `reverse` rounds the coordinate to 3 places (~111 m grid, measured; two
  readings ~40 m apart key together, `-0.0` never splits a key) before
  keying and before the backend call; `geocode` keys on
  `sha256(text.strip().casefold())` with no raw text in the key; store
  read/write failures and unparseable payloads log `WARNING` and degrade to
  a fresh ask (only the backend's own error bubbles up), and
  `cache_misses=False` leaves a `None` answer uncached by default;
  `OSRMBackend.matrix` (table → `DistanceMatrix`) + `route(with_geometry=True)`
  (decoded into `TravelEstimate.geometry`) + per-mode `DEFAULT_MODE_PROFILES`;
  polyline codec (`encode_polyline`/`decode_polyline`); `TravelModeEnum.BICYCLE`/
  `PEDESTRIAN`; BR `uf_centroid`/`UF_CENTROIDS` (offline) + `cep_to_coordinate`.
- **GenAI ergonomics (v0.105)** — `GenerationConfig` (typed generation
  params over `**kwargs`, `config=` on `generate`/`chat`/`stream`),
  `make_genai_router` (opt-in FastAPI router mounting only injected
  objects: `/generate`+SSE, `/chat`, `/embed`, `/rag`, `/transcribe`,
  `/tts`), `RedisEmbeddingCache` + `AsyncEmbeddingCache` (async Redis
  vector cache; `Embedder` awaits sync-or-async caches at one call site).
- **Chat (v0.105, `tempest_fastapi_sdk.chat`, no extra)** — threaded
  chat over the SDK primitives: abstract `BaseConversationModel`/
  `BaseConversationParticipantModel`/`BaseMessageModel` + `make_*`
  factories, `ChatService` (`start_conversation`/`post_message`/
  `list_messages`/`list_conversations`/`is_participant`), `make_chat_router`
  (participant guard) + real-time fan-out via an injected `SSEBroker`.
  Submodule import. **Access and limits (v0.300.0):** every
  message-id path (`react`/`unreact`/`forward`/`edit_message`/
  `revoke_message`, and the reply quote) checks active membership of the
  message's conversation plus `history_from`, answering with the same 404
  as a missing message; revoke reports a storage key only when no other
  attachment row references it; the `/stream` holds no DB session and
  closes on `participant.removed` (`PARTICIPANT_REMOVED_EVENT`) or on the
  `membership_recheck_seconds` re-read; history page bounded
  (`max_page_size`, `MESSAGES_PAGE_SIZE_MAX`) and payload ceilings
  (`MESSAGE_BODY_MAX_LENGTH`, `MESSAGE_ATTACHMENTS_MAX`,
  `FORWARD_TARGETS_MAX`, `PARTICIPANT_IDS_MAX`). **Attachment ownership
  (v0.300.0, #317):** nullable `uploader_id` on
  `BaseMessageAttachmentModel`, written by `ChatService.add_attachment`;
  `post_message` claims a row only for a message from its uploader (the
  same 404 as an unknown id), while a legacy `NULL` row stays claimable by
  anyone (transition window). Schema change: consumers run the
  `add_column` + `create_index` migration from the chat recipe before
  upgrading, or every route that builds a message answers 500.
- **Reviews (v0.105, `tempest_fastapi_sdk.reviews`, no extra)** —
  comments + 0–5 star ratings on any polymorphic `(target_type,
  target_id)`: `BaseCommentModel` (thread via `parent_id`) / `BaseRatingModel`
  (unique per user) + `make_*`, `ReviewService` (`add_comment`/
  `list_comments`/`rate` upsert/`get_user_rating`/`aggregate` → avg +
  count + per-star distribution), `make_reviews_router`; `RatingField`
  (`Annotated[int, 0..5]`) in `utils.fields`. Submodule import.
- **`BaseModel.__readonly_columns__`** (#1203) — columns only the code
  writes, declared on the model and merged along the MRO
  (`get_readonly_columns`). Every `AdminModel` shows them and takes no value
  for them on any form, with no `readonly_fields`. Recipe:
  `docs/recipes/admin/forms.md`.
- **Discount coupons** — `tempest_fastapi_sdk.coupons` (#1203).
  `CouponService.evaluate` quotes and returns the `rejection`; `claim` joins
  the caller's transaction, increments `redeemed_count` first (that `UPDATE`
  is the row lock, on PostgreSQL and SQLite alike) and rechecks every rule
  inside a savepoint, so a refusal undoes only the claim; `release` marks
  the redemption and gives the use back once, also when the purchase is
  being re-priced at that moment. One live redemption per purchase, by a
  partial unique index on `reference_id`; it stores the currency, and a
  repeated `claim` in another one is a conflict. Codes are normalized with
  NFKC and lose invisible characters. `discount_kind` is an enum column and
  `redeemed_count` is in `__readonly_columns__`. The scope is the
  project's `CouponRule`, which gets `purchase.reference_id` on a claim; the
  lock covers one coupon, so a first-purchase rule locks the buyer (recipe).
  `tests/coupons/test_concurrency.py` races twelve sessions on PostgreSQL,
  with a naive control that oversells, and
  `tests/coupons/test_recipe_migration.py` runs the recipe's migration
  against the models. Not built: stacking two coupons on one purchase, and
  CRUD routes for coupons (the admin panel covers them). Recipe:
  `docs/recipes/coupons.md`.
- **Wallet (v0.304.0, `tempest_fastapi_sdk.wallet`, no extra, #400)** —
  balance in integer cents on the app's user row (`WalletBalanceMixin`,
  or `balance_attribute=` for an existing column) + ledger
  (`BaseWalletEntryModel`/`make_wallet_entry_model`, user FK `RESTRICT`
  by default). `WalletService`: every balance change is one
  `UPDATE ... SET balance = balance + :delta RETURNING` plus its ledger
  line in the same transaction; `credit(hold=)`, `debit_available` (the
  hold is inside the `UPDATE`'s `WHERE`), `reverse`, `withdraw` (debit →
  payout → refund only on `PayoutRejectedException`; ambiguous failure
  keeps the debit and logs `CRITICAL`), `balance`, `statement`.
  `claim_once` for run-once settlement. `openpix_fee_cents` /
  `split_net` in basis points, ported from alofans-api (identical on
  every total from 1 to 200 000 cents). Payout contract
  `PayoutProvider`/`PayoutRequest`/`PayoutResult`/`PayoutStatusEnum` in
  `integrations.payment.base`, `OpenPixPayoutProvider` (autoApprove;
  refuses an `HTTPClient` that retries), `FakePayoutProvider`,
  `make_wallet_router`. Concurrency measured against Postgres
  (`tests/wallet/test_wallet_live.py`, docker). Submodule import.
  **(v0.330.0, #617)** The moves and reads live in `WalletLedger` (data
  layer, received like a repository; joins the caller's `transaction()`
  block); `WalletService` keeps `withdraw` and delegates the rest, taking
  `ledger=` or the old `balances`/`entries`. The update-shape and
  concurrency guards run on the ledger; `tests/wallet/test_ledger.py`
  pins the shared commit and rollback.
- **Upload** — `UploadUtils` with pluggable backends
  (`LocalUploadStorage`, `MinIOUploadStorage`, opt-in injected via
  `backend=`), download helpers, presigned URLs, plus `FileStoreUtils`
  — a unified facade bundling upload + download + presign over one
  shared backend (`uploader`/`downloader`/`backend`/`client` escape
  hatches).
  **(v0.324.0)** `sniff_mime` recognizes HEIC (`HEIC_BRANDS`, from
  libheif; `mif1`/`msf1` only with an HEVC compatible brand, so AVIF stays
  out) and `ImageMediaTypeEnum` is the field type for a declared image
  `Content-Type` (aliases, any case, `.extension`, `.matches(data)`).
  **(v0.327.0, #615)** `image_media_type_field(*allowed)` narrows it to a
  subset, in validation and in the published `enum`.
- **MinIO / S3** — `AsyncMinIOClient` via `[minio]` extra
  (bucket lifecycle, object I/O, streaming download, presigned
  URLs). **(v0.302.0, #361)** `download_response(key, request=...)`
  answers `206` (three single-range forms, reading only the slice via
  `stream_object(offset=, length=)`), `416`, `304` (ETag / date) and honours
  `If-Range`; multi-range → `200`. Always `Accept-Ranges`/`ETag`/
  `Last-Modified`; `cache_control=`. Validators live in the private
  `utils._http_cache`, shared with `ResponseCacheMiddleware`.
  **(v0.302.0, #362)** `accel_redirect_response(key, ...)` answers an
  empty response with `X-Accel-Redirect` presigned against the internal
  endpoint (type/disposition/cache signed as S3 `response-*` overrides);
  `serve_object(key, request=...)` switches proxy ↔ redirect by the
  constructor's `accel_redirect=`, fed by `STORAGE_ACCEL_REDIRECT` /
  `STORAGE_ACCEL_PREFIX` in `MinIOSettings`. Recipe has the nginx block,
  measured against nginx + MinIO containers.
  **(0.306.0)** Every download response (`DownloadUtils`,
  `FileStoreUtils`, `download_response`) carries
  `DEFAULT_STATIC_SECURITY_HEADERS` (`setdefault`: caller's `headers=` wins);
  `as_attachment=False` is granted only to a type in
  `INLINE_SAFE_MEDIA_TYPES` (raster images, PDF, `text/plain`, common
  audio/video — no HTML, no SVG), also in `build_content_disposition(...,
  media_type=)`. `accel_redirect_response` defaults to `as_attachment=True`
  and needs `media_type=` for inline; its security headers live in the
  nginx internal location (`add_header ... always`), since nginx drops the
  app's (measured, `tests/storage/test_accel_redirect_live.py`).
  **(0.358.0, #756)** One key per bucket: `STORAGE_BUCKET_CREDENTIALS`
  (JSON `bucket → {access_key, secret_key}`, `StorageBucketCredential` with
  `SecretStr`, half credential refused at boot) makes `build_storage_client()`
  return `BucketRoutedMinIOClient`, an `AsyncMinIOClient` subclass that
  resolves each call's Minio through the `_client_for(bucket)` /
  `_presign_client_for(bucket)` hooks, falling back on the primary key.
  Cross-credential `copy_object` reads through a temp file; the CLI builds
  the same client. Tests: `tests/storage/test_bucket_router.py`.
  **(v0.389.0, #852)** No `minio`/`urllib3` error escapes: every blocking
  call goes through `storage._errors.run_s3`/`call_s3`, which raise
  `StorageException` (`502 STORAGE_ERROR`: credential, `AccessDenied`,
  `NoSuchBucket`, other codes), `StorageUnavailableException`
  (`503 STORAGE_UNAVAILABLE`: transport, 5xx, `SlowDown`…) or
  `StorageObjectNotFoundException` (`404 STORAGE_OBJECT_NOT_FOUND`, also a
  `FileNotFoundError`: `NoSuchKey`/`NoSuchObject`/`NoSuchVersion`) `from` the
  original, with `s3_code` and an empty `details`. Measured against MinIO.
  Tests: `tests/storage/test_minio_errors.py` (every public coroutine is in
  its table).
- **Signed app URLs** — **(v0.302.0, #363)** `sign_path` /
  `verify_path` in `utils.signed_url` (stdlib only): HMAC-SHA256 over
  `expires LF decoded-path`, key derived from the secret and `purpose`
  (domain separation, so reusing `JWT_SECRET` is safe), `compare_digest`,
  signature checked before expiry. `make_signed_path_dependency(secret=,
  purpose=)` in `api.dependencies` gates a route from the query string;
  failures are `403` `InvalidSignedURLException` (`SIGNED_URL_INVALID`) /
  `ExpiredSignedURLException` (`SIGNED_URL_EXPIRED`). Storage recipe pairs it
  with `download_response(..., request=)`; measured against MinIO.
- **Email** — SMTP via `EmailUtils` + Jinja2 template rendering
  with bundled defaults (`activation.html`, `password_reset.html`)
  shadowable by the project's `template_dir`. **Bulk send (v0.258.0):**
  `send_many()` → `BulkEmailReport` (`delivered`, `permanent`, `transient`,
  each failure a `FailedRecipient` with the SMTP code and text). One
  connection per batch (`batch_size=500`) instead of one per message, at
  most `max_concurrency=32` open at once — the same two defaults the Web
  Push broadcast uses. A recipient's refusal is reported, never raised; only
  the operation failing (host, connection, auth) raises. `5xx` (prune) and
  `4xx` (requeue) land in separate lists, and a refusal with no code is
  filed as transient. Each recipient gets their own message.
  **Login, envelope and TLS (#985, #987):** both paths build the connection
  from one `_connection_options()` and let aiosmtplib log in on connect
  (whenever `username` is set, with `password or ""`). The envelope carries
  bare addresses, so a non-ASCII display name goes RFC 2047 encoded in the
  header and `SMTPUTF8` is needed only for a non-ASCII address.
  `require_tls=True` (`EMAIL_REQUIRE_TLS`) forces STARTTLS and refuses
  before `AUTH` when the server does not advertise it; the production guard
  refuses a non-loopback host with neither `SMTP_USE_SSL` nor
  `EMAIL_REQUIRE_TLS`. Tests: `tests/utils/test_email_transport.py`
  (against `TinySMTP`, which now advertises chosen `EHLO` extensions and
  records every command).
- **WebPush** — `WebPushDispatcher` (`send`/`send_many`, 404/410
  pruning), subscription storage (`BaseWebPushSubscriptionModel` +
  `make_web_push_subscription_model`) + `WebPushSubscriptionService`
  (`subscribe`/`unsubscribe`/`list_for_user`/`notify_user` with
  auto-prune of gone endpoints) + `make_web_push_router` (opt-in
  `/subscribe` + `/unsubscribe`, aligned with `tempest-react-sdk`);
  webhook signatures. **(v0.330.0, #632)** `subscribe` / `register` (and
  `DeviceService` for mobile) never move a device of another account: the
  row is left as it is and the route answers as for a new subscription;
  `transfer_ownership=True` (service and both router factories) is the
  opt-in. Tests: `tests/webpush/test_router_ownership.py`,
  `tests/push/test_router_ownership.py`. **(0.363.0, #776)**
  `WebPushPayloadSchema` mirrors tempest-react-sdk's `PushPayload`
  (top-level `url`, `image`, `require_interaction`/`requireInteraction`,
  `vibrate`, `silent`, `renotify`, `timestamp`, `dir`, `lang`) with typed
  `WebPushActionSchema` buttons (own `url`); `to_json()` is by alias and
  without `None`; a lone `data["url"]` is lifted to `url`. Contract test:
  `tests/webpush/test_payload_contract.py`.
- **Cache** — Redis manager + `@cached`.
- **Queue / tasks** — typed facades hiding FastStream + TaskIQ:
  `MessageBroker` (`.rabbitmq`/`.redis`/`.kafka`/`.nats`, `@mq.on(channel)`
  consumer, channel-first `publish(channel, message)`, `.broker` escape
  hatch) and `TaskQueue` (`.rabbitmq`/`.redis`/`.memory`, `@tq.task` →
  `Task.enqueue`/`.run`, folded `@tq.cron`/`@tq.interval` +
  `start_scheduler`, `tq.broker`/`tq.scheduler` for the CLIs).
  **Scheduler in the web process, with single firing (v0.282.0):**
  `tq.lifespan(scheduler=True)` runs the periodic scheduler inside the
  FastAPI lifespan behind a lease, so scaling the API to N replicas still
  fires each schedule once — `SchedulerLock` (three calls, transport-free)
  + `RedisSchedulerLock` over the lock `redis-py` ships. With no derivable
  lease it refuses at startup rather than firing N times;
  `scheduler="unlocked"` is the typed opt-out for a single replica. A lease
  store that fails or hangs, and a loop that dies, stop the schedule in that
  replica, are logged, and are tried again on the next poll
  (`tests/tasks/test_scheduler_resilience.py`).
  **`TaskQueue.from_settings` (v0.282.0):** transport from the URL scheme,
  result backend from `TASKIQ_RESULT_BACKEND_URL` (which had no consumer),
  in-memory broker for an empty URL, `ValueError` for an unknown scheme.
  `TaskQueue.redis()` now wires a result backend (it left TaskIQ's
  `DummyResultBackend` in place, so reading a result through the facade was
  impossible) and needs the new **`[tasks-redis]`** extra — `taskiq-redis`
  was declared in no extra at all.
  **Worker wiring (#1163, #1171, #1159, #1142):** `TaskQueue.redis` removes
  dead stream consumers (`stale_consumer_idle`), `enable_metrics` can start and
  stop the sink with the worker (`manage_sink=True`, `resources=`),
  `schedule_rollup` registers the latency rollup crons, `enqueue_by_name` is
  also a free function over a raw broker and `QueueBacklogProbe` takes one.
  **`enqueue_by_name` (v0.328.0):** send by registered name without
  importing the task; the worker-side `make_registered_labels_middleware`
  (installed first by every `TaskQueue`) restores the task's labels, so a
  `RetryPolicy` still applies — live test over Redis with two processes
  (`tests/tasks/test_enqueue_by_name_live.py`).
  **Jobs (v0.228.0):** `BaseJobModel` + `JobStore[JobT]` — a row per unit
  of long work so the interface can say queued / running / done / failed,
  with `enqueue`, a conditional-`UPDATE` `claim` (loser gets `None`),
  `succeed`/`fail` that drop the payload, `list_recent`, `reclaim_stale`
  (bounded by `max_attempts`) and `watch()` polling without holding a
  session. **Result columns + redispatch (#459):** `succeed(values=...)` writes
  project columns in the same conditional `UPDATE` as `DONE` (a cancelled
  job gets nothing; `STORE_OWNED_JOB_COLUMNS` refused), `reclaim_stale()`
  returns `ReclaimedJobs` (requeued / failed ids) and
  `redispatch_queued(dispatch, older_than=...)` resends `QUEUED` rows whose
  send was lost. The symmetric half of the outbox: message to publish vs work
  to execute. **Progress (v0.242.0):** `progress` + `stage` columns,
  `report_progress()` as a conditional `UPDATE` that cannot rewind the bar
  or repaint a cancelled job, `list_recent(statuses=...)` for the one
  "queued or running" query, `watch(emit_on=...)` so a bar moves between
  status changes, and `PhasePlan` + `ProgressTracker` — measured phase
  weights interpolated inside the running phase, never filling it, with
  the progress tick doubling as the cancellation check. **Worker lifespan (v0.227.0):** `@tq.on_startup` / `@tq.on_shutdown`
  (zero-argument hooks, sync or async, `scope="worker"|"client"|"both"`,
  worker by default) and `resources=[db, broker]` / `tq.use(...)` over
  the `LifecycleResource` protocol — the worker had no `lifespan`, so
  nothing opened or disposed the pool. **Both
  decorator and class-based styles**: `Consumer` + `@subscribe` +
  `MessageBroker.register` (constructor form takes explicit
  `channel`+`schema`, no magic); `TaskDef` + `@task_method` +
  `TaskQueue.register`. **Class-based publish (v0.208.0):**
  `Publisher[T]` + `MessageBroker.publisher_for` — the symmetric half
  `Consumer` never had. Declares `channel` (`str | QueueSpec`) + `schema`
  as class attributes; `publish` **takes the declared type**, enforces the
  schema on the way out (the consumer is a process away and can only
  reject what already left), and registers a spec's topology so a
  producer-only service still declares the DLX it names. Goes through
  `MessageBroker.publish`, not FastStream's publisher object, so it keeps
  the `message_id` dedup needs and the tracing headers — the raw object
  would look identical and lose both. `Consumer`/`@subscribe`/
  `Subscription` also had `channel: str` while `register` bound
  `str | QueueSpec`, so the class path could not declare topology without
  failing the type checker. **Class-path parity (v0.209.0):** `prefetch`
  is now a named keyword on `subscribe()` and `Consumer.__init__`, plus a
  class attribute covering every binding (a `@subscribe` naming its own
  wins) — `register` translates it into the FastStream `Channel` exactly
  as `on()` does. FastStream has **no** `prefetch` keyword, so the class
  path raised `TypeError` where the decorator worked. Found against a
  real broker and pinned there: `rabbitmqctl list_consumers queue_name
  prefetch_count` reports the caps. The constructor-form `Consumer` also
  forwards `**options` (`exchange=` etc.) — it registered `options={}`
  while `@subscribe` had taken them all along. Same release, task side:
  `@task_method(retry=RetryPolicy(...))` / `TaskDef(retry=)` were
  **silently ignored** — the policy object rode `**options` into a `retry`
  label TaskIQ never reads, so the task never retried and nothing raised
  (a real worker ran the decorator task twice and the class task once).
  `register` now renders it into labels like `task()` does, `retry` is a
  class attribute too, and `TaskDef(**options)` forwards extra labels.
  And the documented `taskiq worker src.tasks:tq.broker` **could not
  start**: the CLI resolves `module:attr` with a plain `getattr`, so every
  dotted form raised `AttributeError` — docs now bind `broker = tq.broker`
  first. **Cron without syntax**: `CronEnum`/`CronOffsetEnum`
  (`BRASILIA` etc.)/`WeekdayEnum` enums + `daily`/`weekdays`/`every_n_minutes`/
  `weekly`/`monthly`/… builders (dependency-free). `AsyncBrokerManager`
  renamed to **`AsyncQueueManager`** (v0.94.0; old alias kept); legacy
  `AsyncTaskBrokerManager`/`AsyncTaskScheduler` kept. Outbox
  (`BaseOutboxModel`/`OutboxRelay`/`save_with_outbox`) plugs its `publish`
  into `MessageBroker.publish`. **Task reliability + observability (v0.157.0):**
  `RetryPolicy` + `TaskQueue.enable_retries` (TaskIQ `SimpleRetryMiddleware`),
  `DeadLetter`/`DeadLetterSink` + `TaskQueue.dead_letter` (terminal-failure
  routing, backend-agnostic; `make_dead_letter_middleware`), `TaskMetrics` +
  `TaskQueue.enable_metrics` (`tasks_runs_total`/`tasks_duration_seconds` on the
  shared Prometheus registry). Opt-in middleware, imports without `[tasks]`.
  **Dead-letter panel (v0.158.0):** `BaseDeadLetterModel`/`make_dead_letter_model`
  + `DbDeadLetterSink` (persist terminal failures) + `make_dead_letter_admin_model`
  (read-mostly `AdminModel` + `make_requeue_action`) + `task_inventory`
  (`TaskInfo` per registered task). No live queue introspection (TaskIQ exposes
  none) — shows persisted failures + declared task set.
- **Envelope único de erro, inclusive no 429 (v0.256.0)** — o
  `RateLimitMiddleware` respondia `text/plain`, contradizendo o
  `ErrorResponseSchema` que o `error_responses()` publica para o mesmo status.
  Agora emite `{detail, code, details}` como todo handler, com `error_code`
  configurável (default lido de `TooManyRequestsException.code`) e
  `retry_after_seconds`/`limit` em `details`. `BodySizeLimitMiddleware` já
  emitia o envelope; `Idempotency`/`ResponseCache` não emitem corpo de erro
  próprio.
- **Redis handle para wiring no import (v0.256.0)** —
  `AsyncRedisManager.client_proxy`, handle estável que resolve o client vivo
  a cada comando. Existe porque os dois ciclos de vida não se encaixam:
  `add_middleware` roda no import e `connect()` roda no lifespan, então
  `manager.client` levanta na hora de construir qualquer store Redis do SDK
  (`RedisRateLimitStore`, `RedisQuotaStore`, `RedisSessionStore`,
  `RedisIdempotencyStore`, `RedisResponseCacheStore`,
  `RedisFeatureFlagBackend`, `RedisWebAuthnChallengeStore` — todos recebem
  client pronto, nenhum aceita factory). Adiantar a construção não bastava:
  `disconnect()` descarta o client e o `connect()` seguinte cria outro.
- **BR validators** — CPF/CNPJ/CEP/phone, with `*Field` Pydantic types
  (`CPFField`/`CNPJField`/`CPFOrCNPJField`/`PhoneBRField`/`CEPField`;
  pre-0.76 unsuffixed names kept as deprecated aliases). **PIX keys**
  (v0.95.0): `PixKeyField` validates+normalizes any of the 5 BACEN key
  types (CPF/CNPJ/email/E.164 phone/random UUID); `PixKeyType` +
  `detect_pix_key_type`/`is_valid_pix_key`/`normalize_pix_key`.
  **Celular (v0.256.0):** `is_valid_phone_br` aceita fixo de propósito, e
  quem usa o telefone como canal de entrega (WhatsApp/SMS/OTP) tem
  `is_valid_mobile_phone_br`, `normalize_mobile_phone_br` (sempre os 11
  dígitos nacionais, ao contrário de `normalize_phone_br`),
  `MobilePhoneBRField` e `parse_phone_br` -> `PhoneNumberBR`
  (DDD/número/`is_mobile`/E.164, `None` no que a ANATEL não atribui).
- **BR localities** — `UFEnum` (StrEnum, 27 siglas) + `RegionEnum`
  (5 macro-regiões IBGE), `StateBR`/`CityBR` schemas, offline
  dataset of 27 states + 5606 municipalities (IBGE-derived,
  DF as 36 administrative regions), `list_states`/`get_state`/
  `cities_by_uf`/`states_by_region`, `is_valid_uf`/`normalize_uf`,
  `is_valid_city`/`normalize_city` (accent/case-insensitive),
  `UFField`/`CityNameField`, plus `ChoiceBR` + `uf_choices`/
  `region_choices`/`city_choices` (frontend `<select>` choices).
- **Rate limit** — `RateLimitMiddleware` (sliding window) with
  pluggable store (`MemoryRateLimitStore` / `RedisRateLimitStore`,
  atomic Lua) and per-principal key extractors (`key_by_ip`,
  `key_by_jwt_subject`, `key_by_jwt_claim`, `key_by_header`).
- **i18n error envelopes** — `MessageCatalog` +
  `default_message_catalog` (PT-BR + EN), `parse_accept_language`,
  `AppException.message_key` / `message_params`,
  `register_exception_handlers(..., catalog=..., default_locale=...)`.
- **Cache invalidation** — `@cached(namespace=..., tags=...)` +
  `CacheInvalidator` (`invalidate_namespace` / `invalidate_tag` /
  `invalidate_tags` / `invalidate_keys`).
- **Feature flags** — `tempest_fastapi_sdk.flags`: `FeatureFlags`
  over `Memory` / `Env` / `Redis` / `Composite` backends +
  `make_flag_dependency` route guard.
- **Audit trail** — `BaseAuditLogModel` + `AuditActionEnum`,
  `snapshot_model` / `diff_snapshots`, `BaseRepository` opt-in
  (`audit_model=...` + `add_audited` / `update_audited` /
  `delete_audited`, same-tx). Opt-in `AuditRequestMixin` (`event`
  indexed, `ip`, `user_agent` columns) + `AuditRequestContext.from_request`
  + `record_event` / `for_event` for events without a mutation +
  `actor_id=` for a consumer-declared author FK (#458).
- **Admin panel** — Jinja + HTMX (`AdminSite`, `AdminModel`,
  `make_admin_router`), typed theming via `AdminTheme` (colors /
  logo / favicon / font / radius / footer / dark mode /
  `custom_css_url`, injected as `:root` overrides), custom bulk actions
  (`@admin_action` + `AdminModel(actions=[...])`, `AdminActionContext` /
  `AdminActionResult`), file/image upload fields (`AdminModel(
  upload_fields=[...], upload_storage=...)`), rich list filters
  (bool/enum/FK select, date-range, text — auto by column type).
  HTMX comes from the SDK's own bundle at `{prefix}/_ssr/htmx.js`
  (`make_htmx_router`, no session, no CDN — #433); the SQL console is
  styled by `tempest-admin-sql*` rules in `admin.css` (#438).
- **OpenAPI codegen (v0.161.0)** — `tempest_fastapi_sdk.openapi` +
  `tempest openapi-client <spec>`: generates Pydantic schemas **and** a
  typed HTTP client from a third party's OpenAPI 3 spec into
  `<src|app>/integrations/<name>/`. Every `Field` carries the spec's
  `title`/`description`/`examples` (the module doubles as the
  integration's docs); Python names + wire-name `alias` +
  `populate_by_name`; reserved words resolved; optional collections
  default to `[]`; enums → `BaseStrEnum`/`BaseIntEnum`; `allOf`
  flattened; recursion via `model_rebuild()`. Client takes an injected
  `HTTPClient` (so retry/breaker/creds stay with the caller, and
  `httpx.MockTransport` tests it offline). Emitted code passes
  `ruff check` + `ruff format --check` **before** the format pass
  (asserted against raw output), and an unchanged spec regenerates
  byte-identically. Unrepresentable constructs (`not`, external `$ref`,
  Swagger 2.0, non-JSON bodies, header params) → a line in the command
  summary stating what was done instead **plus** an
  `# openapi: unsupported` comment above the affected field/method/
  parameter (v0.212.0) — never a silent wrong schema. YAML needs
  `[openapi]` (pyyaml); JSON needs nothing.
  **Runtime target (#1235):** `--runtime common` (`ClientRuntimeEnum`, also on
  `tempest asyncapi-client`) makes the generated package import `HTTPClient`,
  `form_encode`, `BaseSchema` and the base enums from `tempest-common` instead
  of the SDK, for a package that must not depend on it. The table of modules is
  `openapi/runtime.py`; `tests/openapi/test_runtime_target.py` compares both
  runtimes over the vendored provider specs.
  **Hostile text + wrong names (v0.211.0):** the spec's own prose used to
  break the generated package — text was interpolated **raw** into a
  double-quoted literal behind a guard (`"'" in repr(value)`) that matches
  `repr`'s delimiter rather than an apostrophe, so every quote-free string
  took that path (a YAML block scalar emitted an unterminated literal; `\b`
  changed value in silence). `openapi/source.py` now owns literal writing
  for both emitters and **mirrors `ruff format`**: quotes normalized by
  escape count (single when the text has more `"` than `'`), long text split
  into **two or more** adjacent literals (a lone parenthesized one is joined
  straight back), `r"""` for prose carrying a backslash, enum member names
  capped (the name derives from the value and `ruff format` breaks no
  assignment target; the value is never truncated). Names: `Transaction2` not
  `Transaction_2` (`N801`), `field_2fa` not `_2fa` (a leading underscore makes
  it a Pydantic **private** attribute, so the field vanishes). Paths are
  reconciled with the template — undeclared placeholder synthesized as a
  required `str` (the path is an f-string; skipping it leaves an undefined
  name), uninterpolated parameter dropped, order taken from the template.
  Pinned in `tests/openapi/test_hostile_spec.py`, generated with
  `run_format=False` **on purpose**: the command's own `ruff --fix` pass was
  hiding three of these.
  **Line budget vs. synthesized names (v0.213.0):** generating against the
  **real** OpenPix spec (847 KB, 358 schemas) gave 12 `E501`, 8 surviving
  `ruff format` — the hostile suite missed them because they need long
  *names*, and the ones that overrun are the names the generator builds
  itself. The `name: Annotation = Field(` head was never measured; when it
  overruns `ruff format` re-indents the arguments one level deeper, so every
  pre-split string came out at 92. The emitter now mirrors ruff's shape order
  (head / wrapped assignment at 12 / broken annotation at 8, and *inside the
  brackets* for a whole subscript). v0.211.0's forced `minimum=2` split was
  **wrong** — ruff joins a lone parenthesized literal back only when the
  collapsed line fits, which is a line never split, so forcing a second piece
  made ruff rejoin them; splits are now exactly as deep as the budget needs.
  Also: long `examples` lists explode (key prefix **measured**, not glued on),
  `return _validate(...)` is measured, and `MAX_CLASS_NAME = 55` caps
  synthesized names — bound by the docstring `Attributes:` entry, not the
  `class` statement (6 of 358 truncated on OpenPix, no new collision).
  **Stated limit:** a long field name next to a single-identifier annotation
  has no formatting that fits; only shorter names help.
  **Docs-audit fixes (v0.212.0):** the recipe had promised an
  `# openapi: unsupported` marker for several releases while the package
  emitted **zero** of them, and the CLI summary header hardcoded
  `(rendered as Any, marked in the output)`, false for every skipped /
  ignored / synthesized note. The marker now exists — `_Parser.capture()`
  attributes each note to the field, parameter or operation that raised it
  (`FieldIR`/`ParameterIR`/`OperationIR.unsupported`), and the emitters write
  it **above** the line, never trailing, so a long reason wraps instead of
  overrunning and `ruff format` has nothing to move. Sinks de-duplicate
  independently of the summary: the summary must not repeat itself, but two
  fields hitting the same gap both need marking. The header now states that
  each line says what was generated instead. Found by auditing the docs
  against the code — no test catches prose promising a feature.
- **Bundled integrations (v0.215.0)** — `tempest_fastapi_sdk.integrations.<kind>.<provider>`,
  grouped by **what the provider does**, not by vendor. **`integrations.payment.openpix`**
  ships the *whole* OpenPix API: 358 schemas + 105 operations generated from the
  spec pinned at `vendor/openpix-openapi.json` and **checked in**, so no service
  runs the generator. `scripts/regen_openpix.py` (`make openpix-regen`) is the
  only way to produce them and a **drift test fails on any hand edit**;
  `--name open_pix` is what yields `OpenPixClient` (not `Openpix…`), fed in at
  generation so byte-identity holds. **Lazy via PEP 562** — ~11 ms to import the
  subpackage, ~150 ms on the first generated name (Python 3.11, parent package
  already imported); a subprocess test asserts
  `…openpix.schemas` stays out of `sys.modules` on import. The vendored spec is
  build-time only, outside the wheel. Hand-written half: `OpenPixEnvironmentEnum`
  (production/sandbox are different domains), `to_cents`/`reais_to_cents`/
  `cents_to_reais` (spec says *"Value in cents"* then types it `number`;
  `to_cents` **refuses a fraction**, `reais_to_cents` rounds half-up unlike
  built-in `round`), `OpenPixEventEnum` (28 events, `OPENPIX:` prefix **not**
  uniform, pinned by test), and `make_openpix_webhook_dependency()`.
  `OpenPixWebhookEvent` is a frozen **dataclass** — `BaseSchema`'s
  `use_enum_values=True` would make `event.event is OpenPixEventEnum.X` **silently
  false on every delivery**. Unknown event and non-JSON-but-verified body stay
  200 on purpose. **Key is RSA-1024** (verified on load): proves origin, does
  **not** authorize moving money — re-read the charge, keep the handler
  idempotent. Verifying needs `cryptography` (extra `[webpush]` or direct);
  the module imports without it and fails at `verify()`, so the recipe says so.
  **BREAKING in v0.215.0:** was `tempest_fastapi_sdk.openpix` in v0.214.0, no
  shim (the old path lived hours). **v0.233.0** raised it to **373 schemas**
  and fixed two defects that had shipped since v0.214.0: a component whose top
  level is `oneOf` became a class with **no fields**, and `extra="ignore"` then
  dropped the caller's data (a charge went out with `"customer": {}`, no error
  anywhere), while `allOf: [<oneOf>, {flag}]` collapsed the payment body to the
  `autoApprove` flag alone. Untitled object variants now merge into one model
  (required = intersection); titled ones become a class each under a union
  alias. The package's `__all__` is now **generated** and lists every schema —
  measured with basedpyright, the `TYPE_CHECKING` wildcard made names visible
  but not re-exported, so consumers got *"X is not exported from module"* (mypy
  accepted it either way). Recipes: `docs/recipes/openpix.md` (architecture,
  charge, webhook + API read-back, reconciliation, refunds) and
  `docs/recipes/openpix-subscriptions.md` (plans live in your database,
  `RECURRENT` vs `PIX_RECURRING`, instalments, cancellation). **v0.234.0**
  fixed the third defect of the same family, found by type-checking the
  published wheel: every aliased field used `Field(alias=...)`, which renames
  the parameter in the synthesized `__init__`, so pyright rejected
  `ChargePayload(correlation_id=...)` and demanded the wire spelling. The wire
  name is now written as `validation_alias` + `serialization_alias`
  (`tests/test_alias_guard.py` keeps `alias=` from returning), which leaves
  runtime untouched and clears both basedpyright and mypy.
- **Fakes das costuras de terceiro (v0.253.0, `tempest_fastapi_sdk.testing.fakes`)** —
  `FakePixProvider`, `FakeTextBackend`, `FakeModerationBackend`,
  `FakePushDispatcher`, `FakeEmailUtils`, `FakeGeocodingBackend`,
  `FakeRoutingBackend`, `FakeWebSearchBackend`: um substituto por costura, sem
  credencial e sem rede, para rodar o serviço local e para asserção em teste.
  **Dirigíveis**, e é isso que os separa de mock: guardam estado e deixam o
  teste movê-lo (`advance(id, status)` chega a `PAID` e `CHARGED_BACK` sem
  ninguém escanear QR nem abrir disputa; `flag`, `add_place`, `add_route`,
  `add_results`, `queue`), e `fail_next(erro)` alcança o ramo que falha com a
  exceção que o cliente real levanta. O que aconteceu fica inspecionável
  (`calls`, `outbox`, `sent`, `prompts`, `charges`, `queries`). `FakeEmailUtils`
  é **subclasse** de `EmailUtils`, não implementação de protocolo, porque
  `UserAuthService` é tipado contra a classe concreta — só o `send` é
  substituído, `render_template` continua o real. `FakeRoutingBackend` delega a
  `estimate_travel` em vez de inventar aritmética. Resolução lazy (PEP 562):
  pedir o fake de Pix não importa genai, push nem geo. Guard em
  `tests/testing/test_fakes_contract.py` compara assinatura por
  `inspect.signature`, exige `async` onde a costura é `async`, e falha quando um
  fake novo entra sem cobertura.
  O `FakeObjectStorageClient` serve download pelo `object_download_response`
  (com `chunk_size` e `Range`) desde a #757; `tests/storage/test_download_contract.py`
  roda o download contra MinIO, disco local e o fake, e
  `tests/test_storage_client_signature_guard.py` confere que os três clientes
  aceitam toda chamada de `DownloadableStore`, `SubjectStorageClient` e
  `AdminStorageClient`.
- **Helpers de banco de teste (`tempest_fastapi_sdk.testing`)** —
  `create_test_engine`, `create_test_session_factory`, `init_test_metadata`,
  `drop_test_metadata`, `make_test_database` e `make_test_session` (#450,
  v0.309.0: renomeados de `test_database` / `test_session`, que o pytest
  coletava como teste fantasma em quem os importava; os nomes antigos ficam
  como alias deprecado com `__test__ = False`). Guard:
  `tests/testing/test_database.py::test_consumer_suite_collects_no_phantom_test`.
- **CLI** — `tempest new` (scaffolds layered service +
  docker-compose + multi-stage uv `Dockerfile`/`.dockerignore`),
  `tempest generate --docker` (regen compose) / `--dockerfile`
  (regen Dockerfile + .dockerignore) / `--src` (extra source layers),
  `tempest db init/revision/upgrade/downgrade/current/history/seed`
  (**settings resolution unified in v0.281.0 and v0.313.0**: one shared
  discovery (`utils._settings_discovery`) finds the settings by *type* — any
  `pydantic_settings.BaseSettings` instance — under `src` **or** `app`, *or*
  the result of the documented zero-arg factory (`get_settings()`, or any
  callable annotated to return `BaseSettings`), instead of demanding the name
  `settings`; `.env` is read when the environment has nothing; and a failed
  import reports its cause on stderr instead of vanishing into
  `except Exception: return None`. The same discovery backs the generated
  `env.py`, `tempest doctor` and `tempest user`; `tempest doctor` **fails**
  rather than skips when `core/settings.py` exists but yields nothing),
  `tempest user create [--admin] [--set col=value] / list / promote /
  revoke / set-password` (**`--set` (v0.240.0)** seeds the columns a
  concrete `UserModel` adds: validated against the mapped columns,
  converted to the column type, `email`/`hashed_password`/`is_admin`
  refused in favor of their own flags; a required column with no default
  is prompted for on a TTY and is an exit-2 error without one;
  **`set-password` (v0.293.0)** replaces an existing user's password and
  revokes their DB-backed refresh tokens in the same transaction by
  default, and both it and `create` validate the plaintext with
  `check_password_policy` against the project's own `AUTH_PASSWORD_*`
  settings),
  `tempest secrets generate/init/rotate/vapid` (**v0.294.0**: `generate`
  prints without writing, `init` fills only missing/empty/`change-me`
  keys and is idempotent, `vapid` mints the Web Push P-256 pair and
  refuses to replace one without `--force`),
  `tempest model analyze/bench/optimize/quantize/export-ort/hardware/
  pull/cache-list/cache-rm`,
  `tempest pdf list/schema/render`,
  **Operating an existing service (v0.294.0)** — `tempest routes` (every
  effective route, mounted routers expanded via
  `fastapi.routing.iter_route_contexts`, schema-excluded routes listed
  with their guards), `tempest openapi-export [--check]` (this service's
  own document; `--check` names the operations added/removed/changed),
  `tempest db check` (Alembic autogenerate drift, exit 1),
  `tempest serve` / `tempest shell` (uvicorn with the project's
  resolution; async REPL with settings, the project's own models and an
  open session, top-level `await` on that session's loop),
  `tempest doctor` (real connections to database/Redis/RabbitMQ/SMTP/
  MinIO plus the check registry; unconfigured reads `skip`, and a mixin
  default counts as unconfigured),
  `tempest user show/activate/deactivate/sessions/delete` (hash
  redacted; deactivate and delete take the refresh tokens with them),
  `tempest flags list/get/enable/disable` (`unset` is exit 1, distinct
  from a stored `off`), `tempest cache ping/stats/flush`
  (`--all` is FLUSHDB and demands `--yes`), `tempest email test`,
  `tempest storage check/ls/put/get/presign/rm` (presign reports which
  host it signed for), `tempest queue publish/handlers`,
  `tempest tasks list/run`, `tempest integrations list/verify`
  (cheapest authenticated read per provider, with a guard on the table),
  `tempest agents tools/run` (exit follows `AgentRun.succeeded`),
  plus quality gates (`lint`, `fix`, `format`, `fmt-check`, `type`,
  `test`, `check`), `openapi-errors`, `openapi-client`, `permissions`.
  **`tempest pr-prompt` (v0.210.0)** — builds the prompt that makes an AI
  fill this branch's PR description: the repository's own PR template
  (`.github/pull_request_template.md` and the other conventional
  spellings; `--template` overrides, bundled PT-BR/EN-US fallback), the
  rules that stop the model from returning the placeholders, and the
  branch context. Prompt on stdout (`| claude -p`), diagnostics on
  stderr, `--out` writes a file. Diffs are `base...head` — the merge-base
  diff the forge shows, since two dots would attribute the base's own
  commits to the PR; excerpts go **most-changed first** (`--max-files`
  spent alphabetically never reaches the file the PR is about); and every
  bound is stated **inside** the prompt, cutting on line boundaries.
  Commits and the changed-file list are **never** bounded — only the
  patch excerpts are, and `--full` lifts both bounds (refusing to sit
  next to an explicit `--max-files` / `--max-chars` instead of
  overriding it in silence).
  Missing base falls back to `origin/<base>`; an empty comparison exits
  `1`. Recipe: `docs/recipes/cli.md`.
  **`tempest bundle-route` (v0.345.0, #700)** — one route's code as
  markdown for an AI chat: the route is resolved on the live app (same
  expansion as `tempest routes`), its endpoint and whole `Depends` tree
  are the starting points, and the project's code is followed statically
  with `ast`, per symbol, through the re-exporting `__init__.py` files
  (following whole modules would pull every domain in). Whole files,
  ordered router → dependencies → controllers → services → repositories
  → models → schemas → core → other; only `.py` under the project's own
  packages, never `.env`/stdlib/`site-packages`/`.venv`/the SDK.
  Ambiguous path exits `2` listing the methods, unknown route exits `1`
  with close matches; `--output`, `--max-depth`, `--app`. Recipe:
  `docs/recipes/cli.md`.

- **Quality gate lives in `tempest-cli` (v0.226.0)** — `lint` / `fix` /
  `format` / `fmt-check` / `type` / `test` / `check` / `pr-prompt` moved
  to a framework-agnostic package (runtime deps: `typer` and `ruff`). The
  SDK's `[cli]` extra (since v0.308.0; a base dependency before) brings it,
  and the SDK mounts the same commands via
  `tempest_cli.main.register_commands(app)`, so `tempest check` is
  unchanged and there is a single implementation. `[tool.tempest]` is now
  read per owner: `typing_strictness` by the gate, `commands` by the SDK
  (`load_project_commands()`); `TempestConfig` no longer carries
  `commands`. `tempest_fastapi_sdk.cli.lint` / `.pr_prompt` remain as
  re-exports. Reason, measured: reaching those commands here cost 38.7 MB
  of dependencies and ~0.5 s of import per invocation. Floor
  `tempest-cli>=0.5.1` (0.315.0): `tempest fix` reports on the formatted
  file, shortens long comments and plain strings under an AST-identity
  check, and names the `E501` it cannot fix. Recipe: `docs/recipes/cli.md`.
  `tempest-cli>=0.8.0` (v1.3.0): `tempest fix` also wraps long docstring
  lines by word (Google-style continuation indent, AST of non-docstring code
  identical, same words in the same order), reports what it cannot wrap as
  `[docstring]` with the reason, and adds `-> None` to an `__init__` that
  `ANN204` flags without `--unsafe`. Recipe: `docs/recipes/cli/quality.md`.

The whole Tier S / Tier A / Tier B backlog that used to live here is
**shipped**, and so is the five-item next-version plan that followed it
(rate-limit per principal, i18n error envelopes, `@cached`
tag/namespace invalidation, feature flags, audit trail — all landed in
v0.54.0–v0.58.0). The covers list above is the source of truth; don't
re-plan finished work.

### Next-version plan

**Theme: Admin panel — close the gap vs Django Admin / Laravel Nova /
SQLAdmin.** The current admin is a complete Phase-1 surface (list /
detail / CRUD, ILIKE search, boolean-only filters, sort, offset
pagination, CSV/JSON export, bulk activate/deactivate/delete, TOTP MFA,
audit stamps, 8 fixed widgets, FK `<select>` capped at 1000 rows).
Competitor admins go further; several of those gaps map to **engines
the SDK already ships but the admin does not surface** — so the work is
mostly wiring, not greenfield.

Build in tiers. Ship each item, document it (same-commit docs rule),
then move it up to the covers list.

**Shipped — `AdminTheme` (v0.72.0).** Typed appearance overrides
(colors / logo / favicon / font / radius / footer / dark mode /
`custom_css_url`) injected as `:root` CSS-variable overrides via
`AdminSite(theme=...)`. This is the "beautiful + typed customization"
foundation the user asked for first; the functional Tier 1 items below
inherit the look for free. Now in the covers list.

**Shipped — custom actions (v0.84.0).** `@admin_action` decorator +
`AdminModel(actions=[...])` + `AdminActionContext`/`AdminActionResult`;
custom entries render in the bulk dropdown (namespaced `custom:<name>`),
run on the checked rows, and flash a banner on the list view. Now in the
covers list.

**Shipped — file / image upload field (v0.85.0).** `AdminModel(
upload_fields=[...], upload_storage=...)` renders String columns as file
inputs, streams the upload to `LocalUploadStorage` / `MinIOUploadStorage`,
and stores the returned key. Now in the covers list.

**Shipped — rich filters (v0.86.0).** `list_filter` fields auto-pick a
widget by column type: bool / enum / FK → select, date/datetime →
inclusive date-range (two inputs → `__gte`/`__lte`), other → text.
Now in the covers list.

**Shipped — the whole Tier 1/2/3 backlog is done** (verified 2026-07-24):

1. **Audit history viewer** — per-row change timeline in the detail view
   wired to `AdminModel(audit_model=...)` + `_format_audit_changes`
   (`BaseAuditLogModel`); template renders the `history` timeline.
2. **Autocomplete FK fields** — HTMX-backed FK inputs (`FieldRef`), past
   the plain-`<select>` cap.
3. **Inlines / nested relations** — `Inline` (edit child rows in the
   parent's detail/edit view).
4. **Dashboard business metrics / charts** — `MetricCard` +
   `MetricValue` / `MetricTrend` / `MetricPartition`
   (`AdminSite(dashboard_cards=[...])`), distinct from the system panel.
5. **RBAC granular** — `AdminPermissionEnum` + `AdminAccessPolicy` (per-model /
   per-action), beyond `is_admin` + `can_create`/`can_edit`/`can_delete`.
6. **CSV import** — `AdminModel(can_import=True)` + the CSV import page /
   bulk-create endpoint (counterpart to the export).
7. **Lenses** — `Lens` (saved alternate views / queries per model).

All the above are in the covers list / admin recipe. Origin: competitor gap
analysis (Django Admin, Laravel Nova, SQLAdmin, Starlette-Admin) run
2026-06-26.

**Admin backlog: empty.** No queued admin work — pick the next theme from
business need, not from a stale list. Keep this honest, not aspirational.

## Issues do consumidor, v0.284.0 (2026-09-03)

Quatro issues do `alofans-api`, todas entregues:

1. **#264 — `cron_offset`.** `normalize_cron_offset` / `normalize_schedule`
   em `tasks/cron.py`, aplicados nos cinco caminhos que podem carregar
   offset. `TaskTrigger` + `ScheduledTask.triggers` + coluna `Schedule` no
   painel de admin. Guard: `test_schedule_projection_guard`.
2. **#265 — footprint do result backend.** `result_ttl_seconds` (default
   86400) e `result_prefix` (`tempest:results`) em `TaskQueue.redis` e
   `_attach_redis_results`; `TASKIQ_STORE_RESULTS` e
   `TASKIQ_RESULT_TTL_SECONDS` no `TaskIQSettings`; `from_settings` aceita
   os três como override. Guard: `test_settings_passthrough_guard`.
3. **#266 — o 422 no envelope.** `make_validation_exception_handler` +
   `envelope_validation_errors` + as 104 traduções PT-BR de
   `pydantic_core.ErrorType` sob `VALIDATION.` +
   `describe_validation_envelope` reescrevendo o schema. Guard:
   `test_pydantic_error_types_guard`.
4. **#267 — seams de 5xx.** `logger=` e `on_server_error=` em
   `register_exception_handlers` e nas três factories públicas.

Fora de escopo, medido e registrado: outros quatro caminhos de 4xx
respondem sem `code` e sem localização — `HTTPException` 4xx cru, o 401 de
dependência de segurança, rota inexistente e método errado.

## Pendências da 0.284.0, fechadas na 0.285.0 (2026-09-03)

As duas que a 0.284.0 registrou como fora de escopo:

1. **Todo 4xx no envelope** — `envelope_client_errors` (superconjunto de
   `envelope_validation_errors`) + `_STATUS_ERROR_CODES` declarado + a
   regra que preserva mensagem escrita pelo caller e localiza só a phrase
   do framework. Guard: a checagem de catálogo no
   `test_i18n_coverage_guard`.
2. **`.playwright-mcp/` fora do sdist** — `.gitignore` + destrack, e o
   guard que faltava: `test_sdist_payload`.

Mais um defeito achado no caminho: o `test_docs_type_guard` reportava zero
achados sob `FORCE_COLOR`, com 230 dos 233 casos passando por vacuidade.

Fora de escopo, registrado: o SDK não tem exceção para 400 nem para 405,
então esses dois status respondem `HTTP_<status>` sem tradução. Criar as
classes é decisão separada.

## Issues do consumidor, v0.286.0 (2026-09-05)

Três issues, e a primeira cresceu ao ser medida.

1. **Stream não é drenado** (#269) — `is_unbounded_stream` em
   `api/middlewares/_streaming.py`, ligado em `ResponseCacheMiddleware`
   **e** em `IdempotencyMiddleware`. A issue relatava só o primeiro; o
   segundo drena sem lista de isenção nenhuma e pendurava
   `POST /generate/stream` com `Idempotency-Key`. Guards:
   `tests/api/test_streaming_passthrough.py`, cada um provado disparando
   com `TimeoutError` quando a checagem é removida.

2. **`exempt_paths` converge para igualdade** (#269, segunda metade) —
   `PathExemption` em `api/middlewares/_exempt.py`, usada pelos cinco
   middlewares que aceitam isenção; `exempt_prefixes` é o nome novo do
   casamento por prefixo. Muda `AccessLogMiddleware` e
   `HoneypotBanMiddleware`, que eram prefixo. Guard:
   `tests/api/test_middleware_exempt_semantics.py`, incluindo o
   estrutural que recusa um sexto middleware com implementação própria.

3. **Composição de grafo** (#268) — `fuse_detect_classify` em
   `modelops` (`[modelops-compose]`), `DetectClassify` +
   `DetectClassifySchema` + `to_detect_classify_schemas` em `vision`
   (`[vision]`). Os dois são re-export lazy do `ort-vision-sdk`; nada
   novo entra na resolução, porque o SDK já declarava
   `ort-vision-sdk>=0.8.0` e `onnx>=1.22.0`.

4. **`x-mp-sdk-coverage` cruzado** (#259) — `SDK_COVERAGE_*` em
   `scripts/mercadopago_overlay.py` e `report_sdk_coverage` no
   `mercadopago_diff`. **Não substituiu** `OFFICIAL_SDK_CALLS`, que era a
   proposta: 5 das 44 operações que a anotação marca `python` não são
   chamadas pelo SDK 3.5.0 do provedor. Guard offline:
   `tests/integrations/payment/mercado_pago/test_sdk_coverage.py`.

Fora de escopo, registrado: `IdempotencyMiddleware` continua sem
`exempt_paths`/`exempt_prefixes`. A guarda de stream removeu a razão que
tinha para precisar de uma, e adicionar os dois argumentos lá é decisão
separada — seriam seis middlewares na convenção, não cinco.

## Integração de mensageria, v0.287.0 (2026-09-06)

### AsyncAPI: cliente de WebSocket gerado

`tempest_fastapi_sdk/asyncapi/` lê um documento AsyncAPI 3.0 e emite um
cliente de socket tipado — o contraparte do `openapi/` para a superfície que
o OpenAPI não descreve. Comando: `tempest asyncapi-client`. Frames em duas
uniões tagueadas (envia / recebe), despacho por discriminante, e `websockets`
do extra `[websocket]` já existente — nenhuma dependência nova.

A direção é invertida uma vez, no parser: o `action` do AsyncAPI é do ponto de
vista de quem publicou o documento. O loader recusa documento sem
`x-tempest-perspective`, porque uma inversão errada é invisível — o cliente
compila e manda o que deveria escutar.

Primeira integração gerada: `integrations/messaging/zap_ws`, de
`vendor/zap-asyncapi.yaml`, com drift test. O documento vem do
`tempest-express-sdk` 0.32.0, que ganhou o `createAsyncApiRegistry` para
emiti-lo.

Namespace novo `integrations/messaging/`, primeiro provedor `zap` — o
gateway de WhatsApp da casa. 40 schemas, 34 operações, gerado de
`vendor/zap-openapi.yaml` por `scripts/regen_zap.py` e commitado, com
drift test em `tests/integrations/messaging/zap/`.

Diferente do OpenPix e do Mercado Pago em um ponto estrutural: **não há
URL pública canônica** para a especificação. Ela é nossa e é servida de
onde o gateway estiver, então `make zap-fetch` lê de `ZAP_OPENAPI_URL`
(default `http://127.0.0.1:3000`), o arquivo vendorizado é a autoridade, e
o `SPEC_SHA256` registra de quais bytes este checkout gerou — não quais
bytes um provedor serve.

Junto vieram dois consertos no gerador. Ele escolhia entre dois corpos de
sucesso em silêncio (`tests/openapi/test_divergent_success.py`); e
descartava corpo de sucesso que não fosse JSON, tipando o método `-> None`
depois de já ter feito a request. Esse segundo shippou em três integrações
— 10 métodos ao todo, entre PDF e XML de fatura do OpenPix, quatro
relatórios do Mercado Pago e as três rotas não-JSON da zap — e agora chega
como `bytes` sem decodificar (`tests/openapi/test_raw_responses.py`).

Fora de escopo, registrado — três coisas que o gateway ainda não declara,
e por isso o pacote não modela:

1. **O webhook de status.** É a metade que diz se a mensagem chegou; a
   spec o descreve em prosa e não declara `webhooks` nem `callbacks`.
   (Fechado na v0.302.0, #374: portado à mão do código do gateway.)
2. **`Retry-After` no `429`.** Dezesseis operações declaram `429` e
   nenhuma resposta do documento declara header nenhum.
3. **Corpo de `/health` e `/ready`.** Medido, os dois respondem JSON com
   estado operacional real; a spec declara as duas sem content, então o
   client as tipa `-> None`.

Cada uma é uma linha na spec do gateway, e nenhuma exige mudança aqui —
`make zap-regen` passa a expor assim que forem declaradas.

**Enums do webhook (#417, v0.304.0).** Todo valor que o consumidor do
webhook comparava como string tem enum: `ZapWebhookEventEnum`,
`ZapInboundMediaTypeEnum`, `ZapOutboundKindEnum` (valores de `ZapStatusCallback.kind`,
que segue `str` para tipo novo do gateway não derrubar o status) e
`ZapJidServerEnum` (servidor do JID), lido por `ZapInboundMessage.from_server`.
Valores fixados por teste contra a fonte (`OutboundKind` do gateway,
`JidServer` do Baileys 7.0.0-rc14). A receita `recipes/zap-inbound` é o
tutorial em quatro passos, até a camada model → repository → service →
controller → router.

## Fuso do painel admin, v0.289.0 (2026-09-10)

### `AdminModel(display_timezone=...)` — o datetime vira widget

A coluna guarda instante e o form renderiza `<input type="datetime-local">`,
que não carrega offset. Sem declarar o fuso, o painel é editor de coluna
crua: medido aqui, `parse_submission` devolve o valor sem `tzinfo`; medido no
consumidor contra Postgres, o asyncpg resolve esse naive no `TZ` do processo,
então num container UTC o operador digita 20:00 e a linha guarda `20:00Z`
([And-All/alofans-api#114](https://github.com/And-All/alofans-api/issues/114)).

Com `display_timezone="America/Sao_Paulo"`, listagem e detail convertem e
mostram o offset, o form pré-preenche a hora local com um hint nomeando a
zona, e o submit grava em UTC. Export CSV/JSON fica em UTC de propósito.

As duas pontas mudam juntas porque converter só na escrita move a linha a
cada save de formulário intocado — o guard é um `POST` real
(`tests/admin/test_display_timezone.py`), verificado por mutação nos dois
lados. Fuso inválido levanta `ValueError` na construção, não no request.

`AdminSite(display_timezone=...)` declara o mesmo fuso para todo model
registrado depois; o model que traz o seu próprio continua com ele.

Consumidor: `alofans-api`, cujo `EventModel.date` era editável no painel sem
nada dizer em que fuso a caixa era lida.

## Quatro issues de consumidor, v0.290.0 (2026-09-11)

### `cursor_paginate` reidrata o valor do cursor (#274)

O cursor é JSON, então o `datetime` da página 1 voltava como string e o
PostgreSQL recusava a comparação inteira na segunda página
(`timestamp with time zone < character varying`). O SQLite não recusava —
paginava errado em silêncio: medido, 7 linhas em páginas de 3 repetiam `r02`
e perdiam `r05`. O valor agora vira o `python_type` da coluna antes do
`WHERE`. Guard mecânico compila no dialeto do asyncpg (roda no `make check`);
guard `docker` percorre as páginas num PostgreSQL real.

Consumidor: `tempest-zap`, que tinha reimplementado ~50 linhas de keyset
próprio para contornar.

### `AppException.field` (#271)

O envelope passa a nomear o input culpado num 4xx que não é 422, emitido só
quando existe — nunca `null`. Declarado no corpo da classe (introspectável,
como o `code`) ou no raise site. Credencial inválida continua sem nomear
campo: seria oráculo de enumeração de conta.

Consumidor: `alofans-api`, que mantinha um handler local só para injetar a
chave com `json.loads` + `JSONResponse` nova.

### `ValidationValueError` (#272)

Os dez `raise ValueError` dos validadores BR carregam código
(`INVALID_CPF_CNPJ`, `INVALID_UF`, …) e o handler de validação resolve
`VALIDATION.<código>` em pt-BR e en-US. Antes o 422 em português trazia a
frase do SDK em inglês dentro do template, e o consumidor só conseguia
traduzir casando substring.

Consumidor: `alofans-api`, cujo `_PT_BR_VALUE_ERRORS` casava substring
ordenada por prefixo mais longo.

### `AdminModel(password_fields=...)` (#275)

Nenhuma subclasse de `BaseUserModel` podia ser criada pelo painel: o form
omitia `hashed_password`, o insert violava o `NOT NULL` e o operador lia
`Conflict creating <Model>`. A caixa agora aceita plaintext e o save hasheia
pelo `set_password` do modelo; no edit, vazio preserva. `PasswordPolicy` e
`check_password_policy` viraram superfície pública (extraídos do
`UserAuthService`), então o painel aplica a mesma política do `signup`.
`password_fields` com `can_import=True` é recusado na construção.

Consumidor: `famachapp-api`, que contornava com `can_create=False` e um
endpoint próprio de provisionamento.

## O chat vira mensageiro, v0.291.0 (2026-09-11)

### As nove peças que faltavam (#273)

O SDK entregava três tabelas com sete colunas somadas, e quem precisava
de um mensageiro reimplementava tudo em volta — o `tempest-zap` ficou com
10 tabelas, 7 repositories, 4 services e 4 routers sobre o que o SDK
nomeava. Agora o módulo cobre reply com stub, recibo por marca d'água,
idempotência de envio, anexo em tabela própria, revogar limpando o body,
reação única por pessoa, preferências por participante, grupo com papéis
e `history_from`, e mensagem de sistema com payload estruturado.

O que vale registrar não é a lista, é o conjunto de decisões que o
módulo passa a tomar uma vez só: watermark em vez de linha por leitor
(200 linhas no total, não por mensagem), `UniqueConstraint(message_id,
user_id)` estreita em vez de larga, `body` limpo de verdade no revoke,
stub de citação que morre com o pai, `client_id` por `(sender_id,
client_id)`, conversa direta idempotente por par, e `message_id` de
anexo **nullable** porque upload e post são duas chamadas.

Referência de desenho: `tempest-zap` (`~/projects/my/tools/tempest-zap`),
que tinha os nove implementados e testados sobre o SDK.

### `UtcDateTime` — o naive do SQLite parava aqui

Medido: mesma linha, mesmo processo, `created_at` aware após o commit e
**naive** após o SELECT no SQLite; `datetime.now(UTC) - row.created_at`
levanta `TypeError`. O PostgreSQL sempre devolveu aware — por isso o
split era invisível, e cada serviço tinha que lembrar do `to_utc` em cada
fronteira de leitura. As 19 colunas do SDK passam pelo tipo novo, com
DDL idêntico nos dois dialetos (sem migration).

Duas armadilhas do `TypeDecorator` que o guard fixa: `python_type`
levanta `NotImplementedError` se não for declarado (o widget de datetime
do admin cairia para texto), e `impl = TIMESTAMP` (a classe) faz
`impl_instance.timezone` responder `False` num tipo que é sempre aware —
tem que ser a instância.

### Upload: assinatura desconhecida ≠ contradição

`verify_magic_bytes=True` recusava tudo sem assinatura, e texto não tem
assinatura — um chat não conseguia anexar `.csv`.
`require_known_signature=False` recusa só a contradição, com
`SNIFFABLE_MIMETYPES` decidindo qual é qual. E `hasher=` fecha a outra
ponta: o `content_validator` vê só o primeiro chunk, então acumular
SHA-256 nele grava o digest do primeiro chunk parecendo o do arquivo.

### Enum em schema é `str`-based, e agora tem guard

`use_enum_values=True` guarda o **valor**. Com `StrEnum` só o `is`
falha; com `Enum` comum **até `==` falha** — as duas formas passam no
type-checker e nunca entram no branch. `tests/test_enum_schema_guard.py`
varre os schemas do pacote e recusa enum não-`str`.

### O scaffold traz `src/db/configs/names.py`

A convenção já estava na página de arquitetura — marcada como opcional —
e o projeto nascia sem o arquivo, então cada serviço reinventava ou
escrevia o nome da tabela duas vezes (no `__tablename__` e na string de
cada FK). O `tempest new` passa a escrever o módulo (só strings, sem
import do projeto, para nunca entrar num ciclo), o `UserModel` gerado lê
`USER_TABLE_NAME`, e a receita de sete passos do `CLAUDE.md` do projeto
começa por adicionar o nome ali.

Efeito colateral que valeu mais que a feature: os blocos da receita
passaram a declarar o caminho do arquivo na primeira linha, porque o
teste que materializa o `CLAUDE.md` os localizava **por posição** —
acrescentar um passo reescrevia em silêncio o arquivo errado no projeto
sob teste.

## O filtro `None` vira `IS NULL`, v0.292.0 (2026-09-12)

`{"col": None}` descartava a chave: o filtro sumia e a query devolvia
tudo. Falha silenciosa na direção de **mais** linhas — a direção em que
ninguém olha. No consumidor, `{"left_at": None}` casava quem já tinha
saído do grupo, e o fan-out de WebSocket seguia entregando mensagem a
essas pessoas.

Corrigido em `build_filter_condition`, que o `Q` também usa (tinha o
mesmo descarte). Onde `None` não tem leitura — `__gt`, `__in`,
`__between` — segue descartando, agora com `DroppedFilterWarning`
nomeando a chave; `start_in`/`end_in` seguem silenciosos de propósito,
porque ali `None` é "sem limite".

O que mais importa registrar: **a doc do SDK já ensinava o uso que o
código descartava**. A receita mandava esconder soft-deleted passando
`deleted_at=None` e, trinta linhas depois, escrevia query crua "porque
`_apply_filters` pula `None`". Duas frases contraditórias na mesma
página, e a errada era a que o leitor copiava.

## A CLI aprende a trocar senha, v0.293.0 (2026-09-13)

`tempest user` sabia criar e promover, não sabia trocar senha: a saída
era `UPDATE` manual com hash calculado à mão, ou apagar e recriar a
conta. Agora é `tempest user set-password --email <e>`.

O que a feature ensinou, e que vale mais que ela: **um reset de senha
que não derruba sessão não é um reset**. Access token já emitido vale
até expirar, refresh token no banco continua trocável — a janela exata
que o reset existe pra fechar. Fazer disso uma flag opcional seria
escrever o `!!! danger` que o `CLAUDE.md` chama de superfície faltando,
então a revogação virou o **default**: o comando resolve
`src.db.models:UserRefreshTokenModel` sozinho, `--keep-sessions` é o
opt-out explícito, e todo caminho diz em qual dos dois caiu.

Faltava também o verbo por trás disso. `revoke_refresh_token` só sabia
partir de um token apresentado, que é precisamente o que um operador não
tem — daí `revoke_user_refresh_tokens(session, model, *, user_id)` e
`UserAuthService.revoke_user_sessions(session, *, user_id)`, que
`revoke_refresh_token(all_sessions=True)` agora também usa.

Dois defeitos apareceram no caminho, ambos na validação que a CLI tinha
escrito à mão (`len(password) < 8`): senha acima de 72 bytes saía como
`ValueError` cru do bcrypt em vez de mensagem, e o floor de 8 aceitava
senha que o `signup` recusava — conta semeada cujo dono não conseguia
trocar a senha depois. Os dois somem ao trocar o `if` por
`check_password_policy`, que é a régua que o resto do SDK já usava.


## O host vira superfície do SDK, v0.294.0 (2026-09-19)

O assistente local já sabia controlar a máquina — só que por fora, como um
serviço FastAPI separado que cada projeto reescrevia: sandbox de caminho,
auth por `X-Token`, tradução WSL ↔ Windows, leitura de PDF. Isso agora é
`tempest_fastapi_sdk.hostbridge`, sem extra nenhum para sistema, arquivos e
comandos.

O que a migração ensinou vale mais que o módulo: **as duas regras de
segurança que a doc do serviço pedia ao leitor viraram assinatura**. O
`allowed_base_paths` começa vazio (vazio nega tudo, em vez de um default
permissivo que ninguém revisita) e `make_hostbridge_router` recebe as
dependências de auth como argumento obrigatório, recusando lista vazia — um
router que lê o disco e roda PowerShell não pode depender de o consumidor ter
lido o `!!! danger`. O lado destrutivo é opt-in por `destructive=True`.

A terceira lição é sobre falhar com precisão: num host sem `powershell.exe`
nem `wslpath`, a resposta é `HOST_UNAVAILABLE` (503) e não um erro genérico,
porque "esta máquina não tem host para controlar" e "a ação falhou" levam o
chamador a caminhos diferentes.

Junto veio `read_pdf_pages` e o extra `[pdf-layout]`: `pdfplumber` recupera
coluna e tabela que o `[pdf-read]` entrega intercaladas, e o caminho com
senha distingue documento cifrado de arquivo corrompido — o que só ficou
verdade depois de descobrir que o `pdfplumber` embrulha `PDFPasswordIncorrect`
num `PdfminerException`, fazendo o `except` específico nunca disparar.

**Do container para o host (Unreleased).** Serviço dentro do Docker não tem
`powershell.exe` nem `/mnt/c`, então o host roda `tempest hostbridge serve`
(`make_hostbridge_agent_app`: router atrás de `X-Token` de 32+ caracteres,
`/health/liveness`, sem OpenAPI) e o serviço segura um `RemoteHostBridge` —
mesmos métodos, schemas e exceções, mapeadas de volta pelo `code`.
`make_hostbridge_router` é tipado contra `HostBridgeProtocol`, e
`hostbridge_from_settings` escolhe pelo `HOST_BRIDGE_URL`. O fio acrescenta
dois códigos: `HOST_BRIDGE_UNAUTHORIZED` (503, não 401 — o usuário final não
perdeu a sessão) e `HOST_BRIDGE_REMOTE_ERROR` (502). Medido no Docker Engine
dentro do WSL: agente em `127.0.0.1` é inalcançável do container; no IP da
`docker0` responde à rede default e à de compose, com `host.docker.internal`
resolvendo só via `extra_hosts: host-gateway`.

## O 500 volta a passar pelo CORS, v0.296.0 (2026-09-22)

`register_exception_handlers` instala o `ErrorEnvelopeMiddleware` como o
middleware de usuário mais interno (#287). O handler de `Exception` do
Starlette mora no `ServerErrorMiddleware`, fora de toda a pilha, e o
envelope de 500 saía sem `Access-Control-Allow-Origin`: o navegador
descartava, e o front via `Failed to fetch` num login que já estava em
produção — escondendo a causa real por horas, porque todo `curl` mostrava
as camadas funcionando.

A lição é a mesma do OAuth: o issue propunha documentar a ordem certa de
registro e corrigir o template. Ordem que o consumidor precisa acertar é
ordem que um dia ele inverte sem teste falhando. `append` em
`user_middleware` deixa a camada no fundo **qualquer que seja a ordem**,
então a regra deixou de existir em vez de ganhar um aviso.

## A conta que não dava para destravar, v0.297.0 (2026-09-23)

O fluxo de cadastro mandava o link de ativação **uma vez** e não tinha
segunda chance. Quem não recebeu o e-mail batia em três portas fechadas:
`signup` conflitava no endereço, `login` recusava a conta inativa, e
`email-verify/request` — a rota cuja descrição diz "útil quando o e-mail de
ativação se perdeu" — pedia um bearer token que só um login bem-sucedido
entrega. Sem acesso ao banco, a conta ficava morta.

`POST /auth/activation/request` fecha o ciclo, e a lição é a forma: **uma
rota de recuperação não pode exigir a credencial que o usuário não tem**.
Era um caso de autenticação exigida no lugar errado, o mesmo tipo de defeito
que o `CLAUDE.md` chama de superfície faltando quando aparece como aviso na
doc.

O segundo cuidado é o de sempre nessas rotas: as três respostas possíveis —
endereço desconhecido, conta já ativa, reenvio real — são indistinguíveis
(202, mesma frase, `activation_url` nulo quando o link vai por e-mail).
Reemitir para conta já ativa seria pior que inútil: o link não autoriza
nada e o e-mail confirma a existência da conta para quem sondar.

## O oráculo de ordenação e a lista que o denunciava, v0.298.0 (2026-09-24)

`order_by` chegava de query param como `str` livre e o repository aceitava
qualquer coluna mapeada — e, quando recusava, publicava todas elas em
`details["allowed"]`. Uma listagem pública virava ranking por saldo e busca
binária sobre o CPF alheio, e o 422 entregava o mapa do que tentar
(issue #295, ponte local no `alofans-api`). `orderable_columns` e
`max_page_size` moram no filtro (validado na entrada) e no `BaseRepository`
(segunda linha); a recusa nunca lista o mapper. A lição é a de sempre: a
ponte do consumidor era regra de segurança escrita à mão em cada serviço.

Junto subiram `GeoRepositoryMixin.paginate_nearby` (raio, sort, `COUNT` e
página em SQL, sem PostGIS, cada item `NearbyMatch(row, distance_km)`) e
`resolve_br_coordinate`/`extract_cep` (CEP → endereço → centroide da UF),
que o mesmo consumidor mantinha em ~200 linhas locais.


## Quatro pontes do `alofans-api`, v0.299.0 (2026-09-25)

### O `DETAIL` do Postgres fora do log (#296)

`redact_database_errors` é o `redact_exception` default dos três handlers de
5xx: `DBAPIError` em qualquer ponto da cadeia vira um `RedactedError` com
tipo, constraint, tabela, colunas e o tipo do driver, e o texto do servidor
sai — ele cita o valor que o cliente mandou, e `hide_parameters=True` não o
remove (medido contra Postgres 16). Os dez `warning` de conflito do
`BaseRepository` usam o mesmo resumo (`describe_database_error`). Resposta e
`on_server_error` recebem a exceção original.

Consumidor: `alofans-api`, cujo `describe_exception` cobria os caminhos
conhecidos e não alcançava o 500 não tratado.

### `AdminModel(exclude_fields=...)` (#297)

Coluna que o painel nunca mostra nem aceita, para credencial que não é
senha. Sai de toda superfície por `hidden_field_names()`: lista, detail,
form, import, export, sort, inline do pai, linha do tempo de auditoria e
rótulo de FK. Contradição com outra opção, coluna inexistente e `NOT NULL`
sem default com `can_create=True` levantam na construção. Com
`audit_model=`, a coluna precisa estar em `BaseModel.__audit_redact__`,
que faz a própria tabela de auditoria gravar `"[redacted]"` (o
`hashed_password` sempre) — esconder só a leitura deixava o valor lá.

Consumidor: `alofans-api`, que mantinha `SecretSafeAdminModel` +
`SECRET_COLUMNS` sobrescrevendo `column_names()`.

### `VoucherDocument(qr_content=...)` (#300)

O voucher codifica o próprio QR (`segno`, agora no `[pdf]`), com correção
H, escala 8 e margem 2 calibradas para o quadro de `26mm` do template —
`tests/pdf/test_qr.py` decodifica a página renderizada. `qr_data_uri(...)`
fica público para outra calibração, e o campo `qr_data_uri` continua
aceitando imagem pronta, exclusivo com `qr_content`.

Consumidor: `alofans-api` (#174), que mantinha `segno` no `pyproject`,
`src/utils/qr.py` e três constantes.

### `BaseModel.get_table_name()` (#304)

O nome da tabela mapeada, lido do mapper e não do dunder: cobre nome
derivado, `__tablename__` explícito, `__table__ = Table(...)` e herança de
tabela única. `AdminSite.get`/`require`/`unregister` aceitam a classe.

Consumidor: `alofans-api`, com 9 acessos a `.__tablename__` em `src/` e
`tests/`.

## Limites de request nos routers de IA (v0.300.0)

`GenAIRequestLimits` + `make_genai_router(limits=...)` conferem tamanho de
prompt, chat, `max_new_tokens`, lote do `/embed`, `top_k`, texto do `/tts`,
lado e steps do `/image` e upload do `/transcribe` antes de o modelo rodar;
`/image` recusa `num_images > 1`. `make_vision_router` ganha
`max_upload_bytes` e `max_image_pixels` (header lido sem decodificar, contra
decompression bomb) e mapeia `ImageLoadError` para `422`. O leitor em blocos
do `make_voice_router` virou `read_upload_capped`, público e compartilhado.
Os stores de vetor devolvem `[]` para `top_k <= 0` em vez de fatiar com
índice negativo.

## Sessão, schema e controller de orquestração (v0.301.0)

Três pontes do `tempest-bucket`.

- **`session_dependency_for(get_db)`** (#342) — dependency de sessão por
  request para manager construído sob demanda: sem commit, fecha a sessão
  (também quando o endpoint levanta), `get_db` só chamado no request.
  `AsyncDatabaseManager.transaction()` é o nome explícito do
  `get_session_context()`, que commita na saída — e cuja docstring agora
  avisa que, numa dependency, o `COMMIT` sai depois da resposta (medido no
  FastAPI 0.141.1).
- **`Controller`** (#353) — raiz sem CRUD da camada, para controller que
  orquestra vários services; `BaseController` é a especialização CRUD dela.
- **`create_tables(metadata)` / `drop_tables(metadata)`** (#354) — aceitam a
  `metadata` de uma `DeclarativeBase` própria; default `BaseModel.metadata`.

## Sessões sem tabela e sem middleware (v0.301.0)

`SessionAuth.from_credentials(username, password, store=, settings=)` abre
sessão para uma credencial fixa do ambiente — `StaticCredentialAuthenticator`
compara as duas metades com `hmac.compare_digest` sobre SHA-256 e combina com
`&`. Outro backend entra pelo protocolo `SessionAuthenticator` em
`SessionAuth(authenticator=...)`; `login_with_credentials(...)` é o passo de
login. `make_session_dependency(session_auth=..., on_missing=redirect_to("/login"))`
protege rota HTML com `303`, sem o `SessionMiddleware` (`BaseHTTPMiddleware`,
~15 µs por pedaço de corpo em toda rota, medido). `SESSION_COOKIE_SAMESITE`
virou `Literal`, e `SessionSettings.session_cookie_kwargs()` /
`session_cookie_delete_kwargs()` escrevem e apagam o cookie com os mesmos
atributos — o `make_session_router` usa os dois.

Consumidor: `tempest-bucket` (#343, #344), que mantinha um
`AdminSessionService` próprio e o override do campo como `Literal`.

O modo `authenticator=` roda sem o extra `[auth]` (v0.302.0, #373): `SessionAuth.passwords`
só constrói o `PasswordUtils` quando lido, e o `user_model=` continua
construindo no `__init__` para falhar no boot.

## Nome de constraint composta com todas as colunas (v0.302.0)

`NAMING_CONVENTION` usa `column_0_N_name`/`column_0_N_label` em `uq`, `ix` e
`fk`: `UniqueConstraint("title", "release_year")` é
`uq_books_title_release_year`, e não mais o `uq_books_title` que colidia com
a unique de uma coluna (o PostgreSQL recusava o `CREATE TABLE`; o SQLite
aceitava). Nome de uma coluna não mudou. `legacy_constraint_renames(metadata)`
lista as compostas que um banco criado antes ainda tem com o nome antigo —
FK incluída, que o `--autogenerate` não vê — e `ConstraintRename.statement()`
escreve o `RENAME` do PostgreSQL, com o encurtamento de 63 caracteres.
`LEGACY_NAMING_CONVENTION` guarda a convenção anterior.

Consumidor: relato da issue #335, com o DDL reproduzido contra PostgreSQL 16.

## Auth só com o backend (v0.302.0)

O Modo E (`AUTH_BACKEND_LINKS=true`) é o caminho de quem não tem frontend, e
não subia com os extras que a receita manda instalar: o form HTML de reset
usava `Form(...)`, então `make_auth_router` exigia `python-multipart`, que
`[auth,email]` não traz. Agora o form lê o corpo urlencoded com
`urllib.parse.parse_qs`, e a falta de Jinja2 derruba o boot com o extra no
texto, em vez de o clique no link ativar a conta e responder 500 (#324).

A receita `auth-flow` ganhou a seção **Só o backend: do cadastro à rota
protegida**: o ciclo cadastro → token → ativação → login → rota protegida
medido com `curl`, pelos dois caminhos (JSON e link `GET`), e num teste com
`FakeEmailUtils`.

## Extra `[tests]` e a suíte em paralelo (v0.302.0)

- **`[tests]`** (#328) — `pytest>=9.1.1`, `pytest-asyncio>=1.4.0`,
  `pytest-xdist>=3.8.0`, sem teto próprio; herda `pytest<10` do
  `pytest-asyncio` 1.4.0 e `pluggy<2` do `pytest`. Fora do `[all]`.
- **`tempest test --fast` / `tempest check --fast`** — a flag é do
  `tempest-cli` 0.4.0 (o piso do SDK na v0.302.0 era `>=0.5.1`). Roda `pytest -n <workers> -p no:cacheprovider`,
  `-w N` escolhe os workers (`auto` por padrão), e sem pytest-xdist no
  ambiente do pytest sai `127` com a instrução de instalação. **Desde a
  v0.329.0** (piso `tempest-cli>=0.7.0`) o paralelo é o padrão e `--serial`
  desliga — ver a entrada do `tempest check --rule`. Receita:
  `docs/recipes/testing.md#a-suite-em-paralelo-o-padrao-do-tempest-test`.

## Webhook de entrada e de status do zap-api (v0.302.0)

`integrations.messaging.zap.webhooks`, escrito à mão e portado do código do
gateway, porque a spec descreve o webhook só em prosa (#374). Fecha o item
1 do "Fora de escopo" da v0.287.0.

- `make_zap_webhook_dependency` → `ZapWebhookDelivery`: HMAC-SHA256 sobre o
  corpo cru (`x-zap-signature: sha256=<hex>`), despacho por `event` para
  `ZapInboundMessage` / `ZapStatusCallback`, `event=None` para o que não se
  modela (nunca `500`). Recusa ser construída sem secret.
- `is_forward_transition` para status fora de ordem, portado do
  `OUTRANKED_BY` do gateway.
- `webhook_verifier`, `ZapWebhookEventEnum`, `ZapInboundMediaTypeEnum` e as
  constantes `ZAP_WEBHOOK_SIGNATURE_HEADER`, `ZAP_WEBHOOK_SIGNATURE_PREFIX`,
  `ZAP_INBOUND_EVENT`.
- Fixture cruzada: os dois exemplos do README do gateway, assinados pelo
  `signPayload` do próprio gateway, em
  `tests/integrations/messaging/zap/test_webhooks.py`.
- Receita `docs/recipes/zap-inbound.md` (+ `.en.md`).
- Fora de escopo: persistência/idempotência do consumidor (a receita mostra
  o padrão) e registro do webhook no gateway (`npm run webhook:set`, admin).

## Auditoria da documentação contra o código (v0.303.0)

150 afirmações da doc conferidas com execução; o que o código não sustentava
virou fix. Superfície nova ou mudada:

- **Segurança** — `MFAAlreadyEnrolledException` (409 `MFA_ALREADY_ENROLLED`)
  no enroll sobre MFA ativo; `PasswordUtils.dummy_verify` usado por
  `UserAuthService.login`, `SessionAuth.authenticate` e
  `UserModelAuthBackend.authenticate` (admin), que agora verifica a senha
  antes de revelar `is_active`/`is_admin`; `analyze_sql` classifica pela
  escrita mais privilegiada da árvore (CTE que modifica dados, `EXPLAIN
  ANALYZE` do MySQL, `PRAGMA` com valor ou de ação).
- **Tracing** — `instrument_sqlalchemy_engine(engine)` para o engine que só
  existe depois do `connect()`; `setup_tracing` avisa quando chamado no
  lifespan.
- **GenAI** — `Embedder(query_prefix=, passage_prefix=)` +
  `embed_query`/`embed_passages`, usados por `Retriever`/`HybridRetriever`/
  `ChatMemory`.
- **Comportamento corrigido** — WebSocket fecha com `4401` depois do
  `accept`; `@cached` ignora `self`/`cls` na chave default; `UploadUtils`
  trata vazio/`0` como sem restrição; `OutboxRelay` valida a aridade do
  `publish`; `make_spa_router` responde `HEAD`; template `queue` do scaffold
  importa; máscaras `BR_*` com `[$-416]`; limiar do formato compacto
  arredonda para baixo.
- **Delta sync** — `changes_since(..., watermark_lag=)` com
  `DEFAULT_SYNC_WATERMARK_LAG` (5 s): o marco fica atrás do início da query,
  e a escrita cuja transação atravessa o pull aparece no pull seguinte em vez
  de se perder. Linha da janela chega duas vezes; o cliente faz upsert.

## `tempest new --extras` soma aos extras obrigatórios (0.303.0, #389)

O `--extras` substituía o default `auth,admin`, e o `app.py` gerado monta o
admin incondicionalmente — `--extras cache,tasks` gerava um projeto que
morria no import (`Admin requires the [admin] extra`). Agora
`REQUIRED_EXTRAS = {"admin", "auth"}` entra sempre; o `--extras` soma,
deduplica e ordena, uma vez, no começo do `scaffold`, para pyproject,
`CLAUDE.md`, compose, `.env.example`, Dockerfile e camadas de `src` verem o
mesmo conjunto. `auth` entra porque o login do admin passa pelo
`PasswordUtils` — o app importa sem ele e quebra no primeiro login.

O teste (`tests/cli/test_new_required_extras.py`) não precisa de rede: roda o
app gerado num subprocess que recusa importar toda distribuição que só um
extra **não** pinado traria, e faz o login do admin. A suíte roda com todos
os extras instalados, então importar o app no próprio processo não provava
nada sobre o `pyproject.toml` ao lado dele.

## Admin: o cookie não basta, o principal é relido (0.306.0)

Toda rota autenticada do `make_admin_router` relê o principal pelo
`auth_backend.load_principal` a cada request, e conta apagada, desativada ou
sem `is_admin` sai com `303` para `/admin/login`. As quatro que ficavam só no
cookie (`GET /admin/logs/export`, `GET`/`POST /admin/sql`,
`POST /admin/tasks/{job_id}/cancel`) entraram na regra; os dois POSTs ganharam
o `csrf_token` que os outros já exigiam, e o console SQL passou a renderizar o
cabeçalho a partir do principal relido. Guard:
`tests/test_admin_principal_guard.py`; comportamento (rebaixar, desativar e
apagar depois do login): `tests/admin/test_principal_revalidation.py`.

## Rota pronta do webhook da zap-api (v0.305.0, #420)

`integrations.messaging.zap.router` fecha o que a v0.302.0 deixou como
dependência + rota manual. `make_zap_webhook_router` monta o `POST` inteiro e
devolve um `APIRouter`; a dependência `make_zap_webhook_dependency` continua
pública e é o que a fábrica monta por baixo quando recebe `secret`.

- `make_zap_webhook_router(*, secret=None, verify=None, on_inbound=None,
  on_status=None, path="/webhooks/zap", tags=None, include_in_schema=True) ->
  APIRouter`: `secret` monta a dependência, `verify` troca por uma sua,
  e os dois juntos (ou nenhum) levantam `ValueError` — o gateway assina só
  quando o webhook tem `--secret`, então a rota não pode existir aceitando
  entrega sem assinatura. Handler não chamável levanta `TypeError` na
  construção, não na entrega.
- Despacho por `event`: `on_inbound(ZapInboundMessage)` para
  `message.received`, `on_status(ZapStatusCallback)` para os quatro de
  status. Exceção do handler **sobe** — a resposta é `500` e o gateway
  re-POSTa os mesmos bytes com backoff (`CALLBACK_MAX_ATTEMPTS`, 3 por
  default), que é o certo para falha passageira e o errado para corpo que
  nunca passa. Evento sem handler, evento que o gateway inventar depois e
  corpo que não casa com o modelo do evento: `200` com o nome do evento de
  volta e log em `debug`.
- `ZapWebhookAckSchema` (`{"ok": true, "event": "message.received"}`) é a
  resposta, e entra no OpenAPI; `include_in_schema=False` esconde a rota sem
  desmontá-la.
- `ZapInboundHandler` / `ZapStatusHandler` são os tipos dos handlers. Só
  callable simples: a docstring que o autor do gateway lê é a do gateway
  (`onInbound(message)`), e a forma de `AgentDependency` não cabe nela —
  quem precisar injeta o que falta dentro da própria função.
- `zap/__init__.py` passa a mapear nome → submódulo em `_HAND_WRITTEN`
  (antes: um `_HAND_WRITTEN_MODULE` só), porque `webhooks` e `router` são
  duas metades e a primeira não pode arrastar a segunda. `scripts/regen_zap.py`
  lê as chaves do mapeamento — as tuplas seguem aceitas, para os outros
  geradores do repo.
- `tests/integrations/messaging/zap/test_router.py` (entrega assinada por
  evento, `401` sem assinatura, `200` para evento sem handler, `500` para
  handler que levanta, `ValueError`/`TypeError` de construção, caminho, tags,
  OpenAPI) e três casos no drift test: cada nome responde do módulo certo, e
  o `webhooks` não importa o `router`.
- Receita `docs/recipes/zap-inbound.md` (+ `.en.md`) abre com a rota pronta e
  mantém a rota manual num bloco colapsado, "por baixo dos panos".

## Códigos de recusa do produto e conta desativada (#424, #425)

`AuthExceptions` (classe por ponto de recusa, tipada pela default, então
status e custo não mudam), `PasswordViolationCodeEnum` como `message_key` com
tradução default, `confirm_password_reset` de usuário removido →
`InvalidTokenException`, e `AUTH_REVEAL_INACTIVE_ACCOUNT` → `403`
`ACCOUNT_INACTIVE` só com a senha certa. Guard:
`tests/auth/test_refusal_codes.py` (inclui uma verificação bcrypt por login
recusado, nos três ramos, com a flag ligada e desligada).

## Signup com coluna obrigatória do produto (#423)

`UserAuthService.signup(fields=...)` aplica colunas do produto antes do
`flush`, recusando não-coluna e `SIGNUP_PROTECTED_FIELDS`;
`make_auth_router(signup_schema=...)` repassa os campos do schema que são
coluna. Unicidade violada no insert → `ConflictException` com
`details["columns"]`; `NOT NULL` esquecida → `ValueError` com o nome da
coluna. Guard: `tests/auth/test_signup_fields.py`.

## Token de uso único sem corrida (#422)

`_consume_token` virou um `UPDATE ... WHERE used_at IS NULL AND expires_at >
now RETURNING` condicional: o banco escolhe o único resgate que vale.
`_lookup_token` só roda depois de um resgate recusado, para nomear o motivo.
Guard: `tests/auth/test_consume_token_race.py` (SQLite em arquivo e
PostgreSQL via `make test-docker`); sem o fix, o PostgreSQL deixa 8 de 8
resgates passarem.

## Token de conta desativada não autentica (#421)

`current_user_dependency(require_active=True, inactive_exception=None)` e o
loader do `make_auth_router` recusam conta inativa com `403` depois de
carregar o usuário; `soft=True` devolve `None`. Guard:
`tests/auth/test_current_user_active.py`.

## `/logs` exige segredo (0.306.0)

`make_logs_router(token_secret="")` levanta `ValueError` na construção;
`allow_unauthenticated=True` é o opt-out nomeado e não enfraquece um segredo
preenchido. O `src/api/app.py` gerado monta `/logs` só com `TOKEN_SECRET`, e
o `tempest new` manda rodar `tempest secrets init` e `tempest check-config`
antes de subir. Guards: `tests/api/test_logs_router.py`
(`TestEmptySecretIsRefused`) e `tests/cli/test_scaffold_runtime.py`
(`test_generated_app_mounts_logs_only_with_a_secret`).

## MFA com limite de tentativas e código de uso único (0.306.0)

`make_auth_router(mfa_throttle=...)` e `make_admin_router(mfa_throttle=...)`
limitam códigos errados por conta (default 5 em 900 s sobre
`InMemoryThrottleBackend`; `429` com `Retry-After` antes de verificar).
`TOTPHelper.matching_step` devolve o passo do código, e a coluna
`totp_last_step` do `MFAMixin` o registra com um `UPDATE` condicional, então
cada código entra uma vez — no `UserAuthService` e no
`UserModelAuthBackend.claim_mfa_step` do admin. Guards:
`tests/auth/test_mfa.py`, `tests/admin/test_mfa_attempt_limit.py`.

## A CLI vira o extra `[cli]` (0.308.0)

`tempest-cli`, `typer` e `click` saíram do base para `[cli]` (e `[all]`): o
`tempest-cli` exige `ruff>=0.8.0` em runtime, e no base ele levava um
formatador à produção de todo serviço e travava o lock de quem fixa
`ruff<0.8`. O script `tempest` aponta para `cli.entrypoint:main` (só stdlib),
que sem o extra imprime a instrução e sai com 2; `tempest_fastapi_sdk.cli`
re-exporta preguiçosamente e levanta `ImportError` com a instrução; o
`tempest new` põe `tempest-fastapi-sdk[cli]` no grupo `dev`. Guards:
`tests/test_cli_extra_guard.py` e `tests/cli/test_entrypoint.py`.

## `tempest` no servidor sem `ruff`: o extra `[cli-ops]`, v0.325.0 (#601)

`[cli-ops]` = `typer` + `click`; `[cli]` = o mesmo mais `tempest-cli`. Com só
o `[cli-ops]`, `doctor`, `db`, `shell`, `user`, `routes` e os
`[tool.tempest] commands` rodam; os oito comandos do gate
(`QUALITY_GATE_COMMANDS`, portado do `register_commands` do `tempest-cli`)
viram placeholders que saem com 2 e o `CLI_GATE_HINT`. `find_pyproject` e
`load_tempest_table` são do SDK (stdlib), e o resto do `tempest_cli.config`
é re-exportado sob demanda. Medido num venv limpo com a wheel: `import ruff`
e `import tempest_cli` falham, e `uv sync --no-dev` com `[cli-ops]` no runtime
e `[cli]` no `dev` deixa a imagem sem `tempest-cli` nem `ruff`. Guards:
`tests/test_cli_extra_guard.py` (`TestOperationCliImportsTheGateLazily`,
forma dos dois extras) e `tests/cli/test_entrypoint.py`
(`TestWithTheOpsExtraOnly`, paridade de `QUALITY_GATE_COMMANDS`);
`tests/cli/test_config.py` fixa o que foi portado.

## Confirmar o Pix antes de liberar (#434)

`confirm_pix_payment(provider, charge_id, *, reference, amount_cents)` em
`integrations.payment` relê a cobrança pelo id que o serviço guardou e
devolve `PixPaymentConfirmation` com `outcome` (`PAID`,
`REFERENCE_MISMATCH`, `NOT_PAID`, `AMOUNT_MISMATCH`) e `.paid`; erro do
provedor sobe, não vira "não pago". Não escreve nada: a liberação única fica
com `claim_once`. A receita `pix-protocol.md` liberava pelo evento do
webhook; agora o `settle` relê com o helper e marca `paid_at` sob
`claim_once`. Guard: `tests/integrations/payment/test_settlement.py`
(inclui dois eventos pagos para o mesmo pedido liberando uma vez só).

## Webhook do Mercado Pago numa dependency (0.309.0, #437)

`make_mercado_pago_webhook_dependency(secret, *, tolerance_seconds=DEFAULT_TOLERANCE_SECONDS,
versions=DEFAULT_SIGNATURE_VERSIONS, error_message=...)` fecha a terceira
fábrica de webhook, na forma de `make_stripe_webhook_dependency` e
`make_openpix_webhook_dependency`: lê `?data.id` (`MERCADO_PAGO_DATA_ID_QUERY`),
`x-signature` e `x-request-id`, roda `verify_signature` e devolve
`MercadoPagoWebhookEvent`; falha vira `UnauthorizedException` (401) antes do
handler. `data_id` vem da query porque o corpo não é assinado; tópico
desconhecido vira `MercadoPagoEventEnum.UNKNOWN`, corpo não-JSON não derruba. A
receita `mercado-pago.md` monta a rota com a fábrica. Testes:
`tests/integrations/payment/mercado_pago/test_webhook_dependency.py`.

## Redação de PII no log (0.309.0, #445)

`configure_logging(..., redact: bool | RedactionPolicy = False)` pendura um
`RedactionFilter` em todo handler que instala (stdout + os seis arquivos) —
no handler, porque filtro de logger não roda para registro propagado.
`RedactionPolicy` troca inteiro o valor de chave sensível (substring,
`DEFAULT_REDACT_KEYS`, extensível por `extra_keys`) em `extra=`, argumento
dict e dict aninhado, e passa mensagem, `exc_text`, `stack_info` e valor
string por e-mail, `Bearer`, JWT e `chave=valor` sensível (`extra_patterns`
para domínio). O `JSONFormatter` passou a preferir `record.exc_text` a
re-renderizar `exc_info` — antes ele escrevia o traceback original por cima do
redigido. `LOG_REDACT` em `LogSettings`. Custo medido: ~+12 µs por linha de
access log, ~+22 µs por `logger.exception`; com `redact=False` nada é
instalado. Testes: `tests/redaction/test_redaction.py` no repositório `tempest-common` (desde a 1.3.2).

## Rate limit por rota (0.309.0, #452)

`make_rate_limit_dependency(store, *, max_requests, window_seconds, key=None,
trusted_ip_header=None, scope=None, ...)` limita a rota em que é pendurada,
contando no mesmo `RateLimitStore` do `RateLimitMiddleware` (memória ou Redis).
`key` aceita uma ou várias funções de chave, síncronas ou assíncronas (as
`key_by_*` do middleware servem); `key_by_body_field(field)` lê o campo do corpo
JSON sem tirar o payload do endpoint, normalizado e em SHA-256 por padrão. O 429
sai com os mesmos `details` e headers do middleware, montados pelos mesmos
helpers (`_rate_limit_headers` / `_rate_limit_details`). Balde por método + path
template da rota; `scope=` junta rotas. Testes:
`tests/api/test_rate_limit_dependency.py` (compara os dois 429).

## Login e signup com limite de tentativas (0.309.0, #456)

`make_auth_router(login_throttle=..., login_ip_throttle=..., signup_throttle=...,
trusted_ip_header=...)`. O de login por e-mail vem ligado (5 em 900 s sobre
`InMemoryThrottleBackend`, reserva antes de conferir a senha, zera no sucesso,
`False` desliga) e é gasto igual para e-mail sem conta; os por IP vêm desligados
por causa do IP do proxy. 429 `TOO_MANY_REQUESTS` com `Retry-After`, declarado
no OpenAPI só quando o limite está ligado. Testes:
`tests/auth/test_login_throttle.py`.

## Exportação e exclusão de titular (0.309.0, #460)

`tempest_fastapi_sdk.privacy`: `SubjectGraph(metadata, root=..., retained=...,
secret_columns=..., secret_markers=...)` com `tables()`, `export(session, id)`,
`count(session, id)`, `condition(table, id)`, `exported_columns(table)` e
`violations()`; `assert_subject_graph_valid` em `tempest_fastapi_sdk.testing`.
`SubjectObjectStorage(client, prefix=..., bucket=...)` com `put`, `presign`,
`names`, `delete`, `delete_all` (lote) e `SubjectErasureError`; upload direto
com `presign_put`, `stat` e `read(max_bytes=...)` (leitura com `Range`)
na release seguinte à 0.320.0. No storage,
`AsyncMinIOClient.remove_objects` + `ObjectDeleteError`. Fora: vínculo sem FK
(audit trail, id em JSON), raiz com PK composta, busca/cache/backup. Receita
`recipes/subject-data.md`. Testes: `tests/privacy/`,
`tests/storage/test_minio_client.py`.

## Settings endurecido: ambiente, header de IP, storage (0.309.0, #446, #455, #457)

`BaseAppSettings` liga `hide_input_in_errors=True` (erro de boot não ecoa o
ambiente) e ganha dois pontos de extensão: `production_violations()`
(cooperativo, cada mixin declara seus valores de desenvolvimento) e
`DEPRECATED_ENV_ALIASES` + `reject_conflicting_env_aliases` (nome antigo e
novo com valores diferentes derrubam o boot). `EnvironmentSettings` (`ENV`)
recusa construir em `production` listando os campos — Server, Database, JWT,
CORS, Token, TaskIQ e Storage participam. `ServerSettings.TRUSTED_IP_HEADER`
modela o header de borda e recusa `x-forwarded-for`/`forwarded`.
`StorageSettings` (`STORAGE_*`, `storage_kwargs()`) substitui `MinIOSettings`,
que fica como subclasse deprecada; `MINIO_*` continua lido como fallback.
Testes: `tests/settings/test_environment.py`,
`tests/settings/test_trusted_ip_header.py`,
`tests/settings/test_storage_settings.py`.

## Chave desconhecida em `filters` é recusada (0.309.0, #465)

Mesma família do `None` da v0.292.0, na outra metade: chave que não é
coluna (`{"usr_id": 1}`) ou sufixo que não é operador
(`{"user_id__bogus": 1}`) era descartada em silêncio, e `delete_many` com só
a chave errada apagava a tabela inteira. Agora `build_filter_condition` (e
portanto todo método com `filters`, o `Q`, `BaseService`, `BaseController` e
`TenantScopedRepository`) levanta `UnknownFilterKeyException` (422,
`UNKNOWN_FILTER_KEY`, `details={"filter": <chave>}`) antes de qualquer
statement. `resolve_filter_key` / `FILTER_OPERATORS` em
`db.expressions` expõem a checagem isolada; o `AdminModel` a roda na
construção sobre `list_filter`, `search_fields` e os `filters` de cada
`Lens` (typo vira `ValueError` no boot). Teste:
`tests/db/test_filters_contract.py`.

## Valor com a forma errada é recusado (0.313.0, #484)

Terceira metade da mesma família (#465, v0.309.0; `None`, v0.292.0): chave e
operador válidos, mas **valor** incompatível com o operador. `between` sem o
par `(lo, hi)` — `[1]`, `x`, `None` — era ignorado, a condição sumia do
`WHERE` e, em `bulk_update` / `delete_many` / `update_returning`, a escrita
atingia as linhas que o filtro **não** nomeava. `_suffix_condition` levanta
`InvalidFilterValueException` (422, `INVALID_FILTER_VALUE`) antes de qualquer
statement, carregando `details={"filter": <chave>, "value": <repr truncado>}`
— `_brief` limita o eco a 64 caracteres porque o valor recusado costuma ser um
payload grande. O `in` **não** é recusado com escalar: um valor único é
embrulhado numa lista de um item (`{"status__in": "open"}` → `IN ('open')`), que
é o que o caller pediu e nunca fez a condição sumir do `WHERE`; a recusa cobre
só o `between` malformado. Testes: `tests/db/test_expressions.py` (recusa do
`between`, escalar em `in` embrulha, truncamento) e
`tests/db/test_repository.py::TestInvalidFilterValueOnWrites` (prova que nada é
escrito).

## Reset de senha e reativação pedem o segundo fator, e o reset revoga sessões (0.314.0, #534)

`POST /auth/password-reset/confirm` e `POST /auth/activate/{token}` passam a
espelhar o `/login`: com TOTP inscrito e `AUTH_MFA_ENABLED=True`, respondem
`mfa_required=true` + `mfa_token` em vez do par, e o par sai do
`/auth/mfa/verify`. Antes, o reset emitia o par direto — quem controlava a
caixa de e-mail entrava sem o fator. O `activate` cobre a conta reativada por
`/auth/activation/request` que tinha MFA (conta recém-cadastrada não tem
fator, não muda). `ActivationResponseSchema` ganhou `mfa_required` /
`mfa_token`, com `access_token` / `refresh_token` opcionais.

Na mesma investigação, a outra metade do mesmo buraco: **o reset não derrubava
sessão**. Medido — refresh token emitido antes do reset continuava trocando por
par novo depois. O SDK já tinha a regra em dois lugares (`mfa_confirm` e
`tempest user set-password`): todo caminho que rotaciona credencial revoga as
sessões por default, com opt-out explícito. `confirm_password_reset` passou a
seguir a mesma: keyword-only `revoke_sessions: bool = True`, chamando
`revoke_user_sessions` na transação que grava o hash; o router não passa nada.
O default agora deixa de fora quem chama o service com `revoke_sessions=False`.
Testes: `tests/auth/test_password_reset_mfa.py` e
`tests/auth/test_password_reset_revoke.py`.

## Sessão marcada com `amr` e rota que exige MFA (#525)

Todo access token do `UserAuthService` carrega `amr` (RFC 8176): `["pwd"]`
no login com senha, `["pwd", "otp"]` depois de `/auth/mfa/verify` ou
`/auth/mfa/confirm`, `["hwk"]` no WebAuthn, `["ext"]` no OAuth. A família de
refresh token guarda o `amr` (`BaseUserRefreshTokenModel.amr`, exige
migration) e o `refresh` o repete. `make_mfa_required_dependency` recusa com
`403` `MFA_REQUIRED` o token sem segundo fator (e o sem `amr`).
`mfa_confirm` revoga os refresh tokens do usuário por padrão
(`revoke_sessions=False` é o opt-out), e a rota devolve um par novo de MFA.
Teste: `tests/auth/test_mfa_amr.py`.

## Regras de camada no `tempest check` (#520)

`tempest_fastapi_sdk/cli/layer_lint.py`: checker `ast` (não importa o
projeto) das regras de `services/` e `repositories/` que o `CLAUDE.md` do
template só enunciava. `SVC001` (classe pública sem `BaseService` — aceita
`BaseService`, outro service do projeto por ponto fixo, ou `*Service`
importado do `tempest_fastapi_sdk`; opt-out `# tempest: no-base-service`),
`SVC002` (segunda classe pública ou função de módulo), `SVC003` (`__init__`
que só guarda o repository), `REPO001` (método que só encaminha para um
método do `BaseRepository`; override de nome da base fica de fora).
`BASE_REPOSITORY_METHODS` é literal fixado contra a classe por teste.
Comando `tempest lint-layers [TARGET]` e passo `lint-layers` no `tempest
check` via `CheckStep` do `tempest-cli>=0.5.0`. Teste:
`tests/cli/test_layer_lint.py` (cada regra, opt-out, descoberta, runner,
`check` entregando o passo, scaffold e exemplos do `CLAUDE.md` limpos).

## Regras de router no `tempest check`

`RTR001` e `RTR002` em `tempest_fastapi_sdk/cli/layer_lint.py`, sobre os
módulos de `routers/`. `RTR001`: chamada a classe `*Controller`/`*Service`
em qualquer ponto do módulo (opt-out por linha `# tempest: router-builds`).
`RTR002`: rota `@<router>.<método>` cuja anotação de retorno ou
`response_model=` cita model ORM (import de módulo com segmento `models`, ou
classe de um diretório `models/` não importada de `schemas`), em qualquer
profundidade; sem opt-out. Onde o `@requires` fica **não** virou regra: é
válido na rota e no controller. Pontos cegos documentados na docstring do
módulo e em `docs/recipes/cli.md`. Teste:
`tests/cli/test_layer_lint.py::TestRouterBuildsController`,
`::TestRouterReturnsModel` e o router do `CLAUDE.md` reescrito para montar o
controller (`TestScaffold`).

## `tempest check --rule` (#616)

`[cli]` exige `tempest-cli>=0.7.0`: o `check` aceita `--rule`/`--strict` e os
entrega ao `lint-layers` por `CheckStep.run_with_options`
(`run_lint_layers_with_options`). Paralelo é o padrão do `test`/`check`; o
scaffold gera `tests/conftest.py` (SQLite por worker) e declara
`pytest-xdist`. `tests/cli/test_scaffold_quality.py` roda ruff, format e mypy
sobre projetos gerados.

## Metadado de schema (#616)

`testing.assert_schema_metadata` / `schema_metadata_findings`: campo folha com
`title`+`description`+`examples`, campo que guarda schema só com os dois
primeiros, achado na classe declarante (MRO). `tempest lint-schemas` importa o
pacote (o único check que importa o projeto). O scaffold gera
`tests/test_schemas.py`. Teste: `tests/testing/test_schema_metadata.py`.

## `openapi-errors` e `lint-schemas` no `tempest check` (#718)

`tempest check` roda `lint-layers`, `openapi-errors` e `lint-schemas` como
passos do SDK entre o `mypy` e o `pytest` (`cli/check_steps.py`,
`build_check_steps`); projeto sem `src/`/`app/` ou sem `schemas` pula com
aviso, opt-out por `check_openapi_errors` / `check_lint_schemas` em
`[tool.tempest]`. O `openapi-errors` segue as dependências do FastAPI
(`cli/openapi_depends.py`: parâmetros, `Annotated`, alias, `dependencies=` da
rota, do `APIRouter` e de `include_router` transitivo, factories de auth do
SDK) e lê `responses=` do router como declaração. Testes:
`tests/cli/test_check_steps.py`, `tests/cli/test_openapi_errors_dependencies.py`.

## Scaffold na arquitetura da #616

`tempest new` gera pacotes de contexto (`controllers/system/`,
`db/models/users/`), `__init__` relativos, `routers/api.py` com
`build_api_router` (único `/api`), `scripts/composition.py` (`build_*` usados
pelo provider de request), `core/enums.py` + `core/types.py`, testes com
`Cenário:`/`Esperado:`. Camada `[tasks]`: `queue`/`names`/`example`/
`dispatch`/`worker` + `scripts/example.py`, envio por `enqueue_by_name`. O
`CLAUDE.md.tmpl` traz a receita por contexto e a tabela de todos os códigos.
Zero achados do `lint-layers` em três combinações de extras, fixado em
`tests/cli/test_layer_lint.py::TestScaffold`; a receita do `CLAUDE.md` roda
de ponta a ponta em `tests/cli/test_scaffold_runtime.py` (montada pelo
`build_api_router`).

## Severidade, `--rule` e exceções declaradas no `lint-layers` (#616, parte 1)

`layer_lint.RULES` dá severidade a todo código: erro derruba, aviso sai com
`(warning)` e só derruba em modo estrito (`--strict`, ou
`[tool.tempest] layers_strict = true`, que o `tempest check` lê). `--rule`
(repetível) seleciona códigos; código desconhecido sai com `2`. Exceções
num lugar só: dict `ARCHITECTURE_EXCEPTIONS` em
`tests/architecture_exceptions.py`, chave `"<CÓDIGO> <caminho>[::<alvo>]"`,
valor o motivo, lido por `ast`. `LayerFinding.subject` é o alvo. `EXC001`
(erro, mesmo sob `--rule`) acusa entrada inutilizável; `EXC002` (aviso),
entrada que não casa. Regras existentes seguem erro. Teste:
`tests/cli/test_layer_lint_exceptions.py`. As famílias novas da #616
(`LAY`, `DI`, `STR`, `IMP`, `RTR003+`, `TST`) entram como aviso sobre esta base.

## Forma de camada no `lint-layers` (#616, parte 2)

Avisos `LAY001` (uma classe por módulo e nenhuma função de módulo em
`controllers/`, `repositories/`, `models/`), `LAY002` (módulo em
`<camada>/<contexto>/`, nunca na raiz das quatro camadas de `LAYER_DIRS`) e
`REPO002` (repository não importa repository; nome usado só como base
passa). Teste: `tests/cli/test_layer_lint_layout.py`. Dívida do scaffold
fixada em `SCAFFOLD_LAYOUT_DEBT` (`tests/cli/test_layer_lint.py`).

## Injeção no `lint-layers` (#616, parte 3)

Avisos `DI001` (`AsyncSession` em `__init__` de service/controller),
`DI002` (colaborador da mesma camada: `*Service` em service, `*Controller` em
controller; o subject é `Classe.parâmetro`, para exceção mirar um só) e
`DI003` (`from_session`, função ou método, em todo o código). A receita
`agents-db` passou a montar por `build_catalog_service`. Teste:
`tests/cli/test_layer_lint_injection.py`.

## Estrutura no `lint-layers` (#616, parte 4)

Avisos `STR001` (função aninhada, subject pontuado `outer.inner`) e `STR002`
(função de módulo `_nome`), sobre o código **e** o `tests/` do projeto
(`project_root`: o pai de um alvo `src`/`app`, o próprio alvo senão — o
arquivo de exceções segue a mesma raiz). Teste:
`tests/cli/test_layer_lint_structure.py`.

## Imports no `lint-layers` (#616, parte 5)

Avisos `IMP001` (`__init__` com import absoluto do próprio pacote) e `IMP002`
(submódulo importado quando um pacote acima reexporta o nome; índice de
exports por `ast` com `import *` e corte de ciclo; sugere o pacote mais alto
que não contém o módulo importador). Teste:
`tests/cli/test_layer_lint_imports.py`. Dívida do scaffold em
`SCAFFOLD_LAYOUT_DEBT` (contagem por código).

## Routers no `lint-layers` (#616, parte 6)

Avisos `RTR003` (segundo `APIRouter` num módulo de `routers/`, subject o nome
atribuído) e `RTR004` (`prefix` `/api` ou abaixo em `APIRouter`/
`include_router` fora de `build_api_router`, em todo o código; subject a
função que envolve). Teste: `tests/cli/test_layer_lint_routers.py`.

## Suíte no `lint-layers` (#616, parte 7)

Avisos sobre os arquivos coletados de `tests/`: `TST001` (docstring com
`Cenário:` e `Esperado:`), `TST002` (teste sem `assert`, `raises`/`warns` ou
`assert*`), `TST003` (`raises` de `Exception`/`BaseException`) e `TST004` (id
de `parametrize` com valor sorteado; `NONDETERMINISTIC_CALLS` sempre,
`NONDETERMINISTIC_OBJECTS` só quando viram texto ou entram em `ids=`/`id=` —
fronteira medida com `pytest -n 2`). Teste: `tests/cli/test_layer_lint_tests.py`.

## Sufixo `Enum` no `tempest check` (#518)

`ENUM001` em `tempest_fastapi_sdk/cli/layer_lint.py`: classe pública que
herda `BaseStrEnum` (direto, por alias, ou via classe do projeto por ponto
fixo) sem nome terminado em `Enum`, varrendo todo o `src/`/`app/`.
`ENUM_NAME_SUFFIX` é literal fixado contra `db.enums.ENUM_CLASS_SUFFIX` por
teste. `BaseIntEnum`, `StrEnum` e `Enum` cru ficam de fora. Teste:
`tests/cli/test_layer_lint.py::TestEnumSuffix` e os de scaffold (o exemplo
`ProductStatusEnum` do `CLAUDE.md` gravado no projeto passa).

## Inbox de webhook e assinatura in-app pelo RevenueCat (0.314.0, #528)

`tempest_fastapi_sdk/db/webhook_inbox.py`: `BaseWebhookEventModel` (unique
`(provider, external_id)` declarado na base) + `WebhookInbox` — `record`
(`ON CONFLICT DO NOTHING`, reenvio devolve `None`), `claim` condicional,
`process` com handler e marca `processed` na mesma transação, `fail` com
backoff exponencial até `max_attempts` → `FAILED`, `reclaim_stale`,
`drain_once`. Genérico: serve para Stripe, OpenPix, Mercado Pago e zap-api,
que até aqui deixavam a persistência ao consumidor.

`tempest_fastapi_sdk/integrations/subscriptions/revenuecat/`: autenticação
(header `Authorization` + HMAC opcional; cada segredo preenchido é
conferido, o vazio desliga só a própria checagem, e nenhum preenchido recusa
tudo), router
que grava no inbox e responde `200`, modelos do evento e do customer info v1
(`subscriber_attributes` fora do `model_dump`), `normalize` sobre os 21 tipos
documentados, `RevenueCatClient.get_subscriber`, `RevenueCatSettings`,
`FakeRevenueCatClient`, entrada `revenuecat` no `tempest integrations list`
(sem `verify`: a rota é "Get or Create"). Escrito à mão: o OpenAPI v1 que o
RevenueCat publica tem `paths: {}` (baixado em 2026-10-15). Páginas de webhook
em `vendor/revenuecat-*.md`, sha256 fixado. Fora: REST API v2 e o mapeamento
de estado para entitlement (fica no serviço). Testes:
`tests/db/test_webhook_inbox.py`, `tests/integrations/subscriptions/revenuecat/`.

## `VERSION` sai do `pyproject.toml` (#536)

O `Settings` que o `tempest new` gera lia `VERSION` de um default fixo
(`"0.1.0"`) e o `.env.example` trazia uma terceira cópia — copiar
`.env.example` para `.env` congelava a versão pela env. Agora o `VERSION` sai
de `[project].version` via `read_project_version` (novo helper público em
`tempest_fastapi_sdk.settings`, re-exportado no topo), com o caminho ancorado
em `Path(__file__).resolve().parents[2] / "pyproject.toml"` — não no cwd,
então o serviço publicado acha a versão de qualquer diretório (o #519 fez o
mesmo com o `alembic.ini`). A env `VERSION` continua vencendo, e sem argumento
o helper sobe diretórios a partir de `Path.cwd()`. Medido: num projeto gerado
com `version = "7.7.7"`, `app.openapi()["info"]["version"]` e
`GET /health/readiness` devolvem `7.7.7`; `VERSION=9.9.9` no ambiente
sobrepõe. Testes: `tests/settings/test_version.py` e
`tests/cli/test_scaffold_project_version.py`.

## Troca de senha provando o fator (#564)

`UserAuthService.change_password_with_mfa` é o caminho público para a conta
com MFA que esqueceu a senha e não pode usar o link de e-mail — o
`homework_api` (7rc/homework_api#33) reimplementava isso sobre
`_verify_mfa_code` e `_enforce_password_policy`, privados que quebram em
silêncio a cada refactor. Ordem: MFA ativo (`MFANotEnrolledException`,
`MFA_NOT_ENROLLED`) → política → código (mesma rotina do `mfa_verify`,
mesma chave de throttle `mfa:{user_id}`) → hash → revogação (default).
Não é login: sem par de token, sem `last_login_at`. Teste:
`tests/auth/test_change_password_mfa.py`.

## Bootstrap de conta privilegiada com MFA pela CLI (#565)

`tempest user create --require-mfa` fecha o buraco do bootstrap: a primeira
conta de staff nascia sem segundo fator (o `homework_api` escreveu um
`create-staff` próprio por isso). Insert + `mfa_enroll` + `mfa_confirm` +
`record_event` (`--audit-model`/`--event`) numa transação só, commit só com
código válido. Sem `--audit-model`: segue, com aviso no stderr. E
`set-password` em conta com MFA ativo pede o código e passa por
`change_password_with_mfa`. Teste: `tests/cli/test_user_mfa.py`.

## Reset de MFA pelo operador (#574)

Depois do #565, `set-password` pede o fator — e quem perdeu o celular **e**
os recovery codes ficava sem saída. `UserAuthService.mfa_reset` é a limpeza
do `mfa_disable` sem a prova (o `mfa_disable` agora delega a ela), mais
revogação de sessões por padrão. `tempest user mfa-reset --email <e>` é o
comando explícito e auditado (decisão: não flag de bypass no
`set-password`): confirmação ou `--yes`, `--keep-sessions` explícito,
`record_event` (`--audit-model`/`--event`, default `user.mfa_reset`) na
mesma transação, código 2 em conta sem MFA. Teste:
`tests/cli/test_user_mfa.py`.

## Link de e-mail recusado por conta (#566)

`UserAuthService(refuses_email_link=...)`: predicado por conta que fecha os
fluxos de link por e-mail — recuperação de senha e ativação. Um operador, um
staff, uma conta de serviço: quem lê a caixa não deveria conseguir, sozinho,
trocar a senha ou ativar a conta. Quando o predicado casa,
`POST /auth/password-reset/request` e `POST /auth/activation/request`
respondem o mesmo `202` de um endereço desconhecido, sem gravar
token nem mandar e-mail; `POST /auth/password-reset/confirm` e
`POST /auth/activate/{token}` respondem **403** `EMAIL_LINK_FORBIDDEN`,
consomem e **commitam** o token (`_refuse_email_link`, mesmo raciocínio do
`_revoke_on_replay`: sem o commit o rollback do request traria o link de
volta) e deixam senha e `is_active` intactos. As páginas de
`AUTH_BACKEND_LINKS=true` renderizam a página de erro com `403`; o `GET` do
formulário de reset consulta `UserAuthService.email_link_refused` e não
mostra o formulário. A classe é `EmailLinkForbiddenException`, trocável em
`AuthExceptions` como `account_inactive`, com tradução PT-BR e EN. Com
`AUTH_AUTO_ACTIVATE=false` o `signup` também consulta o predicado (#573): a
conta recusada nasce inativa, sem token nem e-mail, e o service devolve
`ActivationWithheld` em vez de `None` — `None` continua significando só "nasceu
ativa", que é o que autoriza o router a emitir JWT; a resposta HTTP é a de um
cadastro pendente comum. Com `AUTH_AUTO_ACTIVATE=true` o cadastro não consulta
(a conta não depende de link). Default `None` mantém o comportamento anterior. Testes:
`tests/auth/test_email_link_refusal.py`.

## Receitas de automação, v0.316.0 (2026-10-17)

- **Kestra e n8n (#551, #552)** — análise publicada nas issues concluiu que
  nenhuma das duas pede módulo novo: o SDK já cobre os dois sentidos
  (`HTTPClient` dispara, `make_token_dependency` recebe, `OutboxRelay` +
  `WebhookInbox` garantem entrega). Viraram receitas bilíngues
  (`docs/recipes/kestra.md`, `docs/recipes/n8n.md`) com exemplos executados
  contra Kestra 2.0.6 e n8n 2.43.7 em Docker.

## Operação de worker e logs, v0.318.0

- **Rotação de log por tempo** — `configure_logging(rotate_when=...,
  rotate_interval=...)` / `LOG_ROTATE_WHEN` + `LOG_ROTATE_INTERVAL`
  (`TimedRotatingFileHandler`, UTC). "Uma semana" é
  `LOG_ROTATE_WHEN=midnight` + `LOG_BACKUP_COUNT=7`. Os leitores
  (`read_log_entries`, `/logs`, `/admin/logs`) leem os backups dos dois
  formatos via `rotated_log_files`; `clear_log_files(delete_backups=True)`
  os apaga (default: mantém). `log_dir=""` nunca vira o cwd.
- **Heartbeat de worker e scheduler** — `TaskQueue.enable_heartbeat` /
  `TASKIQ_WORKER_HEARTBEAT_FILE` + `TASKIQ_SCHEDULER_HEARTBEAT_FILE` +
  `TASKIQ_HEARTBEAT_SECONDS`, checado por
  `python -m tempest_fastapi_sdk.tasks.heartbeat <arquivo> --max-age <s>`
  (só stdlib). O worker bate de um `HeartbeatLoop` local a cada processo
  (startup/shutdown do worker), sem broker — por isso funciona com N
  réplicas. O scheduler escreve no `pre_send` da `HeartbeatScheduleSource`
  (`tasks/heartbeat/source.py`) e cancela o envio, não publica nada; não usa
  `get_schedules`, que o loop do TaskIQ só chama a cada `update_interval`
  (60 s). Receita com compose medido em `docs/recipes/queue-tasks.md`.
- **Admin** — `UserModelAuthBackend.is_authorized` (autorizar por papel) e
  `require_mfa=True`; `make_admin_router(login_throttle=...,
  login_ip_throttle=..., trusted_ip_header=...)` — identificador ligado por
  padrão, IP só com `trusted_ip_header`. `get_client_ip` só aceita um IP
  válido do header.

## Interruptor por integração, v0.320.0

- **`STORAGE_ENABLED`, `EMAIL_ENABLED`, `FIREBASE_ENABLED`,
  `REVENUECAT_ENABLED`** (default `true`) — deploy por partes. Desligado, o
  `production_violations()` do mixin devolve `[]` e o nome entra em
  `BaseAppSettings.disabled_integrations()` (hook cooperativo, mesma forma do
  `production_violations`). `storage_kwargs()`/`email_kwargs()` passam
  `enabled=False` (só quando desligado) e `firebase_kwargs()` vira
  `{"enabled": False}`: `AsyncMinIOClient`, `EmailUtils` e `FirebaseAuth`
  constroem sem o extra e recusam toda operação com
  `IntegrationDisabledException` (`503`, `INTEGRATION_DISABLED`,
  `details.integration`). `FirebaseSettings.enabled`/`mobile_enabled` seguem a
  flag; `FCMTransport` sobre auth desligado não reivindica plataforma (push
  descartado, um aviso no log). `UserAuthService.require_mail_delivery()` faz
  as rotas de e-mail do `make_auth_router` responderem `503` antes de gravar.
  Regra nova de produção do `EmailSettings` ligado: host `mailpit`/`mailhog`,
  loopback:1025, `SMTP_HOST` default sem usuário, `SMTP_FROM_ADDR` default,
  vazio ou de domínio reservado (Gmail passa). `STORAGE_SECURE=false` passa
  com bucket privado atrás de `STORAGE_PUBLIC_ENDPOINT` HTTPS
  (`StorageSettings.private_plain_http_allowed`). RevenueCat só
  muda guard e listagem. Receita: `docs/recipes/system-checks.md`
  ("Ligar e desligar integrações"). Testes:
  `tests/settings/test_integration_flags.py`,
  `tests/storage/test_disabled_client.py`, `tests/utils/test_email_disabled.py`,
  `tests/push/test_fcm_disabled.py`,
  `tests/auth/test_email_integration_disabled.py`,
  `tests/exceptions/test_integration_disabled.py`.
- **Links de e-mail em produção** — `AuthSettings.production_violations`
  recusa os quatro `AUTH_*_URL_TEMPLATE` mandados por e-mail com host
  local/reservado ou sem `https` (pula com `EMAIL_ENABLED=false`).
  `is_reserved_domain` é compartilhado com a regra do `SMTP_FROM_ADDR`.
  Testes: `tests/settings/test_auth_link_guard.py`.
- **SMTP fora do ar vira `503 EMAIL_UNAVAILABLE`, v0.322.0** —
  `EmailUtils.send` e `send_many` traduzem falha de transporte
  (`aiosmtplib.SMTPException`, `OSError`, timeout, TLS) em
  `EmailDeliveryException` (`503`, sem `details`, causa encadeada), logando
  uma vez em `ERROR` só com host e porta. No `make_auth_router`: cadastro,
  troca/confirmação/verificação de e-mail e recuperação (depois da senha)
  respondem `503` e o rollback leva tudo; reenvio de ativação e reset de
  senha respondem o `202` de sempre, logam e não gravam token
  (`UserAuthService._issue_token_after_mail` manda antes de gravar). Regra de
  produção do `EmailSettings`: `SMTP_USE_SSL` + `SMTP_USE_TLS`,
  `SMTP_USE_SSL` na 587, `SMTP_USE_TLS` na 465. Receitas:
  `docs/recipes/email.md`, `docs/recipes/auth-flow.md` ("SMTP fora do ar").
  Testes: `tests/utils/test_email.py` (`TestTransportFailure`),
  `tests/auth/test_email_delivery_failure.py`,
  `tests/settings/test_integration_flags.py` (`TestEmailTLSModeRule`),
  `tests/cli/test_email_storage.py`.
- **Fan-out por consumidor, DLQ declarada antes dos assinantes e replay,
  v0.323.0 (#592)** — `QueueSpec.consumer(consumer, channel, exchange=...,
  dead_letter_exchange=...)` monta a fila `<consumer>.<channel>` ligada ao
  exchange pela chave do evento (`ExchangeSpec`, `ExchangeBinding`,
  `ExchangeKindEnum`), com dead-letter chaveado pelo nome da fila e
  `DeadLetterSpec.queue` (`<fila>.dlq`). `declare_topology()` declara e liga a
  DLQ, e o `connect()` roda isso **antes** do `start()`.
  `MessageBroker.publish(..., exchange=ExchangeSpec | str)` tipado, declarando
  o `ExchangeSpec` uma vez por conexão. `replay_dead_letters(spec |
  RetryTopology | nome, into=, limit=)` devolve à fila de origem pelo exchange
  padrão, `ack` depois do publish, sem os headers de morte. Receita:
  `docs/recipes/queue-tasks.md` ("Fan-out" e "Reprocessar a dead-letter
  queue"). Testes: `tests/queue/test_fanout.py`,
  `tests/queue/test_fanout_live.py` (RabbitMQ real, `make test-docker`).
- **CSRF no login do admin, v0.325.0 (#603)** — `POST /admin/login` exige o
  `csrf_token` que o `GET /admin/login` emite (`AdminLoginCSRF`: cookie
  assinado de 1 h, salt próprio, independente do `SessionStore`), conferido
  antes do throttle e da senha; recusa é `403` re-renderizado, sem gastar
  tentativa. `tempest_fastapi_sdk.testing.admin_login` / `admin_login_sync`
  logam em teste pelo formulário. Receita: `docs/recipes/admin.md` ("Defaults
  de segurança de sessão", "Logar em teste"). Testes:
  `tests/admin/test_login_csrf.py`.
- **Login e cadastro server-side, v0.325.0 (#602)** —
  `make_auth_pages_router` (login, `/login/mfa`, signup gerado do
  `signup_schema`, `/activate/{token}` que abre a sessão, reenvio, logout) sobre
  `UserAuthService` + `SessionAuth`; `make_session_user_dependency` /
  `redirect_to_login`; `FormCSRF` (double-submit por campo) e `is_local_path`;
  `Session.amr`. Throttle de login extraído para `auth/_login_flow.py`.
  Receita: `docs/recipes/auth-pages.md`. Testes:
  `tests/auth/test_auth_pages.py`.
- **Helpers de login do admin aceitam `httpx2`/`TestClient` no strict,
  v0.329.0 (#610)** — `admin_login` / `admin_login_sync` tipados por
  `AsyncFormClient` / `SyncFormClient` / `FormResponse` (`Protocol`s públicos
  em `tempest_fastapi_sdk.testing`), genéricos na resposta. Teste:
  `tests/testing/test_admin_login_typing.py` (mypy `--strict` sobre o uso de
  cada cliente).
- **Import preguiçoso da raiz, v0.329.0 (#611)** — `__init__` da raiz e de
  `utils` em PEP 562 (`_LAZY_ATTRIBUTES` + `__getattr__` escondido do checker
  + imports em `TYPE_CHECKING`); `tempest --help` 0,94 s → 0,14 s. Guard:
  `tests/test_lazy_init_guard.py`.
- **Storage em disco local, v0.328.0** — `LocalObjectStorageClient`
  (`storage/local_client.py`, sem extra) implementa o `SubjectStorageClient`
  inteiro sobre um diretório: `objects/<bucket>/<key>`, metadado (content type,
  metadata, ETag MD5) em `meta/<bucket>/<key>.meta.json`, escrita em `tmp/` +
  `os.replace`, chave e bucket validados e resolvidos dentro da base (symlink
  para fora é recusado), `LocalObjectNotFoundError` (`FileNotFoundError`,
  `code="NoSuchKey"`), `enabled=False` → `503`. Os links "presigned" apontam
  para a própria API (`sign_path`, propósitos separados para `GET` e `PUT`) e
  o `make_local_storage_router` os serve (`GET` pelo mesmo
  `object_download_response` do `AsyncMinIOClient.download_response`, com
  `Range`; `PUT` com teto em stream, `413` sem deixar arquivo).
  `StorageSettings` ganha `STORAGE_BACKEND` (`s3`/`local`), os
  `STORAGE_LOCAL_*`, `local_storage_kwargs()`, `build_storage_client()` e
  `local_storage_violations()` (segredo de dev, URL sem https, diretório
  relativo; as regras de S3 não rodam no backend local). Receita:
  `docs/recipes/local-storage.md`. Testes:
  `tests/storage/test_local_client.py`, `tests/storage/test_local_router.py`,
  `tests/settings/test_storage_settings.py::TestLocalBackend`.
- **Visual novo do admin, v0.331.0 (2026-10-26)** — `admin.css` reescrito sobre tokens
  (`--tempest-surface`, `--tempest-border`, `--tempest-*-soft` derivados por
  `color-mix()`): chrome claro com a marca à esquerda, sidebar com item ativo
  suave, cards de métrica, tabela com rolagem horizontal própria, form em
  grid de duas colunas com checkbox em switch, login centralizado. O
  `AdminTheme` passa a `header_bg="#ffffff"` e `radius="8px"`, ganha
  `header_fg` e escolhe o texto do header/sidebar pela luminância do fundo; o
  `dark_mode` cobre os cards e escurece o chrome padrão. `admin/display.py`
  formata célula e rótulo (`humanize_field`, `cell_view`: booleano em badge,
  UUID curto com o valor inteiro no `title`, datetime ao minuto com offset
  compacto, inteiro sem `.0`), e o plural do `verbose_name` segue o inglês
  regular (`Categories`). O link do CSS leva `?v=<sha256[:12]>` do arquivo,
  para o browser não servir a folha antiga depois de um upgrade. Validado em
  browser real (1440 e 390, burger, criação, busca, lens, dark mode). Testes:
  `tests/admin/test_display.py`.
- **Scheme público atrás de proxy, v0.331.0 (2026-10-26)** — `ServerSettings` ganha
  `SERVER_PUBLIC_SCHEME` e `api/middlewares/public_scheme.py` o
  `PublicSchemeMiddleware`, que carimba `scope["scheme"]` (`ws`/`wss` no
  websocket, `lifespan` intocado). Declarado em vez de lido de
  `X-Forwarded-Proto` porque porta publicada deixa forjar header encaminhado.
  Veio do `alofans-api` (commit `a3f4cb9e`), onde cada serviço tinha a sua
  cópia; o `transport-backend` não tinha e o login do admin aparecia como não
  seguro em produção. O `make_admin_router` loga `WARNING` no login servido
  como `http` em host público com `cookie_secure=True`, e o template do
  `tempest new` registra o middleware. Receita: `docs/recipes/security.md`.
  Testes: `tests/api/test_public_scheme_middleware.py`,
  `tests/admin/test_login_scheme_warning.py`,
  `tests/settings/test_public_scheme.py`.
- **Upload com teto e download com tipo assinado no storage, v0.331.0 (2026-10-26)
  (#637)** — `presigned_post_policy` no `AsyncMinIOClient` (policy S3 com
  `eq key`, `eq Content-Type` e `content-length-range`; assinatura local, sem
  rede, com o `DeprecationWarning` do `datetime.utcnow()` do minio 7.2.20
  silenciado no ponto da chamada) e no `LocalObjectStorageClient` (rota
  `POST` multipart no `make_local_storage_router`, limites amarrados à
  assinatura por `bound_purpose`); `SubjectObjectStorage.presign_post`;
  `filename`/`media_type`/`as_attachment` assinados no `presigned_get_url` dos
  dois backends e no `presign`. `prune_orphan_enum_schemas` remove do OpenAPI
  o enum que o FastAPI publica sem `$ref` (o `ImageMediaTypeEnum` do
  `image_media_type_field`); o scaffold chama. Testes:
  `tests/storage/test_presign.py`, `tests/storage/test_local_presign.py`,
  `tests/storage/test_presign_live.py` (docker), `tests/api/test_openapi_pruning.py`.
- **Busca do admin por trecho, v0.331.0 (2026-10-26) (#635)** — `?q=` da lista e do
  export passa por `like_search_condition` (ILIKE escapado por palavra, OR
  entre `search_fields`, todas as palavras) via `where=` do `paginate`, em vez
  de `filters[field] = q` (igualdade com AND). Teste:
  `tests/admin/test_search.py` (8 dos 10 casos falham no código antigo).
- **DLQ sem `AckPolicy` no serviço, v0.332.0 (2026-10-27) (#642)** — `ack_policy`
  nomeado em `MessageBroker.on`/`register`, `subscribe` e `Consumer`; spec com
  dead-letter fixa `REJECT_ON_ERROR` no assinante (vence o `ack_policy` do
  broker) e recusa `ACK`/`ACK_FIRST`/`NACK_ON_ERROR`. O default do FastStream
  0.7.5 já era `REJECT_ON_ERROR` (`rabbit/subscriber/config.py`), então o
  ganho é a garantia, não o comportamento padrão. Testes:
  `tests/queue/test_dead_letter_ack_policy.py`,
  `tests/queue/test_fanout_live.py` (`test_a_broker_wide_nack_still_dead_letters`).
- **Idioma da documentação das rotas, v0.332.0 (2026-10-27) (#643)** — `API_DOCS_LOCALE`
  no `ServerSettings` (`en-US`/`pt-BR`, normalizado por
  `normalize_docs_locale` em `core/docs_locale.py`, língua desconhecida
  recusada) e `docs_locale=` nas factories. Catálogo em `api/route_docs/`
  (`en_us/` e `pt_br/`, `auth.py` + `platform.py` cada), lido por
  `RouteDocs.summary/description/text`; o inglês é o texto que estava inline,
  movido sem mudar um byte. Cobre auth, SSE, push, web push, health, logs,
  tool-spec, app errors, sessions, PDF e voz. Fora: chat, genai (inclusive o
  pipeline), agents, modelops, reviews, vision, wallet, hostbridge, os
  webhooks de integração e os assets do SSR. Receita:
  `docs/recipes/auth-flow.md`. Testes: `tests/api/test_route_docs.py`,
  `tests/test_route_docs_coverage_guard.py`.
- **E-mail de auth em background, opt-in, v0.332.0 (2026-10-27) (#644)** —
  `AUTH_SEND_EMAILS_IN_BACKGROUND`; `auth/email_delivery.py` liga o
  `BackgroundTasks` do request a uma `ContextVar` por dependência async do
  `make_auth_router`, e `UserAuthService._send_email` agenda nela (ou aguarda,
  fora de request). Default síncrono mantido por decisão do usuário. Teste:
  `tests/auth/test_email_background.py` (tempo medido com uvicorn real).
- **E-mails de auth com visual novo e marca, v0.332.0 (2026-10-27) (#645)** —
  `auth/templates/_email_layout.html` (tabela, estilo inline, preheader,
  `color-scheme`) estendido pelos 5 e-mails nas duas línguas;
  `UserAuthService._render_email` põe `brand` no contexto a partir de
  `AUTH_EMAIL_BRAND_NAME`/`_COLOR`/`_LOGO_URL`/`AUTH_EMAIL_FOOTER_TEXT`;
  `utils/color.py` (`relative_luminance`, `is_light`) compartilhado com o
  `AdminTheme`. Validado em browser (800/375 px, claro/escuro, marca escura,
  clara e ausente) — a cor clara expôs o link ilegível, que ganhou
  `link_color`. Teste: `tests/auth/test_email_templates.py`.
- **Idioma da documentação das rotas nos routers restantes, v0.333.0 (2026-10-27)
  (follow-up do #643, PR #653)** — `docs_locale=` em chat, genai, pipeline de AI chat, agents,
  hostbridge, modelops (`make_prediction_router`), reviews, vision, wallet,
  assets do SSR (`make_htmx_router`, `make_web_app_router`) e webhooks de
  integração (zap, RevenueCat): 65 operações. Catálogo em
  `api/route_docs/{en_us,pt_br}/ai.py` + `apps.py`; o inglês fica `None`
  (nome da função + docstring, como antes), exceto o `summary` que o webhook
  da RevenueCat já declarava. Documento inglês idêntico byte a byte ao da
  0.332.0 nos 21 routers que renderizavam lá (de 24 no catálogo). De quebra, `/openapi.json` voltou a renderizar com
  agents/genai/ai-chat montados (`StreamingResponse` só sob
  `TYPE_CHECKING`). Testes: `tests/api/test_route_docs.py`,
  `tests/test_route_docs_coverage_guard.py`, apps em
  `tests/api/route_docs_apps.py`.

## Inbox do zap-api: claim, status e envio (v0.334.0)

`integrations.messaging.zap.inbox`, escrito à mão. Fecha o "Fora de escopo"
da v0.302.0 (persistência/idempotência do consumidor): o Passo 3 da receita
`zap-inbound` era ~250 linhas que todo consumidor reescrevia, e o
`punk-store` reescreveu com `exists` antes do insert, `String(255)`
obrigatório em `text` e status sem `update`.

- `ZapInboundMessageMixin` (`message_id` `UNIQUE`, `chat_key`, `push_name`,
  `text` `Text` nulo, `media_type`) e `ZapDeliveryMixin` (`outbound_id`
  `UNIQUE`, `chat_key`, `idempotency_key` `UNIQUE`, `status`, `error`).
- `ZapInbox(messages, deliveries, client, *, accepted_servers=...)`:
  `claim` (o `UNIQUE` é o claim, sem `exists`), `track` (upsert por
  `outbound_id` com `is_forward_transition`, cria a linha do callback que
  chega antes do envio) e `send_text` (uma linha por `idempotency_key`, sem
  regredir o status que o `track` já gravou).
- `ZapInboundOutcomeEnum`, `ZapStatusOutcomeEnum`; `ZapSendFailedException` (502,
  `ZAP_SEND_FAILED`).
- Testes: `tests/integrations/messaging/zap/test_inbox.py`.
- Fora de escopo: decidir a resposta (regra do consumidor) e baixar mídia
  (continua `client.get_message_media`).

## Parcelas do cartão no Mercado Pago, v0.337.0 (2026-10-30)

Issue #502, segunda metade. A trava de "só 1x" da vendedora de teste era o
BIN do Visa de teste, não a conta: o Amex de teste parcela de 1x a 18x, e uma
cobrança 3x de R$ 1.000,00 foi medida (`vendor/mercadopago-evidence.md` §10).
`CardCharge` ganhou `installment_amount_cents` e `payer_total_cents` (o
`paid_amount` do pagamento, juros incluídos); `CardChargeRequest.amount_cents`
passou a documentar o que o provedor faz — recebe o preço e soma os juros. A
mesma seção registra a conta real liberada para Orders e o shape mínimo do
`transaction-intents` em modo de teste (#499, ainda sem `PayoutProvider`).


## Efeitos sonoros e música (0.339.0)

`AudioGenerator` em `genai/audio_generation.py`, extras `[genai,genai-sound]`
(`[genai-sound]` = `diffusers`), rota `POST /audio` no `make_genai_router`.
Funciona com `cvssp/audioldm-s-full-v2` (efeitos) e `ucsd-reach/musicldm`
(música; medido: gera no `transformers` 4.57.6, recusado no 5.22.1); AudioLDM2 e Stable Audio são
recusados na carga. As classes AudioLDM/MusicLDM estão em
`diffusers/pipelines/deprecated` (código congelado).

## Áudio, rodada 3 (0.340.0)

`OllamaSpeech.stream_speech` sobre o novo `HTTPClient.stream_bytes`;
`MusicGenerator` com `musicgen-melody` (`melody=`). Medido e documentado,
sem código novo: `suno/bark` grande (mais lento que o small no mesmo PT).
Fora, de propósito: Kokoro (o `kokoro-onnx` 0.6.1 exige Python `<3.14` e
espeak nativo) e Stable Audio (gated; depende de aceite da licença no HF).

## Segurança, rodada 3 (0.340.0)

Perguntas abertas da rodada 2 fechadas: colunas de controle no
`SIGNUP_PROTECTED_FIELDS`; `--audit-model` no `tempest user set-password`;
poda de endpoint Web Push recusado por DNS após N vezes (exceto push service
de navegador); envelope SSE com o prefixo de quem publicou (prefixos
aninhados); `BaseSearchSchema` espelhando `searchable_columns`.

## Voz com Bark (0.340.0)

`BarkSpeech` em `genai/audio/bark.py`, extra `[genai]`, pesos MIT, vozes PT.
Serve o `/tts` via `SpeechSynthesizer`. Divide o texto por frase porque uma
chamada para em 13,95 s; ~2,5x mais lento que tempo real em bf16. Fora de
escopo: stream por pedaço. `suno/bark` (o grande) foi medido e documentado,
sem código novo.

## Música com MusicGen (0.340.0)

`MusicGenerator` em `genai/music_generation.py`, extra `[genai]` (sem
`diffusers`), atrás do protocolo `SupportsAudioGeneration` que a rota
`/audio` aceita. Recusa duração acima de 40,96 s (janela do decoder; passar
dela envenena o CUDA do processo), `steps` e `negative_prompt`. Seed global
via `torch.manual_seed`. `musicgen-melody` (`melody=`) entrou na mesma versão
(ver "Áudio, rodada 3").

## Voz e transcrição pelo Ollama (0.339.0)

`OllamaSpeech` em `genai/ollama_speech.py`, extra `[genai-ollama]`:
`synthesize` (`/v1/audio/speech`, WAV com cabeçalho corrigido ou PCM),
`transcribe` (`/v1/audio/transcriptions`, só modelo com capacidade `audio`,
como o `lfm3-audio`) e `voices` (`/api/show`). Medição, licenças e fontes na
receita `genai` ("Voz pelo Ollama" e "Escolher modelo de voz e áudio").
Serve `/tts` e `/transcribe` do `make_genai_router`, que agora tipa esses
parâmetros pelos protocolos `SpeechTranscriber` / `SpeechSynthesizer`
(`genai/audio/backends.py`). `400` do daemon vira `ValidationException`
(422); `language` diferente de `None` é recusado. Fora de escopo, de
propósito: stream de bytes de áudio (o `HTTPClient.stream` entrega linhas) e
`prompt` na transcrição (o daemon não usa).

## Slides, gabaritos e Markdown em PDF (0.338.0)

`tempest_fastapi_sdk.slides`, portado do `slide-generator` do Leviathan
(serviço separado que o Leviathan proxiava). Extras `[slides]` (no `[all]`) e
`[slides-mermaid]` (fora do `[all]`, pede `playwright install chromium`).

- Decks: `parse_slides` → `SlideDeck`; `SlideRenderer` com `html` /
  `markdown` (síncronos) e `pdf` / `pptx` / `docx` (`async`, thread,
  `max_concurrent`). PPTX leva as notas no painel de notas; DOCX é o roteiro
  do apresentador. Seção grande quebra em 6 tópicos ou 700 caracteres de
  parágrafo por slide.
- Gabaritos: `parse_answer_key` → `AnswerKey`; `AnswerKeyRenderer` com
  `html` / `markdown` / `pdf` / `docx`. Tag HTML do texto removida em todo
  formato.
- Vocabulário: `SlideVocabulary` / `AnswerKeyVocabulary` (marcadores e
  rótulos, padrão inglês; pt-BR é um vocabulário que o serviço passa).
- Markdown → PDF: `MarkdownPdfRenderer.render` / `render_archive`, folha de
  estilo como parâmetro (`DEFAULT_MARKDOWN_CSS`, `ABNT_MARKDOWN_CSS` com as
  margens da NBR 14724 corrigidas). Assets negados por padrão via
  `AssetPolicy`; `AssetRefused` daqui leva só `refused_count`. Zip limitado
  por entradas e tamanho declarado antes de extrair. Mermaid opcional, fixado
  em `mermaid@10.9.8`, com caixa de erro quando não desenha.
- Erros: `SlideSourceEmptyError`, `SlideSourceTooLargeError`,
  `MarkdownArchiveError` (catálogo pt-BR + en-US).
- Testes: `tests/slides/`. Receita: `docs/recipes/slides.md`.
- Fora de escopo: router pronto (a receita mostra as rotas à mão) e OCR.

## Segurança, rascunhos antigos (v0.341.0)

Dois GHSA de outubro que continuavam abertos: `verify_signature` do Mercado
Pago e as duas fábricas de dependency conferem o `ts` por padrão
(`DEFAULT_TOLERANCE_SECONDS = 300.0`; `None` volta ao upstream); o
`SheetWriter` grava toda `str` como texto (`inlineStr`), e fórmula viva vai
em `Formula`. No `.xlsx` só o `=` era vetor — `+ - @` já saíam como texto,
medido no XML gravado pelo `openpyxl` 3.1.5.

## Segurança, `ENV` e `X-Token` (v0.342.0)

Os três GHSA "só em produção" (JWT placeholder, CORS `*` com credenciais,
`TOKEN_SECRET` vazio) já eram recusados pelo guard com `ENV=production`; o
buraco era o default `ENV=development`. `ENV` virou obrigatório, e o
`UserAuthService` sem `EnvironmentSettings` lê `ENV` do ambiente e trata
ausência como produção. Recusado: `AuthSettings` herdar `EnvironmentSettings`
— quebra o MRO de todo `Settings(EnvironmentSettings, AuthSettings, ...)`.
`make_token_dependency` / `require_x_token` recusam segredo vazio com
`ValueError`, no contrato que o `make_logs_router` já tinha
(`allow_unauthenticated=True` como opt-out).


## Plugin do mypy para `use_enum_values` (v0.345.0)

`tempest_fastapi_sdk/mypy.py`. Hook de MRO grava em `TypeInfo.metadata` se a
classe guarda valor de enum (`model_config` do corpo ou herdado — sobrevive
ao cache incremental); hook de atributo tipa a leitura do campo como o valor;
hook de assinatura deixa o construtor aceitar membro ou valor. Os hooks só
respondem para modelo/campo que qualifica, porque o mypy guarda só o primeiro
plugin que responde. Fora: pyright/Pylance (não rodam plugin) e construtor
por genérico subscrito (`Model[T](...)`, sem nome para hook).

## QR code do cadastro de MFA (v0.345.0, #703)

`provisioning_qr_terminal(uri)` desenha o `otpauth://` em meio-bloco para o
terminal (49 colunas × 25 linhas para uma URI de 95 caracteres, 61 colunas
para uma de 159, com `segno` 1.6.6) e `provisioning_qr_data_uri(uri,
kind="svg" | "png")` devolve o `data:` URI em base64. Os dois vivem em
`utils/totp.py`, sobre o `segno`, que entra no extra `[mfa]`. O
`POST /auth/mfa/enroll` ganha `provisioning_qr` (SVG), ligado por padrão e
`None` sem `segno`; o `tempest user create --require-mfa` imprime o QR antes
da URI. Testes: `tests/utils/test_totp_qr.py` (lê cada formato de volta à
matriz e decodifica com `zxing-cpp`), `tests/auth/test_mfa_qr.py` e
`tests/cli/test_user_mfa.py`. Receita: seção "QR code" de
`docs/recipes/mfa.md`.

## Cifra em repouso do storage local (v0.346.0, #714)

`storage/local_crypto.py`: formato e cifra do `encryption_keys` do
`LocalObjectStorageClient`. AES-256-GCM (`cryptography`, extra
`[storage-encryption]`) em blocos de 64 KiB, construção STREAM (nonce =
prefixo aleatório de 7 bytes + contador de 4 + marca de último bloco; AAD =
cabeçalho + `<bucket>/<key>`). Cabeçalho `TFSDKENC` + versão + id da chave +
prefixo; o tamanho em claro sai do tamanho do arquivo, sem decifrar. Escrita
(`put_object`, `write_stream`, `PUT`/`POST` assinados) cifra; leitura
(`stream_object`, `download_response`, `GET` assinado com `Range`) decifra só
os blocos do intervalo e autentica o primeiro antes de devolver o stream.
`StorageIntegrityException` (`500 STORAGE_INTEGRITY_ERROR`, `reason`),
`allow_plaintext_read`, `encrypt_existing`, `reencrypt`, `list_buckets`;
`STORAGE_LOCAL_ENCRYPTION_KEYS` / `STORAGE_LOCAL_ALLOW_PLAINTEXT_READ` no
`StorageSettings` (produção sem chave = `WARNING`, não violação);
`tempest storage encrypt-local` / `reencrypt-local`. ETag com cifra = MD5 do
arquivo cifrado. Fora: metadado (nome, content type, metadata) segue em claro.
Receita: seção "Cifra em repouso" de `docs/recipes/local-storage.md`. Testes:
`tests/storage/test_local_encryption.py`,
`tests/storage/test_local_encryption_router.py`,
`tests/settings/test_storage_encryption_settings.py`,
`tests/cli/test_storage_encryption_cli.py`.

## Metadados de imagem (v0.346.0, #713)

`strip_image_metadata` em `utils/images.py`, extra `[image]` (`pillow`):
recodifica JPEG/PNG/WEBP/GIF/BMP no mesmo formato só com os pixels e a
transparência (EXIF, XMP, IPTC, ICC, comentário, `tEXt`/`iTXt`/`zTXt` saem),
orientação aplicada antes com `exif_transpose(in_place=True)`. Teto de pixels
lido do cabeçalho antes do `load()`; o `MAX_IMAGE_PIXELS` global do Pillow não
é tocado, e o `DecompressionBombError` dele vira `ImageTooLargeException`.
Decisões: animação volta como primeiro quadro; WEBP sem perda (`VP8L`, lido
nos cabeçalhos de chunk) continua sem perda; HEIC recusado com `415`.
Medido no Pillow 13.0.0, JPEG de 8000 x 6000: pico de memória +186 MB em pé,
+368 MB com rotação de 90°. Erros em `exceptions/image.py`. Testes:
`tests/utils/test_images.py` (imagens geradas no teste, sem binário). Receita:
`docs/recipes/image-metadata.md`.

## Segredo revelado uma vez no admin (#718)

`AdminSecret(label, value)` em `admin/actions.py` (valor fora do `repr`) e
`AdminActionResult.secrets` (tupla; lista aceita). Com segredo, o
`POST /admin/m/{slug}/bulk` de ação customizada faz `commit` da sessão e
renderiza `action_secrets.html` com status `200` em vez do redirect com
`?flash=`, com `Cache-Control: no-store`, `Pragma: no-cache` e
`Referrer-Policy: no-referrer`. Recarregar reenvia o `POST` e roda a ação de
novo. Testes: `TestActionSecrets` em `tests/admin/test_actions.py` (o do commit
falha sem o commit). Receita: "Mostrar um segredo uma vez" em
`docs/recipes/admin.md`.

## Áreas de indicadores no admin (#732)

`admin/metrics.py`: `MetricsArea` (schema + `provider(session)` + `method`
sem argumento, `thresholds`, `units`, `slug` do título), `Threshold`
(`level()` inclusivo na faixa melhor, `lower_is_better`), `MetricLevelEnum`.
Rota `GET /admin/metrics/{slug}` em `admin/router.py`, superfície
`AdminSurfaceEnum.METRICS`, links na sidebar (`base.html`), card extraído
para a macro `metric_card` (`_macros.html`) e o descritor para
`dashboard.card_entry`, compartilhados com `dashboard_cards`. Cores por
`--tempest-success`/`--tempest-warning`/`--tempest-danger` (warning ganhou
`-soft` e valor no dark). Decidido fora da v1: seletor de período, tendência
derivada de dois campos, cache. Testes: `tests/admin/test_metrics_area.py`.
Receita: "Áreas de indicadores" em `docs/recipes/admin.md`.

**Período e série (v0.389.0, #822).** O seletor de período saiu:
`MetricsArea(date_range=DateRangeFilter(default_days, max_days))` em
`admin/metrics.py` (`DateRange`, `DateRangeError`, `DateRangeProblemEnum`),
`?start=&end=`, "hoje" no `display_timezone`, recusa em `400` sem chamar o
service, chamada sem argumento preservada sem filtro. A página é montada em
`admin/metrics_page.py` (`build_metrics_page`), não no router.
`admin/series.py`: `MetricSeries` (linha/barras, `show_total`/`show_average`)
entra em `CardData`, desenhada em SVG inline pela macro `metric_card`
(`series_view` calcula a geometria numa caixa 0..100; rótulos do eixo em HTML,
no máximo `MAX_TICKS`=6; marcador até `MARKER_LIMIT`=31 pontos). Testes:
`tests/admin/test_metrics_period.py`, `tests/admin/test_series.py`. Receita:
`docs/recipes/admin/dashboard.md`. Ainda fora: tendência derivada de dois
campos, cache, filtros além de data.

## `tempest generate --standard` (#718)

`cli/standard.py` (`apply_standard`), ligado em `tempest generate --standard`
por `generate.regenerate_standard`. Peças aditivas saem dos templates do
`tempest new` (`ADDITIVE_TEMPLATES`), puladas quando existem ou quando o
módulo plano irmão existe (`core/constants.py`). `core/exceptions.py` vira
pacote por status: o status vem de importar o módulo num subprocesso
(`introspect_exceptions`), as classes são copiadas verbatim com só os imports
que usam (relativo ganha um nível), base local em outro módulo vira import
irmão, ciclo recusa. Contrato congelado gerado da mesma introspecção.
`ruff` no `PATH` ordena e formata o que foi escrito. Testes:
`tests/cli/test_standard.py` (rodam o pytest gerado dentro do projeto).
Receita: "Projeto existente" em `docs/service-standard.md`.

## Event sourcing: `EventStore` com backend SQL e KurrentDB

`tempest_fastapi_sdk/eventsourcing/` (pacote de topo, alcançado pelo caminho,
como `wallet`): `events.py` (`DomainEvent`, `EventRegistry`, `EventMetadata`,
`RecordedEvent`, `AppendResult`, `Snapshot`, `StreamStateEnum`,
`UnknownEventTypeError`), `store.py` (protocolo `EventStore`), `models.py`
(tabelas abstratas de evento, stream, snapshot e checkpoint), `sql.py`
(`SqlEventStore`: `UPDATE` condicional da linha do stream antes de inserir,
advisory lock de transação no PostgreSQL para `$all` sem buraco, `session=`,
`outbox_model=` grava no outbox na mesma transação), `kurrentdb.py`
(`KurrentDBEventStore`, extra `[kurrentdb]`, cliente importado só dentro das
funções), `aggregate.py` (`Aggregate`, `AggregateRepository`) e
`projection.py` (`ProjectionRunner`, `CheckpointStore`,
`SqlCheckpointStore`, `InMemoryCheckpointStore`).
`WrongExpectedVersionException` em `exceptions/eventsourcing.py`, no topo e no
catálogo i18n. Fora de propósito: subscriptions persistentes do KurrentDB (use
`store.client`) e upcasting de evento. Testes: `tests/eventsourcing/` —
concorrência real (transação aberta + `pg_stat_activity`, 8 escritores × 20
rodadas) em SQLite e PostgreSQL 16, a sequence que deixaria uma projeção pular
evento, e a suíte viva do KurrentDB 26.2.3 rodada no piso (1.3.0) e no 1.3.6 do
cliente (`test_kurrentdb_matrix.py`). Receita: `docs/recipes/event-sourcing.md`.

## Kafka pela fachada do `MessageBroker`

`publish(key=...)` / `Publisher.publish(key=...)` (partição; `str` vira
UTF-8), `group_id` e `auto_offset_reset` (`OffsetResetEnum`, em
`queue/topology.py`) em `@mq.on`, `@subscribe`, `Consumer` e `Subscription`,
montados por um caminho só (`MessageBroker._consumer_options`) para o
decorator e o `register`. Recusa: knob de Kafka fora do Kafka e `prefetch`
fora do RabbitMQ (`UnsupportedTopologyError`); política que commita sem grupo
(`ValueError`). Dedup: `MESSAGE_ID_HEADER` em `queue/dedup.py` para
transporte sem campo `message_id` (Kafka, NATS, Redis), e
`tópico:partição:offset` para registro Kafka sem o header. Extras
`[queue-kafka]` (com `aiokafka>=0.10.0`: o 0.9.0, que o FastStream aceita,
não sobe consumidor), `[queue-nats]`, `[queue-redis]`; `_require` de cada
construtor aponta o seu. Conexão pelo ambiente: `KafkaSettings` (em
`settings.mixins`, com `KafkaSecurityProtocolEnum` e
`KafkaSaslMechanismEnum`) — seeds, client id, protocolo, mecanismo SASL,
usuário/senha (`SecretStr`) e arquivos TLS; `kafka_ssl_context()` monta o
`ssl.SSLContext` e `kafka_kwargs()` devolve `security` (objeto de
`faststream.security`, importado dentro do método) + `client_id`.
`MessageBroker.kafka_from_settings(settings)` junta os seeds posicionais;
`MessageBroker.kafka()` sem seed levanta `ValueError`. Combinação que o
protocolo ignoraria é `ValidationError`; `production_violations` recusa
`SASL_PLAINTEXT` + `PLAIN` e senha SASL vazia. Não há `from_settings`
genérico do `MessageBroker` — só o `TaskQueue` mapeia esquema de URL, e ele
continua recusando `kafka://`. O scaffold do `tempest new` não tem Kafka (nem
serviço no compose nem bloco no `.env.example`).
Testes: `tests/queue/test_kafka.py` (unidade, `TestKafkaBroker`),
`tests/queue/test_kafka_live.py` (Kafka 3.9.1 em docker) e
`tests/queue/test_kafka_matrix.py` (o live sob FastStream 0.7.5 + `aiokafka`
0.10.0 e sob FastStream 0.7.8), `tests/settings/test_kafka_settings.py` e
`tests/queue/test_kafka_from_settings.py`. Receita: "Kafka: chave, grupo e
commit" e "Conexão pelo ambiente — `KafkaSettings`" em
`docs/recipes/queue-tasks.md`.

## Busca aproximada e cidades em texto (2026-11-12)

`tempest_fastapi_sdk/text/` (normalize, similarity, fuzzy) sem dependência:
OSA-Levenshtein com `limit`, `FuzzyIndex` com índice invertido de trigramas e
filtro `shared >= |Q| - 4d` (lossless; com o limite ≤ 0 varre todos os nomes,
o que a auditoria achou faltando; `tests/text/test_text.py` compara com força
bruta em 300 consultas por cutoff de 0.5 a 0.9). `geo/municipalities.py` +
`geo/_br_municipalities_data.py` (gerado, CSV numa constante, 5571 linhas,
hash fixado): IBGE (nome/UF) + kelvins (coordenada/capital/alias, MIT).
Desde 2026-11-20 (tempest-react-sdk#677) a kelvins é lida do commit fixado
`503e2f70` com SHA-256 do CSV e do LICENSE, teto de tamanho e parse estrito; 5
sedes da fonte fora do próprio município (malha IBGE 2022) usam o centróide do
react-sdk, com `Municipality.point == "centroid"`; paridade das 5571
coordenadas com o `br-seats.json` fixada em `tests/geo/test_br_seat_source.py`.
`find_municipalities_in_text`: janelas de até 7 tokens, exato e depois fuzzy
(até 4 tokens, `cutoff=0.85`), UF ou nome de estado logo depois confirma e
consome o trecho, `LOCATIVE_CUES` + maiúscula + UF distinguem lugar de
palavra comum (`UNCUED_SINGLE_WORD_FACTOR`), regiões do DF vêm do
`br_locations.json` existente. Decisão do usuário: Python puro (sem
rapidfuzz) e homônimos sem UF empatados (sem população). Medido: 45,9 ms a
primeira chamada, 0,1-3,3 ms por frase. Receita: `docs/recipes/fuzzy-matching.md`.

## Busca por significado e tools de agente (2026-11-12)

`genai/rag/name_search.py`: `SemanticNameIndex` (embed em lote via
`_embed_passages`, consulta via `_embed_query`, vetores normalizados, produto
matricial com NumPy ou loop puro) e `HybridNameIndex` (FuzzyIndex de
palavras ≥ `MIN_LEXICAL_WORD_LENGTH`, nota = média da melhor similaridade por
palavra da consulta; RRF com o lado semântico). `agents/search_tools.py`:
`name_search_tool`, `municipality_search_tool` (com `uf`, filtra o achado da
frase; a primeira versão buscava a frase inteira como nome e falhou 2 de 11
vezes, achado da auditoria). Validado com modelos reais no Ollama local
(`nomic-embed-text`, `qwen2.5:3b`: 20/20 com a correção). Testes com embedder
determinístico de conceitos: `tests/genai/test_name_search.py`,
`tests/agents/test_search_tools.py`. Empilhado sobre o PR da busca em texto
(#749).

## Escolhas em coluna String no admin (2026-11-13)

`AdminModel(choices=)` em `admin/config.py` (`ChoiceSource`,
`_normalize_choices`, `_choice_options`), select em `build_form_fields` e
recusa em `parse_submission` (`admin/forms.py`). Motivo: o `kind` da
`WalletEntryModel` é `String(64)` (vocabulário aberto) e aparecia como texto
livre. Validado no browser com a `WalletEntryModel` real. Testes:
`tests/admin/test_choices.py`.


## "Sair agora" no pedido de viagem (#759, 2026-11-13)

`NOW_PHRASES` em `geo/trip_vocabulary.py` (agora, agora mesmo, já,
imediatamente, o quanto antes, o mais rápido possível, neste/nesse momento,
por token inteiro) e `TripIntent.departure_now` em `geo/trip_intent.py`: sem
outra data, a frase vira `departure_date=today`; data dita (ou impossível)
vence, e `departure_now` só fica `True` quando a data final é hoje ("hoje
agora", "sexta" numa sexta). Sem hora: o parser recebe `date`, e o
"a partir de agora" é do caller. "picos teresina agora mesmo" não precisou de
fallback novo: tirado o "agora mesmo", a regra de cidades em ordem que já
existia (`_fill_without_markers`, só cidades na frase) resolve. Testes:
`tests/geo/test_trip_intent.py` (4 linhas na tabela, agora 65, e
`NOW_CASES`). Receita: "Sair agora" em `docs/recipes/fuzzy-matching.md`.

## Mercado Pago simulado, offline (0.360.0, 2026-11-14)

`testing/fakes/mercado_pago/`: `FakeMercadoPagoOrdersAPI` (`orders_api.py`,
handler do `httpx` com estado para `/v1/orders` — create idempotente, read,
cancel, capture, refund — e transições `pay`/`expire`/`fail`/... que devolvem
a entrega assinada), `build_mercado_pago_delivery` / `MercadoPagoDelivery`
(`delivery.py`, assina por `sign_manifest`, sem segunda cópia da regra) e
`make_fake_orders_app` (`server.py`, o mesmo handler sobre HTTP com rotas de
controle em `/_fake`). O adapter real roda sobre o fake sem mudança: ele já
recebia `HTTPClient`, e `HTTPClient` recebe `transport`. Para o teste manual,
`MERCADOPAGO_BASE_URL` no `MercadoPagoSettings` e o CLI
`tempest mercado-pago fake-api` / `simulate-webhook` (`cli/mercado_pago.py`).
Os simuladores de `test_contract.py` e `test_refund_contract.py` foram
promovidos a este fake. Testes: `tests/testing/test_fake_mercado_pago.py`,
`tests/integrations/payment/adapters/test_mercado_pago_simulated_flow.py`,
`tests/cli/test_mercado_pago.py` (dois uvicorn reais no loopback),
`tests/settings/test_mercado_pago_base_url.py`. Receita: nível 1 de
`docs/recipes/mercado-pago-webhooks.md`.

### A rota pronta, a simulação para o front e o saque manual (2026-11-14)

`integrations/payment/adapters/mercado_pago_router.py`:
`make_mercado_pago_router` (webhook sobre a dependência existente, rotas
`/dev/mercado-pago/...` com `simulate=True`, saque com `withdraw=`) e
`MercadoPagoWithdrawConfig`. `mercado_pago_simulation.py`:
`mercado_pago_provider_for`, `simulation_api_for`, o gate de `ENV`
(`ensure_simulation_allowed`) e as rotas de simulação, que entregam o webhook
pela rota do próprio app (`httpx.ASGITransport`). `wallet/manual_payout.py`:
`ManualPayoutProvider` (e-mail ao administrador, chave mascarada no log,
`format_brl`, `mask_pix_key`); `wallet/manual_payout_models.py`:
`BaseManualPayoutModel`, `ManualPayoutStatusEnum`, `make_manual_payout_model`.
`admin/manual_payout.py`: `manual_payout_admin` e a ação "Marcar como pago";
no admin genérico, `upload_accept`, `validate_edit` e a rota de download de
upload. `PayoutRequest.payee_id`. Testes:
`tests/integrations/payment/adapters/test_mercado_pago_router.py`,
`tests/wallet/test_manual_payout.py`, `tests/admin/test_manual_payout_admin.py`.
Receitas: `mercado-pago-webhooks` (rota pronta, front em desenvolvimento,
saque manual), `admin` (`upload_accept`, `validate_edit`, preset), `wallet`
(`ManualPayoutProvider`).

### Simulação remota e busca por `external_reference` (#767, 2026-11-14)

`mercado_pago_simulation.py`: `MercadoPagoSimulationBackend` (protocolo:
`list_orders`, `find_order`, `apply`), o adaptador em memória sobre
`FakeMercadoPagoOrdersAPI` e `RemoteMercadoPagoSimulation`, que fala com o
prefixo de controle de um `tempest mercado-pago fake-api` (cliente
`httpx.AsyncClient` injetável). `make_mercado_pago_router` ganhou
`simulation_url=` e `simulation_client=`: API e worker em processos
diferentes, ambos com `MERCADOPAGO_BASE_URL` no `fake-api`, veem a mesma order
e o dev simula pay/expire/refund pelo `correlation_id`.
`FakeMercadoPagoOrdersAPI.find_order_id` resolve id ou `external_reference`
(a mais recente vence); `make_fake_orders_app` ganhou
`GET /_fake/orders/{reference}` e o `POST` de transição aceita a referência;
`simulate-webhook --order-id` também. `mercado_pago_kwargs()` omite o
`Authorization` com token vazio. O estado persistente do `fake-api` saiu
depois, em SQLite: ver "Mercado Pago simulado sobrevive a reinício".
Testes: `tests/integrations/payment/adapters/test_mercado_pago_remote_simulation.py`
(`fake-api` em subprocesso pelo CLI real, worker em outro subprocesso),
mais casos em `test_mercado_pago_router.py`, `test_fake_mercado_pago.py`,
`tests/cli/test_mercado_pago.py` e `test_mercado_pago_base_url.py`. Receita:
"API e worker em processos separados" em `mercado-pago-webhooks`.

### Saque manual: recusar com devolução e hooks de histórico (#768, 2026-11-14)

`wallet/manual_payout_service.py`: `ManualPayoutService` com `mark_paid(row_id,
end_to_end_id=None, *, actor, require_receipt)` e `reject(row_id, reason, *,
actor)`, os dois atômicos sobre `PENDING` (`UPDATE ... WHERE status =
'pending'`); `reject` devolve o valor numa linha `WITHDRAW_REFUND` pelo
`WalletLedger` no mesmo commit. `ManualPayoutHooks` (`on_requested`,
`on_canceled`, `on_paid`, `on_rejected`, protocolo `ManualPayoutHook`) roda
dentro da transação de cada transição — o `ManualPayoutProvider` aceita
`hooks=` para os dois primeiros. `ManualPayoutStatusEnum.REJECTED` e as colunas
`end_to_end_id`, `rejection_reason`, `rejected_at`, `rejected_by`. Exceções
`ManualPayoutNotFoundException` (404), `ManualPayoutNotPendingException` (409),
`ManualPayoutReceiptMissingException` (409). `admin/manual_payout.py`: as ações
chamam o service; `manual_payout_admin(ledger_factory=..., hooks=...)` ganha
"Recusar e devolver" (`make_reject_action`, `REJECT_ACTION`), com o motivo
editável só enquanto `PENDING`. Testes: `tests/wallet/test_manual_payout_service.py`,
`tests/admin/test_manual_payout_admin.py`. Receitas: `wallet` (concluir ou
recusar o saque à mão), `admin` (preset), `mercado-pago-webhooks` (aviso de
cancelamento atualizado).
No mesmo PR: `AdminModel(readonly_fields_for=...)` (`ReadonlyFieldsFor`,
`readonly_field_names_for`, `editable_field_names(instance=...)`), trava de
campo por linha no formulário e no salvamento; e o confirm das ações em massa
por opção (`data-confirm`), com texto forte para `dangerous=True` e Delete.
Testes: `tests/admin/test_readonly_fields_for.py`, `TestBulkConfirm` em
`tests/admin/test_actions.py`.

### Saque pela rota pronta com hooks, e o e-mail que cita a recusa (#771, #772, 2026-11-14)

`integrations/payment/adapters/mercado_pago_router.py`:
`MercadoPagoWithdrawConfig.hooks` (`ManualPayoutHooks | None`) repassado ao
`ManualPayoutProvider`; exige `record_model`. `wallet/manual_payout.py`: a
última instrução do e-mail cita a ação "Recusar e devolver" do painel e o
estorno à mão. Testes: `TestConfigHooks` e `test_body_names_both_ways_to_refuse`
em `tests/wallet/test_manual_payout.py`. Receita: `mercado-pago-webhooks`
(saque manual com `hooks=`, saída medida de novo).

### Simulação plugável na rota do serviço, simulador público e ações do admin (#780, 2026-11-16)

`mercado_pago_simulator.py`: `MercadoPagoSimulator(backend, *, secret,
settings, app, webhook_url, client, timeout)` move a order (em memória ou
`RemoteMercadoPagoSimulation`), assina e entrega — `apply` com o destino
configurado (em processo por `app=` + path, ou pela rede com `webhook_url`
absoluto), `apply_to` com cliente e endpoint dados. É a única peça que
transiciona, assina e entrega: as rotas `/dev/mercado-pago/...` (agora em
`add_simulation_routes(router, *, simulator, ...)`) e as ações do admin
chamam ela. `make_mercado_pago_simulation_router(webhook_route=...)` monta só
as rotas de simulação, entregando à rota de webhook do serviço (nome ou
path); `make_mercado_pago_router(simulate=True)` usa as mesmas rotas.
`resolve_webhook_secret` substitui o `_resolve_secret` do router.
`admin/mercado_pago_simulation.py`: `mercado_pago_simulation_actions(simulator,
*, reference_field, transitions, labels)` com "Simular pagamento/expiração/
estorno" (estorno `dangerous`). Tudo recusado fora de development/test pelo
`ensure_simulation_allowed`. Testes:
`tests/integrations/payment/adapters/test_mercado_pago_simulator.py` (rota
própria com `BackgroundTasks`, por nome e por path, em memória e sobre o
`fake-api` por ASGI) e `tests/admin/test_mercado_pago_simulation_admin.py`
(painel real sobre SQLite em arquivo, o webhook do serviço marcando a
cobrança `paid`). Receita: três seções novas em `mercado-pago-webhooks`.

### Ações customizadas do admin: commit, permissão por ação e formulário de entrada (#782, #783, #784, 2026-11-18)

`admin/router.py`: o `/bulk` roda a ação customizada por `_call_custom_action`,
que commita a sessão quando o handler retorna e faz rollback quando levanta
(#784 — antes só o ramo com `secrets` commitava). `make_admin_router(
action_policy=...)` (`AdminActionPolicy` em `admin/permissions.py`): com ele, a
ação pede `VIEW` + a aprovação da política em vez de `EDIT`;
`_permitted_bulk_actions` filtra o menu da lista pelas permissões (também
Activate/Deactivate por `EDIT` e Delete por `DELETE`, sobre os flags
`can_*` que o `_bulk_actions` já aplicava) e esconde o formulário
de lote vazio (#783). `@admin_action(schema=...)` (`AdminAction.schema`,
`SchemaActionHandler`, `AnyActionHandler`): o primeiro `POST` responde o
formulário gerado por `schema_form_fields` (marcador oculto `action_input`,
ids ocultos, nonce novo), o envio valida com `parse_schema_submission` e chama
`handler(data, ctx)`; `AppException` re-renderiza com `400` (#782). O
`form.html` ganhou `hidden_inputs`, `form_intro` e `submit_label`. Testes:
`tests/admin/test_custom_action_flow.py` (painel real sobre SQLite em
arquivo). Receita: `admin` (commit, `schema=`, `action_policy=`).

### Rota com paradas no OSRM (#785, 2026-11-18)

`geo/routing.py`: `OSRMBackend.route_through(points, *, mode, with_geometry)`
manda todos os pontos num `/route` e devolve `RouteThroughResult` (total +
`legs: list[TravelEstimate]`, `source="osrm"`), com o fator de duração por
modo no total e nos trechos; `max_points` (default
`DEFAULT_OSRM_MAX_POINTS = 500`, o limite medido do demo público) recusa com
`ValueError` antes da requisição; resposta sem um `leg` por trecho vira
`RuntimeError`. `geo/estimate.py`: `estimate_route_through`, o fallback
offline (soma de `estimate_travel`, `source="heuristic"`, geometria em linha
reta). O Protocol `RoutingBackend` ganhou `route_through` e `matrix`, e o
`FakeRoutingBackend` implementa os dois. Testes:
`tests/geo/test_route_through.py` (servidor OSRM fake por
`httpx.MockTransport`). Receita: seção "Rota com paradas" em `geo`.

### Localização ao vivo (#786, 2026-11-18)

`geo/live.py`: `LivePositionSchema` (validada: intervalo, fuso obrigatório,
futuro além de `LIVE_POSITION_MAX_CLOCK_SKEW` recusado) e
`LivePositionStore` sobre um cliente Redis (protocolo posicional
`_LivePositionRedisClient`, sem importar `redis`): última posição por canal
com TTL, throttle por tempo do servidor (`min_interval_seconds`, `clock=`
injetável), distância mínima (renova o TTL), posição antiga recusada,
`latest`, `clear` (apaga + evento `live_position_cleared`). Entrega pelo
`SSEBroker` só ao `audience` (obrigatório com `broker`); ETA por destinatário
via `eta_targets` + `RoutingBackend.matrix`, fallback `estimate_travel`.
`geo/live_router.py`: `make_live_position_router` com `authorize` e
`channel_active` obrigatórios, `409` com canal inativo, resposta só com
`accepted`. Texto OpenAPI em `api/route_docs` (`geo_live.publish_position`).
Testes: `tests/geo/test_live.py`, `tests/geo/test_live_router.py` (fakeredis,
OSRM fake por `httpx.MockTransport`). Receita nova: `live-location`
(carona completa, saída medida com Redis 6.2 local e o demo público do OSRM).

### Cidade e estado do usuário e mapa de distribuição no admin (2026-11-18)

`geo/location.py`: `BRLocationMixin` (`city`, `state` e `city_ibge_code`
anuláveis, `state`/`city_ibge_code` indexadas por `index=True` — sem
`__table_args__`, para compor com o `GeoPointMixin`), `set_br_location` /
`clear_br_location` / `br_municipality`, `BRLocationSchema` (422 na borda),
`resolve_br_municipality`, `UnknownMunicipalityError` e
`br_location_distribution` (total + `GROUP BY state` + `GROUP BY
city_ibge_code`). `geo/br_map.py`: contornos das 27 UFs
(`_br_states_geometry_data.py`, gerado da malha mínima do IBGE por
`scripts/regen_br_states_geometry.py`; o DF fica dentro do contorno de GO, por
isso é desenhado por último e testado primeiro), `uf_at`, `project_br`
(equiretangular com o cosseno da latitude média; o quadro inclui os
municípios, senão Fernando de Noronha caía fora do `viewBox`),
`br_map_legend` e `render_br_map_svg` (escala log com aritmética inteira).
Medido: 52 de 5571 municípios (0,93%) caem fora do contorno da própria UF na
malha mínima; as 27 capitais caem dentro. `admin/location_map.py`:
`BRLocationMap` + `AdminSite(location_maps=...)` + rota `/maps/{slug}` +
seção "Maps" na barra lateral (gated por `VIEW`) + `location_map.html` e o CSS
`tempest-br-map*` / `tempest-admin-geo*`. Validado em browser real (Playwright)
a 1366 e 390 px, tema claro e escuro. Testes: `tests/geo/test_br_map.py`,
`tests/geo/test_location.py`, `tests/admin/test_location_map.py`. Receitas:
`geo` ("Cidade e estado do usuário") e `admin` ("Mapa de distribuição
geográfica").

### Trânsito da frota e inferência de ruas (tempest-react-sdk#667 fases 3 e 4, 2026-11-19)

`geo/road_graph.py` (`RoadGraph`, `RoadEdge`, índice em grade de 50 m,
Dijkstra limitado) e `geo/map_matching.py` (`match_to_roads`), porte do
`road-graph.ts`/`map-matching.ts` do tempest-react-sdk 0.90.0 sem o matcher ao
vivo (`createRoadMatcher` fica no app). Paridade:
`tests/geo/test_map_matching_parity.py` contra
`tests/geo/fixtures/map_matching_parity.json`, gerado por
`node scripts/map_matching_parity_fixture.mjs <react-sdk>/dist`.
`geo/osm.py`: Overpass JSON e GeoJSON → grafo, `load_road_graph` com cache.
`geo/traffic.py`: `TrafficAggregator` + `TrafficPrivacy` + stores do retrato;
`geo/traffic_router.py`: `make_traffic_router`; `make_live_position_router`
ganhou `traffic=`. `geo/road_inference.py`: `OffRoadDensity` (k por bloco de
25 m e por dia) e `infer_road_candidates`. Cada regra de privacidade tem uma
classe em `tests/geo/test_traffic.py`, e cada uma foi conferida derrubando a
regra no código (o teste correspondente falha). Medição:
`scripts/bench_geo_traffic.py`. Receita: `fleet-traffic`.

### Qualidade do map-matching na frota real, sem rastro (tempest-react-sdk#667, 2026-11-20)

`geo/match_quality.py`: `MatchQualityOptions`, `MatchQualityTracker`
(janela alinhada ao relógio, células por dimensão grossa, sal por janela,
`roll` que publica e apaga), `QualityHistogram` (baldes fixos, quantil por
posto mais próximo) e os schemas `MatchQualityCellSchema` /
`MatchQualitySnapshotSchema` / `MatchQualityReportSchema` /
`MatchQualityReferenceSchema`, com as referências de Kubicka e do Brasil
(`MATCH_QUALITY_REFERENCES`) e os limiares portados de
`scripts/bench-br-osm.mjs`. `TrafficAggregator(quality=...)` reaproveita o
`match_to_roads` de cada trecho solto; `add_position(..., dimensions=...)`;
`TrafficSnapshotSchema.quality`; `make_match_quality_router` em
`geo/traffic_router.py`. Testes: `tests/geo/test_match_quality.py` (ruído
conhecido, lacuna forçada, troca paralela, varredura de memória, k nas
dimensões, histograma) e `TestMatchQualityRouter` em
`tests/geo/test_traffic_router.py`. Medição: `--quality` no
`scripts/bench_geo_traffic.py`. Receita: `fleet-traffic`, seção "Qualidade do
encaixe na frota real".

### Desvio por intervalo para posições esparsas (tempest-react-sdk#667/#678, 2026-11-20)

`geo/map_matching.py`: `match_to_roads(..., timestamps=...)` e
`RoadMatchOptions.detour_per_second_m` (2) / `max_interval_s` (60), porte do
limite `straight + maxDetourM + detourPerSecondM · min(Δt, maxIntervalS)` do
`matchToRoads` do tempest-react-sdk (PR #678). `TrafficAggregator` passa o
`recorded_at` de cada posição. O `createRoadMatcher` continua fora do porte.
Paridade: 31 cenários em `tests/geo/fixtures/map_matching_parity.json`
(quarteirão de mão única a 5/30/600 s, teto e taxa, relógio repetido/voltando,
só uma posição com horário, quatro posições no quarteirão de 100 m, e os seis
rastros antigos a 1 Hz com taxa padrão e com taxa 0); `TestTimedFixes` em
`tests/geo/test_map_matching_parity.py` nomeia cada comportamento. Receita:
`fleet-traffic`, seção "Posições esparsas: passe o horário".


### Salas de jogo online: WebSocket e TCP (2026-11-20)

`tempest_fastapi_sdk/rooms/`: `registry.py` (`RoomRegistry`, `RoomPolicy`,
`RoomIdentity`, `RoomMember`, `Room`, protocolo `RoomPeer` — salas por código,
slots, anfitrião e troca de anfitrião, versão, convidado ou identidade,
reconexão com `resume_token` e janela de graça, token bucket, allow list,
relay JSON e binário com o remetente carimbado), `session.py` (`RoomSession`,
a máquina de protocolo compartilhada pelos dois transportes, recusas com
`code` estável sem fechar a conexão, `echo` para RTT), `websocket.py`
(`make_game_room_router` sobre o `heartbeat` existente, `4401` no handshake,
`make_jwt_room_identity_resolver` sobre o `make_jwt_bearer_resolver`),
`tcp.py` (`serve_game_rooms_tcp`, frames com prefixo de tamanho porque o
`NetProto` do PokeBudokai não tem um, `TCP_NODELAY`, ping próprio).
Levantado a partir do PokeBudokai (Kotlin, lockstep 60 Hz, TCP/NetProto) e
do Jomasio Adventures (React + Node `ws`, JSON, líder autoritativo). Estado
num processo, como o `WebSocketHub`. Medido em loopback: RTT do `echo`
mediana 0,22–0,24 ms (WS) e 0,15–0,16 ms (TCP), N=2000 × 3 rodadas.
Testes: `tests/rooms/` (registry com peers falsos, WebSocket ponta a ponta,
TCP real e um teste misto TCP + WebSocket sob uvicorn). Receitas:
`game-rooms-websocket` e `game-rooms-tcp`.

**Timeout por jogador (#969, 2026-12-05):** `RoomRegistry(send_timeout=5.0)`
limita cada escrita a um jogador (`_delivery.py`); quem estoura é fechado com
`SLOW_CONSUMER_CLOSE_CODE` (`1013`) e removido da sala, e o broadcast JSON é
serializado uma vez (`send_text` nos dois peers). Testes:
`tests/rooms/test_send_timeout.py`.

**Limites por dono e `join` falho (auditoria run-2, 2026-12-22):**
`RoomPolicy` (agora em `policy.py`, ainda importável de `registry`) ganha
`max_rooms_per_owner` (8), `max_failed_joins` (5 por conexão, fecha com
`TOO_MANY_ATTEMPTS_CLOSE_CODE` `4429`), `max_failed_joins_per_owner` (20) e
`failed_join_window_seconds` (60); o dono é o `player_id` da identidade ou a
`client_key` do transporte (`peer_address` no WebSocket, `peername` no TCP;
`make_game_room_router(client_key=...)`). Recusas `too_many_rooms` e
`too_many_attempts`. Testes: `tests/rooms/test_abuse_limits.py`.

### Anexo de e-mail em memória e com tipo certo (#797, 2026-11-20)

`utils/email.py`: `EmailAttachment` (frozen dataclass: `filename`, `content`,
`content_type=None`, `resolved_content_type`, `from_path`) e
`EmailUtils.send(attachments=Iterable[Path | EmailAttachment])`. O tipo de
cada parte vem de `mimetypes.guess_type` pelo nome, com
`application/octet-stream` para desconhecido e para sufixo de compressão;
`content_type` explícito vence. Construção recusa `content_type` fora de
`tipo/subtipo` e `filename` com quebra de linha, NUL, `/` ou `\`.
`FakeEmailUtils`/`SentEmail.attachments` aceitam o tipo novo. O `TinySMTP` de
`tests/utils/smtp_server.py` guarda o `DATA` recebido em `messages`. Testes:
`tests/utils/test_email_attachments.py` (inclui um PDF atravessando socket
SMTP real). Receita: `email`, seção "Anexos: arquivo em disco ou bytes em
memória".

### Admin: escopo por linha, português, atalhos de data, prévia do import e trava otimista (#802, 2026-11-22)

`admin/config.py`: `AdminModel(row_scope=...)` + `AdminRowScope` +
`AdminModel.scope_for`. `admin/router.py`: `_get_scoped` (lookup de linha
única no escopo, `404` fora) e `_write_in_scope` (escrita dentro de
`transaction()`, conta a linha contra a condição e faz rollback se saiu) em
toda rota `/m/{slug}/...`; FK options, autocomplete e inlines usam o escopo
do model referenciado; bulk filtra os ids antes de agir. `admin/i18n.py`:
catálogo EN/PT-BR (338 chaves por locale na 0.370.0), `admin_text`/`admin_plural`, globals
`t`/`tn`/`locale` no Jinja; `AdminSite(locale=...)`. Atalhos de data em
`_date_shortcut_ranges`/`_date_shortcut_url`. `admin/csv_import.py`: prévia
(`run_import(commit=False)`, transação sempre desfeita, savepoint por linha,
sem sinais do repositório) e confirmação (`/import/confirm`, payload
`URLSafeTimedSerializer` preso a slug + principal, 1 h, nonce, tudo ou nada).
Trava otimista no `edit_submit`: `UPDATE ... SET updated_at = updated_at
WHERE id AND updated_at = :lido` antes de atribuir, `409` com zero linhas.
Testes: `tests/admin/test_row_scope.py` (um caso por rota de `/m/{slug}/`
lida do `router.routes`; rota nova sem caso falha; cada caso falha sem o
escopo), `test_edit_conflict.py` (inclui a ordem dos statements),
`test_date_shortcuts.py`, `test_locale.py`, `test_csv_import.py`; guard
`tests/test_admin_i18n_guard.py`. Receita: `admin`, seções "Escopo por
linha", "Import CSV", "Atalhos no filtro de data", "Edição simultânea" e
"Interface em português".

Revisão de segurança do escopo (mesmo #802): `AdminRowScopeError` (retorno
`None` falha fechado; `true()` é "todas as linhas"), `_inserts_in_scope`
(linhas que um `create_handler` insere, coletadas pelo evento
`pending_to_persistent` e contadas antes do commit), `_fk_scope_errors` (FK
para model alvo com escopo, em create/edit/inline/import), opção com o id
atual no `<select>` de FK, `_delete_scoped` / `_toggle_in_scope` (escopo no
`DELETE`/`UPDATE`), autor de auditoria pelo id fora do escopo do model de
usuário, `_discard_uploads` em recusa, `logger.exception` no card do
dashboard. Testes: `tests/admin/test_row_scope_writes.py`; o modelo
compartilhado foi para `tests/admin/row_scope_world.py`, e a prova de que
os casos por rota mordem exige `ScopeLeakError`, não qualquer
`AssertionError`.
Segunda rodada: o `create_handler` passa pelo `_fk_scope_errors` nos campos
do schema; `_inserts_in_scope` coleta `session.new | session.dirty` no
`before_flush` (upsert conta) e detecta `after_commit` do próprio handler
(`_CommittedOutOfScopeError`, mensagem `error.out_of_scope_committed`);
`_delete_scoped` faz rollback quando o `DELETE` com escopo não pega linha
e dá `expunge` antes do commit.

### Admin: XLSX, muitos-para-muitos, contagem de relacionados, atividade recente, duplicar e edição em massa (#803, 2026-11-22)

`admin/spreadsheet_io.py`: `spreadsheet_available()` (procura o openpyxl sem
importar), `build_xlsx` (sobre `SheetWriter`/`new_workbook`, cabeçalho
congelado) e `xlsx_to_csv` (sobre `read_xlsx_async`); o export `.xlsx` usa as
mesmas linhas e o mesmo `_export_value` do CSV (`_xlsx_cell` só preserva
`Decimal`), e o import converte o `.xlsx` em CSV antes da prévia, então a
assinatura e o teto de 512 KiB valem para o CSV gerado. `admin/config.py`:
`RelatedCount`, `AdminModel(m2m_fields=, related_counts=, can_duplicate=,
bulk_edit_fields=)` com validação na construção; `AdminSite(recent_activity=)`.
`admin/router.py`: `_m2m_targets`/`_m2m_form_fields`/`_parse_m2m`/`_m2m_detail`
(opções e links no escopo do alvo, vínculos fora do escopo do operador
preservados no save), `_related_count_columns` (um `GROUP BY` por página com
o escopo do filho) e `_parent_filter_fields` (o `filter_<fk>` do link vale
fora do `list_filter`), `_recent_activity` (uma consulta por tabela de
auditoria, filtro de escopo por model, autor por `_actor_label`, o `_actor`
do detail promovido a helper), rota `GET /m/{slug}/{identity}/duplicate`
(`forms.duplicate_values` + `unique_field_names`), `_bulk_edit`/
`_bulk_edit_form` dentro do `POST /m/{slug}/bulk` (`UPDATE ... AND escopo`,
recontagem e rollback, `for_update` por linha). Testes:
`tests/admin/test_admin_xlsx.py`, `test_admin_m2m.py`,
`test_admin_related_counts.py` (conta statements), `test_admin_recent_activity.py`,
`test_admin_duplicate.py`, `test_admin_bulk_edit.py`, com o mundo em
`tests/admin/wave2_world.py`; `test_row_scope.py` ganhou o caso da rota de
duplicar e o export `.xlsx` no caso do export. Receita: `admin`, seções
"Exportar e importar `.xlsx`", "Atividade recente no dashboard",
"Muitos-para-muitos no form", "Contagem de relacionados na listagem",
"Duplicar registro" e "Edição em massa de um campo".

Revisão de segurança (mesmo #803): `SheetWriter._put` remove os caracteres
de controle ilegais no XML (`ILLEGAL_CHARACTERS_RE`, import lazy), o que
tirava o `500` do export `.xlsx`; `xlsx_to_csv` passa
`ADMIN_XLSX_IMPORT_MAX_ROWS`/`ADMIN_XLSX_IMPORT_MAX_UNCOMPRESSED_BYTES` ao
reader e recusa fórmula sem valor em cache (`_uncached_formulas`, leitura
com e sem `data_only`, `XlsxUncachedFormulaError`); as opções de
`m2m_fields` saem com `LIMIT FK_OPTION_CAP` e o selecionado alcançável além
do teto vira opção extra marcada; `readonly_fields`/`readonly_fields_for`
trancam o campo m2m; `_parent_filter_fields` ignora a FK que o admin do
filho esconde (e a contagem perde o link). Testes novos nos mesmos arquivos,
mais `tests/spreadsheet/test_writer.py::TestControlCharacters` e a edição em
massa no caso do bulk de `test_row_scope.py`.
Segunda reconferência: `_uncached_formulas` lê o XML da primeira aba uma vez
(stream), conta como cache a `<v>` com texto ou vazia em `t="str"` (o
`=IF(...;"";...)` do Excel) e só olha colunas com cabeçalho; `_convert` faz
`read_xlsx` + a varredura numa thread, dentro do `_read_semaphore` do reader;
o `beyond` do m2m para em `FK_OPTION_CAP` ids.
Auditoria de segurança run-2 (pós-1.6.1): a varredura roda **antes** do
`read_xlsx`, confere o tamanho declarado do ZIP e recusa linha com mais de
`XLSX_MAX_COLUMNS` (16 384) células, célula depois de `XFD`, elemento fora
de `<row>` em `<sheetData>` e aba acima de `ADMIN_XLSX_IMPORT_MAX_CELLS`
(`ADMIN_IMPORT_MAX_BYTES`) células, tudo `SpreadsheetTooLargeError`; o
upload de 178 KB que levava o openpyxl a ~1,36 GB é recusado com o RSS de
base. `make_admin_router(frame_ancestors="'none'")` manda
`frame-ancestors`/`X-Frame-Options` em toda resposta do admin
(`admin/_frame_guard.py`).

### Admin: impersonar, contagem estimada, restaurar pelo histórico e busca global (#804, 2026-11-22)

`AdminModel(impersonate=..., impersonate_account=...)` +
`AdminPermissionEnum.IMPERSONATE` (negado sem `access_policy`), confirmação
com CSRF e nonce, recusa por `AdminAuthBackend.is_admin_account` (linha e
conta) e `is_admin_identity` (o `id` da credencial), entrada `event`
`admin.impersonate` no `audit_model` antes do handler e log `INFO` sem a URL;
`make_jwt_impersonation_handler` (access token curto, `act` RFC 8693) e
`token_actor` / `ACT_CLAIM` para o app recusar sessão impersonada.
`estimate`/`none` e a busca passam pelo `repository_class` quando há um;
STI conta exato; busca limita termo (200 caracteres, 8 palavras).
Testes da revisão: `tests/admin/test_impersonation_hardening.py`.
`AdminModel(count_strategy="exact"|"estimate"|"none")`
(`AdminCountStrategyEnum`): `reltuples` só sem busca/filtro/lens/escopo
efetivo, exato no resto; `"none"` busca `page_size + 1`. "Restaurar" na
timeline (`/restore/{entry_id}`) pré-preenche o form de edição — o save é a
edição normal. `GET /search` com caixa no topo (`search_results_per_model`).
Testes: `tests/admin/test_impersonation.py`, `test_count_strategy.py`,
`test_count_strategy_postgres.py` (docker: zero `count(` com estimate,
`reltuples = -1` cai para exato), `test_audit_restore.py`,
`test_global_search.py` (escopo da busca, com a prova sem escopo); as rotas
novas de `/m/` entraram nos casos de `test_row_scope.py`. Receita: `admin`,
seções "Entrar como um usuário", "Contagem em tabela grande", "Busca
global" e "Desfazer pelo histórico".
Segunda revisão: `AdminAuthBackend.load_account` (padrão de
`is_admin_identity` pergunta `is_admin_account` sobre ela), conta resolvida
exigida no `row_scope` do admin da classe dela e com `id`, resolver sync em
`run_sync`, entrada `admin.impersonate.failed` quando o handler falha, busca
por `repository_class` limitada ao `max_page_size`. Testes:
`tests/admin/test_impersonation_reach.py`.

### Servidor tus para upload resumível (#809, 2026-11-22)

`storage/tus/`: `models.py` (`TusUpload`, codec de `Upload-Metadata`,
`sanitize_upload_filename`, `TUS_UPLOAD_ID_PATTERN`), `store.py` (`TusStore`
ABC com `list_uploads`/`purge_expired`; `LocalTusStore`: `<id>.json` por
`mkstemp` + `os.replace`, `<id>.bin` escrito no offset com `truncate` +
`fsync`, `_idempotency/<digest>`), `s3_store.py` (`S3TusStore` sobre o
protocolo `TusObjectClient`: `info.json`, `chunks/<offset>`, `data` montado no
`finalize` via `SpooledTemporaryFile`, `_idempotency/<digest>`) e `router.py`
(`make_tus_router`, `_KeyedLocks` por upload e por chave de idempotência,
`TusCompleteCallback`, `TUS_CORS_*`). `exceptions/tus.py` com os 8 códigos (13 depois da revisão)
`TUS_*` no catálogo nas duas línguas. Sem `OPTIONS`, defer-length,
creation-with-upload, checksum nem concatenation — o cliente não manda.
Testes: `tests/storage/tus/test_router.py` (os dois stores, fake S3),
`test_concurrency.py` (intercalação forçada; prova que dispara sem o lock),
`test_restart.py` (uvicorn em subprocesso morto com `SIGKILL`),
`test_s3_live.py` (docker, gateway S3 do SeaweedFS, restart com chunks de
256 KiB), `test_models.py`. Receita: `resumable-upload`; a nota de
`storage` que mandava usar tus.io separado aponta para ela.

Revisão de segurança (mesmo #809): `_KeyedLocks` mudou para `store.py`, com
`try_hold`, e vive na instância do store (`_upload_locks()`), compartilhado
pelo router e por `purge_expired`. `TusStore.min_chunk_size` +
`discard_parts` (o S3 apaga chunks só depois do registro completo salvo).
`_TusRoute` carimba `Tus-Resumable` em resposta e em `HTTPException`. Quatro
códigos novos: `TUS_UPLOAD_COMPLETED`, `TUS_UPLOAD_LOCKED`,
`TUS_CHUNK_TOO_SMALL`, `TUS_QUOTA_EXCEEDED`. Testes:
`tests/storage/tus/test_hardening.py` (um por defeito; os de disco local
falham no commit anterior), receita `archive_photo` executada direto do
markdown.

Segunda rodada (mesmo #809): `_read_chunk` lê cada pedaço sob
`asyncio.timeout(body_read_timeout)` → `TusBodyTimeoutException` (408);
`ClientDisconnect` capturado no `PATCH` (log `INFO`, resposta 400);
`_check_quota` pula dono `None` e `Upload-Length: 0`; `_copy_exception` no
`_TusRoute` (o `copy.copy` falha em `HTTPException`, que guarda os campos
fora de `args`). Testes: `tests/storage/tus/test_resilience.py` (corpo
travado e desconexão como ASGI cru).

## Prévia de link com Open Graph (#814)

`tempest_fastapi_sdk/share/`: `schemas.py` (`SharePreviewSchema`,
`ShareCardSchema`, `ShareCardLineSchema`; URL só absoluta `http(s)`),
`page.py` (`render_share_page`, `html.escape` em todo valor), `card.py`
(`ShareCardRenderer`, `OG_IMAGE_WIDTH`/`HEIGHT`, `DEFAULT_FONT_CANDIDATES`,
`card_etag`), `router.py` (`make_share_router`, `ShareResolver`). Extra
`[image]` reusado, sem `[share]` (mesma dependência). Fonte do sistema ou
`font_path=`, sem fallback para `load_default` (quadradinho em `ã`/`→`,
medido no Pillow 13.0.0); `tempest generate --dockerfile` instala
`fonts-dejavu-core` com `[image]`. `304` via `utils._http_cache.is_not_modified`
antes do render; `ETag` de `version` (ou do JSON do card) + impressão digital
do renderer + id; `?v=` no `og:image`. Texto do card colapsado a uma linha no schema (`\n` derrubava o `textlength`); logo limitado a `MAX_LOGO_WIDTH`; `GET` + `HEAD` (o `HEAD` fora do OpenAPI, senão o operation id duplica); `404` do `og.png` com `Cache-Control`. Fora do pacote: `site_name`/`locale`
por item, emoji colorido no ícone, cache de PNG. Testes:
`tests/share/` (escape parametrizado por `model_fields` com prova de que
dispara sem `escape`, esquema de URL, `304` sem render, render fora do loop
com prova de que dispara sem `to_thread`, margens com texto longo).
Receita: `docs/recipes/share-preview.md`. Substitui o código à mão do
TempestTecnology/transport-backend#382.

## QR Code com logo e moldura para compartilhar (#817)

`share/qr.py`: `render_qr` (nível `H`, `micro=False`, logo em quadro branco
de um módulo), `qr_image`, `decode_logo`, `DEFAULT_QR_LOGO_FRACTION` 0,25 e
`MAX_QR_LOGO_FRACTION` 0,35, medidos com `zxing-cpp` em imagem limpa e em
quatro degradadas (até 35% lê em tudo, 40% falha no link de 30 caracteres).
`share/frame.py`: `ShareFrameRenderer` (layouts em `LAYOUTS`: `STORY`
1080×1920 e `SQUARE` 1080×1080; foto redonda com anel ou iniciais; QR sem
borda dentro de um painel branco que serve de zona de silêncio com pelo
menos 4 módulos). Base comum `_BrandRenderer` em `card.py` (cores, fontes,
logo, impressão digital, `_fit`/`_clip`, degradê), compartilhada com o
`ShareCardRenderer`. `segno` entrou no `[image]`. Sem rota pronta: a foto
vem do serviço, e buscar URL no servidor é SSRF. Testes:
`tests/share/test_qr.py` (decodifica no padrão e no teto, prova que 40%
falha) e `tests/share/test_frame.py` (decodifica o QR dentro dos dois
layouts: com e sem foto, com e sem logo, com texto longo e link UUID).
Receita: `docs/recipes/qr-logo.md`.


## `TempestAPIRouter` e `EndpointDoc` no router de domínio (#825, #827)

O scaffold gera o router de domínio com `TempestAPIRouter` (o
`service_info.py` e o `web.py` do extra `[ssr]`); o `build_api_router`
continua `APIRouter`, porque a classe do router que inclui não muda as
respostas (medido: `APIRouter` de domínio num agregador `TempestAPIRouter`
sai sem os erros; o contrário sai com eles). O passo 7 do `CLAUDE.md` do
projeto ensina `TempestAPIRouter` + `@raises` abaixo do decorator +
`EndpointDoc` espalhado. `lint-layers`: `RTR003`/`RTR004` passam a contar
`TempestAPIRouter` e subclasses do projeto (`openapi_depends.router_classes`);
avisos novos `RTR005` (`fastapi.APIRouter` em `routers/` fora do
`build_api_router`) e `RTR006` (`summary=`/`description=` no decorator de
rota). Guias (`service-standard`, `recommended-architecture`,
`architecture`, `tutorial`, `first-project`, README) com `api/docs/` na
árvore e os routers no padrão; `service-standard` ganhou a seção "Erros da
rota" com o `409` medido (`$ref` para `ErrorResponseSchema` em
`components.schemas`, um exemplo por `code`; `responses=` explícito
substitui a entrada do status inteira). Testes:
`tests/cli/test_layer_lint_routers.py`.

## `__init__` só reexporta, teto de 1000 linhas, nome sem sufixo e auth do SDK (#823, #824, #826)

`cli/layer_lint.py`: avisos `INIT001` (`_check_package_inits`; permitido é
docstring, import, `pass`, o `__all__` em `=`/`:`/`+=` e `if`/`try` feitos
só disso), `SIZE001` (`_check_module_size`, `MAX_MODULE_LINES = 1000`, na
linha 1001) e `LAY003` (`LAYER_FILE_SUFFIXES`, dentro do
`_check_layer_shape`). Os três leem código e suíte (o `LAY003`, só as
quatro camadas). O `queue/__init__.py` do `tempest generate --src` virou
`queue/broker.py` + reexport — era o único `__init__` que violava no
scaffold com `auth,queue,tasks,ssr,admin,email,minio,cache,sqlite` (medido). `CLAUDE.md.tmpl`: subseções de nome de arquivo, teto e
`__init__`, base de controller, seção "Authentication" (peças, pontos de
extensão, par certo × errado, prefixo inteiro no `prefix=` com o router no
app — medido: com `/auth` default dentro do `/api` o cookie sai
`Path=/auth` e o refresh responde `401`; não aciona `RTR004`). A receita de
auth passou a usar `me_response_model` no exemplo completo de
`signup_schema` + `on_signup`. Testes: `tests/cli/test_layer_lint_packages.py`
(o `queue/__init__.py` que shippou, composição de router no `__init__`,
1001 × 1000 linhas, os quatro sufixos, e toda regra de `RULES` listada na
receita do CLI e no `CLAUDE.md.tmpl`). Docs: `service-standard`,
`recommended-architecture`, `recipes/cli`, `recipes/queue-tasks`.

## Google Drive como backend de upload (`[google-drive]`)

`tempest_fastapi_sdk/integrations/storage/google_drive/`: `auth.py`
(`ServiceAccountCredentials`, `AccessTokenProvider`,
`ServiceAccountTokenProvider` — JWT bearer RS256 sobre `pyjwt` +
`cryptography`, cache com lock), `client.py` (`GoogleDriveClient` — Drive v3
`files.list`/`get`/`delete` e upload resumível com retomada por `308` +
`Range`, leitura de um pedaço à frente para o último `PUT` sempre levar
bytes e total, backoff em `429`/`5xx`/`403` de limite de taxa com
`Retry-After`, `404` de sessão como `upload_session_not_found`;
`escape_query_value`) e `storage.py`
(`GoogleDriveUploadStorage`, o `UploadStorage` para
`UploadUtils(backend=...)`: key em `appProperties`, key repetida substitui o
conteúdo do mesmo arquivo, `presigned_url` levanta
`PresignedUrlUnsupportedException`, `web_view_link`). O download do admin
redireciona para o link de todo backend que implementa
`SupportsWebViewLink` (`utils/storage_backends.py`). Settings:
`GoogleDriveSettings` + `GoogleDriveStorageKwargs` em
`settings/google_drive.py`. Exceções `GoogleDriveException`,
`GoogleDriveFolderNotFoundException` e `PresignedUrlUnsupportedException`.
Sem `google-api-python-client`/`google-auth`. Testes:
`tests/integrations/storage/google_drive/` (fio via `httpx.MockTransport`;
`test_live.py` só com credencial real) e
`tests/settings/test_google_drive_settings.py`. Receita:
`docs/recipes/google-drive.md` (+ `.en.md`). Não medido contra o Google
real.

## Prefixos de tarefa no `OllamaEmbedder` (#864)

`OllamaEmbedder(query_prefix=, passage_prefix=)` + `embed_query` /
`embed_passages` em `genai/ollama/embedder.py`, o mesmo contrato do `Embedder` — o
`Retriever` já chamava os dois métodos quando existiam. `embed` continua sem
prefixo e os defaults são `""`. Presets nomeados em
`genai/embedding_prefixes.py`: `EmbeddingPrefixes` (`TypedDict` que espalha em
qualquer dos dois construtores), `NOMIC_EMBED_TEXT_PREFIXES` e
`MULTILINGUAL_E5_PREFIXES`; nada é adivinhado pelo nome do modelo. Testes:
`tests/genai/test_ollama_embedder_prefixes.py` (texto enviado ao daemon via
`httpx.MockTransport`, contrato com o `Retriever`). Receita: seção
"Prefixos de tarefa do `nomic-embed-text`" em `docs/recipes/genai.md`
(+ `.en.md`), com o aviso de reindexação e a medição de N=21 (recall@4 18/21
→ 20/21). O `OpenAICompatEmbedder` ficou de fora.

## Qualidade do `OllamaGenerator`: schema estrito, `think` e aviso de truncamento (#862, #863, #865)

**Schema estrito (#862).** `generate_structured` e `chat_structured` passam o
`model_json_schema()` por `_require_every_property` (`genai/ollama/schema.py`) antes
de postar o `format`: todo objeto (raiz, aninhado, item de lista, `$defs`)
ganha `required == list(properties)`, opcional continua nullable, o model
original não muda. O `lm-format-enforcer` do `[genai-structured]` e o
`response_format` do OpenAI-compat não foram mudados (não medidos). Testes:
`tests/genai/test_ollama_strict_schema.py`. Docs: receita de genai, seção de
saída estruturada.

**`think` (#863).** `OllamaGenerator(think=...)` e o mesmo parâmetro em
`generate`, `chat`, `chat_with_tools`, `stream`, `generate_structured` e
`chat_structured`, no topo do corpo (`_apply_common`), na chave do cache
(`_key_params`). Tipo `ThinkLevel`; exceções `OllamaThinkingUnsupportedError`
(o `400` "does not support thinking", também no stream) e
`OllamaFormatIgnoredError` (resposta estruturada sem objeto JSON, com pista
quando `think=False`). O OpenAI-compat já tem o equivalente (`effort`,
enviado em `effort_field`, `reasoning_effort` por padrão, no
`complete_structured`) e não mudou. Testes: `tests/genai/test_ollama_think.py`. Docs:
receita de genai, "Raciocínio: `think`".

**Aviso de truncamento (#865).** `_warn_if_truncated` (`genai/ollama/_truncation.py`)
roda depois de toda resposta do `OllamaGenerator` (e na linha final do
`stream`): `prompt_eval_count` em `[janela // 2, janela // 2 + 16]` ou
`>= janela` loga `WARNING`. Janela = `options.num_ctx` da requisição, senão
o `context_length` do `/api/ps` (cacheado por instância em
`_loaded_num_ctx`). Default de `num_ctx` mantido em `None` (opção B da
issue). Testes: `tests/genai/test_ollama_truncation.py`. Docs: receita de
genai ("Janela de contexto") e de agentes.

**Falhar em vez de cortar (#871).** `OllamaGenerator(truncate=...)` e o mesmo
parâmetro nos seis métodos do `think`, no topo do corpo (`_apply_common`) e na
chave do cache (`_key_params`); `None` não envia. O `400
exceed_context_size_error` (o `error` do corpo é um JSON aninhado com
`n_prompt_tokens` e `n_ctx`) vira `OllamaContextExceededError(OllamaError)`
com `prompt_tokens` e `context_window`, por `_raise_for_refusal` — o mesmo
caminho do `400` de `think`, também no stream. No `Agent`, a execução termina
`stop_reason=error` com a mensagem no último passo. Medido contra o Ollama
0.30.11 em CPU (`qwen2.5:0.5b`, `num_ctx` 2048): `false` dá `400` nos dois
endpoints, com e sem stream; ausente e `true` cortam para 1026. Testes:
`tests/genai/test_ollama_truncate.py`. Docs: receita de genai ("Falhar em vez
de cortar") e de agentes.

## Fake de saída estruturada e receita de testes com lifespan (#880)

`FakeStructuredBackend` + `StructuredRequest` em
`testing/fakes/genai.py`: `chat_structured` / `generate_structured` com a
assinatura do `OllamaGenerator`, respondendo de `queue(...)`; sem resposta
default (fila vazia → `LookupError`, schema trocado → `TypeError`). O contrato
é comparado método a método contra o `OllamaGenerator` (nome, tipo e default de
parâmetro) em `METHOD_SEAMS`, `tests/testing/test_fakes_contract.py`, porque o
`StructuredTextBackend` não declara `think`/`truncate`. Testes:
`tests/testing/test_fake_structured.py`. Docs: `docs/recipes/testing.md`
(`conftest.py` com ambiente antes do import, SQLite em arquivo por worker,
`app.router.lifespan_context(app)`; signup → login → `/auth/me`; override do
gerador numa rota) e a seção "Saída estruturada" de `docs/recipes/fakes.md`,
as duas com `.en.md`. O `asgi-lifespan` não entrou: não é dependência.

## Helpers de resposta e schemas padrão no `ZapInbox` (#895)

`integrations.messaging.zap.inbox` ganhou os helpers e DTOs que todo consumidor
reescrevia sobre o `ZapInbox`:

- `REPLYABLE_OUTCOMES` (`STORED`, `MEDIA_LOST`) e
  `is_replyable(outcome, message, *, require_text=True)` — recusa `DUPLICATE`,
  `SKIPPED`, `@lid` sem `chat_key` e mídia sem legenda quando `require_text=True`.
- `ZapInbox.send_reply(chat_key, message_id, text, *, key_prefix="reply_")` —
  cita `reply_to=message_id`, monta `idempotency_key=f"{key_prefix}{message_id}"`
  e levanta `ValueError` em JID cru com `"@"` ou identificador vazio antes de
  chamar o gateway; `ZapInbox.get_message_media(message_id) -> bytes` delega
  para `self.client.get_message_media`.
- `ZapInboundMessageResponseSchema` (espelho de `ZapInboundMessageMixin`, com
  `RawTextField` em `text`), `ZapDeliveryResponseSchema` (espelho de
  `ZapDeliveryMixin`), `ZapWebhookOutcome` e `ZapWebhookResponseSchema`
  (`status`, `event`).

## `FakeZapClient` e helpers de webhook do zap-api (#896)

`tempest_fastapi_sdk.testing.fakes` (e `tempest_fastapi_sdk.testing`) passaram a
entregar o dublê em memória do gateway WhatsApp e os builders tipados de
webhook:

- `FakeZapClient` (subclasse de `ZapClient` e `_Steerable`, com `fail_next` e
  `calls`) e `ZapSentText`: `send_text` com deduplicação por `idempotency_key`,
  `status=` configurável (`QUEUED`, `FAILED` ou modo sem persistência
  `persistent=False`/`status=None` respondendo `id=None, status=None`), log
  estruturado em `sent`/`sent_to(to)` e `get_message_media(message_id)` sobre
  `media=`/`set_media` com `httpx.HTTPStatusError` 404 quando ausente.
- `sign_zap_webhook(body, secret)`, `make_zap_inbound(...)` e
  `make_zap_status(...)` com parâmetros nomeados e tipados explícitos,
  cruzados contra `webhook_verifier` e `make_zap_webhook_dependency`.
- Contrato `FakeZapClient` × `ZapClient` em `METHOD_SEAMS`
  (`tests/testing/test_fakes_contract.py`) cobrindo `send_text` e
  `get_message_media`, mais suíte em `tests/testing/test_fake_zap.py`.
- Todos registrados em `_HAND_WRITTEN`, `TYPE_CHECKING` e `__all__` de
  `integrations/messaging/zap/__init__.py`. Testes:
  `tests/integrations/messaging/zap/test_inbox.py`. Docs:
  `docs/recipes/zap-inbound.md` (+ `.en.md`) e
  `docs/reference/integrations-payments/integrations-messaging-zap-inbox.md`.

## Busca de POIs na Overpass API e protocolo `PlacesBackend` (#899)

`tempest_fastapi_sdk/geo/places.py` (re-exportado em `tempest_fastapi_sdk.geo`):
`PlaceSchema` (campos opcionais comuns entre provedores + `raw_data: dict[str, JsonValue]`),
protocolos `@runtime_checkable` `PlacesBackend` (`search_nearby`) e
`BoundingBoxPlacesBackend` (`search_bbox`), parser puro
`parse_overpass_places` (descarta sem `name`, usa `center` em `way`/`relation`,
monta endereço de `addr:*`, `phone`/`contact:phone`, `website`/`contact:website`,
categorias de `shop`/`amenity`), constantes `DEFAULT_OVERPASS_URL`,
`DEFAULT_OVERPASS_AMENITY_TYPES` e `DEFAULT_OVERPASS_RETRY_STATUSES`, e cliente
assíncrono `OverpassPlacesBackend` (`search_nearby`, `search_bbox`,
`fetch_tags`, contexto `async with`/`aclose()`, `user_agent` explícito não
genérico, validação contra injeção em Overpass QL para `amenity_types` e
`osm_id`, retry com backoff exponencial via `RetryPolicy` ou `HTTPClient` em
`429`/`502`/`503`/`504`). Fake offline `FakePlacesBackend` em
`testing/fakes/geo.py` (re-exportado em `testing/fakes/__init__.py`) com
contrato verificado em `tests/testing/test_fakes_contract.py` (`SEAMS` e
`METHOD_SEAMS`). Testes: `tests/geo/test_places.py` (`httpx.MockTransport`).
Docs: `docs/recipes/places.md` + `.en.md`, `docs/recipes/fakes.md` + `.en.md`,
`docs/reference/web-ui-utils/geo.md` e `testing-fakes.md`.

## Cliente assíncrono do Apify e scraping de Instagram (#900)

`tempest_fastapi_sdk/integrations/scraping/apify/`: `apify_http_client` (Bearer
header, nunca `?token=...`, `retry_on_read_timeout=False` por padrão),
`ApifyClient.run_actor_sync_items` (normaliza `owner/actor` → `owner~actor`,
recusa path traversal com `ValueError`, levanta `ApifyRequestException` — HTTP
`502`, `APIFY_REQUEST_FAILED`, traduzida em `pt-BR` e `en-US` — em falha HTTP,
de transporte ou payload que não seja lista de objetos), `InstagramApifyScraper`
(`scrape_profile_posts` → `list[InstagramPostSchema]`, `validate_profile` →
`InstagramProfileSchema`) e helpers puros `extract_instagram_username` /
`instagram_profile_url`. Settings em `tempest_fastapi_sdk/settings/apify.py`:
`ApifySettings` (`APIFY_ENABLED`, `APIFY_API_TOKEN`, `APIFY_BASE_URL`,
`APIFY_TIMEOUT`, `apify_http_kwargs()` → `ApifyHttpKwargs`, kill-switch em
`disabled_integrations()` e guarda em `ENV=production`). Fake em
`tempest_fastapi_sdk/testing/fakes/apify.py`: `FakeApifyClient` +
`ApifyActorCall` cobertos por `tests/testing/test_fakes_contract.py`. Testes
offline com `httpx.MockTransport`: `tests/settings/test_apify_settings.py`,
`tests/integrations/scraping/test_apify.py`. Docs bilíngues:
`docs/recipes/apify.md` (`.en.md`) e referência em
`docs/reference/integrations-payments/integrations-scraping-apify.md`.

## `ZapSettings` e `zap_http_client` (#894)

Configuração e abertura do cliente HTTP do gateway zap-api sem repetir o header
`x-api-key` nem a validação de boot por serviço:

- `ZapSettings(BaseAppSettings)` e `ZapHttpKwargs` em
  `tempest_fastapi_sdk/settings/zap.py` (re-exportados em `settings/__init__.py`,
  e `ZapSettings` também na raiz): `ZAP_ENABLED` (kill-switch com `"zap"` em
  `disabled_integrations()`), `ZAP_BASE_URL`, `ZAP_API_KEY`,
  `ZAP_WEBHOOK_SECRET`, `ZAP_TIMEOUT` (`10.0`), `zap_webhook_secret`,
  `zap_http_kwargs() -> ZapHttpKwargs` e `production_violations()` cooperativo.
- `ZAP_API_KEY_HEADER` (`"x-api-key"`) e `zap_http_client(...) -> HTTPClient`
  em `tempest_fastapi_sdk/integrations/messaging/zap/http_client.py`,
  registrados em `_HAND_WRITTEN`, `TYPE_CHECKING` e `__all__` de
  `zap/__init__.py`; recusa `base_url`/`api_key` vazios e `timeout` inválido
  com `ValueError`.
- Guard `tests/test_settings_kwargs_typeddict_guard.py` cobre
  `(ZapSettings, "zap_http_kwargs")`. Testes:
  `tests/settings/test_zap_settings.py` e
  `tests/integrations/messaging/zap/test_http_client.py`. Docs:
  `docs/recipes/zap.md` (+ `.en.md`), `docs/recipes/zap-inbound.md` (+ `.en.md`),
  `docs/recipes/settings.md` (+ `.en.md`),
  `docs/reference/admin-data-api/settings.md` e
  `docs/reference/integrations-payments/integrations-messaging-zap.md`.

## Cliente LinkedIn Posts API, Images API e OAuth 2.0 (#901)

Nova integração em `tempest_fastapi_sdk.integrations.social.linkedin` sobre
`httpx` (sem nova dependência), acompanhada de settings, exceções tipadas e
fake de teste:

- `environment.py`: `LINKEDIN_BASE_URL`, `LINKEDIN_API_VERSION` (`"202505"`),
  `LINKEDIN_RESTLI_PROTOCOL_VERSION` (`"2.0.0"`), `LINKEDIN_PERSONAL_SCOPES`
  (`openid`, `profile`, `w_member_social`), `LINKEDIN_ORGANIZATION_SCOPES`,
  `validate_linkedin_api_version` e `linkedin_http_client(...)`.
- `oauth.py`: `LinkedInOAuthClient` (`authorization_url` sem misturar escopos
  de organização no padrão pessoal, `exchange_code`, `get_userinfo` com
  `person_urn`).
- `client.py` + `schemas.py`: `LinkedInClient` (`publish_post` lendo
  `x-restli-id`, `upload_image` em 2 passos, `delete_post` com URN
  percent-encoded), enums `BaseStrEnum` (`LinkedInVisibilityEnum`,
  `LinkedInFeedDistributionEnum`, `LinkedInLifecycleStateEnum`) e schemas
  Pydantic.
- `settings/linkedin.py`: `LinkedInSettings` (`LINKEDIN_ENABLED`,
  `LINKEDIN_CLIENT_ID`, `LINKEDIN_CLIENT_SECRET`, `LINKEDIN_API_VERSION`,
  `LINKEDIN_TIMEOUT`), `LinkedInOAuthKwargs`, `LinkedInHTTPKwargs`,
  `production_violations()` e `disabled_integrations()` (`"linkedin"`).
- `exceptions/integration.py` + `i18n.py`: `LinkedInApiException`,
  `LinkedInUnauthorizedException`, `LinkedInForbiddenException` e
  `LinkedInRateLimitException` com traduções `pt-BR`/`en-US`.
- `testing/fakes/linkedin.py`: `FakeLinkedInClient`, `PublishedLinkedInPost` e
  `UploadedLinkedInImage`, cobertos pelo contrato em
  `tests/testing/test_fakes_contract.py`.
- Verificação: toda a superfície testada offline via `httpx.MockTransport` em
  `tests/integrations/social/test_linkedin.py` e
  `tests/settings/test_linkedin_settings.py` (sem chamada a conta real do
  LinkedIn). Docs: `docs/recipes/linkedin.md` (+ `.en.md`) e
  `docs/reference/integrations-payments/integrations-social-linkedin.md` (+
  `.en.md`).

## `NominatimBackend` com filtros e `bounding_box` + grade espacial (#898)

`tempest_fastapi_sdk/geo/schemas.py`, `tempest_fastapi_sdk/geo/geocoding.py` e
`tempest_fastapi_sdk/geo/grid.py` (re-exportados em `tempest_fastapi_sdk.geo` e
na raiz `tempest_fastapi_sdk`): `GeocodeResult.bounding_box: BoundingBox | None`
parseado de `entry["boundingbox"]` (`[south, north, west, east]`, tolerando
ausência ou formato inválido), filtros `country_codes` (`countrycodes` em
minúsculas separadas por vírgula) e `feature_type` (`featureType`) no construtor
e como overrides keyword-only de `NominatimBackend.geocode` preservando o
`Protocol` `GeocodingBackend` e o `FakeGeocodingBackend`; grade espacial pura
em `Decimal` sem drift binário (`GridCellSchema` frozen/hashable com
`to_coordinate()`, `DEFAULT_GRID_DECIMAL_PLACES = 2`, `round_to_grid` com
`ROUND_HALF_UP`, `cell_for`, `generate_grid` SW→NE recusando bbox invertido e
`neighbor_cells` 3×3 respeitando `[-90, 90]` / `[-180, 180]`). Testes:
`tests/geo/test_geocoding.py` e `tests/geo/test_grid.py`. Docs:
`docs/recipes/geo.md` + `.en.md` e `docs/reference/web-ui-utils/geo.md`.

## Google Places API (New) v1 sobre `PlacesBackend` (#902)

`tempest_fastapi_sdk/integrations/places/google_places/client.py` (re-exportado
em `tempest_fastapi_sdk.integrations.places.google_places`) e
`tempest_fastapi_sdk/settings/google_places.py` (re-exportado em
`tempest_fastapi_sdk.settings` e na raiz): `GooglePlacesSettings`
(`GOOGLE_PLACES_ENABLED`, `GOOGLE_PLACES_API_KEY`, `GOOGLE_PLACES_BASE_URL`,
`GOOGLE_PLACES_TIMEOUT`, `production_violations()`, `disabled_integrations()`
com `"google_places"`, `google_places_http_kwargs() -> GooglePlacesHTTPKwargs`),
fábrica `google_places_http_client` (`X-Goog-Api-Key`), parsers offline
`parse_google_places` / `parse_google_place` e cliente assíncrono
`GooglePlacesClient` satisfazendo `PlacesBackend` (`search_nearby` via
`POST /v1/places:searchNearby` com `DEFAULT_NEARBY_FIELD_MASK` enxuto,
`get_place_details` e `get_place_website` via `GET /v1/places/{place_id}` com
validação contra path traversal, percent-encoding e `404 -> None`). Exceção
`GooglePlacesException` (`502`, `GOOGLE_PLACES_ERROR`, i18n `pt-BR`/`en-US`).
`PlaceSchema.coordinate` tornado opcional (`Coordinate | None = None`) para
suportar consultas de detalhes sem `location`. Testes offline via
`httpx.MockTransport` em `tests/integrations/places/test_google_places.py` e
`tests/settings/test_google_places_settings.py` (não medido contra a API live do
Google Places). Docs: `docs/recipes/places.md` + `.en.md`,
`docs/recipes/settings.md` + `.en.md` e
`docs/reference/integrations-payments/integrations-places-google-places.md` (+
`.en.md`).

## Endurecimento de auth: 422 do hash, TTL zero, desafio do bearer, fontes vazias, claims legadas (#967, #968, #970, #971, #972)

- `PasswordTooLongException(ValidationException, ValueError)` em
  `tempest_fastapi_sdk/exceptions/validation.py`: `PasswordUtils.hash` /
  `hash_async` a levantam acima de 72 bytes UTF-8 (422, chave
  `PASSWORD_TOO_LONG`, `details={"max_bytes", "length_bytes"}`).
- `JWTUtils.encode(ttl=timedelta(0))` emite `exp == iat`.
- `WWW-Authenticate` em todo 401 de `make_bearer_token_dependency`,
  `make_jwt_user_dependency` e `make_mfa_required_dependency` (`Bearer` sem
  token, `Bearer error="invalid_token"` no recusado).
- Valor vazio em header, cookie ou query conta como ausente na busca.
- `DEFAULT_LEGACY_TYPE_CLAIMS = ("type", "token_type")` em
  `tempest_fastapi_sdk/utils/token_types.py`, default de `legacy_claims` em
  todo ponto que o aceita.
- Testes: `tests/api/test_bearer_challenge.py`,
  `tests/api/test_token_type_strict.py`, `tests/utils/test_token_types.py`,
  `tests/utils/test_jwt.py`, `tests/utils/test_password.py`. Docs:
  `docs/recipes/security.md`, `docs/recipes/http/auth.md`,
  `docs/recipes/auth-flow/settings.md` (+ `.en.md`).

## Variantes async do bcrypt e login sem travar o event loop (#950)

- `PasswordUtils.hash_async` / `verify_async` / `dummy_verify_async` em
  `tempest_fastapi_sdk/utils/password.py`: a chamada síncrona em
  `asyncio.to_thread` (o `bcrypt` solta o GIL).
- Todo caminho async do SDK que fazia bcrypt usa thread: `UserAuthService`
  (13 chamadas), `SessionAuth.authenticate`,
  `UserModelAuthBackend.authenticate` (inclusive `user.check_password`), o
  `apply_password_fields` do create/edit do admin e o `set_password` do CLI
  `tempest user`.
- Teste determinístico (heartbeat no loop abre a trava do bcrypt; no loop,
  a trava estoura): `tests/auth/test_password_offload.py`. Docs:
  `docs/recipes/http/auth.md` (+ `.en.md`) e os exemplos de `README.md`,
  tutorial, arquitetura, segurança e reset de senha passam a usar as
  variantes async.

## `PasswordUtils.verify` com truncamento legado de 72 bytes (#912)

Compatibilidade de verificação de senha no `bcrypt >= 5.0.0` para hashes legados produzidos por `passlib` / `bcrypt < 5` a partir de senhas com mais de 72 bytes UTF-8:

- `PasswordUtils(*, rounds: int = 12, truncate_legacy_bcrypt: bool = True)` em
  `tempest_fastapi_sdk/utils/password.py`: `verify` trunca
  `plain.encode("utf-8")[:72]` antes de `bcrypt.checkpw` quando
  `truncate_legacy_bcrypt=True` (default), reproduzindo o truncamento em bytes
  que `bcrypt < 5` (medido em `bcrypt 4.3.0`) fazia — inclusive em cortes no
  meio de caracteres UTF-8 multibyte — e oferecendo opt-out explícito
  (`truncate_legacy_bcrypt=False`) para serviços sem hashes legados.
- `PasswordUtils.hash` nunca trunca e recusa acima de 72 bytes UTF-8 (desde
  #967 com `PasswordTooLongException`, que herda de `ValueError`).
- Testes em `tests/utils/test_password.py` (`TestPasswordUtils`); docs
  bilíngues em `docs/recipes/auth-flow/settings.md` (+ `.en.md`) e
  `docs/recipes/http/auth.md` (+ `.en.md`).

## Cliente endurecido para `gosom/google-maps-scraper` (#903)

`tempest_fastapi_sdk/integrations/places/gmaps_scraper/` (`client.py`,
`parser.py`), `tempest_fastapi_sdk/settings/gmaps_scraper.py` e
`tempest_fastapi_sdk/exceptions/integration.py`:

- `GmapsScraperSettings` (opt-in com `GMAPS_SCRAPER_ENABLED=False`, validação
  em produção para `GMAPS_SCRAPER_URL` quando ativo,
  `GMAPS_SCRAPER_MAX_TIME_SECONDS >= 180` e timeouts > 0) +
  `GmapsScraperHTTPKwargs` (`gmaps_scraper_http_kwargs()`), mais
  `GmapsScraperJobError` (`502`, `GMAPS_SCRAPER_JOB_ERROR`, i18n `pt-BR`/`en-US`).
- `gmaps_scraper_http_client`, `GmapsScraperClient` (satisfaz `PlacesBackend`
  via `search_nearby`; `build_job` trava `fast_mode=True` e `email=False` na
  assinatura sem `fast_mode`/`proxies`, converte `max_time_seconds >= 180` para
  nanossegundos do Go; `scrape` valida `job_id` contra path traversal, faz
  polling até `"ok"`/`"failed"`/`wait_seconds`, baixa CSV e sempre executa
  `DELETE /api/v1/jobs/{job_id}` no `finally` logando falhas de limpeza sem
  mascarar a exceção original) e `parse_gmaps_csv` (dedup por `place_id`,
  normalização dos 27 estados BR para UF e telefones BR para `+55 DD ...`,
  `review_rating` zero → `None`, tolerância a `complete_address` malformado,
  `source="gmaps_scraper"`).
- `FakeGmapsScraperClient` em `testing/fakes/gmaps_scraper.py` (re-exportado em
  `testing/fakes` e `testing`), com contrato verificado em
  `tests/testing/test_fakes_contract.py`.
- Testes: `tests/integrations/places/test_gmaps_scraper.py` e
  `tests/settings/test_gmaps_scraper_settings.py`. Docs:
  `docs/recipes/gmaps-scraper.md` + `.en.md` (com `Dockerfile` e
  `docker-compose.yaml` endurecidos) e
  `docs/reference/integrations-payments/integrations-places-gmaps-scraper.md`.

## `locale_resolver` nos handlers de erro (#911)

`register_exception_handlers(..., locale_resolver=...)` e as três factories que
localizam (`AppException`, `HTTPException` 4xx com `envelope_client_errors`,
422). O resolver roda antes do `Accept-Language`; tag fora do catálogo cai no
header. Código em `api/error_locale.py`: `LocaleResolver`,
`make_locale_resolver` (`?lang=` → `request.state.locale` →
`request.state.user.locale`) e o `_resolve_request_locale` que os handlers
chamam. `MessageCatalog.supports` e `_` aceito como separador em
`exceptions/i18n.py`. Teste: `tests/api/test_locale_resolver.py`. Doc: seção
"A língua que o usuário escolheu no app" em `docs/recipes/http/bootstrap.md`
(+ `.en.md`).

## `envelope_builder` nos handlers de erro (#910)

`register_exception_handlers(..., envelope_builder=...)` troca o corpo de todo
erro que os handlers respondem (`AppException`, `HTTPException` 4xx/5xx, 500
não tratado, 422 quando registrado) mantendo status e headers. Código em
`api/error_envelope_builder.py`: `ErrorEnvelopeContext`, `ErrorEnvelopeBuilder`
e `_render_envelope` (fallback para o envelope do SDK quando o builder levanta).
O OpenAPI continua descrevendo o envelope do SDK — `error_response_schema=`
ficou fora. Teste: `tests/api/test_envelope_builder.py`. Doc: seção "O seu
próprio envelope de erro" em `docs/recipes/http/bootstrap.md` (+ `.en.md`).

## `before_send` do Sentry que redige pelo valor (#914)

`make_sentry_before_send(policy=None)` (`core/sentry.py`) devolve um
`SentryBeforeSend` — protocolo genérico no tipo do evento, aceito por mypy e
basedpyright em `sentry_sdk.init(before_send=...)` no `sentry-sdk` 2.56.0 e
3.0.2 — que roda `RedactionPolicy.redact_in_place` no evento, pulando o
`_meta` do topo. Política default: as chaves e padrões da redação de log mais
`SECRET_KEY_PATTERN`, escrevendo `[Filtered]`. `redact_in_place` é a peça por
baixo: sem limite de profundidade (pilha explícita, ciclo percorrido uma vez),
no lugar, preservando tupla, named tuple, `frozenset`, `bytes` e `bytearray`,
sem `str()` em objeto desconhecido. O `sentry-sdk` serializa o evento antes do
`before_send` (bytes chegam como `"b'...'"`, tupla como lista), então dentro
do Sentry o ganho é a profundidade e o redigir por valor. Receita:
`docs/recipes/sentry.md`. Testes no repositório `tempest-common` (desde a 1.3.2): `tests/redaction/test_sentry.py` (com o
`sentry-sdk` real e o controle sem callback provando o vazamento) e
`tests/redaction/test_redaction_in_place.py`.

## `make_zap_inbox_router`: webhook do zap-api sobre `ZapInbox` com resposta em background (#897)

`integrations.messaging.zap.router` ganhou a rota que junta verificação,
`ZapInbox` e resposta assíncrona — o boilerplate que todo bot reescrevia
(rota + controller + repositórios + `BackgroundTasks`):

- `make_zap_inbox_router(*, session_factory, message_model, delivery_model,
  client_dependency, secret | verify, on_reply=None, should_reply=is_replyable,
  accepted_servers=DEFAULT_ACCEPTED_SERVERS, path, tags, include_in_schema=False,
  docs_locale)`: `claim` em `message.received`, `track` nos status, `200` com
  `ZapWebhookResponseSchema`, `ignored` para evento não modelado, fail-closed na
  assinatura e `ValueError` na construção para `session_factory` com parâmetro
  obrigatório.
- `on_reply` roda em `BackgroundTasks` com `ZapInbox` sobre uma sessão nova,
  aberta pelo mesmo `session_factory` depois que a sessão do request (registrada
  com `scope="function"`) fechou; exceção é logada com `message_id` e engolida.
- Apelidos `ZapClientDependency`, `ZapInboxReplyHandler`,
  `ZapShouldReplyPredicate`; `RouteDocs` `zap.receive_zap_inbox` bilíngue.
- Testes: `tests/integrations/messaging/zap/test_inbox_router.py` (SQLite em
  arquivo, provando sessão do request fechada antes do `on_reply` e linha
  gravada em background visível numa leitura nova). Docs:
  `docs/recipes/zap-inbound.md` (+ `.en.md`, passo 3) e
  `docs/reference/integrations-payments/integrations-messaging-zap-router.md`.

## `BaseModel` em mixins para adotar o SDK em schema existente (#908)

O `BaseModel` virou composição de mixins, e um serviço com tabelas em
produção monta só as colunas que tem:

- `db/model.py`: `UUIDPrimaryKeyMixin`, `IntegerPrimaryKeyMixin`,
  `ActiveFlagMixin`, `TimestampMixin`, `NaiveTimestampMixin`. O `BaseModel`
  compõe os três primeiros; DDL idêntico ao de antes
  (`tests/db/test_model_mixins.py::TestBaseModelRegression`). O
  `SoftDeleteMixin` (`deleted_at`) segue separado e intacto.
- `db/datetime_type.py`: `NaiveUtcDateTime` (UTC sem fuso, recusa outro
  offset), renderizado pelo `render_enum_types` como
  `sa.TIMESTAMP(timezone=False)`.
- `schemas/response.py`: `PrimaryKeySchemaMixin[IdT]`,
  `ActiveFlagSchemaMixin`, `TimestampSchemaMixin`, `BaseResponseSchema[IdT =
  UUID]`.
- Decisão: a issue propunha `TimestampMixin(naive=True)`; ficaram duas
  classes irmãs, cada uma declarando as colunas estaticamente, sem
  parâmetro de subclasse nem fábrica de classe. O
  mixin de `is_active` chama `ActiveFlagMixin` porque `SoftDeleteMixin` já
  existia com outro sentido.
- Docs: `docs/recipes/database/existing-schema.md` (+ `.en.md`).

## `BaseRepository` sobre model de fora do `BaseModel`, chave genérica (#909)

- `db/repository.py`: `RepositoryModelProtocol` (só `__mapper__`) limita o
  model; o construtor confere `id` e `created_at` no mapper. Terceiro
  parâmetro `PrimaryKeyT = UUID` tipa as assinaturas por chave.
- Decisão: a issue pedia um `Protocol` com `id` e `created_at`. Declarados
  como propriedades, mypy recusava o próprio `BaseModel` quando
  `BaseRepository[Model]` era escrito antes de as anotações `Mapped[...]` do
  model serem analisadas (medido: importar `tempest_fastapi_sdk.db` antes de
  `db.repository` bastava). Por isso as duas colunas são checadas em
  runtime e o protocolo fica só com `__mapper__`.
- `soft_delete`/`restore` sem `is_active` levantam `TypeError` com o motivo;
  as escritas auditadas com snapshot fora do `BaseModel` também, quando o
  repository tem `audit_model=` (sem ele, o `RuntimeError` de sempre vem
  antes).
- Fora de escopo aqui: `BaseService`/`BaseController` ficaram com
  `id: UUID`; a chave genérica chegou neles no #930 (seção abaixo).
- Testes: `tests/db/test_repository_foreign_model.py` (CRUD, `paginate`,
  `cursor_paginate`, `bulk_upsert`, e mypy sobre um módulo consumidor).

## `dialect_insert` e `bulk_upsert` com linhas, `set_` e `commit=False` (#913)

- `db/upsert.py`: `dialect_insert(session_or_bind, model)` (PostgreSQL ou
  SQLite pelo dialeto), `DialectInsert`, `SessionOrBind`. Substitui o
  `_insert_on_conflict` privado do `WebhookInbox`.
- `BaseRepository.bulk_upsert`: `returning="rows"|"ids"|"count"`,
  `set_` (`UpsertSet`: mapeamento ou função de `excluded`) e `commit`.
  `returning_ids` continua valendo e conflita com `returning`.
- Decisão: a issue propunha `returning="ids"` como padrão; o padrão é `None`,
  que mantém o retorno atual (contagem) para não quebrar quem já chama.
- Testes: `tests/db/test_dialect_insert.py` (SQLite + PostgreSQL via docker
  ou `TEST_POSTGRES_URL`). Docs: seção nova em
  `docs/recipes/database/bulk.md` (+ `.en.md`).

## `BaseService`, `BaseController`, `TenantScopedRepository` e `StoredFileServiceMixin` com chave genérica (#930)

- `services/base.py`: `BaseService[RepositoryT, ResponseT, UpdateT, PrimaryKeyT]`
  (default `UUID`) tipa `get_by_id`, `update` e `delete`; `RepositoryT` sobe
  o bound para `BaseRepository[Any, Any, Any]`.
- `controllers/base.py`: `BaseController[ServiceT, ResponseT, UpdateT, PrimaryKeyT]`
  (default `UUID`) tipa `get_by_id`, `update` e `delete` com `PrimaryKeyT` de
  classe (medido no pyright: usar um `TypeVar` de método quebrava
  `reportIncompatibleMethodOverride` em subclasses que sobrescrevem
  `get_by_id(self, id: UUID)` ou `get_by_id(self, id: int)`); `ServiceT` sobe
  o bound para `BaseService[Any, Any, Any, Any]`.
- `db/tenant.py`: `TenantScopedRepository[TenantModelType, TenantResponseT, TenantPrimaryKeyT]`
  troca o bound de `BaseModel` para `RepositoryModelProtocol`, encaminha o
  terceiro parâmetro ao `BaseRepository`, usa `self._id_column` em
  `_check_instance_write`/`delete`/`delete_batch` e mantém `tenant_id: UUID`.
- `services/file_mixin.py`: `StoredFileServiceMixin[ModelType, PrimaryKeyT]`
  troca o bound para `RepositoryModelProtocol` e tipa `ref: PrimaryKeyT | ModelType`
  em `set_file` e `clear_file`.
- Testes: `tests/services/test_generic_pk_typing.py` (consumidor mypy `--strict`,
  medido também no pyright), testes runtime com chave `int` em
  `tests/services/test_base.py`, `tests/services/test_file_mixin.py`,
  `tests/controllers/test_base.py`, `tests/db/test_tenant.py` e guards de
  bound/parâmetros em `tests/controllers/test_generic_bounds.py` e
  `tests/controllers/test_response_binding.py`.
- Docs: `docs/recipes/database/existing-schema.md` (+ `.en.md`).

## `DEPRECATED_ENV_ALIASES` lido na fonte, conversores e `ENV_ALIASES_STRICT` (#915)

- `settings/env_aliases.py` e `settings/base.py`: `DeprecatedEnvAliasesSettingsSource`,
  `EnvAliasConverter`, `ENV_ALIASES_STRICT_VAR` e
  `BaseAppSettings.DEPRECATED_ENV_CONVERTERS` (re-exportados em
  `tempest_fastapi_sdk.settings` e na raiz).
- Todo `DEPRECATED_ENV_ALIASES` declarado em qualquer classe da MRO popula o
  campo canônico do ambiente e do `.env` sem `AliasChoices`, emitindo
  `DeprecationWarning` e log estruturado (`tempest_fastapi_sdk.settings`) sem
  imprimir valores; conflito com valores diferentes continua levantando
  `SettingsError` (inclusive em `reject_conflicting_env_aliases`).
- `DEPRECATED_ENV_CONVERTERS` (`canonical -> (Mapping[str, str]) -> str | None`)
  cobre migrações não-1:1 (ex.: `ACCESS_TOKEN_EXPIRE_DAYS` →
  `JWT_ACCESS_TTL_SECONDS`, `REDIS_HOST`/`PORT`/`DB`/`PASSWORD` → `REDIS_URL`),
  com visão somente leitura do ambiente mesclado, rastreamento das chaves
  lidas, checagem de conflito contra o nome canônico e proteção contra
  vazamento de segredos.
- `ENV_ALIASES_STRICT` truthy (`1`/`true`/`yes`/`on`/`t`/`y`) falha o boot com
  `SettingsError` listando a tabela `OLD -> NEW` para qualquer alias ou
  conversor detectado. `StorageSettings` migrou os 8 pares `MINIO_*` →
  `STORAGE_*` para fora de `AliasChoices`, e `EnvironmentSettings` mantém o
  mecanismo sem ler `.env` quando `ENV=test`.
- Testes: `tests/settings/test_deprecated_env_aliases.py` e
  `tests/settings/test_storage_settings.py`. Docs:
  `docs/recipes/env-migration.md` (+ `.en.md`),
  `docs/recipes/storage.md` (+ `.en.md`) e
  `docs/reference/admin-data-api/settings.md`.

## Observabilidade e timing por camada (`core.timing`, `JSONFormatter`, `AccessLogMiddleware`)

- `core/timing.py`: `@timed(layer, op=None, *, threshold_ms=0.0, level=logging.INFO, error_level=logging.ERROR, logger_name=DEFAULT_TIMING_LOGGER)` (sync e async, preserva assinatura exata via `TypeVar` limitado a `Callable[..., object]`, loga `layer`, `op`, `duration_ms`, `outcome` e `error`, sempre registra erros mesmo abaixo de `threshold_ms`, acumula no `ContextVar` por requisição e abre span OpenTelemetry filho quando `[otel]` está instalado — no-op sem `[otel]`).
- `@instrument_layer(layer, *, threshold_ms=0.0, level=logging.INFO, error_level=logging.ERROR, logger_name=DEFAULT_TIMING_LOGGER, include_sync=False, exclude=())`: decorator de classe preservando `type[T] -> type[T]`, compatível com subclasses de `BaseController`, `BaseService`, `BaseRepository` e classes comuns; envolve métodos públicos (inclusive herdados, com `op="<Subclasse>.<método>"`, sem mutar base classes), pula privados/dunders/`@property`/geradores, preserva `@classmethod`/`@staticmethod` e não envolve duas vezes métodos já marcados por `@timed`.
- `layer_timings_ctx`, `start_layer_timings`, `record_layer_timing`, `get_layer_timings` e `clear_layer_timings` (reexportados em `core` e na raiz `tempest_fastapi_sdk`).
- `core/logging.py`: `JSONFormatter` lê `sys.modules.get("opentelemetry.trace")` (zero import / zero overhead sem `[otel]`) e anexa `trace_id` (32 hex) e `span_id` (16 hex) em minúsculas quando há span ativo gravando válido.
- `api/middlewares/access_log.py`: `AccessLogMiddleware(..., include_layer_timings=False)` (opt-in) com `True` vincula o acumulador por requisição, garante reset no `finally` (mesmo em 500 não tratado) e inclui `layers: {"<layer>_ms": <rounded_ms>, ...}` em `extra` somente quando ao menos uma camada foi medida.
- Testes: `tests/core/test_timing.py`, `tests/logging/test_config.py` no repositório `tempest-common` (desde a 1.3.2) e `tests/api/test_access_log.py`. Docs: `docs/recipes/layer-observability.md` (+ `.en.md`) e `docs/reference/admin-data-api/core.md`.

## Inserção sem round trip por linha e contagem sem `ORDER BY` (`BaseRepository`, #952)

- `add`/`add_all`/`save_with_outbox`/`add_audited` não fazem mais
  `session.refresh` por instância: só a coluna que o flush deixou
  descarregada (ou tudo, com `expire_on_commit=True`) é relida, num
  `SELECT ... WHERE pk IN (...)` por classe e lote de 500 chaves; chave
  composta e instância única caem no `session.refresh`.
- `reload_after_insert: ClassVar[bool] = False` relê toda linha inserida
  (tabela com trigger que reescreve coluna).
- `paginate` conta a subquery sem `ORDER BY`, exceto quando a query recebida
  tem `LIMIT`/`OFFSET`/`FETCH`.
- Testes: `tests/db/test_repository_roundtrips.py`. Docs:
  `docs/recipes/database/repository.md` (+ `.en.md`).

## O 500 não é relançado (`register_exception_handlers`, `ErrorEnvelopeMiddleware`, #955)

- Depois do envelope de 500, a exceção não volta para o servidor ASGI: o
  uvicorn não loga o traceback de novo nem fecha a conexão keep-alive.
- `register_exception_handlers(..., reraise_server_exceptions=False)` e
  `ErrorEnvelopeMiddleware(..., reraise=False)` (keyword-only) devolvem o
  contrato do Starlette quando ligados, para o `TestClient` levantar.
- Stream que quebra depois de a resposta começar continua relançado.
- Testes: `tests/api/test_error_envelope.py` (`TestReraiseOptIn`). Docs:
  `docs/architecture.md`, `docs/recipes/testing.md` (+ `.en.md`).

## Guard de egress no `WebhookSender` e um `is_public_address` só (#1000)

- `WebhookSender(..., allow_private_networks=False, resolver=None)`: por
  padrão recusa destino não público (loopback, RFC 1918, link-local/metadados,
  CGNAT, ULA, e as grafias IPv6 desses), resolve o host uma vez por tentativa
  e conecta no IP validado com `Host` + SNI no nome (DNS rebinding fechado),
  não segue redirect; destino recusado volta como `WebhookDelivery` com
  `attempts=0` e `error="refused: ..."`. `allow_private_networks=True` é o
  opt-out para URL da própria configuração.
- Header extra em `send(headers=)` não duplica nem sobrescreve, em qualquer
  caixa, os headers do sender nem `Host`.
- `utils/_egress.py` é o mecanismo único: `is_public_address` (agora
  desembrulha NAT64 `64:ff9b::/96` e recusa `::/96` e `fec0::/10`),
  `pin_public_address` e `tls_name_matches`, usados por `WebhookSender`,
  `ContentExtractor` e `WebPushDispatcher`.
- Testes: `tests/api/test_outbound_webhooks_egress.py`. Docs:
  `docs/recipes/http/webhooks.md` (+ `.en.md`).

## Mercado Pago simulado sobrevive a reinício (`--state-file`)

- `tempest mercado-pago fake-api --state-file <arquivo>` e
  `make_fake_orders_app(api, state_file=...)`: carrega o estado do SQLite na
  partida e salva depois de cada `POST`. Sem o arquivo, segue em memória.
- `testing/fakes/mercado_pago/state.py`: `SqliteOrdersStateStore`
  (`load`/`save`, reescreve o estado inteiro numa transação; só `sqlite3`) e
  `STATE_SCHEMA`. `orders_api.py`: `FakeOrdersSnapshot` (orders, respostas de
  idempotência, `instance` e `minted`) e
  `FakeMercadoPagoOrdersAPI.snapshot()`/`restore()`. Os gatilhos de teste
  (`decline_next_card`, `lose_next_answer`) e `calls` não persistem.
- Testes: `tests/testing/test_fake_mercado_pago_state.py` (inclui dois
  processos `fake-api` reais sobre o mesmo arquivo). Docs:
  `docs/recipes/cli/integrations.md`, `docs/recipes/fakes.md` (+ `.en.md`).

## Dead-letter de evento sem passo manual (#1029)

- `MessageBroker.on(topology: RetryTopology)`: assina `topology.main`,
  registra a cadeia para o `dead_letter()` e o `connect()`
  (`declare_topology()`) declara e liga as três filas antes dos assinantes.
  `declare_retry_topology()` continua para quem declara fora do worker.
- `dead_letter()` trata a primeira falha como terminal em fila que não
  devolve a mensagem (sem dead-letter, ou com a DLQ que o
  `DeadLetterSpec.queue` nomeia); dead-letter exchange desconhecida mantém o
  orçamento e loga um warning por fila.
- `make_dead_letter_middleware(..., terminal=)`: callback por nome de fila.
- Testes: `tests/queue/test_dead_letter_chain.py`,
  `tests/queue/test_fanout_live.py` (`TestRetryChainWithoutManualSteps`).
  Docs: `docs/recipes/queue-tasks/events-reliability.md` (+ `.en.md`).

## Cron inválido recusado no registro (#1034)

- `tasks/cron.py`: `validate_cron(expr) -> str` checa a gramática que o
  `pycron.is_now` avalia (cinco campos, faixa por campo, passo `>= 1`,
  `A <= B`, nome de dia só no dia da semana e fora de intervalo com passo).
  `normalize_schedule` chama para toda entrada com `cron`; `TaskQueue.cron` e
  `AsyncTaskScheduler.cron` passam a montar o schedule pelo
  `normalize_schedule`, então as cinco portas recusam igual.
- Testes: `tests/tasks/test_cron.py` (`TestValidateCron`),
  `tests/tasks/test_scheduler.py` (`TestInvalidCronRefusedAtEveryDoor`).
  Docs: `docs/recipes/queue-tasks/periodic.md` (+ `.en.md`).
- Em aberto: schedule que chega por outra fonte (`RedisScheduleSource` com
  `schedule_by_cron`) não passa pelo SDK e ainda pode parar o loop.

## Mensagem que o worker não roda vai ao dead-letter (#1035)

- `tasks/undeliverable.py`: `install_undeliverable_guard(broker, sinks)`
  troca o `listen` da instância por um gerador que faz as duas checagens do
  `Receiver.callback` (formatter + `find_task`); a mensagem que falha vai a
  cada sink como `DeadLetter(retries=0)` e recebe ack; tarefa desconhecida
  sem nenhum sink fica sem ack (warning uma vez por nome). `UnknownTaskError`
  (`LookupError`, com `task_name`). `TaskQueue.__init__` instala o guard e
  `TaskQueue.dead_letter` acrescenta o sink à lista que ele lê.
- Testes: `tests/tasks/test_undeliverable.py` (receiver real sobre um broker
  que entrega `AckableMessage`; fixa também que o receiver sozinho não dá
  ack). Docs: `docs/recipes/queue-tasks/tasks-reliability.md` (+ `.en.md`).

## Política de depreciação (v0.390.0, #1065)

- `core/deprecation.py`: `TempestDeprecationWarning(DeprecationWarning)`
  (exportado do topo e de `core`); `Deprecation` (módulo, `old`, `new`,
  `since`, `removed_in`, `owner` para parâmetro) e o registro `DEPRECATIONS`;
  helpers internos `find_deprecation`, `warn_deprecated`,
  `deprecated_module_getattr(__name__, globals())` (nome antigo resolve para
  o novo, avisa uma vez por processo e na linha do chamador, inclusive em
  `from x import antigo`) e `@renamed_parameter("antigo")` (passar os dois
  levanta `TypeError`). Janela mínima: `MIN_DEPRECATION_MINORS = 10`.
- Registradas: `testing.test_database`, `testing.test_session` e
  `settings.MinIOSettings`, depreciadas na 0.309.0; `utils.regex.CPF`,
  `CNPJ`, `CPFOrCNPJ`, `PhoneBR`, `CEP` e `queue.AsyncBrokerManager`
  (também em `queue.manager`), que eram apelidos silenciosos, depreciados na
  0.390.0. Todas removidas na 1.0.0: nada sai numa 0.x.
- Aliases de env do SDK (`MINIO_*` do `StorageSettings`, achados por
  `settings.env_aliases.sdk_declared_env_aliases`) avisam com
  `TempestDeprecationWarning` e saem em
  `core.deprecation.SDK_ENV_ALIASES_REMOVED_IN` (`1.0.0`); alias declarado
  pelo consumidor segue `DeprecationWarning`.
- Raiz congelada: `tests/test_root_exports_frozen_guard.py` (908 nomes em
  `tempest_fastapi_sdk.__all__`); nome novo sai do subpacote.
- A suíte roda com
  `error::tempest_fastapi_sdk.core.deprecation.TempestDeprecationWarning`.
- Guards: `tests/test_deprecation_registry_guard.py`,
  `tests/test_changelog_migration_guard.py` (`**Quebra` → `**Migração:**`
  em `[Unreleased]` e releases depois da 0.389.0). Testes:
  `tests/core/test_deprecation.py`. Docs: `docs/deprecation.md` (+ `.en.md`).

## Catraca de tamanho de arquivo e `admin/router.py` partido (v0.390.0, #1064)

- `tests/test_file_size_guard.py`: nenhum `.py` escrito à mão de
  `tempest_fastapi_sdk/` ou `tests/` passa de 1000 linhas; os 47 que já
  passavam ficam em `OVERSIZED_FILES` com a contagem exata e não podem
  crescer, e encolher exige baixar o número. Módulo gerado
  (`Do not edit by hand`) é isento.
- `admin/router.py` (8491 linhas) virou 616: `make_admin_router` monta um
  `AdminRouterContext` (cadeia `_router_context` → `_router_scope` →
  `_router_relations` → `_router_forms` → `_router_detail`, os helpers que
  eram closures viraram métodos) e chama os instaladores de rota
  `_routes_auth`, `_routes_pages`, `_routes_list`, `_routes_create`,
  `_routes_bulk`, `_routes_detail`, `_routes_edit`, `_routes_impersonation`,
  `_routes_tools` e `_routes_storage`, na ordem original de registro. Os
  helpers de módulo foram para `_router_base`, `_router_queries` e
  `_router_records` e são reimportados em `router.py`. Maior módulo novo:
  803 linhas. As 45 rotas saem na mesma ordem, com o mesmo path, método e
  nome (comparado contra o router da `86f84e57`).
- Os outros 46 foram partidos nos PRs #1077–#1083 (abaixo). Fica só o
  `__init__.py` raiz: 4630 linhas, 1952 depois do #1086 (#1085 fase 1).
  Abaixo de 1000 só quando a raiz for esvaziada no plano da 1.0 (#1073).

## Arquivos grandes partidos (#1064, PRs #1077–#1083)

Refactor puro: nenhum nome público mudou de caminho de import (todos
re-exportados com `as` + `__all__`), e `OVERSIZED_FILES` ficou só com
`tempest_fastapi_sdk/__init__.py`. Classe pública grande continua definida
no módulo original e herda mixins internos `_*`; a referência lista os
métodos herdados com `inherited_members`.

- `settings/mixins.py` (6256) → pacote `settings/mixins/` por família;
  `AuthSettings` herda `_AuthSettingsBase`.
- `auth/service.py` (5134), `auth/router.py` (2799), `auth/schemas.py`,
  `auth/pages.py`, `api/oauth.py`: `UserAuthService` herda a cadeia
  `_service_core` → … → `_service_recovery`; o router monta um
  `AuthRouterContext` e chama `install_*_routes` na ordem original.
- `db/repository.py` (3576), `db/enum_migrations.py`, `db/migrations.py`,
  `admin/config.py`, `admin/storage.py`, `chat/service.py`: `BaseRepository`
  herda `_RepositoryCore` → `Reads` → `Pagination` → `Writes` → `Bulk`.
- `storage/local_client.py`, `storage/minio_client.py`, `tasks/jobs.py`,
  `api/handlers.py`, `api/routers/logs.py`, `utils/email.py`,
  `spreadsheet/reader.py`.
- `cli/layer_lint.py` (3081), `cli/user.py`, `cli/openapi_errors.py`,
  `cli/main.py`, `openapi/parse.py`: o `--help` saiu idêntico byte a byte
  antes e depois, em 110 telas (a raiz mais cada grupo e subcomando,
  percorridos recursivamente pela árvore do Typer).
- `genai/text.py`, `genai/openai_compat.py`, `genai/anthropic.py`,
  `genai/hardware.py`, `genai/pipeline.py`, `modelops/monitoring.py`,
  `modelops/quantize.py`, o adapter e o fake do Mercado Pago.
- `queue/broker.py` (1854) e `tasks/queue.py` (1870): `MessageBroker` e
  `TaskQueue` herdam mixins de construtores, confiabilidade/agendamento e
  hooks, mais o `LifespanDependencyMixin`.
- Testes grandes partidos por tema, com a mesma coleta antes e depois.

## Dependencies de lifespan nos managers (FastAPI 0.166.0)

- `lifespan_dependency` (propriedade, `Depends(<lifespan()>,
  scope="lifespan")`) em `AsyncDatabaseManager`, `AsyncRedisManager`,
  `MessageBroker`, `AsyncQueueManager`, `TaskQueue`,
  `AsyncTaskBrokerManager` e `AsyncTaskScheduler`, vinda de
  `tempest_fastapi_sdk.core.LifespanDependencyMixin`.
  `AsyncDatabaseManager.lifespan()` (entrega o manager) e
  `AsyncRedisManager.lifespan()` (entrega o cliente) são novos.
- `TaskQueue.lifespan_dependency` não sobe o scheduler; com scheduler, a
  receita envolve `tq.lifespan(scheduler=True)` numa dependency de lifespan
  própria.
- Comportamento fixado em `tests/core/test_lifespan.py`: dedup do método
  ligado, ordem (declaração para abrir, inversa para fechar), `lifespan=`
  roda dentro delas, `include_router` funciona, sub-app montada e
  `TestClient` sem `with` levantam `DependencyScopeError`, falha ao abrir
  fecha o que já abriu e o uvicorn loga `Application startup failed`.
- `tempest new`: `src/api/app.py` usa
  `FastAPI(dependencies=[Depends(migrate_on_startup, scope="lifespan"),
  db.lifespan_dependency])`, sem `lifespan=`.
- `max_concurrency`: só docs (receita `docs/recipes/lifespan-dependencies.md`);
  as dependencies que as factories do SDK constroem são baratas, e os
  motores pesados já têm `max_concurrent`. Piso: `fastapi>=0.166.0`.

## `EndpointDoc` no SDK (#1063)

- `tempest_fastapi_sdk.api.EndpointDoc` (`api/endpoint_doc.py`, fora da
  raiz congelada): `summary` e `description` obrigatórias; `deprecated`,
  `operation_id` e `response_description` opcionais. Mypy confere o
  `**doc` no decorator — `tests/api/test_endpoint_doc.py` prova chave
  desconhecida, tipo errado e chave faltando na constante, e chave fora dos
  parâmetros da rota no decorator.
- `tempest new` não gera mais `src/api/docs/base.py`; `service_info.py`
  importa do SDK. Projeto com o `base.py` local antigo continua passando no
  `tempest check` (`tests/cli/test_scaffold_service_standard.py`).
- `RTR006` segue só com `summary=`/`description=`; a mensagem cita o import
  do SDK.

## Raiz da 1.0 = núcleo de 16 nomes (#1085, fase 2)

- `tempest_fastapi_sdk._root_exports.CORE_NAMES`: os 16 nomes que ficam na
  raiz na 1.0.0; `__all__` raiz = núcleo + `__version__`
  (`tests/test_root_exports_frozen_guard.py`, catraca em 17).
- Os outros 891 nomes da raiz resolvem para o mesmo objeto e avisam com
  `TempestDeprecationWarning` dizendo o import do subpacote; entradas
  derivadas do `LAZY_ATTRIBUTES` por `root_export_deprecations()`
  (`tests/test_deprecation_registry_guard.py`: núcleo silencioso, resto
  avisa, mesmo objeto, caminho canônico público no `__all__`). Os apelidos
  da 0.390.0 (`CPF`...) mantêm a mensagem deles.
- `TYPE_CHECKING` mantinha todos os nomes na 0.392.0: import antigo
  passava no `mypy --strict`.
- Repositório inteiro importa do subpacote (SDK, testes, templates do
  `tempest new`, `openapi fix`, geradores de cliente/schemas, docs, README);
  guard `tests/test_root_import_guard.py`.
- Os nomes saíram na 1.0.0 (entrada abaixo); a referência `reference/top`
  mostra o núcleo e o subpacote de cada outro nome.

## 1.0.0: remoções da 0.x e `REMOVED_ENV_VARS` (#1073)

- Raiz = núcleo de 16 nomes + `__version__`; qualquer outro levanta
  `ImportError` (`from ... import`) ou `AttributeError` com ponteiro para o
  guia (`tempest_fastapi_sdk.X`); a raiz da 0.x não volta a resolver
  (`tests/core/test_root_surface.py`, `TestRootSurface` em
  `tests/test_deprecation_registry_guard.py`, lista refeita em
  `tests/_root_names.py`). `_root_exports.py` guarda só o núcleo e a
  mensagem; o mapa da 0.392.0 fica congelado em
  `mkdocs_hooks/former_root_exports.json` (índice da `reference/top`); `__init__.py` raiz 1094 → 143 linhas,
  `OVERSIZED_FILES` vazio.
- Saem `CPF`/`CNPJ`/`CPFOrCNPJ`/`PhoneBR`/`CEP`, `AsyncBrokerManager`,
  `testing.test_database`/`test_session`, `settings.MinIOSettings` e a
  leitura de `MINIO_*`; as entradas da 0.x saem de `DEPRECATIONS`.
- `BaseAppSettings.REMOVED_ENV_VARS`: nome antigo ainda definido (ambiente ou
  `.env`) recusa o boot com `SettingsError` `ANTIGO -> NOVO`, sem valor;
  `StorageSettings` lista as oito `MINIO_*`
  (`tests/settings/test_deprecated_env_aliases.py::TestRemovedEnvVars`).
- Janela de 10 minors volta a valer depois da 1.0 (`TestPostOneWindow`);
  `RELEASE_UNDER_PREPARATION` roda o registro na versão que o branch corta.
- Guia `docs/migration/1-0.md` (+ `.en.md`): como achar os usos na 0.392.0,
  núcleo, de-para de cada grupo, `MINIO_*` → `STORAGE_*`, retornos
  estreitados.

## 1.0.0: MinIO → S3 em toda a superfície, sem apelido

- O cliente fala a API S3 com qualquer storage compatível; a superfície
  passa a se chamar S3: `AsyncS3Client`, `BucketRoutedS3Client`,
  `S3UploadStorage`, módulo `storage.s3_client` (os privados
  `_s3_presign`/`_s3_serve`/`_s3_surface` também), `ArtifactRegistry(s3=)`
  + `.s3`, `StorageSettings.storage_kwargs()`, extra `[s3]`,
  `tempest new --extras s3` (flag `@@if s3@@` nos templates), linha `s3` do
  `tempest doctor`, `S3_EXTRAS = {"s3"}` no `cli.docker_compose`.
- A major quebra direto: nenhum nome MinIO resolve (`ImportError`,
  `ModuleNotFoundError`, `AttributeError`, `TypeError`), o extra `[minio]`
  saiu do `pyproject.toml` e `--extras minio` não é apelido de nada
  (`tests/storage/test_minio_names_removed.py`). `DEPRECATIONS` fica vazio.
- Política (`CLAUDE.md`, `docs/deprecation.md`): a major quebra sem
  apelido; depois da 1.0 uma minor avisa por ≥ 10 minors e o `removed_in` é
  sempre major — guard `removed_outside_a_major` em
  `tests/test_deprecation_registry_guard.py`, que também aceita nome antigo
  pontilhado e mede o `since` contra `RELEASE_UNDER_PREPARATION`. A
  `reference/top` liga os três nomes antigos da raiz da 0.x ao novo
  (`RENAMED_IN_1_0` em `mkdocs_hooks/reference_top.py`).
- Guard `tests/test_s3_naming_guard.py`: nome com `minio` não volta à
  superfície pública (exceções: `MINIO_IMAGE`/`MINIO_MC_IMAGE` do servidor
  MinIO do compose).
- Mantêm o nome do produto: dependência `minio>=7.2.20` e `from minio
  import`, serviço `minio` do compose (servidor MinIO local), `minioadmin`,
  `MINIO_ROOT_*`, `REMOVED_ENV_VARS` `MINIO_* -> STORAGE_*`.
- Guia `docs/migration/1-0.md#minio-s3` (+ `.en.md`) com o de-para.

## `get_or_create` e `add_or_return` no `BaseRepository` (v1.1.0, #1092, #1093)

- `db/_repository_get_or_create.py` (mixin `_RepositoryGetOrCreate`, entre
  `_RepositoryBulk` e `BaseRepository`): `get_or_create(values, *,
  conflict_columns, defaults=None, commit=True)` e `add_or_return(model, *,
  conflict_columns=None, commit=True)`, os dois `-> tuple[ModelType, bool]`.
- Caminho único `_insert_or_fetch`: `dialect_insert(...).on_conflict_do_nothing
  (...).returning(self.model)`; sem linha, `SELECT` pela chave com
  `_apply_filters` (o `TenantScopedRepository` herda o escopo sem override);
  se o `SELECT` também não acha, mais uma rodada, depois exceção de
  conflito. Insert passa por `_prepare_insert_rows`; o `add_or_return` chama
  `_prepare_insert` e lê só os atributos atribuídos na instância.
- Decisões: `values` e `defaults` com a mesma chave é `ValueError` (a issue
  sugeria `values | defaults`); instância já na sessão/persistida é
  `ValueError`; a inferência ignora índice único parcial e o que for igual à
  PK; signals não são emitidos (como no `bulk_upsert`); no
  `created=True` a instância devolvida é a do `RETURNING`, não a recebida.
- Testes: `tests/db/get_or_create/` (SQLite arquivo + PostgreSQL via docker
  ou `TEST_POSTGRES_URL`: criação, chave existente sem `UPDATE` e
  `updated_at` intacto, `defaults`, concorrência forçada e corrida de cinco
  sessões, `commit=False` em `transaction()`, tenant, inferência). Docs:
  seção em `docs/recipes/database/bulk.md` (+ `.en.md`).

## O núcleo de IA sai para o `tempest-agents` e o `tempest-common` (v1.3.1, #1099)

- Dois pacotes novos, públicos, sem FastAPI nem SQLAlchemy, que o SDK traz
  no base: `tempest-common` (`BaseSchema`, enums base, request id,
  `HTTPClient` com retry e guarda de SSRF, `ModelLifecycle`, decode de
  imagem, `text`) e `tempest-agents` (agentes, RAG, providers, os
  protocolos de store e a receita de Django com a ORM dele). Um projeto
  Django usa o `tempest-agents` direto.
- O SDK reexporta os **mesmos objetos** nos caminhos de sempre: os módulos
  de `genai`/`agents` com par no `tempest-agents` viram
  `from tempest_agents.<caminho> import X as X`; `genai.pipeline`,
  `genai.rag.vectorstore` e `agents.search_tools` reexportam o núcleo e
  guardam a borda (`make_ai_chat_router`, `PgVectorStore`,
  `municipality_search_tool`). Ficam só no SDK os routers, `genai.admin`,
  `genai.usage`, `genai.audio.profiles`, `genai.rag.pg_memory`,
  `agents.fact_stores` e `agents.storage`. Guards:
  `tests/test_common_reexport_guard.py` e
  `tests/test_agents_reexport_guard.py` (este também roda `mypy --strict`
  provando que `PgChatMemory`, `PgVectorStore`, `DbFactStore`,
  `RedisFactStore`, `DbAgentRunSink` e `VoiceProfileService` cumprem os
  protocolos do `tempest-agents`).
- Exceções: o núcleo constrói o erro por `tempest_agents.errors.make_error`,
  e o SDK registra `ValidationException`, `NotFoundException`,
  `ForbiddenException` e `FileTooLargeException` (chamado pelo `__init__` de
  `genai` e de `agents`; importa a classe só quando o núcleo levanta). Desde o
  #1234 o registro é o `tempest_fastapi_sdk/_extracted_errors.py`, por pacote
  extraído. Sem `register_exception_handlers` a
  rota segue em `422`/`413`: `tests/genai/test_agents_error_factories.py`.
- Extras `[genai*]` viram passthrough para o extra do `tempest-agents`
  (`[genai]` → `[local]`, `[genai-rag]` → `[rag]` + `pgvector`, os outros
  sem o prefixo), instalando os mesmos pacotes de antes mais o
  `tempest-agents`.
- Os testes do núcleo (81 arquivos de `tests/genai` e `tests/agents`) saíram
  daqui: o `tempest-agents` roda os mesmos. Ficaram os de borda (router,
  Pg, admin, usage, fact stores) e os arquivos em que parte dos testes fixa
  comportamento HTTP.

## E-mail, imagem, upload, KurrentDB, digest e storage por titular vêm do `tempest-common` (não lançado, #1243)

- Reexport de `tempest_common`: `utils/email.py` e `utils/_email_models.py`
  (`email`), `testing/fakes/email.py` (`testing`), `utils/images.py`
  (`images`), `utils/storage_backends.py`, `privacy/storage.py` e
  `artifacts/digest.py` (`storage`), `eventsourcing/kurrentdb.py`
  (`eventsourcing`).
- `_bundled_email_templates.py` registra os templates de `auth/templates` no
  `tempest-common` e é dono do `DEFAULT_AUTH_LOCALE`. O mailer e o fluxo de
  auth o importam, então o registro vale por qualquer um dos dois caminhos.
- `_extracted_errors.py` ganha `tempest_common.email`, `.images` e `.media`.
- `tempest_fastapi_sdk.storage` exporta também o protocolo
  `ObjectStorageClient`, `ObjectUploadStorage`, `copy_storage` e
  `StoredPathLayout`; `FakeObjectStorageClient` cumpre o protocolo.
- O lado do SDK de #1213, #1245 e #1247 está na seção abaixo.

## Storage: um cliente qualquer nos helpers e `tempest storage copy` / `migrate-dir` / `audit` (não lançado, #1213, #1245, #1247)

- `FileStoreUtils`, `UploadUtils` e `DownloadUtils` recebem `str | Path` ou
  qualquer `ObjectStorageClient`. `AsyncS3Client` segue no `S3UploadStorage`;
  os outros vão pelo `ObjectUploadStorage` (`utils/_upload_backend.py`).
  `FileStoreUtils.object_client` é o cliente passado; `client`, só o S3.
- `cli/_storage_store.py` lê `s3[:bucket]` / `local[:bucket]` contra as
  settings, e `cli/_storage_transfer.py` tem os três comandos. `copy` e
  `migrate-dir` são o `copy_storage`; `audit` é o `find_missing` sobre colunas
  do banco. Nenhuma credencial em `argv`.
- Não há cópia entre dois servidores S3 pelo CLI: as settings descrevem um só.
  Em código, `copy_storage` recebe dois `AsyncS3Client`.
- Testes: `tests/cli/test_storage_transfer.py`,
  `tests/utils/test_file_store_clients.py`,
  `tests/utils/test_storage_client_typing.py` e, com Docker,
  `tests/storage/test_transfer_live.py`. Receita:
  `docs/recipes/storage-migration.md`.

## Logging, redação, validadores BR, TOTP e moeda vêm do `tempest-common` (v1.3.2, #1104)

Quinze módulos do SDK viram reexport do `tempest-common` 0.2.0, nos mesmos
caminhos e com os mesmos objetos: `mypy`, `_lazy`, `core.redaction`,
`core.sentry`, `core.logging`, `utils.log`, `exceptions.value_errors`,
`utils.regex`, `utils.locations`, `utils._constant_time`, `utils._signature`,
`utils.opaque_token`, `utils.totp`, `utils.currency` e `wallet.money`. A trava
`_root_configured` do logging é estado compartilhado e mora só no common; o
`br_locations.json` sai da wheel do SDK. Os testes desses módulos moraram
para o `tempest-common`; ficam aqui os de framework, catálogo e reexport.
Guard: `tests/test_common_reexport_guard.py`.

## Exceções, i18n, mídia, campos e envelopes ligados ao `tempest-common` (v1.3.3, #1104)

As sete categorias de exceção do SDK (`ValidationException`,
`NotFoundException`, `ForbiddenException`, `UnauthorizedException`,
`ConflictException`, `FileTooLargeException`, `TooManyRequestsException`)
herdam também da categoria do `tempest-common` 0.3.0 e são registradas com
`register_error_class` no import de `tempest_fastapi_sdk.exceptions`: código
sem framework (e o `tempest-agents` 0.1.1, que usa o mesmo registro) levanta a
classe do SDK, que responde 4xx sem `register_exception_handlers`. Viraram
reexport `utils.media_types`, `utils.fields`, o sniff de `utils.upload`,
`schemas.response`/`errors`/`link_headers` e o núcleo de `exceptions.i18n`
(`default_message_catalog()` mescla o catálogo do common com a tabela do SDK).
Guards: `tests/test_common_error_registry_guard.py` e
`tests/test_common_reexport_guard.py`.

## Senha, JWT, signed URL, throttle, paginação, busca, authz, flags e eventsourcing vêm do `tempest-common` (v1.3.4, #1104)

`utils.password`/`jwt`/`signed_url`/`throttle`, `schemas.pagination`/`search`,
`authz.permissions`/`requires`, `flags.backends`/`service` e
`eventsourcing.events`/`store`/`aggregate` viram reexport do `tempest-common`
0.4.1, nos mesmos caminhos e com os mesmos objetos. As sete exceções
específicas (`PasswordTooLongException`, `InvalidTokenException`,
`ExpiredTokenException`, `InvalidSignedURLException`,
`ExpiredSignedURLException`, `OrderByNotAllowedException`,
`WrongExpectedVersionException`) herdam também da classe do common, aceitam a
forma de construção do `make_error` além da antiga e são registradas com
`register_error_class`; o `Retry-After` do 429 sai de `details` quando o
keyword não vem, e o `AttemptThrottle` mantém a chamada da 1.3.3 para
`exception=`. O `BaseModel` é registrado como tipo de usuário de forma lazy
(`authz/_user_type.py`), sem o `import tempest_fastapi_sdk.authz` puxar
SQLAlchemy (`tests/authz/test_user_type.py`). Guards:
`tests/test_common_reexport_guard.py` e
`tests/test_common_error_registry_guard.py`.

## O núcleo de `geo` vem do `tempest-geo` (v1.3.5, #1104)

O núcleo de geolocalização sem framework virou o pacote `tempest-geo` 0.1.0
(repositório `mauriciobenjamin700/tempest-geo`), e 23 módulos de
`tempest_fastapi_sdk.geo` reexportam os mesmos objetos, inclusive os caches e
as tabelas públicas (os caches privados moram só em `tempest_geo.*`); `location` reexporta a parte pura e mantém
`BRLocationMixin`/`br_location_distribution`; `db`, `live_router` e
`traffic_router` continuam no SDK. `live`/`traffic` recebem um
`EventPublisher` que o `SSEBroker` cumpre. O `tempest-geo` entrou na base
(o `testing` importava `geo` na 1.3.4) e o `[geo]` passou a apontá-lo. Os testes, as
fixtures, os dados (`geo/_br_*_data.py`) e os scripts de regeneração que as
entradas acima citam sob `tests/geo/`, `geo/` e `scripts/` passaram a morar,
com os mesmos nomes, no repositório do `tempest-geo` (`tests/geo/`,
`tempest_geo/`, `scripts/`). Guard: `tests/test_geo_reexport_guard.py`.

## `cache`, `storage`, `pdf`, `spreadsheet` e o ciclo de vida vêm do `tempest-common` (v1.3.6, #1104)

O `tempest-common` 0.5.0 trouxe, sem framework, `AsyncResourceLifecycle`
(o abre/fecha que o `LifespanDependencyMixin` agora herda, ficando no SDK só
o adaptador `Depends(..., scope="lifespan")`), `cache` (extra `[redis]`),
`storage` e `storage.tus` (`[s3]`, `[storage-encryption]`), `pdf`
(`[pdf]`, `[pdf-read]`, `[pdf-layout]`, com os templates embutidos) e
`spreadsheet` (`[spreadsheet]`). No SDK, 22 módulos reexportam os mesmos
objetos; `AsyncRedisManager`, `AsyncS3Client`, `LocalObjectStorageClient` e
`BucketRoutedS3Client` são subclasses finas que acrescentam só a superfície
FastAPI/Starlette; as rotas (`_download`, `_s3_serve`, `local_router`,
`tus/router`, `pdf/router`) ficam. As 16 exceções de storage, pdf e
planilha ganharam herança dupla com a classe do common e registro, com
os atributos de classe (status, `code`, mensagem, `message_key` e
`message_params`) iguais aos da 1.3.5. Os testes idênticos
saíram do SDK para o repositório do `tempest-common` com os mesmos caminhos
— entre eles `tests/pdf/test_qr.py` e
`tests/spreadsheet/test_writer.py::TestControlCharacters`, que as entradas
acima citam. Guards: `tests/test_common_050_reexport_guard.py` e
`tests/test_common_error_registry_guard.py`.

## Google Drive com OAuth de usuário (Gmail) e operações de pasta (v1.4.0, #1110)

O `[google-drive]` passou a gravar no Meu Drive de uma conta Gmail pessoal,
que a service account não alcança. `OAuthRefreshTokenProvider` (em
`integrations/storage/google_drive/auth.py`) troca o refresh token, cacheia o
access token sob lock e transforma `invalid_grant` em
`GoogleDriveAuthRevokedException` (502, `GOOGLE_DRIVE_AUTH_REVOKED`), sem
segredo em mensagem, `repr` ou log; `build_token_provider` e
`GoogleDriveUploadStorage.from_oauth`/`from_settings` montam o provider pelo
`GOOGLE_DRIVE_AUTH` (`service_account`, o padrão, ou `oauth`, com
`GOOGLE_DRIVE_OAUTH_CLIENT_ID`/`_CLIENT_SECRET`/`_REFRESH_TOKEN`). O
consentimento (`oauth.py`) monta a URL com escopo padrão `drive.file`,
`access_type=offline`, `prompt=consent` e PKCE, troca o `code` e, em
`make_google_drive_connect_router`, confere o `state` num cookie `HttpOnly` e
entrega os tokens a um callback do serviço — o SDK não persiste o refresh
token. O `GoogleDriveClient` ganhou `create_folder`, `find_folder`,
`ensure_folder_path` (idempotente: a segunda chamada não faz `POST`),
`list_children` (paginado, `[]` vazio) e `upload(parent_id=)`. Testes:
`tests/integrations/storage/google_drive/test_oauth.py` e `test_folders.py`.
Receita: `docs/recipes/google-drive-gmail-backup.md`; o roteiro contra o Google
real está escrito, não executado.

## Client do Google Drive pelas settings, flag de configurado e `find_folder_path` (v1.5.0, #1113)

`GoogleDriveClient.from_settings` monta o client sem pasta fixa, com o
`principal_email` da service account, e `GoogleDriveClient.aclose()` fecha o
`httpx.AsyncClient` que ele criou; `GoogleDriveUploadStorage.from_settings`
delega a ele. `GoogleDriveSettings.google_drive_configured` responde se as
credenciais do modo escolhido estão preenchidas. `find_folder_path` acha um
caminho de pastas sem criar nada. Sem `root_id`, os dois percorrem a partir
da mesma raiz (Shared Drive `drive_id`, senão o `root` do Meu Drive) e não
reaproveitam pasta aninhada de mesmo nome. Cache de pastas resolvidas fica com o
consumidor. Testes: `tests/settings/test_google_drive_settings.py` e
`tests/integrations/storage/google_drive/test_folders.py`. Receita:
`docs/recipes/google-drive.md`, seção "Um client, várias pastas".

## Contagem de queries por request: `QueryCounter` (#1117)

O `SlowQueryLogger` só vê a query que passa do limiar, então o N+1 (muitas
queries rápidas) não aparecia em lugar nenhum. `QueryCounter(engine).attach()`
(`db/query_counter.py`) liga listeners de `before`/`after_cursor_execute` na
engine (sync ou `AsyncEngine`) e soma contagem e tempo no escopo aberto por
`track_queries()`, guardado num `ContextVar` e mutado, nunca re-setado —
requests e tasks concorrentes ficam isolados, task filha conta para o pai e
escopo aninhado soma para cima. `current_query_stats() -> QueryStats(count,
total_ms)` lê de qualquer camada (zeros fora de escopo).
`AccessLogMiddleware(include_query_count=True)` abre o escopo por request e
põe `query_count`/`query_ms` na linha; o padrão `False` não muda a linha.
`warn_above=N` loga uma vez por escopo, na instrução `N + 1`, com o SQL.
Testes: `tests/db/test_query_counter.py` e
`tests/api/test_access_log_query_count.py`. Receita:
`docs/recipes/database/slow-queries.md`, seção "Contar queries por request
(N+1)".

## `MetricSink`, `timed` como context manager e `TaskMetrics(sink=)` (#1118)

Pacote `tempest_fastapi_sdk.metrics`: o protocolo `MetricSink` (`record` e
`set_gauge`, síncronos e sem I/O), `PrometheusSink` (histograma em segundos e
gauge por chave, `registry` obrigatório, `key_buckets`), `FanOutSink`
(repassa a vários, isolando falha), `RecordingSink` (para teste),
`MetricOutcomeEnum` (`ok`/`error`/`timeout`/`cancelled`) e
`outcome_for_exception`. `timed` devolve `TimedOperation`, que é também
context manager sync e async, e aceita `sink=`, `labels=` e `exemplar=`
(chave `"<layer>.<op>"`); `instrument_layer` repassa `sink`/`labels`.
`TaskMetrics(sink=, prometheus=)` grava cada run no sink com chave
`"<namespace>.<task>"`. `TaskMetrics()` e `QueueMetrics()` sem `registry`
continuam no registry global do `prometheus-client` (mudar quebraria quem
raspa esse registry); `QueueMetrics` ganhou `sink=` na #1123. Testes:
`tests/metrics/`, `tests/core/test_timing_context.py` e
`tests/tasks/test_observability.py`. Receita: `docs/recipes/metric-sinks.md`.

## `init_sentry` para a API e os workers (#1120)

`SentrySettings` (`settings/sentry.py`) e `init_sentry` (`core/sentry_init.py`,
extra `[sentry]`, `sentry-sdk>=2.56.0`): um `sentry_sdk.init` igual em todo
processo, lido das settings. DSN vazio é no-op sem importar o `sentry-sdk`;
`before_send` redator por default (`policy=` troca a política); `component`
(`SentryComponentEnum`, `api`/`worker`) escolhe as integrações e vira a tag
`component`; chamada com cliente já ativo devolve `False`. A falha do worker
chega pelo log `ERROR` (o `sentry-sdk` não tem integração de TaskIQ nem de
FastStream), com uma integração de logging que se comporta igual no 2.x e no
3.x; o worker não leva a integração asyncio. Taxa de profiling mapeada para a
opção que o `sentry-sdk` instalado aceita. Testes:
`tests/core/test_sentry_init.py` e `tests/settings/test_sentry_settings.py`.
Receita: `docs/recipes/sentry.md`.

## `LoopLagMonitor` (#1121)

`tempest_fastapi_sdk.core.loop_lag` (reexportado em `tempest_fastapi_sdk.core`):
`LoopLagMonitor` mede o atraso do event loop com uma task periódica de
`asyncio.sleep` e envia `lag_ms` para um `MetricSink` opcional na thread do
loop. Com `block_threshold_ms` definido, uma thread watchdog daemon captura o
stack da thread do loop via `sys._current_frames()` enquanto ela está
bloqueada, loga um único `WARNING` truncado por ciclo e anexa o topo do frame
em `exemplar={"frame": ...}`, evitando `loop.set_debug(True)`. `start()` e
`await stop()` são idempotentes e a classe suporta `async with`. Testes:
`tests/core/test_loop_lag.py`. Receita: `docs/recipes/loop-lag.md`.


## `DependencyMetrics`: métricas por dependência externa (#1124)

`DependencyMetrics(sink)` em `tempest_fastapi_sdk.metrics` mede o que o
serviço espera fora dele, sob a chave `"dep.<nome>"` (nome lógico, nunca a
URL). `transport(nome, inner=None)` / `sync_transport(...)` envolvem o
transport do `httpx` (servem ao `httpx.AsyncClient` e ao `HTTPClient`, que já
tinha `transport=`) com rótulos `host`, `method` e `status_class`, e contam
timeout e erro de conexão sem resposta; `track(nome, op=...)` é o `timed`
com `layer="dep"` para clientes que não são `httpx` (`asyncio.to_thread`,
`smtplib`). A duração entra também na camada `"dep"` de `layer_timings_ctx`.
Fica de fora: o vocabulário `http_error`/`connect_error` que a issue
sugeria (o `outcome` segue o `MetricOutcomeEnum`; o `status_class` separa o
`5xx`). Testes: `tests/metrics/test_dependency.py`. Receita:
`docs/recipes/metric-sinks.md`, seção "Dependências externas".


## Métricas do pool do SQLAlchemy: `PoolMetrics` (#1122)

A espera por conexão livre aparecia só como "rota lenta". `PoolMetrics(engine,
sink=...)` (`db/pool_metrics.py`) escreve num `MetricSink` os gauges
`pool.size`/`pool.in_use`/`pool.idle`/`pool.overflow` (só `QueuePool`), a
duração `pool.wait` de cada aquisição (wrapper em `connect` na instância do
pool, reinstalado no `engine_disposed`), `pool.timeouts` para cada
`sqlalchemy.exc.TimeoutError` do pool e `pool.hold` (`checkout` → `checkin`,
com `warn_hold_above_ms`). Ciclo: `attach()`/`detach()` idempotentes,
`start()`/`stop()` do loop de amostra, ou `async with`. `track_pool_wait()` +
`current_pool_wait_ms()` dão a espera por request ou task, no padrão do
`track_queries()`. Com `NullPool`/`StaticPool` não há gauge. Testes:
`tests/db/test_pool_metrics.py`. Receita:
`docs/recipes/database/pool-metrics.md`.


## Espera na fila, atraso do scheduler e backlog (#1123)

`TaskMetrics(measure_wait=True)` carimba `tempest_enqueued_at` no
`pre_send` do middleware (todo envio: `enqueue`, `enqueue_by_name`, `.kiq`
cru, retry, scheduler) e registra `tasks_wait_seconds{task}` /
`tasks.wait_ms` no `pre_execute` do worker.
`TaskMetrics(measure_schedule_delay=True)` lê `tempest_scheduled_for`, que o
`StampingTaskiqScheduler` (`tasks/_schedule_stamp.py`, por trás de todo
`AsyncTaskScheduler` e do `tq.scheduler`) grava no `on_ready` — início do
minuto para cron, o datetime para `time`, disparo anterior + intervalo para
`interval` —, e registra `tasks_schedule_delay_seconds{task}` /
`tasks.schedule_delay_ms` no `post_send`, pulando retry. Relógio de parede
nos dois lados (`clock=` injetável), skew entra no número, negativo vira 0.
`QueueBacklogProbe(tq, *, sink, interval_s=15)` (`tasks/backlog.py`)
publica `queue.backlog`, `queue.pending` e `queue.oldest_age_s` como gauges:
Redis Streams via `XINFO GROUPS` (`lag`, `pending`), `XPENDING` e `XRANGE`
(não `XLEN`, que guarda o que já teve ack); RabbitMQ só `backlog`, pelo
`message_count` de um declare passivo; em memória recusa no construtor.
`MessageBroker.publish` grava `x-published-at` (`PUBLISHED_AT_HEADER`) e
`QueueMetrics(measure_lag=True)` registra `queue_message_lag_seconds{channel}`
/ `queue.lag_ms`; `QueueMetrics` ganhou `sink=` (execução em
`queue.<channel>`) e `prometheus=False`. Testes:
`tests/tasks/test_wait_metrics.py`, `tests/tasks/test_backlog.py` e
`tests/queue/test_lag_metrics.py`. Receitas:
`docs/recipes/queue-tasks/tasks-reliability.md` (seção "Espera na fila,
atraso do scheduler e backlog") e `events-reliability.md` ("Tempo entre o
publish e o consumo").


## Latência por rota no Redis: `RedisLatencyStore` e `LatencyMiddleware` (#1115)

`RedisLatencyStore` (em `tempest_fastapi_sdk.metrics`) implementa
`MetricSink`: `record`/`set_gauge` acumulam em memória, e `flush` (manual ou
pelo loop de `start()`/`stop()`) soma no Redis com um script Lua atômico por
`(chave, labels, janela)` — `HINCRBY` de count/errors/faixas, `HINCRBYFLOAT`
de `sum_ms`, min/max com compare-and-set e o exemplar do máximo, TTL. Faixas
por chave ou família (`buckets_ms`), buffer limitado (`max_buffered_series`),
flush falho logado e reenfileirado. Leitura: `summarize` (count, errors, min,
p50/p95/p99 interpolados do histograma, max e exemplar do max), `series` por
passo, `windows`, `gauge`; para consolidar (#1119): `closed_windows` e
`delete_windows` (remove exatamente o lido; flush atrasado vira sobra). Pura:
`LatencyWindow`, `LatencySummary`, `LatencyPoint`, `summarize_windows`,
`estimate_percentile`. `LatencyMiddleware` (ASGI puro, em `api`) grava
`http.request` com `method` e `route` (template; `<unmatched>` sem rota),
`5xx` como erro, exemplar com status, `at`, `path`, `request_id` e
`attributes=`, e aceita qualquer `MetricSink`. Testes:
`tests/metrics/test_latency.py`, `tests/metrics/test_redis_latency.py` (dois
subprocessos num `fakeredis.TcpFakeServer`) e
`tests/api/test_latency_middleware.py`. Receita:
`docs/recipes/latency-store.md`.

## Histórico de latência no banco: `LatencyRollup` e `LatencySummaryMixin` (#1119)

`LatencySummaryMixin` (em `tempest_fastapi_sdk.metrics`) dá ao model do
consumidor as colunas de um resumo (`key`, `labels` JSON, `labels_hash`,
`window_start`, `window_seconds`, `count`, `errors`, `sum_ms`, `min_ms`,
`max_ms`, `max_exemplar` JSON, `buckets` JSON) mais o diário de confirmação
(`pending_windows`, `ack_pending`), com unique em
`(key, labels_hash, window_start)` — `labels_hash` é o SHA-256 do JSON
canônico (`canonical_labels_hash`), porque o `json` do PostgreSQL não tem
igualdade — e índices em `(key, window_start)` e `window_start`.
`LatencyRollup(store=, model=, db=, granularity=, retention_days=,
sample_model=, sample_retention_days=, sample_column=, batch_size=)`:
`flush()` lê `closed_windows` em lotes, agrega na granularidade (múltiplo do
`window_seconds`) por select + update portável, grava as janelas lidas no
diário no mesmo commit, só então chama `delete_windows` e limpa o diário; todo
`flush` começa refazendo o delete das linhas marcadas, então queda entre o
commit e o delete não conta duas vezes. `purge()` apaga resumos por
`window_start` e amostras por `sample_column`. `summarize`/`series`/`windows`
leem da tabela convertendo cada linha em `LatencyWindow` e passando por
`summarize_windows`. `purge_older_than(db, model, column, *, days,
batch_size, now)` (em `tempest_fastapi_sdk.db`) é a retenção genérica, por
chave primária em lotes. Testes: `tests/metrics/test_rollup.py` (SQLite +
`fakeredis`), `tests/db/test_retention.py`. Receita:
`docs/recipes/latency-rollup.md`.

## Latência: rollup sem esvaziar o store, listagem e gauges com horário (#1137, #1143, #1144, #1166, #1169)

`LatencyRollup(keep_windows=True)` marca as janelas consolidadas no Redis em
vez de apagá-las (`RedisLatencyStore.unrolled_windows` + `mark_rolled`,
campos `rolled:*`, marca idempotente por `rolled_count`), então o mesmo store
serve a página recente e o histórico; `closed_windows` desconta o marcado.
`RedisLatencyStore.keys(prefix)` e `LatencyRollup.keys(prefix, start, end)`
listam as chaves; `RedisLatencyStore.gauges(key)` devolve `GaugeReading` com
`updated_at`, `gauge_keys(prefix)` lista os gauges, `gauge_stale_after_s`
expira série parada a cada flush e `purge_stale_gauges` varre o resto.
`LatencyRollup`/`purge_older_than` aceitam o `async_sessionmaker` do serviço,
e `AsyncDatabaseManager.from_engine`/`from_session_maker` adotam engine
existente sem criar nem fechar pool. `purge_older_than` liga corte sem fuso
em coluna `DateTime()` sem fuso. `LatencyRollup.windows` lê só as colunas em
lotes de 500 com `session.stream` e `summarize`/`series` fundem em thread
acima de 2000 janelas. Testes: `tests/metrics/test_rollup_keep.py`,
`tests/metrics/test_redis_latency_listing.py`, `tests/db/test_retention.py`,
`tests/db/test_connection.py`. Receitas: `docs/recipes/latency-rollup.md`,
`docs/recipes/latency-store.md`.

## Request lento com callback: `SlowRequestMiddleware` (#1116)

Nenhum middleware HTTP guardava o request individual que passou de um limite
— o Prometheus agrega, o access log escreve linha, o `@timed` loga por função.
`SlowRequestMiddleware(app, *, threshold_ms, on_slow, attributes=None,
exempt_paths=(), exempt_prefixes=(), request_id_header="X-Request-ID")`
(`api/middlewares/slow_request.py`, ASGI puro) chama `on_slow` (sync no
thread pool, async aguardado) com um `SlowRequestSample` para todo request
com duração `>= threshold_ms`: `method`, `route` (template; `"<unmatched>"` =
`UNMATCHED_ROUTE_LABEL` da #1115 para 404), `path`, `status`, `duration_ms` (até o último
chunk de um stream), `threshold_ms`, `started_at` (UTC), `layers` (do
`@timed`, chave `<camada>_ms`, reaproveitando o acumulador de um
`AccessLogMiddleware` externo), `query_count`/`query_ms` (`None` sem
`QueryCounter` anexado; escopo `track_queries()` por request), `request_id`,
`error` e `attributes` (extrator síncrono avaliado no fim do request, lendo
`request.state`). O callback roda depois da última mensagem de corpo; com
exceção propagando, vai para task em background. Falha no callback ou no
extrator é logada em `tempest.slow_request` e nunca vira 500.
`pool_wait_ms` vem do escopo `track_pool_wait()` (#1122), `None` sem
`PoolMetrics` anexado. Testes: `tests/api/test_slow_request.py`.
Receita: `docs/recipes/http/slow-requests.md`.

## Endurecimento de mídia e modelos (auditoria de segurança run-2)

`FaceModelPack` ganha `detector_sha256`/`recognizer_sha256` (padrão `None`),
`LIGHT_PACK`/`LARGE_PACK` fixam os digests, e `ensure_models` confere cada
modelo ao extrair (antes de gravar no cache) e a cada chamada sobre o cache,
com `OSError` no desvio. `ShareCardRenderer._clip` acha o corte por busca
binária (`O(log n)` medições em vez de uma por caractere). A página do
Mermaid aborta toda requisição que não seja `MERMAID_JS_URL` ou `data:`.
`make_vision_router(max_concurrent=DEFAULT_MAX_CONCURRENT_IMAGE_DECODES,
dependencies=None)` limita decodificações simultâneas (2; `None` sem limite)
e aceita dependências de router. Testes: `tests/faces/test_model_digest.py`,
`tests/share/test_card.py` (`TestClipCost`),
`tests/slides/test_mermaid_egress.py`, `tests/vision/test_router.py`.

## Credencial com vida curta: login de sessão, conta apagada e socket aberto

Três brechas de ciclo de vida da auth fechadas juntas. `make_session_router`
ganhou `login_throttle=`, `login_ip_throttle=` e `is_mfa_enrolled=`: o
`POST /login` gasta o mesmo orçamento por e-mail dos routers de auth
(`throttled_password_check` em `auth/_login_flow.py`, que o `throttled_login`
também usa), recusa com `403 MFA_REQUIRED` a conta com TOTP confirmado e grava
`amr=["pwd"]` pelo novo `SessionAuth.login(..., amr=...)`. Todo leitor de
principal do SDK passa por `account_is_live` (`db/_account_state.py`), que
recusa `is_active = False` **e** `SoftDeleteMixin.deleted_at` preenchido.
`make_websocket_router` e `make_game_room_router` fecham com `4401` no `exp`
do JWT (`close_on_token_expiry=True`, `websockets/_token_lifetime.py`);
`WebSocketHub.disconnect_user` e `SSEBroker.close_channel` /
`SSEBroker.disconnect_user` são os revokers do `add_session_revoker`, e o
`UserAuthService.sse_router` registra o do broker sozinho. Testes:
`tests/sessions/test_router_login_policy.py`,
`tests/auth/test_soft_deleted_account.py`,
`tests/websockets/test_token_lifetime.py`, `tests/rooms/test_token_expiry.py`
e `tests/sse/test_broker_revocation.py`.

## Endurecimento de integrações: MCP, agentes, alertas, OpenPix, Apify e RevenueCat (auditoria run-2)

- `add_fastapi_routes`: cada chamada em processo confere a rota em que a
  aplicação vai cair e responde `404` fora da seleção — `/` num argumento de
  caminho não alcança rota não publicada.
- `MCPToolset.tools(reserved=...)` recusa nome remoto já tomado por
  ferramenta local (o `Agent` despacha pelo nome, último vence).
- Download de artefato do `make_agent_router` com
  `DEFAULT_STATIC_SECURITY_HEADERS` e `attachment` fora de
  `INLINE_SAFE_MEDIA_TYPES`.
- `OpenPixPixProvider.refund_pix_charge` manda o `POST` uma vez, por cópia do
  transporte com `max_attempts=1`.
- `extract_instagram_username` linear no tamanho do texto.
- `AlertNotifier(max_tracked_keys=...)` com `DEFAULT_ALERT_MAX_TRACKED_KEYS`:
  store em memória com teto e expiração por heap.
- `RevenueCatEvent`/`SubscriptionSnapshot` com `transferred_from` e
  `transferred_to`; o `apply_event` da receita filtra ambiente, trata
  `TRANSFER`, ignora `NO_CHANGE`/`UNKNOWN` e ordena por `last_event_at`
  (`tests/integrations/subscriptions/revenuecat/test_recipe.py`).

## Credencial de URL fora de todo diagnóstico (`redact_request_url`, callback OAuth preso ao navegador)

- `core/url_redaction.py`: `redact_request_url(value, *, replacement=REDACTED)`
  = `redact_capability_url` (token de `/activate|password-reset|email-change|email-verify/{token}`,
  `signature=`, `*token=`) mais os valores de `credential_query_keys()`:
  `CREDENTIAL_QUERY_KEYS` (`code`, `state`, `ticket`, `token`) e os nomes que
  `register_credential_query_keys` recebeu (#1244). Registram o próprio nome:
  `make_sse_router` (`ticket_param`), `make_bearer_token_dependency`
  (`query_param`), `make_websocket_router` e `make_hostbridge_router`
  (`password`). `CREDENTIAL_QUERY_PATTERN` serve também como `extra_patterns`
  de um `RedactionPolicy`. `OAUTH_CALLBACK_QUERY_KEYS`/`_PATTERN` são apelidos
  depreciados na 1.10.0, removidos na 2.0.0. Guard:
  `tests/test_query_credential_guard.py`.
- Passam por ela: `AccessLogMiddleware`, os handlers do
  `register_exception_handlers` (e as linhas de falha do `on_server_error` e do
  `envelope_builder`), o exemplar do `LatencyMiddleware`,
  `SlowRequestSample.path` e os atributos de URL do span de request do
  `setup_tracing`. `LatencyMiddleware`, `SlowRequestMiddleware` e
  `setup_tracing` têm `redact_capability_urls=True` (keyword-only) para
  desligar.
- `init_sentry` instala o callback redator também em `before_send_span`
  (3.x) / `before_send_transaction` (2.x) e o padrão dele lê
  `credential_query_pattern()` a cada evento, então cobre nome registrado
  depois do `init`.
- O cookie de state do OAuth guarda um nonce; o `state` da URL é o SHA-256
  dele, então a URL do callback num log não remonta o cookie.
- Testes: `tests/core/test_url_redaction.py`,
  `tests/api/test_capability_url_diagnostics.py`,
  `tests/api/test_tracing_capability_urls.py`,
  `tests/core/test_sentry_span_redaction.py` e
  `tests/auth/test_oauth_state_binding.py`. Docs:
  `docs/recipes/logging.md` (+ `.en.md`, seção do segredo na URL) e
  `docs/recipes/oauth.md` (+ `.en.md`).

## Auth: credencial só muda com a conta provada (auditoria de segurança, run-2)

Quatro rotas de credencial aceitavam menos prova do que a mudança pedia.
`POST /auth/mfa/enroll` confere `current_password` (`MFAEnrollSchema`,
`UserAuthService.reauthenticate`) antes de preparar o segredo, com opt-out
`AUTH_MFA_ENROLL_REQUIRES_PASSWORD=False`. As rotas do `make_auth_router`
que adicionam, trocam ou removem um jeito de entrar (`/mfa/enroll`,
`/mfa/confirm`, `/mfa/disable`, `/webauthn/register/*`,
`/webauthn/credentials/delete`, `/password-change`, `/email-change/request`,
`/oauth/accounts/unlink`) recusam token com `act` com `403`
`IMPERSONATED_SESSION` (`ImpersonatedSessionForbiddenException`; dependência
montada por `make_impersonation_guard` em `auth/_router_context.py`). Reset,
troca de senha (com e sem MFA), `admin_set_password`, `mfa_reset` e
`confirm_email_change` gastam os links pendentes de reset e troca de e-mail
de todos os fluxos (`_spend_recovery_links`, setting
`AUTH_CREDENTIAL_CHANGE_SPENDS_LINKS`). O estado da cerimônia WebAuthn guarda
propósito e, no cadastro, a conta do `begin`; `register_complete` com outra
conta responde `401`. Testes: `tests/auth/test_mfa_enroll_step_up.py`,
`tests/auth/test_impersonated_session_refused.py`,
`tests/auth/test_credential_change_spends_links.py`,
`tests/auth/test_webauthn_step_up.py`. Receitas: `docs/recipes/mfa.md`,
`docs/recipes/webauthn.md`, `docs/recipes/auth-flow/recovery.md`.

## Isolamento em `transaction()`, bucket público e grounding/calibração (#1135, #1154, #1155)

`transaction(session, isolation_level=...)` e `repo.transaction(isolation_level=...)`
(receita `docs/recipes/transactions.md`; no SQLite o nível não é enviado).
`STORAGE_PUBLIC_BUCKETS` / `public_buckets=` nos clientes de storage: download de
bucket público com CORP `cross-origin` (receita `docs/recipes/local-storage.md`).
`genai.grounding` e `genai.calibration` re-exportam o `tempest-agents`
(`docs/recipes/genai/vision.md` e `operations.md`). Fora do escopo:
`public_object_url` (URL sem assinatura no backend local exigiria rota pública
nova).

## Páginas prontas de observabilidade no admin (#1168, #1165)

`admin/observability.py` (`LatencyWindowSource`, `hour_steps`, `day_steps`,
`series_from_windows`, `ranking_from_windows`) e
`admin/observability_areas.py` (`api_performance_area`, `runtime_area`,
`api_history_area`, `resource_history_area`) ligam `RedisLatencyStore` /
`LatencyRollup` às `MetricsArea`: título `en`/`pt-BR` pelo `locale` do site
(`MetricsArea.bind`), dias e horas no `display_timezone`, "Sem dados" sem
medição. `LatencySummary.count_above` conta acima de uma borda de faixa. O
slug de `MetricsArea` remove acento e aceita `slug=`. Fora do escopo: gauges
(o ranking de tasks entrou no #1184, seção abaixo). Testes:
`tests/admin/test_observability.py` e `tests/admin/test_metrics_area.py`.
Receita: `docs/recipes/admin/observability.md`.

## Performance da API: relatório, lifespan, borda e rota completa (#1145, #1156, #1157, #1158, #1164, #1172)

O template de rota que o SDK grava passa a ter os prefixos do
`include_router` (`tempest_fastapi_sdk.api.route_template`, lido pelo
`LatencyMiddleware`, `SlowRequestMiddleware`, `PrometheusMiddleware`,
`route_of` e `make_rate_limit_dependency`; o `effective_route` serve o gate de
flag e as tags do `ssr/errors.py`). Peças novas da coleta de performance:
`make_latency_router` (o `RedisLatencyStore` em JSON, rotas por p95,
dependências, pool e loop lag, atrás de `dependencies=`),
`PerformanceMetrics` (start/stop de `QueryCounter`, `PoolMetrics`,
`RedisLatencyStore` e `LoopLagMonitor` no lifespan, com `enabled=False`),
`EdgeQueueMiddleware`/`edge_queue_ms` (espera do `X-Request-Start`),
`principal_attributes` (extrator `attributes` com o id do principal) e
`DependencyMetrics(per_name_layer=True)` (`dep.<nome>_ms` na amostra lenta).
Testes: `tests/api/test_routing.py`, `tests/api/test_latency_router.py`,
`tests/api/test_edge_queue.py`, `tests/api/test_principal_attributes.py`,
`tests/metrics/test_performance.py` e
`tests/metrics/test_dependency_per_name_layer.py`. Receitas:
`docs/recipes/latency-store.md`, `docs/recipes/http/slow-requests.md` e
`docs/recipes/metric-sinks.md`.

## Sondas de recurso no `MetricSink` (#1167, #1140, #1139)

`tempest_fastapi_sdk.metrics` tem `HostResourceProbe` (CPU, memória e disco
da máquina), `ProcessResourceProbe` (CPU e RSS de um PID, rótulo `pid`) e
`RedisInfoProbe` (campos do `INFO`, enum `RedisInfoFieldEnum`), no molde da
`QueueBacklogProbe`, todas com `history=True` opcional que também chama
`sink.record()` para o `LatencyRollup` guardar média e máximo.
`MetricsUtils.process()` devolve `ProcessMetrics`. `psutil` continua vindo do
extra `[metrics]`; nenhuma dependência nova. A `QueueBacklogProbe` tem o
mesmo `history=True`; o histórico curto do backlog vem pelo store (#1183). Testes: `tests/metrics/test_probes.py`. Receita:
`docs/recipes/metrics.md` (#3).

## Histórico curto de gauge no `RedisLatencyStore` (#1183)

`RedisLatencyStore(gauge_history_s=, gauge_history_max_samples=720)` grava, a
cada `flush` de gauge e no mesmo script Lua, a amostra `(set_at, valor)` num
sorted set por série (`<prefix>:gauge_hist:<key>:<labels>`), aparado por
idade e por quantidade, com o TTL do store. `gauge_history(key, labels=,
since=)` devolve `GaugeSample` (`at`, `value`), da mais antiga para a mais
nova. É o histórico do `QueueBacklogProbe` (a fila crescendo na última meia
hora) sem mudar a sonda; no máximo uma amostra por série por `flush`. Testes:
`tests/metrics/test_redis_latency_gauge_history.py`. Receitas:
`docs/recipes/latency-store.md` e
`docs/recipes/queue-tasks/tasks-reliability.md`.

## Alertas sem dado pessoal, canal do Redis e Sentry Logs (#1170, #1141, #1138)

`BrazilianRedactionPolicy` (`core/br_redaction.py`) esconde CPF, CNPJ e
telefone por cima da `RedactionPolicy` e é o padrão dos alertas;
`include_message=False` tira a mensagem da exceção do alerta. `QueueMetrics`,
o dead-letter e o tracing leem o canal do Redis em `raw_message["channel"]`.
No RabbitMQ o canal é a fila que o subscriber declarou, nunca a routing key
(#1182, `tests/queue/test_rabbit_channel.py`).
`init_sentry(structured_logs=True)` envia o `sentry_sdk.logger` sem a stdlib,
e `before_send_log` redige esses registros. Testes:
`tests/core/test_br_redaction.py`, `tests/alerts/test_personal_data.py`,
`tests/queue/test_redis_channel.py`, `tests/core/test_sentry_init.py`.

## Ranking de tasks no admin e dependências descobertas no relatório de latência (#1184)

`admin/observability_tasks.py` (`task_performance_area`,
`TASK_WAIT_KEY_NAME`, `TASK_SCHEDULE_DELAY_KEY_NAME`) monta a página
`/admin/metrics/task-performance` sobre as chaves do `TaskMetrics`
(`tasks.<task>` e `tasks.wait_ms`), achando as tasks por `keys("tasks.")` do
`RedisLatencyStore` ou do `LatencyRollup` (protocolo
`KeyedLatencyWindowSource` em `admin/observability.py`): execuções, taxa de
erro, execuções por hora e rankings das mais lentas, mais executadas, com mais
falhas e com maior espera na fila. `make_latency_router` sem
`dependency_names` lista cada `dep.<nome>` do store por `keys("dep.")`; a lista
explícita continua dando o mesmo relatório. O catálogo de títulos das páginas
de observabilidade mora em `admin/_observability_texts.py`. Fora do escopo:
histórico de tasks por dia. Testes: `tests/admin/test_observability_tasks.py`,
`tests/api/test_latency_router.py` (`TestDiscoveredDependencies`). Receitas:
`docs/recipes/admin/observability.md`, `docs/recipes/latency-store.md`.

## Repository: conflito de FK no delete e contagem por status (#1248, #1251)

`delete_conflict_exception=` / `delete_conflict_message=` no `BaseRepository` e
no `TenantScopedRepository` convertem a recusa da chave estrangeira em
`delete`, `delete_many`, `delete_batch` e `delete_audited` na exceção do
projeto (`db/_delete_conflict.py`). Vira conflito a FK recusada num `DELETE`
(`23503`, e `23001` do PostgreSQL 18) ou no `COMMIT`, e o `NOT NULL` do
`UPDATE filho SET pai_id = NULL` que o ORM emite em `delete_audited` com uma
`relationship()` sem `passive_deletes`; `CHECK` e a FK de um `INSERT`/`UPDATE`
pendente seguem como `IntegrityError`. Sem configuração nada muda. `count_by(coluna, Enum,
filters=, where=, unknown="raise")` devolve todo membro do enum, com zero para
o ausente, numa query. Fora do escopo: as outras `*_conflict_exception` no
`TenantScopedRepository`. Testes: `tests/db/test_repository_delete_conflict.py`,
`tests/db/test_repository_delete_conflict_cause.py`,
`tests/db/test_repository_postgres_live.py` (16 e 18, marker `docker`),
`tests/db/test_repository_count_by.py`. Receita:
`docs/recipes/database/repository.md`.

## Seed aditivo e retenção de backup (#1200, #1225)

`seed_missing` (`db/seed.py`) insere só as linhas cuja chave falta, lendo as
chaves numa query, sem tocar na linha existente e sem commitar; compara a
chave do `model(**row)` como o tipo da coluna a grava; devolve `SeedReport`,
que o `tempest db seed` imprime. `DatabaseBackup.backup_dir` gera
`backups/<db>.<label>_<data>.tar.gz` (label default: a pasta) sem sobrescrever,
e `DatabaseBackup.prune` apaga os backups do próprio banco pela data do nome,
mantendo o mais recente não vazio de cada tipo. Dump novo é escrito em
`.partial` e renomeado no fim. Fora do escopo: comando de CLI para os dois. Testes:
`tests/db/test_seed.py`, `tests/cli/test_db_seed.py`,
`tests/db/test_backup_retention.py`. Receitas: `docs/recipes/cli/run.md`,
`docs/recipes/deploy-safety.md`.

## Grafo de migrations sem banco (#1196)

`cli/_layer_lint_migrations.py`: `MIG001` (mais de um head), `MIG002` (revisão
que o `upgrade` não alcança) e `MIG003` (`create_all`/`drop_all` numa
migração), erros do `lint-layers` declaráveis em
`tests/architecture_exceptions.py`, e `testing.assert_migration_graph`. Lê os
arquivos com `ast` e as pastas pela configuração do Alembic (`alembic.ini`,
`[tool.alembic]`, `version_locations`, `recursive_version_locations`), com
`depends_on` por id ou `branch_labels`; `MetaData()` da própria revisão passa no
`MIG003`. Ponto cego: `create_all` alcançado por uma função importada. Testes:
`tests/cli/test_layer_lint_migrations.py`. Receita:
`docs/recipes/database/migrations.md`.

## Lint: exemplo de lista, camada contornada e resposta de erro (#1197, #1209, #1220)

`testing/schemas.py`: exemplo solto em campo de lista é achado do
`assert_schema_metadata`/`tempest lint-schemas` (com a forma certa em
`expected_examples`), e `schema_example_findings` (`SCH001`, aviso) valida cada
exemplo contra o tipo e os limites do campo, como JSON e com o `model_config`
do schema. `cli/_layer_lint_usage.py`: `LAY004`, `REPO003`, `REPO004`;
`_layer_lint_repositories.py`: a classe por trás de cada `repository`, e se o
`get` dela levanta; `_layer_lint_tests.py`: `TST005`; `_layer_lint_security.py`:
`SEC001` a `SEC003` — todas aviso, todas com exceção declarada. `testing/api_docs.py`: `assert_documented_routes` e
`assert_endpoint_docs`. Fora do escopo: a `SEC002`/`SEC003` só segue exceção
cuja classe está no projeto ou no SDK (a de outro pacote da empresa passa) e
acusa a exceção do domínio cujo texto foi escrito para o cliente; a `REPO004`
não vê página cortada em memória (`total=len(rows)`). Testes:
`tests/testing/test_schema_examples.py`,
`tests/testing/test_schema_examples_validators.py`,
`tests/testing/test_api_docs.py`, `tests/cli/test_layer_lint_usage.py`,
`tests/cli/test_layer_lint_security.py`,
`tests/cli/test_layer_lint_security_reach.py`.
Receitas: `docs/recipes/cli/lint-schemas.md`, `docs/recipes/cli/lint-layers.md`,
`docs/recipes/testing/app.md`.

## Valor recusado pela validação fora do log de 5xx (#1207 parte do SDK, #1222)

`redact_rejected_values` (`api/redaction.py`) é o `redact_exception` padrão dos
handlers de 5xx, dos alertas e do `DbDeadLetterSink`: compõe o resumo do banco
(`describe_database_error`) com o da validação (`loc`, `msg` e `type` de cada
item, sem `input` nem `ctx`) numa só passada, em `__cause__`,
`__context__`, `ExceptionGroup` e na exceção de cima que copiou o texto. O `msg`
que repete um valor da entrada sai; o que mostra só um pedaço dele fica. A regra
é do `tempest-common` (`safe_exc_info`); o SDK registra nele o `DBAPIError`
(`db/integrity.py`) e os erros de validação do FastAPI (`api/redaction.py`). `ValidationError` gerado no
servidor responde 500 com o envelope padrão. A parte de quem loga num `except`
(`describe_exception`, `safe_exc_info`, `LogUtils` aceitando exceção em
`exc_info`) é do `tempest-common`. Testes:
`tests/api/test_validation_redaction.py`. Receita: `docs/recipes/logging.md`.

## Clientes de `integrations` sem framework no import (#1233)

Importar um cliente, um adapter ou o contrato de `integrations` não carrega
FastAPI, Starlette, SQLAlchemy nem Alembic. Os `__init__` que alcançam webhook,
router ou tabela são lazy (PEP 562), e o cliente importa a exceção do SDK na
hora do `raise` (#1254, de @Alberto7131). O evento verificado do webhook mora em
`payment/{openpix,mercado_pago}/_webhook_event.py` e a dependency de entrega do
Mercado Pago em `payment/adapters/_mercado_pago_delivery.py`. Onze módulos
continuam precisando do framework (dependency, router, tabela), listados em
`EDGE_MODULES`. É o primeiro passo da extração para o `tempest-integrations`
(#1237). Teste: `tests/test_integrations_framework_free_guard.py`.

## Registro das exceções do SDK por pacote extraído (#1234)

`tempest_fastapi_sdk/_extracted_errors.py` generaliza o antigo
`_agents_errors.py`: `EXTRACTED_ERRORS` diz, por pacote extraído
(`tempest_agents` e subpacotes do `tempest_common`), qual classe do SDK
substitui cada erro sem framework, e `register_extracted_errors("<pacote>")` registra no
`tempest_common.errors` sem importar FastAPI: a classe só é importada quando o
`make_error` a constrói. `exceptions/_common_errors.py` lê a mesma tabela. O
passo a passo de cada extração está no `CLAUDE.md` da raiz. Ficou de fora:
`storage` e `authz` ainda carregam FastAPI pelo próprio `__init__`, e `pdf` e
`spreadsheet`, pela classe do SDK que reexportam. Teste:
`tests/test_extracted_errors_guard.py`.

## Middlewares por rota e texto de router do SDK (#1221, #1232, #1223, #1224)

- `BodySizeLimitMiddleware(overrides=, error_message=, error_code=)` (#1221):
  teto por prefixo de path, o mais longo vence; `exclude_paths` vence o
  `overrides`. Testes: `tests/api/test_body_size.py`.
- `RateLimitMiddleware(only_paths=, only_methods=, name=)` (#1232): escopo por
  path (igualdade) e método, com `name` obrigatório prefixando a chave.
  Testes: `tests/api/test_rate_limit_scope.py`.
- `PrivateResponseMiddleware` + `mark_private_response`
  (`api/middlewares/private_response.py`, #1223): `Cache-Control: private` e
  `Vary` em todo status da rota marcada. Testes:
  `tests/api/test_private_response.py`.
- `apply_endpoint_docs(router, docs)` (`api/endpoint_doc.py`, #1224): texto do
  OpenAPI por nome de handler em router de factory. Testes:
  `tests/api/test_apply_endpoint_docs.py`.

Receitas: `docs/recipes/http/body-cache.md`, `docs/recipes/http/rate-limit.md`
e `docs/service-standard.md`.

## Honeypot não bane IP que não é público (#1255)

`HoneypotBanMiddleware(ban_private_ips=False)` recusa a sonda de um IP de
`SHARED_NETWORKS` (`api/middlewares/_shared_ip.py`: privado, loopback, link-local
e `100.64/10`, IPv4 mapeado incluído) sem gravar nem consultar ban, e loga um
`ERROR` por IP e por processo, com teto (`OnceKeys`). A lista é escrita em vez de
lida de `ipaddress.is_global`, que também recusa as faixas de documentação e de
benchmark. O rate limit (`RateLimitMiddleware`, `make_rate_limit_dependency`,
`key_by_*`) só avisa, por `rate_limit_client_ip`. O alvo da sonda sai escapado e
mascarado por `loggable_target`. Testes: `tests/api/test_honeypot_private_ip.py`,
`tests/api/test_rate_limit_private_ip.py`. Receita:
`docs/recipes/http/client-ip.md`, medida com dois `nginx:alpine` em sequência.

## Catálogo de eventos SSE e rotas admin de envio (#1249)

`sse/catalog.py`: `SSEEventCatalog` (mapa evento → schema, genérico no tipo da
chave) com `publish`, `broadcast`, `union()` (união discriminada gerada, usada
como corpo) e `asyncapi()` (documento AsyncAPI 3.0 com
`x-tempest-perspective: server`, o primeiro que o SDK **escreve**: o pacote
`asyncapi/` só lê, para gerar cliente de WebSocket). `sse/admin_router.py`:
`make_sse_admin_router`, com `admin_dependency` obrigatório e `user_id` `UserId`
(`UUID` ou `int`). Testes:
`tests/sse/test_catalog.py`. Receita: `docs/recipes/sse-events.md`.

## Auth: fluxos excluídos, logout de todos os dispositivos, visitante e última atividade (#1198, #1246, #1206, #1202)

`auth/flows.py` (`AuthFlowEnum`) nomeia os grupos de rotas do `make_auth_router`;
`exclude=` tira grupos inteiros da aplicação e do OpenAPI, e toda rota nova do
router precisa entrar num fluxo ou no núcleo (o primeiro teste de
`tests/auth/test_flow_exclusion.py` cobra). O logout por cookie aceita
`{"all_sessions": true}` (`CookieLogoutSchema`), e o `all_sessions` dos dois
logouts também chama os `session_revokers` (cookie das páginas, SSE, hub de
WebSocket); se um falha, os refresh tokens são commitados antes de o erro subir.
`current_user_dependency(optional=True)` devolve `None` só sem token; a tabela
dos três modos está em `docs/recipes/auth-flow/current-user.md`.
`track_activity=` + `LastActiveMixin` gravam `last_active_at` por
`auth/_activity.py`, antes de a sessão da request carregar o usuário: medido, a
escrita depois disso derruba a escrita da própria request no SQLite. Fora do
escopo: rastrear as rotas do próprio `make_auth_router` e `exclude=` no
`make_auth_pages_router`. Testes: `tests/auth/test_flow_exclusion.py`,
`tests/auth/test_cookie_logout_all_sessions.py`,
`tests/auth/test_logout_ends_every_session_store.py`,
`tests/auth/test_optional_current_user.py`, `tests/auth/test_track_activity.py`.

## OAuth, webhook, Web Push, claims de token e HTTP condicional vêm do `tempest-common` (#1243)

Viram reexport, nos mesmos caminhos: `api/oauth.py` e os três `_oauth_*`,
`api/oidc_verifier.py`, `webpush/dispatcher.py`, `webpush/schemas.py`,
`utils/forms.py`, `utils/token_types.py`, `utils/vapid.py`,
`utils/_http_cache.py` e `websockets/_token_lifetime.py`. Ficam no SDK o
`.dependency()` dos dois verificadores de webhook (subclasses das do common), o
`WebhookSender`, o `make_auth_router`, o router e o serviço do Web Push, e as
exceções OAuth, que passam a morar todas em `exceptions/oauth.py`. Entram em
`utils`, por reexport, `IdTokenSigner` (`utils/id_signer.py`) e
`DeferredJWTUtils` (a tabela de segredos da #1230 tem seção própria). O token do
Google vai no corpo, um perfil sem id e um `2xx` malformado são `502`, header
condicional ilegível é ignorado, e token, `endpoint` e `auth` ficam fora do
`repr`. Testes: `tests/api/test_oauth_hostile_answers.py`,
`tests/storage/test_hostile_conditional_headers.py`,
`tests/webpush/test_secrets.py`.

## Slides, prévia de link, redação e Sentry vêm do `tempest-common` (#1243)

Viram reexport, nos mesmos caminhos: `slides/*`, `share/*` (menos
`share/router.py`), `core/br_redaction.py`, `core/typed.py`,
`core/sentry_init.py`, `core/url_redaction.py`, `utils/naming.py`,
`api/_validation_text.py`, `wallet.mask_pix_key` e `db.integrity.dotted_type_name`.
Ficam no SDK: o router de share, os apelidos depreciados
`OAUTH_CALLBACK_QUERY_*`, `redact_database_errors` e `redact_rejected_values`
(agora sobre `safe_exc_info`) e as exceções HTTP de slides
(`exceptions/slides.py`) e de mudança de status (`exceptions/status.py`).
`utils/regex.py` ganha CNPJ alfanumérico, placa, máscara e `validate_pix_key`.
Guards: `tests/test_common_reexport_guard.py` (mesmo objeto, sem cópia) e
`tests/test_common_error_registry_guard.py` (status e código).

## Métricas e alertas no `tempest-common`

`metrics` (sinks, janelas de latência, `RedisLatencyStore`, `PrometheusSink`,
`DependencyMetrics`, `PerformanceMetrics`, sondas), `core.timing`,
`core.loop_lag`, `utils.metrics`, `core.alerting` e `alerts`
(`notifier`, `channels`, `protocols`, `schemas`) são reexport do
`tempest-common`. No SDK ficam o que precisa de FastAPI ou SQLAlchemy: os
middlewares, as rotas, `db.pool_metrics`, `metrics.rollup` (que usa
`summarize_steps` e `canonical_labels_hash` de lá), `alerts.builders`,
`alerts.recipients` e `alerts.dead_letter`. Os registros do `AlertNotifier`, das
sondas e do `MetricsUtils` saem com logger `tempest_common.*`. Guard:
`tests/test_common_reexport_guard.py`.

## Tarefas em segundo plano e transições de status

`tempest_fastapi_sdk.core` reexporta do `tempest-common` o `spawn_background` e
o `run_periodically` (tarefa avulsa e periódica no processo, sem broker) e o
`StatusTransitions` (tabela de mudanças de status permitidas). A recusa
padrão é `InvalidStatusTransitionException` (`409`), registrada em
`EXTRACTED_ERRORS`. O `heartbeat` de WebSocket usa o `spawn_background`
(#1227), e as salas também, pelo `tempest-rooms` 0.1.1
(`tests/rooms/test_background_tasks.py`). Testes: `tests/core/test_background.py`,
`tests/core/test_status.py` e `tests/websockets/test_heartbeat.py`. Receitas: `docs/recipes/background-tasks.md` e
`docs/recipes/status-transitions.md`.

## Cliente MCP, `RedisFactStore`, impressão vocal e `RetryingGeocoder` (#1243, #1208)

O `tempest-agents` passou a trazer o cliente MCP (`tempest_agents.mcp`, extra
`[mcp]`), o `RedisFactStore` (`tempest_agents.agents.memory`) e `VoiceMatch`,
`pack_embedding` e `unpack_embedding` (`tempest_agents.genai.audio.voiceprint`).
No SDK, `mcp/client.py` virou reexport; `agents/fact_stores.py` e
`genai/audio/profiles.py` reexportam esses nomes e mantêm a parte SQLAlchemy
(`BaseFactModel`, `make_fact_model`, `DbFactStore`, `VoiceProfileService`). O
módulo privado `mcp/_agent_tool.py` saiu: o `add_agent_tools` usa o
`AgentToolAdapter` do `tempest_agents.mcp`. Servir MCP (`mcp/server.py`) continua
no SDK, porque monta em FastAPI. `geo` reexporta `RetryingGeocoder` e
`DEFAULT_MAX_RETRY_AFTER_SECONDS` do `tempest-geo`. Guards:
`tests/test_agents_reexport_guard.py` (`MOVED`) e
`tests/test_geo_reexport_guard.py`. Testes: `tests/mcp/test_client.py`,
`tests/geo/test_retrying_geocoder.py`.

## Campos para texto de formulário

`tempest_fastapi_sdk.utils` reexporta do `tempest-common` o `OptionalTextField`
(texto em branco vira `None`) e o `CollapsedStrField` (aparado, um espaço só
entre as palavras). Testes: `tests/utils/test_fields.py`. Receita:
`docs/recipes/fields.md`.

## Máscara de exibição (#1199)

`tempest_fastapi_sdk.utils` reexporta do `tempest-common` o `mask_email`, o
`mask_person_name` e o `mask_ip` (`utils/masking.py`), ao lado do
`mask_cpf_cnpj`. Servem para um valor conhecido que uma pessoa precisa
reconhecer; texto livre é da `RedactionPolicy`.
`mask_person_name(keep_single_name=True)` (1.13.0) mostra inteiro o nome de uma
palavra só. Testes: `tests/utils/test_masking.py`. Receita: `docs/recipes/utilities.md`.

## Data e hora no fuso local (#1201)

`tempest_fastapi_sdk.utils` reexporta do `tempest-common` o `to_local`, o
`local_date`, os limites do dia em UTC (`local_day_start`, `local_day_end`), as
chaves `month_key` e `iso_week_key`, os três `format_local_*`
(`utils/local_time.py`) e o `timezone_for_uf` (`utils/uf_timezone.py`), que
devolve o fuso da capital das 27 UFs. Sem constante `BRASILIA`: o nome já é do
`CronOffsetEnum`. Testes: `tests/utils/test_local_time.py`. Receita:
`docs/recipes/utilities.md`.

## Contar um cliente sem guardar o IP (#1216)

`utils/client_ip.py` reexporta do `tempest-common` o `hash_client_ip` (HMAC com
chave por finalidade, 8 a 64 caracteres) e o `normalize_client_ip` (IPv6 cortado
no `/64`, IPv4 inteiro), ao lado do `get_client_ip`. Testes:
`tests/utils/test_client_ip.py`. Receita: `docs/recipes/utilities.md`.

## Rateio em centavos por peso (#1214)

`allocate_cents` sai de `tempest_fastapi_sdk.utils` (`utils/currency.py`) e de
`tempest_fastapi_sdk.wallet` (`wallet/money.py`), reexportado do
`tempest-common`: maior resto, empate para o item anterior, soma sempre igual ao
total. Testes: `tests/utils/test_allocate_cents.py`. Receita:
`docs/recipes/br-helpers.md`.

## Métricas de produto no Redis (#1217)

`metrics/product.py` reexporta do `tempest-common` o `ProductMetrics` (contagem
por dia, visitantes únicos por HyperLogLog e funil, uma chave por dia com
expiração fixa), o `DailySeries`, o `DailyCount`, o `FunnelStep` e os dois limites
de retenção. `metrics/latency.py` passa a exportar também o `summarize_steps`. Os
cards do admin recebem a série como ela vem: `MetricSeries(series.points)` e
`MetricTrend(value=atual.total, previous=anterior.total)`, provado num painel real
em `tests/metrics/test_product.py`. Um intervalo que começa antes da retenção lê
`0` nos dias apagados; só o intervalo mais longo que ela é recusado. Receita:
`docs/recipes/metrics.md`.

## Dublê de Redis para `ProductMetrics` (#1305)

`tempest_fastapi_sdk.testing.fakes.FakeProductMetricsRedis` implementa os cinco
scripts Lua de `tempest_common.metrics.product` em memória, cumprindo o protocolo
`LatencyRedisClient` sem exigir `fakeredis[lua]` nem `lupa`. Únicos e etapas de
funil usam `set[str]` (contagem exata), e os leitores `count`, `members(..., kind=)`
e `expires_at` inspecionam o estado gravado sem montar chaves Redis. Testes:
`tests/testing/test_fake_product_metrics_redis.py`. Receita:
`docs/recipes/metrics.md`.

## Aprovação por revision e scanner AST de migrações destrutivas (#1309, #1310)

`tempest_fastapi_sdk/db/_destructive_ops.py` analisa o AST de `upgrade()` e
detecta `drop_table`/`drop_column`/`drop_constraint` em qualquer receptor,
espaçamento ou import com alias, além de DDL (`DROP TABLE`, `DROP COLUMN`,
`DROP CONSTRAINT`, `TRUNCATE`) em literais passados a `execute()`/`sa.text()`,
com número da linha. Uma revision revisada declara
`destructive: str = "<motivo>"` no topo do módulo para liberar só ela (registrado
em `INFO`). `DestructiveMigrationError` nomeia a revision e ensina como aprovar.
`tempest db upgrade` passa por `safe_upgrade()` e aceita `--force`. Testes:
`tests/db/test_safe_upgrade.py`. Receita: `docs/recipes/deploy-safety.md`.

## Rótulos de fontes/colunas e IPs banidos pelo honeypot no admin (#1307, #1308)

Fontes registradas pelo SDK na área Bloqueios ganham rótulo padrão por `locale`
(`pt-BR` e `en`), com override por `BlockRegistry(labels=...)`, `set_label()`,
`RateLimitMiddleware(blocks_label=...)` e `HoneypotBanMiddleware(blocks_label=...)`.
`AdminModel(labels=...)` + `label_for()` valem em lista, filtro, formulário,
detalhe, inlines (model filho), histórico, importação, edição em massa e erros de
formulário, com defaults `pt-BR` para `created_at`, `updated_at`, `is_active` e
`id`; `choice_label()` aplica os rótulos de `choices` em células de enum.
`BanListingStore`/`BannedIP` (opcional) são implementados por `MemoryBanStore` e
`RedisBanStore` (mais novos primeiro, motivo redigido e escapado);
`BlockRegistry.add_ban_list()` e `HoneypotBanMiddleware(blocks=...)` levam os
bans para a tela Bloqueios com desbloqueio. Testes:
`tests/admin/test_labels_and_choices.py` e
`tests/admin/test_blocks_honeypot_and_labels.py`. Receita:
`docs/recipes/admin/blocks.md`.

## Exceção no log sem o valor recusado, no `except` da aplicação (#1207)

`api/redaction.py` reexporta do `tempest-common` o `describe_exception` (texto),
o `safe_exc_info` (traceback, aceito pelo `exc_info=` do `LogUtils`), o
`register_exception_describer` e os dois `describe_validation_error(s)`. Saem de
`api`, não de `core`: é esse módulo que registra os erros do FastAPI e do
SQLAlchemy. Testes: `tests/api/test_describe_exception.py`. Receita:
`docs/recipes/logging.md`.

## Sequência de dias com perdão mensal (#1195)

`tempest_fastapi_sdk/streak/` reexporta `tempest_common.streak`: `StreakState` e as
funções puras `advance_streak`, `effective_streak`, `forgive_missed_days`,
`replay_streak` e `calendar_days_between`. O perdão é um contador por `month_key`,
cobrado do mês do dia perdido. Tabela, pontos, níveis e medalhas ficam no serviço.
Testes: `tests/streak/test_streak.py`. Receita: `docs/recipes/streak.md`.

## O núcleo de `rooms` vem do `tempest-rooms` (#1239)

`rooms/registry`, `session`, `tcp`, `policy`, `errors`, `snapshots` e o privado
`_delivery` são reexport do `tempest-rooms`, dependência base. No SDK fica
`rooms/websocket.py`: `make_game_room_router`, `WebSocketRoomPeer`,
`make_jwt_room_identity_resolver` e `peer_address`. `RoomError` nunca foi
`AppException`, então não há registro de exceção para as salas. O frame de texto
que não é mensagem gasta o limite de controle também no WebSocket, porque o
router entrega o texto cru ao `RoomSession`. Guard:
`tests/test_rooms_reexport_guard.py`. Teste: `tests/rooms/test_websocket.py`.
O convidado é contado pela rede `/64` em IPv6 nos dois transportes;
`peer_address` devolve o endereço inteiro.

## O núcleo de `hostbridge` vem do `tempest-hostbridge` (#1240)

`hostbridge/bridge`, `config`, `paths`, `protocol`, `remote`, `schemas` e `shell`
são reexport do `tempest-hostbridge`, dependência base. No SDK ficam `router.py`,
`agent.py`, `factory.py`, a CLI e as nove exceções HTTP de `exceptions.py`, que
herdam das homônimas do pacote e estão em `EXTRACTED_ERRORS`. Guards:
`tests/test_hostbridge_reexport_guard.py` e
`tests/test_extracted_errors_guard.py`, que passa a ler também os atalhos
`make_<área>_error`. Status e `code` por rota:
`tests/hostbridge/test_refusal_statuses.py`, com a criação de processo
substituída, porque no WSL o `PATH` alcança o `shutdown.exe` do Windows.

## O núcleo de `modelops` vem do `tempest-modelops` (#1238)

O núcleo sem framework virou o pacote `tempest-modelops` 0.1.0, dependência
base do SDK. Os módulos de `tempest_fastapi_sdk/modelops/` são reexports, menos
`router.py` (`make_prediction_router`, `RegistryModelSource` e os schemas dele),
e o `tempest model` importa do pacote. Os privados `_quantize_export` e
`_quantize_specs` saíram: só o `quantize` os lia. `compose` continua
preguiçoso, e `fuse_detect_classify` continua no `__all__` do SDK, embora o
pacote o deixe fora do dele. Os quatro extras `[modelops*]` apontam para os do
pacote; `[prometheus]` e `[all]` declaram as bibliotecas direto. Guard:
`tests/test_modelops_reexport_guard.py`. Testes: `tests/modelops/`.

## `DependencyMonitor`: vigia de dependências (#1204)

`DependencyMonitor(checks, interval_s=60, timeout_s=3, on_down=, on_up=)` em
`tempest_fastapi_sdk/core/dependency_monitor.py` roda os `checks` do
`make_health_router` numa task do processo e registra só a mudança (`CRITICAL`
na queda, `WARNING` na volta, logger `tempest.dependency_monitor`). Checks em
paralelo, cada um cancelado em `timeout_s`; o que ignora o cancelamento não é
iniciado de novo e não segura o `stop()`. Nada leva a mensagem da exceção: o
motivo é o nome do tipo, e a exceção que o check levanta depois de cancelado é
lida para o asyncio não a escrever no log. `DependencyChange` é o que os
callbacks recebem. Atende ao `BackgroundCollector` do `PerformanceMetrics`. O
módulo não importa framework: pode mudar para o `tempest-common`.
`dependency_alert` e `make_dependency_alert` (`alerts/builders.py`) mandam a
mudança pelo `AlertNotifier`, com um fingerprint por ocorrência, porque a janela
engoliria a segunda queda; `AlertSourceEnum` não tem membro para dependência, e
`source=` escolhe o do processo. Testes: `tests/core/test_dependency_monitor.py`
e `tests/alerts/test_dependency_alerts.py`. Receitas:
`docs/recipes/dependency-monitor.md` e `docs/recipes/alerts.md`.

## Chave de assinatura provisionada no primeiro boot (#1230)

`db/service_secret.py` traz `BaseServiceSecretModel` (tabela `service_secrets`:
`name` único, `value` em texto puro), `make_service_secret_model` e
`resolve_service_secret(db, model, name=, configured=)`: o valor configurado
vence, salvo vazio ou placeholder; senão a linha; senão gera, insere e **relê**,
então quem perde a corrida pelo `name` devolve a chave de quem ganhou. A função
abre as próprias transações, por isso só devolve chave já commitada.
`auth/signing_key.py` traz `bind_jwt_secret`, que lê `JWT_SECRET_SOURCE`
(`env`, o padrão, ou `database`) e entrega a chave ao `DeferredJWTUtils`.

Com `database` o guard de produção aceita o placeholder, e o `JWTSettings` o
apaga de `JWT_SECRET`: sem isso, todo código que ainda lê o campo (a sessão do
admin, no template do `tempest new`) assinaria com um valor público.
`jwt_kwargs()` e o `UserAuthService` sem `jwt=` recusam nesse estado.

`SecretText` é o tipo da coluna: `SecretStr` no Python, `sa.Text()` na migration,
e parâmetro mascarado no `echo` e no `StatementError`. O erro do insert é
descartado, porque o PostgreSQL cita a linha recusada inteira. Ponto cego: o
logger `sqlalchemy.engine` em `DEBUG` imprime a linha lida, antes de qualquer
tipo. Fora: chave tardia no `make_admin_router`, que ainda recebe
`secret_key` na montagem. Testes: `tests/db/test_service_secret.py` (corrida em
SQLite de arquivo, entre processos e, com `docker`, em PostgreSQL),
`tests/auth/test_signing_key.py` e `tests/settings/test_jwt_secret_source.py`.

## O núcleo de `integrations` vem do `tempest-integrations` (#1237)

Os clientes, schemas, adapters e verificadores de webhook de OpenPix, Mercado
Pago, Stripe, zap-api (HTTP e WebSocket), RevenueCat, Google Places, gosom,
Apify, LinkedIn e Google Drive, e os dublês deles em `testing/fakes`, são
reexport do `tempest-integrations`, dependência base (piso `>=0.2.0`). Os caminhos de
import são os mesmos e as exceções continuam as do SDK
(`EXTRACTED_ERRORS["tempest_integrations"]`). No SDK ficam as dependências de
webhook, os routers do Mercado Pago, do zap e do RevenueCat, o simulador do
Mercado Pago, o `ZapInbox`, o `GoogleDriveUploadStorage` e o OAuth do Google
Drive. `[google-drive]` e `[websocket]` apontam para `[google-drive]` e
`[zap-ws]` do pacote.

`make *-regen`, `*-fetch` e `*-diff`, os `scripts/regen_*.py` e os testes de
drift saíram: a regeneração é no repositório do `tempest-integrations`. Em
`scripts/` ficaram os dois overlays e em `vendor/` as specs que
`tests/openapi/test_runtime_target.py` usa para testar o gerador.

Vieram junto a correção do CNPJ com letras no Mercado Pago (#1258) e o fim da
publicação repetida no LinkedIn quando a resposta se perde. Guards:
`tests/test_integrations_reexport_guard.py` e
`tests/test_extracted_errors_guard.py`. Testes:
`tests/integrations/test_package_corrections.py` e
`tests/exceptions/test_integration_errors_extracted.py`.

## Convite de usuário (#1281)

`tempest_fastapi_sdk.invitations`: `BaseInvitationModel` /
`make_invitation_model`, `InvitationService` (`create`, `preview`, `accept`,
`cancel`, `reissue`), `IssuedInvitation` e `ProvisionInvitation`. O banco guarda
só o SHA-256 do token (`hash_opaque_token`, o mesmo do `BaseUserTokenModel`).
`status` é uma `hybrid_property`: não há coluna nem job para marcar vencidos, e
`repository.paginate(filters={"status": "expired"})` filtra em SQL. O `accept`
reivindica a linha com um `UPDATE` condicional e roda o `provision` do projeto no
mesmo savepoint, então a falha dele devolve o convite a pendente mesmo quando quem
chamou captura a exceção e segue. `cancel` e `reissue` usam o mesmo `UPDATE`.

`tests/invitations/test_concurrency.py` disputa o mesmo link com doze sessões em
PostgreSQL e em SQLite, com um controle ingênuo que provisiona duas vezes;
`tests/invitations/test_recipe.py` roda a aplicação e a migração da receita. Fora:
router pronto (a receita traz um), envio do e-mail e unicidade de pendente por
e-mail, que um índice único não expressa porque convite vencido continuaria
ocupando a vaga. Receita: `docs/recipes/invitations.md`.

## Lista de valores de enum em uma coluna (#1283)

`EnumList(RoleEnum)` em `tempest_fastapi_sdk.db` (`db/enum_list.py`): array
JSON com os `.value`, `JSONB` no PostgreSQL porque `json` não tem operador de
igualdade. O rastreio de mudança no lugar vem do próprio tipo (listener de
`mapper_configured`, com uma subclasse de `MutableList` por enum), que também
converte ou recusa o valor na linha que escreve. `UnknownEnumValueError` nomeia
`tabela.coluna`, os valores e o enum; `drop_unknown=True` descarta só na
leitura. `drop_unknown` não é keyword-only porque o SQLAlchemy deixa esses
parâmetros fora da chave de cache do tipo. `render_enum_types` escreve
`sa.JSON().with_variant(postgresql.JSONB(), "postgresql")` e acrescenta o
import. O banco não confere os membros: sem `ENUM`, sem `CHECK`, sem migration
quando o enum muda.

No admin a coluna usa o editor JSON (multi-select perderia ordem e repetição);
`snapshot_model` copia a lista, para o "antes" da auditoria não acompanhar a
linha. Fora: operador portável de "contém este membro" (a receita mostra o do
PostgreSQL). Testes: `tests/db/test_enum_list.py`,
`tests/db/test_enum_list_migration.py` (SQLite e, com `docker`, PostgreSQL) e
`tests/admin/test_enum_list_admin.py`.

## Cliente administrativo do Keycloak (#1280)

`tempest_fastapi_sdk.integrations.identity.keycloak` reexporta o
`KeycloakAdminClient` do `tempest-integrations` 0.3.0: contas com compensação
(`provisioned_user`), roles por diferença (`sync_realm_roles`), atributos sem
perder os outros (`merge_attributes`) e e-mail de ações obrigatórias. O SDK
acrescenta as sete `Keycloak*Exception` em `exceptions/keycloak.py`, registradas
sob a chave `tempest_integrations.identity` de `EXTRACTED_ERRORS`, separada de
`tempest_integrations` para `import tempest_fastapi_sdk.integrations` não
carregar o cliente. `KeycloakRefusedException` responde o status que o Keycloak
deu, e o catálogo mantém a mensagem dele dentro do texto traduzido.
`FakeKeycloakServer` está em `testing/fakes`.

Fora: settings `KEYCLOAK_*` prontas e administração do realm (clients, grupos,
criação de roles). Testes: `tests/integrations/identity/`. Receita:
`docs/recipes/keycloak.md`.

## O extra instala o que a página promete (#1252)

`tests/test_extras_install_guard.py` segue os metadados dos pacotes instalados,
extra por extra, e confere a coluna "Puxa" de `docs/installation.md` (+ `.en.md`).
Não instala nada nem importa a superfície: isso continua fora.
O admin lê a linha que o enum não cobre mais: as rotas de registro usam
`ctx.row_session`, que liga `unreadable_lists(keep=True)` (`ContextVar`, porque o
tipo não enxerga a sessão nem as execution options). O valor vira
`UnreadableEnumList`, que mostra o JSON do banco e recusa ser gravada. Principal,
ações, cards e `create_handler` leem no modo estrito. Testes:
`tests/admin/test_enum_list_admin_stored.py`.

## A camada `ui` vem do `tempestweb.ssr_kit` (tempestweb#249)

Os módulos de `ui/` (`components`, `css.rules`, `css.tokens`, `forms`, `layout`,
`pages`, `stylesheet`) e `ssr/attributes` são reexport do `tempestweb.ssr_kit`
0.143.0, dependência base. No SDK fica o que recebe `Request` ou devolve
`Response`: `ui/forms/parse.py` (`parse_form`, `form_dependency`),
`ui/css/router.py` (`make_css_router`, `css_response`) e o resto de `ssr`. O
`ssr/__init__` é preguiçoso, então o admin serve o HTMX sem carregar o
`tempestweb`. A borda lê três nomes privados do pacote (`_VERSION_PARAM`,
`_ui_overrides`, `_upload_annotation`), fixados em `PRIVATE_IMPORTS`. Guard:
`tests/test_ui_reexport_guard.py`. Testes: `tests/ui` e `tests/ssr`.

## Fallback de Pix e estado atual da assinatura (#1205, #1194)

`PixProviderRouter(fallbacks=, fallback_on_uncertain=False)` e
`subscription_state`/`SubscriptionState` são do `tempest-integrations` 0.2.0,
reexportados pelos caminhos de sempre. O router só tenta outro provedor quando a
falha prova que não há cobrança; na ambígua ele para e levanta
`PixCreateUncertainException`. O SDK acrescenta as seis `PixCreate*Exception` em
`exceptions/payment.py`, registradas em `EXTRACTED_ERRORS`, com status, `code` e
tradução. Fora: teste contra a API real dos provedores. Testes:
`tests/integrations/payment/test_routing_fallbacks.py` e
`tests/integrations/subscriptions/revenuecat/test_state.py`.

## Impacto de uma exclusão (#1282)

`deletion_impact(session, Model, id, *, orm_cascade=False)` em
`tempest_fastapi_sdk.db` devolve `DeletionImpact` com `deleted`, `detached` e
`blocking` (tabela para contagem) e `blocked`. Lê os vínculos entre as linhas
por chave primária (`db/_deletion_links.py`), o que o unit of work faz antes
do banco (`db/_deletion_orm.py`) e refaz o `DELETE` em memória na ordem do
catálogo (`db/_deletion_replay.py`), porque é a ordem que decide se um
`RESTRICT`/`NO ACTION` recusa uma linha que o cascade também apaga. Fora:
contagem separada de soft delete, rótulo de exibição, trigger do usuário,
outros bancos. Receita `recipes/database/deletion-impact.md`. Testes:
`tests/db/test_deletion_impact.py` e
`tests/db/test_deletion_impact_differential.py`.

## Backup externo (#1335)

`db/backup_shipping.py`: `BackupShipper`, `run_backup`, `run_scheduled_backup`;
`BackupSettings` (+ `verify_backup_bucket`); `tempest db backup --ship`,
`backups`, `restore --from-bucket`. Fora: criptografia do dump antes do envio e
reenvio do que falhou numa execução anterior. Receita
`docs/recipes/deploy-safety.md`.

## Admin: exclusão recusada por FK (#1333)

`admin/_delete_refusal.py`: FK `RESTRICT`/`NO ACTION` (adiada inclusive) e `409`
do `repository_class` viram flash na página e no lote (que exclui as linhas
livres), e `400` com o motivo no formset inline; JSON recebe
`409 ROW_STILL_REFERENCED` na página e no lote. Receita
`docs/recipes/admin/list.md`.

## E-mail confirmado (#1332)

- Envio: `UserMailer`, `verified_email`, `UserEmailNotificationChannel`
  (`AUTH_EMAIL_VERIFIED_ONLY`). `EmailUtils` direto não aplica a regra.
- Login: `AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL` →
  `UserAuthService.require_verified_login` (toda emissão de par);
  `SessionAuth(require_verified_email=...)` no login por sessão.
- Contas existentes: `list_unverified_users`, `send_email_verification`,
  `trust_unverified_emails`; `tempest user send-verification` / `trust-emails`;
  `make_send_email_verification_action` no admin.

## Visibilidade dos buckets (#1329)

`storage/visibility.py`: `verify_bucket_visibility` (sonda com GET sem
assinatura), `make_bucket_visibility_check` (readiness, com cache) e
`StorageSettings.verify_storage_visibility()` ligado por
`STORAGE_VERIFY_VISIBILITY` (startup). CLI: `tempest storage check
--visibility` / `--expect-private` / `--expect-public`. Fora: ler a bucket
policy (muitos stores S3-compatíveis não implementam), policy que libera só um
prefixo, backend local. Os buckets sondados vêm
de `StorageSettings.visibility_kwargs()` (#1340): os de `STORAGE_VISIBILITY_BUCKETS` e
o de backup incluídos, e o padrão opcional enquanto não definido.
Receita `docs/recipes/storage-visibility.md`. Testes:
`tests/storage/test_visibility.py`, `tests/storage/test_visibility_live.py` e
`tests/cli/test_storage_visibility.py`.

## `is_production()` nas settings (#1339)

`BaseAppSettings.is_production()` (padrão: `ENV == "production"`) decide todas as travas
de produção; `settings/base.py:in_production` é a leitura interna, que ignora
`@property`/campo de mesmo nome. Receita `docs/recipes/system-checks.md`. Testes:
`tests/settings/test_is_production.py`.

## Achar o N+1: no teste e em desenvolvimento (#1341, #1343)

`db/query_recorder.py` identifica a query (SQL sem valores + até três linhas do
projeto, lidas também no greenlet pai da `AsyncEngine`). Usam-no `record_queries`,
`testing.assert_no_repeated_queries`/`assert_max_queries`,
`QueryCounter(warn_repeated=...)`, `current_repeated_queries` e
`SlowRequestSample.repeated_queries`. Receitas `docs/recipes/testing/database.md` e
`docs/recipes/database/slow-queries.md`. Testes: `tests/testing/test_queries.py`.
`api/middlewares/query_scope.py` (#1356): `QueryScopeMiddleware` e `install_query_warning`,
ligados por `QUERY_WARN_REPEATED`. Testes: `tests/api/test_query_scope.py`.

## `tempest bench` (#1342)

`cli/bench.py` sobre `testing/benchmark.py` (`benchmark_async`, `benchmark_route`), com as
queries contadas por `db/query_recorder.py:record_task_queries` (todas as engines, só a
task do request). Receita `docs/recipes/cli/bench.md`. Testes: `tests/cli/test_bench.py`.
Desde a 1.23.0 a base compara pela rota (`BenchmarkResult.route`, #1357) e os requests pulam
o rate limit do SDK pela marca de `api/middlewares/_benchmark_mark.py` (#1358):
`tests/cli/test_bench_route.py`.

## `REPO005` e limite de complexidade no projeto novo (#1345, #1346)

`cli/_layer_lint_loops.py`: leitura de repository dentro de laço, como aviso. O
`pyproject.toml` do `tempest new` liga `C90` com limite 10. Receitas
`docs/recipes/cli/lint-layers.md` e `docs/recipes/cli/quality.md`. Testes:
`tests/cli/test_layer_lint_loops.py`.

## Recursos para quem trabalha com IA (#1344, #1347, #1348)

`cli/bundle.py` (`tempest bundle`), `cli/_clipboard.py` (`--copy`, também no
`bundle-route`), `AGENTS.md` no scaffold, o `.ai-memory.toml` e as
seções do `CLAUDE.md` para ai-memory e playbook no scaffold (padrão desde a 1.24.0; sai com
`--no-agent-memory`). Na docs, o botão que copia a página vem de
`mkdocs_overrides/partials/actions.html`, `docs/javascripts/copy-markdown.js` e
`mkdocs_hooks/llmstxt.py:on_page_context`. Receita `docs/recipes/work-with-ai.md`.
Testes: `tests/cli/test_bundle.py`.

## Publicação no Instagram (tempest-integrations#5)

Reexport de `tempest_integrations.social.instagram` (0.7.0) em
`integrations/social/instagram/`, com `settings/instagram.py`,
`exceptions/instagram.py` e `testing/fakes/instagram.py`. A rota de callback, a guarda
do `state` e a tabela de contas ficam no serviço. Receita
`docs/recipes/instagram.md`.

## Contrato `WhatsAppProvider`

Reexport de `tempest_integrations.messaging.whatsapp` (adapters Evolution, Cloud API e
zap), com `exceptions/whatsapp.py` e `testing/fakes/whatsapp.py`. Sem settings próprias
nem router de webhook: a rota chama `parse_webhook`. Receita
`docs/recipes/whatsapp-providers.md`.

A mesma versão do pacote traz a localização no `zap`: `ZapClient.send_location`,
`SendLocationRequest`, `MessageLocation` e, no dublê, `ZapSentLocation`.

## `HEAD` nas rotas `GET` (1.23.1)

`api/dependencies/_refuse_head.py` (`NO_HEAD`) mantém o `405` nas rotas `GET` que gastam
token ou código de OAuth. `_GuardedSSEResponse`, em `sse/event_stream.py`, roda o
`on_disconnect` mesmo sem corpo lido. Testes: `tests/api/test_head_on_get.py` e
`tests/test_get_side_effect_guard.py`.

## `EndpointDoc` só com documentação, e fechado (1.25.0)

Chaves: `summary` e `description` obrigatórias; `deprecated`, `operation_id`,
`response_description`, `tags` e `include_in_schema` opcionais. As de comportamento
(`status_code`, `response_model`, `dependencies`, `responses`) ficam de fora porque o
type-checker acusa argumento repetido em toda rota que já as escreve no decorator, e
porque o `openapi-errors` lê o decorator. Testes: `tests/api/test_endpoint_doc.py`.
