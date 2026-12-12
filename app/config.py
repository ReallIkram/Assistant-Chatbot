import os
import re
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field


class Contact(BaseModel):
    label: str = "contact"
    tone: str = ""
    auto_reply: bool = False


class Profile(BaseModel):
    owner_name: str
    tone: str
    facts: list[str] = Field(default_factory=list)
    style_examples: list[str] = Field(default_factory=list)
    contacts: dict[str, Contact] = Field(default_factory=dict)


@dataclass(frozen=True)
class Settings:
    db: Path
    profile: Profile
    mode: str
    admin_token: str
    verify_token: str
    app_secret: str
    whatsapp_token: str
    phone_id: str
    graph_version: str
    openai_key: str
    model: str

    @classmethod
    def from_env(cls):
        profile_path = Path(os.getenv("ASSISTANT_PROFILE", "assistant.local.json"))
        if profile_path == Path("assistant.local.json") and not profile_path.exists():
            profile_path = Path("assistant.example.json")
        settings = cls(
            db=Path(os.getenv("ASSISTANT_DB", "data/assistant.sqlite3")),
            profile=Profile.model_validate_json(profile_path.read_text()),
            mode=os.getenv("ASSISTANT_MODE", "review"),
            admin_token=os.getenv("ASSISTANT_ADMIN_TOKEN", ""),
            verify_token=os.getenv("WHATSAPP_VERIFY_TOKEN", ""),
            app_secret=os.getenv("META_APP_SECRET", ""),
            whatsapp_token=os.getenv("WHATSAPP_ACCESS_TOKEN", ""),
            phone_id=os.getenv("WHATSAPP_PHONE_NUMBER_ID", ""),
            graph_version=os.getenv("WHATSAPP_GRAPH_VERSION", ""),
            openai_key=os.getenv("OPENAI_API_KEY", ""),
            model=os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
        )
        if settings.mode not in {"review", "auto"}:
            raise ValueError("ASSISTANT_MODE must be review or auto")
        if settings.whatsapp_token and not (
            settings.phone_id.isdecimal() and re.fullmatch(r"v\d+\.\d+", settings.graph_version)
        ):
            raise ValueError("Set a numeric WhatsApp phone number ID and a Graph API version such as v25.0")
        return settings

    @property
    def can_send(self):
        return bool(self.whatsapp_token and self.phone_id and self.graph_version)
