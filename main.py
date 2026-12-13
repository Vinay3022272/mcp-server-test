from fastmcp import FastMCP
import json
import os
import sqlite3
import tempfile
import aiosqlite

TEMP_DIR = tempfile.gettempdir()
DB_PATH = os.path.join(TEMP_DIR, "todos.db")
CATEGORIES_PATH = os.path.join(os.path.dirname(__file__), "categories.json")

print(f"Database path: {DB_PATH}")

mcp = FastMCP("StudentTodoManager")

VALID_PRIORITIES = {"low", "medium", "high"}
VALID_STATUSES = {"pending", "completed"}


def init_db():  # Keep as sync for initialization
    try:
        with sqlite3.connect(DB_PATH) as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("""
                CREATE TABLE IF NOT EXISTS todos(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'study',
                    subcategory TEXT DEFAULT '',
                    due_date TEXT DEFAULT '',
                    priority TEXT NOT NULL DEFAULT 'medium',
                    status TEXT NOT NULL DEFAULT 'pending',
                    note TEXT DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    completed_at TEXT DEFAULT ''
                )
            """)
            # Test write access
            c.execute("INSERT INTO todos(title, category) VALUES ('__init_test__', 'study')")
            c.execute("DELETE FROM todos WHERE title = '__init_test__'")
            print("Database initialized successfully with write access")
    except Exception as e:
        print(f"Database initialization error: {e}")
        raise


# Initialize database synchronously at module load
init_db()


def _db_error(e: Exception) -> dict:
    if "readonly" in str(e).lower():
        return {"status": "error", "message": "Database is in read-only mode. Check file permissions."}
    return {"status": "error", "message": f"Database error: {str(e)}"}


