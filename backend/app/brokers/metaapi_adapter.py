"""Option B adapter. Verify method names against the current MetaApi SDK docs before launch
(SDK surfaces change). The broker password is passed to MetaApi once and never stored by us."""
from ..config import get_settings
from .base import BrokerAdapter, OrderRequest


def _api():
    from metaapi_cloud_sdk import MetaApi  # lazy import (optional dependency)
    return MetaApi(get_settings().metaapi_token)


async def create_remote_account(login: str, password: str, server: str, name: str) -> str:
    api = _api()
    acc = await api.metatrader_account_api.create_account({
        "name": name, "type": "cloud", "login": login, "password": password,
        "server": server, "platform": "mt5", "magic": 0,
    })
    return acc.id


async def remove_remote_account(remote_id: str) -> None:
    acc = await _api().metatrader_account_api.get_account(remote_id)
    await acc.remove()


class MetaApiAdapter(BrokerAdapter):
    def __init__(self, account_id: str):
        self.api = _api()
        self.account_id = account_id
        self.conn = None

    async def connect(self):
        acc = await self.api.metatrader_account_api.get_account(self.account_id)
        if acc.state != "DEPLOYED":
            await acc.deploy()
        await acc.wait_connected()
        self.conn = acc.get_rpc_connection()
        await self.conn.connect()
        await self.conn.wait_synchronized()

    async def account_info(self):
        return await self.conn.get_account_information()

    async def positions(self):
        return await self.conn.get_positions()

    async def place_order(self, r: OrderRequest):
        opts = {"comment": r.comment}
        if r.side == "buy":
            return await self.conn.create_market_buy_order(r.symbol, r.volume, r.sl, r.tp, opts)
        return await self.conn.create_market_sell_order(r.symbol, r.volume, r.sl, r.tp, opts)

    async def close_all(self):
        for p in await self.conn.get_positions():
            await self.conn.close_position(p["id"])

    async def disconnect(self):
        if self.conn:
            await self.conn.close()
