import sys
import os
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient

from app.database import Base, get_db
from app import models, services, schemas
from main import app

SQLALCHEMY_DATABASE_URL = "sqlite:///./test_ballscore.db"

engine = create_engine(
    SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False}
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture()
def db():
    Base.metadata.create_all(bind=engine)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client(db):
    def override_get_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _setup_basic_data(db):
    del1 = models.Delegation(name="代表队A")
    del2 = models.Delegation(name="代表队B")
    db.add_all([del1, del2])
    db.flush()

    chief = models.Judge(name="裁判长", delegation_id=None, is_chief=True)
    j1 = models.Judge(name="评委1", delegation_id=del1.id, is_chief=False)
    j2 = models.Judge(name="评委2", delegation_id=del2.id, is_chief=False)
    j3 = models.Judge(name="评委3", delegation_id=None, is_chief=False)
    j4 = models.Judge(name="评委4", delegation_id=None, is_chief=False)
    j5 = models.Judge(name="评委5", delegation_id=None, is_chief=False)
    db.add_all([chief, j1, j2, j3, j4, j5])
    db.flush()

    cat = models.Category(name="青年组")
    db.add(cat)
    db.flush()

    d1 = models.ScoreDimension(name="动作规范", max_score=10.0, weight=0.30, sort_order=1)
    d2 = models.ScoreDimension(name="节奏配合", max_score=10.0, weight=0.25, sort_order=2)
    d3 = models.ScoreDimension(name="艺术表现", max_score=10.0, weight=0.25, sort_order=3)
    d4 = models.ScoreDimension(name="整体编排", max_score=10.0, weight=0.20, sort_order=4)
    db.add_all([d1, d2, d3, d4])
    db.flush()

    t1 = models.Team(name="组合A", delegation_id=del1.id, category_id=cat.id, members="成员1,成员2")
    t2 = models.Team(name="组合B", delegation_id=del2.id, category_id=cat.id, members="成员3,成员4")
    db.add_all([t1, t2])
    db.commit()

    return {
        "delegations": [del1, del2],
        "judges": [chief, j1, j2, j3, j4, j5],
        "chief": chief,
        "categories": [cat],
        "dimensions": [d1, d2, d3, d4],
        "teams": [t1, t2],
    }


class TestConflictOfInterest:
    def test_judge_cannot_score_own_delegation(self, db):
        data = _setup_basic_data(db)
        j1 = data["judges"][1]
        t1 = data["teams"][0]
        d1 = data["dimensions"][0]

        with pytest.raises(services.ConflictOfInterestError):
            services.create_score_record(db, schemas.ScoreRecordCreate(
                judge_id=j1.id, team_id=t1.id, dimension_id=d1.id, score=8.0
            ))

    def test_judge_can_score_other_delegation(self, db):
        data = _setup_basic_data(db)
        j1 = data["judges"][1]
        t2 = data["teams"][1]
        d1 = data["dimensions"][0]

        result = services.create_score_record(db, schemas.ScoreRecordCreate(
            judge_id=j1.id, team_id=t2.id, dimension_id=d1.id, score=8.0
        ))
        assert result is not None
        assert result.score == 8.0

    def test_independent_judge_can_score_any(self, db):
        data = _setup_basic_data(db)
        j3 = data["judges"][3]
        t1 = data["teams"][0]
        d1 = data["dimensions"][0]

        result = services.create_score_record(db, schemas.ScoreRecordCreate(
            judge_id=j3.id, team_id=t1.id, dimension_id=d1.id, score=8.5
        ))
        assert result is not None


class TestScoreCalculation:
    def test_remove_highest_lowest(self):
        vals = [1.0, 2.0, 3.0, 4.0, 5.0]
        result = services._remove_highest_lowest(vals)
        assert result == [2.0, 3.0, 4.0]

    def test_remove_highest_lowest_few_values(self):
        vals = [1.0, 2.0]
        result = services._remove_highest_lowest(vals)
        assert sorted(result) == [1.0, 2.0]

    def test_final_score_weighted_calculation(self, db):
        data = _setup_basic_data(db)
        team = data["teams"][0]
        dims = data["dimensions"]
        eligible_judge_ids = services.get_all_judges_for_team(db, team.id)
        judges = [j for j in data["judges"] if j.id in eligible_judge_ids]

        for j in judges:
            for d in dims:
                db.add(models.ScoreRecord(
                    judge_id=j.id, team_id=team.id, dimension_id=d.id, score=8.0
                ))
        db.commit()

        services.flag_outlier_scores(db, team.id)
        final = services.calculate_team_final_score(db, team.id)

        assert final is not None
        assert final.is_valid is True
        expected = 8.0 * 0.30 + 8.0 * 0.25 + 8.0 * 0.25 + 8.0 * 0.20
        assert abs(final.total_score - expected) < 0.01


