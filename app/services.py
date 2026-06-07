import json
import statistics
from typing import List, Dict, Optional, Tuple
from sqlalchemy.orm import Session

from app import models, schemas


class ConflictOfInterestError(Exception):
    pass


class ScoreLockedError(Exception):
    pass


class InvalidScoreError(Exception):
    pass


class NotChiefJudgeError(Exception):
    pass


def check_conflict_of_interest(db: Session, judge_id: int, team_id: int) -> bool:
    judge = db.query(models.Judge).filter(models.Judge.id == judge_id).first()
    team = db.query(models.Team).filter(models.Team.id == team_id).first()
    if not judge or not team:
        return False
    if judge.delegation_id and team.delegation_id == judge.delegation_id:
        return True
    return False


def check_score_locked(db: Session, team_id: int) -> bool:
    final_score = db.query(models.FinalScore).filter(
        models.FinalScore.team_id == team_id
    ).first()
    return final_score.is_locked if final_score else False


def get_all_judges_for_team(db: Session, team_id: int) -> List[int]:
    team = db.query(models.Team).filter(models.Team.id == team_id).first()
    if not team:
        return []
    all_judges = db.query(models.Judge).all()
    eligible_judges = [
        j.id for j in all_judges
        if not j.delegation_id or j.delegation_id != team.delegation_id
    ]
    return eligible_judges


def create_score_record(
    db: Session, score_in: schemas.ScoreRecordCreate
) -> models.ScoreRecord:
    if check_conflict_of_interest(db, score_in.judge_id, score_in.team_id):
        raise ConflictOfInterestError("评委不能给自己所在代表队的组合打分")

    if check_score_locked(db, score_in.team_id):
        raise ScoreLockedError("该组合成绩已发布锁定，无法修改打分")

    dimension = db.query(models.ScoreDimension).filter(
        models.ScoreDimension.id == score_in.dimension_id
    ).first()
    if not dimension:
        raise InvalidScoreError("评分维度不存在")
    if score_in.score < 0 or score_in.score > dimension.max_score:
        raise InvalidScoreError(
            f"分数必须在0到{dimension.max_score}之间"
        )

    existing = db.query(models.ScoreRecord).filter(
        models.ScoreRecord.judge_id == score_in.judge_id,
        models.ScoreRecord.team_id == score_in.team_id,
        models.ScoreRecord.dimension_id == score_in.dimension_id,
    ).first()

    if existing:
        existing.original_score = existing.score
        existing.score = score_in.score
        existing.reviewed = False
        existing.is_flagged = False
        db.commit()
        db.refresh(existing)
        result = existing
    else:
        db_score = models.ScoreRecord(**score_in.model_dump())
        db.add(db_score)
        db.commit()
        db.refresh(db_score)
        result = db_score

    flag_outlier_scores(db, score_in.team_id)
    calculate_team_final_score(db, score_in.team_id)

    return result


def create_score_records_batch(
    db: Session, batch_in: schemas.ScoreRecordBatchCreate
) -> List[models.ScoreRecord]:
    if check_conflict_of_interest(db, batch_in.judge_id, batch_in.team_id):
        raise ConflictOfInterestError("评委不能给自己所在代表队的组合打分")

    if check_score_locked(db, batch_in.team_id):
        raise ScoreLockedError("该组合成绩已发布锁定，无法修改打分")

    created = []
    for dimension_id, score in batch_in.scores.items():
        score_in = schemas.ScoreRecordCreate(
            judge_id=batch_in.judge_id,
            team_id=batch_in.team_id,
            dimension_id=dimension_id,
            score=score,
        )
        if check_conflict_of_interest(db, score_in.judge_id, score_in.team_id):
            continue
        dimension = db.query(models.ScoreDimension).filter(
            models.ScoreDimension.id == dimension_id
        ).first()
        if not dimension:
            continue
        if score < 0 or score > dimension.max_score:
            continue

        existing = db.query(models.ScoreRecord).filter(
            models.ScoreRecord.judge_id == batch_in.judge_id,
            models.ScoreRecord.team_id == batch_in.team_id,
            models.ScoreRecord.dimension_id == dimension_id,
        ).first()

        if existing:
            existing.original_score = existing.score
            existing.score = score
            existing.reviewed = False
            existing.is_flagged = False
            db.commit()
            db.refresh(existing)
            created.append(existing)
        else:
            db_score = models.ScoreRecord(**score_in.model_dump())
            db.add(db_score)
            db.commit()
            db.refresh(db_score)
            created.append(db_score)

    flag_outlier_scores(db, batch_in.team_id)
    calculate_team_final_score(db, batch_in.team_id)

    return created


