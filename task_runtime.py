"""为桌面任务选择已安装 Selenium 的 Python，不修改用户的全局环境。"""
import os
from pathlib import Path
import shutil
import subprocess
import sys


ENVIRONMENT_NAME = "reimbursement_auto"


def console_python(executable=None):
    """pythonw 没有可用的标准输入输出，交互任务应使用同目录的 python。"""
    path = Path(executable or sys.executable)
    if path.name.lower() == "pythonw.exe":
        return path.with_name("python.exe")
    return path


def python_candidates():
    """优先沿用启动环境，再查找本机登记的专用报账环境。"""
    yield console_python()
    prefix = os.environ.get("CONDA_PREFIX")
    if prefix and Path(prefix).name == ENVIRONMENT_NAME:
        yield Path(prefix) / "python.exe"

    # Conda 登记文件也支持不在默认 envs 文件夹中的环境；只读取环境路径。
    registry = Path.home() / ".conda" / "environments.txt"
    try:
        registered = registry.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        registered = []
    for entry in registered:
        prefix = Path(entry.strip())
        if prefix.name == ENVIRONMENT_NAME:
            yield prefix / "python.exe"

    conda = os.environ.get("CONDA_EXE") or shutil.which("conda.exe")
    if conda:
        yield Path(conda).parent.parent / "envs" / ENVIRONMENT_NAME / "python.exe"
    for prefix in (sys.prefix, sys.base_prefix):
        yield Path(prefix) / "envs" / ENVIRONMENT_NAME / "python.exe"


def resolve_selenium_python():
    """启动前检查真实解释器的依赖，避免子进程导入失败后窗口一闪即逝。"""
    checked = set()
    for candidate in python_candidates():
        key = os.path.normcase(str(candidate.resolve()))
        if key in checked or not candidate.is_file():
            continue
        checked.add(key)
        try:
            probe = subprocess.run(
                [str(candidate), "-B", "-c", "from selenium import webdriver; import tkinter"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if probe.returncode == 0:
            return str(candidate)
    raise RuntimeError(
        "当前 Python 无法使用 Selenium 或 Tk，且未找到可用的报账专用环境。\n\n"
        f"启动窗口的 Python：{sys.executable}\n\n"
        "请激活 reimbursement_auto 环境后运行 python main.py；"
        "如该环境缺少 Selenium，请在该环境安装 selenium 后重试。"
    )
