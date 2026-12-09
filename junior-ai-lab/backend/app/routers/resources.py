"""教材资源检索：按「教材版本 → 年级 → 册 → 单元 → 课」挂载资源。

口径参照之江汇的学科资源中心：先选教材与年级，再落到具体课次，
每课下面按资源类型（课件/教案/学习单/微课/网页体验/便携包/练习/素材）列条目。

教材目录内置为常量（浙教版 2023《信息科技》），资源条目存库，
老师后续在页面上往每课里补内容即可。
"""

import json
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.auth import get_optional_user
from app.database import get_db
from app.models import LessonResource, User

router = APIRouter(prefix="/api/resources", tags=["resources"])

TEXTBOOK = "浙教版2023"
TEXTBOOK_LABEL = "浙教版（2023）信息科技"

RESOURCE_TYPES = [
    {"key": "courseware", "name": "课件", "icon": "📊"},
    {"key": "lesson_plan", "name": "教案", "icon": "📝"},
    {"key": "worksheet", "name": "学习单", "icon": "📄"},
    {"key": "micro_lesson", "name": "微课", "icon": "🎬"},
    {"key": "web", "name": "网页体验", "icon": "🌐"},
    {"key": "portable", "name": "便携包", "icon": "💻"},
    {"key": "exercise", "name": "练习", "icon": "✏️"},
    {"key": "material", "name": "素材", "icon": "📦"},
]
TYPE_NAME = {item["key"]: item["name"] for item in RESOURCE_TYPES}

# ---------------------------------------------------------------------------
# 教材目录（浙教版 2023）
# ---------------------------------------------------------------------------
CATALOG = [
    # ---------------- 七年级上册 ----------------
    ("七年级", "上册", 1, "认识互联网", 1, "计算机网络"),
    ("七年级", "上册", 1, "认识互联网", 2, "演进中的中国互联网"),
    ("七年级", "上册", 1, "认识互联网", 3, "互联网应用体验"),
    ("七年级", "上册", 1, "认识互联网", 4, "互联网创新发展"),
    ("七年级", "上册", 2, "探秘互联网", 5, "互联网接入"),
    ("七年级", "上册", 2, "探秘互联网", 6, "网络服务"),
    ("七年级", "上册", 2, "探秘互联网", 7, "互联网应用协议"),
    ("七年级", "上册", 2, "探秘互联网", 8, "认识 TCP/IP"),
    ("七年级", "上册", 2, "探秘互联网", 9, "IP 地址与 DHCP"),
    ("七年级", "上册", 2, "探秘互联网", 10, "小型网络的搭建"),
    ("七年级", "上册", 3, "畅游互联网", 11, "获取互联网资源"),
    ("七年级", "上册", 3, "畅游互联网", 12, "云计算"),
    ("七年级", "上册", 3, "畅游互联网", 13, "云存储"),
    ("七年级", "上册", 3, "畅游互联网", 14, "向世界介绍我的学校·规划与探究"),
    ("七年级", "上册", 3, "畅游互联网", 15, "向世界介绍我的学校·创作与发布"),
    # ---------------- 七年级下册 ----------------
    ("七年级", "下册", 1, "认识物联网", 1, "互联网和物联网"),
    ("七年级", "下册", 1, "认识物联网", 2, "走进物联网"),
    ("七年级", "下册", 1, "认识物联网", 3, "物联网与生活"),
    ("七年级", "下册", 1, "认识物联网", 4, "物联网展望"),
    ("七年级", "下册", 2, "探秘物联", 5, "感知与识别"),
    ("七年级", "下册", 2, "探秘物联", 6, "常见的传感器"),
    ("七年级", "下册", 2, "探秘物联", 7, "传感器的应用"),
    ("七年级", "下册", 2, "探秘物联", 8, "无线通信技术"),
    ("七年级", "下册", 2, "探秘物联", 9, "物联网协议"),
    ("七年级", "下册", 2, "探秘物联", 10, "物联系统原型搭建"),
    ("七年级", "下册", 3, "物联网实践", 11, "物联网数据的获取"),
    ("七年级", "下册", 3, "物联网实践", 12, "物联网数据的汇集与使用"),
    ("七年级", "下册", 3, "物联网实践", 13, "物联网控制与反馈"),
    ("七年级", "下册", 3, "物联网实践", 14, "物联系统原型的程序编写"),
    ("七年级", "下册", 3, "物联网实践", 15, "物联系统原型的运行与调试"),
    # ---------------- 八年级上册（数据加密解密在这里） ----------------
    ("八年级", "上册", 1, "互联网应用", 1, "在线学习"),
    ("八年级", "上册", 1, "互联网应用", 2, "电子支付"),
    ("八年级", "上册", 1, "互联网应用", 3, "在线交流"),
    ("八年级", "上册", 1, "互联网应用", 4, "在线协同"),
    ("八年级", "上册", 1, "互联网应用", 5, "在线应用的实践"),
    ("八年级", "上册", 2, "互联网数据", 6, "互联网应用中的数据"),
    ("八年级", "上册", 2, "互联网数据", 7, "网页的数据组织"),
    ("八年级", "上册", 2, "互联网数据", 8, "网页的数据呈现"),
    ("八年级", "上册", 2, "互联网数据", 9, "网页的数据编码"),
    ("八年级", "上册", 2, "互联网数据", 10, "网页的编辑与发布"),
    ("八年级", "上册", 3, "互联网与物联网的安全", 11, "数据备份与加密"),
    ("八年级", "上册", 3, "互联网与物联网的安全", 12, "数据解密"),
    ("八年级", "上册", 3, "互联网与物联网的安全", 13, "网络安全防范"),
    ("八年级", "上册", 3, "互联网与物联网的安全", 14, "网络身份认证"),
    ("八年级", "上册", 3, "互联网与物联网的安全", 15, "个人数据安全宣传"),
]

