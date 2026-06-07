from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from typing import List, Optional

from app import models, schemas, services
from app.database import get_db

router = APIRouter(prefix="/appeals", tags=["appeals"])


@router.post("/", response_model=schemas.Appeal)
def submit_appeal(
    appeal_in: schemas.AppealCreate,
    db: Session = Depends(get_db),
):
    try:
        return services.create_appeal(db, appeal_in)
    except services.AppealNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except services.AppealWindowClosedError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except services.InvalidAppealError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/", response_model=List[schemas.Appeal])
def list_appeals(
    status: Optional[str] = Query(None, description="申诉状态过滤"),
    team_id: Optional[int] = Query(None, description="参赛组合ID过滤"),
    delegation_id: Optional[int] = Query(None, description="代表队ID过滤"),
    db: Session = Depends(get_db),
):
    return services.list_appeals(db, status=status, team_id=team_id, delegation_id=delegation_id)


@router.get("/{appeal_id}", response_model=schemas.AppealDetail)
def get_appeal(appeal_id: int, db: Session = Depends(get_db)):
    appeal = services.get_appeal_detail(db, appeal_id)
    if not appeal:
        raise HTTPException(status_code=404, detail="申诉不存在")
    return appeal


@router.post("/{appeal_id}/start-review", response_model=schemas.Appeal)
def start_review(
    appeal_id: int,
    chief_judge_id: int,
    db: Session = Depends(get_db),
):
    try:
        return services.start_appeal_review(db, appeal_id, chief_judge_id)
    except services.NotChiefJudgeError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except services.AppealNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except services.InvalidAppealError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{appeal_id}/resolve", response_model=schemas.Appeal)
def resolve_appeal(
    appeal_id: int,
    req: schemas.AppealResolutionRequest,
    db: Session = Depends(get_db),
):
    try:
        return services.resolve_appeal(
            db,
            appeal_id,
            req.chief_judge_id,
            req.resolution,
            req.score_adjustments,
        )
    except services.NotChiefJudgeError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except services.AppealNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except services.InvalidAppealError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{appeal_id}/reject", response_model=schemas.Appeal)
def reject_appeal(
    appeal_id: int,
    chief_judge_id: int,
    reason: str,
    db: Session = Depends(get_db),
):
    try:
        return services.reject_appeal(db, appeal_id, chief_judge_id, reason)
    except services.NotChiefJudgeError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except services.AppealNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except services.InvalidAppealError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/close-expired", response_model=dict)
def close_expired(db: Session = Depends(get_db)):
    count = services.close_expired_appeals(db)
    return {"closed_count": count}


@router.get("/window/{team_id}/status", response_model=dict)
def get_window_status(team_id: int, db: Session = Depends(get_db)):
    is_open = services.is_appeal_window_open(db, team_id)
    final = db.query(models.FinalScore).filter(
        models.FinalScore.team_id == team_id
    ).first()
    return {
        "team_id": team_id,
        "is_open": is_open,
        "appeal_window_end": final.appeal_window_end if final else None,
        "is_published": final.is_published if final else False,
    }


@router.get("/notifications/", response_model=List[schemas.Notification])
def list_notifications(
    recipient_type: Optional[str] = Query(None, description="接收者类型: delegation/judge"),
    recipient_id: Optional[int] = Query(None, description="接收者ID"),
    is_read: Optional[bool] = Query(None, description="是否已读"),
    db: Session = Depends(get_db),
):
    return services.list_notifications(db, recipient_type=recipient_type, recipient_id=recipient_id, is_read=is_read)


@router.post("/notifications/{notification_id}/read", response_model=schemas.Notification)
def mark_read(notification_id: int, db: Session = Depends(get_db)):
    notif = services.mark_notification_read(db, notification_id)
    if not notif:
        raise HTTPException(status_code=404, detail="通知不存在")
    return notif
