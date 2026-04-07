from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List

from langchain_core.messages import AIMessage
from langchain_core.messages import HumanMessage as UserMessage
from langchain_core.messages import SystemMessage
from langchain_openai import AzureChatOpenAI, AzureOpenAIEmbeddings, ChatOpenAI

from config import (
    AZURE_OPENAI_API_KEY,
    AZURE_OPENAI_API_VERSION,
    AZURE_OPENAI_DEPLOYMENT,
    AZURE_OPENAI_ENDPOINT,
    OPENAI_API_KEY,
    OPENAI_MODEL,
    OPENAI_MODEL_EMBEDDING,
)
from utils_debug import clip, dprint


@dataclass
class _Msg:
    content: str


@dataclass
class _Choice:
    message: _Msg


@dataclass
class _Resp:
    choices: list[_Choice]


class LLMClient:
    def __init__(self, temperature: float = 0.0):
        """Initialize the chat client against Azure OpenAI or the public OpenAI fallback."""
        # COMMENTO: Inizializza l'istanza.
        if AZURE_OPENAI_ENDPOINT and AZURE_OPENAI_DEPLOYMENT and AZURE_OPENAI_API_KEY:
            self.llm = AzureChatOpenAI(
                azure_deployment=AZURE_OPENAI_DEPLOYMENT,
                api_key=AZURE_OPENAI_API_KEY,
                azure_endpoint=AZURE_OPENAI_ENDPOINT,
                api_version=AZURE_OPENAI_API_VERSION,
                timeout=120,
                max_retries=0,
            )
            self.embeddings = AzureOpenAIEmbeddings(
                azure_deployment=OPENAI_MODEL_EMBEDDING,
                api_key=AZURE_OPENAI_API_KEY,
                azure_endpoint=AZURE_OPENAI_ENDPOINT,
                api_version=AZURE_OPENAI_API_VERSION,
            )
        else:
            self.llm = ChatOpenAI(
                api_key=OPENAI_API_KEY,
                model=OPENAI_MODEL,
                timeout=120,
                max_retries=0,
            )

    def get_embedding(self, text: str) -> list[float]:
        """Create an embedding vector for retrieval workflows."""
        # COMMENTO: Restituisce embedding.
        return self.embeddings.embed_query(text)

    def _run(self, messages: List[Any]) -> _Resp:
        """Execute a chat completion and normalize the response shape used elsewhere."""
        # COMMENTO: Esegue.
        dprint("[LLM._run] INVIO MESSAGGI:")
        for i, message in enumerate(messages, 1):
            role = message.__class__.__name__.replace("Message", " ").strip().upper()
            dprint(f" {i:02d} {role}: {clip(getattr(message, 'content', ''))}")
        ai: AIMessage = self.llm.invoke(messages)
        dprint("[LLM._run] RISPOSTA:", clip(ai.content))
        return _Resp(choices=[_Choice(message=_Msg(content=ai.content))])

    def complete(self, messages: List[Any]) -> _Resp:
        """Run a generic completion call through the configured chat model."""
        # COMMENTO: Gestisce complete.
        return self._run(messages)

    def complete_chat(self, messages: List[Any]) -> _Resp:
        """Run a chat-style completion call through the configured chat model."""
        # COMMENTO: Gestisce complete chat.
        return self._run(messages)


SystemMessageT = SystemMessage
UserMessageT = UserMessage
