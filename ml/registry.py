"""Model registry: versions, champion / challenger stages, audit trail.

Rules (the whole point of having a registry):
  * a new model never replaces the champion just because it is newer;
  * champion and challenger are scored on the SAME holdout, then the difference is tested;
  * every promotion, rejection and retirement is written to ml.model_events with its numbers.
"""
import json
import pickle

from psycopg.types.json import Jsonb

from . import db


def _j(x):
    return Jsonb(json.loads(json.dumps(x, default=float)))


def next_version(task, name):
    df = db.q("select coalesce(max(version),0)+1 as v from ml.model_registry where task=%s and name=%s", (task, name))
    return int(df.iloc[0]["v"])


def log(task, model_id, action, detail=None):
    with db.connect() as c:
        c.execute("insert into ml.model_events (task, model_id, action, detail) values (%s,%s,%s,%s)",
                  (task, model_id, action, _j(detail or {})))
        c.commit()


def save(task, name, model, metrics, reference, train_runs, train_rows, stage="challenger", note=None):
    version = next_version(task, name)
    with db.connect() as c:
        mid = c.execute(
            """insert into ml.model_registry (task,name,version,stage,train_runs,train_rows,metrics,reference,artifact,note)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning model_id""",
            (task, name, version, stage, _j(train_runs), train_rows, _j(metrics), _j(reference),
             pickle.dumps(model), note)).fetchone()[0]
        c.commit()
    log(task, mid, "trained", dict(name=name, version=version, stage=stage))
    return mid


def set_stage(model_id, stage):
    with db.connect() as c:
        c.execute("update ml.model_registry set stage=%s where model_id=%s", (stage, model_id))
        c.commit()


def champion(task):
    """(row dict, model object) of the champion, or (None, None)."""
    df = db.q("select * from ml.model_registry where task=%s and stage='champion' order by model_id desc limit 1", (task,))
    if df.empty:
        return None, None
    row = df.iloc[0].to_dict()
    return row, pickle.loads(bytes(row.pop("artifact")))


def load(model_id):
    df = db.q("select * from ml.model_registry where model_id=%s", (model_id,))
    row = df.iloc[0].to_dict()
    return row, pickle.loads(bytes(row.pop("artifact")))


def listing(task=None):
    sql = ("select model_id, task, name, version, stage, created_at, train_rows, metrics, note "
           "from ml.model_registry" + (" where task=%s" if task else "") + " order by task, model_id desc")
    return db.q(sql, (task,) if task else None)


def save_evaluation(task, model_id, holdout, metrics, curves=None):
    with db.connect() as c:
        c.execute("insert into ml.evaluations (task, model_id, holdout, metrics, curves) values (%s,%s,%s,%s,%s)",
                  (task, model_id, _j(holdout), _j(metrics), _j(curves or {})))
        c.commit()


def promote_decision(delta_mean, ci_lo, rel_gain, min_rel=0.003):
    """Pure rule: challenger wins only if it is better on average, the paired 90% interval clears zero,
    and the gain is not trivially small. Returns (promote, reason)."""
    if delta_mean <= 0:
        return False, "no better than the champion on the shared holdout"
    if ci_lo <= 0:
        return False, "better on average, but the paired 90% interval includes zero (could be luck)"
    if rel_gain < min_rel:
        return False, f"statistically better but only {rel_gain:.2%}; not worth a swap"
    return True, "better on the shared holdout with a paired 90% interval above zero"


def apply_cycle(task, champion_row, results, decisions):
    """Write the outcome of a training cycle.
    results: list of dict(model_id, name); decisions: dict model_id -> ('champion'|'challenger'|'archived', why)."""
    for mid, (stage, why) in decisions.items():
        if stage == "champion" and champion_row is not None and int(champion_row["model_id"]) != mid:
            set_stage(int(champion_row["model_id"]), "archived")
            log(task, int(champion_row["model_id"]), "retired", dict(replaced_by=mid))
        set_stage(mid, stage)
        log(task, mid, {"champion": "promoted", "challenger": "kept_as_challenger", "archived": "rejected"}[stage],
            dict(reason=why))
