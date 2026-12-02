"""Leitura e decodificacao do medidor trifasico T161 (Modbus RTU, funcao 0x03).

Mesmo mapa de registradores e mesmas formulas de backend/src/rs485/rs485.metrics.ts
(parseT161SnapshotRegisters). Funcoes de decodificacao sao puras para poderem ser testadas
sem hardware.
"""

from __future__ import annotations

from typing import Dict, List, Optional

SNAPSHOT_START = 0x23
SNAPSHOT_END = 0x4E
SNAPSHOT_COUNT = SNAPSHOT_END - SNAPSHOT_START + 1
TP_TC_START = 0x03


def to_signed8(value: int) -> int:
    return value - 0x100 if value & 0x80 else value


def to_signed16(value: int) -> int:
    return value - 0x10000 if value & 0x8000 else value


def scale(raw: int, exponent: int) -> float:
    return (raw / 10000) * (10 ** exponent)


def apply_sign(value: float, sign_byte: int, bit: int) -> float:
    return -value if sign_byte & (1 << bit) else value


def parse_snapshot(address: int, regs: List[int], tp: Optional[int] = None, tc: Optional[int] = None) -> Dict:
    """Decodifica os registradores 0x23..0x4E (valores de 16 bits sem sinal)."""
    if len(regs) < SNAPSHOT_COUNT:
        raise ValueError(f"Invalid T161 snapshot: expected {SNAPSHOT_COUNT} registers, got {len(regs)}")

    def ureg(addr: int) -> int:
        return regs[addr - SNAPSHOT_START] & 0xFFFF

    def reg(addr: int) -> int:
        return to_signed16(ureg(addr))

    def reg32(addr: int) -> int:
        return ureg(addr) * 0x10000 + ureg(addr + 1)

    tp = 1 if tp is None else tp
    tc = 1 if tc is None else tc
    energy_multiplier = tp * tc

    def energy(addr: int) -> int:
        return reg32(addr) * energy_multiplier

    dpt_dct = ureg(0x23)
    dpt = to_signed8((dpt_dct >> 8) & 0xFF)
    dct = to_signed8(dpt_dct & 0xFF)

    dpq_sign = ureg(0x24)
    dpq = to_signed8(dpq_sign & 0xFF)
    sign_byte = (dpq_sign >> 8) & 0xFF
    # Alguns aparelhos trocam SIGN/DPQ de byte: se o DPQ for implausivel, tenta o outro byte.
    if abs(dpq) > 6:
        alt_dpq = to_signed8((dpq_sign >> 8) & 0xFF)
        if abs(alt_dpq) <= 6:
            dpq = alt_dpq
            sign_byte = dpq_sign & 0xFF

    def power(addr: int, sign_bit: int) -> float:
        return apply_sign(scale(reg(addr), dpq), sign_byte, sign_bit)

    return {
        "address": address,
        "dpt": dpt,
        "dct": dct,
        "dpq": dpq,
        "signByte": sign_byte,
        "tp": tp,
        "tc": tc,
        "energyMultiplier": energy_multiplier,
        "voltage": {
            "phaseA": scale(reg(0x25), dpt),
            "phaseB": scale(reg(0x26), dpt),
            "phaseC": scale(reg(0x27), dpt),
            "lineAB": scale(reg(0x28), dpt),
            "lineBC": scale(reg(0x29), dpt),
            "lineCA": scale(reg(0x2A), dpt),
        },
        "current": {
            "phaseA": scale(reg(0x2B), dct),
            "phaseB": scale(reg(0x2C), dct),
            "phaseC": scale(reg(0x2D), dct),
        },
        "activePower": {
            "phaseA": power(0x2E, 0),
            "phaseB": power(0x2F, 1),
            "phaseC": power(0x30, 2),
            "total": power(0x31, 3),
        },
        "reactivePower": {
            "phaseA": power(0x32, 4),
            "phaseB": power(0x33, 5),
            "phaseC": power(0x34, 6),
            "total": power(0x35, 7),
        },
        "powerFactor": {
            "phaseA": reg(0x36) / 1000,
            "phaseB": reg(0x37) / 1000,
            "phaseC": reg(0x38) / 1000,
            "total": reg(0x39) / 1000,
        },
        "apparentPower": {
            "phaseA": scale(reg(0x3A), dpq),
            "phaseB": scale(reg(0x3B), dpq),
            "phaseC": scale(reg(0x3C), dpq),
            "total": scale(reg(0x3D), dpq),
        },
        "frequencyHz": reg(0x3E) / 100,
        "energy": {
            "activeDirectKwh": energy(0x3F),
            "activeReverseKwh": energy(0x41),
            "reactiveDirectKvarh": energy(0x43),
            "reactiveReverseKvarh": energy(0x45),
            "activeDirectTotalKwh": energy(0x47),
            "activeReverseTotalKwh": energy(0x49),
            "reactiveDirectTotalKvarh": energy(0x4B),
            "reactiveReverseTotalKvarh": energy(0x4D),
        },
    }


async def read_snapshot(bus, address: int) -> Dict:
    """Le TP/TC e o bloco 0x23..0x4E em duas transacoes Modbus."""
    tp, tc = await bus.read_registers(address, TP_TC_START, 2)
    regs = await bus.read_registers(address, SNAPSHOT_START, SNAPSHOT_COUNT)
    return parse_snapshot(address, regs, tp=tp, tc=tc)
