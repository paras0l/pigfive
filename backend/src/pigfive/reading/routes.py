"""Learner task route aggregate.

Feature modules register on the shared routers during import. Public router and
projection exports remain stable for application assembly and run routes.
"""

from pigfive.reading import annotation_routes as _annotation_routes  # noqa: F401
from pigfive.reading import task_progress_routes as _task_progress_routes  # noqa: F401
from pigfive.reading.route_runtime import learner_router
from pigfive.reading.route_support import learner_task_view

__all__ = ["learner_router", "learner_task_view"]
