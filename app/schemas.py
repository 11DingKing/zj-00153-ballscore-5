from datetime import datetime
from typing import Optional, List, Dict
from pydantic import BaseModel, Field


class DelegationBase(BaseModel):
    name: str


class DelegationCreate(DelegationBase):
    pass


class Delegation(DelegationBase):
    id: int
    created_at: datetime

    class Config:
        from_attributes = True


class JudgeBase(BaseModel):
    name: str
    delegation_id: Optional[int] = None
    is_chief: bool = False


class JudgeCreate(JudgeBase):
    pass


class Judge(JudgeBase):
    id: int
    delegation: Optional[Delegation] = None
    created_at: datetime

    class Config:
        from_attributes = True


class CategoryBase(BaseModel):
    name: str
    description: Optional[str] = None


class CategoryCreate(CategoryBase):
    pass


class Category(CategoryBase):
    id: int
    created_at: datetime

    class Config:
        from_attributes = True


class ScoreDimensionBase(BaseModel):
    name: str
    max_score: float
    weight: float
    sort_order: int = 0


class ScoreDimensionCreate(ScoreDimensionBase):
    pass


class ScoreDimension(ScoreDimensionBase):
    id: int
    created_at: datetime

    class Config:
        from_attributes = True


class TeamBase(BaseModel):
    name: str
    delegation_id: int
    category_id: int
    members: Optional[str] = None


class TeamCreate(TeamBase):
    pass


class Team(TeamBase):
    id: int
    delegation: Delegation
    category: Category
    created_at: datetime

    class Config:
        from_attributes = True


class ScoreRecordBase(BaseModel):
    judge_id: int
    team_id: int
    dimension_id: int
    score: float


class ScoreRecordCreate(ScoreRecordBase):
    pass


class ScoreRecordBatchCreate(BaseModel):
    judge_id: int
    team_id: int
    scores: Dict[int, float] = Field(description="key为维度ID，value为分数")


class ScoreRecord(ScoreRecordBase):
    id: int
    is_flagged: bool
    reviewed: bool
    review_note: Optional[str] = None
    original_score: Optional[float] = None
    dimension: ScoreDimension
    created_at: datetime
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class ScoreRecordUpdate(BaseModel):
    score: Optional[float] = None
    reviewed: Optional[bool] = None
    review_note: Optional[str] = None


class FinalScoreBase(BaseModel):
    team_id: int


class FinalScore(FinalScoreBase):
    id: int
    dimension_scores: str
    total_score: float
    artistic_score: float
    is_valid: bool
    is_confirmed: bool
    is_published: bool
    is_locked: bool
    rank: Optional[int] = None
    confirmed_at: Optional[datetime] = None
    published_at: Optional[datetime] = None
    team: Team
    created_at: datetime
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class ReviewRecordBase(BaseModel):
    score_record_id: int
    reviewer_id: int
    original_score: float
    new_score: Optional[float] = None
    is_modified: bool = False
    review_note: Optional[str] = None


class ReviewRecordCreate(ReviewRecordBase):
    pass


class ReviewRecord(ReviewRecordBase):
    id: int
    created_at: datetime

    class Config:
        from_attributes = True


class TeamScoresResponse(BaseModel):
    team: Team
    scores_by_judge: Dict[int, List[ScoreRecord]]
    final_score: Optional[FinalScore] = None
    is_complete: bool
    total_judges: int
    completed_judges: int


class RankItem(BaseModel):
    rank: int
    team_name: str
    delegation_name: str
    total_score: float
    artistic_score: float


class CategoryRankingResponse(BaseModel):
    category: Category
    rankings: List[RankItem]


class StatisticsResponse(BaseModel):
    category_distribution: Dict[str, Dict[str, float]]
    judge_dispersion: Dict[str, Dict[str, float]]
    review_modification_count: int
