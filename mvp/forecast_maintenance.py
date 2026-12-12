"""MAE-based model maintenance using the same time-ordered evaluation as training."""
import json

from mvp.forecast_data import LEGACY_HISTORY, openings
from mvp.forecast_model import FEATURE_VERSION

RETRAIN_LOCK = "bid_forecast_retraining"
MIN_PAIRED = 20
RELATIVE_GAP = 0.20
ABSOLUTE_GAP = {"participants": 5, "award_amount": 1}

MESSAGES = {
    "insufficient": "같은 기준으로 비교할 실제 결과가 부족합니다.",
    "not_needed": "기준선 대비 MAE 차이가 설정한 재학습 기준에 도달하지 않았습니다.",
    "kept": "재학습을 완료했습니다. 같은 시험 공고에서 후보 MAE가 개선되지 않아 기존 모델을 사용합니다.",
    "promoted": "재학습한 모델의 MAE가 개선되어 적용했습니다.",
    "failed": "재학습을 완료하지 못했습니다. 기존 모델을 사용합니다.",
    "running": "검증과 재학습 조건을 확인하고 있습니다.",
}


class RetrainingBusy(RuntimeError):
    pass


def mae_groups(target, metrics):
    if target == "participants":
        if metrics.get("baseline_error") is None or metrics.get("ml_error") is None:
            return {}
        return {"업체 수": {"paired":metrics["paired"],"baseline_mae":metrics["baseline_error"],
                         "ml_mae":metrics["ml_error"]}}
    return metrics.get("unit_mae",{})


def qualify_mae(target, groups):
    eligible = [name for name,row in groups.items() if row["paired"] >= MIN_PAIRED]
    return eligible, [name for name in eligible if
                      groups[name]["ml_mae"]-groups[name]["baseline_mae"] >=
                      max(ABSOLUTE_GAP[target], RELATIVE_GAP*groups[name]["baseline_mae"])]


def candidate_improves(incumbent, candidate, triggered):
    # Preserve coverage and require no regression in any directly comparable group.
    return (all(name in candidate and candidate[name]["paired"] == item["paired"]
                and candidate[name]["ml_mae"] <= item["ml_mae"] for name,item in incumbent.items())
            and any(candidate[name]["ml_mae"] < incumbent[name]["ml_mae"] for name in triggered))


def evaluate_and_retrain(query, cursor, source, target):
    from scripts.train_bid_forecasts import evaluate, fit_candidate, partition

    cursor.execute("""
        SELECT model_json,validation_end FROM bid_forecast_model
        WHERE source=%s AND target=%s AND feature_version=%s
    """, (source,target,FEATURE_VERSION))
    deployed = cursor.fetchone()
    if not deployed:
        return "insufficient", {"reason":"저장된 비교 모델이 없습니다. 먼저 초기 학습을 실행하세요."}
    history = list(openings(query,source))
    try:
        train,validation,holdout,validation_begin,test_begin = partition(history,target)
    except ValueError:
        return "insufficient", {}
    comparable = [row for row in holdout if row[0].subject.cutoff >= deployed["validation_end"]]
    legacy = query(LEGACY_HISTORY + " AND n.source=%s", (source,))
    current = mae_groups(target,evaluate(json.loads(deployed["model_json"]),target,comparable,legacy))
    eligible,triggered = qualify_mae(target,current)
    result = {"current_mae":current,"triggered_units":triggered,"test_notices":len(comparable)}
    if not eligible or len(train)<(4 if target=="award_amount" else 8) or len(validation)<3:
        return "insufficient", result
    if not triggered:
        return "not_needed", result

    model,selection = fit_candidate(train,validation,target)
    metrics = evaluate(model,target,comparable,legacy)
    candidate = mae_groups(target,metrics)
    result["candidate_mae"] = candidate
    if not candidate_improves(current,candidate,triggered):
        return "kept", result

    metrics.update(selection,source=source,target=target,train=len(train),validation=len(validation),
                   validation_begin=validation_begin.isoformat(),holdout_begin=comparable[0][0].subject.cutoff.isoformat(),
                   holdout_end=comparable[-1][0].subject.cutoff.isoformat())
    cursor.execute("""
        UPDATE bid_forecast_model
        SET model_json=%s,holdout_json=%s,validation_end=%s,created_at=NOW()
        WHERE source=%s AND target=%s AND feature_version=%s
    """, (json.dumps(model,allow_nan=False),json.dumps(metrics,allow_nan=False),test_begin,
          source,target,FEATURE_VERSION))
    return "promoted", result


def run_retraining(connect, query, source, target):
    with connect() as db, db.cursor() as cursor:
        cursor.execute("SELECT GET_LOCK(%s,0) AS acquired",(RETRAIN_LOCK,))
        if cursor.fetchone()["acquired"] != 1:
            raise RetrainingBusy
        try:
            cursor.execute("""
                UPDATE bid_forecast_retraining SET status='failed',finished_at=NOW(6)
                WHERE status='running'
            """)
            cursor.execute("""
                INSERT INTO bid_forecast_retraining (source,target,status) VALUES (%s,%s,'running')
            """, (source,target))
            run_id = cursor.lastrowid
            db.commit()
            try:
                status, result = evaluate_and_retrain(query,cursor,source,target)
                cursor.execute("""
                    UPDATE bid_forecast_retraining SET status=%s,result_json=%s,finished_at=NOW(6)
                    WHERE id=%s
                """, (status,json.dumps(result,allow_nan=False),run_id))
                db.commit()
            except Exception:
                db.rollback()
                cursor.execute("UPDATE bid_forecast_retraining SET status='failed',finished_at=NOW(6) WHERE id=%s",
                               (run_id,))
                db.commit()
                raise
        finally:
            cursor.execute("DO RELEASE_LOCK(%s)",(RETRAIN_LOCK,))
    return {"id":run_id,"source":source,"target":target,"status":status,"message":MESSAGES[status],**result}


def retraining_state(query, source):
    models = query("SELECT target,holdout_json FROM bid_forecast_model WHERE source=%s AND feature_version=%s",
                   (source,FEATURE_VERSION))
    history = query("""
        SELECT r.target,r.status,r.result_json,r.finished_at
        FROM bid_forecast_retraining r
        WHERE r.source=%s AND r.id=(SELECT MAX(p.id) FROM bid_forecast_retraining p WHERE p.source=r.source AND p.target=r.target)
    """, (source,))
    return {"models":{row["target"]:mae_groups(row["target"],json.loads(row["holdout_json"])) for row in models},
            "latest":{row["target"]:{"status":row["status"],"message":MESSAGES[row["status"]],
                     "finished_at":row["finished_at"],**json.loads(row["result_json"] or "{}")} for row in history}}
