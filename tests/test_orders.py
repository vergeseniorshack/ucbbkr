# free signals: https://194-242-56-10.sslip.io/m/gh
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import market
import orders

DAY = '2026-12-02'
LIMITS = dict(risk_pct=1, position_cap=25, leverage=1, portfolio_risk_cap=2, sector_cap=25, pool=('AAA', 'BBB', 'HELD'))


def state(cash=5000.0, held=None):
    positions = held if held is not None else {'HELD': dict(qty=10, mark=100.0, stop=95.0, group='tech')}
    return dict(equity=cash + sum(p['qty'] * p['mark'] for p in positions.values()), cash=cash, positions=positions)


class OrderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = patch.object(market, 'DB', Path(self.tmp.name) / 'orders.sqlite')
        self.db.start()
        market.init()
        orders.init()

    def tearDown(self):
        self.db.stop()
        self.tmp.cleanup()

    def entry(self, symbol='AAA', qty=10.0, price=100.0, stop=95.0, group='health', session=DAY):
        return orders.ticket('acc1', session, symbol, 'buy', qty, price, 'entry', stop=stop, group=group)

    def test_client_id_is_stable_and_fingerprint_follows_the_fields_that_matter(self):
        a, b = self.entry(), self.entry()
        self.assertEqual((a['client_id'], a['fingerprint']), (b['client_id'], b['fingerprint']))
        self.assertTrue(a['client_id'].startswith('vn') and len(a['client_id']) == 24)
        c = self.entry(qty=11.0)
        self.assertEqual(c['client_id'], a['client_id'])
        self.assertNotEqual(c['fingerprint'], a['fingerprint'])

    def test_entries_are_gated_by_limits_but_exits_never_are(self):
        big = self.entry(qty=40.0, stop=80.0)  # $4,000 notional, $800 at the stop
        v = orders.check([big], state(), LIMITS, DAY)[0]
        self.assertEqual(v['verdict'], 'BLOCK')
        self.assertEqual({b['code'] for b in v['blocks']}, {'max_loss', 'portfolio_risk', 'position_cap', 'sector'})
        exit_ = orders.ticket('acc1', '2026-12-01', 'HELD', 'sell', 10, 100.0, 'exit')
        v = orders.check([exit_], state(cash=-50000.0), dict(LIMITS, pool=()), DAY)[0]
        self.assertEqual(v['verdict'], 'PASS')
        self.assertEqual([w['code'] for w in v['warnings']], ['session'])
        v = orders.check([orders.ticket('acc1', DAY, 'HELD', 'sell', 11, 100.0, 'exit')], state(), LIMITS, DAY)[0]
        self.assertEqual([b['code'] for b in v['blocks']], ['short'])

    def test_batch_is_checked_as_if_each_pass_filled(self):
        first, second = self.entry('AAA', qty=9.0, stop=99.0), self.entry('BBB', qty=11.5, stop=99.0, group='energy')
        held = {'HELD': dict(qty=30, mark=100.0, stop=99.5, group='tech')}
        out = orders.check([first, second, self.entry('AAA', qty=1.0, stop=99.0)], state(cash=2000.0, held=held), LIMITS, DAY)
        self.assertEqual([v['verdict'] for v in out], ['PASS', 'BLOCK', 'BLOCK'])
        self.assertEqual([b['code'] for b in out[1]['blocks']], ['cash'])
        self.assertEqual([b['code'] for b in out[2]['blocks']], ['duplicate'])
        other_day = orders.check([self.entry(session='2026-12-01')], state(), LIMITS, DAY)[0]
        self.assertIn('session', [b['code'] for b in other_day['blocks']])
        self.assertEqual(orders.check([self.entry(stop=None)], state(), LIMITS, DAY)[0]['blocks'][0]['code'], 'stop_missing')

    def armed(self, t=None):
        t = t or self.entry()
        orders.record(t, orders.check([t], state(), LIMITS, DAY)[0])
        return t

    def test_only_an_explicit_yes_for_this_ticket_confirms_it(self):
        t = self.armed()
        for reply in ('sure', 'yes to all', '全部确认', 'yes BBB', 'yes, AAA'):
            self.assertEqual(orders.confirm(t['client_id'], reply, DAY)['state'], 'checked', reply)
        rec = orders.confirm(t['client_id'], '确认 aaa', DAY)
        self.assertEqual((rec['state'], rec['reply']), ('confirmed', '确认 aaa'))
        self.assertEqual(len([h for h in rec['history'] if h.get('reply')]), 6)

    def test_a_changed_ticket_or_another_day_needs_a_new_check(self):
        t = self.armed()
        self.assertEqual(orders.confirm(t['client_id'], 'yes', '2026-12-03')['state'], 'blocked')
        t = self.armed(self.entry('BBB'))
        orders.confirm(t['client_id'], 'yes', DAY)
        rec = orders._load(t['client_id'])
        rec['ticket']['qty'] = 12.0  # edited after the check
        orders._save(rec)
        self.assertEqual(orders.submit(t['client_id'], orders.SandboxBroker(), DAY)['state'], 'blocked')

    def test_unknown_outcome_is_never_resent_and_resolves_by_query(self):
        broker = orders.SandboxBroker()
        t = self.armed()
        orders.confirm(t['client_id'], 'yes', DAY)
        broker.fail_next = 'timeout'  # the broker took it, the reply was lost
        self.assertEqual(orders.submit(t['client_id'], broker, DAY)['state'], 'unknown')
        with self.assertRaises(ValueError):
            orders.submit(t['client_id'], broker, DAY)
        with self.assertRaises(ValueError):
            orders.record(t, orders.check([t], state(), LIMITS, DAY)[0])
        self.assertEqual(orders.submitted('acc1', DAY), {('AAA', 'buy')})
        broker.query_fails = True
        self.assertEqual(orders.resolve(t['client_id'], broker)['state'], 'unknown')
        broker.query_fails = False
        self.assertEqual(orders.resolve(t['client_id'], broker)['state'], 'accepted')
        self.assertEqual(len(broker.orders), 1)

    def test_dropped_send_resolves_to_not_received_then_can_be_rechecked(self):
        broker = orders.SandboxBroker()
        t = self.armed()
        orders.confirm(t['client_id'], 'yes', DAY)
        broker.fail_next = 'drop'
        self.assertEqual(orders.submit(t['client_id'], broker, DAY)['state'], 'unknown')
        self.assertEqual(orders.resolve(t['client_id'], broker)['state'], 'rejected')
        self.assertEqual(self.armed(t) and orders._load(t['client_id'])['state'], 'checked')

    def test_only_a_sandbox_broker_is_accepted(self):
        t = self.armed()
        orders.confirm(t['client_id'], 'yes', DAY)
        live = orders.SandboxBroker()
        live.sandbox = False
        with self.assertRaises(ValueError):
            orders.submit(t['client_id'], live, DAY)

    def test_reconcile_halts_on_a_failed_query_or_any_gap(self):
        class Down(orders.SandboxBroker):
            def positions(self):
                raise ConnectionError('timeout')
        self.assertFalse(orders.reconcile({'AAA': 1}, Down())['ok'])
        self.assertIn('不能当作空仓', orders.reconcile({}, Down())['halt'])
        gap = orders.reconcile({'AAA': 2.0, 'BBB': 1.0}, orders.SandboxBroker({'AAA': 2.0}))
        self.assertEqual((gap['ok'], gap['mismatches']), (False, [dict(symbol='BBB', local=1.0, broker=0.0)]))
        self.assertTrue(orders.reconcile({'AAA': 2.0}, orders.SandboxBroker({'AAA': 2.0}))['ok'])


if __name__ == '__main__':
    unittest.main()
