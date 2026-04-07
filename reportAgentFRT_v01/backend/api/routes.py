from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect, BackgroundTasks, Depends, Query
from fastapi.responses import FileResponse
from typing import Dict, List, Optional
import json
from datetime import datetime
import uuid
import os
import asyncio

from backend.models.schemas import (
    SendMessageRequest,
    SendMessageResponse,
    Message,
    MessageRole,
    Chat,
)
from backend.services.orchestrator import orchestrator
from backend.services.task_manager import task_manager, TaskStatus
from backend.auth.azure_auth import get_current_user, get_optional_user, User, validate_token

router = APIRouter()

# In-memory storage (replace with database in production)
chats: Dict[str, Chat] = {}


class ConnectionManager:
    """Manages WebSocket connections for real-time chat."""

    def __init__(self):
        # COMMENTO: Inizializza l'istanza.
        self.active_connections: Dict[str, WebSocket] = {}

    async def connect(self, chat_id: str, websocket: WebSocket):
        # COMMENTO: Gestisce connect.
        await websocket.accept()
        self.active_connections[chat_id] = websocket

    def disconnect(self, chat_id: str):
        # COMMENTO: Gestisce disconnect.
        if chat_id in self.active_connections:
            del self.active_connections[chat_id]

    async def send_message(self, chat_id: str, message: dict):
        # COMMENTO: Gestisce send message.
        if chat_id in self.active_connections:
            await self.active_connections[chat_id].send_json(message)


manager = ConnectionManager()


@router.get("/")
async def root():
    # COMMENTO: Gestisce root.
    return {"message": "API Backend MARS", "version": "2.0"}


@router.get("/me")
async def get_current_user_info(user: User = Depends(get_current_user)):
    """Get the current authenticated user's information."""
    # COMMENTO: Restituisce current user info.
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "roles": user.roles
    }


@router.get("/chats")
async def get_chats(user: User = Depends(get_current_user)):
    """Get all chats for the authenticated user."""
    # COMMENTO: Restituisce chats.
    return {"chats": list(chats.values())}


@router.get("/chats/{chat_id}")
async def get_chat(chat_id: str, user: User = Depends(get_current_user)):
    """Get a specific chat by ID."""
    # COMMENTO: Restituisce chat.
    if chat_id not in chats:
        raise HTTPException(status_code=404, detail="Chat non trovata")
    return {"chat": chats[chat_id]}


@router.post("/chats")
async def create_chat(user: User = Depends(get_current_user)):
    """Create a new chat."""
    # COMMENTO: Crea chat.
    chat_id = str(uuid.uuid4())
    new_chat = Chat(
        id=chat_id,
        title="Nuova chat",
        timestamp=datetime.now(),
        messages=[],
        status="active"
    )
    chats[chat_id] = new_chat
    return {"chat": new_chat}


@router.delete("/chats/{chat_id}")
async def delete_chat(chat_id: str, user: User = Depends(get_current_user)):
    """Delete a chat."""
    # COMMENTO: Elimina chat.
    if chat_id not in chats:
        raise HTTPException(status_code=404, detail="Chat non trovata")

    # Reset orchestrator session
    orchestrator.reset_session(chat_id)

    del chats[chat_id]
    return {"message": "Chat eliminata con successo"}


