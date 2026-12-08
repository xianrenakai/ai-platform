"""数据解密任务单 · 平台双端版后端。

把 26.12.04数据解密任务单/server.js 的题目固化、判分、计分、排名逻辑
移植到 FastAPI，存储改用平台自己的 submissions 表（module="decryption"），
这样四关成绩会自然出现在教师端「总成绩表」里。

两种身份：
- 已登录学生：sid = "u<user_id>"，题目与成绩落库。
- 游客沙盒：sid = "sbx_<随机串>"，题目与成绩只放内存（2 小时过期），不入库。
"""

import json
import os
import random
import secrets
import time
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth import get_current_user, get_optional_user
from app.database import get_db
from app.models import AppSetting, DecryptionProfile, Submission, User

router = APIRouter(prefix="/api/decryption", tags=["decryption"])

MODULE = "decryption"
LEVEL_MAX = {1: 20, 2: 24, 3: 18, 4: 38}
TOTAL_MAX = 100
MAX_ATTEMPTS = 2  # 第 2~4 关每人最多 2 次，第 1 关不限
LEVEL_NAMES = {1: "课前回顾", 2: "替代解密", 3: "换位解密", 4: "商用密码"}
LEVEL2_PASSWORD = os.getenv("LEVEL2_PASSWORD", "1379")

L2_POOL = ["PASSWORD", "WENHUA", "STUDENT", "TEACHER"]
L2_PER = 8
L3_FIXED = [
    {"plain": "FOLLOW", "cols": 3},
    {"plain": "SECRET", "cols": 4},
    {"plain": "BACKUP", "cols": 5},
]
L3_PER = 6

OPEN_LEVELS_KEY = "decryption_open_levels"
SANDBOX_TTL = 2 * 60 * 60  # 秒
SANDBOX_MAX = 500


# --------------------------------------------------------------------------
# 加密算法（与 server.js 完全一致）
# --------------------------------------------------------------------------
def norm_text(value: Any) -> str:
    return "".join(ch for ch in str(value or "").upper() if "A" <= ch <= "Z")


def caesar_encrypt(text: str, key: int) -> str:
    return "".join(chr((ord(ch) - 65 + key) % 26 + 65) for ch in norm_text(text))


def transpose_encrypt(plain: str, cols: int) -> str:
    chars = norm_text(plain)
    rows = (len(chars) + cols - 1) // cols
    grid = [["" for _ in range(cols)] for _ in range(rows)]
    index = 0
    for r in range(rows):
        for c in range(cols):
            if index < len(chars):
                grid[r][c] = chars[index]
                index += 1
    out = ""
    for c in range(cols):
        for r in range(rows):
            if grid[r][c]:
                out += grid[r][c]
    return out


# --------------------------------------------------------------------------
# 题目固化 / 判分
# --------------------------------------------------------------------------
def build_quiz() -> dict:
    pool = list(range(len(L2_POOL)))
    random.shuffle(pool)
    l2 = []
    for pi in pool[:3]:
        plain = L2_POOL[pi]
        key = random.randint(1, 12)
        l2.append({"plain": plain, "key": key, "cipher": caesar_encrypt(plain, key)})
    l3 = [
        {"plain": q["plain"], "cols": q["cols"], "cipher": transpose_encrypt(q["plain"], q["cols"])}
        for q in L3_FIXED
    ]
    return {"l2": l2, "l3": l3}


def ensure_quiz(raw: Optional[str]) -> dict:
    try:
        quiz = json.loads(raw or "{}")
    except (TypeError, ValueError):
        quiz = {}
    l2 = quiz.get("l2") if isinstance(quiz, dict) else None
    l3 = quiz.get("l3") if isinstance(quiz, dict) else None
    l3_ok = (
        isinstance(l3, list)
        and len(l3) == 3
        and all(q.get("plain") == L3_FIXED[i]["plain"] and q.get("cols") == L3_FIXED[i]["cols"]
                for i, q in enumerate(l3))
    )
    l2_ok = isinstance(l2, list) and len(l2) == 3
    if l2_ok and l3_ok:
        return {"l2": l2, "l3": l3}
    return build_quiz()


