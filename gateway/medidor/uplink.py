"""Envio da potencia medida no quadro para o servidor dos carregadores (riseon-ocpp).

O servidor espera POST /api/grid {"kw": <potencia total do quadro>} com mode "grid" e
calcula: disponivel = mainLimitKw - (total - consumo dos carregadores) - safetyMarginKw.
Se nada chegar em measurementTimeoutS (30 s), ele usa fallbackAvailableKw. Por isso uma
leitura com falha simplesmente nao e enviada: o servidor cai sozinho no valor seguro.
"""

from __future__ import annotations

import time
from typing import Dict, Optional

import aiohttp


class ChargerUplink:
    def __init__(self) -> None:
        self._session: Optional[aiohttp.ClientSession] = None
        self.last_ok_at: Optional[float] = None
        self.last_error: Optional[str] = None
        self.last_allocation: Optional[Dict] = None

    async def send_grid_kw(self, cfg: Dict, kw: float) -> bool:
        if self._session is None:
            self._session = aiohttp.ClientSession()
        url = cfg["url"].rstrip("/") + "/api/grid"
        try:
            async with self._session.post(
                url, json={"kw": round(kw, 3)}, timeout=aiohttp.ClientTimeout(total=cfg["timeout_s"])
            ) as res:
                body = await res.json(content_type=None)
                if res.status != 200:
                    raise RuntimeError(f"HTTP {res.status}: {body}")
            self.last_allocation = body
            self.last_ok_at = time.time()
            self.last_error = None
            return True
        except Exception as e:  # rede fora, servidor desligado, resposta invalida
            self.last_error = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
            return False

    def status(self) -> Dict:
        return {
            "lastOkAt": self.last_ok_at,
            "lastError": self.last_error,
            "allocation": self.last_allocation,
        }

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None
