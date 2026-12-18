# Observer pattern: payment outcome notifications

**Where:** `app/modules/notifications/publisher.py` (the subject),
`app/modules/notifications/observers/` (`base.py`: the observer interface;
`channel.py`: the shared channel observer; `sms.py`, `push.py`: the two
concrete observers), connected to Payment Processing by `make_on_outcome` in
`app/modules/notifications/outcome_bridge.py`. The observers are built in
`build_on_outcome` (`app/modules/payment_processing/routes/dependencies.py`)
and `build_consumer` (`app/worker.py`).

## 1. Problem

After every payment outcome (Completed, Failed, Unknown) the customer must get
an SMS and a push message (US-22 / FR-22 in `docs/requirements.md`). If a
message fails, it is tried 3 times and then marked Undelivered, and PayLink
must keep working while the SMS provider is down (US-33 / HC-5). Many places
end a payment: the pay-a-bill flow, the TopUpNet
callbacks, the re-query scheduler and reconciliation.

The notification code had to be:

- **separate from Payment Processing**: the payment code must not know which
  channels exist, or how a message is written and sent;
- **safe**: a channel that fails (the SMS provider is down) must never change
  or block the payment, and must not stop the other channel;
- **open for new channels**: the `notifications` table already allows
  `Email`, so adding a channel should not change the payment code;
- **recorded**: every message, and how its delivery ended (`Sent` or
  `Undelivered` after 3 attempts), must be saved in the `notifications` table.

The Observer structure (publisher, SMS and Push observers) already met the
first three points. The audit on 18 Dec found that it failed the fourth:

- each observer called `deliver()` and kept the result only in a list in
  memory (`self.results`);
- `send_notification()` in `notification_service.py` saves a row, but nothing
  called it, so the `notifications` table stayed empty and "Undelivered"
  existed only in memory;
- in the long-running notifications worker, `self.results` grew forever.

## 2. Code before

`app/modules/notifications/observers/channel.py` (before `25ae7e7`):

```python
class ChannelObserver:
    channel = ""

    def __init__(
        self, provider: NotificationProvider, recipient_for: Callable[[int], str]
    ) -> None:
        self._provider = provider
        self._recipient_for = recipient_for
        self.results: list[AttemptOutcome] = []

    def update(self, event: PaymentOutcomeEvent) -> None:
        if event.outcome not in NOTIFIED_OUTCOMES:
            return
        message = render_message(event)
        recipient = self._recipient_for(event.customer_id)
        self.results.append(deliver(self._provider, recipient, message))
```

The observers were built the same way in both places, with no database access:

```python
# payment_processing/routes/dependencies.py (the direct path, used when Redis is down)
def build_on_outcome(*, provider, recipient_for) -> OnOutcome:
    publisher = PaymentEventPublisher()
    publisher.subscribe(SmsObserver(provider, recipient_for))
    publisher.subscribe(PushObserver(provider, recipient_for))
    return make_on_outcome(publisher)

# app/worker.py, build_consumer, role "notifications"
publisher.subscribe(SmsObserver(provider, recipient_for))
publisher.subscribe(PushObserver(provider, recipient_for))
```

## 3. AI refactoring prompt

Sent on 18 Dec to a fresh chat that could not see the repository, so the code
before is inside the prompt. The prompt gives the problem and the code, but
not our solution, so the answer could be compared with the final code.

```text
I work on a FastAPI + PostgreSQL (SQLAlchemy) payment app. Notifications use the Observer pattern: Payment Processing calls on_outcome(outcome); a PaymentEventPublisher (the subject) calls update(event) on an SmsObserver and a PushObserver. The publisher catches and logs any exception from an observer.

Problem: each observer sends the message but keeps the result only in a list in memory (self.results). Nothing is saved in the database. In the long-running worker the list grows forever. There is already a function that saves a row and sends:

def send_notification(session, *, customer_id, channel, message, recipient, provider, payment_id=None) -> Notification:
    # adds a row (status Pending), calls deliver() (3 attempts), stores status Sent/Undelivered and attempts, flushes (no commit)

Current code:

class ChannelObserver:
    channel = ""   # SmsObserver sets "SMS", PushObserver sets "Push"
    def __init__(self, provider: NotificationProvider, recipient_for: Callable[[int], str]) -> None:
        self._provider = provider
        self._recipient_for = recipient_for
        self.results: list[AttemptOutcome] = []
    def update(self, event: PaymentOutcomeEvent) -> None:
        if event.outcome not in NOTIFIED_OUTCOMES:
            return
        message = render_message(event)
        recipient = self._recipient_for(event.customer_id)
        self.results.append(deliver(self._provider, recipient, message))

The observers are built in two places:
- build_on_outcome(*, provider, recipient_for) in the API (used when Redis is down)
- build_consumer(role, client, session_factory) in a Redis worker process
Both do: publisher.subscribe(SmsObserver(provider, recipient_for)) and the same for PushObserver. The API has SessionLocal (a sessionmaker).

Task: refactor so that every notification is saved in the notifications table, keeping the Observer pattern. Show the changed code and explain each decision in short, simple English. Do not run any tests; I run all the tests myself.
```

