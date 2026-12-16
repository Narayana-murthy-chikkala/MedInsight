"""Configuration and shared definitions for the synthetic hospital."""

import json
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

MINUTES_PER_DAY = 24 * 60
READMISSION_DAYS = 30


@dataclass(frozen=True)
class Department:
    name: str
    bed_type: str
    weight: int
    stay_days: float
    elective_weight: float
    daily_room_charge: int
    treatment_charge: int


DEPARTMENTS = (
    Department("Emergency Medicine", "Observation", 15, 5.0, 0.0, 650, 1600),
    Department("General Medicine", "Medical", 20, 10.2, 0.6, 720, 2200),
    Department("Cardiology", "Telemetry", 13, 8.8, 1.1, 1100, 6400),
    Department("Orthopedics", "Surgical", 11, 7.8, 2.0, 840, 7400),
    Department("Pediatrics", "Pediatric", 12, 6.3, 0.8, 700, 2100),
    Department("Neurology", "Telemetry", 8, 9.7, 0.8, 990, 5200),
    Department("General Surgery", "Surgical", 13, 8.6, 2.3, 960, 8800),
    Department("Oncology", "Medical", 8, 10.1, 1.8, 1050, 8100),
)
EMERGENCY_DEPARTMENT = 0
PEDIATRIC_DEPARTMENT = 4

CITIES = ("Ashford", "Brookfield", "Cedar Grove", "Fairview", "Lakewood", "Westhaven")
FEEDBACK_CHANNELS = ("Email", "SMS", "Phone", "Patient portal")
PAYER_TYPES = ("Commercial", "Public", "Self-pay")


@dataclass(frozen=True)
class GenerationConfig:
    seed: int = 42
    start_date: date = date(2024, 1, 1)
    end_date: date = date(2025, 12, 31)
    patients: int = 10_000
    doctors: int = 100
    admissions: int = 15_000
    appointments: int = 50_000
    beds: int = 250
    feedback: int = 8_000
    annual_growth_rate: float = 0.07
    seasonal_strength: float = 0.22
    readmission_selection_probability: float = 0.10
    bed_turnover_minutes: int = 45
    missing_rate: float = 0.03
    duplicate_appointment_rate: float = 0.01
    formatting_rate: float = 0.02

    def __post_init__(self):
        whole_numbers = {
            "seed": 0,
            "patients": 1,
            "doctors": len(DEPARTMENTS),
            "admissions": 1,
            "appointments": 1,
            "beds": len(DEPARTMENTS),
            "feedback": 0,
            "bed_turnover_minutes": 0,
        }
        for name, minimum in whole_numbers.items():
            value = getattr(self, name)
            if type(value) is not int or value < minimum:
                raise ValueError(f"{name} must be an integer of at least {minimum}")
        bounds = {
            "annual_growth_rate": (-0.5, 1.0),
            "seasonal_strength": (0.0, 0.7),
            "readmission_selection_probability": (0.0, 1.0),
            "missing_rate": (0.0, 1.0),
            "duplicate_appointment_rate": (0.0, 0.5),
            "formatting_rate": (0.0, 1.0),
        }
        for name, (lower, upper) in bounds.items():
            value = getattr(self, name)
            if type(value) not in (int, float) or not lower <= value <= upper:
                raise ValueError(f"{name} must be between {lower} and {upper}")
        if not date(1900, 1, 1) <= self.start_date <= self.end_date <= date(2100, 12, 31):
            raise ValueError("Use an ordered reporting window within 1900–2100")
        if self.feedback > self.admissions:
            raise ValueError("feedback cannot exceed admissions")

    @property
    def days(self):
        return (self.end_date - self.start_date).days + 1

    @property
    def observation_end(self):
        return self.end_date + timedelta(days=1)

    @property
    def appointment_duplicates(self):
        return round(self.appointments * self.duplicate_appointment_rate)

    @classmethod
    def from_json(cls, path: Path):
        values = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(values, dict):
            raise ValueError("The generation configuration must be a JSON object")
        for name in ("start_date", "end_date"):
            if name in values:
                values[name] = date.fromisoformat(values[name])
        return cls(**values)
