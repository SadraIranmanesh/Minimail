# Test evidence

- part1/: original member-1 outputs and logs, unchanged.
- part2/part1-regression-output.txt and part1-regression-server.log:
  actual regression test of member 1 on the extended project.
- part2/test-output.txt and server.log: actual member-2 socket integration tests.
- part2/demo-output.txt: actual two-domain smoke test (local loopback).
- results.csv: header only, reserved for the measured attachment experiments of stage 4.
  No attachment or packet-loss measurements have been fabricated.
- part2/reference-local-output.txt and reference-local-server.log: actual tests
  with the unchanged reference program extracted from the official image provided.
  All six text delivery paths passed; duplicate/conflict/missing-recipient
  scenarios passed in all four directions to/from c.test. This used real
  loopback TCP/UDP and a raw TCP port adapter, not Docker.
- Docker Compose execution remains to be verified on a Docker-enabled machine.
  See README.md for exact commands. The original course image is supplied
  separately; it is not redistributed inside this ZIP.
- PCAP and network report belong to final-stage experiments.
