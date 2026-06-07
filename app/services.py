import json
import statistics
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple
from sqlalchemy.orm import Session

from app import models, schemas
from app.config import settings


class ConflictOfInterestError(Exception):
    pass


class ScoreLockedError(Exception):
    pass


class InvalidScoreError(Exception):
    pass


class NotChiefJudgeError(Exception):
    pass


class AppealWindowClosedError(Exception):
    pass


class AppealNotFoundError(Exception):
    pass


class InvalidAppealError(Exception):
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


def detect_outliers(scores: List[float], max_score: float) -> List[int]:
    if len(scores) < 3 or max_score <= 0:
        return []
    normalized = [s / max_score for s in scores]
    mean = statistics.mean(normalized)
    if len(normalized) >= 3:
        std = statistics.stdev(normalized)
    else:
        std = 0
    if std == 0:
        return []
    outliers = []
    for i, s in enumerate(normalized):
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
        outlier_indices = detect_outliers(scores, dim.max_score)
        for idx, r in enumerate(records):
            if r.reviewed:
                continue
            if idx in outlier_indices:
                r.is_flagged = True
            else:
                r.is_flagged = False
    db.commit()


def _remove_highest_lowest(values: List[float]) -> List[float]:
    if len(values) <= 3:
        return values
    sorted_vals = sorted(values)
    return sorted_vals[1:-1]


def calculate_team_final_score(db: Session, team_id: int, force: bool = False) -> Optional[models.FinalScore]:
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
        if existing.is_locked and not force:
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

    now = datetime.now()
    final.is_published = True
    final.is_locked = True
    final.published_at = now
    final.appeal_window_end = now + timedelta(hours=settings.APPEAL_WINDOW_HOURS)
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
    force: bool = False,
) -> models.ScoreRecord:
    reviewer = db.query(models.Judge).filter(models.Judge.id == reviewer_id).first()
    if not reviewer or not reviewer.is_chief:
        raise NotChiefJudgeError("只有裁判长可以执行复核")

    record = db.query(models.ScoreRecord).filter(
        models.ScoreRecord.id == score_record_id
    ).first()
    if not record:
        raise InvalidScoreError("打分记录不存在")

    if not force and check_score_locked(db, record.team_id):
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
    calculate_team_final_score(db, record.team_id, force=force)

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
                "min": round(min(scores), 4),
                "max": round(max(scores), 4),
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

    appeal_total_count = db.query(models.Appeal).count()
    appeal_pending_count = db.query(models.Appeal).filter(
        models.Appeal.status.in_([models.AppealStatus.PENDING, models.AppealStatus.UNDER_REVIEW])
    ).count()
    appeal_modified_count = db.query(models.Appeal).filter(
        models.Appeal.status == models.AppealStatus.MODIFIED
    ).count()
    appeal_rejected_count = db.query(models.Appeal).filter(
        models.Appeal.status == models.AppealStatus.REJECTED
    ).count()
    appeal_upheld_count = db.query(models.Appeal).filter(
        models.Appeal.status == models.AppealStatus.UPHELD
    ).count()

    resolved_count = appeal_modified_count + appeal_rejected_count + appeal_upheld_count
    appeal_overturn_rate = round(appeal_modified_count / resolved_count, 4) if resolved_count > 0 else 0.0

    modified_appeals = db.query(models.Appeal).filter(
        models.Appeal.status == models.AppealStatus.MODIFIED,
        models.Appeal.rank_change.isnot(None)
    ).all()
    rank_changes = [abs(a.rank_change) for a in modified_appeals if a.rank_change is not None]
    max_rank_change = max(rank_changes) if rank_changes else None
    avg_rank_change = round(statistics.mean(rank_changes), 4) if rank_changes else None

    return schemas.StatisticsResponse(
        category_distribution=category_distribution,
        judge_dispersion=judge_dispersion,
        review_modification_count=review_modification_count,
        appeal_total_count=appeal_total_count,
        appeal_pending_count=appeal_pending_count,
        appeal_modified_count=appeal_modified_count,
        appeal_rejected_count=appeal_rejected_count,
        appeal_upheld_count=appeal_upheld_count,
        appeal_overturn_rate=appeal_overturn_rate,
        max_rank_change=max_rank_change,
        avg_rank_change=avg_rank_change,
    )


def is_appeal_window_open(db: Session, team_id: int) -> bool:
    final = db.query(models.FinalScore).filter(
        models.FinalScore.team_id == team_id
    ).first()
    if not final or not final.is_published or not final.appeal_window_end:
        return False
    return datetime.now() < final.appeal_window_end


