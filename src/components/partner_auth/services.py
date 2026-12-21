from bson import ObjectId

from src.components.partner_auth.dto import TalkoContract
from src.components.partner_auth.models import TalkoPartnerApiKeyModel
from src.components.common.types import PartnerId
from src.components.partner_auth.rate_limiter import TalkoPartnerApiKeyRateLimiter
from src.components.partner_auth.repository import TalkoPartnerApiKeyRepository
from src.components.partner_auth.validation import TalkoPartnerApiKeyValidator
from src.loggers.talko_service_logger import TalkoServiceLogger
from src.utils.datetime_util import TalkoDateTimeUtil
from src.utils.token_utils import TalkoApiKeyGenerator


class TalkoPartnerApiKeyService:
    def __init__(
        self,
        repository: TalkoPartnerApiKeyRepository,
        validator: TalkoPartnerApiKeyValidator,
        rate_limiter: TalkoPartnerApiKeyRateLimiter,
        logger: TalkoServiceLogger,
        datetime_util: TalkoDateTimeUtil,
    ):
        self.repository = repository
        self.validator = validator
        self.rate_limiter = rate_limiter
        self.logger = logger
        self.datetime_util = datetime_util

    async def create_api_key(
        self, data: TalkoContract.ApiKeyCreate, created_by_user_id: int | None
    ) -> TalkoContract.ApiKeyCreateResponse:
        self.logger.info(f"Creating partner api key for partner_id: {data.partner_id}")
        raw_key, key_prefix, key_hash = TalkoApiKeyGenerator.generate()
        now = self.datetime_util.get_current_time()
        model = TalkoPartnerApiKeyModel(
            partner_id=data.partner_id,
            key_prefix=key_prefix,
            key_hash=key_hash,
            label=data.label,
            created_by_user_id=created_by_user_id,
            created_at=now,
            updated_at=now,
        )
        doc = model.model_dump(exclude_unset=False)
        api_key_id = await self.repository.insert_api_key(doc)
        self.logger.info(f"Created partner api key {api_key_id} for partner_id: {data.partner_id}")
        return TalkoContract.ApiKeyCreateResponse(
            id=api_key_id,
            key=raw_key,
            key_prefix=key_prefix,
            partner_id=data.partner_id,
            label=data.label,
            created_at=now,
        )

    async def list_api_keys(self, partner_id: PartnerId) -> list[TalkoContract.ApiKeyListItem]:
        self.logger.info(f"Listing partner api keys for partner_id: {partner_id}")
        keys = await self.repository.find_all_by_partner_id(partner_id)
        return [self._to_list_item(key) for key in keys]

    async def list_all_api_keys(self) -> list[TalkoContract.ApiKeyListItem]:
        self.logger.info("Listing all partner api keys (superadmin)")
        keys = await self.repository.find_all()
        return [self._to_list_item(key) for key in keys]

    @staticmethod
    def _to_list_item(key: dict) -> TalkoContract.ApiKeyListItem:
        return TalkoContract.ApiKeyListItem(
            id=str(key["_id"]),
            key_prefix=key["key_prefix"],
            partner_id=key["partner_id"],
            label=key.get("label"),
            is_active=key["is_active"],
            created_at=key["created_at"],
            last_used_at=key.get("last_used_at"),
            revoked_at=key.get("revoked_at"),
        )

    async def revoke_api_key(self, id: str) -> TalkoContract.ApiKeyRevokeResponse:
        self.logger.info(f"Revoking partner api key {id}")
        await self.validator.validate_key_exists(ObjectId(id))
        revoked_at = self.datetime_util.get_current_time()
        result = await self.repository.revoke(ObjectId(id), revoked_at)
        return TalkoContract.ApiKeyRevokeResponse(id=id, is_active=result["is_active"], revoked_at=result["revoked_at"])

    async def validate_and_get_partner(self, raw_key: str) -> dict | None:
        key_hash = TalkoApiKeyGenerator.hash_key(raw_key)
        api_key = await self.repository.find_by_key_hash(key_hash)
        if not api_key:
            return await self._validate_central_key(raw_key)
        if not api_key.get("is_active"):
            return None
        await self.repository.touch_last_used(api_key["_id"], self.datetime_util.get_current_time())
        return {
            "partner_id": api_key["partner_id"],
            "api_key_id": str(api_key["_id"]),
        }

    async def _validate_central_key(self, raw_key: str) -> dict | None:
        """Fallback for keys console-core issued (spec-0090), e.g. the engine's one-button link key.

        Accepted only when the key explicitly names the Talko audience; a legacy key with no
        audiences is not accepted on this path (it was never valid for the partner gRPC API).
        """
        from src.grpc_client.constants import TalkoGrpcServices
        from src.grpc_client.rpc_service_factory import TalkoRPCServiceFactory

        client = TalkoRPCServiceFactory.get_optional_service(TalkoGrpcServices.API_KEY)
        if client is None:
            return None
        payload = await client.validate_api_key(api_key=raw_key)
        if not payload or not payload.get("is_active"):
            return None
        if "talko" not in (payload.get("audiences") or []):
            return None
        return {"partner_id": payload["partner_id"], "api_key_id": str(payload.get("id") or "")}

    async def check_rate_limit(self, partner_id: PartnerId) -> bool:
        return await self.rate_limiter.check(partner_id)
