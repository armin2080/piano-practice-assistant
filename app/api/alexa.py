"""Public Alexa Custom Skill endpoint."""

from __future__ import annotations

import json
import logging
from typing import Annotated

from ask_sdk_model import RequestEnvelope
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.alexa.context import AlexaRequestContext
from app.alexa.verification import AlexaVerificationError, is_valid_skill_id
from app.api.deps import get_db_session

logger = logging.getLogger(__name__)

router = APIRouter(tags=["alexa"])

_MAX_BODY_BYTES = 64 * 1024


@router.post("/alexa")
async def alexa_endpoint(
    request: Request,
    session: Annotated[Session, Depends(get_db_session)],
) -> JSONResponse:
    settings = request.app.state.settings

    body = await request.body()
    if len(body) > _MAX_BODY_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)

    try:
        request.app.state.alexa_verifier.verify(request.headers, body)
    except AlexaVerificationError as exc:
        logger.warning("Rejected Alexa request: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Alexa request",
        ) from exc

    try:
        event = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Malformed JSON"
        ) from exc
    if not isinstance(event, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Malformed request")

    if not is_valid_skill_id(event, settings.alexa_skill_ids):
        logger.warning("Rejected Alexa request with a mismatched application ID")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unexpected skill ID",
        )

    request_obj = event.get("request") or {}
    logger.info(
        "Alexa request type=%s intent=%s locale=%s application=%s",
        request_obj.get("type", "?"),
        (request_obj.get("intent") or {}).get("name", "-"),
        request_obj.get("locale", "-"),
        ((event.get("context") or {}).get("system") or {})
        .get("application", {})
        .get("applicationId", "-"),
    )

    skill = request.app.state.alexa_skill
    try:
        request_envelope = skill.serializer.deserialize(
            payload=body.decode("utf-8"), obj_type=RequestEnvelope
        )
    except Exception as exc:
        logger.warning("Could not deserialize Alexa request: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Malformed Alexa request"
        ) from exc

    context = AlexaRequestContext(
        session=session,
        settings=settings,
        now_fn=request.app.state.clock,
    )

    try:
        response_envelope = skill.invoke(request_envelope, context)
    except Exception:
        logger.exception("Alexa skill invocation failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Alexa handler failure",
        ) from None

    payload = skill.serializer.serialize(response_envelope)
    return JSONResponse(content=payload)
