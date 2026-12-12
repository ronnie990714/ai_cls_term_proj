"""Train and validate source-specific models against the running statistical estimator."""
import argparse
from collections import defaultdict
from datetime import datetime, time
import json
from statistics import mean

from mvp.app import estimate, rows
from mvp.forecast_data import LEGACY_HISTORY, openings
from mvp.forecast_model import FEATURE_VERSION, TARGETS, fit, historical_features, predict
from mvp.forecast_maintenance import RETRAIN_LOCK
from scripts.import_bid_submissions import connect

BASELINE_FIELD = {"participants":"competitors", "award_amount":"center"}
COMPACT = {
    "amount_log","lead_hours_log","historical_center","recent_center","category_center",
    "institution_center","comparable_center","past_bid_ratio","past_bid_spread","minimum_rate","is_unit",
    "mechanism_center",
}


def boundaries(labeled):
    days = [row.subject.cutoff.date() for row in labeled]
    distinct = sorted(set(days))
    if len(distinct) < 3:
        raise ValueError("three distinct closing days are required")
    split = distinct.index(days[len(days)*60//100])
    split = min(len(distinct)-2,max(1,split))
    test = min(len(distinct)-1,max(split+1,distinct.index(days[len(days)*80//100])))
    return datetime.combine(distinct[split],time.min),datetime.combine(distinct[test],time.min)


def partition(history, target):
    labeled = sorted((row for row in history if getattr(row,target) is not None),key=lambda row:row.subject.cutoff)
    validation_begin,test_begin = boundaries(labeled)
    records = []
    for row in labeled:
        features = historical_features(row.subject,history,target)
        records.append((row,features,getattr(row,target)))
    train = [record for record in records if record[0].subject.cutoff < validation_begin
             and record[0].available < validation_begin and record[1] is not None]
    validation = [record for record in records if validation_begin <= record[0].subject.cutoff < test_begin
                  and record[0].available < test_begin and record[1] is not None]
    holdout = [record for record in records if record[0].subject.cutoff >= test_begin]
    return train,validation,holdout,validation_begin,test_begin


def error(target, actual, predicted):
    return abs(actual-predicted) if target == "participants" else 100*abs(predicted/actual-1)


def trim(records, keys):
    return [(row,{name:value for name,value in features.items() if keys is None or name in keys},label)
            for row,features,label in records]


def select_model(train, validation, target):
    candidates = []
    thin = target == "award_amount" and len(train)<12
    scopes = {"thin": {"historical_center","past_bid_ratio"}} if thin else {"compact":COMPACT, "full":None}
    for mode,keys in scopes.items():
        inputs = trim(train,keys)
        for alpha in ((20,100,400) if thin else (1,10,50,200,1000)):
            for transform in (("log","level") if target == "participants" else ("ratio",)):
                model = fit(inputs,target,alpha,transform)
                score = mean(error(target,label,predict(model,row.subject,feat)) for row,feat,label in validation)
                candidates.append((score,mode,alpha,transform))
    score,mode,alpha,transform = min(candidates)
    return score,mode,scopes[mode],alpha,transform


def evaluate(model, target, holdout, legacy):
    count_ml = count_baseline = 0
    score_ml,score_baseline = [],[]
    all_ml,all_baseline = [],[]
    per_unit = defaultdict(list)
    for row,features,actual in holdout:
        baseline = estimate(row.notice,row.raw,historical_rows=legacy,as_of=row.subject.cutoff)
        standard = baseline[BASELINE_FIELD[target]]
        # Do not compare monetary predictions of different units when notice revisions differ.
        if target == "award_amount" and (baseline["price_type"],baseline["price_unit"]) != row.subject.price_group:
            standard = None
        prediction = predict(model,row.subject,features) if features is not None else None
        count_baseline += standard is not None
        count_ml += prediction is not None
        if prediction is not None:
            all_ml.append(error(target,actual,prediction))
        if standard is not None:
            all_baseline.append(error(target,actual,float(standard)))
        if prediction is None or standard is None:
            continue
        score_ml.append(error(target,actual,prediction))
        score_baseline.append(error(target,actual,float(standard)))
        if target == "award_amount":
            unit = row.subject.price_group[1] or "total"
            per_unit[unit].append((abs(actual-float(standard)),abs(actual-prediction)))
    metric = "MAE" if target == "participants" else "MAPE%"
    baseline_error = mean(score_baseline) if score_baseline else None
    ml_error = mean(score_ml) if score_ml else None
    if ml_error is None:
        comparison = "unavailable"
    elif abs(ml_error-baseline_error) < 1e-9:
        comparison = "tied"
    elif ml_error < baseline_error:
        comparison = "improved"
    else:
        comparison = "worse"
    units = {unit:{"paired":len(errors),"baseline_mae":mean(x for x,_ in errors),"ml_mae":mean(y for _,y in errors)}
             for unit,errors in per_unit.items()}
    return {"metric":metric,"test":len(holdout),"paired":len(score_ml),"baseline_coverage":count_baseline,
            "ml_coverage":count_ml,"baseline_error":baseline_error,"ml_error":ml_error,
            "comparison":comparison,"unit_mae":units,
            "all_ml_error":mean(all_ml) if all_ml else None,
            "all_baseline_error":mean(all_baseline) if all_baseline else None}


def fit_candidate(train, validation, target):
    validation_error,mode,keys,alpha,transform = select_model(train,validation,target)
    return fit(trim(train+validation,keys),target,alpha,transform), {
        "validation_error":validation_error,"alpha":alpha,"features":mode,"transform":transform,
    }


def validate(source, history, target, legacy):
    train,validation,holdout,validation_begin,test_begin = partition(history,target)
    minimum = 4 if target == "award_amount" else 8
    if len(train)<minimum or len(validation)<3 or not holdout:
        raise ValueError(f"{source}/{target}: not enough publishable train/validation/holdout records"
                         f" ({len(train)}/{len(validation)}/{len(holdout)})")
    final,selection = fit_candidate(train,validation,target)
    outcome = evaluate(final,target,holdout,legacy)
    outcome.update(selection,source=source,target=target,train=len(train),validation=len(validation),
                   validation_begin=validation_begin.isoformat(),holdout_begin=test_begin.isoformat(),
                   holdout_end=holdout[-1][0].subject.cutoff.isoformat())
    return final,test_begin,outcome


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",choices=("g2b","eat"))
    parser.add_argument("--save",action="store_true",help="Save the tested pre-holdout models for app review")
    args = parser.parse_args()
    results = []
    failed = False
    legacy = rows(LEGACY_HISTORY)
    for source in ([args.source] if args.source else ("g2b","eat")):
        history = list(openings(rows,source))
        for target in TARGETS:
            try:
                model,freeze,metrics = validate(source,history,target,legacy)
            except ValueError as error:
                print(json.dumps({"source":source,"target":target,"error":str(error)},ensure_ascii=False),flush=True)
                failed = True
                continue
            results.append((source,target,FEATURE_VERSION,freeze,json.dumps(model,allow_nan=False),
                            json.dumps(metrics,allow_nan=False)))
            print(json.dumps(metrics,ensure_ascii=False,allow_nan=False),flush=True)
    if args.save and results:
        with connect() as db,db.cursor() as cursor:
            cursor.execute("SELECT GET_LOCK(%s,0) AS acquired",(RETRAIN_LOCK,))
            if cursor.fetchone()["acquired"] != 1:
                raise SystemExit("모델 재학습 중입니다. 완료 후 다시 저장하세요.")
            cursor.executemany("""
                INSERT INTO bid_forecast_model (source,target,feature_version,validation_end,model_json,holdout_json)
                VALUES (%s,%s,%s,%s,%s,%s)
                ON DUPLICATE KEY UPDATE feature_version=VALUES(feature_version),validation_end=VALUES(validation_end),
                  model_json=VALUES(model_json),holdout_json=VALUES(holdout_json),created_at=NOW()
            """, results)
            db.commit()
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
