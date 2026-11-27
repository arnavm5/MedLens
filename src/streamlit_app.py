from __future__ import annotations

from dataclasses import dataclass
import pandas as pd
import streamlit as st

from services.FHIR_client import (
    DEFAULT_BASE_URL,
    LAB_METRICS,
    FHIRClient,
    FHIRClientError,
    PatientRecord,
    parse_patient,
    patient_age,
)
from services.clinical_rules import ClinicalRules, ClinicalRulesError, default_rules
from services.safety import MAX_TRACKED_MEDICATIONS
from views.common import format_date
from views.comparison import render_comparison
from views.safety import render_safety_panel
from views.scorecard import render_scorecard
from views.timeline import render_timeline

FOCUS_CONDITIONS = {
    "Cholesterol": ["ldl", "hdl"],
    "High blood pressure": ["systolic_bp", "diastolic_bp", "potassium", "creatinine"],
    "Diabetes": ["a1c", "glucose", "weight"],
}

DEMO_RXNORM_CODES = ["316672", "316049", "860975"]

VIEWS = ["Timeline", "Scorecard", "Safety Panel", "Comparison"]


@dataclass
class SidebarSelection:
    base_url: str
    patient_id: str | None
    role: str
    focus_metrics: list[str]

    @property
    def is_clinician(self) -> bool:
        return self.role == "Clinician"


def get_client(base_url: str) -> FHIRClient:
    return FHIRClient(base_url=base_url)


@st.cache_data(ttl=60, show_spinner=False)
def server_available(base_url: str) -> bool:
    return get_client(base_url).is_available()


@st.cache_data(ttl=3600, show_spinner="Loading demo patients...")
def demo_patients(base_url: str) -> list[dict]:
    client = get_client(base_url)
    ids: list[str] = []
    for code in DEMO_RXNORM_CODES:
        ids += [
            pid
            for pid in client.find_patients_on_medication(code, max_patients=8)
            if pid not in ids
        ]
    if not ids:
        return []

    return [parse_patient(p) for p in client.search("Patient", {"_id": ",".join(ids)})]


@st.cache_data(ttl=600, show_spinner="Loading patient record...")
def load_record(base_url: str, patient_id: str) -> PatientRecord:
    return get_client(base_url).get_patient_record(patient_id)


def _patient_label(patient: dict) -> str:
    details = [d for d in (patient.get("gender"), patient.get("birth_date")) if d]
    name = patient.get("name") or patient["id"]
    return f"{name} ({', '.join(details)})" if details else name


def _data_source_status() -> str:
    base_url = DEFAULT_BASE_URL.rstrip("/")
    st.markdown("**SMART R4 sandbox**")
    if not server_available(base_url):
        st.caption(f":red[●] Can't reach `{base_url}`")
        return base_url

    st.caption(f":green[●] Connected to `{base_url}`")
    return base_url


def _patient_picker(base_url: str) -> str | None:
    try:
        patients = demo_patients(base_url)
    except FHIRClientError as exc:
        st.error(f"Could not load patients: {exc}")
        patients = []

    selected = st.selectbox(
        "Demo patients",
        patients,
        format_func=_patient_label,
        index=None,
        placeholder="Choose a patient",
    )

    return selected["id"] if selected else None


def render_sidebar() -> SidebarSelection:
    with st.sidebar:
        st.title("MedLens")
        st.caption("Medication and lab result tracking")

        role = (
            st.segmented_control(
                "View as", ["Patient", "Clinician"], default="Patient", key="role"
            )
            or "Patient"
        )

        st.subheader("Data source")
        base_url = _data_source_status()

        st.subheader("Patient")
        patient_id = _patient_picker(base_url)

        st.subheader("Focus")
        focus = st.multiselect(
            "Conditions", list(FOCUS_CONDITIONS), default=list(FOCUS_CONDITIONS)
        )
        focus_metrics = [m for condition in focus for m in FOCUS_CONDITIONS[condition]]

    return SidebarSelection(
        base_url=base_url, patient_id=patient_id, role=role, focus_metrics=focus_metrics
    )


