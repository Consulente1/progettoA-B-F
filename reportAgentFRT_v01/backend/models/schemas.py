from pydantic import BaseModel
from typing import Optional, List, Dict, Any
from datetime import datetime
from enum import Enum


class MessageRole(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"


class Message(BaseModel):
    id: str
    role: MessageRole
    content: str
    timestamp: datetime
    metadata: Optional[Dict[str, Any]] = None


class Chat(BaseModel):
    id: str
    title: str
    timestamp: datetime
    messages: List[Message]
    status: str = "active"  # active, scoping, generating, completed


class SendMessageRequest(BaseModel):
    chat_id: Optional[str] = None
    message: str
    file: Optional[str] = None
    use_default_prompt: bool = True  # Toggle between default template and dynamic structure


class SendMessageResponse(BaseModel):
    chat_id: str
    message: Message
    status: str


class ScopingChoice(BaseModel):
    choice: str  # "1", "2", "3", "4"
    additional_input: Optional[str] = None


class AgentStatus(str, Enum):
    IDLE = "idle"
    SCOPING = "scoping"
    STRUCTURING = "structuring"
    REPORTING = "reporting"
    CHARTING = "charting"
    COMPLETED = "completed"
    ERROR = "error"


class SessionState(BaseModel):
    chat_id: str
    agent_status: AgentStatus
    current_structure: Optional[str] = None
    scoping_phase: bool = True
    awaiting_confirmation: bool = False
    metadata: Dict[str, Any] = {}