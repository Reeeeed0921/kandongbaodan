"""Non-blocking processing admission shared by processes; locks die with workers."""
from contextlib import contextmanager
from pathlib import Path
import fcntl
import hashlib
import os

from fastapi import HTTPException
from app.config import settings


class ProcessingBusy(HTTPException):
    def __init__(self):
        super().__init__(429, '处理任务较多，请稍后重试', headers={'Retry-After': '30'})


def _try_lock(path):
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BlockingIOError:
        os.close(fd)
        return None
    except BaseException:
        os.close(fd)
        raise


class Reservation:
    def __init__(self, descriptors):
        self.descriptors = descriptors

    def release(self):
        while self.descriptors:
            os.close(self.descriptors.pop())

    def __del__(self):
        self.release()


def _document_path(resource_id):
    directory = Path(settings.data_dir) / 'resource_locks'
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    return directory / ('document-' + hashlib.sha256(str(resource_id).encode()).hexdigest())


def is_resource_processing(resource_id):
    fd = _try_lock(_document_path(resource_id))
    if fd is None:
        return True
    os.close(fd)
    return False


@contextmanager
def document_lock(resource_id):
    fd = _try_lock(_document_path(resource_id))
    if fd is None:
        raise HTTPException(409, '保单正在处理，请完成后再删除')
    try:
        yield
    finally:
        os.close(fd)


def reserve_processing(user_id=None, resource_id=None):
    directory = Path(settings.data_dir) / 'resource_locks'
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    reservation = Reservation([])
    try:
        for category, identity in [('account', user_id), ('document', resource_id)]:
            if identity is None:
                continue
            digest = hashlib.sha256(str(identity).encode()).hexdigest()
            fd = _try_lock(directory / (category + '-' + digest))
            if fd is None:
                raise ProcessingBusy()
            reservation.descriptors.append(fd)
        for slot in range(settings.processing_max_concurrent):
            fd = _try_lock(directory / f'global-{slot}')
            if fd is not None:
                reservation.descriptors.append(fd)
                return reservation
        raise ProcessingBusy()
    except BaseException:
        reservation.release()
        raise


@contextmanager
def processing_slot(user_id=None, resource_id=None):
    reservation = reserve_processing(user_id, resource_id)
    try:
        yield
    finally:
        reservation.release()
