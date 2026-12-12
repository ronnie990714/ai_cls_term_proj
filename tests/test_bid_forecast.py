import unittest
from dataclasses import replace
from datetime import datetime,timedelta

from mvp.forecast_data import Opening, Subject, choose_metadata
from mvp.forecast_model import fit, historical_features, predict
from scripts.train_bid_forecasts import partition, select_model


BASE = datetime(2025,10,10,10)


def subject(notice_id, day):
    return Subject(notice_id,"g2b",BASE+timedelta(days=day),BASE+timedelta(days=day-1),
                   "org","육류","제한",100,100,("unit","kg"),88)


def opening(notice_id, day, delay=0.5):
    s=subject(notice_id,day)
    return Opening(s,s.cutoff+timedelta(days=delay),6,90,0.94,0.1,{},{})


class ForecastTests(unittest.TestCase):
    def test_history_ignores_self_and_results_unavailable_at_cutoff(self):
        past=[opening(i,i) for i in range(5)]
        target=subject(6,6)
        own=replace(opening(6,0),participants=999999)
        delayed=replace(opening(7,4,delay=2),participants=999999)
        future=replace(opening(8,7),participants=999999)
        self.assertEqual(historical_features(target,past,"participants"),
                         historical_features(target,past+[own,delayed,future],"participants"))

    def test_partition_keeps_closing_days_together_and_training_labels_precede_test(self):
        history=[opening(i,i//4,delay=0.5 if i%4 else 3) for i in range(96)]
        train,validation,test,valid_start,test_start=partition(history,"participants")
        self.assertTrue(train and validation and test)
        self.assertTrue(all(row.available<valid_start and row.subject.cutoff<valid_start for row,_,_ in train))
        self.assertTrue(all(row.available<test_start and valid_start<=row.subject.cutoff<test_start for row,_,_ in validation))
        self.assertTrue(all(row.subject.cutoff>=test_start for row,_,_ in test))

    def test_archive_does_not_use_unresolved_future_revision(self):
        notice={"source":"g2b","published_at":BASE-timedelta(days=1)}
        first={"payload":'{"first":true}',"fetched_at":BASE+timedelta(days=2)}
        second={"payload":'{"second":true}',"fetched_at":BASE+timedelta(days=3)}
        self.assertIsNone(choose_metadata(notice,[first,second],BASE))
        self.assertEqual(choose_metadata(notice,[first],BASE),{"first":True})

    def test_sparse_price_uses_two_features_and_finite_estimate(self):
        rows=[(opening(i,i),{"historical_center":-0.10+i*0.01,"past_bid_ratio":-0.05,"noise":400*i},90+i)
              for i in range(7)]
        _,mode,keys,alpha,transform=select_model(rows[:4],rows[4:],"award_amount")
        self.assertEqual(mode,"thin")
        self.assertEqual(keys,{"historical_center","past_bid_ratio"})
        model=fit([(r,{key:v for key,v in values.items() if key in keys},label)
                   for r,values,label in rows],"award_amount",alpha,transform)
        self.assertGreater(predict(model,rows[-1][0].subject,rows[-1][1]),0)