@router.post("/messages")
async def send_message(request: SendMessageRequest, background_tasks: BackgroundTasks, user: User = Depends(get_current_user)):
    """Send a message and get AI response."""
    # COMMENTO: Gestisce send message.
    import logging
    logger = logging.getLogger(__name__)
    logger.info(f"Message from user: {user.email}")

    chat_id = request.chat_id

    # Create new chat if none provided
    if not chat_id or chat_id not in chats:
        chat_id = str(uuid.uuid4())
        chats[chat_id] = Chat(
            id=chat_id,
            title=request.message[:50] + "..." if len(request.message) > 50 else request.message,
            timestamp=datetime.now(),
            messages=[],
            status="active"
        )

    chat = chats[chat_id]

    # Add user message
    user_message = Message(
        id=str(uuid.uuid4()),
        role=MessageRole.USER,
        content=request.message,
        timestamp=datetime.now()
    )
    chat.messages.append(user_message)

    # Check if this is a confirmation for report generation (yes/si/y)
    normalized_message = request.message.strip().lower().replace("ì", "i")
    is_report_confirmation = normalized_message in ["si", "yes", "y", "sì"]

    # Check if orchestrator is ready for report generation
    session = orchestrator.sessions.get(chat_id)
    will_generate_report = (
        is_report_confirmation and
        session and
        session.awaiting_confirmation
    )

    if will_generate_report:
        # Report generation will be long-running - use background task
        logger.info(f"🚀 Starting background report generation for chat {chat_id}")

        # Create a task for tracking
        task_id = await task_manager.create_task(chat_id, "report_generation")

        # Start background task
        async def run_report_generation():
            # COMMENTO: Esegue report generation.
            try:
                await task_manager.update_task(task_id, status=TaskStatus.RUNNING, progress=5, message="Starting report generation...")

                # Run the orchestrator
                result = await orchestrator.process_message(
                    chat_id,
                    request.message,
                    use_default_prompt=request.use_default_prompt
                )

                # Update task with result
                if result.get("status") == "success" or result.get("agent_status") == "completed":
                    await task_manager.update_task(
                        task_id,
                        status=TaskStatus.COMPLETED,
                        progress=100,
                        message="Report generation completed!",
                        result=result
                    )
                else:
                    await task_manager.update_task(
                        task_id,
                        status=TaskStatus.FAILED,
                        progress=100,
                        message=result.get("message", "Report generation failed"),
                        error=result.get("message")
                    )
            except Exception as e:
                logger.error(f"Background task failed: {e}")
                await task_manager.update_task(
                    task_id,
                    status=TaskStatus.FAILED,
                    progress=100,
                    message=f"Error: {str(e)}",
                    error=str(e)
                )

        # Schedule background task
        asyncio.create_task(run_report_generation())

        # Return immediately with task_id
        ai_message = Message(
            id=str(uuid.uuid4()),
            role=MessageRole.ASSISTANT,
            content="## Generazione Report Avviata\n\nIl report è in fase di generazione. Questo processo può richiedere alcuni minuti.\n\nPuoi monitorare il progresso qui sotto.",
            timestamp=datetime.now(),
            metadata={
                "agent_status": "generating",
                "task_id": task_id
            }
        )
        chat.messages.append(ai_message)
        chat.status = "generating"

        return {
            "chat_id": chat_id,
            "message": ai_message.dict(),
            "status": "accepted",
            "task_id": task_id
        }

    # Normal message processing (non-report generation) - synchronous is fine
    result = await orchestrator.process_message(
        chat_id,
        request.message,
        use_default_prompt=request.use_default_prompt
    )

    # Log orchestrator result
    logger.info(f"📨 Orchestrator result - status: {result.get('status')}, agent_status: {result.get('agent_status')}, report_filename: {result.get('report_filename')}")

    # Create AI response message
    report_filename = result.get("report_filename")
    ai_message = Message(
        id=str(uuid.uuid4()),
        role=MessageRole.ASSISTANT,
        content=result.get("message", "Sto elaborando la tua richiesta..."),
        timestamp=datetime.now(),
        metadata={
            "agent_status": result.get("agent_status"),
            "structure": result.get("structure") or result.get("updated_structure") or result.get("final_structure"),
            "report_filename": report_filename
        }
    )
    chat.messages.append(ai_message)

    # Update chat status based on agent status
    if result.get("agent_status") == "completed":
        chat.status = "completed"
    elif result.get("agent_status") in ["scoping", "reporting", "charting"]:
        chat.status = result.get("agent_status")

    response = {
        "chat_id": chat_id,
        "message": ai_message.dict(),
        "status": result.get("status", "success"),
        "report_filename": report_filename
    }

    logger.info(f"📤 Sending response - chat_id: {chat_id}, status: {response['status']}, report_filename: {response.get('report_filename')}")

    return response


