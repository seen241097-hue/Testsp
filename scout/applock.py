"""Khoá giữa các app trên cùng máy (MKT-TALLC và KD-TALLC dùng chung dữ liệu): một việc chỉ 1 app được làm.

Khoá của hệ điều hành trên file: app tắt hay treo máy thì tự nhả. File .json bên cạnh ghi app nào đang giữ, ở địa chỉ nào.
"""
from __future__ import annotations

import json
import os
import threading

from . import edition
from .paths import data_dir

URL = {"v": ""}                # địa chỉ app này đang chạy (web.make_server ghi)


class AppLock:
    def __init__(self, name: str):
        self.name, self.fh, self.lock = name, None, threading.RLock()

    def _file(self, ext: str):
        return data_dir() / f"{self.name}.{ext}"

    @property
    def held(self) -> bool:
        return self.fh is not None

    def acquire(self) -> bool:
        with self.lock:
            if self.fh:
                return True
            fh = open(self._file("lock"), "a+b")  # noqa: SIM115 – giữ mở suốt lúc giữ khoá
            try:
                fh.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                fh.close()
                return False
            self.fh = fh
            try:
                self._file("json").write_text(json.dumps({"app": edition.app_id(), "url": URL["v"]}), encoding="utf-8")
            except OSError:
                pass
            return True

    def release(self):
        with self.lock:
            if self.fh:
                self.fh.close()                                  # đóng file là hệ điều hành nhả khoá
                self.fh = None

    def peer(self) -> dict | None:
        """App khác đang giữ → {app, url}; không ai giữ hoặc chính mình giữ → None."""
        with self.lock:
            if self.fh:
                return None
            if self.acquire():
                self.release()
                return None
        try:
            d = json.loads(self._file("json").read_text(encoding="utf-8"))
            return {"app": str(d.get("app") or "app kia"), "url": str(d.get("url") or "")}
        except (OSError, ValueError, AttributeError):
            return {"app": "app kia", "url": ""}
