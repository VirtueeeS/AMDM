import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from creart import add_creator
from src.logger import LoggerCreator
add_creator(LoggerCreator)
from src.config import ConfigCreator
add_creator(ConfigCreator)
from src.api import APICreator
add_creator(APICreator)
from src.grpc.manager import WMCreator
add_creator(WMCreator)
from src.measurer import MeasurerCreator
add_creator(MeasurerCreator)

from extras.telegram_bot.src import instance_switch


class InstanceSwitchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.state_path = Path(self.tmpdir.name) / 'instance_state.json'
        self.catalog = {
            'local': {'alias': 'local', 'name': 'Local', 'url': 'local', 'secure': False, 'kind': 'local'},
            'wol': {'alias': 'wol', 'name': 'WOL', 'url': 'wol', 'secure': True, 'kind': 'public'},
            'wol1': {'alias': 'wol1', 'name': 'WOL1', 'url': 'wol1', 'secure': True, 'kind': 'public'},
        }
        self.state_patch = patch.object(instance_switch, 'STATE_PATH', self.state_path)
        self.catalog_patch = patch.object(instance_switch, 'get_instance_catalog', return_value=self.catalog)
        self.state_patch.start()
        self.catalog_patch.start()

    def tearDown(self):
        self.catalog_patch.stop()
        self.state_patch.stop()
        self.tmpdir.cleanup()

    def test_save_and_load_state_persists_disabled_aliases(self):
        instance_switch.save_instance_state(alias='wol', mode='auto', disabled_aliases=['wol', 'invalid', 'wol'])

        state = instance_switch.load_instance_state()

        self.assertEqual(state['alias'], 'wol')
        self.assertEqual(state['mode'], 'auto')
        self.assertEqual(state['disabled_aliases'], ['wol'])

    async def test_choose_instance_for_storefront_skips_disabled_public_instance(self):
        async def fake_probe(alias: str):
            data = {
                'local': {'alias': 'local', 'status': True, 'ready': True, 'regions': ['CN'], 'client_count': 1},
                'wol': {'alias': 'wol', 'status': True, 'ready': True, 'regions': ['JP'], 'client_count': 8},
                'wol1': {'alias': 'wol1', 'status': False, 'ready': False, 'regions': [], 'client_count': None, 'error': 'dns'},
            }
            base = self.catalog[alias].copy()
            base.update(data[alias])
            return base

        instance_switch.save_instance_state(disabled_aliases=['wol'])
        with patch.object(instance_switch, 'probe_instance', side_effect=fake_probe):
            route = await instance_switch.choose_instance_for_storefront('JP')

        self.assertIsNone(route['selected'])
        self.assertEqual(route['reason'], 'no_instance_supports_storefront')
        wol_meta = next(meta for meta in route['checked'] if meta['alias'] == 'wol')
        self.assertTrue(wol_meta['disabled'])

    async def test_choose_instance_for_storefront_falls_back_when_local_disabled(self):
        async def fake_probe(alias: str):
            data = {
                'wol': {'alias': 'wol', 'status': True, 'ready': True, 'regions': ['CN'], 'client_count': 8},
                'wol1': {'alias': 'wol1', 'status': False, 'ready': False, 'regions': [], 'client_count': None, 'error': 'dns'},
            }
            base = self.catalog[alias].copy()
            base.update(data[alias])
            return base

        instance_switch.save_instance_state(disabled_aliases=['local'])
        with patch.object(instance_switch, 'probe_instance', side_effect=fake_probe):
            route = await instance_switch.choose_instance_for_storefront('CN')

        self.assertEqual(route['selected']['alias'], 'wol')
        local_meta = next(meta for meta in route['checked'] if meta['alias'] == 'local')
        self.assertTrue(local_meta['disabled'])


if __name__ == '__main__':
    unittest.main()
