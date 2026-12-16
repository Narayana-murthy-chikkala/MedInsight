# MedInsight PostgreSQL entity relationships

```mermaid
erDiagram
    PATIENTS ||--o{ ADMISSIONS : has
    PATIENTS ||--o{ APPOINTMENTS : books
    DEPARTMENTS ||--o{ DOCTORS : assigns
    DEPARTMENTS ||--o{ BEDS : operates
    DEPARTMENTS ||--o{ ADMISSIONS : admits
    DEPARTMENTS ||--o{ APPOINTMENTS : hosts
    DOCTORS ||--o{ ADMISSIONS : attends
    DOCTORS ||--o{ APPOINTMENTS : consults
    BEDS ||--o{ BED_ALLOCATIONS : receives
    ADMISSIONS ||--|| BED_ALLOCATIONS : occupies
    ADMISSIONS ||--|| BILLING : generates
    ADMISSIONS ||--o| FEEDBACK : may_receive
    BEDS ||--o| BED_DESIGNATIONS : classifies
    DEPARTMENTS ||--o{ DIAGNOSES : defines
    DIAGNOSES ||--o{ ADMISSION_DIAGNOSES : classifies
    ADMISSIONS ||--o| ADMISSION_DIAGNOSES : records
    BILLING ||--o| REVENUE_RECOGNITION : models

    PATIENTS {
        text patient_id PK
    }
    DEPARTMENTS {
        text department_id PK
    }
    DOCTORS {
        text doctor_id PK
        text department_id FK
    }
    BEDS {
        text bed_id PK
        text department_id FK
    }
    ADMISSIONS {
        text admission_id PK
        text patient_id FK
        text department_id FK
        text doctor_id FK
    }
    APPOINTMENTS {
        text appointment_id PK
        text patient_id FK
        text department_id FK
        text doctor_id FK
    }
    BED_ALLOCATIONS {
        text allocation_id PK
        text admission_id FK,UK
        text bed_id FK
    }
    BILLING {
        text bill_id PK
        text admission_id FK,UK
    }
    FEEDBACK {
        text feedback_id PK
        text admission_id FK,UK
    }
    BED_DESIGNATIONS {
        text bed_id PK,FK
    }
    DIAGNOSES {
        text diagnosis_code PK
        text department_id FK
    }
    ADMISSION_DIAGNOSES {
        text admission_id PK,FK
        text diagnosis_code FK
    }
    REVENUE_RECOGNITION {
        text bill_id PK,FK
    }
```

`ADMISSIONS` and `APPOINTMENTS` reference the doctor's `(doctor_id, department_id)` pair, which enforces department agreement. Each verified admission has one allocation and one bill. The three child tables enforce uniqueness on `admission_id`. The loader checks required child coverage, eligible bed department, and allocation endpoints before commit. Feedback can be absent.

Identifiers remain text throughout and retain their original values. Patient identifiers and admission timestamps provide the join and ordering keys for future readmission analysis. See the [data dictionary](data_dictionary.md#postgresql-phase-3) for database types, constraints, indexes, and views.
