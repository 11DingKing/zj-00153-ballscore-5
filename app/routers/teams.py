from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List, Optional, Dict

from app import models, schemas, services
from app.database import get_db

router = APIRouter(prefix="/teams", tags=["teams"])


@router.post("/", response_model=schemas.Team)
def create_team(team_in: schemas.TeamCreate, db: Session = Depends(get_db)):
    delegation = db.query(models.Delegation).filter(
        models.Delegation.id == team_in.delegation_id
    ).first()
    if not delegation:
        raise HTTPException(status_code=400, detail="代表队不存在")
    category = db.query(models.Category).filter(
        models.Category.id == team_in.category_id
    ).first()
    if not category:
        raise HTTPException(status_code=400, detail="比赛类别不存在")
    db_team = models.Team(**team_in.model_dump())
    db.add(db_team)
    db.commit()
    db.refresh(db_team)
    return db_team


@router.get("/", response_model=List[schemas.Team])
def list_teams(category_id: Optional[int] = None, db: Session = Depends(get_db)):
    query = db.query(models.Team)
    if category_id is not None:
        query = query.filter(models.Team.category_id == category_id)
    return query.all()


@router.get("/{team_id}", response_model=schemas.Team)
def get_team(team_id: int, db: Session = Depends(get_db)):
    team = db.query(models.Team).filter(models.Team.id == team_id).first()
    if not team:
        raise HTTPException(status_code=404, detail="参赛组合不存在")
    return team


@router.get("/{team_id}/scores", response_model=schemas.TeamScoresResponse)
def get_team_scores(team_id: int, db: Session = Depends(get_db)):
    team = db.query(models.Team).filter(models.Team.id == team_id).first()
    if not team:
        raise HTTPException(status_code=404, detail="参赛组合不存在")

    scores = db.query(models.ScoreRecord).filter(
        models.ScoreRecord.team_id == team_id
    ).all()

    scores_by_judge: Dict[int, List[schemas.ScoreRecord]] = {}
    for s in scores:
        if s.judge_id not in scores_by_judge:
            scores_by_judge[s.judge_id] = []
        scores_by_judge[s.judge_id].append(s)

    final_score = db.query(models.FinalScore).filter(
        models.FinalScore.team_id == team_id
    ).first()

    completed, total, is_complete = services.get_team_scores_status(db, team_id)

    return schemas.TeamScoresResponse(
        team=team,
        scores_by_judge=scores_by_judge,
        final_score=final_score,
        is_complete=is_complete,
        total_judges=total,
        completed_judges=completed,
    )


@router.post("/{team_id}/confirm", response_model=schemas.FinalScore)
def confirm_team_score(
    team_id: int,
    chief_judge_id: int,
    db: Session = Depends(get_db),
):
    try:
        result = services.confirm_final_score(db, team_id, chief_judge_id)
    except services.NotChiefJudgeError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except services.ScoreLockedError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except services.InvalidScoreError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not result:
        raise HTTPException(status_code=404, detail="成绩记录不存在")
    return result


@router.post("/{team_id}/publish", response_model=schemas.FinalScore)
def publish_team_score(
    team_id: int,
    chief_judge_id: int,
    db: Session = Depends(get_db),
):
    try:
        result = services.publish_final_score(db, team_id, chief_judge_id)
    except services.NotChiefJudgeError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except services.ScoreLockedError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except services.InvalidScoreError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not result:
        raise HTTPException(status_code=404, detail="成绩记录不存在")
    return result


@router.get("/{team_id}/eligible-judges")
def get_eligible_judges(team_id: int, db: Session = Depends(get_db)):
    team = db.query(models.Team).filter(models.Team.id == team_id).first()
    if not team:
        raise HTTPException(status_code=404, detail="参赛组合不存在")
    judge_ids = services.get_all_judges_for_team(db, team_id)
    judges = db.query(models.Judge).filter(models.Judge.id.in_(judge_ids)).all()
    return {"team_id": team_id, "eligible_judges": judges}