def create_appeal(
    db: Session, appeal_in: schemas.AppealCreate
) -> models.Appeal:
    final = db.query(models.FinalScore).filter(
        models.FinalScore.id == appeal_in.final_score_id,
        models.FinalScore.team_id == appeal_in.team_id,
    ).first()
    if not final:
        raise AppealNotFoundError("最终成绩不存在")
    if not final.is_published:
        raise InvalidAppealError("成绩尚未发布，无法申诉")

    if not is_appeal_window_open(db, appeal_in.team_id):
        raise AppealWindowClosedError("申诉窗口期已关闭")

    delegation = db.query(models.Delegation).filter(
        models.Delegation.id == appeal_in.appealing_delegation_id
    ).first()
    if not delegation:
        raise InvalidAppealError("代表队不存在")

    dimension = db.query(models.ScoreDimension).filter(
        models.ScoreDimension.id == appeal_in.dimension_id
    ).first()
    if not dimension:
        raise InvalidAppealError("评分维度不存在")

    if not appeal_in.reason or len(appeal_in.reason.strip()) < 10:
        raise InvalidAppealError("申诉理由至少需要10个字符")

    appeal = models.Appeal(**appeal_in.model_dump())
    db.add(appeal)
    db.commit()
    db.refresh(appeal)

    if not final.is_under_review:
        final.is_under_review = True
        db.commit()

    _create_notification(
        db,
        recipient_type="judge",
        recipient_id=0,
        type="appeal_submitted",
        title="新申诉待处理",
        content=f"代表队【{delegation.name}】对组合【{final.team.name}】的【{dimension.name}】维度成绩提出申诉，请及时处理。",
        related_appeal_id=appeal.id,
        broadcast_to_chiefs=True,
    )

    return appeal


def list_appeals(
    db: Session,
    status: Optional[str] = None,
    team_id: Optional[int] = None,
    delegation_id: Optional[int] = None,
) -> List[models.Appeal]:
    query = db.query(models.Appeal)
    if status:
        query = query.filter(models.Appeal.status == status)
    if team_id:
        query = query.filter(models.Appeal.team_id == team_id)
    if delegation_id:
        query = query.filter(models.Appeal.appealing_delegation_id == delegation_id)
    return query.order_by(models.Appeal.submitted_at.desc()).all()


def get_appeal_detail(db: Session, appeal_id: int) -> Optional[models.Appeal]:
    return db.query(models.Appeal).filter(models.Appeal.id == appeal_id).first()


def start_appeal_review(
    db: Session, appeal_id: int, chief_judge_id: int
) -> models.Appeal:
    chief = db.query(models.Judge).filter(models.Judge.id == chief_judge_id).first()
    if not chief or not chief.is_chief:
        raise NotChiefJudgeError("只有裁判长可以启动复议")

    appeal = db.query(models.Appeal).filter(models.Appeal.id == appeal_id).first()
    if not appeal:
        raise AppealNotFoundError("申诉不存在")
    if appeal.status != models.AppealStatus.PENDING:
        raise InvalidAppealError(f"当前申诉状态为 {appeal.status}，无法启动复议")

    appeal.status = models.AppealStatus.UNDER_REVIEW
    appeal.reviewed_at = datetime.now()
    db.commit()
    db.refresh(appeal)
    return appeal


