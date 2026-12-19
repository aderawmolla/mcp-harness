# Understanding the Sim Hours Integration Contract

## 1. The big picture

You are building a **product-building harness**: a service that receives
requests from Sim Hours, talks to a simulated business world, builds or
changes a product, tests it, and then handles events and requests after
the product goes live.

There are two sides to the integration:

1.  **Sim Hours calls your service** through the *front-door tools*.
    Your service must respond using the agreed contract.
2.  **Your service calls the simulated world** through the *world
    tools*. The world returns information or confirms actions.

Sim Hours can also send **webhooks** to your app when business events
happen.

Think of it like a restaurant:

-   Sim Hours is the customer-facing ordering desk.
-   Your harness is the kitchen and kitchen manager.
-   The world is the restaurant environment: staff, customers, time, and
    operational events.
-   `submit_order` accepts the work; the actual building happens
    afterwards.
-   `deliver` is a request arriving at your running product after it has
    gone live.

## 2. Golden rule: who calls what?

The most important distinction is the direction of each call.

### A. Sim Hours calls your front door

These are tools that Sim Hours invokes on your service. You implement
them and return the required response.

  -----------------------------------------------------------------------------------
  Tool             What Sim Hours    What your service returns      Response deadline
                   sends                                        
  ---------------- ----------------- -------------------------- ---------------------
  `describe`       Nothing           `contract_version: "1"`,               5 seconds
                                     `name`, `version`          

  `submit_order`   `order_id`,       Acceptance response;                  10 seconds
                   `run_id`, `kind`, optionally `product_id`    
                   `request_text`,                              
                   `world{...}`                                 

  `order_status`   `order_id`        Current state; optionally              5 seconds
                                     `release`                  

  `deliver`        `product_id`,     `handled`, `deferred`, or        60--120 seconds
                   `request_id`,     `rejected`, plus           
                   `kind`, `payload` `served_by_version`        
  -----------------------------------------------------------------------------------

These are your **incoming API endpoints/tools**. Sim Hours is the
caller; your service is the receiver.

### B. Your harness calls the world

These are tools your service invokes. You do not invent the answers; the
simulated world returns them.

  -----------------------------------------------------------------------
  Tool                    What your service sends What the world returns
                                                  or does
  ----------------------- ----------------------- -----------------------
  `view`                  Nothing                 Current brief, people,
                                                  and time

  `ask_person`            `persona_id` and a      That person's answer
                          question (maximum 60    
                          total)                  

  `mark_build_complete`   `order_id` and release  Marks the build
                          information             complete and starts the
                                                  shift

  `report_change_live`    `order_id` and version  Confirms that the
                                                  change is live
  -----------------------------------------------------------------------

These are **outgoing calls** from your harness to the world.

### C. Sim Hours sends webhooks to your app

Examples:

-   `approval.decided`
-   `refund.settled`

A webhook is an HTTP notification that tells your app that something
happened.

Your webhook receiver should:

1.  Verify the signature before trusting the message.
2.  Process the event.
3.  Return a successful `2xx` response within 10 seconds.
4.  Recognize repeated webhook IDs and avoid processing the same event
    twice.

A repeated webhook should not cause the same business action to happen
again.

## 3. Understand the lifecycle, step by step

Here is the complete sequence in plain language.

### Step 1 --- Sim Hours discovers your service

Sim Hours calls `describe`.

Your service returns basic identity and compatibility information:

-   `contract_version: "1"` --- the integration contract your service
    supports.
-   `name` --- your service's name.
-   `version` --- the version of your implementation.

This is like your service introducing itself before work begins.

### Step 2 --- Sim Hours submits a product request

Sim Hours calls `submit_order` with information such as:

-   `order_id` --- unique identity of this order.
-   `run_id` --- identity of the simulation run.
-   `kind` --- either `new_product` or `change`.
-   `request_text` --- what needs to be built or changed.
-   `world` --- connection details and credentials for the simulated
    world, such as `mcp_url`, `factory_token`, `app_token`, and
    `webhook_secret`.

Your service should **accept the request quickly**, normally within 10
seconds.

Important: acceptance does not mean the product is already built. It
means your service has safely recorded the job and will work on it in
the background.

A useful response is an acknowledgement such as `accepted`, with a
`product_id` if one is available.

### Step 3 --- Your harness investigates the world

