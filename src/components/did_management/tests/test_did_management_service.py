from unittest.mock import ANY, AsyncMock, Mock

import pydantic
import pytest
from bson import ObjectId

from src.components.did_management.constants import TalkoDIDStatus
from src.components.did_management.dto import TalkoContract
from src.components.did_management.helpers import TalkoDidStatusUpdateHelper
from src.components.did_management.messages import PARTNER_CONFIG_NOT_FOUND
from src.components.did_management.repositories import TalkoDidRepository
from src.components.did_management.services import TalkoDidManagementService
from src.components.did_management.validator import TalkoDidValidator
from src.components.partner_config.repository import TalkoPartnerConfigRepository
from src.exceptions import TalkoResourceNotFound
from src.loggers.talko_service_logger import TalkoServiceLogger
from src.utils.datetime_util import TalkoDateTimeUtil


@pytest.fixture
def mock_did_repository():
    return Mock(spec=TalkoDidRepository)


@pytest.fixture
def mock_partner_config_repository():
    return Mock(spec=TalkoPartnerConfigRepository)


@pytest.fixture
def mock_logger():
    return Mock(spec=TalkoServiceLogger)


@pytest.fixture
def mock_datetime_util():
    m = Mock(spec=TalkoDateTimeUtil)
    m.get_current_time.return_value = 1_631_234_567_890
    return m


@pytest.fixture
def mock_validator():
    return Mock(spec=TalkoDidValidator)


@pytest.fixture
def did_management_service(
    mock_did_repository,
    mock_logger,
    mock_datetime_util,
    mock_validator,
    mock_partner_config_repository,
):
    return TalkoDidManagementService(
        did_repository=mock_did_repository,
        logger=mock_logger,
        datetime_util=mock_datetime_util,
        validator=mock_validator,
        partner_config_repository=mock_partner_config_repository,
    )


def _make_svc(logger=None, datetime_util=None):
    logger = logger or Mock(spec=TalkoServiceLogger)
    dt = datetime_util or Mock(spec=TalkoDateTimeUtil)
    dt.get_current_time.return_value = 1_234_567_890
    svc = TalkoDidManagementService(
        did_repository=AsyncMock(spec=TalkoDidRepository),
        logger=logger,
        datetime_util=dt,
        validator=Mock(spec=TalkoDidValidator),
        partner_config_repository=AsyncMock(spec=TalkoPartnerConfigRepository),
    )
    return svc, logger, dt


class TestAssignDid:
    @pytest.mark.asyncio
    async def test_assign_did_success(
        self,
        did_management_service,
        mock_did_repository,
        mock_logger,
        mock_datetime_util,
        mock_validator,
    ):
        did_number = "12345"
        partner_id = 1
        vendor_id = "507f1f77bcf86cd799439011"
        vendor_config_id = "507f1f77bcf86cd799439012"
        workspace_id = 100
        agent_id = 200

        vendor_id_obj = ObjectId(vendor_id)
        vendor_config_id_obj = ObjectId(vendor_config_id)
        ts = mock_datetime_util.get_current_time.return_value

        expected_did_data = {
            "workspace_id": workspace_id,
            "did_number": did_number,
            "partner_id": partner_id,
            "vendor_id": vendor_id_obj,
            "vendor_config_id": vendor_config_id_obj,
            "agent_id": agent_id,
            "assign_date": ts,
            "mapped_date": ts,
        }

        mock_validator.validate_did_assignment = AsyncMock(return_value=None)

        mock_did_repository.find_did_attendance = AsyncMock(return_value=None)
        mock_did_repository.insert_did_default_attendance = AsyncMock(
            return_value={
                **expected_did_data,
                "created_at": ANY,
                "updated_at": ANY,
                "status": TalkoDIDStatus.AVAILABLE.value,
                "status_changed_at": ANY,
                "cooldown_until": None,
                "spam_count": 0,
                "last_spam_detected_at": None,
                "is_active": True,
            }
        )

        mock_did_repository.insert_did_history = AsyncMock(return_value=None)

        await did_management_service.assign_did(
            workspace_id=workspace_id,
            did_number=did_number,
            partner_id=partner_id,
            vendor_id=vendor_id,
            vendor_config_id=vendor_config_id,
            agent_id=agent_id,
        )

        mock_validator.validate_did_assignment.assert_awaited_once()
        mock_validator.validate_did_assignment.assert_any_await(ANY)

        called_with = mock_validator.validate_did_assignment.await_args[0][0]
        assert called_with["did_number"] == did_number
        assert called_with["partner_id"] == partner_id
        assert called_with["vendor_id"] == vendor_id_obj
        assert called_with["vendor_config_id"] == vendor_config_id_obj
        assert called_with["workspace_id"] == workspace_id
        assert called_with["agent_id"] == agent_id
        assert called_with["assign_date"] == ts
        assert called_with["mapped_date"] == ts

        mock_did_repository.insert_did_default_attendance.assert_awaited_once()
        mock_did_repository.insert_did_history.assert_awaited_once()

        mock_logger.info.assert_any_call(f"DID {did_number} assigned successfully")
        mock_logger.error.assert_not_called()

    @pytest.mark.asyncio
    async def test_assign_did_already_exists(self, did_management_service, mock_did_repository, mock_logger):
        did_number = "12345"
        partner_id = 1
        vendor_id = "507f1f77bcf86cd799439011"
        vendor_config_id = "507f1f77bcf86cd799439012"
        existing = {
            "did_number": did_number,
            "partner_id": partner_id,
            "vendor_id": ObjectId(vendor_id),
        }
        mock_did_repository.find_did_attendance = AsyncMock(return_value=existing)

        with pytest.raises(ValueError, match="DID already exists"):
            await did_management_service.assign_did(100, did_number, partner_id, vendor_id, vendor_config_id)

        mock_logger.info.assert_any_call(
            f"DID {did_number} already assigned for vendor {vendor_id} and partner {partner_id}"
        )

    @pytest.mark.asyncio
    async def test_assign_did_failure(self, did_management_service, mock_did_repository, mock_logger):
        did_number = "12345"
        partner_id = 1
        vendor_id = "507f1f77bcf86cd799439011"
        vendor_config_id = "507f1f77bcf86cd799439012"
        mock_did_repository.find_did_attendance = AsyncMock(return_value=None)
        mock_did_repository.insert_did_default_attendance = AsyncMock(side_effect=Exception("Database error"))

        with pytest.raises(Exception, match="Database error"):
            await did_management_service.assign_did(100, did_number, partner_id, vendor_id, vendor_config_id)

        mock_logger.error.assert_called_with(f"Failed to assign DID {did_number}: Database error")


class TestUnassignDid:
    @pytest.mark.asyncio
    async def test_unassign_did_success(
        self,
        did_management_service,
        mock_did_repository,
        mock_logger,
        mock_datetime_util,
    ):
        did_number = "12345"
        partner_id = 1
        ts = mock_datetime_util.get_current_time.return_value
        updated = {"did_number": did_number, "partner_id": 0}
        mock_did_repository.update_did_values = AsyncMock(return_value=updated)
        mock_did_repository.update_did_history = AsyncMock(return_value={"unassign_date": ts})

        result = await did_management_service.unassign_did(did_number, partner_id)

        assert mock_did_repository.update_did_values.await_count == 1
        assert result == updated
        mock_did_repository.update_did_history.assert_awaited_once_with(
            did_number,
            partner_id,
            {"unassign_date": ts, "status": TalkoDIDStatus.AVAILABLE.value},
        )
        mock_logger.info.assert_any_call(f"DID {did_number} unassigned successfully (reset to available)")
        mock_logger.error.assert_not_called()

    @pytest.mark.asyncio
    async def test_unassign_did_not_found(self, did_management_service, mock_did_repository, mock_logger):
        did_number = "12345"
        partner_id = 1
        mock_did_repository.update_did_values = AsyncMock(return_value=None)

        with pytest.raises(
            TalkoResourceNotFound,
            match=f"DID {did_number} not found for partner {partner_id}",
        ):
            await did_management_service.unassign_did(did_number, partner_id)

        mock_logger.error.assert_called_with(
            f"Failed to unassign DID {did_number}: DID {did_number} not found for partner {partner_id}"
        )

    @pytest.mark.asyncio
    async def test_unassign_did_failure(self, did_management_service, mock_did_repository, mock_logger):
        did_number = "12345"
        partner_id = 1
        mock_did_repository.update_did_values = AsyncMock(side_effect=Exception("Database error"))

        with pytest.raises(Exception, match="Database error"):
            await did_management_service.unassign_did(did_number, partner_id)

        mock_logger.error.assert_called_with(f"Failed to unassign DID {did_number}: Database error")