def public_quiz(quiz: dict) -> dict:
    return {
        "l2": [{"cipher": q["cipher"], "key": q["key"]} for q in quiz["l2"]],
        "l3": [{"cipher": q["cipher"], "cols": q["cols"]} for q in quiz["l3"]],
    }


def judge_level(quiz: dict, level: int, answers: Any) -> dict:
    bank = quiz["l2"] if level == 2 else quiz["l3"]
    per_question, ans_map = {}, {}
    questions = [
        {"cipher": q["cipher"], "key": q.get("key")} if level == 2
        else {"cipher": q["cipher"], "cols": q.get("cols")}
        for q in bank
    ]
    total = 0.0
    answers = answers or {}
    for i, item in enumerate(bank):
        key = str(i + 1)
        raw = answers.get(key, answers.get(i + 1, "")) if isinstance(answers, dict) else ""
        raw = str(raw or "")
        ok = bool(norm_text(raw)) and norm_text(raw) == norm_text(item["plain"])
        score = (L2_PER if level == 2 else L3_PER) if ok else 0
        per_question[key] = score
        ans_map[key] = raw.strip()
        total += score
    return {"perQuestion": per_question, "answers": ans_map, "total": total, "questions": questions}


# --------------------------------------------------------------------------
# 计分
# --------------------------------------------------------------------------
def level_best(levels: dict, level: int, override: Optional[float] = None) -> float:
    if level == 4 and isinstance(override, (int, float)):
        return float(override)
    rec = levels.get(str(level)) or levels.get(level)
    return float(rec.get("best") or 0) if rec else 0.0


def total_score(levels: dict, override: Optional[float] = None) -> float:
    return round(sum(level_best(levels, i, override) for i in range(1, 5)), 2)


def progress_of(levels: dict) -> int:
    for i in (4, 3, 2, 1):
        if levels.get(str(i)):
            return i + 1
    return 1


PROGRESS_TEXT = {1: "未开始", 2: "待作答第 2 关", 3: "待作答第 3 关", 4: "待作答第 4 关", 5: "四关完成"}


def class_code(class_name: Optional[str]) -> str:
    """'七年级1班' -> '701'；取不到数字就回退为空串。"""
    if not class_name:
        return ""
    digits = [ch for ch in str(class_name) if ch.isdigit()]
    if not digits:
        return ""
    grade = digits[0]
    rest = "".join(digits[1:]) or "1"
    return f"{grade}{int(rest):02d}"


def display_name(user: User) -> str:
    return user.display_name or user.username


def seat_of(user: User) -> str:
    return user.username if str(user.username).isdigit() else ""


# --------------------------------------------------------------------------
# 关卡开放设置
# --------------------------------------------------------------------------
def open_levels(db: Session) -> dict:
    row = db.get(AppSetting, OPEN_LEVELS_KEY)
    raw = (row.value if row else "") or "1,2,3,4"
    opened = set()
    for piece in raw.split(","):
        piece = piece.strip()
        if piece.isdigit():
            opened.add(int(piece))
    opened.add(1)  # 第 1 关永远开放
    return {i: i in opened for i in range(1, 5)}


def set_open_levels(db: Session, levels: list[int]) -> dict:
    levels = sorted({int(i) for i in levels if 1 <= int(i) <= 4} | {1})
    row = db.get(AppSetting, OPEN_LEVELS_KEY)
    if row is None:
        db.add(AppSetting(key=OPEN_LEVELS_KEY, value=",".join(map(str, levels))))
    else:
        row.value = ",".join(map(str, levels))
    db.commit()
    return open_levels(db)


# --------------------------------------------------------------------------
# 存储层：真实学生（数据库） / 游客（内存）
# --------------------------------------------------------------------------
_SANDBOX: dict[str, dict] = {}


def _sandbox_gc() -> None:
    now = time.time()
    expired = [k for k, v in _SANDBOX.items() if now - v["seen"] > SANDBOX_TTL]
    for k in expired:
        _SANDBOX.pop(k, None)
    if len(_SANDBOX) > SANDBOX_MAX:
        for k, _ in sorted(_SANDBOX.items(), key=lambda kv: kv[1]["seen"])[: len(_SANDBOX) - SANDBOX_MAX]:
            _SANDBOX.pop(k, None)


