from typing import Any

from src.components.call_operation.cdr_update import TalkoCDRUpdateTask
from src.exceptions import TalkoBadRequestError
from src.loggers.talko_service_logger import TalkoServiceLogger


class TalkoVendorCDRGateway:
    """
    Vendor TalkoCDR Gateway - Central dispatcher for fetching call details.

    This gateway makes the system extensible:
    - When a new vendor is added in future, create a new *TalkoCDRUpdateTask class
      and register it here. No changes needed in controller or API.
    """

    def __init__(
        self,
        cdr_update_task: TalkoCDRUpdateTask,
        logger: TalkoServiceLogger,
    ):
        self.__cdr_update_task = cdr_update_task
        self.__logger = logger

        # Registry for different vendors
        self._handlers = {
            "tata_tele": self._handle_tata_tele,
            "otoba": self._handle_otoba,
            "piopiy": self._handle_piopiy,
        }

    async def fetch_call_details(
        self,
        call_id: str | None,
        call_uuid: str | None = None,
        vendor_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Main entry point for the API.

        Args:
            call_id: (easy to extend) Call ID from vendor
            vendor_config: Full vendor config fetched using vendor_config_id

        Returns:
            Standardized response with raw_payload and processed_result
        """
        try:
            vendor_config = vendor_config or {}
            vendor_type: str = vendor_config.get("vendor_type")
            if not vendor_type:
                self.__logger.error("vendor_type missing in vendor_config")
                raise TalkoBadRequestError("vendor_type missing in vendor configuration")

            cdr_config: dict[str, Any] = vendor_config.get("cdr_url_handler", {})
            if not cdr_config:
                self.__logger.error(f"cdr_url_handler missing for vendor_type: {vendor_type}")
                raise TalkoBadRequestError("TalkoCDR configuration missing")

            self.__logger.info(
                f"Routing call details request for call_id={call_id}, call_uuid={call_uuid} to vendor_type={vendor_type}"
            )

            # Route to appropriate handler
            handler = self._handlers.get(vendor_type)
            if not handler:
                self.__logger.error(f"Unsupported vendor_type: {vendor_type}")
                raise TalkoBadRequestError(f"Unsupported vendor: {vendor_type}")

            return await handler(call_id, call_uuid, cdr_config, vendor_type)

        except Exception as e:
            self.__logger.error(f"Error in TalkoVendorCDRGateway: {str(e)}")
            raise

    # Vendor Specific Handlers

    async def _handle_tata_tele(
        self,
        call_id: str | None,
        call_uuid: str | None,
        cdr_config: dict[str, Any],
        vendor_type: str,
    ) -> dict[str, Any]:
        """Handle Tata Tele using existing TalkoCDRUpdateTask"""
        self.__logger.debug("Using TataTele handler via TalkoCDRUpdateTask")

        return await self.__cdr_update_task.fetch_single_cdr(
            call_id=call_id,
            call_uuid=call_uuid,
            cdr_config=cdr_config,
            vendor_type=vendor_type,
        )

    async def _handle_otoba(
        self,
        call_id: str | None,
        call_uuid: str | None,
        cdr_config: dict[str, Any],
        vendor_type: str,
    ) -> dict[str, Any]:
        """Handle OTOBA via TalkoCDRUpdateTask (OTOBA-normalized handler)."""
        self.__logger.debug("Using OTOBA handler via TalkoCDRUpdateTask")

        return await self.__cdr_update_task.fetch_single_cdr(
            call_id=call_id,
            call_uuid=call_uuid,
            cdr_config=cdr_config,
            vendor_type=vendor_type,
        )

    async def _handle_piopiy(
        self,
        call_id: str | None,
        call_uuid: str | None,
        cdr_config: dict[str, Any],
        vendor_type: str,
    ) -> dict[str, Any]:
        """Handle Piopiy via TalkoCDRUpdateTask (reconciliation polling only —
        live call outcomes normally arrive first via TalkoPiopiyWebhookHandler)."""
        self.__logger.debug("Using Piopiy handler via TalkoCDRUpdateTask")

        return await self.__cdr_update_task.fetch_single_cdr(
            call_id=call_id,
            call_uuid=call_uuid,
            cdr_config=cdr_config,
            vendor_type=vendor_type,
        )

    # Future vendor handlers can be added here like this:
    # async def _handle_acefone(self, call_id: str, cdr_config: Dict, vendor_type: str):
    #     return await self.acefone_task.fetch_single_cdr(...)