@router.get("/download/{filename}")
async def download_report(filename: str, user: User = Depends(get_current_user)):
    """Download a generated report file.

    On some deployments (e.g., Railway), the app may fall back to saving
    under different directories due to permissions. Search common locations.
    """
    # COMMENTO: Scarica report.

    # Normalize expected name
    candidates = []
    if filename.endswith(".docx"):
        candidates.append(filename)
        candidates.append(filename[:-5])  # also try without extension
    else:
        candidates.append(filename)
        candidates.append(f"{filename}.docx")

    # Directories to search in order of preference
    search_dirs = [
        os.path.join(os.getcwd(), "output"),
        os.path.join(os.getcwd(), "reports"),
        os.path.join(os.getcwd(), "debug_output", "reports"),
    ]

    found_path = None
    for d in search_dirs:
        try:
            for name in candidates:
                path = os.path.join(d, name)
                if os.path.exists(path):
                    found_path = path
                    break
        except Exception:
            # Ignore unreadable dirs
            pass
        if found_path:
            break

    if not found_path:
        # Debug info to help diagnose path issues in production
        debug_listing = {}
        for d in search_dirs:
            if os.path.exists(d):
                try:
                    debug_listing[d] = os.listdir(d)
                except Exception as e:
                    debug_listing[d] = [f"<error reading dir: {e}>"]
            else:
                debug_listing[d] = ["<dir does not exist>"]
        print(f"Download debug - searched candidates: {candidates}")
        print(f"Download debug - directory listings: {debug_listing}")
        raise HTTPException(status_code=404, detail=f"File di report non trovato: {filename}")

    return FileResponse(
        path=found_path,
        filename=os.path.basename(found_path),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Expose-Headers": "Content-Disposition"
        }
    )


@router.post("/cleanup")
async def cleanup_reports(user: User = Depends(get_current_user)):
    """Clean up all generated reports, charts, and intermediate files."""
    # COMMENTO: Gestisce cleanup reports.
    import shutil

    cleanup_dirs = ["output", "reports", "charts"]
    cleaned = {
        "output": 0,
        "reports": 0,
        "charts": 0,
        "errors": []
    }

    for dir_name in cleanup_dirs:
        dir_path = os.path.join(os.getcwd(), dir_name)

        if os.path.exists(dir_path):
            try:
                # Count files before deletion
                files = os.listdir(dir_path)
                file_count = len([f for f in files if os.path.isfile(os.path.join(dir_path, f))])

                # Delete all files in the directory
                for filename in files:
                    file_path = os.path.join(dir_path, filename)
                    try:
                        if os.path.isfile(file_path):
                            os.unlink(file_path)
                        elif os.path.isdir(file_path):
                            shutil.rmtree(file_path)
                    except Exception as e:
                        cleaned["errors"].append(f"Error deleting {file_path}: {str(e)}")

                cleaned[dir_name] = file_count
                print(f"✓ Cleaned {file_count} files from {dir_name}/")

            except Exception as e:
                error_msg = f"Error accessing {dir_name}: {str(e)}"
                cleaned["errors"].append(error_msg)
                print(f"✗ {error_msg}")
        else:
            print(f"⚠ Directory {dir_name}/ does not exist")

    total_cleaned = cleaned["output"] + cleaned["reports"] + cleaned["charts"]

    return {
        "status": "success",
        "message": f"Cleaned {total_cleaned} files successfully",
        "details": cleaned
    }


@router.get("/tasks/{task_id}")
async def get_task_status(task_id: str, user: User = Depends(get_current_user)):
    """Get the status of a background task (e.g., report generation)."""
    # COMMENTO: Restituisce task status.
    task = await task_manager.get_task(task_id)

    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    return {
        "task_id": task["id"],
        "status": task["status"],
        "progress": task["progress"],
        "message": task["message"],
        "result": task["result"],
        "error": task["error"],
        "created_at": task["created_at"],
        "updated_at": task["updated_at"],
    }


