# Core Domain Models

Status: **Draft for review**

These are the domain types (Pydantic v2) that module interfaces are written against.
ORM models mirror them but stay private to each module. Field lists are the contract
surface; helper methods and validators are omitted.

## 1. Aggregates by module

```mermaid
classDiagram
  direction LR
  User "1" --> "*" Conversation
  Conversation "1" --> "*" Message
  Message "1" --> "*" ContentPart
  Run "1" --> "*" Step
  Run --> Trigger
  Step "0..1" --> "1" ToolInvocation
  ToolInvocation "0..1" --> "1" ApprovalRequest
  User "1" --> "*" Connection
  Connection --> Credential
  Connection --> IntegrationManifest
  SkillManifest --> ToolDefinition : declares
  ToolDefinition --> Capability : requires
  IntegrationManifest --> Capability : provides
  User "1" --> "*" MemoryItem
  KnowledgeSource "1" --> "*" Document
  Document "1" --> "*" Chunk
  Workflow "1" --> "*" Automation
  Automation --> Run : creates
```

## 2. Shared kernel

```python
# verity.kernel
type Id = UUID  # UUIDv7


class Entity(BaseModel):
    id: Id
    created_at: datetime
    updated_at: datetime


class TrustLevel(StrEnum):
    TRUSTED = "trusted"  # user input, platform-generated text
    UNTRUSTED = "untrusted"  # anything from tools, web, email bodies, documents, MCP


class Provenance(BaseModel):
    source_kind: Literal[
        "user", "assistant", "tool", "integration", "knowledge", "memory", "system"
    ]
    source_ref: str | None  # e.g. "tool_invocation:<id>", "document:<id>"
    trust: TrustLevel
```

## 3. Identity

```python
class User(Entity):
    email: EmailStr
    display_name: str
    role: Literal["owner"]  # single-user deployment (ADR-0012)
    timezone: str  # IANA
    locale: str
    status: Literal["active", "disabled"]


class ApiToken(Entity):
    user_id: Id
    name: str
    scopes: list[str]  # API scopes, e.g. "conversations:write"
    last_used_at: datetime | None
    expires_at: datetime | None  # token secret stored only as hash
```

## 4. Conversations

```python
class Conversation(Entity):
    user_id: Id
    title: str | None
    channel: Literal["text", "voice", "api"]
    status: Literal["active", "archived"]
    summary: str | None  # rolling summary for long conversations


class ContentPart(BaseModel):  # discriminated union on `type`
    type: Literal["text", "audio", "image", "file", "tool_call", "tool_result", "approval"]
    # text: text; audio/image/file: blob_ref, mime, transcript?;
    # tool_call: tool_invocation_id, name, arguments; tool_result: tool_invocation_id, content, is_error
    provenance: Provenance


class Message(Entity):
    conversation_id: Id
    run_id: Id | None
    role: Literal["user", "assistant", "system", "tool"]
    parts: list[ContentPart]
    token_count: int | None
```

## 5. Execution

```python
class TriggerKind(StrEnum):
    MESSAGE = "message"
    AUTOMATION = "automation"
    EVENT = "event"
    API = "api"
    RESUME = "resume"


class Trigger(BaseModel):
    kind: TriggerKind
    ref: str | None  # message id, automation id, event id


class Budget(BaseModel):
    max_steps: int
    max_tool_calls: int
    max_tokens: int
    max_cost_usd: Decimal
    timeout_s: int


class RunStatus(StrEnum):
    QUEUED
    RUNNING
    SUSPENDED
    COMPLETED
    FAILED
    CANCELLED


class Run(Entity):
    user_id: Id
    conversation_id: Id | None
    trigger: Trigger
    skill_ids: list[str]  # skills active for this run
    plan: Plan | None
    status: RunStatus
    budget: Budget
    usage: RunUsage  # tokens, cost, tool calls so far
    tainted: bool  # has ingested untrusted content (security-model §5)
    working_memory: dict[str, Any]  # persisted scratch state for recovery
    cancel_requested: bool
    error: ErrorInfo | None
    started_at: datetime | None
    finished_at: datetime | None


class StepKind(StrEnum):
    MODEL_CALL
    TOOL_CALL
    SKILL_CALL
    APPROVAL_WAIT
    SUBPLAN


class Step(Entity):
    run_id: Id
    key: str  # stable within the run (for idempotency + resume)
    parent_step_id: Id | None
    kind: StepKind
    status: Literal[
        "pending", "running", "waiting_approval", "succeeded", "failed", "skipped", "cancelled"
    ]
    depends_on: list[str]  # step keys (plan DAG)
    input: dict[str, Any]
    output: dict[str, Any] | None
    attempt: int
    max_attempts: int
    next_attempt_at: datetime | None
    error: ErrorInfo | None


class Plan(BaseModel):
    goal: str
    steps: list[PlanStep]  # DAG; single-node plan "agent_loop" is the common case
```