def resolve_appeal(
    db: Session,
    appeal_id: int,
    chief_judge_id: int,
    resolution: str,
    score_adjustments: Optional[List[Dict[str, float]]] = None,
) -> models.Appeal:
    chief = db.query(models.Judge).filter(models.Judge.id == chief_judge_id).first()
    if not chief or not chief.is_chief:
        raise NotChiefJudgeError("只有裁判长可以处理申诉")

    appeal = db.query(models.Appeal).filter(models.Appeal.id == appeal_id).first()
    if not appeal:
        raise AppealNotFoundError("申诉不存在")
    if appeal.status not in [models.AppealStatus.PENDING, models.AppealStatus.UNDER_REVIEW]:
        raise InvalidAppealError(f"当前申诉状态为 {appeal.status}，无法处理")

    if not resolution or len(resolution.strip()) < 5:
        raise InvalidAppealError("复议结论说明至少需要5个字符")

    score_adjustments = score_adjustments or []
    has_modifications = len(score_adjustments) > 0

    final_score = appeal.final_score
    team = appeal.team
    category_id = team.category_id

    old_rank = final_score.rank
    old_rankings = _get_category_rankings_map(db, category_id)

    for adj in score_adjustments:
        score_record_id = int(adj.get("score_record_id", 0))
        new_score = float(adj.get("new_score", 0))
        record = db.query(models.ScoreRecord).filter(
            models.ScoreRecord.id == score_record_id,
            models.ScoreRecord.team_id == appeal.team_id,
            models.ScoreRecord.dimension_id == appeal.dimension_id,
        ).first()
        if record:
            original_score = record.score
            is_modified = new_score != original_score

            if record.original_score is None:
                record.original_score = original_score
            record.score = new_score
            record.reviewed = True
            record.is_flagged = False

            appeal_review = models.AppealReview(
                appeal_id=appeal.id,
                score_record_id=score_record_id,
                reviewer_id=chief_judge_id,
                original_score=original_score,
                new_score=new_score if is_modified else None,
                is_modified=is_modified,
                review_note=resolution,
            )
            db.add(appeal_review)

    if has_modifications:
        flag_outlier_scores(db, appeal.team_id)
        calculate_team_final_score(db, appeal.team_id, force=True)

        final_score.previous_rank = old_rank
        _update_category_rankings(db, category_id)

        db.refresh(final_score)
        new_rank = final_score.rank
        rank_change = (old_rank - new_rank) if old_rank and new_rank else None
        appeal.rank_change = rank_change

        new_rankings = _get_category_rankings_map(db, category_id)
        changed_team_ids = _get_rank_changed_teams(old_rankings, new_rankings)
        appeal.rank_changed_teams = json.dumps(changed_team_ids, ensure_ascii=False)

        appeal.status = models.AppealStatus.MODIFIED

        _notify_rank_changes(db, appeal, old_rankings, new_rankings, changed_team_ids)
    else:
        appeal.status = models.AppealStatus.UPHELD

    appeal.resolution = resolution
    appeal.resolved_at = datetime.now()
    db.commit()
    db.refresh(appeal)

    final_score.is_under_review = db.query(models.Appeal).filter(
        models.Appeal.final_score_id == final_score.id,
        models.Appeal.status.in_([models.AppealStatus.PENDING, models.AppealStatus.UNDER_REVIEW])
    ).count() > 0
    db.commit()

    _create_notification(
        db,
        recipient_type="delegation",
        recipient_id=appeal.appealing_delegation_id,
        type="appeal_resolved",
        title="申诉处理结果通知",
        content=f"您针对组合【{team.name}】【{appeal.dimension.name}】维度的申诉已处理。结论：{resolution}",
        related_appeal_id=appeal.id,
    )

    return appeal


def reject_appeal(
    db: Session, appeal_id: int, chief_judge_id: int, reason: str
) -> models.Appeal:
    chief = db.query(models.Judge).filter(models.Judge.id == chief_judge_id).first()
    if not chief or not chief.is_chief:
        raise NotChiefJudgeError("只有裁判长可以驳回申诉")

    appeal = db.query(models.Appeal).filter(models.Appeal.id == appeal_id).first()
    if not appeal:
        raise AppealNotFoundError("申诉不存在")
    if appeal.status not in [models.AppealStatus.PENDING, models.AppealStatus.UNDER_REVIEW]:
        raise InvalidAppealError(f"当前申诉状态为 {appeal.status}，无法驳回")

    appeal.status = models.AppealStatus.REJECTED
    appeal.resolution = reason
    appeal.resolved_at = datetime.now()
    db.commit()
    db.refresh(appeal)

    final_score = appeal.final_score
    final_score.is_under_review = db.query(models.Appeal).filter(
        models.Appeal.final_score_id == final_score.id,
        models.Appeal.status.in_([models.AppealStatus.PENDING, models.AppealStatus.UNDER_REVIEW])
    ).count() > 0
    db.commit()

    _create_notification(
        db,
        recipient_type="delegation",
        recipient_id=appeal.appealing_delegation_id,
        type="appeal_resolved",
        title="申诉处理结果通知",
        content=f"您针对组合【{appeal.team.name}】【{appeal.dimension.name}】维度的申诉已被驳回。理由：{reason}",
        related_appeal_id=appeal.id,
    )

    return appeal