@router.websocket("/ws/{chat_id}")
async def websocket_endpoint(websocket: WebSocket, chat_id: str, token: Optional[str] = Query(None)):
    """WebSocket endpoint for real-time chat."""
    # COMMENTO: Gestisce websocket endpoint.
    # Validate token for WebSocket connection
    import os
    auth_disabled = os.getenv("AUTH_DISABLED", "false").lower() == "true"

    if not auth_disabled:
        if not token:
            await websocket.close(code=4001, reason="Missing authentication token")
            return
        try:
            user = await validate_token(token)
        except Exception as e:
            await websocket.close(code=4001, reason=f"Invalid token: {str(e)}")
            return

    await manager.connect(chat_id, websocket)

    try:
        while True:
            # Receive message from client
            data = await websocket.receive_text()
            message_data = json.loads(data)

            # Get or create chat
            if chat_id not in chats:
                chats[chat_id] = Chat(
                    id=chat_id,
                    title="Nuova chat",
                    timestamp=datetime.now(),
                    messages=[],
                    status="active"
                )

            chat = chats[chat_id]

            # Add user message
            user_message = Message(
                id=str(uuid.uuid4()),
                role=MessageRole.USER,
                content=message_data.get("message", ""),
                timestamp=datetime.now()
            )
            chat.messages.append(user_message)

            # Send acknowledgment
            await manager.send_message(chat_id, {
                "type": "user_message",
                "message": user_message.dict()
            })

            # Process with orchestrator
            result = await orchestrator.process_message(chat_id, message_data.get("message", ""))

            # Create AI response
            ai_message = Message(
                id=str(uuid.uuid4()),
                role=MessageRole.ASSISTANT,
                content=result.get("message", "Elaborazione in corso..."),
                timestamp=datetime.now(),
                metadata={
                    "agent_status": result.get("agent_status"),
                    "structure": result.get("structure") or result.get("updated_structure") or result.get("final_structure"),
                    "report_filename": result.get("report_filename")
                }
            )
            chat.messages.append(ai_message)

            # Update chat title if first message
            if len(chat.messages) == 2:  # First user + first AI message
                chat.title = message_data.get("message", "")[:50] + ("..." if len(message_data.get("message", "")) > 50 else "")

            # Send AI response
            await manager.send_message(chat_id, {
                "type": "ai_message",
                "message": ai_message.dict(),
                "status": result.get("status"),
                "agent_status": result.get("agent_status"),
                "report_filename": result.get("report_filename")
            })

    except WebSocketDisconnect:
        manager.disconnect(chat_id)
    except Exception as e:
        print(f"WebSocket error: {e}")
        manager.disconnect(chat_id)






# from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
# from fastapi.responses import FileResponse
# from typing import Dict, List
# import json
# from datetime import datetime
# import uuid
# import os

# from backend.models.schemas import (
#     SendMessageRequest,
#     SendMessageResponse,
#     Message,
#     MessageRole,
#     Chat,
# )
# from backend.services.orchestrator import orchestrator

# router = APIRouter()

# # In-memory storage (replace with database in production)
# chats: Dict[str, Chat] = {}


# class ConnectionManager:
#     """Manages WebSocket connections for real-time chat."""

#     def __init__(self):
#         self.active_connections: Dict[str, WebSocket] = {}

#     async def connect(self, chat_id: str, websocket: WebSocket):
#         await websocket.accept()
#         self.active_connections[chat_id] = websocket

#     def disconnect(self, chat_id: str):
#         if chat_id in self.active_connections:
#             del self.active_connections[chat_id]

#     async def send_message(self, chat_id: str, message: dict):
#         if chat_id in self.active_connections:
#             await self.active_connections[chat_id].send_json(message)


# manager = ConnectionManager()


# @router.get("/")
# async def root():
#     return {"message": "API Backend MARS", "version": "2.0"}


# @router.get("/chats")
# async def get_chats():
#     """Get all chats."""
#     return {"chats": list(chats.values())}


# @router.get("/chats/{chat_id}")
# async def get_chat(chat_id: str):
#     """Get a specific chat by ID."""
#     if chat_id not in chats:
#         raise HTTPException(status_code=404, detail="Chat non trovata")
#     return {"chat": chats[chat_id]}


# @router.post("/chats")
# async def create_chat():
#     """Create a new chat."""
#     chat_id = str(uuid.uuid4())
#     new_chat = Chat(
#         id=chat_id,
#         title="Nuova chat",
#         timestamp=datetime.now(),
#         messages=[],
#         status="active"
#     )
#     chats[chat_id] = new_chat
#     return {"chat": new_chat}


# @router.delete("/chats/{chat_id}")
# async def delete_chat(chat_id: str):
#     """Delete a chat."""
#     if chat_id not in chats:
#         raise HTTPException(status_code=404, detail="Chat non trovata")

#     # Reset orchestrator session
#     orchestrator.reset_session(chat_id)

#     del chats[chat_id]
#     return {"message": "Chat eliminata con successo"}


# @router.post("/messages")
# async def send_message(request: SendMessageRequest):
#     """Send a message and get AI response."""
#     chat_id = request.chat_id

#     # Create new chat if none provided
#     if not chat_id or chat_id not in chats:
#         chat_id = str(uuid.uuid4())
#         chats[chat_id] = Chat(
#             id=chat_id,
#             title=request.message[:50] + "..." if len(request.message) > 50 else request.message,
#             timestamp=datetime.now(),
#             messages=[],
#             status="active"
#         )

