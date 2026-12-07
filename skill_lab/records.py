"""실행기들이 같이 쓰는 경로와 기록 함수."""
from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SUITE_VERSION = "v1.2.2"


def load_fields() -> dict:
    """분야 -> {suite, skill_name, user_tasks, reference_url}."""
    return json.loads((DATA / "task_fields.json").read_text(encoding="utf-8"))["fields"]


def prepare_output_dir(path: Path) -> Path:
    """빈 폴더만 받는다. 지난 실행의 결과와 섞이지 않게."""
    path = path.resolve()
    if path.exists() and any(path.iterdir()):
        raise SystemExit(f"output directory is not empty: {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


def jsonable(value):
    if hasattr(value, "model_dump"):
        return jsonable(value.model_dump())
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    return value


def append_jsonl(path: Path, row: dict) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(jsonable(row), ensure_ascii=False) + "\n")


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(jsonable(value), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def folder_digest(directory: Path) -> str:
    """폴더 안 파일들의 경로와 내용으로 만든 지문. Skill 이 바뀌었는지 결과에서 가려낸다."""
    digest = sha256()
    for file in sorted(path for path in directory.rglob("*") if path.is_file()):
        digest.update(file.relative_to(directory).as_posix().encode() + b"\0" + file.read_bytes())
    return digest.hexdigest()[:16]


def rate(rows: list[dict], key: str):
    return round(sum(bool(row.get(key)) for row in rows) / len(rows), 4) if rows else None