class TestUpdateDidStatus:
    @pytest.mark.asyncio
    async def test_update_did_status_success(self, did_management_service, mock_logger):
        vendor_id = ObjectId()
        did_management_service.assign_did = AsyncMock(return_value={})
        did_management_service.unassign_did = AsyncMock(return_value={})

        await did_management_service.update_did_status(
            vendor_id, ["12345"], ["67890"], ["54321"], ["98765"], 1_631_234_567_890
        )

        did_management_service.assign_did.assert_awaited_once_with(0, "98765", 1, str(vendor_id))
        did_management_service.unassign_did.assert_awaited_once_with("54321", 1)
        mock_logger.info.assert_any_call(f"Starting update_did_status for vendor_id: {vendor_id}")
        mock_logger.info.assert_any_call(f"DID status updated successfully for vendor {vendor_id}")
        mock_logger.error.assert_not_called()

    @pytest.mark.asyncio
    async def test_update_did_status_failure(self, did_management_service, mock_logger):
        vendor_id = ObjectId()
        did_management_service.assign_did = AsyncMock(side_effect=Exception("Database error"))

        with pytest.raises(Exception, match="Database error"):
            await did_management_service.update_did_status(vendor_id, [], [], [], ["98765"], 1_631_234_567_890)

        mock_logger.error.assert_called_with(f"Failed to update DID status for vendor {vendor_id}: Database error")


class TestGetDids:
    @pytest.mark.asyncio
    async def test_get_assigned_dids_success(self, did_management_service, mock_did_repository, mock_logger):
        vendor_id = ObjectId()
        mock_did_repository.get_assigned_dids = AsyncMock(return_value=["12345"])
        result = await did_management_service.get_assigned_dids(vendor_id)
        mock_did_repository.get_assigned_dids.assert_awaited_with(vendor_id)
        assert result == ["12345"]
        mock_logger.error.assert_not_called()

    @pytest.mark.asyncio
    async def test_get_assigned_dids_failure(self, did_management_service, mock_did_repository, mock_logger):
        """Covers lines 235-241."""
        vendor_id = ObjectId()
        mock_did_repository.get_assigned_dids = AsyncMock(side_effect=Exception("DB error"))

        with pytest.raises(Exception, match="DB error"):
            await did_management_service.get_assigned_dids(vendor_id)

        mock_logger.error.assert_called_with(f"Failed to retrieve assigned DIDs for vendor {vendor_id}: DB error")

    @pytest.mark.asyncio
    async def test_get_available_dids_success(self, did_management_service, mock_did_repository, mock_logger):
        vendor_id = ObjectId()
        mock_did_repository.get_available_dids = AsyncMock(return_value=["12345"])
        result = await did_management_service.get_available_dids(vendor_id)
        mock_did_repository.get_available_dids.assert_awaited_with(vendor_id, None)
        assert result == ["12345"]
        mock_logger.error.assert_not_called()

    @pytest.mark.asyncio
    async def test_get_available_dids_failure(self, did_management_service, mock_did_repository, mock_logger):
        """Covers lines 263-269."""
        vendor_id = ObjectId()
        mock_did_repository.get_available_dids = AsyncMock(side_effect=Exception("DB error"))

        with pytest.raises(Exception, match="DB error"):
            await did_management_service.get_available_dids(vendor_id)

        mock_logger.error.assert_called_with(f"Failed to retrieve available DIDs for vendor {vendor_id}: DB error")


class TestUpdateDid:
    _did = "12345"
    _vid = "507f1f77bcf86cd799439011"
    _vcid = "507f1f77bcf86cd799439012"

    @pytest.mark.asyncio
    async def test_update_did_success(
        self,
        did_management_service,
        mock_did_repository,
        mock_logger,
        mock_datetime_util,
    ):
        """
        FIX A: the service logs:
          "Starting update_did for did_number: {}, partner_id: {}, vendor_id: {}, ..."
        not "Updating DID … for partner … and vendor …".

        existing_did.partner_id=None triggers partner_id + assign_date insertion.
        update_data is non-empty so updated_at is added. status=MAPPED always appended.
        """
        did_number = self._did
        vendor_id = self._vid
        vendor_id_obj = ObjectId(vendor_id)
        vendor_config_id_obj = ObjectId(self._vcid)
        partner_id = 1
        workspace_id = 100
        agent_id = 200
        ts = mock_datetime_util.get_current_time.return_value

        existing_did = {
            "did_number": did_number,
            "vendor_id": vendor_id_obj,
            "partner_id": None,
            "assign_date": None,
            "workspace_id": None,
            "agent_id": None,
        }
        expected_update_data = {
            "workspace_id": workspace_id,
            "agent_id": agent_id,
            "mapped_date": ts,
            "partner_id": partner_id,
            "assign_date": ts,
            "updated_at": ts,
            "status": TalkoDIDStatus.MAPPED.value,
        }
        updated_did = {**existing_did, **expected_update_data}
        history_data = {
            "did_number": did_number,
            "partner_id": partner_id,
            "vendor_id": vendor_id_obj,
            "vendor_config_id": vendor_config_id_obj,
            "agent_id": agent_id,
            "assign_date": ANY,
            "workspace_id": workspace_id,
            "created_at": ANY,
            "updated_at": ANY,
            "unassign_date": None,
        }
        mock_did_repository.find_did_by_did_number_and_vendor_id = AsyncMock(return_value=existing_did)
        mock_did_repository.update_did_attendance = AsyncMock(return_value=updated_did)
        mock_did_repository.insert_did_history = AsyncMock(return_value=None)

        result = await did_management_service.update_did(
            did_number,
            vendor_id,
            partner_id,
            workspace_id,
            agent_id,
            vendor_config_id=vendor_config_id_obj,
        )

        mock_did_repository.update_did_attendance.assert_awaited_with(did_number, partner_id, expected_update_data)
        mock_did_repository.insert_did_history.assert_awaited_with(history_data)
        assert result == updated_did
        mock_logger.info.assert_any_call(
            f"Starting update_did for did_number: {did_number}, partner_id: {partner_id}, vendor_id: {vendor_id}, "
            f"workspace_id: {workspace_id}, agent_id: {agent_id}"
        )
        mock_logger.info.assert_any_call(f"DID {did_number} updated successfully")
        mock_logger.error.assert_not_called()

    @pytest.mark.asyncio
    async def test_update_did_not_found(self, did_management_service, mock_did_repository, mock_logger):
        did_number = self._did
        vendor_id = self._vid
        mock_did_repository.find_did_by_did_number_and_vendor_id = AsyncMock(return_value=None)

        with pytest.raises(TalkoResourceNotFound):
            await did_management_service.update_did(did_number, vendor_id, 1)

        mock_logger.error.assert_called_with(
            f"Failed to update DID {did_number}: DID {did_number} not found for the specified vendor"
        )

    @pytest.mark.asyncio
    async def test_update_did_no_updates(
        self,
        did_management_service,
        mock_did_repository,
        mock_logger,
        mock_datetime_util,
    ):
        did_number = self._did
        vendor_id = self._vid
        vendor_id_obj = ObjectId(vendor_id)
        vendor_config_id_obj = ObjectId(self._vcid)
        partner_id = 1
        ts = mock_datetime_util.get_current_time.return_value

        existing_did = {
            "did_number": did_number,
            "vendor_id": vendor_id_obj,
            "partner_id": partner_id,
            "assign_date": ts,
            "workspace_id": None,
            "agent_id": None,
        }
        expected_update_data = {"status": TalkoDIDStatus.MAPPED.value}
        updated_did = {**existing_did, **expected_update_data}

        mock_did_repository.find_did_by_did_number_and_vendor_id = AsyncMock(return_value=existing_did)
        mock_did_repository.update_did_attendance = AsyncMock(return_value=updated_did)
        mock_did_repository.insert_did_history = AsyncMock(return_value=None)

        result = await did_management_service.update_did(
            did_number,
            vendor_id,
            partner_id,
            vendor_config_id=vendor_config_id_obj,
        )

        mock_did_repository.update_did_attendance.assert_awaited_with(did_number, partner_id, expected_update_data)
        assert result == updated_did
        mock_logger.error.assert_not_called()

    @pytest.mark.asyncio
    async def test_update_did_no_updates_empty_update_data(
        self,
        did_management_service,
        mock_did_repository,
        mock_logger,
        mock_datetime_util,
    ):
        did_number = self._did
        vendor_id = self._vid
        vendor_id_obj = ObjectId(vendor_id)
        vendor_config_id_obj = ObjectId(self._vcid)
        partner_id = 1
        ts = mock_datetime_util.get_current_time.return_value

        existing_did = {
            "did_number": did_number,
            "vendor_id": vendor_id_obj,
            "partner_id": partner_id,
            "assign_date": ts,
            "updated_at": ts,
            "workspace_id": None,
            "agent_id": None,
        }
        expected_update_data = {"status": TalkoDIDStatus.MAPPED.value}
        updated_did = {**existing_did, **expected_update_data}

        mock_did_repository.find_did_by_did_number_and_vendor_id = AsyncMock(return_value=existing_did)
        mock_did_repository.update_did_attendance = AsyncMock(return_value=updated_did)
        mock_did_repository.insert_did_history = AsyncMock(return_value=None)

        result = await did_management_service.update_did(
            did_number,
            vendor_id,
            partner_id,
            vendor_config_id=vendor_config_id_obj,
        )

        mock_did_repository.update_did_attendance.assert_awaited_with(did_number, partner_id, expected_update_data)
        assert result == updated_did
        mock_logger.error.assert_not_called()

    @pytest.mark.asyncio
    async def test_update_did_failed_update(
        self,
        did_management_service,
        mock_did_repository,
        mock_logger,
        mock_datetime_util,
    ):
        did_number = self._did
        vendor_id = self._vid
        vendor_id_obj = ObjectId(vendor_id)
        partner_id = 1
        workspace_id = 100
        ts = mock_datetime_util.get_current_time.return_value

        existing_did = {
            "did_number": did_number,
            "vendor_id": vendor_id_obj,
            "partner_id": partner_id,
            "assign_date": ts,
            "workspace_id": None,
            "agent_id": None,
        }
        expected_update_data = {
            "workspace_id": workspace_id,
            "updated_at": ts,
            "status": TalkoDIDStatus.MAPPED.value,
        }
        mock_did_repository.find_did_by_did_number_and_vendor_id = AsyncMock(return_value=existing_did)
        mock_did_repository.update_did_attendance = AsyncMock(return_value=None)

        with pytest.raises(TalkoResourceNotFound, match=f"Failed to update DID {did_number}"):
            await did_management_service.update_did(did_number, vendor_id, partner_id, workspace_id=workspace_id)

        mock_did_repository.update_did_attendance.assert_awaited_with(did_number, partner_id, expected_update_data)
        mock_logger.error.assert_called_with(f"Failed to update DID {did_number}: Failed to update DID {did_number}")

    @pytest.mark.asyncio
    async def test_update_did_failure(self, did_management_service, mock_did_repository, mock_logger):
        did_number = self._did
        vendor_id = self._vid
        vendor_id_obj = ObjectId(vendor_id)
        existing_did = {
            "did_number": did_number,
            "vendor_id": vendor_id_obj,
            "partner_id": 1,
            "assign_date": None,
            "workspace_id": None,
            "agent_id": None,
        }
        mock_did_repository.find_did_by_did_number_and_vendor_id = AsyncMock(return_value=existing_did)
        mock_did_repository.update_did_attendance = AsyncMock(side_effect=Exception("Database error"))

        with pytest.raises(Exception, match="Database error"):
            await did_management_service.update_did(did_number, vendor_id, 1)

        mock_logger.error.assert_called_with(f"Failed to update DID {did_number}: Database error")