@mcp.tool()
async def add_task(
    title: str,
    category: str = "study",
    subcategory: str = "",
    due_date: str = "",
    priority: str = "medium",
    note: str = "",
):
    """Add a new student task (priority: low, medium, high; due_date: YYYY-MM-DD)."""
    normalized_priority = priority.lower().strip()
    if normalized_priority not in VALID_PRIORITIES:
        return {"status": "error", "message": "Priority must be one of: low, medium, high."}

    try:
        async with aiosqlite.connect(DB_PATH) as c:
            cur = await c.execute(
                """
                INSERT INTO todos(title, category, subcategory, due_date, priority, note)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (title.strip(), category.strip(), subcategory.strip(), due_date.strip(), normalized_priority, note.strip()),
            )
            task_id = cur.lastrowid
            await c.commit()
            return {"status": "success", "id": task_id, "message": "Task added successfully"}
    except Exception as e:
        return _db_error(e)


@mcp.tool()
async def list_tasks(
    status: str | None = None,
    category: str | None = None,
    priority: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
):
    """List tasks with optional filters (status: pending/completed, category, priority, due_date range)."""
    if status is not None and status.lower().strip() not in VALID_STATUSES:
        return {"status": "error", "message": "Status must be 'pending' or 'completed'."}
    if priority is not None and priority.lower().strip() not in VALID_PRIORITIES:
        return {"status": "error", "message": "Priority must be one of: low, medium, high."}

    try:
        async with aiosqlite.connect(DB_PATH) as c:
            query = """
                SELECT id, title, category, subcategory, due_date, priority, status, note, created_at, completed_at
                FROM todos
                WHERE 1=1
            """
            params = []

            if status:
                query += " AND status = ?"
                params.append(status.lower().strip())
            if category:
                query += " AND category = ?"
                params.append(category.strip())
            if priority:
                query += " AND priority = ?"
                params.append(priority.lower().strip())
            if start_date:
                query += " AND due_date != '' AND due_date >= ?"
                params.append(start_date.strip())
            if end_date:
                query += " AND due_date != '' AND due_date <= ?"
                params.append(end_date.strip())

            query += """
                ORDER BY
                    CASE status WHEN 'pending' THEN 0 ELSE 1 END,
                    CASE WHEN due_date = '' THEN 1 ELSE 0 END,
                    due_date ASC,
                    id DESC
            """

            cur = await c.execute(query, params)
            cols = [d[0] for d in cur.description]
            tasks = [dict(zip(cols, r)) for r in await cur.fetchall()]
            return {"count": len(tasks), "tasks": tasks}
    except Exception as e:
        return _db_error(e)


@mcp.tool()
async def mark_task_completed(task_id: int, completed: bool = True):
    """Mark a task as completed (or set completed=False to reopen as pending)."""
    new_status = "completed" if completed else "pending"
    try:
        async with aiosqlite.connect(DB_PATH) as c:
            cur = await c.execute(
                """
                UPDATE todos
                SET status = ?,
                    completed_at = CASE WHEN ? = 'completed' THEN datetime('now') ELSE '' END
                WHERE id = ?
                """,
                (new_status, new_status, task_id),
            )
            await c.commit()
            if cur.rowcount == 0:
                return {"status": "error", "message": f"Task with id {task_id} not found."}
            return {"status": "success", "id": task_id, "task_status": new_status}
    except Exception as e:
        return _db_error(e)


@mcp.tool()
async def update_task(
    task_id: int,
    title: str | None = None,
    category: str | None = None,
    subcategory: str | None = None,
    due_date: str | None = None,
    priority: str | None = None,
    note: str | None = None,
):
    """Update one or more fields of an existing task."""
    updates = []
    params = []

    if title is not None:
        updates.append("title = ?")
        params.append(title.strip())
    if category is not None:
        updates.append("category = ?")
        params.append(category.strip())
    if subcategory is not None:
        updates.append("subcategory = ?")
        params.append(subcategory.strip())
    if due_date is not None:
        updates.append("due_date = ?")
        params.append(due_date.strip())
    if priority is not None:
        normalized_priority = priority.lower().strip()
        if normalized_priority not in VALID_PRIORITIES:
            return {"status": "error", "message": "Priority must be one of: low, medium, high."}
        updates.append("priority = ?")
        params.append(normalized_priority)
    if note is not None:
        updates.append("note = ?")
        params.append(note.strip())

    if not updates:
        return {"status": "error", "message": "No fields provided to update."}

    params.append(task_id)
    try:
        async with aiosqlite.connect(DB_PATH) as c:
            cur = await c.execute(
                f"UPDATE todos SET {', '.join(updates)} WHERE id = ?",
                params,
            )
            await c.commit()
            if cur.rowcount == 0:
                return {"status": "error", "message": f"Task with id {task_id} not found."}
            return {"status": "success", "id": task_id, "message": "Task updated successfully"}
    except Exception as e:
        return _db_error(e)


@mcp.tool()
async def delete_task(task_id: int):
    """Delete a task by its ID."""
    try:
        async with aiosqlite.connect(DB_PATH) as c:
            cur = await c.execute("DELETE FROM todos WHERE id = ?", (task_id,))
            await c.commit()
            if cur.rowcount == 0:
                return {"status": "error", "message": f"Task with id {task_id} not found."}
            return {"status": "success", "id": task_id, "message": "Task deleted successfully"}
    except Exception as e:
        return _db_error(e)


@mcp.tool()
async def summarize_tasks():
    """Get a summary of tasks by status and category."""
    try:
        async with aiosqlite.connect(DB_PATH) as c:
            cur = await c.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) AS pending,
                    SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed
                FROM todos
                """
            )
            row = await cur.fetchone()
            totals = {
                "total": row[0] or 0,
                "pending": row[1] or 0,
                "completed": row[2] or 0,
            }

            cur = await c.execute(
                """
                SELECT
                    category,
                    COUNT(*) AS total,
                    SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) AS pending,
                    SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed
                FROM todos
                GROUP BY category
                ORDER BY pending DESC, total DESC
                """
            )
            cols = [d[0] for d in cur.description]
            by_category = [dict(zip(cols, r)) for r in await cur.fetchall()]
            return {"summary": totals, "by_category": by_category}
    except Exception as e:
        return _db_error(e)


@mcp.resource("todo:///categories", mime_type="application/json")
def categories():
    try:
        with open(CATEGORIES_PATH, "r", encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        default_categories = {
            "assignments": ["homework", "lab_report", "essay", "other"],
            "exams_quizzes": ["midterm", "final", "quiz", "revision", "other"],
            "classes_lectures": ["lecture_notes", "reading", "other"],
            "projects": ["research", "coding", "presentation", "other"],
            "study": ["practice_problems", "flashcards", "summary_notes", "other"],
            "personal": ["health_sleep", "errands", "chores", "other"],
        }
        return json.dumps(default_categories, indent=2)
    except Exception as e:
        return json.dumps({"error": f"Could not load categories: {str(e)}"})


# Start the server
if __name__ == "__main__":
    mcp.run()
