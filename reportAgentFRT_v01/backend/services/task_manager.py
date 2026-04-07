"""
Background Task Manager for Report Generation

This module provides async background task processing for long-running
report generation tasks, preventing HTTP timeout issues on Railway.
"""

import asyncio
import uuid
from datetime import datetime
from typing import Dict, Any, Optional
from enum import Enum
import logging

logger = logging.getLogger(__name__)


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class TaskManager:
    """Manages background tasks for report generation."""

    def __init__(self):
        # COMMENTO: Inizializza l'istanza.
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._lock = asyncio.Lock()

    async def create_task(self, chat_id: str, task_type: str = "report_generation") -> str:
        """Create a new background task and return its ID."""
        # COMMENTO: Crea task.
        task_id = str(uuid.uuid4())

        async with self._lock:
            self._tasks[task_id] = {
                "id": task_id,
                "chat_id": chat_id,
                "type": task_type,
                "status": TaskStatus.PENDING,
                "progress": 0,
                "message": "Task queued...",
                "result": None,
                "error": None,
                "created_at": datetime.now().isoformat(),
                "updated_at": datetime.now().isoformat(),
                "started_at": None,
                "completed_at": None,
            }

        logger.info(f"Created task {task_id} for chat {chat_id}")
        return task_id

    async def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        """Get task status by ID."""
        # COMMENTO: Restituisce task.
        async with self._lock:
            return self._tasks.get(task_id)

    async def update_task(
        self,
        task_id: str,
        status: Optional[TaskStatus] = None,
        progress: Optional[int] = None,
        message: Optional[str] = None,
        result: Optional[Dict[str, Any]] = None,
        error: Optional[str] = None,
    ):
        """Update task status and progress."""
        # COMMENTO: Aggiorna task.
        async with self._lock:
            if task_id not in self._tasks:
                logger.warning(f"Task {task_id} not found")
                return

            task = self._tasks[task_id]
            task["updated_at"] = datetime.now().isoformat()

            if status is not None:
                task["status"] = status
                if status == TaskStatus.RUNNING and task["started_at"] is None:
                    task["started_at"] = datetime.now().isoformat()
                elif status in [TaskStatus.COMPLETED, TaskStatus.FAILED]:
                    task["completed_at"] = datetime.now().isoformat()

            if progress is not None:
                task["progress"] = min(100, max(0, progress))

            if message is not None:
                task["message"] = message

            if result is not None:
                task["result"] = result

            if error is not None:
                task["error"] = error

        logger.debug(f"Updated task {task_id}: status={status}, progress={progress}")

    async def run_report_generation(
        self,
        task_id: str,
        session,
        user_message: str,
        orchestrator
    ):
        """Run report generation in the background."""
        # COMMENTO: Esegue report generation.
        try:
            await self.update_task(
                task_id,
                status=TaskStatus.RUNNING,
                progress=5,
                message="Starting report generation..."
            )

            # Import here to avoid circular imports
            from backend.services.orchestrator import AgentStatus

            # Run the actual report generation
            result = await orchestrator._handle_report_generation(
                session,
                user_message,
                progress_callback=lambda p, m: asyncio.create_task(
                    self.update_task(task_id, progress=p, message=m)
                )
            )

            if result.get("status") == "success":
                await self.update_task(
                    task_id,
                    status=TaskStatus.COMPLETED,
                    progress=100,
                    message="Report generation completed!",
                    result=result
                )
            else:
                await self.update_task(
                    task_id,
                    status=TaskStatus.FAILED,
                    progress=100,
                    message=result.get("message", "Report generation failed"),
                    error=result.get("message")
                )

        except Exception as e:
            logger.error(f"Task {task_id} failed with error: {str(e)}")
            import traceback
            traceback.print_exc()

            await self.update_task(
                task_id,
                status=TaskStatus.FAILED,
                progress=100,
                message=f"Error: {str(e)}",
                error=str(e)
            )

    async def cleanup_old_tasks(self, max_age_hours: int = 24):
        """Remove tasks older than max_age_hours."""
        # COMMENTO: Gestisce cleanup old tasks.
        from datetime import timedelta

        cutoff = datetime.now() - timedelta(hours=max_age_hours)

        async with self._lock:
            to_remove = []
            for task_id, task in self._tasks.items():
                created = datetime.fromisoformat(task["created_at"])
                if created < cutoff:
                    to_remove.append(task_id)

            for task_id in to_remove:
                del self._tasks[task_id]

            if to_remove:
                logger.info(f"Cleaned up {len(to_remove)} old tasks")


# Global task manager instance
task_manager = TaskManager()