## 6. Tools, skills and integrations (SDK types)

```python
class RiskClass(StrEnum):
    READ = "read"  # reads user data
    WRITE = "write"  # creates/modifies data, reversible
    EXTERNAL_COMMUNICATION = "external_communication"  # sends to third parties (email, messages)
    DESTRUCTIVE = "destructive"  # deletes or irreversible change
    FINANCIAL = "financial"  # reserved


class ToolDefinition(BaseModel):
    name: str  # "<capability>.<action>", e.g. "email.send"
    version: str
    description: str  # shown to the model
    input_schema: dict  # JSON Schema (generated from Pydantic)
    output_schema: dict
    capability: str | None  # "email"; None for builtin tools
    risk: RiskClass
    idempotent: bool  # safe to retry without a key?
    timeout_s: int
    rate_limit: RateLimit | None


class SkillManifest(BaseModel):
    id: str
    version: SemVer
    sdk: VersionSpecifier
    name: str
    description: str
    entrypoint: str | None  # None for declarative skills
    instructions: str | None
    input_schema: dict
    output_schema: dict
    tools: ToolDeps  # required / optional tool names
    capabilities: list[str]
    permissions: dict[str, PolicyEffect]  # requested defaults
    limits: Budget
    models: ModelRequirements


class SkillInstallation(Entity):
    skill_id: str
    version: SemVer
    status: Literal["installed", "enabled", "disabled", "error"]
    config: dict[str, Any]  # validated against manifest config schema
    error: str | None


class IntegrationManifest(BaseModel):
    id: str
    version: SemVer
    auth: Literal["oauth2", "api_key", "none"]
    provides: dict[str, CapabilitySpec]  # capability -> required scopes
    rate_limits: list[RateLimit]


class ConnectionStatus(StrEnum):
    PENDING
    ACTIVE
    DEGRADED
    EXPIRED
    REVOKED
    ERROR


class Connection(Entity):
    user_id: Id
    integration_id: str
    account_label: str  # e.g. the remote account email
    granted_scopes: list[str]
    enabled_capabilities: list[str]
    status: ConnectionStatus
    credential_id: Id | None
    last_ok_at: datetime | None
    last_error: str | None


class ToolInvocation(Entity):
    run_id: Id
    step_id: Id
    tool_name: str
    tool_version: str
    connection_id: Id | None
    arguments: dict
    arguments_hash: str
    idempotency_key: str
    decision: PolicyDecision
    status: Literal["pending", "awaiting_approval", "executing", "succeeded", "failed", "rejected"]
    result: dict | None  # stored with provenance=untrusted
    error: ErrorInfo | None
    duration_ms: int | None
```

## 7. Permissions

```python
class PolicyEffect(StrEnum):
    ALLOW = "allow"
    REQUIRE_APPROVAL = "require_approval"
    DENY = "deny"


class PolicyRule(Entity):
    user_id: Id
    priority: int
    match: PolicyMatch  # tool glob, risk classes, skill id, trigger kind,
    # connection id, argument conditions (e.g. recipient domain)
    effect: PolicyEffect
    expires_at: datetime | None


class PolicyDecision(BaseModel):
    effect: PolicyEffect
    rule_id: Id | None  # None = built-in default
    reasons: list[str]  # e.g. ["risk=external_communication", "run tainted"]


class ApprovalRequest(Entity):
    user_id: Id
    run_id: Id
    tool_invocation_id: Id
    summary: str  # human-readable, generated by the platform, not the model
    arguments_preview: dict
    arguments_hash: str  # approval binds to exact args
    status: Literal["pending", "approved", "rejected", "expired"]
    decided_by: Id | None
    decided_at: datetime | None
    expires_at: datetime
    remember: GrantScope | None  # optional "allow this again for …"
```