def close_expired_appeals(db: Session) -> int:
    now = datetime.now()
    expired_finals = db.query(models.FinalScore).filter(
        models.FinalScore.is_published == True,
        models.FinalScore.appeal_window_end.isnot(None),
        models.FinalScore.appeal_window_end < now,
    ).all()

    closed_count = 0
    for final in expired_finals:
        pending_appeals = db.query(models.Appeal).filter(
            models.Appeal.final_score_id == final.id,
            models.Appeal.status == models.AppealStatus.PENDING,
        ).all()
        for appeal in pending_appeals:
            appeal.status = models.AppealStatus.EXPIRED
            appeal.resolved_at = now
            appeal.resolution = "申诉窗口期已过，自动关闭"
            closed_count += 1

        final.is_under_review = db.query(models.Appeal).filter(
            models.Appeal.final_score_id == final.id,
            models.Appeal.status.in_([models.AppealStatus.PENDING, models.AppealStatus.UNDER_REVIEW])
        ).count() > 0

    db.commit()
    return closed_count


def _get_category_rankings_map(db: Session, category_id: int) -> Dict[int, int]:
    teams = db.query(models.Team).filter(models.Team.category_id == category_id).all()
    rankings = {}
    for team in teams:
        fs = db.query(models.FinalScore).filter(
            models.FinalScore.team_id == team.id,
            models.FinalScore.is_published == True,
        ).first()
        if fs and fs.rank:
            rankings[team.id] = fs.rank
    return rankings


def _get_rank_changed_teams(
    old_rankings: Dict[int, int], new_rankings: Dict[int, int]
) -> List[int]:
    changed = []
    all_team_ids = set(old_rankings.keys()) | set(new_rankings.keys())
    for tid in all_team_ids:
        old_r = old_rankings.get(tid)
        new_r = new_rankings.get(tid)
        if old_r != new_r:
            changed.append(tid)
    return changed


def _notify_rank_changes(
    db: Session,
    appeal: models.Appeal,
    old_rankings: Dict[int, int],
    new_rankings: Dict[int, int],
    changed_team_ids: List[int],
) -> None:
    for team_id in changed_team_ids:
        team = db.query(models.Team).filter(models.Team.id == team_id).first()
        if not team:
            continue
        old_r = old_rankings.get(team_id)
        new_r = new_rankings.get(team_id)
        change_desc = ""
        if old_r and new_r:
            if old_r > new_r:
                change_desc = f"名次从第{old_r}名上升至第{new_r}名"
            else:
                change_desc = f"名次从第{old_r}名下降至第{new_r}名"
        elif new_r:
            change_desc = f"获得第{new_r}名"

        _create_notification(
            db,
            recipient_type="delegation",
            recipient_id=team.delegation_id,
            type="rank_changed",
            title="成绩排名变动通知",
            content=f"因申诉复议结果，组合【{team.name}】的{change_desc}。",
            related_appeal_id=appeal.id,
        )


def _create_notification(
    db: Session,
    recipient_type: str,
    recipient_id: int,
    type: str,
    title: str,
    content: str,
    related_appeal_id: Optional[int] = None,
    broadcast_to_chiefs: bool = False,
) -> None:
    if broadcast_to_chiefs:
        chiefs = db.query(models.Judge).filter(models.Judge.is_chief == True).all()
        for chief in chiefs:
            notif = models.Notification(
                recipient_type="judge",
                recipient_id=chief.id,
                type=type,
                title=title,
                content=content,
                related_appeal_id=related_appeal_id,
            )
            db.add(notif)
    else:
        notif = models.Notification(
            recipient_type=recipient_type,
            recipient_id=recipient_id,
            type=type,
            title=title,
            content=content,
            related_appeal_id=related_appeal_id,
        )
        db.add(notif)
    db.commit()


def list_notifications(
    db: Session,
    recipient_type: Optional[str] = None,
    recipient_id: Optional[int] = None,
    is_read: Optional[bool] = None,
) -> List[models.Notification]:
    query = db.query(models.Notification)
    if recipient_type:
        query = query.filter(models.Notification.recipient_type == recipient_type)
    if recipient_id is not None:
        query = query.filter(models.Notification.recipient_id == recipient_id)
    if is_read is not None:
        query = query.filter(models.Notification.is_read == is_read)
    return query.order_by(models.Notification.created_at.desc()).all()


def mark_notification_read(db: Session, notification_id: int) -> Optional[models.Notification]:
    notif = db.query(models.Notification).filter(models.Notification.id == notification_id).first()
    if notif:
        notif.is_read = True
        db.commit()
        db.refresh(notif)
    return notif