GRADES = ["七年级", "八年级"]
VOLUMES = {"七年级": ["上册", "下册"], "八年级": ["上册"]}


def lesson_key(grade: str, volume: str, lesson_no: int) -> str:
    return f"{grade}|{volume}|{lesson_no}"


def catalog_tree(counts: Optional[dict] = None) -> list[dict]:
    counts = counts or {}
    tree: dict[tuple, dict] = {}
    for grade, volume, unit_no, unit_name, lesson_no, lesson_name in CATALOG:
        g = tree.setdefault((grade, volume), {"grade": grade, "volume": volume, "units": []})
        unit = next((u for u in g["units"] if u["unit_no"] == unit_no), None)
        if unit is None:
            unit = {"unit_no": unit_no, "unit_name": unit_name, "lessons": []}
            g["units"].append(unit)
        key = lesson_key(grade, volume, lesson_no)
        unit["lessons"].append(
            {
                "lesson_no": lesson_no,
                "lesson_name": lesson_name,
                "key": key,
                "count": counts.get(key, 0),
            }
        )
    order = {(g, v): i for i, (g, v) in enumerate(
        [("七年级", "上册"), ("七年级", "下册"), ("八年级", "上册")]
    )}
    return sorted(tree.values(), key=lambda x: order.get((x["grade"], x["volume"]), 99))


LESSON_INDEX = {
    lesson_key(g, v, no): {"grade": g, "volume": v, "unit_no": u, "unit_name": un, "lesson_no": no, "lesson_name": ln}
    for g, v, u, un, no, ln in CATALOG
}


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------
class ResourceBody(BaseModel):
    grade: str
    volume: str
    lesson_no: int
    resource_type: str
    title: str
    url: str = ""
    description: str = ""
    status: str = "published"


class ResourceUpdate(BaseModel):
    resource_type: Optional[str] = None
    title: Optional[str] = None
    url: Optional[str] = None
    description: Optional[str] = None
    status: Optional[str] = None


class ImportBody(BaseModel):
    items: list[ResourceBody]


def _require_editor(user: Optional[User]) -> User:
    if user is None:
        raise HTTPException(status_code=401, detail="请先登录")
    if user.role not in {"teacher", "admin"}:
        raise HTTPException(status_code=403, detail="仅教师可维护资源")
    return user


