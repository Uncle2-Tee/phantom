from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class OrderRequest:
    symbol: str
    side: str          # buy | sell
    volume: float
    sl: float | None = None
    tp: float | None = None
    comment: str = ""


class BrokerAdapter(ABC):
    @abstractmethod
    async def connect(self) -> None: ...
    @abstractmethod
    async def account_info(self) -> dict: ...
    @abstractmethod
    async def positions(self) -> list[dict]: ...
    @abstractmethod
    async def place_order(self, req: OrderRequest) -> dict: ...
    @abstractmethod
    async def close_all(self) -> None: ...
    @abstractmethod
    async def disconnect(self) -> None: ...
