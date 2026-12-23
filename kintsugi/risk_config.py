"""Risks and topics from rules/risks.yaml, read at every case: edit the file and the next case uses it, no restart.

The file holds everything about risks that isn't plumbing: the topic lists, each risk's definition, examples and
look-alikes, its effect, team and email line, and the confidence the meaning check must reach. No topic name is
written in the code; prompts are built from this file."""
from dataclasses import dataclass
from pathlib import Path

import yaml

PATH = Path(__file__).resolve().parent.parent / "rules" / "risks.yaml"
EFFECTS = ("hold", "approval", "review")
_cache = {"mtime": None, "path": None, "cfg": None}


@dataclass(frozen=True)
class RiskConfig:
    threshold: float
    topics: dict        # name -> {definition, mock_words}
    risks: dict         # name -> {definition, counts, not, effect, team, label, email, email_records, mock_words}

    def risk(self, name):
        return self.risks.get(name)

    def threshold_for(self, name):
        """A risk's own confidence_threshold if it has one, else the default."""
        r = self.risks.get(name) or {}
        return r.get("threshold") or self.threshold

    def topic_list(self):
        return ", ".join(f"{t} ({v['definition']})" for t, v in self.topics.items())

    def risk_list(self):
        return "; ".join(f"{t}: {v['definition']}" for t, v in self.risks.items())

    def risk_names(self):
        return " | ".join(self.risks)


def _validate(raw, path):
    th = float(raw.get("confidence_threshold", 0))
    if not 0 < th <= 1:
        raise ValueError(f"{path}: confidence_threshold must be between 0 and 1")
    topics = {}
    for t, v in (raw.get("topics") or {}).items():
        topics[t] = {"definition": str(v.get("definition") or t), "mock_words": tuple(map(str, v.get("mock_words") or ()))}
    if "other" not in topics:
        raise ValueError(f"{path}: topics needs an 'other' entry")
    risks = {}
    for t, v in (raw.get("risks") or {}).items():
        if v.get("effect") not in EFFECTS:
            raise ValueError(f"{path}: risks.{t}.effect must be one of {EFFECTS}")
        for key in ("definition", "team", "label"):
            if not v.get(key):
                raise ValueError(f"{path}: risks.{t}.{key} is missing")
        risks[t] = {"definition": " ".join(str(v["definition"]).split()), "counts": tuple(v.get("counts") or ()),
                    "not": tuple(v.get("not") or ()), "effect": v["effect"], "team": v["team"], "label": v["label"],
                    "email": v.get("email") or "", "email_records": v.get("email_records") or v.get("email") or "",
                    "mock_words": tuple(str(w).lower() for w in v.get("mock_words") or ()),
                    "threshold": float(v["confidence_threshold"]) if v.get("confidence_threshold") else None}
        if risks[t]["threshold"] is not None and not 0 < risks[t]["threshold"] <= 1:
            raise ValueError(f"{path}: risks.{t}.confidence_threshold must be between 0 and 1")
    if "other_concern" not in risks:
        raise ValueError(f"{path}: risks needs an 'other_concern' entry (where an unknown topic goes)")
    return RiskConfig(threshold=th, topics=topics, risks=risks)


def load(path=None):
    """The current file. Re-read when it changed since the last case (by modification time)."""
    path = Path(path or PATH)
    mtime = path.stat().st_mtime
    if _cache["cfg"] is None or _cache["mtime"] != mtime or _cache["path"] != path:
        _cache.update(cfg=_validate(yaml.safe_load(path.read_text()) or {}, path), mtime=mtime, path=path)
    return _cache["cfg"]
