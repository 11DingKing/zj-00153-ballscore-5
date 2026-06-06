from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List

from app import models, schemas
from app.database import get_db

router = APIRouter(prefix="/dimensions", tags=["dimensions"])


@router.post("/", response_model=schemas.ScoreDimension)
def create_dimension(dim_in: schemas.ScoreDimensionCreate, db: Session = Depends(get_db)):
    existing = db.query(models.ScoreDimension).filter(
        models.ScoreDimension.name == dim_in.name
    ).first()
    if existing:
        raise HTTPException(status_code=400, detail="评分维度已存在")
    db_dim = models.ScoreDimension(**dim_in.model_dump())
    db.add(db_dim)
    db.commit()
    db.refresh(db_dim)
    return db_dim


@router.get("/", response_model=List[schemas.ScoreDimension])
def list_dimensions(db: Session = Depends(get_db)):
    return db.query(models.ScoreDimension).order_by(models.ScoreDimension.sort_order).all()
