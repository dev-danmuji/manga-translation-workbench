manga-translation-workbench 사용 가이드

## 개요
`review_tool.py`는 `work/review_items.json`을 불러 번역 검수/수정을 진행하는 PySide6 GUI 도구입니다.

주요 입력 필드:
- `source`: 원문
- `target`: 번역문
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

## 참고
- `prepare_review_items.py`로 검수 대상 JSON을 준비할 수 있습니다.
- 결과 기록은 `work/records.jsonl`과 `work/review_output.md`에 누적됩니다.