#     chat = chats[chat_id]

#     # Add user message
#     user_message = Message(
#         id=str(uuid.uuid4()),
#         role=MessageRole.USER,
#         content=request.message,
#         timestamp=datetime.now()
#     )
#     chat.messages.append(user_message)

#     # Process with orchestrator
#     try:
#         result = await orchestrator.process_message(chat_id, request.message)

#         # Check if there was an error
#         if result.get("status") == "error":
#             print(f"ERROR in orchestrator: {result.get('message')}")

#     except Exception as e:
#         print(f"EXCEPTION in orchestrator.process_message: {str(e)}")
#         import traceback
#         traceback.print_exc()
#         result = {
#             "status": "error",
#             "message": f"Errore durante l'elaborazione: {str(e)}",
#             "agent_status": "error"
#         }

#     # Create AI response message
#     ai_message = Message(
#         id=str(uuid.uuid4()),
#         role=MessageRole.ASSISTANT,
#         content=result.get("message", "Sto elaborando la tua richiesta..."),
#         timestamp=datetime.now(),
#         metadata={
#             "agent_status": result.get("agent_status"),
#             "structure": result.get("structure") or result.get("updated_structure") or result.get("final_structure"),
#             "report_filename": result.get("report_filename")
#         }
#     )
#     chat.messages.append(ai_message)

#     # Update chat status based on agent status
#     if result.get("agent_status") == "completed":
#         chat.status = "completed"
#     elif result.get("agent_status") in ["scoping", "reporting", "charting"]:
#         chat.status = result.get("agent_status")

#     return {
#         "chat_id": chat_id,
#         "message": ai_message.dict(),
#         "status": result.get("status", "success"),
#         "report_filename": result.get("report_filename")
#     }


# @router.get("/download/{filename}")
# async def download_report(filename: str):
#     """Download a generated report file."""
#     file_path = os.path.join(os.getcwd(), "output", filename)

#     if not os.path.exists(file_path):
#         raise HTTPException(status_code=404, detail="File di report non trovato")

#     return FileResponse(
#         path=file_path,
#         filename=filename,
#         media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document"
#     )


# @router.websocket("/ws/{chat_id}")
# async def websocket_endpoint(websocket: WebSocket, chat_id: str):
#     """WebSocket endpoint for real-time chat."""
#     await manager.connect(chat_id, websocket)

#     try:
#         while True:
#             # Receive message from client
#             data = await websocket.receive_text()
#             message_data = json.loads(data)

#             # Get or create chat
#             if chat_id not in chats:
#                 chats[chat_id] = Chat(
#                     id=chat_id,
#                     title="Nuova chat",
#                     timestamp=datetime.now(),
#                     messages=[],
#                     status="active"
#                 )

#             chat = chats[chat_id]

#             # Add user message
#             user_message = Message(
#                 id=str(uuid.uuid4()),
#                 role=MessageRole.USER,
#                 content=message_data.get("message", ""),
#                 timestamp=datetime.now()
#             )
#             chat.messages.append(user_message)

#             # Send acknowledgment
#             await manager.send_message(chat_id, {
#                 "type": "user_message",
#                 "message": user_message.dict()
#             })

#             # Process with orchestrator
#             result = await orchestrator.process_message(chat_id, message_data.get("message", ""))

#             # Create AI response
#             ai_message = Message(
#                 id=str(uuid.uuid4()),
#                 role=MessageRole.ASSISTANT,
#                 content=result.get("message", "Elaborazione in corso..."),
#                 timestamp=datetime.now(),
#                 metadata={
#                     "agent_status": result.get("agent_status"),
#                     "structure": result.get("structure") or result.get("updated_structure") or result.get("final_structure")
#                 }
#             )
#             chat.messages.append(ai_message)

#             # Update chat title if first message
#             if len(chat.messages) == 2:  # First user + first AI message
#                 chat.title = message_data.get("message", "")[:50] + ("..." if len(message_data.get("message", "")) > 50 else "")

#             # Send AI response
#             await manager.send_message(chat_id, {
#                 "type": "ai_message",
#                 "message": ai_message.dict(),
#                 "status": result.get("status"),
#                 "agent_status": result.get("agent_status")
#             })

#     except WebSocketDisconnect:
#         manager.disconnect(chat_id)
#     except Exception as e:
#         print(f"WebSocket error: {e}")
#         manager.disconnect(chat_id)
