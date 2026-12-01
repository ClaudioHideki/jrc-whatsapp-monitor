import unittest
from types import SimpleNamespace
from pabx_queue_metrics import waiting_metrics, daily_metrics, duration_seconds, echoed_scope, confirmed_abandoned, report_rows, agent_times, abandoned_wait_times, detailed_queue_rows, detailed_wait_metrics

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
        if kind == 'all':
            return {'tipo':kind,'filas':['outside'] if self.invalid else names,
                    'dados':{'current_page':1,'last_page':1,'total':0,'data':[]}}
        rows = {'vc':[{'abandonadas':4}], 'vcab':[], 'tf':[], 'ted':[{'TME':'00:01:12','TTE':'00:12:00','TMA':'00:03:00','TTA':'00:30:00'}], 'teh':[{'hora':'08:00','TME':'00:00:40'}]}[kind]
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

    def test_agent_times_are_weighted_by_calls(self):
        # Illustrative counts reproduce the per-agent TMA/TTA shape seen in production.
        rows = [
            {'agent':'A','qtd_chamadas':7,'tta':'01:36:08','tma':'00:13:44'},
            {'agent':'B','qtd_chamadas':'5','tta':'00:02:50','tma':'00:00:34'},
            {'agent':'C','qtd_chamadas':2,'tta':'00:15:50','tma':'00:07:55'},
            {'agent':'D','qtd_chamadas':4,'tta':'00:07:04','tma':'00:01:46'},
        ]
        self.assertEqual(agent_times(rows), (406, 7312))
        self.assertEqual(agent_times([]), (None, 0))
        self.assertEqual(agent_times(None), (None, None))
        self.assertEqual(agent_times(rows + rows[:1]), (None, None))
        self.assertEqual(agent_times([dict(rows[0], qtd_chamadas=None)]), (None, 5768))
        self.assertEqual(agent_times([dict(rows[0], tma='00:00:01')]), (None, 5768))
        self.assertEqual(agent_times([dict(rows[0], tta=5768)]), (None, None))

    def test_abandonment_wait_is_not_general_wait(self):
        rows = [{'queuename':'suporte','quantidade':2,'tte':'00:01:39','tme':'00:00:50'}]
        self.assertEqual(abandoned_wait_times(rows, QUEUES, 2), (50, 99))
        self.assertEqual(abandoned_wait_times(rows, QUEUES, 3), (None, None))
        self.assertEqual(abandoned_wait_times([], QUEUES, 0), (None, 0))
        self.assertEqual(abandoned_wait_times(None, QUEUES, 0), (None, None))
        self.assertEqual(abandoned_wait_times(rows+rows, QUEUES, 4), (None, None))

    def test_real_report_shape_when_general_wait_api_fails(self):
        from pabx import PABXError
        class RealClient(Client):
            def query(self, method, path, **kwargs):
                params = kwargs['params']
                kind = params['r_tp']
                if kind in ('all', 'ted', 'teh'):
                    raise PABXError('unavailable')
                day = params['di']
                rows = {
                    'vc': [
                        {'dia':day,'tempo':'09:00','total':1,'abandonadas':'1','atendidas':'0'},
                        {'dia':day,'tempo':'11:00','total':2,'abandonadas':'1','atendidas':'1'},
                    ],
                    'vcab':[{'queuename':'suporte','quantidade':2,'tte':'00:01:39','tme':'00:00:50'}],
                    'tf':[{'agent':'A','qtd_chamadas':2,'tta':'00:00:20','tma':'00:00:10'},
                          {'agent':'B','qtd_chamadas':1,'tta':'00:00:40','tma':'00:00:40'}],
                }[kind]
                return {'tipo':kind,'filas':['suporte','vendas'],'dados':rows}
        metrics = daily_metrics(RealClient(), QUEUES)
        self.assertEqual(metrics['abandoned'], 2)
        self.assertEqual(metrics['average_handle'], 20)
        self.assertEqual(metrics['total_handle'], 60)
        self.assertIsNone(metrics['average_wait'])
        self.assertIsNone(metrics['total_wait'])
        self.assertEqual(metrics['abandoned_average_wait'], 50)
        self.assertEqual(metrics['abandoned_total_wait'], 99)
        self.assertTrue(all(v is None for v in metrics['hourly_wait']))

    def test_empty_agent_report_requires_volume_confirmation(self):
        class EmptyClient(Client):
            def query(self, method, path, **kwargs):
                kind = kwargs['params']['r_tp']
                return {'tipo':kind,'filas':['suporte','vendas'],'dados':[]}
        metrics = daily_metrics(EmptyClient(), QUEUES)
        self.assertEqual(metrics['abandoned'], 0)
        self.assertEqual(metrics['total_handle'], 0)
        self.assertIsNone(metrics['average_handle'])
        self.assertIsNone(metrics['average_wait'])
        self.assertEqual(metrics['abandoned_total_wait'], 0)
        self.assertIsNone(metrics['abandoned_average_wait'])

    def test_detailed_wait_requires_reconciled_terminal_records(self):
        day = '2026-11-30'
        volume = [{'dia':'30-11-2026','tempo':'09:00','total':2,'abandonadas':'1','atendidas':'1'}]
        rows = [
            {'tempo':'2026-11-30 09:10:00','fila':'suporte','callid':'1','event':'ABANDON','holdtime':'59','callduration':0},
            {'tempo':'2026-11-30 09:20:00','fila':'suporte','callid':'2','event':'COMPLETECALLER','holdtime':'41','callduration':475},
        ]
        result = detailed_wait_metrics(rows, volume, QUEUES, day)
        self.assertEqual(result['total_wait'], 100)
        self.assertEqual(result['average_wait'], 50)
        self.assertEqual(result['hourly_wait'][9], 50)
        self.assertEqual(result['queue_wait_count'], 2)
        self.assertEqual(detailed_wait_metrics([], [], QUEUES, day),
                         {'queue_wait_count':0,'total_wait':0,'average_wait':None})
        self.assertIsNone(detailed_wait_metrics(rows[:1], volume, QUEUES, day))
        self.assertIsNone(detailed_wait_metrics([], volume, QUEUES, day))
        self.assertIsNone(detailed_wait_metrics([], None, QUEUES, day))
        for changes in ({'fila':'foreign'}, {'event':'UNKNOWN'}, {'holdtime':None},
                        {'tempo':'2026-12-01 09:10:00'}, {'callid':'2'}):
            self.assertIsNone(detailed_wait_metrics([dict(rows[0], **changes), rows[1]], volume, QUEUES, day))
        incomplete = [{'dia':'30-11-2026','tempo':'09:00','total':3,'abandonadas':'1','atendidas':'2'}]
        self.assertIsNone(detailed_wait_metrics(rows, incomplete, QUEUES, day))

    def test_detail_pagination_and_scope(self):
        from pabx import PABXError
        class DetailClient(Client):
            def query(self, method, path, **kwargs):
                p = kwargs['params']
                self.calls.append(p)
                page = p['page']
                return {'tipo':'all','filas':['foreign'] if self.invalid else ['suporte','vendas'],
                        'dados':{'current_page':page,'last_page':2,'total':2,
                                 'data':[{'callid':str(page)}]}}
        c=DetailClient()
        self.assertEqual(detailed_queue_rows(c, QUEUES, '2026-12-01', False, None),
                         [{'callid':'1'},{'callid':'2'}])
        self.assertEqual([p['page'] for p in c.calls], [1,2])
        with self.assertRaises(PABXError):
            detailed_queue_rows(DetailClient(True), QUEUES, '2026-12-01', False, None)

    def test_confirmed_empty_detail_total_zero_not_average(self):
        class NoCalls(Client):
            def query(self, method, path, **kwargs):
                kind = kwargs['params']['r_tp']
                return {'tipo':kind,'filas':['suporte','vendas'],
                        'dados':{'current_page':1,'last_page':1,'total':0,'data':[]} if kind=='all' else []}
        result = daily_metrics(NoCalls(), QUEUES)
        self.assertEqual(result['queue_wait_count'], 0)
        self.assertEqual(result['total_wait'], 0)
        self.assertIsNone(result['average_wait'])
