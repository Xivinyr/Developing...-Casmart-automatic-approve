"""GUI 的读取列设置；在线全选复制与本地 XLSX 共用，任务启动时冻结配置。"""
import json
from pathlib import Path
from uuid import uuid4

from attachments.core import DEFAULT, column


CATEGORIES = tuple(DEFAULT["required"])
DEFAULT_COLUMNS = dict(product_column="A", supplier_column="K", start_row=2, end_row=None,
                       columns=dict(DEFAULT["columns"]))


def validate_columns(settings):
    """列按原表字母解释，字段不得共用一列，以免名称和附件错位。"""
    result = dict(DEFAULT_COLUMNS, **settings)
    labels = [result["product_column"], result["supplier_column"]]
    mapping = result["columns"]
    if not isinstance(mapping, dict) or set(mapping.values()) != set(CATEGORIES) or len(mapping) != len(CATEGORIES):
        raise ValueError("请分别设置订单截图、支付记录、发票和开箱实物图的列号。")
    labels += list(mapping)
    normalized = []
    for label in labels:
        try:
            if not isinstance(label, str) or not label.strip() or not 1 <= column(label.strip()) <= 16384:
                raise ValueError
        except ValueError:
            raise ValueError("列号请填写 A 到 XFD 之间的英文字母，例如 A、K、AA。") from None
        normalized.append(label.strip().upper())
    if len(set(normalized)) != len(normalized):
        raise ValueError("商品名称、供应商和四类附件必须使用不同的列。")
    start, end = result["start_row"], result["end_row"]
    if type(start) is not int or not 2 <= start <= 1048576:
        raise ValueError("首条数据行应为 2 到 1048576 之间的整数，复制时仍包含前面的表头。")
    if end is not None and (type(end) is not int or not start <= end <= 1048576):
        raise ValueError("结束行请留空自动识别，或填写不小于首条数据行的整数。")
    return dict(product_column=normalized[0], supplier_column=normalized[1], start_row=start, end_row=end,
                columns=dict(zip(normalized[2:], mapping.values())))


def load_columns(path):
    try:
        return validate_columns(json.loads(Path(path).read_text(encoding="utf-8")))
    except FileNotFoundError:
        return validate_columns(DEFAULT_COLUMNS)
    except (TypeError, ValueError, KeyError):
        raise ValueError("读取列设置损坏，请打开“读取列设置”重新保存。") from None


def save_columns(path, settings):
    settings = validate_columns(settings)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def create_task_config(settings, folder):
    """每个任务使用独立快照，运行中改设置不会影响原选区的补票归属。"""
    settings = validate_columns(settings)
    config = dict(DEFAULT, **settings, clipboard_mode="whole_sheet", headers={}, record_column=None)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ("attachment-config-" + uuid4().hex + ".json")
    path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