def sandbox_start() -> dict:
    _sandbox_gc()
    sid = "sbx_" + secrets.token_hex(6)
    _SANDBOX[sid] = {
        "quiz": build_quiz(),
        "levels": {},
        "unlocked": 1,
        "joined": time.time(),
        "seen": time.time(),
    }
    return {"sid": sid, "profile": _SANDBOX[sid]}


def sandbox_get(sid: str) -> Optional[dict]:
    item = _SANDBOX.get(sid)
    if item:
        item["seen"] = time.time()
    return item


# --------------------------------------------------------------------------
# 视图
# --------------------------------------------------------------------------
def me_view(
    sid: str,
    name: str,
    class_name: str,
    seat: str,
    quiz: dict,
    levels: dict,
    unlocked: int,
    open_map: dict,
    override: Optional[float] = None,
) -> dict:
    return {
        "sid": sid,
        "name": name,
        "className": class_name,
        "seat": seat,
        "l1": level_best(levels, 1, override),
        "l2": level_best(levels, 2, override),
        "l3": level_best(levels, 3, override),
        "l4": level_best(levels, 4, override),
        "total": total_score(levels, override),
        "progress": progress_of(levels),
        "unlocked": unlocked,
        "open": {str(k): v for k, v in open_map.items()},
        "levels": {str(i): levels.get(str(i)) for i in range(1, 5)},
        "answers": (levels.get("4") or {}).get("answers"),
        "quiz": public_quiz(quiz),
    }


def _rank_rows(rows: list[dict]) -> list[dict]:
    ranked = sorted(rows, key=lambda r: (-r["total"], r["timeMs"], r["joinedAt"]))
    for i, row in enumerate(ranked, start=1):
        row["rank"] = i
    return ranked


def _public_rank(row: dict) -> dict:
    return {
        "rank": row["rank"],
        "sid": row["sid"],
        "name": row["name"],
        "className": row["className"],
        "seat": row["seat"],
        "l1": row["l1"],
        "l2": row["l2"],
        "l3": row["l3"],
        "l4": row["l4"],
        "total": row["total"],
        "progressText": row["progressText"],
        "timeMs": 0 if row["timeMs"] == float("inf") else int(row["timeMs"]),
        "max": TOTAL_MAX,
    }


def db_rank_rows(db: Session, class_name: Optional[str]) -> list[dict]:
    query = db.query(User).filter(User.role == "student", User.is_active.is_(True))
    if class_name:
        query = query.filter(User.class_name == class_name)
    students = query.all()
    if not students:
        return []
    ids = [s.id for s in students]
    subs = (
        db.query(Submission)
        .filter(Submission.module == MODULE, Submission.user_id.in_(ids))
        .all()
    )
    grouped: dict[int, dict] = {}
    for sub in subs:
        try:
            rec = json.loads(sub.raw_data or "{}")
        except ValueError:
            rec = {}
        grouped.setdefault(sub.user_id, {})[sub.activity_id] = rec

    profiles = {
        p.user_id: p
        for p in db.query(DecryptionProfile).filter(DecryptionProfile.user_id.in_(ids)).all()
    }

    rows = []
    for student in students:
        levels = grouped.get(student.id, {})
        if not levels:
            continue
        profile = profiles.get(student.id)
        used_ms, done = 0, 0
        for i in range(1, 5):
            rec = levels.get(str(i))
            if rec:
                done += 1
                used_ms += int(rec.get("bestTime") or rec.get("time") or 0)
        rows.append(
            {
                "sid": f"u{student.id}",
                "name": display_name(student),
                "className": class_code(student.class_name),
                "seat": seat_of(student),
                "l1": level_best(levels, 1),
                "l2": level_best(levels, 2),
                "l3": level_best(levels, 3),
                "l4": level_best(levels, 4, profile.l4_override if profile else None),
                "total": total_score(levels, profile.l4_override if profile else None),
                "progressText": PROGRESS_TEXT[progress_of(levels)],
                "timeMs": used_ms if done else float("inf"),
                "joinedAt": int((profile.joined_at.timestamp() * 1000) if profile and profile.joined_at else 0),
            }
        )
    return rows


