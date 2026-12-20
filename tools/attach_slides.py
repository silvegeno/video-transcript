"""Attach slide images to a transcript (thin CLI wrapper around app.slides)."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.slides import (anchor_query, anchor_to_paragraph, best_frame_match, build_blocks,
                        cli_main, detect_segments, find_slide_bbox, is_no_slide,
                        match_pdf_page, timed_segments)


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    try:
        sys.exit(cli_main())
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'Ошибка: {exc}', file=sys.stderr)
        sys.exit(1)
