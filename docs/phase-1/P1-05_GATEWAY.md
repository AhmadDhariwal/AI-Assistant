# P1-05 ModelGateway

The authenticated chat uses the gateway's offline model when `DEFAULT_MODEL_PROVIDER=mock`. The service maps up to 32 recent durable user and assistant messages, excluding incomplete and status messages. It commits the existing turn lifecycle before publishing the fixture reply through SSE.

The gateway exposes neutral messages, typed output and tool proposals, and normalized usage. Routing returns an exact eligible skill first, then an eligible local model, then a separately authorized cloud destination. Ambiguous or unsupported requests can produce clarification or unavailability. Selection and proposals grant no execution authority.

The OpenAI Chat Completions, Gemini and Ollama adapters use the locked Pydantic AI version. Their P1-05 HTTP paths use in-process mock transports and synthetic credentials. Proxies, redirects and SDK retries are disabled. Responses are bounded and checked for credential patterns across chunks before model text is released. Ollama is pinned to the IPv4 loopback endpoint. Real local inference remains disabled until the exact profile passes LOCAL-NET-01/02 and HW-01, including isolation, inventory and resource evidence. Provisioning and any standalone hardware benchmark require separate authorization.

Egress checks overlap all applicable classifications. Each reviewed disclosure grant binds the owner, task or turn, model and provider, purpose, scope, snapshot digest and expiry. Changing the model, provider or approved content requires a matching independent grant. Personal data requires a reviewed minimized snapshot. Sensitive and credential content is denied. The provider fixture paths accept only synthetic and reviewed public content.

Price revisions bind the exact destination and effective interval. Verified integer rates account for cached input, cache-write surcharges, billed reasoning and long-context tiers. The gateway commits a fresh reservation per attempt through the existing SQLite ledger and validates the serialized input bound and provider output cap before the simulated send. The ledger admits all providers and runs under one USD 27 operational ceiling within USD 30 per UTC month. The USD 3 reserve remains protected. Uncertain deliveries and uncertain billing-month attribution retain their holds. Retries require proven pre-send failure, current egress and a new reservation.

## Dedicated harness

Run the six mocked workflows in the existing Python environment.

```powershell
python -m pytest -q tests/integration/test_model_gateway.py -k test_prov01_harness_shapes_for_each_provider
```

`LiveHarness.verify_mock` requires an explicit fixture permit, approved provider/model and test selection, a verified price revision, and bounded requests, tokens, retries, deadline and spending. LIVE-01 validates a structured plan. LIVE-02 validates a tool proposal and sends a synthetic result through a separate accounted continuation. LIVE-03 verifies reported usage and durable settlement. The matrix records OpenAI and Gemini separately for each test. Successful mock evidence keeps the actual live statuses at `NOT RUN`.

The API has no live dispatch path. P1-07 owns the shared launch/stop gate and runtime integration. P1-08 owns separately authorized live execution and evidence collection outside CI. CI remains permanently offline.
