from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List

from app import models, schemas
from app.database import get_db

router = APIRouter(prefix="/delegations", tags=["delegations"])


@router.post("/", response_model=schemas.Delegation)
def create_delegation(delegation_in: schemas.DelegationCreate, db: Session = Depends(get_db)):
    existing = db.query(models.Delegation).filter(
        models.Delegation.name == delegation_in.name
    ).first()
    if existing:
        raise HTTPException(status_code=400, detail="代表队名称已存在")
    db_delegation = models.Delegation(**delegation_in.model_dump())
    db.add(db_delegation)
    db.commit()
    db.refresh(db_delegation)
    return db_delegation


@router.get("/", response_model=List[schemas.Delegation])
def list_delegations(db: Session = Depends(get_db)):
    return db.query(models.Delegation).all()