After accepting the order, your background worker starts the discovery
work.

It calls `view` to learn:

-   The business brief or problem.
-   Which people/personas are available.
-   The current simulated time.

It can then call `ask_person` to ask relevant people questions.

For example, if the request is to build an appointment-booking product,
your harness might ask a receptionist how appointments are currently
recorded and ask a manager what reports are needed.

The contract allows a maximum of **60 `ask_person` calls**. Treat this
as a limited research budget: ask focused questions rather than
repeatedly asking similar things.

### Step 4 --- Your harness builds and tests

Your harness turns the request and discovered information into a working
product.

A sensible internal workflow is:

1.  Convert the request into explicit requirements.
2.  Identify the smallest useful implementation.
3.  Build the product.
4.  Run automated tests.
5.  Fix failures.
6.  Confirm the release is ready.

The contract describes the integration points; it does not prescribe
your internal coding framework or require a particular programming
language.

### Step 5 --- Your harness marks the build complete

When the initial product is ready, call `mark_build_complete` with:

-   The `order_id`.
-   Release information, including the version.

This is an important lifecycle transition: it tells the world that the
build is complete and **starts the shift**.

Do not call it merely because code generation finished. Call it when the
release is genuinely ready according to your build and test criteria.

### Step 6 --- The live product receives requests and events

After the shift starts, Sim Hours may call `deliver` many times.

A `deliver` call contains:

-   `product_id` --- which product should handle the request.
-   `request_id` --- unique identity of this delivery request.
-   `kind` --- the type of request.
-   `payload` --- the request data.

Your live product must decide whether it can process the request.

Return one of:

-   `handled` --- the request was processed.
-   `deferred` --- it cannot be completed now but is intentionally
    postponed.
-   `rejected` --- the request cannot or should not be accepted.

Also return `served_by_version` so the caller can identify which product
version handled the request.

At the same time, webhooks such as `approval.decided` or
`refund.settled` may arrive. Your app must receive, verify, and process
them safely.

### Step 7 --- Sim Hours may request a change

Later, Sim Hours can call `submit_order` again with `kind: "change"`.

This is not necessarily a brand-new product. It is a request to modify
the existing product.

Your harness should:

1.  Identify the existing product and its current version.
2.  Understand the requested change.
3.  Investigate the world again if necessary.
4.  Implement and test the change.
5.  Switch to the new release safely.
6.  Call `report_change_live` with the `order_id` and new version.

`report_change_live` confirms that the updated version is live.

## 4. The order of events at a glance

``` text
SIM HOURS                         YOUR HARNESS / APP                 WORLD
    |                                      |                            |
    |---------- describe ----------------->|                            |
    |<--------- service details -----------|                            |
    |                                      |                            |
    |---------- submit_order ------------->|                            |
    |<--------- accepted ------------------|                            |
    |                                      |                            |
    |                                      |---------- view ------------>|
    |                                      |<--------- brief, people, time|
    |                                      |                            |
    |                                      |------ ask_person ---------->|
    |                                      |<--------- answer -----------|
    |                                      |                            |
    |                                      |   build and test product    |
    |                                      |                            |
    |                                      |---- mark_build_complete --->|
    |                                      |<--------- confirmation -----|
    |                                      |                            |
    |---------- deliver ------------------>|                            |
    |<--------- handled/deferred/rejected -|                            |
    |                                      |                            |
    |---------- webhook ------------------>|                            |
    |<--------- 2xx -----------------------|                            |
    |                                      |                            |
    |---------- submit_order (change) ---->|                            |
    |<--------- accepted ------------------|                            |
    |                                      |   change and test product   |
    |                                      |                            |
    |                                      |---- report_change_live ---->|
    |                                      |<--------- confirmation -----|
```

The diagram is conceptual. The exact timing and number of deliveries or
webhooks can vary.

## 5. The three rules you must design around

### Rule 1 --- Answer fast, work later

The most important example is `submit_order`.

It has a 10-second response deadline. Do not try to build the entire
product inside the request handler.

Instead:

1.  Validate the incoming request.
2.  Verify its signature.
3.  Check whether this `order_id` has already been received.
4.  Save the order durably.
5.  Queue a background job.
6.  Return `accepted`.

A background worker performs discovery, building, and testing after the
acknowledgement.

The same principle applies to `describe` and `order_status`: return
quickly.