# --------------------------------------------------------------------------
# 请求体
# --------------------------------------------------------------------------
class JoinBody(BaseModel):
    name: str = ""
    seat: str = ""
    className: str = ""


class LevelBody(BaseModel):
    sid: str = ""
    level: int
    score: float = 0
    timeMs: float = 0
    extra: Any = None
    answers: Any = None
    unlimited: bool = False


class UnlockBody(BaseModel):
    sid: str = ""
    password: str = ""


class OpenBody(BaseModel):
    levels: list[int] = Field(default_factory=list)


# --------------------------------------------------------------------------
# 学生端
# --------------------------------------------------------------------------
@router.get("/config")
def get_config(db: Session = Depends(get_db)):
    return {
        "level2PasswordRequired": True,
        "levelMax": {str(k): v for k, v in LEVEL_MAX.items()},
        "totalMax": TOTAL_MAX,
        "levelNames": {str(k): v for k, v in LEVEL_NAMES.items()},
        "maxAttempts": MAX_ATTEMPTS,
        "open": {str(k): v for k, v in open_levels(db).items()},
    }


@router.post("/sandbox/start")
def start_sandbox(db: Session = Depends(get_db)):
    """游客体验：不建账号、不写数据库，2 小时后自动回收。"""
    started = sandbox_start()
    profile = started["profile"]
    return {
        "ok": True,
        "sid": started["sid"],
        "me": me_view(
            started["sid"], "游客", "", "", profile["quiz"], profile["levels"],
            profile["unlocked"], open_levels(db),
        ),
    }


@router.post("/join")
def join(
    body: JoinBody,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user),
):
    if current_user is None:
        raise HTTPException(status_code=401, detail="请先登录再进入任务单")

    profile = (
        db.query(DecryptionProfile).filter(DecryptionProfile.user_id == current_user.id).first()
    )
    resumed = profile is not None
    if profile is None:
        profile = DecryptionProfile(user_id=current_user.id, quiz="{}", unlocked=1)
        db.add(profile)
    quiz = ensure_quiz(profile.quiz)
    profile.quiz = json.dumps(quiz, ensure_ascii=False)
    db.commit()

    levels = _db_levels(db, current_user.id)
    return {
        "ok": True,
        "sid": f"u{current_user.id}",
        "resumed": resumed,
        "me": me_view(
            f"u{current_user.id}", display_name(current_user), class_code(current_user.class_name),
            seat_of(current_user), quiz, levels, profile.unlocked, open_levels(db), profile.l4_override,
        ),
    }


def _db_levels(db: Session, user_id: int) -> dict:
    rows = (
        db.query(Submission)
        .filter(Submission.module == MODULE, Submission.user_id == user_id)
        .all()
    )
    levels = {}
    for row in rows:
        try:
            levels[row.activity_id] = json.loads(row.raw_data or "{}")
        except ValueError:
            levels[row.activity_id] = {}
    return levels


