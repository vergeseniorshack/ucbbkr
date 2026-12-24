# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import databento

CSV = """ts_recv,ts_event,rtype,publisher_id,instrument_id,action,side,depth,price,size,flags,sequence,symbol
a,b,0,1,1,T,B,0,100.0,30,0,1,NVDA
a,b,0,1,1,T,A,0,100.1,10,0,2,NVDA
a,b,0,1,1,T,N,0,100.0,60,0,3,NVDA
a,b,0,1,1,T,B,0,100.0,100,0,4,NVDA
"""


class DatabentoTests(unittest.TestCase):
    def test_side_mix_counts_trades_and_volume(self):
        mix = databento.side_mix(CSV)
        self.assertEqual((mix['trades'], mix['volume']), (4, 200.0))
        self.assertEqual(mix['count'], {'B': .5, 'A': .25, 'N': .25})
        self.assertEqual(mix['share'], {'B': .65, 'A': .05, 'N': .3})

    def test_paid_download_needs_yes_and_a_cost_under_the_cap(self):
        args = ['sample', 'EQUS.MINI', 'NVDA', '2026-11-24T15:00', '2026-11-24T15:05']
        with patch.object(databento, 'call', side_effect=[0.12]) as call:
            with self.assertRaises(SystemExit) as stop:
                databento.main(args)
            self.assertIn('--yes', str(stop.exception))
            self.assertEqual([c.args[0] for c in call.call_args_list], ['metadata.get_cost'])
        with patch.object(databento, 'call', side_effect=[3.0]) as call:
            with self.assertRaises(SystemExit) as stop:
                databento.main(args + ['--yes'])
            self.assertIn('上限', str(stop.exception))
            self.assertEqual(len(call.call_args_list), 1)

    def test_missing_key_explains_where_to_put_it(self):
        with patch.dict('os.environ', {}, clear=True), patch.object(databento, 'KEY_FILE', Path('/nonexistent/key.txt')):
            with self.assertRaises(SystemExit) as stop:
                databento.key()
        self.assertIn('不要提交到 git', str(stop.exception))


if __name__ == '__main__':
    unittest.main()