def _row_dict(row: LessonResource) -> dict:
    meta = LESSON_INDEX.get(lesson_key(row.grade, row.volume, row.lesson_no), {})
    return {
        "id": row.id,
        "textbook": row.textbook,
        "grade": row.grade,
        "volume": row.volume,
        "unit_no": row.unit_no,
        "unit_name": meta.get("unit_name", ""),
        "lesson_no": row.lesson_no,
        "lesson_name": row.lesson_name or meta.get("lesson_name", ""),
        "resource_type": row.resource_type,
        "resource_type_name": TYPE_NAME.get(row.resource_type, row.resource_type),
        "title": row.title,
        "url": row.url,
        "description": row.description,
        "status": row.status,
        "created_by": row.created_by,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _counts(db: Session) -> dict:
    counts: dict[str, int] = {}
    for row in db.query(LessonResource).filter(LessonResource.status == "published").all():
        key = lesson_key(row.grade, row.volume, row.lesson_no)
        counts[key] = counts.get(key, 0) + 1
    return counts


# ---------------------------------------------------------------------------
# 接口
# ---------------------------------------------------------------------------
@router.get("/catalog")
def get_catalog(db: Session = Depends(get_db)):
    counts = _counts(db)
    per_grade = []
    for grade in GRADES:
        for volume in VOLUMES[grade]:
            key = f"{grade}|{volume}"
            total = sum(v for k, v in counts.items() if k.startswith(key + "|"))
            per_grade.append({"grade": grade, "volume": volume, "total": total})
    return {
        "textbook": TEXTBOOK,
        "textbookLabel": TEXTBOOK_LABEL,
        "types": RESOURCE_TYPES,
        "tree": catalog_tree(counts),
        "summary": per_grade,
        "totalResources": sum(counts.values()),
    }


@router.get("")
def list_resources(
    grade: Optional[str] = Query(None),
    volume: Optional[str] = Query(None),
    lesson_no: Optional[int] = Query(None),
    resource_type: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user),
):
    query = db.query(LessonResource)
    is_editor = bool(current_user and current_user.role in {"teacher", "admin"})
    if not is_editor:
        query = query.filter(LessonResource.status == "published")
    if grade:
        query = query.filter(LessonResource.grade == grade)
    if volume:
        query = query.filter(LessonResource.volume == volume)
    if lesson_no is not None:
        query = query.filter(LessonResource.lesson_no == lesson_no)
    if resource_type:
        query = query.filter(LessonResource.resource_type == resource_type)
    if q:
        like = f"%{q.strip()}%"
        query = query.filter(
            or_(
                LessonResource.title.like(like),
                LessonResource.description.like(like),
                LessonResource.lesson_name.like(like),
            )
        )
    rows = query.order_by(
        LessonResource.grade, LessonResource.volume, LessonResource.lesson_no, LessonResource.id
    ).all()
    return {"items": [_row_dict(r) for r in rows], "counts": _counts(db)}


@router.post("")
def create_resource(
    body: ResourceBody,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user),
):
    user = _require_editor(current_user)
    key = lesson_key(body.grade, body.volume, body.lesson_no)
    meta = LESSON_INDEX.get(key)
    if meta is None:
        raise HTTPException(status_code=400, detail="课次不在教材目录中")
    if not body.title.strip():
        raise HTTPException(status_code=400, detail="请填写资源标题")
    row = LessonResource(
        textbook=TEXTBOOK,
        grade=body.grade,
        volume=body.volume,
        unit_no=meta["unit_no"],
        lesson_no=body.lesson_no,
        lesson_name=meta["lesson_name"],
        resource_type=body.resource_type or "material",
        title=body.title.strip(),
        url=body.url.strip(),
        description=body.description.strip(),
        status="published" if body.status != "draft" else "draft",
        created_by=user.username,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"ok": True, "item": _row_dict(row)}


@router.get("/export")
def export_resources(
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user),
):
    """导出全部资源为 JSON 备份（免费实例没有持久盘，重部署前先备份）。"""
    _require_editor(current_user)
    rows = db.query(LessonResource).order_by(LessonResource.id).all()
    payload = {
        "textbook": TEXTBOOK,
        "exportedAt": datetime.now().isoformat(timespec="seconds"),
        "count": len(rows),
        "items": [
            {
                "grade": r.grade,
                "volume": r.volume,
                "lesson_no": r.lesson_no,
                "resource_type": r.resource_type,
                "title": r.title,
                "url": r.url,
                "description": r.description,
                "status": r.status,
            }
            for r in rows
        ],
    }
    body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    return Response(
        content=body,
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="resources-backup.json"'},
    )