def detect_outliers(scores: List[float]) -> List[int]:
    if len(scores) < 3:
        return []
    mean = statistics.mean(scores)
    if len(scores) >= 3:
        std = statistics.stdev(scores)
    else:
        std = 0
    if std == 0:
        return []
    outliers = []
    for i, s in enumerate(scores):
        z = abs(s - mean) / std
        if z > 1.5:
            outliers.append(i)
    return outliers


def flag_outlier_scores(db: Session, team_id: int) -> None:
    dimensions = db.query(models.ScoreDimension).all()
    for dim in dimensions:
        records = db.query(models.ScoreRecord).filter(
            models.ScoreRecord.team_id == team_id,
            models.ScoreRecord.dimension_id == dim.id,
        ).all()
        if not records:
            continue
        scores = [r.score for r in records]
        outlier_indices = detect_outliers(scores)
        for idx, r in enumerate(records):
            if idx in outlier_indices:
                r.is_flagged = True
            else:
                if not r.reviewed:
                    r.is_flagged = False
    db.commit()


def _remove_highest_lowest(values: List[float]) -> List[float]:
    if len(values) < 3:
        return list(values)
    sorted_vals = sorted(values)
    trimmed = sorted_vals[1:-1]
    return trimmed if trimmed else list(values)


def calculate_team_final_score(db: Session, team_id: int) -> Optional[models.FinalScore]:
    team = db.query(models.Team).filter(models.Team.id == team_id).first()
    if not team:
        return None

    eligible_judge_ids = get_all_judges_for_team(db, team_id)
    dimensions = db.query(models.ScoreDimension).order_by(
        models.ScoreDimension.sort_order
    ).all()

    if not dimensions or not eligible_judge_ids:
        return None

    all_records = db.query(models.ScoreRecord).filter(
        models.ScoreRecord.team_id == team_id
    ).all()

    records_by_judge_dim: Dict[Tuple[int, int], models.ScoreRecord] = {}
    for r in all_records:
        records_by_judge_dim[(r.judge_id, r.dimension_id)] = r

    completed_judges = set()
    for jid in eligible_judge_ids:
        has_all = all(
            (jid, dim.id) in records_by_judge_dim for dim in dimensions
        )
        if has_all:
            completed_judges.add(jid)

    is_valid = len(completed_judges) == len(eligible_judge_ids) and len(eligible_judge_ids) > 0

    dimension_weighted_avgs: Dict[str, float] = {}
    total_score = 0.0
    artistic_score = 0.0

    for dim in dimensions:
        dim_scores = []
        for jid in completed_judges:
            key = (jid, dim.id)
            if key in records_by_judge_dim:
                dim_scores.append(records_by_judge_dim[key].score)

        if dim_scores:
            trimmed = _remove_highest_lowest(dim_scores)
            avg = statistics.mean(trimmed) if trimmed else statistics.mean(dim_scores)
            weighted = avg * dim.weight
            dimension_weighted_avgs[dim.name] = round(weighted, 4)
            total_score += weighted
            if dim.name == "艺术表现":
                artistic_score = round(weighted, 4)

    existing = db.query(models.FinalScore).filter(
        models.FinalScore.team_id == team_id
    ).first()

    data = {
        "team_id": team_id,
        "dimension_scores": json.dumps(dimension_weighted_avgs, ensure_ascii=False),
        "total_score": round(total_score, 4),
        "artistic_score": round(artistic_score, 4),
        "is_valid": is_valid,
    }

    if existing:
        if existing.is_locked:
            return existing
        for k, v in data.items():
            setattr(existing, k, v)
        db.commit()
        db.refresh(existing)
        return existing
    else:
        final = models.FinalScore(**data)
        db.add(final)
        db.commit()
        db.refresh(final)
        return final


