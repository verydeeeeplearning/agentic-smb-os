# STORM 연구 원문 보존과 확인

수집일: 2026년 11월 6일

후속 설계: 연구에서 확인한 공백은 [Agentic SMB OS 전체 설계 v0.2](../../design/agentic-smb-os/README.md)에 반영했습니다. 이 폴더의 분석·대조 문서에 나오는 “현재 설계”, “68개 API”, “추가 필요”는 수집 당시의 v0.1을 뜻합니다. 최신 반영 여부는 [v0.2 대조표](../../design/agentic-smb-os/10-storm-traceability.md)를 확인합니다. 보존한 HTML·이미지·텍스트와 원 실험 기록은 수정하지 않았습니다.

사용자가 제공한 공개 아티팩트를 실제 브라우저로 열어 하위 문서의 접근을 확인한 뒤, 그 화면에서 연결된 문서 트리와 참조 이미지를 보존했습니다. 원문 안의 지시·실행 예시는 연구 자료로만 읽었으며 실제 STORM 모델·API·계정 작업은 실행하지 않았습니다.

- [원래 공개 아티팩트](https://claude.ai/artifact/TEQFyKxtVk2fKDzYpuUNct)
- [오프라인 원문 목차](html/index.html)
- [원문 확인 및 현재 설계 대조](STORM_원문확인_및_설계대조_20261106.md)
- [기능·UX 분석](analysis-platform-ux.md)
- [실험·품질 분석](analysis-experiments.md)
- [API·아키텍처 분석](analysis-api-architecture.md)
- [수집 manifest](manifest.json)

## 수집 범위

| 항목 | 결과 |
|---|---|
| HTML | 35개: 전체 목차 1개, 챕터 15개, 통합 본문 19개 |
| 참조 이미지 | JPEG 475개 |
| 다운로드 실패 | 0개 |
| 원문 HTML·이미지 용량 | 23,211,885바이트 |
| 텍스트 추출본 | 35개, 1,307,207바이트 |
| 확인 | 저장 파일의 길이·SHA-256 및 이미지 JPEG 형식 대조 |

HTML 개수는 원래 Markdown 연구 문서 수나 검증 사례 수와 다릅니다. 한 본문 HTML에 여러 기능 카드·연구 기록이 들어 있습니다. 공개 허브에 포함되지 않은 원래 vault·시험 파일·raw trace까지 확보했다고 주장하지 않습니다.

## 본문 바로가기

| 본문 | 보존 HTML | 텍스트 |
|---|---|---|
| 종합 보고 | [원문](html/p/summary.html) | [추출본](text/p/summary.txt) |
| 교차 리뷰 | [원문](html/p/review.html) | [추출본](text/p/review.txt) |
| 연구 운영 | [원문](html/p/ops.html) | [추출본](text/p/ops.txt) |
| 기능 지도 | [원문](html/p/features.html) | [추출본](text/p/features.txt) |
| 아키텍처 추정 | [원문](html/p/arch.html) | [추출본](text/p/arch.txt) |
| 가격 · 경쟁 | [원문](html/p/pricing.html) | [추출본](text/p/pricing.txt) |
| API | [원문](html/p/api.html) | [추출본](text/p/api.txt) |
| 체험 기록 · STORM Act | [원문](html/p/exp_act.html) | [추출본](text/p/exp_act.txt) |
| 체험 기록 · 템플릿 TP | [원문](html/p/exp_tp.html) | [추출본](text/p/exp_tp.txt) |
| 체험 기록 · 워크플로우 W | [원문](html/p/exp_w.html) | [추출본](text/p/exp_w.txt) |
| 품질 평가 | [원문](html/p/quality.html) | [추출본](text/p/quality.txt) |
| 후속 실험 | [원문](html/p/followup.html) | [추출본](text/p/followup.txt) |
| UX 여정 | [원문](html/p/journeys.html) | [추출본](text/p/journeys.txt) |
| 디자인 시스템 | [원문](html/p/design.html) | [추출본](text/p/design.txt) |
| 컴포넌트 갤러리 | [원문](html/p/components.html) | [추출본](text/p/components.txt) |
| 표면별 디자인 | [원문](html/p/surfaces.html) | [추출본](text/p/surfaces.txt) |
| 커버리지 대장 | [원문](html/p/coverage.html) | [추출본](text/p/coverage.txt) |
| 시험 설계 | [원문](html/p/testdesign.html) | [추출본](text/p/testdesign.txt) |
| 원천 목록 | [원문](html/p/sources.html) | [추출본](text/p/sources.txt) |

## 읽을 때 유지할 조건

자료는 주로 2026년 10월 25~27일 Trial·합성/공개 자료에서 수행한 연구 기록입니다. 당시 관찰, 회사 주장, 아키텍처 추정과 미확인을 구분합니다. 기존 종합·운영 요약과 상세 후속 실험이 다르면 실제 조건과 후속 근거를 함께 비교합니다. 새 설계에 같은 개념이 있더라도 처음부터 STORM에서 가져온 것으로 소급하지 않습니다.

수집·문서 검토는 현재 STORM 실서비스, 실제 고객 업무, 공급자 API·요금·보안 상태를 새로 검증한 결과가 아닙니다.