class TestGetDidsByPartner:
    _vid = "507f1f77bcf86cd799439011"

    @pytest.mark.asyncio
    async def test_get_dids_by_partner_and_vendor_success(
        self, did_management_service, mock_did_repository, mock_logger
    ):
        mock_did_repository.get_dids_by_partner_and_vendor = AsyncMock(return_value=["12345"])
        result = await did_management_service.get_dids_by_partner_and_vendor(1, self._vid)
        mock_did_repository.get_dids_by_partner_and_vendor.assert_awaited_with(1, ObjectId(self._vid))
        assert result == ["12345"]
        mock_logger.error.assert_not_called()

    @pytest.mark.asyncio
    async def test_get_dids_by_partner_and_vendor_failure(
        self, did_management_service, mock_did_repository, mock_logger
    ):
        """Covers lines 422-428."""
        mock_did_repository.get_dids_by_partner_and_vendor = AsyncMock(side_effect=Exception("DB error"))
        with pytest.raises(Exception, match="DB error"):
            await did_management_service.get_dids_by_partner_and_vendor(1, self._vid)
        mock_logger.error.assert_called_once()
        assert "DB error" in mock_logger.error.call_args[0][0]

    @pytest.mark.asyncio
    async def test_get_dids_by_partner_workspace_success(
        self, did_management_service, mock_did_repository, mock_logger
    ):
        mock_did_repository.get_dids_by_partner_workspace_and_vendor = AsyncMock(return_value=["12345"])
        result = await did_management_service.get_dids_by_partner_workspace_and_vendor(1, 100, self._vid)
        mock_did_repository.get_dids_by_partner_workspace_and_vendor.assert_awaited_with(
            1, 100, ObjectId(self._vid), None
        )
        assert result == ["12345"]

    @pytest.mark.asyncio
    async def test_get_dids_by_partner_workspace_failure(
        self, did_management_service, mock_did_repository, mock_logger
    ):
        """Covers lines 456-462."""
        mock_did_repository.get_dids_by_partner_workspace_and_vendor = AsyncMock(side_effect=Exception("DB error"))
        with pytest.raises(Exception, match="DB error"):
            await did_management_service.get_dids_by_partner_workspace_and_vendor(1, 100, self._vid)
        mock_logger.error.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_dids_by_partner_agent_workspace_success(
        self, did_management_service, mock_did_repository, mock_logger
    ):
        mock_did_repository.get_dids_by_partner_agent_workspace_and_vendor = AsyncMock(return_value=["12345"])
        result = await did_management_service.get_dids_by_partner_agent_workspace_and_vendor(1, 200, 100, self._vid)
        mock_did_repository.get_dids_by_partner_agent_workspace_and_vendor.assert_awaited_with(
            1, 200, 100, ObjectId(self._vid)
        )
        assert result == ["12345"]

    @pytest.mark.asyncio
    async def test_get_dids_by_partner_agent_workspace_failure(
        self, did_management_service, mock_did_repository, mock_logger
    ):
        """Covers lines 468-486."""
        mock_did_repository.get_dids_by_partner_agent_workspace_and_vendor = AsyncMock(
            side_effect=Exception("DB error")
        )
        with pytest.raises(Exception, match="DB error"):
            await did_management_service.get_dids_by_partner_agent_workspace_and_vendor(1, 200, 100, self._vid)
        mock_logger.error.assert_called_once()


class TestGetDidsByNumber:
    @pytest.mark.asyncio
    async def test_success(self, did_management_service, mock_did_repository, mock_logger):
        number = "+919876543210"
        doc = {"did_number": number}
        mock_did_repository.get_did_by_number = AsyncMock(return_value=doc)

        result = await did_management_service.get_dids_by_number(number)

        mock_did_repository.get_did_by_number.assert_awaited_once_with(number)
        assert result == doc
        mock_logger.error.assert_not_called()

    @pytest.mark.asyncio
    async def test_failure(self, did_management_service, mock_did_repository, mock_logger):
        """Covers get_dids_by_number exception path."""
        number = "+919876543210"
        mock_did_repository.get_did_by_number = AsyncMock(side_effect=Exception("DB error"))

        with pytest.raises(Exception, match="DB error"):
            await did_management_service.get_dids_by_number(number)

        mock_logger.error.assert_called_with(f"Failed to retrieve DIDs for call_to_number {number}: DB error")


@pytest.mark.asyncio
class TestGetDidsByWorkspace:
    async def test_success(self, did_management_service, mock_did_repository, mock_logger):
        vendor_id = ObjectId()
        mock_did_repository.get_dids_by_workspace = AsyncMock(
            return_value=[
                {
                    "_id": ObjectId(),
                    "did_number": "12345",
                    "workspace_id": 123,
                    "vendor_id": vendor_id,
                    "partner_id": 1,
                    "agent_id": 42,
                }
            ]
        )
        result = await did_management_service.get_dids_by_workspace(123)
        assert len(result) == 1
        assert isinstance(result[0], TalkoContract.DIDResponse)
        assert result[0].did_number == "12345"
        assert isinstance(result[0].vendor_id, str)
        mock_logger.error.assert_not_called()

    async def test_empty(self, did_management_service, mock_did_repository):
        mock_did_repository.get_dids_by_workspace = AsyncMock(return_value=[])
        assert await did_management_service.get_dids_by_workspace(999) == []

    async def test_exception(self, did_management_service, mock_did_repository, mock_logger):
        sb_id = 789
        mock_did_repository.get_dids_by_workspace = AsyncMock(side_effect=Exception("DB fail"))
        with pytest.raises(Exception, match="DB fail"):
            await did_management_service.get_dids_by_workspace(sb_id)
        mock_logger.error.assert_called_once()
        assert f"Error fetching DIDs for workspace {sb_id}" in mock_logger.error.call_args[0][0]


class TestExtractSeriesKey:
    def test_exactly_10_digits(self, did_management_service, mock_logger):
        assert did_management_service.extract_series_key("9876543210") == "98"
        mock_logger.debug.assert_called_with("Length of did_number : 9876543210 is 10")

    def test_more_than_10_with_plus(self, did_management_service, mock_logger):
        did = "+919876543210"
        assert did_management_service.extract_series_key(did) == "98"
        mock_logger.debug.assert_called_with(f"Length of did_number : {did} is > 10 and it contains + in the starting")

    def test_more_than_10_without_plus(self, did_management_service, mock_logger):
        did = "919876543210"
        assert did_management_service.extract_series_key(did) == "98"
        mock_logger.debug.assert_called_with(
            f"Length of did_number : {did} is > 10 and it does not contains + in the starting"
        )

    def test_short_number_fallback(self, did_management_service, mock_logger):
        assert did_management_service.extract_series_key("1234") == "34"
        mock_logger.debug.assert_called_with("Returning to Fallback case in extract series key")

    def test_very_short_fallback_empty(self, did_management_service, mock_logger):
        """Covers 604-607: fallback path returns empty string for len < 4."""
        assert did_management_service.extract_series_key("12") == ""
        mock_logger.debug.assert_called_with("Returning to Fallback case in extract series key")

    def test_plus_with_hyphen(self, did_management_service, mock_logger):
        did = "+91-9876543210"
        result = did_management_service.extract_series_key(did)
        assert result == "-9"


