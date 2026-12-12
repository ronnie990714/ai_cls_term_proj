import unittest
from datetime import datetime,timedelta
from types import SimpleNamespace

from mvp.forecast_maintenance import candidate_improves, mae_groups, qualify_mae
from mvp.market_competition import eat_market_scope, g2b_market_scope, regional_competition


class MaintenanceTests(unittest.TestCase):
    def test_mae_trigger_requires_material_increase(self):
        groups = {"업체 수":{"paired":19,"baseline_mae":20,"ml_mae":90}}
        self.assertEqual(qualify_mae("participants",groups),([],[]))
        row = groups["업체 수"]
        row.update(paired=20,ml_mae=24)
        self.assertEqual(qualify_mae("participants",groups),(["업체 수"],[]))
        row["ml_mae"] = 25
        self.assertEqual(qualify_mae("participants",groups),(["업체 수"],["업체 수"]))

    def test_price_mae_and_promotion_keep_units_separate(self):
        groups = mae_groups("award_amount",{"unit_mae":{
            "kg":{"paired":20,"baseline_mae":10,"ml_mae":13},
            "total":{"paired":100,"baseline_mae":10000,"ml_mae":11000},
        }})
        _,triggered = qualify_mae("award_amount",groups)
        self.assertEqual(triggered,["kg"])
        self.assertFalse(candidate_improves(groups,groups,triggered))
        newer = {**groups,"kg":{**groups["kg"],"ml_mae":12}}
        self.assertTrue(candidate_improves(groups,newer,triggered))
        self.assertFalse(candidate_improves(groups,{**newer,"total":{**groups["total"],"ml_mae":11001}},triggered))

    def test_scope_preserves_districts_and_normalizes_provinces(self):
        expected = (("경기도","전체"),("서울특별시","전체"))
        self.assertEqual(eat_market_scope({"lmtCndtnCd":"지역제한경쟁",
                                         "lmtCndtnCdDtl":"서울/전체, 경기/수원시, 경기/전체"}),expected)
        self.assertEqual(g2b_market_scope(["경기도","서울특별시"]),expected)
        self.assertNotEqual(g2b_market_scope(["경기도 수원시","서울특별시"]),expected)

    def test_regional_rate_uses_matching_openings_and_distinct_firms(self):
        cutoff=datetime(2026,12,12)
        raw={"lmtCndtnCd":"지역제한경쟁","lmtCndtnCdDtl":"경기/전체"}
        notice={"source":"eat","id":42,"published_at":cutoff-timedelta(days=10)}
        def opening(round_id,count,area,days):
            closed=cutoff-timedelta(days=days)
            return SimpleNamespace(subject=SimpleNamespace(notice_id=round_id,cutoff=closed),
                                   participants=count,available=closed+timedelta(hours=5),
                                   raw={**raw,"lmtCndtnCdDtl":area},notice={"round_id":round_id})
        history=[opening(1,10,"경기/전체",5),opening(2,14,"경기/전체",6),opening(3,19,"경기/전체",7),
                 opening(4,90,"경기/수원시",5),opening(5,100,"경기/전체",-1),opening(6,90,"경기/전체",366)]
        def query(sql,params):
            if "bid_notice_raw" in sql:
                payload="<item>"+''.join(f"<{k}>{v}</{k}>" for k,v in raw.items())+"</item>"
                return [{"payload":payload,"fetched_at":cutoff-timedelta(days=1)}]
            self.assertIn("COUNT(DISTINCT bidder_key)",sql)
            self.assertEqual(params,[1,2,3])
            return [{"firms":100}]
        result=regional_competition(query,notice,{"cutoff":cutoff,"ml":{}},lambda:history)
        self.assertEqual((result["expected_participants"],result["observed_firms"],result["participation_pct"],result["grade"]),
                         (14,100,14.0,"보통"))
