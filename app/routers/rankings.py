from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List

from app import models, schemas, services
from app.database import get_db

router = APIRouter(prefix="/rankings", tags=["rankings"])


@router.get("/category/{category_id}", response_model=schemas.CategoryRankingResponse)
def get_category_ranking(category_id: int, db: Session = Depends(get_db)):
    category = db.query(models.Category).filter(models.Category.id == category_id).first()
    if not category:
        raise HTTPException(status_code=404, detail="比赛类别不存在")
    rankings = services.get_category_ranking(db, category_id)
    return schemas.CategoryRankingResponse(category=category, rankings=rankings)


@router.get("/statistics", response_model=schemas.StatisticsResponse)
def get_statistics(db: Session = Depends(get_db)):
    return services.get_statistics(db)
