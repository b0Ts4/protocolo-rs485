"""Acesso ao barramento RS485.

O RS485 e half-duplex: so uma transacao pode estar no fio por vez. Toda leitura passa
pelo mesmo lock, e a chamada bloqueante do minimalmodbus roda numa thread para nao
travar o servidor web.
"""

from __future__ import annotations

import asyncio
import math
import random
import time
from typing import Dict, List

from .t161 import SNAPSHOT_COUNT, SNAPSHOT_START, TP_TC_START


class ModbusBus:
    def __init__(self, serial_cfg: Dict):
        self._cfg = serial_cfg
        self._lock = asyncio.Lock()
        self._instruments: Dict[int, object] = {}

    def _instrument(self, address: int):
        inst = self._instruments.get(address)
        if inst is None:
            import minimalmodbus  # importado aqui para o modo simulado nao exigir pyserial

            inst = minimalmodbus.Instrument(self._cfg["port"], address, mode=minimalmodbus.MODE_RTU)
            inst.serial.baudrate = self._cfg["baudrate"]
            inst.serial.parity = self._cfg["parity"]
            inst.serial.bytesize = self._cfg["bytesize"]
            inst.serial.stopbits = self._cfg["stopbits"]
            inst.serial.timeout = self._cfg["timeout_s"]
            inst.clear_buffers_before_each_transaction = True
            self._instruments[address] = inst
        return inst

    async def read_registers(self, address: int, start: int, count: int) -> List[int]:
        async with self._lock:
            inst = self._instrument(address)
            return await asyncio.to_thread(inst.read_registers, start, count, 3)

    def close(self) -> None:
        for inst in self._instruments.values():
            try:
                inst.serial.close()
            except Exception:
                pass
        self._instruments.clear()


class SimulatedBus:
    """Imita um T161 com carga variando devagar. Serve para testar sem hardware."""

    def __init__(self, base_kw: float = 30.0):
        self.base_kw = base_kw

    async def read_registers(self, address: int, start: int, count: int) -> List[int]:
        if start == TP_TC_START:
            return [1, 1][:count]
        regs = [0] * SNAPSHOT_COUNT

        def put(addr: int, value: int) -> None:
            regs[addr - SNAPSHOT_START] = value & 0xFFFF

        t = time.time()
        total_kw = self.base_kw + 8 * math.sin(t / 60) + random.uniform(-0.5, 0.5)
        phase_w = total_kw * 1000 / 3
        # Escalas fixas: V = R / 10 (DPT 3), I = R / 100 (DCT 2), P = R * 10 W (DPQ 5)
        put(0x23, 0x0302)
        put(0x24, 0x0005)
        for addr in (0x25, 0x26, 0x27):
            put(addr, int(2200 + random.uniform(-15, 15)))
        for addr in (0x28, 0x29, 0x2A):
            put(addr, 3810)
        for addr in (0x2B, 0x2C, 0x2D):
            put(addr, int(phase_w / 220 * 100))
        for addr in (0x2E, 0x2F, 0x30):
            put(addr, int(phase_w / 10))
        put(0x31, int(total_kw * 100))
        for addr in (0x36, 0x37, 0x38, 0x39):
            put(addr, 980)
        put(0x3E, 6000)
        return regs[:count]

    def close(self) -> None:
        pass
