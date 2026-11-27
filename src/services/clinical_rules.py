from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import pandas as pd

from services.FHIR_client import LAB_METRICS

RULES_DIR = Path(__file__).resolve().parents[1] / "data" / "clinical_rules"

RULE_FILES = {
    "goal_ranges": "goal_ranges.csv",
    "medications": "medications.csv",
    "medication_effects": "medication_effects.csv",
    "monitoring": "monitoring.csv",
    "interactions": "interactions.csv",
}

DIRECTIONS = {"up", "down"}
ROLES = {"target", "side_effect"}
SEXES = {"any", "male", "female"}


class ClinicalRulesError(Exception):
    pass


@dataclass(frozen=True)
class GoalRange:
    metric: str
    low: float | None
    high: float | None
    unit: str
    min_change: float
    response_days: int
    source: str

    def status(self, value: float) -> str:
        if self.low is not None and value < self.low:
            return "below"
        if self.high is not None and value > self.high:
            return "above"
        return "in_range"

    @property
    def has_range(self) -> bool:
        return self.low is not None or self.high is not None


@dataclass(frozen=True)
class ClinicalRules:
    goal_ranges: pd.DataFrame
    medications: pd.DataFrame
    medication_effects: pd.DataFrame
    monitoring: pd.DataFrame
    interactions: pd.DataFrame

    def goal_range(self, metric: str, sex: str | None = None) -> GoalRange | None:
        rows = self.goal_ranges[self.goal_ranges["metric"] == metric]
        rows = rows[rows["sex"].isin([sex, "any"])].sort_values(
            "sex", key=lambda s: s == "any"
        )
        if rows.empty:
            return None

        row = rows.iloc[0]
        return GoalRange(
            metric=metric,
            low=None if pd.isna(row["low"]) else float(row["low"]),
            high=None if pd.isna(row["high"]) else float(row["high"]),
            unit=row["unit"],
            min_change=float(row["min_change"]),
            response_days=int(row["response_days"]),
            source=row["source"],
        )

    def match_medication(self, name: str | None) -> pd.DataFrame:
        if not name:
            return self.medications.iloc[0:0]

        words = set(re.findall(r"[a-z0-9]+", name.lower()))
        matches = self.medications["match_terms"].apply(
            lambda terms: any(term in words for term in terms)
        )
        return self.medications[matches]

    def effects_for(self, medication_name: str | None) -> pd.DataFrame:
        matched = self.match_medication(medication_name)
        effects = matched.merge(self.medication_effects, on="drug_class")
        return effects.drop_duplicates(["drug_class", "metric"]).reset_index(drop=True)


def _read(name: str, rules_dir: Path) -> pd.DataFrame:
    path = rules_dir / RULE_FILES[name]
    try:
        return pd.read_csv(path, dtype={"sex": str, "unit": str})
    except FileNotFoundError as exc:
        raise ClinicalRulesError(f"Missing clinical rules file: {path}") from exc


def _validate(rules: ClinicalRules, known_metrics: set[str]) -> None:
    classes = set(rules.medications["drug_class"])
    ingredients = set(rules.medications["ingredient"])
    problems = []

    for name in ("goal_ranges", "medication_effects", "monitoring"):
        unknown = set(getattr(rules, name)["metric"]) - known_metrics
        if unknown:
            problems.append(f"{name}: unknown metrics {sorted(unknown)}")

    if not set(rules.goal_ranges["sex"]) <= SEXES:
        problems.append(f"goal_ranges: sex must be one of {sorted(SEXES)}")
    if not set(rules.medication_effects["direction"]) <= DIRECTIONS:
        problems.append(
            f"medication_effects: direction must be one of {sorted(DIRECTIONS)}"
        )
    if not set(rules.medication_effects["role"]) <= ROLES:
        problems.append(f"medication_effects: role must be one of {sorted(ROLES)}")

    for name in ("medication_effects", "monitoring"):
        unknown = set(getattr(rules, name)["drug_class"]) - classes
        if unknown:
            problems.append(f"{name}: unknown drug classes {sorted(unknown)}")

    drugs = set(rules.interactions["drug_a"]) | set(rules.interactions["drug_b"])
    unknown = drugs - classes - ingredients
    if unknown:
        problems.append(f"interactions: unknown drugs {sorted(unknown)}")

    if problems:
        raise ClinicalRulesError("Invalid clinical rules: " + "; ".join(problems))


def load_rules(
    rules_dir: Path = RULES_DIR, known_metrics: set[str] | None = None
) -> ClinicalRules:
    tables = {name: _read(name, rules_dir) for name in RULE_FILES}
    tables["medications"]["match_terms"] = (
        tables["medications"]["match_terms"].str.lower().str.split("|")
    )
    rules = ClinicalRules(**tables)

    if known_metrics is not None:
        _validate(rules, known_metrics)

    return rules


@cache
def default_rules() -> ClinicalRules:
    return load_rules(known_metrics=set(LAB_METRICS))
