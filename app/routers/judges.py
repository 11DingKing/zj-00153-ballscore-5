from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List, Optional

from app import models, schemas
from app.database import get_db

router = APIRouter(prefix="/judges", tags=["judges"])


@router.post("/", response_model=schemas.Judge)
def create_judge(judge_in: schemas.JudgeCreate, db: Session = Depends(get_db)):
    if judge_in.delegation_id is not None:
        delegation = db.query(models.Delegation).filter(
            models.Delegation.id == judge_in.delegation_id
        ).first()
        if not delegation:
            raise HTTPException(status_code=400, detail="代表队不存在")
    db_judge = models.Judge(**judge_in.model_dump())
    db.add(db_judge)
    db.commit()
    db.refresh(db_judge)
    return db_judge


@router.get("/", response_model=List[schemas.Judge])
def list_judges(is_chief: Optional[bool] = None, db: Session = Depends(get_db)):
    query = db.query(models.Judge)
    if is_chief is not None:
        query = query.filter(models.Judge.is_chief == is_chief)
    return query.all()


@router.get("/{judge_id}", response_model=schemas.Judge)
def get_judge(judge_id: int, db: Session = Depends(get_db)):
    judge = db.query(models.Judge).filter(models.Judge.id == judge_id).first()
    if not judge:
        raise HTTPException(status_code=404, detail="评委不存在")
    return judge
