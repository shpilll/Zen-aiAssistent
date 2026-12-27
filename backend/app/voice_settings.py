"""Owner-controlled voice recognition settings. Provider credentials stay in the bot."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import CheckConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.db.database import Base
from app.knowledge.routes import session_for_request
from app.knowledge.service import acquire_core_lock, resource_etag
from app.security import owner_execution


class VoiceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    enabled: bool
    model: Literal["nova-3", "nova-3-general"]
    language: Literal["ru", "en", "uk"]
    timeout_seconds: int = Field(ge=1, le=90)
    max_seconds: int = Field(ge=1, le=90)


class VoiceSettingsView(VoiceConfig):
    version: int = Field(ge=1)


class VoiceSettings(Base):
    __tablename__ = "voice_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="voice_settings_singleton"),
        CheckConstraint("version >= 1", name="voice_settings_version"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    config: Mapped[dict] = mapped_column(JSONB)
    version: Mapped[int]


router = APIRouter(prefix="/api/voice", tags=["voice"], dependencies=[Depends(owner_execution)])
Database = Annotated[Session, Depends(session_for_request)]


def _settings(session: Session) -> VoiceSettings:
    row = session.get(VoiceSettings, 1, populate_existing=True)
    if row is None:
        default = VoiceConfig(enabled=False, model="nova-3", language="ru", timeout_seconds=30, max_seconds=90)
        return VoiceSettings(id=1, config=default.model_dump(), version=1)
    return row


def _view(row: VoiceSettings, response: Response) -> VoiceSettingsView:
    response.headers["ETag"] = resource_etag(row)
    return VoiceSettingsView(**row.config, version=row.version)


@router.get("/settings")
def get_settings(response: Response, session: Database) -> VoiceSettingsView:
    return _view(_settings(session), response)


@router.put("/settings")
def put_settings(config: VoiceConfig, request: Request, response: Response, session: Database,
                 if_match: Annotated[str | None, Header()] = None) -> VoiceSettingsView:
    if if_match is None:
        raise HTTPException(428, "Supply the current strong ETag in If-Match")
    if len(request.headers.getlist("if-match")) != 1:
        raise HTTPException(412, "Supply one exact strong ETag in If-Match")
    with session.begin():
        acquire_core_lock(session)
        row = _settings(session)
        if if_match != resource_etag(row):
            raise HTTPException(412, "If-Match must be the exact current strong resource ETag")
        values = config.model_dump()
        if row.config != values:
            row.config = values
            row.version += 1
            session.add(row)
        return _view(row, response)