## 4. AI answer (summary)

The AI kept the Observer structure and changed only what happens inside
`update`:

- `ChannelObserver` takes a **required** `session_factory` (no default).
- `self.results` is **removed** completely.
- `update` opens its own session and transaction for every message and calls
  `send_notification`, which now does the sending (`deliver`) itself.
- Both builders pass the factory: `SessionLocal` in the API, the worker's own
  factory in `build_consumer`.

Its key code:

```python
def __init__(self, provider, recipient_for, session_factory: SessionFactory) -> None:
    self._provider = provider
    self._recipient_for = recipient_for
    self._session_factory = session_factory          # required; no self.results

def update(self, event: PaymentOutcomeEvent) -> None:
    if event.outcome not in NOTIFIED_OUTCOMES:
        return
    message = render_message(event)
    recipient = self._recipient_for(event.customer_id)
    # Own short transaction: commits on success, rolls back on error.
    with self._session_factory() as session, session.begin():
        send_notification(session, customer_id=event.customer_id,
                          channel=self.channel, message=message,
                          recipient=recipient, provider=self._provider,
                          payment_id=event.payment_id)
```

It explained its choices: the payment is already committed before
`on_outcome` runs, so a notification cannot undo it; SMS and Push each have
their own transaction; Undelivered messages are saved too. It listed two
assumptions to check (`event.payment_id` exists; `provider` is the provider
object). It also named one gap: if the process stops after the message is
sent but before the commit, the message went out but no row is saved. For
tests, it said only that tests reading `observer.results` must change. It
ended with one commit for the whole change.

## 5. Critique

I compared the AI answer (section 4) with our final code (section 6) and with
the tests in the repository. The core design was right: each observer saves in
its own short session, never in the payment's session; there is one commit
per message; and the session factory is passed in from outside (dependency
injection). The AI was also right that the payment is already committed
before `on_outcome` runs (`notify_safely` runs after `pay_bill` commits), so a
notification cannot undo a payment. The problems were at the edges.

### What was wrong

- **The session factory was required.** Four test files build observers or
  `build_on_outcome` with only `(provider, recipient_for)`:
  `test_observers.py`, `test_outcome_bridge.py`, `test_payment_wiring.py` and
  the hard case 5 test. With a required parameter, all of them fail with a
  `TypeError`. Our final code uses `session_factory=None`, so the old
  behaviour stays when no factory is given.
- **It missed most of the test damage.** It said only that tests reading
  `observer.results` must change. It did not see that every test that
  *builds* an observer breaks too. My prompt did not show the tests, so the
  AI could not know this, but its claim was still too sure.
- **It removed `self.results` completely.** The unit tests use the list to
  check delivery without a database. Our final code keeps it only when there
  is no factory. In the app and the worker a factory is always given, so the
  list stays empty and the memory problem is still fixed.

### What was unnecessary

- **Two "assumptions to check".** `event.payment_id` exists, and `provider` is
  the provider object. Both are already true in our code. This is not a real
  fault, because the AI could not see the code, but every such guess had to
  be checked against the repository.
- **The `SessionFactory` type alias.** It is used only once, so it adds a new
  name without adding meaning.

### What was risky

- **One commit for the whole change.** The team brief asks for TDD evidence:
  a failing test commit, then the code, then the cleanup. Following the AI's
  git steps would have lost that order. Its commit message also had no
  `test:` / `feat:` prefix, which the team uses. Our fix is three commits:
  `25ae7e7` (failing test), `66cc47b` (code), `402699b` (cleanup).
- **A message can be sent but not saved.** The AI found this itself, and it is
  true in our final code too: `send_notification` calls `deliver()` before the
  commit, so if the process stops in between, the message went out but no row
  exists. A full fix needs an outbox design, which is out of scope. We keep it
  as a known limit.
- **A risk it did not mention: duplicate rows.** With Redis, one event can be
  delivered twice (at-least-once delivery), and then two rows are saved for
  one message. This is listed under "Known limits" in section 6.

