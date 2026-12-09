"""活动关卡开关：按科目记录哪些活动当前对学生开放。

存储复用 AppSetting 表：
- key:   open_activities:<module_key>
- value: 逗号分隔的 activity_id 列表
未写过记录时视为「全部开放」，避免升级后学生突然进不去。
"""

from typing import Iterable

from sqlalchemy.orm import Session

from app.models import AppSetting

# 各科目可开关的活动（顺序即教师端展示顺序）
MODULE_ACTIVITIES: dict[str, list[str]] = {
    "recognition": ["dictation", "tech_exploration", "concept_sorting"],
    "synthesis": ["activity1", "activity2", "activity3", "activity4"],
    "cnn": ["race", "dataset", "model_design", "model_test"],
    "decryption": ["1", "2", "3", "4"],
}

# 教师端开关区显示的名字（成绩表之外的活动在这里补名字）
ACTIVITY_LABELS: dict[str, dict[str, str]] = {
    "cnn": {
        "race": "知识竞赛",
        "dataset": "创建数据集",
        "model_design": "模型开发",
        "model_test": "模型测试",
    },
    "decryption": {"1": "课前回顾", "2": "替代解密", "3": "换位解密", "4": "商用密码"},
    "recognition": {"dictation": "听写", "tech_exploration": "技术探究", "concept_sorting": "概念分类"},
    "synthesis": {"activity1": "活动一", "activity2": "活动二", "activity3": "活动三", "activity4": "活动四"},
}


def _setting_key(module: str) -> str:
    return f"open_activities:{module}"


def _raw(opened: Iterable[str]) -> str:
    # 空列表用 "-" 占位，否则会被当成「未配置 → 全开」
    return ",".join(opened) or "-"


def open_activities(db: Session, module: str) -> dict[str, bool]:
    """返回 {activity_id: 是否开放}；未配置的模块返回空字典。"""
    acts = MODULE_ACTIVITIES.get(module)
    if not acts:
        return {}
    row = db.get(AppSetting, _setting_key(module))
    if row is None or not (row.value or "").strip():
        return {a: True for a in acts}
    opened = {p.strip() for p in (row.value or "").split(",") if p.strip() and p.strip() != "-"}
    return {a: a in opened for a in acts}


def set_open_activities(db: Session, module: str, activity_ids: Iterable[str]) -> dict[str, bool]:
    acts = MODULE_ACTIVITIES.get(module)
    if not acts:
        return {}
    wanted = {str(a).strip() for a in activity_ids}
    keep = [a for a in acts if a in wanted]
    row = db.get(AppSetting, _setting_key(module))
    if row is None:
        db.add(AppSetting(key=_setting_key(module), value=_raw(keep)))
    else:
        row.value = _raw(keep)
    db.commit()
    return open_activities(db, module)


def is_activity_open(db: Session, module: str, activity_id: str) -> bool:
    status = open_activities(db, module)
    if not status:
        return True
    return status.get(str(activity_id), False)