### Rule 2 --- The same ID twice must produce the same result

This is called **idempotency**.

Networks retry requests. A caller might send a request, fail to receive
the response, and send it again. Your service must not accidentally
create two products or process one payment twice.

Use the identifiers as follows:

  Identifier     What it protects
  -------------- -----------------------------------------------------
  `order_id`     Prevents submitting/building the same order twice
  `request_id`   Prevents processing the same delivery request twice
  Webhook ID     Prevents processing the same webhook event twice

Example:

-   Sim Hours submits order `ORDER-123`.
-   Your service records it and queues a job.
-   Sim Hours retries `ORDER-123`.
-   Your service finds the existing order and returns the existing
    result.
-   It does **not** create another background job or another product.

Store these IDs durably in a database. An in-memory Python set is not
enough because it disappears when the service restarts.

### Rule 3 --- Verify every signature from Sim Hours

Do not trust a request just because it reaches your endpoint.

For every incoming call from Sim Hours, including webhooks:

1.  Read the exact raw request body.
2.  Read the signature header specified by the integration contract.
3.  Use the supplied secret and the contract's signing algorithm to
    calculate the expected signature.
4.  Compare signatures using a constant-time comparison.
5.  Reject invalid or missing signatures.
6.  Only then process the request.

Do not guess the header name, signature format, or hashing algorithm.
Use the exact signing instructions supplied by the integration contract.

Keep secrets out of logs and source control. The `world` object contains
credentials; store and handle them securely.

## 6. What each order state means

`order_status` lets Sim Hours ask what is happening with an order.

  -----------------------------------------------------------------------
  State                               Meaning
  ----------------------------------- -----------------------------------
  `queued`                            The request was accepted and is
                                      waiting for a worker

  `discovering`                       The harness is learning about the
                                      business and its needs

  `building`                          The harness is implementing the
                                      product

  `testing`                           The product is being checked

  `deploying`                         The release is being prepared or
                                      switched live

  `live`                              The product or requested release is
                                      live

  `failed`                            The order could not be completed
  -----------------------------------------------------------------------

Your service should persist state transitions so `order_status` can
report the real current state, even after a restart.

A possible progression is:

``` text
queued
  |
  v
discovering
  |
  v
building
  |
  v
testing
  |
  v
deploying
  |
  v
live
```

If a stage fails, record `failed` and keep enough error information for
diagnosis. Do not report `live` before the release is actually live.

## 7. A practical architecture

One possible architecture for implementing this contract is:

``` text
                 SIM HOURS
                     |
          signed tool calls / webhooks
                     |
                     v
            FastAPI API service
                     |
          +----------+-----------+
          |                      |
          v                      v
    PostgreSQL              Webhook receiver
          |
          v
      Job queue
          |
          v
    Background worker
          |
          +------> World tools
          |        view / ask_person
          |
          +------> Build and test engine
          |
          +------> Deployment / release manager
          |
          +------> World tools
                   mark_build_complete /
                   report_change_live

       Live product handles `deliver` requests
```

This is an example design, not a mandatory technology stack.

Possible responsibilities:

-   **FastAPI API service:** exposes the front-door tools.
-   **PostgreSQL:** stores orders, products, versions, delivery IDs,
    webhook IDs, and states.
-   **Job queue and worker:** run long build tasks outside the HTTP
    request.
-   **World-tool client:** calls `view`, `ask_person`, and lifecycle
    tools.
-   **Build/test engine:** implements and validates the requested
    product.
-   **Release manager:** activates versions and reports changes live.
-   **Live product handler:** processes `deliver` requests.

## 8. Suggested database records

You do not have to use these exact table names, but you need equivalent
durable records.

### `orders`

Stores each submitted order:

-   `order_id` --- unique.
-   `run_id`.
-   `product_id`.
-   `kind` --- `new_product` or `change`.
-   `request_text`.
-   `state`.
-   `error_message`.
-   `created_at`, `updated_at`.

### `products`

Stores each product:

-   `product_id` --- unique.
-   `current_version`.
-   `status`.
-   `created_at`, `updated_at`.

### `deliveries`

Stores processed delivery requests:

-   `request_id` --- unique.
-   `product_id`.
-   `kind`.
-   `result_status`.
-   `served_by_version`.
-   `created_at`.

### `webhook_events`