@pytest.mark.asyncio
class TestGetDidsAvailableForAssignment:
    async def test_success(self, did_management_service, mock_did_repository, mock_logger):
        vendor_id = ObjectId()
        did_management_service._TalkoDidManagementService__partner_config_repository.find_partner_config_by_partner_id = AsyncMock(
            return_value={"vendor_id": str(vendor_id)}
        )
        did_management_service.get_available_dids = AsyncMock(return_value=["12345", "67890"])
        mock_did_repository.get_details_by_dids = AsyncMock(
            return_value=[
                {"did_number": "12345", "instance_id": "inst1"},
                {"did_number": "67890", "instance_id": "inst2"},
            ]
        )
        did_management_service._TalkoDidManagementService__did_repository = mock_did_repository

        result = await did_management_service.get_dids_available_for_assignment(1)

        assert isinstance(result, list) and len(result) > 0
        for sr in result:
            assert isinstance(sr, TalkoContract.DIDSeriesResponse)
            assert sr.count == len(sr.dids)
        mock_logger.info.assert_any_call("Successfully grouped and retrieved DIDs for partner_id: 1")

    async def test_no_dids(self, did_management_service):
        did_management_service._TalkoDidManagementService__partner_config_repository.find_partner_config_by_partner_id = AsyncMock(
            return_value={"vendor_id": str(ObjectId())}
        )
        did_management_service.get_available_dids = AsyncMock(return_value=[])
        assert await did_management_service.get_dids_available_for_assignment(2) == []

    async def test_no_partner_config_raises(self, did_management_service, mock_logger):
        """Covers 604-607: ValueError re-raised with correct log."""
        did_management_service._TalkoDidManagementService__partner_config_repository.find_partner_config_by_partner_id = AsyncMock(
            return_value=None
        )
        with pytest.raises(ValueError, match=PARTNER_CONFIG_NOT_FOUND):
            await did_management_service.get_dids_available_for_assignment(99)

        mock_logger.error.assert_any_call(
            f"Error in retrieving free DIDs: PartnerConfig not found: {PARTNER_CONFIG_NOT_FOUND}"
        )

    async def test_repo_exception(self, did_management_service, mock_logger):
        did_management_service._TalkoDidManagementService__partner_config_repository.find_partner_config_by_partner_id = AsyncMock(
            side_effect=Exception("DB failure")
        )
        with pytest.raises(Exception, match="DB failure"):
            await did_management_service.get_dids_available_for_assignment(4)
        mock_logger.error.assert_called_once()


@pytest.mark.asyncio
class TestAssignDidsAvailableForAssignment:
    _vid = "507f1f77bcf86cd799439011"

    def _config(self, *, rr=False, sb=False, am=False):
        return {
            "vendor_id": self._vid,
            "vendor_config_id": str(ObjectId()),
            "enable_round_robin": rr,
            "enable_workspace": sb,
            "enable_agent_mapping": am,
        }

    async def test_round_robin_success(self, did_management_service, mock_logger):
        did_management_service._TalkoDidManagementService__partner_config_repository.find_partner_config_by_partner_id = AsyncMock(
            return_value=self._config(rr=True)
        )
        did_management_service.update_did = AsyncMock()
        data = TalkoContract.AssignDIDToPartner(dids_for_round_robin=["123", "456"])

        result = await did_management_service.assign_dids_available_for_assignment(1, data)

        assert result == {"message": "Successfully assigned DIDs to the Partner"}
        assert did_management_service.update_did.await_count == 2
        mock_logger.info.assert_any_call("Successfully grouped and assigned DIDs for partner_id: 1")

    async def test_workspace_success(self, did_management_service):
        did_management_service._TalkoDidManagementService__partner_config_repository.find_partner_config_by_partner_id = AsyncMock(
            return_value=self._config(sb=True)
        )
        did_management_service.update_did = AsyncMock()
        data = TalkoContract.AssignDIDToPartner(
            dids_for_workspace=[TalkoContract.WorkspaceDIDMapping(workspace_id=100, did_numbers=["123", "456"])]
        )
        result = await did_management_service.assign_dids_available_for_assignment(2, data)
        assert result == {"message": "Successfully assigned DIDs to the Partner"}
        assert did_management_service.update_did.await_count == 2

    async def test_agent_mapping_success(self, did_management_service):
        vcid = str(ObjectId())
        cfg = {**self._config(am=True), "vendor_config_id": vcid}
        did_management_service._TalkoDidManagementService__partner_config_repository.find_partner_config_by_partner_id = AsyncMock(
            return_value=cfg
        )
        did_management_service.update_did = AsyncMock()
        data = TalkoContract.AssignDIDToPartner(dids_for_agent_mapping=[{"agent_id": "1", "did_number": "123"}])

        result = await did_management_service.assign_dids_available_for_assignment(3, data)

        assert result == {"message": "Successfully assigned DIDs to the Partner"}
        did_management_service.update_did.assert_awaited_once_with(
            did_number="123",
            vendor_id=self._vid,
            partner_id=3,
            workspace_id=None,
            agent_id=1,
            vendor_config_id=ObjectId(vcid),
        )

    async def test_no_criteria_returns_bad_request(self, did_management_service):
        """Covers all enable_* False → raises ValueError (400 at controller)."""
        did_management_service._TalkoDidManagementService__partner_config_repository.find_partner_config_by_partner_id = AsyncMock(
            return_value=self._config()
        )
        with pytest.raises(ValueError, match="Missing DID Assignment Criteria"):
            await did_management_service.assign_dids_available_for_assignment(1, TalkoContract.AssignDIDToPartner())

    async def test_missing_partner_config(self, did_management_service, mock_logger):
        did_management_service._TalkoDidManagementService__partner_config_repository.find_partner_config_by_partner_id = AsyncMock(
            return_value=None
        )
        with pytest.raises(ValueError, match=PARTNER_CONFIG_NOT_FOUND):
            await did_management_service.assign_dids_available_for_assignment(
                4, TalkoContract.AssignDIDToPartner(dids_for_round_robin=["123"])
            )
        mock_logger.error.assert_called_with("PartnerConfig not found: No partner config available")

    async def test_round_robin_empty_dids_raises(self, did_management_service):
        """Covers 780: _assign_round_robin raises TypeError (TalkoBadRequestResponse not BaseException)."""
        did_management_service._TalkoDidManagementService__partner_config_repository.find_partner_config_by_partner_id = AsyncMock(
            return_value=self._config(rr=True)
        )
        with pytest.raises(Exception):
            await did_management_service.assign_dids_available_for_assignment(
                5, TalkoContract.AssignDIDToPartner(dids_for_round_robin=[])
            )

    async def test_workspace_empty_dids_raises(self, did_management_service):
        """Service-board empty list path."""
        did_management_service._TalkoDidManagementService__partner_config_repository.find_partner_config_by_partner_id = AsyncMock(
            return_value=self._config(sb=True)
        )
        with pytest.raises(Exception):
            await did_management_service.assign_dids_available_for_assignment(
                5, TalkoContract.AssignDIDToPartner(dids_for_workspace=[])
            )

    async def test_agent_mapping_empty_dids_raises(self, did_management_service):
        """Covers 804: agent mapping empty list."""
        did_management_service._TalkoDidManagementService__partner_config_repository.find_partner_config_by_partner_id = AsyncMock(
            return_value=self._config(am=True)
        )
        with pytest.raises(Exception):
            await did_management_service.assign_dids_available_for_assignment(
                5, TalkoContract.AssignDIDToPartner(dids_for_agent_mapping=[])
            )

    async def test_repo_exception(self, did_management_service, mock_logger):
        did_management_service._TalkoDidManagementService__partner_config_repository.find_partner_config_by_partner_id = AsyncMock(
            side_effect=Exception("DB error")
        )
        with pytest.raises(Exception, match="DB error"):
            await did_management_service.assign_dids_available_for_assignment(
                6, TalkoContract.AssignDIDToPartner(dids_for_round_robin=["123"])
            )
        mock_logger.error.assert_called_once()


