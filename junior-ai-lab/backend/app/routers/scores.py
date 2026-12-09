"""跨科目总成绩表：把所有学生各科成绩汇总成一张矩阵。

各科数据来源：
- recognition / synthesis / decryption：统一在 submissions 表里（按 module + activity 存）
- cnn：cnn_race_records（取每人最高分）
"""

import json
from collections import defaultdict
from io import BytesIO
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.auth import get_optional_user
from app.database import get_db
from app.models import Submission, User
from app.models.cnn.models import CnnRaceRecord
from app.xlsx_simple import create_workbook

router = APIRouter(prefix="/api/scores", tags=["scores"])

SUBJECTS = [
    {
        "key": "recognition",
        "name": "AI 识别",
        "full": 112,
        "mode": "sum",
        "activities": [
            {"id": "dictation", "name": "听写", "max": 100},
            {"id": "tech_exploration", "name": "技术探究", "max": 6},
            {"id": "concept_sorting", "name": "概念分类", "max": 6},
        ],
    },
    {
        "key": "synthesis",
        "name": "语音合成",
        "full": 30,
        "mode": "sum",
        "activities": [
            {"id": "activity1", "name": "活动一", "max": 6},
            {"id": "activity2", "name": "活动二", "max": 6},
            {"id": "activity3", "name": "活动三", "max": 8},
            {"id": "activity4", "name": "活动四", "max": 10},
        ],
    },
    {
        "key": "cnn",
        "name": "CNN 模型",
        "full": 100,
        "mode": "best",
        "activities": [{"id": "race", "name": "知识竞赛", "max": 100}],
    },
    {
        "key": "decryption",
        "name": "数据加密解密",
        "full": 100,
        "mode": "sum",
        "activities": [
            {"id": "1", "name": "课前回顾", "max": 20},
            {"id": "2", "name": "替代解密", "max": 24},
            {"id": "3", "name": "换位解密", "max": 18},
            {"id": "4", "name": "商用密码", "max": 38},
        ],
    },
]

SUBJECT_MAP = {item["key"]: item for item in SUBJECTS}


def _require_teacher(user: Optional[User]) -> User:
    if user is None:
        raise HTTPException(status_code=401, detail="请先登录")
    if user.role not in {"teacher", "admin"}:
        raise HTTPException(status_code=403, detail="仅教师可查看成绩")
    return user


def _percent(score: float, full: float) -> float:
    """得分率。历史种子数据里有个别活动的分值口径偏大，这里封顶 100%，
    原始得分仍按实际数值展示，不会被改写。"""
    if not full:
        return 0.0
    return round(min(score / full, 1.0) * 100, 1)


def build_matrix(db: Session, class_name: Optional[str]) -> dict:
    query = db.query(User).filter(User.role == "student", User.is_active.is_(True))
    if class_name:
        query = query.filter(User.class_name == class_name)
    students = query.order_by(User.class_name, User.username).all()
    ids = [s.id for s in students]
    if not ids:
        return {"subjects": SUBJECTS, "students": [], "stats": {"students": 0, "average": 0, "full": 0}}

    rows = (
        db.query(Submission)
        .filter(Submission.user_id.in_(ids), Submission.module.in_([s["key"] for s in SUBJECTS if s["key"] != "cnn"]))
        .all()
    )
    by_user: dict[int, dict[str, dict[str, float]]] = defaultdict(lambda: defaultdict(dict))
    for row in rows:
        by_user[row.user_id][row.module][row.activity_id] = float(row.score or 0)

    race_best: dict[int, float] = {}
    for rec in db.query(CnnRaceRecord).filter(CnnRaceRecord.user_id.in_(ids)).all():
        race_best[rec.user_id] = max(race_best.get(rec.user_id, 0.0), float(rec.score or 0))

    result = []
    for student in students:
        subjects: dict[str, dict] = {}
        total, full_total = 0.0, 0.0
        for subject in SUBJECTS:
            key = subject["key"]
            if key == "cnn":
                activities = {"race": race_best.get(student.id, 0.0)}
                score = activities["race"]
            else:
                stored = by_user.get(student.id, {}).get(key, {})
                activities = {a["id"]: stored.get(a["id"], 0.0) for a in subject["activities"]}
                score = round(sum(activities.values()), 2)
            subjects[key] = {
                "score": score,
                "full": subject["full"],
                "pct": _percent(score, subject["full"]),
                "activities": activities,
            }
            total += score
            full_total += subject["full"]
        result.append(
            {
                "user_id": student.id,
                "name": student.display_name or student.username,
                "username": student.username,
                "className": student.class_name or "",
                "subjects": subjects,
                "total": round(total, 2),
                "full": full_total,
                "pct": _percent(total, full_total),
                "touched": total > 0,
            }
        )

    result.sort(key=lambda r: (r["className"], -r["total"], r["name"]))
    active = [r for r in result if r["touched"]]
    stats = {
        "students": len(result),
        "active": len(active),
        "average": round(sum(r["total"] for r in active) / len(active), 1) if active else 0,
        "full": full_total,
    }
    return {"subjects": SUBJECTS, "students": result, "stats": stats}


