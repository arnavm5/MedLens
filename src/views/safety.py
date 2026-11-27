from __future__ import annotations

import pandas as pd
import streamlit as st

from services.clinical_rules import ClinicalRules
from services.FHIR_client import PatientRecord
from services.safety import MAX_TRACKED_MEDICATIONS, SafetyReport, build_safety_report
from views.common import format_date, format_value, metric_label, status_text

MONITORING_BADGES = {
    "overdue": ("Overdue", "Past due", "red", ":material/error:"),
    "never_checked": (
        "Not checked since starting",
        "Not checked yet",
        "red",
        ":material/error:",
    ),
    "due_soon": ("Due soon", "Coming up soon", "orange", ":material/schedule:"),
    "up_to_date": ("Up to date", "Up to date", "green", ":material/check_circle:"),
}

SEVERITY_TEXT = {
    "major": ("Major interaction", "Important: ask your care team", st.error),
    "moderate": ("Moderate interaction", "Ask your care team", st.warning),
    "minor": ("Minor interaction", "Good to know", st.info),
}

DIRECTION_WORDS = {"up": "raise", "down": "lower"}

STALE_DATA_YEARS = 1


def _monitoring_badge(status: str, is_clinician: bool) -> None:
    clinician_text, patient_text, color, icon = MONITORING_BADGES[status]
    st.badge(clinician_text if is_clinician else patient_text, color=color, icon=icon)


def _last_check_text(row: pd.Series, is_clinician: bool) -> str:
    due = format_date(row["next_due"])
    if pd.isna(row["last_check"]):
        if is_clinician:
            return f"No result since starting {format_date(row['start'])} · first check due {due}"
        return f"No result since you started this medicine · was due {due}"

    last = f"{format_value(row['last_value'], row['unit'])} on {format_date(row['last_check'])}"
    if is_clinician:
        status = status_text(row["last_status"], is_clinician)
        flag = (
            f" :{status[1]}[{status[0]}]"
            if status and row["last_status"] != "in_range"
            else ""
        )
        return f"Last {last}{flag} · next due {due} · n={row['checks_since_start']} since start"
    return f"Last checked: {last} · next check {due}"


def _render_monitoring(report: SafetyReport, is_clinician: bool) -> None:
    st.subheader("Monitoring schedule" if is_clinician else "Lab checks to do")
    if report.monitoring.empty:
        st.caption(
            "No monitoring rules for the current medications and selected conditions."
            if is_clinician
            else "There are no regular lab checks for your current medicines."
        )
        return

    for medication, rows in report.monitoring.groupby("medication", sort=False):
        with st.container(border=True):
            st.markdown(f"**{medication}**")
            for _, row in rows.iterrows():
                cols = st.columns([3, 3, 6], vertical_alignment="center")
                cols[0].markdown(metric_label(row["metric"], is_clinician))
                with cols[1]:
                    _monitoring_badge(row["status"], is_clinician)
                cols[2].markdown(_last_check_text(row, is_clinician))
                if is_clinician:
                    st.caption(f"{row['note']}. Source: {row['source']}.")


def _render_interactions(report: SafetyReport, is_clinician: bool) -> None:
    st.subheader("Drug interactions" if is_clinician else "Medicine combinations")
    if report.interactions.empty:
        st.caption(
            "No known interactions between the current medications."
            if is_clinician
            else "None of your current medicines are known to interact with each other."
        )
        return

    for _, row in report.interactions.iterrows():
        clinician_text, patient_text, alert = SEVERITY_TEXT[row["severity"]]
        pair = f"**{row['medication_a']}** + **{row['medication_b']}**"
        if is_clinician:
            drugs = f"{row['drug_a']} + {row['drug_b']}".replace("_", " ")
            alert(
                f"{clinician_text}: {pair} ({drugs})  \n{row['effect']}. "
                f"{row['recommendation']}.  \nSource: {row['source']}.",
                icon=":material/medication:",
            )
        else:
            alert(
                f"{patient_text}: {pair}  \n{row['effect']}. Your care team may already "
                "be watching for this.",
                icon=":material/medication:",
            )


def _concurrent_text(row: pd.Series, is_clinician: bool) -> str:
    names = ", ".join(row["medications"])
    if row["kind"] == "duplicate_class":
        drug_class = row["drug_class"].replace("_", " ")
        if len(row["ingredients"]) == 1:
            ingredient = row["ingredients"][0]
            if is_clinician:
                return (
                    f"More than one active prescription for {ingredient} ({names}). This may be a "
                    "dose change where the old prescription was not marked stopped; confirm the current dose."
                )
            return (
                f"You have more than one active prescription for {ingredient} ({names}). "
                "Ask your care team which one you should be taking."
            )
        if is_clinician:
            return (
                f"Therapeutic duplication: more than one active {drug_class} ({names})."
            )
        return (
            f"You take more than one medicine of the same type ({drug_class}): {names}."
        )

    label = metric_label(row["metric"], is_clinician)
    verb = DIRECTION_WORDS[row["direction"]]
    if is_clinician:
        return f"Additive side effect on {label}: {names} can each {verb} it."
    return f"{label}: more than one of your medicines can {verb} this ({names})."


