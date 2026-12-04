---
name: go-service-change
description: Use when a change in a Go microservice touches an HTTP handler, a database write or migration, a RabbitMQ publisher or consumer, an upload, or a call to an outside API. The design mistakes tests miss, as a checklist.
---

# Changing a Go service

Repository conventions win: copy the shape of an existing handler or consumer in the same repository that does the same kind of work (errors, logging, metrics, transactions, test helpers).

Before writing, list the rules the ticket implies but does not state. A ticket's silence is not permission.

## Requests

- An ID from the request (account, user, phone number, WABA, order): look it up on the server and check the caller may use it, before any paid, rate-limited or irreversible outside call. Never trust a status, price, owner or role the caller sends.
- Uploads: cap the body with `http.MaxBytesReader`, cap the file count and each file's size, and check the type with `http.DetectContentType` against an allowlist.
- Validate at the boundary and use the repository's status codes; a broken uniqueness rule is 409.

## Order of side effects

- Outside call, then database commit, then the response. Write the response only after the commit succeeds.
- When the outside call fails, store what the repository already stores for failures, or nothing. No half-written rows.
- "Only one X per Y" (one pending request per account): a unique or partial unique index in a migration, mapped to 409. A SELECT before the INSERT is not enough.
- Several writes that belong together: one transaction, with `defer tx.Rollback()`.

## Database

- Every status or enum string the code writes: find the CHECK or ENUM in the migrations and confirm each value is in it.
- Close rows, check `rows.Err()`, and handle `sql.ErrNoRows` on purpose.
- Each new write path gets a test against the real test database the repository uses (its docker-compose or make target), not only a fake.

## RabbitMQ consumers (amqp091-go)

- Manual acks (`autoAck` false). Ack only after the work and its commit succeed.
- A permanent failure is rejected without requeue so it reaches the dead-letter exchange; never requeue forever.
- Deliveries can repeat (redelivery after a crash or a lost ack), so the handler must be idempotent: dedupe by message ID or a unique key.
- Set a prefetch with `ch.Qos`. Do not share one channel between goroutines that publish at the same time.

## RabbitMQ publishers

- Messages that must not be lost: persistent delivery mode and publisher confirms (`ch.Confirm(false)`), and handle a nack.
- Publishing after a commit can still fail: use the repository's existing answer (an outbox table, a retry job) and say which.
- Reconnect when the connection or channel closes (`NotifyClose`); a broker restart must not leave the service silently idle.
- Declare exchanges and queues exactly as the repository already does; changing a durable queue's arguments breaks the declare.

## Between services

- Outside calls get a context with a timeout. Retry only idempotent calls, and at one layer only.
- A message or API another service consumes: add fields, never rename or remove them, and say so in the summary.
- Configuration from the environment the way the repository does it. No secrets or personal data in logs.

## Before saying done

- No unused types, functions, fields or parameters; no ignored errors without a reason.
- gofmt, `go vet ./...`, the repository's tests, then `mimir_check_repo`. Quote the result.
