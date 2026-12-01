import unittest
from types import SimpleNamespace
from pabx_queue_metrics import waiting_metrics, daily_metrics, duration_seconds, echoed_scope, confirmed_abandoned, report_rows

QUEUES = [{'code':'suporte', 'provider_id': 1}, {'code':'vendas', 'provider_id': 2}]

class Client:
    config = SimpleNamespace(account='8')
    def __init__(self, invalid=False):
        self.invalid = invalid
        self.calls = []
    def query(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        if path == 'dashboard-queue/search':
            ids = kwargs['payload']['queue']
            return {'status':'success','totalQueues':len(ids),'waitingCalls':3,'payload':{'status':'ok','filters':{'queues':[999] if self.invalid else ids}}}
        p = kwargs['params']; kind = p['r_tp']; names = [p['fila']] if 'fila' in p else ['suporte','vendas']
        rows = {'vc':[{'abandonadas':4}], 'vcab':[], 'ted':[{'TME':'00:01:12','TTE':'00:12:00','TMA':'00:03:00','TTA':'00:30:00'}], 'teh':[{'hora':'08:00','TME':'00:00:40'}]}[kind]
        return {'tipo':kind,'filas':['outside'] if self.invalid else names,'dados':rows}

class QueueMetricsTests(unittest.TestCase):
    def test_waiting_scope(self):
        c=Client(); self.assertEqual(waiting_metrics(c,QUEUES),{'waiting':3,'longest_wait':None})
        self.assertEqual(waiting_metrics(c,QUEUES,['vendas'])['waiting'],3)
        self.assertEqual(c.calls[-1][2]['payload']['queue'],[2])
        self.assertIsNone(waiting_metrics(Client(True),QUEUES)['waiting'])
        self.assertIsNone(waiting_metrics(c,QUEUES,['outside'])['waiting'])
    def test_report_scope_and_units(self):
        result=daily_metrics(Client(),QUEUES)
        self.assertEqual(result['abandoned'],4)
        self.assertEqual(result['average_wait'],72)
        self.assertEqual(result['total_wait'],720)
        self.assertEqual(result['average_handle'],180)
        self.assertEqual(result['total_handle'],1800)
        for key in ('total_wait', 'average_handle', 'total_handle'):
            self.assertIsNone(daily_metrics(Client(True),QUEUES)[key])
        self.assertEqual(result['hourly_wait'][8],40)
        self.assertIsNone(result['hourly_wait'][7])
        self.assertIsNone(daily_metrics(Client(True),QUEUES)['abandoned'])
        self.assertIsNone(duration_seconds(72))
        self.assertFalse(echoed_scope([{'name':'suporte','id':1,'accountcode':'9'}],QUEUES[:1],'8'))
    def test_no_ids_no_query(self):
        c=Client(); self.assertIsNone(waiting_metrics(c,[{'code':'x'}])['waiting']); self.assertEqual(c.calls,[])

    def test_real_hourly_volume_and_queue_abandonment(self):
        rows = [
            {'dia':'30-11-2026','tempo':'09:00','total':1,'abandonadas':'1','atendidas':'0'},
            {'dia':'30-11-2026','tempo':'11:00','total':1,'abandonadas':'1','atendidas':'0'},
            {'dia':'30-11-2026','tempo':'15:00','total':4,'abandonadas':'0','atendidas':'3'},
            {'dia':'30-11-2026','tempo':'16:00','total':1,'abandonadas':'0','atendidas':'1'},
        ]
        abandoned = [{'queuename':'suporte','quantidade':2,'tte':'00:01:39','tme':'00:00:50'}]
        day = '2026-11-30'
        self.assertEqual(confirmed_abandoned(rows, abandoned, QUEUES, day), 2)
        self.assertEqual(confirmed_abandoned(None, abandoned, QUEUES, day), 2)
        self.assertEqual(confirmed_abandoned([], [], QUEUES, day), 0)
        self.assertIsNone(confirmed_abandoned(None, [], QUEUES, day))
        self.assertIsNone(confirmed_abandoned([], None, QUEUES, day))
        self.assertIsNone(confirmed_abandoned(rows + rows, None, QUEUES, day))
        self.assertIsNone(confirmed_abandoned(rows, None, QUEUES, '2026-12-01'))
        self.assertIsNone(confirmed_abandoned(rows, [{'queuename':'suporte','quantidade':3}], QUEUES, day))
        self.assertIsNone(confirmed_abandoned(None, [{'queuename':'foreign','quantidade':3}], QUEUES, day))

    def test_report_distinguishes_empty_from_unconfirmed_scope(self):
        class EmptyClient(Client):
            def query(self, method, path, **kwargs):
                kind = kwargs['params']['r_tp']
                return {'tipo':kind,'filas':['foreign'] if self.invalid else ['suporte','vendas'],'dados':[]}
        self.assertEqual(report_rows(EmptyClient(), 'vc', QUEUES, '2026-12-01', False, None), [])
        self.assertIsNone(report_rows(EmptyClient(True), 'vc', QUEUES, '2026-12-01', False, None))
        self.assertEqual(daily_metrics(EmptyClient(), QUEUES)['abandoned'], 0)
        self.assertIsNone(daily_metrics(EmptyClient(True), QUEUES)['abandoned'])