def get_team_scores_status(db: Session, team_id: int) -> Tuple[int, int, bool]:
    eligible_judge_ids = get_all_judges_for_team(db, team_id)
    dimensions = db.query(models.ScoreDimension).all()

    if not dimensions:
        return 0, 0, False

    all_records = db.query(models.ScoreRecord).filter(
        models.ScoreRecord.team_id == team_id
    ).all()
    records_by_judge_dim: Dict[Tuple[int, int], models.ScoreRecord] = {}
    for r in all_records:
        records_by_judge_dim[(r.judge_id, r.dimension_id)] = r

    completed_judges = 0
    for jid in eligible_judge_ids:
        has_all = all(
            (jid, dim.id) in records_by_judge_dim for dim in dimensions
        )
        if has_all:
            completed_judges += 1

    is_complete = completed_judges == len(eligible_judge_ids) and len(eligible_judge_ids) > 0
    return completed_judges, len(eligible_judge_ids), is_complete


def confirm_final_score(
    db: Session, team_id: int, chief_judge_id: int
) -> Optional[models.FinalScore]:
    chief = db.query(models.Judge).filter(models.Judge.id == chief_judge_id).first()
    if not chief or not chief.is_chief:
        raise NotChiefJudgeError("只有裁判长可以确认成绩")

    final = db.query(models.FinalScore).filter(
        models.FinalScore.team_id == team_id
    ).first()
    if not final:
        return None
    if final.is_locked:
        raise ScoreLockedError("成绩已锁定，无法确认")
    if not final.is_valid:
        raise InvalidScoreError("成绩无效，所有评委尚未完成打分")

    from datetime import datetime
    final.is_confirmed = True
    final.confirmed_at = datetime.now()
    db.commit()
    db.refresh(final)
    return final


def publish_final_score(
    db: Session, team_id: int, chief_judge_id: int
) -> Optional[models.FinalScore]:
    chief = db.query(models.Judge).filter(models.Judge.id == chief_judge_id).first()
    if not chief or not chief.is_chief:
        raise NotChiefJudgeError("只有裁判长可以发布成绩")

    final = db.query(models.FinalScore).filter(
        models.FinalScore.team_id == team_id
    ).first()
    if not final:
        return None
    if final.is_locked:
        raise ScoreLockedError("成绩已锁定")
    if not final.is_confirmed:
        raise InvalidScoreError("成绩尚未经裁判长确认，无法发布")

    from datetime import datetime
    final.is_published = True
    final.is_locked = True
    final.published_at = datetime.now()
    db.commit()
    db.refresh(final)

    _update_category_rankings(db, final.team.category_id)
    return final


def _update_category_rankings(db: Session, category_id: int) -> None:
    teams = db.query(models.Team).filter(
        models.Team.category_id == category_id
    ).all()

    team_scores = []
    for team in teams:
        fs = db.query(models.FinalScore).filter(
            models.FinalScore.team_id == team.id,
            models.FinalScore.is_published == True,
        ).first()
        if fs:
            team_scores.append((fs, team))

    team_scores.sort(key=lambda x: (-x[0].total_score, -x[0].artistic_score))

    for rank, (fs, _) in enumerate(team_scores, start=1):
        fs.rank = rank
    db.commit()


