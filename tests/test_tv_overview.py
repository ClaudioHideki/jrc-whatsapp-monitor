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
        self.assertEqual(tv_chart([0] * 24)["points"][0]["value"], "0")
        self.assertIsNone(tv_chart([None] * 24))

    def test_received_chart_preserves_zero_and_breaks_at_missing_hours(self):
        chart = tv_chart([0, 3, None, 1] + [None] * 20)
        self.assertEqual(chart["path"], "M20,88 L60,16 M140,64")
        self.assertIsNone(chart["points"][2]["value"])
        self.assertEqual(chart["points"][-1]["hour"], "23h")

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
                         {"extensions_in_call":"0","available":"12","received_today":"0","answered_today":"0",
                          "abandoned":"—","average_wait":"—","total_wait":"—","average_handle":"—","total_handle":"—"})
        self.assertEqual(len(tv_overview_context(data, (), "", "all", report, True)["roster"]),40)
        filtered = tv_overview_context(data, ("0","1"), "", "all", report, True)
        self.assertEqual(len(filtered["queue_cards"]),2)
        self.assertIsNone(filtered["received"])
        stale = tv_overview_context(data, (), "", "all", report, False)
        self.assertFalse(stale["roster"])
        self.assertFalse(stale["queue_cards"])

    def test_nine_cards_preserve_population_and_zero_totals(self):
        data = {"queues":[],"extensions":[],"indicators":{"available":0,"extensions_in_call":0}}
        report = {"abandoned":0,"queue_wait_count":0,"total_wait":0,
                  "abandoned_average_wait":50,"abandoned_total_wait":99,
                  "received_today":8,"answered_today":8,
                  "cdr_average_handle":6,"cdr_total_handle":45,"average_handle":None,"total_handle":0}
        metrics = {m["key"]:m for m in tv_overview_context(data, (), "", "all", report, True)["metrics"]}
        self.assertEqual(len(metrics), 9)
        self.assertEqual(metrics["average_wait"]["value"], "—")
        self.assertEqual(metrics["average_wait"]["source"], "Sem registros de fila")
        self.assertEqual(metrics["total_wait"]["value"], "00:00:00")
        self.assertEqual(metrics["total_handle"]["value"], "00:00:45")
        self.assertEqual(metrics["average_handle"]["value"], "00:00:06")
        self.assertEqual([metrics[key]["title"] for key in ("total_wait", "average_handle", "total_handle")], ["TTE", "TMA", "TTA"])
        self.assertEqual(metrics["average_handle"]["source"], "")
        self.assertEqual(metrics["total_handle"]["source"], "")
        failed = {m["key"]:m for m in tv_overview_context(data, (), "", "all", report, False)["metrics"]}
        self.assertTrue(all(m["value"]=="—" for m in failed.values()))
        general = dict(report, average_wait=10, total_wait=20)
        metrics = {m["key"]:m for m in tv_overview_context(data, (), "", "all", general, True)["metrics"]}
        self.assertEqual(metrics["average_wait"]["value"], "00:00:10")
        self.assertEqual(metrics["average_wait"]["source"], "Filas")

    def test_cdr_times_confirmed_seconds_and_missing_values(self):
        rows = [{"direction":"entrada","status":"Atendida","date":"2026-12-01 09:00:00","answer_seconds":v}
                for v in (8,7,7,8,4,2,2,7)]
        rows.append({"direction":"interno","status":"Atendida","answer_seconds":7})
        result = summarize_tv_cdr(rows)
        self.assertEqual(result["answered_today"], 8)
        self.assertEqual(result["cdr_total_handle"], 45)
        self.assertEqual(result["cdr_average_handle"], 6)
        self.assertEqual(summarize_tv_cdr([])["cdr_total_handle"], 0)
        self.assertIsNone(summarize_tv_cdr([])["cdr_average_handle"])
        rows[0]["answer_seconds"] = None
        self.assertIsNone(summarize_tv_cdr(rows)["cdr_total_handle"])
        self.assertIsNone(summarize_tv_cdr(rows)["cdr_average_handle"])
