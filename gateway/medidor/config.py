"""Configuracao em JSON, editavel pela pagina web."""

from __future__ import annotations

import copy
import json
import os
from typing import Any, Dict

DEFAULTS: Dict[str, Any] = {
    "http": {"host": "0.0.0.0", "port": 8081},
    "serial": {
        "port": "/dev/ttyUSB0",
        "baudrate": 9600,
        "parity": "N",
        "bytesize": 8,
        "stopbits": 1,
        "timeout_s": 0.5,
    },
    "meter": {
        "address": 12,
        "poll_interval_s": 5,
        # Unidade em que o T161 entrega a potencia depois de aplicar o DPQ.
        "power_unit": "W",
        # TC instalado ao contrario deixa a potencia negativa; true inverte o sinal.
        "invert_sign": False,
        "simulate": False,
    },
    "charger": {
        # Envia a potencia total do quadro para o servidor OCPP (riseon-ocpp, mode "grid").
        "enabled": False,
        "url": "http://192.168.0.10:8080",
        "timeout_s": 3,
    },
    "history_size": 720,
}

PARITIES = {"N", "E", "O"}


def _merge(base: Dict, override: Dict) -> Dict:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def validate(cfg: Dict) -> Dict:
    s, m, c = cfg["serial"], cfg["meter"], cfg["charger"]
    if s["parity"] not in PARITIES:
        raise ValueError("serial.parity deve ser N, E ou O")
    if s["bytesize"] not in (7, 8) or s["stopbits"] not in (1, 2):
        raise ValueError("serial.bytesize deve ser 7 ou 8 e serial.stopbits 1 ou 2")
    if not 1 <= int(m["address"]) <= 247:
        raise ValueError("meter.address deve estar entre 1 e 247")
    if not 1 <= float(m["poll_interval_s"]) <= 25:
        # O servidor OCPP descarta medicoes com mais de 30 s; 25 s deixa folga.
        raise ValueError("meter.poll_interval_s deve estar entre 1 e 25")
    if m["power_unit"] not in ("W", "kW"):
        raise ValueError("meter.power_unit deve ser W ou kW")
    if c["enabled"] and not str(c["url"]).startswith(("http://", "https://")):
        raise ValueError("charger.url deve comecar com http:// ou https://")
    return cfg


def load(path: str) -> Dict:
    data: Dict = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    return validate(_merge(DEFAULTS, data))


def update(current: Dict, patch: Dict) -> Dict:
    return validate(_merge(current, patch))


def save(path: str, cfg: Dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)
