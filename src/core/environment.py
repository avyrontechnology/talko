import os

from dotenv import load_dotenv

load_dotenv()


class TalkoENV:
    SERVICE_NAME = os.getenv("SERVICE_NAME", "Template Service")
    # spec-0090: set to "false" once partners get keys from the console; Talko then stops minting its own.
    LOCAL_KEY_ISSUANCE = os.getenv("LOCAL_KEY_ISSUANCE", "true").lower() != "false"
    DO_ENDPOINT_URL = os.getenv("DO_ENDPOINT_URL", "")
    DO_SPACE_NAME = os.getenv("DO_SPACE_NAME", "")
    DO_SECRET_ACCESS_KEY = os.getenv("DO_SECRET_ACCESS_KEY", "")
    DO_ACCESS_KEY_ID = os.getenv("DO_ACCESS_KEY_ID", "")
    CLOUDINARY_CLOUD_NAME = os.getenv("CLOUDINARY_CLOUD_NAME", "")
    CLOUDINARY_API_KEY = os.getenv("CLOUDINARY_API_KEY", "")
    CLOUDINARY_API_SECRET = os.getenv("CLOUDINARY_API_SECRET", "")
    CLOUDINARY_FOLDER = os.getenv("CLOUDINARY_FOLDER", "talko")
    ENVIRONMENT = os.getenv("TalkoENV", "")
    STORAGE_SERVICE_PROVIDER = os.getenv("STORAGE_SERVICE_PROVIDER", "")
    CA = os.getenv("CA", "None")

    # ── console-core gRPC (client direction: talko -> console-core:50051)
    # Original var names (tests + factory predate the dormant period).
    CONSOLE_GRPC_HOST = os.getenv("CONSOLE_GRPC_HOST", "localhost")
    CONSOLE_GRPC_PORT = os.getenv("CONSOLE_GRPC_PORT", "50051")
    # Key console-core's ApiKeyAuthInterceptor accepts (see its VALID_SERVICE_KEYS).
    CONSOLE_GRPC_API_KEY = os.getenv("CONSOLE_GRPC_API_KEY", "talko-key")
    # Default per-call deadline (seconds) for console-core gRPC calls, applied
    # by TalkoApiKeyClientInterceptor to any call that doesn't set its own
    # (none do today). Without this, an unreachable console-core hangs a call
    # indefinitely instead of failing fast with DEADLINE_EXCEEDED — same gap
    # found and fixed on voiceai's mirrored client this session.
    CONSOLE_GRPC_TIMEOUT_S = float(os.getenv("CONSOLE_GRPC_TIMEOUT_S", "5.0"))
    # Kill-switch: relay path (talko -> console-core -> plane) off by default.
    TALKO_RELAY_ENABLED = os.getenv("TALKO_RELAY_ENABLED", "false")

    # ── talko gRPC (server direction: voiceai -> talko:TALKO_GRPC_PORT)
    # PlaceCall/ListDids/ListAiAgentDids — the gRPC replacement for the REST
    # calls voiceai's trunk/engine used to make directly against this service.
    TALKO_GRPC_PORT = os.getenv("TALKO_GRPC_PORT", "50052")
    # Shared service-to-service key this server's interceptor requires in
    # incoming call metadata (distinct from CONSOLE_GRPC_API_KEY, which is
    # for the opposite direction, and from each partner's own talko_api_key,
    # which is a request field identifying WHICH partner, not transport auth).
    TALKO_GRPC_API_KEY = os.getenv("TALKO_GRPC_API_KEY", "talko-key")

    MONGO_DB = os.getenv("MONGO_DB", "talkoservice")
    MONGO_USER = os.getenv("MONGO_USER", "jaggerbomb")
    MONGO_PASSWORD = os.getenv("MONGO_PASSWORD", "jaggerbomb")
    MONGO_HOST = os.getenv("MONGO_HOST", "talko-mongodb")
    MONGO_PORT = os.getenv("MONGO_PORT", "27017")

    LOGGING_CONFIG_PATH = os.getenv("LOGGING_CONFIG_PATH", "src/config/log.py")

    CACHE_PROTOCOL = os.getenv("CACHE_PROTOCOL", "redis")
    CACHE_USERNAME = os.getenv("CACHE_USERNAME", "default")
    CACHE_PASSWORD = os.getenv("CACHE_PASSWORD", "pwd")
    CACHE_HOST = os.getenv("CACHE_HOST", "talko-redis")
    CACHE_PORT = os.getenv("CACHE_PORT", "6379")
    CACHE_DB = os.getenv("CACHE_DB", "1")

    RSA_PRIVATE_KEY = os.getenv("RSA_PRIVATE_KEY", "keys/private_key.pem")
    RSA_PUBLIC_KEY = os.getenv("RSA_PUBLIC_KEY", "keys/public_key.pem")

    MAKUNAI_SESSION_URL = os.getenv(
        "MAKUNAI_SESSION_URL", "https://int-makun-ai-service.makunaiglobal.ai/ai/v1/voice/sessions"
    )
    MAKUNAI_SESSION_API_KEY = os.getenv(
        "MAKUNAI_SESSION_API_KEY", "cc18990d45720d7d036a2a107127e4f24b7ed966f626e62621bdbebd4cc643a5"
    )

    # ── voiceai (external AI voice-agent engine) trunk integration ──────
    # When a call carries context_data.voiceai_agent_id (outbound calls placed
    # via voiceai's talko_api_server) or its DID is mapped below (inbound),
    # TalkoPSTNBridgeService relays Tata media to voiceai's WS instead of the
    # makun-ai LiveKit path — see src/components/pstn/voiceai_relay.py.
    # voiceai WS auth: Talko mints a single-use ticket per call via
    # POST {VOICEAI_API_BASE_URL}/auth/ws-ticket using VOICEAI_API_KEY (a voiceai
    # Bearer API key with calls:write scope), then opens
    # {VOICEAI_WS_BASE_URL}/chat/v1/{agent_id}?token={ticket}.
    VOICEAI_API_BASE_URL = os.getenv("VOICEAI_API_BASE_URL", "")
    VOICEAI_WS_BASE_URL = os.getenv("VOICEAI_WS_BASE_URL", "")
    VOICEAI_API_KEY = os.getenv("VOICEAI_API_KEY", "")
    # Service credential (voiceai spec 0092): lets one Talko deployment resolve DIDs and mint call
    # tickets for ANY partner, replacing the single per-tenant VOICEAI_API_KEY. Preferred when set.
    VOICEAI_SERVICE_SECRET = os.getenv("VOICEAI_SERVICE_SECRET", "")
    VOICEAI_WS_TICKET_TIMEOUT_SECONDS = float(os.getenv("VOICEAI_WS_TICKET_TIMEOUT_SECONDS", "10"))
    VOICEAI_WS_CONNECT_TIMEOUT_SECONDS = float(os.getenv("VOICEAI_WS_CONNECT_TIMEOUT_SECONDS", "15"))
    # Ingress jitter buffer (Tata -> engine), milliseconds. 0 disables.
    VOICEAI_INGRESS_JBUF_TARGET_MS = float(os.getenv("VOICEAI_INGRESS_JBUF_TARGET_MS", "60"))
    VOICEAI_INGRESS_JBUF_MAX_MS = float(os.getenv("VOICEAI_INGRESS_JBUF_MAX_MS", "120"))
    # Optional inbound routing: JSON map of Talko DID -> voiceai agent_id,
    # e.g. '{"918045678901": "agent_abc123"}'. DIDs listed here bypass the
    # makun-ai path even without per-call context_data.
    VOICEAI_INBOUND_AGENT_MAP = os.getenv("VOICEAI_INBOUND_AGENT_MAP", "")
    # DID -> agent engine lookup (cached). Talko asks the voiceai engine's
    # GET {VOICEAI_API_BASE_URL}/phone-numbers/resolve per DID, Redis-cached.
    # Env map above stays as emergency override and wins when set.
    VOICEAI_DID_RESOLVE_TIMEOUT_SECONDS = float(os.getenv("VOICEAI_DID_RESOLVE_TIMEOUT_SECONDS", "0.3"))
    VOICEAI_DID_CACHE_TTL_SECONDS = int(os.getenv("VOICEAI_DID_CACHE_TTL_SECONDS", "60"))
    VOICEAI_DID_NEGATIVE_CACHE_TTL_SECONDS = int(os.getenv("VOICEAI_DID_NEGATIVE_CACHE_TTL_SECONDS", "10"))

    # ── Piopiy (TeleCMI v3 AI-agent calling) outbound call control ──────
    # Public base URL this service is reachable at — used to build
    # cdr_url/event_url on Piopiy's POST /voice/agent/call body, same way
    # holler-service's HOLLER_PUBLIC_BASE_URL does. Empty = call placed
    # without them (Piopiy's account-level webhook config, if any, is the
    # only way we'll hear from that call).
    TALKO_PUBLIC_BASE_URL = os.getenv("TALKO_PUBLIC_BASE_URL", "")
    PIOPIY_MAX_DURATION_SEC = int(os.getenv("PIOPIY_MAX_DURATION_SEC", "600"))
    PIOPIY_RING_TIMEOUT_SEC = int(os.getenv("PIOPIY_RING_TIMEOUT_SEC", "40"))
    PIOPIY_RECORD = os.getenv("PIOPIY_RECORD", "true").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    # Relays talko's own computed Piopiy CDR data (not a raw vendor payload)
    # onward to voiceai's generic PSTN CDR webhook — see
    # TalkoPiopiyWebhookHandler._relay_to_voiceai. Must match voiceai's own
    # PSTN_CDR_WEBHOOK_SECRET.
    VOICEAI_PSTN_CDR_WEBHOOK_URL = os.getenv("VOICEAI_PSTN_CDR_WEBHOOK_URL", "")

    # Relays Tata Tele's dialer webhook (already-persisted TalkoCDR) onward to
    # makun-ai's campaign webhook — see TalkoDialerWebhookHandler._relay_to_makunai.
    MAKUNAI_CDR_WEBHOOK_URL = os.getenv(
        "MAKUNAI_CDR_WEBHOOK_URL", "https://int-makun-ai-service.makunaiglobal.ai/ai/v1/voice/webhooks/tata-dialer-cdr"
    )
    # Shared secret makun-ai's webhook route checks — must match its own
    # CDR_WEBHOOK_RELAY_SECRET. Hardcoded here temporarily for live testing,
    # same value as talko-oc-config's CDR_WEBHOOK_RELAY_SECRET — once that
    # Secret is actually applied to the cluster it overrides this default
    # anyway, so this is only a fallback.
    CDR_WEBHOOK_RELAY_SECRET = os.getenv(
        "CDR_WEBHOOK_RELAY_SECRET",
        "41139a57c40445ecf227b4cb36c9adb48be454591aac7cae95fa39557cc2c149",
    )

    # Fernet master key (generate via `Fernet.generate_key()`) used to
    # encrypt partner webhook signing secrets at rest — must be identical
    # across all pods/replicas, since any of them may need to decrypt a
    # secret to sign an outbound delivery. Rotating it invalidates every
    # stored webhook secret. No default: validate_env_vars() below forces
    # this to be provisioned as a real secret in deployed environments.
    WEBHOOK_SECRET_MASTER_KEY = os.getenv("WEBHOOK_SECRET_MASTER_KEY", "")

    # Talko-native user auth (user_auth component). No default: login refuses
    # to mint tokens until this is provisioned as a real secret.
    TALKO_JWT_SECRET = os.getenv("TALKO_JWT_SECRET", "")
    # Shared secret with the voiceai engine for signed carrier stream tokens
    # (see voiceai.platform.stream_token). When set, the relay mints its WS
    # auth token locally (~0ms) instead of POSTing /auth/ws-ticket (~1.3s).
    # Must equal the engine's VOICE_STREAM_SECRET.
    VOICE_STREAM_SECRET = os.getenv("VOICE_STREAM_SECRET", "")
    TALKO_JWT_TTL_HOURS = int(os.getenv("TALKO_JWT_TTL_HOURS", "72"))
    # Centralized login: when true, Talko login validates credentials
    # against console-core (TalkoLogin RPC) instead of the local
    # talko_users collection. Transport errors fall back to local
    # validation during migration (dual-run). Default true as of the
    # Phase D cutover (2026-12-14) — still env-overridable for rollback.
    TALKO_CENTRAL_LOGIN = os.getenv("TALKO_CENTRAL_LOGIN", "true").lower() == "true"
    # Unified billing: price locally, debit in console-core wallet.
    # Off = legacy local ledger. Flip after balance migration.
    TALKO_CENTRAL_BILLING = os.getenv("TALKO_CENTRAL_BILLING", "false").lower() == "true"

    @classmethod
    def validate_env_vars(cls):
        """
        Validate all required environment variables are defined.
        """
        missing_vars = [var for var in cls.__dict__ if not var.startswith("__") and not getattr(cls, var)]
        if missing_vars:
            raise OSError(
                "The following required environment variables are missing or empty: {}".format(", ".join(missing_vars))
            )


if os.getenv("TalkoENV"):
    TalkoENV.validate_env_vars()
