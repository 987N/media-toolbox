"""Resource management endpoints. Business directories are never created automatically."""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .hardlinks import Manager, ManagerError
router = APIRouter(prefix="/api", tags=["resources"])
_manager: Manager | None = None
_lock = threading.Lock()
operation_lock = threading.RLock()


def manager() -> Manager:
    global _manager
    with _lock:
        if _manager is None:
            try:
                _manager = Manager(
                    Path(os.environ.get("HARDLINK_SOURCE", "/library/R18")),
                    Path(os.environ.get("HARDLINK_TARGET", "/library/R18Link")),
                    Path(os.environ.get("HARDLINK_STATE", str(Path(os.environ.get("DATA_DIR", "/data")) / "hardlinks"))),
                )
            except (OSError, ManagerError) as exc:
                raise HTTPException(503, detail=str(exc)) from exc
        return _manager


class PackageRequest(BaseModel):
    package: str = Field(min_length=1, max_length=255)


def call_manager(method: str, *args: Any):
    try:
        with operation_lock:
            return getattr(manager(), method)(*args)
    except (ManagerError, OSError) as exc:
        raise HTTPException(409, detail=str(exc)) from exc


@router.get("/hardlinks")
def hardlinks():
    return call_manager("snapshot")


@router.post("/hardlinks/scan")
def scan():
    call_manager("scan")
    return call_manager("snapshot")


@router.post("/hardlinks/confirm")
def confirm(body: PackageRequest):
    return call_manager("confirm", body.package)


@router.post("/hardlinks/remove")
def remove(body: PackageRequest):
    return call_manager("remove_package", body.package)


@router.post("/hardlinks/restore")
def restore(body: PackageRequest):
    return call_manager("restore_package", body.package)
