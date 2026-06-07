from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List, Optional

from app import models, schemas, services
from app.database import get_db

router = APIRouter(prefix="/scores", tags=["scores"])


@router.post("/", response_model=schemas.ScoreRecord)
def create_score(
    score_in: schemas.ScoreRecordCreate,
    db: Session = Depends(get_db),
):
    try:
        return services.create_score_record(db, score_in)
    except services.ConflictOfInterestError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except services.ScoreLockedError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except services.InvalidScoreError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/batch", response_model=List[schemas.ScoreRecord])
def create_scores_batch(
    batch_in: schemas.ScoreRecordBatchCreate,
    db: Session = Depends(get_db),
):
    try:
        return services.create_score_records_batch(db, batch_in)
    except services.ConflictOfInterestError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except services.ScoreLockedError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/flagged", response_model=List[schemas.ScoreRecord])
def list_flagged_scores(
    reviewed: Optional[bool] = None,
    db: Session = Depends(get_db),
):
    query = db.query(models.ScoreRecord).filter(models.ScoreRecord.is_flagged == True)
    if reviewed is not None:
        query = query.filter(models.ScoreRecord.reviewed == reviewed)
    return query.all()


@router.post("/{score_id}/review", response_model=schemas.ScoreRecord)
def review_score(
    score_id: int,
    reviewer_id: int,
    new_score: Optional[float] = None,
    review_note: Optional[str] = None,
    db: Session = Depends(get_db),
):
    try:
        return services.review_score_record(
            db, score_id, reviewer_id, new_score, review_note
        )
    except services.NotChiefJudgeError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except services.ScoreLockedError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except services.InvalidScoreError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.put("/{score_id}", response_model=schemas.ScoreRecord)
def update_score(
    score_id: int,
    update_in: schemas.ScoreRecordUpdate,
    judge_id: int,
    db: Session = Depends(get_db),
):
    record = db.query(models.ScoreRecord).filter(models.ScoreRecord.id == score_id).first()
    if not record:
        raise HTTPException(status_code=404, detail="打分记录不存在")

    if record.judge_id != judge_id:
        raise HTTPException(status_code=403, detail="只能修改本人的打分记录")

    try:
        if services.check_conflict_of_interest(db, judge_id, record.team_id):
            raise services.ConflictOfInterestError("评委不能给自己所在代表队的组合打分")
    except services.ConflictOfInterestError as e:
        raise HTTPException(status_code=403, detail=str(e))

    if services.check_score_locked(db, record.team_id):
        raise HTTPException(status_code=400, detail="成绩已锁定，无法修改")

    if update_in.score is not None:
        dimension = db.query(models.ScoreDimension).filter(
            models.ScoreDimension.id == record.dimension_id
        ).first()
        if update_in.score < 0 or update_in.score > dimension.max_score:
            raise HTTPException(
                status_code=400,
                detail=f"分数必须在0到{dimension.max_score}之间",
            )
        record.original_score = record.score
        record.score = update_in.score
        record.reviewed = False
        record.is_flagged = False

    if update_in.reviewed is not None:
        record.reviewed = update_in.reviewed
    if update_in.review_note is not None:
        record.review_note = update_in.review_note

    db.commit()
    db.refresh(record)
    services.flag_outlier_scores(db, record.team_id)
    services.calculate_team_final_score(db, record.team_id)
    return record