def _render_current_medications(active_meds: pd.DataFrame, is_clinician: bool) -> None:
    if active_meds.empty:
        return

    names = active_meds["name"].tolist()
    if is_clinician:
        names = [
            f"{row.name} (RxNorm {row.rxnorm})" if row.rxnorm else row.name
            for row in active_meds.itertuples()
        ]

    st.caption("**Current medications:** " + ", ".join(names))
    if len(active_meds) > MAX_TRACKED_MEDICATIONS:
        st.caption(
            f"The safety panel tracks up to {MAX_TRACKED_MEDICATIONS} ongoing medications."
        )


def render_header(record: PatientRecord, selection: SidebarSelection) -> None:
    patient = record.patient
    age = patient_age(patient.get("birth_date"))

    st.title(patient.get("name") or "Unknown patient")
    details = [
        (patient.get("gender") or "").capitalize() or None,
        f"{age} years old" if age is not None else None,
        f"Born {patient['birth_date']}" if patient.get("birth_date") else None,
        "Deceased" if patient.get("deceased") else None,
    ]
    if selection.is_clinician:
        details.append(f"ID `{patient['id']}`")

    st.markdown(" · ".join(d for d in details if d))

    active_meds = record.medication_periods[record.medication_periods["active"]]
    active_conditions = record.conditions[
        record.conditions["clinical_status"] == "active"
    ]
    labs = record.observations[
        record.observations["metric"].isin(selection.focus_metrics)
    ]
    last_lab = labs["effective"].max() if not labs.empty else None

    labels = (
        "Medicines you take",
        "Health conditions",
        "Lab results on file",
        "Most recent lab",
    )
    if selection.is_clinician:
        labels = (
            "Active medications",
            "Active conditions",
            "Tracked observations",
            "Last observation",
        )

    cols = st.columns(4)
    cols[0].metric(labels[0], len(active_meds))
    cols[1].metric(labels[1], len(active_conditions))
    cols[2].metric(labels[2], len(labs))
    cols[3].metric(labels[3], format_date(last_lab))

    _render_current_medications(active_meds, selection.is_clinician)

    if not selection.focus_metrics:
        st.warning("Choose at least one condition in the sidebar to see lab results.")

    st.divider()


def render_welcome() -> None:
    st.title("MedLens")
    st.markdown(
        "See how your medications line up with changes in your lab results. "
        "Choose a patient from the sidebar to get started."
    )
    st.markdown(
        "Tracked labs: "
        + ", ".join(info["label"] for info in LAB_METRICS.values())
        + "."
    )


def render_views(
    record: PatientRecord, rules: ClinicalRules, selection: SidebarSelection
) -> None:
    timeline, scorecard, safety, comparison = st.tabs(VIEWS)

    with timeline:
        render_timeline(record, rules, selection.focus_metrics, selection.is_clinician)

    with scorecard:
        render_scorecard(record, rules, selection.focus_metrics, selection.is_clinician)

    with safety:
        render_safety_panel(
            record, rules, selection.focus_metrics, selection.is_clinician
        )

    with comparison:
        render_comparison(
            record,
            rules,
            selection.base_url,
            selection.focus_metrics,
            selection.is_clinician,
        )


def main() -> None:
    st.set_page_config(
        page_title="MedLens", page_icon=":material/monitor_heart:", layout="wide"
    )

    selection = render_sidebar()

    if not selection.patient_id:
        render_welcome()
        return

    try:
        record = load_record(selection.base_url, selection.patient_id)
    except FHIRClientError as exc:
        st.error(f"Could not load patient `{selection.patient_id}`: {exc}")
        return

    try:
        rules = default_rules()
    except ClinicalRulesError as exc:
        st.error(str(exc))
        return

    render_header(record, selection)
    render_views(record, rules, selection)


main()