def get_category_ranking(db: Session, category_id: int) -> List[schemas.RankItem]:
    teams = db.query(models.Team).filter(
        models.Team.category_id == category_id
    ).all()

    results = []
    for team in teams:
        fs = db.query(models.FinalScore).filter(
            models.FinalScore.team_id == team.id,
            models.FinalScore.is_published == True,
        ).first()
        if fs and fs.rank:
            results.append(schemas.RankItem(
                rank=fs.rank,
                team_name=team.name,
                delegation_name=team.delegation.name if team.delegation else "",
                total_score=round(fs.total_score, 4),
                artistic_score=round(fs.artistic_score, 4),
            ))

    results.sort(key=lambda x: x.rank)
    return results


def review_score_record(
    db: Session,
    score_record_id: int,
    reviewer_id: int,
    new_score: Optional[float] = None,
    review_note: Optional[str] = None,
) -> models.ScoreRecord:
    reviewer = db.query(models.Judge).filter(models.Judge.id == reviewer_id).first()
    if not reviewer or not reviewer.is_chief:
        raise NotChiefJudgeError("只有裁判长可以执行复核")

    record = db.query(models.ScoreRecord).filter(
        models.ScoreRecord.id == score_record_id
    ).first()
    if not record:
        raise InvalidScoreError("打分记录不存在")

    if check_score_locked(db, record.team_id):
        raise ScoreLockedError("该组合成绩已发布锁定，无法复核修改")

    original_score = record.score
    is_modified = False

    if new_score is not None:
        dimension = db.query(models.ScoreDimension).filter(
            models.ScoreDimension.id == record.dimension_id
        ).first()
        if new_score < 0 or new_score > dimension.max_score:
            raise InvalidScoreError(
                f"分数必须在0到{dimension.max_score}之间"
            )
        if new_score != original_score:
            is_modified = True
            if record.original_score is None:
                record.original_score = original_score
            record.score = new_score

    record.reviewed = True
    record.is_flagged = False
    record.review_note = review_note
    db.commit()
    db.refresh(record)

    review_record = models.ReviewRecord(
        score_record_id=score_record_id,
        reviewer_id=reviewer_id,
        original_score=original_score,
        new_score=new_score if is_modified else None,
        is_modified=is_modified,
        review_note=review_note,
    )
    db.add(review_record)
    db.commit()

    flag_outlier_scores(db, record.team_id)
    calculate_team_final_score(db, record.team_id)

    return record


def get_statistics(db: Session) -> schemas.StatisticsResponse:
    category_distribution: Dict[str, Dict[str, float]] = {}
    categories = db.query(models.Category).all()
    for cat in categories:
        teams = db.query(models.Team).filter(models.Team.category_id == cat.id).all()
        scores = []
        for team in teams:
            fs = db.query(models.FinalScore).filter(
                models.FinalScore.team_id == team.id,
                models.FinalScore.is_published == True,
            ).first()
            if fs:
                scores.append(fs.total_score)
        if scores:
            category_distribution[cat.name] = {
                "min": min(scores),
                "max": max(scores),
                "avg": round(statistics.mean(scores), 4),
                "count": len(scores),
            }
        else:
            category_distribution[cat.name] = {
                "min": 0,
                "max": 0,
                "avg": 0,
                "count": 0,
            }

    judge_dispersion: Dict[str, Dict[str, float]] = {}
    judges = db.query(models.Judge).all()
    for judge in judges:
        records = db.query(models.ScoreRecord).filter(
            models.ScoreRecord.judge_id == judge.id
        ).all()
        if records:
            scores = [r.score for r in records]
            dispersion = {
                "count": len(scores),
                "avg": round(statistics.mean(scores), 4),
            }
            if len(scores) >= 2:
                dispersion["stdev"] = round(statistics.stdev(scores), 4)
                dispersion["variance"] = round(statistics.variance(scores), 4)
            else:
                dispersion["stdev"] = 0
                dispersion["variance"] = 0
            judge_dispersion[judge.name] = dispersion

    review_modification_count = db.query(models.ReviewRecord).filter(
        models.ReviewRecord.is_modified == True
    ).count()

    return schemas.StatisticsResponse(
        category_distribution=category_distribution,
        judge_dispersion=judge_dispersion,
        review_modification_count=review_modification_count,
    )
