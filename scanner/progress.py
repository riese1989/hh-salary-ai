import sys


def draw_status(label: str, done: int, total: int, current: str = "", width: int = 30) -> None:
    ratio = done / total if total else 0
    filled = int(width * ratio)
    bar = "█" * filled + "░" * (width - filled)
    pct = int(ratio * 100)
    text = current if len(current) <= 58 else current[:55] + "..."
    sys.stdout.write(f"\r{label}: [{bar}] {done}/{total} ({pct}%) · {text}")
    sys.stdout.flush()
