# Actual test evidence

- part1/: original member 1 evidence (unchanged).
- part2/: original member 2 evidence (unchanged).
- final/: actual tests of completed implementation. 12+8+11 tests passed;
  separate genuine official-reference smoke test for all six text and
  six 1-MiB attachment routes. The reference app was extracted unchanged,
  and real loopback TCP/UDP were used. This is not a Docker run.
- results.csv: real measured successful local transfers and expected failure
  on inter-server disconnect. Conditions explicitly identify local loopback.
- network-report.pdf: report based only on measured evidence; required Docker
  normal/loss comparison and PCAP frame numbers are marked pending.
- docker/: created by tests.run_docker_experiment on the user's Docker host;
  actual PCAP, packet frame numbers, qdisc configurations and logs.
  No dummy PCAP or invented results are included. After running that script
  the report is regenerated.