@router.get("/catalog")
def catalog():
    return {"subjects": SUBJECTS, "full": sum(s["full"] for s in SUBJECTS)}


@router.get("/matrix")
def matrix(
    className: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user),
):
    teacher = _require_teacher(current_user)
    scope = className if teacher.role == "admin" else (teacher.class_name or None)
    data = build_matrix(db, scope)
    classes = [
        row[0]
        for row in db.query(User.class_name)
        .filter(User.role == "student", User.class_name.isnot(None))
        .distinct()
        .all()
    ]
    data["classes"] = sorted({c for c in classes if c})
    data["scope"] = scope or ""
    return data


@router.get("/module/{module_key}")
def module_detail(
    module_key: str,
    className: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user),
):
    """单个模块的教师视图数据：本班学生在本科目下的各活动得分。

    识别／合成／CNN 三个模块的教师端都读这一个接口，口径与总成绩表一致。
    """
    teacher = _require_teacher(current_user)
    subject = SUBJECT_MAP.get(module_key)
    if subject is None:
        raise HTTPException(status_code=404, detail="没有这个模块")
    scope = className if teacher.role == "admin" else (teacher.class_name or None)
    data = build_matrix(db, scope)

    students = []
    for row in data["students"]:
        cell = row["subjects"][subject["key"]]
        students.append(
            {
                "user_id": row["user_id"],
                "name": row["name"],
                "username": row["username"],
                "className": row["className"],
                "score": cell["score"],
                "full": cell["full"],
                "pct": cell["pct"],
                "activities": cell["activities"],
                "touched": cell["score"] > 0,
            }
        )

    classes = [
        row[0]
        for row in db.query(User.class_name)
        .filter(User.role == "student", User.class_name.isnot(None))
        .distinct()
        .all()
    ]
    active = [s for s in students if s["touched"]]
    return {
        "subject": subject,
        "students": students,
        "classes": sorted({c for c in classes if c}),
        "scope": scope or "",
        "stats": {
            "students": len(students),
            "active": len(active),
            "average": round(sum(s["score"] for s in active) / len(active), 1) if active else 0,
        },
    }


@router.get("/export.xlsx")
def export_xlsx(
    className: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user),
):
    teacher = _require_teacher(current_user)
    scope = className if teacher.role == "admin" else (teacher.class_name or None)
    data = build_matrix(db, scope)

    header = ["班级", "姓名"]
    for subject in SUBJECTS:
        header.append(f'{subject["name"]}({subject["full"]})')
    header += ["总分", "总分满分", "得分率%"]
    for subject in SUBJECTS:
        for activity in subject["activities"]:
            header.append(f'{subject["name"]}-{activity["name"]}({activity["max"]})')

    rows = [header]
    for student in data["students"]:
        line = [student["className"], student["name"]]
        for subject in SUBJECTS:
            line.append(student["subjects"][subject["key"]]["score"])
        line += [student["total"], student["full"], student["pct"]]
        for subject in SUBJECTS:
            block = student["subjects"][subject["key"]]["activities"]
            for activity in subject["activities"]:
                line.append(block.get(activity["id"], 0))
        rows.append(line)

    payload = create_workbook(rows, sheet_name="总成绩表")
    filename = quote("总成绩表.xlsx")
    return StreamingResponse(
        BytesIO(payload),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )
