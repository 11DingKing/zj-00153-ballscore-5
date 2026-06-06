from sqlalchemy import Column, Integer, String, Float, ForeignKey, DateTime, Boolean, Text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.database import Base


class Delegation(Base):
    __tablename__ = "delegations"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), unique=True, nullable=False, comment="代表队名称")
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Judge(Base):
    __tablename__ = "judges"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(50), nullable=False, comment="评委姓名")
    delegation_id = Column(Integer, ForeignKey("delegations.id"), nullable=True, comment="所属代表队ID，用于避嫌")
    is_chief = Column(Boolean, default=False, comment="是否为裁判长")
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    delegation = relationship("Delegation")
    scores = relationship("ScoreRecord", back_populates="judge")


class Category(Base):
    __tablename__ = "categories"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(50), unique=True, nullable=False, comment="比赛类别名称")
    description = Column(String(200), nullable=True, comment="类别描述")
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    teams = relationship("Team", back_populates="category")


class ScoreDimension(Base):
    __tablename__ = "score_dimensions"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(50), unique=True, nullable=False, comment="评分维度名称")
    max_score = Column(Float, nullable=False, comment="该维度分值上限")
    weight = Column(Float, nullable=False, comment="该维度权重")
    sort_order = Column(Integer, default=0, comment="排序")
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Team(Base):
    __tablename__ = "teams"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False, comment="参赛组合名称")
    delegation_id = Column(Integer, ForeignKey("delegations.id"), nullable=False, comment="所属代表队ID")
    category_id = Column(Integer, ForeignKey("categories.id"), nullable=False, comment="比赛类别ID")
    members = Column(String(200), nullable=True, comment="成员名单")
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    delegation = relationship("Delegation")
    category = relationship("Category", back_populates="teams")
    scores = relationship("ScoreRecord", back_populates="team")
    final_score = relationship("FinalScore", back_populates="team", uselist=False)


class ScoreRecord(Base):
    __tablename__ = "score_records"

    id = Column(Integer, primary_key=True, index=True)
    judge_id = Column(Integer, ForeignKey("judges.id"), nullable=False, comment="评委ID")
    team_id = Column(Integer, ForeignKey("teams.id"), nullable=False, comment="参赛组合ID")
    dimension_id = Column(Integer, ForeignKey("score_dimensions.id"), nullable=False, comment="评分维度ID")
    score = Column(Float, nullable=False, comment="打分")
    is_flagged = Column(Boolean, default=False, comment="是否标记为需复核（打分离群）")
    reviewed = Column(Boolean, default=False, comment="是否已复核")
    review_note = Column(Text, nullable=True, comment="复核备注")
    original_score = Column(Float, nullable=True, comment="原始分数（复核修改后保留）")
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    judge = relationship("Judge", back_populates="scores")
    team = relationship("Team", back_populates="scores")
    dimension = relationship("ScoreDimension")


class FinalScore(Base):
    __tablename__ = "final_scores"

    id = Column(Integer, primary_key=True, index=True)
    team_id = Column(Integer, ForeignKey("teams.id"), nullable=False, unique=True, comment="参赛组合ID")
    dimension_scores = Column(Text, nullable=False, comment="各维度加权平均分（JSON格式）")
    total_score = Column(Float, nullable=False, comment="最终成绩")
    artistic_score = Column(Float, nullable=False, comment="艺术表现维度得分（用于同分排名）")
    is_valid = Column(Boolean, default=False, comment="成绩是否有效（所有评委打分完成）")
    is_confirmed = Column(Boolean, default=False, comment="裁判长是否确认")
    is_published = Column(Boolean, default=False, comment="是否已发布")
    is_locked = Column(Boolean, default=False, comment="是否已锁定（发布后锁定）")
    rank = Column(Integer, nullable=True, comment="排名")
    confirmed_at = Column(DateTime(timezone=True), nullable=True)
    published_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    team = relationship("Team", back_populates="final_score")


class ReviewRecord(Base):
    __tablename__ = "review_records"

    id = Column(Integer, primary_key=True, index=True)
    score_record_id = Column(Integer, ForeignKey("score_records.id"), nullable=False, comment="打分记录ID")
    reviewer_id = Column(Integer, ForeignKey("judges.id"), nullable=False, comment="复核人ID")
    original_score = Column(Float, nullable=False, comment="原始分数")
    new_score = Column(Float, nullable=True, comment="修改后分数")
    is_modified = Column(Boolean, default=False, comment="是否改判")
    review_note = Column(Text, nullable=True, comment="复核说明")
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    score_record = relationship("ScoreRecord")
    reviewer = relationship("Judge", foreign_keys=[reviewer_id])