def _render_concurrent(report: SafetyReport, is_clinician: bool) -> None:
    st.subheader(
        "Concurrent medications" if is_clinician else "Taking medicines together"
    )
    count = report.tracked["name"].nunique()
    if is_clinician:
        st.caption(
            f"Tracking {count} of up to {MAX_TRACKED_MEDICATIONS} ongoing medications covered by the clinical rules."
        )

    if report.untracked:
        st.warning(
            f"Only the {MAX_TRACKED_MEDICATIONS} most recently started medications are checked. "
            f"Not checked: {', '.join(report.untracked)}.",
            icon=":material/playlist_remove:",
        )

    if report.concurrent.empty:
        st.caption(
            "No duplicate drug classes or additive side effects."
            if is_clinician
            else "We didn't find any overlaps between your current medicines."
        )
        return

    for _, row in report.concurrent.iterrows():
        st.warning(_concurrent_text(row, is_clinician), icon=":material/stacks:")


def _render_lab_warnings(report: SafetyReport, is_clinician: bool) -> None:
    st.subheader("Out-of-range results" if is_clinician else "Results to talk about")
    if report.lab_warnings.empty:
        st.caption(
            "Latest results for labs affected by the current medications are in range."
            if is_clinician
            else "Your latest results for the labs your medicines affect are in your goal range."
        )
        return

    for _, row in report.lab_warnings.iterrows():
        cols = st.columns([3, 2, 7], vertical_alignment="center")
        cols[0].markdown(f"**{metric_label(row['metric'], is_clinician)}**")
        text, color = status_text(row["status"], is_clinician)
        with cols[1]:
            st.badge(text, color="red" if row["role"] == "side_effect" else color)

        names = ", ".join(row["medications"])
        value = (
            f"{format_value(row['value'], row['unit'])} on {format_date(row['date'])}"
        )
        if row["role"] == "side_effect":
            detail = (
                f"{value} · known side effect of {names}"
                if is_clinician
                else f"{value}. This can be a side effect of {names}."
            )
        else:
            detail = (
                f"{value} · not at goal on {names}"
                if is_clinician
                else f"{value}. {names} is meant to help with this."
            )
        cols[2].markdown(detail)


def _render_summary(report: SafetyReport, is_clinician: bool) -> None:
    overdue = report.monitoring["status"].isin(["overdue", "never_checked"]).sum()
    due_soon = (report.monitoring["status"] == "due_soon").sum()
    labels = (
        ("Overdue checks", "Due soon", "Interactions", "Out-of-range labs")
        if is_clinician
        else (
            "Lab checks past due",
            "Coming up",
            "Combinations to ask about",
            "Results to talk about",
        )
    )
    values = (overdue, due_soon, len(report.interactions), len(report.lab_warnings))
    for col, label, value in zip(st.columns(4), labels, values):
        col.metric(label, int(value))


def render_safety_panel(
    record: PatientRecord,
    rules: ClinicalRules,
    focus_metrics: list[str],
    is_clinician: bool,
) -> None:
    report = build_safety_report(record, rules, focus_metrics)
    if report.tracked.empty:
        supported = ", ".join(rules.medications["ingredient"].str.capitalize())
        st.info(
            "None of this patient's current medications are covered yet. "
            f"MedLens currently covers: {supported}."
        )
        return

    if not is_clinician:
        st.caption(
            "This list is meant to help you talk with your care team. Don't stop or change a "
            "medicine without talking to them first."
        )

    _render_summary(report, is_clinician)

    last_lab = record.observations["effective"].max()
    if pd.notna(last_lab) and last_lab < report.as_of - pd.DateOffset(
        years=STALE_DATA_YEARS
    ):
        st.caption(
            f"Due dates are counted to today ({format_date(report.as_of)}), and the most recent "
            f"lab result on file is from {format_date(last_lab)}."
        )

    _render_monitoring(report, is_clinician)
    _render_interactions(report, is_clinician)
    _render_concurrent(report, is_clinician)
    _render_lab_warnings(report, is_clinician)

    if is_clinician:
        with st.expander("Safety data"):
            for title, df in (
                ("Monitoring", report.monitoring),
                ("Interactions", report.interactions),
                ("Concurrent medications", report.concurrent),
                ("Out-of-range labs", report.lab_warnings),
            ):
                st.markdown(f"**{title}**")
                st.dataframe(df, hide_index=True)
