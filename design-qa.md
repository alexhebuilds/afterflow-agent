# Design QA — staff workbench option 1

## Reference

- Selected concept: option 1, compact three-column customer-support console.
- Reference image: `exec-02b7e0e4-1651-44e5-b525-f38e6c3d77e6.png`
- Implementation: http://117.50.184.226:5173/agent
- Viewport reviewed: 1440 × 1024.

## Comparison

| Area | Reference intent | Result |
| --- | --- | --- |
| Queue | Compact scan-first list with fixed controls | Pass — independent scrolling, concise rows, four clear filters |
| Conversation | Primary central workspace visible above fold | Pass — conversation owns the main column and reply composer remains visible |
| Inspector | Structured case context instead of one long form | Pass — progress, proof review, and files are separated into functional tabs |
| Hierarchy | Restrained blue, clear headings and status | Pass — selected state, status chips, and section hierarchy are distinct |
| Density | More information with less vertical waste | Pass — repeated full-size case cards are consolidated into compact progress rows |

## Functional checks

- [x] Queue search, filter, sort, selection, and independent scroll remain available.
- [x] Existing service takeover and conversation controls remain available.
- [x] Progress nodes and applicable processing actions remain available in the inspector.
- [x] Proof review form remains available under the proof tab.
- [x] File tab opens safely and supports empty and populated states.
- [x] Frontend typecheck and production build pass.

**Final result: PASS**
