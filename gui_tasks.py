"""桌面任务的后台进程和交互协议；工作线程只收集消息，不操作 Tk。"""
import json
import os
from queue import Queue
import subprocess
import sys
from threading import Thread
from uuid import uuid4


EVENT_PREFIX = "@@CASMART_GUI@@"
GUI_ENV = "CASMART_DESKTOP"


def request_choice(kind, message, **fields):
    """子任务发出明确的交互请求，只有匹配本次请求的回复才会生效。"""
    request_id = uuid4().hex
    event = dict(kind=kind, id=request_id, message=message, **fields)
    print(EVENT_PREFIX + json.dumps(event, ensure_ascii=False), flush=True)
    for line in sys.stdin:
        try:
            answer = json.loads(line)
        except (ValueError, TypeError):
            continue
        if isinstance(answer, dict) and answer.get("id") == request_id and isinstance(answer.get("value"), str):
            return answer["value"]
    return ""


class DesktopTask:
    def __init__(self, args, *, cwd, env=None):
        task_env = os.environ.copy()
        if env:
            task_env.update(env)
        task_env.update({GUI_ENV: "1", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"})
        self.messages = Queue(maxsize=1000)
        self.child = subprocess.Popen(
            args, cwd=cwd, env=task_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for line in self.child.stdout:
                if line.startswith(EVENT_PREFIX):
                    try:
                        event = json.loads(line[len(EVENT_PREFIX):])
                        if isinstance(event, dict) and event.get("id") and event.get("kind"):
                            self.messages.put(("request", event))
                            continue
                    except ValueError:
                        pass
                self.messages.put(("log", line))
        finally:
            self.child.stdout.close()
            code = self.child.wait()
            if self.child.stdin:
                self.child.stdin.close()
            self.messages.put(("exit", code))

    def reply(self, request_id, value):
        if self.child.poll() is not None:
            raise BrokenPipeError("任务已结束")
        self.child.stdin.write(json.dumps(dict(id=request_id, value=value), ensure_ascii=False) + "\n")
        self.child.stdin.flush()

    def stop(self):
        """仅中止本任务进程树，避免留下正在继续执行的附件子进程。"""
        if self.child.poll() is not None:
            return
        Thread(target=self._stop, daemon=True).start()

    def _stop(self):
        try:
            if os.name == "nt":
                result = subprocess.run(
                    ["taskkill", "/PID", str(self.child.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if result.returncode and self.child.poll() is None:
                    self.messages.put(("stop_error", "未能中止任务，请检查任务浏览器。"))
            else:
                self.child.terminate()
        except (OSError, subprocess.TimeoutExpired):
            self.messages.put(("stop_error", "未能中止任务，请检查任务浏览器。"))