@router.get("/state")
def state(
    sid: str = Query(""),
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user),
):
    opened = open_levels(db)
    if sid.startswith("sbx_"):
        store = sandbox_get(sid)
        if store is None:
            raise HTTPException(status_code=404, detail="体验已过期，请重新开始")
        return {
            "ok": True,
            "session": {"startedAt": "", "id": sid, "open": {str(k): v for k, v in opened.items()}, "released": 4},
            "config": {
                "level2PasswordRequired": True,
                "levelMax": {str(k): v for k, v in LEVEL_MAX.items()},
                "totalMax": TOTAL_MAX,
                "levelNames": {str(k): v for k, v in LEVEL_NAMES.items()},
                "maxAttempts": MAX_ATTEMPTS,
            },
            "me": me_view(sid, "游客", "", "", store["quiz"], store["levels"], store["unlocked"], opened),
            "ranks": [],
            "sandbox": True,
            "count": 0,
        }

    if current_user is None:
        raise HTTPException(status_code=401, detail="请先登录")

    profile = (
        db.query(DecryptionProfile).filter(DecryptionProfile.user_id == current_user.id).first()
    )
    if profile is None:
        profile = DecryptionProfile(user_id=current_user.id, quiz="{}", unlocked=1)
        db.add(profile)
    quiz = ensure_quiz(profile.quiz)
    profile.quiz = json.dumps(quiz, ensure_ascii=False)
    db.commit()

    levels = _db_levels(db, current_user.id)
    class_name = current_user.class_name
    ranks = _rank_rows(db_rank_rows(db, class_name))
    return {
        "ok": True,
        "session": {"startedAt": "", "id": f"u{current_user.id}", "open": {str(k): v for k, v in opened.items()}, "released": 4},
        "config": {
            "level2PasswordRequired": True,
            "levelMax": {str(k): v for k, v in LEVEL_MAX.items()},
            "totalMax": TOTAL_MAX,
            "levelNames": {str(k): v for k, v in LEVEL_NAMES.items()},
            "maxAttempts": MAX_ATTEMPTS,
        },
        "me": me_view(
            f"u{current_user.id}", display_name(current_user), class_code(class_name),
            seat_of(current_user), quiz, levels, profile.unlocked, opened, profile.l4_override,
        ),
        "ranks": [_public_rank(r) for r in ranks],
        "count": len(ranks),
    }


@router.post("/level")
def submit_level(
    body: LevelBody,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user),
):
    if body.level not in LEVEL_MAX:
        raise HTTPException(status_code=400, detail="关卡不正确")
    opened = open_levels(db)
    if body.level >= 2 and not opened.get(body.level):
        raise HTTPException(status_code=403, detail=f"老师还没开放第 {body.level} 关，请等待老师开放")

    # ---- 游客沙盒 ----
    if body.sid.startswith("sbx_"):
        store = sandbox_get(body.sid)
        if store is None:
            raise HTTPException(status_code=404, detail="体验已过期，请重新开始")
        rec = _apply_level(store["levels"], store["unlocked"], body, store["quiz"], body.unlimited or True)
        store["levels"] = rec["levels"]
        store["unlocked"] = rec["unlocked"]
        return {"ok": True, "score": rec["score"], "me": me_view(
            body.sid, "游客", "", "", store["quiz"], store["levels"], store["unlocked"], opened), "ranks": []}

    if current_user is None:
        raise HTTPException(status_code=401, detail="请先登录")

    profile = (
        db.query(DecryptionProfile).filter(DecryptionProfile.user_id == current_user.id).first()
    )
    if profile is None:
        profile = DecryptionProfile(user_id=current_user.id, quiz="{}", unlocked=1)
        db.add(profile)
        db.commit()
    quiz = ensure_quiz(profile.quiz)
    profile.quiz = json.dumps(quiz, ensure_ascii=False)

    levels = _db_levels(db, current_user.id)
    applied = _apply_level(levels, profile.unlocked or 1, body, quiz, body.unlimited)
    score = applied["score"]
    rec = applied["record"]

    row = (
        db.query(Submission)
        .filter(
            Submission.user_id == current_user.id,
            Submission.module == MODULE,
            Submission.activity_id == str(body.level),
        )
        .first()
    )
    payload = json.dumps(rec, ensure_ascii=False)
    if row:
        row.score = rec["best"]
        row.raw_data = payload
    else:
        db.add(
            Submission(
                user_id=current_user.id,
                module=MODULE,
                activity_id=str(body.level),
                score=rec["best"],
                raw_data=payload,
            )
        )
    profile.unlocked = applied["unlocked"]
    db.commit()

    levels = _db_levels(db, current_user.id)
    ranks = _rank_rows(db_rank_rows(db, current_user.class_name))
    return {
        "ok": True,
        "score": score,
        "me": me_view(
            f"u{current_user.id}", display_name(current_user), class_code(current_user.class_name),
            seat_of(current_user), quiz, levels, profile.unlocked, opened, profile.l4_override,
        ),
        "ranks": [_public_rank(r) for r in ranks],
    }


