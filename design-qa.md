# Design QA

- Visual source of truth: `/var/folders/fg/d5pkck2n337f1th9drq2qcmc0000gn/T/codex-clipboard-e58f429f-e6b9-4dd6-a463-66e0c86e6c8e.png`
- Target viewport: desktop, 2048 x 1177 reference pixels
- Target state: buyer service detail with conversation workspace on the left and digital-human/status workspace on the right
- Requested desktop ratio: left 60%, right 40%
- Implemented CSS: `minmax(0, 3fr) minmax(400px, 2fr)`; the existing responsive layout still stacks below 980px
- Automated check: frontend TypeScript check passed
- Browser check: the public support site is reachable, but the target service-detail state requires an authenticated buyer account and a concrete service record. It was not opened or mutated during this verification.
- Build check: blocked because the host Node.js version is 20.5.0 while the installed Vite version requires Node.js 20.19+ or 22.12+; fetching another runtime was unavailable.
- Comparison history: no screenshot comparison was produced because the authenticated target state was unavailable.

final result: blocked
