"""Runtime loop protection: perceptual screen diff (dHash), step limits, and deadlock detection."""

from __future__ import annotations

from dataclasses import dataclass, field

from PIL import Image


def compute_dhash(image: Image.Image, hash_size: int = 8) -> str:
    """Compute a 64-bit difference hash (dHash) for fast screen-change comparison."""
    resized = image.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.BILINEAR)
    pixels = resized.tobytes()
    bits = 0
    for row in range(hash_size):
        row_offset = row * (hash_size + 1)
        for col in range(hash_size):
            left = pixels[row_offset + col]
            right = pixels[row_offset + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    hex_len = (hash_size * hash_size) // 4
    return f"{bits:0{hex_len}x}"


def dhash_distance(hash_a: str, hash_b: str) -> int:
    """Return Hamming distance between two hex dHashes."""
    if not hash_a or not hash_b:
        return 64
    return (int(hash_a, 16) ^ int(hash_b, 16)).bit_count()


@dataclass
class LoopState:
    step: int = 0
    last_dhash: str | None = None
    last_foreground: str | None = None
    consecutive_unchanged: int = 0
    recent_action_signatures: list[str] = field(default_factory=list)


class LoopGuard:
    """Enforces maximum step limits, changed-frame validation, and deadlock circuit breaking."""

    def __init__(
        self,
        max_steps: int = 25,
        stuck_threshold: int = 3,
        min_dhash_diff: int = 3,
    ) -> None:
        self.max_steps = max_steps
        self.stuck_threshold = stuck_threshold
        self.min_dhash_diff = min_dhash_diff
        self.state = LoopState()

    def begin_step(self) -> tuple[bool, str]:
        """Increment step counter and verify max_steps has not been exceeded."""
        self.state.step += 1
        if self.state.step > self.max_steps:
            return False, f"Max step limit reached ({self.max_steps}). Aborting safely."
        return True, ""

    def record_observation(
        self,
        current_dhash: str,
        foreground_key: str,
        action_signature: str | None = None,
    ) -> tuple[bool, bool, str]:
        """Record a post-action screen observation.

        Returns:
            (changed, should_abort, feedback_message)
        """
        if action_signature:
            self.state.recent_action_signatures.append(action_signature)
            if len(self.state.recent_action_signatures) > self.stuck_threshold:
                self.state.recent_action_signatures.pop(0)

        if self.state.last_dhash is None:
            self.state.last_dhash = current_dhash
            self.state.last_foreground = foreground_key
            return True, False, ""

        dist = dhash_distance(self.state.last_dhash, current_dhash)
        fg_changed = foreground_key != self.state.last_foreground
        changed = fg_changed or dist >= self.min_dhash_diff

        self.state.last_dhash = current_dhash
        self.state.last_foreground = foreground_key

        if changed:
            self.state.consecutive_unchanged = 0
            return True, False, ""

        self.state.consecutive_unchanged += 1
        repeated_same_action = (
            len(self.state.recent_action_signatures) >= self.stuck_threshold
            and len(set(self.state.recent_action_signatures)) == 1
        )

        if self.state.consecutive_unchanged >= self.stuck_threshold or repeated_same_action:
            return (
                False,
                True,
                (
                    f"Deadlock detected: screen stayed unchanged for {self.state.consecutive_unchanged} "
                    f"consecutive steps (dHash diff={dist} < {self.min_dhash_diff}). Stopping task."
                ),
            )

        return (
            False,
            False,
            (
                f"Screen did not noticeably change after the previous action (dHash diff={dist}, "
                f"unchanged streak={self.state.consecutive_unchanged}/{self.stuck_threshold}). "
                "Try a different coordinate, scroll, or navigate back."
            ),
        )