def _apply_level(levels: dict, unlocked: int, body: LevelBody, quiz: dict, unlimited: bool) -> dict:
    level = body.level
    prev = levels.get(str(level)) or {}
    if level >= 2 and not unlimited and int(prev.get("attempts") or 0) >= MAX_ATTEMPTS:
        raise HTTPException(
            status_code=403,
            detail=f"第 {level} 关每人最多做 {MAX_ATTEMPTS} 次，你的机会已经用完了",
        )

    if level in (2, 3):
        judged = judge_level(quiz, level, body.answers or (body.extra or {}).get("answers"))
        score = max(0.0, min(float(judged["total"]), float(LEVEL_MAX[level])))
        extra = judged
    else:
        score = max(0.0, min(float(body.score or 0), float(LEVEL_MAX[level])))
        score = round(score * 2) / 2
        extra = body.extra if isinstance(body.extra, dict) else None

    time_ms = int(round(body.timeMs)) if body.timeMs and body.timeMs > 0 else 0
    prev_best = float(prev.get("best") or 0)
    prev_best_time = int(prev.get("bestTime") or 0)
    record = {
        "best": max(prev_best, score),
        "last": score,
        "attempts": int(prev.get("attempts") or 0) + 1,
        "bestTime": min(prev_best_time, time_ms) if prev_best_time and time_ms else (time_ms or prev_best_time or 0),
        "time": time_ms,
        "at": int(time.time() * 1000),
        "extra": extra if extra is not None else prev.get("extra"),
    }
    if body.answers is not None:
        record["answers"] = body.answers
    elif prev.get("answers") is not None:
        record["answers"] = prev.get("answers")

    levels = dict(levels)
    levels[str(level)] = record
    new_unlocked = max(int(unlocked or 1), level + 1) if level >= 2 else int(unlocked or 1)
    return {"score": score, "record": record, "levels": levels, "unlocked": new_unlocked}


@router.post("/unlock")
def unlock(
    body: UnlockBody,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user),
):
    if body.sid.startswith("sbx_"):
        store = sandbox_get(body.sid)
        if store is None:
            raise HTTPException(status_code=404, detail="体验已过期，请重新开始")
        if str(body.password or "").strip() != LEVEL2_PASSWORD:
            return {"ok": False, "error": "密码不正确，请向老师确认"}
        store["unlocked"] = max(int(store["unlocked"]), 2)
        return {"ok": True}

    if current_user is None:
        raise HTTPException(status_code=401, detail="请先登录")
    profile = (
        db.query(DecryptionProfile).filter(DecryptionProfile.user_id == current_user.id).first()
    )
    levels = _db_levels(db, current_user.id)
    if not levels.get("1"):
        return {"ok": False, "error": "请先完成第 1 关，再来找老师要密码"}
    if str(body.password or "").strip() != LEVEL2_PASSWORD:
        return {"ok": False, "error": "密码不正确，请向老师确认"}
    if profile:
        profile.unlocked = max(int(profile.unlocked or 1), 2)
        db.commit()
    return {"ok": True}


# --------------------------------------------------------------------------
# 教师端
# --------------------------------------------------------------------------
def _require_teacher(user: Optional[User]) -> User:
    if user is None:
        raise HTTPException(status_code=401, detail="请先登录")
    if user.role not in {"teacher", "admin"}:
        raise HTTPException(status_code=403, detail="仅教师可查看")
    return user


