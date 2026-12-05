"""Google Calendar provider for deterministic booking execution."""
from __future__ import annotations
import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from typing import Any, Dict
import requests
def gmail_access_token():
    # Resolve at execution time so direct cron imports use persisted OAuth too.
    from gmail_connect import gmail_access_token as resolve_token
    return resolve_token()

BASE="https://www.googleapis.com/calendar/v3"

def _headers()->Dict[str,str]:
    return {"Authorization":f"Bearer {gmail_access_token()}","Content-Type":"application/json"}

def check_availability(req:Dict[str,Any])->Dict[str,Any]:
    calendar_id=os.environ.get("GOOGLE_CALENDAR_ID","primary").strip() or "primary"
    payload={"timeMin":req["start"],"timeMax":req["end"],"timeZone":req["timezone"],"items":[{"id":calendar_id}]}
    try:
        r=requests.post(f"{BASE}/freeBusy",headers=_headers(),json=payload,timeout=30)
        if not r.ok:return {"ok":False,"available":False,"error":f"Google Calendar freeBusy {r.status_code}: {r.text[:500]}"}
        calendar=(r.json().get("calendars") or {}).get(calendar_id)
        if not isinstance(calendar,dict) or calendar.get("errors") or not isinstance(calendar.get("busy"),list):
            return {"ok":False,"available":False,"error":"Calendar availability could not be verified"}
        busy=calendar["busy"]
        return {"ok":True,"available":len(busy)==0,"checked_start":req["start"],"checked_end":req["end"],"busy":busy}
    except Exception as exc:
        return {"ok":False,"available":False,"error":str(exc)[:500]}

def create_event(req:Dict[str,Any],*,summary:str,description:str="",idempotency_key:str="")->Dict[str,Any]:
    from app import customer_outreach_paused
    if customer_outreach_paused():
        return {"ok": False, "error": "Calendar changes are turned off in this workspace."}
    calendar_id=os.environ.get("GOOGLE_CALENDAR_ID","primary").strip() or "primary"
    body={
        "summary":str(summary or "Appointment")[:500],
        "description":str(description or "")[:4000],
        "start":{"dateTime":req["start"],"timeZone":req["timezone"]},
        "end":{"dateTime":req["end"],"timeZone":req["timezone"]},
        "attendees":[{"email":req["attendee_email"]}],
    }
    params={"sendUpdates":"all"}
    # Google Calendar event IDs provide idempotency. Only use a normalized key supplied by caller.
    if idempotency_key:
        body["id"]=idempotency_key.lower()[:1024]
    try:
        r=requests.post(f"{BASE}/calendars/{requests.utils.quote(calendar_id,safe='')}/events",headers=_headers(),params=params,json=body,timeout=30)
        if not r.ok:return {"ok":False,"error":f"Google Calendar create {r.status_code}: {r.text[:500]}"}
        data=r.json()
        return {"ok":True,"event_id":data.get("id") or "","event_url":data.get("htmlLink") or "","start":((data.get("start") or {}).get("dateTime") or ""),"end":((data.get("end") or {}).get("dateTime") or "")}
    except Exception as exc:
        return {"ok":False,"error":str(exc)[:500]}


def get_event(event_id:str)->Dict[str,Any]:
    calendar_id=os.environ.get("GOOGLE_CALENDAR_ID","primary").strip() or "primary"
    try:
        r=requests.get(
            f"{BASE}/calendars/{requests.utils.quote(calendar_id,safe='')}/events/{requests.utils.quote(str(event_id),safe='')}",
            headers=_headers(),timeout=30,
        )
        if r.status_code==404:return {"ok":False,"found":False,"event_id":str(event_id)}
        if not r.ok:return {"ok":False,"found":None,"error":f"Google Calendar get {r.status_code}: {r.text[:500]}"}
        data=r.json()
        return {"ok":True,"found":True,"event_id":data.get("id") or "","event_url":data.get("htmlLink") or "","start":((data.get("start") or {}).get("dateTime") or ""),"end":((data.get("end") or {}).get("dateTime") or ""),"etag":data.get("etag"),"status":data.get("status"),"attendees":data.get("attendees") or []}
    except Exception as exc:
        return {"ok":False,"found":None,"error":str(exc)[:500]}