@pytest.mark.asyncio
class TestUnassignDidsForPartner:
    async def test_success(self):
        svc, logger, dt = _make_svc()
        svc._TalkoDidManagementService__partner_config_repository.find_partner_config_by_partner_id = AsyncMock(
            return_value={"vendor_id": "507f1f77bcf86cd799439011"}
        )
        svc._TalkoDidManagementService__did_repository.unassign_did_to_partner = AsyncMock(return_value=True)
        svc._TalkoDidManagementService__did_repository.update_did_history = AsyncMock(return_value={})

        result = await svc.unassign_dids_for_partner(1, ["12345", "67890"])

        assert result == {"message": "Successfully unassigned DIDs to the Partner"}
        logger.info.assert_any_call("Unassign DID Numbers(Service)=> Received partner_id: 1")
        logger.info.assert_any_call("Unassign DID Numbers(Service)=> Successfully unassigned DIDs for partner_id: 1")
        for did in ["12345", "67890"]:
            svc._TalkoDidManagementService__did_repository.unassign_did_to_partner.assert_any_await(did, 1)
            svc._TalkoDidManagementService__did_repository.update_did_history.assert_any_await(
                did, 1, {"unassign_date": 1_234_567_890}
            )

    async def test_missing_partner_config(self):
        svc, logger, _ = _make_svc()
        svc._TalkoDidManagementService__partner_config_repository.find_partner_config_by_partner_id = AsyncMock(
            return_value=None
        )
        with pytest.raises(ValueError, match=PARTNER_CONFIG_NOT_FOUND):
            await svc.unassign_dids_for_partner(1, ["12345"])
        logger.error.assert_called_with(
            f"Error in unassigning DIDs: PartnerConfig not found: {PARTNER_CONFIG_NOT_FOUND}"
        )

    async def test_repo_exception_mid_loop(self):
        """Covers line 731 — exception raised inside the DID loop."""
        svc, logger, _ = _make_svc()
        svc._TalkoDidManagementService__partner_config_repository.find_partner_config_by_partner_id = AsyncMock(
            return_value={"vendor_id": "507f1f77bcf86cd799439011"}
        )
        svc._TalkoDidManagementService__did_repository.unassign_did_to_partner = AsyncMock(
            side_effect=Exception("DB error")
        )
        with pytest.raises(Exception, match="DB error"):
            await svc.unassign_dids_for_partner(1, ["12345"])
        logger.error.assert_called_once()


@pytest.mark.asyncio
class TestApplyDidStatusUpdate:
    def _doc(self, status=None):
        return {
            "did_number": "12345",
            "status": status or TalkoDIDStatus.AVAILABLE.value,
            "partner_id": 1,
        }

    @pytest.mark.asyncio
    async def test_set_available(self, did_management_service, mock_did_repository, mock_logger):
        doc = {
            "did_number": "12345",
            "status": TalkoDIDStatus.MAPPED.value,
            "partner_id": 1,
        }
        updated_doc = {**doc, "status": TalkoDIDStatus.AVAILABLE.value}

        mock_did_repository.get_did_by_number = AsyncMock(return_value=doc)
        mock_did_repository.update_did_status = AsyncMock(return_value=updated_doc)

        payload = TalkoContract.AdminDIDAction(action="set_available", did_numbers=["12345"])
        result = await did_management_service.apply_did_status_update(1, payload)

        assert result["summary"]["total"] == 1
        assert result["summary"]["succeeded"] == 1
        assert result["summary"]["failed"] == 0
        assert result["results"][0]["success"] is True
        assert result["results"][0]["status"] == "updated"
        mock_did_repository.update_did_status.assert_awaited_once()
        mock_logger.warning.assert_not_called()

    @pytest.mark.asyncio
    async def test_set_mapped(self, did_management_service, mock_did_repository, mock_logger):
        doc = {
            "did_number": "12345",
            "status": TalkoDIDStatus.AVAILABLE.value,
            "partner_id": 1,
        }
        updated_doc = {**doc, "status": TalkoDIDStatus.MAPPED.value}

        mock_did_repository.get_did_by_number = AsyncMock(return_value=doc)
        mock_did_repository.update_did_status = AsyncMock(return_value=updated_doc)

        payload = TalkoContract.AdminDIDAction(action="set_mapped", did_numbers=["12345"])
        result = await did_management_service.apply_did_status_update(1, payload)

        assert result["summary"]["total"] == 1
        assert result["summary"]["succeeded"] == 1
        assert result["summary"]["failed"] == 0
        assert result["results"][0]["success"] is True
        assert result["results"][0]["status"] == "updated"
        mock_did_repository.update_did_status.assert_awaited_once()
        mock_logger.warning.assert_not_called()

    @pytest.mark.asyncio
    async def test_mark_spammed(self, did_management_service, mock_did_repository, mock_logger):
        doc = {
            "did_number": "12345",
            "status": TalkoDIDStatus.MAPPED.value,
            "partner_id": 1,
        }

        mock_did_repository.get_did_by_number = AsyncMock(return_value=doc)
        mock_did_repository.update_did_status = AsyncMock(return_value=doc)
        mock_did_repository.increment_spam_count = AsyncMock(return_value=True)

        payload = TalkoContract.AdminDIDAction(action="mark_cooling_period", did_numbers=["12345"])
        result = await did_management_service.apply_did_status_update(1, payload)

        assert result["summary"]["total"] == 1
        assert result["summary"]["succeeded"] == 1
        assert result["summary"]["failed"] == 0
        assert result["results"][0]["success"] is True
        assert result["results"][0]["status"] == "updated"
        mock_did_repository.update_did_status.assert_awaited_once()
        mock_did_repository.increment_spam_count.assert_awaited_once_with("12345")

    async def test_did_not_found(self, did_management_service, mock_did_repository, mock_logger):
        mock_did_repository.get_did_by_number = AsyncMock(return_value=None)

        payload = TalkoContract.AdminDIDAction(action="set_available", did_numbers=["99999"])
        result = await did_management_service.apply_did_status_update(1, payload)

        assert result["summary"]["total"] == 1
        assert result["summary"]["succeeded"] == 0
        assert result["summary"]["failed"] == 1
        assert result["results"][0]["success"] is False
        assert result["results"][0]["status"] == "skipped"
        assert result["results"][0]["error"]["code"] == "DID_NOT_FOUND"
        mock_did_repository.update_did_status.assert_not_called()
        mock_logger.warning.assert_any_call("Validation failed for DID {}: {}".format("99999", result["results"][0]))

    async def test_cooling_period_blocked(self, did_management_service, mock_did_repository, mock_logger):
        mock_did_repository.get_did_by_number = AsyncMock(return_value=self._doc(TalkoDIDStatus.COOLING_PERIOD.value))

        payload = TalkoContract.AdminDIDAction(action="set_mapped", did_numbers=["12345"])
        result = await did_management_service.apply_did_status_update(1, payload)

        assert result["summary"]["total"] == 1
        assert result["summary"]["succeeded"] == 0
        assert result["summary"]["failed"] == 1
        assert result["results"][0]["success"] is False
        assert result["results"][0]["status"] == "skipped"
        assert result["results"][0]["error"]["code"] == "COOLING_PERIOD_ACTIVE"
        assert result["results"][0]["error"]["message"] == "Cannot modify during active Cooling Period"
        mock_did_repository.update_did_status.assert_not_called()
        mock_logger.warning.assert_any_call("Validation failed for DID {}: {}".format("12345", result["results"][0]))

    @pytest.mark.asyncio
    async def test_invalid_action_rejected_by_validation(
        self, did_management_service, mock_did_repository, mock_logger
    ):
        with pytest.raises(pydantic.ValidationError) as exc_info:
            TalkoContract.AdminDIDAction(action="invalid_action", did_numbers=["12345"])

        err = exc_info.value.errors()[0]
        assert err["loc"] == ("action",)
        assert "literal_error" in err["type"]
        assert "set_available" in str(exc_info.value)
        assert "set_mapped" in str(exc_info.value)
        assert "mark_cooling_period" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_with_workspace_id(self, did_management_service, mock_did_repository, mock_logger):
        doc = {
            "did_number": "12345",
            "status": TalkoDIDStatus.AVAILABLE.value,
            "partner_id": 1,
        }
        updated_doc = {**doc, "status": TalkoDIDStatus.MAPPED.value, "workspace_id": 100}

        mock_did_repository.get_did_by_number = AsyncMock(return_value=doc)
        mock_did_repository.update_did_status = AsyncMock(return_value=updated_doc)

        payload = TalkoContract.AdminDIDAction(action="set_mapped", did_numbers=["12345"], workspace_id=100)
        result = await did_management_service.apply_did_status_update(1, payload)

        assert result["summary"]["total"] == 1
        assert result["summary"]["succeeded"] == 1
        assert result["summary"]["failed"] == 0
        assert result["results"][0]["success"] is True
        mock_did_repository.update_did_status.assert_awaited_once()

    async def test_multiple_dids_mixed(self, did_management_service, mock_did_repository):
        """One found (available→mapped), one not found → mixed summary."""
        found_doc = {
            "did_number": "11111",
            "status": TalkoDIDStatus.AVAILABLE.value,  # valid status for set_mapped
            "partner_id": 1,
        }
        mock_did_repository.get_did_by_number = AsyncMock(side_effect=[found_doc, None])
        mock_did_repository.update_did_status = AsyncMock(
            return_value={**found_doc, "status": TalkoDIDStatus.MAPPED.value}
        )

        payload = TalkoContract.AdminDIDAction(action="set_mapped", did_numbers=["11111", "22222"])
        result = await did_management_service.apply_did_status_update(1, payload)

        assert result["summary"]["total"] == 2
        assert result["summary"]["succeeded"] == 1
        assert result["summary"]["failed"] == 1
        assert len(result["results"]) == 2

        success_results = [r for r in result["results"] if r["success"]]
        failed_results = [r for r in result["results"] if not r["success"]]
        assert len(success_results) == 1
        assert len(failed_results) == 1
        assert failed_results[0]["error"]["code"] == "DID_NOT_FOUND"

    async def test_handler_raises_value_error(self, did_management_service, mock_did_repository):
        """ValueError from handler is caught, appended to results as error."""
        mock_did_repository.get_did_by_number = AsyncMock(return_value=self._doc("available"))
        mock_did_repository.update_did_status = AsyncMock(side_effect=ValueError("VALIDATION_ERROR|bad value"))

        payload = TalkoContract.AdminDIDAction(action="set_available", did_numbers=["12345"])
        result = await did_management_service.apply_did_status_update(1, payload)

        assert result["summary"]["total"] == 1
        assert result["summary"]["succeeded"] == 0
        assert result["summary"]["failed"] == 1
        assert result["results"][0]["success"] is False
        assert result["results"][0]["status"] == "skipped"
        assert result["results"][0]["error"]["code"] == "INVALID_TRANSITION"

    async def test_all_dids_fail(self, did_management_service, mock_did_repository):
        """All DIDs in cooling period → summary shows all failed."""
        mock_did_repository.get_did_by_number = AsyncMock(
            side_effect=[
                self._doc(TalkoDIDStatus.COOLING_PERIOD.value),
                self._doc(TalkoDIDStatus.COOLING_PERIOD.value),
            ]
        )

        payload = TalkoContract.AdminDIDAction(action="set_mapped", did_numbers=["11111", "22222"])
        result = await did_management_service.apply_did_status_update(1, payload)

        assert result["summary"]["total"] == 2
        assert result["summary"]["succeeded"] == 0
        assert result["summary"]["failed"] == 2
        for r in result["results"]:
            assert r["success"] is False
            assert r["error"]["code"] == "COOLING_PERIOD_ACTIVE"

    async def test_error_result_structure(self, did_management_service, mock_did_repository):
        """Verify full error result shape matches contract."""
        mock_did_repository.get_did_by_number = AsyncMock(return_value=None)

        payload = TalkoContract.AdminDIDAction(action="set_available", did_numbers=["99999"])
        result = await did_management_service.apply_did_status_update(1, payload)

        error_result = result["results"][0]
        assert "did_number" in error_result
        assert "success" in error_result
        assert "status" in error_result
        assert "error" in error_result
        assert "code" in error_result["error"]
        assert "message" in error_result["error"]
        assert error_result["did_number"] == "99999"
        assert error_result["success"] is False
        assert error_result["status"] == "skipped"

    async def test_process_single_did_invalid_action_not_in_handlers(self, did_management_service, mock_did_repository):
        """
        ACTION_HANDLERS cleared at runtime to simulate handler mismatch.
        """
        doc = {
            "did_number": "12345",
            "status": TalkoDIDStatus.AVAILABLE.value,
            "partner_id": 1,
        }
        mock_did_repository.get_did_by_number = AsyncMock(return_value=doc)

        payload = TalkoContract.AdminDIDAction(action="set_available", did_numbers=["12345"])

        original_handlers = TalkoDidStatusUpdateHelper.ACTION_HANDLERS.copy()
        TalkoDidStatusUpdateHelper.ACTION_HANDLERS.clear()

        try:
            result = await did_management_service.apply_did_status_update(1, payload)
        finally:
            TalkoDidStatusUpdateHelper.ACTION_HANDLERS.update(original_handlers)

        assert result["summary"]["total"] == 1
        assert result["summary"]["failed"] == 1
        assert result["results"][0]["success"] is False
        assert result["results"][0]["error"]["code"] == "INVALID_ACTION"

    async def test_handler_raises_value_error_no_pipe(self, did_management_service, mock_did_repository):
        """
        ValueError with no '|' separator → code defaults to VALIDATION_ERROR.
        """
        mock_did_repository.get_did_by_number = AsyncMock(
            return_value={
                "did_number": "12345",
                "status": TalkoDIDStatus.AVAILABLE.value,
                "partner_id": 1,
            }
        )
        mock_did_repository.update_did_status = AsyncMock(side_effect=ValueError("plain error no pipe"))

        payload = TalkoContract.AdminDIDAction(action="set_available", did_numbers=["12345"])
        result = await did_management_service.apply_did_status_update(1, payload)

        assert result["summary"]["failed"] == 1
        assert result["results"][0]["error"]["code"] == "VALIDATION_ERROR"
        assert result["results"][0]["error"]["message"] == "plain error no pipe"

    async def test_mark_spammed_increment_returns_false(self, did_management_service, mock_did_repository, mock_logger):
        """
        increment_spam_count returns False → DID update still succeeds.
        """
        doc = {
            "did_number": "12345",
            "status": TalkoDIDStatus.MAPPED.value,
            "partner_id": 1,
        }
        mock_did_repository.get_did_by_number = AsyncMock(return_value=doc)
        mock_did_repository.update_did_status = AsyncMock(return_value=doc)
        mock_did_repository.increment_spam_count = AsyncMock(return_value=False)

        payload = TalkoContract.AdminDIDAction(action="mark_cooling_period", did_numbers=["12345"])
        result = await did_management_service.apply_did_status_update(1, payload)

        assert result["summary"]["total"] == 1
        assert result["summary"]["succeeded"] == 1
        assert result["results"][0]["success"] is True
        mock_did_repository.increment_spam_count.assert_awaited_once_with("12345")
        mock_logger.info.assert_any_call("Incremented spam count for DID {}".format("12345"))


