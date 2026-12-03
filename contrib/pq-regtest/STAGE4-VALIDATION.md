# Stage 4 private-regtest validation checkpoint

Validated by the operator on macOS, reported December 3, 2026.
This record describes the supplied test output, not a production security audit.

- 27 portable tests passed in the packaging environment, including independent
  OpenSSL ML-DSA interoperability and bounded P2P framing tests.
- Native PQ suites: no errors detected on the Mac.
- Protected transfer/recovery/staking test: PASS at height 201, including four
  invalid spends, four forged block signatures, invalid coinstake, immature
  spend and tip invalidation/reconsideration.
- Stage 3 two-node authentication test: PASS, with 20 invalid/replayed messages
  rejected, A-to-B-to-A operator rotation and spent-collateral revocation.
- Stage 4 native P2P relay of registration/ping/payment messages: PASS, with
  zero native-message RPC submissions.
- Clean restart persistence, restart while spent and operator rotation over
  P2P: PASS.
- Tip disconnection restored registration; reconsideration revoked it: PASS.
- Seven forged/invalid messages and eight replay/conflicting messages caused
  no state changes. Final height: 151.

The initial stage 4 restart run failed because its mined blocks were over two
hours ahead of wall time during startup verification. The successful rerun
starts its mock clock 110 minutes behind wall time, ending bootstrap near wall
time. The test clock fix is part of this checkpoint. No timestamp consensus
checks were disabled.

Governance vote counting, SwiftTX quorums, reward receipt, deeper competing
branches, crash/partition recovery, encrypted key storage, resource limits,
sporks, migration, public activation and independent review remain open.
Matched prototype binaries and valueless private-regtest chains only.
