from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go

from services.clinical_rules import GoalRange
from services.FHIR_client import LAB_METRICS

PATIENT_LABELS = {
    "systolic_bp": "Blood pressure (top number)",
    "diastolic_bp": "Blood pressure (bottom number)",
    "a1c": "Average blood sugar (A1c)",
    "glucose": "Blood sugar (glucose)",
    "potassium": "Potassium",
    "creatinine": "Kidney function (creatinine)",
    "ldl": 'LDL ("bad") cholesterol',
    "hdl": 'HDL ("good") cholesterol',
    "weight": "Weight",
}

STATUS_TEXT = {
    "in_range": ("In goal range", "In your goal range", "green"),
    "above": ("Above goal range", "Higher than your goal", "orange"),
    "below": ("Below goal range", "Lower than your goal", "orange"),
}

DISPLAY_UNITS = {"mm[Hg]": "mm Hg"}

GOAL_BAND_COLOR = "rgba(46, 160, 67, 0.12)"
BEFORE_COLOR = "rgba(128, 128, 128, 0.12)"
ON_MED_COLOR = "rgba(31, 119, 180, 0.10)"
MEDICATION_COLORS = ["#1f77b4", "#ff7f0e", "#9467bd", "#8c564b", "#e377c2"]


def metric_label(metric: str, is_clinician: bool) -> str:
    return LAB_METRICS[metric]["label"] if is_clinician else PATIENT_LABELS[metric]


def format_date(value: pd.Timestamp | None) -> str:
    return "—" if value is None or pd.isna(value) else value.strftime("%b %d, %Y")


def display_unit(unit: str | None) -> str | None:
    return DISPLAY_UNITS.get(unit, unit)


def format_value(value: float | None, unit: str | None = None) -> str:
    if value is None or pd.isna(value):
        return "—"

    text = f"{value:,.1f}" if abs(value) < 1000 else f"{value:,.0f}"
    return f"{text} {display_unit(unit)}" if unit else text


def status_text(status: str | None, is_clinician: bool) -> tuple[str, str] | None:
    if status not in STATUS_TEXT:
        return None

    clinician_text, patient_text, color = STATUS_TEXT[status]
    return (clinician_text if is_clinician else patient_text), color


def goal_text(goal: GoalRange | None) -> str | None:
    if goal is None or not goal.has_range:
        return None
    if goal.low is not None and goal.high is not None:
        return f"{format_value(goal.low)}–{format_value(goal.high, goal.unit)}"
    if goal.low is not None:
        return f"at least {format_value(goal.low, goal.unit)}"
    return f"at most {format_value(goal.high, goal.unit)}"


def add_goal_band(fig: go.Figure, goal: GoalRange | None, readings: pd.Series) -> None:
    if goal is None or not goal.has_range:
        return

    top = max(
        v
        for v in (goal.low, goal.high, readings.max())
        if v is not None and not pd.isna(v)
    )
    low = goal.low if goal.low is not None else 0
    high = goal.high if goal.high is not None else top * 1.1
    fig.add_hrect(
        y0=low, y1=high, fillcolor=GOAL_BAND_COLOR, line_width=0, layer="below"
    )


def base_layout(
    fig: go.Figure, title: str, unit: str | None, height: int = 300
) -> go.Figure:
    fig.update_layout(
        title={"text": title, "font": {"size": 15}},
        height=height,
        margin={"l": 10, "r": 10, "t": 40, "b": 10},
        yaxis_title=unit,
        hovermode="x unified",
        legend={"orientation": "h", "y": -0.2},
    )
    return fig
