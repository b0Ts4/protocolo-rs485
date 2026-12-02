# Gateway do medidor T161

Lê o medidor trifásico T161 pelo RS485 (Modbus RTU) e envia a potência total do quadro
para o servidor dos carregadores (`riseon-ocpp`). Esse servidor divide entre os
carregadores o que sobra. Tem uma página para configurar e acompanhar as leituras em tempo real.

Feito para rodar numa Orange Pi / Raspberry Pi. Substitui o `backend/` e o `frontend/` em
Node: não precisa de Postgres nem de build.

```
T161 ──RS485──► gateway (Orange Pi) ──POST /api/grid {"kw": 52.3}──► riseon-ocpp ──OCPP──► carregadores
                    │
                    └── página http://<ip-da-placa>:8081
```

## Como os dois projetos se conectam

A cada leitura (padrão: 5 s), o gateway envia `POST <url>/api/grid` com
`{"kw": <potência ativa total do T161, em kW>}`. O cálculo fica todo no `riseon-ocpp`:

```
disponível = mainLimitKw - (total do quadro - consumo atual dos carregadores) - safetyMarginKw
```

No `config.json` do **riseon-ocpp**:

```json
"mode": "grid",
"mainLimitKw": 75,          // limite do disjuntor geral / contrato, em kW
"safetyMarginKw": 2,
"measurementTimeoutS": 30,
"fallbackAvailableKw": 10
```

**Quando a medição falha**, o gateway **não envia nada**: nem zero, nem o último valor.
Depois de `measurementTimeoutS` (30 s) sem medição, o `riseon-ocpp` passa a usar
`fallbackAvailableKw` sozinho. Por isso o intervalo de leitura vai no máximo até 25 s.

## Instalar na placa (Armbian / Raspberry Pi OS)

```bash
sudo apt install -y python3-venv
sudo useradd -r -G dialout medidor
sudo mkdir -p /opt/medidor && sudo cp -r medidor requirements.txt /opt/medidor/
sudo python3 -m venv /opt/medidor/venv
sudo /opt/medidor/venv/bin/pip install -r /opt/medidor/requirements.txt
sudo chown -R medidor /opt/medidor
sudo cp deploy/medidor.service /etc/systemd/system/
sudo systemctl enable --now medidor
journalctl -u medidor -f
```

Abra `http://<ip-da-placa>:8081`, ajuste a porta serial e o endereço do medidor, coloque a
URL do `riseon-ocpp` (ex.: `http://192.168.0.10:8080`) e marque **Enviar ao servidor dos
carregadores**. A configuração fica em `/opt/medidor/config.json`.

## Rodar no PC / testar sem hardware

```bash
pip install -r requirements.txt
python -m medidor --config config.json      # cria o arquivo com os padrões ao salvar pela página
python -m unittest discover -s tests -t .
```

Marque **Simular medidor** na página para gerar leituras em torno de 30 kW sem RS485.

## Configuração (`config.json`)

| campo | padrão | o que é |
|---|---|---|
| `serial.port` | `/dev/ttyUSB0` | adaptador USB-RS485; na UART da Orange Pi é algo como `/dev/ttyS5` |
| `serial.baudrate` / `parity` / `stopbits` | 9600 / N / 1 | iguais aos do medidor |
| `meter.address` | 12 | endereço Modbus do T161 |
| `meter.poll_interval_s` | 5 | 1 a 25 s |
| `meter.power_unit` | `W` | unidade da potência do T161 depois de aplicar o DPQ |
| `meter.invert_sign` | `false` | inverte o sinal se o TC estiver montado ao contrário |
| `meter.simulate` | `false` | medidor simulado |
| `charger.enabled` | `false` | liga o envio ao `riseon-ocpp` |
| `charger.url` | — | endereço do `riseon-ocpp` |
| `http.port` | 8081 | porta da página (a 8080 fica livre para o `riseon-ocpp` na mesma placa) |

## API da página

| rota | uso |
|---|---|
| `GET /api/status` | última leitura, erro de leitura, estado do envio e resposta do `riseon-ocpp` |
| `GET /api/history` | últimas leituras de potência total (em memória, sem gravar no cartão SD) |
| `GET/POST /api/config` | ler / alterar a configuração (aceita alteração parcial) |
| `GET /ws` | WebSocket com cada leitura em tempo real |

## Conferir na instalação

1. **Unidade e sinal.** Com uma carga conhecida ligada, compare a potência total da página
   com o visor do T161. Se vier mil vezes maior ou menor, troque `power_unit`. Se vier
   negativa sem geração solar, marque `invert_sign`.
2. **O medidor precisa estar antes dos carregadores** (no quadro geral), senão o modo `grid`
   não enxerga o consumo deles.
3. **Rede até o `riseon-ocpp`.** Se ele roda no PC com Windows, libere a porta 8080 no
   firewall para a placa. Melhor ainda: rode o `riseon-ocpp` na própria placa e use
   `http://127.0.0.1:8080`.
4. A página e a API não têm senha. Deixe a placa só na rede local.