Stores received webhook IDs:

-   `webhook_id` --- unique.
-   `event_type`.
-   `processing_status`.
-   `received_at`.

A unique database constraint on each idempotency key is important. It
protects against two identical requests arriving at nearly the same
time.

## 9. Important implementation details

### Do not confuse acceptance with completion

`submit_order` returning `accepted` means:

> "I have safely received this order and will process it."

It does not mean:

> "The product has been built, tested, and deployed."

Use `order_status` to report progress.

### Do not start the shift too early

`mark_build_complete` is a meaningful world action. It starts the shift.
Make sure the product is ready before calling it.

### Treat changes as versioned releases

For a change request, keep the current live version available while you
build and test the new one. Switch only when the new release is ready.
Then report the new live version.

### Handle retries safely

A duplicate ID should return the stored result or current status. It
should not repeat the underlying side effect.

### Protect secrets

The world credentials and webhook secret should be stored securely.
Never print them in application logs, error messages, or generated
source files.

### Respect the question budget

You have at most 60 `ask_person` calls. Keep track of the count and
prioritize questions that resolve important requirements or
uncertainties.

## 10. A staged implementation checklist

Build the integration in small steps rather than trying to implement
everything at once.

### Stage 1 --- Make the front door work

-   [ ] Implement `describe`.
-   [ ] Implement `submit_order` with validation and a fast
    acknowledgement.
-   [ ] Implement `order_status`.
-   [ ] Persist orders in a database.
-   [ ] Add `order_id` idempotency.
-   [ ] Verify request signatures.

### Stage 2 --- Connect to the world

-   [ ] Build a client for the world tools.
-   [ ] Call `view`.
-   [ ] Parse the brief, people, and time.
-   [ ] Call `ask_person`.
-   [ ] Enforce the 60-question limit.
-   [ ] Save discovery results.

### Stage 3 --- Build and complete a product

-   [ ] Run building work in a background worker.
-   [ ] Implement the smallest useful product.
-   [ ] Run tests.
-   [ ] Track `queued`, `discovering`, `building`, `testing`, and
    `deploying`.
-   [ ] Call `mark_build_complete` only when ready.
-   [ ] Report `live` accurately.

### Stage 4 --- Handle live traffic

-   [ ] Implement `deliver`.
-   [ ] Support `handled`, `deferred`, and `rejected`.
-   [ ] Return `served_by_version`.
-   [ ] Add `request_id` idempotency.
-   [ ] Implement webhook signature verification.
-   [ ] Add webhook ID deduplication.
-   [ ] Return `2xx` within 10 seconds for accepted webhook processing.

### Stage 5 --- Support changes

-   [ ] Accept `kind: "change"`.
-   [ ] Identify the existing product.
-   [ ] Build and test a new version.
-   [ ] Switch to the new version safely.
-   [ ] Call `report_change_live`.
-   [ ] Ensure new deliveries report the correct `served_by_version`.

## 11. How to know you understand the contract

You understand the core design if you can answer these questions:

1.  Who calls `describe`? **Sim Hours calls your service.**
2.  Who calls `view`? **Your harness calls the world.**
3.  Should `submit_order` wait until the product is built? **No. It
    acknowledges quickly; building happens in the background.**
4.  What does `mark_build_complete` do? **It tells the world the build
    is complete and starts the shift.**
5.  What prevents a retry from creating duplicate work? **Durable
    idempotency using `order_id`.**
6.  What prevents a repeated delivery from being processed twice?
    **Durable idempotency using `request_id`.**
7.  What prevents a repeated webhook from triggering the same action
    twice? **Webhook ID deduplication.**
8.  When is a change complete? **After the new version is built, tested,
    switched live, and reported with `report_change_live`.**

## Final mental model

Remember these four sentences:

1.  **Sim Hours gives your service work** through `submit_order`.
2.  **Your harness learns about the world** through `view` and
    `ask_person`.
3.  **Your harness builds, tests, and activates the product** before
    marking the build complete.
4.  **Your live product handles deliveries and webhooks**, and your
    harness reports later changes when they are live.

The contract defines how the pieces communicate. Your engineering task
is to make the service reliable: respond quickly, do long work
asynchronously, prevent duplicates, verify signatures, and report the
true state of every release.


.venv/bin/activate
set -a
source .env
set +a
python -m harness