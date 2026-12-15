"""赛季 2019–22 拟合校准，23–24 选模型。其后才允许读取复查及年总目标。"""

from collections import defaultdict
from dataclasses import asdict

import numpy as np
from scipy.special import expit

from analytics.models.calibration import BASE, Calibration
from kpl_core.dataset import SHA256, VERSION, digest

from ..shared.files import dump, write_csv
from .records import read

GATE = {
    "protocol": "history", "split": "replication", "minimum_events": 3, "max_ece5": .05,
    "criteria": ["upper95<0", "delta_brier<0", "macro_delta<0", "wins>half",
                 "finals_delta<=0", "finals_brier<=0"],
}
CANDIDATES = {
    "priority": ("priority",),
    "broad": ("broad",),
    "hero": ("hero",),
    "mix": ("priority", "broad", "hero"),
    "comfort": ("priority", "broad", "hero", "broad_mastery", "mastery"),
    "pairs": ("priority", "broad", "hero", "broad_mastery", "mastery", "broad_pairs", "pairs"),
    "rank6": ("priority", "broad", "hero", "broad_mastery", "mastery", "broad_latent", "latent"),
}


def sample(rows):
    probs = {key: np.array([r[key] for r in rows]) for key in ("players", *BASE)}
    labels = np.array([r["outcome"] for r in rows])
    return probs, labels


def _winner(checks):
    best = min(item["loss"] for item in checks)
    return min((r for r in checks if r["loss"] <= best + .0002),
               key=lambda r: (r["components"], r["loss"]))["candidate"]


def select(rows, *, replay=False):
    if not rows or any(r["league"][:4] > "2024" or r["split"] != "development" for r in rows):
        raise ValueError("禁止用复查集、年总或 2026 短窗拟合校准")
    train = [r for r in rows if r["league"][:4] <= "2022"]
    validation = [r for r in rows if r["league"][:4] > "2022"]
    if max(r["day"] for r in train) >= min(r["day"] for r in validation):
        raise ValueError("校准时间交叠")
    source, test = sample(train), sample(validation)
    checks = []
    for name, components in CANDIDATES.items():
        cal = Calibration.fit(*source, components)
        p, y = test
        pre = cal.pre(p["players"])
        post = cal.post(p)
        loss = lambda z: np.mean(np.logaddexp(0, z)-y*z)
        brier = lambda z: np.mean((expit(z)-y)**2)
        checks.append(dict(candidate=name, n=len(y), components=len(components), pre_loss=loss(pre),
                           loss=loss(post), pre_brier=brier(pre), brier=brier(post)))
    # 性能接近时取更简单者。即使没有正向改善，也留下实验模型用于检验，不授权上线。
    # 逐手模拟只接受英雄可加项。保留无此限制时的胜者，供已知首发的锁阵对照。
    unrestricted = _winner(checks)
    for r in checks:
        r["unrestricted"] = int(r["candidate"] == unrestricted)
        r["eligible"] = int(not replay or set(CANDIDATES[r["candidate"]]) <= {"priority", "hero", "broad"})
    chosen = _winner([r for r in checks if r["eligible"]])
    model = Calibration.fit(*sample(rows), CANDIDATES[chosen])
    return chosen, model, checks


def lock(batch):
    groups = defaultdict(list)
    source = batch / "development.csv.gz"
    for r in read(source):
        groups[r["protocol"]].append(r)
    if set(groups) != {"transfer", "recent", "history"}:
        raise ValueError("开发集时间方案不完整")
    chosen, comparison = {}, []
    for protocol, rows in groups.items():
        name, model, checks = select(rows, replay=protocol in {"history", "recent"})
        comparison.extend(dict(protocol=protocol, chosen=int(r["candidate"]==name), **r) for r in checks)
        chosen[protocol] = dict(recipe=name, n=len(rows), through=max(r["day"] for r in rows),
                                calibration=asdict(model))
        other, = [r["candidate"] for r in checks if r["unrestricted"]]
        if other != name:
            alternate = Calibration.fit(*sample(rows), CANDIDATES[other])
            chosen[protocol]["lineup_only"] = dict(recipe=other, calibration=asdict(alternate))
    write_csv(batch / "selection.csv", comparison)
    frozen = dict(version=VERSION, sha256=SHA256, fit_sha256=digest(source),
                  primary="history", gate=GATE, frozen_calibration="recent", methods=chosen)
    dump(batch / "lock.json", frozen)
    return frozen


def calibration(lock, protocol):
    if lock["version"] != VERSION or lock["sha256"] != SHA256:
        raise ValueError("校准参数与比赛库不匹配")
    if protocol == "frozen":
        protocol = lock["frozen_calibration"]
    return Calibration(**lock["methods"][protocol]["calibration"])
