"""Level 3 Super-Agent Router & Pass-Through PR Thread Subscription routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from agent_hub.event_router import (
    RouterEventIngestRequest,
    RouterRuleCreateRequest,
    ThreadSubscriptionCreateRequest,
)

router = APIRouter(tags=["super-agent-router"])


class RuleToggleRequest(BaseModel):
    enabled: bool


class DeliverSubscriptionEventRequest(BaseModel):
    event_kind: str = Field(default="pr_comment")
    author: str = Field(default="reviewer")
    title: str = Field(min_length=1, max_length=240)
    body: str = Field(default="")


@router.get("/api/router")
async def api_get_router(request: Request) -> dict[str, Any]:
    return request.app.state.event_router.summary()


@router.post("/api/router/rules")
async def api_create_router_rule(request: Request, req: RouterRuleCreateRequest) -> dict[str, Any]:
    rule = request.app.state.event_router.create_rule(req)
    return rule.model_dump()


@router.patch("/api/router/rules/{rule_id}")
async def api_toggle_router_rule(
    request: Request, rule_id: str, req: RuleToggleRequest
) -> dict[str, Any]:
    updated = request.app.state.event_router.toggle_rule(rule_id, req.enabled)
    if updated is None:
        raise HTTPException(status_code=404, detail="Router rule not found")
    return updated.model_dump()


@router.delete("/api/router/rules/{rule_id}")
async def api_delete_router_rule(request: Request, rule_id: str) -> dict[str, Any]:
    ok = request.app.state.event_router.delete_rule(rule_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Router rule not found")
    return {"deleted": rule_id}


@router.post("/api/router/events")
async def api_ingest_router_event(
    request: Request, req: RouterEventIngestRequest
) -> dict[str, Any]:
    return await request.app.state.event_router.ingest_event(
        req,
        db=request.app.state.db,
        orchestrator=request.app.state.orchestrator,
        goal_orchestrator=request.app.state.goal_orchestrator,
        broadcast_event=getattr(request.app.state, "broadcast_event", None),
    )


@router.post("/api/router/scan")
async def api_scan_router_watchers(request: Request) -> dict[str, Any]:
    return await request.app.state.event_router.scan_local_watchers(
        db=request.app.state.db,
        orchestrator=request.app.state.orchestrator,
        goal_orchestrator=request.app.state.goal_orchestrator,
        broadcast_event=getattr(request.app.state, "broadcast_event", None),
    )


@router.post("/api/router/tickets/{ticket_id}/dispatch")
async def api_dispatch_router_ticket(request: Request, ticket_id: str) -> dict[str, Any]:
    try:
        return await request.app.state.event_router.dispatch_ticket(
            ticket_id,
            db=request.app.state.db,
            goal_orchestrator=request.app.state.goal_orchestrator,
            broadcast_event=getattr(request.app.state, "broadcast_event", None),
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/router/tickets/{ticket_id}/dismiss")
async def api_dismiss_router_ticket(request: Request, ticket_id: str) -> dict[str, Any]:
    updated = request.app.state.event_router.dismiss_ticket(ticket_id)
    if updated is None:
        raise HTTPException(status_code=404, detail="Mandate Ticket not found")
    return updated.model_dump()


@router.post("/api/router/subscriptions")
async def api_create_subscription(
    request: Request, req: ThreadSubscriptionCreateRequest
) -> dict[str, Any]:
    sub = request.app.state.event_router.register_subscription(req)
    return sub.model_dump()


@router.post("/api/router/subscriptions/{sub_id}/deliver")
async def api_deliver_subscription(
    request: Request, sub_id: str, req: DeliverSubscriptionEventRequest
) -> dict[str, Any]:
    try:
        return await request.app.state.event_router.deliver_to_subscription(
            sub_id,
            event_kind=req.event_kind,
            author=req.author,
            title=req.title,
            body=req.body,
            orchestrator=request.app.state.orchestrator,
            goal_orchestrator=request.app.state.goal_orchestrator,
            broadcast_event=getattr(request.app.state, "broadcast_event", None),
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/api/router/subscriptions/{sub_id}")
async def api_delete_subscription(request: Request, sub_id: str) -> dict[str, Any]:
    ok = request.app.state.event_router.delete_subscription(sub_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Thread subscription not found")
    return {"deleted": sub_id}
