from src.components.common.types import PartnerId
from src.components.partner_config.models import TalkoPartnerConfigModel
from src.core.doc_db import TalkoDocDatabaseSessionManager
from src.loggers.talko_service_logger import TalkoServiceLogger


class TalkoPartnerConfigRepository:
    """
    Repository class for managing CRUD operations on Partner Configuration documents.
    """

    def __init__(self, db_manager: TalkoDocDatabaseSessionManager, logger: TalkoServiceLogger):
        """
        Initialize the repository with a database session manager and logger.

        Args:
            db_manager (TalkoDocDatabaseSessionManager): The MongoDB session manager.
            logger (TalkoServiceLogger): Logger instance for logging operations.
        """
        self.db_manager = db_manager
        self.logger = logger

    async def insert_partner_config(self, config_dict: dict) -> str:
        """
        Insert a new partner configuration document into the database.

        Args:
            config_dict (dict): The partner configuration data to insert.

        Returns:
            str: The string representation of the inserted document's ObjectId.

        Raises:
            Exception: If insertion fails.
        """
        try:
            async with self.db_manager.collection(TalkoPartnerConfigModel.CollectionName.PARTNER_CONFIG) as collection:
                result = await collection.insert_one(config_dict)
                self.logger.info(f"Inserted partner config with ID: {result.inserted_id}.")
                return str(result.inserted_id)
        except Exception as e:
            self.logger.error(f"Failed to insert partner config: {str(e)}")
            raise

    async def find_all_partner_configs(self) -> list[dict]:
        """
        Retrieve all partner configuration documents.

        Returns:
            list[dict]: A list of all partner configuration documents.

        Raises:
            Exception: If retrieval fails.
        """
        try:
            async with self.db_manager.collection(TalkoPartnerConfigModel.CollectionName.PARTNER_CONFIG) as collection:
                return await collection.find().to_list(length=None)
        except Exception as e:
            self.logger.error(f"Failed to retrieve partner configs: {str(e)}")
            raise

    async def find_partner_config_by_id(self, id: str) -> dict | None:
        """
        Retrieve a partner configuration document by its ID.

        Args:
            id (str): The string representation of the document's ObjectId.

        Returns:
            dict | None: The partner configuration document, or None if not found.

        Raises:
            Exception: If retrieval fails.
        """
        try:
            async with self.db_manager.collection(TalkoPartnerConfigModel.CollectionName.PARTNER_CONFIG) as collection:
                return await collection.find_one({"_id": id})
        except Exception as e:
            self.logger.error(f"Failed to find partner config by id {id}: {str(e)}")
            raise

    async def find_partner_config_by_partner_id(self, id: int) -> dict | None:
        try:
            async with self.db_manager.collection(TalkoPartnerConfigModel.CollectionName.PARTNER_CONFIG) as collection:
                return await collection.find_one({"partner_id": id})
        except Exception as e:
            self.logger.error(f"Failed to find partner config by partner_id {id}: {str(e)}")
            raise

    async def find_partner_config_by_partner_and_client(
        self, partner_id: PartnerId, client_id: str | None
    ) -> dict | None:
        try:
            async with self.db_manager.collection(TalkoPartnerConfigModel.CollectionName.PARTNER_CONFIG) as collection:
                return await collection.find_one({"partner_id": partner_id, "client_id": client_id})
        except Exception as e:
            self.logger.error(
                f"Failed to find partner config by partner_id {partner_id} client_id {client_id}: {str(e)}"
            )
            raise

    async def update_partner_config(self, id: str, update_dict: dict) -> dict:
        """
        Update a partner configuration document by its ID.

        Args:
            id (str): The string representation of the document's ObjectId.
            update_dict (dict): The fields to update.

        Returns:
            dict: The updated partner configuration document.

        Raises:
            ValueError: If the document is not found.
            Exception: If update fails.
        """
        try:
            async with self.db_manager.collection(TalkoPartnerConfigModel.CollectionName.PARTNER_CONFIG) as collection:
                result = await collection.find_one_and_update({"_id": id}, {"$set": update_dict}, return_document=True)
                if not result:
                    self.logger.error(f"In update partner config method partner config for id {id} not found")
                    raise ValueError(f"Partner config for id {id} not found")
                self.logger.info(f"Updated partner config for partner_id {id}")
                return result
        except Exception as e:
            self.logger.error(f"Failed to update partner config for partner_id {id}: {str(e)}")
            raise

    async def assign_did_to_partner(self, id: str, did: str, updated_at: int) -> dict:
        """
        Assign a DID to a partner configuration by its ID.

        Args:
            id (str): The string representation of the document's ObjectId.
            did (str): The DID to assign.
            updated_at (int): The timestamp of the update.

        Returns:
            dict: The updated partner configuration document.

        Raises:
            ValueError: If the document is not found.
            Exception: If assignment fails.
        """
        try:
            async with self.db_manager.collection(TalkoPartnerConfigModel.CollectionName.PARTNER_CONFIG) as collection:
                result = await collection.find_one_and_update(
                    {"_id": id},
                    {"$set": {"did": did, "updated_at": updated_at}},
                    return_document=True,
                )
                if not result:
                    self.logger.error(f"In assign did to partner method partner config for partner_id {id} not found.")
                    raise ValueError(f"Partner config for partner_id {id} not found")
                self.logger.info(f"Assigned DID {did} to partner_id {id}")
                return result
        except Exception as e:
            self.logger.error(f"Failed to assign DID to partner_id {id}: {str(e)}")
            raise

    async def remove_did_from_partner(self, id: str, updated_at: int) -> dict:
        """
        Remove the DID from a partner configuration by its ID.

        Args:
            id (str): The string representation of the document's ObjectId.
            updated_at (int): The timestamp of the update.

        Returns:
            dict: The updated partner configuration document.

        Raises:
            ValueError: If the document is not found.
            Exception: If removal fails.
        """
        try:
            async with self.db_manager.collection(TalkoPartnerConfigModel.CollectionName.PARTNER_CONFIG) as collection:
                result = await collection.find_one_and_update(
                    {"_id": id},
                    {"$set": {"did": None, "updated_at": updated_at}},
                    return_document=True,
                )
                if not result:
                    self.logger.error(f"Remove did from partner method partner config for partner_id {id} not found")
                    raise ValueError(f"Partner config for partner_id {id} not found")
                self.logger.info(f"Removed DID from partner_id {id}")
                return result
        except Exception as e:
            self.logger.error(f"Failed to remove DID from partner_id {id}: {str(e)}")
            raise
