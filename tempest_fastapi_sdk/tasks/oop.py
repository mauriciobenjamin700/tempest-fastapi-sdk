"""Class-based background tasks — the symmetric counterpart to ``@tq.task``.

Re-exported from :mod:`tempest_workers.tasks.oop`
(``tempest-workers``). Every name below is the object defined there, not
a copy. A test that monkeypatches a module global patches that module, whose
code reads it.
"""

from tempest_workers.tasks.oop import HandlerT as HandlerT
from tempest_workers.tasks.oop import TaskBinding as TaskBinding
from tempest_workers.tasks.oop import TaskDef as TaskDef
from tempest_workers.tasks.oop import TaskReturnT as TaskReturnT
from tempest_workers.tasks.oop import task_method as task_method

__all__: list[str] = [
    "TaskBinding",
    "TaskDef",
    "task_method",
]