class TestOutlierDetection:
    def test_detect_outliers(self):
        scores = [8.0, 8.2, 8.1, 7.9, 3.0]
        outliers = services.detect_outliers(scores, max_score=10.0)
        assert len(outliers) > 0
        assert 4 in outliers

    def test_flag_outlier_scores(self, db):
        data = _setup_basic_data(db)
        team = data["teams"][0]
        d1 = data["dimensions"][0]
        eligible_judge_ids = services.get_all_judges_for_team(db, team.id)
        judges = [j for j in data["judges"] if j.id in eligible_judge_ids]

        for idx, j in enumerate(judges):
            score = 8.0 if idx < len(judges) - 1 else 2.0
            db.add(models.ScoreRecord(
                judge_id=j.id, team_id=team.id, dimension_id=d1.id, score=score
            ))
        db.commit()

        services.flag_outlier_scores(db, team.id)

        records = db.query(models.ScoreRecord).filter(models.ScoreRecord.team_id == team.id).all()
        flagged = [r for r in records if r.is_flagged]
        assert len(flagged) >= 1


class TestReviewAndPublish:
    def test_only_chief_can_confirm(self, db):
        data = _setup_basic_data(db)
        team = data["teams"][0]
        dims = data["dimensions"]
        judges = [data["judges"][2], data["judges"][3], data["judges"][4], data["judges"][5]]

        for j in judges:
            for d in dims:
                db.add(models.ScoreRecord(
                    judge_id=j.id, team_id=team.id, dimension_id=d.id, score=8.0
                ))
        db.commit()
        services.flag_outlier_scores(db, team.id)
        services.calculate_team_final_score(db, team.id)

        with pytest.raises(services.NotChiefJudgeError):
            services.confirm_final_score(db, team.id, data["judges"][1].id)

    def test_publish_locks_score(self, db):
        data = _setup_basic_data(db)
        team = data["teams"][0]
        dims = data["dimensions"]
        chief = data["chief"]
        eligible_judge_ids = services.get_all_judges_for_team(db, team.id)
        judges = [j for j in data["judges"] if j.id in eligible_judge_ids]

        for j in judges:
            for d in dims:
                db.add(models.ScoreRecord(
                    judge_id=j.id, team_id=team.id, dimension_id=d.id, score=8.0
                ))
        db.commit()
        services.flag_outlier_scores(db, team.id)
        services.calculate_team_final_score(db, team.id)

        services.confirm_final_score(db, team.id, chief.id)
        services.publish_final_score(db, team.id, chief.id)

        assert services.check_score_locked(db, team.id) is True

        with pytest.raises(services.ScoreLockedError):
            services.create_score_record(db, schemas.ScoreRecordCreate(
                judge_id=judges[0].id, team_id=team.id, dimension_id=dims[0].id, score=9.0
            ))


class TestRanking:
    def test_ranking_by_total_then_artistic(self, db):
        data = _setup_basic_data(db)
        cat = data["categories"][0]
        t1, t2 = data["teams"]
        dims = data["dimensions"]
        chief = data["chief"]

        for team, base_artistic in [(t1, 9.0), (t2, 8.0)]:
            eligible_judge_ids = services.get_all_judges_for_team(db, team.id)
            judges = [j for j in data["judges"] if j.id in eligible_judge_ids]
            for j in judges:
                for d in dims:
                    s = 8.0
                    if d.name == "艺术表现":
                        s = base_artistic
                    db.add(models.ScoreRecord(
                        judge_id=j.id, team_id=team.id, dimension_id=d.id, score=s
                    ))
        db.commit()

        for t in [t1, t2]:
            services.flag_outlier_scores(db, t.id)
            services.calculate_team_final_score(db, t.id)
            services.confirm_final_score(db, t.id, chief.id)
            services.publish_final_score(db, t.id, chief.id)

        rankings = services.get_category_ranking(db, cat.id)
        assert len(rankings) == 2
        assert rankings[0].rank == 1
        assert rankings[0].team_name == t1.name
        assert rankings[0].artistic_score > rankings[1].artistic_score


class TestAPI:
    def test_create_delegation(self, client):
        response = client.post("/api/v1/delegations/", json={"name": "测试代表队"})
        assert response.status_code == 200
        assert response.json()["name"] == "测试代表队"

    def test_list_delegations(self, client):
        client.post("/api/v1/delegations/", json={"name": "代表队1"})
        client.post("/api/v1/delegations/", json={"name": "代表队2"})
        response = client.get("/api/v1/delegations/")
        assert response.status_code == 200
        assert len(response.json()) == 2

    def test_conflict_of_interest_api(self, client, db):
        data = _setup_basic_data(db)
        j1 = data["judges"][1]
        t1 = data["teams"][0]
        d1 = data["dimensions"][0]

        response = client.post("/api/v1/scores/", json={
            "judge_id": j1.id,
            "team_id": t1.id,
            "dimension_id": d1.id,
            "score": 8.0,
        })
        assert response.status_code == 403

    def test_statistics_api(self, client, db):
        data = _setup_basic_data(db)
        team = data["teams"][0]
        dims = data["dimensions"]
        judges = [data["judges"][2], data["judges"][3], data["judges"][4], data["judges"][5]]
        chief = data["chief"]

        for j in judges:
            for d in dims:
                client.post("/api/v1/scores/", json={
                    "judge_id": j.id,
                    "team_id": team.id,
                    "dimension_id": d.id,
                    "score": 8.0,
                })

        client.post(f"/api/v1/teams/{team.id}/confirm?chief_judge_id={chief.id}")
        client.post(f"/api/v1/teams/{team.id}/publish?chief_judge_id={chief.id}")

        response = client.get("/api/v1/rankings/statistics")
        assert response.status_code == 200
        stats = response.json()
        assert "category_distribution" in stats
        assert "judge_dispersion" in stats
        assert "review_modification_count" in stats