def _overview_rows(db: Session, class_name: Optional[str]) -> list[dict]:
    query = db.query(User).filter(User.role == "student", User.is_active.is_(True))
    if class_name:
        query = query.filter(User.class_name == class_name)
    students = query.order_by(User.class_name, User.username).all()
    ids = [s.id for s in students]
    subs = (
        db.query(Submission).filter(Submission.module == MODULE, Submission.user_id.in_(ids)).all()
        if ids else []
    )
    grouped: dict[int, dict] = {}
    for sub in subs:
        try:
            grouped.setdefault(sub.user_id, {})[sub.activity_id] = json.loads(sub.raw_data or "{}")
        except ValueError:
            pass
    profiles = {
        p.user_id: p
        for p in (db.query(DecryptionProfile).filter(DecryptionProfile.user_id.in_(ids)).all() if ids else [])
    }
    out = []
    for student in students:
        levels = grouped.get(student.id, {})
        profile = profiles.get(student.id)
        out.append({
            "user_id": student.id,
            "name": display_name(student),
            "className": class_code(student.class_name),
            "classLabel": student.class_name or "",
            "seat": seat_of(student),
            "l1": level_best(levels, 1),
            "l2": level_best(levels, 2),
            "l3": level_best(levels, 3),
            "l4": level_best(levels, 4, profile.l4_override if profile else None),
            "total": total_score(levels, profile.l4_override if profile else None),
            "progressText": PROGRESS_TEXT[progress_of(levels)] if levels else "未开始",
            "times": {str(i): int((levels.get(str(i)) or {}).get("time") or 0) for i in range(1, 5)},
            "attempts": {str(i): int((levels.get(str(i)) or {}).get("attempts") or 0) for i in range(1, 5)},
            "joinedAt": int(profile.joined_at.timestamp() * 1000) if profile and profile.joined_at else 0,
            "lastSeen": int(profile.last_seen.timestamp() * 1000) if profile and profile.last_seen else 0,
            "detail": {str(i): (levels.get(str(i)) or {}).get("extra") for i in range(1, 5)},
            "answers": (levels.get("4") or {}).get("answers"),
        })
    out.sort(key=lambda r: (-r["total"], r["name"]))
    return out


@router.get("/admin/overview")
def admin_overview(
    className: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user),
):
    teacher = _require_teacher(current_user)
    scope = className if teacher.role == "admin" else (teacher.class_name or None)
    rows = _overview_rows(db, scope)
    classes = [
        row[0]
        for row in db.query(User.class_name)
        .filter(User.role == "student", User.class_name.isnot(None))
        .distinct()
        .all()
    ]
    opened = open_levels(db)
    total = len(rows)
    finished = sum(1 for r in rows if r["l4"] > 0 or r["progressText"] == "四关完成")
    avg = round(sum(r["total"] for r in rows) / total, 1) if total else 0
    return {
        "ok": True,
        "open": {str(k): v for k, v in opened.items()},
        "classes": sorted({c for c in classes if c}),
        "stats": {
            "joined": total,
            "finished": finished,
            "average": avg,
            "levelDone": {
                str(i): sum(1 for r in rows if r[f"l{i}"] > 0) for i in range(1, 5)
            },
        },
        "students": rows,
    }


@router.post("/admin/open")
def admin_open(
    body: OpenBody,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user),
):
    _require_teacher(current_user)
    opened = set_open_levels(db, body.levels)
    return {"ok": True, "open": {str(k): v for k, v in opened.items()}}


@router.post("/admin/reset")
def admin_reset(
    scope: str = Query("scores"),
    className: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user),
):
    teacher = _require_teacher(current_user)
    if teacher.role != "admin" and scope == "all":
        raise HTTPException(status_code=403, detail="仅管理员可整班重置")
    query = db.query(User).filter(User.role == "student")
    scope_class = className if teacher.role == "admin" else teacher.class_name
    if scope_class:
        query = query.filter(User.class_name == scope_class)
    ids = [u.id for u in query.all()]
    if ids:
        db.query(Submission).filter(
            Submission.module == MODULE, Submission.user_id.in_(ids)
        ).delete(synchronize_session=False)
        if scope == "all":
            db.query(DecryptionProfile).filter(DecryptionProfile.user_id.in_(ids)).delete(
                synchronize_session=False
            )
    db.commit()
    return {"ok": True}


# --------------------------------------------------------------------------
# 兼容独立版前端的旧路径
# 四关页面（levels/*.html）与 board.js 里写死了 /api/state、/api/level 等路径，
# 保留同名别名，页面就能原样复用，不必逐页改 JS。
# --------------------------------------------------------------------------
legacy_router = APIRouter(prefix="/api", tags=["decryption-legacy"], include_in_schema=False)
legacy_router.add_api_route("/join", join, methods=["POST"])
legacy_router.add_api_route("/state", state, methods=["GET"])
legacy_router.add_api_route("/level", submit_level, methods=["POST"])
legacy_router.add_api_route("/unlock", unlock, methods=["POST"])