@pytest.mark.asyncio
class TestListDids:
    def _doc(self, did_number="12345", status="available", partner_id=1, **kw):
        base = {
            "did_number": did_number,
            "status": status,
            "partner_id": partner_id,
            "vendor_id": ObjectId(),
            "workspace_id": None,
            "agent_id": None,
            "spam_count": 0,
            "last_spam_detected_at": None,
            "cooldown_until": None,
            "status_changed_at": 0,
            "assign_date": None,
            "mapped_date": None,
        }
        base.update(kw)
        return base

    async def test_basic_success(self, did_management_service, mock_did_repository, mock_logger):
        docs = [self._doc()]
        mock_did_repository.get_dids_by_partner = AsyncMock(return_value=(docs, 1))

        result = await did_management_service.list_dids(partner_id=1)

        assert result == {
            "total": 1,
            "page": 1,
            "limit": 20,
            "dids": [result["dids"][0]],
        }
        assert result["dids"][0]["did_number"] == "12345"
        assert isinstance(result["dids"][0]["vendor_id"], str)
        mock_logger.error.assert_not_called()

    async def test_strips_mongo_id(self, did_management_service, mock_did_repository):
        doc = self._doc()
        doc["_id"] = ObjectId()
        mock_did_repository.get_dids_by_partner = AsyncMock(return_value=([doc], 1))

        result = await did_management_service.list_dids(partner_id=1)
        assert "_id" not in result["dids"][0]

    async def test_missing_partner_id_raises(self, did_management_service, mock_logger):
        with pytest.raises(ValueError, match="partner_id is required"):
            await did_management_service.list_dids(partner_id=None)
        mock_logger.error.assert_called_once_with("partner_id is required for listing DIDs")

    async def test_invalid_status_raises(self, did_management_service):
        with pytest.raises(ValueError, match="Invalid status filter"):
            await did_management_service.list_dids(partner_id=1, status="garbage")

    async def test_status_alias_available(self, did_management_service, mock_did_repository):
        mock_did_repository.get_dids_by_partner = AsyncMock(return_value=([], 0))
        await did_management_service.list_dids(partner_id=1, status="available")
        kw = mock_did_repository.get_dids_by_partner.call_args[1]
        assert kw["status"] == TalkoDIDStatus.AVAILABLE.value

    async def test_status_alias_mapped(self, did_management_service, mock_did_repository):
        mock_did_repository.get_dids_by_partner = AsyncMock(return_value=([], 0))
        await did_management_service.list_dids(partner_id=1, status="MAPPED")
        kw = mock_did_repository.get_dids_by_partner.call_args[1]
        assert kw["status"] == TalkoDIDStatus.MAPPED.value

    async def test_status_alias_cooling(self, did_management_service, mock_did_repository):
        mock_did_repository.get_dids_by_partner = AsyncMock(return_value=([], 0))
        await did_management_service.list_dids(partner_id=1, status="cooling")
        kw = mock_did_repository.get_dids_by_partner.call_args[1]
        assert kw["status"] == TalkoDIDStatus.COOLING_PERIOD.value

    async def test_status_alias_cooling_period(self, did_management_service, mock_did_repository):
        mock_did_repository.get_dids_by_partner = AsyncMock(return_value=([], 0))
        await did_management_service.list_dids(partner_id=1, status="cooling_period")
        kw = mock_did_repository.get_dids_by_partner.call_args[1]
        assert kw["status"] == TalkoDIDStatus.COOLING_PERIOD.value

    async def test_status_alias_cooldown(self, did_management_service, mock_did_repository):
        mock_did_repository.get_dids_by_partner = AsyncMock(return_value=([], 0))
        await did_management_service.list_dids(partner_id=1, status="cooldown")
        kw = mock_did_repository.get_dids_by_partner.call_args[1]
        assert kw["status"] == TalkoDIDStatus.COOLDOWN_COMPLETED.value

    async def test_status_alias_cooldown_completed(self, did_management_service, mock_did_repository):
        mock_did_repository.get_dids_by_partner = AsyncMock(return_value=([], 0))
        await did_management_service.list_dids(partner_id=1, status="cooldown_completed")
        kw = mock_did_repository.get_dids_by_partner.call_args[1]
        assert kw["status"] == TalkoDIDStatus.COOLDOWN_COMPLETED.value

    async def test_match_all_partners_defaults_false(self, did_management_service, mock_did_repository):
        mock_did_repository.get_dids_by_partner = AsyncMock(return_value=([], 0))
        await did_management_service.list_dids(partner_id=1)
        kw = mock_did_repository.get_dids_by_partner.call_args[1]
        assert kw["match_all_partners"] is False

    async def test_match_all_partners_forwarded_true(self, did_management_service, mock_did_repository):
        mock_did_repository.get_dids_by_partner = AsyncMock(return_value=([], 0))
        await did_management_service.list_dids(partner_id=None, match_all_partners=True)
        kw = mock_did_repository.get_dids_by_partner.call_args[1]
        assert kw["match_all_partners"] is True

    async def test_match_all_partners_bypasses_partner_id_requirement(
        self, did_management_service, mock_did_repository
    ):
        mock_did_repository.get_dids_by_partner = AsyncMock(return_value=([], 0))
        # No partner_id at all — only legal when match_all_partners is set.
        result = await did_management_service.list_dids(match_all_partners=True)
        assert result["total"] == 0

    async def test_did_type_tagged_in_output(self, did_management_service, mock_did_repository):
        docs = [self._doc(did_type="ai_agent"), self._doc(did_number="54321")]
        mock_did_repository.get_dids_by_partner = AsyncMock(return_value=(docs, 2))

        result = await did_management_service.list_dids(match_all_partners=True)

        assert result["dids"][0]["did_type"] == "ai_agent"
        # Defaults to "normal" when the field is absent from the doc.
        assert result["dids"][1]["did_type"] == "normal"

    async def test_missing_partner_id_without_match_all_raises(self, did_management_service, mock_did_repository):
        with pytest.raises(ValueError, match="partner_id is required"):
            await did_management_service.list_dids(partner_id=None)

    async def test_pagination_forwarded(self, did_management_service, mock_did_repository):
        docs = [self._doc(workspace_id=42, agent_id=7, spam_count=3, assign_date=100)]
        mock_did_repository.get_dids_by_partner = AsyncMock(return_value=(docs, 50))

        result = await did_management_service.list_dids(partner_id=1, page=3, limit=10)

        assert result["page"] == 3
        assert result["limit"] == 10
        assert result["total"] == 50
        assert result["dids"][0]["workspace_id"] == 42
        assert result["dids"][0]["agent_id"] == 7
        assert result["dids"][0]["spam_count"] == 3
        mock_did_repository.get_dids_by_partner.assert_awaited_once_with(
            partner_id=1,
            workspace_id=None,
            status=None,
            did_number=None,
            offset=3,
            limit=10,
            match_all_partners=False,
        )

    async def test_workspace_filter_forwarded(self, did_management_service, mock_did_repository):
        mock_did_repository.get_dids_by_partner = AsyncMock(return_value=([], 0))
        result = await did_management_service.list_dids(partner_id=1, workspace_id=100)
        assert result["total"] == 0
        mock_did_repository.get_dids_by_partner.assert_awaited_once_with(
            partner_id=1,
            workspace_id=100,
            status=None,
            did_number=None,
            offset=1,
            limit=20,
            match_all_partners=False,
        )

    async def test_empty_result(self, did_management_service, mock_did_repository):
        mock_did_repository.get_dids_by_partner = AsyncMock(return_value=([], 0))
        result = await did_management_service.list_dids(partner_id=1)
        assert result == {"total": 0, "page": 1, "limit": 20, "dids": []}

    async def test_objectid_vendor_id_stringified(self, did_management_service, mock_did_repository):
        doc = self._doc()
        doc["vendor_id"] = ObjectId()
        mock_did_repository.get_dids_by_partner = AsyncMock(return_value=([doc], 1))
        result = await did_management_service.list_dids(partner_id=1)
        assert isinstance(result["dids"][0]["vendor_id"], str)

    async def test_all_optional_fields_preserved(self, did_management_service, mock_did_repository):
        ts = 1_631_234_567_890
        doc = self._doc(
            workspace_id=10,
            agent_id=5,
            spam_count=2,
            last_spam_detected_at=ts,
            cooldown_until=ts,
            status_changed_at=ts,
            assign_date=ts,
            mapped_date=ts,
        )
        mock_did_repository.get_dids_by_partner = AsyncMock(return_value=([doc], 1))
        result = await did_management_service.list_dids(partner_id=1)
        d = result["dids"][0]
        assert d["workspace_id"] == 10
        assert d["agent_id"] == 5
        assert d["spam_count"] == 2
        assert d["last_spam_detected_at"] == ts
        assert d["cooldown_until"] == ts
        assert d["status_changed_at"] == ts
        assert d["assign_date"] == ts
        assert d["mapped_date"] == ts


