"""Regularized regressors over public notices and as-of historical opening features."""
from datetime import timedelta
import json
from math import exp, expm1, log, log1p, pi, sin, cos, sqrt
from statistics import mean, median

from mvp.forecast_data import metadata_at, openings, subject_for

TARGETS = ("participants", "award_amount")
FEATURE_VERSION = 1


def shrink(values, fallback):
    if not values:
        return fallback
    weight = len(values)/(len(values)+4)
    return weight*median(values)+(1-weight)*fallback


def similar_basis(first, second):
    return first > 0 and second > 0 and first/2 <= second <= first*2


def historical_features(subject, history, target):
    past = [item for item in history if item.subject.source == subject.source
            and item.subject.notice_id != subject.notice_id
            and item.subject.cutoff < subject.cutoff and item.available < subject.cutoff]
    if target == "participants":
        past = [row for row in past if row.participants is not None]
        if len(past) < 5:
            return None
        basis = subject.notice_basis
        basis_for = lambda row: row.subject.notice_basis
        value_for = lambda row: log1p(row.participants)
    else:
        past = [row for row in past if row.award_amount is not None and row.subject.price_group == subject.price_group]
        if len(past) < 3 or not subject.price_basis:
            return None
        basis = subject.price_basis
        basis_for = lambda row: row.subject.price_basis
        value_for = lambda row: log(row.award_amount/row.subject.price_basis)

    values = [value_for(row) for row in past]
    center = median(values)
    recent_limit = subject.cutoff-timedelta(days=30)
    recent = [value_for(row) for row in past if row.available >= recent_limit]
    category = [value_for(row) for row in past if row.subject.category == subject.category]
    institution = [value_for(row) for row in past
                   if subject.institution and row.subject.institution == subject.institution]
    mechanism = [value_for(row) for row in past if subject.mechanism and row.subject.mechanism == subject.mechanism]
    comparable = [row for row in past if similar_basis(basis, basis_for(row))]
    comparable_values = [value_for(row) for row in comparable]
    market = comparable or past
    market_bids = [log(row.market_ratio) for row in market if row.market_ratio]
    market_spreads = [row.market_spread for row in market if row.market_spread is not None]
    lead = (subject.cutoff-subject.published_at).total_seconds()/3600 if subject.published_at else 0
    return {
        "amount_log": log1p(basis),
        "lead_hours_log": log1p(max(0,lead)),
        "weekday_sin": sin(2*pi*subject.cutoff.weekday()/7),
        "weekday_cos": cos(2*pi*subject.cutoff.weekday()/7),
        "historical_center": center,
        "recent_center": shrink(recent, center),
        "category_center": shrink(category, center),
        "institution_center": shrink(institution, center),
        "mechanism_center": shrink(mechanism, center),
        "comparable_center": shrink(comparable_values, center),
        "pool_log_count": log1p(len(past)),
        "recent_log_count": log1p(len(recent)),
        "comparable_log_count": log1p(len(comparable)),
        "institution_log_count": log1p(len(institution)),
        "past_bid_ratio": median(market_bids) if market_bids else 0,
        "past_bid_spread": median(market_spreads) if market_spreads else 0,
        "past_bid_log_count": log1p(len(market_bids)),
        "is_unit": int(bool(subject.price_group and subject.price_group[0]=="unit")),
        "minimum_rate": subject.lower_rate/100,
    }


def solve(matrix, target):
    """Solve the small regularized normal equations with pivoted elimination."""
    size = len(target)
    system = [list(row)+[target[i]] for i,row in enumerate(matrix)]
    for i in range(size):
        pivot = max(range(i,size), key=lambda j: abs(system[j][i]))
        system[i], system[pivot] = system[pivot], system[i]
        scale = system[i][i]
        system[i] = [value/scale for value in system[i]]
        for index in range(i+1,size):
            factor = system[index][i]
            system[index] = [value-factor*coef for value,coef in zip(system[index],system[i],strict=True)]
    result = [0.0]*size
    for i in reversed(range(size)):
        result[i] = system[i][-1]-sum(system[i][j]*result[j] for j in range(i+1,size))
    return result


def fit(records, target, alpha, transform):
    keys = list(records[0][1])
    columns = [[features[key] for _,features,_ in records] for key in keys]
    centers = [mean(column) for column in columns]
    scales = [max(1e-7,sqrt(mean((value-center)**2 for value in column)))
              for center,column in zip(centers,columns,strict=True)]
    data = [[(value-center)/scale for value,center,scale in zip(row,centers,scales,strict=True)]
            for row in zip(*columns, strict=True)]
    if target == "award_amount":
        values = [log(label/opening.subject.price_basis) for opening,_,label in records]
    elif transform == "log":
        values = [log1p(label) for _,_,label in records]
    else:
        values = [label for _,_,label in records]
    intercept = mean(values)
    size = len(keys)
    matrix = [[0.0]*size for _ in keys]
    rhs = [0.0]*size
    for row,value in zip(data,values,strict=True):
        for i,feature in enumerate(row):
            rhs[i] += feature*(value-intercept)
            for j in range(i,size):
                matrix[i][j] += feature*row[j]
    for i in range(size):
        matrix[i][i] += alpha
        for j in range(i+1,size):
            matrix[j][i] = matrix[i][j]
    return {"keys":keys,"centers":centers,"scales":scales,"weights":solve(matrix,rhs),
            "intercept":intercept,"alpha":alpha,"target":target,"transform":transform}


def predict(model, subject, features):
    normalized = ((features[key]-center)/scale
                  for key,center,scale in zip(model["keys"],model["centers"],model["scales"],strict=True))
    score = model["intercept"]+sum(max(-6,min(6,value))*weight
                                    for value,weight in zip(normalized,model["weights"],strict=True))
    if model["target"] == "participants":
        return max(1,round(expm1(max(0,min(8,score))) if model["transform"] == "log" else score))
    estimate = subject.price_basis*exp(max(-2,min(1,score)))
    return round(estimate,2 if subject.price_group[0] == "unit" else 0)


def live_forecast(query, notice, cutoff, history=None):
    if not cutoff:
        return {}
    models = query("""
        SELECT target,model_json,validation_end,holdout_json
        FROM bid_forecast_model
        WHERE source=%s AND feature_version=%s AND validation_end<=%s
    """, (notice["source"], FEATURE_VERSION, cutoff))
    if not models:
        return {}
    raw = metadata_at(query, notice, cutoff)
    if raw is None:
        return {}
    subject = subject_for(notice, raw, cutoff)
    history = history() if history is not None else list(openings(query, notice["source"]))
    result = {}
    for row in models:
        target = row["target"]
        features = historical_features(subject, history, target)
        if features is not None:
            metric = json.loads(row["holdout_json"])
            result[target] = {
                "value":predict(json.loads(row["model_json"]), subject, features),
                "comparison":metric["comparison"],
                "evaluation_samples":metric["paired"],
            }
    if "award_amount" in result:
        result["award_amount"]["unit"] = subject.price_group[1]
    return result