## 6. Final code

Payment Processing only calls `on_outcome(outcome)`. The bridge turns the
outcome into a `PaymentOutcomeEvent` and gives it to the **publisher** (the
subject). The publisher tells every subscribed **observer**, and a failing
observer is logged and skipped:

```python
class PaymentObserver(Protocol):                  # the observer interface
    def update(self, event: PaymentOutcomeEvent) -> None: ...

class PaymentEventPublisher:                      # the subject
    def subscribe(self, observer: PaymentObserver) -> None:
        self._observers.append(observer)

    def publish(self, event: PaymentOutcomeEvent) -> None:
        for observer in self._observers:
            try:
                observer.update(event)
            except Exception:
                logger.exception("notification observer failed")  # others go on
```

Each concrete observer is one channel. The shared `ChannelObserver` now saves
every message through `send_notification`, in its **own short session** that is
committed at once (commit `66cc47b`):

```python
class ChannelObserver:
    channel = ""                                  # "SMS" or "Push" in the subclasses

    def __init__(self, provider, recipient_for,
                 session_factory: Callable[[], Session] | None = None) -> None:
        self._provider = provider
        self._recipient_for = recipient_for
        self._session_factory = session_factory
        # Filled only without a session_factory; with one it stays empty, so it
        # cannot grow forever in the long-running worker.
        self.results: list[AttemptOutcome] = []

    def update(self, event: PaymentOutcomeEvent) -> None:
        if event.outcome not in NOTIFIED_OUTCOMES:
            return
        message = render_message(event)
        recipient = self._recipient_for(event.customer_id)
        if self._session_factory is None:         # unit tests: memory only
            self.results.append(deliver(self._provider, recipient, message))
            return
        with self._session_factory() as session:  # never the payment's session
            send_notification(session, customer_id=event.customer_id,
                              channel=self.channel, message=message,
                              recipient=recipient, provider=self._provider,
                              payment_id=event.payment_id)
            session.commit()

class SmsObserver(ChannelObserver):
    channel = "SMS"

class PushObserver(ChannelObserver):
    channel = "Push"
```

Both places that build observers pass a session factory:

```python
# routes/dependencies.py
direct = build_on_outcome(provider=FakeProvider(),
                          recipient_for=phone_number_lookup(SessionLocal),
                          session_factory=SessionLocal)

# app/worker.py
publisher.subscribe(SmsObserver(provider, recipient_for, session_factory))
publisher.subscribe(PushObserver(provider, recipient_for, session_factory))
```

The hard case 5 test now checks the database: with the SMS provider down,
the payment still completes, and the `notifications` table has 2 rows (SMS and
Push), each `Undelivered` with `attempts = 3`.

### Roles

| Observer pattern role | PayLink                                                       |
|-----------------------|---------------------------------------------------------------|
| Subject               | `PaymentEventPublisher` (`subscribe`, `publish`)              |
| Observer (interface)  | `PaymentObserver` (`update(event)`)                           |
| Concrete observers    | `SmsObserver`, `PushObserver` (shared code in `ChannelObserver`) |
| Event (state passed)  | `PaymentOutcomeEvent`                                         |
| Source of the event   | Payment Processing, through `make_on_outcome` (`outcome_bridge.py`) |
| Wiring (client)       | `build_on_outcome` (routes), `build_consumer` (worker)        |

### What it bought us

- **Loose coupling:** Payment Processing knows only `on_outcome`; it does not
  import any observer, and Notifications reads the outcome by attribute only.
- **Isolation:** a failing observer is logged and skipped by the publisher, and
  each observer saves in its own session, so a notification can never change,
  block or roll back a payment.
- **Open for new channels:** an Email channel is a new subclass with
  `channel = "Email"` and one more `subscribe` line; the publisher and the
  payment code do not change.
- **Evidence:** every message and its result (`Sent` or `Undelivered`,
  attempts) is now a row in `notifications`.

### Known limits

- With Redis, an event can be delivered twice (at-least-once). Then two rows
  can be saved for one message. This is normal for at-least-once delivery.
- The database CHECK allows at most 3 attempts, so raising
  `notification_max_attempts` above 3 also needs a migration.

## Pattern to folder map

| Pattern | Folder |
|---|---|
| Observer | `app/modules/notifications/publisher.py` (subject), `app/modules/notifications/observers/` (interface and SMS/Push observers), `app/modules/notifications/outcome_bridge.py` (bridge from Payment Processing) |