def cancel_event(event_id, attendee_email):
    from app import customer_outreach_paused
    if customer_outreach_paused():
        return {"ok": False, "error": "Calendar changes are turned off in this workspace."}
    existing=get_event(event_id)
    if existing.get("status")=="cancelled" or existing.get("found") is False:
        return {"ok":True,"event_id":event_id,"already_cancelled":True}
    if not existing.get("ok") or not existing.get("etag"):
        return {"ok":False,"error":"CANCELLATION_EVENT_UNVERIFIED"}
    if attendee_email.lower() not in {str(a.get("email") or "").lower() for a in existing.get("attendees",[])}:
        return {"ok":False,"error":"EVENT_ATTENDEE_MISMATCH","definitely_not_executed":True}
    calendar_id=os.environ.get("GOOGLE_CALENDAR_ID","primary").strip() or "primary"
    try:
        headers=_headers();headers["If-Match"]=existing["etag"]
        response=requests.delete(f"{BASE}/calendars/{requests.utils.quote(calendar_id,safe='')}/events/{requests.utils.quote(event_id,safe='')}",headers=headers,params={"sendUpdates":"all"},timeout=30)
        if response.ok:return {"ok":True,"event_id":event_id}
        return {"ok":False,"error":f"CANCELLATION_HTTP_{response.status_code}"}
    except Exception:
        return {"ok":False,"error":"CANCELLATION_OUTCOME_UNCERTAIN"}


def reschedule_event(event_id, req):
    """Update the known appointment conditionally; never insert another event."""
    try:
        start=datetime.fromisoformat(req["start"].replace("Z","+00:00"))
        end=datetime.fromisoformat(req["end"].replace("Z","+00:00"))
        ZoneInfo(req["timezone"])
        if start.tzinfo is None or end.tzinfo is None or end<=start or start<=datetime.now(timezone.utc):
            raise ValueError("invalid window")
    except (ValueError,KeyError,TypeError):
        return {"ok":False,"error":"INVALID_RESCHEDULE_WINDOW","definitely_not_executed":True}
    existing=get_event(event_id)
    if not existing.get("ok") or existing.get("status")=="cancelled" or not existing.get("etag"):
        return {"ok":False,"error":"EXISTING_EVENT_UNVERIFIED","definitely_not_executed":True}
    attendees={str(x.get("email") or "").lower() for x in existing.get("attendees",[])}
    if str(req.get("attendee_email") or "").lower() not in attendees:
        return {"ok":False,"error":"EVENT_ATTENDEE_MISMATCH","definitely_not_executed":True}
    # Repeating an already completed update is a read-only reconciliation.
    if existing.get("start")==req["start"] and existing.get("end")==req["end"]:
        return existing
    availability=check_availability(req)
    if not availability.get("ok") or not availability.get("available"):
        return {"ok":False,"error":"RESCHEDULE_TIME_UNAVAILABLE","definitely_not_executed":True}
    calendar_id=os.environ.get("GOOGLE_CALENDAR_ID","primary").strip() or "primary"
    headers=_headers();headers["If-Match"]=existing["etag"]
    body={"start":{"dateTime":req["start"],"timeZone":req["timezone"]},"end":{"dateTime":req["end"],"timeZone":req["timezone"]}}
    try:
        response=requests.patch(f"{BASE}/calendars/{requests.utils.quote(calendar_id,safe='')}/events/{requests.utils.quote(event_id,safe='')}",headers=headers,json=body,params={"sendUpdates":"all"},timeout=30)
        if not response.ok:
            return {"ok":False,"error":f"RESCHEDULE_HTTP_{response.status_code}","definitely_not_executed":response.status_code in (400,401,403,404,409,412)}
        proof=get_event(event_id)
        if proof.get("ok") and proof.get("start")==req["start"] and proof.get("end")==req["end"]:
            return proof
        return {"ok":False,"error":"RESCHEDULE_READBACK_UNCONFIRMED"}
    except Exception:
        return {"ok":False,"error":"RESCHEDULE_OUTCOME_UNCERTAIN"}
