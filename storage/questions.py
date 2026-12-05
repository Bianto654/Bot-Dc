import json
import os
from pathlib import Path
import random
import threading
from typing import Any, Optional

from game.wordle import normalize_word, validate_word


class QuestionBank:
    """Thread-safe JSON-backed question bank supporting global + per-server questions."""

    def __init__(self, file_path: Path) -> None:
        self.file_path = file_path
        self._lock = threading.Lock()
        self._questions: list[dict[str, Any]] = []
        self.reload()

    def reload(self) -> None:
        with self._lock:
            if not self.file_path.exists():
                self.file_path.parent.mkdir(parents=True, exist_ok=True)
                self._questions = []
                self._save_locked()
                return

            raw = json.loads(self.file_path.read_text(encoding="utf-8"))
            items = raw.get("questions", []) if isinstance(raw, dict) else []
            normalized: list[dict[str, Any]] = []
            for idx, item in enumerate(items, start=1):
                answer = normalize_word(str(item.get("answer", "")))
                if validate_word(answer) is not None:
                    continue
                normalized.append(
                    {
                        "id": int(item.get("id", idx)),
                        "matkul": str(item.get("matkul", "Umum")).strip(),
                        "answer": answer,
                        "clue": str(item.get("clue", "")).strip(),
                        "explanation": str(item.get("explanation", "")).strip(),
                        "guild_id": item.get("guild_id"),
                        "added_by": item.get("added_by"),
                    }
                )
            self._questions = normalized

    def _save_locked(self) -> None:
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"questions": self._questions}
        tmp_path = self.file_path.with_suffix(self.file_path.suffix + ".tmp")
        tmp_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp_path, self.file_path)

    def _visible_to_guild(self, item: dict[str, Any], guild_id: Optional[int]) -> bool:
        item_guild = item.get("guild_id")
        if item_guild is None:
            return True
        return guild_id is not None and int(item_guild) == int(guild_id)

    def get_questions(
        self,
        guild_id: Optional[int] = None,
        matkul: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        target_matkul = matkul.strip().lower() if matkul and matkul.strip() else None
        with self._lock:
            results = [
                dict(q)
                for q in self._questions
                if self._visible_to_guild(q, guild_id)
                and (target_matkul is None or q["matkul"].lower() == target_matkul)
            ]
        return results

    def list_matkul(self, guild_id: Optional[int] = None) -> list[tuple[str, int]]:
        counts: dict[str, int] = {}
        canonical: dict[str, str] = {}
        with self._lock:
            for q in self._questions:
                if not self._visible_to_guild(q, guild_id):
                    continue
                key = q["matkul"].lower()
                canonical.setdefault(key, q["matkul"])
                counts[key] = counts.get(key, 0) + 1
        return sorted(
            ((canonical[k], count) for k, count in counts.items()),
            key=lambda pair: pair[0].lower(),
        )

    def get_random_question(
        self,
        guild_id: Optional[int] = None,
        matkul: Optional[str] = None,
        exclude_ids: Optional[set[int]] = None,
        allow_fallback: bool = True,
    ) -> Optional[dict[str, Any]]:
        pool = self.get_questions(guild_id=guild_id, matkul=matkul)
        if not pool:
            return None
        if exclude_ids:
            fresh = [q for q in pool if int(q["id"]) not in exclude_ids]
            if fresh:
                return random.choice(fresh)
            if not allow_fallback:
                return None
        return random.choice(pool)

    def get_by_id(
        self,
        question_id: int,
        guild_id: Optional[int] = None,
    ) -> Optional[dict[str, Any]]:
        with self._lock:
            for q in self._questions:
                if int(q["id"]) == int(question_id) and self._visible_to_guild(q, guild_id):
                    return dict(q)
        return None

    def add_question(
        self,
        matkul: str,
        answer: str,
        clue: str,
        explanation: str = "",
        guild_id: Optional[int] = None,
        added_by: Optional[int] = None,
    ) -> dict[str, Any]:
        matkul_clean = " ".join(matkul.strip().split())
        if len(matkul_clean) < 2 or len(matkul_clean) > 50:
            raise ValueError("Nama matkul harus antara 2 sampai 50 karakter.")

        answer_clean = normalize_word(answer)
        word_err = validate_word(answer_clean)
        if word_err is not None:
            raise ValueError(word_err)

        clue_clean = clue.strip()
        if len(clue_clean) < 5 or len(clue_clean) > 300:
            raise ValueError("Clue soal harus antara 5 sampai 300 karakter.")

        explanation_clean = explanation.strip()[:300]

        with self._lock:
            # Reuse existing matkul casing if it matches case-insensitively
            for existing in self._questions:
                if self._visible_to_guild(existing, guild_id):
                    if existing["matkul"].lower() == matkul_clean.lower():
                        matkul_clean = existing["matkul"]
                        break

            # Prevent duplicate answer within the same matkul for this server
            for existing in self._questions:
                if (
                    self._visible_to_guild(existing, guild_id)
                    and existing["matkul"].lower() == matkul_clean.lower()
                    and existing["answer"] == answer_clean
                ):
                    raise ValueError(
                        f"Soal dengan jawaban `{answer_clean}` sudah ada di matkul **{matkul_clean}**."
                    )

            next_id = max((int(q["id"]) for q in self._questions), default=0) + 1
            record = {
                "id": next_id,
                "matkul": matkul_clean,
                "answer": answer_clean,
                "clue": clue_clean,
                "explanation": explanation_clean,
                "guild_id": guild_id,
                "added_by": added_by,
            }
            self._questions.append(record)
            self._save_locked()
            return dict(record)

    def delete_question(
        self,
        question_id: int,
        guild_id: Optional[int] = None,
    ) -> Optional[dict[str, Any]]:
        with self._lock:
            for idx, q in enumerate(self._questions):
                if int(q["id"]) == int(question_id) and self._visible_to_guild(q, guild_id):
                    removed = self._questions.pop(idx)
                    self._save_locked()
                    return dict(removed)
        return None
