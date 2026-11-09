"""Load existing project adapters without copying or changing them."""
import importlib
from pathlib import Path
import sys


def shared_module(name):
    if name not in {'notion_api', 'slack_api', 'registration_executor'}:
        raise ValueError('허용되지 않은 공유 모듈입니다.')
    directory = str(Path(__file__).resolve().parents[1] / 'content-pipeline')
    if directory not in sys.path:
        sys.path.append(directory)
    return importlib.import_module(name)