class TestClaimDidForCampaign:
    """
    claim_did_for_campaign marks a partner-owned DID Mapped AND binds it to
    the campaign's own agent_bot_id — required because talko's own
    AI-bridge session resolution (_pre_create_session) reads agent_bot_id
    straight off the DID used to place the call, independent of
    context_data. Still safe for "multiple DIDs per campaign": it's
    many-DIDs-to-one-agent, never the reverse.
    """

    @pytest.mark.asyncio
    async def test_claims_available_did_and_binds_agent(self):
        svc, logger, _ = _make_svc()
        svc._TalkoDidManagementService__did_repository.find_did_attendance = AsyncMock(
            return_value={
                "did_number": "911111111111",
                "partner_id": 101,
                "did_type": "ai_agent",
                "status": TalkoDIDStatus.AVAILABLE.value,
                "agent_bot_id": 0,
            }
        )
        svc._TalkoDidManagementService__did_repository.update_did_values = AsyncMock(
            return_value={"did_number": "911111111111", "status": TalkoDIDStatus.MAPPED.value}
        )

        result = await svc.claim_did_for_campaign(partner_id=101, did_number="911111111111", agent_bot_id=56)

        assert result == {"did_number": "911111111111", "status": TalkoDIDStatus.MAPPED.value}
        svc._TalkoDidManagementService__did_repository.update_did_values.assert_awaited_once_with(
            did_number="911111111111",
            partner_id=101,
            update_data={"status": TalkoDIDStatus.MAPPED.value, "agent_bot_id": 56},
        )

    @pytest.mark.asyncio
    async def test_already_mapped_to_same_agent_is_idempotent_noop(self):
        svc, logger, _ = _make_svc()
        svc._TalkoDidManagementService__did_repository.find_did_attendance = AsyncMock(
            return_value={
                "did_number": "911111111111",
                "partner_id": 101,
                "did_type": "ai_agent",
                "status": TalkoDIDStatus.MAPPED.value,
                "agent_bot_id": 56,
            }
        )
        svc._TalkoDidManagementService__did_repository.update_did_values = AsyncMock()

        result = await svc.claim_did_for_campaign(partner_id=101, did_number="911111111111", agent_bot_id=56)

        assert result == {"did_number": "911111111111", "status": TalkoDIDStatus.MAPPED.value}
        svc._TalkoDidManagementService__did_repository.update_did_values.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_raises_when_already_mapped_to_a_different_agent(self):
        """Someone else (a concurrent claim, or a genuine assign-ai-agent
        call) already has this DID — must not silently steal it."""
        svc, logger, _ = _make_svc()
        svc._TalkoDidManagementService__did_repository.find_did_attendance = AsyncMock(
            return_value={
                "did_number": "911111111111",
                "partner_id": 101,
                "did_type": "ai_agent",
                "status": TalkoDIDStatus.MAPPED.value,
                "agent_bot_id": 999,
            }
        )
        svc._TalkoDidManagementService__did_repository.update_did_values = AsyncMock()

        with pytest.raises(ValueError):
            await svc.claim_did_for_campaign(partner_id=101, did_number="911111111111", agent_bot_id=56)
        svc._TalkoDidManagementService__did_repository.update_did_values.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_raises_when_did_not_found_for_partner(self):
        svc, logger, _ = _make_svc()
        svc._TalkoDidManagementService__did_repository.find_did_attendance = AsyncMock(return_value=None)

        with pytest.raises(TalkoResourceNotFound):
            await svc.claim_did_for_campaign(partner_id=101, did_number="911111111111", agent_bot_id=56)

    @pytest.mark.asyncio
    async def test_raises_when_did_in_cooling_period(self):
        svc, logger, _ = _make_svc()
        svc._TalkoDidManagementService__did_repository.find_did_attendance = AsyncMock(
            return_value={
                "did_number": "911111111111",
                "partner_id": 101,
                "did_type": "ai_agent",
                "status": TalkoDIDStatus.COOLING_PERIOD.value,
                "agent_bot_id": 0,
            }
        )

        with pytest.raises(ValueError):
            await svc.claim_did_for_campaign(partner_id=101, did_number="911111111111", agent_bot_id=56)


