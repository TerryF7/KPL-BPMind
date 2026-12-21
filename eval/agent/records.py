"""批次与题面绑定。按整段对话原子保存，已尝试的失败不重抽。"""

import fcntl
import hashlib
import json
import os
import re
import subprocess
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from kpl_core import dataset
from bpmind.tools.preference import enabled

from .schemas import Case, Manifest, Observation

ROOT = Path(__file__).resolve().parents[2]
ANSWERS = ROOT / "data/assessment/agent"
REPORTS = ROOT / "data/verification/agent"


def directory(name, *, reports=False):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", name):
        raise ValueError("批次名仅支持 1–80 个英文字母、数字、下划线或连字符")
    path = (REPORTS if reports else ANSWERS) / name
    if path.is_symlink():
        raise ValueError("批次目录不能是符号链接")
    return path


def digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _files(files):
    return digest({str(file.relative_to(ROOT)): dataset.digest(file) for file in files})


def data_key(suite):
    if suite == "synthetic":
        return digest("synthetic")
    key = [dataset.VERSION, dataset.SHA256]
    if suite in {"all", "review", "diverse"}:
        from analytics.catalog import full_candidates

        snapshot = next(full_candidates(), None)
        if not snapshot:
            raise ValueError("缺少复盘快照")
        key.append(dataset.digest(snapshot[0]))
    return digest(key)


def plan_key(cases: list[Case]):
    return digest([c.model_dump(exclude={"turns": {"__all__": {"reply"}}}) for c in cases])


def source_version():
    backend = ROOT / "backend/bpmind"
    source = [backend, ROOT / "backend/kpl_core", ROOT / "analytics", ROOT / "eval/agent"]
    revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    code = _files([p for root in source for p in root.rglob("*.py")] + [ROOT / "uv.lock"])
    return code, revision.stdout.strip()


def manifest(run, suite, cases, connection=None, budget=None):
    code, revision = source_version()
    backend = ROOT / "backend/bpmind"
    prompts = [backend / name for name in ("model/prompts.py", "services/analysis.py", "agent/review.py", "agent/__init__.py",
                                           "agent/bindings.py", "agent/middleware.py", "services/conversation.py")]
    return Manifest(run=run, suite=suite, mode="live" if connection else "mock",
                    provider=connection.provider + "-" + digest(connection.endpoint)[:16] if connection else "mock",
                    model=connection.model if connection else "offline-script",
                    code=code, revision=revision, prompts=_files(prompts),
                    choice=enabled(), budget=budget,
                    dataset=data_key(suite), plan=plan_key(cases), tasks=len(cases),
                    turns=sum(len(c.turns) for c in cases), created=datetime.now().astimezone().isoformat())


def read_manifest(run):
    result = Manifest.model_validate_json((directory(run) / "manifest.json").read_bytes())
    if result.run != run:
        raise ValueError("批次目录与清单不匹配")
    return result


def atomic(path, text):
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    Path(f.name).replace(path)


def _row(manifest, observation):
    item = observation.model_dump(mode="json", exclude_defaults=True)
    return json.dumps({"sha256": digest([manifest.run, manifest.plan, item]), "trace": item},
                      ensure_ascii=False, separators=(",", ":")) + "\n"


def read(manifest, cases, *, complete=True):
    if (manifest.plan != plan_key(cases) or manifest.dataset != data_key(manifest.suite)
            or manifest.tasks != len(cases) or manifest.turns != sum(len(c.turns) for c in cases)):
        raise ValueError("批次与当前题库或数据版本不匹配")
    records = {}
    path = directory(manifest.run) / "traces.jsonl"
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if not isinstance(row, dict) or row.get("sha256") != digest([manifest.run, manifest.plan, row.get("trace")]):
            raise ValueError("轨迹摘要不匹配")
        obs = Observation.model_validate_json(json.dumps(row["trace"]))
        records.setdefault(obs.case_id, []).append(obs)
    plan = {case.id: list(range(1, len(case.turns) + 1)) for case in cases}
    if any([r.turn for r in items] != plan.get(key) for key, items in records.items()):
        raise ValueError("轨迹有重复、缺轮或未知题目")
    if complete and len(plan) != len(records):
        raise ValueError(f"缺少 {len(plan) - len(records)} 题，离线复算不会补发请求")
    return records


class Journal:
    def __init__(self, current, cases):
        self.path = directory(current.run)
        manifest_path = self.path / "manifest.json"
        if manifest_path.exists():
            previous = read_manifest(current.run)
            ignore = {"created", "budget", "revision"}
            if current.model_dump(exclude=ignore) != previous.model_dump(exclude=ignore):
                raise ValueError("题库、代码、提示、配置或模型发生变化，请使用新批次")
            self.records = read(previous, cases, complete=False)
            self.manifest = previous
            if (current.budget or 0) > (previous.budget or 0):
                self.manifest = previous.model_copy(update={"budget": current.budget})
                atomic(manifest_path, self.manifest.model_dump_json(indent=2))
        else:
            if any(self.path.iterdir()) or directory(current.run, reports=True).exists():
                raise ValueError("批次目录已有其他资料，请使用新批次")
            self.records = {}
            self.manifest = current
            atomic(self.path / "traces.jsonl", "")
            atomic(manifest_path, current.model_dump_json(indent=2))

    def save(self, case_id, observations):
        self.records[case_id] = observations
        atomic(self.path / "traces.jsonl", "".join(
            _row(self.manifest, item) for group in self.records.values() for item in group))


@contextmanager
def lock(run, *, write=False):
    path = directory(run)
    if write:
        path.mkdir(parents=True, exist_ok=True)
    # 锁定目录，避免两个采集进程同时认领一道题。替换 JSONL 不影响此锁。
    fd = os.open(path, os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, (fcntl.LOCK_EX if write else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("该批次正在采集或复算") from None
        yield
    finally:
        os.close(fd)


@contextmanager
def writer(current, cases):
    with lock(current.run, write=True):
        yield Journal(current, cases)
