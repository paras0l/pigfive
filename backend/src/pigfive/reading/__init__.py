"""Framework-independent domain model for the first learning vertical slice."""

from pigfive.reading.aggregate import LearningTask
from pigfive.reading.commands import (
    AddAnnotation,
    CompleteTask,
    CreateTask,
    EndTaskEarly,
    PauseTask,
    RecordIntervention,
    RecordRevision,
    ReplaceMaterial,
    ResumeTask,
    SaveAttempt,
)
from pigfive.reading.errors import DomainError
from pigfive.reading.models import (
    ActorType,
    AnnotationKind,
    AttemptIndependence,
    DifficultyStatus,
    InterventionResult,
    InterventionType,
    MaterialRef,
    RightsStatus,
    TaskState,
    TaskType,
)
from pigfive.reading.run import VerticalSliceRun

__all__ = [
    "ActorType",
    "AddAnnotation",
    "AnnotationKind",
    "AttemptIndependence",
    "CompleteTask",
    "CreateTask",
    "DifficultyStatus",
    "DomainError",
    "EndTaskEarly",
    "InterventionResult",
    "InterventionType",
    "LearningTask",
    "MaterialRef",
    "PauseTask",
    "RecordIntervention",
    "RecordRevision",
    "ReplaceMaterial",
    "ResumeTask",
    "RightsStatus",
    "SaveAttempt",
    "TaskState",
    "TaskType",
    "VerticalSliceRun",
]
