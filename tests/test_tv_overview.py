import unittest
from tv_views import summarize_tv_cdr, tv_overview_context, tv_chart


class TVOverviewTests(unittest.TestCase):
    def test_cdr_summary_counts_only_inbound_and_preserves_zero(self):
        rows = [{"direction":"entrada","status":"Atendida","date":"2026-12-01 08:15:00"},
                {"direction":"entrada","status":"Não atendida","date":"unknown"},
                {"direction":"saida","status":"Atendida","date":"2026-12-01 08:20:00"}]
        summary = summarize_tv_cdr(rows)
        self.assertEqual(summary["received_today"], 2)
        self.assertEqual(summary["answered_today"], 1)
        self.assertEqual(summary["received_hours"][8], 1)
        self.assertEqual(summary["missing_hour"], 1)
        self.assertEqual(summarize_tv_cdr([])["received_today"], 0)
        self.assertEqual(tv_chart([0]*24)[0]["value"], "0")
        self.assertEqual(tv_chart([None]*24), [])

    def test_all_roster_and_queues_render_without_rotation(self):
        queues = [{"code":str(i),"name":"Fila "+str(i),"members":[],"monitored":True} for i in range(9)]
        rows = [{"extension":str(i),"name":"Pessoa "+str(i),"status":"available" if i < 12 else "unregistered",
                 "in_call":False,"registered":i < 12,"queues":[queues[i%9]]} for i in range(40)]
        data = {"queues":queues,"extensions":rows,"indicators":{"available":12,"extensions_in_call":0}}
        report = {"received_today":0,"answered_today":0,"abandoned":None,"average_wait":None}
        result = tv_overview_context(data, (), "", "operational", report, True)
        self.assertEqual(len(result["roster"]),12)
        self.assertEqual(len(result["queue_cards"]),9)
        self.assertEqual({m["key"]:m["value"] for m in result["metrics"]},
                         {"extensions_in_call":"0","available":"12","received_today":"0","answered_today":"0"})
        self.assertEqual(len(tv_overview_context(data, (), "", "all", report, True)["roster"]),40)
        filtered = tv_overview_context(data, ("0","1"), "", "all", report, True)
        self.assertEqual(len(filtered["queue_cards"]),2)
        self.assertIsNone(filtered["received"])
        stale = tv_overview_context(data, (), "", "all", report, False)
        self.assertFalse(stale["roster"])
        self.assertFalse(stale["queue_cards"])
