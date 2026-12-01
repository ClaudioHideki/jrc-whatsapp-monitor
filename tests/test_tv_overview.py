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

    def test_fallback_wait_labels_and_zero_totals(self):
        data = {"queues":[],"extensions":[],"indicators":{"available":0,"extensions_in_call":0}}
        report = {"abandoned":2,"abandoned_average_wait":50,"abandoned_total_wait":99,
                  "average_handle":406,"total_handle":7312}
        metrics = {m["key"]:m for m in tv_overview_context(data, (), "", "all", report, True)["metrics"]}
        self.assertEqual(metrics["average_wait"]["title"], "Espera média (abandonos)")
        self.assertEqual(metrics["average_wait"]["value"], "00:00:50")
        self.assertEqual(metrics["total_wait"]["title"], "Espera total (abandonos)")
        self.assertEqual(metrics["total_wait"]["value"], "00:01:39")
        self.assertEqual(metrics["total_handle"]["value"], "02:01:52")
        general = dict(report, average_wait=10, total_wait=20)
        metrics = {m["key"]:m for m in tv_overview_context(data, (), "", "all", general, True)["metrics"]}
        self.assertEqual(metrics["average_wait"]["title"], "Espera média")
        self.assertEqual(metrics["average_wait"]["value"], "00:00:10")
        empty = {"abandoned":0,"total_handle":0,"abandoned_total_wait":0}
        metrics = {m["key"]:m for m in tv_overview_context(data, (), "", "all", empty, True)["metrics"]}
        self.assertNotIn("average_wait", metrics)
        self.assertNotIn("average_handle", metrics)
        self.assertEqual(metrics["total_handle"]["value"], "00:00:00")