class TestReleaseCampaignDid:
    """
    release_campaign_did reverts a campaign-claimed DID back to Available
    and clears agent_bot_id — used when a DID is removed from
    did_selection, or the campaign is deleted/stopped. Only acts if the DID
    is currently Mapped to exactly the given agent_bot_id — never a DID
    reassigned elsewhere in the meantime — and never resets partner_id
    (only assign_ai_agent_did / unassign_did do that).
    """

    @pytest.mark.asyncio
    async def test_releases_campaign_claimed_did_and_clears_agent(self):
        svc, logger, _ = _make_svc()
        svc._TalkoDidManagementService__did_repository.find_did_attendance = AsyncMock(
            return_value={
                "did_number": "911111111111",
                "partner_id": 101,
                "status": TalkoDIDStatus.MAPPED.value,
                "agent_bot_id": 56,
            }
        )
        svc._TalkoDidManagementService__did_repository.update_did_values = AsyncMock(
            return_value={
                "did_number": "911111111111",
                "status": TalkoDIDStatus.AVAILABLE.value,
            }
        )

        result = await svc.release_campaign_did(partner_id=101, did_number="911111111111", agent_bot_id=56)

        assert result == {"did_number": "911111111111", "status": TalkoDIDStatus.AVAILABLE.value}
        svc._TalkoDidManagementService__did_repository.update_did_values.assert_awaited_once_with(
            did_number="911111111111",
            partner_id=101,
            update_data={"status": TalkoDIDStatus.AVAILABLE.value, "agent_bot_id": 0},
        )

    @pytest.mark.asyncio
    async def test_does_not_release_when_bound_to_a_different_agent(self):
        """The DID was reassigned to a different agent_bot_id since this
        campaign claimed it — must not release someone else's binding."""
        svc, logger, _ = _make_svc()
        svc._TalkoDidManagementService__did_repository.find_did_attendance = AsyncMock(
            return_value={
                "did_number": "911111111111",
                "partner_id": 101,
                "status": TalkoDIDStatus.MAPPED.value,
                "agent_bot_id": 999,
            }
        )
        svc._TalkoDidManagementService__did_repository.update_did_values = AsyncMock()

        result = await svc.release_campaign_did(partner_id=101, did_number="911111111111", agent_bot_id=56)

        assert result == {"did_number": "911111111111", "status": TalkoDIDStatus.MAPPED.value}
        svc._TalkoDidManagementService__did_repository.update_did_values.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_already_available_is_noop(self):
        svc, logger, _ = _make_svc()
        svc._TalkoDidManagementService__did_repository.find_did_attendance = AsyncMock(
            return_value={
                "did_number": "911111111111",
                "partner_id": 101,
                "status": TalkoDIDStatus.AVAILABLE.value,
                "agent_bot_id": 0,
            }
        )
        svc._TalkoDidManagementService__did_repository.update_did_values = AsyncMock()

        result = await svc.release_campaign_did(partner_id=101, did_number="911111111111", agent_bot_id=56)

        assert result == {"did_number": "911111111111", "status": TalkoDIDStatus.AVAILABLE.value}
        svc._TalkoDidManagementService__did_repository.update_did_values.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_raises_when_did_not_found_for_partner(self):
        svc, logger, _ = _make_svc()
        svc._TalkoDidManagementService__did_repository.find_did_attendance = AsyncMock(return_value=None)

        with pytest.raises(TalkoResourceNotFound):
            await svc.release_campaign_did(partner_id=101, did_number="911111111111", agent_bot_id=56)


class TestAssignAiAgentDid:
    """A free DID is stored with partner_id=0; assignment must find it there, not under the target partner."""

    PARTNER = "30d66f1f-0f13-44e2-aa3d-31f4541e6d43"

    @staticmethod
    def _repo(svc):
        return svc._TalkoDidManagementService__did_repository

    @staticmethod
    def _free_did(**over):
        base = {"did_number": "917948568679", "partner_id": 0, "did_type": "ai_agent", "status": TalkoDIDStatus.AVAILABLE.value}
        return {**base, **over}

    @pytest.mark.asyncio
    async def test_assigns_a_free_did_found_under_partner_zero(self):
        svc, _, _ = _make_svc()
        repo = self._repo(svc)
        repo.find_did_attendance = AsyncMock(return_value=self._free_did())
        repo.update_did_values = AsyncMock(
            return_value={"did_number": "917948568679", "partner_id": self.PARTNER, "agent_bot_id": 0, "status": TalkoDIDStatus.MAPPED.value}
        )

        result = await svc.assign_ai_agent_did(partner_id=self.PARTNER, did_number="917948568679")

        repo.find_did_attendance.assert_awaited_once_with("917948568679", 0)
        repo.update_did_values.assert_awaited_once_with(
            did_number="917948568679",
            partner_id=None,  # None => repository searches the free pool
            update_data={"partner_id": self.PARTNER, "agent_bot_id": 0, "status": TalkoDIDStatus.MAPPED.value},
        )
        assert result["partner_id"] == self.PARTNER

    @pytest.mark.asyncio
    async def test_rebinding_a_did_the_partner_already_owns_still_works(self):
        svc, _, _ = _make_svc()
        repo = self._repo(svc)
        owned = self._free_did(partner_id=self.PARTNER)
        repo.find_did_attendance = AsyncMock(side_effect=[None, owned])
        repo.update_did_values = AsyncMock(return_value={"did_number": "917948568679", "partner_id": self.PARTNER, "status": "Mapped"})

        await svc.assign_ai_agent_did(partner_id=self.PARTNER, agent_bot_id=7, did_number="917948568679")

        assert repo.update_did_values.await_args.kwargs["partner_id"] == self.PARTNER

    @pytest.mark.asyncio
    @pytest.mark.parametrize("override", [{"did_type": "normal"}, {"status": TalkoDIDStatus.MAPPED.value}])
    async def test_rejects_wrong_type_or_unavailable(self, override):
        svc, _, _ = _make_svc()
        repo = self._repo(svc)
        repo.find_did_attendance = AsyncMock(return_value=self._free_did(**override))
        repo.update_did_values = AsyncMock()

        with pytest.raises(ValueError, match="ai_agent type and AVAILABLE"):
            await svc.assign_ai_agent_did(partner_id=self.PARTNER, did_number="917948568679")
        repo.update_did_values.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_unknown_did_is_rejected(self):
        svc, _, _ = _make_svc()
        repo = self._repo(svc)
        repo.find_did_attendance = AsyncMock(return_value=None)
        repo.update_did_values = AsyncMock()

        with pytest.raises(ValueError):
            await svc.assign_ai_agent_did(partner_id=self.PARTNER, did_number="900000000000")
        repo.update_did_values.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_lost_race_is_an_error_not_a_crash(self):
        svc, _, _ = _make_svc()
        repo = self._repo(svc)
        repo.find_did_attendance = AsyncMock(return_value=self._free_did())
        repo.update_did_values = AsyncMock(return_value=None)

        with pytest.raises(ValueError, match="could not be assigned"):
            await svc.assign_ai_agent_did(partner_id=self.PARTNER, did_number="917948568679")

    @pytest.mark.asyncio
    async def test_without_a_number_it_auto_picks_the_first_free_ai_did(self):
        svc, _, _ = _make_svc()
        repo = self._repo(svc)
        repo.get_available_ai_agent_dids = AsyncMock(return_value=["917948568679", "917965263087"])
        repo.find_did_attendance = AsyncMock(return_value=self._free_did())
        repo.update_did_values = AsyncMock(return_value={"did_number": "917948568679", "partner_id": self.PARTNER, "status": "Mapped"})

        await svc.assign_ai_agent_did(partner_id=self.PARTNER)

        assert repo.update_did_values.await_args.kwargs["did_number"] == "917948568679"

    @pytest.mark.asyncio
    async def test_auto_pick_with_nothing_free_is_not_found(self):
        svc, _, _ = _make_svc()
        self._repo(svc).get_available_ai_agent_dids = AsyncMock(return_value=[])

        with pytest.raises(TalkoResourceNotFound):
            await svc.assign_ai_agent_did(partner_id=self.PARTNER)
