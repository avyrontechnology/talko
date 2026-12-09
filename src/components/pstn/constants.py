from enum import Enum


class TalkoPSTNProvider(str, Enum):
    TATA_TELE = "tata_tele"
    EXOTEL = "exotel"
    PIOPIY = "piopiy"


class TalkoCallDirection(str, Enum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"
