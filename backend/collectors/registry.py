from __future__ import annotations

from typing import Dict, Type

from backend.collectors.base import BaseCollector
from backend.collectors.bizinfo import BizinfoCollector
from backend.collectors.campuspick import CampusPickCollector
from backend.collectors.contestkorea import ContestKoreaCollector
from backend.collectors.culture import CultureCollector
from backend.collectors.dacon import DaconCollector
from backend.collectors.datagokr import DataGoKrCollector
from backend.collectors.detizen import DetizenCollector
from backend.collectors.devpost import DevpostCollector
from backend.collectors.eventus import EventUsCollector
from backend.collectors.hola import HolaCollector
from backend.collectors.jungle import JungleCollector
from backend.collectors.kaggle import KaggleCollector
from backend.collectors.kocca import KoccaCollector
from backend.collectors.kstartup import KStartupCollector
from backend.collectors.linkareer import LinkareerCollector
from backend.collectors.loud import LoudCollector
from backend.collectors.onoffmix import OnOffMixCollector
from backend.collectors.scas import ScasCollector
from backend.collectors.seoul_mediahub import SeoulMediahubCollector
from backend.collectors.seoul_project import SeoulProjectCollector
from backend.collectors.sotong import SotongCollector
from backend.collectors.spectory import SpectoryCollector
from backend.collectors.thinkcontest import ThinkContestCollector
from backend.collectors.thinkyou import ThinkYouCollector
from backend.collectors.wevity import WevityCollector

COLLECTOR_REGISTRY: Dict[str, Type[BaseCollector]] = {
    "kstartup": KStartupCollector,
    "bizinfo": BizinfoCollector,
    "sotong": SotongCollector,
    "culture": CultureCollector,
    "kocca": KoccaCollector,
    "seoul_mediahub": SeoulMediahubCollector,
    "seoul_project": SeoulProjectCollector,
    "datagokr": DataGoKrCollector,
    "kaggle": KaggleCollector,
    "devpost": DevpostCollector,
    "dacon": DaconCollector,
    "eventus": EventUsCollector,
    "onoffmix": OnOffMixCollector,
    "hola": HolaCollector,
    "loud": LoudCollector,
    "jungle": JungleCollector,
    "scas": ScasCollector,
    "wevity": WevityCollector,
    "linkareer": LinkareerCollector,
    "thinkcontest": ThinkContestCollector,
    "contestkorea": ContestKoreaCollector,
    "thinkyou": ThinkYouCollector,
    "spectory": SpectoryCollector,
    "campuspick": CampusPickCollector,
    "detizen": DetizenCollector,
}


def get_collector(source_id: str) -> BaseCollector:
    cls = COLLECTOR_REGISTRY.get(source_id)
    if not cls:
        raise KeyError(f"Unknown collector source_id: {source_id}")
    return cls()
