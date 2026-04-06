# review_tool.py 사용 가이드

## 개요
`review_tool.py`는 `work/review_items.json`을 읽어 번역 검수/수정하는 PySide6 GUI 도구입니다.

핵심 편집 필드:
- `source`: 출발어(원문)
- `target`: 도착어(번역문)
- `annotation`: 최종 주석 텍스트

## 실행 방법
프로젝트 루트에서:

```bash
python review_tool.py
```

옵션:

```bash
python review_tool.py --work-dir ./work
python review_tool.py --work-dir ./work --review-items ./work/review_items.json
```

## 필수 파일 구조
최소 구조:

```text
work/
  review_items.json
  image/
    *.png (또는 source_path가 가리키는 이미지)
```

실행 중 자동으로 사용하는 상태 파일:
- `work/latest_state.json`
- `work/records.jsonl`
- `work/review_output.md`
- `work/markdown_blocks.json`
- `work/.session.json`

## review_items.json 최소 스키마
`items` 배열의 각 원소는 최소한 아래 필드를 가져야 합니다.

```json
{
  "item_uuid": "string",
  "page_index": 0,
  "item_index": 0,
  "bbox_xyxy": [x1, y1, x2, y2],
  "source_path": "path/to/page_image.png",
  "source": "",
  "target": "",
  "annotation": ""
}
```

권장 필드(있으면 UI/메타 표시가 더 정확함):
- `page_id`
- `type`
- `reading_order_hint`
- `updated_at`

## prepare_review_items.py
OCR 결과(JSON)에서 `work/review_items.json`를 생성할 때 사용합니다.

```bash
python prepare_review_items.py --ocr-dir <OCR_JSON_DIR> --output-dir ./work --image-root <IMAGE_ROOT>
```

## 자주 나는 에러
`review_items not found or empty`:
- `work/review_items.json` 파일 존재 여부 확인
- `items` 배열이 비어있지 않은지 확인
- `source_path` 이미지가 실제로 존재하는지 확인
