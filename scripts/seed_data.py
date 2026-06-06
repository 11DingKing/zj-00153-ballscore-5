import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy.orm import Session
from app.database import SessionLocal, engine, Base
from app import models, services, schemas


def seed_data():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()

    try:
        print("==> 初始化评分维度...")
        dimensions = [
            {"name": "动作规范", "max_score": 10.0, "weight": 0.30, "sort_order": 1},
            {"name": "节奏配合", "max_score": 10.0, "weight": 0.25, "sort_order": 2},
            {"name": "艺术表现", "max_score": 10.0, "weight": 0.25, "sort_order": 3},
            {"name": "整体编排", "max_score": 10.0, "weight": 0.20, "sort_order": 4},
        ]
        dim_objs = {}
        for d in dimensions:
            dim = models.ScoreDimension(**d)
            db.add(dim)
            db.flush()
            dim_objs[d["name"]] = dim
        db.commit()
        print(f"    已创建 {len(dim_objs)} 个评分维度")

        print("==> 初始化代表队...")
        delegations = [
            "朝阳代表队",
            "海淀代表队",
            "西城代表队",
            "东城代表队",
            "丰台代表队",
        ]
        del_objs = {}
        for name in delegations:
            d = models.Delegation(name=name)
            db.add(d)
            db.flush()
            del_objs[name] = d
        db.commit()
        print(f"    已创建 {len(del_objs)} 个代表队")

        print("==> 初始化比赛类别...")
        categories = [
            {"name": "青年组", "description": "18-35岁"},
            {"name": "中年组", "description": "36-55岁"},
            {"name": "老年组", "description": "56岁以上"},
        ]
        cat_objs = {}
        for c in categories:
            cat = models.Category(**c)
            db.add(cat)
            db.flush()
            cat_objs[c["name"]] = cat
        db.commit()
        print(f"    已创建 {len(cat_objs)} 个比赛类别")

        print("==> 初始化评委...")
        judges_config = [
            {"name": "李仲裁", "delegation": None, "is_chief": True},
            {"name": "王评委", "delegation": "朝阳代表队", "is_chief": False},
            {"name": "张评委", "delegation": "海淀代表队", "is_chief": False},
            {"name": "刘评委", "delegation": "西城代表队", "is_chief": False},
            {"name": "陈评委", "delegation": None, "is_chief": False},
            {"name": "赵评委", "delegation": None, "is_chief": False},
            {"name": "孙评委", "delegation": "东城代表队", "is_chief": False},
        ]
        judge_objs = {}
        for jc in judges_config:
            del_id = del_objs[jc["delegation"]].id if jc["delegation"] else None
            j = models.Judge(
                name=jc["name"],
                delegation_id=del_id,
                is_chief=jc["is_chief"],
            )
            db.add(j)
            db.flush()
            judge_objs[jc["name"]] = j
        db.commit()
        print(f"    已创建 {len(judge_objs)} 位评委")

        print("==> 初始化参赛组合...")
        teams_config = [
            {"name": "朝阳飞燕队", "delegation": "朝阳代表队", "category": "青年组", "members": "小红、小丽、小美"},
            {"name": "海淀青松队", "delegation": "海淀代表队", "category": "青年组", "members": "小明、小强、小华"},
            {"name": "西城金菊队", "delegation": "西城代表队", "category": "中年组", "members": "王阿姨、李阿姨、张阿姨"},
            {"name": "东城红梅队", "delegation": "东城代表队", "category": "中年组", "members": "赵阿姨、钱阿姨、孙阿姨"},
            {"name": "丰台仙鹤队", "delegation": "丰台代表队", "category": "老年组", "members": "刘大爷、陈大爷、周大爷"},
            {"name": "朝阳雄鹰队", "delegation": "朝阳代表队", "category": "老年组", "members": "吴大爷、郑大爷、冯大爷"},
        ]
        team_objs = {}
        for tc in teams_config:
            t = models.Team(
                name=tc["name"],
                delegation_id=del_objs[tc["delegation"]].id,
                category_id=cat_objs[tc["category"]].id,
                members=tc["members"],
            )
            db.add(t)
            db.flush()
            team_objs[tc["name"]] = t
        db.commit()
        print(f"    已创建 {len(team_objs)} 个参赛组合")

        print("==> 初始化打分记录...")
        import random
        random.seed(42)

        score_data = {}
        for team_name, team_obj in team_objs.items():
            eligible_judges = [
                j for j in judge_objs.values()
                if not j.delegation_id or j.delegation_id != team_obj.delegation_id
            ]
            score_data[team_name] = {}

            for judge in eligible_judges:
                score_data[team_name][judge.name] = {}
                for dim_name, dim_obj in dim_objs.items():
                    base = 7.5 + random.random() * 2.0
                    if random.random() < 0.08:
                        base = 4.0 + random.random() * 2.0
                    score = round(base, 2)
                    score = min(score, dim_obj.max_score)
                    score = max(score, 0.0)
                    score_data[team_name][judge.name][dim_name] = score

        total_scores = 0
        for team_name, judges_scores in score_data.items():
            team_obj = team_objs[team_name]
            for judge_name, dim_scores in judges_scores.items():
                judge_obj = judge_objs[judge_name]
                scores_dict = {}
                for dim_name, s in dim_scores.items():
                    dim_obj = dim_objs[dim_name]
                    scores_dict[dim_obj.id] = s
                    sr = models.ScoreRecord(
                        judge_id=judge_obj.id,
                        team_id=team_obj.id,
                        dimension_id=dim_obj.id,
                        score=s,
                    )
                    db.add(sr)
                    total_scores += 1
        db.commit()
        print(f"    已创建 {total_scores} 条打分记录")

        print("==> 执行离群检测与成绩核算...")
        for team_name, team_obj in team_objs.items():
            services.flag_outlier_scores(db, team_obj.id)
            services.calculate_team_final_score(db, team_obj.id)
        print("    完成")

        print("==> 裁判长确认与发布部分成绩...")
        chief_judge = [j for j in judge_objs.values() if j.is_chief][0]

        published_count = 0
        for team_name, team_obj in team_objs.items():
            fs = db.query(models.FinalScore).filter(
                models.FinalScore.team_id == team_obj.id
            ).first()
            if fs and fs.is_valid:
                try:
                    services.confirm_final_score(db, team_obj.id, chief_judge.id)
                    services.publish_final_score(db, team_obj.id, chief_judge.id)
                    published_count += 1
                except Exception as e:
                    print(f"    跳过 {team_name}: {e}")
        print(f"    已发布 {published_count} 个组合的成绩")

        print("\n===== 数据初始化完成 =====")
        print(f"代表队: {len(del_objs)}")
        print(f"比赛类别: {len(cat_objs)}")
        print(f"评分维度: {len(dim_objs)}")
        print(f"评委: {len(judge_objs)}")
        print(f"参赛组合: {len(team_objs)}")
        print(f"打分记录: {total_scores}")

    except Exception as e:
        db.rollback()
        print(f"初始化失败: {e}")
        raise
    finally:
        db.close()


if __name__ == "__main__":
    seed_data()