@router.post("/import")
def import_resources(
    body: ImportBody,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user),
):
    """按「年级+册+课次+标题」去重导入，已存在则更新，避免重复堆叠。"""
    user = _require_editor(current_user)
    created = updated = skipped = 0
    for item in body.items:
        meta = LESSON_INDEX.get(lesson_key(item.grade, item.volume, item.lesson_no))
        if meta is None or not item.title.strip():
            skipped += 1
            continue
        row = (
            db.query(LessonResource)
            .filter(
                LessonResource.grade == item.grade,
                LessonResource.volume == item.volume,
                LessonResource.lesson_no == item.lesson_no,
                LessonResource.title == item.title.strip(),
            )
            .first()
        )
        if row:
            row.resource_type = item.resource_type or row.resource_type
            row.url = item.url.strip()
            row.description = item.description.strip()
            row.status = item.status or row.status
            updated += 1
        else:
            db.add(
                LessonResource(
                    textbook=TEXTBOOK,
                    grade=item.grade,
                    volume=item.volume,
                    unit_no=meta["unit_no"],
                    lesson_no=item.lesson_no,
                    lesson_name=meta["lesson_name"],
                    resource_type=item.resource_type or "material",
                    title=item.title.strip(),
                    url=item.url.strip(),
                    description=item.description.strip(),
                    status="draft" if item.status == "draft" else "published",
                    created_by=user.username,
                )
            )
            created += 1
    db.commit()
    return {"ok": True, "created": created, "updated": updated, "skipped": skipped}


@router.put("/{resource_id}")
def update_resource(
    resource_id: int,
    body: ResourceUpdate,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user),
):
    _require_editor(current_user)
    row = db.get(LessonResource, resource_id)
    if row is None:
        raise HTTPException(status_code=404, detail="资源不存在")
    if body.resource_type:
        row.resource_type = body.resource_type
    if body.title is not None:
        row.title = body.title.strip()
    if body.url is not None:
        row.url = body.url.strip()
    if body.description is not None:
        row.description = body.description.strip()
    if body.status in {"published", "draft"}:
        row.status = body.status
    db.commit()
    db.refresh(row)
    return {"ok": True, "item": _row_dict(row)}


@router.delete("/{resource_id}")
def delete_resource(
    resource_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user),
):
    _require_editor(current_user)
    row = db.get(LessonResource, resource_id)
    if row is None:
        raise HTTPException(status_code=404, detail="资源不存在")
    db.delete(row)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# 首次启动时把已经做好的东西挂到对应课次
# ---------------------------------------------------------------------------
SEED_RESOURCES = [
    {
        "grade": "八年级", "volume": "上册", "lesson_no": 11, "resource_type": "web",
        "title": "数据加密解密闯关（四关任务单）",
        "url": "/decryption/",
        "description": "课前回顾、替换解密、换位解密、商用密码四关，登录后成绩自动进入总成绩表。",
    },
    {
        "grade": "八年级", "volume": "上册", "lesson_no": 11, "resource_type": "portable",
        "title": "数据加密解密 · 课堂便携包",
        "url": "/downloads/数据加密解密-便携包.zip",
        "description": "下载到教师机解压，双击 start.bat 即成为课堂服务器，学生局域网作答、教师实时看板。",
    },
    {
        "grade": "八年级", "volume": "上册", "lesson_no": 12, "resource_type": "web",
        "title": "替换解密与换位解密（第 2、3 关）",
        "url": "/decryption/",
        "description": "进入后先选身份：教师端看全班四关进度，学生端登录后作答；想免登录试玩可点入口页的「游客试玩」。",
    },
]


def seed_resources(db: Session) -> None:
    # 旧版本把这一课的「网页体验」直接指到免登录沙盒，导致点进去看不到教师端/学生端选择页。
    # 每次启动时把这类历史地址改回模块入口（幂等）。
    legacy = (
        db.query(LessonResource)
        .filter(LessonResource.url == "/decryption/?mode=sandbox")
        .all()
    )
    if legacy:
        for row in legacy:
            row.url = "/decryption/"
        db.commit()
    if db.query(LessonResource).count() > 0:
        return
    for item in SEED_RESOURCES:
        meta = LESSON_INDEX.get(lesson_key(item["grade"], item["volume"], item["lesson_no"]))
        if meta is None:
            continue
        db.add(
            LessonResource(
                textbook=TEXTBOOK,
                grade=item["grade"],
                volume=item["volume"],
                unit_no=meta["unit_no"],
                lesson_no=item["lesson_no"],
                lesson_name=meta["lesson_name"],
                resource_type=item["resource_type"],
                title=item["title"],
                url=item["url"],
                description=item["description"],
                status="published",
                created_by="system",
            )
        )
    db.commit()