## 8. Memory and knowledge

```python
class MemoryKind(StrEnum):
    PROFILE
    EPISODIC
    SEMANTIC
    PROCEDURAL  # working memory lives on Run


class MemoryItem(Entity):
    user_id: Id
    kind: MemoryKind
    key: str | None  # profile memory: stable key ("home_city")
    content: str
    data: dict[str, Any] | None  # structured payload
    status: Literal["proposed", "active", "superseded", "archived"]
    importance: float  # 0..1
    confidence: float  # 0..1
    sources: list[Provenance]
    valid_from: datetime | None
    valid_to: datetime | None
    last_accessed_at: datetime | None
    access_count: int
    superseded_by: Id | None


class KnowledgeSource(Entity):
    user_id: Id
    kind: Literal["onenote", "onedrive", "upload", "web", "github"]
    connection_id: Id | None
    config: dict  # notebook/folder ids, include/exclude
    sync_status: Literal["idle", "syncing", "error"]
    last_synced_at: datetime | None


class Document(Entity):
    source_id: Id
    external_id: str
    title: str
    uri: str | None
    mime: str
    content_hash: str
    metadata: dict
    trust: TrustLevel  # always UNTRUSTED for external content


class Chunk(Entity):
    document_id: Id
    ordinal: int
    text: str
    token_count: int
    metadata: dict
```

## 9. Workflows and automations

```python
class Workflow(Entity):
    user_id: Id
    name: str
    version: int
    parameters_schema: dict
    definition: Plan  # same step graph as planner output
    policy_profile: str  # default "unattended"


class Automation(Entity):
    user_id: Id
    workflow_id: Id | None
    prompt: str | None  # exactly one
    trigger: CronTrigger | IntervalTrigger | EventTrigger
    parameters: dict
    enabled: bool
    next_fire_at: datetime | None
    last_fired_at: datetime | None
    misfire_policy: Literal["skip", "run_once"]
```

## 10. Models and usage

```python
class ModelInfo(BaseModel):
    provider: Literal["anthropic", "openai", "google", "ollama"]
    model: str
    capabilities: set[
        Literal[
            "chat",
            "tool_use",
            "vision",
            "audio_in",
            "structured_output",
            "embeddings",
            "streaming",
            "reasoning",
        ]
    ]
    context_window: int
    max_output_tokens: int
    embedding_dimensions: int | None
    price_in_per_mtok: Decimal | None
    price_out_per_mtok: Decimal | None
    local: bool


class ModelRequirements(BaseModel):
    capabilities: set[str]
    min_context: int | None
    max_cost_class: Literal["low", "medium", "high"] | None
    latency_class: Literal["interactive", "batch"] | None
    local_only: bool = False


class ModelUsage(Entity):
    run_id: Id | None
    step_id: Id | None
    purpose: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    cost_usd: Decimal | None
    latency_ms: int
    outcome: Literal["ok", "error", "fallback"]
```

## 11. Events and audit

```python
class DomainEvent(BaseModel):
    id: Id
    type: str  # "run.completed", "connection.expired", "approval.decided"
    occurred_at: datetime
    user_id: Id | None
    payload: dict
    trace_id: str | None


class AuditEntry(BaseModel):
    id: Id
    at: datetime
    actor: str  # "user:<id>", "run:<id>", "system"
    action: str  # "tool.executed", "credential.accessed", "memory.deleted"
    target: str | None
    outcome: Literal["success", "failure", "denied"]
    details: dict  # never contains secrets or message bodies
    prev_hash: str
    hash: str
```
