import os
import tempfile
import unittest

from aiohttp import web

from medidor import config as config_mod
from medidor.app import Gateway, total_kw
from medidor.t161 import SNAPSHOT_COUNT, SNAPSHOT_START, parse_snapshot


def snapshot_registers():
    """Mesmos valores de backend/test/t161-snapshot.test.js."""
    values = [0] * SNAPSHOT_COUNT

    def put(addr, value):
        values[addr - SNAPSHOT_START] = value & 0xFFFF

    put(0x23, 0x0201)  # DPT = 2, DCT = 1
    put(0x24, 0x0903)  # SIGN: Pa e Ps negativos, DPQ = 3
    for addr, v in zip(range(0x25, 0x2B), (1234, 2345, 3456, 4567, 5678, 6789)):
        put(addr, v)
    for addr, v in zip(range(0x2B, 0x2E), (1111, 2222, 3333)):
        put(addr, v)
    for addr, v in zip(range(0x2E, 0x32), (1000, 2000, 3000, 4000)):
        put(addr, v)
    for addr, v in zip(range(0x32, 0x36), (500, 600, 700, 800)):
        put(addr, v)
    for addr, v in zip(range(0x36, 0x3A), (990, 980, 970, 960)):
        put(addr, v)
    for addr, v in zip(range(0x3A, 0x3E), (1100, 1200, 1300, 1400)):
        put(addr, v)
    put(0x3E, 6000)
    for i, addr in enumerate(range(0x3F, 0x4F, 2)):
        put(addr, 0)
        put(addr + 1, 100 * (i + 1))
    return values


class ParseSnapshotTest(unittest.TestCase):
    def test_matches_typescript_parser(self):
        s = parse_snapshot(12, snapshot_registers(), tp=2, tc=3)
        self.assertEqual((s["dpt"], s["dct"], s["dpq"], s["signByte"]), (2, 1, 3, 0x09))
        self.assertEqual(s["energyMultiplier"], 6)
        self.assertAlmostEqual(s["voltage"]["phaseA"], 12.34)
        self.assertAlmostEqual(s["voltage"]["lineCA"], 67.89)
        self.assertAlmostEqual(s["current"]["phaseC"], 3.333)
        self.assertAlmostEqual(s["activePower"]["phaseA"], -100)
        self.assertAlmostEqual(s["activePower"]["total"], -400)
        self.assertAlmostEqual(s["reactivePower"]["phaseA"], 50)
        self.assertAlmostEqual(s["powerFactor"]["total"], 0.96)
        self.assertAlmostEqual(s["apparentPower"]["total"], 140)
        self.assertAlmostEqual(s["frequencyHz"], 60)
        self.assertEqual(s["energy"]["activeDirectKwh"], 600)
        self.assertEqual(s["energy"]["reactiveReverseTotalKvarh"], 4800)

    def test_swapped_dpq_byte(self):
        regs = snapshot_registers()
        regs[0x24 - SNAPSHOT_START] = 0x0309  # DPQ no byte alto, SIGN no baixo
        s = parse_snapshot(12, regs)
        self.assertEqual((s["dpq"], s["signByte"]), (3, 0x09))

    def test_short_read(self):
        with self.assertRaises(ValueError):
            parse_snapshot(12, [0])

    def test_total_kw(self):
        s = {"activePower": {"total": -4500.0}}
        self.assertAlmostEqual(total_kw(s, {"power_unit": "W", "invert_sign": False}), -4.5)
        self.assertAlmostEqual(total_kw(s, {"power_unit": "W", "invert_sign": True}), 4.5)
        self.assertAlmostEqual(total_kw(s, {"power_unit": "kW", "invert_sign": False}), -4500)


class ConfigTest(unittest.TestCase):
    def test_rejects_interval_over_charger_timeout(self):
        with self.assertRaises(ValueError):
            config_mod.update(config_mod.DEFAULTS, {"meter": {"poll_interval_s": 40}})

    def test_partial_update_keeps_other_fields(self):
        cfg = config_mod.update(config_mod.DEFAULTS, {"serial": {"port": "/dev/ttyS1"}})
        self.assertEqual(cfg["serial"]["port"], "/dev/ttyS1")
        self.assertEqual(cfg["serial"]["baudrate"], 9600)


class FailingBus:
    async def read_registers(self, address, start, count):
        raise IOError("No communication with the instrument (no answer)")

    def close(self):
        pass


class GatewayUplinkTest(unittest.IsolatedAsyncioTestCase):
    """Sobe um servidor falso no lugar do riseon-ocpp e confere o que chega em /api/grid."""

    async def asyncSetUp(self):
        self.received = []

        async def grid(request):
            body = await request.json()
            self.received.append(body)
            return web.json_response({"availableKw": 75 - body["kw"], "source": "grid", "limits": {"carregador1": 20}})

        app = web.Application()
        app.router.add_post("/api/grid", grid)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]

        self.tmp = tempfile.TemporaryDirectory()
        path = os.path.join(self.tmp.name, "config.json")
        config_mod.save(path, config_mod.update(config_mod.DEFAULTS, {
            "meter": {"simulate": True},
            "charger": {"enabled": True, "url": f"http://127.0.0.1:{port}"},
        }))
        self.gw = Gateway(path)

    async def asyncTearDown(self):
        await self.gw.close()
        await self.runner.cleanup()
        self.tmp.cleanup()

    async def test_reading_is_sent_as_grid_kw(self):
        await self.gw.poll_once()
        self.assertEqual(len(self.received), 1)
        kw = self.received[0]["kw"]
        self.assertTrue(20 < kw < 40, kw)  # simulador gira em torno de 30 kW
        self.assertAlmostEqual(kw, self.gw.latest["totalKw"], places=3)
        self.assertTrue(self.gw.latest["sent"])
        self.assertEqual(self.gw.uplink.last_allocation["limits"], {"carregador1": 20})

    async def test_failed_read_sends_nothing(self):
        self.gw.bus = FailingBus()
        await self.gw.poll_once()
        await self.gw.poll_once()
        self.assertEqual(self.received, [])
        self.assertEqual(self.gw.consecutive_failures, 2)
        self.assertIn("no answer", self.gw.last_read_error)

    async def test_charger_server_down(self):
        self.gw.apply_config({"charger": {"url": "http://127.0.0.1:9"}})
        await self.gw.poll_once()
        self.assertFalse(self.gw.latest["sent"])
        self.assertIsNotNone(self.gw.uplink.last_error)

    async def test_disabled_uplink(self):
        self.gw.apply_config({"charger": {"enabled": False}})
        await self.gw.poll_once()
        self.assertEqual(self.received, [])
        self.assertIsNone(self.gw.latest["sent"])


if __name__ == "__main__":
    unittest.main()
