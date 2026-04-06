#!/usr/bin/env python3
import argparse
import glob
import json
import os
import uuid
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Tuple

try:
    from PIL import Image
except Exception as exc:
    raise RuntimeError("Pillow is required: pip install pillow") from exc


ALLOWED_CLASSES = {"text", "sound"}
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def make_uuid() -> str:
    return uuid.uuid4().hex


def load_json(path: str) -> Dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def list_ocr_json_files(ocr_dir: str) -> List[str]:
    files = glob.glob(os.path.join(ocr_dir, "*.json"))
    files.sort(key=lambda p: os.path.basename(p).lower())
    return files


def iter_pages(data: Dict) -> Iterable[Tuple[str, List[Dict]]]:
    pages = data.get("pages")
    if isinstance(pages, list):
        for page in pages:
            if not isinstance(page, dict):
                continue
            source_path = str(page.get("source_path", "") or data.get("source_path", "")).strip()
            items = page.get("items", [])
            if isinstance(items, list):
                yield source_path, items
        return

    source_path = str(data.get("source_path", "")).strip()
    items = data.get("items", [])
    if isinstance(items, list):
        yield source_path, items


def resolve_image_path(source_path: str, image_root: str, ocr_json_path: str) -> str:
    source_path = str(source_path or "").strip()
    image_root = str(image_root or "").strip()
    ocr_dir = os.path.dirname(os.path.abspath(ocr_json_path))
    stem = os.path.splitext(os.path.basename(source_path or ocr_json_path))[0]

    candidates: List[str] = []
    if source_path:
        candidates.extend(
            [
                source_path,
                os.path.join(ocr_dir, source_path),
                os.path.join(image_root, source_path) if image_root else "",
                os.path.join(image_root, os.path.basename(source_path)) if image_root else "",
            ]
        )
    if image_root:
        for ext in IMAGE_EXTS:
            candidates.append(os.path.join(image_root, f"{stem}{ext}"))
    for ext in IMAGE_EXTS:
        candidates.append(os.path.join(ocr_dir, f"{stem}{ext}"))

    seen = set()
    for cand in candidates:
        if not cand:
            continue
        abs_path = os.path.abspath(cand)
        if abs_path in seen:
            continue
        seen.add(abs_path)
        if os.path.isfile(abs_path):
            return abs_path
    return ""


def _safe_float(value, default: float = 0.0) -> float:
    try:
        out = float(value)
        if out != out:
            return default
        return out
    except Exception:
        return default


def normalize_bbox(item: Dict, image_size: Tuple[int, int]) -> Optional[List[int]]:
    w, h = image_size
    x1 = y1 = x2 = y2 = None

    polygon = item.get("polygon", [])
    if isinstance(polygon, (list, tuple)) and polygon:
        pts = []
        for p in polygon:
            if isinstance(p, (list, tuple)) and len(p) == 2:
                pts.append((_safe_float(p[0]), _safe_float(p[1])))
        if pts:
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)

    if x1 is None:
        raw = item.get("bbox", item.get("box", []))
        if not (isinstance(raw, (list, tuple)) and len(raw) == 4):
            return None
        a, b, c, d = [_safe_float(v) for v in raw]
        if c > a and d > b:
            x1, y1, x2, y2 = a, b, c, d  # xyxy
        elif c > 0 and d > 0:
            x1, y1, x2, y2 = a, b, a + c, b + d  # xywh fallback
        else:
            return None

    if x2 <= x1 or y2 <= y1:
        return None

    ix1 = max(0, min(w - 1, int(round(x1))))
    iy1 = max(0, min(h - 1, int(round(y1))))
    ix2 = max(1, min(w, int(round(x2))))
    iy2 = max(1, min(h, int(round(y2))))
    if ix2 <= ix1:
        ix2 = min(w, ix1 + 1)
    if iy2 <= iy1:
        iy2 = min(h, iy1 + 1)
    if ix2 <= ix1 or iy2 <= iy1:
        return None
    return [ix1, iy1, ix2, iy2]


def write_review_items(ocr_dir: str, output_dir: str, image_root: str, work_id: str) -> int:
    ocr_files = list_ocr_json_files(ocr_dir)
    if not ocr_files:
        raise FileNotFoundError(f"No *.json found: {ocr_dir}")

    out_dir = os.path.abspath(output_dir)
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "review_items.json")

    items: List[Dict] = []
    page_index = 0

    for ocr_path in ocr_files:
        data = load_json(ocr_path)
        for source_path_raw, src_items in iter_pages(data):
            image_path = resolve_image_path(source_path_raw, image_root, ocr_path)
            if not image_path:
                page_index += 1
                continue

            with Image.open(image_path) as im:
                image_size = im.size
            page_id = os.path.splitext(os.path.basename(image_path))[0]

            for item_index, item in enumerate(src_items):
                if not isinstance(item, dict):
                    continue
                cls = str(item.get("class_name", "")).strip().lower()
                if cls not in ALLOWED_CLASSES:
                    continue
                bbox = normalize_bbox(item, image_size)
                if bbox is None:
                    continue
                text = str(item.get("ocr_text", "") or item.get("text", "")).strip()
                x1, y1, x2, y2 = bbox
                items.append(
                    {
                        "item_uuid": str(item.get("source_item_id", "")).strip() or make_uuid(),
                        "work_id": work_id,
                        "page_id": page_id,
                        "page_index": page_index,
                        "item_index": item_index,
                        "type": "sfx" if cls == "sound" else "dialogue",
                        "bbox_xyxy": bbox,
                        "anchor_point": [float((x1 + x2) / 2), float((y1 + y2) / 2)],
                        "crop_path": "",
                        "source_path": image_path,
                        "source": text,
                        "target": "",
                        "annotation": "",
                        "updated_at": now_iso(),
                    }
                )
            page_index += 1

    payload = {
        "version": 1,
        "work_id": work_id,
        "generated_at": now_iso(),
        "source": {"ocr_dir": os.path.abspath(ocr_dir), "image_root": os.path.abspath(image_root) if image_root else ""},
        "items": items,
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2, allow_nan=False)
    return len(items)


def parse_args() -> argparse.Namespace:
    script_dir = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description="Prepare review_items.json from OCR outputs")
    parser.add_argument("--ocr-dir", required=True, help="Directory containing OCR json files")
    parser.add_argument("--output-dir", default=os.path.join(script_dir, "work"), help="Output work directory")
    parser.add_argument("--image-root", default="", help="Optional image root")
    parser.add_argument("--work-id", default="", help="Optional work id")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    work_id = str(args.work_id or "").strip() or os.path.basename(os.path.abspath(args.ocr_dir))
    count = write_review_items(
        ocr_dir=args.ocr_dir,
        output_dir=args.output_dir,
        image_root=args.image_root,
        work_id=work_id,
    )
    out_path = os.path.join(os.path.abspath(args.output_dir), "review_items.json")
    print(f"[DONE] review_items saved: {out_path}")
    print(f"[DONE] items: {count}")


if __name__ == "__main__":
    main()
